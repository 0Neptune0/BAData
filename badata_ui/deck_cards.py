"""Graphical presentation of the editor's existing card rows and their selection."""
from PySide6.QtCore import QRect, QSize, Qt, Signal
from PySide6.QtGui import QColor, QPen
from PySide6.QtWidgets import QListView, QStyle, QStyledItemDelegate

from badata.i18n.i18n import get_language
from badata_ui.theme import orbit_colors


ART_SIZE = (166, 64)
SUMMARY = Qt.UserRole + 10


class _CardDelegate(QStyledItemDelegate):
    def sizeHint(self, option, index):
        line = option.fontMetrics.height()
        width = self.parent().viewport().width()
        columns = max(1, width // max(188, line * 10))
        return QSize(max(1, width // columns - 1), ART_SIZE[1] + line * 3 + 34)

    def paint(self, painter, option, index):
        painter.save()
        colors = orbit_colors()
        selected = bool(option.state & QStyle.State_Selected)
        hover = bool(option.state & QStyle.State_MouseOver)
        summary = index.data(SUMMARY)
        frame = option.rect.adjusted(3, 3, -4, -4)
        painter.setClipRect(frame)
        border = QColor(colors['key' if selected or hover else 'line'])
        painter.setPen(QPen(border, 2 if selected else 1, Qt.DashLine if summary is None else Qt.SolidLine))
        painter.setBrush(QColor(colors['selected' if selected else 'hover' if hover else 'sheet']))
        painter.drawRoundedRect(frame.adjusted(1, 1, -1, -1), 9, 9)
        painter.setPen(QColor(colors['key' if selected else 'ink']))
        inner = frame.adjusted(10, 9, -10, -9)
        if summary is None:
            painter.drawText(inner, Qt.AlignCenter, '+  ' + (index.data() or ''))
        else:
            height = option.fontMetrics.height()
            heading = QRect(inner.left(), inner.top(), inner.width(), height)
            name, count = index.data(), f'×{summary[1]}'
            painter.drawText(heading, Qt.AlignRight | Qt.AlignVCenter, count)
            font = painter.font()
            font.setBold(True)
            painter.setFont(font)
            room = heading.width() - painter.fontMetrics().horizontalAdvance(count) - 10
            painter.drawText(heading, Qt.AlignLeft | Qt.AlignVCenter,
                             painter.fontMetrics().elidedText(name, Qt.ElideRight, max(0, room)))
            painter.setFont(option.font)
            art = QRect(inner.left(), heading.bottom() + 4, inner.width(), ART_SIZE[1])
            icon = index.data(Qt.DecorationRole)
            if icon is not None and not icon.isNull():
                icon.paint(painter, art, Qt.AlignCenter)
            else:
                painter.drawText(art, Qt.AlignCenter, summary[0])
            painter.setPen(QColor(colors['soft']))
            footer = QRect(inner.left(), art.bottom() + 3, inner.width(), height)
            painter.drawText(footer, Qt.AlignLeft | Qt.AlignVCenter,
                             option.fontMetrics.elidedText(summary[2], Qt.ElideRight, footer.width()))
            footer.translate(0, height)
            painter.drawText(footer, Qt.AlignLeft | Qt.AlignVCenter, f'{summary[1]} / {summary[3]}')
            painter.setPen(QColor(colors['key']))
            painter.drawText(footer, Qt.AlignRight | Qt.AlignVCenter, f'{summary[4]} pt')
        painter.restore()


class DeckCards(QListView):
    moved = Signal(int, int)
    offered = Signal(int, int)

    def __init__(self, table, catalog):
        super().__init__()
        self.catalog = catalog
        self.setViewMode(QListView.IconMode)
        self.setResizeMode(QListView.Adjust)
        self.setMovement(QListView.Static)
        self.setMouseTracking(True)
        self.setModel(table.model())
        self.setModelColumn(0)
        self.setSelectionModel(table.selectionModel())
        self.setUniformItemSizes(True)
        self.setItemDelegate(_CardDelegate(self))
        self.setDragDropMode(QListView.DragDrop)
        self.setDefaultDropAction(Qt.CopyAction)
        catalog.setDragDropMode(QListView.DragOnly)
        catalog.setDefaultDropAction(Qt.CopyAction)
        self.retranslate_ui()

    def retranslate_ui(self):
        tip = ('Drag to reorder cards. Drop a unit on a card to preview a replacement or on empty space to add it.'
               if get_language() == 'en' else '拖动卡片排序。将右侧单位拖到卡片上预览替换，拖到空位添加。')
        self.setToolTip(tip)
        self.setAccessibleName(tip)
        self.viewport().update()

    def dragEnterEvent(self, event):
        if event.source() in (self, self.catalog) and event.source().currentIndex().isValid():
            event.setDropAction(Qt.CopyAction)
            event.accept()
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        self.dragEnterEvent(event)

    def dropEvent(self, event):
        self.dragEnterEvent(event)
        if not event.isAccepted():
            return
        source = event.source()
        target = self.indexAt(event.position().toPoint()).row()
        # The table is a projection. Mutate the draft once via the editor's undoable actions.
        signal = self.moved if source is self else self.offered
        signal.emit(source.currentIndex().row(), target)
