"""Workbench for the fictional game battle simulator."""
import json
from collections.abc import Mapping
from dataclasses import dataclass, replace
from html import escape
from random import Random
from queue import Empty, SimpleQueue
from secrets import randbelow
from threading import Event, Thread
from types import MappingProxyType

from PySide6.QtCore import QEvent, QSize, QTimer, Qt, Signal
from PySide6.QtWidgets import (
    QApplication, QAbstractItemView, QBoxLayout, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout,
    QButtonGroup, QFrame, QGroupBox, QHBoxLayout, QHeaderView, QLabel, QMessageBox,
    QProgressBar, QPushButton, QPlainTextEdit, QScrollArea, QSizePolicy, QSpinBox, QSplitter, QStackedWidget, QTableWidget,
    QTableWidgetItem, QTabWidget, QToolButton, QVBoxLayout, QWidget,
)

from badata_ui.battle_analysis_view import CQC_EVENTS, CQC_STOCK_NOTE, EVENTS, single_evidence
from badata_ui.battle_batch_results import BatchResultsPanel
from badata_ui.battle_interaction_plots import SingleBattlePlot
from badata_ui.battle_matrix import unit_picker
from badata_ui.battle_scene import BattleScene
from badata_ui.battle_reports import BatchEvidencePanel, DistanceOptions
from badata.battle.battle_distance import DEFAULT_WORK_CAP, plan_distance_scan
from badata.battle.battle_job import BattleJob
from badata.battle.battle_reversal import confirmation_distances, confirmation_seed, confirm_reversal_brackets
from badata.battle.battle_scan_job import extra_point_limit, reversal_samples, run_scan
from badata_ui.item_drop import ITEM_MIME_TYPE
from badata_ui.motion import FadeIn, animation_duration, motion_policy
from badata_ui.record_artwork import ArtworkIcons
from badata_ui.tour import TourOverlay
from badata.battle.battle_batch import batch_worker_count, scenario_units, simulate_scenarios
from badata.battle.battle_components import COMPONENTS
from badata.battle.battle_cqc import cqc_mounts, cqc_settings, is_cqc_scenario
from badata.battle.battle_morale import level
from badata.battle.battle_simulation import BattleBuilding, configured_battle_unit, simulate_battle
from badata.battle.dps_mechanics import battle_armor_settings
from badata.core.freedom_arrow import FA_0914_BUILD
from badata.i18n.badata_copy_terms import MATCHUP_TITLE
from badata.i18n.i18n import tr
from badata_ui.common.base_page import BasePage
from PySide6.QtCore import QSignalBlocker
from badata_ui.common.static_copy import caption, combo_captions, header_captions, refresh_static, static_text, tab_captions

_COMPONENT_LABELS = dict(optics='光学系统', mobility='机动系统', targeting='火控系统', loading='装填系统')
_CQC_SCENE_NOTE = '本工具用步兵间水平距离恰为 0 米来表示共处同一建筑区段；这不是游戏内的触发距离。'
_CQC_COVERAGE_NOTE = 'CQB 不模拟弹体飞行，不使用高程、手动掩体减伤或建筑参数；这些设置保留给原版弹体模型。'
_FA_MODEL_NOTE = ('超压装甲混合与航空眩晕按 0.9.14 build 532 的规则估算，尚未在游戏中实测。眩晕仅计直击。',
                  'Armor blending and air stun are estimates based on 0.9.14 build 532, pending in-game verification. '
                  'Only direct hits count toward stun.')


def _single_mode_text(use_cqc, cqc_scene, profile):
    if use_cqc:
        tick, chance = profile
        return tr('CQB 模型 · 游戏结算间隔 {tick:g} s · 游戏基础命中率 {chance:.6g}%').format(
            tick=tick, chance=chance * 100)
    text = tr('原版弹体模型')
    if cqc_scene and profile is None:
        text += ' · ' + tr('CQB 不可用：当前游戏数据缺少有效的 CQCTick 或 CQCChance。')
    return text


def _run_batch(messages, stop, units, alternate, scenarios, settings, trials, seed, morale, elevations,
               analyze=False, alternate_morale=None):
    try:
        result = simulate_scenarios(units, alternate, scenarios, settings, trials=trials, seed=seed,
                                morale=morale, elevations=elevations, cancelled=stop.is_set,
                                progress=lambda count: messages.put(('progress', count)),
                                workers=batch_worker_count(trials, len(scenarios), alternate is not None),
                                auto_parallel=True, analyze=analyze, alternate_morale=alternate_morale)
        messages.put(('result', result))
    except Exception as error:
        messages.put(('error', str(error)))


def _run_scan(messages, stop, job: BattleJob, scenarios):
    try:
        messages.put(('scan', run_scan(job, scenarios, stop.is_set,
                                       lambda count: messages.put(('progress', count)),
                                       refinement=lambda count: messages.put(('refinement', count)),
                                       **({'stage': lambda *round_info: messages.put(('stage', round_info))}
                                          if job.adaptive else {}))))
    except Exception as error:
        messages.put(('error', str(error)))


def _number(minimum, maximum, value, suffix):
    box = QDoubleSpinBox()
    box.setRange(minimum, maximum)
    box.setValue(value)
    box.setSuffix(suffix)
    return box


def _text(text=''):
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    return label


_THUMBNAIL_SIZE = (48, 26)
_TIMELINE_ICON_SIZE = (36, 20)


def _timeline_mount_records(unit, use_cqc):
    """Resolve each named pair against this report's source-side loadout."""
    pairs = {}
    loadout = ((mount.weapon, ammo) for mount, ammo, _ in cqc_mounts(unit)) if use_cqc else (
        (mount.weapon, ammo) for mount in unit.mounts for ammo, _ in mount.ammunition)
    for weapon, ammo in loadout:
        names = tuple(record.get('HUDName') or record.get('Name') or
                      ('' if use_cqc else str(record['Id'])) for record in (weapon, ammo))
        weapons, ammunitions = pairs.setdefault(names, ({}, {}))
        weapons[weapon.get('Id')] = weapon
        ammunitions[ammo.get('Id')] = ammo
    # Timeline events don't retain IDs. Don't guess if a name matches multiple records.
    return {names: tuple(next(iter(records.values())) if len(records) == 1 and None not in records else None
                         for records in kinds) for names, kinds in pairs.items()}


def _show_thumbnail(label, icon):
    label.setPixmap(icon.pixmap(QSize(*_THUMBNAIL_SIZE), label.devicePixelRatioF()))
    label.setVisible(not icon.isNull())


def _form(parent):
    form = QFormLayout(parent)
    form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
    form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
    return form


def _add_field(form, key, field, **values):
    label = static_text(_text(), key, **values)
    label.setBuddy(field)
    form.addRow(label, field)


class _SideEditor(QGroupBox):
    unit_changed = Signal()

    def __init__(self, dm, label, parent=None, *, preview=True):
        super().__init__(label, parent)
        self.dm = dm
        self._preview_enabled = preview
        self.unit_id = None

        self.cover = _number(0, 100, 0, '%')
        self.elevation = _number(-50000, 50000, 0, ' m')
        self.elevation.setToolTip(tr('相对于共同基准的地面高度；直升机在该地面上方 40 米静止交战。'))
        self.facing = QComboBox()
        for text, value in (('正面', 'Front'), ('侧面', 'Sides'), ('后方', 'Rear')):
            self.facing.addItem(tr(text), value)
        self.preview = _text()
        self.preview_thumbnail = QLabel(self)
        self.preview_thumbnail.hide()
        self._preview_artwork = ArtworkIcons(self)
        self._preview_record = None
        self.option_panel = QWidget()
        self.option_form = _form(self.option_panel)
        self.option_form.setContentsMargins(0, 0, 0, 0)
        self.options = []
        form = _form(self)
        form.addRow(self.option_panel)
        _add_field(form, '受击方向', self.facing)
        _add_field(form, '掩体减伤', self.cover)
        rules = getattr(dm, 'battle_rules', None)
        forest_damage = getattr(rules, 'forest_damage_taken', None)
        if forest_damage is not None:
            forest = static_text(QPushButton(autoDefault=False), '使用森林减伤')
            forest.clicked.connect(lambda: self.cover.setValue((1 - forest_damage) * 100))
            form.addRow(forest)
        self.require_contact = static_text(QCheckBox(), '开火前需要侦察到目标')
        self.approach_speed = _number(0, 200, 0, ' m/s')
        self.approach_speed.setToolTip(tr('仅用于首次接敌；开火后停止移动。0 表示原地等待。'))
        if getattr(rules, 'is_freedom_arrow', False):
            form.addRow(self.require_contact)
            _add_field(form, '接敌速度', self.approach_speed)
        else:
            self.require_contact.hide()
            self.approach_speed.hide()
        _add_field(form, '地面高程', self.elevation)
        self.garrison = static_text(QCheckBox(), '进驻建筑')
        self.building_panel = QWidget()
        building = _form(self.building_panel)
        building.setContentsMargins(0, 0, 0, 0)
        self.building_health = _number(1, 100000, 100, ' HP')
        self.building_width = _number(1, 500, 10, ' m')
        self.building_length = _number(1, 500, 10, ' m')
        self.building_height = _number(1, 500, 5, ' m')
        self.building_protection = _number(-1, 100, -1, '%')
        rules = getattr(dm, 'battle_rules', None)
        building_floor = getattr(rules, 'building_damage_floor', None)
        self.building_protection.setSpecialValueText(tr('按驻军人数') if building_floor is None else tr('按机制档'))
        self.building_threshold = _number(0, 1000, 5, ' HP')
        collapse = getattr(rules, 'building_collapse_percent', None)
        self.building_collapse = _number(0, 100, 60 if collapse is None else collapse, '%')
        for label, widget in (('建筑生命', self.building_health), ('建筑宽度', self.building_width),
                              ('建筑长度', self.building_length), ('建筑高度', self.building_height),
                              ('驻军减伤', self.building_protection), ('结构伤害阈值', self.building_threshold),
                              ('倒塌阵亡率', self.building_collapse)):
            _add_field(building, label, widget)
        self.component_damage = static_text(QCheckBox(checked=True), '模拟载具部件损坏')
        self.component_damage.setToolTip(tr('仅地面载具；静态交战不模拟移动、视野或维修。'))
        form.addRow(self.component_damage)
        form.addRow(self.garrison)
        form.addRow(self.building_panel)
        self.building_panel.hide()
        self.garrison.toggled.connect(self.building_panel.setVisible)
        preview_row = QHBoxLayout()
        preview_row.addWidget(self.preview_thumbnail)
        preview_row.addWidget(self.preview, 1)
        form.addRow(preview_row)
        self.set_unit(None, [])

    def _refresh_preview_artwork(self, record):
        if record == self._preview_record:
            return
        self._preview_record = record
        self._preview_artwork.clear()
        self.preview_thumbnail.clear()
        self.preview_thumbnail.hide()
        if record is not None:
            self._preview_artwork.request('unit', record,
                                          lambda icon: _show_thumbnail(self.preview_thumbnail, icon),
                                          size=_THUMBNAIL_SIZE)

    def set_unit(self, unit_id, options):
        self.unit_id = unit_id
        self.component_damage.setVisible(unit_id is not None and self.unit().get('Type') == 4)
        self.garrison.setEnabled(False)
        if unit_id is None:
            self.garrison.setChecked(False)
        self.cover.setEnabled(unit_id is not None)
        self.facing.setEnabled(unit_id is not None)
        self.elevation.setEnabled(unit_id is not None)
        self._rebuild_options(options)

    def selected_options(self):
        return [combo.currentData() for combo in self.options if combo.currentData() is not None]

    def unit(self):
        if self.unit_id is None:
            raise ValueError(tr('请为双方各加入一个单位。'))
        return self.dm.id_maps['Units'][self.unit_id]

    def _rebuild_options(self, active):
        while self.option_form.rowCount():
            self.option_form.removeRow(0)
        self.options.clear()
        if self.unit_id is None:
            self.preview.clear()
            self._refresh_preview_artwork(None)
            return
        unit = self.unit()
        selected = {option['Id'] for option in active}
        for index, modification in enumerate(self.dm.get_unit_modifications(unit['Id']), 1):
            records = self.dm.get_modification_options(modification['Id'])
            if not records:
                continue
            combo = QComboBox()
            combo.setMinimumContentsLength(15)
            combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            for opt in records:
                combo.addItem(opt.get('Name') or opt.get('UIName') or str(opt['Id']), opt)
            combo.insertItem(0, tr('无改装'), None)
            first = next((i for i, opt in enumerate(records, 1) if opt['Id'] in selected), 0)
            combo.setCurrentIndex(first)
            combo.currentIndexChanged.connect(self._options_changed)
            self.options.append(combo)
            _add_field(self.option_form, '改装 {n}', combo, n=index)
        self._update_preview()

    def battle_unit(self, options=None):
        unit = configured_battle_unit(self.dm, self.unit(), self.selected_options() if options is None else options,
                                      self.facing.currentData(), self.cover.value())
        if self.garrison.isChecked():
            if unit.armor.kind != 'infantry':
                raise ValueError(tr('仅步兵可以进驻建筑。'))
            unit = replace(unit, building=BattleBuilding(
                self.building_health.value(), self.building_width.value(), self.building_length.value(),
                self.building_height.value(),
                None if self.building_protection.value() < 0 else self.building_protection.value(),
                self.building_threshold.value(),
                self.building_collapse.value()))
        return replace(unit, component_damage=self.component_damage.isChecked() and self.unit().get('Type') == 4,
                       require_contact=self.require_contact.isChecked(), approach_speed=self.approach_speed.value())

    def _options_changed(self):
        self._update_preview()
        self.unit_changed.emit()

    def _update_preview(self):
        effective = self.dm.get_effective_unit(self.unit(), self.selected_options())
        self.garrison.setEnabled(effective.get('Type') == 2)
        if not self.garrison.isEnabled():
            self.garrison.setChecked(False)
        if not self._preview_enabled:
            return
        try:
            unit = self.battle_unit()
        except ValueError as error:
            self._refresh_preview_artwork(None)
            self.preview.setText(tr(str(error)))
        else:
            self._refresh_preview_artwork(effective)
            text = tr('{unit} · 最大生命 {hp:g}').format(unit=unit.name, hp=unit.health)
            width = unit.squad_width(len(unit.members))
            if width is not None:
                text += ' · ' + tr('水平受击框 {size:g} × {size:g} m').format(size=width)
            self.preview.setText(text)


@dataclass(frozen=True)
class SingleReport:
    units: tuple
    distance: float
    duration: float
    settings: Mapping
    seed: int
    morale: bool
    elevations: tuple
    result: object
    conditions: str = ''
    use_cqc: bool = False
    artwork_records: tuple = ()

    @property
    def cqc_scene(self):
        return is_cqc_scenario(self.units, self.distance)

    @property
    def cqc_profile(self):
        return cqc_settings(self.settings) if self.cqc_scene else None

    @property
    def mode_text(self):
        return _single_mode_text(self.use_cqc, self.cqc_scene, self.cqc_profile)


@dataclass(frozen=True)
class MultiReport:
    job: BattleJob
    scenarios: tuple
    rows: tuple
    brackets: tuple = ()
    setup: str = ''
    stopped: bool = False
    artwork_records: tuple = ()
    alternate_artwork_records: tuple = ()


class _RosterSlot(QFrame):
    def __init__(self, owner, index, title):
        super().__init__()
        self.owner, self.index = owner, index
        self.setAcceptDrops(True)
        self.setProperty('orbit', 'panel')
        self.setFrameShape(QFrame.Shape.StyledPanel)
        row = QHBoxLayout(self)
        row.setContentsMargins(6, 3, 6, 3)
        self.thumbnail = QLabel(self)
        self.thumbnail.hide()
        row.addWidget(self.thumbnail)
        self._artwork = ArtworkIcons(self)
        self._unit_record = None
        self.name = _text()
        self.name.setWordWrap(False)
        self.name.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        row.addWidget(self.name, 1)
        self.choose = static_text(QPushButton(autoDefault=False), ('选单位', 'Choose'))
        self.choose.clicked.connect(self._choose)
        row.addWidget(self.choose)
        self._flash = QTimer(self, singleShot=True)
        self._flash.timeout.connect(self._clear_highlight)
        motion_policy.changed.connect(self._clear_highlight)
        self._unit_name = None
        self.remove = QPushButton('×')
        self.remove.setAutoDefault(False)
        self.remove.setAccessibleName(tr('移除单位') + ' · ' + title)
        self.remove.setToolTip(self.remove.accessibleName())
        self.remove.clicked.connect(lambda: owner.remove_compare_item(index))
        row.addWidget(self.remove)
        self.title = title
        self.update_unit(None)

    def _choose(self):
        dialog = QDialog(self)
        dialog.setWindowTitle(self.title + ' · ' + caption(('选择单位', 'Choose unit')))
        layout = QVBoxLayout(dialog)
        picker = unit_picker(self.owner.dm)
        if self._unit_record is not None:
            picker.setCurrentIndex(picker.findData(self._unit_record['Id']))
        layout.addWidget(picker)
        hint = _text(caption(('输入名称或编号，从列表中选择单位。', 'Type a name or ID and select a match.')))
        layout.addWidget(hint)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        layout.addWidget(buttons)

        def accept():
            if picker.currentIndex() < 0 or picker.currentText() != picker.itemText(picker.currentIndex()):
                picker.showPopup()
                return
            if self.owner.add_compare_item('Units', picker.currentData(), side=self.index):
                self.owner._guide_settings((self.owner.left, self.owner.right)[self.index])
                dialog.accept()
            else:
                hint.setText(self.owner.drop_zone.count_label.text())

        buttons.accepted.connect(accept)
        buttons.rejected.connect(dialog.reject)
        dialog.resize(420, dialog.sizeHint().height())
        dialog.exec()
        dialog.deleteLater()

    def update_unit(self, record):
        if record is not self._unit_record:
            self._unit_record = record
            self._artwork.clear()
            self.thumbnail.clear()
            self.thumbnail.hide()
            self.layout().activate()
            if record is not None:
                self._artwork.request('unit', record, self._update_thumbnail, size=_THUMBNAIL_SIZE)
        name = (record.get('HUDName') or record.get('Name') or str(record['Id'])) if record else None
        previous = self._unit_name
        self._unit_name = name
        action = tr(('替换甲方单位', '替换乙方单位')[self.index] if name else
                    ('拖入甲方单位', '拖入乙方单位')[self.index])
        self._text = f'{self.title} · {name}' if name else action
        self.setToolTip(f'{self._text}\n{action}' if name else action)
        self.setAccessibleName(self._text)
        self.remove.setEnabled(name is not None)
        if previous != name:
            duration = animation_duration(self, 145)
            if duration:
                self.setStyleSheet('QFrame { border: 1px solid palette(highlight); }')
                self._flash.start(duration)
        self._elide()

    def _update_thumbnail(self, icon):
        _show_thumbnail(self.thumbnail, icon)
        self.layout().activate()
        self._elide()

    def _elide(self):
        self.name.setText(self.fontMetrics().elidedText(self._text, Qt.TextElideMode.ElideRight, self.name.width()))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._elide()

    def dragEnterEvent(self, event):
        if event.mimeData().hasFormat(ITEM_MIME_TYPE):
            self._flash.stop()
            self.setStyleSheet('QFrame { border: 1px dashed palette(highlight); }')
            event.acceptProposedAction()

    def _clear_highlight(self, *_):
        self._flash.stop()
        self.setStyleSheet('')

    def dragLeaveEvent(self, event):
        self._clear_highlight()
        super().dragLeaveEvent(event)

    def dropEvent(self, event):
        self.setStyleSheet('')
        self.owner.drop_zone.receive(event, self.index)


class _BattleRoster(QFrame):
    def __init__(self, owner):
        super().__init__(owner)
        self.owner = owner
        self.setAcceptDrops(True)
        self.setFrameShape(QFrame.Shape.StyledPanel)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 3, 6, 3)
        row = QHBoxLayout()
        self.slots = tuple(_RosterSlot(owner, index, side.title())
                           for index, side in enumerate((owner.left, owner.right)))
        for slot in self.slots:
            row.addWidget(slot, 1)
        layout.addLayout(row)
        self.count_label = _text()
        self.count_label.setProperty('orbit', 'meta')
        self.count_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        layout.addWidget(self.count_label)
        self._motion = FadeIn(self.count_label)
        self.update_hint()

    def update_hint(self):
        for slot, side in zip(self.slots, (self.owner.left, self.owner.right)):
            slot.update_unit(side.unit() if side.unit_id is not None else None)
        self._showing_hint = True
        self.count_label.setText(tr('拖入空位添加；拖入已有单位的一方可替换。'))

    def show_message(self, message):
        self._showing_hint = False
        self.count_label.setText(message)
        self._motion.start()

    def dragEnterEvent(self, event):
        if event.mimeData().hasFormat(ITEM_MIME_TYPE):
            event.acceptProposedAction()

    def dropEvent(self, event):
        self.receive(event)

    def receive(self, event, side=None):
        mime = event.mimeData()
        if not mime.hasFormat(ITEM_MIME_TYPE):
            event.ignore()
            return
        try:
            payload = json.loads(bytes(mime.data(ITEM_MIME_TYPE)))
            if not isinstance(payload, dict):
                raise ValueError('Invalid drag payload')
            option_ids = payload.get('options')
            if option_ids is not None and (not isinstance(option_ids, list)
                                           or not all(isinstance(oid, int) for oid in option_ids)):
                raise ValueError('Invalid drag options')
        except (UnicodeDecodeError, ValueError):
            event.ignore()
            return
        options = self.owner.dm.id_maps.get('Options', {})
        active = None if option_ids is None else [options[oid] for oid in option_ids if oid in options]
        self.owner.add_compare_item(payload.get('data_key'), payload.get('id'), active, side=side)
        event.acceptProposedAction()


class _BattleView:
    def __init__(self, dm, parent=None):
        super().__init__(parent)
        self.dm = dm
        self.setWindowTitle(tr('模拟战斗'))
        available = self.screen().availableGeometry()
        self.resize(min(1020, available.width() - 32), min(725, available.height() - 48))
        self.data_key = 'Units'
        self._tour_overlay = None
        self._batch_cancel = None
        self._mode = 'single'
        self._report_context = 'batch'
        self._compact_page = 'settings'
        self._compact = None
        self._latest_reports = {}
        self._scan_defaults = None
        self._batch_timer = QTimer(self, interval=50)
        self._batch_timer.timeout.connect(self._poll_batch)
        layout = QVBoxLayout(self)
        self.left = _SideEditor(dm, tr('甲方'), self)
        self.right = _SideEditor(dm, tr('乙方'), self)
        self.drop_zone = _BattleRoster(self)
        layout.addWidget(self.drop_zone)

        modes = QHBoxLayout()
        self.workbench_title = static_text(QLabel(), '模拟战斗')
        self.workbench_title.setProperty('orbit', 'title')
        modes.addWidget(self.workbench_title)
        modes.addStretch()
        self._mode_group = QButtonGroup(self)
        self.mode_buttons = {}
        for mode, title in (('single', '单局'), ('batch', '批量'), ('scan', '距离扫描')):
            button = static_text(QPushButton(checkable=True, autoDefault=False), title)
            self._mode_group.addButton(button)
            button.clicked.connect(lambda _, key=mode: self.set_mode(key))
            self.mode_buttons[mode] = button
            modes.addWidget(button, 1)
        self.mode_buttons['single'].setChecked(True)
        self.matrix_button = static_text(QPushButton(autoDefault=False), MATCHUP_TITLE)
        modes.addWidget(self.matrix_button, 1)
        self.scene_button = static_text(QPushButton(autoDefault=False), ('二维交战', '2D battle'))
        self.scene_button.setEnabled(False)
        self.scene_button.setToolTip(caption(('运行单局后查看交战事件。', 'Run a single trial to view its events.')))
        self.scene_button.clicked.connect(self._open_scene)
        modes.addWidget(self.scene_button, 1)
        layout.insertLayout(0, modes)

        self._navigation = QWidget()
        navigation = QHBoxLayout(self._navigation)
        navigation.setContentsMargins(0, 0, 0, 0)
        self._page_buttons = {}
        pages = QButtonGroup(self)
        for page, title in (('settings', '设置'), ('results', '结果')):
            button = static_text(QPushButton(checkable=True, autoDefault=False), title)
            pages.addButton(button)
            button.clicked.connect(lambda _, key=page: self._show_page(key))
            self._page_buttons[page] = button
            navigation.addWidget(button, 1)
        layout.addWidget(self._navigation)

        self._panes = QSplitter(Qt.Orientation.Horizontal)
        self._panes.setChildrenCollapsible(False)
        layout.addWidget(self._panes, 1)
        self.config_scroll = QScrollArea()
        self.config_scroll.setWidgetResizable(True)
        self.config_scroll.setMinimumHeight(96)
        self.config_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._panes.addWidget(self.config_scroll)
        config = QWidget()
        config_layout = QVBoxLayout(config)
        self.scene_settings = QGroupBox(tr('场景参数'))
        settings = _form(self.scene_settings)
        rules = getattr(dm, 'battle_rules', None)
        if getattr(rules, 'is_freedom_arrow', False):
            self.rules_label = static_text(_text(), ('游戏规则：Freedom Arrow {version}（部分模拟）',
                                                      'Game rules: Freedom Arrow {version} (partial simulation)'),
                                           version=rules.fa_version)
            settings.addRow(self.rules_label)
            if rules.fa_build == FA_0914_BUILD:
                settings.addRow(static_text(_text(), _FA_MODEL_NOTE))
                self.rules_label.setToolTip(caption(('开火前侦察为估算。', 'Pre-fire spotting is estimated.')))
            else:
                self.rules_label.setToolTip(tr('仅覆盖已核实且可在固定交战场景中模拟的规则。'))
        self.distance = _number(0, 50000, max(0, dm.dps_target.distance) or 500, ' m')
        self.duration = _number(1, 600, 120, ' s')
        _add_field(settings, '水平交战距离', self.distance)
        self._distance_label = settings.labelForField(self.distance)
        _add_field(settings, '最长模拟时间', self.duration)
        self.seed = QSpinBox()
        self.seed.setRange(0, 2_147_483_647)
        self.auto_seed = static_text(QCheckBox(), '每次运行随机生成种子')
        self.auto_seed.setToolTip(tr('每次开始战斗时生成种子；取消勾选可重跑上一场或输入其他种子。'))
        self.auto_seed.setChecked(True)
        self.seed.setReadOnly(True)
        self.auto_seed.toggled.connect(self.seed.setReadOnly)
        self.advanced_button = static_text(QToolButton(checkable=True), '高级设置')
        self.advanced_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.advanced_button.setArrowType(Qt.ArrowType.RightArrow)
        self.advanced_panel = QWidget()
        advanced = _form(self.advanced_panel)
        advanced.setContentsMargins(0, 0, 0, 0)
        _add_field(advanced, '随机种子', self.seed)
        advanced.addRow(self.auto_seed)
        self.advanced_button.toggled.connect(self._toggle_advanced)
        self.advanced_panel.hide()
        self.morale = static_text(QCheckBox(), '模拟士气')
        self.morale.setChecked(True)
        self.morale.setToolTip(tr('使用游戏默认士气档位；可关闭以对比同一场交战。'))
        settings.addRow(self.morale)
        settings.addRow(self.advanced_button)
        settings.addRow(self.advanced_panel)
        config_layout.addWidget(self.scene_settings)
        self._multi_settings = QGroupBox(tr('批量胜率估算'))
        batch_form = _form(self._multi_settings)
        self.batch_presets = QComboBox()
        self._preset_keys = presets = ((200, '快速预览'), (1100, '标准估算'), (9600, '高精度估算'))
        for trials, label in presets:
            self.batch_presets.addItem(tr('{name}（{count} 场）').format(name=tr(label), count=trials), trials)
        self.batch_presets.addItem(tr('自定义场次'))
        _add_field(batch_form, '场次预设', self.batch_presets)
        self.batch_trials = QSpinBox()
        self.batch_trials.setRange(1, 10000)
        self.batch_trials.setValue(presets[0][0])
        self.batch_trials.setKeyboardTracking(False)
        _add_field(batch_form, '每场景模拟次数', self.batch_trials)
        self._trials_label = batch_form.labelForField(self.batch_trials)
        self.batch_presets.currentIndexChanged.connect(self._apply_batch_preset)
        self.batch_trials.valueChanged.connect(self._sync_batch_preset)
        self._preset_hint = static_text(_text(), '胜率接近 50% 时，三档的 95% 区间半宽约为 7、3、1 个百分点。请在开跑前确定场次。')
        batch_form.addRow(self._preset_hint)
        self.batch_side = QComboBox()
        for label, side in (('不比较改装', None), ('比较甲方改装', 0), ('比较乙方改装', 1)):
            self.batch_side.addItem(tr(label), side)
        _add_field(batch_form, '配对改装对比', self.batch_side)
        self.batch_alternate = QWidget()
        self.batch_alt_form = _form(self.batch_alternate)
        self.batch_alt_form.setContentsMargins(0, 0, 0, 0)
        self.batch_alt_options = []
        batch_form.addRow(self.batch_alternate)
        self.batch_alternate.hide()
        self.batch_side.currentIndexChanged.connect(self._sync_batch_alternate)
        batch_form.addRow(static_text(_text(), '配对对比只替换所选一方的改装；基准与对照使用同一组随机种子。'))
        self.batch_scenarios = QGroupBox(tr('附加场景'))
        scenario_form = _form(self.batch_scenarios)
        scenario_form.addRow(static_text(_text(), '当前场景始终运行。设置距离、时限与双方掩体后，最多可添加 9 张场景卡片。模拟场次按每个场景计。'))
        self.extra_distance = _number(0, 50000, self.distance.value(), ' m')
        self.extra_duration = _number(1, 600, self.duration.value(), ' s')
        self.extra_left_cover = _number(0, 100, 0, '%')
        self.extra_right_cover = _number(0, 100, 0, '%')
        for title, field in (('水平交战距离', self.extra_distance), ('最长模拟时间', self.extra_duration),
                             ('甲方掩体减伤', self.extra_left_cover), ('乙方掩体减伤', self.extra_right_cover)):
            _add_field(scenario_form, title, field)
        self.add_scenario_button = QPushButton(tr('添加场景'))
        self.add_scenario_button.setAutoDefault(False)
        self.add_scenario_button.clicked.connect(self._add_batch_scenario)
        scenario_form.addRow(self.add_scenario_button)
        self._editing_card = None
        self._scene_undo = None
        scene_actions = QHBoxLayout()
        self.cancel_scenario_button = static_text(QPushButton(autoDefault=False), '取消编辑')
        self.cancel_scenario_button.clicked.connect(self._finish_scenario_edit)
        self.cancel_scenario_button.hide()
        scene_actions.addWidget(self.cancel_scenario_button)
        self.undo_scenario_button = static_text(QPushButton(autoDefault=False), '撤销场景更改')
        self.undo_scenario_button.clicked.connect(self._undo_scenario)
        self.undo_scenario_button.setEnabled(False)
        scene_actions.addWidget(self.undo_scenario_button)
        scenario_form.addRow(scene_actions)
        self._scenario_notice = _text()
        self._scene_fade = FadeIn(self._scenario_notice)
        self._scenario_notice.hide()
        scenario_form.addRow(self._scenario_notice)
        for field in (self.extra_distance, self.extra_duration, self.extra_left_cover, self.extra_right_cover):
            field.valueChanged.connect(self._scenario_notice.hide)
        cards = QWidget()
        self._scenario_cards = QVBoxLayout(cards)
        self._scenario_cards.setContentsMargins(0, 0, 0, 0)
        self._extra_scenarios = {}
        scenario_form.addRow(cards)
        batch_form.addRow(self.batch_scenarios)
        self.batch_total = _text()
        batch_form.addRow(self.batch_total)
        for field in (self.distance, self.duration, self.left.cover, self.right.cover, self.batch_trials):
            field.valueChanged.connect(self._update_batch_total)
        self.batch_side.currentIndexChanged.connect(self._update_batch_total)
        self._update_batch_total()
        self.batch_analyze = static_text(QCheckBox(), '收集批量原因分析')
        self.batch_analyze.setChecked(True)
        batch_form.addRow(self.batch_analyze)
        self.morale_compare_button = static_text(QPushButton(autoDefault=False), '仅改变士气做配对验证')
        self.morale_compare_button.clicked.connect(self._start_morale_comparison)
        batch_form.addRow(self.morale_compare_button)
        self._batch_hint = static_text(_text(), '固定批次种子可复现整批试验。')
        batch_form.addRow(self._batch_hint)
        self._scan_hint = static_text(_text(), '开始时选择扫描范围和采样方式。每个距离点固定使用当前场景的其他参数。')
        batch_form.addRow(self._scan_hint)
        config_layout.addWidget(self._multi_settings)

        self._sides = QBoxLayout(QBoxLayout.Direction.TopToBottom)
        self._sides.addWidget(self.left, 1)
        self._sides.addWidget(self.right, 1)
        sides_heading = static_text(QLabel(), ('双方配装', 'Loadouts'))
        sides_heading.setProperty('orbit', 'heading')
        config_layout.addWidget(sides_heading)
        config_layout.addLayout(self._sides)
        config_layout.addWidget(static_text(_text(), '静态三维交战：水平距离固定，不计地形网格或持续伤害。X 为横向，Y 从甲方指向乙方，Z 为相对基准的高度。'))
        config_layout.addWidget(static_text(_text(), '同侧相同弹药共用库存；掩体减伤手动设置。'))
        config_layout.addStretch()
        self.config_scroll.setWidget(config)
        self.config_scroll.installEventFilter(self)

        result_pane = QWidget()
        result_pane.setProperty('orbit', 'panel')
        pane_layout = QVBoxLayout(result_pane)
        pane_layout.setContentsMargins(9, 8, 9, 8)
        report_header = QHBoxLayout()
        self._report_artwork = ArtworkIcons(self)
        self._report_artwork_records = ()
        self.report_thumbnails = (QLabel(), QLabel())
        for thumbnail in self.report_thumbnails:
            thumbnail.hide()
            report_header.addWidget(thumbnail)
        self.report_stamp = _text()
        self.report_stamp.setProperty('orbit', 'meta')
        self.report_stamp.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.report_stamp.hide()
        report_header.addWidget(self.report_stamp, 1)
        pane_layout.addLayout(report_header)
        self._report_actions = QWidget()
        report_actions = QHBoxLayout(self._report_actions)
        report_actions.setContentsMargins(0, 0, 0, 0)
        self.conditions_button = static_text(QToolButton(), '查看运行条件')
        self.conditions_button.clicked.connect(self._show_conditions)
        self.copy_conditions_button = static_text(QToolButton(), '复制运行条件')
        self.copy_conditions_button.clicked.connect(self._copy_conditions)
        report_actions.addWidget(self.conditions_button)
        report_actions.addWidget(self.copy_conditions_button)
        report_actions.addStretch()
        pane_layout.addWidget(self._report_actions)
        self._report_actions.hide()
        self._results = QStackedWidget()
        pane_layout.addWidget(self._results, 1)
        self._result_pane = result_pane
        results = QWidget()
        result_layout = QVBoxLayout(results)
        result_layout.setContentsMargins(0, 0, 0, 0)
        self.summary = _text(tr('准备就绪后，点击「开始战斗」查看模拟结果。'))
        self.summary.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.summary.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        result_layout.addWidget(self.summary)
        self._summary_fade = FadeIn(self.summary)
        self.switch_single_model = QPushButton(autoDefault=False)
        self.switch_single_model.setToolTip(tr('使用此报告的原始运行条件和种子，只切换模拟模型。'))
        self.switch_single_model.clicked.connect(self._compare_single_model)
        self.switch_single_model.hide()
        result_layout.addWidget(self.switch_single_model, alignment=Qt.AlignmentFlag.AlignLeft)
        self._batch_job = None
        self.timeline = QTableWidget(0, 8)
        self._timeline_artwork = ArtworkIcons(self.timeline)
        self.timeline.setIconSize(QSize(*_TIMELINE_ICON_SIZE))
        self.timeline.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.timeline.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.timeline.setAlternatingRowColors(True)
        self._timeline_headers = (
            '时间（秒）', '所属方', '武器', '弹药', '事件明细', '甲方状态', '乙方状态', '落点 XYZ (m)')
        header_captions(self.timeline, self._timeline_headers)
        self.timeline.verticalHeader().hide()
        header = self.timeline.horizontalHeader()
        for column in (2, 3, 4):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(7, QHeaderView.ResizeMode.ResizeToContents)
        self.timeline.setToolTip(tr('生命值、存活人数和士气为同刻事件结算后的状态。'))
        self.timeline.setMinimumHeight(116)
        self.single_tabs = QTabWidget()
        timeline_page = QWidget()
        timeline_layout = QVBoxLayout(timeline_page)
        filters = QHBoxLayout()
        self.timeline_side_filter = QComboBox()
        for label in ('双方', '甲方', '乙方'):
            self.timeline_side_filter.addItem(tr(label))
        self.timeline_kind_filter = QComboBox()
        for label in ('全部事件', '发射', '伤害', '主动防护拦截', '关键事件'):
            self.timeline_kind_filter.addItem(tr(label))
        self.timeline_kind_filter.setCurrentIndex(4)
        for field in (self.timeline_side_filter, self.timeline_kind_filter):
            filters.addWidget(field)
            field.currentIndexChanged.connect(self._filter_timeline)
        self.play_timeline = QPushButton(tr('播放'))
        self.next_frame = static_text(QPushButton(), '单步')
        self.play_speed = QComboBox()
        for speed in (.5, 1, 2, 4):
            self.play_speed.addItem(f'{speed:g}×', speed)
        self.play_speed.setCurrentIndex(1)
        self._play_timer = QTimer(self, singleShot=True)
        self._play_timer.timeout.connect(self._advance_frame)
        self.play_timeline.clicked.connect(self._toggle_play)
        self.next_frame.clicked.connect(self._advance_frame)
        self._playing = False
        self._frame = -1
        self.play_timeline.setEnabled(False)
        self.next_frame.setEnabled(False)
        playback = QHBoxLayout()
        for widget in (self.play_timeline, self.next_frame, self.play_speed):
            playback.addWidget(widget)
        timeline_layout.addLayout(playback)
        timeline_layout.addLayout(filters)
        timeline_layout.addWidget(self.timeline)
        self.single_tabs.addTab(timeline_page, tr('战斗时间线'))
        self.single_plot = SingleBattlePlot()
        self.single_plot.step_selected.connect(self._select_timeline_step)
        self.timeline.currentCellChanged.connect(self._select_plot_row)
        plot_scroll = QScrollArea(widgetResizable=True)
        plot_scroll.setWidget(self.single_plot)
        self.single_tabs.addTab(plot_scroll, tr('生命值图'))
        analysis = QWidget()
        analysis_layout = QVBoxLayout(analysis)
        self.single_links = QComboBox()
        self.single_links.activated.connect(self._jump_to_evidence)
        analysis_layout.addWidget(self.single_links)
        self.single_evidence = _text()
        self.single_evidence.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.single_evidence.setAlignment(Qt.AlignmentFlag.AlignTop)
        details_scroll = QScrollArea(widgetResizable=True)
        self.single_evidence_links = QLabel()
        self.single_evidence_links.setTextFormat(Qt.TextFormat.RichText)
        self.single_evidence_links.setWordWrap(True)
        self.single_evidence_links.setTextInteractionFlags(
            Qt.TextInteractionFlag.LinksAccessibleByMouse | Qt.TextInteractionFlag.LinksAccessibleByKeyboard)
        self.single_evidence_links.linkActivated.connect(lambda row: self._show_evidence_row(int(row)))
        content = QWidget()
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.addWidget(self.single_evidence)
        content_layout.addWidget(self.single_evidence_links)
        content_layout.addStretch()
        details_scroll.setWidget(content)
        analysis_layout.addWidget(details_scroll, 1)
        self.single_tabs.addTab(analysis, tr('为什么'))
        self.scene = BattleScene(self)
        self.single_tabs.addTab(self.scene, caption(('二维交战', '2D battle')))
        self.single_tabs.currentChanged.connect(lambda index: self.summary.setVisible(index != 3))
        self.single_tabs.setTabEnabled(3, False)
        self.single_tabs.setTabEnabled(1, False)
        self.single_tabs.setTabEnabled(2, False)
        result_layout.addWidget(self.single_tabs, 1)
        self._result_pages = {'single': results}
        self._results.addWidget(results)
        self._report_fades = {}
        self._multi_widgets = {mode: self._make_multi_page(mode) for mode in ('batch', 'scan')}
        self._bind_report_context('batch')
        self._panes.addWidget(self._result_pane)
        self._panes.setSizes([410, 600])
        self._panes.setStretchFactor(1, 1)

        actions = QHBoxLayout()
        self.guide_button = static_text(QPushButton(autoDefault=False), '战斗操作引导')
        self.guide_button.clicked.connect(self.start_guide)
        actions.addWidget(self.guide_button)
        actions.addStretch()
        self._run_status = _text()
        self._run_status.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._run_status.setMinimumHeight(self.fontMetrics().lineSpacing() * 2)
        layout.addWidget(self._run_status)
        self._task_summary = _text()
        self._task_summary.setProperty('orbit', 'mono')
        self._task_summary.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        layout.addWidget(self._task_summary)
        self._action_stack = QStackedWidget()
        self.run_button = static_text(QPushButton(autoDefault=False), '运行单局')
        self.run_button.clicked.connect(self.run_battle)
        self.batch_button = QPushButton(tr('运行批量'), autoDefault=False)
        self.batch_button.clicked.connect(self._start_or_cancel_batch)
        self.scan_button = static_text(QPushButton(autoDefault=False), '设置扫描计划')
        self.scan_button.clicked.connect(self._start_scan)
        self._stop_button = static_text(QPushButton(autoDefault=False), '停止计算')
        self._stop_button.clicked.connect(self._start_or_cancel_batch)
        self._run_buttons = dict(single=self.run_button, batch=self.batch_button, scan=self.scan_button)
        for button in self._run_buttons.values():
            button.setProperty('orbit', 'primary')
        for button in (*self._run_buttons.values(), self._stop_button):
            self._action_stack.addWidget(button)
        actions.addWidget(self._action_stack)
        layout.addLayout(actions)
        self._mode_hint = _text()
        self._mode_hint.setProperty('orbit', 'meta')
        self._mode_hint.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._mode_fade = FadeIn(self._mode_hint)
        layout.insertWidget(2, self._mode_hint)
        for side in (self.left, self.right):
            side.unit_changed.connect(self._assignment_changed)
            side.garrison.toggled.connect(self._reflow_sides)
        self._report_inputs = {}
        self._starting_inputs = None
        self._wire_report_inputs()
        self.set_mode('single')
        self._reflow_workbench()
        self._assignment_changed()

    def _translate_mode_hint(self, mode):
        hints = {'single': '运行单场模拟并查看事件时间线。', 'batch': '估算一个或多个场景的胜率。',
                 'scan': '比较不同距离处的模拟结果。'}
        self._mode_hint.setText(tr(hints[mode]))

    def retranslate_ui(self):
        self.setWindowTitle(tr('模拟战斗'))
        refresh_static(self)
        self.scene_settings.setTitle(tr('场景参数'))
        self.batch_scenarios.setTitle(tr('附加场景'))
        self._multi_settings.setTitle(tr('距离扫描' if self._mode == 'scan' else '批量胜率估算'))
        self._trials_label.setText(tr('每点模拟次数' if self._mode == 'scan' else '每场景模拟次数'))
        self._translate_mode_hint(self._mode)
        self.play_timeline.setText(tr('暂停' if self._playing else '播放'))
        self.scene_button.setToolTip(caption(('运行单局后查看交战事件。', 'Run a single trial to view its events.')))
        self.batch_button.setText(tr('停止批量计算' if self._batch_cancel is not None else '运行批量'))
        self.add_scenario_button.setText(tr('保存场景' if self._editing_card is not None else '添加场景'))
        for side, key in ((self.left, '甲方'), (self.right, '乙方')):
            side.setTitle(tr(key))
            combo_captions(side.facing, ('正面', '侧面', '后方'))
        for slot, side in zip(self.drop_zone.slots, (self.left, self.right)):
            slot.title = side.title()
            slot.remove.setAccessibleName(tr('移除单位') + ' · ' + slot.title)
            slot.remove.setToolTip(slot.remove.accessibleName())
            slot.update_unit(slot._unit_record)
        if self.drop_zone._showing_hint:
            self.drop_zone.count_label.setText(tr('拖入空位添加；拖入已有单位的一方可替换。'))
        combo_captions(self.batch_side, ('不比较改装', '比较甲方改装', '比较乙方改装'))
        presets = [tr('{name}（{count} 场）').format(name=tr(label), count=count)
                   for count, label in self._preset_keys]
        with QSignalBlocker(self.batch_presets):
            for index, label in enumerate([*presets, tr('自定义场次')]):
                self.batch_presets.setItemText(index, label)
        combo_captions(self.timeline_side_filter, ('双方', '甲方', '乙方'))
        combo_captions(self.timeline_kind_filter, ('全部事件', '发射', '伤害', '主动防护拦截', '关键事件'))
        header_captions(self.timeline, self._timeline_headers)
        tab_captions(self.single_tabs, ('战斗时间线', '生命值图', '为什么', ('二维交战', '2D battle')))
        self.scene.select_step(self._frame)
        for mode, (progress, _, _, tabs, _) in self._multi_widgets.items():
            progress.setAccessibleName(tr('批量模拟进度'))
            tab_captions(tabs, ('批量结果' if mode == 'batch' else '扫描结果', '结果分析'))

    def _toggle_advanced(self, expanded):
        self.advanced_button.setArrowType(Qt.ArrowType.DownArrow if expanded else Qt.ArrowType.RightArrow)
        self.advanced_panel.setVisible(expanded)

    def _wire_report_inputs(self):
        for field in (self.distance, self.duration, self.seed, self.batch_trials):
            field.valueChanged.connect(self._refresh_task_summary)
        self.batch_side.currentIndexChanged.connect(self._refresh_task_summary)
        for field in (self.distance, self.duration, self.seed, self.batch_trials):
            field.valueChanged.connect(self._refresh_report_stamp)
        for field in (self.morale, self.auto_seed, self.batch_analyze):
            field.toggled.connect(self._refresh_report_stamp)
        self.batch_side.currentIndexChanged.connect(self._refresh_report_stamp)
        for side in (self.left, self.right):
            side.facing.currentIndexChanged.connect(self._refresh_report_stamp)
            side.garrison.toggled.connect(self._refresh_report_stamp)
            side.component_damage.toggled.connect(self._refresh_report_stamp)
            for field in side.findChildren(QDoubleSpinBox):
                field.valueChanged.connect(self._refresh_report_stamp)

    def _input_signature(self, mode):
        sides = tuple((side.unit_id, tuple(option['Id'] for option in side.selected_options()),
                       side.facing.currentData(), side.cover.value(), side.elevation.value(),
                       side.component_damage.isChecked() if side.unit_id is not None and side.unit().get('Type') == 4 else None,
                       tuple(field.value() for field in side.building_panel.findChildren(QDoubleSpinBox))
                       if side.garrison.isChecked() else None) for side in (self.left, self.right))
        common = (sides, self.duration.value(), self.morale.isChecked(),
                  None if self.auto_seed.isChecked() else self.seed.value())
        if mode == 'single':
            return common, self.distance.value()
        pair = (self.batch_side.currentData(), tuple(field.currentIndex() for field in self.batch_alt_options))
        return ((common, pair, self._batch_scene_values(), self.batch_trials.value(), self.batch_analyze.isChecked())
                if mode == 'batch' else (common, pair, self.batch_trials.value(), self._scan_defaults))

    def _refresh_task_summary(self, *_):
        if not hasattr(self, '_task_summary'):
            return
        if self._mode == 'batch':
            count = len(self._batch_scene_values())
            trials = self.batch_trials.value()
            configs = 2 if self.batch_side.currentData() is not None else 1
            text = tr('{scenes} 个场景 × {trials:,} 组 × {configs} 个配置 = {total:,} 次模拟').format(
                scenes=count, trials=trials, configs=configs, total=count * trials * configs)
        elif self._mode == 'scan':
            text = tr('先设置范围和采样方式，再确认扫描计划与试验预算。')
        else:
            text = tr('单局：{distance:g} m · 最长 {duration:g} s').format(
                distance=self.distance.value(), duration=self.duration.value())
        self._task_summary.setText(text)
        self._task_summary.setVisible(self._batch_cancel is None and not getattr(self, '_replay_only', False))

    def _setup_snapshot(self):
        source = self.dm.data_source_status().splitlines()[0]
        if self.dm.mod_dir is not None:
            source += ' · ' + str(self.dm.mod_dir)
        rows = [source]
        for side in (self.left, self.right):
            record = side.unit()
            name = record.get('HUDName') or record.get('Name') or str(side.unit_id)
            choices = ', '.join(combo.currentText() for combo in side.options) or tr('无改装')
            rows.append(tr('{side}：{unit} · 配置 {options} · 受击方向 {facing} · 地面高程 {height:g} m').format(
                side=side.title(), unit=name, options=choices, facing=side.facing.currentText(), height=side.elevation.value()))
            if not side.component_damage.isHidden():
                rows.append(side.component_damage.text() + ': ' + tr('开启' if side.component_damage.isChecked() else '关闭'))
            if side.garrison.isChecked():
                form = side.building_panel.layout()
                rows.append(side.garrison.text() + ': ' + ' · '.join(
                    form.labelForField(field).text() + ' ' + field.text()
                    for field in side.building_panel.findChildren(QDoubleSpinBox)))
        return '\n'.join(rows)

    def _conditions_text(self):
        report = self.latest_report()
        if report is None:
            return ''
        single = isinstance(report, SingleReport)
        seed = report.seed if single else report.job.seed
        morale = report.morale if single else report.job.morale
        lines = [report.conditions if single else report.setup,
                 tr('随机种子：{seed}').format(seed=seed), tr('士气模拟：开启' if morale else '士气模拟：关闭')]
        if single:
            lines.append(tr('单局：{distance:g} m · 最长 {duration:g} s').format(
                distance=report.distance, duration=report.duration))
            lines.append(report.mode_text)
            if report.cqc_scene:
                lines.append(tr(_CQC_SCENE_NOTE))
            if report.use_cqc:
                lines.append(tr(_CQC_COVERAGE_NOTE))
            cover = tuple(unit.armor.cover_reduction for unit in report.units)
            lines.append(tr('掩体减伤：甲方 {left:g}% · 乙方 {right:g}%').format(left=cover[0], right=cover[1]))
        else:
            job = report.job
            lines.extend(job.changes)
            if job.plan is not None:
                lines.append(tr('{start:.12g}–{stop:.12g} m · {points:,} 个采样点').format(
                    start=job.plan.start, stop=job.plan.stop, points=len(job.plan.points)))
                lines.append(tr('每点试验上限' if job.adaptive else '每点试验数') + f': {job.trials:,}')
            else:
                lines.append(tr('每场景模拟次数') + f': {job.trials:,}')
            scenes = report.scenarios[:1] if job.plan is not None else report.scenarios
            for i, (distance, duration, left, right) in enumerate(scenes, 1):
                if job.plan is None:
                    lines.append(tr('场景 {n}：{distance:g} m / {duration:g} s').format(n=i, distance=distance, duration=duration))
                else:
                    lines.append(tr('最长模拟时间') + f': {duration:g} s')
                lines.append(tr('掩体减伤：甲方 {left:g}% · 乙方 {right:g}%').format(left=left, right=right))
        return '\n'.join(line for line in lines if line)

    def _show_conditions(self):
        text = self._conditions_text()
        if not text:
            return
        dialog = QDialog(self)
        dialog.setWindowTitle(tr('查看运行条件'))
        layout = QVBoxLayout(dialog)
        conditions = QPlainTextEdit(text, readOnly=True)
        conditions.setAccessibleName(tr('当次报告的运行条件'))
        layout.addWidget(conditions)
        close = QPushButton(tr('关闭'))
        close.clicked.connect(dialog.accept)
        layout.addWidget(close, alignment=Qt.AlignmentFlag.AlignRight)
        dialog.resize(620, 400)
        dialog.exec()
        dialog.deleteLater()

    def _copy_conditions(self):
        text = self._conditions_text()
        if text:
            QApplication.clipboard().setText(text)
            self._run_status.setText(tr('已复制运行条件'))

    def _selected_artwork_records(self, *, alternate_side=None):
        records = []
        for index, side in enumerate((self.left, self.right)):
            if side.unit_id is None:
                records.append(None)
                continue
            combos = self.batch_alt_options if index == alternate_side else side.options
            options = [combo.currentData() for combo in combos if combo.currentData() is not None]
            records.append(dict(self.dm.get_effective_unit(side.unit(), options)))
        return tuple(records)

    def _refresh_report_artwork(self, records):
        if records == self._report_artwork_records:
            return
        self._report_artwork_records = records
        self._report_artwork.clear()
        for thumbnail in self.report_thumbnails:
            thumbnail.clear()
            thumbnail.hide()
        for thumbnail, record in zip(self.report_thumbnails, records):
            if record is not None:
                self._report_artwork.request('unit', record, lambda icon, label=thumbnail: _show_thumbnail(label, icon),
                                             size=_THUMBNAIL_SIZE)

    def _refresh_report_stamp(self, *_):
        mode = self._mode
        report = self.latest_report(mode)
        self._refresh_report_artwork(report.artwork_records if report is not None else ())
        self._report_actions.setVisible(report is not None)
        if report is None:
            self.report_stamp.hide()
            return
        if getattr(self, '_replay_only', False):
            note = ('这是使用代表局设置和种子的模型对比，不是批量或扫描中实际运行的那一局。'
                    if report.cqc_profile and not report.use_cqc else
                    '此回放仅展示一局可复现的示例，不代表平均战况。')
            self.report_stamp.setText(tr(note))
            self.report_stamp.show()
            return
        saved = self._report_inputs.get(mode)
        changed = saved is not None and saved != self._input_signature(mode)
        units = report.units if mode == 'single' else report.job.units
        seed = report.seed if mode == 'single' else report.job.seed
        snapshot = tr('本次报告阵容：{left} / {right} · 种子 {seed}').format(
            left=units[0].name, right=units[1].name, seed=seed)
        if mode == 'single':
            snapshot += f' · {report.distance:g} m / {report.duration:g} s'
        elif mode == 'scan':
            plan = report.job.plan
            snapshot += ' · ' + tr('{start:.12g}–{stop:.12g} m · {points:,} 个采样点').format(
                start=plan.start, stop=plan.stop, points=len(plan.points))
        status = tr('运行已停止' if mode != 'single' and report.stopped else '运行已完成')
        if changed:
            status += ' · ' + tr('这是上次运行的结果 · 当前设置已修改')
        snapshot = status + '\n' + snapshot
        self.report_stamp.setText(snapshot)
        self.report_stamp.show()

    def _refresh_idle_status(self):
        missing = (self.left.unit_id is None, self.right.unit_id is None)
        message = {(True, True): '还缺双方单位', (True, False): '还缺甲方单位',
                   (False, True): '还缺乙方单位', (False, False): '已就绪'}[missing]
        self._run_status.setText(tr(message))

    def _make_multi_page(self, mode):
        results = QWidget()
        layout = QVBoxLayout(results)
        layout.setContentsMargins(0, 0, 0, 0)
        progress = QProgressBar()
        progress.setAccessibleName(tr('批量模拟进度'))
        progress.setFormat('%v / %m (%p%)')
        progress.hide()
        layout.addWidget(progress)
        summary = _text(tr('此模式尚无结果。'))
        self._report_fades[mode] = FadeIn(summary)
        summary.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        summary.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        scroll = QScrollArea(widgetResizable=True)
        scroll.setWidget(summary)
        tabs = QTabWidget()
        if mode == 'batch':
            page = QWidget()
            page_layout = QVBoxLayout(page)
            page_layout.setContentsMargins(0, 0, 0, 0)
            scroll.setMaximumHeight(self.fontMetrics().lineSpacing() * 5)
            page_layout.addWidget(scroll)
            self.batch_scenario_results = BatchResultsPanel()
            self.batch_scenario_results.hide()
            page_layout.addWidget(self.batch_scenario_results, 1)
            page_layout.setStretch(0, 0)
            tabs.addTab(page, tr('批量结果'))
        else:
            tabs.addTab(scroll, tr('扫描结果'))
        report = BatchEvidencePanel()
        report.replayRequested.connect(lambda index, seed, lineup: self._replay_example(index, seed, lineup, mode=mode))
        report.refineRequested.connect(self._refine_scan)
        report.verifyRequested.connect(self._verify_scan)
        report.verifyBracketRequested.connect(self._verify_bracket)
        report.back.clicked.connect(self._return_scan)
        analysis_scroll = QScrollArea(widgetResizable=True)
        analysis_scroll.setWidget(report)
        tabs.addTab(analysis_scroll, tr('结果分析'))
        tabs.setTabEnabled(1, False)
        layout.addWidget(tabs, 1)
        self._result_pages[mode] = results
        self._results.addWidget(results)
        return progress, summary, scroll, tabs, report

    def _bind_report_context(self, mode):
        self._report_context = mode
        (self.batch_progress, self.batch_summary, self.batch_results,
         self.batch_tabs, self.batch_report) = self._multi_widgets[mode]

    def latest_report(self, mode=None):
        """Return the latest rendered snapshot for a mode, or None before its first result."""
        return self._latest_reports.get(self._mode if mode is None else mode)

    def set_mode(self, mode):
        """Switch the visible settings/results without discarding any report."""
        if mode not in self._result_pages:
            raise ValueError(f'Unknown battle mode: {mode}')
        changed = mode != self._mode
        self._mode = mode
        self.mode_buttons[mode].setChecked(True)
        self._results.setCurrentWidget(self._result_pages[mode])
        if mode != 'single' and self._batch_cancel is None:
            self._bind_report_context(mode)
        self._multi_settings.setVisible(mode != 'single')
        self._multi_settings.setTitle(tr('距离扫描' if mode == 'scan' else '批量胜率估算'))
        self.distance.setVisible(mode != 'scan')
        self._distance_label.setVisible(mode != 'scan')
        self._trials_label.setText(tr('每点模拟次数' if mode == 'scan' else '每场景模拟次数'))
        self._preset_hint.setVisible(mode == 'batch')
        for widget in (self.batch_scenarios, self.batch_total, self.batch_analyze,
                       self._batch_hint, self.morale_compare_button):
            widget.setVisible(mode == 'batch')
        self._scan_hint.setVisible(mode == 'scan')
        self._translate_mode_hint(mode)
        if changed:
            self.config_scroll.verticalScrollBar().setValue(0)
            self._mode_fade.start()
            self._stop_playback()
        self._refresh_report_stamp()
        self._sync_action()

    def _sync_action(self):
        busy = self._batch_cancel is not None
        if busy:
            self._stop_button.setEnabled(not self._batch_cancel.is_set())
        else:
            self._refresh_idle_status()
        self._action_stack.setCurrentWidget(self._stop_button if busy else self._run_buttons[self._mode])
        self.guide_button.setEnabled(not busy)
        self.matrix_button.setEnabled(not busy)
        self.scene_button.setEnabled(not busy and self.latest_report('single') is not None)
        self._refresh_task_summary()

    def _show_page(self, page):
        self._compact_page = page
        self._page_buttons[page].setChecked(True)
        self._reflow_workbench()

    def show_results(self):
        """Reveal the current mode's results, including at compact window sizes."""
        self._show_page('results')

    def _reflow_workbench(self):
        if getattr(self, '_replay_only', False):
            return
        compact = self.width() < 860
        changed = compact != self._compact
        self._compact = compact
        self._navigation.setVisible(compact)
        self._page_buttons[self._compact_page].setChecked(True)
        self.config_scroll.setVisible(not compact or self._compact_page == 'settings')
        self._result_pane.setVisible(not compact or self._compact_page == 'results')
        if changed and not compact:
            available = self._panes.width()
            self._panes.setSizes([available * 2 // 5, available * 3 // 5])

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, '_page_buttons') and hasattr(self, '_results'):
            self._reflow_workbench()

    def eventFilter(self, watched, event):
        if watched is self.config_scroll and event.type() in (QEvent.Type.Resize, QEvent.Type.LayoutRequest):
            self._reflow_sides()
        return super().eventFilter(watched, event)

    def _reflow_sides(self):
        # Reserve a scrollbar's width even when it is hidden so reflow cannot oscillate.
        reserved = (self.config_scroll.verticalScrollBar().sizeHint().width()
                    + 2 * self.config_scroll.frameWidth())
        margins = self.config_scroll.widget().layout().contentsMargins()
        minimum = (self.left.minimumSizeHint().width() + self.right.minimumSizeHint().width()
                   + self._sides.spacing() + margins.left() + margins.right() + reserved)
        direction = (QBoxLayout.Direction.LeftToRight if self.config_scroll.width() >= minimum
                     else QBoxLayout.Direction.TopToBottom)
        self._sides.setDirection(direction)

    def _guide_settings(self, target):
        if target is self.seed:
            self.advanced_button.setChecked(True)
        self._show_page('settings')
        self._panes.refresh()
        self.config_scroll.widget().layout().activate()
        self.config_scroll.ensureWidgetVisible(target, 0, 12)

    def _guide_steps(self):
        mode = self._mode
        tabs = self.single_tabs if mode == 'single' else self._multi_widgets[mode][3]
        steps = []

        def add(target, title, text, prepare=None):
            step = dict(target=lambda: target, title=tr(title), text=tr(text))
            if prepare is not None:
                step['prepare'] = prepare
            steps.append(step)

        def settings(target, title, text):
            add(target, title, text, lambda: self._guide_settings(target))

        def results(index):
            self.show_results()
            tabs.setCurrentIndex(index)

        add(self.drop_zone, '添加交战双方',
            '从单位列表拖入两方；拖到甲方或乙方槽位可替换该方。点击 × 可移除。引导只展示控件，不会开始或停止计算。')
        settings(self.duration, '确认场景参数',
                 '设置模拟时限和双方配置。单局与批量可填写固定距离；距离扫描稍后设置范围。双方静止，掩体减伤由你输入。')
        settings(self.seed, '复现一次运行',
                 '要复现同一结果，先恢复原报告的场景条件，再关闭随机生成并填入报告记录的种子。仅使用相同种子并不足够。')
        if mode == 'batch':
            settings(self.batch_trials, '设置批量样本量',
                     '每个场景单独计算。启用配对对比后，同一组种子会分别运行基准与对照。区间只反映抽样误差。')
            settings(self.add_scenario_button, '管理附加场景',
                     '当前场景总是纳入计算。填好附加场景的距离、时限和掩体后再添加；用场景卡编辑或移除。')
        action_text = {
            'single': '双方就绪后运行单局；按钮上方显示固定距离和最长时限。',
            'batch': '开跑前核对场景数、每场景试验数和配置数。提前停止后仍可查看已完成的结果。',
            'scan': '先选择范围、采样方式和每点试验数，再预览计划并确认。自适应预算是上限，不是实际完成次数。',
        }
        add(self._action_stack, '核对任务并运行', action_text[mode])
        if mode == 'single':
            add(self.summary, '读单局结果',
                '先看结束原因和双方最终状态。时间线默认显示关键事件，可切到全部事件；同一时刻的事件一起结算。',
                lambda: results(0))
        elif mode == 'batch':
            add(self.batch_scenario_results.table if self.latest_report(mode) and not self.batch_scenario_results.isHidden()
                else self._multi_widgets[mode][1], '读批量结果',
                '每个计划场景一行。选择一行查看样本量、适用的置信区间和未分胜负原因。未运行不是 0% 胜率。',
                lambda: results(0))
        else:
            ready = tabs.isTabEnabled(1)
            add(tabs.tabBar() if ready else self._multi_widgets[mode][1], '读距离扫描',
                '在结果分析里查看已完成、部分完成和未运行的采样点。候选变化是一个待复核的区间，不是精确的临界距离。',
                lambda: results(1 if ready else 0))
        if self.latest_report(mode) is not None:
            add(self._report_actions, '查看或复制运行条件',
                '这里保存的是当次报告的条件。修改当前设置后，旧报告和它的条件仍可查询与复制。')
        else:
            add(tabs.tabBar(), '查看或复制运行条件',
                '首次运行产生报告后，结果区上方会出现「查看运行条件」和「复制运行条件」。')
        return steps

    def start_guide(self):
        if self._tour_overlay is not None or not self.isVisible() or self._batch_cancel is not None:
            return
        tabs = self.single_tabs if self._mode == 'single' else self._multi_widgets[self._mode][3]
        self._guide_view = (self._compact_page, self.advanced_button.isChecked(),
                            self.config_scroll.verticalScrollBar().value(), tabs, tabs.currentWidget())
        overlay = TourOverlay(self, self._guide_steps())
        self._tour_overlay = overlay
        overlay.finished.connect(self._dispose_guide)
        overlay.start()

    def _finish_guide(self):
        if self._tour_overlay is not None:
            self._tour_overlay.finish()

    def _dispose_guide(self):
        overlay, self._tour_overlay = self._tour_overlay, None
        if overlay is not None:
            page, advanced, scroll, tabs, tab = self._guide_view
            self.advanced_button.setChecked(advanced)
            if tab is not None and tabs.isTabEnabled(tabs.indexOf(tab)):
                tabs.setCurrentWidget(tab)
            self._show_page(page)
            self.config_scroll.widget().layout().activate()
            self.config_scroll.verticalScrollBar().setValue(scroll)
            overlay.deleteLater()

    def hideEvent(self, event):
        self._finish_guide()
        self._stop_playback()
        super().hideEvent(event)

    @property
    def items(self):
        items = []
        for index, side in enumerate((self.left, self.right)):
            if side.unit_id is not None:
                record = side.unit()
                name = record.get('HUDName') or record.get('Name') or str(side.unit_id)
                items.append({'__key': index, '__display': f'{side.title()}: {name}', '__name': name})
        return items

    def set_replay_matchup(self, left, right, distance):
        """Apply a confirmed pair, including mirror matches, without running a battle."""
        if self._batch_cancel is not None:
            return False
        self._alternate_key = None
        self.left.set_unit(*left)
        self.right.set_unit(*right)
        self.distance.setValue(distance)
        self._assignment_changed()
        self.set_mode('single')
        self._show_page('settings')
        return True

    def add_compare_item(self, data_key, item_id, options=None, *, side=None):
        if self._batch_cancel is not None or side not in (None, 0, 1):
            return False
        if data_key != self.data_key:
            self.drop_zone.show_message(tr('仅支持地面步兵、载具和直升机。'))
            return False
        try:
            unit_id = int(item_id)
        except (TypeError, ValueError):
            return False
        record = self.dm.id_maps.get('Units', {}).get(unit_id)
        if not record or record.get('Type') not in (2, 4, 8) or record.get('CategoryType') == 4:
            self.drop_zone.show_message(tr('仅支持地面步兵、载具和直升机。'))
            return False
        if options is None:
            options = self.dm.get_unit_option_state(unit_id)
            if options is None:
                options = self.dm.get_default_unit_options(unit_id)
        # Match comparison: identity includes the selected upgrades.
        signature = {option['Id'] for option in options}
        sides = (self.left, self.right)
        if any(side.unit_id == unit_id and {o['Id'] for o in side.selected_options()} == signature for side in sides):
            self.drop_zone.show_message(tr('该配置已加入模拟战斗'))
            return False
        side = next((slot for slot in sides if slot.unit_id is None), None) if side is None else sides[side]
        if side is None:
            self.drop_zone.show_message(tr('双方已有单位，请先移除一方。'))
            return False
        self._alternate_key = None
        side.set_unit(unit_id, options)
        self._assignment_changed()
        return True

    def remove_compare_item(self, entry_key):
        if self._batch_cancel is not None:
            return
        (self.left, self.right)[entry_key].set_unit(None, [])
        self._assignment_changed()

    def _assignment_changed(self):
        ready = self.left.unit_id is not None and self.right.unit_id is not None
        self.drop_zone.update_hint()
        self._reflow_sides()
        self._set_batch_busy(self._batch_cancel is not None)
        if self._batch_cancel is None:
            self._sync_batch_alternate()
        self._refresh_report_stamp()
        if self.latest_report('single') is None:
            self.summary.setText(tr('运行单局后，结果会显示在这里。' if ready else '请为双方各加入一个单位。'))

    def _apply_batch_preset(self):
        trials = self.batch_presets.currentData()
        if trials is not None:
            self.batch_trials.setValue(trials)
        elif self.batch_presets.hasFocus():
            self.batch_trials.setFocus()
            self.batch_trials.selectAll()

    def _sync_batch_preset(self, trials):
        index = self.batch_presets.findData(trials)
        blocked = self.batch_presets.blockSignals(True)
        self.batch_presets.setCurrentIndex(index if index >= 0 else self.batch_presets.count() - 1)
        self.batch_presets.blockSignals(blocked)

    def _sync_batch_alternate(self):
        index = self.batch_side.currentData()
        side = None if index is None else (self.left, self.right)[index]
        key = (index, None if side is None else side.unit_id)
        if key == getattr(self, '_alternate_key', None):
            return
        self._alternate_key = key
        while self.batch_alt_form.rowCount():
            self.batch_alt_form.removeRow(0)
        self.batch_alt_options.clear()
        if side is not None and side.unit_id is not None:
            for n, original in enumerate(side.options, 1):
                combo = QComboBox()
                combo.setMinimumContentsLength(12)
                combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
                for i in range(original.count()):
                    combo.addItem(original.itemText(i), original.itemData(i))
                combo.setCurrentIndex(original.currentIndex())
                combo.currentIndexChanged.connect(self._refresh_report_stamp)
                self.batch_alt_options.append(combo)
                _add_field(self.batch_alt_form, '改装 {n}', combo, n=n)
            if not self.batch_alt_options:
                self.batch_alt_form.addRow(_text(tr('所选一方没有可更改的改装。')))
        self.batch_alternate.setVisible(side is not None and side.unit_id is not None)

    def _current_scenario(self):
        return (self.distance.value(), self.duration.value(), self.left.cover.value(), self.right.cover.value())

    def _scenario_message(self, text):
        self._scenario_notice.setText(tr(text))
        self._scenario_notice.show()
        self._scene_fade.start()

    def _scenario_fields(self):
        return (self.extra_distance, self.extra_duration, self.extra_left_cover, self.extra_right_cover)

    def _add_batch_scenario(self):
        scenario = tuple(field.value() for field in self._scenario_fields())
        card = self._editing_card
        if scenario == self._current_scenario() or any(
                item != card and saved == scenario for item, saved in self._extra_scenarios.items()):
            self._scenario_message('此场景已在批量计算中，无需重复添加。')
            return
        if card is None and len(self._extra_scenarios) >= 9:
            return
        before = tuple(self._extra_scenarios.values())
        if card is None:
            card = self._append_scenario(scenario)
        elif self._extra_scenarios[card] != scenario:
            self._extra_scenarios[card] = scenario
            self._update_scenario_card(card)
        else:
            self._finish_scenario_edit()
            return
        self._remember_scenario_change(before)
        self._scenario_message('已保存场景。')

    def _append_scenario(self, scenario):
        card = QFrame()
        card.setFrameShape(QFrame.Shape.StyledPanel)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(6, 3, 6, 3)
        card.description = _text()
        layout.addWidget(card.description)
        row = QHBoxLayout()
        layout.addLayout(row)
        remove = QPushButton(tr('移除场景'), autoDefault=False)
        remove.clicked.connect(lambda: self._remove_batch_scenario(card))
        row.addWidget(remove)
        edit = QPushButton(tr('编辑场景'), autoDefault=False)
        edit.clicked.connect(lambda: self._edit_scenario(card))
        row.addWidget(edit)
        self._extra_scenarios[card] = scenario
        self._scenario_cards.addWidget(card)
        self._update_scenario_card(card)
        return card

    def _update_scenario_card(self, card):
        distance, duration, left, right = self._extra_scenarios[card]
        title = f'{distance:g} m / {duration:g} s'
        details = tr('掩体减伤：甲方 {left:g}% · 乙方 {right:g}%').format(left=left, right=right)
        card.description.setText(f'{title}\n{details}')
        for button in card.findChildren(QPushButton):
            button.setAccessibleDescription(f'{title} · {details}')

    def _edit_scenario(self, card):
        self._editing_card = card
        for field, value in zip(self._scenario_fields(), self._extra_scenarios[card]):
            field.setValue(value)
        self.add_scenario_button.setText(tr('保存场景'))
        self.add_scenario_button.setEnabled(True)
        self.cancel_scenario_button.show()
        self._scenario_message('正在编辑所选场景。')
        self.config_scroll.ensureWidgetVisible(self.extra_distance)
        self.extra_distance.setFocus()

    def _finish_scenario_edit(self):
        self._editing_card = None
        self.cancel_scenario_button.hide()
        self.add_scenario_button.setText(tr('添加场景'))
        self.add_scenario_button.setEnabled(len(self._extra_scenarios) < 9)
        self._scenario_notice.hide()

    def _remember_scenario_change(self, previous):
        self._scene_undo = previous
        self.undo_scenario_button.setEnabled(True)
        self._finish_scenario_edit()
        self._update_batch_total()

    def _discard_scenario_card(self, card):
        del self._extra_scenarios[card]
        self._scenario_cards.removeWidget(card)
        card.hide()
        card.deleteLater()

    def _remove_batch_scenario(self, card):
        before = tuple(self._extra_scenarios.values())
        self._discard_scenario_card(card)
        self._remember_scenario_change(before)
        self._scenario_message('已移除场景，可撤销。')

    def _undo_scenario(self):
        if self._scene_undo is None:
            return
        before, self._scene_undo = self._scene_undo, None
        for card in tuple(self._extra_scenarios):
            self._discard_scenario_card(card)
        for scenario in before:
            self._append_scenario(scenario)
        self.undo_scenario_button.setEnabled(False)
        self._finish_scenario_edit()
        self._update_batch_total()
        self._scenario_message('已撤销场景更改。')

    def _batch_scene_values(self):
        return tuple(dict.fromkeys((self._current_scenario(), *self._extra_scenarios.values())))

    def _update_batch_total(self):
        count = len(self._batch_scene_values())
        total = self.batch_trials.value() * count * (2 if self.batch_side.currentData() is not None else 1)
        self.batch_total.setText(tr('共 {count} 个场景，预计计算 {total:,} 局').format(count=count, total=total))
        self._refresh_task_summary()
        if hasattr(self, '_report_inputs'):
            self._refresh_report_stamp()

    def _batch_inputs(self):
        scenarios = self._batch_scene_values()
        units = (self.left.battle_unit(), self.right.battle_unit())
        alternate = None
        index = self.batch_side.currentData()
        if index is not None:
            side = (self.left, self.right)[index]
            options = [combo.currentData() for combo in self.batch_alt_options if combo.currentData() is not None]
            if [o['Id'] for o in side.selected_options()] == [o['Id'] for o in options]:
                raise ValueError(tr('请选择与当前配置不同的对照改装。'))
            alternate = list(units)
            alternate[index] = side.battle_unit(options)
            alternate = tuple(alternate)
        return units, alternate, scenarios

    def _start_or_cancel_batch(self):
        if self._batch_cancel is not None:
            self._batch_cancel.set()
            self.batch_button.setEnabled(False)
            self._sync_action()
            self._show_batch_progress(self._completed_calls)
            return
        if self.left.unit_id is None or self.right.unit_id is None:
            return
        try:
            units, alternate, scenarios = self._batch_inputs()
        except ValueError as error:
            QMessageBox.warning(self, tr('批量结果'), tr(str(error)))
            return
        job = self._make_job(units, alternate)
        if self._confirm_job(job.total(scenarios)):
            self._launch_job(job, scenarios)

    def _make_job(self, units, alternate, *, alternate_morale=None) -> BattleJob:
        changes = []
        equipment_comparison = None
        if alternate_morale is not None:
            changes.append(tr('同种子配对：仅切换士气模拟'))
        elif alternate is not None:
            index = self.batch_side.currentData()
            side = (self.left, self.right)[index]
            original_options = side.selected_options()
            alternate_options = [combo.currentData() for combo in self.batch_alt_options if combo.currentData() is not None]
            equipment_comparison = (index, self.dm.compute_unit_config_stats(side.unit_id, original_options)[0],
                                    self.dm.compute_unit_config_stats(side.unit_id, alternate_options)[0])
            for i, (original, changed) in enumerate(zip(side.options, self.batch_alt_options), 1):
                if original.currentIndex() != changed.currentIndex():
                    changes.append(tr('{side} · 改装 {n}：{before} → {after}').format(
                        side=tr(('甲方', '乙方')[index]), n=i, before=original.currentText(), after=changed.currentText()))
        seed = randbelow(self.seed.maximum() + 1) if self.auto_seed.isChecked() else self.seed.value()
        return BattleJob(units, alternate, dict(battle_armor_settings(self.dm)), self.batch_trials.value(), seed,
                         self.morale.isChecked(), (self.left.elevation.value(), self.right.elevation.value()),
                         alternate_morale, self.batch_analyze.isChecked() or equipment_comparison is not None,
                         tuple(changes), equipment_comparison=equipment_comparison)

    def _launch_job(self, job: BattleJob, scenarios, *, followup=False):
        mode = 'scan' if job.plan is not None else 'batch'
        self.set_mode(mode)
        self.show_results()
        self._bind_report_context(mode)
        self._batch_job = job
        source_report = self.latest_report('scan') if followup or job.confirm_brackets or getattr(self, '_scan_followup', False) else None
        self._run_setup = source_report.setup if source_report is not None else self._setup_snapshot()
        self._run_artwork_records = (source_report.artwork_records if source_report is not None
                                     else self._selected_artwork_records())
        if source_report is not None:
            self._run_alternate_artwork_records = source_report.alternate_artwork_records
        elif job.equipment_comparison is not None:
            self._run_alternate_artwork_records = self._selected_artwork_records(alternate_side=job.equipment_comparison[0])
        else:
            self._run_alternate_artwork_records = ()
        self._batch_scenario_values = scenarios
        self._batch_change_lines = job.changes
        self._batch_trials = job.trials
        self._batch_seed = job.seed
        self.seed.setValue(job.seed)
        self._starting_inputs = (self._input_signature(mode) if not followup and not job.confirm_brackets
                                 and not getattr(self, '_scan_followup', False) else None)
        self._refining = False
        self._round_progress = None
        self._batch_messages = SimpleQueue()
        self._batch_cancel = Event()
        self.batch_tabs.show()
        self.batch_results.show()
        self.batch_summary.show()
        self.batch_tabs.setCurrentIndex(0)
        self.batch_tabs.setTabEnabled(1, False)
        self.batch_results.verticalScrollBar().setValue(0)
        if mode == 'batch':
            self.batch_scenario_results.clear()
        self.batch_button.setText(tr('停止批量计算'))
        self._set_batch_busy(True)
        extra = extra_point_limit(job) * job.trials * (2 if job.alternate is not None else 1) if job.plan and not job.adaptive else 0
        self.batch_progress.setFormat('%v / %m' if job.adaptive else '%v / %m (%p%)')
        self.batch_progress.setRange(0, 0 if job.adaptive else job.total(scenarios) + extra)
        self.batch_progress.show()
        self._show_batch_progress(0)
        common = (self._batch_messages, self._batch_cancel)
        if job.plan is None:
            Thread(target=_run_batch, daemon=False, args=(*common, job.units, job.alternate, scenarios, job.settings,
                   job.trials, job.seed, job.morale, job.elevations, job.analyze, job.alternate_morale)).start()
        else:
            Thread(target=_run_scan, daemon=False, args=(*common, job, scenarios)).start()
        self._batch_timer.start()

    def _start_morale_comparison(self):
        try:
            units = (self.left.battle_unit(), self.right.battle_unit())
        except ValueError as error:
            QMessageBox.warning(self, tr('结果分析'), tr(str(error)))
            return
        scenarios = self._batch_scene_values()
        job = replace(self._make_job(units, units, alternate_morale=not self.morale.isChecked()), analyze=True)
        if self._confirm_job(job.total(scenarios), always=True):
            self._launch_job(job, scenarios)

    def _start_scan(self):
        try:
            units, alternate, _ = self._batch_inputs()
        except ValueError as error:
            QMessageBox.warning(self, tr('全距离比较'), tr(str(error)))
            return
        self.set_mode('scan')
        self._configure_scan(self._make_job(units, alternate), self.duration.value())

    def _confirm_job(self, total, *, points=None, always=False, extra=0, adaptive=False, sampling=None):
        if total > DEFAULT_WORK_CAP:
            QMessageBox.warning(self, tr('批量结果'),
                                tr('最多允许计算 {limit:,} 局。').format(limit=DEFAULT_WORK_CAP))
            return False
        if points is None and not always and total <= 50_000:
            return True
        text = tr('扫描最多计算 {total:,} 局；证据充足的点可提前结束。' if adaptive else
                  '计划计算 {total:,} 局。' if points is not None else '预计计算 {total:,} 局。').format(total=total)
        if points is not None:
            count, start, stop = points
            text = tr('{start:.12g}–{stop:.12g} m · {points:,} 个采样点').format(
                start=start, stop=stop, points=count) + '\n' + text
        if sampling:
            text += '\n' + sampling
        if extra:
            text += '\n' + tr('自动补点最多增加 {extra:,} 局。').format(extra=extra)
        if total + extra > 50_000:
            text += '\n' + tr('计算量较大，可取消后调整采样或试验数。')
        return QMessageBox.question(self, tr('开始批量计算'), text) == QMessageBox.StandardButton.Yes

    def _configure_scan(self, job: BattleJob, duration, bounds=None, mode='either'):
        reference = bounds[1] if bounds else self.distance.value()
        options = DistanceOptions(self, job, reference, bounds, mode)
        if bounds is not None:
            options.reversals.setChecked(job.find_reversals)
            options.reversal_budget.setValue(job.reversal_budget)
            options.reversal_tolerance.setValue(job.reversal_tolerance)
        if bounds is None and self._scan_defaults:
            for control, value in zip((options.mode, options.start, options.stop, options.density,
                                       options.points, options.step, options.trials, options.reversals,
                                        options.reversal_budget, options.reversal_tolerance, options.adaptive), self._scan_defaults):
                if isinstance(control, QComboBox):
                    control.setCurrentIndex(value)
                elif isinstance(control, QCheckBox):
                    control.setChecked(value)
                else:
                    control.setValue(value)
        while options.exec() == options.DialogCode.Accepted:
            if bounds is None:
                self._scan_defaults = (options.mode.currentIndex(), options.start.value(), options.stop.value(),
                                       options.density.currentIndex(), options.points.value(), options.step.value(),
                                       options.trials.value(), options.reversals.isChecked(),
                                       options.reversal_budget.value(), options.reversal_tolerance.value(),
                                       options.adaptive.isChecked())
            values = options.options()
            try:
                plan = plan_distance_scan(job.units, alternate=job.alternate, settings=job.settings,
                                          morale=job.morale, alternate_morale=job.alternate_morale,
                                          elevations=job.elevations, **values)
            except ValueError as error:
                QMessageBox.warning(self, tr('全距离比较'), tr(str(error)))
                continue
            job = replace(job, plan=plan, analyze=True, trials=values['trials'], scan_mode=values['mode'],
                          adaptive=options.adaptive.isChecked(),
                          find_reversals=options.reversals.isChecked(), reversal_budget=options.reversal_budget.value(),
                          reversal_tolerance=options.reversal_tolerance.value(), confirm_brackets=())
            cover = tuple(unit.armor.cover_reduction for unit in job.units)
            scenarios = tuple((distance, duration, *cover) for distance in plan.distances)
            extra = (extra_point_limit(job) * job.trials * (2 if job.alternate is not None else 1)
                     if not job.adaptive else 0)
            sampling = tr('采样方式') + ': ' + options.density.currentText()
            if job.adaptive:
                sampling += ' · ' + tr('自适应分配试验')
            if self._confirm_job(job.total(scenarios), points=(len(scenarios), plan.start, plan.stop),
                                 extra=extra, adaptive=job.adaptive, sampling=sampling):
                if bounds is None:
                    self._scan_origin = None
                self._launch_job(job, scenarios)
                return

    def _verify_scan(self):
        report = self.latest_report('scan')
        index = self._multi_widgets['scan'][-1].scene.currentIndex()
        if report is None or index < 0 or self._batch_cancel is not None:
            return
        job, scenario = report.job, report.scenarios[index]
        seed = confirmation_seed(job.seed, search_trials=job.trials, confirmation_trials=job.trials)
        if self._confirm_job(job.total((scenario,)), always=True):
            self._launch_job(replace(job, plan=None, adaptive=False, seed=seed), (scenario,), followup=True)

    def _verify_bracket(self, bracket):
        report = self.latest_report('scan')
        if report is None or self._batch_cancel is not None:
            return
        job = report.job
        indices = [job.plan.distances.index(d) for d in confirmation_distances((bracket,))]
        scenarios = tuple(report.scenarios[i] for i in indices)
        seed = confirmation_seed(job.seed, search_trials=job.trials, confirmation_trials=job.trials)
        if self._confirm_job(job.total(scenarios), always=True):
            self._launch_job(replace(job, plan=None, adaptive=False, seed=seed, confirm_brackets=(bracket,)), scenarios)

    def _return_scan(self):
        if self._batch_cancel is not None:
            return
        original = getattr(self, '_scan_origin', None) if self.sender() is self._multi_widgets['scan'][-1].back else None
        if original is not None:
            self.set_mode('scan')
            self._latest_reports['scan'] = original
            self.batch_report.set_report(original.job, original.scenarios, original.rows, original.brackets)
            self.batch_report.restore_view_state(self._scan_origin_view)
            self._report_inputs['scan'] = self._scan_origin_inputs
            self._refresh_report_stamp()
            calls = sum(row[0].completed for row in original.rows if row) * (2 if original.job.alternate else 1)
            if original.job.adaptive:
                self._finish_adaptive_progress(original.job.plan, calls, paired=original.job.alternate is not None)
            else:
                self.batch_progress.setFormat('%v / %m')
                self.batch_progress.setRange(0, original.job.plan.work)
                self.batch_progress.setValue(calls)
            self.batch_summary.setText(self._scan_origin_summary)
            self._scan_origin = None
        else:
            self.set_mode('scan')
        self.batch_tabs.setCurrentIndex(1)
        self.show_results()

    def _refine_scan(self):
        report = self.latest_report('scan')
        if report is None or self._batch_cancel is not None:
            return
        job = report.job
        index = self._multi_widgets['scan'][-1].scene.currentIndex()
        points = job.plan.distances
        if index < 0 or len(points) < 2:
            return
        bounds = self._multi_widgets['scan'][-1].drag_bounds
        low, high = bounds or (points[max(0, index - 1)], points[min(len(points) - 1, index + 1)])
        previous = getattr(self, '_scan_origin', None)
        if previous is None:
            self._scan_origin = report
            self._scan_origin_view = self._multi_widgets['scan'][-1].capture_view_state()
            self._scan_origin_inputs = self._report_inputs.get('scan')
            self._scan_origin_summary = self._multi_widgets['scan'][1].text()
        self._scan_followup = True
        try:
            self._configure_scan(job, report.scenarios[index][1], (low, high), 'custom')
        finally:
            self._scan_followup = False
        if self._batch_cancel is None and previous is None:
            self._scan_origin = None

    def _open_scene(self):
        if self.latest_report('single') is not None:
            self.set_mode('single')
            self.show_results()
            self.single_tabs.setCurrentWidget(self.scene)

    def _replay_example(self, index, seed, lineup, *, mode=None):
        if self._batch_cancel is not None:
            return
        report = self.latest_report(mode or self._report_context)
        if report is None:
            return
        job = report.job
        distance, duration, *covers = report.scenarios[index]
        units = scenario_units(job.alternate if lineup else job.units, covers)
        morale = job.alternate_morale if lineup and job.alternate_morale is not None else job.morale
        if seed is None:
            seed = Random(job.seed).sample(range(1 << 31), job.trials)[0]
        setup = '\n'.join((report.setup, tr(('基准配置', '对照配置')[lineup]), *(job.changes if lineup else ())))
        artwork_records = (report.alternate_artwork_records or report.artwork_records
                           if lineup else report.artwork_records)
        replay = BattleDialog(self.dm, self)
        replay.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        title = tr(('基准配置', '对照配置')[lineup])
        replay.setWindowTitle(tr('代表局回放') + f' · {distance:.10g} m · ' + title)
        replay.prepare_example(units, distance, duration, job.settings, seed, morale, job.elevations, setup,
                               artwork_records)
        replay.show()
        replay.single_tabs.setCurrentIndex(1)

    def prepare_example(self, units, distance, duration, settings, seed, morale, elevations, setup, artwork_records):
        self._render_single(units, distance, duration, settings, seed, morale, elevations, setup=setup,
                            artwork_records=artwork_records)
        for widget in (self._task_summary, self.workbench_title, self.scene_button, self.drop_zone,
                       self._mode_hint, self._navigation, self.config_scroll,
                       self.guide_button, self.matrix_button, self._action_stack, *self.mode_buttons.values(),
                       *self._page_buttons.values()):
            widget.hide()
        self._compact_page = 'results'
        self._replay_only = True
        self._result_pane.show()
        self._results.show()
        self._refresh_report_stamp()

    def _set_batch_busy(self, busy):
        for widget in (self.scene_settings, self.left, self.right, self.drop_zone, self.batch_presets,
                       self.batch_trials, self.batch_side, self.batch_alternate, self.batch_scenarios, self.batch_analyze):
            widget.setEnabled(not busy)
        ready = self.left.unit_id is not None and self.right.unit_id is not None
        self.run_button.setEnabled(ready and not busy)
        self.batch_button.setEnabled(ready or busy)
        self.scan_button.setEnabled(ready and not busy)
        self.morale_compare_button.setEnabled(ready and not busy)
        self._sync_action()

    def _show_batch_progress(self, count):
        self._completed_calls = count
        current = self._round_progress
        if current is not None:
            _, start, total = current
            self.batch_progress.setRange(0, total)
            self.batch_progress.setValue(count - start)
        elif self.batch_progress.maximum():
            self.batch_progress.setValue(count)
        if self._batch_cancel.is_set():
            status = tr('正在停止… · 已完成的结果会保留')
        elif self._batch_job.plan is not None and self._batch_job.adaptive:
            if current is None:
                status = tr('正在准备扫描…')
            else:
                name, start, total = current
                stage = tr({'survey': '全程初扫', 'resample': '重点追加试验', 'refine': '区间补点'}[name])
                status = tr('{stage} · 本轮 {done:,}/{total:,} 局 · 累计 {count:,} 局').format(
                    stage=stage, done=count - start, total=total, count=count)
        elif self._batch_job.plan is not None:
            planned = self._batch_job.plan.work
            if self._refining:
                per_point = self._batch_job.trials * (2 if self._batch_job.alternate is not None else 1)
                status = tr('正在细化候选区间 · 已补 {done} 点，最多 {total} 点').format(
                    done=max(0, count - planned) // per_point, total=extra_point_limit(self._batch_job))
            else:
                status = tr('正在扫描 · 计划距离点已完成 {done:,}/{total:,}').format(
                    done=count * len(self._batch_job.plan.points) // planned,
                    total=len(self._batch_job.plan.points))
        else:
            status = tr('正在批量模拟：{done}/{total} 场').format(done=count, total=self.batch_progress.maximum())
        self.batch_summary.setText(status)
        self._run_status.setText(status)

    def _stop_batch_on_close(self):
        if self._batch_cancel is not None:
            self._batch_cancel.set()

    def _poll_batch(self):
        while True:
            try:
                kind, value = self._batch_messages.get_nowait()
            except Empty:
                return
            if kind == 'stage':
                self._round_progress = value
                self._show_batch_progress(self._completed_calls)
                continue
            if kind in ('progress', 'refinement'):
                self._refining |= kind == 'refinement'
                self._show_batch_progress(value)
                continue
            self._batch_timer.stop()
            stopped = self._batch_cancel.is_set()
            self._batch_cancel = None
            self.batch_button.setText(tr('运行批量'))
            self._set_batch_busy(False)
            if kind == 'error':
                self.batch_progress.hide()
                self.batch_summary.setText(tr('批量计算失败：{error}').format(error=tr(value)))
            else:
                brackets = ()
                if kind == 'scan':
                    plan, self._batch_scenario_values, value, brackets = value
                    self._batch_job = replace(self._batch_job, plan=plan)
                    if not self._batch_job.adaptive:
                        self.batch_progress.setMaximum(plan.work)
                self._show_scenario_results(value, stopped=stopped)
                job = self._batch_job
                if job.confirm_brackets:
                    original = self.latest_report('scan')
                    points = {p.distance: p for p in original.job.plan.points}
                    fresh = {scene[0]: (points[scene[0]], row[0], row[1].alternate if row[1] else None)
                             for scene, row in zip(self._batch_scenario_values, value) if row}
                    checked = confirm_reversal_brackets(job.confirm_brackets, fresh, trials=job.trials)
                    self._multi_widgets['scan'][-1].apply_confirmation(checked, job.seed, samples=fresh, trials=job.trials)
                    self.batch_summary.setText(self.batch_summary.text() + '\n' + self._multi_widgets['scan'][-1].confirmation_text(checked[0]))
                self._latest_reports[self._report_context] = MultiReport(
                    job, tuple(self._batch_scenario_values), tuple(value), brackets, self._run_setup, stopped,
                    artwork_records=self._run_artwork_records,
                    alternate_artwork_records=self._run_alternate_artwork_records)
                self._report_inputs[self._report_context] = self._starting_inputs
                if value:
                    self._report_fades[self._report_context].start()
                if job.analyze or job.plan is not None:
                    self.batch_report.set_report(job, self._batch_scenario_values, value, brackets)
                    self.batch_tabs.setTabEnabled(1, True)
                    if job.plan is not None and getattr(self, '_scan_origin', None) is not None:
                        self.batch_report.back.show()
                    if job.plan is None and self.latest_report('scan') is not None:
                        self.batch_report.actions.show()
                        for button in (self.batch_report.verify, self.batch_report.refine, self.batch_report.reset_zoom):
                            button.hide()
                        self.batch_report.back.show()
                    if job.plan is not None:
                        self.batch_tabs.setCurrentIndex(1)
            self._refresh_idle_status()
            self._refresh_report_stamp()
            if self._mode != 'single':
                self._bind_report_context(self._mode)
            return

    def _finish_adaptive_progress(self, plan, calls, *, paired):
        # Final progress describes only assigned work, not unused budget.
        assigned = sum(plan.trial_targets) or plan.work
        if plan.trial_targets and paired:
            assigned *= 2
        self.batch_progress.setRange(0, assigned)
        self.batch_progress.setValue(calls)
        self.batch_progress.setFormat(tr('累计完成 {done:,} 局').format(done=calls))

    def _show_scenario_results(self, results, *, stopped=False):
        scenarios = self._batch_scenario_values
        paired = self._batch_job.alternate is not None
        calls = sum(row[0].completed for row in results if row) * (2 if paired else 1)
        if not self._batch_job.adaptive:
            self.batch_progress.setValue(calls)
        if self._batch_job is not None and self._batch_job.plan is not None:
            targets = self._batch_job.plan.trial_targets or (self._batch_trials,) * len(results)
            complete = sum(row is not None and row[0].completed == target for row, target in zip(results, targets))
            partial = sum(row is not None and row[0].completed < target for row, target in zip(results, targets))
            missing = len(scenarios) - complete - partial
            heading = '扫描已停止' if stopped or partial or missing else '扫描已完成'
            usage = ()
            if self._batch_job.adaptive:
                self._finish_adaptive_progress(self._batch_job.plan, calls, paired=paired)
                usage = (tr('累计完成 {done:,} 局').format(done=calls),)
            self.batch_summary.setText('\n'.join((tr(heading), *usage,
                tr('采样点：已完成 {done} · 部分完成 {partial} · 未运行 {missing}').format(
                    done=complete, partial=partial, missing=missing),
                tr('批次种子：{seed}').format(seed=self._batch_seed), *self._batch_change_lines)))
            return
        total = self._batch_job.total(scenarios)
        heading = '批量计算完成：{done}/{total} 场' if calls == total and not stopped else '批量计算已停止：{done}/{total} 场'
        self.batch_summary.setText('\n'.join((tr(heading).format(done=calls, total=total),
            tr('批次种子：{seed}').format(seed=self._batch_seed), *self._batch_change_lines)))
        self.batch_scenario_results.set_results(self._batch_job, scenarios, results)

    def _stop_playback(self):
        self._playing = False
        self._play_timer.stop()
        self.play_timeline.setText(tr('播放'))
        self.scene.update_play_label()

    def _toggle_play(self):
        if self._playing:
            self._stop_playback()
        else:
            self._playing = True
            self.play_timeline.setText(tr('暂停'))
            self.scene.play.setText(tr('暂停'))
            if self._frame >= len(self._step_rows) - 1:
                self._frame = -1
            self._advance_frame()

    def _advance_frame(self):
        report = self.latest_report('single')
        if report is None or self._frame + 1 >= len(report.result.steps):
            self._stop_playback()
            return
        self._select_timeline_step(self._frame + 1)
        steps = report.result.steps
        if self._playing and self._frame + 1 < len(steps):
            interval = (steps[self._frame + 1].time - steps[self._frame].time) / self.play_speed.currentData()
            self._play_timer.start(min(2147483647, max(1, round(interval * 1000))))
        elif self._playing:
            self._stop_playback()

    @staticmethod
    def _apply_timeline_icon(items, icon):
        if not icon.isNull():
            for item in items:
                item.setIcon(icon)

    def _filter_timeline(self):
        owner = self.timeline_side_filter.currentIndex() - 1
        kind = self.timeline_kind_filter.currentIndex()
        for row in range(self.timeline.rowCount()):
            item = self.timeline.item(row, 0)
            if item is None:
                continue
            _, side, category = item.data(Qt.ItemDataRole.UserRole)
            kind_mismatch = (category not in (2, 3) and not item.data(Qt.ItemDataRole.UserRole + 1)
                             if kind == 4 else bool(kind and kind != category))
            self.timeline.setRowHidden(row, (owner >= 0 and side != owner) or kind_mismatch)

    def _select_plot_row(self, row, *_):
        item = self.timeline.item(row, 0)
        if item is not None:
            self._frame = item.data(Qt.ItemDataRole.UserRole)[0]
            self.single_plot.select_step(self._frame)
            self.scene.select_step(self._frame)

    def _select_timeline_step(self, step):
        if step == -1:
            self._frame = -1
            self.single_plot.select_step(-1)
            self.timeline.clearSelection()
            self.scene.select_step(-1)
            return
        rows = self._step_rows.get(step, ())
        if not rows:
            return
        self._frame = step
        self.single_plot.select_step(step)
        self.scene.select_step(step)
        visible = tuple(row for row in rows if not self.timeline.isRowHidden(row))
        self.timeline.clearSelection()
        if not visible:
            return
        self.timeline.selectRow(visible[0])
        if len(visible) > 1:
            from PySide6.QtWidgets import QTableWidgetSelectionRange
            for row in visible[1:]:
                self.timeline.setRangeSelected(QTableWidgetSelectionRange(row, 0, row, self.timeline.columnCount()-1), True)
        if motion_policy.mode == 'system' and self.single_tabs.currentIndex() == 0:
            self.timeline.scrollToItem(self.timeline.item(visible[0], 0))

    def _jump_to_evidence(self, index):
        row = self.single_links.itemData(index)
        if row is not None:
            self._show_evidence_row(row)
            self.single_links.setCurrentIndex(0)

    def _show_evidence_row(self, row):
        self._stop_playback()
        self.timeline_side_filter.setCurrentIndex(0)
        self.timeline_kind_filter.setCurrentIndex(0)
        self.single_tabs.setCurrentIndex(0)
        item = self.timeline.item(row, 0)
        self.timeline.selectRow(row)
        self._select_plot_row(row)
        self.timeline.scrollToItem(item, QAbstractItemView.ScrollHint.PositionAtCenter)

    def run_battle(self):
        if self._batch_cancel is not None:
            return
        try:
            units = (self.left.battle_unit(), self.right.battle_unit())
        except ValueError as error:
            self.single_tabs.setCurrentIndex(0)
            self.summary.setText(tr(str(error)))
            return
        if self.auto_seed.isChecked():
            self.seed.setValue(randbelow(self.seed.maximum() + 1))
        self._render_single(units, self.distance.value(), self.duration.value(), battle_armor_settings(self.dm),
                            self.seed.value(), self.morale.isChecked(),
                            (self.left.elevation.value(), self.right.elevation.value()), setup=self._setup_snapshot(),
                            artwork_records=self._selected_artwork_records())

    def _compare_single_model(self):
        report = self.latest_report('single')
        if report is None or report.cqc_profile is None or self._batch_cancel is not None:
            return
        self._render_single(report.units, report.distance, report.duration, report.settings, report.seed,
                            report.morale, report.elevations, setup=report.conditions,
                            force_original=report.use_cqc, comparing=True, artwork_records=report.artwork_records)

    def _render_single(self, units, distance, duration, settings, seed, morale, elevations, *, setup='',
                       force_original=False, comparing=False, artwork_records=()):
        self.set_mode('single')
        self.show_results()
        if not comparing:
            settings = MappingProxyType(dict(settings))
        cqc_scene = is_cqc_scenario(units, distance)
        use_cqc = cqc_scene and cqc_settings(settings) is not None and not force_original
        try:
            result = simulate_battle(*units, distance, duration, settings, seed=seed, morale=morale,
                                     elevations=elevations, diagnostics='detailed', use_cqc=use_cqc)
        except ValueError as error:
            if not comparing:
                self.single_tabs.setCurrentIndex(0)
            (self._run_status if comparing else self.summary).setText(tr(str(error)))
            return
        report = SingleReport(units, distance, duration, settings, seed, morale, elevations, result, setup, use_cqc,
                              artwork_records=artwork_records)
        self._stop_playback()
        self._frame = -1
        self._timeline_artwork.clear()
        self.timeline.setRowCount(0)
        self.timeline_kind_filter.setItemText(1, tr('CQB 弹药消耗' if use_cqc else '发射'))
        self.switch_single_model.setVisible(report.cqc_profile is not None)
        self.switch_single_model.setText(tr('用原版弹体模型重跑' if use_cqc else '用 CQB 模型重跑'))
        sides = (tr('甲方'), tr('乙方'))
        reason = {
            'eliminated': '{side}胜出', 'mutual': '双方同时被消灭',
            'no_fire': '双方均无 CQB 结算' if use_cqc else '当前条件下双方均未开火',
            'exhausted': '无后续交战事件，未分胜负', 'timeout': '达到时间上限，未分胜负',
        }[result.reason]
        heading = tr(reason).format(side=sides[result.winner] if result.winner is not None else '')
        side_summary = tr('{side} · {unit}：剩余生命值 {hp:.2f}/{max_hp:g} · CQB 消耗弹药 {shots}/{stock}' if use_cqc else
                          '{side} · {unit}：剩余生命值 {hp:.2f}/{max_hp:g} · 发射 {shots}/{stock} 发')
        summaries = [side_summary.format(
            side=sides[i], unit=unit.name, hp=result.health[i], max_hp=unit.health,
            shots=result.shots[i], stock=result.eligible_rounds[i]) for i, unit in enumerate(units)]
        def morale_text(i, stress):
            unit = units[i]
            if not morale or not unit.max_stress:
                return ''
            state = level(stress, unit.max_stress, unit.armor.kind == 'infantry')
            return f" · {tr(('镇定', '受压', '恐慌')[state])} {stress / unit.max_stress:.0%}"

        for i, unit in enumerate(units):
            summaries[i] += morale_text(i, result.stress[i])
            if unit.members:
                summaries[i] += ' · ' + tr('存活 {n}/{total} 人').format(n=result.members_alive[i], total=len(unit.members))
            if unit.protection:
                summaries[i] += ' · ' + tr('主动防护剩余 {n}/{total} 次').format(
                    n=result.aps_remaining[i], total=unit.protection.charges)
            if damaged := [tr(_COMPONENT_LABELS[k]) + ' · ' + tr(('轻度损坏', '重度损坏')[n - 1])
                            for k, n in zip(COMPONENTS, result.components[i]) if n]:
                summaries[i] += '\n' + ' / '.join(damaged)
            if unit.building:
                summaries[i] += ' · ' + tr('建筑 HP {hp:.2f}/{total:g}').format(
                    hp=result.building_health[i], total=unit.building.health)
        used_seed = tr('随机种子：{seed}').format(seed=seed)
        model_lines = [report.mode_text]
        if not use_cqc and any(u.rules.fa_build == FA_0914_BUILD for u in units):
            model_lines.append(caption(_FA_MODEL_NOTE))
        if result.contact_distance is not None:
            model_lines.append(tr('接敌：{time:.3f} s · 水平距离 {distance:g} m').format(
                time=result.approach_time, distance=result.contact_distance))
        elif result.approach_time:
            model_lines.append(tr('接敌途中未取得开火条件。'))
        if use_cqc:
            model_lines.append(tr('步兵 0 米在本工具中表示同一建筑区段。') + ' ' + tr(CQC_STOCK_NOTE))
        self.summary.setText('\n'.join((tr('本次模拟：{result} · 模拟时长 {time:.3f} s').format(
            result=heading, time=result.time), *model_lines, used_seed + ' · ' + tr(
                '士气模拟：开启' if morale else '士气模拟：关闭'), *summaries)))
        self.timeline.setRowCount(sum(len(step.events) for step in result.steps))
        labels = EVENTS | CQC_EVENTS
        mounts = tuple(_timeline_mount_records(unit, use_cqc) for unit in units)
        icons = {}
        row = 0
        self._step_rows = {}
        for step_index, step in enumerate(result.steps):
            self._step_rows[step_index] = range(row, row + len(step.events))
            for event in step.events:
                kind = tr(labels[event.kind])
                details = kind if event.kind in ('calm', 'shocked', 'panicked') else f'{kind} ×{event.count}'
                if event.stress_gain:
                    details += ' · ' + tr('压力 +{value:.1f}').format(value=event.stress_gain * event.count)
                if event.kind == 'component_damage':
                    details = tr(_COMPONENT_LABELS[COMPONENTS[event.component]]) + ' · ' + tr(('轻度损坏', '重度损坏')[event.severity - 1])
                if event.kind == 'launch':
                    details += ' · ' + tr('飞行 {s:.3f} s').format(s=event.flight_time)
                if event.hit_chance is not None and event.kind in ('launch', 'cqc_hit', 'cqc_miss'):
                    details += ' · ' + tr('命中概率 {chance:.0%}').format(chance=event.hit_chance)
                if event.damage:
                    details += f' · −{event.damage * event.count:.2f} HP'
                if event.overpressure:
                    if event.blended_armor:
                        details += ' · ' + caption(('超压装甲混合', 'Overpressure armor blending'))
                    else:
                        details += ' · ' + tr('超压按顶甲结算')
                if event.offset:
                    details += ' · ' + tr('偏移 {offset:.2f} m').format(offset=event.offset)
                if event.kind == 'casualty':
                    width = units[event.side].squad_width(step.members_alive[event.side])
                    if width is not None:
                        details += ' · ' + tr('水平受击框 {size:g} × {size:g} m').format(size=width)
                facing = 1 - event.side if event.kind == 'intercept' else event.side
                hp = [f'{step.health[i]:.2f}' + (f' ({step.members_alive[i]})' if units[i].members else '')
                      + morale_text(i, step.stress[i]) for i in range(2)]
                impact = ('—' if event.impact_point is None else
                          '(' + ', '.join(f'{coordinate:.2f}' for coordinate in event.impact_point) + ')')
                weapon, ammo = (event.weapon, event.ammunition)
                for col, text in enumerate((f'{step.time:.3f}', sides[facing], weapon or '—', ammo or '—',
                                            details, *hp, impact)):
                    item = QTableWidgetItem(text)
                    if col == 0:
                        category = (1 if event.kind in ('launch', 'cqc_ammo') else 3 if event.kind == 'intercept'
                                    else 2 if event.damage else 0)
                        item.setData(Qt.ItemDataRole.UserRole, (step_index, facing, category))
                        item.setData(Qt.ItemDataRole.UserRole + 1, event.kind in (
                            'component_damage', 'casualty', 'shocked', 'panicked', 'cqc_hit', 'cqc_miss'))
                    if col in (2, 3, 4):
                        item.setToolTip(text)
                    self.timeline.setItem(row, col, item)
                if weapon and event.source is not None:
                    records = mounts[event.source].get((weapon, ammo), ())
                    for col, (kind, record) in enumerate(zip(('weapon', 'ammo'), records), 2):
                        if record is not None:
                            item = self.timeline.item(row, col)
                            item.setData(Qt.ItemDataRole.UserRole, record['Id'])
                            if hud_icon := record.get('HUDIcon'):
                                _, items = icons.setdefault((kind, record['Id'], hud_icon), (record, []))
                                items.append(item)
                row += 1
        for (kind, _, _), (record, items) in icons.items():
            self._timeline_artwork.request(kind, record,
                lambda icon, cells=items: self._apply_timeline_icon(cells, icon), size=_TIMELINE_ICON_SIZE)
        self._filter_timeline()
        self.timeline.scrollToTop()
        text, references = single_evidence(result, use_cqc=use_cqc)
        row_steps = {row: step for step, rows in self._step_rows.items() for row in rows}
        markers = {}
        for label, row in references:
            markers.setdefault(row_steps[row], label)
        initial_buildings = tuple(u.building.health if u.building else None for u in units)
        self.single_plot.set_data([tuple(u.health for u in units), *(step.health for step in result.steps)],
                                 [initial_buildings, *(tuple(h if initial is not None else None for h, initial in
                                                            zip(step.building_health, initial_buildings)) for step in result.steps)],
                                 markers, times=[0, *(step.time for step in result.steps)],
                                 step_indices=range(-1, len(result.steps)))
        self.single_tabs.setTabEnabled(1, True)
        self.single_evidence.setText(text)
        self.single_links.clear()
        self.single_links.addItem(tr('跳到关键事件…'))
        for label, row in references:
            self.single_links.addItem(label, row)
        self.single_links.setEnabled(bool(references))
        self.single_evidence_links.setText('<br>'.join(
            f'<a href="{row}">{escape(label)}</a>' for label, row in references))
        self.single_evidence_links.setVisible(bool(references))
        self.single_tabs.setTabEnabled(2, True)
        self.single_tabs.setCurrentIndex(2)
        self._latest_reports['single'] = report
        self.scene.set_report(report)
        self.scene_button.setEnabled(self._batch_cancel is None)
        self.single_tabs.setTabEnabled(3, True)
        if not comparing and self.left.unit_id is not None and self.right.unit_id is not None:
            self._report_inputs['single'] = self._input_signature('single')
        self._refresh_report_stamp()
        self.play_timeline.setEnabled(bool(result.steps))
        self.next_frame.setEnabled(bool(result.steps))
        self._summary_fade.start()
        return result


class BattlePage(_BattleView, BasePage):
    matrix_requested = Signal()

    def __init__(self, dm, parent=None):
        super().__init__(dm, parent)
        self.matrix_button.clicked.connect(self._open_matrix)

    def _open_matrix(self):
        self._stop_playback()
        self.matrix_requested.emit()

    def guide_active(self):
        return self._tour_overlay is not None

    def dispose(self):
        self._finish_guide()
        self._stop_playback()
        self._stop_batch_on_close()
        self._batch_timer.stop()


class BattleDialog(_BattleView, QDialog):
    def __init__(self, dm, parent=None):
        super().__init__(dm, parent)
        self.matrix_button.hide()
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.WindowTitleHint
                            | Qt.WindowType.WindowSystemMenuHint | Qt.WindowType.WindowMinMaxButtonsHint
                            | Qt.WindowType.WindowCloseButtonHint)
        self.setWindowModality(Qt.WindowModality.NonModal)
        self.finished.connect(self._finish_guide)
        self.finished.connect(self._stop_batch_on_close)
