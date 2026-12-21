"""Local workspace dashboard. Search and favorites use the active source's library."""
from pathlib import Path

from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (QBoxLayout, QComboBox, QFrame, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
                               QPushButton, QScrollArea, QSizePolicy, QVBoxLayout, QWidget)

from badata.i18n.i18n import get_language, tr
from badata_ui.record_artwork import ArtworkIcons
from badata_ui.theme import current_appearance, orbit_colors
from .feature import Feature
from .header import symbol
from .quick_search import _settings, open_record


def _t(zh, en):
    return en if get_language() == 'en' else zh


def _label(role):
    label = QLabel()
    label.setProperty('orbit', role)
    label.setTextFormat(Qt.PlainText)
    return label


class _Budget(QWidget):
    def __init__(self):
        super().__init__()
        self.setFixedHeight(13)
        self.fraction = 0

    def paintEvent(self, event):
        p = QPainter(self)
        colors = orbit_colors()
        used = QColor(colors['down' if self.fraction > 1 else 'key'])
        empty = QColor(colors['line'])
        for i in range(30):
            left, right = round(i * self.width() / 30), round((i+1) * self.width() / 30)
            p.fillRect(left, 0, right-left-2, self.height(), used if i < round(self.fraction * 30) else empty)


class HomePage(QScrollArea):
    def __init__(self, host):
        super().__init__()
        self.host = host
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.NoFrame)
        content = QWidget()
        self.setWidget(content)
        self.body = QVBoxLayout(content)
        heading = QHBoxLayout()
        self.body.addLayout(heading)
        self.mark, self.title, self.source = _label('mono'), _label('title'), _label('meta')
        self.source.setWordWrap(True)
        self.source.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        for label in (self.mark, self.title, self.source):
            heading.addWidget(label, int(label is self.source))
        self.history = QPushButton()
        self.history.setProperty('orbit', 'plain')
        self.history.clicked.connect(host._open_history)
        heading.addWidget(self.history)
        self.feature = Feature(host)
        self.body.addWidget(self.feature)
        row = QHBoxLayout()
        self.body.addLayout(row)
        self.shortcuts = {}
        for key in ('units', 'deck', 'battle', 'map'):
            button = QPushButton()
            button.clicked.connect(lambda _, name=key: host.navigation.navigate(name))
            self.shortcuts[key] = button
            row.addWidget(button, 1)
        self.panels = QHBoxLayout()
        self.body.addLayout(self.panels, 1)

        def panel(stretch):
            frame = QFrame()
            frame.setProperty('orbit', 'panel')
            self.panels.addWidget(frame, stretch)
            layout = QVBoxLayout(frame)
            layout.setContentsMargins(15, 13, 15, 14)
            title = _label('heading')
            bar = QHBoxLayout()
            bar.addWidget(title, 1)
            layout.addLayout(bar)
            return layout, title, bar

        left, self.work_title, actions = panel(11)
        self.mode = QComboBox()
        self.mode.currentIndexChanged.connect(self._work)
        actions.addWidget(self.mode)
        self.work = QListWidget()
        self.icons = ArtworkIcons(self.work)
        self._art_rows = set()
        self._icon_timer = QTimer(self, singleShot=True, interval=0)
        self._icon_timer.timeout.connect(self._load_work_art)
        self.work.verticalScrollBar().valueChanged.connect(lambda _: self._icon_timer.start())
        self.work.setIconSize(QSize(68, 37))
        self.work.setTextElideMode(Qt.ElideMiddle)
        self.work.setUniformItemSizes(True)
        self.work.setMinimumHeight(145)
        self.work.itemActivated.connect(self._launch)
        self.work.currentItemChanged.connect(self._selection)
        left.addWidget(self.work, 1)
        self.empty = _label('meta')
        self.empty.setAlignment(Qt.AlignCenter)
        self.empty.setWordWrap(True)
        left.addWidget(self.empty, 1)
        actions = QHBoxLayout()
        left.addLayout(actions)
        self.extra, self.launch = QPushButton(), QPushButton()
        self.extra.setProperty('orbit', 'plain')
        self.extra.clicked.connect(self._toggle)
        self.launch.clicked.connect(lambda: self._launch(self.work.currentItem()))
        actions.addWidget(self.extra)
        actions.addStretch()
        actions.addWidget(self.launch)

        right, self.deck_title, bar = panel(10)
        self.count = _label('mono')
        bar.addWidget(self.count)
        self.decks = QComboBox()
        self.decks.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.decks.setMinimumContentsLength(12)
        self.decks.currentIndexChanged.connect(self._deck)
        right.addWidget(self.decks)
        self.total = _label('title')
        self.total.setWordWrap(True)
        self.meter = _Budget()
        self.report = _label('meta')
        self.report.setWordWrap(True)
        right.addWidget(self.total)
        right.addWidget(self.meter)
        right.addWidget(self.report)
        right.addStretch()
        buttons = QHBoxLayout()
        right.addLayout(buttons)
        self.edit, self.compare, self.coverage = QPushButton(), QPushButton(), QPushButton()
        self.edit.setProperty('orbit', 'primary')
        for name, button in (('edit', self.edit), ('compare', self.compare), ('coverage', self.coverage)):
            button.clicked.connect(lambda _, action=name: self._open_deck(action))
            buttons.addWidget(button)
        self.retranslate_ui()

    def retranslate_ui(self):
        self.title.setText(_t('综合首页', 'Overview'))
        self.history.setText(_t('版本变化', 'History'))
        for button, label in zip(self.shortcuts.values(), (_t('单位', 'Units'), _t('卡组编辑', 'Deck Editor'),
                                                            tr('模拟战斗'), _t('战术地图', 'Tactical Map'))):
            button.setText(label)
        self.work_title.setText(_t('最近工作', 'Recent work'))
        self.deck_title.setText(_t('常用卡组', 'Decks'))
        self.mode.setAccessibleName(self.work_title.text())
        self.decks.setAccessibleName(self.deck_title.text())
        index = self.mode.currentIndex()
        self.mode.blockSignals(True)
        self.mode.clear()
        self.mode.addItems([_t('全部', 'All'), _t('收藏', 'Favorites'), tr('单位'), _t('回放', 'Replays')])
        self.mode.setCurrentIndex(max(0, index))
        self.mode.blockSignals(False)
        self.edit.setText(_t('编辑图卡', 'Edit cards'))
        self.compare.setText(_t('比较方案', 'Compare'))
        self.coverage.setText(_t('卡组分析', 'Deck Analysis'))
        self.refresh()

    def apply_style(self):
        colors = orbit_colors()
        dense = current_appearance().density == 'compact'
        gap = 10 if dense else 15
        self.body.setContentsMargins(gap+3, gap, gap+3, gap)
        self.body.setSpacing(gap)
        self.panels.setSpacing(gap)
        self.mark.setPixmap(symbol('slashes', colors['orange']).pixmap(29, 29))
        self.history.setIcon(symbol('history', colors['soft']))
        for key, button in self.shortcuts.items():
            button.setIcon(symbol(key, colors['key']))
            button.setMinimumHeight(button.fontMetrics().height() + (15 if dense else 24))
        self.feature.apply_style()
        self._work()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        narrow = self.viewport().width() < max(735, self.fontMetrics().height() * 36)
        self.panels.setDirection(QBoxLayout.Direction.TopToBottom if narrow else QBoxLayout.Direction.LeftToRight)
        self._icon_timer.start()

    def showEvent(self, event):
        super().showEvent(event)
        self._icon_timer.start()

    def _replay_paths(self):
        paths = self.host.settings.get('recent_replays')
        if not isinstance(paths, list):
            return []
        return [p for p in paths if isinstance(p, str) and Path(p).is_absolute()][:20]

    def remember_replay(self, path):
        paths = [path, *(p for p in self._replay_paths() if Path(p) != Path(path))]
        self.host.settings.set('recent_replays', paths[:20])
        if self.isVisible():
            self._work()

    def _launch(self, item):
        if not item:
            self.host._quick_search()
            return
        key = item.data(Qt.UserRole)
        if not key.startswith('Replay/'):
            open_record(self.host, key)
            return
        path = Path(key[7:])
        page = self.host.activate_replay()
        if page is None:
            return
        state = page.replay_state()
        if state.pending:
            self.host.statusBar().showMessage(_t('回放正在加载，稍后可重新选择。',
                                                'A replay is loading. Try again when ready.'), 4000)
        elif state.path != path:
            page.open_replay(str(path))

    def _selection(self):
        item = self.work.currentItem()
        key = item.data(Qt.UserRole) if item else ''
        self.extra.setVisible(bool(key))
        if key.startswith('Replay/'):
            self.extra.setText(_t('移除记录', 'Forget'))
        elif key in self.favorites:
            self.extra.setText(_t('取消收藏', 'Unfavorite'))
        else:
            self.extra.setText(_t('收藏', 'Favorite'))
        self.launch.setText(_t('打开', 'Open') if item else _t('搜索与收藏', 'Search and favorites'))

    def _toggle(self):
        item = self.work.currentItem()
        if not item:
            return
        key = item.data(Qt.UserRole)
        if key.startswith('Replay/'):
            self.host.settings.set('recent_replays', [p for p in self._replay_paths() if p != key[7:]])
        else:
            data, save = _settings(self.host)
            if key in data['favorite']:
                data['favorite'].remove(key)
            else:
                data['favorite'].insert(0, key)
            save()
        self._work()

    def _load_work_art(self):
        if not self.work.isVisible():
            return
        viewport = self.work.viewport().rect()
        first = max(0, self.work.indexAt(viewport.topLeft()).row())
        for row in range(first, self.work.count()):
            item = self.work.item(row)
            if self.work.visualItemRect(item).top() > viewport.bottom():
                break
            if row in self._art_rows:
                continue
            self._art_rows.add(row)
            table, _, uid = item.data(Qt.UserRole).partition('/')
            kind = {'Units': 'unit', 'Weapons': 'weapon', 'Ammunitions': 'ammo'}.get(table)
            if kind:
                record = self.host.dm.id_maps[table][int(uid)]
                self.icons.request(kind, record, lambda icon, target=item: self._work_icon(target, icon),
                                   size=(136, 74))

    def _work_icon(self, item, icon):
        if icon.isNull():
            return  # Keep the category symbol for records without game artwork.
        size = self.work.iconSize()
        scale = self.work.devicePixelRatioF()
        pixmap = QPixmap(round(size.width() * scale), round(size.height() * scale))
        pixmap.setDevicePixelRatio(scale)
        pixmap.fill(QColor(orbit_colors()['night']))
        painter = QPainter(pixmap)
        icon.paint(painter, 3, 2, size.width() - 6, size.height() - 4, Qt.AlignCenter)
        painter.end()
        item.setIcon(QIcon(pixmap))

    def _work(self):
        self.icons.clear()
        self._art_rows.clear()
        selected = self.work.currentItem()
        previous = selected.data(Qt.UserRole) if selected else None
        self.work.clear()
        data, _ = _settings(self.host)
        self.favorites = data['favorite']
        self.mode.setItemText(1, _t('收藏', 'Favorites') + f'   {len(self.favorites)}')
        mode = self.mode.currentIndex()
        keys = self.favorites if mode == 1 else data['recent']
        if mode == 2:
            keys = [k for k in keys if k.startswith('Units/')]
        paths = self._replay_paths() if mode in (0, 3) else ()
        if mode in (0, 3):
            replays = ['Replay/' + p for p in paths]
            keys = replays if mode == 3 else replays[:1] + keys + replays[1:]
        labels = {'Units': (tr('单位'), 'units'), 'Weapons': (tr('武器'), 'weapons'),
                  'Ammunitions': (tr('弹药'), 'ammunition')}
        color = orbit_colors()['key']
        for key in dict.fromkeys(keys):
            kind, _, uid = key.partition('/')
            if kind == 'Replay' and uid in paths:
                name, detail, icon = Path(uid).name, _t('本地回放', 'Local replay'), 'replay'
            elif kind == 'Decks' and key in data['decks'] and Path(uid).suffix.lower() in ('.dek', '.json'):
                name, detail, icon = data['decks'][key], Path(uid).name, 'deck'
            elif key == 'Current/':
                name, detail, icon = _t('当前卡组', 'Current deck'), tr('卡组编辑'), 'deck'
            elif kind in labels and uid.isdecimal() and len(uid) <= 16:
                record = self.host.dm.id_maps.get(kind, {}).get(int(uid))
                if not record:
                    continue
                name = record.get('HUDName') or record.get('Name') or record.get('UIName') or '—'
                label, icon = labels[kind]
                detail = f'{label}   /   #{uid}'
            else:
                continue
            alias = data['aliases'].get(key)
            prefix = '◆  ' if key in data['pinned'] else ''
            item = QListWidgetItem(symbol(icon, color), f'{prefix}{name}\n{detail}' + (f'   ·   {alias}' if alias else ''))
            item.setToolTip(uid if kind in ('Replay', 'Decks') else item.text())
            item.setData(Qt.UserRole, key)
            self.work.addItem(item)
            if key == previous:
                self.work.setCurrentItem(item)
        if self.work.count() and not self.work.currentItem():
            self.work.setCurrentRow(0)
        self.work.setVisible(bool(self.work.count()))
        self.empty.setVisible(not self.work.count())
        self.empty.setText(_t('暂无记录。浏览单位、搜索资料或打开本地回放。', 'No entries. Explore units, search or open a local replay.'))
        self._selection()
        self._icon_timer.start()

    def _deck(self):
        editor = self.host._deck_editor
        active = editor is not None and self.decks.currentData() == 'Current/'
        self.meter.setVisible(active)
        self.total.setVisible(active)
        if active:
            from badata_ui.deck_analysis import _Snapshot
            snapshot = _Snapshot(editor, editor._deck)
            used, limit = snapshot.report.points, snapshot.report.max_points
            self.total.setText(' / '.join('—' if v is None else f'{v:,}' for v in (used, limit)) + _t(' 点', ' pts'))
            self.meter.fraction = used / limit if limit and used is not None else 0
            self.meter.setVisible(bool(limit and used is not None))
            self.meter.update()
            counts = sum(bool(c) for c in snapshot.coverage), len(snapshot.coverage)
            self.report.setText(_t('能力覆盖', 'Coverage') + f'   {counts[0]} / {counts[1]}    ·    ' +
                                _t('校验问题', 'Issues') + f'   {len(snapshot.report.issues)}')
        else:
            self.report.setText(_t('打开卡组后查看点数、校验结果与能力覆盖。', 'Open a deck to see points, validation and coverage.'))

    def _open_deck(self, action):
        key = self.decks.currentData() or 'Current/'
        open_record(self.host, key)
        editor = self.host._deck_editor
        if editor is None or key.startswith('Decks/') and editor._path != Path(key[6:]):
            return
        if action == 'compare':
            editor.comparison_button.click()
        elif action == 'coverage':
            editor.analysis_button.click()
        else:
            editor.graphical.setChecked(True)

    def refresh(self):
        dm = self.host.dm
        source = self.host._source_label(dm.mod_dir)
        version = dm.table_source.name[:15] if dm._table_resource_dir else _t('版本未知', 'Unknown version')
        counts = [f"{tr(label)} {len(dm.raw_data.get(table, ())):,}"
                  for table, label in (('Units', '单位'), ('Weapons', '武器'), ('Ammunitions', '弹药'))]
        self.source.setText('   ·   '.join(['00 / OVERVIEW', source, version, *counts]))
        self.source.setToolTip(dm.data_source_status())
        data, _ = _settings(self.host)
        self.feature.refresh(int(k[6:]) for k in data['recent']
                             if k.startswith('Units/') and k[6:].isdecimal() and len(k) <= 22)
        self._work()
        self.decks.blockSignals(True)
        self.decks.clear()
        editor = self.host._deck_editor
        if editor is not None:
            self.decks.addItem(_t('当前卡组', 'Current deck') + '   ·   ' + editor._deck.name, 'Current/')
        for key in dict.fromkeys([*data['pinned'], *data['recent'], *data['decks']]):
            if key.startswith('Decks/') and key in data['decks'] and Path(key[6:]).suffix.lower() in ('.json', '.dek'):
                label = data['decks'][key] + '   ·   ' + Path(key[6:]).name
                self.decks.addItem(label, key)
                self.decks.setItemData(self.decks.count() - 1, key[6:], Qt.ToolTipRole)
        self.count.setText(f'DECK   {self.decks.count():02d}')
        self.decks.setVisible(bool(self.decks.count()))
        self.decks.blockSignals(False)
        self._deck()
