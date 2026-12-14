from PySide6.QtWidgets import QFrame, QGridLayout, QHBoxLayout, QLabel, QVBoxLayout, QWidget
from badata.i18n.i18n import tr
from badata_ui.catalog.detail import BaseDetailView
from badata_ui.catalog.presentation import calculate_dps, get_unit_type_name
from badata_ui.common.widgets import ClickableLabel
from badata_ui.comparison.artwork import _add_compare_artwork


class CompareDetailWidget(BaseDetailView):
    """对比用简化详情视图，继承 BaseDetailView 但仅展示核心字段"""
    def __init__(self, dm, item, data_key, parent=None):
        super().__init__(dm, parent)
        self.item = item
        self.data_key = data_key
        self.current_selected_options = []
        self.current_effective_unit_id = item.get("Id")

        if data_key == "Units":
            self._render_unit(item)
        elif data_key == "Weapons":
            self._render_weapon(item)
        elif data_key == "Ammunitions":
            self._render_ammunition(item)

    # ---------- 渲染入口 ----------
    def _render_unit(self, unit):
        self.clear()
        self.current_selected_options = unit.get("__options")
        if self.current_selected_options is None:
            self.current_selected_options = self.dm.get_unit_option_state(unit.get("Id"))
        unit = self.dm.get_effective_unit(unit, self.current_selected_options)
        u_id = unit.get("Id")
        self.current_effective_unit_id = u_id

        # 核心属性
        core = QWidget()
        grid = QGridLayout(core)
        c_name = self.dm.get_name("Countries", unit.get("CountryId"))
        grid.addWidget(self.create_field(tr("HUD名称"), unit.get("HUDName", "")), 0, 0)
        grid.addWidget(self.create_field(tr("内部名称"), unit.get("Name", "")), 0, 1)
        grid.addWidget(self.create_field(tr("费用"), unit.get("Cost", 0)), 0, 2)
        grid.addWidget(self.create_field(tr("国家"), c_name, is_combo=True, combo_items=[c_name]), 0, 3)
        grid.addWidget(self.create_field(tr("类型"), get_unit_type_name(unit)), 1, 0)
        grid.addWidget(self.create_field(tr("隐蔽"), unit.get("Stealth", 1)), 1, 1)
        grid.addWidget(self.create_field(tr("最大压力"), unit.get("MaxStress", 1000)), 1, 2)
        grid.addWidget(self.create_field(tr("长度(M)"), unit.get("Length", 0)), 1, 3)
        self.add_collapsible_section(tr("核心属性"), core)

        # 武器/炮塔简略
        weapon_container = QWidget()
        self.weapon_turret_layout = QVBoxLayout(weapon_container)
        self._update_weapon_turret_section(u_id)
        self.add_collapsible_section(tr("武器与炮塔"), weapon_container)

        # 装甲
        armor_container = QWidget()
        armor_layout = QVBoxLayout(armor_container)
        arm_rec = self.dm.get_unit_armor(unit, self.current_selected_options)
        if arm_rec:
            armor_layout.addWidget(QLabel(f"{tr('装甲: ')}{arm_rec.get('Name', tr('默认'))}"))
            armor_layout.addWidget(self.create_field(tr("装甲值"), arm_rec.get("ArmorValue", 0)))
        else:
            armor_layout.addWidget(QLabel(tr("未找到装甲预设")))
        self.add_collapsible_section(tr("装甲"), armor_container)

        # 机动
        mob_container = QWidget()
        mob_layout = QVBoxLayout(mob_container)
        mob_rec = self.dm.get_unit_mobility(unit, self.current_selected_options)
        if mob_rec:
            mob_layout.addWidget(QLabel(f"{tr('机动: ')}{mob_rec.get('Name', tr('默认'))}"))
            mob_layout.addWidget(self.create_field(tr("最大公路速度"), mob_rec.get("MaxSpeedRoad", 0)))
            mob_layout.addWidget(self.create_field(tr("最大越野速度"), mob_rec.get("MaxCrossCountrySpeed", 0)))
        else:
            mob_layout.addWidget(QLabel(tr("未找到机动预设")))
        self.add_collapsible_section(tr("机动"), mob_container)

        # 传感器
        sen_container = QWidget()
        sen_layout = QVBoxLayout(sen_container)
        sen_rec = self.dm.get_unit_sensor(unit, self.current_selected_options)
        if sen_rec:
            sen_layout.addWidget(QLabel(f"{tr('传感器: ')}{sen_rec.get('Name', tr('默认'))}"))
            sen_layout.addWidget(self.create_field(tr("地面视野"), sen_rec.get("OpticsGround", 0)))
        else:
            sen_layout.addWidget(QLabel(tr("未找到传感器预设")))
        self.add_collapsible_section(tr("传感器"), sen_container)

        self.main_layout.addStretch()

    def _render_weapon(self, weapon):
        self.clear()
        params = self._create_fields_grid(weapon, columns=3)
        self.add_collapsible_section(tr("武器核心参数"), params)
        self.main_layout.addStretch()

    def _render_ammunition(self, ammo):
        self.clear()
        params = self._create_fields_grid(ammo, columns=3)
        self.add_collapsible_section(tr("弹药参数"), params)
        self.main_layout.addStretch()

    # ---------- 武器/炮塔展示（简化版，仅显示名称和方法） ----------
    def _update_weapon_turret_section(self, unit_id):
        self._clear_layout(self.weapon_turret_layout)

        # 获取默认炮塔或配置炮塔（此处无配置，仅默认）
        turret_ids = [tu.get("TurretId") for tu in self.dm.raw_data.get("TurretUnits", [])
                      if tu.get("UnitId") == unit_id]

        if not turret_ids:
            no_w = QLabel(tr("无车载炮塔"))
            no_w.setStyleSheet("color: #777777; font-style: italic; padding: 6px;")
            self.weapon_turret_layout.addWidget(no_w)
            return

        for t_id in turret_ids:
            t_rec = self.dm.id_maps.get("Turrets", {}).get(t_id, {})
            turret_card = QFrame()
            turret_card.setStyleSheet(
                "QFrame { background-color: #0A0F12; border: 1px solid #333333; border-radius: 6px; padding: 8px; }")
            card_layout = QVBoxLayout(turret_card)
            t_title = QLabel(f"{t_rec.get('Name', 'Turret')} (ID:{t_id})")
            t_title.setStyleSheet("color: #00ffff; font-weight: bold; font-size: 13px; border: none;")
            card_layout.addWidget(t_title)

            t_weapons = [tw for tw in self.dm.raw_data.get("TurretWeapons", []) if tw.get("TurretId") == t_id]
            if not t_weapons:
                card_layout.addWidget(QLabel(tr("  └─ 无武器")))
            for tw in t_weapons:
                weapon_id = tw.get("WeaponId")
                quantity = tw.get("Quantity", 1)
                # 这里必须传入 unit_id
                self._add_weapon_details_row(weapon_id, tr("炮塔"), quantity, card_layout, unit_id)

            self.weapon_turret_layout.addWidget(turret_card)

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
        _add_compare_artwork(weapon_row_layout, 'weapon', w_rec)

        weapon_link = ClickableLabel(w_name)
        weapon_link.setToolTip(f"{tr('点击查看武器详情 (ID:')}{weapon_id})")
        weapon_link.clicked.connect(lambda: self.request_navigate.emit("Weapons", weapon_id))
        weapon_row_layout.addWidget(weapon_link)

        info = QLabel(f"x{quantity}{tr(' · 挂载来源：')}{source_label}")
        info.setStyleSheet("color: #888888; font-size: 11px;")
        weapon_row_layout.addWidget(info)
        weapon_row_layout.addStretch()

        layout.addWidget(weapon_row)

        # 弹药列表（简化，只显示名称）
        wa_records = [wa for wa in self.dm.raw_data.get("WeaponAmmunitions", [])
                      if wa.get("WeaponId") == weapon_id and (unit_id is None or wa.get("UnitId") in (None, unit_id))]
        if not wa_records:
            no_ammo = QLabel(tr("      无弹药"))
            no_ammo.setStyleSheet("color: #777777; font-size: 10px;")
            layout.addWidget(no_ammo)
            return

        seen = set()
        for wa in wa_records:
            ammo_id = wa.get("AmmunitionId")
            if not ammo_id or ammo_id in seen:
                continue
            seen.add(ammo_id)
            a_rec = self.dm.id_maps.get("Ammunitions", {}).get(ammo_id)
            a_name = a_rec.get("Name", f"ID:{ammo_id}") if a_rec else f"ID:{ammo_id}"

            ammo_row = QWidget()
            ammo_row_layout = QHBoxLayout(ammo_row)
            ammo_row_layout.setContentsMargins(0, 0, 0, 0)
            ammo_row_layout.setSpacing(5)

            ammo_prefix = QLabel("      ")
            ammo_prefix.setStyleSheet("color: #ffaa00; font-size: 11px;")
            ammo_row_layout.addWidget(ammo_prefix)
            if a_rec:
                _add_compare_artwork(ammo_row_layout, 'ammo', a_rec)

            ammo_link = ClickableLabel(a_name, color="#ffaa00")
            ammo_link.setToolTip(f"{tr('点击查看弹药详情 (ID:')}{ammo_id})")
            ammo_link.clicked.connect(lambda: self.request_navigate.emit("Ammunitions", ammo_id))
            ammo_row_layout.addWidget(ammo_link)

            b_dps, s_dps = calculate_dps(w_rec, a_rec, self.dm) if a_rec else (0.0, 0.0)
            dps_info = QLabel(f"{tr(' | 爆发DPS: ')}{b_dps * quantity:.1f}{tr(' | 持续DPS: ')}{s_dps * quantity:.1f}")
            dps_info.setStyleSheet("color: #888888; font-size: 11px;")
            ammo_row_layout.addWidget(dps_info)
            ammo_row_layout.addStretch()

            layout.addWidget(ammo_row)
