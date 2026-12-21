from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QPainter, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDoubleSpinBox, QGridLayout, QGroupBox, QHeaderView,
    QLabel, QLineEdit, QPushButton, QScrollArea, QSpinBox, QTableWidget, QTableWidgetItem,
    QVBoxLayout,
)
from badata.battle.combat_mechanics import missile_accuracy_parameters, missile_hit_chance
from badata.catalog.configuration import effective_aim_times, shooting_range
from badata.i18n import i18n
from badata.i18n.i18n import get_language, tr
from badata_ui.catalog.detail import BaseDetailView
from badata_ui.motion import FadeIn
from badata_ui.record_artwork import ArtworkIcons


class UnitConfiguration:
    """catalog / unit / configuration behavior for UnitDetailView."""

    def _configuration_readouts(self):
        fields = (*self._core_value_fields.values(), self._refund_field, self._resurrect_field)
        values = {edit.accessibleName(): (edit.text(), field) for field in fields
                  if (edit := field.findChild(QLineEdit)) is not None}
        values[tr("DPS")] = (self.dps_label.text(), self.dps_label)
        values[tr("费用")] = (str(self._displayed_config_cost), self._dossier_meta)
        return values

    def _switch_loadout(self, key, *, restore=False):
        self._ab_active = key
        choices = self._ab_original if restore else self._ab_choices[key]
        for combo, index in zip(self.option_combo_map, choices):
            blocked = combo.blockSignals(True)
            combo.setCurrentIndex(index)
            combo.blockSignals(blocked)
        self._update_option_details()

    def _restore_loadouts(self, loadouts):
        """Rebuild translated readings without writing temporary choices to the data manager."""
        original, choices, active = loadouts
        self._ab_original, self._ab_choices = original, choices
        inactive = 'B' if active == 'A' else 'A'
        temporary = self._temporary_loadout
        self._temporary_loadout = True
        try:
            self._switch_loadout(active, restore=True)
            self._ab_baseline = self._loadout_values()
            self._switch_loadout(inactive)
            self._ab_readings[inactive] = self._loadout_values()
            self._ab_buttons[active].setChecked(True)
            self._switch_loadout(active)
        finally:
            self._temporary_loadout = temporary

    def _loadout_values(self, current=None):
        fields = self._configuration_readouts() if current is None else current
        return {name: value or '—' for name, (value, _) in fields.items()}

    def _refresh_loadout_summary(self, current=None):
        self._ab_choices[self._ab_active] = tuple(combo.currentIndex() for combo in self.option_combo_map)
        self._ab_readings[self._ab_active] = self._loadout_values(current)
        en = get_language() == 'en'
        lines = ['Original  ·  A  ·  B' if en else '原配置  ·  A  ·  B']
        for combo, original, a, b in zip(self.option_combo_map, self._ab_original,
                                         self._ab_choices['A'], self._ab_choices['B']):
            if a != b or a != original:
                choices = '  |  '.join(combo.itemText(i) for i in (original, a, b))
                lines.append(f'{combo.accessibleName()}   {choices}')
        for name, original in self._ab_baseline.items():
            a, b = (self._ab_readings[key].get(name, '—') for key in ('A', 'B'))
            if a != b or a != original:
                lines.append(f'{name}   {original}  |  {a}  |  {b}')
        if len(lines) == 1:
            lines.append('Edit A or B to compare readings.' if en else '切换 A 或 B 后修改配装，即可比较读数。')
        self._ab_summary.setText('\n'.join(lines))
        original = [options[index - 1] for options, index in zip(self.option_combo_map.values(), self._ab_original)
                    if index > 0]
        self._loadout_delta.refresh(self.dm, self.current_unit_id, original, self.current_selected_options)

    def _update_option_details(self):
        previous = None if self._initializing else self._configuration_readouts()
        selected_options = []
        for combo, options in self.option_combo_map.items():
            idx = combo.currentIndex()
            if idx > 0:
                selected_options.append(options[idx - 1])

        self.current_selected_options = selected_options
        if getattr(self, 'refresh_analysis', None):
            self.refresh_analysis()
        if not self._temporary_loadout:
            self.dm.set_unit_option_state(self.current_unit_id, selected_options)

        self._clear_layout(self.option_detail_layout)
        for opt in selected_options:
            self._add_option_card(opt, self.option_detail_layout)

        self._update_selected_squad_members()
        self._update_equipment_sections()
        self._update_config_stats_display()

        while self._config_links_flow.count():
            self._config_links_flow.takeAt(0).widget().deleteLater()
        self._config_links.hide()
        if previous is not None:
            current = self._configuration_readouts()
            changes = []
            for name, (value, _) in previous.items():
                result, field = current[name]
                if result == value:
                    continue
                changes.append(f"{name}: {value or '—'} → {result or '—'}")
                jump = QPushButton(tr('查看字段：{name}').format(name=name), self._config_links)
                jump.clicked.connect(lambda checked=False, field=field: self._locate_config_field(field))
                self._config_links_flow.addWidget(jump)
            heading = tr("本次配置：{count} 项读数变化").format(count=len(changes))
            self._config_changes.setText("\n".join([heading, *changes]) if changes
                                         else tr("当前显示的读数未变化。"))
            self._config_changes.show()
            self._config_links.setVisible(bool(changes))
            self._config_feedback.start()
            self._update_unit_dps_chart()
            self._update_anti_tank_armor_chart()
            self._update_ammo_perf_chart()
            if self.option_combo_map:
                self._refresh_loadout_summary(current)
            self.config_changed.emit()

    def _locate_config_field(self, field):
        scroll = None
        for index in range(self.dossier_tabs.count()):
            page = self.dossier_tabs.widget(index)
            if page is field or page.isAncestorOf(field):
                self.dossier_tabs.setCurrentIndex(index)
                ancestor = field.parentWidget()
                while ancestor is not None and ancestor is not self:
                    if isinstance(ancestor, QScrollArea):
                        scroll = ancestor
                        break
                    ancestor = ancestor.parentWidget()
                break
        if scroll is not None:
            viewport = scroll.viewport()
            if not viewport.rect().contains(field.rect().translated(field.mapTo(viewport, field.rect().topLeft()))):
                scroll.ensureWidgetVisible(field, 12, 12)
        fade = getattr(field, '_config_fade', None)
        if fade is None:
            fade = field._config_fade = FadeIn(field)
        fade.start()

    def _update_equipment_sections(self):
        effective = self.dm.get_effective_unit(self.current_unit_id, self.current_selected_options)
        self._summary_panel.refresh(effective)
        self._model_comparison.invalidate()
        self._peer_bars.refresh(self.profiles, self.current_unit_id, self.current_selected_options)
        self._loadout_peers.refresh(self.profiles, self.current_unit_id, self.current_selected_options)
        self._refresh_loadout_links()
        if self._armament_loaded:
            self._update_weapon_turret_section(self.current_effective_unit_id)
        self._update_armor_section()
        self._update_mobility_section()
        self._update_sensor_section()
        self._update_ability_section()
        self._update_dps_display()

    def _update_config_stats_display(self):
        """配置变化后刷新核心属性里的费用与时间修正。"""
        if self.current_unit_id is None:
            return
        effective = self.dm.get_effective_unit(self.current_unit_id, self.current_selected_options)
        for key, field in self._core_value_fields.items():
            value = effective.get(key, True if key == "DisplayInArmory" else "")
            if isinstance(value, bool):
                value = tr("是") if value else tr("否")
            edit = field.findChild(QLineEdit)
            edit.setText(str(tr("未提供") if value in (None, "") else value))
            edit.setAlignment((Qt.AlignRight if type(value) in (int, float) else Qt.AlignLeft) | Qt.AlignVCenter)
            field.setToolTip(effective["__field_sources"].get(key, f"Units[{effective.get('Id')}].{key}"))
        cost, refund, resurrect = self.dm.compute_unit_config_stats(
            self.current_unit_id, self.current_selected_options)
        self._update_dossier_header(effective, cost)
        self._refund_field.findChild(QLineEdit).setText(str(refund))
        from badata.battle.respawn_mechanics import DISABLED, death_cooldown
        seconds = death_cooldown(self.dm, effective, self.current_selected_options, cost, refund, resurrect)
        if seconds == DISABLED:
            text = tr("阵亡后不恢复名额")
        elif seconds is None:
            text = tr("阵亡冷却数据不足")
        else:
            minutes, remainder = divmod(round(seconds, 1), 60)
            text = tr("{minutes} 分 {seconds:g} 秒").format(minutes=int(minutes), seconds=remainder)
        self._resurrect_field.findChild(QLineEdit).setText(text)
        self._resurrect_field.setToolTip(tr("按当前档案和配装计算。到期恢复一个可购买名额，不会自动部署。"))
        self._recovery_panel.set_loadout(effective, self.current_selected_options, cost, refund)
        self._update_common_parameters()
        self._update_condition_parameters()

    def _update_common_parameters(self):
        """Render type-wide rules inside the core card for the effective unit."""
        from badata.data.unit_common_configs import FIELD_LABELS
        if not hasattr(self, "_common_parameters_layout"):
            return
        self._clear_layout(self._common_parameters_layout)
        unit = self.dm.id_maps.get("Units", {}).get(self.current_effective_unit_id, self._common_unit)
        groups = self.dm.get_unit_common_parameters(unit, self.current_selected_options)
        for class_name, fields, source in groups:
            group = QGroupBox(class_name)
            layout = QVBoxLayout(group)
            heading = QLabel(tr("类型通用参数"))
            heading.setWordWrap(True)
            layout.addWidget(heading)
            rows = []
            origin = f"{source['profile']} / {source['asset']} / {source['path_id']}"
            group.setToolTip(f"{tr('配置来源: ')}{origin}")
            for key, value in fields.items():
                if get_language() == "en" and key in ("HighAltitude", "LowAltitude"):
                    label = "Common high altitude baseline (m)" if key == "HighAltitude" else "Common low altitude baseline (m)"
                else:
                    label = i18n.prettify_key(key) if get_language() == "en" else FIELD_LABELS.get(key, key)
                if key == "SprintSpeed":
                    label = tr("小队冲刺速度") if class_name == "GameConfig" else tr("单兵冲刺速度")
                rows.append((key, label, value))
            table, values = self._parameter_table(rows)
            for key, field in values.items():
                note = source.get("field_notes", {}).get(key, f"{class_name}.{key}")
                field.setToolTip(f"{note}\n{tr('配置来源: ')}{origin}")
            layout.addWidget(table)
            self._common_parameters_layout.addWidget(group)
        if not groups and self.dm.unit_common_config_error and unit.get("Type") in (2, 4, 8, 16):
            label = QLabel(tr("通用参数未能解析: ") + self.dm.unit_common_config_error)
            label.setWordWrap(True)
            self._common_parameters_layout.addWidget(label)
        self._common_parameters_container.setVisible(self._common_parameters_layout.count() > 0)

    def _update_condition_parameters(self):
        """Explicit scenario values; never silently overwrite normal parameters."""
        old = getattr(self, "_condition_group", None)
        if old is not None:
            try:
                self._common_parameters_layout.removeWidget(old)
                old.setParent(None)
                old.deleteLater()
            except RuntimeError:
                pass
        group = QGroupBox(tr("条件状态参数"))
        self._condition_group = group
        outer = QVBoxLayout(group)
        controls = QVBoxLayout()
        outer.addLayout(controls)
        unit = self.dm.get_effective_unit(self.current_unit_id, self.current_selected_options)
        self._condition_state = getattr(self, "_condition_state", {})
        radar = self.dm.get_unit_radar(unit, self.current_selected_options)
        checks = {}
        for key, text, enabled in (("radar_on", "雷达开启", bool(radar)),
                                   ("low_altitude", "直升机低空", unit.get("Type") == 8),
                                   ("forest", "森林中", unit.get("Type") in (2, 4))):
            check = QCheckBox(tr(text))
            check.setEnabled(enabled)
            check.setChecked(bool(self._condition_state.get(key)) and enabled)
            controls.addWidget(check)
            checks[key] = check
        combo = QComboBox()
        combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        combo.setMinimumContentsLength(12)
        pairs = self.dm.get_unit_weapons_and_ammo_all(unit.get("Id"), self.current_selected_options)
        unique = {}
        for pair in pairs:
            if pair.get("weapon") and pair.get("ammo"):
                unique[(pair["weapon"]["Id"], pair["ammo"]["Id"])] = pair
        combo.setIconSize(QSize(74, 20))
        icons = ArtworkIcons(combo)
        for index, (key, pair) in enumerate(unique.items()):
            combo.addItem(f"{pair['weapon'].get('Name')} / {pair['ammo'].get('Name')}", key)
            UnitConfiguration._request_condition_icons(icons, combo, index, pair)
        outer.addWidget(combo)
        missile_group = QGroupBox(tr("导弹命中情景"))
        missile_grid = QGridLayout(missile_group)
        missile_inputs = {}
        for index, (key, text) in enumerate((("ecm", "目标 ECM 倍率"), ("decoy_effect", "目标诱饵倍率"),
                                              ("active_decoys", "生效诱饵数"), ("stress", "射手压力倍率"))):
            control = QSpinBox() if key == "active_decoys" else QDoubleSpinBox()
            control.setRange(0, 100 if key == "active_decoys" else 10)
            if key != "active_decoys":
                control.setDecimals(3)
                control.setSingleStep(0.05)
                control.setValue(1.0)
            label = QLabel(tr(text))
            label.setWordWrap(True)
            missile_grid.addWidget(label, index, 0)
            missile_grid.addWidget(control, index, 1)
            missile_inputs[key] = control
        missile_group.setToolTip(tr("输入目标和射手的生效倍率；诱饵数填本次判定实际计入的数量，不是携带量。"))
        outer.addWidget(missile_group)
        table = QTableWidget(0, 2)
        table.setHorizontalHeaderLabels([tr("参数"), tr("数据")])
        table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.setMinimumHeight(260)
        outer.addWidget(table)

        def refresh():
            state = {key: check.isChecked() and check.isEnabled() for key, check in checks.items()}
            self._condition_state.update(state)
            values = self.dm.get_unit_condition_values(unit, self.current_selected_options, **state)
            rows = [(tr("地面视野"), values["OpticsGround"]),
                    (tr("低空视野"), values["OpticsLowAltitude"]),
                    (tr("高空视野"), values["OpticsHighAltitude"]),
                    (tr("当前状态越野速度"), values["MaxCrossCountrySpeed"]),
                    (tr("当前状态加速度"), values["Acceleration"])]
            pair = unique.get(combo.currentData())
            accuracy = missile_accuracy_parameters(pair["ammo"]) if pair else None
            missile_group.setVisible(accuracy is not None)
            if pair:
                weapon, ammo = pair["weapon"], pair["ammo"]
                if accuracy is not None:
                    scenario = {key: control.value() for key, control in missile_inputs.items()}
                    chance = missile_hit_chance(*accuracy, **scenario)
                    rows.extend(((tr("导弹基础命中参数"), f"{accuracy[0]:.1%}"),
                                 (tr("导弹抗诱饵参数"), f"{accuracy[1]:.1%}"),
                                 (tr("导弹单次判定通过率"), f"{min(1.0, max(0.0, chance)):.1%}")))
                aim_min, aim_max = effective_aim_times(weapon, ammo)
                rows.extend(((tr("当前弹药最小瞄准时间"), aim_min), (tr("当前弹药最大瞄准时间"), aim_max)))
                active_radar = radar if state["radar_on"] else None
                settings = self.dm.unit_common_configs.get("BattleSystemSettings", {}).get("fields", {})
                for altitude, label in (("ground", "地面"), ("low", "低空"), ("high", "高空")):
                    rows.append((tr(label) + " / " + tr("射程"), shooting_range(ammo, altitude, active_radar)))
                    for projectile, title in (("sead", "反辐射弹体目标射程"), ("other", "其他弹体目标射程")):
                        rows.append((tr(label) + " / " + tr(title),
                                     shooting_range(ammo, altitude, active_radar, projectile, settings)))
            for ability in self.dm.get_unit_abilities(unit, self.current_selected_options):
                for key in ("ECMAccuracyMultiplier", "DecoyAccuracyMultiplier"):
                    if ability.get(key):
                        rows.append((f"{ability.get('Name')} / {BaseDetailView._translate_key(key)}", ability[key]))
            table.setRowCount(len(rows))
            for row, (label, value) in enumerate(rows):
                table.setItem(row, 0, QTableWidgetItem(label))
                table.setItem(row, 1, QTableWidgetItem("—" if value is None else
                              f"{value:.6g}" if isinstance(value, float) else str(value)))
        for check in checks.values():
            check.toggled.connect(refresh)
        combo.currentIndexChanged.connect(refresh)
        for control in missile_inputs.values():
            control.valueChanged.connect(refresh)
        refresh()
        note = QLabel(tr("条件值不改变基础参数。射程不代表目标可攻击；仍受目标掩码、引导和拦截条件限制。ECM/诱饵数值仅在相应效果生效时使用，不代表最终命中率。"))
        missile_note = QLabel(tr("单次判定通过率不是最终命中率：不模拟再次判定、脱锁或拦截，也不计入常规 DPS。"))
        missile_note.setWordWrap(True)
        missile_grid.addWidget(missile_note, 4, 0, 1, 2)
        note.setWordWrap(True)
        outer.addWidget(note)
        self._common_parameters_layout.addWidget(group)
        self._common_parameters_container.setVisible(True)

    @staticmethod
    def _request_condition_icons(icons, combo, index, pair):
        from PySide6.QtGui import QIcon

        received = {}

        def apply(kind, icon):
            received[kind] = icon
            if len(received) < 2:
                return
            scale = combo.devicePixelRatioF()
            images = [received[key].pixmap(QSize(35, 20), scale) for key in ('weapon', 'ammo')
                      if not received[key].isNull()]
            if not images:
                return
            if len(images) == 1:
                combo.setItemIcon(index, QIcon(images[0]))
                return
            left, right = images
            gap = round(4 * scale)
            pixmap = QPixmap(left.width() + gap + right.width(), max(left.height(), right.height()))
            pixmap.fill(Qt.transparent)
            painter = QPainter(pixmap)
            for x, image in ((0, left), (left.width() + gap, right)):
                image.setDevicePixelRatio(1)
                painter.drawPixmap(x, (pixmap.height() - image.height()) // 2, image)
            painter.end()
            pixmap.setDevicePixelRatio(scale)
            combo.setItemIcon(index, QIcon(pixmap))

        for kind in ('weapon', 'ammo'):
            icons.request(kind, pair[kind], lambda icon, kind=kind: apply(kind, icon), size=(35, 20))

    def _update_selected_squad_members(self):
        replace_unit_id = 0
        for combo, options in self.option_combo_map.items():
            idx = combo.currentIndex()
            if idx <= 0:
                continue
            opt = options[idx - 1]
            if opt:
                rid, _ = self.dm.get_option_unit_replacement(opt)
                if rid > 0:
                    replace_unit_id = rid
                    break

        if replace_unit_id > 0:
            self.current_effective_unit_id = replace_unit_id
            self._update_squad_members(replace_unit_id)
        else:
            self.current_effective_unit_id = self.current_unit_id
            self._update_squad_members(self.current_unit_id)
