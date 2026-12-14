"""Broken Arrow ground morale; default BuffConfig 52552 (build 26627577)."""
from dataclasses import dataclass

from badata.battle.battle_rules import BattleRules, VANILLA_RULES


@dataclass(frozen=True)
class MoraleModifiers:
    accuracy: float = 1.0
    aim: float = 1.0
    burst_gap: float = 1.0
    reload: float = 1.0
    dispersion: float = 1.0


_CALM = MoraleModifiers()
_VEHICLE = (_CALM, MoraleModifiers(.85, 1.5, 1, 1.25, 1.15), MoraleModifiers(.5, 1, 1, 1.5, 1.52))
_INFANTRY = (_CALM, MoraleModifiers(.85, 1, 1.25, 1.25, 1.15), MoraleModifiers(.5, 3, 1.5, 1.5, 1.52))


def level(stress, maximum, infantry):
    if maximum <= 0:
        return 0
    fraction = stress / maximum
    return 2 if fraction >= .8 else int(fraction >= (.4 if infantry else .5))


@dataclass
class MoraleState:
    maximum: float
    infantry: bool = False
    pressure: float = 0.0
    last_hit: float = 0.0
    time: float = 0.0
    rules: BattleRules = VANILLA_RULES

    def advance(self, now):
        # Anchor the native one-second recovery staircase to simulation time.
        if self.pressure:
            # Times arrive on a microsecond clock; avoid losing a tick to
            # binary subtraction at a fractional-second impact timestamp.
            first = round((self.time - self.last_hit) * 1_000_000) // 1_000_000 + 1
            last = round((now - self.last_hit) * 1_000_000) // 1_000_000
            if first <= last:
                # Approximate the global timer as one-second ticks since the last hit.
                recovery = (last - first + 1) * (first + last + 2) / 2
                self.pressure = max(0.0, self.pressure - recovery * self.rules.stress_recovery_multiplier)
        self.time = now

    def add(self, amount):
        if amount > 0 and self.maximum > 0:
            self.pressure = min(self.maximum, self.pressure + amount)
            self.last_hit = self.time

    @property
    def level(self):
        return level(self.pressure, self.maximum, self.infantry)

    @property
    def move_speed(self):
        """Configured speed multiplier, or None when no profile override applies.

        The duel has no movement; this is intentionally separate from weapon timing.
        """
        return (None, self.rules.shocked_move_speed, self.rules.panicked_move_speed)[self.level]

    @property
    def modifiers(self):
        return (_INFANTRY if self.infantry else _VEHICLE)[self.level]
