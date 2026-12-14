from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (
    QCheckBox, QFrame, QGroupBox, QHBoxLayout, QLabel, QScrollArea, QSizePolicy, QVBoxLayout,
    QWidget,
)
from badata.i18n.i18n import tr
from badata_ui.charts.damage import ArmorDamageChartWidget
from badata_ui.charts.performance import UnitAmmoPerformanceChartWidget
from badata_ui.charts.readout import ChartReadoutHost
from badata_ui.comparison.artwork import _COMPARE_THUMBNAIL_SIZE, _add_compare_artwork
from badata_ui.record_artwork import ArtworkIcons


class AmmoPerfChartPanel(QWidget):
    """单张弹药性能图 + 按单位分列的武器/弹药选择器 + 显示模式切换"""

    def __init__(self, dm, unit_weapon_groups, kinetic_armor=10.0, chemical_armor=10.0, parent=None):
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self.dm = dm
        self.unit_weapon_groups = unit_weapon_groups
        self.kinetic_armor = kinetic_armor
        self.chemical_armor = chemical_armor
        self.chart = None
        self.weapon_checkboxes = []   # (checkbox, ammo_container, pair_by_ammo, ammo_checks)

        layout = QVBoxLayout(self)

        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        # ---------- 选择区域 QGroupBox ----------
        group_box = QGroupBox(tr("选择武器与弹药"))
        group_box.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        group_box.setMinimumHeight(180)

        gb_layout = QVBoxLayout(group_box)
        gb_layout.setSpacing(4)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        scroll.setFrameShape(QFrame.NoFrame)

        scroll_widget = QWidget()
        scroll_layout = QHBoxLayout(scroll_widget)
        scroll_layout.setSpacing(8)
        scroll_layout.setContentsMargins(8, 8, 8, 8)
        scroll_layout.setAlignment(Qt.AlignTop | Qt.AlignLeft)

        for unit_group in unit_weapon_groups:
            unit = unit_group["unit"]
            unit_name = unit.get("Name") or unit.get("HUDName") or f"ID:{unit.get('Id')}"
            weapon_groups = unit_group["weapon_groups"]

            unit_column = QWidget()
            unit_column.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
            unit_col_layout = QVBoxLayout(unit_column)
            unit_col_layout.setContentsMargins(0, 0, 0, 0)
            unit_col_layout.setSpacing(2)

            unit_label = QLabel(f"{unit_name}")
            unit_label.setStyleSheet("color: #00ffff; font-weight: bold; font-size: 13px;")
            unit_heading = QHBoxLayout()
            kind, artwork_record = unit_group['heading_artwork']
            _add_compare_artwork(unit_heading, kind, artwork_record)
            unit_heading.addWidget(unit_label, 1)
            unit_col_layout.addLayout(unit_heading)

            for wg in weapon_groups:
                weapon = wg["weapon"]
                w_id = weapon.get("Id")
                w_name = weapon.get("Name") or f"Weapon ID:{w_id}"

                w_frame = QFrame()
                w_frame.setStyleSheet(
                    "QFrame { background-color: #0A0F12; border: 1px solid #2a2a2a; border-radius: 4px; margin: 2px; }")
                w_layout = QVBoxLayout(w_frame)
                w_layout.setContentsMargins(6, 4, 6, 4)
                w_layout.setSpacing(2)

                # 武器复选框行
                w_row = QHBoxLayout()
                checkbox = QCheckBox(w_name)
                checkbox.setIconSize(QSize(*_COMPARE_THUMBNAIL_SIZE))
                kind, record = wg.get('artwork', ('weapon', weapon))
                ArtworkIcons(checkbox).request(kind, record, checkbox.setIcon, size=_COMPARE_THUMBNAIL_SIZE)
                checkbox.setStyleSheet("QCheckBox { color: #ffffff; font-weight: bold; font-size: 11px; }")
                checkbox.setChecked(False)
                checkbox.toggled.connect(self._on_weapon_toggled)
                w_row.addWidget(checkbox)

                ammo_count = len([p for p in wg["pairs"] if p.get("ammo")])
                count_lbl = QLabel(f"({ammo_count}{tr(' 弹药)')}")
                count_lbl.setStyleSheet("color: #888888; font-size: 10px;")
                w_row.addWidget(count_lbl)
                w_row.addStretch()
                w_layout.addLayout(w_row)

                # 弹药列表容器（无滚动条，逐行完整显示）
                ammo_container = QWidget()
                ammo_container.setVisible(False)
                ammo_layout = QVBoxLayout(ammo_container)
                ammo_layout.setContentsMargins(12, 2, 2, 2)
                ammo_layout.setSpacing(0)

                pair_by_ammo = {}
                ammo_checks = []  # list of (ammo_id, QCheckBox)
                for pair in wg["pairs"]:
                    ammo = pair.get("ammo")
                    if not ammo:
                        continue
                    a_id = ammo.get("Id")
                    if a_id in pair_by_ammo:
                        continue
                    pair_by_ammo[a_id] = pair

                    ammo_check = QCheckBox(ammo.get("Name") or f"ID:{a_id}")
                    ammo_check.setIconSize(QSize(*_COMPARE_THUMBNAIL_SIZE))
                    ArtworkIcons(ammo_check).request('ammo', ammo, ammo_check.setIcon, size=_COMPARE_THUMBNAIL_SIZE)
                    ammo_check.setStyleSheet("QCheckBox { color: #aabbcc; font-size: 10px; margin-left: 4px; }")
                    ammo_check.setChecked(True)
                    ammo_check.toggled.connect(self._update_chart)
                    ammo_layout.addWidget(ammo_check)
                    ammo_checks.append((a_id, ammo_check))

                w_layout.addWidget(ammo_container)
                unit_col_layout.addWidget(w_frame)

                self.weapon_checkboxes.append((checkbox, ammo_container, pair_by_ammo, ammo_checks))

            scroll_layout.addWidget(unit_column)

        scroll_layout.addStretch()
        scroll_widget.setLayout(scroll_layout)
        scroll.setWidget(scroll_widget)
        gb_layout.addWidget(scroll)
        layout.addWidget(group_box)

        # ---------- 显示模式复选框 ----------
        mode_layout = QHBoxLayout()
        self.damage_mode_checkbox = QCheckBox(tr("显示具体伤害值（取消勾选则显示百分比）"))
        self.damage_mode_checkbox.setStyleSheet("QCheckBox { color: #ffffff; font-size: 11px; }")
        self.damage_mode_checkbox.stateChanged.connect(self._on_damage_mode_changed)
        mode_layout.addWidget(self.damage_mode_checkbox)
        mode_layout.addStretch()
        layout.addLayout(mode_layout)

        # ---------- 创建图表 ----------
        self.chart = UnitAmmoPerformanceChartWidget(dm)
        self.chart.set_data([], self.kinetic_armor, self.chemical_armor)
        layout.addWidget(ChartReadoutHost(self.chart))

        # 默认全部选中武器并显示弹药列表
        for checkbox, ammo_container, _, _ in self.weapon_checkboxes:
            checkbox.setChecked(True)
            ammo_container.setVisible(True)

        self._update_chart()

    def _on_weapon_toggled(self, _checked=None):
        sender = self.sender()
        if sender is not None:
            for checkbox, ammo_container, _, _ in self.weapon_checkboxes:
                if checkbox == sender:
                    ammo_container.setVisible(checkbox.isChecked())
                    break
        self._update_chart()

    def _get_selected_pairs(self):
        pairs = []
        for checkbox, _, pair_by_ammo, ammo_checks in self.weapon_checkboxes:
            if not checkbox.isChecked():
                continue
            for ammo_id, ammo_check in ammo_checks:
                if ammo_check.isChecked():
                    if ammo_id in pair_by_ammo:
                        pairs.append(pair_by_ammo[ammo_id])
        return pairs

    def _on_damage_mode_changed(self, state):
        if self.chart is None:
            return
        self._update_chart()  # 调用完整更新，包含 set_data 和 set_display_mode

    def _update_chart(self):
        if self.chart is None:
            return
        # 同步显示模式
        mode = "damage" if self.damage_mode_checkbox.isChecked() else "percent"
        self.chart.set_display_mode(mode)
        pairs = self._get_selected_pairs()
        self.chart.set_data(pairs, self.kinetic_armor, self.chemical_armor)

    def update_with_armor(self, kinetic, chemical):
        self.kinetic_armor = kinetic
        self.chemical_armor = chemical
        self._update_chart()


class ArmorDamageChartPanel(QWidget):
    """伤害随装甲厚度或距离变化图 + 武器/弹药选择器（外部控制距离/最大装甲/抗穿抗破）
    x_axis="armor" 时横轴为装甲厚度；x_axis="distance" 时横轴为距离，用抗穿/抗破作为目标防护。
    """
    def __init__(self, dm, unit_weapon_groups, distance=500, max_armor=200, x_axis="armor",
                 kinetic_armor=10.0, chemical_armor=10.0, parent=None,
                 max_kinetic_armor=None, max_chemical_armor=None):
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self.dm = dm
        self.unit_weapon_groups = unit_weapon_groups
        self.distance = distance
        self.max_kinetic_armor = float(max_armor if max_kinetic_armor is None else max_kinetic_armor)
        self.max_chemical_armor = float(max_armor if max_chemical_armor is None else max_chemical_armor)
        self.max_armor = self.max_kinetic_armor
        self.x_axis = x_axis
        self.kinetic_armor = kinetic_armor
        self.chemical_armor = chemical_armor
        self.chart = None
        self.weapon_checkboxes = []

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        # ---------- 选择区域 QGroupBox ----------
        group_box = QGroupBox(tr("选择武器与弹药"))
        group_box.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        group_box.setMinimumHeight(180)
        gb_layout = QVBoxLayout(group_box)
        gb_layout.setSpacing(4)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        scroll.setFrameShape(QFrame.NoFrame)

        scroll_widget = QWidget()
        scroll_layout = QHBoxLayout(scroll_widget)
        scroll_layout.setSpacing(8)
        scroll_layout.setContentsMargins(8, 8, 8, 8)
        scroll_layout.setAlignment(Qt.AlignTop | Qt.AlignLeft)

        for unit_group in unit_weapon_groups:
            unit = unit_group["unit"]
            unit_name = unit.get("Name") or unit.get("HUDName") or f"ID:{unit.get('Id')}"
            weapon_groups = unit_group["weapon_groups"]

            unit_column = QWidget()
            unit_column.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
            unit_col_layout = QVBoxLayout(unit_column)
            unit_col_layout.setContentsMargins(0, 0, 0, 0)
            unit_col_layout.setSpacing(2)

            unit_label = QLabel(f"{unit_name}")
            unit_label.setStyleSheet("color: #00ffff; font-weight: bold; font-size: 13px;")
            unit_heading = QHBoxLayout()
            kind, artwork_record = unit_group['heading_artwork']
            _add_compare_artwork(unit_heading, kind, artwork_record)
            unit_heading.addWidget(unit_label, 1)
            unit_col_layout.addLayout(unit_heading)

            for wg in weapon_groups:
                weapon = wg["weapon"]
                w_id = weapon.get("Id")
                w_name = weapon.get("Name") or f"Weapon ID:{w_id}"

                w_frame = QFrame()
                w_frame.setStyleSheet(
                    "QFrame { background-color: #0A0F12; border: 1px solid #2a2a2a; border-radius: 4px; margin: 2px; }")
                w_layout = QVBoxLayout(w_frame)
                w_layout.setContentsMargins(6, 4, 6, 4)
                w_layout.setSpacing(2)

                w_row = QHBoxLayout()
                checkbox = QCheckBox(w_name)
                checkbox.setIconSize(QSize(*_COMPARE_THUMBNAIL_SIZE))
                kind, record = wg.get('artwork', ('weapon', weapon))
                ArtworkIcons(checkbox).request(kind, record, checkbox.setIcon, size=_COMPARE_THUMBNAIL_SIZE)
                checkbox.setStyleSheet("QCheckBox { color: #ffffff; font-weight: bold; font-size: 11px; }")
                checkbox.setChecked(False)
                checkbox.toggled.connect(self._on_weapon_toggled)
                w_row.addWidget(checkbox)

                ammo_count = len([p for p in wg["pairs"] if p.get("ammo")])
                count_lbl = QLabel(f"({ammo_count}{tr(' 弹药)')}")
                count_lbl.setStyleSheet("color: #888888; font-size: 10px;")
                w_row.addWidget(count_lbl)
                w_row.addStretch()
                w_layout.addLayout(w_row)

                ammo_container = QWidget()
                ammo_container.setVisible(False)
                ammo_layout = QVBoxLayout(ammo_container)
                ammo_layout.setContentsMargins(12, 2, 2, 2)
                ammo_layout.setSpacing(0)

                pair_by_ammo = {}
                ammo_checks = []
                for pair in wg["pairs"]:
                    ammo = pair.get("ammo")
                    if not ammo:
                        continue
                    a_id = ammo.get("Id")
                    if a_id in pair_by_ammo:
                        continue
                    pair_by_ammo[a_id] = pair

                    ammo_check = QCheckBox(ammo.get("Name") or f"ID:{a_id}")
                    ammo_check.setIconSize(QSize(*_COMPARE_THUMBNAIL_SIZE))
                    ArtworkIcons(ammo_check).request('ammo', ammo, ammo_check.setIcon, size=_COMPARE_THUMBNAIL_SIZE)
                    ammo_check.setStyleSheet("QCheckBox { color: #aabbcc; font-size: 10px; margin-left: 4px; }")
                    ammo_check.setChecked(True)
                    ammo_check.toggled.connect(self._update_chart)
                    ammo_layout.addWidget(ammo_check)
                    ammo_checks.append((a_id, ammo_check))

                w_layout.addWidget(ammo_container)
                unit_col_layout.addWidget(w_frame)

                self.weapon_checkboxes.append((checkbox, ammo_container, pair_by_ammo, ammo_checks))

            scroll_layout.addWidget(unit_column)

        scroll_layout.addStretch()
        scroll_widget.setLayout(scroll_layout)
        scroll.setWidget(scroll_widget)
        gb_layout.addWidget(scroll)
        layout.addWidget(group_box)

        # ---------- 创建图表 ----------
        self.chart = ArmorDamageChartWidget(
            dm, x_axis=self.x_axis,
            kinetic_armor=self.kinetic_armor, chemical_armor=self.chemical_armor)
        self.chart.set_data([], self.distance, self.max_kinetic_armor, self.max_chemical_armor)
        layout.addWidget(self.chart)

        # 默认全选武器
        for checkbox, ammo_container, _, _ in self.weapon_checkboxes:
            checkbox.setChecked(True)
            ammo_container.setVisible(True)

        self._update_chart()

    def set_params(self, distance, max_kinetic_armor, max_chemical_armor):
        """外部更新计算距离与抗穿/抗破装甲上限"""
        try:
            self.distance = float(distance)
        except (TypeError, ValueError):
            self.distance = 500.0
        try:
            self.max_kinetic_armor = float(max_kinetic_armor)
        except (TypeError, ValueError):
            self.max_kinetic_armor = 200.0
        try:
            self.max_chemical_armor = float(max_chemical_armor)
        except (TypeError, ValueError):
            self.max_chemical_armor = 200.0
        self.max_armor = self.max_kinetic_armor
        self._update_chart()

    def _on_weapon_toggled(self, _checked=None):
        sender = self.sender()
        if sender is not None:
            for checkbox, ammo_container, _, _ in self.weapon_checkboxes:
                if checkbox == sender:
                    ammo_container.setVisible(checkbox.isChecked())
                    break
        self._update_chart()

    def _get_selected_pairs(self):
        pairs = []
        for checkbox, _, pair_by_ammo, ammo_checks in self.weapon_checkboxes:
            if not checkbox.isChecked():
                continue
            for ammo_id, ammo_check in ammo_checks:
                if ammo_check.isChecked():
                    if ammo_id in pair_by_ammo:
                        pairs.append(pair_by_ammo[ammo_id])
        return pairs

    def _build_weapon_groups(self):
        groups = []
        for pair in self._get_selected_pairs():
            weapon = pair["weapon"]
            ammo = pair["ammo"]
            if ammo is None:
                continue
            if weapon:
                w_name = weapon.get("Name") or f"Weapon ID:{weapon.get('Id')}"
            else:
                w_name = ammo.get("Name") or f"Ammo ID:{ammo.get('Id')}"
            a_name = ammo.get("Name") or f"Ammo ID:{ammo.get('Id')}"
            label = f"{w_name} / {a_name}"
            artwork = (('weapon', weapon), ('ammo', ammo)) if weapon and weapon.get('HUDIcon') else (('ammo', ammo),)
            groups.append({"name": label, "pairs": [pair], "artwork": artwork})
        return groups

    def _update_chart(self):
        if self.chart is None:
            return
        groups = self._build_weapon_groups()
        self.chart.set_data(groups, self.distance, self.max_kinetic_armor, self.max_chemical_armor)

    def update_with_armor(self, kinetic, chemical):
        # 记录目标抗穿/抗破装甲；距离横轴模式下会用它计算 AP/HEAT 伤害。
        self.kinetic_armor = kinetic
        self.chemical_armor = chemical
        if self.chart is not None:
            self.chart.set_armor_values(kinetic, chemical)
