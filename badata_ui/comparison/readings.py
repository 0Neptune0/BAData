from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import QApplication, QComboBox, QDialog, QLabel, QPushButton, QTextEdit, QVBoxLayout
from badata.battle.combat_mechanics import firing_cycle
from badata.battle.dps_mechanics import battle_armor_settings, dps_damage, dps_from_damage
from badata.i18n.i18n import tr
from badata_ui.catalog.presentation import _damage_source_text, _dps_steps
from badata_ui.comparison.artwork import _COMPARE_THUMBNAIL_SIZE
from badata_ui.record_artwork import ArtworkIcons
from badata_ui.view_filters import comparison_row_visibility


class ComparisonReadings:
    """comparison / readings behavior for CompareDialog."""

    def _compare_context_lines(self):
        baseline = next((entry for entry in self.items if self._entry_key(entry) == self.baseline_key), None)
        if self.dm is None:
            source = tr('未提供')
        elif self.dm.mod_dir is not None:
            source = f"{tr('模组数据')} · {self.dm.mod_dir.name}"
        elif self.dm.using_extracted_tables:
            source = tr('已解包数据表')
        else:
            source = tr('原版数据')
        lines = [
            tr('数据源: ') + source,
            tr('基准：{name}').format(name=self._display_name(baseline)) if baseline is not None
            else tr('无基准；在列菜单中设置'),
        ]
        if self.dm is not None and self.data_key in ('Units', 'Weapons'):
            target = self.dm.dps_target
            kind = tr({'infantry': '步兵 (Infantry)', 'helicopter': '直升机 (Helicopter)'}.get(target.kind, '载具'))
            armor = (tr('装甲值：{value:g}').format(value=target.armor) if target.armor is not None else
                     tr('抗穿 {kinetic:g} mm / 抗破 {chemical:g} mm').format(
                         kinetic=target.kinetic, chemical=target.chemical))
            lines.append(tr('表格与柱图 DPS：{kind} · {armor} · {distance:g} m · 掩体减伤 {cover:g}% · 已瞄准，不计命中概率').format(
                kind=kind, armor=armor, distance=target.distance, cover=target.cover_reduction))
        else:
            lines.append('')
        return lines

    def _update_compare_context(self):
        source, baseline, dps = self._compare_context_lines()
        self._source_context.setText(source)
        self._source_context.setToolTip(self.dm.data_source_status() if self.dm is not None else '')
        self._baseline_context.setText(baseline)
        self._baseline_context.setToolTip(tr('数值为相对基准的变化。') if self.baseline_key is not None else '')
        self._dps_context.setText(dps)
        self._dps_context.setVisible(bool(dps))
        self._dps_details_button.setVisible(bool(dps and self.items))

    def _open_compare_dps_details(self):
        if not self.items or self.dm is None or self.data_key not in ('Units', 'Weapons'):
            return
        detail = QDialog(self)
        detail.setObjectName('CompareDpsDetails')
        detail.setWindowTitle(tr('DPS 计算明细'))
        detail.resize(700, 500)
        layout = QVBoxLayout(detail)
        for line in self._compare_context_lines():
            if line:
                label = QLabel(line)
                label.setTextFormat(Qt.PlainText)
                label.setWordWrap(True)
                layout.addWidget(label)
        choices = QComboBox()
        choices.setAccessibleName(tr('对比项'))
        choices.setIconSize(QSize(*_COMPARE_THUMBNAIL_SIZE))
        icons = ArtworkIcons(choices)
        for index, item in enumerate(self.items):
            choices.addItem(self._display_name(item))
            kind, record = self._comparison_artwork(item)
            icons.request(kind, record, lambda icon, i=index: choices.setItemIcon(i, icon),
                          size=_COMPARE_THUMBNAIL_SIZE)
        layout.addWidget(choices)
        reading = QTextEdit(readOnly=True)
        layout.addWidget(reading, 1)
        back = QPushButton(tr('返回对比'))
        back.clicked.connect(detail.accept)
        layout.addWidget(back, alignment=Qt.AlignRight)
        table = self._current_summary_table()
        if table is not None and table.currentColumn() > 0:
            choices.setCurrentIndex(table.currentColumn() - 1)

        def show_reading(index):
            reading.setPlainText(self._compare_dps_breakdown(self.items[index]))

        choices.currentIndexChanged.connect(show_reading)
        show_reading(choices.currentIndex())
        detail.exec()
        detail.deleteLater()

    def _compare_dps_breakdown(self, item):
        if self.data_key == 'Units':
            pairs = self._unit_dps_inputs(item)
        else:
            ammo = self.dm.get_first_ammo_for_weapon(item.get('Id'))
            pairs = [{'weapon': item, 'ammo': ammo}] if ammo else []
        burst_total = sustained_total = 0.0
        target = self.dm.dps_target
        armor = battle_armor_settings(self.dm)
        groups = []
        for pair in pairs:
            weapon, ammo = pair['weapon'], pair['ammo']
            if not ammo:
                continue
            quantity = pair.get('quantity', 1)
            timing = firing_cycle(weapon)
            damage = dps_damage(ammo, target, armor)
            burst, sustained = dps_from_damage(timing, damage)
            burst_total += burst * quantity
            sustained_total += sustained * quantity
            names = f'{self._display_name(weapon)} ×{quantity} / {self._display_name(ammo)}'
            if pair.get('source'):
                names += f" · {pair['source']}"
            groups.append('\n'.join((names, _damage_source_text(damage),
                                      _dps_steps(timing, damage, quantity, burst, sustained))))
        total = tr('当前目标 DPS：爆发 {burst:.1f} · 持续 {sustained:.1f}').format(
            burst=burst_total, sustained=sustained_total)
        return '\n\n'.join((total, *(groups or [tr('没有可计入 DPS 的武器与弹药。')])))

    def _current_summary_table(self):
        page = self.comparison_tabs.currentWidget() if self.comparison_tabs else None
        return next((table for table in self.summary_tables.values()
                     if page is not None and page.isAncestorOf(table)), None)

    @staticmethod
    def _has_compare_reading(table):
        return (table.currentRow() >= 0 and table.currentColumn() > 0
                and not table.isRowHidden(table.currentRow()))

    def _update_copy_reading(self, table):
        table.property('copyReading').setEnabled(self._has_compare_reading(table))

    def _copy_compare_reading(self, table):
        if not self._has_compare_reading(table):
            return
        row, column = table.currentRow(), table.currentColumn()
        item = self.items[column - 1]
        field = table.item(row, 0).toolTip().split('\n')[-1]
        cell = table.item(row, column)
        lines = [self._display_name(item), field,
                 tr('原值：{value}').format(value=cell.data(Qt.UserRole + 1))]
        delta = cell.data(Qt.UserRole + 3)
        if delta is not None:
            lines.append(tr('相对基准变化：{value}').format(value=delta))
        context = self._compare_context_lines()
        if self.dm is not None:
            context[0] += f' ({self.dm.mod_dir or self.dm.table_source})'
        lines.extend(line for line in context if line)
        if self.data_key == 'Units':
            states = [f"{tr(label)}: {'✓' if self.condition_state.get(key) else '—'}"
                      for key, label in self._COMPARE_CONDITIONS.items()]
            lines.append(tr('条件状态参数') + ': ' + ' · '.join(states))
        QApplication.clipboard().setText('\n'.join(lines))
        self._flash_drop_hint(tr('已复制读数及条件'))

    def _build_summary_section(self):
        """单位对比的配置选择器 + 核心参数矩阵。"""
        self._update_compare_context()
        self.comparison_tabs = self._create_summary_sections(self.fields)
        self.body_layout.addWidget(self.comparison_tabs, 1)
        self._filter_comparison_rows()

    def _filter_comparison_rows(self):
        search_text = self.field_search.text().strip()
        differences = self.differences_only.isChecked()
        shown = hidden_count = 0
        for table in self.summary_tables.values():
            labels = (table.item(row, 0) for row in range(table.rowCount()))
            visibility = comparison_row_visibility(
                ((label.toolTip(), label.data(Qt.UserRole)) for label in labels),
                search_text, differences_only=differences,
            )
            for row, visible in enumerate(visibility):
                table.setRowHidden(row, not visible)
                shown += int(visible)
                hidden_count += int(not visible)
            self._update_copy_reading(table)
            for missing, key, message in ((False, 'differenceSummary', '{count} 个不同'),
                                          (True, 'missingSummary', '{count} 个字段有缺失值')):
                button = table.property(key)
                if button is not None:
                    count = sum(1 for row in self._matrix_summary_rows(table, missing))
                    button.setText(tr(message).format(count=count))
                    button.setEnabled(bool(count))
        conditions = [tr("搜索：{value}").format(value=search_text)] if search_text else []
        if differences:
            conditions.append(tr("仅差异"))
        counts = tr("显示 {shown} 项，隐藏 {hidden} 项").format(shown=shown, hidden=hidden_count)
        status = " · ".join([*conditions, counts])
        if status != self._matrix_filter_status.text():
            self._matrix_filter_status.setText(status)
        self._matrix_filter_status.setVisible(bool(conditions))

    @staticmethod
    def _matrix_summary_rows(table, missing):
        for row in range(table.rowCount()):
            if table.isRowHidden(row):
                continue
            if missing:
                if any(table.item(row, col).data(Qt.UserRole) == 'missing'
                       for col in range(1, table.columnCount())):
                    yield row
            elif table.item(row, 0).data(Qt.UserRole) == 'different':
                yield row

    def _locate_matrix_summary(self, table, missing):
        rows = list(self._matrix_summary_rows(table, missing))
        if not rows:
            return
        row = next((row for row in rows if row > table.currentRow()), rows[0])
        table.setCurrentCell(row, 0)
        table.selectRow(row)
        table.scrollToItem(table.item(row, 0))
        table.setFocus()
