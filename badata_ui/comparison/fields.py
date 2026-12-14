from badata.catalog.configuration import effective_aim_times
from badata.i18n.i18n import tr
from badata_ui.catalog.detail import BaseDetailView
from badata_ui.catalog.presentation import (
    _dps_with_source, calculate_dps, get_unit_type_name, get_weapon_type_name,
)


class ComparisonFields:
    """comparison / fields behavior for ComparisonFields."""

    def _get_unit_compare_fields(self, units, condition_state=None):
        """按关联表生成单位对比行，并把场景条件归入传感器/机动参数。"""
        condition_state = condition_state or {}

        def options(unit):
            return unit.get("__options")

        def armor_record(unit):
            return self.dm.get_unit_armor(unit, options(unit))

        def mobility_record(unit):
            return self.dm.get_unit_mobility(unit, options(unit))

        def sensor_record(unit):
            return self.dm.get_unit_sensor(unit, options(unit))

        def record_fields(getter, section_label,
                          excluded=("Id", "Name", "HUDName", "ModelFileName")):
            """按所有对比项的字段并集生成逐参数字段。"""
            keys = []
            for unit in units:
                record = getter(unit) or {}
                for key in record:
                    if key not in excluded and key not in keys:
                        keys.append(key)
            fields = []
            for key in keys:
                fields.append((
                    lambda unit, dm, key=key, getter=getter: (getter(unit) or {}).get(key),
                    f"{section_label} / {BaseDetailView._translate_key(key)}",
                ))
            return fields

        armor_records = [armor_record(unit) for unit in units]
        # 装甲值为 0 的单位通常使用分区装甲数据；此时展开所有装甲参数。
        # 普通非零装甲只比较核心的装甲值和血量，避免重复比较大量方向参数。
        armor_keys = ("ArmorValue", "MaxHealthPoints")
        if any(record.get("ArmorValue", 0) == 0 for record in armor_records if record):
            armor_keys = tuple(
                key for record in armor_records for key in record
                if key not in ("Id", "Name", "HUDName", "ModelFileName")
            )
            armor_keys = tuple(dict.fromkeys(armor_keys))

        fields = [
            (lambda unit, dm: dm.compute_unit_config_stats(unit.get("Id"), unit.get("__options"))[0],
             f"{tr('基础')} / {tr('费用')}"),
            (lambda unit, dm: dm.get_effective_unit(unit).get("Stealth"),
             f"{tr('基础')} / {tr('隐蔽')}"),
        ]
        def core_compare_value(unit, dm, key):
            effective = dm.get_effective_unit(unit)
            value = effective.get(key, "—")
            if key == "CountryId":
                return dm.get_name("Countries", value)
            if key == "Type":
                return get_unit_type_name(effective)
            if isinstance(value, bool):
                return tr("是") if value else tr("否")
            return value

        for key in ("HUDName", "Name", "CountryId", "Type", "MaxStress", "InfantrySlots",
                    "Length", "Width", "Height", "Weight", "ModelFileName", "PortraitFileName",
                    "ThumbnailFileName", "AudioPreset"):
            fields.append((lambda unit, dm, key=key: core_compare_value(unit, dm, key),
                           f"{tr('基础')} / {tr(BaseDetailView._translate_key(key))}"))
        for key in armor_keys:
            fields.append((
                lambda unit, dm, key=key: (armor_record(unit) or {}).get(key, "—"),
                f"{tr('装甲')} / {tr(BaseDetailView._translate_key(key))}",
            ))

        fields.extend(record_fields(mobility_record, tr("机动")))
        fields.extend(record_fields(sensor_record, tr("传感器")))
        fields.append((lambda unit, dm: " + ".join(r.get("Name", str(r["Id"]))
                                                   for r in dm.get_unit_sensors(unit, options(unit))),
                    f"{tr('传感器')} / {tr('当前传感器来源')}"))
        def flight_record(unit):
            mobility = self.dm.get_unit_mobility(unit, options(unit))
            return self.dm.id_maps.get("FlyPresets", {}).get(mobility.get("FlyPresetId"), {})
        for getter, title in record_fields(flight_record, tr("飞行预设")):
            fields.append((lambda unit, dm, getter=getter: tr("不适用")
                           if unit.get("Type") in (2, 4, 32)
                           and not flight_record(unit) else getter(unit, dm), title))

        # 场景值按所属参数归类，而不是另建一个容易被忽略的“条件”页。
        for key, label in (("OpticsGround", "地面视野"), ("OpticsLowAltitude", "低空视野"),
                           ("OpticsHighAltitude", "高空视野")):
            fields.append((lambda unit, dm, key=key: dm.get_unit_condition_values(
                unit, options(unit), radar_on=condition_state.get("radar_on", False),
                low_altitude=condition_state.get("low_altitude", False),
                forest=condition_state.get("forest", False)).get(key, "—"),
                           f"{tr('传感器')} / {tr('条件')} / {tr(label)}"))
        for key, label in (("MaxCrossCountrySpeed", "当前状态越野速度"),
                           ("Acceleration", "当前状态加速度")):
            fields.append((lambda unit, dm, key=key: dm.get_unit_condition_values(
                unit, options(unit), radar_on=condition_state.get("radar_on", False),
                low_altitude=condition_state.get("low_altitude", False),
                forest=condition_state.get("forest", False)).get(key, "—"),
                           f"{tr('机动')} / {tr('条件')} / {tr(label)}"))
        fields.append((lambda unit, dm: ", ".join(
            f"{a.get('Name', a.get('Id'))}: {effective_aim_times(
                dm.get_unit_weapons_and_ammo_all(unit.get('Id'), unit.get('__options'))[0]['weapon'], a)[0]:g}–"
            f"{effective_aim_times(dm.get_unit_weapons_and_ammo_all(unit.get('Id'), unit.get('__options'))[0]['weapon'], a)[1]:g}s"
            for a in [p.get("ammo") for p in dm.get_unit_weapons_and_ammo_all(
                unit.get("Id"), unit.get("__options")) if p.get("ammo")][:3]),
                        f"{tr('传感器')} / {tr('当前弹药瞄准时间')}"))

        # 能力对比已改为独立的“能力对比”标签页（与武器对比相同逻辑），此处不再生成参数行。
        return fields

    @staticmethod
    def _get_weapon_compare_fields():
        fields = [
            ("Id", "ID"),
            ("Name", tr("内部名称")),
            ("HUDName", tr("HUD名称")),
            (lambda w, dm: get_weapon_type_name(w.get("Type")), tr("类型")),
            ("Description", tr("描述")),
            ("CanShootOnTheMove", tr("移动射击")),
            ("MinimalRange", tr("最小射程")),
            ("MaximalRange", tr("最大射程")),
            ("MagazineSize", tr("弹匣容量")),
            ("TimeBetweenShotsInBurst", tr("连发间隔")),
            ("ShotsPerBurstMin", tr("最小连发数")),
            ("ShotsPerBurstMax", tr("最大连发数")),
            ("AimTimeMin", tr("基础最小瞄准时间")),
            ("AimTimeMax", tr("基础最大瞄准时间")),
            ("MagazineReloadTimeMin", tr("最小装填时间")),
            ("MagazineReloadTimeMax", tr("最大装填时间")),
            (lambda w, dm: ", ".join(a.get("Name", str(a.get("Id"))) for a in
                (dm.get_first_ammo_for_weapon(w.get("Id")),) if a), tr("主弹药")),
            (lambda w, dm: ComparisonFields._weapon_ammo_summary(w, dm, "aim"), tr("实际瞄准时间")),
            (lambda w, dm: ComparisonFields._weapon_ammo_summary(w, dm, "range"), tr("弹药射程")),
            (lambda w, dm: ComparisonFields._weapon_ammo_summary(w, dm, "damage"), tr("弹药伤害/穿深")),
            (lambda w, dm: ComparisonFields._weapon_ammo_summary(w, dm, "dps"), tr("弹药DPS")),
            (lambda w, dm: calculate_dps(w, dm.get_first_ammo_for_weapon(w.get("Id")), dm)[0], tr("爆发DPS")),
            (lambda w, dm: calculate_dps(w, dm.get_first_ammo_for_weapon(w.get("Id")), dm)[1], tr("持续DPS")),
        ]
        return fields

    @staticmethod
    def _weapon_ammo_summary(weapon, dm, kind):
        records = dm.get_weapon_ammunitions(weapon.get("Id"))
        ammos = [dm.id_maps.get("Ammunitions", {}).get(r.get("AmmunitionId")) for r in records]
        ammos = [a for a in ammos if a]
        if not ammos:
            return tr("无绑定弹药")
        result = []
        for ammo in ammos:
            name = ammo.get("Name", str(ammo.get("Id")))
            if kind == "aim":
                lo, hi = effective_aim_times(weapon, ammo)
                result.append(f"{name}: {lo:g}–{hi:g}s")
            elif kind == "range":
                ranges = [ammo.get(key) or 0 for key in ("GroundRange", "LowAltRange", "HighAltRange")]
                angle = ammo.get("LaunchMarginAngle") or 0
                result.append(f"{name}: {max(ranges):g}m" + (f", ±{angle:g}°" if angle else ""))
            elif kind == "damage":
                result.append(f"{name}: {ammo.get('Damage', 0):g}/{ammo.get('PenetrationAtGroundRange', 0):g}")
            elif kind == "dps":
                burst, sustained, source = _dps_with_source(weapon, ammo, dm)
                result.append(f"{name}: {burst:.1f}/{sustained:.1f} · {source}")
        return "\n".join(result)

    @staticmethod
    def _get_ability_compare_fields(abilities):
        """按所选能力的字段并集生成对比行，保持与武器对比一致的表格式呈现。"""
        keys = []
        for ability in abilities:
            for key in ability:
                if key not in ("Id", "Name", "HUDName", "ModelFileName") and key not in keys:
                    keys.append(key)
        fields = [
            ("Id", "ID"),
            ("Name", tr("内部名称")),
            ("HUDName", tr("HUD名称")),
        ]
        for key in keys:
            fields.append((key, BaseDetailView._translate_key(key)))
        return fields

    def _get_ammo_compare_fields(self):
        return [
            ("Id", "ID"),
            ("Name", tr("内部名称")),
            ("HUDName", tr("HUD名称")),
            ("Damage", tr("伤害")),
            ("PenetrationAtGroundRange", tr("地面穿深")),
            ("MuzzleVelocity", tr("初速")),
            ("ExplosiveRadius", tr("爆炸半径")),
            (lambda a, dm: f"{tr('关联武器数: ')}{len(dm.get_ammunition_weapons(a.get('Id')))}", tr("关联武器数")),
        ]
