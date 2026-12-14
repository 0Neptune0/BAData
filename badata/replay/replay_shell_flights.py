"""Display-only timing and endpoint hints for stock Broken Arrow replay events."""
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace
from math import hypot, isfinite

from badata.battle.trajectory_preview import DIRECT, PROFILE_TYPES

_MIN_DISPLAY_MS = 80
_MAX_DISPLAY_MS = 6000
_ARRIVAL_BLOCK = 32
_HP_WINDOW_MS = 125
_TERMINAL_NEAR_GAME_UNITS = 50


@dataclass(frozen=True, slots=True)
class ShellFlight:
    event_id: int
    time_ms: int
    arrival_ms: int
    trajectory_type: int
    start: tuple
    aim: tuple
    hp_hint: bool = False
    ammo_id: int | None = None


@dataclass(frozen=True, slots=True)
class ShellHpCandidate:
    time_ms: int
    delta: float | None  # Positive magnitude of the observed decrease, not attributed damage.


@dataclass(frozen=True, slots=True)
class ShellFlightDebug:
    event_id: int
    time_ms: int
    nominal_time_ms: int | None
    candidates: tuple[ShellHpCandidate, ...]
    estimate_time_ms: int | None
    reason: str
    candidate_count: int = 0


@dataclass(frozen=True, slots=True)
class ShellFlights:
    flights: tuple = ()
    starts: tuple = ()
    debug_rows: tuple[ShellFlightDebug, ...] = ()
    debug_times: tuple[int, ...] = ()
    _arrival_maxima: tuple[int, ...] = field(init=False, default=(), repr=False, compare=False)

    def __post_init__(self):
        # Never cache caller-mutable flight collections or custom records.
        if type(self.flights) is not tuple or not all(
                type(flight) is ShellFlight and type(flight.arrival_ms) is int for flight in self.flights):
            return
        maxima = tuple(max(flight.arrival_ms for flight in self.flights[i:i + _ARRIVAL_BLOCK])
                       for i in range(0, len(self.flights), _ARRIVAL_BLOCK))
        object.__setattr__(self, '_arrival_maxima', maxima)

    def debug_near(self, elapsed_ms, *, window_ms=500, limit=32):
        """Return nearest checks by final estimate time, or by firing when unavailable."""
        if not isfinite(elapsed_ms) or not isfinite(window_ms) or window_ms < 0 or limit <= 0:
            return ()
        window_ms, limit = min(window_ms, _MAX_DISPLAY_MS), min(limit, 64)
        times = self.debug_times
        lo = bisect_left(times, elapsed_ms - window_ms)
        hi = bisect_right(times, elapsed_ms + window_ms, lo)
        right = bisect_left(times, elapsed_ms, lo, hi)
        left = right - 1
        result = []
        while len(result) < limit and (left >= lo or right < hi):
            if left >= lo and (right >= hi or elapsed_ms - times[left] <= times[right] - elapsed_ms):
                result.append(self.debug_rows[left])
                left -= 1
            else:
                result.append(self.debug_rows[right])
                right += 1
        return tuple(result)

    def active_at(self, ms):
        lo = bisect_right(self.starts, ms - _MAX_DISPLAY_MS)
        hi = bisect_left(self.starts, ms)
        if (not self._arrival_maxima or hi - lo < _ARRIVAL_BLOCK
                or hi > len(self.flights) or type(ms) not in (int, float)):
            return tuple(flight for flight in self.flights[lo:hi] if ms < flight.arrival_ms)
        active = []
        for block in range(lo // _ARRIVAL_BLOCK, (hi - 1) // _ARRIVAL_BLOCK + 1):
            if self._arrival_maxima[block] <= ms:
                continue  # Every arrival in the block is at or before this query.
            start = max(lo, block * _ARRIVAL_BLOCK)
            stop = min(hi, (block + 1) * _ARRIVAL_BLOCK)
            active.extend(flight for flight in self.flights[start:stop] if ms < flight.arrival_ms)
        return tuple(active)


def _terrain_height(tiles, x, z):
    heights = []
    for tile in tiles:
        if tile.side < 2 or len(tile.elevations) != tile.side ** 2:
            continue
        ox, _, oz = tile.origin
        sx, sz = tile.spacing
        if not all(isfinite(s) and s > 0 for s in (sx, sz)):
            continue
        xx, zz = (x - ox) / sx, (z - oz) / sz
        if not (0 <= xx <= tile.side - 1 and 0 <= zz <= tile.side - 1):
            continue
        ix, iz = min(int(xx), tile.side - 2), min(int(zz), tile.side - 2)
        fx, fz = xx - ix, zz - iz
        a = iz * tile.side + ix
        four = [tile.elevations[j] for j in (a, a + 1, a + tile.side, a + tile.side + 1)]
        if all(isfinite(y) for y in four):
            h00, h10, h01, h11 = four
            heights.append((h00 * (1 - fx) + h10 * fx) * (1 - fz) + (h01 * (1 - fx) + h11 * fx) * fz)
    return heights[0] if heights and max(heights) - min(heights) < 0.1 else None


def build_shell_flights(firing_index, ammunition, terrain=(), *, cancelled=None):
    """Build a bounded UI timeline; this does not run the game hit adjudicator."""
    if firing_index is None:
        return ShellFlights()
    terrain = tuple(terrain)
    drops = defaultdict(list)
    for drop in firing_index.health_drops:
        drops[drop.net_id, drop.instance_id].append(drop)
    drop_times = {key: tuple(d.time_ms for d in rows) for key, rows in drops.items()}
    pending, uses, debug = [], Counter(), []
    unsupported = defaultdict(list)
    uncertain_times = []
    for blocker in firing_index.missile_blockers:
        key = blocker.target_net_id, blocker.target_instance_id
        if None in key:
            uncertain_times.append(blocker.time_ms)
        else:
            unsupported[key].append(blocker.time_ms)
    terminal_times = tuple(terminal.time_ms for terminal in firing_index.missile_terminals)
    for event in firing_index.firing_events:
        if cancelled is not None and cancelled():
            raise InterruptedError()
        key = event.target_net_id, event.target_instance_id
        if None in key:
            uncertain_times.append(event.time_ms)
        row = ammunition.get(event.ammunition_id, {})
        kind, speed = row.get('TrajectoryType'), row.get('MuzzleVelocity')
        if (kind != DIRECT and kind not in PROFILE_TYPES) or type(speed) not in (int, float) or not isfinite(speed) or speed <= 0:
            if None not in key:
                unsupported[key].append(event.time_ms)
            debug.append(ShellFlightDebug(event.event_id, event.time_ms, None, (), None, 'unavailable'))
            continue
        start, aim = event.start, event.aim
        if not all(isfinite(value) for value in (*start, *aim)):
            debug.append(ShellFlightDebug(event.event_id, event.time_ms, None, (), None, 'unavailable'))
            continue
        # Game UI timing only: scale by the recorded in-game spacing and stock speed.
        distance = hypot(*(b - a for a, b in zip(start, aim)))
        duration = min(_MAX_DISPLAY_MS, max(_MIN_DISPLAY_MS, 1000 * distance / speed))
        arrival = event.time_ms + round(duration)
        candidate = None
        candidates = ()
        count = 0
        reason = 'unavailable'
        if None not in key:
            target = firing_index.target_position_at(*key, arrival)
            times = drop_times.get(key, ())
            lo = bisect_right(times, event.time_ms)
            lo = bisect_left(times, arrival - _HP_WINDOW_MS, lo)
            hi = bisect_right(times, arrival + _HP_WINDOW_MS, lo)
            for i in range(lo, hi):
                uses[key, i] += 1
            count = hi - lo
            samples = []
            for i in range(lo, min(hi, lo + 16)):
                drop = drops[key][i]
                before, after = getattr(drop, 'before', None), getattr(drop, 'after', None)
                samples.append(ShellHpCandidate(drop.time_ms, before - after
                                                if before is not None and after is not None else None))
            candidates = tuple(samples)
            if target is not None:
                aim = target
                if (firing_index.coverage_end_ms is not None
                        and arrival + _HP_WINDOW_MS <= firing_index.coverage_end_ms):
                    if count == 1:
                        candidate = key, lo
                    reason = 'no_sample' if count == 0 else 'ambiguous'
        elif event.target_net_id is None:
            y = _terrain_height(terrain, aim[0], aim[2])
            if y is not None:
                aim = (aim[0], y, aim[2])
        pending.append((ShellFlight(event.event_id, event.time_ms, arrival, kind, start, aim,
                                    ammo_id=event.ammunition_id),
                        candidate, candidates, count, reason))
    flights = []
    uncertain_times.sort()
    for timestamps in unsupported.values():
        timestamps.sort()
    for flight, candidate, candidates, count, reason in pending:
        if cancelled is not None and cancelled():
            raise InterruptedError()
        nominal = flight.arrival_ms
        if candidate is not None and uses[candidate] == 1:
            reason = 'conflict'
            key, i = candidate
            drop = drops[key][i]
            other = unsupported.get(key, ())
            j = bisect_left(other, drop.time_ms - _MAX_DISPLAY_MS)
            k = bisect_left(uncertain_times, drop.time_ms - _HP_WINDOW_MS)
            clear = k == len(uncertain_times) or uncertain_times[k] > drop.time_ms
            if clear and (j == len(other) or other[j] > drop.time_ms) and drop.time_ms - flight.time_ms <= _MAX_DISPLAY_MS:
                refined = firing_index.target_position_at(*key, drop.time_ms)
                if refined is not None:
                    lo = bisect_left(terminal_times, drop.time_ms - _HP_WINDOW_MS)
                    hi = bisect_right(terminal_times, drop.time_ms + _HP_WINDOW_MS)
                    if not any(hypot(*(a - b for a, b in zip(terminal.position, refined)))
                               <= _TERMINAL_NEAR_GAME_UNITS for terminal in firing_index.missile_terminals[lo:hi]):
                        # Coincident health change is only a timing hint, never impact proof.
                        flight = replace(flight, arrival_ms=drop.time_ms, aim=refined, hp_hint=True)
                        reason = 'matched'
                else:
                    reason = 'unavailable'
        flights.append(flight)
        debug.append(ShellFlightDebug(flight.event_id, flight.time_ms, nominal, candidates,
                                      flight.arrival_ms, reason, count))
    def debug_time(row):
        return row.time_ms if row.estimate_time_ms is None else row.estimate_time_ms

    debug.sort(key=lambda row: (debug_time(row), row.event_id))
    return ShellFlights(tuple(flights), tuple(f.time_ms for f in flights),
                        tuple(debug), tuple(map(debug_time, debug)))
