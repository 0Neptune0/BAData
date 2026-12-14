from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import QApplication
from badata.i18n.i18n import tr


class CatalogComparisons:
    """catalog / comparisons behavior for GenericExplorerWidget."""

    def update_compare_button(self):
        # 现在即使未选择多个目标也可打开对比页，再通过拖入条目追加对比项。
        self.compare_btn.setEnabled(True)
        self._result_count.setText(tr("{count} 项").format(count=self.item_list.count()))
        visible = len(self.item_list.selectedItems())
        hidden = len(self._hidden_selection)
        self.item_list.setProperty('hasHiddenSelection', bool(hidden))
        self.item_list.viewport().update()
        self.compare_btn.setText(tr("对比（{count}）").format(count=visible + hidden))
        self.compare_btn.setAccessibleName(tr("打开对比页"))
        self._selection_status.setText(tr('已选 {count} 项').format(count=visible + hidden)
                                       + (tr(' · 隐藏 {count} 项').format(count=hidden) if hidden else ''))
        self._selection_status.setVisible(visible > 1 or bool(hidden))
        self._clear_hidden_button.setVisible(bool(hidden))

    def _clear_hidden_selection(self):
        self._hidden_selection.clear()
        self.update_compare_button()

    def _on_item_dragged_out(self, item_id, global_pos):
        """列表条目被拖出所有窗口后，打开为一个独立页面。"""
        # 若落点仍在任意窗口内（例如拖到窗口空白处或对比页之外），不视为“拖出”。
        if global_pos is not None and self._point_inside_any_window(global_pos):
            return
        record = self.dm.id_maps.get(self.data_key, {}).get(item_id)
        if record is None:
            return
        if not hasattr(self, "_detached_windows"):
            self._detached_windows = {}
        QTimer.singleShot(0, lambda: self._open_detached_item_window(record, global_pos))

    @staticmethod
    def _point_inside_any_window(point):
        app = QApplication.instance()
        if app is None or point is None:
            return False
        for widget in app.topLevelWidgets():
            try:
                if widget.isVisible() and widget.frameGeometry().contains(point):
                    return True
            except RuntimeError:
                continue
        return False

    def _open_detached_item_window(self, record, global_pos):
        from badata_ui.catalog.detached import DetachedItemWindow
        try:
            window = DetachedItemWindow(
                self.dm, self.data_key, record, parent=self.window(),
                navigate=self.detached_navigate.emit, compare=self._open_record_compare,
            )
        except Exception:
            return
        if global_pos is not None:
            window.move(global_pos)
        key = id(window)
        self._detached_windows[key] = window
        window.destroyed.connect(lambda *_: self._detached_windows.pop(key, None))
        window.show()

    def selected_comparison_records(self):
        selected_rows = [self.item_list.row(item) for item in self.item_list.selectedItems()]
        selected_items = [self.filtered_items[row] for row in selected_rows if 0 <= row < len(self.filtered_items)]
        if self._hidden_selection:
            selected_items.extend(item for item in self.dm.raw_data.get(self.data_key, ())
                                  if item.get('Id') in self._hidden_selection)
        if not selected_items:
            # 未选择时用当前查看的条目作为初始对比项；仍为空则打开空白对比页。
            current = self.item_list.currentItem()
            if current is not None:
                row = self.item_list.row(current)
                if 0 <= row < len(self.filtered_items):
                    selected_items = [self.filtered_items[row]]

        return selected_items

    def open_compare(self):
        self._show_compare(self.selected_comparison_records())

    def _open_record_compare(self, data_key, record):
        if data_key == self.data_key:
            self._show_compare([record])

    def _show_compare(self, selected_items, *, baseline_index=None, saved_conditions=None):
        from badata_ui.comparison.workspace import CompareDialog
        if self.data_key == "Units":
            condition_state = dict(saved_conditions or {})
            dlg = CompareDialog(
                tr("单位对比"), selected_items, self._get_unit_compare_fields(selected_items, condition_state),
                dm=self.dm, parent=self, show_unit_chart=True, data_key="Units",
                fields_provider=lambda items: self._get_unit_compare_fields(items, condition_state),
                condition_state=condition_state, baseline_index=baseline_index,
            )
        elif self.data_key == "Weapons":
            dlg = CompareDialog(
                tr("武器对比"),
                selected_items,
                self._get_weapon_compare_fields(),
                dm=self.dm,
                parent=self,
                show_unit_chart=False,
                data_key="Weapons",
                fields_provider=lambda items: self._get_weapon_compare_fields(),
                baseline_index=baseline_index,
            )
        elif self.data_key == "Ammunitions":
            dlg = CompareDialog(
                tr("弹药对比"),
                selected_items,
                self._get_ammo_compare_fields(),
                dm=self.dm,
                parent=self,
                show_unit_chart=False,
                data_key="Ammunitions",
                fields_provider=lambda items: self._get_ammo_compare_fields(),
                baseline_index=baseline_index,
            )
        else:
            return
        if not hasattr(self, "_compare_windows"):
            self._compare_windows = {}
        key = id(dlg)
        self._compare_windows[key] = dlg
        dlg.setAttribute(Qt.WA_DeleteOnClose)
        dlg.setWindowModality(Qt.NonModal)
        dlg.destroyed.connect(lambda: self._compare_windows.pop(key, None))
        dlg.show()
