from __future__ import annotations

import hashlib
import struct
from collections import Counter

import pytest

from hm_btn_tool.archive import inspect_game_layout
from hm_btn_tool.disc import RawMode2Disc
from hm_btn_tool.ecc import repair_mode2_form1_sector, verify_mode2_form1_sector
from hm_btn_tool.executable import apply_zero_width_patch
from hm_btn_tool.font import decode_font_atlas, signed_rle_decode, signed_rle_encode
from hm_btn_tool.graphics import (
    GENERIC_RLE_4BPP_CODEC,
    GENERIC_RLE_8BPP_CODEC,
    RLE_4BPP_CODEC,
    RLE_8BPP_CODEC,
    TIM_CODEC,
    decode_asset_indices,
    scan_graphics,
)
from hm_btn_tool.profile import MESSAGE_RECORD_COUNTS, MESSAGE_TOTAL, ROM_SHA256
from hm_btn_tool.text import iter_messages

pytestmark = pytest.mark.rom


def test_supported_rom_layout_and_message_ids_are_stable(rom_path) -> None:
    disc = RawMode2Disc(rom_path)
    inspection = disc.inspect()
    layout = inspect_game_layout(disc, inspection.files)
    messages = list(iter_messages(disc, layout))
    assert inspection.sha256 == ROM_SHA256
    assert (
        tuple(member.size // 0x2000 for member in layout.message_members)
        == MESSAGE_RECORD_COUNTS
    )
    assert len(messages) == MESSAGE_TOTAL
    assert messages[0].message_id == "m0_0000"
    assert messages[-1].message_id == "m4_0055"
    assert "You've certainly" in messages[1].source_text
    assert "{NL}" in messages[1].source_text


def test_original_mode2_form1_edc_ecc_is_reproducible(rom_path) -> None:
    disc = RawMode2Disc(rom_path)
    for lba in (16, 24, 182, 65_580, disc.sector_count - 1):
        sector = disc.read_sector(lba)
        assert verify_mode2_form1_sector(sector)
        assert repair_mode2_form1_sector(sector) == sector


def test_real_font_rle_and_usa_executable_patch(rom_path) -> None:
    disc = RawMode2Disc(rom_path)
    inspection = disc.inspect()
    layout = inspect_game_layout(disc, inspection.files)
    gf_prefix = disc.read_logical(layout.a_file.lba, layout.members[0].offset, 0x2000)
    record, raw = decode_font_atlas(gf_prefix)
    repacked = signed_rle_encode(raw)
    decoded, consumed = signed_rle_decode(repacked, len(raw))
    assert decoded == raw
    assert consumed == len(repacked)
    assert record.data_offset + len(repacked) <= 0x2000

    executable = disc.read_iso_file(layout.executable)
    patched = apply_zero_width_patch(executable)
    assert patched.data != executable
    assert len(patched.data) == len(executable)

    tighter = apply_zero_width_patch(executable, letter_spacing=-1)
    assert (
        struct.unpack_from("<I", tighter.data, tighter.helper_file_offset + 48)[0]
        == 0x2463FFFF
    )


def test_proven_graphics_catalog_is_stable(rom_path) -> None:
    disc = RawMode2Disc(rom_path)
    inspection = disc.inspect()
    layout = inspect_game_layout(disc, inspection.files)
    manifest = scan_graphics(disc, layout, tool_version="test")
    assert len(manifest.assets) == 26_138
    assert manifest.supported_count == 9_924
    assert manifest.candidate_count == 16_209
    assert len(manifest.groups) == 8_363
    assert len(manifest.coverage) == 32
    assert manifest.assets[0].asset_id == "m00_00000030"
    assert manifest.assets[0].status == "protected"
    assert Counter((asset.codec, asset.status) for asset in manifest.assets) == {
        (RLE_4BPP_CODEC, "editable"): 4_832,
        (RLE_4BPP_CODEC, "candidate-readonly"): 12,
        (RLE_4BPP_CODEC, "protected"): 1,
        (RLE_8BPP_CODEC, "editable"): 5_080,
        (GENERIC_RLE_4BPP_CODEC, "candidate-readonly"): 15_043,
        (GENERIC_RLE_4BPP_CODEC, "protected"): 4,
        (GENERIC_RLE_8BPP_CODEC, "candidate-readonly"): 1_154,
        (TIM_CODEC, "editable"): 12,
    }
    title = next(asset for asset in manifest.assets if asset.asset_id == "m00_0001c418")
    assert title.codec == GENERIC_RLE_8BPP_CODEC
    assert title.status == "candidate-readonly"
    assert title.confidence == "runtime-verified"
    assert (title.width, title.height) == (256, 136)
    assert title.palette_offset == 0x1C20C
    assert title.palette_sha256 == (
        "a24512aa4ea8608701dfd3a8c2d10f55e0c79dc691555e59e3b41e81b8e051df"
    )
    member = layout.members[title.archive_member_index]
    allocated = disc.read_logical(
        layout.a_file.lba,
        member.offset + title.record_offset,
        title.allocated_size,
    )
    assert hashlib.sha256(decode_asset_indices(allocated, title)).hexdigest() == (
        "faf75b0f20df55f1110624e7736597d1d1a30e48932d108e036b2b0ec69c8e89"
    )
    title_labels = {
        "m00_00023024": (
            (160, 24),
            0x22FF8,
            "59739617ce3cd9b0d4786ee5c34bed21362416a6f7f03225ee4b3a4dae0629a5",
        ),
        "m00_000234e0": (
            (80, 24),
            0x22FF8,
            "6c9f9bcc26d13568b8bcc8398fca4333f60295db9bc6275e89ab22fe9743a032",
        ),
        "m00_00023748": (
            (80, 24),
            0x22FF8,
            "0ff36f4bcfa5cee4e8a939ed96eb8dcc72e41be607f50252d9dfd86af9e1bb22",
        ),
        "m00_000246e0": (
            (256, 24),
            0x246B4,
            "62fdc6212d5ef0dcd378b6af27317a68ad857413a5b66d740c6b5437fd191e55",
        ),
        "m00_00024b8c": (
            (144, 24),
            0x246B4,
            "e52d7b8d3cb33052c8bb63dc311b3bc81ceed432efcac71f975f93ad1cf6ab2a",
        ),
    }
    for asset_id, (dimensions, palette_offset, source_hash) in title_labels.items():
        label = next(asset for asset in manifest.assets if asset.asset_id == asset_id)
        assert (label.width, label.height) == dimensions
        assert label.palette_offset == palette_offset
        assert label.source_sha256 == source_hash
        assert label.status == "candidate-readonly"
    face_assets = [
        asset for asset in manifest.assets if asset.archive_member == "objcg/face.bin"
    ]
    assert len(face_assets) == 274
    assert {(asset.width, asset.height) for asset in face_assets} == {(80, 80)}
    assert all(asset.capacity == 5_604 for asset in face_assets)
