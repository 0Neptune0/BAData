"""Coordinate persistent tools, dossier frames and their floating windows."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QFrame, QScrollArea

from .detachable_tabs import FloatingTabWindow
from .page_manager import PageId
from .workspace_tabs import WorkspaceTabs


class DocumentWorkspace:
    catalog_owners = ('units', 'weapons', 'ammunition')

    def _build_documents(self):
        self._documents = {}
        self._floating_documents = {}
        self._workspace_base = None
        self.document_bar = WorkspaceTabs(self)
        self.stack.currentChanged.connect(self._sync_documents)
        self.tabs.currentChanged.connect(self._sync_documents)
        self.tabs.page_detaching.connect(self._leaving_tool)
        self.tabs.page_detached.connect(self._tool_detached)
        self.tabs.page_restored.connect(self._tool_restored)
        self.page_manager.activated.connect(self._tool_activated)

    def active_document_key(self):
        return getattr(self.stack.currentWidget(), 'document_key', None)

    def document(self, key):
        frame = self._documents.get(key)
        return frame.widget() if frame is not None else None

    def open_document(self, key, title, widget, owner):
        if self.activate_document(key):
            existing = self.document(key)
            if widget is not existing:
                widget.deleteLater()
            return existing
        # A large minimum on one tool must not resize every page in the stack.
        frame = QScrollArea()
        frame.setFrameShape(QFrame.NoFrame)
        frame.setWidgetResizable(True)
        frame.document_key = key
        frame.owner = owner
        if owner in self.catalog_owners:
            self._bind_catalog_width(widget)
        frame.setWidget(widget)
        widget.setAutoFillBackground(False)
        self._documents[key] = frame
        self.stack.addWidget(frame)
        self.document_bar.add_task(key, owner, title)
        widget.windowTitleChanged.connect(lambda name: self._name_document(frame, name))
        self.activate_document(key)
        return widget

    def _name_document(self, frame, title):
        key = frame.document_key
        if title and self._documents.get(key) is frame:
            self.document_bar.titles[key] = title
            self.document_bar.sync(self.document_bar.active)
            if key in self._floating_documents:
                window = self._floating_documents[key]
                window.label = title
                window.setWindowTitle(title)

    @staticmethod
    def _raise_window(window):
        if window.isMinimized():
            window.setWindowState(window.windowState() & ~Qt.WindowState.WindowMinimized)
        window.raise_()
        window.activateWindow()

    def _focus_workspace(self):
        if self.isMinimized() or QApplication.activeWindow() in (
                *self.tabs._floating_windows.values(), *self._floating_documents.values()):
            self._raise_window(self)

    def activate_document(self, key):
        frame = self._documents.get(key)
        if frame is None:
            return False
        if key in self._floating_documents:
            self._raise_window(self._floating_documents[key])
            self.workspace_changed.emit()
        else:
            if self.stack.currentWidget() is frame:
                self._sync_documents(reveal=True)
            else:
                self.stack.setCurrentWidget(frame)
            self._focus_workspace()
        return True

    def _select_task(self, key, *, reselect=False):
        if key is None:
            self.open_home()
        elif isinstance(key, PageId):
            self.page_manager.activate(key)
        elif self.activate_document(key) and reselect and self._documents[key].owner in self.catalog_owners:
            self.document(key).restore_detail()

    def _return_to_workspace(self):
        if self._workspace_base is None:
            self.open_home()
        else:
            self.page_manager.activate(self._workspace_base)

    def _close_task(self, key):
        if isinstance(key, PageId):
            # Permanent editors retain their state until a confirmed reset or exit.
            self._leaving_tool(self.page_manager.tab(key))
            self.document_bar.remove_task(key)
        else:
            self.close_document(key)

    def _sync_documents(self, *_, reveal=False):
        current = self.stack.currentWidget()
        key = self.active_document_key()
        if current is self.home_page:
            self._workspace_base = None
        elif current is self.tabs and self.tabs.currentWidget() is not None:
            key = self.page_manager.id_for(self.tabs.currentWidget())
            self._workspace_base = key
            self.document_bar.add_task(key, key.value)
        self.document_bar.sync(key, reveal=reveal)
        self.workspace_changed.emit()

    def _translate_documents(self):
        for key in ('matrix', 'map', 'plots'):
            page = self.document(key)
            if page is not None:
                page.retranslate_ui()
        for window in self._floating_documents.values():
            window.dock.setText(self.dock_text())
        self._sync_documents()

    def dock_text(self):
        return self.tabs.dock_text()

    def _tool_activated(self, key):
        if key not in self.document_bar.floating:
            self._focus_workspace()
            if self.document_bar.groups.get(key) in self.document_bar.collapsed:
                self._sync_documents(reveal=True)

    def _leaving_tool(self, tab):
        if self._workspace_base == self.page_manager.id_for(tab):
            self._workspace_base = None
        # Removing a visible QTabWidget page otherwise selects a never-opened tool.
        if self.stack.currentWidget() is self.tabs and self.tabs.currentWidget() is tab:
            self.open_home()

    def _tool_detached(self, tab):
        key = self.page_manager.id_for(tab)
        self.document_bar.add_task(key, key.value)
        self.document_bar.floating.add(key)
        self._sync_documents()

    def _tool_restored(self, tab):
        key = self.page_manager.id_for(tab)
        self.document_bar.floating.discard(key)
        self.page_manager.activate(key)

    def _detach_task(self, key, pos=None):
        if isinstance(key, PageId):
            self.page_manager.detach(key, pos)
            return
        frame = self._documents[key]
        if frame is self.stack.currentWidget():
            self._return_to_workspace()
        frame.hide()
        self.stack.removeWidget(frame)
        if frame.owner in self.catalog_owners:
            doc = frame.widget()
            doc._docked_sizes = doc._wide_explorer_sizes.copy()
            doc.set_detached(True)
        window = FloatingTabWindow(self, frame, self.document_bar.titles[key], -1, pos,
                                   parent=self, workspace_size=self.stack.size())
        self._floating_documents[key] = window
        self.document_bar.floating.add(key)
        window.show()
        self._sync_documents()

    def _restore_task(self, key):
        if isinstance(key, PageId):
            self.page_manager.restore(key)
        elif key in self._floating_documents:
            self._floating_documents[key].close()

    def _restore_detached_page(self, frame, _title, _index):
        key = frame.document_key
        self._floating_documents.pop(key)
        self.document_bar.floating.discard(key)
        frame.hide()
        if frame.owner in self.catalog_owners:
            doc = frame.widget()
            doc._wide_explorer_sizes = doc._docked_sizes
            doc.set_detached(False)
        self.stack.addWidget(frame)
        self.activate_document(key)

    def close_document(self, key):
        widget = self.document(key)
        if widget is None or not widget.close():
            return False
        if self.document(key) is widget:
            self._discard_document(key)
        return True

    def _discard_document(self, key, *, forced=False):
        frame = self._documents[key]
        if forced and key in ('map', 'matrix', 'plots'):
            frame.widget().dispose_document()
        if self.stack.currentWidget() is frame:
            self._return_to_workspace()
        window = self._floating_documents.pop(key, None)
        if window is not None:
            window._restoring = True
            window.hide()
        else:
            self.stack.removeWidget(frame)
        self.document_bar.remove_task(key)
        del self._documents[key]
        if frame.owner in self.catalog_owners:
            self._forget_relation(frame.widget())
        self.document_closed.emit(key)
        (window or frame).deleteLater()

    def _can_close_documents(self):
        tactical_map = self.document('map')
        return tactical_map is None or tactical_map.can_close_document()

    def _discard_documents(self):
        # The user already confirmed discarding unsaved plans before publication.
        if self.active_document_key() is not None:
            self.stack.setCurrentWidget(self.home_page)
        for key in tuple(self._documents):
            self._discard_document(key, forced=True)
