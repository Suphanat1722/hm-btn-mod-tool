from __future__ import annotations

import os
import tempfile
from collections.abc import Iterable
from pathlib import Path
from typing import BinaryIO

from .errors import BuildError, FormatError
from .util import merge_ranges

VCDIFF_MAGIC = b"\xd6\xc3\xc4\x00\x00"
VCD_SOURCE = 0x01
OP_ADD_SIZE_VAR = 1
OP_COPY_SELF_SIZE_VAR = 19


def encode_varint(value: int) -> bytes:
    if value < 0:
        raise ValueError("VCDIFF integers are unsigned")
    digits = [value & 0x7F]
    value >>= 7
    while value:
        digits.append(value & 0x7F)
        value >>= 7
    digits.reverse()
    return bytes(
        digit | (0x80 if index < len(digits) - 1 else 0)
        for index, digit in enumerate(digits)
    )


def decode_varint(stream: BinaryIO) -> int:
    value = 0
    for _ in range(10):
        raw = stream.read(1)
        if not raw:
            raise FormatError("truncated VCDIFF integer")
        value = (value << 7) | (raw[0] & 0x7F)
        if not raw[0] & 0x80:
            return value
    raise FormatError("VCDIFF integer is too long")


def create_vcdiff_patch(
    source_path: Path | str,
    target_path: Path | str,
    patch_path: Path | str,
    changed_ranges: Iterable[tuple[int, int]],
    window_size: int = 8 * 1024 * 1024,
) -> None:
    source = Path(source_path)
    target = Path(target_path)
    output = Path(patch_path)
    if source.stat().st_size != target.stat().st_size:
        raise BuildError("VCDIFF builder currently requires equal-size files")
    size = target.stat().st_size
    ranges = merge_ranges(changed_ranges)
    output.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary_name = tempfile.mkstemp(
        prefix=f".{output.name}.",
        suffix=".tmp",
        dir=output.parent,
    )
    os.close(fd)
    temporary = Path(temporary_name)
    try:
        with (
            target.open("rb") as target_stream,
            temporary.open("wb") as patch_stream,
        ):
            patch_stream.write(VCDIFF_MAGIC)
            range_index = 0
            for window_start in range(0, size, window_size):
                window_end = min(size, window_start + window_size)
                while (
                    range_index < len(ranges) and ranges[range_index][1] <= window_start
                ):
                    range_index += 1
                intersections: list[tuple[int, int]] = []
                cursor = range_index
                while cursor < len(ranges) and ranges[cursor][0] < window_end:
                    start = max(window_start, ranges[cursor][0])
                    end = min(window_end, ranges[cursor][1])
                    if end > start:
                        intersections.append((start, end))
                    cursor += 1
                target_stream.seek(window_start)
                target_window = target_stream.read(window_end - window_start)
                _write_window(
                    patch_stream,
                    window_start,
                    target_window,
                    intersections,
                )
        os.replace(temporary, output)
    finally:
        if temporary.exists():
            temporary.unlink()


def apply_vcdiff_patch(
    source_path: Path | str,
    patch_path: Path | str,
    output_path: Path | str,
) -> None:
    """Apply the RFC 3284 subset emitted by create_vcdiff_patch.

    The generated file uses the standard default code table and is compatible
    with xdelta3/VCDIFF decoders. This decoder is intentionally strict and is
    also used as the build-time round-trip verifier.
    """

    source = Path(source_path)
    patch = Path(patch_path)
    output = Path(output_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary_name = tempfile.mkstemp(
        prefix=f".{output.name}.",
        suffix=".tmp",
        dir=output.parent,
    )
    os.close(fd)
    temporary = Path(temporary_name)
    try:
        with (
            source.open("rb") as source_stream,
            patch.open("rb") as patch_stream,
            temporary.open("wb") as target_stream,
        ):
            if patch_stream.read(len(VCDIFF_MAGIC)) != VCDIFF_MAGIC:
                raise FormatError("unsupported VCDIFF header")
            while marker := patch_stream.read(1):
                indicator = marker[0]
                if indicator != VCD_SOURCE:
                    raise FormatError(
                        f"unsupported VCDIFF window indicator 0x{indicator:02X}"
                    )
                source_size = decode_varint(patch_stream)
                source_position = decode_varint(patch_stream)
                delta_size = decode_varint(patch_stream)
                delta = patch_stream.read(delta_size)
                if len(delta) != delta_size:
                    raise FormatError("truncated VCDIFF window")
                source_stream.seek(source_position)
                source_window = source_stream.read(source_size)
                if len(source_window) != source_size:
                    raise FormatError("VCDIFF source window exceeds source file")
                target_stream.write(_decode_window(delta, source_window))
        os.replace(temporary, output)
    finally:
        if temporary.exists():
            temporary.unlink()


def _write_window(
    stream: BinaryIO,
    window_start: int,
    target: bytes,
    changed_ranges: list[tuple[int, int]],
) -> None:
    data = bytearray()
    instructions = bytearray()
    addresses = bytearray()
    cursor = window_start
    window_end = window_start + len(target)
    for changed_start, changed_end in changed_ranges:
        if cursor < changed_start:
            length = changed_start - cursor
            instructions.append(OP_COPY_SELF_SIZE_VAR)
            instructions.extend(encode_varint(length))
            addresses.extend(encode_varint(cursor - window_start))
        relative_start = changed_start - window_start
        relative_end = changed_end - window_start
        changed_data = target[relative_start:relative_end]
        if changed_data:
            instructions.append(OP_ADD_SIZE_VAR)
            instructions.extend(encode_varint(len(changed_data)))
            data.extend(changed_data)
        cursor = changed_end
    if cursor < window_end:
        instructions.append(OP_COPY_SELF_SIZE_VAR)
        instructions.extend(encode_varint(window_end - cursor))
        addresses.extend(encode_varint(cursor - window_start))
    payload = (
        encode_varint(len(target))
        + b"\x00"
        + encode_varint(len(data))
        + encode_varint(len(instructions))
        + encode_varint(len(addresses))
        + data
        + instructions
        + addresses
    )
    stream.write(bytes([VCD_SOURCE]))
    stream.write(encode_varint(len(target)))
    stream.write(encode_varint(window_start))
    stream.write(encode_varint(len(payload)))
    stream.write(payload)


def _decode_window(delta: bytes, source: bytes) -> bytes:
    from io import BytesIO

    stream = BytesIO(delta)
    target_size = decode_varint(stream)
    if stream.read(1) != b"\x00":
        raise FormatError("compressed VCDIFF sections are unsupported")
    data_size = decode_varint(stream)
    instruction_size = decode_varint(stream)
    address_size = decode_varint(stream)
    data = BytesIO(stream.read(data_size))
    instructions = BytesIO(stream.read(instruction_size))
    addresses = BytesIO(stream.read(address_size))
    if stream.read(1):
        raise FormatError("unexpected bytes after VCDIFF sections")
    output = bytearray()
    while len(output) < target_size:
        raw_opcode = instructions.read(1)
        if not raw_opcode:
            raise FormatError("VCDIFF instruction stream ended early")
        opcode = raw_opcode[0]
        length = decode_varint(instructions)
        if opcode == OP_ADD_SIZE_VAR:
            value = data.read(length)
            if len(value) != length:
                raise FormatError("VCDIFF ADD data ended early")
            output.extend(value)
        elif opcode == OP_COPY_SELF_SIZE_VAR:
            address = decode_varint(addresses)
            end = address + length
            if end > len(source):
                raise FormatError("VCDIFF COPY exceeds its source window")
            output.extend(source[address:end])
        else:
            raise FormatError(f"unsupported VCDIFF opcode {opcode}")
    if len(output) != target_size:
        raise FormatError("VCDIFF window expands beyond its declared size")
    if data.read(1) or instructions.read(1) or addresses.read(1):
        raise FormatError("unused bytes remain in a VCDIFF section")
    return bytes(output)
