"""Explicit, selection-bound checks for a replay in the local library."""
from collections import Counter
from hashlib import sha256
from pathlib import Path

from PySide6.QtCore import QObject, QThreadPool, Qt, Signal, Slot
from badata_ui.common.tasks import BackgroundTask, TaskSlot
from PySide6.QtWidgets import (QComboBox, QDoubleSpinBox, QHBoxLayout, QLabel,
    QPushButton, QSpinBox, QTabWidget, QVBoxLayout, QWidget)

from .match import _Table, _t


class _Result(QObject):
    ready = Signal(object, object, str)


class _Collect(BackgroundTask):
    def __init__(self, row, host):
        super().__init__(_Result())
        manager = getattr(host, 'dm', None)
        if manager is None and host.parentWidget() is not None:
            host = host.parentWidget()
            manager = getattr(host, 'dm', None)
        self.root = getattr(manager, '_table_resource_dir', None) or getattr(manager, 'unity_resource_path', None)
        selector = getattr(host, 'mod_selector', None)
        paths = [getattr(manager, 'mod_dir', None)]
        if selector is not None:
            paths.extend(selector.itemData(i) for i in range(selector.count()))
        self.paths = tuple(p for p in paths if isinstance(p, (str, Path)) and p)
        self.path = Path(row['path'])
        self.digest = row['digest']
        self.result = self.events

    def run(self):
        if self.cancel.is_set():
            return
        try:
            from badata.analytics.deployment_audit import collect
            from badata.replay.source_identity import (
                CONFIRMED_AMMO_DATABASE, CONFIRMED_AMMO_REPLAY, CONFIRMED_AMMO_TABLES, stamp,
            )
            before = stamp(self.path)
            digest = sha256()
            with self.path.open('rb') as stream:
                while chunk := stream.read(1024 * 1024):
                    if self.cancel.is_set():
                        return
                    digest.update(chunk)
            rows = None
            if digest.hexdigest() == self.digest and not self.cancel.is_set():
                source = None
                if self.root:
                    pinned = (self.path.stat().st_size, self.digest) == CONFIRMED_AMMO_REPLAY
                    source = self.root, self.paths, pinned, CONFIRMED_AMMO_DATABASE, CONFIRMED_AMMO_TABLES
                rows = collect(str(self.path), self.cancel.is_set, source=source)
                if stamp(self.path) != before:
                    rows = None
            error = ''
        except Exception as exc:
            rows, error = None, str(exc) or type(exc).__name__
        if not self.cancel.is_set():
            self.result.ready.emit(self.cancel, rows, error)


class AuditPage(QWidget):
    def __init__(self, center):
        super().__init__()
        self.center = center
        self._checks = TaskSlot(self)
        self.digest = None
        self.deployments, self.shots, self.inputs = [], [], {}
        self.loaded = self.checked = False
        layout = QVBoxLayout(self)
        bar = QHBoxLayout()
        layout.addLayout(bar)
        self.player = QComboBox()
        self.player.setMinimumWidth(200)
        bar.addWidget(QLabel(_t('玩家', 'Player')))
        bar.addWidget(self.player)
        bar.addStretch()
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs)
        deployment, visibility = QWidget(), QWidget()
        self.tabs.addTab(deployment, _t('出场与冷却', 'Deployments & cooldowns'))
        self.tabs.addTab(visibility, _t('开火视野', 'Firing visibility'))

        def button(line, label, action):
            widget = QPushButton(label)
            widget.setAutoDefault(False)
            widget.clicked.connect(action)
            line.addWidget(widget)
            return widget

        def message(parent):
            label = QLabel()
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setWordWrap(True)
            parent.addWidget(label)
            return label

        dep = QVBoxLayout(deployment)
        line = QHBoxLayout()
        dep.addLayout(line)
        self.fetch = button(line, _t('刷新出场记录', 'Refresh deployments'), self.start)
        self.stop = button(line, _t('取消', 'Cancel'), self.cancel)
        self.stop.setEnabled(False)
        line.addStretch()
        self.mode = QComboBox()
        self.mode.addItems([_t('阵亡后冷却', 'Cooldown after death'), _t('创建间隔', 'Creation spacing')])
        line.addWidget(self.mode)
        self.dep_msg = message(dep)
        self.models = _Table(_t('玩家', 'Player'), _t('型号', 'Type'), _t('名称', 'Name'),
                             _t('出场数', 'Count'), _t('首条记录', 'First'), _t('周期 (秒)', 'Period (s)'),
                             _t('并行数', 'Slots'), _t('条件冲突', 'Conflicts'), _t('说明', 'Note'))
        dep.addWidget(self.models, 2)
        message(dep).setText(_t('自动周期仅用于阵亡后再购。确认卡组并行数量后应用；可修改周期作手动假设。条件冲突仅供复核。',
            'Automatic periods cover repurchase after death only. Confirm deck slots and apply, or edit the period for a manual scenario. Conflicts require review.'))
        self.source_label = message(dep)
        edit = QHBoxLayout()
        dep.addLayout(edit)
        self.period = QDoubleSpinBox()
        self.period.setDecimals(3)
        self.period.setRange(0, 2147483.647)
        self.period.setSuffix(' s')
        self.slots = QSpinBox()
        self.slots.setRange(0, 1000000)
        self.slots.setSpecialValueText(_t('未指定', 'Unset'))
        edit.addWidget(QLabel(_t('周期', 'Period')))
        edit.addWidget(self.period)
        edit.addWidget(QLabel(_t('并行数量', 'Concurrent slots')))
        edit.addWidget(self.slots)
        self.apply = button(edit, _t('应用假设', 'Apply assumptions'), self.update_check)
        self.reset = button(edit, _t('恢复默认', 'Reset'), self.reset_check)
        edit.addStretch()
        edit.addWidget(QLabel(_t('双击记录跳转', 'Double-click a record to seek')))
        self.times = _Table(_t('出场时间', 'Deployment time'), _t('关联阵亡', 'Recorded death'), _t('核查结果', 'Check result'))
        self.mode.currentIndexChanged.connect(lambda: self.render_models(self.model()))
        dep.addWidget(self.times, 1)
        self.models.currentCellChanged.connect(lambda row, col, old, _: self.select_model() if row != old else None)
        self.models.cellDoubleClicked.connect(lambda i, _: self.jump(self.models.value(i, 4)))
        self.times.cellDoubleClicked.connect(lambda i, col: self.jump(self.times.value(i, 1 if col == 1 else 0)))

        vis = QVBoxLayout(visibility)
        line = QHBoxLayout()
        vis.addLayout(line)
        self.open = button(line, _t('打开所选回放', 'Open selected replay'), lambda: self.jump(0))
        self.inspect = button(line, _t('刷新视野核查', 'Refresh visibility'), self.visibility)
        line.addStretch()
        self.status = QComboBox()
        self.status.addItem(_t('全部状态', 'All statuses'), '')
        self.labels = {'supported': _t('有记录支持', 'Supported'), 'review': _t('待复核', 'Review'),
                       'unknown': _t('未知', 'Unknown')}
        for key, label in self.labels.items():
            self.status.addItem(label, key)
        line.addWidget(self.status)
        self.vis_msg = message(vis)
        self.firing = _Table(_t('时间', 'Time'), _t('玩家', 'Player'), _t('单位', 'Unit'),
                             _t('目标', 'Target'), _t('状态', 'Status'), _t('说明', 'Note'))
        vis.addWidget(self.firing)
        self.firing.cellDoubleClicked.connect(lambda i, _: self.jump(self.firing.value(i, 0), self.firing.value(i, 2)))
        self.player.currentIndexChanged.connect(self.render)
        self.status.currentIndexChanged.connect(self.render_shots)
        self.refresh()

    def current(self):
        rows = self.center.selected()
        return rows[0] if rows and rows[0]['digest'] == self.digest else None

    def refresh(self):
        rows = self.center.selected()
        digest = rows[0]['digest'] if rows else None
        if digest != self.digest or not rows:
            self.cancel()
            self.digest = digest
            self.loaded = self.checked = False
            self.deployments, self.shots, self.inputs = [], [], {}
            self.status.setCurrentIndex(0)
            self.players(reset=True)
            self.render()
        for widget in (self.fetch, self.open, self.inspect):
            widget.setEnabled(bool(rows))

    def hideEvent(self, event):
        self.cancel()
        super().hideEvent(event)

    def jump(self, ms, unit=None):
        if ms is not None and self.current():
            self.center.seek(ms, unit)

    @property
    def job(self):
        return self._checks.current

    def cancel(self):
        if self.job:
            self._checks.cancel()
            self.dep_msg.setText(_t('已取消，请刷新', 'Cancelled. Refresh to retry.'))
            self.stop.setEnabled(False)

    def dispose(self):
        self.cancel()
        self._checks.dispose()

    def start(self):
        row = self.current()
        if self._checks.closed or not row:
            return
        self.cancel()
        self.loaded = False
        self.deployments.clear()
        self.inputs.clear()
        job = _Collect(row, self.center.host)
        self.stop.setEnabled(True)
        try:
            self._checks.submit(job, QThreadPool.globalInstance(), [(job.result.ready, self.done)], priority=-1)
        except RuntimeError as exc:
            self.stop.setEnabled(False)
            self.dep_msg.setText(str(exc))
            return
        self.render_models()

    @Slot(object, object, str)
    def done(self, token, rows, error):
        if self.job is None or token is not self.job.cancel:
            return
        job = self._checks.finish(self.sender())
        if job is None:
            return
        self.stop.setEnabled(False)
        current = self.current()
        if not current or Path(current['path']) != job.path or current['digest'] != job.digest:
            return
        if rows is None:
            self.dep_msg.setText(error or _t('文件已更改，请重新导入', 'File changed; import it again.'))
            return
        self.deployments = rows
        self.loaded = True
        self.players()
        self.render()

    def visibility(self):
        row = self.current()
        self.shots = []
        self.checked = False
        self.render_shots()
        if not row or not self.center.bound(row) or self.center.replay.replay_state().loading:
            self.vis_msg.setText(_t('请先打开所选回放，等待加载完成后刷新。', 'Open the selected replay and refresh after loading finishes.'))
            return
        try:
            from badata.analytics.visibility_audit import collect
            records = collect(self.center.replay.audit_snapshot())
        except Exception as exc:
            self.vis_msg.setText(str(exc) or type(exc).__name__)
            return
        if self.current() and self.center.bound(row):
            self.shots = records
            self.checked = True
            self.players()
            self.render_shots()

    def players(self, reset=False):
        selected = None if reset else self.player.currentData()
        self.names = {str(p['id']): p.get('name') for p in self.center.data.get('players', [])}
        ids = set(self.names) | {r['player'] for r in self.deployments} | {r['player'] for r in self.shots}
        self.player.blockSignals(True)
        self.player.clear()
        self.player.addItem(_t('全部玩家', 'All players'), None)
        for pid in sorted(ids - {None}):
            self.player.addItem(self.name(pid), pid)
        if selected is not None and selected in ids:
            self.player.setCurrentIndex(self.player.findData(selected))
        self.player.blockSignals(False)

    def name(self, pid):
        name = self.names.get(pid)
        return f'{name} · {pid}' if name else pid or '—'

    def render(self):
        self.render_models()
        self.render_shots()

    def render_shots(self):
        player, status = self.player.currentData(), self.status.currentData()
        rows = [(r['ms'], self.name(r['player']), r['unit'], r['target'], self.labels[r['status']], r['note'])
                for r in self.shots if (player is None or r['player'] == player) and (not status or status == r['status'])]
        self.firing.fill(rows, (0,))
        self.vis_msg.setText(_t('请在资料库选择回放', 'Select a replay in the library') if not self.digest else
                             _t('打开回放后刷新视野核查', 'Open the replay and refresh visibility') if not self.checked else
                             _t('当前筛选下无开火记录', 'No firing records for this filter') if not rows else
                             _t('双击跳转 · 记录数 ', 'Double-click to seek · Records: ') + str(len(rows)))

    def source_note(self, row):
        if self.mode.currentIndex() != 0:
            return _t('手动创建间隔', 'Manual spacing')
        message = {
            'matched': _t('BAData · 已匹配原版档案', 'BAData · matched stock profile'),
            'estimate': _t('按当前 BAData 原版档案估算（版本未确认）', 'Estimated from current BAData stock profile (version unverified)'),
            'mod_estimate': _t('按匹配模组与 BAData 基础档案估算', 'Estimated from matching mod and BAData base profile'),
            'unknown': _t('型号、配置或冷却数据未确认', 'Unverified type, options or delay'),
            'disabled': _t('档案规则：阵亡后不恢复名额', 'Profile: slot not restored after death'),
            'mixed': _t('同型号多配置，不合并周期', 'Multiple configurations; no common period'),
            'mismatch': _t('回放与档案未匹配', 'Profile mismatch'),
            'unavailable': _t('缺少配套数据库或游戏配置', 'Missing database or matching game settings'),
        }[row['cooldown_status']]
        applied = self.inputs.get((row['player'], row['type'], 0))
        if applied and applied[0] != (row['cooldown_ms'] or 0):
            message = _t('手动假设 · ', 'Manual scenario · ') + message
        known = sum(d is not None for d in row['deaths'])
        note = f"{message} · {_t('关联阵亡', 'Deaths')} {known}/{row['count']}"
        return note + (_t(' · 出场记录不完整', ' · Partial records') if row['partial'] else '')

    def render_models(self, focus=None):
        player = self.player.currentData()
        self.visible_rows = {}
        rows = []
        for r in self.deployments:
            key = r['player'], r['type']
            if player is not None and key[0] != player:
                continue
            self.visible_rows[self.name(key[0]), key[1]] = r
            period, slots, conflicts = self.assumptions(r)
            if not slots and period:
                result = _t('待确认并行数', 'Confirm slots')
            elif conflicts is None or (self.mode.currentIndex() == 0 and not conflicts and None in r['deaths']):
                result = _t('无法判断', 'Unknown')
            elif not period:
                result = _t('未核查', 'Not checked')
            else:
                result = str(len(conflicts))
            rows.append((self.name(key[0]), key[1], r['name'], r['count'], min(r['times'], default=None),
                         f'{period / 1000:.3f}' if period else None, slots or None, result, self.source_note(r)))
        blocked = self.models.blockSignals(True)
        try:
            self.models.fill(rows, (4,))
            if rows:
                index = next((i for i in range(len(rows)) if focus is not None and
                              self.models.value(i, 0) == self.name(focus['player']) and
                              self.models.value(i, 1) == focus['type']), 0)
                self.models.setCurrentCell(index, 0)
        finally:
            self.models.blockSignals(blocked)
        self.select_model()
        self.dep_msg.setText(_t('请在资料库选择回放', 'Select a replay in the library') if not self.digest else
                             _t('正在读取出场记录…', 'Reading deployments…') if self.job else
                             _t('点击刷新出场记录开始核查', 'Refresh deployments to start') if not self.loaded else
                             _t('当前筛选下无出场记录', 'No deployments for this filter') if not rows else
                             _t('双击型号跳转至首次出场', 'Double-click a type for its first deployment'))

    def model(self):
        i = self.models.currentRow()
        if i >= 0:
            return self.visible_rows.get((self.models.value(i, 0), self.models.value(i, 1)))

    def assumptions(self, row):
        from badata.analytics.deployment_audit import check, death_check
        mode = self.mode.currentIndex()
        key = row['player'], row['type'], mode
        period, slots = self.inputs.get(key, ((row['cooldown_ms'] or 0) if mode == 0 else 0, 0))
        if not slots:
            return period, slots, None
        if mode == 0 and not any(d is not None and d > t for t, d in zip(row['times'], row['deaths'])):
            return period, slots, None
        evaluate = death_check if mode == 0 else check
        return period, slots, evaluate(row, period, slots) if period else []

    def select_model(self):
        row = self.model()
        for widget in (self.apply, self.reset, self.period, self.slots):
            widget.setEnabled(row is not None)
        self.source_label.setText(self.source_note(row) if row else '')
        if row is None:
            self.times.fill([])
            return
        period, slots, conflicts = self.assumptions(row)
        self.period.setValue(period / 1000)
        self.slots.setValue(slots)
        remaining = Counter(conflicts or ())
        rows = []
        # Match the backend's tie order: unknown exits first, then known lives.
        after_death = self.mode.currentIndex() == 0
        pairs = sorted(zip(row['times'], row['deaths']), key=lambda p: (p[0], after_death and p[1] is not None))
        totals = Counter(row['times'])
        incomplete = False
        for ms, death in pairs:
            conflict = remaining[ms] == totals[ms] and remaining[ms] > 0
            totals[ms] -= 1
            if conflict:
                remaining[ms] -= 1
            if conflicts is None:
                status = _t('无法判断', 'Unknown')
            elif not period:
                status = _t('未核查', 'Not checked')
            elif conflict:
                status = _t('条件冲突', 'Conflict')
            elif after_death and (incomplete or death is None):
                status = _t('无法判断', 'Unknown')
            else:
                status = _t('未见冲突', 'No conflict found')
            rows.append((ms, death, status))
            incomplete |= death is None
        self.times.fill(rows, (0, 1))

    def update_check(self, reset=False):
        row = self.model()
        if row is None:
            return
        key = row['player'], row['type'], self.mode.currentIndex()
        if reset:
            self.inputs.pop(key, None)
        else:
            self.inputs[key] = round(self.period.value() * 1000), self.slots.value()
        self.render_models(row)

    def reset_check(self):
        self.update_check(True)
