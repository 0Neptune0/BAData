"""Player and version scoped unit performance with replay drill-down."""
from collections import defaultdict
from pathlib import Path

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton, QSplitter, QVBoxLayout, QWidget

from badata_ui.common.static_copy import header_captions, static_text
from .import_worker import text
from .match import _Table


_SUMMARY = (
    ('单位 ID', 'Unit ID'), ('本机参考名', 'Local name'), ('版本', 'Version'),
    ('出场局', 'Matches'), ('有效局', 'Eligible'), ('出场 %', 'Use %'),
    ('观测段', 'Samples'), ('确认损失', 'Losses'), ('观测损失 %', 'Observed loss %'),
    ('平均观测存活', 'Mean observed life'), ('已核击毁', 'Verified kills'),
    ('已核收益', 'Verified points'), ('索引', 'Index'))
_MATCH = (
    ('日期', 'Date'), ('地图', 'Map'), ('玩家', 'Player'), ('观测段', 'Samples'),
    ('确认损失', 'Losses'), ('平均观测存活', 'Mean observed life'),
    ('已核击毁', 'Verified kills'), ('已核收益', 'Verified points'),
    ('首次观测', 'First seen'), ('回放', 'Replay'), ('索引', 'Index'))


def _version(record):
    version, fa = record['version'], record['fa_version']
    separate = record['digest'] if not version or fa == '?' else None
    return version, fa, separate


def _label(key):
    version, fa, digest = key
    edition = f'FA {fa}' if fa else text('原版', 'Stock')
    return f'{version or "?"} · {edition}' + (f' · {digest[:8]}' if digest else '')


def _table(headers):
    table = _Table(*(text(*h) for h in headers))
    table.setColumnHidden(len(headers) - 1, True)
    table.setAlternatingRowColors(True)
    return table


class UnitStatsPage(QWidget):
    def __init__(self, center):
        super().__init__()
        self.center = center
        self.groups = defaultdict(list)
        self.eligible = defaultdict(set)
        self.usage = []
        self.entries = []
        layout = QVBoxLayout(self)
        strip = QFrame()
        strip.setProperty('orbit', 'strip')
        bar = QHBoxLayout(strip)
        bar.setContentsMargins(6, 5, 6, 5)
        self.query = QLineEdit(clearButtonEnabled=True)
        bar.addWidget(self.query)
        self.count = QLabel()
        self.count.setProperty('orbit', 'meta')
        self.count.setWordWrap(True)
        bar.addWidget(self.count)
        self.open_button = static_text(QPushButton(autoDefault=False), ('定位首次观测', 'Seek to first sighting'))
        self.open_button.setProperty('orbit', 'primary')
        bar.addWidget(self.open_button)
        layout.addWidget(strip)
        splitter = QSplitter(Qt.Vertical)
        self.summary, self.matches = _table(_SUMMARY), _table(_MATCH)
        self.summary.horizontalHeader().setSortIndicator(3, Qt.DescendingOrder)
        self.matches.horizontalHeader().setSortIndicator(0, Qt.DescendingOrder)
        splitter.addWidget(self.summary)
        splitter.addWidget(self.matches)
        splitter.setStretchFactor(0, 2)
        splitter.setStretchFactor(1, 1)
        layout.addWidget(splitter, 1)
        note = static_text(QLabel(), (
            '出场率按同版本有可识别单位的对局计算。损失率按观测段计算，存活时间从首次采样计至确认损失或末次采样，短暂出场可能漏记。'
            '收益仅累加原版战报中可核实的敌方击毁价格，– 表示缺少可核实记录。双击下表可回到回放。',
            'Use is measured over matches with identifiable units in the same version. Losses are per observed segment. '
            'Life runs from first sample to confirmed loss or last sample. Brief appearances can be missed. '
            'Points sum verified enemy costs in stock reports only. – means no verifiable records. Double-click a match to seek.'))
        note.setWordWrap(True)
        note.setProperty('orbit', 'meta')
        layout.addWidget(note)
        self.query.textChanged.connect(self._show_summary)
        self.summary.itemSelectionChanged.connect(self._show_matches)
        self.matches.itemSelectionChanged.connect(self._enable_seek)
        self.matches.cellDoubleClicked.connect(self._seek)
        self.open_button.clicked.connect(self._seek)
        self.retranslate_ui()

    def set_matches(self, records, player_id):
        self.eligible.clear()
        self.groups.clear()
        for record in records:
            version = _version(record)
            for unit in record['units']['rows']:
                if player_id is not None and unit['player'] != player_id:
                    continue
                self.eligible[version].add(record['digest'])
                self.groups[version, unit['type']].append((record, unit))
        self.usage.clear()
        for (version, uid), entries in self.groups.items():
            played = len({r['digest'] for r, _ in entries})
            eligible = len(self.eligible[version])
            self.usage.append((uid, self._name(uid, version[1]), _label(version), played, eligible,
                               100 * played / eligible, entries))
        self.retranslate_ui()

    def retranslate_ui(self):
        self.query.setPlaceholderText(text('搜索单位 ID、参考名或版本', 'Search by unit ID, local name or version'))
        header_captions(self.summary, _SUMMARY)
        header_captions(self.matches, _MATCH)
        self._show_summary()

    def _name(self, uid, fa):
        dm = getattr(self.center.host, 'dm', None)
        if dm is None or (fa is None and dm.mod_dir is not None) or fa != dm.battle_rules.fa_version:
            return None
        if uid in dm.id_maps.get('Units', {}):
            return str(dm.get_name('Units', uid))
        return None

    def _show_summary(self):
        needle = self.query.text().strip().casefold()
        rows, self.entries = [], []
        for uid, name, title, played, eligible, rate, entries in self.usage:
            if needle and needle not in f'{uid} {name or ""} {title}'.casefold():
                continue
            samples = sum(u['samples'] for _, u in entries)
            losses = sum(u['losses'] for _, u in entries)
            life = sum(u['lifetime_ms'] for _, u in entries)
            credited = [u for _, u in entries if u['gain'] is not None]
            rows.append((uid, name, title, played, eligible, rate, samples, losses,
                         100 * losses / samples, round(life / samples),
                         sum(u['kills'] for u in credited) if credited else None,
                         sum(u['gain'] for u in credited) if credited else None, len(rows)))
            self.entries.append(entries)
        self.count.setText(text('型号与版本组合 {} · 有效对局 {}', '{} unit/version groups · {} eligible matches')
                           .format(len(rows), sum(map(len, self.eligible.values()))))
        with QSignalBlocker(self.summary):
            self.summary.clearSelection()
            self.summary.fill(rows, times=(9,))
            if rows:
                self.summary.selectRow(0)
        self._show_matches()

    def _show_matches(self):
        selected = self.summary.selectionModel().selectedRows()
        self.current = self.entries[self.summary.value(selected[0].row(), len(_SUMMARY) - 1)] if selected else []
        rows = []
        for index, (record, unit) in enumerate(self.current):
            pid = unit['player']
            name = record['players'].get(pid, {}).get('name')
            rows.append((record['date'], record['map'], f'{name} ({pid})' if name else str(pid),
                         unit['samples'], unit['losses'], round(unit['lifetime_ms'] / unit['samples']),
                         unit['kills'], unit['gain'], unit['first_ms'], Path(record['path']).name, index))
        with QSignalBlocker(self.matches):
            self.matches.clearSelection()
            self.matches.fill(rows, times=(5, 8))
            if rows:
                self.matches.selectRow(0)
        self._enable_seek()

    def _enable_seek(self):
        self.open_button.setEnabled(bool(self.matches.selectionModel().selectedRows()))

    def _seek(self):
        selected = self.matches.selectionModel().selectedRows()
        if selected:
            index = self.matches.value(selected[0].row(), len(_MATCH) - 1)
            record, unit = self.current[index]
            self.center.seek_match(record['digest'], unit['first_ms'], unit['net'])
