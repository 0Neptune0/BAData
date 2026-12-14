from PySide6.QtCore import QEvent, QSize, QTimer, Qt, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QComboBox, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QMenu,
    QPushButton, QSplitter, QToolButton, QVBoxLayout, QWidget,
)
from badata.data.data_manager import DataManager
from badata.i18n.i18n import get_language, tr
from badata_ui.catalog.comparisons import CatalogComparisons
from badata_ui.catalog.detail import BaseDetailView
from badata_ui.catalog.ordnance import AmmunitionDetailView, WeaponDetailView
from badata_ui.catalog.filters import CatalogFilters
from badata_ui.catalog.navigation import CatalogNavigation
from badata_ui.catalog.presentation import get_unit_type_name
from badata_ui.catalog.unit.page import UnitDetailView
from badata_ui.common.base_page import BasePage
from badata_ui.common.drag_drop import DraggableItemList
from badata_ui.comparison.fields import ComparisonFields
from badata_ui.record_artwork import ArtworkIcons
from badata_ui.saved_comparison_dialogs import open_dialog as open_saved_comparison


class GenericExplorerWidget(
        CatalogFilters,
        CatalogNavigation,
        CatalogComparisons,
        ComparisonFields,
        BasePage):
    """通用检索与双栏浏览组件（左侧列表，右侧详情）"""

    detached_navigate = Signal(str, object)

    return_requested = Signal()

    def __init__(self, data_key, detail_view_class, dm: DataManager, parent=None):
        super().__init__(parent)
        self.data_key = data_key
        self.dm = dm
        self.filtered_items = []
        self._filter_timer = QTimer(self)
        self._filter_timer.setSingleShot(True)
        self._filter_timer.setInterval(120)
        self._filter_timer.timeout.connect(self._apply_filter_controls)

        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(6, 6, 6, 6)

        splitter = QSplitter(Qt.Horizontal)
        splitter.setChildrenCollapsible(False)
        splitter.setHandleWidth(5)
        splitter.setOpaqueResize(False)
        main_layout.addWidget(splitter, 1)

        # 左侧：筛选器 + 列表
        left_widget = QWidget()
        left_layout = QVBoxLayout(left_widget)
        is_units = data_key == "Units"
        left_layout.setContentsMargins(4, 4, 4, 4)
        left_layout.setSpacing(6)
        filter_group = QWidget()
        filter_group.setObjectName("SearchPanel")
        filter_layout = QVBoxLayout(filter_group)
        filter_layout.setContentsMargins(4, 4, 4, 4)
        filter_layout.setSpacing(4)

        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText(tr("搜索名称或 ID"))
        self.search_input.setAccessibleName(tr("搜索:"))
        self.search_input.setClearButtonEnabled(True)
        # 输入搜索词时稍作合并，避免每个字符都重建列表和详情视图。
        self.search_input.textChanged.connect(self._schedule_filter)
        filter_layout.addWidget(self.search_input)

        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setColumnStretch(1, 1)
        filter_layout.addLayout(grid)

        self._filter_labels = []

        def add_filter(text, combo):
            label = QLabel(tr(text))
            self._filter_labels.append((label, text))
            label.setObjectName("FilterLabel")
            label.setBuddy(combo)
            row = grid.rowCount() if grid.count() else 0
            grid.addWidget(label, row, 0)
            grid.addWidget(combo, row, 1)
            return label

        self.nationality_combo = None
        if not is_units:
            self.nationality_combo = QComboBox()
            add_filter("国家:", self.nationality_combo)
            self.nationality_combo.currentIndexChanged.connect(self._apply_filter_controls)

        self.category_combo = QComboBox()
        add_filter("国家:" if is_units else "类别:", self.category_combo)
        self.category_combo.currentIndexChanged.connect(self._apply_filter_controls)
        if is_units:
            self.unit_type_combo = QComboBox()
            add_filter("类别:", self.unit_type_combo)
            self.unit_type_combo.currentIndexChanged.connect(self._apply_filter_controls)

        self.sort_combo = QComboBox()
        self._sort_label = add_filter("排序:", self.sort_combo)
        self._sort_labels = ("默认排序（ID 升序）", "名称 升序") + {
            "Units": (
                "爆发 DPS (高 → 低)", "爆发 DPS (低 → 高)",
                "持续 DPS (高 → 低)", "持续 DPS (低 → 高)",
            ),
            "Weapons": (
                "首选关联弹药爆发 DPS (高 → 低)", "首选关联弹药爆发 DPS (低 → 高)",
                "首选关联弹药持续 DPS (高 → 低)", "首选关联弹药持续 DPS (低 → 高)",
            ),
            "Ammunitions": (
                "基础伤害 (高 → 低)", "基础伤害 (低 → 高)",
                "最大基础射程 (高 → 低)", "最大基础射程 (低 → 高)",
            ),
        }.get(data_key, ())
        self.sort_combo.addItems([tr(label) for label in self._sort_labels])
        self.sort_combo.currentIndexChanged.connect(self._apply_filter_controls)

        # 对比按钮
        compare_layout = QHBoxLayout()
        self.compare_btn = QPushButton(tr("打开对比页"))
        self.compare_btn.setObjectName("CompareAction")
        self.compare_btn.setToolTip(tr("打开对比页（可拖入条目继续添加）"))
        self.compare_btn.setEnabled(True)
        self.compare_btn.clicked.connect(self.open_compare)
        self._result_count = QLabel()
        self._result_count.setStyleSheet("color: #b8c4cc; font-size: 12px;")
        compare_layout.addWidget(self._result_count, 1)
        self._reset_filters_button = QPushButton(tr("重置筛选与排序"))
        self._reset_filters_button.clicked.connect(self._reset_filters)
        compare_layout.addWidget(self._reset_filters_button)
        self._filter_more = QToolButton()
        self._filter_more.setPopupMode(QToolButton.InstantPopup)
        self._filter_more.setText(tr("更多"))
        more_menu = QMenu(self._filter_more)
        self._reset_filter_action = more_menu.addAction(tr("重置筛选与排序"), self._reset_filters)
        self._filter_more.setMenu(more_menu)
        compare_layout.addWidget(self._filter_more)
        self._filter_more.hide()
        filter_group.installEventFilter(self)
        self._filter_panel = filter_group
        filter_layout.addLayout(compare_layout)
        filter_layout.addWidget(self.compare_btn)
        self._open_saved_button = QToolButton()
        self._open_saved_button.setText(tr('已保存的对比'))
        self._open_saved_button.clicked.connect(lambda: open_saved_comparison(self))
        filter_layout.addWidget(self._open_saved_button)

        self._filter_summary = QLabel()
        self._filter_summary.setTextFormat(Qt.PlainText)
        self._filter_summary.setWordWrap(True)
        filter_layout.addWidget(self._filter_summary)
        self._filter_summary.hide()
        left_layout.addWidget(filter_group)
        self._navigation_receipt = QLabel()
        self._navigation_receipt.setTextFormat(Qt.PlainText)
        self._navigation_receipt.setWordWrap(True)
        self._navigation_receipt.hide()
        main_layout.insertWidget(0, self._navigation_receipt)
        self._return_button = QPushButton(tr("返回关联来源"))
        self._return_button.clicked.connect(self.return_requested)
        self._return_button.hide()
        left_layout.addWidget(self._return_button)

        self.item_list = DraggableItemList(self.data_key)
        self.item_list.setObjectName("RecordList")
        self.item_list.setUniformItemSizes(True)
        self.item_list.setIconSize(QSize(48, 24))
        self._browser_icons = ArtworkIcons(self.item_list)
        self._browser_icon_rows = set()
        self._browser_icon_timer = QTimer(self)
        self._browser_icon_timer.setSingleShot(True)
        self._browser_icon_timer.timeout.connect(self._load_visible_browser_icons)
        self.item_list.verticalScrollBar().valueChanged.connect(self._queue_browser_icons)
        self.item_list.viewport().installEventFilter(self)
        self.item_list.currentItemChanged.connect(self.on_select_item)
        self.item_list.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.item_list.itemSelectionChanged.connect(self.update_compare_button)
        self.item_list.item_dragged_out.connect(self._on_item_dragged_out)
        left_layout.addWidget(self.item_list, 1)
        self._hidden_selection = set()
        self._selection_status = QLabel()
        self._selection_status.setWordWrap(True)
        self._clear_hidden_button = QPushButton(tr('清除隐藏选择'))
        self._clear_hidden_button.clicked.connect(self._clear_hidden_selection)
        left_layout.addWidget(self._selection_status)
        left_layout.addWidget(self._clear_hidden_button)
        self._record_empty = QLabel()
        self._record_empty.setObjectName("EmptyState")
        self._record_empty.setWordWrap(True)
        left_layout.addWidget(self._record_empty)

        # 档案各页独立滚动，身份和导航留在可视区。
        self.detail_view = detail_view_class(self.dm)
        if self.data_key != "Units" and hasattr(self.detail_view, "request_compare"):
            self.detail_view.request_compare.connect(self._open_record_compare)
        if hasattr(self.detail_view, "config_changed"):
            self.detail_view.config_changed.connect(self._refresh_current_item_dps)

        self._explorer_list_pane = left_widget
        self._explorer_splitter = splitter
        self._explorer_detail_pane = QWidget()
        detail_layout = QVBoxLayout(self._explorer_detail_pane)
        detail_layout.setContentsMargins(0, 0, 0, 0)
        self._list_back_button = QPushButton(tr('返回列表'))
        self._list_back_button.clicked.connect(lambda: self._show_explorer_list())
        for keys, action in (
            ('Ctrl+F', lambda: self._show_explorer_list(focus_search=True)),
            ('Ctrl+Shift+C', self.open_compare),
            ('Alt+Left', lambda: self.return_requested.emit() if not self._return_button.isHidden() else None),
        ):
            shortcut = QShortcut(QKeySequence(keys), self)
            shortcut.setContext(Qt.WidgetWithChildrenShortcut)
            shortcut.activated.connect(action)
        self.search_input.setToolTip('Ctrl+F')
        self.compare_btn.setToolTip(self.compare_btn.toolTip() + ' (Ctrl+Shift+C)')
        self._return_button.setToolTip('Alt+Left')
        self._list_back_button.hide()
        detail_layout.addWidget(self._list_back_button)
        detail_layout.addWidget(self.detail_view, 1)
        self._compact_detail = False
        self._compact_explorer = False
        self._wide_explorer_sizes = [300, 800]
        self.item_list.itemActivated.connect(self._open_explorer_detail)
        self.item_list.itemClicked.connect(self._on_explorer_item_clicked)
        splitter.addWidget(left_widget)
        splitter.addWidget(self._explorer_detail_pane)
        splitter.setSizes(self._wide_explorer_sizes)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        left_widget.setMinimumWidth(250)
        self._filter_combos = [self.category_combo]
        if is_units:
            self._filter_combos.append(self.unit_type_combo)
        else:
            self._filter_combos.insert(0, self.nationality_combo)
        self._filter_combos.append(self.sort_combo)
        for combo in self._filter_combos:
            combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            combo.setMinimumContentsLength(9)
            combo.currentTextChanged.connect(combo.setToolTip)

        self._detail_pending = False
        self._dps_refresh_pending = None
        self.init_categories()
        self._refresh_filter_tooltips()
        self.filter_items(defer_detail=True)
        self._ui_language = get_language()
        self._detail_language = get_language()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not hasattr(self, '_explorer_detail_pane'):
            return
        compact = self.width() < max(1000, 70 * self.fontMetrics().horizontalAdvance('M'))
        if compact != self._compact_explorer:
            if compact and all(self._explorer_splitter.sizes()):
                self._wide_explorer_sizes = self._explorer_splitter.sizes()
            self._compact_explorer = compact
            self._apply_explorer_panes()
            if not compact:
                self._explorer_splitter.setSizes(self._wide_explorer_sizes)

    def _apply_explorer_panes(self):
        self._explorer_list_pane.setVisible(not self._compact_explorer or not self._compact_detail)
        self._explorer_detail_pane.setVisible(not self._compact_explorer or self._compact_detail)
        self._list_back_button.setVisible(self._compact_explorer and self._compact_detail)

    def _on_explorer_item_clicked(self, item):
        if not QApplication.keyboardModifiers() & (Qt.ControlModifier | Qt.ShiftModifier):
            self._open_explorer_detail(item)

    def _open_explorer_detail(self, item=None):
        if item is not None or self.item_list.currentItem() is not None:
            self._compact_detail = True
            self._apply_explorer_panes()
            if self._compact_explorer:
                self._list_back_button.setFocus()

    def _show_explorer_list(self, *, focus_search=False):
        self._compact_detail = False
        self._apply_explorer_panes()
        (self.search_input if focus_search else self.item_list).setFocus()

    def eventFilter(self, watched, event):
        if hasattr(self, '_browser_icon_timer') and watched is self.item_list.viewport() and event.type() in (QEvent.Resize, QEvent.Show):
            self._queue_browser_icons()
        if watched is getattr(self, '_filter_panel', None) and event.type() in (QEvent.Resize, QEvent.FontChange):
            width = self._filter_panel.width()
            needed = self._reset_filters_button.sizeHint().width() + self._result_count.sizeHint().width() + 24
            narrow = width < max(215, needed)
            self._reset_filters_button.setVisible(not narrow)
            self._filter_more.setVisible(narrow)
        return super().eventFilter(watched, event)

    def retranslate_ui(self):
        if self._ui_language == get_language():
            return
        self._return_button.setText(tr("返回关联来源"))
        self._list_back_button.setText(tr('返回列表'))
        self._open_saved_button.setText(tr('已保存的对比'))
        self._clear_hidden_button.setText(tr('清除隐藏选择'))
        self._reset_filters_button.setText(tr("重置筛选与排序"))
        self._reset_filter_action.setText(tr("重置筛选与排序"))
        self._filter_more.setText(tr("更多"))
        for label, source in self._filter_labels:
            label.setText(tr(source))
        self.search_input.setPlaceholderText(tr("搜索名称或 ID"))
        self.update_compare_button()
        self.search_input.setAccessibleName(tr("搜索:"))
        self.compare_btn.setToolTip(tr("打开对比页（可拖入条目继续添加）") + ' (Ctrl+Shift+C)')
        combos = [(self.category_combo, self._category_records, self.get_item_category)]
        if self.data_key == "Units":
            combos.append((self.unit_type_combo, self._type_records, get_unit_type_name))
        for combo, records, name_for in combos:
            blocked = combo.blockSignals(True)
            try:
                new_records = {}
                for index in range(1, combo.count()):
                    record = records[combo.itemText(index)]
                    text = name_for(record)
                    combo.setItemText(index, text)
                    new_records[text] = record
                combo.setItemText(0, tr("全部国家" if self.data_key == "Units" and combo is self.category_combo else "全部类别"))
                records.clear()
                records.update(new_records)
            finally:
                combo.blockSignals(blocked)
        if self.nationality_combo is not None:
            blocked = self.nationality_combo.blockSignals(True)
            self.nationality_combo.setItemText(0, tr("全部国家"))
            self.nationality_combo.blockSignals(blocked)
        blocked = self.sort_combo.blockSignals(True)
        for index, text in enumerate(self._sort_labels):
            self.sort_combo.setItemText(index, tr(text))
        self.sort_combo.blockSignals(blocked)
        self._refresh_filter_tooltips()
        self._ui_language = get_language()
        self._update_filter_feedback()
        if self.isVisible():
            self._refresh_detail_language()

    def _refresh_filter_tooltips(self):
        for combo in self._filter_combos:
            combo.setToolTip(combo.currentText())
        if self.data_key == "Weapons":
            self._sort_label.setToolTip(tr(
                "武器 DPS 使用对当前目标持续 DPS 最高的非黑名单弹药；无候选时使用首条关联弹药。"
            ))
        elif self.data_key == "Ammunitions":
            self._sort_label.setToolTip(tr(
                "射程取地面、低空和高空基础射程的最大值（米），不含目标或雷达修正。"
            ))

    def _refresh_detail_language(self):
        if self._detail_pending or self._detail_language != get_language():
            self.on_select_item(self.item_list.currentItem(), None)
            self._detail_language = get_language()

    def showEvent(self, event):
        super().showEvent(event)
        self._flush_dps_refresh()
        self._refresh_detail_language()

    def refresh_dps(self, *, blacklist_changed):
        getattr(self, '_filter_dps_cache', {}).clear()
        # Coalesce changes while a browser is offscreen; never rebuild unseen dossiers.
        self._dps_refresh_pending = blacklist_changed or bool(self._dps_refresh_pending)
        if self.isVisible():
            self._flush_dps_refresh()

    def _flush_dps_refresh(self):
        blacklist_changed = self._dps_refresh_pending
        self._dps_refresh_pending = None
        if blacklist_changed is None:
            return
        current = self.item_list.currentItem()
        if current is None:
            return
        if self.data_key != "Ammunitions" and self.sort_combo.currentIndex() >= 2:
            current_id, selected_ids, scroll = self._navigation_state()[2:5]
            self.filter_items(restore_selection=(current_id, selected_ids), render_detail=False)
            self.item_list.verticalScrollBar().setValue(scroll)
            current = self.item_list.currentItem()
            if current is None:
                return
            self._detail_pending |= current.data(Qt.UserRole) != current_id
        view = self.detail_view
        if self._detail_pending or self._detail_language != get_language():
            self._refresh_detail_language()
        elif isinstance(view, UnitDetailView):
            view.refresh_dps(blacklist_changed=blacklist_changed)
        else:
            tab = view.dossier_tabs.currentIndex()
            self.on_select_item(self.item_list.currentItem(), None)
            view.dossier_tabs.setCurrentIndex(tab)

    def refresh_open_windows(self, blacklist_changed):
        for window in getattr(self, "_detached_windows", {}).values():
            view = window.findChild(BaseDetailView)
            if isinstance(view, UnitDetailView):
                view.refresh_dps(blacklist_changed=blacklist_changed)
            elif isinstance(view, (WeaponDetailView, AmmunitionDetailView)):
                index = view.dossier_tabs.currentIndex()
                if isinstance(view, WeaponDetailView):
                    view.render_weapon(window.record)
                else:
                    view.render_ammunition(window.record)
                view.dossier_tabs.setCurrentIndex(index)
        for dialog in getattr(self, "_compare_windows", {}).values():
            dialog._refresh_after_items_changed()

    def on_data_changed(self, snapshot):
        for attr in ("_detached_windows", "_compare_windows"):
            for window in tuple(getattr(self, attr, {}).values()):
                window.close()
        self.reload_records()
