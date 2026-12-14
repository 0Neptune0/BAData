from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFrame, QGroupBox, QLabel, QLayout, QLineEdit, QMenu, QScrollArea,
    QSlider, QTabBar, QVBoxLayout, QWidget,
)
from badata.i18n.i18n import tr
from badata_ui.catalog.presentation import parse_armor
from badata_ui.chart_toolbar import ChartParameterGroup, ChartToolFlow
from badata_ui.trajectory_charts import mounted_chart_ammunition


class ComparisonChartTabs:
    """comparison / chart tabs behavior for CompareDialog."""

    def _get_chart_options(self):
        options = []
        items = self.items
        if self.data_key == "Units":
            options.append((tr("单位爆发DPS柱状图"), "unit_burst_bar"))
            options.append((tr("单位持续DPS柱状图"), "unit_sustained_bar"))
            if any(item.get("Type") != 2 for item in items):
                options.append((tr("单位抗性 / 所需弹药数量"), "unit_resistance"))
            if items:
                options.append((tr("总 DPS 随距离变化"), "dps_distance"))
            if any(self._unit_has_ammo_data(item) for item in items):
                options.append((tr("弹药性能随距离变化"), "ammo_perf"))
                options.append((tr("弹药伤害随厚度变化"), "armor_damage"))
            if self._has_air_units(items):
                options.extend(((tr("转弯半径比较图"), "turn_radius"),
                                (tr("转弯时间比较图"), "turn_time"),
                                (tr("转弯半径圆弧图"), "turn_arc")))
            if any(self._unit_has_ammo_data(item) for item in items):
                options.append((tr("武器攻击距离图"), "weapon_range"))
            mounted = self._mounted_chart_loadouts()
            for label, mode in (("挂载弹药包线图", "envelope"), ("挂载弹药轨迹图", "trajectory")):
                if any(mounted_chart_ammunition(pairs, mode) for _, _, _, pairs in mounted):
                    options.append((tr(label), f"mounted_{mode}"))
            if any(mounted_chart_ammunition(pairs, "trajectory") for _, _, _, pairs in mounted):
                options.append((tr("弹药轨迹叠加图"), "trajectory_overlay"))
        elif self.data_key == "Weapons":
            options.append((tr("武器爆发DPS柱状图"), "weapon_burst_bar"))
            options.append((tr("武器持续DPS柱状图"), "weapon_sustained_bar"))
            options.append((tr("弹药穿深随距离变化"), "penetration_distance"))
            options.append((tr("弹药性能随距离变化"), "ammo_perf"))
            options.append((tr("弹药伤害随厚度变化"), "armor_damage"))
            options.append((tr("武器攻击距离图"), "weapon_range"))
        elif self.data_key == "Ammunitions":
            options.append((tr("弹药对步兵伤害柱状图"), "ammo_damage_bar"))
            options.append((tr("弹药地面穿深柱状图"), "ammo_penetration_bar"))
            options.append((tr("弹药穿深随距离变化"), "penetration_distance"))
            options.append((tr("弹药性能随距离变化"), "ammo_perf"))
            options.append((tr("弹药伤害随距离变化 (抗穿/抗破)"), "armor_damage"))
            if mounted_chart_ammunition([{"ammo": item} for item in items], "envelope"):
                options.append((tr("弹药包线图"), "mounted_envelope"))
            if mounted_chart_ammunition([{"ammo": item} for item in items], "trajectory"):
                options.append((tr("弹药轨迹叠加图"), "trajectory_overlay"))
        return options

    def _unit_has_ammo_data(self, unit):
        weapon_pairs = self.dm.get_unit_weapons_and_ammo_all(unit.get("Id"), self._entry_options(unit))
        return len(weapon_pairs) > 0

    def _unit_has_at_weapons(self, unit):
        AT_WEAPON_TYPES = {62, 63, 80, 81, 89}
        weapon_pairs = self.dm.get_unit_weapons_and_ammo_all(unit.get("Id"))
        return any(pair["weapon"].get("Type") in AT_WEAPON_TYPES for pair in weapon_pairs if pair.get("ammo"))

    def _has_air_units(self, items):
        for item in items:
            u_type = item.get("Type")
            if u_type in (8, 16):
                return True
        return False

    def _install_chart_add_tab(self):
        """在图表标签栏放置常驻的“添加标签页”入口。"""
        add_page = QWidget()
        add_layout = QVBoxLayout(add_page)
        add_layout.setContentsMargins(12, 12, 12, 12)
        hint = QLabel(tr("点击「添加标签页」选择要显示的图表"))
        hint.setStyleSheet("color: #87949A; font-style: italic;")
        hint.setAlignment(Qt.AlignCenter)
        add_layout.addWidget(hint)
        add_layout.addStretch()
        # 标记为常驻页：不可拖出、不可关闭，点击时弹出添加菜单。
        add_page.is_add_tab = True
        add_page.detach_pinned = True
        add_page.chart_type = "__add__"
        self.chart_tabs.insertTab(0, add_page, tr("＋ 添加标签页"))
        self.chart_tabs.setCurrentIndex(0)
        # “添加标签页”常驻，不提供关闭按钮。
        tab_bar = self.chart_tabs.tabBar()
        tab_bar.setTabButton(0, QTabBar.RightSide, None)
        tab_bar.setTabButton(0, QTabBar.LeftSide, None)

    def _chart_add_tab_index(self):
        for i in range(self.chart_tabs.count()):
            if getattr(self.chart_tabs.widget(i), "is_add_tab", False):
                return i
        return -1

    def _on_chart_tab_clicked(self, index):
        # 点击“添加标签页”常驻标签即弹出可添加的图表列表。
        if getattr(self.chart_tabs.widget(index), "is_add_tab", False):
            self._show_add_chart_menu()

    def _show_add_chart_menu(self):
        added = {ctype for ctype in
                 (getattr(self.chart_tabs.widget(i), "chart_type", None)
                  for i in range(self.chart_tabs.count()))
                 if ctype and ctype != "__add__"}
        menu = QMenu(self)
        available = [(label, ctype) for label, ctype in self.chart_options if ctype not in added]
        if available:
            for label, chart_type in available:
                action = menu.addAction(label)
                action.setData(chart_type)
        else:
            action = menu.addAction(tr("已添加全部可用图表"))
            action.setEnabled(False)
        tab_bar = self.chart_tabs.tabBar()
        add_index = self._chart_add_tab_index()
        if add_index >= 0:
            anchor = tab_bar.mapToGlobal(tab_bar.tabRect(add_index).bottomLeft())
        else:
            anchor = tab_bar.mapToGlobal(tab_bar.rect().bottomLeft())
        chosen = menu.exec(anchor)
        if chosen is not None and chosen.data():
            self._add_chart_tab(chosen.data())

    def _default_chart_params(self):
        """每个图表标签页的默认参数：固定目标防护、计算距离、抗穿/抗破装甲上限。"""
        return {
            "kinetic": 10.0,
            "chemical": 10.0,
            "generic_armor": None,
            "distance": 500.0,
            "max_kinetic_armor": 200.0,
            "max_chemical_armor": 200.0,
        }

    def _chart_control_groups(self, chart_type):
        """返回该图表类型需要显示的参数组 (固定目标防护, 装甲上限, 计算距离)。"""
        show_armor = chart_type == "ammo_perf"
        show_scale = False
        show_distance = False
        if chart_type == "armor_damage":
            if self.data_key == "Ammunitions":
                # 弹药对比中该图横轴改为距离，用抗穿/抗破作为固定目标防护。
                show_armor = True
            else:
                # 单位/武器对比：横轴为装甲厚度，分别设置抗穿/抗破上限，并可调整计算距离。
                show_scale = True
                show_distance = True
        return show_armor, show_scale, show_distance

    def _make_armor_combo(self, value):
        combo = QComboBox()
        combo.setEditable(True)
        for val in [6, 8, 10, 12, 16, 20, 30, 50, 100]:
            combo.addItem(f"{val}mm", val)
        combo.setCurrentText(f"{float(value):.0f}mm")
        return combo

    def _make_distance_slider(self, value):
        slider = QSlider(Qt.Horizontal)
        slider.setRange(0, 5000)
        slider.setSingleStep(50)
        slider.setPageStep(100)
        slider.setValue(max(0, min(5000, int(value))))
        slider.setFixedWidth(220)
        return slider

    def _build_chart_controls(self, page):
        """为该图表标签页创建参数控件（尚未连接信号，先写入 page.param_controls）。"""
        show_armor, show_scale, show_distance = self._chart_control_groups(page.chart_type)
        page.param_controls = {}
        if not (show_armor or show_scale or show_distance):
            return None
        params = page.params
        controls = QGroupBox(tr("图表参数"))
        controls.setObjectName("ChartParameters")
        outer = QVBoxLayout(controls)
        outer.setContentsMargins(6, 4, 6, 6)
        page.parameter_groups = {}
        def group(kind):
            if kind not in page.parameter_groups:
                panel = ChartParameterGroup(kind)
                page.parameter_groups[kind] = panel
                outer.addWidget(panel)
            return page.parameter_groups[kind].flow
        if show_armor or show_scale:
            row = group("calculation" if show_armor else "display")
            mode = QCheckBox(tr("仅使用装甲值"))
            row.addWidget(mode)
            label = QLabel(tr("最大装甲值" if show_scale else "装甲值"))
            value = QLineEdit("200" if show_scale else "10")
            value.setFixedWidth(70)
            label.setBuddy(value)
            row.addWidget(label)
            row.addWidget(value)
            directional = QWidget()
            directional_row = ChartToolFlow(directional)
            directional_row.setContentsMargins(0, 0, 0, 0)
            row.addWidget(directional)
            page.param_controls.update(generic_mode=mode, generic_value=value)
            def toggle_armor(checked):
                label.setVisible(checked)
                value.setVisible(checked)
                directional.setVisible(not checked)
            mode.toggled.connect(toggle_armor)
            toggle_armor(False)
        if show_armor:
            directional_row.addWidget(QLabel(tr("抗穿装甲(动能弹):")))
            kinetic_combo = self._make_armor_combo(params["kinetic"])
            directional_row.addWidget(kinetic_combo)
            page.param_controls["kinetic"] = kinetic_combo
            directional_row.addWidget(QLabel(tr("抗破装甲(化学能弹):")))
            chemical_combo = self._make_armor_combo(params["chemical"])
            directional_row.addWidget(chemical_combo)
            page.param_controls["chemical"] = chemical_combo
        if show_scale:
            # 横轴为装甲厚度时，动能弹与化学能弹各自使用抗穿/抗破上限（双横轴）。
            directional_row.addWidget(QLabel(tr("最大装甲(抗穿):")))
            kinetic_scale = QLineEdit(f"{float(params['max_kinetic_armor']):.0f}")
            kinetic_scale.setFixedWidth(70)
            directional_row.addWidget(kinetic_scale)
            page.param_controls["max_kinetic_armor"] = kinetic_scale
            directional_row.addWidget(QLabel(tr("最大装甲(抗破):")))
            chemical_scale = QLineEdit(f"{float(params['max_chemical_armor']):.0f}")
            chemical_scale.setFixedWidth(70)
            directional_row.addWidget(chemical_scale)
            page.param_controls["max_chemical_armor"] = chemical_scale
        if show_distance:
            row = group("calculation" if show_scale else "display")
            row.addWidget(QLabel(tr("最大距离:")))
            distance_slider = self._make_distance_slider(params["distance"])
            row.addWidget(distance_slider)
            # 滑条之外再提供可手动输入的数值框，两者双向同步。
            distance_input = QLineEdit(f"{float(params['distance']):.0f}")
            distance_input.setFixedWidth(60)
            distance_input.setAlignment(Qt.AlignCenter)
            distance_input.setToolTip(tr("可直接输入距离（0-5000 米），回车或失焦生效"))
            row.addWidget(distance_input)
            row.addWidget(QLabel("m"))
            page.param_controls["distance"] = distance_slider
            page.param_controls["distance_input"] = distance_input
        return controls

    def _on_distance_slider_changed(self, page, value):
        """拖动滑条时同步数值框并刷新图表。"""
        distance_input = page.param_controls.get("distance_input")
        if distance_input is not None and not distance_input.hasFocus():
            distance_input.blockSignals(True)
            distance_input.setText(str(int(value)))
            distance_input.blockSignals(False)
        self._update_chart_page(page)

    def _on_distance_input_changed(self, page):
        """手动输入距离时校验范围、同步滑条并刷新图表。"""
        distance_input = page.param_controls.get("distance_input")
        slider = page.param_controls.get("distance")
        if distance_input is None or slider is None:
            return
        try:
            value = int(float(distance_input.text().strip()))
        except (TypeError, ValueError, OverflowError):
            value = slider.value()
        value = max(slider.minimum(), min(slider.maximum(), value))
        distance_input.blockSignals(True)
        distance_input.setText(str(value))
        distance_input.blockSignals(False)
        if value != slider.value():
            slider.setValue(value)  # 触发滑条回调，一并刷新图表
        else:
            self._update_chart_page(page)

    def _wire_chart_controls(self, page):
        """连接该图表标签页的参数控件，使其只刷新本标签页的图表。"""
        def _on_changed(_=None, p=page):
            self._update_chart_page(p)

        for key in ("kinetic", "chemical"):
            combo = page.param_controls.get(key)
            if combo is not None:
                combo.currentTextChanged.connect(_on_changed)
        mode = page.param_controls.get("generic_mode")
        if mode is not None:
            mode.toggled.connect(_on_changed)
        for key in ("max_kinetic_armor", "max_chemical_armor", "generic_value"):
            line = page.param_controls.get(key)
            if line is not None:
                line.textChanged.connect(_on_changed)
        slider = page.param_controls.get("distance")
        if slider is not None:
            slider.valueChanged.connect(lambda val, p=page: self._on_distance_slider_changed(p, val))
        distance_input = page.param_controls.get("distance_input")
        if distance_input is not None:
            distance_input.editingFinished.connect(lambda p=page: self._on_distance_input_changed(p))

    def _collect_page_params(self, page):
        """从标签页控件读取当前参数值。"""
        params = self._default_chart_params()
        controls = getattr(page, "param_controls", {})
        if "kinetic" in controls:
            params["kinetic"] = parse_armor(controls["kinetic"].currentText())
        if "chemical" in controls:
            params["chemical"] = parse_armor(controls["chemical"].currentText())
        for key in ("max_kinetic_armor", "max_chemical_armor"):
            if key in controls:
                params[key] = parse_armor(controls[key].text(), 200.0)
        if "generic_mode" in controls and controls["generic_mode"].isChecked():
            default = 200.0 if "max_kinetic_armor" in controls else 10.0
            params["generic_armor"] = parse_armor(controls["generic_value"].text(), default)
        distance_slider = controls.get("distance")
        if distance_slider is not None:
            try:
                params["distance"] = float(distance_slider.value())
            except (AttributeError, TypeError, ValueError):
                params["distance"] = 500.0
        return params

    def _apply_chart_params(self, widget, params):
        """把参数应用到图表控件及其子控件（各控件实现了各自的更新方法）。"""
        if widget is None:
            return
        for child in [widget] + widget.findChildren(QWidget):
            if hasattr(child, "update_with_armor"):
                child.update_with_armor(params["kinetic"], params["chemical"])
            if hasattr(child, "set_params"):
                child.set_params(params["distance"], params["max_kinetic_armor"],
                                 params["max_chemical_armor"])
            if hasattr(child, "set_armor_values"):
                child.set_armor_values(params["kinetic"], params["chemical"])
            if hasattr(child, "set_generic_armor"):
                child.set_generic_armor(params["generic_armor"])

    def _update_chart_page(self, page):
        """参数变化时，只刷新该图表标签页内的图表。"""
        chart_widget = getattr(page, "chart_widget", None)
        if chart_widget is None:
            return
        params = self._collect_page_params(page)
        previous = page.params
        page.params = params
        self._apply_chart_params(chart_widget, params)
        show_armor, show_scale, _ = self._chart_control_groups(page.chart_type)
        impacts = {'kinetic': 'calculation', 'chemical': 'calculation',
                   'generic_armor': 'calculation' if show_armor else 'display',
                   'max_kinetic_armor': 'display', 'max_chemical_armor': 'display',
                   'distance': 'calculation' if show_scale else 'display'}
        for kind in {impacts[key] for key in impacts if previous.get(key) != params.get(key)}:
            group = getattr(page, 'parameter_groups', {}).get(kind)
            if group is not None:
                group.notify_changed()
            for child in [chart_widget, *chart_widget.findChildren(QWidget)]:
                exploration = getattr(child, '_exploration', None)
                if exploration is not None:
                    exploration.parameter_changed(kind)

    def _add_chart_tab(self, chart_type):
        page = QWidget()
        outer = QVBoxLayout(page)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        outer.addWidget(scroll)
        page.chart_content = QWidget()
        page_layout = QVBoxLayout(page.chart_content)
        page_layout.setSizeConstraint(QLayout.SetMinimumSize)
        page_layout.setContentsMargins(6, 6, 6, 6)
        page_layout.setSpacing(6)
        scroll.setWidget(page.chart_content)
        page.chart_type = chart_type
        page.params = self._default_chart_params()

        controls = self._build_chart_controls(page)
        if controls is not None:
            page_layout.addWidget(controls)

        chart_widget = self._create_chart_widget(chart_type, page.params)
        if chart_widget is None:
            chart_widget = QLabel(tr("此配置没有可绘制数据。请尝试切换对象或图表参数。"))
            chart_widget.setStyleSheet("color: #87949A; font-style: italic; padding: 20px;")
            chart_widget.setAlignment(Qt.AlignCenter)
        page.chart_widget = chart_widget
        self._bind_chart_location(chart_widget)
        self._mount_chart(page, chart_widget)

        self._wire_chart_controls(page)

        index = self.chart_tabs.addTab(page, self._chart_label_for_type(chart_type))
        self.current_chart_widgets.append(chart_widget)
        self.chart_tabs.setCurrentIndex(index)
        # 菜单选择后明确切换到新页；延后一轮可避免添加页菜单关闭时抢回焦点。
        QTimer.singleShot(0, lambda index=index: self.chart_tabs.setCurrentIndex(index))

    def _close_chart_tab(self, index):
        page = self.chart_tabs.widget(index)
        # “添加标签页”常驻，不允许关闭。
        if page is None or getattr(page, "is_add_tab", False):
            return
        self.chart_tabs.removeTab(index)
        chart_widget = getattr(page, "chart_widget", None)
        if chart_widget in self.current_chart_widgets:
            self.current_chart_widgets.remove(chart_widget)
        page.deleteLater()

    def _chart_label_for_type(self, chart_type):
        for label, ctype in self.chart_options:
            if ctype == chart_type:
                return label
        return chart_type
