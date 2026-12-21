import sys
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFileDialog, QMessageBox
from badata.data.mod_data import discover_mods, steam_user_data_dirs
from badata.i18n.i18n import tr
from badata.replay.replay_mod_catalog import ordered_mod_sources
from badata_ui.record_artwork import set_artwork_source
from pathlib import Path
from badata_ui.app.source_session import SourceSession
from badata_ui.shell.page_manager import PageId


class DataSourceActions:
    """shell / data sources behavior for MainWindow."""

    def _on_unity_resources_extracted(self, result):
        if not self._confirm_source_change():
            self.settings_page.show_resource_status(tr('资源提取完成，当前会话仍使用原数据。'))
            return
        previous = self.dm.mod_dir
        selection = self._capture_source_selection()
        try:
            count = self.dm.load_unity_resources(self._resource_output_dir)
            self._loaded_unity_resource_count = count
        except (OSError, ValueError) as error:
            self.settings_page.show_resource_error(str(error))
            return
        summary = self.dm.unity_resource_manifest.get("classes", {})
        self.settings_page.show_resource_status(
            f"{tr('解包完成，已加载 ')}{count}{tr(' 个资源对象。')} "
            f"PlanesConfig: {summary.get('PlanesConfig', 0)}, "
            f"InfantryConfig: {summary.get('InfantryConfig', 0)}\n"
            f"{result.get('data', '')}\n{self.dm.data_source_status()}"
        )
        self._source_published(previous, selection)

    def _scan_mod_sources(self):
        data_dir = Path(self.data_dir)
        if self.user_data_dir is not None:
            roots = [Path(self.user_data_dir)]
        else:
            roots = [data_dir / "mods"]
            if "__compiled__" in globals() or getattr(sys, "frozen", False):
                roots.append(Path(sys.argv[0]).resolve().parent / "mods")
            roots.extend(steam_user_data_dirs())
        saved = self.settings.get("mod_folder")
        if isinstance(saved, str) and saved:
            roots.insert(0, data_dir / saved)

        mods = {}
        self.mod_scan_error = ""
        for root in dict.fromkeys(roots):
            try:
                for path in discover_mods(root):
                    mods[path.resolve()] = None
            except (OSError, RuntimeError) as error:
                self.mod_scan_error = str(error)
        # A rescan must not change the active data source or fire selection signals.
        selected = self._selected_data_source()
        for path in (self.dm.mod_dir, selected):
            if path is not None:
                mods.setdefault(path, None)
        blocked = self.mod_selector.blockSignals(True)
        try:
            self.mod_selector.clear()
            self.mod_selector.addItem(tr("原版数据"), None)
            self._source_labels = dict(ordered_mod_sources(mods))
            for path, label in self._source_labels.items():
                self.mod_selector.addItem(label, str(path))
                self.mod_selector.setItemData(self.mod_selector.count() - 1, str(path), Qt.ToolTipRole)
            index = self.mod_selector.findData(str(selected)) if selected is not None else 0
            self.mod_selector.setCurrentIndex(max(0, index))
        finally:
            self.mod_selector.blockSignals(blocked)
        self.mod_selector.setEnabled(bool(mods))
        self._translate_mod_selector()

    def _choose_mod_folder(self):
        saved = self.settings.get("mod_folder")
        data_dir = Path(self.data_dir).resolve()
        initial = data_dir / saved if isinstance(saved, str) and saved else data_dir
        folder = QFileDialog.getExistingDirectory(self, tr("选择模组目录"), str(initial))
        if not folder:
            return
        try:
            root = Path(folder).resolve()
            if not discover_mods(root):
                raise ValueError(tr("所选目录未找到包含 constants/units.json 的模组。"))
        except (OSError, ValueError, RuntimeError) as error:
            QMessageBox.warning(self, tr("模组数据"), str(error))
            return
        saved_folder = root.relative_to(data_dir).as_posix() if root.is_relative_to(data_dir) else str(root)
        self.settings.set("mod_folder", saved_folder)
        self._scan_mod_sources()

    def _source_label(self, path):
        return self._source_labels.get(path, path.name) if path is not None else tr("原版数据")

    def _translate_mod_selector(self):
        self.mod_selector.setAccessibleName(tr("数据源: ").rstrip())
        self.mod_selector.setItemText(0, tr("原版数据"))
        self.mod_folder_button.setText(tr("模组目录…"))
        self.mod_folder_button.setAccessibleName(tr("模组目录…"))
        self.mod_folder_button.setToolTip(tr("选择模组文件夹或包含多个模组的目录"))
        tooltip = (tr("模组加载失败: ") + self.mod_scan_error if self.mod_scan_error
                   else tr("选择要查看的模组数据"))
        self.mod_selector.setToolTip(tooltip)

    _source_session = None

    def _ensure_source_session(self):
        if self._source_session is None:
            session = SourceSession(self.dm, self._confirm_source_change, self._capture_source_selection, self)
            self._source_session = session
            session.changed.connect(self._render_source_state)
            session.published.connect(self._source_published)
        return self._source_session

    @property
    def _data_source_loader(self):
        return self._source_session.loader if self._source_session else None

    @property
    def _data_source_error(self):
        return self._source_session.state.failure if self._source_session else None

    def _selected_data_source(self):
        return self._source_session.state.selected if self._source_session else self.dm.mod_dir

    def _render_source_state(self):
        self._sync_mod_selector()
        self._update_data_source_status()

    def _sync_mod_selector(self):
        selected = self._selected_data_source()
        blocked = self.mod_selector.blockSignals(True)
        index = self.mod_selector.findData(str(selected)) if selected is not None else 0
        self.mod_selector.setCurrentIndex(max(0, index))
        self.mod_selector.blockSignals(blocked)

    def _on_mod_changed(self, index):
        if index < 0:
            return
        path = self.mod_selector.itemData(index)
        self._request_data_source(Path(path) if path else None)

    def _request_data_source(self, path):
        self._ensure_source_session().request(path)

    def _finish_data_source_request(self, path, base_tables, snapshot, error):
        self._ensure_source_session().finish(path, base_tables, snapshot, error)

    def _confirm_source_change(self):
        return self._can_close_documents() and self.page_manager.can_close_all((PageId.DECK, PageId.BATTLE))

    def _capture_source_selection(self):
        key = self.active_document_key()
        if key is not None and self.stack.currentWidget().owner in self.catalog_owners:
            doc = self.document(key)
            uid = doc.displayed_uid
            return doc.explorer, uid, self._source_record_name(doc.explorer, uid) if uid is not None else None
        active = self.tabs.currentWidget() if self.stack.currentWidget() is self.tabs else None
        old_record = active.item_list.currentItem() if active in self.explorers else None
        old_id = old_record.data(Qt.UserRole) if old_record is not None else None
        old_name = self._source_record_name(active, old_id) if old_id is not None else None
        return active, old_id, old_name

    def _source_published(self, previous, selection):
        active, old_id, old_name = selection
        path = self.dm.mod_dir
        # An open deck can rebuild immediately on reset. Install its matching
        # artwork before any page queues a lookup against the new tables.
        set_artwork_source(self.settings.get('unity_resource_path') or None, mod_dir=path)
        self._discard_documents()
        for pair in tuple(self._search_pairs.values()):
            pair.close()
        self.page_manager.reset(PageId.DECK, confirmed=True)
        self._relation_history.clear()
        self._relation_forward.clear()
        self._update_relation_return()
        if path is not None and self.mod_selector.findData(str(path)) < 0:
            self._scan_mod_sources()
        else:
            self._sync_mod_selector()
        self._refresh_data_views()
        if previous != path:
            name = self._source_label
            receipt = tr('已从 {previous} 切换到 {active}').format(previous=name(previous), active=name(path))
            if old_id is not None and old_id not in self.dm.id_maps.get(active.data_key, {}):
                current = active.item_list.currentItem()
                if current is not None:
                    replacement = self._source_record_name(active, current.data(Qt.UserRole))
                    receipt += ' · ' + tr('{old} 在新数据源中不存在，已选中 {new}。').format(old=old_name, new=replacement)
                else:
                    receipt += ' · ' + tr('{old} 在新数据源中不存在，且没有可用的替代记录。').format(old=old_name)
            self.statusBar().showMessage(receipt)
            self.statusBar().setToolTip(receipt)

    def _source_record_name(self, explorer, item_id):
        record = self.dm.id_maps.get(explorer.data_key, {}).get(item_id, {})
        return record.get('HUDName') or record.get('Name') or f'ID: {item_id}'

    def _retry_data_source(self):
        if self._source_session is not None:
            self._source_session.retry()

    def _toggle_source_details(self, expanded):
        self._source_details_button.setArrowType(Qt.DownArrow if expanded else Qt.RightArrow)
        self._source_details.setVisible(expanded)

    def _update_data_source_status(self):
        name = self._source_label

        active = name(self.dm.mod_dir)
        status = tr('当前数据源：{active}').format(active=active)
        technical_detail = None
        state = self._source_session.state if self._source_session else None
        error = state.failure if state else None
        if state and state.show_progress:
            status = tr('正在加载 {requested}；当前仍显示 {active}').format(
                requested=name(state.selected), active=active)
        elif error is not None:
            path, detail = error
            status = tr('无法切换到 {requested}；仍在使用 {active}。可重试。').format(
                requested=name(path), active=active)
            technical_detail = tr('技术详情：{error}').format(error=detail)
        self._source_status.setText(status)
        self._source_status.setVisible(bool(error or state and state.show_progress))
        color = '#ff9774' if error else '#ffd370' if state and state.loading else '#83d4ab'
        self.source_light.setText(f'<font color="{color}">●</font>')
        self.source_light.setToolTip(status)
        self.mod_selector.setToolTip(status + '\n' + self.dm.data_source_status())
        if hasattr(self, 'navigation'):
            version = self.dm.battle_rules.fa_version
            code = 'STD' if self.dm.mod_dir is None else 'FA ' + version if version else 'MOD'
            self.navigation.code.setText('BA–01  /  ' + code)
            self.navigation.code.setToolTip(status)
        self._retry_source_button.setText(tr('重试切换'))
        self._retry_source_button.setVisible(error is not None)
        self._source_details_button.setText(tr('技术详情'))
        self._source_details_button.setVisible(technical_detail is not None)
        if technical_detail is None:
            self._source_details_button.setChecked(False)
        self._source_details.setText(technical_detail or '')
        self._toggle_source_details(self._source_details_button.isChecked())
        status_bar = self.statusBar()
        status_bar.showMessage(status)
        status_bar.setToolTip(technical_detail and f'{status}\n{technical_detail}' or self.dm.data_source_status())
