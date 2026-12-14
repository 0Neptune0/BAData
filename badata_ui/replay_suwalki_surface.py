"""One stock Suwalki airport overlap, not a general terrain clipping rule."""
from math import hypot
from struct import Struct


_TRIANGLE = Struct('<3I')
_VERTEX = Struct('<6f')
_POSITION = Struct('<3f')

# Ordered replay-buffer positions from the airport ground/ground-overlap
# diagnosis (ground tile 2 triangle 27333, airportFoundation triangle 23).
# The foundation mesh already passes _baked_surface's stock asset hashes.
_GROUND = (
    (-2178.979736328125, 117.999969482421875, 2015.0223388671875),
    (-2178.979736328125, 117.999969482421875, 1991.5692138671875),
    (-2202.432861328125, 117.999969482421875, 1991.5692138671875),
)
_FOUNDATION = (
    (-2203.7529296875, 118.0099945068359375, 1999.77587890625),
    (-2166.336181640625, 118.0099945068359375, 2059.77587890625),
    (-2155.04443359375, 118.0099945068359375, 2011.067626953125),
)

# Binary-exact XZ coordinates around the evidenced airport center overlap.
# TL and BR here refer to the XZ plane, not screen coordinates.
_HOLE = ((-2181.875, 2005.875), (-2181.875, 2004.9375),
         (-2187.25, 2004.9375), (-2187.25, 2005.875))
_RING = ((0, 1, 4), (0, 4, 3), (1, 2, 5), (1, 5, 4),
         (2, 0, 6), (0, 3, 6), (2, 6, 5))


def _signature(mesh, ordinal, expected):
    vertices, indices = mesh[:2]
    if (len(vertices) % _VERTEX.size or len(indices) % _TRIANGLE.size
            or (ordinal + 1) * _TRIANGLE.size > len(indices)):
        return None
    ids = _TRIANGLE.unpack_from(indices, ordinal * _TRIANGLE.size)
    if any(i >= len(vertices) // _VERTEX.size for i in ids):
        return None
    if any(vertices[i * _VERTEX.size:i * _VERTEX.size + _POSITION.size] != _POSITION.pack(*p)
           for i, p in zip(ids, expected)):
        return None
    return ids


def _cross(a, b, p):
    return (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0])


def _inner(points, tri):
    sign = 1 if _cross(*tri) > 0 else -1
    return all(sign * _cross(a, b, p) > 0.04 * hypot(b[0] - a[0], b[1] - a[1])
               for p in points for a, b in zip(tri, tri[1:] + tri[:1]))


def cut_suwalki_airport_overlap(terrain):
    """Replace one terrain face with a ring only after trusted Suwalki loading.

    Keep the authored upper face and the original outer edges and normals.
    The hole changes the local terrain contribution to occlusion and picking;
    no other view settings, asset layers or map coordinates are changed.
    """
    foundations = [row for row in terrain if len(row) == 4 and row[3] == 'airportFoundation']
    if len(foundations) != 1 or len(terrain) < 9 or any(len(row) != 3 for row in terrain[:9]):
        return terrain
    ordinal = 27333
    tile = terrain[2]
    ground_ids = _signature(tile, ordinal, _GROUND)
    if ground_ids is None or _signature(foundations[0], 23, _FOUNDATION) is None:
        return terrain
    ground = tuple((x, z) for x, _, z in _GROUND)
    upper = tuple((x, z) for x, _, z in _FOUNDATION)
    if not (_inner(_HOLE, ground) and _inner(_HOLE, upper)):
        return terrain
    coords = ground + _HOLE
    denominator = _cross(*ground)
    areas = [_cross(coords[i], coords[j], coords[k]) for i, j, k in _RING]
    hole_area = _cross(*_HOLE[:3]) + _cross(_HOLE[0], _HOLE[2], _HOLE[3])
    if any(area * denominator <= 0 for area in areas) or sum(areas) + hole_area != denominator:
        return terrain

    vertices, indices, bounds = tile
    start = len(vertices) // _VERTEX.size
    normals = [_VERTEX.unpack_from(vertices, i * _VERTEX.size)[3:] for i in ground_ids]
    new_vertices = []
    for x, z in _HOLE:
        # Interpolate the original per-vertex attributes on the same flat plane.
        weights = tuple(_cross(ground[(i + 1) % 3], ground[(i + 2) % 3], (x, z)) / denominator
                        for i in range(3))
        new_vertices.append(_VERTEX.pack(x, _GROUND[0][1], z,
                                         *(sum(w * v for w, v in zip(weights, axis))
                                           for axis in zip(*normals))))
    ids = ground_ids + tuple(range(start, start + len(_HOLE)))
    replacement = b''.join(_TRIANGLE.pack(*(ids[i] for i in face)) for face in _RING)
    off = ordinal * _TRIANGLE.size
    tile = (vertices + b''.join(new_vertices), indices[:off] + replacement + indices[off + _TRIANGLE.size:], bounds)
    return terrain[:2] + (tile,) + terrain[3:]
