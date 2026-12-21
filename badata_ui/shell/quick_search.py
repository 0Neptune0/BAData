"""Local catalog and known deck search, scoped to the active data source."""
from pathlib import Path
import re
from unicodedata import normalize

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractSpinBox, QApplication, QComboBox, QDialog, QHBoxLayout,
                               QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem,
                               QPlainTextEdit, QPushButton, QSplitter, QTextEdit, QVBoxLayout, QWidget)

from badata.i18n.i18n import EN, get_language, tr


def _t(zh, en):
    return en if get_language() == 'en' else zh


def _fold(value):
    return ''.join(ch for ch in normalize('NFKC', str(value)).casefold() if ch.isalnum())


def _settings(host):
    sources = host.settings.get('catalog_search', {})
    source = str(host.dm.mod_dir or 'stock')
    if not isinstance(sources, dict):
        sources = {}
    data = sources.get(source, {})
    result = {}
    for key in ('recent', 'favorite', 'pinned'):
        values = data.get(key) if isinstance(data, dict) else None
        result[key] = [v for v in values if isinstance(v, str)] if isinstance(values, list) else []
    for key in ('decks', 'aliases'):
        values = data.get(key) if isinstance(data, dict) else None
        result[key] = {k: v for k, v in values.items() if isinstance(v, str)} if isinstance(values, dict) else {}

    def save():
        stored = host.settings.get('catalog_search', {})
        host.settings.data['catalog_search'] = {**(stored if isinstance(stored, dict) else {}), source: result}
        host._catalog_save_timer.start(350)

    return result, save


def remember(host, key, deck_name=None):
    data, save = _settings(host)
    if deck_name is not None:
        data['decks'][key] = deck_name
    data['recent'] = [key, *(item for item in data['recent'] if item != key)][:40]
    save()


def _records(host, data):
    reverse = {name: src for src, name in EN.items() if isinstance(name, str)}
    for table, label in (('Units', '单位'), ('Weapons', '武器'), ('Ammunitions', '弹药')):
        for uid, record in host.dm.id_maps.get(table, {}).items():
            names = [str(record[field]) for field in ('HUDName', 'Name', 'UIName', 'ShortName', 'NameCN', 'NameEN')
                     if record.get(field)]
            variants = set(names)
            for name in names:
                variants.update((EN.get(name, name), reverse.get(name, name), tr(name)))
                words = re.findall('[A-Za-z0-9]+', name)
                if len(words) > 1:
                    variants.add(''.join(s[0] for s in words))
            text = f'{tr(label)}   ·   {names[0] if names else "—"}   #{uid}'
            yield f'{table}/{uid}', (text, tuple(_fold(s) for s in variants))
    for key, name in data['decks'].items():
        if key.startswith('Decks/') and Path(key[6:]).suffix.lower() in ('.dek', '.json'):
            file = Path(key[6:]).name
            yield key, (f"{tr('卡组编辑')}   ·   {name}   {file}", (_fold(name), _fold(file)))
    editor = host._deck_editor
    name = editor._deck.name if editor else ''
    yield 'Current/', (_t('当前卡组', 'Current deck') + '   ' + name, (_fold(name), '卡组', 'deck'))


def _side_by_side(host, keys):
    from badata_ui.catalog.ordnance import AmmunitionDetailView, WeaponDetailView
    from badata_ui.catalog.unit.page import UnitDetailView
    views = {'Units': (UnitDetailView, 'render_unit'), 'Weapons': (WeaponDetailView, 'render_weapon'),
             'Ammunitions': (AmmunitionDetailView, 'render_ammunition')}
    dialog = QDialog(host)
    dialog.setWindowTitle(_t('并排查阅', 'Side by side'))
    dialog.setAttribute(Qt.WA_DeleteOnClose)
    dialog.resize(1260, 740)
    split = QSplitter(Qt.Horizontal)
    QVBoxLayout(dialog).addWidget(split)
    panes = []
    for key in keys:
        table, uid = key.split('/', 1)
        cls, render = views[table]
        view = cls(host.dm)
        if isinstance(view, UnitDetailView):
            view._temporary_loadout = True
        else:
            explorer = host.weapon_explorer if table == 'Weapons' else host.ammo_explorer
            view.request_compare.connect(explorer._open_record_compare)
        record = host.dm.id_maps[table][int(uid)]
        getattr(view, render)(record)
        view.request_navigate.connect(host.navigate_to)
        split.addWidget(view)
        panes.append((view, render, record))
        remember(host, key)

    def refresh_dps(blacklist_changed):
        for pane, method, item in panes:
            if isinstance(pane, UnitDetailView):
                pane.refresh_dps(blacklist_changed=blacklist_changed)
            else:
                tab = pane.dossier_tabs.currentIndex()
                getattr(pane, method)(item)
                pane.dossier_tabs.setCurrentIndex(tab)

    dialog.refresh_dps = refresh_dps
    token = id(dialog)
    host._search_pairs[token] = dialog
    dialog.finished.connect(lambda _: host._search_pairs.pop(token, None))
    dialog.show()


def open_search(host, shortcut):
    if QApplication.activeModalWidget() or QApplication.activePopupWidget():
        return
    if shortcut and isinstance(QApplication.focusWidget(), (QLineEdit, QPlainTextEdit, QTextEdit,
                                                            QAbstractSpinBox, QComboBox)):
        return
    source = host.dm.id_maps
    data, save = _settings(host)
    records = dict(_records(host, data))
    window = QDialog(host)
    window.setWindowTitle(host.search_button.toolTip())
    window.resize(740, 520)
    body = QVBoxLayout(window)
    body.setContentsMargins(18, 16, 18, 16)
    heading = QLabel(_t('全局搜索', 'Global search') + '    /    CTRL K')
    heading.setProperty('orbit', 'heading')
    body.addWidget(heading)
    source_label = QLabel()
    source_label.setTextFormat(Qt.PlainText)
    source_label.setProperty('orbit', 'meta')
    source_label.setText(host._source_label(host.dm.mod_dir))
    source_label.setWordWrap(True)
    body.addWidget(source_label)
    query = QLineEdit()
    query.setPlaceholderText(_t('名称、缩写、别名、ID 或卡组文件名', 'Name, initials, alias, ID or deck file'))
    query.setClearButtonEnabled(True)
    query.setAccessibleName(heading.text())
    scope = QComboBox()
    for text, code in ((_t('全部', 'All'), ''), (_t('最近查看', 'Recent'), 'recent'),
                       (_t('收藏', 'Favorites'), 'favorite'), (_t('固定', 'Pinned'), 'pinned'),
                       (_t('卡组', 'Decks'), 'decks')):
        scope.addItem(text, code)
    tools = QWidget()
    tools.setProperty('orbit', 'strip')
    top = QHBoxLayout(tools)
    top.addWidget(query, 1)
    top.addWidget(scope)
    body.addWidget(tools)
    results = QListWidget()
    body.addWidget(results)
    status = QLabel()
    status.setProperty('orbit', 'meta')
    status.setTextFormat(Qt.PlainText)
    status.setWordWrap(True)
    body.addWidget(status)
    actions = QHBoxLayout()
    body.addLayout(actions)
    favorite = QPushButton()
    pin = QPushButton()
    alias = QPushButton(_t('别名', 'Alias'))
    remove = QPushButton(_t('移除记录', 'Forget'))
    pair = QPushButton()
    launch = QPushButton(_t('打开', 'Open'))
    launch.setProperty('orbit', 'primary')
    remove.setProperty('orbit', 'plain')
    for button in (favorite, pin, alias, remove, pair, launch):
        button.setAutoDefault(False)
        actions.addWidget(button)
    first = None

    def current():
        return results.currentItem().data(Qt.UserRole) if results.currentItem() else None

    def selection():
        key = current()
        for button in (favorite, pin, alias, launch):
            button.setEnabled(bool(key))
        favorite.setText(_t('取消收藏', 'Unfavorite') if key in data['favorite'] else _t('收藏', 'Favorite'))
        pin.setText(_t('取消固定', 'Unpin') if key in data['pinned'] else _t('固定', 'Pin'))
        remove.setEnabled(bool(key and any(key in rows for rows in data.values())))
        remove.setToolTip(_t('清除此项的本地记录、别名和标记，保留原文件。',
                             'Forget the local entry, alias and marks. The file stays on disk.'))
        pair.setEnabled(bool(key and key.partition('/')[0] in ('Units', 'Weapons', 'Ammunitions')))
        pair.setText(_t('选为左栏', 'Set left') if first is None else _t('取消左栏', 'Cancel left')
                     if first == key else _t('并排查看', 'View pair'))

    def refresh(*_, keep=None):
        results.clear()
        term, mode = _fold(query.text()), scope.currentData()
        ordered = dict.fromkeys([*data['pinned'], *data['recent'], *data['favorite'], *records])
        if mode == 'recent':
            ordered = dict.fromkeys(data['recent'])
        matches = []
        for key in ordered:
            if key not in records or (mode and key not in data[mode] and not (mode == 'decks' and key == 'Current/')):
                continue
            text, names = records[key]
            other = data['aliases'].get(key, '')
            score = 0
            if term:
                if term == key.partition('/')[2] or term == _fold(other):
                    score = 0
                elif any(term in name for name in names) or term in _fold(other):
                    score = 1
                else:
                    continue
            marks = ('◆ ' if key in data['pinned'] else '') + ('★ ' if key in data['favorite'] else '')
            matches.append((score, key, marks + text + (f'   ·   {other}' if other else '')))
        row = 0
        for _, key, text in sorted(matches, key=lambda match: match[0])[:150]:
            if key == keep:
                row = results.count()
            item = QListWidgetItem(text, results)
            item.setData(Qt.UserRole, key)
            item.setToolTip(key[6:] if key.startswith('Decks/') else text)
        status.setText((_t('左栏 ', 'Left  ') + records[first][0] + '   ·   ' if first else '')
                       + _t('显示 ', 'Showing ') + f'{results.count()} / {len(matches)}')
        if results.count():
            results.setCurrentRow(row)
        selection()

    def change(kind):
        key = current()
        if not key:
            return
        if kind == 'alias':
            value, ok = QInputDialog.getText(window, alias.text(), _t('清空即删除', 'Clear to remove'),
                                              text=data['aliases'].get(key, ''))
            if not ok:
                return
            data['aliases'].pop(key, None)
            if value.strip():
                data['aliases'][key] = value.strip()[:128]
        elif kind == 'forget':
            for values in data.values():
                if isinstance(values, dict):
                    values.pop(key, None)
                elif key in values:
                    values.remove(key)
            if key.startswith('Decks/'):
                records.pop(key)
        elif key in data[kind]:
            data[kind].remove(key)
        else:
            data[kind].insert(0, key)
        save()
        refresh(keep=key)

    def compare():
        nonlocal first
        if first and first != current():
            window.done(2)
        else:
            first = None if first else current()
            refresh(keep=current())

    pair.clicked.connect(compare)
    favorite.clicked.connect(lambda: change('favorite'))
    pin.clicked.connect(lambda: change('pinned'))
    alias.clicked.connect(lambda: change('alias'))
    remove.clicked.connect(lambda: change('forget'))
    launch.clicked.connect(window.accept)
    query.textChanged.connect(refresh)
    query.returnPressed.connect(lambda: window.accept() if current() else None)
    scope.currentIndexChanged.connect(refresh)
    results.itemActivated.connect(lambda _: window.accept())
    results.currentItemChanged.connect(selection)
    refresh()
    query.setFocus()
    action = window.exec()
    key = current()
    window.deleteLater()
    if not action or not key or source is not host.dm.id_maps:
        return
    if action == 2:
        _side_by_side(host, (first, key))
    else:
        open_record(host, key)


def open_record(host, key):
    table, uid = key.split('/', 1)
    if table in ('Decks', 'Current'):
        page = host._open_deck_editor()
        if page is not None and table == 'Decks' and page._path != Path(uid):
            page.open_file(uid)
        elif page is not None:
            remember(host, key)
    else:
        current = host.stack.currentWidget()
        origin = None
        if current is host.tabs and host.tabs.currentWidget() in host.explorers:
            origin = host.tabs.currentWidget()
        elif host.active_document_key() is not None and current.owner in host.catalog_owners:
            origin = current.widget()
        host.navigate_to(table, int(uid), source=origin)
