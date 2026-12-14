"""Conservative exact coplanar fan removal for replay UnitMesh data."""
from collections import defaultdict
from math import hypot, isfinite
from struct import Struct

from badata.replay.replay_unit_mesh import UnitMesh


_MAX_TRIANGLES = 65_536
_MAX_VERTICES = 65_536
_MAX_VALENCE = 12
_FLOAT = Struct('<f')
_VERTEX = Struct('<6f')
_TRIANGLE = Struct('<3I')


def _cross(u, v):
    return (u[1]*v[2] - u[2]*v[1], u[2]*v[0] - u[0]*v[2], u[0]*v[1] - u[1]*v[0])


def _sub(u, v):
    return tuple(a - b for a, b in zip(u, v))


def _edge(a, b):
    return (a, b) if a < b else (b, a)


def _integer_points(points):
    """Lift binary float positions to exact integer coordinates at one scale."""
    ratios = [tuple(v.as_integer_ratio() for v in p) for p in points]
    denominator = max(d for p in ratios for _, d in p)
    return [tuple(n * (denominator // d) for n, d in p) for p in ratios]


def _replacement(center, faces, triangles, positions, edges):
    if not 3 <= len(faces) <= _MAX_VALENCE:
        return None
    after, before = {}, set()
    for face in faces:
        t = triangles[face]
        i = t.index(center)
        a, b = t[(i + 1) % 3], t[(i + 2) % 3]
        if a in after or b in before or edges[_edge(center, a)] != 2 or edges[_edge(a, b)] > 2:
            return None
        after[a] = b
        before.add(b)
    start = min(after)
    ring = [start]
    for _ in range(len(after) - 1):
        nxt = after.get(ring[-1])
        if nxt is None or nxt in ring:
            return None
        ring.append(nxt)
    if after.get(ring[-1]) != start:
        return None

    origin, *ring_points = _integer_points([positions[center], *(positions[i] for i in ring)])
    vectors = [_sub(p, origin) for p in ring_points]
    normal = _cross(vectors[0], vectors[1])
    if not any(normal) or any(sum(a*b for a, b in zip(normal, v)) for v in vectors):
        return None
    axis = next(i for i, value in enumerate(normal) if value)
    sign = 1 if normal[axis] > 0 else -1
    projected = {i: (v[(axis + 1) % 3], v[(axis + 2) % 3]) for i, v in zip(ring, vectors)}

    def turn(a, b, p):
        ax, ay = projected[a]
        bx, by = projected[b]
        x, y = p
        return sign * ((bx-ax)*(y-ay) - (by-ay)*(x-ax))

    # Each directed edge must support the entire polygon and strictly separate
    # the center. This rejects concave, self-crossing, and folded fans.
    for a, b in zip(ring, ring[1:] + ring[:1]):
        if turn(a, b, (0, 0)) <= 0 or any(turn(a, b, projected[p]) < 0 for p in ring):
            return None
    # Clip convex ears without removing any boundary segment (including
    # collinear vertices). Avoid a diagonal that already belongs to the mesh.
    result = []
    while len(ring) > 3:
        for i, b in enumerate(ring):
            a, c = ring[i - 1], ring[(i + 1) % len(ring)]
            if turn(a, b, projected[c]) <= 0 or _edge(a, c) in edges:
                continue
            if any(p not in (a, b, c) and turn(a, c, projected[p]) <= 0 for p in ring):
                continue
            result.append((a, b, c))
            ring.pop(i)
            break
        else:
            return None
    if turn(ring[0], ring[1], projected[ring[2]]) <= 0:
        return None
    return (*result, tuple(ring))


def simplify_unit_mesh(mesh: UnitMesh) -> UnitMesh | None:
    """Return smaller opaque geometry with face normals, or None to keep the source.

    No coordinates move. Only disjoint, exactly coplanar convex interior fans
    are retriangulated. Boundary subdivisions, creases and holes are retained.
    Input and output payloads are bounded; there is no iterative global search.
    """
    vertex_count, vr = divmod(len(mesh.vertices), _VERTEX.size)
    face_count, fr = divmod(len(mesh.indices), _TRIANGLE.size)
    if vr or fr or not 3 <= vertex_count <= _MAX_VERTICES or not 3 <= face_count <= _MAX_TRIANGLES:
        return None
    try:
        lower, upper = (tuple(_FLOAT.unpack(_FLOAT.pack(v))[0] for v in endpoint)
                        for endpoint in mesh.bounds)
    except (TypeError, ValueError, OverflowError):
        return None
    if len(lower) != 3 or len(upper) != 3 or not all(map(isfinite, lower + upper)):
        return None
    positions, ids, remap = [], {}, []
    for x, y, z, nx, ny, nz in _VERTEX.iter_unpack(mesh.vertices):
        p = x, y, z
        if not all(map(isfinite, (x, y, z, nx, ny, nz))) or not all(
                lo <= v <= hi for v, lo, hi in zip(p, lower, upper)):
            return None
        if p not in ids:
            ids[p] = len(positions)
            positions.append(p)
        remap.append(ids[p])
    triangles, incident, edges, seen = [], defaultdict(list), defaultdict(int), set()
    for i, indices in enumerate(_TRIANGLE.iter_unpack(mesh.indices)):
        if max(indices) >= vertex_count:
            return None
        a, b, c = t = tuple(remap[j] for j in indices)
        if len(set(t)) != 3 or not any(_cross(_sub(positions[b], positions[a]), _sub(positions[c], positions[a]))):
            return None
        key = tuple(sorted(t))
        if key in seen:
            return None
        seen.add(key)
        triangles.append(t)
        for v in t:
            incident[v].append(i)
        for u, v in ((a, b), (b, c), (c, a)):
            edges[_edge(u, v)] += 1

    removed, added = set(), {}
    for center, faces in incident.items():
        if not removed.isdisjoint(faces):
            continue
        replacement = _replacement(center, faces, triangles, positions, edges)
        if replacement is not None:
            removed.update(faces)
            added[min(faces)] = replacement
            # Reserve new diagonals against another patch choosing the same edge.
            for a, b, c in replacement:
                for u, v in ((a, b), (b, c), (c, a)):
                    edge = _edge(u, v)
                    if edge not in edges:
                        edges[edge] = 2
    if not removed:
        return None

    vertices, indices, output = bytearray(), bytearray(), {}
    limit = len(mesh.vertices) + len(mesh.indices)
    for i, t in enumerate(triangles):
        for a, b, c in added.get(i, () if i in removed else (t,)):
            normal = _cross(_sub(positions[b], positions[a]), _sub(positions[c], positions[a]))
            length = hypot(*normal)
            if not length:
                return None
            normal = tuple(n / length if n else 0.0 for n in normal)
            row = []
            for index in (a, b, c):
                vertex = _VERTEX.pack(*positions[index], *normal)
                if vertex not in output:
                    output[vertex] = len(output)
                    vertices.extend(vertex)
                row.append(output[vertex])
            indices.extend(_TRIANGLE.pack(*row))
            if len(vertices) + len(indices) > limit:
                return None
    return UnitMesh(bytes(vertices), bytes(indices), mesh.bounds) if len(indices) < len(mesh.indices) else None
