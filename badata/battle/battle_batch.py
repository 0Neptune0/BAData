"""Sample repeated runs of the BAData game simulator without retaining timelines."""
from collections import Counter, deque
from concurrent.futures import ProcessPoolExecutor, wait
from concurrent.futures.process import BrokenProcessPool
from contextlib import ExitStack, closing, contextmanager
from functools import partial
from itertools import chain, islice
from time import perf_counter
from multiprocessing import get_context
import os
from dataclasses import dataclass, replace
from math import sqrt
from random import Random

from badata.battle.battle_simulation import BattlePreparationCache, simulate_battle


_SEED_COUNT = 1 << 31
_CHUNK_SIZE = 16
_ADAPTIVE_HEAVY_CHUNK = 4
_ADAPTIVE_HEAVY_TRIAL_SECONDS = .03
_ADAPTIVE_WORKER_CAP = 12
_PROBE_TRIALS = 32
_SINGLE_BATCH_PROBE_WORKERS = 4
_AUTO_SECONDS_PER_WORKER = 1.5
_AUTO_WORKER_STEPS = ((40_000, 8), (20_000, 6), (8_000, 4), (2_000, 2))


@dataclass(frozen=True)
class BatchResult:
    left_wins: int
    right_wins: int
    undecided_reasons: tuple[tuple[str, int], ...]

    @property
    def undecided(self):
        return sum(count for _, count in self.undecided_reasons)

    @property
    def completed(self):
        return self.left_wins + self.right_wins + self.undecided

    def interval(self, wins):
        """Two-sided 95% Wilson interval for a win counted against all runs."""
        return _wilson_interval(wins, self.completed, 1.959963984540054)


def _wilson_interval(count, n, z):
    p = count / n
    scale = 1 + z * z / n
    center = (p + z * z / (2 * n)) / scale
    margin = z * sqrt((p * (1 - p) + z * z / (4 * n)) / n) / scale
    return max(0, center - margin), min(1, center + margin)


@dataclass(frozen=True)
class PairedResult:
    """Alternate batch and each side's numbers of gains and losses against baseline."""

    alternate: BatchResult
    _gains: tuple[int, int]
    _losses: tuple[int, int]

    def difference(self, side):
        """Alternate minus baseline win probability for side 0 (left) or 1 (right).

        All completed pairs are in the denominator, including undecided outcomes.
        """
        return (self._gains[side] - self._losses[side]) / self.alternate.completed

    def interval(self, side):
        """Bonferroni-Wilson approximate 95% CI for the paired win probability difference.

        Each discordant probability (gain or loss of a win) gets a two-sided
        97.5% score interval; subtract opposite endpoints to account for both
        uncertainties without assuming independence. Even with no observed
        discordances, unobserved gains and losses are possible.
        """
        n = self.alternate.completed
        z = 2.241402727604947  # 98.75th standard-normal percentile
        gain_low, gain_high = _wilson_interval(self._gains[side], n, z)
        loss_low, loss_high = _wilson_interval(self._losses[side], n, z)
        return gain_low - loss_high, gain_high - loss_low


# Indices for LineupAnalysis.by_outcome and both axes of ScenarioAnalysis.transitions.
OUTCOMES = (0, 1, None)


@dataclass(frozen=True)
class SideDiagnostics:
    """Totals for one side; APS intercepts are credited to the defender.

    Shots counts projectile launches (one round each), or debited rounds in
    the CQC model where no projectiles are launched. No-fire counts trials
    where this counter is zero. No-damage counts trials with no opponent HP
    loss. Divide a total by the cell's count (if nonzero) for a mean or rate.
    """

    shots: int
    aps_remaining: int
    aps_intercepts: int
    intercepted_any: int
    no_fire: int
    no_damage: int
    remaining_hp: float


@dataclass(frozen=True)
class OutcomeDiagnostics:
    count: int
    sides: tuple[SideDiagnostics, SideDiagnostics]
    ending_reasons: tuple[tuple[str, int], ...]
    representative_seed: int | None  # First committed trial in this stratum.


@dataclass(frozen=True)
class LineupAnalysis:
    overall: OutcomeDiagnostics
    by_outcome: tuple[OutcomeDiagnostics, ...]


@dataclass(frozen=True)
class TransitionDiagnostics:
    count: int
    change: tuple[SideDiagnostics, SideDiagnostics]  # Sum of alternate minus baseline.
    intercepts_decreased: tuple[int, int]  # Pairs with fewer alternate intercepts, by defender.
    ending_reason_changes: tuple[tuple[str, str, int], ...]
    representative_seed: int | None  # Same seed replays both lineups.


@dataclass(frozen=True)
class ScenarioAnalysis:
    lineups: tuple[LineupAnalysis, ...]
    transitions: tuple[tuple[TransitionDiagnostics, ...], ...] | None


class _DiagnosticCell:
    def __init__(self):
        self.count = 0
        self.sides = [[0] * 7 for _ in range(2)]
        self.intercepts_decreased = [0, 0]
        self.reasons = Counter()
        self.seed = None

    def add(self, seed, sides, reason):
        self.count += 1
        if self.seed is None:
            self.seed = seed
        for totals, values in zip(self.sides, sides):
            for i, value in enumerate(values):
                totals[i] += value
        if reason is not None:
            self.reasons[reason] += 1

    def outcome(self):
        return OutcomeDiagnostics(self.count, tuple(SideDiagnostics(*s) for s in self.sides),
                                  tuple(sorted(self.reasons.items())), self.seed)

    def transition(self):
        return TransitionDiagnostics(self.count, tuple(SideDiagnostics(*s) for s in self.sides),
                                     tuple(self.intercepts_decreased),
                                     tuple((a, b, n) for (a, b), n in sorted(self.reasons.items())),
                                     self.seed)


class _ScenarioDiagnostics:
    def __init__(self, lineup_count):
        self.overall = [_DiagnosticCell() for _ in range(lineup_count)]
        self.strata = [tuple(_DiagnosticCell() for _ in OUTCOMES) for _ in range(lineup_count)]
        self.matrix = (tuple(tuple(_DiagnosticCell() for _ in OUTCOMES) for _ in OUTCOMES)
                       if lineup_count == 2 else None)

    def add(self, seed, outcomes):
        indices = []
        for lineup, (winner, reason, sides) in enumerate(outcomes):
            index = OUTCOMES.index(winner)
            indices.append(index)
            self.overall[lineup].add(seed, sides, reason)
            self.strata[lineup][index].add(seed, sides, reason)
        if self.matrix is not None:
            (_, old_reason, old_sides), (_, new_reason, new_sides) = outcomes
            change = tuple(tuple(after - before for before, after in zip(old, new))
                           for old, new in zip(old_sides, new_sides))
            reason_change = (old_reason, new_reason) if old_reason != new_reason else None
            cell = self.matrix[indices[0]][indices[1]]
            cell.add(seed, change, reason_change)
            for side, delta in enumerate(change):
                cell.intercepts_decreased[side] += delta[2] < 0

    def result(self):
        lineups = tuple(LineupAnalysis(total.outcome(), tuple(cell.outcome() for cell in strata))
                        for total, strata in zip(self.overall, self.strata))
        matrix = (None if self.matrix is None else
                  tuple(tuple(cell.transition() for cell in row) for row in self.matrix))
        return ScenarioAnalysis(lineups, matrix)


class _ScenarioTotals:
    """Accumulate committed trials in seed order, without retaining individual outcomes."""

    def __init__(self, lineup_count, analyze):
        self.completed = 0
        self.diagnostics = _ScenarioDiagnostics(lineup_count) if analyze else None
        self.wins = [[0, 0] for _ in range(lineup_count)]
        self.undecided = [Counter() for _ in range(lineup_count)]
        self.gains, self.losses = [0, 0], [0, 0]

    def add(self, seed, outcomes):
        if self.diagnostics is not None:
            self.diagnostics.add(seed, outcomes)
        for lineup, outcome in enumerate(outcomes):
            winner, reason = outcome[0], outcome[1]
            if winner is None:
                self.undecided[lineup][reason] += 1
            else:
                self.wins[lineup][winner] += 1
        if len(outcomes) == 2:
            before, after = outcomes[0][0], outcomes[1][0]
            if before != after:
                if after is not None:
                    self.gains[after] += 1
                if before is not None:
                    self.losses[before] += 1
        self.completed += 1

    def result(self):
        if not self.completed:
            return None
        batches = tuple(BatchResult(*wins, tuple(sorted(undecided.items())))
                        for wins, undecided in zip(self.wins, self.undecided))
        paired = (PairedResult(batches[1], tuple(self.gains), tuple(self.losses))
                  if len(batches) == 2 else None)
        result = batches[0], paired
        return result if self.diagnostics is None else (*result, self.diagnostics.result())


def simulate_batch(units, distance, duration, settings, *, trials, seed, morale, elevations,
                   cancelled, progress):
    rng = Random(seed)
    wins = [0, 0]
    undecided = Counter()
    path_cache = {}
    # Without replacement: do not rerun the same trial seed within a batch.
    for index, trial_seed in enumerate(rng.sample(range(_SEED_COUNT), trials), 1):
        if cancelled():
            break
        result = simulate_battle(*units, distance, duration, settings, seed=trial_seed,
                                 morale=morale, elevations=elevations, record_timeline=False,
                                 path_cache=path_cache)
        if result.winner is None:
            undecided[result.reason] += 1
        else:
            wins[result.winner] += 1
        if index == trials or index % max(1, trials // 100) == 0:
            progress(index)
    return BatchResult(*wins, tuple(sorted(undecided.items())))


def _trial_caches(lineups):
    return [(dict(), BattlePreparationCache()) for _ in lineups]


def _trial(config, seed, caches):
    lineups, distance, duration, settings, lineup_morale, elevations, analyze = config
    outcomes = []
    run = partial(simulate_battle, diagnostics='light') if analyze else simulate_battle
    for entrants, (path, preparation), morale in zip(lineups, caches, lineup_morale):
        result = run(*entrants, distance, duration, settings, seed=seed,
                     morale=morale, elevations=elevations, record_timeline=False, path_cache=path,
                     preparation_cache=preparation)
        if analyze:
            diag = result.diagnostics
            sides = tuple((shots, aps, intercepts, int(bool(intercepts)), int(not shots), int(not hp_loss), hp)
                          for shots, aps, intercepts, hp_loss, hp in zip(
                              result.shots, result.aps_remaining, diag.aps_intercepts, diag.opponent_hp_loss,
                              result.health))
            outcomes.append((result.winner, result.reason, sides))
        else:
            outcomes.append((result.winner, result.reason if result.winner is None else None))
    return outcomes


def _init_chunk_worker(stop):
    global _worker_stop, _worker_scenario, _worker_caches
    _worker_stop, _worker_scenario, _worker_caches = stop, None, ()


def _run_chunk(scenario, config, seeds):
    global _worker_scenario, _worker_caches, _worker_config
    if _worker_scenario != scenario:
        _worker_scenario = scenario
        _worker_caches = _trial_caches(config[0])
        # Path cache keys use ammo object identities; retain the same input objects.
        _worker_config = config
    rows = []
    for seed in seeds:
        if _worker_stop.is_set():
            break
        rows.append(_trial(_worker_config, seed, _worker_caches))
    return rows


def _scenario_trials(pool, workers, scenario, config, seeds, cancelled, caches=None):
    index = 0
    pending = deque()
    try:
        if pool is not None:
            chunks = (seeds[i:i + _CHUNK_SIZE] for i in range(0, len(seeds), _CHUNK_SIZE))

            def submit():
                chunk = next(chunks, None)
                if chunk is not None:
                    pending.append(pool.submit(_run_chunk, scenario, config, chunk))

            for _ in range(2 * workers):
                if cancelled():
                    return
                submit()
            while pending:
                if cancelled():
                    return
                if not wait((pending[0],), timeout=.025).done:
                    continue
                rows = pending[0].result()
                pending.popleft()
                if not cancelled():
                    submit()
                for row in rows:
                    if cancelled():
                        return
                    index += 1
                    yield row
            return
    except (BrokenProcessPool, OSError):
        # Resume at the first uncommitted seed if process creation/transport fails.
        pass
    finally:
        for future in pending:
            future.cancel()
    if caches is None:
        caches = _trial_caches(config[0])
    for seed in seeds[index:]:
        if cancelled():
            return
        yield _trial(config, seed, caches)


def _scan_trial_rows(pool, workers, configs, first_seeds, trial_seeds, cancelled):
    """Prefetch across adjacent points, yielding a single ordered seed stream."""
    def tasks():
        for pos, (scenario, config) in enumerate(configs):
            seeds = trial_seeds if pos else first_seeds
            for index in range(0, len(seeds), _CHUNK_SIZE):
                yield scenario, config, seeds[index:index + _CHUNK_SIZE]

    yield from _task_trial_rows(pool, workers, tasks(), cancelled)


def _task_trial_rows(pool, workers, remaining, cancelled, serial_trial=None, pool_failed=None):
    """Commit chunks in task order and retry only the remaining prefix on pool failure."""
    pending = deque()
    try:
        while pool is not None and len(pending) < 2 * workers and not cancelled():
            task = next(remaining, None)
            if task is None:
                break
            pending.append((task, None))
            pending[-1] = (task, pool.submit(_run_chunk, *task))
        while pending and not cancelled():
            current, future = pending[0]
            if not wait((future,), timeout=.025).done:
                continue
            rows = future.result()
            if len(rows) != len(current[2]):
                # A prematurely stopped chunk cannot be followed by later rows.
                if pool_failed is not None:
                    pool_failed()
                break
            pending.popleft()
            task = next(remaining, None)
            # Submit only after the current rows have been handed off; if submit
            # fails, no completed chunk is lost from the committed prefix.
            for row in rows:
                if cancelled():
                    return
                yield row
            if task is not None and not cancelled():
                pending.append((task, None))
                pending[-1] = (task, pool.submit(_run_chunk, *task))
    except (BrokenProcessPool, OSError):
        if pool_failed is not None:
            pool_failed()
    finally:
        for _, future in pending:
            if future is not None:
                future.cancel()
    previous = None
    for scenario, config, seeds in chain((task for task, _ in pending), remaining):
        if cancelled():
            return
        if serial_trial is None and previous != scenario:
            previous, caches = scenario, _trial_caches(config[0])
        for seed in seeds:
            if cancelled():
                return
            yield (_trial(config, seed, caches) if serial_trial is None else serial_trial(scenario, seed))


@contextmanager
def _chunk_pool(workers):
    if workers <= 1:
        yield None
        return
    try:
        ctx = get_context('spawn')
        stop = ctx.Event()
        pool = ProcessPoolExecutor(max_workers=workers, mp_context=ctx,
                                   initializer=_init_chunk_worker, initargs=(stop,))
    except OSError:
        yield None
        return
    try:
        yield pool
    finally:
        stop.set()
        pool.shutdown(cancel_futures=True)


class ScanBatchSession:
    """Share a lazy subprocess pool across the successive rounds of one scan."""

    def __init__(self, stack):
        self.stack = stack
        self.pool = None
        self.workers = 1
        self.scenario = 0
        self.unavailable = False

    def start(self, workers):
        self.pool = self.stack.enter_context(_chunk_pool(workers))
        self.workers = workers
        self.unavailable = self.pool is None


class _ScanSeeds:
    """A common seed stream whose initial block is exactly the ordinary fixed batch."""

    def __init__(self, seed, trials):
        self.rng = Random(seed)
        self.seeds = self.rng.sample(range(_SEED_COUNT), trials)
        self.used = None

    def ensure(self, count):
        if count <= len(self.seeds):
            return
        if self.used is None:
            self.used = set(self.seeds)
        while len(self.seeds) < count:
            seed = self.rng.randrange(_SEED_COUNT)
            if seed not in self.used:
                self.used.add(seed)
                self.seeds.append(seed)


class _DistanceBatch:
    def __init__(self, batch, scenario, key, config):
        self._batch = batch
        self._scenario = scenario
        self._key = key
        self._config = config
        self._totals = _ScenarioTotals(len(config[0]), config[-1])

    @property
    def completed(self):
        return self._totals.completed

    def advance_to(self, trials):
        """Return the latest snapshot after advancing to an absolute trial target."""
        return self._batch.advance(((self._key, trials),))[0]


class IncrementalBattleBatch:
    """Accumulate scan trials using one seed stream and one optional worker pool.

    `trials` sets the exact fixed-batch seed prefix, not the maximum per-point
    target. New seeds beyond that prefix are deterministic and distinct from
    all earlier ones. Each point starts at seed zero in the common stream; a
    paired point uses the same seed for its two lineups. Enter the context once
    per scan, and call `advance` in each round to prefetch across points.
    Progress is measured in committed simulation calls across the entire scan.
    """

    def __init__(self, units, alternate_units, settings, *, trials, seed, morale, elevations,
                 cancelled, progress, workers=1, auto_parallel=False, analyze=False,
                 alternate_morale=None):
        self._lineups = (units,) if alternate_units is None else (units, alternate_units)
        self._lineup_morale = ((morale,) if alternate_units is None else
                               (morale, morale if alternate_morale is None else alternate_morale))
        self._covered_lineups = {(): self._lineups}
        self._settings, self._elevations, self._analyze = settings, elevations, analyze
        self._seeds = _ScanSeeds(seed, trials)
        self._cancelled, self._progress = cancelled, progress
        self._workers, self._auto_parallel = workers, auto_parallel
        self._chunk_size = _CHUNK_SIZE
        self._points = {}
        self._last_serial = None
        self._calls = self._reported = 0
        self._stack = ExitStack()
        self._session = ScanBatchSession(self._stack)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return self._stack.__exit__(*exc)

    def for_distance(self, distance, duration, *covers):
        """Get or create the accumulator for an exact scenario tuple."""
        key = (distance, duration, *covers)
        point = self._points.get(key)
        if point is None:
            if covers not in self._covered_lineups:
                self._covered_lineups[covers] = tuple(scenario_units(entrants, covers)
                                                      for entrants in self._lineups)
            config = (self._covered_lineups[covers], distance, duration, self._settings,
                      self._lineup_morale, self._elevations, self._analyze)
            point = self._points[key] = _DistanceBatch(self, len(self._points), key, config)
        return point

    def _serial_trial(self, point, seed):
        # Keep only one point's potentially large caches alive in the parent.
        if self._last_serial is not point:
            self._last_serial = point
            self._serial_caches = _trial_caches(point._config[0])
        return _trial(point._config, seed, self._serial_caches)

    def _disable_pool(self):
        self._session.pool = None
        self._session.unavailable = True

    def _maybe_start_pool(self, work, commit):
        session = self._session
        if self._workers <= 1 or session.pool is not None or session.unavailable or self._cancelled():
            return
        if not self._auto_parallel:
            session.start(self._workers)
            return
        if sum((target - start + _CHUNK_SIZE - 1) // _CHUNK_SIZE for _, start, target in work) < 2:
            return
        # Measure actual trials across several short points if necessary. Commit
        # them immediately, keeping timing and progress separate from workers.
        started = perf_counter()
        probed = 0
        for point, start, target in work:
            for index in range(start, min(target, start + _PROBE_TRIALS - probed)):
                if self._cancelled():
                    return
                seed = self._seeds.seeds[index]
                commit(point, start, target, seed, self._serial_trial(point, seed))
                probed += 1
            if probed == _PROBE_TRIALS:
                break
        elapsed = perf_counter() - started
        remaining = [target - point.completed for point, _, target in work]
        if not self._cancelled() and probed:
            seconds_per_trial = elapsed / probed
            heavy = seconds_per_trial >= _ADAPTIVE_HEAVY_TRIAL_SECONDS
            self._chunk_size = _ADAPTIVE_HEAVY_CHUNK if heavy else _CHUNK_SIZE
            estimate = seconds_per_trial * sum(remaining)
            chunks = sum((n + self._chunk_size - 1) // self._chunk_size for n in remaining)
            workers = min(self._workers, chunks, int(estimate / _AUTO_SECONDS_PER_WORKER))
            if workers >= 2:
                session.start(workers)

    def advance(self, targets):
        """Advance (scenario tuple, absolute trial count) targets in given order.

        Return an aligned tuple of immutable regular batch rows (None where no
        trials have committed). A target at or below the current count is a
        no-op, and cancellation leaves a resumable committed seed prefix.
        Repeating a scenario in one round is not supported.
        """
        points = []
        seen = set()
        work = []
        for scenario, target in targets:
            if not isinstance(target, int) or not 0 <= target <= _SEED_COUNT:
                raise ValueError('trial target must be an integer between 0 and 2**31')
            point = self.for_distance(*scenario)
            if point in seen:
                raise ValueError('duplicate scenario in an incremental round')
            seen.add(point)
            points.append(point)
            if point.completed < target:
                work.append((point, point.completed, target))
        if not work or self._cancelled():
            return tuple(point._totals.result() for point in points)
        self._seeds.ensure(max(target for _, _, target in work))

        def progress():
            if self._calls != self._reported:
                self._reported = self._calls
                self._progress(self._calls)

        def commit(point, start, target, seed, outcomes):
            point._totals.add(seed, outcomes)
            self._calls += len(outcomes)
            stride = (target - start + 99) // 100
            if point.completed == target or (point.completed - start) % stride == 0:
                progress()

        self._maybe_start_pool(work, commit)
        remaining = [(point, start, target, self._seeds.seeds[point.completed:target])
                     for point, start, target in work if point.completed < target]
        by_id = {point._scenario: point for point, _, _, _ in remaining}
        chunk = self._chunk_size
        tasks = ((point._scenario, point._config, seeds[i:i + chunk])
                 for point, _, _, seeds in remaining for i in range(0, len(seeds), chunk))
        session = self._session
        with closing(_task_trial_rows(session.pool, session.workers, tasks, self._cancelled,
                                      lambda key, seed: self._serial_trial(by_id[key], seed),
                                      self._disable_pool)) as rows:
            for point, start, target, seeds in remaining:
                for seed, outcomes in zip(seeds, rows):
                    commit(point, start, target, seed, outcomes)
                if point.completed < target:
                    break
        progress()
        return tuple(point._totals.result() for point in points)


def adaptive_scan_worker_limit():
    """CPU ceiling; actual pool size depends on committed trial timings."""
    return min(_ADAPTIVE_WORKER_CAP, getattr(os, 'process_cpu_count', os.cpu_count)() or 1)


def batch_worker_count(trials, scenarios, paired, *, scan=False):
    """Return the candidate pool size before timing the actual simulation."""
    calls = trials * scenarios * (2 if paired else 1)
    target = next((count for minimum, count in _AUTO_WORKER_STEPS if calls >= minimum), 1)
    cpu_count = getattr(os, 'process_cpu_count', os.cpu_count)() or 1
    if scan:
        chunks = scenarios * ((trials + _CHUNK_SIZE - 1) // _CHUNK_SIZE)
        return max(1, min(target, cpu_count, chunks))
    # Let a single expensive scenario reach the timing probe even below the
    # call-count thresholds. The probe still decides whether to spawn workers.
    if scenarios == 1:
        target = max(target, _SINGLE_BATCH_PROBE_WORKERS)
    # Ordinary batches run one scenario at a time.
    return max(1, min(target, cpu_count, trials // (2 * _CHUNK_SIZE)))


def scenario_units(units, covers):
    """Apply the same side-specific cover overrides used by scenario trials and replay."""
    if not covers:
        return units

    def with_cover(unit, cover):
        top = unit.top_armor
        return replace(unit, armor=replace(unit.armor, cover_reduction=cover),
                       top_armor=replace(top, cover_reduction=cover) if top is not None else None)

    return tuple(with_cover(unit, cover) for unit, cover in zip(units, covers, strict=True))


def simulate_scenarios(units, alternate_units, scenarios, settings, *, trials, seed, morale,
                       elevations, cancelled, progress, workers=1, auto_parallel=False,
                       analyze=False, alternate_morale=None, scan_session=None):
    """Return (baseline, paired or None) for each started scenario.

    Scenario tuples contain distance and duration, optionally followed by both
    sides' cover percentages. Cover overrides apply to both lineups.
    The same distinct trial seeds are reused across scenarios and for both
    lineups. Pass None as alternate_units for baseline-only runs. Cancellation
    is checked before each trial, never inside a pair. Progress reports
    cumulative simulation calls at completed trial boundaries, including the
    final count if a nonempty scenario is cut short. With multiple workers,
    a job-scoped pool is reused across scenarios. Results are committed in
    seed order; speculative work beyond the committed prefix is discarded.
    With auto_parallel, workers is a ceiling; real initial trials decide
    whether to start a pool and how many workers to use. If alternate_morale
    is supplied, it replaces morale for the alternate lineup only.
    With analyze=True, each returned row is (baseline, paired, analysis).
    Only committed trials contribute to the analysis and representative seeds.
    A scan_session reuses its pool across rounds, estimates startup against a
    round's total work and can prefetch seed chunks across adjacent distances.
    """
    if trials == 0:
        return []
    trial_seeds = Random(seed).sample(range(_SEED_COUNT), trials)
    lineups = (units,) if alternate_units is None else (units, alternate_units)
    lineup_morale = ((morale,) if alternate_units is None else
                     (morale, morale if alternate_morale is None else alternate_morale))
    stride = (trials + 99) // 100
    completed = reported = 0
    results = []
    active_workers = workers
    with ExitStack() as stack:
        offset = 0
        if scan_session is None:
            pool = None if auto_parallel else stack.enter_context(_chunk_pool(active_workers))
        else:
            pool, active_workers = scan_session.pool, scan_session.workers
            # Worker cache keys must not repeat when a refinement round starts.
            offset = scan_session.scenario
            scan_session.scenario += len(scenarios)
        def configs():
            for position, (distance, duration, *covers) in enumerate(scenarios):
                scenario_lineups = (tuple(scenario_units(entrants, covers) for entrants in lineups)
                                    if covers else lineups)
                yield offset + position, (scenario_lineups, distance, duration, settings,
                                          lineup_morale, elevations, analyze)

        ordered_rows = None
        for position, (scenario, config) in enumerate(configs()):
            scenario_lineups = config[0]
            totals = _ScenarioTotals(len(lineups), analyze)
            start = completed
            seeds = trial_seeds
            prefix = []
            caches = None
            if (auto_parallel and workers > 1 and pool is None
                    and (scan_session is None or not scan_session.unavailable)):
                # Time actual initial trials, not extra benchmark samples. Even thousands
                # of cached missile duels can cost less than starting Windows workers.
                started = perf_counter()
                caches = _trial_caches(scenario_lineups)
                prefix = list(_scenario_trials(None, 1, scenario, config, seeds[:_PROBE_TRIALS], cancelled, caches))
                elapsed = perf_counter() - started
                seeds = seeds[len(prefix):]
                if prefix and (len(prefix) == _PROBE_TRIALS or scan_session is not None) and not cancelled():
                    # Keep the 3s floor for two workers; larger pools need more
                    # estimated serial work in this scenario to amortize spawn.
                    remaining = len(seeds)
                    chunks_left = (remaining + _CHUNK_SIZE - 1) // _CHUNK_SIZE
                    if scan_session is not None:
                        later = len(scenarios) - position - 1
                        remaining += later * trials
                        chunks_left += later * ((trials + _CHUNK_SIZE - 1) // _CHUNK_SIZE)
                    estimate = elapsed * remaining / len(prefix)
                    active_workers = min(workers, chunks_left, int(estimate / _AUTO_SECONDS_PER_WORKER))
                    if active_workers >= 2:
                        if scan_session is None:
                            pool = stack.enter_context(_chunk_pool(active_workers))
                        else:
                            scan_session.start(active_workers)
                            pool = scan_session.pool
            if scan_session is not None and pool is not None:
                if ordered_rows is None:
                    ordered_rows = _scan_trial_rows(pool, active_workers, chain(((scenario, config),),
                                                    islice(configs(), position + 1, None)),
                                                    seeds, trial_seeds, cancelled)
                    stack.callback(ordered_rows.close)
                rows = islice(ordered_rows, len(seeds))
            else:
                rows = _scenario_trials(pool, active_workers, scenario, config, seeds, cancelled, caches)
            for index, outcomes in enumerate(chain(prefix, rows), 1):
                if scan_session is not None and cancelled():
                    break
                totals.add(trial_seeds[index - 1], outcomes)
                completed += len(lineups)
                if index == trials or index % stride == 0:
                    progress(completed)
                    reported = completed
            if completed > start:
                results.append(totals.result())
            if completed - start < trials * len(lineups):
                if completed != reported:
                    progress(completed)
                break
    return results
