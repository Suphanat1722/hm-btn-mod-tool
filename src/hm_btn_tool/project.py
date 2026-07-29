from __future__ import annotations

import json
import shutil
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from .errors import FormatError
from .profile import ROM_SHA256
from .util import atomic_write_json

PROJECT_SCHEMA_VERSION = 2
DEFAULT_GAME_PROFILE = "hm-btn-usa"


@dataclass
class ProjectGuiState:
    """Legacy per-project GUI state.

    Version 2 stores UI preferences in QSettings instead of the portable
    project document.  The type remains available while the GUI migration is
    completed and so version-1 documents can be read without losing context.
    """

    last_page: str = "project"
    graphics_view: str = "table"
    graphics_search: str = ""
    graphics_member: str = ""
    graphics_codec: str = ""
    graphics_status: str = ""
    graphics_width: int = 0
    graphics_height: int = 0
    include_candidates: bool = False
    export_directory: str = "graphics/exports"
    composite_directory: str = "graphics/composites"


@dataclass(frozen=True)
class ResolvedProjectPaths:
    project: Path
    root: Path
    rom: Path
    translations: Path
    font_profile: Path
    graphics_manifest: Path
    graphics_overrides: Path
    output_directory: Path
    local_state: Path


@dataclass
class ProjectConfig:
    """In-memory project configuration with a version-2 disk representation.

    Flat attributes intentionally remain available to the existing GUI and
    service functions.  This compatibility surface lets the storage schema
    migrate independently from the rest of the application.
    """

    rom_path: str = ""
    rom_sha256: str = ROM_SHA256
    csv_path: str = "translation.csv"
    font_profile_path: str = "font-profile.json"
    graphics_manifest_path: str = "graphics/manifest.json"
    graphics_overrides_path: str = "graphics/overrides.json"
    output_directory: str = "build"
    wrap_columns: int = 30
    create_patch: bool = True
    accept_font_warnings: bool = False
    game_profile: str = DEFAULT_GAME_PROFILE
    gui_state: ProjectGuiState = field(default_factory=ProjectGuiState)
    _loaded_schema_version: int = field(
        default=PROJECT_SCHEMA_VERSION,
        init=False,
        repr=False,
        compare=False,
    )

    @classmethod
    def load(cls, path: Path | str) -> ProjectConfig:
        config_path = Path(path)
        try:
            value = json.loads(config_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise FormatError(f"cannot read project config: {config_path}") from exc
        if not isinstance(value, dict):
            raise FormatError("project config must be a JSON object")

        schema_version = value.get("schema_version")
        if schema_version is None:
            config = cls._from_v1(value)
            config._loaded_schema_version = 1
        elif schema_version == PROJECT_SCHEMA_VERSION:
            config = cls._from_v2(value)
            config._loaded_schema_version = PROJECT_SCHEMA_VERSION
        else:
            raise FormatError(f"unsupported project schema version: {schema_version!r}")
        config._validate()
        return config

    @classmethod
    def _from_v1(cls, value: dict[str, Any]) -> ProjectConfig:
        allowed = {
            "rom_path",
            "rom_sha256",
            "csv_path",
            "font_profile_path",
            "graphics_manifest_path",
            "graphics_overrides_path",
            "output_directory",
            "wrap_columns",
            "gui_state",
        }
        unknown = sorted(set(value) - allowed)
        if unknown:
            raise FormatError("unknown project fields: " + ", ".join(unknown))
        raw_gui_state = value.get("gui_state", {})
        gui_state = _load_gui_state(raw_gui_state)
        return cls(
            rom_path=str(value.get("rom_path", "")),
            rom_sha256=str(value.get("rom_sha256", ROM_SHA256)),
            csv_path=str(value.get("csv_path", "translation.csv")),
            font_profile_path=str(value.get("font_profile_path", "font-profile.json")),
            graphics_manifest_path=str(
                value.get("graphics_manifest_path", "graphics/manifest.json")
            ),
            graphics_overrides_path=str(
                value.get("graphics_overrides_path", "graphics/overrides.json")
            ),
            output_directory=str(value.get("output_directory", "build")),
            wrap_columns=int(value.get("wrap_columns", 30)),
            gui_state=gui_state,
        )

    @classmethod
    def _from_v2(cls, value: dict[str, Any]) -> ProjectConfig:
        allowed = {
            "schema_version",
            "game_profile",
            "rom",
            "resources",
            "text",
            "build",
        }
        unknown = sorted(set(value) - allowed)
        if unknown:
            raise FormatError("unknown project fields: " + ", ".join(unknown))
        rom = _require_object(value, "rom")
        resources = _require_object(value, "resources")
        text = _require_object(value, "text")
        build = _require_object(value, "build")
        _reject_unknown(rom, {"path", "sha256"}, "rom")
        _reject_unknown(
            resources,
            {
                "translations",
                "font_profile",
                "graphics_manifest",
                "graphics_overrides",
            },
            "resources",
        )
        _reject_unknown(text, {"wrap_columns"}, "text")
        _reject_unknown(
            build,
            {"output_directory", "create_patch", "accept_font_warnings"},
            "build",
        )
        return cls(
            rom_path=str(rom.get("path", "")),
            rom_sha256=str(rom.get("sha256", ROM_SHA256)),
            csv_path=str(resources.get("translations", "translation.csv")),
            font_profile_path=str(resources.get("font_profile", "font-profile.json")),
            graphics_manifest_path=str(
                resources.get("graphics_manifest", "graphics/manifest.json")
            ),
            graphics_overrides_path=str(
                resources.get("graphics_overrides", "graphics/overrides.json")
            ),
            output_directory=str(build.get("output_directory", "build")),
            wrap_columns=int(text.get("wrap_columns", 30)),
            create_patch=bool(build.get("create_patch", True)),
            accept_font_warnings=bool(build.get("accept_font_warnings", False)),
            game_profile=str(value.get("game_profile", DEFAULT_GAME_PROFILE)),
        )

    def save(self, path: Path | str) -> None:
        config_path = Path(path)
        if (
            self._loaded_schema_version < PROJECT_SCHEMA_VERSION
            and config_path.exists()
        ):
            backup_root = config_path.parent / ".hm-btn" / "backups"
            backup_root.mkdir(parents=True, exist_ok=True)
            timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            backup_path = backup_root / f"{config_path.stem}.v1-{timestamp}.json"
            shutil.copy2(config_path, backup_path)
        self._validate()
        atomic_write_json(config_path, self.to_dict())
        self._loaded_schema_version = PROJECT_SCHEMA_VERSION

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": PROJECT_SCHEMA_VERSION,
            "game_profile": self.game_profile,
            "rom": {
                "path": self.rom_path,
                "sha256": self.rom_sha256,
            },
            "resources": {
                "translations": self.csv_path,
                "font_profile": self.font_profile_path,
                "graphics_manifest": self.graphics_manifest_path,
                "graphics_overrides": self.graphics_overrides_path,
            },
            "text": {
                "wrap_columns": self.wrap_columns,
            },
            "build": {
                "output_directory": self.output_directory,
                "create_patch": self.create_patch,
                "accept_font_warnings": self.accept_font_warnings,
            },
        }

    def resolve(self, value: str, project_path: Path | str) -> Path:
        path = Path(value)
        if path.is_absolute():
            return path.resolve()
        return (Path(project_path).resolve().parent / path).resolve()

    def resolved_paths(self, project_path: Path | str) -> ResolvedProjectPaths:
        project = Path(project_path).resolve()
        root = project.parent
        return ResolvedProjectPaths(
            project=project,
            root=root,
            rom=self.resolve(self.rom_path, project),
            translations=self.resolve(self.csv_path, project),
            font_profile=self.resolve(self.font_profile_path, project),
            graphics_manifest=self.resolve(self.graphics_manifest_path, project),
            graphics_overrides=self.resolve(self.graphics_overrides_path, project),
            output_directory=self.resolve(self.output_directory, project),
            local_state=root / ".hm-btn",
        )

    def _validate(self) -> None:
        if self.wrap_columns <= 0:
            raise FormatError("wrap_columns must be positive")
        if self.rom_sha256.lower() != ROM_SHA256:
            raise FormatError("project ROM hash is not the supported USA SHA-256")
        if self.game_profile != DEFAULT_GAME_PROFILE:
            raise FormatError(f"unknown game profile: {self.game_profile}")
        _validate_gui_state(self.gui_state)


def _require_object(value: dict[str, Any], key: str) -> dict[str, Any]:
    child = value.get(key, {})
    if not isinstance(child, dict):
        raise FormatError(f"{key} must be an object")
    return child


def _reject_unknown(
    value: dict[str, Any],
    allowed: set[str],
    label: str,
) -> None:
    unknown = sorted(set(value) - allowed)
    if unknown:
        raise FormatError(f"unknown {label} fields: " + ", ".join(unknown))


def _load_gui_state(value: object) -> ProjectGuiState:
    if not isinstance(value, dict):
        raise FormatError("gui_state must be an object")
    allowed = {item.name for item in ProjectGuiState.__dataclass_fields__.values()}
    unknown = sorted(set(value) - allowed)
    if unknown:
        raise FormatError("unknown gui_state fields: " + ", ".join(unknown))
    state = ProjectGuiState(**value)
    _validate_gui_state(state)
    return state


def _validate_gui_state(state: ProjectGuiState) -> None:
    if state.last_page not in {
        "project",
        "translation",
        "font",
        "graphics",
        "build",
        "logs",
    }:
        raise FormatError("gui_state.last_page is invalid")
    if state.graphics_view not in {"table", "grid"}:
        raise FormatError("gui_state.graphics_view is invalid")
    if state.graphics_width < 0 or state.graphics_height < 0:
        raise FormatError("graphics dimensions must not be negative")
