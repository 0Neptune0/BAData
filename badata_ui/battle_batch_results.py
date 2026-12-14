"""Sortable results for fixed-size batches of game scenarios."""
from itertools import zip_longest

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import (QAbstractItemView, QHeaderView, QScrollArea, QTableWidget, QTableWidgetItem,
                               QVBoxLayout, QWidget)

from badata_ui.battle_reports import plain_label
from badata.battle.battle_job import BattleJob
from badata.i18n.i18n import tr


_STATUS = ('未运行', '部分完成', '已完成')
_HEADERS = ('结果场景', '完成状态', '完成 / 计划', '基准甲方胜率', '基准乙方胜率', '基准未分胜负率',
            '对照甲方胜率', '对照乙方胜率', '对照未分胜负率', '甲方变化（百分点）', '乙方变化（百分点）')
_REASONS = {'mutual': '双方同时被消灭', 'no_fire': '双方均未开火',
            'exhausted': '无后续交战事件', 'timeout': '达到时间上限'}
_SIDES = ('甲方', '乙方')
_UNAVAILABLE = '—'


class _NumericItem(QTableWidgetItem):
    def __init__(self, text, value):
        super().__init__(text)
        self.value = value

    def __lt__(self, other):
        # A missing metric is not a zero (especially for signed paired changes).
        return (self.value is not None, self.value) < (other.value is not None, other.value)


def _rates(batch):
    if batch is None:
        return (None, None, None)
    return tuple(count / batch.completed for count in (batch.left_wins, batch.right_wins, batch.undecided))


def _outcome_lines(batch, units, complete):
    total = batch.completed
    for side, unit, wins in zip(_SIDES, units, (batch.left_wins, batch.right_wins)):
        fields = dict(side=tr(side), unit=unit.name, wins=wins, rate=wins / total)
        if complete:
            low, high = batch.interval(wins)
            yield tr('{side} · {unit}：{wins} 胜 · 胜率 {rate:.1%}（95% 区间 {low:.1%}–{high:.1%}）').format(
                **fields, low=low, high=high)
        else:
            yield tr('{side} · {unit}：{wins} 胜 · 已完成场次胜率 {rate:.1%}').format(**fields)
    yield tr('未分胜负：{count} 场（{rate:.1%}）').format(count=batch.undecided, rate=batch.undecided / total)
    if batch.undecided_reasons:
        yield ' · '.join(tr('{reason}：{count} 场').format(reason=tr(_REASONS.get(reason, reason)), count=count)
                         for reason, count in batch.undecided_reasons)


class BatchResultsPanel(QWidget):
    """Present native fixed-batch rows; absent trailing rows were never started."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._details = ()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.table = QTableWidget()
        self.table.setAccessibleName(tr('批量场景结果'))
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table.currentItemChanged.connect(self._show_current_details)
        layout.addWidget(self.table, 1)
        self.details = plain_label()
        self._details_scroll = QScrollArea(widgetResizable=True)
        self._details_scroll.setAccessibleName(tr('所选场景详情'))
        self.details.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse |
                                              Qt.TextInteractionFlag.TextSelectableByKeyboard)
        self._details_scroll.setWidget(self.details)
        layout.addWidget(self._details_scroll, 1)
        self.hide()

    def clear(self):
        """Discard the last snapshot while a fresh job is running."""
        self.hide()
        self._details = ()
        with QSignalBlocker(self.table):
            self.table.setRowCount(0)
        self.details.clear()

    def set_results(self, job: BattleJob, scenarios, results):
        """Display the job's input scenarios and its ordered simulation result prefix.

        Rows may include analysis after (baseline, paired); analysis remains in the
        separate analysis tab. Planned/completed counts are trials (pairs when paired).
        """
        table = self.table
        paired = job.alternate is not None
        headers = _HEADERS if paired else _HEADERS[:6]
        details = []
        with QSignalBlocker(table):
            table.setSortingEnabled(False)
            table.setRowCount(0)
            table.setColumnCount(len(headers))
            table.setHorizontalHeaderLabels([tr(header) for header in headers])
            table.setRowCount(len(scenarios))
            for index, (scene, row) in enumerate(zip_longest(scenarios, results)):
                distance, duration, left_cover, right_cover = scene
                base, comparison = (None, None) if row is None else row[:2]
                done = base.completed if base is not None else 0
                status = 0 if not done else 1 if done < job.trials else 2
                cover = tr('掩体减伤：甲方 {left:g}% · 乙方 {right:g}%').format(left=left_cover, right=right_cover)
                heading = tr('场景 {n}：{distance:g} m / {duration:g} s · {done}/{total}').format(
                    n=index + 1, distance=distance, duration=duration, done=done, total=job.trials)
                values = [(tr('场景 {n}').format(n=index + 1), index), (tr(_STATUS[status]), status),
                          (f'{done:,} / {job.trials:,}', done)]
                rates = _rates(base)
                changes = ()
                if paired:
                    rates += _rates(comparison.alternate if comparison is not None else None)
                    changes = tuple(comparison.difference(side) if comparison is not None else None for side in range(2))
                values.extend((_UNAVAILABLE if rate is None else f'{rate:.1%}', rate) for rate in rates)
                values.extend((_UNAVAILABLE if change is None else f'{change * 100:+.1f}', change) for change in changes)
                for column, (label, value) in enumerate(values):
                    item = _NumericItem(label, value)
                    if column == 0:
                        item.setToolTip(f'{heading}\n{cover}')
                        item.setData(Qt.ItemDataRole.UserRole, index)
                    if column >= 2:
                        item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                    table.setItem(index, column, item)
                details.append(self._scene_details(job, heading, cover, status, base, comparison, changes))
            self._details = tuple(details)
            table.horizontalHeader().setSortIndicator(0, Qt.SortOrder.AscendingOrder)
            table.setSortingEnabled(True)
        if scenarios:
            table.setCurrentCell(0, 0)
        else:
            self.details.clear()
        self.show()

    @staticmethod
    def _scene_details(job, heading, cover, status, base, comparison, changes):
        lines = [heading, cover, tr(_STATUS[status])]
        if not status:
            return '\n'.join(lines)
        complete = status == 2
        lines.extend(('', tr('基准配置'), *_outcome_lines(base, job.units, complete)))
        if comparison is not None:
            lines.extend(('', tr('对照改装'), *_outcome_lines(comparison.alternate, job.alternate, complete), ''))
            for i, (side, change) in enumerate(zip(_SIDES, changes)):
                line = tr('{side}胜率变化（对照减基准）：{delta:+.1f} 个百分点').format(side=tr(side), delta=100 * change)
                if complete:
                    low, high = comparison.interval(i)
                    line += tr('（配对 95% 区间 {low:+.1f} 至 {high:+.1f} 个百分点）').format(low=100 * low, high=100 * high)
                    if low <= 0 <= high:
                        line += ' · ' + tr('区间包含 0，差异方向尚不确定。')
                lines.append(line)
        lines.extend(('', tr('胜率按全部已完成场次计算，含未分胜负；仅代表本次游戏模拟场景。')))
        if complete:
            lines.append(tr('95% 区间只反映抽样误差，不反映模拟器与实际游戏的偏差。'))
            if comparison is not None:
                lines.append(tr('配对区间按同一种子的胜负变化计算；各区间单独解读，未对多个场景作联合调整。'))
        else:
            lines.append(tr('未达到预定场次的场景仅显示样本胜率，不显示置信区间。'))
        return '\n'.join(lines)

    def _show_current_details(self, current, _previous):
        if current is None:
            self.details.clear()
        else:
            scene_item = self.table.item(current.row(), 0)
            self.details.setText(self._details[scene_item.data(Qt.ItemDataRole.UserRole)])
        self._details_scroll.verticalScrollBar().setValue(0)
