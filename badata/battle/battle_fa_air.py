"""Freedom Arrow air mechanics for BAData's fictional-game simulation.

The stun tiers, target gate and timing match the managed AirStun methods in
0.9.14 build 532 and 0.9.12. Missile chance/reroll arithmetic was read from
0.9.12's MissileHitChance. Native ECS timing, flare
dispersion/activation, and interceptor guidance are deliberately not modeled
here; the event loop supplies those inputs or approximates them explicitly.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from math import inf, isfinite

AIRCRAFT_TARGET = 16
PROJECTILE_TARGET = 128
SEAD_TARGET = 256
CRUISE_TARGET = 512
BALLISTIC_TARGET = 1024
FA_PROJECTILE_HP = 5.0
FA_FLARE_REROLL_CAP = 4
FA_FLARE_INITIAL_CAP = 100


def stun_points(nominal_damage: float, hp_lost: float) -> float:
    """Apply the native damage tier, scaling by actual loss / nominal damage."""
    if not (isfinite(nominal_damage) and isfinite(hp_lost)) or hp_lost <= 0:
        return 0.0
    for threshold, points in ((20, 240), (16, 265), (14, 190), (11, 160), (7, 80)):
        if nominal_damage >= threshold:
            return points * min(1.0, hp_lost / nominal_damage)
    return 0.0


@dataclass(slots=True)
class AirStunState:
    """Clocked air stun. Pass post-protection HP loss, once per eligible hit."""

    kind: str
    transport_plane: bool = False
    bar: float = field(init=False, default=0.0)
    until: float = field(init=False, default=0.0)
    _time: float = field(init=False, default=0.0, repr=False)

    @property
    def capacity(self) -> float:
        if self.kind == 'helicopter':
            return 100.0
        return 255.0 if self.kind == 'plane' and not self.transport_plane else 0.0

    @property
    def stunned(self) -> bool:
        return self._time < self.until

    def advance(self, now_seconds: float) -> bool:
        """Drain at 1 point/s on the duel clock; return current stun state."""
        if not isfinite(now_seconds) or now_seconds < self._time:
            raise ValueError('air stun time must be finite and nondecreasing')
        self.bar = max(0.0, self.bar - (now_seconds - self._time))
        self._time = now_seconds
        return self.stunned

    def register_hit(self, now_seconds: float, hp_lost: float, nominal_damage: float, *,
                     target_type: int = AIRCRAFT_TARGET) -> bool:
        """Account for an eligible real hit; return whether the victim is stunned.

        The native gate tests the ammo's AIRCRAFT bit, even for helicopters.
        An eligible hit bringing the bar to 70% renews the three-second timer;
        merely staying above 70% does not automatically renew it.
        """
        self.advance(now_seconds)
        capacity = self.capacity
        if capacity and target_type & AIRCRAFT_TARGET:
            gain = stun_points(nominal_damage, hp_lost)
            if gain > 0:
                self.bar = min(capacity, self.bar + gain)
                if self.bar >= 0.7 * capacity:
                    self.until = now_seconds + 3.0
        return self.stunned


def _clamp_probability(value: float) -> float:
    if not isfinite(value):
        raise ValueError('probability inputs must be finite')
    return min(1.0, max(0.0, value))


def flare_hit_chance(base_accuracy: float, flare_resistivity: float, *, ecm: float = 1.0,
                     flare_effect: float = 1.0, active_flares: int = 0, stress: float = 1.0,
                     seeker: int | None = None, flare_cap: int | None = None) -> float:
    """Return the flat FA chance for the new active-flare count.

    ECM is a hit multiplier: pass 0.7 for 30% ECM, not 0.3. Flare effect is
    the engine decoy multiplier (1 means no decoy effect before resistivity).
    Call only on the ordinary seeker-odds path. This function does not consume
    countermeasures, choose activation, or generate random numbers.
    """
    if type(active_flares) is not int or active_flares < 0:
        raise ValueError('active_flares must be a nonnegative integer')
    if flare_cap is not None:
        if type(flare_cap) is not int or flare_cap < 0:
            raise ValueError('flare cap must be a nonnegative integer')
        active_flares = min(active_flares, flare_cap)
    if not all(map(isfinite, (base_accuracy, flare_resistivity, ecm, flare_effect, stress))):
        raise ValueError('probability inputs must be finite')
    if seeker in (10, 50):
        stress = 1.0
    per_flare_penalty = 1.0 - (1.0 - flare_resistivity) * flare_effect
    multiplier = _clamp_probability(ecm - active_flares * per_flare_penalty)
    return _clamp_probability(base_accuracy * multiplier * stress)


@dataclass(slots=True)
class FlareRerolls:
    """One state per missile; first total chance then conditional rerolls.

    Call only for actual/approximated diversion events until the missile misses,
    not every frame. Multiplying the returned conditional chances yields the
    lowest flat chance seen, not the product of every successive flat chance.
    The caps limit active flares per roll, not the number of rolls.
    """

    cap: int = FA_FLARE_REROLL_CAP
    initial_cap: int = FA_FLARE_INITIAL_CAP
    minimum: float | None = field(init=False, default=None)

    def __post_init__(self):
        for cap in (self.cap, self.initial_cap):
            if type(cap) is not int or cap < 0:
                raise ValueError('flare cap must be a nonnegative integer')

    def chance(self, flat_chance: float) -> float:
        value = _clamp_probability(flat_chance)
        if self.minimum is None:
            self.minimum = value
            return value
        conditional = min(1.0, value / self.minimum) if self.minimum > 0 else 0.0
        self.minimum = min(self.minimum, value)
        return conditional

    def roll_chance(self, base_accuracy: float, flare_resistivity: float, *, ecm: float = 1.0,
                    flare_effect: float = 1.0, active_flares: int = 0, stress: float = 1.0,
                    seeker: int | None = None) -> float:
        flat = flare_hit_chance(base_accuracy, flare_resistivity, ecm=ecm, flare_effect=flare_effect,
                                active_flares=active_flares, stress=stress, seeker=seeker,
                                flare_cap=self.initial_cap if self.minimum is None else self.cap)
        return self.chance(flat)


@dataclass(slots=True)
class ProjectileHealth:
    """Health from MakeShellTargetable; separate from APS's binary removal."""

    remaining: float = FA_PROJECTILE_HP

    def __post_init__(self):
        if not isfinite(self.remaining) or self.remaining <= 0:
            raise ValueError('projectile HP must be positive and finite')

    @classmethod
    def for_ammo(cls, ammo: Mapping, hp: float = FA_PROJECTILE_HP) -> 'ProjectileHealth | None':
        return cls(hp) if ammo.get('CanBeTargeted') else None

    @property
    def destroyed(self) -> bool:
        return self.remaining <= 0

    def hit(self, damage: float) -> bool:
        """Apply a weapon-v-projectile hit; return true if now destroyed."""
        if not isfinite(damage) or damage < 0:
            raise ValueError('projectile damage must be finite and nonnegative')
        self.remaining = max(0.0, self.remaining - damage)
        return self.destroyed


def can_engage_projectile(ammo: Mapping, target_kind: int = PROJECTILE_TARGET) -> bool:
    """Check a weapon's declared mask against the known projectile class.

    A caller lacking evidence of a subtype can use the generic class; it does
    not infer SEAD/cruise/ballistic from trajectory type or invent compatibility.
    """
    if target_kind not in (PROJECTILE_TARGET, SEAD_TARGET, CRUISE_TARGET, BALLISTIC_TARGET):
        return False
    return bool((ammo.get('TargetType') or 0) & target_kind)


def plan_intercept(now: float, deadline: float, distance: float, speed: float, *,
                   minimum_range: float = 0.0, maximum_range: float = inf,
                   target_closing_speed: float = 0.0) -> float | None:
    """Estimate event time for direct constant-speed closing on a missile.

    Distances and speeds are in one consistent game-unit system. Supply shot
    release time as ``now`` and target impact time as ``deadline``. Resolve
    the returned event only if both projectiles still exist; an equal-time
    impact is not assumed to be interceptable. No firing, guidance, or APS
    behavior is inferred. Negative closing speed means the target recedes.
    """
    if not all(map(isfinite, (now, deadline, distance, speed, minimum_range, target_closing_speed))):
        return None
    if not (0 <= now < deadline and 0 <= minimum_range <= distance <= maximum_range and speed > 0):
        return None
    closure = speed + target_closing_speed
    if not isfinite(closure) or closure <= 0:
        return None
    flight_time = distance / closure
    arrival = now + flight_time
    return arrival if flight_time <= maximum_range / speed and arrival < deadline else None
