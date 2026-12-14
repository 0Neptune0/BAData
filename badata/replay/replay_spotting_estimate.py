"""Directed, per-frame approximation of the game's ordinary spotting scan.

Inputs describe a replay cursor, not recorded discovery events. No scan phase,
contact persistence, or category-specific override is synthesized here.
"""
from bisect import bisect_right
from dataclasses import dataclass
from itertools import chain, islice
from types import MappingProxyType
from math import dist, floor, isfinite


_BAND = {'ground': 0, 'low': 1, 'high': 2}
_CELL = 512.
_MAX_CELLS = 4096
_MAX_RETROSPECTIVE_PROBES = 16
_MAX_RETROSPECTIVE_PAIR_CHECKS = 100_000
_MAX_RETROSPECTIVE_UNIT_VISITS = 2_000_000
_MAX_TIMELINE_UNITS = 2048


@dataclass(frozen=True, slots=True)
class SpottingUnit:
    net_id: int
    position: tuple[float, float, float] | None
    side: str | int | None
    optics: tuple[float, float, float] | None
    stealth: float | None
    target_band: str | None = None
    exposure: float | None = None
    radar: tuple[float, float] | None = None
    # True only if the inputs represent the supported ordinary native branch.
    ordinary: bool | None = None
    life: int | None = None
    aircraft: str | None = None  # 'helicopter' or 'plane'; None for ground.
    radar_possible: tuple[float, float] | None = None
    building_id: int | None = None
    unit_type: int | None = None  # Catalog class, distinct from current airborne state.
    helicopter_optics: tuple[float | None, float | None] | None = None  # FA optics and radar-on multiplier.


def spotting_band(observer, target):
    """Select the directional, observer-dependent optics band."""
    if target.aircraft == 'helicopter':
        return 'low'
    if target.aircraft == 'plane':
        if target.target_band == 'high' or (observer.aircraft == 'plane' and observer.target_band == 'high'):
            return 'high'
        if target.target_band == 'low' and (observer.aircraft != 'plane' or observer.target_band == 'low'):
            return 'low'
        return None
    return target.target_band


def _number(value):
    return type(value) in (int, float) and isfinite(value)


def _position(value):
    return (isinstance(value, tuple) and len(value) == 3
            and all(_number(v) for v in value))


@dataclass(frozen=True, slots=True)
class SpottingPathCost:
    total_cost: float
    terrain_cost: float | None = None
    smoke_cost: float | None = None
    candidate_reason: str | None = None
    exposure_modeled: bool = False
    allow_modeled_feedback: bool = False


@dataclass(frozen=True, slots=True)
class SpottingEvidence:
    distance: float
    optics: float
    radar: float
    stealth: float
    exposure: float | None
    budget: float
    terrain_cost: float | None
    smoke_cost: float | None
    total_cost: float
    radar_conditional: bool = False
    candidate_reason: str | None = None
    allow_modeled_feedback: bool = False


class SpottingEstimate:
    """Frame-local spatial index; no cross-frame identity or pair cache."""
    __slots__ = ('_units', '_cells', '_sight', '_total_cost')

    def __init__(self, units, cells, sight, total_cost):
        self._units, self._cells, self._sight = units, cells, sight
        self._total_cost = total_cost

    def between(self, observer_id, target_id, *, evidence=None):
        """True/False for the modeled scan only; None for unsupported input."""
        observer = self._units.get(observer_id)
        target = self._units.get(target_id)
        if observer is None or target is None:
            return None
        if observer_id == target_id:
            return False
        if observer.side is None or target.side is None:
            return None
        if observer.side == target.side:
            return False  # Not an enemy discovery edge.
        band = _BAND.get(spotting_band(observer, target))
        if (observer.ordinary is not True or target.ordinary is not True or band is None
                or not _position(observer.position) or not _position(target.position)
                or not isinstance(observer.optics, tuple) or len(observer.optics) != 3
                or not _number(target.stealth) or target.stealth <= 0
                or not _number(target.exposure) or target.exposure <= 0):
            return None
        helicopter = observer.helicopter_optics if target.aircraft == 'helicopter' and band == 1 else None
        optics = observer.optics[band] if helicopter is None else helicopter[0]
        if not _number(optics) or optics < 0:
            return None
        radar_options = [(1., False)]
        if band:
            if not isinstance(observer.radar, tuple) or len(observer.radar) != 2:
                return None
            radar = observer.radar[band - 1]
            if not _number(radar) or radar <= 0:
                return None
            radar_options = [(radar, False)]
            possible = observer.radar_possible
            if helicopter is not None:
                possible = (helicopter[1], radar) if helicopter[1] is not None else None
            if possible is not None:
                if (not isinstance(possible, tuple) or len(possible) != 2
                        or not _number(possible[band - 1]) or possible[band - 1] < radar):
                    return None
                upper = possible[band - 1]
                if upper > radar:
                    radar_options.append((upper, True))
        radar_budgets = tuple((optics * radar * target.stealth * target.exposure, radar, conditional)
                              for radar, conditional in radar_options)
        if not radar_budgets or any(not isfinite(row[0]) or row[0] < 0 for row in radar_budgets):
            return None
        max_budget = max(row[0] for row in radar_budgets)
        length = dist(observer.position, target.position)
        if not isfinite(length):
            return None
        if length > max_budget:
            return False  # Extra path cost cannot make it shorter; do not scan path.
        cost = path = None
        if self._total_cost is not None:
            cost = self._total_cost(observer, target)
            if cost is False:
                return False
            path = cost if isinstance(cost, SpottingPathCost) else None
            cost = path.total_cost if path is not None else cost
            if not _number(cost) or cost < 0:
                return None
        else:
            if self._sight is None:
                return None
            cost = self._sight(observer, target)
            if cost is False:
                return False
            if not _number(cost) or cost < 0:
                return None
        outcomes, candidates = [], []
        total = cost if path is not None or self._total_cost is not None else length + cost
        for budget, radar, conditional in radar_budgets:
            if self._total_cost is None:
                state = total < budget
                if abs(total-budget) <= 1e-6 * max(1., budget):
                    state = None  # Preserve old approximate-sight equality boundary.
            else:
                state = total <= budget
            outcomes.append(state)
            candidates.append((budget, radar, conditional, state))
        conditional_needed = (len(outcomes) == 2 and outcomes[0] is not True
                              and outcomes[1] is True)
        if evidence is not None:
            for budget, radar, conditional, state in candidates:
                if ((not conditional and state is True and all(v is True for v in outcomes))
                        or (conditional and conditional_needed)):
                    evidence.append(SpottingEvidence(length, optics, radar, target.stealth,
                                                      None if path and path.candidate_reason == 'fa_catalog_only'
                                                      and not path.exposure_modeled else target.exposure,
                                                     budget, path.terrain_cost if path else None,
                                                     path.smoke_cost if path else None, total, conditional,
                                                      path.candidate_reason if path else None,
                                                       bool(path and path.allow_modeled_feedback and not conditional)))
        if path is not None and path.candidate_reason:
            return None  # Partial inputs never establish a contact state.
        if len(outcomes) == 1:
            return outcomes[0]
        # A conditional row represents uncertainty about radar activation only;
        # it is never a positive state and never enters positive-run feedback.
        if outcomes[0] is outcomes[1]:
            return outcomes[0]
        return None

    def contacts(self, net_id, *, radius, incoming=False):
        """Query nearby directed candidates, including unknown states.

        The radius is a world-XZ candidate window, not a sensor rule. Units
        with no eye point cannot be enumerated spatially; direct queries still
        return unknown for them. Large queries scan only the single frame.
        """
        unit = self._units.get(net_id)
        if unit is None or not _position(unit.position) or not _number(radius) or radius < 0:
            return ()
        x, _, z = unit.position
        ends = (x-radius, x+radius, z-radius, z+radius)
        if all(isfinite(v) for v in ends):
            a, b, c, d = (floor(v / _CELL) for v in ends)
        else:
            a, b, c, d = 0, _MAX_CELLS, 0, _MAX_CELLS
        if (b-a+1)*(d-c+1) > min(_MAX_CELLS, len(self._cells)):
            candidates = self._units.values()
        else:
            candidates = (other for i in range(a,b+1) for j in range(c,d+1)
                          for other in self._cells.get((i,j), ()))
        result = []
        for other in candidates:
            if (other.net_id == net_id or not _position(other.position)
                    or (unit.side is not None and unit.side == other.side)
                    or dist((x,z), (other.position[0], other.position[2])) > radius):
                continue
            state = self.between(other.net_id, net_id) if incoming else self.between(net_id, other.net_id)
            result.append((other.net_id, state))
        return tuple(sorted(result))


def build_spotting_estimate(units, *, sight=None, total_cost=None, cancelled=None):
    """Build an O(n) frame index. Duplicate network IDs are ambiguous and omitted.

    ``sight(observer, target)`` returns additional nonnegative path cost in
    world metres, False for hard blockage, or None when any relevant part
    of that directional path is unavailable. True is not a valid cost.
    ``total_cost`` instead includes direct distance and passes exact equality.
    """
    if sight is not None and total_cost is not None:
        raise ValueError('Cannot mix additional and total spotting cost')
    by_id, ambiguous, cells = {}, set(), {}
    for unit in units:
        if cancelled is not None and cancelled():
            return None
        net_id = unit.net_id
        if type(net_id) is not int:
            continue
        if net_id in by_id:
            ambiguous.add(net_id)
        else:
            by_id[net_id] = unit
    for net_id in ambiguous:
        del by_id[net_id]
    for unit in by_id.values():
        if cancelled is not None and cancelled():
            return None
        if _position(unit.position):
            x, _, z = unit.position
            cells.setdefault((floor(x / _CELL), floor(z / _CELL)), []).append(unit)
    return SpottingEstimate(by_id, {key: tuple(value) for key, value in cells.items()}, sight, total_cost)


@dataclass(frozen=True, slots=True)
class SpottingTimeline:
    _times: tuple
    _frames: tuple
    _max_gap_ms: int
    _supported: tuple = ()
    _garrisoned: tuple = ()

    def supports_origin_at(self, time_ms, net_id, life, building_id):
        index = self._sample_index_at(time_ms)
        if index is None or (self._supported and (net_id, life) not in self._supported[index]):
            return False
        sampled_building = self._garrisoned[index].get(net_id) if self._garrisoned else None
        return sampled_building == building_id

    def supports_at(self, time_ms, net_id, life):
        index = self._sample_index_at(time_ms)
        return index is not None and (not self._supported or (net_id, life) in self._supported[index])

    def _sample_index_at(self, time_ms):
        if not _number(time_ms) or not self._times or time_ms > self._times[-1]:
            return None
        index = bisect_right(self._times, time_ms) - 1
        if index < 0 or time_ms - self._times[index] > self._max_gap_ms:
            return None
        return index

    def sample_time_at(self, time_ms) -> int | None:
        """Return the actual sample time used by the contact query, if covered."""
        index = self._sample_index_at(time_ms)
        return self._times[index] if index is not None else None

    def contacts_at(self, time_ms, net_id, *, incoming=False, active_lives=None, evidence=None,
                    include_conditional=False):
        """Return (other_id,state,run start); optional conditional radar rows have state None and a start."""
        index = self._sample_index_at(time_ms)
        if index is None:
            return ()
        rows = self._frames[index][bool(incoming)].get(net_id, ())
        if active_lives is not None:
            rows = tuple(row for row in rows if net_id in active_lives and row[0] in active_lives
                         and (active_lives[net_id] is None or active_lives[net_id] == row[3])
                         and (active_lives[row[0]] is None or active_lives[row[0]] == row[4]))
        rows = tuple(row for row in rows if row[1] is True or
                     (include_conditional and row[1] is None and row[2] is not None))
        if evidence is not None:
            evidence.update((row[0], row[5]) for row in rows if len(row) > 5)
        return tuple(row[:3] for row in rows)


def _probe_matches(frame, observer, target, radius_sq, status):
    prior_observer = frame._units.get(observer.net_id)
    prior_target = frame._units.get(target.net_id)
    for prior, current in ((prior_observer, observer), (prior_target, target)):
        if (prior is None or type(prior.life) is not int or prior.life != current.life
                or prior.building_id != current.building_id or prior.side != current.side
                or prior.aircraft != current.aircraft or not _position(prior.position)):
            return False
    if spotting_band(prior_observer, prior_target) != spotting_band(observer, target):
        return False
    ox, _, oz = prior_observer.position
    tx, _, tz = prior_target.position
    dx, dz = tx - ox, tz - oz
    if dx*dx + dz*dz > radius_sq:
        return False
    evidence = []
    state = frame.between(observer.net_id, target.net_id, evidence=evidence)
    return state is True if status is None else (
        state is None and bool(evidence)
        and (evidence[-1].radar_conditional, evidence[-1].candidate_reason) == status)


def build_spotting_timeline(frames, *, sight=None, total_cost_at=None, commit_contacts=None,
                            radius=3500., air_radius=None, max_gap_ms=750, cancelled=None, diagnostics=None):
    """Preload directed candidates in bounded sample windows, never on query.

    Preserve completed samples on budget exhaustion; never publish a partial frame.
    Missing life tokens block run stitching. Frames can include a third item,
    a chronological sequence of (ms, units, total_cost) probes strictly within
    the previous primary interval. Probes refine new run starts only; they are
    never published as samples or fed back via commit_contacts.
    """
    if not _number(radius) or not 0 < radius <= 5000 or type(max_gap_ms) is not int or max_gap_ms <= 0:
        return None
    if air_radius is not None and (not _number(air_radius) or not radius <= air_radius <= 12000):
        return None
    if sight is not None and total_cost_at is not None:
        raise ValueError('Cannot mix additional and total spotting cost')
    stats = diagnostics if diagnostics is not None else {}
    stats.update(samples=0, candidates=0, positives=0, unknown_pairs=0, timeline_status='incomplete')
    times, samples, supported, garrisoned = [], [], [], []

    def finish(reason=None):
        if cancelled is not None and cancelled():
            return None
        if reason is not None:
            stats.update(timeline_status='partial_budget' if times else 'budget_exhausted',
                         budget_reason=reason, budget_end_ms=times[-1] if times else None)
        else:
            stats['timeline_status'] = 'ready' if times else 'empty'
        return (SpottingTimeline(tuple(times), tuple(samples), max_gap_ms, tuple(supported), tuple(garrisoned))
                if times else None)

    active = {}
    active_conditional = {}
    work, remaining_rows = 4_000_000, 500_000
    cell_work = 12_000_000
    pair_visits = 30_000_000
    basis = []
    probe_pair_checks, probe_unit_visits = 0, 0
    for entry in frames:
        t, units = entry[:2]
        probes = entry[2] if len(entry) == 3 else ()
        if type(t) is not int or t < 0 or (times and t <= times[-1]):
            return None
        if cancelled is not None and cancelled():
            return None
        if len(times) >= 7500:
            return finish('sample_limit')
        cost = total_cost_at(t) if total_cost_at is not None else None
        frame = build_spotting_estimate(units, sight=sight, total_cost=cost, cancelled=cancelled)
        if frame is None:
            return None
        if len(frame._units) > _MAX_TIMELINE_UNITS:
            return finish('unit_limit')
        previous = times[-1] if times else t
        if t - previous > max_gap_ms:
            active.clear()
            active_conditional.clear()
            probes = ()
        probe_frames = {}

        def refine_start(observer, target, radius_sq, status):
            nonlocal probe_pair_checks, probe_unit_visits
            started = t
            for index in range(len(probes) - 1, max(-1, len(probes) - _MAX_RETROSPECTIVE_PROBES - 1), -1):
                if probe_pair_checks >= _MAX_RETROSPECTIVE_PAIR_CHECKS or (cancelled is not None and cancelled()):
                    break
                ms, probe_units, probe_cost = probes[index]
                if type(ms) is not int or not previous < ms < started:
                    break
                if index not in probe_frames:
                    limit = min(_MAX_TIMELINE_UNITS, _MAX_RETROSPECTIVE_UNIT_VISITS - probe_unit_visits)
                    if limit <= 0:
                        break
                    bounded_units = tuple(islice(probe_units, limit + 1))
                    probe_unit_visits += len(bounded_units)
                    probe_frames[index] = (
                        build_spotting_estimate(bounded_units, sight=sight if probe_cost is None else None,
                                                total_cost=probe_cost, cancelled=cancelled)
                        if len(bounded_units) <= limit else None)
                probe_frame = probe_frames[index]
                if probe_frame is None:
                    break
                probe_pair_checks += 1
                if not _probe_matches(probe_frame, observer, target, radius_sq, status):
                    break
                started = ms
            return started

        next_active, next_conditional, outgoing, incoming = {}, {}, {}, {}
        modeled_feedback = []
        radius_cells = int(radius // _CELL) + 1
        r2 = radius * radius
        air_cells = ({cell: air_units for cell, units in frame._cells.items()
                      if (air_units := tuple(unit for unit in units if unit.aircraft is not None))}
                     if air_radius is not None else {})
        air_r2 = air_radius * air_radius if air_cells else r2
        for observer in frame._units.values():
            if cancelled is not None and cancelled():
                return None
            if observer.ordinary is not True or observer.side is None or not _position(observer.position):
                continue
            ox, _, oz = observer.position
            cx, cz = floor(ox / _CELL), floor(oz / _CELL)
            nearby = ((i, j) for i in range(cx - radius_cells, cx + radius_cells + 1)
                      for j in range(cz - radius_cells, cz + radius_cells + 1))
            if air_cells and observer.aircraft is not None:
                groups = frame._cells.values()
            else:
                groups = (frame._cells.get(cell, ()) for cell in nearby)
                if air_cells:
                    # Scan only aircraft in distant populated cells. Nearby
                    # cells already include aircraft via the ordinary pass.
                    distant = (group for (i, j), group in air_cells.items()
                               if abs(i - cx) > radius_cells or abs(j - cz) > radius_cells)
                    groups = chain(groups, distant)
            for group in groups:
                cell_work -= 1
                if cell_work < 0:
                    return finish('cell_limit')
                for target in group:
                    pair_visits -= 1
                    if pair_visits < 0:
                        return finish('pair_visit_limit')
                    if (observer.net_id == target.net_id or target.ordinary is not True
                            or target.side is None or observer.side == target.side):
                        continue
                    tx, _, tz = target.position
                    dx, dz = tx - ox, tz - oz
                    airborne = observer.aircraft is not None or target.aircraft is not None
                    pair_radius_sq = air_r2 if airborne else r2
                    if dx*dx + dz*dz > pair_radius_sq:
                        continue
                    work -= 1
                    if cancelled is not None and cancelled():
                        return None
                    if work < 0:
                        return finish('comparison_limit')
                    stats['candidates'] += 1
                    state = frame.between(observer.net_id, target.net_id, evidence=basis)
                    if state is None:
                        stats['unknown_pairs'] += 1
                        # Partial rows stay unknown. Only explicit, unconditional model
                        # feedback may inform the next sample without changing that status.
                        if basis and (basis[-1].radar_conditional or basis[-1].candidate_reason):
                            comparison = basis.pop()
                            started = t
                            if type(observer.life) is int and type(target.life) is int:
                                status = (comparison.radar_conditional, comparison.candidate_reason)
                                key = (observer.net_id, observer.life, target.net_id, target.life,
                                       observer.building_id, target.building_id, status)
                                started = active_conditional.get(key)
                                if started is None:
                                    started = refine_start(observer, target, pair_radius_sq, status)
                                next_conditional[key] = started
                                if commit_contacts is not None and comparison.allow_modeled_feedback:
                                    modeled_feedback.append(((observer.net_id, observer.life), (target.net_id, target.life)))
                            remaining_rows -= 1
                            if remaining_rows < 0:
                                return finish('contact_row_limit')
                            outgoing.setdefault(observer.net_id, []).append(
                                (target.net_id, None, started, observer.life, target.life, comparison))
                            incoming.setdefault(target.net_id, []).append(
                                (observer.net_id, None, started, target.life, observer.life, comparison))
                        continue
                    if state is not True:
                        continue
                    stats['positives'] += 1
                    started = t
                    if type(observer.life) is int and type(target.life) is int:
                        key = (observer.net_id, observer.life, target.net_id, target.life,
                                       observer.building_id, target.building_id)
                        started = active.get(key)
                        if started is None:
                            started = refine_start(observer, target, pair_radius_sq, None)
                        next_active[key] = started
                    remaining_rows -= 1
                    if remaining_rows < 0:
                        return finish('contact_row_limit')
                    comparison = basis.pop()
                    outgoing.setdefault(observer.net_id, []).append(
                        (target.net_id, True, started, observer.life, target.life, comparison))
                    incoming.setdefault(target.net_id, []).append(
                        (observer.net_id, True, started, target.life, observer.life, comparison))
        if probes and cancelled is not None and cancelled():
            return None
        samples.append(tuple(MappingProxyType({uid: tuple(sorted(rows)) for uid, rows in table.items()})
                             for table in (outgoing, incoming)))
        supported.append(frozenset((unit.net_id, unit.life) for unit in frame._units.values()
                                   if unit.ordinary is True and unit.target_band is not None
                                   and (unit.aircraft is None or (_number(unit.exposure) and unit.exposure > 0))))
        garrisoned.append(MappingProxyType({unit.net_id: unit.building_id for unit in frame._units.values()
                                           if unit.building_id is not None}))
        times.append(t)
        active = next_active
        active_conditional = next_conditional
        stats['samples'] += 1
        if commit_contacts is not None:
            commit_contacts(chain((((observer, olife), (target, tlife))
                                   for observer, olife, target, tlife, _, _ in next_active), modeled_feedback))
    return finish()
