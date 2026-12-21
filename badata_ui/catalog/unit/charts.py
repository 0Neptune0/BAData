from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLabel, QVBoxLayout, QWidget
from badata.i18n.i18n import tr
from badata_ui.catalog.presentation import parse_armor
from badata_ui.chart_toolbar import ChartParameterGroup
from badata_ui.charts.damage import ArmorDamageChartWidget
from badata_ui.charts.performance import UnitAmmoPerformanceChartWidget, UnitDPSChartWidget
from badata_ui.charts.readout import ChartReadoutHost
from badata_ui.common.widgets import ClickableLabel
from badata_ui.catalog.cards import OrbitSection as CollapsibleSectionWidget


class UnitCharts:
    """catalog / unit / charts behavior for UnitDetailView."""

    def _add_unit_dps_chart_section(self):
        chart_container = QWidget()
        chart_layout = QVBoxLayout(chart_container)
        chart_layout.setContentsMargins(0, 0, 0, 0)
        chart_layout.setSpacing(6)

        controls = QHBoxLayout()
        controls.addWidget(QLabel(tr("最大距离:")))
        self.range_combo = QComboBox()
        for val in [200, 250, 300, 400, 600, 750]:
            self.range_combo.addItem(f"{val}m", val)
        self.range_combo.setCurrentIndex(2)
        self.range_combo.currentIndexChanged.connect(self._update_unit_dps_chart)
        controls.addWidget(self.range_combo)

        controls.addStretch()
        chart_layout.addLayout(controls)

        self.unit_dps_chart_widget = UnitDPSChartWidget(self.dm)
        chart_layout.addWidget(self.unit_dps_chart_widget)

        section = CollapsibleSectionWidget(tr("对当前目标的 DPS 随距离变化"), chart_container)
        section.set_expanded(False)
        self._dossier_pages["armament"].addWidget(section)
        self._update_unit_dps_chart()

    def _update_unit_dps_chart(self):
        if not hasattr(self, 'unit_dps_chart_widget') or self.unit_dps_chart_widget is None:
            return
        max_range_val = self.range_combo.currentData() if hasattr(self, 'range_combo') else 0
        weapon_pairs = self.dm.get_unit_weapons_and_ammo(
            self.current_effective_unit_id, self.current_selected_options)
        self.unit_dps_chart_widget.set_data(weapon_pairs)
        self.unit_dps_chart_widget.set_max_range_override(max_range_val)

    def _add_anti_tank_armor_chart_section(self):
        weapon_groups = self._get_anti_tank_weapon_groups()
        if not weapon_groups:
            return
        chart_container = QWidget()
        chart_layout = QVBoxLayout(chart_container)
        chart_layout.setContentsMargins(0, 0, 0, 0)
        chart_layout.setSpacing(6)

        controls = QHBoxLayout()
        controls.addWidget(QLabel(tr("计算距离:")))
        self.anti_tank_dist_combo = QComboBox()
        for val in [100, 200, 300, 500, 750, 1000]:
            self.anti_tank_dist_combo.addItem(f"{val}m", val)
        self.anti_tank_dist_combo.setCurrentIndex(3)
        self.anti_tank_dist_combo.currentIndexChanged.connect(self._update_anti_tank_armor_chart)
        controls.addWidget(self.anti_tank_dist_combo)
        controls.addSpacing(15)
        controls.addWidget(QLabel(tr("最大装甲厚度:")))
        self.anti_tank_max_armor_combo = QComboBox()
        self.anti_tank_max_armor_combo.setEditable(True)
        for val in [100, 150, 200, 300, 500, 800]:
            self.anti_tank_max_armor_combo.addItem(f"{val}mm", val)
        self.anti_tank_max_armor_combo.setCurrentIndex(2)
        self.anti_tank_max_armor_combo.currentTextChanged.connect(self._update_anti_tank_armor_chart)
        controls.addWidget(self.anti_tank_max_armor_combo)
        controls.addStretch()
        chart_layout.addLayout(controls)

        self.anti_tank_armor_chart = ArmorDamageChartWidget(self.dm)
        max_armor_val = parse_armor(self.anti_tank_max_armor_combo.currentText(), 200.0)
        self.anti_tank_armor_chart.set_data(weapon_groups, 500, max_armor_val)
        chart_layout.addWidget(self.anti_tank_armor_chart)

        section = CollapsibleSectionWidget(tr("反坦克武器随装甲厚度伤害折线图"), chart_container)
        section.set_expanded(False)
        self._dossier_pages["armament"].addWidget(section)

    def _update_anti_tank_armor_chart(self):
        if not hasattr(self, 'anti_tank_armor_chart') or self.anti_tank_armor_chart is None:
            return
        dist_val = self.anti_tank_dist_combo.currentData()
        if dist_val is None:
            dist_val = 500
        max_armor_val = parse_armor(self.anti_tank_max_armor_combo.currentText(), 200.0)
        weapon_groups = self._get_anti_tank_weapon_groups()
        self.anti_tank_armor_chart.set_data(weapon_groups, dist_val, max_armor_val)

    def _get_anti_tank_weapon_groups(self):
        weapon_pairs = self.dm.get_unit_weapons_and_ammo_all(
            self.current_effective_unit_id, self.current_selected_options)
        AT_WEAPON_TYPES = {62, 63, 80, 81, 89}
        groups = []
        seen = set()
        for pair in weapon_pairs:
            weapon = pair["weapon"]
            ammo = pair.get("ammo")
            if not ammo:
                continue
            w_type = weapon.get("Type")
            if w_type not in AT_WEAPON_TYPES:
                continue
            w_id = weapon.get("Id")
            a_id = ammo.get("Id")
            key = (w_id, a_id)
            if key in seen:
                continue
            seen.add(key)
            w_name = weapon.get("Name") or f"Weapon ID:{w_id}"
            a_name = ammo.get("Name") or f"Ammo ID:{a_id}"
            label = f"{w_name} / {a_name}"
            artwork = (('weapon', weapon), ('ammo', ammo)) if weapon and weapon.get('HUDIcon') else (('ammo', ammo),)
            groups.append({"name": label, "pairs": [pair], "artwork": artwork})
        return groups

    def _add_ammo_performance_chart_section(self):
        chart_container = QWidget()
        self.ammo_perf_chart_layout = QVBoxLayout(chart_container)
        self.ammo_perf_chart_layout.setContentsMargins(0, 0, 0, 0)
        self.ammo_perf_chart_layout.setSpacing(8)

        parameters = QWidget()
        parameter_layout = QVBoxLayout(parameters)
        parameter_layout.setContentsMargins(0, 0, 0, 0)
        calculation = ChartParameterGroup('calculation')
        display = ChartParameterGroup('display')
        parameter_layout.addWidget(calculation)
        parameter_layout.addWidget(display)
        armor_layout = calculation.flow
        armor_layout.addWidget(QLabel(tr("抗穿装甲 (动能弹):")))
        self.perf_armor_combo = QComboBox()
        self.perf_armor_combo.setEditable(True)
        for val in [6, 8, 10, 12, 16, 20, 30, 50, 100]:
            self.perf_armor_combo.addItem(f"{val}mm", val)
        self.perf_armor_combo.setCurrentIndex(2)
        self.perf_armor_combo.currentTextChanged.connect(lambda: self._update_ammo_perf_chart(calculation))
        armor_layout.addWidget(self.perf_armor_combo)

        armor_layout.addWidget(QLabel(tr("抗破装甲 (化学能弹):")))
        self.perf_chemical_armor_combo = QComboBox()
        self.perf_chemical_armor_combo.setEditable(True)
        for val in [6, 8, 10, 12, 16, 20, 30, 50, 100]:
            self.perf_chemical_armor_combo.addItem(f"{val}mm", val)
        self.perf_chemical_armor_combo.setCurrentIndex(2)
        self.perf_chemical_armor_combo.currentTextChanged.connect(lambda: self._update_ammo_perf_chart(calculation))
        armor_layout.addWidget(self.perf_chemical_armor_combo)

        # 纵轴显示切换：伤害倍率（百分比）或具体伤害数值。
        display.flow.addWidget(QLabel(tr("纵轴显示:")))
        self.perf_display_mode_combo = QComboBox()
        self.perf_display_mode_combo.addItem(tr("伤害倍率 (%)"), "percent")
        self.perf_display_mode_combo.addItem(tr("伤害数值"), "damage")
        self.perf_display_mode_combo.currentIndexChanged.connect(lambda: self._update_ammo_perf_chart(display))
        display.flow.addWidget(self.perf_display_mode_combo)

        self.ammo_perf_chart_layout.addWidget(parameters)

        self._update_ammo_perf_chart()
        section = CollapsibleSectionWidget(tr("弹药性能随距离变化 (按武器分组)"), chart_container)
        section.set_expanded(False)
        self._dossier_pages["armament"].addWidget(section)

    def _update_ammo_perf_chart(self, parameter_group=None):
        if not hasattr(self, 'ammo_perf_chart_layout') or self.ammo_perf_chart_layout is None:
            return
        try:
            _ = self.ammo_perf_chart_layout.count()
        except RuntimeError:
            return

        while self.ammo_perf_chart_layout.count() > 1:
            item = self.ammo_perf_chart_layout.takeAt(1)
            widget = item.widget()
            if widget:
                widget.setParent(None)
                widget.deleteLater()

        kinetic_armor = parse_armor(self.perf_armor_combo.currentText())
        chemical_armor = parse_armor(self.perf_chemical_armor_combo.currentText())
        display_mode = "percent"
        if hasattr(self, 'perf_display_mode_combo') and self.perf_display_mode_combo is not None:
            display_mode = self.perf_display_mode_combo.currentData() or "percent"
        weapon_pairs = self.dm.get_unit_weapons_and_ammo_all(
            self.current_effective_unit_id, self.current_selected_options)

        groups = {}
        for pair in weapon_pairs:
            w_id = pair["weapon"].get("Id")
            if w_id not in groups:
                groups[w_id] = {"weapon": pair["weapon"], "pairs": []}
            groups[w_id]["pairs"].append(pair)

        for w_id, group in groups.items():
            weapon = group["weapon"]
            weapon_name = weapon.get("Name") or f"Weapon ID:{w_id}"
            weapon_label = ClickableLabel(weapon.get('HUDName') or weapon_name)
            weapon_label.setToolTip(self._relation_summary(weapon))
            weapon_label.clicked.connect(lambda w_id=w_id: self.request_navigate.emit("Weapons", w_id))
            weapon_label.setStyleSheet('')
            weapon_label.setProperty('orbit', 'recordLink')
            self.ammo_perf_chart_layout.addWidget(weapon_label)
            chart = UnitAmmoPerformanceChartWidget(self.dm)
            chart.set_display_mode(display_mode)
            chart.set_data(group["pairs"], kinetic_armor, chemical_armor)
            self.ammo_perf_chart_layout.addWidget(ChartReadoutHost(chart))
            if parameter_group is not None:
                chart._exploration.parameter_changed(parameter_group.kind)
        if parameter_group is not None:
            parameter_group.notify_changed()
