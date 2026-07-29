from __future__ import annotations

import struct

from .errors import FormatError
from .profile import SECTOR_SIZE

_EDC_LUT: list[int] = []
for _index in range(256):
    _value = _index
    for _ in range(8):
        _value = (_value >> 1) ^ ((-(_value & 1)) & 0xD8018001)
    _EDC_LUT.append(_value)

_ECC_FORWARD = [0] * 256
_ECC_BACKWARD = [0] * 256
for _index in range(256):
    _value = _index << 1
    if _value & 0x100:
        _value ^= 0x11D
    _ECC_FORWARD[_index] = _value
    _ECC_BACKWARD[_index ^ _value] = _index


def compute_edc(data: bytes | bytearray | memoryview) -> int:
    value = 0
    for byte in data:
        value = (value >> 8) ^ _EDC_LUT[(value ^ byte) & 0xFF]
    return value


def compute_ecc(
    source: bytes | bytearray | memoryview,
    major_count: int,
    minor_count: int,
    major_mult: int,
    minor_inc: int,
) -> bytes:
    expected = major_count * minor_count
    if len(source) < expected:
        raise ValueError("ECC source is too short")
    destination = bytearray(major_count * 2)
    for major in range(major_count):
        index = (major >> 1) * major_mult + (major & 1)
        ecc_a = 0
        ecc_b = 0
        for _ in range(minor_count):
            value = source[index]
            index += minor_inc
            if index >= expected:
                index -= expected
            ecc_a ^= value
            ecc_b ^= value
            ecc_a = _ECC_FORWARD[ecc_a]
        ecc_a = _ECC_BACKWARD[_ECC_FORWARD[ecc_a] ^ ecc_b]
        destination[major] = ecc_a
        destination[major + major_count] = ecc_a ^ ecc_b
    return bytes(destination)


def repair_mode2_form1_sector(sector: bytes | bytearray) -> bytes:
    if len(sector) != SECTOR_SIZE:
        raise FormatError("raw sector must be exactly 2352 bytes")
    result = bytearray(sector)
    if result[15] != 2 or result[18] & 0x20:
        raise FormatError("EDC/ECC repair only supports Mode 2 Form 1 sectors")
    edc = compute_edc(result[16:2072])
    struct.pack_into("<I", result, 2072, edc)
    address_and_mode = bytes(result[12:16])
    result[12:16] = b"\x00\x00\x00\x00"
    result[2076:2248] = compute_ecc(result[12:2076], 86, 24, 2, 86)
    result[2248:2352] = compute_ecc(result[12:2248], 52, 43, 86, 88)
    result[12:16] = address_and_mode
    return bytes(result)


def verify_mode2_form1_sector(sector: bytes | bytearray) -> bool:
    if len(sector) != SECTOR_SIZE or sector[15] != 2 or sector[18] & 0x20:
        return False
    if struct.unpack_from("<I", sector, 2072)[0] != compute_edc(sector[16:2072]):
        return False
    temporary = bytearray(sector)
    temporary[12:16] = b"\x00\x00\x00\x00"
    expected_p = compute_ecc(temporary[12:2076], 86, 24, 2, 86)
    if bytes(sector[2076:2248]) != expected_p:
        return False
    temporary[2076:2248] = expected_p
    expected_q = compute_ecc(temporary[12:2248], 52, 43, 86, 88)
    return bytes(sector[2248:2352]) == expected_q
