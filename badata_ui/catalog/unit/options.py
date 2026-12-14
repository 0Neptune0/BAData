from PySide6.QtWidgets import QFrame, QGridLayout, QHBoxLayout, QLabel, QVBoxLayout, QWidget
from badata.i18n.i18n import tr
from badata_ui.common.widgets import CollapsibleSectionWidget


class UnitOptions:
    """catalog / unit / options behavior for UnitDetailView."""

    def _append_option_armor_cards(self, unit_id, layout):
        """添加可选配置中的装甲预设（可折叠）"""
        options = self.dm.raw_data.get("Options", [])
        modifications = self.dm.raw_data.get("Modifications", [])
        mod_ids = {m.get("Id") for m in modifications if m.get("UnitId") == unit_id}
        if not mod_ids:
            return
        armor_ids = set()
        for opt in options:
            if opt.get("ModificationId") in mod_ids:
                arm_id = opt.get("ArmorId", 0)
                if arm_id and arm_id > 0:
                    armor_ids.add(arm_id)
        if not armor_ids:
            return

        content_widget = QWidget()
        content_layout = QVBoxLayout(content_widget)
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.setSpacing(6)

        for arm_id in sorted(armor_ids):
            rec = self.dm.id_maps.get("Armors", {}).get(arm_id, {})
            if not rec:
                continue
            card = QFrame()
            card.setStyleSheet(
                "QFrame { background-color: #11181C; border: 1px solid #2a2a2a; border-radius: 6px; padding: 6px; }")
            card_layout = QVBoxLayout(card)
            card_layout.setSpacing(6)
            title = QLabel(f"{rec.get('Name', f'Armor ID:{arm_id}')}")
            title.setStyleSheet("color: #ffffff; font-weight: bold;")
            card_layout.addWidget(title)
            grid = QGridLayout()
            grid.setHorizontalSpacing(10)
            fields = [(tr("装甲值"), "ArmorValue"), (tr("最大HP"), "MaxHealthPoints"), (tr("前抗破"), "HeatArmorFront"),
                      (tr("后抗破"), "HeatArmorRear"), (tr("侧抗破"), "HeatArmorSides"), (tr("顶抗破"), "HeatArmorTop"),
                      (tr("前抗穿"), "KinArmorFront"), (tr("后抗穿"), "KinArmorRear"), (tr("侧抗穿"), "KinArmorSides"),
                      (tr("顶抗穿"), "KinArmorTop")]
            for idx, (label, key) in enumerate(fields):
                grid.addWidget(self.create_field(label, rec.get(key, 0)), idx // 5, idx % 5)
            card_layout.addLayout(grid)
            content_layout.addWidget(card)

        section = CollapsibleSectionWidget(tr("可选配置中的装甲预设"), content_widget)
        section.set_expanded(False)
        layout.addWidget(section)

    def _append_option_mobility_cards(self, unit_id, layout):
        """添加可选配置中的机动预设（可折叠）"""
        options = self.dm.raw_data.get("Options", [])
        modifications = self.dm.raw_data.get("Modifications", [])
        mod_ids = {m.get("Id") for m in modifications if m.get("UnitId") == unit_id}
        if not mod_ids:
            return
        mobility_ids = set()
        for opt in options:
            if opt.get("ModificationId") in mod_ids:
                mob_id = opt.get("MobilityId", 0)
                if mob_id and mob_id > 0:
                    mobility_ids.add(mob_id)
        if not mobility_ids:
            return

        content_widget = QWidget()
        content_layout = QVBoxLayout(content_widget)
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.setSpacing(6)

        for mob_id in sorted(mobility_ids):
            rec = self.dm.id_maps.get("Mobility", {}).get(mob_id, {})
            if not rec:
                continue
            card = QFrame()
            card.setStyleSheet(
                "QFrame { background-color: #11181C; border: 1px solid #2a2a2a; border-radius: 6px; padding: 6px; }")
            card_layout = QVBoxLayout(card)
            card_layout.setSpacing(6)
            title = QLabel(f"{rec.get('Name', f'Mobility ID:{mob_id}')}")
            title.setStyleSheet("color: #ffffff; font-weight: bold;")
            card_layout.addWidget(title)
            grid = QGridLayout()
            grid.setHorizontalSpacing(10)
            fields = [(tr("越野速度"), "MaxCrossCountrySpeed"), (tr("公路速度"), "MaxSpeedRoad"),
                      (tr("倒车速度"), "MaxSpeedReverse"), (tr("水上速度"), "MaxSpeedWater"),
                      (tr("加速度"), "Acceleration"), (tr("转向速率"), "TurnRate")]
            for idx, (label, key) in enumerate(fields):
                grid.addWidget(self.create_field(label, rec.get(key, 0)), idx // 3, idx % 3)
            card_layout.addLayout(grid)
            fp_id = rec.get("FlyPresetId", 0)
            if fp_id and fp_id > 0:
                fp_rec = self.dm.id_maps.get("FlyPresets", {}).get(fp_id, {})
                if fp_rec:
                    card_layout.addWidget(QLabel(f"{tr('飞行预设: ')}{fp_rec.get('Name', fp_id)}"))
            content_layout.addWidget(card)

        section = CollapsibleSectionWidget(tr("可选配置中的机动预设"), content_widget)
        section.set_expanded(False)
        layout.addWidget(section)

    def _append_option_sensor_cards(self, unit_id, layout):
        """添加可选配置中的传感器预设（可折叠）"""
        options = self.dm.raw_data.get("Options", [])
        modifications = self.dm.raw_data.get("Modifications", [])
        mod_ids = {m.get("Id") for m in modifications if m.get("UnitId") == unit_id}
        if not mod_ids:
            return
        sensor_ids = set()
        for opt in options:
            if opt.get("ModificationId") in mod_ids:
                for key in ("MainSensorId", "SensorId", "ExtraSensorId"):
                    sid = opt.get(key)
                    if sid and sid > 0:
                        sensor_ids.add(sid)
        if not sensor_ids:
            return

        content_widget = QWidget()
        content_layout = QVBoxLayout(content_widget)
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.setSpacing(6)

        for sid in sorted(sensor_ids):
            rec = self.dm.id_maps.get("Sensors", {}).get(sid, {})
            if not rec:
                continue
            card = QFrame()
            card.setStyleSheet(
                "QFrame { background-color: #11181C; border: 1px solid #2a2a2a; border-radius: 6px; padding: 6px; }")
            card_layout = QVBoxLayout(card)
            card_layout.setSpacing(6)
            title = QLabel(f"{rec.get('Name', f'Sensor ID:{sid}')}")
            title.setStyleSheet("color: #ffffff; font-weight: bold;")
            card_layout.addWidget(title)
            grid = QGridLayout()
            grid.setHorizontalSpacing(10)
            fields = [(tr("地面视野"), "OpticsGround"), (tr("低空视野"), "OpticsLowAltitude"),
                      (tr("高空视野"), "OpticsHighAltitude")]
            for idx, (label, key) in enumerate(fields):
                grid.addWidget(self.create_field(label, rec.get(key, 0)), idx // 3, idx % 3)
            card_layout.addLayout(grid)
            content_layout.addWidget(card)

        section = CollapsibleSectionWidget(tr("可选配置中的传感器预设"), content_widget)
        section.set_expanded(False)
        layout.addWidget(section)

    def _add_option_card(self, option, layout=None):
        if layout is None:
            layout = self.main_layout
        opt_card = QFrame()
        opt_card.setStyleSheet(
            "QFrame { background-color: #0A0F12; border: 1px solid #333333; border-radius: 6px; padding: 8px; }")
        opt_layout = QVBoxLayout(opt_card)

        title_layout = QHBoxLayout()
        title_lbl = QLabel(f"{option.get('Name', tr('配置选项'))}")
        title_lbl.setStyleSheet("color: #ffffff; font-weight: bold; font-size: 13px;")
        title_layout.addWidget(title_lbl)
        if option.get("IsDefault", False):
            default_lbl = QLabel(tr(" 默认 "))
            default_lbl.setStyleSheet("background-color: #008800; color: #ffffff; font-size: 10px; border-radius: 3px;")
            title_layout.addWidget(default_lbl)
        title_layout.addStretch()
        opt_layout.addLayout(title_layout)

        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.addWidget(self.create_field(tr("装甲覆盖"), self.dm.get_name("Armors", option.get("ArmorId", 0))), 0, 0)
        grid.addWidget(self.create_field(tr("机动覆盖"), self.dm.get_name("Mobility", option.get("MobilityId", 0))), 0, 1)
        grid.addWidget(self.create_field(tr("传感器覆盖"), self.dm.get_name("Sensors", option.get("MainSensorId", 0))), 0, 2)
        grid.addWidget(self.create_field(tr("额外传感器"), self.dm.get_name("Sensors", option.get("ExtraSensorId", 0))), 0, 3)
        turret_ids = []
        for field in self.dm.TURRET_ID_FIELDS:
            tid = option.get(field)
            if tid and tid > 0:
                turret_ids.append(tid)
        t_names = [self.dm.get_name("Turrets", tid) for tid in turret_ids]
        grid.addWidget(self.create_field(tr("选项炮塔"), ", ".join(t_names) if t_names else tr("无")), 1, 0)
        opt_layout.addLayout(grid)

        armor_id = option.get("ArmorId", 0)
        if armor_id:
            arm_rec = self.dm.id_maps.get("Armors", {}).get(armor_id, {})
            if arm_rec:
                opt_layout.addWidget(QLabel(
                    f"{tr('装甲: ')}{arm_rec.get('Name', armor_id)} | HP: {arm_rec.get('MaxHealthPoints', 0)}{tr(' | 前装甲: ')}{arm_rec.get('HeatArmorFront', 0)} / {arm_rec.get('KinArmorFront', 0)}"))
        mobility_id = option.get("MobilityId", 0)
        if mobility_id:
            mob_rec = self.dm.id_maps.get("Mobility", {}).get(mobility_id, {})
            if mob_rec:
                opt_layout.addWidget(QLabel(
                    f"{tr('机动: ')}{mob_rec.get('Name', mobility_id)}{tr(' | 路速: ')}{mob_rec.get('MaxSpeedRoad', 0)}{tr(' | 越野: ')}{mob_rec.get('MaxCrossCountrySpeed', 0)}"))

        replace_id, replace_rec = self.dm.get_option_unit_replacement(option)
        if replace_id > 0:
            replace_name = replace_rec.get("Name") or replace_rec.get("HUDName") or replace_id
            label = QLabel(f"{tr('替换单位: ')}{replace_name} (ID:{replace_id})")
            opt_layout.addWidget(self._record_name_widget(label, 'unit', replace_rec))
            replace_members = [sm for sm in self.dm.raw_data.get("SquadMembers", []) if sm.get("UnitId") == replace_id]
            if replace_members:
                opt_layout.addWidget(QLabel(tr("  该替换单位的默认成员:")))
                for mem in replace_members:
                    model = mem.get("ModelFileName", "?")
                    opt_layout.addWidget(self._member_weapon_summary(
                        mem, f"    {model}{tr(' | 武器: ')}", "color: #cccccc; font-size: 11px;"
                    ))
            else:
                opt_layout.addWidget(QLabel(tr("  该替换单位无小队成员定义")))

        squad_changes = self.dm.get_squad_member_change_info(option)
        if squad_changes:
            opt_layout.addWidget(QLabel(tr("小队成员变动:")))
            for change in squad_changes:
                rec = change["record"]
                if rec:
                    model = rec.get("ModelFileName", "?")
                    prefix = (f"   {change['field']}: {model}{tr(' | 死亡优先级: ')}"
                              f"{rec.get('DeathPriority', 0)}{tr(' | 武器: ')}")
                    line = self._member_weapon_summary(rec, prefix, "color: #cccccc; font-size: 11px;")
                else:
                    line = QLabel(f"   {change['field']}{tr(': 成员ID ')}{change['member_id']}{tr(' (未找到记录)')}")
                line.setStyleSheet("color: #cccccc; font-size: 11px;")
                opt_layout.addWidget(line)

        layout.addWidget(opt_card)
