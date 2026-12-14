"""Death-to-repurchase delay from the active Broken Arrow database profile."""
import math


UNAVAILABLE = None
DISABLED = -1


def configured_ammo(dm, unit_id, options, *, include_squad=False):
    """Yield stock records per mount, retaining duplicate turret slots."""
    relations = dm.relation_maps
    turrets = dm.id_maps.get('Turrets', {})
    slots = []
    for link in sorted(relations['unit_turret'].get(unit_id, []), key=lambda link: link['Order']):
        turret = turrets.get(link['TurretId'])
        if turret is None:
            return None
        if turret.get('IsDefault'):
            slots.append(link['TurretId'])
    for index in range(21):
        field = f'Turret{index}Id'
        turret_id = next((opt[field] for opt in options if opt.get(field)), None)
        if turret_id is not None:
            if index < len(slots):
                slots[index] = turret_id
            else:
                slots.append(turret_id)

    if 'WeaponAmmunitions' not in dm.raw_data:
        return None
    weapons = []
    for turret_id in slots:
        if turret_id not in turrets:
            return None
        weapons.extend(link['WeaponId'] for link in relations['turret_weapon'].get(turret_id, []))
    if include_squad:
        weapons.extend(dict.fromkeys(r['WeaponId'] for r in relations['unit_squad_weapon'].get(unit_id, [])))
    load = []
    for mount, weapon_id in enumerate(weapons):
        for row in dm.get_weapon_ammunitions(weapon_id):
            if row.get('UnitId') != unit_id:
                continue
            ammo = dm.id_maps.get('Ammunitions', {}).get(row['AmmunitionId'], {})
            count = row.get('Quantity')
            if count is None or ammo.get('ResupplyTime') is None:
                return None
            if count > 0:
                load.append((mount, weapon_id, ammo, count))
    return load


def aircraft_ammo_load(dm, unit_id, options):
    load = configured_ammo(dm, unit_id, options)
    return None if load is None else [(count, ammo['ResupplyTime']) for _, _, ammo, count in load]


def death_cooldown(dm, unit, options, cost, refund, resurrect):
    """Seconds, DISABLED for an excluded unit, or None for incomplete data."""
    category = unit.get('CategoryType')
    cfg = dm.unit_common_configs.get('GameConfig', {}).get('fields', {})
    if (category == 4 and unit.get('Type') == 2) or cfg.get('ResurrectionEnabled') == 0:
        return DISABLED
    if category is None or 'ResurrectionEnabled' not in cfg:
        return UNAVAILABLE
    try:
        if category != 6:
            seconds = cfg['ResurrectDelayFloor'] + cost * cfg['ResurrectDelayMultiplier'] + resurrect
        else:
            load = aircraft_ammo_load(dm, unit['Id'], options)
            if load is None:
                return UNAVAILABLE
            exponent = cfg['PlanesRefundAmmoCoeff_P']
            ammo = cfg['PlanesRefundAmmoCoeff_K'] * sum(n * t ** exponent for n, t in load) ** (1 / exponent)
            seconds = cfg['PlanesRefundFloor'] + ammo
            if cfg['PlanesDeathIsMultiplierOfRefund']:
                seconds = (seconds + refund) * cfg['PlanesDeathRefundMultiplier']
            else:
                seconds += cost * cfg['PlanesRefundHPMultiplier'] + cfg['PlanesDeathPenalty']
            seconds += resurrect
    except (KeyError, ValueError, ZeroDivisionError, OverflowError):
        return UNAVAILABLE
    return min(3.4028234663852886e38, max(1, seconds)) if math.isfinite(seconds) else UNAVAILABLE


def recovery_cooldown(dm, unit, cost, refund_modifier, health_fraction, missing, *,
                      has_cargo=False, cargo_weight=0, need_refund=False):
    """Estimate active recovery from (mount, weapon ID, ammo record, missing rounds) rows.

    Returns seconds, DISABLED for a skipped unit, or None if required data is missing.
    """
    cfg = dm.unit_common_configs.get('GameConfig', {}).get('fields', {})
    supply = dm.unit_common_configs.get('SupplyConfig', {}).get('fields', {})
    category = unit.get('CategoryType')
    if (category == 4 and unit.get('Type') == 2) or (has_cargo and cfg.get('ResurrectionEnabled') == 0):
        return DISABLED
    try:
        if has_cargo and 'ResurrectionEnabled' not in cfg:
            return None
        if category == 6:
            exponent = cfg['PlanesRefundAmmoCoeff_P']
            ammo_time = cfg['PlanesRefundAmmoCoeff_K'] * sum(
                n * a['ResupplyTime'] ** exponent for _, _, a, n in missing if n) ** (1 / exponent)
            seconds = (cfg['PlanesRefundFloor'] + cost * (1 - health_fraction)
                       * cfg['PlanesRefundHPMultiplier'] + ammo_time)
        elif category is not None:
            refund = 0
            if not has_cargo or need_refund:
                # The refund loop visits the first instance of each weapon ID.
                first_mount = {}
                ammo_cost = sum(n * ammo['SupplyCost'] for mount, weapon, ammo, n in missing
                                if first_mount.setdefault(weapon, mount) == mount and n)
                exchange = supply['SupplyValueBought'] / supply['SupplyExchangeRate']
                refund = (cost * (1 - (1 - health_fraction) * cfg['HealthCostMultiplier'])
                          - ammo_cost * exchange * supply['AmmoCostMultiplier']) * cfg['RefundMultiplier']
                refund = min(cost * cfg['MaximumRefundPercent'] / 100,
                             max(cost * cfg['MinimumRefundPercent'] / 100, refund))
                if has_cargo and cargo_weight > 0:
                    refund += cargo_weight * exchange
            by_ammo = {}
            for _, _, ammo, count in missing:
                if count:
                    ammo_id = ammo['Id']
                    by_ammo[ammo_id] = by_ammo.get(ammo_id, 0) + count * ammo['ResupplyTime']
            seconds = max(cfg['RepurchaseDelayFloor'] + (cost - refund) * cfg['RepurchaseDelayMultiplier'],
                          max(by_ammo.values(), default=0) * cfg['RefundLostAmmoTimeMultiplier'])
        else:
            return None
        seconds += refund_modifier
    except (KeyError, ValueError, ZeroDivisionError, OverflowError):
        return None
    return min(3.4028234663852886e38, max(1, seconds)) if math.isfinite(seconds) else None
