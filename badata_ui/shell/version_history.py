"""Compare local table snapshots without replacing the active catalog."""
import json

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QObject, Qt, QThreadPool, Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QHBoxLayout, QLabel,
                               QLineEdit, QPlainTextEdit, QPushButton, QTableView, QTabWidget, QVBoxLayout, QWidget)

from badata.data.version_history import PRIMARY, candidates, capture, differences, read_snapshot, save_snapshot
from badata.i18n.i18n import get_language, tr
from badata_ui.catalog.detail import BaseDetailView
from badata_ui.common.tasks import BackgroundTask, TaskSlot


def _t(zh, en):
    return en if get_language() == 'en' else zh


def _label(text=''):
    label = QLabel(text)
    label.setWordWrap(True)
    label.setTextFormat(Qt.PlainText)
    return label


def _field(field):
    return BaseDetailView.FIELD_TRANSLATIONS.get(field, field) if get_language() != 'en' else field


def _value(value):
    if isinstance(value, dict):
        return value.get('HUDName') or value.get('Name') or f"#{value.get('Id', '—')}"
    return '—' if value is None else str(value)


class _Events(QObject):
    done = Signal(object, str)


class _Job(BackgroundTask):
    def __init__(self, current, path, save):
        super().__init__(_Events())
        self.current, self.path, self.save = current, path, save

    def run(self):
        try:
            if self.save:
                result = save_snapshot(self.path, self.current)
            else:
                old = read_snapshot(self.path)
                rows = []
                for change in differences(old, self.current):
                    if self.cancel.is_set():
                        return
                    rows.append(change)
                result = old.label, old.source, old.profile, rows
        except (OSError, ValueError, AttributeError, TypeError, KeyError, RuntimeError, OverflowError) as exc:
            self.events.done.emit(None, str(exc) or type(exc).__name__)
        else:
            self.events.done.emit(result, '')


class _Rows(QAbstractTableModel):
    def __init__(self, parent, kinds, tables):
        super().__init__(parent)
        self.rows = []
        self.kinds, self.tables = kinds, tables
        self.headers = (_t('变化', 'Change'), _t('表', 'Table'), _t('对象', 'Record'), _t('字段', 'Field'),
                        _t('参考', 'Reference'), _t('当前', 'Current'), 'Δ', _t('关联单位数', 'Units'))

    def show_rows(self, rows):
        self.beginResetModel()
        self.rows = rows
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.headers)

    def headerData(self, section, orientation, role):
        if role == Qt.DisplayRole and orientation == Qt.Horizontal:
            return self.headers[section]

    def data(self, index, role):
        if role != Qt.DisplayRole or not index.isValid():
            return None
        row = self.rows[index.row()]
        delta = ''
        if type(row.old) in (int, float) and type(row.new) in (int, float) and not row.field.endswith('Id'):
            delta = f'{row.new - row.old:+.6g}'
        return (self.kinds[row.kind], self.tables.get(row.table, row.table), row.name, _field(row.field),
                _value(row.old), _value(row.new), delta, str(len(row.units)))[index.column()]


class VersionHistory(QDialog):
    def __init__(self, owner, dm, *, deck=None, unit_id=None):
        super().__init__(owner)
        self.setWindowTitle(_t('版本变化', 'Version history'))
        self.resize(1060, 700)
        self.current = capture(dm)
        self.dm = dm
        self.slot = TaskSlot(self)
        self.finished.connect(lambda _: self.slot.dispose())
        self.rows = []
        self.units = dm.id_maps.get('Units', {})
        self.deck = deck
        self.card_ids = [{uid for uid in (c.unit_id, c.transport_id) if uid is not None}
                         for c in (deck.cards if deck else ())]
        self.deck_ids = set().union(*self.card_ids)
        body = QVBoxLayout(self)
        body.setContentsMargins(18, 16, 18, 16)
        title = _label(self.windowTitle() + '    /    CHANGELOG')
        title.setProperty('orbit', 'heading')
        body.addWidget(title)
        identity = _label(_t('当前数据源  ', 'Current source  ') + self.current.label)
        identity.setProperty('orbit', 'key')
        body.addWidget(identity)
        tools = QWidget()
        tools.setProperty('orbit', 'strip')
        top = QHBoxLayout(tools)
        body.addWidget(tools)
        top.addWidget(QLabel(_t('参考快照', 'Reference')))
        self.source = QComboBox()
        self.source.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        top.addWidget(self.source, 1)
        self.save = QPushButton(_t('保存当前快照', 'Save current snapshot'))
        self.save.setProperty('orbit', 'primary')
        self.save.clicked.connect(self._save)
        top.addWidget(self.save)
        self.status = _label()
        self.status.setProperty('orbit', 'meta')
        body.addWidget(self.status)
        self.saved = _label()
        self.saved.hide()
        body.addWidget(self.saved)
        tabs = QTabWidget()
        body.addWidget(tabs, 1)
        page = QWidget()
        tabs.addTab(page, _t('数据变化', 'Data changes'))
        self.rules = QPlainTextEdit(readOnly=True)
        tabs.addTab(self.rules, _t('模拟机制', 'Simulation rules'))
        panel = QVBoxLayout(page)
        filter_bar = QWidget()
        filter_bar.setProperty('orbit', 'strip')
        filters = QHBoxLayout(filter_bar)
        panel.addWidget(filter_bar)
        tables = dict(zip(PRIMARY, (tr('单位'), tr('武器'), tr('弹药'))))
        self.scope = QComboBox()
        self.scope.addItem(_t('全部数据', 'All tables'), '')
        for key, text in tables.items():
            self.scope.addItem(text, key)
        self.scope.addItem(_t('点数及补给费', 'Costs'), 'cost')
        self.scope.addItem(_t('配装及挂载', 'Loadouts'), 'options')
        self.kind = QComboBox()
        self.kind.addItem(_t('全部变化', 'All changes'), '')
        kinds = {'add': _t('新增', 'Added'), 'remove': _t('移除', 'Removed'),
                 'move': _t('疑似迁移', 'Possible move'), 'identity': _t('更名或复用', 'Rename or reuse'),
                 'buff': _t('单项增强', 'Field buff'), 'nerf': _t('单项削弱', 'Field nerf'),
                 'up': _t('数值增加', 'Increase'), 'down': _t('数值减少', 'Decrease'),
                 'edit': _t('调整', 'Edited')}
        for key, text in kinds.items():
            self.kind.addItem(text, key)
        filters.addWidget(self.scope)
        filters.addWidget(self.kind)
        self.search = QLineEdit()
        self.search.setClearButtonEnabled(True)
        self.search.setPlaceholderText(_t('对象、表、字段或 #关联单位编号', 'Record, table, field or #linked unit ID'))
        if unit_id is not None:
            self.search.setText(f'#{unit_id}')
        filters.addWidget(self.search, 1)
        self.only_deck = QCheckBox(_t('仅当前卡组', 'Current deck only'))
        self.only_deck.setVisible(bool(self.card_ids))
        filters.addWidget(self.only_deck)
        self.summary = _label()
        panel.addWidget(self.summary)
        self.table = QTableView()
        self.model = _Rows(self.table, kinds, tables)
        self.table.setModel(self.model)
        self.table.setSelectionBehavior(QTableView.SelectRows)
        self.table.setSelectionMode(QTableView.SingleSelection)
        self.table.setAlternatingRowColors(True)
        self.table.setWordWrap(False)
        self.table.verticalHeader().hide()
        for i, width in enumerate((106, 132, 195, 156, 116, 116, 78, 92)):
            self.table.setColumnWidth(i, width)
        panel.addWidget(self.table, 3)
        self.detail = QPlainTextEdit(readOnly=True)
        panel.addWidget(self.detail, 1)
        panel.addWidget(_label(_t(
            '关联范围含可选配装及载具。迁移依据唯一内部名、类型和阵营推断。单项强弱仅比较同源正值的费用、弹药伤害或装甲生命值。',
            'Links include optional loadouts and transports. Moves use unique names, types and countries. '
            'Buffs and nerfs compare positive costs, ammo damage or armor HP within a source only.')))
        self.table.selectionModel().currentChanged.connect(self._details)
        for selector in (self.scope, self.kind):
            selector.currentIndexChanged.connect(self._filter)
        self.search.textChanged.connect(self._filter)
        self.only_deck.toggled.connect(self._filter)
        close = QDialogButtonBox(QDialogButtonBox.Close)
        close.rejected.connect(self.reject)
        body.addWidget(close)
        self.source.currentIndexChanged.connect(self._compare)
        self._sources()

    def _sources(self, selected=None):
        self.source.blockSignals(True)
        self.source.clear()
        try:
            for label, path in candidates(self.dm):
                self.source.addItem(label, path)
                self.source.setItemData(self.source.count() - 1, str(path), Qt.ToolTipRole)
                if selected == path:
                    self.source.setCurrentIndex(self.source.count() - 1)
        except OSError as exc:
            self.status.setText(str(exc))
            return
        finally:
            self.source.blockSignals(False)
        self._compare()

    def _run(self, path, save):
        self.status.setText(_t('正在保存…', 'Saving…') if save else _t('正在校验并比较…', 'Verifying and comparing…'))
        self.source.setEnabled(not save)
        self.save.setEnabled(False)
        task = _Job(self.current, path, save)
        self.slot.submit(task, QThreadPool.globalInstance(), [(task.events.done, self._done)])

    def _save(self):
        self.saved.hide()
        self._run(self.dm.state_dir / 'version_history', True)

    def _compare(self):
        self.rows = []
        self._filter()
        self._rules(None)
        path = self.source.currentData()
        if path is None:
            self.status.setText(_t('没有历史快照。可先保存当前数据，更新后再作比较。',
                                   'No reference available. Save this source before updating it.'))
            return
        self.source.setToolTip(str(path))
        self._run(path, False)

    def _done(self, result, error):
        task = self.slot.finish(self.sender())
        if task is None:
            return
        self.source.setEnabled(True)
        self.save.setEnabled(True)
        if error:
            self.status.setText(_t('快照无法处理。', 'Snapshot unavailable. ') + error)
        elif task.save:
            self.saved.setText(_t('已保存当前快照  ', 'Snapshot saved  ') + result.stem[:-65])
            self.saved.setToolTip(str(result))
            self.saved.show()
            self._sources(self.source.currentData() or result)
        else:
            label, source, profile, self.rows = result
            prefix = (_t('同源比较', 'Same source') if source == self.current.source else
                      _t('跨来源比较，差异可能包含模组覆盖', 'Different sources, including possible mod overrides'))
            self.status.setText(f'{prefix}    ·    {label}  →  {self.current.label}')
            self._rules(profile, source)
            self._filter()

    def _rules(self, reference, source=None):
        def title(profile, origin):
            if origin == 'Stock':
                return _t('原版', 'Stock')
            return f'FA {profile}' if profile else _t('未启用已核实的 FA 规则', 'No recognized FA rules enabled')
        profiles = [_t('当前   ', 'Current   ') + title(self.current.profile, self.current.source)]
        if source is not None:
            profiles.append(_t('参考   ', 'Reference   ') + title(reference, source))
        profiles.append(_t(
            'BAData 模拟规则对照（独立于静态表快照）\n\n'
            'FA 0.9.14 build 532\n超压基准为动能装甲 + 10% 化学装甲。符合条件的 HEAT 弹按伤害衰减推算混合距离，排除攻顶和无衰减弹。\n\n'
            'FA 0.9.12\n超压基准为动能装甲 + 25% 化学装甲，按爆点距离混合。\n\n'
            '两版的航空眩晕\n直升机受到符合条件的直击后按实际生命损失累积，达到 70% 时暂停开火 3 秒，每秒恢复 1 点。未模拟固定翼交战和溅射眩晕。',
            'BAData simulation profiles, independent of static table history\n\n'
            'FA 0.9.14 build 532\nOverpressure uses KE + 10% HEAT. Eligible HEAT rounds infer distance from damage falloff. '
            'Top attacks and no-falloff rounds are excluded.\n\n'
            'FA 0.9.12\nOverpressure uses KE + 25% HEAT and blends by blast distance.\n\n'
            'Air stun in both profiles\nEligible direct hits on helicopters add stun based on HP lost. '
            'At 70%, firing pauses for three seconds. Stun drains at one point per second. '
            'Fixed-wing combat and splash stun are not modeled.'))
        self.rules.setPlainText('\n\n'.join(profiles))

    def _filter(self):
        kind, scope = self.kind.currentData(), self.scope.currentData()
        term = self.search.text().strip().casefold()
        uid = int(term[1:]) if term.startswith('#') and term[1:].isdecimal() and len(term) <= 17 else None
        rows = []
        impacted = set()
        for row in self.rows:
            if kind and row.kind != kind or scope in PRIMARY and row.table != scope:
                continue
            if scope == 'cost' and row.field not in ('Cost', 'SupplyCost'):
                continue
            if scope == 'options' and row.table not in ('Options', 'Modifications', 'TurretUnits', 'TurretWeapons',
                                                         'WeaponAmmunitions', 'SquadMembers', 'SquadWeapons'):
                continue
            if uid is not None:
                if uid not in row.units:
                    continue
            elif term and term not in f'{row.table} {row.name} {row.field} {_field(row.field)}'.casefold():
                continue
            if self.only_deck.isChecked() and row.units.isdisjoint(self.deck_ids):
                continue
            rows.append(row)
            impacted.update(row.units)
        self.detail.clear()
        self.model.show_rows(rows)
        text = _t('变化条目  ', 'Changes  ') + f'{len(rows):,} / {len(self.rows):,}'
        if self.card_ids:
            count = sum(not ids.isdisjoint(impacted) for ids in self.card_ids)
            text += _t('    ·    可能影响当前卡组卡片  ', '    ·    Potentially affected cards  ') + f'{count}/{len(self.card_ids)}'
        if uid in self.units:
            text += '    ·    ' + _value(self.units[uid])
        self.summary.setText(text)
        if rows:
            self.table.setCurrentIndex(self.model.index(0, 0))

    def _details(self, index):
        if not index.isValid():
            return
        row = self.model.rows[index.row()]
        units = ', '.join(f'{_value(self.units[i])} #{i}' for i in sorted(row.units))
        cards = []
        for n, ids in enumerate(self.card_ids):
            if ids.isdisjoint(row.units):
                continue
            card = self.deck.cards[n]
            names = [_value(self.units.get(i, f'#{i}')) for i in (card.unit_id, card.transport_id) if i is not None]
            cards.append(f'{n + 1}. ' + ' + '.join(names))
        if cards:
            units = _t('可能影响的卡片  ', 'Affected cards (possible)  ') + ' / '.join(cards) + '\n' + units
        before, after = (json.dumps(value, ensure_ascii=False, indent=2) for value in (row.old, row.new))
        self.detail.setPlainText(f'{row.table}   ·   {row.name}   ·   {row.field}\n{units}\n{before}  →  {after}')


def show_history(owner, dm, **kwargs):
    dialog = VersionHistory(owner, dm, **kwargs)
    dialog.exec()
    dialog.deleteLater()
