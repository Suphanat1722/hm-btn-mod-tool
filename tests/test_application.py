from __future__ import annotations

import json
from pathlib import Path

import pytest

from hm_btn_tool.application import (
    CancellationToken,
    ModApplication,
    ProgressEvent,
)
from hm_btn_tool.application import mod_application as application_module
from hm_btn_tool.application.contracts import null_progress
from hm_btn_tool.cli import build_parser
from hm_btn_tool.errors import BuildError, OperationCancelled
from hm_btn_tool.font import FontProfile
from hm_btn_tool.game_profile import get_game_profile
from hm_btn_tool.project import ProjectConfig


def test_grouped_cli_shape_is_project_centric() -> None:
    parser = build_parser()
    args = parser.parse_args(["project", "build", "project.json"])
    assert args.group == "project"
    assert args.action == "build"
    assert str(args.project) == "project.json"


def test_game_profile_registry_exposes_supported_revision() -> None:
    profile = get_game_profile("hm-btn-usa")
    assert profile.display_name == "Harvest Moon: Back to Nature (USA)"
    assert len(profile.message_archive_indices) == 5
    assert sum(profile.message_record_counts) == 6011


def test_cancellation_token_adapts_to_legacy_callback() -> None:
    token = CancellationToken()
    assert token.legacy_check() is False
    token.cancel()
    assert token.legacy_check() is True
    with pytest.raises(OperationCancelled):
        token.raise_if_cancelled()
    null_progress(ProgressEvent("done", 1, 1))


def test_progress_event_is_an_immutable_boundary_type() -> None:
    event = ProgressEvent("scan", 2, 10, "graphics")
    assert (event.stage, event.current, event.total) == ("scan", 2, 10)
    with pytest.raises(AttributeError):
        event.current = 3  # type: ignore[misc]


def test_project_v2_round_trip_keeps_build_defaults(tmp_path) -> None:
    path = tmp_path / "hm-btn-project.json"
    ProjectConfig(
        rom_path="game.bin",
        create_patch=False,
        accept_font_warnings=True,
    ).save(path)
    raw = json.loads(path.read_text(encoding="utf-8"))
    loaded = ProjectConfig.load(path)
    assert raw["schema_version"] == 2
    assert raw["game_profile"] == "hm-btn-usa"
    assert loaded.create_patch is False
    assert loaded.accept_font_warnings is True


def test_application_facade_routes_project_use_cases(monkeypatch, tmp_path) -> None:
    project_path = tmp_path / "hm-btn-project.json"
    ProjectConfig(
        rom_path="game.bin",
        csv_path="translation.csv",
        font_profile_path="font-profile.json",
        graphics_manifest_path="graphics/manifest.json",
        graphics_overrides_path="graphics/overrides.json",
        output_directory="build",
    ).save(project_path)
    FontProfile(source_path="fonts/test.bdf").save(tmp_path / "font-profile.json")
    app = ModApplication()
    session = app.open_project(project_path)
    sentinel = object()
    recorded: dict[str, object] = {}

    monkeypatch.setattr(
        application_module,
        "inspect_rom",
        lambda path: {"path": str(path)},
    )
    assert app.inspect_rom("game.bin") == {"path": "game.bin"}

    def initialize(rom, workspace, font):
        recorded["font"] = font
        return sentinel

    monkeypatch.setattr(application_module, "initialize_project_workspace", initialize)
    assert app.initialize_project("game.bin", tmp_path / "new", "font.bdf") is sentinel
    assert recorded["font"] == Path("font.bdf")
    assert app.initialize_project("game.bin", tmp_path / "new") is sentinel

    monkeypatch.setattr(
        application_module,
        "extract_text_csv",
        lambda rom, csv, refresh=False: (rom, csv, refresh),
    )
    assert app.extract_text(session, refresh=True)[2] is True

    monkeypatch.setattr(
        application_module,
        "validate_translation",
        lambda rom, csv, wrap: (rom, csv, wrap),
    )
    assert app.validate_text(session)[2] == 30

    def preview(rom, csv, profile, output, wrap):
        recorded["font_source"] = profile.source_path
        return output

    monkeypatch.setattr(application_module, "preview_font", preview)
    assert app.preview_font(session, "preview.png") == "preview.png"
    assert Path(str(recorded["font_source"])).is_absolute()

    def scan(rom, manifest, progress, is_cancelled):
        progress("scan", 1, 2)
        recorded["cancelled"] = is_cancelled()
        return sentinel

    monkeypatch.setattr(application_module, "inspect_images", scan)
    progress: list[ProgressEvent] = []
    token = CancellationToken()
    assert (
        app.scan_graphics(
            session,
            progress=progress.append,
            cancellation=token,
        )
        is sentinel
    )
    assert progress == [ProgressEvent("scan", 1, 2)]
    assert recorded["cancelled"] is False

    monkeypatch.setattr(
        application_module,
        "export_images",
        lambda rom, manifest, output, **selection: selection,
    )
    assert app.export_graphics(session, "out", all_supported=True) == {
        "all_supported": True
    }

    monkeypatch.setattr(
        application_module,
        "export_image_composites",
        lambda *args, **kwargs: kwargs,
    )
    composites = app.export_composites(
        session,
        "out",
        archive_member="objcg/gf.bin",
        group_id="g",
    )
    assert composites["archive_member"] == "objcg/gf.bin"

    monkeypatch.setattr(
        application_module,
        "import_image",
        lambda *args, **kwargs: kwargs["apply_to_identical"],
    )
    assert app.import_graphic(
        session,
        "asset",
        "image.png",
        apply_to_identical=True,
    )

    monkeypatch.setattr(
        application_module,
        "validate_images",
        lambda rom, manifest, overrides: sentinel,
    )
    assert app.validate_graphics(session) is sentinel
    monkeypatch.setattr(
        application_module,
        "remove_graphic_override",
        lambda path, asset_id: asset_id == "asset",
    )
    assert app.remove_graphic(session, "asset")

    monkeypatch.setattr(
        application_module,
        "validate_build_preflight",
        lambda *args, **kwargs: kwargs,
    )
    preflight = app.validate_project(session, "output.bin")
    assert preflight["wrap_columns"] == 30
    assert preflight["graphics_manifest_path"] is None

    (tmp_path / "graphics").mkdir()
    session.paths.graphics_manifest.write_text("{}", encoding="utf-8")
    session.paths.graphics_overrides.write_text("{}", encoding="utf-8")

    def build(*args, **kwargs):
        kwargs["progress"]("build", 1, 1)
        recorded["build_cancelled"] = kwargs["is_cancelled"]()
        return kwargs

    monkeypatch.setattr(application_module, "build_project", build)
    result = app.build(
        session,
        "output.bin",
        overwrite=True,
        progress=progress.append,
        cancellation=token,
    )
    assert result["overwrite"] is True
    assert result["graphics_manifest_path"] == session.paths.graphics_manifest
    assert recorded["build_cancelled"] is False

    applied: list[tuple[object, object, object]] = []
    monkeypatch.setattr(application_module, "inspect_rom", lambda _path: {})
    monkeypatch.setattr(
        application_module,
        "apply_vcdiff_patch",
        lambda source, patch, output: applied.append((source, patch, output)),
    )
    app.apply_patch("source.bin", "mod.xdelta", "output.bin")
    assert applied == [("source.bin", "mod.xdelta", "output.bin")]


def test_application_unknown_profile_and_patch_invariants() -> None:
    with pytest.raises(KeyError, match="unknown game profile"):
        get_game_profile("unknown")

    from hm_btn_tool.domain import LogicalPatch, PatchSet

    patches = PatchSet()
    patches.add(LogicalPatch("empty", 0, 0, b""))
    assert patches.operations == ()
    with pytest.raises(BuildError, match="must not be negative"):
        patches.add(LogicalPatch("bad", 0, -1, b"x"))
