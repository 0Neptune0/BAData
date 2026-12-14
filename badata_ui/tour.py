"""Shared spotlight guide for the browser, comparison and battle windows."""
from PySide6.QtCore import QEvent, QRect, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QApplication, QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from badata_ui.motion import FadeIn
from badata.i18n.i18n import tr


class TourOverlay(QWidget):
    """Highlight controls without allowing the tour to activate them."""

    finished = Signal()

    def __init__(self, parent, steps):
        super().__init__(parent)
        self._steps = list(steps)
        self._index = 0
        self._hole = QRect()
        self._running = False
        self._previous_focus = None
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.setAcceptDrops(True)
        self._refresh_timer = QTimer(self, singleShot=True)
        self._refresh_timer.timeout.connect(self.refresh)

        self.callout = QFrame(self)
        self.callout.setObjectName("TourCallout")
        self.callout.setStyleSheet(
            "QFrame#TourCallout { background-color: #11181C; border: 1px solid #27D7C4;"
            " border-radius: 6px; }"
            "QFrame#TourCallout QLabel { border: none; background: transparent; }"
        )
        callout_layout = QVBoxLayout(self.callout)
        callout_layout.setContentsMargins(14, 10, 14, 10)
        callout_layout.setSpacing(6)
        self.progress_label = QLabel()
        self.progress_label.setStyleSheet("color: #A6C3C0;")
        callout_layout.addWidget(self.progress_label)
        self.title_label = QLabel()
        self.title_label.setWordWrap(True)
        self.title_label.setStyleSheet("color: #F2A900; font-weight: bold; font-size: 13px;")
        callout_layout.addWidget(self.title_label)
        self.text_label = QLabel()
        self.text_label.setWordWrap(True)
        self.text_label.setStyleSheet("color: #E8E1D2;")
        callout_layout.addWidget(self.text_label)
        buttons = QHBoxLayout()
        buttons.addStretch()
        self.skip_btn = QPushButton(tr("退出引导"))
        self.skip_btn.clicked.connect(self.finish)
        self.prev_btn = QPushButton(tr("上一步"))
        self.prev_btn.clicked.connect(self._go_prev)
        self.next_btn = QPushButton(tr("下一步"))
        self.next_btn.clicked.connect(self._go_next)
        for button in (self.skip_btn, self.prev_btn, self.next_btn):
            button.setAutoDefault(False)
            button.installEventFilter(self)
            buttons.addWidget(button)
        callout_layout.addLayout(buttons)
        self._motion = FadeIn(self.callout)

    def start(self):
        if self._running or not self.parentWidget().isVisible():
            return
        self._running = True
        self.parentWidget().installEventFilter(self)
        if not self._steps:
            self.finish()
            return
        self._previous_focus = QApplication.focusWidget()
        self.setGeometry(self.parentWidget().rect())
        self.show()
        self.raise_()
        self.next_btn.setFocus()
        self._show_step(0)

    def finish(self):
        if not self._running:
            return
        self._running = False
        self.parentWidget().removeEventFilter(self)
        self._refresh_timer.stop()
        self._motion.stop()
        self.hide()
        try:
            focus = self._previous_focus
            if focus is not None and focus.window() is self.window() and focus.isVisible() and focus.isEnabled():
                focus.setFocus()
        except RuntimeError:  # A prepare callback can replace the previously focused widget.
            pass
        self._previous_focus = None
        self.finished.emit()

    def _go_prev(self):
        if self._index > 0:
            self._show_step(self._index - 1)

    def _go_next(self):
        if self._index + 1 == len(self._steps):
            self.finish()
        else:
            self._show_step(self._index + 1)

    def _show_step(self, index):
        self._index = index
        step = self._steps[index]
        prepare = step.get("prepare")
        if prepare is not None:
            prepare()
        self.progress_label.setText(tr("第 {step} / {total} 步").format(step=index + 1, total=len(self._steps)))
        self.title_label.setText(step["title"])
        self.text_label.setText(step["text"])
        if index == 0 and self.prev_btn.hasFocus():
            self.next_btn.setFocus()
        self.prev_btn.setVisible(index > 0)
        self.next_btn.setText(tr("完成引导") if index == len(self._steps) - 1 else tr("下一步"))
        layout = self.parentWidget().layout()
        if layout is not None:
            layout.activate()
        self.refresh()
        self._refresh_timer.start(0)
        self._motion.start()

    def refresh(self):
        if not self._running or not self.isVisible():
            return
        self.setGeometry(self.parentWidget().rect())
        target = self._steps[self._index].get("target")
        self._hole = self._widget_rect(target() if target is not None else None)
        self._layout_callout()
        self.update()

    def _widget_rect(self, widget):
        parent = self.parentWidget()
        if widget is None or not widget.isVisible() or not parent.isAncestorOf(widget):
            return QRect()
        rect = self.rect()
        # Clip against intermediate containers, including scroll viewports. Do not
        # use visibleRegion: the guide itself covers the target as a sibling.
        while widget is not parent:
            origin = self.mapFromGlobal(widget.mapToGlobal(widget.rect().topLeft()))
            rect = rect.intersected(QRect(origin, widget.size()))
            widget = widget.parentWidget()
        return rect.adjusted(-6, -6, 6, 6).intersected(self.rect()) if not rect.isEmpty() else QRect()

    def _layout_callout(self):
        self.callout.setFixedWidth(max(1, min(420, self.width() - 20)))
        self.callout.adjustSize()
        ch, cw = self.callout.height(), self.callout.width()
        x, y = (self.width() - cw) // 2, (self.height() - ch) // 2
        if not self._hole.isEmpty():
            hole = self._hole
            if hole.bottom() + 12 + ch <= self.height() - 10:
                x, y = hole.center().x() - cw // 2, hole.bottom() + 12
            elif hole.top() - ch - 12 >= 10:
                x, y = hole.center().x() - cw // 2, hole.top() - ch - 12
            elif hole.right() + 12 + cw <= self.width() - 10:
                x, y = hole.right() + 12, hole.center().y() - ch // 2
            elif hole.left() - cw - 12 >= 10:
                x, y = hole.left() - cw - 12, hole.center().y() - ch // 2
            else:
                x = 10 if hole.center().x() > self.width() // 2 else self.width() - cw - 10
                y = 10 if hole.center().y() > self.height() // 2 else self.height() - ch - 10
        self.callout.move(max(10, min(self.width() - cw - 10, x)), max(10, min(self.height() - ch - 10, y)))

    def eventFilter(self, watched, event):
        if self._running and watched is self.parentWidget():
            if event.type() in (QEvent.Type.Resize, QEvent.Type.LayoutRequest, QEvent.Type.Show):
                self._refresh_timer.start(0)
        elif event.type() == QEvent.Type.KeyPress and self._handle_key(event):
            return True
        return super().eventFilter(watched, event)

    def keyPressEvent(self, event):
        if not self._handle_key(event):
            super().keyPressEvent(event)

    def _handle_key(self, event):
        if not self._running:
            return False
        if event.key() == Qt.Key.Key_Escape:
            self.finish()
        elif event.key() in (Qt.Key.Key_Right, Qt.Key.Key_Down):
            self._go_next()
        elif event.key() in (Qt.Key.Key_Left, Qt.Key.Key_Up):
            self._go_prev()
        elif event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            focused = QApplication.focusWidget()
            (focused if focused in (self.skip_btn, self.prev_btn, self.next_btn) else self.next_btn).click()
        else:
            return False
        event.accept()
        return True

    def focusNextPrevChild(self, next):
        buttons = [btn for btn in (self.skip_btn, self.prev_btn, self.next_btn) if btn.isVisible()]
        focused = QApplication.focusWidget()
        index = buttons.index(focused) if focused in buttons else (-1 if next else 0)
        if buttons:
            buttons[(index + (1 if next else -1)) % len(buttons)].setFocus()
        return True

    def mousePressEvent(self, event):
        event.accept()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(6, 10, 12, 165))
        hole = self._hole
        if hole.isEmpty():
            painter.drawRect(self.rect())
            return
        w, h = self.width(), self.height()
        painter.drawRect(QRect(0, 0, w, hole.top()))
        painter.drawRect(QRect(0, hole.bottom() + 1, w, h - hole.bottom() - 1))
        painter.drawRect(QRect(0, hole.top(), hole.left(), hole.height()))
        painter.drawRect(QRect(hole.right() + 1, hole.top(), w - hole.right() - 1, hole.height()))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor("#27D7C4"), 2))
        painter.drawRoundedRect(hole, 8, 8)
