"""Width-aware layout for the small groups of controls above a chart."""
from PySide6.QtCore import QObject, QRect, QRectF, QSize, Qt, QVariantAnimation
from PySide6.QtGui import QPainter, QPen
from PySide6.QtWidgets import QGroupBox, QLayout, QSizePolicy, QVBoxLayout, QWidget

from badata_ui.motion import animation_duration, motion_policy
from badata_ui.theme import chart_orange
from badata.i18n.i18n import tr


class ChartToolFlow(QLayout):
    """Wrap whole controls without recreating them or changing tab order."""

    def __init__(self, parent=None, *, gap=6):
        super().__init__(parent)
        self.setContentsMargins(0, 0, 0, 0)
        self.setSpacing(gap)
        self._items = []

    def addItem(self, item):
        self._items.append(item)
        self.invalidate()

    def count(self):
        return len(self._items)

    def itemAt(self, index):
        return self._items[index] if 0 <= index < self.count() else None

    def takeAt(self, index):
        if 0 <= index < self.count():
            item = self._items.pop(index)
            self.invalidate()
            return item
        return None

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return self._place(QRect(0, 0, width, 0), apply=False)

    def minimumSize(self):
        size = QSize(0, 0)
        for item in self._items:
            if not item.isEmpty():
                size = size.expandedTo(item.minimumSize())
        margins = self.contentsMargins()
        return size + QSize(margins.left() + margins.right(), margins.top() + margins.bottom())

    def sizeHint(self):
        sizes = [item.sizeHint() for item in self._items if not item.isEmpty()]
        width = sum(size.width() for size in sizes) + self.spacing() * max(0, len(sizes) - 1)
        return QSize(width, self.heightForWidth(width)).expandedTo(self.minimumSize())

    def setGeometry(self, rect):
        super().setGeometry(rect)
        self._place(rect, apply=True)

    def _place(self, rect, *, apply):
        margins = self.contentsMargins()
        width = max(0, rect.width() - margins.left() - margins.right())
        left = rect.x() + margins.left()
        y = rect.y() + margins.top()
        x = line_height = 0
        gap = self.spacing()
        rtl = self.parentWidget() is not None and self.parentWidget().layoutDirection() == Qt.RightToLeft
        for item in self._items:
            if item.isEmpty():
                continue
            hint = item.sizeHint().expandedTo(item.minimumSize())
            w = min(width, hint.width())
            if x and x + w > width:
                x = 0
                y += line_height + gap
                line_height = 0
            h = item.heightForWidth(w) if item.hasHeightForWidth() else hint.height()
            if h < 0:
                h = hint.height()
            if apply:
                item.setGeometry(QRect(left + (width - x - w if rtl else x), y, w, h))
            line_height = max(line_height, h)
            x += w + gap
        return y + line_height - rect.y() + margins.bottom()


def chart_tool_row(parent=None):
    """Return a height-for-width row and its control layout."""
    widget = QWidget(parent)
    policy = QSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)
    policy.setHeightForWidth(True)
    widget.setSizePolicy(policy)
    return widget, ChartToolFlow(widget)


class ChartAccent(QObject):
    """One local outline at a time; repeat inputs restart, never enqueue."""
    def __init__(self, widget):
        super().__init__(widget)
        self.widget = widget
        self.opacity = 0.0
        self.animation = QVariantAnimation(self)
        self.animation.setStartValue(1.0)
        self.animation.setEndValue(0.0)
        self.animation.valueChanged.connect(self._opacity_changed)
        motion_policy.changed.connect(self.stop)

    def _opacity_changed(self, opacity):
        self.opacity = opacity
        self.widget.update()

    def stop(self, *_):
        self.animation.stop()
        self._opacity_changed(0.0)

    def flash(self):
        self.stop()
        duration = animation_duration(self.widget, 240)
        if duration and self.widget.isVisible():
            self.animation.setDuration(duration)
            self._opacity_changed(1.0)
            self.animation.start()

    def draw(self, painter, rect):
        if self.opacity <= 0 or rect.isEmpty():
            return
        painter.save()
        painter.setOpacity(painter.opacity() * self.opacity)
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(chart_orange(), 2))
        painter.drawRect(QRectF(rect).adjusted(1, 1, -1, -1))
        painter.restore()


class ChartParameterGroup(QGroupBox):
    """A wrapping group that announces the scope of its chart controls."""
    IMPACTS = {
        'calculation': ('改变计算', '曲线与读数会按新参数重新计算。'),
        'display': ('只改变显示', '调整坐标范围或呈现方式，不改计算参数。'),
    }

    def __init__(self, kind, parent=None):
        title, description = self.IMPACTS[kind]
        super().__init__(tr(title), parent)
        self.kind = kind
        self.setToolTip(tr(description))
        self.setAccessibleDescription(tr(description))
        layout = QVBoxLayout(self)
        controls, self.flow = chart_tool_row(self)
        layout.addWidget(controls)
        self._accent = ChartAccent(self)

    def notify_changed(self):
        self._accent.flash()

    def paintEvent(self, event):
        super().paintEvent(event)
        if hasattr(self, '_accent'):
            with QPainter(self) as painter:
                self._accent.draw(painter, self.rect())
