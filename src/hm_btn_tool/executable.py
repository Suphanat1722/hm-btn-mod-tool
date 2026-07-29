from __future__ import annotations

import struct
from dataclasses import dataclass

from .errors import FormatError
from .profile import (
    EXECUTABLE_LOAD_ADDRESS,
    USA_EXECUTABLE_PATCH,
    ExecutablePatchProfile,
)


@dataclass(frozen=True)
class ExecutablePatchResult:
    data: bytes
    hook_file_offset: int
    helper_file_offset: int


def runtime_to_file_offset(executable: bytes, address: int) -> int:
    if executable[:8] != b"PS-X EXE":
        raise FormatError("SLUS_011.15 does not have a PS-X EXE header")
    load_address = struct.unpack_from("<I", executable, 0x18)[0]
    payload_size = struct.unpack_from("<I", executable, 0x1C)[0]
    if load_address != EXECUTABLE_LOAD_ADDRESS:
        raise FormatError(f"unexpected executable load address 0x{load_address:08X}")
    relative = address - load_address
    if relative < 0 or relative >= payload_size:
        raise FormatError(f"runtime address 0x{address:08X} is outside the EXE")
    return 0x800 + relative


def apply_zero_width_patch(
    executable: bytes,
    profile: ExecutablePatchProfile = USA_EXECUTABLE_PATCH,
    letter_spacing: int = 0,
) -> ExecutablePatchResult:
    result = bytearray(executable)
    hook_offset = runtime_to_file_offset(executable, profile.hook_address)
    helper_offset = runtime_to_file_offset(executable, profile.helper_address)
    hook_actual = bytes(result[hook_offset : hook_offset + len(profile.hook_expected)])
    helper_actual = bytes(
        result[helper_offset : helper_offset + len(profile.helper_expected)]
    )
    if hook_actual != profile.hook_expected:
        raise FormatError(
            "renderer hook bytes do not match the USA patch profile: "
            f"{hook_actual.hex()}"
        )
    if helper_actual != profile.helper_expected:
        raise FormatError(
            "renderer helper cave bytes do not match the USA patch profile: "
            f"{helper_actual.hex()}"
        )
    if len(profile.helper_replacement) != len(profile.helper_expected):
        raise AssertionError("helper patch must preserve executable size")
    if not -4 <= letter_spacing <= 4:
        raise FormatError("letter spacing adjustment must be in the range -4..4")
    helper_replacement = bytearray(profile.helper_replacement)
    if letter_spacing:
        # The normal return path has a free branch delay slot. Adjust v1 there;
        # the zero-width combining-mark return path remains unchanged.
        spacing_word = 0x24630000 | (letter_spacing & 0xFFFF)
        struct.pack_into(
            "<I", helper_replacement, len(helper_replacement) - 4, spacing_word
        )
    result[hook_offset : hook_offset + len(profile.hook_replacement)] = (
        profile.hook_replacement
    )
    result[helper_offset : helper_offset + len(profile.helper_replacement)] = (
        helper_replacement
    )
    return ExecutablePatchResult(
        data=bytes(result),
        hook_file_offset=hook_offset,
        helper_file_offset=helper_offset,
    )
