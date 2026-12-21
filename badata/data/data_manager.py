"""游戏数据加载、配置解析和关系索引。"""

import json
from pathlib import Path

from badata.battle.battle_rules import load_battle_rules
from badata.catalog.configuration import ConfigurationResolver
from badata.data.data_snapshot import active_resource_directory, read_common_snapshot, read_database_snapshot
from badata.battle.dps_mechanics import DEFAULT_DPS_TARGET, battle_armor_settings, estimate_dps, supports_dps_target
from badata.i18n.i18n import tr
from badata.data.mod_data import apply_mod_tables
from badata.data import indexes, publication
from badata.data.session_state import DataSession


FILE_NAMES = [
    "Units.json", "Armors.json", "Mobility.json", "FlyPresets.json",
    "Sensors.json", "Abilities.json", "Turrets.json", "Weapons.json",
    "Ammunitions.json", "Modifications.json", "Options.json", "Specializations.json",
    "Countries.json", "UnitArmors.json", "UnitPropulsions.json", "SensorUnits.json",
    "UnitAbilities.json", "TurretUnits.json", "TurretWeapons.json",
    "WeaponAmmunitions.json", "SquadMembers.json", "SquadWeapons.json",
    "SpecializationAvailabilities.json", "TransportAvailabilities.json",
]


def iter_squad_weapon_mounts(squad_weapons, squad_members):
    """Use member counts when a squad-level entry lists the same weapon."""
    member_mounts = []
    member_weapon_ids = set()
    for index, member in enumerate(squad_members, 1):
        quantity = member.get('Quantity', member.get('Count', 1)) or 1
        primary = member.get('PrimaryWeaponId')
        special = member.get('SpecialWeaponId')
        for wid, role in ((primary, '主武器'), (special if special != primary else None, '特殊武器')):
            if wid and wid > 0:
                member_weapon_ids.add(wid)
                member_mounts.append((wid, quantity, role, index))
    for row in squad_weapons:
        wid = row.get('WeaponId')
        if wid and wid > 0 and wid not in member_weapon_ids:
            yield wid, row.get('Quantity', 1), '小队武器', None
    yield from member_mounts


class DataManager(ConfigurationResolver, DataSession):
    """负责加载 JSON 数据、建立索引、解析关联、维护弹药黑名单"""

    MEMBER_REF_FIELDS = [
        "SquadMemberId", "SquadMemberIds", "SquadMemberList", "SquadMembers",
        "MemberId", "MemberIds", "PrimaryMemberId", "SecondaryMemberId",
        "TroopId", "TroopIds", "PersonnelId", "PersonnelIds",
        "InfantryId", "InfantryIds", "UnitMemberId", "UnitMemberIds",
    ]
    TURRET_ID_FIELDS = ["TurretId", "MainTurretId", "PrimaryTurretId"] + [f"Turret{i}Id" for i in range(21)]
    OPTION_WEAPON_FIELDS = ["WeaponId", "PrimaryWeaponId", "SecondaryWeaponId", "TurretWeaponId", "MainWeaponId"]

    def __init__(self, data_dir=".", *, state_dir=None):
        self.data_dir = Path(data_dir)
        self.state_dir = self.data_dir if state_dir is None else Path(state_dir)
        self.resource_dir = self.state_dir / "unity_resource_data"
        self.raw_data = {}
        self.mod_dir = None
        self.mod_error = ""
        self.id_maps = {}
        # 关系索引：详情页和筛选器会频繁查询这些关联，避免重复扫描整张表。
        self.relation_maps = {}
        self.unity_resource_path = None
        self.unity_configs = {}
        self.unity_resource_manifest = {}
        self.table_source = self.data_dir
        self.using_extracted_tables = False
        self.database_decode_error = ""
        self.unit_common_configs = {}
        self.unit_common_config_error = ""
        self._init_session(self.state_dir, DEFAULT_DPS_TARGET)
        self.load_all_data()
        if self._table_resource_dir is not None:
            self.load_unit_common_parameters(self._table_resource_dir)

    def load_unity_resources(self, resource_dir):
        """加载 Unity 资源解包 JSON，按脚本类名建立快速访问索引。"""
        root = Path(resource_dir).resolve()
        resource_dir = active_resource_directory(root)
        published = resource_dir != root
        data_path = resource_dir / "resource_configs.json"
        if not data_path.exists():
            if published:
                raise ValueError('Published snapshot is missing the resource index')
            self.unity_configs = {}
            self.unity_resource_manifest = {}
            return 0
        with data_path.open("r", encoding="utf-8") as stream:
            data = json.load(stream)
        grouped = {}
        for item in data.get("configs", []):
            if item.get("raw_file"):
                item["raw_path"] = str(resource_dir / item["raw_file"])
            grouped.setdefault(item.get("class", "Unknown"), []).append(item)
        manifest_path = resource_dir / "resource_manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding='utf-8')) if manifest_path.exists() else {}
        table_path, base_tables, database = read_database_snapshot(resource_dir, FILE_NAMES)
        if published:
            common = read_common_snapshot(resource_dir, database)
            common_error = ''
        else:
            from badata.data.unit_common_configs import load_common_configs
            try:
                common, common_error = load_common_configs(resource_dir), ''
            except (OSError, ValueError, KeyError, IndexError, StopIteration) as error:
                common, common_error = {}, str(error)
        self._publish_base(base_tables, self.build_mod_snapshot)
        self.table_source = table_path
        self._table_resource_dir = resource_dir
        self.using_extracted_tables = True
        self.unity_configs, self.unity_resource_manifest = grouped, manifest
        self.unity_resource_path = resource_dir
        self.database_decode_error = ''
        self.unit_common_configs, self.unit_common_config_error = common, common_error
        return sum(len(items) for items in grouped.values())

    def load_unit_common_parameters(self, resource_dir):
        from badata.data.unit_common_configs import load_common_configs
        self.unit_common_configs = {}
        self.unit_common_config_error = ""
        try:
            resource_dir = Path(resource_dir)
            if (resource_dir / "resource_configs.json").exists():
                self.unit_common_configs = load_common_configs(resource_dir)
            elif (resource_dir / "unit_common_configs.json").exists():
                # Packaged applications include the decoded cache and tables.
                manifest = json.loads((resource_dir / "database_manifest.json").read_text(encoding="utf-8"))
                self.unit_common_configs = read_common_snapshot(resource_dir, manifest)
        except (OSError, ValueError, KeyError, IndexError, StopIteration) as error:
            self.unit_common_config_error = str(error)

    def get_unit_common_parameters(self, unit, option_list=None):
        from badata.data.unit_common_configs import unit_config_groups, resolve_flight_altitudes
        unit = self.get_effective_unit(unit, option_list)
        option_list = unit["__options"]
        groups = unit_config_groups(unit, self.unit_common_configs)
        if unit.get("Type") != 16:
            return groups
        mobility = self.get_unit_mobility(unit.get("Id"), option_list)
        preset = self.id_maps.get("FlyPresets", {}).get(mobility.get("FlyPresetId"), {})
        result = []
        for name, fields, source in groups:
            altitudes = resolve_flight_altitudes(fields, preset) if name == "PlanesConfig" else None
            if altitudes:
                fields = {**altitudes, **fields}
                note = (f"Mobility: {mobility.get('Name')} ({mobility.get('Id')})\n"
                        f"FlyPreset: {preset.get('Name')} ({preset.get('Id')})\n"
                        f"OverrideAltitude: {preset.get('OverrideAltitude')}\n"
                        f"OverrideAltitideRatio: {preset.get('OverrideAltitideRatio')}\n"
                        f"LowAltitudeIsDefault: {preset.get('LowAltitudeIsDefault')}\n")
                if preset.get("OverrideAltitude"):
                    note += (f"High = max({fields['HighAltitude']}, {fields['HighAltitude']} + "
                             f"({fields['HighAltitude']} - {fields['LowAltitude']}) × "
                             f"{preset['OverrideAltitideRatio']}) = {altitudes['EffectiveHighAltitude']:g}\n")
                else:
                    note += f"High = PlanesConfig.HighAltitude = {altitudes['EffectiveHighAltitude']:g}\n"
                note += tr("离地目标高度；俯冲、投弹等动作中的实时高度可能不同。")
                source = {**source, "field_notes": {key: note for key in altitudes}}
            result.append((name, fields, source))
        return result

    def data_source_status(self):
        counts = ", ".join(f"{key}: {len(self.raw_data.get(key, []))}"
                           for key in ("Units", "Weapons", "Ammunitions"))
        text = f"{tr('数据源: ')}{self.table_source}\n{counts}"
        if self.mod_dir is not None:
            text += "\n" + tr("模组数据: ") + str(self.mod_dir)
            if self.battle_rules.is_freedom_arrow:
                text += "\n" + tr("机制档：Freedom Arrow（部分模拟）") + " · " + self.battle_rules.fa_version
        if self.mod_error:
            text += "\n" + tr("模组加载失败: ") + self.mod_error
        if self.unity_configs and not self.using_extracted_tables:
            text += "\n" + tr("解包结果尚未包含已解析的单位、武器、弹药数据表；原始资源对象不能直接用于性能计算。")
        if self.database_decode_error:
            text += "\n" + tr("数据库解码失败: ") + self.database_decode_error
        return text

    def get_unity_configs(self, class_name):
        """按 Unity 脚本类名读取解包对象。"""
        return self.unity_configs.get(class_name, [])

    def get_unity_raw_bytes(self, record):
        """读取对象原始 MonoBehaviour 字节。"""
        root = (self.unity_resource_path or Path()).resolve()
        path = (root / record.get("raw_file", "")).resolve()
        if path != root and root not in path.parents:
            raise ValueError("Unity 原始数据路径越界")
        return path.read_bytes()

    # ---------- 数据加载 ----------
    def load_all_data(self):
        # 以整套数据库为单位选择来源，避免新单位关联到旧版武器/弹药。
        roots = []
        decode_error = ''
        resource_dirs = [self.data_dir / "unity_resource_data"]
        if self.unity_resource_path is not None:
            resource_dirs.insert(0, self.unity_resource_path)
        for resource_dir in dict.fromkeys(resource_dirs):
            resource_root = resource_dir.resolve()
            try:
                resource_dir = active_resource_directory(resource_root)
            except (OSError, ValueError) as error:
                decode_error = str(error)
                continue
            manifest_path = resource_dir / "database_manifest.json"
            if manifest_path.is_file():
                try:
                    snapshot, tables, database = read_database_snapshot(resource_dir, FILE_NAMES)
                    if resource_dir != resource_root:
                        read_common_snapshot(resource_dir, database)
                except (OSError, ValueError) as error:
                    decode_error = str(error)
                    continue
                roots.append((snapshot, tables, resource_dir))
            else:
                roots.extend((root, None, None) for root in (resource_dir / "tables", resource_dir))
        roots.append((self.data_dir / "extracted_unit_data", None, None))
        for root, tables, resource_dir in roots:
            if tables is not None or all((root / name).is_file() for name in
                                         ("Units.json", "Weapons.json", "Ammunitions.json")):
                extracted = True
                break
        else:
            root, tables, resource_dir, extracted = self.data_dir, None, None, False
        base_tables = tables if tables is not None else self._read_loose_tables(root)
        # The old generation (including its source metadata) remains current
        # until the replacement tables and all their indexes are ready.
        self._publish_base(base_tables, self._prepare_snapshot)
        self.table_source = root
        self._table_resource_dir = resource_dir
        self.using_extracted_tables = extracted
        self.database_decode_error = decode_error

    def _read_loose_tables(self, root=None):
        if root is None:
            root = self.table_source
        base_tables = {}
        for filename in FILE_NAMES:
            key = filename.replace(".json", "")
            path = root / filename
            if not path.exists():
                base_tables[key] = []
                continue
            try:
                with path.open("r", encoding="utf-8-sig") as f:
                    records = json.load(f)
                if not isinstance(records, list) or not all(isinstance(r, dict) for r in records):
                    raise ValueError("数据表必须是对象数组")
                base_tables[key] = records
            except Exception as e:
                print(f"{tr('读取 ')}{filename}{tr(' 失败: ')}{e}")
                base_tables[key] = []
        return base_tables

    def _publish_base(self, base_tables, prepare):
        publication.publish_base(self, base_tables, prepare)

    def _select_tables(self, mod_dir):
        self.install_mod_snapshot(mod_dir, self._prepare_snapshot(self.base_tables, mod_dir))

    def _install_tables(self, mod_dir, tables, rules):
        self.raw_data = tables
        self.mod_dir = mod_dir
        self.battle_rules = rules
        self.mod_error = ""
        # This compatibility method is also used unbound with record-only doubles.
        DataSession._reset_source_state(self)

    def select_mod(self, mod_dir):
        self.install_mod_snapshot(mod_dir, self.build_mod_snapshot(self.base_tables, mod_dir))

    @classmethod
    def build_mod_snapshot(cls, base_tables, mod_dir):
        """Prepare tables and indexes without mutating a live DataManager."""
        return cls._prepare_snapshot(base_tables, mod_dir)

    @classmethod
    def _prepare_snapshot(cls, base_tables, mod_dir):
        return publication.prepare_snapshot(
            base_tables, mod_dir, overlay=apply_mod_tables,
            build_indexes=cls._build_indexes, load_rules=load_battle_rules,
        )

    def install_mod_snapshot(self, mod_dir, snapshot):
        publication.publish_snapshot(self, mod_dir, snapshot)

    def build_indexes(self):
        self.id_maps, self.relation_maps, self.weapon_unit_ids = self._build_indexes(self.raw_data)

    @staticmethod
    def _build_indexes(tables):
        return indexes.build_indexes(tables)

    # ---------- 名称获取 ----------
    def get_name(self, table, item_id):
        if item_id is None or item_id == 0:
            return tr("None / 无")
        rec = self.id_maps.get(table, {}).get(item_id)
        if not rec:
            return f"ID:{item_id}"
        return (
            rec.get("Name")
            or rec.get("HUDName")
            or rec.get("UIName")
            or rec.get("ModelFileName")
            or f"ID:{item_id}"
        )

    # ---------- 关联查询 ----------
    def get_first_ammo_for_weapon(self, weapon_id, unit_id=None):
        wa_list = list(self.relation_maps["weapon_ammo"].get(weapon_id, []))

        if unit_id:
            unit_wa = [wa for wa in wa_list if wa.get("UnitId") == unit_id]
            if unit_wa:
                wa_list = unit_wa
            else:
                # 没有单位专属弹药时，回退到全局弹药
                wa_list = [wa for wa in wa_list if wa.get("UnitId") is None]

        if not wa_list:
            return None

        best_ammo_id = self._select_best_ammo(wa_list, weapon_id)
        if best_ammo_id is None:
            best_ammo_id = wa_list[0].get("AmmunitionId")

        return self.id_maps.get("Ammunitions", {}).get(best_ammo_id)

    def get_weapon_ammunitions(self, weapon_id):
        return list(self.relation_maps["weapon_ammo"].get(weapon_id, []))

    def get_weapon_units(self, weapon_id):
        units = self.id_maps.get("Units", {})
        return [units[uid] for uid in self.weapon_unit_ids.get(weapon_id, ()) if uid and uid in units]

    def get_ammunition_weapons(self, ammo_id):
        weapon_ids = {wa.get("WeaponId") for wa in self.relation_maps["ammo_weapon"].get(ammo_id, [])}
        return [self.id_maps.get("Weapons", {}).get(wid) for wid in weapon_ids if wid]

    # ---------- 单位武器与弹药获取 ----------
    def get_unit_weapons_and_ammo_all(self, unit_id, option_list=None):
        """返回单位所有武器和所有弹药（包括黑名单），结果中带有 blacklisted 标记"""
        # 未指定配置时按单位默认配置计算，避免把全部可选炮塔叠加。
        if option_list is None:
            option_list = self.get_default_unit_options(unit_id)
        results = []
        agg = {}

        def _add_pair(w_id, source, quantity=1):
            if not w_id or w_id <= 0:
                return
            if quantity is None:
                quantity = 1
            if quantity <= 0:
                return
            w_rec = self.id_maps.get("Weapons", {}).get(w_id)
            if not w_rec:
                return
            wa_records = [wa for wa in self.relation_maps["weapon_ammo"].get(w_id, [])
                          if wa.get("UnitId") in (None, unit_id)]
            if not wa_records:
                key = (w_id, None, source)
                agg[key] = agg.get(key, 0) + quantity
            else:
                for wa in wa_records:
                    ammo_id = wa.get("AmmunitionId")
                    if not ammo_id:
                        continue
                    key = (w_id, ammo_id, source)
                    agg[key] = agg.get(key, 0) + quantity

        # 炮塔
        use_default_turrets = True
        selected_turret_ids = set()
        if option_list:
            for opt in option_list:
                for field in self.TURRET_ID_FIELDS:
                    tid = opt.get(field)
                    if tid and tid > 0:
                        selected_turret_ids.add(tid)
            if selected_turret_ids:
                use_default_turrets = False

        if use_default_turrets:
            t_units = self.relation_maps["unit_turret"].get(unit_id, [])
            for tu in t_units:
                t_id = tu.get("TurretId")
                t_weapons = self.relation_maps["turret_weapon"].get(t_id, [])
                for tw in t_weapons:
                    _add_pair(tw.get("WeaponId"), tr("炮塔"), tw.get("Quantity", 1))
        else:
            for t_id in selected_turret_ids:
                t_weapons = self.relation_maps["turret_weapon"].get(t_id, [])
                for tw in t_weapons:
                    _add_pair(tw.get("WeaponId"), tr("炮塔"), tw.get("Quantity", 1))

        # 配置直接指定武器
        option_weapon_ids = []
        if option_list:
            for opt in option_list:
                for field in self.OPTION_WEAPON_FIELDS:
                    wid = opt.get(field)
                    if wid and wid > 0:
                        option_weapon_ids.append((wid, field, opt.get("Quantity", 1)))
        for wid, field, qty in option_weapon_ids:
            _add_pair(wid, f"{tr('选项武器(')}{field})", qty)

        for wid, quantity, source, _ in iter_squad_weapon_mounts(
                self.relation_maps['unit_squad_weapon'].get(unit_id, ()),
                self.relation_maps['unit_squad_member'].get(unit_id, ())):
            _add_pair(wid, tr(source), quantity)

        for (w_id, a_id, source), quantity in agg.items():
            w_rec = self.id_maps.get("Weapons", {}).get(w_id)
            if not w_rec:
                continue
            ammo_rec = self.id_maps.get("Ammunitions", {}).get(a_id) if a_id is not None else None
            blacklisted = self.is_ammo_blacklisted(a_id) if a_id is not None else False
            results.append({
                "weapon": w_rec,
                "ammo": ammo_rec,
                "quantity": quantity,
                "source": source,
                "blacklisted": blacklisted
            })
        return results

    def get_unit_weapons_and_ammo(self, unit_id, option_list=None):
        """返回单位武器与最优弹药（自动跳过黑名单），用于DPS计算"""
        # 未指定配置时按单位默认配置计算，避免把全部可选炮塔叠加。
        if option_list is None:
            option_list = self.get_default_unit_options(unit_id)
        results = []
        agg = {}

        def _add_pair(w_id, source, quantity=1):
            if not w_id or w_id <= 0:
                return
            if quantity is None:
                quantity = 1
            if quantity <= 0:
                return
            w_rec = self.id_maps.get("Weapons", {}).get(w_id)
            if not w_rec:
                return

            wa_list = [wa for wa in self.relation_maps["weapon_ammo"].get(w_id, [])
                       if wa.get("UnitId") == unit_id]
            if wa_list:
                best_ammo_id = self._select_best_ammo(wa_list, w_id)
                if best_ammo_id:
                    key = (w_id, best_ammo_id, source)
                    agg[key] = agg.get(key, 0) + quantity
            else:
                general_wa = self.relation_maps["weapon_ammo"].get(w_id, [])
                if general_wa:
                    best_ammo_id = self._select_best_ammo(general_wa, w_id)
                    if best_ammo_id:
                        key = (w_id, best_ammo_id, source)
                        agg[key] = agg.get(key, 0) + quantity
                else:
                    key = (w_id, None, source)
                    agg[key] = agg.get(key, 0) + quantity

        # 炮塔
        use_default_turrets = True
        selected_turret_ids = set()
        if option_list:
            for opt in option_list:
                for field in self.TURRET_ID_FIELDS:
                    tid = opt.get(field)
                    if tid and tid > 0:
                        selected_turret_ids.add(tid)
            if selected_turret_ids:
                use_default_turrets = False

        if use_default_turrets:
            t_units = self.relation_maps["unit_turret"].get(unit_id, [])
            for tu in t_units:
                t_id = tu.get("TurretId")
                t_weapons = self.relation_maps["turret_weapon"].get(t_id, [])
                for tw in t_weapons:
                    _add_pair(tw.get("WeaponId"), tr("炮塔"), tw.get("Quantity", 1))
        else:
            for t_id in selected_turret_ids:
                t_weapons = self.relation_maps["turret_weapon"].get(t_id, [])
                for tw in t_weapons:
                    _add_pair(tw.get("WeaponId"), tr("炮塔"), tw.get("Quantity", 1))

        # 配置直接指定武器
        option_weapon_ids = []
        if option_list:
            for opt in option_list:
                for field in self.OPTION_WEAPON_FIELDS:
                    wid = opt.get(field)
                    if wid and wid > 0:
                        option_weapon_ids.append((wid, field, opt.get("Quantity", 1)))
        for wid, field, qty in option_weapon_ids:
            _add_pair(wid, f"{tr('选项武器(')}{field})", qty)

        for wid, quantity, source, _ in iter_squad_weapon_mounts(
                self.relation_maps['unit_squad_weapon'].get(unit_id, ()),
                self.relation_maps['unit_squad_member'].get(unit_id, ())):
            _add_pair(wid, tr(source), quantity)

        for (w_id, a_id, source), quantity in agg.items():
            w_rec = self.id_maps.get("Weapons", {}).get(w_id)
            if not w_rec:
                continue
            ammo_rec = self.id_maps.get("Ammunitions", {}).get(a_id) if a_id is not None else None
            results.append({
                "weapon": w_rec,
                "ammo": ammo_rec,
                "quantity": quantity,
                "source": source
            })
        return results

    # ---------- 配置辅助 ----------
    def _ensure_config_maps(self):
        indexes.ensure_config_maps(self)

    def get_unit_modifications(self, unit_id):
        """返回该单位的改装槽列表（按原始顺序）。"""
        self._ensure_config_maps()
        return self._modifications_by_unit.get(unit_id, [])

    def get_modification_options(self, modification_id):
        """返回某个改装槽下的全部选项。"""
        self._ensure_config_maps()
        return self._options_by_modification.get(modification_id, [])

    def get_default_option_for_modification(self, modification_id):
        """某个改装槽的默认选项（IsDefault，否则第一个）。"""
        options = self.get_modification_options(modification_id)
        if not options:
            return None
        return next((o for o in options if o.get("IsDefault")), options[0])

    def get_default_unit_options(self, unit_id):
        """按各改装槽的默认选项（IsDefault，否则第一个）组装单位的默认配置。

        与单位详情页下拉框的默认选择保持一致，用于在尚未打开过该单位时
        也能按“当前（默认）配置”计算 DPS，而不是把所有可选的炮塔配置叠加。
        """
        cache = getattr(self, "_default_option_cache", None)
        if cache is None:
            cache = {}
            self._default_option_cache = cache
        if unit_id in cache:
            return cache[unit_id]

        defaults = []
        for mod in self.get_unit_modifications(unit_id):
            chosen = self.get_default_option_for_modification(mod.get("Id"))
            if chosen is not None:
                defaults.append(chosen)
        cache[unit_id] = defaults
        return defaults

    def compute_unit_config_stats(self, unit_id, option_list=None):
        """计算单位在当前配置下的费用与时间修正。

        选项的 Cost / TimeModifierRefund / TimeModifierResurrect 视为相对基础单位的
        增量，故结果 = 单位基础值 + 各选中选项的增量之和；未指定配置时使用默认配置。
        """
        unit = self.id_maps.get("Units", {}).get(unit_id, {})
        if option_list is None:
            option_list = self.get_default_unit_options(unit_id)
        cost = unit.get("Cost") or 0
        refund = unit.get("TimeModifierRefund") or 0
        resurrect = unit.get("TimeModifierResurrect") or 0
        for opt in (option_list or []):
            if not opt:
                continue
            cost += opt.get("Cost") or 0
            refund += opt.get("TimeModifierRefund") or 0
            resurrect += opt.get("TimeModifierResurrect") or 0
        return cost, refund, resurrect

    def get_option_unit_replacement(self, option):
        replace_id = (
            option.get("ReplaceUnitId")
            or option.get("ReplacementUnitId")
            or option.get("ReplaceUnit")
            or 0
        )
        if not replace_id or replace_id <= 0:
            return 0, None
        unit_rec = self.id_maps.get("Units", {}).get(replace_id)
        return replace_id, unit_rec

    def get_squad_member_change_info(self, option):
        """从 Options 记录中提取小队成员变动信息"""
        member_ids = []
        field_candidates = list(self.MEMBER_REF_FIELDS)

        def _collect_member_id(v, field, out):
            if isinstance(v, dict):
                for k2, v2 in v.items():
                    if k2.lower() in ("id", "squadmemberid", "memberid") and isinstance(v2, (int, str)) and str(v2).isdigit():
                        out.append((field, int(v2)))
                return
            if isinstance(v, (int, str)) and str(v).isdigit() and int(v) > 0:
                out.append((field, int(v)))

        def add_ids(field, value):
            if value is None:
                return
            if isinstance(value, list):
                for v in value:
                    _collect_member_id(v, field, member_ids)
            elif isinstance(value, str):
                if ',' in value:
                    for part in value.split(','):
                        part = part.strip()
                        if part.isdigit():
                            member_ids.append((field, int(part)))
                else:
                    _collect_member_id(value, field, member_ids)
            else:
                _collect_member_id(value, field, member_ids)

        for field in field_candidates:
            add_ids(field, option.get(field))

        # 兜底：扫描所有包含相关关键字的键
        for key, value in option.items():
            kl = key.lower()
            if any(token in kl for token in ["quad", "ember", "roop", "erson", "nfantry"]):
                if key not in field_candidates:
                    add_ids(key, value)

        result = []
        for field, mid in member_ids:
            rec = self.id_maps.get("SquadMembers", {}).get(mid)
            result.append({"field": field, "member_id": mid, "record": rec})
        return result

    # ---------- 弹药选择辅助 ----------
    def _select_best_ammo(self, wa_list, weapon_id):
        """Choose the highest expected damage for the active target; skip excluded rounds."""
        settings = battle_armor_settings(self)
        weapon = self.id_maps.get("Weapons", {}).get(weapon_id) or {}
        best_id = None
        best_score = (False, -1.0)
        for wa in wa_list:
            ammo_id = wa.get("AmmunitionId")
            if not ammo_id:
                continue
            if self.is_ammo_blacklisted(ammo_id):
                continue
            ammo = self.id_maps.get("Ammunitions", {}).get(ammo_id)
            if not ammo:
                continue
            # Keep an incompatible round only as a zero-DPS explanation when no compatible round exists.
            compatible = supports_dps_target(ammo, self.dps_target)
            score = (compatible, estimate_dps(weapon, ammo, self.dps_target, settings)[1] if compatible else 0.0)
            if score > best_score:
                best_score = score
                best_id = ammo_id
        return best_id
