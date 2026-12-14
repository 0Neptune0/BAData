"""Conservative catalog-backed spotting profiles for replay infantry."""
from itertools import product
from math import prod

from badata.replay.replay_spotting_air import _group, _only, build_air_spotting_resolver


_MAX_CONFIGURATIONS = 256


def build_infantry_spotting_resolver(tables):
    return _build_invariant_spotting_resolver(tables, 2)


def build_ground_vehicle_spotting_resolver(tables):
    return _build_invariant_spotting_resolver(tables, 4)


def _build_invariant_spotting_resolver(tables, unit_type):
    """Use an exact replay catalog; incomplete choices must yield one profile.

    Callers pass only replay-reconciled option IDs. None denotes absent option
    evidence, not a conflicting loadout. A catalog's marked default alone does
    not establish the choice made in a replay.
    """
    resolve = build_air_spotting_resolver(tables)
    units = _group(tables['Units'], 'Id')
    mods = _group(tables['Modifications'], 'UnitId')
    mod_by_id = _group(tables['Modifications'], 'Id')
    options = _group(tables['Options'], 'Id')
    options_by_slot = _group(tables['Options'], 'ModificationId')
    direct_option_units = {row.get('UnitId') for row in tables['Options']}
    cache = {}

    def resolve_infantry(uid, selected):
        unit = _only(units, uid)
        if unit is None or unit.get('Type') != unit_type or uid in direct_option_units:
            return None
        slots = tuple(row.get('Id') for row in mods.get(uid, ()))
        if any(type(slot) is not int or slot <= 0 or _only(mod_by_id, slot) is None for slot in slots):
            return None
        chosen = {}
        for oid in selected:
            option = _only(options, oid)
            if option is None:
                return None
            slot = option.get('ModificationId')
            if slot not in slots or slot in chosen:
                return None
            chosen[slot] = oid
        choices = []
        for slot in slots:
            if slot in chosen:
                choices.append((chosen[slot],))
                continue
            ids = tuple(row.get('Id') for row in options_by_slot.get(slot, ()))
            if not ids or any(type(oid) is not int or oid <= 0 or _only(options, oid) is None for oid in ids):
                return None
            choices.append(ids)
        if prod(map(len, choices)) > _MAX_CONFIGURATIONS:
            return None

        result = None
        for option_ids in product(*choices):
            # Provide a complete tuple so the shared resolver cannot fall back
            # to a marked default; retain its catalog sensor and radar rules.
            candidate = resolve(uid, option_ids)
            if candidate is None or (result is not None and candidate != result):
                return None
            result = candidate
        return result

    def profile(uid, selected):
        if type(uid) is not int or uid <= 0:
            return None
        if selected is not None and (not isinstance(selected, (tuple, list)) or
                                     any(type(oid) is not int or oid <= 0 for oid in selected)):
            return None
        key = uid, tuple(selected or ())
        if key not in cache:
            cache[key] = resolve_infantry(*key)
        return cache[key]

    return profile
