"""Collapsible navigation for permanent tools and active documents."""
from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QColor, QIcon, QPainter
from PySide6.QtWidgets import QFrame, QLabel, QMenu, QPushButton, QScrollArea, QVBoxLayout, QWidget

from badata.i18n.badata_copy_terms import MATCHUP_TITLE
from badata.i18n.i18n import get_language
from badata_ui.theme import current_appearance, orbit_colors
from .header import symbol
from .page_manager import PageId


GROUPS = (
    (('', ''), (('home', '综合首页', 'Overview'),)),
    (('01   资料', '01   LIBRARY'), (
        ('units', '单位', 'Units'),
        ('weapons', '武器', 'Weapons'), ('ammunition', '弹药', 'Ammunition'),
        ('compare', '数据对比', 'Comparison'))),
    (('02   推演', '02   PLANNING'), (
        ('battle', '战斗模拟', 'Battle Simulator'), ('matrix', *MATCHUP_TITLE),
        ('deck', '卡组编辑', 'Deck Editor'),
        ('map', '战术地图', 'Tactical Map'))),
    (('03   复盘', '03   REVIEW'), (
        ('plots', '图表工作台', 'Chart Workspace'),
        ('replay', '回放复盘', 'Replay Review'), ('analytics', '数据分析', 'Analytics'),
        ('history', '版本变化', 'History'))),
)
_TOOLS = {page.value: page for page in PageId}


class _Barcode(QWidget):
    def paintEvent(self, event):
        p = QPainter(self)
        p.setOpacity(.58)
        color = QColor(orbit_colors()['soft'])
        x = 0
        while x < self.width():
            for offset, width in ((0, 1), (3, 2), (7, 1), (9, 4), (16, 2)):
                p.fillRect(x + offset, 0, width, self.height(), color)
            x += 19


class Navigation(QScrollArea):
    def __init__(self, host):
        super().__init__()
        self.host = host
        self.setFrameShape(QFrame.NoFrame)
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.panel = QWidget()
        self.panel.setProperty('orbit', 'rail')
        self.setWidget(self.panel)
        self.body = QVBoxLayout(self.panel)
        self.buttons = {}
        self.labels = {}
        self.compact = False
        self.active = None
        for group, entries in GROUPS:
            if group[0]:
                label = QPushButton()
                label.setProperty('orbit', 'group')
                label.setCheckable(True)
                label.setChecked(True)
                label.toggled.connect(lambda _, section=group, items=entries: self._set_group(section, items))
                self.body.addSpacing(6)
                self.body.addWidget(label)
                self.labels[group] = label
            for key, zh, en in entries:
                button = QPushButton()
                button.setProperty('orbit', 'nav')
                button.setCheckable(True)
                button.setIconSize(QSize(18, 18))
                button.clicked.connect(lambda _, name=key: self.navigate(name))
                if key in _TOOLS:
                    button.setContextMenuPolicy(Qt.CustomContextMenu)
                    button.customContextMenuRequested.connect(lambda pos, name=key: self._tool_menu(name, pos))
                self.buttons[key] = button
                self.body.addWidget(button)
        self.body.addStretch()
        self.bars = _Barcode()
        self.bars.setFixedHeight(18)
        self.body.addWidget(self.bars)
        self.code = QLabel()
        self.code.setProperty('orbit', 'mono')
        self.body.addWidget(self.code)
        host.workspace_changed.connect(self.sync)

    def _set_group(self, section, items):
        button = self.labels[section]
        expanded = button.isChecked()
        en = get_language() == 'en'
        title = section[en]
        button.setText(('▾ ' if expanded else '▸ ') + (title[:2] if self.compact else title))
        action = ('Collapse' if en else '收起') if expanded else ('Expand' if en else '展开')
        button.setToolTip(action + '  ' + title)
        button.setAccessibleName(button.toolTip())
        for key, _, _ in items:
            self.buttons[key].setVisible(expanded)

    def reveal(self, key):
        for group, items in GROUPS:
            if group[0] and any(name == key for name, _, _ in items):
                self.labels[group].setChecked(True)
                break
        self.ensureWidgetVisible(self.buttons[key])

    def _tool_menu(self, key, pos):
        button = self.buttons[key]
        manager = self.host.page_manager
        page = _TOOLS[key]
        detached = self.host.tabs.indexOf(manager.tab(page)) < 0
        en = get_language() == 'en'
        menu = QMenu(button)
        action = menu.addAction(('Return to workspace' if en else '移回工作区') if detached else
                                ('Open in separate window' if en else '在独立窗口打开'))
        chosen = menu.exec(button.mapToGlobal(pos))
        menu.deleteLater()
        if chosen is not action:
            return
        if detached:
            manager.restore(page)
        else:
            manager.detach(page)

    def navigate(self, key):
        if key == 'home':
            self.host.open_home()
        elif key == 'map':
            self.host.open_tactical_map()
        elif key == 'matrix':
            self.host._open_matrix()
        elif key == 'plots':
            if not self.host.activate_document(key):
                from badata_ui.charts.workbench import Workspace
                charts = Workspace(self.host.dm)
                self.host.open_document(key, charts.windowTitle(), charts, key)
        elif key == 'history':
            self.host._open_history()
        elif key == 'compare':
            self.host.open_comparison()
        else:
            self.host.page_manager.activate(PageId(key))
        self.sync()

    def sync(self, *_):
        host = self.host
        current = host.stack.currentWidget()
        key = 'home' if current is host.home_page else None
        if current is host.tabs and host.tabs.currentWidget() is not None:
            key = host.page_manager.id_for(host.tabs.currentWidget()).value
        elif host.active_document_key() is not None:
            key = current.owner
        self.active = key
        for name, button in self.buttons.items():
            button.setChecked(name == key)

    def translate(self):
        en = get_language() == 'en'
        self.setAccessibleName('Main navigation' if en else '主导航')
        for group, entries in GROUPS:
            if group[0]:
                self._set_group(group, entries)
            for key, zh, english in entries:
                title = english if en else zh
                button = self.buttons[key]
                button.setText('' if self.compact else '  ' + title)
                hint = 'Right-click for window options' if en else '右键选择独立窗口或移回工作区'
                button.setToolTip(title + ('\n' + hint if key in _TOOLS else ''))
                button.setAccessibleName(title)
        self.apply_style()

    def apply_style(self):
        colors = orbit_colors()
        dense = current_appearance().density == 'compact'
        edge = 4 if self.compact else 8
        self.body.setContentsMargins(edge, 9 if dense else 15, edge, 12)
        self.body.setSpacing(2 if dense else 4)
        for key, button in self.buttons.items():
            icon = symbol(key, colors['ink'])
            selected = symbol(key, colors['key'])
            icon.addPixmap(selected.pixmap(36, 36), QIcon.Mode.Normal, QIcon.State.On)
            button.setIcon(icon)
            button.setMinimumHeight(button.fontMetrics().height() + (11 if dense else 18))
        self.bars.setVisible(not self.compact)
        self.code.setVisible(not self.compact)
        preferred = max(b.sizeHint().width() for b in (*self.buttons.values(), *self.labels.values()))
        self.setFixedWidth(max(70, preferred + 26) if self.compact else max(146, preferred + 34))

    def set_compact(self, value):
        if value != self.compact:
            self.compact = value
            self.translate()
