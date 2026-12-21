"""Unit-specific dossier actions and temporary loadouts."""
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QPushButton

from badata.i18n.i18n import get_language, tr
from badata_ui.catalog.document import CatalogDocument
from badata_ui.replay_unit_actions import send_configuration
from .page import UnitDetailView
from .profiles import local


class UnitDocument(CatalogDocument):
    def __init__(self, explorer, uid):
        super().__init__(explorer, uid)
        self.battle = QPushButton()
        self.battle.setProperty('orbit', 'primary')
        self.battle.clicked.connect(self._battle)
        self.action_bar.addWidget(self.battle)
        self.comparison_area.visibility_changed.connect(self._update_preview_label)
        self._translate()
        self.detail_view = view = UnitDetailView(explorer.dm, profiles=explorer.profiles)
        view.in_catalog = True
        self.pages.insertWidget(0, view)
        self.pages.setCurrentWidget(view)
        view.render_unit(self.record)
        view.config_changed.connect(lambda: explorer._refresh_unit_dps(uid))
        view.compare_loadout.connect(self.open_compare)
        view.battle_loadout.connect(self._battle)
        view.request_navigate.connect(lambda table, target: self.host.navigate_to(table, target, source=self))
        view.dossier_page_changed.connect(lambda _: self.host.navigation.sync() if self.isVisible() else None)

    def browse_selection(self):
        # currentItemChanged schedules a preview before the click arrives. Finish
        # it now without rendering an already displayed unit a second time.
        if self._preview_timer.isActive():
            self._preview_timer.stop()
            self._show_preview()

    def _show_preview(self):
        uid = self.displayed_uid
        if uid is None or uid == self.uid:
            return
        if self._preview is None:
            view = self._preview = UnitDetailView(self.explorer.dm, profiles=self.explorer.profiles)
            view._temporary_loadout = True
            view.in_catalog = True
            self.pages.addWidget(view)
            view.request_navigate.connect(self._navigate_preview)
            view.compare_loadout.connect(self.open_compare)
            view.battle_loadout.connect(self._battle)
            view.dossier_page_changed.connect(lambda _: self.host.navigation.sync() if self.isVisible() else None)
        self._preview.render_unit(self.explorer.dm.id_maps['Units'][uid])
        self._show_page(self._preview)

    def open_loadout(self):
        if self.displayed_uid is not None:
            return self.panel.open_loadout(self.displayed_uid)
        return False

    def _compare_shortcut(self):
        panel = self.panel
        focused = QApplication.focusWidget()
        if focused is not None and panel.isAncestorOf(focused):
            panel.open_compare()
        else:
            self.open_compare()

    def open_compare(self):
        self.browse_selection()
        view = self.displayed_view
        if view is None:
            return
        uid = view.current_unit_id
        chosen = self.panel.selected_comparison_records()
        others = [item for item in chosen if item['Id'] != uid] if len(chosen) > 1 else []
        current = {**self.explorer.dm.id_maps['Units'][uid], '__options': list(view.current_selected_options)}
        return self.explorer._show_compare([current, *others], baseline_index=0, owner=self)

    def _battle(self):
        view = self.displayed_view
        if view is not None:
            send_configuration(self.host, 'battle', view.current_unit_id, list(view.current_selected_options))

    def refresh_dps(self, blacklist_changed):
        for view in (self.detail_view, self._preview):
            if view is not None:
                view.refresh_dps(blacklist_changed=blacklist_changed)

    def _update_preview_label(self):
        if self.comparison_area.tabs is not None:
            self.preview_button.setText(local('对比预览 · 临时配装 · 打开资料卡（Enter）',
                                              'Compare · Trial loadout · Open dossier (Enter)'))
        else:
            self.preview_button.setText(local('临时配装 · 打开资料卡（Enter）',
                                              'Trial loadout · Open dossier (Enter)'))

    def _translate(self):
        name = self.record.get('HUDName') or self.record.get('Name') or f'#{self.uid}'
        self.setWindowTitle(local('单位资料卡', 'Unit Dossier') + ' · ' + name)
        self.back.setText(local('返回单位列表', 'Back to units'))
        self._update_preview_label()
        self._return_button.setText(tr('返回关联来源'))
        self._forward_button.setText(local('前进', 'Forward'))
        self.compare.setText(local('对比配装', 'Compare loadout'))
        self.battle.setText(local('模拟战斗', 'Battle'))

    def retranslate_ui(self):
        if self._language == get_language():
            return
        self._language = get_language()
        self._translate()
        self._apply_panes()
        if self.displayed_view is self._preview or self.pages.currentWidget() is self.empty:
            self.preview_selection()
        view = self.detail_view
        tabs = view.dossier_tabs
        index = tabs.currentIndex()
        offsets = [(tabs.widget(i).horizontalScrollBar().value(), tabs.widget(i).verticalScrollBar().value())
                   for i in range(tabs.count())]
        link = view._loadout_links.currentData()
        loadouts = (view._ab_original, view._ab_choices.copy(), view._ab_active) if view.option_combo_map else None
        view.render_unit(self.record, loadouts=loadouts)
        tabs = view.dossier_tabs
        tabs.setCurrentIndex(index)
        if link is not None:
            view._loadout_links.setCurrentIndex(max(0, view._loadout_links.findData(link)))

        def restore_scroll():
            for i, (x, y) in enumerate(offsets):
                tabs.widget(i).horizontalScrollBar().setValue(x)
                tabs.widget(i).verticalScrollBar().setValue(y)

        QTimer.singleShot(0, tabs, restore_scroll)
