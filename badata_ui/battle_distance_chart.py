"""Selectable distance chart for fictional battle outcome and paired-delta data."""

from bisect import bisect_left, bisect_right
from collections.abc import Sequence
from dataclasses import dataclass
from math import floor, isfinite, log10

from PySide6.QtCore import QEvent, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QApplication, QSizePolicy, QWidget

from badata.i18n.i18n import tr
from .chart_exploration import draw_focus_outline
from .chart_legend import ChartLegend
from .theme import (chart_axis, chart_bg, chart_error, chart_grid, chart_hover_bg, chart_hover_text,
                    chart_orange, chart_series_colors, chart_text, chart_tick)


@dataclass(frozen=True)
class DistanceChartPoint:
    """One estimate and its optional lower/upper whisker endpoints."""

    value: float
    lower: float | None = None
    upper: float | None = None
    break_before: bool = False


@dataclass(frozen=True)
class DistanceChartSeries:
    """Points aligned with the distance grid. None breaks the curve."""

    label: str
    points: Sequence[DistanceChartPoint | None]


@dataclass(frozen=True)
class DistanceChartInterval:
    """Exact endpoints of an eligibility span or a candidate reversal range."""

    start: float
    end: float
    label: str = ''


_LINE_STYLES = (Qt.SolidLine, Qt.DashLine, Qt.DotLine)
_LEGEND_STYLES = ('line', 'dash', 'dot')
_TRACK_HEIGHT = 12
_COVERAGE_HEIGHT = 30
_SAMPLE_STYLES = ('marker', 'ring', 'diamond')
_SAMPLE_LABELS = ('已完成采样', '部分完成', '未运行')


def _runs(points, begin, end):
    run = []
    for index in range(begin, end):
        point = points[index]
        if point is None or point.break_before:
            if run:
                yield run
                run = []
        if point is not None:
            run.append((index, point))
    if run:
        yield run


def _delta_ticks(series):
    limit = max((abs(value) for item in series for point in item.points if point is not None
                 for value in (point.value, point.lower, point.upper) if value is not None), default=0)
    half = max(limit / 2, 0.5)
    scale = 10 ** floor(log10(half))
    step = next(unit * scale for unit in (1, 2, 2.5, 5, 10) if unit * scale >= half)
    return tuple(step * i for i in (-2, -1, 0, 1, 2))


def _translucent(color, alpha):
    shade = QColor(color)
    shade.setAlpha(alpha)
    return shade


class BattleDistanceChart(QWidget):
    """Plot sampled values on a nonnegative or symmetric paired-delta axis.

    Click or use Left/Right/Home/End to select a visible sample, including gaps.
    Hover is transient and range dragging does not change the selection or zoom.
    Programmatic selection does not emit distanceSelected.
    """

    distanceSelected = Signal(object)
    distanceHovered = Signal(object)  # Nearest visible sample, or None outside the plot.
    rangeSelected = Signal(object, object)  # Two distinct samples in ascending order.

    def __init__(self, parent=None, *, hover_overlay=True):
        super().__init__(parent)
        self._hover_overlay = hover_overlay
        self._labels = ('', '', '')
        self._distances = ()
        self._outcomes = ()
        self._deltas = ()
        self._intervals = ()
        self._reversal_intervals = ()
        self._sample_coverage = ()
        self._delta_view = False
        self._value_maximum = 100
        self._selected = None
        self._hovered = None
        self._zoom = None
        self._press = None
        self._drag_range = None
        self._legend = ChartLegend(self)
        self._legend.hide()
        self.setMouseTracking(True)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self._sync_view()

    def minimumSizeHint(self):
        track_height = _TRACK_HEIGHT * len(self._reversal_intervals)
        if self._sample_coverage:
            track_height += _COVERAGE_HEIGHT
        return QSize(260, max(180, 9 * self.fontMetrics().height()) + track_height)

    def sizeHint(self):
        return QSize(600, 320)

    def set_axis_labels(self, distance, outcome, delta):
        self._labels = distance, outcome, delta
        self._sync_view()

    def set_data(self, distances, outcome_series, delta_series=(), eligibility_intervals=()):
        """Replace data; distances must be ascending and unique, with one entry per series.

        Supply None for uncomputed, partial or ineligible samples. A point can
        instead mark break_before=True to skip a segment over an unsampled gap.
        Eligibility intervals are shading, not per-series gap masks.
        """
        distances = tuple(distances)
        if any(a >= b for a, b in zip(distances, distances[1:])):
            raise ValueError('distances must be strictly increasing')
        outcomes, deltas = (
            tuple(DistanceChartSeries(item.label, tuple(item.points)) for item in collection)
            for collection in (outcome_series, delta_series)
        )
        if any(len(item.points) != len(distances) for item in (*outcomes, *deltas)):
            raise ValueError('each series must match the distance grid')
        if distances != self._distances:
            self._zoom = None
            self._sample_coverage = ()
            self._reversal_intervals = ()
        self._distances = distances
        self._outcomes, self._deltas = outcomes, deltas
        self._intervals = tuple(eligibility_intervals)
        self._clear_gesture()
        if self._selected not in self._distances:
            self._selected = None
        self.setFocusPolicy(Qt.StrongFocus if distances else Qt.NoFocus)
        self._set_hovered(None)
        self._sync_view()

    def set_sample_coverage(self, completed_indices, partial_indices=()):
        """Mark the current report grid; all other planned points were not run.

        Coverage is independent of whether the active metric can plot a point.
        """
        completed, partial = frozenset(completed_indices), frozenset(partial_indices)
        self._sample_coverage = tuple(0 if i in completed else 1 if i in partial else 2
                                      for i in range(len(self._distances)))
        self._sync_view()

    def set_reversal_intervals(self, intervals):
        """Show candidate ranges on separate tracks per label, beneath the title."""
        tracks = {}
        for interval in intervals:
            tracks.setdefault(interval.label, []).append(interval)
        self._reversal_intervals = tuple(tracks.items())
        self._sync_view()

    def set_zoom_range(self, start, end):
        """Show a finite subrange of the grid without changing data or selection.

        Endpoints can be in either order and are clamped to the grid. Invalid
        or collapsed ranges leave the current view unchanged.
        """
        if len(self._distances) < 2 or not (isfinite(start) and isfinite(end)):
            return
        low, high = sorted((start, end))
        full = self._distances[0], self._distances[-1]
        zoom = max(low, full[0]), min(high, full[1])
        if zoom[0] < zoom[1]:
            self._set_zoom(None if zoom == full else zoom)

    def reset_zoom(self):
        self._set_zoom(None)

    @property
    def zoom_range(self):
        """The active horizontal subrange, or None for the full view."""
        return self._zoom

    def _set_zoom(self, zoom):
        if zoom != self._zoom:
            self._zoom = zoom
            self._clear_gesture()
            self._set_hovered(None)
            self.update()

    def set_delta_view(self, enabled):
        if enabled != self._delta_view:
            self._delta_view = enabled
            self._sync_view()

    def set_value_range(self, maximum=None):
        """Set the nonnegative y-axis extent; None restores the percentage axis."""
        maximum = 100 if maximum is None else maximum
        if not isfinite(maximum) or maximum <= 0:
            raise ValueError('the value axis maximum must be finite and positive')
        if maximum != self._value_maximum:
            self._value_maximum = maximum
            self.update()

    def set_selected_distance(self, distance):
        """Highlight an exact sampled distance, or clear the selection."""
        selected = distance if distance in self._distances else None
        if selected != self._selected:
            self._selected = selected
            self._refresh_accessibility()
            self.update()

    @property
    def selected_distance(self):
        return self._selected

    def _series(self):
        return self._deltas if self._delta_view else self._outcomes

    def _select_index(self, index):
        distance = self._distances[index]
        if distance != self._selected:
            self.set_selected_distance(distance)
            self.distanceSelected.emit(distance)

    def _number(self, value):
        return self.locale().toString(float(value), 'g', 10)

    def _set_hovered(self, distance):
        if distance != self._hovered:
            self._hovered = distance
            self.update()
            self.distanceHovered.emit(distance)

    def sample_values(self, distance):
        """Return the exact sample's visible series labels and points, not interpolated values."""
        index = bisect_left(self._distances, distance)
        if index == len(self._distances) or self._distances[index] != distance:
            return ()
        return tuple((series.label, series.points[index]) for series in self._series()
                     if series.points[index] is not None)

    @property
    def hovered_distance(self):
        return self._hovered

    def sample_status(self, distance):
        """Return the localized coverage state at an exact planned distance."""
        if self._sample_coverage:
            index = bisect_left(self._distances, distance)
            if index < len(self._distances) and self._distances[index] == distance:
                return tr(_SAMPLE_LABELS[self._sample_coverage[index]])
        return ''

    def _sample_description(self, distance):
        label = self._labels[0]
        value = self._number(distance)
        lines = [f'{label}: {value}' if label else value]
        status = self.sample_status(distance)
        if status:
            lines[0] += ' · ' + status
        for label, point in self.sample_values(distance):
            value = self._number(point.value)
            if point.lower is not None and point.upper is not None:
                value += f' [{self._number(point.lower)}, {self._number(point.upper)}]'
            lines.append(f'{label}: {value}')
        return lines

    def _refresh_accessibility(self):
        distance, outcome, delta = self._labels
        self.setAccessibleName(' · '.join(filter(None, (distance, delta if self._delta_view else outcome))))
        description = self._sample_description(self._selected) if self._selected is not None else ()
        self.setAccessibleDescription('\n'.join(description))

    def _refresh_legend(self):
        colors = chart_series_colors()
        entries = [(item.label, colors[i % len(colors)], _LEGEND_STYLES[i % len(_LEGEND_STYLES)])
                   for i, item in enumerate(self._series())]
        entries.extend((label, _translucent(chart_axis(), 54), 'area') for label in
                       dict.fromkeys(interval.label for interval in self._intervals if interval.label))
        entries.extend((label, self._range_color(i), 'range')
                       for i, (label, _) in enumerate(self._reversal_intervals) if label)
        for status in sorted(set(self._sample_coverage)):
            entries.append((tr(_SAMPLE_LABELS[status]), self._coverage_colors()[status], _SAMPLE_STYLES[status]))
        self._legend.set_entries(entries)
        self._legend.setVisible(bool(entries))
        self._layout_legend()

    def _sync_view(self):
        self._refresh_legend()
        self._refresh_accessibility()
        self.updateGeometry()
        self.update()

    def _legend_height(self):
        return self._legend.heightForWidth(self.width())

    def _layout_legend(self):
        height = self._legend_height()
        self._legend.setGeometry(0, self.height() - height, self.width(), height)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._layout_legend()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (QEvent.StyleChange, QEvent.FontChange, QEvent.PaletteChange,
                            QEvent.LocaleChange, QEvent.LanguageChange):
            self._sync_view()

    def _ticks(self):
        if self._delta_view:
            return _delta_ticks(self._deltas)
        return tuple(self._value_maximum * (i / 4) for i in range(5))

    @staticmethod
    def _coverage_colors():
        return chart_text(), chart_orange(), chart_axis()

    @staticmethod
    def _range_color(track):
        return (chart_error(), chart_series_colors()[6])[track % 2]

    def _plot_rect(self, ticks):
        fm = self.fontMetrics()
        widest = max(fm.horizontalAdvance(self._number(tick)) for tick in ticks)
        ends = self._zoom or ((self._distances[0], self._distances[-1]) if self._distances else ())
        end_padding = max((fm.horizontalAdvance(self._number(value)) / 2 for value in ends), default=0)
        top = fm.height() + 14 + _TRACK_HEIGHT * len(self._reversal_intervals)
        bottom = 2 * fm.height() + 16 + self._legend_height()
        if self._sample_coverage:
            bottom += _COVERAGE_HEIGHT
        return QRectF(self.rect()).adjusted(max(widest + 16, end_padding + 7), top,
                                            -max(14, end_padding + 7), -bottom)

    def _x_limits(self):
        if self._zoom is not None:
            return self._zoom
        if not self._distances:
            return 0, 1
        first, last = self._distances[0], self._distances[-1]
        return (first, last) if first != last else (first - 0.5, first + 0.5)

    def _visible_indices(self):
        if self._zoom is None:
            return 0, len(self._distances)
        low, high = self._zoom
        return bisect_left(self._distances, low), bisect_right(self._distances, high)

    def _nearest_index(self, rect, x):
        begin, end = self._visible_indices()
        if begin == end or not rect.isValid():
            return None
        low, high = self._x_limits()
        fraction = max(0.0, min(1.0, (x - rect.left()) / rect.width()))
        distance = low + fraction * (high - low)
        index = bisect_left(self._distances, distance, begin, end)
        if index == end or (index > begin and distance - self._distances[index - 1]
                           <= self._distances[index] - distance):
            index -= 1
        return index

    def _clear_gesture(self):
        self._press = self._drag_range = None

    def _range_at(self, rect, x):
        origin, start = self._press
        if abs(x - origin.x()) < QApplication.startDragDistance():
            return None
        end = self._nearest_index(rect, x)
        if end is not None and end != start:
            return tuple(self._distances[i] for i in sorted((start, end)))
        return None

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            rect = self._plot_rect(self._ticks())
            if rect.contains(event.position()):
                index = self._nearest_index(rect, event.position().x())
                if index is not None:
                    self._press = event.position(), index
                    self.setFocus(Qt.MouseFocusReason)
                    self._set_hovered(None)
                    event.accept()
                    return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        rect = self._plot_rect(self._ticks())
        if self._press is not None:
            self._drag_range = self._range_at(rect, event.position().x())
            self.update()
        else:
            index = self._nearest_index(rect, event.position().x()) if rect.contains(event.position()) else None
            self._set_hovered(self._distances[index] if index is not None else None)
        event.accept()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self._press is not None:
            rect = self._plot_rect(self._ticks())
            x = event.position().x()
            origin, index = self._press
            selected_range = self._range_at(rect, x)
            self._clear_gesture()
            self.update()
            if selected_range is not None:
                self.rangeSelected.emit(*selected_range)
            elif ((event.position() - origin).manhattanLength() < QApplication.startDragDistance()
                  and rect.contains(event.position())):
                self._select_index(index)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def leaveEvent(self, event):
        self._set_hovered(None)
        super().leaveEvent(event)

    def keyPressEvent(self, event):
        key = event.key()
        if key == Qt.Key_Escape and self._press is not None:
            self._clear_gesture()
            self.update()
            event.accept()
            return
        begin, end = self._visible_indices()
        if begin < end and key in (Qt.Key_Left, Qt.Key_Right, Qt.Key_Home, Qt.Key_End):
            if key == Qt.Key_Home:
                index = begin
            elif key == Qt.Key_End:
                index = end - 1
            elif self._selected is None:
                index = begin if key == Qt.Key_Right else end - 1
            else:
                step = 1 if key == Qt.Key_Right else -1
                index = max(begin, min(end - 1, bisect_left(self._distances, self._selected) + step))
            self._set_hovered(None)
            self._select_index(index)
            event.accept()
            return
        super().keyPressEvent(event)

    def focusInEvent(self, event):
        super().focusInEvent(event)
        self.update()

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self._clear_gesture()
        self.update()

    def _draw_ticks(self, painter, rect, ticks, x_for, y_for):
        fm = painter.fontMetrics()
        for tick in ticks:
            y = y_for(tick)
            if self._delta_view and tick == 0:
                painter.setPen(QPen(chart_axis(), 1.25, Qt.DashLine))
            else:
                painter.setPen(chart_grid())
            painter.drawLine(QPointF(rect.left(), y), QPointF(rect.right(), y))
            painter.setPen(chart_tick())
            label = self._number(tick)
            painter.drawText(QPointF(rect.left() - 7 - fm.horizontalAdvance(label), y + fm.ascent() / 2), label)

        painter.setPen(chart_axis())
        painter.drawRect(rect)
        # Keep all sample ticks, including gaps, and label the visible bounds
        # even when a programmatic zoom sets them between two samples.
        begin, end = self._visible_indices()
        distances = self._distances[begin:end]
        if self._zoom is not None:
            low, high = self._zoom
            if not distances or distances[0] != low:
                distances = (low, *distances)
            if distances[-1] != high:
                distances = (*distances, high)
        marks = [(x_for(distance), self._number(distance)) for distance in distances]
        last_label = marks[-1][0] - fm.horizontalAdvance(marks[-1][1]) / 2 if marks else 0
        previous_right = 0
        for i, (x, label) in enumerate(marks):
            painter.setPen(chart_axis())
            painter.drawLine(QPointF(x, rect.bottom()), QPointF(x, rect.bottom() + 4))
            width = fm.horizontalAdvance(label)
            left, right = x - width / 2, x + width / 2
            if i == len(marks) - 1 or (left >= previous_right + 6 and right + 6 < last_label):
                painter.setPen(chart_tick())
                painter.drawText(QPointF(left, rect.bottom() + fm.ascent() + 6), label)
                previous_right = right

    def _draw_reversal_tracks(self, painter, rect, first, last, x_for):
        for i, (_, intervals) in enumerate(self._reversal_intervals):
            y = rect.top() - _TRACK_HEIGHT * (len(self._reversal_intervals) - i - 0.5)
            painter.setPen(QPen(self._range_color(i), 1.5))
            for interval in intervals:
                if interval.end < first or interval.start > last:
                    continue
                left, right = x_for(max(interval.start, first)), x_for(min(interval.end, last))
                painter.drawLine(QPointF(left, y), QPointF(right, y))
                # A zoom boundary must not look like a candidate endpoint.
                for edge in (interval.start, interval.end):
                    if first <= edge <= last:
                        x = x_for(edge)
                        painter.drawLine(QPointF(x, y - 3.5), QPointF(x, y + 3.5))

    def _draw_coverage(self, painter, rect, x_for):
        if not self._sample_coverage:
            return
        begin, end = self._visible_indices()
        colors = self._coverage_colors()
        top = rect.bottom() + painter.fontMetrics().height() + 6
        # Different rows keep dense, nearly coincident distances of different states visible.
        for index in range(begin, end):
            status = self._sample_coverage[index]
            color = colors[status]
            x = x_for(self._distances[index])
            y = top + 6 + 9 * status
            painter.setPen(QPen(color, 1.5) if status == 1 else Qt.NoPen)
            painter.setBrush(Qt.NoBrush if status == 1 else color)
            if status == 2:
                painter.drawPolygon(QPolygonF([QPointF(x, y - 3), QPointF(x + 3, y),
                                               QPointF(x, y + 3), QPointF(x - 3, y)]))
            else:
                painter.drawEllipse(QPointF(x, y), 3, 3)
        painter.setBrush(Qt.NoBrush)

    def _draw_series(self, painter, x_for, y_for):
        colors = chart_series_colors()
        begin, end = self._visible_indices()
        # Include one neighbor on either side so segments meet the zoom boundary.
        begin, end = max(0, begin - 1), min(len(self._distances), end + 1)
        for i, item in enumerate(self._series()):
            color = colors[i % len(colors)]
            whisker_color = QColor(color)
            whisker_color.setAlpha(155)
            for run in _runs(item.points, begin, end):
                line = QPolygonF()
                painter.setPen(QPen(whisker_color, 1))
                for index, point in run:
                    x = x_for(self._distances[index])
                    line.append(QPointF(x, y_for(point.value)))
                    if point.lower is not None and point.upper is not None:
                        top, bottom = y_for(point.upper), y_for(point.lower)
                        painter.drawLine(QPointF(x, top), QPointF(x, bottom))
                        for y in (top, bottom):
                            painter.drawLine(QPointF(x - 4, y), QPointF(x + 4, y))
                painter.setPen(QPen(color, 1.8, _LINE_STYLES[i % len(_LINE_STYLES)]))
                if len(line) > 1:
                    painter.drawPolyline(line)
                painter.setPen(color)
                painter.setBrush(color)
                for center in line:
                    painter.drawEllipse(center, 2.5, 2.5)
                painter.setBrush(Qt.NoBrush)

    def _draw_preview(self, painter, rect, x):
        fm = painter.fontMetrics()
        lines = self._sample_description(self._hovered)
        padding = 6
        max_lines = int((rect.height() - 3 * padding) / fm.height())
        if max_lines < 1 or rect.width() <= 3 * padding:
            return
        if len(lines) > max_lines:
            lines = lines[:max_lines - 1] + ['…'] if max_lines > 1 else lines[:1]
        width = min(rect.width() - 2 * padding, max(fm.horizontalAdvance(line) for line in lines) + 2 * padding)
        height = len(lines) * fm.height() + 2 * padding
        left = x + padding if x + width + 2 * padding <= rect.right() else x - width - padding
        left = max(rect.left() + padding, left)
        top = rect.top() + padding
        painter.fillRect(QRectF(left, top, width, height), chart_hover_bg())
        painter.setPen(chart_hover_text())
        for i, line in enumerate(lines):
            painter.drawText(QPointF(left + padding, top + padding + fm.ascent() + i * fm.height()),
                             fm.elidedText(line, Qt.ElideRight, int(width - 2 * padding)))

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.fillRect(self.rect(), chart_bg())
        ticks = self._ticks()
        rect = self._plot_rect(ticks)
        if not rect.isValid():
            return
        first, last = self._x_limits()
        low, high = ticks[0], ticks[-1]

        def x_for(value):
            return rect.left() + (value - first) * rect.width() / (last - first)

        def y_for(value):
            return rect.bottom() - (value - low) * rect.height() / (high - low)

        shade = _translucent(chart_axis(), 54)
        for interval in self._intervals:
            if interval.end < first or interval.start > last:
                continue
            left, right = x_for(max(first, interval.start)), x_for(min(last, interval.end))
            painter.fillRect(QRectF(min(left, rect.right() - 1), rect.top(), max(1, right - left),
                                    rect.height()), shade)
        self._draw_reversal_tracks(painter, rect, first, last, x_for)
        if self._drag_range is not None:
            left, right = map(x_for, self._drag_range)
            painter.fillRect(QRectF(left, rect.top(), right - left, rect.height()), _translucent(chart_orange(), 55))
        self._draw_ticks(painter, rect, ticks, x_for, y_for)
        self._draw_coverage(painter, rect, x_for)
        painter.save()
        painter.setClipRect(rect if self._zoom else rect.adjusted(-4, -4, 4, 4))
        if self._hovered is not None and self._hovered != self._selected:
            x = x_for(self._hovered)
            painter.setPen(QPen(chart_text(), 1, Qt.DotLine))
            painter.drawLine(QPointF(x, rect.top()), QPointF(x, rect.bottom()))
        if self._selected is not None and first <= self._selected <= last:
            x = x_for(self._selected)
            painter.setPen(QPen(chart_orange(), 1.4, Qt.DashLine))
            painter.drawLine(QPointF(x, rect.top()), QPointF(x, rect.bottom()))
        self._draw_series(painter, x_for, y_for)
        painter.restore()
        if self._selected is not None and first <= self._selected <= last:
            x = x_for(self._selected)
            painter.setPen(QPen(chart_orange(), 1.5))
            painter.setBrush(Qt.NoBrush)
            for _, point in self.sample_values(self._selected):
                painter.drawEllipse(QPointF(x, y_for(point.value)), 4.5, 4.5)
        if self._hover_overlay and self._hovered is not None:
            self._draw_preview(painter, rect, x_for(self._hovered))

        fm = painter.fontMetrics()
        distance, outcome, delta = self._labels
        painter.setPen(chart_text())
        painter.drawText(QRectF(rect.left(), 4, rect.width(), fm.height()), Qt.AlignLeft | Qt.AlignVCenter,
                         fm.elidedText(delta if self._delta_view else outcome, Qt.ElideRight, int(rect.width())))
        title_y = rect.bottom() + fm.height() + 6
        if self._sample_coverage:
            title_y += _COVERAGE_HEIGHT
        painter.drawText(QRectF(rect.left(), title_y, rect.width(), fm.height()),
                         Qt.AlignCenter, fm.elidedText(distance, Qt.ElideRight, int(rect.width())))
        if self.hasFocus():
            draw_focus_outline(painter, QRectF(self.rect()).adjusted(2, 2, -2, -self._legend_height() - 2),
                               self.palette())
