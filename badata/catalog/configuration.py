"""Shared, non-mutating resolution of a unit's selected loadout.

Selection order follows CurrentOptions: first non-empty replacement/override,
all HUD suffixes in order, fixed default abilities plus first option per slot.
"""


def effective_aim_times(weapon, ammo=None):
    ammo = ammo or {}
    return tuple(ammo.get(f"AimTime{side}Override") or
                 weapon.get(f"AimTime{side}", weapon.get(f"AimingTime{side}", 0.0)) or 0.0
                 for side in ("Min", "Max"))


def projectile_range_override(ammo, projectile, settings):
    if projectile == "sead":
        return ammo.get("SeadProjectileRangeOverride") or settings.get("RANGE_MULTIPLIER_AGAINST_SEAD_PROJECTILES")
    return ammo.get("NonSeadProjectileRangeOverride") or settings.get("RANGE_MULTIPLIER_AGAINST_NON_SEAD_PROJECTILES")


def projectile_search_ceiling(ammo, radar, settings):
    """GetAmmoMaxShootingDistance for the selected round, before per-target checks."""
    air = max(shooting_range(ammo, "low", radar), shooting_range(ammo, "high", radar))
    sead = projectile_range_override(ammo, "sead", settings)
    other = projectile_range_override(ammo, "other", settings)
    if sead is None or (sead < 100 and other is None):
        return None
    if sead < 100:
        sead *= other if other >= 100 else air * other
    return max(shooting_range(ammo), air, sead)


def shooting_range(ammo, altitude="ground", radar=None, projectile=None, settings=None):
    """BattleSystemHelpers.GetAmmoShootingDistance, without target eligibility.

    Overrides below 100 are ratios; >=100 are absolute distances. Projectile
    defaults come from the active BattleSystemSettings, not guessed constants.
    """
    ground = ammo.get("GroundRange", 0) or 0
    field = {"ground": "GroundRange", "low": "LowAltRange", "high": "HighAltRange"}[altitude]
    distance = ammo.get(field) or ground
    multiplier = 1.0
    if radar and altitude != "ground":
        key = "RadarHighAltWeaponRangeModifier" if altitude == "high" else "RadarLowAltWeaponRangeModifier"
        multiplier = radar.get(key, 1.0)
    distance *= multiplier
    if projectile:
        value = projectile_range_override(ammo, projectile, settings or {})
        if value is None:
            return None
        distance = (distance * value if value < 100 else value) * multiplier
    return distance


class ConfigurationResolver:
    def _config_context(self, unit, options=None):
        entry = unit if isinstance(unit, dict) else {"Id": unit}
        base_id = entry.get("__base_unit_id", entry.get("Id"))
        base = self.id_maps.get("Units", {}).get(base_id, entry)
        if options is None:
            options = entry.get("__options")
        if options is None:
            options = self.get_unit_option_state(base_id)
        options = list(options or [])
        replacement = next((self.get_option_unit_replacement(option)[0] for option in options
                            if self.get_option_unit_replacement(option)[0] > 0), None)
        effective = self.id_maps.get("Units", {}).get(replacement, base)
        return base, effective, options

    def get_effective_unit(self, unit, options=None):
        base, effective, options = self._config_context(unit, options)
        result = dict(effective)
        result["__base_unit_id"] = base.get("Id")
        result["__options"] = options
        overrides = {"ReplaceUnitName": "HUDName", "PortraitOverride": "PortraitFileName",
                     "ThumbnailOverride": "ThumbnailFileName", "AudioPresetOverride": "AudioPreset"}
        sources = {}
        for source, target in overrides.items():
            option = next((o for o in options if o.get(source)), None)
            if option:
                result[target] = option[source]
                sources[target] = f"Options[{option.get('Id')}].{source}"
        suffixes = [o for o in options if o.get("ConcatenateWithUnitName")]
        if suffixes:
            result["HUDName"] = (result.get("HUDName") or result.get("Name") or "") + "".join(
                o["ConcatenateWithUnitName"] for o in suffixes)
            sources["HUDName"] = sources.get("HUDName", "Units.HUDName") + " + " + ", ".join(
                f"Options[{o.get('Id')}].ConcatenateWithUnitName" for o in suffixes)
        stealth = next((o for o in options if (o.get("StealthOverride") or 0) > 1.401298464324817e-45), None)
        if stealth:
            result["Stealth"] = stealth["StealthOverride"]
            sources["Stealth"] = f"Options[{stealth.get('Id')}].StealthOverride"
        result["__field_sources"] = sources
        return result

    def _linked_presets(self, unit_id, table, relation, key):
        records = [self.id_maps.get(table, {}).get(link.get(key))
                   for link in self.raw_data.get(relation, []) if link.get("UnitId") == unit_id]
        return list({r["Id"]: r for r in records if r}.values())

    def _default_presets(self, unit_id, table, relation, key):
        records = self._linked_presets(unit_id, table, relation, key)
        defaults = [r for r in records if r.get("IsDefault")]
        # Legacy tables may not contain IsDefault; deterministic fallback.
        return defaults or sorted(records, key=lambda r: r["Id"])[:1]

    def _primary_preset(self, unit, options, table, relation, key, option_keys):
        _, effective, options = self._config_context(unit, options)
        for option in options:
            for field in option_keys:
                if (option.get(field) or 0) > 0:
                    return self.id_maps.get(table, {}).get(option[field], {})
        records = self._default_presets(effective.get("Id"), table, relation, key)
        return records[0] if records else {}

    def get_unit_mobility(self, unit, option_list=None):
        return self._primary_preset(unit, option_list, "Mobility", "UnitPropulsions", "MobilityId", ("MobilityId",))

    def get_unit_armor(self, unit, option_list=None):
        return self._primary_preset(unit, option_list, "Armors", "UnitArmors", "ArmorId", ("ArmorId",))

    def get_unit_sensors(self, unit, option_list=None):
        _, effective, options = self._config_context(unit, option_list)
        main = next((o.get("MainSensorId") or o.get("SensorId") for o in options
                     if (o.get("MainSensorId") or o.get("SensorId") or 0) > 0), None)
        records = ([self.id_maps.get("Sensors", {}).get(main)] if main else
                   self._default_presets(effective.get("Id"), "Sensors", "SensorUnits", "SensorId"))
        extra = next((o["ExtraSensorId"] for o in options if (o.get("ExtraSensorId") or 0) > 0), None)
        if extra:
            records.append(self.id_maps.get("Sensors", {}).get(extra))
        return list({r["Id"]: r for r in records if r}.values())

    def get_unit_sensor(self, unit, option_list=None):
        records = self.get_unit_sensors(unit, option_list)
        if not records:
            return {}
        result = dict(records[0])
        result["Name"] = " + ".join(r.get("Name", str(r["Id"])) for r in records)
        for key in ("OpticsGround", "OpticsLowAltitude", "OpticsHighAltitude"):
            result[key] = max((r.get(key) or 0) for r in records)
        return result

    def get_unit_abilities(self, unit, option_list=None):
        _, effective, options = self._config_context(unit, option_list)
        records = [r for r in self._linked_presets(effective.get("Id"), "Abilities", "UnitAbilities", "AbilityId")
                   if r.get("IsDefault")]
        for slot in ("Ability1Id", "Ability2Id", "Ability3Id"):
            aid = next((o[slot] for o in options if (o.get(slot) or 0) > 0), None)
            ability = self.id_maps.get("Abilities", {}).get(aid)
            if ability and not ability.get("IsDefault"):
                records.append(ability)
        return list({r["Id"]: r for r in records}.values())

    def get_unit_radar(self, unit, option_list=None):
        return next((a for a in reversed(self.get_unit_abilities(unit, option_list)) if a.get("IsRadar")), {})

    def get_unit_condition_values(self, unit, option_list=None, radar_on=False, low_altitude=False, forest=False):
        effective = self.get_effective_unit(unit, option_list)
        mobility = self.get_unit_mobility(unit, option_list)
        sensor = self.get_unit_sensor(unit, option_list)
        radar = self.get_unit_radar(unit, option_list) if radar_on else {}
        values = {key: sensor.get(key) for key in ("OpticsGround", "OpticsLowAltitude", "OpticsHighAltitude")}
        if radar:
            for key, modifier in (("OpticsLowAltitude", "RadarLowAltOpticsModifier"),
                                  ("OpticsHighAltitude", "RadarHighAltOpticsModifier")):
                if values[key] is not None:
                    values[key] *= radar.get(modifier, 1)
        game = self.unit_common_configs.get("GameConfig", {}).get("fields", {})
        factor = 1.0
        acceleration_factor = 1.0
        if effective.get("Type") == 8 and low_altitude:
            factor *= game.get("HelicopterLowMultiplier", 1)
            acceleration_factor = factor
        if forest and effective.get("Type") in (2, 4):
            # UnitBuilder selects the modifier using Units.IsInfantry, not Type alone.
            category = effective.get("CategoryType")
            infantry = (effective.get("Type") == 2 or category == 1 or
                        (category == 0 and self.relation_maps["unit_squad_member"].get(effective.get("Id"))))
            key = "InfantryForestSpeedMultiplier" if infantry else "GlobalForestSpeedMultiplier"
            factor *= game.get(key, 1)
        values["MaxCrossCountrySpeed"] = (mobility.get("MaxCrossCountrySpeed") or 0) * factor
        values["Acceleration"] = (mobility.get("Acceleration") or 0) * acceleration_factor
        return values
