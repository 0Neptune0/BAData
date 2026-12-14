"""Plan deterministic horizontal distance scans for the fictional battle simulator."""
from dataclasses import dataclass
from fractions import Fraction
from math import inf, isfinite, nextafter
from struct import pack, unpack
from sys import float_info

from badata.battle.battle_cqc import cqc_mounts, cqc_settings, is_cqc_scenario
from badata.battle.battle_simulation import (
    engagement_distance,
    prepare_stream_eligibility,
    probe_stream_eligibility,  # Retain the existing module-level import for callers.
    stream_range_windows,
)


EDGE_OFFSET = 0.01  # Also sample a practical 1 cm on each side of a range edge.
DEFAULT_TARGET_POINTS = 51
DEFAULT_WORK_CAP = 200_000
DEFAULT_POINT_CAP = 5_000


@dataclass(frozen=True)
class DistanceScanPoint:
    distance: float
    baseline: tuple[bool, bool]
    alternate: tuple[bool, bool] | None


@dataclass(frozen=True)
class DistanceScanPlan:
    start: float
    stop: float
    points: tuple[DistanceScanPoint, ...]
    intervals: tuple[tuple[float, float], ...]  # Consecutive qualifying samples, not continuous guarantees.
    work: int
    trial_targets: tuple[int, ...] = ()  # Last scheduled cumulative target per point for adaptive scans.

    @property
    def distances(self):
        return tuple(point.distance for point in self.points)


def _float_at(bits):
    return unpack('>d', pack('>Q', bits))[0]


_MAX_BITS = unpack('>Q', pack('>d', float_info.max))[0]


def _first_float(predicate):
    """Find the first nonnegative float satisfying a monotone predicate, or a sentinel."""
    low, high = 0, _MAX_BITS + 1
    while low < high:
        mid = (low + high) // 2
        if predicate(_float_at(mid)):
            high = mid
        else:
            low = mid + 1
    return low


def _horizontal_windows(lineup, elevations):
    # Search in binary64 order rather than trusting a square-root inverse and
    # a single nextafter: hypot can round to the same bound over many floats.
    def effective(horizontal):
        return engagement_distance(*lineup, horizontal, elevations=elevations)

    boundaries = {}

    def boundary(value, upper):
        key = value, upper
        if key not in boundaries:
            if upper:
                bits = _first_float(lambda x: effective(x) > value) - 1
            else:
                bits = _first_float(lambda x: effective(x) >= value)
            boundaries[key] = bits
        return boundaries[key]

    return tuple(tuple(sorted({(_float_at(first), _float_at(last))
                               for lower, upper in windows
                               if (first := boundary(lower, False)) <= (last := boundary(upper, True))}))
                 for windows in stream_range_windows(*lineup))


def _union(windows):
    merged = []
    for start, stop in sorted(windows):
        if merged and start <= merged[-1][1]:
            merged[-1] = merged[-1][0], max(stop, merged[-1][1])
        else:
            merged.append((start, stop))
    return merged


def _overlap(left, right):
    left, right = _union(left), _union(right)
    a = b = 0
    while a < len(left) and b < len(right):
        start = max(left[a][0], right[b][0])
        stop = min(left[a][1], right[b][1])
        if start <= stop:
            yield start, stop
        if left[a][1] <= right[b][1]:
            a += 1
        else:
            b += 1


def _neighbors(edge):
    return (edge - EDGE_OFFSET, nextafter(edge, -inf), edge,
            nextafter(edge, inf), edge + EDGE_OFFSET)


def _distance_bound(value):
    if value is None:
        return None
    if not isfinite(value) or value < 0:
        raise ValueError('扫描距离必须为非负有限数值。')
    return float(value) or 0.0  # Canonicalize negative zero for deterministic keys and labels.


def _sampled_intervals(points, mode):
    def qualifies(flags):
        return flags is not None and (all(flags) if mode == 'mutual' else any(flags))

    start = stop = None
    for point in points:
        if qualifies(point.baseline) or qualifies(point.alternate):
            if start is None:
                start = point.distance
            stop = point.distance
        elif start is not None:
            yield start, stop
            start = None
    if start is not None:
        yield start, stop


def plan_distance_scan(baseline, *, alternate=None, settings=None, morale=True, alternate_morale=None,
                       elevations=(0.0, 0.0), mode='either', start=None, stop=None,
                       target_points=DEFAULT_TARGET_POINTS, step=None, trials=1,
                       work_cap=DEFAULT_WORK_CAP, point_cap=DEFAULT_POINT_CAP):
    """Plan a uniform or fixed-step grid plus inclusive edges and their neighbors.

    Automatic modes use the conservative range envelope for either side or for
    both sides in the same lineup. Optional bounds refine that envelope; holes
    remain sampled. Custom bounds are independent of the candidate envelope.
    Actual initial stream eligibility is probed per point. Interval entries
    describe runs of sampled eligibility, not what happens between samples.
    """
    if mode not in ('either', 'mutual', 'custom'):
        raise ValueError('未知的距离扫描模式。')
    if len(elevations) != 2 or not all(isfinite(value) for value in elevations):
        raise ValueError('地面标高必须为两个有限数值。')
    if any(type(n) is not int or n < 1 for n in (trials, point_cap, work_cap)):
        raise ValueError('试验次数和扫描上限必须为正整数。')
    if step is None:
        if type(target_points) is not int or target_points < 2:
            raise ValueError('均匀采样的目标点数至少为 2。')
    elif not isfinite(step) or step <= 0:
        raise ValueError('固定步长必须为正的有限数值。')
    start, stop = _distance_bound(start), _distance_bound(stop)
    if start is not None and stop is not None and start > stop:
        raise ValueError('扫描起点不得大于终点。')
    if mode == 'custom' and (start is None or stop is None):
        raise ValueError('自定义扫描必须提供起点和终点。')

    lineups = (baseline,) if alternate is None else (baseline, alternate)
    runs_per_point = trials * len(lineups)
    capacity = min(point_cap, work_cap // runs_per_point)
    if not capacity:
        raise ValueError('距离扫描超过点数或总试验次数上限。')
    windows = tuple(_horizontal_windows(lineup, elevations) for lineup in lineups)
    # CQC is an isolated 0 m scene, not an extension of any weapon's range.
    cqc_flags = tuple(tuple(bool(cqc_mounts(unit)) for unit in lineup)
                      for lineup in lineups if cqc_settings(settings) and is_cqc_scenario(lineup, 0))
    zero_candidate = any(all(flags) if mode == 'mutual' else any(flags) for flags in cqc_flags)
    edges = {edge for sides in windows for side in sides for window in side for edge in window}
    if zero_candidate:
        edges.add(0.0)
    if mode != 'custom':
        candidates = [window for left, right in windows
                      for window in (_overlap(left, right) if mode == 'mutual' else (*left, *right))]
        if zero_candidate:
            candidates.append((0.0, 0.0))
        if not candidates:
            raise ValueError('所选阵容没有符合此模式的候选射程；可使用自定义范围。')
        lower = max(0.0, min(_neighbors(min(a for a, _ in candidates))))
        upper = min(float_info.max, max(_neighbors(max(b for _, b in candidates))))
        start = lower if start is None else max(lower, start)
        stop = upper if stop is None else min(upper, stop)
        if start > stop:
            raise ValueError('细化范围与自动扫描范围不相交。')

    distances = set()

    def add(distance):
        if start <= distance <= stop and distance not in distances:
            if len(distances) == capacity:
                raise ValueError('距离扫描超过点数或总试验次数上限。')
            distances.add(distance)

    add(start)
    add(stop)
    for edge in sorted(edges):
        for distance in _neighbors(edge):
            add(distance)
    if stop > start:
        if step is None:
            # Count before iterating or allocating the uniform grid.
            if target_points > capacity:
                raise ValueError('距离扫描超过点数或总试验次数上限。')
            add_grid = (start + (stop - start) * (i / (target_points - 1))
                        for i in range(1, target_points - 1))
        else:
            # Exact quotient avoids overflow for tiny steps and huge spans.
            step = Fraction(step)
            origin = Fraction(start)
            last = (Fraction(stop) - origin) // step
            if last >= capacity:
                raise ValueError('距离扫描超过点数或总试验次数上限。')
            add_grid = (float(origin + i * step) for i in range(1, last + 1))
        for distance in add_grid:
            add(distance)

    prepared = prepare_stream_eligibility(*baseline, settings, morale=morale, elevations=elevations)
    paired = (None if alternate is None else prepare_stream_eligibility(
        *alternate, settings, morale=morale if alternate_morale is None else alternate_morale,
        elevations=elevations))
    points = tuple(DistanceScanPoint(distance, prepared.flags(distance),
                                    None if paired is None else paired.flags(distance))
                   for distance in sorted(distances))
    return DistanceScanPlan(start, stop, points, tuple(_sampled_intervals(points, mode)), len(points) * runs_per_point)
