from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QBoxLayout, QVBoxLayout, QWidget
from badata_ui.charts.performance import MultiUnitDPSChartWidget, UnitAmmoPerformanceChartWidget
from badata_ui.charts.turn_radius import TurnRadiusChartWidget
from badata_ui.charts.turn_time import TurnTimeChartWidget
from badata_ui.motion import FadeIn


class ChartReadoutHost(QWidget):
    def __init__(self, chart):
        super().__init__()
        self._chart = chart
        self._rail = chart.readout_panel
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        if isinstance(chart, (MultiUnitDPSChartWidget, UnitAmmoPerformanceChartWidget, TurnRadiusChartWidget, TurnTimeChartWidget)):
            chart.enable_chart_exploration(outer)
        body = QWidget(self)
        outer.addWidget(body, 1)
        self._layout = QBoxLayout(QBoxLayout.TopToBottom, body)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.addWidget(chart, 1)
        self._layout.addWidget(self._rail)
        self._side_rail = False
        self._rail_motion = FadeIn(self._rail)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._update_rail_layout()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.FontChange and hasattr(self, '_rail_motion'):
            self._update_rail_layout()

    def _update_rail_layout(self):
        rail_width = max(250, self.fontMetrics().horizontalAdvance('M') * 25)
        threshold = max(740, self._chart.minimumWidth() + rail_width + 70)
        side = self.width() >= threshold + (0 if self._side_rail else 48)
        changed = side != self._side_rail
        self._side_rail = side
        if side:
            self._rail.setFixedWidth(rail_width)
        else:
            self._rail.setMinimumWidth(0)
            self._rail.setMaximumWidth(16777215)
        if changed:
            self._layout.setDirection(QBoxLayout.LeftToRight if side else QBoxLayout.TopToBottom)
            self._rail_motion.start()
