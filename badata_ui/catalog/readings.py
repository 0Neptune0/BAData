"""Display policies shared by the index and the active equipment dossier."""
from badata.battle.armor_mechanics import ARMOR_HEAT, ARMOR_KINETIC, armor_targeted
from badata.battle.trajectory_preview import BOMB_TYPES, MISSILE_TYPES
from badata_ui.catalog.unit.profiles import display, local, number


UNIT = {
    'hp': ('生命值', 'HP'), 'ke': ('正面抗穿', 'Front KE'), 'heat': ('正面抗破', 'Front HEAT'),
    'pen': ('远端穿深', 'Far pen.'), 'slots': ('载员容量', 'Seats'), 'speed': ('越野速度', 'Off-road'),
    'members': ('编制人数', 'Squad size'), 'stealth': ('隐蔽能力', 'Stealth'), 'optics': ('地面侦察', 'Ground optics'),
    'air_optics': ('高空侦察', 'Air optics'), 'flight': ('飞行速度', 'Speed'),
    'air_rounds': ('防空备弹', 'AA rounds'),
    'mounts': ('武器种类', 'Weapons'), 'aps': ('主动防护', 'APS'), 'decoys': ('诱饵', 'Decoys'),
    'supply': ('补给点数', 'Supplies'), 'salvo': ('最大连射数', 'Max burst'), 'area': ('杀伤半径', 'Blast radius'),
    'ground': ('对地射程', 'Ground range'), 'low': ('对低空射程', 'Low-alt range'), 'high': ('对高空射程', 'High-alt range'),
}
WEAPON = {
    'aim': ('瞄准时间', 'Aim time'), 'reload': ('装填时间', 'Reload time'), 'mag': ('弹匣容量', 'Magazine'),
    'types': ('适配弹种数', 'Ammo types'), 'burst': ('爆发 DPS', 'Burst DPS'),
    'sustained': ('持续 DPS', 'Sustained DPS'), 'shots': ('连射发数', 'Burst size'),
    'interval': ('射击间隔', 'Shot interval'), 'tracking': ('跟踪目标数', 'Tracked targets'),
}
AMMO = {
    'damage': ('基础伤害', 'Damage'), 'near': ('近端穿深', 'Near pen.'), 'pen': UNIT['pen'],
    'area': UNIT['area'], 'ground': UNIT['ground'], 'low': UNIT['low'], 'high': UNIT['high'],
    'min': ('最小射程', 'Min range'), 'speed': ('初速', 'Muzzle velocity'), 'max': ('最大速度', 'Max speed'),
    'stress': ('压力伤害', 'Stress'), 'supply': ('补给消耗', 'Supply'),
    'smoke': ('烟幕半径', 'Smoke radius'), 'duration': ('烟幕时长', 'Smoke duration'),
}
FIELDS = {'Units': UNIT, 'Weapons': WEAPON, 'Ammunitions': AMMO}


# Field keys are scoped to their table. Unit speed and muzzle velocity use different scales.
DISTANCE = dict.fromkeys(('ground', 'low', 'high', 'area'), 'm')
SUFFIXES = {
    'Units': DISTANCE,
    'Weapons': dict.fromkeys(('aim', 'reload', 'interval'), 's'),
    'Ammunitions': dict(DISTANCE, min='m', smoke='m', duration='s', speed='m/s', max='m/s'),
}


def reading_value(table, key, value):
    text = value if isinstance(value, str) else display(value)
    suffix = SUFFIXES[table].get(key)
    return f'{text} {suffix}' if suffix and text not in ('—', '') else text


def name_of(record):
    return record.get('HUDName') or record.get('Name') or f"#{record.get('Id')}"


def unit_keys(unit):
    kind, role = unit.get('Type'), unit.get('Role')
    if kind == 2:
        return 'members stealth pen optics ground hp'
    if kind in (8, 16):
        return 'flight decoys mounts high low ground air_optics hp'
    if role == 11:
        return 'ke heat pen ground aps hp speed'
    if role in (10, 12):
        return 'slots ke pen ground speed optics'
    if role in (15, 16):
        return 'low high air_rounds air_optics ground mounts speed'
    if role in (130, 131, 132, 133):
        return 'ground area salvo speed hp'
    if role == 14:
        return 'supply speed slots hp ke'
    if role == 13 or unit.get('CategoryType') == 0:
        return 'optics stealth speed air_optics ground flight'
    return 'hp ground optics speed mounts'


def ammo_keys(ammo):
    kind = ammo.get('TrajectoryType')
    if ammo.get('GenerateSmoke'):
        return 'smoke duration ground supply'
    if kind in MISSILE_TYPES:
        if (ammo.get('HighAltRange') or 0) > 0 or (ammo.get('LowAltRange') or 0) > 0:
            return 'low high max ground damage min'
        return 'ground pen max min damage area'
    if kind in BOMB_TYPES or kind in (20, 30, 40):
        return 'damage area ground stress supply'
    if armor_targeted(ammo) == ARMOR_KINETIC:
        return 'near pen ground damage speed'
    if armor_targeted(ammo) == ARMOR_HEAT and 'HEAT' in name_of(ammo).upper():
        return 'pen damage area ground speed'
    if (ammo.get('HealthAOERadius') or 0) > 0:
        return 'damage area ground pen stress'
    return 'damage ground pen low high'


def ammo_values(ammo):
    fields = {
        'damage': 'Damage', 'near': 'PenetrationAtMinRange', 'pen': 'PenetrationAtGroundRange',
        'area': 'HealthAOERadius', 'ground': 'GroundRange', 'low': 'LowAltRange', 'high': 'HighAltRange',
        'min': 'MinimalRange', 'speed': 'MuzzleVelocity', 'max': 'MaxSpeed', 'stress': 'StressDamage',
        'supply': 'SupplyCost', 'smoke': 'SmokeRadius', 'duration': 'SmokeDuration',
    }
    return {key: number(ammo.get(field)) for key, field in fields.items()}


def bounds(row, key, fallback=None):
    lo, hi = [number(row.get(key + suffix, row.get(fallback))) for suffix in ('Min', 'Max')]
    if lo is None or hi is None:
        return '—'
    return display(lo) if lo == hi else f'{display(lo)}–{display(hi)}'


def weapon_values(weapon, count):
    return dict(aim=bounds(weapon, 'AimTime'), reload=bounds(weapon, 'MagazineReloadTime', 'ReloadTime'),
                mag=number(weapon.get('MagazineSize')), types=count,
                shots=bounds(weapon, 'ShotsPerBurst', 'ShotsPerBurst'),
                interval=number(weapon.get('TimeBetweenShotsInBurst')),
                tracking=number(weapon.get('MultiTargetTracking')))


def readings(table, values, order, custom=(), limit=3):
    fields = FIELDS[table]
    keys = [k for k in custom if k in fields]
    if not keys:
        keys = [k for k in order.split() if values.get(k) not in (None, '—')]
    result = []
    for key in keys[:limit]:
        v = values.get(key)
        result.append((local(*fields[key]), reading_value(table, key, v)))
    return result


def mount_quantities(dm, wid, unit_id):
    """Magazine size, number of mounts and ammunition allocation are different quantities."""
    groups = {}
    for row in dm.get_weapon_ammunitions(wid):
        if row.get('UnitId') not in (None, unit_id):
            continue
        aid = row.get('AmmunitionId')
        groups.setdefault(aid, []).append(number(row.get('Quantity')))
    return {aid: sum(group) if all(v is not None and v >= 0 for v in group) else None
            for aid, group in groups.items()}


def target_text(dm):
    from badata.battle.dps_mechanics import DEFAULT_DPS_TARGET
    target = getattr(dm, 'dps_target', DEFAULT_DPS_TARGET)
    kind = {'infantry': local('步兵', 'Infantry'), 'vehicle': local('载具', 'Vehicle'),
            'helicopter': local('直升机', 'Helicopter')}.get(target.kind, target.kind)
    armor = (f'KE {target.kinetic:g} / HEAT {target.chemical:g}' if target.armor is None
             else local('装甲 ', 'Armor ') + display(target.armor))
    return f'{kind} · {display(target.distance)} m · {armor} · ' + local('掩体 ', 'Cover ') + f'{target.cover_reduction:g}%'
