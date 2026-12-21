from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QFrame, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMenu,
    QPushButton, QScrollArea, QTableWidgetItem, QVBoxLayout, QWidget,
)
from badata.battle.trajectory_preview import (
    BALLISTIC_MISSILE, BOMB_TYPES, DEFAULT_GRAVITY, DIRECT, MISSILE_TYPES, PROFILE_TYPES,
    ammo_number,
)
from badata.catalog.configuration import effective_aim_times
from badata.i18n.i18n import tr
from badata_ui.catalog.detail import BaseDetailView
from badata_ui.catalog.presentation import (
    _dps_with_source, get_unit_type_name, get_weapon_type_name, parse_armor,
)
from badata_ui.charts.damage import DamageChartWidget
from badata_ui.chart_toolbar import ChartToolFlow
from badata_ui.catalog.unit.profiles import local
from badata_ui.catalog.cards import OrbitSection as CollapsibleSectionWidget
from badata_ui.compare_matrix import CopyableTable
from badata_ui.layout_motion import DossierTabs
from badata_ui.record_artwork import ArtworkIcons
from .instruments import PlateArtwork, ReadoutStrip
from .readings import ammo_keys, ammo_values, name_of, readings, target_text, weapon_values
from .weapon_panel import WeaponPanel
from badata_ui.trajectory_charts import (
    TrajectoryPanel, _LaunchToolbar, ammunition_envelope, get_trajectory_type_name,
    missile_trajectory_section,
)


class OrdnanceDetailView(BaseDetailView):
    """Fixed header and independently scrollable pages for weapons and ammunition."""
    request_compare = Signal(str, object)
    target_requested = Signal(object)

    def _start_dossier(self, record, title, subtitle):
        self.clear()
        self.main_layout.setContentsMargins(10, 8, 10, 0)
        self.main_layout.setSpacing(7)
        head = QFrame()
        head.setObjectName("OrdnanceDossierHeader")
        head.setProperty('orbit', 'hero')
        header_row = QHBoxLayout(head)
        header_row.setContentsMargins(8, 4, 8, 7)
        artwork = PlateArtwork()
        header_row.addWidget(artwork, 2)
        artwork.set_record('weapon' if self.data_key == 'Weapons' else 'ammo', record)
        header = QVBoxLayout()
        header.setSpacing(3)
        header_row.addLayout(header, 3)
        for text, name in ((title, "OrdnanceName"), (subtitle, "OrdnanceMeta")):
            label = QLabel(text)
            label.setObjectName(name)
            label.setTextFormat(Qt.PlainText)
            label.setTextInteractionFlags(Qt.TextSelectableByMouse)
            label.setWordWrap(True)
            label.setProperty('orbit', 'heroTitle' if name == 'OrdnanceName' else 'heroMeta')
            if name == 'OrdnanceName':
                self._dossier_name = label
                label.setToolTip(self._relation_summary(record))
            header.addWidget(label)
        self.dossier_actions = ChartToolFlow()
        compare = QPushButton(tr("加入对比"))
        compare.clicked.connect(lambda: self.request_compare.emit(self.data_key, record))
        self.dossier_actions.addWidget(compare)
        header.addLayout(self.dossier_actions)
        self.main_layout.addWidget(head)
        self.dossier_tabs = DossierTabs()
        self.dossier_tabs.setDocumentMode(True)
        self.dossier_tabs.setUsesScrollButtons(True)
        self.dossier_tabs.tabBar().setExpanding(False)
        self.main_layout.addWidget(self.dossier_tabs, 1)

    def _add_routes(self, layout, record, links, units):
        panel = QFrame()
        panel.setProperty('orbit', 'panel')
        routes = QVBoxLayout(panel)
        routes.addWidget(self.create_section_header(local('关联资料卡', 'Related dossiers')))
        picks = {}
        for table, rows, name in (('Weapons', links, local('查看武器', 'View weapon')),
                                  ('Units', units, local('搭载单位', 'Platforms'))):
            if not rows:
                continue
            choices = QComboBox()
            choices.setAccessibleName(name)
            choices.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            choices.setMinimumContentsLength(10)
            for uid in dict.fromkeys(item['Id'] for item in rows):
                choices.addItem(f'{name_of(self.dm.id_maps[table][uid])}  #{uid}', uid)
            row = QHBoxLayout()
            row.addWidget(choices, 1)
            jump = QPushButton(name)
            jump.clicked.connect(lambda _, t=table, c=choices: self.request_navigate.emit(t, c.currentData()))
            row.addWidget(jump)
            routes.addLayout(row)
            picks[table] = choices
        self.related_choices = picks
        if self.in_catalog:
            target = QPushButton(tr('DPS 目标'))
            target.setProperty('orbit', 'primary')
            target.clicked.connect(lambda: self.target_requested.emit(record['Id']))
            routes.addWidget(target)
        if picks or routes.count() > 1:
            layout.addWidget(panel)
        else:
            panel.deleteLater()

    def _add_dossier_tab(self, title):
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setSizeAdjustPolicy(QScrollArea.SizeAdjustPolicy.AdjustIgnored)
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(4, 7, 8, 6)
        layout.setSpacing(7)
        scroll.setWidget(page)
        self.dossier_tabs.addTab(scroll, title)
        return layout

    def _add_lazy_dossier_tab(self, title, builder):
        layout = self._add_dossier_tab(title)
        tabs = self.dossier_tabs
        index = tabs.count() - 1

        def populate(current):
            if current == index:
                tabs.currentChanged.disconnect(populate)
                builder(layout)

        tabs.currentChanged.connect(populate)
        populate(tabs.currentIndex())

    def _relation_table(self, headers, rows, *, on_open=None, sortable=True, name_artwork=None):
        table = CopyableTable(len(rows), len(headers))
        if name_artwork is not None:
            kind, records = name_artwork
            icons = ArtworkIcons(table)
            table.setIconSize(QSize(42, 20))
        table.setSizeAdjustPolicy(QAbstractItemView.SizeAdjustPolicy.AdjustIgnored)
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.setAlternatingRowColors(True)
        table.setHorizontalHeaderLabels(headers)
        table.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        table.verticalHeader().hide()
        table.verticalHeader().setDefaultSectionSize(max(23, table.fontMetrics().height() + 7))
        header = table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.Interactive)
        header.setStretchLastSection(True)
        for row, values in enumerate(rows):
            for column, cell in enumerate(values):
                value, tooltip = cell if isinstance(cell, tuple) else (cell, None)
                item = QTableWidgetItem()
                if type(value) in (int, float):
                    item.setData(Qt.DisplayRole, value)
                    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                else:
                    item.setText("—" if value is None else str(value))
                item.setData(Qt.UserRole, row)
                item.setToolTip(tooltip or item.text())
                table.setItem(row, column, item)
                if name_artwork is not None and column == 0:
                    item.setToolTip(self._relation_summary(records[row]))
                    icons.request(kind, records[row], item.setIcon, size=(42, 20))
        table.resizeColumnsToContents()
        width_cap = 19 * table.fontMetrics().averageCharWidth()
        for col in range(table.columnCount()):
            width = max(header.sectionSizeHint(col), min(table.columnWidth(col), width_cap))
            if name_artwork is not None and col == 0:
                width += table.iconSize().width()
            table.setColumnWidth(col, width)
        if sortable:
            table.setSortingEnabled(True)
            table.sortItems(0, Qt.AscendingOrder)
        if on_open:
            table.itemActivated.connect(lambda item: on_open(item.data(Qt.UserRole)))
        return table

    def _add_technical_tab(self, record, groups=()):
        layout = self._add_dossier_tab(tr("技术字段"))
        search = QLineEdit()
        search.setPlaceholderText(tr("搜索字段名…"))
        search.setAccessibleName(tr("搜索字段名…"))
        search.setClearButtonEnabled(True)
        layout.addWidget(search)
        remaining = dict(record)
        rows = []
        for title, keys in groups:
            rows.extend((tr(title), key, remaining.pop(key)) for key in keys if key in remaining)
        rows.extend((tr("其他字段"), key, value) for key, value in remaining.items())
        fields = [(group, self._translate_key(key), key,
                   tr("是") if value is True else tr("否") if value is False else value)
                  for group, key, value in rows]
        table = self._relation_table((tr("分组"), tr("名称"), tr("字段名"), tr("值")), fields, sortable=False)
        layout.addWidget(table, 1)

        def filter_fields(text):
            needle = text.strip().casefold()
            for row in range(table.rowCount()):
                match = any(needle in table.item(row, col).text().casefold() for col in (1, 2))
                table.setRowHidden(row, not match)

        search.textChanged.connect(filter_fields)

    @staticmethod
    def _aim_cell(weapon, ammo):
        lo, hi = effective_aim_times(weapon, ammo)
        original_lo, original_hi = effective_aim_times(weapon)
        sources = []
        if ammo.get("AimTimeMinOverride"):
            sources.append(tr("瞄准时间覆盖(最小)"))
        if ammo.get("AimTimeMaxOverride"):
            sources.append(tr("瞄准时间覆盖(最大)"))
        source = " · ".join(sources) or tr("使用武器原始瞄准时间")
        return f"{lo:g}–{hi:g}", f"{source}\n{tr('武器原始瞄准时间（秒）')}: {original_lo:g}–{original_hi:g}"

    @staticmethod
    def _add_dps_note(layout):
        note = QLabel(tr("DPS 按当前目标与装甲估算，不计瞄准时间或命中概率。双击名称或按 Enter 跳转；Ctrl+C 复制选中单元格。"))
        note.setWordWrap(True)
        layout.addWidget(note)


class WeaponDetailView(OrdnanceDetailView):
    """Weapon dossier centered on its ammunition options and carriers."""
    data_key = "Weapons"

    def render_weapon(self, weapon):
        weapon_id = weapon.get("Id")
        ammo_map = self.dm.id_maps.get("Ammunitions", {})
        ammo_ids = dict.fromkeys(link.get("AmmunitionId") for link in self.dm.get_weapon_ammunitions(weapon_id))
        ammos = [ammo_map[ammo_id] for ammo_id in ammo_ids if ammo_id in ammo_map]
        units = [unit for unit in self.dm.get_weapon_units(weapon_id) if unit]
        self._start_dossier(weapon, name_of(weapon), "  ·  ".join((
            f"02 / WEAPON DOSSIER · {weapon_id}", get_weapon_type_name(weapon.get("Type")),
            f"{tr('关联弹药')} {len(ammos)}", f"{tr('搭载单位')} {len(units)}",
        )))
        ammo_page = self._add_dossier_tab(tr("配用弹药"))
        hardware = ReadoutStrip()
        hardware.set_values(readings('Weapons', weapon_values(weapon, len(ammos)), 'aim reload mag shots', limit=4))
        ammo_page.addWidget(hardware)
        details = []
        if weapon.get('CanShootOnTheMove') is not None:
            details.append(local('可移动射击', 'Fire on move') if weapon['CanShootOnTheMove']
                           else local('需停车射击', 'Stationary fire'))
        if weapon.get('StabilizerQuality') is not None:
            details.append(local('稳定器 ', 'Stabilizer ') + str(weapon['StabilizerQuality']))
        if weapon.get('LowerVerticalAngle') is not None and weapon.get('UpperVerticalAngles') is not None:
            details.append(f"{weapon['LowerVerticalAngle']:g}° … {weapon['UpperVerticalAngles']:g}°")
        if weapon.get('IsRadarDependent'):
            details.append(local('依赖雷达', 'Radar required'))
        if details:
            label = QLabel('   ·   '.join(details))
            label.setWordWrap(True)
            ammo_page.addWidget(label)
        self.weapon_panel = WeaponPanel(self, weapon, ammos, units)
        ammo_page.addWidget(self.weapon_panel)
        if ammos:
            self._add_dps_note(ammo_page)
            rows = []
            for ammo in ammos:
                burst, sustained, source = _dps_with_source(weapon, ammo, self.dm)
                rows.append((f"{name_of(ammo)}  #{ammo['Id']}",
                             get_trajectory_type_name(ammo.get("TrajectoryType")), ammo.get("Damage"),
                             self._aim_cell(weapon, ammo), round(burst, 1), round(sustained, 1), source))
            table = self._relation_table((tr("名称"), tr("弹道类型"), tr("基础单发伤害"),
                                          tr("有效瞄准时间（秒）"), tr("爆发DPS"), tr("持续DPS"), tr("伤害取值")), rows,
                                         on_open=lambda row: self.request_navigate.emit("Ammunitions", ammos[row]["Id"]),
                                         name_artwork=('ammo', ammos))
            self.weapon_panel.bind_table(table)
            ammo_page.addWidget(table, 1)
        else:
            ammo_page.addWidget(QLabel(tr("无关联弹药")))
            ammo_page.addStretch()

        unit_page = self._add_dossier_tab(tr("搭载单位"))
        if units:
            search = QLineEdit()
            search.setPlaceholderText(tr("搜索搭载单位…"))
            search.setAccessibleName(tr("搜索搭载单位…"))
            search.setClearButtonEnabled(True)
            unit_page.addWidget(search)
            rows = [(unit.get("HUDName") or unit.get("Name") or f"ID:{unit['Id']}",
                     self.dm.get_name("Countries", unit.get("CountryId")) if unit.get("CountryId") else None,
                     get_unit_type_name(unit)) for unit in units]
            table = self._relation_table((tr("名称"), tr("国家"), tr("类别")), rows,
                                         on_open=lambda row: self.request_navigate.emit("Units", units[row]["Id"]),
                                         sortable=False, name_artwork=('unit', units))
            unit_page.addWidget(table, 1)

            def filter_units(text):
                needle = text.strip().casefold()
                for row, (unit, fields) in enumerate(zip(units, rows)):
                    values = (*fields, unit.get("Name"), unit.get("Id"))
                    table.setRowHidden(row, not any(needle in str(value or "").casefold() for value in values))

            search.textChanged.connect(filter_units)
        else:
            unit_page.addWidget(QLabel(tr("无关联单位")))
            unit_page.addStretch()

        from badata_ui.charts.workbench import dossier
        dossier(self, 'Weapons', weapon)
        self._add_technical_tab(weapon, (
            ("射击节奏", ("TimeBetweenShots", "TimeBetweenShotsInBurst", "ShotsPerBurstMin", "ShotsPerBurstMax",
                        "TimeBetweenBurstsMin", "TimeBetweenBurstsMax", "CooldownTime")),
            ("弹匣与装填", ("MagazineSize", "AutoLoaded", "ReloadTime", "MagazineReloadTimeMin", "MagazineReloadTimeMax")),
            ("瞄准", ("AimTimeMin", "AimTimeMax", "AimingTimeMin", "AimingTimeMax", "MultiTargetTracking",
                     "SimultaneousTracking", "StabilizerQuality", "CanShootOnTheMove")),
        ))


class AmmunitionDetailView(OrdnanceDetailView):
    """Ammunition dossier with lazily built performance charts."""

    data_key = "Ammunitions"

    def render_ammunition(self, ammo):
        self.impact_panel = None
        self._impact_selection = None
        ammo_id = ammo.get("Id")
        weapons = tuple(weapon for weapon in self.dm.get_ammunition_weapons(ammo_id) if weapon)
        kind = ammo.get("TrajectoryType")
        name = ammo.get("HUDName") or ammo.get("Name") or f"ID:{ammo_id}"
        trajectory = get_trajectory_type_name(kind) if kind is not None else "—"
        subtitle = f"03 / AMMUNITION DOSSIER · {ammo_id} · {trajectory} · {tr('关联武器数')} {len(weapons)}"
        self._start_dossier(ammo, name, subtitle)
        self._launcher_selector = None
        self._missile_preview_section = None
        self._add_blacklist_menu(ammo_id)

        overview = self._add_dossier_tab(tr("总览"))
        summary = ReadoutStrip()
        summary.set_values(readings('Ammunitions', ammo_values(ammo), ammo_keys(ammo), limit=4))
        overview.addWidget(summary)
        from .impact import AmmoEnvelope
        overview.addWidget(AmmoEnvelope(ammo))
        performance = QPushButton(local('选择目标与受击方向 · 查看命中估算 →', 'Target, facing and impact estimate →'))
        performance.clicked.connect(lambda: self.dossier_tabs.setCurrentIndex(self._performance_tab_index))
        overview.addWidget(performance, 0, Qt.AlignLeft)
        units = []
        for weapon in weapons:
            carriers = {link.get('UnitId') for link in self.dm.get_weapon_ammunitions(weapon['Id'])
                        if link.get('AmmunitionId') == ammo_id}
            units.extend(u for u in self.dm.get_weapon_units(weapon['Id'])
                         if u and (None in carriers or u['Id'] in carriers))
        self._add_routes(overview, ammo, weapons, units)
        groups = (
            ("毁伤与穿深", ("Damage", "DamageVsInfantry", "DamageVsTanks", "StressDamage",
                       "PenetrationAtMinRange", "PenetrationAtGroundRange", "HealthAOERadius")),
            ("射程与补给", ("MinimalRange", "GroundRange", "LowAltRange", "HighAltRange",
                       "SupplyCost", "ResupplyTime")),
            ("飞行参数", ("MuzzleVelocity", "MaxSpeed", "Acceleration", "RadioFuseDistance")),
        )
        if kind in MISSILE_TYPES:
            groups += ((local('制导与拦截', 'Guidance and interception'),
                        ('Seeker', 'LaserGuided', 'TopArmorAttack', 'CanBeIntercepted', 'SeekerAngle',
                         'MaxSeekerDistance', 'CanReaquire', 'BurnTime')),)
        elif kind in BOMB_TYPES or kind in PROFILE_TYPES:
            groups += ((local('散布与范围', 'Dispersion and effects'),
                        ('DispersionHorizontalRadius', 'DispersionVerticalRadius', 'DispersionMinimal',
                         'StressAOERadius', 'OverpressureRadius', 'Airburst', 'LaserGuided')),)
        for title, fields in groups:
            summary = {key: ammo[key] for key in fields if key in ammo and ammo[key] is not None}
            if summary:
                overview.addWidget(self.create_section_header(tr(title)))
                overview.addWidget(self._create_fields_grid(summary, columns=2))
        overview.addStretch()

        relations = self._add_dossier_tab(tr("关联武器"))
        self._add_weapon_relations(relations, ammo, weapons)
        self._performance_tab_index = self.dossier_tabs.count()
        self._add_lazy_dossier_tab(tr("性能"), lambda layout: self._build_performance(layout, ammo, weapons))
        from badata_ui.charts.workbench import dossier
        dossier(self, 'Ammunitions', ammo)
        self._add_technical_tab(ammo, groups=groups)

    def _add_blacklist_menu(self, ammo_id):
        self._blacklist_ammo_id = ammo_id
        self._blacklist_button = QPushButton()
        menu = QMenu(self._blacklist_button)
        self._blacklist_action = menu.addAction("")
        self._blacklist_action.triggered.connect(lambda: self._toggle_blacklist(ammo_id))
        menu.aboutToShow.connect(self._update_dps_display)
        self._blacklist_button.setMenu(menu)
        self._blacklist_button.setToolTip(tr("全局 DPS 黑名单仅影响弹药的自动选择。此页仍显示弹药本身的性能和配对 DPS。"))
        self._blacklist_button.setEnabled(ammo_id is not None)
        self.dossier_actions.addWidget(self._blacklist_button)
        self._update_dps_display()

    def _update_dps_display(self):
        if not self.main_layout.count() or not hasattr(self, "_blacklist_button"):
            return
        excluded = self.dm.is_ammo_blacklisted(self._blacklist_ammo_id)
        self._blacklist_button.setText(tr("全局 DPS 黑名单：已加入") if excluded else tr("全局 DPS 黑名单：未加入"))
        self._blacklist_action.setText(tr("移出全局 DPS 黑名单") if excluded else tr("加入全局 DPS 黑名单"))

    def _toggle_blacklist(self, ammo_id):
        self.dm.toggle_ammo_blacklist(ammo_id)
        self._update_dps_display()
        self.dm.notify_blacklist_changed()

    def _add_weapon_relations(self, layout, ammo, weapons):
        if not weapons:
            layout.addWidget(QLabel(tr("无关联武器")))
            layout.addStretch()
            return

        headers = (tr("武器"), "ID", tr("有效瞄准时间（秒）"), tr("爆发DPS"), tr("持续DPS"), tr("伤害取值"))
        rows = []
        for weapon in weapons:
            weapon_id = weapon.get("Id")
            name = f"{name_of(weapon)}  #{weapon_id}"
            burst, sustained, source = _dps_with_source(weapon, ammo, self.dm)
            rows.append((name, weapon_id, self._aim_cell(weapon, ammo), round(burst, 1), round(sustained, 1), source))
        table = self._relation_table(
            headers, rows, on_open=lambda row: self.request_navigate.emit("Weapons", weapons[row]["Id"]),
            name_artwork=('weapon', weapons),
        )
        self._add_dps_note(layout)
        if ammo.get("TrajectoryType") in MISSILE_TYPES - {BALLISTIC_MISSILE}:
            preview = QPushButton(tr("用所选武器预览轨迹"))
            preview.setToolTip(tr("在性能页使用所选武器预览导弹轨迹。"))

            def selected_row():
                rows_selected = {index.data(Qt.UserRole) for index in table.selectedIndexes()}
                return next(iter(rows_selected)) if len(rows_selected) == 1 else None

            def preview_selected():
                row = selected_row()
                if row is not None:
                    self.dossier_tabs.setCurrentIndex(self._performance_tab_index)
                    self._missile_preview_section.set_expanded(True)
                    self._launcher_selector.setCurrentIndex(row + 1)
                    scroll = self.dossier_tabs.currentWidget()
                    scroll.ensureWidgetVisible(self._missile_preview_section.header)

            table.itemSelectionChanged.connect(lambda: preview.setEnabled(selected_row() is not None))
            preview.setEnabled(selected_row() is not None)
            preview.clicked.connect(preview_selected)
            layout.addWidget(preview, 0, Qt.AlignLeft)
        context = QLabel(target_text(self.dm))
        context.setWordWrap(True)
        layout.addWidget(context)
        layout.addWidget(table, 1)

    def _build_performance(self, layout, ammo, weapons):
        from .impact import ImpactPanel
        self.impact_panel = ImpactPanel(self.dm, ammo)
        if self._impact_selection:
            self.impact_panel.restore(self._impact_selection)
        layout.addWidget(self.impact_panel)
        kind = ammo.get("TrajectoryType")
        settings = self.dm.unit_common_configs.get("BattleSystemSettings", {}).get("fields", {})
        if kind in MISSILE_TYPES or kind in BOMB_TYPES:
            layout.addWidget(CollapsibleSectionWidget(*ammunition_envelope(ammo, settings)))
        if kind in ({DIRECT} | PROFILE_TYPES | MISSILE_TYPES):
            context = QLabel(tr("独立弹药（无发射武器）"))
            context.setWordWrap(True)
            layout.addWidget(context)
        if kind in MISSILE_TYPES:
            title, panel = missile_trajectory_section(
                ammo, settings, launchers=(({"Name": tr("独立弹药（无发射武器）")}, *weapons) if weapons else ()),
                projectile_records=getattr(self.dm, "id_maps", {}).get("Ammunitions", {}).values(),
            )
            section = CollapsibleSectionWidget(title, panel)
            if kind != BALLISTIC_MISSILE:
                self._launcher_selector = panel.launcher
                self._missile_preview_section = section
                if self._launcher_selector is not None:
                    context.setText(tr("发射武器由轨迹下方的选择器指定；本页不计单位挂载的瞄准延时。"))
            layout.addWidget(section)
        elif kind in ({DIRECT} | PROFILE_TYPES):
            gravity = ammo_number(settings, "G") or DEFAULT_GRAVITY
            layout.addWidget(CollapsibleSectionWidget(tr("游戏轨迹预览"), TrajectoryPanel(ammo, gravity)))

        curve_box = QWidget()
        curve_layout = QVBoxLayout(curve_box)
        curve_layout.setContentsMargins(0, 0, 0, 0)
        self.generic_armor_mode = QCheckBox(tr("仅使用装甲值"))
        curve_layout.addWidget(self.generic_armor_mode)

        generic_fields = _LaunchToolbar()
        self.generic_armor_input = QLineEdit("100")
        self.generic_armor_input.setAccessibleName(tr("装甲值"))
        self.generic_armor_input.setFixedWidth(60)
        generic_fields.addField(tr("装甲值"), self.generic_armor_input)
        curve_layout.addLayout(generic_fields)

        self.directional_armor_fields = QWidget()
        armor_layout = _LaunchToolbar()
        self.directional_armor_fields.setLayout(armor_layout)
        self.kinetic_armor_input = QLineEdit("100")
        self.chemical_armor_input = QLineEdit("100")
        for field, caption in ((self.kinetic_armor_input, tr("抗穿装甲(动能弹):")),
                               (self.chemical_armor_input, tr("抗破装甲(化学能弹):"))):
            field.setAccessibleName(caption)
            field.setFixedWidth(60)
            armor_layout.addField(caption, field)
            field.textChanged.connect(self._update_damage_chart)
        curve_layout.addWidget(self.directional_armor_fields)

        self.damage_chart = DamageChartWidget(ammo, self.dm)
        self.impact_panel.armor_changed.connect(self._use_target_armor)
        self.generic_armor_mode.toggled.connect(self._update_damage_chart)
        self.generic_armor_input.textChanged.connect(self._update_damage_chart)
        self._generic_armor_fields = generic_fields
        self.impact_panel.refresh()
        self._update_damage_chart()
        curve_layout.addWidget(self.damage_chart)
        layout.addWidget(CollapsibleSectionWidget(tr("穿深 / 伤害随距离变化"), curve_box))
        layout.addStretch()

    def _use_target_armor(self, target):
        self.generic_armor_mode.setChecked(target.armor is not None)
        if target.armor is not None:
            self.generic_armor_input.setText(f'{target.armor:g}')
        else:
            self.kinetic_armor_input.setText(f'{target.kinetic:g}')
            self.chemical_armor_input.setText(f'{target.chemical:g}')

    def _update_damage_chart(self):
        generic = self.generic_armor_mode.isChecked()
        self._generic_armor_fields.setFieldVisible(self.generic_armor_input, generic)
        self.directional_armor_fields.setVisible(not generic)
        self.damage_chart.set_generic_armor(parse_armor(self.generic_armor_input.text(), 100.0) if generic else None)
        if not generic:
            kinetic = parse_armor(self.kinetic_armor_input.text(), 100.0)
            chemical = parse_armor(self.chemical_armor_input.text(), 100.0)
            self.damage_chart.set_armor_values(kinetic, chemical)
