"""Interactive plots for the fictional battle simulator's result panels."""

from bisect import bisect_left, bisect_right
from collections.abc import Mapping
from math import isfinite
from operator import index as integer_index

from PySide6.QtCore import QPointF, QRectF, QSignalBlocker, QSize, Qt, Signal
from PySide6.QtGui import QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import QComboBox, QLabel, QVBoxLayout, QWidget

from badata.i18n.i18n import get_language, tr
from .chart_exploration import draw_focus_outline
from .chart_legend import ChartLegend
from .theme import chart_axis, chart_bg, chart_grid, chart_orange, chart_series_colors, chart_text


def _text(zh, en):
    # Keep feature-specific copy local; common names still use the app dictionary.
    return en if get_language() == 'en' else zh


def _number(value):
    value = float(value)
    if not isfinite(value) or value < 0:
        raise ValueError('HP and times must be finite and nonnegative')
    return value


def _count(value):
    value = integer_index(value)
    if value < 0:
        raise ValueError('counts must be nonnegative')
    return value


def _samples(values):
    rows = []
    for value in values:
        if value is None or isinstance(value, (int, float)):
            value = (value,)
        rows.append(tuple(None if item is None else _number(item) for item in value))
    width = max((len(row) for row in rows), default=1)
    if width not in (1, 2) or any(not row or (len(row) != width and row != (None,)) for row in rows):
        raise ValueError('supply one or two HP values per sample')
    return tuple(row if len(row) == width else (None,) * width for row in rows)


class _Canvas(QWidget):
    def __init__(self, owner, kind):
        super().__init__(owner)
        self.owner, self.kind = owner, kind
        self.setFocusPolicy(Qt.NoFocus)

    def minimumSizeHint(self):
        lines = {'hp': 10, 'bar': 3, 'matrix': 9}[self.kind]
        return QSize(180, lines * (self.fontMetrics().height() + 3))

    def sizeHint(self):
        return QSize(390, self.minimumSizeHint().height())

    def paintEvent(self, event):
        with QPainter(self) as painter:
            painter.fillRect(self.rect(), chart_bg())
            painter.setFont(self.font())
            self.owner._paint(self, painter)
            if self.hasFocus():
                draw_focus_outline(painter, QRectF(self.rect()).adjusted(2, 2, -2, -2), self.palette())

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and self.owner._click(self, event.position()):
            self.setFocus(Qt.MouseFocusReason)
            event.accept()
        else:
            super().mousePressEvent(event)

    def keyPressEvent(self, event):
        if self.owner._key(self, event.key()):
            event.accept()
        else:
            super().keyPressEvent(event)

    def focusInEvent(self, event):
        super().focusInEvent(event)
        self.update()

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self.update()

    def number(self, value):
        return (self.locale().toString(value) if isinstance(value, int)
                else self.locale().toString(value, 'g', 7))


def _draw_text(canvas, painter, rect, text, alignment=Qt.AlignCenter):
    painter.setPen(chart_text())
    painter.drawText(rect, alignment, canvas.fontMetrics().elidedText(text, Qt.ElideRight, max(0, int(rect.width()))))


def _highlight(painter, rect):
    painter.setBrush(Qt.NoBrush)
    painter.setPen(QPen(chart_orange(), 2))
    painter.drawRect(rect.adjusted(1, 1, -1, -1))


class SingleBattlePlot(QWidget):
    """HP staircases and indexed battle events, with a native step selector.

    Click a timestamp or use Left/Right/Home/End. The selector lists every
    sample, including samples with identical timestamps. Only user selection
    emits ``step_selected``; the optional initial sample can have index -1.
    """

    step_selected = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._hp = self._structure = self._times = self._ids = ()
        self._rows, self._events = {}, {}
        self._selected = None
        self._timed = False
        self._max_hp = 1.0
        self.canvas = _Canvas(self, 'hp')
        self.legend = ChartLegend(self)
        self.step_selector = QComboBox(self)
        self.step_selector.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.step_selector.setMinimumContentsLength(12)
        self.step_selector.activated.connect(self._choose_step)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.canvas, 1)
        layout.addWidget(self.legend)
        layout.addWidget(self.step_selector)
        self.set_data(())

    def set_data(self, hp, structure_hp=None, events=None, *, times=None, step_indices=None):
        """Replace samples and clear selection silently.

        HP is scalar or (side A, side B) per sample; None marks missing data.
        Each optional sequence aligns with HP. Times are nondecreasing seconds;
        without times, the horizontal axis is the zero-based sample ordinal.
        ``step_indices`` supplies unique public signal IDs, default 0..n-1.
        ``events`` maps public IDs to a label or a sequence of labels.
        """
        hp = _samples(hp)
        n = len(hp)
        structure = _samples(structure_hp) if structure_hp is not None else ()
        positions = tuple(map(_number, times)) if times is not None else tuple(range(n))
        ids = tuple(map(integer_index, step_indices)) if step_indices is not None else tuple(range(n))
        rows = {step: row for row, step in enumerate(ids)}
        if ((structure_hp is not None and len(structure) != n) or len(positions) != n
                or len(ids) != n or len(rows) != n):
            raise ValueError('sample sequences must align and step indices must be unique')
        if any(a > b for a, b in zip(positions, positions[1:])):
            raise ValueError('timestamps must be nondecreasing')
        markers = {step: labels if isinstance(labels, str) else ' · '.join(map(str, labels))
                   for step, labels in (events or {}).items() if step in rows}
        self._hp, self._structure = hp, structure
        self._times, self._ids, self._rows = positions, ids, rows
        self._events, self._timed = markers, times is not None
        self._max_hp = max(1.0, max((value for samples in (hp, structure) for row in samples
                                    for value in row if value is not None), default=0.0))
        self.canvas.setAccessibleName(_text('战斗生命值图', 'Battle HP chart'))
        self.canvas.setFocusPolicy(Qt.StrongFocus if n else Qt.NoFocus)
        self.step_selector.setAccessibleName(_text('选择战斗步骤', 'Select battle step'))
        self.step_selector.setEnabled(bool(n))
        with QSignalBlocker(self.step_selector):
            self.step_selector.clear()
            self.step_selector.addItem(_text('选择战斗步骤…', 'Select battle step…'))
            for row in range(n):
                self.step_selector.addItem(self._description(row))
        self._refresh_legend()
        self.select_step(None)

    @property
    def selected_step(self):
        return self._selected

    def select_step(self, index):
        """Highlight a public index without emitting, or clear if absent."""
        self._selected = index if index in self._rows else None
        row = self._rows.get(self._selected)
        with QSignalBlocker(self.step_selector):
            self.step_selector.setCurrentIndex(0 if row is None else row + 1)
        detail = '' if row is None else self._description(row)
        self.canvas.setAccessibleDescription(detail)
        self.step_selector.setToolTip(detail)
        self.canvas.update()

    def _choose_step(self, control_index):
        self._activate(self._ids[control_index - 1] if control_index else None)

    def _activate(self, step):
        if step != self._selected:
            self.select_step(step)
            if step is not None:
                self.step_selected.emit(step)

    def _series(self):
        sides = (tr('甲方'), tr('乙方'))
        for samples, base, structure in ((self._hp, 0, False), (self._structure, 2, True)):
            if samples:
                for side, values in enumerate(zip(*samples)):
                    if any(value is not None for value in values):
                        name = _text('建筑 HP', 'Structure HP') if structure else 'HP'
                        if len(samples[0]) > 1:
                            name = f'{sides[side]} {name}'
                        yield values, name, base + side, structure

    def _description(self, row):
        step = self._ids[row]
        title = (_text('初始', 'Initial') if step == -1 else
                 _text('步骤 {n}', 'Step {n}').format(n=self.canvas.number(step)))
        if self._timed:
            title += f' ({self.canvas.number(self._times[row])} s)'
        parts = [title]
        for samples, structure in ((self._hp, False), (self._structure, True)):
            if samples:
                for side, value in enumerate(samples[row]):
                    if value is not None:
                        label = _text('建筑 HP', 'Structure HP') if structure else 'HP'
                        if len(samples[row]) > 1:
                            label = f'{tr(("甲方", "乙方")[side])} {label}'
                        parts.append(f'{label}: {self.canvas.number(value)}')
        if self._events.get(step):
            parts.append(self._events[step])
        return ' · '.join(parts)

    def _refresh_legend(self):
        colors = chart_series_colors()
        entries = [(name, colors[color], 'dash' if structure else 'line')
                   for _, name, color, structure in self._series()]
        if any(self._events.values()):
            entries.append((_text('事件', 'Event'), chart_orange(), 'diamond'))
        self.legend.set_entries(entries)
        self.legend.setVisible(bool(entries))

    def changeEvent(self, event):
        super().changeEvent(event)
        # The canvas reads the theme at paint time; the shared legend stores colors.
        if hasattr(self, 'legend'):
            self._refresh_legend()

    def _plot_rect(self):
        fm = self.canvas.fontMetrics()
        padding = max((fm.horizontalAdvance(self.canvas.number(x)) / 2 + 5
                       for x in self._times[::max(1, len(self._times) - 1)]), default=0)
        return QRectF(self.canvas.rect()).adjusted(
            max(padding, fm.horizontalAdvance(self.canvas.number(self._max_hp)) + 14),
            fm.height() + 12, -max(14, padding), -2 * fm.height() - 12,
        )

    def _x_limits(self):
        first, last = self._times[0], self._times[-1]
        return (first, last) if first != last else (first - 0.5, first + 0.5)

    def _x(self, rect, value):
        first, last = self._x_limits()
        return rect.left() + rect.width() * ((value - first) / (last - first))

    def _y(self, rect, value):
        return rect.bottom() - rect.height() * (value / self._max_hp)

    def _markers_at(self, start, end, rect):
        y = rect.top() - 8
        for row in range(start, end):
            if self._events.get(self._ids[row]):
                yield row, QPointF(self._x(rect, self._times[row]), y)
                y = max(6, y - 9)

    def _paint(self, canvas, painter):
        rect = self._plot_rect()
        if not self._times or not rect.isValid():
            _draw_text(canvas, painter, QRectF(canvas.rect()), _text('暂无生命值数据', 'No HP samples'))
            return
        fm = canvas.fontMetrics()
        for value in (0, self._max_hp / 2, self._max_hp):
            y = self._y(rect, value)
            painter.setPen(chart_grid())
            painter.drawLine(QPointF(rect.left(), y), QPointF(rect.right(), y))
            _draw_text(canvas, painter, QRectF(3, y - fm.height() / 2, rect.left() - 8, fm.height()),
                       canvas.number(value), Qt.AlignRight | Qt.AlignVCenter)
        painter.setPen(chart_axis())
        painter.drawLine(rect.bottomLeft(), rect.bottomRight())
        painter.drawLine(rect.bottomLeft(), rect.topLeft())
        ticks = dict.fromkeys((self._times[0], self._times[-1]))
        for value in ticks:
            x = self._x(rect, value)
            width = fm.horizontalAdvance(canvas.number(value)) + 2
            _draw_text(canvas, painter, QRectF(x - width / 2, rect.bottom() + 4, width, fm.height()),
                       canvas.number(value))
        _draw_text(canvas, painter, QRectF(0, rect.bottom() + fm.height() + 5, canvas.width(), fm.height()),
                   _text('时间 (s)', 'Time (s)') if self._timed else _text('样本 (从 0 开始)', 'Sample (zero-based)'))
        painter.setRenderHint(QPainter.Antialiasing)
        selected = self._rows.get(self._selected)
        if selected is not None:
            x = self._x(rect, self._times[selected])
            painter.setPen(QPen(chart_orange(), 1.5, Qt.DotLine))
            painter.drawLine(QPointF(x, rect.top()), QPointF(x, rect.bottom()))
        colors = chart_series_colors()
        for values, _, color, structure in self._series():
            pen = QPen(colors[color], 2.2, Qt.DashLine if structure else Qt.SolidLine)
            painter.setPen(pen)
            path = QPainterPath()
            previous = None
            points = []
            for when, value in zip(self._times, values):
                if value is None:
                    previous = None
                    continue
                point = QPointF(self._x(rect, when), self._y(rect, value))
                if previous is None:
                    path.moveTo(point)
                    points.append(point)
                else:
                    path.lineTo(point.x(), previous.y())
                    path.lineTo(point)
                previous = point
            painter.drawPath(path)
            if points:
                painter.drawPoints(QPolygonF(points))
            if selected is not None and values[selected] is not None:
                painter.setBrush(chart_bg())
                painter.drawEllipse(QPointF(self._x(rect, self._times[selected]), self._y(rect, values[selected])), 4, 4)
        painter.setPen(QPen(chart_orange(), 1.3))
        for timestamp in dict.fromkeys(self._times[self._rows[step]] for step in self._events):
            for row, point in self._markers_at(bisect_left(self._times, timestamp), bisect_right(self._times, timestamp), rect):
                painter.setBrush(chart_bg() if row == selected else chart_orange())
                x, y = point.x(), point.y()
                painter.drawPolygon(QPolygonF([QPointF(x - 4, y), QPointF(x, y - 4),
                                               QPointF(x + 4, y), QPointF(x, y + 4)]))

    def _click(self, canvas, point):
        rect = self._plot_rect()
        if not self._times or not rect.isValid() or not rect.adjusted(-5, -rect.top(), 5, 0).contains(point):
            return False
        first, last = self._x_limits()
        when = first + min(1, max(0, (point.x() - rect.left()) / rect.width())) * (last - first)
        right = bisect_left(self._times, when)
        nearest = min((max(0, right - 1), min(right, len(self._times) - 1)),
                      key=lambda row: abs(self._times[row] - when))
        timestamp = self._times[nearest]
        start, end = bisect_left(self._times, timestamp), bisect_right(self._times, timestamp)
        if start + 1 < end:
            if point.y() < rect.top():
                markers = tuple(self._markers_at(start, end, rect))
                if markers:
                    nearest = min(markers, key=lambda marker: abs(marker[1].y() - point.y()))[0]
            else:
                def distance(row):
                    values = (*self._hp[row], *(self._structure[row] if self._structure else ()))
                    return min((abs(point.y() - self._y(rect, value)) for value in values if value is not None),
                               default=float('inf'))
                nearest = min(range(start, end), key=distance)
        self._activate(self._ids[nearest])
        return True

    def _key(self, canvas, key):
        if not self._ids:
            return False
        row = self._rows.get(self._selected)
        last = len(self._ids) - 1
        if key == Qt.Key_Left:
            row = last if row is None else max(0, row - 1)
        elif key == Qt.Key_Right:
            row = 0 if row is None else min(last, row + 1)
        elif key == Qt.Key_Home:
            row = 0
        elif key == Qt.Key_End:
            row = last
        else:
            return False
        self._activate(self._ids[row])
        return True


class BatchBattlePlot(QWidget):
    """Count-proportional stacked outcomes and a baseline × alternate matrix.

    Matrices have baseline rows and alternate columns. Area of each bar
    segment is proportional to its outcome's count; matrix tiles are equally
    sized, with heat intensity relative to the largest *count*. Selection of
    an outcome or cell is mutually exclusive. Companion selection and canvas
    navigation emit the same filter signals; programmatic methods are silent.
    """

    outcome_selected = Signal(str)
    cell_selected = Signal(int, int)
    selection_cleared = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._outcomes = {}
        self._counts = self._labels = None
        self._filter = None
        self._options = ()
        self.outcome_canvas = _Canvas(self, 'bar')
        self.matrix_canvas = _Canvas(self, 'matrix')
        self.legend = ChartLegend(self)
        self.filter_selector = QComboBox(self)
        self.filter_selector.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.filter_selector.setMinimumContentsLength(12)
        self.filter_selector.activated.connect(lambda row: self._activate(self._options[row]))
        self.filter_feedback = QLabel(self)
        self.filter_feedback.setTextFormat(Qt.PlainText)
        self.filter_feedback.setWordWrap(True)
        self._matrix_title = QLabel(tr('同种子结果转移（基准 → 对照）'), self)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.outcome_canvas)
        layout.addWidget(self.legend)
        layout.addWidget(self._matrix_title)
        layout.addWidget(self.matrix_canvas, 1)
        layout.addWidget(self.filter_selector)
        layout.addWidget(self.filter_feedback)
        self.set_data({})

    def set_data(self, outcomes: Mapping[str, int], paired_counts=None, *, matrix_labels=None):
        """Replace counts and clear selection silently. None hides the matrix.

        Supply three matrix axis labels in the same order as both axes; by
        default the three outcome mapping keys are used in insertion order.
        """
        outcomes = {str(label): _count(value) for label, value in outcomes.items()}
        labels = tuple(map(str, matrix_labels)) if matrix_labels is not None else tuple(outcomes)
        counts = None if paired_counts is None else tuple(tuple(map(_count, row)) for row in paired_counts)
        if counts is not None and (len(counts) != 3 or any(len(row) != 3 for row in counts) or len(labels) != 3):
            raise ValueError('the paired matrix requires three rows, columns and labels')
        self._outcomes, self._counts, self._labels = outcomes, counts, labels
        self._matrix_title.setText(tr('同种子结果转移（基准 → 对照）'))
        self._matrix_title.setWordWrap(True)
        self._matrix_title.setVisible(counts is not None)
        self.matrix_canvas.setVisible(counts is not None)
        self.matrix_canvas.setFocusPolicy(Qt.NoFocus if counts is None else Qt.StrongFocus)
        self.outcome_canvas.setFocusPolicy(Qt.StrongFocus if outcomes else Qt.NoFocus)
        self.outcome_canvas.setAccessibleName(_text('结局计数柱', 'Outcome count bar'))
        self.matrix_canvas.setAccessibleName(self._matrix_title.text())
        self.filter_selector.setAccessibleName(_text('筛选批量结果', 'Filter batch results'))
        options = [None, *(('outcome', label) for label in outcomes)]
        if counts is not None:
            options.extend(('cell', row, col) for row in range(3) for col in range(3))
        self._options = tuple(options)
        with QSignalBlocker(self.filter_selector):
            self.filter_selector.clear()
            for option in options:
                self.filter_selector.addItem(self._description(option))
        self.filter_selector.setEnabled(len(options) > 1)
        self._refresh_legend()
        self._select(None)

    @property
    def selected_outcome(self):
        return self._filter[1] if self._filter and self._filter[0] == 'outcome' else None

    @property
    def selected_cell(self):
        return self._filter[1:] if self._filter and self._filter[0] == 'cell' else None

    def select_outcome(self, label):
        """Highlight an outcome silently, or clear if absent."""
        self._select(('outcome', label) if label in self._outcomes else None)

    def select_cell(self, row, column=None):
        """Highlight a zero-based matrix cell silently, or clear if absent."""
        option = 'cell', row, column
        self._select(option if option in self._options else None)

    def _select(self, option):
        self._filter = option
        with QSignalBlocker(self.filter_selector):
            self.filter_selector.setCurrentIndex(self._options.index(option))
        self.outcome_canvas.setAccessibleDescription(
            self._description(option) if self.selected_outcome is not None else
            ' · '.join(self._description(('outcome', label)) for label in self._outcomes))
        self.matrix_canvas.setAccessibleDescription(
            self._description(option) if self.selected_cell is not None else self._matrix_title.text())
        description = self._description(option)
        self.filter_selector.setToolTip(description)
        self.filter_feedback.setText(tr('诊断筛选：{selection}').format(selection=description))
        self.filter_feedback.setVisible(bool(self._outcomes))
        self.outcome_canvas.update()
        self.matrix_canvas.update()

    def _activate(self, option):
        if option == self._filter:
            return
        self._select(option)
        if option is None:
            self.selection_cleared.emit()
        elif option[0] == 'outcome':
            self.outcome_selected.emit(option[1])
        else:
            self.cell_selected.emit(*option[1:])

    def _description(self, option):
        if option is None:
            return _text('全部结果（清除筛选）', 'All results (clear filter)')
        if option[0] == 'outcome':
            label = option[1]
            return f'{label}: {self.outcome_canvas.number(self._outcomes[label])}'
        _, row, column = option
        value = self.matrix_canvas.number(self._counts[row][column])
        return f'{self._labels[row]} → {self._labels[column]}: {value}'

    def _refresh_legend(self):
        colors = chart_series_colors()
        self.legend.set_entries([(self._description(('outcome', label)), colors[i % len(colors)], 'area')
                                 for i, label in enumerate(self._outcomes)])
        self.legend.setVisible(bool(self._outcomes))

    def changeEvent(self, event):
        super().changeEvent(event)
        if hasattr(self, 'legend'):
            self._refresh_legend()

    def _bar_rect(self):
        fm = self.outcome_canvas.fontMetrics()
        return QRectF(self.outcome_canvas.rect()).adjusted(7, 7, -7, -fm.height() - 9)

    def _segments(self):
        rect = self._bar_rect()
        total = sum(self._outcomes.values())
        start = 0
        if total and rect.isValid():
            for i, (label, value) in enumerate(self._outcomes.items()):
                if value:
                    x = rect.left() + rect.width() * (start / total)
                    start += value
                    end = rect.left() + rect.width() * (start / total)
                    yield i, label, QRectF(x, rect.top(), end - x, rect.height())

    def _matrix_rect(self):
        fm = self.matrix_canvas.fontMetrics()
        left = min(max((fm.horizontalAdvance(label) for label in self._labels), default=0) + 13,
                   self.matrix_canvas.width() / 3)
        return QRectF(self.matrix_canvas.rect()).adjusted(left, fm.height() + 8, -7, -7)

    def _cells(self):
        if self._counts is not None:
            rect = self._matrix_rect()
            if rect.isValid():
                w, h = rect.width() / 3, rect.height() / 3
                for row in range(3):
                    for col in range(3):
                        yield row, col, QRectF(rect.left() + col * w, rect.top() + row * h, w, h)

    def _paint(self, canvas, painter):
        colors = chart_series_colors()
        if canvas.kind == 'bar':
            rect = self._bar_rect()
            total = sum(self._outcomes.values())
            if not total:
                _draw_text(canvas, painter, QRectF(canvas.rect()), _text('暂无已完成局', 'No completed runs'))
                return
            for i, label, segment in self._segments():
                painter.fillRect(segment, colors[i % len(colors)])
                if self.selected_outcome == label:
                    if segment.width() < 10:
                        segment = QRectF(segment.center().x() - 5, segment.top(), 10, segment.height())
                    _highlight(painter, segment)
                    painter.setPen(QPen(chart_text(), 1.2))
                    painter.drawLine(segment.bottomLeft(), segment.bottomRight())
            _draw_text(canvas, painter, QRectF(0, rect.bottom() + 3, canvas.width(), canvas.fontMetrics().height()),
                       _text('已完成：{n}', 'Completed: {n}').format(n=canvas.number(total)))
        elif self._counts is not None:
            fm = canvas.fontMetrics()
            max_count = max(map(max, self._counts)) or 1
            for row, col, cell in self._cells():
                count = self._counts[row][col]
                swatch = colors[0]
                swatch.setAlpha(round(120 * (count / max_count)))
                painter.fillRect(cell, swatch)
                painter.setPen(chart_grid())
                painter.setBrush(Qt.NoBrush)
                painter.drawRect(cell)
                _draw_text(canvas, painter, cell, canvas.number(count))
                if self.selected_cell == (row, col):
                    _highlight(painter, cell)
                if row == 0:
                    _draw_text(canvas, painter, QRectF(cell.left(), 4, cell.width(), fm.height()), self._labels[col])
                if col == 0:
                    _draw_text(canvas, painter, QRectF(4, cell.top(), cell.left() - 9, cell.height()),
                               self._labels[row], Qt.AlignRight | Qt.AlignVCenter)

    def _click(self, canvas, point):
        options = ((('outcome', label), rect) for _, label, rect in self._segments()) if canvas.kind == 'bar' else (
            (('cell', row, col), rect) for row, col, rect in self._cells())
        for option, rect in options:
            if rect.contains(point):
                self._activate(option)
                return True
        return False

    def _key(self, canvas, key):
        if key == Qt.Key_Escape:
            self._activate(None)
            return True
        if canvas.kind == 'bar' and self._outcomes:
            labels = tuple(self._outcomes)
            index = labels.index(self.selected_outcome) if self.selected_outcome in self._outcomes else None
            if key == Qt.Key_Left:
                index = len(labels) - 1 if index is None else max(0, index - 1)
            elif key == Qt.Key_Right:
                index = 0 if index is None else min(len(labels) - 1, index + 1)
            elif key == Qt.Key_Home:
                index = 0
            elif key == Qt.Key_End:
                index = len(labels) - 1
            else:
                return False
            self._activate(('outcome', labels[index]))
            return True
        if canvas.kind == 'matrix' and self._counts is not None:
            row, col = self.selected_cell or (0, 0)
            if key == Qt.Key_Home:
                row, col = 0, 0
            elif key == Qt.Key_End:
                row, col = 2, 2
            else:
                delta = {Qt.Key_Left: (0, -1), Qt.Key_Right: (0, 1), Qt.Key_Up: (-1, 0), Qt.Key_Down: (1, 0)}.get(key)
                if delta is None:
                    return False
                if self.selected_cell is not None:
                    row = min(2, max(0, row + delta[0]))
                    col = min(2, max(0, col + delta[1]))
            self._activate(('cell', row, col))
            return True
        return False
