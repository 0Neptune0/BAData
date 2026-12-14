"""Freedom Arrow spotting caps and an optional fixed-duel approach stage.

FA 0.9.12's ``spotting-caps.json`` provides exact ground-optics tiers.
MelonLoader's Dec 11 session logs both capped ground checks and exempt air
checks; optics without a matching tier remain uncapped. The LOS tool's
``optics / stealth`` line is a preview, not a reconstruction of native fog.

This module does not see terrain, orders, acceleration, morale or live fog.
Approach is an explicit straight-line closure at constant speed, stopping at
first contact before the ordinary stationary duel. All caller distances and
speeds must share one scale; the loader never converts raw game distances.
"""

import hashlib
import json
import re
from dataclasses import dataclass
from math import isfinite
from pathlib import Path


SpottingCaps = tuple[tuple[float, float], ...]
_CAPS_KEY = 'UserData/FreedomArrow/spotting-caps.json'
_SHA256 = re.compile(r'[0-9a-fA-F]{64}')
_TIER = re.compile(r'(?:0|[1-9][0-9]*)(?:\.[0-9]+)?')
_MAX_BYTES = 64 * 1024


def _unique_object(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError(f'Duplicate JSON key: {key}')
        obj[key] = value
    return obj


def _nonnegative(value, name):
    try:
        if type(value) not in (int, float) or not isfinite(value) or value < 0:
            raise ValueError(f'{name} must be finite and nonnegative')
    except OverflowError as error:
        raise ValueError(f'{name} must be finite and nonnegative') from error
    return value


def load_spotting_caps(root: Path, hashes: dict) -> SpottingCaps:
    """Return immutable, sorted raw-unit caps from an already recognized mod.

    ``hashes`` is the payload manifest's SHA-256 map. Verification checks
    consistency with that manifest, not authenticity. A missing, changed or
    malformed file yields no caps, rather than a partial or guessed table.
    """
    digest = hashes.get(_CAPS_KEY) if isinstance(hashes, dict) else None
    if not isinstance(digest, str) or not _SHA256.fullmatch(digest):
        return ()
    try:
        path = Path(root) / 'spotting-caps.json'
        if path.is_symlink() or not path.is_file():
            return ()
        with path.open('rb') as stream:
            data = stream.read(_MAX_BYTES + 1)
        if len(data) > _MAX_BYTES or hashlib.sha256(data).hexdigest() != digest.lower():
            return ()
        payload = json.loads(data.decode('utf-8-sig'), object_pairs_hook=_unique_object)
        tiers = payload.get('OpticsGroundCaps') if isinstance(payload, dict) else None
        if not isinstance(tiers, dict):
            return ()
        caps = {}
        for key, value in tiers.items():
            if not _TIER.fullmatch(key):
                return ()
            tier = _nonnegative(float(key), 'optics tier')
            if tier in caps:
                return ()
            caps[tier] = float(_nonnegative(value, 'spotting cap'))
        return tuple(sorted(caps.items()))
    except (OSError, ValueError, RecursionError):
        return ()


def cap_spotting_distance(optics_ground, uncapped_distance, caps: SpottingCaps = (), *, target_airborne=False):
    """Clip a caller-provided spotting budget at the exact ground optics tier.

    The tier selector is the observer's ground optics, not the adjusted
    budget. A cap cannot extend sight. Air targets, including low helicopters,
    are exempt. No matching tier means no cap; do not interpolate.
    """
    _nonnegative(optics_ground, 'ground optics')
    _nonnegative(uncapped_distance, 'uncapped spotting distance')
    if not target_airborne:
        for tier, cap in caps:
            if tier == optics_ground:
                return min(uncapped_distance, cap)
    return uncapped_distance


def spotting_distance(optics, stealth, caps: SpottingCaps = (), *, target_airborne=False):
    """Approximate the FA LOS tool with its positive stealth *divisor*.

    Do not pass BAData raw ``CurrentStealth`` as this divisor: BAData's native
    open-line estimator treats that field as a multiplier. Use the cap helper
    directly if calculating the base budget from raw game fields.
    """
    _nonnegative(optics, 'optics')
    if _nonnegative(stealth, 'LOS stealth divisor') == 0:
        raise ValueError('LOS stealth divisor must be positive')
    return cap_spotting_distance(optics, optics / stealth, caps, target_airborne=target_airborne)


@dataclass(frozen=True, slots=True)
class ContactSide:
    """Horizontal spotting/fire limits, and explicit closure speed per second.

    ``firing_windows`` replaces the scalar range when supplied, including an
    empty tuple for no eligible shots. A scalar of zero denotes no firing
    range. A zero spotting range denotes no sight. Convert any slant range
    before constructing this input; use `(0, 0)` only for an intentional
    point-only window (not as a shortcut for the duel's special CQB rules).
    """

    spotting_range: float
    firing_range: float = 0.0
    approach_speed: float = 0.0
    firing_windows: tuple[tuple[float, float], ...] | None = None

    def __post_init__(self):
        _nonnegative(self.spotting_range, 'spotting range')
        _nonnegative(self.firing_range, 'firing range')
        _nonnegative(self.approach_speed, 'approach speed')
        if self.firing_windows is not None:
            normalized = []
            for minimum, maximum in self.firing_windows:
                _nonnegative(minimum, 'minimum firing range')
                _nonnegative(maximum, 'maximum firing range')
                if maximum < minimum:
                    raise ValueError('firing window maximum must not precede minimum')
                normalized.append((minimum, maximum))
            object.__setattr__(self, 'firing_windows', tuple(normalized))

    def _windows(self):
        if not self.spotting_range:
            return ()
        windows = self.firing_windows
        if windows is None:
            windows = ((0.0, self.firing_range),) if self.firing_range else ()
        return tuple((lo, min(hi, self.spotting_range)) for lo, hi in windows if lo <= self.spotting_range)


@dataclass(frozen=True, slots=True)
class ApproachResult:
    distance: float
    elapsed: float
    ready: tuple[bool, bool]

    @property
    def reachable(self) -> bool:
        """At least one side can spot and fire at the returned point."""
        return any(self.ready)


def approach_to_contact(distance, left: ContactSide, right: ContactSide, *, max_elapsed=None) -> ApproachResult:
    """Find the first point at which either side can both see and fire.

    At least one positive explicit speed is required to close the distance.
    Both positive speeds sum. Firing gates are inclusive. No contact possible
    ahead (or no motion) leaves the scene at its original range with zero time.
    If a reachable window lies beyond a supplied time budget, return the
    intervening position at the budget and report no contact. ``ready`` is not
    a persistent visibility lock; callers must retain/reapply per-side gates
    if they want the subsequent stationary duel to respect asymmetric sight.
    """
    _nonnegative(distance, 'starting distance')
    if max_elapsed is not None:
        _nonnegative(max_elapsed, 'approach time budget')
    windows = (left._windows(), right._windows())

    def result(at, elapsed):
        return ApproachResult(at, elapsed, tuple(any(lo <= at <= hi for lo, hi in side) for side in windows))

    initial = result(distance, 0.0)
    if initial.reachable:
        return initial
    closure_speed = _nonnegative(left.approach_speed + right.approach_speed, 'combined approach speed')
    if not closure_speed:
        return initial
    ahead = [min(hi, distance) for side in windows for lo, hi in side if lo <= distance]
    if not ahead:
        return initial
    contact = max(ahead)
    elapsed = (distance - contact) / closure_speed
    if max_elapsed is not None and elapsed > max_elapsed:
        # An approached point rounded to the threshold remains slightly out of
        # contact: elapsed time, not floating spatial rounding, is the gate.
        from math import nextafter
        return result(max(nextafter(contact, distance), distance - closure_speed * max_elapsed), max_elapsed)
    if not isfinite(elapsed):
        return initial
    return result(contact, elapsed)
