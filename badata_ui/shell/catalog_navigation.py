from PySide6.QtCore import QTimer


class CatalogRouting:
    """shell / catalog navigation behavior for MainWindow."""

    def _init_catalog_save_timer(self):
        self._catalog_save_timer = QTimer(self)
        self._catalog_save_timer.setSingleShot(True)
        self._catalog_save_timer.timeout.connect(self.settings.save)

    def _bind_catalog_width(self, page):
        widths = self.settings.get('catalog_widths')
        width = widths.get(page.data_key) if isinstance(widths, dict) else None
        if type(width) is int and 250 <= width <= 4096:
            page._wide_explorer_sizes = [width, 800]
        page._explorer_splitter.splitterMoved.connect(lambda *_: self._remember_catalog_width(page))

    def _remember_catalog_width(self, page):
        sizes = page._explorer_splitter.sizes()
        if len(sizes) != 2 or not all(sizes):
            return
        if page._floating_panel is not None:
            page._wide_explorer_sizes = sizes
            return
        for frame in self._documents.values():
            if frame.owner in self.catalog_owners and frame.widget().data_key == page.data_key:
                doc = frame.widget()
                if doc._floating_panel is None:
                    doc._wide_explorer_sizes = sizes.copy()
                else:
                    doc._docked_sizes = sizes.copy()
        saved = self.settings.get('catalog_widths')
        widths = dict(saved) if isinstance(saved, dict) else {}
        if widths.get(page.data_key) != sizes[0]:
            widths[page.data_key] = sizes[0]
            self.settings.data['catalog_widths'] = widths
            self._catalog_save_timer.start(350)

    def _show_explorer(self, explorer):
        self.page_manager.activate(self.page_manager.id_for(explorer))

    def _restore_relation(self, page):
        if page in self.explorers:
            self._show_explorer(page)
        elif self.activate_document(page.document_key):
            page.restore_detail()

    def navigate_to(self, table_key, item_id, *, source=None, field=None):
        """Dossiers retain their own selection, tabs and scroll position."""
        explorer = next((page for page in self.explorers if page.data_key == table_key), None)
        origin = getattr(source, 'displayed_view', None)
        mount = None
        if table_key == 'Ammunitions' and hasattr(origin, 'weapon_panel'):
            mount = (origin.weapon_panel.carrier.currentData(), origin.weapon_panel.weapon['Id'])
        elif table_key == 'Ammunitions' and hasattr(origin, '_loadout_links'):
            pair = origin._loadout_links.currentData()
            mount = (origin.current_effective_unit_id, pair[0] if pair and pair[1] == item_id else None)
        if table_key == 'Weapons' and origin is not None:
            if hasattr(origin, '_loadout_links'):
                pair = origin._loadout_links.currentData()
                mount = (origin.current_effective_unit_id, pair[1] if pair and pair[0] == item_id else None)
            elif getattr(origin, 'data_key', None) == 'Ammunitions':
                mount = (None, source.displayed_uid)
        view = explorer.open_record(item_id, field=field) if explorer is not None else None
        if view is None:
            return
        if mount is not None and hasattr(view, 'weapon_panel'):
            view.weapon_panel.select_mount(*mount)
            view.dossier_tabs.setCurrentIndex(0)
        elif mount is not None and hasattr(view, 'related_choices'):
            for key, uid in zip(('Units', 'Weapons'), mount):
                selector = view.related_choices.get(key)
                if selector is not None and uid is not None:
                    selector.setCurrentIndex(max(0, selector.findData(uid)))
            view.dossier_tabs.setCurrentIndex(0)
        target = self.document(('unit' if table_key == 'Units' else table_key, item_id))
        self._relation_forward.clear()
        if source is not None and source is not target:
            self._relation_history.append((target, source))
            del self._relation_history[:-50]
        else:
            self._relation_history.clear()
        self._update_relation_return()

    def _update_relation_return(self):
        target = self._relation_history[-1][0] if self._relation_history else None
        source = self._relation_forward[-1][0] if self._relation_forward else None
        documents = [frame.widget() for frame in self._documents.values() if frame.owner in self.catalog_owners]
        for page in (*self.explorers, *documents):
            page._return_button.setVisible(page is target)
            page._forward_button.setVisible(page is source)

    def _forget_relation(self, page):
        for history in (self._relation_history, self._relation_forward):
            history[:] = [entry for entry in history if page not in entry]
        self._update_relation_return()

    def _return_to_relation(self, target):
        if not self._relation_history or self._relation_history[-1][0] is not target:
            return
        _, source = self._relation_history.pop()
        self._relation_forward.append((source, target))
        self._restore_relation(source)
        self._update_relation_return()

    def _forward_to_relation(self, source):
        if not self._relation_forward or self._relation_forward[-1][0] is not source:
            return
        _, target = self._relation_forward.pop()
        self._relation_history.append((target, source))
        self._restore_relation(target)
        self._update_relation_return()

    def _remember_record(self, table, uid):
        from .quick_search import remember
        remember(self, f'{table}/{uid}')

    def remember_deck(self, path, name):
        from .quick_search import remember
        remember(self, f'Decks/{path.absolute()}', name)
