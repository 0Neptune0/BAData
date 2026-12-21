"""Local comparison pages share a resizable area with a catalog or dossier."""
from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import QAbstractScrollArea, QApplication, QFrame, QScrollArea, QSplitter, QTabWidget


class ComparisonArea(QSplitter):
    visibility_changed = Signal(bool)

    def __init__(self, owner, primary):
        super().__init__(Qt.Horizontal)
        self.owner = owner
        self.tabs = None
        self.setChildrenCollapsible(False)
        self.setHandleWidth(5)
        self.setOpaqueResize(False)
        self.addWidget(primary)

    def attach(self, tabs):
        self.tabs = tabs
        tabs.owner = self.owner
        self.addWidget(tabs)
        self.visibility_changed.emit(True)
        tabs.show()
        # Use equal weights above the minimum hints, even before the first resize.
        width = max(self.width(), self.minimumSizeHint().width())
        if self.owner is tabs.explorer:
            left = self.owner.preferred_list_width(width)
            self.setSizes([left, max(1, width - left - self.handleWidth())])
        else:
            self.setSizes([width, width])

    def release(self):
        tabs, self.tabs = self.tabs, None
        tabs.hide()
        self.visibility_changed.emit(False)
        return tabs

    def move_to(self, area):
        # The first dossier takes the existing tabs. Reparenting can temporarily
        # shrink scroll ranges before the destination splitter has its final size.
        offsets = []
        if self.owner.data_key == 'Units':
            scroll = self.tabs.currentWidget()
            for view in (scroll, *scroll.findChildren(QAbstractScrollArea)):
                if view.isVisibleTo(self.tabs):
                    offsets.extend((bar, bar.value()) for bar in (view.horizontalScrollBar(), view.verticalScrollBar()))
        area.attach(self.release())
        for bar, value in offsets:
            QTimer.singleShot(0, bar, lambda b=bar, pos=value: b.setValue(pos))

    def close_all(self):
        while self.tabs is not None:
            self.tabs.close_page(self.tabs.count() - 1)

    def focus_search(self, browser):
        focus = QApplication.focusWidget()
        if self.tabs is not None and focus is not None and self.tabs.isAncestorOf(focus):
            self.tabs.currentWidget().widget()._focus_search()
        else:
            browser._show_explorer_list(focus_search=True)


class ComparisonTabs(QTabWidget):
    def __init__(self, explorer):
        super().__init__()
        self.explorer = explorer
        self.setDocumentMode(True)
        self.setTabsClosable(True)
        self.setUsesScrollButtons(True)
        self.setElideMode(Qt.ElideRight)
        self.setMinimumWidth(160)
        self.tabCloseRequested.connect(self.close_page)

    def add_page(self, page):
        # Scroll the comparison locally on narrow screens without widening the dossier.
        scroll = QScrollArea()
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidgetResizable(True)
        scroll.setWidget(page)
        page.setAutoFillBackground(False)
        page.show_child_compare.connect(self._open_child)
        page.activated.connect(self._remember)
        page.windowTitleChanged.connect(self._title_changed)
        self._remember(page)
        self.addTab(scroll, page.windowTitle())
        self.setTabToolTip(self.indexOf(scroll), page.windowTitle())
        self.setCurrentWidget(scroll)
        page._focus_search()

    def _remember(self, page):
        history = self.explorer._comparison_pages
        history.pop(page, None)
        history[page] = self

    def _title_changed(self, title):
        page = self.sender()
        for index in range(self.count()):
            if self.widget(index).widget() is page:
                self.setTabText(index, title)
                self.setTabToolTip(index, title)
                break

    def _open_child(self, page):
        host = self.explorer._catalog_host
        target = next((e for e in host.explorers if e.data_key == page.data_key), None)
        if target is None or target is self.explorer:
            self.add_page(page)  # Ability comparisons stay alongside their source.
        else:
            target._mount_comparison(page)

    def activate(self, page):
        self.explorer._show_comparison_owner(self.owner)
        for index in range(self.count()):
            if self.widget(index).widget() is page:
                self.setCurrentIndex(index)
                break

    def close_page(self, index):
        scroll = self.widget(index)
        page = scroll.widget()
        for group in (page.comparison_tabs, page.chart_tabs):
            if group is not None:
                group.close_floating_windows()
        self.removeTab(index)
        self.explorer._comparison_pages.pop(page, None)
        scroll.deleteLater()
        if not self.count():
            self.owner.comparison_area.release()
            self.deleteLater()
