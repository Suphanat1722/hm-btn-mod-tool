from __future__ import annotations

import json
import struct
from dataclasses import replace
from types import SimpleNamespace

import pytest
from PIL import Image

from hm_btn_tool.archive import ArchiveMember
from hm_btn_tool.errors import GraphicsError
from hm_btn_tool.font import signed_rle_encode
from hm_btn_tool.graphics import (
    GENERIC_RLE_8BPP_CODEC,
    GenericUploadRleCodec,
    GraphicsManifest,
    RleVram4bppCodec,
    TimCodec,
    decode_asset_indices,
    export_graphics,
    export_graphics_composites,
    import_graphic_override,
    prepare_graphic_overrides,
    save_graphics_manifest,
)
from hm_btn_tool.profile import ROM_SHA256


class MemoryDisc:
    def __init__(self, data: bytes):
        self.data = data

    def read_logical(self, _lba: int, offset: int, size: int) -> bytes:
        return self.data[offset : offset + size]


def _fixture():
    palette_words = tuple(range(16))
    palette = struct.pack(
        "<8H16H",
        0x100D,
        0,
        32,
        0x0600,
        320,
        240,
        16,
        1,
        *palette_words,
    )
    raw = bytes(16)
    packed = signed_rle_encode(raw)
    record = struct.pack("<I4H", len(packed), 64, 32, 2, 4) + packed
    record += bytes((-len(record)) % 4)
    data = palette + record
    member = ArchiveMember(1, "fixture.bin", 0, len(data))
    layout = SimpleNamespace(
        a_file=SimpleNamespace(lba=0),
        members=(ArchiveMember(0, "unused.bin", 0, 0), member),
    )
    assets = RleVram4bppCodec().probe(data, 1, member.name)
    manifest = GraphicsManifest(1, "test", ROM_SHA256, assets, ())
    return MemoryDisc(data), layout, manifest, assets[0], data[48:]


def test_proven_rle_4bpp_codec_round_trip() -> None:
    _disc, _layout, _manifest, asset, allocated = _fixture()
    assert (asset.width, asset.height) == (8, 4)
    assert asset.pixel_format == "indexed4"
    assert decode_asset_indices(allocated, asset) == bytes(32)


def test_export_import_unchanged_png_is_byte_identical(tmp_path) -> None:
    disc, layout, manifest, asset, allocated = _fixture()
    manifest_path = tmp_path / "manifest.json"
    overrides_path = tmp_path / "overrides.json"
    save_graphics_manifest(manifest_path, manifest)
    paths = export_graphics(
        disc,
        layout,
        manifest,
        tmp_path / "exports",
        asset_ids=(asset.asset_id,),
    )
    import_graphic_override(
        disc,
        layout,
        manifest_path,
        asset.asset_id,
        paths[0],
        overrides_path,
    )
    prepared = prepare_graphic_overrides(disc, layout, manifest_path, overrides_path)
    assert len(prepared) == 1
    assert prepared[0].patch_data == allocated


def test_import_rejects_wrong_dimensions_and_capacity_overflow(tmp_path) -> None:
    disc, layout, manifest, asset, _allocated = _fixture()
    manifest_path = tmp_path / "manifest.json"
    overrides_path = tmp_path / "overrides.json"
    save_graphics_manifest(manifest_path, manifest)
    exported = export_graphics(
        disc,
        layout,
        manifest,
        tmp_path / "exports",
        asset_ids=(asset.asset_id,),
    )[0]

    with Image.open(exported) as source:
        wrong = source.resize((4, 4))
        wrong_path = tmp_path / "wrong.png"
        wrong.save(wrong_path)
    with pytest.raises(GraphicsError, match="expected 8x4"):
        import_graphic_override(
            disc,
            layout,
            manifest_path,
            asset.asset_id,
            wrong_path,
            overrides_path,
        )

    with Image.open(exported) as source:
        edited = source.copy()
        edited.putdata(bytes(index % 16 for index in range(32)))
        noisy_path = tmp_path / "noisy.png"
        edited.save(noisy_path)
    with pytest.raises(GraphicsError, match="compressed bytes; capacity"):
        import_graphic_override(
            disc,
            layout,
            manifest_path,
            asset.asset_id,
            noisy_path,
            overrides_path,
        )


def test_8bpp_rle_and_unknown_flag_classification(tmp_path) -> None:
    palette = struct.pack(
        "<8H256H",
        0x100D,
        2,
        512,
        0x0600,
        0,
        200,
        256,
        1,
        *range(256),
    )
    raw = bytes(range(16))
    packed = signed_rle_encode(raw)
    record = struct.pack("<I4H", (1 << 24) | len(packed), 100, 20, 2, 4) + packed
    record += bytes((-len(record)) % 4)
    asset = RleVram4bppCodec().probe(palette + record, 7, "eight.bin")[0]
    assert asset.status == "editable"
    assert asset.bits_per_pixel == 8
    assert (asset.width, asset.height) == (4, 4)
    assert decode_asset_indices(record, asset) == raw
    eight_data = palette + record
    eight_layout = SimpleNamespace(
        a_file=SimpleNamespace(lba=0),
        members=tuple(
            ArchiveMember(index, f"unused-{index}", 0, 0) for index in range(7)
        )
        + (ArchiveMember(7, "eight.bin", 0, len(eight_data)),),
    )
    eight_manifest = GraphicsManifest(2, "test", ROM_SHA256, (asset,), ())
    eight_manifest_path = tmp_path / "eight-manifest.json"
    eight_overrides_path = tmp_path / "eight-overrides.json"
    save_graphics_manifest(eight_manifest_path, eight_manifest)
    exported = export_graphics(
        MemoryDisc(eight_data),
        eight_layout,
        eight_manifest,
        tmp_path / "eight-export",
        asset_ids=(asset.asset_id,),
    )[0]
    with Image.open(exported) as source:
        edited = source.copy()
        pixels = bytearray(source.tobytes())
        pixels[0] = 15
        edited.putdata(pixels)
        edited_path = tmp_path / "eight-edited.png"
        edited.save(edited_path)
    import_graphic_override(
        MemoryDisc(eight_data),
        eight_layout,
        eight_manifest_path,
        asset.asset_id,
        edited_path,
        eight_overrides_path,
    )
    prepared = prepare_graphic_overrides(
        MemoryDisc(eight_data),
        eight_layout,
        eight_manifest_path,
        eight_overrides_path,
    )[0]
    assert prepared.patch_data != record
    assert decode_asset_indices(prepared.patch_data, asset)[0] == 15

    palette4 = struct.pack(
        "<8H16H",
        0x100D,
        0,
        32,
        0x0600,
        320,
        240,
        16,
        1,
        *range(16),
    )
    raw4 = bytes(16)
    packed4 = signed_rle_encode(raw4)
    candidate_record = (
        struct.pack("<I4H", (8 << 24) | len(packed4), 64, 32, 2, 4) + packed4
    )
    candidate_record += bytes((-len(candidate_record)) % 4)
    candidate = RleVram4bppCodec().probe(
        palette4 + candidate_record, 7, "candidate.bin"
    )[0]
    assert candidate.status == "candidate-readonly"
    candidate_manifest = GraphicsManifest(2, "test", ROM_SHA256, (candidate,), ())
    candidate_manifest_path = tmp_path / "candidate-manifest.json"
    save_graphics_manifest(candidate_manifest_path, candidate_manifest)
    candidate_layout = SimpleNamespace(
        a_file=SimpleNamespace(lba=0),
        members=tuple(
            ArchiveMember(index, f"unused-{index}", 0, 0) for index in range(7)
        )
        + (ArchiveMember(7, "candidate.bin", 0, len(palette4 + candidate_record)),),
    )
    with pytest.raises(GraphicsError, match="not editable"):
        import_graphic_override(
            MemoryDisc(palette4 + candidate_record),
            candidate_layout,
            candidate_manifest_path,
            candidate.asset_id,
            tmp_path / "candidate.png",
            tmp_path / "overrides.json",
        )


def test_generic_upload_rle_is_exportable_but_not_editable(tmp_path) -> None:
    palette_words = tuple(range(256))
    palette = struct.pack(
        "<I4H256H",
        (6 << 24) | 512,
        320,
        510,
        256,
        1,
        *palette_words,
    )
    raw = bytes(range(16))
    packed = signed_rle_encode(raw)
    record = struct.pack("<I4H", (1 << 24) | len(packed), 576, 256, 2, 4) + packed
    raw2 = bytes(reversed(range(16)))
    packed2 = signed_rle_encode(raw2)
    record2 = struct.pack("<I4H", (1 << 24) | len(packed2), 580, 260, 2, 4) + packed2
    padding = bytes((-(len(palette) + len(record))) % 4)
    data = palette + record + padding + record2
    assets = GenericUploadRleCodec().probe(data, 1, "generic.bin")
    assert len(assets) == 2
    asset, shared = assets
    assert asset.codec == GENERIC_RLE_8BPP_CODEC
    assert asset.status == "candidate-readonly"
    assert asset.confidence == "strong-candidate"
    assert (asset.width, asset.height) == (4, 4)
    assert decode_asset_indices(record, asset) == raw
    assert shared.palette_offset == asset.palette_offset
    assert shared.group_id == asset.group_id
    assert decode_asset_indices(record2, shared) == raw2
    assert any("reuses the preceding CLUT" in item for item in shared.evidence)

    layout = SimpleNamespace(
        a_file=SimpleNamespace(lba=0),
        members=(
            ArchiveMember(0, "unused.bin", 0, 0),
            ArchiveMember(1, "generic.bin", 0, len(data)),
        ),
    )
    manifest = GraphicsManifest(2, "test", ROM_SHA256, (asset,), ())
    manifest_path = tmp_path / "generic-manifest.json"
    save_graphics_manifest(manifest_path, manifest)
    exported = export_graphics(
        MemoryDisc(data),
        layout,
        manifest,
        tmp_path / "generic-export",
        asset_ids=(asset.asset_id,),
    )
    assert len(exported) == 1
    assert exported[0].is_file()
    with pytest.raises(GraphicsError, match="not editable"):
        import_graphic_override(
            MemoryDisc(data),
            layout,
            manifest_path,
            asset.asset_id,
            exported[0],
            tmp_path / "generic-overrides.json",
        )


def test_standard_indexed_tim_codec_round_trip(tmp_path) -> None:
    palette_words = tuple(range(16))
    palette_block = struct.pack("<I4H", 44, 320, 0, 16, 1) + struct.pack(
        "<16H", *palette_words
    )
    raw = bytes(range(16))
    image_block = struct.pack("<I4H", 28, 320, 1, 2, 4) + raw
    tim = struct.pack("<2I", 0x10, 0x08) + palette_block + image_block
    asset = TimCodec().probe(tim, 16, "ObjCg/Slp.Bin")[0]
    assert asset.status == "editable"
    assert (asset.width, asset.height) == (8, 4)
    assert decode_asset_indices(tim, asset) == bytes(
        value for byte in raw for value in (byte & 15, byte >> 4)
    )
    layout = SimpleNamespace(
        a_file=SimpleNamespace(lba=0),
        members=tuple(
            ArchiveMember(index, f"unused-{index}", 0, 0) for index in range(16)
        )
        + (ArchiveMember(16, "ObjCg/Slp.Bin", 0, len(tim)),),
    )
    manifest = GraphicsManifest(2, "test", ROM_SHA256, (asset,), ())
    manifest_path = tmp_path / "tim-manifest.json"
    overrides_path = tmp_path / "tim-overrides.json"
    save_graphics_manifest(manifest_path, manifest)
    exported = export_graphics(
        MemoryDisc(tim),
        layout,
        manifest,
        tmp_path / "tim-export",
        asset_ids=(asset.asset_id,),
    )[0]
    import_graphic_override(
        MemoryDisc(tim),
        layout,
        manifest_path,
        asset.asset_id,
        exported,
        overrides_path,
    )
    prepared = prepare_graphic_overrides(
        MemoryDisc(tim), layout, manifest_path, overrides_path
    )
    assert prepared[0].patch_data == tim


def test_contact_sheet_and_vram_composite_export(tmp_path) -> None:
    disc, layout, manifest, _asset, _allocated = _fixture()
    paths = export_graphics_composites(
        disc,
        layout,
        manifest,
        tmp_path,
        archive_member="fixture.bin",
    )
    assert any("contact-sheet" in path.name for path in paths)
    assert any("__vram-" in path.name for path in paths)
    assert all(path.is_file() for path in paths)


def test_import_can_fan_out_to_identical_occurrences(tmp_path) -> None:
    disc, layout, manifest, asset, allocated = _fixture()
    original_data = disc.data
    second_offset = len(original_data)
    second = replace(
        asset,
        asset_id="m01_00000040",
        record_offset=second_offset,
        group_id="g01_00000040",
        occurrence_index=1,
    )
    data = original_data + allocated
    member = ArchiveMember(1, "fixture.bin", 0, len(data))
    layout = SimpleNamespace(
        a_file=SimpleNamespace(lba=0),
        members=(ArchiveMember(0, "unused.bin", 0, 0), member),
    )
    manifest = GraphicsManifest(2, "test", ROM_SHA256, (asset, second), ())
    manifest_path = tmp_path / "manifest.json"
    overrides_path = tmp_path / "overrides.json"
    save_graphics_manifest(manifest_path, manifest)
    exported = export_graphics(
        MemoryDisc(data),
        layout,
        manifest,
        tmp_path / "exports",
        asset_ids=(asset.asset_id,),
    )[0]
    import_graphic_override(
        MemoryDisc(data),
        layout,
        manifest_path,
        asset.asset_id,
        exported,
        overrides_path,
        apply_to_identical=True,
    )
    value = json.loads(overrides_path.read_text(encoding="utf-8"))
    assert {item["asset_id"] for item in value["overrides"]} == {
        asset.asset_id,
        second.asset_id,
    }
