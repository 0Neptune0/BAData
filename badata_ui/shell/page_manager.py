"""Permanent page identities; the tab widget owns drag/drop and floating hosts."""
from dataclasses import dataclass
from enum import Enum
from typing import Callable

from PySide6.QtCore import QEvent, QObject, Qt, Signal
from PySide6.QtWidgets import QLabel, QPushButton, QVBoxLayout, QWidget

from badata.i18n.i18n import get_language, tr
from badata_ui.common.base_page import BasePage


class PageId(Enum):
    UNITS = 'units'
    WEAPONS = 'weapons'
    AMMUNITION = 'ammunition'
    BATTLE = 'battle'
    DECK = 'deck'
    REPLAY = 'replay'
    ANALYTICS = 'analytics'


@dataclass(frozen=True)
class PageSpec:
    id: PageId
    title_key: str
    factory: Callable[[], BasePage]
    lazy: bool = True


class _LoadError(QWidget):
    def __init__(self, error, retry, parent):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        self.message = QLabel(str(error) or type(error).__name__)
        self.message.setTextFormat(Qt.PlainText)
        self.message.setWordWrap(True)
        self.retry = QPushButton()
        self.retry.clicked.connect(retry)
        layout.addStretch()
        layout.addWidget(self.message)
        layout.addWidget(self.retry, alignment=Qt.AlignCenter)
        layout.addStretch()
        self.retranslate_ui()

    def retranslate_ui(self):
        self.retry.setText('Retry' if get_language() == 'en' else '重试')


class PageManager(QObject):
    activated = Signal(object)

    def __init__(self, tabs, stack=None):
        super().__init__(tabs)
        self.tabs = tabs
        self.stack = stack
        self._specs = {}
        self._tabs = {}
        self._ids = {}
        self._pages = {}
        self._errors = {}
        self._loading = set()
        self._active = set()
        self._closed = False
        tabs.setTabsClosable(False)
        tabs.setUsesScrollButtons(True)
        tabs.currentChanged.connect(self._current_changed)

    def register(self, spec):
        key = spec.id
        if key in self._specs:
            raise ValueError(f'Duplicate page: {key}')
        if spec.lazy:
            # The host survives reset, reorder, failure and docking. Eager catalog
            # widgets remain direct tabs to preserve the explorer navigation API.
            tab = QWidget()
            QVBoxLayout(tab).setContentsMargins(0, 0, 0, 0)
        else:
            tab = spec.factory()
            if not isinstance(tab, BasePage):
                raise TypeError(f'{key} must create a BasePage')
            tab.initialize()
            self._pages[key] = tab
        self._specs[key] = spec
        self._tabs[key] = tab
        self._ids[tab] = key
        tab.installEventFilter(self)
        self.tabs.addTab(tab, tr(spec.title_key))
        return tab

    def tab(self, key):
        return self._tabs[key]

    def page(self, key):
        return self._pages.get(key)

    def id_for(self, tab):
        return self._ids[tab]

    def _current_changed(self, index):
        if self.stack is not None and self.stack.currentWidget() is not self.tabs:
            return
        key = self._ids.get(self.tabs.widget(index))
        if key is not None and key not in self._errors:
            self.ensure_loaded(key)

    def eventFilter(self, watched, event):
        # Selection alone misses settings/help and detached windows. Track the
        # stable host rather than transient hides of a 3D viewport or child.
        if not self._closed and event.type() in (QEvent.Show, QEvent.Hide):
            key = self._ids[watched]
            if event.type() == QEvent.Show:
                if key not in self._errors:
                    self.ensure_loaded(key)
            else:
                self._deactivate(key)
        return False

    def _deactivate(self, key):
        if key in self._active:
            self._active.remove(key)
            self._pages[key].on_deactivate()

    def ensure_loaded(self, key):
        if self._closed or key in self._loading:
            return None
        tab = self._tabs[key]
        if key not in self._pages:
            self._loading.add(key)
            error_panel = self._errors.pop(key, None)
            if error_panel is not None:
                tab.layout().removeWidget(error_panel)
                error_panel.hide()
                error_panel.deleteLater()
            page = None
            try:
                page = self._specs[key].factory()
                if not isinstance(page, BasePage):
                    raise TypeError(f'{key} must create a BasePage')
                tab.layout().addWidget(page)
                page.initialize()
                self._pages[key] = page
                page.show()
            except Exception as exc:
                if isinstance(page, QWidget):
                    tab.layout().removeWidget(page)
                    page.hide()
                    if isinstance(page, BasePage):
                        page.dispose()
                    page.deleteLater()
                panel = _LoadError(exc, lambda: self.ensure_loaded(key), tab)
                self._errors[key] = panel
                tab.layout().addWidget(panel)
                panel.show()
                return None
            finally:
                self._loading.discard(key)
        page = self._pages[key]
        if isinstance(page, BasePage) and tab.isVisible() and key not in self._active:
            self._active.add(key)
            page.on_activate()
        return page

    def activate(self, key):
        if self._closed:
            return None
        tab = self._tabs[key]
        retry = key in self._errors
        if self.tabs.indexOf(tab) >= 0:
            self.tabs.setCurrentWidget(tab)
            if self.stack is not None:
                self.stack.setCurrentWidget(self.tabs)
        else:
            window = tab.window()
            if window.isMinimized():
                window.setWindowState(window.windowState() & ~Qt.WindowMinimized)
            window.raise_()
            window.activateWindow()
        self.activated.emit(key)
        if not retry and key in self._errors:
            return None  # Show/currentChanged already tried this factory.
        return self.ensure_loaded(key)

    def detach(self, key, pos=None):
        tab = self._tabs[key]
        index = self.tabs.indexOf(tab)
        if index >= 0:
            self.tabs._detach_page(tab, index, pos)

    def restore(self, key):
        tab = self._tabs[key]
        if tab in self.tabs.detached_pages():
            tab.window().close()

    def can_close_all(self, keys=None):
        return all(page.can_close() for key, page in tuple(self._pages.items())
                   if isinstance(page, BasePage) and (keys is None or key in keys))

    def reset(self, key, *, confirmed=False):
        page = self.page(key)
        if page is None:
            return True
        if not self._specs[key].lazy:
            raise ValueError('Direct catalog tabs must be refreshed in place')
        if not confirmed and not page.can_close():
            return False
        tab = self.tab(key)
        self._deactivate(key)
        self._pages.pop(key)
        page.dispose()
        tab.layout().removeWidget(page)
        page.hide()
        page.deleteLater()
        if tab.isVisible() or self.tabs.currentWidget() is tab:
            self.ensure_loaded(key)
        return True

    def data_changed(self, snapshot, *, rebuild=()):
        # Caller has checked can_close_all(rebuild) before publishing the snapshot.
        for key, page in tuple(self._pages.items()):
            if key in rebuild:
                self.reset(key, confirmed=True)
            elif isinstance(page, BasePage):
                page.on_data_changed(snapshot)

    def retranslate(self):
        self.tabs.retranslate_ui()
        for key, tab in self._tabs.items():
            title = tr(self._specs[key].title_key)
            index = self.tabs.indexOf(tab)
            if index >= 0:
                self.tabs.setTabText(index, title)
            else:
                tab.window().label = title
                tab.window().setWindowTitle(title)
            page = self._pages.get(key) or self._errors.get(key)
            if page is not None:
                page.retranslate_ui()

    def shutdown(self):
        if self._closed:
            return
        self._closed = True
        for key in tuple(self._active):
            self._deactivate(key)
        for page in self._pages.values():
            if isinstance(page, BasePage):
                page.dispose()
        self.tabs.close_floating_windows()
