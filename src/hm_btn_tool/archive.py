from __future__ import annotations

import struct
from dataclasses import dataclass

from .disc import IsoEntry, RawMode2Disc, get_iso_entry
from .errors import FormatError, RomValidationError
from .profile import (
    A_FILE_NAME,
    A_FILE_SIZE,
    ARCHIVE_NAMES,
    EXECUTABLE_NAME,
    EXECUTABLE_SHA256,
    EXECUTABLE_SIZE,
    HDT_NAME,
    HDT_SHA256,
    HDT_SIZE,
    MESSAGE_ARCHIVE_INDICES,
    MESSAGE_RECORD_COUNTS,
    MESSAGE_RECORD_SIZE,
)
from .util import sha256_bytes


@dataclass(frozen=True)
class ArchiveMember:
    index: int
    name: str
    offset: int
    size: int


@dataclass(frozen=True)
class GameLayout:
    executable: IsoEntry
    a_file: IsoEntry
    hdt: IsoEntry
    members: tuple[ArchiveMember, ...]

    @property
    def message_members(self) -> tuple[ArchiveMember, ...]:
        return tuple(self.members[index] for index in MESSAGE_ARCHIVE_INDICES)


def inspect_game_layout(
    disc: RawMode2Disc,
    files: dict[str, IsoEntry],
    verify_hashes: bool = True,
) -> GameLayout:
    executable = get_iso_entry(files, EXECUTABLE_NAME)
    a_file = get_iso_entry(files, A_FILE_NAME)
    hdt = get_iso_entry(files, HDT_NAME)
    if executable.size != EXECUTABLE_SIZE:
        raise RomValidationError(
            f"{EXECUTABLE_NAME} has unexpected size {executable.size}"
        )
    if a_file.size != A_FILE_SIZE:
        raise RomValidationError(f"{A_FILE_NAME} has unexpected size {a_file.size}")
    if hdt.size != HDT_SIZE:
        raise RomValidationError(f"{HDT_NAME} has unexpected size {hdt.size}")
    executable_data = disc.read_iso_file(executable)
    hdt_data = disc.read_iso_file(hdt)
    if verify_hashes:
        exe_hash = sha256_bytes(executable_data)
        if exe_hash != EXECUTABLE_SHA256:
            raise RomValidationError(f"{EXECUTABLE_NAME} SHA-256 mismatch: {exe_hash}")
        hdt_hash = sha256_bytes(hdt_data)
        if hdt_hash != HDT_SHA256:
            raise RomValidationError(f"{HDT_NAME} SHA-256 mismatch: {hdt_hash}")
    offsets = parse_hdt(hdt_data, a_file.size)
    members = tuple(
        ArchiveMember(
            index=index,
            name=ARCHIVE_NAMES[index],
            offset=offsets[index],
            size=offsets[index + 1] - offsets[index],
        )
        for index in range(len(ARCHIVE_NAMES))
    )
    _validate_message_members(members)
    return GameLayout(
        executable=executable,
        a_file=a_file,
        hdt=hdt,
        members=members,
    )


def parse_hdt(data: bytes, archive_size: int) -> tuple[int, ...]:
    expected_values = len(ARCHIVE_NAMES) + 1
    if len(data) != expected_values * 4:
        raise FormatError(
            f"A_FILE.HDT must contain {expected_values} little-endian offsets"
        )
    offsets = struct.unpack(f"<{expected_values}I", data)
    if offsets[0] != 0 or offsets[-1] != archive_size:
        raise FormatError("A_FILE.HDT does not span the complete A_FILE.BIN")
    if any(right <= left for left, right in zip(offsets, offsets[1:], strict=False)):
        raise FormatError("A_FILE.HDT offsets are not strictly increasing")
    return tuple(offsets)


def read_member(
    disc: RawMode2Disc,
    layout: GameLayout,
    member: ArchiveMember,
) -> bytes:
    return disc.read_logical(layout.a_file.lba, member.offset, member.size)


def _validate_message_members(members: tuple[ArchiveMember, ...]) -> None:
    for bank, (member_index, record_count) in enumerate(
        zip(MESSAGE_ARCHIVE_INDICES, MESSAGE_RECORD_COUNTS, strict=True)
    ):
        member = members[member_index]
        expected_size = record_count * MESSAGE_RECORD_SIZE
        if member.size != expected_size:
            raise FormatError(
                f"message bank {bank} has size {member.size}, expected {expected_size}"
            )
