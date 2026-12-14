"""Conditional stock smoke reconstruction; not a native replay smoke stream.

AA is joined to a recent world-root position and the recorded stock loadout.
Shells use aim XZ, terrain Y and nominal distance/velocity, not simulated hits.
The native sphere/overlap kernel is approximated in double precision; opacity
uses continuous phase timing rather than original update ticks. Checkpoint
carry-in, countermeasures and unrecognized sources are not reconstructed.
"""
from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from math import dist, floor, isfinite, sqrt

from badata.catalog.configuration import ConfigurationResolver
from badata.replay.replay_firing_events import decode_firing_record
from badata.replay.replay_loadout_identity import build_replay_loadout_identities
from badata.replay.replay_reader import iter_native_packets, iter_session_messages
from badata.replay.replay_transforms import (_signed, _uint32, decode_creation_batch,
                               decode_single_creation, decode_transform_frame)
from badata.replay.replay_transport import _fields, creation_container, decode_transport_message


def _num(v):
    return type(v) in (int, float) and isfinite(v)


def _xyz(p):
    return isinstance(p, tuple) and len(p) == 3 and all(_num(v) for v in p)


def _span(a, b, v, length, c, radius):
    ca, cb = dist(c, a), dist(c, b)
    if max(ca, cb) > length + radius:
        return None
    p = tuple(x-y for x, y in zip(c, a))
    along = sum(x*y for x, y in zip(p, v))
    perpendicular = sum((x-along*y)**2 for x, y in zip(p, v))
    if perpendicular >= radius*radius:
        return None
    h = sqrt(radius*radius-perpendicular)
    lo = 0. if ca < radius else abs(along)-h
    if cb < radius:
        hi = length
    elif ca < radius:
        hi = length - (abs(along-length)-h)
    else:
        hi = lo+2*h
    return (lo, hi) if 0 <= lo < hi else None


@dataclass(frozen=True, slots=True)
class SmokeFrame:
    clouds: tuple = ()  # Ordered (world XYZ, radius metres, current opacity).
    uncertain: bool = False

    def cost(self, a, b) -> float | None:
        if self.uncertain or not _xyz(a) or not _xyz(b):
            return None
        length = dist(a, b)
        if not isfinite(length) or length <= 0:
            return None
        if not self.clouds:
            return 0.
        v = tuple((y-x)/length for x, y in zip(a, b))
        spans = []
        for c, radius, opacity in self.clouds:
            hit = _span(a, b, v, length, c, radius)
            if hit is None:
                continue
            lo, hi = hit
            for i, (old_lo, old_hi, old_opacity) in enumerate(spans):
                if old_hi <= old_lo:
                    continue
                if old_lo >= lo and hi >= old_hi:
                    spans[i] = old_lo, old_lo, old_opacity
                elif old_lo <= lo < old_hi and old_lo < hi <= old_hi:
                    lo = hi
                    break
                elif old_lo <= lo < old_hi:
                    if opacity < old_opacity:
                        lo = old_hi
                    else:
                        spans[i] = old_lo, lo, old_opacity
                elif old_lo < hi <= old_hi:
                    if opacity < old_opacity:
                        hi = old_lo
                    else:
                        spans[i] = hi, old_hi, old_opacity
                if hi <= lo:
                    break
            if hi > lo:
                spans.append((lo, hi, opacity))
        if length <= 45.:
            return sum(hi-lo for lo, hi, _ in spans)
        k = 0
        cost = 0.
        for lo, hi, opacity in spans:
            if hi > lo:
                n = floor(hi-lo) + 1
                cost += n * opacity + 1.5 * n * (2*k + n + 1)
                k += n
        return cost


@dataclass(frozen=True, slots=True)
class _Cloud:
    start: int
    hold: float
    fade: float
    center: tuple | None
    radius: float

    @property
    def duration(self):
        return self.hold + 2 * self.fade


@dataclass(frozen=True, slots=True)
class SmokeCoverage:
    ability_events: int
    estimated_ability: int
    shell_events: int
    estimated_shell: int
    unresolved_events: int
    end_ms: int


@dataclass(frozen=True, slots=True)
class SmokeModel:
    coverage: SmokeCoverage
    _starts: tuple
    _clouds: tuple
    _horizon: float

    def at(self, ms) -> SmokeFrame:
        if not _num(ms) or not 0 <= ms <= self.coverage.end_ms:
            return SmokeFrame(uncertain=True)
        clouds = []
        for j in range(bisect_left(self._starts, ms-self._horizon), bisect_right(self._starts, ms)):
            c = self._clouds[j]
            age = ms-c.start
            if age >= c.duration:
                continue
            if c.center is None:
                return SmokeFrame(uncertain=True)
            opacity = min(1., age/c.fade, (c.duration-age)/c.fade) if c.fade else 0.
            clouds.append((c.center, c.radius, opacity))
        return SmokeFrame(tuple(clouds))


class _Stock(ConfigurationResolver):
    def __init__(self, tables):
        self.raw_data = tables
        self.id_maps = {name: {r['Id']: r for r in tables[name]}
                        for name in ('Units', 'Options', 'Abilities', 'Ammunitions')}

    def get_option_unit_replacement(self, option):
        ident = (option.get('ReplaceUnitId') or option.get('ReplacementUnitId')
                 or option.get('ReplaceUnit') or 0)
        return ident, self.id_maps['Units'].get(ident)

    def smoke_ammo(self, ident):
        if ident is None or ident.conflicted or ident.option_ids is None:
            return None
        try:
            options = [self.id_maps['Options'][i] for i in ident.option_ids]
            if ident.unit_id not in self.id_maps['Units']:
                return None
            if any(r and i is None for r, i in map(self.get_option_unit_replacement, options)):
                return None
            ability, = (a for a in self.get_unit_abilities(ident.unit_id, options) if a.get('IsSmoke'))
            return self.id_maps['Ammunitions'].get(ability['SmokeAmmunitionId'])
        except (KeyError, ValueError):
            return None


def _cloud_params(row):
    if not row or row.get('GenerateSmoke') is not True:
        return None
    r, d, f = (row.get(key) for key in ('SmokeRadius', 'SmokeDuration', 'SmokeFadeDuration'))
    if not all(_num(v) and v >= 0 for v in (r, d, f)) or not (0 < r <= 1000 and 0 < d+2*f <= 3600):
        return None
    return r, d*1000, f*1000


def _ability(payload):
    raw, j = _uint32(payload, 0)
    size, z = _uint32(payload, j+1)
    if size != len(payload)-z+1:
        raise ValueError('Invalid AA envelope')
    fields = tuple(_fields(payload[z:]))
    return _signed(raw), (0 if (2, 0, 1) in fields else
                          sum((1, 0, 1) in tuple(_fields(v)) for f, w, v in fields if (f,w) == (1,2)))


def build_smoke_model(streams, tables, history, *, ground_at, cancelled=None):
    """Return the conditional stock model, or None for unsupported input."""
    try:
        return _build_smoke_model(streams, tables, history, ground_at, cancelled)
    except (ValueError, KeyError, InterruptedError):
        return None


def _build_smoke_model(streams, tables, history, ground_at, cancelled):
    """Build from the main session using stock row lists and lifetime_key lookup.

    Returns None on unavailable inputs/cancellation. Missing pose/impact for a
    recognized source yields an uncertain frame across its nominal lifetime
    (plus a conservative nominal shell window); unrecognized sources remain
    a global provenance limitation, not an exact no-smoke assertion.
    """
    if (history is None or not callable(ground_at) or not tables
            or any(k not in tables for k in ('Units','Options','Abilities','Ammunitions','UnitAbilities'))):
        return None
    if cancelled is not None and cancelled():
        return None
    stock = _Stock(tables)
    identities = build_replay_loadout_identities(streams, cancelled=cancelled)
    if identities is None:
        return None
    ammos = stock.id_maps['Ammunitions']
    full = max((p[1]+2*p[2] for row in ammos.values() if (p := _cloud_params(row))), default=0.)
    if not full:
        return None
    live, parent, carried, poses, frame_ids = {}, {}, set(), {}, {}
    clouds = []
    abilities = estimated_a = shots = estimated_s = unresolved = 0
    end = -1

    def pose(uid, t):
        entry = poses.get(uid)
        key = history.lifetime_key(uid, t)
        if (key is None or key != (uid, live.get(uid)) or uid in carried or parent.get(uid) != 0
                or entry is None or not 0 <= t-entry[0] <= 3500):
            return None
        return entry[1]

    def add(t, params, center, extra=0):
        radius, hold, fade = params if params is not None else (0., full, 0.)
        clouds.append(_Cloud(t, hold+extra, fade, center, radius))

    for t, _, packet in iter_session_messages(streams.session):
        if cancelled is not None and cancelled():
            return None
        end = t
        for code, kind, data in iter_native_packets(packet):
            if code in (0xcb, 0xd2):
                creations = decode_creation_batch(bytes(data)) if code == 0xcb else (decode_single_creation(bytes(data)),)
                for item in creations:
                    uid = item.net_id
                    live[uid], parent[uid] = t, item.parent_id
                    poses.pop(uid, None)
                    frame_ids.pop(uid, None)
                    carried.discard(uid)
                    if item.type_name == 'Unit' and creation_container(item.custom_data)[1] is not None:
                        carried.add(uid)
            elif code == 0xd6:
                frame = decode_transform_frame(data)
                for delta in frame.deltas:
                    uid = delta.net_id
                    if uid not in live or frame.frame_id <= frame_ids.get(uid, -1):
                        continue
                    if delta.parent_id is None and all(value is None for value in delta.position):
                        continue
                    frame_ids[uid] = frame.frame_id
                    if delta.parent_id is not None:
                        if parent.get(uid) != delta.parent_id:
                            poses.pop(uid, None)
                        parent[uid] = delta.parent_id
                    if uid not in live or uid in carried:
                        continue
                    if _xyz(delta.position) and parent.get(uid) == 0:
                        poses[uid] = t, delta.position
                    elif any(value is not None for value in delta.position):
                        prior = poses.get(uid)
                        if prior is not None and parent.get(uid) == 0:
                            merged = tuple(old if value is None else value
                                           for old, value in zip(prior[1], delta.position))
                            if _xyz(merged):
                                poses[uid] = t, merged
                                continue
                        poses.pop(uid, None)
            elif (code, kind) in ((2, 0x32), (2, 0x33)):
                move = decode_transport_message(data, load=kind == 0x32)
                for uid in move.passengers:
                    poses.pop(uid, None)
                    (carried.add if move.load else carried.discard)(uid)
            elif (code, kind) == (2, 0xaa):
                uid, count = _ability(data)
                if not count:
                    continue
                params = _cloud_params(stock.smoke_ammo(identities.get((uid,live.get(uid)))))
                center = pose(uid,t) if params else None
                abilities += count
                estimated_a += count if center is not None else 0
                unresolved += count if center is None else 0
                for _ in range(count):
                    add(t, params, center)
            elif (code, kind) == (2, 0x64):
                shot = decode_firing_record(data)
                if shot is None:
                    continue
                row = ammos.get(shot.ammunition_id)
                if not row or row.get('GenerateSmoke') is not True:
                    continue
                shots += 1
                params = _cloud_params(row)
                start, aim = pose(shot.source_net_id,t), shot.ground_aim
                speed = row.get('MuzzleVelocity')
                if params and start is not None and aim is not None and _num(speed) and speed > 0:
                    y = ground_at(aim[0], aim[2])
                    if _num(y):
                        center = aim[0], y, aim[2]
                        flight = 1000 * dist(start, center) / speed
                        if isfinite(flight) and flight <= 60000:
                            add(t+round(flight), params, center)
                            estimated_s += 1
                            continue
                unresolved += 1
                add(t, params, None, extra=60000)
            if len(clouds) > 20000:
                return None
    if end < 0:
        return None
    clouds.sort(key=lambda c: c.start)
    coverage = SmokeCoverage(abilities, estimated_a, shots, estimated_s, unresolved, end)
    return SmokeModel(coverage, tuple(c.start for c in clouds), tuple(clouds),
                      max((c.duration for c in clouds), default=0.))
