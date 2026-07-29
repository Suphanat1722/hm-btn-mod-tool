from __future__ import annotations

import struct
from collections.abc import Iterator, Sequence
from dataclasses import dataclass

from .archive import GameLayout, read_member
from .disc import RawMode2Disc
from .errors import FormatError, TranslationValidationError
from .text import (
    TOKEN_END,
    TOKEN_NEWLINE,
    TOKEN_SPACE,
    TOKEN_TO_TEXT,
    Message,
    control_signature,
    decode_tokens,
    iter_messages,
    token_hash,
)

SYSTEM_TEXT_TOTAL = 433
SYSTEM_TEXT_CONFIRMED_RANGES = 10
MAX_SYSTEM_TEXT_TOKENS = 1024


@dataclass(frozen=True)
class SystemTextTable:
    source_name: str
    source_kind: str
    member_index: int
    start: int
    end: int
    expected_count: int
    label: str


@dataclass(frozen=True)
class _Candidate:
    offset: int
    end_offset: int
    tokens: tuple[int, ...]


SYSTEM_TEXT_TABLES = (
    SystemTextTable(
        "SLUS_011.15", "executable", -1, 0x41F5C, 0x439B8, 114, "system_ui_a"
    ),
    SystemTextTable(
        "SLUS_011.15", "executable", -1, 0x43B4C, 0x453BA, 233, "system_ui_b"
    ),
    SystemTextTable(
        "SLUS_011.15",
        "executable",
        -1,
        0x45EA8,
        0x460A2,
        40,
        "suggested_animal_names",
    ),
    SystemTextTable(
        "obj/GF_FARM.bin", "archive", 11, 0x70178, 0x701B2, 5, "villager_names"
    ),
    SystemTextTable(
        "obj/GF_FARM.bin", "archive", 11, 0x70322, 0x703AE, 2, "mine_prompts"
    ),
    SystemTextTable(
        "Obj/GF_MG1.Bin", "archive", 17, 0x3634, 0x36C4, 5, "horse_race_ui"
    ),
    SystemTextTable(
        "Obj/GF_MG2.Bin", "archive", 19, 0x4F48, 0x5074, 20, "chicken_names"
    ),
    SystemTextTable(
        "Obj/GF_MG3.Bin",
        "archive",
        21,
        0x4C58,
        0x4D36,
        2,
        "tomato_festival_ui",
    ),
    SystemTextTable(
        "Obj/GF_MG4.Bin", "archive", 23, 0x3A40, 0x3BC4, 10, "animal_entries"
    ),
    SystemTextTable(
        "Obj/GF_MG5.Bin",
        "archive",
        25,
        0x4D14,
        0x4DB8,
        2,
        "swimming_festival_ui",
    ),
)

# These two strings have a 0x0000 padding/control word before the visible name.
# Runtime output and the surrounding five-name table confirm that the visible
# entries begin two bytes later.
ADJUSTED_STARTS = {
    ("obj/GF_FARM.bin", 0x70196): 0x70198,
    ("obj/GF_FARM.bin", 0x701A2): 0x701A4,
}


def _scan_table(data: bytes, table: SystemTextTable) -> tuple[_Candidate, ...]:
    if table.start < 0 or table.end > len(data) or table.start >= table.end:
        raise FormatError(f"{table.label} lies outside {table.source_name}")
    valid = frozenset(TOKEN_TO_TEXT) | {TOKEN_SPACE, TOKEN_NEWLINE}
    candidates: list[_Candidate] = []
    position = table.start
    while position + 2 <= table.end:
        value = struct.unpack_from("<H", data, position)[0]
        previous_is_text = (
            position > table.start
            and struct.unpack_from("<H", data, position - 2)[0] in valid
        )
        if value not in valid or previous_is_text:
            position += 2
            continue

        cursor = position
        tokens: list[int] = []
        while cursor + 2 <= table.end and len(tokens) < MAX_SYSTEM_TEXT_TOKENS:
            token = struct.unpack_from("<H", data, cursor)[0]
            if token not in valid:
                break
            tokens.append(token)
            cursor += 2
        if (
            tokens
            and cursor + 2 <= table.end
            and struct.unpack_from("<H", data, cursor)[0] == TOKEN_END
        ):
            candidates.append(
                _Candidate(position, cursor + 2, tuple(tokens))
            )
            position = cursor + 2
        else:
            position = max(position + 2, cursor)

    if len(candidates) != table.expected_count:
        raise FormatError(
            f"{table.source_name} {table.label} contains {len(candidates)} "
            f"strings, expected {table.expected_count}"
        )
    return tuple(candidates)


def _message_from_candidate(
    table: SystemTextTable,
    candidate: _Candidate,
) -> Message:
    adjusted_start = ADJUSTED_STARTS.get(
        (table.source_name, candidate.offset),
        candidate.offset,
    )
    skipped_tokens = (adjusted_start - candidate.offset) // 2
    tokens = candidate.tokens[skipped_tokens:]
    token_capacity = (candidate.end_offset - adjusted_start) // 2
    if table.source_kind == "executable":
        message_id = f"slus_{adjusted_start:08x}"
        bank = -1
    else:
        message_id = f"a{table.member_index:02d}_{adjusted_start:08x}"
        bank = table.member_index
    return Message(
        message_id=message_id,
        bank=bank,
        record=adjusted_start,
        tokens=tokens,
        source_text=decode_tokens(tokens),
        source_hash=token_hash(tokens),
        control_signature=control_signature(tokens),
        source_kind=table.source_kind,
        member_index=table.member_index,
        source_offset=adjusted_start,
        token_capacity=token_capacity,
    )


def iter_system_messages(
    disc: RawMode2Disc,
    layout: GameLayout,
) -> Iterator[Message]:
    executable: bytes | None = None
    member_data: dict[int, bytes] = {}
    count = 0
    for table in SYSTEM_TEXT_TABLES:
        if table.source_kind == "executable":
            if executable is None:
                executable = disc.read_iso_file(layout.executable)
            data = executable
        else:
            if table.member_index not in member_data:
                member = layout.members[table.member_index]
                if member.name != table.source_name:
                    raise FormatError(
                        f"archive member {table.member_index} is {member.name}, "
                        f"expected {table.source_name}"
                    )
                member_data[table.member_index] = read_member(disc, layout, member)
            data = member_data[table.member_index]
        for candidate in _scan_table(data, table):
            count += 1
            yield _message_from_candidate(table, candidate)
    if count != SYSTEM_TEXT_TOTAL:
        raise FormatError(
            f"system text contains {count} strings, expected {SYSTEM_TEXT_TOTAL}"
        )


def iter_all_messages(
    disc: RawMode2Disc,
    layout: GameLayout,
) -> Iterator[Message]:
    yield from iter_messages(disc, layout)
    yield from iter_system_messages(disc, layout)


def encode_system_slot(tokens: Sequence[int], token_capacity: int) -> bytes:
    required = len(tokens) + 1
    if required > token_capacity:
        excess = required - token_capacity
        raise TranslationValidationError(
            f"text needs {required} tokens including FFFF; "
            f"slot capacity is {token_capacity}; exceeds the allocated slot "
            f"by {excess} tokens ({excess * 2} bytes)"
        )
    return struct.pack(f"<{required}H", *tokens, TOKEN_END)


def parse_system_slot(
    data: bytes,
    token_capacity: int,
    message_id: str,
) -> tuple[int, ...]:
    required_bytes = token_capacity * 2
    if len(data) < required_bytes:
        raise FormatError(
            f"{message_id} slot is {len(data)} bytes, expected {required_bytes}"
        )
    values = struct.unpack_from(f"<{token_capacity}H", data)
    try:
        end = values.index(TOKEN_END)
    except ValueError as exc:
        raise FormatError(f"{message_id} has no FFFF terminator") from exc
    return tuple(values[:end])
