from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QSizePolicy
from badata_ui.charts.catalog import title as chart_title
from badata.i18n.i18n import tr
from badata_ui.chart_legend import LegendChart
from badata_ui.theme import chart_bg, chart_error, chart_label, chart_series_colors, chart_text


class WeaponRangeWidget(LegendChart):
    """Compact weapon-range icon: dashed range rings and launch-angle sectors."""

    def __init__(self, weapon_pairs=None, parent=None):
        super().__init__(parent)
        self.set_plot_minimum_height(250)
        self.setMinimumWidth(320)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.set_weapon_pairs(weapon_pairs)

    def set_weapon_pairs(self, pairs):
        # A weapon/ammunition pair can occur once per mount source. Its range
        # and launch sector are identical, so only show one visual series.
        unique = {}
        for pair in pairs or ():
            weapon, ammo = pair.get('weapon') or {}, pair.get('ammo')
            if not ammo:
                continue
            key = (weapon.get('Id', id(weapon)), ammo.get('Id', id(ammo)))
            unique.setdefault(key, pair)
        self.weapon_pairs = list(unique.values())
        self.setToolTip("\n".join(
            f"{(pair.get('weapon') or {}).get('Name', 'Weapon')} / "
            f"{(pair.get('ammo') or {}).get('Name', 'Ammunition')}: "
            f"{self._range(pair.get('ammo') or {}):.0f}m"
            for pair in self.weapon_pairs if pair.get("ammo")))
        self.refresh_legend()
        self.update()

    @staticmethod
    def _range(ammo):
        return max(float(ammo.get("GroundRange") or 0),
                   float(ammo.get("LowAltRange") or 0),
                   float(ammo.get("HighAltRange") or 0))

    def _range_pairs(self):
        return [(p.get("weapon") or {}, p["ammo"]) for p in self.weapon_pairs
                if p.get("ammo") and self._range(p["ammo"]) > 0]

    @staticmethod
    def _range_key(weapon, ammo, index):
        return (weapon.get("Id"), ammo.get("Id"), index)

    def legend_artwork(self):
        return {self._range_key(weapon, ammo, i): (('weapon', weapon), ('ammo', ammo))
                for i, (weapon, ammo) in enumerate(self._range_pairs())}

    def legend_entries(self):
        colors = chart_series_colors()
        entries = []
        has_launch_sector = False
        for index, (weapon, ammo) in enumerate(self._range_pairs()):
            color = colors[index % len(colors)]
            weapon_name = weapon.get("Name") or weapon.get("Id") or tr("武器")
            ammo_name = ammo.get("Name") or ammo.get("Id") or tr("弹药")
            entries.append((f"{weapon_name} / {ammo_name}: {self._range(ammo):.0f} m", color, "dash", self._range_key(weapon, ammo, index)))
            has_launch_sector |= float(ammo.get("LaunchMarginAngle") or 0) > 0
        if has_launch_sector:
            entries.append((tr("发射余量角扇区"), chart_label(), "area"))
        return entries

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.fillRect(self.rect(), chart_bg())
        pairs = self._range_pairs()
        if not pairs:
            painter.setPen(chart_error())
            painter.drawText(self.rect(), Qt.AlignCenter, tr("未找到武器射程数据"))
            return
        header = self.fontMetrics().height() + 16
        center = QPointF(self.width() / 2, (self.plot_height() + header) / 2)
        radius = max(0.0, min(self.width() - 32, self.plot_height() - header - 24) / 2)
        max_range = max(self._range(ammo) for _, ammo in pairs)
        colors = chart_series_colors()
        for index, (weapon, ammo) in enumerate(pairs):
            color = colors[index % len(colors)]
            key = self._range_key(weapon, ammo, index)
            opacity = self.series_opacity(key)
            if opacity <= 0:
                continue
            painter.setOpacity(opacity)
            value = self._range(ammo)
            ring_radius = radius * value / max_range
            painter.setPen(QPen(color, self.series_pen_width(key, 1.5), Qt.DashLine))
            painter.setBrush(Qt.NoBrush)
            painter.drawEllipse(center, ring_radius, ring_radius)
            angle = float(ammo.get("LaunchMarginAngle") or 0)
            if angle > 0:
                rect = QRectF(center.x() - ring_radius, center.y() - ring_radius,
                              ring_radius * 2, ring_radius * 2)
                painter.setBrush(QColor(color.red(), color.green(), color.blue(), 45))
                painter.setPen(QPen(color, 1, Qt.SolidLine))
                painter.drawPie(rect, int((90 - angle / 2) * 16), int(angle * 16))
        painter.setOpacity(1)
        painter.setPen(chart_text())
        self.draw_heading(painter, chart_title('Units', 'weapon_range'))
        # 原点用圆点表示，避免与距离数值混淆。
        painter.setPen(QPen(chart_text(), 1))
        painter.setBrush(chart_text())
        painter.drawEllipse(center, 3, 3)
        painter.setBrush(Qt.NoBrush)
        self.draw_series_empty_state(painter)
