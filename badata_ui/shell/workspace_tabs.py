"""Grouped task tabs. Pages keep their identity when reordered or undocked."""
from PySide6.QtCore import QSignalBlocker, Qt, QTimer
from PySide6.QtWidgets import QApplication, QMenu, QTabBar, QToolButton, QToolTip, QWidget

from badata.i18n.i18n import get_language, tr
from .detachable_tabs import DockTabButton
from .navigation import GROUPS
from .page_manager import PageId


_GROUPS = {title: entries for title, entries in GROUPS if title[0]}
_GROUP = {name: title for title, entries in _GROUPS.items() for name, *_ in entries}
_NAMES = {name: labels for entries in _GROUPS.values() for name, *labels in entries}


class WorkspaceTabs(QTabBar):
    def __init__(self, host):
        super().__init__()
        self.host = host
        self.setObjectName('DocumentBar')
        self.setExpanding(False)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setUsesScrollButtons(True)
        self.setElideMode(Qt.ElideRight)
        self.setAcceptDrops(True)
        self.setChangeCurrentOnDrag(True)
        self.keys = [None, *_GROUPS]
        self.groups = {}
        self.titles = {}
        self.floating = set()
        self.collapsed = set()
        self.active = None
        self._drag = None
        self._marker = QWidget(self)
        self._marker.setAttribute(Qt.WA_TransparentForMouseEvents)
        self._marker.setStyleSheet('background: palette(highlight);')
        self._marker.hide()
        for _ in self.keys:
            self.addTab('')
        self.hide()
        self.currentChanged.connect(self._selected)

    def add_task(self, key, owner, title=''):
        if key not in self.groups:
            group = self.groups[key] = _GROUP[owner]
            index = self.keys.index(group) + 1
            while index < self.count() and self.groups.get(self.keys[index]) == group:
                index += 1
            with QSignalBlocker(self):
                self.keys.insert(index, key)
                self.insertTab(index, '')
                button = QToolButton(self)
                button.setProperty('orbit', 'plain')
                button.clicked.connect(lambda _: self._tab_action(key))
                self.setTabButton(index, self.ButtonPosition.RightSide, button)
        self.titles[key] = title

    def _tab_action(self, key):
        if key in self.floating:
            self.host._restore_task(key)
        else:
            self.host._close_task(key)

    def remove_task(self, key):
        with QSignalBlocker(self):
            index = self.keys.index(key)
            self.keys.pop(index)
            self.removeTab(index)
        del self.groups[key], self.titles[key]
        self.floating.discard(key)
        self.sync(self.active if self.active != key else None)

    def sync(self, key, *, reveal=False):
        en = get_language() == 'en'
        if key in self.groups and (reveal or key != self.active):
            self.collapsed.discard(self.groups[key])
        self.active = key
        with QSignalBlocker(self):
            self.setAccessibleName('Open tasks' if en else '已打开的任务')
            self.setTabText(0, 'Home' if en else '首页')
            for index, task in enumerate(self.keys[1:], 1):
                if task in _GROUPS:
                    count = sum(group == task for group in self.groups.values())
                    self.setTabVisible(index, bool(count))
                    folded = task in self.collapsed
                    title = task[en].split(maxsplit=1)[-1]
                    self.setTabText(index, ('▸ ' if folded else '▾ ') + f'{title} · {count}')
                    hint = ('Expand' if en else '展开') if folded else ('Collapse' if en else '收起')
                    self.setTabToolTip(index, hint + '  ' + title)
                else:
                    self.setTabVisible(index, self.groups[task] not in self.collapsed)
                    self._label(index, task, en)
            group = self.groups.get(key)
            self.setCurrentIndex(self.keys.index(group if group in self.collapsed else key))
        self.setVisible(bool(self.groups))

    def _label(self, index, key, en):
        title = _NAMES[key.value][en] if isinstance(key, PageId) else self.titles[key]
        short = self.fontMetrics().elidedText(title, Qt.ElideMiddle, 175)
        self.setTabText(index, short.replace('&', '&&'))
        hint = ('Drag within the group to reorder or drag out to detach.' if en else
                '组内拖动排序，拖出标签栏可在独立窗口打开。')
        if key in self.floating:
            icon, action = '↙', self.host.dock_text()
            hint = 'Click to show the window.' if en else '点击唤起独立窗口。'
        else:
            icon, action = '×', 'Close' if en else '关闭'
            if isinstance(key, PageId):
                action = 'Hide tab and keep work' if en else '隐藏标签并保留工作状态'
        self.setTabToolTip(index, title + '\n' + hint)
        button = self.tabButton(index, self.ButtonPosition.RightSide)
        button.setText(icon)
        button.adjustSize()
        button.setToolTip(action + '  ' + title)
        button.setAccessibleName(button.toolTip())
        button.setVisible(self.isTabVisible(index))

    def _selected(self, index):
        if index >= 0 and self.keys[index] not in _GROUPS:
            self.host._select_task(self.keys[index])

    def _fold(self, group):
        self.collapsed.symmetric_difference_update({group})
        self.sync(self.active)

    def keyPressEvent(self, event):
        key = self.keys[self.currentIndex()]
        if key in _GROUPS and event.key() in (Qt.Key_Enter, Qt.Key_Return, Qt.Key_Space):
            self._fold(key)
            return
        super().keyPressEvent(event)

    def mousePressEvent(self, event):
        self._clear_drag()
        index = self.tabAt(event.position().toPoint())
        if index >= 0 and event.button() == Qt.LeftButton:
            key = self.keys[index]
            if key in _GROUPS:
                self._fold(key)
                return
            if key is None:
                self.host.open_home()
            else:
                self._drag = (key, event.position().toPoint(), key == self.active)
            return
        super().mousePressEvent(event)

    def _destination(self, key, point):
        target = self.tabAt(point)
        if target < 0 or self.groups.get(self.keys[target]) != self.groups[key]:
            return None
        rect = self.tabRect(target)
        after = point.x() >= rect.center().x()
        return target + int(after), rect.right() - 2 if after else rect.left()

    def mouseMoveEvent(self, event):
        if self._drag is None or not event.buttons() & Qt.LeftButton:
            return super().mouseMoveEvent(event)
        key, origin, _ = self._drag
        point = event.position().toPoint()
        if key not in self.groups or (point - origin).manhattanLength() < QApplication.startDragDistance():
            return self._marker.hide()
        slot = self._destination(key, point)
        self._marker.setVisible(slot is not None)
        if slot is not None:
            self._marker.setGeometry(slot[1], 2, 3, self.height() - 4)
            self._marker.raise_()
        if not self.rect().adjusted(-8, -8, 8, 8).contains(point) and key not in self.floating:
            QToolTip.showText(event.globalPosition().toPoint(), tr('松开以打开独立窗口'), self)
        else:
            QToolTip.hideText()

    def _clear_drag(self):
        self._drag = None
        self._marker.hide()
        QToolTip.hideText()

    def mouseReleaseEvent(self, event):
        if event.button() != Qt.LeftButton:
            return super().mouseReleaseEvent(event)
        point = event.position().toPoint()
        if self._drag is None:
            return
        key, origin, was_active = self._drag
        self._clear_drag()
        if key not in self.groups:
            return
        if (point - origin).manhattanLength() < QApplication.startDragDistance():
            self.host._select_task(key, reselect=was_active)
        elif not self.rect().adjusted(-8, -8, 8, 8).contains(point):
            if key not in self.floating:
                self.host._detach_task(key, event.globalPosition().toPoint())
        elif (slot := self._destination(key, point)) is not None:
            source = self.keys.index(key)
            target = slot[0] - int(source < slot[0])
            with QSignalBlocker(self):
                self.keys.insert(target, self.keys.pop(source))
                self.moveTab(source, target)

    def contextMenuEvent(self, event):
        index = self.tabAt(event.pos())
        if index < 0 or self.keys[index] not in self.groups:
            return
        key = self.keys[index]
        detached = key in self.floating
        menu = QMenu(self)
        action = menu.addAction(self.host.dock_text() if detached else
                                ('Open in separate window' if get_language() == 'en' else '在独立窗口打开'))
        chosen = menu.exec(event.globalPos())
        menu.deleteLater()
        if chosen is action and key in self.groups:
            if detached:
                self.host._restore_task(key)
            else:
                self.host._detach_task(key)

    def _dock(self, event):
        source = event.source()
        return (isinstance(source, DockTabButton) and
                source.window() in (*self.host.tabs._floating_windows.values(),
                                    *self.host._floating_documents.values()))

    def dragEnterEvent(self, event):
        if self._dock(event):
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dragMoveEvent(self, event):
        if self._dock(event):
            event.acceptProposedAction()
        else:
            super().dragMoveEvent(event)

    def dropEvent(self, event):
        if self._dock(event):
            window = event.source().window()
            QTimer.singleShot(0, window, window.close)
            event.acceptProposedAction()
        else:
            super().dropEvent(event)
