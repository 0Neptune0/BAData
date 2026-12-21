"""Single replay analysis, in replay time and native X/Z coordinates."""

from collections import Counter, defaultdict
from math import hypot

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QDoubleSpinBox, QGraphicsScene, QGraphicsView,
    QFrame, QHBoxLayout, QLabel, QTableWidget, QTableWidgetItem, QTabWidget, QToolTip,
    QApplication, QCheckBox, QPushButton, QSpinBox, QVBoxLayout, QWidget,
)

from badata.i18n.i18n import get_language
from badata_ui.common.static_copy import static_text
from badata_ui.theme import orbit_colors


def _t(zh, en):
    return en if get_language() == 'en' else zh


def _clock(ms):
    if ms is None:
        return '–'
    return f'{int(ms // 60000):02}:{ms % 60000 / 1000:06.3f}'


def _text(value):
    if value is None:
        return '–'
    return f'{value:.2f}' if isinstance(value, float) else str(value)


def _total(values):
    values = list(values)
    return sum(values) if values and None not in values else None


BLUE, RED, OTHER = '#318ce7', '#e15759', '#999999'


def _color(side):
    return {'Alpha': BLUE, 'Bravo': RED}.get(side, OTHER)


def _combo(*labels):
    box = QComboBox()
    box.addItems(labels)
    box.setMinimumContentsLength(6)
    box.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    return box


class _Item(QTableWidgetItem):
    def __lt__(self, other):
        a, b = self.data(Qt.UserRole), other.data(Qt.UserRole)
        if a is None or b is None:
            return b is None and a is not None
        return a < b


class _Table(QTableWidget):
    def __init__(self, *headers):
        super().__init__(0, len(headers))
        self.setHorizontalHeaderLabels(headers)
        self.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.setSelectionMode(QAbstractItemView.SingleSelection)
        self.setAlternatingRowColors(True)
        self.verticalHeader().hide()
        self.verticalHeader().setDefaultSectionSize(24)
        self.horizontalHeader().setStretchLastSection(True)
        self.horizontalHeader().setSortIndicator(0, Qt.AscendingOrder)

    def fill(self, rows, times=()):
        self.setSortingEnabled(False)
        self.clearContents()
        self.setRowCount(len(rows))
        for i, row in enumerate(rows):
            for j, value in enumerate(row):
                item = _Item(_clock(value) if j in times else _text(value))
                item.setData(Qt.UserRole, value)
                self.setItem(i, j, item)
        self.setSortingEnabled(True)
        self.resizeColumnsToContents()

    def value(self, row, col):
        return self.item(row, col).data(Qt.UserRole)


class _Plot(QWidget):
    def __init__(self, page):
        super().__init__()
        self.page = page
        self.setMinimumSize(200, 105)
        self.setMouseTracking(True)
        self.setCursor(Qt.CrossCursor)
        self.series = []
        self.unit = None
        self.start = self.end = 0

    def display(self, series, start, end, unit=None):
        self.series, self.start, self.end, self.unit = series, start, end, unit
        values = [v for _, _, samples in series for _, v in samples if v is not None]
        self.scale = (min(0, min(values)), max(values)) if values else None
        self.update()

    def _time(self, event):
        ratio = (event.position().x() - 62) / (self.width() - 76)
        return round(self.start + max(0, min(1, ratio)) * (self.end - self.start))

    def mousePressEvent(self, event):
        if (event.button() == Qt.LeftButton and self.series and self.scale
                and 62 <= event.position().x() <= self.width() - 14
                and 24 <= event.position().y() <= self.height() - 28):
            ms = self._time(event)
            uid = (self.unit['id'] if self.unit and self.unit['first_ms'] <= ms <= self.unit['last_ms']
                   else None)
            self.page.center.seek(ms, uid)

    def mouseMoveEvent(self, event):
        ms = self._time(event)
        lines = [_clock(ms) + _t(' · 点击定位回放', ' · Click to seek')]
        for name, _, samples in self.series:
            if samples:
                t, v = min(samples, key=lambda sample: abs(sample[0] - ms))
                lines.append(f'{name}: {_text(v)} · {_clock(t)}')
        QToolTip.showText(event.globalPosition().toPoint(), '\n'.join(lines), self)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        colors = orbit_colors()
        p.fillRect(self.rect(), QColor(colors['sheet']))
        ink = QColor(colors['ink'])
        p.setPen(ink)
        if not self.series or not self.scale:
            p.drawText(self.rect(), Qt.AlignCenter, _t('无可用采样', 'No samples'))
            return
        lo, hi = self.scale
        w, h = self.width() - 76, self.height() - 52

        def x(t):
            return 62 + w * (t - self.start) / max(1, self.end - self.start)

        p.drawText(2, 30, f'{hi:.4g}')
        p.drawText(2, h + 24, f'{lo:.4g}')
        p.drawText(4, self.height() - 4, _clock(self.start))
        end = _clock(self.end)
        p.drawText(self.width() - p.fontMetrics().horizontalAdvance(end) - 4, self.height() - 4, end)
        p.setPen(QColor(colors['line']))
        p.drawRect(62, 24, w, h)
        for i, (name, color, samples) in enumerate(self.series):
            p.setPen(QPen(QColor(color), 2))
            p.drawText(62 + i * (w // len(self.series)), 16, name)
            prev = None
            for t, v in samples:
                if v is None:
                    prev = None
                    continue
                point = QPointF(x(t), 24 + h * (hi - v) / (hi - lo or 1))
                if prev is None:
                    p.drawEllipse(point, 2, 2)
                else:
                    p.drawLine(prev, point)
                prev = point
        if self.start <= self.page.now <= self.end:
            p.setPen(QPen(ink, 1, Qt.DashLine))
            px = round(x(self.page.now))
            p.drawLine(px, 24, px, 24 + h)


class _Map(QGraphicsView):
    def __init__(self, page):
        super().__init__()
        self.setScene(QGraphicsScene(self))
        self.page = page
        self.setDragMode(QGraphicsView.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)
        self.setRenderHint(QPainter.Antialiasing)
        self.zoom = 0
        self._press = None

    def fit(self):
        self.zoom = 0
        self.fitInView(self.sceneRect(), Qt.KeepAspectRatio)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not self.zoom:
            self.fit()

    def wheelEvent(self, event):
        step = 1 if event.angleDelta().y() > 0 else -1
        if 0 <= self.zoom + step <= 14:
            self.zoom += step
            self.scale(1.25 ** step, 1.25 ** step)
            if not self.zoom:
                self.fit()
        event.accept()

    def mousePressEvent(self, event):
        self._press = event.position().toPoint() if event.button() == Qt.LeftButton else None
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        press, self._press = self._press, None
        super().mouseReleaseEvent(event)
        point = event.position().toPoint()
        if (press is not None and event.button() == Qt.LeftButton
                and (point - press).manhattanLength() < QApplication.startDragDistance()):
            item = self.itemAt(point)
            if item and item.data(0) is not None:
                self.page.center.seek(item.data(0), item.data(1), position=(item.data(2), item.data(3)))

    def mouseDoubleClickEvent(self, event):
        self._press = None
        item = self.itemAt(event.position().toPoint())
        if event.button() == Qt.LeftButton and (not item or item.data(0) is None):
            self.fit()

    def draw_layer(self, bounds, tracks, events, mode):
        scene = self.scene()
        scene.clear()
        pad = bounds.width() / 24
        self.setSceneRect(bounds.adjusted(-pad, -pad, pad, pad))
        if not self.zoom:
            self.fit()
        divisions = self.page.resolution.value()
        size = max(bounds.width(), bounds.height()) / divisions
        opacity = self.page.opacity.value() / 100
        if mode == 5:
            a, b = self.page._window()
            c, d = sorted(round(s.value()*1000) for s in (self.page.compare_start, self.page.compare_end))
        cells = defaultdict(lambda: [0, 0, 0, None])

        def mark(item, ms, uid, x, z, text):
            item.setOpacity(opacity)
            item.setToolTip(f'{_clock(ms)} · {text}' + _t(' · 点击定位此采样', ' · Click to locate sample'))
            item.setData(0, ms)
            item.setData(1, uid)
            item.setData(2, x)
            item.setData(3, z)

        for unit, points in tracks:
            color = _color(unit.get('side'))
            uid = unit.get('id')
            prev = None
            for ms, x, z in points:
                if x is None or z is None:
                    prev = None
                    continue
                pos = QPointF(x, -z)
                if mode == 2:
                    pen = QPen(QColor(color), size / 7)
                    if prev is not None:
                        item = scene.addLine(prev[1].x(), prev[1].y(), x, -z, pen)
                    else:
                        item = scene.addEllipse(x-size/5, -z-size/5, size*0.4, size*0.4, pen)
                    mark(item, ms, uid, x, z, f'#{_text(uid)} {_text(unit.get("name"))}')
                elif mode != 3:
                    key = (min(divisions-1, int((x - bounds.left()) / size)),
                           min(divisions-1, int((-z - bounds.top()) / size)))
                    weight = 1
                    if mode == 1:
                        weight = (ms - prev[0]) / 1000 if prev and prev[2] == key else 0
                    elif mode == 5:
                        weight = a <= ms <= b or c <= ms <= d
                    if weight and (mode != 4 or color != OTHER):
                        cell = cells[key]
                        if mode == 5:
                            cell[0] += int(a <= ms <= b)
                            cell[1] += int(c <= ms <= d)
                        else:
                            cell[(BLUE, RED, OTHER).index(color)] += weight
                        if cell[3] is None or ms > cell[3][0]:
                            cell[3] = (ms, uid, x, z)
                    prev = (ms, pos, key)
                    continue
                prev = (ms, pos)
        for event in events:
            x, z = event.get('x'), event.get('z')
            if x is not None and z is not None:
                item = scene.addEllipse(x-size/3, -z-size/3, size*2/3, size*2/3,
                                        QPen(Qt.NoPen), QColor('#da982d'))
                mark(item, event['ms'], event.get('unit'), x, z, _text(event.get('label')))

        def magnitude(cell):
            return abs(cell[0] - cell[1]) if mode in (4, 5) else sum(cell[:3])

        peak = max(map(magnitude, cells.values()), default=0) or 1
        for (i, j), cell in cells.items():
            left, right, unknown, (ms, uid, x, z) = cell
            delta = left - right
            if mode in (4, 5):
                positive, negative = (BLUE, RED) if mode == 4 else ('#1fa48a', '#da982d')
                color = QColor(positive if delta > 0 else negative if delta < 0 else OTHER)
                detail = f'{delta:+g}'
            else:
                color = QColor('#1fa48a')
                detail = f'{left+right+unknown:g}' + (' s' if mode == 1 else '')
            color.setAlpha(45 + int(210 * (magnitude(cell) / peak) ** 0.5))
            item = scene.addRect(bounds.left()+i*size, bounds.top()+j*size, size, size,
                                 QPen(Qt.NoPen), color)
            if mode == 5:
                detail += f' · A {left} / B {right}'
            else:
                detail += f' · Alpha {left:g} / Bravo {right:g}'
                if unknown:
                    detail += f' / {_t("未知", "Unknown")} {unknown:g}'
            mark(item, ms, uid, x, z, detail)
        if not scene.items():
            label = scene.addSimpleText(_t('无可用坐标或采样', 'No matching spatial samples'))
            label.setBrush(self.palette().text())
            label.setFlag(label.GraphicsItemFlag.ItemIgnoresTransformations)
            label.setPos(bounds.center().x()-bounds.width()/5, bounds.center().y())
        elif self.page.grid.isChecked():
            pen = QPen(self.palette().mid().color(), 0)
            for i in range(divisions + 1):
                x, y = bounds.left()+i*size, bounds.top()+i*size
                scene.addLine(x, bounds.top(), x, bounds.bottom(), pen).setZValue(-1)
                scene.addLine(bounds.left(), y, bounds.right(), y, pen).setZValue(-1)


class MatchPage(QWidget):
    def __init__(self, center):
        super().__init__()
        self.center = center
        self.now = 0
        self.dirty = True
        self.timer = QTimer(self)
        self.timer.setInterval(500)
        self.timer.timeout.connect(self._tick)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(4)
        strip = QFrame()
        strip.setProperty('orbit', 'strip')
        controls = QHBoxLayout(strip)
        controls.setContentsMargins(6, 5, 6, 5)
        layout.addWidget(strip)
        self.scope = _combo(_t('整场', 'Match'), _t('截至当前', 'To now'), _t('区间', 'Range'))
        controls.addWidget(self.scope)
        self.player = _combo()
        self.player.setAccessibleName(_t('筛选玩家', 'Filter by player'))
        self.player.setMinimumContentsLength(14)
        controls.addWidget(self.player)
        self.start, self.end = QDoubleSpinBox(), QDoubleSpinBox()
        for spin in (self.start, self.end):
            spin.setDecimals(3)
            spin.setSuffix(' s')
            spin.setKeyboardTracking(False)
            controls.addWidget(spin)
        self.status = QLabel()
        self.status.setProperty('orbit', 'mono')
        self.status.setWordWrap(True)
        controls.addWidget(self.status, 1)
        self.open_replay = static_text(QPushButton(autoDefault=False), ('返回回放', 'Open replay'))
        self.open_replay.setProperty('orbit', 'primary')
        self.open_replay.clicked.connect(lambda: self.center.seek(self.now))
        controls.addWidget(self.open_replay)
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs)

        def tab(title, *widgets):
            panel = QWidget()
            column = QVBoxLayout(panel)
            column.setContentsMargins(3, 3, 3, 3)
            for widget in widgets:
                if isinstance(widget, QHBoxLayout):
                    column.addLayout(widget)
                else:
                    column.addWidget(widget)
            self.tabs.addTab(panel, title)

        self.power, self.score = _Plot(self), _Plot(self)
        self.peaks = QLabel()
        self.peaks.setProperty('orbit', 'key')
        self.peaks.setWordWrap(True)
        overview = QHBoxLayout()
        overview.addWidget(self.peaks, 1)
        for index, label in ((5, ('复盘事件', 'Events')), (4, ('本场地图', 'Match map'))):
            action = static_text(QPushButton(autoDefault=False), label)
            action.clicked.connect(lambda checked=False, page=index: self.tabs.setCurrentIndex(page))
            overview.addWidget(action)
        tab(_t('总览', 'Overview'), self.power, self.score, overview)
        player, side = _t('玩家', 'Player'), _t('阵营', 'Side')
        distance, cost = _t('距离', 'Distance'), _t('战报费用', 'Report cost')
        self.players = _Table(player, side, _t('采样单位', 'Sampled units'), _t('采样单位费用', 'Sampled cost'), distance,
                              _t('已记录损失', 'Recorded losses'), _t('损失费用', 'Lost cost'),
                              _t('赛后得分', 'Final points'), _t('赛后损失', 'Final losses'))
        tab(_t('玩家对比', 'Players'),
            QLabel(_t('点击玩家查看单位、地图和事件。点击已记录损失查看该玩家的损失。',
                      'Click a player to filter units, map and events. Click recorded losses to inspect losses.')),
            self.players)
        self.players.cellClicked.connect(self._inspect_player)
        self.units = _Table('ID', _t('单位', 'Unit'), player, side, _t('类别', 'Category'),
                            _t('首次', 'First'), _t('末次', 'Last'), _t('损失', 'Lost'), distance, cost)
        self.speed = _Plot(self)
        unit_tools = QHBoxLayout()
        self.losses_only = QCheckBox(_t('仅本时段损失', 'Losses in range only'))
        self.losses_only.toggled.connect(self._render)
        unit_tools.addWidget(self.losses_only)
        self.loss_button = QPushButton(_t('回看阵亡前 10 秒', 'Go to 10 s before loss'))
        self.loss_button.setProperty('orbit', 'primary')
        self.loss_button.setAutoDefault(False)
        self.loss_button.clicked.connect(lambda: self._seek_unit(self.units.currentRow(), 7))
        unit_tools.addWidget(self.loss_button)
        unit_tools.addStretch()
        tab(_t('生命周期', 'Unit history'), unit_tools, self.units, self.speed)
        self.units.itemSelectionChanged.connect(self._speed)
        self.units.cellClicked.connect(lambda row, col: self._seek_unit(row, col) if col == 7 else None)
        self.units.cellDoubleClicked.connect(lambda row, col: self._seek_unit(row, col) if col != 7 else None)
        self.objectives = _Table(_t('记录时间', 'Observed'), _t('目标点', 'Objective'), _t('归属', 'Owner'),
                                 _t('范围内持有时长（已闭）', 'Held in scope (closed)'))
        self.objectives.cellDoubleClicked.connect(lambda row, col: self.center.seek(self.objectives.value(row, 0)))
        tab(_t('目标点', 'Objectives'), self.objectives)
        filters = QHBoxLayout()
        self.layer = _combo(_t('活动采样', 'Activity'), _t('同格停留秒数', 'Dwell (s)'),
                            _t('轨迹', 'Tracks'), _t('事件', 'Events'), _t('采样差：蓝−红', 'Samples: blue − red'),
                            _t('区间采样差 A−B', 'Range samples A−B'))
        self.side, self.category, self.kind = (_combo() for _ in range(3))
        self.player.currentIndexChanged.connect(self._render)
        for box in (self.layer, self.side, self.category, self.kind):
            filters.addWidget(box, 1)
            box.currentIndexChanged.connect(self._render)
        settings = QHBoxLayout()
        self.grid = QCheckBox(_t('网格', 'Grid'))
        self.grid.toggled.connect(self._render)
        settings.addWidget(self.grid)
        self.resolution, self.opacity = QSpinBox(), QSpinBox()
        self.resolution.setRange(8, 128)
        self.resolution.setValue(48)
        self.resolution.setSuffix(_t(' 格/边', ' cells/side'))
        self.opacity.setRange(0, 100)
        self.opacity.setValue(100)
        self.opacity.setPrefix(_t('不透明度 ', 'Opacity '))
        self.opacity.setSuffix('%')
        for spin in (self.resolution, self.opacity):
            settings.addWidget(spin)
            spin.setKeyboardTracking(False)
            spin.valueChanged.connect(self._render)
        settings.addStretch()
        self.legend = QLabel(_t('绿 A（当前范围）− 橙 B', 'Green A (scope) − orange B'))
        settings.addWidget(self.legend)
        self.compare_start, self.compare_end = QDoubleSpinBox(), QDoubleSpinBox()
        for spin in (self.compare_start, self.compare_end):
            spin.setDecimals(3)
            spin.setSuffix(' s')
            spin.setKeyboardTracking(False)
            spin.valueChanged.connect(self._render)
            settings.addWidget(spin)
        self.map_view = _Map(self)
        tab(_t('地图 X/Z', 'Map X/Z'), filters, settings, self.map_view)
        self.density = _Plot(self)
        self.kinds = _Table(_t('事件类别', 'Event kind'), _t('记录数', 'Records'),
                            _t('首次', 'First'), _t('末次', 'Last'))
        self.kinds.cellDoubleClicked.connect(lambda row, col: self.center.seek(self.kinds.value(row, 3 if col == 3 else 2)))
        tab(_t('事件时间轴', 'Event timeline'), self.density, self.kinds)
        self.tabs.currentChanged.connect(self._render)
        self.scope.currentIndexChanged.connect(self._render)
        for spin in (self.start, self.end):
            spin.valueChanged.connect(self._render)

    def showEvent(self, event):
        super().showEvent(event)
        if self.dirty:
            self.refresh()
        else:
            self._tick()
        self.timer.start()

    def hideEvent(self, event):
        self.timer.stop()
        super().hideEvent(event)

    def refresh(self):
        if not self.dirty and self.data is self.center.data:
            self._tick()
            return
        self.dirty = True
        if not self.isVisible():
            return
        self.data = self.center.data
        self.open_replay.setEnabled(bool(self.data))
        self.now = self.center.position()
        self.roster = self.data.get('units') or []
        self.by_life = {(u['id'], u['first_ms']): u for u in self.roster}
        self.event_units = {}
        for u in self.roster:
            for kind, key in (('observed', 'first_ms'), ('death', 'lost_ms')):
                if u.get(key) is not None:
                    self.event_units[kind, u['id'], u[key]] = u
        self.names = {p['id']: f"{_text(p.get('name'))} #{p['id']}" for p in self.data.get('players') or []
                      if p.get('id') is not None}
        self.player_ids = {name: pid for pid, name in self.names.items()}
        self.losses_only.setChecked(False)
        self.tracks = {}
        self.timeline = sorted((r for r in self.data.get('timeline') or [] if r.get('ms') is not None),
                               key=lambda r: r['ms'])
        self.events = [e for e in self.data.get('events') or [] if e.get('ms') is not None
                       and e.get('kind') not in ('peak_blue', 'peak_red', 'peak_events')]
        self.goals = [g for g in self.data.get('objectives') or [] if g.get('ms') is not None]
        times = [r['ms'] for r in self.timeline + self.events + self.goals]
        xs, zs = [], []
        for u in self.roster:
            points = sorted((p for p in u.get('points') or [] if p[0] is not None), key=lambda p: p[0])
            self.tracks[id(u)] = points
            times.extend(u[k] for k in ('first_ms', 'last_ms', 'lost_ms') if u.get(k) is not None)
            if points:
                times.append(points[-1][0])
            for _, x, z in points:
                if x is not None and z is not None:
                    xs.append(x)
                    zs.append(z)
        for e in self.events:
            if e.get('x') is not None and e.get('z') is not None:
                xs.append(e['x'])
                zs.append(e['z'])
        span = max(max(xs)-min(xs), max(zs)-min(zs), 1) if xs else 1
        self.bounds = QRectF(min(xs, default=0), -max(zs, default=0), span, span)
        self.map_view.zoom = 0
        self.limit = max(times + [self.data.get('duration_ms') or 0])
        for spin, value in ((self.start, 0), (self.end, self.limit),
                            (self.compare_start, 0), (self.compare_end, self.limit // 2)):
            spin.setMaximum(self.limit / 1000)
            spin.setValue(value / 1000)
        for box, label, rows, key in (
            (self.player, _t('全部玩家', 'All players'), self.data.get('players') or [], 'id'),
            (self.side, _t('全部阵营', 'All sides'), self.roster, 'side'),
            (self.category, _t('全部类别', 'All categories'), self.roster, 'category'),
            (self.kind, _t('全部事件', 'All events'), self.events, 'kind'),
        ):
            box.clear()
            box.addItem(label)
            for value in sorted({r[key] for r in rows if r.get(key) is not None}):
                box.addItem(self.names[value] if box is self.player else str(value), value)
        self.dirty = False
        self._render()

    def _tick(self):
        if self.dirty or not self.isVisible():
            return
        now = self.center.position()
        if now != self.now:
            self.now = now
            if self.scope.currentIndex() == 1:
                self._render()
            else:
                self._status()
                for plot in (self.power, self.score, self.speed, self.density):
                    if plot.isVisible():
                        plot.update()

    def _status(self):
        self.status.setText(f'{_clock(self.now)} / {_clock(self.data.get("duration_ms"))}')

    def _window(self):
        if self.scope.currentIndex() == 2:
            return sorted(round(s.value()*1000) for s in (self.start, self.end))
        if self.scope.currentIndex() == 1:
            return 0, self.now
        return 0, self.limit

    def _points(self, unit):
        points = self.tracks[id(unit)]
        if not self.scope.currentIndex():
            return points
        a, b = self._window()
        return [p for p in points if a <= p[0] <= b]

    def _distance(self, unit):
        if not self.scope.currentIndex():
            return unit.get('distance')
        points = self._points(unit)
        return _total(hypot(x1-x0, z1-z0) if None not in (x0,z0,x1,z1) else None
                      for (_,x0,z0), (_,x1,z1) in zip(points, points[1:]))

    def _inspect_player(self, row, col):
        if col not in (0, 5, 6):
            return
        pid = self.player_ids.get(self.players.value(row, 0))
        if pid is None:
            return
        self.player.setCurrentIndex(self.player.findData(pid))
        self.losses_only.setChecked(col != 0)
        self.tabs.setCurrentIndex(2)

    def _event_unit(self, event):
        return self.event_units.get((event['kind'], event.get('unit'), event['ms']), {})

    def _render(self):
        if self.dirty or not self.isVisible():
            return
        self._status()
        for spin in (self.start, self.end):
            spin.setVisible(self.scope.currentIndex() == 2)
        a, b = self._window()
        tab = self.tabs.currentIndex()
        self.player.setVisible(tab in (2, 4, 5))
        player_id = self.player.currentData()
        if tab == 0:
            rows = [r for r in self.timeline if a <= r['ms'] <= b]
            for plot, suffix, label in ((self.power, '', _t('兵力', 'Strength')),
                                        (self.score, '_score', _t('得分', 'Score'))):
                plot.display([(name + ' ' + label, color, [(r['ms'], r.get(key+suffix)) for r in rows])
                              for name, color, key in ((_t('蓝', 'Blue'), BLUE, 'blue'),
                                                       (_t('红', 'Red'), RED, 'red'))], a, b)
            self.score.setVisible(any(r.get(k) is not None for r in rows for k in ('blue_score', 'red_score')))
            labels = []
            if self.scope.currentIndex() == 0:
                for key, name in (('blue', _t('蓝方峰值', 'Blue peak')), ('red', _t('红方峰值', 'Red peak')),
                                  ('events', _t('事件峰值/分钟', 'Peak events/min'))):
                    peak = (self.data.get('peaks') or {}).get(key)
                    if peak is not None:
                        labels.append(f"{name} {peak['count']} @ {_clock(peak['ms'])}")
            self.peaks.setText('   ·   '.join(labels))
            self.peaks.setVisible(bool(labels))
            return
        if tab == 3:
            rows = []
            for goal in self.goals:
                start, held = goal['ms'], goal.get('held_ms')
                inside = a <= start <= b
                overlap = None if held is None else min(b, start + held) - max(a, start)
                if inside or (overlap is not None and overlap > 0):
                    rows.append((start, goal.get('name'), goal.get('owner'), overlap))
            self.objectives.fill(rows, (0, 3))
            return
        if tab == 5:
            width = max(1000, ((b - a + 119999) // 120000) * 1000)
            count = max(1, (b - a + width - 1) // width)
            bins = Counter()
            kinds = defaultdict(list)
            for event in self.events:
                ms = event['ms']
                if a <= ms <= b and (player_id is None or self._event_unit(event).get('player') == player_id):
                    bins[min(count - 1, (ms - a) // width)] += 1
                    kinds[event.get('kind')].append(ms)
            samples = [(a + i*width, bins[i]) for i in range(count)] if bins else []
            label = _t('已记录事件', 'Recorded events') + f' / {width // 1000} s'
            self.density.display([(label, '#da982d', samples)], a, b)
            self.kinds.fill([(kind, len(times), min(times), max(times)) for kind, times in kinds.items()], (2, 3))
            return
        if tab == 4:
            mode = self.layer.currentIndex()
            for widget in (self.legend, self.compare_start, self.compare_end):
                widget.setVisible(mode == 5)
            self.kind.setEnabled(mode == 3)
            self.side.setEnabled(mode != 4)
            filters = [(key, box.currentData()) for key, box in (
                ('side', self.side), ('player', self.player), ('category', self.category))
                if box.isEnabled() and box.currentIndex() > 0]

            def matches(u):
                return all(u.get(key) == value for key, value in filters)

            tracks = ((u, self.tracks[id(u)] if mode == 5 else self._points(u)) for u in self.roster if matches(u))
            events = (e for e in self.events if a <= e['ms'] <= b
                      and (not self.kind.currentIndex() or e.get('kind') == self.kind.currentData())
                      and matches(self._event_unit(e)))
            self.map_view.draw_layer(self.bounds, tracks if mode != 3 else (), events if mode == 3 else (), mode)
            return
        visible = []
        for u in self.roster:
            start, end = u.get('first_ms'), u.get('last_ms')
            lost = u.get('lost_ms')
            if tab == 2 and ((player_id is not None and u.get('player') != player_id)
                             or (self.losses_only.isChecked() and not (lost is not None and a <= lost <= b))):
                continue
            if (not self.scope.currentIndex() or (start is not None and end is not None and start <= b and end >= a)
                    or any(t is not None and a <= t <= b for t in (start, end, lost)) or self._points(u)):
                visible.append(u)
        if tab == 1:
            groups = defaultdict(list)
            for u in visible:
                groups[u.get('player')].append(u)
            rows = []
            for p in self.data.get('players') or []:
                pid = p.get('id')
                units = groups[pid] if pid is not None else []
                losses = [u for u in units if u.get('lost_ms') is not None and a <= u['lost_ms'] <= b]
                rows.append((self.names.get(pid, p.get('name')), p.get('side'), len(units) if units else None,
                             _total(u.get('cost') for u in units), _total(self._distance(u) for u in units),
                             len(losses) if losses else None, _total(u.get('cost') for u in losses),
                             p.get('score'), p.get('losses')))
            self.players.fill(rows)
            for column in (7, 8):
                self.players.setColumnHidden(column, self.scope.currentIndex() != 0)
        else:
            selected = self._selected_life()
            scroll = self.units.verticalScrollBar().value(), self.units.horizontalScrollBar().value()
            self.units.blockSignals(True)
            self.units.fill([(u.get('id'), u.get('name'), self.names.get(u.get('player'), u.get('player')),
                              u.get('side'), u.get('category'), u.get('first_ms'), u.get('last_ms'),
                              u.get('lost_ms'), self._distance(u), u.get('cost')) for u in visible], (5, 6, 7))
            if visible:
                row = next((i for i in range(len(visible))
                            if (self.units.value(i, 0), self.units.value(i, 5)) == selected), 0)
                self.units.selectRow(row)
                if self._selected_life() == selected:
                    self.units.verticalScrollBar().setValue(scroll[0])
                    self.units.horizontalScrollBar().setValue(scroll[1])
            self.units.blockSignals(False)
            self._speed()

    def _selected_life(self):
        row = self.units.currentRow()
        return (self.units.value(row, 0), self.units.value(row, 5)) if row >= 0 else None

    def _seek_unit(self, row, col):
        if row < 0:
            return
        ms = self.units.value(row, col if col in (5, 6, 7) else 5)
        if ms is not None and col == 7:
            self.center.seek_loss(ms, self.units.value(row, 0))
        elif ms is not None:
            self.center.seek(ms, self.units.value(row, 0))

    def _speed(self):
        life = self.by_life.get(self._selected_life())
        self.loss_button.setEnabled(life is not None and life.get('lost_ms') is not None)
        samples = []
        if life is not None:
            points = self._points(life)
            for (t,x,z), (s,y,w) in zip(points, points[1:]):
                speed = None if s <= t or None in (x,z,y,w) else hypot(y-x, w-z)*1000/(s-t)
                samples.append((s, speed))
        self.speed.display([(_t('速度 · 坐标单位/秒', 'Speed · units/s'), BLUE, samples)], *self._window(), life)
