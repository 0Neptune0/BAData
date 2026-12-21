from PySide6.QtCore import QEvent, QSize, QTimer, Qt, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QComboBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QMenu,
    QPushButton, QToolButton, QVBoxLayout, QWidget,
)
from badata.data.data_manager import DataManager
from badata.i18n.i18n import get_language, tr
from badata_ui.catalog.comparison_area import ComparisonArea
from badata_ui.catalog.comparisons import CatalogComparisons
from badata_ui.catalog.detail import BaseDetailView
from badata_ui.catalog.ordnance import AmmunitionDetailView, WeaponDetailView
from badata_ui.catalog.filters import CatalogFilters
from badata_ui.catalog.navigation import CatalogNavigation
from badata_ui.catalog.presentation import get_unit_type_name
from badata_ui.catalog.record_cards import OrdnanceCardsDelegate, set_card_mode, field_menu
from badata_ui.catalog.unit.browser import UnitCardsDelegate, UnitFilterDialog, UnitTableHeader, local
from badata_ui.catalog.unit.document import UnitDocument
from badata_ui.catalog.unit.profiles import UnitProfiles
from badata_ui.chart_toolbar import ChartToolFlow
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
    """单位、武器、弹药共用的图鉴和档案侧栏。"""

    detached_navigate = Signal(str, object)

    return_requested = Signal()
    forward_requested = Signal()

    def __init__(self, data_key, detail_view_class, dm: DataManager, parent=None, *, index_browser=None):
        super().__init__(parent)
        self._index_browser = index_browser
        self._record_panel = None
        self._panel_document = None
        self._detail_view_class = detail_view_class
        self.data_key = data_key
        self._view_setting = {'Units': 'catalog_view', 'Weapons': 'weapon_catalog_view',
                              'Ammunitions': 'ammo_catalog_view'}[data_key]
        self.unit_filters = {}
        self._favorite_ids = set()
        self._catalog_host = index_browser._catalog_host if index_browser is not None else None
        self._documents = {}
        self.dm = dm
        self.filtered_items = []
        self._filter_timer = QTimer(self)
        self._filter_timer.setSingleShot(True)
        self._filter_timer.setInterval(120)
        self._filter_timer.timeout.connect(self._apply_filter_controls)

        main_layout = QVBoxLayout(self)
        margin = 0 if index_browser is not None else 6
        main_layout.setContentsMargins(margin, margin, margin, margin)

        left_widget = QWidget()
        if index_browser is None:
            self._comparison_pages = {}
            self.comparison_area = ComparisonArea(self, left_widget)
            self.comparison_area.visibility_changed.connect(self._comparison_layout)
            main_layout.addWidget(self.comparison_area, 1)
        else:
            main_layout.addWidget(left_widget, 1)
        left_layout = QVBoxLayout(left_widget)
        is_units = data_key == "Units"
        wide_index = index_browser is None
        left_layout.setContentsMargins(4, 4, 4, 4)
        left_layout.setSpacing(6)
        self._headline = headline = QHBoxLayout()
        self._heading = QLabel()
        self._heading.setProperty('orbit', 'title')
        headline.addWidget(self._heading, 1)
        left_layout.addLayout(headline)
        if is_units:
            self.profiles = index_browser.profiles if index_browser is not None else UnitProfiles(self.dm)
        self._row_mode = 'table' if is_units else 'list'
        self._mode = 'cards'
        self._card_fields = list(index_browser._card_fields) if index_browser else []
        self._mode_button = QToolButton()
        self._mode_button.setPopupMode(QToolButton.InstantPopup)
        self._mode_menu = QMenu(self._mode_button)
        self._mode_button.setMenu(self._mode_menu)
        self._mode_menu.aboutToShow.connect(lambda: field_menu(self))
        headline.addWidget(self._mode_button)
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
        self.search_input.returnPressed.connect(self._open_search_result)
        self.search_input.setMinimumWidth(92)
        self._heading.setVisible(wide_index)
        headline.insertWidget(1, self.search_input, 3)

        self._grid = grid = ChartToolFlow() if wide_index else QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        if not wide_index:
            grid.setColumnStretch(1, 1)
            if is_units:
                grid.setColumnStretch(3, 1)
        filter_layout.addLayout(grid)

        self._filter_labels = []

        def add_filter(text, combo):
            label = QLabel(tr(text))
            self._filter_labels.append((label, text))
            label.setObjectName("FilterLabel")
            label.setBuddy(combo)
            if wide_index:
                pair = QWidget()
                layout = QHBoxLayout(pair)
                layout.setContentsMargins(0, 0, 0, 0)
                layout.addWidget(label)
                layout.addWidget(combo, 1)
                grid.addWidget(pair)
                return label
            row, column = divmod(len(self._filter_labels) - 1, 2 if is_units else 1)
            grid.addWidget(label, row, column * 2)
            grid.addWidget(combo, row, column * 2 + 1)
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
        if is_units:
            self._cost_cap = QComboBox()
            self._cost_cap.addItem('')
            for amount in (100, 150, 200, 250, 280, 300, 350, 400):
                self._cost_cap.addItem(f'≤ {amount} pt', amount)
            self._cost_cap.currentIndexChanged.connect(self._apply_filter_controls)
            if wide_index:
                grid.addWidget(self._cost_cap)
                filter_actions = grid
            else:
                grid.addWidget(self._cost_cap, 1, 2, 1, 2)
                filter_actions = QHBoxLayout()
                filter_layout.addLayout(filter_actions)
            self._only_favorites = QPushButton()
            self._only_favorites.setCheckable(True)
            self._only_favorites.clicked.connect(self._apply_filter_controls)
            filter_actions.addWidget(self._only_favorites)
            self._advanced = QPushButton()
            self._advanced.clicked.connect(self._edit_unit_filters)
            filter_actions.addWidget(self._advanced)

        # 对比按钮
        self.compare_btn = QPushButton(tr("打开对比页"))
        self.compare_btn.setObjectName("CompareAction")
        self.compare_btn.setToolTip(tr("打开对比页（可拖入条目继续添加）"))
        self.compare_btn.setEnabled(True)
        self.compare_btn.clicked.connect(self.open_compare)
        self._result_count = QLabel()
        self._result_count.setProperty('orbit', 'mono')
        self._reset_filters_button = QPushButton(tr("重置筛选与排序"))
        self._reset_filters_button.clicked.connect(self._reset_filters)
        self._filter_more = QToolButton()
        self._filter_more.setPopupMode(QToolButton.InstantPopup)
        self._filter_more.setText(tr("更多"))
        more_menu = QMenu(self._filter_more)
        self._reset_filter_action = more_menu.addAction(tr("重置筛选与排序"), self._reset_filters)
        self._filter_more.setMenu(more_menu)
        self._filter_more.hide()
        filter_group.installEventFilter(self)
        self._filter_panel = filter_group
        if wide_index:
            headline.insertWidget(2, self._result_count)
            grid.addWidget(self._reset_filters_button)
            grid.addWidget(self._filter_more)
        else:
            compare_layout = QHBoxLayout()
            compare_layout.addWidget(self._result_count, 1)
            compare_layout.addWidget(self._reset_filters_button)
            compare_layout.addWidget(self._filter_more)
            filter_layout.addLayout(compare_layout)
        self._open_saved_button = QToolButton()
        self._open_saved_button.setText(tr('已保存的对比'))
        self._open_saved_button.clicked.connect(lambda: open_saved_comparison(self))
        if is_units:
            filter_actions.addWidget(self._open_saved_button)
        elif wide_index:
            grid.addWidget(self._open_saved_button)
            headline.addWidget(self.compare_btn)
        else:
            actions = QHBoxLayout()
            actions.addWidget(self.compare_btn)
            actions.addWidget(self._open_saved_button)
            filter_layout.addLayout(actions)

        self._filter_summary = QLabel()
        self._filter_summary.setTextFormat(Qt.PlainText)
        self._filter_summary.setProperty('orbit', 'meta')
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
        directions = QHBoxLayout()
        directions.addWidget(self._return_button)
        self._forward_button = QPushButton('Forward' if get_language() == 'en' else '前进')
        self._forward_button.clicked.connect(self.forward_requested)
        self._forward_button.setToolTip('Alt+Right')
        self._forward_button.hide()
        directions.addWidget(self._forward_button)
        left_layout.addLayout(directions)

        self.item_list = DraggableItemList(self.data_key)
        self.item_list.setObjectName("RecordList")
        self.item_list.setUniformItemSizes(True)
        self.item_list.setIconSize(QSize(48, 24))
        self.item_list.setMouseTracking(True)
        self.item_list.horizontalScrollBar().valueChanged.connect(self._queue_browser_icons)
        if is_units:
            self._cards_delegate = UnitCardsDelegate(self)
        else:
            self._cards_delegate = OrdnanceCardsDelegate(self)
        self._table_header = UnitTableHeader(self.item_list, self.data_key)
        left_layout.addWidget(self._table_header)
        self._browser_icons = ArtworkIcons(self.item_list)
        self._browser_icon_rows = set()
        self._browser_icon_timer = QTimer(self)
        self._browser_icon_timer.setSingleShot(True)
        self._browser_icon_timer.timeout.connect(self._load_visible_browser_icons)
        self.item_list.verticalScrollBar().valueChanged.connect(self._queue_browser_icons)
        self.item_list.viewport().installEventFilter(self)
        self.item_list.currentItemChanged.connect(self.on_select_item)
        if index_browser is not None:
            self.item_list.currentItemChanged.connect(self._preview_selection)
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
        if is_units:
            tray = QFrame()
            tray.setProperty('orbit', 'strip')
            tray_layout = QHBoxLayout(tray) if wide_index else QVBoxLayout(tray)
            tray_layout.setContentsMargins(8, 4, 8, 4)
            self._current_name = QLabel()
            self._current_name.setTextFormat(Qt.PlainText)
            self._current_name.setProperty('orbit', 'heading')
            self._current_name.setWordWrap(True)
            tray_layout.addWidget(self._current_name, 1)
            self._current_name.setVisible(wide_index)
            buttons = ChartToolFlow() if wide_index else QHBoxLayout()
            self._favorite = QPushButton()
            self._favorite.clicked.connect(self._toggle_favorite)
            self._loadout = QPushButton()
            self._loadout.setProperty('orbit', 'primary')
            self._loadout.clicked.connect(lambda: self.open_loadout(self.item_list.currentItem().data(Qt.UserRole)))
            for button in (self._favorite, self.compare_btn, self._loadout):
                buttons.addWidget(button)
            tray_layout.addLayout(buttons)
            left_layout.addWidget(tray)

        for keys, action in (
            ('Ctrl+F', lambda: self.comparison_area.focus_search(self)),
            ('Ctrl+Shift+C', self.open_compare),
            ('Alt+Left', lambda: self.return_requested.emit() if not self._return_button.isHidden() else None),
            ('Alt+Right', lambda: self.forward_requested.emit() if not self._forward_button.isHidden() else None),
        ):
            if index_browser is not None:
                continue  # The enclosing document owns these shortcuts.
            shortcut = QShortcut(QKeySequence(keys), self)
            shortcut.setContext(Qt.WidgetWithChildrenShortcut)
            shortcut.activated.connect(action)
        self.search_input.setToolTip('Ctrl+F')
        self.compare_btn.setToolTip(self.compare_btn.toolTip() + ' (Ctrl+Shift+C)')
        self._return_button.setToolTip('Alt+Left')
        if is_units and index_browser is not None:
            self.item_list.installEventFilter(self)
        self.item_list.itemActivated.connect(self._on_explorer_item_clicked)
        self.item_list.itemClicked.connect(self._on_explorer_item_clicked)
        left_widget.setMinimumWidth(250)
        if index_browser is not None:
            self.item_list.setMinimumHeight(112)
        self._filter_combos = [self.category_combo]
        if is_units:
            self._filter_combos.extend((self.unit_type_combo, self._cost_cap))
        else:
            self._filter_combos.insert(0, self.nationality_combo)
        self._filter_combos.append(self.sort_combo)
        for combo in self._filter_combos:
            combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            combo.setMinimumContentsLength(4 if is_units and not wide_index else 9)
            combo.currentTextChanged.connect(combo.setToolTip)

        self._dps_refresh_pending = False
        self._catalog_scroll = None
        self._translate_browser()
        self.set_catalog_view('cards' if wide_index else index_browser.catalog_mode())
        self.init_categories()
        self._refresh_filter_tooltips()
        if index_browser is None:
            self.filter_items()
        else:
            self._sync_favorites()
        self._ui_language = get_language()

    def preferred_list_width(self, width):
        widths = self._catalog_host.settings.get('catalog_widths')
        saved = widths.get(self.data_key) if isinstance(widths, dict) else None
        default = 525 if self.data_key == 'Units' else 330
        preferred = saved if type(saved) is int and 250 <= saved <= 4096 else default
        return min(preferred, max(300, width - 440))

    def _comparison_layout(self, visible):
        self._heading.setVisible(not visible)
        self._result_count.setVisible(not visible)
        if self.data_key == 'Units':
            self._current_name.setVisible(not visible)
        else:
            # Let the comparison button wrap alongside the filters in the narrow list.
            (self._headline if visible else self._grid).removeWidget(self.compare_btn)
            (self._grid if visible else self._headline).addWidget(self.compare_btn)
            self.compare_btn.show()

    def _translate_browser(self):
        labels = {'Units': ('单位', 'Units'), 'Weapons': ('武器', 'Weapons'),
                  'Ammunitions': ('弹药', 'Ammunition')}
        self._heading.setText(local(*labels.get(self.data_key, (self.data_key, self.data_key))))
        self._view_modes = {'cards': local('图鉴', 'Gallery'), 'compact': local('紧凑', 'Compact'),
                            self._row_mode: local('参数表', 'Table')}
        self._mode_button.setToolTip(local('浏览模式与卡片指标', 'View and card readings'))
        self._mode_button.setText(self._view_modes[self._mode])
        self._table_header.update()
        if self.data_key == 'Units':
            self._advanced.setText(local('组合筛选', 'Filters'))
            self._only_favorites.setText(local('★ 收藏', '★ Favorites'))
            self._cost_cap.setItemText(0, local('点数不限', 'Any cost'))
            self._cost_cap.setAccessibleName(local('点数上限', 'Cost cap'))
            self._loadout.setText(local('调整配装', 'Loadout'))

    def set_catalog_host(self, host):
        """Keep the shell reference when this tab moves into its own window."""
        self._catalog_host = host
        host.document_closed.connect(self._forget_document)
        fields = host.settings.get('catalog_card_fields', {})
        if isinstance(fields, dict) and isinstance(fields.get(self.data_key), list):
            self._card_fields = [key for key in fields[self.data_key] if isinstance(key, str)][:3]
        self.set_catalog_view(host.settings.get(self._view_setting, 'cards'))
        if self.data_key == 'Units':
            host.installEventFilter(self)
            self._sync_favorites()

    def set_catalog_view(self, mode):
        self._mode = mode if mode in self._view_modes else 'cards'
        mode = self._mode
        self._mode_button.setText(self._view_modes[mode])
        set_card_mode(self, mode)
        if self._panel_document is not None and self._panel_document._floating_panel is self:
            return
        if self._catalog_host and self._catalog_host.settings.get(self._view_setting, 'cards') != mode:
            self._catalog_host.settings.set(self._view_setting, mode)
        peer = self._index_browser or self._record_panel
        if peer is not None and peer.catalog_mode() != mode:
            peer.set_catalog_view(mode)

    def catalog_mode(self):
        return self._mode

    def _record_panels(self):
        if self._record_panel is not None:
            yield self._record_panel
        for document in self._documents.values():
            if document._floating_panel is not None:
                yield document._floating_panel

    def new_record_panel(self, parent):
        panel = GenericExplorerWidget(self.data_key, self._detail_view_class, self.dm, parent, index_browser=self)
        panel.hide()
        return panel

    def record_panel(self):
        if self._record_panel is None:
            self._record_panel = self.new_record_panel(self)
        return self._record_panel

    def create_detail_view(self, document):
        view = self._detail_view_class(self.dm)
        view.in_catalog = True
        view.target_requested.connect(self._preview_target)
        view.request_compare.connect(lambda key, record: self._show_compare([record], owner=document))
        return view

    def _preview_selection(self, *_):
        if self._panel_document is not None:
            self._panel_document.preview_selection()

    def _forget_document(self, key):
        doc = self._documents.pop(key, None)
        if doc is not None:
            doc.release_panel()
            doc.comparison_area.close_all()

    def open_record(self, uid, *, field=None, browser=None):
        if self._index_browser is not None:
            return self._index_browser.open_record(uid, field=field, browser=self)
        host = self._catalog_host
        if host is None or uid not in self.dm.id_maps[self.data_key]:
            return None
        from_list = browser is not None and QApplication.focusWidget() in (browser.item_list, browser.search_input)
        key = ('unit' if self.data_key == 'Units' else self.data_key, uid)
        doc = host.document(key)
        if doc is None:
            if self.data_key == 'Units':
                doc = UnitDocument(self, uid)
            else:
                from badata_ui.catalog.ordnance_document import OrdnanceDocument
                doc = OrdnanceDocument(self, uid)
            self._documents[key] = doc
            doc.prepare_panel(browser or self)
            if self.comparison_area.tabs is not None:
                self.comparison_area.move_to(doc.comparison_area)
            host.open_document(key, doc.windowTitle(), doc, host.page_manager.id_for(self).value)
        else:
            doc.prepare_panel(browser)
            host.activate_document(key)
        host._remember_record(self.data_key, uid)
        if from_list and doc.panel is not None and doc.panel.isVisible():
            doc.panel.item_list.setFocus(Qt.OtherFocusReason)
        if field:
            anchor = doc.detail_view.show_navigation_target(field)
            if anchor is not None:
                self._outline_related_target(anchor)
        return doc.detail_view

    def open_loadout(self, uid):
        view = self.open_record(uid)
        if view is None:
            return False
        view.dossier_tabs.setCurrentIndex(1)
        return True

    def _sync_favorites(self):
        if self.data_key != 'Units' or self._catalog_host is None:
            return
        from badata_ui.shell.quick_search import _settings
        data, _ = _settings(self._catalog_host)
        favorites = set(data['favorite'])
        marked = {uid for uid in self.dm.id_maps.get('Units', {}) if f'Units/{uid}' in favorites}
        if marked != self._favorite_ids:
            self._favorite_ids = marked
            if self._only_favorites.isChecked():
                self.filter_items()
            self.item_list.viewport().update()
        self._update_tray()

    def _preview_target(self, ammo_id):
        if self._catalog_host is not None:
            self._catalog_host._open_dps_target(ammo_id=ammo_id)

    def _toggle_favorite(self):
        from badata_ui.shell.quick_search import _settings
        data, save = _settings(self._catalog_host)
        key = f'Units/{self.item_list.currentItem().data(Qt.UserRole)}'
        if key in data['favorite']:
            data['favorite'].remove(key)
        else:
            data['favorite'].insert(0, key)
        save()
        index = self._index_browser or self
        index._sync_favorites()
        for panel in index._record_panels():
            panel._sync_favorites()

    def _update_tray(self):
        if self.data_key != 'Units':
            return
        item = self.item_list.currentItem()
        self._favorite.setEnabled(item is not None and self._catalog_host is not None)
        self._loadout.setEnabled(item is not None)
        self._only_favorites.setEnabled(self._catalog_host is not None)
        marked = item is not None and item.data(Qt.UserRole) in self._favorite_ids
        self._favorite.setText(local('★ 已收藏', '★ Saved') if marked else local('☆ 收藏', '☆ Favorite'))
        self._current_name.setText(item.text() if item is not None else local('无匹配单位', 'No matches'))

    def _edit_unit_filters(self):
        dialog = UnitFilterDialog(self)
        dialog.exec()
        dialog.deleteLater()

    def _browsing_comparison(self):
        doc = self._panel_document
        return self.data_key == 'Units' and doc is not None and doc.comparison_area.tabs is not None

    def _on_explorer_item_clicked(self, item):
        if QApplication.keyboardModifiers() & (Qt.ControlModifier | Qt.ShiftModifier):
            return
        if self._browsing_comparison():
            # Keep the comparison mounted in this window, even when the selected
            # unit already has an independent dossier in another window.
            self._panel_document.browse_selection()
            return
        self._open_explorer_detail(item)

    def _open_search_result(self):
        if self._filter_timer.isActive():
            self._apply_filter_controls()
        self._open_explorer_detail()

    def _open_explorer_detail(self, item=None):
        item = item or self.item_list.currentItem()
        if item is not None:
            self.open_record(item.data(Qt.UserRole), browser=self)

    def _show_explorer_list(self, *, focus_search=False):
        (self.search_input if focus_search else self.item_list).setFocus()

    def eventFilter(self, watched, event):
        # Some Qt styles emit itemActivated on a single click as well as on Enter.
        if (event.type() == QEvent.KeyPress and watched is self.item_list
                and event.key() in (Qt.Key_Return, Qt.Key_Enter) and self._browsing_comparison()
                and not event.modifiers() & (Qt.ControlModifier | Qt.ShiftModifier)):
            self._open_explorer_detail()
            return True
        if watched is self._catalog_host and event.type() == QEvent.WindowActivate:
            if self.isVisible():
                self._sync_favorites()
            for panel in self._record_panels():
                if panel._panel_document is not None:
                    panel._sync_favorites()
        if hasattr(self, '_browser_icon_timer') and watched is self.item_list.viewport() and event.type() in (QEvent.Resize, QEvent.Show):
            self._queue_browser_icons()
            if event.type() == QEvent.Resize and self._panel_document is not None:
                QTimer.singleShot(0, self._panel_document, self._panel_document._ensure_current_visible)
            self._table_header.update()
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
        self._translate_browser()
        self._return_button.setText(tr("返回关联来源"))
        self._forward_button.setText('Forward' if get_language() == 'en' else '前进')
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
            self.item_list.viewport().update()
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
        for panel in self._record_panels():
            panel.retranslate_ui()
        if self._index_browser is None:
            for page in tuple(self._comparison_pages):
                page.retranslate_ui()
        for document in tuple(self._documents.values()):
            document.retranslate_ui()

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

    def showEvent(self, event):
        super().showEvent(event)
        if self.data_key == 'Units':
            self._sync_favorites()
        self._flush_dps_refresh()
        if self._catalog_scroll is not None:
            self.item_list.verticalScrollBar().setValue(self._catalog_scroll)
            self._catalog_scroll = None

    def hideEvent(self, event):
        self._catalog_scroll = self.item_list.verticalScrollBar().value()
        super().hideEvent(event)

    def refresh_dps(self, *, blacklist_changed):
        for panel in self._record_panels():
            panel.refresh_dps(blacklist_changed=blacklist_changed)
        getattr(self, '_filter_dps_cache', {}).clear()
        # Coalesce changes while a browser is offscreen; never rebuild unseen dossiers.
        self._dps_refresh_pending = True
        if self.isVisible():
            self._flush_dps_refresh()

    def _flush_dps_refresh(self):
        if not self._dps_refresh_pending:
            return
        self._dps_refresh_pending = False
        self.item_list.viewport().update()
        current = self.item_list.currentItem()
        if current is None:
            return
        if self.data_key != "Ammunitions" and self.sort_combo.currentIndex() >= 2:
            scroll = self.item_list.verticalScrollBar().value()
            self.filter_items()
            self.item_list.verticalScrollBar().setValue(scroll)

    def refresh_open_windows(self, blacklist_changed):
        for window in getattr(self, "_detached_windows", {}).values():
            view = window.findChild(BaseDetailView)
            if isinstance(view, (WeaponDetailView, AmmunitionDetailView)):
                index = view.dossier_tabs.currentIndex()
                if isinstance(view, WeaponDetailView):
                    view.render_weapon(window.record)
                else:
                    view.render_ammunition(window.record)
                view.dossier_tabs.setCurrentIndex(index)
        for document in tuple(self._documents.values()):
            document.refresh_dps(blacklist_changed)
        for page in tuple(self._comparison_pages):
            page._refresh_after_items_changed()

    def on_data_changed(self, snapshot):
        self.close_comparisons()
        if self._record_panel is not None:
            panel, self._record_panel = self._record_panel, None
            panel._filter_timer.stop()
            panel._browser_icon_timer.stop()
            panel._browser_icons.clear()
            panel.deleteLater()
        for window in tuple(getattr(self, "_detached_windows", {}).values()):
            window.close()
        self.reload_records()
        self._sync_favorites()
