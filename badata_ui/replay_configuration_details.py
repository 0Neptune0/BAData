"""Read-only stock annotations for option IDs explicitly recorded by a replay."""
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from math import isfinite


@dataclass(frozen=True, slots=True)
class RecordedOption:
    option_id: int
    slot_id: int | None = None
    slot_name: str = ''
    name: str = ''
    effects: tuple[tuple[str, str], ...] = ()


_TURRET_FIELDS = ('TurretId', 'MainTurretId', 'PrimaryTurretId', *(f'Turret{i}Id' for i in range(21)))


def _name(record):
    return next((value for field in ('Name', 'HUDName', 'UIName', 'ModelFileName')
                 if isinstance(value := record.get(field), str) and value.strip()), '')


def recorded_configuration_details(unit_id, option_ids, tables):
    """Annotate recorded IDs with verified stock tables (raw rows or ID maps).

    None option_ids denotes unavailable recording; () is explicitly empty.
    None tables yields IDs only. A slot owned by another unit is not a match.
    """
    if option_ids is None:
        return None
    if not option_ids:
        return ()
    catalog = {}
    for name in ('Options', 'Modifications', 'Units', 'Armors', 'Mobility',
                 'Sensors', 'Abilities', 'Turrets', 'SquadMembers'):
        rows = (tables or {}).get(name, ())
        if isinstance(rows, Mapping):
            catalog[name] = rows
        else:
            counts = Counter(row['Id'] for row in rows)
            catalog[name] = {row['Id']: row for row in rows if counts[row['Id']] == 1}
    mods = catalog.get('Modifications', {})
    options = catalog.get('Options', {})

    def ref(table, ident):
        name = _name(catalog.get(table, {}).get(ident, {}))
        return f'{name} · ID {ident}' if name else f'ID {ident}'

    def owned_slot(ident):
        slot = options.get(ident, {}).get('ModificationId')
        if type(slot) is int and unit_id is not None and mods.get(slot, {}).get('UnitId') == unit_id:
            return slot
        return None

    slots = Counter(owned_slot(ident) for ident in set(option_ids))

    def row(ident):
        slot = owned_slot(ident)
        if slot is None:
            return RecordedOption(ident)
        opt, mod = options[ident], mods[slot]
        if slots[slot] > 1:
            return RecordedOption(ident, slot, _name(mod), _name(opt),
                                  (('同一槽位记录了多个选项，效果不作解读', f'ID {slot}'),))
        effects = []
        for label, field, table in (
            ('装甲覆盖', 'ArmorId', 'Armors'), ('机动覆盖', 'MobilityId', 'Mobility'),
            ('传感器覆盖', 'MainSensorId', 'Sensors'), ('额外传感器', 'ExtraSensorId', 'Sensors'),
            ('技能 1', 'Ability1Id', 'Abilities'), ('技能 2', 'Ability2Id', 'Abilities'),
            ('技能 3', 'Ability3Id', 'Abilities'),
        ):
            value = opt.get(field)
            if type(value) is int and value > 0:
                effects.append((label, ref(table, value)))
        # Match the unit detail card: distinct fields can reference the same ID.
        turrets = [opt[field] for field in _TURRET_FIELDS
                   if type(opt.get(field)) is int and opt[field] > 0]
        if turrets:
            effects.append(('选项炮塔', ', '.join(ref('Turrets', tid) for tid in turrets)))
        replacement = opt.get('ReplaceUnitId')
        if type(replacement) is int and replacement > 0:
            effects.append(('替换单位', ref('Units', replacement)))
        for field in ('SquadMemberId', 'SquadMemberIds', 'SquadMembers'):
            members = opt.get(field)
            if type(members) is int:
                members = (members,)
            if isinstance(members, (tuple, list)):
                for member in members:
                    if type(member) is int and member > 0:
                        effects.append(('小队成员变动', ref('SquadMembers', member)))
        for label, field in (('费用修正', 'Cost'), ('退款时间修正', 'TimeModifierRefund'),
                             ('复活时间修正', 'TimeModifierResurrect')):
            value = opt.get(field)
            if type(value) in (int, float) and isfinite(value) and value:
                effects.append((label, f'{value:+g}'))
        return RecordedOption(ident, slot, _name(mod), _name(opt), tuple(effects))

    # Stable within a slot and for all unresolved IDs; never fill empty slots.
    order = {key: i for i, key in enumerate(mods)}
    return tuple(sorted(map(row, option_ids), key=lambda r: order.get(r.slot_id, len(order))))
