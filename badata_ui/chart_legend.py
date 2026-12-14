"""Width-aware chart keys kept outside the plotting rectangle."""
import math

from PySide6.QtCore import QEvent, QEasingCurve, QPointF, QRect, QRectF, QSize, Qt, QTimer, Signal, QVariantAnimation
from PySide6.QtGui import QColor, QFontMetrics, QKeySequence, QPainter, QPen, QPolygonF, QShortcut
from PySide6.QtWidgets import QApplication, QHBoxLayout, QLabel, QMenu, QVBoxLayout, QWidget

from badata_ui.chart_exploration import ChartExploration, ChartSample, FocusButton, FocusLabel, draw_focus_outline
from badata_ui.motion import FadeIn, animation_duration, motion_policy
from badata_ui.record_artwork import ArtworkIcons
from badata_ui.theme import chart_axis, chart_bg, chart_hover_bg, chart_hover_text, chart_orange, chart_text
from badata.i18n.i18n import tr


_RESTORE = object()
_ART_SIZE = (26, 16)
_ART_STEP = _ART_SIZE[0] + 4


class ChartLegend(QWidget):
    """Wrapped display key; entries with stable keys can be toggled."""

    toggled = Signal(object)
    highlighted = Signal(object)
    isolated = Signal(object)
    location_requested = Signal(object)
    restore_requested = Signal()
    artwork_layout_changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        policy = self.sizePolicy()
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)
        self.entries = ()
        self.series_keys = ()
        self.location_enabled = False
        self._hidden = set()
        self._highlight = None
        self._keyboard_key = None
        self._hover_key = None
        self._pressed_key = None
        self._layout_cache = None
        self._artwork = ArtworkIcons(self)
        self._artwork_records = {}
        self._artwork_icons = {}
        self._artwork_generation = 0

    def set_entries(self, entries, *, artwork=None):
        """Set display entries and optional record artwork indexed by series key."""
        items, keys = [], []
        for text, color, *options in entries:
            items.append((text, QColor(color), options[0] if options else 'line'))
            keys.append(options[1] if len(options) == 2 else None)
        items, keys = tuple(items), tuple(keys)
        if items != self.entries or keys != self.series_keys:
            self.entries, self.series_keys = items, keys
            for attribute in ('_keyboard_key', '_hover_key', '_pressed_key'):
                value = getattr(self, attribute)
                if value is not _RESTORE and value not in keys:
                    setattr(self, attribute, None)
            interactive = any(key is not None for key in keys)
            self.setMouseTracking(interactive)
            self.setFocusPolicy(Qt.StrongFocus if interactive else Qt.NoFocus)
            self.setToolTip('\n'.join(text for text, _, _ in items))
            self._refresh_accessibility()
            self._invalidate_layout()
        self._set_artwork(artwork or {})

    def _set_artwork(self, artwork):
        records = {}
        for key in self.series_keys:
            if key is None or not (refs := artwork.get(key)):
                continue
            if isinstance(refs[0], str):
                refs = (refs,)
            records[key] = tuple((kind, dict(record)) for kind, record in refs)
        if records == self._artwork_records:
            return
        self._artwork_records = records
        self._artwork.clear()
        self._artwork_generation += 1
        generation = self._artwork_generation
        if self._artwork_icons:
            self._artwork_icons.clear()
            self._artwork_changed()
        for key, refs in records.items():
            for index, (kind, record) in enumerate(refs):
                self._artwork.request(kind, record, lambda icon, key=key, index=index:
                                      self._artwork_ready(generation, key, index, icon), size=_ART_SIZE)

    def _artwork_ready(self, generation, key, index, icon):
        if generation == self._artwork_generation and not icon.isNull():
            self._artwork_icons[key, index] = icon
            self._artwork_changed()

    def _artwork_changed(self):
        self._invalidate_layout()
        self.artwork_layout_changed.emit()

    def set_series_state(self, hidden, highlight):
        hidden = set(hidden)
        self._hidden, self._highlight = hidden, highlight
        if not hidden:
            for attribute in ('_keyboard_key', '_hover_key', '_pressed_key'):
                if getattr(self, attribute) is _RESTORE:
                    setattr(self, attribute, None)
        keys = self._interactive_keys()
        if self.hasFocus() and keys and self._keyboard_key not in keys:
            self._keyboard_key = keys[0]
        self._refresh_accessibility()
        self.update()

    def _refresh_accessibility(self):
        self.setAccessibleName(tr('图表图例') if self._interactive_keys() else self.toolTip())
        key = self._keyboard_key
        if key in self._interactive_keys():
            self.setAccessibleDescription(self._action_label(key))
        else:
            self.setAccessibleDescription('')

    def _action_label(self, key):
        if key is _RESTORE:
            return tr('恢复全部系列')
        name = self.entries[self.series_keys.index(key)][0]
        return tr('显示系列：{name}' if key in self._hidden else '隐藏系列：{name}').format(name=name)

    def _interactive_keys(self):
        keys = [key for key in self.series_keys if key is not None]
        if self._hidden:
            keys.append(_RESTORE)
        return keys

    def _invalidate_layout(self):
        self._layout_cache = None
        self.updateGeometry()
        self.update()

    def _layout_for(self, width):
        restore_text = tr('恢复全部系列') if any(key is not None for key in self.series_keys) else None
        key = width, self.font().key(), restore_text
        if self._layout_cache is not None and self._layout_cache[0] == key:
            return self._layout_cache[1]
        fm = QFontMetrics(self.font())
        left, x, y = 10, 10, 6
        line = max(18, fm.height() + 4)
        placed = []
        entries = list(zip(self.entries, self.series_keys))
        # Reserve its wrapping space even when the action is unavailable. Toggling
        # visibility must not resize the plot or move its axes by a legend row.
        if restore_text is not None:
            entries.append(((restore_text, chart_orange(), 'restore'), _RESTORE))
        for (text, color, style), series_key in entries:
            icons = tuple(self._artwork_icons[series_key, index]
                          for index in range(len(self._artwork_records.get(series_key, ())))
                          if (series_key, index) in self._artwork_icons)
            # On a narrow chart, leave room for an elided label before adding icons.
            icons = icons[:max(0, (width - 48 - fm.horizontalAdvance('…M')) // _ART_STEP)]
            art_width = len(icons) * _ART_STEP
            text = fm.elidedText(text, Qt.ElideMiddle, max(0, width - 48 - art_width))
            length = fm.horizontalAdvance(text) + 37 + art_width
            if x > left and x + length > width:
                x, y = left, y + line
            placed.append((QRectF(x, y, length, line), text, color, style, series_key, icons))
            x += length
        result = (y + line + 4 if placed else 0, line, placed)
        self._layout_cache = key, result
        return result

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return self._layout_for(width)[0]

    def sizeHint(self):
        return QSize(280, self.heightForWidth(280))

    def minimumSizeHint(self):
        return QSize(80, 0)

    def _key_at(self, position):
        return next((key for rect, _, _, _, key, _ in self._layout_for(self.width())[2]
                     if key is not None and (key is not _RESTORE or self._hidden) and rect.contains(position)), None)

    def _publish_highlight(self):
        key = self._hover_key if self._hover_key is not None else self._keyboard_key if self.hasFocus() else None
        self.highlighted.emit(None if key is _RESTORE else key)
        self.update()

    def mouseMoveEvent(self, event):
        key = self._key_at(event.position())
        if key != self._hover_key:
            self._hover_key = key
            self.setCursor(Qt.PointingHandCursor if key is not None else Qt.ArrowCursor)
            self._publish_highlight()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event):
        self._hover_key = None
        self.unsetCursor()
        self._publish_highlight()
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._pressed_key = self._key_at(event.position())
            if self._pressed_key is not None:
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton:
            key, self._pressed_key = self._pressed_key, None
            if key is not None and key == self._key_at(event.position()):
                self._keyboard_key = key
                self._activate(key)
                event.accept()
                return
        super().mouseReleaseEvent(event)

    def _activate(self, key):
        if key is _RESTORE:
            self.restore_requested.emit()
        elif key is not None:
            self.toggled.emit(key)

    def focusInEvent(self, event):
        super().focusInEvent(event)
        keys = self._interactive_keys()
        if keys and self._keyboard_key not in keys:
            self._keyboard_key = keys[0]
        self._refresh_accessibility()
        if event.reason() != Qt.MouseFocusReason:
            self._hover_key = None
            self._publish_highlight()
        else:
            self.update()

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self._publish_highlight()

    def hideEvent(self, event):
        self._hover_key = self._pressed_key = None
        self.unsetCursor()
        super().hideEvent(event)

    def keyPressEvent(self, event):
        keys = self._interactive_keys()
        key = event.key()
        if keys and key in (Qt.Key_Left, Qt.Key_Right, Qt.Key_Up, Qt.Key_Down, Qt.Key_Home, Qt.Key_End):
            index = keys.index(self._keyboard_key) if self._keyboard_key in keys else 0
            if key == Qt.Key_Home:
                index = 0
            elif key == Qt.Key_End:
                index = len(keys) - 1
            else:
                index = (index + (-1 if key in (Qt.Key_Left, Qt.Key_Up) else 1)) % len(keys)
            self._keyboard_key, self._hover_key = keys[index], None
            self._refresh_accessibility()
            self._publish_highlight()
        elif keys and key in (Qt.Key_Space, Qt.Key_Return, Qt.Key_Enter):
            self._activate(self._keyboard_key if self._keyboard_key in keys else keys[0])
        else:
            super().keyPressEvent(event)
            return
        event.accept()

    def contextMenuEvent(self, event):
        key = self._keyboard_key if event.reason() == event.Reason.Keyboard else self._key_at(event.pos())
        if key is None:
            return super().contextMenuEvent(event)
        menu = QMenu(self)
        if key is not _RESTORE:
            menu.addAction(self._action_label(key), lambda: self.toggled.emit(key))
            menu.addAction(tr('只看此项'), lambda: self.isolated.emit(key))
            if self.location_enabled:
                menu.addAction(tr('定位到对比列'), lambda: self.location_requested.emit(key))
        if self._hidden:
            menu.addAction(tr('恢复全部系列'), self.restore_requested.emit)
        menu.exec(event.globalPos())
        menu.deleteLater()
        event.accept()

    def paintEvent(self, event):
        _, _, items = self._layout_for(self.width())
        painter = QPainter(self)
        painter.fillRect(self.rect(), chart_bg())
        painter.setPen(chart_axis())
        painter.drawLine(8, 0, self.width() - 8, 0)
        painter.setRenderHint(QPainter.Antialiasing)
        fm = QFontMetrics(self.font())
        for rect, text, color, style, key, icons in items:
            if key is _RESTORE and not self._hidden:
                continue
            painter.save()
            x, cy = rect.x(), rect.center().y()
            focused = key is not None and self.hasFocus() and key == self._keyboard_key
            hovered = key is not None and (key == self._hover_key or key == self._highlight)
            hidden = key in self._hidden
            outline = rect.adjusted(-3, 2, -3, -2)
            if focused:
                draw_focus_outline(painter, outline, self.palette())
            elif hovered:
                painter.setPen(QPen(chart_orange(), 1))
                painter.drawRoundedRect(outline, 3, 3)
            if hidden:
                painter.setOpacity(0.66)
            if style == 'restore':
                painter.setPen(color)
                painter.drawText(QPointF(x, cy + (fm.ascent() - fm.descent()) / 2), '↺')
            elif style in ('bar', 'area'):
                painter.fillRect(QRectF(x, cy - 4, 19, 8), color)
            elif style == 'range':
                painter.setPen(QPen(color, 1.5))
                painter.drawLine(QPointF(x, cy), QPointF(x + 19, cy))
                for edge in (x, x + 19):
                    painter.drawLine(QPointF(edge, cy - 4), QPointF(edge, cy + 4))
            elif style in ('marker', 'diamond', 'ring'):
                cx = x + 9
                painter.setPen(QPen(color, 2) if style == 'ring' else Qt.NoPen)
                painter.setBrush(Qt.NoBrush if style == 'ring' else color)
                if style == 'diamond':
                    painter.drawPolygon(QPolygonF([QPointF(cx, cy - 5), QPointF(cx + 5, cy),
                                                   QPointF(cx, cy + 5), QPointF(cx - 5, cy)]))
                else:
                    painter.drawEllipse(QPointF(cx, cy), 4, 4)
            else:
                pen_style = {'dash': Qt.DashLine, 'dot': Qt.DotLine}.get(style, Qt.SolidLine)
                painter.setPen(QPen(color, 2, pen_style))
                painter.drawLine(QPointF(x, cy), QPointF(x + 19, cy))
            text_x = x + 25
            art_width, art_height = _ART_SIZE
            for icon in icons:
                icon.paint(painter, QRect(round(text_x), round(cy - art_height / 2), art_width, art_height))
                text_x += _ART_STEP
            painter.setPen(chart_text())
            painter.drawText(QPointF(text_x, cy + (fm.ascent() - fm.descent()) / 2), text)
            if hidden:
                painter.drawLine(QPointF(text_x - 1, cy), QPointF(text_x + fm.horizontalAdvance(text), cy))
            painter.restore()


class LegendChart(QWidget):
    """Painter canvas with an optional interactive key and linear-axis readout."""

    series_visibility_changed = Signal(object, bool)
    series_highlight_changed = Signal(object)
    series_location_requested = Signal(object)
    readout_lock_changed = Signal(object)
    exploration_view_changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.chart_legend = ChartLegend(self)
        self.chart_legend.hide()
        self.chart_legend.toggled.connect(self._toggle_series)
        self.chart_legend.highlighted.connect(self.set_highlighted_series)
        self.chart_legend.isolated.connect(self.isolate_series)
        self.chart_legend.location_requested.connect(self.series_location_requested.emit)
        self.chart_legend.restore_requested.connect(self.show_all_series)
        self.chart_legend.artwork_layout_changed.connect(self._refresh_legend_geometry)
        self._series = set()
        self._hidden_series = set()
        self._highlighted_series = None
        self._series_transition = {}
        self._series_blend = 1.0
        self._series_animation = QVariantAnimation(self)
        self._series_animation.setStartValue(0.0)
        self._series_animation.setEndValue(1.0)
        self._series_animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._series_animation.valueChanged.connect(self._advance_series)
        self._series_animation.finished.connect(self._finish_series)
        self._data_animation = QVariantAnimation(self)
        self._data_animation.setStartValue(0.65)
        self._data_animation.setEndValue(1.0)
        self._data_animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._data_animation.valueChanged.connect(self._advance_data)
        self._data_opacity = 1.0
        self.locked_readout_value = None
        self.readout_panel = None
        self._readout_cursor = None
        self._exploration = None
        self._plot_minimum = 0
        self._introduced = False
        self._entrance = FadeIn(self)
        self._entrance_timer = QTimer(self)
        self._entrance_timer.setSingleShot(True)
        self._entrance_timer.timeout.connect(self._introduce)
        motion_policy.changed.connect(self._on_motion_policy_changed)

    def _on_motion_policy_changed(self, _mode):
        self.cancel_interaction_animations()

    def _advance_data(self, opacity):
        self._data_opacity = opacity
        self.update()

    def transition_data(self):
        self._data_animation.stop()
        duration = animation_duration(self, 140)
        if duration:
            self._data_animation.setDuration(duration)
            self._advance_data(self._data_animation.startValue())
            self._data_animation.start()
        else:
            self._advance_data(1.0)

    def _advance_series(self, progress):
        self._series_blend = progress
        self.update()

    def _finish_series(self):
        self._series_transition.clear()
        self._series_blend = 1.0
        self.update()

    def cancel_interaction_animations(self):
        self._series_animation.stop()
        self._finish_series()
        self._data_animation.stop()
        self._advance_data(1.0)
        self._entrance_timer.stop()
        self._entrance.stop()
        if self._exploration is not None:
            self._exploration.stop_animations()
        if self.readout_panel is not None:
            self._readout_fade.stop()

    def _target_series(self, key):
        if key in self._hidden_series:
            return 0.0, 0.0
        if self._highlighted_series is None:
            return 1.0, 0.0
        return (1.0, 1.0) if key == self._highlighted_series else (0.48, 0.0)

    def _series_visual(self, key):
        if key not in self._series:
            return 1.0, 0.0
        if key not in self._series_transition:
            return self._target_series(key)
        start, end = self._series_transition[key]
        t = self._series_blend
        return start[0] + (end[0] - start[0]) * t, start[1] + (end[1] - start[1]) * t

    def series_opacity(self, key):
        return self._series_visual(key)[0] * self._data_opacity

    def series_pen_width(self, key, base_width):
        return base_width + self._series_visual(key)[1]

    def is_series_visible(self, key):
        return key not in self._hidden_series

    def all_series_hidden(self):
        return bool(self._series) and self._series == self._hidden_series

    def draw_series_empty_state(self, painter, plot_rect=None):
        if self.all_series_hidden() and not self._series_transition:
            rect = plot_rect if plot_rect is not None else QRectF(8, 0, self.width() - 16, self.plot_height())
            painter.save()
            painter.setPen(chart_text())
            painter.drawText(rect, Qt.AlignCenter | Qt.TextWordWrap, tr('所有系列已隐藏'))
            painter.restore()

    def enable_series_location(self):
        self.chart_legend.location_enabled = True

    def _toggle_series(self, key):
        self.set_series_visible(key, not self.is_series_visible(key))

    def isolate_series(self, key):
        if key in self._series:
            self._set_series_state(self._series - {key}, key)

    def set_series_visible(self, key, visible):
        if key in self._series:
            hidden = self._hidden_series - {key} if visible else self._hidden_series | {key}
            self._set_series_state(hidden, self._highlighted_series)

    def show_all_series(self):
        self._set_series_state(set(), self._highlighted_series)

    def set_highlighted_series(self, key):
        self._set_series_state(self._hidden_series, key)

    def _set_series_state(self, hidden, highlight, *, animate=True):
        highlight = highlight if highlight in self._series and highlight not in hidden else None
        old_highlight = self._highlighted_series
        visibility_changes = self._hidden_series ^ hidden
        if not visibility_changes and old_highlight == highlight:
            return
        starts = {key: self._series_visual(key) for key in self._series}
        self._series_animation.stop()
        self._hidden_series, self._highlighted_series = hidden, highlight
        targets = {key: self._target_series(key) for key in self._series}
        duration = animation_duration(self, 150 if visibility_changes else 105) if animate and self.isVisible() else 0
        self._series_transition = {key: (starts[key], end) for key, end in targets.items() if starts[key] != end}
        if duration and self._series_transition:
            self._series_blend = 0.0
            self._series_animation.setDuration(duration)
            self._series_animation.start()
        else:
            self._finish_series()
        self.chart_legend.set_series_state(hidden, highlight)
        if visibility_changes:
            self.refresh_readout()
            if self._exploration is not None:
                self._exploration.update_result()
            for key in self.chart_legend.series_keys:
                if key in visibility_changes:
                    self.series_visibility_changed.emit(key, key not in hidden)
        if old_highlight != highlight:
            self.series_highlight_changed.emit(highlight)

    def reset_interaction_state(self):
        self.cancel_interaction_animations()
        self.unlock_readout()
        self._readout_cursor = None
        self._set_series_state(set(), None, animate=False)
        if self._exploration is not None:
            self._exploration.reset()

    def _introduce(self):
        if self.isVisible() and self.chart_legend.entries:
            self._introduced = True
            self._entrance.start()

    def _queue_entrance(self):
        if (not self._introduced and not self._entrance_timer.isActive()
                and self.isVisible() and self.chart_legend.entries):
            self._entrance_timer.start(0)

    def legend_entries(self):
        return ()

    def legend_artwork(self):
        """Map series keys to (kind, record) or ordered tuples of those pairs."""
        return {}

    def refresh_legend(self):
        self.chart_legend.set_entries(self.legend_entries(), artwork=self.legend_artwork())
        series = {key for key in self.chart_legend.series_keys if key is not None}
        old_highlight = self._highlighted_series
        series_changed = series != self._series
        if series_changed:
            self.cancel_interaction_animations()
            self._series = series
            self._hidden_series.intersection_update(series)
            if old_highlight not in series:
                self._highlighted_series = None
        self.chart_legend.set_series_state(self._hidden_series, self._highlighted_series)
        self._place_legend()
        if self._exploration is not None:
            self.refresh_exploration()
        elif series_changed:
            self.refresh_readout()
        if old_highlight != self._highlighted_series:
            self.series_highlight_changed.emit(self._highlighted_series)
        if self.chart_legend.entries:
            self._queue_entrance()
        else:
            self._entrance_timer.stop()
            self._entrance.stop()

    def enable_readout_lock(self):
        """Create the panel; caller inserts it below/beside this canvas."""
        if self.readout_panel is not None:
            return self.readout_panel
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAccessibleDescription(tr('图表读数：点击或用空格锁定，方向键微调，Esc 解除锁定。'))
        panel = QWidget(self)
        panel.setObjectName('ChartReadoutPanel')
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(8, 4, 8, 4)
        layout.setSpacing(4)
        self._readout_header = QLabel(tr('锁定读数'), panel)
        layout.addWidget(self._readout_header)
        self._readout_text = FocusLabel(panel)
        self._readout_text.setMargin(5)
        self._readout_text.setTextFormat(Qt.PlainText)
        self._readout_text.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
        self._readout_text.setAccessibleName(self._readout_header.text())
        self._readout_text.setWordWrap(True)
        policy = self._readout_text.sizePolicy()
        policy.setHorizontalPolicy(policy.Policy.Ignored)
        self._readout_text.setSizePolicy(policy)
        layout.addWidget(self._readout_text)
        self._readout_unlock = FocusButton(tr('解除锁定'), panel)
        self._readout_unlock.clicked.connect(self.unlock_readout)
        buttons = QHBoxLayout()
        buttons.addWidget(self._readout_unlock)
        self._copy_readout_button = FocusButton(tr('复制读数'), panel)
        self._copy_readout_button.clicked.connect(self._copy_readout)
        buttons.addWidget(self._copy_readout_button)
        self._copy_readout_status = QLabel(panel)
        self._copy_readout_motion = FadeIn(self._copy_readout_status)
        self._copy_readout_timer = QTimer(panel, singleShot=True)
        self._copy_readout_timer.timeout.connect(self._copy_readout_status.clear)
        buttons.addWidget(self._copy_readout_status)
        buttons.addStretch()
        layout.addLayout(buttons)
        QShortcut(QKeySequence(Qt.Key_Escape), panel, self._cancel_or_unlock,
                  Qt.ShortcutContext.WidgetWithChildrenShortcut)
        panel.hide()
        self.readout_panel = panel
        self._readout_fade = FadeIn(panel)
        return panel

    def _cancel_or_unlock(self):
        if self._exploration is None or not self._exploration.cancel():
            self.unlock_readout()

    def _copy_readout(self):
        if self.locked_readout_value is None:
            return
        text = self._readout_text.text()
        if self._exploration is not None:
            text = '\n'.join([text, *(row.text() for row in self._exploration.rows.values())]).strip()
        QApplication.clipboard().setText(text)
        self._copy_readout_status.setText(tr('已复制读数'))
        self._copy_readout_motion.start()
        self._copy_readout_timer.start(1400)

    def enable_chart_exploration(self, layout):
        """Opt in for a chart that provides real full bounds and structured samples."""
        if self._exploration is None:
            self.enable_readout_lock()
            toolbar = QWidget(self)
            self._exploration = ChartExploration(self, toolbar)
            layout.addWidget(toolbar)
            self.refresh_exploration()
        return self._exploration.toolbar

    def exploration_full_bounds(self):
        return None

    def exploration_samples(self, value):
        return ()

    def exploration_view_bounds(self):
        if self._exploration is not None:
            return self._exploration.view_bounds()
        return self.exploration_full_bounds()

    def refresh_exploration(self):
        if self._exploration is not None:
            self._exploration.sync_data()
            self.refresh_readout()

    def _exploration_bounds(self):
        if self._exploration is not None:
            return self._exploration.full_bounds()
        return self._readout_bounds()

    def event(self, event):
        exploration = getattr(self, '_exploration', None)
        if (exploration is not None and event.type() == QEvent.ShortcutOverride
                and event.key() == Qt.Key_Escape and (exploration.mode or exploration.points)):
            event.accept()
            return True
        if exploration is not None and event.type() in (QEvent.MouseButtonPress, QEvent.MouseMove, QEvent.MouseButtonRelease):
            if exploration.mouse(event):
                event.accept()
                return True
        return super().event(event)

    def readout_plot_rect(self):
        """Override with the same rectangular geometry used for plotting."""
        return QRectF()

    def readout_value_at(self, position):
        """Override: map plot position to true numeric x value, or None."""
        return None

    def readout_lines(self, value):
        """Override: header/series text for the locked value (plain text)."""
        return ()

    def _readout_bounds(self):
        if self._exploration is not None:
            return self._exploration.view_bounds()
        rect = self.readout_plot_rect()
        if rect.isEmpty():
            return None
        low = self.readout_value_at(QPointF(rect.left(), rect.center().y()))
        high = self.readout_value_at(QPointF(rect.right(), rect.center().y()))
        if low is None or high is None or not math.isfinite(low) or not math.isfinite(high) or low >= high:
            return None
        return low, high

    def lock_readout(self, value):
        bounds = self._readout_bounds() if self.readout_panel is not None else None
        if bounds is None or value is None or not math.isfinite(value) or not bounds[0] <= value <= bounds[1]:
            return
        previous = self.locked_readout_value
        self.locked_readout_value = self._readout_cursor = value
        self.refresh_readout()
        if previous is None:
            self._readout_fade.start()
        if value != previous:
            self.readout_lock_changed.emit(value)
        self.update()

    def unlock_readout(self):
        if self.locked_readout_value is None:
            return
        self.locked_readout_value = None
        focused = self.readout_panel.window().focusWidget()
        if focused is not None and self.readout_panel.isAncestorOf(focused):
            self.setFocus(Qt.OtherFocusReason)
        if self._exploration is not None:
            self._exploration.update_rows(None)
        self._readout_fade.stop()
        self.readout_panel.hide()
        self.readout_lock_changed.emit(None)
        self.update()

    def refresh_readout(self):
        if self.locked_readout_value is None:
            return
        bounds = self._exploration_bounds()
        if bounds is None or not bounds[0] <= self.locked_readout_value <= bounds[1]:
            self.unlock_readout()
            return
        lines = self.readout_lines(self.locked_readout_value)
        self._readout_text.setText('\n'.join(lines) if lines else tr('无可用读数'))
        if self._exploration is not None:
            self._exploration.update_rows(self.locked_readout_value)
            if self._exploration.rows:
                self._readout_text.setText(lines[0] if lines else '')
        self.readout_panel.show()
        self.update()

    def focusInEvent(self, event):
        super().focusInEvent(event)
        self.update()

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self.update()

    def draw_locked_readout(self, painter):
        """Paint the focus and readout markers over the data layer."""
        if self.readout_panel is not None and self.hasFocus():
            rect = self.readout_plot_rect()
            if not rect.isEmpty():
                draw_focus_outline(painter, rect.adjusted(-3, -3, 3, 3), self.palette())
        if self._exploration is not None:
            self._exploration.draw(painter)
        value = self.locked_readout_value
        if value is None:
            return
        bounds = self._readout_bounds()
        if bounds is None or not bounds[0] <= value <= bounds[1]:
            return
        rect = self.readout_plot_rect()
        x = rect.left() + rect.width() * (value - bounds[0]) / (bounds[1] - bounds[0])
        painter.save()
        painter.setPen(QPen(chart_orange(), 1.5))
        painter.drawLine(QPointF(x, rect.top()), QPointF(x, rect.bottom()))
        painter.setBrush(chart_orange())
        painter.drawPolygon(QPolygonF([QPointF(x - 4, rect.top()), QPointF(x + 4, rect.top()),
                                       QPointF(x, rect.top() + 6)]))
        painter.restore()

    def mousePressEvent(self, event):
        if self.readout_panel is not None and event.button() == Qt.LeftButton:
            if self.readout_plot_rect().contains(event.position()):
                value = self.readout_value_at(event.position())
                if value is not None:
                    self.lock_readout(value)
                    event.accept()
                    return
        super().mousePressEvent(event)

    def keyPressEvent(self, event):
        if self._exploration is not None and self._exploration.key(event):
            event.accept()
            return
        if self.readout_panel is not None:
            key = event.key()
            if key == Qt.Key_Escape and self.locked_readout_value is not None:
                self.unlock_readout()
                event.accept()
                return
            if key in (Qt.Key_Space, Qt.Key_Return, Qt.Key_Enter, Qt.Key_Left, Qt.Key_Right,
                       Qt.Key_Home, Qt.Key_End):
                bounds = self._readout_bounds()
                if bounds is not None:
                    low, high = bounds
                    value = self._readout_cursor
                    value = (low + high) / 2 if value is None else value
                    step = (high - low) * (0.1 if event.modifiers() & Qt.ShiftModifier else 0.01)
                    if key in (Qt.Key_Left, Qt.Key_Right):
                        value += step if key == Qt.Key_Right else -step
                    elif key in (Qt.Key_Home, Qt.Key_End):
                        value = low if key == Qt.Key_Home else high
                    self.lock_readout(max(low, min(value, high)))
                    event.accept()
                    return
        super().keyPressEvent(event)

    def set_plot_minimum_height(self, height):
        self._plot_minimum = height
        self._place_legend()

    def sizeHint(self):
        hint = super().sizeHint()
        return QSize(max(hint.width(), self.minimumWidth()), max(hint.height(), self.minimumHeight()))

    def plot_height(self):
        return max(0, self.height() - self.chart_legend.heightForWidth(self.width()))

    def plot_geometry(self, left, top, right, bottom):
        fm = self.fontMetrics()
        left = max(left, fm.horizontalAdvance('00000%') + fm.height() + 16)
        top = max(top, 2 * fm.height() + 12)
        right = max(right, fm.horizontalAdvance('00000m') // 2 + 10)
        bottom = max(bottom, 2 * fm.height() + 16)
        return left, top, self.width() - left - right, self.plot_height() - top - bottom

    def draw_heading(self, painter, text, trailing=''):
        fm = painter.fontMetrics()
        height = fm.height() + 12
        right = self.width() - 12
        if trailing:
            width = fm.horizontalAdvance(trailing)
            painter.drawText(QRectF(right - width, 0, width, height), Qt.AlignVCenter, trailing)
            right -= width + 12
        width = max(0, right - 12)
        painter.drawText(QRectF(12, 0, width, height), Qt.AlignVCenter,
                         fm.elidedText(text, Qt.ElideMiddle, width))

    def draw_axis_titles(self, painter, left, top, width, height, x_title, y_title):
        fm = painter.fontMetrics()
        h = fm.height() + 4
        painter.drawText(QRectF(left, self.plot_height() - h - 4, width, h), Qt.AlignCenter, x_title)
        painter.save()
        painter.translate(4, top + height)
        painter.rotate(-90)
        painter.drawText(QRectF(0, 0, height, h), Qt.AlignCenter, y_title)
        painter.restore()

    def draw_y_tick(self, painter, left, y, text):
        h = painter.fontMetrics().height()
        painter.drawText(QRectF(h + 10, y - h / 2, max(0, left - h - 17), h),
                         Qt.AlignRight | Qt.AlignVCenter, text)

    def x_tick_fractions(self, width, label):
        spacing = self.fontMetrics().horizontalAdvance(label) + 12
        divisions = max(1, min(5, width // spacing))
        return (index / divisions for index in range(divisions + 1))

    def draw_x_tick(self, painter, x, y, text, *, above=False):
        fm = painter.fontMetrics()
        width = fm.horizontalAdvance(text) + 2
        height = fm.height()
        x = max(0, min(x - width / 2, self.width() - width))
        painter.drawText(QRectF(x, y - height - 5 if above else y + 5, width, height), Qt.AlignCenter, text)

    def draw_readout(self, painter, x, top, lines):
        if not lines:
            return
        fm = painter.fontMetrics()
        padding = 8
        step = fm.lineSpacing() + 3
        width = min(self.width() - 12, max(fm.horizontalAdvance(line) for line in lines) + 2 * padding)
        limit = (self.plot_height() - top - 2 * padding - 6) // step
        if width <= 2 * padding or limit < 1:
            return
        if len(lines) > limit:
            lines = [*lines[:limit - 1], f'… (+{len(lines) - limit + 1})']
        box_x = x + 10 if x + 10 + width <= self.width() - 6 else x - width - 10
        box_x = max(6, min(box_x, self.width() - width - 6))
        painter.save()
        painter.setPen(QPen(chart_orange(), 1))
        painter.setBrush(chart_hover_bg())
        painter.drawRoundedRect(QRectF(box_x, top, width, len(lines) * step + 2 * padding), 5, 5)
        painter.setPen(chart_hover_text())
        for index, line in enumerate(lines):
            painter.drawText(QPointF(box_x + padding, top + padding + fm.ascent() + index * step),
                             fm.elidedText(line, Qt.ElideMiddle, width - 2 * padding))
        painter.restore()

    def _refresh_legend_geometry(self):
        self._place_legend()
        self.update()

    def _place_legend(self):
        height = self.chart_legend.heightForWidth(self.width())
        self.chart_legend.setVisible(bool(height))
        self.chart_legend.setGeometry(0, self.height() - height, self.width(), height)
        if self._plot_minimum:
            self.setMinimumHeight(self._plot_minimum + height)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._place_legend()

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh_legend()

    def hideEvent(self, event):
        if self._exploration is not None:
            self._exploration.set_mode(None, focus=False)
        self.cancel_interaction_animations()
        self._set_series_state(self._hidden_series, None, animate=False)
        super().hideEvent(event)

    def changeEvent(self, event):
        super().changeEvent(event)
        if hasattr(self, 'chart_legend') and event.type() in (QEvent.PaletteChange, QEvent.StyleChange,
                                                              QEvent.FontChange, QEvent.LanguageChange):
            # Style notifications can arrive before subclass fields are initialized.
            if self.isVisible():
                if event.type() == QEvent.StyleChange and not animation_duration(self, 150):
                    self.cancel_interaction_animations()
                self.refresh_legend()
                if event.type() == QEvent.LanguageChange and self.readout_panel is not None:
                    self._readout_header.setText(tr('锁定读数'))
                    self._readout_unlock.setText(tr('解除锁定'))
                    self.refresh_readout()
