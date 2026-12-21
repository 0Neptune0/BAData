"""Docked dossiers share a browser. Floating dossiers keep independent browsers."""
from PySide6.QtCore import QSignalBlocker, Qt, QTimer
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea, QSplitter, QStackedWidget,
                               QVBoxLayout, QWidget)

from badata.i18n.i18n import get_language, tr
from .comparison_area import ComparisonArea
from .unit.profiles import local


class CatalogDocument(QWidget):
    def __init__(self, explorer, uid):
        super().__init__()
        self.explorer = explorer
        self.host = explorer._catalog_host
        self.uid = uid
        self.data_key = explorer.data_key
        self.document_key = ('unit' if self.data_key == 'Units' else self.data_key, uid)
        self.record = explorer.dm.id_maps[self.data_key][uid]
        self._language = get_language()
        self._floating_panel = None
        self._panel_state = None
        self._last_selection = None
        self._moving = False
        self._keep_list = False
        self._wide_explorer_sizes = [525, 685] if self.data_key == 'Units' else [330, 800]
        self._preview = None
        self._preview_timer = QTimer(self, singleShot=True, interval=150)
        self._preview_timer.timeout.connect(self._show_preview)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 4, 0, 0)
        layout.setSpacing(0)
        bar = self.action_bar = QHBoxLayout()
        bar.setContentsMargins(10, 0, 10, 0)
        layout.addLayout(bar)
        self.back = QPushButton()
        self.back.clicked.connect(lambda: self._catalog())
        bar.addWidget(self.back)
        self._return_button, self._forward_button = QPushButton(), QPushButton()
        for button, callback, keys in ((self._return_button, self.host._return_to_relation, 'Alt+Left'),
                                       (self._forward_button, self.host._forward_to_relation, 'Alt+Right')):
            button.clicked.connect(lambda checked=False, target=callback: target(self))
            button.setToolTip(keys)
            button.hide()
            bar.addWidget(button)
            self._shortcut(keys, lambda b=button: b.click() if b.isVisible() else None)
        bar.addStretch()
        self.compare = QPushButton()
        self.compare.clicked.connect(self.open_compare)
        self.compare.setToolTip('Ctrl+Shift+C')
        bar.addWidget(self.compare)
        self._shortcut('Ctrl+F', lambda: self.comparison_area.focus_search(self.panel))
        self._shortcut('Ctrl+Shift+C', self._compare_shortcut if self.data_key == 'Units' else self.open_compare)
        splitter = self._explorer_splitter = QSplitter(Qt.Horizontal)
        splitter.setChildrenCollapsible(False)
        splitter.setHandleWidth(5)
        splitter.setOpaqueResize(False)
        layout.addWidget(splitter, 1)
        self._right = QWidget()
        right = QVBoxLayout(self._right)
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(0)
        self.preview_button = QPushButton()
        self.preview_button.setProperty('orbit', 'strip')
        self.preview_button.clicked.connect(self._open_selected)
        self.preview_button.hide()
        right.addWidget(self.preview_button)
        self.pages = QStackedWidget()
        right.addWidget(self.pages, 1)
        details = QScrollArea()
        details.setFrameShape(QFrame.NoFrame)
        details.setWidgetResizable(True)
        details.setWidget(self._right)
        self._right.setAutoFillBackground(False)
        self.comparison_area = ComparisonArea(self, details)
        splitter.addWidget(self.comparison_area)
        self.empty = QLabel()
        self.empty.setWordWrap(True)
        self.empty.setAlignment(Qt.AlignCenter)
        self.empty.setProperty('orbit', 'meta')
        self.pages.addWidget(self.empty)

    def _shortcut(self, keys, callback):
        action = QShortcut(QKeySequence(keys), self)
        action.setContext(Qt.WidgetWithChildrenShortcut)
        action.activated.connect(callback)

    def _catalog(self):
        self.host._show_explorer(self.explorer)
        self.explorer._show_explorer_list()

    @property
    def panel(self):
        return self._floating_panel or self.explorer._record_panel

    def set_detached(self, detached):
        """Called while hidden, before the shell moves the document to a new window."""
        if detached == (self._floating_panel is not None):
            return
        self.release_panel()
        self._keep_list = False
        self._moving = self._last_selection is not None
        if detached:
            self._floating_panel = self.explorer.new_record_panel(self)
        else:
            panel, self._floating_panel = self._floating_panel, None
            panel._browser_icons.clear()
            panel.deleteLater()

    @property
    def displayed_view(self):
        page = self.pages.currentWidget()
        return None if page is self.empty else page

    @property
    def displayed_uid(self):
        panel = self.panel
        if panel is None or panel._panel_document is not self:
            return self.uid
        item = panel.item_list.currentItem()
        return item.data(Qt.UserRole) if item is not None else None

    def _save_panel(self, panel):
        selected = {item.data(Qt.UserRole) for item in panel.item_list.selectedItems()} | panel._hidden_selection
        indices = [combo.currentIndex() for combo in panel._filter_combos]
        # Facets are sorted when created, so browsers created in different languages
        # can have different row numbers even after they have been retranslated.
        labels = [combo.currentText() for combo in panel._filter_combos[:2]]
        state = (panel.search_input.text(), indices, labels, panel.unit_filters.copy(),
                 self.data_key == 'Units' and panel._only_favorites.isChecked(), selected,
                 panel.item_list.verticalScrollBar().value())
        if panel._panel_document is self:
            self._last_selection = (self.displayed_uid, state)
        if any(record['Id'] == self.uid for record in panel.filtered_items):
            self._panel_state = state

    def restore_detail(self):
        if self.displayed_uid != self.uid:
            self.prepare_panel(self.panel)

    def prepare_panel(self, browser):
        if browser is not None:
            self._save_panel(browser)
            self._keep_list = (browser is self.panel and not browser._filter_timer.isActive()
                               and browser.item_list.currentItem() is not None
                               and browser.item_list.currentItem().data(Qt.UserRole) == self.uid)
        if self.isVisible():
            self._attach_panel()

    def _attach_panel(self):
        panel = self._floating_panel or self.explorer.record_panel()
        if panel._panel_document is not None and panel._panel_document is not self:
            panel._panel_document.release_panel()
        panel._panel_document = None
        self._preview_timer.stop()
        self._show_page(self.detail_view)
        if panel.parentWidget() is not self._explorer_splitter:
            self._explorer_splitter.insertWidget(0, panel)
            self._explorer_splitter.setStretchFactor(0, 0)
            self._explorer_splitter.setStretchFactor(1, 1)
        self._apply_panes()
        panel._sync_favorites()
        panel._catalog_scroll = None
        panel._filter_timer.stop()
        panel._navigation_receipt.hide()
        moving, self._moving = self._moving, False
        uid, state = self._last_selection if moving else (self.uid, self._panel_state)
        if self._keep_list:
            # The active item can still be delivering itemClicked or itemActivated.
            # Move the existing list without deleting that item or reloading icons.
            scroll = state[-1]
            self._keep_list = False
        elif state is not None:
            search, indices, labels, rules, favorite, selected, scroll = state
            # Let QLineEdit update its clear button. filter_items stops the pending timer.
            panel.search_input.setText(search)
            for i, (combo, index) in enumerate(zip(panel._filter_combos, indices)):
                if i < len(labels):
                    translated = combo.findText(labels[i])
                    if translated >= 0:
                        index = translated
                with QSignalBlocker(combo):
                    combo.setCurrentIndex(index)
            panel.unit_filters = rules.copy()
            if self.data_key == 'Units':
                panel._only_favorites.setChecked(favorite)
            panel._refresh_filter_tooltips()
            if not moving and len(selected) <= 1:
                selected = {uid}
            panel.filter_items(restore_selection=(uid, selected))
        else:
            scroll = 0
        current = panel.item_list.currentItem()
        if not moving and (state is None or current is None or current.data(Qt.UserRole) != self.uid):
            panel.select_item_by_id(self.uid)
            self._save_panel(panel)
        panel._panel_document = self
        panel.item_list.doItemsLayout()
        panel.item_list.verticalScrollBar().setValue(scroll)
        self._ensure_current_visible()
        if moving and self.displayed_uid != self.uid:
            self.preview_selection()

    def _ensure_current_visible(self):
        panel = self.panel
        if panel is not None and panel._panel_document is self and panel.isVisible():
            item = panel.item_list.currentItem()
            if item is not None and not panel.item_list.viewport().rect().contains(panel.item_list.visualItemRect(item)):
                panel.item_list.scrollToItem(item)

    def release_panel(self):
        panel = self.panel
        self._preview_timer.stop()
        if panel is None or panel._panel_document is not self:
            return
        self._save_panel(panel)
        panel._panel_document = None
        panel._filter_timer.stop()
        panel.hide()
        panel.setParent(self if panel is self._floating_panel else self.explorer)
        self._show_page(self.detail_view)
        if self._preview is not None:
            self.pages.removeWidget(self._preview)
            self._preview.deleteLater()
            self._preview = None

    def _apply_panes(self):
        panel = self.panel
        if panel is None or panel.parentWidget() is not self._explorer_splitter:
            return
        panel.show()
        left = min(self._wide_explorer_sizes[0], max(300, self.width() - 440))
        self._explorer_splitter.setSizes([left, max(1, self.width() - left - self._explorer_splitter.handleWidth())])

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._apply_panes()

    def showEvent(self, event):
        super().showEvent(event)
        documents = self.explorer._documents
        if self.document_key in documents:
            documents[self.document_key] = documents.pop(self.document_key)
        if self.panel is None or self.panel._panel_document is not self:
            self._attach_panel()
        if self.focusWidget() is None:
            self.back.setFocus(Qt.OtherFocusReason)

    def hideEvent(self, event):
        if self._floating_panel is None:
            self.release_panel()
        super().hideEvent(event)

    def _show_page(self, widget):
        self.pages.setCurrentWidget(widget)
        self.preview_button.setVisible(widget is self._preview)
        self.compare.setEnabled(widget is not self.empty)
        if self.data_key == 'Units':
            self.battle.setEnabled(widget is not self.empty)
        if self.isVisible() and self.host.active_document_key() == self.document_key:
            self.host.navigation.sync()

    def preview_selection(self):
        self._preview_timer.stop()
        uid = self.displayed_uid
        if uid == self.uid:
            self._show_page(self.detail_view)
            return
        if uid is not None:
            self.empty.setText(local('正在载入预览…', 'Loading preview…'))
            self._preview_timer.start()
        else:
            self.empty.setText(tr('没有符合条件的条目。可重置筛选与排序。'))
        self._show_page(self.empty)

    def _navigate_preview(self, table, target):
        uid = self.displayed_uid
        if uid is not None and self.panel.open_record(uid) is not None:
            self.host.navigate_to(table, target, source=self.host.document((self.document_key[0], uid)))

    def _open_selected(self):
        if self.displayed_uid is not None:
            self.panel.open_record(self.displayed_uid)
