from __future__ import annotations

from collections import OrderedDict
from collections.abc import Sequence
from dataclasses import replace

from PySide6.QtCore import (
    QAbstractTableModel,
    QModelIndex,
    QSortFilterProxyModel,
    Qt,
    Signal,
)
from PySide6.QtGui import QColor, QPixmap

from ..csvio import VALID_STATUSES, TranslationRow
from ..graphics import GraphicAsset
from ..profile import MESSAGE_TOKEN_CAPACITY
from ..text import encoded_token_count, parse_markup, wrap_atoms
from ..translation import TranslationPlan
from .i18n import UiLanguage
from .search import find_search_spans


class GraphicsAssetModel(QAbstractTableModel):
    HEADERS = (
        "Asset ID",
        "Archive Member",
        "Dimensions",
        "Codec",
        "BPP",
        "Status",
        "Confidence",
        "Palette",
        "Group",
        "VRAM X/Y",
    )

    def __init__(self, language: UiLanguage = UiLanguage.ENGLISH) -> None:
        super().__init__()
        self.language = language
        self.assets: tuple[GraphicAsset, ...] = ()
        self._checked: set[str] = set()
        self._thumbnails: OrderedDict[str, QPixmap] = OrderedDict()
        self._rows_by_id: dict[str, int] = {}

    def rowCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.assets)

    def columnCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.HEADERS)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if role == Qt.DisplayRole and orientation == Qt.Horizontal:
            return self.HEADERS[section]
        return super().headerData(section, orientation, role)

    def data(self, index: QModelIndex, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        asset = self.assets[index.row()]
        if role == Qt.UserRole:
            return asset
        if role == Qt.CheckStateRole and index.column() == 0:
            return Qt.Checked if asset.asset_id in self._checked else Qt.Unchecked
        if role == Qt.DecorationRole and index.column() == 0:
            return self._thumbnails.get(asset.asset_id)
        if role == Qt.ToolTipRole:
            return (
                f"{asset.asset_id}\n{asset.archive_member}\n"
                f"{asset.width}×{asset.height} • {asset.codec}\n"
                f"{asset.status} • {asset.confidence}"
            )
        if role != Qt.DisplayRole:
            return None
        values = (
            asset.asset_id,
            asset.archive_member,
            f"{asset.width}×{asset.height}",
            asset.codec,
            str(asset.bits_per_pixel),
            asset.status,
            asset.confidence,
            asset.palette_sha256[:12],
            asset.group_id,
            f"{asset.vram_x}, {asset.vram_y}",
        )
        return values[index.column()]

    def flags(self, index: QModelIndex):
        flags = super().flags(index)
        if index.isValid() and index.column() == 0:
            flags |= Qt.ItemIsUserCheckable
        return flags

    def setData(self, index: QModelIndex, value, role=Qt.EditRole) -> bool:
        if index.isValid() and index.column() == 0 and role == Qt.CheckStateRole:
            asset_id = self.assets[index.row()].asset_id
            if value == Qt.Checked:
                self._checked.add(asset_id)
            else:
                self._checked.discard(asset_id)
            self.dataChanged.emit(index, index, [Qt.CheckStateRole])
            return True
        return False

    def set_assets(self, assets: Sequence[GraphicAsset]) -> None:
        self.beginResetModel()
        self.assets = tuple(assets)
        self._rows_by_id = {
            asset.asset_id: row for row, asset in enumerate(self.assets)
        }
        known = {asset.asset_id for asset in self.assets}
        self._checked.intersection_update(known)
        self._thumbnails.clear()
        self.endResetModel()

    def asset_at(self, row: int) -> GraphicAsset | None:
        return self.assets[row] if 0 <= row < len(self.assets) else None

    def checked_ids(self) -> tuple[str, ...]:
        return tuple(sorted(self._checked))

    def set_thumbnail(self, asset_id: str, pixmap: QPixmap) -> None:
        row = self._rows_by_id.get(asset_id)
        if row is None:
            return
        self._thumbnails.pop(asset_id, None)
        self._thumbnails[asset_id] = pixmap
        while len(self._thumbnails) > 256:
            self._thumbnails.popitem(last=False)
        index = self.index(row, 0)
        self.dataChanged.emit(index, index, [Qt.DecorationRole])

    def has_thumbnail(self, asset_id: str) -> bool:
        return asset_id in self._thumbnails

    def clear_thumbnails(self) -> None:
        if not self._thumbnails:
            return
        self._thumbnails.clear()
        if self.assets:
            self.dataChanged.emit(
                self.index(0, 0),
                self.index(len(self.assets) - 1, 0),
                [Qt.DecorationRole],
            )


class GraphicsFilterProxy(QSortFilterProxyModel):
    TITLE_ASSET_IDS = {
        "m00_0001c418",
        "m00_00023024",
        "m00_000234e0",
        "m00_00023748",
    }

    def __init__(self) -> None:
        super().__init__()
        self.search = ""
        self.member = ""
        self.codec = ""
        self.status = ""
        self.width = 0
        self.height = 0
        self.title_only = False
        self.setDynamicSortFilter(True)

    def filterAcceptsRow(self, row, parent) -> bool:
        model = self.sourceModel()
        index = model.index(row, 0, parent)
        asset: GraphicAsset | None = index.data(Qt.UserRole)
        if asset is None:
            return False
        if self.title_only and asset.asset_id not in self.TITLE_ASSET_IDS:
            return False
        if self.member and asset.archive_member != self.member:
            return False
        if self.codec and asset.codec != self.codec:
            return False
        if self.status and asset.status != self.status:
            return False
        if self.width and asset.width != self.width:
            return False
        if self.height and asset.height != self.height:
            return False
        if self.search:
            haystack = " ".join(
                (
                    asset.asset_id,
                    asset.archive_member,
                    asset.codec,
                    asset.status,
                    asset.confidence,
                    asset.group_id,
                    f"{asset.width}x{asset.height}",
                )
            ).lower()
            if self.search not in haystack:
                return False
        return True

    def set_filters(
        self,
        *,
        search: str,
        member: str,
        codec: str,
        status: str,
        width: int,
        height: int,
        title_only: bool,
    ) -> None:
        self.search = search.strip().lower()
        self.member = member
        self.codec = codec
        self.status = status
        self.width = width
        self.height = height
        self.title_only = title_only
        begin = getattr(self, "beginFilterChange", None)
        end = getattr(self, "endFilterChange", None)
        if begin is not None and end is not None:
            begin()
            end()
        else:
            self.invalidateFilter()

    def asset_at(self, proxy_row: int) -> GraphicAsset | None:
        index = self.index(proxy_row, 0)
        return index.data(Qt.UserRole) if index.isValid() else None

    def filtered_asset_ids(self) -> tuple[str, ...]:
        return tuple(
            asset.asset_id
            for row in range(self.rowCount())
            if (asset := self.asset_at(row)) is not None
        )


class TranslationTableModel(QAbstractTableModel):
    HEADERS = ("ID", "English", "Thai translation", "Status", "Note", "Length")
    dirtyChanged = Signal(bool)

    def __init__(self, language: UiLanguage = UiLanguage.ENGLISH) -> None:
        super().__init__()
        self.language = language
        self._rows: list[TranslationRow] = []
        self._issues: dict[int, str] = {}
        self._validation_issues: dict[str, tuple[str, ...]] = {}
        self._capacities: dict[str, int] = {}
        self._wrap_columns = 30
        self._undo: list[tuple[int, int, str, str]] = []
        self._redo: list[tuple[int, int, str, str]] = []
        self._dirty = False

    @property
    def rows(self) -> tuple[TranslationRow, ...]:
        return tuple(self._rows)

    @property
    def is_dirty(self) -> bool:
        return self._dirty

    def rowCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self._rows)

    def columnCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.HEADERS)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if role == Qt.DisplayRole and orientation == Qt.Horizontal:
            if section == 2 and self.language == UiLanguage.THAI:
                return "คำแปลไทย"
            return self.HEADERS[section]
        return super().headerData(section, orientation, role)

    def data(self, index: QModelIndex, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        row = self._rows[index.row()]
        if role == Qt.BackgroundRole and index.row() in self._issues:
            return QColor("#fff1f0")
        if role == Qt.ToolTipRole and index.row() in self._issues:
            return self._issues[index.row()]
        if role not in (Qt.DisplayRole, Qt.EditRole):
            return None
        values = (
            row.message_id,
            row.source_en.replace("{NL}", " ↵ "),
            (
                row.translation_th
                if role == Qt.EditRole
                else row.translation_th.replace("{NL}", " ↵ ")
            ),
            row.status,
            row.note,
            self._length_text(row),
        )
        return values[index.column()]

    def flags(self, index: QModelIndex):
        flags = super().flags(index)
        if index.isValid() and index.column() in (2, 3, 4):
            flags |= Qt.ItemIsEditable
        return flags

    def setData(self, index: QModelIndex, value, role=Qt.EditRole) -> bool:
        if (
            not index.isValid()
            or role != Qt.EditRole
            or index.column() not in (2, 3, 4)
        ):
            return False
        text = str(value)
        if index.column() == 3:
            text = text.strip().lower()
            if text not in VALID_STATUSES:
                return False
        row = self._rows[index.row()]
        field = {2: "translation_th", 3: "status", 4: "note"}[index.column()]
        old = str(getattr(row, field))
        if old == text:
            return False
        self._apply_edit(index.row(), index.column(), old, text, record=True)
        return True

    def set_rows(self, rows: Sequence[TranslationRow]) -> None:
        self.beginResetModel()
        self._rows = list(rows)
        self._undo.clear()
        self._redo.clear()
        self._validation_issues.clear()
        self._capacities.clear()
        self._issues = {
            index: issue
            for index, row in enumerate(self._rows)
            if (issue := self._row_issue(row))
        }
        was_dirty = self._dirty
        self._dirty = False
        self.endResetModel()
        if was_dirty:
            self.dirtyChanged.emit(False)

    def set_validation_plan(
        self,
        plan: TranslationPlan,
        wrap_columns: int,
    ) -> None:
        self._wrap_columns = wrap_columns
        grouped: dict[str, list[str]] = {}
        capacity_issue_ids = {
            message_id
            for message_id, usage in plan.usage_by_id.items()
            if usage.excess_tokens
        }
        for issue in plan.errors:
            if issue.message_id and issue.message_id not in capacity_issue_ids:
                grouped.setdefault(issue.message_id, []).append(issue.message)
        self._validation_issues = {
            message_id: tuple(messages)
            for message_id, messages in grouped.items()
        }
        self._capacities = {
            message_id: usage.capacity_tokens
            for message_id, usage in plan.usage_by_id.items()
        }
        self._rebuild_issues()
        if self._rows:
            self.dataChanged.emit(
                self.index(0, 0),
                self.index(len(self._rows) - 1, self.columnCount() - 1),
            )

    def set_wrap_columns(self, wrap_columns: int) -> None:
        self._wrap_columns = wrap_columns
        self._rebuild_issues()
        if self._rows:
            self.dataChanged.emit(
                self.index(0, 0),
                self.index(len(self._rows) - 1, self.columnCount() - 1),
            )

    def mark_saved(self) -> None:
        if self._dirty:
            self._dirty = False
            self.dirtyChanged.emit(False)

    def mark_dirty(self) -> None:
        if not self._dirty:
            self._dirty = True
            self.dirtyChanged.emit(True)

    def row_has_issue(self, row: int) -> bool:
        return row in self._issues

    def undo(self) -> None:
        if not self._undo:
            return
        row, column, old, new = self._undo.pop()
        self._apply_edit(row, column, new, old, record=False)
        self._redo.append((row, column, old, new))

    def redo(self) -> None:
        if not self._redo:
            return
        row, column, old, new = self._redo.pop()
        self._apply_edit(row, column, old, new, record=False)
        self._undo.append((row, column, old, new))

    def _apply_edit(
        self,
        row_index: int,
        column: int,
        old: str,
        new: str,
        *,
        record: bool,
    ) -> None:
        row = self._rows[row_index]
        field = {2: "translation_th", 3: "status", 4: "note"}[column]
        self._rows[row_index] = replace(row, **{field: new})
        issue = self._row_issue(self._rows[row_index])
        if issue:
            self._issues[row_index] = issue
        else:
            self._issues.pop(row_index, None)
        if record:
            self._undo.append((row_index, column, old, new))
            self._redo.clear()
        self.dataChanged.emit(
            self.index(row_index, 0),
            self.index(row_index, self.columnCount() - 1),
        )
        if not self._dirty:
            self._dirty = True
            self.dirtyChanged.emit(True)

    def _row_issue(self, row: TranslationRow) -> str:
        if row.status not in VALID_STATUSES:
            return f"Invalid status: {row.status}"
        messages = list(self._validation_issues.get(row.message_id, ()))
        if not row.translation_th:
            return "\n".join(messages)
        try:
            atoms = wrap_atoms(
                parse_markup(row.translation_th),
                self._wrap_columns,
            )
        except Exception as exc:
            return str(exc)
        capacity = self._capacities.get(row.message_id)
        if capacity is not None:
            required = encoded_token_count(atoms) + 1
            if required > capacity:
                excess = required - capacity
                messages.append(
                    f"Needs {required} tokens including FFFF; capacity is "
                    f"{capacity}; shorten by {excess} tokens."
                )
        return "\n".join(messages)

    def _length_text(self, row: TranslationRow) -> str:
        capacity = self._capacities.get(row.message_id)
        if capacity is None or capacity == MESSAGE_TOKEN_CAPACITY:
            return ""
        try:
            required = (
                encoded_token_count(
                    wrap_atoms(
                        parse_markup(row.translation_th),
                        self._wrap_columns,
                    )
                )
                + 1
            )
        except Exception:
            return f"—/{capacity}"
        return f"{required}/{capacity}"

    def _rebuild_issues(self) -> None:
        self._issues = {
            index: issue
            for index, row in enumerate(self._rows)
            if (issue := self._row_issue(row))
        }


class TranslationFilterProxy(QSortFilterProxyModel):
    def __init__(self) -> None:
        super().__init__()
        self.search = ""
        self.status = ""
        self.issues_only = False
        self.setFilterCaseSensitivity(Qt.CaseInsensitive)

    def set_search(self, value: str) -> None:
        self.search = value.strip().casefold()
        self.invalidate()

    def set_status(self, value: str) -> None:
        self.status = value
        self.invalidate()

    def set_issues_only(self, enabled: bool) -> None:
        self.issues_only = enabled
        self.invalidate()

    def filterAcceptsRow(self, row: int, parent: QModelIndex) -> bool:
        model = self.sourceModel()
        if not isinstance(model, TranslationTableModel):
            return True
        value = model.rows[row]
        if self.status and value.status != self.status:
            return False
        if self.issues_only and not model.row_has_issue(row):
            return False
        if not self.search:
            return True
        return any(
            find_search_spans(field, self.search)
            for field in (
                value.message_id,
                value.source_en,
                value.translation_th,
                value.status,
                value.note,
            )
        )
