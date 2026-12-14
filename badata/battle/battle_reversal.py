"""Find sampled win-lead reversals in the fictional simulator's distance scans."""
from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from math import isfinite, log, sqrt
from random import Random


@dataclass(frozen=True)
class ReversalBracket:
    lineup: str
    lower: float
    upper: float
    lower_sign: int  # +1 when A leads, -1 when B leads
    upper_sign: int


@dataclass(frozen=True)
class ReversalConfirmation:
    bracket: ReversalBracket
    lower_interval: tuple[float, float] | None
    upper_interval: tuple[float, float] | None
    confirmed: bool


_LINEUPS = ('baseline', 'alternate')


def _check_trials(trials):
    if type(trials) is not int or trials < 1:
        raise ValueError('试验次数必须为正整数。')


def _lead(sample, lineup, trials):
    if sample is None:
        return None
    point, baseline, alternate = sample
    result, eligible = ((baseline, point.baseline) if lineup == 'baseline' else
                        (alternate, point.alternate))
    if (eligible and any(eligible) and result is not None and result.completed
            and (trials is None or result.completed == trials)):
        # Undecided trials contribute zero to A minus B, not a win for either side.
        return result.left_wins - result.right_wins
    return None


def _brackets(samples, distances, trials):
    for lineup in _LINEUPS:
        previous = None
        for distance in distances:
            lead = _lead(samples[distance], lineup, trials)
            if lead is None:
                previous = None
            elif lead:
                sign = 1 if lead > 0 else -1
                if previous is not None and previous[1] != sign:
                    yield ReversalBracket(lineup, previous[0], distance, previous[1], sign)
                # Use the last non-tie sample, even when it has the same sign.
                previous = distance, sign


def find_reversal_brackets(samples, *, trials):
    """Return observed opposite-sign brackets independently for each lineup.

    Samples map distances to ``(DistanceScanPoint, baseline, alternate)``;
    each result is a ``BatchResult`` or ``None``. Include every sampled or
    scheduled distance (use a missing result if needed), so gaps break runs.
    Completed ties can bridge endpoints; missing, incomplete, and neither-side
    eligible samples cannot. Brackets do not assert continuity or uniqueness.
    """
    if trials is not None:
        _check_trials(trials)
    return tuple(_brackets(samples, sorted(samples), trials))


def next_reversal_round(samples, *, trials, tolerance, point_budget):
    """Select fresh midpoints for one round, using only completed prior samples.

    Split the widest remaining sampled gaps within observed brackets first, with
    ties broken by distance. A tied midpoint does not block its neighboring gaps.
    Recalculate brackets after each round; no global monotonicity is assumed.
    Same-sign runs outside brackets are not searched for hidden reversals.
    """
    if trials is not None:
        _check_trials(trials)
    if not isfinite(tolerance) or tolerance <= 0:
        raise ValueError('反转距离容差必须为正的有限数值。')
    if type(point_budget) is not int or point_budget < 0:
        raise ValueError('细化点数预算必须为非负整数。')
    if point_budget == 0:
        return ()

    distances = sorted(samples)
    candidates = {}
    for bracket in _brackets(samples, distances, trials):
        start = bisect_left(distances, bracket.lower)
        stop = bisect_right(distances, bracket.upper)
        for index in range(start, stop - 1):
            lower, upper = distances[index:index + 2]
            width = upper - lower
            if width > tolerance:
                midpoint = lower + width / 2
                if lower < midpoint < upper:
                    candidates[midpoint] = width
    selected = sorted(candidates, key=lambda x: (-candidates[x], x))[:point_budget]
    return tuple(sorted(selected))


def _confirmation_tests(brackets):
    return {(bracket.lineup, distance) for bracket in brackets
            for distance in (bracket.lower, bracket.upper)}


def confirmation_distances(brackets):
    """Return unique endpoint distances to rerun on a separate set of trial seeds."""
    return tuple(sorted({distance for _, distance in _confirmation_tests(brackets)}))


def confirmation_seed(search_seed, *, search_trials, confirmation_trials):
    """Derive a reproducible master seed whose trial seeds are disjoint from search.

    Match ``battle_batch.simulate_scenarios``'s trial-seed generator. Merely
    choosing a different master seed does not exclude overlapping actual seeds.
    """
    _check_trials(search_trials)
    _check_trials(confirmation_trials)
    seed_space = range(1 << 31)
    if search_trials + confirmation_trials > len(seed_space):
        raise ValueError('确认与搜索的试验种子无法保持互异。')
    explored = set(Random(search_seed).sample(seed_space, search_trials))
    candidates = Random(f'battle-reversal-confirmation:{search_seed}')
    for _ in range(128):
        seed = candidates.randrange(len(seed_space))
        if seed != search_seed and explored.isdisjoint(Random(seed).sample(seed_space, confirmation_trials)):
            return seed
    raise ValueError('无法生成与搜索不重叠的确认试验种子。')


def _supports_sign(interval, sign):
    return interval is not None and (interval[0] > 0 if sign > 0 else interval[1] < 0)


def confirm_reversal_brackets(brackets, fresh_samples, *, trials, alpha=.05):
    """Check exploratory brackets without reusing exploratory trials.

    Each fresh trial contributes +1 for A, -1 for B, or 0 for undecided.
    Hoeffding bounds for this bounded variable and a union bound provide
    simultaneous coverage 1-alpha across the planned lineup/endpoints (including
    missing endpoints), without assuming independence *between* endpoints or
    lineups. Within each test, trials are modeled as independent draws. A
    bracket confirms only when both fresh intervals support its original signs.
    """
    _check_trials(trials)
    if not 0 < alpha < 1:
        raise ValueError('显著性水平必须介于 0 和 1 之间。')
    brackets = tuple(brackets)
    tests = _confirmation_tests(brackets)
    if not tests:
        return ()

    radius = sqrt(2 * (log(2 * len(tests)) - log(alpha)) / trials)
    intervals = {}
    for lineup, distance in tests:
        lead = _lead(fresh_samples.get(distance), lineup, trials)
        if lead is not None:
            estimate = lead / trials
            intervals[lineup, distance] = (max(-1., estimate - radius), min(1., estimate + radius))

    confirmations = []
    for bracket in brackets:
        lower = intervals.get((bracket.lineup, bracket.lower))
        upper = intervals.get((bracket.lineup, bracket.upper))
        confirmed = _supports_sign(lower, bracket.lower_sign) and _supports_sign(upper, bracket.upper_sign)
        confirmations.append(ReversalConfirmation(bracket, lower, upper, confirmed))
    return tuple(confirmations)
