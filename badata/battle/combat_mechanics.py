"""Combat estimates shared by the BAData views (not a live simulation)."""
import math
from dataclasses import dataclass

def missile_hit_chance(base_accuracy, flare_resistivity, *, ecm=1.0, decoy_effect=1.0,
                       active_decoys=0, stress=1.0, veterancy=1.0, critical=1.0):
    """Native helper output, as a fraction before the random-roll comparison."""
    decoy = (decoy_effect * (1.0 - flare_resistivity)) ** active_decoys if active_decoys else 1.0
    return base_accuracy * ecm * decoy * stress * veterancy * critical


def missile_accuracy_parameters(ammo):
    """The native seeker path reuses these two otherwise geometric fields."""
    seeker = ammo.get("Seeker") or 0
    if seeker <= 0 or seeker in (200, 300):
        return None
    base = ammo.get("DispersionHorizontalRadius")
    resistance = ammo.get("DispersionVerticalRadius")
    if base is None or resistance is None:
        return None
    return base, resistance


@dataclass(frozen=True)
class FiringCycle:
    magazine: int
    shot_gaps: int
    shot_interval: float
    burst_gaps: int
    burst_interval: float
    reload: float
    last_gate: float
    shots_per_burst: int

    def gap_after(self, shot_in_magazine):
        """Wait after a 1-based shot index, including the magazine boundary."""
        if shot_in_magazine == self.magazine:
            return max(self.reload, self.last_gate)
        return self.shot_interval if shot_in_magazine % self.shots_per_burst else self.burst_interval

    @property
    def firing(self):
        return self.shot_gaps * self.shot_interval + self.burst_gaps * self.burst_interval

    @property
    def sustained(self):
        return self.firing + max(self.reload, self.last_gate)


def burst_cooldown_bounds(weapon):
    fallback = weapon.get('CooldownTime', 0.0)
    return tuple(weapon.get('TimeBetweenBursts' + suffix, fallback) or 0.0
                 for suffix in ('Min', 'Max'))


def firing_cycle(weapon):
    """Return the estimated magazine timing, in seconds."""
    magazine = max(1, weapon.get("MagazineSize") or 1)
    shot = max(0.0, weapon.get("TimeBetweenShotsInBurst", weapon.get("TimeBetweenShots", 0.0)) or 0.0)

    def midpoint(field, fallback, default):
        low, high = (weapon.get(field + suffix, weapon.get(fallback, default)) for suffix in ("Min", "Max"))
        return ((low or 0.0) + (high or 0.0)) / 2

    # Use one representative integer burst size, not a fractional last-shot gate.
    shots_per_burst = max(1, math.floor(midpoint("ShotsPerBurst", "ShotsPerBurst", 1) + 0.5))
    burst = max(0.0, sum(burst_cooldown_bounds(weapon)) / 2)
    reload = max(0.0, midpoint("MagazineReloadTime", "ReloadTime", 0.0))
    bursts = math.ceil(magazine / shots_per_burst)
    # The shot timer and burst timer are alternative states, not additive gaps.
    last_gate = shot if magazine % shots_per_burst else burst
    # Reload and the last-shot gate run concurrently on an acquired target.
    return FiringCycle(magazine, magazine - bursts, shot, bursts - 1, burst, reload, last_gate, shots_per_burst)
