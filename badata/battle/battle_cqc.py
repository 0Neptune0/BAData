"""Close-quarters simulation rules for the Broken Arrow game data."""
from __future__ import annotations

from dataclasses import dataclass
from math import ceil, isfinite
from random import Random
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from badata.battle.battle_simulation import BattleMount

from badata.battle.armor_mechanics import ARMOR_SETTINGS, heat_damage_multiplier
from badata.battle.battle_morale import MoraleState


def cqc_settings(fields):
    """Require the selected game's profile; do not substitute unrelated defaults."""
    fields = fields or {}
    tick, chance = (fields.get(key) for key in ('CQCTick', 'CQCChance'))
    if (type(tick) not in (int, float) or not isfinite(tick) or tick <= 0
            or type(chance) not in (int, float) or not isfinite(chance) or chance < 0):
        return None
    return tick, chance


def cqc_rate(weapon, copies, burst_modifier=1.0, reload_modifier=1.0):
    """Shots/s from the game's WeaponHelper.RateOfFireSecond, not the normal shot scheduler."""
    magazine = weapon.get('MagazineSize') or 0
    if copies <= 0 or magazine <= 0:
        return 0.0
    single = weapon.get('TimeBetweenShotsInBurst') or 0.0

    def cycle(burst_suffix, delay_suffix):
        shots = weapon.get('ShotsPerBurst' + burst_suffix) or 0
        if shots <= 0:
            return 0.0
        bursts = magazine / shots
        delay = weapon.get('TimeBetweenBursts' + delay_suffix) or 0.0
        reload = weapon.get('MagazineReloadTime' + delay_suffix) or 0.0
        return ((bursts - 1) * delay * burst_modifier + reload * reload_modifier) / copies + (magazine - bursts) * single

    # Native bounding cycles pair maximum burst size with minimum wait (and vice versa).
    if not weapon.get('ShotsPerBurstMin') or not weapon.get('ShotsPerBurstMax'):
        return 0.0
    period = abs((cycle('Max', 'Min') + cycle('Min', 'Max')) / 2)
    return magazine / period if period else 0.0


def is_cqc_scenario(units, distance):
    return distance == 0 and all(unit.armor.kind == 'infantry' for unit in units)


def cqc_mounts(unit):
    return [(mount, ammo, int(stock * mount.copies))
            for mount in unit.mounts if mount.weapon.get('CQC') is True and mount.copies > 0
            for ammo, stock in mount.ammunition[:1] if stock > 0 and cqc_rate(mount.weapon, mount.copies) > 0]


@dataclass
class _Weapon:
    mount: BattleMount
    ammo: dict
    stock: int
    loaded: int
    ammo_per_copy: float
    damage: float = 0.0
    debit: int = 0
    stress: float = 0.0
    active: bool = False

    def refresh(self, alive, modifiers, tick):
        copies = self.mount.copies - sum(owner not in alive for owner in self.mount.owners)
        self.stock = min(self.stock, int(copies * self.ammo_per_copy))
        self.loaded = min(self.loaded, self.stock)
        rate = cqc_rate(self.mount.weapon, copies, modifiers.burst_gap, modifiers.reload)
        self.active = self.stock > 0 and rate > 0
        self.damage = (self.ammo.get('Damage') or 0) * rate * tick
        self.debit = ceil(rate)
        self.stress = (self.ammo.get('StressDamage') or 0) if self.active else 0.0

    def spend(self):
        used = min(self.debit, self.loaded, self.stock)
        self.loaded -= used
        self.stock -= used
        if not self.loaded:
            self.loaded = min(self.stock, self.mount.weapon['MagazineSize'])
        return used


def simulate_cqc(units, duration, fields, profile, seed, morale, record_timeline, diagnostics):
    from badata.battle.battle_simulation import BattleDiagnostics, BattleEvent, BattleHpLoss, BattleResult, BattleStep

    tick, base_chance = profile
    armor_settings = ARMOR_SETTINGS | fields
    rng = Random(seed)
    weapons = [[_Weapon(mount, ammo, stock, min(stock, mount.weapon['MagazineSize']), stock / mount.copies)
                for mount, ammo, stock in cqc_mounts(unit)] for unit in units]
    eligible = tuple(sum(weapon.stock for weapon in side) for side in weapons)
    health = [unit.health for unit in units]
    alive = [set(range(len(unit.members))) for unit in units]
    roster = [sorted(group, key=lambda index: (-unit.members[index], index)) for group, unit in zip(alive, units)]
    states = [MoraleState(unit.max_stress if morale else 0, True, rules=unit.rules) for unit in units]
    used, damage_flags, steps = [0, 0], [False, False], []
    detailed = record_timeline and diagnostics == 'detailed'
    buildings = tuple(unit.building.health if unit.building else 0.0 for unit in units)
    for side in range(2):
        for weapon in weapons[side]:
            weapon.refresh(alive[side], states[side].modifiers, tick)
    now, winner, reason = 0.0, None, 'no_fire' if not any(eligible) else 'timeout'
    # The game requires elapsed frame time > CQCTick. This stationary model
    # uses idealized tick boundaries rather than simulating Unity frame jitter.
    tick_us, limit = max(1, round(tick * 1_000_000)), round(duration * 1_000_000)
    if reason != 'no_fire':
        for time_us in range(tick_us, limit + 1, tick_us):
            now = time_us / 1_000_000
            events, losses, contributions = [], [0.0, 0.0], []
            pending_stress = [0.0, 0.0]
            for state in states:
                state.advance(now)
            for side, target in ((0, 1), (1, 0)):
                if not health[side] or not health[target]:
                    continue
                active = [weapon for weapon in weapons[side] if weapon.active]
                if not active:
                    continue
                chance = base_chance * (1.0, .85, .5)[states[side].level]
                if rng.random() >= chance:
                    if record_timeline:
                        events.append(BattleEvent('cqc_miss', side, hit_chance=chance, source=side, victim=target))
                    continue
                # Native damage uses the HEAT curve for all CQC entries and ignores cover and range.
                target_armor = units[target].armor
                frontal = units[target].cqc_heat_front
                armor = max(0, target_armor.armor or 0) or max(0, frontal if frontal is not None else target_armor.chemical)
                damage = stress = 0.0
                for weapon in active:
                    if weapon.stock:
                        penetration = max(0, weapon.ammo.get('PenetrationAtMinRange') or 0)
                        damage += weapon.damage * heat_damage_multiplier(penetration, armor,
                            armor_settings['HE_ARMOR_EFFECTIVENESS'], armor_settings['HEAT_CURVE_COEFFICIENT'])
                        spent = weapon.spend()
                        used[side] += spent
                        if record_timeline and spent:
                            events.append(BattleEvent('cqc_ammo', side,
                                weapon.mount.weapon.get('HUDName') or weapon.mount.weapon.get('Name', ''),
                                weapon.ammo.get('HUDName') or weapon.ammo.get('Name', ''), count=spent,
                                source=side, victim=target))
                    stress += weapon.stress
                loss = min(health[target], max(0, damage))
                health[target] -= loss
                losses[target] += loss
                damage_flags[side] |= loss > 0
                if loss and detailed:
                    contributions.append(BattleHpLoss(side, target, damage, 'impact'))
                gain = stress + damage / units[target].health * states[target].maximum if health[target] and morale else 0.0
                pending_stress[target] += gain
                if record_timeline:
                    events.append(BattleEvent('cqc_hit', side, damage=damage, hit_chance=chance,
                                              stress_gain=gain, source=side, victim=target))
            for side, unit in enumerate(units):
                states[side].add(pending_stress[side])
                surviving = max(int(health[side] > 0), ceil(health[side] * len(unit.members) / unit.health - 1e-10)) if unit.members else 0
                lost = len(alive[side]) - surviving
                if lost:
                    alive[side].difference_update([member for member in roster[side] if member in alive[side]][:lost])
                    for weapon in weapons[side]:
                        weapon.refresh(alive[side], states[side].modifiers, tick)
                    if record_timeline:
                        events.append(BattleEvent('casualty', side, count=lost, victim=side))
            if record_timeline and events:
                steps.append(BattleStep(now, tuple(health), tuple(events), tuple(map(len, alive)),
                                        tuple(state.pressure for state in states), buildings,
                                        tuple(losses) if detailed else None, tuple(contributions)))
            if not all(health):
                reason, winner = 'eliminated', int(health[1] > 0)
                break
            if not any(weapon.active and (weapon.stock or (morale and weapon.stress))
                       for side in weapons for weapon in side):
                reason = 'exhausted'
                break
        if reason == 'timeout':
            now = limit / 1_000_000
    return BattleResult(reason, winner, now, tuple(health), tuple(steps), eligible, tuple(used),
                        tuple(map(len, alive)), (0, 0), tuple(state.pressure for state in states), buildings,
                        BattleDiagnostics(tuple(damage_flags), (0, 0)) if diagnostics != 'off' else None)
