"""Seeded, stationary test duels for Broken Arrow."""
from collections import Counter, defaultdict, deque
from dataclasses import dataclass, field, replace
from heapq import heappop, heappush
from itertools import count
from math import ceil, hypot, isfinite, sqrt
from random import Random
from typing import NamedTuple

from badata.battle.armor_mechanics import ARMOR_HEAT, ARMOR_KINETIC, armor_targeted, heat_damage_multiplier
from badata.core.freedom_arrow import FA_0914_BUILD
from badata.battle.battle_components import apply_critical_hit, combat_modifiers
from badata.battle.battle_fa_contact import ContactSide, approach_to_contact, cap_spotting_distance
from badata.battle.battle_fa_air import (BALLISTIC_TARGET, CRUISE_TARGET, PROJECTILE_TARGET, SEAD_TARGET,
                           AirStunState, FlareRerolls, ProjectileHealth, can_engage_projectile, plan_intercept)
from badata.battle.battle_cqc import cqc_mounts, cqc_settings, is_cqc_scenario, simulate_cqc
from badata.battle.battle_geometry import Box, Point, effective_distance, first_contact, mix, proximity_pass, sphere_entry_time
from badata.battle.battle_morale import MoraleState
from badata.battle.battle_projectiles import ProjectileShot, projectile_shot, spatial_path, splash_factor
from badata.battle.trajectory_preview import projectile_fuse_radius
from badata.battle.battle_protection import ProtectionConfig, ProtectionState, building_damage_taken, configured_protection
from badata.battle.battle_rules import BattleRules, VANILLA_RULES
from badata.battle.combat_mechanics import FiringCycle, burst_cooldown_bounds, firing_cycle
from badata.catalog.configuration import effective_aim_times
from badata.battle.dps_mechanics import DpsTarget, dps_damage, supports_dps_target


@dataclass(frozen=True)
class BattleMount:
    weapon: dict
    ammunition: tuple[tuple[dict, int], ...]
    copies: int = 1
    owners: tuple[int, ...] = ()  # Indices in BattleUnit.members; remaining copies are fixed mounts.


@dataclass(frozen=True)
class BattleBuilding:
    health: float
    width: float
    length: float
    height: float
    protection: float | None = None  # Optional scenario override in percentage points.
    damage_threshold: float = 5.0
    collapse_percent: float | None = None  # None selects the profile or vanilla default.

    def blast_distance(self, horizontal_offset: float, burst_height: float = 0.0) -> float:
        return max(0.0, hypot(horizontal_offset, self.height / 2 - burst_height)
                   - hypot(self.width, self.length) / 2)


@dataclass(frozen=True)
class BattleUnit:
    name: str
    health: float
    armor: DpsTarget
    mounts: tuple[BattleMount, ...]
    members: tuple[int, ...] = ()  # Configured DeathPriority per carrier; ties use roster order.
    protection: ProtectionConfig | None = None
    max_stress: float = 0.0
    base_squad_size: float = 1.0
    soldier_aim_window: float = 0.5
    height: float = 0.0
    blast_radius: float = 0.0  # UnitComponent's half-diagonal, independent of the shot hitbox.

    width: float = 0.0
    length: float = 0.0
    top_armor: DpsTarget | None = None
    building: BattleBuilding | None = None
    flight_height: float = 0.0  # Stationary helicopter height above the scene's ground level.

    component_damage: bool = False
    cqc_heat_front: float | None = None
    rules: BattleRules = VANILLA_RULES
    optics_ground: float = 0.0
    optics_air: float = 0.0
    stealth: float = 1.0
    approach_speed: float = 0.0  # Scenario override; internal distance units per second.
    require_contact: bool = False
    contact_blocked: bool = False
    ecm: float = 1.0
    unit_id: int | None = None
    flares: int = 0
    flare_multiplier: float = 1.0
    flare_cooldown: float = 0.0

    def blast_distance(self, horizontal_offset: float, burst_height: float = 0.0) -> float:
        return max(0.0, hypot(horizontal_offset, self.height / 2 - burst_height) - self.blast_radius)

    def squad_width(self, surviving):
        if self.armor.kind == 'infantry' and self.members and surviving > 0:
            return self.base_squad_size + 0.5 * surviving
        return None


@dataclass(frozen=True)
class BattleEvent:
    kind: str
    side: int
    weapon: str = ''
    ammunition: str = ''
    count: int = 1
    damage: float = 0.0
    offset: float = 0.0
    flight_time: float = 0.0
    hit_chance: float | None = None
    stress_gain: float = 0.0
    overpressure: bool = False
    impact_point: Point | None = None
    source: int | None = None
    victim: int | None = None
    component: int | None = None
    severity: int = 0
    blended_armor: bool = False


@dataclass(frozen=True)
class AmmoExclusion:
    side: int
    weapon: str
    ammunition: str
    reason: str
    ammo_id: int | str
    minimum_range: float
    maximum_range: float


@dataclass(frozen=True)
class BattleHpLoss:
    source: int | None
    victim: int
    damage: float  # Uncapped impact contribution, or measured collapse effect.
    kind: str  # 'impact' or 'collapse'


@dataclass(frozen=True)
class BattleDiagnostics:
    # Indexed by source; positive contribution to a frame with measured opponent
    # HP loss, or to structure damage ending in a collapse with measured HP loss.
    opponent_hp_loss: tuple[bool, bool]
    aps_intercepts: tuple[int, int]  # Indexed by defender.
    excluded_ammo: tuple[AmmoExclusion, ...] = ()


@dataclass(frozen=True)
class StreamEligibility:
    engagement_distance: float
    eligible_rounds: tuple[int, int]
    excluded_ammo: tuple[AmmoExclusion, ...]


@dataclass(frozen=True)
class BattleStep:
    time: float
    health: tuple[float, float]
    events: tuple[BattleEvent, ...]
    members_alive: tuple[int, int]
    stress: tuple[float, float]
    building_health: tuple[float, float] = (0.0, 0.0)
    hp_loss: tuple[float, float] | None = None  # Measured frame loss, indexed by victim.
    hp_loss_sources: tuple[BattleHpLoss, ...] = ()
    reloading: tuple[tuple[str, ...], tuple[str, ...]] | None = None
    stun_seconds: tuple[float, float] | None = None


@dataclass(frozen=True)
class BattleResult:
    reason: str
    winner: int | None
    time: float
    health: tuple[float, float]
    steps: tuple[BattleStep, ...]
    eligible_rounds: tuple[int, int]
    shots: tuple[int, int]
    members_alive: tuple[int, int]
    aps_remaining: tuple[int, int]
    stress: tuple[float, float]
    building_health: tuple[float, float] = (0.0, 0.0)
    diagnostics: BattleDiagnostics | None = None
    components: tuple[tuple[int, ...], tuple[int, ...]] = ((0, 0, 0, 0), (0, 0, 0, 0))
    approach_time: float = 0.0
    contact_distance: float | None = None
    defeat_times: tuple[float | None, float | None] = (None, None)


def _name(record):
    return record.get('HUDName') or record.get('Name') or str(record['Id'])


def configured_battle_unit(dm, unit, options, facing='Front', cover=None, *, forest=False):
    """Resolve a configured unit; explicit manual cover overrides the forest preset."""
    rules = getattr(dm, 'battle_rules', VANILLA_RULES)
    if cover is None:
        cover = 100 * (1 - rules.forest_damage_taken) if forest and rules.forest_damage_taken is not None else 0.0
    effective = dm.get_effective_unit(unit, options)
    unit_id = effective['Id']
    if effective.get('Type') not in (2, 4, 8) or effective.get('CategoryType') == 4:
        raise ValueError('仅支持地面步兵、载具和直升机。')
    armor = dm.get_unit_armor(unit, options)
    hp = armor.get('MaxHealthPoints') or effective.get('MaxHealthPoints') or 0
    if not isfinite(hp) or hp <= 0:
        raise ValueError('该配置缺少有效的最大生命值。')
    generic = armor.get('ArmorValue') or 0
    infantry = effective['Type'] == 2
    helicopter = effective['Type'] == 8
    kind = 'infantry' if infantry else 'helicopter' if helicopter else 'vehicle'
    target = DpsTarget(kind, generic if infantry or generic else None,
                       armor.get('KinArmor' + facing) or 0, armor.get('HeatArmor' + facing) or 0,
                       cover_reduction=cover)

    relations = dm.relation_maps
    turrets = dm.id_maps.get('Turrets', {})
    slots = dict(enumerate(row['TurretId'] for row in sorted(
        relations['unit_turret'].get(unit_id, ()), key=lambda row: row['Order'])
        if turrets.get(row['TurretId'], {}).get('IsDefault')))
    nested = []
    for index in range(21):
        key = f'Turret{index}Id'
        selected = [option for option in options if (option.get(key) or 0) > 0]
        if selected:
            primary = next((option for option in selected if not option.get('IsDynamicTurretOption')), selected[0])
            slots[index] = primary[key]
            nested.extend(option[key] for option in selected if option is not primary
                          and option.get('IsDynamicTurretOption') and option[key] != primary[key])
    weapons = Counter()
    for turret in (*slots.values(), *nested):
        for row in relations['turret_weapon'].get(turret, ()):
            weapons[row['WeaponId']] += row.get('Quantity') or 1
    for option in options:
        for key in dm.OPTION_WEAPON_FIELDS:
            if (option.get(key) or 0) > 0:
                weapons[option[key]] += option.get('Quantity') or 1
    members = []
    member_weapons = defaultdict(list)
    for row in relations['unit_squad_member'].get(unit_id, ()) if infantry else ():
        for _ in range(row.get('Quantity') or row.get('Count') or 1):
            member = len(members)
            members.append(row.get('DeathPriority') or 0)
            for weapon_id in {row.get('PrimaryWeaponId'), row.get('SpecialWeaponId')}:
                if weapon_id:
                    member_weapons[weapon_id].append(member)
    weapons.update({wid: len(owners) for wid, owners in member_weapons.items()})
    squad_rows = sorted(relations['unit_squad_weapon'].get(unit_id, ()), key=lambda row: row['Order'])
    squad_order = {row['WeaponId']: row['Order'] for row in squad_rows} if infantry else {}
    for row in squad_rows:
        wid = row['WeaponId']
        if wid not in member_weapons:
            weapons[wid] += row.get('Quantity') or 1

    mounts = []
    ammo_records = dm.id_maps.get('Ammunitions', {})
    weapon_records = dm.id_maps.get('Weapons', {})
    # Use the data's squad slot order for contention, not the weapon ID.
    for wid, copies in sorted(weapons.items(), key=lambda pair: (squad_order.get(pair[0], float('inf')), pair[0])):
        weapon = weapon_records.get(wid)
        if not weapon or copies <= 0:
            continue
        stock = defaultdict(int)
        for row in dm.get_weapon_ammunitions(wid):
            aid = row['AmmunitionId']
            if (row.get('UnitId') == unit_id and aid in ammo_records
                    and (row.get('Quantity') or 0) > 0 and not dm.is_ammo_blacklisted(aid)):
                stock[aid] += row['Quantity']
        if stock:
            mounts.append(BattleMount(weapon, tuple((ammo_records[aid], n) for aid, n in stock.items()),
                                      copies, tuple(member_weapons[wid])))
    infantry_fields = dm.unit_common_configs.get('InfantryConfig', {}).get('fields', {})
    base_size = infantry_fields.get('BaseSquadSize', 1.0)
    length, width, height = (effective.get(key) or 0.0 for key in ('Length', 'Width', 'Height'))
    sensor = dm.get_unit_sensor(unit, options) if rules.is_freedom_arrow and hasattr(dm, 'get_unit_sensor') else {}
    abilities = dm.get_unit_abilities(effective, effective['__options']) if rules.is_freedom_arrow else ()
    decoy = next((a for a in abilities if a.get('IsDecoy') and (a.get('DecoyQuantity') or 0) > 0), {})
    ecm = min((a.get('ECMAccuracyMultiplier') for a in abilities
               if (a.get('ECMAccuracyMultiplier') or 0) > 0), default=1.0)
    stealth = effective.get('CurrentStealth')
    if stealth is None:
        stealth = effective.get('Stealth')
    return BattleUnit(_name(effective), hp, target, tuple(mounts), tuple(members),
                      configured_protection(dm, unit, options), max(0.0, effective.get('MaxStress') or 0.0),
                      base_squad_size=base_size,
                      soldier_aim_window=infantry_fields.get('AimingAnimationDuration', 0.5),
                      height=height, blast_radius=hypot(length, width, height) / 2,
                      width=width, length=length, flight_height=40.0 if helicopter else 0.0,
                      cqc_heat_front=(armor.get('HeatArmorFront') or 0.0) if infantry else None,
                      top_armor=replace(target, kinetic=armor.get('KinArmorTop') or 0,
                                        chemical=armor.get('HeatArmorTop') or 0),
                      rules=rules, optics_ground=sensor.get('OpticsGround') or 0.0,
                      optics_air=sensor.get('OpticsLowAltitude') or 0.0,
                      stealth=1.0 if stealth is None else stealth,
                      ecm=ecm, flares=int(decoy.get('DecoyQuantity') or 0),
                      flare_multiplier=decoy.get('DecoyAccuracyMultiplier', 1.0),
                      flare_cooldown=max(0.0, decoy.get('DecoyCooldown') or 0.0), unit_id=unit_id)


def _ticks(seconds):
    return round(seconds * 1_000_000)


@dataclass(frozen=True)
class _Round:
    ammo: dict
    key: int | str
    damage: float
    aim: int
    area: tuple[float, float]
    direct_target: bool
    top_direct: float
    top_area: tuple[float, float]
    structure_damage: float
    score: float


@dataclass
class _FireStream:
    side: int
    weapon: str
    cycle: FiringCycle
    owners: tuple[int, ...]
    rounds: tuple[_Round, ...]
    selected: _Round
    cooldown_bounds: tuple[float, float]
    cooldown_rng: Random | None = field(repr=False)
    tracking_limit: int = 1
    active_guidance: int = 0
    waiting_for_guidance: bool = False
    burst_interval: int = 0
    cooling: bool = False
    vertical_launcher: bool = False
    fired: int = 0
    ready: int | None = None
    launch_revision: int = 0
    clock: int = 0
    burst_left: float = 0
    reload_left: float = 0
    reload_required: bool = False
    reload_started: bool = False  # Squad reload has committed positive progress, even at the threshold.
    reload_work_this_step: float = 0
    reload_clock: int = -33_333  # The first battle pass also has a substep delta.
    shot_left: float = 0
    aim_left: float = 0  # Unmodified work, in microseconds; squad aim can overlap firing gates.
    aimed: deque[int] = field(default_factory=deque)
    last_shooter: int = 0  # Native cursor starts at zero and searches from the next slot.
    weapon_id: int | None = None
    squad_reload_override: bool = False

    def carrier_count(self, alive):
        return sum(owner in alive for owner in self.owners) if self.owners else 1

    def sample_burst_interval(self):
        low, high = self.cooldown_bounds
        seconds = self.cooldown_rng.uniform(low, high) if self.cooldown_rng else high
        self.burst_interval = _ticks(max(0.0, seconds))

    def reload_paused(self):
        return (self.reload_required and self.reload_left > 0 and self.active_guidance
                and self.selected.ammo.get('PreventReloadWhileTracked'))

    def tracking_full(self):
        return self.active_guidance >= self.tracking_limit and _requires_guidance(self.selected.ammo)


@dataclass
class _CachedPath:
    points: tuple
    impacts: dict = field(default_factory=dict)
    handoffs: dict = field(default_factory=dict)
    aps_entry: tuple | None = None

    def protection_entry(self, center, radius):
        key = center, radius
        entry = self.aps_entry
        if entry is None or entry[0] != key:
            entry = key, sphere_entry_time(self.points, center, radius)
            self.aps_entry = entry
        return entry[1]


@dataclass
class _InFlight:
    side: int
    weapon: str
    round: _Round
    shot: ProjectileShot
    intercepted: bool = False
    path: tuple = ()
    launch_time: int = 0
    guidance: _FireStream | None = None
    impact_key: tuple | None = None
    impact_result: tuple | None = None
    cached_path: _CachedPath | None = None
    projectile_health: ProjectileHealth | None = None
    resolved: bool = False


def _requires_guidance(ammo):
    return ammo.get('Seeker') in (50, 100)


def _ammo_range(ammo, opponent, rules=VANILLA_RULES):
    minimum = ammo.get('MinimalRange') or 0
    if opponent.armor.kind == 'helicopter':
        override = rules.helicopter_range(ammo.get('Id'))
        if override is not None:
            return minimum, override
        if ammo.get('LowAltRange'):
            return minimum, ammo['LowAltRange']
    return minimum, ammo.get('GroundRange') or 0


def _range_exclusion(ammo, stock, minimum, maximum, distance=None):
    if stock <= 0:
        return 'no_stock'
    if ammo.get('DamageOverTimeDuration'):
        return 'damage_over_time'
    if maximum <= 0:
        return 'no_range'
    if not minimum <= maximum:
        return 'invalid_range'
    return _distance_exclusion(minimum, maximum, distance)


def battle_loadout_range(unit, opponent):
    """Largest listed range for the target's altitude, before accuracy and armor checks."""
    return max((maximum for mount in unit.mounts for ammo, stock in mount.ammunition
                for minimum, maximum in (_ammo_range(ammo, opponent, unit.rules),)
                if _range_exclusion(ammo, stock, minimum, maximum) is None), default=None)


def _distance_exclusion(minimum, maximum, distance):
    if distance is not None and not minimum <= distance <= maximum:
        if distance < minimum:
            return 'below_minimum_range'
        if distance > maximum:
            return 'above_maximum_range'
        return 'invalid_range'
    return None


def _zero_score_reason(area_eligible, hits, structure_damage):
    if not area_eligible:
        return 'target_mask'
    # Only name armor if all applicable HP paths independently point to armor,
    # and a potentially threshold-blocked structure path cannot contribute.
    if (not structure_damage and hits and all(
        hit.base > 0 and hit.armor == 0 and (hit.falloff is None or hit.falloff > 0)
        and (hit.cover is None or hit.cover > 0) for hit in hits
    )):
        return 'armor_blocked'
    return 'no_effect'


def _freedom_hit(ammo, victim, settings, distance, max_range, *, top_weight=None):
    """Use the scenario's selected face in place of the game's dynamic hit direction."""
    face = victim.armor
    if victim.rules.fa_build == FA_0914_BUILD:
        # Build 532: OpBasis and OverpressureBlendAfter rescale positive damage
        # by OpShare(new armor) / OpShare(original HEAT armor). The latter uses
        # top HEAT for a forced-top hit, even when the blend includes the side.
        original = victim.top_armor if top_weight is not None and victim.top_armor is not None else face
        hit = dps_damage(ammo, original, settings, distance=distance, max_range=max_range)
        if hit.effective <= 0 or (top_weight is not None and victim.top_armor is None):
            return hit
        armor = face.kinetic + 0.10 * face.chemical
        if top_weight is not None:
            top = victim.top_armor
            armor += (top.kinetic + 0.10 * top.chemical - armor) * top_weight
        penetration = ammo['PenetrationAtGroundRange']
        share = heat_damage_multiplier(penetration, original.chemical)
        if not share:
            return hit
        ratio = heat_damage_multiplier(penetration, armor) / share
        return replace(hit, effective=hit.effective * ratio,
                       armor=hit.armor * ratio if hit.armor is not None else None)

    # 0.9.12 uses a different armor basis and evaluates the native damage curve.
    def basis(armor):
        if armor.armor is not None and armor.armor > 0 and not (armor.kinetic or armor.chemical):
            return armor.armor
        return armor.kinetic + 0.25 * armor.chemical
    armor = basis(face)
    if top_weight is not None and victim.top_armor is not None:
        armor += (basis(victim.top_armor) - armor) * top_weight
    # Preserve the round's native armor curve, not the generic-infantry HEAT override.
    target = replace(face, armor=None, kinetic=armor, chemical=armor)
    return dps_damage(ammo, target, settings, distance=distance, max_range=max_range)


def _freedom_overpressure(ammo, victim):
    if (not victim.rules.overpressure_blend or victim.armor.kind != 'vehicle'
            or (ammo.get('OverpressureRadius') or 0) <= 0 or ammo.get('TopArmorAttack')):
        return False
    if victim.rules.fa_build == FA_0914_BUILD:
        return (armor_targeted(ammo) == ARMOR_HEAT and (ammo.get('PenetrationAtGroundRange') or 0) > 0
                and (ammo.get('Damage') or 0) > 0 and (ammo.get('HealthAOERadius') or 0) > 0
                and not ammo.get('NoDamageFalloff') and not ammo.get('IsTopArmorArmorAttack'))
    return victim.rules.fa_build is None


def _evaluate_round(unit, opponent, side, weapon, ammo, key, distance, max_range, settings, morale, explain):
    direct_target = supports_dps_target(ammo, opponent.armor)
    area_eligible = direct_target or bool((ammo.get('TargetType') or 0) & 1)
    direct_hit = dps_damage(ammo, opponent.armor, settings, distance=distance, max_range=max_range)
    top_hit = (dps_damage(ammo, opponent.top_armor, settings, distance=distance, max_range=max_range)
               if opponent.top_armor is not None else direct_hit)
    if _freedom_overpressure(ammo, opponent):
        direct_hit = _freedom_hit(ammo, opponent, settings, distance, max_range)
        top_hit = _freedom_hit(ammo, opponent, settings, distance, max_range, top_weight=1.0)
    damage, top_direct = direct_hit.effective, top_hit.effective
    area, top_area = [0.0, 0.0], [0.0, 0.0]
    area_hit = top_area_hit = None
    structure_damage = 0.0
    if area_eligible and ((ammo.get('HealthAOERadius') or 0) > 0 or
                          (opponent.building and direct_target)):
        # An explosion can catch either side, irrespective of its direct-target mask.
        blast = dict(ammo, TargetType=None)
        for victim, obj in ((side, unit), (1 - side, opponent)):
            blast_hit = dps_damage(blast, obj.armor, settings, distance=distance, max_range=max_range)
            top_blast_hit = (dps_damage(blast, obj.top_armor, settings, distance=distance, max_range=max_range)
                             if obj.top_armor is not None else blast_hit)
            if _freedom_overpressure(ammo, obj):
                blast_hit = _freedom_hit(blast, obj, settings, distance, max_range)
                top_blast_hit = _freedom_hit(blast, obj, settings, distance, max_range, top_weight=1.0)
            area[victim], top_area[victim] = blast_hit.effective, top_blast_hit.effective
            if explain and victim == 1 - side:
                area_hit, top_area_hit = blast_hit, top_blast_hit
        if unit.building or opponent.building:
            structure_damage = max(0.0, ammo.get('Damage') or 0.0)
    top = ammo.get('TopArmorAttack') or (ammo.get('OverpressureRadius') or 0) > 0
    hit = top_hit if top else direct_hit
    # Stress alone cannot make an armor-blocked round eligible for direct fire.
    # Keep the simulator's explicit suppression and coordinate-splash cases.
    pressure = (morale and opponent.max_stress > 0 and (ammo.get('StressDamage') or 0) > 0 and (
        (direct_target and hit.armor != 0)
        or (not direct_target and area_eligible and (ammo.get('StressAOERadius') or 0) > 0)))
    direct_score = top_direct if top else damage
    area_score = max(area[1 - side], top_area[1 - side]) if top else area[1 - side]
    if opponent.building and (opponent.rules.building_damage_floor is not None
                              or opponent.rules.building_damage_per_soldier is not None):
        factor = building_damage_taken(ammo, opponent.rules, len(opponent.members), opponent.building.protection)
        direct_score *= factor
        area_score *= factor
    score = max(direct_score,
                area_score,
                max(0.0, structure_damage - opponent.building.damage_threshold) if opponent.building else 0.0)
    if isfinite(score) and (score > 0 or pressure):
        aim = max(0, sum(effective_aim_times(weapon, ammo)) / 2)
        return (_Round(ammo, key, damage, _ticks(aim), tuple(area), direct_target,
                       top_direct, tuple(top_area), structure_damage, score), None)
    if not explain:
        return None, None
    if not isfinite(score):
        return None, 'nonfinite_score'
    paths = tuple(h for h in (hit if direct_target else None, area_hit, top_area_hit if top else None)
                  if h is not None)
    return None, _zero_score_reason(area_eligible, paths, structure_damage if opponent.building else 0.0)


def _qualifying_rounds(unit, opponent, side, distance, settings, pool, morale, excluded):
    for mount in unit.mounts:
        rounds = []
        for ammo, stock in mount.ammunition:
            if stock <= 0 and excluded is None:
                continue
            key = ammo.get('Id', _name(ammo))
            if stock > 0:
                pool[key] += stock * mount.copies
            minimum, maximum = _ammo_range(ammo, opponent, unit.rules)
            reason = _range_exclusion(ammo, stock, minimum, maximum, distance)
            if reason is None:
                selected, reason = _evaluate_round(unit, opponent, side, mount.weapon, ammo, key, distance,
                                                   maximum, settings, morale, excluded is not None)
                if selected is not None:
                    rounds.append(selected)
                    continue
            if excluded is not None:
                excluded.append(AmmoExclusion(side, _name(mount.weapon), _name(ammo), reason,
                                              key, minimum, maximum))
        if rounds:
            yield mount, rounds


class _StreamSetup(NamedTuple):
    weapon: str
    cycle: FiringCycle
    owners: tuple[int, ...]
    rounds: tuple[_Round, ...]
    bounds: tuple[float, float]
    cooldown_key: tuple[int | str, int] | None
    tracking_limit: int
    vertical_launcher: bool
    weapon_id: int | None
    squad_reload_override: bool

    def start(self, side, seed):
        rng = None
        if self.cooldown_key is not None:
            key, copy = self.cooldown_key
            rng = Random(f'burst:{seed}:{side}:{key}:{copy}')
        stream = _FireStream(side, self.weapon, self.cycle, self.owners, self.rounds, self.rounds[0],
                             self.bounds, rng, tracking_limit=self.tracking_limit,
                             vertical_launcher=self.vertical_launcher, aim_left=self.rounds[0].aim,
                             weapon_id=self.weapon_id, squad_reload_override=self.squad_reload_override)
        stream.sample_burst_interval()
        return stream


class _SideSetup(NamedTuple):
    streams: tuple[_StreamSetup, ...]
    stock: Counter
    carried_ammo: tuple[Counter, ...]  # Read-only inputs to the casualty capacity calculation.
    eligible: int


def _prepare_side(unit, opponent, side, distance, settings, morale, excluded):
    pool, copies_by_weapon = Counter(), Counter()
    streams, usable = [], set()
    if unit.contact_blocked:
        for mount in unit.mounts:
            for ammo, stock in mount.ammunition:
                if stock > 0:
                    pool[ammo.get('Id', _name(ammo))] += stock * mount.copies
        return _SideSetup((), pool, tuple(Counter() for _ in unit.members), 0)
    for mount, rounds in _qualifying_rounds(unit, opponent, side, distance, settings, pool, morale, excluded):
        usable.update(r.key for r in rounds)
        rounds.sort(key=lambda r: (-r.score, r.aim, _name(r.ammo)))
        choices = tuple(rounds)
        cycle = firing_cycle(mount.weapon)
        name = _name(mount.weapon)
        # Squad carriers share one cycle. Fixed copies own independent timers.
        bounds = burst_cooldown_bounds(mount.weapon)
        random_cooldown = bounds[0] != bounds[1] and max(bounds) > 0
        owners = ([mount.owners] if mount.owners else []) + [()] * (mount.copies - len(mount.owners))
        key = mount.weapon.get('Id', name)
        tracking_limit = max(1, mount.weapon.get('SimultaneousTracking') or 0)
        vertical_launcher = bool(mount.weapon.get('IsVerticalLauncher'))
        for carriers in owners:
            copy = copies_by_weapon[key]
            copies_by_weapon[key] += 1
            wid = mount.weapon.get('Id')
            reload_time = (unit.rules.fa_reload.squad_reload(unit.unit_id, wid, len(carriers))
                           if carriers and mount.weapon.get('Type') == 63 else None)
            stream_cycle = cycle if reload_time is None else replace(cycle, reload=reload_time)
            streams.append(_StreamSetup(name, stream_cycle, carriers, choices, bounds,
                                        (key, copy) if random_cooldown else None,
                                        tracking_limit, vertical_launcher, wid, reload_time is not None))
    loads = tuple(Counter() for _ in unit.members)
    for mount in unit.mounts:
        if mount.owners:
            for ammo, quantity in mount.ammunition:
                if quantity > 0:
                    key = ammo.get('Id', _name(ammo))
                    for owner in mount.owners:
                        loads[owner][key] += quantity
    return _SideSetup(tuple(streams), pool, loads, sum(pool[key] for key in usable))


def _prepare_battle(units, distance, settings, morale, detailed):
    excluded = [] if detailed else None
    left, right = units
    sides = (_prepare_side(left, right, 0, distance, settings, morale, excluded),
             _prepare_side(right, left, 1, distance, settings, morale, excluded))
    return sides, tuple(excluded or ())


class BattlePreparationCache:
    """Reuse setup for the last exact engagement in a serial trial loop.

    Unit records (including nested weapon and ammo dicts) and armor settings
    must stay unchanged while reusing this cache. Use a new cache after edits.
    """

    def __init__(self):
        self._entry = None

    def _get(self, units, distance, settings, morale, detailed):
        if self._entry is not None:
            previous, old_distance, old_settings, old_morale, old_detailed, prepared = self._entry
            if (previous[0] is units[0] and previous[1] is units[1] and old_settings is settings
                    and old_distance == distance and old_morale == morale and old_detailed == detailed):
                return prepared
        prepared = _prepare_battle(units, distance, settings, morale, detailed)
        self._entry = (units, distance, settings, morale, detailed, prepared)
        return prepared


def _after_damage(health, damage):
    remaining = max(0.0, health - damage)
    return 0.0 if remaining < 1e-9 else remaining


def _impact_stress(ammo, blast_distance, direct, hp_damage, unit):
    if not unit.max_stress:
        return 0.0
    factor = 1.0 if direct else splash_factor(ammo, blast_distance, 'StressAOERadius')
    return max(0.0, ammo.get('StressDamage') or 0.0) * factor + hp_damage / unit.health * unit.max_stress


def _hull_bases(units, elevations):
    if len(elevations) != 2 or not all(isfinite(z) for z in elevations):
        raise ValueError('地面标高必须为两个有限数值。')
    return tuple(z + unit.flight_height for z, unit in zip(elevations, units))


def _engagement_height_difference(units, hull_bases):
    if not any(unit.armor.kind == 'helicopter' for unit in units):
        return 0.0
    centers = tuple(base + (unit.building.height if unit.building and unit.building.health else unit.height) / 2
                    for base, unit in zip(hull_bases, units))
    return centers[0] - centers[1]


def engagement_height_difference(left, right, *, elevations=(0.0, 0.0)):
    """Signed initial center-height delta for slant range, zero for ground-only duels."""
    units = (left, right)
    return _engagement_height_difference(units, _hull_bases(units, elevations))


def _engagement_distance(units, hull_bases, horizontal):
    if any(unit.armor.kind == 'helicopter' for unit in units):
        return hypot(horizontal, _engagement_height_difference(units, hull_bases))
    return horizontal


def engagement_distance(left, right, distance, *, elevations=(0.0, 0.0)):
    """Convert a scenario's horizontal distance to the initial range used at launch."""
    units = (left, right)
    return _engagement_distance(units, _hull_bases(units, elevations), distance)


def stream_range_windows(left, right):
    """Inclusive raw ammo range gates by side, before slant-to-horizontal conversion.

    These are candidates only: use probe_stream_eligibility to check exact launch eligibility.
    """
    def windows(unit, opponent):
        return tuple((minimum, maximum) for mount in unit.mounts for ammo, stock in mount.ammunition
                     for minimum, maximum in (_ammo_range(ammo, opponent, unit.rules),)
                     if _range_exclusion(ammo, stock, minimum, maximum) is None)

    return windows(left, right), windows(right, left)


@dataclass(slots=True)
class _EligibilityEntry:
    weapon: dict
    ammo: dict
    key: int | str
    minimum: float
    maximum: float
    raw_exclusion: str | None
    # None until the first distance that passes all of the raw gates.
    distance_dependent: bool | None = None
    fixed_result: tuple[bool, str | None] | None = None

    def qualify(self, context, distance, explain):
        if distance is not None and self.fixed_result is not None:
            return self.fixed_result
        unit, opponent, side, settings, morale = context
        if distance is not None and self.distance_dependent is None:
            self.distance_dependent = _qualification_varies(self.ammo, unit, opponent)
        # Keep the original DPS/scoring math even on static paths. They are
        # evaluated at the first real in-range distance, not a synthetic edge.
        fixed = distance is not None and not self.distance_dependent
        selected, reason = _evaluate_round(unit, opponent, side, self.weapon, self.ammo, self.key,
                                           distance, self.maximum, settings, morale, explain or fixed)
        result = selected is not None, reason
        if fixed:
            self.fixed_result = result
        return result


def _qualification_varies(ammo, unit, opponent):
    # Conservatively retain the full evaluator if any hit can have falloff or
    # distance-dependent armor. Do not infer positivity or the sign of a
    # product from its factors: underflow and nonfinite values affect gates.
    if (not ammo.get('NoDamageFalloff') and
            (ammo.get('DamageFalloffMultiplier') is not None or ammo.get('FalloffMultiplier') is not None)):
        return True
    if armor_targeted(ammo) != ARMOR_KINETIC:
        return False
    direct = supports_dps_target(ammo, opponent.armor)
    area = direct or bool((ammo.get('TargetType') or 0) & 1)
    blast = area and ((ammo.get('HealthAOERadius') or 0) > 0 or (opponent.building and direct))
    targets = (opponent.armor, opponent.top_armor)
    if blast:
        targets += (unit.armor, unit.top_armor)
    for target in targets:
        if target is None or not (blast or supports_dps_target(ammo, target)):
            continue
        # Infantry normalizes absent generic armor to zero; other targets
        # resolve absent generic armor through the corresponding facing value.
        general = (target.armor or 0.0) if target.kind == 'infantry' else target.armor
        if general is None or general > 0:
            return True
    return False


class _EligibilitySide:
    def __init__(self, unit, opponent, side, settings, morale):
        self.context = unit, opponent, side, settings, morale
        self.stock = Counter()
        entries = []
        for mount in unit.mounts:
            for ammo, stock in mount.ammunition:
                key = ammo.get('Id', _name(ammo))
                # Pool all positive quantities before applying any exclusion,
                # including in other mounts sharing an ID with an eligible round.
                if stock > 0:
                    self.stock[key] += stock * mount.copies
                minimum, maximum = _ammo_range(ammo, opponent, unit.rules)
                entries.append(_EligibilityEntry(mount.weapon, ammo, key, minimum, maximum,
                                                  _range_exclusion(ammo, stock, minimum, maximum)))
        self.entries = tuple(entries)
        self.candidates = tuple(entry for entry in entries if entry.raw_exclusion is None)

    def count(self, distance, excluded):
        usable = set()
        if excluded is None:
            for entry in self.candidates:
                if ((distance is None or entry.minimum <= distance <= entry.maximum) and
                        entry.qualify(self.context, distance, False)[0]):
                    usable.add(entry.key)
        else:
            side = self.context[2]
            for entry in self.entries:
                reason = entry.raw_exclusion or _distance_exclusion(entry.minimum, entry.maximum, distance)
                if reason is None:
                    selected, reason = entry.qualify(self.context, distance, True)
                    if selected:
                        usable.add(entry.key)
                        continue
                excluded.append(AmmoExclusion(side, _name(entry.weapon), _name(entry.ammo), reason,
                                              entry.key, entry.minimum, entry.maximum))
        return sum(self.stock[key] for key in usable)


def _cqc_stock(units):
    return tuple(sum(stock for _, _, stock in cqc_mounts(unit)) for unit in units)


def _needs_contact(units):
    return any((u.require_contact or u.approach_speed) and u.rules.is_freedom_arrow for u in units)


class _PreparedStreamEligibility:
    def __init__(self, units, settings, morale, elevations):
        bases = _hull_bases(units, elevations)
        self._slant = any(unit.armor.kind == 'helicopter' for unit in units)
        self._height = _engagement_height_difference(units, bases)
        self._cqc_rounds = (_cqc_stock(units) if cqc_settings(settings) and is_cqc_scenario(units, 0) else None)
        self._sides = (_EligibilitySide(*units, 0, settings, morale),
                       _EligibilitySide(*reversed(units), 1, settings, morale))
        self._contact = _needs_contact(units)
        self._scene = (units, settings, morale, elevations)

    def _resolve_contact(self, horizontal):
        if not self._contact:
            return horizontal, (True, True)
        units, settings, morale, elevations = self._scene
        contact, sides = _contact_scene(units, horizontal, None, settings, morale, elevations)
        visible = tuple(not u.require_contact or 0 < s.spotting_range and contact.distance <= s.spotting_range
                        for u, s in zip(units, sides))
        return contact.distance, visible

    def _distance(self, horizontal):
        return hypot(horizontal, self._height) if self._slant else horizontal

    def flags(self, horizontal):
        """Return the two exact positive-stock flags, without creating diagnostics."""
        if horizontal == 0 and self._cqc_rounds is not None:
            return tuple(stock > 0 for stock in self._cqc_rounds)
        horizontal, visible = self._resolve_contact(horizontal)
        distance = self._distance(horizontal)
        return tuple(clear and side.count(distance, None) > 0 for side, clear in zip(self._sides, visible))

    def probe(self, horizontal):
        """Return exact stock totals and ordered exclusion diagnostics."""
        if horizontal == 0 and self._cqc_rounds is not None:
            return StreamEligibility(0, self._cqc_rounds, ())
        horizontal, visible = self._resolve_contact(horizontal)
        distance = self._distance(horizontal)
        excluded = []
        rounds = tuple(side.count(distance, excluded) if clear else 0 for side, clear in zip(self._sides, visible))
        return StreamEligibility(distance, rounds, tuple(excluded))


def prepare_stream_eligibility(left, right, settings=None, *, morale=True, elevations=(0.0, 0.0)):
    """Prepare exact initial ammo qualification for a series of horizontal distances.

    Keep unit, weapon, ammo and settings records unchanged while reusing the
    returned object. It does not create timers, paths or random state.
    """
    return _PreparedStreamEligibility((left, right), settings, morale, elevations)


def probe_stream_eligibility(left, right, distance, settings=None, *, morale=True, elevations=(0.0, 0.0)):
    """Test initial ammo eligibility without constructing timers, paths or random state."""
    if is_cqc_scenario((left, right), distance) and cqc_settings(settings):
        return StreamEligibility(0, _cqc_stock((left, right)), ())
    if _needs_contact((left, right)):
        return prepare_stream_eligibility(left, right, settings, morale=morale, elevations=elevations).probe(distance)
    distance = engagement_distance(left, right, distance, elevations=elevations)
    excluded = []
    eligible = []
    for side, (unit, opponent) in enumerate(((left, right), (right, left))):
        pool = Counter()
        usable = {r.key for _, rounds in _qualifying_rounds(unit, opponent, side, distance, settings, pool,
                                                           morale, excluded) for r in rounds}
        eligible.append(sum(pool[key] for key in usable))
    return StreamEligibility(distance, tuple(eligible), tuple(excluded))


def _next_frame_time(queue, launch_phase, current_launch, morale_state):
    """Discard stale launches before considering earlier recovery deadlines."""
    while queue:
        now, phase, _, item = queue[0]
        if phase != launch_phase or current_launch(item, now):
            break
        heappop(queue)
    else:
        return None
    for state in morale_state:
        if state.pressure:
            last_hit = _ticks(state.last_hit)
            next_recovery = _ticks(state.time) + 1_000_000
            now = min(now, last_hit + (next_recovery - last_hit) // 1_000_000 * 1_000_000)
    return now


def _record_battle_step(now, health, events, alive, morale_state, building_health,
                        frame_hp_loss, impact_contributions, collapse_contributions, record_details):
    """Project a completed simulation frame without changing its state."""
    contributions = ()
    if record_details:
        contributions = tuple(BattleHpLoss(source, victim, damage, 'impact')
                              for (source, victim), damage in impact_contributions.items()) + tuple(collapse_contributions)
    return BattleStep(now / 1_000_000, tuple(health), tuple(
        replace(event, count=total * event.count) for event, total in events.items()),
        tuple(map(len, alive)), tuple(state.pressure for state in morale_state), tuple(building_health),
        tuple(frame_hp_loss) if record_details else None, contributions)


def _contact_scene(units, distance, duration, settings, morale, elevations):
    dz = abs(engagement_height_difference(*units, elevations=elevations))
    sides = []
    for unit, target in zip(units, reversed(units)):
        airborne = target.armor.kind in ('helicopter', 'plane')
        optics = unit.optics_air if airborne else unit.optics_ground
        sight = cap_spotting_distance(unit.optics_ground, max(0, optics * target.stealth),
                                       unit.rules.spotting_caps, target_airborne=airborne)
        if not unit.require_contact:
            sight = 1e12
        windows = []
        for mount in unit.mounts:
            for ammo, stock in mount.ammunition:
                lo, hi = _ammo_range(ammo, target, unit.rules)
                if hi < dz or _range_exclusion(ammo, stock, lo, hi) is not None:
                    continue
                selected, _ = _evaluate_round(unit, target, 0, mount.weapon, ammo, _name(ammo),
                                              hi, hi, settings, morale, False)
                if selected is None and not supports_dps_target(ammo, target.armor):
                    continue
                windows.append((sqrt(max(0, lo * lo - dz * dz)), sqrt(max(0, hi * hi - dz * dz))))
        speed = unit.approach_speed if not unit.building else 0
        sides.append(ContactSide(sight, approach_speed=speed, firing_windows=tuple(windows)))
    return approach_to_contact(distance, *sides, max_elapsed=duration), sides


def simulate_battle(left, right, distance, duration, settings=None, *, seed=0, morale=True,
                    elevations=(0.0, 0.0), record_timeline=True, path_cache=None, diagnostics='off',
                    preparation_cache: BattlePreparationCache | None = None, use_cqc=True):
    """Run a stationary duel; diagnostics never enable recording if the timeline is disabled.

    Reuse a preparation_cache across trials with unchanged scenario records.
    """
    if diagnostics not in ('off', 'light', 'detailed'):
        raise ValueError('diagnostics must be off, light, or detailed')
    if use_cqc and is_cqc_scenario((left, right), distance) and (profile := cqc_settings(settings)):
        return simulate_cqc((left, right), duration, settings, profile, seed, morale, record_timeline, diagnostics)
    staging = 0.0
    contact_distance = None
    if _needs_contact((left, right)):
        contact, sides = _contact_scene((left, right), distance, duration, settings, morale, elevations)
        distance, staging = contact.distance, contact.elapsed
        contact_distance = distance if contact.reachable else None
        left, right = (replace(u, contact_blocked=u.require_contact and
                               (s.spotting_range == 0 or distance > s.spotting_range))
                       for u, s in zip((left, right), sides))
        duration -= staging
    observe = diagnostics != 'off'
    detailed = diagnostics == 'detailed'
    record_details = detailed and record_timeline
    opponent_hp_loss = [False, False] if observe else None
    aps_intercepts = [0, 0] if observe else None
    # Track structure contributors across the battle, not just on the collapse frame.
    opponent_structure = [False, False] if observe else None
    stations = (0.0, distance)
    units = (left, right)
    hull_bases = _hull_bases(units, elevations)
    health = [unit.health for unit in units]
    building_health = [unit.building.health if unit.building else 0.0 for unit in units]
    alive = [set(range(len(unit.members))) for unit in units]
    squad_widths = [unit.squad_width(len(members)) for unit, members in zip(units, alive)]
    roster = [sorted(indices, key=lambda i: (-unit.members[i], i))
              for unit, indices in zip(units, alive)]
    protection = [ProtectionState(unit.protection) for unit in units]
    air_stun = [AirStunState(u.armor.kind) if u.rules.air_stun and u.armor.kind in ('helicopter', 'plane') else None for u in units]
    flare_stock = [u.flares for u in units]
    flare_ready = [0, 0]
    def countermeasure_chance(target, base, resistance, seeker, stress, now):
        unit = units[target]
        rolls = FlareRerolls(cap=unit.rules.flare_reroll_cap)
        params = dict(ecm=unit.ecm, flare_effect=unit.flare_multiplier, stress=stress, seeker=seeker)
        initial = rolls.roll_chance(base, resistance, **params)
        if flare_stock[target] and now >= flare_ready[target]:
            flare_stock[target] -= 1
            flare_ready[target] = now + _ticks(unit.flare_cooldown)
            initial *= rolls.roll_chance(base, resistance, active_flares=1, **params)
        return initial
    morale_state = [MoraleState(unit.max_stress if morale else 0.0, unit.armor.kind == 'infantry', rules=unit.rules)
                    for unit in units]
    rng = Random(seed)
    collapse_rng = Random(seed ^ 0xC011A95E)
    component_enabled = tuple(unit.component_damage and unit.armor.kind == 'vehicle' for unit in units)
    component_levels = [[0] * 4 for _ in units]
    component_rng = Random(seed ^ 0xC2171CA1) if any(component_enabled) else None

    def modifiers_for(side):
        base = morale_state[side].modifiers
        return combat_modifiers(base, component_levels[side]) if component_enabled[side] else base
    queue, sequence = [], count()
    prepare, launch, reload_phase, intercept, missile_intercept, handoff, impact = range(7)
    busy = [set(), set()]
    released_after_step = []
    guidance_replans = []
    substep = 0

    def geometry(shell, target):
        shot = shell.shot
        offset, depth = shot.impact_offset(squad_widths[target])
        building = units[target].building if building_health[target] else None
        contact = offset == 0
        if shot.ground_offset is not None:
            lateral, raw_depth = shot.ground_offset
            if building:
                contact = abs(lateral) <= building.width / 2 and abs(raw_depth) <= building.length / 2
            if building or not contact:
                offset, depth = hypot(lateral, raw_depth), raw_depth
        return offset, depth, shell.round.direct_target and contact

    def center(side):
        obj = units[side].building if building_health[side] else units[side]
        return (0.0, stations[side], hull_bases[side] + obj.height / 2)

    def hitbox(side):
        obj = units[side].building if building_health[side] else units[side]
        squad = None if building_health[side] else squad_widths[side]
        width, length = squad or obj.width or 2.0, squad or obj.length or 2.0
        z = hull_bases[side]
        return Box((-width / 2, stations[side] - length / 2, z),
                   (width / 2, stations[side] + length / 2, z + (obj.height or 2.0)))

    def spatial_impact(shell, side):
        key = (bool(building_health[side]), squad_widths[side], bool(health[side]))
        if shell.impact_key != key:
            cached = shell.cached_path
            if cached is None:
                shell.impact_result = compute_spatial_impact(shell, side)
            else:
                cache_key = (side, shell.round.direct_target, key)
                if cache_key not in cached.impacts:
                    cached.impacts[cache_key] = compute_spatial_impact(shell, side)
                shell.impact_result = cached.impacts[cache_key]
            shell.impact_key = key
        return shell.impact_result

    def compute_spatial_impact(shell, side):
        solid = hitbox(side) if shell.round.direct_target else None
        seconds, point, contact = first_contact(shell.path, solid, elevations[side])
        ammo = shell.round.ammo
        fuse = projectile_fuse_radius(ammo)
        if (fuse and solid is not None and health[side] and not building_health[side]
                and ammo.get('TargetType') is not None and not ammo.get('OverflyHeight')):
            # Stationary equivalent of the native approaching-to-receding test.
            # The target envelope is added to the fuse radius, not the damage radius.
            near = proximity_pass(shell.path, center(side), fuse + units[side].blast_radius, before=seconds)
            if near is not None:
                return (*near, False, True)
        return seconds, point, contact, False

    def make_path(shell, side, target):
        direction = 1 if side == 0 else -1
        shot = shell.shot
        lateral, depth = shot.ground_offset or (0.0, 0.0)
        # Direct-fire scatter is vertical/lateral at the aim plane; indirect scatter is on the ground.
        direct_fire = shell.round.ammo.get('TrajectoryType') == 10
        if direct_fire:
            end = (0.0, stations[target], center(target)[2] if shell.round.direct_target else elevations[target])
            ground, spread = elevations[target], (lateral, depth)
        else:
            aimed = shell.round.direct_target and not shot.miss_distance
            end = (lateral, stations[target] + direction * depth,
                   center(target)[2] if aimed else elevations[target])
            ground, spread = None, (0.0, 0.0)
        start = center(side)
        ammo = shell.round.ammo
        if path_cache is not None and not (lateral or depth):
            # One cache per lineup and scenario; ammo records and settings remain fixed.
            key = (id(ammo), start, end, ground)
            cached = path_cache.get(key)
            if cached is None:
                path = spatial_path(ammo, start, end, settings, ground=ground, spread=spread)
                if len(path_cache) >= 128:
                    return path
                cached = path_cache[key] = _CachedPath(path)
            shell.cached_path = cached
            return cached.points
        return spatial_path(ammo, start, end, settings, ground=ground, spread=spread)

    def schedule(time, phase, item):
        heappush(queue, (time, phase, next(sequence), item))

    def schedule_fire(stream, when):
        if stream.ready != when:
            stream.ready = when
            stream.launch_revision += 1
            schedule(when, launch, (stream, stream.launch_revision))

    def current_launch(item, now):
        stream, revision = item
        return (stream.ready == now and stream.launch_revision == revision
                and stream.carrier_count(alive[stream.side]))

    def carrier_wait(stream, carriers, modifiers):
        reload_divisor = 1 if stream.squad_reload_override else carriers
        return max(stream.burst_left * modifiers.burst_gap / carriers,
                   stream.reload_left * modifiers.reload / reload_divisor if stream.reload_required else 0)

    def advance_fire(stream, now, carriers, modifiers):
        elapsed = now - stream.clock
        aim_elapsed = elapsed
        paused = stream.reload_paused()
        if not stream.owners:
            gate = max(carrier_wait(stream, carriers, modifiers), stream.shot_left)
            aim_elapsed = 0 if paused else max(0, elapsed - gate)
        stream.burst_left = max(0, stream.burst_left - elapsed * carriers / modifiers.burst_gap)
        if stream.cooling and stream.burst_left <= 0.5:
            stream.burst_left = 0
            stream.cooling = False
            stream.sample_burst_interval()
        if stream.owners:
            if not paused:
                stream.reload_work_this_step += (now - stream.reload_clock) * (1 if stream.squad_reload_override else carriers) / modifiers.reload
            stream.reload_clock = now
        elif not paused:
            stream.reload_left = max(0, stream.reload_left - elapsed * carriers / modifiers.reload)
        stream.shot_left = max(0, stream.shot_left - elapsed)
        stream.aim_left = max(0, stream.aim_left - aim_elapsed / modifiers.aim)
        stream.clock = now

    def plan_fixed_fire(stream, now, modifiers):
        stream.waiting_for_guidance = bool(stream.tracking_full() or stream.reload_paused())
        if stream.waiting_for_guidance:
            stream.ready = None
            return
        gate = max(carrier_wait(stream, 1, modifiers), stream.shot_left)
        schedule_fire(stream, now + round(gate + stream.aim_left * modifiers.aim))

    def release_guidance(shell, now):
        stream = shell.guidance
        if stream is None:
            return
        shell.guidance = None
        modifiers = modifiers_for(stream.side)
        carriers = stream.carrier_count(alive[stream.side])
        if carriers and not defeated:
            advance_fire(stream, now, carriers, modifiers)
        stream.active_guidance -= 1
        if stream.waiting_for_guidance and not defeated and carriers:
            guidance_replans.append(stream)

    def terminal_handoff(shell, stream, target):
        ammo = shell.round.ammo
        radius = ammo.get('MaxSeekerDistance') or 0
        if (ammo.get('Seeker') != 50 or not shell.round.direct_target or shell.shot.miss_distance
                or radius <= 0 or not shell.path):
            return None
        target_center = center(target)
        cached = shell.cached_path
        if cached is None:
            return compute_handoff(shell, stream, target_center, radius)
        key = (target_center, stream.vertical_launcher)
        if key not in cached.handoffs:
            cached.handoffs[key] = compute_handoff(shell, stream, target_center, radius)
        return cached.handoffs[key]

    def compute_handoff(shell, stream, target_center, radius):
        ammo = shell.round.ammo
        delay = ammo.get('AimStartDelay') or 0
        rotation = ('PreEgnitionRotationSpeed' if delay < 0.95 * (ammo.get('MainEngineIgnitionDelay') or 0)
                    else 'RotationSpeed')
        speed = ammo.get(rotation) or 0
        if speed <= 0:
            return None
        angle = 90 if stream.vertical_launcher else ammo.get('LaunchMarginAngle') or 0
        ready = max(0, delay + angle / speed)
        # Clip the path at seeker readiness, then check the 3-D acquisition radius.
        for i, ((t0, start), (t1, end)) in enumerate(zip(shell.path, shell.path[1:])):
            if t1 >= ready:
                if ready <= t0:
                    path = shell.path[i:]
                else:
                    point = mix(start, end, (ready - t0) / (t1 - t0))
                    path = ((ready, point), *shell.path[i + 1:])
                return sphere_entry_time(path, target_center, radius)
        return None

    def switch_ammo(stream):
        busy[stream.side].difference_update(stream.aimed)
        stream.aimed.clear()
        alternative = next((r for r in stream.rounds if pools[stream.side][r.key]), None)
        if alternative is not None:
            stream.selected, stream.fired = alternative, 0
            stream.reload_required = True
            stream.aim_left = alternative.aim
        return alternative is not None

    range_distance = _engagement_distance(units, hull_bases, distance)
    prep_args = (units, range_distance, settings, morale, detailed)
    if preparation_cache is None:
        sides, excluded = _prepare_battle(*prep_args)
        pools = [setup.stock for setup in sides]
    else:
        sides, excluded = preparation_cache._get(*prep_args)
        pools = [setup.stock.copy() for setup in sides]
    interceptor_ready = [{}, {}]

    def plan_projectile_defense(shell, now, flight):
        defender = 1 - shell.side
        unit = units[defender]
        if not unit.rules.projectile_hp or not flight or not health[defender]:
            return
        ammo = shell.round.ammo
        shell.projectile_health = ProjectileHealth.for_ammo(ammo, unit.rules.projectile_hp)
        if shell.projectile_health is None:
            return
        kind = {82: CRUISE_TARGET, 83: BALLISTIC_TARGET, 84: SEAD_TARGET}.get(
            ammo.get('TrajectoryType'), PROJECTILE_TARGET)
        arrival = (now + flight) / 1_000_000
        target_speed = range_distance / (flight / 1_000_000)
        for index, mount in enumerate(unit.mounts):
            if now < interceptor_ready[defender].get(index, 0):
                continue
            if mount.owners and not any(owner in alive[defender] for owner in mount.owners):
                continue
            for counter, _ in mount.ammunition:
                key = counter.get('Id', _name(counter))
                damage = counter.get('Damage') or 0
                if not pools[defender][key] or damage <= 0 or not can_engage_projectile(counter, kind):
                    continue
                speed = counter.get('MaxSpeed') or counter.get('MuzzleVelocity') or 0
                maximum = counter.get('LowAltRange') or counter.get('HighAltRange') or counter.get('GroundRange') or 0
                minimum = counter.get('MinimalRange') or 0
                aim = max(0, sum(effective_aim_times(mount.weapon, counter)) / 2)
                release = max(now / 1_000_000 + aim, arrival - maximum / target_speed) if target_speed else now / 1_000_000 + aim
                gap = max(0.0, (arrival - release) * target_speed)
                hit_at = plan_intercept(release, arrival, min(gap, maximum), speed,
                                        minimum_range=minimum, maximum_range=maximum, target_closing_speed=target_speed)
                if hit_at is None or _ticks(hit_at) >= now + flight:
                    continue
                cycle = firing_cycle(mount.weapon)
                interceptor_ready[defender][index] = _ticks(release + max(0.001, cycle.shot_interval, cycle.burst_interval, cycle.reload))
                schedule(_ticks(release), missile_intercept, (shell, mount.weapon, counter, key, _ticks(hit_at), False))
                break

    capacities = [pool.copy() for pool in pools]
    carried_ammo = tuple(setup.carried_ammo for setup in sides)
    eligible, shots = [setup.eligible for setup in sides], [0, 0]
    attack_keys = [{r.key for stream in setup.streams for r in stream.rounds} for setup in sides]
    fire_streams, squad_streams = [[], []], [[], []]
    for side, setup in enumerate(sides):
        streams = [stream.start(side, seed) for stream in setup.streams]
        fire_streams[side] = streams
        for stream in streams:
            if stream.owners:
                squad_streams[side].append(stream)
            else:
                plan_fixed_fire(stream, 0, modifiers_for(side))
    if any(squad_streams):
        schedule(0, prepare, None)

    def reloading_weapons(side, now):
        # Fixed mounts advance lazily. Project elapsed work without mutating the live clocks.
        names = []
        for stream in fire_streams[side]:
            if (not stream.reload_required or not health[side] or not stream.carrier_count(alive[side])
                    or not any(pools[side][r.key] for r in stream.rounds)):
                continue
            remaining = stream.reload_left
            if not stream.owners and not stream.reload_paused():
                remaining -= (now - stream.clock) / modifiers_for(side).reload
            if remaining > 0:
                names.append(stream.weapon)
        return tuple(names)

    def retime(side, now, previous, current, casualties=()):
        for stream in fire_streams[side]:
            if not stream.owners and stream.ready is None and not stream.waiting_for_guidance:
                continue
            losses = sum(owner in casualties for owner in stream.owners)
            if previous == current and not losses:
                continue
            carriers = stream.carrier_count(alive[side])
            if not carriers:
                continue
            advance_fire(stream, now, carriers + losses, previous)
            if not stream.owners:
                plan_fixed_fire(stream, now, current)

    def burst_pause(stream):
        rate = units[stream.side].rules.fa_reload.sniper_burst_multiplier(
            stream.weapon_id, range_distance, stream.selected.ammo.get('GroundRange'))
        return round(stream.burst_interval / rate) if rate != 1 else stream.burst_interval

    def prepare_squads(now):
        for side, streams in enumerate(squad_streams):
            modifiers = modifiers_for(side)
            window = _ticks(units[side].soldier_aim_window)
            for stream in streams:
                carriers = stream.carrier_count(alive[side])
                if not carriers:
                    continue
                advance_fire(stream, now, carriers, modifiers)
                if not pools[side][stream.selected.key] and not switch_ammo(stream):
                    continue
                if stream.reload_started:
                    # Native evacuation checks the live queue length after each dequeue.
                    for _ in range((len(stream.aimed) + 1) // 2):
                        busy[side].discard(stream.aimed.popleft())
                    continue
                scaled = carrier_wait(stream, carriers, modifiers)
                aim = stream.aim_left * modifiers.aim
                # The queue estimate uses the active state's work, not the final launch deadline.
                if aim:
                    remaining = aim
                elif stream.reload_required:
                    remaining = stream.reload_left * modifiers.reload
                else:
                    remaining = stream.burst_left * modifiers.burst_gap or stream.shot_left
                spacing = round(burst_pause(stream) * modifiers.burst_gap / carriers)
                if round(remaining) + spacing * len(stream.aimed) <= window:
                    for delta in range(1, len(stream.owners) + 1):
                        index = (stream.last_shooter + delta) % len(stream.owners)
                        owner = stream.owners[index]
                        if owner in alive[side] and owner not in busy[side]:
                            stream.last_shooter = index
                            stream.aimed.append(owner)
                            busy[side].add(owner)
                            break
                if (not stream.reload_required and not stream.tracking_full() and stream.aimed
                        and round(max(scaled, stream.shot_left) + aim) == 0):
                    schedule_fire(stream, now)

    def update_squad_reloads():
        for side, streams in enumerate(squad_streams):
            for stream in streams:
                work = stream.reload_work_this_step
                stream.reload_work_this_step = 0
                if not stream.carrier_count(alive[side]):
                    continue
                if stream.reload_required:
                    if not any(pools[side][r.key] for r in stream.rounds):
                        stream.reload_left = _ticks(stream.cycle.reload)
                        stream.reload_started = False
                        continue
                    # Native compares the old progress before this substep's increment.
                    if stream.reload_left <= 1e-6:
                        stream.reload_left = 0
                        stream.reload_required = stream.reload_started = False
                        continue
                    if stream.reload_paused():
                        continue
                    stream.reload_started |= work > 0
                # Keep the cooldown work for a possible later ammunition switch.
                stream.reload_left = max(0, stream.reload_left - work)

    limit = _ticks(duration)
    steps = []
    reason = 'exhausted' if queue else 'no_fire'
    end = 0
    defeated = False
    defeat_times = [None, None]
    while (now := _next_frame_time(queue, launch, current_launch, morale_state)) is not None:
        if now > limit:
            if not defeated:
                reason, end = 'timeout', limit
            break
        events = Counter() if record_timeline else None
        had_event = False
        squad_step = False
        damage_taken = [0.0, 0.0]
        opponent_damage = [False, False] if observe else None
        impact_contributions = Counter() if record_details else None
        frame_hp_loss = [0.0, 0.0] if record_details else None
        collapse_contributions = [] if record_details else None
        structure_taken = [0.0, 0.0]
        pressure_taken = [0.0, 0.0]
        critical_hits = ([], []) if component_rng is not None else None
        previous_levels = [state.level for state in morale_state]
        for side, state in enumerate(morale_state):
            previous = modifiers_for(side)
            state.advance(now / 1_000_000)
            retime(side, now, previous, modifiers_for(side))

        def log(kind, side, weapon='', name='', *, source=None, victim=None, **details):
            nonlocal had_event
            had_event = True
            if events is not None:
                if record_details:
                    details.update(source=source, victim=victim)
                events[BattleEvent(kind, side, weapon, name, **details)] += 1

        while queue and queue[0][0] == now:
            _, phase, _, item = heappop(queue)
            if phase == prepare:
                if not defeated:
                    squad_step = True
                    prepare_squads(now)
                    schedule(now, reload_phase, None)
                continue
            if phase == reload_phase:
                update_squad_reloads()
                continue
            if phase == launch:
                if defeated or not current_launch(item, now):
                    continue
                stream, _ = item
                side, target = stream.side, 1 - stream.side
                stun = air_stun[side]
                if stun is not None and stun.advance(now / 1_000_000):
                    schedule_fire(stream, max(now + 1, ceil(stun.until * 1_000_000)))
                    continue
                carriers = stream.carrier_count(alive[side])
                stream.ready = None
                selected = stream.selected
                modifiers = modifiers_for(side)
                pool = pools[side]
                advance_fire(stream, now, carriers, modifiers)
                if not pool[selected.key]:
                    if switch_ammo(stream) and not stream.owners:
                        plan_fixed_fire(stream, now, modifiers)
                    continue
                if stream.owners:
                    released_after_step.append((side, stream.aimed.popleft()))
                pool[selected.key] -= 1  # Claim on launch; aiming does not reserve stock.
                shots[side] += 1
                seeker_options = {}
                if units[target].rules.flare_reroll_cap is not None:
                    seeker_options['seeker_chance'] = lambda base, resistance, seeker: countermeasure_chance(
                        target, base, resistance, seeker, modifiers.accuracy, now)
                shot = projectile_shot(selected.ammo, range_distance, rng, accuracy_factor=modifiers.accuracy,
                                       **seeker_options,
                                       dispersion_factor=modifiers.dispersion, spatial=True,
                                       squad_target=bool(building_health[target]
                                                          or (selected.direct_target and squad_widths[target] is not None)))
                shell = _InFlight(side, stream.weapon, selected, shot, launch_time=now)
                if shot.spatial:
                    shell.path = make_path(shell, side, target)
                    seconds, _, _, _ = spatial_impact(shell, target)
                else:
                    seconds = shot.flight_time
                    offset, _, contact = geometry(shell, target)
                    obj = units[target].building if building_health[target] else units[target]
                    blast_distance = obj.blast_distance(offset)
                flight = max(0, _ticks(seconds))
                log('launch', side, stream.weapon, _name(selected.ammo), source=side,
                    flight_time=seconds, hit_chance=shot.hit_chance)
                schedule(now + flight, impact, shell)
                if units[target].rules.projectile_hp:
                    plan_projectile_defense(shell, now, flight)
                attempt = None
                if shell.path:
                    config = protection[target].config
                    if config and selected.ammo.get('CanBeIntercepted'):
                        target_center = center(target)
                        attempt = (shell.cached_path.protection_entry(target_center, config.range_m)
                                   if shell.cached_path is not None else
                                   sphere_entry_time(shell.path, target_center, config.range_m))
                elif (contact or offset == 0 or splash_factor(selected.ammo, blast_distance)
                      or (morale and _impact_stress(selected.ammo, blast_distance, False, 0, units[target]))):
                    attempt = protection[target].envelope_time(selected.ammo, distance, seconds)
                if attempt is not None and _ticks(attempt) <= flight:
                    schedule(now + max(0, _ticks(attempt)), intercept, shell)
                stream.fired = stream.fired % stream.cycle.magazine + 1
                cycle = stream.cycle
                # Independent gates can change which one limits the next shot.
                # Keep reload work even before it is required, in case shared stock runs out.
                within_burst = stream.fired % cycle.shots_per_burst != 0
                stream.shot_left = _ticks(cycle.shot_interval) if within_burst else 0
                stream.burst_left = 0 if within_burst else burst_pause(stream)
                stream.cooling = not within_burst
                if selected.direct_target and _requires_guidance(selected.ammo):
                    shell.guidance = stream
                    stream.active_guidance += 1
                    release = terminal_handoff(shell, stream, target)
                    if release is not None and _ticks(release) < flight:
                        schedule(now + _ticks(release), handoff, shell)
                stream.reload_left = _ticks(cycle.reload)
                stream.reload_required = stream.fired == cycle.magazine
                stream.aim_left = 0
                if stream.reload_required:
                    stream.fired = 0
                if not stream.owners and (pool[selected.key] or switch_ammo(stream)):
                    plan_fixed_fire(stream, now, modifiers)
                continue

            if phase == missile_intercept:
                incoming, weapon, counter, key, hit_at, released = item
                defender = 1 - incoming.side
                if incoming.intercepted or incoming.projectile_health is None or incoming.resolved:
                    continue
                if not released:
                    if not health[defender] or not pools[defender][key]:
                        continue
                    pools[defender][key] -= 1
                    shots[defender] += 1
                    if key not in attack_keys[defender]:
                        eligible[defender] += capacities[defender][key]
                        attack_keys[defender].add(key)
                    log('projectile_defense_fire', defender, _name(weapon), _name(counter), source=defender)
                    schedule(hit_at, missile_intercept, (incoming, weapon, counter, key, hit_at, True))
                elif incoming.projectile_health.hit(counter['Damage']):
                    incoming.intercepted = True
                    release_guidance(incoming, now)
                    log('projectile_destroyed', defender, _name(weapon), _name(counter), source=defender)
                else:
                    log('projectile_damaged', defender, _name(weapon), _name(counter), source=defender)
                continue

            shell = item
            side, target = shell.side, 1 - shell.side
            selected, shot = shell.round, shell.shot
            ammo = selected.ammo
            name = _name(ammo)
            if phase == intercept:
                if health[target] and protection[target].intercept(ammo, now / 1_000_000):
                    shell.intercepted = True
                    release_guidance(shell, now)
                    if observe:
                        aps_intercepts[target] += 1
                    log('intercept', side, shell.weapon, name, source=side, victim=target)
                continue
            if phase == handoff:
                if health[target] and not shell.intercepted:
                    release_guidance(shell, now)
                continue
            if shell.intercepted:
                continue
            fused = False
            if shell.path:
                seconds, point, contact, fused = spatial_impact(shell, target)
                arrival = shell.launch_time + max(0, _ticks(seconds))
                if arrival > now:
                    schedule(arrival, impact, shell)
                    continue
                offset = hypot(point[0], point[1] - stations[target])
            else:
                offset, depth, contact = geometry(shell, target)
                raw = shot.ground_offset
                lateral, raw_depth = raw if raw is not None else (sqrt(max(0.0, offset**2 - depth**2)), depth)
                point = (lateral, stations[target] + (1 if side == 0 else -1) * raw_depth,
                         center(target)[2] if contact and units[target].flight_height else elevations[target])
            release_guidance(shell, now)
            if fused:
                log('proximity_burst', side, shell.weapon, name, source=side, victim=target,
                    offset=offset, impact_point=point)
            shell.resolved = True
            overpressure = ammo.get('OverpressureRadius') or 0.0
            for victim, hit in ((target, contact), (side, False)):
                center_offset = hypot(point[0], point[1] - stations[victim])
                if not shell.path and victim == target:
                    center_offset = offset
                obj = units[victim]
                building = obj.building if building_health[victim] else None
                if not health[victim] and building is None:
                    continue
                radius = hypot(building.width, building.length) / 2 if building else obj.blast_radius
                if not shell.path and victim == target and hit and not building:
                    d = obj.blast_distance(center_offset, point[2] - elevations[victim])
                else:
                    d = effective_distance(point, center(victim), radius)
                health_factor = 1.0 if hit else splash_factor(ammo, d)
                pressured = not building and ((hit and overpressure > 0) or d < overpressure)
                top = bool(ammo.get('TopArmorAttack') or pressured)
                damage = (selected.top_direct if top else selected.damage) if hit else (
                    (selected.top_area if top else selected.area)[victim] * health_factor)
                blended_armor = False
                if (pressured and _freedom_overpressure(ammo, obj)
                        and (hit or health_factor > 0 and (selected.direct_target or (ammo.get('TargetType') or 0) & 1))):
                    round_ammo = ammo if hit else dict(ammo, TargetType=None)
                    maximum = _ammo_range(ammo, units[target], units[side].rules)[1]
                    if obj.rules.fa_build == FA_0914_BUILD:
                        # The managed hook reconstructs distance from damage before
                        # armor and cover. A full-strength hit keeps the top basis.
                        original = dps_damage(round_ammo, obj.top_armor or obj.armor, settings,
                                              distance=range_distance, max_range=maximum)
                        incoming = original.base * (1 if original.falloff is None else original.falloff) * health_factor
                        radius = ammo['HealthAOERadius']
                        pressure_distance = max(0.0, 1.0 - min(1.0, incoming / ammo['Damage'])) * radius
                        if pressure_distance >= overpressure:
                            damage = original.effective * health_factor
                        elif pressure_distance > .001 and original.effective > 0 and obj.top_armor is not None:
                            blended_armor = True
                    else:
                        pressure_distance = d
                        blended_armor = True
                    if blended_armor:
                        ratio = min(1.0, max(0.0, pressure_distance / overpressure))
                        weight = 0.1 + 0.9 * (1.0 - ratio) ** 2
                        damage = _freedom_hit(round_ammo, obj, settings, range_distance, maximum,
                                              top_weight=weight).effective * health_factor
                protection_factor = 1.0
                if building:
                    structural = max(0.0, selected.structure_damage * health_factor - building.damage_threshold)
                    if structural:
                        structure_taken[victim] += structural
                        if observe and side != victim:
                            opponent_structure[victim] = True
                        log('building_hit', victim, shell.weapon, name, source=side, victim=victim,
                            damage=structural, offset=center_offset, impact_point=point)
                    protection_factor = building_damage_taken(ammo, obj.rules, len(alive[victim]),
                                                              building.protection)
                if not health[victim]:
                    continue
                damage *= protection_factor
                stun = air_stun[victim]
                # Splash routing through AirStun.RealHit has not been established.
                if stun is not None and hit and damage > 0:
                    before = stun.advance(now / 1_000_000)
                    loss = min(damage, max(0, health[victim] - damage_taken[victim]))
                    if stun.register_hit(now / 1_000_000, loss, ammo.get('Damage') or 0,
                                         target_type=ammo.get('TargetType') or 0) and not before:
                        log('air_stunned', victim, source=side, victim=victim)
                gain = (_impact_stress(ammo, d, hit, 0.0, obj) * protection_factor
                        + damage / obj.health * obj.max_stress) if morale else 0.0
                damage_taken[victim] += damage
                # The game's critical queue admits health-impact events before armor reduction;
                # the armor-adjusted damage supplies the loss rate, not the admission flag.
                if (component_enabled[victim] and health_factor > 0
                        and (hit or shell.round.direct_target or (ammo.get('TargetType') or 0) & 1)):
                    critical_hits[victim].append((side, shell.weapon, name, damage, ammo.get('CriticMultiplier') or 0.0))
                if observe and damage > 0:
                    if side != victim:
                        opponent_damage[victim] = True
                    if record_details:
                        impact_contributions[side, victim] += damage
                pressure_taken[victim] += gain
                if victim == target or damage or gain:
                    kind = ('friendly_splash' if victim == side else 'hit' if hit and damage else
                            'splash' if damage else 'suppression' if gain else 'miss')
                    log(kind, side, shell.weapon, name, source=side, victim=victim,
                        damage=damage, offset=center_offset, stress_gain=gain,
                        overpressure=pressured and damage > 0, blended_armor=blended_armor and damage > 0,
                        impact_point=point)

        for side, unit in enumerate(units):
            state = morale_state[side]
            previous = modifiers_for(side)
            state.add(pressure_taken[side])
            dead = ()
            old_health = health[side]
            impact_only_health = None
            if state.level != previous_levels[side] and old_health > damage_taken[side]:
                log(('calm', 'shocked', 'panicked')[state.level], side, victim=side)
            if building_health[side]:
                building_health[side] = max(0.0, building_health[side] - structure_taken[side])
                if not building_health[side]:
                    log('building_destroyed', side, victim=side)
                    if alive[side]:
                        remaining_hp = max(0.0, old_health - damage_taken[side])
                        hp_per_member = unit.health / len(unit.members)
                        remaining = min(len(alive[side]), ceil(remaining_hp / hp_per_member - 1e-10))
                        collapse_percent = unit.building.collapse_percent
                        if collapse_percent is None:
                            collapse_percent = unit.rules.building_collapse_percent
                        if collapse_percent is None:
                            collapse_percent = 60.0
                        killed = sum(collapse_rng.random() * 100 < collapse_percent for _ in range(remaining))
                        if observe and killed:
                            impact_only_health = _after_damage(old_health, damage_taken[side])
                        damage_taken[side] += killed * hp_per_member
            health[side] = _after_damage(old_health, damage_taken[side])
            if observe:
                loss = max(0.0, old_health - health[side])
                collapse_loss = (max(0.0, impact_only_health - health[side])
                                 if impact_only_health is not None else 0.0)
                if ((loss and opponent_damage[side]) or (collapse_loss and opponent_structure[side])):
                    opponent_hp_loss[1 - side] = True
                if record_details:
                    frame_hp_loss[side] = loss
                    if collapse_loss:
                        collapse_contributions.append(BattleHpLoss(None, side, collapse_loss, 'collapse'))
            if alive[side]:
                surviving = max(int(health[side] > 0), ceil(health[side] * len(unit.members) / unit.health - 1e-10))
                losses = len(alive[side]) - surviving
                if losses > 0:
                    dead = [member for member in roster[side] if member in alive[side]][:losses]
                    alive[side].difference_update(dead)
                    # Clamp the shared pool to living carriers' capacity plus fixed mounts.
                    # Rounds already spent count toward any reduction; no second debit.
                    lost_capacity = Counter()
                    for member in dead:
                        lost_capacity.update(carried_ammo[side][member])
                    for key, quantity in lost_capacity.items():
                        capacities[side][key] -= quantity
                        pools[side][key] = min(pools[side][key], capacities[side][key])
                    squad_widths[side] = unit.squad_width(len(alive[side]))
                    for stream in squad_streams[side]:
                        if not any(owner in dead for owner in stream.owners):
                            continue
                        stream.aimed = deque(owner for owner in stream.aimed if owner in alive[side])
                    busy[side].difference_update(dead)
                    log('casualty', side, count=losses, victim=side)
            if health[side]:
                if component_enabled[side]:
                    for source, weapon, name, damage, multiplier in critical_hits[side]:
                        for component, severity in apply_critical_hit(component_levels[side], damage / unit.health,
                                                                      multiplier, component_rng):
                            log('component_damage', side, weapon, name, source=source, victim=side,
                                component=component, severity=severity)
                retime(side, now, previous, modifiers_for(side), dead)
        # Guidance release can make a mount ready now. Apply this only after
        # the current impacts and morale changes have been committed.
        if all(health):
            for stream in guidance_replans:
                plan_fixed_fire(stream, now, modifiers_for(stream.side))
        guidance_replans.clear()
        if squad_step:
            # Effects run after the combat pass. No new shooter can claim this
            # soldier during the Move phase that already ran for this step.
            for side, owner in released_after_step:
                busy[side].discard(owner)
            released_after_step.clear()
            if all(health) and any(
                stream.carrier_count(alive[side]) and any(pools[side][r.key] for r in stream.rounds)
                for side, streams in enumerate(squad_streams) for stream in streams
            ):
                substep += 1
                # One nominal simulation substep per effects pass in this stationary duel.
                schedule(round(substep * 1_000_000 / 30), prepare, None)
        if had_event:
            end = now
            if events is not None:
                frame = _record_battle_step(now, health, events, alive, morale_state, building_health,
                                            frame_hp_loss, impact_contributions, collapse_contributions,
                                            record_details)
                if record_details:
                    frame = replace(frame, reloading=tuple(reloading_weapons(side, now) for side in (0, 1)),
                                    stun_seconds=tuple(max(0.0, stun.until - frame.time) if stun else 0.0
                                                       for stun in air_stun))
                steps.append(frame)
        if not all(health):
            # A previously fired projectile may still land after its launcher's death.
            for side, hp in enumerate(health):
                if not hp and defeat_times[side] is None:
                    defeat_times[side] = now / 1_000_000 + staging
            if not any(health):
                break
            defeated = True
            # Retain in-flight shots, even if the unit which launched them is now destroyed.
            if not any(phase == impact and not shell.intercepted and
                       (health[1 - shell.side] or (health[shell.side] and shell.round.area[shell.side] > 0))
                       for _, phase, _, shell in queue):
                break
    winner = None
    if not all(health):
        reason = 'eliminated' if any(health) else 'mutual'
        winner = (0 if health[0] else 1) if any(health) else None
    for state in morale_state:
        if state.time < end / 1_000_000:
            state.advance(end / 1_000_000)
    report = BattleDiagnostics(tuple(opponent_hp_loss), tuple(aps_intercepts), excluded) if observe else None
    if staging:
        steps = [replace(step, time=step.time + staging) for step in steps]
    return BattleResult(reason, winner, end / 1_000_000 + staging, tuple(health), tuple(steps), tuple(eligible), tuple(shots),
                        tuple(map(len, alive)), tuple(state.remaining_charges for state in protection),
                        tuple(state.pressure for state in morale_state), tuple(building_health), report,
                        tuple(map(tuple, component_levels)), staging, contact_distance, tuple(defeat_times))
