import json
import math
from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QPainter, QPen
from PySide6.QtWidgets import (
    QComboBox, QCompleter, QFrame, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QSizePolicy, QSlider,
    QVBoxLayout, QWidget,
)
from badata_ui.charts.catalog import title as chart_title
from badata.battle.armor_mechanics import ARMOR_KINETIC, armor_for_ammo, armor_targeted, damage_multiplier
from badata.battle.dps_mechanics import battle_armor_settings
from badata.i18n.i18n import tr
from badata_ui.chart_legend import LegendChart
from badata_ui.item_drop import ITEM_MIME_TYPE
from badata_ui.record_artwork import RecordArtwork
from badata_ui.theme import (
    chart_axis, chart_bg, chart_error, chart_grid, chart_label, chart_orange, chart_series_colors,
    chart_text, chart_tick,
)


class ComparisonBarChartWidget(LegendChart):
    """对比对象的单项性能柱状图，使用现有 OLED 风格绘制。"""

    def __init__(self, title, records, unit="", parent=None, *, series_keys=None, series_artwork=None):
        super().__init__(parent)
        self._series_artwork = series_artwork or {}
        self._series_keys = tuple(series_keys) if series_keys is not None else ()
        self._bar_geometry = ()
        self.title = title
        self.unit = unit
        self.set_plot_minimum_height(260)
        self.setMinimumWidth(340)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self.setStyleSheet("background-color: #0D1215; border: 1px solid #46545B; border-radius: 0px;")

        self.set_records(records)

    def _series_key(self, index):
        return self._series_keys[index] if index < len(self._series_keys) else index

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            for key, rect in self._bar_geometry:
                if self.is_series_visible(key) and rect.contains(event.position()):
                    self.set_highlighted_series(key)
                    self.series_location_requested.emit(key)
                    event.accept()
                    return
        super().mousePressEvent(event)

    def set_records(self, records):
        self._bar_geometry = ()
        self.records = records or []
        self.refresh_legend()
        self.update()

    def legend_artwork(self):
        return self._series_artwork

    def legend_entries(self):
        colors = chart_series_colors()
        return [(f"{index + 1}. {name}: {float(value):.1f} {self.unit}".rstrip(),
                 colors[index % len(colors)], "bar", self._series_key(index))
                for index, (name, value) in enumerate(self.records)]

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.fillRect(self.rect(), chart_bg())
        if not self.records:
            painter.setPen(chart_error())
            painter.drawText(self.rect(), Qt.AlignCenter, tr("没有可比较的数据"))
            return

        max_value = max(max(float(value), 0.0) for _, value in self.records)
        scale_max = max_value * 1.15 if max_value > 0 else 1.0
        ticks = [f"{scale_max * index / 4:.3g}" for index in range(5)]
        fm = painter.fontMetrics()
        gutter = max(fm.horizontalAdvance(label) for label in ticks) + fm.height() + 20
        left, top, plot_w, plot_h = self.plot_geometry(gutter, 38, 20, 38)
        if plot_w <= 0 or plot_h <= 0:
            return
        painter.setPen(chart_orange())
        self.draw_heading(painter, self.title, self.unit)
        painter.setPen(chart_axis())
        painter.drawLine(left, top, left, top + plot_h)
        painter.drawLine(left, top + plot_h, left + plot_w, top + plot_h)

        for index, label in enumerate(ticks):
            y = top + plot_h * (1 - index / 4)
            painter.setPen(chart_grid())
            painter.drawLine(left, int(y), left + plot_w, int(y))
            painter.setPen(chart_tick())
            self.draw_y_tick(painter, left, y, label)

        colors = chart_series_colors()
        count = len(self.records)
        slot = plot_w / count
        bar_w = min(72, slot * 0.68)
        metrics = painter.fontMetrics()
        hit_regions = []
        for index, (_, raw_value) in enumerate(self.records):
            value = max(float(raw_value), 0.0)
            bar_h = plot_h * value / scale_max
            x = left + slot * index + (slot - bar_w) / 2
            y = top + plot_h - bar_h
            key = self._series_key(index)
            opacity = self.series_opacity(key)
            if opacity <= 0:
                continue
            painter.setOpacity(opacity)
            hit_regions.append((key, QRectF(x, min(y, top + plot_h - 6), bar_w, max(6, bar_h))))
            emphasis = self.series_pen_width(key, 1)
            painter.setPen(QPen(chart_text(), emphasis) if emphasis > 1.5 else Qt.NoPen)
            painter.setBrush(colors[index % len(colors)])
            painter.drawRoundedRect(QRectF(x, y, bar_w, bar_h), 3, 3)
            painter.setPen(chart_label())
            label = f"{value:.1f}"
            if metrics.horizontalAdvance(label) + 4 <= slot:
                painter.drawText(QRectF(left + slot * index, y - metrics.height() - 4, slot, metrics.height()),
                                 Qt.AlignCenter, label)
            ordinal = str(index + 1)
            if metrics.horizontalAdvance(ordinal) + 2 <= slot:
                self.draw_x_tick(painter, x + bar_w / 2, top + plot_h, ordinal)
        self._bar_geometry = hit_regions
        painter.setOpacity(1)
        painter.setBrush(Qt.NoBrush)
        self.draw_series_empty_state(painter, QRectF(left, top, plot_w, plot_h))


class AmmoDropZone(QFrame):
    """接收从列表或独立窗口拖入的弹药记录。"""
    ammo_dropped = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAcceptDrops(True)
        self.label = QLabel(tr("拖入弹药到此处"), self)
        self.label.setAlignment(Qt.AlignCenter)
        self.label.setStyleSheet("color: #27D7C4; padding: 6px; border: none;")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(4, 2, 4, 2)
        self.artwork = RecordArtwork(max_size=(48, 24))
        layout.addWidget(self.artwork)
        layout.addWidget(self.label, 1)
        self.setStyleSheet(
            "QFrame { background-color: #11181C; border: 1px dashed #52636B; border-radius: 2px; }"
        )

    def _payload(self, event):
        mime = event.mimeData()
        if not mime.hasFormat(ITEM_MIME_TYPE):
            return None
        try:
            payload = json.loads(bytes(mime.data(ITEM_MIME_TYPE)).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return None
        if payload.get("data_key") != "Ammunitions":
            return None
        try:
            return int(payload.get("id"))
        except (TypeError, ValueError):
            return None

    def dragEnterEvent(self, event):
        if self._payload(event) is not None:
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event):
        ammo_id = self._payload(event)
        if ammo_id is None:
            event.ignore()
            return
        self.ammo_dropped.emit(ammo_id)
        event.acceptProposedAction()

    def set_ammo_name(self, name, record=None):
        self.artwork.set_record('ammo', record)
        self.label.setText(f"{tr('已选择弹药: ')}{name}")


class UnitResistanceChartPanel(QWidget):
    """单位抗性下的单弹药击杀数量柱状图及其选择控件。"""
    POSITION_FIELDS = {
        "front": ("HeatArmorFront", "KinArmorFront"),
        "rear": ("HeatArmorRear", "KinArmorRear"),
        "side": ("HeatArmorSides", "KinArmorSides"),
        "top": ("HeatArmorTop", "KinArmorTop"),
    }

    def __init__(self, dm, units, parent=None):
        super().__init__(parent)
        self.dm = dm
        # 图表只对非步兵目标计算；混合对比时忽略步兵，避免使用不适用的装甲模型。
        self.units = [unit for unit in (units or []) if unit.get("Type") != 2]
        self.ammo_records = list(dm.id_maps.get("Ammunitions", {}).values())
        self.ammo_by_id = {record.get("Id"): record for record in self.ammo_records}
        self.selected_ammo = self.ammo_records[0] if self.ammo_records else None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        controls = QGroupBox(tr("图表参数"))
        controls_layout = QVBoxLayout(controls)
        first_row = QHBoxLayout()
        first_row.addWidget(QLabel(tr("弹药型号:")))
        self.ammo_combo = QComboBox()
        self.ammo_combo.setEditable(True)
        self.ammo_combo.setInsertPolicy(QComboBox.NoInsert)
        self.ammo_combo.setSizeAdjustPolicy(QComboBox.AdjustToContents)
        names = []
        for ammo in sorted(self.ammo_records, key=lambda item: str(item.get("Name", ""))):
            name = ammo.get("Name") or f"ID:{ammo.get('Id')}"
            self.ammo_combo.addItem(name, ammo.get("Id"))
            names.append(name)
        completer = QCompleter(names, self.ammo_combo)
        completer.setCaseSensitivity(Qt.CaseInsensitive)
        completer.setFilterMode(Qt.MatchContains)
        self.ammo_combo.setCompleter(completer)
        self.ammo_combo.currentIndexChanged.connect(self._on_ammo_combo_changed)
        first_row.addWidget(self.ammo_combo, 1)
        self.drop_zone = AmmoDropZone()
        self.drop_zone.setMinimumWidth(190)
        self.drop_zone.ammo_dropped.connect(self._set_ammo_by_id)
        first_row.addWidget(self.drop_zone, 1)
        controls_layout.addLayout(first_row)

        second_row = QHBoxLayout()
        second_row.addWidget(QLabel(tr("攻击距离:")))
        self.distance_slider = QSlider(Qt.Horizontal)
        self.distance_slider.setRange(0, 5000)
        self.distance_slider.setSingleStep(50)
        self.distance_slider.setPageStep(100)
        self.distance_slider.setValue(500)
        self.distance_slider.valueChanged.connect(self._on_distance_changed)
        second_row.addWidget(self.distance_slider, 1)
        self.distance_input = QLineEdit("500")
        self.distance_input.setFixedWidth(70)
        self.distance_input.setAlignment(Qt.AlignCenter)
        self.distance_input.setToolTip(tr("可直接输入距离，回车或失焦生效"))
        self.distance_input.editingFinished.connect(self._on_distance_input_changed)
        second_row.addWidget(self.distance_input)
        second_row.addWidget(QLabel("m"))
        second_row.addSpacing(12)
        second_row.addWidget(QLabel(tr("攻击位置:")))
        self.position_combo = QComboBox()
        for label, value in (("前", "front"), ("后", "rear"), ("侧", "side"), ("顶", "top")):
            self.position_combo.addItem(tr(label), value)
        self.position_combo.currentIndexChanged.connect(self._update_chart)
        second_row.addWidget(self.position_combo)
        second_row.addStretch()
        controls_layout.addLayout(second_row)
        layout.addWidget(controls)

        self.chart = ComparisonBarChartWidget(chart_title('Units', 'unit_resistance'), [], tr("发"))
        layout.addWidget(self.chart, 1)
        if self.selected_ammo is not None:
            self._set_ammo_by_id(self.selected_ammo.get("Id"))
        self._update_chart()

    def _combo_index(self, ammo_id):
        for index in range(self.ammo_combo.count()):
            if self.ammo_combo.itemData(index) == ammo_id:
                return index
        return -1

    def _on_ammo_combo_changed(self, index):
        ammo_id = self.ammo_combo.itemData(index)
        if ammo_id in self.ammo_by_id:
            self._set_ammo_by_id(ammo_id)

    def _set_ammo_by_id(self, ammo_id):
        ammo = self.ammo_by_id.get(ammo_id)
        if ammo is None:
            return
        self.selected_ammo = ammo
        # 攻击距离不能超过当前弹药的最大有效射程。
        max_range = self._ammo_max_range(ammo)
        self.distance_slider.setRange(0, max_range)
        self.distance_slider.setPageStep(max(1, min(100, max_range // 10)))
        current_distance = min(self.distance_slider.value(), max_range)
        self.distance_slider.setValue(current_distance)
        self.distance_input.setText(str(current_distance))
        index = self._combo_index(ammo_id)
        if index >= 0 and self.ammo_combo.currentIndex() != index:
            self.ammo_combo.blockSignals(True)
            self.ammo_combo.setCurrentIndex(index)
            self.ammo_combo.blockSignals(False)
        self.drop_zone.set_ammo_name(ammo.get("Name") or f"ID:{ammo_id}", ammo)
        # 带有攻顶属性的弹药只能计算顶部装甲，避免误选其它攻击部位。
        top_attack = bool(ammo.get("TopArmorAttack"))
        top_index = self.position_combo.findData("top")
        self.position_combo.blockSignals(True)
        if top_attack and top_index >= 0:
            self.position_combo.setCurrentIndex(top_index)
        self.position_combo.setEnabled(not top_attack)
        self.position_combo.blockSignals(False)
        self.position_combo.setToolTip(
            tr("该弹药具有攻顶属性，攻击位置已锁定为顶部") if top_attack else ""
        )
        self._update_chart()

    @staticmethod
    def _ammo_max_range(ammo):
        """返回弹药可用的最大攻击距离（米）。"""
        values = [
            ammo.get("GroundRange"), ammo.get("LowAltRange"),
            ammo.get("HighAltRange"), ammo.get("MaxRange"),
        ]
        try:
            return max(0, int(math.ceil(max(float(value or 0) for value in values))))
        except (TypeError, ValueError):
            return 0

    def _on_distance_changed(self, value):
        if self.distance_input.text() != str(value):
            self.distance_input.blockSignals(True)
            self.distance_input.setText(str(value))
            self.distance_input.blockSignals(False)
        self._update_chart()

    def _on_distance_input_changed(self):
        try:
            value = int(float(self.distance_input.text().strip()))
        except (TypeError, ValueError, OverflowError):
            value = self.distance_slider.value()
        value = max(self.distance_slider.minimum(), min(self.distance_slider.maximum(), value))
        self.distance_input.setText(str(value))
        if value != self.distance_slider.value():
            self.distance_slider.setValue(value)
        else:
            self._update_chart()

    def _damage_per_shot(self, ammo, armor, distance, *, force_heat=False):
        base = ammo.get("Damage") or 0
        if armor_targeted(ammo) == ARMOR_KINETIC:
            base = ammo.get("DamageVsTanks") or ammo.get("DamageVsVehicles") or base
        return float(base) * damage_multiplier(ammo, distance, armor, battle_armor_settings(self.dm),
                                               force_heat=force_heat)

    def _update_chart(self):
        if not hasattr(self, "chart"):
            return
        records = []
        if self.selected_ammo is not None:
            heat_key, kin_key = self.POSITION_FIELDS[self.position_combo.currentData()]
            distance = self.distance_slider.value()
            for unit in self.units:
                armor = self.dm.get_unit_armor(unit, unit.get("__options")) or {}
                generic = armor.get("ArmorValue") or 0
                armor_value = generic if generic > 0 else armor_for_ammo(
                    self.selected_ammo, armor.get(kin_key) or 0, armor.get(heat_key) or 0)
                hp = armor.get("MaxHealthPoints") or unit.get("MaxHealthPoints") or 0
                damage = self._damage_per_shot(self.selected_ammo, float(armor_value), distance,
                                               force_heat=generic > 0)
                shots = math.ceil(float(hp) / damage) if damage > 0 and hp else 0
                name = unit.get("HUDName") or unit.get("Name") or f"ID:{unit.get('Id')}"
                records.append((name, shots))
        self.chart.set_records(records)
