"""Opt-in occupancy-based estimate; never a source for recorded ownership."""
from bisect import bisect_right
from dataclasses import dataclass

from badata.replay.replay_objective_assets import _PLANAR, objective_points
from badata.replay.replay_objectives import NEUTRAL_OWNER, _fields, _packets
from badata.replay.replay_reader import ReplayError
from badata.replay.replay_scene import ScenePlayback
from badata.replay.replay_unit_identity import creation_owner_id, creation_unit_id

_SAMPLE_MS = 500  # Approximate native population refresh; not its timer phase.
_CAP_MS = 15_000  # Audited Suwalki scenario; all ten stock zones.
_MAX_SAMPLES = 10_000
_SIDES = ('Alpha', 'Bravo')


@dataclass(frozen=True, slots=True)
class ObjectiveEstimate:
    progress: float | None
    team: int | None
    mixed: bool


@dataclass(frozen=True, slots=True)
class ObjectiveEstimateIndex:
    _start: int
    _end: int
    _ids: tuple[int, ...]
    _rows: tuple[tuple[ObjectiveEstimate, ...], ...]

    def estimates_at(self, time_ms):
        if not self._start <= time_ms <= self._end:
            return dict.fromkeys(self._ids)
        return dict(zip(self._ids, self._rows[int(time_ms - self._start) // _SAMPLE_MS]))


def objective_team_evidence(streams, player_sides, cancelled=None):
    """Corroborate actor-side mapping on actual capture messages only."""
    by_team = {}
    transitions = []
    for t, kind, payload in _packets(streams.session, snapshot=False, cancelled=cancelled):
        if kind != 3:
            continue
        fields = {f: v for f, _, v in _fields(payload)}
        pair = {f: v for f, _, v in _fields(fields[1])}
        zone, team = pair[1], pair.get(2, 0)
        capture = fields.get(2, 0) == 1
        transitions.append((t, zone, team if capture else NEUTRAL_OWNER))
        if capture and (side := player_sides.get(fields.get(3))) in _SIDES:
            by_team.setdefault(team, set()).add(side)
    # A side is not an exact per-unit team ID; only use it when the observed
    # actor evidence identifies a single UID for each of the two sides.
    confirmed = {team: next(iter(sides)) for team, sides in by_team.items() if len(sides) == 1}
    inverse = {side: team for team, side in confirmed.items()}
    if len(confirmed) != 2 or set(inverse) != set(_SIDES) or len(by_team) != 2:
        confirmed, inverse = {}, {}
    return confirmed, inverse, transitions


def _predicates(points):
    result = []
    for uid, _, x, z in points:
        kind, sx, sz, qy, qw = _PLANAR[uid]
        norm = qy*qy + qw*qw
        result.append((uid, x, z, kind, sx*.5, sz*.5,
                       (qw*qw-qy*qy)/norm, 2*qw*qy/norm))
    return tuple(result)


def _inside(x, z, bound):
    _, cx, cz, kind, hx, hz, c, s = bound
    dx, dz = x - cx, z - cz
    if kind == 1:
        return dx*dx + dz*dz < hx*hx
    return abs(c*dx-s*dz) <= hx and abs(s*dx+c*dz) <= hz


def _population(units, excluded, bounds, player_sides, categories, cache):
    sides = {zone: set() for zone, *_ in bounds}
    uncertain = set()
    for unit in units:
        if unit.net_id in excluded:
            continue
        data = unit.custom_data
        if data not in cache:
            try:
                cache[data] = (categories.get(creation_unit_id(data)), player_sides.get(creation_owner_id(data)))
            except ReplayError:
                cache[data] = (None, None)
        category, side = cache[data]
        if category in (5, 6):
            continue
        x, _, z = unit.position
        for bound in bounds:
            if _inside(x, z, bound):
                if category is None or side not in _SIDES:
                    uncertain.add(bound[0])
                else:
                    sides[bound[0]].add(side)
    return sides, uncertain


def build_objective_estimate(streams, scene, replay_id, owners, *, player_sides=None,
                             unit_categories=None, cancelled=None, team_evidence=None):
    """Preload a forward-only projected-ground proxy, then allow arbitrary seeks.

    Position snapshots, category, affiliation and known container links are not
    exhaustive native eligibility. Multiple sides and unsupported owner-side
    mappings suspend estimates, rather than assuming a native contest mode.
    """
    points = objective_points(scene, replay_id)
    if not points or owners is None or not player_sides or not unit_categories or not streams.snapshots:
        return None
    player_sides = dict(player_sides)
    bounds = _predicates(points)
    ids = tuple(p[0] for p in points)
    start = streams.snapshots[0][0].time_ms
    end = start
    if cancelled is not None and cancelled():
        return None
    try:
        if team_evidence is None:
            team_evidence = objective_team_evidence(streams, player_sides, cancelled)
        team_sides, side_teams, transitions = team_evidence
        event_times = tuple(t for t, _, _ in transitions)
        cursor = ScenePlayback(streams, start)
        state = {uid: (None, None, 0) for uid in ids}  # progress, claimant side, unknown decay/recovery exposure
        old_owners = owners.owners_at(start)
        event_index = bisect_right(event_times, start)
        cache = {}
        rows = []
        prev_sides, prev_uncertain = None, set()
        for t in range(start, start + _MAX_SAMPLES * _SAMPLE_MS, _SAMPLE_MS):
            if cancelled is not None and cancelled():
                return None
            units = cursor.advance(t)
            if cursor.stream_exhausted:
                break
            excluded = set(cursor.transport_links()) | set(cursor.building_occupants())
            observed, uncertain = _population(units, excluded, bounds, player_sides, unit_categories, cache)
            current = owners.owners_at(t)
            reset = set()
            while event_index < len(transitions) and transitions[event_index][0] <= t:
                _, uid, new_owner = transitions[event_index]
                if uid in state:
                    state[uid] = (0. if new_owner == NEUTRAL_OWNER else 1., None, 0)
                    reset.add(uid)
                event_index += 1
            row = []
            for uid in ids:
                owner = current[uid]
                owned = owner is not None and owner != NEUTRAL_OWNER
                owner_side = team_sides.get(owner)
                p, claimant, exposure = state[uid]
                past = prev_sides[uid] if prev_sides is not None else set()
                mixed = len(observed[uid]) > 1
                unreliable = (owner is None or (owned and owner_side is None)
                              or uid in uncertain or uid in prev_uncertain or mixed or len(past) > 1)
                if unreliable or (old_owners[uid] != owner and uid not in reset):
                    p, claimant, exposure = None, None, 0
                elif uid not in reset and prev_sides is not None:
                    chosen = next(iter(past), owner_side)
                    if p is None:
                        # From an unknown seed only converge where the direction
                        # is independent of an unrecorded claimant.
                        if not past:
                            exposure += _SAMPLE_MS
                            if exposure >= _CAP_MS * (2 if owned else 1):
                                p, claimant, exposure = (1. if owned else 0.), None, 0
                        else:
                            exposure = 0
                    else:
                        inc = (chosen is not None and (not owned or chosen == owner_side)
                               and (claimant is None or claimant == chosen))
                        if inc:
                            p = min(1., p + _SAMPLE_MS / _CAP_MS)
                            claimant = None if owned else chosen
                        else:
                            p = max(0., p - _SAMPLE_MS / _CAP_MS)
                            if p == 0.:
                                claimant = None
                state[uid] = p, claimant, exposure
                row.append(ObjectiveEstimate(p, side_teams.get(claimant), mixed))
            rows.append(tuple(row))
            end = t
            old_owners, prev_sides, prev_uncertain = current, observed, uncertain
        return ObjectiveEstimateIndex(start, end, ids, tuple(rows)) if rows else None
    except (ReplayError, ValueError, KeyError, TypeError):
        return None
