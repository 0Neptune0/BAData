import math
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QSizePolicy
from badata_ui.charts.catalog import title as chart_title
from badata.i18n.i18n import tr
from badata_ui.chart_exploration import ChartSample
from badata_ui.chart_legend import LegendChart
from badata_ui.theme import (
    chart_axis, chart_bg, chart_error, chart_grid, chart_label, chart_orange, chart_series_colors,
    chart_text, chart_tick,
)


class TurnRadiusChartWidget(LegendChart):
    """飞机/无人机转弯半径比较图（多单位曲线）"""
    def __init__(self, dm, unit_records=None, parent=None):
        super().__init__(parent)
        self.dm = dm
        self.unit_records = unit_records or []
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.set_plot_minimum_height(400)
        self.setMinimumWidth(340)
        self.setStyleSheet("background-color: #0D1215; border: 1px solid #46545B; border-radius: 0px;")
        self.hover_speed = None
        self._last_max_speed = 0
        self.current_speed = None
        self.setMouseTracking(True)
        self._turn_curves = None
        self.enable_readout_lock()
        self.refresh_legend()

    def set_units(self, unit_records):
        self.unit_records = unit_records or []
        self._turn_curves = None
        self.refresh_legend()
        self.refresh_readout()
        self.update()

    def set_current_speed(self, speed):
        self.current_speed = speed
        self.update()

    # ---------- 数据获取 ----------
    def _get_unit_mobility(self, unit):
        return self.dm.get_unit_mobility(unit)

    def _get_unit_fly_preset(self, unit):
        mobility = self._get_unit_mobility(unit)
        fp_id = mobility.get("FlyPresetId", 0)
        if fp_id:
            return self.dm.id_maps.get("FlyPresets", {}).get(fp_id, {})
        return {}

    def _get_turn_rate(self, unit):
        mobility = self._get_unit_mobility(unit)
        return float(mobility.get("TurnRate", 0) or 0)

    def _get_speed_range(self, unit):
        """返回 (min_speed, max_speed) 速度已乘以3.6转为km/h"""
        fp = self._get_unit_fly_preset(unit)
        min_speed = (fp.get("MinSpeed", 0) or 0) * 3.6
        max_speed = (fp.get("MaxSpeed", 0) or 0) * 3.6
        if max_speed <= 0:
            mobility = self._get_unit_mobility(unit)
            max_speed = (mobility.get("MaxSpeedRoad", 0) or mobility.get("MaxCrossCountrySpeed", 0) or 0) * 3.6
        if min_speed <= 0:
            min_speed = max_speed * 0.5
        return float(min_speed), float(max_speed)

    def _get_speed_range_with_afterburn(self, unit):
        """返回 (min_speed, max_speed, afterburn_speed) 均为km/h"""
        min_speed, max_speed = self._get_speed_range(unit)
        fp = self._get_unit_fly_preset(unit)
        afterburn = (fp.get("AfterburnSpeed", 0) or 0) * 3.6
        if afterburn <= max_speed:
            afterburn = max_speed
        return min_speed, max_speed, float(afterburn)

    def _get_yaw_rate(self, unit, speed):
        """根据 FlyPreset 偏航数据插值计算给定速度下的偏航角速度 (rad/s)"""
        fp = self._get_unit_fly_preset(unit)
        if not fp:
            mobility = self._get_unit_mobility(unit)
            turn_rate = float(mobility.get("TurnRate", 0) or 0)
            return math.radians(turn_rate) if turn_rate > 0 else 0

        min_speed = float(fp.get("MinSpeed", 0) or 0) * 3.6
        corner_speed = float(fp.get("CornerSpeed", 0) or 0) * 3.6
        max_speed = float(fp.get("MaxSpeed", 0) or 0) * 3.6
        afterburn_speed = float(fp.get("AfterburnSpeed", 0) or 0) * 3.6

        min_yaw = float(fp.get("MinSpeedYaw", 0) or 0)
        corner_yaw = float(fp.get("CornerSpeedYaw", 0) or 0)
        max_yaw = float(fp.get("MaxSpeedYaw", 0) or 0)
        afterburn_yaw = float(fp.get("AfterburnYaw", 0) or 0)

        if min_yaw <= 0 and max_yaw <= 0:
            mobility = self._get_unit_mobility(unit)
            turn_rate = float(mobility.get("TurnRate", 0) or 0)
            return math.radians(turn_rate) if turn_rate > 0 else 0

        if speed <= min_speed:
            return math.radians(min_yaw)
        elif speed <= corner_speed and corner_speed > min_speed:
            t = (speed - min_speed) / (corner_speed - min_speed)
            return math.radians(min_yaw + t * (corner_yaw - min_yaw))
        elif speed <= max_speed and max_speed > corner_speed:
            t = (speed - corner_speed) / (max_speed - corner_speed)
            return math.radians(corner_yaw + t * (max_yaw - corner_yaw))
        elif speed <= afterburn_speed and afterburn_speed > max_speed:
            t = (speed - max_speed) / (afterburn_speed - max_speed)
            return math.radians(max_yaw + t * (afterburn_yaw - max_yaw))
        else:
            return math.radians(afterburn_yaw)

    def _get_unit_data(self, unit):
        min_speed, max_speed, afterburn_speed = self._get_speed_range_with_afterburn(unit)
        if afterburn_speed <= 0:
            return None

        speeds = [min_speed + (afterburn_speed - min_speed) * i / 60 for i in range(61)]
        radii = []
        for s in speeds:
            yaw = self._get_yaw_rate(unit, s)
            if yaw <= 0:
                radii.append(0.0)
            else:
                radii.append((s / 3.6) / yaw)

        return (unit, speeds, radii, max_speed, afterburn_speed)

    def legend_entries(self):
        colors = chart_series_colors()
        entries = []
        has_afterburn = False
        color_index = 0
        for unit in self.unit_records:
            _, max_speed, afterburn_speed = self._get_speed_range_with_afterburn(unit)
            if afterburn_speed <= 0:
                continue
            name = unit.get("Name") or unit.get("HUDName") or f"ID:{unit.get('Id')}"
            color = colors[color_index % len(colors)]
            color_index += 1
            entries.append((name, color, "line", self._turn_key(unit)))
            if afterburn_speed > max_speed:
                entries.append((f"{name} — {tr('加力段')}", color.lighter(150), "line"))
                has_afterburn = True
        if has_afterburn:
            entries.append((tr("加力段端点"), chart_label(), "ring"))
        if entries:
            entries.append((tr("速度参考线（滑块 / 悬停）"), chart_orange(), "dash"))
        return entries

    def legend_artwork(self):
        return {self._turn_key(unit): ('unit', self.dm.get_effective_unit(unit) if self.dm is not None else unit) for unit in self.unit_records}

    @staticmethod
    def _turn_key(unit):
        return unit.get("__key", unit.get("Id", id(unit)))

    # ---------- 绘图 ----------
    def _plot_geometry(self):
        margin_left = 70
        margin_right = 30
        margin_top = 38
        margin_bottom = 60
        return self.plot_geometry(margin_left, margin_top, margin_right, margin_bottom)

    def _curve_data(self):
        if self._turn_curves is None:
            self._turn_curves = [data for unit in self.unit_records if (data := self._get_unit_data(unit))]
        return self._turn_curves

    def readout_plot_rect(self):
        return QRectF(*self._plot_geometry())

    def exploration_full_bounds(self):
        maximum = max((data[4] for data in self._curve_data()), default=0)
        return (0.0, maximum) if maximum > 0 else None

    def exploration_samples(self, speed):
        data = self._curve_data()
        bounds = self.exploration_view_bounds()
        if bounds is None:
            return
        low, high = bounds
        rect = self.readout_plot_rect()
        maximum = max(max(row[2]) for row in data)
        y_max = (maximum if maximum > 0 else 1) * 1.1
        colors = chart_series_colors()
        for index, (unit, speeds, values, _, _) in enumerate(data):
            key = self._turn_key(unit)
            if not self.is_series_visible(key):
                continue
            name = unit.get("__display") or unit.get("Name") or unit.get("HUDName") or f"ID:{unit.get('Id')}"
            value = point = None
            if speeds[0] <= speed <= speeds[-1]:
                actual, value = min(zip(speeds, values), key=lambda pair: abs(pair[0] - speed))
                if low <= actual <= high:
                    point = QPointF(rect.left() + rect.width() * (actual - low) / (high - low),
                                    rect.bottom() - rect.height() * value / y_max)
            yield ChartSample(key, name, value, "m", colors[index % len(colors)], point)

    def readout_value_at(self, position):
        rect = self.readout_plot_rect()
        bounds = self.exploration_view_bounds()
        if bounds is not None and rect.width() > 0 and rect.contains(position):
            low, high = bounds
            return low + (high - low) * (position.x() - rect.left()) / rect.width()
        return None

    def readout_lines(self, speed):
        lines = [f"{speed:.1f} km/h"]
        for unit, speeds, values, _, _ in self._curve_data():
            if not self.is_series_visible(self._turn_key(unit)):
                continue
            name = unit.get("__display") or unit.get("Name") or unit.get("HUDName") or f"ID:{unit.get('Id')}"
            if not speeds[0] <= speed <= speeds[-1]:
                lines.append(f"{name}: {tr('超出范围')}")
                continue
            actual, value = min(zip(speeds, values), key=lambda pair: abs(pair[0] - speed))
            lines.append(f"{name}: {value:.0f} m @ {actual:.1f} km/h")
        return lines

    def mouseMoveEvent(self, event):
        if self.unit_records:
            speed = self.readout_value_at(event.position())
            if speed is not None:
                if self.hover_speed is None or abs(self.hover_speed - speed) > 0.5:
                    self.hover_speed = speed
                    self.update()
            elif self.hover_speed is not None:
                self.hover_speed = None
                self.update()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event):
        if self.hover_speed is not None:
            self.hover_speed = None
            self.update()
        super().leaveEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.fillRect(self.rect(), chart_bg())

        if not self.unit_records:
            painter.setPen(chart_error())
            painter.drawText(self.rect(), Qt.AlignCenter, tr("没有单位数据"))
            return

        margin_left, margin_top, plot_w, plot_h = self._plot_geometry()
        if plot_w <= 0 or plot_h <= 0:
            return

        unit_datas = self._curve_data()

        if not unit_datas:
            painter.setPen(chart_error())
            painter.drawText(self.rect(), Qt.AlignCenter, tr("所选单位未找到转弯半径数据\n（需要 TurnRate 字段）"))
            return

        max_speed = max(d[4] for d in unit_datas)
        self._last_max_speed = max_speed
        if max_speed <= 0:
            return

        max_radius = max(max(d[2]) for d in unit_datas)
        if max_radius <= 0:
            max_radius = 1.0
        y_max = max_radius * 1.1

        painter.setPen(chart_axis())
        painter.drawLine(margin_left, margin_top, margin_left, margin_top + plot_h)
        painter.drawLine(margin_left, margin_top + plot_h, margin_left + plot_w, margin_top + plot_h)

        for i in range(6):
            y = margin_top + plot_h - (plot_h * (i / 5.0))
            painter.setPen(chart_grid())
            painter.drawLine(margin_left, int(y), margin_left + plot_w, int(y))
            val = y_max * (i / 5.0)
            painter.setPen(chart_tick())
            self.draw_y_tick(painter, margin_left, y, f"{val:.0f}")

        low, high = self.exploration_view_bounds() or (0.0, max_speed)
        span = high - low
        for fraction in self.x_tick_fractions(plot_w, f"{high:g}"):
            x = margin_left + plot_w * fraction
            painter.setPen(chart_grid())
            painter.drawLine(int(x), margin_top, int(x), margin_top + plot_h)
            painter.setPen(chart_tick())
            self.draw_x_tick(painter, x, margin_top + plot_h, f"{low + span * fraction:g}")

        painter.save()
        painter.setClipRect(self.readout_plot_rect().adjusted(-1, -1, 1, 1))
        colors = chart_series_colors()

        # 绘制每条曲线
        for idx, (unit, speeds, radii, max_speed_normal, afterburn_speed) in enumerate(unit_datas):
            color = colors[idx % len(colors)]
            key = self._turn_key(unit)
            opacity = self.series_opacity(key)
            if opacity <= 0:
                continue
            painter.setOpacity(opacity)

            # 正常段：实线，原始颜色，线宽2
            painter.setPen(QPen(color, self.series_pen_width(key, 2)))
            prev_x = None
            prev_y = None
            for s, r in zip(speeds, radii):
                if s > max_speed_normal:
                    break
                x = margin_left + plot_w * ((s - low) / span)
                y = margin_top + plot_h - (plot_h * (r / y_max))
                if prev_x is not None:
                    painter.drawLine(prev_x, prev_y, int(x), int(y))
                prev_x = int(x)
                prev_y = int(y)

            # 加力段：浅色实线，线宽1.5
            light_color = color.lighter(150)
            painter.setPen(QPen(light_color, self.series_pen_width(key, 1.5)))
            prev_x = None
            prev_y = None
            for s, r in zip(speeds, radii):
                if s < max_speed_normal:
                    continue
                if s > afterburn_speed:
                    break
                x = margin_left + plot_w * ((s - low) / span)
                y = margin_top + plot_h - (plot_h * (r / y_max))
                if prev_x is not None:
                    painter.drawLine(prev_x, prev_y, int(x), int(y))
                prev_x = int(x)
                prev_y = int(y)

            # 绘制加力段端点（若存在加力段）
            if afterburn_speed > max_speed_normal:
                # 找到起点和终点最近的数据点
                idx_start = min(range(len(speeds)), key=lambda i: abs(speeds[i] - max_speed_normal))
                idx_end = min(range(len(speeds)), key=lambda i: abs(speeds[i] - afterburn_speed))
                r_start = radii[idx_start]
                r_end = radii[idx_end]

                x_start = margin_left + plot_w * ((max_speed_normal - low) / span)
                y_start = margin_top + plot_h - (plot_h * (r_start / y_max))
                x_end = margin_left + plot_w * ((afterburn_speed - low) / span)
                y_end = margin_top + plot_h - (plot_h * (r_end / y_max))

                # 端点圆圈（颜色与曲线一致，内部填充黑色以突出）
                painter.setPen(QPen(color, self.series_pen_width(key, 2)))
                painter.setBrush(QColor(0, 0, 0))
                painter.drawEllipse(QPointF(x_start, y_start), 4, 4)
                painter.drawEllipse(QPointF(x_end, y_end), 4, 4)
                painter.setBrush(Qt.NoBrush)

        painter.restore()
        # 当前速度竖线
        if self.current_speed is not None and low <= self.current_speed <= high:
            x_line = margin_left + plot_w * ((self.current_speed - low) / span)
            painter.setPen(QPen(chart_orange(), 1, Qt.DashLine))
            painter.drawLine(int(x_line), margin_top, int(x_line), margin_top + plot_h)
            painter.setPen(chart_orange())
            self.draw_x_tick(painter, x_line, margin_top, f"{self.current_speed:.0f}", above=True)

        # 悬停提示
        if self.locked_readout_value is None and self.hover_speed is not None and low <= self.hover_speed <= high:
            speed = self.hover_speed
            x = margin_left + plot_w * ((speed - low) / span)
            painter.setPen(QPen(chart_orange(), 1, Qt.DashLine))
            painter.drawLine(int(x), margin_top, int(x), margin_top + plot_h)

            lines = [f"{speed:.0f} km/h"]
            for unit, speeds, radii, _, _ in unit_datas:
                if not self.is_series_visible(self._turn_key(unit)):
                    continue
                nearest = min(zip(speeds, radii), key=lambda sr: abs(sr[0] - speed))
                s_val, r_val = nearest
                name = unit.get("Name") or unit.get("HUDName") or f"ID:{unit.get('Id')}"
                lines.append(f"{name}: {r_val:.0f}m @ {s_val:.0f}")

            self.draw_readout(painter, x, margin_top + 6, lines)

        painter.setPen(chart_text())
        self.draw_axis_titles(painter, margin_left, margin_top, plot_w, plot_h,
                              tr("速度 (km/h)"), tr("转弯半径 (m)"))

        painter.setPen(chart_label())
        self.draw_heading(painter, chart_title('Units', 'turn_radius'))
        painter.setBrush(Qt.NoBrush)
        self.draw_locked_readout(painter)
        self.draw_series_empty_state(painter, QRectF(margin_left, margin_top, plot_w, plot_h))


class TurnRadiusArcWidget(LegendChart):
    """绘制指定速度下各单位的转弯半径圆弧（半圆）及图例"""
    def __init__(self, dm, unit_records=None, parent=None):
        super().__init__(parent)
        self.dm = dm
        self.unit_records = unit_records or []
        self.current_speed = 0
        self.reference_max_radius = 1000.0
        self.set_plot_minimum_height(280)
        self.setStyleSheet("background-color: #0D1215; border: 1px solid #46545B; border-radius: 0px;")
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.refresh_legend()

    def set_units(self, unit_records):
        self.unit_records = unit_records or []
        self.refresh_legend()
        self.update()

    def set_speed(self, speed):
        self.current_speed = speed
        self.refresh_legend()
        self.update()

    def set_reference_max_radius(self, radius):
        self.reference_max_radius = max(float(radius), 1.0)
        self.update()

    def _get_mobility(self, unit):
        return self.dm.get_unit_mobility(unit)

    def _get_speed_range(self, unit):
        """返回 (min_speed, max_speed, afterburn_speed) 均为km/h"""
        mobility = self._get_mobility(unit)
        fp_id = mobility.get("FlyPresetId", 0)
        fp = self.dm.id_maps.get("FlyPresets", {}).get(fp_id, {}) if fp_id else {}
        min_speed = (fp.get("MinSpeed", 0) or 0) * 3.6
        max_speed = (fp.get("MaxSpeed", 0) or 0) * 3.6
        if max_speed <= 0:
            max_speed = (mobility.get("MaxSpeedRoad", 0) or mobility.get("MaxCrossCountrySpeed", 0) or 0) * 3.6
        if min_speed <= 0:
            min_speed = max_speed * 0.5
        afterburn = (fp.get("AfterburnSpeed", 0) or 0) * 3.6
        if afterburn <= max_speed:
            afterburn = max_speed
        return float(min_speed), float(max_speed), float(afterburn)

    def _get_yaw_rate(self, unit, speed):
        """根据 FlyPreset 偏航数据插值计算给定速度下的偏航角速度 (rad/s)"""
        fp = self._get_fly_preset(unit)
        if not fp:
            mobility = self._get_mobility(unit)
            turn_rate = float(mobility.get("TurnRate", 0) or 0)
            return math.radians(turn_rate) if turn_rate > 0 else 0

        min_speed = float(fp.get("MinSpeed", 0) or 0) * 3.6
        corner_speed = float(fp.get("CornerSpeed", 0) or 0) * 3.6
        max_speed = float(fp.get("MaxSpeed", 0) or 0) * 3.6
        afterburn_speed = float(fp.get("AfterburnSpeed", 0) or 0) * 3.6

        min_yaw = float(fp.get("MinSpeedYaw", 0) or 0)
        corner_yaw = float(fp.get("CornerSpeedYaw", 0) or 0)
        max_yaw = float(fp.get("MaxSpeedYaw", 0) or 0)
        afterburn_yaw = float(fp.get("AfterburnYaw", 0) or 0)

        if min_yaw <= 0 and max_yaw <= 0:
            mobility = self._get_mobility(unit)
            turn_rate = float(mobility.get("TurnRate", 0) or 0)
            return math.radians(turn_rate) if turn_rate > 0 else 0

        if speed <= min_speed:
            return math.radians(min_yaw)
        elif speed <= corner_speed and corner_speed > min_speed:
            t = (speed - min_speed) / (corner_speed - min_speed)
            return math.radians(min_yaw + t * (corner_yaw - min_yaw))
        elif speed <= max_speed and max_speed > corner_speed:
            t = (speed - corner_speed) / (max_speed - corner_speed)
            return math.radians(corner_yaw + t * (max_yaw - corner_yaw))
        elif speed <= afterburn_speed and afterburn_speed > max_speed:
            t = (speed - max_speed) / (afterburn_speed - max_speed)
            return math.radians(max_yaw + t * (afterburn_yaw - max_yaw))
        else:
            return math.radians(afterburn_yaw)

    def _get_fly_preset(self, unit):
        mobility = self._get_mobility(unit)
        fp_id = mobility.get("FlyPresetId", 0)
        if fp_id:
            return self.dm.id_maps.get("FlyPresets", {}).get(fp_id, {})
        return {}

    def _get_radius(self, unit, speed):
        min_speed, max_speed, afterburn_speed = self._get_speed_range(unit)
        if speed < min_speed or speed > afterburn_speed:
            return None
        yaw = self._get_yaw_rate(unit, speed)
        if yaw <= 0:
            return None
        return (speed / 3.6) / yaw

    def _current_radii(self):
        radii = []
        for unit in self.unit_records:
            r = self._get_radius(unit, self.current_speed)
            if r is not None:
                radii.append((unit, r))
        return radii

    def legend_entries(self):
        colors = chart_series_colors()
        entries = []
        for idx, (unit, radius) in enumerate(self._current_radii()):
            name = unit.get("Name") or unit.get("HUDName") or f"ID:{unit.get('Id')}"
            entries.append((f"{name}: {radius:.0f} m", colors[idx % len(colors)], "line", TurnRadiusChartWidget._turn_key(unit)))
        return entries

    def legend_artwork(self):
        return {TurnRadiusChartWidget._turn_key(unit): ('unit', self.dm.get_effective_unit(unit) if self.dm is not None else unit)
                for unit in self.unit_records}

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.fillRect(self.rect(), chart_bg())

        if not self.unit_records:
            painter.setPen(chart_error())
            painter.drawText(self.rect(), Qt.AlignCenter, tr("无单位数据"))
            return

        radii = self._current_radii()

        if not radii:
            painter.setPen(chart_orange())
            painter.drawText(self.rect(), Qt.AlignCenter,
                             f"{tr('当前速度 ')}{self.current_speed:.0f}{tr(' 无有效转弯数据')}")
            return

        font_height = self.fontMetrics().height()
        cx = self.width() / 2
        cy = self.plot_height() - font_height - 18
        max_pixel = min(cx - 24, cy - font_height - 22)
        if max_pixel <= 0:
            return
        # Keep the reference scale until an actual arc would leave the viewport.
        reference = max(self.reference_max_radius, max(radius for _, radius in radii))
        scale = max_pixel / reference

        grid_values = [reference * fraction for fraction in (0.25, 0.5, 0.75, 1.0)]
        painter.setPen(chart_grid())
        for grid_r in grid_values:
            pixel_r = grid_r * scale
            painter.drawArc(QRectF(cx - pixel_r, cy - pixel_r, 2 * pixel_r, 2 * pixel_r), 0, 180 * 16)
        painter.drawLine(QPointF(cx - max_pixel, cy), QPointF(cx + max_pixel, cy))
        painter.setPen(chart_tick())
        next_left = float('inf')
        for grid_r in reversed(grid_values):
            text = f"{grid_r:.0f}m"
            x = cx + grid_r * scale
            half = self.fontMetrics().horizontalAdvance(text) / 2 + 1
            center = min(x, self.width() - half)
            if center + half + 5 <= next_left:
                self.draw_x_tick(painter, x, cy, text)
                next_left = center - half

        colors = chart_series_colors()

        # 绘制圆弧
        for idx, (unit, r) in enumerate(radii):
            color = colors[idx % len(colors)]
            key = TurnRadiusChartWidget._turn_key(unit)
            opacity = self.series_opacity(key)
            if opacity <= 0:
                continue
            painter.setOpacity(opacity)
            pixel_r = r * scale
            painter.setPen(QPen(color, self.series_pen_width(key, 2)))
            painter.drawArc(QRectF(cx - pixel_r, cy - pixel_r, 2 * pixel_r, 2 * pixel_r),
                            0, 180 * 16)
            painter.drawEllipse(QPointF(cx + pixel_r, cy), 3, 3)

        painter.setOpacity(1)
        painter.setPen(chart_label())
        painter.drawEllipse(QPointF(cx, cy), 2, 2)
        painter.setPen(chart_orange())
        self.draw_heading(painter, chart_title('Units', 'turn_arc'), f"{self.current_speed:.0f} km/h")
        painter.setBrush(Qt.NoBrush)
        self.draw_series_empty_state(painter)
