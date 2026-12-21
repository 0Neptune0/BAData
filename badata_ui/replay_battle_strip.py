"""Recorded losses and objective observations above the full replay scrubber."""
from bisect import bisect_left, bisect_right
from collections import defaultdict
from html import escape

from PySide6.QtCore import QPoint, QRectF, QSignalBlocker, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QPolygon
from PySide6.QtWidgets import (QComboBox, QHBoxLayout, QLabel, QPushButton, QSizePolicy,
                               QToolTip, QVBoxLayout, QWidget)

from badata.i18n.display_formats import replay_time
from badata.i18n.i18n import get_language, tr
from badata.replay.replay_objectives import NEUTRAL_OWNER
from badata_ui.theme import orbit_colors


def _t(zh, en):
    return en if get_language() == 'en' else zh


def _time(ms):
    return replay_time(ms, precision=False)


_SIDES = ('Alpha', 'Bravo', None)
_COLORS = ('#4e9fe9', '#ed675b', '#92989f')


class _Histogram(QWidget):
    selected = Signal(object)
    jump = Signal(object)

    def __init__(self, strip):
        super().__init__(strip)
        self.strip = strip
        self.setFixedHeight(40)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.anchor = None

    def _at(self, x):
        start, end = self.strip.extent
        return self.strip.cell(start + int(x * (end - start) / max(1, self.width())))

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.anchor = self._at(event.position().x())
            self.selected.emit((self.anchor, self.anchor))
            self._preview(event)

    def mouseMoveEvent(self, event):
        if self.anchor is not None and event.buttons() & Qt.LeftButton:
            cell = self._at(event.position().x())
            self.selected.emit((min(cell, self.anchor), max(cell, self.anchor)))
        self._preview(event)

    def _preview(self, event):
        detail = self.strip.describe(self._at(event.position().x()))
        QToolTip.showText(event.globalPosition().toPoint(), '<pre>' + escape(detail) + '</pre>', self)

    def mouseReleaseEvent(self, event):
        self.anchor = None

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.jump.emit(self.strip.bounds(self._at(event.position().x()))[0])

    def keyPressEvent(self, event):
        key = event.key()
        if key in (Qt.Key_Left, Qt.Key_Right):
            offset = -1 if key == Qt.Key_Left else 1
            cell = max(0, min(self.strip.count - 1, self.strip.cell(self.strip.selection[0]) + offset))
            self.selected.emit((cell, cell))
        elif key in (Qt.Key_Return, Qt.Key_Enter):
            self.jump.emit(self.strip.selection[0])
        else:
            super().keyPressEvent(event)

    def paintEvent(self, event):
        strip = self.strip
        painter = QPainter(self)
        start, end = strip.extent
        def x(ms):
            return (ms - start) * self.width() / (end - start)

        colors = orbit_colors()
        highlight = QColor(colors['key'])
        highlight.setAlpha(64)
        a, b = strip.selection
        painter.fillRect(QRectF(x(a), 0, x(b) - x(a), self.height()), highlight)
        for cell, counts in strip.counts.items():
            left, right = map(x, strip.bounds(cell))
            width = right - left
            for i, value in enumerate(counts):
                if value:
                    height = max(2, 28 * value / strip.maximum)
                    painter.fillRect(QRectF(left + i / 3 * width, 39 - height,
                                            max(1, width / 3 - 0.5), height), QColor(_COLORS[i]))
        painter.setPen(Qt.NoPen)
        for cell, records in strip.zones.items():
            center = int(x(sum(strip.bounds(cell)) / 2))
            owner = records[-1][2]
            color = '#d7b354' if owner == NEUTRAL_OWNER else _COLORS[_SIDES.index(strip.sides.get(owner))]
            painter.setBrush(QColor(color))
            painter.drawPolygon(QPolygon([QPoint(center, 0), QPoint(center + 4, 5),
                                          QPoint(center, 10), QPoint(center - 4, 5)]))
        painter.setPen(QPen(QColor(colors['ink']), 1))
        if start <= strip.position <= end:
            cursor = min(self.width() - 1, round(x(strip.position)))
            painter.drawLine(cursor, 0, cursor, self.height())
        if self.hasFocus():
            painter.setBrush(Qt.NoBrush)
            painter.drawRect(self.rect().adjusted(0, 0, -1, -1))
        painter.end()


class BattleStrip(QWidget):
    """One zoomable histogram. A selection is a preview until explicitly played."""
    jump = Signal(object)

    def __init__(self):
        super().__init__()
        self.position = 0
        self.duration = 0
        self.extent = self.selection = (0, 1)
        self.step = self.count = self.maximum = 1
        self.counts = self.zones = {}
        self.chart = _Histogram(self)
        self.chart.selected.connect(self._select)
        self.chart.jump.connect(self.jump)
        self.players = QComboBox()
        self.players.setMaximumWidth(155)
        self.players.currentIndexChanged.connect(self._group)
        self.readout = QLabel()
        self.readout.setProperty('orbit', 'mono')
        self.readout.setTextFormat(Qt.PlainText)
        self.readout.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.zoom = QPushButton(autoDefault=False)
        self.zoom.clicked.connect(self._zoom)
        self.loop = QPushButton(autoDefault=False, checkable=True)
        self.loop.clicked.connect(self._play_loop)
        self.unit = QPushButton(autoDefault=False, checkable=True)
        self.unit.toggled.connect(self._group)
        self.life = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(1)
        tools = QHBoxLayout()
        tools.setSpacing(6)
        tools.addWidget(self.players)
        tools.addWidget(self.unit)
        tools.addWidget(self.readout, 1)
        tools.addWidget(self.zoom)
        tools.addWidget(self.loop)
        layout.addLayout(tools)
        layout.addWidget(self.chart)
        self.hide()
        self.retranslate()

    def retranslate(self):
        self.players.setAccessibleName(_t('按玩家筛选阵亡', 'Filter losses by player'))
        if self.players.count():
            self.players.setItemText(0, _t('全部玩家', 'All players'))
        self.chart.setAccessibleName(_t('阵亡与占点时间轴', 'Losses and objectives'))
        self.unit.setText(_t('选中单位', 'Selected unit'))
        self.unit.setToolTip(_t('仅显示已确认的当前单位生命周期。', 'Limit to the confirmed lifetime of the selected unit.'))
        self.loop.setText(_t('循环', 'Loop'))
        self.loop.setToolTip(_t('播放选段，按 Esc 退出循环。', 'Play the selection repeatedly. Esc exits the loop.'))
        if self.duration:
            self._summary()

    def reset(self, duration, players, can_navigate):
        self.duration = duration
        self.position = 0
        self.extent = (0, max(1, duration))
        self.selection = (0, min(max(30_000, (duration + 239) // 240), self.extent[1]))
        self.loop.setChecked(False)
        self.loop.setEnabled(can_navigate)
        self.names = players
        self.deaths = ()
        self.changes = ()
        self.life = None
        self.unit.setEnabled(False)
        with QSignalBlocker(self.unit):
            self.unit.setChecked(False)
        with QSignalBlocker(self.players):
            self.players.clear()
            self.players.addItem(_t('全部玩家', 'All players'), None)
            for uid, name in players.items():
                self.players.addItem(f'{name} · {uid}', uid)
        self.partial = self.missing = False
        self.records = self.sides = {}
        self.losses = self.zones = self.counts = {}
        self.step = self.count = self.maximum = 1
        self.chart.anchor = None
        self._group()
        self.hide()

    def install(self, index, objectives, layout, sides, records):
        if not self.duration:
            return
        self.records = records
        self.sides = sides
        self.missing = index is None or not index.stream_available
        self.partial = not self.missing and bool(index.truncated or index.invalid_packets or index.stream_error)
        self.deaths = (() if self.missing else tuple(index.rows[i] for i in index.matches('death')))
        ids = {e.player_id for e in self.deaths if e.player_id is not None} - self.names.keys()
        with QSignalBlocker(self.players):
            for uid in sorted(ids):
                if self.players.findData(uid) < 0:
                    self.players.addItem(f'#{uid}', uid)
        labels = {row[0]: row[1] for row in layout}
        # First observation establishes a baseline. Subsequent ownership changes
        # can be checkpoint observations, so don't claim an exact capture time.
        self.changes = sorted((time, str(labels.get(zone) or zone), owner)
                              for zone, times, owners in (objectives._tracks if objectives else ())
                              for time, owner in zip(times[1:], owners[1:]))
        self._group()
        self.setVisible(not self.missing or bool(self.changes))

    def focus_player(self, player_id):
        self.unit.setChecked(False)
        if player_id is not None and self.players.findData(player_id) < 0:
            self.players.addItem(f'#{player_id}', player_id)
        self.players.setCurrentIndex(0 if player_id is None else self.players.findData(player_id))

    def set_lifetime(self, life):
        if self.life != life:
            self.life = life
            self.unit.setEnabled(life is not None)
            if self.unit.isChecked():
                if life is None:
                    self.unit.setChecked(False)
                else:
                    self._group()

    def set_position(self, position):
        if position != self.position:
            self.position = position
            self.chart.update()

    def cell(self, ms):
        start = self.extent[0]
        return min(self.count - 1, max(0, (ms - start) // self.step))

    def bounds(self, cell):
        start = self.extent[0] + cell * self.step
        return start, min(self.extent[1], start + self.step)

    def _group(self):
        if not self.duration:
            return
        start, end = self.extent
        full = self.extent == (0, self.duration)
        # Bound painter work on long recordings, never allocate per elapsed ms.
        self.step = max(30_000 if full else 1000, (end - start + 239) // 240)
        self.count = (end - start + self.step - 1) // self.step
        self.counts = defaultdict(lambda: [0, 0, 0])
        self.losses = defaultdict(list)
        self.zones = defaultdict(list)
        self.maximum = 1
        self.death_times = ([], [], [])
        player = self.players.currentData()
        unit = self.unit.isChecked()
        self.players.setEnabled(not unit)
        for row in self.deaths:
            if not (start <= row.time_ms < end or row.time_ms == end == self.duration):
                continue
            if unit and (row.entity_id, row.birth_ms) != self.life:
                continue
            if not unit and player is not None and row.player_id != player:
                continue
            cell = self.cell(row.time_ms)
            self.losses[cell].append(row)
            side = _SIDES.index(row.faction)
            self.death_times[side].append(row.time_ms)
            self.counts[cell][side] += 1
            self.maximum = max(self.maximum, self.counts[cell][side])
        if not unit and player is None:
            for change in self.changes:
                if start <= change[0] < end or change[0] == end == self.duration:
                    self.zones[self.cell(change[0])].append(change)
        self._summary()

    def _summary(self):
        a, b = self.selection
        full = self.extent == (0, self.duration)
        self.zoom.setText(_t('放大选段', 'Zoom') if full else _t('全场', 'Full'))
        self.zoom.setEnabled(not full or self.selection != self.extent)
        note = (_t('无阵亡索引', 'Loss data unavailable') if self.missing else
                _t('阵亡 · 部分记录', 'Partial losses') if self.partial else _t('阵亡', 'Losses'))
        upper = bisect_right if b == self.duration else bisect_left
        counts = [upper(times, b) - bisect_left(times, a) for times in self.death_times]
        values = '' if self.missing else _t('蓝 {}　红 {}　未知 {}', 'Blue {}  Red {}  Unknown {}').format(*counts)
        text = f'{_time(a)}–{_time(b)}　{note}　{values}'
        help_text = _t('左蓝、中红、右灰为未知阵营，◆ 为占点归属变化。拖选区间，双击跳转。',
                       'Left blue, middle red, right grey for unknown. ◆ Ownership change. Drag a range, double-click to seek.')
        self.readout.setText(text)
        self.readout.setToolTip(text + '\n' + help_text)
        self.chart.setAccessibleDescription(text + ' ' + help_text)
        self.chart.update()

    def _select(self, cells):
        self.loop.setChecked(False)
        self.selection = (self.bounds(cells[0])[0], self.bounds(cells[1])[1])
        self._summary()

    def _zoom(self):
        self.extent = self.selection if self.extent == (0, self.duration) else (0, self.duration)
        self._group()

    def _play_loop(self, enabled):
        if enabled:
            self.jump.emit(self.selection[0])

    def describe(self, cell):
        start, end = self.bounds(cell)
        lines = [f'{_time(start)} – {_time(end)}']
        if self.missing:
            lines.append(_t('无阵亡索引', 'Loss data unavailable'))
        else:
            lines.append(_t('阵亡记录　蓝 {}　红 {}　未知 {}', 'Losses   Blue {}   Red {}   Unknown {}').format(
                *self.counts.get(cell, (0, 0, 0))))
            if self.partial:
                lines.append(_t('事件索引不完整', 'Partial event index'))
        losses = self.losses.get(cell, ())
        for row in losses[:8]:
            record = self.records.get(row.unit_id, {})
            name = record.get('HUDName') or record.get('Name') or ''
            player = self.names.get(row.player_id) or (f'#{row.player_id}' if row.player_id else tr('未知玩家'))
            lines.append(f'{_time(row.time_ms)}  {str(player)[:30]} · {str(name)[:40]} #{row.entity_id}')
        if len(losses) > 8:
            lines.append(_t('另有 {} 条阵亡记录', '{} more losses').format(len(losses) - 8))
        zones = self.zones.get(cell, ())
        for time, label, owner in zones[:5]:
            side = tr('中立') if owner == NEUTRAL_OWNER else self.sides.get(owner, f'#{owner}')
            lines.append(f'◆ {_time(time)}  {label} → {side}')
        if len(zones) > 5:
            lines.append(_t('另有 {} 条占点记录', '{} more objective records').format(len(zones) - 5))
        lines.append(_t('拖选区间 · 双击跳转', 'Drag to select · Double-click to seek'))
        return '\n'.join(lines)
