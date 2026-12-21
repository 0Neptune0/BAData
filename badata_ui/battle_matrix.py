"""Fixed-seed loadout matchups using the same duel engine as the single report."""
from dataclasses import dataclass
import json
from queue import Empty, SimpleQueue
from random import Random
from secrets import randbelow
from threading import Event, Thread

from PySide6.QtCore import QEvent, QSignalBlocker, Qt, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox,
    QGroupBox, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QMessageBox, QProgressBar,
    QPushButton, QScrollArea, QSizePolicy, QSpinBox, QSplitter, QStackedWidget, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from badata.battle.battle_simulation import BattlePreparationCache, BattleUnit, simulate_battle
from badata.battle.dps_mechanics import battle_armor_settings
from badata.i18n.badata_copy_terms import MATCHUP_TITLE
from badata.i18n.i18n import tr
from badata_ui.common.static_copy import caption, combo_captions, refresh_static, static_text
from badata_ui.item_drop import ITEM_MIME_TYPE
from badata_ui.theme import orbit_colors


_RUN = ('开始模拟', 'Run simulation')
_SIDES = (('甲方 · 行', 'A · rows'), ('乙方 · 列', 'B · columns'))
_METRICS = (('甲方胜率', 'A win rate'), ('乙方阵亡平均时刻', 'Mean B elimination time'),
            ('甲方平均剩余 HP', 'Mean A HP left'), ('甲方平均耗弹', 'Mean A rounds used'),
            ('甲方平均净交换点数', 'Mean net points for A'))


def show_battle_matrix(host):
    if host.activate_document('matrix'):
        return host.document('matrix')
    matrix = BattleMatrix(host.dm, host._battle_dialog)
    return host.open_document('matrix', matrix.windowTitle(), matrix, 'matrix')


def _eligible(record):
    return bool(record) and record.get('Type') in (2, 4, 8) and record.get('CategoryType') != 4


def _active_options(dm, uid):
    options = dm.get_unit_option_state(uid)
    return dm.get_default_unit_options(uid) if options is None else options


def unit_picker(dm):
    picker = QComboBox(editable=True)
    picker.setInsertPolicy(QComboBox.NoInsert)
    picker.completer().setFilterMode(Qt.MatchContains)
    picker.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
    picker.setMinimumContentsLength(15)
    for uid, record in dm.id_maps['Units'].items():
        if _eligible(record):
            picker.addItem(f"{record.get('HUDName') or record.get('Name') or ''}  #{uid}", uid)
    picker.setAccessibleName(caption(('单位名称或编号', 'Unit name or ID')))
    return picker


def _label(text='', role='meta'):
    label = QLabel(text)
    label.setProperty('orbit', role)
    label.setTextFormat(Qt.PlainText)
    label.setWordWrap(True)
    label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
    return label


def _display(index, value):
    if value is None:
        return '—'
    if index == 0:
        return f'{value:.1%}'
    if index == 4:
        return f'{value:+.2f}'
    return f'{value:.2f}' + (' s' if index == 1 else '')


@dataclass(frozen=True)
class _Slot:
    unit: BattleUnit
    cost: float | None
    elevation: float
    artwork: dict
    description: str


@dataclass(frozen=True)
class _Plan:
    sides: tuple
    distance: float
    duration: float
    morale: bool
    settings: dict
    seeds: tuple


def _calculate(plan, messages, stop):
    completed = 0
    try:
        for row, left in enumerate(plan.sides[0]):
            for col, right in enumerate(plan.sides[1]):
                cache, paths = BattlePreparationCache(), {}
                wins = kills = losses = shots = 0
                seconds = health = 0.0
                for seed in plan.seeds:
                    if stop.is_set():
                        return
                    result = simulate_battle(left.unit, right.unit, plan.distance, plan.duration, plan.settings,
                                             seed=seed, morale=plan.morale, elevations=(left.elevation, right.elevation),
                                             record_timeline=False, preparation_cache=cache, path_cache=paths)
                    wins += result.winner == 0
                    losses += result.health[0] <= 0
                    if result.health[1] <= 0:
                        kills += 1
                        # CQB ends on the lethal tick and has no later in-flight impacts.
                        seconds += result.defeat_times[1] if result.defeat_times[1] is not None else result.time
                    shots += result.shots[0]
                    health += result.health[0]
                    completed += 1
                    if not completed % 10:
                        messages.put(('progress', completed))
                n = len(plan.seeds)
                exchange = ((kills * right.cost - losses * left.cost) / n
                            if right.cost is not None and left.cost is not None else None)
                values = (wins / n, seconds / kills if kills else None, health / n, shots / n, exchange)
                messages.put(('cell', (row, col, values, wins, kills, losses, completed)))
    except Exception as error:
        messages.put(('error', str(error)))
    finally:
        messages.put(('done', stop.is_set()))


class _RosterGroup(QGroupBox):
    """The whole side, including unused list space, accepts a catalog unit."""

    def __init__(self, matrix, side):
        super().__init__(caption(_SIDES[side]))
        self.matrix = matrix
        self.side = side
        self.setAcceptDrops(True)

    def _payload(self, event):
        mime = event.mimeData()
        if not self.isEnabled() or not mime.hasFormat(ITEM_MIME_TYPE):
            return None
        try:
            data = json.loads(bytes(mime.data(ITEM_MIME_TYPE)))
        except (ValueError, RecursionError):
            return None
        if not isinstance(data, dict) or data.get('data_key') != 'Units':
            return None
        uid, ids = data.get('id'), data.get('options')
        dm = self.matrix.dm
        if type(uid) is not int or not _eligible(dm.id_maps['Units'].get(uid)):
            return None
        if ids is not None:
            options = dm.id_maps.get('Options', {})
            if not isinstance(ids, list) or any(type(i) is not int or i not in options for i in ids):
                return None
        return uid, ids

    def dragEnterEvent(self, event):
        if self._payload(event) is None:
            event.ignore()
            return
        self.setStyleSheet('QGroupBox { border: 1px dashed palette(highlight); }')
        event.acceptProposedAction()

    def dragLeaveEvent(self, event):
        self.setStyleSheet('')
        event.accept()

    def dropEvent(self, event):
        self.setStyleSheet('')
        payload = self._payload(event)
        if payload is not None and self.matrix._drop_unit(self.side, *payload):
            event.acceptProposedAction()
        else:
            event.ignore()


class BattleMatrix(QStackedWidget):
    def __init__(self, dm, owner):
        super().__init__()
        self.dm = dm
        self.setWindowTitle(caption(MATCHUP_TITLE))
        self.trial = None
        self.stop = Event()
        self.destroyed.connect(self.stop.set)
        self.timer = QTimer(self, interval=65)
        self.timer.timeout.connect(self._poll)
        self.slots = ([], [])
        self.lists = []
        self.groups = []
        self.cells = {}
        self.workspace = QScrollArea(widgetResizable=True)
        self.addWidget(self.workspace)
        page = QWidget()
        layout = QVBoxLayout(page)
        heading = QHBoxLayout()
        layout.addLayout(heading)
        title = static_text(QLabel(), MATCHUP_TITLE)
        title.setProperty('orbit', 'title')
        heading.addWidget(title)
        self.header = _label()
        self.header.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        heading.addWidget(self.header, 1)
        self.inputs = QWidget()
        inputs = QVBoxLayout(self.inputs)
        inputs.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.inputs)
        rosters = QHBoxLayout()
        inputs.addLayout(rosters)
        for i, side in enumerate((owner.left, owner.right) if owner is not None else (None, None)):
            group = _RosterGroup(self, i)
            self.groups.append(group)
            rosters.addWidget(group, 1)
            box = QVBoxLayout(group)
            roster = QListWidget()
            roster.setAcceptDrops(False)
            roster.viewport().setAcceptDrops(False)
            roster.setMaximumHeight(roster.fontMetrics().height() * 5 + 8)
            self.lists.append(roster)
            box.addWidget(roster)
            hint = (('拖入单位，添加一行', 'Drop a unit to add a row'),
                    ('拖入单位，添加一列', 'Drop a unit to add a column'))
            box.addWidget(static_text(_label(), hint[i]))
            buttons = QHBoxLayout()
            box.addLayout(buttons)
            add = static_text(QPushButton(autoDefault=False), ('＋ 选择单位与配装', '+ Add loadout'))
            add.clicked.connect(lambda checked=False, index=i: self._choose(index))
            buttons.addWidget(add)
            remove = static_text(QPushButton(autoDefault=False), ('移除', 'Remove'))
            remove.clicked.connect(lambda checked=False, index=i: self._remove(index))
            buttons.addWidget(remove)
            if side is not None and side.unit_id is not None:
                self._add(i, side)
        params = QWidget()
        fields = QHBoxLayout(params)
        fields.setContentsMargins(0, 0, 0, 0)
        parameters = QScrollArea(widgetResizable=True)
        parameters.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        parameters.setWidget(params)
        inputs.addWidget(parameters)
        seed = randbelow(1 << 31) if owner is None or owner.auto_seed.isChecked() else owner.seed.value()
        initial = owner.distance.value() if owner is not None else max(0, dm.dps_target.distance) or 500
        self.distance = QDoubleSpinBox(minimum=0, maximum=50000, value=initial, suffix=' m')
        self.duration = QDoubleSpinBox(minimum=1, maximum=600, value=owner.duration.value() if owner else 120, suffix=' s')
        self.trials = QSpinBox(minimum=1, maximum=10000, value=owner.batch_trials.value() if owner else 200)
        self.seed = QSpinBox(minimum=0, maximum=2147483647, value=seed)
        for label, widget in ((('距离', 'Range'), self.distance), (('时限', 'Limit'), self.duration),
                              (('每格场次', 'Trials/cell'), self.trials), (('种子', 'Seed'), self.seed)):
            title = static_text(QLabel(), label)
            title.setBuddy(widget)
            fields.addWidget(title)
            fields.addWidget(widget)
        self.morale = static_text(QCheckBox(checked=owner.morale.isChecked() if owner else True), '模拟士气')
        fields.addWidget(self.morale)
        parameters.setFixedHeight(params.sizeHint().height() + parameters.horizontalScrollBar().sizeHint().height() + 6)
        actions = QHBoxLayout()
        layout.addLayout(actions)
        self.metric_selector = QComboBox()
        self.metric_selector.setAccessibleName(caption(('显示指标', 'Metric')))
        for pair in _METRICS:
            self.metric_selector.addItem(caption(pair))
        self.metric_selector.currentIndexChanged.connect(self._paint_results)
        actions.addWidget(self.metric_selector)
        self.heatmap = static_text(QPushButton(autoDefault=False), ('查看热力图', 'Heatmap'))
        self.heatmap.clicked.connect(self._show_heatmap)
        actions.addWidget(self.heatmap)
        self.progress = QProgressBar()
        actions.addWidget(self.progress, 1)
        self.run = QPushButton(autoDefault=False)
        self.run.setProperty('orbit', 'primary')
        self.run.clicked.connect(self._start_or_stop)
        actions.addWidget(self.run)
        self.status = _label(role='mono')
        layout.addWidget(self.status)
        body = QSplitter(Qt.Horizontal)
        body.setChildrenCollapsible(False)
        body.setMinimumHeight(215)
        layout.addWidget(body, 1)
        self.table = QTableWidget()
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setAccessibleName(caption(('甲方在行，乙方在列', 'Rows A, columns B')))
        self.table.currentCellChanged.connect(self._selection)
        self.table.cellActivated.connect(self._replay)
        self.table.verticalHeader().setDefaultSectionSize(max(40, self.fontMetrics().height() + 14))
        self.table.horizontalHeader().setMinimumSectionSize(98)
        self.table.verticalHeader().setMaximumSectionSize(215)
        body.addWidget(self.table)
        aside = QWidget()
        aside.setProperty('orbit', 'panel')
        side = QVBoxLayout(aside)
        side.addWidget(static_text(_label(role='heading'), ('已选对抗', 'Selected matchup')))
        scroll = QScrollArea(widgetResizable=True)
        content = QWidget()
        summary = QVBoxLayout(content)
        summary.setContentsMargins(2, 2, 2, 2)
        self.pair = [_label(role='key'), _label(role='mono')]
        for label in self.pair:
            summary.addWidget(label)
        self.readings = []
        for index in range(self.metric_selector.count()):
            row = QHBoxLayout()
            row.addWidget(static_text(_label(), _METRICS[index]), 1)
            value = QLabel('—')
            value.setProperty('orbit', 'key')
            self.readings.append(value)
            row.addWidget(value)
            summary.addLayout(row)
        self.samples = _label()
        summary.addWidget(self.samples)
        summary.addStretch()
        scroll.setWidget(content)
        side.addWidget(scroll, 1)
        self.replay = static_text(QPushButton(autoDefault=False), ('查看首局交战', 'Watch first trial'))
        self.replay.setProperty('orbit', 'primary')
        self.replay.clicked.connect(lambda: self._replay(self.table.currentRow(), self.table.currentColumn()))
        side.addWidget(self.replay)
        body.addWidget(aside)
        body.setSizes([650, 320])
        note = static_text(_label(), (
            '单击查看详情，双击复现首局。胜率计入未决局，阵亡时间仅统计乙方阵亡局。净交换按乙方阵亡点数减甲方阵亡点数，含同归于尽。着色越强表示数值越大，— 表示无样本或缺少价格。',
            'Select for details, double-click for trial one. Win rates include draws. Times use only B deaths. Net points = B losses minus A losses, including mutual losses. Stronger tint indicates a larger value. — means missing cost or no relevant trials.'))
        layout.addWidget(note)
        for field in (self.distance, self.duration, self.trials, self.seed):
            field.valueChanged.connect(self._reset)
        self.morale.toggled.connect(self._reset)
        self.workspace.setWidget(page)
        self._reset()
        self.retranslate_ui()

    def retranslate_ui(self):
        self.setWindowTitle(caption(MATCHUP_TITLE))
        refresh_static(self.workspace)
        rules = self.dm.battle_rules
        self.header.setText(self.dm.data_source_status().splitlines()[0] + ' · ' +
                            ('FA ' + rules.fa_version if rules.is_freedom_arrow else caption(('原版机制', 'Stock rules'))))
        for group, title in zip(self.groups, _SIDES):
            group.setTitle(caption(title))
        combo_captions(self.metric_selector, _METRICS)
        self.metric_selector.setAccessibleName(caption(('显示指标', 'Metric')))
        self.table.setAccessibleName(caption(('甲方在行，乙方在列', 'Rows A, columns B')))
        self.run.setText(tr('停止计算') if self.timer.isActive() else caption(_RUN))
        if self._error is not None:
            self.status.setText(self._error)
        elif self.stop.is_set() and not self.timer.isActive():
            self._stopped()
        else:
            self._progress_text()
        self._selection()
        if self.trial is not None:
            self.trial.retranslate_ui()

    def closeEvent(self, event):
        self.dispose_document()
        super().closeEvent(event)

    def dispose_document(self):
        self.cancel()
        self.timer.stop()
        if self.trial is not None:
            self.trial.dispose()

    def _add(self, side, editor):
        try:
            unit = editor.battle_unit()
        except ValueError as exc:
            QMessageBox.warning(self, self.windowTitle(), tr(str(exc)))
            return False
        options = editor.selected_options()
        dm = self.dm
        cost = dm.compute_unit_config_stats(editor.unit_id, options)[0] if editor.unit().get('Cost') is not None else None
        details = ' / '.join(box.currentText() for box in editor.options) or tr('无改装')
        description = (f'{unit.name} · {details} · {editor.facing.currentText()} · {editor.cover.text()} · '
                       f'{editor.elevation.text()} · {tr("费用")} {cost if cost is not None else "—"}')
        if unit.building:
            form = editor.building_panel.layout()
            description += ' · ' + ' / '.join(form.labelForField(field).text() + ' ' + field.text()
                                                for field in editor.building_panel.findChildren(QDoubleSpinBox))
        if unit.component_damage:
            description += ' · ' + tr('模拟载具部件损坏')
        if unit.require_contact or unit.approach_speed:
            description += ' · ' + tr('开火前需要侦察到目标') + ' ' + tr('开启' if unit.require_contact else '关闭')
            description += f' · {unit.approach_speed:g} m/s'
        self.slots[side].append(_Slot(unit, cost, editor.elevation.value(), dm.get_effective_unit(editor.unit(), options), description))
        item = QListWidgetItem(description)
        item.setToolTip(description)
        self.lists[side].addItem(item)
        self.lists[side].setCurrentItem(item)
        return True

    def _drop_unit(self, index, uid, option_ids):
        from .battle_dialog import _SideEditor

        if self.timer.isActive() or not self.inputs.isEnabled():
            return False
        editor = _SideEditor(self.dm, tr('甲方' if index == 0 else '乙方'), self, preview=False)
        editor.hide()
        try:
            options = (_active_options(self.dm, uid) if option_ids is None else
                       [self.dm.id_maps['Options'][oid] for oid in option_ids])
            editor.set_unit(uid, options)
            if option_ids is not None and {o['Id'] for o in editor.selected_options()} != set(option_ids):
                return False
            if not self._add(index, editor):
                return False
            self._reset()
            self.lists[index].scrollToItem(self.lists[index].currentItem())
            return True
        finally:
            editor.deleteLater()

    def _choose(self, index):
        from .battle_dialog import _SideEditor
        dialog = QDialog(self)
        dialog.setWindowTitle(caption(('选择单位与配装', 'Choose unit and loadout')))
        layout = QVBoxLayout(dialog)
        dm = self.dm
        picker = unit_picker(dm)
        layout.addWidget(picker)
        editor = _SideEditor(dm, tr('甲方' if index == 0 else '乙方'), dialog)
        area = QScrollArea(widgetResizable=True)
        area.setWidget(editor)
        layout.addWidget(area, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        layout.addWidget(buttons)
        def select():
            uid = picker.currentData()
            if uid is not None:
                editor.set_unit(uid, _active_options(dm, uid))
        def confirm():
            if picker.currentIndex() < 0 or picker.currentText() != picker.itemText(picker.currentIndex()):
                picker.showPopup()
                return
            if self._add(index, editor):
                self._reset()
                dialog.accept()
        picker.currentIndexChanged.connect(select)
        buttons.accepted.connect(confirm)
        buttons.rejected.connect(dialog.reject)
        select()
        dialog.resize(500, min(660, self.height()))
        dialog.exec()
        dialog.deleteLater()

    def _remove(self, side):
        row = self.lists[side].currentRow()
        if row >= 0:
            self.slots[side].pop(row)
            self.lists[side].takeItem(row)
            self._reset()

    def _reset(self):
        self._error = None
        self.stop.clear()
        self.cells.clear()
        self.heatmap.setEnabled(False)
        self.table.setCurrentCell(-1, -1)
        self.table.clear()
        self.table.setRowCount(len(self.slots[0]))
        self.table.setColumnCount(len(self.slots[1]))
        for side, roster in enumerate(self.slots):
            for i, slot in enumerate(roster):
                item = QTableWidgetItem(f'{i + 1} · {slot.unit.name}')
                item.setToolTip(slot.description)
                (self.table.setVerticalHeaderItem if side == 0 else self.table.setHorizontalHeaderItem)(i, item)
        self.table.resizeColumnsToContents()
        count = len(self.slots[0]) * len(self.slots[1]) * self.trials.value()
        self.progress.setRange(0, max(count, 1))
        self.progress.setValue(0)
        self.run.setEnabled(bool(count))
        self.run.setText(caption(_RUN))
        self._progress_text()
        self._selection()

    def _progress_text(self):
        rows, cols = map(len, self.slots)
        self.status.setText(caption((
            '{0} 行 × {1} 列 · 已完成 {2}/{3} 格 · 每格 {4:,} 场 · 总计 {5:,} 场 · 种子 {6}',
            '{0} rows × {1} columns · {2}/{3} cells done · {4:,} trials/cell · {5:,} total · seed {6}'
        )).format(rows, cols, len(self.cells), rows * cols, self.trials.value(),
                  rows * cols * self.trials.value(), self.seed.value()))

    def _selection(self):
        row, col = self.table.currentRow(), self.table.currentColumn()
        cell = self.cells.get((row, col))
        self.replay.setEnabled(cell is not None)
        for side, index in enumerate((row, col)):
            slot = self.slots[side][index] if 0 <= index < len(self.slots[side]) else None
            self.pair[side].setText(f'{"AB"[side]}{index + 1} · {slot.description}' if slot else '')
        for i, label in enumerate(self.readings):
            label.setText(_display(i, cell[0][i]) if cell else '—')
        if not cell:
            self.samples.setText(caption(('开始模拟后，选择已完成的单元格查看对战结果。', 'Run the simulation, then select a completed cell to view the matchup.')))
            return
        _, wins, kills, losses = cell
        self.samples.setText(caption((
            '共 {} 场 · 甲胜 {} · 甲阵亡 {} · 乙阵亡 {} · 首局种子 {}',
            '{} trials · A wins {} · A lost {} · B lost {} · first seed {}'
        )).format(len(self.plan.seeds), wins, losses, kills, self.plan.seeds[0]))

    def cancel(self):
        self.stop.set()

    def _stopped(self):
        self.status.setText(caption(('已停止，仅展示完整格子。', 'Stopped. Only finished cells are shown.')))

    def _start_or_stop(self):
        if self.timer.isActive():
            self.cancel()
            self.run.setEnabled(False)
            return
        count = self.progress.maximum()
        if count > 10000 and QMessageBox.question(self, self.windowTitle(), caption((
                '将模拟 {:,} 场，继续吗？', 'Run {:,} trials?')).format(count)) != QMessageBox.Yes:
            return
        self._reset()
        self.plan = _Plan(tuple(map(tuple, self.slots)), self.distance.value(), self.duration.value(),
                          self.morale.isChecked(), dict(battle_armor_settings(self.dm)),
                          tuple(Random(self.seed.value()).sample(range(1 << 31), self.trials.value())))
        self.inputs.setEnabled(False)
        self.run.setText(tr('停止计算'))
        self.messages = SimpleQueue()
        Thread(target=_calculate, args=(self.plan, self.messages, self.stop), daemon=True).start()
        self.timer.start()

    def _poll(self):
        changed = False
        terminal_message = False
        while True:
            try:
                kind, data = self.messages.get_nowait()
            except Empty:
                break
            if kind == 'progress':
                self.progress.setValue(data)
            elif kind == 'cell':
                row, col, *stats, completed = data
                self.cells[row, col] = stats
                self.progress.setValue(completed)
                changed = True
            elif kind == 'error':
                self._error = data
                self.status.setText(data)
                terminal_message = True
            else:
                self.timer.stop()
                self.inputs.setEnabled(True)
                self.run.setEnabled(True)
                self.run.setText(caption(_RUN))
                if data:
                    terminal_message = True
                    self._stopped()
        if changed:
            if not terminal_message:
                self._progress_text()
            self._paint_results()

    def _show_heatmap(self):
        from .charts.telemetry import Plot
        from .charts.telemetry_canvas import Canvas
        if not self.cells:
            return
        dialog = QDialog(self)
        dialog.setWindowTitle(caption(('单位对战热力图', 'Matchup heatmap')))
        layout = QVBoxLayout(dialog)
        selector = QComboBox()
        selector.addItems([caption(pair) for pair in _METRICS])
        selector.setCurrentIndex(self.metric_selector.currentIndex())
        layout.addWidget(selector)
        canvas = Canvas()
        layout.addWidget(canvas, 1)
        text = _label()
        layout.addWidget(text)
        canvas.reading.connect(text.setText)
        cells = self.cells.copy()

        def display(index):
            metric = selector.itemText(index) + (' %' if index == 0 else '')
            chart = Plot('grid', y=metric, source='SIM')
            chart.columns = [f'{i+1} · {slot.unit.name}' for i, slot in enumerate(self.slots[1])]
            for i, slot in enumerate(self.slots[0]):
                values = []
                for j in range(len(chart.columns)):
                    cell = cells.get((i, j))
                    val = cell[0][index] if cell else None
                    values.append(val * 100 if index == 0 and val is not None else val)
                chart.rows.append((f'{i+1} · {slot.unit.name}', values))
            canvas.set_plot(chart)
            text.setText(caption(('已完成格子的快照 · 悬停查看数值', 'Completed cells at open · Hover for values')))

        selector.currentIndexChanged.connect(display)
        display(selector.currentIndex())
        dialog.resize(940, 650)
        dialog.exec()
        dialog.deleteLater()

    def _paint_results(self):
        self.heatmap.setEnabled(bool(self.cells))
        idx = self.metric_selector.currentIndex()
        values = [stats[idx] for stats, *_ in self.cells.values() if stats[idx] is not None]
        lo, hi = (0, 1) if idx == 0 else (min(values, default=0), max(values, default=0))
        colors = orbit_colors()
        base, tint = QColor(colors['sheet']).getRgb()[:3], QColor(colors['key']).getRgb()[:3]
        with QSignalBlocker(self.table):
            for (row, col), (stats, *_) in self.cells.items():
                value = stats[idx]
                item = self.table.item(row, col)
                if item is None:
                    item = QTableWidgetItem()
                    item.setTextAlignment(Qt.AlignCenter)
                    item.setToolTip('\n'.join((self.slots[0][row].description, self.slots[1][col].description)))
                    self.table.setItem(row, col, item)
                item.setText(_display(idx, value))
                weight = 0 if value is None else .05 + .32 * ((value - lo) / (hi - lo) if hi > lo else .5)
                item.setBackground(QColor(*(round(a + (b - a) * weight) for a, b in zip(base, tint))))
                item.setForeground(QColor(colors['ink']))
            if self.cells and self.table.currentRow() < 0:
                self.table.setCurrentCell(*next(iter(self.cells)))
        self._selection()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.StyleChange and getattr(self, 'cells', None):
            self._paint_results()

    def _replay(self, row, col):
        if (row, col) not in self.cells:
            return
        pair = self.plan.sides[0][row], self.plan.sides[1][col]
        from .battle_dialog import BattlePage
        self.trial = BattlePage(self.dm, self)
        self.trial.prepare_example(tuple(slot.unit for slot in pair), self.plan.distance, self.plan.duration,
                                   self.plan.settings, self.plan.seeds[0], self.plan.morale,
                                   tuple(slot.elevation for slot in pair),
                                   '\n'.join((self.dm.data_source_status(), *(slot.description for slot in pair))),
                                   tuple(slot.artwork for slot in pair))
        back = static_text(QPushButton(autoDefault=False), ('返回已选格', 'Back to selection'))
        back.clicked.connect(self._back)
        self.trial.layout().insertWidget(0, back, alignment=Qt.AlignLeft)
        self.trial.single_tabs.setCurrentWidget(self.trial.scene)
        self.addWidget(self.trial)
        self.setCurrentWidget(self.trial)

    def _back(self):
        self.setCurrentWidget(self.workspace)
        self.trial.dispose()
        self.removeWidget(self.trial)
        self.trial.deleteLater()
        self.trial = None
        self.table.setFocus()
