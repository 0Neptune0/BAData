"""Read-only evidence history. Build on a worker; never derive battle outcomes."""
from bisect import bisect_left
from collections import defaultdict
from dataclasses import dataclass
from math import isfinite
from types import MappingProxyType

from badata.replay.replay_buildings import decode_building_change
from badata.replay.replay_reader import iter_native_packets, iter_session_messages
from badata.replay.replay_scene import decode_destroy_id, decode_unit_deaths
from badata.replay.replay_transforms import decode_creation_batch, decode_single_creation

_MAX_ROWS = 200_000
_MAX_TRACKED_IDS = 400_000


@dataclass(frozen=True, slots=True)
class UnitHistoryEvent:
    time_ms: int
    kind: str
    net_id: int
    other_net_id: int | None = None
    value: int | float | None = None
    source: str = ''
    health: tuple[float, float] | None = None


@dataclass(frozen=True, slots=True)
class _Lifetime:
    start: int
    end: int | None
    events: tuple[UnitHistoryEvent, ...]
    times: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class UnitHistoryIndex:
    overall: tuple[UnitHistoryEvent, ...]
    coverage_end_ms: int | None
    stream_error: str
    truncated: bool
    _by_net: MappingProxyType

    def _life_at(self, net_id, time_ms, checkpoint_ms):
        if (self.coverage_end_ms is None or not isfinite(time_ms)
                or time_ms > self.coverage_end_ms):
            return None
        starts, lives = self._by_net.get(net_id, ((), ()))
        i = bisect_left(starts, time_ms) - 1
        if i < 0:
            return None
        life = lives[i]
        if ((life.end is not None and time_ms >= life.end)
                or (checkpoint_ms is not None and life.start <= checkpoint_ms)):
            return None
        return life

    def lifetime_key(self, net_id, time_ms, *, checkpoint_ms=None):
        """Return (NetId, main-stream creation ms), excluding boundary timestamps."""
        life = self._life_at(net_id, time_ms, checkpoint_ms)
        return None if life is None else (net_id, life.start)

    def engagement(self, net_id, end_ms, *, loss=False, key=None):
        """Include a recorded terminal event only for its verified main-stream life."""
        if self.coverage_end_ms is None or end_ms > self.coverage_end_ms:
            return ()
        starts, lives = self._by_net.get(net_id, ((), ()))
        if loss:
            i = bisect_left(starts, end_ms) - 1
            if i < 0:
                return ()
            life = lives[i]
            if life.end != end_ms or not any(e.kind == 'death' and e.time_ms == end_ms for e in life.events):
                return ()
        else:
            if key is None or key[0] != net_id or key[1] > end_ms:
                return ()
            i = bisect_left(starts, key[1])
            if i == len(starts) or starts[i] != key[1]:
                return ()
            life = lives[i]
            if life.end is not None and end_ms > life.end:
                return ()
        return life.events[bisect_left(life.times, end_ms - 10_000):bisect_left(life.times, end_ms + 1)]

    def recorded_death(self, key, cursor_ms):
        """Only a D1 on the selected lifetime can move the window to its end."""
        net_id, start = key
        starts, lives = self._by_net.get(net_id, ((), ()))
        i = bisect_left(starts, start)
        if i < len(starts) and starts[i] == start:
            events = lives[i].events
            if events and events[-1].kind == 'death' and events[-1].time_ms <= cursor_ms:
                return events[-1].time_ms
        return None

    def for_unit(self, net_id, time_ms, *, checkpoint_ms=None, limit=None):
        """Return earlier observations for the proven active lifetime only.

        Supply the actual snapshot seed time when playback uses a checkpoint;
        only creations strictly after that seed can establish identity here.
        """
        life = self._life_at(net_id, time_ms, checkpoint_ms)
        return self._rows_before(life, time_ms, limit)

    def for_lifetime(self, key, time_ms, *, checkpoint_ms=None, limit=None):
        """Read a previously verified selection by exact key, even after it ends.

        Keep the key scoped to this replay and pass the snapshot seed used
        when it was captured. Never construct a key from a current NetId alone.
        The cursor must pass an observation's timestamp before it is shown.
        """
        if (key is None or self.coverage_end_ms is None or not isfinite(time_ms)
                or time_ms > self.coverage_end_ms):
            return ()
        net_id, birth = key
        if birth >= time_ms or (checkpoint_ms is not None and birth <= checkpoint_ms):
            return ()
        starts, lives = self._by_net.get(net_id, ((), ()))
        i = bisect_left(starts, birth)
        if i == len(starts) or starts[i] != birth:
            return ()
        return self._rows_before(lives[i], time_ms, limit)

    @staticmethod
    def _rows_before(life, time_ms, limit):
        if life is None:
            return ()
        end = bisect_left(life.times, time_ms)
        start = 0 if limit is None else max(0, end - max(0, limit))
        return life.events[start:end]


@dataclass(slots=True)
class _LifeBuilder:
    net_id: int
    start: int
    end: int | None
    proven: bool
    events: list[UnitHistoryEvent]


class _LimitReached(Exception):
    pass


def build_unit_history(streams, firing_index=None, *, cancelled=None):
    """Index the main stream once, optionally adding the same replay's firing evidence.

    The caller must match worker results and the optional firing index to the
    same replay generation. Snapshot entities are not correlated to stream IDs.
    Unknown lifecycle data ends trusted coverage, rather than bridging a gap.
    """
    def check():
        if cancelled is not None and cancelled():
            raise InterruptedError('Replay unit history cancelled')

    rows, lives, active = [], [], {}
    last_boundary = {}
    coverage = timestamp = None
    stream_error = ''
    truncated = False

    def record(row, life=None):
        if len(rows) >= _MAX_ROWS:
            raise _LimitReached()
        rows.append(row)
        if life is not None and life.proven:
            life.events.append(row)

    def mark_boundary(net_id, time):
        if net_id not in last_boundary and len(last_boundary) >= _MAX_TRACKED_IDS:
            raise _LimitReached()
        same_ms = last_boundary.get(net_id) == time
        last_boundary[net_id] = time
        return same_ms

    def retire(net_id, time):
        old = active.pop(net_id, None)
        if old is not None:
            old.end = time
        return old

    check()
    if streams is not None:
        try:
            for time, _, packet in iter_session_messages(streams.session, validate_envelope=False):
                check()
                if timestamp is not None and time < timestamp:
                    raise ValueError('会话消息时间不是非递减顺序。')
                if time != timestamp:
                    coverage, timestamp = timestamp, time
                for code, kind, payload in iter_native_packets(packet):
                    check()
                    if code in (0xcb, 0xd2):
                        entities = (decode_creation_batch(bytes(payload)) if code == 0xcb
                                    else (decode_single_creation(bytes(payload)),))
                        for entity in entities:
                            check()
                            net_id = entity.net_id
                            same_ms = mark_boundary(net_id, time)
                            old = retire(net_id, time)
                            if entity.type_name == 'Unit':
                                life = _LifeBuilder(net_id, time, None, old is None and not same_ms, [])
                                lives.append(life)  # Ordinal matches FiringIndex's Unit birth ordinal.
                                active[net_id] = life
                                record(UnitHistoryEvent(time, 'create', net_id, source='CB' if code == 0xcb else 'D2'), life)
                    elif code in (0xd1, 0xd4):
                        ids = (decode_destroy_id(payload),) if code == 0xd4 else dict.fromkeys(decode_unit_deaths(payload))
                        for net_id in ids:
                            check()
                            mark_boundary(net_id, time)
                            life = retire(net_id, time)
                            record(UnitHistoryEvent(time, 'remove' if code == 0xd4 else 'death', net_id,
                                                    source='D4' if code == 0xd4 else 'D1'), life)
                    elif code == 0 and kind in (0x53, 0x54):
                        try:
                            change = decode_building_change(payload)
                        except ValueError:
                            continue  # No influence on unit lifetime identity.
                        record(UnitHistoryEvent(time, 'building_damage' if kind == 0x53 else 'building_destroy',
                                                change.building_id, value=change.damage,
                                                source='00 53' if kind == 0x53 else '00 54'))
            coverage = timestamp
        except _LimitReached:
            truncated = True
        except ValueError as exc:
            stream_error = str(exc)

    # Exclude the incomplete timestamp from all data, including overall rows.
    rows = [row for row in rows if coverage is not None and row.time_ms <= coverage]

    def observed_life(net_id, ordinal, time):
        if type(ordinal) is not int or not 1 <= ordinal <= len(lives):
            return None
        life = lives[ordinal - 1]
        if (life.net_id == net_id and life.proven and life.start < time
                and (life.end is None or time < life.end)):
            return life
        return None

    if firing_index is not None and coverage is not None and firing_index.coverage_end_ms is not None:
        end = min(coverage, firing_index.coverage_end_ms)
        try:
            for shot in firing_index.shot_observations:
                check()
                if shot.time_ms > end:
                    continue
                life = observed_life(shot.source_net_id, shot.source_instance_id, shot.time_ms)
                if life is None:
                    continue
                target = (observed_life(shot.target_net_id, shot.target_instance_id, shot.time_ms)
                          if shot.target_net_id is not None else None)
                record(UnitHistoryEvent(shot.time_ms, 'shot', shot.source_net_id,
                                        shot.target_net_id if target is not None else None,
                                        shot.ammunition_id, shot.evidence), life)
                if target is not None:
                    record(UnitHistoryEvent(shot.time_ms, 'aimed_at', shot.target_net_id, shot.source_net_id,
                                            shot.ammunition_id, shot.evidence), target)
            for drop in firing_index.health_drops:
                check()
                if drop.time_ms <= end:
                    life = observed_life(drop.net_id, drop.instance_id, drop.time_ms)
                    if life is not None:
                        record(UnitHistoryEvent(drop.time_ms, 'health_drop', drop.net_id,
                                                value=drop.before - drop.after, source='DD',
                                                health=(drop.before, drop.after)), life)
        except _LimitReached:
            truncated = True

    grouped = defaultdict(list)
    for life in lives:
        check()
        if life.proven and coverage is not None and life.start < coverage:
            events = tuple(sorted(life.events, key=lambda row: row.time_ms))
            grouped[life.net_id].append(_Lifetime(life.start, life.end, events, tuple(row.time_ms for row in events)))
    by_net = {key: (tuple(life.start for life in group), tuple(group)) for key, group in grouped.items()}
    overall = tuple(sorted(rows, key=lambda row: row.time_ms))
    check()
    return UnitHistoryIndex(overall, coverage, stream_error, truncated, MappingProxyType(by_net))
