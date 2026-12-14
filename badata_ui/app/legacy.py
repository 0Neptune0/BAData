"""Explicit, import-only compatibility exports for pre-split callers of main."""
import json
import math
import re
import sys
from PySide6.QtCore import (
    QEasingCurve, QEvent, QMimeData, QPointF, QRect, QRectF, QSize, QTimer, QVariantAnimation, Qt,
    Signal,
)
from PySide6.QtGui import (
    QColor, QCursor, QDrag, QFont, QFontMetrics, QKeySequence, QPainter, QPalette, QPen, QPixmap,
    QShortcut,
)
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QBoxLayout, QButtonGroup, QCheckBox, QComboBox, QCompleter,
    QDialog, QDoubleSpinBox, QFileDialog, QFormLayout, QFrame, QGridLayout, QGroupBox, QHBoxLayout,
    QHeaderView, QLabel, QLayout, QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QMenu,
    QMessageBox, QPushButton, QScrollArea, QSizePolicy, QSlider, QSpinBox, QSplitter,
    QStackedWidget, QStyle, QStyleOptionHeader, QStyledItemDelegate, QTabBar, QTabWidget,
    QTableWidget, QTableWidgetItem, QTextEdit, QToolButton, QVBoxLayout, QWidget,
)
from badata.battle.armor_mechanics import (
    ARMOR_BYPASS, ARMOR_HEAT, ARMOR_KINETIC, ARMOR_SETTINGS, armor_for_ammo, armor_targeted,
    damage_multiplier, first_positive_range, penetration_at_distance,
)
from badata.battle.combat_mechanics import firing_cycle, missile_accuracy_parameters, missile_hit_chance
from badata.battle.dps_mechanics import (
    DEFAULT_DPS_TARGET, DpsTarget, armor_presets, battle_armor_settings, dps_damage,
    dps_from_damage, estimate_dps, infantry_armor_presets, target_armor_multiplier,
)
from badata.battle.trajectory_preview import (
    BALLISTIC_MISSILE, BOMB_TYPES, DEFAULT_GRAVITY, DIRECT, MISSILE_TYPES, PROFILE_TYPES,
    ammo_number,
)
from badata.catalog.configuration import effective_aim_times, shooting_range
from badata.core.app_settings import AppSettings, FONT_SCALE_OPTIONS, MOTION_OPTIONS
from badata.core.storage_paths import packaged_state_directory, prepare_packaged_state
from badata.data.data_manager import DataManager, iter_squad_weapon_mounts
from badata.data.mod_data import discover_mods, steam_user_data_dirs
from badata.i18n import i18n
from badata.i18n.i18n import get_language, set_language, tr
from badata_ui.app.bootstrap import main
from badata_ui.app.main_window import MainWindow
from badata_ui.app.smoke import _smoke_test
from badata_ui.catalog.cards import WeaponAmmoCard
from badata_ui.catalog.detached import DetachedItemWindow
from badata_ui.catalog.detail import BaseDetailView
from badata_ui.catalog.explorer import GenericExplorerWidget
from badata_ui.catalog.ordnance import AmmunitionDetailView, OrdnanceDetailView, WeaponDetailView
from badata_ui.catalog.presentation import (
    WEAPON_TYPE_NAMES, _calculate_unit_dps_for_compare, _damage_source_text, _dps_steps,
    _dps_with_source, calculate_dps, dps_target_text, get_unit_type_name, get_weapon_type_name,
    parse_armor, target_armor_text,
)
from badata_ui.catalog.unit.page import UnitDetailView
from badata_ui.chart_exploration import ChartSample
from badata_ui.chart_legend import LegendChart
from badata_ui.chart_toolbar import ChartParameterGroup, ChartToolFlow
from badata_ui.charts.comparison import AmmoDropZone, ComparisonBarChartWidget, UnitResistanceChartPanel
from badata_ui.charts.damage import (
    ArmorDamageChartWidget, DamageChartWidget, PenetrationDistanceChartWidget,
)
from badata_ui.charts.performance import (
    MultiUnitDPSChartWidget, UnitAmmoPerformanceChartWidget, UnitDPSChartWidget,
)
from badata_ui.charts.range_display import WeaponRangeWidget
from badata_ui.charts.readout import ChartReadoutHost
from badata_ui.charts.turn_panels import TurnChartPanel, TurnRadiusComparePanel
from badata_ui.charts.turn_radius import TurnRadiusArcWidget, TurnRadiusChartWidget
from badata_ui.charts.turn_time import TurnTimeChartWidget
from badata_ui.common.drag_drop import (
    DraggableItemList, ItemDragHandle, make_item_drag_pixmap, start_item_drag,
)
from badata_ui.common.widgets import (
    ClickableFrame, ClickableLabel, CollapsibleSectionWidget, CompactCollapsibleSection,
)
from badata_ui.compare_matrix import CopyableTable, FrozenCompareTable
from badata_ui.comparison.artwork import _COMPARE_THUMBNAIL_SIZE, _add_compare_artwork
from badata_ui.comparison.details import CompareDetailWidget
from badata_ui.comparison.panels import AmmoPerfChartPanel, ArmorDamageChartPanel
from badata_ui.comparison.tables import CompareCellDelegate, CompareTableHeader, _COMPARE_STATES
from badata_ui.comparison.workspace import CompareDialog
from badata_ui.dps_target import DpsTargetEditor
from badata_ui.help.page import HelpPage
from badata_ui.item_drop import CompareDropZone, ITEM_MIME_TYPE, build_item_mime
from badata_ui.layout_motion import DossierTabs, RevealArea
from badata_ui.motion import FadeIn, animation_duration, motion_policy
from badata_ui.record_artwork import ArtworkIcons, RecordArtwork, set_artwork_source
from badata_ui.saved_comparison_dialogs import (
    open_dialog as open_saved_comparison, save_dialog as save_named_comparison,
)
from badata_ui.settings.page import FrostedSegmentedControl, SettingsPage
from badata_ui.shell.detachable_tabs import DetachableTabWidget, DockTabButton, FloatingTabWindow
from badata_ui.shell.header import MissionMark
from badata_ui.theme import (
    COMPARE_TABLE_STYLE, apply_window_stylesheet, chart_axis, chart_bg, chart_error, chart_grid,
    chart_label, chart_orange, chart_series_colors, chart_text, chart_tick, current_theme,
    is_light_theme, make_gear_icon, make_help_icon, retheme_widgets, set_background_active,
    set_current_theme, set_font_scale,
)
from badata_ui.tour import TourOverlay
from badata_ui.trajectory_charts import (
    MountedAmmoCharts, TrajectoryComparison, TrajectoryPanel, _LaunchToolbar, ammunition_envelope,
    get_trajectory_type_name, missile_trajectory_section, mounted_chart_ammunition,
    mounted_flight_band,
)
from badata_ui.view_filters import comparison_row_visibility, filter_browser_records, sort_browser_records
from pathlib import Path


def __getattr__(name):
    if name == "BattleDialog":
        from badata_ui.battle_dialog import BattleDialog
        return BattleDialog
    raise AttributeError(name)
