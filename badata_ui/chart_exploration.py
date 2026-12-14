"""Opt-in inspection tools for a linear chart axis; never changes its data."""
from dataclasses import dataclass
import math

from PySide6.QtCore import QEvent, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPalette, QPen
from PySide6.QtWidgets import QComboBox, QGridLayout, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QStyle, QStyleOptionButton, QVBoxLayout, QWidget

from badata_ui.chart_toolbar import ChartAccent, chart_tool_row
from badata_ui.theme import chart_grid, chart_orange, chart_text
from badata.i18n.i18n import tr


def draw_focus_outline(painter, rect, palette):
    """A non-animated two-tone focus ring, distinct from hover and selection."""
    painter.save()
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setBrush(Qt.NoBrush)
    painter.setPen(QPen(palette.color(QPalette.ColorRole.Window), 4))
    painter.drawRoundedRect(rect, 3, 3)
    painter.setPen(QPen(palette.color(QPalette.ColorRole.WindowText), 2))
    painter.drawRoundedRect(rect, 3, 3)
    painter.restore()


class FocusButton(QPushButton):
    def paintEvent(self, event):
        super().paintEvent(event)
        if self.hasFocus():
            with QPainter(self) as painter:
                draw_focus_outline(painter, QRectF(self.rect()).adjusted(3, 3, -3, -3), self.palette())


class FocusLabel(QLabel):
    def paintEvent(self, event):
        super().paintEvent(event)
        if self.hasFocus():
            with QPainter(self) as painter:
                draw_focus_outline(painter, QRectF(self.rect()).adjusted(3, 3, -3, -3), self.palette())


@dataclass(frozen=True)
class ChartSample:
    key: object
    name: str
    value: float | None
    unit: str
    color: QColor
    position: QPointF | None = None


class MeasurementResult(FocusLabel):
    def __init__(self):
        super().__init__()
        self.setMargin(4)
        self.accent = ChartAccent(self)

    def paintEvent(self, event):
        super().paintEvent(event)
        with QPainter(self) as painter:
            self.accent.draw(painter, self.rect())


class FullRangeBar(QWidget):
    def __init__(self, parent):
        super().__init__(parent)
        self.setFixedHeight(12)
        self.fractions = (0.0, 1.0)
        self.accent = ChartAccent(self)

    def set_fractions(self, start, end):
        self.fractions = start, end
        self.setAccessibleName(tr('当前范围占全部范围：{start:.0%}–{end:.0%}').format(start=start, end=end))
        self.setToolTip(self.accessibleName())
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        rect = QRectF(self.rect()).adjusted(2, 3, -2, -3)
        painter.fillRect(rect, chart_grid())
        start, end = self.fractions
        rect.setLeft(rect.left() + rect.width() * start)
        rect.setWidth((self.width() - 4) * (end - start))
        painter.fillRect(rect, chart_orange())
        self.accent.draw(painter, self.rect())


def draw_readout_columns(painter, rect, labels):
    metrics = painter.fontMetrics()
    em = metrics.horizontalAdvance('M')
    value_width = min(rect.width() * 0.32, 10 * em)
    unit_width = min(rect.width() * 0.18, 6 * em)
    widths = (rect.width() - value_width - unit_width, value_width, unit_width)
    for idx, (label, width) in enumerate(zip(labels, widths)):
        cell = QRectF(rect.left(), rect.top(), width, rect.height()).adjusted(2, 0, -2, 0)
        align = Qt.AlignRight if idx == 1 else Qt.AlignLeft
        painter.drawText(cell, align | Qt.AlignVCenter,
                         metrics.elidedText(label, Qt.ElideRight, max(0, int(cell.width()))))
        rect.setLeft(rect.left() + width)


class SampleRow(FocusButton):
    def __init__(self, owner, key):
        super().__init__()
        self.owner = owner
        self.key = key
        self.setCheckable(True)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.clicked.connect(self._activate)
        self.cells = ('', '', '')

    def paintEvent(self, event):
        option = QStyleOptionButton()
        self.initStyleOption(option)
        option.text = ''
        with QPainter(self) as painter:
            self.style().drawControl(QStyle.CE_PushButton, option, painter, self)
            painter.setPen(option.palette.buttonText().color())
            draw_readout_columns(painter, QRectF(self.rect()).adjusted(6, 0, -6, 0), self.cells)
            if self.hasFocus():
                draw_focus_outline(painter, QRectF(self.rect()).adjusted(3, 3, -3, -3), self.palette())

    def _activate(self):
        self.owner.pinned_row = self.key if self.isChecked() else None
        self.owner.sync_highlight()

    def enterEvent(self, event):
        super().enterEvent(event)
        self.owner.hover_row = self.key
        self.owner.sync_highlight()

    def leaveEvent(self, event):
        super().leaveEvent(event)
        if self.owner.hover_row == self.key:
            self.owner.hover_row = None
            self.owner.sync_highlight()

    def focusInEvent(self, event):
        super().focusInEvent(event)
        self.owner.focus_row = self.key
        self.owner.sync_highlight()

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        if self.owner.focus_row == self.key:
            self.owner.focus_row = None
            self.owner.sync_highlight()


class ChartExploration:
    def __init__(self, chart, toolbar):
        self.chart = chart
        self.mode = None
        self.zoom = None
        self.cursor = None
        self.start = None
        self.dragging = False
        self.editing_endpoint = None
        self._points_before_drag = None
        self.points = None
        self.pinned_row = self.hover_row = self.focus_row = None
        self.rows = {}
        self._sample_positions = {}
        self._sample_geometry = None
        self._active_sample = None
        self.sample_accent = ChartAccent(chart)
        self.toolbar = toolbar
        layout = QVBoxLayout(toolbar)
        layout.setContentsMargins(0, 0, 0, 0)
        heading = QHBoxLayout()
        heading.addWidget(QLabel(tr('查看工具')), 1)
        layout.addLayout(heading)
        controls, buttons = chart_tool_row(toolbar)
        self.lock_button = FocusButton(tr('锁定读数'))
        self.lock_button.clicked.connect(self.toggle_lock)
        buttons.addWidget(self.lock_button)
        self._measure_slot = QWidget()
        measure_layout = QGridLayout(self._measure_slot)
        measure_layout.setContentsMargins(0, 0, 0, 0)
        self.measure_button = FocusButton(tr('A/B 测差'))
        self.zoom_button = FocusButton(tr('框选缩放'))
        self.reset_button = FocusButton(tr('恢复横轴范围'))
        for name, button in [('measure', self.measure_button), ('zoom', self.zoom_button)]:
            button.setCheckable(True)
            button.clicked.connect(lambda checked, mode=name: self.set_mode(mode if checked else None))
        self.restore_button = FocusButton(tr('恢复全部系列'))
        self.restore_button.clicked.connect(chart.show_all_series)
        for button in (self.measure_button, self.restore_button):
            policy = button.sizePolicy()
            policy.setRetainSizeWhenHidden(True)
            button.setSizePolicy(policy)
            measure_layout.addWidget(button, 0, 0)
        self.restore_button.hide()
        buttons.addWidget(self._measure_slot)
        buttons.addWidget(self.zoom_button)
        self.reset_button.clicked.connect(self.reset_zoom)
        buttons.addWidget(self.reset_button)
        self.reset_view_button = FocusButton(tr('重置图表视图'))
        for button, hint in (
            (self.measure_button, tr('启用 A/B 测差后依次选择 A 和 B；也可用方向键移动，按空格确认。再次启用可拖动已选端点。')),
            (self.reset_button, tr('仅恢复完整横轴范围，保留测差、锁定和系列显隐。')),
            (self.restore_button, tr('显示所有系列，保留当前横轴范围。')),
            (self.reset_view_button, tr('恢复完整横轴范围并显示全部系列，清除 A/B 测差与锁定读数。不更改计算参数。')),
        ):
            button.setToolTip(hint)
            button.setAccessibleDescription(hint)
        self.reset_view_button.clicked.connect(self.reset_view)
        heading.addWidget(self.reset_view_button)
        layout.addWidget(controls)
        status = QWidget(toolbar)
        status_layout = QGridLayout(status)
        status_layout.setContentsMargins(0, 0, 0, 0)
        self.mode_label = QLabel()
        self.mode_label.setTextFormat(Qt.PlainText)
        self.mode_label.setWordWrap(True)
        status_layout.addWidget(self.mode_label, 0, 0)
        for message in ('查看模式：点击图中位置，或聚焦图表后按空格锁定读数。',
                        '系列均已隐藏。选择「恢复全部系列」。',
                        'A/B 测差：请选择新的 A 点，或拖动已选端点。',
                        'A/B 测差：拖动端点，松开后确认。'):
            reserve = QLabel(tr(message))
            reserve.setWordWrap(True)
            policy = reserve.sizePolicy()
            policy.setRetainSizeWhenHidden(True)
            reserve.setSizePolicy(policy)
            reserve.hide()
            status_layout.addWidget(reserve, 0, 0)
        layout.addWidget(status)
        self.range_label = QLabel()
        self.range_label.setWordWrap(True)
        range_row = QHBoxLayout()
        range_row.addWidget(self.range_label)
        self.range_bar = FullRangeBar(toolbar)
        range_row.addWidget(self.range_bar, 1)
        layout.addLayout(range_row)
        self.result = MeasurementResult()
        self.result.setTextFormat(Qt.PlainText)
        self.result.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
        self.result.setWordWrap(True)
        self.result.hide()
        layout.addWidget(self.result)
        self.rows_host = QWidget(chart.readout_panel)
        self.rows_layout = QVBoxLayout(self.rows_host)
        self.rows_layout.setContentsMargins(0, 0, 0, 0)
        self.readout_sort = QComboBox()
        self.readout_sort.setAccessibleName(tr('读数排序'))
        self.readout_sort.addItems([tr('系列顺序'), tr('数值升序'), tr('数值降序')])
        panel_layout = chart.readout_panel.layout()
        title = chart._readout_header
        panel_layout.removeWidget(title)
        title_row = QHBoxLayout()
        title_row.addWidget(title, 1)
        title_row.addWidget(self.readout_sort)
        panel_layout.insertLayout(0, title_row)
        self.readout_sort.hide()
        self.readout_sort.setToolTip(f"{tr('系列')} · {tr('数值')} · {tr('单位')}")
        self.readout_sort.currentIndexChanged.connect(lambda _: self.update_rows(chart.locked_readout_value))
        self.plot_accent = ChartAccent(chart)
        chart.readout_panel.layout().insertWidget(2, self.rows_host)
        chart.readout_lock_changed.connect(self._lock_changed)
        chart.series_visibility_changed.connect(self._series_changed)
        self.sync_ui()

    def full_bounds(self):
        bounds = self.chart.exploration_full_bounds()
        if bounds is not None and all(map(math.isfinite, bounds)) and bounds[0] < bounds[1]:
            return bounds
        return None

    def view_bounds(self):
        full = self.full_bounds()
        if full and self.zoom and full[0] <= self.zoom[0] < self.zoom[1] <= full[1]:
            return self.zoom
        return full

    def toggle_lock(self):
        self.set_mode(None, focus=False)
        if self.chart.locked_readout_value is not None:
            self.chart.unlock_readout()
        elif (bounds := self.view_bounds()) is not None:
            low, high = bounds
            self.chart.lock_readout(low + (high - low) / 2)

    def _lock_changed(self, value):
        self.lock_button.setText(tr('锁定读数' if value is None else '解除锁定'))
        self.sync_ui()

    def _series_changed(self, *_):
        if self.chart.all_series_hidden() and self.mode:
            self.set_mode(None, focus=False)
        self.sync_ui()

    def sync_ui(self):
        full = self.full_bounds()
        view = self.view_bounds()
        hidden = full is not None and self.chart.all_series_hidden()
        available = full is not None and not hidden
        self.lock_button.setEnabled(available or self.chart.locked_readout_value is not None)
        self.measure_button.setEnabled(available)
        self.measure_button.setVisible(not hidden)
        self.zoom_button.setEnabled(available)
        self.reset_button.setEnabled(view != full)
        if not hidden and self.restore_button.hasFocus():
            (self.lock_button if self.lock_button.isEnabled() else self.chart).setFocus(Qt.OtherFocusReason)
        self.restore_button.setVisible(hidden)
        self.update_mode_label(full, hidden)
        self.range_bar.setVisible(full is not None)
        self.range_label.setVisible(full is not None)
        if full:
            self.range_label.setText(tr('范围：{low:g}–{high:g}').format(low=view[0], high=view[1]))
            length = full[1] - full[0]
            self.range_bar.set_fractions(*((v - full[0]) / length for v in view))

    def update_mode_label(self, full, hidden):
        if full is None:
            text = tr('当前参数下没有可绘制数据。请调整图表参数或切换条目。')
        elif hidden:
            text = tr('系列均已隐藏。选择「恢复全部系列」。')
        elif self.mode == 'measure':
            if self.editing_endpoint is not None:
                text = tr('A/B 测差：拖动端点，松开后确认。')
            elif self.start is not None:
                text = tr('A/B 测差：请选择 B 点（终点）。')
            elif self.points:
                text = tr('A/B 测差：请选择新的 A 点，或拖动已选端点。')
            else:
                text = tr('A/B 测差：请选择 A 点（起点）。')
        elif self.mode == 'zoom':
            # Do not resize the toolbar under a live pointer gesture.
            text = (tr('正在框选：请选择区间终点。') if self.start is not None and not self.dragging else
                    tr('正在框选：拖动选择横轴区间，或用方向键与空格选择端点。'))
        elif self.chart.locked_readout_value is not None:
            text = tr('读数已锁定。选择「解除锁定」继续查看其他位置。')
        else:
            text = tr('查看模式：点击图中位置，或聚焦图表后按空格锁定读数。')
        if text != self.mode_label.text():
            self.mode_label.setText(text)
            self.mode_label.setAccessibleName(text)

    def sync_data(self):
        full = self.full_bounds()
        if self.zoom is not None and (not full or self.view_bounds() != self.zoom):
            self.zoom = None
            self.clear_gesture()
            self.chart.exploration_view_changed.emit()
        if any(points and (not full or any(not full[0] <= p <= full[1] for p in points))
               for points in (self.points, self._points_before_drag)):
            self.clear_gesture()
            self.points = None
        if (not full or self.chart.all_series_hidden()) and self.mode:
            self.set_mode(None, focus=False)
        elif full and self.start is not None and not full[0] <= self.start <= full[1]:
            self.clear_gesture()
        self.sync_ui()
        self.update_result()

    def stop_animations(self):
        self.result.accent.stop()

    def clear_gesture(self):
        if self._points_before_drag is not None:
            self.points = self._points_before_drag
            self._points_before_drag = None
        self.start = self.cursor = None
        self.dragging = False
        self.editing_endpoint = None

    def set_mode(self, mode, *, focus=True):
        if mode is not None and (not self.full_bounds() or self.chart.all_series_hidden()):
            mode = None
        self.stop_animations()
        self.mode = mode
        self.clear_gesture()
        self.measure_button.setChecked(mode == 'measure')
        self.zoom_button.setChecked(mode == 'zoom')
        self.chart.setCursor(Qt.CrossCursor if mode else Qt.ArrowCursor)
        if focus and mode:
            self.chart.setFocus(Qt.OtherFocusReason)
        self.update_result()
        self.chart.update()

    def reset(self):
        self.set_mode(None, focus=False)
        self.points = None
        self.pinned_row = self.hover_row = self.focus_row = None
        self.reset_zoom()
        self.update_result()

    def reset_view(self):
        """Reset presentation state only; never touch the source or parameters."""
        self.plot_accent.stop()
        self.chart.reset_interaction_state()
        self.range_bar.accent.flash()

    def parameter_changed(self, kind):
        """Call after applying a calculation or display parameter."""
        self.plot_accent.stop()
        self.range_bar.accent.stop()
        if self.full_bounds() is not None:
            if kind == 'calculation' and not self.chart.all_series_hidden():
                self.plot_accent.flash()
            elif kind == 'display':
                self.range_bar.accent.flash()

    def reset_zoom(self):
        if self.zoom is not None:
            self.zoom = None
            self._view_changed()

    def _view_changed(self):
        self.sync_ui()
        self.chart.exploration_view_changed.emit()
        self.chart.refresh_readout()
        self.chart.update()

    def value_at(self, position):
        bounds = self.view_bounds()
        rect = self.chart.readout_plot_rect()
        if bounds is None or rect.isEmpty():
            return None
        fraction = max(0.0, min(1.0, (position.x() - rect.left()) / rect.width()))
        return bounds[0] + fraction * (bounds[1] - bounds[0])

    def mouse(self, event):
        if not self.mode:
            return False
        kind = event.type()
        inside = self.chart.readout_plot_rect().contains(event.position())
        if kind == QEvent.MouseButtonPress and event.button() == Qt.LeftButton and inside:
            self.cursor = self.value_at(event.position())
            if self.cursor is not None:
                if self.mode == 'zoom':
                    self.start = self.cursor
                    self.dragging = True
                else:
                    self.editing_endpoint = self.near_endpoint(self.cursor)
                    if self.editing_endpoint is None:
                        self.commit(self.cursor)
                    else:
                        self.dragging = True
                        self._points_before_drag = self.points
                        self.cursor = self.points[self.editing_endpoint]
                        self.update_result()
                self.update_mode_label(self.full_bounds(), False)
                self.chart.update()
            return True
        if kind == QEvent.MouseMove and (inside or self.dragging):
            self.cursor = self.value_at(event.position())
            if self.editing_endpoint is not None and self.cursor is not None:
                self.move_endpoint(self.cursor)
            self.chart.update()
            return True
        if kind == QEvent.MouseButtonRelease and event.button() == Qt.LeftButton and self.dragging:
            self.dragging = False
            value = self.value_at(event.position())
            if self.editing_endpoint is not None:
                if value is not None:
                    self.move_endpoint(value)
                    changed = self.points != self._points_before_drag
                    self._points_before_drag = None
                    if changed:
                        self.finish_measurement()
                    else:
                        self.set_mode(None, focus=False)
                else:
                    self.set_mode(None, focus=False)
            elif value is not None:
                self.finish_zoom(value)
            return True
        return False

    def near_endpoint(self, value):
        bounds = self.view_bounds()
        if self.start is None and self.points and bounds:
            low, high = bounds
            threshold = (high - low) * 8 / max(1.0, self.chart.readout_plot_rect().width())
            candidates = [(abs(value - endpoint), index) for index, endpoint in enumerate(self.points)
                          if low <= endpoint <= high and abs(value - endpoint) <= threshold]
            if candidates:
                return min(candidates)[1]
        return None

    def move_endpoint(self, value):
        self.points = tuple(value if index == self.editing_endpoint else point
                            for index, point in enumerate(self.points))
        self.update_result()

    def cancel(self):
        if self.mode:
            self.set_mode(None, focus=False)
            return True
        if self.points:
            self.points = None
            self.update_result()
            self.chart.update()
            return True
        return False

    def key(self, event):
        key = event.key()
        if key == Qt.Key_Escape:
            return self.cancel()
        if not self.mode:
            return False
        bounds = self.view_bounds()
        if bounds is None:
            return False
        low, high = bounds
        value = self.cursor if self.cursor is not None else (low + high) / 2
        if key in (Qt.Key_Left, Qt.Key_Right):
            step = (high - low) * (0.1 if event.modifiers() & Qt.ShiftModifier else 0.01)
            value += step if key == Qt.Key_Right else -step
        elif key in (Qt.Key_Home, Qt.Key_End):
            value = low if key == Qt.Key_Home else high
        elif key not in (Qt.Key_Space, Qt.Key_Return, Qt.Key_Enter):
            return False
        self.cursor = max(low, min(value, high))
        if key in (Qt.Key_Space, Qt.Key_Return, Qt.Key_Enter) and not self.dragging:
            self.commit(self.cursor)
        self.chart.update()
        return True

    def commit(self, value):
        if self.start is None:
            self.start = value
            if self.mode == 'measure':
                self.points = None
            self.update_result()
        elif self.mode == 'measure':
            self.points = self.start, value
            self.finish_measurement()
        else:
            self.finish_zoom(value)

    def finish_measurement(self):
        self.set_mode(None, focus=False)
        self.result.accent.flash()

    def finish_zoom(self, value):
        if self.start is None:
            return
        start, end = sorted((self.start, value))
        bounds = self.view_bounds()
        if bounds is None:
            self.clear_gesture()
            return
        low, high = bounds
        view_width = self.chart.readout_plot_rect().width()
        full = self.full_bounds()
        minimum = max((high - low) * 4 / max(1.0, view_width), (full[1] - full[0]) / 10000)
        self.start = None
        if end - start >= minimum:
            self.zoom = None if (start, end) == full else (start, end)
            self.set_mode(None, focus=False)
            self._view_changed()
        else:
            self.update_result()
        self.chart.update()

    def samples(self, value):
        return [sample for sample in self.chart.exploration_samples(value)
                if self.chart.is_series_visible(sample.key)]

    @staticmethod
    def format_sample(sample):
        if sample.value is None or not math.isfinite(sample.value):
            return tr('无数据')
        return f'{sample.value:g} {sample.unit}'.rstrip()

    def update_result(self):
        full = self.full_bounds()
        hidden = full is not None and self.chart.all_series_hidden()
        self.update_mode_label(full, hidden)
        if full is None or hidden or self.mode == 'zoom':
            lines = []
        elif self.mode == 'measure' and self.start is not None:
            lines = [f"{tr('A 点')}: {self.start:g}"]
        elif self.points:
            a, b = self.points
            lines = [tr('A/B 结果（B − A）'),
                     f"{tr('A 点')}: {a:g} · {tr('B 点')}: {b:g}",
                     tr('横轴差值：{delta:+g}').format(delta=b - a)]
            left = {sample.key: sample for sample in self.samples(a)}
            for right in self.samples(b):
                first = left.get(right.key)
                if (first is not None and first.unit == right.unit and first.value is not None
                        and right.value is not None and math.isfinite(first.value) and math.isfinite(right.value)):
                    delta = f'{right.value - first.value:+g} {right.unit}'.rstrip()
                else:
                    delta = '—'
                lines.append(f'{right.name}: {delta}')
        else:
            lines = []
        text = '\n'.join(lines)
        if self.result.text() != text:
            self.result.setText(text)
        if not lines:
            self.stop_animations()
        self.result.setVisible(bool(lines))

    def update_rows(self, value):
        samples = self.samples(value) if value is not None else []
        self._cache_positions(value, self.view_bounds(), self.chart.readout_plot_rect(), samples)
        order = self.readout_sort.currentIndex()
        if order:
            def sort_key(sample):
                missing = sample.value is None or not math.isfinite(sample.value)
                # Only compare values directly within the same unit; keep missing last.
                return (sample.unit, missing, 0 if missing else sample.value * (1 if order == 1 else -1))
            samples.sort(key=sort_key)
        keys = {sample.key for sample in samples}
        focus = self.rows_host.window().focusWidget()
        removed_index = next((self.rows_layout.indexOf(row) for key, row in self.rows.items()
                              if row is focus and key not in keys), None)
        for key in self.rows.keys() - keys:
            row = self.rows.pop(key)
            self.rows_layout.removeWidget(row)
            row.hide()
            row.deleteLater()
        for index, sample in enumerate(samples):
            row = self.rows.get(sample.key)
            if row is None:
                row = self.rows[sample.key] = SampleRow(self, sample.key)
            target = index
            if self.rows_layout.indexOf(row) != target:
                self.rows_layout.removeWidget(row)
                self.rows_layout.insertWidget(target, row)
            reading = tr('无数据') if sample.value is None or not math.isfinite(sample.value) else f'{sample.value:g}'
            row.cells = (sample.name, reading, sample.unit)
            row.update()
            text = f'{sample.name}: {self.format_sample(sample)}'
            row.setText(text)
            row.setToolTip(text)
            row.setAccessibleName(text)
        self.pinned_row = self.pinned_row if self.pinned_row in keys else None
        self.hover_row = self.hover_row if self.hover_row in keys else None
        self.focus_row = self.focus_row if self.focus_row in keys else None
        self.rows_host.setVisible(bool(samples))
        self.readout_sort.setVisible(bool(samples))
        if focus is self.readout_sort and not samples and value is not None:
            self.chart._readout_text.setFocus(Qt.OtherFocusReason)
        elif removed_index is not None and value is not None:
            if samples:
                self.rows[samples[min(removed_index, len(samples) - 1)].key].setFocus(Qt.OtherFocusReason)
            else:
                self.chart._readout_text.setFocus(Qt.OtherFocusReason)
        self.sync_highlight()

    def _cache_positions(self, value, bounds, rect, samples):
        self._sample_geometry = (value, bounds, QRectF(rect))
        self._sample_positions = {sample.key: (sample.position, sample.color) for sample in samples
                                  if sample.position is not None}

    def sync_highlight(self):
        for key, row in self.rows.items():
            row.setChecked(key == self.pinned_row)
        active = next((key for key in (self.focus_row, self.hover_row, self.pinned_row) if key is not None), None)
        if active != self._active_sample:
            self._active_sample = active
            if active is None:
                self.sample_accent.stop()
            else:
                self.sample_accent.flash()
        self.chart.update()

    def draw(self, painter):
        bounds = self.view_bounds()
        rect = self.chart.readout_plot_rect()
        if bounds is None or rect.isEmpty():
            return
        low, high = bounds

        def pixel(value):
            normalized = (value - low) / (high - low)
            return rect.left() + rect.width() * max(0.0, min(1.0, normalized))

        def marker(value, name='', style=Qt.DashLine):
            if not low <= value <= high:
                return
            x = pixel(value)
            painter.setPen(QPen(chart_orange(), 1, style))
            painter.drawLine(QPointF(x, rect.top()), QPointF(x, rect.bottom()))
            if name:
                painter.setPen(chart_text())
                width = painter.fontMetrics().horizontalAdvance(name) + 6
                offset = -width - 3 if name == 'A' else 3
                painter.drawText(QPointF(max(rect.left() + 3, min(rect.right() - width, x + offset)),
                                         rect.top() + painter.fontMetrics().ascent() + 3), name)

        painter.save()
        painter.setClipRect(rect, Qt.IntersectClip)
        self.plot_accent.draw(painter, rect)
        if self.points:
            a, b = self.points
            xa, xb = sorted((pixel(a), pixel(b)))
            y = rect.top() + painter.fontMetrics().height() + 6
            painter.setPen(QPen(chart_orange(), 2))
            painter.drawLine(QPointF(xa, y), QPointF(xb, y))
            marker(a, 'A', Qt.SolidLine)
            marker(b, 'B', Qt.SolidLine)
        if self.mode == 'zoom' and self.start is not None and self.cursor is not None:
            xa, xb = sorted((pixel(self.start), pixel(self.cursor)))
            fill = QColor(chart_orange())
            fill.setAlpha(45)
            painter.fillRect(QRectF(xa, rect.top(), xb - xa, rect.height()), fill)
            marker(self.start)
        elif self.mode == 'measure' and self.start is not None:
            marker(self.start, 'A', Qt.SolidLine)
        if self.mode and self.cursor is not None:
            marker(self.cursor)
        key = next((key for key in (self.focus_row, self.hover_row, self.pinned_row) if key is not None), None)
        locked = self.chart.locked_readout_value
        if key is not None and locked is not None and low <= locked <= high:
            if self._sample_geometry != (locked, bounds, rect):
                self._cache_positions(locked, bounds, rect, self.samples(locked))
            point = self._sample_positions.get(key)
            if point is not None and rect.contains(point[0]):
                position, color = point
                painter.setBrush(Qt.NoBrush)
                painter.setPen(QPen(chart_text(), 3))
                painter.drawEllipse(position, 7, 7)
                painter.setPen(QPen(color, 2))
                painter.drawEllipse(position, 5, 5)
                if self.sample_accent.opacity > 0:
                    painter.save()
                    painter.setOpacity(painter.opacity() * self.sample_accent.opacity)
                    painter.drawEllipse(position, 10, 10)
                    painter.restore()
        painter.restore()
