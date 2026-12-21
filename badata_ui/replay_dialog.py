"""Read-only player for the verified timeline in a local Broken Arrow replay."""

from bisect import bisect_right
from collections import Counter
from dataclasses import asdict, dataclass, replace
from math import ceil, dist, floor, isfinite
from time import perf_counter
import hashlib
from pathlib import Path
from time import monotonic_ns
from threading import Event
from struct import Struct, error as StructError

from PySide6.QtCore import QElapsedTimer, QEvent, QIODevice, QObject, QRunnable, QSaveFile, QSignalBlocker, Qt, QThreadPool, QTimer, Signal, Slot
from PySide6.QtGui import QImageWriter, QQuaternion, QVector3D
from PySide6.QtWidgets import (
    QApplication, QComboBox, QDialog, QFileDialog, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QProgressBar,
    QAbstractButton, QAbstractSpinBox, QDialogButtonBox, QGroupBox, QMessageBox, QPlainTextEdit, QPushButton, QSlider,
    QAbstractItemView, QHeaderView, QSizePolicy, QSplitter, QTabWidget, QMenu, QWidgetAction, QStyle, QStyleOptionSlider, QTableWidget,
    QTableWidgetItem, QTextEdit, QVBoxLayout, QWidget,
)

from badata.catalog.ba_icons import _addressables
from badata.core.freedom_arrow import (FA_0914_VERSION, FA_0914_BUILD,
                                       FA_0914_RUNTIME_SHA256, matches_fa_0914_database)
from badata.i18n.display_formats import replay_time
from badata.i18n.i18n import get_language, tr
from badata_ui.chart_toolbar import chart_tool_row
from badata_ui.common.base_page import BasePage
from badata_ui.common.static_copy import combo_captions, header_captions, tab_captions
from badata_ui.replay_bridge import ReplayState
from .replay_controls import ReplayControlsMixin, ReplayViewport
from .replay_battle_strip import _t
from .replay_tactics import ReplayTactics
from .replay_events import ReplayEventBrowser, build_event_index
from .replay_inspector import ReplaySearchUnit, ReplayUnitSearch
from .replay_review import ReplayReview, replay_identity
from badata.replay.source_identity import (
    CONFIRMED_AMMO_DATABASE as _CONFIRMED_AMMO_DATABASE,
    CONFIRMED_AMMO_REPLAY as _CONFIRMED_AMMO_REPLAY,
    CONFIRMED_AMMO_TABLES as _CONFIRMED_AMMO_TABLES,
    confirmed_stock_resource_dir,
)
from badata.replay.replay_reader import ReplayError, read_playback
from badata.replay.replay_scene import ScenePlayback, SceneUnit, measure_scene
from badata.replay.replay_aoe import sample_terminal_aoe
from badata.replay.replay_shell_flights import ShellFlights, build_shell_flights, _terrain_height
from badata.replay.replay_objective_assets import objective_footprints, objective_points, objective_recorded_team_sides
from badata.replay.replay_objectives import NEUTRAL_OWNER, build_objective_index, recorded_objective_uids


def _objective_segments(ring, tiles):
    """Split each XZ edge on the rendered tile grid and its triangle diagonals."""
    segments = []
    for (ax, az), (bx, bz) in zip(ring, (*ring[1:], ring[0])):
        for tile in tiles:
            x0, _, z0 = tile.origin
            dx, dz = tile.spacing
            n = tile.side
            u, v = (ax-x0)/dx, (az-z0)/dz
            du, dv = (bx-ax)/dx, (bz-az)/dz
            lo, hi = 0., 1.
            for p, d in ((u, du), (v, dv)):
                if d:
                    a, b = sorted((-p/d, (n-1-p)/d))
                    lo, hi = max(lo, a), min(hi, b)
                elif not 0 <= p <= n-1:
                    hi = lo
            if hi <= lo:
                continue
            cuts = {lo, hi}
            for p, d in ((u, du), (v, dv)):
                if d:
                    a, b = sorted((p+d*lo, p+d*hi))
                    cuts.update(t for i in range(max(1, ceil(a)), min(n-2, floor(b))+1)
                                if lo < (t := (i-p)/d) < hi)
            cuts = sorted(cuts)
            for a, b in zip(cuts, cuts[1:]):
                mid = (a+b)/2
                c = max(0, min(n-2, floor(u+du*mid)))
                r = max(0, min(n-2, floor(v+dv*mid)))
                diagonal = (1+c+r-u-v)/(du+dv) if du+dv else a
                ts = (a, diagonal, b) if a < diagonal < b else (a, b)
                h = tile.elevations
                i = r*n+c
                y00,y10,y01,y11 = h[i],h[i+1],h[i+n],h[i+n+1]
                def point(t):
                    f,g = u+du*t-c, v+dv*t-r
                    y = (y00+(y10-y00)*f+(y01-y00)*g if f+g <= 1 else
                         y11+(y01-y11)*(1-f)+(y10-y11)*(1-g))
                    return (ax+(bx-ax)*t, y+0.35, az+(bz-az)*t)
                for start, end in zip(ts, ts[1:]):
                    segments.extend((point(start), point(end)))
    return tuple(segments)


def _objective_color(owner):
    if owner is None:
        return '#a19c90'
    if owner == NEUTRAL_OWNER:
        return '#e3ca82'
    # Stable owner identifiers, not inferred team colors.
    return ('#75c5df', '#da92a9', '#a0d79b', '#b7a6df', '#e9aa78', '#83d5c3')[owner % 6]

from badata.replay.replay_map import read_stock_map
from badata.replay.replay_building_map import _read_placements, read_building_layers, read_building_origins
from badata.replay.replay_building_manifests import ADDITIONAL_BUILDING_MAPS
from badata.replay.replay_building_mesh import (read_additional_building_instances, read_airbase_building_instances,
                                  read_dam_building_instances,
                                  read_frontiers_building_instances, read_ignalina_powerplant_building_instances,
                                  read_kaliningrad_building_instances, read_narva_building_instances,
                                  read_oil_refinery_building_instances, read_ruda_building_instances)
from badata.replay.replay_building_mesh import (_instance_pose, building_preview_read, read_air_control_tower_preview, read_suwalki_farm_layer,
                                  read_suwalki_large_barn_layer, read_suwalki_service_building_layer,
                                  read_suwalki_commercial_layer, read_suwalki_brick_instances,
                                  read_suwalki_panel_instances, read_city_panel_d3_instance,
                                  read_city_panel_d2_instances, read_city_panel_1_d2_instance,
                                  read_cyrillic_panel_remnant_instance, read_construction_2_preview,
                                  read_suwalki_vapp_instances, read_suwalki_voo_instances, read_suwalki_vbig_instances,
                                  read_suwalki_commercial_hub_instances, read_suwalki_additional_building_instances,
                                  read_suwalki_remaining_building_instances)
from badata.replay.replay_buildings import confirmed_checkpoint_remnant
from badata.replay.replay_terrain import read_stock_terrain
from badata.replay.replay_forest_visibility import forest_footprint, read_forest_visibility
from badata.replay.replay_scenery import read_stock_scenery
from badata.replay.replay_water import read_stock_river_water_diagnostic, read_stock_water_draw_inputs, water_geometry
from badata.replay.replay_vegetation import read_stock_river_vegetation_preview, read_stock_vegetation_preview
from badata.replay.replay_infantry_mesh import SHARED_INFANTRY_KEY
from badata.replay.replay_unit_mesh import read_stock_unit_meshes
from badata.replay.replay_mod_catalog import capture_replay_mod_catalog, find_replay_mod_catalog
from badata.replay.replay_unit_identity import creation_unit_id, iter_replay_unit_ids
from .replay_sensor import ReplayBounds, ReplayContact, ReplaySensorWidget
from .replay_sides import _creation_owner, confirmed_spawn_sides
from .replay_pose_buffer import ReplayPoseBuffer
from .replay_geometry import terrain_mesh
from .replay_infantry_report import infantry_coverage_lines
from .replay_unit_card import ReplayUnitCard
from .replay_configuration_details import recorded_configuration_details
from .replay_unit_history import build_unit_history
from .replay_unit_links import ReplayHistoryRow, ReplayUnitHistoryWidget, ReplayUnitLink, ReplayUnitLinksWidget
from .replay_vegetation_layer import read_vegetation_layer


_FLOAT32 = Struct('<f')


def _suwalki_ground_cover(scene, ground):
    """Return packed viewport bounds only for a complete contiguous stock tile grid."""
    if (scene or '').casefold() != 'suwalki' or len(ground) != 9:
        return None
    boxes = []
    for _, _, (lower, upper) in ground:
        box = tuple(_FLOAT32.unpack(_FLOAT32.pack(v))[0] for v in (lower[0], lower[2], upper[0], upper[2]))
        if not all(map(isfinite, box)) or not (box[0] < box[2] and box[1] < box[3]):
            return None
        boxes.append(box)
    xs = sorted({(a, c) for a, _, c, _ in boxes})
    zs = sorted({(b, d) for _, b, _, d in boxes})
    if len(xs) != 3 or len(zs) != 3 or set(boxes) != {(a, b, c, d) for a, c in xs for b, d in zs}:
        return None
    # Stock heightfields overlap at seams (~2 m); reject gaps or nested spans.
    if any(not (a[0] < b[0] <= a[1] < b[1]) for spans in (xs, zs) for a, b in zip(spans, spans[1:])):
        return None
    return xs[0][0], zs[0][0], xs[-1][1], zs[-1][1]


def _timeline_target(value, slider_end, duration):
    # Native FindPointAtPosition receives float32, then multiplies in double.
    normalized = _FLOAT32.unpack(_FLOAT32.pack(value / slider_end))[0]
    return round(min(1.0, max(0.0, normalized)) * duration)


def format_time(ms):
    return replay_time(ms)


class _TimelineSlider(QSlider):
    """Preview mouse scrubs independently of the platform's native press policy."""

    def __init__(self):
        super().__init__(Qt.Horizontal)
        self._mouse_offset = 0

    def _geometry(self):
        option = QStyleOptionSlider()
        self.initStyleOption(option)
        style = self.style()
        groove = style.subControlRect(QStyle.CC_Slider, option, QStyle.SC_SliderGroove, self)
        handle = style.subControlRect(QStyle.CC_Slider, option, QStyle.SC_SliderHandle, self)
        return option, groove, handle

    def _move_scrub(self, x):
        option, groove, handle = self._geometry()
        span = groove.width() - handle.width()
        if span > 0:
            offset = x - self._mouse_offset - groove.x() - (handle.width() - 1) // 2
            self.setSliderPosition(QStyle.sliderValueFromPosition(self.minimum(), self.maximum(), offset,
                                                                 span, option.upsideDown))

    def mousePressEvent(self, event):
        if event.button() != Qt.LeftButton:
            event.ignore()
            return
        _, _, handle = self._geometry()
        point = event.position().toPoint()
        on_handle = handle.contains(point)
        self._mouse_offset = point.x() - handle.center().x() if on_handle else 0
        self.setSliderDown(True)
        if not on_handle:
            self._move_scrub(point.x())
        event.accept()

    def mouseMoveEvent(self, event):
        if self.isSliderDown() and event.buttons() & Qt.LeftButton:
            self._move_scrub(event.position().toPoint().x())
        event.accept()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self.isSliderDown():
            self.setSliderDown(False)
            event.accept()
        else:
            event.ignore()


class _LoadResult(QObject):
    staged = Signal(str, object)
    ready = Signal(object, str)
    progress = Signal(str, int)


class _SeekSceneResult(QObject):
    ready = Signal(object, object, str)


class _SeekScene(QRunnable):
    def __init__(self, streams, checkpoint, target, selected):
        super().__init__()
        self.streams, self.checkpoint, self.target = streams, checkpoint, target
        self.selected = selected
        self.cancel = Event()
        self.result = _SeekSceneResult()

    def run(self):
        scene, error = None, ''
        try:
            scene = ScenePlayback(self.streams, self.checkpoint, track_visual_poses=True,
                                  track_projectiles=True)
            scene.select_trail_unit(self.selected)
            scene.advance(self.target, cancelled=self.cancel.is_set)
        except InterruptedError:
            return
        except ValueError as exc:
            scene, error = None, str(exc)
        if not self.cancel.is_set():
            self.result.ready.emit(self, scene, error)


def _stock_building_source():
    """Fingerprint the two local files used by the merged Suwalki loaders."""
    try:
        root = _addressables(None)
        if root is None:
            return None
        bundles = tuple((root / 'PC').glob('mapresources_assets_all_*.bundle'))
        if len(bundles) != 1:
            return None
        stamps = []
        for file in (root.parents[1] / 'data.unity3d', bundles[0]):
            path = file.resolve(strict=True)
            stat = path.stat()
            stamps.append((path, stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns))
        return tuple(stamps)
    except OSError:
        return None


class _MergedBuildingCache:
    """One installation generation; immutable mesh bytes only, no Qt or replay state."""

    _BYTE_LIMIT = 128 * 1024 * 1024

    def __init__(self):
        self.source = None
        self.layers = {}
        self.size = 0

    def _set_source(self, source):
        if source != self.source:
            self.source = source
            self.layers.clear()
            self.size = 0

    def load(self, loader):
        source = _stock_building_source()
        self._set_source(source)
        if source is None:
            return loader()
        if loader in self.layers:
            return self.layers[loader]
        layer = loader()
        current = _stock_building_source()
        self._set_source(current)
        if layer is not None and source == current:
            size = len(layer.vertices) + len(layer.indices)
            if (draw := getattr(layer, 'draw_mesh', None)) is not None:
                size += len(draw.vertices) + len(draw.indices)
            if size <= self._BYTE_LIMIT - self.size:
                self.layers[loader] = layer
                self.size += size
        return layer


_CONFIRMED_CONFIGURATION_NAMES = {
    'Armors': '3e8fffba7e65e0e11651dc8c3659c894599202b998129626e7c03677169efc53',
    'Mobility': 'f8816385ea92fab522ef36e376b0772d4d68486267e652cdd4cf3d196dee2610',
    'Sensors': '4eb956986086ad855d1fbdbaa8adab0081a10760a1918872d72389c22acf2e47',
    'Abilities': 'df373c5b0423e4e23ee3aba066fb8605227193a5e097f9d245042010e9f3e145',
}


def _shell_parameters(rows):
    return {row['Id']: {'TrajectoryType': row['TrajectoryType'], 'MuzzleVelocity': row.get('MuzzleVelocity')}
            for row in rows if type(row.get('Id')) is int and type(row.get('TrajectoryType')) is int}


def _confirmed_ammo_tables(resource_dir):
    from badata.data.data_manager import FILE_NAMES
    from badata.data.data_snapshot import read_database_snapshot

    try:
        _, tables, manifest = read_database_snapshot(resource_dir, FILE_NAMES)
        if manifest.get('raw_sha256') != _CONFIRMED_AMMO_DATABASE:
            return None
        if any(manifest['tables'][name]['sha256'] != digest for name, digest in _CONFIRMED_AMMO_TABLES.items()):
            return None
    except (OSError, ValueError, LookupError, TypeError):
        return None
    verified = {name: tables[name] for name in _CONFIRMED_AMMO_TABLES}
    verified.update({name: tables[name] for name, digest in _CONFIRMED_CONFIGURATION_NAMES.items()
                     if name in tables and manifest['tables'].get(name, {}).get('sha256') == digest})
    return verified


def _suwalki_garrison_placements(static_groups):
    # The stock shared-instance loaders use this same conversion on the raw pose.
    poses = {}
    anchors = {}
    for key, (_, _, raw) in _read_placements('Suwalki').items():
        anchors[key] = raw[:3]
        try:
            pose = _instance_pose(raw)
        except ValueError:
            continue  # This source pose cannot produce a shared model row.
        poses.setdefault(pose, []).append(key)
    rows = {}
    for i, (_, *pose) in enumerate(row for group in static_groups for row in group):
        rows.setdefault(tuple(pose), []).append(i)
    return ({keys[0]: rows[pose][0] for pose, keys in poses.items()
             if len(keys) == 1 and len(rows.get(pose, ())) == 1}, anchors)


def _fa_visual_stock_tables(resource_dir, catalog):
    """Resolve model donors without authorizing the stock replay ammo path."""
    if catalog.version != FA_0914_VERSION:
        return _confirmed_ammo_tables(resource_dir)
    from badata.data.data_manager import FILE_NAMES
    from badata.data.data_snapshot import read_database_snapshot

    try:
        _, base, manifest = read_database_snapshot(resource_dir, FILE_NAMES)
    except (OSError, ValueError, LookupError, TypeError):
        return None
    if matches_fa_0914_database(manifest) and catalog.stock_tables == base:
        return catalog.stock_tables
    return None


def _fa_stock_visual_aliases(aliases, fa_tables, stock_tables, indexes):
    """Accept a stock visual assembly only when the matched FA data selects it too."""
    from badata.replay.replay_stock_prefab_mesh import _default_mounts, _group, _key

    def indexed(tables):
        return tuple(_group(tables[name], column) for name, column in (
            ('Units', 'Id'), ('TurretUnits', 'UnitId'), ('Turrets', 'Id'),
            ('Modifications', 'UnitId'), ('Options', 'ModificationId'),
        ))

    if not indexes:
        try:
            indexes.extend((indexed(fa_tables), indexed(stock_tables)))
        except (KeyError, TypeError):
            return {}
    fa_units, *fa_mounts = indexes[0]
    stock_units, *stock_mounts = indexes[1]

    def signature(uid, units, mounts):
        unit, = units[uid]
        return (unit['Type'], _key(unit['ModelFileName']), unit['IsUnitModification'],
                tuple((mount['Id'], mount.get('ModelFileName'))
                      for mount in _default_mounts(uid, *mounts)))

    result = {}
    for uid, alias in aliases.items():
        try:
            if signature(uid, fa_units, fa_mounts) == signature(alias, stock_units, stock_mounts):
                result[uid] = alias
        except (KeyError, ValueError, AttributeError, TypeError):
            continue  # Missing or ambiguous visual configuration: keep the verified body-only path.
    return result


def _confirmed_ammo_resolver(resource_dir):
    from badata.replay.replay_unit_ammo import build_fixed_stock_ammo_resolver

    return build_fixed_stock_ammo_resolver(_confirmed_ammo_tables(resource_dir))


def _spotting_ground_origin(geometry, unit, building_id, eye):
    if building_id is not None:
        anchor = geometry.building_anchor(building_id)
        if anchor is None:
            return None
        x, y, z = anchor
    else:
        x, y, z = unit.position
    if not (0 < x < 9000 and 0 < z < 9000 and isfinite(y)):
        return None
    height = geometry.ground_at(x, z)
    if height is None or not isfinite(height):
        return None
    if building_id is not None:
        # A verified placement can sit below the terrain sample at its anchor.
        y = max(y, height)
    elif abs(y - height) > 5:
        return None
    return x, y + eye, z


def _spotting_schedule(streams, coverage, cancelled):
    """Merge the coarse grid with recorded building-link events and probe times."""
    from badata.replay.replay_scene import iter_entity_events
    from badata.replay.replay_transport import creation_container

    primary = set(range(0, coverage, 1000)) | {coverage}
    for ms, code, rows in iter_entity_events(streams.session, until_ms=coverage, buildings=False,
                                             record_boundaries=True):
        if cancelled():
            raise InterruptedError
        if ((code in (0x32, 0x33) and rows.container_kind == 2 and rows.container_id is not None)
                or (code in (0xcb, 0xd2) and any(row.type_name == 'Unit' and
                    creation_container(row.custom_data)[0] == 2 for row in rows))):
            primary.add(ms)
    schedule = [(t, True) for t in primary]
    probe_step_ms = 100
    schedule.extend((t, False) for t in range(probe_step_ms, coverage, probe_step_ms) if t not in primary)
    return sorted(schedule)


def _spotting_frame_units(cursor, units, occupants):
    located = {unit.net_id for unit in units}
    yield from units
    for net_id, building_id, payload in cursor.building_occupant_creations():
        if net_id not in located and occupants.get(net_id) == building_id:
            yield SceneUnit(net_id, (), None, payload)  # Identity only; the exact building supplies position.


def _build_stock_spotting(resource_dir, streams, history, coverage, sides, scene, *, cancelled, diagnostics,
                          checkpoint_joins=None, smoke_ready=None):
    """Preload conditional ground and aviation contacts on the verified replay/map."""
    diagnostics['status'] = 'unsupported_inputs'
    if not (resource_dir and history and sides and type(coverage) is int and 0 < coverage <= 7_000_000):
        return None
    from badata.data.data_manager import FILE_NAMES
    from badata.data.data_snapshot import read_database_snapshot
    from badata.replay.replay_loadout_identity import build_replay_loadout_identities
    from badata.replay.replay_spotting_air import build_air_spotting_resolver, plane_band
    from badata.replay.replay_spotting_estimate import SpottingPathCost, SpottingUnit, build_spotting_timeline
    from badata.replay.replay_spotting_exposure import build_exposure_model
    from badata.replay.replay_spotting_geometry import build_spotting_geometry
    from badata.replay.replay_spotting_identity import join_checkpoint_units
    from badata.replay.replay_spotting_infantry import build_infantry_spotting_resolver
    from badata.replay.replay_spotting_smoke import build_smoke_model

    diagnostics['status'] = 'catalog_unavailable'

    _, tables, manifest = read_database_snapshot(resource_dir, FILE_NAMES)
    signatures = dict(_CONFIRMED_AMMO_TABLES)
    signatures.update(Abilities='df373c5b0423e4e23ee3aba066fb8605227193a5e097f9d245042010e9f3e145',
                      UnitAbilities='701804b840badb2bc394288d068aac0c6d1c721a145b511ada4316d7d36b07f6')
    signatures.update(SensorUnits='9756d7e2883cb158fdf27857f1fcdc52a3e9e68b4a578b40c214ac584ed30578',
                      Sensors='4eb956986086ad855d1fbdbaa8adab0081a10760a1918872d72389c22acf2e47')
    if (manifest.get('raw_sha256') != _CONFIRMED_AMMO_DATABASE
            or any(manifest['tables'][name]['sha256'] != digest for name, digest in signatures.items())):
        return None
    units, sensors, links = {}, {}, {}
    for rows, key, group in ((tables['Units'], 'Id', units), (tables['Sensors'], 'Id', sensors),
                             (tables['SensorUnits'], 'UnitId', links)):
        for row in rows:
            group.setdefault(row.get(key), []).append(row)
    modified = {row.get('UnitId') for row in tables['Modifications']}
    catalog = {}
    for uid, rows in units.items():
        if type(uid) is not int or len(rows) != 1 or uid in modified or rows[0].get('Type') not in (2, 4, 8):
            continue
        stealth, model_height = rows[0].get('Stealth'), rows[0].get('Height')
        choices = links.get(uid, ())
        if len(choices) != 1:
            continue
        matches = sensors.get(choices[0].get('SensorId'), ())
        if len(matches) != 1 or matches[0].get('IsDefault') is not True:
            continue
        optics = tuple(matches[0].get(field) for field in ('OpticsGround', 'OpticsLowAltitude', 'OpticsHighAltitude'))
        if (all(type(value) in (int, float) and isfinite(value) and value >= 0
                for value in (*optics, stealth, model_height)) and stealth > 0 and model_height > 0):
            eye_offset = (3.0 if rows[0]['Type'] == 2 and model_height < 2 else model_height) * 0.5
            catalog[uid] = optics, stealth, eye_offset
    if not catalog or cancelled():
        return None

    air_profile = build_air_spotting_resolver(tables)
    infantry_profile = build_infantry_spotting_resolver(tables)
    infantry_ids = {row.get('Id') for row in tables['Units'] if row.get('Type') == 2}
    loadout_identities = build_replay_loadout_identities(streams, cancelled=cancelled)
    diagnostics.update(catalog_profiles=len(catalog), air_profile_lives=0, air_samples=0,
                       configured_ground_lives=0, status='geometry_unavailable')
    geometry = build_spotting_geometry(scene, streams=streams, cancelled=cancelled)
    diagnostics['status'] = 'smoke_unavailable'
    smoke = build_smoke_model(streams, tables, history, ground_at=geometry.ground_at, cancelled=cancelled)
    if smoke is None:
        return None
    diagnostics['smoke_coverage'] = asdict(smoke.coverage)
    if smoke_ready is not None:
        smoke_ready(smoke)
    # Missing proxy inputs cannot be interpreted as a clear LOS or empty contacts.
    if not geometry.has_terrain:
        diagnostics['status'] = 'terrain_unavailable'
        return None
    diagnostics['status'] = 'exposure_unavailable'
    exposure = build_exposure_model(streams, tables, history, cancelled=cancelled)
    if exposure is None:
        return None
    diagnostics.update(status='scanning', unknown_exposure=0, path_checks=0,
                       unknown_buildings=0, blocked_buildings=0, unknown_terrain=0, unknown_smoke=0)

    def total_cost_at(ms):
        smoke_frame = smoke.at(ms)
        building_cache = {}

        def total_cost(observer, target):
            a, b = observer.position, target.position
            diagnostics['path_checks'] += 1
            pair = (min(observer.net_id, target.net_id), max(observer.net_id, target.net_id))
            if pair not in building_cache:
                building_cache[pair] = geometry.building_clear(
                    ms, a, b, observer_building_id=observer.building_id, target_building_id=target.building_id)
            clear = building_cache[pair]
            if clear is False:
                diagnostics['blocked_buildings'] += 1
                return False
            candidate_reason = None
            if clear is None:
                diagnostics['unknown_buildings'] += 1
                terrain_clear = geometry.terrain_clear(a, b)
                if terrain_clear is not True:
                    diagnostics['unknown_terrain'] += terrain_clear is None
                    return terrain_clear
                candidate_reason = 'building_los_unknown'
            if target.aircraft == 'plane':
                return SpottingPathCost(floor(dist(a, b)) + 1.0, candidate_reason=candidate_reason)
            smoke_cost = smoke_frame.cost(a, b)
            if smoke_cost is None:
                diagnostics['unknown_smoke'] += 1
                return None
            terrain_cost = geometry.terrain_cost(a, b)
            if terrain_cost is None:
                diagnostics['unknown_terrain'] += 1
                return None
            return SpottingPathCost(terrain_cost + smoke_cost, terrain_cost, smoke_cost, candidate_reason)
        return total_cost

    def frames():
        cursor = ScenePlayback(streams, 0)
        checkpoints = iter(sorted({point.time_ms for point, _ in streams.snapshots
                                   if 0 < point.time_ms <= coverage})) if checkpoint_joins is not None else iter(())
        checkpoint = next(checkpoints, None)
        previous_bands = {}
        airborne_lives = set()
        configured_ground_lives = set()
        probes = []
        for ms, primary in _spotting_schedule(streams, coverage, cancelled):
            if cancelled():
                raise InterruptedError
            while checkpoint is not None and checkpoint <= ms:
                uninterrupted = cursor.advance(checkpoint)
                try:
                    restored = ScenePlayback(streams, checkpoint)
                    checkpoint_joins[checkpoint] = join_checkpoint_units(
                        history, checkpoint, tuple(_spotting_frame_units(cursor, uninterrupted, cursor.building_occupants())),
                        tuple(_spotting_frame_units(restored, restored.advance(checkpoint), restored.building_occupants())),
                        ambiguous_ids=restored.checkpoint_identity_ambiguities())
                except (ReplayError, ValueError):
                    pass  # A failed snapshot cannot provide spotting provenance.
                checkpoint = next(checkpoints, None)
            current_units = cursor.advance(ms)
            occupants = cursor.building_occupants()
            transported = cursor.transport_links()
            frame = []
            bands = {}
            for unit in _spotting_frame_units(cursor, current_units, occupants):
                if unit.net_id in transported:
                    continue
                life = history.lifetime_key(unit.net_id, ms)
                if life is None:
                    continue
                try:
                    uid = creation_unit_id(unit.custom_data)
                except ReplayError:
                    continue
                owner = _creation_owner(unit.custom_data)
                side = sides.get(owner)
                if side not in ('Alpha', 'Bravo'):
                    continue
                identity = loadout_identities.get(life)
                bound = (identity is not None and not identity.conflicted and identity.unit_id == uid
                         and identity.player_id == owner)
                building_id = occupants.get(unit.net_id)
                if uid in infantry_ids:
                    if identity is not None and not bound:
                        continue
                    profile = infantry_profile(uid, identity.option_ids if bound else None)
                    if profile is None:
                        continue
                    eye = (3.0 if profile.model_height < 2 else profile.model_height) * 0.5
                    point = _spotting_ground_origin(geometry, unit, building_id, eye)
                    if point is not None:
                        frame.append(SpottingUnit(unit.net_id, point, side, profile.optics, profile.stealth,
                                                  target_band='ground', radar=profile.radar,
                                                  radar_possible=profile.radar_possible, ordinary=True,
                                                  life=life[1], building_id=building_id))
                        if bound:
                            configured_ground_lives.add(life)
                    continue
                if building_id is not None:
                    continue
                x, y, z = unit.position
                if not (0 < x < 9000 and 0 < z < 9000 and isfinite(y)):
                    continue
                height = geometry.ground_at(x, z)
                if height is None:
                    continue
                agl = y - height
                resolved = air_profile(uid, identity.option_ids if bound else None)
                legacy = catalog.get(uid)
                if abs(agl) <= 5:
                    if bound:
                        # Exact recorded loadout takes precedence over the stock default profile.
                        # Never fall back when a selected configuration is ambiguous.
                        if resolved is None or resolved.aircraft == 'plane':
                            continue
                        optics, stealth = resolved.optics, resolved.stealth
                        model_height = resolved.model_height
                        eye_offset = (3.0 if resolved.unit_type == 2 and model_height < 2 else model_height) * 0.5
                        radar, radar_possible = resolved.radar, resolved.radar_possible
                        configured_ground_lives.add(life)
                    elif legacy is not None:
                        optics, stealth, eye_offset = legacy
                        radar, radar_possible = (1.0, 1.0), None
                    else:
                        continue
                    frame.append(SpottingUnit(unit.net_id, (x, y + eye_offset, z), side, optics, stealth,
                                              target_band='ground', radar=radar, radar_possible=radar_possible,
                                              ordinary=True, life=life[1]))
                    continue
                if agl <= 5 or not bound or resolved is None or resolved.aircraft is None:
                    continue
                aviation = resolved
                if aviation.aircraft == 'plane':
                    band = plane_band(agl, previous_bands.get(life))
                    bands[life] = band
                    eye_offset = 0.0
                else:
                    band = 'low'
                    eye_offset = aviation.model_height * 0.5
                if band is None:
                    continue
                if primary:
                    airborne_lives.add(life)
                    diagnostics['air_samples'] += 1
                frame.append(SpottingUnit(unit.net_id, (x, y + eye_offset, z), side,
                                          aviation.optics, aviation.stealth, target_band=band,
                                          radar=aviation.radar, radar_possible=aviation.radar_possible,
                                           ordinary=True, life=life[1], aircraft=aviation.aircraft))
            if not primary:
                factors = exposure.preview(ms, frame)
                probes.append((ms, tuple(replace(unit, exposure=factors.get((unit.net_id, unit.life)))
                                         for unit in frame), total_cost_at(ms)))
                continue
            previous_bands = bands
            diagnostics['air_profile_lives'] = len(airborne_lives)
            diagnostics['configured_ground_lives'] = len(configured_ground_lives)
            factors = exposure.advance(ms, frame)
            diagnostics['unknown_exposure'] += sum((unit.net_id, unit.life) not in factors for unit in frame)
            batch, probes = probes, []
            yield ms, tuple(replace(unit, exposure=factors.get((unit.net_id, unit.life))) for unit in frame), batch

    timeline = build_spotting_timeline(frames(), total_cost_at=total_cost_at, commit_contacts=exposure.commit,
                                       radius=1500., air_radius=6000., max_gap_ms=1500,
                                       cancelled=cancelled, diagnostics=diagnostics)
    diagnostics['status'] = ('timeline_unavailable' if timeline is None else
                             'ready' if geometry.has_buildings else 'partial_geometry')
    return timeline


_FA_SPOTTING_RELEASES = {
    '0.9.12': (None, 'bcf7f8efd09e269d43b863f6a11bf85debe491f0584bb9fb94746727d53fe151'),
    '0.9.13': (512, '26748db8102c031349f88c6fa89bb27c9ca231d0f6cd68883c9d42a7c136ae1f'),
    FA_0914_VERSION: (FA_0914_BUILD, FA_0914_RUNTIME_SHA256),
}


def _build_fa_catalog_spotting(catalog, resource_dir, streams, history, coverage, sides, scene, *,
                               cancelled, diagnostics, checkpoint_joins):
    """Screen catalog candidates in all directions; never reconstruct FA contacts."""
    from badata.data.data_manager import FILE_NAMES
    from badata.data.data_snapshot import read_database_snapshot
    from badata.data.mod_data import apply_mod_tables
    from badata.replay.replay_loadout_identity import build_replay_loadout_identities
    from badata.replay.replay_fa_visuals import (_PACKAGE, _PACKAGE_LIMIT, _RUNTIME, _RUNTIME_LIMIT,
                                   _manifest_json, _regular_file, _verified_file)
    from badata.replay.replay_spotting_air import build_air_spotting_resolver, plane_band
    from badata.replay.replay_spotting_estimate import SpottingPathCost, SpottingUnit, build_spotting_timeline
    from badata.replay.replay_spotting_geometry import build_spotting_geometry
    from badata.replay.replay_spotting_identity import join_checkpoint_units
    from badata.replay.replay_spotting_infantry import build_ground_vehicle_spotting_resolver, build_infantry_spotting_resolver

    if not (resource_dir and sides and type(coverage) is int and 0 < coverage <= 7_000_000):
        diagnostics['status'] = 'unsupported_inputs'
        return None
    diagnostics['status'] = 'catalog_unavailable'
    mod_root = catalog.root.resolve(strict=True)
    root = mod_root.parent.parent
    if mod_root != root / 'UserData/FreedomArrow':
        return None
    package = _manifest_json(_regular_file(root, _PACKAGE, _PACKAGE_LIMIT), _PACKAGE_LIMIT)
    hashes = package.get('sha256')
    version = getattr(catalog, 'version', '0.9.12')
    if version not in _FA_SPOTTING_RELEASES:
        return None
    build, expected_runtime = _FA_SPOTTING_RELEASES[version]
    quiet_rule = version in ('0.9.13', FA_0914_VERSION)
    if (package.get('label') != f'Freedom Arrow {version}'
            or type(package.get('build')) is not int or (build is not None and package['build'] != build)
            or package['build'] <= 0 or not isinstance(hashes, dict)):
        return None
    _, runtime_digest = _verified_file(root, hashes, _RUNTIME, _RUNTIME_LIMIT)
    if runtime_digest != expected_runtime:
        return None
    cap_path, cap_digest = _verified_file(root, hashes, 'UserData/FreedomArrow/spotting-caps.json', 65536)
    if version == FA_0914_VERSION:
        if cap_digest != 'b2fb6b9e665ffb4965a9c4db05b2b208e93582702c88f67cf51768ba43e28850':
            return None
        channel_path, digest = _verified_file(root, hashes, 'UserData/FreedomArrow/channel.json', 65536)
        channel = _manifest_json(channel_path, 65536, digest)
        if (channel.get('package_version') != version or channel.get('channel') != 'live'
                or channel.get('spotting') != 'vanilla'):
            return None
        diagnostics.update(fa_build=build, fa_spotting='vanilla', fa_candidate_only=True)
    cap_rows = _manifest_json(cap_path, 65536, cap_digest).get('OpticsGroundCaps')
    if not isinstance(cap_rows, dict) or not cap_rows:
        return None
    ground_caps = {}
    for key, value in cap_rows.items():
        optics = float(key)
        if (not isfinite(optics) or optics < 0 or optics in ground_caps or type(value) not in (int, float)
                or not isfinite(value) or value < 0):
            return None
        ground_caps[optics] = value
    constants = mod_root / 'constants'
    if constants.resolve(strict=True) != constants:
        return None
    for filename in ('units.json', 'sensors.json', 'sensor_units.json', 'modifications.json',
                     'options.json', 'unit_abilities.json', 'abilities.json'):
        if cancelled():
            raise InterruptedError
        path = constants / filename
        relative = path.relative_to(root).as_posix()
        if filename == 'units.json' or relative in hashes or path.exists() or path.is_symlink():
            _verified_file(root, hashes, relative, 8 * 1024 * 1024)
    _, base, manifest = read_database_snapshot(resource_dir, FILE_NAMES)
    verified_database = (matches_fa_0914_database(manifest) if version == FA_0914_VERSION
                         else manifest.get('raw_sha256') == _CONFIRMED_AMMO_DATABASE)
    if version == FA_0914_VERSION and not verified_database:
        diagnostics['error'] = 'FA 0.9.14 base database mismatch'
        return None
    tables = apply_mod_tables(base, mod_root)
    needed = ('Units', 'Sensors', 'SensorUnits', 'Modifications', 'Options', 'UnitAbilities', 'Abilities')
    if any(name not in tables or tables[name] != catalog.tables.get(name) for name in needed):
        return None
    diagnostics['source'] = 'verified_fa_catalog'

    resolvers = {
        2: build_infantry_spotting_resolver(tables),
        4: build_ground_vehicle_spotting_resolver(tables),
        8: build_air_spotting_resolver(tables),
    }
    resolvers[16] = resolvers[8]
    unit_counts = Counter(row.get('Id') for row in tables['Units'])
    types = {row['Id']: row['Type'] for row in tables['Units']
             if type(row.get('Id')) is int and unit_counts[row['Id']] == 1 and row.get('Type') in resolvers}
    if not types:
        return None
    helicopter_optics = None
    try:
        from badata.replay.replay_spotting_fa_heli import build_helicopter_optics_resolver
        heli_path, heli_hash = _verified_file(root, hashes, 'UserData/FreedomArrow/helicopter-range.json', 131072)
        if heli_hash != '0b4e4c4ff62d354a8340bc7ed814ba16367e172e3e33f09ed0a0ed400cd3f468':
            raise ValueError('Unverified FA helicopter optics config')
        helicopter_optics = build_helicopter_optics_resolver(_manifest_json(heli_path, 131072, heli_hash), tables)
    except (OSError, ValueError, LookupError, TypeError) as exc:
        diagnostics['fa_heli_optics_error'] = f'{type(exc).__name__}: {exc}'
    diagnostics['fa_heli_optics'] = helicopter_optics is not None
    loadout_identities = build_replay_loadout_identities(streams, cancelled=cancelled)
    diagnostics['status'] = 'terrain_unavailable'
    geometry = build_spotting_geometry(scene, streams=streams, cancelled=cancelled)
    if not geometry.has_terrain:
        return None

    exposure = None
    diagnostics['fa_exposure'] = 'unverified'
    if (quiet_rule or package['build'] == 499) and verified_database:
        from badata.replay.replay_spotting_exposure import build_exposure_model
        try:
            detection_path, detection_hash = _verified_file(
                root, hashes, 'UserData/FreedomArrow/detection-config.json', 65536)
            if detection_hash != 'a08956a1bfc04c46a06a80095caceda3683181db3e62ff068b040343cdc0f14c':
                raise ValueError('Unverified FA detection config')
            detection = _manifest_json(detection_path, 65536, detection_hash)
            for filename in ('weapons.json', 'ammunitions.json', 'turrets.json', 'turret_units.json',
                             'turret_weapons.json', 'weapon_ammunitions.json', 'squad_members.json', 'squad_weapons.json'):
                relative = f'UserData/FreedomArrow/constants/{filename}'
                path = root / relative
                if relative in hashes or path.exists() or path.is_symlink():
                    _verified_file(root, hashes, relative, 8 * 1024 * 1024)
            required = ('Weapons', 'Ammunitions', 'Turrets', 'TurretUnits', 'TurretWeapons',
                        'WeaponAmmunitions', 'SquadMembers', 'SquadWeapons')
            if any(name not in tables or tables[name] != catalog.tables.get(name) for name in required):
                raise ValueError('FA weapon catalog mismatch')
            # FA writes the cap and both penalties. The native second-grid
            # decay and the replay timing of a spot remain model assumptions.
            spotted = detection['SpottedPenalty']
            if spotted != detection['SpottedPenaltyBuildings']:
                raise ValueError('Unsupported FA spotted penalty split')
            exposure = build_exposure_model(streams, tables, history, cancelled=cancelled,
                                            identities=loadout_identities, freedom_catalog=catalog,
                                            cap=detection['MaxFlashValue'], decay=0.15, period_ms=1000,
                                            spotted_penalty=spotted, fa_quiet=quiet_rule)
            if quiet_rule:
                diagnostics['fa_quiet_ms'] = 10000
            diagnostics['fa_exposure'] = 'firing_and_modeled_spotted'
        except InterruptedError:
            raise
        except (OSError, ValueError, LookupError, TypeError, ReplayError) as exc:
            diagnostics['fa_exposure_error'] = f'{type(exc).__name__}: {exc}'

    diagnostics.update(air_samples=0, air_profile_lives=0, air_radius=12000.)

    def frames():
        cursor = ScenePlayback(streams, 0)
        points = iter(sorted({p.time_ms for p, _ in streams.snapshots if 0 < p.time_ms <= coverage}))
        seed = next(points, None)
        previous_bands, air_lives = {}, set()
        probes = []
        for ms, primary in _spotting_schedule(streams, coverage, cancelled):
            if cancelled():
                raise InterruptedError
            while seed is not None and seed <= ms:
                uninterrupted = cursor.advance(seed)
                try:
                    restored = ScenePlayback(streams, seed)
                    checkpoint_joins[seed] = join_checkpoint_units(
                        history, seed, tuple(_spotting_frame_units(cursor, uninterrupted, cursor.building_occupants())),
                        tuple(_spotting_frame_units(restored, restored.advance(seed), restored.building_occupants())),
                        ambiguous_ids=restored.checkpoint_identity_ambiguities())
                except (ReplayError, ValueError):
                    pass
                seed = next(points, None)
            units = cursor.advance(ms)
            occupants = cursor.building_occupants()
            transported = cursor.transport_links()
            bands, frame = {}, []
            for unit in _spotting_frame_units(cursor, units, occupants):
                if unit.net_id in transported or (life := history.lifetime_key(unit.net_id, ms)) is None:
                    continue
                try:
                    uid = creation_unit_id(unit.custom_data)
                except ReplayError:
                    continue
                owner = _creation_owner(unit.custom_data)
                side = sides.get(owner)
                if side not in ('Alpha', 'Bravo'):
                    continue
                unit_type = types.get(uid)
                building_id = occupants.get(unit.net_id)
                if unit_type is None or (building_id is not None and unit_type != 2):
                    continue
                identity = loadout_identities.get(life)
                if identity is not None and (identity.conflicted or identity.unit_id != uid or identity.player_id != owner):
                    continue
                # Aircraft may use a unique marked catalog default for missing option evidence.
                # It is a scenario assumption, never proof of a match's chosen loadout.
                profile = resolvers[unit_type](uid, identity.option_ids if identity is not None else None)
                if profile is None:
                    continue
                eye = profile.model_height * 0.5
                aircraft, band = profile.aircraft, 'ground'
                if aircraft is not None:
                    x, y, z = unit.position
                    height = geometry.ground_at(x, z)
                    if height is None or not (isfinite(height) and isfinite(y)) or y < height - 5.:
                        continue
                    agl = y - height
                    if aircraft == 'plane' and agl <= 5.:
                        continue
                    # The AGL proxy classifies planes only. FA helicopters can
                    # skim the terrain without switching to a ground target.
                    band = plane_band(agl, previous_bands.get(life)) if aircraft == 'plane' else 'low'
                    if band is None:
                        continue
                    bands[life] = band
                    point = (x, y, z) if aircraft == 'plane' else (x, max(y, height) + eye, z)
                    if primary:
                        air_lives.add(life)
                        diagnostics['air_samples'] += 1
                if aircraft is None:
                    point = _spotting_ground_origin(geometry, unit, building_id, eye)
                if point is not None:
                    frame.append(SpottingUnit(unit.net_id, point, side, profile.optics, profile.stealth,
                                              target_band=band, exposure=1., ordinary=True, life=life[1],
                                              building_id=building_id, aircraft=aircraft, unit_type=unit_type,
                                              radar=profile.radar, radar_possible=profile.radar_possible,
                                              helicopter_optics=helicopter_optics(profile) if helicopter_optics else None))
            if exposure is not None:
                factors = exposure.advance(ms, frame) if primary else exposure.preview(ms, frame)
                frame = [replace(unit, exposure=factors.get((unit.net_id, unit.life))) for unit in frame]
            if primary:
                previous_bands = bands
                diagnostics['air_profile_lives'] = len(air_lives)
                batch, probes = probes, []
                yield ms, frame, batch
            else:
                probes.append((ms, frame, total_cost_at(ms)))

    def total_cost_at(ms):
        def cost(observer, target):
            a, b = observer.position, target.position
            distance = dist(a, b)
            # The verified FA hook exempts aircraft by class.
            cap = ground_caps.get(observer.optics[0], 0.)
            if version == '0.9.13' and target.target_band == 'ground' and distance > 1.5 * observer.optics[0]:
                return None
            if target.unit_type not in (8, 16) and 0 < cap < distance:
                return None
            if geometry.terrain_clear(a, b) is not True:
                return None
            buildings = geometry.building_clear(
                ms, a, b, observer_building_id=observer.building_id, target_building_id=target.building_id)
            if buildings is False:
                return None
            return SpottingPathCost(distance, candidate_reason='fa_catalog_only',
                                    exposure_modeled=exposure is not None,
                                    allow_modeled_feedback=exposure is not None and buildings is True)
        return cost

    # FA catalog high optics can exceed 6000 even before radar. This is a
    # bounded XZ search window, not a sensor or engine limit.
    timeline = build_spotting_timeline(frames(), total_cost_at=total_cost_at,
                                      commit_contacts=exposure.commit if exposure is not None else None,
                                      radius=1500., air_radius=12000.,
                                      max_gap_ms=1500, cancelled=cancelled, diagnostics=diagnostics)
    diagnostics['status'] = 'catalog_candidate' if timeline is not None else 'timeline_unavailable'
    return timeline


@dataclass(frozen=True)
class StaticScene:
    terrain: tuple = ()
    forest_visibility: bytes | tuple | None = ()
    vegetation_layer: object = None
    instance_groups: tuple = ((),) * 8
    intact_buildings: tuple | None = None
    construction: tuple = (None, None)
    panel_d3: tuple | None = None
    panel_d2: tuple = ()
    cyrillic_remnants: tuple = ()
    garrison_placements: tuple | None = None
    warnings: tuple = ()


def read_static_scene(scene, ground, tiles, *, cancelled, merged_buildings=None, replay=False, progress=None) -> StaticScene:
    """Collect the same registered surfaces and intact buildings for both 3D viewers."""
    if merged_buildings is None:
        merged_buildings = _MergedBuildingCache()
    terrain = tuple(ground)
    vegetation_layer = panel_d3 = None
    forest_visibility = panel_d2 = ()
    warnings, cyrillic_remnants = [], []
    construction = [None, None]
    instance_groups = ((),) * 8
    intact_loaders = {'frontiers': ('Frontiers', read_frontiers_building_instances),
                      'dam': ('Dam', read_dam_building_instances),
                      'airbase': ('Airbase', read_airbase_building_instances),
                      'ruda': ('Ruda', read_ruda_building_instances),
                      'ignalina powerplant': ('Ignalina Powerplant', read_ignalina_powerplant_building_instances),
                      'kaliningrad': ('Kaliningrad', read_kaliningrad_building_instances),
                      'narva': ('Narva', read_narva_building_instances),
                      'oil refinery': ('Oil refinery', read_oil_refinery_building_instances)}
    intact_buildings = None
    garrison_placements = None
    try:
        key = (scene or '').casefold()
        if progress:
            progress('forest', 0, 0)
        ground_cover = _suwalki_ground_cover(key, ground)
        if ground and len(ground) == len(tiles):
            try:
                forest_visibility = read_forest_visibility(scene, cancelled=cancelled)
            except (OSError, ValueError, ImportError, RuntimeError, LookupError, AttributeError,
                    TypeError, OverflowError, EOFError, StructError, MemoryError) as exc:
                warnings.append(tr('本机林地视野影响区不可用：{exc}').format(exc=exc))
            if cancelled():
                raise InterruptedError
        if terrain:
            if progress:
                progress('roads', 0, 0)
            try:
                scenery_errors = []
                clip_options = {'suwalki_land_clip': ground_cover} if ground_cover is not None else {}
                terrain += tuple((mesh.vertices, mesh.indices, mesh.bounds, surface)
                                 for mesh, surface in read_stock_scenery(
                                     scene, on_error=scenery_errors.append, **clip_options))
                if scenery_errors:
                    warnings.extend(
                        tr('部分本机场景网格不可用：{detail}').format(detail=detail) for detail in scenery_errors)
                elif ground_cover is not None:
                    from .replay_suwalki_surface import cut_suwalki_airport_overlap
                    terrain = cut_suwalki_airport_overlap(terrain)
            except (OSError, ValueError, ImportError, RuntimeError, LookupError, AttributeError, TypeError,
                    EOFError, StructError) as exc:
                warnings.append(tr('本机场景网格不可用：{exc}').format(exc=exc))
            if cancelled():
                raise InterruptedError
            if ground_cover is not None or (key == 'river' and len(ground) == 9):
                try:
                    if key == 'river':
                        report = read_stock_river_water_diagnostic()
                        surfaces = (report.draw_input,) if report is not None else ()
                    else:
                        surfaces = read_stock_water_draw_inputs(scene)
                    terrain += tuple((*water_geometry(surface), 'nominalWater') for surface in surfaces)
                except (OSError, ValueError, ImportError, RuntimeError, LookupError, AttributeError,
                        TypeError, OverflowError, EOFError, StructError) as exc:
                    warnings.append(tr('本机静态水面网格不可用：{exc}').format(exc=exc))
            if ground and len(ground) == len(tiles):
                if progress:
                    progress('vegetation', 0, 0)
                try:
                    vegetation_layer = read_vegetation_layer(
                        scene, ground=tiles, faceted=True,
                        cancelled=cancelled, prepack=True, progress=progress)
                except InterruptedError:
                    raise
                except (OSError, ValueError, ImportError, RuntimeError, LookupError, AttributeError,
                        TypeError, OverflowError, EOFError, StructError, MemoryError) as exc:
                    warnings.append(tr('本机可漫游植被不可用：{exc}').format(exc=exc))
                if cancelled():
                    raise InterruptedError
                if vegetation_layer is None and (ground_cover is not None or (key == 'river' and len(ground) == 9)):
                    try:
                        vegetation = (read_stock_river_vegetation_preview() if key == 'river'
                                      else read_stock_vegetation_preview(scene))
                        if vegetation is not None:
                            terrain += ((vegetation.vertices, vegetation.indices, vegetation.bounds,
                                         'vegetationPreview'),)
                    except (OSError, ValueError, ImportError, RuntimeError, LookupError, AttributeError,
                            TypeError, OverflowError, EOFError, StructError) as exc:
                        warnings.append(tr('本机局部植被网格不可用：{exc}').format(exc=exc))
            if key == 'suwalki':
                layers = (('塔台', read_air_control_tower_preview),
                          ('农场建筑', read_suwalki_farm_layer),
                          ('大型农场建筑 LOD1', read_suwalki_large_barn_layer),
                          ('机场及工业建筑', read_suwalki_service_building_layer),
                          ('商业建筑', read_suwalki_commercial_layer))
                instances = (('城区砖楼', read_suwalki_brick_instances),
                             ('城区板楼', read_suwalki_panel_instances),
                             ('VApp 建筑', read_suwalki_vapp_instances),
                             ('VOO 建筑', read_suwalki_voo_instances),
                             ('VBig 建筑', read_suwalki_vbig_instances),
                             ('商业枢纽', read_suwalki_commercial_hub_instances),
                             ('补充建筑', read_suwalki_additional_building_instances),
                             ('其余建筑', read_suwalki_remaining_building_instances))
                batches = len(layers) + len(instances) + 1  # Includes the intact construction site.
                for index, (label, loader) in enumerate(layers):
                    if cancelled():
                        raise InterruptedError
                    if progress:
                        progress('buildings', index, batches)
                    try:
                        layer = merged_buildings.load(loader)
                        if layer is not None:
                            entry = layer.vertices, layer.indices, layer.bounds, 'buildingPreview'
                            draw = getattr(layer, 'draw_mesh', None)
                            ranges = getattr(layer, 'draw_ranges', None)
                            if draw is not None or ranges is not None:
                                entry += (draw, ranges, getattr(layer, 'pick_ranges', None))
                            terrain += (entry,)
                        else:
                            warnings.append(tr('缺少本机{label}静态模型。').format(label=tr(label)))
                    except (OSError, ValueError, ImportError, RuntimeError, LookupError, AttributeError,
                            TypeError, EOFError, StructError, StopIteration) as exc:
                        warnings.append(tr('本机{label}静态模型不可用：{exc}').format(label=tr(label), exc=exc))
                groups = []
                for index, (label, loader) in enumerate(instances, len(layers)):
                    if cancelled():
                        raise InterruptedError
                    if progress:
                        progress('buildings', index, batches)
                    group = ()
                    try:
                        group = loader() or ()
                        if not group:
                            warnings.append(tr('缺少本机{label}静态模型。').format(label=tr(label)))
                    except (OSError, ValueError, ImportError, RuntimeError, LookupError, AttributeError,
                            TypeError, EOFError, StructError, StopIteration) as exc:
                        warnings.append(tr('本机{label}静态模型不可用：{exc}').format(label=tr(label), exc=exc))
                    groups.append(group)
                instance_groups = tuple(groups)
                if replay and instance_groups[1]:
                    try:
                        panel_d3 = read_city_panel_d3_instance()
                    except (OSError, ValueError, ImportError, RuntimeError, LookupError, AttributeError,
                            TypeError, EOFError, StructError, StopIteration) as exc:
                        warnings.append(tr('本机板楼 D3 模型不可用：{exc}').format(exc=exc))
                    try:
                        panel_d2 = read_city_panel_d2_instances() or ()
                    except (OSError, ValueError, ImportError, RuntimeError, LookupError, AttributeError,
                            TypeError, EOFError, StructError, StopIteration) as exc:
                        warnings.append(tr('本机板楼 D2 模型不可用：{exc}').format(exc=exc))
                    try:
                        panel_1_d2 = read_city_panel_1_d2_instance()
                        if panel_1_d2 is not None:
                            panel_d2 += (panel_1_d2,)
                    except (OSError, ValueError, ImportError, RuntimeError, LookupError, AttributeError,
                            TypeError, EOFError, StructError, StopIteration) as exc:
                        warnings.append(tr('本机一型板楼 D2 模型不可用：{exc}').format(exc=exc))
                    for slot in (1, 2):
                        try:
                            row = read_cyrillic_panel_remnant_instance(slot=slot)
                            if row is not None:
                                cyrillic_remnants.append((slot, row))
                        except (OSError, ValueError, ImportError, RuntimeError, LookupError, AttributeError,
                                TypeError, EOFError, StructError, StopIteration) as exc:
                            warnings.append(tr('本机前缀板楼 D{variant} 模型不可用：{exc}').format(variant=slot + 1, exc=exc))
                if progress:
                    progress('buildings', batches - 1, batches)
                for damaged in ((False, True) if replay else (False,)):
                    try:
                        construction[damaged] = read_construction_2_preview(damaged=damaged)
                    except (OSError, ValueError, ImportError, RuntimeError, LookupError, AttributeError,
                            TypeError, EOFError, StructError, StopIteration) as exc:
                        form = 'D3' if damaged else '完好'
                        warnings.append(tr('本机施工建筑{form}模型不可用：{exc}').format(form=tr(form), exc=exc))
                if progress:
                    progress('buildings', batches, batches)
                if replay:
                    try:
                        static_groups = (*instance_groups[:2],
                                         (construction[0][1:],) if construction[0] is not None else (),
                                         *instance_groups[2:])
                        garrison_placements = _suwalki_garrison_placements(static_groups)
                    except (OSError, ValueError, ImportError, RuntimeError, LookupError, AttributeError,
                            TypeError, EOFError, StructError) as exc:
                        warnings.append(tr('本机驻军建筑定位不可用：{exc}').format(exc=exc))
            if cancelled():
                raise InterruptedError
            registration = intact_loaders.get(key)
            if progress and key != 'suwalki':
                progress('buildings', 0, 0)
            if registration is not None or key in ADDITIONAL_BUILDING_MAPS:
                label = registration[0] if registration is not None else scene
                try:
                    instances, skipped = (registration[1](ground) if registration is not None
                                          else read_additional_building_instances(key, ground))
                    intact_buildings = label, instances, skipped
                    if not instances:
                        warnings.append(tr('缺少本机 {label} 建筑模型。').format(label=label))
                except (OSError, ValueError, ImportError, RuntimeError, LookupError, AttributeError,
                        TypeError, EOFError, StructError, StopIteration) as exc:
                    warnings.append(tr('本机 {label} 建筑模型不可用：{exc}').format(label=label, exc=exc))
    except InterruptedError:
        raise
    except (OSError, ValueError, ImportError, RuntimeError, LookupError, AttributeError, TypeError,
            EOFError, StructError) as exc:
        warnings.append(tr('本机 3D 资源读取失败：{exc}').format(exc=exc))
    return StaticScene(terrain, forest_visibility, vegetation_layer, instance_groups, intact_buildings,
                       tuple(construction), panel_d3, panel_d2, tuple(cyrillic_remnants),
                       garrison_placements, tuple(warnings))


class _LoadReplay(QRunnable):
    def __init__(self, path, merged_buildings=None, *, projectile_ammunition=(), ammo_resource_dir=None,
                 shell_ammunition=None, preload_index=False, unit_categories=None, mod_catalog=None,
                 replay_stock_tables=None, mod_paths=()):
        super().__init__()
        self.path = path
        self.projectile_ammunition = projectile_ammunition
        self.ammo_resource_dir = ammo_resource_dir
        self.shell_ammunition = shell_ammunition or {}
        self.preload_index = preload_index
        self.unit_categories = dict(unit_categories or {})
        self.mod_catalog = mod_catalog
        self.replay_stock_tables = replay_stock_tables
        self.mod_paths = tuple(mod_paths)
        self.cancel = Event()
        self.merged_buildings = merged_buildings if merged_buildings is not None else _MergedBuildingCache()
        self.result = _LoadResult()

    @building_preview_read()
    def run(self):
        try:
            self._publish_replay()
        except InterruptedError as exc:
            if not self.cancel.is_set():
                self.result.ready.emit(None, str(exc))
        except (OSError, ValueError, RuntimeError, TypeError, LookupError, AttributeError,
                ImportError, EOFError, StructError, OverflowError, MemoryError) as exc:
            if not self.cancel.is_set():
                self.result.ready.emit(None, str(exc))

    def _publish_replay(self):
        began = perf_counter()
        timed = began
        timings = {}

        def mark(stage):
            nonlocal timed
            now = perf_counter()
            timings[stage] = now - timed
            timed = now

        def publish(stage, **payload):
            if not self.cancel.is_set():
                self.result.staged.emit(stage, (payload, dict(timings)))

        if self.cancel.is_set():
            return
        try:
            replay_confirmed = False
            if self.preload_index:
                source = Path(self.path)
                before = source.stat()
                data, streams, replay_confirmed = read_playback(self.path, verified_candidate=_CONFIRMED_AMMO_REPLAY)
                digest = hashlib.sha256()
                with source.open('rb') as stream:
                    while chunk := stream.read(1024 * 1024):
                        if self.cancel.is_set():
                            return
                        digest.update(chunk)
                after = source.stat()
                if (before.st_ino != after.st_ino or before.st_size != after.st_size
                        or before.st_mtime_ns != after.st_mtime_ns or before.st_ctime_ns != after.st_ctime_ns):
                    raise OSError('Replay changed during loading')
                self.analytics_digest = digest.hexdigest()
            else:
                data, streams = read_playback(self.path)
        except (ReplayError, OSError) as exc:
            self.result.ready.emit(None, str(exc))
        else:
            if self.cancel.is_set():
                return
            from badata.replay.replay_mod_catalog import resolve_fa_compatibility
            compatibility = resolve_fa_compatibility(
                data, self.mod_catalog, self.replay_stock_tables, self.mod_paths)
            replay_catalog, display_catalog = compatibility.exact, compatibility.display
            catalog_args = {'replay_catalog': replay_catalog} if replay_catalog is not None else {}
            stock_tables = None
            if (replay_confirmed and self.ammo_resource_dir is not None
                    and data.freedom_match is None and not data.has_freedom_sidecar):
                self.ammo_resource_dir = confirmed_stock_resource_dir(self.ammo_resource_dir)
                stock_tables = _confirmed_ammo_tables(self.ammo_resource_dir)
                # No data from the active generation may stand in for a missing pinned row.
                catalog_args['confirmed_stock'] = stock_tables or {}
                self.projectile_ammunition = (stock_tables or {}).get('Ammunitions', ())
                self.shell_ammunition = _shell_parameters(self.projectile_ammunition)
                self.unit_categories = {row['Id']: row['CategoryType'] for row in (stock_tables or {}).get('Units', ())
                                        if type(row.get('Id')) is int and type(row.get('CategoryType')) is int}
            if compatibility.replay and replay_catalog is None:
                catalog_args['fa_display_note'] = compatibility.summary(get_language() == 'en')
                catalog_args['excluded_fa_ids'] = compatibility.excluded_ids
            mark('archive')
            self.result.progress.emit('scene', -1)
            bounds = None
            scene_error = ''
            if streams is not None:
                try:
                    issues = []
                    invalid = {}
                    extent = measure_scene(streams, on_stream_error=issues.append,
                                           on_checkpoint_error=invalid.__setitem__)
                    if invalid:
                        streams = replace(streams,
                                          snapshots=tuple((point, raw) for point, raw in streams.snapshots
                                                          if point.time_ms not in invalid),
                                          resume_offsets=tuple((ms, offset) for ms, offset in streams.resume_offsets
                                                               if ms not in invalid))
                        data = replace(data, checkpoints=tuple(
                            replace(point, stream_message_index=None) if point.time_ms in invalid else point
                            for point in data.checkpoints), warnings=(*data.warnings, *(
                            tr('检查点 {ms} ms 无法还原实体：{exc}').format(ms=ms, exc=exc) for ms, exc in sorted(invalid.items()))))
                    if issues:
                        scene_error = str(issues[0])
                    if extent is not None:
                        bounds = ReplayBounds(*extent)
                except (ValueError, OSError) as exc:
                    # Viewport measurement is not required to consume the stream.
                    # The playback cursor reports actual scene errors when due.
                    scene_error = str(exc)
            if self.cancel.is_set():
                return
            self.result.progress.emit('assets', -1)
            stock_map = None
            try:
                stock_map = read_stock_map(data.map_scene)
            except (OSError, ValueError, ImportError, RuntimeError, LookupError, AttributeError, TypeError,
                    EOFError, StructError) as exc:
                data = replace(data, warnings=(*data.warnings, tr('本机小地图底图读取失败：{exc}').format(exc=exc)))
            if stock_map is not None:
                extent = bounds or ReplayBounds(0, 0, stock_map.width, stock_map.depth)
                bounds = ReplayBounds(min(0, extent.x_min), min(0, extent.y_min),
                                      max(stock_map.width, extent.x_max), max(stock_map.depth, extent.y_max))
            mark('scene_and_map')
            publish('base', data=data, streams=streams, bounds=bounds, scene_error=scene_error, stock_map=stock_map,
                    **catalog_args)
            observed_ids = None
            if display_catalog is not None and streams is not None and not self.cancel.is_set():
                try:
                    from badata.replay.replay_fa_artwork import borrowed_icons, read_fa_artwork
                    observed_ids = set(iter_replay_unit_ids(streams))
                    if self.cancel.is_set():
                        return
                    artwork = read_fa_artwork(display_catalog, observed_ids)
                except (OSError, ValueError, RuntimeError, ImportError):
                    artwork = {}
                if artwork and replay_catalog is None:
                    icons = borrowed_icons(display_catalog, observed_ids, artwork)
                    catalog_args['borrowed_artwork'] = icons
                    publish('borrowed_artwork', icons=icons)
                elif artwork:
                    catalog_args['replay_artwork'] = artwork
                    publish('artwork', artwork=artwork)
            if self.cancel.is_set():
                return
            colliders, slots = {}, {}
            if bounds is not None and streams is not None:
                # Registered colliders use world coordinates, not minimap pixels.
                try:
                    colliders, slots = read_building_layers(data.map_scene)
                except (OSError, ValueError, ImportError, RuntimeError, LookupError, AttributeError, TypeError,
                        EOFError, StructError) as exc:
                    data = replace(data, warnings=(*data.warnings, tr('本机建筑叠层不可用：{exc}').format(exc=exc)))
            scenery = StaticScene()
            terrain, meshes = (), {}
            skipped_ground = 0
            shell_ground = []
            infantry_ids = frozenset()
            intact_buildings = garrison_placements = None
            if streams is not None:
                ground, tiles = [], ()
                try:
                    tiles = tuple(read_stock_terrain(data.map_scene))
                    for index, tile in enumerate(tiles, start=1):
                        try:
                            ground.append(terrain_mesh(tile, center_x=4500, center_z=4500))
                            shell_ground.append(tile)
                        except (ValueError, TypeError, OverflowError) as exc:
                            skipped_ground += 1
                            data = replace(data, warnings=(*data.warnings, tr('本机第 {index} 块 3D 地形不可用：{exc}').format(index=index, exc=exc)))
                    terrain = tuple(ground)
                except InterruptedError:
                    return
                except (OSError, ValueError, ImportError, RuntimeError, LookupError, AttributeError,
                        TypeError, EOFError, StructError) as exc:
                    data = replace(data, warnings=(*data.warnings, tr('本机 3D 地形读取失败：{exc}').format(exc=exc)))
                if self.cancel.is_set():
                    return
                mark('terrain')
                publish('terrain', assets3d=(terrain, {}), shell_ground=tuple(shell_ground))
                if stock_tables is not None:
                    unit_counts = Counter(row['Id'] for row in stock_tables['Units'])
                    infantry_ids = frozenset(row['Id'] for row in stock_tables['Units']
                                             if row['Type'] == 2 and unit_counts[row['Id']] == 1)
                if display_catalog is not None:
                    rows = display_catalog.tables['Units']
                    counts = Counter(row['Id'] for row in rows)
                    infantry_ids = frozenset(row['Id'] for row in rows if row.get('Type') == 2 and counts[row['Id']] == 1)

                visuals = None
                fa_visual_stock_tables = None
                fa_visual_indexes = []  # Same table snapshots for preview and full model groups.
                fa_stock_visual_cache = {}
                mod_mesh_cache = {}
                native_cache = {}

                def read_unit_meshes(keys, errors):
                    nonlocal visuals, observed_ids, fa_visual_stock_tables
                    from badata.replay.replay_stock_prefab_mesh import STOCK_ARTWORK_MODEL_KEYS, read_pinned_stock_artwork

                    if display_catalog is None:
                        artwork_keys = (STOCK_ARTWORK_MODEL_KEYS
                                        if data.freedom_match is None and not data.has_freedom_sidecar else None)
                        return read_stock_unit_meshes(keys, on_error=errors.append, prefer_low_lod=True,
                                                      cancelled=self.cancel.is_set, stock_tables=stock_tables,
                                                      artwork_model_keys=artwork_keys)
                    from badata.replay.replay_mod_models import stock_body_aliases
                    from badata.replay.replay_stock_prefab_mesh import read_stock_prefab_meshes
                    from badata.replay.replay_fa_visuals import resolve_fa_visuals, native_meshes
                    from badata.replay.replay_fa_mesh import load_fa_mesh
                    if visuals is None:
                        if observed_ids is None:
                            observed_ids = set(iter_replay_unit_ids(streams))
                        visuals = resolve_fa_visuals(display_catalog, observed_ids | keys)
                    result = native_meshes(display_catalog, keys, native_cache, self.cancel.is_set, errors.append)
                    keys = set(keys) - result.keys()
                    if not keys:
                        return result
                    aliases = stock_body_aliases(keys, display_catalog, excluded=visuals.declared_ids)
                    if aliases and self.ammo_resource_dir is not None:
                        if fa_visual_stock_tables is None:
                            fa_visual_stock_tables = _fa_visual_stock_tables(self.ammo_resource_dir, display_catalog) or {}
                        if fa_visual_stock_tables:
                            visual_aliases = _fa_stock_visual_aliases(aliases, display_catalog.tables,
                                                                      fa_visual_stock_tables, fa_visual_indexes)
                            uncached = set(visual_aliases.values()) - fa_stock_visual_cache.keys()
                            if uncached and not self.cancel.is_set():
                                authored = read_stock_prefab_meshes(uncached, fa_visual_stock_tables,
                                                                   on_error=errors.append, cancelled=self.cancel.is_set)
                                fa_stock_visual_cache.update((alias, authored.get(alias)) for alias in uncached)
                            result.update((uid, mesh) for uid, alias in visual_aliases.items()
                                          if (mesh := fa_stock_visual_cache.get(alias)) is not None)
                    body_aliases = {uid: alias for uid, alias in aliases.items() if uid not in result}
                    meshes = read_stock_unit_meshes(set(body_aliases.values()), on_error=errors.append,
                                                   prefer_low_lod=True, cancelled=self.cancel.is_set)
                    result.update((uid, meshes[alias]) for uid, alias in body_aliases.items() if alias in meshes)
                    eligible = ((keys & STOCK_ARTWORK_MODEL_KEYS.keys()) - visuals.declared_ids
                                - result.keys() - compatibility.excluded_ids)
                    if eligible:
                        matched_rows = [row for row in display_catalog.tables['Units'] if row['Id'] in eligible]
                        counts = Counter(row['Id'] for row in matched_rows)
                        artwork_keys = {row['Id']: row.get('ModelFileName') for row in matched_rows
                                        if counts[row['Id']] == 1}
                        result.update(read_pinned_stock_artwork(eligible, artwork_keys, on_error=errors.append,
                                                               cancelled=self.cancel.is_set))
                    for uid in sorted(keys & visuals.recipes.keys()):
                        if self.cancel.is_set():
                            break
                        recipe = visuals.recipes[uid]
                        if uid not in mod_mesh_cache:
                            mod_mesh_cache[uid] = load_fa_mesh(
                                display_catalog.root, recipe.path.name, sha256=recipe.sha256,
                                scale=recipe.scale, yaw=recipe.yaw, assembled_snapshot=True)
                        model = mod_mesh_cache[uid]
                        if model is not None:
                            result[uid] = model
                    return result

                preview_mesh_errors = []
                try:
                    initial_keys = set()
                    try:
                        preview_units = ScenePlayback(streams, 0).advance(0)
                        if not preview_units:
                            # Early checkpoints can still precede the deployment of any units.
                            for checkpoint in sorted({point.time_ms for point, _ in streams.snapshots
                                                      if point.time_ms > 0})[:2]:
                                if self.cancel.is_set():
                                    return
                                preview_units = ScenePlayback(streams, checkpoint).advance(checkpoint)
                                if preview_units:
                                    break
                    except (ValueError, OSError):
                        preview_units = ()  # Preview cannot prevent loading the remaining assets.
                    for unit in preview_units:
                        try:
                            unit_id = creation_unit_id(unit.custom_data)
                        except (ValueError, TypeError):
                            continue
                        if unit_id is not None and unit_id not in infantry_ids:
                            initial_keys.add(unit_id)
                    if initial_keys:
                        meshes = read_unit_meshes(initial_keys, preview_mesh_errors)
                except InterruptedError:
                    return
                except (OSError, ValueError, ImportError, RuntimeError, LookupError, AttributeError, TypeError,
                        EOFError, StructError) as exc:
                    preview_mesh_errors.append(str(exc))
                if infantry_ids and not self.cancel.is_set():
                    try:
                        from badata.replay.replay_infantry_mesh import read_stock_shared_infantry_mesh

                        shared_infantry = read_stock_shared_infantry_mesh(cancelled=self.cancel.is_set)
                        if shared_infantry is not None:
                            meshes[SHARED_INFANTRY_KEY] = shared_infantry
                    except InterruptedError:
                        return
                    except (OSError, ValueError, ImportError, RuntimeError, LookupError, AttributeError,
                            TypeError, EOFError, StructError, ArithmeticError) as exc:
                        preview_mesh_errors.append(str(exc))
                if self.cancel.is_set():
                    return
                mark('initial_models')
                if meshes:
                    publish('models', assets3d=(terrain, dict(meshes)), infantry_ids=infantry_ids)
                try:
                    scenery = read_static_scene(data.map_scene, ground, tiles, cancelled=self.cancel.is_set,
                                                merged_buildings=self.merged_buildings, replay=True)
                except InterruptedError:
                    return
                if scenery.warnings:
                    data = replace(data, warnings=(*data.warnings, *scenery.warnings))
                terrain = scenery.terrain
                garrison_placements = scenery.garrison_placements
                intact_buildings = scenery.intact_buildings
                if data.freedom_match is not None and garrison_placements is None and not self.cancel.is_set():
                    try:
                        # Resolve only the exact building IDs recorded by the replay.
                        # Map origins do not imply a matching rendered building row.
                        if intact_buildings is not None:
                            garrison_placements = getattr(intact_buildings[1], 'garrison_placements', None)
                        if garrison_placements is None:
                            anchors = {uid: origin[:3] for uid, origin in read_building_origins(data.map_scene).items()}
                            if anchors:
                                garrison_placements = None, anchors
                    except (OSError, ValueError, ImportError, RuntimeError, LookupError, AttributeError,
                            TypeError, EOFError, StructError) as exc:
                        data = replace(data, warnings=(*data.warnings, tr('本机驻军建筑定位不可用：{exc}').format(exc=exc)))
                if self.cancel.is_set():
                    return
                mesh_errors = []
                try:
                    unit_ids = set(observed_ids) if observed_ids is not None else set(iter_replay_unit_ids(streams))
                    if SHARED_INFANTRY_KEY in meshes:
                        unit_ids.difference_update(infantry_ids)
                    full_meshes = read_unit_meshes(unit_ids, mesh_errors)
                    meshes = {**meshes, **full_meshes}
                except InterruptedError:
                    return
                except (OSError, ValueError, ImportError, RuntimeError, LookupError, AttributeError, TypeError,
                        EOFError, StructError) as exc:
                    mesh_errors.append(str(exc))
                fa_visual_indexes.clear()
                if preview_mesh_errors or mesh_errors:
                    data = replace(data, warnings=(*data.warnings, *(
                        tr('部分本机单位模型不可用：{detail}').format(detail=detail)
                        for detail in dict.fromkeys((*preview_mesh_errors, *mesh_errors)))))
            forest_visibility, vegetation_layer = scenery.forest_visibility, scenery.vegetation_layer
            (brick_instances, panel_instances, vapp_instances, voo_instances, vbig_instances,
             hub_instances, extra_instances, remaining_instances) = scenery.instance_groups
            panel_d3, panel_d2 = scenery.panel_d3, scenery.panel_d2
            construction, cyrillic_remnants = scenery.construction, scenery.cyrillic_remnants
            projectile_models, projectile_ammo_keys = {}, {}
            if streams is not None and terrain and self.projectile_ammunition:
                from badata.replay.replay_projectile_models import projectile_model_keys, read_stock_projectile_models
                projectile_ammo_keys = projectile_model_keys(self.projectile_ammunition)
                if projectile_ammo_keys:
                    projectile_models = read_stock_projectile_models(set(projectile_ammo_keys.values()))
            if self.cancel.is_set():
                return
            mark('scenery_and_models')
            publish('details', data=data, scene_error=scene_error, colliders=colliders, remnant_slots=slots,
                    assets3d=(terrain, meshes), forest_visibility=forest_visibility, infantry_ids=infantry_ids,
                    brick_instances=brick_instances, panel_instances=panel_instances,
                    panel_d3=panel_d3, panel_d2=panel_d2, cyrillic_remnants=tuple(cyrillic_remnants),
                    construction=tuple(construction), vapp_instances=vapp_instances, voo_instances=voo_instances,
                    vbig_instances=vbig_instances, hub_instances=hub_instances, extra_instances=extra_instances,
                    remaining_instances=remaining_instances, skipped_ground=skipped_ground,
                     garrison_placements=garrison_placements,
                    intact_buildings=intact_buildings, vegetation_layer=vegetation_layer,
                    shell_ground=tuple(shell_ground), projectile_models=(projectile_models, projectile_ammo_keys))
            if replay_confirmed and self.ammo_resource_dir is not None:
                self.result.progress.emit('stock', -1)
            stock_aoe_ammunition = {row['Id']: row for row in stock_tables['Ammunitions']
                                    if type(row.get('Id')) is int} if stock_tables else {}
            firing_index = shell_flights = None
            index_error = preview_error = ''
            if self.preload_index and streams is not None:
                from badata.replay.replay_live_health import build_firing_index

                extent_ms = data.coverage_end_ms
                last_percent = -2

                def report_index_progress(elapsed_ms):
                    nonlocal last_percent
                    percent = int(max(0, min(99, elapsed_ms * 100 // extent_ms))) if extent_ms else -1
                    if percent > last_percent and not self.cancel.is_set():
                        last_percent = percent
                        self.result.progress.emit('index', percent)

                report_index_progress(0)
                try:
                    if replay_catalog is not None:
                        from badata.replay.replay_unit_ammo import build_freedom_ammo_resolver

                        resolver = build_freedom_ammo_resolver(replay_catalog)
                    else:
                        from badata.replay.replay_unit_ammo import build_fixed_stock_ammo_resolver

                        resolver = build_fixed_stock_ammo_resolver(stock_tables)
                    firing_index = build_firing_index(
                        streams, cancelled=self.cancel.is_set, fixed_stock_ammo_resolver=resolver,
                        progress=report_index_progress, include_verified_missile_births=replay_confirmed,
                    )
                except InterruptedError:
                    return
                except (ValueError, OSError) as exc:
                    index_error = str(exc) or tr('无法读取弹药索引。')
                if (firing_index is not None and self.shell_ammunition and getattr(data, 'freedom_match', None) is None
                        and not self.cancel.is_set()):
                    self.result.progress.emit('preview', -1)
                    try:
                        shell_flights = build_shell_flights(firing_index, self.shell_ammunition, shell_ground,
                                                          cancelled=self.cancel.is_set)
                    except InterruptedError:
                        return
                    except (ValueError, OSError) as exc:
                        preview_error = str(exc)
            if self.cancel.is_set():
                return
            mark('firing_and_shells')
            self.result.progress.emit('events', -1)
            events_error = ''
            events_index = None
            replay_id = None
            try:
                events_index = build_event_index(data, streams, cancelled=self.cancel.is_set)
            except InterruptedError:
                return
            except (ValueError, OSError) as exc:
                events_error = str(exc)
            if self.cancel.is_set():
                return
            try:
                replay_id = self.analytics_digest if self.preload_index else replay_identity(self.path)
            except OSError:
                pass  # Disable persistent review rather than binding it to the filename.
            if self.cancel.is_set():
                return
            mark('events_and_identity')
            points, footprints = (), ()
            if streams is not None and getattr(data, 'stock_network_mission', False):
                from badata.replay.replay_stock_objective_assets import load_stock_objective_geometry
                uids = recorded_objective_uids(streams, cancelled=self.cancel.is_set)
                if uids and not self.cancel.is_set():
                    points, footprints = load_stock_objective_geometry(data.map_scene, None, uids)
            if streams is not None and not points:
                points = objective_points(data.map_scene, replay_id)
                footprints = objective_footprints(data.map_scene, replay_id) if points else ()
            fa_seed = None
            if streams is not None and not points and replay_catalog is not None and not self.cancel.is_set():
                from badata.replay.replay_stock_objective_assets import load_fa_objective_geometry
                points, footprints = load_fa_objective_geometry(data, replay_catalog)
                if points:
                    fa_seed = data.freedom_own.objective_seed
            objective_index = None
            if points:
                objective_index = build_objective_index(streams, (row[0] for row in points),
                                                        cancelled=self.cancel.is_set, replay_id=replay_id, fa_seed=fa_seed)
            objective_estimate = None
            objective_team_sides = dict(fa_seed[2] if fa_seed else objective_recorded_team_sides(data.map_scene, replay_id))
            if objective_index is not None and not objective_team_sides and not self.cancel.is_set():
                try:
                    from badata.replay.replay_objective_estimate import build_objective_estimate, objective_team_evidence
                    evidence = objective_team_evidence(streams, dict(data.player_sides), self.cancel.is_set)
                    objective_team_sides = evidence[0]
                    objective_estimate = build_objective_estimate(streams, data.map_scene, replay_id, objective_index,
                                                                   player_sides=dict(data.player_sides),
                                                                   unit_categories=self.unit_categories,
                                                                   cancelled=self.cancel.is_set, team_evidence=evidence)
                except (ImportError, OSError, ReplayError, RuntimeError, ValueError, TypeError, LookupError, OverflowError):
                    pass  # Optional estimates must not suppress recorded ownership.
            rings = dict(footprints) if objective_index is not None else {}
            objective_layout = tuple((uid, name, x, z, _terrain_height(shell_ground, x, z), ring,
                                      _objective_segments(ring, shell_ground) if ring else ())
                                     for uid, name, x, z in points if objective_index is not None
                                     for ring in (rings.get(uid, ()),))
            if self.cancel.is_set():
                return
            mark('objectives')
            unit_history = None
            if streams is not None:
                self.result.progress.emit('unit-history', -1)
                try:
                    unit_history = build_unit_history(streams, firing_index, cancelled=self.cancel.is_set)
                except InterruptedError:
                    return
                except (OSError, ValueError):
                    pass
            if self.cancel.is_set():
                return
            mark('unit_history')
            publish('indices', firing_index=firing_index, stock_aoe_ammunition=stock_aoe_ammunition,
                    configuration_tables=replay_catalog.tables if replay_catalog is not None else stock_tables,
                    shell_flights=(shell_flights or ShellFlights()) if self.preload_index else None,
                    index_error=index_error, preview_error=preview_error,
                    events_index=events_index, events_error=events_error, replay_id=replay_id,
                    unit_history=unit_history, objective_index=objective_index, objective_layout=objective_layout,
                    objective_estimate=objective_estimate, objective_team_sides=objective_team_sides)
            spotting = None
            smoke_model = None

            def publish_smoke(model):
                nonlocal smoke_model
                smoke_model = model
                publish('smoke', smoke=model)

            spotting_diagnostics = {'status': 'replay_unverified', 'source': 'unverified'}
            spotting_checkpoint_lives = {}
            fa_candidate = (data.freedom_match is not None and replay_catalog is not None
                            and replay_catalog.version in _FA_SPOTTING_RELEASES and replay_catalog.root is not None)
            if data.freedom_match is not None:
                spotting_diagnostics.update(status='unsupported_inputs' if fa_candidate else 'freedom_unsupported',
                                            source='freedom')
            elif replay_confirmed:
                spotting_diagnostics.update(status='unsupported_inputs', source='verified_stock')
            if (fa_candidate or spotting_diagnostics['source'] == 'verified_stock') and streams is not None and unit_history is not None:
                self.result.progress.emit('spotting', -1)
                started = perf_counter()
                try:
                    if fa_candidate:
                        spotting = _build_fa_catalog_spotting(
                            replay_catalog, self.ammo_resource_dir, streams, unit_history, data.coverage_end_ms,
                            dict(data.player_sides), data.map_scene, cancelled=self.cancel.is_set,
                            diagnostics=spotting_diagnostics, checkpoint_joins=spotting_checkpoint_lives)
                    else:
                        spotting = _build_stock_spotting(
                            self.ammo_resource_dir, streams, unit_history, data.coverage_end_ms,
                            dict(data.player_sides), data.map_scene, cancelled=self.cancel.is_set,
                            diagnostics=spotting_diagnostics, checkpoint_joins=spotting_checkpoint_lives,
                            smoke_ready=publish_smoke)
                except InterruptedError:
                    return
                except (ImportError, OSError, ReplayError, RuntimeError, ValueError, TypeError,
                        LookupError, OverflowError, MemoryError) as exc:
                    spotting_diagnostics['error'] = f'{type(exc).__name__}: {exc}'
                finally:
                    spotting_diagnostics['worker_seconds'] = perf_counter() - started
            if self.cancel.is_set():
                return
            mark('spotting')
            timings['worker_total'] = perf_counter() - began
            publish('timings')
            self.result.ready.emit(dict(
                data=data, streams=streams, bounds=bounds, scene_error=scene_error,
                stock_map=stock_map, colliders=colliders, remnant_slots=slots,
                assets3d=(terrain, meshes), forest_visibility=forest_visibility, infantry_ids=infantry_ids,
                brick_instances=brick_instances, panel_instances=panel_instances,
                panel_d3=panel_d3, panel_d2=panel_d2, cyrillic_remnants=tuple(cyrillic_remnants),
                construction=tuple(construction), vapp_instances=vapp_instances, voo_instances=voo_instances,
                vbig_instances=vbig_instances, hub_instances=hub_instances, extra_instances=extra_instances,
                remaining_instances=remaining_instances, skipped_ground=skipped_ground,
                garrison_placements=garrison_placements,
                intact_buildings=intact_buildings, vegetation_layer=vegetation_layer,
                shell_ground=tuple(shell_ground), projectile_models=(projectile_models, projectile_ammo_keys),
                firing_index=firing_index, stock_aoe_ammunition=stock_aoe_ammunition,
                configuration_tables=replay_catalog.tables if replay_catalog is not None else stock_tables,
                shell_flights=(shell_flights or ShellFlights()) if self.preload_index else None,
                index_error=index_error, preview_error=preview_error,
                events_index=events_index, events_error=events_error, replay_id=replay_id,
                unit_history=unit_history, objective_index=objective_index, objective_layout=objective_layout,
                objective_estimate=objective_estimate, objective_team_sides=objective_team_sides, spotting=spotting, spotting_diagnostics=spotting_diagnostics,
                smoke=smoke_model,
                spotting_checkpoint_lives=spotting_checkpoint_lives if spotting is not None else None,
                **catalog_args,
            ), '')


class _LoadShellFlights(QRunnable):
    def __init__(self, streams, ammunition, terrain, fixed_stock_ammo_resolver=None):
        super().__init__()
        self.streams, self.ammunition, self.terrain = streams, ammunition, terrain
        self.fixed_stock_ammo_resolver = fixed_stock_ammo_resolver
        self.cancel = Event()
        self.result = _LoadResult()
        self.token = object()

    def run(self):
        from badata.replay.replay_live_health import build_firing_index
        try:
            index = build_firing_index(self.streams, cancelled=self.cancel.is_set,
                                       fixed_stock_ammo_resolver=self.fixed_stock_ammo_resolver)
        except InterruptedError:
            return
        except (ValueError, OSError) as exc:
            if not self.cancel.is_set():
                self.result.ready.emit((self.token, ShellFlights(), None), str(exc))
            return
        try:
            flights = build_shell_flights(index, self.ammunition, self.terrain, cancelled=self.cancel.is_set)
        except InterruptedError:
            return
        except (ValueError, OSError) as exc:
            if not self.cancel.is_set():
                self.result.ready.emit((self.token, ShellFlights(), index), str(exc))
        else:
            if not self.cancel.is_set():
                self.result.ready.emit((self.token, flights, index), '')


class _ReplayViewport(QWidget):
    """Stack a small QWidget over the QQuickWidget's composited scene."""

    def __init__(self):
        super().__init__()
        self.overlay = QWidget(self)
        self.overlay.setAttribute(Qt.WidgetAttribute.WA_NoMousePropagation)
        layout = QVBoxLayout(self.overlay)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.minimap = ReplaySensorWidget(self.overlay, compact=True)
        self.minimap_button = QPushButton(self.overlay)
        self.minimap_button.setCheckable(True)
        self.minimap_button.setAutoDefault(False)
        self.minimap_button.setChecked(True)
        self.minimap_button.toggled.connect(self.place_minimap)
        layout.addWidget(self.minimap_button)
        layout.addWidget(self.minimap)
        self.overlay.hide()
        self.place_minimap()

    def place_minimap(self):
        margin = 10
        minimum_height = self.minimap.minimumHeight()
        map_size = self.minimap.sizeHint()
        width = min(map_size.width(), self.width() // 2 - 2 * margin)
        # Leave ample room above the inset when possible. In a short viewport
        # keep a small usable map as long as it fits to the left of the reticle.
        button_height = self.minimap_button.sizeHint().height()
        height = min(map_size.height(), max(minimum_height, self.height() // 2 - 2 * margin - button_height),
                     self.height() - 2 * margin - button_height)
        fits = width >= self.minimap.minimumWidth() and height >= minimum_height
        show_map = self.minimap_button.isChecked() and fits
        label = tr('折叠小地图') if show_map else tr('展开小地图')
        if self.minimap_button.text() != label:
            self.minimap_button.setText(label)
        self.minimap_button.setEnabled(fits)
        self.minimap_button.setToolTip('' if fits else tr('视口太小，无法展开小地图。'))
        button_size = self.minimap_button.sizeHint()
        self.minimap.setVisible(show_map)
        if show_map:
            width = max(button_size.width(), width)
        else:
            width = button_size.width()
            height = 0
        self.overlay.setGeometry(margin, max(0, self.height() - margin - button_size.height() - height),
                                 width, button_size.height() + height)
        self.overlay.raise_()
        reset = getattr(self, 'reset_camera', None)
        if reset is not None:
            reset.adjustSize()
            reset.move(max(0, self.width() - reset.width() - margin),
                       max(0, self.height() - reset.height() - margin))
            reset.raise_()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.place_minimap()


class _ReplayView(ReplayControlsMixin):
    catalog_requested = Signal(str, object)
    replay_opened = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent if isinstance(self, QDialog) else None)
        self._app_host = parent  # The tab stack and floating window can both reparent this page.
        self.setWindowTitle(tr('断箭回放'))
        self.resize(940, 690)
        self._data = None
        self._replay_catalog = None
        self._replay_records = None
        self._borrowed_artwork = {}
        self._excluded_fa_ids = frozenset()
        self._scene_runtime_error = None
        self._player_sides = {}
        self._player_names = {}
        self._scene = self._scene_streams = self._scene_bounds = None
        self._loader = None
        self._seek_job = None
        self._load_result = None
        self._load_cancel = None
        self._load_status_before = None
        self._merged_buildings = _MergedBuildingCache()
        self._position = self._end = self._slider_end = 0
        self._points = self._times = self._phase_times = self._phases = ()
        self._clock = QElapsedTimer()
        self._anchor = 0
        self._paused_fraction = 0.0
        self._scrub_target = None
        self._resume_after_scrub = False
        self._timer = QTimer(self, interval=16)
        self._timer.setTimerType(Qt.PreciseTimer)
        self._timer.timeout.connect(self._playback_frame)
        self._next_transport_refresh = 0.0
        self._defer_transport = False
        self._stage_refresh = QTimer(self, singleShot=True, interval=0)
        self._stage_refresh.timeout.connect(self._refresh_staged_position)
        self._initial_folder = (Path.home() / 'AppData/LocalLow/SteelBalalaikaStudio/BrokenArrow/Downloads/Replays')

        layout = QVBoxLayout(self)
        layout.setSpacing(5)
        header = QHBoxLayout()
        code = QLabel('08   /   REPLAY')
        code.setProperty('orbit', 'mono')
        header.addWidget(code)
        self.title = QLabel(tr('未加载回放'))
        self.title.setProperty('orbit', 'heading')
        self.title.setTextFormat(Qt.PlainText)
        self.title.setWordWrap(True)
        self.title.setTextInteractionFlags(Qt.TextSelectableByMouse)
        header.addWidget(self.title, 1)
        self.open_button = QPushButton(tr('打开回放…'))
        self.open_button.setProperty('orbit', 'primary')
        self.open_button.clicked.connect(self._choose_file)
        self.open_button.setAutoDefault(False)
        header.addWidget(self.open_button)
        self._analytics_path = None
        self._analytics_digest = None
        self._replay_generation = 0
        self.analytics_button = analytics = QPushButton(tr('数据分析'))
        analytics.setAutoDefault(False)
        analytics.clicked.connect(self._open_analytics)
        header.addWidget(analytics)
        self._return_to_analysis = False
        self._pending_camera = None
        self._resume_ms = None
        self._resume_button = QPushButton(autoDefault=False)
        self._resume_button.clicked.connect(self._resume_review)
        self._resume_button.hide()
        header.addWidget(self._resume_button)
        layout.addLayout(header)
        display_row, display_actions = chart_tool_row()
        layout.addWidget(display_row)
        self._layout_mode = QComboBox()
        self._layout_mode.setAccessibleName(tr('回放工作区布局'))
        self._layout_mode.addItems((tr('回放工作区：标准'), tr('回放工作区：沉浸'), tr('回放工作区：分析')))
        self._layout_mode.activated.connect(self._apply_review_layout)
        display_actions.addWidget(self._layout_mode)
        self._freedom_button = QPushButton(tr('Freedom Arrow 部署记录'), autoDefault=False)
        self._freedom_button.clicked.connect(self._show_freedom_deployment)
        self._freedom_button.hide()
        display_actions.addWidget(self._freedom_button)
        self.status = QLabel(tr('选择本地 .replay.zip 文件。不会启动游戏或连接服务器。'))
        self.status.setProperty('orbit', 'meta')
        self.status.setTextFormat(Qt.PlainText)
        self.status.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        status_row = QHBoxLayout()
        status_row.addWidget(self.status, 1)
        self._loss_context = None
        self._loss_analysis = QPushButton(autoDefault=False)
        self._loss_analysis.hide()
        self._loss_analysis.clicked.connect(lambda: self._show_engagement(loss=True))
        status_row.addWidget(self._loss_analysis)
        self.load_progress = QProgressBar()
        self.load_progress.setFixedHeight(self.status.sizeHint().height())
        self.load_progress.setMaximumWidth(140)
        self.load_progress.hide()
        status_row.addWidget(self.load_progress)
        self.health_button = QPushButton(_t('加载详情', 'Load details'), autoDefault=False)
        self.health_button.setProperty('orbit', 'plain')
        self.health_button.setMenu(QMenu(self.health_button))
        self.health_button.menu().aboutToShow.connect(self._populate_health_menu)
        status_row.addWidget(self.health_button)
        layout.addLayout(status_row)
        self._failed_replay_path = self._loading_replay_path = None
        self.retry_button = QPushButton(tr('重试'))
        self.retry_button.setAutoDefault(False)
        self.retry_button.clicked.connect(self._retry_replay_load)
        self.retry_button.hide()
        header.insertWidget(header.indexOf(self.open_button) + 1, self.retry_button)
        self.setTabOrder(self.open_button, self.retry_button)
        self._review_widths = {}
        self._moving_review_panel = False
        self._split = QSplitter(Qt.Horizontal)
        self._split.splitterMoved.connect(self._remember_review_width)
        self._viewport = QVBoxLayout()
        self._viewport.setContentsMargins(0, 0, 0, 0)
        self._viewport_host = ReplayViewport()
        self._viewport_host.setLayout(self._viewport)
        self._split.addWidget(self._viewport_host)
        self._split.setCollapsible(0, False)
        self.sensor = ReplaySensorWidget(self._viewport_host)
        self.sensor.setFocusPolicy(Qt.StrongFocus)
        self.sensor.unit_picked.connect(self._on_map_unit_picked)
        self.sensor.unit_double_clicked.connect(self._on_map_unit_double_clicked)
        self._viewport.addWidget(self.sensor, 1)
        self.sensor.hide()
        self._viewport_status = QLabel(tr('打开回放后显示三维场景。'), self._viewport_host)
        self._viewport_status.setAlignment(Qt.AlignCenter)
        self._viewport_status.setWordWrap(True)
        self._viewport.addWidget(self._viewport_status, 1)
        self.minimap = self._viewport_host.minimap
        self._pending_map_frame = None
        self._objective_layout = ()
        self._objective_index = None
        self._objective_estimate = None
        self._objective_team_sides = {}
        self._objective_frame = self._objective_frame_3d = ()
        self._map_submitted = {}
        self.minimap_button = self._viewport_host.minimap_button
        self.minimap.unit_picked.connect(self._on_map_unit_picked)
        self.minimap.unit_double_clicked.connect(self._on_map_unit_double_clicked)
        self.minimap.map_position_clicked.connect(self._on_minimap_position)
        self._unit_panel_open = False
        self._selected_unit_id = None
        self._stock_unit_categories = {}
        self._active_projectiles = ()
        self._firing_index = None
        self._configuration_tables = None
        self._configuration_details_cache = {}
        self._firing_index_error = ''
        self._review_tabs = QTabWidget(self)
        self._review_tabs.setDocumentMode(True)
        self._review_tabs.setUsesScrollButtons(True)
        self._review_tabs.tabBar().setExpanding(True)
        self._unit_search = QWidget(self._review_tabs)
        self._review_tabs.addTab(self._unit_search, tr('单位'))
        self._event_tab = QWidget(self._review_tabs)
        self._event_tab_layout = QVBoxLayout(self._event_tab)
        self._review_tabs.addTab(self._event_tab, tr('事件'))
        self._split.addWidget(self._review_tabs)
        self._split.setCollapsible(1, True)
        self._split.setStretchFactor(1, 0)
        self._drawer_open = False
        search_layout = QVBoxLayout(self._unit_search)
        self._search_controls = ReplayUnitSearch(self._unit_search)
        self._search_controls.unit_selected.connect(self._select_picked_unit)
        search_layout.addWidget(self._search_controls, 0, Qt.AlignTop)
        self._spotting = None
        self._smoke_model = None
        self._spotting_diagnostics = {}
        self._spotting_checkpoint_lives = {}
        self._unit_history_index = self._unit_history_generation = self._unit_scene_seed = None
        self._selected_lifetime = self._selected_lifetime_seed = None
        self._narrow_detail = False
        self._unit_detail_button = QPushButton(tr('复盘侧栏'))
        self._unit_detail_button.setCheckable(True)
        self._unit_detail_button.setChecked(True)
        self._unit_detail_button.setAutoDefault(False)
        self._unit_detail_button.toggled.connect(self._toggle_review_drawer)
        display_actions.addWidget(self._unit_detail_button)
        self._unit_card = ReplayUnitCard()
        self._unit_representative_label = QLabel(tr('班组代表模型（静态）'), self._unit_card)
        self._unit_representative_label.setObjectName('replayInfantryRepresentativeLabel')
        self._unit_representative_label.setWordWrap(True)
        self._unit_representative_label.hide()
        self._unit_card.set_context_widget(self._unit_representative_label)
        self._unit_card.catalog_requested.connect(self._request_catalog_record)
        self._unit_card.analysis_requested.connect(self._transfer_selected_unit)
        self.sensor.unit_tooltip = self.minimap.unit_tooltip = self._unit_tooltip
        # The docked card's size hint must not prevent reaching the detach threshold.
        policy = self._unit_card.sizePolicy()
        policy.setHorizontalPolicy(QSizePolicy.Policy.Ignored)
        self._unit_card.setSizePolicy(policy)
        self._unit_history_widget = ReplayUnitHistoryWidget()
        self._unit_history_widget.seek_requested.connect(self._seek_review_event)
        self._unit_history_widget.preview_requested.connect(self._on_unit_event_preview)
        self._unit_event_preview = None
        self._global_event_preview = None
        self._unit_links_widget = ReplayUnitLinksWidget()
        self._unit_links_widget.unit_requested.connect(self._select_related_unit)
        self._unit_links_widget.locate_requested.connect(self._locate_related_unit)
        self._unit_card.set_history_widget(self._unit_history_widget)
        self._unit_card.set_links_widget(self._unit_links_widget)
        self._unit_card.locate_requested.connect(self._locate_related_unit)
        self._unit_card.follow_requested.connect(self._start_following)
        search_layout.addWidget(self._unit_card, 1)
        self._split.setStretchFactor(0, 1)
        self._split.setSizes((720, 320))
        self._unit_card.hide()
        self._tactics = ReplayTactics(self)
        status_row.addWidget(self._tactics.toggle)
        layout.addWidget(self._tactics)
        layout.addWidget(self._split, 1)
        self.sensor.setMinimumSize(0, 0)
        self.sensor.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        self._view3d = None
        self._creating_3d_view = False
        self._replay_3d_failed = False
        self._nominal_water_count = 0
        self._assets3d_loaded = False
        self._building_remnant_cache = None
        self._garrison_building_rows = {}
        self._garrison_building_anchors = {}
        self._assets3d = ((), {})
        self._infantry_ids = frozenset()
        self._forest_visibility = ()
        self._projectile_models = ({}, {})
        self._vegetation_layer = None
        self._vegetation_preview_count = 0
        self._frame_units = ()
        self._frame_sides = {}
        self._frame_side_source = None
        self._map_contacts_cache = self._map_annotations_cache = self._map_occupants_cache = None
        self._follow_net_id = None
        self._last_pick = None
        self._pick_clock = QElapsedTimer()
        self._pose_buffer = ReplayPoseBuffer()
        self._visual_poses = {}
        self.view3d_button = QPushButton()
        self.view3d_button.setCheckable(True)
        self.view3d_button.setEnabled(False)
        self.view3d_button.toggled.connect(self._toggle_3d)
        self.view3d_button.hide()  # Internal readiness latch; 2D is a loading/fallback view.
        self._view3d_options = QPushButton(tr('显示'))
        display_menu = QMenu(self._view3d_options)
        self._view3d_options.setMenu(display_menu)
        display_panel = QWidget(display_menu)
        display_layout = QVBoxLayout(display_panel)
        display = QHBoxLayout()
        display_layout.addLayout(display)
        display_action = QWidgetAction(display_menu)
        display_action.setDefaultWidget(display_panel)
        display_menu.addAction(display_action)
        self._view3d_options.hide()
        display_actions.addWidget(self._view3d_options)
        self.reset_camera_button = QPushButton(tr('回到全图'))
        self.reset_camera_button.setToolTip(tr('重置 3D 镜头，不改变当前回放位置。三维视口获得焦点时也可按 Home。'))
        self.reset_camera_button.clicked.connect(self._reset_3d_camera)
        self.reset_camera_button.hide()
        self._viewport_host.reset_camera = self.reset_camera_button
        self.reset_camera_button.setParent(self._viewport_host)
        self.unit_focus_button = QPushButton(tr('查找单位'))
        self.unit_focus_button.setAutoDefault(False)
        self.unit_focus_button.clicked.connect(self._open_unit_search_shortcut)
        display_layout.addWidget(self.unit_focus_button)
        self.screenshot_button = QPushButton(tr('保存截图…'))
        self.screenshot_button.setAutoDefault(False)
        self.screenshot_button.setToolTip(tr('将当前三维视口保存为 PNG，不暂停回放。'))
        self.screenshot_button.clicked.connect(self._save_3d_screenshot)
        self.screenshot_button.hide()
        display_layout.addWidget(self.screenshot_button)
        self._build_fullscreen_controls(display_actions)
        self.camera_overlay_button = QPushButton(tr('取景标记'))
        self.camera_overlay_button.setCheckable(True)
        self.camera_overlay_button.setChecked(True)
        self.camera_overlay_button.setToolTip(tr('显示或隐藏 3D 准线、镜头方位和缩放读数。'))
        self.camera_overlay_button.toggled.connect(self._set_3d_camera_overlay)
        self.camera_overlay_button.hide()
        display.addWidget(self.camera_overlay_button)
        self._thumbnail_mode = QComboBox(display_panel)
        self._thumbnail_mode.setToolTip(tr('缩略图是位置标注，不受地形或建筑遮挡。'))
        self._thumbnail_mode.setAccessibleName(tr('单位缩略图'))
        for label, mode in (('全部缩略图', 'all'), ('仅选中与跟随', 'selected'), ('关闭缩略图', 'off')):
            self._thumbnail_mode.addItem(tr(label), mode)
        self._thumbnail_mode.currentIndexChanged.connect(self._apply_replay_overlays)
        display_layout.addWidget(self._thumbnail_mode)
        self._aoe_button = QPushButton(tr('弹药范围'), checkable=True, checked=True, autoDefault=False)
        self._aoe_button.toggled.connect(self._apply_replay_overlays)
        display_layout.addWidget(self._aoe_button)
        self.forest_visibility_button = QPushButton(tr('林地视野影响区'))
        self.forest_visibility_button.setCheckable(True)
        self.forest_visibility_button.setToolTip(tr('显示游戏地图中可能影响视野的林地范围，不表示不可穿透的遮挡。'))
        self.forest_visibility_button.toggled.connect(self._set_forest_visibility)
        self.forest_visibility_button.hide()
        display.addWidget(self.forest_visibility_button)
        self._shell_flights = ShellFlights()
        self._shell_ground = ()
        self._fixed_stock_ammo_resolver = None
        self._stock_aoe_ammunition = {}
        self._ammo_hud_multipliers = {}
        self._shell_job = None
        self._shell_loaded = False
        self._shell_token = None
        self._build_debug_drawer(display, display_layout)
        self.coverage3d = QLabel()
        self.coverage3d.hide()
        self.coverage_details_button = QPushButton(tr('覆盖详情'))
        self.coverage_details_button.setAutoDefault(False)
        self.coverage_details_button.clicked.connect(self._show_3d_coverage_details)
        self.coverage_details_button.hide()
        self._coverage_details = None
        self._submission_report_key = None
        self._submission_report_lines = ()
        self._debug_layer_layout.addWidget(self.coverage3d)
        self._debug_layer_layout.addWidget(self.coverage_details_button)
        self.projectile_count = QLabel()
        self.projectile_count.setToolTip(tr('简化标记仅依据已解码的回放发射物位置。'))
        self.projectile_count.hide()
        self._debug_layer_layout.addWidget(self.projectile_count)
        self.shot_preview_count = QLabel()
        self.shot_preview_count.setToolTip(self.shot_preview_button.toolTip())
        self.shot_preview_count.hide()
        self._debug_layer_layout.addWidget(self.shot_preview_count)
        self._event_browser = ReplayEventBrowser(self._event_tab, embedded=True)
        self._event_tab_layout.addWidget(self._event_browser, 1)
        self._event_browser.seek_requested.connect(self._seek_review_event)
        self._review = ReplayReview(seek=None, seek_async=self._seek_for_review, get_camera=self._review_camera,
                                    set_camera=self._restore_review_camera, get_preset=self._review_preset,
                                    set_preset=self._restore_review_preset, parent=self._review_tabs, embedded=True)
        self._review_tabs.addTab(self._review, tr('书签'))
        self._build_playback_controls(layout, header)
        self._review.bookmark_markers_changed.connect(self.slider.set_bookmark_markers)
        self._event_browser.selected_event_changed.connect(self._on_global_event_preview)
        self._unit_card.event_page_active_changed.connect(self._sync_event_preview)
        self._review_tabs.currentChanged.connect(self._on_review_tab_changed)
        self._review_tabs.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self._drawer_open = True
        self._unit_panel_open = True
        self._follow_badge = QWidget(self._viewport_host)
        self._follow_badge.setAutoFillBackground(True)
        badge_layout = QHBoxLayout(self._follow_badge)
        badge_layout.setContentsMargins(8, 2, 3, 2)
        badge_layout.addWidget(self.follow_status)
        badge_layout.addWidget(self.stop_follow_button)
        self.stop_follow_button.setText('×')
        self.stop_follow_button.setAccessibleName(tr('取消跟随'))
        self._follow_badge.move(10, 10)
        self._follow_badge.hide()
        self._refresh_controls()
        self._set_replay_tab_order()
        self.sensor.set_frame(None)
        QApplication.instance().installEventFilter(self)

    def retranslate_ui(self):
        self.setWindowTitle(tr('断箭回放'))
        self._battle_strip.retranslate()
        self._tactics.retranslate()
        self.health_button.setText(_t('加载详情', 'Load details'))
        for button, key in (
            (self.open_button, '打开回放…'), (self.retry_button, '重试'), (self.analytics_button, '数据分析'),
            (self._freedom_button, 'Freedom Arrow 部署记录'), (self._unit_detail_button, '复盘侧栏'),
            (self._view3d_options, '显示'), (self.reset_camera_button, '回到全图'),
            (self.unit_focus_button, '查找单位'), (self.screenshot_button, '保存截图…'),
            (self.camera_overlay_button, '取景标记'), (self._aoe_button, '弹药范围'),
            (self.forest_visibility_button, '林地视野影响区'), (self.coverage_details_button, '覆盖详情'),
            (self.markers_button, '时间标记'), (self.previous, '上一检查点'), (self.following, '下一检查点'),
            (self.play, '暂停' if self._timer.isActive() else '播放'), (self.add_bookmark_button, '添加书签'),
            (self.fullscreen_button, '退出全屏' if self._window_state_before_fullscreen is not None else '全屏'),
            (self.immersion_button, '沉浸模式'), (self.replay_debug_button, '回放调试'),
            (self.nominal_water_button, '静态水面'), (self.shot_preview_button, '推算飞行（瞄准位置）'),
        ):
            button.setText(tr(key))
        self._update_analysis_actions()
        self._layout_mode.setAccessibleName(tr('回放工作区布局'))
        combo_captions(self._layout_mode, ('回放工作区：标准', '回放工作区：沉浸', '回放工作区：分析'))
        combo_captions(self._thumbnail_mode, ('全部缩略图', '仅选中与跟随', '关闭缩略图'))
        combo_captions(self._msaa_combo, ('高（4×）', '中（2×）', '关闭', '极高（8×）'))
        tab_captions(self._review_tabs, ('单位', '事件', '书签'))
        self._search_controls.query.setPlaceholderText(tr('搜索当前单位：名称、玩家或 NetId'))
        self._search_controls.query.setAccessibleName(tr('搜索当前单位'))
        self._search_controls.results.setAccessibleName(tr('单位搜索结果'))
        events = self._event_browser
        events._entity_id.setPlaceholderText(tr('NetId / 建筑 ID'))
        events._entity_id.setAccessibleName(tr('事件 ID 筛选'))
        events._faction.setAccessibleName(tr('事件阵营筛选'))
        combo_captions(events._kind, ('所有事件',))
        combo_captions(events._faction, ('所有阵营',))
        header_captions(events._table, ('时间 (ms)', '事件', 'ID', '阵营', '详情'))
        events._prev.setText(tr('上一页'))
        events._next.setText(tr('下一页'))
        events._seek.setText(tr('跳转到事件'))
        review = self._review
        for button, key in (
            (review._add_button, '添加书签'), (review._jump_button, '跳到书签'),
            (review._drop_button, '移除书签'), (review._back_button, '返回跳转前'),
            (review._copy_button, '复制当前引用'), (review._camera_save, '保存镜头'),
            (review._camera_apply, '应用镜头'), (review._camera_time, '恢复镜头与时间'),
            (review._preset_save, '保存视图预设'), (review._preset_apply, '应用视图预设'),
            (review._builtin_apply, '内置显示预设'),
        ):
            button.setText(tr(key))
        self.minimap_button.setText(tr('展开小地图' if self.minimap.isHidden() else '折叠小地图'))
        self._debug_drawer.setWindowTitle(tr('回放调试'))
        self._render_quality_group.setTitle(tr('三维画质'))
        self._debug_layer_layout.parentWidget().setTitle(tr('覆盖与图层'))
        self._shot_debug_group.setTitle(tr('炮弹核对（仅估算，不代表命中）'))
        self._thumbnail_mode.setAccessibleName(tr('单位缩略图'))
        self.events.setAccessibleName(tr('文件时间标记（双击跳转）'))
        self.speed.setAccessibleName(tr('播放倍率'))
        self.slider.setAccessibleName(tr('回放时间轴'))
        self.stop_follow_button.setAccessibleName(tr('取消跟随'))
        self.stop_follow_button.setToolTip(tr('取消跟随'))
        self.previous.setToolTip(tr('上一检查点（Page Up；普通回放也可按 ←）'))
        self.play.setToolTip(tr('播放或暂停（空格）'))
        self.following.setToolTip(tr('下一检查点（Page Down；普通回放也可按 →）'))
        self.fullscreen_button.setToolTip(tr('切换三维全屏（F11）；按 Esc 返回。'))
        self.immersion_button.setToolTip(tr('全屏时自动隐藏播放条；移到窗口下缘或按 Tab 显示。'))
        self.slider.setToolTip(tr('蓝线：可用检查点；橙点：书签；紫标：所选事件。拖动预览，松开跳转。'))
        if self._data is None:
            self.title.setText(tr('未加载回放'))
            if self._loader is None and self._failed_replay_path is None and self._scene_runtime_error is None:
                self.status.setText(tr('选择本地 .replay.zip 文件。不会启动游戏或连接服务器。'))

    def _set_replay_tab_order(self):
        widgets = [self.open_button, self.retry_button, self._unit_detail_button, self._view3d_options,
                   self._tactics.toggle, self._tactics.tools, self._tactics.apply, self._tactics.grid,
                   self._tactics.elevation, self._tactics.undo, self._tactics.clear, self.sensor]
        if self._view3d is not None:
            widgets.append(self._view3d)
        widgets.extend((self.slider, self.previous, self.play, self.following, self.speed, self.add_bookmark_button))
        for first, second in zip(widgets, widgets[1:]):
            self.setTabOrder(first, second)

    def eventFilter(self, watched, event):
        self._handle_immersive_event(watched, event)
        if event.type() == QEvent.Type.Show and (watched is getattr(self, 'sensor', None)
                                                or watched is getattr(self, 'minimap', None)):
            self._flush_map_frame(watched, force=True)
        if (self.slider.isSliderDown() and
                ((watched is self.slider and event.type() == QEvent.Type.UngrabMouse)
                 or (watched is self and event.type() == QEvent.Type.WindowDeactivate))):
            self._cancel_scrub(resume=self.isVisible())
        if self._handle_playback_shortcut(watched, event):
            return True
        return super().eventFilter(watched, event)

    def _choose_file(self):
        path, _ = QFileDialog.getOpenFileName(self, tr('打开断箭回放'),
                                             str(self._initial_folder) if self._initial_folder.is_dir() else '',
                                             tr('断箭回放 (*.replay.zip);;ZIP 文件 (*.zip)'))
        if path:
            self.open_replay(path)

    def _show_freedom_deployment(self):
        match = self._data.freedom_match if self._data else None
        if match is None:
            return
        window = QDialog(self)
        window.setWindowTitle(tr('Freedom Arrow 部署记录'))
        window.resize(560, 380)
        layout = QVBoxLayout(window)
        seconds = (tr('{seconds:.2f} 秒').format(seconds=match.deployment_seconds)
                   if match.deployment_seconds is not None else tr('未记录'))
        text = QLabel(tr('模组版本：{version} · 部署耗时：{duration}').format(
            version=match.version or tr('未记录'), duration=seconds))
        text.setTextFormat(Qt.PlainText)
        layout.addWidget(text)
        if all(score is not None for score in match.scores):
            layout.addWidget(QLabel(tr('模组记录的征服终分：Alpha {a} · Bravo {b}').format(
                a=match.scores[0], b=match.scores[1])))
        note = QLabel(tr('就绪记录按文件顺序显示，使用独立的部署时钟，不能用于回放跳转。'))
        note.setWordWrap(True)
        layout.addWidget(note)
        items = QListWidget(window)
        for sample in match.ready_samples:
            clock = tr('部署计时 {seconds:.2f} 秒 · 已就绪 {ready}/{required}').format(
                seconds=sample.elapsed_seconds, ready=sample.ready, required=sample.required)
            action = {1: '开始倒计时', -1: '取消倒计时'}.get(sample.countdown)
            items.addItem(clock + (' · ' + tr(action) if action else ''))
        if not match.ready_samples:
            items.addItem(tr('没有部署就绪记录。'))
        layout.addWidget(items)
        if own := self._data.freedom_own:
            if own.count:
                local = tr('本方发送记录：{count} 条 · 录制计时 {start:.2f}–{end:.2f} 秒').format(
                    count=own.count, start=own.first_ms / 1000, end=own.last_ms / 1000)
            else:
                local = tr('没有本方发送记录。')
            provenance = QLabel(local + '\n' + tr('本方发送记录不代表服务器已执行的动作。'))
            provenance.setWordWrap(True)
            layout.addWidget(provenance)
        window.exec()

    def _retry_replay_load(self):
        if self._failed_replay_path is not None:
            self.open_replay(self._failed_replay_path)

    def _populate_health_menu(self):
        menu = self.health_button.menu()
        menu.clear()
        busy = self._loader is not None
        pending = self._initial_replay_pending()
        lines = [self.status.text()]
        if self._failed_replay_path is not None:
            lines.append(_t('最近一次加载失败', 'Latest load failed'))
        if self._data is not None and not pending:
            stages = (
                (_t('时间轴', 'Timeline'), self._end > 0, False),
                (_t('单位位置', 'Unit positions'), self._scene is not None and self._scene_bounds is not None, False),
                (_t('地形', 'Terrain'), self._map_geometry_counts[0] and not self._replay_3d_failed, busy),
                (_t('事件', 'Events'), self._event_browser._index is not None, busy),
                (_t('单位历史', 'Unit history'), self._unit_history_index is not None, busy),
                (_t('侦察估算', 'Spotting estimates'), self._spotting is not None, busy),
            )
            for name, ready, waiting in stages:
                state = (_t('可用', 'Ready') if ready else _t('准备中', 'Pending') if waiting
                         else _t('不可用', 'Unavailable'))
                lines.append(f'{name} · {state}')
        for line in lines:
            menu.addAction(line[:100].replace('&', '&&')).setEnabled(False)
        menu.addSeparator()
        if busy:
            menu.addAction(_t('停止加载', 'Stop loading'), self._cancel_replay_load)
        else:
            path = self._failed_replay_path or self._analytics_path
            if path:
                menu.addAction(_t('重新加载回放与资源', 'Reload replay and assets'), lambda: self.open_replay(path))
        if not pending and self._data is not None and self._end:
            menu.addAction(_t('转到时间轴', 'Focus timeline'), lambda: self.slider.setFocus(Qt.OtherFocusReason))
        settings = getattr(self._app_host, 'open_settings', None)
        if settings is not None:
            menu.addAction(_t('打开资源路径设置', 'Open resource settings'), settings)
        details = [self.status.toolTip(), self.retry_button.toolTip(), self._viewport_status.toolTip()]
        if self._data is not None:
            details.extend((self._scene_warnings, self._firing_index_error, self._spotting_diagnostics.get('status'),
                            self._spotting_diagnostics.get('error')))
            if self._spotting_diagnostics.get('fa_build') == FA_0914_BUILD:
                details.append(_t('FA 0.9.14 · 侦察仅作候选推演，无法确认实际发现或模组规则是否生效。',
                                  'FA 0.9.14 · Candidate estimates only. Actual detections and active hooks are unverified.'))
                if self._spotting_diagnostics.get('fa_quiet_ms'):
                    details.append(_t('未观察到开火或停火满 10 秒时，估算已发现惩罚为 1.2。发射记录可能不全。',
                                      'Estimated spotted penalty 1.2 before any recorded shot or after 10 s of silence. Shots may be missing.'))
                details.extend(self._spotting_diagnostics.get(key) for key in ('fa_heli_optics_error', 'fa_exposure_error'))
        report = '\n'.join(dict.fromkeys(filter(None, (*lines, *details))))
        menu.addAction(_t('复制诊断信息', 'Copy diagnostics'), lambda: QApplication.clipboard().setText(report))

    def _open_analytics(self):
        analyze = getattr(self._app_host, 'analyze_replay', None)
        if analyze is not None:
            return analyze(self)
        # Only the standalone adapter needs a concrete dialog factory.
        from .analytics.center import show_center
        return show_center(self._app_host or self, self)

    def _update_analysis_actions(self):
        self._loss_analysis.setVisible(self._loss_context is not None)
        if self._loss_context is not None:
            self._loss_analysis.setText(_t('交战分析 ', 'Engagement ') + format_time(self._loss_context[1]))
        self.analytics_button.setText(_t('← 返回分析', '← Back to analysis')
                                      if self._return_to_analysis else tr('数据分析'))
        self._resume_button.setVisible(self._resume_ms is not None)
        if self._resume_ms is not None:
            self._resume_button.setText(_t('续看 ', 'Resume ') + format_time(self._resume_ms))

    def _resume_review(self):
        target = self._resume_ms
        if target is None:
            return

        def done(actual):
            if actual is not None:
                self._resume_ms = None
                self._update_analysis_actions()

        if not self.seek_navigation(target, on_done=done):
            self._show_seek_result(target, None)

    def replay_state(self) -> ReplayState:
        return ReplayState(self._analytics_path, self._analytics_digest, self._position, self._end,
                           self._initial_replay_pending(), self._loader is not None, self._replay_generation)

    @property
    def review_session(self):
        return self._review

    def capture_bookmark(self):
        return dict(camera=self._review_camera(), unit=self._selected_unit_id)

    def restore_bookmark(self, snapshot):
        unit, camera = snapshot['unit'], snapshot['camera']
        if unit is None:
            self._tint_selected_unit(None)
            unit_ok = True
        else:
            unit_ok = self.focus_replay_unit(unit)
        return unit_ok, camera is None or bool(self._restore_review_camera(camera))

    def seek_bookmark(self, ms, done):
        generation = self._replay_generation

        def finish(actual):
            if generation == self._replay_generation:
                done(actual)

        self._seek_for_review(ms, finish)

    def audit_snapshot(self):
        from badata.analytics.visibility_audit import AuditSnapshot
        return AuditSnapshot.from_replay(self)

    def focus_replay_unit(self, unit):
        located = self._located_unit(unit)
        if located is None:
            return False
        self._select_picked_unit(unit)
        self._focus_selected_unit(located.position)
        return True

    def focus_replay_position(self, position):
        self._tint_selected_unit(None)
        if position is not None:
            self._on_minimap_position(*position)
            note = _t('单位不可定位，显示邻近采样位置', 'Unit unavailable, showing nearby sample')
        else:
            note = _t('无可核实位置，仅定位时间', 'No verified position, time only')
        self._seek_readout.setText(self._seek_readout.text() + ' · ' + note)

    def focus_replay_player(self, player_id, loss):
        self._battle_strip.focus_player(player_id)
        self._loss_context = loss
        self._return_to_analysis = True
        self._update_analysis_actions()
        note = (_t('阵亡 ', 'Loss ') + format_time(loss[1]) if loss is not None
                else _t('分析定位 ', 'Analysis ') + format_time(self._position))
        self._seek_readout.setText(note)

    def seek_navigation(self, ms, *, on_done):
        if (self._data is None or self._initial_replay_pending() or not 0 <= ms <= self._end
                or (ms not in self._points and self._scene_streams is None)):
            return False
        self._pause()
        self._battle_strip.loop.setChecked(False)
        self._cancel_scene_seek()
        self._cancel_pending_pick()
        self._stop_following()
        self.seek(ms, on_done=on_done, navigation=True)
        if self._seek_job is not None and self._seek_job.on_done is on_done:
            self._seek_job.navigation = True
        return True

    def cancel_navigation(self, on_done):
        # Never interrupt a manual seek that superseded an analytics jump.
        if self._seek_job is not None and self._seek_job.on_done is on_done:
            self._cancel_scene_seek()

    def open_replay(self, path):
        if self._initial_replay_pending():
            return
        self._tactics.suspend()
        self._cancel_replay_load()
        self._replay_generation += 1
        path = Path(path).absolute()
        self._loading_replay_path = path
        self._failed_replay_path = None
        self.retry_button.setToolTip('')
        self.retry_button.hide()
        self._pause_at_current_time()
        self._review.remember_position(self._end)
        self._cancel_scrub()
        self._cancel_pending_pick()
        self.open_button.setEnabled(False)
        self._load_status_before = self.status.text(), self.status.toolTip()
        loading_text = tr('正在读取回放包…')
        if self._scene_runtime_error is None:
            self.status.setText(loading_text)
            self.status.setToolTip('')
        self.load_progress.setToolTip(loading_text)
        self.load_progress.setRange(0, 0)
        self.load_progress.show()
        self._initial_folder = Path(path).parent
        projectile_ammunition = tuple({'Id': row.get('Id'), 'ModelFileName': row.get('ModelFileName')}
                                       for row in self._stock_ammunition_rows())
        manager = getattr(self._app_host, 'dm', None)
        resource_dir = getattr(manager, '_table_resource_dir', None) or getattr(manager, 'unity_resource_path', None)
        selector = getattr(self._app_host, 'mod_selector', None)
        mod_paths = tuple(p for i in range(selector.count()) if isinstance(p := selector.itemData(i), str)) if selector is not None else ()
        self._loader = _LoadReplay(path, self._merged_buildings, projectile_ammunition=projectile_ammunition,
                                   ammo_resource_dir=resource_dir, shell_ammunition=self._stock_shell_ammunition(),
                                   preload_index=True, unit_categories=self._load_stock_unit_categories(),
                                   mod_catalog=capture_replay_mod_catalog(manager),
                                   replay_stock_tables=getattr(manager, 'base_tables', None), mod_paths=mod_paths)
        self._load_result = self._loader.result
        self._load_cancel = self._loader.cancel
        self._load_result.ready.connect(self._loaded, Qt.QueuedConnection)
        self._base_published = False
        self._replay_load_started = perf_counter()
        self._replay_load_timings = {}
        self._load_result.staged.connect(self._replay_stage, Qt.QueuedConnection)
        self._load_result.progress.connect(self._show_load_progress, Qt.QueuedConnection)
        QThreadPool.globalInstance().start(self._loader)
        self._refresh_controls()

    # PySide6 loses QObject.sender() on @Slot methods inherited from a non-QObject
    # mixin. Let connect register sender-sensitive methods on the concrete host.
    def _show_load_progress(self, stage, percent):
        if self._load_result is None or self.sender() is not self._load_result:
            return
        labels = {
            'scene': '正在检查回放场景…',
            'assets': '正在加载本机场景资源…',
            'stock': '正在核验原版弹药数据…',
            'index': '正在建立全场回放索引…',
            'preview': '正在准备估算炮弹轨迹…',
            'events': '正在建立事件索引…',
            'unit-history': '正在建立单位历史索引…',
            'spotting': '正在预估回放侦察关系…',
        }
        progress_text = self._ready_prefix() + tr(labels[stage])
        self.load_progress.setToolTip(progress_text)
        if self._scene_runtime_error is None:
            self.status.setText(progress_text)
        self.load_progress.setRange(0, 0 if percent < 0 else 100)
        if percent >= 0:
            self.load_progress.setValue(percent)

    def _ready_prefix(self):
        if not self._base_published:
            return ''
        ready = [_t('文件', 'File')]
        if self._end:
            ready.append(_t('时间轴', 'Timeline'))
        if self._map_geometry_counts[0] and not self._replay_3d_failed:
            ready.append(_t('地形', 'Terrain'))
        if self._unit_history_index is not None:
            ready.append(_t('单位历史', 'Unit history'))
        return ' / '.join(ready) + _t('可用 · ', ' ready · ')

    def _clear_load_progress(self):
        self._loader = self._load_result = self._load_cancel = None
        self._load_status_before = None
        self._loading_replay_path = None
        self.load_progress.hide()
        self.open_button.setEnabled(True)

    def _cancel_replay_load(self):
        self._stage_refresh.stop()
        self._cancel_scene_seek()
        if self._load_cancel is None:
            return
        self._load_cancel.set()
        # Asset reads already in progress can outlive cancellation and still use the old cache.
        self._merged_buildings = _MergedBuildingCache()
        previous = self._load_status_before
        self._clear_load_progress()
        if self._base_published and self._event_browser._index is None:
            self._event_browser.set_error(_t('已取消加载', 'Loading cancelled'))
        if self._scene_runtime_error is not None or getattr(self, '_base_published', False):
            self._restore_scene_status()
        elif previous is not None:
            self.status.setText(previous[0])
            self.status.setToolTip(previous[1])
        self._refresh_controls()

    def _initial_replay_pending(self):
        return self._loader is not None and not getattr(self, '_base_published', False)

    def _replay_stage(self, stage, update):
        if self._load_result is None or self.sender() is not self._load_result:
            return
        payload, timings = update
        self._replay_load_timings.update(timings)
        started = perf_counter()
        if stage == 'base':
            self.set_replay(**payload, _initial_stage=True, replay_id=self._loader.analytics_digest)
            self._analytics_path = self._loading_replay_path
            self._analytics_digest = self._loader.analytics_digest
            self._base_published = True
            self.replay_opened.emit(str(self._analytics_path))
            self.open_button.setEnabled(True)
            self._refresh_controls()
        elif not self._base_published:
            return
        elif stage == 'artwork':
            self._install_replay_artwork(payload['artwork'])
            self._stage_refresh.start()
        elif stage == 'borrowed_artwork':
            self._borrowed_artwork = payload['icons']
            self._stage_refresh.start()
        elif stage == 'indices':
            self._merge_replay_indices(payload)
        elif stage == 'smoke':
            self._smoke_model = payload['smoke']
            if self.view3d_button.isChecked() and self._view3d is not None:
                try:
                    self._submit_3d_smoke()
                except (RuntimeError, ValueError, TypeError, OverflowError) as exc:
                    self._fallback_3d(tr('三维帧更新失败；时间轴仍可用：'), exc)
        elif stage == 'details':
            payload = dict(payload)
            self._data = payload.pop('data')
            self._colliders = payload.pop('colliders')
            self._remnant_slots = payload.pop('remnant_slots')
            self._scene_warnings = '\n'.join((*self._data.warnings, payload.pop('scene_error'))).strip()
            self._scene_tooltip = self._scene_warnings or self._scene_note
            if self._scene_runtime_error is not None:
                self._restore_scene_status()
            self._shell_ground = payload.pop('shell_ground')
            self._store_scene_assets(self._data, **payload)
            self._map_contacts_cache = self._map_annotations_cache = self._map_occupants_cache = None
            self._show_position(self._position)
            self._apply_staged_3d()
            if not any(self._assets3d) and not self._replay_3d_failed:
                self._scene_note += ' ' + tr('未载入三维地形；可查看已记录单位与时间轴。')
                self._scene_tooltip = self._scene_warnings or self._scene_note
        elif stage in ('terrain', 'models'):
            self._assets3d = payload['assets3d']
            if stage == 'terrain':
                self._shell_ground = payload['shell_ground']
                self._map_geometry_counts = (len(self._assets3d[0]), 0, 0)
            else:
                self._infantry_ids = payload['infantry_ids']
            self._apply_staged_3d()
            if stage == 'models' and self._selected_unit_id is not None:
                self._refresh_unit_card()
        if stage != 'timings':
            if self._scene_runtime_error is None and self._seek_job is None:
                self.status.setText(self._ready_prefix() + _t('后台加载中…', 'Loading in background…'))
            self._replay_load_timings['ui_' + stage] = perf_counter() - started
            self._replay_load_timings['elapsed_' + stage] = perf_counter() - self._replay_load_started

    def _apply_staged_3d(self):
        if self._replay_3d_failed or not any(self._assets3d):
            return
        self._assets3d_loaded = False
        if not self.view3d_button.isChecked():
            # First usable terrain (or a details-only model set) replaces provisional 2D.
            self.view3d_button.setEnabled(True)
            self.view3d_button.setChecked(True)
        elif self._view3d is not None:
            self._cancel_pending_pick()
            self._clear_visual_poses()
            try:
                self._prepare_3d_view(reset_camera=False)
                self._view3d.set_selected_unit(str(self._selected_unit_id) if self._selected_unit_id is not None else None)
            except (RuntimeError, ValueError, TypeError, OverflowError) as exc:
                self._fallback_3d(tr('三维视图加载失败；时间轴仍可用：'), exc)
        # Navigation may have landed in provisional 2D before terrain became usable.
        if (self._pending_camera is not None and self.view3d_button.isChecked()
                and self._view3d is not None and self._view3d.focus_position(self._pending_camera)):
            self._pending_camera = None
        self.forest_visibility_button.setVisible(self.view3d_button.isChecked() and bool(self._forest_visibility))

    def _loaded(self, data, error):
        if self._load_result is None or self.sender() is not self._load_result:
            return
        attempted_path = self._loading_replay_path
        self._clear_load_progress()
        if data is None:
            self._failed_replay_path = attempted_path
            if self._base_published and self._event_browser._index is None:
                self._event_browser.set_error(error)
            self.retry_button.setVisible(attempted_path is not None)
            if self._scene_runtime_error is not None:
                self._restore_scene_status()
                self.retry_button.setToolTip(error)
            else:
                self.status.setText(tr('部分回放资源或索引加载失败：') if self._base_published
                                    else tr('无法打开回放：'))
                self.status.setToolTip(error)
            self._refresh_controls()
            return
        if not self._base_published:
            self.set_replay(**data)
            return
        started = perf_counter()
        self._spotting = data['spotting']
        self._spotting_diagnostics = dict(data['spotting_diagnostics'])
        self._spotting_checkpoint_lives = dict(data['spotting_checkpoint_lives'] or {})
        self._show_position(self._position)
        self._replay_load_timings['ui_spotting'] = perf_counter() - started
        self._replay_load_timings['elapsed_ready'] = perf_counter() - self._replay_load_started
        self._restore_scene_status()
        self._refresh_controls()

    def _merge_replay_indices(self, payload):
        if payload['replay_id'] != self._review.replay_id:
            self._review.bind_replay(payload['replay_id'])
            self._review.set_position(self._position)
        self._review.set_citation_context(unit=self._selected_unit_id)
        events = payload['events_index']
        if events is None:
            self._event_browser.set_error(payload['events_error'])
        else:
            self._event_browser.set_index(events)
        self._objective_index = payload['objective_index']
        self._objective_estimate = payload['objective_estimate']
        self._objective_team_sides = payload['objective_team_sides']
        self._objective_layout = payload['objective_layout']
        self._battle_strip.install(events, self._objective_index, self._objective_layout,
                                   self._objective_team_sides, self._database_records('Units'))
        self._unit_history_index = payload['unit_history']
        self._firing_index = payload['firing_index']
        self._configuration_tables = payload['configuration_tables']
        self._configuration_details_cache.clear()
        self._firing_index_error = payload['index_error']
        self._stock_aoe_ammunition = payload['stock_aoe_ammunition']
        self._ammo_hud_multipliers = {
            uid: multiplier for uid, row in self._stock_aoe_ammunition.items()
            if type(uid) is int and type(multiplier := row.get('HUDMultiplier')) is int and multiplier > 0
        }
        flights = payload['shell_flights']
        self._shell_flights = flights if flights is not None else ShellFlights()
        self._shell_loaded = flights is not None or self._firing_index is not None or bool(self._firing_index_error)
        self.shot_preview_count.setToolTip(payload['preview_error'] or self._firing_index_error
                                          or self.shot_preview_button.toolTip())
        self._stage_refresh.start()

    def _toggle_3d(self, enabled):
        self._clear_unit_hover()
        self._cancel_pending_pick()
        self._clear_visual_poses()
        if enabled and self._view3d is None:
            self._creating_3d_view = True
            try:
                from .replay_3d import Replay3DView
                self._view3d = Replay3DView(self)
            except (ImportError, RuntimeError) as exc:
                self._fallback_3d(tr('三维视图启动失败；时间轴仍可用：'), exc)
                return
            finally:
                self._creating_3d_view = False
            self._apply_render_quality()
            self._view3d.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            self._view3d.unit_picked.connect(self._on_unit_picked)
            self._view3d.rootObject().groundPicked.connect(self._tactics.pick)
            self._view3d.rootObject().groundMissed.connect(self._tactics.missed)
            self._tactics.sync()
            self._view3d.unit_tooltip = self._unit_tooltip
            self._view3d.unit_follow_requested.connect(self._on_model_follow_requested)
            self._view3d.camera_released.connect(self._stop_following)
            self._view3d.rootObject().targetChanged.connect(self._refresh_open_coverage_details)
            self._viewport.addWidget(self._view3d, 1)
            self._set_replay_tab_order()
        if enabled:
            try:
                self._prepare_3d_view()
                if self._selected_unit_id is not None:
                    self._view3d.set_selected_unit(str(self._selected_unit_id))
            except (RuntimeError, ValueError, TypeError, OverflowError) as exc:
                self._fallback_3d(tr('三维视图加载失败；时间轴仍可用：'), exc)
                return
        if self._view3d is not None:
            self._view3d.setVisible(enabled)
        show_sensor = not enabled and self._data is not None
        self.sensor.setVisible(show_sensor)
        self._viewport_status.setVisible(not enabled and not show_sensor)
        if not enabled:
            self._update_follow_camera()
        self._viewport_host.overlay.setVisible(self.view3d_button.isChecked() and self._data is not None)
        self._viewport_host.place_minimap()
        self._set_3d_coverage_visible(enabled)
        self.reset_camera_button.setVisible(enabled)
        self.screenshot_button.setVisible(enabled)
        self.fullscreen_button.setVisible(enabled)
        self._fullscreen_shortcut.setEnabled(enabled)
        if not enabled:
            self._exit_3d_fullscreen()
        self._refresh_unit_focus_details()
        self._view3d_options.setVisible(self._data is not None)
        self._thumbnail_mode.setVisible(enabled)
        self._aoe_button.setVisible(enabled)
        self.replay_debug_button.setVisible(enabled)
        self._viewport_host.overlay.raise_()
        if self._narrow_detail and self._drawer_open:
            self._place_review_drawer()
        self.camera_overlay_button.setVisible(enabled)
        self.forest_visibility_button.setVisible(enabled and bool(self._forest_visibility))
        self._sync_replay_debug_visibility()

    def _set_forest_visibility(self, enabled):
        view = self._view3d
        if view is None or not self._assets3d_loaded:
            return
        try:
            if enabled:
                view.set_forest_visibility(self._forest_visibility, footprint=forest_footprint(self._data.map_scene))
            else:
                view.set_forest_visibility(())
        except (RuntimeError, ValueError, TypeError, OverflowError, MemoryError) as exc:
            with QSignalBlocker(self.forest_visibility_button):
                self.forest_visibility_button.setChecked(False)
            self.forest_visibility_button.setToolTip(tr('本机林地视野影响区不可用：') + str(exc))

    def _debug_3d_active(self):
        return self._view3d is not None and self.view3d_button.isChecked() and self.replay_debug_button.isChecked()

    @Slot()
    def _apply_render_quality(self):
        if self._view3d is not None:
            self._view3d.set_render_quality(msaa_samples=self._msaa_combo.currentData(),
                                            render_percent=self._render_scale_combo.currentData())

    def _sync_replay_debug_visibility(self):
        active = self._debug_3d_active()
        if not active:
            # Leaving 3D or losing its renderer also ends the debug session.
            with QSignalBlocker(self.replay_debug_button):
                self.replay_debug_button.setChecked(False)
            self._restore_visual_defaults()
        self._sync_debug_drawer(active)
        self._render_quality_group.setVisible(active)
        self._render_quality_group.setEnabled(active)
        for button, available in (
            (self.nominal_water_button, bool(self._nominal_water_count)),
            (self.vegetation_preview_button, self._vegetation_layer is not None or bool(self._vegetation_preview_count)),
        ):
            button.setVisible(active and available)
            button.setEnabled(active and available)
        self.shot_preview_button.setVisible(active)
        self.shot_preview_button.setEnabled(active)
        self.shot_preview_count.setVisible(active and self.shot_preview_button.isChecked())
        self._shot_debug_group.setVisible(active)
        if not active:
            if self._selected_unit_id is None:
                self._cancel_shell_flights()
            if self._view3d is not None:
                self._view3d.set_shell_flights((), self._position)
            self.shot_preview_count.clear()
            self.shot_debug_table.setRowCount(0)
            self._shot_debug_rows = ()

    def _restore_visual_defaults(self):
        water = bool(self._nominal_water_count)
        vegetation = self._vegetation_layer is not None
        with QSignalBlocker(self.nominal_water_button), QSignalBlocker(self.vegetation_preview_button):
            self.nominal_water_button.setChecked(water)
            self.vegetation_preview_button.setChecked(vegetation)
        self._apply_nominal_water(water)
        self._apply_vegetation_preview(vegetation)

    @Slot(bool)
    def _set_replay_debug(self, enabled):
        if enabled:
            self._view3d_options.menu().hide()
        self._sync_replay_debug_visibility()
        if self._view3d is not None and self.view3d_button.isChecked():
            self._submit_shot_previews()

    def _set_vegetation_preview(self, enabled):
        if self._debug_3d_active():
            self._apply_vegetation_preview(enabled)
        else:
            with QSignalBlocker(self.vegetation_preview_button):
                self.vegetation_preview_button.setChecked(self._vegetation_layer is not None)

    def _apply_vegetation_preview(self, enabled):
        if self._view3d is None or not self._assets3d_loaded:
            return
        # The legacy terrain delegates and the roam batches are independent.
        legacy = enabled and self._vegetation_layer is None and bool(self._vegetation_preview_count)
        self._view3d.rootObject().setProperty('showVegetationPreview', legacy)
        if self._vegetation_layer is None:
            self._refresh_open_coverage_details()
            return
        try:
            actual = self._view3d.set_vegetation_enabled(enabled)
        except (RuntimeError, ValueError, TypeError, OverflowError) as exc:
            self._view3d.set_vegetation_enabled(False)
            self.vegetation_preview_button.setToolTip(tr('本机可漫游植被不可用：') + str(exc))
            actual = False
        with QSignalBlocker(self.vegetation_preview_button):
            self.vegetation_preview_button.setChecked(actual)
        self._refresh_open_coverage_details()

    def _set_nominal_water(self, enabled):
        if self._debug_3d_active():
            self._apply_nominal_water(enabled)
        else:
            with QSignalBlocker(self.nominal_water_button):
                self.nominal_water_button.setChecked(bool(self._nominal_water_count))

    def _apply_nominal_water(self, enabled):
        if self._view3d is not None:
            self._view3d.rootObject().setProperty('showNominalWater', enabled)

    def _review_camera(self):
        if self._view3d is None or not self.view3d_button.isChecked():
            return None
        root = self._view3d.rootObject()
        return dict(target=list(root.property('target').toTuple()),
                    **{key: root.property(key) for key in ('distance', 'bearing', 'pitch')})

    def _restore_review_camera(self, value):
        if self._review_camera() is None or not isinstance(value, dict):
            return False
        target = value.get('target')
        fields = [value.get(key) for key in ('distance', 'bearing', 'pitch')]
        if (not isinstance(target, list) or len(target) != 3
                or any(type(v) not in (int, float) or not -1e7 <= v <= 1e7 for v in (*target, *fields))
                or not 25 <= fields[0] <= 1e7 or not -89 <= fields[2] <= -15):
            return False
        self._stop_following()
        root = self._view3d.rootObject()
        with self._view3d._building_camera_edit():
            root.setProperty('target', QVector3D(*target))
            for key, field in zip(('distance', 'bearing', 'pitch'), fields):
                root.setProperty(key, field)
        return True

    def _review_preset(self):
        return {key: button.isChecked() for key, button in self._review_preset_buttons().items()}

    def _review_preset_buttons(self):
        return dict(camera_overlay=self.camera_overlay_button, nominal_water=self.nominal_water_button,
                    vegetation=self.vegetation_preview_button, shot_preview=self.shot_preview_button)

    def _restore_review_preset(self, value):
        if not isinstance(value, dict) or self._review_camera() is None:
            return False
        for key, button in self._review_preset_buttons().items():
            if button.isEnabled() and type(value.get(key)) is bool:
                button.setChecked(value[key])
        return True

    def _set_3d_camera_overlay(self, enabled):
        if self._view3d is not None:
            self._view3d.rootObject().setProperty('showCameraOverlay', enabled)

    def _apply_replay_overlays(self, *_):
        if self._view3d is not None:
            self._view3d.set_unit_thumbnail_mode(self._thumbnail_mode.currentData())
            self._view3d.set_terminal_aoe_enabled(self._aoe_button.isChecked())

    def _reset_3d_camera(self):
        self._stop_following()
        if self._view3d is not None and self.view3d_button.isChecked():
            self._view3d.reset_camera()
        else:
            self.sensor.set_viewport_center()

    def _save_3d_screenshot(self):
        if self._view3d is None or not self.view3d_button.isChecked():
            return
        image = self._view3d.grabFramebuffer()
        if image.isNull():
            QMessageBox.warning(self, tr('无法保存三维截图'), tr('未能捕获当前三维视口。'))
            return

        chooser = QFileDialog(self, tr('保存三维截图'), 'replay-3d.png', tr('PNG 图像 (*.png)'))
        # The Windows native save dialog can block Qt timers. Use the Qt dialog
        # asynchronously so the captured frame stays fixed while playback continues.
        chooser.setOption(QFileDialog.Option.DontUseNativeDialog)
        chooser.setAcceptMode(QFileDialog.AcceptMode.AcceptSave)
        chooser.setDefaultSuffix('png')
        chooser.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        chooser.fileSelected.connect(lambda path: self._write_3d_screenshot(image, path))
        chooser.open()

    def _write_3d_screenshot(self, image, path):
        output = QSaveFile(path)
        if not output.open(QIODevice.OpenModeFlag.WriteOnly):
            error = output.errorString()
        else:
            writer = QImageWriter(output, b'png')
            if not writer.write(image):
                error = writer.errorString()
                output.cancelWriting()
            elif output.commit():
                return
            else:
                error = output.errorString()
        QMessageBox.warning(self, tr('无法保存三维截图'), error)

    def _model_net_id(self, net_id):
        if self.sender() is not self._view3d or not self.view3d_button.isChecked():
            return None
        try:
            picked = int(net_id)
        except ValueError:
            return None
        return picked if str(picked) == net_id else None

    def _visible_map_sender(self):
        sender = self.sender()
        return sender in (self.sensor, self.minimap) and sender.isVisible()

    def _on_unit_picked(self, net_id):
        picked = self._model_net_id(net_id)
        if picked is not None:
            self._queue_unit_pick(picked)

    def _on_map_unit_picked(self, net_id):
        if self._visible_map_sender():
            self._queue_unit_pick(net_id)

    def _queue_unit_pick(self, net_id):
        if self._initial_replay_pending() or self._located_unit(net_id) is None:
            return
        self._last_pick = self.sender(), net_id
        self._pick_clock.start()
        # The detail card lives inside the sidebar and does not resize the viewport.
        self._select_picked_unit(net_id)

    def _cancel_pending_pick(self):
        self._last_pick = None

    def _select_picked_unit(self, net_id):
        if self._initial_replay_pending() or self._located_unit(net_id) is None:
            return
        self._tint_selected_unit(net_id)

    def _select_related_unit(self, net_id):
        if any(row.net_id == net_id for row in self._unit_link_rows()):
            self._select_picked_unit(net_id)

    def _locate_related_unit(self, net_id):
        if self._initial_replay_pending() or (net_id != self._selected_unit_id and
                not any(row.net_id == net_id for row in self._unit_link_rows())):
            return
        unit = self._located_unit(net_id)
        if unit is not None:
            self._focus_selected_unit(unit.position)

    def _unit_link_rows(self):
        selected = self._selected_unit_id
        if self._scene is None or self._located_unit(selected) is None:
            return ()
        transports = self._scene.transport_links()
        pairs = {(passenger, 'passenger') for passenger, carrier in transports.items() if carrier == selected}
        if selected in transports:
            pairs.add((transports[selected], 'carrier'))
        for projectile in self._active_projectiles:
            if (projectile.source_net_id == selected and projectile.source_instance_id is not None
                    and projectile.target_net_id is not None and projectile.target_instance_id is not None):
                pairs.add((projectile.target_net_id, 'target'))
        return tuple(ReplayUnitLink(net_id, f'NetId {net_id}', relation)
                     for net_id, relation in sorted(pairs) if net_id != selected and self._located_unit(net_id))

    def _located_unit(self, net_id):
        match = None
        for unit in self._frame_units:
            if unit.net_id == net_id:
                if match is not None:
                    return None
                match = unit
        if (occupant := self._3d_garrisons().get(net_id)) is not None:
            building_id, payload = occupant
            if (anchor := self._garrison_anchor(building_id)) is not None:
                if match is not None:
                    return SceneUnit(net_id, anchor, None, payload, status=match.status)
                return SceneUnit(net_id, anchor, None, payload)
        return match

    def _on_model_follow_requested(self, net_id):
        picked = self._model_net_id(net_id)
        if picked is not None:
            self._locate_picked_unit(picked)

    def _on_map_unit_double_clicked(self, net_id):
        if self._visible_map_sender():
            self._locate_picked_unit(net_id)

    def _locate_picked_unit(self, net_id):
        unit = self._located_unit(net_id)
        if self._initial_replay_pending() or unit is None:
            return
        if self._last_pick is not None and self._pick_clock.elapsed() <= QApplication.doubleClickInterval():
            source, previous_id = self._last_pick
            if source is self.sender() and previous_id != net_id:
                return
        self._cancel_pending_pick()
        self._stop_following()
        self._select_picked_unit(net_id)
        self._focus_selected_unit(unit.position)

    def _start_following(self, net_id):
        if self._initial_replay_pending() or self._located_unit(net_id) is None:
            return
        self._cancel_pending_pick()
        self._select_picked_unit(net_id)
        self._follow_net_id = net_id
        self._update_follow_camera()
        self._sync_follow_indicators()
        if self._follow_net_id is not None:
            unit = self._located_unit(net_id)
            try:
                row = self._database_records('Units').get(creation_unit_id(unit.custom_data), {})
            except ReplayError:
                row = {}
            name = row.get('HUDName') or row.get('Name') or f'NetId {net_id}'
            self.follow_status.setText(tr('跟随：{name}').format(name=name))
            self.follow_status.show()
            self.stop_follow_button.show()
            self._follow_badge.adjustSize()
            self._follow_badge.show()
            self._follow_badge.raise_()
            self._refresh_unit_card()

    @Slot()
    def _stop_following(self):
        if self._follow_net_id is None:
            return
        self._follow_net_id = None
        self._sync_follow_indicators()
        self.sensor.set_viewport_center()
        self.follow_status.clear()
        self.follow_status.hide()
        self.stop_follow_button.hide()
        self._follow_badge.hide()
        if self._selected_unit_id is not None:
            self._refresh_unit_card()

    def _sync_follow_indicators(self):
        net_id = self._follow_net_id
        self.sensor.set_followed_unit(net_id)
        self.minimap.set_followed_unit(net_id)
        if self._view3d is not None:
            self._view3d.set_followed_unit(str(net_id) if net_id is not None else None)

    def _clear_unit_hover(self):
        self.sensor.clear_unit_hover()
        self.minimap.clear_unit_hover()

    def _update_follow_camera(self):
        if self._follow_net_id is None:
            return
        unit = self._located_unit(self._follow_net_id)
        if unit is not None and all(isfinite(value) for value in unit.position):
            if self.view3d_button.isChecked() and self._view3d is not None:
                if self._view3d.focus_unit(str(unit.net_id)) or self._view3d.focus_position(unit.position):
                    return
            else:
                bounds = self._scene_bounds
                x, _, z = unit.position
                if bounds is not None and bounds._is_valid():
                    self.sensor.set_viewport_center(x, z)
                    return
        self._stop_following()

    def _open_unit_search_shortcut(self):
        self._view3d_options.menu().hide()
        self._review_tabs.setCurrentWidget(self._unit_search)
        self._toggle_review_drawer(True)
        self._search_controls.query.setFocus(Qt.ShortcutFocusReason)

    def _on_unit_event_preview(self, time_ms):
        self._unit_event_preview = time_ms
        self._sync_event_preview()

    def _on_global_event_preview(self, time_ms):
        self._global_event_preview = time_ms
        self._sync_event_preview()

    def _sync_event_preview(self, *_):
        tab = self._review_tabs.currentWidget() if self._drawer_open else None
        time_ms = None
        if tab is self._event_tab:
            time_ms = self._global_event_preview
        elif tab is self._unit_search and self._unit_card.event_page_active():
            time_ms = self._unit_event_preview
        self.slider.set_selected_event(time_ms)

    def _on_review_tab_changed(self, _index):
        self._sync_event_preview()
        self._unit_panel_open = self._drawer_open and self._review_tabs.currentWidget() is self._unit_search
        if self._unit_panel_open:
            self._refresh_unit_focus_details()

    def _toggle_review_drawer(self, opened):
        mode = self._layout_mode.currentIndex()
        if opened != (mode == 2 or (mode == 0 and not self._narrow_detail)):
            with QSignalBlocker(self._layout_mode):
                self._layout_mode.setCurrentIndex((2 if self._narrow_detail else 0) if opened else 1)
        self._drawer_open = bool(opened)
        self._review_tabs.setVisible(self._drawer_open)
        if self._drawer_open and self._narrow_detail:
            self._place_review_drawer()
        with QSignalBlocker(self._unit_detail_button):
            self._unit_detail_button.setChecked(self._drawer_open)
        if opened and not self._narrow_detail and self._split.sizes()[-1] < 140:
            self._size_review_sidebar(self._layout_mode.currentIndex())
        self._on_review_tab_changed(self._review_tabs.currentIndex())

    def _update_unit_panel_visibility(self):
        if not hasattr(self, '_follow_badge') or getattr(self, '_moving_review_panel', False):
            return
        self._unit_card.setVisible(self._selected_unit_id is not None)
        narrow = self.width() < (900 if self._narrow_detail else 820)
        if narrow == self._narrow_detail:
            return
        self._moving_review_panel = True
        try:
            self._narrow_detail = narrow
            if narrow:
                self._review_tabs.setParent(self._viewport_host)
            else:
                self._split.addWidget(self._review_tabs)
                self._split.setStretchFactor(1, 0)
            self._apply_review_layout(self._layout_mode.currentIndex())
        finally:
            self._moving_review_panel = False

    def _size_review_sidebar(self, mode):
        width = max(1, self._split.width() - self._split.handleWidth())
        default = width * 2 // 5 if mode == 2 else min(320, width // 3)
        sidebar = min(self._review_widths.get(mode, default), max(1, width - 240))
        self._split.setSizes((width - sidebar, sidebar))

    def _remember_review_width(self, _position, _index):
        if self._narrow_detail or not self._drawer_open:
            return
        width = self._split.sizes()[-1]
        if width:
            self._review_widths[self._layout_mode.currentIndex()] = width
        else:
            self._toggle_review_drawer(False)

    def _apply_review_layout(self, mode):
        # 0: standard, 1: immersive, 2: analysis. Keep the selected tab and viewport intact.
        self._toggle_review_drawer(mode == 2 or (mode == 0 and not self._narrow_detail))
        if not self._narrow_detail and mode != 1:
            self._size_review_sidebar(mode)

    def _place_review_drawer(self):
        host = self._viewport_host
        width = min(360, host.width())
        self._review_tabs.setGeometry(host.width() - width, 0, width, host.height())
        self._review_tabs.raise_()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._update_unit_panel_visibility()
        if getattr(self, '_narrow_detail', False) and self._drawer_open:
            self._place_review_drawer()

    def _transfer_selected_unit(self, action, unit_id, option_ids):
        from .replay_unit_actions import transfer_unit
        if action == 'engagement':
            self._show_engagement()
            return
        if self._initial_replay_pending() or self._located_unit(self._selected_unit_id) is None:
            return
        self._pause()
        transfer_unit(self, action, unit_id, option_ids)

    def _show_engagement(self, *, loss=False):
        from .replay_engagement import open_engagement
        if self._initial_replay_pending() or self._seek_job is not None:
            return
        self._pause()
        open_engagement(self, self._loss_context if loss else None)

    def _unit_tooltip(self, net_id):
        from .replay_unit_card import hover_summary
        if self._initial_replay_pending() or (unit := self._located_unit(net_id)) is None:
            return ''
        try:
            uid = creation_unit_id(unit.custom_data)
        except ReplayError:
            uid = None
        owner = _creation_owner(unit.custom_data)
        key = (self._unit_history_index.lifetime_key(net_id, self._position, checkpoint_ms=self._unit_scene_seed)
               if self._unit_history_index is not None and self._scene is not None else None)
        life = (self._firing_index.ammo_lifetime_for(key, self._position)
                if key is not None and self._firing_index is not None else None)
        identity = life.loadout if life is not None else None
        weapons = (life.weapons if identity is not None and not identity.conflicted and identity.unit_id == uid
                   and (owner is None or identity.player_id == owner) else None)
        return hover_summary(unit, self._database_records('Units').get(uid, {}), self._player_names.get(owner),
                             self._frame_sides.get(str(net_id)), weapons)

    def _request_catalog_record(self, kind, item_id):
        table = {'unit': 'Units', 'weapon': 'Weapons', 'ammo': 'Ammunitions'}.get(kind)
        if (not self._initial_replay_pending() and table is not None and type(item_id) is int
                and item_id in self._database_records(table)
                and self._located_unit(self._selected_unit_id) is not None):
            if (self._replay_records is not None or getattr(getattr(self._app_host, 'dm', None), 'mod_dir', None) is not None
                    or not hasattr(self._app_host, 'unit_explorer')):
                from .replay_unit_actions import show_record
                source = (f'Freedom Arrow {self._replay_catalog.version}' if self._replay_catalog is not None
                          else ('Stock catalog' if get_language() == 'en' else '原版资料库'))
                show_record(self, self._database_records(table)[item_id], source)
            else:
                self.catalog_requested.emit(table, item_id)

    def _install_replay_artwork(self, artwork):
        if not artwork or self._replay_records is None:
            return
        from .record_artwork import REPLAY_ART_FIELD, UNIT_ART_FIELDS
        units = self._replay_records.get('Units', {})
        updated = units.copy()
        for uid, record in units.items():
            images = []
            for field in UNIT_ART_FIELDS[:2]:
                value = record.get(field)
                key = value.strip().casefold() if isinstance(value, str) else ''
                for suffix in ('.png', '.jpg', '.jpeg'):
                    key = key.removesuffix(suffix)
                images.append(artwork.get(key))
            if any(images):
                updated[uid] = {**record, REPLAY_ART_FIELD: tuple(images)}
        self._replay_records['Units'] = updated

    def _unit_with_artwork(self, uid, record):
        from .record_artwork import REPLAY_ART_FIELD
        images = self._borrowed_artwork.get(uid)
        if not images:
            return record
        return {**record, REPLAY_ART_FIELD: images, 'PortraitFileName': '', 'ThumbnailFileName': ''}

    def _database_records(self, table):
        if self._replay_records is not None:
            return self._replay_records.get(table, {})
        manager = getattr(self._app_host, 'dm', None)
        if getattr(manager, 'mod_dir', None) is not None:
            records = {row['Id']: row for row in getattr(manager, 'base_tables', {}).get(table, ())
                       if type(row.get('Id')) is int}
        else:
            records = getattr(manager, 'id_maps', {}).get(table, {})
        if table == 'Units' and self._excluded_fa_ids:
            records = records.copy()
            for uid in self._excluded_fa_ids:
                records.pop(uid, None)
        return records

    def _refresh_unit_focus_details(self):
        if not self._unit_panel_open:
            return
        records = self._database_records('Units')
        counts = Counter(unit.net_id for unit in self._frame_units)
        rows = []
        for unit in self._frame_units:
            if counts[unit.net_id] != 1:
                continue
            try:
                row = records.get(creation_unit_id(unit.custom_data), {})
            except ReplayError:
                row = {}
            rows.append(ReplaySearchUnit(unit.net_id, str(row.get('HUDName') or row.get('Name') or ''),
                                         self._player_names.get(_creation_owner(unit.custom_data), '')))
        self._search_controls.set_units(rows, selected_id=self._selected_unit_id)


    def _refresh_unit_card(self):
        selected = self._selected_unit_id
        unit = self._located_unit(selected)
        index = self._unit_history_index if self._scene is not None else None
        key = (index.lifetime_key(selected, self._position, checkpoint_ms=self._unit_scene_seed)
               if index is not None and unit is not None else None)
        if key is not None:
            self._selected_lifetime = key
            self._selected_lifetime_seed = self._unit_scene_seed
        elif unit is not None:
            self._selected_lifetime = self._selected_lifetime_seed = None
        self._battle_strip.set_lifetime(self._selected_lifetime)
        events = (index.for_lifetime(self._selected_lifetime, self._position,
                                     checkpoint_ms=self._selected_lifetime_seed, limit=200)
                  if index is not None and self._selected_lifetime is not None else ())
        history_key = self._unit_history_generation, self._selected_lifetime, self._selected_lifetime_seed, get_language(), events
        cached = getattr(self, '_unit_history_presentation', None)
        if cached is None or cached[0] != history_key:
            labels = {'create': '单位创建记录', 'remove': '实体移除', 'death': '死亡记录',
                      'shot': '发射记录', 'aimed_at': '被瞄准记录', 'health_drop': '记录血量下降'}
            rows = tuple(ReplayHistoryRow(event.time_ms, tr(labels[event.kind]), key=id(event))
                         for event in events if event.kind in labels)
            self._unit_history_presentation = history_key, rows
        else:
            rows = cached[1]
        self._unit_history_widget.set_history(rows, self._position, self._points,
                                              exact_end_ms=self._end if self._can_seek_exactly() else None,
                                              identity=(self._unit_history_generation, selected, self._selected_lifetime))
        self._unit_links_widget.set_links(self._unit_link_rows())
        if unit is None:
            self._unit_representative_label.hide()
            occupant = self._spotting_occupant(selected)
            allow_spotting = False
            if occupant is not None and index is not None and self._spotting is not None:
                from badata.replay.replay_spotting_identity import spotting_lifetime

                seed = self._unit_scene_seed
                life = spotting_lifetime(index, occupant, self._position, seed,
                                         self._spotting_checkpoint_lives.get(seed, {}))
                sample = self._spotting.sample_time_at(self._position)
                allow_spotting = (life is not None and sample is not None and life[1] < sample
                                  and self._spotting.supports_origin_at(
                                      self._position, selected, life[1], self._scene.building_occupants().get(selected)))
            self._unit_card.set_unit(None, selected_id=selected,
                                     state='outside_frame' if selected is not None else None,
                                     allow_history=bool(rows), allow_spotting=allow_spotting,
                                     lifetime_key=(self._unit_history_generation, self._selected_lifetime)
                                     if self._selected_lifetime is not None else None)
            self._set_unit_spotting(index, occupant)
            self._update_unit_panel_visibility()
            return
        # Creation bytes determine both fields. Keep the model and data lookups live below.
        cached = getattr(self, '_unit_card_creation', None)
        if cached is None or cached[0] != unit.custom_data:
            try:
                unit_id = creation_unit_id(unit.custom_data)
            except ReplayError:
                unit_id = None
            cached = self._unit_card_creation = unit.custom_data, unit_id, _creation_owner(unit.custom_data)
        _, unit_id, owner = cached
        representative = ''
        if unit_id in self._infantry_ids:
            meshes = self._assets3d[1]
            if SHARED_INFANTRY_KEY in meshes:
                representative = tr('班组简化模型')
            elif unit_id in meshes:
                representative = tr('班组代表模型（静态）')
        if self._unit_representative_label.text() != representative:
            self._unit_representative_label.setText(representative)
        self._unit_representative_label.setToolTip(
            tr('一个人形代表一个班组，不表示剩余人数。')
            if representative and SHARED_INFANTRY_KEY in self._assets3d[1] else '')
        self._unit_representative_label.setVisible(bool(representative))
        record = self._database_records('Units').get(unit_id, {})
        ammo_life = (self._firing_index.ammo_lifetime_for(key, self._position)
                     if key is not None and self._firing_index is not None else None)
        identity = ammo_life.loadout if ammo_life is not None else None
        if identity is not None and (identity.unit_id != unit_id or (owner is not None and identity.player_id != owner)):
            identity = None
        verified_identity = identity if identity is not None and not identity.conflicted else None
        weapons = None
        loadout = ()
        if verified_identity is not None:
            weapons = ammo_life.weapons
            loadout = ammo_life.rows(self._position)
        elif ammo_life is not None:
            from badata.replay.replay_unit_ammo import ReplayAmmoRow

            # Shot observations bind to the proven birth, not its configuration.
            loadout = tuple(ReplayAmmoRow(ammo_id, None, count, None)
                            for ammo_id, count in sorted(ammo_life.shot_counts(self._position).items()))
        configuration_details = None
        if verified_identity is not None and verified_identity.option_ids is not None:
            configuration_key = unit_id, verified_identity.option_ids
            if configuration_key not in self._configuration_details_cache:
                self._configuration_details_cache[configuration_key] = recorded_configuration_details(
                    unit_id, verified_identity.option_ids, self._configuration_tables)
            configuration_details = self._configuration_details_cache[configuration_key]
        self._unit_card.set_unit(
            unit, name=record.get('HUDName') or record.get('Name') or '',
            weapons=weapons,
            player=self._player_names.get(owner, ''),
            loadout=loadout,
            projectiles=self._active_projectiles, ammo_records=self._database_records('Ammunitions'),
            ammo_loading=self._shell_job is not None, ammo_error=self._firing_index_error,
            option_ids=verified_identity.option_ids if verified_identity is not None else None,
            option_source=verified_identity.source if verified_identity is not None else None,
            configuration_details=configuration_details,
            unit_record=self._unit_with_artwork(unit_id, record),
            side=self._frame_sides.get(str(unit.net_id)), cursor_ms=self._position,
            catalog_unit_id=unit_id if type(unit_id) is int and record else None,
            weapon_records=self._database_records('Weapons') if key is not None else {},
            ammo_hud_multipliers=self._ammo_hud_multipliers,
            lifetime_key=(self._unit_history_generation, key) if key is not None else None,
            following=self._follow_net_id == unit.net_id,
            locatable=(not self._initial_replay_pending()
                       and all(isfinite(value) for value in unit.position)
                       and ((self._view3d is not None and self.view3d_button.isChecked())
                            or (self._scene_bounds is not None and self._scene_bounds._is_valid()))),
        )
        self._set_unit_spotting(index, unit)
        self._update_unit_panel_visibility()

    def _spotting_occupant(self, net_id):
        if net_id is None or self._scene is None or net_id in self._scene.transport_links():
            return None
        return next((SceneUnit(uid, (), None, payload)
                     for uid, _, payload in self._scene.building_occupant_creations()
                     if uid == net_id), None)

    def _set_unit_spotting(self, history, unit):
        timeline = self._spotting
        source = self._spotting_diagnostics.get('source')
        budget_end_ms = self._spotting_diagnostics.get('budget_end_ms')
        if timeline is None:
            self._unit_card.set_spotting(stage=self._spotting_diagnostics.get('status'), source=source)
            return
        if unit is None:
            unit = self._spotting_occupant(self._selected_unit_id)
        if unit is None:
            self._unit_card.set_spotting(stage='outside_frame', source=source)
            return
        sample = timeline.sample_time_at(self._position)
        if sample is None or history is None:
            self._unit_card.set_spotting(stage='sample_unavailable', source=source, budget_end_ms=budget_end_ms)
            return
        from badata.replay.replay_spotting_identity import spotting_lifetime

        net_id = unit.net_id
        seed = self._unit_scene_seed
        join = self._spotting_checkpoint_lives.get(seed, {})
        key = spotting_lifetime(history, unit, self._position, seed, join)
        if key is None or key[1] >= sample or not timeline.supports_at(self._position, net_id, key[1]):
            self._unit_card.set_spotting(stage='unit_unavailable', source=source)
            return
        # Check endpoint identities at display time, not only at the sampled frame.
        transported = self._scene.transport_links()
        occupants = self._scene.building_occupants()
        if net_id in transported or not timeline.supports_origin_at(
                self._position, net_id, key[1], occupants.get(net_id)):
            self._unit_card.set_spotting(stage='unit_unavailable', source=source)
            return
        occupant_payloads = {uid: payload for uid, _, payload in self._scene.building_occupant_creations()}
        lives = {net_id: key[1]}
        names, thumbnail_records, evidence = {}, {}, {}
        records = self._database_records('Units')
        output = []
        omitted = 0
        for incoming in (False, True):
            rows = timeline.contacts_at(self._position, net_id, incoming=incoming, include_conditional=True)
            for other, state, started in rows:
                if (state is False or started is None or other in lives or other in transported):
                    continue
                current = self._located_unit(other)
                if current is None and other in occupant_payloads:
                    current = SceneUnit(other, (), None, occupant_payloads[other])
                if current is None:
                    continue
                life = spotting_lifetime(history, current, self._position, seed, join)
                if life is None or life[1] >= sample or not timeline.supports_origin_at(
                        self._position, other, life[1], occupants.get(other)):
                    continue
                lives[other] = life[1]
                try:
                    other_id = creation_unit_id(current.custom_data)
                    record = self._unit_with_artwork(other_id, records.get(other_id, {}))
                except ReplayError:
                    record = {}
                names[other] = record.get('HUDName') or record.get('Name') or ''
                if record:
                    thumbnail_records[other] = record
            directional_evidence = {}
            verified = tuple((other, names.get(other, ''), started, sample)
                             for other, state, started in timeline.contacts_at(
                                 self._position, net_id, incoming=incoming, active_lives=lives,
                                 evidence=directional_evidence, include_conditional=True)
                             if state is not False and started is not None)
            for other, *_ in verified:
                if other in directional_evidence:
                    evidence[incoming, other] = directional_evidence[other]
            output.append(verified)
            omitted += len(rows) - len(verified)
        displayed = {other for direction in output for other, *_ in direction}
        stage = self._spotting_diagnostics.get('status')
        partial_stage = stage if stage in ('partial_geometry', 'catalog_candidate') else None
        self._unit_card.set_spotting(*output, available=not omitted or any(output),
                                     partial=bool(omitted or partial_stage), stage=partial_stage,
                                     evidence=evidence, source=source, budget_end_ms=budget_end_ms, sample_ms=sample,
                                     thumbnail_records={uid: row for uid, row in thumbnail_records.items()
                                                        if uid in displayed})

    def _tint_selected_unit(self, net_id):
        if net_id != self._selected_unit_id:
            self._tactics.context_changed('unit')
            self._selected_lifetime = self._selected_lifetime_seed = None
        self._selected_unit_id = net_id
        if self._scene is not None:
            self._scene.select_trail_unit(net_id)
        if net_id is not None:
            self._request_shell_flights()
        self._refresh_unit_card()
        self.sensor.set_selected_unit(net_id)
        self.minimap.set_selected_unit(net_id)
        if self._view3d is not None:
            self._view3d.set_selected_unit(str(net_id) if net_id is not None and self.view3d_button.isChecked() else None)
            self._submit_selected_unit_trail()

    @Slot(float, float)
    def _on_minimap_position(self, x, z):
        self._focus_selected_unit((x, 0.0, z))

    def _focus_selected_unit(self, position):
        self._stop_following()
        self._pending_camera = None
        if self._view3d is not None and self.view3d_button.isChecked():
            self._view3d.focus_position(position)
        else:
            x, _, z = position
            self.sensor.set_viewport_center(x, z)
            if self._loader is not None:
                self._pending_camera = position

    def _close_unit_focus_panel(self):
        self._search_controls.query.clear()
        self._on_review_tab_changed(self._review_tabs.currentIndex())

    def _set_3d_coverage_visible(self, visible):
        self.coverage3d.setVisible(visible)
        self.coverage_details_button.setVisible(visible)
        self.projectile_count.setVisible(visible)
        self.shot_preview_count.setVisible(visible and self._debug_3d_active() and self.shot_preview_button.isChecked())
        if not visible and self._coverage_details is not None:
            self._coverage_details.close()

    def _show_3d_coverage_details(self):
        if self._coverage_details is None:
            panel = QDialog(self)
            panel.setWindowTitle(tr('三维覆盖详情'))
            panel.resize(620, 420)
            layout = QVBoxLayout(panel)
            self._coverage_text = QPlainTextEdit(readOnly=True)
            layout.addWidget(self._coverage_text)
            buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
            copy_report = buttons.addButton(tr('复制报告'), QDialogButtonBox.ButtonRole.ActionRole)
            copy_report.setAutoDefault(False)
            copy_report.clicked.connect(self._copy_3d_coverage_report)
            buttons.rejected.connect(panel.close)
            layout.addWidget(buttons)
            self._coverage_details = panel
        self._refresh_coverage_details()
        self._coverage_details.show()
        self._coverage_details.raise_()
        self._coverage_details.activateWindow()

    def _refresh_open_coverage_details(self):
        if self._coverage_details is not None and self._coverage_details.isVisible():
            self._refresh_coverage_details()

    def _vegetation_coverage_line(self):
        scene = (self._data.map_scene or '').casefold()
        view = self._view3d
        if self._vegetation_layer is not None and self._assets3d_loaded:
            layer = view.vegetation_layer
            if not layer.enabled:
                return tr('漫游植被：已加载，当前关闭。')
            return tr('漫游植被：已开启，当前提交 {count} 个实例批次（不是可见数）。').format(
                count=layer.rowCount())
        if self._vegetation_preview_count and self._assets3d_loaded:
            if not view.rootObject().property('showVegetationPreview'):
                return tr('局部植被：已加载固定样本，当前关闭。')
            return tr('局部植被：已开启，当前提交 {count} 个固定样本网格（不是可见数）。').format(
                count=self._vegetation_preview_count)
        if self._vegetation_layer is not None or self._vegetation_preview_count or scene in ('suwalki', 'river'):
            return tr('植被：当前地图已接入，但本场未加载可用植被图层。')
        return tr('植被：本场没有可用的已验证植被图层。')

    def _refresh_coverage_details(self):
        manager = getattr(self._app_host, 'dm', None)
        base = self.coverage3d.toolTip()
        infantry = infantry_coverage_lines(self._frame_units, manager)
        text = '\n'.join((base, self._vegetation_coverage_line(), *infantry))
        if self._coverage_text.toPlainText() != text:
            scroll = self._coverage_text.verticalScrollBar()
            position = scroll.value()
            self._coverage_text.setPlainText(text)
            scroll.setValue(position)

    def _copy_3d_coverage_report(self):
        QApplication.clipboard().setText(self._coverage_text.toPlainText())

    def _fallback_3d(self, message, exc):
        self._replay_3d_failed = True
        self.view3d_button.setEnabled(False)
        self._cancel_pending_pick()
        self._clear_visual_poses()
        # Do not retry updates in a partially populated scene.
        failed, self._view3d = self._view3d, None
        self._coverage_tooltip_key = None
        self._assets3d_loaded = False
        self._building_remnant_cache = None
        if failed is not None:
            failed.hide()
            failed.vegetation_layer.set_data(None)
            failed.set_forest_visibility(())
            self._viewport.removeWidget(failed)
            failed.deleteLater()
        with QSignalBlocker(self.view3d_button):
            self.view3d_button.setChecked(False)
        self._viewport_host.overlay.setVisible(self.view3d_button.isChecked() and self._data is not None)
        self._viewport_status.setText(message)
        self._viewport_status.setToolTip(str(exc))
        self._viewport_status.show()
        self.sensor.setVisible(self._data is not None)
        self._update_follow_camera()
        self._set_3d_coverage_visible(False)
        self.reset_camera_button.hide()
        self._refresh_unit_focus_details()
        self.screenshot_button.hide()
        self.fullscreen_button.hide()
        self._fullscreen_shortcut.setEnabled(False)
        self._exit_3d_fullscreen()
        self._view3d_options.setVisible(self._data is not None)
        self._thumbnail_mode.hide()
        self._aoe_button.hide()
        self.replay_debug_button.hide()
        self.camera_overlay_button.hide()
        self.forest_visibility_button.hide()
        self._sync_replay_debug_visibility()
        if self._scene_runtime_error is None:
            self.status.setToolTip(message + '\n' + str(exc))

    def _prepare_3d_view(self, *, reset_camera=True):
        self._set_3d_camera_overlay(self.camera_overlay_button.isChecked())
        self._apply_replay_overlays()
        if not self._assets3d_loaded:
            self._building_remnant_cache = None
            self._view3d.set_assets(*self._assets3d, infantry_ids=self._infantry_ids)
            models, ammo_keys = self._projectile_models
            self._view3d.set_projectile_models(models, ammo_keys=ammo_keys)
            self._view3d.set_static_instances(
                ((mesh, QVector3D(*position), QQuaternion(*rotation), QVector3D(*scale))
                    for mesh, position, rotation, scale in (*self._brick_instances, *self._panel_instances,
                                                             *self._construction_instances, *self._vapp_instances,
                                                              *self._voo_instances, *self._vbig_instances,
                                                               *self._hub_instances, *self._extra_instances,
                                                               *self._remaining_instances, *self._intact_buildings[1])),
                panel_meshes=tuple(mesh for mesh, *_ in self._panel_instances),
                building_rows=self._garrison_building_rows)
            if reset_camera:
                self._view3d.reset_camera()
            if self._vegetation_layer is not None:
                self._view3d.set_vegetation_layer(self._vegetation_layer)
            self._assets3d_loaded = True
            if self.forest_visibility_button.isChecked():
                self._set_forest_visibility(True)
        if self._debug_3d_active():
            self._apply_nominal_water(self.nominal_water_button.isChecked())
            self._apply_vegetation_preview(self.vegetation_preview_button.isChecked())
        else:
            self._restore_visual_defaults()
        self._sync_follow_indicators()
        self._show_3d_frame()

    def _unit_submission_report(self, view, submission):
        meshes = view.missing_models[:3]
        key = get_language(), submission, meshes
        if key == self._submission_report_key:
            return self._submission_report_lines
        labels = {
            'unresolved_unit_id': '无法解码单位数据库 ID',
            'missing_mesh': '没有可用的单位网格',
            'invalid_position': '有网格，但坐标超出 3D 可用范围',
            'unusable_rotation': '有网格，但旋转缺失或不可用',
            'unusable_scale': '有网格，但缩放缺失或不可用',
            'merged_duplicate_net_id': '通过模型校验的重复 NetId 合并为同一行',
        }
        lines = [tr('当前帧：{located} 个已定位记录，{submitted} 行模型已提交，{unsubmitted} 条记录未单独提交。').format(
            located=submission.located, submitted=submission.submitted, unsubmitted=submission.unsubmitted)]
        for reason, count in submission.reasons:
            lines.append(tr('{reason}：{count}').format(reason=tr(labels[reason]), count=count))
        if meshes:
            lines.append(tr('缺少网格的单位数据库 ID 示例（最多 3 项）：{ids}').format(
                ids='，'.join(f'{unit_id} × {amount}' for unit_id, amount in meshes)))
        self._submission_report_key = key
        self._submission_report_lines = tuple(lines)
        return self._submission_report_lines

    def _clear_visual_poses(self):
        self._pose_buffer.clear()
        self._visual_poses = {}

    def _update_visual_poses(self):
        if self._scene is None or self._position >= self._end:
            self._clear_visual_poses()
            return
        self._visual_poses = self._pose_buffer.update(
            self._frame_units, self._scene.visual_pose_samples(), monotonic_ns() / 1_000_000)

    def _garrison_anchor(self, building_id):
        anchor = self._garrison_building_anchors.get(building_id)
        if anchor is not None:
            return anchor
        corners = self._colliders.get(building_id)
        if not corners:
            return None
        x = sum(x for x, _ in corners) / len(corners)
        z = sum(z for _, z in corners) / len(corners)
        y = _terrain_height(self._shell_ground, x, z)
        return (x, y, z) if y is not None and all(map(isfinite, (x, y, z))) else None

    def _3d_garrisons(self):
        if self._scene is None or not self._infantry_ids:
            return {}
        result = {}
        for net_id, building_id, payload in self._scene.building_occupant_creations():
            try:
                if creation_unit_id(payload) in self._infantry_ids:
                    result[net_id] = building_id, payload
            except ReplayError:
                continue
        return result

    def _submit_3d_units(self):
        garrisons = self._3d_garrisons()
        units, poses = self._frame_units, self._visual_poses
        if garrisons:
            units = tuple(unit for unit in units if unit.net_id not in garrisons)
            poses = {net_id: pose for net_id, pose in poses.items() if net_id not in garrisons}
        occupants = {}
        for net_id, (building_id, payload) in garrisons.items():
            side = self._player_sides.get(_creation_owner(payload))
            occupants.setdefault(building_id, []).append((str(net_id), creation_unit_id(payload), side))
        rows = tuple((key, anchor, tuple(sorted(squads))) for key, squads in sorted(occupants.items())
                     if (anchor := self._garrison_anchor(key)) is not None)
        thumbnails = self._view3d.set_garrisons(rows)
        self._view3d.set_units(units, confirmed_sides=self._frame_sides,
                               visual_poses=poses, unit_records=self._database_records('Units'),
                               garrison_thumbnails=thumbnails, player_names=self._player_names)
        self._submit_selected_unit_trail(garrisons)
        self._update_follow_camera()

    def _submit_selected_unit_trail(self, garrisons=None):
        positions = (self._scene.selected_unit_trail()
                     if self._scene is not None and self._selected_unit_id is not None
                     and self.view3d_button.isChecked()
                     and self._selected_unit_id not in (self._3d_garrisons() if garrisons is None else garrisons)
                     else ())
        self._view3d.set_selected_unit_trail(positions)

    def _submit_3d_smoke(self):
        clouds = self._smoke_model.at(self._position).clouds if self._smoke_model is not None else ()
        self._view3d.set_smoke_clouds(clouds)

    def _submit_3d_projectiles(self, sample_ms=None):
        self._submit_3d_smoke()
        # Pause and seek use the exact cursor time so stalled trails keep their age.
        if sample_ms is None:
            sample_ms = self._position
        rows = self._scene.projectiles(sample_ms=sample_ms) if self._scene is not None else ()
        self._active_projectiles = rows
        self._view3d.set_projectiles(rows)
        if self._selected_unit_id is not None:
            self._refresh_unit_card()
        # D4 removes the active marker at the cursor, so its terminal trail starts there too.
        terminal = self._scene.projectile_terminal_trails(sample_ms=self._position) if self._scene is not None else ()
        self._view3d.set_projectile_terminal_trails(terminal)
        self._view3d.set_terminal_aoe(sample_terminal_aoe(terminal, self._stock_aoe_ammunition, self._position))
        text = tr('已记录发射物：{count}').format(count=self._view3d.projectiles.rowCount())
        if self.projectile_count.text() != text:
            self.projectile_count.setText(text)

    def _set_shot_preview(self, enabled):
        if self._debug_3d_active():
            self.shot_preview_count.setVisible(enabled)
            self._submit_shot_previews()

    def _stock_ammunition_rows(self):
        manager = getattr(self._app_host, 'dm', None)
        if not (getattr(manager, '_table_resource_dir', None) or getattr(manager, 'unity_resource_path', None)):
            return ()
        return manager.base_tables.get('Ammunitions', ())

    def _stock_shell_ammunition(self):
        return _shell_parameters(self._stock_ammunition_rows())

    def _request_shell_flights(self):
        if self._loader is not None or self._shell_loaded or self._shell_job is not None or self._scene_streams is None:
            return
        if getattr(self._data, 'freedom_match', None) is not None:
            return  # The archive has no verified matching ballistic catalog.
        ammunition = (_shell_parameters(self._replay_records.get('Ammunitions', {}).values())
                      if self._replay_records is not None else self._stock_shell_ammunition())
        job = _LoadShellFlights(self._scene_streams, ammunition, self._shell_ground, self._fixed_stock_ammo_resolver)
        self._shell_job = job.cancel
        self._shell_token = job.token
        job.result.ready.connect(self._shell_flights_ready, Qt.QueuedConnection)
        # Keep the signal emitter alive independently of the auto-deleted runnable.
        self._shell_result = job.result
        QThreadPool.globalInstance().start(job)

    def _cancel_shell_flights(self):
        if self._shell_job is not None:
            self._shell_job.set()
        self._shell_job = self._shell_token = None

    @Slot(object, str)
    def _shell_flights_ready(self, payload, error):
        token, flights, index = payload
        if token is not self._shell_token:
            return
        self._shell_job = self._shell_token = None
        self._shell_loaded = True
        self._shell_flights = flights
        self._firing_index = index
        self._firing_index_error = (error or tr('无法读取弹药索引。')) if index is None else ''
        self._refresh_unit_card()
        if error:
            self.shot_preview_count.setToolTip(error)
        if self._view3d is not None and self.view3d_button.isChecked():
            self._submit_shot_previews()

    def _submit_shot_previews(self):
        if not self._debug_3d_active():
            self._view3d.set_shell_flights((), self._position)
            return
        self._request_shell_flights()
        flights = self._shell_flights.active_at(self._position) if self.shot_preview_button.isChecked() else ()
        count, hints = self._view3d.set_shell_flights(flights, self._position)
        text = (tr('正在准备估算炮弹轨迹…') if self._shell_job is not None else
                tr('估算炮弹飞行：{count}（扣血线索：{hints}）').format(count=count, hints=hints))
        if self.shot_preview_count.text() != text:
            self.shot_preview_count.setText(text)
        self._refresh_shot_debug_table()

    def _refresh_shot_debug_table(self):
        rows = self._shell_flights.debug_near(self._position)
        if rows == self._shot_debug_rows:
            return
        self._shot_debug_rows = rows
        reasons = {
            'matched': '唯一线索', 'no_sample': '无扣血样本', 'ambiguous': '候选有歧义',
            'conflict': '其他事件冲突', 'unavailable': '证据不足',
        }
        table = self.shot_debug_table
        table.setRowCount(len(rows))
        for index, row in enumerate(rows):
            candidates = ', '.join(f'{item.time_ms} / {item.delta:g}' if item.delta is not None
                                   else f'{item.time_ms} / —' for item in row.candidates)
            omitted = row.candidate_count - len(row.candidates)
            if omitted > 0:
                candidates += f' … (+{omitted})'
            values = (row.event_id, row.time_ms, row.nominal_time_ms, candidates or None,
                      row.estimate_time_ms, tr(reasons.get(row.reason, '证据不足')))
            for column, value in enumerate(values):
                cell = QTableWidgetItem('—' if value is None else str(value))
                if column == 3 and row.nominal_time_ms is not None and row.candidates:
                    cell.setToolTip('\n'.join(
                        f'{item.time_ms} ms · ' + tr('相对名义到达：{offset} ms').format(
                            offset=f'{item.time_ms - row.nominal_time_ms:+d}')
                        for item in row.candidates
                    ))
                table.setItem(index, column, cell)

    def _update_building_remnants(self):
        scene = self._scene
        cache_key = (self._view3d, scene, scene.building_revision if scene is not None else None)
        cached = self._building_remnant_cache
        if cached is not None and cached[0] == cache_key:
            return cached[1]
        self._building_remnant_cache = None
        evidence = scene.building_appearance_evidence() if scene is not None else ()
        destroyed = {}
        for key, pending, state in evidence:
            slots = self._remnant_slots.get(key)
            if not pending:
                destroyed[key] = confirmed_checkpoint_remnant(state, slots)
                continue
            request = scene.building_destruction_request(key)
            # The native random-slot sentinel does not identify the chosen mesh.
            if request is not None and request.native_remain_index >= 0:
                candidates = request.destruction_remnant_candidates(slots)
                if len(candidates) == 1:
                    destroyed[key] = candidates[0]
        variants = [(row, key, mesh, 'CityB_Panel_1_D2' if key == -866892430 else 'CityB_Panel_2_D2', 2)
                    for row, (key, mesh, *_) in self._panel_d2_rows.items()]
        variants.extend((row, key, mesh, f'\u0421CityB_Panel_1_D{slot + 1}', slot + 1)
                        for row, (slot, (key, mesh, *_)) in self._cyrillic_remnant_rows.items())
        if self._panel_d3_row is not None:
            key, mesh, *_ = self._panel_d3
            variants.append((self._panel_d3_row, key, mesh, 'CityB_Panel_2_D3', 3))
        if self._construction_d3 is not None:
            key, mesh, *_ = self._construction_d3
            row = len(self._brick_instances) + len(self._panel_instances)
            variants.append((row, key, mesh, 'Building_construction_2D3', 3))

        remnant_keys = set()
        shown = Counter()
        supported = 0
        for row, key, mesh, expected, level in variants:
            exact = self._garrison_building_rows.get(key) == row
            visible = exact and destroyed.get(key) == expected
            self._view3d.set_static_variant(row, mesh, enabled=visible)
            supported += exact
            if visible:
                remnant_keys.add(key)
                shown[level] += 1

        hidden_rows, confirmed_rows, markers = [], [], []
        for key, pending, _ in evidence:
            if (not pending or key in remnant_keys) and (row := self._garrison_building_rows.get(key)) is not None:
                confirmed_rows.append(row)
                if key not in remnant_keys:
                    hidden_rows.append(row)
            if not pending and key not in remnant_keys and (anchor := self._garrison_anchor(key)) is not None:
                markers.append((anchor, 'unknown'))
        # Resolve the variant first; pass destruction before the garrison tint update.
        self._view3d.set_building_destruction(tuple(hidden_rows), tuple(confirmed_rows), tuple(markers))
        counts = shown[2], shown[3], supported
        # Publish only after every variant update succeeds; never cache a partial pass.
        self._building_remnant_cache = (cache_key, counts)
        return counts

    def _show_3d_frame(self, projectile_sample_ms=None):
        d2_count, d3_count, supported = self._update_building_remnants()
        view = self._view3d
        view.set_objectives(self._objective_frame_3d)
        self._submit_3d_units()
        self._submit_3d_projectiles(projectile_sample_ms)
        self._submit_shot_previews()
        self._refresh_unit_focus_details()
        submission = view.unit_submission
        static_count = view.static_models.rowCount()
        key = (self._unit_history_generation, view, get_language(), submission, view.missing_models[:3],
               d2_count, d3_count, supported, static_count,
               view.lmtv_chassis_count, view.infantry_model_count,
               SHARED_INFANTRY_KEY in self._assets3d[1])
        if key != getattr(self, '_coverage_tooltip_key', None):
            self._coverage_tooltip_key = key
            self._update_3d_coverage_text(view, submission, static_count, d2_count, d3_count, supported)
        self._refresh_open_coverage_details()

    def _update_3d_coverage_text(self, view, submission, static_count, d2_count, d3_count, supported):
        caption = tr('静态模型：{count}/{total} 个已定位单位').format(
            count=submission.submitted, total=submission.located)
        if self.coverage3d.text() != caption:
            self.coverage3d.setText(caption)
        ground_count, scenery_count, bridge_count = self._map_geometry_counts
        details = [
            tr('单位颜色仅表示创建记录中的归属：Alpha 蓝、Bravo 红；未知保留中性色。不表示当前控制权或视野。'),
            tr('本机地图素材：{ground} 块高度场，{scenery} 个静态场景网格。').format(
                ground=ground_count, scenery=scenery_count),
            tr('单位计数是当前帧提交的模型行数，不是镜头内可见数，也不代表原版可见性。'),
            *self._unit_submission_report(view, submission),
            tr('未还原步兵个体站位、桥梁损毁、全图植被或原版动态水面。'),
            tr('缺失单位网格不使用替代模型。可在小地图查看已定位单位。'),
        ]
        if self._nominal_water_count:
            details.append(tr('静态水面（默认开启，可关闭）：{count} 份原版未位移网格，不含波浪或最终水线。').format(
                count=self._nominal_water_count))
        if self._vegetation_layer is not None:
            details.append(tr('漫游植被（默认开启，可关闭）：按镜头目标附近分块显示本地图的棱面树木和灌木，使用原版树种与位姿。不含草地，也不复现原版可见性。'))
        elif self._vegetation_preview_count:
            if (self._data.map_scene or '').casefold() == 'river':
                details.append(tr('可选局部植被：仅显示 River 固定 96 × 96 米区域的 12 处原版树木和灌木，不含草地或原版可见性规则。'))
            else:
                details.append(tr('可选局部植被：仅显示 Suwalki 的 96 × 96 米原始树木和灌木样本，不含草地或原版自动细节切换。'))
        if bridge_count:
            details.append(tr('静态场景中包含 {count} 个已载入桥段，不是独立桥梁数量。').format(count=bridge_count))
        if self._skipped_ground:
            details.append(tr('跳过 {count} 块转换失败的高度场，地图可能有缺口。').format(count=self._skipped_ground))
        scene, instances, skipped = self._intact_buildings
        if instances or skipped:
            details.append(tr('{scene}：{count} 处完好建筑，{skipped} 处原点不在已载入地形范围内；不切换残骸。').format(
                scene=scene, count=len(instances), skipped=skipped))
        if self._brick_instances:
            details.append(tr('城区砖楼：{count} 处共享原版 LOD1 网格。').format(count=len(self._brick_instances)))
        if self._panel_instances:
            details.append(tr('城区板楼：{count} 处共享原版 LOD1 网格。').format(count=len(self._panel_instances)))
        if self._construction_instances:
            details.append(tr('施工建筑：1 处原版网格。'))
        if self._vapp_instances:
            details.append(tr('VApp 建筑：{count} 处共享原版 LOD1 网格。').format(count=len(self._vapp_instances)))
        if self._voo_instances:
            details.append(tr('VOO 建筑：{count} 处共享原版 LOD1 网格。').format(count=len(self._voo_instances)))
        if self._vbig_instances:
            details.append(tr('VBig 建筑：{count} 处共享原版 LOD1 网格。').format(count=len(self._vbig_instances)))
        if self._hub_instances:
            details.append(tr('商业枢纽：{count} 处共享原版 LOD1 网格。').format(count=len(self._hub_instances)))
        if self._extra_instances:
            details.append(tr('农场管理楼、仓储与补充板楼：{count} 处共享原版 LOD1 网格。').format(count=len(self._extra_instances)))
        if self._remaining_instances:
            details.append(tr('其余建筑：{count} 处共享原版 LOD1 网格。').format(count=len(self._remaining_instances)))
        if self._building_layer_count or static_count:
            details.append(tr('已载入建筑：{instances} 处独立放置，另有 {layers} 个合并建筑层。').format(
                instances=static_count, layers=self._building_layer_count))
            details.append(tr('建筑计数是提交到场景的放置或图层，不是镜头内可见数。'))
            details.append(tr('建筑销毁请求只显示待确认标记。检查点确认后，使用已核验的残骸；无可用残骸时，仅隐藏能精确匹配的独立建筑模型。合并建筑层不变。'))
            if supported:
                details.append(tr('Suwalki 建筑按场景库位姿展示。{count} 处建筑支持检查点残骸预览，无倒塌动画。').format(count=supported))
                if d2_count:
                    details.append(tr('当前显示检查点 D2 残骸：{count} 处。').format(count=d2_count))
                if d3_count:
                    details.append(tr('当前显示检查点 D3 残骸：{count} 处。').format(count=d3_count))
        elif ground_count and self._data is not None and self._data.map_scene:
            details.append(tr('{scene}：本场未载入建筑图层。').format(scene=self._data.map_scene))
        if view.infantry_model_count:
            label = tr('班组简化模型') if SHARED_INFANTRY_KEY in self._assets3d[1] else tr('班组代表模型（静态）')
            details.append(f'{label} · {view.infantry_model_count}')
            if SHARED_INFANTRY_KEY in self._assets3d[1]:
                details.append(tr('一个人形代表一个班组，不表示剩余人数。'))
        if view.lmtv_chassis_count:
            details.append(tr('SLAMRAAM / MML：{count} 个使用静态模型。按预制体静止姿态显示，装填和部署状态未还原。补充网格加载失败时仅显示车身。').format(
                count=view.lmtv_chassis_count))
        text = '\n'.join(details)
        if self.coverage3d.toolTip() != text:
            self.coverage3d.setToolTip(text)

    def _store_scene_assets(self, data, assets3d, forest_visibility, projectile_models, vegetation_layer, brick_instances, panel_instances, vapp_instances, voo_instances, vbig_instances, hub_instances, extra_instances, remaining_instances, intact_buildings, construction, panel_d3, panel_d2, cyrillic_remnants, skipped_ground, *, infantry_ids=frozenset(), garrison_placements=None):
        self._assets3d = (assets3d[0], assets3d[1] or {})
        self._infantry_ids = infantry_ids
        self._forest_visibility = forest_visibility
        with QSignalBlocker(self.forest_visibility_button):
            self.forest_visibility_button.setChecked(bool(self._forest_visibility))
        self.forest_visibility_button.setToolTip(tr('显示游戏地图中可能影响视野的林地范围，不表示不可穿透的遮挡。'))
        self._projectile_models = projectile_models if projectile_models is not None else ({}, {})
        self._vegetation_layer = vegetation_layer
        if vegetation_layer is not None:
            self.vegetation_preview_button.setText(tr('漫游植被'))
            self.vegetation_preview_button.setToolTip(tr('按原版树种和位姿显示镜头目标附近的棱面树木和灌木；不含草地或原版可见性规则。'))
        else:
            self.vegetation_preview_button.setText(tr('局部植被'))
            self.vegetation_preview_button.setToolTip(
                tr('仅显示 River 固定 96 × 96 米区域的 12 处原版树木和灌木，不包含草地或原版可见性规则。')
                if (data.map_scene or '').casefold() == 'river' else
                tr('仅显示 Suwalki 固定 96 × 96 米区域的 16 处原版树木和灌木，不包含草地或原版可见性规则。'))
        self._brick_instances = brick_instances
        self._panel_instances = panel_instances
        self._vapp_instances = vapp_instances
        self._voo_instances = voo_instances
        self._vbig_instances = vbig_instances
        self._hub_instances = hub_instances
        self._extra_instances = extra_instances
        self._remaining_instances = remaining_instances
        self._intact_buildings = intact_buildings if intact_buildings is not None else ('', (), 0)
        intact, damaged = construction
        self._construction_instances = (intact[1:],) if intact is not None else ()
        self._construction_d3 = (damaged if intact is not None and damaged is not None
                                 and intact[0] == damaged[0] and intact[2:] == damaged[2:] else None)
        self._panel_d3 = panel_d3
        self._panel_d3_row = None
        pose_rows = {}
        for i, row in enumerate(panel_instances, start=len(brick_instances)):
            pose_rows.setdefault(row[1:], []).append(i)
        if panel_d3 is not None:
            matches = pose_rows.get(panel_d3[2:], ())
            if len(matches) == 1:
                self._panel_d3_row = matches[0]
        self._panel_d2_rows = {}
        d2_matches = [(i, row) for row in panel_d2 for i in pose_rows.get(row[2:], ())
                      if len(pose_rows[row[2:]]) == 1 and i != self._panel_d3_row]
        counts = Counter(i for i, _ in d2_matches)
        self._panel_d2_rows = {i: row for i, row in d2_matches if counts[i] == 1}
        cyrillic_matches = [(i, (slot, row)) for slot, row in cyrillic_remnants
                            for i in pose_rows.get(row[2:], ()) if len(pose_rows[row[2:]]) == 1
                            and i != self._panel_d3_row and i not in self._panel_d2_rows]
        counts = Counter(i for i, _ in cyrillic_matches)
        self._cyrillic_remnant_rows = {i: variant for i, variant in cyrillic_matches if counts[i] == 1}
        # Only asset rows already joined by exact placement identity may be tinted.
        building_rows = [(row[0], i) for i, row in self._panel_d2_rows.items()]
        building_rows.extend((row[0], i) for i, (_, row) in self._cyrillic_remnant_rows.items())
        if self._panel_d3_row is not None:
            building_rows.append((panel_d3[0], self._panel_d3_row))
        if intact is not None:
            building_rows.append((intact[0], len(brick_instances) + len(panel_instances)))
        id_counts = Counter(key for key, _ in building_rows)
        row_counts = Counter(i for _, i in building_rows)
        exact_rows, anchors = garrison_placements if garrison_placements is not None else (None, {})
        if garrison_placements is not None and garrison_placements is getattr(
                self._intact_buildings[1], 'garrison_placements', None):
            offset = sum(map(len, (self._brick_instances, self._panel_instances, self._construction_instances,
                                   self._vapp_instances, self._voo_instances, self._vbig_instances,
                                   self._hub_instances, self._extra_instances, self._remaining_instances)))
            exact_rows = {uid: offset + row for uid, row in exact_rows.items()}
        self._garrison_building_rows = (exact_rows if exact_rows is not None else
                                        {key: i for key, i in building_rows
                                         if id_counts[key] == 1 and row_counts[i] == 1})
        self._garrison_building_anchors = anchors
        layers = assets3d[0]
        ground_count = sum(len(layer) == 3 for layer in layers)
        surfaces = Counter(layer[3] for layer in layers if len(layer) >= 4)
        self._building_layer_count = surfaces['buildingPreview']
        self._nominal_water_count = surfaces['nominalWater']
        self._vegetation_preview_count = surfaces['vegetationPreview']
        # Only verified available layers are selected by default. Keep manual toggles.
        with QSignalBlocker(self.nominal_water_button), QSignalBlocker(self.vegetation_preview_button):
            self.nominal_water_button.setChecked(bool(self._nominal_water_count))
            self.vegetation_preview_button.setChecked(vegetation_layer is not None)
        default_scenery = len(layers) - ground_count - self._nominal_water_count - self._vegetation_preview_count
        self._map_geometry_counts = ground_count, default_scenery, surfaces['bridge']
        self._skipped_ground = skipped_ground

    def set_replay(self, data, *, streams=None, bounds=None, scene_error='', stock_map=None,
                   colliders=None, remnant_slots=None, assets3d=((), None), brick_instances=(), panel_instances=(), panel_d3=None,
                   panel_d2=(), cyrillic_remnants=(), construction=(None, None), vapp_instances=(), voo_instances=(), vbig_instances=(), hub_instances=(), extra_instances=(), remaining_instances=(),
                   skipped_ground=0, intact_buildings=None, vegetation_layer=None, shell_ground=(), shell_flights=None,
                   projectile_models=None, fixed_stock_ammo_resolver=None, firing_index=None,
                   index_error='', preview_error='', stock_aoe_ammunition=None, configuration_tables=None,
                   events_index=None, events_error='', replay_id=None, unit_history=None, forest_visibility=(),
                   infantry_ids=frozenset(), garrison_placements=None,
                   objective_index=None, objective_layout=(), objective_estimate=None, objective_team_sides=None, spotting=None,
                   spotting_diagnostics=None, spotting_checkpoint_lives=None, smoke=None, _initial_stage=False,
                   replay_catalog=None, replay_artwork=None, fa_display_note='', confirmed_stock=None,
                   borrowed_artwork=None, excluded_fa_ids=frozenset()):
        self._tactics.reset()
        if not _initial_stage:
            self._replay_generation += 1
        self._analytics_path = self._analytics_digest = None
        self._loss_context = None
        self.sensor.set_viewport_center()
        self._cancel_scene_seek()
        self._clear_seek_result()
        self._replay_catalog = replay_catalog
        self._borrowed_artwork = borrowed_artwork or {}
        self._excluded_fa_ids = excluded_fa_ids
        replay_tables = replay_catalog.tables if replay_catalog is not None else confirmed_stock
        self._replay_records = ({table: {row['Id']: row for row in rows if type(row.get('Id')) is int}
                                 for table, rows in replay_tables.items()} if replay_tables is not None else None)
        self._install_replay_artwork(replay_artwork)
        self._smoke_model = None
        self._objective_index = objective_index
        self._objective_estimate = objective_estimate
        self._objective_team_sides = dict(objective_team_sides or ())
        self._objective_layout = objective_layout
        self._objective_frame = self._objective_frame_3d = ()
        for sensor in (self.sensor, self.minimap):
            sensor.set_objectives(())
        self._spotting = spotting
        self._spotting_diagnostics = dict(spotting_diagnostics or {})
        self._spotting_checkpoint_lives = dict(spotting_checkpoint_lives or {})
        self._unit_history_index = unit_history
        self._unit_history_generation = object()
        self._pending_map_frame = None
        self._map_submitted.clear()
        self._unit_scene_seed = None
        self._selected_lifetime = self._selected_lifetime_seed = None
        self._review.bind_replay(replay_id)
        if _initial_stage:
            self._event_browser.set_loading()
        elif events_index is None:
            self._event_browser.set_error(events_error)
        else:
            self._event_browser.set_index(events_index)
        if not _initial_stage:
            self._cancel_replay_load()
        self._pause()
        self._cancel_shell_flights()
        self._shell_ground = tuple(shell_ground)
        self._fixed_stock_ammo_resolver = fixed_stock_ammo_resolver
        self._stock_aoe_ammunition = stock_aoe_ammunition or {}
        # Only the replay-matched, hash-verified original snapshot feeds the native HUD.
        self._ammo_hud_multipliers = {
            ammo_id: multiplier for ammo_id, row in self._stock_aoe_ammunition.items()
            if type(ammo_id) is int and type(multiplier := row.get('HUDMultiplier')) is int and multiplier > 0
        }
        self._building_remnant_cache = None
        self._shell_flights = shell_flights if shell_flights is not None else ShellFlights()
        self._shell_loaded = shell_flights is not None or firing_index is not None or bool(index_error)
        self.shot_preview_count.setToolTip(preview_error or index_error or self.shot_preview_button.toolTip())
        self._cancel_pending_pick()
        self._tint_selected_unit(None)
        self._stop_following()
        self._player_sides = dict(data.player_sides)
        self._frame_side_source = None
        self._map_contacts_cache = self._map_annotations_cache = self._map_occupants_cache = None
        self._player_names = dict(data.player_names)
        self._close_unit_focus_panel()
        self._firing_index = firing_index
        self._configuration_tables = configuration_tables
        self._configuration_details_cache.clear()
        self._firing_index_error = index_error
        self._stock_unit_categories = self._load_stock_unit_categories()
        if replay_tables is not None:
            rows = replay_tables.get('Units', ())
            counts = Counter(row.get('Id') for row in rows)
            self._stock_unit_categories = {
                uid: category for row in rows if type(uid := row.get('Id')) is int
                and counts[uid] == 1 and type(category := row.get('CategoryType')) is int
                and 0 <= category <= 6
            }
        self._active_projectiles = ()
        if self._view3d is not None:
            self._view3d.set_smoke_clouds(())
        self._smoke_model = smoke
        self.view3d_button.setChecked(False)
        self._replay_3d_failed = False  # Only a new replay may attempt a fresh 3D view.
        with QSignalBlocker(self.replay_debug_button):
            self.replay_debug_button.setChecked(False)
        if self._assets3d_loaded:
            if self._vegetation_layer is not None:
                self._view3d.set_vegetation_layer(None)
            self._view3d.set_assets((), {})
            self._view3d.set_static_instances(())
            self._assets3d_loaded = False
        self._store_scene_assets(data, assets3d, forest_visibility, projectile_models, vegetation_layer, brick_instances, panel_instances, vapp_instances, voo_instances, vbig_instances, hub_instances, extra_instances, remaining_instances, intact_buildings, construction, panel_d3, panel_d2, cyrillic_remnants, skipped_ground, infantry_ids=infantry_ids, garrison_placements=garrison_placements)
        self.view3d_button.setEnabled(True)
        self._viewport_status.setText(tr('正在准备三维场景…'))
        self._viewport_status.setToolTip('')
        if _initial_stage:
            self.view3d_button.setEnabled(False)
        self._data = data
        self.sensor.set_map(stock_map)
        self.minimap.copy_map_from(self.sensor)
        self.minimap_button.setChecked(True)
        self._colliders = colliders or {}
        self._remnant_slots = remnant_slots or {}
        self._scene_streams, self._scene_bounds = streams, bounds
        self._scene = None
        self._end = (data.duration_ms if data.duration_ms is not None else data.coverage_end_ms) or 0
        self._slider_end = min(self._end, 2_147_483_647)
        self._battle_strip.reset(self._end, self._player_names, streams is not None)
        if not _initial_stage:
            self._battle_strip.install(events_index, objective_index, objective_layout,
                                       self._objective_team_sides, self._database_records('Units'))
        usable = {point.time_ms for point in data.checkpoints
                  if point.stream_message_index is not None and 0 < point.time_ms <= self._end}
        self._points = tuple(sorted(usable | {0}))
        self._return_to_analysis = False
        saved = self._review.saved_position
        self._resume_ms = (saved if saved and saved < self._end
                           and (streams is not None or saved in self._points) else None)
        self._update_analysis_actions()
        self.markers_button.setToolTip(tr('展开文件时间标记；双击条目跳到记录时间。')
                                       if self._can_seek_exactly() else
                                       tr('展开文件时间标记；双击条目跳到不晚于该标记的可用检查点或起点。'))
        markers = sorted(data.timeline, key=lambda marker: marker.time_ms)
        self._times = tuple(marker.time_ms for marker in markers)
        self.slider.set_markers(self._points, self._times, self._end)
        self._phases = tuple(marker for marker in markers if marker.is_room_phase)
        self._phase_times = tuple(marker.time_ms for marker in self._phases)
        self.events.clear()
        for marker in markers:
            item = QListWidgetItem(f'{format_time(marker.time_ms)}  {tr(marker.label)}')
            item.setData(Qt.UserRole, marker.time_ms)
            target = self._seek_target(marker.time_ms)
            tooltip = [marker.source]
            if marker.is_checkpoint and marker.time_ms not in usable:
                tooltip.append(tr('从会话开头恢复，不读取快照。') if marker.time_ms == 0 else
                               tr('此检查点不可用于跳转。'))
            if target is not None:
                tooltip.append(tr('跳转目标：{time}').format(time=format_time(target)))
            item.setToolTip('\n'.join(tooltip))
            self.events.addItem(item)
        self._active_marker = None
        map_label = data.map_name or data.map_scene
        title = f'{data.name} · {map_label}' if map_label else data.name
        match = getattr(data, 'freedom_match', None)
        self._freedom_button.setVisible(match is not None)
        if match is not None:
            title += ' · Freedom Arrow' + (f' {match.version}' if match.version else '')
            self.shot_preview_count.setToolTip(tr('缺少与回放匹配的弹道数据；不使用原版数据估算炮弹轨迹。'))
        sides = Counter(side for _, side in data.player_sides)
        if sides['Alpha'] and sides['Bravo']:
            title += f" · {sides['Alpha']}v{sides['Bravo']}"
        if match is not None and all(score is not None for score in match.scores):
            title += f' · Alpha {match.scores[0]} : {match.scores[1]} Bravo'
        self.title.setText(title)
        if data.duration_ms == 0:
            note = tr('回放时长为 0；没有可推进的时间范围。')
        elif streams is not None:
            if bounds is None:
                note = tr('实体流可推进，但没有可用的投影范围；暂不绘制单位。')
            else:
                note = tr('实体回放预览：仅显示已确认的单位坐标；未复现原版外推，跳转后位置可能与连续播放不同。')
            if data.duration_ms is None and data.coverage_end_ms is not None:
                note += ' ' + tr('仅播放可验证的时间范围；真实结束时间未知。')
        elif data.duration_ms is not None:
            note = tr('时间轴预览：时长来自已解码的会话和检查点；尚不还原游戏场景。')
        elif data.coverage_end_ms is not None:
            note = tr('仅播放可验证的时间范围；真实结束时间未知。')
        else:
            note = tr('未找到可验证的时间范围；只能查看包信息。')
        if stock_map is None:
            if data.map_scene:
                note += ' ' + tr('无已配准的小地图底图；网格仅作装饰。')
            elif data.map_name or streams is not None:
                note += ' ' + tr('未记录地图场景 ID，无法配准小地图；网格仅作装饰。')
        warnings = '\n'.join((*data.warnings, *((scene_error,) if scene_error else ())))
        if match is not None:
            if fa_display_note:
                note += ' ' + fa_display_note
            if replay_catalog is not None:
                note += ' ' + tr('回放单位资料已匹配 Freedom Arrow {version}。').format(version=replay_catalog.version)
            elif match.version is None:
                note += ' ' + tr('录像未记录 Freedom Arrow 模组版本，无法自动匹配单位资料。')
            else:
                note += ' ' + tr('本机未找到与录像版本匹配的模组，新增单位资料可能缺失。')
            if not self._objective_layout:
                note += ' ' + tr('此剧本缺少已验证的占点几何，地图不显示占点。')
        if warnings:
            note += ' ' + tr('部分回放数据不可用。')
        if not self._map_geometry_counts[0] and not _initial_stage:
            note += ' ' + tr('未载入三维地形；可查看已记录单位与时间轴。')
        self._scene_note = note
        self._scene_warnings = warnings
        self._scene_tooltip = warnings or note
        self._scene_runtime_error = None  # The incoming replay owns a new cursor.
        self._restore_scene_status()
        self._cancel_scrub()
        with QSignalBlocker(self.slider):
            self.slider.setRange(0, self._slider_end)
        self._seek_installed_replay(0)
        if _initial_stage:
            self._toggle_3d(False)
        else:
            self.view3d_button.setChecked(True)

    def _refresh_controls(self):
        enabled = not self._initial_replay_pending() and self._end > 0
        self.play.setEnabled(enabled and self._seek_job is None and self._position < self._end)
        self.speed.setEnabled(enabled)
        self.slider.setEnabled(enabled)
        self._battle_strip.setEnabled(enabled)
        self._tactics.setEnabled(enabled)
        self._tactics.toggle.setEnabled(enabled)
        has_markers = not self._initial_replay_pending() and bool(self._times)
        self.unit_focus_button.setEnabled(not self._initial_replay_pending() and self._data is not None)
        self.events.setEnabled(has_markers)
        self.markers_button.setEnabled(has_markers)
        if not self._initial_replay_pending() and not self._times:
            self.markers_button.setChecked(False)
        previous = self._previous_point()
        self.previous.setEnabled(enabled and previous is not None and previous != self._position)
        self.following.setEnabled(enabled and bisect_right(self._points, self._position) < len(self._points))

    def _can_seek_exactly(self):
        return self._scene_streams is not None and getattr(self._data, 'freedom_match', None) is not None

    def _seek_target(self, ms):
        if self._can_seek_exactly():
            return ms if 0 <= ms <= self._end else None
        return self._previous_or_at(ms)

    def seek(self, ms, *, on_done=None, resume=False, navigation=False):
        exact = self._can_seek_exactly() or (navigation and self._scene_streams is not None)
        if (self._data is None or self._initial_replay_pending() or not 0 <= ms <= self._end
                or (ms not in self._points and not exact)):
            return
        first, last = self._battle_strip.selection
        if not first <= ms < last:
            self._battle_strip.loop.setChecked(False)
        checkpoint = self._previous_or_at(ms) or 0
        old_job = self._seek_job
        resume = resume or self._timer.isActive() or (old_job is not None and old_job.resume)
        self._cancel_scene_seek()
        if exact and ms - checkpoint > 10_000:
            self._pause()
            job = _SeekScene(self._scene_streams, checkpoint, ms, self._selected_unit_id)
            job.on_done, job.resume = on_done, resume
            self._seek_job = job
            job.result.ready.connect(self._scene_seek_ready, Qt.QueuedConnection)
            self.status.setText(tr('正在还原跳转位置…'))
            self._refresh_controls()
            QThreadPool.globalInstance().start(job)
            return
        self._seek_installed_replay(ms)
        if on_done is not None:
            on_done(self._position)
        if resume and not self._timer.isActive():
            self.toggle_playback()

    def _cancel_scene_seek(self):
        job, self._seek_job = self._seek_job, None
        if job is not None:
            job.cancel.set()
            callback, job.on_done = job.on_done, None
            if callback is not None and getattr(job, 'navigation', False):
                callback(None)
            self._restore_scene_status()
            self._refresh_controls()

    @Slot(object, object, str)
    def _scene_seek_ready(self, job, scene, error):
        if job is not self._seek_job:
            return
        self._seek_job = None
        self._seek_installed_replay(job.target, prepared=(scene, error))
        if job.on_done is not None:
            job.on_done(self._position)
        if job.resume:
            self.toggle_playback()

    def _seek_installed_replay(self, ms, *, prepared=None):
        self._pending_camera = None
        # Checkpoints seed the reconstructed scene; they are not the requested cursor.
        checkpoint = self._previous_or_at(ms) or 0
        self._clear_unit_hover()
        if self._view3d is not None:
            self._view3d.clear_garrisons()
        self._unit_scene_seed = checkpoint or None
        self._unit_card.clear_projectile_selection()
        self._building_remnant_cache = None
        self._map_contacts_cache = self._map_annotations_cache = self._map_occupants_cache = None
        self._cancel_pending_pick()
        self._clear_visual_poses()
        if self._scene_streams is not None:
            try:
                if prepared is None:
                    self._scene = ScenePlayback(self._scene_streams, checkpoint, track_visual_poses=True,
                                                track_projectiles=True)
                else:
                    self._scene, error = prepared
                    if self._scene is None:
                        raise ValueError(error)
                self._scene.select_trail_unit(self._selected_unit_id)
            except ValueError as exc:
                self._scene_fallback(exc)
        self._paused_fraction = 0.0
        self._show_position(ms)
        if self._scene is not None:
            # Both checkpoint construction and consuming the target frame succeeded.
            self._scene_runtime_error = None
            self._restore_scene_status()
        if ms >= self._end:
            self._pause()
        elif self._timer.isActive():
            self._anchor = ms
            self._clock.restart()

    def _sync_slider(self):
        if not self.slider.isSliderDown():
            with QSignalBlocker(self.slider):
                self.slider.setValue(self._position * self._slider_end // self._end if self._end else 0)

    def _load_stock_unit_categories(self):
        manager = getattr(self._app_host, 'dm', None)
        resource_dir = getattr(manager, '_table_resource_dir', None) or getattr(manager, 'unity_resource_path', None)
        table_source = getattr(manager, 'table_source', None)
        # Verified snapshot tables live below their resource root. Do not use loose or modded tables.
        if resource_dir is None or table_source is None or Path(resource_dir) not in Path(table_source).parents:
            return {}
        if not (Path(resource_dir) / 'database_manifest.json').is_file():
            return {}
        categories, seen = {}, set()
        for row in manager.base_tables.get('Units', ()):
            unit_id, category = row.get('Id'), row.get('CategoryType')
            if type(unit_id) is not int or unit_id <= 0:
                continue
            if unit_id in seen:
                categories.pop(unit_id, None)
            elif type(category) is int and 0 <= category <= 6:
                categories[unit_id] = category
            seen.add(unit_id)
        return categories

    @staticmethod
    def _contact_category(custom_data, records, categories):
        if custom_data not in categories:
            try:
                unit_id = creation_unit_id(custom_data)
            except ReplayError:
                unit_id = None
            categories[custom_data] = records.get(unit_id)
        return categories[custom_data]

    def _map_contacts(self, units, sides):
        cargo = Counter(self._scene.transport_links().values()) if units else Counter()
        records = self._stock_unit_categories
        key = (cargo, sides, records, get_language())
        cached = self._map_contacts_cache
        if cached is not None and cached[0] is units and cached[1] == key:
            return cached[2]
        categories = {}
        contacts = tuple(
            ReplayContact(
                unit.position[0], unit.position[2], tr('单位') + f' {unit.net_id}' + (
                    tr(' · 已关联乘员 {count}').format(count=cargo[unit.net_id]) if cargo[unit.net_id] else ''),
                net_id=unit.net_id,
                category=self._contact_category(unit.custom_data, records, categories) if records else None,
                side=sides.get(str(unit.net_id)),
            )
            for unit in units)
        self._map_contacts_cache = units, (cargo, sides.copy(), records.copy(), get_language()), contacts
        return contacts

    def _map_buildings(self):
        scene = self._scene
        colliders, remnant_slots = self._colliders, self._remnant_slots
        cached = self._map_annotations_cache
        if cached is not None and cached[0] is scene and cached[1] == scene.building_revision:
            buildings, details = cached[2:]
        else:
            located = tuple((key, colliders[key], kind)
                            for key, kind in scene.building_markers() if key in colliders)
            buildings = tuple((corners, kind) for _, corners, kind in located)
            annotations = []
            for key, corners, kind in located:
                slots = remnant_slots.get(key)
                if not slots:
                    continue
                if kind == 'snapshot':
                    state = scene.building_checkpoint_state(key)
                    candidate = state.checkpoint_remnant_candidate(slots)
                    candidates = (candidate,) if candidate else ()
                elif kind == 'destroy':
                    request = scene.building_destruction_request(key)
                    candidates = request.destruction_remnant_candidates(slots)
                else:
                    continue
                if candidates:
                    annotations.append((corners, key, candidates))
            details = tuple(annotations)
            self._map_annotations_cache = scene, scene.building_revision, buildings, details
        occupants = tuple(Counter(scene.building_occupants().values()).items())
        cached = self._map_occupants_cache
        if cached is not None and cached[0] == occupants:
            occupied = cached[1]
        else:
            occupied = tuple((colliders[key], count) for key, count in occupants if key in colliders)
            self._map_occupants_cache = occupants, occupied
        return buildings, occupied, details

    def _refresh_staged_position(self):
        if self._data is not None:
            self._show_position(self._position)

    def _playback_frame(self):
        now = perf_counter()
        self._defer_transport = now < self._next_transport_refresh
        if not self._defer_transport:
            self._next_transport_refresh = now + 0.04
        try:
            self._tick()
        finally:
            self._defer_transport = False
        # Yield a paint turn when the tick overruns its budget by half a frame.
        # The replay clock determines which events are due.
        if self._timer.isActive() and (perf_counter() - now) * 1000 >= 1.5 * self._timer.interval():
            self._timer.start()

    def _show_position(self, ms, *, interpolate_projectiles=False):
        self._stage_refresh.stop()
        if ms != self._position:
            self._tactics.context_changed('time')
        self._position = ms
        self._review.set_position(ms)
        self._review.set_citation_context(unit=self._selected_unit_id)
        contacts = None
        units = ()
        sides = {}
        buildings = occupied = details = ()
        if self._scene is not None:
            try:
                units = self._scene.advance(ms)
                sides = (self._frame_sides if units is self._frame_units
                         and self._frame_side_source == self._player_sides
                         else confirmed_spawn_sides(units, self._player_sides))
                contacts = self._map_contacts(units, sides)
                if self._colliders:
                    buildings, occupied, details = self._map_buildings()
            except ValueError as exc:
                self._scene_fallback(exc)
                # Do not publish a partially assembled frame as a valid scene.
                contacts = None
                units = ()
                sides = {}
                buildings = occupied = details = ()
        self._frame_units = units
        self._frame_sides = sides
        if self._frame_side_source != self._player_sides:
            self._frame_side_source = self._player_sides.copy()
        elapsed = ms if self._data.coverage_end_ms is not None or self._data.duration_ms is not None else None
        # Keep only the newest frame for a hidden viewport; its Show event flushes this payload.
        if self._objective_index is not None:
            owners = self._objective_index.owners_at(ms)
            estimates = self._objective_estimate.estimates_at(ms) if self._objective_estimate is not None else {}
            markers, markers_3d = [], []
            for uid, name, x, z, y, ring, segments in self._objective_layout:
                owner = owners.get(uid)
                owner_label = (tr('归属未知') if owner is None else tr('中立') if owner == NEUTRAL_OWNER
                               else tr('归属 {owner}').format(owner=owner))
                estimate = estimates.get(uid)
                progress = estimate.progress if estimate is not None else None
                estimate_label = (tr('估算 {percent}%').format(percent=int(progress * 100))
                                  if progress is not None and 0.0 <= progress <= 1.0 else '')
                markers.append((x, y, z, name, owner_label, ring, segments, _objective_color(owner), estimate_label))
                if owner == NEUTRAL_OWNER:
                    faction_label, faction_color = tr('中立'), _objective_color(NEUTRAL_OWNER)
                else:
                    faction = self._objective_team_sides.get(owner)
                    faction_label, faction_color = {
                        'Alpha': (tr('蓝方'), '#9deeff'), 'Bravo': (tr('红方'), '#ffaba3'),
                    }.get(faction, (tr('归属未知'), _objective_color(None)))
                markers_3d.append((x, y, z, name, faction_label, ring, segments, faction_color, estimate_label))
            self._objective_frame = tuple(markers)
            self._objective_frame_3d = tuple(markers_3d)
        self._pending_map_frame = elapsed, contacts, self._scene_bounds, buildings, occupied, details, self._objective_frame
        if not self.view3d_button.isChecked():
            self._update_follow_camera()
            self._refresh_unit_focus_details()
        if self.view3d_button.isChecked():
            try:
                if self._timer.isActive():
                    self._update_visual_poses()
                # A short delay lets the reducer interpolate between observed samples.
                sample_ms = max(0, ms - 110) if interpolate_projectiles else None
                self._show_3d_frame(sample_ms)
            except (RuntimeError, ValueError, TypeError, OverflowError) as exc:
                self._fallback_3d(tr('三维帧更新失败；时间轴仍可用：'), exc)
        if not self.view3d_button.isChecked() and self._selected_unit_id is not None:
            self._active_projectiles = self._scene.projectiles(sample_ms=ms) if self._scene is not None else ()
            self._refresh_unit_card()
        for sensor in (self.sensor, self.minimap):
            if sensor.isVisible():
                self._flush_map_frame(sensor)
        self._refresh_events()
        self._refresh_controls()
        if not self._defer_transport or ms >= self._end:
            self._refresh_transport()

    def _refresh_transport(self):
        ms = self._position
        self._battle_strip.set_position(ms)
        self._sync_slider()
        end = format_time(self._end) if self._data.duration_ms is not None else (
            format_time(self._end) + ' ' + tr('已验证范围') if self._data.coverage_end_ms is not None else '—')
        current = format_time(ms) if self._data.coverage_end_ms is not None or self._data.duration_ms is not None else '—'
        clock_text = f'{current} / {end}'
        if self.time.text() != clock_text:
            self.time.setText(clock_text)
        times = self._data.session_message_times_ms
        message_text = '' if times is None else tr('会话消息：{current}/{total}').format(
            current=bisect_right(times, ms), total=len(times))
        if self.message_count.text() != message_text:
            self.message_count.setText(message_text)
        message_hint = '' if times is None else tr(
            '按会话时间戳统计，不代表已应用到场景的消息数，也不包含检查点快照消息。')
        if self.message_count.toolTip() != message_hint:
            self.message_count.setToolTip(message_hint)
        phase_index = bisect_right(self._phase_times, ms) - 1
        phase_text = tr(self._phases[phase_index].label) if phase_index >= 0 else ''
        if self._end > 0 and ms >= self._end and getattr(self._data, 'freedom_match', None) is not None:
            phase_text = tr('回放已播完')
        if self.room_phase.text() != phase_text:
            self.room_phase.setText(phase_text)

    def _flush_map_frame(self, sensor, *, force=False):
        frame = self._pending_map_frame
        if frame is None:
            return
        elapsed, contacts, bounds, buildings, occupied, details, objectives = frame
        previous = self._map_submitted.get(sensor)
        sensor.set_objectives(objectives)
        if force or previous is None or frame[3:6] != previous[3:6]:
            sensor.set_buildings(buildings, occupied=occupied, details=details)
        if force or previous is None or frame[:3] != previous[:3]:
            sensor.set_frame(elapsed, contacts=contacts, bounds=bounds)
        self._map_submitted[sensor] = frame

    def _scene_fallback(self, exc):
        # Stop consuming this cursor, but keep the source: a later checkpoint
        # can restore independently and resume past an unsupported record.
        self._map_contacts_cache = self._map_annotations_cache = self._map_occupants_cache = None
        self._clear_visual_poses()
        self._scene = None
        detail = str(exc) or type(exc).__name__
        self._scene_runtime_error = detail
        self._restore_scene_status()

    def _restore_scene_status(self):
        detail = self._scene_runtime_error
        if detail is None:
            self.status.setText(self._scene_note)
            self.status.setToolTip(self._scene_tooltip)
        else:
            self.status.setText(tr('实体状态无法继续还原；已退回时间轴预览。'))
            warnings = self._scene_warnings.splitlines()
            self.status.setToolTip('\n'.join((detail, *(warning for warning in warnings if warning != detail))))

    def _refresh_events(self):
        current = bisect_right(self._times, self._position) - 1
        if current != self._active_marker:
            self._active_marker = current
            self.events.setCurrentRow(current)

    def _previous_point(self):
        index = bisect_right(self._points, self._position) - 1
        if index < 0:
            return None
        # Native ReplayPanel.FindPrevious, build 27085931.
        if index > 0 and self._position - self._points[index] < 10_000:
            index -= 1
        return self._points[index]

    def _previous(self):
        point = self._previous_point()
        if point is not None:
            self.seek(point)

    def _previous_or_at(self, ms):
        index = bisect_right(self._points, ms) - 1
        return self._points[index] if index >= 0 else None

    def _seek_review_event(self, ms):
        def cite(actual):
            if actual is not None:
                unit = self._located_unit(self._selected_unit_id)
                self._review.set_citation_context(unit=unit.net_id if unit else None, event=f'{ms} ms')
        self._seek_previous_or_at(ms, on_done=cite)

    def _seek_for_review(self, ms, on_done):
        point = self._seek_target(ms) if not self._initial_replay_pending() and self._data is not None else None
        if point is None:
            on_done(None)
        else:
            def done(actual):
                self._show_seek_result(ms, actual)
                on_done(actual)
            self.seek(point, on_done=done)

    def _seek_previous_or_at(self, ms, *, on_done=None, resume=False):
        previous = self._position
        point = self._seek_target(ms) if not self._initial_replay_pending() and self._data is not None else None

        def record(actual):
            self._show_seek_result(ms, actual)
            self._review.log_seek(ms, actual, previous_ms=previous)
            if on_done is not None:
                on_done(actual)

        if point is None:
            record(None)
        else:
            self.seek(point, on_done=record, resume=resume)

    def _next(self):
        index = bisect_right(self._points, self._position)
        if index < len(self._points):
            self.seek(self._points[index])

    def _scrub(self, value):
        if not self._slider_end:
            return
        target = _timeline_target(value, self._slider_end, self._end)
        if self.slider.isSliderDown():
            self._scrub_target = target
            self._show_scrub_preview(target)
        else:
            self._seek_previous_or_at(target)

    def _scrub_start(self):
        self._scrub_target = None
        self._resume_after_scrub = self._timer.isActive()
        self._pause_at_current_time()
        if self._slider_end:
            self._show_scrub_preview(_timeline_target(self.slider.value(), self._slider_end, self._end))

    def _cancel_scrub(self, *, resume=False):
        resume = resume and self._resume_after_scrub
        self._scrub_target = None
        self._resume_after_scrub = False
        self.slider.hide_scrub_tooltip()
        with QSignalBlocker(self.slider):
            self.slider.setSliderDown(False)
        self._sync_slider()
        if resume and not self._timer.isActive():
            self.toggle_playback()

    def _scrub_end(self):
        target, self._scrub_target = self._scrub_target, None
        resume, self._resume_after_scrub = self._resume_after_scrub, False
        self.slider.hide_scrub_tooltip()
        if target is not None:
            self._seek_previous_or_at(target, resume=resume)
        self._sync_slider()
        if target is None and resume and not self._timer.isActive() and self._seek_job is None:
            self.toggle_playback()

    def _change_speed(self):
        instant = self._clock_position() if self._timer.isActive() else None
        self._rate = self.speed.currentData()
        if instant is not None:
            if instant < self._end:
                self._anchor = instant
                self._clock.restart()
            # Time spent applying the old segment must count toward the new segment.
            self._tick(instant)
        self._refresh_controls()

    def toggle_playback(self):
        if not self.play.isEnabled():
            return
        if self._timer.isActive():
            self._pause_at_current_time()
            return
        if self._position >= self._end:
            return
        self._anchor = self._position + self._paused_fraction
        self._clock.start()
        self._timer.start()
        self.play.setText(tr('暂停'))

    def _pause_at_current_time(self):
        if self._timer.isActive():
            instant = self._clock_position()
            if self._battle_strip.loop.isChecked():
                instant = min(instant, self._battle_strip.selection[1])
            self._tick(instant)
            self._paused_fraction = instant - self._position
        self._pause()

    def _pause(self):
        if self._timer.isActive() and self._data is not None:
            self._refresh_transport()
        self._next_transport_refresh = 0.0
        self._timer.stop()
        self.play.setText(tr('播放'))
        had_visual_poses = bool(self._visual_poses)
        self._clear_visual_poses()
        if self.view3d_button.isChecked():
            self._refresh_3d_draw_rows(update_units=had_visual_poses, update_projectiles=True)

    def _refresh_3d_draw_rows(self, *, update_units, update_projectiles=False):
        try:
            if update_units:
                self._submit_3d_units()
            if update_projectiles:
                self._submit_3d_projectiles()
        except (RuntimeError, ValueError, TypeError, OverflowError) as exc:
            self._fallback_3d(tr('三维帧更新失败；时间轴仍可用：'), exc)

    def _clock_position(self):
        elapsed_ms = self._clock.nsecsElapsed() / 1_000_000
        return min(self._end, self._anchor + elapsed_ms * self._rate)

    def _tick(self, instant=None):
        ms = int(self._clock_position() if instant is None else instant)
        if instant is None and self._timer.isActive() and self._battle_strip.loop.isChecked():
            start, end = self._battle_strip.selection
            if ms >= end:
                self.seek(start, navigation=True, resume=True)
                return
        # Session timestamps are integer milliseconds. A clock update within
        # the same millisecond cannot make another record due; explicit seeks
        # still rebuild and render the scene even at the same timestamp.
        if ms != self._position:
            if self.view3d_button.isChecked() and self._timer.isActive() and ms < self._end:
                self._show_position(ms, interpolate_projectiles=True)
            else:
                self._show_position(ms)
        elif self._visual_poses and self._timer.isActive() and self.view3d_button.isChecked():
            self._update_visual_poses()
            self._refresh_3d_draw_rows(update_units=True)
        if ms >= self._end:
            self._pause()

    def hideEvent(self, event):
        # Qt may temporarily hide a visible window while constructing its first QQuickWidget.
        if not self._creating_3d_view:
            self._tactics.suspend()
            if self.window() is not self and self.window().isVisible():
                self._exit_3d_fullscreen()
            self._cancel_pending_pick()
            self._close_unit_focus_panel()
            self._pause_at_current_time()
            self._review.remember_position(self._end)
            self._cancel_scene_seek()
            self._cancel_shell_flights()
            self._cancel_scrub()
        super().hideEvent(event)


class ReplayPage(_ReplayView, BasePage):
    def dispose(self):
        self._tactics.suspend()
        self._review.remember_position(self._end)
        self._cancel_replay_load()
        self._cancel_shell_flights()
        self._timer.stop()


class ReplayDialog(_ReplayView, QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowFlags((self.windowFlags() | Qt.WindowMinMaxButtonsHint) &
                            ~(Qt.WindowContextHelpButtonHint | Qt.MSWindowsFixedSizeDialogHint))
        self.setWindowFlag(Qt.WindowCloseButtonHint)
        self.setSizeGripEnabled(True)

    def reject(self):
        self._cancel_replay_load()
        super().reject()

    def closeEvent(self, event):
        self._cancel_replay_load()
        super().closeEvent(event)
