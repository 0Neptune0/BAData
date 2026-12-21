"""Inspect the editor's snapshot without importing the comparison deck into the editor."""
from collections import Counter, defaultdict
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFrame, QHBoxLayout, QHeaderView, QLabel, QMessageBox,
    QPlainTextEdit, QProgressBar, QPushButton, QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget,
)

from badata.i18n.i18n import tr
from badata.deck.deck_model import DeckCard
from badata.deck.deck_editing import card_preview
from badata_ui.record_artwork import RecordArtwork
from badata_ui.deck_editor import _CATEGORIES, _amount, _t, read_deck


_ROLES = (
    ('反坦克', 'Anti-tank'), ('防空', 'Air defense'), ('侦察', 'Recon'),
    ('火力支援', 'Fire support'), ('补给', 'Supply'), ('航空', 'Aviation'),
)


def _capabilities(dm, uid, options):
    unit = dm.get_effective_unit(uid, options)
    tags = set()
    if unit.get('CategoryType') == 0 or unit.get('Role') == 13:
        tags.add(2)
    if unit.get('Type') in (8, 16):
        tags.add(5)
    if any(a.get('IsResupplyAbility') and a.get('CanResupply') for a in dm.get_unit_abilities(uid, options)):
        tags.add(4)
    for pair in dm.get_unit_weapons_and_ammo_all(unit['Id'], options):
        weapon = pair['weapon'].get('Type')
        ammo = pair.get('ammo')
        if not ammo or (ammo.get('Damage') or 0) <= 0:
            continue
        targets = ammo.get('TargetType') or 0
        if targets & 4 and (ammo.get('PenetrationAtGroundRange') or 0) >= 300:
            tags.add(0)
        if targets & 24 and (weapon in (85, 86, 87, 88, 115) or unit.get('Role') in (15, 16)):
            tags.add(1)
        if weapon in (111, 112, 113, 82):
            tags.add(3)
    return tags


class _Snapshot:
    def __init__(self, page, deck):
        self.deck = deck
        self.report = page.rules.validate(deck)
        self.coverage = [Counter() for _ in _ROLES]
        self.cards = {}
        self.unknown = 0
        occurrences = Counter()
        for index, card in enumerate(deck.cards):
            self.cards[(card.unit_id, occurrences[card.unit_id])] = index
            occurrences[card.unit_id] += 1
            for uid, quantity, ids in ((card.unit_id, card.count, card.option_ids),
                                       (card.transport_id, card.transport_count, card.transport_option_ids)):
                if not quantity:
                    continue
                options = page._card_options(uid, ids)
                if options is None:
                    self.unknown += quantity
                    continue
                for role in _capabilities(page.dm, uid, options):
                    self.coverage[role][uid] += quantity

    def description(self, prefix):
        units = sum(c.count for c in self.deck.cards)
        transports = sum(c.transport_count for c in self.deck.cards)
        totals = f'{_amount(self.report.points)} / {_amount(self.report.max_points)} pt'
        counts = _t(f'{len(self.deck.cards)} 卡 · {units} 单位 + {transports} 载具',
                    f'{len(self.deck.cards)} cards · {units} units + {transports} transports')
        warnings = _t(f'校验问题 {len(self.report.issues)} · 未识别 {self.unknown}',
                      f'{len(self.report.issues)} issues · {self.unknown} unresolved')
        origin = self.deck.data_source or _t('来源未标注', 'Source unspecified')
        return f'{prefix}   {self.deck.name}   ·   {totals}   ·   {counts}   ·   {warnings}   ·   {origin}'


def _label(text):
    label = QLabel(text)
    label.setTextFormat(Qt.PlainText)
    label.setWordWrap(True)
    label.setTextInteractionFlags(Qt.TextSelectableByMouse)
    return label


def _table(headers, rows):
    table = QTableWidget(len(rows), len(headers))
    table.setHorizontalHeaderLabels(headers)
    table.setSelectionBehavior(QAbstractItemView.SelectRows)
    table.setSelectionMode(QAbstractItemView.SingleSelection)
    table.setEditTriggers(QAbstractItemView.NoEditTriggers)
    table.setWordWrap(False)
    table.verticalHeader().hide()
    table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
    table.horizontalHeader().setSectionResizeMode(len(headers) - 1, QHeaderView.Stretch)
    for row, values in enumerate(rows):
        for column, text in enumerate(values):
            cell = QTableWidgetItem(str(text))
            cell.setToolTip(str(text))
            table.setItem(row, column, cell)
    table.verticalHeader().setDefaultSectionSize(table.fontMetrics().height() * 2 + 8)
    return table


def _coverage(page, dialog, snapshots):
    headers = [_t('能力', 'Capability'), _t('当前数量', 'Current')]
    if len(snapshots) == 2:
        headers.extend((_t('基准数量', 'Baseline'), _t('基准 − 当前', 'Baseline − current')))
    headers.append(_t('提供单位与载具', 'Contributors'))
    rows = []
    for i, role in enumerate(_ROLES):
        counts, sources = [], []
        for snapshot in snapshots:
            providers = snapshot.coverage[i]
            counts.append(sum(providers.values()))
            text = ', '.join(f'{page._unit_name(uid)} ×{count}' for uid, count in providers.items())
            if not text:
                text = _t('未识别覆盖', 'No detected coverage') if snapshot.unknown else _t('缺口', 'Gap')
            sources.append(text)
        values = [_t(*role), *counts]
        if len(counts) == 2:
            values.append(f'{counts[1] - counts[0]:+d}')
        rows.append([*values, '\n'.join(sources)])
    panel = QWidget()
    layout = QVBoxLayout(panel)
    current = snapshots[0]
    totals = [sum(group.values()) for group in current.coverage]
    status = _label(_t('能力覆盖', 'Coverage') + f'   {sum(n > 0 for n in totals)} / {len(_ROLES)}')
    status.setProperty('orbit', 'heading')
    layout.addWidget(status)
    table = _table(headers, rows)
    table.setAlternatingRowColors(True)
    layout.addWidget(table, 1)
    scale = max(1, *totals)
    for row, total in enumerate(totals):
        meter = QProgressBar()
        meter.setRange(0, scale)
        meter.setValue(total)
        meter.setFormat(str(total) if total else _t('未识别', 'Unknown') if current.unknown else _t('缺口', 'Gap'))
        meter.setAccessibleName(_t(*_ROLES[row]))
        meter.setToolTip(_t('条长相对当前最多数量', 'Relative to the largest current count'))
        meter.setAlignment(Qt.AlignCenter)
        table.setCellWidget(row, 1, meter)
    table.setColumnWidth(1, 140)
    table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Interactive)
    if len(snapshots) == 1 and page._valid_specializations():
        _role_candidates(page, dialog, current, layout, table)
    note = _label(_t(
        '按已选配装和数量估算，含载具，同一单位可计入多项。仅识别配置中已有的能力。双行依次为当前、基准。\n'
        '反坦克按对车弹药远端穿深 ≥ 300，防空按专用防空武器、空空导弹或防空单位且含对空弹药。'
        '侦察按类别或角色，火力支援含火炮、迫击炮、多管火箭炮及巡航导弹，补给按可补给能力，航空含直升机与固定翼。',
        'Counts use explicit loadouts and quantities, including transports. Roles can overlap. '
        'Detection is approximate. Contributor lines show current then baseline.\n'
        'AT uses vehicle-targeting ammo with ground penetration ≥ 300. Air defense needs anti-air ammo on '
        'dedicated AA units or AA weapons including air-to-air missiles. Recon uses category or role. '
        'Fire support includes artillery, mortars, MLRS and cruise missiles. Supply requires resupply ability. '
        'Aviation includes helicopters and fixed-wing aircraft.'))
    note.setProperty('orbit', 'meta')
    layout.addWidget(note)
    return panel


def _role_candidates(page, dialog, snapshot, layout, table):
    candidates = defaultdict(list)
    used = {card.unit_id for card in snapshot.deck.cards}
    for unit in page.rules.available_units(snapshot.deck):
        uid = unit['Id']
        if uid in used or page._no_slots(uid) or not (page.rules.max_count(snapshot.deck, uid) or 0):
            continue
        options = page.dm.get_default_unit_options(uid)
        card = DeckCard(uid, option_ids=tuple(option['Id'] for option in options))
        if page._card_options(uid, card.option_ids) is None:
            continue
        for role in _capabilities(page.dm, uid, options):
            candidates[role].append(card)
    tray = QFrame()
    tray.setProperty('orbit', 'strip')
    layout.addWidget(tray)
    line = QHBoxLayout(tray)
    image = RecordArtwork(max_size=(110, 52))
    line.addWidget(image)
    content = QVBoxLayout()
    line.addLayout(content, 1)
    choices = QComboBox()
    choices.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
    choices.setMinimumContentsLength(12)
    choices.setAccessibleName(_t('该能力的候选单位', 'Units with this capability'))
    content.addWidget(choices)
    summary = _label('')
    content.addWidget(summary)
    preview = QPushButton(_t('预览添加', 'Preview addition'))
    preview.setProperty('orbit', 'primary')
    line.addWidget(preview)

    def refresh(*_):
        card = choices.currentData()
        preview.setEnabled(card is not None)
        image.set_record('unit', page.units[card.unit_id] if card else None)
        if card is None:
            summary.setText(_t('当前专精和卡槽下没有可添加的默认配装。', 'No default loadouts available for these specs and slots.'))
            return
        cost, _, category, remaining = card_preview(page.rules, snapshot.deck, None, card, snapshot.report)
        summary.setText(_t('默认配置 ×1', 'Default ×1') + f'   {_amount(cost)} pt   ·   ' +
                        _t('预计剩余总点数 / 类别点数', 'Projected total / category remaining') +
                        f'   {_amount(remaining)} / {_amount(category)}')

    def choose_role(row, *_):
        choices.blockSignals(True)
        choices.clear()
        for card in candidates[row]:
            choices.addItem(f'{page._unit_name(card.unit_id)}  #{card.unit_id}', card)
        choices.blockSignals(False)
        refresh()

    def activate():
        card = choices.currentData()
        if card is not None:
            dialog.accept()
            page._edit_card(None, preview=card)

    preview.clicked.connect(activate)
    table.currentCellChanged.connect(choose_role)
    choices.currentIndexChanged.connect(refresh)
    table.setCurrentCell(next((i for i, role in enumerate(snapshot.coverage) if not role), 0), 0)


def _distribution(snapshots):
    headers = [_t('类别', 'Category'), _t('当前点数 / 上限', 'Points / cap'), _t('占比', 'Share'), _t('卡槽', 'Slots')]
    if len(snapshots) == 2:
        headers.extend((_t('基准点数 / 上限', 'Baseline points / cap'), _t('占比', 'Share'),
                        _t('卡槽', 'Slots'), _t('基准 − 当前', 'Baseline − current')))
    rows = []
    for i, name in enumerate(_CATEGORIES):
        cells = [tr(name)]
        costs = []
        for snapshot in snapshots:
            usage = snapshot.report.categories[i]
            total = snapshot.report.points
            costs.append(usage.points)
            share = f'{usage.points / total:.1%}' if total and usage.points is not None else '—'
            cells.extend((f'{_amount(usage.points)} / {_amount(usage.max_points)}', share,
                          f'{usage.slots} / {_amount(usage.max_slots)}'))
        if len(costs) == 2:
            cells.append('—' if None in costs else f'{costs[1] - costs[0]:+d}')
        rows.append(cells)
    table = _table(headers, rows)
    for deck_index, snapshot in enumerate(snapshots):
        total = snapshot.report.points
        for i, usage in enumerate(snapshot.report.categories):
            if total and usage.points is not None:
                share = QProgressBar()
                share.setRange(0, 1000)
                share.setValue(round(1000 * usage.points / total))
                share.setFormat(f'{usage.points / total:.1%}')
                share.setAlignment(Qt.AlignCenter)
                share.setAccessibleName(tr(_CATEGORIES[i]))
                table.setCellWidget(i, 2 + 3 * deck_index, share)
    return table


def _card_text(page, card):
    def options(uid, identifiers):
        names = []
        for ident in sorted(identifiers):
            rows = page.rules.selected_option(uid, ident)
            name = rows[1].get('Name') if rows else ''
            names.append(f'{name or ""} #{ident}')
        return ' / '.join(names) or '—'
    lines = [options(card.unit_id, card.option_ids)]
    if card.transport_id is not None:
        lines.append(f'{page._unit_name(card.transport_id)} ×{card.transport_count}  '
                     f'{options(card.transport_id, card.transport_option_ids)}')
    return ' · '.join(lines)


def _differences(page, dialog, current, other):
    rows, targets = [], []
    for key in dict.fromkeys((*current.cards, *other.cards)):
        left, right = current.cards.get(key), other.cards.get(key)
        a = current.deck.cards[left] if left is not None else None
        b = other.deck.cards[right] if right is not None else None
        entries = []
        for snapshot, index, card in ((current, left, a), (other, right, b)):
            if card is None:
                entries.append(('—', '—', '—'))
                continue
            usage = snapshot.report.cards[index]
            entries.append((f'{card.count} / {_amount(usage.max_count)}', _amount(usage.points), _card_text(page, card)))
        if (a and b and entries[0] == entries[1] and a.transport_id == b.transport_id
                and a.transport_count == b.transport_count and sorted(a.option_ids) == sorted(b.option_ids)
                and sorted(a.transport_option_ids) == sorted(b.transport_option_ids)):
            continue
        title = f'{page._unit_name(key[0])} #{key[0]}'
        rows.append([title, *(f'{x}\n{y}' for x, y in zip(*entries))])
        targets.append((left, b, entries[0][2], entries[1][2]))
    panel = QWidget()
    layout = QVBoxLayout(panel)
    if not rows:
        layout.addWidget(_label(_t('没有卡片差异。', 'No card differences.')))
        return panel
    layout.addWidget(_label(_t('上行为当前，下行为基准。双击差异编辑当前卡片，基准独有卡片可预览添加。',
                               'Current deck above, baseline below. Double-click to edit a card or preview adding one from the baseline.')))
    table = _table([tr('单位'), _t('数量 / 可用', 'Count / available'), _t('点数', 'Points'),
                    _t('配装与载具', 'Loadout and transport')], rows)
    layout.addWidget(table, 1)
    details = QPlainTextEdit()
    details.setReadOnly(True)
    details.setMaximumHeight(details.fontMetrics().height() * 6 + 12)
    details.setAccessibleName(_t('配装与载具', 'Loadout and transport'))
    layout.addWidget(details)

    def show_card(row, *_):
        if row < 0:
            return
        _, _, first, second = targets[row]
        details.setPlainText(_t('当前  ', 'Current  ') + first + '\n' + _t('基准  ', 'Baseline  ') + second)

    table.currentCellChanged.connect(show_card)
    action = QPushButton(_t('编辑或预览添加', 'Edit or preview addition'))
    action.setProperty('orbit', 'primary')
    layout.addWidget(action)
    table.setCurrentCell(0, 0)

    def activate():
        row = table.currentRow()
        if row < 0:
            return
        index, card, _, _ = targets[row]
        if index is None:
            available = {u['Id'] for u in page.rules.available_units(page._deck)}
            if (not page._valid_specializations() or card.unit_id not in available or page._no_slots(card.unit_id)
                    or any(c.unit_id == card.unit_id for c in page._deck.cards)):
                QMessageBox.information(dialog, dialog.windowTitle(),
                                        _t('请检查当前专精、重复单位和剩余卡槽。',
                                           'Check specializations, duplicates and free slots.'))
                return
        dialog.accept()
        if index is not None:
            page.focus_card(index, edit=True)
        else:
            page._edit_card(None, preview=card)

    table.itemActivated.connect(lambda _: activate())
    action.clicked.connect(activate)
    return panel


def _show(page, reference=None):
    snapshots = [_Snapshot(page, page._deck)]
    dialog = QDialog(page)
    dialog.resize(890, 610)
    dialog.setWindowTitle(_t('卡组分析', 'Deck Analysis') if reference is None else _t('卡组对比', 'Compare decks'))
    layout = QVBoxLayout(dialog)
    title = _label(dialog.windowTitle())
    title.setProperty('orbit', 'title')
    layout.addWidget(title)
    header = _label(snapshots[0].description(_t('当前', 'Current')))
    header.setProperty('orbit', 'heading')
    layout.addWidget(header)
    tabs = QTabWidget()
    if reference is not None:
        snapshots.append(_Snapshot(page, reference))
        layout.addWidget(_label(snapshots[1].description(_t('基准', 'Baseline'))))
        rows = []
        for label, key in (
                (_t('已用点数', 'Spent'), lambda s: s.report.points),
                (_t('剩余点数', 'Remaining'), lambda s: s.report.max_points - s.report.points
                 if None not in (s.report.max_points, s.report.points) else None),
                (_t('覆盖类别', 'Roles covered'), lambda s: sum(bool(r) for r in s.coverage)),
                (_t('卡片', 'Cards'), lambda s: len(s.deck.cards))):
            a, b = (key(s) for s in snapshots)
            rows.append((label, _amount(a), _amount(b), '—' if None in (a, b) else f'{b - a:+d}'))
        tabs.addTab(_table([_t('参数', 'Metric'), _t('当前', 'Current'), _t('基准', 'Baseline'),
                            _t('基准 − 当前', 'Baseline − current')], rows), _t('方案对比', 'Comparison'))
        layout.addWidget(_label(_t('两套卡组均按当前数据源重算。若原始版本不同，单位编号与数值可能不对应。',
                                   'Both decks use the active data source. IDs and values may differ across versions.')))
        tabs.addTab(_differences(page, dialog, *snapshots), _t('卡片差异', 'Card differences'))
    tabs.addTab(_coverage(page, dialog, snapshots), _t('能力覆盖', 'Coverage'))
    tabs.addTab(_distribution(snapshots), _t('点数分布', 'Points by category'))
    layout.addWidget(tabs, 1)
    close = QDialogButtonBox(QDialogButtonBox.Close)
    close.rejected.connect(dialog.reject)
    layout.addWidget(close)
    dialog.exec()
    dialog.deleteLater()


def open_analysis(page):
    _show(page)


def open_comparison(page):
    name, _ = QFileDialog.getOpenFileName(page, _t('选择基准卡组', 'Choose baseline deck'),
                                          str(Path(page._path).parent) if page._path else '',
                                          'Broken Arrow / BAData (*.dek *.json)')
    if not name:
        return
    try:
        deck = read_deck(name)
    except (OSError, ValueError) as error:
        QMessageBox.warning(page, tr('导入卡组失败'), str(error))
        return
    _show(page, deck)
