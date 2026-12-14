"""Reduce building triangles by retriangulating bounded, nearly planar patches."""
from collections import defaultdict
from math import isfinite
from struct import Struct

import numpy as np

from badata.replay.replay_unit_mesh import UnitMesh

_VERTEX = Struct('<6f')
_TRIANGLE = Struct('<3I')
_MAX_ROWS = 500_000
_MAX_RING = 96
# Local-building coordinates are metres. Absorb float rounding without flattening
# a ridge, bevel, or positive-volume detail. Check every patch vertex at once.
_PLANE_TOLERANCE = 2e-5
_NORMAL_COSINE = 0.999999


def _patch_boundary(faces, triangles, project):
    """Accept only an oriented simple outer loop (no holes or branch points)."""
    boundary = set()
    for i in faces:
        a, b, c = triangles[i]
        for edge in ((a, b), (b, c), (c, a)):
            rev = edge[::-1]
            if rev in boundary:
                boundary.remove(rev)
            elif edge in boundary:
                return None
            else:
                boundary.add(edge)
    if not 3 <= len(boundary) <= _MAX_RING or len(boundary) - 2 >= len(faces):
        return None
    after = dict(boundary)
    if len(after) != len(boundary) or len(set(after.values())) != len(after):
        return None
    start = min(after)
    ring = [start]
    for _ in range(len(after) - 1):
        nxt = after.get(ring[-1])
        if nxt is None or nxt == start:
            return None
        ring.append(nxt)
    if after.get(ring[-1]) != start:
        return None
    xy = {i: project(i) for i in ring}

    def turn(a, b, c):
        x, y = xy[a]
        bx, by = xy[b]
        cx, cy = xy[c]
        return (bx - x) * (cy - y) - (by - y) * (cx - x)

    # Convex-only: each oriented edge supports the full polygon. Preserve every
    # segment, including collinear subdivisions shared with another surface.
    if any(turn(a, b, p) < 0 for a, b in boundary for p in ring):
        return None
    result = []
    while len(ring) > 3:
        for i, b in enumerate(ring):
            a, c = ring[i - 1], ring[(i + 1) % len(ring)]
            if turn(a, b, c) <= 0:
                continue
            if any(p not in (a, b, c) and turn(a, c, p) <= 0 for p in ring):
                continue
            result.append((a, b, c))
            ring.pop(i)
            break
        else:
            return None
    if turn(*ring) <= 0:
        return None
    return (*result, tuple(ring))


def simplify_building_mesh(mesh: UnitMesh) -> UnitMesh:
    """Keep the original bounds, boundary segments, and vertex rows.

    Reduce convex planar regions only. Holes, disconnected surfaces, creases,
    incompatible vertex normals, and oversized requests remain untouched.
    """
    nv, rv = divmod(len(mesh.vertices), _VERTEX.size)
    nt, rt = divmod(len(mesh.indices), _TRIANGLE.size)
    if rv or rt or not 3 <= nv <= _MAX_ROWS or not 3 <= nt <= _MAX_ROWS:
        return mesh
    source = np.frombuffer(mesh.vertices, dtype='<f4').reshape(-1, 6)
    raw = np.frombuffer(mesh.indices, dtype='<u4').reshape(-1, 3)
    if not np.isfinite(source).all() or raw.max() >= nv:
        return mesh
    # Weld only identical complete rows, so authored hard normals remain split.
    rows, first, inverse = np.unique(source, axis=0, return_index=True, return_inverse=True)
    positions = rows[:, :3].astype(np.float64)
    t = inverse[raw]
    # Remove exact duplicate oriented faces only. Opposite winding and normal
    # seams can be intentional; they must remain distinct.
    start = t.argmin(axis=1)
    canonical = t[np.arange(nt)[:, None], (start[:, None] + np.arange(3)) % 3]
    _, keep = np.unique(canonical, axis=0, return_index=True)
    deduplicated = len(keep) < nt
    if deduplicated:
        keep.sort()
        t, raw = t[keep], raw[keep]
        nt = len(raw)
    p = positions[t]
    normals = np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0])
    lengths = np.linalg.norm(normals, axis=1)
    normals /= np.where(lengths > 0, lengths, 1)[:, None]
    triangles = t.tolist()
    # Track adjacency by exact geometry. A non-manifold/coincident edge must
    # not be treated as an interior edge merely because its normals are split.
    _, position_ids = np.unique(positions, axis=0, return_inverse=True)
    edges = defaultdict(list)
    for i, (a, b, c) in enumerate(position_ids[t].tolist()):
        for u, v in ((a, b), (b, c), (c, a)):
            edges[(min(u, v), max(u, v))].append(i)
    neighbors = [[] for _ in range(nt)]
    for owners in edges.values():
        if len(owners) == 2 and owners[0] != owners[1]:
            i, j = owners
            neighbors[i].append(j)
            neighbors[j].append(i)

    processed, removed, replacements = bytearray(nt), set(), {}
    for seed in range(nt):
        if processed[seed] or not lengths[seed]:
            continue
        n = normals[seed]
        origin = p[seed, 0]
        patch = [seed]
        processed[seed] = 1
        for i in patch:
            for j in neighbors[i]:
                if (not processed[j] and n @ normals[j] >= _NORMAL_COSINE
                        and np.max(np.abs((p[j] - origin) @ n)) <= _PLANE_TOLERANCE):
                    processed[j] = 1
                    patch.append(j)
        if len(patch) < 3:
            continue
        axis = int(np.argmax(np.abs(n)))
        u, v = (axis + 1) % 3, (axis + 2) % 3
        if n[axis] < 0:
            u, v = v, u
        part = _patch_boundary(patch, triangles, lambda i: (positions[i, u].item(), positions[i, v].item()))
        if part is None:
            continue
        # Verify the projected triangle area equals the replacement area. This
        # catches pathological overlapping input not represented by a simple loop.
        projected = np.asarray(part)
        q = positions[projected][:, :, [u, v]]
        a, b = q[:, 1] - q[:, 0], q[:, 2] - q[:, 0]
        area = np.sum(a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0])
        original_area = np.sum(lengths[patch] * normals[patch, axis]) * np.sign(n[axis])
        if not isfinite(area) or abs(area - original_area) > 1e-9 * max(1., area):
            continue
        removed.update(patch)
        replacements[seed] = first[projected]
    if not removed:
        return UnitMesh(mesh.vertices, raw.tobytes(), mesh.bounds) if deduplicated else mesh

    indices = np.concatenate([replacements[i] if i in replacements else raw[i:i + 1]
                              for i in range(nt) if i in replacements or i not in removed])
    return UnitMesh(mesh.vertices, indices.astype('<u4').tobytes(), mesh.bounds)
