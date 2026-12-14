"""Sample confirmed videogame Missile entities from offline recorded transforms."""
from collections import deque
from dataclasses import dataclass, field
from math import hypot, isfinite
from struct import unpack, unpack_from

from badata.replay.replay_firing_events import _message


# Suwalki recorded position gaps have a median of 100 ms and p95 of 103 ms.
_MAX_INTERPOLATION_GAP_MS = 250
PROJECTILE_TRAIL_MS = 500
_HISTORY_MS = PROJECTILE_TRAIL_MS + _MAX_INTERPOLATION_GAP_MS
_Position = tuple[float, float, float]


@dataclass(frozen=True, slots=True)
class ProjectileTrailPoint:
    position: _Position
    age_ms: int | float


@dataclass(frozen=True, slots=True)
class SceneProjectile:
    net_id: int
    instance_id: int
    position: _Position
    sample_time_ms: int | float
    direction: _Position | None = None
    trail: tuple[ProjectileTrailPoint, ...] = ()
    ammo_id: int | None = None
    source_net_id: int | None = None
    target_net_id: int | None = None
    ground_aim: _Position | None = None
    # Opaque replay-session guards, present only while the original Unit is active.
    source_instance_id: int | None = None
    target_instance_id: int | None = None
    observed_position: _Position | None = None
    observed_time_ms: int | float | None = None
    observed_speed: float | None = None  # Game world units/s over the last contiguous pair.


@dataclass(frozen=True, slots=True)
class ProjectileTerminalTrail:
    net_id: int
    instance_id: int
    time_ms: int
    trail: tuple[ProjectileTrailPoint, ...]
    position: _Position | None = None  # Exact validated D4 position, not an asserted hit.
    ammo_id: int | None = None  # Descriptor of the retired Missile lifetime.
    reason: int | None = None


@dataclass(frozen=True, slots=True)
class _MissileDescriptor:
    ammo_id: int | None = None
    source_net_id: int | None = None
    target_net_id: int | None = None
    ground_aim: _Position | None = None


def _positive_id(value):
    return value if 0 < value <= 0x7fffffff else None


def _decode_missile_descriptor(payload):
    # Exact D2 layout cross-checked against BA-Briefing 5f1b1b5 (src/import/scene.ts).
    # Source is outer field 4; the nested WeaponShot carries ammo and aim.
    if not payload or len(payload) > 256:
        return None
    try:
        descriptor = _message(payload, {1: 0, 2: 0, 3: 2, 4: 0})
        if descriptor.get(1) != 101:
            return None
        wrapper = _message(descriptor.get(3, b''), {1: 2})
        shot = _message(wrapper.get(1, b''), {1: 5, 2: 5, 3: 0, 4: 0, 5: 2, 6: 0, 7: 0, 8: 0, 9: 0})
        target = _positive_id(shot.get(6, 0))
        ground = _message(shot.get(5, b''), {1: 5, 2: 5, 3: 5})
        aim = None
        if ground:
            if len(ground) == 3 and not shot.get(6, 0):
                point = tuple(unpack('<f', ground[axis])[0] for axis in (1, 2, 3))
                if all(map(isfinite, point)):
                    aim = point
            target = None  # Conflicting aim encodings do not identify a target.
        return _MissileDescriptor(_positive_id(shot.get(3, 0)),
                                  _positive_id(descriptor.get(4, 0)), target, aim)
    except ValueError:
        return None


def _decode_terminal_position(reason, payload):
    # Stock Missile D4 records put world XYZ and quaternion before nine other bytes.
    if reason not in (1, 2) or len(payload) != 37:
        return None
    pose = unpack_from('<7f', payload)
    if not all(isfinite(value) for value in pose) or not 0.99 <= hypot(*pose[3:]) <= 1.01:
        return None
    return pose[:3]


def _newer(frame, previous):
    return previous is None or 0 < ((frame - previous) & 0xffffffff) < 0x80000000


def _direction(a, b):
    delta = tuple(end - start for start, end in zip(a, b))
    length = hypot(*delta)
    return tuple(component / length for component in delta) if length else None


@dataclass(slots=True)
class _Track:
    instance_id: int
    rooted: bool
    position: tuple[float | None, float | None, float | None]
    parent_frame: int | None = None
    position_frame: int | None = None
    samples: deque = field(default_factory=lambda: deque(maxlen=64))
    descriptor: _MissileDescriptor = field(default_factory=_MissileDescriptor)
    source_instance_id: int | None = None
    target_instance_id: int | None = None

    def observe(self, time_ms):
        if not self.rooted or not all(value is not None and isfinite(value) for value in self.position):
            self.samples.clear()
            return
        if self.samples and self.samples[-1][0] == time_ms:
            self.samples.pop()
        self.samples.append((time_ms, self.position))
        while len(self.samples) > 2 and self.samples[1][0] < time_ms - _HISTORY_MS:
            self.samples.popleft()

    def apply(self, delta, frame, time_ms):
        if delta.parent_id is not None and _newer(frame, self.parent_frame):
            self.parent_frame = frame
            rooted = delta.parent_id == 0
            if rooted != self.rooted:
                self.rooted = rooted
                self.position = (None, None, None)
                self.samples.clear()
        if not self.rooted or not _newer(frame, self.position_frame):
            return
        if any(value is not None for value in delta.position):
            self.position_frame = frame
            self.position = tuple(old if new is None else new for old, new in zip(self.position, delta.position))
            self.observe(time_ms)

    def _trail(self, position, head_ms, trail_ms):
        trail = [(head_ms, position)]
        newer_ms = head_ms
        for time_ms, previous in reversed(self.samples):
            if time_ms >= head_ms:
                continue
            age_ms = trail_ms - time_ms
            if age_ms > PROJECTILE_TRAIL_MS or newer_ms - time_ms > _MAX_INTERPOLATION_GAP_MS:
                break
            trail.append((time_ms, previous))
            newer_ms = time_ms
        return tuple(reversed(trail))

    def _observation(self, sample_ms):
        observed = None
        speed = None
        for time_ms, position in reversed(self.samples):
            if sample_ms is not None and time_ms > sample_ms:
                continue
            if observed is None:
                observed = time_ms, position
                continue
            gap = observed[0] - time_ms
            if 0 < gap <= _MAX_INTERPOLATION_GAP_MS:
                distance = hypot(*(later - earlier for earlier, later in zip(position, observed[1])))
                value = distance / (gap / 1000)
                speed = value if isfinite(value) else None
            break
        return (*observed, speed) if observed is not None else (None, None, None)

    def _projectile(self, net_id, position, head_ms, direction, sample_ms, units):
        # Age earlier observations against the display clock even if the head stalls.
        trail_ms = head_ms if sample_ms is None else max(sample_ms, head_ms)
        points = self._trail(position, head_ms, trail_ms)
        trail = tuple(ProjectileTrailPoint(point, trail_ms - time) for time, point in points[:-1])
        trail += (ProjectileTrailPoint(position, 0),)
        observed_ms, observed_position, speed = self._observation(sample_ms)
        descriptor = self.descriptor
        return SceneProjectile(
            net_id, self.instance_id, position, head_ms, direction, trail, descriptor.ammo_id,
            source_net_id=descriptor.source_net_id, target_net_id=descriptor.target_net_id,
            ground_aim=descriptor.ground_aim,
            source_instance_id=(self.source_instance_id
                                if units.get(descriptor.source_net_id) == self.source_instance_id else None),
            target_instance_id=(self.target_instance_id
                                if units.get(descriptor.target_net_id) == self.target_instance_id else None),
            observed_position=observed_position, observed_time_ms=observed_ms, observed_speed=speed,
        )

    def sample(self, net_id, sample_ms, units):
        samples = self.samples
        if not samples:
            return None
        before_ms, before = samples[0]
        direction = None
        later_samples = iter(samples)
        next(later_samples)
        for after_ms, after in later_samples:
            gap = after_ms - before_ms
            contiguous = gap <= _MAX_INTERPOLATION_GAP_MS
            direction = _direction(before, after) if contiguous else None
            if sample_ms is not None and sample_ms < after_ms:
                if sample_ms <= before_ms or not contiguous:
                    return self._projectile(net_id, before, before_ms, direction, sample_ms, units)
                weight = (sample_ms - before_ms) / gap
                position = tuple(start + (end - start) * weight for start, end in zip(before, after))
                return self._projectile(net_id, position, sample_ms, direction, sample_ms, units)
            before_ms, before = after_ms, after
        return self._projectile(net_id, before, before_ms, direction, sample_ms, units)


class ProjectileTracks:
    def __init__(self):
        self._active = {}
        self._units = {}
        self._last_unit_instance = 0
        self._last_instance = 0
        self._terminated = deque(maxlen=128)

    def terminate(self, net_id, reason, payload, time_ms):
        self._units.pop(net_id, None)
        track = self._active.pop(net_id, None)
        if track is None or not track.rooted:
            return
        position = _decode_terminal_position(reason, payload)
        if position is not None:
            points = track._trail(position, time_ms, time_ms)
            self._terminated.append((net_id, track.instance_id, time_ms, points,
                                     position, track.descriptor.ammo_id, reason))

    def terminal_trails(self, cursor_ms, sample_ms=None):
        if sample_ms is not None and not isfinite(sample_ms):
            raise ValueError('Projectile sample time must be finite')
        while self._terminated and cursor_ms - self._terminated[0][2] >= PROJECTILE_TRAIL_MS:
            self._terminated.popleft()
        clock = cursor_ms if sample_ms is None else min(sample_ms, cursor_ms)
        results = []
        for net_id, instance_id, time_ms, points, position, ammo_id, reason in self._terminated:
            display_ms = max(clock, time_ms)
            trail = tuple(ProjectileTrailPoint(position, display_ms - observed_ms)
                          for observed_ms, position in points if display_ms - observed_ms <= PROJECTILE_TRAIL_MS)
            results.append(ProjectileTerminalTrail(net_id, instance_id, time_ms, trail,
                                                   position=position, ammo_id=ammo_id, reason=reason))
        return tuple(results)

    def apply(self, code, records, time_ms, *, checkpoint=False):
        if code in (0xcb, 0xd2):
            for entity in records:
                self._active.pop(entity.net_id, None)
                self._units.pop(entity.net_id, None)
                if entity.type_name == 'Unit':
                    self._last_unit_instance += 1
                    self._units[entity.net_id] = self._last_unit_instance
                elif entity.type_name == 'Missile':
                    self._last_instance += 1
                    descriptor = (_decode_missile_descriptor(entity.custom_data) if code == 0xd2 else None)
                    descriptor = descriptor or _MissileDescriptor()
                    track = _Track(
                        self._last_instance, entity.parent_id == 0, entity.position, descriptor=descriptor,
                        source_instance_id=None if checkpoint else self._units.get(descriptor.source_net_id),
                        target_instance_id=None if checkpoint else self._units.get(descriptor.target_net_id),
                    )
                    track.observe(time_ms)
                    self._active[entity.net_id] = track
        elif code in (0xd1, 0xd4):
            for net_id in records:
                self._active.pop(net_id, None)
                self._units.pop(net_id, None)
        elif code == 0xd6 and self._active:
            relevant = {}
            for delta in records.deltas:
                if delta.net_id in self._active:
                    _, may_reparent = relevant.get(delta.net_id, (None, False))
                    relevant[delta.net_id] = (delta if delta.net_id not in relevant else None,
                                              may_reparent or delta.parent_id is not None)
            for net_id, (delta, may_reparent) in relevant.items():
                track = self._active[net_id]
                if delta is not None:
                    track.apply(delta, records.frame_id, time_ms)
                    continue
                if may_reparent and _newer(records.frame_id, track.parent_frame):
                    track.parent_frame = records.frame_id
                    track.rooted = False
                    track.position = (None, None, None)
                    track.samples.clear()
                if _newer(records.frame_id, track.position_frame):
                    track.position_frame = records.frame_id
                    track.position = (None, None, None)
                    track.samples.clear()

    def samples(self, sample_ms=None):
        if sample_ms is not None and not isfinite(sample_ms):
            raise ValueError('Projectile sample time must be finite')
        return tuple(projectile for net_id, track in self._active.items()
                     if (projectile := track.sample(net_id, sample_ms, self._units)) is not None)
