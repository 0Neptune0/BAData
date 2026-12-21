from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QFrame, QHBoxLayout, QHeaderView, QLabel, QPushButton, QScrollArea,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)
from badata.i18n.i18n import tr
from badata_ui.comparison.artwork import _COMPARE_THUMBNAIL_SIZE, _add_compare_artwork
from badata_ui.comparison.fields import ComparisonFields
from badata_ui.record_artwork import ArtworkIcons
from badata_ui.theme import COMPARE_TABLE_STYLE


class SelectionComparison:
    """comparison / selection behavior for CompareDialog."""

    def _comparison_unit_heading(self, item):
        heading = QWidget()
        row = QHBoxLayout(heading)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(4)
        row.addStretch()
        _add_compare_artwork(row, 'unit', self._comparison_unit(item))
        label = QLabel(self._display_name(item))
        label.setStyleSheet("color: #F2A900; font-weight: bold; border: none;")
        label.setAlignment(Qt.AlignCenter)
        row.addWidget(label)
        row.addStretch()
        return heading

    def _create_unit_selection_compare(self, config):
        """通用的“上方逐目标选择、下方展开详情”对比页（武器对比与能力对比共用）。"""
        item_map = {self._entry_key(item): config["collect"](item) for item in self.items}
        describe = config["describe"]
        render_detail = config["render_detail"]

        root = QWidget()
        root_layout = QVBoxLayout(root)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(6)
        hint = QLabel(config["hint"])
        hint.setStyleSheet("color: #87949A; padding: 2px;")
        root_layout.addWidget(hint)

        target_row = QWidget()
        target_layout = QHBoxLayout(target_row)
        target_layout.setContentsMargins(2, 2, 2, 2)
        target_layout.setSpacing(8)
        item_buttons = {}
        for item in self.items:
            target_id = self._entry_key(item)
            panel = QFrame()
            panel.setStyleSheet(
                "QFrame { background-color: #11181C; border: 1px solid #46545B; "
                "border-top: 2px solid #27D7C4; border-radius: 2px; }"
            )
            panel_layout = QVBoxLayout(panel)
            panel_layout.setContentsMargins(8, 6, 8, 6)
            panel_layout.setSpacing(5)
            panel_layout.addWidget(self._comparison_unit_heading(item))
            entries = item_map.get(target_id, {})
            count_label = QLabel(config["count_text"].format(count=len(entries)))
            count_label.setStyleSheet("color: #87949A; font-size: 10px; border: none;")
            panel_layout.addWidget(count_label)
            if not entries:
                empty = QLabel(config["empty_text"])
                empty.setStyleSheet("color: #87949A; border: none;")
                panel_layout.addWidget(empty)
            for entry_id, entry in entries.items():
                button_label, button_tooltip = describe(entry_id, entry)
                button = QPushButton(button_label)
                if 'weapon' in entry:
                    button.setIconSize(QSize(*_COMPARE_THUMBNAIL_SIZE))
                    ArtworkIcons(button).request('weapon', entry['weapon'], button.setIcon,
                                                 size=_COMPARE_THUMBNAIL_SIZE)
                button.setCheckable(True)
                button.setToolTip(button_tooltip)
                button.setStyleSheet(
                    "QPushButton { text-align: left; border: 1px solid #344149; "
                    "padding: 5px; color: #E8E1D2; } "
                    "QPushButton:checked { background-color: #25443F; "
                    "border: 1px solid #F2A900; color: #F2A900; }"
                )
                button.clicked.connect(
                    lambda checked, uid=target_id, iid=entry_id: rebuild_details(uid, iid, checked))
                panel_layout.addWidget(button)
                item_buttons[(target_id, entry_id)] = button
            panel_layout.addStretch()
            target_layout.addWidget(panel, 1)
        target_scroll = QScrollArea()
        target_scroll.setWidgetResizable(True)
        target_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        target_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        target_scroll.setMinimumHeight(145)
        target_scroll.setMaximumHeight(210)
        target_scroll.setWidget(target_row)
        root_layout.addWidget(target_scroll)

        actions = QHBoxLayout()
        actions.addWidget(QLabel(config["detail_section_label"]))
        actions.addStretch()
        compare_button = QPushButton(config["compare_button_text"])
        compare_button.setEnabled(False)
        actions.addWidget(compare_button)
        root_layout.addLayout(actions)

        detail_scroll = QScrollArea()
        detail_scroll.setWidgetResizable(True)
        detail_container = QWidget()
        detail_columns = QHBoxLayout(detail_container)
        detail_columns.setContentsMargins(2, 4, 2, 4)
        detail_columns.setSpacing(8)
        detail_layouts = {}
        for item in self.items:
            unit_id = self._entry_key(item)
            column = QFrame()
            column.setStyleSheet("QFrame { background-color: #11181C; border: 1px solid #46545B; border-radius: 2px; }")
            column_layout = QVBoxLayout(column)
            column_layout.setContentsMargins(8, 6, 8, 6)
            column_layout.setSpacing(6)
            column_layout.addWidget(self._comparison_unit_heading(item))
            content = QWidget()
            content_layout = QVBoxLayout(content)
            content_layout.setContentsMargins(0, 0, 0, 0)
            content_layout.setSpacing(6)
            column_layout.addWidget(content)
            detail_layouts[unit_id] = content_layout
            detail_columns.addWidget(column, 1)
        detail_scroll.setWidget(detail_container)
        detail_scroll.setMinimumHeight(180)
        root_layout.addWidget(detail_scroll)

        selected_items = {}

        def clear_details(layout):
            while layout.count():
                child = layout.takeAt(0)
                widget = child.widget()
                if widget:
                    widget.hide()
                    widget.deleteLater()

        def value_text(value):
            if isinstance(value, bool):
                return tr("是") if value else tr("否")
            if value is None or value == "":
                return "—"
            return str(value)

        def add_record_table(layout, title, record, kind=None):
            title_label = QLabel(title)
            title_label.setStyleSheet("color: #27D7C4; font-weight: bold; padding: 4px 0;")
            heading = QWidget()
            row = QHBoxLayout(heading)
            row.setContentsMargins(0, 0, 0, 0)
            if kind is not None:
                _add_compare_artwork(row, kind, record)
            row.addWidget(title_label, 1)
            layout.addWidget(heading)
            keys = [key for key in record if key not in ("Id", "Name", "HUDName", "ModelFileName")]
            table = QTableWidget(len(keys), 2)
            table.setEditTriggers(QAbstractItemView.NoEditTriggers)
            table.setSelectionMode(QAbstractItemView.NoSelection)
            table.setAlternatingRowColors(True)
            table.setFocusPolicy(Qt.NoFocus)
            # 与核心参数等其它对比栏保持一致的数据表背景样式。
            table.setStyleSheet(COMPARE_TABLE_STYLE)
            table.setHorizontalHeaderLabels([tr("参数"), tr("数据")])
            table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
            table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
            for row, key in enumerate(keys):
                label_item = QTableWidgetItem(self._short_field_label(key))
                table.setItem(row, 0, label_item)
                cell = QTableWidgetItem(value_text(record[key]))
                table.setItem(row, 1, cell)
            table.resizeRowsToContents()
            # 表格在各自列内滚动，避免多件弹药使整页过长。
            table.setMinimumHeight(min(280, max(110, len(keys) * 27 + 35)))
            table.setMaximumHeight(280)
            layout.addWidget(table)

        def rebuild_details(unit_id, entry_id, checked):
            # 每列独立选择，切换本列条目不会折叠其他目标的详情。
            if checked:
                selected_items[unit_id] = entry_id
            else:
                selected_items.pop(unit_id, None)
            for (button_unit, button_entry), button in item_buttons.items():
                if button_unit == unit_id and button_entry != entry_id:
                    button.setChecked(False)
            layout = detail_layouts[unit_id]
            clear_details(layout)
            if unit_id in selected_items:
                entry = item_map[unit_id][selected_items[unit_id]]
                render_detail(layout, add_record_table, entry)
            else:
                empty = QLabel(config["detail_placeholder"])
                empty.setStyleSheet("color: #87949A; border: none; padding: 12px;")
                layout.addWidget(empty)
            layout.addStretch()
            compare_button.setEnabled(len(selected_items) >= 2)

        def open_compare():
            dialog = config["build_compare"](selected_items, item_map)
            if dialog is not None:
                self.show_child_compare.emit(dialog)

        compare_button.clicked.connect(open_compare)
        for item in self.items:
            layout = detail_layouts[self._entry_key(item)]
            empty = QLabel(config["detail_placeholder"])
            empty.setStyleSheet("color: #87949A; border: none; padding: 12px;")
            layout.addWidget(empty)
            layout.addStretch()
        outer_scroll = QScrollArea()
        outer_scroll.setWidgetResizable(True)
        outer_scroll.setWidget(root)
        self.summary_page_layouts[config["page_key"]] = root_layout
        return outer_scroll

    def _collect_unit_weapons(self, item):
        # 使用该对比项自己的配置（允许同一单位的不同配置并存对比）。
        option_list = self._entry_options(item) or []
        effective_unit_id = item.get("Id")
        for option in option_list:
            replacement_id, _ = self.dm.get_option_unit_replacement(option)
            if replacement_id:
                effective_unit_id = replacement_id
                break
        pairs = self.dm.get_unit_weapons_and_ammo_all(effective_unit_id, option_list)
        per_unit = {}
        counted_sources = set()
        for pair in pairs:
            weapon = pair.get("weapon") or {}
            weapon_id = weapon.get("Id")
            if weapon_id is None:
                continue
            quantity = pair.get("quantity", 1) or 1
            entry = per_unit.setdefault(weapon_id, {
                "weapon": weapon,
                "quantity": 0,
                "ammo": {},
            })
            # 同一武器的每种绑定弹药各占一条 pair，装备数量只按来源累计一次。
            source_key = (weapon_id, pair.get("source"))
            if source_key not in counted_sources:
                entry["quantity"] += quantity
                counted_sources.add(source_key)
            ammo = pair.get("ammo") or {}
            if ammo.get("Id") is not None:
                entry["ammo"][ammo.get("Id")] = ammo
        return per_unit

    def _render_weapon_detail(self, layout, add_record_table, entry):
        weapon = entry["weapon"]
        add_record_table(layout, f"{tr('武器  /  ')}{self._display_name(weapon)}  ×{entry['quantity']}", weapon, 'weapon')
        for ammo in entry["ammo"].values():
            add_record_table(layout, f"{tr('绑定弹药  /  ')}{self._display_name(ammo)}", ammo, 'ammo')

    def _get_unit_fixed_ability_ids(self, unit_id):
        """读取单位自身的固有能力（UnitAbilities 关联）。"""
        ability_ids = []
        for link in self.dm.raw_data.get("UnitAbilities", []):
            if link.get("UnitId") == unit_id:
                aid = link.get("AbilityId")
                if aid:
                    ability_ids.append(aid)
        return ability_ids

    def _get_option_ability_ids(self, option_list):
        """读取配置选项自带的能力（含 Ability1Id/2Id/3Id 等槽位）。"""
        ability_ids = []
        ability_fields = [
            "AbilityId", "MainAbilityId", "PrimaryAbilityId",
            "SecondaryAbilityId", "SpecialAbilityId", "AbilityIds",
            "AbilityList", "Abilities", "SpecialAbilities",
            "MainAbilityIds", "PrimaryAbilityIds",
        ]
        for opt in option_list or []:
            for field in ability_fields:
                aid = opt.get(field)
                if isinstance(aid, list):
                    for value in aid:
                        if value and str(value).isdigit():
                            ability_ids.append(int(value))
                elif aid and str(aid).isdigit():
                    ability_ids.append(int(aid))
            # 兜底：扫描所有包含 Ability 的字段。
            for key, value in opt.items():
                if "ability" in key.lower():
                    if isinstance(value, list):
                        for value_item in value:
                            if value_item and str(value_item).isdigit():
                                ability_ids.append(int(value_item))
                    elif value and str(value).isdigit():
                        ability_ids.append(int(value))
        return ability_ids

    def _collect_unit_abilities(self, item):
        return {record["Id"]: {"ability": record} for record in
                self.dm.get_unit_abilities(item, self._entry_options(item))}

    def _render_ability_detail(self, layout, add_record_table, entry):
        ability = entry["ability"]
        add_record_table(layout, f"{tr('能力  /  ')}{self._display_name(ability)}", ability)

    def _create_unit_weapon_compare(self):
        """横向显示对比目标，下方按点击的武器系统展开详细对比。"""
        def build_compare(selected, item_map):
            weapons = [item_map[self._entry_key(item)][selected[self._entry_key(item)]]["weapon"]
                       for item in self.items if self._entry_key(item) in selected]
            if len(weapons) < 2:
                return None
            return self._new_comparison(tr("武器对比"), weapons, ComparisonFields._get_weapon_compare_fields(),
                                 dm=self.dm, parent=self, data_key="Weapons",
                                 fields_provider=lambda items: ComparisonFields._get_weapon_compare_fields())

        return self._create_unit_selection_compare({
            "page_key": tr("武器"),
            "collect": self._collect_unit_weapons,
            "describe": lambda entry_id, entry: (
                f"▸  {self._display_name(entry['weapon'])}  ×{entry['quantity']}",
                f"{tr('武器 ID: ')}{entry_id}\n{tr('点击查看参数和绑定弹药')}",
            ),
            "render_detail": self._render_weapon_detail,
            "hint": tr("分别选择各目标的武器，下方对应列展开详情；选择至少两件后可打开武器对比"),
            "count_text": tr("已装备武器系统  /  {count:02d}"),
            "empty_text": tr("无已装备武器"),
            "detail_section_label": tr("武器系统 / 详细数据"),
            "detail_placeholder": tr("点击上方武器查看详细数据"),
            "compare_button_text": tr("对比所选武器"),
            "build_compare": build_compare,
        })

    def _create_unit_ability_compare(self):
        """横向显示对比目标，下方按点击的能力展开详细对比（与武器对比相同逻辑）。"""
        def build_compare(selected, item_map):
            abilities = [item_map[self._entry_key(item)][selected[self._entry_key(item)]]["ability"]
                         for item in self.items if self._entry_key(item) in selected]
            if len(abilities) < 2:
                return None
            return self._new_comparison(tr("能力对比"), abilities,
                                 ComparisonFields._get_ability_compare_fields(abilities),
                                 dm=self.dm, parent=self, data_key="Abilities",
                                 fields_provider=ComparisonFields._get_ability_compare_fields)

        return self._create_unit_selection_compare({
            "page_key": tr("能力"),
            "collect": self._collect_unit_abilities,
            "describe": lambda entry_id, entry: (
                f"▸  {self._display_name(entry['ability'])}",
                f"{tr('能力 ID: ')}{entry_id}\n{tr('点击查看参数')}",
            ),
            "render_detail": self._render_ability_detail,
            "hint": tr("分别选择各目标的能力，下方对应列展开详情；选择至少两件后可打开能力对比"),
            "count_text": tr("已拥有能力  /  {count:02d}"),
            "empty_text": tr("无关联能力"),
            "detail_section_label": tr("能力 / 详细数据"),
            "detail_placeholder": tr("点击上方能力查看详细数据"),
            "compare_button_text": tr("对比所选能力"),
            "build_compare": build_compare,
        })
