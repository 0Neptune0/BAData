"""Render an existing comparison chart inside one chart workspace panel."""
from PySide6.QtWidgets import QFrame, QLabel, QScrollArea, QVBoxLayout, QWidget

from badata_ui.chart_legend import LegendChart
from badata_ui.charts.readout import ChartReadoutHost
from badata_ui.common.static_copy import caption
from badata_ui.comparison.chart_factory import ComparisonChartFactory
from badata_ui.comparison.chart_tabs import ComparisonChartTabs
from badata_ui.comparison.entries import ComparisonEntries
from badata_ui.comparison.summary import ComparisonSummary


class ComparisonView(ComparisonEntries, ComparisonChartTabs, ComparisonChartFactory, QScrollArea):
    _numeric_value = staticmethod(ComparisonSummary._numeric_value)

    def __init__(self, dm, table, entries, key, saved):
        super().__init__()
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.NoFrame)
        body = QWidget()
        self.setWidget(body)
        layout = QVBoxLayout(body)
        layout.setContentsMargins(0, 0, 0, 0)
        self.dm = dm
        self.data_key = table
        self.chart_type = key
        self._entry_seq = 0
        self.items = [self._make_entry(item, opts if table == 'Units' else None) for item, opts in entries]
        self._refresh_entry_labels()
        self.condition_state = {}
        self.turn_chart_panels = []
        self.turn_speed = saved.get('speed')
        self.params = self._default_chart_params()
        self.params.update({k: saved[k] for k in self.params if k in saved})
        self.param_controls = {}
        self.chart_widget = None
        if self._supports_chart(key):
            controls = self._build_chart_controls(self)
            if controls is not None:
                layout.addWidget(controls)
                armor = self.params['generic_armor']
                if armor is not None and 'generic_mode' in self.param_controls:
                    self.param_controls['generic_value'].setText(str(armor))
                    self.param_controls['generic_mode'].setChecked(True)
            self.chart_widget = self._create_chart_widget(key, self.params)
        chart = self.chart_widget
        if chart is None:
            hint = QLabel(caption(('当前条目不支持此图表。请添加适用的单位、武器或弹药。',
                                   'No compatible data. Add a suitable unit, weapon or round.')))
            hint.setWordWrap(True)
            layout.addWidget(hint)
            return
        if self.param_controls:
            self._apply_chart_params(chart, self.params)
            self._wire_chart_controls(self)
        if isinstance(chart, LegendChart) and chart.readout_panel is not None:
            chart = ChartReadoutHost(chart)
        layout.addWidget(chart, 1)

    def settings(self):
        return dict(self.params, speed=self.turn_speed)

