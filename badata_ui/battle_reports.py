"""Interactive reports for batch and range comparisons in the game simulator."""
from dataclasses import dataclass

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout,
                               QAbstractItemView, QCheckBox, QGridLayout, QHeaderView, QHBoxLayout, QLabel, QPushButton, QSizePolicy,
                               QSpinBox, QTableWidget, QTableWidgetItem, QToolButton, QVBoxLayout, QWidget)

from badata.battle import battle_job
from badata_ui.battle_analysis_view import batch_evidence, outcomes, sides
from badata_ui.battle_distance_chart import (BattleDistanceChart, DistanceChartInterval, DistanceChartPoint,
                                              DistanceChartSeries)
from badata_ui.battle_interaction_plots import BatchBattlePlot
from badata.battle.battle_cqc import cqc_settings, is_cqc_scenario
from badata.battle.battle_distance import DEFAULT_TARGET_POINTS
from badata.i18n.i18n import tr


def plain_label(text=''):
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setAlignment(Qt.AlignmentFlag.AlignTop)
    label.setWordWrap(True)
    return label


class DistanceOptions(QDialog):
    def __init__(self, parent, job: battle_job.BattleJob, distance, bounds=None, mode='either'):
        super().__init__(parent)
        self.setWindowTitle(tr('全距离比较'))
        form = QFormLayout(self)
        self.mode = QComboBox()
        for label, key in (('自动：至少一方可交战', 'either'), ('自动：双方可交战', 'mutual'), ('自定义距离', 'custom')):
            self.mode.addItem(tr(label), key)
        self.mode.setCurrentIndex(self.mode.findData(mode))
        form.addRow(tr('扫描范围'), self.mode)
        self.bounds = bounds
        self.start = QDoubleSpinBox(decimals=3, minimum=0, maximum=50000, value=bounds[0] if bounds else 0, suffix=' m')
        self.stop = QDoubleSpinBox(decimals=3, minimum=0, maximum=50000,
                                   value=bounds[1] if bounds else min(50000, max(2000, distance)), suffix=' m')
        form.addRow(tr('起始距离'), self.start)
        form.addRow(tr('结束距离'), self.stop)
        self.mode.currentIndexChanged.connect(self._sync)
        self.density = QComboBox()
        self.density.addItem(tr('按采样点数'), 'points')
        self.density.addItem(tr('按固定步长'), 'step')
        self.points = QSpinBox(minimum=2, maximum=1001, value=DEFAULT_TARGET_POINTS)
        self.step = QDoubleSpinBox(decimals=3, minimum=.001, maximum=50000, value=50, suffix=' m')
        self.density.currentIndexChanged.connect(self._sync)
        form.addRow(tr('采样方式'), self.density)
        form.addRow(tr('均匀采样点数'), self.points)
        form.addRow(tr('距离步长'), self.step)
        self.adaptive = QCheckBox(tr('自适应分配试验'), checked=bounds is None or job.adaptive)
        self.adaptive.setToolTip(tr('启用后先少量试验，再为需要更多证据的采样点追加试验；关闭后每点使用固定试验数。'))
        form.addRow(self.adaptive)
        self.trials = QSpinBox(minimum=1, maximum=10000, value=job.trials)
        self.trials.setEnabled(bounds is None)
        self.trials_label = QLabel()
        self.trials_label.setBuddy(self.trials)
        form.addRow(self.trials_label, self.trials)
        self.adaptive.toggled.connect(self._sync)
        self.reversals = QCheckBox(tr('自动查找候选优势换边'), checked=True)
        self.reversal_budget = QSpinBox(minimum=0, maximum=500, value=16)
        self.reversal_tolerance = QDoubleSpinBox(minimum=.001, maximum=50000, decimals=3, value=5, suffix=' m')
        self.reversals.toggled.connect(self.reversal_budget.setEnabled)
        self.reversals.toggled.connect(self.reversal_tolerance.setEnabled)
        form.addRow(self.reversals)
        self.advanced = QToolButton(text=tr('高级扫描选项'), checkable=True, arrowType=Qt.ArrowType.RightArrow,
                                    toolButtonStyle=Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        form.addRow(self.advanced)
        self.advanced_fields = QWidget()
        advanced_form = QFormLayout(self.advanced_fields)
        advanced_form.setContentsMargins(0, 0, 0, 0)
        advanced_form.addRow(tr('自动补点上限'), self.reversal_budget)
        advanced_form.addRow(tr('目标区间宽度'), self.reversal_tolerance)
        self.advanced.toggled.connect(self.advanced_fields.setVisible)
        self.advanced.toggled.connect(lambda expanded: self.advanced.setArrowType(
            Qt.ArrowType.DownArrow if expanded else Qt.ArrowType.RightArrow))
        form.addRow(self.advanced_fields)
        self.advanced_fields.hide()
        form.addRow(plain_label(tr('固定其他场景参数；自动补入射程边界。全距离比较始终收集轻量诊断。')))
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText(tr('预览扫描计划'))
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)
        self._sync()

    def _sync(self):
        custom = self.mode.currentData() == 'custom'
        self.start.setEnabled(custom)
        self.stop.setEnabled(custom)
        self.points.setEnabled(self.density.currentData() == 'points')
        self.step.setEnabled(not self.points.isEnabled())
        self.trials_label.setText(tr('每点试验上限' if self.adaptive.isChecked() else '每点试验数'))

    def options(self):
        mode = self.mode.currentData()
        if mode == 'custom':
            start, stop = self.start.value(), self.stop.value()
            if self.bounds:
                # Preserve the exact boundary value when the rounded editor value is unchanged.
                start, stop = (original if abs(current - original) <= .0005 else current
                               for current, original in zip((start, stop), self.bounds))
        else:
            start, stop = self.bounds or (None, None)
        return dict(mode=mode, start=start, stop=stop, target_points=self.points.value(),
                    step=self.step.value() if self.step.isEnabled() else None, trials=self.trials.value())


@dataclass(frozen=True)
class _ReportViewState:
    scene: int
    metric: int
    bracket: object
    bounds: tuple | None
    zoom: tuple | None
    confirmations: tuple
    outcome: str | None
    cell: tuple | None
    example: int


class BatchEvidencePanel(QWidget):
    replayRequested = Signal(int, object, int)
    refineRequested = Signal()
    verifyRequested = Signal()
    verifyBracketRequested = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        self.note = plain_label()
        layout.addWidget(self.note)
        self.scene = QComboBox()
        self.scene.setAccessibleName(tr('结果场景'))
        self.scene.setMinimumContentsLength(11)
        self.scene.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.scene.currentIndexChanged.connect(self._select)
        self.metric_selector = QComboBox()
        self.metric_selector.setAccessibleName(tr('图表指标'))
        self.metric_selector.addItem(tr('胜率'))
        self.metric_selector.addItem(tr('配对变化'))
        self.metric_selector.addItem(tr('未开火率'))
        self.metric_selector.addItem(tr('开火但未造成掉血率'))
        self.metric_selector.addItem(tr('场均拦截'))
        layout.addWidget(self.metric_selector)
        self.chart = BattleDistanceChart(hover_overlay=False)
        self.chart.set_axis_labels(tr('水平交战距离'), tr('胜率（%）'), tr('胜率变化（百分点）'))
        self.metric_selector.currentIndexChanged.connect(self._show_metric)
        self.chart.distanceSelected.connect(self._pick_distance)
        layout.addWidget(self.chart, 2)
        self.chart_readout = plain_label()
        self.chart_readout.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.chart_readout.setFixedHeight(2 * self.chart_readout.fontMetrics().lineSpacing() + 4)
        self.chart.distanceHovered.connect(self._update_chart_readout)
        layout.addWidget(self.chart_readout)
        self.scene_label = plain_label()
        scene_row = QHBoxLayout()
        scene_row.addWidget(self.scene_label)
        scene_row.addWidget(self.scene, 1)
        layout.addLayout(scene_row)
        self.scenario_table = QTableWidget(0, 5)
        self.scenario_table.setHorizontalHeaderLabels([tr(k) for k in ('场景', '甲方胜出', '乙方胜出', '未分胜负', '配对变化')])
        self.scenario_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.scenario_table.verticalHeader().hide()
        self.scenario_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.scenario_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.scenario_table.setMaximumHeight(154)
        self.scenario_table.currentCellChanged.connect(self._pick_scene_row)
        layout.addWidget(self.scenario_table)
        self.equipment_detail = plain_label()
        self.equipment_detail.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.equipment_detail.hide()
        layout.addWidget(self.equipment_detail)
        self.batch_plot = BatchBattlePlot()
        self.batch_plot.outcome_selected.connect(lambda label: self._filter_plot(outcomes().index(label)))
        self.batch_plot.cell_selected.connect(lambda row, col: self._filter_plot(transition=(row, col)))
        self.batch_plot.selection_cleared.connect(self._filter_plot)
        self._filter = (None, None)
        self.interval_heading = plain_label(tr('区间证据'))
        self.interval_detail = plain_label()
        self.interval_detail.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.bracket_selector = QComboBox()
        self.bracket_selector.setAccessibleName(tr('区间证据'))
        self.bracket_selector.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.bracket_selector.setMinimumContentsLength(15)
        self.bracket_selector.currentIndexChanged.connect(self._focus_bracket)
        for widget in (self.interval_heading, self.bracket_selector, self.interval_detail):
            layout.addWidget(widget)
        self.actions = QWidget()
        actions = QGridLayout(self.actions)
        actions.setContentsMargins(0, 0, 0, 0)
        self.refine = QPushButton(tr('加密区间'))
        self.verify = QPushButton(tr('用新种子复核当前点'))
        self.back = QPushButton(tr('返回原扫描'))
        self.back.hide()
        actions.addWidget(self.back, 0, 0, 1, 2)
        self.refine.clicked.connect(self.refineRequested)
        self.verify.clicked.connect(self._verify)
        self.verify_point = QPushButton(tr('用新种子复核当前点'))
        self.verify_point.clicked.connect(self.verifyRequested)
        self.verify_point.hide()
        self.reset_zoom = QPushButton(tr('重置缩放'))
        self.reset_zoom.clicked.connect(self._reset_zoom)
        actions.addWidget(self.reset_zoom, 1, 0)
        self.chart.rangeSelected.connect(self._select_range)
        self.drag_bounds = None
        self.refine.setEnabled(False)
        self.verify.setEnabled(False)
        actions.addWidget(self.refine, 1, 1)
        actions.addWidget(self.verify, 2, 0, 1, 2)
        actions.addWidget(self.verify_point, 3, 0, 1, 2)
        layout.addWidget(self.actions)
        self.outcome_heading = plain_label(tr('结局分布'))
        layout.addWidget(self.outcome_heading)
        layout.addWidget(self.batch_plot)
        self.detail = plain_label()
        self.detail.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.detail)
        self.examples = QComboBox()
        self.examples.setAccessibleName(tr('代表局回放'))
        self.examples.setMinimumContentsLength(10)
        self.examples.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.examples.currentIndexChanged.connect(self._enable_replay)
        layout.addWidget(self.examples)
        replay = QHBoxLayout()
        self.base = QPushButton(tr('回放基准'))
        self.alt = QPushButton(tr('回放对照'))
        self.base.clicked.connect(lambda: self._replay(0))
        self.alt.clicked.connect(lambda: self._replay(1))
        replay.addWidget(self.base)
        replay.addWidget(self.alt)
        layout.addLayout(replay)
        layout.addStretch(1)
        self.job = None
        self.scenarios = ()
        self.rows = ()
        self._confirmations = {}
        self._trial_targets = ()
        self._completed_points = frozenset()

    def set_report(self, job: battle_job.BattleJob, scenarios, rows, brackets=()):
        self.job, self.scenarios, self.rows = job, scenarios, rows
        self._brackets = brackets
        self._confirmations = {}
        scan = job.plan is not None
        adaptive = scan and job.adaptive
        self._trial_targets = (job.plan.trial_targets if adaptive else ()) or (job.trials,) * len(scenarios)
        self._completed_points = frozenset(
            i for i, (row, target) in enumerate(zip(rows, self._trial_targets))
            if row and row[0].completed == target > 0
            and (job.alternate is None or (row[1] and row[1].alternate.completed == target)))
        partial_points = frozenset(i for i, row in enumerate(rows)
                                   if row and row[0].completed and i not in self._completed_points)
        self.scene.blockSignals(True)
        self.scene.clear()
        for index, scene in enumerate(scenarios):
            state = '' if index in self._completed_points else (
                ' · ' + tr('部分完成' if index in partial_points else '未运行'))
            location = f'{scene[0]:.12g} m' if scan else f'{scene[0]:.12g} m / {scene[1]:g} s'
            self.scene.addItem(location + state)
            self.scene.setItemData(index, repr(scene[0]) + ' m', Qt.ItemDataRole.ToolTipRole)
        self.scene.blockSignals(False)
        self.chart.setVisible(scan)
        self.chart_readout.setVisible(scan)
        self.scene_label.setText(tr('当前距离' if scan else '场景'))
        self.outcome_heading.setVisible(not scan)
        self.batch_plot.setVisible(not scan)
        self.scenario_table.setVisible(not scan)
        self.scenario_table.blockSignals(True)
        self.scenario_table.setRowCount(0 if scan else len(scenarios))
        if not scan:
            for index, scene in enumerate(scenarios):
                row = rows[index] if index < len(rows) else None
                cells = [f'{scene[0]:g} m / {scene[1]:g} s']
                if row and row[0].completed:
                    base, paired = row[:2]
                    cells.extend(f'{count / base.completed:.1%}' for count in (base.left_wins, base.right_wins, base.undecided))
                    cells.append(tr('{left:+.1f} / {right:+.1f} 个百分点').format(
                        left=paired.difference(0)*100, right=paired.difference(1)*100) if paired else '—')
                else:
                    cells.extend((tr('未运行'), '—', '—', '—'))
                for column, value in enumerate(cells):
                    item = QTableWidgetItem(value)
                    item.setToolTip(value)
                    self.scenario_table.setItem(index, column, item)
        self.scenario_table.blockSignals(False)
        self.actions.setVisible(scan)
        self.back.hide()
        for button in (self.verify, self.refine, self.reset_zoom):
            button.setVisible(scan)
        self.metric_selector.setVisible(scan)
        self.metric_selector.model().item(1).setEnabled(job.alternate is not None)
        self.metric_selector.blockSignals(True)
        self.metric_selector.setCurrentIndex(0)
        self.metric_selector.blockSignals(False)
        done = sum(row[0].completed for row in rows if row)
        count_text = (tr('自适应采样 · 实际完成 {done} 次试验 · 完成采样点 {points}/{total}').format(
            done=done, points=len(self._completed_points), total=len(scenarios)) if adaptive else
            tr('{done}/{total} 次试验').format(done=done, total=len(scenarios) * job.trials))
        note = tr('批次种子：{seed}').format(seed=job.seed) + ' · ' + count_text
        if scan:
            note += '\n' + tr('阴影仅标示采样点的交战资格；连线不代表已计算中间距离。95% 区间按点计算，不是全曲线置信带。')
            if adaptive:
                note += '\n' + tr('自适应加样后的图表区间仅供探索，不具有固定样本的覆盖保证。')
                note += '\n' + tr('自适应搜索中的区间仅供探索；可用新种子独立复核。')
            note += self._set_chart()
            self.chart.set_sample_coverage(self._completed_points, partial_points)
            if not job.plan.intervals:
                note += '\n' + tr('未在采样点发现满足所选模式的开火资格。')
        self.drag_bounds = None
        self.chart.reset_zoom()
        self.bracket_selector.blockSignals(True)
        self.bracket_selector.clear()
        self.bracket_selector.addItem(tr('选择候选优势换边区间…'))
        for bracket in brackets:
            self.bracket_selector.addItem(self._bracket_label(bracket), bracket)
        self.bracket_selector.blockSignals(False)
        self.interval_heading.setVisible(scan)
        self.interval_detail.setVisible(scan)
        self.bracket_selector.setVisible(scan and bool(brackets))
        self.chart.set_reversal_intervals(
            DistanceChartInterval(bracket.lower, bracket.upper,
                                  f'{tr("候选优势换边")} · {self._lineup_name(bracket)}'
                                  if job.alternate is not None else tr('候选优势换边'))
            for bracket in brackets)
        self.note.setText(note)
        self._select(self.scene.currentIndex())

    def capture_view_state(self):
        """Snapshot the current view, to be restored after reinstalling the same report."""
        return _ReportViewState(self.scene.currentIndex(), self.metric_selector.currentIndex(),
                                self.bracket_selector.currentData(), self.drag_bounds, self.chart.zoom_range,
                                tuple(self._confirmations.items()), self.batch_plot.selected_outcome,
                                self.batch_plot.selected_cell, self.examples.currentIndex())

    def restore_view_state(self, state):
        self._confirmations.update(state.confirmations)
        self._refresh_bracket_labels()
        with QSignalBlocker(self.bracket_selector), QSignalBlocker(self.scene):
            index = self.bracket_selector.findData(state.bracket)
            self.bracket_selector.setCurrentIndex(max(0, index))
            self.scene.setCurrentIndex(state.scene)
        self.metric_selector.setCurrentIndex(state.metric)
        self.drag_bounds = state.bounds
        if state.zoom is None:
            self.chart.reset_zoom()
        else:
            self.chart.set_zoom_range(*state.zoom)
        self._select(self.scene.currentIndex())
        if self.job.plan is None and (state.outcome is not None or state.cell is not None):
            if state.cell is not None:
                self.batch_plot.select_cell(*state.cell)
            else:
                self.batch_plot.select_outcome(state.outcome)
            label = self.batch_plot.selected_outcome
            self._filter_plot(outcomes().index(label) if label is not None else None, self.batch_plot.selected_cell)
        if 0 <= state.example < self.examples.count():
            self.examples.setCurrentIndex(state.example)

    def _reset_zoom(self):
        self.bracket_selector.setCurrentIndex(0)
        self.drag_bounds = None
        self.chart.reset_zoom()
        self._show_interval()

    def _select_range(self, start, stop):
        # A manual range replaces the interval selection, not the locked sample.
        with QSignalBlocker(self.bracket_selector):
            self.bracket_selector.setCurrentIndex(0)
        self.drag_bounds = (start, stop)
        self.chart.set_zoom_range(start, stop)
        self._show_interval()

    def _focus_bracket(self, index):
        bracket = self.bracket_selector.itemData(index)
        self.drag_bounds = None if bracket is None else (bracket.lower, bracket.upper)
        if self.drag_bounds is None:
            self.chart.reset_zoom()
        else:
            self.chart.set_zoom_range(*self.drag_bounds)
        self._show_interval()

    @staticmethod
    def _lineup_name(bracket):
        return tr('基准配置' if bracket.lineup == 'baseline' else '对照配置')

    def _bracket_label(self, bracket):
        before, after = (sides() if bracket.lower_sign > 0 else sides()[::-1])
        confirmation = self._confirmations.get(bracket)
        return (f'{self._lineup_name(bracket)} · {bracket.lower:.12g}–{bracket.upper:.12g} m · '
                f'{before} → {after} · {self._confirmation_status(confirmation[0] if confirmation else None)}')

    @staticmethod
    def _confirmation_status(result):
        if result is None:
            return tr('尚未复核')
        if result.lower_interval is None or result.upper_interval is None:
            return tr('复核未完成')
        return tr('复核支持' if result.confirmed else '复核证据不足')

    @staticmethod
    def _interval_text(interval):
        if interval is None:
            return tr('无法估计')
        return tr('{low:+.1f} 至 {high:+.1f} 个百分点').format(low=100*interval[0], high=100*interval[1])

    def confirmation_text(self, result):
        return self._confirmation_status(result) + ' · ' + tr('两端胜率差的同时区间：{left} / {right}').format(
            left=self._interval_text(result.lower_interval), right=self._interval_text(result.upper_interval))

    def _refresh_bracket_labels(self):
        for index in range(1, self.bracket_selector.count()):
            bracket = self.bracket_selector.itemData(index)
            label = self._bracket_label(bracket)
            self.bracket_selector.setItemText(index, label)
            self.bracket_selector.setItemData(index, label, Qt.ItemDataRole.ToolTipRole)

    def apply_confirmation(self, results, seed, *, samples=None, trials=None):
        for result in results:
            bracket = result.bracket
            endpoints = tuple((samples or {}).get(edge) for edge in (bracket.lower, bracket.upper))
            selected = tuple(sample[1 if bracket.lineup == 'baseline' else 2] if sample else None
                             for sample in endpoints)
            self._confirmations[bracket] = (result, seed, selected, trials)
        self._refresh_bracket_labels()
        self._show_interval()

    def _endpoint_line(self, edge, result, trials):
        if result is None or not result.completed:
            return f'{edge!r} m · ' + tr('未运行')
        return tr('{distance} m：甲减乙 {lead:+.1f} 个百分点（{done}/{total} 局；甲胜 {left}，乙胜 {right}，未分胜负 {draw}）').format(
            distance=repr(edge), lead=(result.left_wins - result.right_wins) * 100 / result.completed,
            done=result.completed, total=trials, left=result.left_wins, right=result.right_wins, draw=result.undecided)

    def _show_interval(self):
        if self.job is None or self.job.plan is None:
            self.verify_point.hide()
            return
        bracket = self.bracket_selector.currentData()
        self.verify.setText(tr('用新种子复核两端' if bracket is not None else '用新种子复核当前点'))
        self.verify_point.setVisible(bracket is not None)
        point_ready = self.scene.currentIndex() in self._completed_points
        self.verify.setEnabled(bracket is not None or point_ready)
        self.verify_point.setEnabled(point_ready)
        lines = []
        if bracket is None:
            if self.drag_bounds:
                lines.append(tr('所选范围：{low}–{high} m').format(low=repr(self.drag_bounds[0]), high=repr(self.drag_bounds[1])))
            if self._brackets:
                lines.append(tr('候选优势换边：{count} 段；选择区间查看两端证据。').format(count=len(self._brackets)))
            elif self.job.find_reversals:
                lines.append(tr('已完成的采样点未观察到优势换边；这不排除未采样距离存在换边。'))
            else:
                lines.append(tr('未启用候选优势换边查找。'))
        else:
            edges = bracket.lower, bracket.upper
            lines.append(self._bracket_label(bracket))
            lines.append(tr('搜索样本 · 批次种子：{seed}').format(seed=self.job.seed))
            for edge in edges:
                index = self.job.plan.distances.index(edge)
                row = self.rows[index] if index < len(self.rows) else None
                result = (row[0] if bracket.lineup == 'baseline' else row[1].alternate if row[1] else None) if row else None
                lines.append(self._endpoint_line(edge, result, self._trial_targets[index]))
            lines.append(tr('候选区间只表示两端观测优势方向相反，不推断区间内精确换边距离。'))
            confirmation = self._confirmations.get(bracket)
            if confirmation is not None:
                result, seed, samples, trials = confirmation
                lines.append(tr('独立复核样本 · 批次种子：{seed}').format(seed=seed) + ' · ' + self._confirmation_status(result))
                for edge, sample, interval in zip(edges, samples, (result.lower_interval, result.upper_interval)):
                    endpoint = self._endpoint_line(edge, sample, trials) if trials is not None else f'{edge!r} m'
                    lines.append(endpoint + ' · ' + tr('同时 95% 区间：{interval}').format(interval=self._interval_text(interval)))
        self.interval_detail.setText('\n'.join(lines))

    def _verify(self):
        bracket = self.bracket_selector.currentData()
        if bracket is None:
            self.verifyRequested.emit()
        else:
            self.verifyBracketRequested.emit(bracket)

    def _update_chart_readout(self, hover):
        if self.job is None or self.job.plan is None:
            return
        distance = hover if hover is not None else self.chart.selected_distance
        if distance is None:
            self.chart_readout.clear()
            self.chart_readout.setToolTip('')
            return
        title = tr('预览采样点：{distance} m' if hover is not None else '锁定采样点：{distance} m').format(
            distance=repr(distance))
        metric = self.metric_selector.currentIndex()
        status = self.chart.sample_status(distance)
        if status:
            title += ' · ' + status
        unit = ('%', ' ' + tr('百分点'), '%', '%', '')[max(0, metric)]
        values = []
        for label, point in self.chart.sample_values(distance):
            value = f'{point.value:+.1f}' if metric == 1 else f'{point.value:.1f}'
            if point.lower is not None and point.upper is not None:
                value += f' [{point.lower:.1f}, {point.upper:.1f}]'
            values.append(f'{label}: {value}{unit}')
        index = self.job.plan.distances.index(distance)
        row = self.rows[index] if index < len(self.rows) else None
        if row and row[0].completed:
            count = (tr('{count} 次试验').format(count=row[0].completed) if index in self._completed_points else
                     tr('{done}/{total} 次试验').format(done=row[0].completed, total=self._trial_targets[index]))
            title += ' · ' + count
        body = ' · '.join(values) or tr('此采样点无可绘制数据。')
        text = title + '\n' + body
        self.chart_readout.setText(text)
        self.chart_readout.setToolTip(text)

    def _show_metric(self, index):
        if self.job is None or self.job.plan is None or index < 0:
            return
        if index < 2:
            self.chart.set_data(self.job.plan.distances, *self._rate_series)
            self.chart.set_axis_labels(tr('水平交战距离'), tr('胜率（%）'), tr('胜率变化（百分点）'))
            self.chart.set_delta_view(index == 1)
            self.chart.set_value_range(None)
            self._update_chart_readout(self.chart.hovered_distance)
            return
        metric = ('no_fire', 'no_damage', 'aps_intercepts')[index - 2]
        series = []
        has_cqc = cqc_settings(self.job.settings)
        for lineup in range(2 if self.job.alternate is not None else 1):
            units = (self.job.units, self.job.alternate)[lineup]
            for side, name in enumerate(sides()):
                values = []
                for i, point in enumerate(self.job.plan.points):
                    row = self.rows[i] if i < len(self.rows) else None
                    eligible = point.baseline if lineup == 0 else point.alternate
                    # CQC ammo debits are not projectile launches; omit from fire rates.
                    if ((index < 4 and has_cqc and is_cqc_scenario(units, point.distance))
                            or i not in self._completed_points or len(row) < 3 or not any(eligible)):
                        values.append(None)
                        continue
                    bucket = row[2].lineups[lineup].overall
                    counters = bucket.sides[side]
                    value = getattr(counters, metric)
                    if index == 3:
                        value -= counters.no_fire
                    values.append(DistanceChartPoint(value / bucket.count * (100 if index < 4 else 1)))
                label = (f'{tr(("基准配置", "对照配置")[lineup])} · {name}' if self.job.alternate is not None else name)
                series.append(DistanceChartSeries(label, values))
        self.chart.set_data(self.job.plan.distances, series, (), self._rate_series[2])
        self.chart.set_axis_labels(tr('水平交战距离'), self.metric_selector.itemText(index) + (' (%)' if index < 4 else ''), '')
        self.chart.set_delta_view(False)
        maximum = max((p.value for s in series for p in s.points if p is not None), default=0)
        self.chart.set_value_range(max(1, maximum * 1.1) if index == 4 else None)
        self._update_chart_readout(self.chart.hovered_distance)

    def _set_chart(self):
        job = self.job
        plan = job.plan
        complete = self._completed_points
        series, deltas = [], []
        picks = [[], []]
        for lineup in range(2 if job.alternate is not None else 1):
            for outcome, label in enumerate(outcomes()):
                values = []
                for index, point in enumerate(plan.points):
                    eligible = point.baseline if lineup == 0 else point.alternate
                    if index not in complete or not any(eligible):
                        values.append(None)
                        continue
                    base, pair = self.rows[index][:2]
                    result = base if lineup == 0 else pair.alternate
                    count = (result.left_wins, result.right_wins, result.undecided)[outcome]
                    low, high = result.interval(count)
                    values.append(DistanceChartPoint(100 * count / result.completed, 100 * low, 100 * high))
                    if lineup == 0 and outcome < 2:
                        picks[outcome].append((count / result.completed, point.distance))
                heading = f'{tr(("基准配置", "对照配置")[lineup])} · {label}' if job.alternate is not None else label
                series.append(DistanceChartSeries(heading, values))
        if job.alternate is not None:
            for side, label in enumerate(sides()):
                values = []
                for index, point in enumerate(plan.points):
                    if index in complete and (any(point.baseline) or any(point.alternate)):
                        pair = self.rows[index][1]
                        low, high = pair.interval(side)
                        values.append(DistanceChartPoint(100 * pair.difference(side), 100 * low, 100 * high))
                    else:
                        values.append(None)
                deltas.append(DistanceChartSeries(label, values))
        self._rate_series = (series, deltas, [DistanceChartInterval(start, stop) for start, stop in plan.intervals])
        self._show_metric(0)
        notes = []
        for name, candidates in zip(sides(), picks):
            if candidates:
                rate, distance = max(candidates, key=lambda item: item[0])
                notes.append(tr('{side}已采样最高基准胜率：{rate:.1%} @ {distance:.12g} m').format(
                    side=name, rate=rate, distance=distance))
        return '\n' + ' · '.join(notes) if notes else ''

    def _pick_distance(self, distance):
        if self.job and self.job.plan is not None:
            self.scene.setCurrentIndex(self.job.plan.distances.index(distance))

    def _pick_scene_row(self, row, *_):
        if row >= 0:
            self.scene.setCurrentIndex(row)

    def _filter_plot(self, outcome=None, transition=None):
        self._filter = (outcome, transition)
        self._show_details(self.scene.currentIndex())

    def _show_equipment_comparison(self, index):
        comparison = self.job.equipment_comparison
        self.equipment_detail.setVisible(comparison is not None and index >= 0)
        if comparison is None or index < 0:
            self.equipment_detail.clear()
            return
        job = self.job
        side, base_cost, alt_cost = comparison
        name = sides()[side]
        lines = [tr('装备取舍：{side} · 同一对手 {opponent}').format(side=name, opponent=job.units[1 - side].name),
                 tr('配置费用（基准 → 对照）：{base} → {alt}（{delta:+g}）').format(
                     base=f'{base_cost:g}', alt=f'{alt_cost:g}', delta=alt_cost - base_cost)]
        row = self.rows[index] if index < len(self.rows) else None
        if not row:
            lines.append(tr('未运行'))
        else:
            baseline, pair, analysis = row
            lines.append(tr('同种子已完成 {done}/{total} 对；胜率、均值和比率都按全部已完成对计算（含未分胜负）。').format(
                done=baseline.completed, total=self._trial_targets[index]))
            distance = self.scenarios[index][0]
            has_cqc = cqc_settings(job.settings)
            for label, units, result, lineup in zip(('基准配置', '对照配置'), (job.units, job.alternate),
                                                     (baseline, pair.alternate), analysis.lineups, strict=True):
                bucket = lineup.overall
                totals = bucket.sides[side]
                n = bucket.count
                wins = (result.left_wins, result.right_wins)[side]
                close_quarters = has_cqc and is_cqc_scenario(units, distance)
                lines.append(tr('{lineup} · {model}：胜率 {wins}/{total}（{rate:.1%}），场均剩余生命值 {hp:.2f}').format(
                    lineup=tr(label), model=tr('CQC 近战模型' if close_quarters else '逐发弹道模型'),
                    wins=wins, total=n, rate=wins / n, hp=totals.remaining_hp / n))
                ammo = totals.shots / n
                lines.append(tr('场均弹药扣减 {ammo:.2f} 发 · 未扣弹药 {idle}/{total}（{rate:.1%}）· 不模拟逐发射击'
                                if close_quarters else
                                '场均弹药消耗 {ammo:.2f} 发 · 场均发射 {launches:.2f} 次 · 未开火 {idle}/{total}（{rate:.1%}）').format(
                    ammo=ammo, launches=ammo, idle=totals.no_fire, total=n, rate=totals.no_fire / n))
            lines.append(tr('{side}胜率变化（对照减基准）：{delta:+.1f} 个百分点').format(
                side=name, delta=100 * pair.difference(side)))
        self.equipment_detail.setText('\n'.join(lines))

    def _select(self, index):
        self._filter = (None, None)
        if self.job is not None:
            self._show_equipment_comparison(index)
        if self.job is not None and self.job.plan is None:
            with QSignalBlocker(self.scenario_table):
                self.scenario_table.setCurrentCell(index, 0)
            row = self.rows[index] if 0 <= index < len(self.rows) else None
            counts = None
            if row:
                base = row[0]
                counts = dict(zip(outcomes(), (base.left_wins, base.right_wins, base.undecided)))
            transitions = row[2].transitions if row and len(row) > 2 else None
            self.batch_plot.set_data(counts or dict.fromkeys(outcomes(), 0),
                                     tuple(tuple(cell.count for cell in line) for line in transitions) if transitions else None)
        self._show_details(index)

    def _show_details(self, index):
        if self.job is None:
            return
        self.examples.clear()
        job = self.job
        lines, examples = [], []
        if job.plan is not None:
            self.chart.set_selected_distance(self.scenarios[index][0] if index >= 0 else None)
            self._update_chart_readout(self.chart.hovered_distance)
        if index < 0:
            lines.append(tr('没有完成任何场次。'))
        else:
            if job.plan is not None:
                point = job.plan.points[index]
                for label, eligibility in ((tr('基准配置'), point.baseline), (tr('对照配置'), point.alternate)):
                    if eligibility is not None:
                        lines.append(f'{label} · ' + tr('可用弹药：甲方 {left} · 乙方 {right}').format(
                            left=tr('有' if eligibility[0] else '无'), right=tr('有' if eligibility[1] else '无')))
                if index > 0:
                    previous = job.plan.points[index - 1]
                    if (previous.baseline, previous.alternate) != (point.baseline, point.alternate):
                        lines.append(tr('与前一采样点 {distance:.12g} m 相比，开火资格有变化。').format(distance=previous.distance))
            if index >= len(self.rows) or not self.rows[index] or not self.rows[index][0].completed:
                lines.append(tr('未运行'))
            else:
                base, pair, *diagnostics = self.rows[index]
                target = self._trial_targets[index]
                point_complete = index in self._completed_points
                for label, result in ((tr('基准配置'), base), (tr('对照配置'), pair.alternate if pair else None)):
                    if result is not None and result.completed:
                        lines.append(f'{label} · {result.completed}/{target}')
                        for name, count in zip(outcomes(), (result.left_wins, result.right_wins, result.undecided)):
                            text = f'{name}：{count}/{result.completed} ({count / result.completed:.1%})'
                            if point_complete:
                                low, high = result.interval(count)
                                text += f' · 95% CI {low:.1%}–{high:.1%}'
                            lines.append(text)
                if pair and pair.alternate.completed:
                    lines.extend(('', tr('配对变化')))
                    for side, name in enumerate(sides()):
                        text = tr('{side}胜率变化（对照减基准）：{delta:+.1f} 个百分点').format(
                            side=name, delta=100 * pair.difference(side))
                        if point_complete:
                            low, high = pair.interval(side)
                            text += tr('（配对 95% 区间 {low:+.1f} 至 {high:+.1f} 个百分点）').format(low=100 * low, high=100 * high)
                        lines.append(text)
                if diagnostics and job.plan is not None and point_complete and index - 1 in self._completed_points:
                    previous = self.rows[index - 1]
                    if len(previous) > 2:
                        prior = previous[0]
                        for side, name in enumerate(sides()):
                            before = (prior.left_wins, prior.right_wins)[side] / prior.completed
                            after = (base.left_wins, base.right_wins)[side] / base.completed
                            idle_before = previous[2].lineups[0].overall.sides[side].no_fire / prior.completed
                            idle_after = diagnostics[0].lineups[0].overall.sides[side].no_fire / base.completed
                            lines.append(tr('{side}与前一点相比（基准）：胜率 {win:+.1f} 个百分点，未开火率 {idle:+.1f} 个百分点').format(
                                side=name, win=100 * (after - before), idle=100 * (idle_after - idle_before)))
                if diagnostics:
                    cqc_lineups = tuple(i for i, lineup in enumerate((job.units, job.alternate))
                                        if lineup and cqc_settings(job.settings)
                                        and is_cqc_scenario(lineup, self.scenarios[index][0]))
                    text, examples = batch_evidence(diagnostics[0], outcome=self._filter[0], transition=self._filter[1],
                                                    cqc_lineups=cqc_lineups)
                    lines.extend(('', tr('诊断与代表局'), text))
        for label, seed in examples:
            self.examples.addItem(f'{label} · {seed}', seed)
        if job.plan is not None and index >= 0 and not examples:
            self.examples.addItem(tr('使用批次第一颗种子重跑'), job.seed)
            # Replaced by the real first trial seed by the caller when replay is requested.
            self.examples.setItemData(0, True, Qt.ItemDataRole.UserRole + 1)
        self.detail.setText('\n'.join(lines))
        self.refine.setEnabled(job.plan is not None and len(self.scenarios) > 1 and index >= 0)
        self._show_interval()
        self._enable_replay()

    def _enable_replay(self):
        if self.job is not None:
            available = self.examples.currentIndex() >= 0 and self.scene.currentIndex() >= 0
            self.base.setEnabled(available)
            self.alt.setVisible(self.job.alternate is not None)
            self.alt.setEnabled(available and self.job.alternate is not None)

    def _replay(self, lineup):
        seed = None if self.examples.currentData(Qt.ItemDataRole.UserRole + 1) else self.examples.currentData()
        self.replayRequested.emit(self.scene.currentIndex(), seed, lineup)
