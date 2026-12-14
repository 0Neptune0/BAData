"""Build read-side indexes without reading or mutating the active session."""
from typing import NamedTuple


class DataIndexes(NamedTuple):
    id_maps: dict
    relation_maps: dict
    weapon_unit_ids: dict


def build_indexes(tables):
    id_maps = {table: {r.get("Id"): r for r in records if isinstance(r, dict) and "Id" in r}
               for table, records in tables.items()}

    def group_by(records, field):
        grouped = {}
        for record in records:
            value = record.get(field)
            if value is not None:
                grouped.setdefault(value, []).append(record)
        return grouped

    relation_maps = {
        "weapon_ammo": group_by(tables.get("WeaponAmmunitions", []), "WeaponId"),
        "ammo_weapon": group_by(tables.get("WeaponAmmunitions", []), "AmmunitionId"),
        "turret_weapon": group_by(tables.get("TurretWeapons", []), "TurretId"),
        "turret_unit": group_by(tables.get("TurretUnits", []), "TurretId"),
        "unit_turret": group_by(tables.get("TurretUnits", []), "UnitId"),
        "unit_squad_weapon": group_by(tables.get("SquadWeapons", []), "UnitId"),
        "unit_squad_member": group_by(tables.get("SquadMembers", []), "UnitId"),
    }
    weapon_units = {}
    for row in tables.get("TurretWeapons", []):
        weapon_id = row.get("WeaponId")
        turret_units = relation_maps["turret_unit"].get(row.get("TurretId"), ())
        if weapon_id and turret_units:
            weapon_units.setdefault(weapon_id, set()).update(unit.get("UnitId") for unit in turret_units)
    for table, fields in (("SquadWeapons", ("WeaponId",)),
                          ("SquadMembers", ("PrimaryWeaponId", "SpecialWeaponId"))):
        for row in tables.get(table, []):
            for field in fields:
                if weapon_id := row.get(field):
                    weapon_units.setdefault(weapon_id, set()).add(row.get("UnitId"))
    return DataIndexes(id_maps, relation_maps, weapon_units)


def ensure_config_maps(owner):
    if getattr(owner, "_options_by_modification", None) is None:
        by_mod = {}
        for opt in owner.raw_data.get("Options", []):
            by_mod.setdefault(opt.get("ModificationId"), []).append(opt)
        owner._options_by_modification = by_mod
    if getattr(owner, "_modifications_by_unit", None) is None:
        mods_by_unit = {}
        for mod in owner.raw_data.get("Modifications", []):
            mods_by_unit.setdefault(mod.get("UnitId"), []).append(mod)
        owner._modifications_by_unit = mods_by_unit
