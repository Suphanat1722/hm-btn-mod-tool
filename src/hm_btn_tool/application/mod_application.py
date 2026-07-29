from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..font import FontProfile
from ..graphics import remove_graphic_override
from ..project import ProjectConfig, ResolvedProjectPaths
from ..service import (
    build_project,
    export_image_composites,
    export_images,
    extract_text_csv,
    import_image,
    initialize_project_workspace,
    inspect_images,
    inspect_rom,
    preview_font,
    validate_build_preflight,
    validate_images,
    validate_translation,
)
from ..util import bundled_path
from ..vcdiff import apply_vcdiff_patch
from .contracts import CancellationToken, ProgressEvent, ProgressSink, null_progress


@dataclass(frozen=True)
class ProjectSession:
    config: ProjectConfig
    paths: ResolvedProjectPaths


class ModApplication:
    """Project-centric application facade.

    It deliberately contains no argparse, printing, QObjects, or widgets.
    """

    def open_project(self, path: Path | str) -> ProjectSession:
        project_path = Path(path).resolve()
        config = ProjectConfig.load(project_path)
        return ProjectSession(config, config.resolved_paths(project_path))

    def inspect_rom(self, path: Path | str) -> dict[str, Any]:
        return inspect_rom(path)

    def initialize_project(
        self,
        rom: Path | str,
        workspace: Path | str,
        font: Path | str | None = None,
    ) -> Any:
        source_font = (
            Path(font)
            if font is not None
            else bundled_path("third_party/thaixfonts/manop/thai6x14.bdf")
        )
        return initialize_project_workspace(rom, workspace, source_font)

    def extract_text(
        self,
        project: ProjectSession,
        *,
        refresh: bool = False,
    ) -> Any:
        return extract_text_csv(
            project.paths.rom,
            project.paths.translations,
            refresh=refresh,
        )

    def validate_text(self, project: ProjectSession) -> Any:
        return validate_translation(
            project.paths.rom,
            project.paths.translations,
            project.config.wrap_columns,
        )

    def preview_font(
        self,
        project: ProjectSession,
        output: Path | str,
    ) -> Any:
        profile = _load_font_profile(project.paths.font_profile)
        return preview_font(
            project.paths.rom,
            project.paths.translations,
            profile,
            output,
            project.config.wrap_columns,
        )

    def scan_graphics(
        self,
        project: ProjectSession,
        *,
        progress: ProgressSink = null_progress,
        cancellation: CancellationToken | None = None,
    ) -> Any:
        return inspect_images(
            project.paths.rom,
            project.paths.graphics_manifest,
            progress=_legacy_progress(progress),
            is_cancelled=(
                cancellation.legacy_check if cancellation is not None else None
            ),
        )

    def export_graphics(
        self,
        project: ProjectSession,
        output: Path | str,
        **selection: Any,
    ) -> Any:
        return export_images(
            project.paths.rom,
            project.paths.graphics_manifest,
            output,
            **selection,
        )

    def export_composites(
        self,
        project: ProjectSession,
        output: Path | str,
        *,
        archive_member: str,
        group_id: str = "",
        include_candidates: bool = True,
    ) -> Any:
        return export_image_composites(
            project.paths.rom,
            project.paths.graphics_manifest,
            output,
            archive_member=archive_member,
            group_id=group_id,
            include_candidates=include_candidates,
        )

    def import_graphic(
        self,
        project: ProjectSession,
        asset_id: str,
        png: Path | str,
        *,
        apply_to_identical: bool = False,
    ) -> Any:
        return import_image(
            project.paths.rom,
            project.paths.graphics_manifest,
            asset_id,
            png,
            project.paths.graphics_overrides,
            apply_to_identical=apply_to_identical,
        )

    def validate_graphics(self, project: ProjectSession) -> Any:
        return validate_images(
            project.paths.rom,
            project.paths.graphics_manifest,
            project.paths.graphics_overrides,
        )

    def remove_graphic(self, project: ProjectSession, asset_id: str) -> bool:
        return remove_graphic_override(
            project.paths.graphics_overrides,
            asset_id,
        )

    def validate_project(
        self,
        project: ProjectSession,
        output: Path | str,
    ) -> Any:
        profile = _load_font_profile(project.paths.font_profile)
        manifest = project.paths.graphics_manifest
        overrides = project.paths.graphics_overrides
        graphics_enabled = manifest.is_file() and overrides.is_file()
        return validate_build_preflight(
            project.paths.rom,
            project.paths.translations,
            profile,
            output,
            wrap_columns=project.config.wrap_columns,
            graphics_manifest_path=manifest if graphics_enabled else None,
            graphics_overrides_path=overrides if graphics_enabled else None,
        )

    def build(
        self,
        project: ProjectSession,
        output: Path | str,
        *,
        overwrite: bool = False,
        progress: ProgressSink = null_progress,
        cancellation: CancellationToken | None = None,
    ) -> Any:
        profile = _load_font_profile(project.paths.font_profile)
        manifest = project.paths.graphics_manifest
        overrides = project.paths.graphics_overrides
        graphics_enabled = manifest.is_file() and overrides.is_file()
        return build_project(
            project.paths.rom,
            project.paths.translations,
            profile,
            output,
            wrap_columns=project.config.wrap_columns,
            create_patch=project.config.create_patch,
            accept_font_warnings=project.config.accept_font_warnings,
            overwrite=overwrite,
            graphics_manifest_path=manifest if graphics_enabled else None,
            graphics_overrides_path=overrides if graphics_enabled else None,
            progress=_legacy_progress(progress),
            is_cancelled=(
                cancellation.legacy_check if cancellation is not None else None
            ),
        )

    def apply_patch(
        self,
        source: Path | str,
        patch: Path | str,
        output: Path | str,
    ) -> None:
        inspect_rom(source)
        apply_vcdiff_patch(source, patch, output)


def _legacy_progress(
    sink: ProgressSink,
) -> Callable[[str, int, int], None]:
    def report(stage: str, current: int, total: int) -> None:
        sink(ProgressEvent(stage, current, total))

    return report


def _load_font_profile(path: Path) -> FontProfile:
    profile = FontProfile.load(path)
    source = Path(profile.source_path)
    if not source.is_absolute():
        profile.source_path = str((path.parent / source).resolve())
    return profile
