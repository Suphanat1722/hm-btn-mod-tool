from __future__ import annotations

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPalette, QTextCharFormat, QTextCursor, QTextDocument
from PySide6.QtWidgets import (
    QApplication,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
)

from .search import find_search_spans


class SearchHighlightDelegate(QStyledItemDelegate):
    """Draw matching text ranges without replacing the table's normal styling."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.search = ""

    def set_search(self, value: str) -> None:
        self.search = value.strip().casefold()
        parent = self.parent()
        if parent is not None and hasattr(parent, "viewport"):
            parent.viewport().update()

    def highlight_spans(self, text: str) -> tuple[tuple[int, int], ...]:
        return find_search_spans(text, self.search)

    def paint(self, painter, option, index) -> None:
        display_text = str(index.data(Qt.DisplayRole) or "")
        if not self.search or not self.highlight_spans(display_text):
            super().paint(painter, option, index)
            return

        view_option = QStyleOptionViewItem(option)
        self.initStyleOption(view_option, index)
        style = (
            view_option.widget.style()
            if view_option.widget is not None
            else QApplication.style()
        )
        text = view_option.text
        text_rect = style.subElementRect(
            QStyle.SE_ItemViewItemText,
            view_option,
            view_option.widget,
        )
        view_option.text = ""
        style.drawControl(
            QStyle.CE_ItemViewItem,
            view_option,
            painter,
            view_option.widget,
        )

        visible_text = view_option.fontMetrics.elidedText(
            text,
            view_option.textElideMode,
            text_rect.width(),
        )
        spans = self.highlight_spans(visible_text)

        selected = bool(view_option.state & QStyle.State_Selected)
        document = QTextDocument()
        document.setDefaultFont(view_option.font)
        document.setDocumentMargin(0)
        document.setPlainText(visible_text)
        document.setTextWidth(text_rect.width())

        base_format = QTextCharFormat()
        base_format.setForeground(
            view_option.palette.color(
                QPalette.HighlightedText if selected else QPalette.Text
            )
        )
        cursor = QTextCursor(document)
        cursor.select(QTextCursor.Document)
        cursor.mergeCharFormat(base_format)
        for start, length in spans:
            match_format = QTextCharFormat()
            match_format.setBackground(QColor("#ffd54f"))
            match_format.setForeground(QColor("#1f2328"))
            cursor.setPosition(start)
            cursor.setPosition(start + length, QTextCursor.KeepAnchor)
            cursor.mergeCharFormat(match_format)

        y = text_rect.y() + (text_rect.height() - document.size().height()) / 2
        painter.save()
        painter.setClipRect(text_rect)
        painter.translate(text_rect.x(), y)
        document.drawContents(
            painter,
            QRectF(0, 0, text_rect.width(), text_rect.height()),
        )
        painter.restore()
