"""Stock loadout profiles for replay spotting estimates."""
from collections import defaultdict
from dataclasses import dataclass
from math import isfinite


@dataclass(frozen=True, slots=True)
class AirSpottingProfile:
    aircraft: str | None
    optics: tuple
    stealth: float
    model_height: float
    radar: tuple[float, float] | None
    radar_possible: tuple[float, float] | None = None
    unit_type: int | None = None
    effective_unit_id: int | None = None
    sensor_ids: tuple[int, ...] = ()
    radar_ability_ids: tuple[int, ...] = ()


def _group(rows, field):
    grouped = defaultdict(list)
    for row in rows:
        grouped[row.get(field)].append(row)
    return grouped


def _only(grouped, key):
    rows = grouped.get(key, ())
    return rows[0] if len(rows) == 1 else None


def build_air_spotting_resolver(tables):
    """Resolve a recorded option tuple; absent evidence permits only forced defaults."""
    units, options, sensors, abilities = (_group(tables[name], 'Id') for name in
                                          ('Units', 'Options', 'Sensors', 'Abilities'))
    mods, sensor_links, ability_links = (_group(tables[name], 'UnitId') for name in
                                         ('Modifications', 'SensorUnits', 'UnitAbilities'))
    option_slots = _group(tables['Options'], 'ModificationId')
    cache = {}

    def resolve(uid, selected):
        base = _only(units, uid)
        if base is None or base.get('Type') not in (2, 4, 8, 16):
            return None
        slots = {row.get('Id') for row in mods.get(uid, ())}
        if not all(type(slot) is int and slot > 0 for slot in slots) or len(slots) != len(mods.get(uid, ())):
            return None
        if selected is None and any(
                sum(row.get('IsDefault') is True for row in option_slots.get(slot, ())) != 1 for slot in slots):
            return None  # Accept only one forced stock default, never infer among alternatives.
        records = []
        if selected is None:
            for slot in sorted(slots):
                defaults = [row for row in option_slots.get(slot, ()) if row.get('IsDefault') is True]
                if len(defaults) != 1:
                    return None
                records.extend(defaults)
        else:
            for oid in selected:
                row = _only(options, oid)
                if row is None or row.get('ModificationId') not in slots:
                    return None
                records.append(row)
        chosen_slots = {row['ModificationId'] for row in records}
        if len(chosen_slots) != len(records):
            return None
        # A missing slot can inherit only an unambiguous stock default.
        for slot in sorted(slots - chosen_slots):
            defaults = [row for row in option_slots.get(slot, ()) if row.get('IsDefault') is True]
            if len(defaults) != 1:
                return None
            records.extend(defaults)
        replacements = {row['ReplaceUnitId'] for row in records if row.get('ReplaceUnitId')}
        if len(replacements) > 1:
            return None
        effective_id = next(iter(replacements), uid)
        effective = _only(units, effective_id)
        if effective is None or effective.get('Type') != base['Type']:
            return None
        if effective_id != uid and mods.get(effective_id):
            return None

        main = {row['MainSensorId'] for row in records if row.get('MainSensorId')}
        extra = {row['ExtraSensorId'] for row in records if row.get('ExtraSensorId')}
        if len(main) > 1 or len(extra) > 1:
            return None
        if not main:
            for link in sensor_links.get(effective_id, ()):
                sensor = _only(sensors, link.get('SensorId'))
                if sensor is None:
                    return None
                if sensor.get('IsDefault') is True:
                    main.add(sensor['Id'])
        sensor_ids = tuple(sorted(main | extra))
        chosen = [_only(sensors, sid) for sid in sensor_ids]
        if any(row is None for row in chosen) or (not chosen and (base['Type'] in (2, 4)
                                                                  or sensor_links.get(effective_id))):
            return None
        fields = ('OpticsGround', 'OpticsLowAltitude', 'OpticsHighAltitude')
        if any(not _finite(row.get(field)) for row in chosen for field in fields):
            return None
        # Multiple sensors are supported where their optics agree. The
        # native precedence for differing values is not established here.
        presets = {tuple(row[field] for field in fields) for row in chosen}
        if len(presets) > 1:
            return None
        ground, low, high = next(iter(presets), (400.,) * 3)
        optics = ground, low if low > 0 else ground, high if high > 0 else ground
        if any(v < 0 for v in optics):
            return None

        overrides = {row['StealthOverride'] for row in records if row.get('StealthOverride')}
        if len(overrides) > 1:
            return None
        stealth = next(iter(overrides), effective.get('CurrentStealth'))
        height = effective.get('Height')
        if not (_finite(stealth) and stealth > 0 and _finite(height) and height > 0):
            return None
        defaults = []
        for link in ability_links.get(effective_id, ()):
            ability = _only(abilities, link.get('AbilityId'))
            if ability is None:
                return None
            if ability.get('IsDefault') is True:
                defaults.append(ability)
        for field in ('Ability1Id', 'Ability2Id', 'Ability3Id'):
            ids = {row[field] for row in records if row.get(field)}
            if len(ids) > 1:
                return None
            for aid in ids:
                ability = _only(abilities, aid)
                if ability is None:
                    return None
                defaults.append(ability)
        aircraft = {8: 'helicopter', 16: 'plane'}.get(base['Type'])
        radar_rows = {row['Id']: row for row in defaults if row.get('IsRadar') is True}
        configured = {_radar_pair(row) for row in radar_rows.values()}
        # Do not invent a composition rule for differing active radar abilities.
        radar_possible = next(iter(configured)) if len(configured) == 1 else None
        return AirSpottingProfile(aircraft, optics, stealth, height, (1.0, 1.0), radar_possible,
                                  base['Type'], effective_id, sensor_ids, tuple(sorted(radar_rows)))

    def profile(uid, selected):
        if selected is not None:
            if not isinstance(selected, (tuple, list)) or any(type(value) is not int or value <= 0 for value in selected):
                return None
            selected = tuple(selected)
        key = uid, selected
        if key not in cache:
            cache[key] = resolve(uid, selected)
        return cache[key]

    return profile


def build_ground_radar_resolver(tables):
    abilities = _group(tables['Abilities'], 'Id')
    links = _group(tables['UnitAbilities'], 'UnitId')

    def resolve(uid):
        rows = [_only(abilities, link.get('AbilityId')) for link in links.get(uid, ())]
        if any(row is None for row in rows):
            return None
        return _radar_proxy(row for row in rows if row.get('IsDefault') is True)

    return resolve


def plane_band(above_ground, previous):
    # Stock Suwalki PlanesConfig low/high target heights are 100 m / 400 m.
    # The replay sample cadence approximates the native refresh cadence.
    if previous == 'high':
        return 'high' if above_ground > 190.0 else 'low'
    if previous == 'low':
        return 'high' if above_ground > 220.0 else 'low'
    if above_ground <= 190.0:
        return 'low'
    if above_ground > 220.0:
        return 'high'
    return None


def _radar_pair(row):
    low = row.get('RadarLowAltOpticsModifier')
    high = row.get('RadarHighAltOpticsModifier')
    return (low, high) if _finite(low) and _finite(high) and low > 0 and high > 0 else None


def _radar_proxy(abilities):
    low = high = 1.0
    for row in abilities:
        if row.get('IsRadar') is not True:
            continue
        a = row.get('RadarLowAltOpticsModifier')
        b = row.get('RadarHighAltOpticsModifier')
        if not (_finite(a) and _finite(b) and a > 0 and b > 0):
            return None
        low, high = min(low, a), min(high, b)
    return low, high


def _finite(value):
    return type(value) in (int, float) and isfinite(value)
