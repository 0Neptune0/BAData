"""Optional, local map annotations and sampling for a single replay session."""
from math import ceil, cos, dist, floor, hypot, isfinite, sin, tau

from PySide6.QtCore import QObject, QPointF, Qt, QThreadPool, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (QComboBox, QHBoxLayout, QInputDialog, QLabel, QPushButton,
                               QSizePolicy, QVBoxLayout, QWidget)

from badata.replay.replay_scene import ScenePlayback
from badata.replay.replay_shell_flights import _terrain_height
from badata.replay.replay_unit_identity import creation_unit_id
from .common.tasks import BackgroundTask, TaskSlot
from .replay_battle_strip import _t, _time


def _height(geometry, tiles, x, z):
    h = geometry.ground_at(x, z) if geometry is not None else None
    return h if h is not None and isfinite(h) else _terrain_height(tiles, x, z)


def _profile(geometry, tiles, a, b):
    length = hypot(b[0] - a[0], b[2] - a[2])
    steps = min(2048, max(2, ceil(length / 3)))
    return [_height(geometry, tiles, a[0] + (b[0] - a[0]) * i / steps,
                    a[2] + (b[2] - a[2]) * i / steps) for i in range(steps + 1)]


def _visibility(geometry, tiles, a, b, ms):
    terrain = building = cost = None
    if geometry is not None:
        terrain = geometry.terrain_clear(a, b)
        building = geometry.building_clear(ms, a, b)
        cost = geometry.terrain_cost(a, b)
    if terrain is None and tiles and a != b:
        profile = _profile(geometry, tiles, a, b)
        if all(y is not None for y in profile):
            terrain = all(y <= a[1] + (b[1] - a[1]) * i / (len(profile) - 1)
                          for i, y in enumerate(profile))
    return terrain, building, cost


def line_report(geometry, tiles, a, b, ms):
    terrain, building, cost = _visibility(geometry, tiles, a, b, ms)
    state = {None: _t('未知', 'unknown'), False: _t('遮挡', 'blocked'), True: _t('未见遮挡', 'clear in model')}
    forest = (_t('未知', 'unknown') if cost is None else _t('有附加衰减', 'extra attenuation')
              if cost > floor(dist(a, b)) + 1 else _t('无附加衰减', 'no extra attenuation'))
    return _t('估算 · 地形{} / 建筑{} / 林地{}', 'Estimate · terrain {} / buildings {} / forest {}').format(
        state[terrain], state[building], forest)


def evaluate_line(host, source_xyz, target_xyz, *, ms=None):
    return line_report(host._tactics.geometry, host._shell_ground, source_xyz, target_xyz,
                       host._position if ms is None else ms)


def _line(points, color='#ffd273', label='', *, fill=False, arrow=False, grid=False):
    return dict(points=[list(point) for point in points], color=color, label=label,
                fill=fill, arrow=arrow, grid=grid)


def _trajectory(streams, history, key, interval, cancelled):
    """Reconstruct a separate cursor and reject other lives sharing this NetId."""
    scene = ScenePlayback(streams, 0)
    start, end = interval
    step = max(250, ceil((end - start) / 360))
    segments = []
    run = []
    for ms in (*range(start, end, step), end):
        if cancelled():
            raise InterruptedError
        if history.lifetime_key(key[0], ms) != key:
            if run:
                segments.append(run)
                run = []
            continue
        units = scene.advance(ms, cancelled=cancelled)
        matches = [u for u in units if u.net_id == key[0]]
        if len(matches) == 1 and key[0] not in scene.transport_links() and key[0] not in scene.building_occupants():
            run.append(matches[0].position)
        elif run:
            segments.append(run)
            run = []
    if run:
        segments.append(run)
    return [_line(points, '#5bcdff', f'#{key[0]}', arrow=True) for points in segments if len(points) >= 2]


def _viewshed(geometry, tiles, origin, radius, ms, cancelled):
    """First blocked ground target in each radial sample, with a neutral target budget."""
    eye = _height(geometry, tiles, origin[0], origin[2])
    if eye is None:
        return [], _t('缺少单位所在位置的地形。', 'No terrain at the selected unit.')
    a = (origin[0], max(eye, origin[1]) + 1.5, origin[2])
    rim = []
    unknown = False
    for k in range(64):
        if cancelled():
            raise InterruptedError
        dx, dz = cos(tau * k / 64), sin(tau * k / 64)
        edge = a
        for i in range(1, 33):
            x, z = a[0] + radius * dx * i / 32, a[2] + radius * dz * i / 32
            y = _height(geometry, tiles, x, z)
            if y is None:
                unknown = True
                break
            b = x, y + 1.5, z
            terrain, building, cost = _visibility(geometry, tiles, a, b, ms)
            unknown |= None in (terrain, building, cost)
            if not terrain or building is False or (cost if cost is not None else dist(a, b)) > radius:
                break
            edge = b
        rim.append(edge)
    note = _t('估算 · 地面目标 · 隐蔽与暴露均按 1 · 未计烟幕',
              'Estimate · ground target · stealth and exposure 1 · no smoke')
    if unknown:
        note += _t(' · 部分遮挡资料未知', ' · incomplete obstruction data')
    return [_line(rim, '#72e7b6', fill=True)], note


class _Results(QObject):
    ready = Signal(object, object, str)


class _MapJob(BackgroundTask):
    def __init__(self, mode, geometry, scene, streams, tiles, args):
        super().__init__(_Results())
        self.mode, self.geometry, self.scene = mode, geometry, scene
        self.streams, self.tiles, self.args = streams, tiles, args

    def run(self):
        geometry = self.geometry
        lines, message = [], ''
        try:
            if self.mode == 'track':
                lines = _trajectory(self.streams, *self.args, self.cancel.is_set)
                if not lines:
                    message = _t('选段内缺少连续位置。', 'No consecutive positions in this interval.')
            else:
                if geometry is None:
                    from badata.replay.replay_spotting_geometry import build_spotting_geometry
                    geometry = build_spotting_geometry(self.scene, streams=self.streams, cancelled=self.cancel.is_set)
                if self.mode == 'view':
                    lines, message = _viewshed(geometry, self.tiles, *self.args, self.cancel.is_set)
        except InterruptedError:
            return
        except (OSError, ImportError, ValueError, RuntimeError, LookupError, OverflowError, MemoryError) as exc:
            message = _t('计算失败 · ', 'Calculation failed · ') + str(exc)
        if not self.cancel.is_set():
            self.events.ready.emit(geometry, lines, message)


class _Profile(QWidget):
    def __init__(self):
        super().__init__()
        self.setFixedHeight(68)
        self.hide()
        self.values = []

    def paintEvent(self, event):
        if not self.values:
            return
        p = QPainter(self)
        low, high = min(self.values), max(self.values) + 1.5
        def point(i, y):
            return QPointF(66 + (self.width() - 74) * i / (len(self.values) - 1),
                           self.height() - 6 - (self.height() - 12) * (y - low) / (high - low))
        p.drawText(2, 14, f'{high:.1f} m')
        p.drawText(2, self.height() - 3, f'{low:.1f} m')
        p.setPen(QPen(QColor('#38b496'), 2))
        previous = point(0, self.values[0])
        for i, h in enumerate(self.values[1:], 1):
            current = point(i, h)
            p.drawLine(previous, current)
            previous = current
        p.setPen(QPen(QColor('#de9430'), 2, Qt.DashLine))
        p.drawLine(point(0, self.values[0] + 1.5), point(len(self.values) - 1, self.values[-1] + 1.5))
        p.end()


_TOOLS = (
    ('browse', '正常选择', 'Select'), ('measure', '测距 / 剖面 M', 'Measure / profile M'),
    ('los', '通视 L', 'Line of sight L'), ('arrow', '箭头', 'Arrow'), ('path', '路径', 'Path'),
    ('area', '区域', 'Area'), ('text', '文字', 'Text'), ('range', '武器射程', 'Weapon range'),
    ('view', '单位视野', 'Viewshed'), ('track', '选段轨迹', 'Interval track'))
_PICK = {'measure', 'los', 'arrow', 'path', 'area', 'text'}


class ReplayTactics(QWidget):
    def __init__(self, host):
        super().__init__(host)
        self.host = host
        self.toggle = QPushButton(checkable=True, autoDefault=False)
        self.toggle.toggled.connect(self._toggle)
        self.jobs = TaskSlot(self)
        self.geometry = None
        self.marks, self.draft, self.result, self.grid_lines = [], [], [], []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        bar = QHBoxLayout()
        layout.addLayout(bar)
        self.tools = QComboBox()
        for code, zh, en in _TOOLS:
            self.tools.addItem(_t(zh, en), code)
        self.tools.activated.connect(lambda i: self.activate(self.tools.itemData(i)))
        bar.addWidget(self.tools)
        self.apply = QPushButton(autoDefault=False)
        self.apply.clicked.connect(self._apply)
        bar.addWidget(self.apply)
        self.grid = QPushButton(autoDefault=False, checkable=True)
        self.grid.toggled.connect(self._grid)
        bar.addWidget(self.grid)
        self.elevation = QPushButton(autoDefault=False, checkable=True)
        self.elevation.toggled.connect(self.sync)
        bar.addWidget(self.elevation)
        bar.addStretch()
        self.undo = QPushButton(autoDefault=False)
        self.undo.clicked.connect(self._undo)
        bar.addWidget(self.undo)
        self.clear = QPushButton(autoDefault=False)
        self.clear.clicked.connect(self._clear)
        bar.addWidget(self.clear)
        self.note = QLabel()
        self.note.setWordWrap(True)
        self.note.setTextFormat(Qt.PlainText)
        self.note.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        layout.addWidget(self.note)
        self.profile = _Profile()
        layout.addWidget(self.profile)
        for sensor in host.sensor, host.minimap:
            sensor.tactical_picked.connect(self.pick)
        self.hide()
        self.retranslate()

    @property
    def mode(self):
        return self.tools.currentData()

    def retranslate(self):
        self.toggle.setText(_t('战术工具', 'Map tools'))
        self.tools.setAccessibleName(self.toggle.text())
        for i, (_, zh, en) in enumerate(_TOOLS):
            self.tools.setItemText(i, _t(zh, en))
        self.grid.setText(_t('坐标网格', 'Grid'))
        self.elevation.setText(_t('三维高程', '3D elevation'))
        self.elevation.setToolTip(_t('三维地形 · 蓝低黄高。需要地形数据。',
                                    '3D terrain · blue low, yellow high. Requires terrain data.'))
        self.undo.setText(_t('撤销标绘', 'Undo mark'))
        self.clear.setText(_t('清空', 'Clear'))
        self._hint()

    def reset(self):
        self.jobs.cancel()
        self.geometry = None
        self.marks.clear()
        self.grid.setChecked(False)
        self.elevation.setChecked(False)
        self.toggle.setChecked(False)
        self.activate('browse')

    def suspend(self):
        if self.jobs.current:
            self.jobs.cancel()
            self.note.setText(_t('已取消计算，重新选择工具或再次计算。', 'Cancelled. Select a tool or calculate again.'))

    def context_changed(self, field):
        if not self.result and self.jobs.current is None:
            return
        if ((self.mode in ('range', 'view') and field in ('time', 'unit'))
                or (self.mode == 'los' and field == 'time')
                or (self.mode == 'track' and field in ('unit', 'interval'))):
            self._change()

    def _toggle(self, opened):
        self.setVisible(opened)
        if not opened:
            self.activate('browse')
        else:
            self.sync()

    def activate(self, mode):
        if mode != 'browse':
            self.toggle.setChecked(True)
        self.tools.setCurrentIndex(self.tools.findData(mode))
        self._change()
        if mode in _PICK:
            self.host._cancel_pending_pick()
            self.host._pause_at_current_time()
            self.host._stop_following()
        if mode != 'browse':
            view = self.host._view3d
            (view if view is not None and view.isVisible() else self.host.sensor).setFocus()

    def _change(self):
        self.jobs.cancel()
        self.draft.clear()
        self.result.clear()
        self.profile.hide()
        self._hint()
        self.sync()

    def _hint(self):
        self.apply.setVisible(self.mode in ('path', 'area', 'range', 'view', 'track'))
        self.apply.setText(_t('完成标绘', 'Finish') if self.mode in ('path', 'area') else _t('计算', 'Calculate'))
        if self.mode == 'browse':
            text = _t('选择工具 · 标绘仅保留在本次回放中。', 'Select a tool. Marks last for this replay session.')
        elif self.mode in ('path', 'area'):
            text = _t('依次点选地面后点击「完成标绘」。', 'Choose vertices, then select Finish.')
        elif self.mode in _PICK:
            text = _t('单击地面取点 · Esc 返回普通选择。', 'Click the ground. Esc returns to normal selection.')
        elif self.mode == 'track':
            text = _t('选中单位，在阵亡时间轴拖选区间，再点击计算。', 'Select a unit, drag a timeline interval and calculate.')
        else:
            text = _t('选中地图单位，再点击计算。', 'Select a unit, then calculate.')
        self.note.setText(text)

    def sync(self):
        showing = self.toggle.isChecked()
        picking = showing and self.mode in _PICK
        lines = self.grid_lines + self.marks + self.result if showing else []
        if showing and self.draft:
            lines.append(_line(self.draft, label=str(len(self.draft))))
        for sensor in self.host.sensor, self.host.minimap:
            sensor.set_tactics(picking, lines)
        view = self.host._view3d
        if view is not None:
            root = view.rootObject()
            root.setProperty('tacticalLines', lines)
            root.setProperty('tacticalPick', picking)
            root.setProperty('tacticalHeight', showing and self.elevation.isChecked())

    def _grid(self, checked):
        self.grid_lines = []
        bounds = self.host._scene_bounds
        if checked and bounds is not None and bounds._is_valid():
            for axis in (0, 1):
                lo, hi = (bounds.x_min, bounds.x_max) if not axis else (bounds.y_min, bounds.y_max)
                a, b = (bounds.y_min, bounds.y_max) if not axis else (bounds.x_min, bounds.x_max)
                spacing = 500 * max(1, ceil((hi - lo) / 10000))
                for n in range(ceil(lo / spacing), floor(hi / spacing) + 1):
                    value = n * spacing
                    points = []
                    for i in range(17):
                        across = a + (b - a) * i / 16
                        x, z = (value, across) if not axis else (across, value)
                        points.append((x, _height(self.geometry, self.host._shell_ground, x, z) or 0, z))
                    label = f'{"Z" if axis else "X"} {value}' if n % 2 == 0 else ''
                    self.grid_lines.append(_line(points, '#9ecbd0', label, grid=True))
        elif checked:
            self.note.setText(_t('没有可核实的地图范围。', 'No verified map bounds.'))
            self.grid.setChecked(False)
        self.sync()

    def missed(self):
        self.note.setText(_t('未选中地形，可在已配准的小地图取点。', 'No terrain hit. Try the registered minimap.'))

    def pick(self, x, z):
        if not self.toggle.isChecked() or self.mode not in _PICK or self.host._initial_replay_pending():
            return
        if self.host._seek_job is not None:
            self.note.setText(_t('请等待回放定位。', 'Wait for the replay cursor.'))
            return
        if not self.draft and self.mode in ('measure', 'los'):
            self.jobs.cancel()
            self.profile.hide()
            self.result.clear()
        self.host._pause_at_current_time()
        self.host._stop_following()
        y = _height(self.geometry, self.host._shell_ground, x, z)
        point = (x, y or 0, z)
        if self.mode == 'text':
            text, ok = QInputDialog.getText(self, _t('战术标绘', 'Annotation'), _t('文字', 'Text'))
            if ok and text.strip():
                self.marks.append(_line([point], label=text.strip()[:80]))
        else:
            self.draft.append(point)
            height = '—' if y is None else f'{y:.1f} m'
            self.note.setText(f'X {x:.1f}   Z {z:.1f}   Y {height}')
            if len(self.draft) == 2 and self.mode not in ('path', 'area'):
                if self.mode == 'arrow':
                    self.marks.append(_line(self.draft, arrow=True))
                else:
                    self._measure(tuple(self.draft))
                self.draft.clear()
        self.sync()

    def _measure(self, points, *, resolved=False):
        self.jobs.cancel()
        ms = self.host._position
        a, b = points
        distance = hypot(b[0] - a[0], b[2] - a[2])
        ys = _profile(self.geometry, self.host._shell_ground, a, b)
        complete = None not in ys
        self.profile.setVisible(complete)
        self.profile.values = ys if complete else []
        self.profile.update()
        delta = _t('高差未知', 'Δh unknown')
        if ys[0] is not None and ys[-1] is not None:
            a, b = (a[0], ys[0] + 1.5, a[2]), (b[0], ys[-1] + 1.5, b[2])
            delta = f'Δh {ys[-1]-ys[0]:+.1f} m'
        self.result = [_line([a, b], label=f'{distance:.1f} m')]
        note = f'{_time(ms)} · {distance:.1f} m · {delta}'
        if not complete:
            note += _t(' · 地形不完整，无法显示剖面', ' · terrain gaps, profile unavailable')
        if self.geometry is None and not resolved and (self.mode == 'los' or not complete):
            self._start(self.mode, points)
            return
        if self.mode == 'los':
            if ys[0] is not None and ys[-1] is not None and distance > 0:
                note += ' · ' + evaluate_line(self.host, a, b)
                note += _t(' · 两端离地 1.5 m，未计烟幕', ' · endpoints +1.5 m, smoke excluded')
            else:
                note += _t(' · 通视未知', ' · sight unknown')
        self.note.setText(note)

    def _undo(self):
        if self.draft:
            self.draft.pop()
        elif self.marks:
            self.marks.pop()
        self.sync()

    def _clear(self):
        self.marks.clear()
        self._change()

    def _apply(self):
        mode, host = self.mode, self.host
        if mode in ('area', 'path'):
            if len(self.draft) < (3 if mode == 'area' else 2):
                self.note.setText(_t('区域至少三点，路径至少两点。', 'Choose at least three area or two path vertices.'))
                return
            self.marks.append(_line(self.draft, fill=mode == 'area'))
            self._change()
            return
        self._change()
        host._pause_at_current_time()
        if host._initial_replay_pending() or host._seek_job is not None:
            self.note.setText(_t('请等待回放定位。', 'Wait for the replay cursor.'))
            return
        if mode == 'track':
            key = host._selected_lifetime
            if (key is None or host._unit_history_index is None or host._scene_streams is None
                    or host._battle_strip.isHidden()):
                self.note.setText(_t('缺少可核实的生命周期或时间选段。', 'No verified unit lifetime or interval.'))
                return
            self._start('track', (host._unit_history_index, key, host._battle_strip.selection))
            return
        unit = host._located_unit(host._selected_unit_id)
        if unit is None:
            self.note.setText(_t('请选中可定位的单位。', 'Select a located unit.'))
            return
        if mode == 'range':
            self._range(unit)
        elif mode == 'view':
            self._view(unit)

    def _range(self, unit):
        card = self.host._unit_card
        options = {}
        for wid, _, _, ids, _ in card._weapon_inputs or ():
            weapon = card._weapon_records.get(wid, {})
            for aid in ids:
                ammo = card._ammo_records.get(aid, {})
                for field, label in (('GroundRange', _t('地面', 'Ground')), ('LowAltRange', _t('低空', 'Low')),
                                     ('HighAltRange', _t('高空', 'High'))):
                    value = ammo.get(field)
                    if type(value) in (int, float) and isfinite(value) and value > 0:
                        name = f"{weapon.get('Name') or wid} / {ammo.get('Name') or aid} · {label} {value:g} m"
                        options[name] = value
        if not options or not card._live_details:
            self.note.setText(_t('无法核实当前武器与弹药射程。', 'Current weapon and ammunition range unavailable.'))
            return
        name, ok = QInputDialog.getItem(self, _t('射程圈', 'Range ring'), _t('武器与弹药', 'Weapon and ammunition'),
                                        list(options), 0, False)
        if not ok:
            return
        radius = options[name]
        x, _, z = unit.position
        ring = []
        for i in range(97):
            px, pz = x + radius*cos(tau*i/96), z + radius*sin(tau*i/96)
            ring.append((px, _height(self.geometry, self.host._shell_ground, px, pz) or 0, pz))
        self.result = [_line(ring, '#ffad69', f'#{unit.net_id} · {radius:g} m')]
        self.note.setText(f'#{unit.net_id} · {_time(self.host._position)} · {name} · ' +
                          _t('资料射程，未计遮挡与库存。', 'Catalog range, ignoring cover and stock.'))
        self.sync()

    def _view(self, unit):
        host = self.host
        try:
            uid = creation_unit_id(unit.custom_data)
        except ValueError:
            uid = None
        tables = host._configuration_tables or {}
        ids = {row.get('SensorId') for row in tables.get('SensorUnits', ()) if row.get('UnitId') == uid}
        radii = [row.get('OpticsGround') for row in tables.get('Sensors', ())
                 if row.get('Id') in ids and row.get('IsDefault') is True]
        default = (radii[0] if uid is not None and len(radii) == 1 and type(radii[0]) in (int, float)
                   and isfinite(radii[0]) and 0 < radii[0] <= 12000 else None)
        label = (_t('资料库默认地面光学距离，可调整假设值 (m)', 'Default ground optics, editable scenario (m)')
                 if default else _t('无唯一默认值，填写假设地面光学距离 (m)', 'Unknown default. Enter assumed ground optics (m)'))
        radius, ok = QInputDialog.getDouble(self, _t('估算视野', 'Estimate viewshed'), label,
                                            default or 0., 0., 12000., 1)
        if ok and radius > 0:
            self._start('view', (unit.position, radius, host._position))

    def _start(self, mode, args):
        host = self.host
        job = _MapJob(mode, self.geometry, host._data.map_scene, host._scene_streams, host._shell_ground, args)
        job.cursor = host._position
        job.unit = host._selected_unit_id
        self.jobs.submit(job, QThreadPool.globalInstance(), [(job.events.ready, self._done)])
        self.note.setText(_t('正在计算，按 Esc 退出…', 'Calculating. Esc cancels…'))

    def _done(self, geometry, lines, message):
        job = self.jobs.finish(self.sender())
        if job is None:
            return
        self.geometry = geometry
        if ((job.mode in ('los', 'view') and job.cursor != self.host._position) or self.host._seek_job is not None
                or (job.mode in ('track', 'view') and job.unit != self.host._selected_unit_id)
                or (job.mode == 'track' and (job.args[-1] != self.host._battle_strip.selection
                                             or job.args[1] != self.host._selected_lifetime))):
            self.result.clear()
            self.profile.hide()
            self.note.setText(_t('时间、选段或单位已改变，请重新计算。', 'Time, interval or unit changed. Calculate again.'))
            self.sync()
            return
        if job.mode in ('measure', 'los'):
            if message:
                self.note.setText(message)
            else:
                self._measure(job.args, resolved=True)
        else:
            self.result = lines
            if job.mode == 'track':
                start, end = job.args[-1]
                label = f'{_time(start)}–{_time(end)}'
            else:
                label = f'{_time(job.cursor)} · {job.args[1]:g} m'
            self.note.setText(f'#{job.unit} · {label}  {message}')
        self.sync()
