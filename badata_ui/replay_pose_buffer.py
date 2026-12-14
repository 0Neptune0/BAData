"""Bounded draw-only transitions between already applied replay observations."""
from math import hypot, isfinite

from .replay_interpolation import interpolate_unit_poses


class ReplayPoseBuffer:
    """Ease verified short pose updates without reading ahead in the replay."""

    duration_ms = 80
    max_duration_ms = 200
    max_record_gap_ms = 500
    # With no verified per-unit speed, larger moves snap rather than draw an
    # unsupported path. This is a display threshold, not a game speed limit.
    unchecked_distance = 40

    def __init__(self):
        self.clear()

    def clear(self):
        """Drop pending transitions; the next update establishes a baseline."""
        self._latest = {}
        self._transitions = {}
        self._now = None

    def update(self, units, samples, now_ms, *, speed_bounds=None):
        """Return drawing overrides only during normal forward playback.

        Both sides must come from one ScenePlayback. Clear on pause, seek, end,
        error, or a scene/view change. Optional speed bounds map NetIds to
        verified game-world units per second for the current lifetime.
        """
        if not isfinite(now_ms):
            self.clear()
            return {}
        if self._now is not None and now_ms < self._now:
            self.clear()
        baseline = self._now is None
        self._now = now_ms
        latest, transitions, result = {}, {}, {}
        seen, duplicates = set(), set()
        for unit in units:
            if unit.net_id in seen:
                duplicates.add(unit.net_id)
            seen.add(unit.net_id)
        for unit in units:
            key = unit.net_id
            pair = samples.get(key)
            if key in duplicates or not pair or pair[-1].unit != unit:
                continue
            tip = pair[-1]
            latest[key] = tip
            if baseline or len(pair) != 2:
                continue
            first, last = pair
            gap = last.time_ms - first.time_ms
            if (not 0 < gap <= self.max_record_gap_ms
                    or (last.frame_id - first.frame_id) & 0xffffffff != 1
                    or first.unit.custom_data != last.unit.custom_data
                    or first.unit.scale != last.unit.scale):
                continue
            previous = self._latest.get(key)
            tail = self._transitions.get(key)
            if previous is first and (first.unit.position, first.unit.rotation) != (unit.position, unit.rotation):
                distance = hypot(*(a - b for a, b in zip(first.unit.position, unit.position)))
                speed = speed_bounds.get(key) if speed_bounds is not None else None
                if not isfinite(distance) or (distance > self.unchecked_distance and
                        (type(speed) not in (int, float) or not isfinite(speed) or speed <= 0
                         or distance > speed * gap / 1000)):
                    continue
                # Always use this pair's endpoints, so a turn never cuts
                # diagonally across unobserved space to reach the new sample.
                duration = min(self.max_duration_ms, max(self.duration_ms, gap * 0.5))
                tail = first.unit, unit, now_ms, duration
            elif previous is not tip and previous is not first:
                continue  # Birth, boundary, or missed predecessor: snap.
            if tail is not None:
                pose = self._sample(key, tail, now_ms)
                if pose:
                    transitions[key] = tail
                    result.update(pose)
        self._latest, self._transitions = latest, transitions
        return result

    @staticmethod
    def _sample(key, tail, now_ms):
        start, end, began, duration = tail
        elapsed = now_ms - began
        if not 0 <= elapsed < duration:
            return {}
        return interpolate_unit_poses((start,), (end,), max(1.0, elapsed) / duration,
                                      continuous_ids=(key,))
