from __future__ import annotations

import os
import time
from dataclasses import replace
from io import BytesIO
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PIL import Image
from PySide6.QtCore import QLocale, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication, QSpinBox, QTableView

from hm_btn_tool.csvio import TranslationRow
from hm_btn_tool.graphics import (
    GENERIC_RLE_8BPP_CODEC,
    RLE_4BPP_CODEC,
    GraphicAsset,
    GraphicsManifest,
)
from hm_btn_tool.service import (
    GraphicsExportRequest,
    GraphicsSession,
    asset_capabilities,
    plan_image_export,
)
from hm_btn_tool.text import Message, token_hash
from hm_btn_tool.translation import prepare_translation
from hm_btn_tool.ui.delegates import SearchHighlightDelegate
from hm_btn_tool.ui.i18n import ENGLISH, THAI, UiLanguage
from hm_btn_tool.ui.main_window import MainWindow
from hm_btn_tool.ui.models import (
    GraphicsAssetModel,
    GraphicsFilterProxy,
    TranslationFilterProxy,
    TranslationTableModel,
)

pytestmark = pytest.mark.gui


def _asset(
    asset_id: str,
    *,
    codec: str = RLE_4BPP_CODEC,
    status: str = "editable",
    width: int = 80,
    height: int = 24,
) -> GraphicAsset:
    return GraphicAsset(
        asset_id=asset_id,
        codec=codec,
        status=status,
        archive_member_index=0,
        archive_member="objcg/gf.bin",
        record_offset=0x100,
        packed_size=10,
        capacity=10,
        width=width,
        height=height,
        pixel_format="indexed4",
        vram_x=0,
        vram_y=0,
        width_words=max(1, width // 4),
        palette_offset=0,
        palette_x=0,
        palette_y=0,
        palette_words=tuple(range(16)),
        palette_sha256="a" * 64,
        source_sha256="b" * 64,
        bits_per_pixel=4,
        record_size=22,
        group_id="group",
    )


def _translation_row() -> TranslationRow:
    return TranslationRow(
        message_id="m0_0000",
        bank=0,
        record=0,
        source_en="Hello",
        translation_th="",
        status="todo",
        note="",
        source_hash="a" * 64,
        control_signature="",
    )


def test_translation_editor_tracks_dirty_undo_and_filters() -> None:
    model = TranslationTableModel()
    model.set_rows([_translation_row()])
    assert model.setData(model.index(0, 2), "สวัสดี", Qt.EditRole)
    assert model.is_dirty
    assert model.rows[0].translation_th == "สวัสดี"
    model.undo()
    assert model.rows[0].translation_th == ""
    model.redo()
    assert model.rows[0].translation_th == "สวัสดี"

    proxy = TranslationFilterProxy()
    proxy.setSourceModel(model)
    proxy.set_status("final")
    assert proxy.rowCount() == 0
    proxy.set_status("todo")
    assert proxy.rowCount() == 1


def test_translation_validation_marks_capacity_issue_and_shows_length() -> None:
    message = Message(
        message_id="slus_00001000",
        bank=-1,
        record=0x1000,
        tokens=(),
        source_text="Test",
        source_hash=token_hash(()),
        control_signature="",
        source_kind="executable",
        source_offset=0x1000,
        token_capacity=3,
    )
    row = replace(
        _translation_row(),
        message_id=message.message_id,
        bank=message.bank,
        record=message.record,
        source_en=message.source_text,
        translation_th="กขค",
        source_hash=message.source_hash,
    )
    plan = prepare_translation([message], [row], wrap_columns=0)
    model = TranslationTableModel()
    model.set_rows([row])
    model.set_validation_plan(plan, 0)

    assert model.row_has_issue(0)
    assert model.index(0, 5).data(Qt.DisplayRole) == "4/3"
    proxy = TranslationFilterProxy()
    proxy.setSourceModel(model)
    proxy.set_issues_only(True)
    assert proxy.rowCount() == 1


def test_translation_search_does_not_match_across_thai_syllables() -> None:
    model = TranslationTableModel()
    rows = [
        replace(
            _translation_row(),
            message_id="false",
            translation_th=(
                "\u0e09\u0e31\u0e19\u0e21\u0e35 "
                "\u0e09\u0e31\u0e19\u0e21\u0e32\u0e01 "
                "\u0e09\u0e31\u0e19\u0e21\u0e31\u0e01"
            ),
        ),
        replace(
            _translation_row(),
            message_id="dessert",
            translation_th="\u0e02\u0e19\u0e21",
        ),
        replace(
            _translation_row(),
            message_id="milk",
            translation_th="\u0e19\u0e21\u0e02\u0e19\u0e32\u0e14 S",
        ),
        replace(
            _translation_row(),
            message_id="recipe",
            translation_th="\u0e17\u0e33\u0e19\u0e21\u0e1c\u0e25\u0e44\u0e21\u0e49",
        ),
        replace(
            _translation_row(),
            message_id="drink",
            translation_th="\u0e14\u0e37\u0e48\u0e21\u0e19\u0e21\u0e17\u0e38\u0e01\u0e27\u0e31\u0e19",
        ),
    ]
    model.set_rows(rows)
    proxy = TranslationFilterProxy()
    proxy.setSourceModel(model)

    proxy.set_search("\u0e19\u0e21")

    assert proxy.rowCount() == 3
    visible_ids = {
        proxy.index(row, 0).data(Qt.DisplayRole) for row in range(proxy.rowCount())
    }
    assert visible_ids == {"milk", "recipe", "drink"}

    delegate = SearchHighlightDelegate()
    delegate.set_search("\u0e19\u0e21")
    assert delegate.highlight_spans("\u0e02\u0e19\u0e21") == ()
    assert delegate.highlight_spans(
        "\u0e17\u0e33\u0e19\u0e21\u0e1c\u0e25\u0e44\u0e21\u0e49"
    ) == ((2, 2),)


def test_translation_search_highlight_is_painted() -> None:
    app = QApplication.instance() or QApplication([])
    model = TranslationTableModel()
    model.set_rows(
        [
            replace(
                _translation_row(),
                translation_th="\u0e17\u0e33\u0e19\u0e21\u0e1c\u0e25\u0e44\u0e21\u0e49",
            )
        ]
    )
    proxy = TranslationFilterProxy()
    proxy.setSourceModel(model)
    proxy.set_search("\u0e19\u0e21")
    table = QTableView()
    table.setModel(proxy)
    table.resize(640, 100)
    table.setColumnWidth(2, 300)
    delegate = SearchHighlightDelegate(table)
    delegate.set_search("\u0e19\u0e21")
    table.setItemDelegate(delegate)
    table.show()
    app.processEvents()

    image = table.grab().toImage()
    highlight = QColor("#ffd54f").rgb()
    assert any(
        image.pixel(x, y) == highlight
        for y in range(image.height())
        for x in range(image.width())
    )
    table.close()


def test_asset_capabilities_keep_generic_upload_read_only() -> None:
    editable = _asset("editable")
    generic = _asset(
        "m00_0001c418",
        codec=GENERIC_RLE_8BPP_CODEC,
        status="candidate-readonly",
        width=256,
        height=136,
    )
    assert asset_capabilities(editable).can_import
    capability = asset_capabilities(generic)
    assert capability.can_preview
    assert capability.can_export
    assert capability.can_composite
    assert not capability.can_import
    assert "read-only" in capability.import_block_reason.lower()


def test_graphics_filter_and_checked_state() -> None:
    app = QApplication.instance() or QApplication([])
    model = GraphicsAssetModel()
    model.set_assets(
        (
            _asset("m00_0001c418", width=256, height=136),
            _asset("m00_00023024", width=160, height=24),
            _asset("other", width=32, height=32),
        )
    )
    proxy = GraphicsFilterProxy()
    proxy.setSourceModel(model)
    proxy.set_filters(
        search="",
        member="",
        codec="",
        status="",
        width=256,
        height=136,
        title_only=False,
    )
    assert proxy.rowCount() == 1
    proxy.set_filters(
        search="",
        member="",
        codec="",
        status="",
        width=0,
        height=0,
        title_only=True,
    )
    assert proxy.rowCount() == 2
    assert model.setData(
        model.index(0, 0),
        Qt.Checked,
        role=Qt.CheckStateRole,
    )
    assert model.checked_ids() == ("m00_0001c418",)
    assert app is not None


def test_export_plan_counts_editable_and_candidates() -> None:
    editable = _asset("editable")
    candidate = _asset("candidate", status="candidate-readonly")
    manifest = GraphicsManifest(
        schema_version=2,
        tool_version="test",
        source_rom_sha256=(
            "41f81532a5fd70d6f79e7b5750513c35eee732d5e31ba144a1db7e90d84d97de"
        ),
        assets=(editable, candidate),
        unsupported=(),
    )
    session = GraphicsSession(
        Path("game.bin"),
        Path("manifest.json"),
        None,
        None,
        manifest,
    )
    editable_only = plan_image_export(
        session,
        GraphicsExportRequest(all_readable=True),
    )
    assert len(editable_only.assets) == 1
    all_assets = plan_image_export(
        session,
        GraphicsExportRequest(all_readable=True, include_candidates=True),
    )
    assert len(all_assets.assets) == 2
    assert all_assets.editable_count == 1
    assert all_assets.candidate_count == 1


def test_main_window_has_six_resizable_pages(monkeypatch) -> None:
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(MainWindow, "_open_last_project", lambda self: None)
    window = MainWindow()
    assert window.pages.count() == 6
    window.resize(1024, 700)
    assert window.minimumSize().width() == 1024
    assert window.minimumSize().height() == 700
    window.close()
    assert app is not None


def test_language_catalogs_match_and_numeric_widgets_use_ascii(monkeypatch) -> None:
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(MainWindow, "_open_last_project", lambda self: None)
    QLocale.setDefault(QLocale(QLocale.Thai, QLocale.Thailand))
    window = MainWindow(UiLanguage.ENGLISH)
    assert set(ENGLISH) == set(THAI)
    assert window.navigation.item(0).text() == "Project"
    assert window.font_size_spin.text() == "12"
    thai_digits = set("๐๑๒๓๔๕๖๗๘๙")
    assert not any(
        thai_digits.intersection(widget.text())
        for widget in window.findChildren(QSpinBox)
    )
    window.close()
    QLocale.setDefault(QLocale.c())
    assert app is not None


@pytest.mark.parametrize(
    ("view_name", "view_attribute"),
    (
        ("table", "graphics_table"),
        ("grid", "graphics_grid"),
    ),
)
def test_graphics_views_queue_visible_thumbnails_without_selection(
    monkeypatch,
    tmp_path,
    view_name,
    view_attribute,
) -> None:
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(MainWindow, "_open_last_project", lambda self: None)
    assets = (
        _asset("first"),
        _asset("second"),
    )
    manifest = GraphicsManifest(
        schema_version=2,
        tool_version="test",
        source_rom_sha256=(
            "41f81532a5fd70d6f79e7b5750513c35eee732d5e31ba144a1db7e90d84d97de"
        ),
        assets=assets,
        unsupported=(),
    )
    session = GraphicsSession(
        tmp_path / "game.bin",
        tmp_path / "manifest.json",
        None,
        None,
        manifest,
    )
    (tmp_path / "game.bin").write_bytes(b"rom")
    (tmp_path / "manifest.json").write_text("{}", encoding="utf-8")
    rendered: list[str] = []

    def preview(_session, asset_id):
        rendered.append(asset_id)
        output = BytesIO()
        Image.new("RGBA", (8, 8), (255, 0, 0, 255)).save(output, "PNG")
        return output.getvalue()

    monkeypatch.setattr(
        "hm_btn_tool.ui.main_window.open_graphics_session",
        lambda _rom, _manifest: session,
    )
    monkeypatch.setattr(
        "hm_btn_tool.ui.main_window.render_image_preview",
        preview,
    )
    window = MainWindow(UiLanguage.ENGLISH)
    window.rom_edit.setText(str(tmp_path / "game.bin"))
    window.graphics_manifest_edit.setText(str(tmp_path / "manifest.json"))
    window.graphics_manifest = manifest
    window.graphics_model.set_assets(assets)
    window.resize(1200, 800)
    window.show()
    window._set_graphics_view(view_name)
    window.navigation.setCurrentRow(3)
    deadline = time.time() + 5
    while time.time() < deadline and not all(
        window.graphics_model.has_thumbnail(asset.asset_id) for asset in assets
    ):
        app.processEvents()
        time.sleep(0.01)
    view = getattr(window, view_attribute)
    assert view.selectionModel().selectedIndexes() == []
    assert set(rendered) == {"first", "second"}
    assert all(window.graphics_model.has_thumbnail(asset.asset_id) for asset in assets)
    window.thumbnail_pool.waitForDone(1000)
    window.close()
