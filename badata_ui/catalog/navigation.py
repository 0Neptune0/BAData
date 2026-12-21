from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import QFrame
from badata.i18n.i18n import tr


class CatalogNavigation:
    """catalog / navigation behavior for GenericExplorerWidget."""

    def on_select_item(self, current, previous):
        self._update_tray()
        self._navigation_receipt.hide()

    def _outline_related_target(self, target):
        previous = getattr(self, '_related_outline', None)
        if previous is not None:
            previous.hide()
        outline = QFrame(target)
        outline.setAttribute(Qt.WA_TransparentForMouseEvents)
        outline.setStyleSheet('QFrame { background: transparent; border: 2px solid palette(highlight); }')
        outline.setGeometry(target.rect())
        self._related_outline = outline
        outline.show()
        from weakref import ref
        owner, border = ref(self), ref(outline)

        def retire():
            explorer, frame = owner(), border()
            if explorer is not None and getattr(explorer, '_related_outline', None) is frame:
                explorer._related_outline = None
            if frame is not None:
                frame.hide()
                frame.deleteLater()

        # Bound the lifetime to the actual child, even if navigation rebuilds it.
        timer = QTimer(outline)
        timer.setSingleShot(True)
        timer.timeout.connect(retire)
        outline.destroyed.connect(lambda: setattr(self, '_related_outline', None)
                                  if getattr(self, '_related_outline', None) is outline else None)
        timer.start(850)

    def _clear_filter_controls(self, *, include_sort):
        self.unit_filters = {}
        if self.data_key == 'Units':
            self._only_favorites.setChecked(False)
        self.search_input.clear()
        controls = self._filter_combos if include_sort else self._filter_combos[:-1]
        for control in controls:
            blocked = control.blockSignals(True)
            control.setCurrentIndex(0)
            control.blockSignals(blocked)

    def _reset_filters(self):
        self._clear_filter_controls(include_sort=True)
        self._refresh_filter_tooltips()
        self.filter_items()

    def select_item_by_id(self, item_id):
        """Clear constraints and select the matching record, preserving sort."""
        cleared_filters = bool(self.unit_filters or self.search_input.text().strip() or
                               self.data_key == 'Units' and self._only_favorites.isChecked() or
                               any(combo.currentIndex() > 0 for combo in self._filter_combos[:-1]))
        self._clear_filter_controls(include_sort=False)
        self._refresh_filter_tooltips()
        self.filter_items(restore_selection=(item_id, {item_id}))
        current = self.item_list.currentItem()
        if current is not None and current.data(Qt.UserRole) == item_id:
            if not self.item_list.viewport().rect().contains(self.item_list.visualItemRect(current)):
                self.item_list.scrollToItem(current)
            record = self.dm.id_maps[self.data_key][item_id]
            name = record.get("HUDName") or record.get("Name") or str(item_id)
            receipt = tr("已定位：{name}").format(name=name)
            if cleared_filters:
                receipt += " · " + tr("已清除筛选条件。")
            self._navigation_receipt.setText(receipt)
            self._navigation_receipt.show()
            return True
        return False

    def _refresh_unit_dps(self, uid):
        for panel in self._record_panels():
            panel._refresh_unit_dps(uid)
        self._filter_dps_cache.pop(uid, None)
        if self.sort_combo.currentIndex() >= 2:
            self._dps_refresh_pending = True
            if self.isVisible():
                self._flush_dps_refresh()
