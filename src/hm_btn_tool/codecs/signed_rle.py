from __future__ import annotations

from ..errors import FormatError


def decode_signed_rle(data: bytes, expected_size: int) -> tuple[bytes, int]:
    output = bytearray()
    position = 0
    while len(output) < expected_size:
        if position >= len(data):
            raise FormatError("RLE stream ended before the expected output size")
        control = data[position]
        position += 1
        control = control - 256 if control >= 128 else control
        if control > 0:
            if position >= len(data):
                raise FormatError("RLE repeat command has no value")
            output.extend([data[position]] * control)
            position += 1
        elif control < 0:
            count = -control
            end = position + count
            if end > len(data):
                raise FormatError("RLE literal command exceeds its input")
            output.extend(data[position:end])
            position = end
        else:
            raise FormatError("RLE control byte 0 is invalid")
        if len(output) > expected_size:
            raise FormatError("RLE stream expands beyond the expected output size")
    return bytes(output), position


def encode_signed_rle(data: bytes) -> bytes:
    output = bytearray()
    position = 0
    size = len(data)
    while position < size:
        run = 1
        while (
            position + run < size
            and data[position + run] == data[position]
            and run < 127
        ):
            run += 1
        if run >= 3:
            output.append(run)
            output.append(data[position])
            position += run
            continue
        literal_start = position
        position += run
        while position < size and position - literal_start < 128:
            next_run = 1
            while (
                position + next_run < size
                and data[position + next_run] == data[position]
                and next_run < 127
            ):
                next_run += 1
            if next_run >= 3 or position - literal_start + next_run > 128:
                break
            position += next_run
        literal_size = position - literal_start
        output.append((-literal_size) & 0xFF)
        output.extend(data[literal_start:position])
    return bytes(output)


# Compatibility names used by the 0.5.x modules.
signed_rle_decode = decode_signed_rle
signed_rle_encode = encode_signed_rle
