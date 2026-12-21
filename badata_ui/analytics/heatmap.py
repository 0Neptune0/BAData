"""Cross-match scene grids with replay navigation for individual samples."""
from collections import defaultdict
from math import floor, log1p

from PySide6.QtCore import QObject, QRectF, QThreadPool, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QPushButton, QSpinBox, QToolTip,
                               QVBoxLayout, QWidget)

from badata.analytics.heatmap import aggregate, group_key
from badata.replay.replay_map import read_stock_map
from badata_ui.chart_toolbar import ChartToolFlow
from badata_ui.common.static_copy import static_text
from badata_ui.common.tasks import BackgroundTask, TaskSlot
from badata_ui.theme import orbit_colors
from .match import _clock, _combo, _t


_LAYERS = {
    'activity': ('活动密度', 'Activity', '按资料库的轨迹采样点计数，受采样间隔和数量上限影响。',
                 'Track sample counts depend on sampling intervals and analysis limits.'),
    'loss': ('阵亡位置', 'Losses', '阵亡事件有记录，位置取阵亡前最后可定位的状态。',
             'Recorded deaths at the last resolved position before removal.'),
    'fire': ('交战区域', 'Engagements', '按可解析的开火事件计数，射手位置由回放重建。无法据此确认命中。',
             'Recorded shots at reconstructed shooter positions. Hits are unconfirmed.'),
    'first': ('首次观测', 'First seen', '各观测段的首个轨迹点，仅近似表示部署分布。',
              'First track point per observed segment, a proxy for deployment.'),
}


class _Signals(QObject):
    progress = Signal(int)
    ready = Signal(object, object, str)


class _Compute(BackgroundTask):
    def __init__(self, records, store, *filters):
        super().__init__(_Signals())
        self.records, self.store, self.filters = records, store, filters

    def run(self):
        try:
            result = aggregate(self.records, self.store, *self.filters,
                               self.cancel.is_set, self.events.progress.emit)
        except Exception as exc:
            self.events.ready.emit(None, None, str(exc))
            return
        backdrop = None
        record = self.records[0]
        if result['cells'] and not self.cancel.is_set() and record['fa_version'] is None:
            try:
                backdrop = read_stock_map(record['map_scene'])
            except Exception:
                pass  # Registered game assets are optional.
        self.events.ready.emit(result, backdrop, '')


class _Grid(QWidget):
    focused = Signal(object)

    def __init__(self, center):
        super().__init__()
        self.center = center
        self.setMouseTracking(True)
        self.setCursor(Qt.CrossCursor)
        self.setMinimumHeight(140)
        self.current = None
        self.display({}, 1, None)

    def display(self, cells, size, backdrop):
        self.cells, self.step = cells, size
        self._cache_key = self._layer = None
        self.image = None
        self.map_area = QRectF()
        if backdrop:
            self.image = QImage(backdrop.pixels, backdrop.pixel_width, backdrop.pixel_height,
                                backdrop.pixel_width * 4, QImage.Format_RGBA8888).copy()
            self.map_area = QRectF(0, -backdrop.depth, backdrop.width, backdrop.depth)
        self.bounds = QRectF(self.map_area)
        hottest = max(cells.values(), key=lambda cell: cell.count, default=None)
        self.peak = hottest.count if hottest else 0
        self.tiles = []
        for (x, z), cell in cells.items():
            box = QRectF(x * size, -(z + 1) * size, size, size)
            self.bounds = self.bounds.united(box)
            level = log1p(cell.count) / log1p(self.peak)
            color = QColor.fromHsv(round(185 * (1 - level)), 210, 255, round(115 + 120 * level))
            self.tiles.append((box, color))
        self.current = hottest
        self.focused.emit(hottest)
        self.update()

    def _focus(self, cell):
        if cell is not self.current:
            self.current = cell
            self.focused.emit(cell)
            self.update()

    def _scale(self):
        return min(self.width() / self.bounds.width(), self.height() / self.bounds.height())

    def _transform(self, painter):
        painter.translate(self.width() / 2, self.height() / 2)
        scale = self._scale()
        painter.scale(scale, scale)
        painter.translate(-self.bounds.center())

    def _render_layer(self, background):
        ratio = self.devicePixelRatioF()
        layer = QPixmap(self.size() * ratio)
        layer.setDevicePixelRatio(ratio)
        layer.fill(QColor(background))
        painter = QPainter(layer)
        self._transform(painter)
        if self.image:
            painter.setOpacity(.65)
            painter.drawImage(self.map_area, self.image)
            painter.setOpacity(1)
        for box, color in self.tiles:
            painter.fillRect(box, color)
        painter.end()
        return layer

    def paintEvent(self, event):
        painter = QPainter(self)
        colors = orbit_colors()
        if not self.cells:
            painter.fillRect(self.rect(), QColor(colors['night']))
            painter.setPen(QColor(colors['haze']))
            painter.drawText(self.rect(), Qt.AlignCenter, _t('暂无热力图', 'No heatmap'))
            return
        # Hover only moves the outline, even for a grid with thousands of cells.
        key = self.size(), self.devicePixelRatioF(), colors['night']
        if self._cache_key != key:
            self._layer = self._render_layer(colors['night'])
            self._cache_key = key
        painter.drawPixmap(0, 0, self._layer)
        if self.current:
            self._transform(painter)
            _, _, _, x, z = self.current.sample
            step = self.step
            rect = QRectF(floor(x / step) * step, -(floor(z / step) + 1) * step, step, step)
            for color, width in ((colors['night'], 4), ('#ffffff', 2)):
                pen = QPen(QColor(color), width)
                pen.setCosmetic(True)
                painter.setPen(pen)
                painter.drawRect(rect)

    def _cell(self, event):
        if self.cells:
            point = (event.position() - QRectF(self.rect()).center()) / self._scale() + self.bounds.center()
            return self.cells.get((floor(point.x() / self.step), floor(-point.y() / self.step)))

    def mouseMoveEvent(self, event):
        cell = self._cell(event)
        if not cell:
            QToolTip.hideText()
            return
        self._focus(cell)
        digest, ms, net, x, z = cell.sample
        tip = (f"{cell.count} " + _t('个样本', 'samples') + f" · {cell.matches} " + _t('场', 'matches') +
               f"\n{digest[:8]} · {_clock(ms)} · #{net} · X {x:.1f}  Z {z:.1f}\n" +
               _t('点击回看此样本', 'Click to replay this sample'))
        QToolTip.showText(event.globalPosition().toPoint(), tip, self)

    def mousePressEvent(self, event):
        cell = self._cell(event)
        if cell and event.button() == Qt.LeftButton:
            self._focus(cell)
            self.replay_current()

    def replay_current(self):
        if self.current:
            digest, ms, _, x, z = self.current.sample
            self.center.seek_match(digest, ms, position=(x, z))


class HeatmapPage(QWidget):
    def __init__(self, center):
        super().__init__()
        self.center = center
        self.jobs = TaskSlot(self)
        self.groups = []
        self.excluded = 0
        self.player = None
        self.scene, self.layer, self.side = _combo(), _combo(), _combo('', 'Alpha', 'Bravo')
        for key in _LAYERS:
            self.layer.addItem('', key)
        self.start, self.end, self.size_box = QSpinBox(), QSpinBox(), _combo('50', '100', '200', '400')
        self.size_box.setCurrentIndex(1)
        self.render_button, self.stop = QPushButton(autoDefault=False), QPushButton(autoDefault=False)
        self.render_button.setProperty('orbit', 'primary')
        self.render_button.clicked.connect(self._compute)
        self.stop.clicked.connect(self._reset)
        layout = QVBoxLayout(self)
        row = QHBoxLayout()
        layout.addLayout(row)
        for box, stretch in ((self.scene, 3), (self.layer, 2), (self.side, 1)):
            row.addWidget(box, stretch)
            box.currentIndexChanged.connect(self._reset)
        controls = ChartToolFlow()
        layout.addLayout(controls)
        for spin in (self.start, self.end):
            spin.setRange(0, 2147483)
            spin.setSuffix(' s')
            spin.valueChanged.connect(self._reset)
            controls.addWidget(spin)
        self.size_box.currentIndexChanged.connect(self._reset)
        self.grid_label = QLabel()
        controls.addWidget(self.grid_label)
        controls.addWidget(self.size_box)
        controls.addWidget(self.render_button)
        controls.addWidget(self.stop)
        self.info, self.status = QLabel(), QLabel()
        for label in (self.info, self.status):
            label.setTextFormat(Qt.PlainText)
            label.setWordWrap(True)
            label.setProperty('orbit', 'meta')
        layout.addWidget(self.status)
        workspace = QHBoxLayout()
        layout.addLayout(workspace, 1)
        self.grid = _Grid(center)
        workspace.addWidget(self.grid, 3)
        panel = QFrame()
        panel.setProperty('orbit', 'panel')
        workspace.addWidget(panel, 1)
        tray = QVBoxLayout(panel)
        tray.setSpacing(5)
        heading = static_text(QLabel(), ('热点样本', 'Hotspot sample'))
        heading.setProperty('orbit', 'heading')
        tray.addWidget(heading)
        self.samples, self.position = QLabel(), QLabel()
        for label, style in ((self.samples, 'key'), (self.position, 'mono')):
            label.setProperty('orbit', style)
            label.setTextFormat(Qt.PlainText)
            label.setWordWrap(True)
            tray.addWidget(label)
        tray.addWidget(self.info)
        tray.addStretch()
        self.replay_button = QPushButton(autoDefault=False)
        self.replay_button.setProperty('orbit', 'primary')
        self.replay_button.clicked.connect(self.grid.replay_current)
        tray.addWidget(self.replay_button)
        open_map = getattr(center.host, 'open_tactical_map', None)
        if open_map:
            tactical = static_text(QPushButton(autoDefault=False), ('打开战术地图', 'Open tactical map'))
            tactical.clicked.connect(open_map)
            tray.addWidget(tactical)
        self.grid.focused.connect(self._show_hotspot)
        self._show_hotspot(None)

    def _show_hotspot(self, cell):
        self.replay_button.setEnabled(cell is not None)
        if cell is None:
            self.samples.setText(_t('生成后默认展示峰值格。', 'Generate to inspect the peak cell.'))
            self.position.clear()
            self.replay_button.setText(_t('回看样本', 'Replay sample'))
            return
        digest, ms, net, x, z = cell.sample
        self.samples.setText(_t('{} 个样本 · {} 场', '{} samples · {} matches').format(cell.count, cell.matches))
        self.position.setText(f'{digest[:8]} · #{net}\nX {x:.1f}   Z {z:.1f}')
        self.replay_button.setText(_t('回看 ', 'Replay ') + _clock(ms))

    def set_matches(self, records, player):
        self.player = player
        previous = self.scene.currentData()
        self.scene.blockSignals(True)
        self.scene.clear()
        grouped = defaultdict(list)
        self.excluded = 0
        for record in records:
            if record['map_scene']:
                grouped[group_key(record)].append(record)
            else:
                self.excluded += 1
        self.groups = sorted(grouped.values(), key=len, reverse=True)
        for group in self.groups:
            key = group_key(group[0])
            scene, version, fa, single = key
            edition = f'FA {fa}' if fa else _t('原版', 'Stock')
            suffix = f' · {single[:8]}' if single else ''
            self.scene.addItem(f'{scene} · {version or "?"} · {edition}{suffix} ({len(group)})', key)
            if key == previous:
                self.scene.setCurrentIndex(self.scene.count() - 1)
        self.scene.blockSignals(False)
        for i, (zh, en, *_) in enumerate(_LAYERS.values()):
            self.layer.setItemText(i, _t(zh, en))
        self.side.setItemText(0, _t('双方', 'Both teams'))
        self.start.setPrefix(_t('从 ', 'From '))
        self.end.setPrefix(_t('至 ', 'To '))
        self.end.setSpecialValueText(_t('至结束', 'Until end'))
        self.grid_label.setText(_t('网格边长', 'Cell size'))
        self.render_button.setText(_t('生成热力图', 'Generate heatmap'))
        self.stop.setText(_t('停止', 'Stop'))
        self._reset()

    def _reset(self, *_):
        self.jobs.cancel()
        self.grid.display({}, 1, None)
        self.stop.setEnabled(False)
        valid = not self.end.value() or self.start.value() <= self.end.value()
        self.render_button.setEnabled(bool(self.groups) and valid)
        self.info.setText(_t(*_LAYERS[self.layer.currentData()][2:]) + '   ' +
                          _t('缺少场景已排除', 'Missing scene excluded') + f' {self.excluded}')
        self.status.setToolTip('')
        if not self.groups:
            self.status.setText(_t('没有可定位的地图场景。', 'No identifiable map scenes.'))
        elif not valid:
            self.status.setText(_t('起始时间超过结束时间。', 'Start exceeds end.'))
        else:
            self.status.setText(_t('同场景、同版本合并。版本不明时仅显示单局。',
                                   'Only identical scenes and versions combine. Unknown versions stay separate.'))

    def _compute(self):
        self._reset()
        if self.scene.currentIndex() < 0 or not self.render_button.isEnabled():
            return
        records = self.groups[self.scene.currentIndex()]
        side = self.side.currentText() if self.side.currentIndex() else None
        task = _Compute(records, self.center.store, self.layer.currentData(), self.player, side,
                        self.start.value() * 1000, self.end.value() * 1000 or None, int(self.size_box.currentText()))
        self.jobs.submit(task, QThreadPool.globalInstance(),
                         [(task.events.progress, self._progress), (task.events.ready, self._ready)])
        self.stop.setEnabled(True)
        self.render_button.setEnabled(False)
        self.status.setText(_t('处理中', 'Processing') + f' 0 / {len(records)}')

    def _progress(self, count):
        if self.jobs.accepts(self.sender()):
            self.status.setText(_t('处理中', 'Processing') + f' {count} / {len(self.jobs.current.records)}')

    def _ready(self, result, backdrop, error):
        task = self.jobs.finish(self.sender())
        if task is None:
            return
        self.stop.setEnabled(False)
        self.render_button.setEnabled(True)
        if result is None:
            self.status.setText(_t('生成失败', 'Failed') + ' ' + error)
            return
        cells = result['cells']
        self.grid.display(cells, int(self.size_box.currentText()), backdrop)
        self.status.setToolTip('\n'.join(result['errors'][:25]))
        detail = _t('本机原版参考图', 'Local stock map') if backdrop else _t('场景坐标 X/Z', 'Scene X/Z')
        legend = (_t('青 → 红，对数色阶，峰值', 'Cyan → red, logarithmic, peak') + f' {self.grid.peak}'
                  if cells else _t('没有可定位的样本', 'No located samples'))
        self.status.setText('   ·   '.join((
            _t('有样本对局', 'Matches with samples') + f" {result['covered']}/{len(task.records)}",
            _t('样本', 'Samples') + f' {sum(c.count for c in cells.values())}',
            _t('无坐标', 'No position') + f" {result['missing']}",
            _t('失败', 'Failed') + f" {len(result['errors'])}", detail, legend)))
