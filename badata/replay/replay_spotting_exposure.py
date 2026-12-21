"""Offline game replay exposure proxy, not reconstructed FoW state.

Assumptions: nominal exposure 1; a supported firing anchor is one modeled
flash increment, not one proven native fire invocation; decay uses the
absolute replay-second grid, before shots at a tied timestamp. A committed
modeled detection can affect only the next nearby sample. Missing flash
increments, prior visibility, and native scheduler phase are not recovered.
"""
from collections import Counter
from collections.abc import Mapping
from math import isfinite
from types import MappingProxyType

from badata.core.freedom_arrow import FA_0914_VERSION
from badata.replay.replay_firing_events import _message, decode_firing_record
from badata.replay.replay_loadout_identity import build_replay_loadout_identities
from badata.replay.replay_projectile_tracks import _decode_missile_descriptor
from badata.replay.replay_reader import iter_native_packets, iter_session_messages
from badata.replay.replay_scene import decode_destroy_id, decode_unit_deaths
from badata.replay.replay_transforms import _uint32, decode_creation_batch, decode_single_creation
from badata.replay.replay_unit_ammo import build_fixed_stock_ammo_resolver, build_freedom_ammo_resolver


_BASELINE = 1.0
_CAP = 4.5
_DECAY = 0.15
_PERIOD_MS = 1000
_SPOTTED = 2.0
_FEEDBACK_MAX_GAP_MS = 1500


def _coefficients(tables, cap=_CAP):
    rows = tables.get('Weapons', ()) if tables is not None else ()
    if not isinstance(rows, (list, tuple)):
        return {}
    counts = Counter(row.get('Id') for row in rows if isinstance(row, Mapping) and type(row.get('Id')) is int)
    return {row['Id']: float(value) for row in rows
            if isinstance(row, Mapping) and type(row.get('Id')) is int and counts[row['Id']] == 1
            and type(value := row.get('FlashPerShot')) in (int, float) and isfinite(value) and 0 <= value and (cap is None or value <= cap)}


def _flash_candidate(mounts, coefficients, runtime_index, ammo):
    if not mounts or any(mount.ammo_ids is None for mount in mounts):
        return None
    # The wire index is not a preset ID. Only a single fixed-stock mount
    # safely implies index zero; the table order is not the native order.
    if len(mounts) == 1 and mounts[0].source == 'fixed_stock' and runtime_index != 0:
        return None
    compatible = [mount for mount in mounts if ammo in mount.ammo_ids]
    values = {coefficients.get(mount.weapon_id) for mount in compatible}
    return next(iter(values)) if len(values) == 1 else None


def _direct_anchor(raw, *, include_missiles=False):
    shot = decode_firing_record(raw, include_missiles=True)
    if shot is None or shot.sync_missile_transform or (shot.is_missile and not include_missiles):
        return None
    _, end = _uint32(raw, 0)
    _, begin = _uint32(raw, end + 1)
    index = _message(raw[begin:], {1: 0, 2: 0, 3: 2}).get(2, 0)
    return (shot.source_net_id, index, shot.ammunition_id) if 0 <= index <= 255 else None


def _missile_anchor(raw):
    descriptor = _decode_missile_descriptor(raw)
    if descriptor is None or descriptor.source_net_id is None or descriptor.ammo_id is None:
        return None
    fields = _message(raw, {1: 0, 2: 0, 3: 2, 4: 0})
    index = fields.get(2, 0)
    return (descriptor.source_net_id, index, descriptor.ammo_id) if 0 <= index <= 255 else None


class ExposureModel:
    """Monotonic sample state. No input pair sees writes from its own sample."""

    def __init__(self, shot_events=(), *, cap=_CAP, decay=_DECAY, period_ms=_PERIOD_MS,
                 spotted_penalty=_SPOTTED, fa_quiet=False, quiet_before_first_shot=False):
        self._fa_quiet = fa_quiet
        self._quiet_before_first_shot = quiet_before_first_shot
        self._last_shot = {}
        self._cap = cap
        self._decay = decay
        self._period_ms = period_ms
        self._spotted_penalty = spotted_penalty
        # Each event is (recorded time, (NetId, birth ms), candidate increment).
        # None models unresolved coefficient as [no increment, up to the cap].
        self._events = tuple(sorted(shot_events, key=lambda event: event[0]))
        self._cursor = 0
        self._flash = {}  # Lifetime → (second-grid index, lower flash, upper flash)
        self._sample_ms = None
        self._active = {}
        self._result = MappingProxyType({})
        self._feedback = frozenset()
        self._committed = False

    def _flash_at(self, key, tick, spotted_floor=False):
        prev, lo, hi = self._flash.get(key, (tick, _BASELINE, _BASELINE))
        delta = max(0, tick - prev)
        if not delta:
            return lo, hi
        # In this proxy a preceding sample can affect the floor for the first
        # subsequent decay tick. Later ticks have no refreshed tag evidence.
        if spotted_floor:
            lo, hi = max(self._spotted_penalty, lo - self._decay), max(self._spotted_penalty, hi - self._decay)
            delta -= 1
        return max(_BASELINE, lo - self._decay * delta), max(_BASELINE, hi - self._decay * delta)

    def preview(self, ms, units):
        """Evaluate an intermediate sample without changing feedback or shot state."""
        from copy import copy

        proxy = copy(self)
        proxy._flash = self._flash.copy()
        proxy._last_shot = self._last_shot.copy()
        return proxy.advance(ms, units)

    def advance(self, ms, units):
        if type(ms) is not int or ms < 0 or (self._sample_ms is not None and ms < self._sample_ms):
            raise ValueError('Exposure proxy requires monotonic replay milliseconds')
        if ms == self._sample_ms:
            return self._result
        units = tuple(units)
        counts = Counter(unit.net_id for unit in units)
        active = {(unit.net_id, unit.life): unit.side for unit in units
                  if counts[unit.net_id] == 1 and type(unit.net_id) is int and unit.net_id > 0
                  and type(unit.life) is int and 0 <= unit.life < ms and unit.ordinary is True}
        spotted = {target for observer, target in self._feedback if observer in active and target in active
                   and self._active[observer] == active[observer] and self._active[target] == active[target]}
        if self._sample_ms is None or ms - self._sample_ms > _FEEDBACK_MAX_GAP_MS:
            spotted.clear()
        previous_tick = self._sample_ms // self._period_ms if spotted else None
        first_feedback_tick = previous_tick + 1 if previous_tick is not None else None

        def read_flash(key, tick):
            previous = self._flash.get(key)
            use_floor = (not self._fa_quiet and key in spotted and
                         (previous[0] if previous is not None else previous_tick) < first_feedback_tick <= tick)
            if use_floor and previous is None:
                self._flash[key] = previous_tick, _BASELINE, _BASELINE
            return self._flash_at(key, tick, use_floor)

        # Only consume shots strictly before a sample; a recorded tie does
        # not describe the game's scan/write order. Replay second-grid decay
        # is applied before an increment in the same modeled tick.
        # For FA quiet rules, model a tied shot as already recorded.
        cutoff = ms + int(self._fa_quiet)
        while self._cursor < len(self._events) and self._events[self._cursor][0] < cutoff:
            time, key, amount = self._events[self._cursor]
            self._cursor += 1
            if self._fa_quiet:
                self._last_shot[key] = time
            tick = time // self._period_ms
            lo, hi = read_flash(key, tick)
            self._flash[key] = (tick, lo if amount is None else min(self._cap, lo + amount),
                                self._cap if amount is None else min(self._cap, hi + amount))
        tick = ms // self._period_ms
        result = {}
        for key in active:
            lo, hi = read_flash(key, tick)
            self._flash[key] = tick, lo, hi
            penalty = self._spotted_penalty if key in spotted else _BASELINE
            if self._fa_quiet and key in spotted:
                # Build 532 treats a missing last-shot entry as quiet. A
                # missing replay anchor is only a proxy for that condition.
                last = self._last_shot.get(key)
                quiet = (self._quiet_before_first_shot or ms - key[1] >= 10000) if last is None else ms - last >= 10000
                result[key] = min(1.2, penalty) if quiet else penalty
                continue
            lo, hi = max(lo, penalty), max(hi, penalty)
            if hi - lo <= 1e-9:
                result[key] = hi
        self._sample_ms, self._active = ms, active
        self._result = MappingProxyType(result)
        self._feedback, self._committed = frozenset(), False
        return self._result

    def commit(self, positive_pairs):
        if self._sample_ms is None or self._committed:
            return
        self._feedback = frozenset((observer, target) for observer, target in positive_pairs
                                   if observer in self._active and target in self._active
                                   and self._active[observer] is not None and self._active[target] is not None
                                   and self._active[observer] != self._active[target])
        self._committed = True


def build_exposure_model(streams, tables, history, *, cancelled=None, identities=None,
                         freedom_catalog=None, cap=_CAP, decay=_DECAY, period_ms=_PERIOD_MS,
                         spotted_penalty=_SPOTTED, fa_quiet=False):
    """Build a replay-local proxy using catalog candidates, never exact native slots."""
    if identities is None:
        identities = build_replay_loadout_identities(streams, cancelled=cancelled)
    freedom = freedom_catalog is not None
    resolve = (build_freedom_ammo_resolver(freedom_catalog) if freedom
               else build_fixed_stock_ammo_resolver(tables))
    coefficients = _coefficients(tables, None if freedom else _CAP)
    mounts = {}
    live_missiles = set()
    events, missile_births, direct_keys = [], [], set()
    for i, (time, _, packet) in enumerate(iter_session_messages(streams.session, validate_envelope=False)):
        if cancelled is not None and i % 1024 == 0 and cancelled():
            raise InterruptedError('Replay exposure proxy cancelled')
        for code, kind, raw in iter_native_packets(packet):
            anchor, from_birth = None, False
            if code == 2 and kind == 0x64:
                anchor = _direct_anchor(raw, include_missiles=freedom)
            elif code == 0xcb:
                for entity in decode_creation_batch(bytes(raw)):
                    live_missiles.discard(entity.net_id)
                    if entity.type_name == 'Missile':
                        live_missiles.add(entity.net_id)  # Snapshot state is not a launch.
            elif code == 0xd1:
                live_missiles.difference_update(decode_unit_deaths(raw))
            elif code == 0xd4:
                live_missiles.discard(decode_destroy_id(raw))
            elif code == 0xd2:
                entity = decode_single_creation(bytes(raw))
                if entity.type_name != 'Missile':
                    live_missiles.discard(entity.net_id)
                if entity.type_name == 'Unit':
                    key = entity.net_id, time
                    identity = identities.get(key)
                    if resolve is not None and identity is not None and not identity.conflicted:
                        mounts[key] = resolve.weapons_at_birth(entity.custom_data, identity=identity)
                elif entity.type_name == 'Missile':
                    if entity.net_id not in live_missiles and entity.parent_id == 0:
                        anchor = _missile_anchor(entity.custom_data)
                        from_birth = True
                    live_missiles.add(entity.net_id)
            if anchor is not None:
                net_id, index, ammo = anchor
                key = history.lifetime_key(net_id, time)
                if key is not None:
                    event = (time, key, _flash_candidate(mounts.get(key), coefficients, index, ammo))
                    token = (key, ammo)
                    if freedom and from_birth:
                        missile_births.append((token, event))
                    else:
                        events.append(event)
                        if freedom:
                            direct_keys.add(token)
    # A lifetime/ammo pair with direct records may also emit projectile births.
    # Prefer direct records rather than risk counting both representations.
    events.extend(event for token, event in missile_births if token not in direct_keys)
    if cancelled is not None and cancelled():
        raise InterruptedError('Replay exposure proxy cancelled')
    return ExposureModel(events, cap=cap, decay=decay, period_ms=period_ms,
                         spotted_penalty=spotted_penalty, fa_quiet=fa_quiet,
                         quiet_before_first_shot=fa_quiet and freedom and freedom_catalog.version == FA_0914_VERSION)
