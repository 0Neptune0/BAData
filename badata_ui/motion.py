"""Short, local transitions that never delay user interaction."""
from PySide6.QtCore import QEvent, QEasingCurve, QObject, QPropertyAnimation, Signal
from PySide6.QtWidgets import QGraphicsOpacityEffect, QStyle


class MotionPolicy(QObject):
    changed = Signal(str)

    def __init__(self):
        super().__init__()
        self.mode = 'system'

    def set_mode(self, mode):
        if mode != self.mode:
            self.mode = mode
            self.changed.emit(mode)


motion_policy = MotionPolicy()


def animation_duration(widget, maximum, *, spatial=False):
    mode = motion_policy.mode
    if not widget.isVisible() or mode == 'off' or (spatial and mode == 'reduced'):
        return 0
    style = widget.style()
    if not style.styleHint(QStyle.StyleHint.SH_Widget_Animate, None, widget):
        return 0
    if mode == 'reduced':
        maximum = min(100, maximum)
    return max(0, min(maximum, style.styleHint(QStyle.StyleHint.SH_Widget_Animation_Duration, None, widget)))


class FadeIn(QObject):
    """Fade a small widget in, releasing the graphics effect when idle."""

    def __init__(self, widget):
        super().__init__(widget)
        self._widget = widget
        self._effect = None
        self._animation = QPropertyAnimation(self)
        self._animation.setPropertyName(b"opacity")
        self._animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._animation.setStartValue(0.45)
        self._animation.setEndValue(1.0)
        self._animation.finished.connect(self.stop)
        motion_policy.changed.connect(self._policy_changed)
        widget.installEventFilter(self)

    def _policy_changed(self, _mode):
        self.stop()

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.Hide:
            self.stop()
        return False

    def start(self):
        self.stop()
        widget = self._widget
        duration = animation_duration(widget, 160)
        if duration <= 0 or widget.graphicsEffect() is not None:
            return
        self._effect = QGraphicsOpacityEffect(widget)
        self._effect.setOpacity(0.45)
        widget.setGraphicsEffect(self._effect)
        self._animation.setTargetObject(self._effect)
        self._animation.setDuration(min(160, duration))
        self._animation.start()

    def stop(self):
        self._animation.stop()
        self._animation.setTargetObject(None)
        if self._effect is not None:
            if self._widget.graphicsEffect() is self._effect:
                self._widget.setGraphicsEffect(None)
            self._effect = None
