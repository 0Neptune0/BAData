"""Execute adaptive scans with the same trial seeds and limits as the coarse scan."""
from contextlib import ExitStack
from dataclasses import replace
from math import sqrt

from badata.battle import battle_batch
from badata.battle.battle_batch import ScanBatchSession, batch_worker_count, scenario_units, simulate_scenarios
from badata.battle.battle_distance import DEFAULT_POINT_CAP, DEFAULT_WORK_CAP, DistanceScanPoint, _sampled_intervals
from badata.battle.battle_job import BattleJob
from badata.battle.battle_reversal import find_reversal_brackets, next_reversal_round
from badata.battle.battle_simulation import prepare_stream_eligibility


def reversal_samples(plan, rows):
    return {point.distance: (point, row[0] if row else None,
                             row[1].alternate if row and row[1] else None)
            for point, row in zip(plan.points, rows, strict=True)}


def extra_point_limit(job: BattleJob) -> int:
    if not job.find_reversals:
        return 0
    count = len(job.plan.points)
    capacity = DEFAULT_POINT_CAP
    if not job.adaptive:
        per_point = job.trials * (2 if job.alternate is not None else 1)
        capacity = min(capacity, DEFAULT_WORK_CAP // per_point)
    return max(0, min(job.reversal_budget, capacity - count))


def run_scan(job: BattleJob, scenarios, cancelled, progress, *, refinement=None, stage=None):
    """Return the sorted result grid (None for unrun points).

    stage(name, start, total) reports each scheduled round in simulation calls.
    """
    if job.adaptive:
        return _adaptive_scan(job, scenarios, cancelled, progress, stage)
    with ExitStack() as stack:
        return _run_scan(job, scenarios, cancelled, progress, ScanBatchSession(stack), refinement)


def _run_scan(job, scenarios, cancelled, progress, session, refinement):
    plan = job.plan
    points = {point.distance: point for point in plan.points}
    scenes = {scene[0]: scene for scene in scenarios}
    rows = {}
    calls = 0
    paired = job.alternate is not None
    per_point = job.trials * (2 if paired else 1)
    budget = extra_point_limit(job)
    duration, *covers = scenarios[0][1:]

    def run(distances):
        nonlocal calls
        result = simulate_scenarios(job.units, job.alternate, tuple(scenes[d] for d in distances), job.settings,
                                    trials=job.trials, seed=job.seed, morale=job.morale, elevations=job.elevations,
                                    cancelled=cancelled, progress=lambda n: progress(calls + n),
                                    workers=batch_worker_count(job.trials, len(plan.points) + budget, paired, scan=True),
                                    auto_parallel=True, analyze=job.analyze, alternate_morale=job.alternate_morale,
                                    scan_session=session)
        rows.update(zip(distances, result))
        calls += sum(row[0].completed for row in result) * (2 if paired else 1)

    def snapshot():
        distances = sorted(points)
        grid = tuple(points[d] for d in distances)
        current = replace(plan, points=grid, intervals=tuple(_sampled_intervals(grid, job.scan_mode)),
                          work=len(grid) * per_point)
        return current, tuple(scenes[d] for d in distances), tuple(rows.get(d) for d in distances)

    base_probe = alt_probe = None
    run(plan.distances)
    while budget > 0 and not cancelled():
        current, _, grid_rows = snapshot()
        fresh = next_reversal_round(reversal_samples(current, grid_rows), trials=job.trials,
                                    tolerance=job.reversal_tolerance, point_budget=budget)
        if not fresh:
            break
        if base_probe is None:
            base_probe = prepare_stream_eligibility(*scenario_units(job.units, covers), job.settings,
                                                    morale=job.morale, elevations=job.elevations)
            if paired:
                alt_morale = job.morale if job.alternate_morale is None else job.alternate_morale
                alt_probe = prepare_stream_eligibility(*scenario_units(job.alternate, covers), job.settings,
                                                       morale=alt_morale, elevations=job.elevations)
        for distance in fresh:
            points[distance] = DistanceScanPoint(distance, base_probe.flags(distance),
                                                 alt_probe.flags(distance) if paired else None)
            scenes[distance] = (distance, duration, *covers)
        if refinement is not None:
            refinement(calls)
        run(fresh)
        budget -= len(fresh)
    final_plan, final_scenes, final_rows = snapshot()
    brackets = (find_reversal_brackets(reversal_samples(final_plan, final_rows), trials=job.trials)
                if job.find_reversals else ())
    return final_plan, final_scenes, final_rows, brackets


def _lead_signal(result):
    n = result.completed
    lead = (result.left_wins - result.right_wins) / n
    variance = max(0., (result.left_wins + result.right_wins) / n - lead * lead)
    # Ranking heuristic only; not a confidence interval or a confirmation test.
    return lead, 2 * sqrt(variance / n) + 1 / n


def _adaptive_scan(job, scenarios, cancelled, progress, stage):
    plan = job.plan
    points = {point.distance: point for point in plan.points}
    scenes = {scene[0]: scene for scene in scenarios}
    targets, rows = {}, {}
    paired = job.alternate is not None
    factor = 2 if paired else 1
    cap = job.trials
    initial = min(16, cap)
    levels = sorted({min(64, cap), cap} - {initial})
    remaining = plan.work // factor
    point_budget = extra_point_limit(job)

    def advance(batch, distances, target, name):
        nonlocal remaining
        requests = []
        previous_remaining = remaining
        for d in distances:
            if not remaining or cancelled():
                break
            previous = targets.get(d, 0)
            upper = min(target, previous + remaining)
            if upper > previous:
                targets[d] = upper
                remaining -= upper - previous
                requests.append(d)
        if requests and stage is not None:
            stage(name, (plan.work // factor - previous_remaining) * factor,
                  (previous_remaining - remaining) * factor)
        results = batch.advance([(scenes[d], targets[d]) for d in requests]) if requests else ()
        rows.update(zip(requests, results, strict=True))

    def samples(stable_only=False):
        grid = {}
        for d, point in points.items():
            row = rows.get(d)
            a, b = (None, None) if not row or row[0].completed != targets[d] else (
                row[0], row[1].alternate if row[1] else None)
            if stable_only:
                # Treat weak signs as ties for planning; do not skip an unrun point.
                a, b = (replace(r, left_wins=0, right_wins=0, undecided_reasons=(('unresolved', r.completed),))
                        if r and abs((signal := _lead_signal(r))[0]) <= signal[1] else r for r in (a, b))
            grid[d] = point, a, b
        return grid

    def priorities():
        grid = samples()
        keys = sorted(grid)
        scores = {}
        for index, d in enumerate(keys):
            point, *results = grid[d]
            neighbors = keys[max(0, index - 1):index] + keys[index + 1:index + 2]
            for lineup, result in enumerate(results):
                eligibility = (point.baseline, point.alternate)[lineup]
                if not result or not eligibility or not any(eligibility) or targets[d] >= cap:
                    continue
                lead, noise = _lead_signal(result)
                score = int(bool(result.left_wins + result.right_wins) and abs(lead) <= noise)
                for neighbor in neighbors:
                    other_point, *other = grid[neighbor]
                    other_eligibility = (other_point.baseline, other_point.alternate)[lineup]
                    if eligibility != other_eligibility:
                        score = max(score, 2)
                    if other[lineup]:
                        other_lead, other_noise = _lead_signal(other[lineup])
                        if lead * other_lead < 0 and (abs(lead) <= noise or abs(other_lead) <= other_noise):
                            score = max(score, 4)
                        elif abs(lead - other_lead) >= .2 and (noise >= .15 or other_noise >= .15):
                            score = max(score, 3)
                if score:
                    scores[d] = max(score, scores.get(d, 0))
        return sorted(scores, key=lambda d: (-scores[d], targets[d], d))

    def resample(batch):
        for target in levels:
            queue = [d for d in priorities() if targets[d] < target]
            if queue and remaining and not cancelled():
                advance(batch, queue, target, 'resample')

    duration, *covers = scenarios[0][1:]
    base_probe = alt_probe = None
    with battle_batch.IncrementalBattleBatch(
            job.units, job.alternate, job.settings, trials=cap, seed=job.seed, morale=job.morale,
            elevations=job.elevations, cancelled=cancelled, progress=progress,
            workers=battle_batch.adaptive_scan_worker_limit(), auto_parallel=True,
            analyze=job.analyze, alternate_morale=job.alternate_morale) as batch:
        # Mark the full initial grid even if cancellation occurs before its first trial.
        if cancelled():
            targets.update(dict.fromkeys(points, initial))
        else:
            advance(batch, plan.distances, initial, 'survey')
            for d in points:
                targets.setdefault(d, initial)
        resample(batch)
        while point_budget > 0 and remaining >= initial and not cancelled():
            fresh = next_reversal_round(samples(stable_only=True), trials=None,
                                        tolerance=job.reversal_tolerance,
                                        point_budget=min(point_budget, remaining // initial))
            if not fresh:
                break
            if base_probe is None:
                base_probe = prepare_stream_eligibility(*scenario_units(job.units, covers), job.settings,
                                                        morale=job.morale, elevations=job.elevations)
                if paired:
                    alt_morale = job.morale if job.alternate_morale is None else job.alternate_morale
                    alt_probe = prepare_stream_eligibility(*scenario_units(job.alternate, covers), job.settings,
                                                           morale=alt_morale, elevations=job.elevations)
            for d in fresh:
                points[d] = DistanceScanPoint(d, base_probe.flags(d), alt_probe.flags(d) if paired else None)
                scenes[d] = (d, duration, *covers)
            advance(batch, fresh, initial, 'refine')
            for d in fresh:
                targets.setdefault(d, initial)
            point_budget -= len(fresh)
            resample(batch)
    distances = sorted(points)
    grid = tuple(points[d] for d in distances)
    plan = replace(plan, points=grid, intervals=tuple(_sampled_intervals(grid, job.scan_mode)),
                   trial_targets=tuple(targets[d] for d in distances))
    brackets = find_reversal_brackets(samples(), trials=None) if job.find_reversals else ()
    return plan, tuple(scenes[d] for d in distances), tuple(rows.get(d) for d in distances), brackets
