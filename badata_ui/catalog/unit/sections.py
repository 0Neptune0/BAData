import json
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QGridLayout, QGroupBox, QLabel, QVBoxLayout
from badata.battle.combat_mechanics import firing_cycle
from badata.battle.dps_mechanics import battle_armor_settings, dps_damage, dps_from_damage
from badata.i18n.i18n import tr
from badata_ui.catalog.presentation import _damage_source_text, _dps_steps
from badata_ui.common.widgets import ClickableLabel


class UnitSections:
    """catalog / unit / sections behavior for UnitDetailView."""

    def refresh_dps(self, *, blacklist_changed):
        self._update_dps_display()
        if blacklist_changed:
            self._update_weapon_turret_section(self.current_effective_unit_id)
            self._update_squad_members(self.current_effective_unit_id)
        else:
            for label in self.findChildren(QLabel, "UnitAmmoDps"):
                # Deferred deletion may leave old hidden widgets in the tree briefly.
                label.refresh_value(label)
        self._update_unit_dps_chart()

    def _update_dps_display(self):
        self._clear_layout(self.dps_breakdown_layout)
        weapon_pairs = self.dm.get_unit_weapons_and_ammo(self.current_effective_unit_id, self.current_selected_options)
        total_burst = total_sustained = 0.0
        groups = {}
        for pair in weapon_pairs:
            weapon = pair['weapon']
            groups.setdefault(weapon.get('Id', id(weapon)), []).append(pair)
        for group in groups.values():
            w_rec = group[0]['weapon']
            w_name = w_rec.get('Name') or f"Weapon ID:{w_rec.get('Id')}"
            frame = QFrame()
            frame.setObjectName('UnitDpsWeaponGroup')
            frame.setStyleSheet("QFrame#UnitDpsWeaponGroup { background-color: #0A0F12; border: 1px solid #2a2a2a; border-radius: 4px; padding: 4px; }")
            group_layout = QVBoxLayout(frame)
            group_layout.setContentsMargins(6, 2, 6, 2)
            title = QLabel(f"{w_name} ×{group[0].get('quantity', 1)}" if len(group) == 1 else w_name)
            title.setWordWrap(True)
            title.setStyleSheet("color: #E8E1D2; font-weight: bold;")
            group_layout.addWidget(self._record_name_widget(title, 'weapon', w_rec))
            for pair in group:
                burst, sustained = self._add_dps_source_row(group_layout, pair, show_quantity=len(group) > 1)
                total_burst += burst
                total_sustained += sustained
            self.dps_breakdown_layout.addWidget(frame)
        if not weapon_pairs:
            note = QLabel(tr("没有可计入 DPS 的武器与弹药。"))
            note.setWordWrap(True)
            self.dps_breakdown_layout.addWidget(note)
        self.dps_label.setText(tr("当前目标 DPS：爆发 {burst:.1f} · 持续 {sustained:.1f}").format(
            burst=total_burst, sustained=total_sustained))

    def _add_dps_source_row(self, group_layout, pair, *, show_quantity):
        w_rec = pair['weapon']
        ammo_rec = pair['ammo']
        source = pair.get('source', '')
        qty = pair.get('quantity', 1)
        steps = None
        if ammo_rec:
            damage = dps_damage(ammo_rec, self.dm.dps_target, battle_armor_settings(self.dm))
            timing = firing_cycle(w_rec)
            b_dps, s_dps = dps_from_damage(timing, damage)
            damage_source = _damage_source_text(damage)
            steps = _dps_steps(timing, damage, qty, b_dps, s_dps)
        else:
            b_dps = s_dps = 0.0
            damage_source = tr('无弹药')
        b_dps *= qty
        s_dps *= qty
        layout = QGridLayout()
        layout.setVerticalSpacing(2)
        layout.setColumnStretch(0, 1)
        lbl_source = QLabel(f'[{source}]' + (f' ×{qty}' if show_quantity else ''))
        lbl_source.setStyleSheet('color: #b8c4cc;')
        lbl_ammo = self._create_ammo_link(ammo_rec, prefix=tr('弹药: ')) if ammo_rec else QLabel(tr('无弹药'))
        lbl_dps = QLabel(f"{tr('爆发 ')}{b_dps:.1f}{tr(' / 持续 ')}{s_dps:.1f}")
        lbl_dps.setStyleSheet('color: #ffaa00; font-weight: bold;')
        lbl_damage = QLabel(f"{tr('伤害取值')}: {damage_source}")
        lbl_damage.setStyleSheet('color: #b8c4cc;')
        for label in (lbl_source, lbl_dps, lbl_damage):
            label.setWordWrap(True)
        layout.addWidget(lbl_ammo, 0, 0)
        layout.addWidget(lbl_source, 0, 1)
        layout.addWidget(lbl_damage, 1, 0)
        layout.addWidget(lbl_dps, 1, 1)
        if steps:
            lbl_steps = QLabel(steps)
            lbl_steps.setWordWrap(True)
            lbl_steps.setTextInteractionFlags(Qt.TextSelectableByMouse)
            lbl_steps.setStyleSheet('color: #b8c4cc;')
            layout.addWidget(lbl_steps, 2, 0, 1, 2)
        group_layout.addLayout(layout)
        return b_dps, s_dps

    def _create_ammo_link(self, ammo_rec, prefix=""):
        """创建单位详情中统一样式的弹药跳转链接。"""
        ammo_id = ammo_rec.get("Id")
        ammo_name = ammo_rec.get("Name") or f"ID:{ammo_id}"
        link = ClickableLabel(f"{prefix}{ammo_name}", color="#ffaa00")
        link.setToolTip(f"{tr('点击查看弹药详情 (ID:')}{ammo_id})")
        link.clicked.connect(
            lambda ammo_id=ammo_id: self.request_navigate.emit("Ammunitions", ammo_id)
        )
        link.setWordWrap(True)
        return self._record_name_widget(link, 'ammo', ammo_rec)

    def _update_armor_section(self):
        """根据当前配置选项更新装甲显示"""
        if not hasattr(self, 'armor_layout'):
            return
        self._clear_layout(self.armor_layout)

        arm_rec = self.dm.get_unit_armor(self.current_unit_id, self.current_selected_options)
        if arm_rec:
            arm_name = arm_rec.get("Name", tr("默认装甲预设"))
            preset = QLabel(f"{tr('装甲配置: ')}{arm_name}")
            preset.setWordWrap(True)
            self.armor_layout.addWidget(preset)

            table, _ = self._parameter_table([
                ("ArmorValue", tr("装甲值"), arm_rec.get("ArmorValue", 0)),
                ("MaxHealthPoints", tr("最大HP"), arm_rec.get("MaxHealthPoints", 0)),
                ("HeatArmorFront", tr("前装甲抗破"), arm_rec.get("HeatArmorFront", 0)),
                ("HeatArmorRear", tr("后装甲抗破"), arm_rec.get("HeatArmorRear", 0)),
                ("HeatArmorSides", tr("侧装甲抗破"), arm_rec.get("HeatArmorSides", 0)),
                ("HeatArmorTop", tr("顶装甲抗破"), arm_rec.get("HeatArmorTop", 0)),
                ("KinArmorFront", tr("前装甲抗穿"), arm_rec.get("KinArmorFront", 0)),
                ("KinArmorRear", tr("后装甲抗穿"), arm_rec.get("KinArmorRear", 0)),
                ("KinArmorSides", tr("侧装甲抗穿"), arm_rec.get("KinArmorSides", 0)),
                ("KinArmorTop", tr("顶装甲抗穿"), arm_rec.get("KinArmorTop", 0)),
            ])
            self.armor_layout.addWidget(table)
        else:
            no_arm = QLabel(tr("未找到关联装甲预设"))
            no_arm.setStyleSheet("color: #777777; font-style: italic; padding: 4px;")
            self.armor_layout.addWidget(no_arm)

        # 重新添加可选配置中的装甲预设卡片（不随选择变化）
        self._append_option_armor_cards(self.current_unit_id, self.armor_layout)

    def _update_mobility_section(self):
        """根据当前配置选项动态更新机动与飞行参数显示"""
        if not hasattr(self, 'mobility_layout'):
            return
        self._clear_layout(self.mobility_layout)

        mob_rec = self.dm.get_unit_mobility(self.current_effective_unit_id, self.current_selected_options)
        if mob_rec:
            mob_name = mob_rec.get("Name", tr("默认机动预设"))
            preset = QLabel(f"{tr('机动预设: ')}{mob_name}")
            preset.setWordWrap(True)
            self.mobility_layout.addWidget(preset)

            table, _ = self._parameter_table([
                ("MaxCrossCountrySpeed", tr("最大越野速度"), mob_rec.get("MaxCrossCountrySpeed", 0)),
                ("MaxSpeedRoad", tr("最大公路速度"), mob_rec.get("MaxSpeedRoad", 0)),
                ("MaxSpeedReverse", tr("最大倒车速度"), mob_rec.get("MaxSpeedReverse", 0)),
                ("MaxSpeedWater", tr("最大水上速度"), mob_rec.get("MaxSpeedWater", 0)),
                ("Acceleration", tr("加速度"), mob_rec.get("Acceleration", 0)),
                ("TurnRate", tr("转向速率"), mob_rec.get("TurnRate", 0)),
                ("IsAmphibious", tr("两栖"), bool(mob_rec.get("IsAmphibious"))),
                ("IsAirDroppable", tr("可空投"), bool(mob_rec.get("IsAirDroppable"))),
            ])
            self.mobility_layout.addWidget(table)
            extra, _ = self._parameter_table([
                (key, self._translate_key(key), mob_rec[key]) for key in
                ("LoiteringTime", "AfterBurningLoiteringTime", "IsAfterburner", "IsChangeAltitude",
                 "HeavyLiftWeight") if key in mob_rec
            ])
            self.mobility_layout.addWidget(extra)

            fp_id = mob_rec.get("FlyPresetId", 0)
            if fp_id and fp_id > 0:
                fp_rec = self.dm.id_maps.get("FlyPresets", {}).get(fp_id, {})
                if fp_rec:
                    self.mobility_layout.addWidget(QLabel(f"{tr('关联飞行参数 (FlyPreset: ')}{fp_rec.get('Name', fp_id)})"))
                    fp_fields = [
                        (tr("最小速度"), "MinSpeed"),
                        (tr("最大速度"), "MaxSpeed"),
                        (tr("加力速度"), "AfterburnSpeed"),
                        (tr("转弯速度"), "CornerSpeed"),
                        (tr("加力转弯速度"), "AfterburnCornerSpeed"),
                        (tr("加速度"), "Acceleration"),
                        (tr("加力加速度"), "AfterburnerAcceleration"),
                        (tr("减速度"), "Deceleration"),
                        (tr("加力减速度"), "AfterburnerDeceleration"),
                        (tr("最小速度偏航率"), "MinSpeedYaw"),
                        (tr("最大速度偏航率"), "MaxSpeedYaw"),
                        (tr("加力偏航率"), "AfterburnYaw"),
                        (tr("转弯速度偏航率"), "CornerSpeedYaw"),
                        (tr("加力转弯速度偏航率"), "CornerAfterburnSpeedYaw"),
                        (tr("最小速度俯仰"), "MinSpeedPitch"),
                        (tr("最大速度俯仰"), "MaxSpeedPitch"),
                        (tr("加力俯仰"), "AfterburnPitch"),
                        (tr("最大横滚"), "MaxRoll"),
                        (tr("噪音速度"), "NoiseSpeed"),
                        (tr("噪音尺寸"), "NoiseSize"),
                        (tr("局部抖动深度"), "LocalShakingDepth"),
                        (tr("局部抖动速度"), "LocalShakingSpeed"),
                        (tr("抬头开始速度"), "NoseLiftStartSpeed"),
                        (tr("抬头角度"), "NoseLiftAngle"),
                        (tr("目标前置因子"), "TargetAheadFactor"),
                        (tr("扫射俯冲角"), "StrafeDiveAngle"),
                        (tr("扫射速度比"), "StrafeSpeedRatio"),
                        (tr("默认低空"), "LowAltitudeIsDefault"),
                        (tr("覆盖高度"), "OverrideAltitude"),
                        (tr("覆盖高度比"), "OverrideAltitideRatio"),
                        (tr("逆时针旋转"), "ForceCounterClockwise"),
                    ]

                    table, _ = self._parameter_table([
                        (key, label, fp_rec.get(key)) for label, key in fp_fields
                    ])
                    self.mobility_layout.addWidget(table)
        else:
            no_mob = QLabel(tr("未找到关联机动预设"))
            no_mob.setStyleSheet("color: #777777; font-style: italic; padding: 4px;")
            self.mobility_layout.addWidget(no_mob)

        # 重新添加可选配置中的机动预设卡片
        self._append_option_mobility_cards(self.current_unit_id, self.mobility_layout)

    def _update_sensor_section(self):
        """根据当前配置选项动态更新传感器显示"""
        if not hasattr(self, 'sensor_layout'):
            return
        self._clear_layout(self.sensor_layout)

        sen_rec = self.dm.get_unit_sensor(self.current_unit_id, self.current_selected_options)
        if sen_rec:
            sen_name = sen_rec.get("Name", tr("默认传感器预设"))
            preset = QLabel(f"{tr('传感器预设: ')}{sen_name}")
            preset.setWordWrap(True)
            self.sensor_layout.addWidget(preset)

            table, _ = self._parameter_table([
                ("OpticsGround", tr("地面视野"), sen_rec.get("OpticsGround", 0)),
                ("OpticsLowAltitude", tr("低空视野"), sen_rec.get("OpticsLowAltitude", 0)),
                ("OpticsHighAltitude", tr("高空视野"), sen_rec.get("OpticsHighAltitude", 0)),
            ])
            self.sensor_layout.addWidget(table)
            sensors = self.dm.get_unit_sensors(self.current_unit_id, self.current_selected_options)
            if len(sensors) > 1:
                self.sensor_layout.addWidget(QLabel(tr("当前视野按各传感器对应维度取最大值。")))
                for record in sensors:
                    group = QGroupBox(f"{record.get('Name')} (ID:{record['Id']})")
                    layout = QVBoxLayout(group)
                    layout.addWidget(self._create_fields_grid({key: record.get(key) for key in
                        ("OpticsGround", "OpticsLowAltitude", "OpticsHighAltitude")}))
                    self.sensor_layout.addWidget(group)
        else:
            no_sen = QLabel(tr("未找到关联传感器预设"))
            no_sen.setStyleSheet("color: #777777; font-style: italic; padding: 4px;")
            self.sensor_layout.addWidget(no_sen)
        # 添加可选配置中的传感器预设（可折叠）
        self._append_option_sensor_cards(self.current_unit_id, self.sensor_layout)

    def _update_ability_section(self):
        """根据当前配置选项动态更新能力显示（完整数据）"""
        if not hasattr(self, 'ability_layout'):
            return
        self._clear_layout(self.ability_layout)

        ability_ids = [record["Id"] for record in self.dm.get_unit_abilities(
            self.current_unit_id, self.current_selected_options)]
        if not ability_ids:
            self.ability_layout.addWidget(QLabel(tr("未找到关联能力")))
            return

        # 对每个能力创建完整信息卡片
        for ability_id in ability_ids:
            ab_rec = self.dm.id_maps.get("Abilities", {}).get(ability_id, {})
            if not ab_rec:
                continue

            ab_name = ab_rec.get("Name") or f"{tr('能力 ')}{ability_id}"
            ab_card = QFrame()
            ab_card.setStyleSheet(
                "QFrame { background-color: #0A0F12; border: 1px solid #333333;"
                " border-radius: 6px; padding: 8px; }"
            )
            ab_layout = QVBoxLayout(ab_card)
            ab_layout.setSpacing(6)

            ab_header_lbl = QLabel(f"{ab_name} (ID:{ability_id})")
            ab_header_lbl.setStyleSheet(
                "color: #ffffff; font-weight: bold; font-size: 12px;"
            )
            ab_layout.addWidget(ab_header_lbl)

            table, _ = self._parameter_table([
                (key, self._translate_key(key), json.dumps(value, ensure_ascii=False)
                 if isinstance(value, (list, dict)) else value)
                for key, value in ab_rec.items()
            ])
            ab_header_lbl.setWordWrap(True)
            ab_layout.addWidget(table)

            self.ability_layout.addWidget(ab_card)
