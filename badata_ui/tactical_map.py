"""Standalone deployment planner for registered maps from the local installation."""
from math import hypot, isfinite
from pathlib import Path

from PySide6.QtCore import QIODevice, QSaveFile, QSignalBlocker, Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QButtonGroup, QCheckBox, QComboBox, QFileDialog, QFormLayout, QInputDialog, QLabel,
    QLineEdit, QListWidget, QMessageBox, QPushButton, QScrollArea, QSplitter, QStackedWidget, QVBoxLayout, QWidget,
)

from badata.i18n import badata_copy_tactical as copy_map
from badata.replay.replay_terrain import TERRAIN_LAYOUTS
from badata.replay.tactical_plan import MAX_MARKS, MAX_VERTICES, RANGE_FIELDS, encode_plan, read_plan
from badata.replay.replay_shell_flights import _terrain_height
from .chart_toolbar import chart_tool_row
from .common.static_copy import combo_captions, refresh_static, static_text
from .common.tasks import TaskSlot
from .record_artwork import RecordArtwork
from .replay_battle_strip import _t
from .replay_tactics import _Profile, _profile, line_report
from .tactical_canvas import MAP_POOL, MapCanvas, MapJob, registered_layers
from .tactical_3d import SceneLayers, SceneProgress, SceneryJob, TerrainJob, ground_lines


_TOOLS = (
    ('measure', '测距与通视', 'Measure & sight'), ('path', '路径', 'Route'),
    ('unit', '部署单位', 'Deploy unit'), ('arrow', '箭头', 'Arrow'),
    ('area', '区域', 'Area'), ('text', '文字', 'Text'))
_COLORS = {'blue': '#62d7ff', 'red': '#ff8578'}


def _label(text='', role=None):
    label = QLabel(text)
    label.setTextFormat(Qt.PlainText)
    label.setWordWrap(True)
    if role:
        label.setProperty('orbit', role)
    return label


def _length(points):
    return sum(hypot(xx - x, zz - z) for (x, z), (xx, zz) in zip(points, points[1:]))


def _combo():
    box = QComboBox()
    box.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
    box.setMinimumContentsLength(10)
    return box


def _ranges(dm, effective, options):
    labels = (_t('地面', 'Ground'), _t('低空', 'Low'), _t('高空', 'High'))
    for pair in dm.get_unit_weapons_and_ammo_all(effective['Id'], options):
        ammo, weapon = pair['ammo'], pair['weapon']
        if not ammo or pair['blacklisted']:
            continue
        for field, target in zip(RANGE_FIELDS, labels):
            value = ammo.get(field)
            if type(value) in (int, float) and isfinite(value) and 0 < value <= 100000:
                name = f"{dm.get_name('Weapons', weapon['Id'])} / {dm.get_name('Ammunitions', ammo['Id'])}"
                yield (weapon['Id'], ammo['Id'], field, value), f'{target} {value:g} m · {name}'


def _source(dm, unit):
    source = (dm.battle_rules.fa_version or Path(dm.mod_dir).name) if dm.mod_dir else 'stock'
    return f"{source} / {unit['Id']} / {unit.get('HUDName') or unit.get('Name') or ''}"


def _groups(dm, uid):
    for mod in dm.get_unit_modifications(uid):
        options = dm.get_modification_options(mod['Id'])
        if options:
            yield mod.get('Name') or mod.get('UIName') or str(mod['Id']), options


class _Loadout(QWidget):
    def __init__(self, dm):
        super().__init__()
        self.dm = dm
        self.options = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.query = QLineEdit(clearButtonEnabled=True)
        self.query.setPlaceholderText(_t('筛选单位名称 / ID', 'Filter unit name / ID'))
        layout.addWidget(self.query)
        self.units, self.ring = _combo(), _combo()
        layout.addWidget(self.units)
        self.artwork = RecordArtwork((160, 72))
        layout.addWidget(self.artwork)
        self.form = QFormLayout()
        self.form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        layout.addLayout(self.form)
        layout.addWidget(static_text(_label(role='meta'), ('射程圈', 'Range ring')))
        layout.addWidget(self.ring)
        self.info = _label()
        layout.addWidget(self.info)
        self.query.textChanged.connect(self._filter)
        self.units.currentIndexChanged.connect(self._unit)
        self.ring.currentIndexChanged.connect(self._hint)
        self.catalog = sorted((f"{dm.get_name('Units', uid)}  #{uid}", uid)
                              for uid in dm.id_maps.get('Units', {}) if type(uid) is int and uid > 0)
        self._filter()

    def _filter(self):
        needle = self.query.text().casefold().strip()
        with QSignalBlocker(self.units):
            self.units.clear()
            for label, uid in self.catalog:
                if needle in label.casefold():
                    self.units.addItem(label, uid)
        self._unit()

    def _unit(self):
        self.options.clear()
        while self.form.rowCount():
            self.form.removeRow(0)
        uid = self.units.currentData()
        if uid is not None:
            state = self.dm.get_unit_option_state(uid)
            active = {opt['Id'] for opt in (state if state is not None else self.dm.get_default_unit_options(uid))}
            for label, options in _groups(self.dm, uid):
                box = _combo()
                box.addItem(_t('无改装', 'None'))
                for option in options:
                    box.addItem(self.dm.get_name('Options', option['Id']), option['Id'])
                    if option['Id'] in active:
                        box.setCurrentIndex(box.count() - 1)
                box.currentIndexChanged.connect(self._ranges)
                self.options.append(box)
                self.form.addRow(_label(str(label), 'meta'), box)
        self._ranges()

    def selected(self):
        return [self.dm.id_maps['Options'][box.currentData()] for box in self.options if box.currentData() is not None]

    def _ranges(self):
        self.ring.clear()
        uid = self.units.currentData()
        effective = None
        if uid is not None:
            options = self.selected()
            effective = self.dm.get_effective_unit(uid, options)
            for key, title in dict(_ranges(self.dm, effective, options)).items():
                self.ring.addItem(title, list(key))
            self.ring.addItem(_t('只标单位位置', 'Position only'))
        self.artwork.set_record('unit', effective)
        self._hint()

    def _hint(self):
        note = self.ring.currentText()
        if self.ring.count() < 2:
            note = _t('无可用射程', 'No verified range') if note else _t('无匹配单位', 'No matches')
        self.info.setText(note)

    def retranslate_ui(self):
        self.query.setPlaceholderText(_t('筛选单位名称 / ID', 'Filter unit name / ID'))
        for box in self.options:
            combo_captions(box, (('无改装', 'None'),))
        selected = self.ring.currentIndex()
        self._ranges()
        self.ring.setCurrentIndex(selected)

    def deployment(self):
        uid = self.units.currentData()
        if uid is None:
            return None
        options = self.selected()
        return dict(unit=uid, options=[o['Id'] for o in options], ring=self.ring.currentData(),
                    source=_source(self.dm, self.dm.get_effective_unit(uid, options)))


class TacticalMap(QWidget):
    def __init__(self, host):
        super().__init__()
        self.setWindowTitle(_t(*copy_map.TITLE))
        self.dm = host.dm
        self.jobs = TaskSlot(self)
        self.mesh_jobs = TaskSlot(self)
        self.scenery_jobs = TaskSlot(self)
        self.map_errors = ''
        self.view3d = None
        self.want_3d = False
        self.render_error = ''
        self.incomplete = False
        self.registration, self.sight_geometry, self.tiles = None, None, ()
        self.marks, self.draft, self.measure = [], [], []
        self.dirty = False
        self.active_index = 0
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea(widgetResizable=True)
        outer.addWidget(scroll)
        page = QWidget()
        layout = QVBoxLayout(page)
        header, bar = chart_tool_row()
        layout.addWidget(header)
        bar.addWidget(static_text(_label(role='title'), copy_map.TITLE))
        bar.addWidget(static_text(_label(role='meta'), copy_map.MAP))
        self.scenes = _combo()
        self.scenes.setMinimumContentsLength(18)
        self.scenes.setAccessibleName(_t(*copy_map.MAP))
        self.scenes.addItems(sorted(s[0] for s in TERRAIN_LAYOUTS.values()))
        bar.addWidget(self.scenes)
        self.layouts = ()
        self.layout_box = _combo()
        self.layout_box.setMinimumContentsLength(25)
        self.focus_box = _combo()
        self.focus_box.setMinimumContentsLength(14)
        bar.addWidget(static_text(_label(role='meta'), copy_map.SCENARIO))
        bar.addWidget(self.layout_box)
        self.show_zones = static_text(QCheckBox(), copy_map.OBJECTIVES)
        self.show_spawns = static_text(QCheckBox(), copy_map.SPAWNS)
        for toggle in (self.show_zones, self.show_spawns):
            toggle.setChecked(True)
            bar.addWidget(toggle)
            toggle.toggled.connect(lambda _: self._select_layout(self.layout_box.currentIndex()))
        bar.addWidget(self.focus_box)
        self.canvas = MapCanvas()
        self.views = QStackedWidget()
        self.views.addWidget(self.canvas)

        def button(row, title, callback, role=None):
            widget = static_text(QPushButton(autoDefault=False), title)
            if callback:
                widget.clicked.connect(callback)
            if role:
                widget.setProperty('orbit', role)
            row.addWidget(widget)
            return widget

        self.dimension = QButtonGroup(self)
        self.flat = button(bar, ('2D', '2D'), self._show_flat, 'nav')
        self.spatial = button(bar, ('3D', '3D'), self._show_spatial, 'nav')
        for control in (self.flat, self.spatial):
            control.setCheckable(True)
            self.dimension.addButton(control)
        self.flat.setChecked(True)
        self.layer_button = SceneLayers()
        self.layer_button.hide()
        self.layer_button.changed.connect(self._status)
        bar.addWidget(self.layer_button)
        button(bar, ('重新加载', 'Reload'), self._load_map)
        button(bar, ('重置视图', 'Reset view'), self._fit)
        self.load_button = button(bar, ('打开方案…', 'Open plan…'), self._open)
        self.save_button = button(bar, ('保存方案…', 'Save plan…'), self._save, 'primary')
        self.status = _label(role='meta')
        layout.addWidget(self.status)
        self.scene_progress = SceneProgress()
        layout.addWidget(self.scene_progress)
        self.toolbar, modes = chart_tool_row()
        layout.addWidget(self.toolbar)
        self.tool = QButtonGroup(self)
        self.names = {code: _t(zh, en) for code, zh, en in _TOOLS}
        for code, zh, en in _TOOLS:
            action = button(modes, (zh, en), None, 'nav')
            action.setProperty('mode', code)
            action.setCheckable(True)
            self.tool.addButton(action)
            action.setChecked(code == 'measure')
        self.side = QComboBox()
        self.side.setAccessibleName(_t('阵营', 'Side'))
        self.side.addItem(_t('蓝方', 'Blue'), 'blue')
        self.side.addItem(_t('红方', 'Red'), 'red')
        modes.addWidget(self.side)
        self.finish = button(modes, ('完成标绘', 'Finish shape'), self._finish, 'primary')
        self.body = QSplitter(Qt.Horizontal)
        self.body.setChildrenCollapsible(False)
        layout.addWidget(self.body, 1)
        surface = QWidget()
        left = QVBoxLayout(surface)
        left.setContentsMargins(0, 0, 0, 0)
        self.body.addWidget(surface)
        left.addWidget(self.views, 1)
        self.profile = _Profile()
        left.addWidget(self.profile)
        self.note = _label()
        left.addWidget(self.note)
        self.summary = _label(role='mono')
        left.addWidget(self.summary)
        edit_row, edits = chart_tool_row()
        left.addWidget(edit_row)
        self.undo_button = button(edits, ('撤销', 'Undo'), self._undo)
        self.delete_button = button(edits, ('删除选中', 'Delete selected'), self._delete)
        self.clear_button = button(edits, ('清空', 'Clear'), self._clear)
        for keys, action in (('Ctrl+Z', self.undo_button), ('Ctrl+S', self.save_button)):
            action.setToolTip(f'{action.text()} ({keys})')
            shortcut = QShortcut(QKeySequence(keys), self)
            shortcut.setContext(Qt.WidgetWithChildrenShortcut)
            shortcut.setAutoRepeat(False)
            shortcut.activated.connect(lambda target=action: self._shortcut(target))
        self.detail = QScrollArea(widgetResizable=True)
        self.detail.setMinimumSize(242, 146)
        self.body.addWidget(self.detail)
        self.body.setStretchFactor(0, 1)
        self.body.setSizes([850, 320])
        self.panel = QWidget()
        self.panel.setProperty('orbit', 'panel')
        tools = QVBoxLayout(self.panel)
        self.heading = _label(role='heading')
        tools.addWidget(self.heading)
        self.position = _label(role='mono')
        tools.addWidget(self.position)
        self.loadout = _Loadout(self.dm)
        tools.addWidget(self.loadout)
        tools.addWidget(static_text(_label(role='heading'), ('标绘与部署', 'Marks & deployments')))
        self.list = QListWidget()
        self.list.setMinimumHeight(112)
        tools.addWidget(self.list, 1)
        self.selection = _label()
        tools.addWidget(self.selection)
        self.detail.setWidget(self.panel)
        scroll.setWidget(page)
        self.scenes.activated.connect(self._load_map)
        self.layout_box.currentIndexChanged.connect(self._select_layout)
        self.focus_box.activated.connect(self._focus_zone)
        self.canvas.picked.connect(self._pick)
        self.tool.buttonToggled.connect(self._select_tool)
        self.side.currentIndexChanged.connect(self._change)
        self.list.currentRowChanged.connect(self._show_mark)
        self._load_map()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        direction = Qt.Vertical if self.width() < 730 else Qt.Horizontal
        if self.body.orientation() != direction:
            self.body.setOrientation(direction)
            self.body.setSizes([420, 235] if direction == Qt.Vertical else [850, 320])

    def _shortcut(self, button):
        if not isinstance(self.focusWidget(), QLineEdit):
            button.click()

    def retranslate_ui(self):
        self.setWindowTitle(_t(*copy_map.TITLE))
        refresh_static(self)
        self.names = {code: _t(zh, en) for code, zh, en in _TOOLS}
        self.scenes.setAccessibleName(_t(*copy_map.MAP))
        self._set_layouts(self.layouts, self.layout_box.currentIndex())
        self.side.setAccessibleName(_t('阵营', 'Side'))
        combo_captions(self.side, (('蓝方', 'Blue'), ('红方', 'Red')))
        self.save_button.setToolTip(f'{self.save_button.text()} (Ctrl+S)')
        self.undo_button.setToolTip(f'{self.undo_button.text()} (Ctrl+Z)')
        self.loadout.retranslate_ui()
        self.layer_button.retranslate_ui()
        if self.scene_progress.state:
            self.scene_progress.report(*self.scene_progress.state)
        self._update_mode()
        if self.measure:
            self._measure()
        for i, mark in enumerate(self.marks):
            self.list.item(i).setText(self._entry(i, mark))
        if self.list.currentRow() >= 0:
            self._describe_selection(self.marks[self.list.currentRow()])
        self._draw()
        self._status()

    def _select_tool(self, action, checked):
        if checked:
            self._change()
            self.detail.verticalScrollBar().setValue(0)

    def can_close_document(self):
        pending = self.dirty or (bool(self.draft) and self.mode != 'measure')
        return not pending or self._confirm_removal(
            _t('放弃未保存的标绘和部署？', 'Discard unsaved marks and deployments?'),
            _t('放弃更改', 'Discard changes'))

    def _confirm_removal(self, question, action):
        dialog = QMessageBox(QMessageBox.Question, self.windowTitle(), question, parent=self)
        remove = dialog.addButton(action, QMessageBox.DestructiveRole)
        cancel = dialog.addButton(_t('继续编辑', 'Keep editing'), QMessageBox.RejectRole)
        dialog.setDefaultButton(cancel)
        dialog.setEscapeButton(cancel)
        dialog.exec()
        return dialog.clickedButton() is remove

    def closeEvent(self, event):
        if not self.can_close_document():
            event.ignore()
            return
        self.dispose_document()
        super().closeEvent(event)

    def dispose_document(self):
        self.jobs.dispose()
        self.mesh_jobs.dispose()
        self.scenery_jobs.dispose()
        self._release_view()

    def _load_map(self):
        if not self.can_close_document():
            self.scenes.setCurrentIndex(self.active_index)
            return
        self.active_index = self.scenes.currentIndex()
        self.mesh_jobs.cancel()
        self._release_view()
        self.render_error = ''
        self.incomplete = False
        self.flat.setChecked(True)
        self.spatial.setEnabled(False)
        self.registration, self.sight_geometry, self.tiles = None, None, ()
        self.canvas.set_layers([])
        self._set_layouts(())
        self._replace([], False)
        self._enabled(False)
        self.map_errors = ''
        job = MapJob(self.scenes.currentText(), self.dm.mod_dir if self.dm.battle_rules.fa_version else None)
        self.jobs.submit(job, MAP_POOL, [(job.events.ready, self._ready)])
        self._status()

    def _enabled(self, value):
        self.toolbar.setEnabled(value)
        self.panel.setEnabled(value)
        self.note.setVisible(value)
        self.save_button.setEnabled(value)
        self.load_button.setEnabled(value)

    def _ready(self, registration, layers, tiles, geometry, layouts, errors):
        if self.jobs.finish(self.sender()) is None:
            return
        self.map_errors = errors
        if not registration or registration['scene'] != self.scenes.currentText():
            self._status()
            return
        self.registration, self.tiles, self.sight_geometry = registration, tiles, geometry
        self.canvas.set_layers(layers)
        self._set_layouts(layouts)
        self._enabled(True)
        self.spatial.setEnabled(bool(tiles))
        if self.want_3d and tiles:
            self._show_spatial()
        else:
            self._status()

    def _set_layouts(self, layouts, index=0):
        if not (self.dm.mod_dir and self.dm.battle_rules.fa_version):
            layouts = tuple(layout for layout in layouts if not layout.version)
        self.layouts = layouts
        box = self.layout_box
        box.setAccessibleName(_t(*copy_map.SCENARIO))
        with QSignalBlocker(box):
            box.clear()
            for layout in layouts:
                title = layout.scenario if layout.version else _t('原版多人', 'Stock multiplayer')
                counts = _t(f'{len(layout.zones)} 占领点 · {len(layout.spawns)} 出生点',
                            f'{len(layout.zones)} objectives · {len(layout.spawns)} spawns')
                box.addItem(f'{title} · {counts}')
                box.setItemData(box.count() - 1, box.itemText(box.count() - 1), Qt.ToolTipRole)
            if not layouts:
                box.addItem(_t('暂无可用点位', 'No positions available'))
            if not 0 <= index < len(layouts):
                index = 0
            box.setCurrentIndex(index)
            box.setEnabled(bool(layouts))
        self._select_layout(index)

    def _select_layout(self, index):
        layout = self.layouts[index] if 0 <= index < len(self.layouts) else None
        self.show_zones.setEnabled(bool(layout and layout.zones))
        self.show_spawns.setEnabled(bool(layout and layout.spawns))
        self.canvas.objectives = layout.zones if layout and self.show_zones.isChecked() else ()
        self.canvas.spawns = layout.spawns if layout and self.show_spawns.isChecked() else ()
        self.show_spawns.setToolTip(_t(*copy_map.SPAWN_LEGEND))
        self.zone_projection = None
        hint = _t(*copy_map.SCENARIO_HINT)
        self.show_zones.setToolTip(hint)
        if layout:
            version = f'FA {layout.version} · ' if layout.version else ''
            hint = f'{version}{layout.scenario}\n{hint}'
        self.layout_box.setToolTip(hint)
        focus = self.focus_box
        focus.clear()
        focus.setAccessibleName(_t(*copy_map.LOCATE))
        focus.setToolTip(focus.accessibleName())
        focus.addItem(focus.accessibleName())
        self._focus_points = self.canvas.objectives + self.canvas.spawns
        kinds = {key: _t(*pair) for key, pair in copy_map.SPAWN_TYPES.items()}
        for i, zone in enumerate(self._focus_points):
            if i < len(self.canvas.objectives):
                focus.addItem(zone.name)
            else:
                label = '/'.join(kinds.get(k, str(k)) for k in zone.kinds)
                side = (_t('蓝方', 'Blue'), _t('红方', 'Red'))[zone.side]
                focus.addItem(_t(*copy_map.SPAWN_LABEL).format(
                    side=side, kind=label, number=zone.number))
                focus.setItemData(focus.count() - 1, zone.short, Qt.AccessibleDescriptionRole)
            focus.setItemData(focus.count() - 1, f'X {zone.x:,.1f} m    Z {zone.z:,.1f} m', Qt.ToolTipRole)
        focus.setEnabled(bool(self._focus_points))
        self.canvas.viewport().update()
        self._project()

    def _focus_zone(self, index):
        if not 1 <= index <= len(self._focus_points):
            self.focus_box.setToolTip(self.focus_box.accessibleName())
            return
        zone = self._focus_points[index - 1]
        self.focus_box.setToolTip(f'{self.focus_box.itemText(index)}   X {zone.x:,.1f} m    Z {zone.z:,.1f} m')
        if self.views.currentWidget() is self.canvas:
            self.canvas.focus_zone(zone)
        else:
            height = _terrain_height(self.tiles, zone.x, zone.z)
            if height is None or not self.view3d.focus_position((zone.x, height, zone.z)):
                self.note.setText(_t('此处缺少地形数据，请切换至 2D 定位。',
                                     'Terrain missing here. Locate it in 2D.'))
                return

    def _status(self):
        spatial = self.views.currentWidget() is self.view3d
        self.layer_button.setVisible(spatial)
        self.status.setToolTip('\n'.join(filter(None, (self.map_errors, self.render_error, *self.layer_button.issues))))
        if self.registration is None:
            if self.jobs.current is not None:
                self.status.setText(_t('正在读取本机原版地图与遮挡数据…', 'Loading local stock map and sight data…'))
            else:
                self.status.setText(_t('无法读取地图或地形。请检查游戏安装目录或选择其他地图。',
                                       'Map and terrain unavailable. Check the game installation or choose another map.'))
            return
        info = (_t('原版小地图', 'Stock minimap') if self.registration['image'] else
                _t('无小地图，显示地形瓦片范围（蓝低黄高，含边界外区域）',
                   'Terrain tiles only (blue low, yellow high, includes out-of-bounds areas)'))
        if spatial:
            info = (_t('地形已就绪', 'Terrain ready')
                    if self.scenery_jobs.current is not None else self.layer_button.summary())
            info += _t(' · 标绘投影', ' · projected marks')
            if self.incomplete:
                info += _t(' · 缺少地形高度的区域不显示标绘、占领区和出生点', ' · marks, objectives and spawns omitted at terrain gaps')
        elif not self.tiles:
            info += _t(' · 缺少地形瓦片，3D 不可用', ' · no terrain tiles for 3D')
        elif self.mesh_jobs.current is not None:
            info += _t(' · 正在生成三维地形…', ' · preparing 3D terrain…')
        elif self.render_error:
            info += _t(' · 3D 加载失败，已回到 2D', ' · 3D failed, returned to 2D')
        if not self.sight_geometry or not self.sight_geometry.has_buildings:
            info += _t(' · 建筑遮挡未知', ' · no building data')
        source = self.dm.battle_rules.fa_version
        info += ' · ' + (f'FA {source}' if source else str(Path(self.dm.mod_dir).name) if self.dm.mod_dir
                         else _t('原版单位', 'Stock units'))
        controls = (_t('左拖旋转，右拖平移，滚轮缩放，单击地面取点',
                       'Left drag to rotate, right drag to pan, wheel to zoom, click ground to mark') if spatial
                    else _t('滚轮缩放，左键拖动平移', 'Wheel to zoom, drag to pan'))
        self.status.setText(info + ' · ' + controls)

    def _fit(self):
        if self.views.currentWidget() is self.canvas:
            self.canvas.fit()
        else:
            self.view3d.reset_camera()

    def _release_view(self):
        self.scenery_jobs.cancel()
        self.scene_progress.clear()
        self.layer_button.reset()
        self.layer_button.hide()
        self.views.setCurrentWidget(self.canvas)
        if self.view3d is not None:
            self.view3d.set_vegetation_layer(None)
            self.view3d.set_forest_visibility(())
            self.views.removeWidget(self.view3d)
            self.view3d.deleteLater()
            self.view3d = None

    def _show_flat(self):
        self.want_3d = False
        self.mesh_jobs.cancel()
        if self.scenery_jobs.current is None:
            self.scene_progress.clear()
        else:
            self.scene_progress.hide()
        self.flat.setChecked(True)
        self.views.setCurrentWidget(self.canvas)
        self._status()

    def _show_spatial(self):
        self.want_3d = True
        self.spatial.setChecked(True)
        if self.view3d is not None:
            self.views.setCurrentWidget(self.view3d)
            self.scene_progress.setVisible(self.scenery_jobs.current is not None)
            self._project()
            self._status()
        elif self.mesh_jobs.current is None:
            self.render_error = ''
            self.scene_progress.report('terrain', 0, len(self.tiles))
            self.scene_progress.show()
            job = TerrainJob(self.tiles)
            self.mesh_jobs.submit(job, MAP_POOL, [(job.events.progress, self._scene_progress),
                                                  (job.events.ready, self._mesh_ready)])
            self._status()

    def _scene_progress(self, phase, done, total):
        sender = self.sender()
        if self.mesh_jobs.accepts(sender) or self.scenery_jobs.accepts(sender):
            self.scene_progress.report(phase, done, total)

    def _mesh_ready(self, meshes, error):
        if self.mesh_jobs.finish(self.sender()) is None:
            return
        if not meshes:
            self._render_failed(error)
            return
        try:
            from PySide6.QtQuick import QQuickWindow, QSGRendererInterface
            from .replay_3d import Replay3DView
            api = QSGRendererInterface.GraphicsApi
            if QQuickWindow.graphicsApi() in (api.Software, api.Null, api.OpenVG):
                self._render_failed(_t('当前图形后端不支持三维地形。', 'The current renderer cannot display 3D terrain.'))
                return
            self.render_error = ''
            view = self.view3d = Replay3DView()
            view.setFocusPolicy(Qt.StrongFocus)
            view.sceneGraphError.connect(self._graphics_error, Qt.QueuedConnection)
            self.views.addWidget(view)
            view.set_assets(meshes, {})
            root = view.rootObject()
            root.setProperty('tacticalPick', True)
            root.groundPicked.connect(self._pick)
            root.groundMissed.connect(self._missed)
            view.reset_camera()
            self.layer_button.reset(view)
            job = SceneryJob(self.registration['scene'], meshes, self.tiles)
            self.scenery_jobs.submit(job, MAP_POOL, [(job.events.progress, self._scene_progress),
                                                     (job.events.ready, self._scenery_ready)])
            self._show_spatial()
            self._focus_mark()
        except Exception as exc:
            self._render_failed(str(exc) or type(exc).__name__)

    def _scenery_ready(self, scenery, error):
        if self.scenery_jobs.finish(self.sender()) is None:
            return
        if scenery is None:
            self.layer_button.issues.append(error)
        else:
            try:
                self.layer_button.install(self.registration['scene'], scenery, self.scene_progress.report)
                self._project()
            except (RuntimeError, ValueError, TypeError, OverflowError, MemoryError) as exc:
                self._render_failed(str(exc) or type(exc).__name__)
                return
        self.scene_progress.clear()
        self._status()

    def _graphics_error(self, kind, message):
        if self.sender() is self.view3d and self.view3d is not None:
            self._render_failed(message or str(kind))

    def _render_failed(self, message):
        self.render_error = message
        self._release_view()
        self._show_flat()

    def _missed(self):
        self.note.setText(_t('请点击当前地图范围内的地面。', 'Click the ground within the current map.'))

    def _project(self):
        if self.views.currentWidget() is self.canvas:
            return
        if self.zone_projection is None:
            self.zone_projection = ground_lines(self.tiles, (), -1, objectives=self.canvas.objectives,
                                                spawns=self.canvas.spawns)
        zones, missing = self.zone_projection
        lines, incomplete = ground_lines(self.tiles, self.canvas.overlay, self.canvas.selected_index)
        incomplete |= missing
        self.view3d.rootObject().setProperty('tacticalLines', zones + lines)
        if self.incomplete != incomplete:
            self.incomplete = incomplete
            self._status()

    def _focus_mark(self):
        index = self.list.currentRow()
        if index < 0 or self.view3d is None:
            return
        x, z = self.marks[index]['points'][0]
        height = _terrain_height(self.tiles, x, z)
        if height is not None:
            self.view3d.focus_position((x, height, z))

    def _change(self):
        self.measure, self.draft = [], []
        self.profile.hide()
        self._update_mode()
        self._draw()

    def _update_mode(self):
        self.mode = mode = self.tool.checkedButton().property('mode')
        self.heading.setText(_t('部署配装', 'Deployment loadout') if mode == 'unit' else self.names[mode])
        self.loadout.setVisible(mode == 'unit')
        self.side.setVisible(mode != 'measure')
        self.finish.setVisible(mode in ('path', 'area'))
        if mode == 'measure':
            note = _t('依次点击起点与终点。通视估算按两端离地 1.5 m、初始建筑计算，未计烟幕。',
                      'Pick two points. Sight uses +1.5 m at both ends, initial buildings and no smoke.')
        elif mode == 'unit':
            note = _t('选择配装和弹药后点击部署。资料射程未计遮挡和库存。',
                      'Choose a loadout and round, then click to deploy. Catalog range ignores cover and stock.')
        elif mode in ('path', 'area'):
            note = _t('依次取点，然后点击完成标绘。', 'Pick vertices in order, then finish the shape.')
        else:
            note = _t('点击地图取点。', 'Click the map to mark a point.')
        self.instruction = note
        self.note.setText(note)

    def _pick(self, x, z):
        if not self.registration:
            return
        if not self.canvas.contains(x, z):
            self._missed()
            return
        mode = self.mode
        if mode != 'measure' and len(self.marks) >= MAX_MARKS:
            self.note.setText(_t('标绘数量已达上限。', 'Mark limit reached.'))
            return
        if len(self.draft) == MAX_VERTICES:
            self.note.setText(_t('顶点已达上限，请完成标绘。', 'Vertex limit reached. Finish this shape.'))
            return
        if mode == 'text':
            label, ok = QInputDialog.getText(self, self.windowTitle(), _t('标注文字', 'Annotation'))
            if ok and label.strip() and label.strip().isprintable():
                self._add([[x, z]], label=label.strip()[:80])
            return
        if mode == 'unit':
            payload = self.loadout.deployment()
            if payload:
                self._add([[x, z]], **payload)
            return
        self.profile.hide()
        self.measure.clear()
        self.draft.append([x, z])
        self.note.setText(self.instruction)
        if len(self.draft) == 2:
            if mode == 'measure':
                self.measure, self.draft = self.draft, []
                self._measure()
            elif mode == 'arrow':
                self._add(self.draft)
                return
        self._draw()

    def _measure(self):
        (x, z), (xx, zz) = self.measure
        distance = hypot(xx - x, zz - z)
        heights = _profile(self.sight_geometry, self.tiles, (x, 0, z), (xx, 0, zz))
        note = f'{distance:,.1f} m'
        if None not in heights and distance > 0:
            self.profile.values = heights
            self.profile.show()
            self.profile.update()
            a, b = (x, heights[0] + 1.5, z), (xx, heights[-1] + 1.5, zz)
            note += f' · Δh {b[1]-a[1]:+.1f} m · ' + line_report(self.sight_geometry, self.tiles, a, b, 0)
            note += _t(' · 离地 1.5 m，初始建筑，无烟幕', ' · +1.5 m, initial buildings, no smoke')
        else:
            note += _t(' · 同点或剖面不完整，通视未知', ' · Same point or terrain gap, sight unknown')
        self.note.setText(note)

    def _finish(self):
        if len(self.draft) < (3 if self.mode == 'area' else 2):
            self.note.setText(_t('路径至少两点，区域至少三点。', 'A route needs two points, an area three.'))
            return
        self._add(self.draft)

    def _add(self, points, **data):
        mark = dict(kind=self.mode, points=points, side=self.side.currentData(), **data)
        self._replace(self.marks + [mark], True)
        self.list.setCurrentRow(len(self.marks) - 1)

    def _undo(self):
        if self.draft:
            self.draft.pop()
            self.note.setText(self.instruction)
            self._draw()
        elif self.measure:
            self._change()
        elif self.marks:
            self._replace(self.marks[:-1], True)

    def _delete(self):
        index = self.list.currentRow()
        if index >= 0:
            self._replace(self.marks[:index] + self.marks[index+1:], True)

    def _clear(self):
        if not self.marks or self._confirm_removal(
                _t('清空全部标绘和部署？', 'Clear all marks and deployments?'),
                _t('全部清空', 'Clear all')):
            self._replace([], self.dirty or bool(self.marks))

    def _describe(self, mark):
        if mark['kind'] == 'unit':
            options = [self.dm.id_maps['Options'][uid] for uid in mark['options']]
            unit = self.dm.get_effective_unit(mark['unit'], options)
            name = unit.get('HUDName') or unit.get('Name') or str(unit['Id'])
            return f"{name} · {mark['ring'][3]:g} m" if mark['ring'] else str(name)
        if mark['kind'] == 'path':
            return f"{self.names['path']} · {_length(mark['points']):.1f} m"
        return mark.get('label') or self.names[mark['kind']]

    def _replace(self, marks, dirty):
        self.marks, self.dirty = marks, dirty
        with QSignalBlocker(self.list):
            self.list.clear()
            for i, mark in enumerate(marks):
                self.list.addItem(self._entry(i, mark))
        self.canvas.selected_index = -1
        self.selection.clear()
        self.selection.hide()
        self._change()

    def _entry(self, index, mark):
        team = self.side.itemText(self.side.findData(mark['side']))
        return f"{index + 1} · {team} · {self._describe(mark)}"

    def _show_mark(self, index):
        self.delete_button.setEnabled(index >= 0)
        self.canvas.selected_index = index
        self.canvas.viewport().update()
        self._project()
        self.selection.setVisible(index >= 0)
        if index < 0:
            return
        mark = self.marks[index]
        x, z = mark['points'][0]
        self.canvas.centerOn(x, -z)
        self._focus_mark()
        self._describe_selection(mark)
        self.detail.ensureWidgetVisible(self.selection)

    def _describe_selection(self, mark):
        x, z = mark['points'][0]
        note = f'X {x:.1f}   Z {z:.1f} · {self._describe(mark)}'
        if mark['kind'] == 'unit':
            options = [self.dm.id_maps['Options'][uid] for uid in mark['options']]
            unit = self.dm.get_effective_unit(mark['unit'], options)
            if options:
                note += ' · ' + ' / '.join(str(self.dm.get_name('Options', o['Id'])) for o in options)
            if mark['ring']:
                note += ' · ' + dict(_ranges(self.dm, unit, options))[tuple(mark['ring'])]
        self.selection.setText(note)

    def _summary(self):
        routes = sum(_length(m['points']) for m in self.marks if m['kind'] == 'path')
        info = [f"{_t('标记', 'Marks')} {len(self.marks)} / {MAX_MARKS}",
                f"{_t('已绘路径累计', 'Total route length')} {routes:,.1f} m"]
        if self.dirty:
            info.append(_t('未保存', 'Unsaved'))
        self.summary.setText('  ·  '.join(info))
        points = self.draft or self.measure
        if points:
            x, z = points[-1]
            detail = f"{_t('取点', 'Points')} {len(points)}"
            if self.mode in ('measure', 'path') and len(points) > 1:
                detail += f"  ·  {_length(points):.1f} m"
            detail += f"\n{_t('末点', 'Last')}  X {x:,.1f} m  Z {z:,.1f} m"
            self.position.setText(detail)
        self.position.setVisible(bool(points))
        self.undo_button.setEnabled(bool(self.marks or points))
        self.clear_button.setEnabled(bool(self.marks or points))
        self.delete_button.setEnabled(self.list.currentRow() >= 0)
        self.finish.setEnabled(len(self.draft) >= (3 if self.mode == 'area' else 2))

    def _draw(self):
        self._summary()
        items = []
        for i, mark in enumerate(self.marks, 1):
            ring = mark.get('ring')
            title = f'{i} · {self._describe(mark)}' if mark['kind'] in ('text', 'unit') else str(i)
            items.append((mark['kind'], mark['points'], _COLORS[mark['side']], title, ring[3] if ring else None))
        if self.draft or self.measure:
            items.append(('path', self.draft or self.measure, '#ffd273', '', None))
        self.canvas.overlay = items
        self.canvas.viewport().update()
        self._project()

    def _validate(self, marks):
        for mark in marks:
            if not all(self.canvas.contains(*p) for p in mark['points']):
                raise ValueError('Missing map layer')
            if mark['kind'] != 'unit':
                continue
            uid = mark['unit']
            if uid not in self.dm.id_maps.get('Units', {}):
                raise ValueError('Unit unavailable')
            selected = set(mark['options'])
            options = [o for _, group in _groups(self.dm, uid) for o in group if o['Id'] in selected]
            if [o['Id'] for o in options] != mark['options'] or any(
                    sum(o['Id'] in selected for o in group) > 1 for _, group in _groups(self.dm, uid)):
                raise ValueError('Invalid options')
            unit = self.dm.get_effective_unit(uid, options)
            if (_source(self.dm, unit) != mark['source'] or
                    (mark['ring'] and tuple(mark['ring']) not in dict(_ranges(self.dm, unit, options)))):
                raise ValueError('Source or range mismatch')

    def _read_plan(self, path):
        try:
            return read_plan(path, self.registration)
        except ValueError:
            if not self.registration['image'] or not self.tiles:
                raise
            # Plans made on terrain tiles must match this scene's actual tile
            # digest. Keep X/Z metres and validate against the minimap as well.
            _, terrain = registered_layers(self.registration['scene'], None, self.tiles)
            marks = read_plan(path, terrain)
            encode_plan(self.registration, marks)
            return marks

    def _plan_error(self, message, error):
        dialog = QMessageBox(QMessageBox.Warning, self.windowTitle(), message, parent=self)
        dialog.setDetailedText(str(error))
        dialog.exec()

    def _open(self):
        path, _ = QFileDialog.getOpenFileName(self, _t('打开方案', 'Open plan'), '', 'BAData (*.json)')
        if not path:
            return
        try:
            marks = self._read_plan(Path(path))
            self._validate(marks)
        except (OSError, ValueError, OverflowError, RecursionError, KeyError) as exc:
            self._plan_error(_t('无法打开方案。请核对地图、配装和数据源。',
                                'Cannot open plan. Check the map, loadouts and data source.'), exc)
            return
        if self.can_close_document():
            self._replace(marks, False)

    def _save(self):
        if self.draft:
            self.note.setText(_t('请先完成或撤销取点。', 'Finish or undo the pending points first.'))
            return
        path, _ = QFileDialog.getSaveFileName(self, _t('保存方案', 'Save plan'), self.scenes.currentText() + '.json',
                                              'BAData (*.json)')
        if not path:
            return
        try:
            data = encode_plan(self.registration, self.marks)
            file = QSaveFile(path)
            if not file.open(QIODevice.OpenModeFlag.WriteOnly) or file.write(data) != len(data) or not file.commit():
                raise OSError(file.errorString())
        except (ValueError, OverflowError, OSError) as exc:
            self._plan_error(_t('无法保存方案。请检查方案内容和目标目录的写入权限。',
                                'Cannot save plan. Check the plan and folder permissions.'), exc)
            return
        self.dirty = False
        self._summary()
        self.note.setText(_t('方案已保存 · ', 'Plan saved · ') + Path(path).name)
        self.save_button.setToolTip(f"{self.save_button.text()} (Ctrl+S)\n{_t('上次保存', 'Last saved')} · {path}")


def show_tactical_map(host):
    if host.activate_document('map'):
        return host.document('map')
    page = TacticalMap(host)
    return host.open_document('map', page.windowTitle(), page, 'map')
