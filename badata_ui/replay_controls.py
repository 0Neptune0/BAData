"""Playback chrome for the offline replay dialog; the dialog owns playback state."""

from PySide6.QtCore import QEvent, QPoint, Qt, QTimer
from PySide6.QtGui import QColor, QCursor, QPainter, QPen, QShortcut
from PySide6.QtWidgets import (
    QAbstractButton, QAbstractItemView, QAbstractSpinBox, QApplication, QComboBox, QDialog,
    QGroupBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QListWidget, QPlainTextEdit,
    QPushButton, QSizePolicy, QSlider, QStyle, QStyleOptionSlider, QTabBar, QTableWidget,
    QTextEdit, QVBoxLayout, QWidget,
)

from badata.i18n.display_formats import replay_time
from badata.i18n.i18n import tr
from .replay_battle_strip import BattleStrip, _t
from .replay_sensor import ReplaySensorWidget


class ReplayTimelineSlider(QSlider):
    """Checkpoint marks and native slider geometry; commit policy stays with the dialog."""

    def __init__(self):
        super().__init__(Qt.Horizontal)
        self._mouse_offset = 0
        self._checkpoint_ratios = ()
        self._marker_duration = 0
        self._bookmark_times = ()
        self._selected_event_time = None
        self._scrub_tip = QLabel(self, Qt.WindowType.ToolTip | Qt.WindowType.WindowDoesNotAcceptFocus)
        self._scrub_tip.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self._scrub_tip.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._scrub_tip.setTextFormat(Qt.PlainText)
        self._scrub_tip.setMargin(5)
        self._scrub_tip.setProperty('orbit', 'strip')
        self.setMinimumHeight(self.sizeHint().height() + 18)

    def set_markers(self, checkpoints, _file_times, duration):
        self._marker_duration = duration
        self._checkpoint_ratios = tuple(t / duration for t in sorted(set(checkpoints))
                                        if duration > 0 and 0 <= t <= duration)
        self.update()

    def set_bookmark_markers(self, rows):
        times = tuple(sorted({time_ms for _, time_ms, _ in rows}))
        if times != self._bookmark_times:
            self._bookmark_times = times
            self.update()

    def set_selected_event(self, time_ms):
        if time_ms != self._selected_event_time:
            self._selected_event_time = time_ms
            self.update()

    def _geometry(self):
        option = QStyleOptionSlider()
        self.initStyleOption(option)
        style = self.style()
        groove = style.subControlRect(QStyle.CC_Slider, option, QStyle.SC_SliderGroove, self)
        handle = style.subControlRect(QStyle.CC_Slider, option, QStyle.SC_SliderHandle, self)
        return option, groove, handle

    def paintEvent(self, event):
        super().paintEvent(event)
        duration = self._marker_duration
        if duration <= 0:
            return
        option, groove, handle = self._geometry()
        span = max(0, groove.width() - handle.width())
        left = groove.x() + (handle.width() - 1) // 2
        y = min(self.height() - 8, max(groove.bottom(), handle.bottom()) + 1)

        def pixel(ratio):
            return left + round(span * (1 - ratio if option.upsideDown else ratio))

        painter = QPainter(self)
        painter.setPen(QPen(QColor('#558bc6'), 2))
        for x in {pixel(ratio) for ratio in self._checkpoint_ratios}:
            painter.drawLine(x, y, x, y + 3)
        painter.setPen(QPen(QColor('#b1803f'), 2))
        for x in {pixel(ms / duration) for ms in self._bookmark_times if 0 <= ms <= duration}:
            painter.drawLine(x - 1, y + 6, x + 1, y + 6)
        selected = self._selected_event_time
        if selected is not None and 0 <= selected <= duration:
            x = pixel(selected / duration)
            painter.setPen(QPen(QColor('#bb60ae'), 2))
            painter.drawLine(x - 2, y + 1, x + 2, y + 1)
            painter.drawLine(x, y + 1, x, y + 5)
        painter.end()

    def show_scrub_tooltip(self, text):
        _, _, handle = self._geometry()
        tip = self._scrub_tip
        tip.setText(text)
        tip.adjustSize()
        top = self.mapToGlobal(QPoint(handle.center().x(), handle.top()))
        bounds = self.screen().availableGeometry()
        x = min(max(bounds.left(), top.x() - tip.width() // 2), max(bounds.left(), bounds.right() - tip.width() + 1))
        y = max(bounds.top(), top.y() - tip.height() - 3)
        tip.move(x, y)
        tip.show()

    def hide_scrub_tooltip(self):
        self._scrub_tip.hide()

    def _move_scrub(self, x):
        option, groove, handle = self._geometry()
        span = groove.width() - handle.width()
        if span > 0:
            offset = x - self._mouse_offset - groove.x() - (handle.width() - 1) // 2
            self.setSliderPosition(QStyle.sliderValueFromPosition(self.minimum(), self.maximum(), offset,
                                                                 span, option.upsideDown))

    def mousePressEvent(self, event):
        if event.button() != Qt.LeftButton:
            event.ignore()
            return
        _, _, handle = self._geometry()
        point = event.position().toPoint()
        on_handle = handle.contains(point)
        self._mouse_offset = point.x() - handle.center().x() if on_handle else 0
        self.setSliderDown(True)
        if not on_handle:
            self._move_scrub(point.x())
        event.accept()

    def mouseMoveEvent(self, event):
        if self.isSliderDown() and event.buttons() & Qt.LeftButton:
            self._move_scrub(event.position().toPoint().x())
        event.accept()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self.isSliderDown():
            self.setSliderDown(False)
            event.accept()
        else:
            event.ignore()


class ReplayViewport(QWidget):
    """Keep the inset inside the viewport sibling, clear of the detail card and timeline."""

    def __init__(self):
        super().__init__()
        self.overlay = QWidget(self)
        self.overlay.setAttribute(Qt.WidgetAttribute.WA_NoMousePropagation)
        layout = QVBoxLayout(self.overlay)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.minimap = ReplaySensorWidget(self.overlay, compact=True)
        self.minimap_button = QPushButton(self.overlay)
        self.minimap_button.setCheckable(True)
        self.minimap_button.setAutoDefault(False)
        self.minimap_button.setChecked(True)
        self.minimap_button.toggled.connect(self.place_minimap)
        layout.addWidget(self.minimap_button)
        layout.addWidget(self.minimap)
        self.overlay.hide()
        self.place_minimap()

    def place_minimap(self):
        margin = 10
        button = self.minimap_button
        width = min(self.minimap.sizeHint().width(), self.width() // 2 - 2 * margin)
        button_height = button.sizeHint().height()
        minimum = self.minimap.minimumHeight()
        height = min(self.minimap.sizeHint().height(), max(minimum, self.height() // 2 - 2 * margin - button_height),
                     self.height() - 2 * margin - button_height)
        fits = width >= self.minimap.minimumWidth() and height >= minimum
        show = button.isChecked() and fits
        label = tr('折叠小地图') if show else tr('展开小地图')
        if button.text() != label:
            button.setText(label)
        button.setEnabled(fits)
        button.setToolTip('' if fits else tr('视口太小，无法展开小地图。'))
        button_size = button.sizeHint()
        self.minimap.setVisible(show)
        width = max(width, button_size.width()) if show else button_size.width()
        height = (height if show else 0) + button_size.height()
        self.overlay.setGeometry(margin, max(0, self.height() - margin - height), width, height)
        self.overlay.raise_()
        reset = getattr(self, 'reset_camera', None)
        if reset is not None:
            reset.adjustSize()
            reset.move(max(0, self.width() - reset.width() - margin),
                       max(0, self.height() - reset.height() - margin))
            reset.raise_()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.place_minimap()


class ReplayControlsMixin:
    """Qt chrome helpers. Use before QDialog in ReplayDialog's base list."""

    def _build_playback_controls(self, layout, header):
        self.markers_button = QPushButton(tr('时间标记'))
        self.markers_button.setCheckable(True)
        self.markers_button.setAutoDefault(False)
        self.markers_button.setToolTip(tr('展开文件时间标记；双击条目跳到不晚于该标记的可用检查点或起点。'))
        event_tab_layout = getattr(self, '_event_tab_layout', None)
        if event_tab_layout is None:
            header.addWidget(self.markers_button)
        else:
            event_tab_layout.addWidget(self.markers_button)
        self.events = QListWidget()
        self.events.setAccessibleName(tr('文件时间标记（双击跳转）'))
        self.events.setMaximumHeight(118)
        self.events.itemActivated.connect(lambda item: self._seek_previous_or_at(item.data(Qt.UserRole)))
        (layout if event_tab_layout is None else event_tab_layout).addWidget(self.events)
        self.events.hide()
        self.markers_button.toggled.connect(self.events.setVisible)

        self._playback_strip = QWidget()
        self._playback_strip.setProperty('orbit', 'panel')
        self._playback_strip.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
        strip = QVBoxLayout(self._playback_strip)
        strip.setContentsMargins(8, 4, 8, 4)
        strip.setSpacing(2)
        self._battle_strip = BattleStrip()
        self._battle_strip.jump.connect(self._jump_segment)
        self._battle_strip.chart.selected.connect(lambda _: self._tactics.context_changed('interval'))
        strip.addWidget(self._battle_strip)
        position = QHBoxLayout()
        self.time = QLabel('—')
        self.time.setProperty('orbit', 'key')
        position.addWidget(self.time)
        self._seek_readout = QLabel()
        self._seek_readout.setProperty('orbit', 'meta')
        self._seek_readout.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self._seek_readout.setWordWrap(True)
        position.addWidget(self._seek_readout, 1)
        strip.addLayout(position)
        self.slider = ReplayTimelineSlider()
        self.slider.setAccessibleName(tr('回放时间轴'))
        self.slider.setToolTip(tr('蓝线：可用检查点；橙点：书签；紫标：所选事件。拖动预览，松开跳转。'))
        self.slider.valueChanged.connect(self._scrub)
        self.slider.sliderPressed.connect(self._scrub_start)
        self.slider.sliderReleased.connect(self._scrub_end)
        strip.addWidget(self.slider)
        controls = QHBoxLayout()
        self.previous = QPushButton(tr('上一检查点'))
        self.play = QPushButton(tr('播放'))
        self.play.setProperty('orbit', 'primary')
        self.following = QPushButton(tr('下一检查点'))
        for button, callback, tooltip in (
            (self.previous, self._previous, '上一检查点（Page Up；普通回放也可按 ←）'),
            (self.play, self.toggle_playback, '播放或暂停（空格）'),
            (self.following, self._next, '下一检查点（Page Down；普通回放也可按 →）'),
        ):
            button.setAutoDefault(False)
            button.setToolTip(tr(tooltip))
            button.clicked.connect(callback)
            controls.addWidget(button)
        self.speed = QComboBox()
        self.speed.setAccessibleName(tr('播放倍率'))
        for rate in (0.25, 0.5, 1, 2, 4):
            self.speed.addItem(f'{rate:g}×', rate)
        self.speed.setCurrentIndex(2)
        self._rate = 1.0
        self.speed.currentIndexChanged.connect(self._change_speed)
        controls.addWidget(self.speed)
        self.add_bookmark_button = QPushButton(tr('添加书签'))
        self.add_bookmark_button.setToolTip('B')
        self.add_bookmark_button.setAutoDefault(False)
        self.add_bookmark_button.setEnabled(self._review.can_add_bookmark)
        self.add_bookmark_button.clicked.connect(self._review.add_bookmark)
        self._review.bookmark_available_changed.connect(self.add_bookmark_button.setEnabled)
        controls.addWidget(self.add_bookmark_button)
        controls.addStretch(1)
        self.follow_status = QLabel()
        self.follow_status.setTextFormat(Qt.PlainText)
        self.follow_status.hide()
        controls.addWidget(self.follow_status)
        self.stop_follow_button = QPushButton(tr('停止跟随'))
        self.stop_follow_button.setAutoDefault(False)
        self.stop_follow_button.setToolTip(tr('取消跟随'))
        self.stop_follow_button.clicked.connect(self._stop_following)
        self.stop_follow_button.hide()
        controls.addWidget(self.stop_follow_button)
        strip.addLayout(controls)

        # Diagnostic text is not part of the playback strip.
        readouts = QHBoxLayout()
        self.message_count = QLabel()
        self.message_count.setProperty('orbit', 'meta')
        self.message_count.setToolTip(tr('播放游标之前的已解码会话消息条数，不代表单位或战斗事件数。'))
        readouts.addWidget(self.message_count)
        self.room_phase = QLabel()
        self.room_phase.setProperty('orbit', 'meta')
        self.room_phase.setTextFormat(Qt.PlainText)
        self.room_phase.setToolTip(tr('回放会话中最后一条已解码的房间阶段。'))
        readouts.addWidget(self.room_phase)
        readouts.addStretch(1)
        layout.addLayout(readouts)
        layout.addWidget(self._playback_strip)

    def _handle_playback_shortcut(self, watched, event):
        kind = event.type()
        if (kind not in (QEvent.Type.KeyPress, QEvent.Type.ShortcutOverride)
                or not isinstance(watched, QWidget) or not self.isVisible() or watched.window() is not self.window()
                or QApplication.activeWindow() is not self.window() or QApplication.activePopupWidget() is not None
                or self.slider.isSliderDown()):
            return False
        # Composite widgets can put focus on a child, including a table's cell editor.
        focus = QApplication.focusWidget()
        widget = focus
        while widget is not None and widget is not self:
            if isinstance(widget, (QLineEdit, QTextEdit, QPlainTextEdit, QAbstractSpinBox,
                                   QComboBox, QAbstractItemView, QTabBar)):
                return False
            widget = widget.parentWidget()
        if widget is not self:
            return False

        key, modifiers = event.key(), event.modifiers()
        if key == Qt.Key_F and modifiers == Qt.ControlModifier:
            action = self._open_unit_search_shortcut
        elif key in (Qt.Key_Left, Qt.Key_Right) and modifiers == Qt.ShiftModifier and self.slider.isEnabled():
            base = self._seek_job.target if self._seek_job is not None else self._position
            target = min(self._end, max(0, base + (-10_000 if key == Qt.Key_Left else 10_000)))
            action = lambda: self._jump_segment(target, manual=True)
        elif modifiers != Qt.NoModifier:
            return False
        elif key == Qt.Key_B and self.add_bookmark_button.isEnabled():
            action = self.add_bookmark_button.click
        elif key in (Qt.Key_M, Qt.Key_L) and self._tactics.toggle.isEnabled():
            action = lambda: self._tactics.activate('los' if key == Qt.Key_L else 'measure')
        elif key == Qt.Key_Escape and self._tactics.mode != 'browse':
            action = lambda: self._tactics.activate('browse')
        elif key == Qt.Key_Escape and self._window_state_before_fullscreen is None:
            if self._battle_strip.loop.isChecked():
                action = lambda: self._battle_strip.loop.setChecked(False)
            elif self._follow_net_id is not None:
                action = self._stop_following
            elif self._selected_unit_id is not None:
                action = lambda: self._tint_selected_unit(None)
            elif self._drawer_open and self._narrow_detail:
                action = lambda: self._toggle_review_drawer(False)
            else:
                return False
        elif key == Qt.Key_Space and not isinstance(focus, QAbstractButton):
            action = self.play.click
        elif key in (Qt.Key_Left, Qt.Key_Right) and self.slider.isEnabled() and focus is not self._battle_strip.chart:
            direction = -1 if key == Qt.Key_Left else 1
            action = lambda: self._step_playback(direction)
        elif key in (Qt.Key_PageUp, Qt.Key_PageDown) and focus is not self.slider:
            action = (self.previous if key == Qt.Key_PageUp else self.following).click
        elif key == Qt.Key_Home and self._data is not None:
            action = self._reset_3d_camera
        else:
            return False

        event.accept()
        if kind == QEvent.Type.KeyPress and not event.isAutoRepeat():
            if key in (Qt.Key_Left, Qt.Key_Right, Qt.Key_Home) and self._immersion_active():
                self._immersive_keyboard = True
                self._update_immersion()
            action()
        return True

    def _jump_segment(self, target, *, manual=False):
        if self._initial_replay_pending():
            return
        if manual:
            self._battle_strip.loop.setChecked(False)
        if self._scene_streams is None:
            self._seek_previous_or_at(target)
            return
        previous = self._position

        def done(actual):
            self._show_seek_result(target, actual)
            self._review.log_seek(target, actual, previous_ms=previous)

        self.seek(target, on_done=done, navigation=True, resume=self._battle_strip.loop.isChecked())

    def _step_playback(self, direction):
        if not self._can_seek_exactly():
            (self.previous if direction < 0 else self.following).click()
            return
        # Continue from the latest requested position if reconstruction is still running.
        base = self._seek_job.target if self._seek_job is not None else self._position
        target = min(self._end, max(0, base + direction * 5_000))
        if target != base:
            self._seek_previous_or_at(target)

    @staticmethod
    def _format_seek_time(ms):
        if ms is None:
            return '—'
        return replay_time(ms)

    def _show_scrub_preview(self, target):
        destination = self._seek_target(target)
        text = tr('目标 {target} · 将跳到 {checkpoint}').format(
            target=self._format_seek_time(target), checkpoint=self._format_seek_time(destination))
        self.slider.show_scrub_tooltip(text)

    def _show_seek_result(self, target, actual):
        self._seek_readout.setText(tr('跳转目标：{target} · 实际落点：{actual}').format(
            target=self._format_seek_time(target), actual=self._format_seek_time(actual)))
        self._seek_readout.show()

    def _clear_seek_result(self):
        self._seek_readout.clear()

    def _build_fullscreen_controls(self, display_actions):
        self._window_state_before_fullscreen = None
        self.fullscreen_button = QPushButton(tr('全屏'))
        self.fullscreen_button.setAutoDefault(False)
        self.fullscreen_button.setToolTip(tr('切换三维全屏（F11）；按 Esc 返回。'))
        self.fullscreen_button.clicked.connect(self._toggle_3d_fullscreen)
        self.fullscreen_button.hide()
        display_actions.addWidget(self.fullscreen_button)
        self.immersion_button = QPushButton(tr('沉浸模式'))
        self.immersion_button.setCheckable(True)
        self.immersion_button.setAutoDefault(False)
        self.immersion_button.setToolTip(tr('全屏时自动隐藏播放条；移到窗口下缘或按 Tab 显示。'))
        self.immersion_button.hide()
        self.immersion_button.toggled.connect(self._update_immersion)
        display_actions.addWidget(self.immersion_button)

        self._fullscreen_escape = QShortcut(Qt.Key.Key_Escape, self)
        self._fullscreen_escape.setContext(Qt.ShortcutContext.WindowShortcut)
        self._fullscreen_escape.setEnabled(False)
        self._fullscreen_escape.setAutoRepeat(False)
        self._fullscreen_escape.activated.connect(self._exit_3d_fullscreen)
        self._fullscreen_shortcut = QShortcut(Qt.Key.Key_F11, self)
        self._fullscreen_shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self._fullscreen_shortcut.setAutoRepeat(False)
        self._fullscreen_shortcut.setEnabled(False)
        self._fullscreen_shortcut.activated.connect(self._toggle_3d_fullscreen)
        self._immersion_timer = QTimer(self, interval=2400, singleShot=True)
        self._immersion_timer.timeout.connect(self._hide_idle_playback_strip)
        self._immersive_keyboard = False

    def _toggle_3d_fullscreen(self):
        if self._window_state_before_fullscreen is not None:
            self._exit_3d_fullscreen()
        elif self._view3d is not None and self.view3d_button.isChecked():
            window = self.window()
            self._window_state_before_fullscreen = window.windowState()
            self._immersive_keyboard = False
            window.showFullScreen()
            self._fullscreen_escape.setEnabled(True)
            self.fullscreen_button.setText(tr('退出全屏'))
            # Mouse tracking on the QQuickWidget ensures idle reveal receives
            # move events even when no mouse button is being held.
            self._view3d.setMouseTracking(True)
            self.setMouseTracking(True)
            self._viewport_host.setMouseTracking(True)
            self.immersion_button.show()
            self._update_immersion()

    def _exit_3d_fullscreen(self):
        if self._window_state_before_fullscreen is None:
            return
        state, self._window_state_before_fullscreen = self._window_state_before_fullscreen, None
        self._fullscreen_escape.setEnabled(False)
        self.fullscreen_button.setText(tr('全屏'))
        self.immersion_button.hide()
        self._update_immersion()
        self.window().setWindowState(state)

    def _immersion_active(self):
        return self._window_state_before_fullscreen is not None and self.immersion_button.isChecked()

    def _update_immersion(self):
        self._immersion_timer.stop()
        self._playback_strip.show()
        if self._immersion_active():
            self._immersion_timer.start()

    def _at_playback_edge(self, global_point):
        point = self.mapFromGlobal(global_point)
        return self.rect().contains(point) and point.y() >= self.height() - 32

    def _hide_idle_playback_strip(self):
        if not self._immersion_active():
            return
        strip = self._playback_strip
        focus = QApplication.focusWidget()
        keyboard_focus = self._immersive_keyboard and focus is not None and (focus is strip or strip.isAncestorOf(focus))
        if (not self.isActiveWindow() or strip.underMouse() or self._at_playback_edge(QCursor.pos())
                or self.slider.isSliderDown() or keyboard_focus or QApplication.activePopupWidget() is not None):
            self._immersion_timer.start()
            return
        strip.hide()

    def _handle_immersive_event(self, watched, event):
        if not hasattr(self, '_immersion_timer') or not self._immersion_active():
            return
        if not isinstance(watched, QWidget) or watched.window() is not self.window() or not self.isVisible():
            return
        kind = event.type()
        if kind in (QEvent.Type.MouseMove, QEvent.Type.MouseButtonPress):
            self._immersive_keyboard = False
            if not self._playback_strip.isHidden() or self._at_playback_edge(event.globalPosition().toPoint()):
                self._update_immersion()
        elif kind in (QEvent.Type.KeyPress, QEvent.Type.ShortcutOverride):
            if event.key() in (Qt.Key_Tab, Qt.Key_Backtab, Qt.Key_Space, Qt.Key_PageUp, Qt.Key_PageDown):
                self._immersive_keyboard = True
                self._update_immersion()
        elif kind == QEvent.Type.FocusIn and (watched is self._playback_strip or self._playback_strip.isAncestorOf(watched)):
            self._update_immersion()

    def _build_debug_drawer(self, display, _display_layout=None):
        """Move debug controls out of the expanding viewport layout."""
        self.replay_debug_button = QPushButton(tr('回放调试'))
        self.replay_debug_button.setCheckable(True)
        self.replay_debug_button.setAutoDefault(False)
        self.replay_debug_button.toggled.connect(self._set_replay_debug)
        display.addWidget(self.replay_debug_button)
        display.addStretch(1)

        self._debug_drawer = QDialog(self)
        self._debug_drawer.setWindowTitle(tr('回放调试'))
        self._debug_drawer.resize(590, 370)
        self._debug_drawer.finished.connect(self._close_debug_drawer)
        drawer = QVBoxLayout(self._debug_drawer)
        self._render_quality_group = QGroupBox(tr('三维画质'))
        quality = QHBoxLayout(self._render_quality_group)
        self._msaa_combo = QComboBox()
        self._msaa_combo.addItem(tr('高（4×）'), 4)
        self._msaa_combo.addItem(tr('中（2×）'), 2)
        self._msaa_combo.addItem(tr('关闭'), 0)
        self._msaa_combo.addItem(tr('极高（8×）'), 8)
        self._render_scale_combo = QComboBox()
        for percent in (100, 85, 75, 65, 50):
            self._render_scale_combo.addItem(f'{percent}%', percent)
        for label_text, combo in ((tr('多重采样抗锯齿'), self._msaa_combo), (tr('渲染比例'), self._render_scale_combo)):
            label = QLabel(label_text)
            label.setBuddy(combo)
            quality.addWidget(label)
            quality.addWidget(combo)
            combo.currentIndexChanged.connect(self._apply_render_quality)
        quality.addStretch(1)
        drawer.addWidget(self._render_quality_group)

        layer_group = QGroupBox(tr('覆盖与图层'))
        self._debug_layer_layout = QVBoxLayout(layer_group)
        layer_buttons = QHBoxLayout()
        self._debug_layer_layout.addLayout(layer_buttons)
        self.nominal_water_button = QPushButton(tr('静态水面'))
        self.nominal_water_button.setToolTip(tr('显示原版未位移水面网格；不模拟波浪、最终水线或原版水材质。'))
        self.vegetation_preview_button = QPushButton(tr('局部植被'))
        for button, callback in ((self.nominal_water_button, self._set_nominal_water),
                                 (self.vegetation_preview_button, self._set_vegetation_preview)):
            button.setCheckable(True)
            button.setAutoDefault(False)
            button.setEnabled(False)
            button.hide()
            button.toggled.connect(callback)
            layer_buttons.addWidget(button)
        layer_buttons.addStretch(1)
        drawer.addWidget(layer_group)

        self._shot_debug_group = QGroupBox(tr('炮弹核对（仅估算，不代表命中）'))
        debug = QVBoxLayout(self._shot_debug_group)
        self.shot_preview_button = QPushButton(tr('推算飞行（瞄准位置）'))
        self.shot_preview_button.setCheckable(True)
        self.shot_preview_button.setAutoDefault(False)
        self.shot_preview_button.setChecked(True)
        self.shot_preview_button.setEnabled(False)
        self.shot_preview_button.hide()
        self.shot_preview_button.setToolTip(tr('紫色轨迹按原版游戏弹药与回放样本估算；扣血线索不证明命中。'))
        self.shot_preview_button.toggled.connect(self._set_shot_preview)
        debug.addWidget(self.shot_preview_button)
        self.shot_debug_table = QTableWidget(0, 6)
        self.shot_debug_table.setHorizontalHeaderLabels([tr(label) for label in (
            '事件', '发射 (ms)', '名义到达 (ms)', '候选扣血 (ms / HP)', '估算到达 (ms)', '核对结果',
        )])
        self.shot_debug_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.shot_debug_table.verticalHeader().hide()
        self.shot_debug_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        debug.addWidget(self.shot_debug_table)
        drawer.addWidget(self._shot_debug_group, 1)
        self._shot_debug_rows = ()

    def _sync_debug_drawer(self, active):
        if active:
            if self.isVisible() and not self._debug_drawer.isVisible():
                self._debug_drawer.show()
        else:
            self._debug_drawer.hide()

    def _close_debug_drawer(self):
        if self.replay_debug_button.isChecked():
            self.replay_debug_button.setChecked(False)
