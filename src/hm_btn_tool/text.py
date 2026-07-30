from __future__ import annotations

import hashlib
import re
import struct
import unicodedata
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass

from .archive import GameLayout
from .disc import RawMode2Disc
from .errors import FormatError, TranslationValidationError
from .profile import (
    MESSAGE_RECORD_SIZE,
    MESSAGE_TEXT_OFFSET,
    MESSAGE_TEXT_SIZE,
    MESSAGE_TOKEN_CAPACITY,
)

TOKEN_END = 0xFFFF
TOKEN_NEWLINE = 0xFFFE
TOKEN_SPACE = 0x0FFD

TOKEN_TO_TEXT: dict[int, str] = {
    **{index: chr(ord("A") + index) for index in range(26)},
    **{0x20 + index: chr(ord("a") + index) for index in range(26)},
    **{0x40 + index: chr(ord("0") + index) for index in range(10)},
    # The game uses two-character contraction ligatures; the remaining letter
    # (for example the second "l" in "I'll") is stored as a normal token.
    0x50: "'t",
    0x51: "'s",
    0x52: "'l",
    0x53: "'d",
    0x54: "'m",
    0x55: "'r",
    0x56: "'v",
    0x62: "?",
    0x63: "!",
    0x65: "•",
    0x66: ":",
    0x67: ";",
    0x68: "+",
    0x69: "-",
    0x6A: "(",
    0x6B: ")",
    0x6C: ",",
    0x71: "/",
    0x76: "&",
    0x7F: ".",
    0x80: "…",
    0x8C: ",",
    0x8D: "'",
    0x8E: '"',
}

TEXT_TO_TOKEN: dict[str, int] = {
    **{chr(ord("A") + index): index for index in range(26)},
    **{chr(ord("a") + index): 0x20 + index for index in range(26)},
    **{chr(ord("0") + index): 0x40 + index for index in range(10)},
    "?": 0x62,
    "!": 0x63,
    "•": 0x65,
    ":": 0x66,
    # The translated corpus uses semicolon once, in a punctuation sample. The
    # atlas has no spare spacing slot when the complete Thai alphabet is used,
    # so translated semicolons deliberately share the visually closest colon
    # glyph. Original, untranslated token 0x67 data is still preserved verbatim.
    ";": 0x66,
    "+": 0x68,
    "-": 0x69,
    "–": 0x69,
    "—": 0x69,
    "(": 0x6A,
    ")": 0x6B,
    "/": 0x71,
    "&": 0x76,
    ".": 0x7F,
    "…": 0x80,
    ",": 0x8C,
    "'": 0x8D,
    "’": 0x8D,
    '"': 0x8E,
    "“": 0x8E,
    "”": 0x8E,
}

_MARKUP_RE = re.compile(r"^[0-9A-Fa-f]{4}$")


@dataclass(frozen=True)
class Message:
    message_id: str
    bank: int
    record: int
    tokens: tuple[int, ...]
    source_text: str
    source_hash: str
    control_signature: str
    source_kind: str = "message"
    member_index: int = -1
    source_offset: int = 0
    token_capacity: int = MESSAGE_TOKEN_CAPACITY


@dataclass(frozen=True)
class TextAtom:
    kind: str
    value: str | int
    width: int


def is_unicode_mark(char: str) -> bool:
    return unicodedata.category(char).startswith("M")


def is_thai_char(char: str) -> bool:
    return "\u0e00" <= char <= "\u0e7f"


def is_structural_token(token: int) -> bool:
    if token in (TOKEN_SPACE, TOKEN_NEWLINE, TOKEN_END):
        return False
    return token >= 0x0E00 or bool(token & 0x4000)


def token_hash(tokens: Sequence[int]) -> str:
    packed = struct.pack(f"<{len(tokens)}H", *tokens) if tokens else b""
    return hashlib.sha256(packed).hexdigest()


def control_signature(tokens: Sequence[int]) -> str:
    return " ".join(f"{token:04X}" for token in tokens if is_structural_token(token))


def decode_tokens(tokens: Sequence[int]) -> str:
    parts: list[str] = []
    for token in tokens:
        if token == TOKEN_SPACE:
            parts.append(" ")
        elif token == TOKEN_NEWLINE:
            parts.append("{NL}")
        elif token in TOKEN_TO_TEXT:
            parts.append(TOKEN_TO_TEXT[token])
        else:
            parts.append(f"{{{token:04X}}}")
    return "".join(parts)


def parse_record_tokens(record: bytes, bank: int, record_index: int) -> tuple[int, ...]:
    if len(record) != MESSAGE_RECORD_SIZE:
        raise FormatError(
            f"bank {bank} record {record_index} is {len(record)} bytes, "
            f"expected {MESSAGE_RECORD_SIZE}"
        )
    area = record[MESSAGE_TEXT_OFFSET : MESSAGE_TEXT_OFFSET + MESSAGE_TEXT_SIZE]
    values = struct.unpack(f"<{MESSAGE_TOKEN_CAPACITY}H", area)
    try:
        end = values.index(TOKEN_END)
    except ValueError as exc:
        raise FormatError(
            f"bank {bank} record {record_index} has no FFFF terminator"
        ) from exc
    return tuple(values[:end])


def iter_messages(disc: RawMode2Disc, layout: GameLayout) -> Iterator[Message]:
    for bank, member in enumerate(layout.message_members):
        record_count = member.size // MESSAGE_RECORD_SIZE
        for record_index in range(record_count):
            offset = member.offset + record_index * MESSAGE_RECORD_SIZE
            record = disc.read_logical(
                layout.a_file.lba,
                offset,
                MESSAGE_RECORD_SIZE,
            )
            tokens = parse_record_tokens(record, bank, record_index)
            yield Message(
                message_id=f"m{bank}_{record_index:04d}",
                bank=bank,
                record=record_index,
                tokens=tokens,
                source_text=decode_tokens(tokens),
                source_hash=token_hash(tokens),
                control_signature=control_signature(tokens),
            )


def parse_markup(text: str) -> list[TextAtom]:
    atoms: list[TextAtom] = []
    position = 0
    while position < len(text):
        char = text[position]
        if char == "\r":
            position += 1
            continue
        if char == "\n":
            atoms.append(TextAtom("newline", TOKEN_NEWLINE, 0))
            position += 1
            continue
        if text.startswith("{{", position):
            atoms.append(TextAtom("cluster", "{", 1))
            position += 2
            continue
        if text.startswith("}}", position):
            atoms.append(TextAtom("cluster", "}", 1))
            position += 2
            continue
        if char == "{":
            end = text.find("}", position + 1)
            if end < 0:
                raise TranslationValidationError(
                    f"unclosed control token at character {position + 1}"
                )
            value = text[position + 1 : end]
            if value.upper() == "NL":
                atoms.append(TextAtom("newline", TOKEN_NEWLINE, 0))
            elif _MARKUP_RE.fullmatch(value):
                token = int(value, 16)
                if token == TOKEN_END:
                    raise TranslationValidationError(
                        "{FFFF} is reserved as the message terminator"
                    )
                if token == TOKEN_NEWLINE:
                    atoms.append(TextAtom("newline", TOKEN_NEWLINE, 0))
                elif token == TOKEN_SPACE:
                    atoms.append(TextAtom("space", TOKEN_SPACE, 1))
                else:
                    width = 0 if is_structural_token(token) else 1
                    atoms.append(TextAtom("raw", token, width))
            else:
                raise TranslationValidationError(
                    f"invalid control token {{{value}}}; use {{NL}} or four hex digits"
                )
            position = end + 1
            continue
        if char == "}":
            raise TranslationValidationError(
                f"unmatched closing brace at character {position + 1}"
            )
        if char == "\t":
            raise TranslationValidationError("tab characters are not supported")
        if char == " ":
            atoms.append(TextAtom("space", TOKEN_SPACE, 1))
            position += 1
            continue

        cluster = [char]
        position += 1
        while position < len(text) and is_unicode_mark(text[position]):
            cluster.append(text[position])
            position += 1
        width = 0 if all(is_unicode_mark(item) for item in cluster) else 1
        atoms.append(TextAtom("cluster", "".join(cluster), width))
    return atoms


def wrap_atoms(atoms: Sequence[TextAtom], columns: int) -> list[TextAtom]:
    if columns <= 0:
        return list(atoms)
    result: list[TextAtom] = []
    column = 0
    for index, atom in enumerate(atoms):
        if atom.kind == "newline":
            result.append(atom)
            column = 0
            continue
        if atom.kind == "space":
            next_width = 0
            for following in atoms[index + 1 :]:
                if following.kind in ("space", "newline"):
                    break
                next_width += following.width
            if (
                column > 0
                and next_width <= columns
                and column + 1 + next_width > columns
            ):
                result.append(TextAtom("newline", TOKEN_NEWLINE, 0))
                column = 0
            else:
                result.append(atom)
                column += 1
            continue
        if atom.width and column > 0 and column + atom.width > columns:
            result.append(TextAtom("newline", TOKEN_NEWLINE, 0))
            column = 0
        result.append(atom)
        column += atom.width
    return result


def chars_required(atoms: Iterable[TextAtom]) -> set[str]:
    result: set[str] = set()
    for atom in atoms:
        if atom.kind != "cluster":
            continue
        assert isinstance(atom.value, str)
        for char in atom.value:
            if char not in TEXT_TO_TOKEN:
                result.add(char)
    return result


def encoded_token_count(atoms: Iterable[TextAtom]) -> int:
    """Return the encoded token count, excluding the FFFF terminator."""

    count = 0
    for atom in atoms:
        if atom.kind == "cluster":
            assert isinstance(atom.value, str)
            count += len(atom.value)
        else:
            count += 1
    return count


def raw_glyph_tokens_required(atoms: Iterable[TextAtom]) -> set[int]:
    atoms = tuple(atoms)
    result = {
        int(atom.value)
        for atom in atoms
        if atom.kind == "raw" and atom.width and int(atom.value) < 0x00A0
    }
    for atom in atoms:
        if atom.kind != "cluster":
            continue
        assert isinstance(atom.value, str)
        for character in atom.value:
            token = TEXT_TO_TOKEN.get(character)
            if token is not None and token < 0x00A0:
                result.add(token)
    return result


def encode_atoms(
    atoms: Sequence[TextAtom],
    glyph_map: Mapping[str, int],
    token_capacity: int = MESSAGE_TOKEN_CAPACITY,
) -> tuple[int, ...]:
    result: list[int] = []
    for atom in atoms:
        if atom.kind == "newline":
            result.append(TOKEN_NEWLINE)
        elif atom.kind == "space":
            result.append(TOKEN_SPACE)
        elif atom.kind == "raw":
            result.append(int(atom.value))
        elif atom.kind == "cluster":
            assert isinstance(atom.value, str)
            marks = [char for char in atom.value if is_unicode_mark(char)]
            bases = [char for char in atom.value if not is_unicode_mark(char)]
            # The renderer advances after the base. Marks therefore need to be
            # emitted first and are made zero-width by the executable patch.
            for char in marks + bases:
                if char in TEXT_TO_TOKEN:
                    result.append(TEXT_TO_TOKEN[char])
                else:
                    try:
                        result.append(glyph_map[char])
                    except KeyError as exc:
                        raise TranslationValidationError(
                            f"character {char!r} (U+{ord(char):04X}) has no glyph slot"
                        ) from exc
        else:
            raise AssertionError(f"unknown atom kind: {atom.kind}")
    if len(result) + 1 > token_capacity:
        required = len(result) + 1
        excess = required - token_capacity
        if token_capacity == MESSAGE_TOKEN_CAPACITY:
            raise TranslationValidationError(
                f"message needs {required} tokens including FFFF; "
                f"capacity is {MESSAGE_TOKEN_CAPACITY}; exceeds the 0x800-byte "
                f"area by {excess} tokens ({excess * 2} bytes)"
            )
        raise TranslationValidationError(
            f"text needs {required} tokens including FFFF; "
            f"slot capacity is {token_capacity}; exceeds the allocated slot "
            f"by {excess} tokens ({excess * 2} bytes)"
        )
    return tuple(result)


def rebuild_record(record: bytes, tokens: Sequence[int]) -> bytes:
    if len(record) != MESSAGE_RECORD_SIZE:
        raise FormatError("cannot rebuild a record with an unexpected size")
    if len(tokens) + 1 > MESSAGE_TOKEN_CAPACITY:
        required = len(tokens) + 1
        excess = required - MESSAGE_TOKEN_CAPACITY
        raise TranslationValidationError(
            f"message needs {required} tokens including FFFF; exceeds the "
            f"0x800-byte area by {excess} tokens ({excess * 2} bytes)"
        )
    result = bytearray(record)
    encoded = struct.pack(f"<{len(tokens) + 1}H", *tokens, TOKEN_END)
    start = MESSAGE_TEXT_OFFSET
    result[start : start + len(encoded)] = encoded
    return bytes(result)
