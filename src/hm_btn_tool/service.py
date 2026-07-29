from __future__ import annotations

import shutil
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from io import BytesIO
from pathlib import Path
from typing import Any

from .archive import inspect_game_layout
from .builder import BuildOptions, BuildResult, build_mod, validate_project
from .csvio import CsvRefreshResult, write_translation_csv
from .disc import RawMode2Disc
from .errors import (
    FontBuildError,
    GraphicsError,
    TranslationValidationError,
)
from .font import FontBuildResult, FontProfile, patch_font_atlas, save_preview
from .graphics import (
    EDITABLE_STATUSES,
    GENERIC_RLE_4BPP_CODEC,
    GENERIC_RLE_8BPP_CODEC,
    RLE_4BPP_CODEC,
    RLE_8BPP_CODEC,
    TIM_CODEC,
    GraphicAsset,
    GraphicsManifest,
    export_graphic_asset,
    export_graphics,
    export_graphics_composites,
    import_graphic_override,
    load_graphics_manifest,
    prepare_graphic_overrides,
    rebind_graphics_overrides,
    render_graphic_rgba,
    save_graphics_manifest,
    save_graphics_scan_report,
    scan_graphics,
    select_graphics_assets,
)
from .profile import FONT_CONTAINER_SIZE, MESSAGE_TOTAL, VERSION
from .project import ProjectConfig
from .system_text import SYSTEM_TEXT_TOTAL, iter_all_messages

CancellationCheck = Callable[[], bool]


@dataclass(frozen=True)
class GraphicsSession:
    rom_path: Path
    manifest_path: Path
    disc: RawMode2Disc
    layout: Any
    manifest: GraphicsManifest


@dataclass(frozen=True)
class AssetCapabilities:
    can_preview: bool
    can_export: bool
    can_composite: bool
    can_import: bool
    import_block_reason: str
    import_block_reason_code: str = ""


@dataclass(frozen=True)
class GraphicsQuery:
    search: str = ""
    archive_member: str = ""
    codec: str = ""
    status: str = ""
    width: int = 0
    height: int = 0


@dataclass(frozen=True)
class GraphicsExportRequest:
    asset_ids: tuple[str, ...] = ()
    archive_member: str = ""
    group_id: str = ""
    all_readable: bool = False
    include_candidates: bool = False


@dataclass(frozen=True)
class GraphicsExportPlan:
    assets: tuple[GraphicAsset, ...]
    editable_count: int
    candidate_count: int
    member_count: int


@dataclass(frozen=True)
class GraphicsExportFailure:
    asset_id: str
    message: str


@dataclass(frozen=True)
class GraphicsExportResult:
    written: tuple[Path, ...]
    failures: tuple[GraphicsExportFailure, ...]
    cancelled: bool
    requested_count: int


@dataclass(frozen=True)
class BuildPreflight:
    ready: bool
    translated_count: int
    translation_error_count: int
    glyph_count: int
    font_warnings: tuple[str, ...]
    graphics_override_count: int
    output_safe: bool
    issues: tuple[str, ...]


@dataclass(frozen=True)
class ProjectWorkspaceResult:
    project_path: Path
    csv_path: Path
    font_profile_path: Path
    font_path: Path
    graphics_directory: Path
    build_directory: Path


def open_graphics_session(
    rom_path: Path | str,
    manifest_path: Path | str,
) -> GraphicsSession:
    disc = RawMode2Disc(rom_path)
    inspection = disc.inspect(verify_hash=True)
    layout = inspect_game_layout(disc, inspection.files, verify_hashes=True)
    manifest_file = Path(manifest_path)
    return GraphicsSession(
        Path(rom_path),
        manifest_file,
        disc,
        layout,
        load_graphics_manifest(manifest_file),
    )


def asset_capabilities(asset: GraphicAsset) -> AssetCapabilities:
    readable = asset.status in {
        *EDITABLE_STATUSES,
        "candidate-readonly",
    }
    proven_codec = asset.codec in {
        RLE_4BPP_CODEC,
        RLE_8BPP_CODEC,
        TIM_CODEC,
    }
    can_import = asset.status in EDITABLE_STATUSES and proven_codec
    if can_import:
        reason = ""
        reason_code = ""
    elif asset.codec in {GENERIC_RLE_4BPP_CODEC, GENERIC_RLE_8BPP_CODEC}:
        reason = (
            "Generic/shared-palette assets remain read-only until runtime "
            "round-trip verification is complete."
        )
        reason_code = "generic_read_only"
    elif asset.status == "protected":
        reason = "This asset is protected and handled by a dedicated pipeline."
        reason_code = "protected"
    elif asset.status == "candidate-readonly":
        reason = "This read-only candidate cannot be imported."
        reason_code = "candidate_read_only"
    else:
        reason = "This asset codec or status does not support import."
        reason_code = "unsupported"
    return AssetCapabilities(
        readable,
        readable,
        readable,
        can_import,
        reason,
        reason_code,
    )


def render_image_preview(session: GraphicsSession, asset_id: str) -> bytes:
    try:
        asset = session.manifest.asset_by_id()[asset_id]
    except KeyError as exc:
        raise GraphicsError(f"unknown graphics asset ID: {asset_id}") from exc
    if not asset_capabilities(asset).can_preview:
        raise GraphicsError(f"graphics asset is not readable: {asset_id}")
    image = render_graphic_rgba(session.disc, session.layout, asset)
    output = BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()


def plan_image_export(
    session: GraphicsSession,
    request: GraphicsExportRequest,
) -> GraphicsExportPlan:
    assets = select_graphics_assets(
        session.manifest,
        asset_ids=request.asset_ids,
        archive_member=request.archive_member,
        group_id=request.group_id,
        all_readable=request.all_readable,
        include_candidates=request.include_candidates,
    )
    return GraphicsExportPlan(
        assets,
        sum(asset.status in EDITABLE_STATUSES for asset in assets),
        sum(asset.status == "candidate-readonly" for asset in assets),
        len({asset.archive_member.lower() for asset in assets}),
    )


def bulk_export_images(
    session: GraphicsSession,
    plan: GraphicsExportPlan,
    output_directory: Path | str,
    *,
    progress=None,
    is_cancelled: CancellationCheck | None = None,
) -> GraphicsExportResult:
    notify = progress or (lambda _stage, _current, _total: None)
    written: list[Path] = []
    failures: list[GraphicsExportFailure] = []
    cancelled = False
    notify("export-images", 0, len(plan.assets))
    for current, asset in enumerate(plan.assets, start=1):
        if is_cancelled is not None and is_cancelled():
            cancelled = True
            break
        try:
            written.append(
                export_graphic_asset(
                    session.disc,
                    session.layout,
                    asset,
                    output_directory,
                )
            )
        except (GraphicsError, OSError) as exc:
            failures.append(GraphicsExportFailure(asset.asset_id, str(exc)))
        notify("export-images", current, len(plan.assets))
    return GraphicsExportResult(
        tuple(written),
        tuple(failures),
        cancelled,
        len(plan.assets),
    )


def validate_build_preflight(
    rom_path: Path | str,
    csv_path: Path | str,
    profile: FontProfile,
    output_bin: Path | str,
    *,
    wrap_columns: int = 30,
    graphics_manifest_path: Path | str | None = None,
    graphics_overrides_path: Path | str | None = None,
) -> BuildPreflight:
    disc, layout, _messages, _rows, plan = validate_project(
        rom_path,
        csv_path,
        wrap_columns,
    )
    issues = [
        f"{issue.message_id}: {issue.message}".strip(": ") for issue in plan.errors
    ]
    font_warnings: tuple[str, ...] = ()
    if not plan.errors:
        gf_member = layout.members[0]
        prefix = disc.read_logical(
            layout.a_file.lba,
            gf_member.offset,
            FONT_CONTAINER_SIZE,
        )
        font_result = patch_font_atlas(prefix, plan.glyph_map, profile)
        font_warnings = tuple(warning.message for warning in font_result.warnings)
        issues.extend(
            warning.message for warning in font_result.warnings if warning.fatal
        )
    if (graphics_manifest_path is None) != (graphics_overrides_path is None):
        issues.append("Graphics manifest and overrides must be supplied together")
        graphics_count = 0
    elif graphics_manifest_path is not None and graphics_overrides_path is not None:
        graphics_count = len(
            prepare_graphic_overrides(
                disc,
                layout,
                graphics_manifest_path,
                graphics_overrides_path,
            )
        )
    else:
        graphics_count = 0
    output_safe = Path(output_bin).resolve() != Path(rom_path).resolve()
    if not output_safe:
        issues.append("Output BIN must not overwrite the original ROM")
    return BuildPreflight(
        not issues,
        plan.translated_count,
        len(plan.errors),
        len(plan.glyph_map),
        font_warnings,
        graphics_count,
        output_safe,
        tuple(issues),
    )


def inspect_rom(rom_path: Path | str) -> dict[str, Any]:
    disc = RawMode2Disc(rom_path)
    inspection = disc.inspect(verify_hash=True)
    layout = inspect_game_layout(disc, inspection.files, verify_hashes=True)
    return {
        "path": str(inspection.path),
        "sha256": inspection.sha256,
        "size": inspection.size,
        "sector_count": inspection.sector_count,
        "volume_id": inspection.volume_id,
        "executable": {
            "name": layout.executable.path,
            "lba": layout.executable.lba,
            "size": layout.executable.size,
        },
        "a_file": {
            "name": layout.a_file.path,
            "lba": layout.a_file.lba,
            "size": layout.a_file.size,
        },
        "message_banks": [
            {
                "bank": bank,
                "name": member.name,
                "offset": member.offset,
                "size": member.size,
                "records": member.size // 0x2000,
            }
            for bank, member in enumerate(layout.message_members)
        ],
        "message_total": MESSAGE_TOTAL,
        "system_text_total": SYSTEM_TEXT_TOTAL,
        "text_total": MESSAGE_TOTAL + SYSTEM_TEXT_TOTAL,
    }


def initialize_project_workspace(
    rom_path: Path | str,
    workspace: Path | str,
    bundled_font_path: Path | str,
) -> ProjectWorkspaceResult:
    """Create a portable workspace after validating the original ROM.

    Existing project files are never overwritten. Text extraction and graphics
    scanning remain explicit user actions.
    """

    rom = Path(rom_path).resolve()
    root = Path(workspace).resolve()
    project_path = root / "hm-btn-project.json"
    if project_path.exists():
        raise FileExistsError(f"project already exists: {project_path}")
    if root.exists() and any(root.iterdir()):
        raise FileExistsError(f"workspace is not empty: {root}")
    inspect_rom(rom)
    source_font = Path(bundled_font_path)
    if not source_font.is_file():
        raise FileNotFoundError(source_font)

    fonts = root / "fonts"
    graphics = root / "graphics"
    build = root / "build"
    fonts.mkdir(parents=True, exist_ok=True)
    graphics.mkdir(parents=True, exist_ok=True)
    build.mkdir(parents=True, exist_ok=True)
    font_path = fonts / source_font.name
    shutil.copyfile(source_font, font_path)
    profile_path = root / "font-profile.json"
    FontProfile(source_path=f"fonts/{font_path.name}").save(profile_path)
    ProjectConfig(
        rom_path=str(rom),
        csv_path="translation.csv",
        font_profile_path="font-profile.json",
        graphics_manifest_path="graphics/manifest.json",
        graphics_overrides_path="graphics/overrides.json",
        output_directory="build",
    ).save(project_path)
    return ProjectWorkspaceResult(
        project_path,
        root / "translation.csv",
        profile_path,
        font_path,
        graphics,
        build,
    )


def extract_text_csv(
    rom_path: Path | str,
    csv_path: Path | str,
    refresh: bool = False,
) -> CsvRefreshResult:
    disc = RawMode2Disc(rom_path)
    inspection = disc.inspect(verify_hash=True)
    layout = inspect_game_layout(disc, inspection.files, verify_hashes=True)
    return write_translation_csv(
        iter_all_messages(disc, layout),
        csv_path,
        refresh=refresh,
    )


def validate_translation(
    rom_path: Path | str,
    csv_path: Path | str,
    wrap_columns: int = 30,
):
    _disc, _layout, _messages, _rows, plan = validate_project(
        rom_path,
        csv_path,
        wrap_columns,
    )
    return plan


def preview_font(
    rom_path: Path | str,
    csv_path: Path | str,
    profile: FontProfile,
    output_path: Path | str,
    wrap_columns: int = 30,
) -> FontBuildResult:
    disc, layout, _messages, _rows, plan = validate_project(
        rom_path,
        csv_path,
        wrap_columns,
    )
    if plan.errors:
        lines = [
            f"{issue.message_id}: {issue.message}".strip(": ")
            for issue in plan.errors[:50]
        ]
        raise TranslationValidationError("\n".join(lines))
    gf_member = layout.members[0]
    prefix = disc.read_logical(
        layout.a_file.lba,
        gf_member.offset,
        FONT_CONTAINER_SIZE,
    )
    result = patch_font_atlas(prefix, plan.glyph_map, profile)
    fatal = [warning for warning in result.warnings if warning.fatal]
    if fatal:
        raise FontBuildError("\n".join(warning.message for warning in fatal))
    save_preview(output_path, result.atlas_raw, plan.glyph_map)
    return result


def inspect_images(
    rom_path: Path | str,
    manifest_path: Path | str,
    *,
    progress=None,
    is_cancelled: CancellationCheck | None = None,
) -> GraphicsManifest:
    disc = RawMode2Disc(rom_path)
    inspection = disc.inspect(verify_hash=True)
    layout = inspect_game_layout(disc, inspection.files, verify_hashes=True)
    manifest_file = Path(manifest_path)
    old_manifest = (
        load_graphics_manifest(manifest_file) if manifest_file.exists() else None
    )
    manifest = scan_graphics(
        disc,
        layout,
        tool_version=VERSION,
        progress=progress,
        is_cancelled=is_cancelled,
    )
    backup_path = None
    if (
        old_manifest is not None
        and old_manifest.schema_version != manifest.schema_version
    ):
        timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        backup_path = manifest_file.with_name(
            f"{manifest_file.stem}.v{old_manifest.schema_version}-"
            f"{timestamp}{manifest_file.suffix}"
        )
        shutil.copyfile(manifest_file, backup_path)
    save_graphics_manifest(manifest_file, manifest)
    save_graphics_scan_report(manifest_file.with_name("scan-report.json"), manifest)
    overrides_file = manifest_file.with_name("overrides.json")
    if old_manifest is not None and overrides_file.exists():
        try:
            rebind_graphics_overrides(
                overrides_file,
                old_manifest,
                manifest_file,
                manifest,
            )
        except Exception:
            if backup_path is not None:
                shutil.copyfile(backup_path, manifest_file)
            raise
    return manifest


def export_images(
    rom_path: Path | str,
    manifest_path: Path | str,
    output_directory: Path | str,
    *,
    asset_ids=(),
    archive_member: str = "",
    all_supported: bool = False,
    include_candidates: bool = False,
    progress=None,
    is_cancelled: CancellationCheck | None = None,
) -> tuple[Path, ...]:
    disc = RawMode2Disc(rom_path)
    inspection = disc.inspect(verify_hash=True)
    layout = inspect_game_layout(disc, inspection.files, verify_hashes=True)
    return export_graphics(
        disc,
        layout,
        load_graphics_manifest(manifest_path),
        output_directory,
        asset_ids=asset_ids,
        archive_member=archive_member,
        all_supported=all_supported,
        include_candidates=include_candidates,
        progress=progress,
        is_cancelled=is_cancelled,
    )


def export_image_composites(
    rom_path: Path | str,
    manifest_path: Path | str,
    output_directory: Path | str,
    *,
    archive_member: str,
    group_id: str = "",
    include_candidates: bool = True,
    progress=None,
    is_cancelled: CancellationCheck | None = None,
) -> tuple[Path, ...]:
    disc = RawMode2Disc(rom_path)
    inspection = disc.inspect(verify_hash=True)
    layout = inspect_game_layout(disc, inspection.files, verify_hashes=True)
    return export_graphics_composites(
        disc,
        layout,
        load_graphics_manifest(manifest_path),
        output_directory,
        archive_member=archive_member,
        group_id=group_id,
        include_candidates=include_candidates,
        progress=progress,
        is_cancelled=is_cancelled,
    )


def import_image(
    rom_path: Path | str,
    manifest_path: Path | str,
    asset_id: str,
    png_path: Path | str,
    overrides_path: Path | str,
    *,
    apply_to_identical: bool = False,
):
    disc = RawMode2Disc(rom_path)
    inspection = disc.inspect(verify_hash=True)
    layout = inspect_game_layout(disc, inspection.files, verify_hashes=True)
    return import_graphic_override(
        disc,
        layout,
        manifest_path,
        asset_id,
        png_path,
        overrides_path,
        apply_to_identical=apply_to_identical,
    )


def validate_images(
    rom_path: Path | str,
    manifest_path: Path | str,
    overrides_path: Path | str,
):
    disc = RawMode2Disc(rom_path)
    inspection = disc.inspect(verify_hash=True)
    layout = inspect_game_layout(disc, inspection.files, verify_hashes=True)
    return prepare_graphic_overrides(
        disc,
        layout,
        manifest_path,
        overrides_path,
    )


def build_project(
    rom_path: Path | str,
    csv_path: Path | str,
    profile: FontProfile,
    output_bin: Path | str,
    *,
    wrap_columns: int = 30,
    create_patch: bool = True,
    accept_font_warnings: bool = False,
    overwrite: bool = False,
    graphics_manifest_path: Path | str | None = None,
    graphics_overrides_path: Path | str | None = None,
    progress=None,
    is_cancelled: CancellationCheck | None = None,
) -> BuildResult:
    return build_mod(
        BuildOptions(
            rom_path=Path(rom_path),
            csv_path=Path(csv_path),
            font_profile=profile,
            output_bin=Path(output_bin),
            wrap_columns=wrap_columns,
            create_patch=create_patch,
            accept_font_warnings=accept_font_warnings,
            overwrite=overwrite,
            graphics_manifest_path=(
                Path(graphics_manifest_path) if graphics_manifest_path else None
            ),
            graphics_overrides_path=(
                Path(graphics_overrides_path) if graphics_overrides_path else None
            ),
        ),
        progress=progress,
        is_cancelled=is_cancelled,
    )
