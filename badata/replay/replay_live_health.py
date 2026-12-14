"""Build an offline, same-clock index of game aiming and observed health drops."""
from bisect import bisect_right
from dataclasses import dataclass, field
from math import isfinite
from struct import unpack_from
from types import MappingProxyType
from typing import Literal, Mapping

from badata.replay.replay_buildings import BuildingChange

from badata.replay.replay_firing_events import SceneFiringEvent
from badata.replay.replay_loadout_identity import build_replay_loadout_identities
from badata.replay.replay_projectile_tracks import _decode_missile_descriptor, _decode_terminal_position
from badata.replay.replay_reader import _length_end
from badata.replay.replay_scene import SceneReducer, iter_entity_events
from badata.replay.replay_transforms import _signed, _uint32
from badata.replay.replay_unit_ammo import AmmoLifetime
from badata.replay.replay_unit_status import decode_creation_status

_Position = tuple[float, float, float]
_Point = tuple[int, _Position | None]
_MAX_POSITION_GAP_MS = 250


@dataclass(frozen=True, slots=True)
class HealthDrop:
    time_ms: int
    net_id: int
    instance_id: int
    before: float
    after: float
    position: _Position | None


@dataclass(frozen=True, slots=True)
class MissileBlocker:
    """Flagged firing input, not proof of a tracked projectile or impact."""

    time_ms: int
    target_net_id: int | None
    target_instance_id: int | None
    source_net_id: int
    ammunition_id: int
    ground_aim: _Position | None
    is_missile: bool
    sync_missile_transform: bool


@dataclass(frozen=True, slots=True)
class MissileTerminal:
    """Recorded removal pose with no asserted association to a shot or unit hit."""

    time_ms: int
    net_id: int
    position: _Position


@dataclass(frozen=True, slots=True)
class ShotObservation:
    time_ms: int
    source_net_id: int
    source_instance_id: int | None
    ammunition_id: int
    target_net_id: int | None
    target_instance_id: int | None
    ground_aim: _Position | None
    missile_net_id: int | None
    evidence: Literal['weapon_shot', 'missile_birth']


@dataclass(frozen=True, slots=True)
class BuildingEvent:
    time_ms: int
    change: BuildingChange
    destroyed: bool  # Native destruction request.


@dataclass(frozen=True, slots=True)
class UnitDeathEvent:
    time_ms: int
    net_id: int
    instance_id: int
    position: _Position | None


@dataclass(frozen=True, slots=True)
class FiringIndex:
    firing_events: tuple[SceneFiringEvent, ...]
    health_drops: tuple[HealthDrop, ...]
    coverage_end_ms: int | None
    health_sample_count: int = 0
    _paths: Mapping[tuple[int, int], tuple[int | None, tuple[_Point, ...]]] = field(
        default_factory=lambda: MappingProxyType({}), repr=False, compare=False)
    missile_blockers: tuple[MissileBlocker, ...] = ()
    missile_terminals: tuple[MissileTerminal, ...] = ()

    _ammo_lifetimes: Mapping[int, tuple[AmmoLifetime, ...]] = field(
        default_factory=lambda: MappingProxyType({}), repr=False, compare=False)

    shot_observations: tuple[ShotObservation, ...] = ()
    building_changes: tuple[BuildingEvent, ...] = ()
    unit_deaths: tuple[UnitDeathEvent, ...] = ()

    def unit_loadout_at(self, net_id, time_ms):
        """Return the reconciled D2 birth identity for this covered lifetime only."""
        life = self._ammo_lifetime_at(net_id, time_ms)
        return life.loadout if life is not None else None

    def unit_weapons_at(self, net_id, time_ms):
        """Return verified stock mounts for this lifetime, or None if unknown."""
        life = self._ammo_lifetime_at(net_id, time_ms)
        return life.weapons if life is not None else None

    def _ammo_lifetime_at(self, net_id, time_ms):
        if self.coverage_end_ms is None or not isfinite(time_ms):
            return None
        # A trailing checkpoint can extend playback past the last main-stream
        # record; the last indexed state still describes those units.
        sample = min(time_ms, self.coverage_end_ms)
        lives = self._ammo_lifetimes.get(net_id, ())
        index = bisect_right(lives, sample, key=lambda life: life.start_ms)
        if index:
            life = lives[index - 1]
            if life.end_ms is None or sample < life.end_ms:
                return life
        return None

    def ammo_lifetime_for(self, key, time_ms):
        """Match the history index's (NetId, main-stream creation ms) proof.

        Unlike NetId-only lookups, a cross-index join must not reuse the last
        covered state at a later, unindexed cursor.
        """
        if (key is None or self.coverage_end_ms is None or not isfinite(time_ms)
                or time_ms > self.coverage_end_ms):
            return None
        net_id, birth_ms = key
        life = self._ammo_lifetime_at(net_id, time_ms)
        return life if life is not None and life.start_ms == birth_ms else None

    def shot_counts_at(self, net_id, time_ms):
        life = self._ammo_lifetime_at(net_id, time_ms)
        return life.shot_counts(time_ms) if life is not None else None

    def unit_ammo_at(self, net_id, time_ms):
        life = self._ammo_lifetime_at(net_id, time_ms)
        return life.rows(time_ms) if life is not None else None

    def target_position_at(self, net_id, instance_id, time_ms):
        """Return exact or bounded same-lifetime interpolation; never extrapolate."""
        end, points = self._paths.get((net_id, instance_id), (None, ()))
        if not isfinite(time_ms) or (end is not None and time_ms >= end):
            return None
        index = bisect_right(points, time_ms, key=lambda point: point[0])
        if index == 0:
            return None
        before_ms, before = points[index - 1]
        if before_ms == time_ms:
            return before
        if index == len(points) or before is None:
            return None
        after_ms, after = points[index]
        if after is None or after_ms - before_ms > _MAX_POSITION_GAP_MS:
            return None
        weight = (time_ms - before_ms) / (after_ms - before_ms)
        return tuple(a + (b - a) * weight for a, b in zip(before, after))


def decode_health_frame(payload):
    """Decode optional GalaxyVarsFrame v1 Unit key 1 only; discard malformed framing."""
    if len(payload) < 2 or payload[0] != 1:
        return ()
    flags = payload[1]
    if not flags & 4 or flags & ~15:
        return ()
    try:
        offset = 2
        if flags & 1:
            _, offset = _length_end(payload, offset, len(payload))
        if flags & 2:
            count, offset = _uint32(payload, offset)
            if count > (len(payload) - offset) // 2:
                return ()
            for _ in range(count):
                _, offset = _uint32(payload, offset)
                _, offset = _length_end(payload, offset, len(payload))
        count, offset = _uint32(payload, offset)
        if count > (len(payload) - offset) // 2:
            return ()
        samples = {}
        seen = set()
        for _ in range(count):
            raw_id, offset = _uint32(payload, offset)
            start, offset = _length_end(payload, offset, len(payload))
            net_id = _signed(raw_id)
            if net_id in seen:
                samples.pop(net_id, None)
                continue
            seen.add(net_id)
            if net_id > 0 and start < offset and payload[start] == 0xa2:
                value = _entity_health(payload[start:offset])
                if value is not None:
                    samples[net_id] = value
        # Bit 8 denotes another optional section. Stop after the length-bounded
        # entity section rather than treating later content as entity values.
        if offset != len(payload) and not flags & 8:
            return ()
        return tuple(samples.items())
    except ValueError:
        return ()


def _entity_health(blob):
    offset = 1
    health = None
    try:
        while offset < len(blob):
            key = blob[offset]
            start, offset = _length_end(blob, offset + 1, len(blob))
            if key == 1:
                if health is not None or offset - start != 4:
                    return None
                health = unpack_from('<f', blob, start)[0]
                if not isfinite(health):
                    return None
    except ValueError:
        return None
    return health


def build_firing_index(streams, *, cancelled=None, fixed_stock_ammo_resolver=None,
                       progress=None, include_verified_missile_births=False):
    """Index main-stream events independently of playback seeks.

    Progress receives replay milliseconds. Missile birth counting requires the
    caller to have verified the exact archive against the audited SHA-256.
    """
    if progress is not None:
        progress(0)
    loadout_identities = build_replay_loadout_identities(streams, cancelled=cancelled)
    resolve_weapons = getattr(fixed_stock_ammo_resolver, 'weapons_at_birth', None)
    resolve_source = getattr(fixed_stock_ammo_resolver, 'source_at_birth', None)
    reducer = SceneReducer()
    shots, drops, blockers, terminals = [], [], [], []
    shot_observations, building_changes, unit_deaths = [], [], []
    direct_ammo_ids = set()
    last_progress = 0
    lifetime, health, paths, ended = {}, {}, {}, {}
    missiles = set()
    ammo_lifetimes = {}
    ammo_by_instance = {}
    instance = sample_count = 0
    coverage_end = None

    def position(net_id):
        state = reducer._units.get(net_id)
        if state is not None and state.rooted is True and all(v is not None and isfinite(v) for v in state.position):
            return state.position
        return None

    def retire(net_id, time):
        previous = lifetime.pop(net_id, None)
        if previous is not None:
            ended[net_id, previous] = time
        health.pop(net_id, None)

    def observe(net_id, time):
        key = (net_id, lifetime[net_id])
        points = paths.setdefault(key, [])
        point = time, position(net_id)
        if points and points[-1][0] == time:
            points[-1] = (time, None) if points[-1][1] is None else point
        else:
            points.append(point)

    for index, (time, code, rows) in enumerate(iter_entity_events(
            streams.session, record_boundaries=True, buildings=False, firing_events=True,
            health_frames=True, firing_missiles=True, projectile_terminals=True,
            building_changes=True)):
        if cancelled is not None and index % 1024 == 0 and cancelled():
            raise InterruptedError('Replay index cancelled')
        if code is None:
            coverage_end = time
            if progress is not None and time - last_progress >= 250:
                progress(time)
                last_progress = time
        elif code in (0xcb, 0xd2):
            reducer.apply(code, rows)
            for entity in rows:
                retire(entity.net_id, time)
                already_live_missile = entity.net_id in missiles
                missiles.discard(entity.net_id)
                if entity.type_name == 'Missile' and entity.parent_id == 0:
                    missiles.add(entity.net_id)
                    if include_verified_missile_births and code == 0xd2 and not already_live_missile:
                        descriptor = _decode_missile_descriptor(entity.custom_data)
                        if descriptor is not None and descriptor.ammo_id is not None:
                            source_instance = lifetime.get(descriptor.source_net_id)
                            if source_instance is not None:
                                shot_observations.append(ShotObservation(
                                    time, descriptor.source_net_id, source_instance, descriptor.ammo_id,
                                    descriptor.target_net_id, lifetime.get(descriptor.target_net_id),
                                    descriptor.ground_aim, entity.net_id, 'missile_birth'))
                if entity.type_name == 'Unit':
                    instance += 1
                    lifetime[entity.net_id] = instance
                    initial = initial_source = identity = weapons = None
                    if code == 0xd2:
                        identity = loadout_identities.get((entity.net_id, time))
                        if resolve_weapons is not None:
                            weapons = resolve_weapons(entity.custom_data, identity=identity)
                        initial = decode_creation_status(
                            entity.custom_data, recorded_at_ms=time, source='creation').ammo
                        if initial is not None:
                            initial_source = 'recorded'
                        elif fixed_stock_ammo_resolver is not None:
                            initial = fixed_stock_ammo_resolver(entity.custom_data, identity=identity)
                            if initial is not None:
                                initial_source = ((resolve_source(entity.custom_data, identity=identity)
                                                   if resolve_source is not None else None)
                                                  or 'fixed_stock')
                    shot_times = {}
                    ammo_lifetimes.setdefault(entity.net_id, []).append(
                        (instance, time, initial, shot_times, initial_source, identity, weapons))
                    ammo_by_instance[instance] = shot_times
                    observe(entity.net_id, time)
        elif code in (0xd1, 0xd4):
            if code == 0xd4:
                net_id, reason, payload = rows
                if net_id in missiles:
                    endpoint = _decode_terminal_position(reason, payload)
                    if endpoint is not None:
                        terminals.append(MissileTerminal(time, net_id, endpoint))
                rows = (net_id,)
            if code == 0xd1:
                for net_id in dict.fromkeys(rows):
                    if net_id in lifetime:
                        unit_deaths.append(UnitDeathEvent(time, net_id, lifetime[net_id], position(net_id)))
            reducer.apply(code, rows)
            for net_id in rows:
                retire(net_id, time)
                missiles.discard(net_id)
        elif code == 0xd6:
            candidates = {}
            for delta in rows.deltas:
                state = reducer._units.get(delta.net_id)
                if state is not None and (delta.parent_id is not None or delta.position != (None, None, None)):
                    candidates.setdefault(delta.net_id, (state.position, state.rooted))
            reducer.apply(code, rows)
            for net_id, (previous, rooted) in candidates.items():
                state = reducer._units[net_id]
                if state.position is not previous or state.rooted != rooted:
                    observe(net_id, time)
        elif code == 0xdd:
            for net_id, value in decode_health_frame(rows):
                if net_id not in lifetime:
                    continue
                sample_count += 1
                before = health.get(net_id)
                health[net_id] = value
                if before is not None and value < before:
                    drops.append(HealthDrop(time, net_id, lifetime[net_id], before, value, position(net_id)))
        elif code in (0x53, 0x54):
            building_changes.append(BuildingEvent(time, rows, code == 0x54))
        elif code == 0x64:
            source_instance = lifetime.get(rows.source_net_id)
            direct_ammo_ids.add(rows.ammunition_id)
            if not rows.sync_missile_transform:
                shot_observations.append(ShotObservation(
                    time, rows.source_net_id, source_instance, rows.ammunition_id,
                    rows.target_net_id, lifetime.get(rows.target_net_id), rows.ground_aim, None, 'weapon_shot'))
                if source_instance is not None:
                    ammo_by_instance[source_instance].setdefault(rows.ammunition_id, []).append(time)
            if rows.is_missile or rows.sync_missile_transform:
                blockers.append(MissileBlocker(time, rows.target_net_id, lifetime.get(rows.target_net_id),
                                               rows.source_net_id, rows.ammunition_id, rows.ground_aim,
                                               rows.is_missile, rows.sync_missile_transform))
                continue
            start = position(rows.source_net_id)
            aim = rows.ground_aim if rows.ground_aim is not None else position(rows.target_net_id)
            if start is not None and aim is not None and start != aim:
                shots.append(SceneFiringEvent(len(shots) + 1, time, rows.source_net_id, rows.ammunition_id,
                                              start, aim, rows.target_net_id, lifetime.get(rows.target_net_id)))
    if cancelled is not None and cancelled():
        raise InterruptedError('Replay index cancelled')
    # The audited archive has disjoint ammunition IDs on the two routes.
    # If a route overlaps, retain the direct observation for that ammunition.
    shot_observations = [event for event in shot_observations
                         if event.evidence == 'weapon_shot' or event.ammunition_id not in direct_ammo_ids]
    for event in shot_observations:
        if event.evidence == 'missile_birth':
            ammo_by_instance[event.source_instance_id].setdefault(event.ammunition_id, []).append(event.time_ms)
    targets = {(shot.target_net_id, shot.target_instance_id) for shot in shots if shot.target_net_id is not None}
    paths = MappingProxyType({key: (ended.get(key), tuple(paths[key])) for key in targets})
    frozen_ammo = MappingProxyType({net_id: tuple(
        AmmoLifetime(start, ended.get((net_id, instance_id)), initial,
                     MappingProxyType({ammo: tuple(times) for ammo, times in by_ammo.items()}), source, loadout, weapons)
        for instance_id, start, initial, by_ammo, source, loadout, weapons in lives)
        for net_id, lives in ammo_lifetimes.items()})
    if progress is not None and coverage_end is not None and coverage_end > last_progress:
        progress(coverage_end)
    return FiringIndex(tuple(shots), tuple(drops), coverage_end, sample_count, paths,
                       missile_blockers=tuple(blockers), missile_terminals=tuple(terminals),
                       _ammo_lifetimes=frozen_ammo, shot_observations=tuple(shot_observations),
                       building_changes=tuple(building_changes), unit_deaths=tuple(unit_deaths))
