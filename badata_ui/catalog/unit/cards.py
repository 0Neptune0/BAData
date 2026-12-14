from PySide6.QtWidgets import QGridLayout, QGroupBox, QHBoxLayout, QLabel, QVBoxLayout, QWidget
from badata.data.data_manager import iter_squad_weapon_mounts
from badata.i18n.i18n import tr
from badata_ui.catalog.cards import WeaponAmmoCard
from badata_ui.catalog.presentation import calculate_dps, get_weapon_type_name
from badata_ui.charts.range_display import WeaponRangeWidget
from badata_ui.common.widgets import ClickableLabel, CollapsibleSectionWidget
from badata_ui.trajectory_charts import (
    MountedAmmoCharts, get_trajectory_type_name, mounted_chart_ammunition, mounted_flight_band,
)


class UnitCards:
    """catalog / unit / cards behavior for UnitDetailView."""

    def _update_weapon_turret_section(self, unit_id):
        self._clear_layout(self.weapon_turret_layout)

        # 收集配置中的炮塔和选项武器
        selected_turret_ids = set()
        option_weapon_ids = []

        for opt in self.current_selected_options:
            for field in self.dm.TURRET_ID_FIELDS:
                tid = opt.get(field)
                if tid and tid > 0:
                    selected_turret_ids.add(tid)
            for field in self.dm.OPTION_WEAPON_FIELDS:
                wid = opt.get(field)
                if wid and wid > 0:
                    option_weapon_ids.append((wid, field, opt.get("Quantity") or 1))

        # 聚合所有武器来源
        weapon_agg = {}  # weapon_id -> {"quantity": int, "sources": [str]}

        def add_weapon(w_id, source_label, quantity):
            if not w_id or w_id <= 0 or quantity <= 0:
                return
            if w_id not in weapon_agg:
                weapon_agg[w_id] = {"quantity": 0, "sources": []}
            weapon_agg[w_id]["quantity"] += quantity
            weapon_agg[w_id]["sources"].append(source_label)

        # 1. 炮塔武器
        if selected_turret_ids:
            turret_ids = sorted(selected_turret_ids)
        else:
            turret_ids = [
                tu.get("TurretId")
                for tu in self.dm.raw_data.get("TurretUnits", [])
                if tu.get("UnitId") == unit_id
            ]

        for t_id in turret_ids:
            t_rec = self.dm.id_maps.get("Turrets", {}).get(t_id, {})
            t_name = t_rec.get("Name", "Turret")
            t_weapons = [
                tw for tw in self.dm.raw_data.get("TurretWeapons", [])
                if tw.get("TurretId") == t_id
            ]
            for tw in t_weapons:
                add_weapon(tw.get("WeaponId"), f"{tr('炮塔:')}{t_name}", tw.get("Quantity") or 1)

        # 2. 配置直接指定的武器
        for wid, source_field, qty in option_weapon_ids:
            add_weapon(wid, f"{tr('选项武器:')}{source_field}", qty)

        # 3. 小队武器
        squad_weapons = [
            sw for sw in self.dm.raw_data.get("SquadWeapons", [])
            if sw.get("UnitId") == unit_id
        ]
        # 4. 小队成员武器
        squad_members = [
            sm for sm in self.dm.raw_data.get("SquadMembers", [])
            if sm.get("UnitId") == unit_id
        ]
        for wid, quantity, role, member_index in iter_squad_weapon_mounts(squad_weapons, squad_members):
            label = tr(role) if member_index is None else f"{tr('成员')}{member_index}{tr(role)}"
            add_weapon(wid, label, 1 if quantity is None else quantity)

        # 没有武器时显示提示
        if not weapon_agg:
            no_w = QLabel(tr("无车载武器"))
            no_w.setStyleSheet("color: #777777; font-style: italic; padding: 6px;")
            self.weapon_turret_layout.addWidget(no_w)
            return

        # 按武器 ID 排序，输出聚合后的卡片
        weapon_ids = sorted(weapon_agg.keys())
        for wid in weapon_ids:
            w_rec = self.dm.id_maps.get("Weapons", {}).get(wid)
            if not w_rec:
                continue

            total_qty = weapon_agg[wid]["quantity"]
            # 去重并合并来源文本
            sources = weapon_agg[wid]["sources"]
            source_str = "、".join(dict.fromkeys(sources))

            card = self._create_weapon_card(wid, source_str, total_qty, unit_id)
            if card:
                self.weapon_turret_layout.addWidget(card)

        # 单位级攻击距离图标：每种绑定弹药一圈，发射余量角绘制为扇形。
        range_pairs = self.dm.get_unit_weapons_and_ammo_all(unit_id, self.current_selected_options)
        if range_pairs:
            range_box = QGroupBox(tr("武器攻击距离"))
            range_layout = QVBoxLayout(range_box)
            range_layout.setContentsMargins(4, 4, 4, 4)
            range_layout.addWidget(WeaponRangeWidget(range_pairs))
            self.weapon_turret_layout.addWidget(range_box)
            records = mounted_chart_ammunition(range_pairs, "both")
            if records:
                settings = self.dm.unit_common_configs.get("BattleSystemSettings", {}).get("fields", {})
                unit = self.dm.id_maps.get("Units", {}).get(unit_id, {})
                radar = self.dm.get_unit_radar(unit_id, self.current_selected_options)
                charts = MountedAmmoCharts(records, settings, airborne=unit.get("Type") in (8, 16),
                                           flight_band=mounted_flight_band(self.dm, unit, self.current_selected_options),
                                           radar=radar, projectile_records=self.dm.id_maps.get("Ammunitions", {}).values())
                section = CollapsibleSectionWidget(tr("挂载弹药图表"), charts)
                section.set_expanded(False)
                self.weapon_turret_layout.addWidget(section)

    def _add_weapon_details_row(self, weapon_id, source_label, quantity, layout, unit_id=None):
        w_rec = self.dm.id_maps.get("Weapons", {}).get(weapon_id)
        if not w_rec:
            return
        w_name = w_rec.get("Name") or f"Weapon ID:{weapon_id}"

        weapon_row = QWidget()
        weapon_row_layout = QHBoxLayout(weapon_row)
        weapon_row_layout.setContentsMargins(0, 0, 0, 0)
        weapon_row_layout.setSpacing(5)

        prefix = QLabel("  └─ ")
        prefix.setStyleSheet("color: #cccccc; font-size: 11px;")
        weapon_row_layout.addWidget(prefix)

        weapon_link = ClickableLabel(w_name)
        weapon_link.setToolTip(f"{tr('点击查看武器详情 (ID:')}{weapon_id})")
        weapon_link.clicked.connect(lambda: self.request_navigate.emit("Weapons", weapon_id))
        self._insert_name_artwork(weapon_row_layout, weapon_row_layout.count(), 'weapon', w_rec)
        weapon_row_layout.addWidget(weapon_link)

        info = QLabel(f"x{quantity}{tr(' · 挂载来源：')}{source_label}")
        info.setStyleSheet("color: #888888; font-size: 11px;")
        weapon_row_layout.addWidget(info)
        weapon_row_layout.addStretch()

        layout.addWidget(weapon_row)

        ammo_records = self._get_weapon_ammo_records(weapon_id, unit_id)
        if not ammo_records:
            no_ammo = QLabel(tr("      无弹药"))
            no_ammo.setStyleSheet("color: #777777; font-size: 10px;")
            layout.addWidget(no_ammo)
            return

        for ammo_rec, blacklisted in ammo_records:
            ammo_row = QWidget()
            ammo_row_layout = QHBoxLayout(ammo_row)
            ammo_row_layout.setContentsMargins(0, 0, 0, 0)
            ammo_row_layout.setSpacing(5)

            ammo_prefix = QLabel("      ")
            ammo_prefix.setStyleSheet("color: #ffaa00; font-size: 11px;")
            ammo_row_layout.addWidget(ammo_prefix)

            ammo_row_layout.addWidget(self._create_ammo_link(ammo_rec))

            b_dps, s_dps = calculate_dps(w_rec, ammo_rec, self.dm) if ammo_rec else (0.0, 0.0)
            dps_info = QLabel(f"{tr(' | 爆发DPS: ')}{b_dps * quantity:.1f}{tr(' | 持续DPS: ')}{s_dps * quantity:.1f}")
            dps_info.setStyleSheet("color: #888888; font-size: 11px;")
            ammo_row_layout.addWidget(dps_info)

            if blacklisted:
                bl_label = QLabel(tr(" - 黑名单中"))
                bl_label.setStyleSheet("color: #ff5555; font-size: 10px;")
                ammo_row_layout.addWidget(bl_label)

            ammo_row_layout.addStretch()
            layout.addWidget(ammo_row)

    def _create_weapon_full_details(self, weapon):
        wrapper = QWidget()
        layout = QVBoxLayout(wrapper)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)

        grid = QGridLayout()
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(2)
        row = 0
        col = 0
        for key, value in weapon.items():
            label = self._translate_key(key)
            if isinstance(value, (list, dict)):
                continue
            lbl = self.create_compact_field(label, value)
            grid.addWidget(lbl, row, col)
            col += 1
            if col >= 4:
                col = 0
                row += 1
        layout.addLayout(grid)

        type_name = get_weapon_type_name(weapon.get("Type"))
        type_label = QLabel(f"{tr('类型名称: ')}{type_name}")
        type_label.setStyleSheet("color: #888888; font-size: 10px;")
        layout.addWidget(type_label)
        return wrapper

    def _get_weapon_ammo_records(self, weapon_id, unit_id):
        wa_records = self.dm.raw_data.get("WeaponAmmunitions", [])
        wa_records = [wa for wa in wa_records
                      if wa.get("WeaponId") == weapon_id
                      and (wa.get("UnitId") in (None, unit_id))]
        ammo_records = []
        seen = set()
        for wa in wa_records:
            ammo_id = wa.get("AmmunitionId")
            if ammo_id and ammo_id not in seen:
                seen.add(ammo_id)
                ammo_rec = self.dm.id_maps.get("Ammunitions", {}).get(ammo_id)
                if ammo_rec:
                    blacklisted = self.dm.is_ammo_blacklisted(ammo_id)
                    ammo_records.append((ammo_rec, blacklisted))
        return ammo_records

    def _create_ammo_detail_widget(self, ammo_rec, max_rows=999):
        if not ammo_rec:
            return QLabel(tr("  弹药记录不存在"))
        wrapper = QWidget()
        layout = QVBoxLayout(wrapper)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)

        grid = QGridLayout()
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(2)
        row = 0
        col = 0
        for key, value in ammo_rec.items():
            label = self._translate_key(key)
            if isinstance(value, (list, dict)):
                continue  # 列表/字典不显示在紧凑布局中
            lbl = self.create_compact_field(label, value)
            grid.addWidget(lbl, row, col)
            col += 1
            if col >= 4:
                col = 0
                row += 1
        layout.addLayout(grid)

        traj_id = ammo_rec.get("TrajectoryType")
        if traj_id is not None:
            traj_label = QLabel(f"{tr('弹道类型名称: ')}{get_trajectory_type_name(traj_id)}")
            traj_label.setStyleSheet("color: #888888; font-size: 10px;")
            layout.addWidget(traj_label)
        return wrapper

    def _create_weapon_card(self, weapon_id, source_label, quantity, unit_id=None):
        w_rec = self.dm.id_maps.get("Weapons", {}).get(weapon_id)
        if not w_rec:
            return None

        w_name = w_rec.get("Name") or f"Weapon ID:{weapon_id}"
        title_widget = ClickableLabel(w_name, color="#00ffff")
        title_widget.setToolTip(f"{tr('点击查看武器详情 (ID:')}{weapon_id})")
        title_widget.clicked.connect(
            lambda weapon_id=weapon_id: self.request_navigate.emit("Weapons", weapon_id)
        )

        def content_factory():
            content = QWidget()
            content_layout = QVBoxLayout(content)
            content_layout.setContentsMargins(0, 0, 0, 0)
            content_layout.setSpacing(4)
            content_layout.addWidget(self._create_weapon_full_details(w_rec))
            ammo_records = self._get_weapon_ammo_records(weapon_id, unit_id)
            if ammo_records:
                ammo_title = QLabel(tr("关联弹药"))
                ammo_title.setStyleSheet("color: #ffffff; font-weight: bold; font-size: 11px; margin-top: 4px;")
                content_layout.addWidget(ammo_title)
                for ammo_rec, blacklisted in ammo_records:
                    ammo_card = self._create_ammo_card(ammo_rec, w_rec, quantity, blacklisted)
                    if ammo_card:
                        content_layout.addWidget(ammo_card)
            else:
                no_ammo = QLabel(tr("无弹药"))
                no_ammo.setStyleSheet("color: #777777; font-style: italic; padding: 4px;")
                content_layout.addWidget(no_ammo)
            return content

        card = WeaponAmmoCard(title_widget, content_factory)
        self._insert_name_artwork(card.header.layout(), 1, 'weapon', w_rec)
        card.set_info(f"x{quantity}{tr(' · 挂载来源：')}{source_label}")
        return card

    def _create_ammo_card(self, ammo_rec, weapon_rec, quantity, blacklisted=False):
        if not ammo_rec:
            return None
        ammo_id = ammo_rec.get("Id")
        ammo_name = ammo_rec.get("Name") or f"ID:{ammo_id}"
        title_widget = ClickableLabel(ammo_name, color="#ffaa00")
        title_widget.setToolTip(f"{tr('点击查看弹药详情 (ID:')}{ammo_id})")
        title_widget.clicked.connect(
            lambda ammo_id=ammo_id: self.request_navigate.emit("Ammunitions", ammo_id)
        )

        def content_factory():
            content = self._create_ammo_detail_widget(ammo_rec)
            content_layout = content.layout()
            dps_label = QLabel(objectName="UnitAmmoDps")

            dm = self.dm

            def refresh_value(label):
                b_dps, s_dps = calculate_dps(weapon_rec, ammo_rec, dm)
                label.setText(f"{tr('爆发DPS: ')}{b_dps * quantity:.1f}{tr(' | 持续DPS: ')}{s_dps * quantity:.1f}")

            dps_label.refresh_value = refresh_value
            refresh_value(dps_label)
            dps_label.setStyleSheet("color: #ffaa00; font-weight: bold; font-size: 11px;")
            content_layout.insertWidget(0, dps_label)
            if blacklisted:
                bl_label = QLabel(tr(" - 黑名单中"))
                bl_label.setStyleSheet("color: #ff5555; font-size: 10px;")
                content_layout.addWidget(bl_label)
            return content

        card = WeaponAmmoCard(title_widget, content_factory, title_color="#ffaa00")
        self._insert_name_artwork(card.header.layout(), 1, 'ammo', ammo_rec)
        return card
