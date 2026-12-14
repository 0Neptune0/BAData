from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import QApplication, QFrame, QPushButton, QScrollArea, QToolButton, QWidget
from badata.i18n.i18n import get_language, tr


class CatalogNavigation:
    """catalog / navigation behavior for GenericExplorerWidget."""

    def on_select_item(self, current, previous):
        self._navigation_receipt.hide()
        self._detail_pending = False
        if not current:
            return
        row = self.item_list.row(current)
        if 0 <= row < len(self.filtered_items):
            data_item = self.filtered_items[row]
            if self.data_key == "Units":
                self.detail_view.render_unit(data_item)
            elif self.data_key == "Weapons":
                self.detail_view.render_weapon(data_item)
            elif self.data_key == "Ammunitions":
                self.detail_view.render_ammunition(data_item)
            self._detail_language = get_language()

    @staticmethod
    def _related_focus_key(widget):
        text = widget.text() if isinstance(widget, (QPushButton, QToolButton)) else widget.accessibleName()
        return type(widget), widget.objectName(), text

    def _related_focus_matches(self, scope, key):
        # Qt's isAncestorOf includes the scope itself; findChildren does not.
        return [widget for widget in (scope, *scope.findChildren(QWidget))
                if self._related_focus_key(widget) == key]

    def _navigation_state(self):
        current = self.item_list.currentItem()
        tabs = getattr(self.detail_view, 'dossier_tabs', None)
        page = tabs.currentWidget() if current is not None and tabs is not None else None
        scope = page or self.detail_view
        focused = QApplication.focusWidget()
        focus_state = None
        if focused is not None and scope.isAncestorOf(focused):
            key = self._related_focus_key(focused)
            matches = self._related_focus_matches(scope, key)
            focus_state = (key, matches.index(focused))
        elif focused in (self.item_list, self.search_input, *self._filter_combos):
            focus_state = focused
        scrolls = tuple((tab.horizontalScrollBar().value(), tab.verticalScrollBar().value())
                        if isinstance(tab := tabs.widget(i), QScrollArea) else None
                        for i in range(tabs.count())) if page is not None else ()
        return (
            self.search_input.text(),
            tuple(combo.currentIndex() for combo in self._filter_combos),
            current.data(Qt.UserRole) if current is not None else None,
            {item.data(Qt.UserRole) for item in self.item_list.selectedItems()},
            self.item_list.verticalScrollBar().value(),
            tabs.currentIndex() if page is not None else None,
            scrolls, focus_state, self.detail_view.isVisibleTo(self),
        )

    def _restore_navigation_state(self, state):
        search, indices, current_id, selected_ids, scroll, detail_tab, scrolls, focus, detail_visible = state
        self._filter_timer.stop()
        blocked = self.search_input.blockSignals(True)
        self.search_input.setText(search)
        self.search_input.blockSignals(blocked)
        for combo, index in zip(self._filter_combos, indices):
            blocked = combo.blockSignals(True)
            combo.setCurrentIndex(index)
            combo.blockSignals(blocked)
        self._refresh_filter_tooltips()
        self.filter_items(restore_selection=(current_id, selected_ids))
        if detail_visible:
            self._open_explorer_detail()
        else:
            self._show_explorer_list()
        tabs = getattr(self.detail_view, 'dossier_tabs', None)
        if detail_tab is not None and tabs is not None and self.detail_view.isAncestorOf(tabs):
            tabs.setCurrentIndex(detail_tab)
            self.detail_view.main_layout.activate()
            page = tabs.currentWidget()
            if isinstance(page, QScrollArea) and page.widget() is not None:
                layout = page.widget().layout()
                if layout is not None:
                    layout.activate()
            for i, values in enumerate(scrolls[:tabs.count()]):
                page = tabs.widget(i)
                if values is not None and isinstance(page, QScrollArea):
                    page.horizontalScrollBar().setValue(values[0])
                    page.verticalScrollBar().setValue(values[1])
        self.item_list.verticalScrollBar().setValue(scroll)
        anchor = None
        if isinstance(focus, tuple):
            key, ordinal = focus
            scope = tabs.currentWidget() if tabs is not None and detail_tab is not None else self.detail_view
            matches = self._related_focus_matches(scope, key)
            anchor = matches[ordinal] if ordinal < len(matches) else None
        elif isinstance(focus, QWidget):
            anchor = focus
        if anchor is not None and anchor.isEnabled():
            if anchor.isVisible():
                anchor.setFocus(Qt.OtherFocusReason)

            def restore_focus():
                if anchor.isVisible() and anchor.isEnabled() and self.isVisible():
                    anchor.setFocus(Qt.OtherFocusReason)
                    self._outline_related_target(anchor)

            # The rebuilt tab may still deliver deferred widget deletes/focus transfers.
            QTimer.singleShot(0, anchor, lambda: QTimer.singleShot(0, anchor, restore_focus))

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
        controls = [self.search_input, *(self._filter_combos if include_sort else self._filter_combos[:-1])]
        for control in controls:
            blocked = control.blockSignals(True)
            if control is self.search_input:
                control.clear()
            else:
                control.setCurrentIndex(0)
            control.blockSignals(blocked)

    def _reset_filters(self):
        self._clear_filter_controls(include_sort=True)
        self._refresh_filter_tooltips()
        self.filter_items()

    def select_item_by_id(self, item_id):
        """Clear constraints and select the matching record, preserving sort."""
        cleared_filters = bool(self.search_input.text().strip() or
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

    def _refresh_current_item_dps(self):
        if not self.filtered_items:
            return
        current_row = self.item_list.currentRow()
        if current_row < 0:
            return
        item = self.filtered_items[current_row]
        self._filter_dps_cache.pop(item.get('Id'), None)
        self.item_list.item(current_row).setText(self._get_item_display_text(item))
