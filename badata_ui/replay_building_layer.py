"""Conservative bounds and opt-in rendering helpers for static replay buildings."""
from math import hypot
from struct import Struct, pack

from PySide6.QtCore import QAbstractListModel, QByteArray, QModelIndex, Qt
from PySide6.QtGui import QColor, QVector3D
from PySide6.QtQuick3D import QQuick3DGeometry, QQuick3DInstancing


def baked_panel_geometry(mesh, parent):
    """Build a draw-only geometry; callers keep the original for picking."""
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
        geometry.setObjectName('bakedBuildingFaces')
    except Exception:
        geometry.deleteLater()
        raise
    return geometry


def world_box(bounds, position, rotation, scale, *, offsets=None):
    # Translate each rotated corner in Qt to preserve the original float32 rounding.
    corners = None
    if offsets is not None:
        key = (tuple(bounds[0]), tuple(bounds[1]), rotation.scalar(), rotation.x(),
               rotation.y(), rotation.z(), scale.x(), scale.y(), scale.z())
        corners = offsets.get(key)
    if corners is None:
        lo, hi = bounds
        sx, sy, sz = scale.x(), scale.y(), scale.z()
        xs = lo[0] * sx, hi[0] * sx
        ys = lo[1] * sy, hi[1] * sy
        zs = lo[2] * sz, hi[2] * sz
        corners = tuple(rotation.rotatedVector(QVector3D(x, y, z))
                        for x in xs for y in ys for z in zs)
        if offsets is not None:
            offsets[key] = corners
    axes = zip(*((position + corner).toTuple() for corner in corners))
    return tuple((min(values), max(values)) for values in axes)


def union(boxes):
    return tuple((min(box[i][0] for box in boxes), max(box[i][1] for box in boxes)) for i in range(3))


def relation(box, planes, camera):
    inside = True
    for normal, offset in planes:
        low = high = offset
        for (a, b), n, c in zip(box, normal, camera):
            x, y = n * (a - c), n * (b - c)
            low += min(x, y)
            high += max(x, y)
        margin = 0.05 + 2e-6 * (abs(low) + abs(high) + abs(offset))
        if high < -margin:
            return -1
        inside &= low > margin
    return int(inside)


def projected_size(box, camera, forward, focal):
    corners = tuple(tuple(edge - c for edge, c in zip(point, camera))
                    for point in ((x, y, z) for x in box[0] for y in box[1] for z in box[2]))
    depth = min(sum(n * x for n, x in zip(forward, p)) for p in corners)
    if depth <= 0:
        return float('inf')
    size = hypot(*(b-a for a, b in box))
    return size * focal / depth * max(1, max(hypot(*p) for p in corners) / depth)


def box_mesh(bounds):
    """Cheap solid far silhouette, entirely inside the original local bounds."""
    lo, hi = bounds
    vertices, indices = bytearray(), bytearray()
    for axis, (u, v) in enumerate(((1, 2), (2, 0), (0, 1))):
        for side in (0, 1):
            normal = [0, 0, 0]
            normal[axis] = 1 if side else -1
            start = len(vertices) // 24
            corners = ((0, 0), (1, 0), (1, 1), (0, 1))
            for a, b in corners:
                p = [0, 0, 0]
                p[axis], p[u], p[v] = (lo, hi)[side][axis], (lo, hi)[a][u], (lo, hi)[b][v]
                vertices.extend(pack('<6f', *p, *normal))
            order = (0, 1, 2, 0, 2, 3) if side else (0, 2, 1, 0, 3, 2)
            indices.extend(pack('<6I', *(start + i for i in order)))
    return bytes(vertices), bytes(indices)


def silhouette_mesh(bounds):
    """Draw-only octagonal footprint prism inside the original bounds."""
    lo, hi = bounds
    x0, y0, z0 = lo
    x1, y1, z1 = hi
    if not (x1 > x0 and y1 > y0 and z1 > z0):
        return None
    bevel = min(x1 - x0, z1 - z0) / 8
    # Counterclockwise in X/Z; viewed from +Y this gives a downward normal.
    ring = ((x0 + bevel, z0), (x1 - bevel, z0), (x1, z0 + bevel), (x1, z1 - bevel),
            (x1 - bevel, z1), (x0 + bevel, z1), (x0, z1 - bevel), (x0, z0 + bevel))
    vertices, indices = bytearray(), bytearray()

    def face(points, normal):
        start = len(vertices) // 24
        for point in points:
            vertices.extend(pack('<6f', *point, *normal))
        for i in range(1, len(points) - 1):
            indices.extend(pack('<3I', start, start + i, start + i + 1))

    face(tuple((x, y0, z) for x, z in ring), (0, -1, 0))
    face(tuple((x, y1, z) for x, z in reversed(ring)), (0, 1, 0))
    for (x, z), (nx, nz) in zip(ring, ring[1:] + ring[:1]):
        dx, dz = nx - x, nz - z
        length = hypot(dx, dz)
        if not length:
            return None
        face(((x, y0, z), (x, y1, z), (nx, y1, nz), (nx, y0, nz)),
             (dz / length, 0, -dx / length))
    return bytes(vertices), bytes(indices)


def building_lod(px, previous):
    """Projected logical pixels: 16/20 full, 3/4 box, silhouette between."""
    if px >= (16 if previous == 0 else 20):
        return 0
    if px < (4 if previous == 2 else 3):
        return 2
    return 1


class BuildingBatches(QAbstractListModel):
    Mesh = Qt.ItemDataRole.UserRole + 1
    Instances = Mesh + 1

    def __init__(self, parent):
        super().__init__(parent)
        self._rows = []  # (ordered source row ids, draw mesh, immutable instance table)

    def roleNames(self):
        return {self.Mesh: b'buildingBatchMesh', self.Instances: b'buildingBatchInstances'}

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self._rows)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if index.isValid() and role in (self.Mesh, self.Instances):
            return self._rows[index.row()][role - self.Mesh + 1]

    def reconcile(self, groups, make_instances):
        """Publish batches in selection order, retaining exact ordered pose tables.

        Ordered source ids are unique per selection. Their poses remain fixed
        until the caller clears this model when replacing the static scene.
        """
        parent = QModelIndex()
        wanted = {source for _, source in groups}
        retained = {source for source, _, _ in self._rows}
        created = {}
        try:
            for _, source in groups:
                if source not in retained:
                    created[source] = make_instances(source)
        except Exception:
            for instances in created.values():
                instances.deleteLater()
            raise

        for i in range(len(self._rows) - 1, -1, -1):
            if self._rows[i][0] not in wanted:
                self.beginRemoveRows(parent, i, i)
                _, _, instances = self._rows.pop(i)
                self.endRemoveRows()
                instances.deleteLater()

        for i, (mesh, source) in enumerate(groups):
            if source in created:
                self.beginInsertRows(parent, i, i)
                self._rows.insert(i, (source, mesh, created.pop(source)))
                self.endInsertRows()
                continue
            # The already-published prefix is in target order; any match
            # must be at or after i, so moves always use Qt's upward form.
            j = i
            while self._rows[j][0] != source:
                j += 1
            if j != i and self.beginMoveRows(parent, j, j, parent, i):
                self._rows.insert(i, self._rows.pop(j))
                self.endMoveRows()
            elif j != i:
                # Keep the table alive if Qt rejects a move notification.
                self.beginRemoveRows(parent, j, j)
                entry = self._rows.pop(j)
                self.endRemoveRows()
                self.beginInsertRows(parent, i, i)
                self._rows.insert(i, entry)
                self.endInsertRows()
            _, previous_mesh, instances = self._rows[i]
            if previous_mesh is not mesh:
                self._rows[i] = source, mesh, instances
                index = self.index(i, 0)
                self.dataChanged.emit(index, index, [self.Mesh])


class BuildingInstances(QQuick3DInstancing):
    def __init__(self, parent, poses):
        super().__init__(parent)
        self._count = len(poses)
        try:
            layout = Struct('=20f')
            raw = bytearray(self._count * layout.size)
            white = QColor('white')
            for i, (_, position, rotation, scale) in enumerate(poses):
                entry = self.calculateTableEntryFromQuaternion(position, scale, rotation, white)
                layout.pack_into(raw, i * layout.size, *entry.row0.toTuple(), *entry.row1.toTuple(),
                                 *entry.row2.toTuple(), *entry.color.toTuple(), *entry.instanceData.toTuple())
            self._raw = QByteArray(bytes(raw))
        except Exception:
            self.deleteLater()
            raise

    def getInstanceBuffer(self):
        return self._raw, self._count
