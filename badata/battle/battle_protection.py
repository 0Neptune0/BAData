"""Deterministic APS approximation for fixed-distance Broken Arrow duels.

The game scales the collision box for interceptable ammo while APS is ready
(HitDetectionSystem.GetUnitBox). The duel replaces the oriented 3D box with a
single radius and locates entry assuming uniform closure over the flight.
It checks readiness once on entry, without retrying a projectile already inside
if the cooldown ends later. No additional reaction delay, resupply, or separate
countermeasure effects are modeled.
"""
from dataclasses import dataclass, field
from math import inf, isfinite, nextafter

from badata.battle.battle_rules import BattleRules


def building_damage_taken(ammo, rules: BattleRules, soldiers: int, protection: float | None = None):
    """Damage fraction for a building's occupants, including IgnoreCover."""
    if protection is None:
        floor = 0.18 if rules.building_damage_floor is None else rules.building_damage_floor
        per_soldier = 0.02 if rules.building_damage_per_soldier is None else rules.building_damage_per_soldier
        exposed = min(1.0, max(0.0, floor + per_soldier * max(1, soldiers)))
    else:
        exposed = 1 - protection / 100
    ignore_cover = min(1.0, max(0.0, ammo.get('IgnoreCover') or 0.0))
    return exposed + (1 - exposed) * ignore_cover


@dataclass(frozen=True)
class ProtectionConfig:
    range_m: float
    charges: int
    cooldown_seconds: float


def configured_protection(dm, unit, options) -> ProtectionConfig | None:
    """Resolve one APS from the effective unit and selected ability slots."""
    effective = dm.get_effective_unit(unit, options)
    ability = next((a for a in dm.get_unit_abilities(effective, effective['__options'])
                    if a.get('IsAPS')), None)
    if ability is None:
        return None

    charges = ability.get('APSQuantity') or 0
    cooldown = ability.get('APSCooldown') or 0.0
    # Center-to-edge radius along the larger hull axis, independent of facing.
    hull_size = max(effective.get('Length') or 0.0, effective.get('Width') or 0.0)
    radius = 0.5 * hull_size * (ability.get('APSHitboxProportion') or 0.0)
    if charges <= 0 or not isfinite(radius) or radius <= 0 or not isfinite(cooldown) or cooldown < 0:
        return None
    return ProtectionConfig(radius, charges, cooldown)


@dataclass
class ProtectionState:
    """Per-duel state; process one attempt per projectile in chronological order."""

    config: ProtectionConfig | None
    remaining_charges: int = field(init=False)
    ready_at: float = field(init=False, default=0.0)

    def __post_init__(self):
        self.remaining_charges = self.config.charges if self.config is not None else 0

    def envelope_time(self, ammo, distance: float, flight_seconds: float) -> float | None:
        """Seconds after launch to queue an APS attempt, or None if ineligible.

        This is purely geometric: it does not check current cooldown or stock.
        Queue at launch but call intercept only when the event is reached, before
        impact at the same time. Distances are measured to the target center.
        """
        if self.config is None or not ammo.get('CanBeIntercepted'):
            return None
        if distance <= self.config.range_m:
            return 0.0
        return flight_seconds * ((distance - self.config.range_m) / distance)

    def intercept(self, ammo, now_seconds: float) -> bool:
        """Resolve a queued attempt; True removes that projectile from the duel.

        Stable event order breaks ties: positive cooldown lets only the first
        simultaneous projectile consume a charge. Zero cooldown is limited by
        charges alone. A failed attempt does not change readiness or stock.
        """
        if self.config is None or self.remaining_charges <= 0 or not ammo.get('CanBeIntercepted'):
            return False
        # Allow the adjacent floating-point representation of an exact tie.
        if now_seconds < nextafter(self.ready_at, -inf):
            return False
        self.remaining_charges -= 1
        self.ready_at = now_seconds + self.config.cooldown_seconds
        return True
