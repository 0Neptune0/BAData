from PySide6.QtCore import QPointF, QRect, Qt, Signal
from PySide6.QtGui import QColor, QCursor, QDrag, QPainter, QPixmap
from PySide6.QtWidgets import QAbstractItemView, QApplication, QFrame, QHBoxLayout, QLabel, QListWidget
from badata.i18n.i18n import tr
from badata_ui.item_drop import build_item_mime
from badata_ui.record_artwork import RecordArtwork


def make_item_drag_pixmap(metrics_source, text, icon=None):
    """用条目文本生成一个轻量拖拽缩略图（metrics_source 提供字体度量）。"""
    metrics = metrics_source.fontMetrics()
    has_art = icon is not None and not icon.isNull()
    inset = 52 if has_art else 8
    width = min(360, max(60, metrics.horizontalAdvance(text) + inset + 14))
    height = max(metrics.height() + 12, 30 if has_art else 0)
    pixmap = QPixmap(width, height)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setBrush(QColor(37, 52, 45, 235))
    painter.setPen(QColor("#F2A900"))
    painter.drawRect(0, 0, width - 1, height - 1)
    painter.setPen(QColor("#F4E9D0"))
    if has_art:
        icon.paint(painter, QRect(6, 0, 42, height), Qt.AlignCenter)
    painter.drawText(pixmap.rect().adjusted(inset, 0, -8, 0),
                     Qt.AlignVCenter | Qt.AlignLeft, metrics.elidedText(text, Qt.ElideRight, width - inset - 8))
    painter.end()
    return pixmap


def start_item_drag(source_widget, data_key, item_id, text, option_ids=None, *, icon=None):
    """从任意控件发起一次条目拖拽；返回 QDrag 的执行结果。"""
    if item_id is None:
        return Qt.IgnoreAction
    mime = build_item_mime(data_key, item_id, text, option_ids)
    drag = QDrag(source_widget)
    drag.setMimeData(mime)
    pixmap = make_item_drag_pixmap(source_widget, text or f"ID:{item_id}", icon)
    drag.setPixmap(pixmap)
    if not pixmap.isNull():
        drag.setHotSpot(QPointF(12, pixmap.height() / 2).toPoint())
    return drag.exec(Qt.CopyAction, Qt.CopyAction)


class DraggableItemList(QListWidget):
    """支持把条目拖出为独立页面的列表控件。

    - 拖到对比页的投放区会被对方接收（返回 CopyAction），不触发拖出。
    - 拖到任何窗口之外并松手（返回 IgnoreAction），发出 item_dragged_out，
      由浏览组件把该条目打开成一个独立页面窗口。
    """

    item_dragged_out = Signal(int, object)  # (item_id, 全局坐标 QPoint)

    def __init__(self, data_key, parent=None):
        super().__init__(parent)
        self.data_key = data_key
        self.setDragEnabled(True)
        self.setDragDropMode(QAbstractItemView.DragOnly)
        self.setDefaultDropAction(Qt.CopyAction)

    def paintEvent(self, event):
        super().paintEvent(event)
        items = self.selectedItems()
        if len(items) < 2 and not self.property('hasHiddenSelection'):
            return
        painter = QPainter(self.viewport())
        painter.setPen(self.palette().highlightedText().color())
        width = self.fontMetrics().horizontalAdvance('✓') + 8
        for item in items:
            rect = self.visualItemRect(item)
            if rect.intersects(event.rect()):
                rect.setLeft(rect.right() - width)
                painter.drawText(rect, Qt.AlignCenter, '✓')

    def startDrag(self, supportedActions):
        item = self.currentItem()
        if item is None:
            return
        item_id = item.data(Qt.UserRole)
        if item_id is None:
            return
        result = start_item_drag(self, self.data_key, item_id, item.text(), icon=item.icon())
        if result == Qt.IgnoreAction:
            self.item_dragged_out.emit(int(item_id), QCursor.pos())


class ItemDragHandle(QFrame):
    """独立页面顶部的拖拽把手。

    按住并拖动即可把该窗口承载的条目拖到对比页的投放区加入对比；
    拖到别处松手不做任何处理（不会重复生成独立页面）。
    """

    def __init__(self, data_key, record, parent=None, options_provider=None):
        super().__init__(parent)
        self.data_key = data_key
        self.record = record
        self.options_provider = options_provider
        self._press_pos = None
        self.setCursor(Qt.OpenHandCursor)
        self.setToolTip(tr("拖到对比页加入对比"))
        self.setStyleSheet(
            "QFrame { background-color: #172126; border: 1px dashed #52636B; "
            "border-radius: 3px; } "
            "QFrame QLabel { border: none; }"
        )
        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 4, 8, 4)
        layout.setSpacing(8)
        grip = QLabel("≡")
        grip.setStyleSheet("color: #27D7C4; font-weight: bold; border: none;")
        layout.addWidget(grip)
        self._artwork = RecordArtwork(max_size=(42, 22))
        layout.addWidget(self._artwork)
        kind = {"Units": "unit", "Weapons": "weapon", "Ammunitions": "ammo"}.get(data_key)
        if kind is not None:
            self._artwork.set_record(kind, record)
        name_label = QLabel(self._item_text())
        name_label.setStyleSheet("color: #E8E1D2; font-weight: bold; border: none;")
        layout.addWidget(name_label)
        hint = QLabel(tr("拖到对比页加入对比"))
        hint.setStyleSheet("color: #87949A; border: none;")
        layout.addWidget(hint)
        layout.addStretch()

    def _item_text(self):
        return (self.record.get("Name") or self.record.get("HUDName")
                or f"ID:{self.record.get('Id')}")

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._press_pos = event.position().toPoint()
            self.setCursor(Qt.ClosedHandCursor)
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._press_pos is None:
            return
        moved = (event.position().toPoint() - self._press_pos).manhattanLength()
        if moved < QApplication.startDragDistance():
            return
        self._press_pos = None
        self.setCursor(Qt.OpenHandCursor)
        from PySide6.QtGui import QIcon

        start_item_drag(self, self.data_key, self.record.get("Id"), self._item_text(),
                        self._current_option_ids(), icon=QIcon(self._artwork.pixmap()))

    def _current_option_ids(self):
        if self.options_provider is None:
            return None
        try:
            options = self.options_provider()
        except RuntimeError:
            return None
        if options is None:
            return None
        return [o.get("Id") for o in options if o is not None]

    def mouseReleaseEvent(self, event):
        self._press_pos = None
        self.setCursor(Qt.OpenHandCursor)
        super().mouseReleaseEvent(event)
