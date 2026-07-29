from __future__ import annotations

import json

from hm_btn_tool.project import ProjectConfig, ProjectGuiState
from hm_btn_tool.service import initialize_project_workspace


def test_old_project_config_loads_with_default_gui_state(tmp_path) -> None:
    path = tmp_path / "project.json"
    path.write_text(
        json.dumps(
            {
                "rom_path": "game.bin",
                "csv_path": "translation.csv",
                "font_profile_path": "font-profile.json",
                "graphics_manifest_path": "graphics/manifest.json",
                "graphics_overrides_path": "graphics/overrides.json",
                "output_directory": "build",
                "wrap_columns": 30,
                "rom_sha256": (
                    "41f81532a5fd70d6f79e7b5750513c35eee732d5e31ba144a1db7e90d84d97de"
                ),
            }
        ),
        encoding="utf-8",
    )
    config = ProjectConfig.load(path)
    assert config.gui_state == ProjectGuiState()


def test_project_v2_does_not_persist_local_gui_state(tmp_path) -> None:
    path = tmp_path / "project.json"
    state = ProjectGuiState(
        last_page="graphics",
        graphics_view="grid",
        graphics_search="m00_0001c418",
        graphics_width=256,
        graphics_height=136,
        include_candidates=True,
    )
    ProjectConfig(gui_state=state).save(path)
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["schema_version"] == 2
    assert "gui_state" not in saved
    assert ProjectConfig.load(path).gui_state == ProjectGuiState()


def test_v1_project_migrates_with_backup_on_explicit_save(tmp_path) -> None:
    path = tmp_path / "project.json"
    path.write_text(
        json.dumps(
            {
                "rom_path": "game.bin",
                "csv_path": "translation.csv",
                "font_profile_path": "font-profile.json",
                "graphics_manifest_path": "graphics/manifest.json",
                "graphics_overrides_path": "graphics/overrides.json",
                "output_directory": "build",
                "wrap_columns": 30,
                "rom_sha256": (
                    "41f81532a5fd70d6f79e7b5750513c35eee732d5e31ba144a1db7e90d84d97de"
                ),
            }
        ),
        encoding="utf-8",
    )
    config = ProjectConfig.load(path)
    config.save(path)
    saved = json.loads(path.read_text(encoding="utf-8"))
    backups = list((tmp_path / ".hm-btn" / "backups").glob("project.v1-*.json"))
    assert saved["schema_version"] == 2
    assert saved["resources"]["translations"] == "translation.csv"
    assert len(backups) == 1


def test_initialize_workspace_uses_relative_internal_paths(
    monkeypatch,
    tmp_path,
) -> None:
    rom = tmp_path / "game.bin"
    rom.write_bytes(b"supported")
    font = tmp_path / "font.bdf"
    font.write_text("font", encoding="ascii")
    workspace = tmp_path / "workspace"
    monkeypatch.setattr(
        "hm_btn_tool.service.inspect_rom",
        lambda _path: {"sha256": "supported"},
    )
    result = initialize_project_workspace(rom, workspace, font)
    config = ProjectConfig.load(result.project_path)
    assert config.rom_path == str(rom.resolve())
    assert config.csv_path == "translation.csv"
    assert config.font_profile_path == "font-profile.json"
    assert config.graphics_manifest_path == "graphics/manifest.json"
    assert result.font_path.is_file()
    assert result.graphics_directory.is_dir()
    assert result.build_directory.is_dir()
