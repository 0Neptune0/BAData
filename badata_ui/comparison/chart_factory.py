from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import QLabel, QTabWidget
from badata.battle.trajectory_preview import DEFAULT_GRAVITY, MISSILE_TYPES, ammo_number
from badata.data.data_manager import DataManager
from badata.i18n.i18n import tr
from badata_ui.catalog.presentation import calculate_dps
from badata_ui.charts.comparison import ComparisonBarChartWidget, UnitResistanceChartPanel
from badata_ui.charts.damage import PenetrationDistanceChartWidget
from badata_ui.charts.performance import MultiUnitDPSChartWidget
from badata_ui.charts.range_display import WeaponRangeWidget
from badata_ui.charts.turn_panels import TurnChartPanel, TurnRadiusComparePanel
from badata_ui.comparison.artwork import _COMPARE_THUMBNAIL_SIZE
from badata_ui.comparison.panels import AmmoPerfChartPanel, ArmorDamageChartPanel
from badata_ui.record_artwork import ArtworkIcons
from badata_ui.trajectory_charts import (
    MountedAmmoCharts, TrajectoryComparison, TrajectoryPanel, ammunition_envelope,
    missile_trajectory_section, mounted_chart_ammunition, mounted_flight_band,
)


from badata_ui.charts.catalog import title as chart_title


class ComparisonChartFactory:
    """comparison / chart factory behavior for CompareDialog."""

    def _create_chart_widget(self, chart_type, params):
        """为指定类型创建图表控件"""
        if chart_type.startswith('telemetry_'):
            from badata_ui.charts.workbench import Panel
            entries = [(item, self._entry_options(item) or []) for item in self.items]
            return Panel(self.dm, self.data_key, entries, int(chart_type.split('_')[1]), fixed=True)
        if chart_type == "unit_radar":
            from badata_ui.comparison.radar import LoadoutRadar
            return LoadoutRadar(self)
        if chart_type == "dps_distance":
            return self._create_dps_distance_chart(params)
        elif chart_type == "ammo_perf":
            return self._create_ammo_perf_chart(params)
        elif chart_type == "armor_damage":
            return self._create_armor_damage_chart(params)
        elif chart_type == "weapon_range":
            return self._create_weapon_range_chart()
        elif chart_type in ("mounted_envelope", "mounted_trajectory"):
            return self._create_mounted_chart(chart_type.removeprefix("mounted_"))
        elif chart_type == "trajectory_overlay":
            return self._create_mounted_chart("trajectory", overlay=True)
        elif chart_type in ("turn_radius", "turn_time", "turn_arc"):
            return self._create_turn_chart(chart_type)
        elif chart_type == "penetration_distance":
            return self._create_penetration_chart()
        elif chart_type == "unit_resistance":
            return UnitResistanceChartPanel(self.dm, self.items)
        elif chart_type in ("unit_burst_bar", "unit_sustained_bar", "weapon_burst_bar",
                            "weapon_sustained_bar", "ammo_damage_bar", "ammo_penetration_bar"):
            return self._create_performance_bar_chart(chart_type)
        return None

    def _mounted_chart_loadouts(self):
        loadouts = []
        for entry in self.items:
            options = self._entry_options(entry)
            effective = self.dm.get_effective_unit(entry, options)
            pairs = self.dm.get_unit_weapons_and_ammo_all(effective.get("Id"), options)
            loadouts.append((entry, effective, options, pairs))
        return loadouts

    def _create_mounted_chart(self, mode, *, overlay=False):
        settings = self.dm.unit_common_configs.get("BattleSystemSettings", {}).get("fields", {})
        tabs = QTabWidget()
        tabs.setIconSize(QSize(*_COMPARE_THUMBNAIL_SIZE))
        icons = ArtworkIcons(tabs)

        def add_tab(panel, name, kind, record):
            index = tabs.addTab(panel, name)
            icons.request(kind, record, lambda icon: tabs.setTabIcon(index, icon), size=_COMPARE_THUMBNAIL_SIZE)

        sources = []
        projectile_records = getattr(self.dm, "id_maps", {}).get("Ammunitions", {}).values()
        if self.data_key == "Ammunitions":
            for ammo in mounted_chart_ammunition([{"ammo": item} for item in self.items], mode):
                name = self._display_name(ammo)
                if mode == "envelope":
                    _, panel = ammunition_envelope(ammo, settings)
                elif ammo["TrajectoryType"] in MISSILE_TYPES:
                    _, panel = missile_trajectory_section(ammo, settings,
                        launchers=tuple(w for w in self.dm.get_ammunition_weapons(ammo["Id"]) if w),
                        projectile_records=projectile_records)
                else:
                    panel = TrajectoryPanel(ammo, ammo_number(settings, "G") or DEFAULT_GRAVITY)
                add_tab(panel, name, 'ammo', ammo)
                sources.append((name, panel))
            return (TrajectoryComparison(tabs, sources) if overlay else tabs) if sources else None
        for entry, effective, options, pairs in self._mounted_chart_loadouts():
            records = mounted_chart_ammunition(pairs, mode)
            if records:
                panel = MountedAmmoCharts(records, settings, mode, airborne=effective.get("Type") in (8, 16),
                                          flight_band=mounted_flight_band(self.dm, effective, options),
                                          radar=self.dm.get_unit_radar(entry, options),
                                          projectile_records=projectile_records)
            else:
                panel = QLabel(tr("当前挂载没有适用于此图表的弹药"))
                panel.setAlignment(Qt.AlignCenter)
                panel.setWordWrap(True)
            name = self._display_name(entry)
            add_tab(panel, name, 'unit', effective)
            if records:
                sources.append((name, panel))
        if overlay and sources:
            return TrajectoryComparison(tabs, sources)
        return tabs if tabs.count() else None

    def _create_weapon_range_chart(self):
        pairs = []
        if self.data_key == "Units":
            for item in self.items:
                pairs.extend(self.dm.get_unit_weapons_and_ammo_all(
                    item.get("Id"), self._entry_options(item)))
        elif self.data_key == "Weapons":
            for item in self.items:
                for relation in self.dm.get_weapon_ammunitions(item.get("Id")):
                    ammo = self.dm.id_maps.get("Ammunitions", {}).get(relation.get("AmmunitionId"))
                    if ammo:
                        pairs.append({"weapon": item, "ammo": ammo, "quantity": 1})
        return WeaponRangeWidget(pairs) if pairs else None

    def _display_name(self, record):
        return (record.get("__display")
                or record.get("Name") or record.get("HUDName") or f"ID:{record.get('Id')}")

    def _unit_dps_inputs(self, unit):
        effective = self.dm.get_effective_unit(unit, self._entry_options(unit))
        return self.dm.get_unit_weapons_and_ammo(effective.get('Id'), effective.get('__options'))

    def _get_unit_dps(self, unit):
        burst = sustained = 0.0
        for pair in self._unit_dps_inputs(unit):
            b_dps, s_dps = calculate_dps(pair.get("weapon"), pair.get("ammo"), self.dm)
            quantity = pair.get("quantity", 1)
            burst += b_dps * quantity
            sustained += s_dps * quantity
        return burst, sustained

    def get_weapon_dps(self, weapon):
        ammo = self.dm.get_first_ammo_for_weapon(weapon.get("Id"))
        return calculate_dps(weapon, ammo, self.dm) if ammo else (0.0, 0.0)

    def _create_performance_bar_chart(self, chart_type):
        records = []
        title = chart_title(self.data_key, chart_type)
        unit = ""
        if chart_type in ("unit_burst_bar", "unit_sustained_bar"):
            sustained = chart_type == "unit_sustained_bar"
            unit = "DPS"
            for item in self.items:
                burst, sustain = self._get_unit_dps(item)
                records.append((self._display_name(item), sustain if sustained else burst))
        elif chart_type in ("weapon_burst_bar", "weapon_sustained_bar"):
            sustained = chart_type == "weapon_sustained_bar"
            unit = "DPS"
            for item in self.items:
                burst, sustain = self.get_weapon_dps(item)
                records.append((self._display_name(item), sustain if sustained else burst))
        elif chart_type == "ammo_damage_bar":
            unit = tr("伤害")
            for item in self.items:
                records.append((self._display_name(item), DataManager._get_infantry_damage(item)))
        elif chart_type == "ammo_penetration_bar":
            unit = "mm"
            for item in self.items:
                value = item.get("PenetrationAtGroundRange") or item.get("PenetrationAt100m") or 0
                records.append((self._display_name(item), value))
        return ComparisonBarChartWidget(
            title, records, unit, series_keys=[self._entry_key(item) for item in self.items],
            series_artwork={self._entry_key(item): self._comparison_artwork(item) for item in self.items})

    def _create_penetration_chart(self):
        """创建弹药穿深随距离变化图"""
        if self.data_key == "Ammunitions":
            ammo_records = [a for a in self.items if a]
        elif self.data_key == "Weapons":
            ammo_records = []
            for weapon in self.items:
                ammo = self.dm.get_first_ammo_for_weapon(weapon.get("Id"))
                if ammo:
                    ammo_records.append(ammo)
        else:
            return None

        if not ammo_records:
            return None
        chart = PenetrationDistanceChartWidget(self.dm, ammo_records)
        return chart

    def _create_dps_distance_chart(self, params):
        if not self.items:
            return None
        chart = MultiUnitDPSChartWidget(self.dm, self.items)
        chart.set_armor_values(params["kinetic"], params["chemical"])
        return chart

    def _create_ammo_perf_chart(self, params):
        """创建弹药性能随距离变化图"""
        if self.data_key == "Ammunitions":
            unit_weapon_groups = []
            for ammo in self.items:
                if not ammo:
                    continue
                ammo_id = ammo.get("Id")
                ammo_name = ammo.get("Name") or f"ID:{ammo_id}"
                pseudo_weapon = {"Name": ammo_name, "Id": ammo_id}
                unit_weapon_groups.append({
                    "unit": {"Name": ammo_name, "Id": ammo_id},
                    "heading_artwork": ('ammo', ammo),
                    "weapon_groups": [
                        {
                            "weapon": pseudo_weapon,
                            "artwork": ('ammo', ammo),
                            "pairs": [{"weapon": pseudo_weapon, "ammo": ammo, "quantity": 1}]
                        }
                    ]
                })
            if not unit_weapon_groups:
                return None
            return AmmoPerfChartPanel(
                self.dm,
                unit_weapon_groups,
                params["kinetic"],
                params["chemical"]
            )

        if self.data_key == "Weapons":
            # 武器对比：直接按武器的绑定弹药(WeaponAmmunitions)建立分组，
            # 不能复用单位关联查询，否则武器 Id 会撞上同号的单位 Id 而绑定到无关弹药。
            weapon_groups = []
            for weapon in self.items:
                if not weapon:
                    continue
                w_id = weapon.get("Id")
                w_name = self._display_name(weapon)
                pairs = []
                seen_ammo = set()
                for wa in self.dm.get_weapon_ammunitions(w_id):
                    ammo_id = wa.get("AmmunitionId")
                    if not ammo_id or ammo_id in seen_ammo:
                        continue
                    ammo_rec = self.dm.id_maps.get("Ammunitions", {}).get(ammo_id)
                    if not ammo_rec:
                        continue
                    seen_ammo.add(ammo_id)
                    pairs.append({"weapon": weapon, "ammo": ammo_rec, "quantity": 1})
                if not pairs:
                    continue
                weapon_groups.append({
                    "unit": {"Name": w_name, "Id": w_id},
                    "heading_artwork": ('weapon', weapon),
                    "weapon_groups": [{"weapon": weapon, "pairs": pairs}],
                })
            if not weapon_groups:
                return None
            return AmmoPerfChartPanel(
                self.dm,
                weapon_groups,
                params["kinetic"],
                params["chemical"]
            )

        # 单位对比
        unit_map = {}
        for unit in self.items:
            u_id = unit.get("Id")
            option_list = self._entry_options(unit)
            effective_unit_id = u_id
            if option_list:
                for opt in option_list:
                    replace_id, _ = self.dm.get_option_unit_replacement(opt)
                    if replace_id > 0:
                        effective_unit_id = replace_id
                        break

            weapon_pairs = self.dm.get_unit_weapons_and_ammo_all(effective_unit_id, option_list)
            if u_id not in unit_map:
                unit_map[u_id] = {"unit": unit, "heading_artwork": self._comparison_artwork(unit), "weapon_groups": []}

            weapon_map = {}
            for pair in weapon_pairs:
                weapon = pair["weapon"]
                w_id = weapon.get("Id")
                if w_id not in weapon_map:
                    weapon_map[w_id] = {"weapon": weapon, "pairs": []}
                weapon_map[w_id]["pairs"].append(pair)

            unit_map[u_id]["weapon_groups"] = list(weapon_map.values())

        if not unit_map:
            return None

        unit_weapon_groups = list(unit_map.values())
        return AmmoPerfChartPanel(
            self.dm,
            unit_weapon_groups,
            params["kinetic"],
            params["chemical"]
        )

    def _create_armor_damage_chart(self, params):
        """创建伤害随装甲厚度/距离变化图（弹药对比用距离横轴并区分抗穿抗破）。"""
        if self.data_key == "Ammunitions":
            weapon_groups = []
            for ammo in self.items:
                if not ammo:
                    continue
                ammo_id = ammo.get("Id")
                ammo_name = ammo.get("Name") or f"ID:{ammo_id}"
                pseudo_weapon = {"Name": ammo_name, "Id": ammo_id}
                weapon_groups.append({
                    "unit": {"Name": ammo_name, "Id": ammo_id},
                    "heading_artwork": ('ammo', ammo),
                    "weapon_groups": [
                        {
                            "weapon": pseudo_weapon,
                            "artwork": ('ammo', ammo),
                            "pairs": [{"weapon": pseudo_weapon, "ammo": ammo, "quantity": 1}]
                        }
                    ]
                })
            if not weapon_groups:
                return None
            return ArmorDamageChartPanel(
                self.dm,
                weapon_groups,
                distance=params["distance"],
                x_axis="distance",
                kinetic_armor=params["kinetic"],
                chemical_armor=params["chemical"]
            )

        if self.data_key == "Weapons":
            ammo_by_id = self.dm.id_maps.get("Ammunitions", {})
            groups = []
            for weapon in self.items:
                ids = dict.fromkeys(link.get("AmmunitionId")
                                    for link in self.dm.get_weapon_ammunitions(weapon.get("Id")))
                pairs = [{"weapon": weapon, "ammo": ammo_by_id[ammo_id], "quantity": 1}
                         for ammo_id in ids if ammo_id in ammo_by_id]
                if pairs:
                    groups.append({"unit": weapon, "heading_artwork": ('weapon', weapon),
                                   "weapon_groups": [{"weapon": weapon, "pairs": pairs}]})
            return ArmorDamageChartPanel(
                self.dm, groups, distance=params["distance"],
                max_kinetic_armor=params["max_kinetic_armor"],
                max_chemical_armor=params["max_chemical_armor"]) if groups else None

        unit_map = {}
        for unit in self.items:
            u_id = unit.get("Id")
            option_list = self._entry_options(unit)
            effective_unit_id = u_id
            if option_list:
                for opt in option_list:
                    replace_id, _ = self.dm.get_option_unit_replacement(opt)
                    if replace_id > 0:
                        effective_unit_id = replace_id
                        break

            weapon_pairs = self.dm.get_unit_weapons_and_ammo_all(effective_unit_id, option_list)
            if u_id not in unit_map:
                unit_map[u_id] = {"unit": unit, "heading_artwork": self._comparison_artwork(unit), "weapon_groups": []}

            weapon_map = {}
            for pair in weapon_pairs:
                weapon = pair["weapon"]
                w_id = weapon.get("Id")
                if w_id not in weapon_map:
                    weapon_map[w_id] = {"weapon": weapon, "pairs": []}
                weapon_map[w_id]["pairs"].append(pair)

            unit_map[u_id]["weapon_groups"] = list(weapon_map.values())

        if not unit_map:
            return None

        unit_weapon_groups = list(unit_map.values())
        return ArmorDamageChartPanel(
            self.dm,
            unit_weapon_groups,
            distance=params["distance"],
            max_kinetic_armor=params["max_kinetic_armor"],
            max_chemical_armor=params["max_chemical_armor"]
        )

    def _create_turn_radius_chart(self):
        return TurnRadiusComparePanel(self.dm, self.items)

    def _create_turn_chart(self, chart_type):
        panel = TurnChartPanel(self.dm, self.items, chart_type, self._set_turn_speed)
        self.turn_chart_panels.append(panel)
        if self.turn_speed is None:
            self.turn_speed = panel.slider.value()
        else:
            panel.set_speed(self.turn_speed)
        return panel

    def _set_turn_speed(self, speed):
        self.turn_speed = float(speed)
        for panel in list(self.turn_chart_panels):
            try:
                panel.set_speed(self.turn_speed)
            except RuntimeError:
                pass
