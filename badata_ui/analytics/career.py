"""A shared report reader, current library filters and player selection for career views."""
from collections import Counter, defaultdict
from pathlib import Path

from PySide6.QtCore import QObject, QPointF, QThreadPool, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (QFrame, QGridLayout, QHBoxLayout, QLabel, QProgressBar, QPushButton,
                               QSizePolicy, QTabWidget, QVBoxLayout, QWidget)

from badata.analytics.career import metrics, read_record
from badata.i18n.i18n import get_language
from badata_ui.common.static_copy import static_text
from badata_ui.common.tasks import BackgroundTask, TaskSlot
from badata_ui.theme import orbit_colors
from .heatmap import HeatmapPage
from .match import _Table, _combo, _t
from .unit_stats import UnitStatsPage


class _Events(QObject):
    progress = Signal(int)
    ready = Signal(object, object)


class _Reports(BackgroundTask):
    def __init__(self, rows, store):
        super().__init__(_Events())
        self.rows = rows
        self.store = store

    def run(self):
        records, errors = {}, []
        try:
            for row in self.rows:
                if self.cancel.is_set():
                    return
                try:
                    records[row['digest']] = read_record(row, self.store, self.cancel.is_set)
                except Exception as exc:
                    errors.append(f"{Path(row['path']).name}   {exc}")
                self.events.progress.emit(len(records) + len(errors))
        finally:
            self.events.ready.emit(records, errors)


def _duration(value):
    return f'{value // 60000}:{value // 1000 % 60:02d}' if value is not None else '—'


def _rate(stats):
    return f"{stats['rate']:.1%} ({stats['wins']}/{stats['decisions']})" if stats['decisions'] else '—'


def _ratio(stats):
    if not stats['pairs']:
        return '—'
    value = f"{stats['ratio']:.2f}" if stats['lost'] else '—'
    return f"{value} ({stats['destroyed']}/{stats['lost']})"


def _version(row):
    client, version = row['version'] or '?', row['fa_version']
    return f'{client} · FA {version}' if version else client


def _country(dm, uid, fa):
    if uid is None:
        return '—'
    record = None
    if dm is not None:
        if fa is None:
            record = next((r for r in dm.base_tables.get('Countries', ()) if r['Id'] == uid), None)
        elif fa != '?' and dm.battle_rules.fa_version == fa:
            record = dm.id_maps.get('Countries', {}).get(uid)
    name = (record or {}).get('Name')
    return f'{name} (#{uid})' if name else f'#{uid}'


class _Trend(QWidget):
    def __init__(self, key):
        super().__init__()
        self.key = key
        self.values = []
        self.setMinimumHeight(108)

    def show_series(self, samples):
        self.values = [sample[self.key] for sample in samples]
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        rate = self.key == 'rate'
        colors = orbit_colors()
        color = QColor(colors['ochre' if rate else 'key'])
        painter.fillRect(self.rect(), QColor(colors['sheet']))
        painter.setPen(QColor(colors['soft']))
        painter.drawText(8, 19, _t('近 5 场滚动', 'Rolling 5 matches'))
        active = [v for v in self.values if v is not None]
        if not active:
            painter.drawText(self.rect(), Qt.AlignCenter, _t('无有效数据', 'No valid samples'))
            return
        top = 1.0 if rate else max(1.0, max(active))
        bottom = self.height() - 18
        painter.drawText(5, 38, '100%' if rate else f'{top:.2g}')
        painter.drawText(5, bottom, '0')
        painter.drawText(52, self.height() - 3, _t('较早', 'Older'))
        painter.drawText(max(80, self.width() - 66), self.height() - 3, _t('较近', 'Newer'))
        painter.setPen(QColor(colors['line']))
        painter.drawLine(52, 33, self.width() - 12, 33)
        painter.drawLine(52, (bottom + 33) // 2, self.width() - 12, (bottom + 33) // 2)
        painter.drawLine(52, bottom, self.width() - 12, bottom)
        painter.setPen(QPen(color, 2))
        previous = None
        for i, value in enumerate(self.values):
            if value is None:
                previous = None
                continue
            point = QPointF(52 + i * (self.width() - 64) / max(1, len(self.values) - 1),
                            bottom - value * (bottom - 33) / top)
            if previous is not None:
                painter.drawLine(previous, point)
            if len(self.values) <= 100 or previous is None:
                painter.drawEllipse(point, 2, 2)
            previous = point


def _label():
    label = QLabel()
    label.setTextFormat(Qt.PlainText)
    label.setWordWrap(True)
    return label


class _Personal(QWidget):
    def __init__(self, center):
        super().__init__()
        self.center = center
        layout = QVBoxLayout(self)
        self.summary = _label()
        self.summary.setProperty('orbit', 'key')
        layout.addWidget(self.summary)
        charts = QHBoxLayout()
        self.trends = QTabWidget()
        self.rate, self.ratio = _Trend('rate'), _Trend('ratio')
        self.trends.addTab(self.rate, '')
        self.trends.addTab(self.ratio, '')
        charts.addWidget(self.trends, 1)
        usage = QFrame()
        usage.setProperty('orbit', 'panel')
        chart = QGridLayout(usage)
        chart.setVerticalSpacing(4)
        heading = static_text(QLabel(), ('单位出场率', 'Unit use'))
        heading.setProperty('orbit', 'heading')
        chart.addWidget(heading, 0, 0, 1, 2)
        self.unit_button = static_text(QPushButton(autoDefault=False), ('单位实战', 'Unit stats'))
        self.heat_button = static_text(QPushButton(autoDefault=False), ('查看热点', 'Heatmap'))
        self.heat_button.setProperty('orbit', 'primary')
        chart.addWidget(self.unit_button, 0, 2)
        chart.addWidget(self.heat_button, 0, 3)
        self.empty = static_text(_label(), ('没有可识别的单位记录。', 'No identifiable unit records.'))
        self.empty.setProperty('orbit', 'meta')
        chart.addWidget(self.empty, 1, 0, 1, 4)
        self.bars = []
        for i in range(1, 5):
            name, count, meter = QLabel(), QLabel(), QProgressBar()
            name.setTextFormat(Qt.PlainText)
            name.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            count.setProperty('orbit', 'mono')
            meter.setRange(0, 1000)
            meter.setFixedHeight(10)
            meter.setTextVisible(False)
            chart.addWidget(name, i, 0, 1, 2)
            chart.addWidget(meter, i, 2)
            chart.addWidget(count, i, 3, Qt.AlignRight)
            self.bars.append((name, meter, count))
        chart.setColumnStretch(0, 2)
        chart.setColumnStretch(2, 1)
        charts.addWidget(usage, 1)
        layout.addLayout(charts, 2)
        self.tabs = QTabWidget()
        self.maps, self.factions, self.matches = _Table(), _Table(), _Table()
        for table in (self.maps, self.factions, self.matches):
            self.tabs.addTab(table, '')
        self.matches.horizontalHeader().setSortIndicator(0, Qt.DescendingOrder)
        self.matches.cellDoubleClicked.connect(self._jump)
        self.replay_button = static_text(QPushButton(autoDefault=False), ('回看所选对局', 'Replay match'))
        self.tabs.setCornerWidget(self.replay_button)
        self.matches.itemSelectionChanged.connect(self._sync_replay)
        self.tabs.currentChanged.connect(self._sync_replay)
        self.replay_button.clicked.connect(lambda: self._jump(self.matches.currentRow(), 0))
        self._sync_replay()
        layout.addWidget(self.tabs, 3)

    def _sync_replay(self):
        self.replay_button.setVisible(self.tabs.currentWidget() is self.matches)
        self.replay_button.setEnabled(bool(self.matches.selectionModel().selectedRows()))

    def show_usage(self, usage):
        self.empty.setVisible(not usage)
        top = sorted(usage, key=lambda r: (r[5], r[3]), reverse=True)[:len(self.bars)]
        for index, (name, meter, count) in enumerate(self.bars):
            for widget in (name, meter, count):
                widget.setVisible(index < len(top))
            if index >= len(top):
                continue
            uid, local, version, played, eligible, rate, _ = top[index]
            name.setText(f'{local or f"#{uid}"} · {version}')
            meter.setValue(round(10 * rate))
            count.setText(f'{played}/{eligible} · {rate:.1f}%')
            tip = f'#{uid}  {local or ""} · {version}\n' + _t('出场局 / 同版本有效局', 'Played / eligible in this version')
            for widget in (name, meter, count):
                widget.setToolTip(tip)

    def _jump(self, row, column):
        self.center.seek_match(self.matches.value(row, 6), 0)

    @staticmethod
    def _fill(table, headers, rows):
        table.setColumnCount(len(headers))
        table.setHorizontalHeaderLabels(headers)
        table.fill(rows)

    def set_matches(self, records, player):
        self.trends.setTabText(0, _t('胜率', 'Win rate'))
        self.trends.setTabText(1, _t('击毁 / 损失', 'Destructions / losses'))
        for i, label in enumerate((_t('地图', 'Maps'), _t('阵营', 'Factions'), _t('对局 · 双击回看', 'Matches · Double-click to open'))):
            self.tabs.setTabText(i, label)
        if player is None:
            records = []
        stats = metrics(records, player)
        self.summary.setText('    ·    '.join((
            _t('对局', 'Matches') + f" {stats['n']}",
            _t('胜率', 'Win rate') + ' ' + _rate(stats),
            _t('击毁 / 损失', 'Destructions / losses') + f" {_ratio(stats)}   n={stats['pairs']}",
            _t('平均时长', 'Mean duration') + f" {_duration(stats['duration'])}   n={stats['durations']}",
        )) if player is not None else _t('请选择玩家以查看个人战绩。', 'Choose a player to see their record.'))
        dated = [r for r in reversed(records) if r['date']]
        series = [metrics(dated[max(0, i - 4):i + 1], player) for i in range(len(dated))]
        for chart in (self.rate, self.ratio):
            chart.show_series(series)
        maps, countries = defaultdict(list), defaultdict(list)
        matches = []
        for row in records:
            p = row['players'][player]
            country = _country(getattr(self.center.host, 'dm', None), p['country'], row['fa_version'])
            outcome = '—' if p['won'] is None else _t('胜', 'Win') if p['won'] else _t('负', 'Loss')
            maps[row['map'] or '—'].append(row)
            countries[country].append(row)
            matches.append(((row['date'] or '').replace('T', ' ')[:19], row['map'] or '—', country, outcome,
                            _ratio(metrics([row], player)), _duration(row['duration_ms']), row['digest'], _version(row)))
        for table, label, groups in ((self.maps, _t('地图', 'Map'), maps),
                                     (self.factions, _t('阵营', 'Faction'), countries)):
            rows = []
            for name, group in groups.items():
                info = metrics(group, player)
                rows.append((name, info['n'], _rate(info), _ratio(info), info['pairs'],
                             _duration(info['duration']), info['durations']))
            self._fill(table, [label, _t('场次', 'Matches'), _t('胜率', 'Win rate'), _t('击毁 / 损失', 'D / L'),
                               _t('交换样本', 'D / L n'), _t('平均时长', 'Mean duration'), _t('时长样本', 'Duration n')], rows)
        self._fill(self.matches, [_t('日期', 'Date'), _t('地图', 'Map'), _t('阵营', 'Faction'), _t('结果', 'Result'),
                                  _t('击毁 / 损失', 'D / L'), _t('时长', 'Duration'), 'SHA-256', _t('版本', 'Version')], matches)
        self.matches.setColumnHidden(6, True)
        if matches:
            self.matches.selectRow(0)
        self._sync_replay()


class CareerPage(QWidget):
    def __init__(self, center):
        super().__init__()
        self.center = center
        self.jobs = TaskSlot(self)
        self.cache = {}
        self._key = None
        self.errors = []
        self.records = []
        self.current_records = []
        self.player, self.version, self.limit = _combo(), _combo(), _combo()
        self.limit.addItems(['10', '30', '100', ''])
        self.limit.setCurrentIndex(1)
        layout = QVBoxLayout(self)
        strip = QFrame()
        strip.setProperty('orbit', 'strip')
        row = QHBoxLayout(strip)
        row.setContentsMargins(6, 5, 6, 5)
        layout.addWidget(strip)
        self.labels = [_label() for _ in range(3)]
        for label, combo in zip(self.labels, (self.player, self.version, self.limit)):
            label.setProperty('orbit', 'meta')
            row.addWidget(label)
            row.addWidget(combo, 1)
            combo.currentIndexChanged.connect(self._display)
        self.retry, self.stop = QPushButton(), QPushButton()
        self.retry.clicked.connect(lambda: self.refresh(force=True))
        self.stop.clicked.connect(self._cancel)
        row.addWidget(self.retry)
        row.addWidget(self.stop)
        self.status = _label()
        self.status.setProperty('orbit', 'meta')
        layout.addWidget(self.status)
        self.tabs = QTabWidget()
        self.personal = _Personal(center)
        self.units = UnitStatsPage(center)
        self.heatmap = HeatmapPage(center)
        self.tabs.addTab(self.personal, '')
        self.tabs.addTab(self.units, '')
        self.tabs.addTab(self.heatmap, '')
        self.personal.unit_button.clicked.connect(lambda: self.tabs.setCurrentWidget(self.units))
        self.personal.heat_button.clicked.connect(lambda: self.tabs.setCurrentWidget(self.heatmap))
        layout.addWidget(self.tabs, 1)
        self._translate()

    def _translate(self):
        for label, name, combo in zip(self.labels, (_t('玩家', 'Player'), _t('版本', 'Version'), _t('最近', 'Last')),
                                      (self.player, self.version, self.limit)):
            label.setText(name)
            combo.setAccessibleName(name)
        self.limit.setItemText(3, _t('全部', 'All'))
        self.retry.setText(_t('重新读取', 'Reload'))
        self.stop.setText(_t('停止', 'Stop'))
        self.tabs.setTabText(0, _t('个人战绩', 'Personal record'))
        self.tabs.setTabText(1, _t('单位实战', 'Unit performance'))
        self.tabs.setTabText(2, _t('热力图', 'Heatmap'))

    def dispose(self):
        self.jobs.dispose()
        self.heatmap.jobs.dispose()

    def source_changed(self):
        # The reports and grid contain no catalogue names.
        self.personal.set_matches(self.current_records, self.player.currentData())
        self.units.set_matches(self.current_records, self.player.currentData())
        self.personal.show_usage(self.units.usage)

    def _cancel(self):
        self.jobs.cancel()
        self._key = None
        self.stop.setEnabled(False)
        self.status.setText(_t('读取已停止。', 'Reading stopped.'))

    def invalidate(self):
        self._cancel()
        self.heatmap.jobs.cancel()
        self.cache.clear()

    def refresh(self, *, force=False):
        rows = [self.center._rows[d] for d in self.center._matches]
        key = (get_language(), frozenset((r['digest'], r['path']) for r in rows))
        if self._key == key and not force:
            return
        self._translate()
        self.jobs.cancel()
        self._key = key
        self.cache = {d: rec for d, rec in self.cache.items()
                      if not force and d in self.center._rows and rec['path'] == self.center._rows[d]['path']}
        missing = [r for r in rows if r['digest'] not in self.cache]
        self.status.setToolTip('')
        self.stop.setEnabled(bool(missing))
        if not missing:
            self._publish([])
            return
        self.records = []
        self.tabs.setEnabled(False)
        self._display()
        job = _Reports(missing, self.center.store)
        self.jobs.submit(job, QThreadPool.globalInstance(),
                         [(job.events.ready, self._ready), (job.events.progress, self._progress)])
        self._progress_label(0)

    def _progress_label(self, count):
        self.status.setText(_t('读取本地战报', 'Reading local reports') + f'   {count} / {len(self.jobs.current.rows)}')

    def _progress(self, count):
        if self.jobs.accepts(self.sender()):
            self._progress_label(count)

    def _ready(self, records, errors):
        if self.jobs.finish(self.sender()) is None:
            return
        self.cache.update(records)
        self._publish(errors)

    def _publish(self, errors):
        self.stop.setEnabled(False)
        self.tabs.setEnabled(True)
        self.errors = errors
        rows = [self.cache[d] for d in self.center._matches if d in self.cache]
        self.records = sorted(rows, key=lambda r: r['date'] or '', reverse=True)
        self.status.setToolTip('\n'.join(errors[:25]))
        self.player.blockSignals(True)
        self.version.blockSignals(True)
        old_player, previous = self.player.currentData(), self.version.currentText()
        first_load = self.player.count() <= 1
        self.player.clear()
        self.version.clear()
        names, counts = {}, Counter()
        for row in self.records:
            for uid, person in row['players'].items():
                counts[uid] += 1
                if person['name']:
                    names.setdefault(uid, person['name'])
        self.player.addItem(_t('全员', 'All players'))
        for uid, n in counts.most_common():
            self.player.addItem(f'{names.get(uid, "")} #{uid} ({n})', uid)
        if old_player in counts:
            self.player.setCurrentIndex(self.player.findData(old_player))
        elif counts and first_load:
            self.player.setCurrentIndex(1)
        self.version.addItem(_t('所有版本', 'All versions'))
        self.version.addItems(sorted({_version(r) for r in self.records}))
        self.version.setCurrentIndex(max(0, self.version.findText(previous)))
        self.player.blockSignals(False)
        self.version.blockSignals(False)
        self._display()

    def _display(self, *_):
        player = self.player.currentData()
        records = [r for r in self.records if (player is None or player in r['players'])
                   and (not self.version.currentIndex() or _version(r) == self.version.currentText())]
        if self.limit.currentIndex() in (0, 1, 2):
            records = [r for r in records if r['date']][:int(self.limit.currentText())]
        self.current_records = records
        self.source_changed()
        self.heatmap.set_matches(records, player)
        if self.tabs.isEnabled():
            self.status.setText(_t('资料库筛选结果', 'Filtered library') + f' {len(self.center._matches)}   ·   ' +
                                _t('纳入', 'Included') + f' {len(records)}   ·   ' + _t('读取失败', 'Failed') +
                                f' {len(self.errors)}   ·   ' +
                                _t('最近场次仅统计有日期的战报。未知结果不计胜率，零损失时不计算比值。',
                                   'Recent matches require dates. Unknown results and zero-loss ratios are omitted.'))
