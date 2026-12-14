"""Index recorded objective ownership without inferring capture progress."""
from bisect import bisect_right
from dataclasses import dataclass
from hashlib import sha256

from badata.replay.replay_objective_assets import is_audited_fa_objective_replay, objective_points
from badata.replay.replay_reader import (ReplayError, _length_end, _varint, iter_native_packets,
                           iter_session_messages)

NEUTRAL_OWNER = -1
_MAX_INT32 = (1 << 31) - 1
_MAX_CHANGES = 250_000
# Audited from the exact archive's AAO1 observer 0x51/kind-4 record.
_FA_OBSERVER_BASELINE_MS = 20_548
_FA_SESSION_SHA256 = '5ed34fcd6cb9447101afef5288e04e8d0161d397ddf8b332c5fe9817ef1c0604'


def _fields(data):
    end = len(data)
    pos = 0
    while pos < end:
        tag, pos = _varint(data, pos, end)
        field, wire = tag >> 3, tag & 7
        if not 0 < field < (1 << 29):
            raise ReplayError('无效的占点 protobuf 字段。')
        if wire == 0:
            value, pos = _varint(data, pos, end)
        elif wire == 2:
            start, pos = _length_end(data, pos, end)
            value = data[start:pos]
        elif wire in (1, 5):
            start = pos
            pos += 8 if wire == 1 else 4
            if pos > end:
                raise ReplayError('占点 protobuf 字段已截断。')
            value = data[start:pos]
        else:
            raise ReplayError('不支持的占点 protobuf 字段。')
        yield field, wire, value


def _select(body, wires):
    values = {}
    for field, wire, value in _fields(body):
        if field in wires:
            if field in values or wire != wires[field]:
                raise ReplayError('占点 protobuf 字段重复或类型无效。')
            values[field] = value
    return values


def _identity(body):
    fields = _select(body, {1: 0, 2: 0})
    zone, owner = fields.get(1, 0), fields.get(2, 0)
    if not (0 < zone <= _MAX_INT32):
        raise ReplayError('占点区域 ID 无效。')
    if owner == (1 << 64) - 1:
        owner = NEUTRAL_OWNER
    elif not 0 <= owner <= _MAX_INT32:
        raise ReplayError('占点队伍 ID 无效。')
    return zone, owner


def _seed(body, expected=None):
    fields = _select(body, {2: 2})
    if 2 not in fields:
        raise ReplayError('检查点缺少占点状态。')
    owners = {}
    for field, wire, entry in _fields(fields[2]):
        if field != 1:
            continue
        if wire != 2:
            raise ReplayError('占点检查点映射类型无效。')
        row = _select(entry, {1: 0, 2: 2})
        zone, owner = _identity(row.get(2, b''))
        if zone != row.get(1) or zone in owners or (expected is not None and zone not in expected):
            raise ReplayError('占点检查点区域签名不匹配。')
        owners[zone] = owner
    if expected is not None and owners.keys() != expected:
        raise ReplayError('占点检查点区域签名不完整。')
    return owners


def observer_seed(payload):
    """FA AAO1 0x51 kind 4 wraps the same zone map as checkpoint field 2."""
    wrapper = _select(payload, {1: 0, 2: 2})
    if wrapper.get(1) != 4 or 2 not in wrapper:
        raise ReplayError('无效的 FA 占点初始记录。')
    owners = _seed(payload)
    if not 1 <= len(owners) <= 128:
        raise ReplayError('无效的 FA 占点数量。')
    teams = {}
    for tag, wire, row in _fields(wrapper[2]):
        if (tag, wire) != (2, 2):
            continue
        fields = _select(row, {1: 0, 2: 0})
        team, side = fields.get(1), fields.get(2)
        if side not in (0, 1):
            continue
        if team is None or not 0 < team <= _MAX_INT32 or team in teams:
            raise ReplayError('无效的 FA 占点队伍。')
        teams[team] = ('Alpha', 'Bravo')[side]
    return tuple(sorted(owners.items())), tuple(sorted(teams.items()))


def _change(body, expected):
    fields = _select(body, {1: 2, 2: 0})
    zone, team = _identity(fields.get(1, b''))
    capture = fields.get(2, 0)
    if zone not in expected or capture not in (0, 1) or (capture and team == NEUTRAL_OWNER):
        raise ReplayError('主流占点区域、队伍或状态无效。')
    return zone, team if capture else NEUTRAL_OWNER


def _packets(blob, *, snapshot, cancelled):
    for t, _, packet in iter_session_messages(blob, validate_envelope=not snapshot):
        if cancelled is not None and cancelled():
            raise ReplayError('占点读取已取消。')
        for code, subtype, payload in iter_native_packets(packet):
            if (code, subtype) != (0, 0x51):
                continue
            # Known wrapper begins with its kind. Irrelevant payloads can be large.
            if len(payload) < 2 or payload[0] != 8 or payload[1] not in (2, 3):
                continue
            wrapper = _select(payload, {1: 0, 2: 2})
            if 2 not in wrapper:
                raise ReplayError('占点消息缺少负载。')
            yield t, wrapper[1], wrapper[2]


def recorded_objective_uids(streams, *, cancelled=None):
    """Return the full, consistent UID set from recorded stock checkpoint baselines."""
    signature = None
    try:
        for _, snapshot in streams.snapshots:
            baseline = None
            for _, kind, payload in _packets(snapshot, snapshot=True, cancelled=cancelled):
                if kind != 2:
                    continue
                if baseline is not None:
                    return frozenset()
                baseline = frozenset(_seed(payload, None))
                if not baseline or (signature is not None and baseline != signature):
                    return frozenset()
            if baseline is not None:
                signature = baseline
    except ReplayError:
        return frozenset()
    return signature or frozenset()


@dataclass(frozen=True, slots=True)
class ObjectiveIndex:
    """Per-zone immutable changes, with None (unknown) distinct from -1 (neutral)."""
    _tracks: tuple[tuple[int, tuple[int, ...], tuple[int, ...]], ...]

    def owners_at(self, time_ms):
        """Ownership after all recorded changes at or before the replay cursor."""
        result = {}
        for zone, times, owners in self._tracks:
            offset = bisect_right(times, time_ms) - 1
            result[zone] = owners[offset] if offset >= 0 else None
        return result


def build_objective_index(streams, zone_ids, *, cancelled=None, replay_id=None, fa_seed=None):
    """Index changes after a checkpoint or an exact archive's audited baseline."""
    ids = tuple(zone_ids)
    if not ids or any(type(zone) is not int or not 0 < zone <= _MAX_INT32 for zone in ids):
        return None
    expected = frozenset(ids)
    if len(expected) != len(ids):
        return None
    try:
        if cancelled is not None and cancelled():
            return None
        seeds = []
        audited_fa = is_audited_fa_objective_replay(replay_id)
        if audited_fa:
            if (expected != frozenset(row[0] for row in objective_points('Baltiisk', replay_id))
                    or sha256(streams.session).hexdigest() != _FA_SESSION_SHA256):
                return None
            seeds.append((_FA_OBSERVER_BASELINE_MS, dict.fromkeys(ids, NEUTRAL_OWNER)))
        elif fa_seed is not None:
            time_ms, rows, _ = fa_seed
            if len(rows) != len(ids) or dict(rows).keys() != expected:
                return None
            seeds.append((time_ms, dict(rows)))
        for point, snapshot in streams.snapshots:
            if cancelled is not None and cancelled():
                return None
            checkpoint = None
            for _, kind, payload in _packets(snapshot, snapshot=True, cancelled=cancelled):
                if kind != 2:
                    continue
                if checkpoint is not None:
                    raise ReplayError('检查点占点基线重复。')
                checkpoint = _seed(payload, expected)
            if checkpoint is not None:
                seeds.append((point.time_ms, checkpoint))
        if not seeds:
            return None
        seeds.sort(key=lambda s: s[0])
        tracks = {zone: ([], []) for zone in ids}

        def add(t, zone, owner):
            times, owners = tracks[zone]
            if not owners or owner != owners[-1]:
                times.append(t)
                owners.append(owner)

        seed_index = changes = 0
        for t, kind, payload in _packets(streams.session, snapshot=False, cancelled=cancelled):
            while seed_index < len(seeds) and seeds[seed_index][0] < t:
                ts, baseline = seeds[seed_index]
                for zone, owner in baseline.items():
                    add(ts, zone, owner)
                seed_index += 1
            if kind == 3:
                changes += 1
                if changes > _MAX_CHANGES:
                    return None
                zone, owner = _change(payload, expected)
                add(t, zone, owner)
        # Reader resumes at the first record strictly after the checkpoint. A
        # snapshot at T therefore wins over any main records at the same T.
        for t, baseline in seeds[seed_index:]:
            for zone, owner in baseline.items():
                add(t, zone, owner)
        if cancelled is not None and cancelled():
            return None
        return ObjectiveIndex(tuple((zone, tuple(times), tuple(owners))
                                    for zone, (times, owners) in tracks.items()))
    except ReplayError:
        return None
