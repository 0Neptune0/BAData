from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import QMenu
from badata.i18n.i18n import tr
from badata_ui.common.static_copy import caption
from badata_ui.charts.comparison import ComparisonBarChartWidget
from badata_ui.charts.performance import MultiUnitDPSChartWidget


class ComparisonColumns:
    """comparison / columns behavior for CompareDialog."""

    def _update_drop_hint(self):
        self._update_document_title()
        drop_zone = getattr(self, "drop_zone", None)
        if drop_zone is None:
            return
        try:
            drop_zone.update_hint()
        except RuntimeError:
            pass

    def remove_compare_item(self, entry_key):
        """按对比项唯一 key 移除条目（无 key 时回退按 Id）并刷新对比内容。"""
        def matches(entry):
            key = entry.get("__key")
            if key is not None:
                return key == entry_key
            return entry.get("Id") == entry_key

        index = next((i for i, entry in enumerate(self.items) if matches(entry)), None)
        if index is None:
            return
        entry = self.items.pop(index)
        was_baseline = self.baseline_key == entry_key
        if was_baseline:
            self.baseline_key = None
        self._removed_item = (index, entry, was_baseline, self._entry_seq, None)
        self._refresh_after_items_changed()
        self._show_undo(entry, was_baseline)

    def _show_undo(self, entry, was_baseline, replacement=False):
        self._undo_button.setText(caption(('撤销替换', 'Undo replacement')) if replacement else tr('撤销移除'))
        name = entry.get("__display") or entry.get("Name") or entry.get("HUDName") or str(entry.get("Id"))
        message = (caption(('已替换对手。', 'Opponent replaced.')) if replacement else
                   tr('已从对比中移除：{name}').format(name=name))
        if was_baseline:
            message += ' · ' + tr('基准已清除')
        self._undo_label.setText(message)
        self._undo_bar.show()
        self._undo_motion.start()

    def _undo_compare_removal(self):
        if self._removed_item is None:
            return
        index, entry, was_baseline, seq_at_removal, replacement = self._removed_item
        self._removed_item = None
        key = self._entry_key(entry)
        if replacement is not None:
            self.items[:] = [item for item in self.items if self._entry_key(item) != replacement]
            if self.baseline_key == replacement:
                self.baseline_key = key
        options = self._options_signature(entry.get("__options")) if self.data_key == "Units" else None
        existing = next((item for item in self.items if self._entry_key(item) > seq_at_removal
                         and item.get("Id") == entry.get("Id")
                         and (self.data_key != "Units" or self._options_signature(item.get("__options")) == options)), None)
        if existing is not None:
            self.items.remove(existing)
        self.items.insert(min(index, len(self.items)), entry)
        if ((was_baseline and self.baseline_key is None) or
                (existing is not None and self.baseline_key == self._entry_key(existing))):
            self.baseline_key = key
        self._refresh_after_items_changed()
        self._locate_comparison_column(key)
        if self._undo_button.hasFocus():
            self.field_search.setFocus(Qt.OtherFocusReason)
        self._undo_bar.hide()
        message = tr('已恢复到对比：{name}').format(name=self._display_name(entry))
        if self.baseline_key == key:
            message += ' · ' + tr('已恢复为基准')
        self._flash_drop_hint(message)

    def add_compare_item(self, data_key, item_id, options=None):
        """把拖入的条目加入对比；返回是否成功。

        单位允许同一实体的不同配置并存（按配置去重），武器/弹药仍按 Id 去重。
        """
        if item_id is None or self.dm is None:
            return False
        if data_key and self.data_key and data_key != self.data_key:
            self._flash_drop_hint(tr("该对比页仅支持相同类型的条目"))
            return False
        target_key = self.data_key or data_key
        records = self.dm.id_maps.get(target_key, {})
        record = records.get(item_id)
        if record is None:
            try:
                record = records.get(int(item_id))
            except (TypeError, ValueError):
                record = None
        if record is None:
            return False

        if target_key == "Units":
            resolved = options if options is not None else self._current_unit_options(record.get("Id"))
            signature = self._options_signature(resolved)
            for existing in self.items:
                if (existing.get("Id") == record.get("Id")
                        and self._options_signature(existing.get("__options")) == signature):
                    self._flash_drop_hint(tr("该配置已在对比中"))
                    self._locate_comparison_column(self._entry_key(existing))
                    return False
        else:
            existing = next((item for item in self.items if item.get("Id") == record.get("Id")), None)
            if existing is not None:
                self._flash_drop_hint(tr("该条目已在对比中"))
                self._locate_comparison_column(self._entry_key(existing))
                return False

        if self.data_key is None:
            self.data_key = target_key
        entry = self._make_entry(record, options if target_key == "Units" else None)
        self.items.append(entry)
        self._refresh_after_items_changed()
        self._locate_comparison_column(self._entry_key(entry))
        return True

    def _column_menu(self, header, column, global_position):
        if not 0 < column <= len(self.items):
            return
        entry = self.items[column - 1]
        menu = QMenu(header)
        if any(isinstance(chart, (ComparisonBarChartWidget, MultiUnitDPSChartWidget))
               and chart.isVisible() for chart in self.current_chart_widgets):
            menu.addAction(tr('在图表中高亮'), lambda: self._highlight_chart_for_cell(column))
        baseline = menu.addAction(tr("取消基准") if self.baseline_key == self._entry_key(entry) else tr("设为基准"))
        baseline.triggered.connect(lambda: self._toggle_baseline(entry))
        if self.data_key == "Units" and self.dm is not None:
            menu.addAction(tr("＋ 添加副本"), lambda: self._append_entry_copy(entry))
            selected = {option.get("Id") for option in self._entry_options(entry) or ()}
            for modification in self.dm.get_unit_modifications(entry.get("Id")):
                options = self.dm.get_modification_options(modification.get("Id"))
                if not options:
                    continue
                slot = menu.addMenu(modification.get("Name") or tr("配置选项"))
                ids = {option.get("Id") for option in options}
                for option in [None, *options]:
                    name = (option.get("Name") or f"#{option['Id']}") if option else tr("无 (None)")
                    action = slot.addAction(name)
                    action.setCheckable(True)
                    action.setChecked(option.get("Id") in selected if option else not ids & selected)
                    action.triggered.connect(lambda _, o=option, keys=ids: self._set_column_option(entry, keys, o))
        menu.addSeparator()
        menu.addAction(tr("移除此列"), lambda: self.remove_compare_item(self._entry_key(entry)))
        menu.aboutToHide.connect(menu.deleteLater)
        menu.popup(global_position)

    def _set_column_option(self, entry, option_ids, selected):
        options = [option for option in self._entry_options(entry) or () if option.get("Id") not in option_ids]
        if selected is not None:
            options.append(selected)
        entry["__options"] = options
        self._request_rebuild()

    def _sync_baseline_choice(self):
        if hasattr(self, 'replace_opponent'):
            self.replace_opponent.setEnabled(len(self.items) == 2)
            self.replace_opponent.setToolTip(caption(('仅限两列。未选基准时保留首列。',
                                                       'For two columns. Keeps the first when no baseline is pinned.')))
        if hasattr(self, 'radar_button'):
            self.radar_button.setEnabled(bool(self.items))
        self.baseline_choice.clear()
        self.baseline_choice.addItem(caption(('选择基准', 'Choose baseline')))
        for item in self.items:
            self.baseline_choice.addItem(self._display_name(item), self._entry_key(item))
            index = self.baseline_choice.count() - 1
            self.baseline_choice.setItemData(index, self._display_name(item), Qt.ToolTipRole)
            if self._entry_key(item) == self.baseline_key:
                self.baseline_choice.setCurrentIndex(index)

    def _select_baseline(self, index):
        self._set_baseline(self.baseline_choice.itemData(index))

    def _copy_loadout(self):
        entry = next((item for item in self.items if self._entry_key(item) == self.baseline_key), self.items[0])
        if self.baseline_key is None:
            self._set_baseline(self._entry_key(entry))
        self._append_entry_copy(entry)
        self._locate_comparison_column(self._entry_key(self.items[-1]))

    def _toggle_baseline(self, entry):
        key = self._entry_key(entry)
        self._set_baseline(None if self.baseline_key == key else key)

    def _set_baseline(self, key):
        self.baseline_key = key
        self._sync_baseline_choice()
        base_column = next((i for i, item in enumerate(self.items)
                            if self._entry_key(item) == self.baseline_key), None)
        for table in self.summary_tables.values():
            for col, item in enumerate(self.items, 1):
                heading = table.horizontalHeaderItem(col)
                name = self._display_name(item) + '  ▾'
                heading.setData(Qt.UserRole, 'baseline' if col - 1 == base_column else None)
                heading.setText(f"{tr('基准')} · {name}" if col - 1 == base_column else name)
            for row in range(table.rowCount()):
                cells = [table.item(row, col) for col in range(1, table.columnCount())]
                base = cells[base_column].data(Qt.UserRole + 2) if base_column is not None else None
                self._pin_reading(table, row, base_column)
                for index, cell in enumerate(cells):
                    self._set_matrix_delta(cell, base if index != base_column else None)
            table.resizeRowsToContents()
            table.horizontalHeader().viewport().update()
        self._update_compare_context()

    def _order_columns(self, table, descending):
        # Move visual sections only. Logical indexes identify the original loadouts.
        columns = list(range(1, len(self.items) + 1))
        row = table.currentRow()
        if descending is not None:
            if row < 0 or table.isRowHidden(row):
                self._flash_drop_hint(caption(('请先选中一个参数行。', 'Select a field first.')))
                return
            cells = {column: table.item(row, column) for column in columns}
            present = [col for col in columns if cells[col].data(Qt.UserRole) != 'missing']
            numeric = all(cells[col].data(Qt.UserRole + 2) is not None for col in present)
            def reading(col):
                return cells[col].data(Qt.UserRole + 2) if numeric else cells[col].data(Qt.UserRole + 1).casefold()
            columns = sorted(present, key=reading, reverse=descending) + [
                col for col in columns if cells[col].data(Qt.UserRole) == 'missing']
        for matrix in self.summary_tables.values():
            header = matrix.horizontalHeader()
            for position, logical in enumerate(columns, 1):
                header.moveSection(header.visualIndex(logical), position)
            matrix.horizontalScrollBar().setValue(0)

    def _append_entry_copy(self, entry):
        """按当前配置复制一个对比项（同一单位可加入多次以比较不同配置）。"""
        if self.dm is None:
            return
        record = self.dm.id_maps.get(self.data_key, {}).get(entry.get("Id"))
        if record is None:
            return
        self.items.append(self._make_entry(record, list(entry.get("__options") or [])))
        self._refresh_after_items_changed()

    def _flash_drop_hint(self, message):
        """在投放区短暂提示信息（例如类型不匹配或重复添加）。"""
        drop_zone = getattr(self, "drop_zone", None)
        if drop_zone is None:
            return
        try:
            drop_zone.show_message(message)
        except RuntimeError:
            return
        timer = getattr(self, "_drop_hint_timer", None)
        if timer is None:
            timer = QTimer(self)
            timer.setSingleShot(True)
            timer.timeout.connect(self._update_drop_hint)
            self._drop_hint_timer = timer
        timer.start(1800)
