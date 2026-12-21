import math
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QListWidgetItem
from badata.i18n.i18n import get_language, tr
from badata_ui.catalog.presentation import calculate_dps, get_unit_type_name, get_weapon_type_name
from badata_ui.catalog.unit.browser import filter_label, matches_profile
from badata_ui.catalog.unit.profiles import UnitProfiles, local
from badata_ui.trajectory_charts import get_trajectory_type_name
from badata_ui.view_filters import filter_browser_records, sort_browser_records


class CatalogFilters:
    """catalog / filters behavior for GenericExplorerWidget."""

    def get_item_category(self, item):
        if self.data_key == "Units":
            c_id = item.get("CountryId")
            return self.dm.get_name("Countries", c_id) if c_id else tr("其他国家")
        elif self.data_key == "Weapons":
            # 改为按武器类型分类
            return get_weapon_type_name(item.get("Type"))
        elif self.data_key == "Ammunitions":
            traj = item.get("TrajectoryType")
            return get_trajectory_type_name(traj) if traj is not None else tr("通用弹药")
        return tr("默认")

    def get_item_dps(self, item):
        if self.data_key == "Units":
            u_id = item.get("Id")
            option_list = self.dm.get_unit_option_state(u_id)
            effective_unit_id = u_id
            if option_list:
                for opt in option_list:
                    replace_id, _ = self.dm.get_option_unit_replacement(opt)
                    if replace_id > 0:
                        effective_unit_id = replace_id
                        break
            weapon_pairs = self.dm.get_unit_weapons_and_ammo(effective_unit_id, option_list)
            total_burst = 0.0
            total_sustained = 0.0
            for pair in weapon_pairs:
                b_dps, s_dps = calculate_dps(pair["weapon"], pair["ammo"], self.dm)
                qty = pair.get("quantity", 1)
                total_burst += b_dps * qty
                total_sustained += s_dps * qty
            return total_burst, total_sustained
        elif self.data_key == "Weapons":
            w_id = item.get("Id")
            ammo = self.dm.get_first_ammo_for_weapon(w_id)
            if ammo is None or self._optional_number(ammo.get("Damage")) is None:
                return None, None
            try:
                return tuple(self._optional_number(value) for value in calculate_dps(item, ammo, self.dm))
            except (TypeError, ValueError, OverflowError):
                return None, None
        return 0.0, 0.0

    @staticmethod
    def _optional_number(value):
        if value is None or isinstance(value, bool):
            return None
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            return None
        return number if math.isfinite(number) else None

    def _ammo_sort_value(self, ammo, sort_mode):
        if sort_mode in (2, 3):
            return self._optional_number(ammo.get("Damage"))
        # 同武器射程图：取地面、低空、高空射程的最大原始值。
        return max((value for key in ("GroundRange", "LowAltRange", "HighAltRange")
                    if (value := self._optional_number(ammo.get(key))) is not None and value >= 0),
                   default=None)

    def reload_records(self):
        """Refresh source-dependent facet options and restore selection by record ID."""
        self._dps_refresh_pending = False
        self._catalog_scroll = None
        if self.data_key == 'Units':
            self.profiles = UnitProfiles(self.dm)
            self.unit_filters = {}
            self._only_favorites.setChecked(False)
            blocked = self._cost_cap.blockSignals(True)
            self._cost_cap.setCurrentIndex(0)
            self._cost_cap.blockSignals(blocked)
        self.init_categories()
        self._refresh_filter_tooltips()
        self.filter_items()

    def init_categories(self):
        items = self.dm.raw_data.get(self.data_key, [])
        # Keep a representative record for retranslation in the same pass.
        self._category_records = {}
        self._type_records = {}
        self._reset_filter_cache()
        for item in items:
            self._category_records.setdefault(self.get_item_category(item), item)
            if self.data_key == 'Units':
                self._type_records.setdefault(get_unit_type_name(item), item)
        self._set_facet(self.category_combo, tr('全部国家' if self.data_key == 'Units' else '全部类别'),
                        self._category_records)
        if self.data_key == 'Units':
            self._set_facet(self.unit_type_combo, tr('全部类别'), self._type_records)
        if self.nationality_combo is not None:
            names = set()
            for item in items:
                names.update(self._get_item_country_names(item))
            # Option discovery is transient. Resolve live relationships lazily
            # on the first actual filter, then reuse them across selections.
            self._filter_weapon_countries.clear()
            self._set_facet(self.nationality_combo, tr('全部国家'), names)

    @staticmethod
    def _set_facet(combo, first, values):
        blocked = combo.blockSignals(True)
        try:
            combo.clear()
            combo.addItem(first)
            combo.addItems(sorted(values))
        finally:
            combo.blockSignals(blocked)

    def _reset_filter_cache(self):
        self._filter_indexes = self.dm.id_maps
        self._filter_language = get_language()
        self._filter_country_cache = {}
        self._filter_categories = {}
        self._filter_unit_types = {}
        self._filter_weapon_countries = {}
        self._filter_dps_cache = {}

    def _schedule_filter(self):
        self._filter_timer.start()

    def _apply_filter_controls(self):
        self.filter_items()

    def filter_items(self, *, restore_selection=None):
        self._filter_timer.stop()
        current = self.item_list.currentItem()
        current_id = current.data(Qt.UserRole) if current is not None else None
        selected_ids = {item.data(Qt.UserRole) for item in self.item_list.selectedItems()}
        if restore_selection is not None:
            current_id, selected_ids = restore_selection
            self._hidden_selection.clear()
        elif len(selected_ids) > 1 or self._hidden_selection:
            selected_ids |= self._hidden_selection
        items = self.dm.raw_data.get(self.data_key, [])
        language = get_language()
        if (getattr(self, '_filter_indexes', None) is not self.dm.id_maps
                or getattr(self, '_filter_language', None) != language):
            self._reset_filter_cache()

        def cached_value(cache, resolve, item):
            item_id = item.get('Id')
            if item_id not in cache:
                cache[item_id] = resolve(item)
            return cache[item_id]

        matches = filter_browser_records(
            items, self.search_input.text(),
            category=self.category_combo.currentText(),
            unit_type=self.unit_type_combo.currentText() if self.data_key == 'Units' else None,
            country=self.nationality_combo.currentText() if self.nationality_combo is not None else None,
            category_for=lambda item: cached_value(self._filter_categories, self.get_item_category, item),
            unit_type_for=lambda item: cached_value(self._filter_unit_types, get_unit_type_name, item),
            countries_for=lambda item: cached_value(self._filter_country_cache, self._get_item_country_names, item),
        )

        if self.data_key == 'Units':
            if self._only_favorites.isChecked():
                matches = [row for row in matches if row['Id'] in self._favorite_ids]
            cap = self._cost_cap.currentData()
            if cap is not None:
                matches = [row for row in matches
                           if (cost := self.profiles.default(row['Id'])['cost']) is not None and cost <= cap]
        if self.unit_filters:
            matches = [row for row in matches if matches_profile(self.profiles, row['Id'], self.unit_filters)]
        sort_mode = self.sort_combo.currentIndex()
        numeric_values = {}
        numeric_value_for = None
        if sort_mode in (2, 3, 4, 5):
            if self.data_key == "Ammunitions":
                numeric_values = {item.get("Id"): self._ammo_sort_value(item, sort_mode) for item in matches}

                def numeric_value_for(item):
                    return numeric_values[item.get("Id")]
            else:
                dps_index = 0 if sort_mode in (2, 3) else 1
                blacklist = tuple(self.dm.AMMO_BLACKLIST)
                if getattr(self, '_filter_dps_blacklist', None) != blacklist:
                    self._filter_dps_cache.clear()
                    self._filter_dps_blacklist = blacklist
                numeric_values = {item.get("Id"): self._cached_filter_dps(item) for item in matches}

                def numeric_value_for(item):
                    return numeric_values[item.get("Id")][dps_index]
        self.filtered_items = sort_browser_records(matches, sort_mode, numeric_value_for=numeric_value_for)

        updates_enabled = self.item_list.updatesEnabled()
        # A stacked page can inherit a temporary paint suspension during show.
        # Explicitly disabling the child then would outlive the parent's suspension.
        if updates_enabled:
            self.item_list.setUpdatesEnabled(False)
        blocked = self.item_list.blockSignals(True)
        try:
            self._browser_icons.clear()
            self._browser_icon_rows.clear()
            self.item_list.clear()
            for item in self.filtered_items:
                list_item = QListWidgetItem(self._get_item_display_text(item, numeric_values))
                list_item.setData(Qt.UserRole, item.get("Id"))
                if self.data_key == 'Weapons' and numeric_value_for is not None:
                    list_item.setData(Qt.UserRole + 1, numeric_value_for(item))
                metadata = [f"ID: {item.get('Id')}"]
                if item.get('HUDName') and item.get('Name') and item['Name'] != item['HUDName']:
                    metadata.append(item['Name'])
                list_item.setToolTip("\n".join([list_item.text(), *metadata]))
                self.item_list.addItem(list_item)

            if len(selected_ids) > 1 or self._hidden_selection:
                visible_ids = {item.get('Id') for item in self.filtered_items}
                self._hidden_selection = (selected_ids - visible_ids) & {item.get('Id') for item in items}
            restore_row = 0 if current_id is None else next(
                (row for row, item in enumerate(self.filtered_items) if item.get("Id") == current_id),
                0,
            )
            if self.item_list.count() > 0:
                self.item_list.setCurrentRow(restore_row)
                if restore_selection is not None or len(selected_ids) > 1 or self._hidden_selection or (self.data_key != "Units" and selected_ids):
                    surviving = [self.item_list.item(row) for row, item in enumerate(self.filtered_items)
                                 if item.get("Id") in selected_ids]
                    self.item_list.clearSelection()
                    for item in surviving:
                        item.setSelected(True)
            else:
                self._navigation_receipt.hide()
        finally:
            self.item_list.blockSignals(blocked)
            if updates_enabled:
                self.item_list.setUpdatesEnabled(True)
        self._queue_browser_icons()
        self.update_compare_button()
        self._update_filter_feedback()
        self._preview_selection()

    def _queue_browser_icons(self, *_):
        if self.data_key in ('Units', 'Weapons', 'Ammunitions'):
            self._browser_icon_timer.start(0)

    def _load_visible_browser_icons(self):
        kind = {'Units': 'unit', 'Weapons': 'weapon', 'Ammunitions': 'ammo'}.get(self.data_key)
        view = self.item_list
        if kind is None or not view.isVisible() or not view.count():
            return
        viewport = view.viewport().rect()
        index = view.indexAt(viewport.topLeft())
        for row in range(max(0, index.row()), view.count()):
            widget_item = view.item(row)
            rect = view.visualItemRect(widget_item)
            if rect.top() > viewport.bottom():
                break
            if row in self._browser_icon_rows or not rect.intersects(viewport):
                continue
            self._browser_icon_rows.add(row)
            self._browser_icons.request(kind, self.filtered_items[row], widget_item.setIcon,
                                        size=(view.iconSize().width(), view.iconSize().height()))

    def _update_filter_feedback(self):
        query = self.search_input.text().strip()
        conditions = [tr("搜索：{value}").format(value=query)] if query else []
        if self.data_key == 'Units' and self._only_favorites.isChecked():
            conditions.append(local('★ 收藏', '★ Favorites'))
        if self.unit_filters:
            conditions.append(filter_label(self.dm, self.unit_filters))
        conditions.extend(combo.currentText() for combo in self._filter_combos[:-1] if combo.currentIndex() > 0)
        if self.sort_combo.currentIndex() > 0:
            conditions.append(tr("排序：{value}").format(value=self.sort_combo.currentText()))
        total = len(self.dm.raw_data.get(self.data_key, []))
        shown = len(self.filtered_items)
        counts = tr("匹配 {shown} / {total} 项").format(shown=shown, total=total)
        summary = " · ".join([counts, *conditions])
        if self.data_key == 'Units':
            summary = local('默认配装', 'Default loadout') + ' · ' + summary
        if self._filter_summary.text() != summary:
            self._filter_summary.setText(summary)
        self._filter_summary.setVisible(self._index_browser is None or bool(conditions) or self.data_key != 'Units')
        self._reset_filters_button.setEnabled(bool(conditions))
        self._reset_filter_action.setEnabled(bool(conditions))
        self._filter_more.setEnabled(bool(conditions))
        self._record_empty.setText(tr("没有符合条件的条目。可重置筛选与排序。") if total
                                   else tr("当前数据源没有此类记录。可切换数据源。"))
        self._record_empty.setVisible(not shown)

    def _cached_filter_dps(self, item):
        item_id = item.get('Id')
        options = self.dm.get_unit_option_state(item_id) if self.data_key == 'Units' else None
        context = (self.dm.dps_target, None if options is None else tuple(opt.get('Id') for opt in options))
        entry = self._filter_dps_cache.get(item_id)
        if entry is None or entry[0] != context or entry[1] is not item:
            entry = (context, item, self.get_item_dps(item))
            self._filter_dps_cache[item_id] = entry
        return entry[2]

    def _get_item_country_names(self, item):
        if self.data_key == 'Weapons':
            weapon_ids = (item.get('Id'),)
        else:
            weapon_ids = (weapon.get('Id') for weapon in self.dm.get_ammunition_weapons(item.get('Id')) if weapon)
        country_names = set()
        for weapon_id in weapon_ids:
            if weapon_id not in self._filter_weapon_countries:
                self._filter_weapon_countries[weapon_id] = {
                    self.dm.get_name('Countries', unit['CountryId'])
                    for unit in self.dm.get_weapon_units(weapon_id) if unit and unit.get('CountryId')
                }
            country_names.update(self._filter_weapon_countries[weapon_id])
        return country_names

    def _get_item_display_text(self, item, numeric_values=None):
        sort_mode = self.sort_combo.currentIndex()
        item_id = item.get('Id')
        name = item.get('HUDName') or item.get('Name')
        text = f"[{item_id}] {name}" if name else f"ID: {item_id}"
        if sort_mode not in (2, 3, 4, 5):
            return text
        if self.data_key == "Ammunitions":
            value = (self._ammo_sort_value(item, sort_mode) if numeric_values is None
                     else numeric_values[item.get("Id")])
            if value is None:
                return f"{text}  —"
            unit = " m" if sort_mode in (4, 5) else ""
            return f"{text}  {value:g}{unit}"
        b_dps, s_dps = (self.get_item_dps(item) if numeric_values is None else numeric_values[item.get("Id")])
        if s_dps is None or (sort_mode in (2, 3) and b_dps is None):
            return f"{text}  —"
        if sort_mode in (2, 3):
            return f"{text} {b_dps:.1f}/{s_dps:.1f}"
        return f"{text} {s_dps:.1f}"
