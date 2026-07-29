from __future__ import annotations

import hashlib
import struct
from dataclasses import dataclass
from pathlib import Path

from .errors import FormatError, RomValidationError
from .profile import (
    EXPECTED_SECTOR_COUNT,
    ROM_SHA256,
    ROM_SIZE,
    SECTOR_SIZE,
    USER_DATA_OFFSET,
    USER_DATA_SIZE,
)
from .util import read_exact, sha256_path

SYNC_PATTERN = b"\x00" + (b"\xff" * 10) + b"\x00"


@dataclass(frozen=True)
class IsoEntry:
    path: str
    lba: int
    size: int
    is_directory: bool = False


@dataclass(frozen=True)
class DiscInspection:
    path: Path
    sha256: str
    size: int
    sector_count: int
    volume_id: str
    files: dict[str, IsoEntry]


def _normalise_iso_path(path: str) -> str:
    return path.replace("\\", "/").strip("/").upper()


class RawMode2Disc:
    def __init__(self, path: Path | str):
        self.path = Path(path)

    @property
    def size(self) -> int:
        return self.path.stat().st_size

    @property
    def sector_count(self) -> int:
        return self.size // SECTOR_SIZE

    def read_sector(self, lba: int) -> bytes:
        if lba < 0 or lba >= self.sector_count:
            raise FormatError(f"LBA {lba} is outside the disc image")
        with self.path.open("rb") as stream:
            stream.seek(lba * SECTOR_SIZE)
            sector = read_exact(stream, SECTOR_SIZE)
        _validate_mode2_sector(sector, lba)
        return sector

    def read_user_sector(self, lba: int) -> bytes:
        sector = self.read_sector(lba)
        if sector[18] & 0x20:
            raise FormatError(f"LBA {lba} is Mode 2 Form 2, not Form 1")
        return sector[USER_DATA_OFFSET : USER_DATA_OFFSET + USER_DATA_SIZE]

    def read_logical(self, start_lba: int, offset: int, size: int) -> bytes:
        if offset < 0 or size < 0:
            raise ValueError("offset and size must be non-negative")
        result = bytearray()
        current = offset
        remaining = size
        with self.path.open("rb") as stream:
            while remaining:
                sector_index, within = divmod(current, USER_DATA_SIZE)
                take = min(remaining, USER_DATA_SIZE - within)
                lba = start_lba + sector_index
                stream.seek(lba * SECTOR_SIZE)
                sector = read_exact(stream, SECTOR_SIZE)
                _validate_mode2_sector(sector, lba)
                if sector[18] & 0x20:
                    raise FormatError(f"LBA {lba} is Mode 2 Form 2")
                begin = USER_DATA_OFFSET + within
                result.extend(sector[begin : begin + take])
                current += take
                remaining -= take
        return bytes(result)

    def read_iso_file(self, entry: IsoEntry) -> bytes:
        if entry.is_directory:
            raise FormatError(f"{entry.path} is a directory")
        return self.read_logical(entry.lba, 0, entry.size)

    def parse_iso(self) -> tuple[str, dict[str, IsoEntry]]:
        pvd = self.read_user_sector(16)
        if pvd[0] != 1 or pvd[1:6] != b"CD001" or pvd[6] != 1:
            raise FormatError("ISO 9660 primary volume descriptor was not found")
        volume_id = pvd[40:72].decode("ascii", "replace").strip()
        root_length = pvd[156]
        root = pvd[156 : 156 + root_length]
        files: dict[str, IsoEntry] = {}
        visited: set[tuple[int, int]] = set()

        def record_info(record: bytes) -> tuple[int, int, int]:
            if len(record) < 34:
                raise FormatError("truncated ISO directory record")
            return (
                struct.unpack_from("<I", record, 2)[0],
                struct.unpack_from("<I", record, 10)[0],
                record[25],
            )

        def walk(prefix: str, directory_record: bytes) -> None:
            lba, size, _ = record_info(directory_record)
            key = (lba, size)
            if key in visited:
                return
            visited.add(key)
            data = self.read_logical(lba, 0, size)
            position = 0
            children: list[tuple[str, bytes]] = []
            while position < len(data):
                length = data[position]
                if length == 0:
                    position = ((position // USER_DATA_SIZE) + 1) * USER_DATA_SIZE
                    continue
                record = data[position : position + length]
                if len(record) != length:
                    raise FormatError("truncated ISO directory extent")
                position += length
                name_length = record[32]
                raw_name = record[33 : 33 + name_length]
                if raw_name in (b"\x00", b"\x01"):
                    continue
                name = raw_name.decode("ascii", "replace").split(";", 1)[0]
                child_lba, child_size, flags = record_info(record)
                path = f"{prefix}/{name}".strip("/")
                entry = IsoEntry(
                    path=path,
                    lba=child_lba,
                    size=child_size,
                    is_directory=bool(flags & 2),
                )
                files[_normalise_iso_path(path)] = entry
                if entry.is_directory:
                    children.append((path, record))
            for child_path, child_record in children:
                walk(child_path, child_record)

        walk("", root)
        return volume_id, files

    def inspect(self, verify_hash: bool = True) -> DiscInspection:
        size = self.size
        if size != ROM_SIZE:
            raise RomValidationError(
                f"unsupported ROM size: {size:,} bytes (expected {ROM_SIZE:,})"
            )
        if size % SECTOR_SIZE:
            raise RomValidationError("disc size is not a multiple of 2352 bytes")
        if self.sector_count != EXPECTED_SECTOR_COUNT:
            raise RomValidationError(f"unsupported sector count: {self.sector_count}")
        digest = sha256_path(self.path)
        if verify_hash and digest.lower() != ROM_SHA256:
            raise RomValidationError(
                f"ROM SHA-256 does not match the supported USA image: {digest}"
            )
        volume_id, files = self.parse_iso()
        return DiscInspection(
            path=self.path.resolve(),
            sha256=digest,
            size=size,
            sector_count=self.sector_count,
            volume_id=volume_id,
            files=files,
        )


def get_iso_entry(files: dict[str, IsoEntry], path: str) -> IsoEntry:
    key = _normalise_iso_path(path)
    try:
        return files[key]
    except KeyError as exc:
        raise FormatError(f"ISO file not found: {path}") from exc


def _validate_mode2_sector(sector: bytes, lba: int) -> None:
    if len(sector) != SECTOR_SIZE:
        raise FormatError(f"LBA {lba} is truncated")
    if sector[:12] != SYNC_PATTERN:
        raise FormatError(f"LBA {lba} has an invalid sync pattern")
    if sector[15] != 2:
        raise FormatError(f"LBA {lba} is not a Mode 2 sector")
    if sector[16:20] != sector[20:24]:
        raise FormatError(f"LBA {lba} has mismatched Mode 2 subheaders")


def iso_file_sha256(disc: RawMode2Disc, entry: IsoEntry) -> str:
    digest = hashlib.sha256()
    offset = 0
    while offset < entry.size:
        size = min(1024 * 1024, entry.size - offset)
        digest.update(disc.read_logical(entry.lba, offset, size))
        offset += size
    return digest.hexdigest()
