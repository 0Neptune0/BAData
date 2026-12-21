"""Prepare the replay renderer's terrain and project plan annotations onto it."""
from itertools import chain
from math import ceil, cos, hypot, sin, tau

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QQuaternion, QVector3D
from PySide6.QtWidgets import QHBoxLayout, QLabel, QMenu, QProgressBar, QPushButton, QWidget

from badata.replay.replay_forest_visibility import forest_footprint
from badata.replay.replay_shell_flights import _terrain_height
from badata.replay.tactical_plan import MAX_VERTICES
from .common.tasks import BackgroundTask
from .replay_battle_strip import _t
from .replay_tactics import _line
from .tactical_canvas import OBJECTIVE_INK, SPAWN_INK


class SceneProgress(QWidget):
    """Show the running stage and observed work counts, independent of elapsed time."""
    stages = (
        ('地形瓦片', 'Terrain tiles'), ('林地视野影响区', 'Forest visibility mask'),
        ('道路、桥梁与水面', 'Roads, bridges and water'), ('树木与灌木', 'Trees and shrubs'),
        ('建筑模型', 'Building models'), ('装配三维场景', 'Assembling the 3D scene'),
    )
    phases = {
        'terrain': (0, None), 'forest': (1, None), 'roads': (2, None),
        'vegetation': (3, None), 'tree_index': (3, ('定位', 'Placement')),
        'tree_meshes': (3, ('生成模型', 'Meshes')), 'tree_instances': (3, ('生成实例', 'Instances')),
        'buildings': (4, None), 'install': (5, ('地表', 'Surfaces')),
        'install_buildings': (5, ('建筑', 'Buildings')),
        'install_layers': (5, ('林地与植被', 'Forest and vegetation')),
    }

    def __init__(self):
        super().__init__()
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.label = QLabel()
        self.bar = QProgressBar()
        self.bar.setObjectName('SceneProgress')
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(12)
        self.label.setBuddy(self.bar)
        layout.addWidget(self.label)
        layout.addWidget(self.bar, 1)
        self.clear()

    def clear(self):
        self.hide()
        self.bar.setRange(0, 1)
        self.bar.reset()
        self.label.clear()
        self.bar.setAccessibleName('')
        self.state = None

    def report(self, phase, done=0, total=0):
        self.state = phase, done, total
        stage, detail = self.phases[phase]
        text = f'3D  ·  {stage + 1}/{len(self.stages)}  ·  {_t(*self.stages[stage])}'
        if detail:
            text += '  ·  ' + _t(*detail)
        if phase == 'buildings' and total:
            text += '  ·  ' + _t('批次', 'Batches')
        if total:
            text += f'  {done:,} / {total:,}'
        else:
            text += '…'
        self.label.setText(text)
        self.layout().activate()
        self.bar.setAccessibleName(text)
        # Qt's busy indicator is used only for stages without a known item count.
        self.bar.setRange(0, total)
        if total:
            self.bar.setValue(done)
        if stage == len(self.stages) - 1:
            # Installation runs on the GUI thread. Paint before uploading each group.
            self.repaint()


class _MeshEvents(QObject):
    progress = Signal(str, int, int)
    ready = Signal(object, str)


class TerrainJob(BackgroundTask):
    def __init__(self, tiles):
        super().__init__(_MeshEvents())
        self.tiles = tiles

    def run(self):
        meshes = []
        error = ''
        try:
            from .replay_geometry import terrain_mesh
            for tile in self.tiles:
                if self.cancel.is_set():
                    return
                # Replay3DView maps picks back from its common Unity scene origin.
                meshes.append(terrain_mesh(tile, center_x=4500, center_z=4500))
                self.events.progress.emit('terrain', len(meshes), len(self.tiles))
        except Exception as exc:
            meshes.clear()
            error = str(exc) or type(exc).__name__
        if not self.cancel.is_set():
            self.events.ready.emit(tuple(meshes), error)


class SceneryJob(BackgroundTask):
    """The base terrain remains interactive while optional stock assets load."""
    def __init__(self, scene, ground, tiles):
        super().__init__(_MeshEvents())
        self.scene, self.ground, self.tiles = scene, ground, tiles

    def run(self):
        if self.cancel.is_set():
            return
        scenery, error = None, ''
        try:
            from badata.replay.replay_building_mesh import building_preview_read
            from .replay_dialog import read_static_scene
            with building_preview_read():
                scenery = read_static_scene(self.scene, self.ground, self.tiles, cancelled=self.cancel.is_set,
                                            progress=self.events.progress.emit)
        except Exception as exc:
            error = str(exc) or type(exc).__name__
        if not self.cancel.is_set():
            self.events.ready.emit(scenery, error)


_LAYER_ERRORS = (RuntimeError, ValueError, TypeError, OverflowError, MemoryError, OSError, ImportError)


class SceneLayers(QPushButton):
    changed = Signal()

    def __init__(self):
        super().__init__(autoDefault=False)
        self.setMenu(QMenu(self))
        self.water, self.trees, self.forest, self.elevation, self.camera = [
            self.menu().addAction('') for _ in range(5)]
        for action in self.menu().actions():
            action.setCheckable(True)
            action.triggered.connect(self._toggle)
        self.reset()

    def reset(self, view=None):
        self.view = view
        self.issues = []
        self.roads = self.bridges = self.buildings = self.local_trees = False
        self.forest_mask = None
        for action in (self.water, self.trees, self.forest):
            action.setEnabled(False)
            action.setChecked(False)
        self.elevation.setChecked(False)
        self.camera.setChecked(True)
        self.retranslate_ui()

    def retranslate_ui(self):
        self.setText(_t('三维图层', '3D layers'))
        self.water.setText(_t('静态水面', 'Static water'))
        self.trees.setText(_t('局部植被样本', 'Local vegetation sample') if self.local_trees else
                           _t('漫游植被', 'Roaming vegetation'))
        self.forest.setText(_t('林地视野影响区', 'Forest visibility mask'))
        self.elevation.setText(_t('高程着色', 'Elevation tint'))
        self.camera.setText(_t('镜头方位与缩放', 'Camera heading and zoom'))

    def install(self, scene, scenery, progress):
        progress('install', 0, 3)
        self.issues.extend(scenery.warnings)
        surfaces = {row[3] for row in scenery.terrain if len(row) > 3}
        try:
            self.view.set_assets(scenery.terrain, {})
        except _LAYER_ERRORS as exc:
            self.issues.append(str(exc))
            surfaces.clear()
            self.view.set_assets(tuple(row for row in scenery.terrain if len(row) == 3), {})
        self.roads = bool(surfaces & {'road', 'roadDecals'})
        self.bridges = 'bridge' in surfaces
        self.buildings = 'buildingPreview' in surfaces
        progress('install_buildings', 1, 3)
        groups = scenery.instance_groups
        construction = scenery.construction[0]
        intact = scenery.intact_buildings[1] if scenery.intact_buildings else ()
        instances = chain(*groups[:2], (construction[1:],) if construction is not None else (),
                          *groups[2:], intact)
        try:
            self.view.set_static_instances(
                ((mesh, QVector3D(*position), QQuaternion(*rotation), QVector3D(*scale))
                 for mesh, position, rotation, scale in instances),
                panel_meshes=tuple(mesh for mesh, *_ in groups[1]))
            self.buildings |= bool(any(groups) or intact or construction is not None)
        except _LAYER_ERRORS as exc:
            self.issues.append(str(exc))
            self.view.set_static_instances(())
        progress('install_layers', 2, 3)
        self.forest_mask = scenery.forest_visibility
        self.footprint = forest_footprint(scene)
        self.local_trees = scenery.vegetation_layer is None and 'vegetationPreview' in surfaces
        self.retranslate_ui()
        self._enable(self.water, 'nominalWater' in surfaces)
        self._enable(self.forest, bool(self.forest_mask))
        if scenery.vegetation_layer is not None:
            try:
                self.view.set_vegetation_layer(scenery.vegetation_layer)
            except _LAYER_ERRORS as exc:
                self.issues.append(str(exc))
            else:
                self._enable(self.trees, True)
        elif self.local_trees:
            self._enable(self.trees, True)

    def _enable(self, action, enabled):
        action.setEnabled(enabled)
        if enabled:
            self._apply(action, True)

    def _toggle(self, checked):
        if self.view is not None:
            self._apply(self.sender(), checked)
            self.changed.emit()

    def _apply(self, action, checked):
        try:
            root = self.view.rootObject()
            if action is self.trees:
                if self.local_trees:
                    root.setProperty('showVegetationPreview', checked)
                else:
                    checked = self.view.set_vegetation_enabled(checked)
            elif action is self.forest:
                self.view.set_forest_visibility(self.forest_mask if checked else (), footprint=self.footprint)
            elif action is self.water:
                root.setProperty('showNominalWater', checked)
            elif action is self.elevation:
                root.setProperty('tacticalHeight', checked)
            elif action is self.camera:
                root.setProperty('showCameraOverlay', checked)
        except _LAYER_ERRORS as exc:
            self.issues.append(str(exc))
            if action is self.trees and not self.local_trees:
                self.view.set_vegetation_enabled(False)
            checked = False
            action.setEnabled(False)
        action.setChecked(checked)

    def summary(self):
        parts = [_t('道路', 'Roads') if self.roads else _t('无道路网格', 'No road mesh')]
        if self.bridges:
            parts.append(_t('桥梁', 'Bridges'))
        parts.append(_t('初始建筑', 'Intact buildings') if self.buildings else _t('无建筑模型', 'No building models'))
        if not self.trees.isEnabled():
            parts.append(_t('无植被模型', 'No vegetation models'))
        elif self.trees.isChecked():
            parts.append(self.trees.text())
        else:
            parts.append(self.trees.text() + _t('已关闭', ' off'))
        if not self.forest.isEnabled():
            parts.append(_t('林地视野影响区不可用', 'Forest visibility mask unavailable'))
        if self.issues:
            parts.append(_t('部分资源不可用，悬停查看详情', 'Some assets unavailable, hover for details'))
        return ' · '.join(parts)


def _sample(points, closed):
    # Keep long imported routes bounded while retaining every recorded vertex.
    per_edge = min(32, max(1, MAX_VERTICES // len(points)))
    yield points[0]
    for (x, z), (xx, zz) in zip(points, points[1:] + (points[:1] if closed else [])):
        steps = min(per_edge, max(1, ceil(hypot(xx - x, zz - z) / 60)))
        for i in range(1, steps):
            yield x + (xx - x) * i / steps, z + (zz - z) * i / steps
        yield xx, zz


def ground_lines(tiles, overlay, selected, *, objectives=(), spawns=()):
    """Retain gaps in the heightfield, including on rings beyond the map."""
    lines = []
    incomplete = False

    def project(samples, color, label='', *, area=False, arrow=False, spawn=False):
        nonlocal incomplete
        run = []
        gap = False
        for x, z in samples:
            height = _terrain_height(tiles, x, z)
            if height is None:
                incomplete = gap = True
                if len(run) > 1:
                    lines.append(_line(run, color))
                run = []
            else:
                run.append((x, height, z))
        if run:
            lines.append(_line(run, color, label, fill=area and not gap, arrow=arrow))
            if spawn:
                lines[-1]['spawn'] = True

    for zone in objectives:
        project(_sample(list(zone.ring), True), OBJECTIVE_INK, area=True)
        project([(zone.x, zone.z)], OBJECTIVE_INK, zone.short)
    for spawn in spawns:
        project([(spawn.x, spawn.z)], SPAWN_INK[spawn.side], spawn.short, spawn=True)
    for i, (kind, points, color, label, radius) in enumerate(overlay):
        if radius:
            x, z = points[0]
            project(((x + radius * cos(tau * k / 96), z + radius * sin(tau * k / 96))
                     for k in range(97)), color)
        if i == selected:
            label = '▸ ' + label
        if not label:
            label = f'#{len(points)}'
        project(_sample(points, kind == 'area'), color, label, area=kind == 'area', arrow=kind == 'arrow')
    return lines, incomplete
