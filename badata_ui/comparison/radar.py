"""Compare loadouts on shared, positive-scale axes with their original readings."""
from math import cos, sin, tau

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QAbstractItemView, QLabel, QTableWidgetItem, QVBoxLayout, QWidget

from badata_ui.charts.catalog import RADAR
from badata_ui.common.static_copy import caption
from badata_ui.compare_matrix import FrozenCompareTable
from badata_ui.theme import chart_grid, chart_series_colors, chart_text, orbit_colors


def _colors():
    colors = orbit_colors()
    return [QColor(colors['key']), QColor(colors['ochre']), *chart_series_colors()[2:]]


class LoadoutRadar(QWidget):
    def __init__(self, comparison):
        super().__init__()
        layout = QVBoxLayout(self)
        title = QLabel(caption(RADAR))
        title.setProperty('orbit', 'heading')
        layout.addWidget(title)
        labels = [caption(pair) for pair in (
            ('生命值', 'HP'), ('正面抗穿', 'Front KE'), ('正面抗破', 'Front HEAT'), ('越野速度', 'Cross-country'),
            ('地面侦察', 'Ground optics'), ('隐蔽能力', 'Stealth'), ('爆发 DPS', 'Burst DPS'), ('持续 DPS', 'Sustained DPS'))]
        values = []
        dm = comparison.dm
        for item in comparison.items:
            options = comparison._entry_options(item)
            armor = dm.get_unit_armor(item, options) or {}
            mobility = dm.get_unit_mobility(item, options) or {}
            conditions = dm.get_unit_condition_values(item, options, **comparison.condition_state)
            speed = conditions.get('MaxCrossCountrySpeed') if mobility.get('MaxCrossCountrySpeed') is not None else None
            readings = (armor.get('MaxHealthPoints'), armor.get('KinArmorFront'), armor.get('HeatArmorFront'),
                        speed, conditions.get('OpticsGround'), comparison._comparison_unit(item).get('Stealth'),
                        *comparison._get_unit_dps(item))
            values.append([comparison._numeric_value(value) for value in readings])
        axes = [i for i, series in enumerate(zip(*values))
                if all(v is not None and v >= 0 for v in series) and max(series) > 0]
        note = QLabel(caption(('各轴以所有配装的最大值为外圈，网格间隔 25%。缺失、负值或全零的轴仅列原值。勾选显示曲线。',
                               'Outer ring = maximum across all loadouts. Steps of 25%. Missing, negative and all-zero axes appear only in the table. Check rows to plot.')))
        note.setWordWrap(True)
        note.setProperty('orbit', 'meta')
        layout.addWidget(note)
        if len(axes) >= 3:
            maxima = [max(row[i] for row in values) for i in axes]
            ratios = [[row[i] / maximum for i, maximum in zip(axes, maxima)] for row in values]
            plot = _RadarPlot([labels[i] for i in axes], ratios)
            layout.addWidget(plot, 1)
        else:
            plot = None
            layout.addWidget(QLabel(caption(('共同可绘制的参数不足三项。', 'Fewer than three shared axes.'))))
        table = FrozenCompareTable(len(values), len(labels) + 1)
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.setHorizontalHeaderLabels([caption(('单位与配装', 'Unit & loadout')), *labels])
        colors = _colors()
        for row, (item, readings) in enumerate(zip(comparison.items, values)):
            name = QTableWidgetItem(comparison._display_name(item))
            name.setToolTip(name.text())
            name.setForeground(colors[row % len(colors)])
            if plot is not None:
                name.setCheckState(Qt.Checked)
            table.setItem(row, 0, name)
            for col, value in enumerate(readings, 1):
                table.setItem(row, col, QTableWidgetItem('—' if value is None else f'{value:.6g}'))
        table.resizeColumnsToContents()
        table.setColumnWidth(0, min(245, table.columnWidth(0)))
        table.enable_frozen_column()
        table.setFixedHeight(table.horizontalHeader().sizeHint().height() +
                             min(5, len(values)) * table.verticalHeader().defaultSectionSize() +
                             table.horizontalScrollBar().sizeHint().height() + 6)
        if plot is not None:
            table.itemChanged.connect(plot.toggle)
        layout.addWidget(table)


class _RadarPlot(QWidget):
    def __init__(self, labels, ratios):
        super().__init__()
        self.labels, self.ratios = labels, ratios
        self.enabled = [True] * len(ratios)
        self.setMinimumSize(360, 245)

    def toggle(self, item):
        if item.column() == 0:
            self.enabled[item.row()] = item.checkState() == Qt.Checked
            self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        center = QPointF(self.width() / 2, self.height() / 2)
        fm = painter.fontMetrics()
        w, h = max(map(fm.horizontalAdvance, self.labels)) + 8, fm.height() + 4
        radius = max(20, min(center.x() - w, center.y() - h) - 4)
        angles = [tau * i / len(self.labels) for i in range(len(self.labels))]
        arms = [QPointF(sin(angle), -cos(angle)) for angle in angles]
        painter.setPen(chart_grid())
        for step in range(1, 5):
            painter.drawPolygon(QPolygonF([center + arm * (radius * step / 4) for arm in arms]))
        for label, arm in zip(self.labels, arms):
            painter.setPen(chart_grid())
            painter.drawLine(center, center + arm * radius)
            painter.setPen(chart_text())
            rect = QRectF(0, 0, w, h)
            rect.moveCenter(center + QPointF(arm.x() * (radius + w / 2), arm.y() * (radius + h / 2)))
            painter.drawText(rect, Qt.AlignCenter, label)
        colors = _colors()
        for i, values in enumerate(self.ratios):
            if self.enabled[i]:
                color = colors[i % len(colors)]
                tint = QColor(color)
                tint.setAlpha(24)
                painter.setBrush(tint)
                painter.setPen(QPen(color, 2, Qt.DashLine if i % 2 else Qt.SolidLine))
                points = [center + arm * (value * radius) for arm, value in zip(arms, values)]
                painter.drawPolygon(QPolygonF(points))
                painter.setBrush(color)
                for point in points:
                    painter.drawEllipse(point, 2.5, 2.5)
