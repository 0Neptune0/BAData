"""Local layout transitions; widget state always updates synchronously."""
from PySide6.QtCore import QEvent, QEasingCurve, QRectF, Qt, QVariantAnimation
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QScrollArea, QTabBar, QTabWidget, QWidget

from badata_ui.motion import animation_duration, motion_policy
from badata_ui.theme import is_light_theme


class RevealArea(QWidget):
    """Clip a naturally laid-out panel instead of squashing its controls."""

    def __init__(self, content):
        super().__init__()
        self.content = content
        content.setParent(self)
        content.show()
        self.expanded = True
        self._anchor = None
        self.animation = QVariantAnimation(self)
        self.animation.setEasingCurve(QEasingCurve.OutCubic)
        self.animation.valueChanged.connect(self._set_extent)
        self.animation.finished.connect(self._finish)
        motion_policy.changed.connect(self._finish)
        content.installEventFilter(self)

    def sizeHint(self):
        return self.content.sizeHint().expandedTo(self.content.minimumSizeHint())

    def minimumSizeHint(self):
        hint = self.content.minimumSizeHint()
        hint.setHeight(0)
        return hint

    def _natural_height(self):
        h = self.content.heightForWidth(self.width()) if self.content.hasHeightForWidth() else -1
        return max(self.sizeHint().height(), h, self.content.minimumHeight())

    def _set_extent(self, value):
        if self._anchor is not None:
            scroll, header = self._anchor
            viewport = scroll.viewport()
            y = header.mapTo(viewport, header.rect().topLeft()).y()
        self.setMaximumHeight(round(value))
        self.updateGeometry()
        if self._anchor is not None:
            page = scroll.widget()
            if page is not None and page.layout() is not None:
                page.layout().activate()
            bar = scroll.verticalScrollBar()
            bar.setValue(bar.value() + header.mapTo(viewport, header.rect().topLeft()).y() - y)

    def _finish(self, *_):
        self.animation.stop()
        self._anchor = None
        self.setMaximumHeight(16777215)
        self.content.setEnabled(True)
        self.setVisible(self.expanded)
        self._position_content()

    def set_expanded(self, expanded, focus_target):
        if expanded == self.expanded:
            return
        start = self.maximumHeight() if self.animation.state() == QVariantAnimation.Running else (
            self.height() if not self.isHidden() else 0)
        self.expanded = expanded
        self.animation.stop()
        focused = self.focusWidget()
        if not expanded and focused is not None and self.content.isAncestorOf(focused):
            focus_target.setFocus(Qt.OtherFocusReason)
        duration = animation_duration(self.parentWidget(), 170, spatial=True)
        end = self._natural_height() if expanded else 0
        if not duration or start == end:
            self._finish()
            return
        scroll = self.parentWidget()
        while scroll is not None and not isinstance(scroll, QScrollArea):
            scroll = scroll.parentWidget()
        header = focus_target.parentWidget()
        self._anchor = (scroll, header) if scroll is not None else None
        self.content.setEnabled(expanded)
        self._set_extent(start)
        self.show()
        self.animation.setDuration(max(65, round(duration * min(1, abs(end-start) / max(1, self._natural_height())))))
        self.animation.setStartValue(start)
        self.animation.setEndValue(end)
        self.animation.start()

    def _position_content(self):
        self.content.setGeometry(0, 0, self.width(), max(self.height(), self._natural_height()))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._position_content()

    def eventFilter(self, watched, event):
        if event.type() == QEvent.LayoutRequest:
            self._position_content()
            self.updateGeometry()
        return False

    def hideEvent(self, event):
        super().hideEvent(event)
        if self.animation.state() == QVariantAnimation.Running:
            self._finish()


class DossierTabBar(QTabBar):
    """Move only the indicator; native tab input and page switching stay immediate."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName('DossierTabBar')
        self.previous = -1
        self.indicator = None
        self.animation = QVariantAnimation(self)
        self.animation.setEasingCurve(QEasingCurve.OutCubic)
        self.animation.valueChanged.connect(self._set_indicator)
        self.currentChanged.connect(self._select)
        motion_policy.changed.connect(self._snap)

    def _target(self, index):
        return QRectF(self.tabRect(index).adjusted(4, 0, -4, 0))

    def _set_indicator(self, rect):
        self.indicator = rect
        self.update()

    def _snap(self, *_):
        self.animation.stop()
        self._set_indicator(None)

    def _select(self, index):
        previous, self.previous = self.previous, index
        duration = animation_duration(self, 130, spatial=True)
        if not duration or previous < 0 or index < 0 or abs(previous - index) != 1:
            self._snap()
            return
        start = self.indicator if self.animation.state() == QVariantAnimation.Running else self._target(previous)
        self.animation.stop()
        self.animation.setDuration(duration)
        self.animation.setStartValue(start)
        self.animation.setEndValue(self._target(index))
        self.animation.start()

    def paintEvent(self, event):
        super().paintEvent(event)
        index = self.currentIndex()
        if index >= 0:
            line = self.indicator if self.animation.state() == QVariantAnimation.Running else self._target(index)
            painter = QPainter(self)
            color = QColor('#975411' if is_light_theme() else '#F2A900')
            painter.fillRect(QRectF(line.x(), line.bottom() - 3, line.width(), 3), color)

    def resizeEvent(self, event):
        self._snap()
        super().resizeEvent(event)

    def hideEvent(self, event):
        self._snap()
        super().hideEvent(event)


class DossierTabs(QTabWidget):
    def __init__(self):
        super().__init__()
        self.setTabBar(DossierTabBar(self))
