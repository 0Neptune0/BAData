"""弹道、发射包线与拦截预览的 Qt 面板。"""

import math
from dataclasses import replace

from PySide6.QtCore import (
    QEasingCurve, QEvent, QPointF, QRect, QRectF, QSize, QTimer, Qt, Signal, QVariantAnimation,
)
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractSlider, QCheckBox, QComboBox, QDoubleSpinBox,
    QGridLayout, QGroupBox, QHBoxLayout, QLabel, QLayout, QPushButton, QSlider, QStyle, QStyleOptionComboBox,
    QStyleOptionFocusRect, QStylePainter, QVBoxLayout, QWidget,
)

from badata.i18n import i18n
from badata.battle.combat_mechanics import missile_accuracy_parameters, missile_hit_chance
from badata.catalog.configuration import effective_aim_times, shooting_range
from badata.i18n.i18n import tr
from badata.battle.trajectory_preview import (
    BALLISTIC_MISSILE, BOMB_TYPES, DEFAULT_GRAVITY, DIRECT, MISSILE_TYPES,
    PROFILE_APEX_RATIOS, PROFILE_TYPES, STRIKE_OFFSET_TYPES, SUPPORTED_TYPES, Preview,
    ammo_number, ballistic_missile_preview, bomb_release_boundary, direct_dispersion_guides,
    direct_preview, dispersion_slopes, guided_game_preview, height_at_distance,
    interception_preview, interception_targets, loft_switch_distance, missile_target_options,
    precision_bomb_boundary, profile_preview, projectile_engagement_range,
    projectile_fuse_radius, slant_range_boundaries,
)

from .chart_legend import ChartLegend
from .motion import animation_duration, motion_policy
from .record_artwork import ArtworkIcons
from .theme import (
    chart_axis, chart_bg, chart_error, chart_grid, chart_orange, chart_series_colors,
    chart_text, chart_tick,
)


# 弹道类型 ID → 中文名称
TRAJECTORY_TYPE_NAMES = {
    0: "特殊", 10: "直射武器弹道", 20: "曲射火炮弹道",
    100: "追踪导弹弹道", 110: "提前量追踪导弹弹道", 120: "提前量导弹弹道",
    200: "巡航导弹弹道", 30: "迫击炮弹道", 300: "弹道导弹弹道",
    40: "多管火箭炮弹道", 400: "低阻炸弹弹道", 410: "高阻炸弹弹道",
}


def get_trajectory_type_name(traj_id):
    """弹道类型ID → 中文名称"""
    zh_name = TRAJECTORY_TYPE_NAMES.get(traj_id, f"{tr('弹道类型 ')}{traj_id}")
    return i18n.trajectory_type_name(traj_id, zh_name)


def dispersion_angle_text(lateral, pitch):
    return tr("散布角上限（未修正）：横向 {lateral:.3g}° / 俯仰 {pitch:.3g}°").format(
        lateral=math.degrees(math.atan(lateral)), pitch=math.degrees(math.atan(pitch)))


def _control_text(zh, en):
    return en if i18n.get_language() == 'en' else zh


def _translucent(color, alpha):
    color = QColor(color)
    color.setAlpha(alpha)
    return color


class TrajectoryChartWidget(QWidget):
    """Side elevation in game metres; dashed lines denote illustrative geometry."""

    preview_changed = Signal()
    legend_changed = Signal()

    def __init__(self):
        super().__init__()
        self.setMinimumSize(280, 260)
        self.setMouseTracking(True)
        # Fade only plotted data: axes, legends, controls and hover geometry stay stable.
        self._introduced = False
        self._data_opacity = 1.0
        self._intro = QVariantAnimation(self)
        self._intro.setStartValue(0.68)
        self._intro.setEndValue(1.0)
        self._intro.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._intro.valueChanged.connect(self._set_data_opacity)
        self._endpoint = None
        self._pulse = QVariantAnimation(self)
        self._pulse.setStartValue(1.0)
        self._pulse.setEndValue(0.0)
        self._pulse.valueChanged.connect(self._update_endpoint)
        self._pulse.finished.connect(self._clear_endpoint)
        self._inspection = None
        self._inspection_label = None
        motion_policy.changed.connect(self._motion_changed)
        self.series = []
        self.interception = False
        self.interception_arcs = ()
        self.interception_launch_point = None
        self.equal_scale = False
        self.preview = None
        self.playhead = None
        self.illustrative = False
        self.cumulative = False
        self.envelope = False
        self.bomb_dispersion_ammo = None
        self.inner_arc = None  # Non-None denotes a missile range section.
        self.empty_message = "当前参数无法生成直射轨迹"
        self.height_timer = QTimer(self, singleShot=True, interval=0)
        self.height_timer.timeout.connect(self.fit_chart_height)
        self.preview_changed.connect(self.fit_chart_height)
        self.preview_changed.connect(self._maybe_introduce_data)
        self.preview_changed.connect(self._clear_interaction)

    def _set_data_opacity(self, opacity):
        self._data_opacity = opacity
        if self.isVisible():
            self.update()

    def _motion_changed(self, _mode):
        self._finish_intro()
        self._clear_endpoint()

    def flash_endpoint(self, at_end):
        self._clear_endpoint()
        duration = animation_duration(self, 160)
        if duration:
            self._endpoint = at_end
            self._pulse.setDuration(duration)
            self._pulse.start()
            self.update()

    def _update_endpoint(self, _value):
        if self._endpoint is not None:
            self.update()

    def _clear_endpoint(self):
        if self._endpoint is not None:
            self._endpoint = None
            self._pulse.stop()
            self.update()

    def _clear_interaction(self):
        self._clear_endpoint()
        self._set_inspection(None)
        self.setToolTip('')

    def _maybe_introduce_data(self):
        if not self.isVisible():
            return
        if self.preview is None and not self.series:
            self._finish_intro()
        elif not self._introduced:
            self._introduced = True
            duration = animation_duration(self, 160)
            if duration:
                self._intro.setDuration(duration)
                self._set_data_opacity(self._intro.startValue())
                self._intro.start()

    def _finish_intro(self):
        self._intro.stop()
        if self._data_opacity != 1.0:
            self._set_data_opacity(1.0)

    def showEvent(self, event):
        super().showEvent(event)
        self._maybe_introduce_data()

    def hideEvent(self, event):
        self._finish_intro()
        self._clear_endpoint()
        super().hideEvent(event)

    def add_legend(self, layout):
        legend = ChartLegend()
        layout.addWidget(legend)

        def refresh():
            entries = self.legend_entries()
            legend.set_entries(entries)
            legend.setVisible(bool(entries))

        self.preview_changed.connect(refresh)
        self.legend_changed.connect(refresh)
        refresh()
        self._inspection_label = QLabel()
        self._inspection_label.setWordWrap(True)
        self._inspection_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self._inspection_label.setFocusPolicy(Qt.NoFocus)
        layout.addWidget(self._inspection_label)
        self._refresh_inspection()
        return legend

    def legend_entries(self):
        if self.preview is None and not self.series:
            return []
        colors = chart_series_colors()
        blue, orange, text = colors[0], chart_orange(), chart_text()
        entries = []

        def add(label, color, style='line'):
            entries.append((tr(label), color, style))

        if self.series:
            if self.interception_arcs:
                add("接战射程边界", orange, 'dash')
            for preview, illustrative, index in self.series:
                color = colors[index % len(colors)]
                if self.interception:
                    add("来袭弹轨迹" if index == 0 else "拦截弹轨迹", color, 'dash' if illustrative else 'line')
                if preview.proximity_triggered:
                    add("近炸触发位置（圆环）", color, 'ring')
            # The comparison's source rows already provide the per-curve line key.
            # These marker and auxiliary-line conventions apply to any source color.
            if any(p.dispersion_guides for p, _, _ in self.series):
                add("俯仰散布参考轨迹", _translucent(text, 145), 'dot')
            if any(p.terminal_start is not None and not illustrative for p, illustrative, _ in self.series):
                add("末段切线示意", text, 'dash')
            add("轨迹终点", text, 'marker')
            if self.interception_launch_point is not None:
                add("拦截弹发射时的来袭弹位置（菱形）", orange, 'diamond')
            if self.equal_scale and not self.interception and any(p.target is not None for p, _, _ in self.series):
                add("发射时的目标位置（菱形）", text, 'diamond')
        elif self.inner_arc is not None:
            add("允许发射的斜距区间", _translucent(blue, 45), 'area')
            add("发射斜距边界", blue)
        elif self.envelope:
            add("允许投放区域", _translucent(blue, 45), 'area')
            add("投放距离边界", blue, 'dash' if len(self.preview.points) > 1 else 'line')
        else:
            add("示意轨迹" if self.illustrative else "标称轨迹", blue, 'dash' if self.illustrative else 'line')
            if self.preview.dispersion_guides:
                add("俯仰散布参考轨迹", _translucent(blue, 145), 'dot')
            if self.preview.terminal_start is not None:
                add("末段切线示意", orange, 'dash')
            add("发射点", blue, 'marker')
            add("轨迹终点", orange, 'marker')
            if self.equal_scale and not self.interception and self.preview.target is not None:
                add("发射时的目标位置（菱形）", orange, 'diamond')
        if self.playhead is not None:
            add("播放位置", text, 'ring')
        return entries

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.StyleChange and hasattr(self, '_pulse') and not animation_duration(self, 160):
            self._finish_intro()
            self._clear_endpoint()
        if event.type() in (QEvent.PaletteChange, QEvent.StyleChange, QEvent.LanguageChange):
            self.legend_changed.emit()
        if event.type() in (QEvent.FontChange, QEvent.StyleChange) and getattr(self, 'equal_scale', False):
            self.height_timer.start()

    def available_plot_rect(self):
        metrics = self.fontMetrics()
        left = max(60, metrics.horizontalAdvance("-20000") + metrics.height() + 12)
        right = 24  # End tick text is clamped to the canvas by paintEvent.
        top = max(16, metrics.height())
        bottom = max(47, 2 * metrics.height() + 12)
        return QRectF(left, top, self.width() - left - right, self.height() - top - bottom)

    def plot_rect(self):
        rect = self.available_plot_rect()
        if self.equal_scale and (self.preview is not None or self.series) and not rect.isEmpty():
            distance, low, high = self.data_bounds()
            # When height limits the scale, leave unused space on the right of the plot.
            rect.setWidth(min(rect.width(), rect.height() * distance / (high - low)))
        return rect

    def playback_clock(self):
        previews = [preview for preview, _, _ in self.series] if self.series else [self.preview]
        duration = max((p.seconds for p in previews if p and p.seconds is not None), default=None)
        return duration

    def series_progress(self, preview):
        if preview.seconds is None:
            return self.playhead
        return min(1.0, self.playhead * self.playback_clock() / preview.seconds) if preview.seconds else 1.0

    def scale_control(self):
        control = QCheckBox(tr("横纵坐标等比例（1:1）"))
        control.setToolTip(tr("菱形表示发射时的目标位置。横轴通常止于最远目标点；移动目标的飞行轨迹超出时，横轴会随之延伸。"))
        control.toggled.connect(self.set_equal_scale)
        return control

    def set_equal_scale(self, equal):
        self.equal_scale = equal
        self._set_inspection(None)
        self.fit_chart_height()
        self.legend_changed.emit()
        self.update()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.equal_scale and event.size().width() != event.oldSize().width():
            # Apply size constraints after the parent finishes its layout pass.
            self.height_timer.start()

    def fit_chart_height(self):
        self.height_timer.stop()
        if not self.equal_scale or (self.preview is None and not self.series):
            if self.minimumHeight() == self.maximumHeight():
                self.setMaximumHeight(16777215)
                self.setMinimumHeight(260)
            return
        rect = self.available_plot_rect()
        distance, low, high = self.data_bounds()
        margins = self.height() - rect.height()
        height = margins + max(1.0, rect.width()) * (high - low) / distance
        requested = round(max(150, min(800, height)))
        if self.minimumHeight() != requested or self.maximumHeight() != requested:
            self.setFixedHeight(requested)

    def horizontal_origin(self):
        if self.interception and self.series:
            return min(0.0, min(x for preview, _, _ in self.series for x, _ in preview.points))
        return 0.0

    def data_bounds(self):
        previews = [preview for preview, _, _ in self.series] if self.series else [self.preview]
        points = [point for preview in previews for trace in (preview.points, *preview.dispersion_guides)
                  for point in trace]
        targets = [preview.target for preview in previews if preview.target is not None]
        if self.equal_scale and targets and not self.interception:
            distance = max(x for x, _ in targets)
            # A moving target's launch position is only a reference, not a flight limit.
            for preview in previews:
                if preview.target_radial_speed:
                    distance = max(distance, max(x for x, _ in preview.points))
            points = [point for point in points if point[0] <= distance] + targets
            # Include the height where an overshooting curve crosses the boundary.
            for preview in previews:
                for a, b in zip(preview.points, preview.points[1:]):
                    if a[0] <= distance < b[0]:
                        y = a[1] + (b[1] - a[1]) * (distance - a[0]) / (b[0] - a[0])
                        points.append((distance, y))
                        break
        else:
            distance = max(0.0, max(x for x, _ in points)) - self.horizontal_origin() or 1.0
        low = min(y for _, y in points)
        high = max(y for _, y in points)
        pad = max(0.5, (high - low) * 0.08)
        return distance, low - pad, high + pad

    def axis_bounds(self, rect):
        distance, low, high = self.data_bounds()
        if self.equal_scale and not rect.isEmpty():
            scale = rect.width() / distance
            extra = max(0.0, (rect.height() / scale - (high - low)) / 2)
            low, high = low - extra, high + extra
        return distance, low, high

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.fillRect(self.rect(), chart_bg())
        if self.preview is None and not self.series:
            painter.setPen(chart_error())
            painter.drawText(self.rect().adjusted(12, 4, -12, -4), Qt.AlignCenter | Qt.TextWordWrap,
                             tr(self.empty_message))
            return
        rect = self.plot_rect()
        if rect.isEmpty():
            return
        points = self.preview.points if self.preview else ()
        distance, low, high = self.axis_bounds(rect)
        metrics = painter.fontMetrics()
        if self.inner_arc is not None:
            scale = min(rect.width() / distance, rect.height() / (high - low))
            width, height = distance * scale, (high - low) * scale
            rect = QRectF(rect.center().x() - width / 2, rect.center().y() - height / 2, width, height)

        origin = self.horizontal_origin()

        def project(x, y):
            return QPointF(rect.left() + (x - origin) / distance * rect.width(),
                           rect.bottom() - (y - low) / (high - low) * rect.height())

        tick_width = max(metrics.horizontalAdvance(f"{x:.0f}") for x in (origin, origin + distance))
        tick_step = max(52, tick_width + 12)
        divisions = max(1, min(5, int(rect.width() / tick_step)))
        first_tick = 1 if divisions == 1 and rect.width() < tick_width + 6 else 0
        for i in range(first_tick, divisions + 1):
            x = rect.left() + rect.width() * i / divisions
            painter.setPen(chart_grid())
            painter.drawLine(QPointF(x, rect.top()), QPointF(x, rect.bottom()))
            painter.setPen(chart_tick())
            text = f"{origin + distance * i / divisions:.0f}"
            left = max(0, min(x - metrics.horizontalAdvance(text) / 2,
                              self.width() - metrics.horizontalAdvance(text)))
            painter.drawText(QPointF(left, rect.bottom() + metrics.height()), text)
        divisions = max(1, min(4, int(rect.height() / (metrics.height() + 7))))
        for i in range(divisions + 1):
            y = rect.bottom() - rect.height() * i / divisions
            painter.setPen(chart_grid())
            painter.drawLine(QPointF(rect.left(), y), QPointF(rect.right(), y))
            painter.setPen(chart_tick())
            value = low + (high - low) * i / divisions
            text = f"{value:.1f}".removesuffix(".0")
            if metrics.horizontalAdvance(text) > rect.left() - metrics.height() - 14:
                text = f"{value:.0f}"
            painter.drawText(QPointF(rect.left() - 6 - metrics.horizontalAdvance(text),
                                      y + metrics.ascent() / 3), text)

        if low <= 0 <= high:
            painter.setPen(QPen(chart_axis(), 1, Qt.DotLine))
            painter.drawLine(project(0, 0), project(origin + distance, 0))
        painter.save()
        painter.setOpacity(self._data_opacity)
        if self.interception_arcs:
            painter.save()
            painter.setClipRect(rect)
            painter.setPen(QPen(chart_orange(), 1, Qt.DashLine))
            for arc in self.interception_arcs:
                if arc:
                    painter.drawPolyline([project(x, y) for x, y in arc])
                    if origin < 0:
                        painter.drawPolyline([project(-x, y) for x, y in arc])
            painter.restore()
        color = chart_series_colors()[0]
        line = [project(x, y) for x, y in points]
        painter.save()
        if self.equal_scale and not self.envelope and self.inner_arc is None:
            # Leave room for playhead strokes, but do not draw beyond the target-side axis.
            painter.setClipRect(rect.adjusted(-8, -8, 0, 8))
        def draw_dispersion_guides(preview, color):
            if preview.dispersion_guides:
                painter.setPen(QPen(_translucent(color, 145), 1, Qt.DotLine))
                for trace in preview.dispersion_guides:
                    painter.drawPolyline([project(x, y) for x, y in trace])

        if self.series:
            colors = chart_series_colors()
            for preview, illustrative, index in self.series:
                color = colors[index % len(colors)]
                draw_dispersion_guides(preview, color)
                vertices = [project(x, y) for x, y in preview.points]
                terminal = preview.terminal_start
                painter.setPen(QPen(color, 2, Qt.DashLine if illustrative else Qt.SolidLine))
                painter.drawPolyline(vertices if terminal is None else vertices[:terminal + 1])
                if terminal is not None:
                    painter.setPen(QPen(color, 2, Qt.DashLine))
                    painter.drawPolyline(vertices[terminal:])
                painter.setPen(Qt.NoPen)
                painter.setBrush(color)
                painter.drawEllipse(vertices[-1], 4, 4)
                if preview.proximity_triggered:
                    painter.setBrush(Qt.NoBrush)
                    painter.setPen(QPen(color, 2))
                    painter.drawEllipse(vertices[-1], 8, 8)
                    painter.setBrush(color)
                if self.playhead is not None and (not preview.times or
                        self.playhead * self.playback_clock() >= preview.times[0]):
                    painter.setPen(QPen(chart_text(), 2))
                    painter.drawEllipse(project(*preview.position(self.series_progress(preview))), 7, 7)
        elif self.inner_arc is not None:
            inner = [project(x, y) for x, y in self.inner_arc]
            painter.setPen(Qt.NoPen)
            painter.setBrush(_translucent(color, 45))
            painter.drawPolygon(line + inner[::-1])
            painter.setPen(QPen(color, 2))
            painter.drawPolyline(line)
            if inner:
                painter.drawPolyline(inner)
        elif self.envelope:
            painter.setPen(Qt.NoPen)
            painter.setBrush(_translucent(color, 45))
            painter.drawPolygon(line + [project(0, points[-1][1]), project(0, points[0][1])])
            if len(line) == 1:
                painter.setPen(QPen(color, 2))
                painter.drawLine(project(0, points[0][1]), line[0])
            painter.setPen(QPen(color, 2, Qt.DashLine))
            painter.drawPolyline(line)
        else:
            draw_dispersion_guides(self.preview, color)
            painter.setPen(QPen(color, 2, Qt.DashLine if self.illustrative else Qt.SolidLine))
            terminal = self.preview.terminal_start
            painter.drawPolyline(line if terminal is None else line[:terminal + 1])
            if terminal is not None:
                painter.setPen(QPen(chart_orange(), 2, Qt.DashLine))
                painter.drawPolyline(line[terminal:])
            painter.setPen(Qt.NoPen)
            painter.setBrush(color)
            painter.drawEllipse(project(*points[0]), 3, 3)
            painter.setBrush(chart_orange())
            painter.drawEllipse(project(*points[-1]), 4, 4)
            if self.playhead is not None:
                painter.setPen(QPen(chart_text(), 2))
                painter.drawEllipse(project(*self.preview.position(self.playhead)), 7, 7)
        painter.restore()
        if self.interception_launch_point is not None:
            center = project(*self.interception_launch_point)
            painter.setPen(QPen(chart_orange(), 2))
            painter.setBrush(chart_bg())
            painter.drawPolygon([center + QPointF(dx, dy) for dx, dy in ((-5, 0), (0, -5), (5, 0), (0, 5))])
        if self.equal_scale and not self.interception and not self.envelope and self.inner_arc is None:
            traces = [(p, chart_series_colors()[i % len(chart_series_colors())]) for p, _, i in self.series]
            if not traces:
                traces = [(self.preview, chart_orange())]
            for preview, color in traces:
                if preview.target is not None:
                    center = project(*preview.target)
                    painter.setPen(QPen(color, 2))
                    painter.setBrush(chart_bg())
                    painter.drawPolygon([center + QPointF(dx, dy) for dx, dy in ((-5, 0), (0, -5), (5, 0), (0, 5))])
        painter.restore()  # Plot data opacity; axis titles remain fully legible.
        if self._inspection is not None:
            center = project(self._inspection.x(), self._inspection.y())
            if rect.contains(center):
                painter.setPen(QPen(chart_tick(), 1, Qt.DashLine))
                painter.drawLine(QPointF(center.x(), rect.top()), QPointF(center.x(), rect.bottom()))
                painter.setPen(QPen(chart_text(), 2))
                painter.setBrush(Qt.NoBrush)
                painter.drawRect(QRectF(center.x() - 4, center.y() - 4, 8, 8))
        if self._endpoint is not None:
            painter.setOpacity(float(self._pulse.currentValue() or 0))
            painter.setPen(QPen(chart_orange(), 2))
            painter.setBrush(Qt.NoBrush)
            previews = [p for p, _, _ in self.series] if self.series else [self.preview]
            for preview in previews:
                if not self._endpoint and self.series and preview.times and preview.times[0] > 0:
                    continue  # A later-starting trace has no marker at the shared start.
                center = project(*preview.points[-1 if self._endpoint else 0])
                if rect.adjusted(-0.01, -0.01, 0.01, 0.01).contains(center):
                    painter.drawEllipse(center, 11, 11)
            painter.setOpacity(1.0)
        if self.hasFocus():
            option = QStyleOptionFocusRect()
            option.initFrom(self)
            option.rect = self.rect().adjusted(2, 2, -2, -2)
            option.backgroundColor = chart_bg()
            self.style().drawPrimitive(QStyle.PE_FrameFocusRect, option, painter, self)
        painter.setPen(chart_text())
        # Equal scaling can make the data rectangle very narrow. Keep axis titles
        # on the canvas rather than squeezing them into that rectangle.
        painter.drawText(QRectF(8, self.height() - metrics.height() - 3,
                                self.width() - 16, metrics.height()), Qt.AlignCenter,
                         tr("累计水平路程 (m)" if self.cumulative else "水平距离 (m)"))
        painter.save()
        painter.translate(metrics.height() / 2 + 4, (self.height() - metrics.height()) / 2)
        painter.rotate(-90)
        span = self.height() - metrics.height() - 8
        title = tr("投放高差 (m)" if self.envelope else "相对发射点高差 (m)")
        painter.drawText(QRectF(-span / 2, -metrics.height() / 2, span, metrics.height()),
                         Qt.AlignCenter, metrics.elidedText(title, Qt.ElideMiddle, max(0, int(span))))
        painter.restore()

    def enable_inspection(self):
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAccessibleName(_control_text('弹道绘图区', 'Trajectory plot'))
        self._refresh_inspection()

    def _inspection_hint(self):
        return _control_text('单击或按回车固定查看点，方向键移动，Esc 清除。查看不影响播放。',
                             'Click or press Enter to pin a point, use arrow keys to move it, '
                             'or Esc to clear. Inspection does not change playback.')

    def _set_inspection(self, point):
        if point != self._inspection:
            self._inspection = point
            self._refresh_inspection()
            self.update()

    def _refresh_inspection(self):
        if self._inspection_label is None:
            return
        self._inspection_label.setVisible(self._inspection is not None)
        if self._inspection is None:
            self._inspection_label.clear()
            if self.focusPolicy() != Qt.NoFocus:
                self.setAccessibleDescription(self._inspection_hint())
            return
        x, y = self._inspection.x(), self._inspection.y()
        x_title = tr('累计水平路程' if self.cumulative else '水平距离')
        self._inspection_label.setText(tr(
            '读数已锁定 · {x_title} {x:.1f} m · 相对发射点高差 {y:+.1f} m').format(x_title=x_title, x=x, y=y))
        self.setAccessibleDescription(self._inspection_label.text() + ' ' + _control_text('Esc 清除。', 'Esc to clear.'))

    def _can_inspect(self):
        return self.focusPolicy() != Qt.NoFocus and bool(self.preview is not None or self.series)

    def mousePressEvent(self, event):
        if self._can_inspect() and event.button() == Qt.LeftButton:
            rect = self.plot_rect()
            if not rect.isEmpty() and rect.contains(event.position()):
                distance, low, high = self.axis_bounds(rect)
                self._set_inspection(QPointF(
                    self.horizontal_origin() + distance * (event.position().x() - rect.left()) / rect.width(),
                    high - (high - low) * (event.position().y() - rect.top()) / rect.height()))
                event.accept()
                return
        super().mousePressEvent(event)

    def keyPressEvent(self, event):
        key = event.key()
        if key == Qt.Key_Escape and self._inspection is not None:
            self._set_inspection(None)
            event.accept()
            return
        if self._can_inspect() and key in (Qt.Key_Enter, Qt.Key_Return, Qt.Key_Left, Qt.Key_Right,
                                            Qt.Key_Up, Qt.Key_Down):
            distance, low, high = self.axis_bounds(self.plot_rect())
            origin = self.horizontal_origin()
            point = self._inspection if self._inspection is not None else QPointF(origin + distance / 2, (low + high) / 2)
            dx = distance * 0.01 * ((key == Qt.Key_Right) - (key == Qt.Key_Left))
            dy = (high - low) * 0.01 * ((key == Qt.Key_Up) - (key == Qt.Key_Down))
            self._set_inspection(QPointF(max(origin, min(origin + distance, point.x() + dx)),
                                         max(low, min(high, point.y() + dy))))
            event.accept()
            return
        super().keyPressEvent(event)

    def mouseMoveEvent(self, event):
        rect = self.plot_rect()
        if self.interception and self.series and rect.contains(event.position()):
            distance, low, high = self.axis_bounds(rect)
            x = self.horizontal_origin() + (event.position().x() - rect.left()) / rect.width() * distance
            y = low + (rect.bottom() - event.position().y()) / rect.height() * (high - low)
            self.setToolTip(tr("水平 {x:.1f} m · 相对高度 {y:+.1f} m").format(x=x, y=y))
        elif self.preview and self.envelope and rect.contains(event.position()):
            points = self.preview.points
            low, high = points[0][1], points[-1][1]
            pad = max(0.5, (high - low) * 0.08)
            h = low - pad + (rect.bottom() - event.position().y()) / rect.height() * (high - low + 2 * pad)
            if low <= h <= high:
                boundary = height_at_distance(tuple((y, x) for x, y in points), h)
                text = tr("高差 {h:.1f} m · 水平距离门槛 {d:.1f} m").format(h=h, d=boundary)
                distance = (event.position().x() - rect.left()) / rect.width() * self.axis_bounds(rect)[0]
                if self.bomb_dispersion_ammo is not None and distance < boundary:
                    slant = math.hypot(distance, h)
                    text += "\n" + tr("所选投放斜距：{distance:.1f} m").format(distance=slant)
                    text += "\n" + dispersion_angle_text(*dispersion_slopes(self.bomb_dispersion_ammo, slant))
                self.setToolTip(text)
            else:
                self.setToolTip("")
        elif self.preview and not self.cumulative and self.inner_arc is None and rect.contains(event.position()):
            points = self.preview.points
            distance, _, _ = self.axis_bounds(rect)
            x = (event.position().x() - rect.left()) / rect.width() * distance
            self.setToolTip(tr("水平 {x:.1f} m · 相对高度 {y:+.1f} m").format(
                x=x, y=height_at_distance(points, x)) if x <= points[-1][0] else "")
        else:
            self.setToolTip("")
        super().mouseMoveEvent(event)


class TrajectoryPlayback(QWidget):
    position_changed = Signal()

    def __init__(self, chart):
        super().__init__()
        self.chart = chart
        self.timer = QTimer(self, interval=30)
        self.timer.timeout.connect(self.advance)
        self.elapsed = 0.0
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(3)
        readout = _LaunchToolbar()
        layout.addLayout(readout)
        self.button = QPushButton(tr("播放轨迹"))
        self.button.clicked.connect(self.toggle)
        readout.addWidget(self.button)
        self.start_button = QPushButton(_control_text('跳到起点', 'Go to start'))
        self.start_button.setToolTip(_control_text('跳到起点（进度条 Home）', 'Go to start (Home on the slider)'))
        self.start_button.clicked.connect(self.jump_to_start)
        readout.addWidget(self.start_button)
        self.end_button = QPushButton(_control_text('跳到终点', 'Go to end'))
        self.end_button.setToolTip(_control_text('跳到终点（进度条 End）', 'Go to end (End on the slider)'))
        self.end_button.clicked.connect(self.jump_to_end)
        readout.addWidget(self.end_button)
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setRange(0, 1000)
        self.slider.setAccessibleName(tr("轨迹进度"))
        self.slider.setAccessibleDescription(_control_text(
            '方向键调整进度，Home 跳到起点，End 跳到终点。',
            'Use arrow keys to seek, Home to go to the start, or End to go to the end.'))
        self.slider.sliderPressed.connect(self._manual_seek)
        chart.enable_inspection()
        self.slider.installEventFilter(self)
        self.slider.valueChanged.connect(self.seek)
        self.slider.actionTriggered.connect(self.seek_action)
        self.label = QLabel()
        self.label.setMinimumWidth(self.label.fontMetrics().horizontalAdvance("000.00 / 000.00 s"))
        readout.addWidget(self.label)
        layout.addWidget(self.slider)

    def reset(self):
        self.pause()
        self.slider.setValue(0)
        self.seek(0)
        self.setVisible(self.chart.preview is not None or bool(self.chart.series))

    def seek(self, value):
        progress = value / self.slider.maximum()
        duration = self.chart.playback_clock()
        self.label.setText(f"{duration * progress:.2f} / {duration:.2f} s" if duration is not None
                           else f"{progress:.0%}")
        clock_hint = tr('已播放时间 / 总时长' if duration is not None else '示意进度，不代表实际飞行时间。')
        self.label.setToolTip(clock_hint)
        self.label.setAccessibleName(tr('已播放时间 / 总时长' if duration is not None else '示意进度'))
        had_playhead = self.chart.playhead is not None
        self.chart.playhead = progress if self.chart.preview is not None or self.chart.series else None
        if had_playhead != (self.chart.playhead is not None):
            self.chart.legend_changed.emit()
        self.chart.update()
        self.position_changed.emit()

    def eventFilter(self, watched, event):
        if watched is self.slider and event.type() == QEvent.KeyPress:
            if event.key() in (Qt.Key_Home, Qt.Key_End):
                if not event.isAutoRepeat():
                    self._jump(event.key() == Qt.Key_End)
                return True
        return super().eventFilter(watched, event)

    def _manual_seek(self):
        self.pause()
        self.chart._clear_endpoint()

    def seek_action(self, action):
        if action != QAbstractSlider.SliderAction.SliderNoAction.value:
            self._manual_seek()
        self.elapsed = self.slider.sliderPosition() / self.slider.maximum()

    def jump_to_start(self):
        self._jump(False)

    def jump_to_end(self):
        self._jump(True)

    def _jump(self, at_end):
        if self.chart.preview is None and not self.chart.series:
            return
        self._manual_seek()
        self.slider.setValue(self.slider.maximum() if at_end else self.slider.minimum())
        self.elapsed = float(at_end)
        self.chart.flash_endpoint(at_end)

    def pause(self):
        self.timer.stop()
        self.button.setText(tr("播放轨迹"))

    def toggle(self):
        if self.timer.isActive():
            self.pause()
        elif self.chart.preview is not None or self.chart.series:
            self.chart._clear_endpoint()
            if self.slider.value() == self.slider.maximum():
                self.slider.setValue(0)
            self.elapsed = self.slider.value() / self.slider.maximum()
            self.button.setText(tr("暂停轨迹"))
            self.timer.start()

    def advance(self):
        if self.chart.preview is None and not self.chart.series:
            self.pause()
            return
        seconds = self.chart.playback_clock()
        duration = max(0.2, seconds if seconds is not None else 6.0)
        self.elapsed = min(1.0, self.elapsed + self.timer.interval() / 1000 / duration)
        self.slider.setValue(round(self.elapsed * self.slider.maximum()))
        if self.elapsed >= 1:
            self.pause()

    def hideEvent(self, event):
        self.pause()
        super().hideEvent(event)


class MissileRangePanel(QWidget):
    """Ordinary target range filter, without weapon/target state checks."""

    def __init__(self, ammo, *, airborne=None):
        super().__init__()
        self.ammo = ammo
        self.radar = None
        layout = QVBoxLayout(self)
        form = _LaunchToolbar()
        layout.addLayout(form)
        self.target = _LaunchComboBox()
        self.target.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.target.setMinimumContentsLength(16)
        for label, key, _ in missile_target_options(ammo, include_point=True):
            self.target.addItem(tr(label), key)
        self.target.setPlaceholderText(tr("无可显示的普通目标类型"))
        self.target.setEnabled(self.target.count() > 1)
        form.addField(tr("目标类型"), self.target)
        self.target.currentTextChanged.connect(self.target.setToolTip)
        self.target.setToolTip(self.target.currentText())
        self.motion = None
        if airborne is not None:
            def field(label, lo, hi, suffix):
                control = QDoubleSpinBox()
                control.setRange(lo, hi)
                control.setSuffix(suffix)
                form.addField(tr(label), control)
                control.valueChanged.connect(self.refresh_motion)
                return control

            self.target_speed = field("目标速度", 0, 2000, " m/s")
            self.target_heading = field("目标相对航向（0°远离）", -180, 180, "°")
            if airborne:
                self.carrier_speed = field("载具初速", 0, 2000, " m/s")
                self.launch_angle = field("发射俯仰角", -90, 90, "°")
            self.motion = QLabel()
            self.motion.setWordWrap(True)
            self.motion.setToolTip(tr("运动条件不改变游戏的逐弹药距离判定。"))
            layout.addWidget(self.motion)
            self.refresh_motion()
        note = QLabel(tr("阴影表示普通目标的发射斜距区间，含内外边界。不计发射角、锁定或弹体拦截。"))
        note.setWordWrap(True)
        layout.addWidget(note)
        self.chart = TrajectoryChartWidget()
        layout.addWidget(self.chart)
        self.chart_legend = self.chart.add_legend(layout)
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)
        self.target.currentIndexChanged.connect(self.refresh)
        self.refresh()

    def refresh_motion(self):
        heading = math.radians(self.target_heading.value())
        speed = self.target_speed.value()
        text = tr("目标径向速度 {radial:+.1f} m/s，横向速度 {lateral:+.1f} m/s").format(
            radial=speed * math.cos(heading), lateral=speed * math.sin(heading))
        if hasattr(self, "carrier_speed"):
            text += " · " + tr("载具初速 {speed:g} m/s，发射俯仰角 {angle:+g}°").format(
                speed=self.carrier_speed.value(), angle=self.launch_angle.value())
        self.motion.setText(text)

    def refresh(self):
        minimum = max(0.0, ammo_number(self.ammo, "MinimalRange"))
        band = self.target.currentData()
        self.chart.empty_message = ("当前高度档没有可绘制的射程区间" if band is not None
                                    else "无可显示的普通目标类型")
        maximum = shooting_range(self.ammo, band, self.radar) if band is not None else 0
        outer, inner = slant_range_boundaries(minimum, maximum)
        self.chart.preview = Preview(outer) if outer else None
        self.chart.inner_arc = inner
        self.chart.preview_changed.emit()
        self.chart.update()
        self.summary.setText(tr("斜距：{lo:g}–{hi:g} m").format(lo=minimum, hi=maximum) if outer else "")


class TrajectoryPanel(QWidget):
    def __init__(self, ammo, gravity, *, bomb_gravity=None, disable_bomb_laser=None,
                 airborne=False, flight_band=None, ballistic_apoapsis=0):
        super().__init__()
        self.ammo = ammo
        self.ballistic_apoapsis = ballistic_apoapsis
        self.bomb_gravity = bomb_gravity
        self.disable_bomb_laser = disable_bomb_laser
        self.airborne = airborne
        self.flight_band = flight_band
        self.kind = ammo.get("TrajectoryType")
        self.gravity = gravity
        self.reference_range = max(ammo_number(ammo, field) for field in
                                   ("GroundRange", "LowAltRange", "HighAltRange"))
        default_range = next((d for field in ("GroundRange", "LowAltRange", "HighAltRange")
                              if (d := ammo_number(ammo, field)) > 0), 500)
        self.layout_box = QVBoxLayout(self)
        form = _LaunchToolbar()
        self.layout_box.addLayout(form)

        def input_field(label, low, high, value, suffix):
            spin = QDoubleSpinBox()
            spin.setRange(low, high)
            spin.setDecimals(1)
            spin.setSuffix(suffix)
            spin.setValue(value)
            spin.setKeyboardTracking(False)
            spin.valueChanged.connect(self.refresh)
            form.addField(tr(label), spin)
            return spin

        self.is_bomb = self.kind in BOMB_TYPES
        self.guided_bomb = self.is_bomb and (ammo.get("LaserGuided") is True or ammo_number(ammo, "Seeker") > 0)
        self.bomb_mode = None
        if self.kind == 400 and ammo.get("LaserGuided") is True and (ammo.get("TargetType") or 0) & 1:
            self.bomb_mode = QComboBox()
            self.bomb_mode.addItem(tr("精确打击"), True)
            self.bomb_mode.addItem(tr("轰炸航线"), False)
            self.layout_box.insertWidget(0, self.bomb_mode)
            self.bomb_mode.currentIndexChanged.connect(self.refresh)
        if self.is_bomb:
            self.speed = input_field("飞机当前速度", 1, 2000, 250, " m/s")
            if not airborne:
                self.height = input_field("图表高度上限", 1, 20000, 1000, " m")
        else:
            label = "发射点至打击坐标（水平距离）" if self.kind == BALLISTIC_MISSILE else "水平距离"
            self.distance = input_field(label, 1, 1000000, default_range, " m")
            if self.kind != BALLISTIC_MISSILE:
                self.height = input_field("目标高差", -20000, 20000, 0, " m")
        self.shape = None
        if self.kind == DIRECT:
            self.shape = input_field("重力倍率", 0, 10, 1, " ×")
            self.shape.setDecimals(3)
            self.shape.setSingleStep(0.1)
            note = tr("直射近似：静止目标、不计阻挡；基础重力 {g:g}，倍率可手动调整。彩色点线表示俯仰散布的侧视参考轨迹。").format(g=gravity)
        elif self.kind in PROFILE_TYPES:
            self.shape = input_field("示意弧高（距离百分比）", 0, 150,
                                     PROFILE_APEX_RATIOS[self.kind] * 100, " %")
            note = tr("曲射剖面示意：当前数据没有原版高度采样；弧高为手动参数，不代表游戏数值。")
        elif self.kind == BALLISTIC_MISSILE:
            note = tr("游戏预制采样段；橙色虚线为末段切线示意，不计入时间或动力段路程。")
        elif self.is_bomb:
            if ammo_number(ammo, "Seeker") > 0:
                note = tr("轰炸航线分支会跳过带寻标器的弹药；独立制导投放包线尚未核实。")
            else:
                note = tr("阴影内通过游戏轰炸航线的距离判定，边界不含。未计入航点、弹药状态或制导条件；不是弹体轨迹。")
                if self.guided_bomb and self.disable_bomb_laser is True:
                    note += " " + tr("当前档案在此轰炸航线分支关闭激光制导；图中不包含其他投放方式。")
        self.standard_note = f"{get_trajectory_type_name(self.kind)} · {note}"
        self.description = QLabel(self.standard_note)
        self.description.setWordWrap(True)
        self.layout_box.addWidget(self.description)
        self.chart = TrajectoryChartWidget()
        if self.is_bomb and ammo_number(ammo, "Seeker") <= 0 and any(dispersion_slopes(ammo)):
            self.chart.bomb_dispersion_ammo = ammo
        self.layout_box.addWidget(self.chart)
        self.chart_legend = self.chart.add_legend(self.layout_box)
        if not self.is_bomb:
            self.layout_box.addWidget(self.chart.scale_control())
        self.playback = None if self.is_bomb else TrajectoryPlayback(self.chart)
        if self.playback is not None:
            self.layout_box.addWidget(self.playback)
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        self.layout_box.addWidget(self.summary)
        self.refresh()

    def refresh(self):
        ammo, kind = self.ammo, self.kind
        if not self.is_bomb:
            distance = self.distance.value()
        if kind == BALLISTIC_MISSILE:
            preview = ballistic_missile_preview(
                distance, self.ballistic_apoapsis, terminal=True,
                muzzle_speed=ammo_number(ammo, "MuzzleVelocity"), acceleration=ammo_number(ammo, "Acceleration"),
                max_speed=ammo_number(ammo, "MaxSpeed"), burn_time=ammo_number(ammo, "BurnTime"))
            self.chart.empty_message = "当前档案缺少可用的弹道导弹峰高"
        elif kind == DIRECT:
            speed = ammo_number(ammo, "MuzzleVelocity")
            gravity = self.gravity * self.shape.value()
            preview = direct_preview(distance, self.height.value(), speed, gravity)
            if preview:
                lateral, pitch = dispersion_slopes(ammo, math.hypot(distance, self.height.value()))
                preview = replace(preview, dispersion_guides=direct_dispersion_guides(preview, speed, gravity, pitch))
        elif kind in PROFILE_TYPES:
            preview = profile_preview(distance, self.height.value(), distance * self.shape.value() / 100)
        elif self.is_bomb:
            boundary = ()
            precision = self.bomb_mode is not None and self.bomb_mode.currentData()
            self.description.setText(tr("精确打击：阴影同时满足目标建立距离和实数弹道解。假定机体水平、武器朝前，未计入瞄准角、航向和武器状态，不保证投放。")
                                     if precision else self.standard_note)
            if not precision and ammo_number(ammo, "Seeker") > 0:
                reason = "独立制导投放包线尚未核实"
            elif self.airborne and self.flight_band is None:
                reason = "当前挂载缺少已核实的轰炸航线高度范围"
            elif not self.bomb_gravity or self.bomb_gravity < 0:
                reason = "当前档案缺少可用的投放重力参数"
            else:
                low, high = self.flight_band if self.airborne else (0, self.height.value())
                if precision:
                    speed = self.speed.value() + ammo_number(ammo, "MuzzleVelocity")
                    boundary = precision_bomb_boundary(ammo_number(ammo, "GroundRange"), speed,
                                                       self.bomb_gravity, high, min_height=low)
                else:
                    boundary = bomb_release_boundary(self.speed.value(), self.bomb_gravity, high, min_height=low)
                reason = "当前速度在此高度范围内无投放距离区间"
            preview = Preview(tuple((d, h) for h, d in boundary)) if boundary else None
            self.chart.empty_message = reason
        self.chart.preview = preview
        if self.playback is not None:
            self.playback.reset()
        self.chart.envelope = self.is_bomb
        self.chart.illustrative = kind in PROFILE_TYPES
        self.chart.setToolTip("")
        self.chart.update()

        details = []
        if self.is_bomb and self.flight_band is not None:
            low, high = self.flight_band
            details.append(tr("正常飞行目标高度：{low:g}–{high:g} m（假定投放点与地形高度基准一致）").format(
                low=low, high=high))
        if preview and not self.is_bomb:
            peak = max(y for _, y in preview.points)
            peak_label = "示意最高点 {peak:.1f} m" if kind in PROFILE_TYPES else "最高点（相对发射点）{peak:.1f} m"
            details.append(tr(peak_label).format(peak=peak))
            if preview.seconds is not None:
                duration_label = ("采样段用时约 {seconds:.2f} s" if kind == BALLISTIC_MISSILE
                                  else "飞行时间约 {seconds:.2f} s")
                details.append(tr(duration_label).format(seconds=preview.seconds))
            if kind == DIRECT and (lateral or pitch):
                details.append(dispersion_angle_text(lateral, pitch))
            if kind in PROFILE_TYPES or kind == BALLISTIC_MISSILE:
                target_distance = math.hypot(*preview.target)
                lateral, depth = dispersion_slopes(ammo, target_distance)
                if lateral or depth:
                    details.append(tr("曲射散布系数（未修正）：横向 {lateral:.2%} / 纵深 {depth:.2%}。实际偏移还取决于档案散布曲线。").format(
                        lateral=lateral, depth=depth))
            if kind == BALLISTIC_MISSILE and preview.powered_length is not None:
                details.append(tr("动力段路程：{length:.1f} m").format(length=preview.powered_length))
        if self.chart.bomb_dispersion_ammo is not None:
            details.append(tr("参考射程处：{angles}").format(angles=dispersion_angle_text(*dispersion_slopes(ammo))))
            if preview:
                details.append(tr("在阴影内悬停可按投放斜距查看散布角；不改变投放边界，也不预测落点。"))
        if self.guided_bomb:
            if ammo.get("LaserGuided") is True:
                details.append(tr("激光制导标记：开启"))
            seeker = ammo_number(ammo, "Seeker")
            if seeker > 0:
                details.append(tr("寻标器类型编号：{seeker:g}").format(seeker=seeker))
            seeker_range = ammo_number(ammo, "MaxSeekerDistance")
            if seeker_range > 0:
                details.append(tr("弹药表寻标距离：{distance:g} m").format(distance=seeker_range))
        if not self.is_bomb and (distance < ammo_number(ammo, "MinimalRange") or 0 < self.reference_range < distance):
            details.append(tr("水平距离超出弹药表的参考射程区间。"))
        self.summary.setText(" · ".join(details))
        self.summary.setVisible(bool(details))
        self.chart.preview_changed.emit()


def mounted_flight_band(dm, unit, options):
    from badata.data.unit_common_configs import resolve_flight_altitudes

    if unit.get("Type") == 8:
        # HelicopterNavigationSystem uses terrain offsets 8 and 40 for normal flight.
        return 8.0, 40.0
    if unit.get("Type") != 16:
        return None
    mobility = dm.get_unit_mobility(unit, options)
    preset = dm.id_maps.get("FlyPresets", {}).get(mobility.get("FlyPresetId"))
    config = dm.unit_common_configs.get("PlanesConfig", {}).get("fields", {})
    heights = resolve_flight_altitudes(config, preset)
    if heights:
        low, high = heights["EffectiveLowAltitude"], heights["EffectiveHighAltitude"]
        if 0 <= low <= high and high > 0:
            return low, high
    return None


def ammunition_envelope(ammo, settings, *, airborne=None, flight_band=None):
    """Build the same envelope for the ammo library and for unit loadouts."""
    kind = ammo.get("TrajectoryType")
    if kind in MISSILE_TYPES:
        return tr("游戏导弹射程包线"), MissileRangePanel(ammo, airborne=airborne)
    gravity = ammo_number(settings, "G")
    return tr("游戏投放包线"), TrajectoryPanel(
        ammo, gravity, bomb_gravity=gravity * ammo_number(settings, "BOMBS_GRAVITY_MULTIPLYER"),
        disable_bomb_laser=settings.get("DISABLE_LASER_GUIDANCE_ON_BOMBING_RUN"),
        airborne=bool(airborne), flight_band=flight_band)


def ballistic_trajectory_section(ammo, settings):
    return tr("游戏弹道导弹轨迹"), TrajectoryPanel(
        ammo, 0, ballistic_apoapsis=ammo_number(settings, "BALLISTIC_MISSILES_APOAPSIS"))


class _LaunchComboBox(QComboBox):
    """Keep long game-data names readable without setting the panel minimum width."""

    def minimumSizeHint(self):
        hint = super().minimumSizeHint()
        hint.setWidth(min(hint.width(), 190))
        return hint

    def paintEvent(self, event):
        option = QStyleOptionComboBox()
        self.initStyleOption(option)
        painter = QStylePainter(self)
        painter.drawComplexControl(QStyle.CC_ComboBox, option)
        text_rect = self.style().subControlRect(QStyle.CC_ComboBox, option, QStyle.SC_ComboBoxEditField, self)
        option.currentText = self.fontMetrics().elidedText(option.currentText, Qt.ElideRight, text_rect.width())
        painter.drawControl(QStyle.CE_ComboBoxLabel, option)


class _LaunchToolbar(QLayout):
    """Flow whole label/control pairs across the available panel width."""

    def __init__(self, fields=None):
        super().__init__()
        self.setContentsMargins(0, 0, 0, 0)
        self.setSpacing(8)
        self._items = []
        self._fields = {} if fields is None else fields
        self._groups = {}

    def addField(self, text, field):
        group = QWidget()
        column = QVBoxLayout(group)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(2)
        label = QLabel(text)
        label.setWordWrap(True)
        label.setBuddy(field)
        column.addWidget(label)
        column.addWidget(field)
        self._fields[field] = (group, label)
        self._groups[group] = field
        self.addWidget(group)

    def labelForField(self, field):
        return self._fields[field][1]

    def setFieldVisible(self, field, visible):
        group, label = self._fields[field]
        group.setVisible(visible)
        label.setVisible(visible)
        field.setVisible(visible)

    def addItem(self, item):
        self._items.append(item)
        self.invalidate()

    def count(self):
        return len(self._items)

    def itemAt(self, index):
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index):
        if 0 <= index < len(self._items):
            item = self._items.pop(index)
            self.invalidate()
            return item
        return None

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return self._arrange(QRect(0, 0, width, 0), measure=True)

    def minimumSize(self):
        size = QSize(0, 0)
        for item in self._items:
            if not item.isEmpty():
                size = size.expandedTo(item.minimumSize())
        return size

    def sizeHint(self):
        return QSize(max(520, self.minimumSize().width()), self.heightForWidth(520))

    def setGeometry(self, rect):
        super().setGeometry(rect)
        self._arrange(rect, measure=False)

    def _arrange(self, rect, *, measure):
        x = rect.x()
        y = rect.y()
        row_height = 0
        gap = self.spacing()
        row = []

        def place_row():
            if not measure:
                for item, left, width, height in row:
                    item.setGeometry(QRect(left, y + row_height - height, width, height))

        for item in self._items:
            if item.isEmpty():
                continue
            widget = item.widget()
            if widget in self._groups:
                field = self._groups[widget]
                # Wrap longer captions instead of making every editor as wide as its caption.
                preferred = max(item.minimumSize().width(), field.sizeHint().width())
            else:
                preferred = item.sizeHint().width()
            width = min(rect.width(), preferred)
            if row and x + width > rect.x() + rect.width():
                place_row()
                row.clear()
                x = rect.x()
                y += row_height + gap
                row_height = 0
            height = (item.heightForWidth(width) if item.hasHeightForWidth() else item.sizeHint().height())
            height = max(height, item.minimumSize().height())
            row.append((item, x, width, height))
            x += width + gap
            row_height = max(row_height, height)
        place_row()
        return y + row_height - rect.y()


class MissileLaunchPanel(QWidget):
    """Automatic trajectory estimate for a selected game scenario."""

    def __init__(self, ammo, settings, *, airborne=None, launchers=(), flight_band=None, projectile_records=(), mounted=False):
        super().__init__()
        self.ammo = ammo
        self.settings = settings
        self.radar = None
        self.mounted = mounted
        self.vertical = bool(ammo.get("_vertical_launch"))
        self.launcher = None
        self.launch_height = flight_band[0] if flight_band else 0.0
        layout = QVBoxLayout(self)
        seeker = ammo.get("Seeker")
        names = {0: "无引导器", 10: "发射后不管", 50: "末段制导", 100: "半主动制导",
                 200: "反辐射制导", 300: "激光制导"}
        name = tr(names[seeker]) if seeker in names else tr("未知引导器")
        info = tr("引导器：{name} · 最大寻标距离 {distance:g} m · 寻标角 {angle:g}°").format(
            name=name, distance=ammo_number(ammo, "MaxSeekerDistance"), angle=ammo_number(ammo, "SeekerAngle"))
        if ammo.get("LaserGuided") and seeker != 300:
            info += " · " + tr("激光制导标记：开启")
        label = QLabel(f"{get_trajectory_type_name(ammo.get('TrajectoryType'))} · {info}")
        label.setWordWrap(True)
        label.setTextFormat(Qt.PlainText)
        layout.addWidget(label)
        self.ordinary_note = QLabel(tr("近似轨迹：假设目标沿视线匀速移动；不模拟地形、干扰或伤害结算。"))
        self.ordinary_note.setWordWrap(True)
        form = _LaunchToolbar()
        layout.addLayout(form)
        self.target = _LaunchComboBox()
        self.target.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.target.setMinimumContentsLength(16)
        for target_label, band, point in missile_target_options(ammo, include_point=True):
            self.target.addItem(tr(target_label), (band, point))
        self.target.setIconSize(QSize(42, 20))
        target_icons = ArtworkIcons(self.target)
        for incoming in interception_targets(ammo, projectile_records):
            name = incoming.get("HUDName") or incoming.get("Name") or tr("弹药")
            self.target.addItem(tr("来袭弹：{name}（ID:{id}）").format(name=name, id=incoming.get("Id", "—")), incoming)
            target_icons.request('ammo', incoming, lambda icon, i=self.target.count() - 1: self.target.setItemIcon(i, icon),
                                 size=(42, 20))
        form.addField(tr("目标类型"), self.target)
        self.target.currentIndexChanged.connect(self.reset_distance)
        if launchers:
            self.launcher = _LaunchComboBox()
            self.launcher.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            self.launcher.setMinimumContentsLength(12)
            self.launcher.setIconSize(QSize(42, 20))
            launcher_icons = ArtworkIcons(self.launcher)
            for index, weapon in enumerate(launchers):
                vertical = bool(weapon.get("IsVerticalLauncher"))
                name = weapon.get("HUDName") or weapon.get("Name") or str(weapon.get("Id", ""))
                self.launcher.addItem(f"{name} · {tr('垂直发射')}" if vertical else name, vertical)
                if weapon.get('Id') is not None:
                    launcher_icons.request('weapon', weapon, lambda icon, i=index: self.launcher.setItemIcon(i, icon),
                                           size=(42, 20))
            form.addField(tr("发射武器"), self.launcher)
            self.launcher.currentIndexChanged.connect(self.refresh)
        options = _LaunchToolbar(form._fields)
        self.carrier = None
        if airborne is not False:
            self.carrier = QDoubleSpinBox()
            self.carrier.setRange(0, 2000)
            self.carrier.setSuffix(" m/s")
            self.carrier.setToolTip(tr("假定载具水平飞行，航向与发射方向的水平投影一致。"))
            options.addField(tr("载具初速"), self.carrier)
            self.carrier.valueChanged.connect(self.refresh)
        self.pitch = QDoubleSpinBox()
        self.pitch.setRange(-90, 90)
        self.pitch.setSuffix("°")
        options.addField(tr("发射俯仰角"), self.pitch)
        self.pitch.valueChanged.connect(self.refresh)
        self.auto_intercept_pitch = QCheckBox(tr("自动瞄准"))
        self.auto_intercept_pitch.setToolTip(tr("拦截弹自动瞄准发射时的来袭弹"))
        self.auto_intercept_pitch.setChecked(True)
        self.auto_intercept_pitch.toggled.connect(self.refresh)

        def number(toolbar, label, low, high, suffix, *, default=None):
            field = QDoubleSpinBox()
            field.setRange(low, high)
            field.setSuffix(suffix)
            field.setDecimals(1)
            field.setKeyboardTracking(False)
            if default is not None:
                field.setValue(default)
            toolbar.addField(tr(label), field)
            field.valueChanged.connect(self.refresh)
            return field

        self.distance = number(form, "水平距离", 1, 1000000, " m")
        self.delta_height = number(form, "目标相对高度", -10000, 10000, " m")
        self.strike_offset = number(options, "打击点相对拦截弹发射点（水平）", -1000000, 1000000, " m")
        self.strike_offset.setToolTip(tr("0 表示打击点在拦截弹发射点正下方；正值朝来袭弹起点，负值在另一侧。"))
        self.radial = number(options, "目标径向速度（正值远离）", -2000, 2000, " m/s")
        self.interception_speeds = (
            number(options, "来袭弹初速度", -1, 10000, " m/s", default=-1),
            number(options, "拦截弹初速度", -1, 10000, " m/s", default=-1),
        )
        for field in self.interception_speeds:
            field.setSpecialValueText(tr("按弹药数据自动"))
            field.setToolTip(tr("输入弹体离开发射点时的速度；自动模式沿用弹药数据和适用的载具初速。"))
        self.support = QCheckBox(tr("制导支援"))
        self.support.setToolTip(tr("制导支援可用（含照射、目标辐射）"))
        self.support.setChecked(True)
        self.support.toggled.connect(self.refresh)
        options.addWidget(self.auto_intercept_pitch)
        options.addWidget(self.support)
        self.support.setVisible(bool(seeker in (50, 100, 200, 300) or ammo.get("LaserGuided")))
        self.chart = TrajectoryChartWidget()
        layout.addWidget(self.chart, 1)
        self.chart_legend = self.chart.add_legend(layout)
        chart_controls = _LaunchToolbar()
        layout.addLayout(chart_controls)
        chart_controls.addWidget(self.chart.scale_control())
        self.playback = TrajectoryPlayback(self.chart)
        chart_controls.addWidget(self.playback)
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)
        self.chart.illustrative = True
        self.interception_note = QLabel(tr("进入接战区间后开始瞄准，不模拟探测或击落判定。"))
        self.interception_note.setWordWrap(True)
        layout.addWidget(self.interception_note)
        layout.addWidget(self.ordinary_note)
        layout.addLayout(options)
        self.form = form
        self.distance_label = form.labelForField(self.distance)
        self.height_label = form.labelForField(self.delta_height)
        self.chart.cumulative = True
        self.reset_distance()

    def reset_distance(self):
        selected = self.target.currentData()
        if isinstance(selected, dict):
            for field, value in ((self.distance, ammo_number(selected, "GroundRange") or 1000),
                                 (self.delta_height, 0 if selected.get("TrajectoryType") == BALLISTIC_MISSILE else 100)):
                field.blockSignals(True)
                field.setValue(value)
                field.blockSignals(False)
            self.radial.setEnabled(False)
        elif selected:
            band, point = selected
            maximum = shooting_range(self.ammo, band)
            minimum = max(0, ammo_number(self.ammo, "MinimalRange"))
            mask = self.ammo.get("TargetType") or 0
            altitude = 400 if band == "high" else (100 if mask & 16 else 8) if band == "low" else 0
            height = altitude - self.launch_height
            slant = (minimum + maximum) / 2
            horizontal = math.sqrt(max(0, slant * slant - height * height))
            for field, value in ((self.distance, horizontal), (self.delta_height, height)):
                field.blockSignals(True)
                field.setValue(round(value, 1))
                field.blockSignals(False)
            self.radial.setEnabled(not point)
        self.refresh()

    def set_launch_height(self, height):
        if height == self.launch_height:
            return
        target_height = self.delta_height.value() + self.launch_height
        self.launch_height = height
        blocked = self.delta_height.blockSignals(True)
        self.delta_height.setValue(target_height - height)
        self.delta_height.blockSignals(blocked)
        self.refresh()

    def refresh(self):
        selected = self.target.currentData()
        self.target.setToolTip(self.target.currentText())
        if self.launcher is not None:
            self.launcher.setToolTip(self.launcher.currentText())
        distance, height = self.distance.value(), self.delta_height.value()
        path = None
        vertical = bool(self.launcher.currentData()) if self.launcher is not None else self.vertical
        projectile = isinstance(selected, dict)
        self.auto_intercept_pitch.setVisible(projectile and not vertical)
        auto_pitch = projectile and self.auto_intercept_pitch.isChecked()
        self.pitch.setEnabled(not vertical and not auto_pitch)
        self.chart.interception = projectile
        self.chart.cumulative = not projectile
        self.chart.series = []
        self.chart.interception_arcs = ()
        self.chart.interception_launch_point = None
        self.interception_note.setVisible(projectile)
        self.ordinary_note.setVisible(not projectile)
        point_target = not projectile and bool(selected and selected[1])
        distance_label = ("来袭弹起始水平距离" if projectile else
                          "发射点至打击坐标（水平距离）" if point_target else "水平距离")
        self.distance_label.setText(tr(distance_label))
        for field in self.interception_speeds:
            self.form.setFieldVisible(field, projectile)
        self.form.setFieldVisible(self.radial, not projectile)
        self.height_label.setText(tr("来袭弹起始相对高度" if projectile else "目标相对高度"))
        has_strike_offset = projectile and selected.get("TrajectoryType") in STRIKE_OFFSET_TYPES
        self.form.setFieldVisible(self.strike_offset, has_strike_offset)
        if projectile:
            incoming_speed, interceptor_speed = (field.value() for field in self.interception_speeds)
            radar = self.radar if self.mounted else {}
            band, minimum, maximum = projectile_engagement_range(self.ammo, selected, self.settings, radar)
            aim_times = self.ammo.get("_interception_aim_times") if self.mounted else None
            aim_delay = sum(aim_times) / 2 if aim_times is not None else 0.0
            threat, defense, start, reason = interception_preview(
                self.ammo, selected, self.settings, distance, height, self.launch_height,
                radar=radar, pitch=None if auto_pitch or vertical else self.pitch.value(),
                carrier=self.carrier.value() if self.carrier else 0, support=self.support.isChecked(),
                vertical_launch=vertical,
                incoming_initial_speed=None if incoming_speed < 0 else incoming_speed,
                interceptor_initial_speed=None if interceptor_speed < 0 else interceptor_speed,
                strike_offset=self.strike_offset.value() if has_strike_offset else 0.0,
                aim_delay=aim_delay)
            self.chart.preview = defense
            self.chart.series = [(p, i == 0, i) for i, p in enumerate((threat, defense)) if p is not None]
            if radar is not None and maximum is not None:
                self.chart.interception_arcs = tuple(arc for arc in slant_range_boundaries(minimum, maximum) if arc)
            if defense is not None:
                self.chart.interception_launch_point = defense.target
            self.chart.empty_message = reason
            self.playback.reset()
            self.chart.preview_changed.emit()
            self.chart.update()
            altitude = tr("高空档" if band == "high" else "低空档")
            outcome = [tr(reason)]
            if aim_times is not None:
                outcome.append(tr("武器瞄准时间：{lo:g}–{hi:g} s（预览取 {delay:g} s）").format(
                    lo=aim_times[0], hi=aim_times[1], delay=aim_delay))
            radius = projectile_fuse_radius(self.ammo)
            if defense is not None:
                outcome.append(tr("推算发射 {start:.2f} s · 拦截弹终止 {end:.2f} s").format(start=start, end=defense.seconds))
                if defense.closest_separation is not None:
                    outcome.append(tr("预览最小弹间距：{gap:.1f} m").format(gap=defense.closest_separation))
                if radius and not defense.proximity_triggered:
                    outcome.append(tr("未达到近炸距离" if (defense.closest_separation is not None
                                    and defense.closest_separation > radius) else "预览结束前未触发近炸"))
            details = [tr("来袭弹接战档：{band}（生成时固定）").format(band=altitude)]
            if self.chart.interception_arcs:
                details.append(tr("拦截弹有效发射斜距：{lo:g}–{hi:g} m").format(lo=minimum, hi=maximum))
            if radius:
                details.append(tr("近炸距离：{radius:g} m").format(radius=radius))
            else:
                details.append(tr("该弹药未配置近炸距离"))
            if not self.mounted:
                details.append(tr("弹药独立预览假设雷达已开启，不套用载具雷达倍率或武器瞄准时间。"))
            self.summary.setText(" · ".join(outcome) + "\n" + " · ".join(details))
            return
        if not selected:
            reason = "无可推算的目标类型"
        else:
            band, point = selected
            base_range = shooting_range(self.ammo, band)
            maximum = shooting_range(self.ammo, band, self.radar)
            minimum = max(0, ammo_number(self.ammo, "MinimalRange"))
            if not minimum <= math.hypot(distance, height) <= maximum:
                reason = "初始目标斜距不满足发射门槛"
            else:
                path, reason = guided_game_preview(
                    self.ammo, self.settings, distance, height, pitch=0.0 if vertical else self.pitch.value(),
                    carrier=self.carrier.value() if self.carrier else 0,
                    radial_speed=0 if point else self.radial.value(), support=self.support.isChecked(),
                    point_target=point, effective_range=base_range, vertical_launch=vertical,
                    launch_height=self.launch_height)
        self.chart.preview = path
        self.playback.reset()
        self.chart.preview_changed.emit()
        self.chart.empty_message = reason
        self.chart.update()
        details = []
        if selected:
            details.append(tr("发射斜距：{distance:.1f} m / 许可区间 {lo:g}–{hi:g} m").format(
                distance=math.hypot(distance, height), lo=minimum, hi=maximum))
            loft_threshold = loft_switch_distance(self.ammo, self.settings, base_range)
            if loft_threshold is not None and path:
                mode = "攻顶" if distance >= loft_threshold else "直射"
                details.append(tr("弹道：{mode} · 攻顶门槛（水平距离）{threshold:g} m").format(
                    mode=tr(mode), threshold=loft_threshold))
        if path:
            details.append(tr("飞行路程 {length:.1f} m · {seconds:.2f} s · {result}").format(
                length=sum(math.dist(a, b) for a, b in zip(path.points, path.points[1:])),
                seconds=path.seconds, result=tr(reason)))
            accuracy = missile_accuracy_parameters(self.ammo) if not point else None
            if accuracy is not None:
                details.append(tr("制导单次判定（无修正）：{chance:.1%} · 抗诱饵参数：{resistance:.1%}。轨迹不抽取随机结果。").format(
                    chance=min(1.0, max(0.0, missile_hit_chance(*accuracy))), resistance=accuracy[1]))
            if point and self.ammo.get("TrajectoryType") == 200:
                lateral = ammo_number(self.ammo, "DispersionHorizontalRadius")
                depth = ammo_number(self.ammo, "DispersionVerticalRadius")
                if lateral > 0 or depth > 0:
                    details.append(tr("巡航瞄点散布尺度（未修正）：横向 {lateral:g} m / 沿视线 {depth:g} m。不抽取随机偏移。").format(
                        lateral=lateral, depth=depth))
        self.summary.setText("\n".join(details))


def missile_trajectory_section(ammo, settings, *, airborne=None, launchers=(), flight_band=None,
                               projectile_records=(), mounted=False):
    if ammo.get("TrajectoryType") == BALLISTIC_MISSILE:
        return ballistic_trajectory_section(ammo, settings)
    return tr("导弹轨迹"), MissileLaunchPanel(ammo, settings, airborne=airborne,
                                             launchers=launchers, flight_band=flight_band,
                                             projectile_records=projectile_records, mounted=mounted)


def mounted_chart_ammunition(pairs, mode):
    kinds = {DIRECT} | MISSILE_TYPES | PROFILE_TYPES if mode == "trajectory" else (
        MISSILE_TYPES | BOMB_TYPES if mode == "envelope" else SUPPORTED_TYPES)
    records = {}
    for pair in pairs:
        ammo = pair.get("ammo")
        if not ammo or ammo.get("TrajectoryType") not in kinds:
            continue
        weapon = pair.get("weapon") or {}
        guided = mode != "envelope" and ammo["TrajectoryType"] in MISSILE_TYPES - {BALLISTIC_MISSILE}
        vertical = guided and bool(weapon.get("IsVerticalLauncher"))
        aim_times = (tuple(max(0.0, value) for value in effective_aim_times(weapon, ammo))
                     if guided and weapon and (ammo.get("TargetType") or 0) & 0x780 else None)
        record = dict(ammo, _vertical_launch=vertical)
        if aim_times is not None:
            record.update(_interception_aim_times=aim_times,
                          _interception_weapon_name=weapon.get("HUDName") or weapon.get("Name"))
        records[ammo["Id"], vertical, aim_times] = record
    return list(records.values())


class MountedAmmoCharts(QWidget):
    """Show the requested views for one selected round from the loadout."""

    trajectory_changed = Signal()

    def __init__(self, ammo_records, settings, mode="both", *, airborne=False, flight_band=None, radar=None,
                 projectile_records=()):
        super().__init__()
        self.settings = settings
        self.mode = mode
        self.airborne = airborne
        self.flight_band = flight_band
        self.launch_height = flight_band[0] if flight_band else 0.0
        self.projectile_records = projectile_records
        self.radar = radar
        layout = QVBoxLayout(self)
        self.ammo_selector = _LaunchComboBox()
        self.ammo_selector.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.ammo_selector.setMinimumContentsLength(16)
        self.ammo_selector.setAccessibleName(tr("挂载弹药"))
        self.ammo_selector.setIconSize(QSize(42, 20))
        ammo_icons = ArtworkIcons(self.ammo_selector)
        for index, ammo in enumerate(ammo_records):
            name = ammo.get("HUDName") or ammo.get("Name") or tr("弹药")
            launch = f" · {tr('垂直发射')}" if ammo.get("_vertical_launch") else ""
            weapon_name = ammo.get("_interception_weapon_name")
            weapon_label = f" · {weapon_name}" if weapon_name else ""
            self.ammo_selector.addItem(f"{name} (ID:{ammo['Id']}){launch}{weapon_label}", ammo)
            ammo_icons.request('ammo', ammo, lambda icon, i=index: self.ammo_selector.setItemIcon(i, icon),
                               size=(42, 20))
        layout.addWidget(self.ammo_selector)
        self.radar_switch = QCheckBox(tr("雷达开启"))
        self.radar_switch.toggled.connect(self.refresh_radar)
        layout.addWidget(self.radar_switch)
        self.chart_heading = self._section_heading()
        layout.addWidget(self.chart_heading)
        self.chart_box = QWidget()
        self.chart_layout = QVBoxLayout(self.chart_box)
        self.chart_layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.chart_box)
        self.trajectory_note = QLabel(tr("当前弹药缺少可绘制的原版飞行轨迹；距离包线不代表飞行路径。"))
        self.trajectory_note.setWordWrap(True)
        layout.addWidget(self.trajectory_note)
        self.ammo_selector.currentIndexChanged.connect(self.refresh)
        self.refresh()

    @staticmethod
    def _section_heading(title=""):
        heading = QLabel(title)
        heading.setWordWrap(True)
        heading.setTextFormat(Qt.PlainText)
        font = heading.font()
        font.setBold(True)
        heading.setFont(font)
        return heading

    def supports_launch_height(self):
        ammo = self.ammo_selector.currentData() or {}
        return self.airborne and ammo.get('TrajectoryType') in ((MISSILE_TYPES - {BALLISTIC_MISSILE}) | {DIRECT} | PROFILE_TYPES)

    def set_launch_height(self, height):
        old_height = self.launch_height
        self.launch_height = height
        for index in range(self.chart_layout.count()):
            panel = self.chart_layout.itemAt(index).widget()
            if isinstance(panel, MissileLaunchPanel):
                panel.set_launch_height(height)
            elif isinstance(panel, TrajectoryPanel) and self.supports_launch_height():
                panel.height.setValue(panel.height.value() + old_height - height)

    def refresh_radar(self):
        active = self.radar if self.radar_switch.isChecked() else None
        for index in range(self.chart_layout.count()):
            panel = self.chart_layout.itemAt(index).widget()
            if isinstance(panel, (MissileRangePanel, MissileLaunchPanel)):
                panel.radar = active
                panel.refresh()

    def refresh(self):
        ammo = self.ammo_selector.currentData()
        self.ammo_selector.setToolTip(self.ammo_selector.currentText())
        while self.chart_layout.count():
            old = self.chart_layout.takeAt(0).widget()
            old.setParent(None)
            old.deleteLater()
        self.trajectory_chart = None
        kind = ammo.get("TrajectoryType")
        has_envelope = kind in (MISSILE_TYPES | BOMB_TYPES) and self.mode != "trajectory"
        has_missile_trajectory = kind in MISSILE_TYPES and self.mode != "envelope"
        if has_envelope:
            title, panel = ammunition_envelope(ammo, self.settings, airborne=self.airborne,
                                               flight_band=self.flight_band)
            self.chart_heading.setText(title)
            self.chart_layout.addWidget(panel)
        if has_missile_trajectory:
            title, panel = missile_trajectory_section(ammo, self.settings, airborne=self.airborne,
                                                      flight_band=self.flight_band, mounted=True,
                                                      projectile_records=self.projectile_records)
            if has_envelope:
                self.chart_layout.addWidget(self._section_heading(title))
            else:
                self.chart_heading.setText(title)
            self.chart_layout.addWidget(panel)
        elif not has_envelope:
            self.chart_heading.setText(tr("游戏轨迹预览"))
            panel = TrajectoryPanel(ammo, ammo_number(self.settings, "G") or DEFAULT_GRAVITY)
            self.chart_layout.addWidget(panel)
            if self.supports_launch_height():
                baseline = self.flight_band[0] if self.flight_band else 0.0
                panel.height.setValue(baseline - self.launch_height)
        if has_missile_trajectory and self.supports_launch_height():
            panel.set_launch_height(self.launch_height)
        self.trajectory_note.setVisible(self.mode == "both" and has_envelope and not has_missile_trajectory)
        self.radar_switch.setVisible(bool(self.radar) and kind in MISSILE_TYPES
                                     and (has_envelope or kind != BALLISTIC_MISSILE)
                                     and bool((ammo.get("TargetType") or 0) & 0x798))
        if self.radar_switch.isChecked():
            self.refresh_radar()
        self.trajectory_chart = panel.chart if has_missile_trajectory else None
        if not has_envelope and not has_missile_trajectory:
            self.trajectory_chart = self.chart_layout.itemAt(0).widget().chart
        if self.trajectory_chart is not None:
            self.trajectory_chart.preview_changed.connect(self.trajectory_changed.emit)
        self.trajectory_changed.emit()


class TrajectoryComparison(QWidget):
    def __init__(self, tabs, sources):
        super().__init__()
        self.sources = sources
        self.legend = []
        self.legend_details = []
        self.legend_status = []
        self.legend_swatches = []
        layout = QVBoxLayout(self)
        self.altitude_controls = {}
        self.altitude_group = QGroupBox(tr('发射平台高度'))
        altitude_layout = QVBoxLayout(self.altitude_group)
        layout.addWidget(self.altitude_group)
        for index, (name, panel) in enumerate(sources):
            if not isinstance(panel, MountedAmmoCharts) or not panel.airborne:
                continue
            row = QWidget()
            form = _LaunchToolbar()
            row.setLayout(form)
            spin = QDoubleSpinBox()
            spin.setRange(0, 10000)
            spin.setDecimals(1)
            spin.setSuffix(' m')
            spin.setKeyboardTracking(False)
            spin.setValue(panel.launch_height)
            label = tr('{name} · 飞行高度').format(name=name)
            spin.setAccessibleName(label)
            form.addField(name, spin)
            spin.valueChanged.connect(panel.set_launch_height)
            altitude_layout.addWidget(row)
            self.altitude_controls[index] = (row, spin)
        altitude_note = QLabel(tr('调整发射时的平台高度；图中高差以各自发射点为零。'))
        altitude_note.setWordWrap(True)
        altitude_layout.addWidget(altitude_note)
        self.chart = TrajectoryChartWidget()
        self.chart.cumulative = True  # For monotone traces, cumulative and horizontal distance coincide.
        self.chart.empty_message = "没有可叠加的轨迹"
        layout.addWidget(self.chart)
        self.chart_legend = self.chart.add_legend(layout)
        self.chart.legend_changed.connect(self.refresh_swatch_styles)
        layout.addWidget(self.chart.scale_control())
        self.dispersion_note = QLabel(tr('点线为散布参考；播放沿标称轨迹。'))
        self.dispersion_note.setWordWrap(True)
        layout.addWidget(self.dispersion_note)
        self.playback = TrajectoryPlayback(self.chart)
        self.playback.position_changed.connect(self.refresh_legend_details)
        layout.addWidget(self.playback)
        for _, panel in sources:
            row = QHBoxLayout()
            swatch = QLabel()
            swatch.setFixedSize(18, 4)
            self.legend_swatches.append(swatch)
            row.addWidget(swatch)
            label = QLabel()
            label.setWordWrap(True)
            column = QVBoxLayout()
            column.setSpacing(0)
            column.addWidget(label)
            label.setTextFormat(Qt.PlainText)
            status = QLabel()
            status.setWordWrap(True)
            column.addWidget(status)
            details = QWidget()
            grid = QGridLayout(details)
            grid.setContentsMargins(0, 0, 0, 0)
            values = []
            for index, heading in enumerate(('位置', '高差', '速度')):
                header = QLabel(tr(heading))
                header.setWordWrap(True)
                value = QLabel()
                value.setWordWrap(True)
                value.setTextInteractionFlags(Qt.TextSelectableByMouse)
                value.setAccessibleName(header.text())
                grid.addWidget(header, 0, index)
                grid.addWidget(value, 1, index)
                grid.setColumnStretch(index, 1)
                values.append(value)
            column.addWidget(details)
            row.addLayout(column, 1)
            layout.addLayout(row)
            self.legend.append(label)
            self.legend_status.append(status)
            self.legend_details.append((details, values))
            signal = panel.trajectory_changed if isinstance(panel, MountedAmmoCharts) else panel.chart.preview_changed
            signal.connect(self.refresh)
        layout.addWidget(tabs)
        self.refresh()

    def refresh(self):
        series = []
        any_altitude = False
        for index, (name, panel) in enumerate(self.sources):
            messages = []
            if isinstance(panel, MountedAmmoCharts):
                chart = panel.trajectory_chart
                selector = panel.ammo_selector
                ammo = selector.currentData() or {}
                short_name = self._ammo_name(ammo)
                matching = [i for i in range(selector.count())
                            if self._ammo_name(selector.itemData(i) or {}) == short_name]
                title = f"{name} · {selector.currentText() if len(matching) > 1 else short_name}"
                tooltip = f"{name} · {selector.currentText()}"
                control = self.altitude_controls.get(index)
                if control is not None:
                    available = bool(panel.supports_launch_height() and not (chart and chart.interception))
                    control[0].setVisible(available)
                    any_altitude |= available
                    if not available and not (chart and chart.interception):
                        messages.append(tr('此弹药不支持调整发射高度。'))
            else:
                chart = panel.chart
                title = name
                ammo = getattr(panel, 'ammo', {})
                tooltip = f"{title} (ID:{ammo['Id']})" if 'Id' in ammo else title
            if chart is not None and chart.interception:
                messages.append(tr('拦截场景请在单项图中查看。'))
            elif chart is not None and chart.preview is not None:
                series.append((chart.preview, chart.illustrative, index))
            else:
                messages.append(tr('暂无可绘制轨迹。'))
            self.legend[index].setText(title)
            self.legend[index].setToolTip(tooltip)
            self.legend_status[index].setText(' · '.join(messages))
            self.legend_status[index].setVisible(bool(messages))
        self.altitude_group.setVisible(any_altitude)
        self.chart.series = series
        self.refresh_swatch_styles()
        self.dispersion_note.setVisible(any(preview.dispersion_guides for preview, _, _ in series))
        self.chart.preview_changed.emit()
        self.playback.reset()

    def refresh_swatch_styles(self):
        colors = chart_series_colors()
        styles = {index: 'dashed' if illustrative else 'solid'
                  for _, illustrative, index in self.chart.series}
        for index, swatch in enumerate(self.legend_swatches):
            color = colors[index % len(colors)].name()
            style = styles.get(index)
            swatch.setStyleSheet(f"border-top: 2px {style} {color};" if style else "")

    @staticmethod
    def _ammo_name(ammo):
        return ammo.get('HUDName') or ammo.get('Name') or tr('弹药')

    def refresh_legend_details(self):
        previews = {index: preview for preview, _, index in self.chart.series}
        for index, (details, values) in enumerate(self.legend_details):
            preview = previews.get(index)
            details.setVisible(preview is not None)
            if preview is None:
                continue
            progress = self.chart.series_progress(preview)
            x, y = preview.position(progress)
            speed = preview.speed_at(progress)
            values[0].setText(f'{x:,.1f} m')
            values[1].setText(f'{y:+,.1f} m')
            values[2].setText(f'{speed:,.1f} m/s' if speed is not None else '—')
            values[2].setToolTip('' if speed is not None else tr(
                '示意进度：{progress:.0%}（无速度数据）').format(progress=progress))
            values[0].setToolTip(tr('动力段路程：{length:.1f} m').format(length=preview.powered_length)
                                 if preview.powered_length is not None else '')
