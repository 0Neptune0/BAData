"""Three-dimensional geometry for the stationary game duel (metres)."""
from dataclasses import dataclass
from math import dist, sqrt

Point = tuple[float, float, float]


@dataclass(frozen=True)
class Box:
    low: Point
    high: Point

    def entry(self, start: Point, end: Point):
        """First segment parameter inside the closed box; None if disjoint."""
        lo, hi = 0.0, 1.0
        for a, b, lower, upper in zip(start, end, self.low, self.high):
            delta = b - a
            if not delta:
                if not lower <= a <= upper:
                    return None
                continue
            near, far = (lower - a) / delta, (upper - a) / delta
            if near > far:
                near, far = far, near
            if near > lo:
                lo = near
            if far < hi:
                hi = far
            if lo > hi:
                return None
        return lo


def mix(a: Point, b: Point, t: float) -> Point:
    return tuple(x + (y - x) * t for x, y in zip(a, b))


def first_contact(path, box: Box | None, ground: float, *, ground_contact=True):
    """Resolve a sampled trajectory against a box and a virtual ground plane."""
    for (start_time, a), (end_time, b) in zip(path, path[1:]):
        # Most segments are wholly before or beyond the target along the range axis.
        hit = None
        if box is not None and not ((a[1] < box.low[1] and b[1] < box.low[1])
                                    or (a[1] > box.high[1] and b[1] > box.high[1])):
            hit = box.entry(a, b)
        floor = None
        if ground_contact and b[2] < a[2] and a[2] >= ground >= b[2]:
            floor = (a[2] - ground) / (a[2] - b[2])
        if hit is not None and (floor is None or hit <= floor):
            return start_time + (end_time - start_time) * hit, mix(a, b, hit), True
        if floor is not None:
            return start_time + (end_time - start_time) * floor, mix(a, b, floor), False
    return (*path[-1], False)


def proximity_pass(path, center: Point, radius: float, *, before=float('inf')):
    """First closest pass within radius and strictly before the time limit."""
    was_approaching = False
    cx, cy, cz = center
    for (t0, a), (t1, b) in zip(path, path[1:]):
        if t0 >= before:
            break
        ax, ay, az = a
        bx, by, bz = b
        dx, dy, dz = bx - ax, by - ay, bz - az
        # Keep sum's floating-point reduction order and rounding.
        length_sq = sum((dx * dx, dy * dy, dz * dz))
        if not length_sq:
            continue
        projection = sum(((cx - ax) * dx, (cy - ay) * dy, (cz - az) * dz))
        if 0 < projection < length_sq or (was_approaching and projection <= 0):
            u = max(0.0, projection / length_sq)
            point = (ax + dx * u, ay + dy * u, az + dz * u)
            if dist(point, center) <= radius:
                time = t0 + (t1 - t0) * u
                return (time, point) if time < before else None
        was_approaching = projection >= length_sq
    return None


def sphere_entry_time(path, center: Point, radius: float):
    for (start_time, start), (end_time, end) in zip(path, path[1:]):
        offset = tuple(a - c for a, c in zip(start, center))
        delta = tuple(b - a for a, b in zip(start, end))
        c = sum(v * v for v in offset) - radius * radius
        if c <= 0:
            return start_time
        a = sum(v * v for v in delta)
        b = sum(v * w for v, w in zip(offset, delta))
        disc = b * b - a * c
        if a and b < 0 and disc >= 0:
            u = c / (-b + sqrt(disc))
            if u <= 1:
                return start_time + (end_time - start_time) * u
    return None


def effective_distance(point: Point, center: Point, radius: float) -> float:
    return max(0.0, dist(point, center) - radius)
