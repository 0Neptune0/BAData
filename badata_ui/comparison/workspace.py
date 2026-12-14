from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QFrame, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QPushButton, QSplitter,
    QToolButton, QVBoxLayout, QWidget,
)
from badata.i18n.i18n import tr
from badata_ui.chart_legend import LegendChart
from badata_ui.charts.comparison import ComparisonBarChartWidget
from badata_ui.charts.performance import MultiUnitDPSChartWidget
from badata_ui.charts.readout import ChartReadoutHost
from badata_ui.comparison.chart_factory import ComparisonChartFactory
from badata_ui.comparison.chart_tabs import ComparisonChartTabs
from badata_ui.comparison.columns import ComparisonColumns
from badata_ui.comparison.entries import ComparisonEntries
from badata_ui.comparison.readings import ComparisonReadings
from badata_ui.comparison.selection import SelectionComparison
from badata_ui.comparison.summary import ComparisonSummary
from badata_ui.item_drop import CompareDropZone
from badata_ui.motion import FadeIn
from badata_ui.saved_comparison_dialogs import save_dialog as save_named_comparison
from badata_ui.shell.detachable_tabs import DetachableTabWidget
from badata_ui.tour import TourOverlay


class CompareDialog(
        ComparisonEntries,
        ComparisonReadings,
        ComparisonColumns,
        SelectionComparison,
        ComparisonSummary,
        ComparisonChartTabs,
        ComparisonChartFactory,
        QDialog):
    """通用对比窗口，用于单位/武器/弹药并排比较"""

    def show_child_compare(self, dialog):
        """非模态显示子对比窗口，同时保持 Python 侧引用。"""
        if not hasattr(self, "_compare_windows"):
            self._compare_windows = {}
        key = id(dialog)
        self._compare_windows[key] = dialog
        dialog.setAttribute(Qt.WA_DeleteOnClose)
        dialog.setWindowModality(Qt.NonModal)
        dialog.destroyed.connect(lambda: self._compare_windows.pop(key, None))
        dialog.show()

    def __init__(self, title, items, fields, dm=None, parent=None, show_unit_chart=False,
                 data_key=None, fields_provider=None, condition_state=None, baseline_index=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(1300, 900)
        self.setWindowFlags(self.windowFlags() | Qt.WindowMaximizeButtonHint | Qt.WindowMinimizeButtonHint)
        self.setSizeGripEnabled(True)
        # 样式跟随全局主题（深色/浅色），不再固定使用深色样式。
        self.dm = dm
        self.data_key = data_key
        self.fields = fields
        # 追加对比项后需要按新的条目集合重新生成字段。
        self.fields_provider = fields_provider
        self.condition_state = condition_state if condition_state is not None else {}
        self.summary_page_layouts = {}
        self.summary_tables = {}
        self.baseline_key = None
        self.field_search = QLineEdit()
        self.field_search.setClearButtonEnabled(True)
        self.field_search.setPlaceholderText(tr("搜索对比指标"))
        self.field_search.textChanged.connect(self._filter_comparison_rows)
        self.differences_only = QCheckBox(tr("仅差异"))
        self.differences_only.toggled.connect(self._filter_comparison_rows)
        self.turn_chart_panels = []
        self.turn_speed = None
        # 每个对比项使用唯一 key 标识，从而允许同一单位的不同配置并存对比。
        self._entry_seq = 0
        self.items = [self._make_entry(record, record.get('__options')) for record in (items or ())]
        if baseline_index is not None:
            self.baseline_key = self._entry_key(self.items[baseline_index])

        self.main_layout = QVBoxLayout(self)
        self.main_layout.setContentsMargins(12, 10, 12, 10)
        self.main_layout.setSpacing(6)

        # 顶部投放区：从列表中拖入单位/武器/弹药即可加入对比。
        self.drop_zone = CompareDropZone(self, remove_hint=tr('仅从本次对比中移除，可撤销。'),
                                         artwork_record=self._comparison_artwork)
        self._guide_btn = QToolButton()
        self._guide_btn.setText("?")
        self._guide_btn.setAutoRaise(True)
        self._guide_btn.setFixedSize(22, 22)
        self._guide_btn.setToolTip(tr("对比页使用引导"))
        self._guide_btn.clicked.connect(self.start_guide)
        if self.dm is not None and hasattr(self.dm, 'data_dir') and self.data_key in ('Units', 'Weapons', 'Ammunitions'):
            save_button = QToolButton()
            save_button.setText(tr('保存此对比'))
            save_button.clicked.connect(lambda: save_named_comparison(self))
            self.drop_zone.add_corner_widget(save_button)
        self.drop_zone.add_corner_widget(self._guide_btn)
        self.main_layout.addWidget(self.drop_zone)
        self._removed_item = None
        self._undo_bar = QWidget()
        undo_layout = QHBoxLayout(self._undo_bar)
        undo_layout.setContentsMargins(4, 0, 4, 0)
        self._undo_label = QLabel()
        self._undo_label.setTextFormat(Qt.PlainText)
        self._undo_label.setWordWrap(True)
        self._undo_motion = FadeIn(self._undo_label)
        undo_layout.addWidget(self._undo_label, 1)
        self._undo_button = QPushButton(tr("撤销移除"))
        self._undo_button.clicked.connect(self._undo_compare_removal)
        undo_layout.addWidget(self._undo_button)
        self.main_layout.addWidget(self._undo_bar)
        self._undo_bar.hide()

        # 正文（参数矩阵 + 图表）放在可重建的容器中，便于动态追加对比项。
        self.chart_toggle = QToolButton()
        self.chart_toggle.setText(tr("性能图表"))
        self.chart_toggle.setCheckable(True)
        self.chart_toggle.toggled.connect(self._apply_chart_layout)
        self.layout_toggle = QToolButton()
        self.layout_toggle.setText(tr("左右布局"))
        self.layout_toggle.setCheckable(True)
        self.layout_toggle.toggled.connect(self._apply_chart_layout)
        self.main_layout.addWidget(toolbar := QWidget())
        controls = QHBoxLayout(toolbar)
        controls.setContentsMargins(0, 0, 0, 0)
        controls.addWidget(self.field_search, 1)
        controls.addWidget(self.differences_only)
        controls.addWidget(self.chart_toggle)
        controls.addWidget(self.layout_toggle)
        self.compare_toolbar = toolbar
        self.field_search.setToolTip(tr('筛选矩阵中的参数行，不影响图表。'))
        self.differences_only.setToolTip(self.field_search.toolTip())

        self._compare_context = QFrame()
        self._compare_context.setFrameShape(QFrame.StyledPanel)
        context_layout = QHBoxLayout(self._compare_context)
        context_layout.setContentsMargins(8, 4, 8, 4)
        self._source_context = QLabel()
        self._baseline_context = QLabel()
        self._dps_context = QLabel()
        for label in (self._source_context, self._baseline_context, self._dps_context):
            label.setTextFormat(Qt.PlainText)
            label.setWordWrap(True)
            context_layout.addWidget(label, 1)
        self._dps_details_button = QPushButton(tr('DPS 计算明细'))
        self._dps_details_button.clicked.connect(self._open_compare_dps_details)
        context_layout.addWidget(self._dps_details_button)
        self.main_layout.addWidget(self._compare_context)

        self._matrix_filter_status = QLabel()
        self._matrix_filter_status.setTextFormat(Qt.PlainText)
        self._matrix_filter_status.setWordWrap(True)
        self._matrix_filter_status.hide()
        self.main_layout.addWidget(self._matrix_filter_status)

        self.workspace_splitter = QSplitter(Qt.Vertical)
        self.workspace_splitter.setChildrenCollapsible(False)
        self.main_layout.addWidget(self.workspace_splitter, 1)
        self.body_container = QWidget()
        self.body_layout = QVBoxLayout(self.body_container)
        self.body_layout.setContentsMargins(0, 0, 0, 0)
        self.body_layout.setSpacing(6)
        self.workspace_splitter.addWidget(self.body_container)
        self.workspace_splitter.setStretchFactor(0, 3)

        self._build_body()

    def _compare_tour_steps(self):
        """对比页分步引导的步骤（目标不存在的会被自动跳过）。"""
        steps = [
            {
                "target": lambda: self.drop_zone,
                "title": tr("投放区"),
                "text": tr("从左侧列表拖入条目。"),
            },
            {
                "target": lambda: self.drop_zone.chips_container,
                "title": tr("对比项"),
                "text": tr("每个对比项是一个胶囊，点击 ✕ 可从对比中移除。"),
            },
        ]
        if self.data_key == "Units":
            steps.append({
                "target": lambda: next((table.horizontalHeader() for table in self.summary_tables.values()
                                        if table.isVisible()), None),
                "title": tr("单位配置"),
                "text": tr("在列菜单中切换配置、添加副本或设为基准。"),
            })
            steps.append({
                "target": lambda: getattr(self, "condition_selector", None),
                "title": tr("条件状态参数"),
                "text": tr("选择雷达开启、直升机低空或森林中；结果会分别显示在传感器参数和机动参数页。"),
            })
        steps.extend([
            {
                "target": lambda: getattr(self, "comparison_tabs", None),
                "title": tr("核心参数矩阵"),
                "text": tr("按模块分标签页逐项对照参数。"),
            },
            {
                "target": lambda: getattr(self, "chart_box", None),
                "title": tr("性能曲线"),
                "text": tr("图表区域；增删对比项时会保留已打开的图表并直接更新。"),
            },
            {
                "target": lambda: getattr(self, "chart_tabs", None),
                "title": tr("添加图表"),
                "text": tr("点击“＋ 添加标签页”添加图表，图表标签也可以拖出为独立窗口。"),
            },
        ])
        return steps

    def start_guide(self):
        """开始对比页的分步高亮引导。"""
        if not self.isVisible():
            return
        if getattr(self, "_guide_overlay", None) is not None:
            return
        # 过滤掉当前不存在或不可见的目标（例如空对比页、非单位对比的配置选择器）。
        usable = []
        for step in self._compare_tour_steps():
            target = step.get("target")
            try:
                widget = target() if callable(target) else None
            except Exception:
                widget = None
            if widget is None:
                continue
            try:
                if not widget.isVisible() or widget.width() <= 1 or widget.height() <= 1:
                    continue
            except RuntimeError:
                continue
            usable.append(step)
        if not usable:
            return
        overlay = TourOverlay(self, usable)
        overlay.finished.connect(self._on_guide_finished)
        self._guide_overlay = overlay
        overlay.start()

    def _on_guide_finished(self):
        overlay = getattr(self, "_guide_overlay", None)
        self._guide_overlay = None
        if overlay is not None:
            try:
                overlay.deleteLater()
            except RuntimeError:
                pass

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._apply_chart_layout()

    def _request_rebuild(self):
        """延迟重建，避免在控件信号回调中销毁其自身。"""
        if getattr(self, "_rebuild_pending", False):
            return
        self._rebuild_pending = True
        QTimer.singleShot(0, self._do_pending_rebuild)

    def _do_pending_rebuild(self):
        self._rebuild_pending = False
        try:
            self._refresh_after_items_changed()
        except RuntimeError:
            pass

    def _clear_body(self, keep_chart_box=False):
        """清空正文容器。keep_chart_box=True 时保留图表区域（不销毁已打开的图表标签页）。"""
        if not keep_chart_box and getattr(self, "chart_box", None) is not None:
            self.chart_box.hide()
            self.chart_box.setParent(None)
            self.chart_box.deleteLater()
        self.summary_tables.clear()
        while self.body_layout.count():
            item = self.body_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()

    _COMPARE_CONDITIONS = {'radar_on': '雷达开启', 'low_altitude': '直升机低空', 'forest': '森林中'}

    def _create_condition_selector(self, keys):
        """在所属参数页创建场景开关；各页共享同一个条件状态。"""
        group = QGroupBox(tr("条件状态参数"))
        layout = QHBoxLayout(group)
        checks = [(key, self._COMPARE_CONDITIONS[key]) for key in keys]
        for key, label in checks:
            check = QCheckBox(tr(label))
            check.setChecked(bool(self.condition_state.get(key, False)))
            check.toggled.connect(lambda value, key=key: self._set_condition_state(key, value))
            layout.addWidget(check)
        layout.addStretch()
        return group

    def _set_condition_state(self, key, value):
        active_title = None
        try:
            tabs = self.comparison_tabs
            if tabs is not None and tabs.currentIndex() >= 0:
                active_title = tabs.tabText(tabs.currentIndex())
        except RuntimeError:
            pass
        self.condition_state[key] = bool(value)
        self._refresh_after_items_changed()
        if active_title:
            for index in range(self.comparison_tabs.count()):
                if self.comparison_tabs.tabText(index) == active_title:
                    self.comparison_tabs.setCurrentIndex(index)
                    break

    def _create_chart_section(self):
        """创建图表区域（标签页容器），返回该 QGroupBox。"""
        self.chart_box = QGroupBox(tr("性能曲线 / PERFORMANCE"))
        chart_box_layout = QVBoxLayout(self.chart_box)
        chart_box_layout.setContentsMargins(8, 8, 8, 8)
        chart_box_layout.setSpacing(6)
        self.chart_options = self._get_chart_options()
        self.current_chart_widgets = []
        self.chart_tabs = DetachableTabWidget()
        self.chart_tabs.setDocumentMode(True)
        self.chart_tabs.setTabsClosable(True)
        self.chart_tabs.setMinimumHeight(210)
        self.chart_tabs.tabCloseRequested.connect(self._close_chart_tab)
        self.chart_tabs.tabBarClicked.connect(self._on_chart_tab_clicked)
        chart_box_layout.addWidget(self.chart_tabs, 1)
        self._install_chart_add_tab()
        return self.chart_box

    def _refresh_fields(self):
        if self.fields_provider is not None:
            try:
                self.fields = self.fields_provider(self.items)
            except Exception:
                pass

    def _build_body(self):
        """完整重建正文（参数矩阵 + 图表区域）。"""
        # 整体重建前关闭悬浮的图表窗口，避免遗留显示旧数据的独立窗口。
        if getattr(self, "chart_tabs", None) is not None:
            try:
                self.chart_tabs.close_floating_windows()
            except RuntimeError:
                pass
        self._clear_body()
        # 图表区域已被销毁，清空引用，避免后续误用已删除控件。
        self.chart_box = None
        self.chart_tabs = None
        self.comparison_tabs = None
        self.current_chart_widgets = []
        self.turn_chart_panels = []
        self._refresh_entry_labels()
        self._refresh_fields()

        self.compare_toolbar.setVisible(bool(self.items))
        self._compare_context.setVisible(bool(self.items))
        if not self.items:
            self._update_compare_context()
            self._matrix_filter_status.hide()
            placeholder = QLabel(
                tr("尚未添加对比项。将条目拖入上方区域，或从列表选中后打开对比。")
            )
            placeholder.setObjectName("EmptyState")
            placeholder.setAlignment(Qt.AlignCenter)
            placeholder.setWordWrap(True)
            self.body_layout.addWidget(placeholder, 1)
            self._update_drop_hint()
            return

        self._build_summary_section()
        self.workspace_splitter.addWidget(self._create_chart_section())
        self.workspace_splitter.setStretchFactor(1, 2)
        self._apply_chart_layout()
        self._update_drop_hint()

    def _refresh_after_items_changed(self):
        """条目增删或配置变化后刷新内容：保留已打开的图表标签页，只更新图表数据。"""
        if not self.items or getattr(self, "chart_tabs", None) is None:
            self._build_body()
            return
        active = self.comparison_tabs.tabText(self.comparison_tabs.currentIndex())
        offsets = {key: (table.horizontalScrollBar().value(), table.verticalScrollBar().value())
                   for key, table in self.summary_tables.items()}
        self._clear_body(keep_chart_box=True)
        self._refresh_entry_labels()
        self._refresh_fields()
        self._build_summary_section()
        try:
            self._update_chart_pages()
        except RuntimeError:
            # 图表容器已失效：退回完整重建。
            self._build_body()
            return
        for index in range(self.comparison_tabs.count()):
            if self.comparison_tabs.tabText(index) == active:
                self.comparison_tabs.setCurrentIndex(index)
                break
        for key, table in self.summary_tables.items():
            if key in offsets:
                x, y = offsets[key]
                table.horizontalScrollBar().setValue(x)
                table.verticalScrollBar().setValue(y)
        self._update_drop_hint()

    def _apply_chart_layout(self):
        chart = getattr(self, "chart_box", None)
        if chart is None:
            return
        visible = self.chart_toggle.isChecked()
        em = self.fontMetrics().horizontalAdvance("M")
        wide_enough = self.width() >= max(1150, 83 * em)
        horizontal = wide_enough and self.layout_toggle.isChecked()
        self.layout_toggle.setEnabled(visible and wide_enough)
        self.layout_toggle.setText(tr("上下布局") if horizontal else tr("左右布局"))
        orientation = Qt.Horizontal if horizontal else Qt.Vertical
        if self.workspace_splitter.orientation() != orientation:
            self.workspace_splitter.setOrientation(orientation)
            total = self.width() if horizontal else self.height()
            self.workspace_splitter.setSizes([total * 3 // 5, total * 2 // 5])
        chart.setVisible(visible)

    def _bind_chart_location(self, chart):
        if isinstance(chart, (ComparisonBarChartWidget, MultiUnitDPSChartWidget)):
            chart.enable_series_location()
            chart.chart_legend.setToolTip(tr('悬停或聚焦图例可高亮；点击可筛选系列；右键可定位到对比列。'))
            chart.series_location_requested.connect(self._locate_comparison_column)

    def _locate_comparison_column(self, key):
        current = self.comparison_tabs.currentWidget() if self.comparison_tabs else None
        table = next((table for table in self.summary_tables.values()
                      if current is not None and (table is current or current.isAncestorOf(table))), None)
        column = next((i for i, item in enumerate(self.items, 1) if self._entry_key(item) == key), None)
        if table is None or column is None:
            return
        header = table.horizontalHeader()
        left = header.sectionViewportPosition(column)
        frozen = header.sectionSize(0)
        right = left + header.sectionSize(column)
        viewport_width = header.viewport().width()
        scrollbar = table.horizontalScrollBar()
        if left < frozen:
            scrollbar.setValue(scrollbar.value() + left - frozen)
        elif right > viewport_width:
            scrollbar.setValue(scrollbar.value() + min(right - viewport_width, left - frozen))
        header.setProperty('locatedColumn', column)
        header.viewport().update()
        timer = getattr(header, '_location_timer', None)
        if timer is None:
            timer = QTimer(header, singleShot=True)
            header._location_timer = timer
            def clear_location():
                header.setProperty('locatedColumn', None)
                header.viewport().update()
            timer.timeout.connect(clear_location)
        timer.start(700)

    def _highlight_chart_for_cell(self, column):
        key = self._entry_key(self.items[column - 1]) if 0 < column <= len(self.items) else None
        for chart in self.current_chart_widgets:
            if isinstance(chart, (ComparisonBarChartWidget, MultiUnitDPSChartWidget)) and chart.isVisible():
                chart.set_highlighted_series(key)

    def _mount_chart(self, page, chart):
        host = ChartReadoutHost(chart) if isinstance(chart, LegendChart) and chart.readout_panel is not None else chart
        page.chart_content.layout().addWidget(host, 1)
        page.chart_host = host

    def _update_chart_page_widget(self, page):
        """重建单个图表页里的图表控件（保留其标签与参数），返回新控件。"""
        if page is None or getattr(page, "is_add_tab", False):
            return None
        chart_type = getattr(page, "chart_type", None)
        if not chart_type:
            return None
        params = self._collect_page_params(page)
        page.params = params
        old = getattr(page, "chart_widget", None)
        if isinstance(old, MultiUnitDPSChartWidget) and chart_type == "dps_distance":
            old.set_units(self.items)
            self._apply_chart_params(old, params)
            old.transition_data()
            return old
        widget = self._create_chart_widget(chart_type, params)
        if widget is None:
            widget = QLabel(tr("此配置没有可绘制数据。请尝试切换对象或图表参数。"))
            widget.setStyleSheet("color: #87949A; font-style: italic; padding: 20px;")
            widget.setAlignment(Qt.AlignCenter)

        host = getattr(page, 'chart_host', None)
        if host is not None:
            page.chart_content.layout().removeWidget(host)
            host.hide()
            host.deleteLater()
        page.chart_widget = widget
        self._bind_chart_location(widget)
        self._mount_chart(page, widget)
        self._apply_chart_params(widget, params)
        if isinstance(widget, LegendChart):
            widget.refresh_legend()
            widget.transition_data()
        return widget

    def _update_chart_pages(self):
        """用当前 self.items 重新生成每个已打开图表页里的图表控件（保留标签页与参数）。

        除了标签栏里的图表页，被拖出为独立悬浮窗口的图表页也会一并刷新。
        """
        if getattr(self, "chart_tabs", None) is None:
            return
        self.chart_options = self._get_chart_options()
        self.turn_chart_panels = []
        new_widgets = []
        for index in range(self.chart_tabs.count()):
            widget = self._update_chart_page_widget(self.chart_tabs.widget(index))
            if widget is not None:
                new_widgets.append(widget)

        # 悬浮（拖出）的图表页：标签栏里已不含它们，需要单独刷新。
        try:
            detached_pages = self.chart_tabs.detached_pages()
        except RuntimeError:
            detached_pages = []
        for page in detached_pages:
            try:
                widget = self._update_chart_page_widget(page)
            except RuntimeError:
                continue
            if widget is not None:
                new_widgets.append(widget)
        self.current_chart_widgets = new_widgets

    @staticmethod
    def _new_comparison(*args, **kwargs):
        return CompareDialog(*args, **kwargs)
