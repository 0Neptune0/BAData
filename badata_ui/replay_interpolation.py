"""Visual-only interpolation of already decoded, continuous world poses."""
from collections import Counter
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from math import acos, hypot, isfinite, sin

from badata.replay.replay_scene import SceneUnit


@dataclass(frozen=True, slots=True)
class VisualUnitPose:
    position: tuple[float, float, float]
    rotation: tuple[float, float, float, float]  # Unity xyzw


def _finite_vector(value, size):
    return (isinstance(value, tuple) and len(value) == size
            and all(type(x) in (int, float) and isfinite(x) for x in value))


def _normalize(q):
    length = hypot(*q)
    if not isfinite(length) or length <= 1e-8:
        return None
    return tuple(x / length for x in q)


def _slerp(a, b, t):
    dot = sum(x * y for x, y in zip(a, b))
    if dot < 0.0:
        b = tuple(-x for x in b)
        dot = -dot
    if dot > 0.9995:
        return _normalize(tuple((1.0 - t) * x + t * y for x, y in zip(a, b)))
    theta = acos(max(0.0, min(1.0, dot)))
    left, right = sin((1.0 - t) * theta), sin(t * theta)
    return _normalize(tuple(left * x + right * y for x, y in zip(a, b)))


def interpolate_unit_poses(current: Sequence[SceneUnit], following: Sequence[SceneUnit],
                           fraction: float, *, continuous_ids: Collection[int]
                           ) -> dict[int, VisualUnitPose]:
    """Return only pose overrides for units already present in ``current``.

    The caller must prove that each eligible ID remains the same lifetime and
    has a continuous world-space transform throughout the interval (no reuse,
    reparenting, discontinuity or skipped/unverified records). Endpoint equality
    alone cannot prove that. Empty output means use the authoritative poses.
    This does not interpolate scale, select frames, or publish scene identity.
    """
    if not continuous_ids or not 0.0 < fraction <= 1.0:
        return {}
    eligible = frozenset(continuous_ids)
    left_counts = Counter(unit.net_id for unit in current)
    right_counts = Counter(unit.net_id for unit in following)
    right = {unit.net_id: unit for unit in following if right_counts[unit.net_id] == 1}
    result = {}
    for a in current:
        key = a.net_id
        if key not in eligible or left_counts[key] != 1 or key not in right:
            continue
        b = right[key]
        if (a.custom_data != b.custom_data or a.scale != b.scale
                or not _finite_vector(a.position, 3) or not _finite_vector(b.position, 3)
                or not _finite_vector(a.rotation, 4) or not _finite_vector(b.rotation, 4)):
            continue
        qa, qb = _normalize(a.rotation), _normalize(b.rotation)
        if qa is None or qb is None:
            continue
        rotation = _slerp(qa, qb, fraction)
        position = tuple((1.0 - fraction) * x + fraction * y for x, y in zip(a.position, b.position))
        if rotation is not None and _finite_vector(position, 3):
            result[key] = VisualUnitPose(position, rotation)
    return result
