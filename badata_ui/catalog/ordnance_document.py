"""Weapon and ammunition dossiers in the document workspace."""
from PySide6.QtCore import QTimer

from badata.i18n.i18n import get_language, tr
from .document import CatalogDocument
from .unit.profiles import local


class OrdnanceDocument(CatalogDocument):
    def __init__(self, explorer, uid):
        super().__init__(explorer, uid)
        self._translate()
        self.detail_view = view = explorer.create_detail_view(self)
        view.request_navigate.connect(lambda table, target: self.host.navigate_to(table, target, source=self))
        self.pages.addWidget(view)
        self._render(view, self.record)
        self.pages.setCurrentWidget(view)

    def _render(self, view, record):
        if self.data_key == 'Weapons':
            view.render_weapon(record)
        else:
            view.render_ammunition(record)

    def _show_preview(self):
        uid = self.displayed_uid
        if uid is None or uid == self.uid:
            return
        if self._preview is None:
            self._preview = self.explorer.create_detail_view(self)
            self.pages.addWidget(self._preview)
            self._preview.request_navigate.connect(self._navigate_preview)
        self._render(self._preview, self.explorer.dm.id_maps[self.data_key][uid])
        self._show_page(self._preview)

    def open_compare(self):
        return self.panel.open_compare()

    def _refresh_view(self, view, record):
        tabs = view.dossier_tabs
        index = tabs.currentIndex()
        mount = None
        if self.data_key == 'Weapons':
            mount = (view.weapon_panel.carrier.currentData(), view.weapon_panel.ammo.currentData())
        impact = None
        related = {}
        if self.data_key == 'Ammunitions':
            impact = view.impact_panel.selection() if view.impact_panel else view._impact_selection
            related = {key: box.currentData() for key, box in view.related_choices.items()}
        offsets = [(tabs.widget(i).horizontalScrollBar().value(), tabs.widget(i).verticalScrollBar().value())
                   for i in range(tabs.count())]
        self._render(view, record)
        tabs = view.dossier_tabs
        tabs.setCurrentIndex(index)
        if mount:
            view.weapon_panel.select_mount(*mount)
        for key, uid in related.items():
            box = view.related_choices.get(key)
            if box is not None:
                box.setCurrentIndex(max(0, box.findData(uid)))
        if impact:
            view._impact_selection = impact
            if view.impact_panel:
                view.impact_panel.restore(impact)

        def restore_scroll():
            for i, (x, y) in enumerate(offsets):
                tabs.widget(i).horizontalScrollBar().setValue(x)
                tabs.widget(i).verticalScrollBar().setValue(y)

        QTimer.singleShot(0, tabs, restore_scroll)

    def refresh_dps(self, blacklist_changed):
        self._refresh_view(self.detail_view, self.record)
        if self._preview is not None and self.displayed_view is self._preview:
            self._refresh_view(self._preview, self.explorer.dm.id_maps[self.data_key][self.displayed_uid])

    def _translate(self):
        weapon = self.data_key == 'Weapons'
        name = self.record.get('HUDName') or self.record.get('Name') or f'#{self.uid}'
        self.setWindowTitle((local('武器资料卡', 'Weapon Dossier') if weapon else local('弹药资料卡', 'Ammunition Dossier')) + ' · ' + name)
        self.back.setText(local('返回武器列表', 'Back to weapons') if weapon else local('返回弹药列表', 'Back to ammunition'))
        self.preview_button.setText(local('打开资料卡（Enter）', 'Open dossier (Enter)'))
        self._return_button.setText(tr('返回关联来源'))
        self._forward_button.setText(local('前进', 'Forward'))
        self.compare.setText(tr('打开对比页'))

    def retranslate_ui(self):
        if self._language != get_language():
            self._language = get_language()
            self._translate()
            self.refresh_dps(False)
            if self.pages.currentWidget() is self.empty:
                self.preview_selection()
