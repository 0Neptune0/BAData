"""Qt 主题、全局样式与图表配色。"""

import re
from dataclasses import dataclass, replace
from functools import lru_cache

from PySide6.QtCore import QEvent, QObject, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QApplication, QWidget

from badata.core.app_settings import DEFAULT_FONT_SCALE


NASA_STYLE = """
/* NASA PUNK // FLIGHT DECK UI SYSTEM */
QMainWindow, QWidget {
    background-color: #080B0D;
    color: #E8E1D2;
    font-family: "Segoe UI", "Microsoft YaHei UI", sans-serif;
}
QMainWindow { border: 1px solid #344149; }
QWidget[frameShape="4"] { border: 1px solid #6D7650; }
QToolTip {
    background-color: #11181C;
    color: #F4E9D0;
    border: 1px solid #F2A900;
    padding: 4px;
}

QListWidget {
    background-color: #0D1215;
    border: 1px solid #344149;
    border-radius: 2px;
    padding: 5px;
    color: #E8E1D2;
}
QListWidget::item {
    padding: 8px 10px;
    border-left: 3px solid transparent;
    margin-bottom: 2px;
}
QListWidget::item:hover {
    background-color: #182126;
    border-left: 3px solid #27D7C4;
}
QListWidget::item:selected {
    background-color: #25342D;
    color: #F2A900;
    border-left: 3px solid #F2A900;
    font-weight: bold;
}

QLineEdit, QComboBox {
    background-color: #0D1215;
    border: 1px solid #46545B;
    border-radius: 2px;
    padding: 5px 8px;
    color: #E8E1D2;
    font-size: 12px;
}
QLineEdit:focus, QComboBox:focus {
    border: 1px solid #27D7C4;
}
QComboBox QAbstractItemView {
    background-color: #11181C;
    color: #E8E1D2;
    selection-background-color: #25342D;
    selection-color: #F2A900;
    border: 1px solid #46545B;
}

QPushButton, QToolButton {
    background-color: #172126;
    color: #E8E1D2;
    border: 1px solid #52636B;
    border-radius: 2px;
    padding: 6px 10px;
    font-weight: bold;
}
QPushButton:hover, QToolButton:hover { background-color: #25443F; border-color: #27D7C4; color: #FFFFFF; }
QPushButton:checked, QToolButton:checked { background-color: #25443F; border: 1px solid #27D7C4; color: #FFFFFF; }
QPushButton:pressed { background-color: #C43D2F; color: #FFF7E8; }
QPushButton:disabled { color: #59656A; border-color: #293338; }
QCheckBox, QLabel { color: #E8E1D2; }
QGroupBox { border: 1px solid #46545B; margin-top: 10px; padding: 8px; }
QGroupBox::title { subcontrol-origin: margin; left: 10px; padding: 0 5px; color: #27D7C4; font-weight: bold; }

QSplitter::handle {
    background-color: #344149;
    width: 2px;
}

QScrollArea {
    border: none;
    background-color: transparent;
}
QScrollBar:vertical {
    background: #11181C;
    width: 8px;
    border: 1px solid #293338;
}
QScrollBar::handle:vertical {
    background: #6D7650;
    min-height: 24px;
}
QScrollBar::handle:vertical:hover {
    background: #F2A900;
}
QScrollBar:add-line, QScrollBar:sub-line { height: 0px; }

QTabWidget::pane {
    border: 1px solid #344149;
    background-color: #080B0D;
}
QTabBar::tab {
    background-color: #11181C;
    color: #87949A;
    padding: 8px 16px;
    border: 1px solid #293338;
    border-bottom: 2px solid #6D7650;
    margin-right: 2px;
}
QTabBar::tab:selected {
    background-color: #182126;
    color: #F2A900;
    font-weight: bold;
    border-bottom: 2px solid #F2A900;
}
"""

# 保留旧变量名，避免外部调用或旧代码片段失效。
OLED_STYLE = NASA_STYLE

# 浅色主题：与 NASA_STYLE 结构一致的明亮配色。
LIGHT_STYLE = """
/* NASA PUNK // FLIGHT DECK UI SYSTEM (LIGHT) */
QMainWindow, QWidget {
    background-color: #F2F2F0;
    color: #1C1C1C;
    font-family: "Segoe UI", "Microsoft YaHei UI", sans-serif;
}
QMainWindow { border: 1px solid #B8BFC4; }
QWidget[frameShape="4"] { border: 1px solid #9AA48A; }
QToolTip {
    background-color: #FFFFFF;
    color: #1C1C1C;
    border: 1px solid #C46A00;
    padding: 4px;
}

QListWidget {
    background-color: #FFFFFF;
    border: 1px solid #B8BFC4;
    border-radius: 2px;
    padding: 5px;
    color: #1C1C1C;
}
QListWidget::item {
    padding: 8px 10px;
    border-left: 3px solid transparent;
    margin-bottom: 2px;
}
QListWidget::item:hover {
    background-color: #E6F0EE;
    border-left: 3px solid #0F8A7D;
}
QListWidget::item:selected {
    background-color: #CDE7E1;
    color: #A8560A;
    border-left: 3px solid #C46A00;
    font-weight: bold;
}

QLineEdit, QComboBox {
    background-color: #FFFFFF;
    border: 1px solid #A9B2B8;
    border-radius: 2px;
    padding: 5px 8px;
    color: #1C1C1C;
    font-size: 12px;
}
QLineEdit:focus, QComboBox:focus {
    border: 1px solid #0F8A7D;
}
QComboBox QAbstractItemView {
    background-color: #FFFFFF;
    color: #1C1C1C;
    selection-background-color: #CDE7E1;
    selection-color: #A8560A;
    border: 1px solid #A9B2B8;
}

QPushButton, QToolButton {
    background-color: #E6E6E2;
    color: #1C1C1C;
    border: 1px solid #9AA4AA;
    border-radius: 2px;
    padding: 6px 10px;
    font-weight: bold;
}
QPushButton:hover, QToolButton:hover { background-color: #CFE6E0; border-color: #0F8A7D; color: #10312C; }
QPushButton:checked, QToolButton:checked { background-color: #CDE7E1; border: 1px solid #0F8A7D; color: #10312C; }
QPushButton:pressed { background-color: #C43D2F; color: #FFF7E8; }
QPushButton:disabled { color: #9AA1A5; border-color: #D2D6D8; }
QCheckBox, QLabel { color: #1C1C1C; }
QGroupBox { border: 1px solid #B8BFC4; margin-top: 10px; padding: 8px; }
QGroupBox::title { subcontrol-origin: margin; left: 10px; padding: 0 5px; color: #0F8A7D; font-weight: bold; }

QSplitter::handle {
    background-color: #B8BFC4;
    width: 2px;
}

QScrollArea {
    border: none;
    background-color: transparent;
}
QScrollBar:vertical {
    background: #E6E6E2;
    width: 8px;
    border: 1px solid #C7CDD0;
}
QScrollBar::handle:vertical {
    background: #9AA48A;
    min-height: 24px;
}
QScrollBar::handle:vertical:hover {
    background: #C46A00;
}
QScrollBar:add-line, QScrollBar:sub-line { height: 0px; }

QTabWidget::pane {
    border: 1px solid #B8BFC4;
    background-color: #F2F2F0;
}
QTabBar::tab {
    background-color: #E6E6E2;
    color: #5A666C;
    padding: 8px 16px;
    border: 1px solid #C7CDD0;
    border-bottom: 2px solid #9AA48A;
    margin-right: 2px;
}
QTabBar::tab:selected {
    background-color: #FFFFFF;
    color: #A8560A;
    font-weight: bold;
    border-bottom: 2px solid #C46A00;
}
"""


@dataclass(frozen=True)
class Appearance:
    theme: str = 'dark'
    font_scale: int = DEFAULT_FONT_SCALE
    background: bool = False


_appearance = Appearance()


def current_appearance():
    return _appearance


def set_appearance(state):
    global _appearance
    if state.theme not in ('dark', 'light'):
        state = replace(state, theme='dark')
    if state == _appearance:
        return False
    _appearance = state
    return True


def refresh_window(window, state):
    """Publish one coherent palette, font and transparency update to this tree."""
    changed = set_appearance(state)
    if apply_window_stylesheet(window) or changed:
        retheme_widgets(window)
        return True
    return False


_FONT_SIZE_PATTERN = re.compile(r"(\bfont-size\s*:\s*)(\d+)px\b", re.IGNORECASE)


def _scale_qss_fonts(style, scale):
    if scale == DEFAULT_FONT_SCALE:
        return style
    return _FONT_SIZE_PATTERN.sub(
        lambda m: f"{m.group(1)}{round(int(m.group(2)) * scale / 100)}px", style)


def set_font_scale(scale):
    set_appearance(replace(_appearance, font_scale=scale))


def apply_window_stylesheet(window):
    """Apply base rules to the BAData widget tree, not the entire Qt application."""
    app = QApplication.instance()
    style = compose_stylesheet(current_theme(), _appearance.background, _appearance.font_scale, _ui_base_font_size(app))
    if window.styleSheet() == style:
        return False
    # Composed rules are already translated; do not feed them into the inline QSS hook.
    _QWidget_setStyleSheet(window, style)
    return True


def _ui_base_font_size(app):
    font = app.font()
    return f"{font.pixelSize()}px" if font.pixelSize() > 0 else f"{font.pointSizeF()}pt"


@lru_cache(maxsize=32)
def compose_stylesheet(theme, has_background=False, font_scale=DEFAULT_FONT_SCALE, base_font_size="9pt"):
    """根据主题与是否启用背景图组合应用样式表。

    启用背景图时，把基础样式里的不透明背景统一改为半透明（并叠加窗口级半透明），
    让卡片的透明度降低、绘制的背景图能完整透出。
    """
    style = LIGHT_STYLE if theme == "light" else NASA_STYLE
    controls = FLIGHT_DECK_CONTROLS
    if theme == "light":
        controls = _QSS_PATTERN.sub(lambda m: _DARK_TO_LIGHT[m.group(0).lower()], controls)
    light = theme == 'light'
    style = _scale_qss_fonts(_deck_colors(style + controls, light), font_scale)
    if font_scale != DEFAULT_FONT_SCALE:
        size, unit = float(base_font_size[:-2]), base_font_size[-2:]
        scaled = max(1, round(size * font_scale / 100)) if unit == "px" else size * font_scale / 100
        style = f"QWidget {{ font-size: {scaled:g}{unit}; }}\n" + style
    # Preserve opaque reading surfaces even when the shell uses a photo.
    surfaces = _workstation_surfaces(light)
    if not has_background:
        return style + surfaces
    translucent = _make_qss_translucent(style)
    rgb = '229, 230, 227' if light else '17, 19, 21'
    overlay = (
        f'QMainWindow, QWidget {{ background-color: rgba({rgb}, {BACKGROUND_OVERLAY_ALPHA}); }}\n'
        'QStackedWidget, QTabWidget::pane { background-color: transparent; }\n'
    )
    return translucent + '\n' + overlay + surfaces


def _workstation_surfaces(light):
    panel, field, line, text, muted, accent, ink, cyan, selected, hover = (
        ('#F3F4F1', '#FFFFFF', '#C0C5C5', '#202529', '#566068', '#B83D12', '#FFFFFF', '#126C76', '#FBE5D9', '#E3EBED')
        if light else
        ('#1B1E21', '#171A1D', '#42474B', '#E9E8E3', '#A5ABB0', '#FF6B35', '#111315', '#69C8CE', '#392E28', '#30383D')
    )
    return f'''
    QFrame#MissionHeader, QWidget#SearchPanel, QStatusBar {{ background-color: {panel}; }}
    QLabel#MissionTitle, QLabel#MissionCaption, QLabel#SourceLegend {{ letter-spacing: 0px; }}
    QLabel#MissionCaption {{ color: {muted}; }}
    QLabel#DossierSectionTitle {{ border-left: 3px solid {accent}; padding-left: 8px; font-weight: bold; }}
    QListWidget#RecordList, QTableView, QTreeView, QPlainTextEdit, QTextEdit {{
        background-color: {field}; alternate-background-color: {panel}; color: {text};
        border: 1px solid {line}; selection-background-color: {selected}; selection-color: {text};
    }}
    QListWidget#RecordList::item {{ padding: 5px 8px; margin: 0; border-left: 3px solid transparent; }}
    QListWidget#RecordList::item:hover {{ background-color: {hover}; border-left-color: {cyan}; }}
    QListWidget#RecordList::item:selected {{ background-color: {selected}; border-left-color: {accent}; color: {text}; }}
    QTabBar::tab:!selected {{ border-bottom-color: {line}; color: {muted}; }}
    QTabBar::tab:!selected:hover {{ border-bottom-color: {cyan}; color: {text}; }}
    QHeaderView::section {{ background-color: {panel}; color: {text}; padding: 4px 6px;
        border: none; border-bottom: 1px solid {line}; border-right: 1px solid {line}; }}
    QTableView {{ gridline-color: {line}; }}
    QTableView::item:hover, QTreeView::item:hover {{ background-color: {hover}; }}
    DeckEditor QTreeView, DeckEditor QListWidget {{ border-top: 2px solid {cyan}; }}
    QGroupBox#ChartParameters {{ border: 1px solid {line}; border-top: 2px solid {cyan}; }}
    BattleDialog QProgressBar, ReplayDialog QProgressBar {{ background-color: {field}; border: 1px solid {line};
        color: {text}; text-align: center; font-family: Consolas, monospace; }}
    BattleDialog QProgressBar::chunk, ReplayDialog QProgressBar::chunk {{ background-color: {selected}; border-right: 2px solid {accent}; }}
    ReplayDialog QSlider::sub-page:horizontal {{ background-color: {cyan}; }}
    ReplayDialog QSlider::handle:horizontal {{ background-color: {accent}; width: 12px; margin: -5px 0; }}
    QSplitter::handle:hover {{ background-color: {cyan}; }}
    QLineEdit:focus, QComboBox:focus, QAbstractSpinBox:focus, QTableView:focus {{ border: 1px solid {cyan}; }}
    QPushButton#CompareAction:enabled {{ background-color: {accent}; color: {ink}; border: 1px solid {accent}; border-radius: 3px; }}
    QPushButton#CompareAction:hover:enabled, QPushButton#CompareAction:focus:enabled {{ border-color: {text}; }}
    QPushButton#CompareAction:pressed:enabled {{ background-color: {selected}; color: {text}; }}
    '''


def make_gear_icon(size=32, color=None):
    """用代码绘制一个齿轮图标，避免依赖外部资源文件。"""
    color = color or ("#176C64" if is_light_theme() else "#27D7C4")
    pm = QPixmap(size * 2, size * 2)
    pm.setDevicePixelRatio(2)
    pm.fill(Qt.transparent)
    painter = QPainter(pm)
    painter.setRenderHint(QPainter.Antialiasing, True)
    painter.setPen(Qt.NoPen)
    painter.setBrush(QColor(color))
    cx = cy = size / 2.0
    teeth = 8
    outer = size * 0.46
    inner = size * 0.34
    tooth_angle = 360.0 / teeth
    from PySide6.QtCore import QPointF as _QPointF
    painter.save()
    painter.translate(cx, cy)
    for i in range(teeth):
        painter.save()
        painter.rotate(i * tooth_angle)
        from PySide6.QtGui import QPolygonF
        poly = QPolygonF([
            _QPointF(-size * 0.09, -inner),
            _QPointF(size * 0.09, -inner),
            _QPointF(size * 0.07, -outer),
            _QPointF(-size * 0.07, -outer),
        ])
        painter.drawPolygon(poly)
        painter.restore()
    painter.drawEllipse(_QPointF(0, 0), inner, inner)
    painter.setCompositionMode(QPainter.CompositionMode_Clear)
    painter.drawEllipse(_QPointF(0, 0), size * 0.14, size * 0.14)
    painter.setCompositionMode(QPainter.CompositionMode_SourceOver)
    painter.restore()
    painter.end()
    return QIcon(pm)


def make_help_icon(size=32, color=None):
    """用代码绘制一个问号帮助图标，避免依赖外部资源文件。"""
    color = color or ("#176C64" if is_light_theme() else "#27D7C4")
    pm = QPixmap(size * 2, size * 2)
    pm.setDevicePixelRatio(2)
    pm.fill(Qt.transparent)
    painter = QPainter(pm)
    painter.setRenderHint(QPainter.Antialiasing, True)
    pen = QPen(QColor(color))
    pen.setWidthF(max(1.2, size * 0.06))
    painter.setPen(pen)
    painter.setBrush(Qt.NoBrush)
    margin = size * 0.14
    painter.drawRoundedRect(QRectF(margin, margin, size - 2 * margin, size - 2 * margin), 2, 2)
    font = painter.font()
    font.setBold(True)
    font.setPixelSize(int(size * 0.56))
    painter.setFont(font)
    painter.drawText(QRectF(0, 0, size, size), Qt.AlignCenter, "?")
    painter.end()
    return QIcon(pm)


# ==================== 主题与动态配色 ====================




def set_current_theme(theme):
    set_appearance(replace(_appearance, theme=theme))


def current_theme():
    return _appearance.theme


def is_light_theme():
    return _appearance.theme == "light"


# ---- 图表绘制配色（在 paint 时读取，随主题切换即时生效） ----
def chart_bg():
    return QColor('#FFFFFF' if is_light_theme() else '#171A1D')


def chart_grid():
    return QColor('#D4D8D8' if is_light_theme() else '#33383C')


def chart_axis():
    return QColor('#697478' if is_light_theme() else '#899297')


def chart_tick():
    return QColor('#566068' if is_light_theme() else '#A5ABB0')


def chart_text():
    return QColor('#202529' if is_light_theme() else '#E9E8E3')


def chart_label():
    return chart_text()


def chart_orange():
    return QColor('#B83D12' if is_light_theme() else '#FF6B35')


def chart_error():
    """图表内“暂无数据”等提示文字配色。"""
    return QColor(196, 61, 47) if is_light_theme() else QColor(255, 80, 80)


def chart_hover_bg():
    """悬停数值提示框背景。"""
    return QColor(255, 255, 255, 238) if is_light_theme() else QColor(20, 20, 20, 220)


def chart_hover_text():
    """悬停数值提示框文字。"""
    return QColor(28, 28, 28) if is_light_theme() else QColor(255, 255, 255)


# 折线/柱状图曲线配色：浅色主题下改用白底上更醒目的深色高饱和色，
# 避免亮青、亮黄等颜色在白色背景上几乎不可见。
_DARK_SERIES_COLORS = (
    "#27D7C4", "#F2A900", "#A4B878", "#F07860",
    "#B59ACD", "#E5D49A", "#73ACD4", "#D58FA9",
)
_LIGHT_SERIES_COLORS = (
    "#00707F", "#C46A00", "#1F8A3B", "#C0392B",
    "#7B2FBE", "#8A7300", "#0B5CAD", "#B5186E",
)


def chart_series_colors():
    """返回当前主题下的一组曲线颜色（随主题切换即时生效）。"""
    palette = _LIGHT_SERIES_COLORS if is_light_theme() else _DARK_SERIES_COLORS
    return [QColor(c) for c in palette]


# ---- 内联控件样式表在浅色主题下自动换色 ----
_DARK_TO_LIGHT = {
    "#080b0d": "#F2F2F0", "#0a0f12": "#FFFFFF", "#0d1215": "#FFFFFF",
    "#11181c": "#F2F2F0", "#141414": "#F2F2F0", "#172126": "#E8E8E4",
    "#182126": "#E6F0EE", "#1a1a1a": "#E8E8E4", "#1f1f1f": "#E8E8E4",
    "#292929": "#D2D6D8", "#293338": "#D2D6D8", "#2a2a2a": "#D2D6D8",
    "#333333": "#C7CDD0", "#344149": "#C7CDD0", "#46545b": "#B8BFC4",
    "#52636b": "#A9B2B8", "#6d7650": "#9AA48A", "#25342d": "#CDE7E1",
    "#25443f": "#CFE6E0", "#165044": "#CFE6E0", "#172a27": "#DCEFE9",
    "#e8e1d2": "#1C1C1C", "#f4e9d0": "#1C1C1C", "#b8c4cc": "#3A444A",
    "#cccccc": "#444444", "#aaaaaa": "#555555", "#87949a": "#5A666C",
    "#888888": "#6A6A6A", "#777777": "#6A6A6A", "#9aa7b0": "#5A666C",
    "#d0d0d0": "#444444", "#aabbcc": "#4A5560", "#88aacc": "#4A6A8A",
    "#59656a": "#9AA1A5", "#00ffff": "#0F8A7D", "#00aa88": "#0A6E63",
    "#00aaff": "#0369A1", "#27d7c4": "#0F8A7D", "#f2a900": "#B7791F",
    "#ffaa00": "#A8560A", "#ff5555": "#C43D2F", "#ffdd33": "#A8791F",
    "#ffcb52": "#A8791F", "#33c4ff": "#0A7EA8", "#58f5cb": "#0A7A63",
    "#604021": "#E2D6C8", "#3a3020": "#E6DDCC", "#ffffff": "#1C1C1C",
}

_QSS_PATTERN = re.compile(
    "|".join(re.escape(k) + r"(?![0-9a-fA-F])" for k in _DARK_TO_LIGHT),
    re.IGNORECASE,
)

# Shared inline and widget colors. Keep the original QSS literals as lookup keys.
_MISSION_CONTROL = {
    '#080b0d': '#111315', '#0d1215': '#171A1D', '#11181c': '#1B1E21',
    '#172126': '#25292D', '#182126': '#303539', '#293338': '#33383C',
    '#344149': '#42474B', '#46545b': '#50575C', '#52636b': '#636A70',
    '#6d7650': '#626A70', '#25342d': '#392E28', '#25443f': '#354247',
    '#e8e1d2': '#E9E8E3', '#87949a': '#A5ABB0', '#27d7c4': '#69C8CE',
    '#f2a900': '#FF6B35', '#ffaa00': '#FF6B35', '#f4e9d0': '#E9E8E3',
}
_LIGHT_ENAMEL = {
    '#f2f2f0': '#E5E6E3', '#e6e6e2': '#F3F4F1', '#e8e8e4': '#F3F4F1',
    '#1c1c1c': '#202529', '#b8bfc4': '#C0C5C5', '#c7cdd0': '#C0C5C5',
    '#d2d6d8': '#D4D8D8', '#a9b2b8': '#949DA1', '#9aa48a': '#869194',
    '#0f8a7d': '#126C76', '#c46a00': '#B83D12', '#b7791f': '#B83D12',
    '#a8560a': '#B83D12', '#5a666c': '#566068', '#9aa1a5': '#687177',
    '#cde7e1': '#FBE5D9', '#cfe6e0': '#DCE9EB', '#e6f0ee': '#E9EFF0',
}


def _deck_colors(style, light):
    palette = _LIGHT_ENAMEL if light else _MISSION_CONTROL
    return re.sub(r'#[0-9a-fA-F]{6}(?![0-9a-fA-F])',
                  lambda m: palette.get(m.group(0).lower(), m.group(0)), style)


FLIGHT_DECK_CONTROLS = """
/* Flight hardware: enamel fascia, recessed controls, and orange index marks. */
QFrame#MissionHeader {
    background-color: #172126;
    border: 1px solid #52636B;
    border-top: 3px solid #F2A900;
}
QWidget#MissionMark { background-color: transparent; }
QLabel#MissionTitle, QLabel#MissionCaption, QLabel#SourceLegend {
    background-color: transparent;
    border: none;
    font-family: "Consolas", "DejaVu Sans Mono", monospace;
}
QLabel#MissionTitle { color: #E8E1D2; font-size: 26px; font-weight: bold; letter-spacing: 2px; }
QLabel#MissionCaption { color: #87949A; font-size: 10px; letter-spacing: 1px; }
QLabel#SourceLegend { color: #27D7C4; font-size: 10px; font-weight: bold; letter-spacing: 2px; }
QComboBox#DataSourceSelector {
    border-radius: 0; border-left: 3px solid #F2A900; padding: 6px 28px 6px 9px;
}
QComboBox#DataSourceSelector:hover:enabled, QComboBox#DataSourceSelector:focus {
    border-color: #27D7C4;
}
QComboBox#DataSourceSelector:disabled { border-left-color: #6D7650; }
QToolButton#HelpButton, QToolButton#SettingsButton { border-radius: 0; padding: 0; }
QStatusBar {
    background-color: #172126; color: #E8E1D2;
    border-top: 1px solid #52636B; border-left: 5px solid #F2A900;
}
QStatusBar::item { border: none; }
QWidget#SearchPanel { background-color: #11181C; }
QWidget#SearchPanel QLabel, QLabel#DossierSectionTitle, QGroupBox#ChartParameters QLabel { background-color: transparent; }
QLabel#EmptyState { background-color: transparent; color: #87949A; padding: 8px; }
QPushButton#CompareAction { border-radius: 0; border-left: 3px solid #F2A900; }
QListWidget#RecordList { border-radius: 0; border-top: 2px solid #52636B; }
QTabBar::tab { margin-right: 4px; border-bottom: 3px solid #6D7650; }
QTabBar::tab:!selected:hover { color: #E8E1D2; border-bottom-color: #27D7C4; }
QTabBar::tab:selected { border-bottom: 3px solid #F2A900; }
QTabBar#DossierTabBar::tab:selected { border-bottom-color: transparent; }
QTextEdit, QTableWidget {
    background-color: #0D1215; color: #E8E1D2;
    border: 1px solid #46545B; selection-background-color: #25443F;
    selection-color: #E8E1D2; gridline-color: #293338;
}
QTableWidget { alternate-background-color: #11181C; }
QHeaderView::section {
    background-color: #11181C; color: #27D7C4;
    border: 1px solid #46545B; padding: 6px; font-weight: bold;
}
QMenu { background-color: #11181C; color: #E8E1D2; border: 1px solid #52636B; padding: 4px; }
QMenu::item { padding: 6px 24px; }
QMenu::item:selected { background-color: #25443F; color: #F2A900; }
QMenu::separator { height: 1px; background-color: #46545B; margin: 4px; }
QPushButton:focus, QToolButton:focus { border: 1px solid #F2A900; }
QToolButton:pressed { background-color: #25443F; color: #F2A900; }
QToolButton:disabled, QComboBox:disabled, QLineEdit:disabled { color: #87949A; border-color: #293338; }
QCheckBox { spacing: 7px; }
QCheckBox::indicator { width: 12px; height: 12px; border: 1px solid #87949A; background-color: #0D1215; border-radius: 1px; }
QCheckBox::indicator:checked { background-color: #F2A900; border: 3px solid #46545B; }
QCheckBox::indicator:indeterminate { background-color: #27D7C4; border: 3px solid #46545B; }
QCheckBox::indicator:hover { border-color: #27D7C4; }
QCheckBox:focus { color: #F2A900; }
QSlider::groove:horizontal { height: 4px; background-color: #293338; border: 1px solid #46545B; }
QSlider::sub-page:horizontal { background-color: #6D7650; }
QSlider::handle:horizontal { width: 10px; margin: -6px 0; background-color: #F2A900; border: 1px solid #52636B; border-radius: 1px; }
QSlider::handle:horizontal:hover { background-color: #27D7C4; }
QScrollBar:horizontal { background-color: #11181C; height: 8px; }
QScrollBar::handle:horizontal { background-color: #6D7650; min-width: 24px; }
QScrollBar::handle:horizontal:hover { background-color: #F2A900; }
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width: 0px; }
"""

# 背景图存在时，卡片/面板等背景的统一不透明度（0-255，越小越透，背景越清晰）。
BACKGROUND_OVERLAY_ALPHA = 72



def set_background_active(flag):
    """标记当前是否启用了背景图（影响内联样式表的不透明度）。"""
    set_appearance(replace(_appearance, background=bool(flag)))


def is_background_active():
    return _appearance.background


# 匹配内联样式表里的背景色（#RGB/#RRGGBB/#RRGGBBAA 或 rgb()/rgba()）。
_QSS_BG_COLOR_PATTERN = re.compile(
    r"(background(?:-color)?\s*:\s*)(#[0-9a-fA-F]{3,8}|rgba?\([^)]*\))",
    re.IGNORECASE,
)


def _color_to_rgba(color, alpha):
    """把颜色字符串解析为 (r, g, b, a)，无法解析时返回 None。"""
    text = color.strip()
    if text.startswith("#"):
        hex_digits = text[1:]
        if len(hex_digits) == 3:
            hex_digits = "".join(ch * 2 for ch in hex_digits)
        if len(hex_digits) == 6:
            return (int(hex_digits[0:2], 16), int(hex_digits[2:4], 16),
                    int(hex_digits[4:6], 16), alpha)
        if len(hex_digits) == 8:
            return (int(hex_digits[0:2], 16), int(hex_digits[2:4], 16),
                    int(hex_digits[4:6], 16), min(int(hex_digits[6:8], 16), alpha))
        return None
    match = re.match(r"rgba?\(([^)]*)\)", text, re.IGNORECASE)
    if not match:
        return None
    parts = [p for p in re.split(r"[,\s/]+", match.group(1).strip()) if p]
    if len(parts) < 3:
        return None
    try:
        r, g, b = (int(float(parts[0])), int(float(parts[1])), int(float(parts[2])))
    except ValueError:
        return None
    out_alpha = alpha
    if len(parts) >= 4:
        try:
            existing = float(parts[3])
            existing_alpha = int(existing * 255) if existing <= 1.0 else int(existing)
            out_alpha = min(existing_alpha, alpha)
        except ValueError:
            pass
    return r, g, b, out_alpha


def _make_qss_translucent(style, alpha=BACKGROUND_OVERLAY_ALPHA):
    """把样式表中不透明的背景色统一改为半透明，让背景图透出。"""
    if not style:
        return style

    def repl(match):
        rgba = _color_to_rgba(match.group(2), alpha)
        if rgba is None:
            return match.group(0)
        return f"{match.group(1)}rgba({rgba[0]}, {rgba[1]}, {rgba[2]}, {rgba[3]})"

    return _QSS_BG_COLOR_PATTERN.sub(repl, style)


def _translate_qss(style):
    """按当前主题与背景状态翻译内联样式表。

    - 浅色主题：把深色配色映射为浅色配色；
    - 背景图启用：把不透明背景改为半透明，让背景图透出；
    - 字号调整：缩放显式设置的像素字号。
    """
    return _translate_qss_cached(style, is_light_theme(), _appearance.background, _appearance.font_scale)


@lru_cache(maxsize=2048)
def _translate_qss_cached(style, light, background, font_scale):
    if not style:
        return style
    result = _scale_qss_fonts(style, font_scale)
    if light:
        result = _QSS_PATTERN.sub(lambda m: _DARK_TO_LIGHT[m.group(0).lower()], result)
    result = _deck_colors(result, light)
    if background:
        result = _make_qss_translucent(result)
    return result


_QWidget_setStyleSheet = QWidget.setStyleSheet


def _themed_setStyleSheet(self, style):
    # 记录原始（深色）样式，供主题切换时重新着色。
    try:
        self._orig_qss = style
    except Exception:
        pass
    translated = _translate_qss(style)
    if self.styleSheet() != translated:
        _QWidget_setStyleSheet(self, translated)


QWidget.setStyleSheet = _themed_setStyleSheet


def _refresh_inline(widget):
    original = getattr(widget, '_orig_qss', None)
    if original is not None:
        translated = _translate_qss(original)
        if widget.styleSheet() != translated:
            _QWidget_setStyleSheet(widget, translated)


class _ThemeShowFilter(QObject):
    """Translate only once on next show, even after multiple hidden changes."""

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Show:
            obj.removeEventFilter(self)
            obj._theme_filter_installed = False
            _refresh_inline(obj)
        return False


def retheme_widgets(root=None):
    """Refresh visible inline styles and defer hidden controls until needed."""
    app = QApplication.instance()
    if app is None:
        return
    if not hasattr(app, '_theme_show_filter'):
        app._theme_show_filter = _ThemeShowFilter(app)
    for top in ([root] if root is not None else app.topLevelWidgets()):
        for widget in [top, *top.findChildren(QWidget)]:
            if not getattr(widget, '_orig_qss', None):
                continue
            try:
                if widget.isVisible():
                    _refresh_inline(widget)
                elif not getattr(widget, '_theme_filter_installed', False):
                    widget.installEventFilter(app._theme_show_filter)
                    widget._theme_filter_installed = True
            except RuntimeError:
                # A preceding style change may have deleted a transient child.
                continue


# 对比窗口内数据表格统一样式，保证各对比栏（含武器对比页的详细数据表）背景一致。
COMPARE_TABLE_STYLE = """
    QTableWidget { background-color: #0A0F12; color: #b8c4cc; gridline-color: #292929;
                   border: 1px solid #333333; alternate-background-color: #11181C; }
    QTableWidget::item { padding: 5px; }
    QTableWidget::item:selected { background-color: #20483f; color: #FFFFFF; }
    QHeaderView::section { background-color: #11181C; color: #00ffff; padding: 6px;
                           border: 1px solid #292929; font-weight: bold; }
"""
