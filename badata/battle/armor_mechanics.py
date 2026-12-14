"""Armor and penetration rules from the native BattleSystemHelpers routines."""

ARMOR_BYPASS = 0
ARMOR_KINETIC = 1
ARMOR_HEAT = 2
FLOAT32_MAX = 3.4028234663852886e38

# Verified default profile, used when no battle settings resource is available.
ARMOR_SETTINGS = {
    "ARMOR_PENETRATION_EFFECTIVENESS": 1.0,
    "MINIMAL_DAMAGE_COEFFICIENT": 0.1,
    "HE_ARMOR_EFFECTIVENESS": 1.0,
    "HEAT_CURVE_COEFFICIENT": 2.0,
}


def armor_targeted(ammo):
    return ammo.get("ArmorTargeted") or ARMOR_BYPASS


def armor_for_ammo(ammo, kinetic, chemical):
    return kinetic if armor_targeted(ammo) == ARMOR_KINETIC else chemical


def first_positive_range(ammo):
    return next((ammo[key] for key in ("GroundRange", "LowAltRange", "HighAltRange")
                 if (ammo.get(key) or 0) > 0), 0.0)


def penetration_at_distance(ammo, distance):
    target = armor_targeted(ammo)
    if target == ARMOR_BYPASS:
        return FLOAT32_MAX
    ground = ammo.get("PenetrationAtGroundRange") or 0.0
    if target != ARMOR_KINETIC:
        return min(max(ground, 0.0), FLOAT32_MAX)

    near = ammo.get("PenetrationAtMinRange") or 0.0
    span = (first_positive_range(ammo) or 1000.0) - (ammo.get("MinimalRange") or 0.0)
    delta = near - ground
    if span == 0:
        # The native division can produce NaN or infinity. Keep undefined values
        # off the plot; positive infinity still saturates to the native upper bound.
        return FLOAT32_MAX if delta < 0 and distance > 0 else 0.0
    result = near - (delta / span) * distance
    return min(max(result, 0.0), FLOAT32_MAX)


def heat_damage_multiplier(penetration, armor, effectiveness=1.0, exponent=2.0):
    # For graphing, an undefined zero/zero hit contributes no damage.
    # Normalize before exponentiation to handle very large finite armor inputs.
    if exponent < 0:
        penetration, armor = armor, penetration
        exponent = -exponent
    scale = max(penetration, armor)
    if scale == 0 and exponent > 0:
        return 0.0
    p = (penetration / scale) ** exponent if scale else 1.0
    a = (armor / scale) ** exponent if scale else 1.0
    denominator = p + effectiveness * a
    return p / denominator if denominator else 0.0


def damage_multiplier(ammo, distance, armor, settings=None, *, force_heat=False):
    target = armor_targeted(ammo)
    if target == ARMOR_BYPASS:
        return 1.0
    armor = max(0.0, armor)
    pen = penetration_at_distance(ammo, distance)
    settings = settings or ARMOR_SETTINGS
    if target == ARMOR_HEAT or force_heat:
        return heat_damage_multiplier(pen, armor, settings["HE_ARMOR_EFFECTIVENESS"],
                                      settings["HEAT_CURVE_COEFFICIENT"])
    if pen >= armor:
        return 1.0
    if pen <= 0:
        return 0.0
    c = settings["ARMOR_PENETRATION_EFFECTIVENESS"]
    if c == 0:
        return 0.0
    value = 1 + ((pen - armor) / pen) / c
    floor = settings["MINIMAL_DAMAGE_COEFFICIENT"]
    return floor if 0 < value < floor else max(0.0, value)
