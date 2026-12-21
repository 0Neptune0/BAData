from PySide6.QtCore import QTimer, Qt, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFrame, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QPushButton, QSplitter,
    QToolButton, QVBoxLayout, QWidget,
)
from badata.i18n.i18n import get_language, tr
from badata_ui.common.static_copy import caption, refresh_static, static_text
from badata_ui.charts.catalog import ADD, PERFORMANCE, RADAR
from badata_ui.chart_toolbar import ChartToolFlow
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
        QWidget):
    """资料页内的对比视图，支持继续比较武器或能力。"""

    show_child_compare = Signal(object)
    activated = Signal(object)

    def __init__(self, title, items, fields, dm=None, parent=None, show_unit_chart=False,
                 data_key=None, fields_provider=None, condition_state=None, baseline_index=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self._language = get_language()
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
        if parent is None:
            find = QShortcut(QKeySequence('Ctrl+F'), self)
            find.setContext(Qt.WidgetWithChildrenShortcut)
            find.activated.connect(self._focus_search)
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
        bar = ChartToolFlow()
        self.heading = QLabel(caption(('数据对比', 'Comparison')) if self.data_key == 'Units' else title)
        self.heading.setProperty('orbit', 'title')
        bar.addWidget(self.heading)
        self.main_layout.addLayout(bar)
        if self.dm is not None and self.data_key in ('Units', 'Weapons', 'Ammunitions'):
            self.candidate = QComboBox()
            self.candidate.setEditable(True)
            self.candidate.setInsertPolicy(QComboBox.NoInsert)
            self.candidate.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            self.candidate.setMinimumContentsLength(18)
            self.candidate.setAccessibleName(caption(('选择对比项', 'Choose a record')))
            self.candidate.completer().setFilterMode(Qt.MatchContains)
            self.candidate.completer().setCaseSensitivity(Qt.CaseInsensitive)
            for uid, record in self.dm.id_maps.get(self.data_key, {}).items():
                self.candidate.addItem(f"{record.get('HUDName') or record.get('Name') or '—'}  #{uid}", uid)
            self.candidate.setCurrentIndex(-1)
            self.candidate.lineEdit().setPlaceholderText(caption(('搜索名称或 ID', 'Search by name or ID')))
            bar.addWidget(self.candidate)
            add = static_text(QPushButton(), ('添加对比项', 'Add record'))
            add.setProperty('orbit', 'primary')
            add.clicked.connect(lambda: self._pick_candidate(False))
            bar.addWidget(add)
            self.replace_opponent = static_text(QPushButton(), ('替换对手', 'Replace opponent'))
            self.replace_opponent.clicked.connect(lambda: self._pick_candidate(True))
            bar.addWidget(self.replace_opponent)
            if self.data_key == 'Units':
                self.radar_button = static_text(QPushButton(), RADAR)
                self.radar_button.clicked.connect(self._open_radar)
                bar.addWidget(self.radar_button)

        # 顶部投放区：从列表中拖入单位/武器/弹药即可加入对比。
        self.drop_zone = CompareDropZone(self, hint=self._drag_hint(), remove_hint=tr('仅从本次对比中移除，可撤销。'),
                                         artwork_record=self._comparison_artwork)
        self._guide_btn = QToolButton()
        self._guide_btn.setText("?")
        self._guide_btn.setAutoRaise(True)
        self._guide_btn.setFixedSize(22, 22)
        self._guide_btn.setToolTip(tr("对比页使用引导"))
        self._guide_btn.clicked.connect(self.start_guide)
        if self.dm is not None and hasattr(self.dm, 'data_dir') and self.data_key in ('Units', 'Weapons', 'Ammunitions'):
            save_button = static_text(QToolButton(), '保存此对比')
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
        self.chart_toggle = static_text(QToolButton(), PERFORMANCE)
        self.chart_toggle.setCheckable(True)
        self.chart_toggle.toggled.connect(self._apply_chart_layout)
        self.layout_toggle = QToolButton()
        self.layout_toggle.setText(tr("左右布局"))
        self.layout_toggle.setCheckable(True)
        self.layout_toggle.toggled.connect(self._apply_chart_layout)
        self.main_layout.addWidget(toolbar := QWidget())
        controls = ChartToolFlow(toolbar)
        controls.setContentsMargins(0, 0, 0, 0)
        controls.addWidget(self.field_search)
        controls.addWidget(self.differences_only)
        self.baseline_choice = QComboBox()
        self.baseline_choice.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.baseline_choice.setMinimumContentsLength(12)
        self.baseline_choice.setMaximumWidth(230)
        self.baseline_choice.setAccessibleName(caption(('固定基准', 'Pin baseline')))
        self.baseline_choice.setToolTip(caption(('基准读数固定在参数列，横向滚动仍可见。', 'Pin baseline readings under the field names.')))
        self.baseline_choice.activated.connect(self._select_baseline)
        controls.addWidget(self.baseline_choice)
        if self.data_key == 'Units' and self.dm is not None:
            self.duplicate = duplicate = static_text(QToolButton(), ('复制配装', 'Copy loadout'))
            duplicate.setToolTip(caption(('复制基准或首列，通过新列菜单切换装备。', 'Copy the baseline or first unit, then edit the new column.')))
            duplicate.clicked.connect(self._copy_loadout)
            controls.addWidget(duplicate)
        controls.addWidget(self.chart_toggle)
        controls.addWidget(self.layout_toggle)
        self.compare_toolbar = toolbar
        self.field_search.setToolTip(tr('筛选矩阵中的参数行，不影响图表。'))
        self.differences_only.setToolTip(self.field_search.toolTip())

        self._compare_context = QFrame()
        self._compare_context.setProperty('orbit', 'strip')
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
        self._dps_details_button = static_text(QPushButton(), 'DPS 计算明细')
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

    def showEvent(self, event):
        super().showEvent(event)
        self.activated.emit(self)
        if self.focusWidget() is None:
            self._focus_search()

    def _focus_search(self):
        field = self.field_search if self.items else getattr(self, 'candidate', None)
        if field is not None:
            field.setFocus(Qt.ShortcutFocusReason)
            edit = field if isinstance(field, QLineEdit) else field.lineEdit()
            edit.selectAll()

    def _drag_hint(self):
        if self.data_key == 'Abilities':
            return tr('能力对比')
        return caption(('拖入条目加入对比', 'Drop to compare'))

    def _update_document_title(self):
        key = {'Units': '单位对比', 'Weapons': '武器对比', 'Ammunitions': '弹药对比',
               'Abilities': '能力对比'}.get(self.data_key)
        if key is None:
            return
        names = [item.get('HUDName') or item.get('Name') or f"#{item.get('Id')}" for item in self.items[:2]]
        title = tr(key)
        self.heading.setText(caption(('数据对比', 'Comparison')) if self.data_key == 'Units' else title)
        if names:
            title += ' · ' + ' / '.join(names)
            if len(self.items) > 2:
                title += f' +{len(self.items) - 2}'
        self.setWindowTitle(title)

    def retranslate_ui(self):
        if self._language == get_language():
            return
        self._language = get_language()
        refresh_static(self)
        self.drop_zone.hint = self._drag_hint()
        self.drop_zone.remove_hint = tr('仅从本次对比中移除，可撤销。')
        self._guide_btn.setToolTip(tr('对比页使用引导'))
        self.field_search.setPlaceholderText(tr('搜索对比指标'))
        self.field_search.setToolTip(tr('筛选矩阵中的参数行，不影响图表。'))
        self.differences_only.setToolTip(self.field_search.toolTip())
        self.differences_only.setText(tr('仅差异'))
        self.baseline_choice.setAccessibleName(caption(('固定基准', 'Pin baseline')))
        self.baseline_choice.setToolTip(caption(('基准读数固定在参数列，横向滚动仍可见。',
                                                 'Pin baseline readings under the field names.')))
        if hasattr(self, 'candidate'):
            self.candidate.setAccessibleName(caption(('选择对比项', 'Choose a record')))
            self.candidate.lineEdit().setPlaceholderText(caption(('搜索名称或 ID', 'Search by name or ID')))
        if hasattr(self, 'duplicate'):
            self.duplicate.setToolTip(caption(('复制基准或首列，通过新列菜单切换装备。',
                                               'Copy the baseline or first unit, then edit the new column.')))
        if self._removed_item:
            _, entry, was_baseline, _, replacement = self._removed_item
            self._show_undo(entry, was_baseline, replacement is not None)
        index = self.comparison_tabs.currentIndex() if self.comparison_tabs else -1
        self._refresh_after_items_changed()
        if index >= 0 and self.comparison_tabs is not None:
            self.comparison_tabs.setCurrentIndex(index)
        if self.chart_tabs is not None:
            self.chart_box.setTitle(caption(PERFORMANCE))
            self.chart_tabs.retranslate_ui()
            for i in range(self.chart_tabs.count()):
                page = self.chart_tabs.widget(i)
                label = caption(ADD) if getattr(page, 'is_add_tab', False) else self._chart_label_for_type(page.chart_type)
                self.chart_tabs.setTabText(i, label)
                self._translate_chart_controls(page)
            for page in self.chart_tabs.detached_pages():
                refresh_static(page)
                self._translate_chart_controls(page)
                window = page.window()
                window.label = self._chart_label_for_type(page.chart_type)
                window.setWindowTitle(window.label)
            self._apply_chart_layout()

    def _pick_candidate(self, replace):
        index = self.candidate.findText(self.candidate.currentText())
        if index < 0:
            self.candidate.setFocus()
            self.candidate.completer().complete()
            return
        uid = self.candidate.itemData(index)
        if not replace:
            self.add_compare_item(self.data_key, uid)
            return
        if len(self.items) != 2:
            return
        base = int(self._entry_key(self.items[1]) == self.baseline_key)
        new = self._make_entry(self.dm.id_maps[self.data_key][uid])
        if any(uid == item['Id'] and self._options_signature(self._entry_options(new))
               == self._options_signature(self._entry_options(item)) for item in self.items):
            self._flash_drop_hint(tr('该配置已在对比中'))
            return
        self._removed_item = (1 - base, self.items[1 - base], False, self._entry_seq, self._entry_key(new))
        self.items[1 - base] = new
        self._show_undo(self._removed_item[1], False, True)
        self._refresh_after_items_changed()

    def _open_radar(self):
        if not self.items:
            return
        if len(self.items) >= 2 and self.baseline_key is None:
            self._set_baseline(self._entry_key(self.items[0]))
        self.chart_toggle.setChecked(True)
        self.layout_toggle.setChecked(True)
        for i in range(self.chart_tabs.count()):
            if getattr(self.chart_tabs.widget(i), 'chart_type', None) == 'unit_radar':
                self.chart_tabs.setCurrentIndex(i)
                return
        self._add_chart_tab('unit_radar')

    def _compare_tour_steps(self):
        """对比页分步引导的步骤（目标不存在的会被自动跳过）。"""
        steps = [
            {
                "target": lambda: self.drop_zone,
                "title": tr("投放区"),
                "text": caption(('把左侧列表中的条目拖到这里，或在上方搜索并添加。拖动分隔线可调整对比区宽度。',
                                 'Drag a record here from the list on the left, or search and add it above. '
                                 'Drag the divider to resize the comparison.'))
                        if self.data_key != 'Abilities' else tr('能力对比'),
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
                "title": caption(PERFORMANCE),
                "text": tr("图表区域；增删对比项时会保留已打开的图表并直接更新。"),
            },
            {
                "target": lambda: getattr(self, "chart_tabs", None),
                "title": tr("添加图表"),
                "text": caption(('选择「＋ 添加图表」。将图表标签拖出可在独立窗口查看。', 'Select + Add chart. Drag a chart tab out to open it in a separate window.')),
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
        QTimer.singleShot(0, self, self._do_pending_rebuild)

    def _do_pending_rebuild(self):
        self._rebuild_pending = False
        try:
            self._refresh_after_items_changed()
        except RuntimeError:
            pass

    def _clear_body(self, keep_chart_box=False):
        """清空正文容器。keep_chart_box=True 时保留图表区域（不销毁已打开的图表标签页）。"""
        if getattr(self, 'comparison_tabs', None) is not None:
            self.comparison_tabs.close_floating_windows()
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
        self.chart_box = QGroupBox(caption(PERFORMANCE))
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
        self._sync_baseline_choice()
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
        self._sync_baseline_choice()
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
        if chart_type.startswith('telemetry_') and old is not None and hasattr(old, 'update_objects'):
            old.entries = [(item, self._entry_options(item) or []) for item in self.items]
            if old.table != self.data_key or old.lang != get_language():
                old.table = self.data_key
                old.translate(int(chart_type.split('_')[1]))
            else:
                old.update_objects()
            return old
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
