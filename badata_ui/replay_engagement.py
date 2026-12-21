"""Inspect ten seconds of replay evidence without assigning hits or kills."""
from collections import defaultdict
from dataclasses import dataclass
from math import atan2, degrees, hypot, isfinite

from PySide6.QtCore import QObject, QThreadPool, Qt, Signal
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QHBoxLayout, QInputDialog, QLabel,
                               QMessageBox, QPlainTextEdit, QPushButton, QSplitter, QTableWidget,
                               QTableWidgetItem, QVBoxLayout)

from badata.battle.armor_mechanics import ARMOR_KINETIC, ARMOR_HEAT, FLOAT32_MAX, penetration_at_distance
from badata.battle.combat_mechanics import firing_cycle
from badata.i18n.display_formats import replay_time
from badata.i18n.i18n import tr
from badata.replay.replay_scene import ScenePlayback
from badata.replay.replay_spotting_identity import spotting_lifetime
from badata.replay.replay_unit_identity import creation_owner_id, creation_unit_id
from .common.tasks import BackgroundTask, TaskSlot
from .replay_tactics import _MapJob, evaluate_line
from .replay_unit_actions import _matching_catalog, _resolve_options, _t, transfer_unit

_ROW_LIMIT = 500


def _clock(ms):
    return replay_time(ms)


def _sample(event):
    # Terminal packets already removed the entity at their timestamp.
    return event.time_ms - int(event.kind in ('death', 'remove'))


class _Signals(QObject):
    done = Signal(object, str)


class _Poses(BackgroundTask):
    def __init__(self, streams, rows):
        super().__init__(_Signals())
        self.streams = streams
        self.rows = rows

    def run(self):
        frames = {}
        needed = defaultdict(set)
        for event in self.rows:
            ids = needed[_sample(event)]
            ids.add(event.net_id)
            if event.other_net_id is not None:
                ids.add(event.other_net_id)
        try:
            scene = ScenePlayback(self.streams, 0)
            for ms, ids in sorted(needed.items()):
                if self.cancel.is_set():
                    return
                units = scene.advance(ms, cancelled=self.cancel.is_set)
                contained = scene.transport_links().keys() | scene.building_occupants().keys()
                for unit in units:
                    if unit.net_id in ids and unit.net_id not in contained:
                        key = ms, unit.net_id
                        frames[key] = unit if key not in frames else None
        except InterruptedError:
            return
        except (ValueError, OSError) as exc:
            self.events.done.emit(frames, str(exc))
        else:
            self.events.done.emit(frames, '')


def _yaw(rotation):
    if rotation:
        x, y, z, w = rotation
        forward_x = 2 * (x * z + y * w)
        forward_z = w*w + z*z - x*x - y*y
        if hypot(forward_x, forward_z) > 1e-8:
            return f'{degrees(atan2(forward_x, forward_z)) % 360:.1f}°'
    return _t('未知', 'unknown')


@dataclass(frozen=True)
class _Participant:
    net_id: int
    uid: int | None
    options: tuple | None
    weapons: tuple
    pose: object
    name: str

    def describe(self):
        unknown = _t('未知', 'unknown')
        options = unknown if self.options is None else ', '.join(map(str, self.options)) or _t('无', 'none')
        pose = unknown
        if self.pose is not None:
            coords = ', '.join(f'{v:.1f}' for v in self.pose.position)
            pose = f'({coords})  ·  ' + _t('估算朝向 ', 'Estimated yaw ') + _yaw(self.pose.rotation)
        return (f'#{self.net_id}  {self.name}  ·  ID {self.uid if self.uid is not None else unknown}\n'
                + _t('实录配置 ID  ', 'Recorded option IDs  ') + options + '\n'
                + _t('重建位置 XYZ  ', 'Reconstructed XYZ  ') + pose)


def _participant(page, frames, net_id, ms, units):
    key = page._unit_history_index.lifetime_key(net_id, ms)
    pose = frames.get((ms, net_id)) if key is not None else None
    firing = page._firing_index
    life = firing.ammo_lifetime_for(key, ms) if firing is not None and key is not None else None
    identity = life.loadout if life is not None else None
    if identity is not None and identity.conflicted:
        identity = None
    uid = player = None
    if pose is not None:
        try:
            uid, player = creation_unit_id(pose.custom_data), creation_owner_id(pose.custom_data)
        except ValueError:
            identity = None
        if identity and (identity.unit_id != uid or (player is not None and identity.player_id != player)):
            identity = None
    elif identity:
        uid, player = identity.unit_id, identity.player_id
    record = units.get(uid, {})
    name = ' · '.join(filter(None, (page._player_names.get(player), record.get('HUDName') or record.get('Name'))))
    return _Participant(net_id, uid, identity.option_ids if identity else None,
                        life.weapons or () if identity else (), pose, name)


def _theory(source, ammo_id, distance, tables):
    unknown = _t('未知', 'unknown')
    ammo = tables['Ammunitions'].get(ammo_id, {})
    penetration = interval = unknown
    target = ammo.get('ArmorTargeted')
    if target == 0:
        penetration = _t('绕过装甲', 'bypasses armor')
    elif (target in (ARMOR_KINETIC, ARMOR_HEAT) and distance is not None
          and ammo.get('PenetrationAtGroundRange') is not None
          and (target != ARMOR_KINETIC or ammo.get('PenetrationAtMinRange') is not None)):
        value = penetration_at_distance(ammo, distance)
        if isfinite(value) and value < FLOAT32_MAX:
            penetration = f'{value:.2f}'
    mounts = [row for row in source.weapons if ammo_id in (row.ammo_ids or ())]
    if len(mounts) == 1:
        weapon = tables['Weapons'].get(mounts[0].weapon_id)
        if weapon:
            gap = firing_cycle(weapon).gap_after(1)
            if isfinite(gap) and gap > 0:
                interval = f'{gap:.2f} s'
    name = ammo.get('HUDName') or ammo.get('Name') or ''
    return (_t('资料估算 · 弹药 ', 'Catalog estimate · ammo ') + f'#{ammo_id} {name}\n'
            + _t('当前距离穿深 ', 'Penetration at distance ') + penetration
            + _t('  ·  基础伤害 ', '  ·  base damage ') + str(ammo.get('Damage', unknown))
            + _t('\n满弹匣首发后间隔 ', '\nGap after first shot of full magazine ') + interval)


def _simulate(page, participants, distance):
    if len(participants) == 1:
        unit = participants[0]
        transfer_unit(page, 'battle', unit.uid, unit.options)
        return
    match = _matching_catalog(page)
    if not match:
        return
    dm, verified = match
    source = dm.raw_data
    title = _t('模拟交战', 'Simulate engagement')
    setup, assumed = [], []
    for side, unit in zip(('A', 'B'), participants):
        record = dm.id_maps.get('Units', {}).get(unit.uid, {})
        if record.get('Type') not in (2, 4, 8) or record.get('CategoryType') == 4:
            QMessageBox.information(page, title, tr('仅支持地面步兵、载具和直升机。'))
            return
        options = _resolve_options(dm, unit.uid, unit.options) if verified else None
        if options is None:
            assumed.append(side)
            options = dm.get_default_unit_options(unit.uid)
        setup.append((unit.uid, options))
    if distance is None or not 0 <= distance <= 50000:
        distance, ok = QInputDialog.getDouble(page, title, _t(
            '距离未知或超出模拟范围，请填写假设的水平距离（米）', 'Distance unavailable or out of range. Enter a hypothetical horizontal distance (m)'),
            500, 0, 50000, 2)
        if not ok:
            return
    prompt = _t('替换模拟双方和水平距离？', 'Replace both sides and the horizontal distance?')
    prompt += f'\nA  #{participants[0].net_id} → B  #{participants[1].net_id}  ·  {distance:.2f} m'
    if assumed:
        prompt += '\n' + ', '.join(assumed) + _t(' 配置未核实，将假设使用默认配装。', ' unverified. Assume default loadout.')
    prompt += _t('\n保留其他条件，请核对朝向、掩体和高程后自行运行。',
                 '\nOther settings remain. Review facing, cover and elevation before running.')
    if QMessageBox.question(page, title, prompt, QMessageBox.Yes | QMessageBox.Cancel,
                            QMessageBox.Cancel) != QMessageBox.Yes or dm.raw_data is not source:
        return
    battle = page._app_host._open_battle()
    if battle is not None and not battle.set_replay_matchup(*setup, distance):
        QMessageBox.information(battle, title, _t('请等待当前模拟完成。', 'Wait for the current simulation to finish.'))


class _Engagement(QDialog):
    def __init__(self, page, rows, end, title):
        super().__init__(page)
        self.page = page
        self.history = page._unit_history_index
        self.generation = page._replay_generation
        self.slot = TaskSlot(self)
        self.geometry_job = TaskSlot(self)
        self.geometry_error = ''
        self.rows = rows[-_ROW_LIMIT:]
        self.frames = None
        self.participants = []
        self.distance = None
        self.setWindowTitle(title)
        self.resize(940, 540)
        layout = QVBoxLayout(self)
        note = (f'#{rows[0].net_id}   {_clock(max(0, end - 10000))} – {_clock(end)}   '
                + _t('选择发射或被瞄准记录查看候选双方。无法据此认定命中或击毁者。',
                     'Select a shot or targeting record to inspect a possible pair. Hits and kills cannot be attributed.'))
        firing = page._firing_index
        if (self.history.truncated or self.history.stream_error or firing is None
                or firing.coverage_end_ms is None or firing.coverage_end_ms < end):
            note += _t('\n索引不完整，部分事件可能缺失。', '\nPartial index. Some events may be missing.')
        if len(rows) > _ROW_LIMIT:
            note += _t('\n仅显示最近 500 条。', '\nShowing the last 500 records.')
        available = page._replay_catalog is not None or (page._data.freedom_match is None and not page._data.has_freedom_sidecar)
        self.tables = {key: page._database_records(key) if available else {}
                       for key in ('Units', 'Weapons', 'Ammunitions')}
        if not available:
            note += _t('\n缺少匹配资料库，无法估算武器参数。', '\nMatching catalog unavailable. Weapon estimates disabled.')
        label = QLabel(note)
        label.setWordWrap(True)
        layout.addWidget(label)
        split = QSplitter()
        layout.addWidget(split, 1)
        self.table = QTableWidget(len(self.rows), 4)
        self.table.setHorizontalHeaderLabels([_t('时间', 'Time'), _t('实录事件', 'Record'),
                                              _t('关联单位', 'Related'), _t('弹药 / 血量', 'Ammo / HP')])
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setAlternatingRowColors(True)
        split.addWidget(self.table)
        self.detail = QPlainTextEdit(readOnly=True)
        split.addWidget(self.detail)
        split.setSizes([420, 500])
        labels = {'create': _t('创建', 'Created'), 'remove': _t('移除', 'Removed'), 'death': _t('阵亡', 'Death'),
                  'shot': _t('发射', 'Shot'), 'aimed_at': _t('被瞄准', 'Targeted'), 'health_drop': _t('血量下降', 'HP drop')}
        selected = len(self.rows) - 1
        for i, event in enumerate(self.rows):
            related = value = '—'
            if event.other_net_id is not None:
                selected = i
                related = f'#{event.other_net_id}'
            if event.health:
                value = f'{event.health[0]:g} → {event.health[1]:g}'
            elif event.value is not None:
                value = f'#{event.value}'
            for j, text in enumerate((_clock(event.time_ms), labels[event.kind], related, value)):
                self.table.setItem(i, j, QTableWidgetItem(text))
        self.table.resizeColumnsToContents()
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.selectRow(selected)
        self.table.currentCellChanged.connect(self._render)
        footer = QHBoxLayout()
        self.status = QLabel(_t('正在重建位置…', 'Reconstructing positions…'))
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.PlainText)
        footer.addWidget(self.status, 1)
        self.simulate = QPushButton()
        self.simulate.setAutoDefault(False)
        self.simulate.clicked.connect(self.accept)
        footer.addWidget(self.simulate)
        close = QPushButton(_t('关闭', 'Close'))
        close.clicked.connect(self.reject)
        footer.addWidget(close)
        layout.addLayout(footer)
        self._render()
        task = _Poses(page._scene_streams, self.rows)
        self.slot.submit(task, QThreadPool.globalInstance(), [(task.events.done, self._ready)])

    def current(self):
        return self.generation == self.page._replay_generation and self.history is self.page._unit_history_index

    def _ready(self, frames, error):
        if self.slot.finish(self.sender()) is None:
            return
        if not self.current():
            self.reject()
            return
        self.frames = frames
        self.status.setText(error or _t('朝向按局部 +Z 轴估算。水平距离按世界坐标换算，未校验游戏显示口径。',
                                       'Yaw assumes local +Z. Horizontal distance uses world coordinates and may differ from the HUD.'))
        self._render()

    def _terrain(self, source, target, ms):
        page = self.page
        if page._tactics.geometry is None and not self.geometry_error:
            if self.geometry_job.current is None:
                task = _MapJob('los', None, page._data.map_scene, page._scene_streams, page._shell_ground, (source, target))
                self.geometry_job.submit(task, QThreadPool.globalInstance(), [(task.events.ready, self._geometry_ready)])
            return _t('正在加载地形、林地和建筑…', 'Loading terrain, forest and buildings…')
        report = evaluate_line(page, source, target, ms=ms)
        return report if not self.geometry_error else report + '\n' + self.geometry_error

    def _geometry_ready(self, geometry, lines, error):
        if self.geometry_job.finish(self.sender()) is None:
            return
        if not self.current():
            self.reject()
            return
        if self.page._tactics.geometry is None:
            self.page._tactics.geometry = geometry
            if geometry is None:
                self.geometry_error = error or _t('遮挡信息未知。', 'Obstruction information unavailable.')
        self._render()

    def _render(self):
        if not self.current():
            self.reject()
            return
        row = self.table.currentRow()
        if row < 0:
            self.simulate.setEnabled(False)
            return
        event = self.rows[row]
        ms = _sample(event)
        ids = [event.net_id]
        if event.other_net_id is not None:
            ids.append(event.other_net_id)
        if event.kind == 'aimed_at':
            ids.reverse()
        units = self.tables['Units']
        pair = [_participant(self.page, self.frames or {}, net, ms, units) for net in ids]
        lines = [_t('实录来源 ', 'Recorded source ') + event.source + '  ·  ' + _clock(event.time_ms)]
        if event.health:
            lines.append(_t('血量下降 ', 'HP lost ') + f'{event.value:g}')
        if event.kind in ('death', 'remove'):
            lines.append(_t('位置采样于事件前 1 毫秒。', 'Positions sampled 1 ms before the event.'))
        self.distance = None
        if len(pair) == 2:
            a, b = pair
            lines += [_t('A 发射方  ', 'A Shooter  ') + a.describe(), _t('B 瞄准对象  ', 'B Target  ') + b.describe()]
            if a.pose and b.pose:
                p, q = a.pose.position, b.pose.position
                self.distance = hypot(p[0] - q[0], p[2] - q[2])
                lines += [_t('重建水平距离 ', 'Reconstructed horizontal distance ') + f'{self.distance:.2f} m',
                          self._terrain(p, q, event.time_ms)]
            else:
                lines.append(_t('水平距离及地形、林地、建筑遮挡未知。', 'Distance and terrain, forest and building effects unknown.'))
        else:
            lines += [pair[0].describe(), _t('此记录没有已核实的对手。可单独带入该单位，再补全模拟条件。',
                                           'No verified counterpart in this record. Add this unit and complete the setup manually.')]
        if event.kind in ('shot', 'aimed_at'):
            lines.append(_theory(pair[0], event.value, self.distance, self.tables))
        self.detail.setPlainText('\n\n'.join(lines))
        self.participants = pair
        self.simulate.setText(_t('带入双方模拟', 'Simulate pair') if len(pair) == 2 else _t('带入单方模拟', 'Add one side'))
        self.simulate.setEnabled(self.frames is not None and all(p.uid in units for p in pair))


def open_engagement(page, loss):
    title = _t('交战分析', 'Engagement review')
    history = page._unit_history_index
    if history is None or page._scene_streams is None:
        QMessageBox.information(page, title, _t('回放记录流或单位索引不可用。', 'Replay stream or unit index unavailable.'))
        return
    if loss is not None:
        net_id, end = loss
        rows = history.engagement(net_id, end, loss=True)
    else:
        net_id, end = page._selected_unit_id, int(page._position)
        key = page._selected_lifetime
        unit = page._located_unit(net_id)
        if unit is not None:
            seed = page._unit_scene_seed
            key = spotting_lifetime(history, unit, end, seed, page._spotting_checkpoint_lives.get(seed, {}))
        if key is None or key[0] != net_id:
            QMessageBox.information(page, title, _t('当前检查点无法核实该单位的身份，请尝试从阵亡记录进入。',
                                                     'Identity unverified at this checkpoint. Try opening a recorded loss.'))
            return
        end = history.recorded_death(key, end) or end
        rows = history.engagement(net_id, end, key=key)
    if not rows:
        message = _t('这 10 秒内没有可核实的事件。', 'No verified events in this 10-second window.')
        if history.truncated or history.stream_error or history.coverage_end_ms is None or end > history.coverage_end_ms:
            message += _t(' 单位索引不完整。', ' Unit index incomplete.')
        QMessageBox.information(page, title, message)
        return
    dialog = _Engagement(page, rows, end, title)
    accepted = dialog.exec() == QDialog.Accepted
    dialog.slot.dispose()
    dialog.geometry_job.dispose()
    dialog.deleteLater()
    if accepted and dialog.current():
        _simulate(page, dialog.participants, dialog.distance)
