from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QPainter, QPen
from PySide6.QtWidgets import QSizePolicy
from badata_ui.charts.catalog import title as chart_title
from badata.battle.armor_mechanics import (
    ARMOR_BYPASS, ARMOR_HEAT, ARMOR_KINETIC, armor_targeted, damage_multiplier,
    first_positive_range, penetration_at_distance,
)
from badata.battle.dps_mechanics import battle_armor_settings, target_armor_multiplier
from badata.i18n.i18n import tr
from badata_ui.catalog.presentation import target_armor_text
from badata_ui.chart_legend import LegendChart
from badata_ui.theme import (
    chart_axis, chart_bg, chart_error, chart_grid, chart_label, chart_orange, chart_series_colors,
    chart_text, chart_tick,
)


class DamageChartWidget(LegendChart):
    """绘制弹药穿深/伤害倍率随距离变化的折线图，支持鼠标悬停显示数值"""

    def __init__(self, ammo=None, dm=None, parent=None):
        super().__init__(parent)
        self.ammo = ammo or {}
        self.dm = dm
        self.kinetic_armor = 100.0
        self.chemical_armor = 100.0
        self.generic_armor = None
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.set_plot_minimum_height(350)
        self.setMinimumWidth(400)
        self.setStyleSheet("background-color: #0D1215; border: 1px solid #46545B; border-radius: 2px;")
        self.hover_distance = None
        self._last_max_range = 0
        self.setMouseTracking(True)

    def set_ammo(self, ammo):
        self.ammo = ammo or {}
        self.refresh_legend()
        self.update()

    def set_armor_values(self, kinetic, chemical):
        try:
            self.kinetic_armor = float(kinetic)
            self.chemical_armor = float(chemical)
        except:
            self.kinetic_armor = 100.0
            self.chemical_armor = 100.0
        self.update()

    def set_generic_armor(self, armor):
        self.generic_armor = armor
        self.update()

    def _get_max_range(self):
        return first_positive_range(self.ammo)

    def _damage_multiplier_at_distance(self, dist):
        return target_armor_multiplier(self.ammo, dist, self.kinetic_armor, self.chemical_armor,
                                       self.generic_armor, battle_armor_settings(self.dm))

    def legend_entries(self):
        return [(tr("伤害倍率 (%)"), chart_series_colors()[0])] if self._get_max_range() > 0 else []

    def _plot_geometry(self):
        margin_left = 60
        margin_right = 20
        margin_top = 30
        margin_bottom = 40
        return self.plot_geometry(margin_left, margin_top, margin_right, margin_bottom)

    def mouseMoveEvent(self, event):
        if self.ammo:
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

        max_range = self._get_max_range()
        self._last_max_range = max_range
        if max_range <= 0:
            painter.setPen(chart_error())
            painter.drawText(self.rect(), Qt.AlignCenter, tr("未找到射程数据 (GroundRange)"))
            return

        samples = 200
        points = []
        for i in range(samples + 1):
            dist = max_range * i / samples
            mult = self._damage_multiplier_at_distance(dist)
            points.append((dist, mult))

        y_max = 100.0
        # 坐标轴与网格
        painter.setPen(chart_axis())
        painter.drawLine(margin_left, margin_top, margin_left, margin_top + plot_h)
        painter.drawLine(margin_left, margin_top + plot_h, margin_left + plot_w, margin_top + plot_h)
        for i in range(6):
            y = margin_top + plot_h - (plot_h * (i / 5.0))
            painter.setPen(chart_grid())
            painter.drawLine(margin_left, int(y), margin_left + plot_w, int(y))
            painter.setPen(chart_tick())
            self.draw_y_tick(painter, margin_left, y, f"{i*20}%")
        for fraction in self.x_tick_fractions(plot_w, f"{max_range:.0f}m"):
            x = margin_left + plot_w * fraction
            painter.setPen(chart_grid())
            painter.drawLine(int(x), margin_top, int(x), margin_top + plot_h)
            painter.setPen(chart_tick())
            self.draw_x_tick(painter, x, margin_top + plot_h, f"{max_range * fraction:.0f}m")

        # 曲线
        pen = QPen(chart_series_colors()[0], 2)
        painter.setPen(pen)
        prev_x = None
        prev_y = None
        for dist, mult in points:
            x = margin_left + plot_w * (dist / max_range)
            y = margin_top + plot_h - (plot_h * (mult * 100) / y_max)
            if prev_x is not None:
                painter.drawLine(prev_x, prev_y, int(x), int(y))
            prev_x = int(x)
            prev_y = int(y)

        # 悬停信息
        if self.hover_distance is not None and self.underMouse():
            dist = self.hover_distance
            x = margin_left + plot_w * (dist / max_range)
            mult = self._damage_multiplier_at_distance(dist) * 100
            painter.setPen(QPen(chart_orange(), 1, Qt.DashLine))
            painter.drawLine(int(x), margin_top, int(x), margin_top + plot_h)
            self.draw_readout(painter, x, margin_top + 6, [f"{dist:.0f} m", f"{tr('伤害倍率: ')}{mult:.1f}%"])

        # 轴标签与标题
        painter.setPen(chart_text())
        self.draw_axis_titles(painter, margin_left, margin_top, plot_w, plot_h,
                              tr("距离 (m)"), tr("伤害倍率 (%)"))

        type_str = tr({ARMOR_KINETIC: "动能弹 (AP/Kinetic)", ARMOR_HEAT: "化学能弹 (HEAT/HE)"}
                      .get(armor_targeted(self.ammo), "无视装甲"))
        painter.setPen(chart_orange())
        armor_text = target_armor_text(self.kinetic_armor, self.chemical_armor, self.generic_armor)
        self.draw_heading(painter, f"{type_str} | {armor_text}{tr(' | 最大射程: ')}{max_range:.0f}m")


class ArmorDamageChartWidget(LegendChart):
    """绘制武器单发伤害随装甲厚度变化的折线图（支持多条武器曲线）"""

    def __init__(self, dm, weapon_groups=None, distance=500, max_armor=200, x_axis="armor",
                 kinetic_armor=10.0, chemical_armor=10.0, parent=None,
                 max_kinetic_armor=None, max_chemical_armor=None):
        super().__init__(parent)
        self.generic_armor = None
        self.dm = dm
        self.weapon_groups = weapon_groups or []
        self.distance = distance
        # 装甲横轴模式下，动能弹(AP)按抗穿上限、化学能弹(HEAT)按抗破上限分别归一化，形成双横轴。
        self.max_kinetic_armor = float(max_armor if max_kinetic_armor is None else max_kinetic_armor)
        self.max_chemical_armor = float(max_armor if max_chemical_armor is None else max_chemical_armor)
        # 兼容旧属性的单一“最大装甲厚度”。
        self.max_armor = self.max_kinetic_armor
        # x_axis: "armor" 为横轴装甲厚度；"distance" 为横轴距离（用抗穿/抗破作为固定目标防护）。
        self.x_axis = x_axis
        try:
            self.kinetic_armor = float(kinetic_armor)
        except (ValueError, TypeError):
            self.kinetic_armor = 10.0
        try:
            self.chemical_armor = float(chemical_armor)
        except (ValueError, TypeError):
            self.chemical_armor = 10.0
        self.set_plot_minimum_height(350)
        self.setMinimumWidth(340)
        self.setMouseTracking(True)
        self._plot_cache = None
        self.hover_fraction = None
        self.setStyleSheet("background-color: #0D1215; border: 1px solid #46545B; border-radius: 0px;")
        self._last_x_max = self.max_kinetic_armor if x_axis == "armor" else 1000.0

    def set_data(self, weapon_groups, distance=None, max_kinetic_armor=None, max_chemical_armor=None):
        self.weapon_groups = weapon_groups or []
        if distance is not None:
            self.distance = float(distance)
        if max_kinetic_armor is not None:
            self.max_kinetic_armor = float(max_kinetic_armor)
            # 兼容旧的单一“最大装甲厚度”调用：同时作为抗穿/抗破上限。
            if max_chemical_armor is None:
                self.max_chemical_armor = float(max_kinetic_armor)
        if max_chemical_armor is not None:
            self.max_chemical_armor = float(max_chemical_armor)
        self._plot_cache = None
        self.refresh_legend()
        self.update()

    def set_armor_values(self, kinetic, chemical):
        try:
            self.kinetic_armor = float(kinetic)
        except (ValueError, TypeError):
            self.kinetic_armor = 10.0
        try:
            self.chemical_armor = float(chemical)
        except (ValueError, TypeError):
            self.chemical_armor = 10.0
        self.update()

    def set_max_armor(self, value):
        try:
            value = float(value)
        except (TypeError, ValueError):
            value = 200.0
        self.max_kinetic_armor = value
        self.max_chemical_armor = value
        self.max_armor = value
        self.update()

    def _damage_multiplier_at_armor(self, ammo, armor):
        return damage_multiplier(ammo, self.distance, armor, battle_armor_settings(self.dm),
                                 force_heat=self.generic_armor is not None and armor > 0)

    def _get_base_damage_per_shot(self, weapon_pair):
        weapon = weapon_pair["weapon"]
        ammo = weapon_pair["ammo"]
        if not weapon or not ammo:
            return 0.0
        damage = ammo.get("Damage") or 0
        if armor_targeted(ammo) == ARMOR_KINETIC:
            damage = ammo.get("DamageVsTanks") or ammo.get("DamageVsVehicles") or damage
        quantity = weapon_pair.get("quantity", 1)
        return float(damage) * quantity

    def _get_group_damage_at_armor(self, group, armor):
        total = 0.0
        for wp in group.get("pairs", []):
            ammo = wp.get("ammo")
            if not ammo:
                continue
            mult = self._damage_multiplier_at_armor(ammo, armor)
            total += self._get_base_damage_per_shot(wp) * mult
        return total

    # ---------- 距离横轴模式：用抗穿/抗破作为固定目标防护 ----------
    def _get_max_distance(self):
        ranges = []
        for group in self.weapon_groups:
            for wp in group.get("pairs", []):
                ammo = wp.get("ammo")
                if not ammo:
                    continue
                rng = first_positive_range(ammo)
                if rng and rng > 0:
                    ranges.append(float(rng))
        return max(ranges) if ranges else 1000.0

    def set_generic_armor(self, armor):
        self.generic_armor = armor
        self.update()

    def _damage_multiplier_at_distance(self, ammo, dist):
        return target_armor_multiplier(
            ammo, dist, self.kinetic_armor, self.chemical_armor, self.generic_armor, battle_armor_settings(self.dm))

    def _get_group_damage_at_distance(self, group, dist):
        total = 0.0
        for wp in group.get("pairs", []):
            ammo = wp.get("ammo")
            if not ammo:
                continue
            mult = self._damage_multiplier_at_distance(ammo, dist)
            total += self._get_base_damage_per_shot(wp) * mult
        return total

    def _group_ammo_type(self, group):
        return next((armor_targeted(wp["ammo"]) for wp in group.get("pairs", []) if wp.get("ammo")),
                    ARMOR_BYPASS)

    def _group_x_max(self, group):
        """该曲线所在横轴的上限：距离模式统一按射程；装甲模式按弹种取抗穿/抗破上限。"""
        if self.x_axis == "distance":
            return self._get_max_distance()
        if self.generic_armor is not None:
            return self.generic_armor
        if self._group_ammo_type(group) == ARMOR_KINETIC:
            return self.max_kinetic_armor
        return self.max_chemical_armor

    def _x_max(self):
        if self.x_axis == "distance":
            return self._get_max_distance()
        if self.generic_armor is not None:
            return self.generic_armor
        return max(self.max_kinetic_armor, self.max_chemical_armor)

    def _group_damage_at(self, group, x):
        if self.x_axis == "distance":
            return self._get_group_damage_at_distance(group, x)
        return self._get_group_damage_at_armor(group, x)

    def legend_artwork(self):
        return {(group.get('id'), i): group.get('artwork', ())
                for i, group in enumerate(self.weapon_groups) if group.get('artwork')}

    def legend_entries(self):
        colors = chart_series_colors()
        return [(group.get("name", f"{tr('武器')}{idx + 1}"), colors[idx % len(colors)], "line", (group.get("id"), idx))
                for idx, group in enumerate(self.weapon_groups)]

    def _plot_geometry(self):
        margin_left = 70
        margin_right = 30
        # 装甲双横轴模式需要为顶轴刻度预留空间。
        margin_top = 64 if self.x_axis == "armor" else 40
        margin_bottom = 60
        return self.plot_geometry(margin_left, margin_top, margin_right, margin_bottom)

    def mouseMoveEvent(self, event):
        if self.weapon_groups:
            margin_left, margin_top, plot_w, plot_h = self._plot_geometry()
            if plot_w > 0:
                frac = (event.position().x() - margin_left) / plot_w
                frac = max(0.0, min(1.0, frac))
                if self.hover_fraction is None or abs(self.hover_fraction - frac) > 0.002:
                    self.hover_fraction = frac
                    self.update()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event):
        if self.hover_fraction is not None:
            self.hover_fraction = None
            self.update()
        super().leaveEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.fillRect(self.rect(), chart_bg())

        if not self.weapon_groups:
            painter.setPen(chart_error())
            painter.drawText(self.rect(), Qt.AlignCenter, tr("没有可用于对比的反坦克武器"))
            return

        margin_left, margin_top, plot_w, plot_h = self._plot_geometry()
        margin_right = self.width() - margin_left - plot_w
        if plot_w <= 0 or plot_h <= 0:
            return

        x_max = self._x_max()
        if x_max <= 0:
            x_max = 1.0
        self._last_x_max = x_max

        context = (self.x_axis, self.distance, self.max_kinetic_armor, self.max_chemical_armor, self.generic_armor, self.kinetic_armor, self.chemical_armor, battle_armor_settings(self.dm))
        if self._plot_cache is None or self._plot_cache[0] != context:
            samples = 200
            curves = []
            for group in self.weapon_groups:
                g_max = self._group_x_max(group)
                curve = []
                for i in range(samples + 1):
                    value = g_max * i / samples
                    damage = self._group_damage_at(group, value)
                    # 以比例存点，便于抗穿/抗破上限不同的双横轴共用同一绘图区。
                    curve.append((i / samples, damage))
                curves.append(curve)

            all_damage = [damage for curve in curves for _, damage in curve]
            max_damage = max(all_damage) if all_damage else 1.0
            if max_damage <= 0:
                max_damage = 1.0
            y_max = max_damage * 1.1
            self._plot_cache = context, curves, y_max
        _, curves, y_max = self._plot_cache

        # 装甲模式下抗穿/抗破上限不同时，绘制双横轴。
        dual_axis = (self.x_axis == "armor" and self.generic_armor is None
                     and abs(self.max_chemical_armor - self.max_kinetic_armor) > 1e-6)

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
        for fraction in self.x_tick_fractions(plot_w, f"{max(x_max, self.max_chemical_armor):g}m"):
            x = margin_left + plot_w * fraction
            painter.setPen(chart_grid())
            painter.drawLine(int(x), margin_top, int(x), margin_top + plot_h)
            painter.setPen(chart_tick())
            if self.x_axis == "distance":
                self.draw_x_tick(painter, x, margin_top + plot_h, f"{x_max * fraction:.0f}m")
            elif self.generic_armor is not None:
                self.draw_x_tick(painter, x, margin_top + plot_h, f"{self.generic_armor * fraction:g}")
            else:
                # 底轴：抗穿（动能弹）
                self.draw_x_tick(painter, x, margin_top + plot_h, f"{self.max_kinetic_armor * fraction:.0f}")
                if dual_axis:
                    # 顶轴：抗破（化学能弹）
                    self.draw_x_tick(painter, x, margin_top, f"{self.max_chemical_armor * fraction:.0f}", above=True)

        colors = chart_series_colors()
        for idx, group in enumerate(self.weapon_groups):
            key = (group.get("id"), idx)
            opacity = self.series_opacity(key)
            if opacity <= 0:
                continue
            painter.setOpacity(opacity)
            pen = QPen(colors[idx % len(colors)], self.series_pen_width(key, 2))
            painter.setPen(pen)
            prev_x = None
            prev_y = None
            for frac, damage in curves[idx]:
                x = margin_left + plot_w * frac
                y = margin_top + plot_h - (plot_h * (damage / y_max))
                if prev_x is not None:
                    painter.drawLine(prev_x, prev_y, int(x), int(y))
                prev_x = int(x)
                prev_y = int(y)

        painter.setOpacity(1)
        if self.hover_fraction is not None and self.underMouse():
            frac = self.hover_fraction
            x = margin_left + plot_w * frac
            painter.setPen(QPen(chart_orange(), 1, Qt.DashLine))
            painter.drawLine(int(x), margin_top, int(x), margin_top + plot_h)
            if self.x_axis == "distance":
                heading = f"{x_max * frac:.0f} m"
            elif self.generic_armor is not None:
                heading = tr("装甲值：{value:g}").format(value=self.generic_armor * frac)
            elif dual_axis:
                heading = (f"{tr('抗穿 ')}{self.max_kinetic_armor * frac:.0f}"
                           f"{tr(' / 抗破 ')}{self.max_chemical_armor * frac:.0f}")
            else:
                heading = f"{self.max_kinetic_armor * frac:.0f} mm"

            lines = [heading]
            for idx, group in enumerate(self.weapon_groups):
                if not self.is_series_visible((group.get("id"), idx)):
                    continue
                g_max = self._group_x_max(group)
                damage = self._group_damage_at(group, g_max * frac)
                name = group.get("name", f"{tr('武器')}{idx+1}")
                line = f"{name}: {damage:.1f}"
                lines.append(line)

            self.draw_readout(painter, x, margin_top + 6, lines)

        painter.setPen(chart_text())
        axis_label = ("距离 (m)" if self.x_axis == "distance" else
                      "装甲值" if self.generic_armor is not None else "抗穿装甲 (mm)")
        self.draw_axis_titles(painter, margin_left, margin_top, plot_w, plot_h,
                              tr(axis_label), tr("总伤害"))

        # 图表参数
        painter.setPen(chart_label())
        if self.x_axis == "distance":
            header = target_armor_text(self.kinetic_armor, self.chemical_armor, self.generic_armor)
        elif self.generic_armor is not None:
            header = tr("距离 {distance:g} m · 最大装甲值：{value:g}").format(
                distance=self.distance, value=self.generic_armor)
        elif dual_axis:
            header = (f"{tr('距离 ')}{self.distance:.0f}{tr('m ｜ 抗穿(底) 0-')}{self.max_kinetic_armor:.0f}"
                      f"{tr(' ｜ 抗破(顶) 0-')}{self.max_chemical_armor:.0f} mm")
        else:
            header = f"{tr('距离: ')}{self.distance:.0f}{tr('m | 最大装甲: ')}{self.max_kinetic_armor:.0f}mm"
        self.draw_heading(painter, header)
        painter.setBrush(Qt.NoBrush)
        self.draw_series_empty_state(painter, QRectF(margin_left, margin_top, plot_w, plot_h))


class PenetrationDistanceChartWidget(LegendChart):
    """绘制多个弹药穿深随距离变化的曲线"""
    def __init__(self, dm, ammo_records=None, parent=None):
        super().__init__(parent)
        self.dm = dm
        self.ammo_records = ammo_records or []
        self.set_plot_minimum_height(350)
        self.setMinimumWidth(340)
        self.setMouseTracking(True)
        self._plot_cache = None
        self.hover_distance = None
        self._last_max_range = 0
        self.setStyleSheet("background-color: #0D1215; border: 1px solid #46545B; border-radius: 0px;")

    def set_ammo_records(self, ammo_records):
        self.ammo_records = ammo_records or []
        self._plot_cache = None
        self.refresh_legend()
        self.update()

    def legend_artwork(self):
        return {(ammo.get("Id"), i): ("ammo", ammo) for i, ammo in enumerate(self._plotted_ammo())}

    def _plotted_ammo(self):
        return [ammo for ammo in self.ammo_records if armor_targeted(ammo) != ARMOR_BYPASS]

    def _get_max_range(self, ammo):
        return first_positive_range(ammo)

    def legend_entries(self):
        colors = chart_series_colors()
        return [(ammo.get("Name") or f"ID:{ammo.get('Id')}", colors[idx % len(colors)], "line", (ammo.get("Id"), idx))
                for idx, ammo in enumerate(self._plotted_ammo())]

    def _plot_geometry(self):
        margin_left = 70
        margin_right = 30
        margin_top = 40
        margin_bottom = 60
        return self.plot_geometry(margin_left, margin_top, margin_right, margin_bottom)

    def mouseMoveEvent(self, event):
        if self.ammo_records:
            margin_left, _, plot_w, _ = self._plot_geometry()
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

        records = self._plotted_ammo()
        if not records:
            painter.setPen(chart_error())
            painter.drawText(self.rect(), Qt.AlignCenter, tr("没有可绘制穿深的弹药"))
            return

        margin_left, margin_top, plot_w, plot_h = self._plot_geometry()
        if plot_w <= 0 or plot_h <= 0:
            return

        max_range = max(self._get_max_range(a) for a in records)
        self._last_max_range = max_range
        if max_range <= 0:
            painter.setPen(chart_error())
            painter.drawText(self.rect(), Qt.AlignCenter, tr("未找到射程数据"))
            return

        context = max_range
        if self._plot_cache is None or self._plot_cache[0] != context:
            samples = 200
            curves = []
            for ammo in records:
                curve = []
                for i in range(samples + 1):
                    dist = max_range * i / samples
                    pen = penetration_at_distance(ammo, dist)
                    curve.append((dist, pen))
                curves.append(curve)

            max_pen = max(v for curve in curves for _, v in curve)
            if max_pen <= 0:
                max_pen = 1.0
            y_max = max_pen * 1.1
            self._plot_cache = context, curves, y_max
        _, curves, y_max = self._plot_cache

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

        for fraction in self.x_tick_fractions(plot_w, f"{max_range:.0f}"):
            x = margin_left + plot_w * fraction
            painter.setPen(chart_grid())
            painter.drawLine(int(x), margin_top, int(x), margin_top + plot_h)
            painter.setPen(chart_tick())
            self.draw_x_tick(painter, x, margin_top + plot_h, f"{max_range * fraction:.0f}")

        colors = chart_series_colors()

        for idx, ammo in enumerate(records):
            key = (ammo.get("Id"), idx)
            opacity = self.series_opacity(key)
            if opacity <= 0:
                continue
            painter.setOpacity(opacity)
            painter.setPen(QPen(colors[idx % len(colors)], self.series_pen_width(key, 2)))
            prev_x = None
            prev_y = None
            for dist, pen in curves[idx]:
                x = margin_left + plot_w * (dist / max_range)
                y = margin_top + plot_h - (plot_h * (pen / y_max))
                if prev_x is not None:
                    painter.drawLine(prev_x, prev_y, int(x), int(y))
                prev_x = int(x)
                prev_y = int(y)

        painter.setOpacity(1)
        if self.hover_distance is not None:
            dist = self.hover_distance
            x = margin_left + plot_w * (dist / max_range)
            painter.setPen(QPen(chart_orange(), 1, Qt.DashLine))
            painter.drawLine(int(x), margin_top, int(x), margin_top + plot_h)
            lines = [f"{dist:.0f} m"]
            for idx, ammo in enumerate(records):
                if not self.is_series_visible((ammo.get("Id"), idx)):
                    continue
                pen = penetration_at_distance(ammo, dist)
                name = ammo.get("Name") or f"ID:{ammo.get('Id')}"
                lines.append(f"{name}: {pen:.0f}mm")
            self.draw_readout(painter, x, margin_top + 6, lines)

        painter.setPen(chart_text())
        self.draw_axis_titles(painter, margin_left, margin_top, plot_w, plot_h,
                              tr("距离 (m)"), tr("穿深 (mm)"))

        # 图表参数
        painter.setPen(chart_label())
        self.draw_heading(painter, chart_title('Ammunitions', 'penetration_distance'))
        painter.setBrush(Qt.NoBrush)
        self.draw_series_empty_state(painter, QRectF(margin_left, margin_top, plot_w, plot_h))
