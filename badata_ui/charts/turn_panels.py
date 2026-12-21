from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QLabel, QSlider, QTabWidget, QVBoxLayout, QWidget
from badata_ui.charts.catalog import title as chart_title
from badata.i18n.i18n import tr
from badata_ui.charts.readout import ChartReadoutHost
from badata_ui.charts.turn_radius import TurnRadiusArcWidget, TurnRadiusChartWidget
from badata_ui.charts.turn_time import TurnTimeChartWidget


class TurnRadiusComparePanel(QWidget):
    """三个独立图表标签页，共用一个同步的速度滑条。"""
    def __init__(self, dm, unit_records=None, parent=None):
        super().__init__(parent)
        self.dm = dm
        self.unit_records = unit_records or []

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        # 三张图分别放入标签页，避免纵向挤在同一页面中。
        self.curve_widget = TurnRadiusChartWidget(dm, unit_records)
        self.time_chart = TurnTimeChartWidget(dm, unit_records)
        self.arc_widget = TurnRadiusArcWidget(dm, unit_records)
        self.chart_tabs = QTabWidget()
        self.sliders = []
        for chart, title in (
                (self.curve_widget, chart_title('Units', 'turn_radius')),
                (self.time_chart, chart_title('Units', 'turn_time')),
                (self.arc_widget, chart_title('Units', 'turn_arc'))):
            page = QWidget()
            page_layout = QVBoxLayout(page)
            page_layout.setContentsMargins(0, 0, 0, 0)
            page_layout.addWidget(ChartReadoutHost(chart) if chart.readout_panel is not None else chart, 1)
            slider_row = QHBoxLayout()
            slider_row.addWidget(QLabel(tr("速度:")))
            slider = QSlider(Qt.Horizontal)
            slider.valueChanged.connect(lambda value, source=slider: self._on_slider_changed(source, value))
            slider_row.addWidget(slider, 1)
            speed_label = QLabel("0")
            speed_label.setMinimumWidth(60)
            slider_row.addWidget(speed_label)
            page_layout.addLayout(slider_row)
            self.sliders.append((slider, speed_label))
            self.chart_tabs.addTab(page, title)
        layout.addWidget(self.chart_tabs, 1)
        # 保留兼容属性，外部无需知道现在有三个同步滑条。
        self.slider, self.speed_label = self.sliders[0]

        self._init_speed_range()
        self._init_reference_radius()

    def _init_speed_range(self):
        min_speed = None
        max_speed = None
        for unit in self.unit_records:
            try:
                ms, _, afterburn = self.arc_widget._get_speed_range(unit)
                min_speed = min(min_speed, ms) if min_speed is not None else ms
                max_speed = max(max_speed, afterburn) if max_speed is not None else afterburn
            except:
                continue
        if min_speed is None:
            min_speed = 0
        if max_speed is None:
            max_speed = 1000
        for slider, _ in self.sliders:
            slider.setRange(int(min_speed), int(max_speed))
        self._on_slider_changed(self.sliders[0][0], int(min_speed))

    def _init_reference_radius(self):
        max_ref = 0.0
        for unit in self.unit_records:
            try:
                _, _, afterburn = self.arc_widget._get_speed_range(unit)
                r = self.arc_widget._get_radius(unit, afterburn)
                if r is not None:
                    max_ref = max(max_ref, r)
            except:
                continue
        if max_ref <= 0:
            max_ref = 1000.0
        self.arc_widget.set_reference_max_radius(max_ref * 1.1)

    def _on_slider_changed(self, source, value):
        speed = float(value)
        for slider, speed_label in self.sliders:
            if slider is not source and slider.value() != int(value):
                slider.blockSignals(True)
                slider.setValue(int(value))
                slider.blockSignals(False)
            speed_label.setText(f"{speed:.0f}")
        self.curve_widget.set_current_speed(speed)
        self.time_chart.set_current_speed(speed)
        self.arc_widget.set_speed(speed)


class TurnChartPanel(QWidget):
    """单个转弯图表及其速度滑条；速度由对比窗口统一同步。"""
    def __init__(self, dm, unit_records, chart_type, speed_changed=None, parent=None):
        super().__init__(parent)
        self.chart_type = chart_type
        self._speed_changed = speed_changed
        self._speed_helper = TurnRadiusArcWidget(dm, unit_records)
        if chart_type == "turn_time":
            self.chart = TurnTimeChartWidget(dm, unit_records)
        elif chart_type == "turn_arc":
            self.chart = self._speed_helper
        else:
            self.chart = TurnRadiusChartWidget(dm, unit_records)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(ChartReadoutHost(self.chart) if self.chart.readout_panel is not None else self.chart, 1)
        row = QHBoxLayout()
        row.addWidget(QLabel(tr("速度:")))
        self.slider = QSlider(Qt.Horizontal)
        self.slider.valueChanged.connect(self._on_slider_changed)
        row.addWidget(self.slider, 1)
        self.speed_label = QLabel("0")
        self.speed_label.setMinimumWidth(60)
        row.addWidget(self.speed_label)
        layout.addLayout(row)

        min_speed = None
        max_speed = None
        for unit in unit_records:
            try:
                low, _, high = self._speed_helper._get_speed_range(unit)
                min_speed = low if min_speed is None else min(min_speed, low)
                max_speed = high if max_speed is None else max(max_speed, high)
            except Exception:
                continue
        self.minimum_speed = int(min_speed if min_speed is not None else 0)
        self.maximum_speed = int(max_speed if max_speed is not None else 1000)
        self.slider.setRange(self.minimum_speed, self.maximum_speed)
        self.set_speed(self.minimum_speed)

        if chart_type == "turn_arc":
            max_radius = 0.0
            for unit in unit_records:
                try:
                    _, _, high = self._speed_helper._get_speed_range(unit)
                    radius = self._speed_helper._get_radius(unit, high)
                    if radius is not None:
                        max_radius = max(max_radius, radius)
                except Exception:
                    continue
            self.chart.set_reference_max_radius(max(max_radius * 1.1, 1000.0))

    def _on_slider_changed(self, value):
        if self._speed_changed is not None:
            self._speed_changed(float(value))

    def set_speed(self, speed):
        value = max(self.slider.minimum(), min(self.slider.maximum(), int(round(speed))))
        self.slider.blockSignals(True)
        self.slider.setValue(value)
        self.slider.blockSignals(False)
        self.speed_label.setText(f"{value:.0f}")
        if hasattr(self.chart, "set_current_speed"):
            self.chart.set_current_speed(float(value))
        elif hasattr(self.chart, "set_speed"):
            self.chart.set_speed(float(value))
