"""A comparison matrix with a frozen leading column and one Qt item model."""

import csv
from io import StringIO

from PySide6.QtCore import QCoreApplication, QEvent, QPointF, QRect, Qt
from PySide6.QtGui import QColor, QHelpEvent, QKeySequence, QMouseEvent, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QStyle, QStyleOptionViewItem, QTableWidget, QWidget,
)


class _FrozenHeader(QWidget):
    """Use the installed header's own section painter, model and style."""

    def __init__(self, header):
        super().__init__(header.viewport())
        self._header = header
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.hide()

    def paintEvent(self, event):
        painter = QPainter(self)
        rect = QRect(self.rect())
        # A clipped pinned section still has its actual width for alignment and elision.
        rect.setWidth(self._header.sectionSize(0))
        if self.layoutDirection() == Qt.LayoutDirection.RightToLeft:
            rect.moveRight(self.width() - 1)
        self._header.paintSection(painter, rect, 0)


class CopyableTable(QTableWidget):
    """A table that copies its visible cell selection as TSV."""

    def keyPressEvent(self, event):
        if event.matches(QKeySequence.StandardKey.Copy) and self.copy_selection():
            event.accept()
            return
        super().keyPressEvent(event)

    def copy_selection(self):
        """Copy the visible portion of the selection as TSV, without headers."""
        indexes = self.selectedIndexes()  # Qt excludes hidden rows and columns.
        if not indexes:
            return False
        vertical = self.verticalHeader()
        horizontal = self.horizontalHeader()
        cells = {}
        for index in indexes:
            value = index.data(Qt.ItemDataRole.DisplayRole)
            cells[vertical.visualIndex(index.row()), horizontal.visualIndex(index.column())] = (
                str(value) if value is not None else ""
            )
        rows, columns = zip(*cells)
        visible_columns = [col for col in range(min(columns), max(columns) + 1)
                           if not horizontal.isSectionHidden(horizontal.logicalIndex(col))]
        output = StringIO()
        writer = csv.writer(output, dialect="excel-tab", lineterminator="\r\n")
        for row in range(min(rows), max(rows) + 1):
            if not vertical.isSectionHidden(vertical.logicalIndex(row)):
                writer.writerow(cells.get((row, col), "") for col in visible_columns)
        QApplication.clipboard().setText(output.getvalue().removesuffix("\r\n"))
        return True


class FrozenCompareTable(CopyableTable):
    """A read-only comparison table with a visually pinned logical column zero.

    Install the header and populate/configure the table before calling
    :meth:`enable_frozen_column`. Cell painting uses the original table viewport,
    delegate, model and selection model. The unscrolled view is entirely native.
    Use non-movable columns and ordinary read-only cells, not spans, editors or
    cell widgets in column zero.
    """

    def __init__(self, rows, cols):
        super().__init__(rows, cols)
        self._frozen_header = None
        self._forwarding_header_mouse = False
        self._header_press_pinned = None

    def enable_frozen_column(self):
        """Pin column zero after the final horizontal header has been installed."""
        if self._frozen_header is not None:
            return
        header = self.horizontalHeader()
        self._frozen_header = _FrozenHeader(header)
        header.viewport().installEventFilter(self)
        self.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        header.geometriesChanged.connect(self._refresh_frozen)
        header.sectionResized.connect(self._refresh_frozen)
        header.sectionMoved.connect(self._refresh_frozen)
        header.sectionCountChanged.connect(self._refresh_frozen)
        header.sortIndicatorChanged.connect(self._refresh_frozen)
        self.model().headerDataChanged.connect(self._refresh_frozen)
        self._refresh_frozen()

    def _pinned_rect(self, width, height):
        if self._frozen_header is None or not self.columnCount() or self.isColumnHidden(0):
            return QRect()
        section_width = self.columnWidth(0)
        rtl = self.isRightToLeft()
        leading_x = width - section_width if rtl else 0
        native_x = super().columnViewportPosition(0)
        if (rtl and native_x <= leading_x) or (not rtl and native_x >= leading_x):
            return QRect()
        return QRect(leading_x, 0, section_width, height)

    def _pinned_body_rect(self):
        viewport = self.viewport()
        return self._pinned_rect(viewport.width(), viewport.height())

    def _refresh_frozen(self, *_):
        self.viewport().update()
        overlay = self._frozen_header
        if overlay is None:
            return
        viewport = self.horizontalHeader().viewport()
        rect = self._pinned_rect(viewport.width(), viewport.height()).intersected(viewport.rect())
        overlay.setVisible(not rect.isEmpty())
        if not rect.isEmpty():
            overlay.setGeometry(rect)
            overlay.raise_()
            overlay.update()

    def eventFilter(self, watched, event):
        if self._frozen_header is not None and watched is self._frozen_header.parentWidget():
            kind = event.type()
            if kind == QEvent.Type.Resize:
                self._refresh_frozen()
            elif kind == QEvent.Type.ToolTip:
                rect = self._pinned_rect(watched.width(), watched.height())
                if rect.intersected(watched.rect()).contains(event.pos()):
                    # QHeaderView's usual help event looks up its native (scrolled) section.
                    pos = event.pos()
                    pos.setX(pos.x() + super().columnViewportPosition(0) - rect.x())
                    self.horizontalHeader().viewportEvent(QHelpEvent(kind, pos, event.globalPos()))
                    return True
            elif not self._forwarding_header_mouse and kind in (
                QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease,
                QEvent.Type.MouseButtonDblClick, QEvent.Type.MouseMove,
            ):
                # Keep click, selection, sort and first-section resize gestures on
                # the native header. ContextMenu events stay in displayed coords.
                rect = self._pinned_rect(watched.width(), watched.height())
                pinned = rect.intersected(watched.rect()).contains(event.position().toPoint())
                if kind in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick):
                    if event.button() == Qt.MouseButton.LeftButton:
                        self._header_press_pinned = pinned
                elif self._header_press_pinned is not None:
                    pinned = self._header_press_pinned
                    if kind == QEvent.Type.MouseButtonRelease and event.button() == Qt.MouseButton.LeftButton:
                        self._header_press_pinned = None
                if pinned and not rect.isEmpty():
                    position = event.position() + QPointF(super().columnViewportPosition(0) - rect.x(), 0)
                    forwarded = QMouseEvent(
                        kind, position, event.scenePosition(), event.globalPosition(),
                        event.button(), event.buttons(), event.modifiers(), event.pointingDevice(),
                    )
                    self._forwarding_header_mouse = True
                    try:
                        QCoreApplication.sendEvent(watched, forwarded)
                    finally:
                        self._forwarding_header_mouse = False
                    self._frozen_header.update()
                    return True
        return super().eventFilter(watched, event)

    def header_column_at(self, pos):
        """Return the logical column at a displayed horizontal-header viewport point."""
        viewport = self.horizontalHeader().viewport()
        if self._pinned_rect(viewport.width(), viewport.height()).intersected(viewport.rect()).contains(pos):
            return 0
        return self.horizontalHeader().logicalIndexAt(pos)

    def columnAt(self, x):
        rect = self._pinned_body_rect()
        if 0 <= x < self.viewport().width() and rect.left() <= x <= rect.right():
            return 0
        return super().columnAt(x)

    def indexAt(self, point):
        if self.columnAt(point.x()) == 0 and self._pinned_body_rect().contains(point):
            return self.model().index(self.rowAt(point.y()), 0, self.rootIndex())
        return super().indexAt(point)

    def visualRect(self, index):
        rect = super().visualRect(index)
        if index.column() == 0 and not rect.isEmpty():
            pinned = self._pinned_body_rect()
            if not pinned.isEmpty():
                rect.moveLeft(pinned.x())
        return rect

    def scrollContentsBy(self, dx, dy):
        super().scrollContentsBy(dx, dy)
        if dx and self._frozen_header is not None:
            # Qt otherwise blits the old pixels along with the scrolling cells.
            self._refresh_frozen()

    def scrollTo(self, index, hint=QAbstractItemView.ScrollHint.EnsureVisible):
        bar = self.horizontalScrollBar()
        value = bar.value()
        super().scrollTo(index, hint)
        if self._frozen_header is None or not index.isValid() or self.isColumnHidden(0):
            return
        if index.column() == 0:
            # The frozen cell is already horizontally visible, even when the
            # native scrolling section is outside the viewport.
            bar.setValue(value)
        elif not self.isColumnHidden(index.column()):
            rtl = self.isRightToLeft()
            viewport_width = self.viewport().width()
            start = super().columnViewportPosition(index.column())
            margin = self.columnWidth(0)
            if rtl:
                start = viewport_width - (start + self.columnWidth(index.column()))
            if start < margin < viewport_width:
                bar.setValue(bar.value() - (margin - start))

    def selectionChanged(self, selected, deselected):
        super().selectionChanged(selected, deselected)
        self._update_pinned_body()

    def currentChanged(self, current, previous):
        super().currentChanged(current, previous)
        self._update_pinned_body()

    def dataChanged(self, top_left, bottom_right, roles=()):
        super().dataChanged(top_left, bottom_right, roles)
        if top_left.column() == 0:
            self._update_pinned_body()

    def _update_pinned_body(self):
        self.viewport().update(self._pinned_body_rect())

    def paintEvent(self, event):
        super().paintEvent(event)
        pinned = self._pinned_body_rect()
        dirty = pinned.intersected(event.rect())
        if not dirty.isEmpty():
            self._paint_frozen_cells(event, pinned, dirty)
        index = self.currentIndex()
        if self.hasFocus() and index.isValid():
            rect = self.visualRect(index).intersected(self.viewport().rect())
            if index.column() != 0 and not pinned.isNull():
                if self.isRightToLeft():
                    rect.setRight(min(rect.right(), pinned.left() - 1))
                else:
                    rect.setLeft(max(rect.left(), pinned.right() + 1))
            if rect.width() >= 4 and rect.height() >= 4:
                painter = QPainter(self.viewport())
                painter.setPen(QPen(self.palette().highlight().color(), 2))
                painter.drawRect(rect.adjusted(1, 1, -2, -2))

    def _paint_frozen_cells(self, event, pinned, dirty):
        painter = QPainter(self.viewport())
        painter.setClipRegion(event.region())
        painter.setClipRect(pinned, Qt.ClipOperation.IntersectClip)
        option = QStyleOptionViewItem()
        self.initViewItemOption(option)
        palette = option.palette
        painter.fillRect(dirty, palette.base())
        selection = self.selectionModel()
        header = self.verticalHeader()
        row_visual = header.visualIndexAt(dirty.top())
        if row_visual < 0:
            return
        grid = int(self.showGrid())
        rtl = self.isRightToLeft()
        alternating = self.alternatingRowColors()
        odd_row = bool(row_visual % 2)
        if alternating and header.hiddenSectionCount():
            odd_row = bool(sum(not header.isSectionHidden(header.logicalIndex(i))
                               for i in range(row_visual)) % 2)
        if grid:
            color = self.style().styleHint(QStyle.StyleHint.SH_Table_GridLineColor, option, self)
            # Qt returns a signed QRgb through styleHint().
            painter.setPen(QPen(QColor.fromRgba(color & 0xFFFFFFFF), 0, self.gridStyle()))
        base_state = option.state
        base_features = option.features
        while row_visual < header.count():
            row = header.logicalIndex(row_visual)
            row_visual += 1
            height = self.rowHeight(row)
            if not height:
                continue
            y = self.rowViewportPosition(row)
            if y > dirty.bottom():
                break
            index = self.model().index(row, 0, self.rootIndex())
            option.rect = QRect(pinned.x() + (grid if rtl else 0), y, pinned.width() - grid, height - grid)
            option.state = base_state & ~QStyle.StateFlag.State_HasFocus
            if selection.isSelected(index):
                option.state |= QStyle.StateFlag.State_Selected
            if self.hasFocus() and index == selection.currentIndex():
                option.state |= QStyle.StateFlag.State_HasFocus
            if not index.flags() & Qt.ItemFlag.ItemIsEnabled:
                option.state &= ~QStyle.StateFlag.State_Enabled
            option.features = base_features
            if alternating and odd_row:
                option.features |= QStyleOptionViewItem.ViewItemFeature.Alternate
            odd_row = not odd_row
            self.style().drawPrimitive(QStyle.PrimitiveElement.PE_PanelItemViewRow, option, painter, self)
            self.itemDelegateForIndex(index).paint(painter, option, index)
            if grid:
                y += height - 1
                painter.drawLine(pinned.left(), y, pinned.right(), y)
        if grid:
            x = pinned.left() if rtl else pinned.right()
            painter.drawLine(x, dirty.top(), x, dirty.bottom())
