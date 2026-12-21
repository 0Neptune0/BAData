import math
import re
from PySide6.QtCore import QPointF, Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QHeaderView, QLabel, QPushButton, QScrollArea, QTabWidget, QTableWidgetItem,
    QVBoxLayout, QWidget,
)
from badata.i18n import i18n
from badata.i18n.i18n import get_language, tr
from badata_ui.catalog.detail import BaseDetailView
from badata_ui.chart_toolbar import ChartToolFlow
from badata_ui.compare_matrix import FrozenCompareTable
from badata_ui.common.static_copy import caption
from badata_ui.comparison.artwork import _COMPARE_THUMBNAIL_SIZE
from badata_ui.comparison.tables import CompareCellDelegate, CompareTableHeader
from badata_ui.record_artwork import ArtworkIcons
from badata_ui.shell.detachable_tabs import DetachableTabWidget
from badata_ui.theme import COMPARE_TABLE_STYLE


class ComparisonSummary:
    """comparison / summary behavior for CompareDialog."""

    def _field_value(self, item, field):
        """统一读取对比字段，兼容字段名和带 dm 参数的计算函数。"""
        try:
            value = field[0](item, self.dm) if callable(field[0]) else item.get(field[0], "")
        except Exception:
            value = "—"
        return value

    @staticmethod
    def _numeric_value(value):
        if isinstance(value, bool):
            return None
        try:
            number = float(value)
        except (TypeError, ValueError):
            return None
        return number if math.isfinite(number) else None

    @staticmethod
    def _pin_reading(table, row, base_column):
        label = table.item(row, 0)
        value = table.item(row, base_column + 1).data(Qt.UserRole + 1) if base_column is not None else None
        label.setData(Qt.UserRole + 4, f"{tr('基准')} · {value}" if value is not None else None)

    @staticmethod
    def _set_matrix_delta(cell, baseline):
        raw = cell.data(Qt.UserRole + 1)
        value = cell.data(Qt.UserRole + 2)
        delta = None
        tooltip = raw
        if baseline is not None and value is not None:
            change = round(value - baseline, 8)
            delta = f'{change:+.6g}' if change else '0'
            tooltip = '\n'.join((tr('原值：{value}').format(value=raw),
                                 tr('相对基准变化：{value}').format(value=delta),
                                 tr('数值为相对基准的变化。')))
        # The delegate displays two lines; native selection copying still uses DisplayRole.
        cell.setData(Qt.UserRole + 3, delta)
        cell.setText(raw if delta is None else f'{raw}  ({delta})')
        cell.setToolTip(tooltip)

    def _create_summary_table(self, fields):
        """创建可读性更好的参数矩阵，并对每行极值进行轻量高亮。"""
        table = FrozenCompareTable(len(fields), len(self.items) + 1)
        table.setAlternatingRowColors(True)
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        table.currentCellChanged.connect(lambda _row, column, _old_row, _old_column:
                                         self._highlight_chart_for_cell(column))
        table.setStyleSheet(COMPARE_TABLE_STYLE)
        table.setHorizontalHeader(CompareTableHeader(Qt.Horizontal, table))
        table.setItemDelegate(CompareCellDelegate(table))
        # Size rows after population; otherwise every item update can trigger a full resize pass.
        table.verticalHeader().setSectionResizeMode(QHeaderView.Fixed)
        base_column = next((i for i, item in enumerate(self.items) if self._entry_key(item) == self.baseline_key), None)
        headers = [tr("参数")]
        for i, item in enumerate(self.items):
            name = self._display_name(item)
            headers.append(name + "  ▾")
        table.setHorizontalHeaderLabels(headers)
        if base_column is not None:
            baseline = table.horizontalHeaderItem(base_column + 1)
            baseline.setData(Qt.UserRole, 'baseline')
            baseline.setText(f"{tr('基准')} · {baseline.text()}")
        icons = ArtworkIcons(table)
        for column, (name, item) in enumerate(zip(headers[1:], self.items), 1):
            heading = table.horizontalHeaderItem(column)
            heading.setToolTip(name + "\n" + tr("列操作"))
            kind, record = self._comparison_artwork(item)
            if kind is not None:
                icons.request(kind, record, heading.setIcon, size=_COMPARE_THUMBNAIL_SIZE)
        table.setVerticalHeaderLabels([self._short_field_label(label) for _, label in fields])
        header = table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.Interactive)
        header.setSectionsClickable(True)
        header.sectionClicked.connect(lambda column: self._column_menu(
            header, column, header.mapToGlobal(QPointF(header.sectionViewportPosition(column), header.height()).toPoint())))
        em = table.fontMetrics().horizontalAdvance("M")
        table.setColumnWidth(0, max(168, 15 * em))
        for column in range(1, len(headers)):
            table.setColumnWidth(column, max(145, 12 * em))
        table.verticalHeader().setVisible(False)
        table.setMinimumHeight(130)

        for row, field in enumerate(fields):
            values = [self._field_value(item, field) for item in self.items]
            numeric = [self._numeric_value(value) for value in values]
            base = numeric[base_column] if base_column is not None else None
            # 不仅比较数值极值，字符串、布尔值和缺失值也要能看出差异。
            normalized = [number if number is not None else "" if value in (None, "", "—")
                          else str(value).strip() for value, number in zip(values, numeric)]
            has_difference = len(set(normalized)) > 1
            label_item = QTableWidgetItem(
                ("◆  " if has_difference else "") + self._short_field_label(field[1])
            )
            if has_difference:
                label_item.setData(Qt.UserRole, "different")
                label_font = label_item.font()
                label_font.setBold(True)
                label_item.setFont(label_font)
            label_item.setToolTip(f"{self._short_field_label(field[1])}\n{field[1]}")
            table.setItem(row, 0, label_item)
            for column, (value, numeric_value) in enumerate(zip(values, numeric), 1):
                if isinstance(value, float):
                    text = f"{value:.2f}"
                else:
                    text = str(value) if value not in (None, "") else "—"
                cell = QTableWidgetItem()
                cell.setTextAlignment((Qt.AlignRight if numeric_value is not None else Qt.AlignLeft) | Qt.AlignVCenter)
                state = "missing" if value in (None, "", "—") else None
                cell.setData(Qt.UserRole, state)
                cell.setData(Qt.UserRole + 1, tr('未提供') if state else text)
                cell.setData(Qt.UserRole + 2, numeric_value)
                self._set_matrix_delta(cell, base if column - 1 != base_column else None)
                if has_difference:
                    cell_font = cell.font()
                    cell_font.setBold(True)
                    cell.setFont(cell_font)
                table.setItem(row, column, cell)
            self._pin_reading(table, row, base_column)
        table.verticalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        table.enable_frozen_column()
        return table

    @staticmethod
    def _short_field_label(label):
        """压缩对比行标题，并将数据字段转换为简短中文术语。"""
        if get_language() == "en":
            parts = [part.strip() for part in str(label).split(" / ") if part.strip()]
            if not parts:
                return str(label)
            last = i18n.prettify_key(tr(parts[-1]))
            if len(parts) >= 3:
                return f"{tr(parts[-2])} \u00b7 {last}"
            return last
        translations = {
            "IsDefault": "默认", "ArmorValue": "装甲值", "MaxHealthPoints": "生命",
            "Name": "名称", "HUDName": "显示名", "Id": "编号", "ModelFileName": "模型",
            "HeatArmorFront": "前抗破", "HeatArmorRear": "后抗破", "HeatArmorSides": "侧抗破",
            "HeatArmorTop": "顶抗破", "KinArmorFront": "前抗穿", "KinArmorRear": "后抗穿",
            "KinArmorSides": "侧抗穿", "KinArmorTop": "顶抗穿", "Weight": "重量",
            "MaxCrossCountrySpeed": "越野速", "MaxSpeedRoad": "公路速", "MaxSpeedReverse": "倒车速",
            "MaxSpeedWater": "水上速", "Acceleration": "加速度", "TurnRate": "转向速",
            "Agility": "机动性", "ClimbRate": "爬升率", "IsAmphibious": "两栖",
            "IsAirDroppable": "可空投", "IsChangeAltitude": "可变高度", "LoiteringTime": "盘旋时间",
            "IsAfterburner": "加力", "AfterBurningLoiteringTime": "加力盘旋",
            "FlyPresetId": "飞行预设", "OpticsGround": "地面视野", "OpticsLowAltitude": "低空视野",
            "OpticsHighAltitude": "高空视野", "ModelFileName": "模型", "ECMAccuracyMultiplier": "ECM修正",
            "条件": "条件",
            "HeavyLiftWeight": "吊运重量", "IsDefault": "默认", "IsAirDroppable": "可空投",
            "IsAmphibious": "两栖", "IsRadarDependent": "依赖雷达", "IsVerticalLauncher": "垂发",
            "CanHeal": "可治疗", "CanRepair": "可维修", "CanResupply": "可补给",
            "SupplyPointCost": "补给消耗", "SupplyTargetsMask": "补给目标",
            "RadarOpticsModifier": "雷达视野修正", "WeaponRangeModifier": "武器射程修正",
            "MaxSpeed": "最高速", "MinSpeed": "最低速", "AfterburnSpeed": "加力速",
            "CornerSpeed": "转弯速", "AfterburnCornerSpeed": "加力转弯速",
            "Deceleration": "减速度", "AfterburnerAcceleration": "加力加速",
            "AfterburnerDeceleration": "加力减速", "MinSpeedYaw": "低速偏航",
            "MaxSpeedYaw": "高速偏航", "AfterburnYaw": "加力偏航", "MaxRoll": "最大横滚",
            "IsRadar": "雷达", "RadarLowAltOpticsModifier": "低空视野修正",
            "RadarHighAltOpticsModifier": "高空视野修正", "RadarLowAltWeaponRangeModifier": "低空射程修正",
            "RadarHighAltWeaponRangeModifier": "高空射程修正", "RadarSwitchCooldown": "雷达切换冷却",
            "IsRadarStatic": "固定雷达", "IsLaserDesignator": "激光指示",
            "LaserMaxRange": "激光距离", "LaserUsableInMove": "移动激光", "IsSmoke": "烟雾",
            "SmokeCooldown": "烟雾冷却", "IsAPS": "主动防护", "APSQuantity": "拦截次数",
            "APSCooldown": "拦截冷却", "IsDecoy": "诱饵", "DecoyQuantity": "诱饵数量",
            "DecoyDuration": "诱饵持续", "DecoyCooldown": "诱饵冷却", "CanHeal": "可治疗",
            "CanRepair": "可维修", "CanResupply": "可补给", "ResupplyRadius": "补给范围",
            "IsSneakAbility": "潜行", "SneakCoverBonus": "潜行掩体加成",
            "SneakVehicleSpeedMultiplier": "潜行速度倍率", "IsArtilleryAutoFire": "火炮自动射击",
        }
        parts = [part.strip() for part in str(label).split(" / ") if part.strip()]
        if not parts:
            return str(label)
        last = parts[-1]
        translated = translations.get(last) or BaseDetailView.FIELD_TRANSLATIONS.get(last)
        if not translated:
            # 对遗留英文键做可读化处理，避免直接显示连写字段名。
            translated = re.sub(r"(?<!^)([A-Z])", r" \1", last).replace("Id", " ID").strip()
        if len(parts) >= 3:
            # 能力名称是必要上下文；参数名使用短译名。
            return f"{parts[-2]} · {translated}"
        return translated

    def _create_summary_sections(self, fields):
        """将核心参数按模块拆分，保留逐行比较但限制单个区域的纵向长度。"""
        sections = []
        section_map = {}
        section_names = {
            tr("基础"): tr("基础参数"),
            tr("装甲"): tr("装甲参数"),
            tr("机动"): tr("机动参数"),
            tr("传感器"): tr("传感器参数"),
            tr("能力"): tr("能力参数"),
        }

        for field in fields:
            label = field[1]
            section_key = label.split(" / ", 1)[0] if " / " in label else tr("基础")
            if section_key not in section_map:
                section_map[section_key] = []
                sections.append(section_key)
            section_map[section_key].append(field)

        tabs = DetachableTabWidget()
        tabs.setDocumentMode(True)
        tabs.setTabPosition(QTabWidget.North)
        tabs.setMinimumHeight(165)
        self.summary_page_layouts = {}
        for section_key in sections:
            table = self._create_summary_table(section_map[section_key])
            self.summary_tables[section_key] = table
            page = QWidget()
            page_layout = QVBoxLayout(page)
            page_layout.setContentsMargins(6, 6, 6, 6)
            summary = QWidget(page)
            summary_flow = ChartToolFlow(summary)
            summary_flow.addWidget(QLabel(tr('定位参数行：')))
            for missing in (False, True):
                button = QPushButton(summary)
                button.setToolTip(tr('跳到下一可见匹配行。'))
                button.clicked.connect(lambda checked=False, table=table, missing=missing:
                                       self._locate_matrix_summary(table, missing))
                summary_flow.addWidget(button)
                table.setProperty('missingSummary' if missing else 'differenceSummary', button)
            copy_reading = QPushButton(tr('复制读数及条件'))
            copy_reading.setToolTip(tr('复制当前读数及其条件；Ctrl+C 仅复制所选单元格。'))
            copy_reading.setEnabled(False)
            copy_reading.clicked.connect(lambda checked=False, table=table: self._copy_compare_reading(table))
            table.setProperty('copyReading', copy_reading)
            table.currentCellChanged.connect(lambda _r, _c, _pr, _pc, table=table: self._update_copy_reading(table))
            summary_flow.addWidget(copy_reading)
            for label, descending in ((('按选中行 ↑', 'Row ↑'), False), (('按选中行 ↓', 'Row ↓'), True),
                                      (('原顺序', 'Original order'), None)):
                sort = QPushButton(caption(label), autoDefault=False)
                sort.setToolTip(caption(('按选中参数排列各页对比列，缺失值排在末尾。更改配装后恢复原顺序。',
                                         'Sort all matrices by this field. Missing values go last. Editing a loadout resets the order.')))
                sort.clicked.connect(lambda checked=False, t=table, desc=descending: self._order_columns(t, desc))
                summary_flow.addWidget(sort)
            page_layout.addWidget(summary)
            if self.data_key == "Units" and section_key == tr("传感器"):
                self.condition_selector = self._create_condition_selector(("radar_on",))
                page_layout.addWidget(self.condition_selector)
            elif self.data_key == "Units" and section_key == tr("机动"):
                page_layout.addWidget(self._create_condition_selector(("low_altitude", "forest")))
            page_layout.addWidget(table, 1)
            self.summary_page_layouts[section_key] = page_layout
            tabs.addTab(page, section_names.get(section_key, section_key))
        if self.data_key == "Units":
            # 个别单位没有关联装甲或机动记录，页签仍需能承载相应性能图。
            for section_key, title in ((tr("装甲"), tr("装甲参数")), (tr("机动"), tr("机动参数"))):
                if section_key in self.summary_page_layouts:
                    continue
                page = QWidget()
                scroll = QScrollArea()
                scroll.setWidgetResizable(True)
                content = QWidget()
                content_layout = QVBoxLayout(content)
                self.summary_page_layouts[section_key] = content_layout
                scroll.setWidget(content)
                page_layout = QVBoxLayout(page)
                page_layout.addWidget(scroll)
                tabs.addTab(page, title)
            tabs.addTab(self._create_unit_weapon_compare(), tr("武器对比"))
            tabs.addTab(self._create_unit_ability_compare(), tr("能力对比"))
        return tabs
