"""3D replay viewport; consumes scene frames without owning a playback clock."""
from base64 import b64encode
from collections import Counter, OrderedDict
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from threading import Event
from dataclasses import dataclass
from math import cos, hypot, isfinite, radians, sin, tan, tau
from os import environ
from pathlib import Path
from struct import pack
from tempfile import TemporaryDirectory
from time import perf_counter

from PySide6.QtCore import QByteArray, QAbstractListModel, QBuffer, QEvent, QIODevice, QModelIndex, Qt, QTimer, QUrl, Signal
from PySide6.QtWidgets import QToolTip
from PySide6.QtGui import QQuaternion, QVector2D, QVector3D
from PySide6.QtQuickWidgets import QQuickWidget
from PySide6.QtQuick3D import QQuick3DGeometry, QQuick3DObject

from badata_ui.replay_building_layer import (
    BuildingBatches, BuildingInstances, baked_panel_geometry, box_mesh, building_lod, projected_size,
    relation, silhouette_mesh, union, world_box,
)
from badata_ui.record_artwork import ArtworkIcons, UNIT_ART_FIELDS, unit_artwork_key
from badata_ui.replay_geometry import indexed_geometry
from badata_ui.replay_render_cache import cached_conversion, exact_vectors
from badata_ui.replay_interpolation import VisualUnitPose
from badata.replay.replay_scene import SceneUnit
from badata_ui.replay_vegetation_layer import VegetationLayer
from badata.replay.replay_projectile_tracks import PROJECTILE_TRAIL_MS
from badata.replay.replay_reader import ReplayError
from badata.replay.replay_infantry_mesh import SHARED_INFANTRY_KEY
from badata.replay.replay_unit_identity import creation_unit_id
from badata_ui.replay_sides import _creation_owner
from badata.replay.replay_unit_mesh import UnitMesh, _FLOAT32_MAX
from badata.battle.trajectory_preview import DIRECT, PROFILE_APEX_RATIOS, height_at_distance, profile_preview
from badata.i18n.i18n import get_language, tr


def _viewport_labels(language):
    return {
        'destructionPending': tr('摧毁待确认'),
        'wreckUnknown': tr('已毁 · 残骸未知'),
        'blue': tr('蓝方'),
        'red': tr('红方'),
        'unknown': tr('未知'),
        'selected': tr('选中'),
        'following': tr('跟随'),
    }


def _scene_position(position):
    x, y, z = position
    coordinates = x - 4500, y, 4500 - z
    return coordinates if all(abs(v) <= _FLOAT32_MAX for v in coordinates) else None


def _projectile_geometry(parent):
    # Shared faceted marker with a unit radius. QML sizes it for the view.
    vertices = ((1, 0, 0), (0, 1, 0), (-1, 0, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1))
    indices = (0, 1, 4, 1, 2, 4, 2, 3, 4, 3, 0, 4, 1, 0, 5, 2, 1, 5, 3, 2, 5, 0, 3, 5)
    return indexed_geometry(b''.join(pack('<6f', *point, *point) for point in vertices), pack('<24I', *indices),
                            ((-1, -1, -1), (1, 1, 1)), parent)


def _aoe_ring_geometry(parent):
    vertices, indices = [], []
    sides = 48
    for i in range(sides):
        angle = i * tau / sides
        x, z = cos(angle), sin(angle)
        vertices.extend((pack('<6f', x * r, 0, z * r, 0, 1, 0) for r in (0.88, 1.0)))
        a, b = 2 * i, 2 * ((i + 1) % sides)
        indices.extend((a, b, a + 1, b, b + 1, a + 1))
    return indexed_geometry(b''.join(vertices), pack(f'<{len(indices)}I', *indices),
                            ((-1, 0, -1), (1, 0, 1)), parent)


@dataclass(frozen=True)
class UnitSubmission:
    """Current frame's submitted model rows, not visibility or per-unit inference."""

    located: int = 0
    submitted: int = 0
    reasons: tuple[tuple[str, int], ...] = ()

    @property
    def unsubmitted(self):
        return self.located - self.submitted


class _UnitModels(QAbstractListModel):
    Mesh = Qt.ItemDataRole.UserRole + 1
    Position = Mesh + 1
    Rotation = Mesh + 2
    Scale = Mesh + 3
    Side = Mesh + 4
    NetId = Mesh + 5
    BuildingVisible = Mesh + 6
    BuildingDrawMesh = Mesh + 7
    BuildingInstanced = Mesh + 8
    BuildingTint = Mesh + 9

    def __init__(self, parent):
        super().__init__(parent)
        self._rows = []
        self.building_overrides = {}
        self.building_tints = {}

    def roleNames(self):
        return {self.Mesh: b'unitMesh', self.Position: b'unitPosition', self.Rotation: b'unitRotation',
                self.Scale: b'unitScale', self.Side: b'unitSide', self.NetId: b'unitNetId',
                self.BuildingVisible: b'buildingVisible', self.BuildingDrawMesh: b'buildingDrawMesh',
                self.BuildingInstanced: b'buildingInstanced', self.BuildingTint: b'buildingTint'}

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self._rows)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if index.isValid():
            key, pose = self._rows[index.row()]
            if self.BuildingVisible <= role <= self.BuildingInstanced:
                return self.building_overrides.get(key, (True, None, False))[role - self.BuildingVisible]
            if role == self.BuildingTint:
                return self.building_tints.get(key, '')
            if role == self.NetId:
                return key if isinstance(key, str) else None
            if role in (self.Mesh, self.Position, self.Rotation, self.Scale):
                return pose[role - self.Mesh]
            if role == self.Side:
                return pose[4] if len(pose) == 5 else ''
        return None

    def reconcile(self, frame):
        pending = dict(frame)
        first = last = -1
        roles = []

        def flush_changes():
            nonlocal roles
            if roles:
                self.dataChanged.emit(self.index(first, 0), self.index(last, 0), roles)
                roles = []

        row = len(self._rows)
        while row:
            row -= 1
            key, previous = self._rows[row]
            if key not in pending:
                # Publish existing ranges before a removal can shift their indexes.
                flush_changes()
                end = row
                while row and self._rows[row - 1][0] not in pending:
                    row -= 1
                self.beginRemoveRows(QModelIndex(), row, end)
                del self._rows[row:end + 1]
                self.endRemoveRows()
                continue
            current = pending.pop(key)
            if previous == current:
                if roles:
                    flush_changes()
                continue
            changed = [self.Mesh + i for i, (old, new) in enumerate(zip(previous, current)) if old != new]
            if changed != roles:
                flush_changes()
                if changed:
                    last = row
                    roles = changed
            if changed:
                self._rows[row] = key, current
                first = row
        flush_changes()
        if pending:
            start = len(self._rows)
            self.beginInsertRows(QModelIndex(), start, start + len(pending) - 1)
            self._rows.extend(pending.items())
            self.endInsertRows()


class _UnitThumbnails(_UnitModels):
    Anchor, AnchorSide = _UnitModels.Mesh, _UnitModels.Position
    FixedWing = _UnitModels.Side
    Caption, Direction, NetId = FixedWing + 1, FixedWing + 2, FixedWing + 3

    def roleNames(self):
        return {self.NetId: b'unitNetId', self.Anchor: b'unitPosition', self.AnchorSide: b'unitSide',
                self.Rotation: b'garrisonSlot', self.Scale: b'garrisonCount', self.FixedWing: b'fixedWing',
                self.Caption: b'unitCaption', self.Direction: b'travelDirection'}

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if index.isValid() and role == self.NetId:
            return self._rows[index.row()][0]
        if index.isValid() and role in (self.FixedWing, self.Caption, self.Direction):
            value = self._rows[index.row()][1][role - self.Anchor]
            return list(value) if role == self.Caption else value
        return super().data(index, role)


class _ProjectileModels(_UnitModels):
    def roleNames(self):
        return {self.Mesh: b'projectileMesh', self.Position: b'projectilePosition',
                self.Rotation: b'projectileRotation', self.Scale: b'projectileShape'}


class _SmokeModels(_UnitModels):
    def roleNames(self):
        return {self.Mesh: b'smokePosition', self.Position: b'smokeRadius', self.Rotation: b'smokeStrength'}


class _TerminalAoEModels(_UnitModels):
    def roleNames(self):
        return {self.Mesh: b'aoePosition', self.Position: b'aoeRadius',
                self.Rotation: b'aoeOpacity', self.Scale: b'aoeKind'}


class _ProjectileTrailModels(_UnitModels):
    Position, Rotation, Length, Strength = range(_UnitModels.Mesh, _UnitModels.Mesh + 4)

    def roleNames(self):
        return {self.Position: b'trailPosition', self.Rotation: b'trailRotation',
                self.Length: b'trailLength', self.Strength: b'trailStrength'}

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if index.isValid() and self.Position <= role <= self.Strength:
            return self._rows[index.row()][1][role - self.Position]
        return None


# Reuse the game's category labels with the chart's normalized display-only profiles.
_SHOT_DISPLAY_PROFILES = {kind: profile_preview(1.0, 0.0, ratio).points
                          for kind, ratio in PROFILE_APEX_RATIOS.items()}


def _line_segment(start, end):
    delta = tuple(b - a for a, b in zip(start, end))
    length = hypot(*delta)
    if not 0 < length <= _FLOAT32_MAX:
        return None
    center = QVector3D(*((a + b) / 2 for a, b in zip(start, end)))
    axis = QVector3D(*(component / length for component in delta))
    rotation = QQuaternion.rotationTo(QVector3D(0, 1, 0), axis)
    return center, rotation, length


def _unit_transform(position, rotation, scale_values, visual_position, visual_rotation):
    position = _scene_position(position)
    if position is None:
        return 'position', None
    length = hypot(*rotation) if rotation is not None else 0
    if not isfinite(length) or length == 0:
        return 'rotation', None
    if scale_values is None or not all(0 < v <= _FLOAT32_MAX for v in scale_values):
        return 'scale', None
    scale = QVector3D(*scale_values)
    if not all(scale.toTuple()):
        return 'scale', None
    if visual_position is not None:
        converted = _scene_position(visual_position)
        visual_length = hypot(*visual_rotation)
        if converted is not None and isfinite(visual_length) and visual_length > 0:
            position, rotation, length = converted, visual_rotation, visual_length
    qx, qy, qz, qw = (v / length for v in rotation)
    return None, (QVector3D(*position), QQuaternion(qw, -qx, -qy, qz), scale)


def _projectile_trail_segments(trail, line_segment=_line_segment):
    # Fade in replay time. Data supplies only adjacent positions within one lifetime.
    for index, (older, newer) in enumerate(zip(trail, trail[1:])):
        start = _scene_position(older.position)
        end = _scene_position(newer.position)
        if start is None or end is None:
            continue
        segment = line_segment(start, end)
        if segment is None:
            continue
        age_ms = (older.age_ms + newer.age_ms) / 2
        strength = max(0.0, min(1.0, 1.0 - age_ms / PROJECTILE_TRAIL_MS))
        if strength:
            yield index, (*segment, strength)


class Replay3DView(QQuickWidget):
    unit_picked = Signal(str)  # Decimal NetId, never a JavaScript number.
    unit_follow_requested = Signal(str)
    camera_released = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.unit_tooltip = None
        self.setResizeMode(QQuickWidget.ResizeMode.SizeRootObjectToView)
        self._label_language = get_language()
        self.setInitialProperties({'viewportLabels': _viewport_labels(self._label_language)})
        self.setSource(QUrl.fromLocalFile(str(Path(__file__).with_name('replay_3d.qml'))))
        if self.rootObject() is None:
            raise RuntimeError('; '.join(error.toString() for error in self.errors()))
        self._clip_trial = None
        self._clip_sources = ()
        self._clip_watch_installed = False
        self._clip_timer = None
        self._clip_instance_cache = {}
        self._clip_partial = {}
        self._clip_executor = None
        self._clip_pending = None
        self._clip_attempted = set()
        self._clip_timeout_retry = False
        self._clip_scene_version = 0
        self._terrain = []
        self._terrain_sources = ()
        self._model_sources = {}
        self._merged_building_draws = {}
        self._merged_building_layers = {}
        self._merged_building_tints = {}
        self._merged_building_tint_geometry = []
        self._forest_texture_dir = None
        self._forest_texture_urls = {}
        self._objectives = ()
        self._objective_geometry = {}
        self._models = {}
        self._infantry_ids = frozenset()
        self._ids = {}
        self._last_units = None
        self._last_model_candidates = 0
        self._line_segments = cached_conversion(_line_segment, 8192)
        self._unit_transforms = cached_conversion(_unit_transform, 8192)
        self._selected_net_id = ''
        self._followed_net_id = ''
        self._thumbnail_artwork = ArtworkIcons(self)
        self._thumbnail_cache = OrderedDict()
        self._thumbnail_pending = set()
        self._thumbnail_candidates = {}
        self._thumbnail_units = {}
        self._thumbnail_sources = {}
        self._thumbnail_mode = 'all'
        self._unit_scene_positions = {}
        self._unit_submission = UnitSubmission()
        self.missing_models = ()
        self.lmtv_chassis_count = self.infantry_model_count = 0
        self.unresolved_id_count = self.missing_rotation_count = self.missing_scale_count = 0
        self.invalid_position_count = 0
        self.units = _UnitModels(self)
        self.unit_thumbnails = _UnitThumbnails(self)
        self.rootObject().setProperty('unitThumbnails', self.unit_thumbnails)
        self.static_models = _UnitModels(self)
        # Keep geometries in the scene even when no delegate references a variant.
        self._static_owner = self.rootObject().findChild(QQuick3DObject, 'staticGeometryOwner')
        if self._static_owner is None:
            raise RuntimeError('Static geometry owner is missing from the replay scene')
        self.projectiles = _ProjectileModels(self)
        self.smoke_clouds = _SmokeModels(self)
        self.rootObject().setProperty('smokeClouds', self.smoke_clouds)
        self.selected_unit_trail = _ProjectileTrailModels(self)
        self.rootObject().setProperty('selectedUnitTrail', self.selected_unit_trail)
        self.projectile_trails = _ProjectileTrailModels(self)
        self.projectile_terminal_trails = _ProjectileTrailModels(self)
        self.terminal_aoe = _TerminalAoEModels(self)
        self._aoe_geometry = _aoe_ring_geometry(self._static_owner)
        self.rootObject().setProperty('terminalAoERings', self.terminal_aoe)
        self.rootObject().setProperty('terminalAoEGeometry', self._aoe_geometry)
        self.shot_previews = _ProjectileTrailModels(self)
        self.rootObject().setProperty('projectileTrails', self.projectile_trails)
        self.rootObject().setProperty('projectileTerminalTrails', self.projectile_terminal_trails)
        self.rootObject().setProperty('shotPreviews', self.shot_previews)
        self._projectile_mesh = None
        self._stock_projectile_models = {}
        self._projectile_ammo_keys = {}
        self._recorded_projectile_rows = ()
        self._estimated_shell_rows = ()
        self._projectile_owner = self.rootObject().findChild(QQuick3DObject, 'projectileGeometryOwner')
        self.rootObject().setProperty('projectiles', self.projectiles)
        self._static_geometry = []
        self._static_variants = {}
        self._static_alternates = {}
        self.rootObject().unitPicked.connect(self.unit_picked.emit)
        self.rootObject().unitFollowRequested.connect(self._request_unit_follow)
        self.rootObject().cameraReleased.connect(self.camera_released.emit)
        self.rootObject().setProperty('units', self.units)
        root = self.rootObject()
        root.setProperty('staticModels', self.static_models)
        self._building_batches = BuildingBatches(self)
        root.setProperty('buildingBatches', self._building_batches)
        self._building_lod = environ.get('BADATA_REPLAY_BUILDING_LOD', '1') == '1'
        self._building_instancing = (environ.get('BADATA_REPLAY_BUILDING_INSTANCING', '1') == '1'
                                     and hasattr(BuildingInstances, 'calculateTableEntryFromQuaternion'))
        self._building_baked = environ.get('BADATA_REPLAY_BUILDING_BAKED', '1') == '1'
        if self._building_baked:
            try:
                self._building_baked = (Path(__file__).with_name('shaders') / 'replay_vegetation_baked.frag').is_file()
            except OSError:
                self._building_baked = False
        self._building_panel_id = None
        self._building_baked_mesh = None
        self._building_specs = []
        self._building_sectors = []
        self._building_bounds = None
        self._building_batch_key = ()
        self._garrison_building_rows = {}
        self._destroyed_hidden_rows = frozenset()
        self._destroyed_confirmed_rows = frozenset()
        self._destruction_markers = []
        self._building_low_poly = environ.get('BADATA_REPLAY_BUILDING_LOW_POLY', '1') == '1'
        self._building_low_poly_draws = {}
        self._building_lod_meshes = {}
        self._building_lod_levels = {}
        self._building_camera_key = None
        for signal in (root.buildingCameraEditDepthChanged, root.widthChanged, root.heightChanged,
                       root.vegetationCameraPositionChanged,
                       root.vegetationCameraForwardChanged, root.vegetationCameraRightChanged,
                       root.vegetationCameraUpChanged, root.vegetationCameraFovChanged,
                       root.vegetationCameraFarChanged):
            signal.connect(self._queue_buildings)
        vegetation_owner = self.rootObject().findChild(QQuick3DObject, 'vegetationGeometryOwner')
        if vegetation_owner is None:
            raise RuntimeError('Vegetation geometry owner is missing from the replay scene')
        self.vegetation_layer = VegetationLayer(self.rootObject(), vegetation_owner)
        self.rootObject().setProperty('vegetationBatches', self.vegetation_layer)

    def set_render_quality(self, *, msaa_samples, render_percent):
        """Apply the replay debug controls without changing viewport geometry."""
        if msaa_samples not in (0, 2, 4, 8) or render_percent not in (50, 65, 75, 85, 100):
            raise ValueError('Unsupported replay render quality')
        root = self.rootObject()
        root.setProperty('replayMsaaSamples', msaa_samples)
        root.setProperty('replayRenderPercent', render_percent)

    @property
    def unit_submission(self) -> UnitSubmission:
        """Read the latest frame's immutable 3D model submission summary."""
        return self._unit_submission

    def event(self, event):
        kind = event.type()
        if kind in (QEvent.KeyPress, QEvent.KeyRelease) and event.key() == Qt.Key_Alt:
            if not event.isAutoRepeat() and self.rootObject() is not None:
                self.rootObject().setProperty('detailOverride', kind == QEvent.KeyPress)
            event.accept()
            return True
        if kind in (QEvent.FocusOut, QEvent.WindowDeactivate, QEvent.Hide) and self.rootObject() is not None:
            self.rootObject().setProperty('detailOverride', False)
        if kind == QEvent.ToolTip and self.unit_tooltip and self.rootObject() is not None:
            point = event.pos()
            root = self.rootObject()
            net_id = None if root.property('tacticalPick') else root.hoverUnitAt(point.x(), point.y())
            if net_id and (summary := self.unit_tooltip(int(net_id))):
                QToolTip.showText(event.globalPos(), summary, self, msecShowTime=3000)
            else:
                QToolTip.hideText()
                event.ignore()
            return True
        return super().event(event)

    def set_selected_unit(self, net_id: str | None) -> bool:
        """Request a model tint by decimal NetId string; None clears it.

        Return whether the current submitted frame has one unambiguous match,
        not whether the tinted model is on screen or unoccluded.
        """
        if net_id is not None and not isinstance(net_id, str):
            raise TypeError('Expected a NetId string or None')
        selected = net_id or ''
        if selected != self._selected_net_id:
            self._selected_net_id = selected
            self.rootObject().setProperty('priorityLabel', selected)
            if self._thumbnail_mode == 'selected':
                self._sync_unit_thumbnails()
        return self._update_unit_tint()

    def set_followed_unit(self, net_id: str | None):
        """Set the followed NetId for thumbnail filtering, without moving the camera."""
        if net_id is not None and not isinstance(net_id, str):
            raise TypeError('Expected a NetId string or None')
        followed = net_id or ''
        if followed != self._followed_net_id:
            self._followed_net_id = followed
            self.rootObject().setProperty('followLabel', followed)
            if self._thumbnail_mode == 'selected':
                self._sync_unit_thumbnails()

    def set_unit_thumbnail_mode(self, mode: str):
        """Show all thumbnails, only the selected and followed units, or none."""
        if mode not in ('all', 'selected', 'off'):
            raise ValueError('Unsupported replay unit thumbnail mode')
        if mode == self._thumbnail_mode:
            return
        self._thumbnail_mode = mode
        self.rootObject().setProperty('showUnitThumbnails', mode != 'off')
        if mode == 'off':
            self._thumbnail_artwork.clear()
            self._thumbnail_pending.clear()
        self._sync_unit_thumbnails()

    def set_unit_thumbnails_visible(self, enabled):
        """Compatibility wrapper for callers with an all-or-off control."""
        self.set_unit_thumbnail_mode('all' if enabled else 'off')

    def _sync_unit_thumbnails(self):
        candidates = self._thumbnail_candidates
        if self._thumbnail_mode == 'all':
            active = candidates.items()
        elif self._thumbnail_mode == 'selected':
            ids = dict.fromkeys((self._selected_net_id, self._followed_net_id))
            active = ((net_id, candidates[net_id]) for net_id in ids if net_id in candidates)
        else:
            active = ()
        rows, units, artwork_keys = [], {}, set()
        for net_id, (anchor, key) in active:
            # Keep active lookup keys below the cache capacity.
            if key and (key in artwork_keys or len(artwork_keys) < 128):
                artwork_keys.add(key)
                units[net_id] = key
            rows.append((net_id, anchor))
        self.unit_thumbnails.reconcile(rows)
        if units != self._thumbnail_units:
            self._thumbnail_units = units
            self._refresh_unit_thumbnails()

    def _refresh_unit_thumbnails(self):
        sources = {}
        fields = UNIT_ART_FIELDS
        for net_id, key in self._thumbnail_units.items():
            if key in self._thumbnail_cache:
                self._thumbnail_cache.move_to_end(key)
                if source := self._thumbnail_cache[key]:
                    sources[net_id] = source
            elif key not in self._thumbnail_pending and len(self._thumbnail_pending) < 16:
                self._thumbnail_pending.add(key)
                self._thumbnail_artwork.request('unit', dict(zip(fields, key)),
                                                lambda icon, key=key: self._unit_thumbnail_ready(key, icon),
                                                size=(48, 28))
        if sources != self._thumbnail_sources:
            self._thumbnail_sources = sources
            self.rootObject().setProperty('unitThumbnailSources', sources)

    def _unit_thumbnail_ready(self, key, icon):
        self._thumbnail_pending.discard(key)
        buffer = QBuffer()
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        pixmap = icon.pixmap(48, 28)
        source = ('data:image/png;base64,' + b64encode(bytes(buffer.data())).decode('ascii')
                  if not pixmap.isNull() and pixmap.save(buffer, 'PNG') else '')
        self._thumbnail_cache[key] = source
        if len(self._thumbnail_cache) > 192:
            self._thumbnail_cache.popitem(last=False)
        self._refresh_unit_thumbnails()

    def _request_unit_follow(self, net_id):
        visible_thumbnail = net_id in self._thumbnail_candidates and (
            self._thumbnail_mode == 'all' or (self._thumbnail_mode == 'selected'
                                             and net_id in (self._selected_net_id, self._followed_net_id)))
        if net_id in self._unit_scene_positions or visible_thumbnail:
            self.unit_follow_requested.emit(net_id)

    def focus_unit(self, net_id: str) -> bool:
        """Center on the same scene position submitted to the model delegate."""
        position = self._unit_scene_positions.get(net_id)
        if position is None and net_id in self._thumbnail_candidates:
            position = self._thumbnail_candidates[net_id][0][0]
        if position is None:
            return False
        root = self.rootObject()
        if root.property('target') == position:
            return True
        with self._building_camera_edit():
            return root.setProperty('target', position)

    def set_projectile_models(self, models, *, ammo_keys):
        """Install worker-loaded stock geometry for subsequent replay frames."""
        previous = self._stock_projectile_models
        self._recorded_projectile_rows = self._estimated_shell_rows = ()
        self.projectiles.reconcile(())
        self._stock_projectile_models = {
            key: indexed_geometry(mesh.vertices, mesh.indices, mesh.bounds, self._projectile_owner)
            for key, mesh in models.items()
        }
        self._projectile_ammo_keys = dict(ammo_keys)
        for geometry in previous.values():
            geometry.deleteLater()

    def _stock_projectile_mesh(self, sample):
        ammo_id = getattr(sample, 'ammo_id', None)
        key = self._projectile_ammo_keys.get(ammo_id) if type(ammo_id) is int else None
        return self._stock_projectile_models.get(key)

    def _sync_projectile_markers(self):
        self.projectiles.reconcile((*self._recorded_projectile_rows, *self._estimated_shell_rows))

    def set_smoke_clouds(self, clouds):
        """Submit a replay-clock snapshot as (Unity XYZ, radius, strength) rows."""
        rows = []
        occurrences = Counter()
        for center, radius, strength in clouds:
            position = _scene_position(center)
            if position is not None and 0 < radius <= _FLOAT32_MAX and isfinite(strength) and strength > 0:
                key = tuple(center), radius
                ordinal = occurrences[key]
                occurrences[key] += 1
                rows.append(((key, ordinal), (QVector3D(*position), radius, min(strength, 1.0))))
        self.smoke_clouds.reconcile(rows)

    def set_projectiles(self, projectiles):
        """Reconcile stock or generic draw-only markers and recorded trails."""
        rows, trails = [], []
        for projectile in projectiles:
            position = _scene_position(projectile.position)
            if position is None:
                continue
            direction = projectile.direction
            rotation = QQuaternion()
            shape = QVector3D(1, 1, 1)
            if direction is not None:
                x, y, z = direction
                length = hypot(x, y, z)
                if isfinite(length) and length > 0:
                    axis = QVector3D(x / length, y / length, -z / length)
                    rotation = QQuaternion.rotationTo(QVector3D(0, 0, 1), axis)
                    shape.setZ(2.4)
            mesh = self._stock_projectile_mesh(projectile) if shape.z() > 1 else None
            if mesh is None:
                if self._projectile_mesh is None:
                    self._projectile_mesh = _projectile_geometry(self._projectile_owner)
                mesh = self._projectile_mesh
            else:
                shape.setZ(1)  # The stock mesh is already normalized at marker scale.
            identity = projectile.net_id, projectile.instance_id
            rows.append((identity, (mesh, QVector3D(*position), rotation, shape)))
            trails.extend(((*identity, index), segment)
                          for index, segment in _projectile_trail_segments(projectile.trail, self._line_segments))
        self._recorded_projectile_rows = rows
        self._sync_projectile_markers()
        self.projectile_trails.reconcile(trails)

    def set_selected_unit_trail(self, positions):
        # Lift only the rendered path to keep surface-level samples readable.
        points = tuple(_scene_position((x, y + 0.25, z)) for x, y, z in positions)
        rows = []
        for index, (start, end) in enumerate(zip(points, points[1:])):
            if start is not None and end is not None:
                segment = self._line_segments(start, end)
                if segment is not None:
                    rows.append((index, (*segment, 0.95)))
        self.selected_unit_trail.reconcile(rows)

    def set_terminal_aoe_enabled(self, enabled: bool):
        """Toggle the terminal area-of-effect rings independently of other layers."""
        self.rootObject().setProperty('showTerminalAoE', bool(enabled))

    def set_terminal_aoe(self, rings):
        rows = []
        for ring in rings:
            position = _scene_position(ring.position)
            if position is not None and 0 < ring.radius <= _FLOAT32_MAX:
                rows.append(((ring.net_id, ring.instance_id, ring.kind),
                             (QVector3D(*position), ring.radius, ring.opacity, ring.kind)))
        self.terminal_aoe.reconcile(rows)

    def set_projectile_terminal_trails(self, trails):
        """Reconcile recorded segments after the corresponding marker is removed."""
        self.projectile_terminal_trails.reconcile(
            ((trail.net_id, trail.instance_id, index), segment)
            for trail in trails
            for index, segment in _projectile_trail_segments(trail.trail, self._line_segments)
        )

    def set_shell_flights(self, flights, elapsed_ms):
        """Submit game-only display paths; count health hints separately from flights."""
        rows, heads = [], []
        event_count = hint_count = 0
        for flight in flights:
            if not flight.time_ms < elapsed_ms < flight.arrival_ms:
                continue
            progress = (elapsed_ms - flight.time_ms) / (flight.arrival_ms - flight.time_ms)
            kind = flight.trajectory_type
            profile = _SHOT_DISPLAY_PROFILES.get(kind)
            if not 0 < progress < 1 or (kind != DIRECT and profile is None):
                continue
            start = _scene_position(flight.start)
            aim = _scene_position(flight.aim)
            if start is None or aim is None:
                continue
            tail_progress = max(0.0, progress - 0.16)
            dx, dy, dz = (b - a for a, b in zip(start, aim))
            # The existing chart supplies a display-only game shape, with replay XYZ as anchors.
            distance = hypot(dx, dz)
            if distance == 0:
                profile = None
            segments = 4 if profile else 1
            points = []
            for index in range(segments + 1):
                fraction = tail_progress + (progress - tail_progress) * index / segments
                bump = height_at_distance(profile, fraction) * distance if profile else 0.0
                points.append((start[0] + dx * fraction, start[1] + dy * fraction + bump,
                               start[2] + dz * fraction))
            opacity = min(1.0, 5 * (1.0 - progress))
            previous_count = len(rows)
            for index, (a, b) in enumerate(zip(points, points[1:])):
                if all(abs(value) <= _FLOAT32_MAX for point in (a, b) for value in point):
                    segment = _line_segment(a, b)
                    if segment is not None:
                        rows.append(((flight.event_id, index), (*segment, opacity)))
            if len(rows) != previous_count:
                event_count += 1
                hint_count += flight.hp_hint
                mesh = self._stock_projectile_mesh(flight)
                # Use the display streak's last segment, never an inferred recorded pose.
                a, b = points[-2:]
                if mesh is not None and all(abs(v) <= _FLOAT32_MAX for point in (a, b) for v in point):
                    delta = tuple(end - start for start, end in zip(a, b))
                    length = hypot(*delta)
                    if 0 < length <= _FLOAT32_MAX:
                        axis = QVector3D(*(value / length for value in delta))
                        rotation = QQuaternion.rotationTo(QVector3D(0, 0, 1), axis)
                        heads.append((('estimated', flight.event_id),
                                      (mesh, QVector3D(*b), rotation, QVector3D(0.55, 0.55, 0.55))))
        if heads or self._estimated_shell_rows:
            self._estimated_shell_rows = heads
            self._sync_projectile_markers()
        self.shot_previews.reconcile(rows)
        return event_count, hint_count

    def _update_unit_tint(self):
        selected = self._selected_net_id if self._selected_net_id in self._unit_scene_positions else ''
        root = self.rootObject()
        if root.property('selectedUnitNetId') != selected:
            root.setProperty('selectedUnitNetId', selected)
        return bool(selected)

    def _invalidate_clip_trial(self):
        self._clip_timeout_retry = False
        if self._clip_trial is not None:
            self.rootObject().setProperty('nearSlabProven', False)
        if self._clip_timer is not None:
            self._clip_timer.start(0)

    def _queue_clip_index(self, missing):
        if self._clip_pending is not None or not missing:
            return
        wanted = {(id(vertices), id(indices)) for vertices, indices in missing}
        requests = []
        for vertices, indices, _, *tags in self._clip_sources:
            key = id(vertices), id(indices)
            if key in wanted and key not in self._clip_attempted:
                self._clip_attempted.add(key)
                requests.append((vertices, indices, tags[0] if tags else ''))
        if not requests:
            return
        if self._clip_executor is None:
            executor = self._clip_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='replay-clip')
            self.destroyed.connect(lambda *_: executor.shutdown(wait=False, cancel_futures=True))
        cancelled = Event()
        self._clip_pending = (self._clip_executor.submit(self._clip_trial.prebuilt, requests, cancelled), cancelled)

    def _poll_clip_index(self):
        if self._clip_pending is None:
            return
        future, cancelled = self._clip_pending
        if not future.done():
            if self._clip_timer is not None:
                self._clip_timer.start(16)
            return
        self._clip_pending = None
        if not cancelled.is_set():
            try:
                result = future.result()
            except Exception:
                return  # A failed optional build cannot authorize clipping.
            # The worker sees a detached cache for one asset installation.
            # Camera and visibility changes do not change that ownership.
            if (result is not None and self._clip_trial is not None
                    and result.identity == self._clip_trial.identity):
                if result.triangles > self._clip_trial.triangles:
                    self._clip_timeout_retry = False
                self._clip_trial = result

    def _set_near_slab_tracking(self, enabled):
        """Internal opt-in after asset install; only queue background builds."""
        if not enabled:
            if self._clip_timer is not None:
                self._clip_timer.stop()
                self._clip_timer.deleteLater()
                self._clip_timer = None
            if self._clip_pending is not None:
                future, cancelled = self._clip_pending
                cancelled.set()
                future.cancel()
                # Keep ownership until the single worker actually stops.
            self._clip_attempted.clear()
            self._clip_instance_cache.clear()
            self._clip_partial.clear()
            self._invalidate_clip_trial()
            return
        if not self._clip_sources or self._clip_timer is not None:
            return
        self._try_near_slab(warmup=True)
        if self._clip_trial is not None:
            self._clip_timer = QTimer(self)
            self._clip_timer.setSingleShot(True)
            self._clip_timer.timeout.connect(self._try_near_slab)
            self._clip_timer.start(0)

    def _try_near_slab(self, *, warmup=False):
        """Synchronous proof from a settled GUI snapshot; never pumps the event loop."""
        self._poll_clip_index()
        root = self.rootObject()
        # All proof inputs invalidate synchronously. A redundant poll of the
        # same snapshot must not revoke a proof or create a near-plane pulse.
        if root.property('nearSlabProven'):
            return not warmup
        if (not self._clip_sources or self._static_alternates
                or root.width() <= 0 or root.height() <= 0):
            return False
        try:
            if self._clip_trial is None:
                if not warmup:
                    return False
                from .replay_clip_guard import NearSlab
                self._clip_trial = NearSlab()
                # Bind the installed mesh set once. Visibility only changes
                # which of these immutable sources a proof needs to visit.
                self._clip_trial.bind_identity(self._clip_scene_version, self._clip_sources)
            if not self._clip_watch_installed:
                for signal in (root.targetChanged, root.pitchChanged, root.bearingChanged, root.distanceChanged,
                               root.widthChanged, root.heightChanged, root.showNominalWaterChanged,
                               root.showVegetationPreviewChanged):
                    signal.connect(self._invalidate_clip_trial)
                for model in (self.static_models, self.units, self.vegetation_layer):
                    def changed(*_, model=model):
                        self._clip_instance_cache.pop(model, None)
                        self._clip_partial.pop(model, None)
                        self._invalidate_clip_trial()
                    for signal in (model.rowsInserted, model.rowsRemoved, model.modelReset):
                        signal.connect(changed)
                    if isinstance(model, _UnitModels):
                        def geometry_changed(_first, _last, roles, invalidate=changed):
                            if not roles or any(_UnitModels.Mesh <= role <= _UnitModels.Scale for role in roles):
                                invalidate()
                        model.dataChanged.connect(geometry_changed)
                    else:
                        model.dataChanged.connect(changed)
                self._clip_watch_installed = True
            began = perf_counter()
            surfaces = tuple((vertices, indices, bounds) for vertices, indices, bounds, *tags in self._clip_sources
                             if (not tags or tags[0] not in ('nominalWater', 'vegetationPreview')
                                 or root.property('showNominalWater' if tags[0] == 'nominalWater'
                                                  else 'showVegetationPreview')))
            instances = []
            def expired():
                return (perf_counter() - began) * 1000 >= self._clip_trial.query_ms

            for model in (self.static_models, self.units, self.vegetation_layer):
                if model not in self._clip_instance_cache:
                    if model not in self._clip_partial:
                        iterator = model._clip_instance_rows() if model is self.vegetation_layer else iter(model._rows)
                        self._clip_partial[model] = iterator, []
                    iterator, rows = self._clip_partial[model]
                    def within_budget():
                        while not expired():
                            try:
                                row = next(iterator)
                            except StopIteration:
                                break
                            yield row
                    if model is self.vegetation_layer:
                        for g, matrix in within_budget():
                            lo, hi = g.boundsMin().toTuple(), g.boundsMax().toTuple()
                            local = tuple((a + b) / 2 for a, b in zip(lo, hi))
                            half = tuple((b - a) / 2 for a, b in zip(lo, hi))
                            center = tuple(row[3] + sum(row[i] * local[i] for i in range(3)) for row in matrix)
                            axes = tuple(tuple(row[i] * half[i] for i in range(3)) for row in matrix)
                            rows.append((center, axes))
                    else:
                        for _, (g, position, rotation, scale, *_) in within_budget():
                            lo, hi = g.boundsMin().toTuple(), g.boundsMax().toTuple()
                            center = (g.boundsMin() + g.boundsMax()) / 2
                            center = position + rotation.rotatedVector(QVector3D(*(x*s for x,s in zip(center.toTuple(), scale.toTuple()))))
                            axes = [rotation.rotatedVector(QVector3D(*((hi[i]-lo[i])*scale.toTuple()[i]/2 if j==i else 0 for j in range(3)))).toTuple()
                                    for i in range(3)]
                            rows.append((center.toTuple(), tuple(zip(*axes))))
                    if expired():
                        if self._clip_timer is not None:
                            self._clip_timer.start(16)
                        return False
                    self._clip_partial.pop(model)
                    self._clip_instance_cache[model] = tuple(rows)
                instances.extend(self._clip_instance_cache[model])
            camera = (root.property('target').toTuple(), root.property('distance'), root.property('pitch'),
                      root.property('bearing'), root.width() / root.height())
            missing = []
            proof = self._clip_trial.prove(surfaces, instances, camera=camera, began=began, missing=missing)
            self._queue_clip_index(missing)
            if self._clip_timer is not None:
                if self._clip_pending is not None:
                    self._clip_timer.start(16)
                elif proof is None and not self._clip_timeout_retry:
                    # Retry once using a fresh budget and the settled snapshot.
                    # Actual blockers never request a budget retry.
                    self._clip_timeout_retry = True
                    self._clip_timer.start(16)
            return proof is True and not warmup and root.setProperty('nearSlabProven', True)
        except (ImportError, AttributeError, TypeError, ValueError, ArithmeticError, MemoryError):
            # A generator that raised is exhausted; never resume its partial proof.
            self._clip_partial.clear()
            return False

    def closeEvent(self, event):
        if self._clip_trial is not None or self._clip_timer is not None:
            self._set_near_slab_tracking(False)
        super().closeEvent(event)

    def set_vegetation_layer(self, data):
        """Replace the worker-loaded vegetation data, leaving the layer disabled."""
        self._invalidate_clip_trial()
        self.vegetation_layer.set_data(data)

    def set_vegetation_enabled(self, enabled):
        """Set the independent layer's visibility and return its actual state."""
        self._invalidate_clip_trial()
        return self.vegetation_layer.set_enabled(enabled)

    def reset_camera(self):
        self.rootObject().resetCamera()

    def focus_position(self, position):
        """Focus a replay-world XYZ without changing camera orientation or zoom.

        Return False without moving when there is no ground or the position is
        invalid. Clamp X/Z to the loaded ground envelope; preserve altitude.
        """
        root = self.rootObject()
        extent = root.property('groundHalfExtent')
        if extent.x() <= 0 or extent.z() <= 0:
            return False
        try:
            point = _scene_position(position)
        except (TypeError, ValueError, OverflowError):
            return False
        if point is None:
            return False
        x, y, z = point
        home = root.property('homeTarget')
        x = min(max(x, home.x() - extent.x()), home.x() + extent.x())
        z = min(max(z, home.z() - extent.z()), home.z() + extent.z())
        with self._building_camera_edit():
            return root.setProperty('target', QVector3D(x, y, z))

    @contextmanager
    def _building_camera_edit(self):
        root = self.rootObject()
        if root is None or not hasattr(self, '_building_camera_key'):
            yield
            return
        depth = root.property('buildingCameraEditDepth')
        root.setProperty('buildingCameraEditDepth', depth + 1)
        try:
            yield
        finally:
            root.setProperty('buildingCameraEditDepth', depth)

    def resizeEvent(self, event):
        # SizeRootObjectToView updates the root dimensions and home zoom here.
        with self._building_camera_edit():
            super().resizeEvent(event)

    def _queue_buildings(self):
        if (self._building_specs and not self._clip_sources
                and self.rootObject().property('buildingCameraEditDepth') == 0):
            self._refresh_buildings()

    def _building_draw_geometry(self, mesh):
        if not self._building_low_poly:
            return None
        from badata.replay.replay_building_low_poly import simplify_building_mesh

        reduced = simplify_building_mesh(mesh)
        if reduced is mesh:
            return None
        return indexed_geometry(reduced.vertices, reduced.indices, reduced.bounds, self._static_owner)

    def _register_building_draw(self, mesh, original):
        draw = self._building_draw_geometry(mesh)
        if draw is not None:
            self._building_low_poly_draws[original] = draw
            self._static_geometry.append(draw)

    def _refresh_buildings(self):
        root = self.rootObject()
        width, height = root.property('width'), root.property('height')
        fov, far = root.property('vegetationCameraFov'), root.property('vegetationCameraFar')
        camera, forward, right, up = (
            root.property(f'vegetationCamera{name}').toTuple() for name in ('Position', 'Forward', 'Right', 'Up'))
        camera_key = width, height, fov, far, camera, forward, right, up, bool(self._clip_sources)
        if camera_key == self._building_camera_key:
            return
        specs = self._building_specs
        valid = (not self._clip_sources and specs and width > 0 and height > 0 and 0 < fov < 180
                 and isfinite(far) and far > 0 and all(isfinite(v) for vec in (camera, forward, right, up) for v in vec))
        hidden, draws, instanced = set(self._destroyed_hidden_rows), {}, set()
        groups = []
        lod_levels = {}
        if valid:
            tangent = tan(radians(fov) / 2)
            planes = [(forward, 0), (tuple(-v for v in forward), far)]
            for axis, slope in ((right, tangent * width / height), (up, tangent)):
                for sign in (-1, 1):
                    planes.append((tuple(slope * f + sign * a for f, a in zip(forward, axis)), 0))
            if relation(self._building_bounds, planes, camera) != 1:
                for box, indices in self._building_sectors:
                    flag = relation(box, planes, camera)
                    if flag < 0:
                        hidden.update(indices)
                    elif flag == 0:
                        hidden.update(i for i in indices if relation(specs[i][1], planes, camera) < 0)
            # Known remnant rows keep their original path even after restoration;
            # the alternate can extend beyond the cached intact bounds.
            if self._static_variants:
                hidden.difference_update(self._static_variants)
                hidden.update(self._destroyed_hidden_rows)
            if self._building_lod:
                focal = height / (2 * tangent)
                for i, (mesh, box) in enumerate(specs):
                    if i in hidden or i in self._static_variants or len(mesh.indices) <= 144:
                        continue
                    level = building_lod(projected_size(box, camera, forward, focal),
                                         self._building_lod_levels.get(i, 0))
                    if level:
                        identity = id(mesh), level
                        if identity not in self._building_lod_meshes:
                            candidate = (silhouette_mesh if level == 1 else box_mesh)(mesh.bounds)
                            geom = None
                            if candidate is not None:
                                vertices, indices = candidate
                                if (len(indices) < len(mesh.indices)
                                        and len(vertices) + len(indices) < len(mesh.vertices) + len(mesh.indices)):
                                    geom = indexed_geometry(vertices, indices, mesh.bounds, self._static_owner)
                                    self._static_geometry.append(geom)
                            self._building_lod_meshes[identity] = geom
                        geom = self._building_lod_meshes[identity]
                        if geom is not None:
                            draws[i] = geom
                        else:
                            level = 0
                    if level:
                        lod_levels[i] = level
            if self._building_low_poly:
                for i, (_, pose) in enumerate(self.static_models._rows):
                    if i not in hidden and i not in draws:
                        draw = self._building_low_poly_draws.get(pose[0])
                        if draw is not None:
                            draws[i] = draw
            if self._building_baked_mesh is not None and not self._building_low_poly:
                for i, (mesh, _) in enumerate(specs):
                    if (id(mesh) == self._building_panel_id and i not in hidden
                            and i not in self._static_variants):
                        draws.setdefault(i, self._building_baked_mesh)  # Far LOD takes precedence.
            if self._building_instancing and self._building_panel_id is not None:
                # One known panel prototype only; do not merge across gaps or different draws.
                run = []
                previous = None
                for i, (_, pose) in enumerate(self.static_models._rows):
                    eligible = (id(specs[i][0]) == self._building_panel_id
                                and i not in hidden and i not in self._static_variants
                                and i not in self.static_models.building_tints)
                    shape = draws.get(i, pose[0]) if eligible else None
                    if shape is None or shape is not previous:
                        if len(run) >= 4:
                            groups.append((previous, tuple(run)))
                        run = []
                    if shape is not None:
                        run.append(i)
                    previous = shape
                if len(run) >= 4:
                    groups.append((previous, tuple(run)))
                instanced = {i for _, group in groups for i in group}
        batch_key = tuple((id(shape), rows) for shape, rows in groups)
        model = self.static_models
        if batch_key != self._building_batch_key:
            self._building_batches.reconcile(
                groups, lambda rows: BuildingInstances(self._static_owner, [model._rows[i][1] for i in rows]))
            self._building_batch_key = batch_key
        old = model.building_overrides
        if not (hidden or draws or instanced or old):
            self._building_lod_levels = lod_levels
            self._building_camera_key = camera_key
            return
        model.building_overrides = {
            i: (i not in hidden, draws.get(i), i in instanced) for i in hidden | draws.keys() | instanced
        }
        default = True, None, False
        changed = sorted(i for i in old.keys() | model.building_overrides.keys()
                         if old.get(i, default) != model.building_overrides.get(i, default))
        if changed:
            roles = [model.BuildingVisible, model.BuildingDrawMesh, model.BuildingInstanced]
            first = last = changed[0]
            for i in changed[1:]:
                if i != last + 1:
                    model.dataChanged.emit(model.index(first, 0), model.index(last, 0), roles)
                    first = i
                last = i
            model.dataChanged.emit(model.index(first, 0), model.index(last, 0), roles)
        self._building_lod_levels = lod_levels
        self._building_camera_key = camera_key

    def set_building_destruction(self, hidden_rows, confirmed_rows, markers):
        """Apply replay-confirmed visual destruction and passive uncertainty markers."""
        confirmed = frozenset(confirmed_rows)
        hidden = frozenset(hidden_rows) & confirmed
        changed = hidden != self._destroyed_hidden_rows
        self._destroyed_confirmed_rows = confirmed
        self._destroyed_hidden_rows = hidden
        model = self.static_models
        removed = model.building_tints.keys() & confirmed
        for row in removed:
            del model.building_tints[row]
            index = model.index(row, 0)
            model.dataChanged.emit(index, index, [model.BuildingTint])
        if changed or removed:
            self._building_camera_key = None
            self._refresh_buildings()
        badges = []
        for anchor, state in markers:
            if state not in ('pending', 'unknown'):
                continue
            position = _scene_position((anchor[0], anchor[1] + 1.0, anchor[2]))
            if position is not None:
                badges.append({'position': QVector3D(*position), 'state': state})
        if badges != self._destruction_markers:
            self._destruction_markers = badges
            self.rootObject().setProperty('destructionMarkers', badges)

    def clear_garrisons(self):
        self.set_garrisons(())
        occupants = [key for key, (pose, _) in self._thumbnail_candidates.items() if pose[2] >= 0]
        if occupants:
            for key in occupants:
                del self._thumbnail_candidates[key]
            self._last_units = None
            self._sync_unit_thumbnails()

    def _set_merged_garrison_tints(self, tints):
        by_layer = {}
        for key, (_, ranges) in self._merged_building_layers.items():
            entries = sorted((start, start + count, tints[uid])
                             for uid, spans in ranges.items() if uid in tints
                             for start, count in spans)
            if entries:
                by_layer[key] = tuple(entries)
        if by_layer == self._merged_building_tints:
            return
        draws, geometries = {}, []
        for key, entries in by_layer.items():
            mesh, _ = self._merged_building_layers[key]
            chunks = {'base': [], 'blue': [], 'red': []}
            previous = 0
            packed = memoryview(mesh.indices)
            for start, end, side in entries:
                chunks['base'].append(packed[previous:start * 12])
                chunks[side].append(packed[start * 12:end * 12])
                previous = end * 12
            chunks['base'].append(packed[previous:])
            materials = {}
            for side, pieces in chunks.items():
                if indices := b''.join(pieces):
                    geometry = indexed_geometry(mesh.vertices, indices, mesh.bounds, self._static_owner)
                    geometries.append(geometry)
                    materials[side] = geometry
            draws[key] = materials
        self.rootObject().setProperty('mergedGarrisonDraws', draws)
        for geometry in self._merged_building_tint_geometry:
            geometry.deleteLater()
        self._merged_building_tint_geometry = geometries
        self._merged_building_tints = by_layer

    def set_garrisons(self, rows):
        """Display verified occupancy; tint only a uniquely matched static row."""
        model = self.static_models
        old = model.building_tints
        tints, merged_tints, thumbnails = {}, {}, []
        merged_counts = Counter(uid for _, ranges in self._merged_building_layers.values() for uid in ranges)
        rows = tuple(rows)
        counts = Counter(row[0] for row in rows)
        for building_id, anchor, squads in rows:
            if not squads:
                continue
            sides = Counter(side for _, _, side in squads)
            blue, red = sides['Alpha'], sides['Bravo']
            unknown = len(squads) - blue - red
            side = 'blue' if blue and not (red or unknown) else 'red' if red and not (blue or unknown) else ''
            row = self._garrison_building_rows.get(building_id) if counts[building_id] == 1 else None
            if side and counts[building_id] == 1:
                if row is not None and not merged_counts[building_id] and row not in self._destroyed_confirmed_rows:
                    tints[row] = side
                elif row is None and merged_counts[building_id] == 1:
                    merged_tints[building_id] = side
            base = _scene_position(anchor)
            if base is None:
                continue
            bounds = (self._building_specs[row][1] if row is not None and row < len(self._building_specs)
                      and row not in self._destroyed_confirmed_rows and row not in self._static_alternates else None)
            columns = max(1, int(len(squads) ** .5 + .999999))
            for slot, (net_id, unit_id, faction) in enumerate(squads):
                point = base
                if bounds is not None:
                    low, high = zip(*bounds)  # world_box stores one (min, max) pair per axis.
                    lines = (len(squads) + columns - 1) // columns
                    point = tuple(max(low[i], min(high[i], base[i])) for i in range(3))
                    point = (max(low[0], min(high[0], point[0] + ((slot % columns + .5) / columns - .5) * (high[0] - low[0]) * .7)),
                             high[1],
                             max(low[2], min(high[2], point[2] + ((slot // columns + .5) / lines - .5) * (high[2] - low[2]) * .7)))
                thumbnails.append((net_id, unit_id, point, {'Alpha': 'blue', 'Bravo': 'red'}.get(faction, ''), slot, len(squads)))
        if old != tints:
            model.building_tints = tints
            if old.keys() != tints.keys() and self._building_instancing and self._building_panel_id is not None:
                self._building_camera_key = None
                if self._building_specs and not self._clip_sources:
                    self._refresh_buildings()
            for row in old.keys() | tints.keys():
                if old.get(row) != tints.get(row):
                    index = model.index(row, 0)
                    model.dataChanged.emit(index, index, [model.BuildingTint])
        self._set_merged_garrison_tints(merged_tints)
        return tuple(thumbnails)

    def set_static_instances(self, instances, *, panel_meshes=(), building_rows=None):
        """Load posed meshes; building_rows maps exact building IDs to source row indexes."""
        self.set_garrisons(())
        self.set_building_destruction((), (), ())
        self._garrison_building_rows = {}
        self._building_panel_id = None
        self._building_baked_mesh = None
        self._invalidate_clip_trial()
        self._building_camera_key = None
        self._building_lod_meshes.clear()
        self._building_lod_levels.clear()
        if self._building_batch_key:
            self._building_batches.reconcile((), None)
            self._building_batch_key = ()
        shared, rows, specs = {}, [], []
        offsets = {}
        for i, (mesh, position, rotation, scale) in enumerate(instances):
            identity = id(mesh)
            if identity not in shared:
                shared[identity] = (mesh, indexed_geometry(mesh.vertices, mesh.indices, mesh.bounds, self._static_owner))
            rows.append((i, (shared[identity][1], position, rotation, scale)))
            specs.append((mesh, world_box(mesh.bounds, position, rotation, scale, offsets=offsets)))
        del offsets
        self.static_models.building_overrides.clear()
        self.static_models.reconcile(())
        self._static_variants = {}
        self._static_alternates = {}
        for geometry in self._static_geometry:
            geometry.deleteLater()
        self._static_geometry = [geometry for _, geometry in shared.values()]
        self._building_low_poly_draws.clear()
        if self._building_low_poly:
            # Share only the derived draw, never picking geometry or camera LODs.
            draws = {}
            for mesh, original in shared.values():
                key = (bytes(mesh.vertices), bytes(mesh.indices), tuple(mesh.bounds[0]), tuple(mesh.bounds[1]))
                if key not in draws:
                    self._register_building_draw(mesh, original)
                    draws[key] = self._building_low_poly_draws.get(original)
                elif draws[key] is not None:
                    self._building_low_poly_draws[original] = draws[key]
        if (self._building_baked or self._building_instancing) and panel_meshes:
            panel_ids = {id(mesh) for mesh in panel_meshes}
            counts = Counter(id(mesh) for mesh, _ in specs if id(mesh) in panel_ids)
            if counts:
                identity, count = counts.most_common(1)[0]
                if count >= 4:
                    self._building_panel_id = identity
                    if self._building_baked:
                        try:
                            self._building_baked_mesh = baked_panel_geometry(shared[identity][0], self._static_owner)
                        except (AttributeError, ImportError, MemoryError, OverflowError, RuntimeError, TypeError, ValueError):
                            pass  # Keep the derivative shader and original draw geometry (or LOD).
                        else:
                            self._static_geometry.append(self._building_baked_mesh)
        self.static_models.reconcile(rows)
        if building_rows:
            unique_rows = Counter(building_rows.values())
            self._garrison_building_rows = {
                building_id: row for building_id, row in building_rows.items()
                if type(row) is int and 0 <= row < len(rows) and unique_rows[row] == 1
            }
        finite = all(isfinite(v) for _, box in specs for pair in box for v in pair)
        self._building_specs = specs if finite else []
        # Spatial grouping is for queries only; model rows keep their source order.
        order = sorted(range(len(self._building_specs)), key=lambda i: tuple(
            int(sum(specs[i][1][axis]) // 128) for axis in (0, 2)))
        self._building_sectors = [
            (union([specs[i][1] for i in indices]), indices)
            for start in range(0, len(order), 32)
            for indices in (tuple(order[start:start + 32]),)
        ]
        self._building_bounds = union([box for box, _ in self._building_sectors]) if order else None
        self._queue_buildings()

    def set_static_variant(self, row, mesh, *, enabled):
        """Toggle one alternate mesh without rebuilding the static delegates."""
        model = self.static_models
        if row not in self._static_variants:
            if not enabled:
                return
            key, (original, *_) = model._rows[row]
            self._static_variants[row] = key, original
        key, original = self._static_variants[row]
        target = original
        if enabled:
            identity = id(mesh)
            if identity not in self._static_alternates:
                alternate = indexed_geometry(mesh.vertices, mesh.indices, mesh.bounds, self._static_owner)
                self._static_geometry.append(alternate)
                self._static_alternates[identity] = mesh, alternate
                self._register_building_draw(mesh, alternate)
            target = self._static_alternates[identity][1]
        _, (current, *pose) = model._rows[row]
        if current is not target:
            self._invalidate_clip_trial()
            model._rows[row] = key, (target, *pose)
            index = model.index(row, 0)
            model.dataChanged.emit(index, index, [model.Mesh])
            if row in model.building_overrides or target in self._building_low_poly_draws:
                self._building_camera_key = None
                # Remnant geometry may extend beyond the original cached bounds.
                self._refresh_buildings()

    def set_forest_visibility(self, mask, *, footprint=(9000, 9000)):
        root = self.rootObject()
        root.setProperty('forestMaskEnabled', False)
        if not mask:
            return
        # Keep source files alive across scene changes and asynchronous texture
        # uploads. Unique URLs prevent reuse of stale GPU texture cache entries.
        from hashlib import sha256
        key = sha256(mask).hexdigest()
        url = self._forest_texture_urls.get(key)
        if url is None:
            try:
                if self._forest_texture_dir is None:
                    self._forest_texture_dir = TemporaryDirectory(prefix='badata-forest-')
                source = Path(self._forest_texture_dir.name) / f'{key}.png'
                source.write_bytes(mask)
            except OSError as exc:
                raise RuntimeError('Could not store forest visibility texture') from exc
            url = QUrl.fromLocalFile(str(source))
            self._forest_texture_urls[key] = url
        if (not root.setProperty('forestMaskFootprint', QVector2D(*footprint))
                or not root.setProperty('forestMaskSource', url)
                or not root.setProperty('forestMaskEnabled', True)):
            raise RuntimeError('Could not publish forest visibility texture')

    def set_objectives(self, objectives):
        if self._objectives == objectives:
            return
        markers, borders = [], []
        root = self.rootObject()
        for x, y, z, name, owner, _ring, segments, color, estimate in objectives:
            position = _scene_position((x, y + 4, z)) if y is not None else None
            if position is not None:
                markers.append(dict(position=QVector3D(*position), label=f'{name} · {owner}', estimate=estimate))
            if not segments:
                continue
            key = id(segments)
            geometry = self._objective_geometry.get(key)
            if geometry is None:
                points = tuple(_scene_position(point) for point in segments)
                if any(point is None for point in points):
                    continue
                geometry = QQuick3DGeometry(self._static_owner)
                geometry.setPrimitiveType(QQuick3DGeometry.PrimitiveType.Lines)
                geometry.setStride(12)
                attribute = QQuick3DGeometry.Attribute
                geometry.addAttribute(attribute.Semantic.PositionSemantic, 0, attribute.ComponentType.F32Type)
                geometry.setVertexData(QByteArray(b''.join(pack('<3f', *point) for point in points)))
                axes = tuple(zip(*points))
                geometry.setBounds(QVector3D(*(min(a) for a in axes)), QVector3D(*(max(a) for a in axes)))
                self._objective_geometry[key] = geometry
            borders.append(dict(lineGeometry=geometry, color=color))
        root.setProperty('objectiveMarkers', markers)
        root.setProperty('objectiveBorders', borders)
        if not objectives:
            for geometry in self._objective_geometry.values():
                geometry.deleteLater()
            self._objective_geometry.clear()
        self._objectives = objectives

    def set_assets(self, terrain, meshes, *, infantry_ids=frozenset(), _clip_trial_scene=None):
        terrain = tuple(terrain)
        # A factory can fail after parenting a geometry but before returning it.
        existing = set(self._static_owner.children())
        created = set()
        try:
            prepared = self._prepare_asset_geometry(terrain, meshes, created)
        except Exception:
            created.update(g for g in self._static_owner.children()
                           if isinstance(g, QQuick3DGeometry) and g not in existing)
            for geometry in created:
                geometry.deleteLater()
            raise
        self._infantry_ids = infantry_ids
        self.set_objectives(())
        self.set_forest_visibility(())
        self._clip_scene_version += 1
        if self._clip_trial is not None or self._clip_timer is not None:
            self._set_near_slab_tracking(False)
        self._clip_trial = None
        # No production caller opts in. A diagnostic must supply the scene
        # when installing verified assets, not when requesting a proof.
        if _clip_trial_scene == 'suwalki':
            terrain = tuple(terrain)
            self._clip_sources = terrain if sum(len(row) == 3 for row in terrain) == 9 else ()
        else:
            self._clip_sources = ()
        if self._building_specs:
            self._building_camera_key = None
            self._refresh_buildings()
        self._last_units = None
        self._last_model_candidates = 0
        self._line_segments.clear()
        self._unit_transforms.clear()
        root = self.rootObject()
        self._unit_scene_positions.clear()
        self._unit_submission = UnitSubmission()
        self._thumbnail_candidates.clear()
        self._thumbnail_artwork.clear()
        self._thumbnail_pending.clear()
        self._thumbnail_cache.clear()
        self.set_selected_unit(None)
        self.set_followed_unit(None)
        self._sync_unit_thumbnails()
        self.set_selected_unit_trail(())
        self.units.reconcile(())
        self.set_projectiles(())
        self.set_smoke_clouds(())
        self.set_garrisons(())
        self.set_building_destruction((), (), ())
        self._garrison_building_rows = {}
        self.set_projectile_terminal_trails(())
        self.set_terminal_aoe(())
        self.set_shell_flights((), 0)
        self._install_asset_geometry(terrain, prepared)

    def _prepare_asset_geometry(self, terrain, meshes, created):
        # Match each occurrence once, keeping source objects alive across id lookups.
        previous = {}
        for i in reversed(range(len(self._terrain_sources))):
            previous.setdefault(id(self._terrain_sources[i]), []).append(i)
        geometries, draws, layers = [], {}, {}
        ground_bounds = []
        for index, row in enumerate(terrain):
            vertices, indices, bounds, *surface = row
            if not surface:
                ground_bounds.append(bounds)
            matches = previous.get(id(row))
            if matches:
                old = matches.pop()
                geometries.append(self._terrain[old])
                if str(old) in self._merged_building_draws:
                    draws[str(index)] = self._merged_building_draws[str(old)]
                if str(old) in self._merged_building_layers:
                    layers[str(index)] = self._merged_building_layers[str(old)]
                continue
            geometry = indexed_geometry(vertices, indices, bounds, self._static_owner)
            created.add(geometry)
            if surface:
                geometry.setObjectName(surface[0])
                if surface[0] == 'buildingPreview':
                    draw = (indexed_geometry(surface[1].vertices, surface[1].indices, surface[1].bounds,
                                             self._static_owner) if len(surface) > 1 and surface[1] is not None and self._building_low_poly else
                            self._building_draw_geometry(UnitMesh(vertices, indices, bounds)) if len(surface) < 4 else None)
                    if draw is not None:
                        created.add(draw)
                    if len(surface) >= 4:
                        selected = surface[1] if draw is not None else None
                        mesh = selected if selected is not None else UnitMesh(vertices, indices, bounds)
                        ranges = surface[2] if selected is not None else surface[3]
                        if ranges:
                            spans = sorted((start, start + count) for parts in ranges.values() for start, count in parts)
                            if all(0 <= start < end <= len(mesh.indices) // 12
                                   and (i == 0 or start >= spans[i - 1][1]) for i, (start, end) in enumerate(spans)):
                                layers[str(index)] = mesh, ranges
                    if draw is not None:
                        draws[str(index)] = draw
            geometries.append(geometry)
        shared = {}
        models = {}
        for key, mesh in meshes.items():
            identity = id(mesh)
            if identity not in shared:
                entry = self._model_sources.get(identity)
                if entry is None:
                    entry = mesh, indexed_geometry(mesh.vertices, mesh.indices, mesh.bounds, self._static_owner)
                    created.add(entry[1])
                shared[identity] = entry
            models[key] = shared[identity][1]
        return previous, geometries, draws, layers, ground_bounds, shared, models

    def _install_asset_geometry(self, terrain, prepared):
        previous, geometries, draws, layers, ground_bounds, shared, models = prepared
        root = self.rootObject()
        terrain_changed = len(terrain) != len(self._terrain_sources) or any(
            a is not b for a, b in zip(terrain, self._terrain_sources))
        if terrain_changed:
            root.setProperty('terrain', [])
            root.setProperty('mergedBuildingDraws', draws)
            for remaining in previous.values():
                for old in remaining:
                    self._terrain[old].deleteLater()
                    if str(old) in self._merged_building_draws:
                        self._merged_building_draws[str(old)].deleteLater()
            self._terrain_sources = terrain
            self._terrain = geometries
            self._merged_building_draws = draws
            self._merged_building_layers = layers

        self._models = models
        for identity in self._model_sources.keys() - shared.keys():
            self._model_sources[identity][1].deleteLater()
        self._model_sources = shared
        self._ids.clear()
        self.missing_models = ()
        self.lmtv_chassis_count = self.infantry_model_count = 0
        self.unresolved_id_count = self.missing_rotation_count = self.missing_scale_count = 0
        self.invalid_position_count = 0
        home = QVector3D(0, 130, 0)
        half_extent = QVector3D()
        if ground_bounds:
            # Ground tiles alone define framing; scenery can extend well beyond them.
            lower = [min(lo[axis] for lo, _ in ground_bounds) for axis in range(3)]
            upper = [max(hi[axis] for _, hi in ground_bounds) for axis in range(3)]
            home = QVector3D(*((lo + hi) / 2 for lo, hi in zip(lower, upper)))
            half_extent = QVector3D(*((hi - lo) / 2 for lo, hi in zip(lower, upper)))
        with self._building_camera_edit():
            root.setProperty('homeTarget', home)
            root.setProperty('groundHalfExtent', half_extent)
            if terrain_changed:
                root.setProperty('terrain', self._terrain)

    def _refresh_viewport_labels(self):
        language = get_language()
        if self._label_language != language:
            self.rootObject().setProperty('viewportLabels', _viewport_labels(language))
            self._label_language = language

    def showEvent(self, event):
        super().showEvent(event)
        self._refresh_viewport_labels()

    def set_units(self, units, *, confirmed_sides=None, visual_poses=None, unit_records=None, garrison_thumbnails=(),
                  player_names=None):
        """Submit current identities, with optional draw-only pose overrides by NetId."""
        self._refresh_viewport_labels()
        # Cache only numeric conversions, not caller-owned unit or override objects.
        units = tuple(units)
        counts = Counter(str(unit.net_id) for unit in units)
        garrison_thumbnails = tuple(garrison_thumbnails)
        counts.update(net_id for net_id, *_ in garrison_thumbnails)
        sides = {net_id: side for net_id, side in (confirmed_sides or {}).items()
                 if counts[net_id] == 1 and side in ('blue', 'red')}
        poses = dict(visual_poses or {})
        # The whole-frame shortcut is safe only for native immutable inputs.
        # Other callers still get exact value-keyed transform reuse below.
        frame = None
        if len(units) <= 8192 and len(poses) <= len(units) and all(
                type(unit) is SceneUnit and type(unit.net_id) is int and type(unit.custom_data) is bytes
                and all(v is None or type(v) is tuple for v in (unit.position, unit.rotation, unit.scale))
                for unit in units) and all(
                type(key) is int and type(pose) is VisualUnitPose
                and type(pose.position) is tuple and type(pose.rotation) is tuple
                for key, pose in poses.items()):
            unit_values = tuple(exact_vectors(unit.position, unit.rotation, unit.scale) for unit in units)
            pose_values = {key: exact_vectors(pose.position, pose.rotation) for key, pose in poses.items()}
            if None not in unit_values and None not in pose_values.values():
                frame = units, unit_values, sides, pose_values, id(unit_records), garrison_thumbnails, id(player_names), get_language()
        if frame is not None and frame == self._last_units:
            return self._last_model_candidates
        self._invalidate_clip_trial()
        self._last_units = None
        models = []
        thumbnail_candidates = {}

        def add_thumbnail(net_id, unit_id, position, *, side=None, slot=-1, size=0, entity=None):
            if position is None or counts[net_id] != 1:
                return
            record = unit_records.get(unit_id, {}) if unit_records is not None else {}
            art = unit_artwork_key(record)
            has_art = any(art)
            name = record.get('HUDName') or record.get('Name') or f'#{net_id}'
            status = entity.status if entity is not None else None
            hp = status.health_points if status is not None else None
            ammo = status.ammo if status is not None else None
            player = ''
            direction = QVector3D()
            if entity is not None:
                if player_names:
                    player = player_names.get(active[entity.net_id, entity.custom_data][2], '')
                # Only interpolated continuous samples certify movement. Heading alone cannot do so.
                if (sample := poses.get(entity.net_id)) is not None:
                    dx = sample.position[0] - entity.position[0]
                    dz = sample.position[2] - entity.position[2]
                    length = hypot(dx, dz)
                    if isfinite(length) and length > 0.01:
                        direction = QVector3D(dx / length, 0, -dz / length)
            caption = (str(name), f'HP {hp:g}' if hp is not None else 'HP ?',
                       tr('记录弹药：{count} 种').format(count=len(ammo)) if ammo is not None else tr('记录弹药：未知'),
                       player or tr('未知玩家'))
            anchor = (position, side if slot >= 0 else sides.get(net_id, ''), slot, size,
                      slot < 0 and record.get('Type') == 16, caption, direction)
            thumbnail_candidates[net_id] = anchor, art if has_art else None

        def position_only(unit):
            point = _scene_position(unit.position) if unit.position is not None else None
            return QVector3D(*point) if point is not None else None
        active = {}
        missing = {}
        rejected_rotation = infantry_models = 0
        unresolved = missing_rotation = missing_scale = invalid_position = lmtv_chassis = 0
        for unit in units:
            net_id = str(unit.net_id)
            key = unit.net_id, unit.custom_data
            if key in self._ids:
                unit_id, asset_key, owner = self._ids[key]
            else:
                owner = _creation_owner(unit.custom_data)
                unit_id = asset_key = None
                try:
                    unit_id = creation_unit_id(unit.custom_data)
                    asset_key = (SHARED_INFANTRY_KEY if unit_id in self._infantry_ids and SHARED_INFANTRY_KEY in self._models
                                 else unit_id)
                except ReplayError:
                    pass  # Unreadable creation data cannot identify a stock model.
            active[key] = unit_id, asset_key, owner
            if unit_id is None:
                unresolved += 1
                add_thumbnail(net_id, None, position_only(unit), entity=unit)
                continue
            if asset_key not in self._models:
                missing[unit_id] = missing.get(unit_id, 0) + 1
                add_thumbnail(net_id, unit_id, position_only(unit), entity=unit)
                continue
            pose = poses.get(unit.net_id) if counts[net_id] == 1 else None
            rotation, scale = unit.rotation, unit.scale
            if asset_key == SHARED_INFANTRY_KEY:
                # A shared human mesh has its own proportions; do not stretch it
                # by the recorded squad entity's scale.
                scale = (1., 1., 1.)
                length = hypot(*rotation) if rotation is not None else 0
                if not isfinite(length) or length == 0:
                    rotation = (0., 0., 0., 1.)
            reason, transform = self._unit_transforms(
                unit.position, rotation, scale,
                pose.position if pose is not None else None,
                pose.rotation if pose is not None else None)
            if reason == 'position':
                invalid_position += 1
                continue
            if reason == 'rotation':
                missing_rotation += 1
                rejected_rotation += 1
                add_thumbnail(net_id, unit_id, position_only(unit), entity=unit)
                continue
            if reason == 'scale':
                missing_scale += 1
                add_thumbnail(net_id, unit_id, position_only(unit), entity=unit)
                continue
            if unit_id in (389, 393):
                lmtv_chassis += 1
            if unit_id in self._infantry_ids:
                infantry_models += 1
            models.append((net_id, (self._models[asset_key], *transform, sides.get(net_id, ''))))
            add_thumbnail(net_id, unit_id, transform[0], entity=unit)
        for net_id, unit_id, position, side, slot, size in garrison_thumbnails:
            add_thumbnail(net_id, unit_id, QVector3D(*position), side=side, slot=slot, size=size)
        self._thumbnail_candidates = thumbnail_candidates
        self._sync_unit_thumbnails()
        self._ids = active
        self.missing_models = tuple(sorted(missing.items()))
        self.lmtv_chassis_count = lmtv_chassis
        self.infantry_model_count = infantry_models
        self.unresolved_id_count = unresolved
        self.missing_rotation_count = missing_rotation
        self.missing_scale_count = missing_scale
        self.invalid_position_count = invalid_position
        self._unit_scene_positions = {net_id: row[1] for net_id, row in models if counts[net_id] == 1}
        self._update_unit_tint()
        self.units.reconcile(models)
        submitted = self.units.rowCount()
        reasons = (
            ('unresolved_unit_id', unresolved),
            ('missing_mesh', sum(missing.values())),
            ('invalid_position', invalid_position),
            ('unusable_rotation', rejected_rotation),
            ('unusable_scale', missing_scale),
            ('merged_duplicate_net_id', len(models) - submitted),
        )
        self._unit_submission = UnitSubmission(counts.total(), submitted,
                                               tuple((key, n) for key, n in reasons if n))
        self._last_units = frame
        self._last_model_candidates = len(models)
        return self._last_model_candidates
