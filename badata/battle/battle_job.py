"""Inputs shared by battle reports and headless scan execution."""
from collections.abc import Mapping, Sized
from dataclasses import dataclass
from typing import Literal

from badata.battle.battle_distance import DistanceScanPlan
from badata.battle.battle_reversal import ReversalBracket
from badata.battle.battle_simulation import BattleUnit


@dataclass(frozen=True)
class BattleJob:
    units: tuple[BattleUnit, BattleUnit]
    alternate: tuple[BattleUnit, BattleUnit] | None
    settings: Mapping[str, float]
    trials: int
    seed: int
    morale: bool
    elevations: tuple[float, float]
    alternate_morale: bool | None = None
    analyze: bool = False
    changes: tuple[str, ...] = ()
    plan: DistanceScanPlan | None = None
    scan_mode: Literal['either', 'mutual', 'custom'] = 'custom'
    find_reversals: bool = True
    reversal_budget: int = 0
    reversal_tolerance: float = 5.0
    confirm_brackets: tuple[ReversalBracket, ...] = ()
    adaptive: bool = False
    equipment_comparison: tuple[int, int | float, int | float] | None = None  # Side, baseline cost, alternate cost.

    def total(self, scenarios: Sized) -> int:
        return len(scenarios) * self.trials * (2 if self.alternate is not None else 1)
