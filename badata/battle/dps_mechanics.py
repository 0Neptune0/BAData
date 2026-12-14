"""Target-dependent, already-aimed damage estimates for BAData."""
from collections import Counter
from dataclasses import dataclass
from math import isfinite

from badata.battle.armor_mechanics import ARMOR_SETTINGS, armor_for_ammo, damage_multiplier, first_positive_range
from badata.battle.combat_mechanics import firing_cycle


@dataclass(frozen=True)
class DpsTarget:
    kind: str = 'infantry'
    armor: float | None = 0.0
    kinetic: float = 0.0
    chemical: float = 0.0
    distance: float = 0.0
    cover_reduction: float = 0.0  # Percentage points, 0–100.


DEFAULT_DPS_TARGET = DpsTarget()


def supports_dps_target(ammo, target):
    """Direct unit targeting; the Ground bit denotes a coordinate, not a unit."""
    mask = ammo.get('TargetType')
    bit = {'infantry': 0x02, 'helicopter': 0x08}.get(target.kind, 0x04)
    return mask is None or bool(mask & bit)


def battle_armor_settings(dm):
    fields = getattr(dm, 'unit_common_configs', {}).get('BattleSystemSettings', {}).get('fields', {})
    if ARMOR_SETTINGS.keys() <= fields.keys():
        return fields
    return ARMOR_SETTINGS | {key: fields[key] for key in ('CQCTick', 'CQCChance') if key in fields}


def target_armor_multiplier(ammo, distance, kinetic, chemical, generic, settings):
    armor = armor_for_ammo(ammo, kinetic, chemical) if generic is None else generic
    return damage_multiplier(ammo, distance, armor, settings,
                             force_heat=generic is not None and generic > 0)


@dataclass(frozen=True)
class DpsDamage:
    source: str
    base: float
    effective: float
    falloff: float | None = None
    armor: float | None = None
    out_of_range: bool = False
    unsupported_target: bool = False
    cover: float | None = None


def _base_damage(ammo, kind):
    base = ammo.get('Damage') or 0
    if base <= 0:
        return 'Damage', 0.0
    if kind == 'infantry':
        fields = ('DamageVsInfantry', 'DamageInfantry', 'InfantryDamage', 'DamageToInfantry')
        multipliers = ('DamageModifierVsInfantry', 'DamageMultiplierVsInfantry', 'InfantryDamageMultiplier')
    else:
        fields = ('DamageVsVehicles', 'DamageVsTanks')
        multipliers = ('DamageModifierVsVehicles', 'DamageMultiplierVsVehicles',
                       'DamageModifierVsTanks', 'DamageMultiplierVsTanks')
    for field in fields:
        if ammo.get(field) is not None:
            return field, max(0.0, ammo[field])
    for field in multipliers:
        if ammo.get(field) is not None:
            return f'Damage × {field}', max(0.0, base * ammo[field])
    return 'Damage', max(0.0, base)


def dps_damage(ammo, target=DEFAULT_DPS_TARGET, settings=None, *, distance=None, max_range=None):
    dist = target.distance if distance is None else distance
    source, base = _base_damage(ammo, target.kind)
    if not supports_dps_target(ammo, target):
        return DpsDamage(source, base, 0.0, unsupported_target=True)
    damage = base
    max_range = first_positive_range(ammo) if max_range is None else max_range
    if max_range > 0 and dist > max_range:
        return DpsDamage(source, base, 0.0, out_of_range=True)
    start = ammo.get('DamageFalloffStart') or ammo.get('FalloffStart') or 0
    end = ammo.get('DamageFalloffEnd') or ammo.get('FalloffEnd') or max_range
    falloff = ammo.get('DamageFalloffMultiplier')
    if falloff is None:
        falloff = ammo.get('FalloffMultiplier')
    falloff_factor = armor_factor = None
    if not ammo.get('NoDamageFalloff') and falloff is not None and 0 < start < end and dist > start:
        falloff_factor = 1 - min(1.0, (dist - start) / (end - start)) * (1 - falloff)
        damage *= falloff_factor
    general = (target.armor or 0.0) if target.kind == 'infantry' else target.armor
    if general is None or general > 0:
        armor_factor = target_armor_multiplier(ammo, dist, target.kinetic, target.chemical, general, settings)
        damage *= armor_factor
    cover_factor = None
    if target.cover_reduction > 0:
        cover_factor = 1 - target.cover_reduction / 100
        damage *= cover_factor
    return DpsDamage(source, base, damage, falloff_factor, armor_factor, cover=cover_factor)


def estimate_dps(weapon, ammo, target=DEFAULT_DPS_TARGET, settings=None, *, distance=None):
    if not weapon or not ammo:
        return 0.0, 0.0
    return dps_from_damage(firing_cycle(weapon), dps_damage(ammo, target, settings, distance=distance))


def dps_from_damage(timing, damage):
    if damage.unsupported_target or damage.out_of_range:
        return 0.0, 0.0
    firing, cycle = timing.firing, timing.sustained
    total = damage.effective * timing.magazine
    return total / firing if firing > 0 else float(total), total / cycle if cycle > 0 else 0.0


def infantry_armor_presets(records):
    counts = Counter(value for record in records if record
                     if type(value := record.get('ArmorValue')) in (int, float)
                     and isfinite(value) and value >= 0)
    return tuple(sorted(counts.items(), key=lambda row: (-row[1], row[0]))[:12])


def armor_presets(records):
    """Most frequent actual armor triples, weighted by units, without synthetic values."""
    observed = Counter()
    for record in records:
        if not record:
            continue
        triple = tuple(record.get(key) for key in ('ArmorValue', 'KinArmorFront', 'HeatArmorFront'))
        if all(type(n) in (int, float) and isfinite(n) and n >= 0 for n in triple) and any(triple):
            observed[triple] += 1
    return tuple((*triple, observed[triple]) for triple in sorted(observed, key=lambda row: (-observed[row], row))[:12])
