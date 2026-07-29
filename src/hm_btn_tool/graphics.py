"""Catalog and rebuild proven Harvest Moon BTN graphics records."""

from __future__ import annotations

import json
import os
import struct
import tempfile
from collections.abc import Callable, Iterable, Sequence
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, PngImagePlugin

from .archive import GameLayout
from .codecs.signed_rle import signed_rle_decode, signed_rle_encode
from .disc import RawMode2Disc
from .errors import FormatError, GraphicsError, OperationCancelled
from .features.graphics import GraphicsRegistry
from .profile import FONT_CONTAINER_SIZE, MESSAGE_ARCHIVE_INDICES, ROM_SHA256
from .util import atomic_write_json, sha256_bytes, sha256_path

GRAPHICS_SCHEMA_VERSION = 2
OVERRIDES_SCHEMA_VERSION = 1
RLE_4BPP_CODEC = "hm-rle-vram-4bpp-v1"
RLE_8BPP_CODEC = "hm-rle-vram-8bpp-v1"
GENERIC_RLE_4BPP_CODEC = "hm-generic-upload-rle-4bpp-v1"
GENERIC_RLE_8BPP_CODEC = "hm-generic-upload-rle-8bpp-v1"
TIM_CODEC = "psx-tim-v1"
EDITABLE_STATUSES = frozenset(("editable", "supported"))
READABLE_STATUSES = frozenset(("editable", "supported", "candidate-readonly"))
PALETTE_MAGIC = 0x100D
PALETTE_HEADER_SIZE = 16
PALETTE_DATA_SIZE = 32
RLE_HEADER_SIZE = 12
_EXCLUDED_MEMBER_INDICES = frozenset((9, 10))
ProgressCallback = Callable[[str, int, int], None]
CancellationCheck = Callable[[], bool]


@dataclass(frozen=True)
class GraphicAsset:
    asset_id: str
    codec: str
    status: str
    archive_member_index: int
    archive_member: str
    record_offset: int
    packed_size: int
    capacity: int
    width: int
    height: int
    pixel_format: str
    vram_x: int
    vram_y: int
    width_words: int
    palette_offset: int
    palette_x: int
    palette_y: int
    palette_words: tuple[int, ...]
    palette_sha256: str
    source_sha256: str
    bits_per_pixel: int = 4
    header_flags: int = 0
    record_size: int = 0
    group_id: str = ""
    confidence: str = "verified"
    evidence: tuple[str, ...] = ()
    content_sha256: str = ""
    occurrence_index: int = 0
    pixel_data_offset: int = RLE_HEADER_SIZE

    @property
    def allocated_size(self) -> int:
        return self.record_size or (RLE_HEADER_SIZE + self.capacity)


@dataclass(frozen=True)
class UnsupportedGraphicGroup:
    archive_member_index: int
    archive_member: str
    candidate_count: int
    reason: str


@dataclass(frozen=True)
class GraphicGroup:
    group_id: str
    archive_member_index: int
    archive_member: str
    palette_offset: int
    asset_ids: tuple[str, ...]
    status: str


@dataclass(frozen=True)
class GraphicsCoverage:
    archive_member_index: int
    archive_member: str
    member_size: int
    editable_assets: int
    candidate_assets: int
    protected_assets: int
    recognised_bytes: int
    protected_bytes: int
    classification: str
    recognised_ranges: tuple[tuple[int, int], ...] = ()
    protected_ranges: tuple[tuple[int, int], ...] = ()


@dataclass(frozen=True)
class GraphicsManifest:
    schema_version: int
    tool_version: str
    source_rom_sha256: str
    assets: tuple[GraphicAsset, ...]
    unsupported: tuple[UnsupportedGraphicGroup, ...]
    groups: tuple[GraphicGroup, ...] = ()
    coverage: tuple[GraphicsCoverage, ...] = ()

    @property
    def supported_count(self) -> int:
        return sum(asset.status in EDITABLE_STATUSES for asset in self.assets)

    @property
    def candidate_count(self) -> int:
        return sum(asset.status == "candidate-readonly" for asset in self.assets)

    def asset_by_id(self) -> dict[str, GraphicAsset]:
        return {asset.asset_id: asset for asset in self.assets}

    def to_dict(self) -> dict[str, Any]:
        palettes = {
            asset.palette_sha256: struct.pack(
                f"<{len(asset.palette_words)}H", *asset.palette_words
            ).hex()
            for asset in self.assets
        }
        asset_values = []
        for asset in self.assets:
            raw = asdict(asset)
            raw.pop("palette_words")
            raw["evidence"] = list(asset.evidence)
            asset_values.append(raw)
        return {
            "schema_version": self.schema_version,
            "tool_version": self.tool_version,
            "source_rom_sha256": self.source_rom_sha256,
            "supported_asset_count": self.supported_count,
            "candidate_asset_count": self.candidate_count,
            "palettes_rgb555_le": palettes,
            "assets": asset_values,
            "unsupported": [asdict(item) for item in self.unsupported],
            "groups": [
                {**asdict(group), "asset_ids": list(group.asset_ids)}
                for group in self.groups
            ],
            "coverage": [asdict(item) for item in self.coverage],
        }

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> GraphicsManifest:
        schema_version = value.get("schema_version")
        if schema_version not in (1, GRAPHICS_SCHEMA_VERSION):
            raise GraphicsError(
                f"unsupported graphics manifest schema: {schema_version!r}"
            )
        try:
            palettes = value.get("palettes_rgb555_le", {})

            def palette_for(raw: dict[str, Any]) -> tuple[int, ...]:
                if "palette_words" in raw:
                    return tuple(int(item) for item in raw["palette_words"])
                encoded = palettes[raw["palette_sha256"]]
                data = bytes.fromhex(encoded)
                return struct.unpack(f"<{len(data) // 2}H", data)

            assets = tuple(
                GraphicAsset(
                    **{
                        **raw,
                        "palette_words": palette_for(raw),
                        "evidence": tuple(raw.get("evidence", ())),
                    }
                )
                for raw in value["assets"]
            )
            manifest = cls(
                schema_version=int(schema_version),
                tool_version=str(value["tool_version"]),
                source_rom_sha256=str(value["source_rom_sha256"]).lower(),
                assets=assets,
                unsupported=tuple(
                    UnsupportedGraphicGroup(**raw)
                    for raw in value.get("unsupported", [])
                ),
                groups=tuple(
                    GraphicGroup(
                        **{
                            **raw,
                            "asset_ids": tuple(raw["asset_ids"]),
                        }
                    )
                    for raw in value.get("groups", [])
                ),
                coverage=tuple(
                    GraphicsCoverage(
                        **{
                            **raw,
                            "recognised_ranges": tuple(
                                tuple(item) for item in raw.get("recognised_ranges", ())
                            ),
                            "protected_ranges": tuple(
                                tuple(item) for item in raw.get("protected_ranges", ())
                            ),
                        }
                    )
                    for raw in value.get("coverage", [])
                ),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise GraphicsError("graphics manifest has an invalid structure") from exc
        if len(manifest.asset_by_id()) != len(manifest.assets):
            raise GraphicsError("graphics manifest contains duplicate asset IDs")
        return manifest


@dataclass(frozen=True)
class GraphicsOverride:
    asset_id: str
    path: str
    png_sha256: str


@dataclass(frozen=True)
class PreparedGraphicOverride:
    asset: GraphicAsset
    png_path: Path
    patch_data: bytes
    old_sha256: str
    new_sha256: str
    new_packed_size: int


class RleVram4bppCodec:
    """Parse proven CLUT + signed-RLE VRAM upload groups."""

    name = RLE_4BPP_CODEC

    def probe(
        self,
        data: bytes,
        archive_member_index: int,
        archive_member: str,
        *,
        is_cancelled: CancellationCheck | None = None,
    ) -> tuple[GraphicAsset, ...]:
        assets: list[GraphicAsset] = []
        occupied: set[int] = set()
        position = 0
        while position <= len(data) - (PALETTE_HEADER_SIZE + PALETTE_DATA_SIZE):
            _ensure_not_cancelled(is_cancelled)
            palette_offset = data.find(b"\x0d\x10", position)
            if palette_offset < 0:
                break
            position = palette_offset + 2
            if palette_offset % 2:
                continue
            values = struct.unpack_from("<8H", data, palette_offset)
            if not _is_palette_header(values):
                continue
            if palette_offset + PALETTE_HEADER_SIZE + values[2] > len(data):
                continue
            palette_data_size = values[2]
            palette_colour_count = values[6] * values[7]
            bits_per_pixel = 4 if palette_colour_count == 16 else 8
            palette_end = palette_offset + PALETTE_HEADER_SIZE + palette_data_size
            palette_words = struct.unpack_from(
                f"<{palette_colour_count}H",
                data,
                palette_offset + PALETTE_HEADER_SIZE,
            )
            record_offset = palette_end
            group: list[GraphicAsset] = []
            group_id = f"g{archive_member_index:02d}_{palette_offset:08x}"
            while True:
                _ensure_not_cancelled(is_cancelled)
                parsed = _parse_rle_record(data, record_offset)
                if parsed is None:
                    break
                (
                    packed_size,
                    header_flags,
                    x,
                    y,
                    width_words,
                    height,
                    raw,
                ) = parsed
                fixed_end = _fixed_graphics_container_end(
                    archive_member_index,
                    palette_offset,
                    record_offset,
                    len(data),
                )
                allocated_end = fixed_end or _align4(
                    record_offset + RLE_HEADER_SIZE + packed_size
                )
                capacity = allocated_end - record_offset - RLE_HEADER_SIZE
                if record_offset in occupied:
                    group = []
                    break
                expected_flag = 0 if bits_per_pixel == 4 else 1
                status = (
                    "editable"
                    if header_flags == expected_flag
                    else "candidate-readonly"
                )
                pixel_width = width_words * (4 if bits_per_pixel == 4 else 2)
                indices = _unpack_indices(raw, bits_per_pixel)
                source = data[
                    record_offset : record_offset + RLE_HEADER_SIZE + capacity
                ]
                group.append(
                    GraphicAsset(
                        asset_id=f"m{archive_member_index:02d}_{record_offset:08x}",
                        codec=(
                            RLE_4BPP_CODEC if bits_per_pixel == 4 else RLE_8BPP_CODEC
                        ),
                        status=status,
                        archive_member_index=archive_member_index,
                        archive_member=archive_member,
                        record_offset=record_offset,
                        packed_size=packed_size,
                        capacity=capacity,
                        width=pixel_width,
                        height=height,
                        pixel_format=f"indexed{bits_per_pixel}",
                        vram_x=x,
                        vram_y=y,
                        width_words=width_words,
                        palette_offset=palette_offset,
                        palette_x=values[4],
                        palette_y=values[5],
                        palette_words=tuple(palette_words),
                        palette_sha256=sha256_bytes(
                            data[palette_offset + PALETTE_HEADER_SIZE : palette_end]
                        ),
                        source_sha256=sha256_bytes(source),
                        bits_per_pixel=bits_per_pixel,
                        header_flags=header_flags,
                        record_size=RLE_HEADER_SIZE + capacity,
                        group_id=group_id,
                        confidence=(
                            "verified" if status == "editable" else "candidate"
                        ),
                        evidence=(
                            "valid CLUT upload header",
                            "RLE stream decodes to the declared dimensions",
                            "VRAM rectangle is in bounds",
                            (
                                "header flag matches the palette depth"
                                if status == "editable"
                                else "header flag semantics are not proven"
                            ),
                        ),
                        content_sha256=sha256_bytes(
                            data[palette_offset + PALETTE_HEADER_SIZE : palette_end]
                            + indices
                        ),
                    )
                )
                record_offset = allocated_end
                if fixed_end is not None:
                    break
            if group:
                for asset in group:
                    occupied.add(asset.record_offset)
                assets.extend(group)
        return tuple(sorted(assets, key=lambda asset: asset.record_offset))


class TimCodec:
    """Parse standard indexed PlayStation TIM images."""

    name = TIM_CODEC

    def probe(
        self,
        data: bytes,
        archive_member_index: int,
        archive_member: str,
        *,
        is_cancelled: CancellationCheck | None = None,
    ) -> tuple[GraphicAsset, ...]:
        assets: list[GraphicAsset] = []
        position = 0
        occupied_end = 0
        while True:
            _ensure_not_cancelled(is_cancelled)
            offset = data.find(b"\x10\x00\x00\x00", position)
            if offset < 0:
                break
            position = offset + 1
            parsed = _parse_tim(data, offset)
            if parsed is None or offset < occupied_end:
                continue
            (
                record_end,
                bits_per_pixel,
                palette_offset,
                palette_words,
                palette_x,
                palette_y,
                image_data_offset,
                image_data_size,
                x,
                y,
                width_words,
                height,
            ) = parsed
            raw = data[image_data_offset : image_data_offset + image_data_size]
            indices = _unpack_indices(raw, bits_per_pixel)
            asset_id = f"m{archive_member_index:02d}_{offset:08x}"
            source = data[offset:record_end]
            assets.append(
                GraphicAsset(
                    asset_id=asset_id,
                    codec=self.name,
                    status="editable",
                    archive_member_index=archive_member_index,
                    archive_member=archive_member,
                    record_offset=offset,
                    packed_size=image_data_size,
                    capacity=image_data_size,
                    width=width_words * (4 if bits_per_pixel == 4 else 2),
                    height=height,
                    pixel_format=f"indexed{bits_per_pixel}",
                    vram_x=x,
                    vram_y=y,
                    width_words=width_words,
                    palette_offset=palette_offset,
                    palette_x=palette_x,
                    palette_y=palette_y,
                    palette_words=palette_words,
                    palette_sha256=sha256_bytes(
                        struct.pack(f"<{len(palette_words)}H", *palette_words)
                    ),
                    source_sha256=sha256_bytes(source),
                    bits_per_pixel=bits_per_pixel,
                    record_size=record_end - offset,
                    group_id=f"g{archive_member_index:02d}_{offset:08x}",
                    confidence="verified",
                    evidence=(
                        "standard TIM header and flags",
                        "CLUT and image block sizes are exact",
                        "VRAM rectangle is in bounds",
                    ),
                    content_sha256=sha256_bytes(
                        struct.pack(f"<{len(palette_words)}H", *palette_words) + indices
                    ),
                    pixel_data_offset=image_data_offset - offset,
                )
            )
            occupied_end = record_end
            position = record_end
        return tuple(assets)


class GenericUploadRleCodec:
    """Find raw CLUT uploads followed by signed-RLE indexed image uploads."""

    name = "hm-generic-upload-rle-v1"

    def probe(
        self,
        data: bytes,
        archive_member_index: int,
        archive_member: str,
        *,
        is_cancelled: CancellationCheck | None = None,
    ) -> tuple[GraphicAsset, ...]:
        assets: list[GraphicAsset] = []
        signatures = (
            (b"\x20\x00\x00\x06", 16, 4),
            (b"\x00\x02\x00\x06", 256, 8),
        )
        for signature, colour_count, bits_per_pixel in signatures:
            position = 0
            while True:
                _ensure_not_cancelled(is_cancelled)
                palette_offset = data.find(signature, position)
                if palette_offset < 0:
                    break
                position = palette_offset + 1
                if palette_offset % 2:
                    continue
                palette = _parse_raw_palette_upload(data, palette_offset, colour_count)
                if palette is None:
                    continue
                palette_end, palette_x, palette_y, palette_words = palette
                expected_flag = 0 if bits_per_pixel == 4 else 1
                record_offset = palette_end
                palette_data = data[palette_offset + RLE_HEADER_SIZE : palette_end]
                group_id = f"u{archive_member_index:02d}_{palette_offset:08x}"
                record_index = 0
                while True:
                    _ensure_not_cancelled(is_cancelled)
                    parsed = _parse_rle_record(data, record_offset)
                    if parsed is None:
                        break
                    (
                        packed_size,
                        header_flags,
                        x,
                        y,
                        width_words,
                        height,
                        raw,
                    ) = parsed
                    if header_flags != expected_flag:
                        break
                    indices = _unpack_indices(raw, bits_per_pixel)
                    if any(index >= colour_count for index in indices):
                        break
                    record_size = RLE_HEADER_SIZE + packed_size
                    source = data[record_offset : record_offset + record_size]
                    evidence = [
                        "raw CLUT upload header and payload sizes are exact",
                        (
                            "adjacent signed-RLE upload consumes its complete payload"
                            if record_index == 0
                            else "aligned consecutive signed-RLE upload reuses the preceding CLUT"
                        ),
                        "decoded indices fit the associated CLUT",
                        "VRAM rectangles are in bounds",
                        "generic upload family remains export-only",
                    ]
                    if (
                        archive_member_index == 0
                        and palette_offset == 0x1C20C
                        and record_offset == 0x1C418
                    ):
                        evidence.append(
                            "title logo location verified against runtime VRAM uploads"
                        )
                    assets.append(
                        GraphicAsset(
                            asset_id=f"m{archive_member_index:02d}_{record_offset:08x}",
                            codec=(
                                GENERIC_RLE_4BPP_CODEC
                                if bits_per_pixel == 4
                                else GENERIC_RLE_8BPP_CODEC
                            ),
                            status="candidate-readonly",
                            archive_member_index=archive_member_index,
                            archive_member=archive_member,
                            record_offset=record_offset,
                            packed_size=packed_size,
                            capacity=packed_size,
                            width=width_words * (4 if bits_per_pixel == 4 else 2),
                            height=height,
                            pixel_format=f"indexed{bits_per_pixel}",
                            vram_x=x,
                            vram_y=y,
                            width_words=width_words,
                            palette_offset=palette_offset,
                            palette_x=palette_x,
                            palette_y=palette_y,
                            palette_words=palette_words,
                            palette_sha256=sha256_bytes(palette_data),
                            source_sha256=sha256_bytes(source),
                            bits_per_pixel=bits_per_pixel,
                            header_flags=header_flags,
                            record_size=record_size,
                            group_id=group_id,
                            confidence=(
                                "runtime-verified"
                                if archive_member_index == 0
                                and palette_offset == 0x1C20C
                                and record_offset == 0x1C418
                                else "strong-candidate"
                            ),
                            evidence=tuple(evidence),
                            content_sha256=sha256_bytes(palette_data + indices),
                        )
                    )
                    record_end = record_offset + record_size
                    next_offset = (record_end + 3) & ~3
                    if any(data[record_end:next_offset]):
                        break
                    record_offset = next_offset
                    record_index += 1
        return tuple(sorted(assets, key=lambda asset: asset.record_offset))


def default_graphics_registry() -> GraphicsRegistry:
    registry = GraphicsRegistry()
    registry.register(RleVram4bppCodec())
    registry.register(TimCodec())
    registry.register(GenericUploadRleCodec())
    return registry


def scan_graphics(
    disc: RawMode2Disc,
    layout: GameLayout,
    *,
    tool_version: str,
    progress: ProgressCallback | None = None,
    is_cancelled: CancellationCheck | None = None,
) -> GraphicsManifest:
    notify = progress or (lambda _stage, _current, _total: None)
    registry = default_graphics_registry()
    assets: list[GraphicAsset] = []
    unsupported: list[UnsupportedGraphicGroup] = []
    coverage: list[GraphicsCoverage] = []
    members = list(layout.members)
    notify("scan-images", 0, len(members))
    for current, member in enumerate(members, start=1):
        _ensure_not_cancelled(is_cancelled)
        protected_bytes = _member_protected_bytes(member.index, member.size)
        if member.index in _EXCLUDED_MEMBER_INDICES:
            reason = "audio/sample archive; intentionally excluded from image probing"
            unsupported.append(
                UnsupportedGraphicGroup(member.index, member.name, 0, reason)
            )
            coverage.append(
                GraphicsCoverage(
                    member.index,
                    member.name,
                    member.size,
                    0,
                    0,
                    0,
                    0,
                    protected_bytes,
                    "excluded-audio",
                    (),
                    (),
                )
            )
            notify("scan-images", current, len(members))
            continue
        data = disc.read_logical(layout.a_file.lba, member.offset, member.size)
        member_assets: list[GraphicAsset] = []
        for codec in registry.codecs:
            member_assets.extend(
                codec.probe(
                    data,
                    member.index,
                    member.name,
                    is_cancelled=is_cancelled,
                )
            )
        member_assets = _deduplicate_assets(member_assets)
        if member.index == 0:
            member_assets = [
                replace(asset, status="protected")
                if asset.record_offset < FONT_CONTAINER_SIZE
                else asset
                for asset in member_assets
            ]
        assets.extend(member_assets)
        if not member_assets:
            unsupported.append(
                UnsupportedGraphicGroup(
                    member.index,
                    member.name,
                    0,
                    _unsupported_member_reason(member.index, member.name),
                )
            )
        ranges = [
            (
                min(asset.palette_offset, asset.record_offset),
                asset.record_offset + asset.allocated_size,
            )
            for asset in member_assets
        ]
        coverage.append(
            GraphicsCoverage(
                member.index,
                member.name,
                member.size,
                sum(asset.status in EDITABLE_STATUSES for asset in member_assets),
                sum(asset.status == "candidate-readonly" for asset in member_assets),
                sum(asset.status == "protected" for asset in member_assets),
                _range_total(ranges),
                protected_bytes,
                (
                    "mixed-content"
                    if member_assets
                    else _member_classification(member.index, member.name)
                ),
                _merge_ranges(ranges),
                _member_protected_ranges(member.index, member.size),
            )
        )
        notify("scan-images", current, len(members))
    assets.sort(key=lambda asset: (asset.archive_member_index, asset.record_offset))
    occurrences: dict[str, int] = {}
    indexed_assets: list[GraphicAsset] = []
    for asset in assets:
        occurrence = occurrences.get(asset.content_sha256, 0)
        occurrences[asset.content_sha256] = occurrence + 1
        indexed_assets.append(replace(asset, occurrence_index=occurrence))
    assets = indexed_assets
    _validate_non_overlapping_assets(assets)
    grouped: dict[str, list[GraphicAsset]] = {}
    for asset in assets:
        grouped.setdefault(asset.group_id or asset.asset_id, []).append(asset)
    groups = tuple(
        GraphicGroup(
            group_id,
            values[0].archive_member_index,
            values[0].archive_member,
            values[0].palette_offset,
            tuple(asset.asset_id for asset in values),
            _group_status(values),
        )
        for group_id, values in sorted(grouped.items())
    )
    return GraphicsManifest(
        schema_version=GRAPHICS_SCHEMA_VERSION,
        tool_version=tool_version,
        source_rom_sha256=ROM_SHA256,
        assets=tuple(assets),
        unsupported=tuple(unsupported),
        groups=groups,
        coverage=tuple(coverage),
    )


def save_graphics_manifest(path: Path | str, manifest: GraphicsManifest) -> None:
    atomic_write_json(Path(path), manifest.to_dict())


def load_graphics_manifest(path: Path | str) -> GraphicsManifest:
    manifest_path = Path(path)
    try:
        value = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise GraphicsError(f"cannot read graphics manifest: {manifest_path}") from exc
    if not isinstance(value, dict):
        raise GraphicsError("graphics manifest root must be an object")
    manifest = GraphicsManifest.from_dict(value)
    if manifest.source_rom_sha256 != ROM_SHA256:
        raise GraphicsError(
            "graphics manifest does not belong to the supported USA ROM"
        )
    return manifest


def save_graphics_scan_report(path: Path | str, manifest: GraphicsManifest) -> None:
    by_codec: dict[str, dict[str, int]] = {}
    for asset in manifest.assets:
        statuses = by_codec.setdefault(asset.codec, {})
        statuses[asset.status] = statuses.get(asset.status, 0) + 1
    atomic_write_json(
        Path(path),
        {
            "schema_version": GRAPHICS_SCHEMA_VERSION,
            "tool_version": manifest.tool_version,
            "source_rom_sha256": manifest.source_rom_sha256,
            "asset_count": len(manifest.assets),
            "editable_asset_count": manifest.supported_count,
            "candidate_asset_count": manifest.candidate_count,
            "group_count": len(manifest.groups),
            "by_codec": by_codec,
            "coverage": [asdict(item) for item in manifest.coverage],
            "unsupported": [asdict(item) for item in manifest.unsupported],
        },
    )


def rebind_graphics_overrides(
    overrides_path: Path | str,
    old_manifest: GraphicsManifest,
    new_manifest_path: Path | str,
    new_manifest: GraphicsManifest,
) -> int:
    override_file = Path(overrides_path)
    if not override_file.exists():
        return 0
    value = _load_overrides_value(override_file, allow_missing=False)
    old_assets = old_manifest.asset_by_id()
    new_assets = new_manifest.asset_by_id()
    for raw in value["overrides"]:
        asset_id = str(raw.get("asset_id", ""))
        old = old_assets.get(asset_id)
        new = new_assets.get(asset_id)
        if (
            old is None
            or new is None
            or old.source_sha256 != new.source_sha256
            or (old.width, old.height, old.palette_sha256)
            != (new.width, new.height, new.palette_sha256)
            or new.status not in EDITABLE_STATUSES
        ):
            raise GraphicsError(f"cannot migrate graphics override safely: {asset_id}")
    value["manifest_sha256"] = sha256_path(new_manifest_path)
    atomic_write_json(override_file, value)
    return len(value["overrides"])


def export_graphics(
    disc: RawMode2Disc,
    layout: GameLayout,
    manifest: GraphicsManifest,
    output_directory: Path | str,
    *,
    asset_ids: Sequence[str] = (),
    archive_member: str = "",
    all_supported: bool = False,
    include_candidates: bool = False,
    progress: ProgressCallback | None = None,
    is_cancelled: CancellationCheck | None = None,
) -> tuple[Path, ...]:
    notify = progress or (lambda _stage, _current, _total: None)
    assets = select_graphics_assets(
        manifest,
        asset_ids=asset_ids,
        archive_member=archive_member,
        all_readable=all_supported,
        include_candidates=include_candidates,
    )
    output_root = Path(output_directory)
    written: list[Path] = []
    notify("export-images", 0, len(assets))
    for current, asset in enumerate(assets, start=1):
        _ensure_not_cancelled(is_cancelled)
        written.append(export_graphic_asset(disc, layout, asset, output_root))
        notify("export-images", current, len(assets))
    return tuple(written)


def export_graphics_composites(
    disc: RawMode2Disc,
    layout: GameLayout,
    manifest: GraphicsManifest,
    output_directory: Path | str,
    *,
    archive_member: str,
    group_id: str = "",
    include_candidates: bool = True,
    progress: ProgressCallback | None = None,
    is_cancelled: CancellationCheck | None = None,
) -> tuple[Path, ...]:
    if not archive_member:
        raise GraphicsError("select an archive member for composite export")
    notify = progress or (lambda _stage, _current, _total: None)
    assets = [
        asset
        for asset in manifest.assets
        if asset.archive_member.lower() == archive_member.lower()
        and (not group_id or asset.group_id == group_id)
        and (
            asset.status in EDITABLE_STATUSES
            or (include_candidates and asset.status == "candidate-readonly")
        )
    ]
    if not assets:
        raise GraphicsError("no readable graphics assets matched the member")
    output_root = Path(output_directory) / _safe_member_directory(archive_member)
    rendered: dict[str, Image.Image] = {}
    notify("export-composites", 0, len(assets))
    for current, asset in enumerate(assets, start=1):
        _ensure_not_cancelled(is_cancelled)
        source = _read_asset_source(disc, layout, asset)
        rendered[asset.asset_id] = _asset_rgba(
            asset, decode_asset_indices(source, asset)
        )
        notify("export-composites", current, len(assets))

    written: list[Path] = []
    page_size = 100
    columns = 10
    cell_width = 132
    cell_height = 126
    for page_index, start in enumerate(range(0, len(assets), page_size), start=1):
        _ensure_not_cancelled(is_cancelled)
        page_assets = assets[start : start + page_size]
        rows = (len(page_assets) + columns - 1) // columns
        sheet = Image.new(
            "RGBA",
            (columns * cell_width, rows * cell_height),
            (30, 30, 30, 255),
        )
        draw = ImageDraw.Draw(sheet)
        for index, asset in enumerate(page_assets):
            x = (index % columns) * cell_width
            y = (index // columns) * cell_height
            thumb = rendered[asset.asset_id].copy()
            thumb.thumbnail((112, 96), Image.Resampling.NEAREST)
            sheet.alpha_composite(
                thumb,
                (x + (112 - thumb.width) // 2 + 10, y + 4),
            )
            draw.text((x + 4, y + 103), asset.asset_id, fill="white")
            draw.text(
                (x + 4, y + 115),
                f"{asset.width}x{asset.height} {asset.status}",
                fill=(190, 190, 190, 255),
            )
        path = output_root / f"contact-sheet-{page_index:03d}.png"
        _atomic_save_rgba(path, sheet)
        written.append(path)

    by_group: dict[str, list[GraphicAsset]] = {}
    for asset in assets:
        by_group.setdefault(asset.group_id or asset.asset_id, []).append(asset)
    for group_id, group_assets in sorted(by_group.items()):
        _ensure_not_cancelled(is_cancelled)
        factor = 4 if group_assets[0].bits_per_pixel == 4 else 2
        left = min(asset.vram_x * factor for asset in group_assets)
        top = min(asset.vram_y for asset in group_assets)
        right = max(asset.vram_x * factor + asset.width for asset in group_assets)
        bottom = max(asset.vram_y + asset.height for asset in group_assets)
        if right <= left or bottom <= top:
            continue
        canvas = Image.new("RGBA", (right - left, bottom - top), (0, 0, 0, 0))
        for asset in group_assets:
            canvas.alpha_composite(
                rendered[asset.asset_id],
                (asset.vram_x * factor - left, asset.vram_y - top),
            )
        path = output_root / (f"{group_id}__vram-{left // factor}-{top}.png")
        _atomic_save_rgba(path, canvas)
        written.append(path)
    return tuple(written)


def select_graphics_assets(
    manifest: GraphicsManifest,
    *,
    asset_ids: Sequence[str] = (),
    archive_member: str = "",
    group_id: str = "",
    all_readable: bool = False,
    include_candidates: bool = False,
) -> tuple[GraphicAsset, ...]:
    selected_ids = set(asset_ids)
    if not (selected_ids or archive_member or group_id or all_readable):
        raise GraphicsError(
            "select asset IDs, a member, a group, or all readable assets"
        )
    known = manifest.asset_by_id()
    unknown = sorted(selected_ids - set(known))
    if unknown:
        raise GraphicsError("unknown graphics asset IDs: " + ", ".join(unknown))

    def readable(asset: GraphicAsset) -> bool:
        return asset.status in EDITABLE_STATUSES or (
            asset.status == "candidate-readonly"
            and (include_candidates or asset.asset_id in selected_ids)
        )

    assets = tuple(
        asset
        for asset in manifest.assets
        if readable(asset)
        and (
            all_readable
            or asset.asset_id in selected_ids
            or (
                archive_member
                and asset.archive_member.lower() == archive_member.lower()
            )
            or (group_id and asset.group_id == group_id)
        )
    )
    if not assets:
        raise GraphicsError("no readable graphics assets matched the selection")
    return assets


def export_graphic_asset(
    disc: RawMode2Disc,
    layout: GameLayout,
    asset: GraphicAsset,
    output_directory: Path | str,
) -> Path:
    allocated = _read_asset_source(disc, layout, asset)
    output = (
        Path(output_directory)
        / _safe_member_directory(asset.archive_member)
        / f"{asset.asset_id}.png"
    )
    _save_indexed_png(output, asset, decode_asset_indices(allocated, asset))
    return output


def render_graphic_rgba(
    disc: RawMode2Disc,
    layout: GameLayout,
    asset: GraphicAsset,
) -> Image.Image:
    source = _read_asset_source(disc, layout, asset)
    return _asset_rgba(asset, decode_asset_indices(source, asset))


def import_graphic_override(
    disc: RawMode2Disc,
    layout: GameLayout,
    manifest_path: Path | str,
    asset_id: str,
    png_path: Path | str,
    overrides_path: Path | str,
    *,
    apply_to_identical: bool = False,
) -> GraphicsOverride:
    manifest_file = Path(manifest_path)
    manifest = load_graphics_manifest(manifest_file)
    try:
        asset = manifest.asset_by_id()[asset_id]
    except KeyError as exc:
        raise GraphicsError(f"unknown graphics asset ID: {asset_id}") from exc
    if asset.status not in EDITABLE_STATUSES:
        raise GraphicsError(f"graphics asset is not editable: {asset_id}")
    indices = load_png_indices(png_path, asset)
    override_file = Path(overrides_path)
    manifest_digest = sha256_path(manifest_file)
    value = _load_overrides_value(override_file, allow_missing=True)
    if value and value["manifest_sha256"] != manifest_digest:
        raise GraphicsError("graphics overrides refer to a different manifest")
    items = (
        {str(item["asset_id"]): item for item in value.get("overrides", [])}
        if value
        else {}
    )
    targets = [asset]
    if apply_to_identical and asset.content_sha256:
        targets.extend(
            candidate
            for candidate in manifest.assets
            if candidate.asset_id != asset.asset_id
            and candidate.content_sha256 == asset.content_sha256
            and candidate.status in EDITABLE_STATUSES
            and (
                candidate.width,
                candidate.height,
                candidate.bits_per_pixel,
                candidate.palette_sha256,
            )
            == (
                asset.width,
                asset.height,
                asset.bits_per_pixel,
                asset.palette_sha256,
            )
        )
    primary: GraphicsOverride | None = None
    for target in targets:
        allocated = _read_asset_source(disc, layout, target)
        _encode_asset_record(allocated, target, indices)
        destination = override_file.parent / "overrides" / f"{target.asset_id}.png"
        _save_indexed_png(destination, target, indices)
        override = GraphicsOverride(
            target.asset_id,
            destination.relative_to(override_file.parent).as_posix(),
            sha256_path(destination),
        )
        items[target.asset_id] = asdict(override)
        if target.asset_id == asset.asset_id:
            primary = override
    atomic_write_json(
        override_file,
        {
            "schema_version": OVERRIDES_SCHEMA_VERSION,
            "manifest_sha256": manifest_digest,
            "overrides": [items[key] for key in sorted(items)],
        },
    )
    assert primary is not None
    return primary


def remove_graphic_override(overrides_path: Path | str, asset_id: str) -> bool:
    override_file = Path(overrides_path)
    value = _load_overrides_value(override_file, allow_missing=False)
    items = {str(item["asset_id"]): item for item in value["overrides"]}
    removed = items.pop(asset_id, None)
    if removed is None:
        return False
    image = _resolve_override_path(override_file, str(removed["path"]))
    if image.exists():
        image.unlink()
    atomic_write_json(
        override_file,
        {
            "schema_version": OVERRIDES_SCHEMA_VERSION,
            "manifest_sha256": value["manifest_sha256"],
            "overrides": [items[key] for key in sorted(items)],
        },
    )
    return True


def prepare_graphic_overrides(
    disc: RawMode2Disc,
    layout: GameLayout,
    manifest_path: Path | str,
    overrides_path: Path | str,
) -> tuple[PreparedGraphicOverride, ...]:
    manifest_file = Path(manifest_path)
    override_file = Path(overrides_path)
    manifest = load_graphics_manifest(manifest_file)
    value = _load_overrides_value(override_file, allow_missing=False)
    if value["manifest_sha256"] != sha256_path(manifest_file):
        raise GraphicsError("graphics overrides refer to a different manifest")
    by_id = manifest.asset_by_id()
    prepared: list[PreparedGraphicOverride] = []
    seen: set[str] = set()
    for raw in value["overrides"]:
        asset_id = str(raw.get("asset_id", ""))
        if not asset_id or asset_id in seen:
            raise GraphicsError("graphics overrides contain an empty or duplicate ID")
        seen.add(asset_id)
        if asset_id not in by_id:
            raise GraphicsError(f"graphics override has unknown asset: {asset_id}")
        asset = by_id[asset_id]
        if asset.status not in EDITABLE_STATUSES:
            raise GraphicsError(f"graphics asset is not editable: {asset_id}")
        png = _resolve_override_path(override_file, str(raw.get("path", "")))
        if (
            not png.is_file()
            or sha256_path(png) != str(raw.get("png_sha256", "")).lower()
        ):
            raise GraphicsError(
                f"graphics override changed or is missing: {asset_id}; import it again"
            )
        allocated = _read_asset_source(disc, layout, asset)
        patch, packed_size = _encode_asset_record(
            allocated, asset, load_png_indices(png, asset)
        )
        prepared.append(
            PreparedGraphicOverride(
                asset,
                png,
                patch,
                sha256_bytes(allocated),
                sha256_bytes(patch),
                packed_size,
            )
        )
    _validate_non_overlapping_assets(item.asset for item in prepared)
    return tuple(
        sorted(
            prepared,
            key=lambda item: (
                item.asset.archive_member_index,
                item.asset.record_offset,
            ),
        )
    )


def decode_asset_indices(allocated: bytes, asset: GraphicAsset) -> bytes:
    if len(allocated) != asset.allocated_size:
        raise GraphicsError(f"asset {asset.asset_id} has an unsupported record")
    if asset.codec in (
        RLE_4BPP_CODEC,
        RLE_8BPP_CODEC,
        GENERIC_RLE_4BPP_CODEC,
        GENERIC_RLE_8BPP_CODEC,
    ):
        packed_field, x, y, width_words, height = struct.unpack_from(
            "<I4H", allocated, 0
        )
        packed_size = packed_field & 0x00FFFFFF
        header_flags = packed_field >> 24
        if (
            packed_size != asset.packed_size
            or header_flags != asset.header_flags
            or (x, y, width_words, height)
            != (asset.vram_x, asset.vram_y, asset.width_words, asset.height)
        ):
            raise GraphicsError(f"asset {asset.asset_id} differs from its manifest")
        raw, consumed = signed_rle_decode(
            allocated[RLE_HEADER_SIZE : RLE_HEADER_SIZE + packed_size],
            width_words * 2 * height,
        )
        if consumed != packed_size:
            raise GraphicsError(f"asset {asset.asset_id} has inconsistent RLE")
        return _unpack_indices(raw, asset.bits_per_pixel)
    if asset.codec == TIM_CODEC:
        begin = asset.pixel_data_offset
        end = begin + asset.capacity
        return _unpack_indices(allocated[begin:end], asset.bits_per_pixel)
    raise GraphicsError(f"asset {asset.asset_id} has an unsupported codec")


def load_png_indices(path: Path | str, asset: GraphicAsset) -> bytes:
    image_path = Path(path)
    try:
        with Image.open(image_path) as opened:
            opened.load()
            if opened.size != (asset.width, asset.height):
                raise GraphicsError(
                    f"{asset.asset_id} PNG is {opened.width}x{opened.height}; "
                    f"expected {asset.width}x{asset.height}"
                )
            if opened.mode == "P":
                expected = _png_palette_bytes(asset.palette_words)
                actual = bytes((opened.getpalette() or [])[: len(expected)])
                if actual != expected:
                    raise GraphicsError(
                        f"{asset.asset_id} PNG palette differs from the original"
                    )
                indices = bytes(_image_pixels(opened))
                colour_count = 1 << asset.bits_per_pixel
                if any(index >= colour_count for index in indices):
                    raise GraphicsError(
                        f"{asset.asset_id} uses an index outside 0..{colour_count - 1}"
                    )
                return indices
            colours: dict[tuple[int, int, int, int], list[int]] = {}
            for index, word in enumerate(asset.palette_words):
                colours.setdefault(_psx_colour_rgba(word), []).append(index)
            output = bytearray()
            for colour in _image_pixels(opened.convert("RGBA")):
                matches = colours.get(tuple(colour))
                if not matches:
                    raise GraphicsError(
                        f"{asset.asset_id} PNG contains colour {tuple(colour)} "
                        "outside the original palette"
                    )
                if len(matches) != 1:
                    raise GraphicsError(
                        f"{asset.asset_id} has an ambiguous colour; save indexed PNG"
                    )
                output.append(matches[0])
            return bytes(output)
    except OSError as exc:
        raise GraphicsError(f"cannot read graphics PNG: {image_path}") from exc


def _encode_asset_record(
    original: bytes, asset: GraphicAsset, indices: bytes
) -> tuple[bytes, int]:
    colour_count = 1 << asset.bits_per_pixel
    if len(indices) != asset.width * asset.height or any(
        i >= colour_count for i in indices
    ):
        raise GraphicsError(f"{asset.asset_id} has invalid indexed pixels")
    raw = _pack_indices(indices, asset.bits_per_pixel)
    if asset.codec == TIM_CODEC:
        if len(raw) != asset.capacity:
            raise GraphicsError(f"{asset.asset_id} TIM pixel size changed")
        result = bytearray(original)
        begin = asset.pixel_data_offset
        result[begin : begin + len(raw)] = raw
        return bytes(result), len(raw)
    if asset.codec not in (RLE_4BPP_CODEC, RLE_8BPP_CODEC):
        raise GraphicsError(f"{asset.asset_id} codec is read-only")
    packed = signed_rle_encode(raw)
    if len(packed) > asset.capacity:
        raise GraphicsError(
            f"{asset.asset_id} needs {len(packed)} compressed bytes; "
            f"capacity is {asset.capacity}"
        )
    result = bytearray(original)
    struct.pack_into("<I", result, 0, (asset.header_flags << 24) | len(packed))
    result[RLE_HEADER_SIZE:] = b"\x00" * asset.capacity
    result[RLE_HEADER_SIZE : RLE_HEADER_SIZE + len(packed)] = packed
    decoded, consumed = signed_rle_decode(packed, len(raw))
    if consumed != len(packed) or decoded != raw:
        raise GraphicsError(f"{asset.asset_id} RLE round-trip failed")
    return bytes(result), len(packed)


def _save_indexed_png(path: Path, asset: GraphicAsset, indices: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    image = Image.frombytes("P", (asset.width, asset.height), indices)
    palette = _png_palette_bytes(asset.palette_words)
    image.putpalette(palette + (b"\x00" * (768 - len(palette))))
    transparency = bytes(_psx_colour_rgba(word)[3] for word in asset.palette_words) + (
        b"\xff" * (256 - len(asset.palette_words))
    )
    metadata = PngImagePlugin.PngInfo()
    metadata.add_text("hm_btn_asset_id", asset.asset_id)
    metadata.add_text("hm_btn_source_sha256", asset.source_sha256)
    metadata.add_text("hm_btn_palette_sha256", asset.palette_sha256)
    metadata.add_text("hm_btn_codec", asset.codec)
    metadata.add_text("hm_btn_status", asset.status)
    fd, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp.png", dir=path.parent
    )
    os.close(fd)
    temporary = Path(temporary_name)
    try:
        image.save(
            temporary,
            format="PNG",
            pnginfo=metadata,
            transparency=transparency,
        )
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink()


def _asset_rgba(asset: GraphicAsset, indices: bytes) -> Image.Image:
    indexed = Image.frombytes("P", (asset.width, asset.height), indices)
    palette = _png_palette_bytes(asset.palette_words)
    indexed.putpalette(palette + (b"\x00" * (768 - len(palette))))
    indexed.info["transparency"] = bytes(
        _psx_colour_rgba(word)[3] for word in asset.palette_words
    ) + (b"\xff" * (256 - len(asset.palette_words)))
    return indexed.convert("RGBA")


def _atomic_save_rgba(path: Path, image: Image.Image) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp.png", dir=path.parent
    )
    os.close(fd)
    temporary = Path(temporary_name)
    try:
        image.save(temporary, format="PNG")
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink()


def _read_asset_source(
    disc: RawMode2Disc, layout: GameLayout, asset: GraphicAsset
) -> bytes:
    if not 0 <= asset.archive_member_index < len(layout.members):
        raise GraphicsError(f"{asset.asset_id} has an invalid member index")
    member = layout.members[asset.archive_member_index]
    if member.name != asset.archive_member:
        raise GraphicsError(f"{asset.asset_id} member name differs from the ROM")
    if (
        asset.record_offset < 0
        or asset.record_offset + asset.allocated_size > member.size
    ):
        raise GraphicsError(f"{asset.asset_id} lies outside its archive member")
    value = disc.read_logical(
        layout.a_file.lba,
        member.offset + asset.record_offset,
        asset.allocated_size,
    )
    if sha256_bytes(value) != asset.source_sha256:
        raise GraphicsError(f"{asset.asset_id} source differs from its manifest")
    return value


def _load_overrides_value(path: Path, *, allow_missing: bool) -> dict[str, Any]:
    if not path.exists():
        if allow_missing:
            return {}
        raise GraphicsError(f"graphics overrides file was not found: {path}")
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise GraphicsError(f"cannot read graphics overrides: {path}") from exc
    if (
        not isinstance(value, dict)
        or value.get("schema_version") != OVERRIDES_SCHEMA_VERSION
        or not isinstance(value.get("overrides"), list)
    ):
        raise GraphicsError("graphics overrides have an invalid structure")
    return value


def _resolve_override_path(overrides_file: Path, value: str) -> Path:
    if not value:
        raise GraphicsError("graphics override has an empty PNG path")
    root = overrides_file.resolve().parent
    candidate = Path(value)
    resolved = (
        candidate.resolve() if candidate.is_absolute() else (root / candidate).resolve()
    )
    try:
        resolved.relative_to(root)
    except ValueError as exc:
        raise GraphicsError(
            "override PNG must stay inside the graphics workspace"
        ) from exc
    return resolved


def _is_palette_header(values: Sequence[int]) -> bool:
    return (
        len(values) == 8
        and values[0] == PALETTE_MAGIC
        and values[2] in (32, 512)
        and values[3] == 0x0600
        and values[4] < 1024
        and values[5] < 512
        and values[6] in (16, 256)
        and values[7] == 1
        and values[2] == values[6] * values[7] * 2
        and values[4] + values[6] <= 1024
        and values[5] + values[7] <= 512
    )


def _parse_raw_palette_upload(
    data: bytes, offset: int, colour_count: int
) -> tuple[int, int, int, tuple[int, ...]] | None:
    if offset + RLE_HEADER_SIZE > len(data):
        return None
    packed_field, x, y, width_words, height = struct.unpack_from("<I4H", data, offset)
    packed_size = packed_field & 0x00FFFFFF
    header_flags = packed_field >> 24
    expected_size = colour_count * 2
    end = offset + RLE_HEADER_SIZE + packed_size
    if not (
        header_flags == 6
        and packed_size == expected_size
        and width_words == colour_count
        and height == 1
        and x < 1024
        and y < 512
        and x + width_words <= 1024
        and end <= len(data)
    ):
        return None
    return (
        end,
        x,
        y,
        struct.unpack_from(f"<{colour_count}H", data, offset + RLE_HEADER_SIZE),
    )


def _parse_rle_record(
    data: bytes, offset: int
) -> tuple[int, int, int, int, int, int, bytes] | None:
    if offset + RLE_HEADER_SIZE > len(data):
        return None
    packed_field = struct.unpack_from("<I", data, offset)[0]
    packed_size = packed_field & 0x00FFFFFF
    header_flags = packed_field >> 24
    x, y, width_words, height = struct.unpack_from("<4H", data, offset + 4)
    raw_size = width_words * 2 * height
    if not (
        0 < packed_size <= len(data) - offset - RLE_HEADER_SIZE
        and x < 1024
        and y < 512
        and 0 < width_words <= 512
        and 0 < height <= 512
        and 0 < raw_size <= 262_144
        and x + width_words <= 1024
        and y + height <= 512
    ):
        return None
    try:
        raw, consumed = signed_rle_decode(
            data[offset + RLE_HEADER_SIZE : offset + RLE_HEADER_SIZE + packed_size],
            raw_size,
        )
    except FormatError:
        return None
    return (
        (
            packed_size,
            header_flags,
            x,
            y,
            width_words,
            height,
            raw,
        )
        if consumed == packed_size
        else None
    )


def _deduplicate_assets(assets: Sequence[GraphicAsset]) -> list[GraphicAsset]:
    by_id: dict[str, GraphicAsset] = {}
    priority = {
        "protected": 3,
        "editable": 2,
        "supported": 2,
        "candidate-readonly": 1,
    }
    for asset in assets:
        current = by_id.get(asset.asset_id)
        if current is None or priority.get(asset.status, 0) > priority.get(
            current.status, 0
        ):
            by_id[asset.asset_id] = asset
    return sorted(by_id.values(), key=lambda asset: asset.record_offset)


def _parse_tim(data: bytes, offset: int):
    if offset % 4 or offset + 20 > len(data):
        return None
    magic, flags = struct.unpack_from("<2I", data, offset)
    if magic != 0x10 or flags not in (0x08, 0x09):
        return None
    bits_per_pixel = 4 if (flags & 7) == 0 else 8
    cursor = offset + 8
    clut_size, palette_x, palette_y, palette_width, palette_height = struct.unpack_from(
        "<I4H", data, cursor
    )
    palette_count = palette_width * palette_height
    if (
        palette_count != 1 << bits_per_pixel
        or clut_size != 12 + palette_count * 2
        or cursor + clut_size > len(data)
        or palette_x + palette_width > 1024
        or palette_y + palette_height > 512
    ):
        return None
    palette_offset = cursor + 12
    palette_words = struct.unpack_from(f"<{palette_count}H", data, palette_offset)
    cursor += clut_size
    if cursor + 12 > len(data):
        return None
    image_size, x, y, width_words, height = struct.unpack_from("<I4H", data, cursor)
    payload_size = width_words * 2 * height
    if (
        image_size != 12 + payload_size
        or cursor + image_size > len(data)
        or not width_words
        or not height
        or x + width_words > 1024
        or y + height > 512
    ):
        return None
    image_data_offset = cursor + 12
    return (
        cursor + image_size,
        bits_per_pixel,
        palette_offset,
        tuple(palette_words),
        palette_x,
        palette_y,
        image_data_offset,
        payload_size,
        x,
        y,
        width_words,
        height,
    )


def _fixed_graphics_container_end(
    member_index: int,
    palette_offset: int,
    record_offset: int,
    member_size: int,
) -> int | None:
    if member_index == 1 and palette_offset % 0x1800 == 0:
        end = palette_offset + 0x1800
    elif member_index in MESSAGE_ARCHIVE_INDICES:
        base = palette_offset - 4
        if base < 0 or base % 0x2000:
            return None
        end = base + 0x1800
    else:
        return None
    if record_offset + RLE_HEADER_SIZE > end or end > member_size:
        return None
    return end


def _pack_indices(indices: bytes, bits_per_pixel: int) -> bytes:
    if bits_per_pixel == 8:
        return indices
    if bits_per_pixel == 4:
        if len(indices) % 2:
            raise GraphicsError("4bpp image has an odd pixel count")
        return bytes(
            indices[position] | (indices[position + 1] << 4)
            for position in range(0, len(indices), 2)
        )
    raise GraphicsError(f"unsupported indexed depth: {bits_per_pixel}")


def _unpack_indices(raw: bytes, bits_per_pixel: int) -> bytes:
    if bits_per_pixel == 8:
        return raw
    if bits_per_pixel == 4:
        indices = bytearray()
        for value in raw:
            indices.extend((value & 0x0F, value >> 4))
        return bytes(indices)
    raise GraphicsError(f"unsupported indexed depth: {bits_per_pixel}")


def _member_protected_bytes(member_index: int, member_size: int) -> int:
    return _range_total(_member_protected_ranges(member_index, member_size))


def _member_protected_ranges(
    member_index: int, member_size: int
) -> tuple[tuple[int, int], ...]:
    if member_index == 0:
        return ((0, min(FONT_CONTAINER_SIZE, member_size)),)
    if member_index in MESSAGE_ARCHIVE_INDICES:
        return tuple(
            (base + 0x1800, base + 0x2000) for base in range(0, member_size, 0x2000)
        )
    if member_index == 7:
        return ((0, member_size),)
    return ()


def _member_classification(member_index: int, member_name: str) -> str:
    if member_index == 7:
        return "protected-font"
    if member_index == 8:
        return "debug-data"
    lowered = member_name.lower()
    if lowered.startswith("obj/gf_") or lowered in (
        "obj/saveload.bin",
        "obj/gf_mcard.bin",
    ):
        return "executable-module"
    if lowered in ("objcg/evch.bin", "objcg/mesev.bin"):
        return "event-data"
    return "unclassified-data"


def _unsupported_member_reason(member_index: int, member_name: str) -> str:
    classification = _member_classification(member_index, member_name)
    reasons = {
        "protected-font": "font texture is managed by the dedicated font pipeline",
        "debug-data": "debug data contains no proven graphics container",
        "executable-module": (
            "MIPS module contains no independently proven image record"
        ),
        "event-data": "event data contains no independently proven image record",
        "unclassified-data": "no proven editable graphics container was found",
    }
    return reasons[classification]


def _range_total(ranges: Iterable[tuple[int, int]]) -> int:
    return sum(end - start for start, end in _merge_ranges(ranges))


def _merge_ranges(ranges: Iterable[tuple[int, int]]) -> tuple[tuple[int, int], ...]:
    ordered = sorted(
        (max(0, start), max(0, end)) for start, end in ranges if end > start
    )
    if not ordered:
        return ()
    result: list[tuple[int, int]] = []
    left, right = ordered[0]
    for start, end in ordered[1:]:
        if start <= right:
            right = max(right, end)
        else:
            result.append((left, right))
            left, right = start, end
    result.append((left, right))
    return tuple(result)


def _group_status(assets: Sequence[GraphicAsset]) -> str:
    statuses = {asset.status for asset in assets}
    if "candidate-readonly" in statuses:
        return "candidate-readonly"
    if statuses == {"protected"}:
        return "protected"
    return "editable"


def _validate_non_overlapping_assets(assets: Iterable[GraphicAsset]) -> None:
    by_member: dict[int, list[GraphicAsset]] = {}
    for asset in assets:
        by_member.setdefault(asset.archive_member_index, []).append(asset)
    for values in by_member.values():
        ordered = sorted(values, key=lambda asset: asset.record_offset)
        for left, right in zip(ordered, ordered[1:], strict=False):
            if left.record_offset + left.allocated_size > right.record_offset:
                raise GraphicsError(
                    f"graphics assets overlap: {left.asset_id} and {right.asset_id}"
                )


def _safe_member_directory(name: str) -> Path:
    return Path(
        *[
            "".join(c if c.isalnum() or c in "._-" else "_" for c in part)
            for part in name.replace("\\", "/").split("/")
            if part
        ]
    )


def _png_palette_bytes(words: Sequence[int]) -> bytes:
    result = bytearray()
    for word in words:
        result.extend(_psx_colour_rgba(word)[:3])
    return bytes(result)


def _image_pixels(image: Image.Image):
    flattened = getattr(image, "get_flattened_data", None)
    return flattened() if flattened is not None else image.getdata()


def _psx_colour_rgba(word: int) -> tuple[int, int, int, int]:
    red = (word & 0x1F) * 255 // 31
    green = ((word >> 5) & 0x1F) * 255 // 31
    blue = ((word >> 10) & 0x1F) * 255 // 31
    alpha = 0 if word == 0 else (128 if word & 0x8000 else 255)
    return red, green, blue, alpha


def _align4(value: int) -> int:
    return (value + 3) & ~3


def _ensure_not_cancelled(is_cancelled: CancellationCheck | None) -> None:
    if is_cancelled is not None and is_cancelled():
        raise OperationCancelled("operation cancelled")
