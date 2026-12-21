from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QBoxLayout, QComboBox, QFormLayout, QFrame, QHBoxLayout, QLabel, QLineEdit, QScrollArea, QSizePolicy,
    QPushButton, QVBoxLayout, QWidget,
)
from badata.data.data_manager import DataManager
from badata.i18n.i18n import get_language, tr
from badata_ui.catalog.detail import BaseDetailView
from badata_ui.catalog.presentation import get_unit_type_name
from badata_ui.catalog.unit.cards import UnitCards
from badata_ui.catalog.unit.charts import UnitCharts
from badata_ui.catalog.unit.configuration import UnitConfiguration
from badata_ui.catalog.unit.members import UnitMembers
from badata_ui.catalog.unit.options import UnitOptions
from badata_ui.catalog.unit.profiles import LoadoutChanges, PeerBars, UnitProfiles, local
from badata_ui.catalog.unit.sections import UnitSections
from badata_ui.catalog.unit.summary import ModelComparison, UnitSummary
from badata_ui.catalog.instruments import PlateArtwork
from badata_ui.chart_toolbar import ChartToolFlow
from badata_ui.catalog.cards import OrbitSection as CollapsibleSectionWidget
from badata_ui.layout_motion import DossierTabs
from badata_ui.motion import FadeIn
from badata_ui.record_artwork import RecordArtwork


class _LoadoutPanels(QWidget):
    def __init__(self, left, right):
        super().__init__()
        self.panels = QBoxLayout(QBoxLayout.TopToBottom, self)
        self.panels.setContentsMargins(0, 0, 0, 0)
        for panel in (left, right):
            self.panels.addWidget(panel, 1, Qt.AlignTop)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        wide = self.width() >= max(830, self.fontMetrics().height() * 47)
        self.panels.setDirection(QBoxLayout.LeftToRight if wide else QBoxLayout.TopToBottom)


class UnitDetailView(
        UnitConfiguration,
        UnitSections,
        UnitCards,
        UnitCharts,
        UnitMembers,
        UnitOptions,
        BaseDetailView):
    """单位详情视图，包含核心属性、武器炮塔、装甲、机动、传感器、配置选项等"""

    config_changed = Signal()
    dossier_page_changed = Signal(int)
    compare_loadout = Signal()
    battle_loadout = Signal()

    def __init__(self, dm: DataManager, parent=None, *, profiles=None):
        super().__init__(dm, parent)
        self._initializing = False
        self._temporary_loadout = False
        self.current_unit_id = None
        self.current_effective_unit_id = None
        self.current_selected_options = []
        self.profiles = profiles if profiles is not None else UnitProfiles(dm)

    @staticmethod
    def _insert_name_artwork(layout, index, kind, record):
        if record:
            artwork = RecordArtwork(max_size=(42, 20))
            artwork.setAttribute(Qt.WA_TransparentForMouseEvents)
            layout.insertWidget(index, artwork)
            artwork.set_record(kind, record)

    def _record_name_widget(self, label, kind, record):
        if not record:
            return label
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        self._insert_name_artwork(layout, 0, kind, record)
        layout.addWidget(label, 1)
        return row

    def _build_dossier(self):
        self.main_layout.setContentsMargins(10, 8, 10, 0)
        self.main_layout.setSpacing(7)
        header = QFrame()
        header.setObjectName("UnitDossierHeader")
        header.setProperty('orbit', 'hero')
        header_row = QHBoxLayout(header)
        header_row.setContentsMargins(8, 4, 8, 8)
        self._dossier_artwork = PlateArtwork()
        header_row.addWidget(self._dossier_artwork, 2)
        header_layout = QVBoxLayout()
        header_layout.setSpacing(3)
        header_row.addLayout(header_layout, 3)
        self._dossier_name = QLabel()
        self._dossier_name.setTextFormat(Qt.PlainText)
        self._dossier_name.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self._dossier_name.setWordWrap(True)
        self._dossier_name.setProperty('orbit', 'heroTitle')
        self._dossier_meta = QLabel()
        self._dossier_meta.setTextFormat(Qt.PlainText)
        self._dossier_meta.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self._dossier_meta.setWordWrap(True)
        self._dossier_meta.setProperty('orbit', 'heroMeta')
        header_layout.addWidget(self._dossier_name)
        header_layout.addWidget(self._dossier_meta)
        if isinstance(self.dm, DataManager) and hasattr(self.dm, '_table_resource_dir'):
            history = QPushButton(local('版本历史', 'History'))
            history.clicked.connect(self._show_version_history)
            header_layout.addWidget(history, 0, Qt.AlignLeft)
        self.main_layout.addWidget(header)

        self.dossier_tabs = DossierTabs()
        self.dossier_tabs.setDocumentMode(True)
        self.dossier_tabs.setUsesScrollButtons(True)
        self.dossier_tabs.tabBar().setExpanding(False)
        self.main_layout.addWidget(self.dossier_tabs, 1)
        self._dossier_pages = {}
        for key, title in (("overview", "总览"), ("armament", "武装"),
                           ("performance", "防护与机动"), ("technical", "技术字段")):
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QFrame.NoFrame)
            scroll.setSizeAdjustPolicy(QScrollArea.SizeAdjustPolicy.AdjustIgnored)
            scroll.setMinimumSize(0, 0)
            page = QWidget()
            layout = QVBoxLayout(page)
            layout.setContentsMargins(4, 7, 8, 6)
            layout.setSpacing(9)
            scroll.setWidget(page)
            self.dossier_tabs.addTab(scroll, local('单位配装', 'Loadout') if key == 'armament' else tr(title))
            self._dossier_pages[key] = layout
        self.dossier_tabs.currentChanged.connect(self.dossier_page_changed.emit)

    def _show_version_history(self):
        from badata_ui.shell.version_history import show_history
        show_history(self, self.dm, unit_id=self.current_unit_id)

    def _add_dossier_section(self, page, title, content, *, first=False):
        section = QFrame()
        section.setProperty('orbit', 'panel')
        layout = QVBoxLayout(section)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(4)
        heading = QLabel(title)
        heading.setObjectName("DossierSectionTitle")
        heading.setWordWrap(True)
        heading.setProperty('orbit', 'heading')
        layout.addWidget(heading)
        layout.addWidget(content)
        layout = self._dossier_pages[page]
        if first:
            layout.insertWidget(0, section)
        else:
            layout.addWidget(section)

    def _parameter_table(self, rows):
        """Compact label/value rows; read-only values stay selectable and copyable."""
        table = QWidget()
        grid = QFormLayout(table)
        grid.setContentsMargins(5, 0, 5, 0)
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(3)
        grid.setRowWrapPolicy(QFormLayout.WrapLongRows)
        grid.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        grid.setLabelAlignment(Qt.AlignLeft)
        fields = {}
        for key, title, value in rows:
            label = QLabel(title)
            label.setWordWrap(True)
            label.setProperty('orbit', 'meta')
            box = QWidget()
            layout = QHBoxLayout(box)
            layout.setContentsMargins(0, 0, 0, 0)
            display = tr("是") if value is True else tr("否") if value is False else value
            text = QLineEdit(str(display if display is not None else ""))
            text.setAccessibleName(title)
            text.setReadOnly(True)
            text.setFrame(False)
            text.setMinimumWidth(0)
            text.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
            if type(value) in (int, float):
                text.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            text.setStyleSheet("background: transparent; border: none; padding: 1px 4px;")
            layout.addWidget(text)
            grid.addRow(label, box)
            box.setObjectName(f"DossierField_{key}")
            fields[key] = box
        return table, fields

    def _update_dossier_header(self, unit, cost):
        self._displayed_config_cost = cost
        key = (unit.get('Id'), unit.get('ThumbnailFileName'), unit.get('PortraitFileName'))
        if getattr(self._dossier_artwork, 'current_key', None) != key:
            self._dossier_artwork.current_key = key
            self._dossier_artwork.set_record('unit', unit)
        self._dossier_name.setText(unit.get("HUDName") or unit.get("Name") or f"ID:{unit.get('Id')}")
        country = self.dm.get_name("Countries", unit.get("CountryId")) if unit.get("CountryId") else ""
        specs = (self.dm.get_name('Specializations', sid) for sid in sorted(self.profiles.specs[self.current_unit_id]))
        identity = f"01 / UNIT DOSSIER · {self.current_unit_id}"
        if unit.get('Id') != self.current_unit_id:
            identity += f" → {unit.get('Id')}"
        self._dossier_meta.setText("  ·  ".join(x for x in (
            identity, country, get_unit_type_name(unit),
            ' / '.join(filter(None, specs)), f"{tr('费用')} {cost}"
        ) if x))

    def render_unit(self, unit, *, loadouts=None):
        self.refresh_analysis = None
        self._initializing = True
        self.clear()
        self._build_dossier()
        self.unit_dps_chart_widget = None
        self.anti_tank_armor_chart = None
        self.ammo_perf_chart_layout = None
        self._armament_loaded = False

        u_id = unit.get("Id")
        self.current_unit_id = u_id
        self.current_effective_unit_id = u_id
        self.current_selected_options = []

        self.squad_members_container = QWidget()
        self.squad_members_layout = QVBoxLayout(self.squad_members_container)
        self.squad_members_layout.setContentsMargins(0, 0, 0, 0)
        self.squad_list_container = QWidget()
        self.squad_list_layout = QVBoxLayout(self.squad_list_container)
        self.squad_list_layout.setContentsMargins(0, 0, 0, 0)
        self.squad_members_layout.addWidget(self.squad_list_container)

        cost, refund, resurrect = self.dm.compute_unit_config_stats(u_id, self.dm.get_default_unit_options(u_id))
        self._update_dossier_header(unit, cost)
        overview, self._core_value_fields = self._parameter_table([
            ("Stealth", tr("隐蔽"), unit.get("Stealth", 1)),
            ("MaxStress", tr("最大压力"), unit.get("MaxStress", 1000)),
            ("InfantrySlots", tr("步兵槽位"), unit.get("InfantrySlots", 0)),
            ("UpkeepMultiplier", tr("维护倍率"), unit.get("UpkeepMultiplier", 1)),
            ("refund", tr("时间修正退还"), refund),
            ("resurrect", tr("阵亡冷却"), "—"),
        ])
        self._refund_field = self._core_value_fields.pop("refund")
        self._resurrect_field = self._core_value_fields.pop("resurrect")
        self._add_dossier_section("overview", tr("核心属性"), overview)
        from badata_ui.recovery_panel import RecoveryPanel
        self._recovery_panel = RecoveryPanel(self.dm)
        self._add_dossier_section("overview", tr("主动回收"), self._recovery_panel)

        physical, fields = self._parameter_table([
            ("Length", tr("长度 (M)"), unit.get("Length", 0)),
            ("Width", tr("宽度 (M)"), unit.get("Width", 0)),
            ("Height", tr("高度 (M)"), unit.get("Height", 0)),
            ("Weight", tr("重量 (KG)"), unit.get("Weight", 0)),
        ])
        self._core_value_fields.update(fields)
        self._add_dossier_section("performance", tr("尺寸与物理"), physical)

        technical, fields = self._parameter_table([
            (key, tr(title), unit.get(key, ""))
            for key, title in (("HUDName", "HUD名称"), ("Name", "内部名称"),
                               ("ModelFileName", "模型文件"), ("PortraitFileName", "肖像文件"),
                               ("ThumbnailFileName", "缩略图文件"), ("AudioPreset", "音频预设"))
        ] + [("DisplayInArmory", tr("军械库显示"), tr("是") if unit.get("DisplayInArmory", True) else tr("否"))])
        self._core_value_fields.update(fields)
        self._add_dossier_section("technical", tr("技术字段"), technical)
        other, fields = self._parameter_table([
            (key, self._translate_key(key), value) for key, value in unit.items()
            if key not in self._core_value_fields and not key.startswith('__')
        ])
        if fields:
            self._core_value_fields.update(fields)
            self._add_dossier_section("technical", local('其他单位参数', 'Other unit fields'), other)

        self._common_unit = unit
        self._common_parameters_container = QWidget()
        self._common_parameters_layout = QVBoxLayout(self._common_parameters_container)
        self._common_parameters_layout.setContentsMargins(0, 0, 0, 0)
        self._dossier_pages["technical"].addWidget(self._common_parameters_container)

        # ============ 3. 武器与炮塔系统 ============
        weapon_turret_container = QWidget()
        self.weapon_turret_layout = QVBoxLayout(weapon_turret_container)
        self.weapon_turret_layout.setContentsMargins(0, 0, 0, 0)
        self._add_dossier_section("armament", tr("武器与炮塔系统"), weapon_turret_container)

        # ============ 4. 装甲 ============
        armor_container = QWidget()
        self.armor_layout = QVBoxLayout(armor_container)
        self.armor_layout.setContentsMargins(0, 0, 0, 0)
        self._add_dossier_section("performance", tr("装甲"), armor_container)

        # ============ 5. 机动与飞行参数 ============
        mob_container = QWidget()
        self.mobility_layout = QVBoxLayout(mob_container)
        self.mobility_layout.setContentsMargins(0, 0, 0, 0)
        self._add_dossier_section("performance", tr("机动与飞行参数"), mob_container)

        # ============ 6. 传感器 ============
        sen_container = QWidget()
        self.sensor_layout = QVBoxLayout(sen_container)
        self.sensor_layout.setContentsMargins(0, 0, 0, 0)
        self._add_dossier_section("performance", tr("传感器"), sen_container)

        # ============ 7. 能力 ============
        ability_container = QWidget()
        self.ability_layout = QVBoxLayout(ability_container)
        self.ability_layout.setContentsMargins(0, 0, 0, 0)
        self._add_dossier_section("overview", tr("能力"), ability_container)

        # ============ 8. 装备配置选项 ============
        option_container = QWidget()
        option_layout = QVBoxLayout(option_container)
        option_layout.setContentsMargins(0, 0, 0, 0)

        self.dps_label = QLabel("")
        self.dps_label.setWordWrap(True)
        self.dps_label.setProperty('orbit', 'key')
        self._dossier_pages["overview"].insertWidget(1, self.dps_label)
        self._target_context = QLabel()
        self._target_context.setWordWrap(True)
        self._target_context.setProperty('orbit', 'meta')
        self._dossier_pages['overview'].insertWidget(2, self._target_context)

        self.dps_breakdown_container = QWidget()
        self.dps_breakdown_layout = QVBoxLayout(self.dps_breakdown_container)
        self.dps_breakdown_layout.setContentsMargins(0, 0, 0, 0)
        dps_section = CollapsibleSectionWidget(tr("DPS 计算明细"), self.dps_breakdown_container)
        dps_section.set_expanded(False)
        self._dossier_pages["overview"].insertWidget(3, dps_section)
        self._peer_bars = PeerBars()
        self._loadout_peers = PeerBars()
        self._loadout_links = QComboBox()
        self._loadout_links.setAccessibleName(local('关联武器与弹药', 'Weapons and ammunition'))
        self._loadout_links.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self._loadout_links.setMinimumContentsLength(12)
        self._weapon_jump, self._ammo_jump = QPushButton(local('查看武器', 'View weapon')), QPushButton(local('适配弹药', 'Compatible ammo'))
        self._weapon_jump.clicked.connect(lambda: self.request_navigate.emit('Weapons', self._loadout_links.currentData()[0]))
        self._ammo_jump.clicked.connect(lambda: self.request_navigate.emit('Ammunitions', self._loadout_links.currentData()[1]))
        self._add_dossier_section("overview", local('同类属性百分位', 'Category percentiles'),
                                  self._peer_bars)
        self._summary_panel = UnitSummary(self)
        self._dossier_pages['overview'].insertWidget(0, self._summary_panel)
        self._model_comparison = ModelComparison(self)
        model_scroll = QScrollArea()
        model_scroll.setWidgetResizable(True)
        model_scroll.setFrameShape(QFrame.NoFrame)
        model_scroll.setWidget(self._model_comparison)
        self.dossier_tabs.addTab(model_scroll, local('型号对比', 'Models'))

        modifications = self.dm.get_unit_modifications(u_id)
        self.option_combo_map = {}
        saved = self.dm.get_unit_option_state(u_id)
        chosen = None if saved is None else {opt['Id'] for opt in saved}
        self.option_detail_container = QWidget()
        self.option_detail_layout = QVBoxLayout(self.option_detail_container)
        self.option_detail_layout.setContentsMargins(0, 0, 0, 0)
        detail_section = CollapsibleSectionWidget(tr("配置详情"), self.option_detail_container)
        detail_section.set_expanded(False)
        option_layout.addWidget(detail_section)

        if not modifications:
            no_mod = QLabel(tr("未定义改装槽位。"))
            no_mod.setProperty('orbit', 'meta')
            option_layout.addWidget(no_mod)
        else:
            for mod in modifications:
                mod_id = mod.get("Id")
                options = self.dm.get_modification_options(mod_id)
                if not options:
                    continue
                mod_layout = QHBoxLayout()
                mod_label = QLabel(f"{mod.get('Name', tr('默认改装'))}:")
                mod_label.setWordWrap(True)
                mod_label.setProperty('orbit', 'meta')
                mod_layout.addWidget(mod_label)
                combo = QComboBox()
                combo.setAccessibleName(mod.get("Name") or tr("默认改装"))
                combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
                combo.setMinimumContentsLength(10)
                combo.addItem(tr("无 (None)"), None)
                for opt in options:
                    opt_name = opt.get("Name") or f"{tr('配置 ')}{opt.get('Id')}"
                    combo.addItem(opt_name, opt)
                default_index = 1
                for i, opt in enumerate(options):
                    if opt.get("IsDefault", False):
                        default_index = i + 1
                        break
                if chosen is not None:
                    default_index = next((i for i, opt in enumerate(options, 1) if opt['Id'] in chosen), 0)
                combo.setCurrentIndex(default_index)
                self.option_combo_map[combo] = options
                combo.currentIndexChanged.connect(self._update_option_details)
                mod_layout.addWidget(combo, 1)
                option_layout.addLayout(mod_layout)

            if not self.option_combo_map:
                no_mod = QLabel(tr("未找到实例化的配置选项。"))
                no_mod.setProperty('orbit', 'meta')
                option_layout.addWidget(no_mod)

        self._config_changes = QLabel()
        self._config_changes.setTextFormat(Qt.PlainText)
        self._config_changes.setWordWrap(True)
        self._config_changes.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
        self._config_feedback = FadeIn(self._config_changes)
        option_layout.addWidget(self._config_changes)
        self._config_links = QWidget()
        self._config_links_flow = ChartToolFlow(self._config_links)
        option_layout.addWidget(self._config_links)
        self._config_links.hide()
        self._config_changes.hide()
        if self.option_combo_map:
            bar = QHBoxLayout()
            self._ab_buttons = {}
            for slot in ('A', 'B'):
                button = QPushButton(slot)
                button.setCheckable(True)
                button.setAutoExclusive(True)
                button.clicked.connect(lambda checked=False, key=slot: self._switch_loadout(key))
                self._ab_buttons[slot] = button
                bar.addWidget(button)
            self._ab_buttons['A'].setChecked(True)
            reset = QPushButton('Restore original' if get_language() == 'en' else '恢复原配置')
            reset.clicked.connect(lambda: self._switch_loadout(self._ab_active, restore=True))
            bar.addWidget(reset)
            option_layout.insertLayout(0, bar)
            self._ab_summary = QLabel()
            self._ab_summary.setWordWrap(True)
            self._ab_summary.setTextFormat(Qt.PlainText)
            option_layout.insertWidget(1, self._ab_summary)
            self._ab_summary.setProperty('orbit', 'meta')
            self._loadout_delta = LoadoutChanges()
            option_layout.addWidget(self._loadout_delta)
            self._ab_active = 'A'
            self._update_option_details()
            self._ab_original = tuple(combo.currentIndex() for combo in self.option_combo_map)
            self._ab_choices = dict.fromkeys(('A', 'B'), self._ab_original)
            self._ab_baseline = self._loadout_values()
            self._ab_readings = {slot: self._ab_baseline.copy() for slot in ('A', 'B')}
            if loadouts is not None:
                self._restore_loadouts(loadouts)
            self._refresh_loadout_summary()
        else:
            self._update_selected_squad_members()
            self._update_equipment_sections()
            self._update_common_parameters()
            self._update_condition_parameters()

        links = QFrame()
        links.setProperty('orbit', 'strip')
        link_layout = QVBoxLayout(links)
        link_layout.addWidget(self._loadout_links)
        actions = ChartToolFlow()
        actions.addWidget(self._weapon_jump)
        actions.addWidget(self._ammo_jump)
        if self.in_catalog:
            compare = QPushButton(local('对比配装', 'Compare'))
            compare.setProperty('orbit', 'primary')
            compare.clicked.connect(lambda: self.compare_loadout.emit())
            actions.addWidget(compare)
            battle = QPushButton(local('模拟战斗', 'Battle'))
            battle.clicked.connect(lambda: self.battle_loadout.emit())
            actions.addWidget(battle)
        link_layout.addLayout(actions)
        self._dossier_pages['armament'].insertWidget(0, links)
        rankings = QWidget()
        rankings_layout = QVBoxLayout(rankings)
        rankings_layout.setContentsMargins(0, 0, 0, 0)
        title = QLabel(local('同类属性百分位', 'Category percentiles'))
        title.setProperty('orbit', 'heading')
        rankings_layout.addWidget(title)
        rankings_layout.addWidget(self._loadout_peers)
        self._add_dossier_section("armament", tr("装备配置选项"),
                                  _LoadoutPanels(option_container, rankings), first=True)
        self.dossier_tabs.currentChanged.connect(self._populate_armament)

        # ============ 9. 小队编制成员 ============
        squad_container = QWidget()
        squad_layout = QVBoxLayout(squad_container)
        squad_layout.setContentsMargins(0, 0, 0, 0)
        squad_layout.addWidget(self.squad_members_container)
        self._add_dossier_section("overview", tr("小队编制成员"), squad_container)

        # ============ 提示 ============
        if any(self.dm.get_squad_member_change_info(opt) or self.dm.get_option_unit_replacement(opt)[0] > 0
               for mod in modifications for opt in self.dm.get_modification_options(mod.get("Id"))):
            hint = QLabel(tr("提示：部分配置选项会更改上方的小队编制，详见“装备配置选项”卡片。"))
            hint.setProperty('orbit', 'meta')
            hint.setWordWrap(True)
            self._dossier_pages["overview"].addWidget(hint)

        for key, layout in self._dossier_pages.items():
            if key != 'armament':
                layout.addStretch()
        from badata_ui.charts.workbench import dossier
        dossier(self, 'Units', unit)
        self._initializing = False
        self.dossier_page_changed.emit(self.dossier_tabs.currentIndex())

    def _populate_armament(self, index):
        if index != 1 or self._armament_loaded:
            return
        self._armament_loaded = True
        self._update_weapon_turret_section(self.current_effective_unit_id)
        if self.dm.id_maps['Units'][self.current_unit_id].get('Type') == 2:
            self._add_unit_dps_chart_section()
            self._add_anti_tank_armor_chart_section()
        else:
            self._add_ammo_performance_chart_section()
        self._dossier_pages['armament'].addStretch()

    def _refresh_loadout_links(self):
        previous = self._loadout_links.currentData()
        self._loadout_links.clear()
        pairs = self.dm.get_unit_weapons_and_ammo_all(self.current_effective_unit_id, self.current_selected_options)
        seen = set()
        for pair in pairs:
            weapon, ammo = pair.get('weapon'), pair.get('ammo')
            if not weapon or not ammo:
                continue
            key = (weapon['Id'], ammo['Id'])
            if key in seen:
                continue
            seen.add(key)
            label = '   /   '.join(f"{row.get('HUDName') or row.get('Name')}  #{row['Id']}" for row in (weapon, ammo))
            self._loadout_links.addItem(label, key)
            if key == previous:
                self._loadout_links.setCurrentIndex(self._loadout_links.count() - 1)
        for widget in (self._loadout_links, self._weapon_jump, self._ammo_jump):
            widget.setVisible(bool(seen))
