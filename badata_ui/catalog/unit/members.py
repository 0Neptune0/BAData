from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QGridLayout, QHBoxLayout, QLabel, QToolButton, QVBoxLayout, QWidget
from badata.i18n.i18n import tr
from badata_ui.catalog.presentation import calculate_dps
from badata_ui.common.widgets import ClickableFrame


class UnitMembers:
    """catalog / unit / members behavior for UnitDetailView."""

    def _update_squad_members(self, unit_id):
        self._clear_layout(self.squad_list_layout)
        squad_members = [sm for sm in self.dm.raw_data.get("SquadMembers", []) if sm.get("UnitId") == unit_id]
        if not squad_members:
            no_sq = QLabel(tr("该单位非小队编制"))
            no_sq.setStyleSheet("color: #777777; font-style: italic; padding: 4px;")
            self.squad_list_layout.addWidget(no_sq)
        else:
            squad_box = QFrame()
            squad_box.setStyleSheet(
                "QFrame { background-color: #080B0D; border: 1px solid #1f1f1f; border-radius: 4px; padding: 6px; }"
            )
            squad_layout = QVBoxLayout(squad_box)
            for idx, member in enumerate(squad_members, 1):
                card = self._create_squad_member_card(member, idx)
                squad_layout.addWidget(card)
            self.squad_list_layout.addWidget(squad_box)

    def _member_weapon_summary(self, member, prefix, style):
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        label = QLabel(prefix)
        label.setStyleSheet(style)
        layout.addWidget(label)
        weapons = self.dm.id_maps.get("Weapons", {})
        displayed = False
        for key in ("PrimaryWeaponId", "SpecialWeaponId"):
            weapon_id = member.get(key)
            if not weapon_id:
                continue
            name = self.dm.get_name("Weapons", weapon_id)
            if not name or (key == "SpecialWeaponId" and name == "None / 无"):
                continue
            if displayed:
                separator = QLabel("+")
                separator.setStyleSheet(style)
                layout.addWidget(separator)
            label = QLabel(name)
            label.setStyleSheet(style)
            label.setWordWrap(True)
            layout.addWidget(self._record_name_widget(label, 'weapon', weapons.get(weapon_id)))
            displayed = True
        return row

    def _member_weapon_field(self, title, weapon_id):
        box = self.create_field(title, self.dm.get_name("Weapons", weapon_id))
        weapon = self.dm.id_maps.get("Weapons", {}).get(weapon_id)
        if weapon:
            layout = box.layout()
            value = layout.takeAt(1).widget()
            layout.addWidget(self._record_name_widget(value, 'weapon', weapon))
        return box

    def _show_member_detail(self, member):
        self._clear_layout(self.member_detail_layout)
        detail_card = QFrame()
        detail_card.setStyleSheet("QFrame { background-color: #11181C; border: 1px solid #00ffff; border-radius: 6px; padding: 8px; }")
        detail_layout = QVBoxLayout(detail_card)
        title = QLabel(f"{tr('成员详情 - ')}{member.get('ModelFileName', '?')} (ID: {member.get('Id')})")
        title.setStyleSheet("color: #00ffff; font-weight: bold; font-size: 13px;")
        detail_layout.addWidget(title)
        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(8)
        grid.addWidget(self.create_field(tr("成员ID"), member.get("Id", 0)), 0, 0)
        grid.addWidget(self.create_field(tr("模型文件"), member.get("ModelFileName", "")), 0, 1)
        grid.addWidget(self.create_field(tr("死亡优先级"), member.get("DeathPriority", 0)), 0, 2)
        grid.addWidget(self._member_weapon_field(tr("主武器"), member.get("PrimaryWeaponId", 0)), 1, 0)
        grid.addWidget(self._member_weapon_field(tr("特殊武器"), member.get("SpecialWeaponId", 0)), 1, 1)
        p_w_id = member.get("PrimaryWeaponId")
        if p_w_id:
            w_rec = self.dm.id_maps.get("Weapons", {}).get(p_w_id)
            ammo_rec = self.dm.get_first_ammo_for_weapon(p_w_id, unit_id=member.get("UnitId"))
            if w_rec and ammo_rec:
                b_dps, s_dps = calculate_dps(w_rec, ammo_rec, self.dm)
                grid.addWidget(self.create_field(tr("主武器爆发DPS"), f"{b_dps:.1f}"), 2, 0)
                grid.addWidget(self.create_field(tr("主武器持续DPS"), f"{s_dps:.1f}"), 2, 1)
        detail_layout.addLayout(grid)
        self.member_detail_layout.addWidget(detail_card)

    def _create_squad_member_card(self, member, idx):
        """创建可展开的小队成员卡片，点击标题栏展开/收起详细信息"""
        outer = QFrame()
        outer.setStyleSheet(
            "QFrame { background-color: #0A0F12; border: 1px solid #2a2a2a;"
            " border-radius: 4px; }"
        )
        outer_layout = QVBoxLayout(outer)
        outer_layout.setContentsMargins(0, 0, 0, 0)
        outer_layout.setSpacing(0)

        # ---- 标题栏（点击展开） ----
        header = ClickableFrame()
        header.setStyleSheet("QFrame { background-color: transparent; }")
        header.setCursor(Qt.PointingHandCursor)
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(8, 4, 8, 4)
        header_layout.setSpacing(6)

        lbl_idx = QLabel(f"#{idx}")
        lbl_idx.setStyleSheet("color: #00aaff; font-weight: bold; min-width: 30px;")
        lbl_name = QLabel(member.get("ModelFileName", "Soldier"))
        lbl_name.setStyleSheet("color: #ffffff; font-weight: bold; min-width: 180px;")
        lbl_priority = QLabel(f"{tr('死亡优先级: ')}{member.get('DeathPriority', 0)}")
        lbl_priority.setStyleSheet("color: #888888; font-size: 10px; min-width: 80px;")
        lbl_weapon = self._member_weapon_summary(member, tr('武器: '), "color: #88aacc;")
        arrow = QToolButton()
        arrow.setArrowType(Qt.RightArrow)
        arrow.setAutoRaise(True)
        arrow.setFixedSize(20, 20)

        header_layout.addWidget(lbl_idx)
        header_layout.addWidget(lbl_name)
        header_layout.addWidget(lbl_priority)
        header_layout.addWidget(lbl_weapon)
        header_layout.addStretch()
        header_layout.addWidget(arrow)

        # ---- 内容区 ----
        content = QWidget()
        content.setVisible(False)
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(10, 4, 10, 8)
        content_layout.setSpacing(4)

        # 成员基础信息
        member_grid = QWidget()
        grid = QGridLayout(member_grid)
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(4)
        grid.addWidget(self.create_field(tr("成员ID"), member.get("Id", 0)), 0, 0)
        grid.addWidget(self.create_field(tr("模型文件"), member.get("ModelFileName", "")), 0, 1)
        grid.addWidget(self.create_field(tr("死亡优先级"), member.get("DeathPriority", 0)), 0, 2)
        grid.addWidget(self._member_weapon_field(tr("主武器"), member.get("PrimaryWeaponId", 0)), 1, 0)
        grid.addWidget(self._member_weapon_field(tr("特殊武器"), member.get("SpecialWeaponId", 0)), 1,
                       1)
        content_layout.addWidget(member_grid)

        # 完整武器/弹药卡片
        unit_id = member.get("UnitId") or self.current_effective_unit_id
        member_qty = member.get("Quantity", member.get("Count", 1)) or 1
        p_w_id = member.get("PrimaryWeaponId")
        s_w_id = member.get("SpecialWeaponId")

        if p_w_id and p_w_id > 0:
            card = self._create_weapon_card(p_w_id, tr("主武器"), member_qty, unit_id)
            if card:
                content_layout.addWidget(card)

        if s_w_id and s_w_id > 0 and s_w_id != p_w_id:
            card = self._create_weapon_card(s_w_id, tr("特殊武器"), member_qty, unit_id)
            if card:
                content_layout.addWidget(card)

        outer_layout.addWidget(header)
        outer_layout.addWidget(content)

        # 关联内容给 header 和 outer，用于切换
        outer._member_content = content
        outer._member_arrow = arrow

        header.clicked.connect(lambda: self._toggle_member_card(outer, arrow))
        arrow.clicked.connect(lambda: self._toggle_member_card(outer, arrow))

        return outer

    def _toggle_member_card(self, outer, arrow=None):
        """切换成员卡片详情展开/收起"""
        content = getattr(outer, "_member_content", None)
        if content is None:
            return
        visible = content.isVisible()
        content.setVisible(not visible)
        if arrow is None:
            arrow = getattr(outer, "_member_arrow", None)
        if arrow is not None:
            arrow.setArrowType(Qt.DownArrow if not visible else Qt.RightArrow)
