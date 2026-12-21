from PySide6.QtCore import QTimer, Qt, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QComboBox, QDialog, QFrame, QHBoxLayout, QLabel, QMainWindow, QMessageBox, QPushButton,
    QStackedWidget, QToolButton, QVBoxLayout, QWidget,
)
from badata.battle.dps_mechanics import armor_presets, infantry_armor_presets
from badata.core.app_settings import AppSettings
from badata.data.data_manager import DataManager
from badata.i18n.i18n import get_language, set_language, tr
from badata_ui.catalog.explorer import GenericExplorerWidget
from badata_ui.catalog.ordnance import AmmunitionDetailView, WeaponDetailView
from badata_ui.catalog.unit.page import UnitDetailView
from badata_ui.dps_target import DpsTargetEditor
from badata_ui.help.page import HelpPage
from badata_ui.motion import FadeIn, motion_policy
from badata_ui.record_artwork import set_artwork_source
from badata_ui.settings.page import SettingsPage
from badata_ui.shell.appearance import WindowAppearance
from badata_ui.shell.catalog_navigation import CatalogRouting
from badata_ui.shell.data_sources import DataSourceActions
from badata_ui.shell.detachable_tabs import DetachableTabWidget
from badata_ui.shell.documents import DocumentWorkspace
from badata_ui.shell.guide import MainGuide
from badata_ui.shell.header import Brand, SearchButton, symbol
from badata_ui.shell.navigation import Navigation
from badata_ui.shell.home import HomePage
from badata_ui.shell.layout import WindowLayout
from badata_ui.shell.page_manager import PageId, PageManager, PageSpec
from badata_ui.shell.resources import ResourceActions
from badata_ui.theme import (Appearance, is_light_theme, make_gear_icon, make_help_icon,
                             set_appearance)


class MainWindow(
        MainGuide,
        DocumentWorkspace,
        ResourceActions,
        DataSourceActions,
        WindowAppearance,
        CatalogRouting,
        WindowLayout,
        QMainWindow):
    document_closed = Signal(object)
    workspace_changed = Signal()

    def __init__(self, data_dir=".", settings=None, user_data_dir=None, *, state_dir=None):
        super().__init__()
        self.setWindowTitle("BAData")
        self.resize(1400, 900)
        self.setMinimumSize(820, 590)

        self.data_dir = data_dir
        self.settings = settings if settings is not None else AppSettings(state_dir if state_dir is not None else data_dir)
        self.settings.on_save_error = lambda error: QMessageBox.warning(
            self, 'BAData', f"{tr('无法保存应用设置。')}\n{error}")
        set_appearance(Appearance.from_settings(self.settings))
        motion_policy.set_mode(self.settings.get("motion"))
        self._background_pixmap = None
        self.explorers = []

        self.dm = DataManager(data_dir, state_dir=state_dir)
        self._resource_output_dir = self.dm.resource_dir
        self._loaded_unity_resource_count = 0
        if any((self._resource_output_dir / name).exists() for name in ('resource_configs.json', 'active_snapshot.json')):
            try:
                self._loaded_unity_resource_count = self.dm.load_unity_resources(self._resource_output_dir)
            except (OSError, ValueError) as error:
                print(f"{tr('读取 Unity 资源数据失败: ')}{error}")

        set_artwork_source(self.settings.get('unity_resource_path') or None, mod_dir=self.dm.mod_dir)
        shell = QWidget()
        self.shell = shell
        shell_layout = QVBoxLayout(shell)
        shell_layout.setContentsMargins(0, 0, 0, 0)
        shell_layout.setSpacing(0)

        self.user_data_dir = user_data_dir
        mission_header = self._make_header()
        shell_layout.addWidget(mission_header)

        self.stack = QStackedWidget()
        self._utility_history = []
        workspace = QHBoxLayout()
        workspace.setSpacing(0)
        shell_layout.addLayout(workspace, 1)
        content = QVBoxLayout()
        content.setSpacing(0)
        workspace.addLayout(content, 1)
        content.addWidget(self.stack, 1)
        self.setCentralWidget(shell)

        self._build_content()
        self._build_documents()
        content.insertWidget(0, self.document_bar)
        self.navigation = Navigation(self)
        workspace.insertWidget(0, self.navigation)
        self._translate_navigation()
        self.navigation.sync()
        self._init_catalog_save_timer()
        self._sync_header()
        self._update_data_source_status()
        if self._loaded_unity_resource_count:
            self.settings_page.show_resource_status(
                f"{tr('已加载 ')}{self._loaded_unity_resource_count}{tr(' 个 Unity 资源对象。')}\n"
                f"{self.dm.data_source_status()}"
            )

        # 黑名单变化回调只注册一次，内部遍历当前浏览器列表。
        self.dm.register_blacklist_callback(self._refresh_all_dps)

        self.apply_background(self.settings.get("background", ""))

        # 首次运行：播放分步高亮引导（帮助页可随时通过 “?” 打开）。
        if not self.settings.get("tour_seen", False):
            self.settings.set("tour_seen", True)
            self.settings.set("help_seen", True)
            QTimer.singleShot(350, self.start_tour)

    def _make_header(self):
        mission_header = QFrame()
        mission_header.setObjectName("MissionHeader")
        header_layout = QVBoxLayout(mission_header)
        header_layout.setContentsMargins(16, 10, 16, 12)
        header_layout.setSpacing(5)
        header_row = self._header_row = QHBoxLayout()
        header_row.setSpacing(10)
        header_layout.addLayout(header_row)
        self.home_button = Brand()
        self.home_button.clicked.connect(self.open_home)
        header_row.addWidget(self.home_button)
        self.search_button = SearchButton()
        self.search_button.setIcon(symbol('search', '#c5d3d8'))
        self.search_button.clicked.connect(self._quick_search)
        header_row.addWidget(self.search_button, 1)

        self.mod_selector = QComboBox()
        self.mod_selector.setObjectName("DataSourceSelector")
        self.mod_selector.setMinimumContentsLength(12)
        self.mod_selector.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.source_light = QLabel('●')
        header_row.addWidget(self.source_light)
        self.mod_folder_button = QToolButton()
        self.mod_folder_button.setToolButtonStyle(Qt.ToolButtonIconOnly)
        self.mod_folder_button.setIcon(symbol('folder', '#e4eced'))
        self.mod_folder_button.clicked.connect(self._choose_mod_folder)
        self._scan_mod_sources()
        self.mod_selector.currentIndexChanged.connect(self._on_mod_changed)
        header_row.addWidget(self.mod_selector)
        header_row.addWidget(self.mod_folder_button)

        source_row = QHBoxLayout()
        self._source_status = QLabel()
        self._source_status.setTextFormat(Qt.PlainText)
        self._source_status.setWordWrap(True)
        source_row.addWidget(self._source_status, 1)
        self._retry_source_button = QPushButton()
        self._retry_source_button.clicked.connect(self._retry_data_source)
        source_row.addWidget(self._retry_source_button)
        self._source_details_button = QToolButton()
        self._source_details_button.setCheckable(True)
        self._source_details_button.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self._source_details_button.toggled.connect(self._toggle_source_details)
        source_row.addWidget(self._source_details_button)
        header_layout.addLayout(source_row)
        self._source_details = QLabel()
        self._source_details.setTextFormat(Qt.PlainText)
        self._source_details.setWordWrap(True)
        self._source_details.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
        header_layout.addWidget(self._source_details)

        # 帮助入口：问号图标按钮
        self.help_button = QToolButton()
        self.help_button.setObjectName("HelpButton")
        self.help_button.setIcon(make_help_icon(22))
        self.help_button.setToolTip(f'{tr("帮助")} (F1)')
        self.help_button.setAutoRaise(True)
        self.help_button.setFixedSize(28, 28)
        self.help_button.clicked.connect(self.open_help)
        self.help_shortcut = QShortcut(QKeySequence.StandardKey.HelpContents, self)
        self.help_shortcut.activated.connect(self.open_help)
        self.search_shortcut = QShortcut(QKeySequence('Ctrl+K'), self)
        self.search_shortcut.setContext(Qt.ApplicationShortcut)
        self.search_shortcut.setAutoRepeat(False)
        self.search_shortcut.activated.connect(self._quick_search)
        self.theme_button = QPushButton()
        self.theme_button.clicked.connect(lambda: self._on_theme_changed('dark' if is_light_theme() else 'light'))
        header_row.addWidget(self.theme_button)
        header_row.addWidget(self.help_button)

        # 设置入口：齿轮图标按钮
        self.settings_button = QToolButton()
        self.settings_button.setObjectName("SettingsButton")
        self.settings_button.setIcon(make_gear_icon(22))
        self.settings_button.setToolTip(tr("设置"))
        self.settings_button.setAutoRaise(True)
        self.settings_button.setFixedSize(28, 28)
        self.settings_button.clicked.connect(self.open_settings)
        header_row.addWidget(self.settings_button)
        self.dps_target_button = QPushButton()
        self._dps_motion = FadeIn(self.dps_target_button)
        self.dps_target_button.clicked.connect(self._open_dps_target)
        header_row.insertWidget(header_row.indexOf(self.theme_button), self.dps_target_button)
        self._action_row = QHBoxLayout()
        self._action_row.addStretch()
        header_layout.insertLayout(1, self._action_row)
        self._update_dps_target_button()
        return mission_header

    def _build_content(self):
        """Mount the permanent tabs once. Appearance updates reuse their hosts."""

        self.tabs = DetachableTabWidget()
        self.tabs.tabBar().hide()
        self.page_manager = PageManager(self.tabs, self.stack)
        register = self.page_manager.register
        self.unit_explorer = register(PageSpec(PageId.UNITS, ' 单位概览 (Units) ',
            lambda: GenericExplorerWidget('Units', UnitDetailView, self.dm), lazy=False))
        self.weapon_explorer = register(PageSpec(PageId.WEAPONS, ' 武器系统 (Weapons) ',
            lambda: GenericExplorerWidget('Weapons', WeaponDetailView, self.dm), lazy=False))
        self.ammo_explorer = register(PageSpec(PageId.AMMUNITION, ' 弹药库 (Ammunitions) ',
            lambda: GenericExplorerWidget('Ammunitions', AmmunitionDetailView, self.dm), lazy=False))
        self.explorers = [self.unit_explorer, self.weapon_explorer, self.ammo_explorer]
        register(PageSpec(PageId.BATTLE, '模拟战斗', self._create_battle))
        register(PageSpec(PageId.DECK, '卡组编辑', self._create_deck))
        register(PageSpec(PageId.REPLAY, '游戏回放', self._create_replay))
        register(PageSpec(PageId.ANALYTICS, '数据分析', self._create_analytics))
        self._relation_history = []
        self._relation_forward = []
        self._search_pairs = {}
        for explorer in self.explorers:
            explorer.set_catalog_host(self)
            explorer.detached_navigate.connect(self.navigate_to)
            explorer.return_requested.connect(lambda source=explorer: self._return_to_relation(source))
            explorer.forward_requested.connect(lambda source=explorer: self._forward_to_relation(source))

        self.settings_page = self._make_settings_page()

        self.help_page = self._make_help_page()

        self.stack.addWidget(self.tabs)
        self.stack.addWidget(self.settings_page)
        self.stack.addWidget(self.help_page)
        self.home_page = HomePage(self)
        self.stack.addWidget(self.home_page)
        self.stack.setCurrentWidget(self.home_page)

    def _translate_navigation(self):
        en = get_language() == 'en'
        self.home_button.setAccessibleName('BA DATA · Home' if en else 'BA DATA · 综合首页')
        self.home_button.setToolTip(self.home_button.accessibleName())
        self.search_button.setText('Global search' if en else '全局搜索')
        self.search_button.setToolTip(self.search_button.text() + '  Ctrl+K')
        self.help_button.setAccessibleName(tr('帮助'))
        self.settings_button.setAccessibleName(tr('设置'))
        self.navigation.translate()
        self._translate_documents()
        self._sync_appearance()

    def _sync_appearance(self):
        if not hasattr(self, 'navigation'):
            return
        en = get_language() == 'en'
        self.theme_button.setText(('Night' if en else '夜间') if is_light_theme() else ('Day' if en else '日间'))
        self.help_button.setIcon(make_help_icon(22, '#e4eced'))
        self.settings_button.setIcon(make_gear_icon(22, '#e4eced'))
        self.navigation.apply_style()
        self.home_page.apply_style()
        self._sync_header()

    def open_loadout(self, uid=None):
        page = self.unit_explorer
        key = self.active_document_key()
        if uid is None and isinstance(key, tuple) and key[0] == 'unit':
            doc = self.document(key)
            if doc.displayed_uid is not None:
                doc.open_loadout()
            return
        if uid is None and self.stack.currentWidget() is not self.home_page:
            item = page.item_list.currentItem()
            uid = item.data(Qt.UserRole) if item else None
        if uid is None:
            uid = self.home_page.feature.uid
        if uid is None or not page.open_loadout(uid):
            self._show_explorer(page)
            page._show_explorer_list(focus_search=True)

    def open_comparison(self, uid=None):
        key = self.active_document_key()
        if uid is None and key is not None and self.stack.currentWidget().owner in self.catalog_owners:
            self.document(key).open_compare()
            return
        page = self.tabs.currentWidget()
        if uid is not None or page not in self.explorers or self.stack.currentWidget() is not self.tabs:
            page = self.unit_explorer
        if uid is None:
            page.open_compare()
        elif uid in self.dm.id_maps.get('Units', {}):
            page._open_record_compare('Units', self.dm.id_maps['Units'][uid])

    def _quick_search(self):
        from badata_ui.shell.quick_search import open_search
        open_search(self, self.sender() is self.search_shortcut)
        if self.stack.currentWidget() is self.home_page:
            self.home_page.refresh()

    def open_home(self):
        self.home_page.refresh()
        self.stack.setCurrentWidget(self.home_page)

    def open_tactical_map(self):
        if self.activate_document('map'):
            return
        if self._source_session is not None and self._source_session.state.loading:
            self.statusBar().showMessage(
                'Data source is changing. Open the map when loading finishes.' if get_language() == 'en'
                else '正在切换数据源，请加载完成后再打开战术地图。', 4000)
            return
        from badata_ui.tactical_map import show_tactical_map
        show_tactical_map(self)

    def _open_matrix(self):
        if not self.activate_document('matrix'):
            from badata_ui.battle_matrix import show_battle_matrix
            show_battle_matrix(self)

    def _open_history(self):
        from badata_ui.shell.version_history import show_history
        deck = self._deck_editor._deck if self._deck_editor is not None else None
        show_history(self, self.dm, deck=deck)

    def open_settings(self):
        self._open_utility('settings_page')

    def _open_utility(self, name):
        # Store page names because language changes rebuild Settings and Help.
        current = self.stack.currentWidget()
        if current is getattr(self, name):
            return
        key = self.active_document_key()
        if key is not None:
            self._utility_history = [('document', key)]
        elif current in (self.tabs, self.home_page):
            self._utility_history = ['home_page' if current is self.home_page else 'tabs']
        elif self._utility_history and self._utility_history[-1] == name:
            self._utility_history.pop()
        else:
            self._utility_history.append('settings_page' if current is self.settings_page else 'help_page')
        self._show_utility(name)

    def _show_utility(self, name):
        if name == 'settings_page':
            self.settings_page.sync_preferences()
        self.stack.setCurrentWidget(getattr(self, name))
        if name == 'help_page':
            self._help_motion.start()

    def _return_from_utility(self):
        name = self._utility_history.pop() if self._utility_history else 'tabs'
        if isinstance(name, tuple):
            if not self.activate_document(name[1]):
                self._return_to_workspace()
        elif name == 'home_page':
            self.open_home()
        elif name == 'tabs':
            self._return_to_workspace()
        else:
            self._show_utility(name)

    def _make_settings_page(self):
        page = SettingsPage(self.settings)
        page.language_changed.connect(self._on_language_changed)
        page.theme_changed.connect(self._on_theme_changed)
        page.accent_changed.connect(self._on_accent_changed)
        page.density_changed.connect(self._on_density_changed)
        page.help_requested.connect(self._open_shortcuts)
        page.dps_target_requested.connect(self._open_dps_target)
        page.catalog_view_changed.connect(self.unit_explorer.set_catalog_view)
        page.font_scale_changed.connect(self._on_font_scale_changed)
        page.motion_changed.connect(self._on_motion_changed)
        page.unity_resource_requested.connect(self._extract_unity_resources)
        page.background_changed.connect(self.apply_background)
        page.background_view_changed.connect(self._on_background_view_changed)
        page.back_requested.connect(self._return_from_utility)
        return page

    def _make_help_page(self):
        page = HelpPage()
        self._help_motion = FadeIn(page.heading)
        page.back_requested.connect(self._return_from_utility)
        page.tour_requested.connect(self.start_tour)
        page.battle_tour_requested.connect(self._start_battle_tour)
        return page

    def open_help(self):
        """通过问号按钮或 F1 打开帮助。"""
        if self.stack.currentWidget() is self.help_page or getattr(self, "_tour_overlay", None) is not None:
            return
        self._open_utility('help_page')

    def _open_shortcuts(self):
        self.open_help()
        if self.stack.currentWidget() is self.help_page:
            self.help_page.focus_shortcuts()

    def _update_dps_target_button(self):
        target = self.dm.dps_target
        kind = tr("步兵 (Infantry)") if target.kind == "infantry" else tr("载具")
        text = f"{tr('DPS 目标')}：{kind} · {target.distance:g} m"
        if target.cover_reduction:
            text += f" · {tr('掩体减伤')} {target.cover_reduction:g}%"
        self.dps_target_button.setText(f"DPS  ·  {target.distance:g} m")
        self.dps_target_button.setAccessibleName(text)
        self.dps_target_button.setToolTip(text + '\n' + tr("设置伤害目标、装甲、估算距离和掩体减伤"))

    @property
    def _deck_editor(self):
        return self.page_manager.page(PageId.DECK)

    @property
    def _battle_dialog(self):
        return self.page_manager.page(PageId.BATTLE)

    @property
    def _replay_dialog(self):
        return self.page_manager.page(PageId.REPLAY)

    @property
    def _analytics_center(self):
        return self.page_manager.page(PageId.ANALYTICS)

    def _create_deck(self):
        from badata_ui.deck_editor import DeckPage
        page = DeckPage(self.dm, settings=self.settings)
        page.app_host = self
        return page

    def current_replay(self):
        return self.page_manager.page(PageId.REPLAY)

    def activate_replay(self):
        return self.page_manager.activate(PageId.REPLAY)

    def analyze_replay(self, replay):
        center = self._open_analytics()
        if center is not None:
            center.analyze_replay(replay)
        return center

    def _create_analytics(self):
        from badata_ui.analytics.center import AnalyticsPage
        return AnalyticsPage(self, self.current_replay())

    def _create_replay(self):
        from badata_ui.replay_dialog import ReplayPage
        page = ReplayPage(self)
        page.catalog_requested.connect(self._open_replay_catalog_record)
        page.replay_opened.connect(self.home_page.remember_replay)
        return page

    def _open_deck_editor(self):
        return self.page_manager.activate(PageId.DECK)

    def _open_analytics(self):
        return self.page_manager.activate(PageId.ANALYTICS)

    def _open_replay(self):
        return self.activate_replay()

    def _open_replay_catalog_record(self, table_key, item_id):
        if (table_key not in ('Units', 'Weapons', 'Ammunitions') or type(item_id) is not int
                or item_id not in self.dm.id_maps.get(table_key, {})):
            return
        self.navigate_to(table_key, item_id)
        self.raise_()
        self.activateWindow()

    def _create_battle(self):
        from badata_ui.battle_dialog import BattlePage
        page = BattlePage(self.dm)
        page.matrix_requested.connect(self._open_matrix)
        for record in self.unit_explorer.selected_comparison_records():
            page.add_compare_item('Units', record['Id'])
            if len(page.items) == 2:
                break
        page.drop_zone.update_hint()
        page.close_requested.connect(self._return_from_battle_tour)
        return page

    def _open_battle(self):
        return self.page_manager.activate(PageId.BATTLE)

    def _start_battle_tour(self):
        page = self._open_battle()
        if page is not None:
            page.start_guide()

    def _return_from_battle_tour(self):
        if self._battle_dialog is not None and self._battle_dialog.guide_active():
            self.stack.setCurrentWidget(self.help_page)

    def _open_dps_target(self, *_, ammo_id=None):
        dialog = QDialog(self)
        dialog.setWindowTitle(tr("DPS 目标"))
        layout = QVBoxLayout(dialog)
        presets = armor_presets(self.dm.get_unit_armor(unit, []) for unit in self.dm.raw_data.get("Units", ())
                                if unit.get("Type") == 4)
        infantry = infantry_armor_presets(self.dm.get_unit_armor(unit, [])
                                         for unit in self.dm.raw_data.get("Units", ()) if unit.get("Type") == 2)
        editor = DpsTargetEditor(self.dm.dps_target, presets, dialog, infantry_presets=infantry)
        key = self.active_document_key()
        if ammo_id is None and isinstance(key, tuple) and key[0] == 'Ammunitions':
            ammo_id = self.document(key).displayed_uid
        elif ammo_id is None:
            item = self.ammo_explorer.item_list.currentItem()
            ammo_id = item.data(Qt.UserRole) if item is not None else None
        editor.enable_preview(self.dm, ammo_id)
        layout.addWidget(editor)
        note = QLabel(tr("预设来自当前数据源的默认装甲；地面载具采用正面数据，括号内为单位数。"))
        note.setWordWrap(True)
        layout.addWidget(note)
        apply_button = QPushButton(tr("应用"))
        apply_button.setProperty('orbit', 'primary')
        apply_button.clicked.connect(dialog.accept)
        layout.addWidget(apply_button)
        if dialog.exec() == QDialog.Accepted and editor.target() != self.dm.dps_target:
            self.dm.dps_target = editor.target()
            self._update_dps_target_button()
            self._refresh_all_dps(blacklist_changed=False)
            self._dps_motion.start()

    def _refresh_all_dps(self, *, blacklist_changed=True):
        from badata_ui.charts.workbench import Panel
        for panel in self.findChildren(Panel):
            if panel.dm is self.dm and not panel.tasks.closed:
                panel.invalidate()
        for pair in tuple(self._search_pairs.values()):
            pair.refresh_dps(blacklist_changed)
        for explorer in self.explorers:
            explorer.refresh_dps(blacklist_changed=blacklist_changed)
            explorer.refresh_open_windows(blacklist_changed)

    def _on_language_changed(self, lang):
        if lang == get_language():
            return
        set_language(lang)
        self.settings.set("language", lang)
        # 重建页面会销毁发出信号的设置页，延后到事件循环下一轮执行。
        if not getattr(self, "_language_refresh_pending", False):
            self._language_refresh_pending = True
            QTimer.singleShot(0, self._rebuild_after_language)

    def closeEvent(self, event):
        if not self._can_close_documents() or not self.page_manager.can_close_all():
            event.ignore()
            return
        # A rejected close must not cancel the data source the user is waiting for.
        if self._source_session is not None:
            self._source_session.shutdown()
        self._discard_documents()
        for explorer in self.explorers:
            explorer.close_comparisons()
        self.page_manager.shutdown()
        timer = getattr(self, '_catalog_save_timer', None)
        if timer is not None and timer.isActive():
            timer.stop()
            self.settings.save()
        worker = getattr(self, "_resource_extraction_worker", None)
        if worker is not None and worker.isRunning():
            worker.wait()
        super().closeEvent(event)

    def _refresh_data_views(self):
        self._update_data_source_status()
        self.page_manager.data_changed(self.dm, rebuild=(PageId.BATTLE,))
        self.home_page.refresh()
