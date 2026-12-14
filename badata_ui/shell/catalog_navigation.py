from PySide6.QtCore import QTimer


class CatalogRouting:
    """shell / catalog navigation behavior for MainWindow."""

    def _restore_catalog_widths(self):
        self._catalog_save_timer = QTimer(self)
        self._catalog_save_timer.setSingleShot(True)
        self._catalog_save_timer.timeout.connect(self.settings.save)
        widths = self.settings.get('catalog_widths')
        for explorer in self.explorers:
            width = widths.get(explorer.data_key) if isinstance(widths, dict) else None
            if type(width) is int and 250 <= width <= 4096:
                explorer._wide_explorer_sizes = [width, 800]
                explorer._explorer_splitter.setSizes(explorer._wide_explorer_sizes)
            explorer._explorer_splitter.splitterMoved.connect(
                lambda pos, index, page=explorer: self._remember_catalog_width(page))

    def _remember_catalog_width(self, page):
        if page._compact_explorer:
            return
        sizes = page._explorer_splitter.sizes()
        if not all(sizes):
            return
        page._wide_explorer_sizes = sizes
        saved = self.settings.get('catalog_widths')
        widths = dict(saved) if isinstance(saved, dict) else {}
        if widths.get(page.data_key) != sizes[0]:
            widths[page.data_key] = sizes[0]
            self.settings.data['catalog_widths'] = widths
            self._catalog_save_timer.start(350)

    def _show_explorer(self, explorer):
        self.page_manager.activate(self.page_manager.id_for(explorer))

    def navigate_to(self, table_key, item_id, *, source=None, field=None):
        """跳转到目标实体；涉及武器或弹药的档案关联可返回。"""
        target = next((explorer for explorer in self.explorers if explorer.data_key == table_key), None)
        if target is None or item_id not in self.dm.id_maps.get(table_key, {}):
            return
        state = source._navigation_state() if source is not None else None
        self._show_explorer(target)
        if not target.select_item_by_id(item_id):
            return
        target._open_explorer_detail()
        anchor = target.detail_view.show_navigation_target(field)
        if anchor is not None:
            target._outline_related_target(anchor)
        if (state is not None and state[2] is not None
                and (source.data_key != "Units" or table_key != "Units")
                and (source is not target or state[2] != item_id)):
            self._relation_history.append((target, source, state))
        elif source is None or source is target:
            self._relation_history.clear()
        self._update_relation_return()

    def _update_relation_return(self):
        target = self._relation_history[-1][0] if self._relation_history else None
        for explorer in self.explorers:
            explorer._return_button.setVisible(explorer is target)

    def _return_to_relation(self, target):
        if not self._relation_history or self._relation_history[-1][0] is not target:
            return
        _, source, state = self._relation_history.pop()
        self._show_explorer(source)
        source._restore_navigation_state(state)
        self._update_relation_return()
