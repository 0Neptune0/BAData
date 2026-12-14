from PySide6.QtCore import QTimer, Qt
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
from badata_ui.shell.guide import MainGuide
from badata_ui.shell.header import MissionMark
from badata_ui.shell.layout import WindowLayout
from badata_ui.shell.page_manager import PageId, PageManager, PageSpec
from badata_ui.shell.resources import ResourceActions
from badata_ui.theme import Appearance, make_gear_icon, make_help_icon, set_appearance


class MainWindow(
        MainGuide,
        ResourceActions,
        DataSourceActions,
        WindowAppearance,
        CatalogRouting,
        WindowLayout,
        QMainWindow):
    def __init__(self, data_dir=".", settings=None, user_data_dir=None, *, state_dir=None):
        super().__init__()
        self.setWindowTitle("BAData")
        self.resize(1400, 900)
        self.setMinimumSize(1050, 680)

        self.data_dir = data_dir
        self.settings = settings if settings is not None else AppSettings(state_dir if state_dir is not None else data_dir)
        self.settings.on_save_error = lambda error: QMessageBox.warning(
            self, 'BAData', f"{tr('无法保存应用设置。')}\n{error}")
        set_appearance(Appearance(self.settings.get('theme', 'dark'), self.settings.get('font_scale')))
        motion_policy.set_mode(self.settings.get("motion"))
        self._background_pixmap = None
        self.explorers = []

        self.dm = DataManager(data_dir, state_dir=state_dir)
        set_artwork_source(self.settings.get('unity_resource_path') or None)
        self._resource_output_dir = self.dm.resource_dir
        self._loaded_unity_resource_count = 0
        if any((self._resource_output_dir / name).exists() for name in ('resource_configs.json', 'active_snapshot.json')):
            try:
                self._loaded_unity_resource_count = self.dm.load_unity_resources(self._resource_output_dir)
            except (OSError, ValueError) as error:
                print(f"{tr('读取 Unity 资源数据失败: ')}{error}")

        shell = QWidget()
        self.shell = shell
        shell_layout = QVBoxLayout(shell)
        shell_layout.setContentsMargins(8, 8, 8, 8)
        shell_layout.setSpacing(6)

        self.user_data_dir = user_data_dir
        mission_header = self._make_header()
        shell_layout.addWidget(mission_header)

        # 内容区：标签页与设置页之间切换（设置不是标签页）。
        self.stack = QStackedWidget()
        shell_layout.addWidget(self.stack, 1)
        self.setCentralWidget(shell)

        self._build_content()
        self._restore_catalog_widths()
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
        header_layout.setContentsMargins(12, 8, 12, 8)
        header_layout.setSpacing(5)
        header_row = QHBoxLayout()
        header_row.setSpacing(10)
        header_layout.addLayout(header_row)
        header_row.addWidget(MissionMark())

        identity = QVBoxLayout()
        identity.setSpacing(1)
        mission_title = QLabel("BA DATA")
        mission_title.setObjectName("MissionTitle")
        mission_caption = QLabel("FLIGHT HARDWARE RECORDS  /  BA–01")
        mission_caption.setObjectName("MissionCaption")
        identity.addWidget(mission_title)
        identity.addWidget(mission_caption)
        header_row.addLayout(identity)
        header_row.addStretch()

        self.mod_selector = QComboBox()
        self.mod_selector.setObjectName("DataSourceSelector")
        self.mod_selector.setMinimumContentsLength(16)
        self.mod_selector.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.source_legend = QLabel()
        self.source_legend.setObjectName("SourceLegend")
        self.source_legend.setBuddy(self.mod_selector)
        header_row.addWidget(self.source_legend)
        self.mod_folder_button = QPushButton()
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
        header_row.insertWidget(header_row.indexOf(self.help_button), self.dps_target_button)
        self._update_dps_target_button()
        return mission_header

    def _build_content(self):
        """Mount the permanent tabs once. Appearance updates reuse their hosts."""

        self.tabs = DetachableTabWidget()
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
        for explorer in self.explorers:
            explorer.detail_view.request_navigate.connect(
                lambda table_key, item_id, source=explorer: self.navigate_to(table_key, item_id, source=source)
            )
            explorer.detached_navigate.connect(self.navigate_to)
            explorer.return_requested.connect(lambda source=explorer: self._return_to_relation(source))

        self.settings_page = self._make_settings_page()

        self.help_page = self._make_help_page()

        self.stack.addWidget(self.tabs)
        self.stack.addWidget(self.settings_page)
        self.stack.addWidget(self.help_page)
        self.stack.setCurrentWidget(self.tabs)

        # 语言切换后刷新顶栏按钮提示。
        if hasattr(self, "help_button"):
            self.help_button.setToolTip(f'{tr("帮助")} (F1)')
        if hasattr(self, "settings_button"):
            self.settings_button.setToolTip(tr("设置"))

    def open_settings(self):
        """齿轮按钮：直接切换到设置界面。"""
        self.stack.setCurrentWidget(self.settings_page)

    def _make_settings_page(self):
        page = SettingsPage(self.settings)
        page.language_changed.connect(self._on_language_changed)
        page.theme_changed.connect(self._on_theme_changed)
        page.font_scale_changed.connect(self._on_font_scale_changed)
        page.motion_changed.connect(self._on_motion_changed)
        page.unity_resource_requested.connect(self._extract_unity_resources)
        page.background_changed.connect(self.apply_background)
        page.background_view_changed.connect(self._on_background_view_changed)
        page.back_requested.connect(self.show_tabs)
        return page

    def _make_help_page(self):
        page = HelpPage()
        self._help_motion = FadeIn(page.heading)
        page.back_requested.connect(self.show_tabs)
        page.tour_requested.connect(self.start_tour)
        page.battle_tour_requested.connect(self._start_battle_tour)
        return page

    def open_help(self):
        """通过问号按钮或 F1 打开帮助。"""
        if self.stack.currentWidget() is self.help_page or getattr(self, "_tour_overlay", None) is not None:
            return
        self.stack.setCurrentWidget(self.help_page)
        self._help_motion.start()

    def show_tabs(self):
        self.stack.setCurrentWidget(self.tabs)

    def _update_dps_target_button(self):
        target = self.dm.dps_target
        kind = tr("步兵 (Infantry)") if target.kind == "infantry" else tr("载具")
        text = f"{tr('DPS 目标')}：{kind} · {target.distance:g} m"
        if target.cover_reduction:
            text += f" · {tr('掩体减伤')} {target.cover_reduction:g}%"
        self.dps_target_button.setText(text)
        self.dps_target_button.setToolTip(tr("设置伤害目标、装甲、估算距离和掩体减伤"))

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
        return DeckPage(self.dm, settings=self.settings)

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
        target = next((explorer for explorer in self.explorers if explorer.data_key == table_key), None)
        if target is not None:
            window = target.window()
            if window.isMinimized():
                window.setWindowState(window.windowState() & ~Qt.WindowState.WindowMinimized)
            window.raise_()
            window.activateWindow()

    def _create_battle(self):
        from badata_ui.battle_dialog import BattlePage
        page = BattlePage(self.dm)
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

    def _open_dps_target(self):
        dialog = QDialog(self)
        dialog.setWindowTitle(tr("DPS 目标"))
        layout = QVBoxLayout(dialog)
        presets = armor_presets(self.dm.get_unit_armor(unit, []) for unit in self.dm.raw_data.get("Units", ())
                                if unit.get("Type") == 4)
        infantry = infantry_armor_presets(self.dm.get_unit_armor(unit, [])
                                         for unit in self.dm.raw_data.get("Units", ()) if unit.get("Type") == 2)
        editor = DpsTargetEditor(self.dm.dps_target, presets, dialog, infantry_presets=infantry)
        layout.addWidget(editor)
        note = QLabel(tr("预设来自当前数据源的默认装甲；地面载具采用正面数据，括号内为单位数。"))
        note.setWordWrap(True)
        layout.addWidget(note)
        apply_button = QPushButton(tr("应用"))
        apply_button.clicked.connect(dialog.accept)
        layout.addWidget(apply_button)
        if dialog.exec() == QDialog.Accepted and editor.target() != self.dm.dps_target:
            self.dm.dps_target = editor.target()
            self._update_dps_target_button()
            self._refresh_all_dps(blacklist_changed=False)
            self._dps_motion.start()

    def _refresh_all_dps(self, *, blacklist_changed=True):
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
        if not self.page_manager.can_close_all():
            event.ignore()
            return
        # A rejected close must not cancel the data source the user is waiting for.
        if self._source_session is not None:
            self._source_session.shutdown()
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
