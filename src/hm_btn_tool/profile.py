from __future__ import annotations

from dataclasses import dataclass

from ._version import __version__

APP_NAME = "HM BTN Mod Tool"
VERSION = __version__

ROM_SHA256 = "41f81532a5fd70d6f79e7b5750513c35eee732d5e31ba144a1db7e90d84d97de"
ROM_SIZE = 213_954_384
SECTOR_SIZE = 2352
USER_DATA_OFFSET = 24
USER_DATA_SIZE = 2048
EXPECTED_SECTOR_COUNT = 90_967

EXECUTABLE_NAME = "SLUS_011.15"
EXECUTABLE_SHA256 = "34e3b35dcd3fb1cd9a7d4813b8a9ef987915826e3d436f1908ecbe2d4fdf1444"
EXECUTABLE_SIZE = 323_584
EXECUTABLE_LOAD_ADDRESS = 0x80010000

A_FILE_NAME = "A_FILE.BIN"
A_FILE_SIZE = 133_935_104
HDT_NAME = "A_FILE.HDT"
HDT_SHA256 = "0cae44d6bdb29e078a182d7cd9a780c21e35dc54f55eb94c2d9ea8deb20c82dd"
HDT_SIZE = 132

ARCHIVE_NAMES = (
    "objcg/gf.bin",
    "objcg/face.bin",
    "objcg/messege0.bin",
    "objcg/messege1.bin",
    "objcg/messege2.bin",
    "objcg/messege3.bin",
    "objcg/messege4.bin",
    "data/font/Font_all.tex",
    "obj/DEBUG.bin",
    "objcg/sound.stm",
    "obj/PdaSamp.bin",
    "obj/GF_FARM.bin",
    "objcg/event_s.bin",
    "objcg/evch.bin",
    "ObjCg/Status.Bin",
    "Obj/saveload.bin",
    "ObjCg/Slp.Bin",
    "Obj/GF_MG1.Bin",
    "ObjCg/MG1.Bin",
    "Obj/GF_MG2.Bin",
    "ObjCg/MG2.Bin",
    "Obj/GF_MG3.Bin",
    "ObjCg/MG3.Bin",
    "Obj/GF_MG4.Bin",
    "ObjCg/MG4.Bin",
    "Obj/GF_MG5.Bin",
    "ObjCg/MG5.Bin",
    "Obj/GF_TITLE.Bin",
    "Obj/GF_STAFF.Bin",
    "ObjCg/MesEv.Bin",
    "Obj/GF_swind.bin",
    "Obj/gf_mcard.bin",
)

MESSAGE_ARCHIVE_INDICES = (2, 3, 4, 5, 6)
MESSAGE_RECORD_SIZE = 0x2000
MESSAGE_TEXT_OFFSET = 0x1800
MESSAGE_TEXT_SIZE = 0x800
MESSAGE_TOKEN_CAPACITY = MESSAGE_TEXT_SIZE // 2
MESSAGE_RECORD_COUNTS = (1850, 2061, 651, 1393, 56)
MESSAGE_TOTAL = sum(MESSAGE_RECORD_COUNTS)

FONT_CONTAINER_SIZE = 0x2000
FONT_VRAM_X = 896
FONT_VRAM_Y = 0
FONT_WIDTH_WORDS = 32
FONT_WIDTH_PIXELS = 128
FONT_HEIGHT_PIXELS = 120
GLYPH_WIDTH = 8
GLYPH_HEIGHT = 12
GLYPH_COLUMNS = 16
GLYPH_COUNT = 160
FONT_PALETTE_INDEX = 1

# The USA game loads glyph tokens 0x00..0x9F from this atlas. Keep every
# Latin letter and digit in its original slot so menus and untranslated UI
# remain readable. The remaining non-mark slots are available to the dynamic
# allocator, which will additionally exclude punctuation and game-icon tokens
# that the selected CSV still references.
_LATIN_AND_DIGIT_SLOTS = frozenset(
    (*range(0x00, 0x1A), *range(0x20, 0x3A), *range(0x40, 0x4A))
)
BASE_GLYPH_SLOTS = tuple(
    token for token in range(0x00, 0x93) if token not in _LATIN_AND_DIGIT_SLOTS
)
MARK_GLYPH_SLOTS = tuple(range(0x93, 0xA0))


@dataclass(frozen=True)
class ExecutablePatchProfile:
    hook_address: int
    hook_expected: bytes
    hook_replacement: bytes
    helper_address: int
    helper_expected: bytes
    helper_replacement: bytes


def _word(value: int) -> bytes:
    return value.to_bytes(4, "little")


# The helper replaces an unreferenced PsyQ revision string. For normal glyphs it
# restores the two values loaded by the original code. For 0x93..0x9F it sets
# v1=-8, so the three original advance instructions store the unchanged x.
_helper_words = (
    0x96020000,  # lhu   v0, 0(s0)
    0x00000000,  # nop   (R3000A load delay)
    0x2442FF6D,  # addiu v0, v0, -0x93
    0x2C42000D,  # sltiu v0, v0, 0x0d
    0x10400004,  # beq   v0, zero, normal
    0x00000000,  # nop
    0x97820204,  # lhu   v0, 0x204(gp)
    0x03E00008,  # jr    ra
    0x2403FFF8,  # addiu v1, zero, -8 (delay slot)
    0x97820204,  # normal: lhu v0, 0x204(gp)
    0x97830044,  # lhu   v1, 0x44(gp)
    0x03E00008,  # jr    ra
    0x00000000,  # nop
)

USA_EXECUTABLE_PATCH = ExecutablePatchProfile(
    hook_address=0x80018FB8,
    hook_expected=bytes.fromhex("04 02 82 97 44 00 83 97"),
    hook_replacement=_word(0x0C004160) + _word(0),
    helper_address=0x80010580,
    helper_expected=(b"$Id: intr.c,v 1.75 1997/02/07 09:00:36 makoto Exp $\x00"),
    helper_replacement=b"".join(_word(value) for value in _helper_words),
)
