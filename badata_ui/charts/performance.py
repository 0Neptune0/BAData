from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QPainter, QPen
from PySide6.QtWidgets import QSizePolicy
from badata.battle.armor_mechanics import (
    ARMOR_HEAT, armor_targeted, damage_multiplier, first_positive_range,
)
from badata.battle.dps_mechanics import (
    DpsTarget, battle_armor_settings, estimate_dps, target_armor_multiplier,
)
from badata.i18n.i18n import tr
from badata_ui.catalog.presentation import dps_target_text, target_armor_text
from badata_ui.chart_exploration import ChartSample
from badata_ui.chart_legend import LegendChart
from badata_ui.theme import (
    chart_axis, chart_bg, chart_error, chart_grid, chart_label, chart_orange, chart_series_colors,
    chart_text, chart_tick,
)


class UnitDPSChartWidget(LegendChart):
    """绘制步兵单位对目标的总DPS随距离变化折线图（考虑对方防护）"""

    def __init__(self, dm, weapon_pairs=None, parent=None):
        super().__init__(parent)
        self.dm = dm
        self.weapon_pairs = weapon_pairs or []
        self.max_range_override = 0
        self.armor_value = 0.0  # 对方防护装甲值(mm)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.set_plot_minimum_height(350)
        self.setMinimumWidth(400)
        self.setStyleSheet("background-color: #0D1215; border: 1px solid #46545B; border-radius: 0px;")
        self.hover_distance = None
        self._last_max_range = 0
        self.setMouseTracking(True)

    def set_data(self, weapon_pairs):
        self.weapon_pairs = weapon_pairs or []
        self.refresh_legend()
        self.update()

    def set_max_range_override(self, value):
        self.max_range_override = value
        self.update()

    def set_armor_value(self, value):
        """设置对方防护装甲值(mm)"""
        try:
            self.armor_value = float(value)
        except (TypeError, ValueError):
            self.armor_value = 0.0
        self.update()

    def _armor_multiplier(self, ammo, dist):
        return damage_multiplier(ammo, dist, self.armor_value, battle_armor_settings(self.dm))

    def _get_max_range(self, weapon_pair):
        return first_positive_range(weapon_pair.get("ammo") or {})

    def _damage_multiplier_at_distance(self, ammo, dist):
        max_range = first_positive_range(ammo)
        if max_range <= 0 or dist > max_range:
            return 0.0

        start_falloff = ammo.get("DamageFalloffStart") or ammo.get("FalloffStart") or 0
        end_falloff = ammo.get("DamageFalloffEnd") or ammo.get("FalloffEnd") or max_range
        falloff_mult = ammo.get("DamageFalloffMultiplier") or ammo.get("FalloffMultiplier") or 1.0

        if start_falloff > 0 and end_falloff > start_falloff:
            if dist <= start_falloff:
                base_mult = 1.0
            elif dist >= end_falloff:
                base_mult = falloff_mult
            else:
                t = (dist - start_falloff) / (end_falloff - start_falloff)
                base_mult = 1.0 - t * (1.0 - falloff_mult)
        else:
            base_mult = 1.0

        armor_mult = self._armor_multiplier(ammo, dist)
        return base_mult * armor_mult

    def target(self):
        return getattr(self.dm, "dps_target", DpsTarget("infantry", self.armor_value))

    def _get_total_dps_at_distance(self, dist):
        target = self.target()
        settings = battle_armor_settings(self.dm)
        return sum(estimate_dps(wp["weapon"], wp["ammo"], target, settings, distance=dist)[1]
                   * wp.get("quantity", 1) for wp in self.weapon_pairs
                   if self._get_max_range(wp) > 0)

    def legend_entries(self):
        return [(tr("持续DPS"), chart_series_colors()[0])] if self.weapon_pairs else []

    def _plot_geometry(self):
        margin_left = 60
        margin_right = 20
        margin_top = 30
        margin_bottom = 40
        return self.plot_geometry(margin_left, margin_top, margin_right, margin_bottom)

    def mouseMoveEvent(self, event):
        if self.weapon_pairs:
            margin_left, margin_top, plot_w, plot_h = self._plot_geometry()
            max_range = self._last_max_range
            if max_range > 0 and plot_w > 0:
                dist = (event.position().x() - margin_left) / plot_w * max_range
                dist = max(0.0, min(max_range, dist))
                if self.hover_distance is None or abs(self.hover_distance - dist) > 0.5:
                    self.hover_distance = dist
                    self.update()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event):
        if self.hover_distance is not None:
            self.hover_distance = None
            self.update()
        super().leaveEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.fillRect(self.rect(), chart_bg())

        margin_left, margin_top, plot_w, plot_h = self._plot_geometry()
        if plot_w <= 0 or plot_h <= 0:
            return

        max_ranges = [self._get_max_range(wp) for wp in self.weapon_pairs if wp.get("ammo")]
        max_range = max(max_ranges) if max_ranges else 0
        if self.max_range_override > 0:
            max_range = self.max_range_override
        self._last_max_range = max_range

        if max_range <= 0:
            painter.setPen(chart_error())
            painter.drawText(self.rect(), Qt.AlignCenter, tr("未找到武器射程数据"))
            return

        samples = 200
        dps_points = []
        for i in range(samples + 1):
            dist = max_range * i / samples
            dps = self._get_total_dps_at_distance(dist)
            dps_points.append((dist, dps))

        max_dps = max(dps for _, dps in dps_points)
        if max_dps <= 0:
            max_dps = 1.0
        y_max = max_dps * 1.1

        painter.setPen(chart_axis())
        painter.drawLine(margin_left, margin_top, margin_left, margin_top + plot_h)
        painter.drawLine(margin_left, margin_top + plot_h, margin_left + plot_w, margin_top + plot_h)

        for i in range(5):
            y = margin_top + plot_h - (plot_h * (i / 4.0))
            painter.setPen(chart_grid())
            painter.drawLine(margin_left, int(y), margin_left + plot_w, int(y))
            painter.setPen(chart_tick())
            val = y_max * (i / 4.0)
            self.draw_y_tick(painter, margin_left, y, f"{val:.0f}")

        for fraction in self.x_tick_fractions(plot_w, f"{max_range:.0f}m"):
            x = margin_left + plot_w * fraction
            painter.setPen(chart_grid())
            painter.drawLine(int(x), margin_top, int(x), margin_top + plot_h)
            painter.setPen(chart_tick())
            self.draw_x_tick(painter, x, margin_top + plot_h, f"{max_range * fraction:.0f}m")

        pen = QPen(chart_series_colors()[0], 2)
        painter.setPen(pen)
        prev_x = None
        prev_y = None
        for dist, dps in dps_points:
            x = margin_left + plot_w * (dist / max_range)
            y = margin_top + plot_h - (plot_h * (dps / y_max))
            if prev_x is not None:
                painter.drawLine(prev_x, prev_y, int(x), int(y))
            prev_x = int(x)
            prev_y = int(y)

        if self.hover_distance is not None:
            dist = self.hover_distance
            x = margin_left + plot_w * (dist / max_range)
            dps = self._get_total_dps_at_distance(dist)
            painter.setPen(QPen(chart_orange(), 1, Qt.DashLine))
            painter.drawLine(int(x), margin_top, int(x), margin_top + plot_h)
            self.draw_readout(painter, x, margin_top + 6, [f"{dist:.0f} m", f"{tr('总DPS: ')}{dps:.1f}"])

        painter.setPen(chart_text())
        self.draw_axis_titles(painter, margin_left, margin_top, plot_w, plot_h,
                              tr("距离 (m)"), "DPS")
        painter.setPen(chart_orange())
        self.draw_heading(painter, f"{dps_target_text(self.target())}{tr(' | 最大射程: ')}{max_range:.0f}m")


class MultiUnitDPSChartWidget(LegendChart):
    """绘制多个步兵单位对目标的总DPS随距离变化对比曲线，支持双装甲值"""

    def __init__(self, dm, unit_records=None, parent=None):
        super().__init__(parent)
        self.dm = dm
        self.unit_records = unit_records or []
        self.kinetic_armor = 10.0
        self.chemical_armor = 10.0
        self.generic_armor = None
        self.max_range_override = 300
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.set_plot_minimum_height(450)
        self.setMinimumWidth(340)
        self.setStyleSheet("background-color: #0D1215; border: 1px solid #46545B; border-radius: 0px;")
        self.hover_distance = None
        self._last_max_range = 0
        self.setMouseTracking(True)
        self._curve_cache = None
        self.enable_readout_lock()


    def set_units(self, unit_records):
        self.unit_records = unit_records or []
        self._curve_cache = None
        self.refresh_legend()
        self.refresh_exploration()
        if self._exploration is None:
            self.refresh_readout()
        self.update()

    def set_armor_values(self, kinetic, chemical):
        try:
            self.kinetic_armor = float(kinetic)
        except:
            self.kinetic_armor = 10.0
        try:
            self.chemical_armor = float(chemical)
        except:
            self.chemical_armor = 10.0
        self._curve_cache = None
        self.refresh_exploration()
        if self._exploration is None:
            self.refresh_readout()
        self.update()

    def set_max_range_override(self, value):
        self.max_range_override = value
        self._curve_cache = None
        self.refresh_exploration()
        if self._exploration is None:
            self.refresh_readout()
        self.update()

    def _get_max_range(self, weapon_pair):
        return first_positive_range(weapon_pair.get("ammo") or {})

    def set_generic_armor(self, armor):
        self.generic_armor = armor
        self._curve_cache = None
        self.refresh_exploration()
        if self._exploration is None:
            self.refresh_readout()
        self.update()

    def _damage_multiplier_at_distance(self, ammo, dist):
        max_range = first_positive_range(ammo)
        if max_range <= 0 or dist > max_range:
            return 0.0

        # 基础伤害衰减
        start_falloff = ammo.get("DamageFalloffStart") or ammo.get("FalloffStart") or 0
        end_falloff = ammo.get("DamageFalloffEnd") or ammo.get("FalloffEnd") or max_range
        falloff_mult = ammo.get("DamageFalloffMultiplier") or ammo.get("FalloffMultiplier") or 1.0

        if start_falloff > 0 and end_falloff > start_falloff:
            if dist <= start_falloff:
                base_mult = 1.0
            elif dist >= end_falloff:
                base_mult = falloff_mult
            else:
                t = (dist - start_falloff) / (end_falloff - start_falloff)
                base_mult = 1.0 - t * (1.0 - falloff_mult)
        else:
            base_mult = 1.0

        return base_mult * target_armor_multiplier(
            ammo, dist, self.kinetic_armor, self.chemical_armor, self.generic_armor, battle_armor_settings(self.dm))

    def _get_unit_weapon_pairs(self, unit_record):
        u_id = unit_record.get("Id")
        option_list = unit_record.get("__options")
        if option_list is None:
            option_list = self.dm.get_unit_option_state(u_id)
        effective_unit_id = u_id
        if option_list:
            for opt in option_list:
                replace_id, _ = self.dm.get_option_unit_replacement(opt)
                if replace_id > 0:
                    effective_unit_id = replace_id
                    break
        return self.dm.get_unit_weapons_and_ammo(effective_unit_id, option_list)

    def target(self):
        return getattr(self.dm, "dps_target", DpsTarget("vehicle", self.generic_armor, self.kinetic_armor, self.chemical_armor))

    def _get_total_dps_at_distance(self, weapon_pairs, dist):
        target = self.target()
        settings = battle_armor_settings(self.dm)
        return sum(estimate_dps(wp["weapon"], wp["ammo"], target, settings, distance=dist)[1]
                   * wp.get("quantity", 1) for wp in weapon_pairs
                   if self._get_max_range(wp) > 0)

    def legend_artwork(self):
        return {self._series_key(unit, i): (unit.get('__artwork_kind', 'unit'), unit)
                for i, unit in enumerate(self.unit_records)}

    def legend_entries(self):
        colors = chart_series_colors()
        return [(unit.get("__display") or unit.get("Name") or unit.get("HUDName") or f"ID:{unit.get('Id')}",
                                   colors[idx % len(colors)], "line", self._series_key(unit, idx))
                for idx, unit in enumerate(self.unit_records)]

    def _plot_geometry(self):
        margin_left = 70
        margin_right = 30
        margin_top = 40
        margin_bottom = 60
        return self.plot_geometry(margin_left, margin_top, margin_right, margin_bottom)

    @staticmethod
    def _series_key(unit, index):
        return unit.get("__key", unit.get("Id", index))

    def _plot_data(self):
        context = (self.target(), battle_armor_settings(self.dm))
        if self._curve_cache is not None and self._curve_cache[0] == context:
            return self._curve_cache[1]
        all_weapon_pairs = [self._get_unit_weapon_pairs(unit) for unit in self.unit_records]
        ranges = [max((self._get_max_range(pair) for pair in pairs), default=0) for pairs in all_weapon_pairs]
        max_range = self.max_range_override if self.max_range_override > 0 else max(ranges, default=0)
        samples = 200
        curves = []
        for wp in all_weapon_pairs:
            curve = []
            for i in range(samples + 1):
                dist = max_range * i / samples
                dps = self._get_total_dps_at_distance(wp, dist)
                curve.append((dist, dps))
            curves.append(curve)

        all_dps = [dps for curve in curves for _, dps in curve]
        max_dps = max(all_dps) if all_dps else 1.0
        if max_dps <= 0:
            max_dps = 1.0
        data = (max_range, all_weapon_pairs, ranges, curves, max_dps * 1.1)
        self._curve_cache = context, data
        return data

    def readout_lines(self, distance):
        _, pairs, ranges, _, _ = self._plot_data()
        lines = [f"{distance:.1f} m"]
        for idx, (unit, weapons, maximum) in enumerate(zip(self.unit_records, pairs, ranges)):
            if not self.is_series_visible(self._series_key(unit, idx)):
                continue
            name = unit.get("__display") or unit.get("Name") or unit.get("HUDName") or f"ID:{unit.get('Id')}"
            value = (tr("无数据") if maximum <= 0 else tr("超出范围") if distance > maximum
                     else f"{self._get_total_dps_at_distance(weapons, distance):.1f} DPS")
            lines.append(f"{name}: {value}")
        return lines

    def readout_plot_rect(self):
        return QRectF(*self._plot_geometry())

    def exploration_full_bounds(self):
        maximum, _, ranges, _, _ = self._plot_data()
        return (0.0, maximum) if maximum > 0 and any(value > 0 for value in ranges) else None

    def exploration_samples(self, distance):
        _, sources, ranges, _, y_max = self._plot_data()
        bounds = self.exploration_view_bounds()
        if bounds is None:
            return
        low, high = bounds
        rect = self.readout_plot_rect()
        colors = chart_series_colors()
        for idx, (row, maximum) in enumerate(zip(self.unit_records, ranges)):
            key = self._series_key(row, idx)
            if not self.is_series_visible(key):
                continue
            name = row.get("__display") or row.get("Name") or row.get("HUDName") or f"ID:{row.get('Id')}"
            value = self._get_total_dps_at_distance(sources[idx], distance) if 0 <= distance <= maximum and maximum > 0 else None
            point = (QPointF(rect.left() + rect.width() * (distance - low) / (high - low),
                             rect.bottom() - rect.height() * value / y_max)
                     if value is not None and low <= distance <= high else None)
            yield ChartSample(key, name, value, "DPS", colors[idx % len(colors)], point)

    def readout_value_at(self, position):
        rect = self.readout_plot_rect()
        bounds = self.exploration_view_bounds()
        if bounds is not None and rect.width() > 0 and rect.contains(position):
            low, high = bounds
            return low + (high - low) * (position.x() - rect.left()) / rect.width()
        return None

    def mouseMoveEvent(self, event):
        if self.unit_records:
            dist = self.readout_value_at(event.position())
            if dist is not None:
                if self.hover_distance is None or abs(self.hover_distance - dist) > 0.5:
                    self.hover_distance = dist
                    self.update()
            elif self.hover_distance is not None:
                self.hover_distance = None
                self.update()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event):
        if self.hover_distance is not None:
            self.hover_distance = None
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

        max_range, weapon_pairs, ranges, curves, y_max = self._plot_data()
        self._last_max_range = max_range
        if max_range <= 0:
            painter.setPen(chart_error())
            painter.drawText(self.rect(), Qt.AlignCenter, tr("未找到武器射程数据"))
            return

        painter.setPen(chart_axis())
        painter.drawLine(margin_left, margin_top, margin_left, margin_top + plot_h)
        painter.drawLine(margin_left, margin_top + plot_h, margin_left + plot_w, margin_top + plot_h)

        for i in range(5):
            y = margin_top + plot_h - (plot_h * (i / 4.0))
            painter.setPen(chart_grid())
            painter.drawLine(margin_left, int(y), margin_left + plot_w, int(y))
            painter.setPen(chart_tick())
            val = y_max * (i / 4.0)
            self.draw_y_tick(painter, margin_left, y, f"{val:.0f}")

        low, high = self.exploration_view_bounds() or (0.0, max_range)
        span = high - low
        for fraction in self.x_tick_fractions(plot_w, f"{high:g}m"):
            x = margin_left + plot_w * fraction
            painter.setPen(chart_grid())
            painter.drawLine(int(x), margin_top, int(x), margin_top + plot_h)
            painter.setPen(chart_tick())
            self.draw_x_tick(painter, x, margin_top + plot_h, f"{low + span * fraction:g}m")

        painter.save()
        painter.setClipRect(self.readout_plot_rect().adjusted(-1, -1, 1, 1))
        colors = chart_series_colors()
        for idx, curve in enumerate(curves):
            key = self._series_key(self.unit_records[idx], idx)
            opacity = self.series_opacity(key)
            if opacity <= 0:
                continue
            painter.setOpacity(opacity)
            pen = QPen(colors[idx % len(colors)], self.series_pen_width(key, 2))
            painter.setPen(pen)
            prev_x = None
            prev_y = None
            for dist, dps in curve:
                x = margin_left + plot_w * ((dist - low) / span)
                y = margin_top + plot_h - (plot_h * (dps / y_max))
                if prev_x is not None:
                    painter.drawLine(prev_x, prev_y, int(x), int(y))
                prev_x = int(x)
                prev_y = int(y)

        painter.restore()
        if (self.locked_readout_value is None and self.hover_distance is not None
                and low <= self.hover_distance <= high and self.underMouse()):
            dist = self.hover_distance
            x = margin_left + plot_w * ((dist - low) / span)
            painter.setPen(QPen(chart_orange(), 1, Qt.DashLine))
            painter.drawLine(int(x), margin_top, int(x), margin_top + plot_h)
            self.draw_readout(painter, x, margin_top + 6, self.readout_lines(dist))

        painter.setPen(chart_text())
        self.draw_axis_titles(painter, margin_left, margin_top, plot_w, plot_h,
                              tr("距离 (m)"), "DPS")

        # 图表参数
        painter.setPen(chart_label())
        self.draw_heading(painter, f"{dps_target_text(self.target())}{tr(' | 最大射程: ')}{max_range:.0f}m")
        painter.setBrush(Qt.NoBrush)
        self.draw_locked_readout(painter)
        self.draw_series_empty_state(painter, self.readout_plot_rect())


class UnitAmmoPerformanceChartWidget(LegendChart):
    """绘制单位单个武器所有弹药随距离的伤害倍率/伤害数值曲线"""

    def __init__(self, dm, weapon_pairs=None, kinetic_armor=10.0, chemical_armor=10.0, parent=None):
        super().__init__(parent)
        self.generic_armor = None
        self.dm = dm
        self.weapon_pairs = weapon_pairs or []
        self.kinetic_armor = self._to_float(kinetic_armor)
        self.chemical_armor = self._to_float(chemical_armor)
        self.display_mode = "percent"  # "percent" 或 "damage"
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.set_plot_minimum_height(420)
        self.setMinimumWidth(340)
        self.setStyleSheet("background-color: #0D1215; border: 1px solid #46545B; border-radius: 0px;")
        self.hover_distance = None
        self._last_max_range = 0
        self.setMouseTracking(True)
        self._curve_cache = None
        self.enable_readout_lock()

    @staticmethod
    def _to_float(val):
        if isinstance(val, tuple):
            val = val[0] if len(val) > 0 else 0
        try:
            return float(val)
        except (ValueError, TypeError):
            return 10.0

    def set_data(self, weapon_pairs, kinetic_armor=None, chemical_armor=None):
        self.weapon_pairs = weapon_pairs or []
        if kinetic_armor is not None:
            self.kinetic_armor = self._to_float(kinetic_armor)
        if chemical_armor is not None:
            self.chemical_armor = self._to_float(chemical_armor)
        self._curve_cache = None
        self.refresh_legend()
        self.refresh_exploration()
        if self._exploration is None:
            self.refresh_readout()
        self.update()

    def set_display_mode(self, mode):
        """设置显示模式：'percent' 或 'damage'"""
        if mode == self.display_mode:
            return
        self.display_mode = mode
        self.transition_data()
        self._curve_cache = None
        self.refresh_exploration()
        if self._exploration is None:
            self.refresh_readout()
        self.update()

    def _legend_ammo(self):
        ammo_infos = []
        seen_ids = set()
        for pair in self.weapon_pairs:
            ammo = pair.get("ammo")
            if ammo and ammo.get("Id") not in seen_ids:
                seen_ids.add(ammo.get("Id"))
                ammo_infos.append(ammo)
        return ammo_infos

    def _get_max_range(self, ammo):
        return first_positive_range(ammo)

    def set_generic_armor(self, armor):
        self.generic_armor = armor
        self._curve_cache = None
        self.refresh_exploration()
        if self._exploration is None:
            self.refresh_readout()
        self.update()

    def _damage_multiplier_at_distance(self, ammo, dist):
        return target_armor_multiplier(
            ammo, dist, self.kinetic_armor, self.chemical_armor, self.generic_armor, battle_armor_settings(self.dm))

    def _get_ammo_base_damage(self, ammo):
        """获取弹药基础伤害（对步兵/载具，取合适值）"""
        if not ammo:
            return 0
        chemical = self.chemical_armor if self.generic_armor is None else self.generic_armor
        if armor_targeted(ammo) == ARMOR_HEAT and chemical > 0:
            damage = ammo.get("Damage") or 0
        else:
            damage = (
                ammo.get("DamageVsInfantry")
                or ammo.get("DamageInfantry")
                or ammo.get("DamageVsTanks")
                or ammo.get("Damage")
                or 0
            )
        quantity = 1
        for pair in self.weapon_pairs:
            if pair.get("ammo") and pair["ammo"].get("Id") == ammo.get("Id"):
                quantity = pair.get("quantity", 1)
                break
        return float(damage) * quantity

    def legend_artwork(self):
        return {self._series_key(ammo): ('ammo', ammo) for ammo in self._legend_ammo()}

    def legend_entries(self):
        colors = chart_series_colors()
        return [(ammo.get("Name") or f"ID:{ammo.get('Id')}", colors[idx % len(colors)], "line", self._series_key(ammo))
                for idx, ammo in enumerate(self._legend_ammo())]

    def _plot_geometry(self):
        margin_left = 70
        margin_right = 30
        margin_top = 40
        margin_bottom = 60
        return self.plot_geometry(margin_left, margin_top, margin_right, margin_bottom)

    @staticmethod
    def _series_key(ammo):
        return ("ammo", ammo.get("Id"))

    def _plot_data(self):
        context = battle_armor_settings(self.dm)
        if self._curve_cache is not None and self._curve_cache[0] == context:
            return self._curve_cache[1]
        ammo_infos = self._legend_ammo()
        max_range = max((self._get_max_range(ammo) for ammo in ammo_infos), default=0)
        samples = 200
        curves = []
        ammo_ranges = []
        for idx, ammo in enumerate(ammo_infos):
            ammo_max_range = self._get_max_range(ammo)
            ammo_ranges.append(ammo_max_range)
            curve = []
            for i in range(samples + 1):
                dist = max_range * i / samples
                mult = self._damage_multiplier_at_distance(ammo, dist)
                if self.display_mode == "percent":
                    value = mult * 100
                else:
                    value = mult * self._get_ammo_base_damage(ammo)
                curve.append((dist, value))
            curves.append(curve)

        if self.display_mode == "percent":
            y_max = 100.0
        else:
            all_values = [v for curve in curves for _, v in curve]
            max_value = max(all_values) if all_values else 1
            y_max = max_value * 1.1 if max_value > 0 else 1

        data = (max_range, ammo_infos, ammo_ranges, curves, y_max)
        self._curve_cache = context, data
        return data

    def readout_lines(self, distance):
        _, ammos, ranges, _, _ = self._plot_data()
        lines = [f"{distance:.1f} m"]
        for ammo, maximum in zip(ammos, ranges):
            if not self.is_series_visible(self._series_key(ammo)):
                continue
            name = ammo.get("Name") or f"ID:{ammo.get('Id')}"
            if maximum <= 0:
                value = tr("无数据")
            elif distance > maximum:
                value = tr("超出范围")
            else:
                mult = self._damage_multiplier_at_distance(ammo, distance)
                value = f"{mult * 100:.1f}%" if self.display_mode == "percent" else f"{mult * self._get_ammo_base_damage(ammo):.1f}"
            lines.append(f"{name}: {value}")
        return lines

    def readout_plot_rect(self):
        return QRectF(*self._plot_geometry())

    def exploration_full_bounds(self):
        maximum, _, ranges, _, _ = self._plot_data()
        return (0.0, maximum) if maximum > 0 and any(value > 0 for value in ranges) else None

    def exploration_samples(self, distance):
        _, sources, ranges, _, y_max = self._plot_data()
        bounds = self.exploration_view_bounds()
        if bounds is None:
            return
        low, high = bounds
        rect = self.readout_plot_rect()
        colors = chart_series_colors()
        for idx, (row, maximum) in enumerate(zip(sources, ranges)):
            key = self._series_key(row)
            if not self.is_series_visible(key):
                continue
            name = row.get("Name") or f"ID:{row.get('Id')}"
            value = (self._damage_multiplier_at_distance(row, distance) * (100 if self.display_mode == "percent" else self._get_ammo_base_damage(row))) if 0 <= distance <= maximum and maximum > 0 else None
            point = (QPointF(rect.left() + rect.width() * (distance - low) / (high - low),
                             rect.bottom() - rect.height() * value / y_max)
                     if value is not None and low <= distance <= high else None)
            yield ChartSample(key, name, value, "%" if self.display_mode == "percent" else "", colors[idx % len(colors)], point)

    def readout_value_at(self, position):
        rect = self.readout_plot_rect()
        bounds = self.exploration_view_bounds()
        if bounds is not None and rect.width() > 0 and rect.contains(position):
            low, high = bounds
            return low + (high - low) * (position.x() - rect.left()) / rect.width()
        return None

    def mouseMoveEvent(self, event):
        if self.weapon_pairs:
            dist = self.readout_value_at(event.position())
            if dist is not None:
                if self.hover_distance is None or abs(self.hover_distance - dist) > 0.5:
                    self.hover_distance = dist
                    self.update()
            elif self.hover_distance is not None:
                self.hover_distance = None
                self.update()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event):
        if self.hover_distance is not None:
            self.hover_distance = None
            self.update()
        super().leaveEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.fillRect(self.rect(), chart_bg())

        if not self.weapon_pairs:
            painter.setPen(chart_error())
            painter.drawText(self.rect(), Qt.AlignCenter, tr("该武器没有可用弹药"))
            return

        margin_left, margin_top, plot_w, plot_h = self._plot_geometry()
        margin_right = self.width() - margin_left - plot_w
        if plot_w <= 0 or plot_h <= 0:
            return

        max_range, ammo_infos, ammo_ranges, curves, y_max = self._plot_data()
        self._last_max_range = max_range
        if max_range <= 0:
            painter.setPen(chart_error())
            painter.drawText(self.rect(), Qt.AlignCenter, tr("未找到弹药射程数据"))
            return

        painter.setPen(chart_axis())
        painter.drawLine(margin_left, margin_top, margin_left, margin_top + plot_h)
        painter.drawLine(margin_left, margin_top + plot_h, margin_left + plot_w, margin_top + plot_h)
        for i in range(6):
            y = margin_top + plot_h - (plot_h * (i / 5.0))
            painter.setPen(chart_grid())
            painter.drawLine(margin_left, int(y), margin_left + plot_w, int(y))
            val = y_max * (i / 5.0)
            painter.setPen(chart_tick())
            if self.display_mode == "percent":
                self.draw_y_tick(painter, margin_left, y, f"{val:.0f}%")
            else:
                self.draw_y_tick(painter, margin_left, y, f"{val:.0f}")
        low, high = self.exploration_view_bounds() or (0.0, max_range)
        span = high - low
        for fraction in self.x_tick_fractions(plot_w, f"{high:g}m"):
            x = margin_left + plot_w * fraction
            painter.setPen(chart_grid())
            painter.drawLine(int(x), margin_top, int(x), margin_top + plot_h)
            painter.setPen(chart_tick())
            self.draw_x_tick(painter, x, margin_top + plot_h, f"{low + span * fraction:g}m")

        painter.save()
        painter.setClipRect(self.readout_plot_rect().adjusted(-1, -1, 1, 1))
        colors = chart_series_colors()
        for idx, ammo in enumerate(ammo_infos):
            key = self._series_key(ammo)
            opacity = self.series_opacity(key)
            if opacity <= 0:
                continue
            painter.setOpacity(opacity)
            pen = QPen(colors[idx % len(colors)], self.series_pen_width(key, 2))
            painter.setPen(pen)
            ammo_max_range = ammo_ranges[idx]
            prev_x = None
            prev_y = None
            for dist, value in curves[idx]:
                if dist > ammo_max_range:
                    prev_x = None
                    prev_y = None
                    continue
                x = margin_left + plot_w * ((dist - low) / span)
                y = margin_top + plot_h - (plot_h * (value / y_max))
                if prev_x is not None:
                    painter.drawLine(prev_x, prev_y, int(x), int(y))
                prev_x = int(x)
                prev_y = int(y)

        painter.restore()
        if (self.locked_readout_value is None and self.hover_distance is not None
                and low <= self.hover_distance <= high and self.underMouse()):
            dist = self.hover_distance
            x = margin_left + plot_w * ((dist - low) / span)
            painter.setPen(QPen(chart_orange(), 1, Qt.DashLine))
            painter.drawLine(int(x), margin_top, int(x), margin_top + plot_h)
            self.draw_readout(painter, x, margin_top + 6, self.readout_lines(dist))

        painter.setPen(chart_text())
        self.draw_axis_titles(painter, margin_left, margin_top, plot_w, plot_h,
                              tr("距离 (m)"), tr("伤害倍率 (%)") if self.display_mode == "percent" else tr("伤害数值"))

        # 图表参数
        painter.setPen(chart_label())
        self.draw_heading(painter, f"{target_armor_text(self.kinetic_armor, self.chemical_armor, self.generic_armor)}{tr(' | 最大射程: ')}{max_range:.0f}m")
        painter.setBrush(Qt.NoBrush)
        self.draw_locked_readout(painter)
        self.draw_series_empty_state(painter, self.readout_plot_rect())
