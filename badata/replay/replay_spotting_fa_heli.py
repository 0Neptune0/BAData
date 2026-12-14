"""Verified Freedom Arrow helicopter target optics overrides (not weapon ranges)."""
from math import isfinite


_SENSOR_FIELDS = ('OpticsGround', 'OpticsLowAltitude', 'OpticsHighAltitude')
_RADAR_FIELDS = ('RadarLowAltOpticsModifier', 'RadarHighAltOpticsModifier',
                 'RadarLowAltWeaponRangeModifier', 'RadarHighAltWeaponRangeModifier', 'RadarSwitchCooldown')


def _signature(row, fields):
    values = tuple(row.get(key) for key in fields)
    if all(type(v) in (int, float) and isfinite(v) and v >= 0 for v in values):
        return values
    return None


def _index(rows, fields, value_key, *, radar=False):
    result = {}
    if not isinstance(rows, list) or not rows:
        raise ValueError('Missing FA helicopter optics rows')
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError('Invalid FA helicopter optics row')
        key = _signature(row, fields)
        value = row.get(value_key)
        if radar:
            static = row.get('static')
            if key is not None and type(static) is bool:
                key += (static,)
            else:
                key = None
        if (key is None or type(value) not in (float, int) or not isfinite(value)
                or value < 0 or (radar and value < 1) or result.get(key, value) != value):
            raise ValueError('Invalid or conflicting FA helicopter optics row')
        result[key] = value
    return result


def build_helicopter_optics_resolver(config, tables):
    sensor_values = _index(config.get('sensors'), ('ground', 'low', 'high'), 'helicopterOptics')
    radar_values = _index(config.get('radar'), ('lowAltOptics', 'highAltOptics', 'lowAltRange',
                                               'highAltRange', 'switchCooldown'),
                          'helicopterOpticsMultiplier', radar=True)
    sensors = {row['Id']: row for row in tables['Sensors']}
    abilities = {row['Id']: row for row in tables['Abilities']}

    def resolve(profile):
        if profile in cache:
            return cache[profile]
        optics = set()
        for sid in profile.sensor_ids:
            key = _signature(sensors[sid], _SENSOR_FIELDS)
            override = sensor_values.get(key)
            optics.add(override if key is not None and key[1] > 0 and override is not None and override > 0
                       else profile.optics[1])
        if not optics:
            optics.add(profile.optics[1])
        enabled_radar = set()
        if profile.radar_possible is not None:
            for aid in profile.radar_ability_ids:
                ability = abilities[aid]
                signature = _signature(ability, _RADAR_FIELDS)
                static = ability.get('IsRadarStatic')
                key = (*signature, static) if signature is not None and type(static) is bool else None
                enabled_radar.add(radar_values.get(key, profile.radar_possible[0]))
        # Keep vanilla fallback only for an unmatched signature; don't pick a
        # winner if multiple resolved components give different overrides.
        result = (next(iter(optics)) if len(optics) == 1 else None,
                  next(iter(enabled_radar)) if len(enabled_radar) == 1 else None)
        cache[profile] = result
        return result

    cache = {}
    return resolve
