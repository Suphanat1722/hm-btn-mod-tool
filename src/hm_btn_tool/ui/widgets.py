from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QColor, QPainter, QPixmap, QWheelEvent
from PySide6.QtWidgets import (
    QGraphicsPixmapItem,
    QGraphicsScene,
    QGraphicsTextItem,
    QGraphicsView,
)


class ImagePreview(QGraphicsView):
    def __init__(self) -> None:
        super().__init__()
        self.setScene(QGraphicsScene(self))
        self._item = QGraphicsPixmapItem()
        self.scene().addItem(self._item)
        self._placeholder = QGraphicsTextItem()
        self._placeholder.setDefaultTextColor(QColor("#666666"))
        self.scene().addItem(self._placeholder)
        self._fit_mode = True
        self.setDragMode(QGraphicsView.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.AnchorViewCenter)
        self.setRenderHint(QPainter.SmoothPixmapTransform, False)
        self.setBackgroundBrush(QBrush(self._checkerboard()))

    def _checkerboard(self) -> QPixmap:
        tile = QPixmap(24, 24)
        tile.fill(QColor("#d8d8d8"))
        painter = QPainter(tile)
        painter.fillRect(0, 0, 12, 12, QColor("#f0f0f0"))
        painter.fillRect(12, 12, 12, 12, QColor("#f0f0f0"))
        painter.end()
        return tile

    def set_png(self, data: bytes) -> bool:
        pixmap = QPixmap()
        if not pixmap.loadFromData(data, "PNG"):
            return False
        self._item.setPixmap(pixmap)
        self._placeholder.setVisible(False)
        self.scene().setSceneRect(self._item.boundingRect())
        self.fit_image()
        return True

    def clear_image(self) -> None:
        self._item.setPixmap(QPixmap())
        self._placeholder.setVisible(bool(self._placeholder.toPlainText()))
        self.scene().setSceneRect(0, 0, 360, 240)

    def set_placeholder(self, value: str) -> None:
        self._placeholder.setPlainText(value)
        self._placeholder.setPos(16, 16)
        self._placeholder.setVisible(self._item.pixmap().isNull())
        if self._item.pixmap().isNull():
            self.scene().setSceneRect(0, 0, 360, 240)

    def fit_image(self) -> None:
        if not self._item.pixmap().isNull():
            self.resetTransform()
            self.fitInView(self._item, Qt.KeepAspectRatio)
            self._fit_mode = True

    def actual_size(self) -> None:
        self.resetTransform()
        self._fit_mode = False

    def zoom_in(self) -> None:
        self._scale_limited(1.25)

    def zoom_out(self) -> None:
        self._scale_limited(0.8)

    def _scale_limited(self, factor: float) -> None:
        current = self.transform().m11()
        target = current * factor
        if 0.25 <= target <= 8.0:
            self.scale(factor, factor)
            self._fit_mode = False

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self._fit_mode and not self._item.pixmap().isNull():
            self.fit_image()

    def wheelEvent(self, event: QWheelEvent) -> None:
        if event.modifiers() & Qt.ControlModifier:
            self._scale_limited(1.25 if event.angleDelta().y() > 0 else 0.8)
            event.accept()
            return
        super().wheelEvent(event)
