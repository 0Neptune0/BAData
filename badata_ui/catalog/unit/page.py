from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox, QFormLayout, QFrame, QHBoxLayout, QLabel, QLineEdit, QScrollArea, QSizePolicy,
    QVBoxLayout, QWidget,
)
from badata.data.data_manager import DataManager
from badata.i18n.i18n import tr
from badata_ui.catalog.detail import BaseDetailView
from badata_ui.catalog.presentation import get_unit_type_name
from badata_ui.catalog.unit.cards import UnitCards
from badata_ui.catalog.unit.charts import UnitCharts
from badata_ui.catalog.unit.configuration import UnitConfiguration
from badata_ui.catalog.unit.members import UnitMembers
from badata_ui.catalog.unit.options import UnitOptions
from badata_ui.catalog.unit.sections import UnitSections
from badata_ui.chart_toolbar import ChartToolFlow
from badata_ui.common.widgets import CollapsibleSectionWidget
from badata_ui.layout_motion import DossierTabs
from badata_ui.motion import FadeIn
from badata_ui.record_artwork import RecordArtwork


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

    def __init__(self, dm: DataManager, parent=None):
        super().__init__(dm, parent)
        self._initializing = False
        self.current_unit_id = None
        self.current_effective_unit_id = None
        self.current_selected_options = []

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
        header.setStyleSheet("QFrame#UnitDossierHeader { border-bottom: 1px solid #46545B; }")
        header_row = QHBoxLayout(header)
        header_row.setContentsMargins(8, 4, 8, 8)
        self._dossier_artwork = RecordArtwork()
        header_row.addWidget(self._dossier_artwork)
        header_layout = QVBoxLayout()
        header_layout.setSpacing(3)
        header_row.addLayout(header_layout, 1)
        self._dossier_name = QLabel()
        self._dossier_name.setTextFormat(Qt.PlainText)
        self._dossier_name.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self._dossier_name.setWordWrap(True)
        self._dossier_name.setStyleSheet("color: #E8E1D2; font-size: 22px; font-weight: bold; background: transparent;")
        self._dossier_meta = QLabel()
        self._dossier_meta.setTextFormat(Qt.PlainText)
        self._dossier_meta.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self._dossier_meta.setWordWrap(True)
        self._dossier_meta.setStyleSheet("color: #b8c4cc; font-size: 12px; background: transparent;")
        header_layout.addWidget(self._dossier_name)
        header_layout.addWidget(self._dossier_meta)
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
            self.dossier_tabs.addTab(scroll, tr(title))
            self._dossier_pages[key] = layout

    def _add_dossier_section(self, page, title, content, *, first=False):
        section = QWidget()
        layout = QVBoxLayout(section)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        heading = QLabel(title)
        heading.setObjectName("DossierSectionTitle")
        heading.setWordWrap(True)
        heading.setStyleSheet("color: #E8E1D2; font-size: 14px; font-weight: bold;"
                              " border-bottom: 1px solid #46545B; padding: 4px 5px;")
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
            label.setStyleSheet("color: #b8c4cc; font-size: 12px; background: transparent;")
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
            text.setStyleSheet("background: transparent; border: none; padding: 1px 4px; color: #E8E1D2;")
            layout.addWidget(text)
            grid.addRow(label, box)
            box.setObjectName(f"DossierField_{key}")
            fields[key] = box
        return table, fields

    def _update_dossier_header(self, unit, cost):
        self._displayed_config_cost = cost
        self._dossier_artwork.set_record('unit', unit)
        self._dossier_name.setText(unit.get("HUDName") or unit.get("Name") or f"ID:{unit.get('Id')}")
        country = self.dm.get_name("Countries", unit.get("CountryId")) if unit.get("CountryId") else ""
        self._dossier_meta.setText("  ·  ".join(x for x in (
            country, get_unit_type_name(unit), f"{tr('费用')} {cost}", f"ID {self.current_unit_id}"
        ) if x))

    def render_unit(self, unit):
        self._initializing = True
        self.clear()
        self._build_dossier()
        self.unit_dps_chart_widget = None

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
        self.dps_label.setStyleSheet("color: #F2A900; font-size: 13px; font-weight: bold; padding: 3px 5px;")
        self._dossier_pages["overview"].insertWidget(1, self.dps_label)

        self.dps_breakdown_container = QWidget()
        self.dps_breakdown_layout = QVBoxLayout(self.dps_breakdown_container)
        self.dps_breakdown_layout.setContentsMargins(0, 0, 0, 0)
        dps_section = CollapsibleSectionWidget(tr("DPS 计算明细"), self.dps_breakdown_container)
        self._dossier_pages["overview"].insertWidget(2, dps_section)

        modifications = self.dm.get_unit_modifications(u_id)
        self.option_combo_map = {}
        self.option_detail_container = QWidget()
        self.option_detail_layout = QVBoxLayout(self.option_detail_container)
        self.option_detail_layout.setContentsMargins(0, 0, 0, 0)
        detail_section = CollapsibleSectionWidget(tr("配置详情"), self.option_detail_container)
        detail_section.set_expanded(False)
        option_layout.addWidget(detail_section)

        if not modifications:
            no_mod = QLabel(tr("未定义改装槽位。"))
            no_mod.setStyleSheet("color: #777777; font-style: italic; padding: 4px;")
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
                mod_label.setStyleSheet("color: #ffffff; font-weight: bold;")
                mod_layout.addWidget(mod_label)
                combo = QComboBox()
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
                combo.setCurrentIndex(default_index)
                self.option_combo_map[combo] = options
                combo.currentIndexChanged.connect(self._update_option_details)
                mod_layout.addWidget(combo, 1)
                option_layout.addLayout(mod_layout)

            if not self.option_combo_map:
                no_mod = QLabel(tr("未找到实例化的配置选项。"))
                no_mod.setStyleSheet("color: #777777; font-style: italic; padding: 4px;")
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
            self._update_option_details()
        else:
            self._update_selected_squad_members()
            self._update_equipment_sections()
            self._update_common_parameters()
            self._update_condition_parameters()

        self._add_dossier_section("armament", tr("装备配置选项"), option_container, first=True)
        if unit.get("Type") == 2:
            self._add_unit_dps_chart_section()
            self._add_anti_tank_armor_chart_section()
        else:
            self._add_ammo_performance_chart_section()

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
            hint.setStyleSheet("color: #aaaaaa; font-style: italic; padding: 4px;")
            hint.setWordWrap(True)
            self._dossier_pages["overview"].addWidget(hint)

        for layout in self._dossier_pages.values():
            layout.addStretch()
        self._initializing = False
