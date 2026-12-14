"""Replay birth ammo and observed firing counts, not live inventory."""
from bisect import bisect_right
from collections import defaultdict
from dataclasses import dataclass
from struct import Struct
from types import MappingProxyType
from typing import Literal, Mapping

from badata.replay.replay_loadout_identity import ReplayLoadoutIdentity
from badata.replay.replay_reader import ReplayError
from badata.replay.replay_transport import _fields
from badata.replay.replay_unit_identity import creation_option_ids, creation_unit_id


InitialAmmoSource = Literal['recorded', 'fixed_stock', 'stock_tables', 'freedom_tables']
_FLOAT32 = Struct('<f')


def _float32(value):
    return _FLOAT32.unpack(_FLOAT32.pack(value))[0]


def _loaded_ammo(capacities, percent):
    # Each input entry belongs to one weapon. Round both native float
    # operations to float32, then truncate before combining equal ammo IDs.
    fraction = _float32(percent / 100.0)
    totals = defaultdict(int)
    for ammo_id, quantity in capacities:
        totals[ammo_id] += int(_float32(quantity * fraction))
    return tuple(sorted(totals.items()))


@dataclass(frozen=True, slots=True)
class _StockWeapon:
    weapon_id: int
    capacity: tuple[tuple[int, int], ...] | None


@dataclass(frozen=True, slots=True)
class ReplayWeaponRow:
    weapon_id: int
    name: str
    source: InitialAmmoSource = 'fixed_stock'
    ammo_ids: tuple[int, ...] | None = None  # None means the mount's ammo ownership is unverified.


@dataclass(frozen=True, slots=True)
class _StockPool:
    # One entry per native WeaponComponent, so equal ammo IDs stay separate
    # until the deployment percentage truncates each of them.
    weapons: tuple[_StockWeapon, ...]
    source: InitialAmmoSource


# Confirmed snapshot: M163 PIVADS armor slot 149 has exactly two choices.
# 399 carries the empty ability (4); 400 carries smoke (1). Neither changes
# the sole stock weapon mount. Do not generalize this to turret options.
_ARMOR_ONLY = {188: (149, {399: (148, 4), 400: (149, 1)}, 284, 261, ((62, 110),))}


def build_fixed_stock_ammo_resolver(tables):
    """Opt in with complete, verified stock tables matching this replay."""
    if tables is None:
        return None
    fields = {
        'Units': 'Id', 'Turrets': 'Id', 'Weapons': 'Id', 'Ammunitions': 'Id',
        'TurretUnits': 'UnitId', 'TurretWeapons': 'TurretId',
        'WeaponAmmunitions': 'WeaponId', 'Modifications': 'UnitId',
        'Options': 'ModificationId', 'SquadMembers': 'UnitId', 'SquadWeapons': 'UnitId',
    }
    groups = {}
    for name, field in fields.items():
        rows = tables.get(name)
        if not isinstance(rows, (list, tuple)) or any(not isinstance(row, Mapping) for row in rows):
            return None
        grouped = defaultdict(list)
        for row in rows:
            key = row.get(field)
            if type(key) is int and key > 0:
                grouped[key].append(row)
        groups[name] = grouped

    replacements = {value for row in tables['Options']
                    for key in ('ReplaceUnitId', 'ReplacementUnitId', 'ReplaceUnit')
                    if type(value := row.get(key)) is int and value > 0}
    direct_option_owners = {value for row in tables['Options']
                            if type(value := row.get('UnitId')) is int and value > 0}
    parents = {value for row in tables['Turrets']
               if type(value := row.get('ParentTurretId')) is int and value > 0}
    mod_id_counts = defaultdict(int)
    for row in tables['Modifications']:
        if type(key := row.get('Id')) is int and key > 0:
            mod_id_counts[key] += 1

    def unsupported_option_fields(row):
        return any(row.get(key) not in (None, 0) for key in (
            'ReplacementUnitId', 'ReplaceUnit', 'WeaponId', 'PrimaryWeaponId',
            'SecondaryWeaponId', 'TurretWeaponId', 'MainWeaponId'))

    def single_turret_weapons(unit_id, turret_id):
        if type(turret_id) is not int or turret_id in parents:
            return None
        turrets = groups['Turrets'].get(turret_id, ())
        weapons = groups['TurretWeapons'].get(turret_id, ())
        if (len(turrets) != 1 or len(weapons) > 1
                or turrets[0].get('IsDynamicTurret') is not False
                or turrets[0].get('ParentTurretId', -1) is not None):
            return None
        if not weapons:
            return ()
        weapon_id = weapons[0].get('WeaponId')
        if type(weapon_id) is not int or len(groups['Weapons'].get(weapon_id, ())) != 1:
            return None
        return (_StockWeapon(weapon_id, owned_weapon_pool(unit_id, weapon_id)),)

    def owned_weapon_pool(unit_id, weapon_id):
        if type(weapon_id) is not int or len(groups['Weapons'].get(weapon_id, ())) != 1:
            return None
        pool = {}
        for row in groups['WeaponAmmunitions'].get(weapon_id, ()):
            owner = row.get('UnitId')
            if type(owner) is not int or owner <= 0:
                return None  # Don't infer global/fallback semantics.
            if owner != unit_id:
                continue
            ammo_id, quantity = row.get('AmmunitionId'), row.get('Quantity')
            if (type(ammo_id) is not int or len(groups['Ammunitions'].get(ammo_id, ())) != 1
                    or ammo_id in pool or type(quantity) is not int or not 0 < quantity <= 0x7fff):
                return None
            pool[ammo_id] = quantity
        return tuple(sorted(pool.items())) or None

    def replacement_pool(unit_id, options):
        # Verified SpawnRemote variant. LoadTurrets uses the effective unit ID
        # for exact-owner ammo rows after the whole-unit replacement.
        if unit_id != 12 or options != (3112,):
            return None
        mods = groups['Modifications'].get(unit_id, ())
        rows = options_by_id.get(3112, ())
        if (len(mods) != 1 or mods[0].get('Id') != 735 or mods[0].get('Type') != 7
                or mods[0].get('Order') != 0 or len(rows) != 1
                or mod_id_counts[735] != 1):
            return None
        option = rows[0]
        if (option.get('ModificationId') != 735 or option.get('ReplaceUnitId') != 634
                or option.get('IsDynamicTurretOption') is not False
                or any(option.get(key) != 0 for key in (
                    'ArmorId', 'MobilityId', 'MainSensorId', 'ExtraSensorId',
                    'Ability1Id', 'Ability2Id', 'Ability3Id', *(f'Turret{i}Id' for i in range(21))))
                or unsupported_option_fields(option)):
            return None
        target_id = 634
        targets = groups['Units'].get(target_id, ())
        mounts = groups['TurretUnits'].get(target_id, ())
        turrets = groups['Turrets'].get(1242, ())
        weapons = groups['TurretWeapons'].get(1242, ())
        if (len(targets) != 1 or targets[0].get('Type') != 4
                or targets[0].get('IsUnitModification') is not True
                or targets[0].get('OwnerInfantryID') != 0
                or target_id in direct_option_owners or any(target_id in groups[name] for name in (
                    'Modifications', 'SquadMembers', 'SquadWeapons'))
                or len(mounts) != 1 or mounts[0].get('TurretId') != 1242 or mounts[0].get('Order') != 0
                or len(turrets) != 1 or turrets[0].get('IsDefault') is not True
                or len(weapons) != 1 or weapons[0].get('WeaponId') != 28):
            return None
        pool = single_turret_weapons(target_id, 1242)
        if not pool:
            return None
        return pool if pool[0].capacity == ((28, 8),) else (_StockWeapon(28, None),)

    def uran9_pool():
        # In the stock Shmel prefab, root index 0 resolves weapon_3 and
        # registers child index 1 under parent 0 with its own weapon_0.
        # Native setup installs separate weapon 934 components. The phases at
        # 0x3B80F5 and 0x39814F create two independent capacities of 12.
        unit_id = 628
        mods = groups['Modifications'].get(unit_id, ())
        if (len(mods) != 2 or {row.get('Id') for row in mods} != {725, 726}
                or any(row.get('Type') != 3 or row.get('Order') != 0
                       or mod_id_counts[row['Id']] != 1 for row in mods)):
            return None
        for option_id, mod_id, turret_id, dynamic, armor_id in (
                (3069, 725, 1223, False, 0), (3071, 726, 1225, True, 425)):
            rows = options_by_id.get(option_id, ())
            if len(rows) != 1:
                return None
            option = rows[0]
            if (option.get('ModificationId') != mod_id or option.get('Turret0Id') != turret_id
                    or option.get('IsDynamicTurretOption') is not dynamic or option.get('ArmorId') != armor_id
                    or unsupported_option_fields(option)
                    or any(option.get(key) != 0 for key in (
                        'ReplaceUnitId', 'MobilityId', 'MainSensorId', 'ExtraSensorId',
                        'Ability1Id', 'Ability2Id', 'Ability3Id', *(f'Turret{i}Id' for i in range(1, 21))))):
                return None

        expected_mounts = {(1221, 0), (1222, 0), (1223, 0), (160, 0), (1224, 0), (1225, 1), (1226, 2)}
        mounts = groups['TurretUnits'].get(unit_id, ())
        mount_keys = {(row.get('TurretId'), row.get('Order')) for row in mounts}
        if len(mounts) != len(expected_mounts) or mount_keys != expected_mounts:
            return None
        for turret_id, _ in expected_mounts:
            rows = groups['Turrets'].get(turret_id, ())
            dynamic = turret_id in (1224, 1225, 1226)
            if len(rows) != 1:
                return None
            row = rows[0]
            if (row.get('IsDefault') is not False or row.get('IsDynamicTurret') is not dynamic
                    or row.get('ParentTurretId', -1) != (0 if dynamic else None)):
                return None
        root = groups['Turrets'][1223][0]
        if root.get('ModelFileName') != 'DLC3_Uran9/DLC3_Uran9_Shmel':
            return None
        for turret_id, weapon_slots in ((1223, {(294, 0), (7, 1), (934, 2)}), (1225, {(934, 0)})):
            rows = groups['TurretWeapons'].get(turret_id, ())
            if len(rows) != len(weapon_slots) or {(r.get('WeaponId'), r.get('Order')) for r in rows} != weapon_slots:
                return None
        # The third compact root relation resolves to prefab weapon_3.
        specs = ((294, ((3, 30), (177, 70))), (7, ((9, 400),)), (934, ((737, 12),)))
        mounted = []
        for weapon_id, expected in specs:
            if len(groups['Weapons'].get(weapon_id, ())) != 1:
                return None
            capacity = owned_weapon_pool(unit_id, weapon_id)
            mounted.append(_StockWeapon(weapon_id, capacity if capacity == expected else None))
        return (*mounted, mounted[-1])

    def selected_slot_pool(unit_id, options):
        # ApplyCurrentMods snapshots the original root count (0x7D5940):
        # overwrite an existing index below that count; append otherwise.
        # Accept only fully covered slots 0/1 and at most one original root.
        modifications = groups['Modifications'].get(unit_id, ())
        mod_by_id = {m.get('Id'): m for m in modifications}
        if (len(options) != len(modifications) or len(mod_by_id) != len(modifications)
                or any(type(mid) is not int or mod_id_counts[mid] != 1 for mid in mod_by_id)):
            return None
        selected = {}
        used = set()
        for option_id in options:
            rows = options_by_id.get(option_id, ())
            if len(rows) != 1:
                return None
            row = rows[0]
            mod_id = row.get('ModificationId')
            mod = mod_by_id.get(mod_id)
            if (mod is None or mod_id in used or row.get('ReplaceUnitId') != 0
                    or row.get('IsDynamicTurretOption') is not False
                    or unsupported_option_fields(row)
                    or any(row.get(f'Ability{i}Id') != 0 for i in range(1, 4))):
                return None
            used.add(mod_id)
            slots = tuple(row.get(f'Turret{i}Id') for i in range(21))
            if any(type(tid) is not int or tid < 0 for tid in slots) or any(slots[2:]):
                return None
            if any(slots):
                if mod.get('Type') != 3:
                    return None
                for i, tid in enumerate(slots[:2]):
                    if tid:
                        if i in selected:
                            return None
                        selected[i] = tid
            elif mod.get('Type') != 5:
                return None
        if set(selected) != {0, 1}:
            return None
        mounts = groups['TurretUnits'].get(unit_id, ())
        mount_ids = set()
        default_count = 0
        for mount in mounts:
            tid = mount.get('TurretId')
            rows = groups['Turrets'].get(tid, ())
            if (type(tid) is not int or tid in mount_ids or len(rows) != 1
                    or type(rows[0].get('IsDefault')) is not bool):
                return None
            turret = rows[0]
            if turret['IsDefault'] and (turret.get('ParentTurretId', -1) is not None
                                        or turret.get('IsDynamicTurret') is not False or tid in parents):
                return None
            mount_ids.add(tid)
            default_count += turret['IsDefault']
        if default_count > 1 or not set(selected.values()) <= mount_ids:
            return None
        main, empty = selected[0], selected[1]
        empty_row = groups['Turrets'][empty][0]
        if (empty == main or empty in parents or empty_row.get('ParentTurretId', -1) is not None
                or empty_row.get('IsDynamicTurret') is not False or groups['TurretWeapons'].get(empty)):
            return None
        return single_turret_weapons(unit_id, main)

    def squad_weapon_mounts(unit_id):
        # BAData reading of squad firepower. A squad-level row that names a
        # member weapon is dropped so per-member counts are not doubled.
        named, rows = set(), []
        for member in groups['SquadMembers'].get(unit_id, ()):
            quantity = member.get('Quantity', member.get('Count', 1))
            primary, special = member.get('PrimaryWeaponId'), member.get('SpecialWeaponId')
            for weapon_id in (primary, special if special != primary else None):
                if type(weapon_id) is int and weapon_id > 0:
                    named.add(weapon_id)
                    rows.append((weapon_id, quantity))
        for row in groups['SquadWeapons'].get(unit_id, ()):
            weapon_id = row.get('WeaponId')
            if type(weapon_id) is int and weapon_id > 0 and weapon_id not in named:
                rows.append((weapon_id, row.get('Quantity', 1)))
        return rows

    def default_root_turrets(unit_id):
        # Native LoadTurrets mounts only IsDefault turrets, in mount order.
        result = []
        mounts = sorted(groups['TurretUnits'].get(unit_id, ()),
                        key=lambda row: row.get('Order') if type(row.get('Order')) is int else 0)
        for mount in mounts:
            turret_id = mount.get('TurretId')
            rows = groups['Turrets'].get(turret_id, ())
            if len(rows) != 1 or type(rows[0].get('IsDefault')) is not bool:
                return None
            if rows[0]['IsDefault']:
                result.append(turret_id)
        return result

    def general_pool(unit_id, options):
        """BAData tables for the recorded options where no individually
        verified pool exists. Slots no option replaces keep the native default
        turret: ApplyCurrentMods snapshots the original root count (0x7D5940)
        and only rewrites the indices the selected options name."""
        by_mod_id = {}
        for modification in groups['Modifications'].get(unit_id, ()):
            mod_id = modification.get('Id')
            if type(mod_id) is not int or mod_id_counts[mod_id] != 1:
                return None
            by_mod_id[mod_id] = modification
        selected = []
        used = set()
        replaced = None
        for option_id in options:
            rows = options_by_id.get(option_id, ())
            if len(rows) != 1:
                return None
            option = rows[0]
            target = next((option[key] for key in ('ReplaceUnitId', 'ReplacementUnitId', 'ReplaceUnit')
                           if type(option.get(key)) is int and option[key] > 0), None)
            if target is not None:
                # Verified whole-unit replacement: LoadTurrets runs on the
                # effective unit ID, so the target's own default mounts and
                # exact-owner ammo rows apply. Targets that still carry their
                # own modifications stay unverified here.
                if (replaced is not None or target == unit_id or len(options) != 1
                        or groups['Modifications'].get(target)
                        or option.get('IsDynamicTurretOption') is not False
                        or any(option.get(f'Turret{i}Id') for i in range(21))
                        or any(option.get(key) not in (None, 0) for key in (
                            'WeaponId', 'PrimaryWeaponId', 'SecondaryWeaponId',
                            'TurretWeaponId', 'MainWeaponId'))):
                    return None
                replaced = target
                continue
            mod_id = option.get('ModificationId')
            if (mod_id not in by_mod_id or mod_id in used
                    or option.get('IsDynamicTurretOption') is not False
                    or unsupported_option_fields(option)):
                # Additive turret merges stay unverified here.
                return None
            used.add(mod_id)
            slots = tuple(option.get(f'Turret{i}Id') for i in range(21))
            if any(type(turret_id) is not int or turret_id < 0 for turret_id in slots):
                return None
            selected.append(slots)
        if replaced is not None:
            unit_id = replaced
        base = default_root_turrets(unit_id)
        if base is None:
            return None
        slots = list(base)
        for slot_values in selected:
            for index, turret_id in enumerate(slot_values):
                if not turret_id:
                    continue
                if index < len(base):
                    slots[index] = turret_id
                else:
                    slots.append(turret_id)
        mounted = []
        for turret_id in slots:
            rows = groups['Turrets'].get(turret_id, ())
            if (len(rows) != 1 or rows[0].get('IsDynamicTurret') is not False
                    or rows[0].get('ParentTurretId', -1) is not None):
                return None
            for relation in groups['TurretWeapons'].get(turret_id, ()):
                weapon_id, quantity = relation.get('WeaponId'), relation.get('Quantity', 1)
                quantity = 1 if quantity is None else quantity
                if (type(weapon_id) is not int or weapon_id <= 0
                        or type(quantity) is not int or not 0 < quantity <= 0x7fff):
                    return None
                mounted.append((weapon_id, quantity))
        for weapon_id, quantity in squad_weapon_mounts(unit_id):
            if (type(weapon_id) is not int or weapon_id <= 0
                    or type(quantity) is not int or not 0 < quantity <= 0x7fff):
                return None
            mounted.append((weapon_id, quantity))
        if not mounted:
            return None
        weapons = []
        for weapon_id, quantity in mounted:
            capacity = owned_weapon_pool(unit_id, weapon_id)
            if not capacity:
                return None
            weapons.extend([_StockWeapon(weapon_id, capacity)] * quantity)
        return _StockPool(tuple(weapons), 'stock_tables')

    options_by_id = defaultdict(list)
    for row in tables['Options']:
        if type(row.get('Id')) is int:
            options_by_id[row['Id']].append(row)

    def slot_zero_pools(unit_id, modifications, mounts):
        # Native LoadTurrets adds only IsDefault mounts; ApplyCurrentMods replaces
        # existing index 0 with the selected non-dynamic option's Turret0.
        if len(modifications) != 1 or not mounts:
            return {}
        mod = modifications[0]
        mod_id = mod.get('Id')
        if (type(mod_id) is not int or mod.get('Type') != 3 or mod.get('Order') != 0
                or mod_id_counts[mod_id] != 1):
            return {}
        definitions = {}
        for mount in mounts:
            turret_id = mount.get('TurretId')
            if type(turret_id) is not int or turret_id in definitions or mount.get('Order') != 0:
                return {}
            rows = groups['Turrets'].get(turret_id, ())
            if len(rows) != 1 or type(rows[0].get('IsDefault')) is not bool:
                return {}
            definitions[turret_id] = rows[0]
        defaults = [tid for tid, row in definitions.items() if row['IsDefault']]
        if len(defaults) != 1 or single_turret_weapons(unit_id, defaults[0]) is None:
            return {}
        result = {}
        unchanged_fields = ('ReplaceUnitId', 'Ability1Id', 'Ability2Id', 'Ability3Id',
                            *(f'Turret{i}Id' for i in range(1, 21)))
        for option in groups['Options'].get(mod_id, ()):
            option_id, turret_id = option.get('Id'), option.get('Turret0Id')
            if (type(option_id) is not int or option_id <= 0
                    or len(options_by_id.get(option_id, ())) != 1
                    or type(turret_id) is not int or turret_id not in definitions
                    or option.get('IsDynamicTurretOption') is not False
                    or unsupported_option_fields(option)
                    or any(option.get(field) != 0 for field in unchanged_fields)):
                continue
            pool = single_turret_weapons(unit_id, turret_id)
            if pool is not None:
                result[option_id] = pool
        return result

    capacities, option_pools = {}, {}
    for unit_id, units in groups['Units'].items():
        if len(units) != 1 or unit_id in replacements or unit_id in direct_option_owners or any(
                unit_id in groups[name] for name in ('SquadMembers', 'SquadWeapons')):
            continue
        modifications = groups['Modifications'].get(unit_id, ())
        armor = _ARMOR_ONLY.get(unit_id) if modifications else None
        if modifications and armor is None:
            unit = units[0]
            if (unit.get('Type') == 4 and unit.get('IsUnitModification') is False
                    and unit.get('OwnerInfantryID') == 0):
                pools = slot_zero_pools(unit_id, modifications, groups['TurretUnits'].get(unit_id, ()))
                if pools:
                    option_pools[unit_id] = pools
            continue
        if armor is not None:
            mod_id, choices, expected_turret, expected_weapon, expected_pool = armor
            if (len(modifications) != 1 or modifications[0].get('Id') != mod_id
                    or modifications[0].get('Type') != 5
                    or modifications[0].get('UIName') != 'Custom_Slot_Armor'
                    or mod_id_counts[mod_id] != 1):
                continue
            options = groups['Options'].get(mod_id, ())
            if len(options) != len(choices) or {row.get('Id') for row in options} != choices.keys():
                continue
            if any(
                sum(other.get('Id') == row['Id'] for other in tables['Options']) != 1
                or row.get('IsDynamicTurretOption') is not False
                or (row.get('ArmorId'), row.get('Ability1Id')) != choices[row['Id']]
                or any(row.get(field) != 0 for field in ('ReplaceUnitId', 'Ability2Id', 'Ability3Id',
                                                          *(f'Turret{i}Id' for i in range(21))))
                or any(row.get(field) not in (None, 0) for field in (
                    'ReplacementUnitId', 'ReplaceUnit', 'WeaponId', 'PrimaryWeaponId',
                    'SecondaryWeaponId', 'TurretWeaponId', 'MainWeaponId'))
                for row in options
            ):
                continue
        unit = units[0]
        if (unit.get('Type') != 4 or unit.get('IsUnitModification') is not False
                or unit.get('OwnerInfantryID') != 0):
            continue
        mounts = groups['TurretUnits'].get(unit_id, ())
        if len(mounts) != 1:
            continue
        turret_id = mounts[0].get('TurretId')
        pool = single_turret_weapons(unit_id, turret_id)
        if pool is None or groups['Turrets'][turret_id][0].get('IsDefault') is not True:
            continue
        if armor is None:
            capacities[unit_id] = pool, None
        elif (turret_id == expected_turret and mounts[0].get('Order') == 0
              and len(pool) == 1 and pool[0].weapon_id == expected_weapon):
            if pool[0].capacity != expected_pool:
                pool = (_StockWeapon(expected_weapon, None),)
            capacities[unit_id] = pool, frozenset(choices)

    verified_uran9_pool = uran9_pool()

    resolved_cache = {}

    def resolve_capacity(custom_data, identity):
        # The index asks for weapons, counts and provenance separately per birth.
        try:
            key = (custom_data, identity)
            cached = resolved_cache.get(key, resolved_cache)
        except TypeError:
            return _resolve_capacity(custom_data, identity)
        if cached is not resolved_cache:
            return cached
        pool = _resolve_capacity(custom_data, identity)
        resolved_cache[key] = pool
        return pool

    def _resolve_capacity(custom_data, identity):
        unit_id = creation_unit_id(custom_data)
        raw_options = creation_option_ids(custom_data)
        if identity is not None and (identity.conflicted or identity.unit_id != unit_id):
            return None
        options = identity.option_ids if identity is not None else None
        recorded = (identity is not None and identity.source in ('creation', 'replay_details')
                    and options is not None and (not raw_options or raw_options == options))
        if recorded and options:
            unit = groups['Units'].get(unit_id, ())
            if (len(unit) == 1 and unit_id not in direct_option_owners
                    and unit[0].get('Type') == 4 and unit[0].get('IsUnitModification') is False
                    and unit[0].get('OwnerInfantryID') == 0
                    and not any(unit_id in groups[name] for name in ('SquadMembers', 'SquadWeapons'))):
                pool = replacement_pool(unit_id, options)
                if pool is not None:
                    return _StockPool(pool, 'fixed_stock')  # The original unit may itself be a variant.
                if unit_id not in replacements:
                    if unit_id == 628 and len(options) == 2 and set(options) == {3069, 3071}:
                        return _StockPool(verified_uran9_pool, 'fixed_stock')
                    if len(options) == 1:
                        pool = option_pools.get(unit_id, {}).get(options[0])
                        if pool is not None:
                            return _StockPool(pool, 'fixed_stock')
                    pool = selected_slot_pool(unit_id, options)
                    if pool is not None:
                        return _StockPool(pool, 'fixed_stock')
        pool, choices = capacities.get(unit_id, (None, None))
        if choices is not None:
            if (recorded and options is not None and len(options) == 1 and options[0] in choices
                    and not (raw_options and raw_options != options)):
                return _StockPool(pool, 'fixed_stock')
        elif recorded and not raw_options and options in (None, ()):
            # No option slots exist in the verified tables for fixed units.
            if pool:
                return _StockPool(pool, 'fixed_stock')
        if recorded:
            # Fall back to BAData's own table reading for the recorded options.
            return general_pool(unit_id, options or ())
        return None

    def resolve(custom_data, *, identity=None):
        try:
            percent = None
            for number, wire, value in _fields(custom_data):
                if number == 33:  # Also block fallback for malformed explicit WeaponsInfo.
                    return None
                if number == 26:  # UnitInitData.AmmoPercent, ProtoMember(26).
                    if percent is not None or wire != 0 or not 0 <= value <= 100:
                        return None
                    percent = value
            if percent is None:
                return None
            pool = resolve_capacity(custom_data, identity)
            if pool is None or any(weapon.capacity is None for weapon in pool.weapons):
                return None
            return _loaded_ammo((entry for weapon in pool.weapons for entry in weapon.capacity), percent)
        except ReplayError:
            return None

    def weapons_at_birth(custom_data, *, identity=None):
        try:
            pool = resolve_capacity(custom_data, identity)
        except ReplayError:
            return None
        if pool is None:
            return None
        rows = []
        for weapon in pool.weapons:
            record = groups['Weapons'][weapon.weapon_id][0]
            name = next((value.strip() for key in ('HUDName', 'Name')
                         if isinstance(value := record.get(key), str) and value.strip()), '')
            ammo_ids = (tuple(ammo_id for ammo_id, _ in weapon.capacity)
                        if weapon.capacity is not None else None)
            rows.append(ReplayWeaponRow(weapon.weapon_id, name, pool.source, ammo_ids))
        return tuple(rows)

    def source_at_birth(custom_data, *, identity=None):
        try:
            pool = resolve_capacity(custom_data, identity)
        except ReplayError:
            return None
        return pool.source if pool is not None else None

    resolve.weapons_at_birth = weapons_at_birth
    resolve.source_at_birth = source_at_birth
    return resolve


def build_freedom_ammo_resolver(replay_catalog):
    """Estimate birth ammo from the catalog already matched to this FA replay.

    No stock-specific capacity or loadout fallback enters this resolver. The
    catalog reconstructs capacity, not inventory; a valid recorded load
    percentage is necessary even when the configuration is unique.
    """
    if replay_catalog is None:
        return None
    fields = {
        'Units': 'Id', 'Weapons': 'Id', 'Ammunitions': 'Id', 'Turrets': 'Id',
        'TurretUnits': 'UnitId', 'TurretWeapons': 'TurretId', 'WeaponAmmunitions': 'WeaponId',
        'Modifications': 'UnitId', 'Options': 'ModificationId',
        'SquadMembers': 'UnitId', 'SquadWeapons': 'UnitId',
    }
    groups = {}
    ids = {}
    tables = replay_catalog.tables
    for name, field in fields.items():
        rows = tables.get(name)
        if not isinstance(rows, (list, tuple)):
            return None
        by_key, by_id = defaultdict(list), {}
        for row in rows:
            if not isinstance(row, Mapping) or type(row_id := row.get('Id')) is not int or row_id <= 0 or row_id in by_id:
                return None
            by_id[row_id] = row
            key = row.get(field)
            if type(key) is not int or key <= 0:
                return None
            by_key[key].append(row)
        groups[name] = by_key
        ids[name] = by_id
    if not all(ids[name] for name in ('Units', 'Weapons', 'Ammunitions')):
        return None
    turret_fields = tuple(f'Turret{i}Id' for i in range(21))
    unsupported = ('TurretId', 'MainTurretId', 'PrimaryTurretId', 'WeaponId', 'PrimaryWeaponId',
                   'SecondaryWeaponId', 'TurretWeaponId', 'MainWeaponId', 'ReplacementUnitId', 'ReplaceUnit')
    parent_ids = {row.get('ParentTurretId') for row in ids['Turrets'].values()}
    direct_option_owners = {row.get('UnitId') for row in ids['Options'].values()}
    capacity_cache = {}

    def options_for(unit_id, recorded):
        modifications = groups['Modifications'].get(unit_id, ())
        if unit_id in direct_option_owners:
            return None
        mod_ids = {row['Id'] for row in modifications}
        if recorded is None:
            choices = [groups['Options'].get(row['Id'], ()) for row in modifications]
            # A first/marked default is not evidence that it was deployed
            # when a second choice was available in the catalog.
            return tuple(rows[0] for rows in choices) if all(len(rows) == 1 for rows in choices) else None
        selected = tuple(ids['Options'].get(option_id) for option_id in recorded)
        if any(row is None for row in selected) or len(selected) != len(mod_ids):
            return None
        return selected if {row['ModificationId'] for row in selected} == mod_ids else None

    def default_turrets(unit_id):
        mounts = groups['TurretUnits'].get(unit_id, ())
        by_order = {}
        for row in mounts:
            turret_id, order = row.get('TurretId'), row.get('Order')
            turret = ids['Turrets'].get(turret_id) if type(turret_id) is int else None
            if turret is None or type(turret.get('IsDefault')) is not bool:
                return None
            if turret['IsDefault']:
                if type(order) is not int or order < 0 or order in by_order:
                    return None
                by_order[order] = turret_id
        return [by_order[order] for order in sorted(by_order)]

    def weapon_mounts(unit_id, turret_ids):
        mounts, member_weapons = [], set()
        for turret_id in turret_ids:
            turret = ids['Turrets'].get(turret_id)
            if (turret is None or turret.get('IsDynamicTurret') is not False
                    or turret.get('ParentTurretId', -1) is not None or turret_id in parent_ids):
                return None
            for row in groups['TurretWeapons'].get(turret_id, ()):
                count = row.get('Quantity')
                mounts.append((row.get('WeaponId'), 1 if count is None else count))
        # Use BAData's member-over-squad precedence for the same weapon ID.
        for row in groups['SquadMembers'].get(unit_id, ()):
            quantity = row.get('Quantity', row.get('Count', 1))
            primary, special = row.get('PrimaryWeaponId'), row.get('SpecialWeaponId')
            for weapon_id in (primary, special if special != primary else None):
                if weapon_id not in (0, None):
                    member_weapons.add(weapon_id)
                    mounts.append((weapon_id, quantity))
        for row in groups['SquadWeapons'].get(unit_id, ()):
            weapon_id = row.get('WeaponId')
            if weapon_id not in member_weapons:
                mounts.append((weapon_id, row.get('Quantity', 1)))
        return mounts

    def configuration_capacity(unit_id, recorded):
        unit = ids['Units'].get(unit_id)
        if unit is None:
            return None
        selected = options_for(unit_id, recorded)
        if selected is None:
            return None
        replacements, overrides = [], {}
        for option in selected:
            if option.get('IsDynamicTurretOption') is not False or any(option.get(key) not in (None, 0) for key in unsupported):
                return None
            target = option.get('ReplaceUnitId')
            if type(target) is not int or target < 0:
                return None
            if target:
                replacements.append(target)
            for slot, key in enumerate(turret_fields):
                turret_id = option.get(key)
                if type(turret_id) is not int or turret_id < 0 or (turret_id and slot in overrides):
                    return None
                if turret_id:
                    overrides[slot] = turret_id
        if replacements:
            if len(replacements) != 1 or overrides or len(selected) != 1:
                return None
            target = replacements[0]
            if target == unit_id or target not in ids['Units'] or options_for(target, ()) != ():
                return None
            unit_id = target
        turrets = default_turrets(unit_id)
        if turrets is None:
            return None
        allowed_turrets = {row.get('TurretId') for row in groups['TurretUnits'].get(unit_id, ())}
        if not set(overrides.values()) <= allowed_turrets:
            return None
        root_count = len(turrets)
        for slot, turret_id in overrides.items():
            if slot < root_count:
                turrets[slot] = turret_id
            else:
                turrets.append(turret_id)
        mounts = weapon_mounts(unit_id, turrets)
        if not mounts:
            return None
        capacities = []
        for weapon_id, copies in mounts:
            if (type(weapon_id) is not int or weapon_id not in ids['Weapons']
                    or type(copies) is not int or not 0 < copies <= 0x7fff):
                return None
            owned = {}
            for row in groups['WeaponAmmunitions'].get(weapon_id, ()):
                if row.get('UnitId') != unit_id or type(row.get('UnitId')) is not int:
                    continue
                ammo_id, quantity = row.get('AmmunitionId'), row.get('Quantity')
                if (type(ammo_id) is not int or ammo_id not in ids['Ammunitions'] or ammo_id in owned
                        or type(quantity) is not int or not 0 < quantity <= 0x7fff):
                    return None
                owned[ammo_id] = quantity
            if not owned:
                return None  # Do not infer an absent per-unit capacity from a foreign/global row.
            capacities.append((weapon_id, copies, tuple(owned.items())))
        return tuple(capacities)

    def weapons_at_birth(custom_data, *, identity=None):
        try:
            if identity is None or identity.conflicted or identity.unit_id != creation_unit_id(custom_data):
                return None
            raw_options = creation_option_ids(custom_data)
        except ReplayError:
            return None
        recorded = identity.option_ids
        if ((recorded is not None and identity.source not in ('creation', 'replay_details'))
                or (raw_options and raw_options != recorded)):
            return None
        key = identity.unit_id, recorded
        if key not in capacity_cache:
            capacity_cache[key] = configuration_capacity(*key)
        capacity = capacity_cache[key]
        if capacity is None:
            return None
        return tuple(ReplayWeaponRow(weapon_id, '', 'freedom_tables', tuple(ammo for ammo, _ in pool))
                     for weapon_id, _, pool in capacity)

    def resolve(custom_data, *, identity=None):
        try:
            if identity is None or identity.conflicted or identity.unit_id != creation_unit_id(custom_data):
                return None
            raw_options = creation_option_ids(custom_data)
            recorded = identity.option_ids
            if ((recorded is not None and identity.source not in ('creation', 'replay_details'))
                    or (raw_options and raw_options != recorded)):
                return None
            percent = None
            for number, wire, value in _fields(custom_data):
                if number == 33:  # Explicit WeaponsInfo, including malformed data, takes priority.
                    return None
                if number == 26:
                    if percent is not None or wire != 0 or not 0 <= value <= 100:
                        return None
                    percent = value
            if percent is None:
                return None
        except ReplayError:
            return None
        key = identity.unit_id, recorded
        if key not in capacity_cache:
            capacity_cache[key] = configuration_capacity(*key)
        capacity = capacity_cache[key]
        if capacity is None:
            return None
        fraction = _float32(percent / 100.0)
        totals = defaultdict(int)
        for _, copies, pool in capacity:
            for ammo_id, quantity in pool:
                totals[ammo_id] += copies * int(_float32(quantity * fraction))
        return tuple(sorted(totals.items()))

    def source_at_birth(custom_data, *, identity=None):
        return 'freedom_tables'

    resolve.source_at_birth = source_at_birth
    resolve.weapons_at_birth = weapons_at_birth
    return resolve


@dataclass(frozen=True, slots=True)
class ReplayAmmoRow:
    ammo_id: int
    initial: int | None
    recorded_shots: int | None
    estimated_remaining: int | None
    initial_source: InitialAmmoSource | None = None


@dataclass(frozen=True, slots=True)
class AmmoLifetime:
    start_ms: int
    end_ms: int | None
    initial: tuple[tuple[int, int], ...] | None
    shot_times: Mapping[int, tuple[int, ...]]
    initial_source: InitialAmmoSource | None = None
    loadout: ReplayLoadoutIdentity | None = None
    weapons: tuple[ReplayWeaponRow, ...] | None = None

    def shot_counts(self, time_ms):
        return MappingProxyType({ammo: n for ammo, times in self.shot_times.items()
                                 if (n := bisect_right(times, time_ms))})

    def rows(self, time_ms):
        initial = dict(self.initial or ())
        fired = self.shot_counts(time_ms)
        rows = []
        for ammo in sorted(initial.keys() | fired.keys()):
            stock, count = initial.get(ammo), fired.get(ammo, 0)
            # A negative balance contradicts a no-resupply estimate; do not
            # present it as zero or infer when replenishment occurred.
            remaining = stock - count if stock is not None and count <= stock else None
            rows.append(ReplayAmmoRow(ammo, stock, count, remaining,
                                      self.initial_source if stock is not None else None))
        return tuple(rows)
