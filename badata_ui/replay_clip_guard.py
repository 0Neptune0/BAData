"""Experimental CPU proof for the replay camera's near slab. No Qt dependency."""
from math import radians, tan
from time import perf_counter


class NearSlab:
    """Cache compact hierarchies whose leaves reference the original mesh bytes."""

    def __init__(self, *, byte_limit=24 * 1024**2, triangle_limit=2_000_000, query_ms=6):
        import numpy as np

        self.np = np
        self.byte_limit = byte_limit
        self.triangle_limit = triangle_limit
        self.query_ms = query_ms
        self.bytes = self.triangles = 0
        self._indices = {}
        self.identity = None

    def bind_identity(self, scene_version, surfaces):
        """Bind a cache to immutable scene version and exact source bytes."""
        identity = (scene_version, tuple((id(v), id(i), len(v), len(i)) for v, i, *_ in surfaces))
        if self.identity != identity:
            self._indices.clear()
            self.bytes = self.triangles = 0
            self.identity = identity
        return identity

    def _index(self, vertices, indices, *, vertex_limit=1_000_000):
        np = self.np
        key = id(vertices), id(indices)
        if key in self._indices:
            return self._indices[key]
        count = len(indices) // 12
        # Each leaf covers 8 triangles; less than 2 nodes per leaf, 24 bytes
        # per node and a 4-byte order entry per triangle. Include small tails.
        estimate = 10 * count + 1024
        if (type(vertices) is not bytes or type(indices) is not bytes or
                len(vertices) % 24 or len(indices) % 12 or not count or
                len(vertices) // 24 > vertex_limit or count > 1_000_000 or
                count > self.triangle_limit - self.triangles or
                estimate > self.byte_limit - self.bytes):
            return None
        points = np.frombuffer(vertices, '<f4').reshape(-1, 6)[:, :3]
        faces = np.frombuffer(indices, '<u4').reshape(-1, 3)
        if faces.max() >= len(points) or not np.isfinite(points).all():
            return None
        lo = points[faces[:, 0]].copy()
        hi = lo.copy()
        for j in (1, 2):
            v = points[faces[:, j]]
            np.minimum(lo, v, out=lo)
            np.maximum(hi, v, out=hi)
        centers = (lo.astype('d') + hi) * .5
        quantized = ((centers - centers.min(0)) / np.maximum(np.ptp(centers, axis=0), 1e-9)*1023).clip(0, 1023).astype('u4')

        def spread(a):
            for shift, mask in ((16, 0x030000ff), (8, 0x0300f00f), (4, 0x030c30c3), (2, 0x09249249)):
                a = (a | (a << shift)) & mask
            return a

        order = np.argsort(spread(quantized[:, 0]) | (spread(quantized[:, 1]) << 1)
                           | (spread(quantized[:, 2]) << 2)).astype('u4')
        starts = np.arange(0, count, 8)
        levels = [(np.minimum.reduceat(lo[order], starts, axis=0), np.maximum.reduceat(hi[order], starts, axis=0))]
        while len(levels[-1][0]) > 1:
            a, b = levels[-1]
            starts = np.arange(0, len(a), 2)
            levels.append((np.minimum.reduceat(a, starts, axis=0), np.maximum.reduceat(b, starts, axis=0)))
        size = order.nbytes + sum(a.nbytes + b.nbytes for a, b in levels)
        if size > self.byte_limit - self.bytes:
            return None
        self.bytes += size
        self.triangles += count
        result = points, faces, order, levels
        self._indices[key] = result  # NumPy views retain the exact immutable byte sources.
        return result

    def prebuilt(self, requests, cancelled):
        """Build a detached cache; the caller alone may publish it."""
        result = type(self)(byte_limit=self.byte_limit, triangle_limit=self.triangle_limit, query_ms=self.query_ms)
        result.bytes, result.triangles = self.bytes, self.triangles
        result._indices = self._indices.copy()
        result.identity = self.identity
        for vertices, indices, tag in requests:
            if cancelled.is_set():
                return None
            # Permit only the verified Suwalki building mesh shape through
            # the stricter ordinary single-mesh vertex budget.
            limit = 1_500_000 if (tag == 'buildingPreview' and len(vertices) == 1_458_720 * 24
                                  and len(indices) == 785_760 * 12) else 1_000_000
            result._index(vertices, indices, vertex_limit=limit)
        return None if cancelled.is_set() else result

    def clear(self, surfaces, instances, **options):
        """Boolean convenience API; timeout cannot authorize clipping."""
        return self.prove(surfaces, instances, **options) is True

    def prove(self, surfaces, instances, *, camera, build=False, began=None, missing=None):
        """Return True for proof, False for other blockers, None on timeout.

        Camera tuple: (target, distance, pitch, bearing, aspect), vertical FOV
        51°. Surfaces are (vertex bytes, index bytes, bounds); instances are
        (world center, three half-axes as columns). Any doubt means old near.
        build is for an explicit diagnostic warmup, not an interactive query.
        """
        np = self.np
        began = perf_counter() if began is None else began
        target, distance, pitch, bearing, aspect = camera
        if not np.isfinite([*target, distance, pitch, bearing, aspect]).all() or not (0 < distance < 40000 and 0 < aspect <= 8):
            return False
        p, b = np.deg2rad([pitch, bearing])
        back = np.array([np.sin(b)*np.cos(p), -np.sin(p), np.cos(b)*np.cos(p)])
        forward = -back
        right = np.array([np.cos(b), 0, -np.sin(b)])
        up = np.cross(back, right)
        y = tan(radians(25.5))
        x = y * aspect
        planes = np.array([forward, -forward, x*forward+right, x*forward-right, y*forward+up, y*forward-up])
        eye = np.array(target) + distance * back
        k = -planes @ eye - [max(.2, distance/5000), -8, 0, 0, 0, 0] + .02
        pos, neg = planes.clip(min=0), planes.clip(max=0)

        def hits(lo, hi):
            return np.all(hi @ pos.T + lo @ neg.T + k >= -1e-5, axis=-1)

        if instances:
            centers, axes = map(np.asarray, zip(*instances))
            if (not np.isfinite(centers).all() or not np.isfinite(axes).all() or
                    np.any(np.all(centers @ planes.T + k + np.abs(planes @ axes).sum(axis=-1) >= -1e-5, axis=-1))):
                return False
        unindexed = False
        for vertices, indices, (lo, hi) in surfaces:
            if not np.isfinite([lo, hi]).all() or np.any(np.asarray(lo) > hi):
                return False
            if not build and (perf_counter()-began)*1000 > self.query_ms:
                return None
            if not hits(np.asarray(lo), np.asarray(hi)):
                continue
            entry = self._index(vertices, indices) if build else self._indices.get((id(vertices), id(indices)))
            if entry is None:
                if missing is None:
                    return False
                missing.append((vertices, indices))
                unindexed = True
                continue
            points, faces, order, levels = entry
            ids = np.array([0])
            for depth, (a, b) in enumerate(reversed(levels)):
                ids = ids[ids < len(a)]
                ids = ids[hits(a[ids], b[ids])]
                if not len(ids):
                    break
                if len(ids) > 256:
                    return False
                if not build and (perf_counter()-began)*1000 > self.query_ms:
                    return None
                if depth+1 < len(levels):
                    ids = (2*ids[:, None] + np.arange(2)).ravel()
            if len(ids):
                ids = (8*ids[:, None] + np.arange(8)).ravel()
                tris = points[faces[order[ids[ids < len(order)]]]]
                # Triangles not excluded by a plane conservatively block the
                # proof; no need to risk a false negative in polygon clipping.
                if np.any(np.all(np.max(tris @ planes.T + k, axis=1) >= -1e-5, axis=1)):
                    return False
        if not build and (perf_counter()-began)*1000 > self.query_ms:
            return None
        return not unindexed
