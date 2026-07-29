from __future__ import annotations

import random
import struct
from pathlib import Path

from hm_btn_tool.font import (
    FontProfile,
    decode_font_atlas,
    patch_font_atlas,
    render_glyphs,
    signed_rle_decode,
    signed_rle_encode,
)
from hm_btn_tool.profile import (
    FONT_CONTAINER_SIZE,
    FONT_HEIGHT_PIXELS,
    FONT_WIDTH_WORDS,
)


def test_signed_rle_round_trip() -> None:
    randomizer = random.Random(12345)
    values = (
        b"",
        b"\x00" * 300,
        bytes(range(256)) * 3,
        bytes(randomizer.randrange(8) for _ in range(7680)),
    )
    for value in values:
        encoded = signed_rle_encode(value)
        decoded, consumed = signed_rle_decode(encoded, len(value))
        assert decoded == value
        assert consumed == len(encoded)


def test_patch_font_record_and_recompress_losslessly(tmp_path) -> None:
    raw = bytes(FONT_WIDTH_WORDS * 2 * FONT_HEIGHT_PIXELS)
    packed = signed_rle_encode(raw)
    prefix = bytearray(FONT_CONTAINER_SIZE)
    offset = 0x540
    struct.pack_into(
        "<I4H",
        prefix,
        offset,
        len(packed),
        896,
        0,
        FONT_WIDTH_WORDS,
        FONT_HEIGHT_PIXELS,
    )
    prefix[offset + 12 : offset + 12 + len(packed)] = packed

    bdf = tmp_path / "thai.bdf"
    bdf.write_text(
        "\n".join(
            [
                "STARTFONT 2.1",
                "FONT test",
                "SIZE 12 75 75",
                "FONTBOUNDINGBOX 8 12 0 0",
                "STARTPROPERTIES 0",
                "ENDPROPERTIES",
                "CHARS 1",
                "STARTCHAR uni0E01",
                "ENCODING 3585",
                "SWIDTH 500 0",
                "DWIDTH 8 0",
                "BBX 8 8 0 0",
                "BITMAP",
                "7E",
                "42",
                "42",
                "7E",
                "42",
                "42",
                "42",
                "00",
                "ENDCHAR",
                "ENDFONT",
            ]
        ),
        encoding="ascii",
    )
    profile = FontProfile(source_path=str(bdf), baseline=10)
    result = patch_font_atlas(bytes(prefix), {"ก": 0x4A}, profile)
    assert result.glyph_count == 1
    _record, decoded = decode_font_atlas(result.gf_prefix)
    assert decoded == result.atlas_raw
    assert any(decoded)
    assert not [warning for warning in result.warnings if warning.fatal]


def test_bundled_pixel_font_has_core_thai_glyphs() -> None:
    root = Path(__file__).resolve().parents[1]
    profile = FontProfile(
        source_path=str(root / "third_party/thaixfonts/manop/thai6x14.bdf"),
        baseline=10,
    )
    _bitmaps, warnings = render_glyphs("กขคงาเแไิีึืุู็่้๊๋์", profile)
    assert not [warning for warning in warnings if warning.fatal]


def test_tight_cropped_bdf_mark_keeps_original_horizontal_position(
    tmp_path,
) -> None:
    header = "\n".join(
        [
            "STARTFONT 2.1",
            "FONT test",
            "SIZE 12 75 75",
            "FONTBOUNDINGBOX 8 12 0 0",
            "CHARS 2",
            "STARTCHAR base",
            "ENCODING 3585",
            "SWIDTH 500 0",
            "DWIDTH 6 0",
            "BBX 6 1 0 0",
            "BITMAP",
            "FC",
            "ENDCHAR",
        ]
    )
    wide = tmp_path / "wide.bdf"
    tight = tmp_path / "tight.bdf"
    wide.write_text(
        header
        + "\n"
        + "\n".join(
            [
                "STARTCHAR mark",
                "ENCODING 3656",
                "SWIDTH 0 0",
                "DWIDTH 0 0",
                "BBX 6 2 -6 9",
                "BITMAP",
                "04",
                "04",
                "ENDCHAR",
                "ENDFONT",
            ]
        ),
        encoding="ascii",
    )
    tight.write_text(
        header
        + "\n"
        + "\n".join(
            [
                "STARTCHAR mark",
                "ENCODING 3656",
                "SWIDTH 0 0",
                "DWIDTH 0 0",
                "BBX 1 2 -1 9",
                "BITMAP",
                "80",
                "80",
                "ENDCHAR",
                "ENDFONT",
            ]
        ),
        encoding="ascii",
    )

    wide_bitmap, wide_warnings = render_glyphs(
        "\u0e48", FontProfile(source_path=str(wide), baseline=10)
    )
    tight_bitmap, tight_warnings = render_glyphs(
        "\u0e48", FontProfile(source_path=str(tight), baseline=10)
    )

    assert wide_bitmap["\u0e48"].pixels == tight_bitmap["\u0e48"].pixels
    assert not wide_warnings
    assert not tight_warnings


def test_truetype_render_is_monochrome_when_windows_font_exists() -> None:
    font_path = Path("C:/Windows/Fonts/tahoma.ttf")
    if not font_path.is_file():
        return
    bitmaps, _warnings = render_glyphs(
        "ก",
        FontProfile(source_path=str(font_path), font_size=12, baseline=10),
    )
    assert set(value for row in bitmaps["ก"].pixels for value in row) <= {False, True}
