"""Qt 主题、全局样式与图表配色。"""

import re
from dataclasses import dataclass, replace
from functools import lru_cache

from PySide6.QtCore import QEvent, QObject, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPalette, QPen, QPixmap
from PySide6.QtWidgets import QApplication, QWidget

from badata.core.app_settings import DEFAULT_FONT_SCALE


@dataclass(frozen=True)
class Appearance:
    theme: str = 'dark'
    font_scale: int = DEFAULT_FONT_SCALE
    background: bool = False
    accent: str = 'orange'
    density: str = 'standard'

    @classmethod
    def from_settings(cls, settings, background=False):
        theme = settings.get('theme', 'system')
        if theme == 'system':
            theme = 'dark' if QApplication.styleHints().colorScheme() == Qt.ColorScheme.Dark else 'light'
        return cls(theme, settings.get('font_scale', DEFAULT_FONT_SCALE), background,
                   settings.get('accent', 'orange'), settings.get('density', 'standard'))


_appearance = Appearance()


# Light and dark values mirror the final orbit prototype, including its accent overrides.
_BASE = {
    'bg': ('#E8E7E1', '#171E23'), 'sheet': ('#F8F8F4', '#222C32'),
    'strip': ('#E8EAE7', '#303D43'), 'line': ('#C5C9C6', '#445158'),
    'ink': ('#1B2B35', '#F1F2ED'), 'soft': ('#52616A', '#B0BEC5'),
    'onkey': ('#FFFFFF', '#20170F'), 'panelnav': ('#DEDFD9', '#1B252C'),
    'night': ('#162935', '#111E26'), 'haze': ('#D5E3E7', '#CCDCE2'),
    'up': ('#177148', '#81D9A2'), 'down': ('#A03932', '#FF9C8D'),
}
_ACCENTS = {
    'orange': (('#AB3816', '#FFC269'), ('#FF6B32', '#EFAE4D')),
    'blue': (('#155E80', '#87D7FF'), ('#7BCBE6', '#83DAFB')),
    'amber': (('#8B4700', '#FFCB85'), ('#FAB445', '#FFD181')),
}


def _mix(base, tint, percent):
    rgb = [round((int(base[i:i+2], 16) * (100-percent) + int(tint[i:i+2], 16) * percent) / 100)
           for i in (1, 3, 5)]
    return '#%02X%02X%02X' % tuple(rgb)


@lru_cache(maxsize=6)
def _colors(light, accent):
    index = 0 if light else 1
    colors = {role: pair[index] for role, pair in _BASE.items()}
    key, marker = _ACCENTS[accent]
    secondary = ('#984021', '#F7B581') if accent == 'blue' else ('#1C6083', '#92CAFE')
    colors.update(key=key[index], orange=marker[index], ochre=secondary[index],
                  selected=_mix(colors['sheet'], key[index], 10),
                  hover=_mix(colors['sheet'], secondary[index], 9),
                  active=_mix(key[index], colors['ink'], 15))
    return colors


def orbit_colors():
    """Read the current orbit palette at paint time."""
    return _colors(is_light_theme(), _appearance.accent)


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
    style = compose_stylesheet(current_theme(), _appearance.background, _appearance.font_scale,
                               accent=_appearance.accent, density=_appearance.density)
    if window.styleSheet() == style:
        return False
    # Custom painters and unstyled viewports read palette roles directly.
    palette = window.palette()
    colors = orbit_colors()
    for role, key in ((QPalette.Window, 'bg'), (QPalette.WindowText, 'ink'), (QPalette.Text, 'ink'),
                      (QPalette.Base, 'sheet'), (QPalette.AlternateBase, 'strip'), (QPalette.Mid, 'line'),
                      (QPalette.Highlight, 'key'), (QPalette.HighlightedText, 'onkey'),
                      (QPalette.PlaceholderText, 'soft'), (QPalette.Link, 'ochre')):
        palette.setColor(role, QColor(colors[key]))
    window.setPalette(palette)
    _QWidget_setStyleSheet(window, style)
    return True


@lru_cache(maxsize=48)
def compose_stylesheet(theme, has_background=False, font_scale=DEFAULT_FONT_SCALE, *,
                       accent='orange', density='standard'):
    """Scope the shell, workspaces and floating pages to their owning window."""
    colors = _colors(theme == 'light', accent)
    compact = density == 'compact'
    sizes = dict(button='3px 7px' if compact else '6px 10px',
                 field='2px 6px' if compact else '5px 8px',
                 pad='5px' if compact else '10px', cell='2px 6px' if compact else '5px 8px',
                 nav='5px 8px' if compact else '9px 10px', tab='4px 9px' if compact else '7px 13px')
    # Background images show through the workspace. Keep text fields and popup surfaces opaque.
    surfaces = _SURFACES.format(**colors)
    if has_background:
        surfaces = _make_qss_translucent(surfaces, 160)
    return surfaces + _scale_qss_fonts(_CONTROLS.format(**colors, **sizes), font_scale)


_SURFACES = """
QMainWindow {{ background-color: {bg}; }}
QWidget[orbit="panel"], QWidget#SearchPanel, QGroupBox {{
    background-color: {sheet}; border: 1px solid {line}; border-radius: 5px;
}}
QWidget[orbit="strip"] {{ background-color: {strip}; border: 1px solid {line}; border-radius: 4px; }}
QWidget[orbit="rail"] {{ background-color: {panelnav}; border: none; border-right: 1px solid {line}; }}
QTabWidget::pane {{ background-color: {bg}; border: 1px solid {line}; }}
"""

_CONTROLS = """
QWidget {{
    color: {ink}; font-family: "Segoe UI", "Microsoft YaHei UI", "PingFang SC", sans-serif;
    font-size: 14px; selection-background-color: {selected}; selection-color: {ink};
}}
QDialog, QMessageBox, FloatingTabWindow {{ background-color: {bg}; }}
QLabel, QCheckBox, QRadioButton, QScrollArea, QStackedWidget {{ background-color: transparent; }}
QScrollArea {{ border: none; }}
QScrollArea > QWidget > QWidget {{ background-color: transparent; }}
QLabel[orbit="title"] {{ font-size: 21px; font-weight: bold; }}
QLabel[orbit="heading"], QLabel#DossierSectionTitle {{
    font-size: 15px; font-weight: bold; border-left: 4px solid {orange}; padding-left: 8px;
}}
QLabel[orbit="meta"], QLabel#EmptyState {{ color: {soft}; font-size: 12px; }}
QLabel[orbit="mono"] {{
    font-family: "Cascadia Mono", Consolas, monospace; font-size: 12px; font-weight: 600; color: {soft};
}}
QLabel[orbit="key"] {{ color: {key}; font-weight: bold; }}
QLabel[orbit="instrument"] {{
    font-family: "Cascadia Mono", Consolas, monospace; font-size: 19px; font-weight: 700;
    color: {ink}; background-color: transparent;
}}
QFrame#UnitDossierHeader, QFrame#OrdnanceDossierHeader {{
    background-color: {night}; border: none; border-bottom: 3px solid {orange}; border-radius: 5px;
}}
QFrame#UnitDossierHeader QLabel[orbit="heroTitle"], QFrame#OrdnanceDossierHeader QLabel[orbit="heroTitle"] {{
    color: #FCF7E9; font-family: "Arial Narrow", Arial, sans-serif; font-size: 24px; font-weight: 800;
}}
QFrame#UnitDossierHeader QLabel[orbit="heroMeta"], QFrame#OrdnanceDossierHeader QLabel[orbit="heroMeta"] {{
    color: {haze}; font-size: 12px;
}}
WeaponAmmoCard {{ background: {sheet}; border: 1px solid {line}; border-left: 3px solid {orange}; border-radius: 4px; }}
QLabel[orbit="recordLink"] {{ color: {ochre}; font-weight: bold; }}
QGroupBox {{ padding: {pad}; padding-top: 13px; margin-top: 11px; }}
QGroupBox::title {{
    subcontrol-origin: margin; left: 10px; padding: 0 6px; color: {ink};
    border-left: 4px solid {orange}; background-color: {sheet}; font-size: 15px; font-weight: bold;
}}
QGroupBox#ChartParameters {{ border-top: 2px solid {ochre}; }}
QToolTip {{ background-color: {sheet}; color: {ink}; padding: 5px; border: 1px solid {key}; }}
QStatusBar {{ background-color: {sheet}; border-top: 1px solid {line}; color: {soft}; font-size: 12px; }}
QStatusBar::item {{ border: none; }}
QLineEdit, QComboBox, QAbstractSpinBox, QPlainTextEdit, QTextEdit {{
    background-color: {sheet}; color: {ink}; border: 1px solid {line}; border-radius: 4px;
    padding: {field}; font-size: 13px;
}}
QComboBox:editable QLineEdit, QAbstractSpinBox QLineEdit, QAbstractItemView QLineEdit {{
    padding: 0; border: none; background-color: transparent;
}}
QPushButton, QToolButton {{
    background-color: {sheet}; color: {ink}; border: 1px solid {line}; border-radius: 4px;
    padding: {button}; font-size: 13px; font-weight: 500;
}}
QToolButton {{ padding: 3px; }}
QPushButton[orbit="plain"], QToolButton[orbit="plain"] {{
    background-color: transparent; border-color: transparent; color: {soft};
}}
QPushButton:hover:enabled, QToolButton:hover:enabled {{
    border-color: {key}; color: {key}; background-color: {strip};
}}
QPushButton:checked, QToolButton:checked, QPushButton:pressed, QToolButton:pressed {{
    background-color: {selected}; border-color: {key}; color: {key}; font-weight: 600;
}}
QPushButton[orbit="primary"]:enabled, QToolButton[orbit="primary"]:enabled, QPushButton#CompareAction:enabled {{
    background-color: {key}; border-color: {key}; color: {onkey}; font-weight: bold;
}}
QPushButton[orbit="primary"]:enabled:hover, QToolButton[orbit="primary"]:enabled:hover,
QPushButton#CompareAction:enabled:hover {{ background-color: {active}; }}
QPushButton[orbit="nav"], QToolButton[orbit="nav"] {{
    padding: {nav}; text-align: left; background-color: transparent;
    border: 1px solid transparent; border-left: 3px solid transparent; color: {ink};
}}
QPushButton[orbit="nav"]:hover, QToolButton[orbit="nav"]:hover {{ background-color: {strip}; color: {key}; }}
QPushButton[orbit="nav"]:checked, QToolButton[orbit="nav"]:checked {{
    background-color: {sheet}; color: {key}; border-color: {line}; border-left-color: {orange}; font-weight: bold;
}}
QPushButton[orbit="group"], QPushButton[orbit="group"]:checked {{
    background-color: transparent; color: {soft}; text-align: left; font-size: 12px;
    border: 1px solid transparent; padding: 4px 3px; font-weight: bold;
}}
QPushButton[orbit="group"]:hover {{ background-color: {strip}; color: {key}; }}
QPushButton[orbit="group"]:focus {{ border-color: {ochre}; }}
QLineEdit:focus, QComboBox:focus, QAbstractSpinBox:focus, QPlainTextEdit:focus, QTextEdit:focus,
QPushButton:focus, QToolButton:focus, QTableView:focus, QTreeView:focus, QListView:focus {{ border-color: {ochre}; }}
QPushButton:disabled, QToolButton:disabled, QComboBox:disabled, QAbstractSpinBox:disabled,
QLineEdit:disabled, QCheckBox:disabled, QRadioButton:disabled {{ color: {soft}; background-color: {strip}; }}
QAbstractItemView {{
    background-color: {sheet}; alternate-background-color: {strip}; color: {ink};
    border: 1px solid {line}; border-radius: 4px; selection-background-color: {selected}; selection-color: {ink};
}}
QComboBox QAbstractItemView, QMenu {{ background-color: {sheet}; color: {ink}; border: 1px solid {line}; }}
QMenu {{ padding: 4px; }}
QMenu::item {{ padding: 6px 24px; }}
QMenu::item:selected {{ background-color: {selected}; color: {key}; }}
QMenu::separator {{ height: 1px; background-color: {line}; margin: 4px; }}
QTableView {{ gridline-color: {line}; font-size: 13px; }}
QTableView::item:hover, QTreeView::item:hover, QListView::item:hover {{ background-color: {hover}; }}
QHeaderView::section, QTableCornerButton::section {{
    background-color: {strip}; color: {soft}; font-size: 12px; font-weight: 600;
    padding: {cell}; border: none; border-bottom: 1px solid {line}; border-right: 1px solid {line};
}}
QListWidget::item {{ padding: {cell}; border-left: 3px solid transparent; }}
QListWidget::item:hover {{ background-color: {hover}; border-left-color: {ochre}; }}
QListWidget::item:selected {{ background-color: {selected}; border-left-color: {orange}; color: {key}; }}
QTabBar::tab {{
    background-color: {strip}; color: {soft}; padding: {tab}; border: 1px solid {line};
    border-bottom: 3px solid {line}; margin-right: 2px; font-size: 13px;
}}
QTabBar::tab:hover {{ background-color: {hover}; color: {ink}; border-bottom-color: {ochre}; }}
QTabBar::tab:selected {{ background-color: {sheet}; color: {key}; font-weight: bold; border-bottom-color: {orange}; }}
QTabBar#DossierTabBar::tab:selected {{ border-bottom-color: transparent; }}
QTabBar#DocumentBar::tab {{ padding: 4px 7px; }}
QTabBar#DocumentBar QToolButton[orbit="plain"] {{ padding: 0 3px; font-size: 15px; }}
QCheckBox, QRadioButton {{ spacing: 6px; }}
QCheckBox::indicator, QRadioButton::indicator {{
    width: 14px; height: 14px; border: 1px solid {soft}; background-color: {sheet}; border-radius: 3px;
}}
QRadioButton::indicator {{ border-radius: 7px; }}
QCheckBox::indicator:checked, QRadioButton::indicator:checked {{ background-color: {key}; border: 3px solid {line}; }}
QCheckBox::indicator:indeterminate {{ background-color: {ochre}; border: 3px solid {line}; }}
QCheckBox::indicator:hover, QRadioButton::indicator:hover {{ border-color: {key}; }}
QCheckBox:focus, QRadioButton:focus {{ color: {key}; }}
QSplitter::handle {{ background-color: {line}; width: 2px; height: 2px; }}
QSplitter::handle:hover {{ background-color: {ochre}; }}
QSlider::groove:horizontal {{ height: 4px; background-color: {line}; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background-color: {ochre}; }}
QSlider::handle:horizontal {{ width: 12px; margin: -5px 0; background-color: {key}; border-radius: 3px; }}
QScrollBar:vertical {{ background-color: {strip}; width: 9px; }}
QScrollBar:horizontal {{ background-color: {strip}; height: 9px; }}
QScrollBar::handle {{ background-color: {soft}; border-radius: 3px; min-width: 22px; min-height: 22px; }}
QScrollBar::handle:hover {{ background-color: {key}; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QProgressBar {{
    background-color: {sheet}; border: 1px solid {line}; border-radius: 3px;
    color: {ink}; text-align: center; font-family: "Cascadia Mono", Consolas, monospace; font-size: 12px;
}}
QProgressBar::chunk {{ background-color: {selected}; border-right: 2px solid {key}; }}
QProgressBar#SceneProgress::chunk {{ background-color: {key}; }}
QFrame#MissionHeader {{ background-color: {night}; border: none; border-bottom: 3px solid {orange}; }}
QFrame#MissionHeader QLabel {{ background-color: transparent; color: #EBF0EE; }}
QFrame#MissionHeader QLabel#MissionTitle {{
    font-family: Arial; font-size: 26px; font-weight: 900; font-style: italic; letter-spacing: -1px; color: #F7F7EE;
}}
QFrame#MissionHeader QLabel#MissionCaption, QFrame#MissionHeader QLabel#SourceLegend {{
    font-family: "Cascadia Mono", Consolas, monospace; font-size: 11px; color: {haze};
}}
QFrame#MissionHeader QPushButton, QFrame#MissionHeader QToolButton, QFrame#MissionHeader QComboBox {{
    background-color: #263C47; border: 1px solid #52616A; color: #EBF0EE;
}}
QFrame#MissionHeader QComboBox QAbstractItemView {{ background-color: {sheet}; color: {ink}; }}
QFrame#MissionHeader QPushButton:hover, QFrame#MissionHeader QToolButton:hover,
QFrame#MissionHeader QComboBox:hover, QFrame#MissionHeader QPushButton:focus,
QFrame#MissionHeader QToolButton:focus, QFrame#MissionHeader QComboBox:focus {{
    background-color: #38505C; border-color: {orange}; color: #FFFFFF;
}}
QFrame#MissionHeader QToolButton#HelpButton, QFrame#MissionHeader QToolButton#SettingsButton {{ padding: 0; }}
QWidget[orbit="hero"] {{ background-color: {night}; color: #F6F3E9; border: 1px solid #25333B; border-radius: 5px; }}
QWidget[orbit="hero"] QLabel {{ color: #E1E7E8; }}
QLabel[orbit="heroTitle"], QWidget[orbit="hero"] QLabel[orbit="heroTitle"] {{
    font-family: "Arial Narrow", Arial, sans-serif; font-size: 32px; font-weight: 800; color: #FCF7E9;
}}
QLabel[orbit="heroMeta"], QWidget[orbit="hero"] QLabel[orbit="heroMeta"] {{ color: {haze}; font-size: 12px; }}
QWidget[orbit="hero"] QPushButton {{ background-color: #192E3A; color: #E9F1EF; border-color: #708189; }}
QWidget[orbit="hero"] QPushButton:hover {{ background-color: #304755; color: white; border-color: {orange}; }}
QWidget[orbit="hero"] QPushButton[orbit="primary"] {{ background-color: {orange}; color: #151C22; border-color: {orange}; }}
"""


def make_gear_icon(size=32, color=None):
    """用代码绘制一个齿轮图标，避免依赖外部资源文件。"""
    color = color or orbit_colors()['haze']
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
    color = color or orbit_colors()['haze']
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
    return QColor(orbit_colors()['sheet'])


def chart_grid():
    return QColor(orbit_colors()['line'])


def chart_axis():
    return QColor(orbit_colors()['soft'])


def chart_tick():
    return QColor(orbit_colors()['soft'])


def chart_text():
    return QColor(orbit_colors()['ink'])


def chart_label():
    return chart_text()


def chart_orange():
    return QColor(orbit_colors()['key'])


def chart_error():
    return QColor(orbit_colors()['down'])


def chart_hover_bg():
    color = chart_bg()
    color.setAlpha(242)
    return color


def chart_hover_text():
    return chart_text()


def chart_series_colors():
    colors = orbit_colors()
    base = [colors[k] for k in ('key', 'ochre', 'up', 'down')]
    extra = (('#7B2FBE', '#786300', '#0B5CAD', '#B5186E') if is_light_theme() else
             ('#C7A3E5', '#E5D49A', '#73ACD4', '#EAA8BB'))
    return [QColor(c) for c in (*base, *extra)]


# Map inline style literals by role so changing accent or light mode is reversible.
_INLINE_ROLES = {
    'bg': ('080b0d', '141414'),
    'sheet': ('0a0f12', '0d1215', '11181c'),
    'strip': ('172126', '1a1a1a', '1f1f1f'),
    'line': ('292929', '293338', '2a2a2a', '333333', '344149', '46545b', '52636b', '6d7650'),
    'selected': ('25342d', '20483f', '25443f', '165044'),
    'hover': ('182126', '172a27'),
    'ink': ('e8e1d2', 'f4e9d0', 'b8c4cc', 'cccccc', 'd0d0d0', 'ffffff'),
    'soft': ('87949a', '888888', '777777', '9aa7b0', 'aabbcc', '59656a', 'aaaaaa'),
    'ochre': ('00ffff', '00aaff', '27d7c4', '33c4ff', '88aacc'),
    'key': ('f2a900', 'ffaa00', 'ffdd33', 'ffcb52'),
    'up': ('58f5cb', '00aa88'),
    'down': ('ff5555',),
}
_ROLE = {'#' + token: role for role, tokens in _INLINE_ROLES.items() for token in tokens}
_QSS_PATTERN = re.compile(r'#[0-9a-fA-F]{6}(?![0-9a-fA-F])')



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
    return _translate_qss_cached(style, _appearance)


@lru_cache(maxsize=2048)
def _translate_qss_cached(style, state):
    if not style:
        return style
    colors = _colors(state.theme == 'light', state.accent)

    def translate(match):
        color = match.group(0)
        role = _ROLE.get(color.lower())
        if role is not None:
            return colors[role]
        if state.theme == 'light' and color.lower() in ('#604021', '#3a3020'):
            return colors['selected']
        return color

    result = _QSS_PATTERN.sub(translate, _scale_qss_fonts(style, state.font_scale))
    return _make_qss_translucent(result) if state.background else result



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
