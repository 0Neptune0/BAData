"""Explicit X/Z clipping for packed scenery meshes; does not infer map bounds."""
from array import array
from math import isfinite

from badata.replay.replay_unit_mesh import UnitMesh


def _clip_polygon(poly, axis, edge, sign):
    out = []
    previous = poly[-1]
    prev_in = sign * (previous[axis] - edge) >= 0
    for current in poly:
        cur_in = sign * (current[axis] - edge) >= 0
        if cur_in != prev_in:
            # Canonical endpoint order makes a shared clipped edge identical in both windings.
            lo, hi = sorted((previous, current), key=lambda v: v[axis])
            t = (edge - lo[axis]) / (hi[axis] - lo[axis])
            if t == 0 or t == 1:
                cross = lo if t == 0 else hi
            else:
                cross = tuple(edge if i == axis else a + t * (b - a)
                              for i, (a, b) in enumerate(zip(lo, hi, strict=True)))
            if not out or out[-1] != cross:
                out.append(cross)
        if cur_in and (not out or out[-1] != current):
            out.append(current)
        previous, prev_in = current, cur_in
    if len(out) > 1 and out[0] == out[-1]:
        out.pop()
    return out


def _nondegenerate(a, b, c):
    ux, uy, uz = (b[i] - a[i] for i in range(3))
    vx, vy, vz = (c[i] - a[i] for i in range(3))
    return bool(uy * vz - uz * vy or uz * vx - ux * vz or ux * vy - uy * vx)


def clip_scenery_mesh(mesh: UnitMesh, bounds: tuple[float, float, float, float]) -> UnitMesh | None:
    """Clip to a caller-verified Qt-world (xmin, zmin, xmax, zmax) rectangle.

    Bounds should use the packed mesh's float32 coordinate precision. Only X/Z
    determine inclusion; Y and normals are interpolated without moving retained
    points. Winding stays intact. No material, placement, or playback changes.
    """
    xmin, zmin, xmax, zmax = bounds
    if not all(map(isfinite, bounds)) or xmin >= xmax or zmin >= zmax:
        raise ValueError('Invalid scenery clip rectangle')
    lo, hi = mesh.bounds
    if hi[0] < xmin or lo[0] > xmax or hi[2] < zmin or lo[2] > zmax:
        return None
    if xmin <= lo[0] <= hi[0] <= xmax and zmin <= lo[2] <= hi[2] <= zmax:
        return mesh
    packed = memoryview(mesh.vertices).cast('f')
    source = tuple(zip(*(iter(packed),) * 6, strict=True))
    triangles = zip(*(iter(memoryview(mesh.indices).cast('I')),) * 3, strict=True)
    planes = ((0, xmin, 1), (0, xmax, -1), (2, zmin, 1), (2, zmax, -1))
    positions, result, indices, slots = [], array('f'), array('I'), {}
    for tri in triangles:
        poly = [source[i] for i in tri]
        for axis, edge, sign in planes:
            poly = _clip_polygon(poly, axis, edge, sign)
            if len(poly) < 3:
                break
        if len(poly) < 3:
            continue
        # Check degeneracy after rounding, as the viewport consumes this precision.
        poly = [tuple(array('f', v)) for v in poly]
        for i in range(1, len(poly) - 1):
            corners = (poly[0], poly[i], poly[i + 1])
            if not _nondegenerate(*corners):
                continue
            for v in corners:
                if v not in slots:
                    slots[v] = len(positions)
                    result.extend(v)
                    positions.append(v[:3])
                indices.append(slots[v])
    if not indices:
        return None
    actual_bounds = tuple(tuple(extreme(axis) for axis in zip(*positions)) for extreme in (min, max))
    return UnitMesh(result.tobytes(), indices.tobytes(), actual_bounds)
