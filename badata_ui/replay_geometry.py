"""Qt Quick 3D geometry for the offline replay view."""
from array import array
from functools import lru_cache
from math import hypot, isfinite

from badata.replay.replay_unit_mesh import _FLOAT32_MAX

from PySide6.QtCore import QByteArray
from PySide6.QtGui import QVector3D
from PySide6.QtQuick3D import QQuick3DGeometry


def _terrain_indices(n):
    indices = array('I')
    for row in range(n - 1):
        for col in range(n - 1):
            i = row * n + col
            indices.extend((i, i + 1, i + n, i + 1, i + n + 1, i + n))
    return indices.tobytes()


_cached_terrain_indices = lru_cache(maxsize=2)(_terrain_indices)


def terrain_mesh(tile, *, center_x=0.0, center_z=0.0):
    """Interleave world positions and normals, with Unity Z reflected for Qt."""
    n, h = tile.side, tile.elevations
    x0, _, z0 = tile.origin
    dx, dz = tile.spacing
    if type(n) is not int or n < 2 or len(h) != n * n or n * n > 2**32:
        raise ValueError('Invalid replay terrain grid')
    if not (isfinite(dx) and isfinite(dz) and dx > 0 and dz > 0):
        raise ValueError('Invalid replay terrain spacing')
    x_min, x_max = x0 - center_x, x0 + (n - 1) * dx - center_x
    z_min, z_max = center_z - (z0 + (n - 1) * dz), center_z - z0
    if not all(abs(v) <= _FLOAT32_MAX for v in (x_min, x_max, z_min, z_max)):
        raise ValueError('Replay terrain bounds exceed float32 range')
    if not all(abs(v) <= _FLOAT32_MAX for v in h):
        raise ValueError('Replay terrain elevations exceed float32 range')
    vertices = array('f')
    columns = []
    for col in range(n):
        c0, c1 = max(0, col - 1), min(n - 1, col + 1)
        columns.append((x0 + col * dx - center_x, c0, c1, (c1 - c0) * dx))
    for row in range(n):
        r0, r1 = max(0, row - 1), min(n - 1, row + 1)
        base, before, after = row * n, r0 * n, r1 * n
        span_z = (r1 - r0) * dz
        z = center_z - (z0 + row * dz)
        for col, (x, c0, c1, span_x) in enumerate(columns):
            nx = (h[base + c0] - h[base + c1]) / span_x
            nz = (h[after + col] - h[before + col]) / span_z
            length = hypot(nx, 1, nz)
            if not isfinite(length):
                raise ValueError('Replay terrain slope is nonfinite')
            vertices.extend((x, h[base + col], z, nx / length, 1 / length, nz / length))
    bounds = ((x_min, min(h), z_min), (x_max, max(h), z_max))
    # Bound retained memory as well as entry count; larger grids are one-shot.
    indices = _cached_terrain_indices(n) if n <= 257 else _terrain_indices(n)
    return vertices.tobytes(), indices, bounds


def indexed_geometry(vertices, indices, bounds, parent=None):
    """Create a depth-tested triangle geometry with interleaved XYZ + normal."""
    geometry = QQuick3DGeometry(parent)
    attribute = QQuick3DGeometry.Attribute
    geometry.setPrimitiveType(QQuick3DGeometry.PrimitiveType.Triangles)
    geometry.setStride(24)
    geometry.setVertexData(QByteArray(vertices))
    geometry.setIndexData(QByteArray(indices))
    geometry.setBounds(*(QVector3D(*point) for point in bounds))
    geometry.addAttribute(attribute.Semantic.PositionSemantic, 0, attribute.ComponentType.F32Type)
    geometry.addAttribute(attribute.Semantic.NormalSemantic, 12, attribute.ComponentType.F32Type)
    geometry.addAttribute(attribute.Semantic.IndexSemantic, 0, attribute.ComponentType.U32Type)
    return geometry
