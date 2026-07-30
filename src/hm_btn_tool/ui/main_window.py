from __future__ import annotations

import hashlib
import json
import os
import sys
from collections.abc import Callable
from contextlib import suppress
from dataclasses import asdict
from pathlib import Path
from typing import Any

from PySide6.QtCore import (
    QEvent,
    QLocale,
    QProcess,
    QSettings,
    QSize,
    Qt,
    QThreadPool,
    QTimer,
    QUrl,
)
from PySide6.QtGui import QAction, QActionGroup, QDesktopServices, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListView,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QSplitter,
    QStackedWidget,
    QTableView,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..application import ModApplication
from ..font import FontProfile
from ..graphics import GraphicAsset, load_graphics_manifest, remove_graphic_override
from ..profile import APP_NAME, VERSION
from ..project import ProjectConfig, ProjectGuiState
from ..service import (
    GraphicsExportRequest,
    GraphicsSession,
    asset_capabilities,
    build_project,
    bulk_export_images,
    export_image_composites,
    extract_text_csv,
    import_image,
    inspect_images,
    open_graphics_session,
    plan_image_export,
    preview_font,
    render_image_preview,
    validate_build_preflight,
    validate_images,
    validate_translation,
)
from ..util import bundled_path
from .delegates import SearchHighlightDelegate
from .i18n import UiLanguage, ascii_number, text
from .models import (
    GraphicsAssetModel,
    GraphicsFilterProxy,
    TranslationFilterProxy,
    TranslationTableModel,
)
from .tasks import ThumbnailJob, Worker
from .translation_workspace import TranslationWorkspace
from .widgets import ImagePreview

PAGE_KEYS = ("project", "translation", "font", "graphics", "build", "logs")
PAGE_LABEL_KEYS = (
    "nav.project",
    "nav.translation",
    "nav.font",
    "nav.graphics",
    "nav.build",
    "nav.logs",
)


class MainWindow(QMainWindow):
    def __init__(
        self,
        language: UiLanguage = UiLanguage.ENGLISH,
        application: ModApplication | None = None,
    ) -> None:
        super().__init__()
        self.language = language
        self.application = application or ModApplication()
        self.setWindowTitle(f"{APP_NAME} — v{VERSION}")
        self.resize(1280, 820)
        self.setMinimumSize(1024, 700)
        self.thread_pool = QThreadPool.globalInstance()
        self.thumbnail_pool = QThreadPool(self)
        self.thumbnail_pool.setMaxThreadCount(2)
        self.worker: Worker | None = None
        self.project_path: Path | None = None
        self.project_config: ProjectConfig | None = None
        self.graphics_manifest = None
        self.graphics_session: GraphicsSession | None = None
        self._graphics_session_key: tuple[str, str] | None = None
        self._graphics_session_loading = False
        self._graphics_session_callbacks: list[Callable[[], None]] = []
        self._graphics_generation = 0
        self._thumbnail_jobs: dict[tuple[int, str], ThumbnailJob] = {}
        self.last_output_folder: Path | None = None
        self.last_export_directory = ""
        self.last_composite_directory = ""
        self.settings = QSettings("HM-BTN", "HM-BTN-Mod-Tool")
        self._build_ui()
        self._build_settings_menu()
        self.translation_workspace: TranslationWorkspace | None = None
        self.translation_recovery_timer = QTimer(self)
        self.translation_recovery_timer.setSingleShot(True)
        self.translation_recovery_timer.setInterval(800)
        self.translation_recovery_timer.timeout.connect(
            self._write_translation_recovery
        )
        save_action = QAction(self)
        save_action.setShortcut("Ctrl+S")
        save_action.triggered.connect(self._save_current)
        self.addAction(save_action)
        self._restore_window_state()
        QTimer.singleShot(0, self._open_last_project)

    def _t(self, key: str, **values: object) -> str:
        return text(self.language, key, **values)

    def _b(self, english: str, thai: str) -> str:
        return thai if self.language == UiLanguage.THAI else english

    def _build_ui(self) -> None:
        root = QWidget()
        root_layout = QVBoxLayout(root)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        header = QFrame()
        header.setObjectName("appHeader")
        header_layout = QHBoxLayout(header)
        title = QLabel(APP_NAME)
        title.setObjectName("appTitle")
        header_layout.addWidget(title)
        self.header_project = QLabel(self._t("project.no_project"))
        self.header_project.setObjectName("muted")
        header_layout.addWidget(self.header_project, 1)
        header_layout.addWidget(QLabel(f"v{VERSION}"))
        root_layout.addWidget(header)

        body = QSplitter()
        body.setChildrenCollapsible(False)
        self.navigation = QListWidget()
        self.navigation.setObjectName("navigation")
        self.navigation.setFixedWidth(178)
        for key in PAGE_LABEL_KEYS:
            item = QListWidgetItem(self._t(key))
            item.setSizeHint(QSize(160, 46))
            self.navigation.addItem(item)
        body.addWidget(self.navigation)
        self.pages = QStackedWidget()
        self.pages.addWidget(self._project_page())
        self.pages.addWidget(self._translation_page())
        self.pages.addWidget(self._font_page())
        self.pages.addWidget(self._graphics_page())
        self.pages.addWidget(self._build_page())
        self.pages.addWidget(self._logs_page())
        body.addWidget(self.pages)
        body.setStretchFactor(1, 1)
        root_layout.addWidget(body, 1)

        task_bar = QFrame()
        task_bar.setObjectName("taskBar")
        task_layout = QHBoxLayout(task_bar)
        self.task_label = QLabel(self._t("common.ready"))
        task_layout.addWidget(self.task_label)
        self.progress_bar = QProgressBar()
        self.progress_bar.setLocale(QLocale.c())
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setTextVisible(True)
        task_layout.addWidget(self.progress_bar, 1)
        self.cancel_button = QPushButton(self._t("common.cancel"))
        self.cancel_button.setEnabled(False)
        self.cancel_button.clicked.connect(self._cancel_task)
        task_layout.addWidget(self.cancel_button)
        root_layout.addWidget(task_bar)

        self.navigation.currentRowChanged.connect(self._switch_page)
        self.rom_edit.textChanged.connect(self._graphics_inputs_changed)
        self.graphics_manifest_edit.textChanged.connect(self._graphics_inputs_changed)
        self.navigation.setCurrentRow(0)
        self.setCentralWidget(root)
        self.setStyleSheet(
            """
            QMainWindow, QWidget { font-size: 10pt; }
            #appHeader { background: palette(base); border-bottom: 1px solid palette(mid); }
            #appTitle { font-size: 15pt; font-weight: 600; }
            #muted { color: palette(mid); }
            #navigation { border: 0; border-right: 1px solid palette(mid); padding: 8px; }
            #navigation::item { border-radius: 6px; padding-left: 12px; }
            #navigation::item:selected { background: palette(highlight); color: palette(highlighted-text); }
            #taskBar { border-top: 1px solid palette(mid); }
            QPushButton, QToolButton, QComboBox, QLineEdit, QSpinBox { min-height: 30px; }
            QGroupBox { font-weight: 600; margin-top: 10px; }
            QGroupBox::title { subcontrol-origin: margin; left: 10px; padding: 0 4px; }
            """
        )

    def _build_settings_menu(self) -> None:
        menu = self.menuBar().addMenu(self._t("menu.settings"))
        language_menu = menu.addMenu(self._t("menu.language"))
        group = QActionGroup(self)
        group.setExclusive(True)
        for language, key in (
            (UiLanguage.ENGLISH, "language.english"),
            (UiLanguage.THAI, "language.thai"),
        ):
            action = QAction(self._t(key), self)
            action.setCheckable(True)
            action.setChecked(language == self.language)
            action.setData(language.value)
            action.triggered.connect(
                lambda checked=False, value=language: self._change_language(value)
            )
            group.addAction(action)
            language_menu.addAction(action)
        self._language_actions = group

    def _change_language(self, language: UiLanguage) -> None:
        if language == self.language:
            return
        self.settings.setValue("ui/language", language.value)
        self.settings.sync()
        box = QMessageBox(self)
        box.setWindowTitle(self._t("language.restart.title"))
        box.setText(self._t("language.restart.message"))
        restart = box.addButton(
            self._t("language.restart.now"),
            QMessageBox.AcceptRole,
        )
        box.addButton(self._t("language.restart.later"), QMessageBox.RejectRole)
        box.exec()
        if box.clickedButton() is restart:
            self._restart_application()

    def _restart_application(self) -> None:
        if getattr(sys, "frozen", False):
            program = sys.executable
            arguments = sys.argv[1:]
        else:
            program = sys.executable
            arguments = [str(Path(sys.argv[0]).resolve()), *sys.argv[1:]]
        if QProcess.startDetached(program, arguments):
            QApplication.quit()
        else:
            QMessageBox.critical(
                self,
                APP_NAME,
                "Could not restart the application. The selected language "
                "will be used the next time it starts.",
            )

    def _page_header(self, layout: QVBoxLayout, title: str, subtitle: str) -> None:
        label = QLabel(title)
        label.setStyleSheet("font-size: 18pt; font-weight: 600;")
        layout.addWidget(label)
        description = QLabel(subtitle)
        description.setObjectName("muted")
        description.setWordWrap(True)
        layout.addWidget(description)

    def _project_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(20, 16, 20, 16)
        self._page_header(
            layout,
            self._t("project.title"),
            self._t("project.subtitle"),
        )
        project_group = QGroupBox(self._t("project.files"))
        grid = QGridLayout(project_group)
        self.project_edit = QLineEdit()
        grid.addWidget(QLabel("Project JSON"), 0, 0)
        grid.addWidget(self.project_edit, 0, 1)
        open_button = QPushButton(self._t("project.open"))
        open_button.clicked.connect(self._choose_project)
        grid.addWidget(open_button, 0, 2)
        save_button = QPushButton(self._t("project.save"))
        save_button.clicked.connect(self._save_project)
        grid.addWidget(save_button, 0, 3)
        self.rom_edit = QLineEdit()
        grid.addWidget(QLabel("ROM BIN"), 1, 0)
        grid.addWidget(self.rom_edit, 1, 1)
        rom_button = QPushButton(self._t("common.browse"))
        rom_button.clicked.connect(
            lambda: self._choose_file(self.rom_edit, "BIN files (*.bin)")
        )
        grid.addWidget(rom_button, 1, 2)
        inspect_button = QPushButton(self._t("project.inspect"))
        inspect_button.clicked.connect(self._inspect_rom)
        grid.addWidget(inspect_button, 1, 3)
        layout.addWidget(project_group)

        status_group = QGroupBox(self._t("project.status"))
        status_grid = QGridLayout(status_group)
        self.status_cards: dict[str, QLabel] = {}
        card_names = (
            ("project", "Project"),
            ("rom", "ROM"),
            ("translation", "Translation"),
            ("font", "Font"),
            ("manifest", "Manifest"),
            ("overrides", "Overrides"),
        )
        for index, (key, title) in enumerate(card_names):
            card = QLabel(f"{title}\n{self._t('common.not_configured')}")
            card.setFrameShape(QFrame.StyledPanel)
            card.setMinimumHeight(64)
            card.setAlignment(Qt.AlignCenter)
            status_grid.addWidget(card, index // 3, index % 3)
            self.status_cards[key] = card
        layout.addWidget(status_group)
        self.inspect_output = QPlainTextEdit()
        self.inspect_output.setReadOnly(True)
        self.inspect_output.setPlaceholderText(self._t("project.inspect_placeholder"))
        layout.addWidget(self.inspect_output, 1)
        return page

    def _translation_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(20, 16, 20, 16)
        self._page_header(
            layout,
            self._t("translation.title"),
            self._t("translation.subtitle"),
        )
        top = QHBoxLayout()
        self.csv_edit = QLineEdit("translation.csv")
        top.addWidget(QLabel("CSV"))
        top.addWidget(self.csv_edit, 1)
        browse = QPushButton(self._t("common.browse"))
        browse.clicked.connect(lambda: self._choose_file(self.csv_edit, "CSV (*.csv)"))
        top.addWidget(browse)
        for label, callback in (
            (self._t("translation.open_csv"), self._open_csv_external),
            (self._t("translation.extract"), lambda: self._extract_text(False)),
            (self._t("translation.refresh"), lambda: self._extract_text(True)),
            (self._b("Save", "บันทึก"), self._save_translation),
            (self._b("Undo", "เลิกทำ"), self._undo_translation),
            (self._b("Redo", "ทำซ้ำ"), self._redo_translation),
            (self._t("translation.validate"), self._validate_translation),
        ):
            button = QPushButton(label)
            button.clicked.connect(callback)
            top.addWidget(button)
        layout.addLayout(top)
        filters = QHBoxLayout()
        self.wrap_spin = self._spin(1, 80, 30)
        self.wrap_spin.valueChanged.connect(self._translation_wrap_changed)
        filters.addWidget(QLabel("Wrap"))
        filters.addWidget(self.wrap_spin)
        self.translation_search = QLineEdit()
        self.translation_search.setPlaceholderText(self._t("translation.search"))
        filters.addWidget(self.translation_search, 1)
        self.translation_status_filter = QComboBox()
        self.translation_status_filter.addItem(
            self._b("All statuses", "ทุกสถานะ"),
            "",
        )
        for status in ("todo", "draft", "final"):
            self.translation_status_filter.addItem(status, status)
        filters.addWidget(self.translation_status_filter)
        self.translation_issues_only = QCheckBox(
            self._b("Issues only", "เฉพาะรายการมีปัญหา")
        )
        filters.addWidget(self.translation_issues_only)
        self.translation_dirty = QLabel("")
        filters.addWidget(self.translation_dirty)
        self.translation_summary = QLabel(self._t("translation.not_loaded"))
        filters.addWidget(self.translation_summary)
        layout.addLayout(filters)
        self.translation_model = TranslationTableModel(self.language)
        self.translation_proxy = TranslationFilterProxy()
        self.translation_proxy.setSourceModel(self.translation_model)
        self.translation_search.textChanged.connect(self.translation_proxy.set_search)
        self.translation_status_filter.currentIndexChanged.connect(
            lambda: self.translation_proxy.set_status(
                str(self.translation_status_filter.currentData() or "")
            )
        )
        self.translation_issues_only.toggled.connect(
            self.translation_proxy.set_issues_only
        )
        self.translation_model.dirtyChanged.connect(self._translation_dirty_changed)
        self.translation_table = QTableView()
        self.translation_table.setModel(self.translation_proxy)
        self.translation_highlight_delegate = SearchHighlightDelegate(
            self.translation_table
        )
        self.translation_table.setItemDelegate(self.translation_highlight_delegate)
        self.translation_search.textChanged.connect(
            self.translation_highlight_delegate.set_search
        )
        self.translation_table.setAlternatingRowColors(True)
        self.translation_table.setEditTriggers(
            QAbstractItemView.DoubleClicked
            | QAbstractItemView.EditKeyPressed
            | QAbstractItemView.SelectedClicked
        )
        self.translation_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.translation_table.horizontalHeader().setStretchLastSection(True)
        self.translation_table.setColumnWidth(0, 100)
        self.translation_table.setColumnWidth(1, 360)
        self.translation_table.setColumnWidth(2, 360)
        self.translation_table.setColumnWidth(5, 72)
        layout.addWidget(self.translation_table, 1)
        self.translation_issues = QPlainTextEdit()
        self.translation_issues.setReadOnly(True)
        self.translation_issues.setMaximumHeight(120)
        self.translation_issues.setPlaceholderText(self._t("translation.issues"))
        layout.addWidget(self.translation_issues)
        return page

    def _font_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(20, 16, 20, 16)
        self._page_header(
            layout,
            self._t("font.title"),
            self._t("font.subtitle"),
        )
        splitter = QSplitter()
        controls = QGroupBox(self._t("font.settings"))
        form = QFormLayout(controls)
        font_row = QHBoxLayout()
        self.font_edit = QLineEdit(
            str(bundled_path("third_party/thaixfonts/manop/thai6x14.bdf"))
        )
        font_row.addWidget(self.font_edit)
        browse = QPushButton(self._t("common.browse"))
        browse.clicked.connect(
            lambda: self._choose_file(
                self.font_edit,
                "Fonts (*.bdf *.ttf *.otf)",
            )
        )
        font_row.addWidget(browse)
        form.addRow(self._t("font.file"), font_row)
        self.font_size_spin = self._spin(4, 48, 12)
        self.baseline_spin = self._spin(-20, 30, 10)
        self.x_offset_spin = self._spin(-16, 16, 0)
        self.y_offset_spin = self._spin(-16, 16, 0)
        self.threshold_spin = self._spin(0, 255, 128)
        self.stroke_spin = self._spin(0, 3, 0)
        self.letter_spacing_spin = self._spin(-4, 4, 0)
        self.palette_spin = self._spin(1, 15, 1)
        for label, widget in (
            (self._t("font.size"), self.font_size_spin),
            ("Baseline", self.baseline_spin),
            ("X offset", self.x_offset_spin),
            ("Y offset", self.y_offset_spin),
            ("Threshold", self.threshold_spin),
            ("Stroke", self.stroke_spin),
            ("Letter spacing", self.letter_spacing_spin),
            ("Palette index", self.palette_spin),
        ):
            form.addRow(label, widget)
        preview_button = QPushButton(self._t("font.preview"))
        preview_button.clicked.connect(self._preview_font)
        form.addRow(preview_button)
        splitter.addWidget(controls)
        preview_box = QWidget()
        preview_layout = QVBoxLayout(preview_box)
        toolbar = QHBoxLayout()
        for label, callback in (
            ("−", lambda: self.font_preview.zoom_out()),
            ("+", lambda: self.font_preview.zoom_in()),
            ("1:1", lambda: self.font_preview.actual_size()),
            (self._t("font.fit"), lambda: self.font_preview.fit_image()),
        ):
            button = QPushButton(label)
            button.clicked.connect(callback)
            toolbar.addWidget(button)
        toolbar.addStretch()
        preview_layout.addLayout(toolbar)
        self.font_preview = ImagePreview()
        self.font_preview.set_placeholder(self._t("font.not_created"))
        preview_layout.addWidget(self.font_preview, 1)
        self.font_warning_label = QLabel(self._t("font.not_created"))
        self.font_warning_label.setWordWrap(True)
        preview_layout.addWidget(self.font_warning_label)
        splitter.addWidget(preview_box)
        splitter.setStretchFactor(1, 1)
        layout.addWidget(splitter, 1)
        return page

    def _graphics_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(20, 16, 20, 16)
        self._page_header(
            layout,
            self._t("graphics.title"),
            self._t("graphics.subtitle"),
        )
        paths = QGridLayout()
        self.graphics_manifest_edit = QLineEdit("graphics/manifest.json")
        self.graphics_overrides_edit = QLineEdit("graphics/overrides.json")
        paths.addWidget(QLabel("Manifest"), 0, 0)
        paths.addWidget(self.graphics_manifest_edit, 0, 1)
        scan_button = QPushButton(self._t("graphics.scan"))
        scan_button.clicked.connect(self._scan_graphics)
        paths.addWidget(scan_button, 0, 2)
        paths.addWidget(QLabel("Overrides"), 1, 0)
        paths.addWidget(self.graphics_overrides_edit, 1, 1)
        validate_button = QPushButton(self._t("graphics.validate_overrides"))
        validate_button.clicked.connect(self._validate_graphics)
        paths.addWidget(validate_button, 1, 2)
        manifest_help = QLabel(self._t("graphics.manifest_help"))
        manifest_help.setObjectName("muted")
        paths.addWidget(manifest_help, 0, 3)
        overrides_help = QLabel(self._t("graphics.overrides_help"))
        overrides_help.setObjectName("muted")
        paths.addWidget(overrides_help, 1, 3)
        layout.addLayout(paths)

        filters = QHBoxLayout()
        self.graphics_search = QLineEdit()
        self.graphics_search.setPlaceholderText(self._t("graphics.search"))
        filters.addWidget(self.graphics_search, 1)
        self.graphics_member_filter = QComboBox()
        self.graphics_codec_filter = QComboBox()
        self.graphics_status_filter = QComboBox()
        for combo in (
            self.graphics_member_filter,
            self.graphics_codec_filter,
            self.graphics_status_filter,
        ):
            filters.addWidget(combo)
        self.graphics_width_filter = self._spin(0, 1024, 0)
        self.graphics_height_filter = self._spin(0, 512, 0)
        self.graphics_width_filter.setSpecialValueText(self._t("graphics.all_width"))
        self.graphics_height_filter.setSpecialValueText(self._t("graphics.all_height"))
        filters.addWidget(self.graphics_width_filter)
        filters.addWidget(self.graphics_height_filter)
        self.title_assets_button = QToolButton()
        self.title_assets_button.setText("Title Assets")
        self.title_assets_button.setCheckable(True)
        filters.addWidget(self.title_assets_button)
        layout.addLayout(filters)

        actions = QHBoxLayout()
        self.table_view_button = QPushButton("Table")
        self.grid_view_button = QPushButton("Grid")
        self.table_view_button.setCheckable(True)
        self.grid_view_button.setCheckable(True)
        self.table_view_button.setChecked(True)
        self.table_view_button.clicked.connect(lambda: self._set_graphics_view("table"))
        self.grid_view_button.clicked.connect(lambda: self._set_graphics_view("grid"))
        actions.addWidget(self.table_view_button)
        actions.addWidget(self.grid_view_button)
        self.graphics_result_count = QLabel(
            "0 / 0 รายการ" if self.language == UiLanguage.THAI else "0 / 0 assets"
        )
        actions.addWidget(self.graphics_result_count)
        actions.addStretch()
        export_button = QPushButton(self._t("graphics.export"))
        export_button.clicked.connect(self._export_graphics_dialog)
        actions.addWidget(export_button)
        composite_button = QPushButton(self._t("graphics.composite"))
        composite_button.clicked.connect(self._composite_dialog)
        actions.addWidget(composite_button)
        self.import_identical_check = QCheckBox(self._t("graphics.import_identical"))
        actions.addWidget(self.import_identical_check)
        self.graphics_import_button = QPushButton(self._t("graphics.import"))
        self.graphics_import_button.clicked.connect(self._import_graphic)
        actions.addWidget(self.graphics_import_button)
        self.graphics_remove_button = QPushButton(self._t("graphics.remove"))
        self.graphics_remove_button.clicked.connect(self._remove_graphic)
        actions.addWidget(self.graphics_remove_button)
        open_output = QPushButton(self._t("graphics.open_output"))
        open_output.clicked.connect(self._open_last_output)
        actions.addWidget(open_output)
        layout.addLayout(actions)

        splitter = QSplitter()
        self.graphics_model = GraphicsAssetModel(self.language)
        self.graphics_proxy = GraphicsFilterProxy()
        self.graphics_proxy.setSourceModel(self.graphics_model)
        self.graphics_views = QStackedWidget()
        self.graphics_table = QTableView()
        self.graphics_table.setModel(self.graphics_proxy)
        self.graphics_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.graphics_table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.graphics_table.setAlternatingRowColors(True)
        self.graphics_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.graphics_table.setSortingEnabled(True)
        self.graphics_table.setColumnWidth(0, 150)
        self.graphics_table.setColumnWidth(1, 220)
        self.graphics_table.setColumnWidth(2, 90)
        self.graphics_table.viewport().installEventFilter(self)
        self.graphics_views.addWidget(self.graphics_table)
        self.graphics_grid = QListView()
        self.graphics_grid.setModel(self.graphics_proxy)
        self.graphics_grid.setViewMode(QListView.IconMode)
        self.graphics_grid.setResizeMode(QListView.Adjust)
        self.graphics_grid.setIconSize(QSize(120, 96))
        self.graphics_grid.setGridSize(QSize(170, 142))
        self.graphics_grid.setMovement(QListView.Static)
        self.graphics_grid.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.graphics_grid.viewport().installEventFilter(self)
        self.graphics_views.addWidget(self.graphics_grid)
        splitter.addWidget(self.graphics_views)

        details = QWidget()
        detail_layout = QVBoxLayout(details)
        preview_tools = QHBoxLayout()
        for label, callback in (
            ("−", lambda: self.graphics_preview.zoom_out()),
            ("+", lambda: self.graphics_preview.zoom_in()),
            ("1:1", lambda: self.graphics_preview.actual_size()),
            (self._t("common.fit"), lambda: self.graphics_preview.fit_image()),
        ):
            button = QPushButton(label)
            button.clicked.connect(callback)
            preview_tools.addWidget(button)
        preview_tools.addStretch()
        detail_layout.addLayout(preview_tools)
        self.graphics_preview = ImagePreview()
        self.graphics_preview.set_placeholder(self._t("graphics.select_asset"))
        self.graphics_preview.setMinimumWidth(360)
        detail_layout.addWidget(self.graphics_preview, 1)
        self.graphics_detail = QPlainTextEdit()
        self.graphics_detail.setReadOnly(True)
        self.graphics_detail.setMaximumHeight(190)
        detail_layout.addWidget(self.graphics_detail)
        warning = QLabel(self._t("graphics.composite_warning"))
        warning.setStyleSheet("font-weight: 600; color: #b25b00;")
        warning.setWordWrap(True)
        detail_layout.addWidget(warning)
        splitter.addWidget(details)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)
        layout.addWidget(splitter, 1)
        self.graphics_status = QLabel(self._t("graphics.no_manifest"))
        layout.addWidget(self.graphics_status)

        for widget in (
            self.graphics_search,
            self.graphics_member_filter,
            self.graphics_codec_filter,
            self.graphics_status_filter,
            self.graphics_width_filter,
            self.graphics_height_filter,
            self.title_assets_button,
        ):
            signal = (
                widget.textChanged
                if isinstance(widget, QLineEdit)
                else widget.valueChanged
                if isinstance(widget, QSpinBox)
                else widget.toggled
                if isinstance(widget, QToolButton)
                else widget.currentTextChanged
            )
            signal.connect(self._apply_graphics_filters)
        self.graphics_table.selectionModel().selectionChanged.connect(
            self._graphics_selection_changed
        )
        self.graphics_grid.selectionModel().selectionChanged.connect(
            self._graphics_selection_changed
        )
        self.graphics_grid.verticalScrollBar().valueChanged.connect(
            lambda _value: self._queue_visible_thumbnails()
        )
        self.graphics_table.verticalScrollBar().valueChanged.connect(
            lambda _value: self._queue_visible_thumbnails()
        )
        self.graphics_import_button.setEnabled(False)
        self.graphics_remove_button.setEnabled(False)
        return page

    def _build_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(20, 16, 20, 16)
        self._page_header(
            layout,
            self._t("build.title"),
            self._t("build.subtitle"),
        )
        output_group = QGroupBox("Output")
        output_layout = QGridLayout(output_group)
        self.output_edit = QLineEdit("build/Harvest Moon BTN USA [Thai].bin")
        output_layout.addWidget(QLabel("Output BIN"), 0, 0)
        output_layout.addWidget(self.output_edit, 0, 1)
        browse = QPushButton(self._t("common.browse"))
        browse.clicked.connect(self._choose_output_bin)
        output_layout.addWidget(browse, 0, 2)
        layout.addWidget(output_group)
        flags = QHBoxLayout()
        self.patch_check = QCheckBox(self._t("build.patch"))
        self.patch_check.setChecked(True)
        self.accept_warning_check = QCheckBox(self._t("build.accept_font"))
        self.overwrite_check = QCheckBox(self._t("build.overwrite"))
        flags.addWidget(self.patch_check)
        flags.addWidget(self.accept_warning_check)
        flags.addWidget(self.overwrite_check)
        flags.addStretch()
        layout.addLayout(flags)
        buttons = QHBoxLayout()
        validate = QPushButton(self._t("build.validate"))
        validate.clicked.connect(self._validate_build)
        buttons.addWidget(validate)
        build = QPushButton(self._t("build.run"))
        build.clicked.connect(self._build_project)
        buttons.addWidget(build)
        buttons.addStretch()
        layout.addLayout(buttons)
        self.build_preflight = QPlainTextEdit()
        self.build_preflight.setReadOnly(True)
        self.build_preflight.setPlaceholderText(self._t("build.placeholder"))
        layout.addWidget(self.build_preflight, 1)
        return page

    def _logs_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(20, 16, 20, 16)
        self._page_header(layout, self._t("logs.title"), self._t("logs.subtitle"))
        self.log_output = QPlainTextEdit()
        self.log_output.setReadOnly(True)
        controls = QHBoxLayout()
        controls.addStretch()
        copy_button = QPushButton(self._t("logs.copy"))
        copy_button.clicked.connect(
            lambda: QApplication.clipboard().setText(self.log_output.toPlainText())
        )
        controls.addWidget(copy_button)
        save_button = QPushButton(self._t("logs.save"))
        save_button.clicked.connect(self._save_log)
        controls.addWidget(save_button)
        clear_button = QPushButton(self._t("logs.clear"))
        clear_button.clicked.connect(self.log_output.clear)
        controls.addWidget(clear_button)
        layout.addLayout(controls)
        layout.addWidget(self.log_output, 1)
        return page

    def _switch_page(self, index: int) -> None:
        if 0 <= index < self.pages.count():
            self.pages.setCurrentIndex(index)
            if index == 3:
                self._ensure_graphics_session(
                    self._queue_visible_thumbnails, quiet=True
                )

    def eventFilter(self, watched, event) -> bool:
        if (
            hasattr(self, "graphics_grid")
            and watched
            in (
                self.graphics_table.viewport(),
                self.graphics_grid.viewport(),
            )
            and event.type() in (QEvent.Resize, QEvent.Show)
        ):
            QTimer.singleShot(0, self._queue_visible_thumbnails)
        return super().eventFilter(watched, event)

    def _choose_file(self, target: QLineEdit, file_filter: str) -> None:
        value, _ = QFileDialog.getOpenFileName(
            self,
            self._t("common.select_file"),
            target.text() or str(Path.cwd()),
            file_filter + ";;All files (*)",
        )
        if value:
            target.setText(value)
            self._refresh_status_cards()

    def _choose_output_bin(self) -> None:
        value, _ = QFileDialog.getSaveFileName(
            self,
            self._b("Select Output BIN", "เลือก Output BIN"),
            self.output_edit.text() or str(Path.cwd() / "build.bin"),
            "BIN files (*.bin)",
        )
        if value:
            self.output_edit.setText(value)

    def _choose_project(self) -> None:
        value, _ = QFileDialog.getOpenFileName(
            self,
            self._b("Open project", "เปิดโปรเจกต์"),
            self.project_edit.text() or str(Path.cwd()),
            "HM BTN projects (*.json);;All files (*)",
        )
        if value:
            self._load_project(Path(value))

    def _open_last_project(self) -> None:
        value = self.settings.value("lastProject", "")
        if value and Path(str(value)).is_file():
            self._load_project(Path(str(value)))
            return
        self._show_first_run_setup()

    def _show_first_run_setup(self) -> None:
        dialog = QDialog(self)
        dialog.setWindowTitle(self._t("setup.title"))
        layout = QVBoxLayout(dialog)
        message = QLabel(self._t("setup.message"))
        message.setWordWrap(True)
        layout.addWidget(message)
        buttons = QDialogButtonBox()
        create = buttons.addButton(
            self._t("setup.create"),
            QDialogButtonBox.AcceptRole,
        )
        open_existing = buttons.addButton(
            self._t("setup.open"),
            QDialogButtonBox.ActionRole,
        )
        later = buttons.addButton(
            self._t("setup.later"),
            QDialogButtonBox.RejectRole,
        )
        create.clicked.connect(dialog.accept)
        later.clicked.connect(dialog.reject)
        open_existing.clicked.connect(lambda: dialog.done(2))
        layout.addWidget(buttons)
        result = dialog.exec()
        if result == 2:
            self._choose_project()
        elif result == QDialog.Accepted:
            self._create_project_dialog()

    def _create_project_dialog(self) -> None:
        dialog = QDialog(self)
        dialog.setWindowTitle(self._t("setup.create"))
        form = QFormLayout(dialog)
        rom = QLineEdit()
        rom_row = QHBoxLayout()
        rom_row.addWidget(rom)
        rom_browse = QPushButton(self._t("common.browse"))
        rom_browse.clicked.connect(lambda: self._choose_file(rom, "BIN files (*.bin)"))
        rom_row.addWidget(rom_browse)
        form.addRow(self._t("setup.rom"), rom_row)
        workspace = QLineEdit()
        workspace_row = QHBoxLayout()
        workspace_row.addWidget(workspace)
        workspace_browse = QPushButton(self._t("common.browse"))
        workspace_browse.clicked.connect(
            lambda: self._choose_directory_into(
                workspace,
                self._t("setup.workspace"),
            )
        )
        workspace_row.addWidget(workspace_browse)
        form.addRow(self._t("setup.workspace"), workspace_row)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        if dialog.exec() != QDialog.Accepted:
            return
        rom_path = Path(rom.text())
        workspace_path = Path(workspace.text())
        if not rom_path.is_file() or not workspace.text().strip():
            QMessageBox.warning(self, APP_NAME, self._t("setup.invalid_rom"))
            return
        project_path = workspace_path.resolve() / "hm-btn-project.json"
        if project_path.exists():
            QMessageBox.information(self, APP_NAME, self._t("setup.exists"))
            self._load_project(project_path)
            return

        def done(value) -> None:
            self._load_project(value.project_path)

        self._run_task(
            self._t("project.inspect"),
            lambda _cancel, _progress: self.application.initialize_project(
                rom_path,
                workspace_path,
            ),
            done,
        )

    def _load_project(self, path: Path) -> None:
        try:
            session = self.application.open_project(path)
            config = session.config
        except Exception as exc:
            QMessageBox.critical(self, APP_NAME, str(exc))
            return
        self.project_path = path.resolve()
        self.project_config = config
        self._invalidate_graphics_session()
        self.project_edit.setText(str(self.project_path))
        self.rom_edit.setText(str(config.resolve(config.rom_path, path)))
        self.csv_edit.setText(str(config.resolve(config.csv_path, path)))
        self.graphics_manifest_edit.setText(
            str(config.resolve(config.graphics_manifest_path, path))
        )
        self.graphics_overrides_edit.setText(
            str(config.resolve(config.graphics_overrides_path, path))
        )
        output_directory = config.resolve(config.output_directory, path)
        self.output_edit.setText(
            str(output_directory / "Harvest Moon BTN USA [Mod].bin")
        )
        self.wrap_spin.setValue(config.wrap_columns)
        profile_path = config.resolve(config.font_profile_path, path)
        if profile_path.is_file():
            try:
                profile = FontProfile.load(profile_path)
                source = Path(profile.source_path)
                if not source.is_absolute():
                    profile.source_path = str((profile_path.parent / source).resolve())
                self._set_font_profile(profile)
            except Exception as exc:
                self._log("WARNING", f"Cannot load font profile: {exc}")
        self._load_existing_font_preview(profile_path)
        state = self._load_gui_state_setting(path, config.gui_state)
        self.last_export_directory = str(config.resolve(state.export_directory, path))
        self.last_composite_directory = str(
            config.resolve(state.composite_directory, path)
        )
        self.graphics_search.setText(state.graphics_search)
        self.graphics_width_filter.setValue(state.graphics_width)
        self.graphics_height_filter.setValue(state.graphics_height)
        self._set_graphics_view(state.graphics_view)
        self.navigation.setCurrentRow(PAGE_KEYS.index(state.last_page))
        self.settings.setValue("lastProject", str(self.project_path))
        self.header_project.setText(self.project_path.stem)
        self._load_translation_table()
        manifest_path = Path(self.graphics_manifest_edit.text())
        if manifest_path.is_file():
            self._load_manifest_async(manifest_path, state)
        self._refresh_status_cards()
        self._log("INFO", f"Opened project: {self.project_path}")

    def _load_manifest_async(
        self,
        manifest_path: Path,
        state: ProjectGuiState | None = None,
    ) -> None:
        def done(manifest) -> None:
            self.graphics_manifest = manifest
            self.graphics_model.set_assets(manifest.assets)
            self._populate_graphics_filters(state)
            self._apply_graphics_filters()
            self._show_graphics_manifest_summary()
            self._refresh_status_cards()
            if (
                self.graphics_views.currentIndex() == 1
                or self.pages.currentIndex() == 3
            ):
                self._ensure_graphics_session(
                    self._queue_visible_thumbnails,
                    quiet=True,
                )

        self._run_task(
            self._b("Loading Graphics manifest", "กำลังโหลด Graphics manifest"),
            lambda _cancel, _progress: load_graphics_manifest(manifest_path),
            done,
        )

    def _populate_graphics_filters(self, state: ProjectGuiState | None) -> None:
        assets = self.graphics_model.assets
        items = (
            (
                self.graphics_member_filter,
                self._t("graphics.all_member"),
                sorted({asset.archive_member for asset in assets}),
                state.graphics_member if state else "",
            ),
            (
                self.graphics_codec_filter,
                self._t("graphics.all_codec"),
                sorted({asset.codec for asset in assets}),
                state.graphics_codec if state else "",
            ),
            (
                self.graphics_status_filter,
                self._t("graphics.all_status"),
                sorted({asset.status for asset in assets}),
                state.graphics_status if state else "",
            ),
        )
        for combo, first, values, selected in items:
            combo.blockSignals(True)
            combo.clear()
            combo.addItem(first, "")
            for value in values:
                combo.addItem(value, value)
            index = combo.findData(selected)
            combo.setCurrentIndex(max(0, index))
            combo.blockSignals(False)

    def _save_project(self) -> None:
        value = self.project_edit.text().strip()
        if not value:
            value, _ = QFileDialog.getSaveFileName(
                self,
                self._b("Save project", "บันทึกโปรเจกต์"),
                str(Path.cwd() / "hm-btn-project.json"),
                "JSON (*.json)",
            )
            if not value:
                return
        path = Path(value)
        profile_path = path.with_name("font-profile.json")
        if (
            self.project_config is not None
            and self.project_path is not None
            and path.resolve() == self.project_path
        ):
            config = self.project_config
        else:
            config = ProjectConfig()
        config.rom_path = self._portable_project_path(self.rom_edit.text(), path)
        config.csv_path = self._portable_project_path(self.csv_edit.text(), path)
        config.font_profile_path = self._portable_project_path(profile_path, path)
        config.graphics_manifest_path = self._portable_project_path(
            self.graphics_manifest_edit.text(), path
        )
        config.graphics_overrides_path = self._portable_project_path(
            self.graphics_overrides_edit.text(), path
        )
        config.output_directory = self._portable_project_path(
            Path(self.output_edit.text()).parent, path
        )
        config.wrap_columns = self.wrap_spin.value()
        try:
            config.save(path)
            self._font_profile().save(profile_path)
        except Exception as exc:
            QMessageBox.critical(self, APP_NAME, str(exc))
            return
        self.project_path = path.resolve()
        self.project_config = config
        self.project_edit.setText(str(self.project_path))
        self.settings.setValue("lastProject", str(self.project_path))
        self._save_gui_state_setting(self.project_path)
        self.header_project.setText(self.project_path.stem)
        self._refresh_status_cards()
        self._log("INFO", f"Saved project: {self.project_path}")

    def _current_gui_state(self) -> ProjectGuiState:
        return ProjectGuiState(
            last_page=PAGE_KEYS[max(0, self.navigation.currentRow())],
            graphics_view="grid" if self.graphics_views.currentIndex() else "table",
            graphics_search=self.graphics_search.text(),
            graphics_member=str(self.graphics_member_filter.currentData() or ""),
            graphics_codec=str(self.graphics_codec_filter.currentData() or ""),
            graphics_status=str(self.graphics_status_filter.currentData() or ""),
            graphics_width=self.graphics_width_filter.value(),
            graphics_height=self.graphics_height_filter.value(),
            include_candidates=False,
            export_directory=self.last_export_directory or "graphics/exports",
            composite_directory=(
                self.last_composite_directory or "graphics/composites"
            ),
        )

    @staticmethod
    def _portable_project_path(value: Path | str, project_path: Path) -> str:
        path = Path(value)
        if not path.is_absolute():
            return path.as_posix()
        try:
            return Path(
                os.path.relpath(path.resolve(), project_path.resolve().parent)
            ).as_posix()
        except ValueError:
            return str(path.resolve())

    def _gui_state_key(self, project_path: Path) -> str:
        digest = hashlib.sha256(
            str(project_path.resolve()).casefold().encode("utf-8")
        ).hexdigest()
        return f"projects/{digest}/guiState"

    def _save_gui_state_setting(self, project_path: Path) -> None:
        self.settings.setValue(
            self._gui_state_key(project_path),
            json.dumps(asdict(self._current_gui_state()), ensure_ascii=False),
        )

    def _load_gui_state_setting(
        self,
        project_path: Path,
        fallback: ProjectGuiState,
    ) -> ProjectGuiState:
        raw = self.settings.value(self._gui_state_key(project_path), "")
        if not raw:
            return fallback
        try:
            return ProjectGuiState(**json.loads(str(raw)))
        except (TypeError, ValueError, json.JSONDecodeError):
            return fallback

    def _inspect_rom(self) -> None:
        rom = self._required_file(
            self.rom_edit,
            self._b("Please select a ROM BIN.", "กรุณาเลือก ROM BIN"),
        )
        if rom is None:
            return

        def done(value) -> None:
            lines = [
                self._b("ROM verified", "ROM ถูกต้อง"),
                f"SHA-256: {value['sha256']}",
                f"Volume: {value['volume_id']}",
                f"Sectors: {value['sector_count']:,}",
                f"Messages: {value['message_total']:,}",
            ]
            self.inspect_output.setPlainText("\n".join(lines))
            self._set_card("rom", "ROM", self._t("common.ready"), True)

        self._run_task(
            self._b("Verifying ROM", "กำลังตรวจ ROM"),
            lambda _cancel, _progress: self.application.inspect_rom(rom),
            done,
        )

    def _extract_text(self, refresh: bool) -> None:
        rom = self._required_file(
            self.rom_edit,
            self._b("Please select a ROM BIN.", "กรุณาเลือก ROM BIN"),
        )
        csv_path = self._output_path(
            self.csv_edit,
            self._b("Please specify a CSV path.", "กรุณาระบุ CSV"),
        )
        if rom is None or csv_path is None:
            return
        if (
            refresh
            and QMessageBox.question(
                self,
                APP_NAME,
                self._b(
                    "Refresh the CSV, create a backup and preserve existing translations?",
                    "รีเฟรช CSV และสร้างไฟล์สำรองก่อนรักษาคำแปลเดิมหรือไม่?",
                ),
            )
            != QMessageBox.Yes
        ):
            return

        def done(result) -> None:
            self._load_translation_table()
            text = self._b(
                f"Extracted {ascii_number(result.row_count)} rows",
                f"ดึงข้อความ {ascii_number(result.row_count)} แถว",
            )
            if result.backup_path:
                text += (
                    self._b(" • backup ", " • สำรอง ")
                    + result.backup_path.name
                    + self._b(
                        f" • preserved {ascii_number(result.preserved_count)} rows",
                        f" • รักษาข้อมูล {ascii_number(result.preserved_count)} แถว",
                    )
                )
            self.translation_summary.setText(text)

        self._run_task(
            self._b("Extracting text", "กำลังดึงข้อความ"),
            lambda _cancel, _progress: extract_text_csv(
                rom,
                csv_path,
                refresh=refresh,
            ),
            done,
        )

    def _load_translation_table(self, *, allow_recovery: bool = True) -> None:
        path = Path(self.csv_edit.text())
        if not path.is_file():
            return
        state_root = (
            self.project_path.parent / ".hm-btn"
            if self.project_path is not None
            else path.parent / ".hm-btn"
        )
        workspace = TranslationWorkspace(path, state_root)
        try:
            rows = workspace.load_source()
        except Exception as exc:
            self._log("ERROR", str(exc))
            return
        self.translation_workspace = workspace
        restored = False
        if (
            allow_recovery
            and workspace.has_newer_recovery()
            and QMessageBox.question(
                self,
                APP_NAME,
                self._b(
                    "A newer unsaved translation recovery was found. Restore it?",
                    "พบคำแปลที่กู้คืนได้และใหม่กว่าไฟล์จริง ต้องการกู้คืนหรือไม่?",
                ),
            )
            == QMessageBox.Yes
        ):
            try:
                rows = workspace.load_recovery()
                restored = True
            except Exception as exc:
                self._log("WARNING", f"Cannot restore translation recovery: {exc}")
        self.translation_model.set_rows(rows)
        if restored:
            self.translation_model.mark_dirty()
        translated = sum(bool(row.translation_th.strip()) for row in rows)
        self.translation_summary.setText(
            self._b(
                f"{ascii_number(translated)} translated / "
                f"{ascii_number(len(rows))} total",
                f"{ascii_number(translated)} แปลแล้ว / {ascii_number(len(rows))} ทั้งหมด",
            )
        )
        self._refresh_status_cards()

    def _save_current(self) -> None:
        if self.translation_model.is_dirty:
            self._save_translation()
        else:
            self._save_project()

    def _save_translation(self) -> bool:
        path = Path(self.csv_edit.text())
        workspace = self.translation_workspace
        if (
            workspace is None
            or workspace.source != path
            or not path.is_file()
            or not self.translation_model.rows
        ):
            QMessageBox.warning(
                self,
                APP_NAME,
                self._b(
                    "Load a translation CSV before saving.",
                    "กรุณาโหลด CSV คำแปลก่อนบันทึก",
                ),
            )
            return False
        if workspace.source_changed_externally():
            choice = QMessageBox.warning(
                self,
                APP_NAME,
                self._b(
                    "The CSV changed outside the application. "
                    "Choose Yes to overwrite, No to reload, or Cancel.",
                    "CSV ถูกแก้จากโปรแกรมอื่น เลือก Yes เพื่อเขียนทับ No เพื่อโหลดใหม่ หรือ Cancel",
                ),
                QMessageBox.Yes | QMessageBox.No | QMessageBox.Cancel,
                QMessageBox.Cancel,
            )
            if choice == QMessageBox.No:
                self._load_translation_table(allow_recovery=False)
                return False
            if choice != QMessageBox.Yes:
                return False
        try:
            backup = workspace.save(self.translation_model.rows)
        except Exception as exc:
            QMessageBox.critical(self, APP_NAME, str(exc))
            return False
        self.translation_model.mark_saved()
        self._log("INFO", f"Saved translation: {path}")
        if backup is not None:
            self._log("INFO", f"Translation backup: {backup}")
        return True

    def _undo_translation(self) -> None:
        self.translation_model.undo()

    def _redo_translation(self) -> None:
        self.translation_model.redo()

    def _translation_dirty_changed(self, dirty: bool) -> None:
        self.translation_dirty.setText(self._b("Unsaved", "ยังไม่บันทึก") if dirty else "")
        if dirty:
            self.translation_recovery_timer.start()
        else:
            self.translation_recovery_timer.stop()

    def _translation_wrap_changed(self, columns: int) -> None:
        if hasattr(self, "translation_model"):
            self.translation_model.set_wrap_columns(columns)
            self.translation_proxy.invalidate()

    def _write_translation_recovery(self) -> None:
        if not self.translation_model.is_dirty or not self.translation_model.rows:
            return
        if self.translation_workspace is None:
            return
        try:
            self.translation_workspace.write_recovery(self.translation_model.rows)
        except Exception as exc:
            self._log("WARNING", f"Cannot save translation recovery: {exc}")

    def _open_csv_external(self) -> None:
        path = self._required_file(
            self.csv_edit,
            self._b("Please select a CSV file.", "กรุณาเลือก CSV"),
        )
        if path is not None:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.resolve())))

    def _validate_translation(self) -> None:
        if self.translation_model.is_dirty and not self._save_translation():
            return
        rom = self._required_file(
            self.rom_edit,
            self._b("Please select a ROM BIN.", "กรุณาเลือก ROM BIN"),
        )
        csv_path = self._required_file(
            self.csv_edit,
            self._b("Please select a CSV file.", "กรุณาเลือก CSV"),
        )
        if rom is None or csv_path is None:
            return

        def done(plan) -> None:
            self._load_translation_table()
            self.translation_model.set_validation_plan(
                plan,
                self.wrap_spin.value(),
            )
            self.translation_proxy.invalidate()
            lines = [
                f"{issue.severity.upper()} • "
                f"{issue.message_id + ' • ' if issue.message_id else ''}{issue.message}"
                for issue in plan.issues
            ]
            self.translation_issues.setPlainText(
                "\n".join(lines)
                if lines
                else self._b("All rows passed validation.", "ผ่านการตรวจทุกแถว")
            )
            self.translation_summary.setText(
                self._b(
                    f"{ascii_number(plan.translated_count)} translated • ",
                    f"{ascii_number(plan.translated_count)} แปลแล้ว • ",
                )
                + f"{ascii_number(len(plan.errors))} errors • "
                + f"{ascii_number(len(plan.warnings))} warnings"
            )
            self._set_card(
                "translation",
                "Translation",
                self._t("common.ready")
                if not plan.errors
                else f"{ascii_number(len(plan.errors))} errors",
                not plan.errors,
            )

        self._run_task(
            self._b("Validating translation", "กำลังตรวจคำแปล"),
            lambda _cancel, _progress: validate_translation(
                rom,
                csv_path,
                self.wrap_spin.value(),
            ),
            done,
        )

    def _preview_font(self) -> None:
        rom = self._required_file(
            self.rom_edit,
            self._b("Please select a ROM BIN.", "กรุณาเลือก ROM BIN"),
        )
        csv_path = self._required_file(
            self.csv_edit,
            self._b("Please select a CSV file.", "กรุณาเลือก CSV"),
        )
        font_path = self._required_file(
            self.font_edit,
            self._b("Please select a font.", "กรุณาเลือกฟอนต์"),
        )
        if rom is None or csv_path is None or font_path is None:
            return
        preview_path = self._preview_path()
        profile = self._font_profile()

        def done(result) -> None:
            self.font_preview.set_png(preview_path.read_bytes())
            warnings = "\n".join(warning.message for warning in result.warnings)
            if result.glyph_count == 0:
                status_text = self._t("font.no_glyphs")
            elif warnings:
                status_text = warnings
            else:
                status_text = (
                    self._t("font.custom_count", count=result.glyph_count)
                    + " • compressed atlas "
                    + f"{ascii_number(result.packed_size)} bytes"
                )
            self.font_warning_label.setText(status_text)
            self._set_card(
                "font",
                "Font",
                (
                    self._t("common.ready")
                    if result.glyph_count and not result.warnings
                    else "Warning"
                ),
                bool(result.glyph_count)
                and not any(warning.fatal for warning in result.warnings),
            )

        self._run_task(
            self._b("Creating Font Preview", "กำลังสร้าง Font Preview"),
            lambda _cancel, _progress: preview_font(
                rom,
                csv_path,
                profile,
                preview_path,
                self.wrap_spin.value(),
            ),
            done,
        )

    def _scan_graphics(self) -> None:
        rom = self._required_file(
            self.rom_edit,
            self._b("Please select a ROM BIN.", "กรุณาเลือก ROM BIN"),
        )
        manifest_path = self._output_path(
            self.graphics_manifest_edit,
            self._b(
                "Please specify a Graphics manifest path.",
                "กรุณาระบุ Graphics manifest",
            ),
        )
        if rom is None or manifest_path is None:
            return

        def done(manifest) -> None:
            self._invalidate_graphics_session()
            self.graphics_manifest = manifest
            self.graphics_model.set_assets(manifest.assets)
            self._populate_graphics_filters(None)
            self._apply_graphics_filters()
            self._show_graphics_manifest_summary()
            self._refresh_status_cards()
            if self.graphics_views.currentIndex() == 1:
                self._ensure_graphics_session(
                    self._queue_visible_thumbnails,
                    quiet=True,
                )

        self._run_task(
            self._b("Scanning Graphics", "กำลัง Scan Graphics"),
            lambda cancel, progress: inspect_images(
                rom,
                manifest_path,
                progress=progress,
                is_cancelled=cancel.is_set,
            ),
            done,
        )

    def _apply_graphics_filters(self, *_args) -> None:
        self.graphics_proxy.set_filters(
            search=self.graphics_search.text(),
            member=str(self.graphics_member_filter.currentData() or ""),
            codec=str(self.graphics_codec_filter.currentData() or ""),
            status=str(self.graphics_status_filter.currentData() or ""),
            width=self.graphics_width_filter.value(),
            height=self.graphics_height_filter.value(),
            title_only=self.title_assets_button.isChecked(),
        )
        self.graphics_result_count.setText(
            f"{ascii_number(self.graphics_proxy.rowCount())} / "
            f"{ascii_number(self.graphics_model.rowCount())}"
            + (" รายการ" if self.language == UiLanguage.THAI else " assets")
        )
        QTimer.singleShot(0, self._queue_visible_thumbnails)

    def _show_graphics_manifest_summary(self) -> None:
        manifest = self.graphics_manifest
        if manifest is None:
            self.graphics_status.setText(self._t("graphics.no_manifest"))
            return
        self.graphics_status.setText(
            f"{ascii_number(len(manifest.assets))} assets • "
            f"{ascii_number(manifest.supported_count)} editable • "
            f"{ascii_number(manifest.candidate_count)} read-only candidates • "
            f"{ascii_number(len(manifest.groups))} groups"
        )

    def _set_graphics_view(self, view: str) -> None:
        grid = view == "grid"
        self.graphics_views.setCurrentIndex(1 if grid else 0)
        self.table_view_button.setChecked(not grid)
        self.grid_view_button.setChecked(grid)
        if grid:
            QTimer.singleShot(
                0,
                lambda: self._ensure_graphics_session(
                    self._queue_visible_thumbnails,
                    quiet=True,
                ),
            )

    def _active_graphics_view(self):
        return (
            self.graphics_grid
            if self.graphics_views.currentIndex()
            else self.graphics_table
        )

    def _selected_asset(self, quiet: bool = False) -> GraphicAsset | None:
        selection = self._active_graphics_view().selectionModel().selectedIndexes()
        if not selection:
            if not quiet:
                QMessageBox.information(
                    self,
                    APP_NAME,
                    self._t("graphics.select_asset"),
                )
            return None
        row = selection[0].row()
        return self.graphics_proxy.asset_at(row)

    def _graphics_selection_changed(self, *_args) -> None:
        asset = self._selected_asset(quiet=True)
        if asset is None:
            self.graphics_import_button.setEnabled(False)
            return
        capabilities = asset_capabilities(asset)
        reason = (
            self._t("graphics.reason." + capabilities.import_block_reason_code)
            if capabilities.import_block_reason_code
            else ""
        )
        self.graphics_import_button.setEnabled(capabilities.can_import)
        self.import_identical_check.setEnabled(capabilities.can_import)
        self.graphics_import_button.setToolTip(reason)
        self.graphics_remove_button.setEnabled(
            Path(self.graphics_overrides_edit.text()).is_file()
        )
        evidence = "\n".join(f"• {item}" for item in asset.evidence)
        import_text = (
            self._t("graphics.import_ready")
            if capabilities.can_import
            else self._t("graphics.import_disabled", reason=reason)
        )
        self.graphics_detail.setPlainText(
            f"{asset.asset_id}\n"
            f"Member: {asset.archive_member}\n"
            f"Dimensions: {asset.width}×{asset.height} • "
            f"{asset.bits_per_pixel} BPP\n"
            f"Codec: {asset.codec}\n"
            f"Status: {asset.status} • Confidence: {asset.confidence}\n"
            f"Palette: {asset.palette_sha256}\n"
            f"Group: {asset.group_id or '-'}\n"
            f"VRAM: {asset.vram_x}, {asset.vram_y}\n"
            f"{import_text}\n\nEvidence\n{evidence}"
        )
        self._ensure_graphics_session(
            lambda: self._render_graphics_preview(asset.asset_id)
        )

    def _graphics_paths_key(self) -> tuple[str, str]:
        return (
            str(Path(self.rom_edit.text()).resolve()),
            str(Path(self.graphics_manifest_edit.text()).resolve()),
        )

    def _graphics_inputs_changed(self, *_args) -> None:
        if (
            self._graphics_session_key is not None
            and self._graphics_session_key != self._graphics_paths_key()
        ):
            self._invalidate_graphics_session()
            self.graphics_model.clear_thumbnails()

    def _invalidate_graphics_session(self) -> None:
        self._graphics_generation += 1
        self.graphics_session = None
        self._graphics_session_key = None
        self._graphics_session_loading = False
        self._graphics_session_callbacks.clear()

    def _ensure_graphics_session(
        self,
        callback: Callable[[], None],
        *,
        quiet: bool = False,
    ) -> None:
        key = self._graphics_paths_key()
        if self.graphics_session is not None and self._graphics_session_key == key:
            callback()
            return
        if quiet:
            rom = Path(self.rom_edit.text())
            manifest = Path(self.graphics_manifest_edit.text())
            if not rom.is_file() or not manifest.is_file():
                return
        else:
            rom = self._required_file(self.rom_edit, "Please select a ROM BIN.")
            manifest = self._required_file(
                self.graphics_manifest_edit,
                "Graphics manifest was not found.",
            )
        if rom is None or manifest is None:
            return
        self._graphics_session_callbacks.append(callback)
        if self._graphics_session_loading:
            return
        self._graphics_session_loading = True
        generation = self._graphics_generation

        def done(session) -> None:
            if generation != self._graphics_generation:
                return
            self.graphics_session = session
            self._graphics_session_key = key
            self._graphics_session_loading = False
            callbacks = tuple(self._graphics_session_callbacks)
            self._graphics_session_callbacks.clear()
            for pending in callbacks:
                pending()

        started = self._run_task(
            "Opening Graphics workspace",
            lambda _cancel, _progress: open_graphics_session(rom, manifest),
            done,
            show_busy_message=not quiet,
            on_error=lambda _message: self._graphics_session_open_failed(),
        )
        if not started:
            self._graphics_session_loading = False
            with suppress(ValueError):
                self._graphics_session_callbacks.remove(callback)
            if quiet:
                QTimer.singleShot(
                    250,
                    lambda: self._ensure_graphics_session(callback, quiet=True),
                )

    def _graphics_session_open_failed(self) -> None:
        self._graphics_session_loading = False
        self._graphics_session_callbacks.clear()

    def _render_graphics_preview(self, asset_id: str) -> None:
        if self.graphics_session is None:
            return

        def done(data: bytes) -> None:
            selected = self._selected_asset(quiet=True)
            if selected is not None and selected.asset_id == asset_id:
                self.graphics_preview.set_png(data)
            pixmap = QPixmap()
            if pixmap.loadFromData(data, "PNG"):
                self.graphics_model.set_thumbnail(
                    asset_id,
                    pixmap.scaled(
                        120,
                        96,
                        Qt.KeepAspectRatio,
                        Qt.FastTransformation,
                    ),
                )

        self._run_task(
            self._b("Previewing ", "กำลัง Preview ") + asset_id,
            lambda _cancel, _progress: render_image_preview(
                self.graphics_session,
                asset_id,
            ),
            done,
            show_busy_message=False,
        )

    def _queue_visible_thumbnails(self) -> None:
        if self.graphics_session is None:
            self._ensure_graphics_session(
                self._queue_visible_thumbnails,
                quiet=True,
            )
            return
        row_count = self.graphics_proxy.rowCount()
        if self.graphics_views.currentIndex() == 0:
            first = self.graphics_table.rowAt(0)
            if first < 0:
                first = 0
            last = self.graphics_table.rowAt(
                max(0, self.graphics_table.viewport().height() - 1)
            )
            if last < 0:
                row_height = max(
                    1, self.graphics_table.verticalHeader().defaultSectionSize()
                )
                last = first + max(
                    1,
                    self.graphics_table.viewport().height() // row_height,
                )
            stop = min(row_count, last + 3)
        else:
            columns = max(1, self.graphics_grid.viewport().width() // 170)
            first = max(
                0,
                (self.graphics_grid.verticalScrollBar().value() // 142) * columns,
            )
            count = columns * (
                max(1, self.graphics_grid.viewport().height() // 142) + 2
            )
            stop = min(row_count, first + count)
        for row in range(first, stop):
            asset = self.graphics_proxy.asset_at(row)
            if (
                asset is None
                or not asset_capabilities(asset).can_preview
                or self.graphics_model.has_thumbnail(asset.asset_id)
                or (self._graphics_generation, asset.asset_id) in self._thumbnail_jobs
            ):
                continue
            job = ThumbnailJob(
                self._graphics_generation,
                self.graphics_session,
                asset.asset_id,
                render_image_preview,
            )
            key = (self._graphics_generation, asset.asset_id)
            self._thumbnail_jobs[key] = job
            job.signals.ready.connect(self._thumbnail_ready)
            job.signals.failed.connect(self._thumbnail_failed)
            job.signals.done.connect(self._thumbnail_done)
            self.thumbnail_pool.start(job)
        if self._thumbnail_jobs:
            self.graphics_status.setText(self._t("graphics.loading_thumbnails"))

    def _thumbnail_ready(
        self,
        generation: int,
        asset_id: str,
        data: bytes,
    ) -> None:
        if generation != self._graphics_generation:
            return
        pixmap = QPixmap()
        if pixmap.loadFromData(data, "PNG"):
            self.graphics_model.set_thumbnail(
                asset_id,
                pixmap.scaled(
                    120,
                    96,
                    Qt.KeepAspectRatio,
                    Qt.FastTransformation,
                ),
            )

    def _thumbnail_failed(
        self,
        generation: int,
        asset_id: str,
        message: str,
    ) -> None:
        if generation == self._graphics_generation:
            self._log("WARNING", f"Thumbnail {asset_id}: {message}")

    def _thumbnail_done(self, generation: int, asset_id: str) -> None:
        self._thumbnail_jobs.pop((generation, asset_id), None)
        current_jobs = any(
            item_generation == self._graphics_generation
            for item_generation, _asset_id in self._thumbnail_jobs
        )
        if generation == self._graphics_generation and not current_jobs:
            self._show_graphics_manifest_summary()

    def _export_graphics_dialog(self) -> None:
        self._ensure_graphics_session(self._show_export_dialog)

    def _show_export_dialog(self) -> None:
        if self.graphics_session is None:
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Bulk Export")
        form = QFormLayout(dialog)
        scope = QComboBox()
        for label, value in (
            (self._b("Selected items", "รายการที่เลือก"), "selected"),
            (self._b("Checked items", "รายการที่ทำเครื่องหมาย"), "checked"),
            (self._b("Filtered results", "ผลลัพธ์ที่กรอง"), "filtered"),
            (self._b("Current Member", "Member ปัจจุบัน"), "member"),
            (
                self._b(
                    "Current Group / Shared CLUT",
                    "Group / Shared CLUT ปัจจุบัน",
                ),
                "group",
            ),
            (self._b("All readable assets", "Readable assets ทั้งหมด"), "all"),
        ):
            scope.addItem(label, value)
        form.addRow(self._b("Scope", "ขอบเขต"), scope)
        include = QCheckBox(
            self._b("Include read-only candidates", "รวม read-only candidates")
        )
        form.addRow("", include)
        output_row = QHBoxLayout()
        output = QLineEdit(
            self.last_export_directory
            or str(Path(self.graphics_manifest_edit.text()).parent / "exports")
        )
        output_row.addWidget(output)
        browse = QPushButton(self._t("common.browse"))
        browse.clicked.connect(
            lambda: self._choose_directory_into(
                output,
                self._b("Select Export folder", "เลือกโฟลเดอร์ Export"),
            )
        )
        output_row.addWidget(browse)
        form.addRow("Output", output_row)
        summary = QLabel()
        summary.setWordWrap(True)
        form.addRow(self._b("Count", "จำนวน"), summary)
        state: dict[str, Any] = {}

        def update_summary() -> None:
            try:
                request = self._graphics_export_request(
                    str(scope.currentData()),
                    include.isChecked(),
                )
                plan = plan_image_export(self.graphics_session, request)
                state["plan"] = plan
                summary.setText(
                    f"{len(plan.assets):,} files • "
                    f"{plan.editable_count:,} editable • "
                    f"{plan.candidate_count:,} candidates • "
                    f"{plan.member_count:,} members"
                )
            except Exception as exc:
                state.pop("plan", None)
                summary.setText(str(exc))

        scope.currentIndexChanged.connect(update_summary)
        include.toggled.connect(update_summary)
        update_summary()
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        if dialog.exec() != QDialog.Accepted or "plan" not in state:
            return
        output_path = Path(output.text())
        self.last_export_directory = str(output_path)
        plan = state["plan"]

        def done(result) -> None:
            self.last_output_folder = output_path
            status = (
                self._b("Exported ", "Export สำเร็จ ")
                + f"{ascii_number(len(result.written))}/"
                + f"{ascii_number(result.requested_count)}"
                + self._b(" • failed ", " • ล้มเหลว ")
                + ascii_number(len(result.failures))
            )
            if result.cancelled:
                status += self._b(" • cancelled", " • ยกเลิกแล้ว")
            self.graphics_status.setText(status)
            for failure in result.failures:
                self._log("ERROR", f"{failure.asset_id}: {failure.message}")

        self._run_task(
            self._b("Exporting ", "กำลัง Export ")
            + f"{ascii_number(len(plan.assets))} assets",
            lambda cancel, progress: bulk_export_images(
                self.graphics_session,
                plan,
                output_path,
                progress=progress,
                is_cancelled=cancel.is_set,
            ),
            done,
        )

    def _graphics_export_request(
        self,
        scope: str,
        include_candidates: bool,
    ) -> GraphicsExportRequest:
        asset = self._selected_asset(quiet=True)
        if scope == "selected":
            ids = tuple(
                dict.fromkeys(
                    self.graphics_proxy.asset_at(index.row()).asset_id
                    for index in self._active_graphics_view()
                    .selectionModel()
                    .selectedIndexes()
                    if self.graphics_proxy.asset_at(index.row()) is not None
                )
            )
            return GraphicsExportRequest(ids, include_candidates=include_candidates)
        if scope == "checked":
            return GraphicsExportRequest(
                self.graphics_model.checked_ids(),
                include_candidates=include_candidates,
            )
        if scope == "filtered":
            return GraphicsExportRequest(
                self.graphics_proxy.filtered_asset_ids(),
                include_candidates=include_candidates,
            )
        if scope == "member":
            return GraphicsExportRequest(
                archive_member=asset.archive_member if asset else "",
                include_candidates=include_candidates,
            )
        if scope == "group":
            return GraphicsExportRequest(
                group_id=asset.group_id if asset else "",
                include_candidates=include_candidates,
            )
        return GraphicsExportRequest(
            all_readable=True,
            include_candidates=include_candidates,
        )

    def _composite_dialog(self) -> None:
        asset = self._selected_asset()
        if asset is None:
            return
        self._ensure_graphics_session(lambda: self._show_composite_dialog(asset))

    def _show_composite_dialog(self, asset: GraphicAsset) -> None:
        dialog = QDialog(self)
        dialog.setWindowTitle("Contact Sheet / VRAM Composite")
        form = QFormLayout(dialog)
        scope = QComboBox()
        scope.addItem(self._b("Current Member", "Member ปัจจุบัน"), "member")
        scope.addItem(
            self._b(
                "Current Group / Shared CLUT",
                "Group / Shared CLUT ปัจจุบัน",
            ),
            "group",
        )
        form.addRow(self._b("Scope", "ขอบเขต"), scope)
        include = QCheckBox(
            self._b("Include read-only candidates", "รวม read-only candidates")
        )
        include.setChecked(True)
        form.addRow("", include)
        output_row = QHBoxLayout()
        output = QLineEdit(
            self.last_composite_directory
            or str(Path(self.graphics_manifest_edit.text()).parent / "composites")
        )
        output_row.addWidget(output)
        browse = QPushButton(self._t("common.browse"))
        browse.clicked.connect(
            lambda: self._choose_directory_into(
                output,
                self._b("Select Composite folder", "เลือกโฟลเดอร์ Composite"),
            )
        )
        output_row.addWidget(browse)
        form.addRow("Output", output_row)
        warning = QLabel(self._t("graphics.composite_warning"))
        warning.setWordWrap(True)
        form.addRow(warning)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        if dialog.exec() != QDialog.Accepted:
            return
        output_path = Path(output.text())
        self.last_composite_directory = str(output_path)
        group_id = asset.group_id if scope.currentData() == "group" else ""

        def done(paths) -> None:
            self.last_output_folder = output_path
            self.graphics_status.setText(
                self._b(
                    f"Created {ascii_number(len(paths))} Contact Sheet/Composite files",
                    f"สร้าง Contact Sheet/Composite แล้ว {ascii_number(len(paths))} ไฟล์",
                )
            )
            if paths:
                self.graphics_preview.set_png(Path(paths[0]).read_bytes())

        self._run_task(
            self._b(
                "Creating Contact Sheet / VRAM Composite",
                "กำลังสร้าง Contact Sheet / VRAM Composite",
            ),
            lambda cancel, progress: export_image_composites(
                self.rom_edit.text(),
                self.graphics_manifest_edit.text(),
                output_path,
                archive_member=asset.archive_member,
                group_id=group_id,
                include_candidates=include.isChecked(),
                progress=progress,
                is_cancelled=cancel.is_set,
            ),
            done,
        )

    def _import_graphic(self) -> None:
        asset = self._selected_asset()
        if asset is None:
            return
        capabilities = asset_capabilities(asset)
        if not capabilities.can_import:
            QMessageBox.information(
                self,
                APP_NAME,
                self._t("graphics.reason." + capabilities.import_block_reason_code),
            )
            return
        png, _ = QFileDialog.getOpenFileName(
            self,
            self._b("Select edited PNG", "เลือก PNG ที่แก้ไขแล้ว"),
            self.last_export_directory
            or str(Path(self.graphics_manifest_edit.text()).parent / "exports"),
            "PNG files (*.png)",
        )
        if not png:
            return
        apply_identical = self.import_identical_check.isChecked()
        if (
            apply_identical
            and QMessageBox.question(
                self,
                APP_NAME,
                self._b(
                    "Apply this image to every identical occurrence?",
                    "นำภาพนี้ไปใช้กับทุก occurrence ที่เหมือนกันหรือไม่?",
                ),
            )
            != QMessageBox.Yes
        ):
            return

        def done(value) -> None:
            self.graphics_status.setText(f"Import override: {value.asset_id}")
            self._refresh_status_cards()

        self._run_task(
            self._b("Importing ", "กำลัง Import ") + asset.asset_id,
            lambda _cancel, _progress: import_image(
                self.rom_edit.text(),
                self.graphics_manifest_edit.text(),
                asset.asset_id,
                png,
                self.graphics_overrides_edit.text(),
                apply_to_identical=apply_identical,
            ),
            done,
        )

    def _remove_graphic(self) -> None:
        asset = self._selected_asset()
        if asset is None:
            return
        if (
            QMessageBox.question(
                self,
                APP_NAME,
                self._b(
                    f"Remove the override for {asset.asset_id}?",
                    f"ลบ override ของ {asset.asset_id} หรือไม่?",
                ),
            )
            != QMessageBox.Yes
        ):
            return
        try:
            removed = remove_graphic_override(
                self.graphics_overrides_edit.text(),
                asset.asset_id,
            )
        except Exception as exc:
            QMessageBox.critical(self, APP_NAME, str(exc))
            return
        self.graphics_status.setText(
            self._b("Removed override: ", "ลบ override: ") + asset.asset_id
            if removed
            else self._b("Override not found: ", "ไม่พบ override: ") + asset.asset_id
        )

    def _validate_graphics(self) -> None:
        rom = self._required_file(
            self.rom_edit,
            self._b("Please select a ROM BIN.", "กรุณาเลือก ROM BIN"),
        )
        manifest = self._required_file(
            self.graphics_manifest_edit,
            self._b("Graphics manifest was not found.", "ไม่พบ Graphics manifest"),
        )
        overrides = self._required_file(
            self.graphics_overrides_edit,
            self._b(
                "Graphics overrides were not found.",
                "ไม่พบ Graphics overrides",
            ),
        )
        if rom is None or manifest is None or overrides is None:
            return
        self._run_task(
            self._b(
                "Validating Graphics overrides",
                "กำลังตรวจ Graphics overrides",
            ),
            lambda _cancel, _progress: validate_images(rom, manifest, overrides),
            lambda values: self.graphics_status.setText(
                self._b(
                    f"Validated {ascii_number(len(values))} overrides",
                    f"Overrides ผ่านการตรวจ {ascii_number(len(values))} รายการ",
                )
            ),
        )

    def _validate_build(self) -> None:
        rom = self._required_file(
            self.rom_edit,
            self._b("Please select a ROM BIN.", "กรุณาเลือก ROM BIN"),
        )
        csv_path = self._required_file(
            self.csv_edit,
            self._b("Please select a CSV file.", "กรุณาเลือก CSV"),
        )
        font_path = self._required_file(
            self.font_edit,
            self._b("Please select a font.", "กรุณาเลือกฟอนต์"),
        )
        if rom is None or csv_path is None or font_path is None:
            return

        manifest = Path(self.graphics_manifest_edit.text())
        overrides = Path(self.graphics_overrides_edit.text())
        use_graphics = manifest.is_file() and overrides.is_file()

        def task(_cancel, _progress):
            return validate_build_preflight(
                rom,
                csv_path,
                self._font_profile(),
                self.output_edit.text(),
                wrap_columns=self.wrap_spin.value(),
                graphics_manifest_path=manifest if use_graphics else None,
                graphics_overrides_path=overrides if use_graphics else None,
            )

        def done(preflight) -> None:
            output = Path(self.output_edit.text())
            lines = [
                f"{'✓' if not preflight.translation_error_count else '✗'} "
                f"Translation: {preflight.translated_count:,} translated, "
                f"{preflight.translation_error_count} errors",
                f"✓ Glyphs: {preflight.glyph_count:,}",
                f"✓ Font source: {font_path}",
                f"{'!' if preflight.font_warnings else '✓'} Font warnings: "
                f"{len(preflight.font_warnings):,}",
                f"✓ Graphics overrides: {preflight.graphics_override_count:,}",
                f"{'✓' if preflight.output_safe else '✗'} "
                + self._b(
                    "Output does not overwrite the original ROM",
                    "Output ไม่ทับ ROM ต้นฉบับ",
                ),
                f"Output: {output}",
            ]
            lines.extend(f"✗ {issue}" for issue in preflight.issues[:20])
            self.build_preflight.setPlainText("\n".join(lines))

        self._run_task(
            self._b("Validating before Build", "กำลังตรวจสอบก่อน Build"),
            task,
            done,
        )

    def _build_project(self) -> None:
        rom = self._required_file(
            self.rom_edit,
            self._b("Please select a ROM BIN.", "กรุณาเลือก ROM BIN"),
        )
        csv_path = self._required_file(
            self.csv_edit,
            self._b("Please select a CSV file.", "กรุณาเลือก CSV"),
        )
        font_path = self._required_file(
            self.font_edit,
            self._b("Please select a font.", "กรุณาเลือกฟอนต์"),
        )
        output = self._output_path(
            self.output_edit,
            self._b("Please specify an Output BIN.", "กรุณาระบุ Output BIN"),
        )
        if None in (rom, csv_path, font_path, output):
            return
        if (
            self.overwrite_check.isChecked()
            and output.exists()
            and QMessageBox.question(
                self,
                APP_NAME,
                self._b(
                    f"Overwrite the existing output?\n{output}",
                    f"เขียนทับ output เดิมหรือไม่?\n{output}",
                ),
            )
            != QMessageBox.Yes
        ):
            return
        manifest = Path(self.graphics_manifest_edit.text())
        overrides = Path(self.graphics_overrides_edit.text())
        use_graphics = manifest.is_file() and overrides.is_file()

        def done(result) -> None:
            self.last_output_folder = result.bin_path.parent
            lines = [
                self._b("Build completed", "Build สำเร็จ"),
                f"BIN: {result.bin_path}",
                f"CUE: {result.cue_path}",
                f"Patch: {result.patch_path or '-'}",
                f"SHA-256: {result.output_sha256}",
                f"Changed sectors: {result.changed_sector_count:,}",
                f"Graphics overrides: {result.graphics_override_count:,}",
                f"Report: {result.report_path}",
            ]
            self.build_preflight.setPlainText("\n".join(lines))
            self._log("INFO", "\n".join(lines))

        self._run_task(
            self._b("Building BIN/CUE", "กำลัง Build BIN/CUE"),
            lambda cancel, progress: build_project(
                rom,
                csv_path,
                self._font_profile(),
                output,
                wrap_columns=self.wrap_spin.value(),
                create_patch=self.patch_check.isChecked(),
                accept_font_warnings=self.accept_warning_check.isChecked(),
                overwrite=self.overwrite_check.isChecked(),
                graphics_manifest_path=manifest if use_graphics else None,
                graphics_overrides_path=overrides if use_graphics else None,
                progress=progress,
                is_cancelled=cancel.is_set,
            ),
            done,
        )

    def _run_task(
        self,
        label: str,
        function,
        on_done,
        *,
        show_busy_message: bool = True,
        on_error: Callable[[str], None] | None = None,
    ) -> bool:
        if self.worker is not None:
            if show_busy_message:
                self.task_label.setText(self._t("task.busy"))
            return False
        worker = Worker(function)
        self.worker = worker
        self.cancel_button.setEnabled(True)
        self.progress_bar.setValue(0)
        self.task_label.setText(label)
        self._log("INFO", label)

        def finish_common() -> None:
            self.worker = None
            self.cancel_button.setEnabled(False)

        def finished(value) -> None:
            finish_common()
            self.progress_bar.setValue(100)
            self.task_label.setText(self._t("common.ready"))
            on_done(value)

        def failed(message: str) -> None:
            finish_common()
            if on_error is not None:
                on_error(message)
            self.task_label.setText(self._t("task.failed"))
            self._log("ERROR", message)
            QMessageBox.critical(self, APP_NAME, message)

        def cancelled(message: str) -> None:
            finish_common()
            self.task_label.setText(self._t("task.cancelled"))
            self._log("INFO", message or self._t("task.cancelled"))

        worker.signals.finished.connect(finished)
        worker.signals.failed.connect(failed)
        worker.signals.cancelled.connect(cancelled)
        worker.signals.progress.connect(self._update_progress)
        self.thread_pool.start(worker)
        return True

    def _cancel_task(self) -> None:
        if self.worker is not None:
            self.worker.cancel()
            self.task_label.setText(self._t("task.cancelling"))

    def _update_progress(self, stage: str, current: int, total: int) -> None:
        percent = int(current * 100 / total) if total else 0
        self.progress_bar.setValue(max(0, min(100, percent)))
        self.task_label.setText(f"{stage} • {current:,}/{total:,}")
        if current == 0 or current == total or current % 500 == 0:
            self._log("INFO", f"[{stage}] {current:,}/{total:,}")

    def _refresh_status_cards(self) -> None:
        self._set_card(
            "project",
            "Project",
            self._t("common.ready")
            if self.project_path and self.project_path.is_file()
            else self._t("common.not_configured"),
            bool(self.project_path and self.project_path.is_file()),
        )
        for key, title, value in (
            ("rom", "ROM", self.rom_edit.text()),
            ("translation", "Translation", self.csv_edit.text()),
            ("font", "Font", self.font_edit.text()),
            ("manifest", "Manifest", self.graphics_manifest_edit.text()),
            ("overrides", "Overrides", self.graphics_overrides_edit.text()),
        ):
            exists = bool(value and Path(value).is_file())
            self._set_card(
                key,
                title,
                self._t("common.file_found") if exists else self._t("common.not_ready"),
                exists,
            )

    def _set_card(self, key: str, title: str, status: str, good: bool) -> None:
        card = self.status_cards.get(key)
        if card is None:
            return
        card.setText(f"{title}\n{status}")
        card.setStyleSheet(
            "QLabel { border: 1px solid %s; border-radius: 6px; padding: 8px; }"
            % ("#2f8f5b" if good else "#b08a2e")
        )

    def _font_profile(self) -> FontProfile:
        return FontProfile(
            source_path=str(Path(self.font_edit.text()).resolve()),
            font_size=self.font_size_spin.value(),
            baseline=self.baseline_spin.value(),
            x_offset=self.x_offset_spin.value(),
            y_offset=self.y_offset_spin.value(),
            threshold=self.threshold_spin.value(),
            stroke_width=self.stroke_spin.value(),
            letter_spacing=self.letter_spacing_spin.value(),
            palette_index=self.palette_spin.value(),
        )

    def _set_font_profile(self, profile: FontProfile) -> None:
        self.font_edit.setText(profile.source_path)
        self.font_size_spin.setValue(profile.font_size)
        self.baseline_spin.setValue(profile.baseline)
        self.x_offset_spin.setValue(profile.x_offset)
        self.y_offset_spin.setValue(profile.y_offset)
        self.threshold_spin.setValue(profile.threshold)
        self.stroke_spin.setValue(profile.stroke_width)
        self.letter_spacing_spin.setValue(profile.letter_spacing)
        self.palette_spin.setValue(profile.palette_index)

    def _preview_path(self) -> Path:
        output = Path(self.output_edit.text() or "build/output.bin")
        if not output.is_absolute():
            output = Path.cwd() / output
        return output.with_name(output.stem + "-font-preview.png")

    def _load_existing_font_preview(self, profile_path: Path) -> None:
        preview = self._preview_path()
        if not preview.is_file():
            self.font_preview.clear_image()
            self.font_warning_label.setText(self._t("font.not_created"))
            return
        try:
            if not self.font_preview.set_png(preview.read_bytes()):
                return
            inputs = (
                Path(self.csv_edit.text()),
                Path(self.font_edit.text()),
                profile_path,
            )
            newest_input = max(
                (item.stat().st_mtime for item in inputs if item.is_file()),
                default=0,
            )
            self.font_warning_label.setText(
                self._t("font.outdated")
                if preview.stat().st_mtime < newest_input
                else self._t("font.existing")
            )
        except OSError as exc:
            self._log("WARNING", f"Font preview: {exc}")

    def _required_file(self, edit: QLineEdit, message: str) -> Path | None:
        if not edit.text().strip():
            QMessageBox.warning(self, APP_NAME, message)
            return None
        path = Path(edit.text())
        if not path.is_file():
            QMessageBox.warning(
                self,
                APP_NAME,
                self._b(f"File not found: {path}", f"ไม่พบไฟล์: {path}"),
            )
            return None
        return path

    def _output_path(self, edit: QLineEdit, message: str) -> Path | None:
        if not edit.text().strip():
            QMessageBox.warning(self, APP_NAME, message)
            return None
        return Path(edit.text())

    def _choose_directory_into(self, target: QLineEdit, title: str) -> None:
        value = QFileDialog.getExistingDirectory(
            self,
            title,
            target.text() or str(Path.cwd()),
        )
        if value:
            target.setText(value)

    def _open_last_output(self) -> None:
        if self.last_output_folder and self.last_output_folder.exists():
            QDesktopServices.openUrl(
                QUrl.fromLocalFile(str(self.last_output_folder.resolve()))
            )
        else:
            QMessageBox.information(
                self,
                APP_NAME,
                self._b(
                    "There is no recent output folder.",
                    "ยังไม่มีโฟลเดอร์ output ล่าสุด",
                ),
            )

    def _save_log(self) -> None:
        value, _ = QFileDialog.getSaveFileName(
            self,
            self._b("Save Log", "บันทึก Log"),
            str(Path.cwd() / "hm-btn-tool.log"),
            "Log files (*.log);;Text files (*.txt)",
        )
        if value:
            Path(value).write_text(self.log_output.toPlainText(), encoding="utf-8")

    def _log(self, level: str, message: str) -> None:
        self.log_output.appendPlainText(f"[{level}] {message}")

    def _spin(self, minimum: int, maximum: int, value: int) -> QSpinBox:
        widget = QSpinBox()
        widget.setLocale(QLocale.c())
        widget.setRange(minimum, maximum)
        widget.setValue(value)
        return widget

    def _restore_window_state(self) -> None:
        geometry = self.settings.value("windowGeometry")
        if geometry is not None:
            self.restoreGeometry(geometry)

    def closeEvent(self, event) -> None:
        if self.translation_model.is_dirty:
            choice = QMessageBox.warning(
                self,
                APP_NAME,
                self._b(
                    "The translation has unsaved changes.",
                    "คำแปลมีการเปลี่ยนแปลงที่ยังไม่บันทึก",
                ),
                QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel,
                QMessageBox.Save,
            )
            if choice == QMessageBox.Cancel:
                event.ignore()
                return
            if choice == QMessageBox.Save and not self._save_translation():
                event.ignore()
                return
        if self.worker is not None:
            if (
                QMessageBox.question(
                    self,
                    APP_NAME,
                    self._b(
                        "A task is running. Cancel it and close the application?",
                        "มีงานกำลังทำอยู่ ต้องการยกเลิกและปิดโปรแกรมหรือไม่?",
                    ),
                )
                != QMessageBox.Yes
            ):
                event.ignore()
                return
            self.worker.cancel()
        self.settings.setValue("windowGeometry", self.saveGeometry())
        if self.project_path:
            self.settings.setValue("lastProject", str(self.project_path))
            self._save_gui_state_setting(self.project_path)
        event.accept()
