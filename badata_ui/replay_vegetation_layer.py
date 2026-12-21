"""Frustum-selected authored stock tree and bush instances for Quick 3D."""
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from fractions import Fraction
from math import atan2, degrees, hypot, isfinite, radians, tan
from os import environ
from pathlib import Path
from struct import Struct

try:
    import numpy as _np
except (ImportError, OSError):
    _np = None  # Optional acceleration; the original scalar selector stays available.

from PySide6.QtCore import QAbstractListModel, QByteArray, QModelIndex, Qt, QTimer
from PySide6.QtGui import QColor, QVector3D
from PySide6.QtQuick3D import QQuick3DGeometry, QQuick3DInstancing

from badata_ui.replay_geometry import indexed_geometry
from badata.replay.replay_terrain import read_stock_terrain
from badata.replay.replay_unit_mesh import UnitMesh
from badata.replay.replay_vegetation import TreeTerrain, read_stock_tree_terrain, supports_stock_tree_terrain
from tools.verification.verify_replay_vegetation_chunks import ChunkIndex, build_index


_PRESELECT = ThreadPoolExecutor(max_workers=1, thread_name_prefix='vegetation-preselect')
_CENTER = 4500
_ENTRY = Struct('=20f')
_CACHE_GROUPS = 8192
_CACHE_BYTES = 8 * 1024 * 1024
_BATCH_CACHE_ENTRIES = 64
_BATCH_CACHE_BYTES = 8 * 1024 * 1024
_VERTEX = Struct('<6f')
_TRIANGLE = Struct('<3I')
_INSTANCE_BOX = Struct('=6d')


def _compact_mesh(mesh):
    """Preserve full vertex records, bounds and surviving triangle order."""
    vertices, indices = mesh.vertices, mesh.indices
    if not vertices or len(vertices) % _VERTEX.size or not indices or len(indices) % _TRIANGLE.size:
        return vertices, indices
    count = len(vertices) // _VERTEX.size
    positions, unique, remap = [], {}, []
    packed_vertices = bytearray()
    for offset in range(0, len(vertices), _VERTEX.size):
        record = vertices[offset:offset + _VERTEX.size]
        values = _VERTEX.unpack(record)
        if not all(map(isfinite, values)):
            return vertices, indices
        if record not in unique:
            unique[record] = len(positions)
            packed_vertices.extend(record)
            positions.append(values[:3])
        remap.append(unique[record])
    packed_indices = bytearray()
    for triangle in _TRIANGLE.iter_unpack(indices):
        if max(triangle) >= count:
            return vertices, indices
        mapped = tuple(remap[index] for index in triangle)
        a, b, c = (positions[index] for index in mapped)
        if a == b or a == c or b == c:
            continue
        u, v = tuple(y - x for x, y in zip(a, b)), tuple(y - x for x, y in zip(a, c))
        axes = ((0, 1), (1, 2), (2, 0))
        if all(u[i] * v[j] == u[j] * v[i] for i, j in axes):
            # Recheck candidate collinearity with exact float32 rationals, never an epsilon.
            exact_a, exact_b, exact_c = (tuple(map(Fraction, p)) for p in (a, b, c))
            u = tuple(y - x for x, y in zip(exact_a, exact_b))
            v = tuple(y - x for x, y in zip(exact_a, exact_c))
            if all(u[i] * v[j] == u[j] * v[i] for i, j in axes):
                continue
        packed_indices.extend(_TRIANGLE.pack(*mapped))
    if not packed_indices:
        return vertices, indices
    return bytes(packed_vertices), bytes(packed_indices)


@dataclass(frozen=True)
class VegetationData:
    terrain: TreeTerrain
    index: ChunkIndex
    meshes: tuple
    chunk_boxes: tuple
    instance_boxes: bytes = b''
    sectors: tuple = ()
    chunk_diameters: tuple = ()
    packed_entries: bytes = b''  # In index.rows order; empty means use the GUI fallback.


def _chunk_boxes(terrain, index, meshes, *, collect_instances=False):
    """Enclose all LODs, including crowns across chunk edges."""
    extents = []
    for variants in zip(*meshes, strict=True):
        bounds = tuple(mesh.bounds for mesh in variants)
        radius = max(hypot(x, z) for (lo, hi) in bounds
                     for x in (lo[0], hi[0]) for z in (lo[2], hi[2]))
        extents.append((radius, min(lo[1] for lo, _ in bounds), max(hi[1] for _, hi in bounds)))
    boxes, diameters = [], []
    instances = bytearray(_INSTANCE_BOX.size * len(index.rows)) if collect_instances else None
    for start, end in zip(index.chunk_offsets, index.chunk_offsets[1:]):
        lo = [float('inf')] * 3
        hi = [-float('inf')] * 3
        diameter = 0.0
        for group in range(start, end):
            radius, bottom, top = extents[index.slots[group]]
            for offset in range(index.group_offsets[group], index.group_offsets[group + 1]):
                placement = terrain.placement(index.rows[offset])
                x, y, z = (o + p * s for p, o, s in zip(placement.normalized_position, terrain.origin, terrain.size))
                x, z = x - _CENTER, _CENTER - z
                w = radius * placement.width_scale
                h = placement.height_scale
                diameter = max(diameter, hypot(2 * w, (top - bottom) * h))
                limits = ((x - w, x + w), (y + bottom * h, y + top * h), (z - w, z + w))
                for axis, (a, b) in enumerate(limits):
                    lo[axis] = min(lo[axis], a)
                    hi[axis] = max(hi[axis], b)
                if instances is not None:
                    _INSTANCE_BOX.pack_into(instances, offset * _INSTANCE_BOX.size,
                                            *((a + b) / 2 for a, b in limits),
                                            *((b - a) / 2 for a, b in limits))
        boxes.append((tuple((a + b) / 2 for a, b in zip(lo, hi)),
                      tuple((b - a) / 2 for a, b in zip(lo, hi))))
        diameters.append(diameter)
    if instances is not None:
        return tuple(boxes), bytes(instances), tuple(diameters)
    return tuple(boxes)


def _sectors(boxes):
    sectors = []
    for start in range(0, len(boxes), 16):
        group = boxes[start:start + 16]
        lo = tuple(min(c[i] - h[i] for c, h in group) for i in range(3))
        hi = tuple(max(c[i] + h[i] for c, h in group) for i in range(3))
        sectors.append((start, start + len(group), tuple((a + b) / 2 for a, b in zip(lo, hi)),
                        tuple((b - a) / 2 for a, b in zip(lo, hi))))
    return tuple(sectors)


@dataclass(frozen=True)
class _Batch:
    slot: int
    lod: int
    groups: tuple  # Ordered group IDs or (group ID, kept source offsets) for partial groups.


def _leaf_offsets_numpy(raw, start, end, camera, planes, scalar_leaf):
    boxes = _np.frombuffer(raw, dtype='=f8', count=(end - start) * 6,
                           offset=start * _INSTANCE_BOX.size).reshape(-1, 6)
    dx, dy, dz = boxes[:, 0] - camera[0], boxes[:, 1] - camera[1], boxes[:, 2] - camera[2]
    hx, hy, hz = boxes[:, 3], boxes[:, 4], boxes[:, 5]
    keep = _np.ones(len(boxes), dtype=bool)
    uncertain = _np.zeros(len(boxes), dtype=bool)
    for (nx, ny, nz), offset in planes:
        u, w, z = nx * dx, ny * dy, nz * dz
        radius = (abs(nx) * hx + abs(ny) * hy) + abs(nz) * hz
        norm = (abs(u) + abs(w)) + abs(z)
        signed = ((u + w) + z) + offset
        margin = .01 + 1e-6 * (abs(offset) + radius + norm)
        threshold = signed + radius + margin
        # Guard differences in summation order and rounding near the scalar cut.
        eps = 1e-12 * (1 + abs(offset) + abs(radius) + norm)
        uncertain |= ~_np.isfinite(threshold) | ~_np.isfinite(eps) | (_np.abs(threshold) <= eps)
        keep &= threshold >= 0
    for j in _np.flatnonzero(uncertain):
        keep[j] = scalar_leaf(start + int(j))
    return tuple(start + int(j) for j in _np.flatnonzero(keep))


def _select_frustum(data, camera, forward, right, up, tangent, aspect, far, target):
    """Return immutable visible groups in chunk order, without mutating LOD state."""
    horizontal = tangent * aspect
    # AABB/plane support tests on all four frustum sides and the depth interval.
    planes = [(forward, 0), (tuple(-v for v in forward), far)]
    for axis, slope in ((right, horizontal), (up, tangent)):
        for sign in (-1, 1):
            planes.append((tuple(slope * f + sign * a for f, a in zip(forward, axis)), 0))
    def plane_relation(center, half):
        relative = tuple(c - p for c, p in zip(center, camera))
        inside = True
        for normal, offset in planes:
            signed = sum(n * d for n, d in zip(normal, relative)) + offset
            radius = sum(abs(n) * h for n, h in zip(normal, half))
            # Margin for float32 instance transforms and grazing plane comparisons.
            margin = 0.01 + 1e-6 * (abs(offset) + radius + sum(abs(n * d) for n, d in zip(normal, relative)))
            if signed + radius < -margin:
                return -1
            inside &= signed - radius > margin
        return int(inside)

    def instance_visible(offset):
        values = _INSTANCE_BOX.unpack_from(data.instance_boxes, offset * _INSTANCE_BOX.size)
        return plane_relation(values[:3], values[3:]) >= 0

    visible = []
    sectors = data.sectors or ((0, len(data.chunk_boxes), None, None),)
    for start, end, center, half in sectors:
        sector = plane_relation(center, half) if center is not None else 0
        if sector < 0:
            continue
        for chunk in range(start, end):
            center, half = data.chunk_boxes[chunk]
            relation = sector or plane_relation(center, half)
            if relation < 0:
                continue
            visible.append((chunk, relation))
    selected_groups = []
    index = data.index
    for chunk, relation in visible:
        for group in range(index.chunk_offsets[chunk], index.chunk_offsets[chunk + 1]):
            slot = index.slots[group]
            selected = group
            if relation == 0 and data.instance_boxes:
                start, end = index.group_offsets[group:group + 2]
                if _np is not None and end - start >= 8:
                    offsets = _leaf_offsets_numpy(data.instance_boxes, start, end, camera, planes, instance_visible)
                else:
                    offsets = tuple(i for i in range(start, end) if instance_visible(i))
                if not offsets:
                    continue
                if len(offsets) != end - start:
                    selected = (group, offsets)
            selected_groups.append((chunk, slot, selected))
    return tuple(selected_groups)


def _projected_batches(data, selected, args, logical_height, previous):
    camera, forward, _, _, tangent, _, _, _ = args
    focal = logical_height / (2 * tangent)  # Qt Quick logical pixels, not device pixels.
    by_model, state = {}, {}
    for chunk, slot, group in selected:
        if chunk not in state:
            center, half = data.chunk_boxes[chunk]
            relative = tuple(c - p for c, p in zip(center, camera))
            depth = sum(n * d for n, d in zip(forward, relative))
            depth -= sum(abs(n) * h for n, h in zip(forward, half))
            reach = hypot(*(abs(d) + h for d, h in zip(relative, half)))
            # Account for off-axis perspective, using the nearest bound and largest tree.
            px = (data.chunk_diameters[chunk] * focal * max(1.0, reach / depth) / depth
                  if depth > 0 and data.chunk_diameters else float('inf'))
            old = previous.get(chunk, 0)
            # Use separate promotion and demotion thresholds; camera-plane overlap stays full detail.
            if px >= (12 if old else 9):
                lod = 0
            elif px >= (3 if old == 2 else 2):
                lod = 1
            else:
                lod = 2
            state[chunk] = lod
        draw_lod = 2 if state[chunk] == 1 else state[chunk]
        by_model.setdefault((slot, draw_lod), []).append(group)
    return tuple(_Batch(slot, lod, tuple(groups)) for (slot, lod), groups in sorted(by_model.items())), state


def _compact_lengths(mesh, memo):
    # A far mesh considered here is checked again by impostor selection; near
    # fallback and shared prototypes can refer to the exact same mesh object.
    key = id(mesh)
    entry = memo.get(key)
    if entry is None:
        v, i = _compact_mesh(mesh)
        entry = memo[key] = mesh, (len(v), len(i))
    return entry[1]


def _far_meshes(scene, terrain, near, *, compact_memo=None):
    if compact_memo is None:
        compact_memo = {}
    try:
        far = read_stock_tree_terrain(scene, lod_index=1)
    except (OSError, ValueError, ImportError, RuntimeError, LookupError, AttributeError, TypeError, OverflowError, EOFError):
        return near
    if far is None or len(far.prototypes) != len(near):
        return near
    result = []
    for source, original, candidate in zip(terrain.prototypes, near, far.prototypes, strict=True):
        mesh = candidate.mesh
        matches = (source.name, source.assets, source.prefab_id) == (candidate.name, candidate.assets, candidate.prefab_id)
        if not matches:
            result.append(original)
            continue
        near_vertices, near_indices = _compact_lengths(original, compact_memo)
        far_vertices, far_indices = _compact_lengths(mesh, compact_memo)
        smaller = (0 < far_indices < near_indices
                   and far_vertices + far_indices < near_vertices + near_indices)
        result.append(mesh if matches and smaller else original)
    return tuple(result)


def _impostor(near, far, *, compact_memo=None):
    if compact_memo is None:
        compact_memo = {}
    # Two intersecting, double-sided silhouettes; QML supplies the same translucent
    # material policy as the other LODs. The cards do not billboard.
    lo, hi = near.bounds
    radius = max(hypot(x, z) for x in (lo[0], hi[0]) for z in (lo[2], hi[2]))
    if not radius > 0 or not hi[1] > lo[1] or len(far.indices) <= 12 * _TRIANGLE.size:
        return far
    bottom, top = lo[1], hi[1]
    middle = bottom + (top - bottom) * 0.60
    vertices, indices = [], []
    for axis in (0, 2):
        for sign in (-1, 1):
            base = len(vertices)
            normal = (0, 0, sign) if axis == 0 else (sign, 0, 0)
            for side, y in ((-radius / 2, bottom), (radius / 2, bottom), (radius, middle),
                            (0, top), (-radius, middle)):
                xyz = (side, y, 0) if axis == 0 else (0, y, side)
                vertices.append(_VERTEX.pack(*xyz, *normal))
            for tri in ((0, 1, 2), (0, 2, 4), (4, 2, 3)):
                if (axis == 0) != (sign == 1):
                    tri = tri[::-1]
                indices.append(_TRIANGLE.pack(*(base + i for i in tri)))
    candidate = UnitMesh(b''.join(vertices), b''.join(indices), ((-radius, bottom, -radius), (radius, top, radius)))
    v_size, i_size = _compact_lengths(far, compact_memo)
    return candidate if len(candidate.indices) < i_size and len(candidate.vertices) + len(candidate.indices) < v_size + i_size else far


def _vegetation_data(terrain, index, near, far, *, compact_memo=None):
    meshes = near, far, tuple(_impostor(a, b, compact_memo=compact_memo) for a, b in zip(near, far, strict=True))
    boxes, instances, diameters = _chunk_boxes(terrain, index, meshes, collect_instances=True)
    return VegetationData(terrain, index, meshes, boxes, instances, _sectors(boxes), diameters)


def read_vegetation_layer(scene, *, ground=None, faceted=False, cancelled=None, prepack=False, progress=None):
    """Load inputs on a worker, optionally reusing verified stock heightfield tiles."""
    if not supports_stock_tree_terrain(scene) or (cancelled is not None and cancelled()):
        return None
    ground = read_stock_terrain(scene) if ground is None else tuple(ground)
    if not ground:
        return None
    terrain = read_stock_tree_terrain(scene, faceted=True) if faceted else read_stock_tree_terrain(scene)
    if terrain is None or (cancelled is not None and cancelled()):
        return None
    meshes = tuple(p.mesh for p in terrain.prototypes)
    if progress:
        progress('tree_index', 0, 0)
    index = build_index(terrain, ground)
    if cancelled is not None and cancelled():
        return None
    compact_memo = {}
    if progress:
        progress('tree_meshes', 0, 0)
    far = _far_meshes(scene, terrain, meshes, compact_memo=compact_memo)
    data = _vegetation_data(terrain, index, meshes, far, compact_memo=compact_memo)
    if cancelled is not None and cancelled():
        return None
    return _prepack_vegetation(data, cancelled, progress) if prepack else data


def _pack_entries(terrain, rows, calculate, cancelled=None, progress=None):
    entries = bytearray()
    white = QColor('white')
    for i, row in enumerate(rows):
        if cancelled is not None and i % 256 == 0 and cancelled():
            return None
        if progress and i % 4096 == 0:
            progress('tree_instances', i, len(rows))
        (x, y, z), (right, up, forward) = terrain.authored_pose(row)
        entry = calculate(
            QVector3D(x - _CENTER, y, _CENTER - z),
            QVector3D(hypot(*right), up[1], hypot(*forward)),
            QVector3D(0, degrees(atan2(-forward[0], right[0])), 0), white)
        entries.extend(_ENTRY.pack(*(v for vec in (entry.row0, entry.row1, entry.row2, entry.color,
                                                    entry.instanceData) for v in vec.toTuple())))
    if progress:
        progress('tree_instances', len(rows), len(rows))
    return bytes(entries)


def _prepack_vegetation(data, cancelled, progress=None):
    try:
        # Native static function: only Qt value types, no scene object or thread affinity.
        packed = _pack_entries(data.terrain, data.index.rows, QQuick3DInstancing.calculateTableEntry,
                               cancelled, progress)
    except (AttributeError, RuntimeError, TypeError, ValueError, OverflowError, MemoryError):
        # Keep the original on-demand path if the binding or allocation cannot prepack.
        return None if cancelled is not None and cancelled() else data
    if packed is None or (cancelled is not None and cancelled()):
        return None
    return replace(data, packed_entries=packed)


class _Instances(QQuick3DInstancing):
    def __init__(self, parent, pack_batch):
        super().__init__(parent)
        packed = pack_batch(self._pack)
        self._count = len(packed) // _ENTRY.size
        self._buffer = QByteArray(packed)

    def _pack(self, terrain, rows):
        return _pack_entries(terrain, rows, self.calculateTableEntry)

    def getInstanceBuffer(self):
        return self._buffer, self._count


def _baked_geometry(mesh, parent):
    from badata_ui.replay_vegetation_normals import (
        BAKED_BINORMAL_OFFSET, BAKED_NORMAL_OFFSET, BAKED_TANGENT_OFFSET,
        BAKED_VERTEX_STRIDE, bake_vegetation_faces,
    )

    baked = bake_vegetation_faces(mesh)
    attribute = QQuick3DGeometry.Attribute
    semantic = attribute.Semantic
    layout = ((semantic.PositionSemantic, 0), (semantic.NormalSemantic, BAKED_NORMAL_OFFSET),
              (semantic.TangentSemantic, BAKED_TANGENT_OFFSET),
              (semantic.BinormalSemantic, BAKED_BINORMAL_OFFSET))
    geometry = QQuick3DGeometry(parent)
    try:
        geometry.setPrimitiveType(QQuick3DGeometry.PrimitiveType.Triangles)
        geometry.setStride(BAKED_VERTEX_STRIDE)
        geometry.setVertexData(QByteArray(baked.vertices))
        geometry.setIndexData(QByteArray(baked.indices))
        geometry.setBounds(*(QVector3D(*point) for point in baked.bounds))
        for kind, offset in layout:
            geometry.addAttribute(kind, offset, attribute.ComponentType.F32Type)
        geometry.addAttribute(semantic.IndexSemantic, 0, attribute.ComponentType.U32Type)
        geometry.setObjectName('bakedVegetationFaces')
    except Exception:
        geometry.deleteLater()
        raise
    return geometry


class VegetationLayer(QAbstractListModel):
    Mesh = Qt.ItemDataRole.UserRole + 1
    Instances = Mesh + 1

    def __init__(self, root, owner):
        super().__init__(root)
        self._root = root
        self._owner = owner
        self._use_baked_faces = False
        if environ.get('BADATA_REPLAY_BAKED_VEGETATION', '1') == '1':
            shader = Path(__file__).with_name('shaders') / 'replay_vegetation_baked.frag'
            try:
                self._use_baked_faces = shader.is_file()
            except OSError:
                pass  # A missing or inaccessible candidate must not disable vegetation.
        self._data = None
        self._geometry = {}
        self._buffers = OrderedDict()  # immutable CPU payloads, scoped to this installed VegetationData
        self._buffer_bytes = 0
        self._batch_buffers = OrderedDict()
        self._batch_bytes = 0
        self._last_batches = None
        self._selection_generation = 0
        self._preselection = None
        self._preselection_misses = 0
        self._preselection_cooldown = 0
        self._lod_state = {}
        self._rows = []
        self.enabled = False
        self._refresh_timer = QTimer(self)
        self._refresh_timer.setSingleShot(True)
        self._refresh_timer.setInterval(33)
        self._refresh_timer.timeout.connect(self._refresh)
        for signal in (root.targetChanged, root.widthChanged, root.heightChanged,
                       root.vegetationCameraPositionChanged, root.vegetationCameraForwardChanged,
                       root.vegetationCameraRightChanged, root.vegetationCameraUpChanged,
                       root.vegetationCameraFovChanged, root.vegetationCameraFarChanged):
            signal.connect(self._queue_refresh)

    def roleNames(self):
        return {self.Mesh: b'vegetationMesh', self.Instances: b'vegetationInstances'}

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self._rows)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if index.isValid() and role in (self.Mesh, self.Instances):
            return self._rows[index.row()][role - self.Mesh + 1]
        return None

    def set_data(self, data):
        self.set_enabled(False)
        self._data = data

    def set_enabled(self, enabled):
        enabled = bool(enabled and self._data is not None)
        if enabled == self.enabled:
            return enabled
        self.enabled = enabled
        if enabled:
            self._refresh()
        else:
            self._refresh_timer.stop()
            self._selection_generation += 1
            self._lod_state.clear()
            self._preselection_misses = self._preselection_cooldown = 0
            if self._preselection is not None:
                self._preselection[2].cancel()
                self._preselection = None
            self._reconcile(())
            for geometry in self._geometry.values():
                geometry.deleteLater()
            self._geometry.clear()
            self._buffers.clear()
            self._buffer_bytes = 0
            self._batch_buffers.clear()
            self._batch_bytes = 0
            self._last_batches = None
        return enabled

    def _queue_refresh(self):
        if not self.enabled or self._refresh_timer.isActive():
            return
        self._refresh_timer.start()
        if self._preselection_cooldown:
            self._preselection_cooldown -= 1
            return
        # Speculate once per existing coalescing window, with no queued backlog
        # per layer. Worker inputs have no QObject or mutable GUI state.
        if self._preselection is not None and not self._preselection[2].done():
            return
        args = self._camera_args()
        if args is not None:
            try:
                future = _PRESELECT.submit(_select_frustum, self._data, *args)
            except RuntimeError:
                return  # Executor unavailable; leave the synchronous path intact.
            self._preselection = self._selection_generation, args, future

    def _camera_args(self):
        root = self._root
        width, height = root.property('width'), root.property('height')
        fov, far = root.property('vegetationCameraFov'), root.property('vegetationCameraFar')
        camera, forward, right, up, target = (
            root.property(name).toTuple() for name in ('vegetationCameraPosition', 'vegetationCameraForward',
                                                      'vegetationCameraRight', 'vegetationCameraUp', 'target'))
        if (width <= 0 or height <= 0 or not 0 < fov < 180 or far <= 0
                or not all(isfinite(v) for vector in (camera, forward, right, up, target) for v in vector)):
            return None
        return camera, forward, right, up, tan(radians(fov) / 2), width / height, far, target

    def _refresh(self):
        if not self.enabled:
            return
        args = self._camera_args()
        selected = None
        if self._preselection is not None:
            generation, requested, future = self._preselection
            if future.done():
                self._preselection = None
                if generation == self._selection_generation and requested == args and args is not None:
                    try:
                        selected = future.result()  # Already complete; never wait here.
                    except Exception:
                        pass
            elif future.cancel():
                self._preselection = None
            if generation == self._selection_generation and args is not None and not self._preselection_cooldown:
                self._preselection_misses = self._preselection_misses + 1 if selected is None else 0
                if self._preselection_misses >= 3:
                    self._preselection_misses = 0
                    self._preselection_cooldown = 24
                    self._selection_generation += 1  # Discard outstanding work during cooldown.
        if args is None:
            self._reconcile(())
            self._lod_state.clear()
            return
        if selected is None:
            selected = _select_frustum(self._data, *args)
        batches, state = _projected_batches(self._data, selected, args, self._root.property('height'), self._lod_state)
        self._reconcile(batches)
        self._lod_state = state

    def _clip_instance_rows(self):
        """Read only the instance matrices already submitted to Quick 3D."""
        if not self.enabled and self._rows:
            raise ValueError('Vegetation visibility and submission disagree')
        for _, geometry, instances in self._rows:
            buffer, count = instances.getInstanceBuffer()
            raw = bytes(buffer)
            if len(raw) != count * _ENTRY.size:
                raise ValueError('Incomplete vegetation instance buffer')
            for entry in _ENTRY.iter_unpack(raw):
                yield geometry, (entry[:4], entry[4:8], entry[8:12])

    def _reconcile(self, batches):
        # Exact ordered selection only: the retained row order can differ from a fresh selection.
        if batches == self._last_batches:
            return
        self._last_batches = None
        pending = dict.fromkeys(batches)
        # The previous algorithm retained all exact matches in their old order,
        # then appended missing batches in selection order. Only recycle a tail
        # whose positions would already be the same in that result.
        retained = [i for i, (batch, _, _) in enumerate(self._rows) if batch in pending]
        first_tail = len(retained)
        existing = {row[0] for row in self._rows}
        additions = [batch for batch in pending if batch not in existing]
        if retained == list(range(first_tail)) and len(additions) == len(self._rows) - first_tail:
            tail = self._rows[first_tail:]
            if all((old.slot, old.lod) == (new.slot, new.lod)
                   for (old, _, _), new in zip(tail, additions, strict=True)):
                for i, new in enumerate(additions, first_tail):
                    _, _, old_instances = self._rows[i]
                    self._rows[i] = self._make_row(new)
                    self.dataChanged.emit(self.index(i, 0), self.index(i, 0), [self.Instances])
                    old_instances.deleteLater()
                self._last_batches = batches
                return
        reusable = {}
        requested_tables = {batch.groups for batch in additions}
        for i in reversed(range(len(self._rows))):
            batch, _, instances = self._rows[i]
            if batch in pending:
                del pending[batch]
            else:
                self.beginRemoveRows(QModelIndex(), i, i)
                self._rows.pop(i)
                self.endRemoveRows()
                # Only reuse an entire, byte-identical ordered table (e.g.
                # an LOD switch). Keep the prior remove/append delegate order.
                if batch.groups in requested_tables and batch.groups not in reusable:
                    reusable[batch.groups] = instances
                else:
                    instances.deleteLater()
        try:
            if pending:
                new = []
                for batch in pending:
                    new.append(self._make_row(batch, reusable.get(batch.groups)))
                    reusable.pop(batch.groups, None)
                start = len(self._rows)
                self.beginInsertRows(QModelIndex(), start, start + len(new) - 1)
                self._rows.extend(new)
                self.endInsertRows()
        finally:
            for instances in reusable.values():
                instances.deleteLater()
        self._last_batches = batches

    def _make_row(self, batch, instances=None):
        key = batch.lod, batch.slot
        if key not in self._geometry:
            mesh = self._data.meshes[batch.lod][batch.slot]
            vertices, indices = _compact_mesh(mesh)
            geometry = None
            if self._use_baked_faces:
                try:
                    geometry = _baked_geometry(UnitMesh(vertices, indices, mesh.bounds), self._owner)
                except (AttributeError, ImportError, MemoryError, OverflowError, RuntimeError, TypeError, ValueError):
                    pass  # Use the matched original geometry and derivative shader.
            if geometry is None:
                geometry = indexed_geometry(vertices, indices, mesh.bounds, self._owner)
            self._geometry[key] = geometry
        if instances is None:
            instances = _Instances(self._owner, lambda pack: self._batch_buffer(batch, pack))
        return batch, self._geometry[key], instances

    def _batch_buffer(self, batch, pack):
        # Ordered groups determine every byte; neither LOD nor appearance changes TRS.
        groups = batch.groups
        buffer = self._batch_buffers.get(groups)
        if buffer is not None:
            self._batch_buffers.move_to_end(groups)
            return buffer
        parts = []
        index = self._data.index
        for selection in groups:
            if isinstance(selection, int):
                parts.append(self._group_buffer(selection, pack))
            else:
                group, offsets = selection
                start = index.group_offsets[group]
                raw = self._group_buffer(group, pack)
                parts.extend(raw[(i - start) * _ENTRY.size:(i - start + 1) * _ENTRY.size] for i in offsets)
        buffer = b''.join(parts)
        # Each selected group contributes at least one entry; kept offsets are also payload-bounded.
        if len(buffer) <= _BATCH_CACHE_BYTES:
            self._batch_buffers[groups] = buffer
            self._batch_bytes += len(buffer)
            while len(self._batch_buffers) > _BATCH_CACHE_ENTRIES or self._batch_bytes > _BATCH_CACHE_BYTES:
                _, evicted = self._batch_buffers.popitem(last=False)
                self._batch_bytes -= len(evicted)
        return buffer

    def _group_buffer(self, group, pack):
        buffer = self._buffers.get(group)
        if buffer is not None:
            self._buffers.move_to_end(group)
            return buffer
        index = self._data.index
        start, end = index.group_offsets[group], index.group_offsets[group + 1]
        if self._data.packed_entries:
            return self._data.packed_entries[start * _ENTRY.size:end * _ENTRY.size]
        buffer = pack(self._data.terrain, index.rows[start:end])
        if len(buffer) <= _CACHE_BYTES:
            self._buffers[group] = buffer
            self._buffer_bytes += len(buffer)
            while len(self._buffers) > _CACHE_GROUPS or self._buffer_bytes > _CACHE_BYTES:
                _, evicted = self._buffers.popitem(last=False)
                self._buffer_bytes -= len(evicted)
        return buffer
