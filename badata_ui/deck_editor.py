"""Local deck editor. Game data and validation stay in the deck model."""
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QByteArray, QIODevice, QSaveFile, QSize, Qt, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QFileDialog, QFormLayout, QFrame, QGridLayout, QHBoxLayout,
    QHeaderView, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMessageBox,
    QProgressBar, QPushButton, QScrollArea, QSpinBox, QSplitter, QStackedWidget, QTabBar, QTableWidget, QTableWidgetItem, QToolButton,
    QVBoxLayout, QWidget, QAbstractItemView,
)

from badata_ui.record_artwork import ArtworkIcons, RecordArtwork
from badata_ui.chart_toolbar import ChartToolFlow
from badata_ui.deck_cards import ART_SIZE, SUMMARY, DeckCards
from badata.deck.deck_codec import MAX_BYTES, dumps, dumps_native, loads, loads_native
from badata.deck.deck_editing import card_candidate, card_preview, specialization_impact
from badata.deck.deck_model import Deck, DeckCard
from badata.deck.deck_validation import DeckRules
from badata.i18n.i18n import get_language, tr
from badata_ui.common.base_page import BasePage
from badata_ui.common.static_copy import combo_captions, header_captions, refresh_static, static_text


_USER = Qt.ItemDataRole.UserRole
_ICON_SIZE = (48, 24)
_SLOT_ROLE = _USER + 1
_ISSUE_ROLE = _USER + 2
_CATEGORIES = ('侦察', '步兵', '地面作战载具', '支援', '后勤', '直升机', '固定翼飞机')
_ISSUE_TEXT = {
    'unknown_cost': '缺少有效点数数据', 'invalid_option': '装备选项不属于该单位',
    'conflicting_options': '同一改装槽有多个选项', 'missing_rule_data': '缺少卡组规则表',
    'empty_name': '请填写卡组名称', 'invalid_country': '国家不可用',
    'missing_country_budget': '缺少国家总点数上限', 'specialization_count': '需选择两个专精',
    'duplicate_specialization': '专精重复', 'invalid_specialization': '专精不属于此国家或不可用',
    'missing_category_margin': '缺少类别点数余量配置，无法校验类别点数上限',
    'unknown_unit': '单位不存在', 'invalid_category': '单位类别无效', 'unit_unavailable': '单位在所选专精中不可用',
    'duplicate_unit': '同一单位不能占用多张卡片',
    'unknown_availability': '无法确定单位可用数量', 'invalid_count': '单位数量必须为正数',
    'availability_exceeded': '超出可用数量', 'invalid_transport_count': '载具数量不能超过单位数量',
    'transport_required': '请先选择载具', 'unknown_transport': '载具不存在',
    'transport_unavailable': '该单位在所选专精下不可搭配此载具', 'missing_category_budget': '缺少类别预算数据',
    'category_slots_exceeded': '超出类别卡槽上限', 'category_points_exceeded': '超出类别点数上限',
    'total_points_exceeded': '超出卡组总点数上限',
}


def _t(zh, en):
    return en if get_language() == 'en' else zh


def _name(row):
    return row.get('HUDName') or row.get('Name') or str(row['Id'])


def read_deck(name):
    with Path(name).open('rb') as source:
        data = source.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError(tr('卡组文件大于 1 MiB。'))
    return loads_native(data) if Path(name).suffix.lower() == '.dek' else loads(data.decode('utf-8-sig'))


def _budget_row(layout, label):
    row = QHBoxLayout()
    row.addWidget(label, 2)
    meter = QProgressBar()
    meter.setRange(0, 100)
    row.addWidget(meter, 1)
    layout.addLayout(row)
    return meter


def _budget(meter, label, used, limit):
    meter.setVisible(used is not None and limit is not None and limit > 0)
    if used is not None and limit is not None and limit > 0:
        percent = round(100 * used / limit)
        meter.setValue(min(100, max(0, percent)))
        meter.setFormat(f'⚠ +{used - limit}' if used > limit else f'{percent}%')
        meter.setAccessibleName(label.text())
        meter.setToolTip(label.text())


def _label(text=''):
    item = QLabel(text)
    item.setTextFormat(Qt.TextFormat.PlainText)
    item.setWordWrap(True)
    return item


def _button(text, slot):
    button = static_text(QPushButton(), text)
    button.clicked.connect(slot)
    return button


def _readonly_table(headers):
    table = QTableWidget(0, len(headers))
    table._header_keys = headers
    header_captions(table, headers)
    table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    table.verticalHeader().hide()
    header = table.horizontalHeader()
    header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
    header.setDefaultSectionSize(105)
    return table


def _set_rows(table, rows):
    table.setRowCount(len(rows))
    for index, row in enumerate(rows):
        for col, value in enumerate(row):
            table.setItem(index, col, QTableWidgetItem(str(value)))


def _items(combo, rows, selected=None, *, empty=None):
    combo.clear()
    if empty is not None:
        combo.addItem(tr(empty), None)
    for row in sorted(rows, key=lambda entry: (_name(entry).casefold(), entry['Id'])):
        combo.addItem(_name(row), row['Id'])
    if selected is not None and combo.findData(selected) < 0:
        combo.addItem(tr('当前数据源缺少 ID {id}').format(id=selected), selected)
    if selected is not None:
        combo.setCurrentIndex(combo.findData(selected))


class _CardForm(QWidget):
    applied = Signal(object)
    cancelled = Signal()

    def __init__(self, rules, deck, card, names, parent, *, unit_id=None, index=None, report=None):
        super().__init__(parent)
        self.rules, self.deck = rules, deck
        form = QFormLayout()
        self.unit_id = card.unit_id if card else unit_id
        unit = names.get(self.unit_id)
        label = _name(unit) if unit else tr('当前数据源缺少 ID {id}').format(id=self.unit_id)
        unit_heading = QHBoxLayout()
        artwork = RecordArtwork(max_size=(120, 54))
        unit_heading.addWidget(artwork)
        if index is not None and index < len(deck.cards) and deck.cards[index].unit_id != self.unit_id:
            old_id = deck.cards[index].unit_id
            old = _name(names[old_id]) if old_id in names else f'#{old_id}'
            label = f'{old}  →  {label}'
        title = _label(label)
        title.setProperty('orbit', 'heading')
        unit_heading.addWidget(title, 1)
        if unit is not None:
            artwork.set_record('unit', unit)
        form.addRow(tr('单位'), unit_heading)
        self.count = QSpinBox(minimum=0 if card and card.count == 0 else 1,
                              maximum=max(9999, card.count if card else 1),
                              value=card.count if card else 1)
        self.transport = QComboBox()
        self.transport.setIconSize(QSize(*_ICON_SIZE))
        self._transport_icons = ArtworkIcons(self.transport)
        self.transport_count = QSpinBox(minimum=0, maximum=max(9999, card.transport_count if card else 0),
                                        value=card.transport_count if card else 0)
        self.unit_options, self.transport_options = QListWidget(), QListWidget()
        form.addRow(tr('单位数量'), self.count)
        form.addRow(tr('单位装备选项'), self.unit_options)
        form.addRow(tr('载具'), self.transport)
        form.addRow(tr('载具数量'), self.transport_count)
        form.addRow(tr('载具装备选项'), self.transport_options)
        self._transport_drafts = {}
        self._active_transport = None
        self._unit_changed(card.transport_id if card else None, card.option_ids if card else (),
                           card.transport_option_ids if card else ())
        self.transport.currentIndexChanged.connect(self._switch_transport)
        self.preview = _label()
        self.preview.setProperty('orbit', 'key')
        footer = QWidget(self)
        buttons = QHBoxLayout(footer)
        buttons.setContentsMargins(0, 0, 0, 0)
        self.apply_button = _button('应用卡片配置' if index is not None else '添加卡片', self._accept_card)
        self.apply_button.setProperty('orbit', 'primary')
        buttons.addWidget(self.apply_button)
        buttons.addWidget(_button('取消配置', lambda: self.cancelled.emit()))
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        fields = QFrame()
        fields.setProperty('orbit', 'panel')
        fields.setLayout(form)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(fields)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(scroll, 1)
        layout.addWidget(self.preview)
        layout.addWidget(footer)
        for options in (self.unit_options, self.transport_options):
            options.setMinimumHeight(max(120, options.fontMetrics().height() * 6))
            options.setWordWrap(True)
        self._preview_index = index
        self._preview_base = report if report is not None else rules.validate(deck)
        self.count.valueChanged.connect(self._update_preview)
        self.transport_count.valueChanged.connect(self._update_preview)
        self.transport.currentIndexChanged.connect(self._update_preview)
        for options in (self.unit_options, self.transport_options):
            options.itemChanged.connect(lambda item, widget=options: self._option_changed(widget, item))
        self._update_preview()

    @staticmethod
    def _checked(widget):
        return tuple(widget.item(index).data(_USER) for index in range(widget.count())
                     if widget.item(index).checkState() == Qt.CheckState.Checked)

    def _checklist(self, widget, unit_id, selected):
        blocked = widget.blockSignals(True)
        try:
            widget.clear()
            groups = {}
            known = set()
            for option in self.rules.card_options(unit_id):
                mod, _ = self.rules.selected_option(unit_id, option['Id'])
                groups.setdefault(mod['Id'], (mod, []))[1].append(option)
                known.add(option['Id'])
            for mod, options in sorted(groups.values(), key=lambda pair: (pair[0].get('Order') or 0, pair[0]['Id'])):
                heading = QListWidgetItem(mod.get('Name') or str(mod['Id']), widget)
                heading.setFlags(Qt.ItemFlag.ItemIsEnabled)
                font = heading.font()
                font.setBold(True)
                heading.setFont(font)
                for option in options:
                    cost = option.get('Cost')
                    delta = f'{cost:+d} pt' if type(cost) is int else '—'
                    self._option_item(widget, option['Id'], f"{_name(option)}  ·  {delta}", mod['Id'], selected)
            for ident in selected:
                if ident not in known:
                    self._option_item(widget, ident, tr('当前数据源缺少 ID {id}').format(id=ident), None, selected)
        finally:
            widget.blockSignals(blocked)

    @staticmethod
    def _option_item(widget, ident, name, slot, selected):
        item = QListWidgetItem(name, widget)
        item.setData(_USER, ident)
        item.setData(_SLOT_ROLE, slot)
        item.setCheckState(Qt.CheckState.Checked if ident in selected else Qt.CheckState.Unchecked)

    def _option_changed(self, widget, item):
        slot = item.data(_SLOT_ROLE)
        if slot is not None and item.checkState() == Qt.CheckState.Checked:
            blocked = widget.blockSignals(True)
            try:
                for index in range(widget.count()):
                    other = widget.item(index)
                    if other is not item and other.data(_SLOT_ROLE) == slot:
                        other.setCheckState(Qt.CheckState.Unchecked)
            finally:
                widget.blockSignals(blocked)
        self._update_preview()

    def _unit_changed(self, transport=None, unit_options=(), transport_options=()):
        unit_id = self.unit_id
        self._checklist(self.unit_options, unit_id, unit_options)
        rows = self.rules.available_transports(self.deck, unit_id) if unit_id is not None else ()
        self.transport.blockSignals(True)
        self._transport_icons.clear()
        _items(self.transport, rows, transport, empty='无')
        for row in rows:
            index = self.transport.findData(row['Id'])
            self._transport_icons.request('unit', row, lambda icon, i=index: self.transport.setItemIcon(i, icon),
                                          size=_ICON_SIZE)
        self.transport.blockSignals(False)
        self._transport_changed(transport_options)

    def _switch_transport(self, _index):
        if self._active_transport is not None:
            self._transport_drafts[self._active_transport] = (
                self.transport_count.value(), self._checked(self.transport_options))
        ident = self.transport.currentData()
        count, options = self._transport_drafts.get(ident, (min(1, self.count.value()), ()))
        self._transport_changed(options)
        self.transport_count.setValue(count if ident is not None else 0)

    def _transport_changed(self, options=()):
        ident = self._active_transport = self.transport.currentData()
        self.transport_count.setEnabled(ident is not None)
        self._checklist(self.transport_options, ident, options)
        self.transport_options.setEnabled(bool(self.transport_options.count()))

    def candidate(self):
        transport = self.transport.currentData()
        return DeckCard(unit_id=self.unit_id, count=self.count.value(), transport_id=transport,
                        transport_count=self.transport_count.value() if transport is not None else 0,
                        option_ids=self._checked(self.unit_options),
                        transport_option_ids=self._checked(self.transport_options))

    def _update_preview(self, *_):
        card, delta, category, total = card_preview(self.rules, self.deck, self._preview_index,
                                                     self.candidate(), self._preview_base)
        self.preview.setText(tr('卡片点数：{card}（{delta}） · 类别剩余：{category} · 总剩余：{total}').format(
            card=card if card is not None else '—', delta=f'{delta:+d}' if delta is not None else '—',
            category=category if category is not None else '—', total=total if total is not None else '—'))
        excess = [label for value, label in ((category, _t('类别超支', 'Category over budget')),
                                              (total, _t('总点数超支', 'Deck over budget')))
                  if value is not None and value < 0]
        if excess:
            self.preview.setText(self.preview.text() + '  ⚠ ' + ' · '.join(excess))

    def focus_issue(self, issue):
        if issue is None:
            self.count.setFocus()
            return
        target = self.transport_options if issue.details.get('role') == 'transport' else self.unit_options
        option = issue.details.get('option_id')
        slot = issue.details.get('modification_id')
        for row in range(target.count()):
            item = target.item(row)
            if ((option is not None and item.data(_USER) == option) or
                    (slot is not None and item.data(_SLOT_ROLE) == slot and item.checkState() == Qt.Checked)):
                target.setCurrentItem(item)
                target.scrollToItem(item)
                target.setFocus()
                return
        if issue.code == 'invalid_transport_count':
            self.transport_count.setFocus()
        elif 'transport' in issue.code:
            self.transport.setFocus()
        else:
            self.count.setFocus()

    def _accept_card(self):
        self.applied.emit(self.candidate())


class _CardDialog(QDialog):
    def __init__(self, rules, deck, card, names, parent, *, unit_id=None, index=None):
        super().__init__(parent)
        self.resize(550, 500)
        if index is None and card is not None and card in deck.cards:
            index = deck.cards.index(card)
        self.setWindowTitle(tr('编辑卡片' if index is not None else '添加卡片'))
        self.form = _CardForm(rules, deck, card, names, self, unit_id=unit_id, index=index)
        self.count = self.form.count
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(self.form)
        QVBoxLayout(self).addWidget(scroll)
        self.form.applied.connect(self._apply)
        self.form.cancelled.connect(self.reject)

    def _apply(self, card):
        self.card = card
        self.accept()

    def _accept_card(self):
        self.form._accept_card()


class _CategoryTabs(QTabBar):
    def currentData(self):
        return self.tabData(self.currentIndex())

    def findData(self, category):
        return next((index for index in range(self.count()) if self.tabData(index) == category), -1)


def _amount(value):
    return '—' if value is None else str(value)


class _DeckView:
    def __init__(self, dm, parent=None, *, settings=None):
        super().__init__(parent)
        self._settings = settings
        self.app_host = None
        self.dm = dm
        self._copied_card = None
        self._source_tables = dm.raw_data
        self.rules = DeckRules(dm)
        self.units = {row['Id']: row for row in dm.raw_data.get('Units', ())}
        self._countries = list(self.rules.countries())
        self._deck = self._empty_deck()
        self._saved = self._deck
        self._path = None
        self._slot_cards = []
        self._catalog_ids = []
        self.setWindowTitle(tr('卡组编辑'))
        self.resize(930, 630)
        layout = QVBoxLayout(self)
        toolbar = ChartToolFlow()
        heading = static_text(_label(), '卡组编辑')
        heading.setProperty('orbit', 'title')
        toolbar.addWidget(heading)
        toolbar.addWidget(_button('新建卡组', self._new))
        toolbar.addWidget(_button('导入卡组…', self._import))
        toolbar.addWidget(_button('导出 JSON…', self._export))
        self.native_export_button = _button('导出游戏 .dek…', lambda: self._export(native=True))
        self.native_export_button.setProperty('orbit', 'primary')
        toolbar.addWidget(self.native_export_button)
        self.undo_button = _button('撤销组卡操作', self._undo_edit)
        self.redo_button = _button('重做组卡操作', self._redo_edit)
        toolbar.addWidget(self.undo_button)
        toolbar.addWidget(self.redo_button)
        layout.addLayout(toolbar)
        help_text = static_text(_label(), '选两个不同的本国专精。通过校验可导出游戏 v6 .dek；草稿导出 JSON。游戏可能补齐默认装备。')
        help_text.setProperty('orbit', 'meta')
        layout.addWidget(help_text)
        controls = QFrame()
        controls.setProperty('orbit', 'panel')
        form = QGridLayout(controls)
        self.name = QLineEdit(maxLength=512)
        self.country = QComboBox()
        self.specs = (QComboBox(), QComboBox())
        for combo in (self.country, *self.specs):
            combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            combo.setMinimumContentsLength(8)
            combo.currentTextChanged.connect(combo.setToolTip)
        self._spec_slots = [None, None]
        form.addWidget(static_text(QLabel(), '卡组名称'), 0, 0)
        form.addWidget(self.name, 0, 1)
        form.addWidget(static_text(QLabel(), '国家'), 0, 2)
        form.addWidget(self.country, 0, 3)
        for index, combo in enumerate(self.specs):
            form.addWidget(static_text(QLabel(), '专精 {n}', n=index + 1), 1, 2 * index)
            form.addWidget(combo, 1, 2 * index + 1)
            form.setColumnStretch(2 * index + 1, 1)
            combo.currentIndexChanged.connect(lambda _, slot=index: self._specs_changed(slot))
        self.analysis_button = _button(('卡组分析', 'Deck Analysis'), self._analyze)
        self.comparison_button = _button(('卡组对比', 'Compare decks'), self._compare_decks)
        layout.addWidget(controls)
        overview = QFrame()
        overview.setProperty('orbit', 'strip')
        overview_layout = QHBoxLayout(overview)
        overview_layout.setContentsMargins(10, 5, 10, 5)
        self.points = _label()
        self.points.setProperty('orbit', 'heading')
        self.deck_meter = _budget_row(overview_layout, self.points)
        self.remaining = _label()
        self.remaining.setProperty('orbit', 'key')
        overview_layout.addWidget(self.remaining)
        layout.addWidget(overview)
        if hasattr(dm, 'data_source_status'):
            self.points.setToolTip(dm.data_source_status())
        self.category = _CategoryTabs()
        self.category.setExpanding(False)
        self.category.setUsesScrollButtons(True)
        self.category.setAccessibleName(tr('卡组类别'))
        self.category.addTab(tr('全部类别'))
        for index, label in enumerate(_CATEGORIES):
            self.category.setTabData(self.category.addTab(tr(label)), index)
        layout.addWidget(self.category)
        self.category_budget = _label()
        self.category_meter = _budget_row(layout, self.category_budget)
        split = self._deck_split = QSplitter()
        left = QFrame()
        left.setProperty('orbit', 'panel')
        left_layout = QVBoxLayout(left)
        tools = ChartToolFlow()
        left_layout.addLayout(tools)
        self.graphical = static_text(QCheckBox(), ('图卡编辑', 'Card view'))
        self.graphical.setChecked(True)
        self.copy_card = _button(('复制卡片', 'Copy card'), self._copy_card)
        self.paste_card = _button(('粘贴卡片', 'Paste card'), self._paste_card)
        self.replace_card = _button(('替换为右侧单位', 'Replace from right'), self._replace_card)
        for button in (self.graphical, self.analysis_button, self.comparison_button):
            tools.addWidget(button)
        self.cards = _readonly_table(('单位', '单位数量', '可用数量', '载具', '载具数量', '本卡点数', '装备选项'))
        card_header = self.cards.horizontalHeader()
        for visual, logical in enumerate((0, 1, 5, 2, 3, 4, 6)):
            card_header.moveSection(card_header.visualIndex(logical), visual)
        for column in (1, 2, 4, 5):
            self.cards.setColumnWidth(column, 74)
        self.cards.doubleClicked.connect(self._activate_slot)
        self.card_views = QStackedWidget()
        self.card_views.addWidget(self.cards)
        left_layout.addWidget(self.card_views, 1)
        selection = QFrame()
        selection.setProperty('orbit', 'strip')
        selection_row = QHBoxLayout(selection)
        selection_row.setContentsMargins(8, 4, 8, 4)
        self._selection_art = RecordArtwork(max_size=(92, 43))
        self._selection_record = None
        selection_row.addWidget(self._selection_art)
        summary = QVBoxLayout()
        selection_row.addLayout(summary, 1)
        self._selection_name = _label()
        self._selection_name.setProperty('orbit', 'heading')
        summary.addWidget(self._selection_name)
        self.loadout = _label()
        self.loadout.setProperty('orbit', 'meta')
        self.loadout.setWordWrap(False)
        self.loadout.setMinimumWidth(1)
        summary.addWidget(self.loadout)
        left_layout.addWidget(selection)
        buttons = ChartToolFlow()
        self.add_button = _button('添加卡片', self._add)
        self.edit_button = _button('编辑卡片', self._edit)
        self.remove_button = _button('移除卡片', self._remove)
        self.edit_button.setProperty('orbit', 'primary')
        self.add_button.setProperty('orbit', 'primary')
        self.compare_card = QPushButton(_t('加入对比', 'Compare'))
        self.simulate_card = QPushButton(_t('带入模拟', 'Simulate'))
        self.compare_card.clicked.connect(lambda: self._send_card('compare'))
        self.simulate_card.clicked.connect(lambda: self._send_card('battle'))
        for button in (self.edit_button, self.copy_card, self.paste_card, self.replace_card,
                       self.compare_card, self.simulate_card, self.remove_button):
            buttons.addWidget(button)
        left_layout.addLayout(buttons)
        split.addWidget(left)
        right = QFrame()
        right.setProperty('orbit', 'panel')
        right_layout = QVBoxLayout(right)
        pool = static_text(_label(), '可用单位库')
        pool.setProperty('orbit', 'heading')
        right_layout.addWidget(pool)
        self.search = QLineEdit(placeholderText=tr('搜索单位名称或 ID'))
        filters = QHBoxLayout()
        filters.addWidget(self.search, 1)
        self.hide_used = static_text(QCheckBox(), '隐藏已入组')
        filters.addWidget(self.hide_used)
        right_layout.addLayout(filters)
        self.catalog = _readonly_table(('单位', '类别', '基础单价', '可用数量'))
        self.catalog.setSelectionMode(QAbstractItemView.SingleSelection)
        self.grid = DeckCards(self.cards, self.catalog)
        self.grid.setSelectionMode(QAbstractItemView.SingleSelection)
        self.grid.moved.connect(self._move_card)
        # Release the drag before opening a modal preview on smaller screens.
        self.grid.offered.connect(self._offer_card, Qt.QueuedConnection)
        self.grid.activated.connect(self._activate_slot)
        self.card_views.addWidget(self.grid)
        self.graphical.toggled.connect(self._switch_cards)
        self._switch_cards(True)
        right_layout.addWidget(self.catalog, 1)
        self.catalog_status = _label()
        right_layout.addWidget(self.catalog_status)
        right_layout.addWidget(self.add_button)
        split.addWidget(right)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 2)
        self.issues = QListWidget()
        self.issues.setWordWrap(True)
        self.issues.setAccessibleName(tr('校验问题'))
        self.issues.itemActivated.connect(self._activate_issue)
        self.issues.itemClicked.connect(self._activate_issue)
        work_area = self.work_area = QSplitter(Qt.Orientation.Vertical)
        work_area.addWidget(split)
        work_area.addWidget(self.issues)
        work_area.setStretchFactor(0, 4)
        work_area.setStretchFactor(1, 1)
        for pane in (split, work_area):
            pane.setChildrenCollapsible(False)
        layout.addWidget(work_area, 1)
        self.issue_toggle = QToolButton()
        self.issue_toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.issue_toggle.setCheckable(True)
        self.issue_toggle.setChecked(True)
        self.issue_toggle.setArrowType(Qt.ArrowType.DownArrow)
        self.issue_toggle.toggled.connect(self._toggle_issues)
        layout.addWidget(self.issue_toggle, 0, Qt.AlignmentFlag.AlignLeft)
        self.catalog.doubleClicked.connect(lambda _: self._add())
        self.catalog.currentCellChanged.connect(lambda *_: self._update_buttons())
        self.search.textChanged.connect(self._refresh_catalog)
        self.hide_used.toggled.connect(self._refresh_catalog)
        self.category.currentChanged.connect(self._refresh_view)
        self._card_icons = self._make_table_icons(self.cards)
        self._catalog_icons = self._make_table_icons(self.catalog)
        for table, columns in ((self.cards, (0, 3)), (self.catalog, (0,))):
            for column in columns:
                table.setColumnWidth(column, 155)
        self.name.textEdited.connect(self._name_changed)
        self.country.currentIndexChanged.connect(self._country_changed)
        self.cards.currentCellChanged.connect(lambda *_: self._update_buttons())
        self._undo_stack = []
        self._redo_stack = []
        self._pending_card_form = None
        self._configuration = QScrollArea()
        self._configuration.setWidgetResizable(True)
        self._configuration.setMinimumHeight(110)
        self.work_area.addWidget(self._configuration)
        self.work_area.setStretchFactor(2, 2)
        self._configuration.hide()
        for widget in (self.cards, self.catalog, self.grid):
            for key, handler in ((QKeySequence.StandardKey.Undo, self._undo_edit),
                                 (QKeySequence.StandardKey.Redo, self._redo_edit)):
                shortcut = QShortcut(key, widget)
                shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
                shortcut.activated.connect(handler)
        self._load_deck(self._deck)
        self._restore_layout()

    def retranslate_ui(self):
        self.compare_card.setText(_t('加入对比', 'Compare'))
        self.simulate_card.setText(_t('带入模拟', 'Simulate'))
        self.setWindowTitle(tr('卡组编辑'))
        refresh_static(self)
        self.search.setPlaceholderText(tr('搜索单位名称或 ID'))
        self.category.setAccessibleName(tr('卡组类别'))
        self.category.setTabText(0, tr('全部类别'))
        for combo in self.specs:
            if combo.count() and combo.itemData(0) is None:
                combo_captions(combo, ('请选择专精',))
        self.issues.setAccessibleName(tr('校验问题'))
        self.issue_toggle.setText(tr('校验问题（{n}）').format(n=len(self._report.issues)))
        for table in (self.cards, self.catalog):
            header_captions(table, table._header_keys)
        # Reuse the validated report: no deck reload, validation, or table repopulation.
        self._refresh_deck_captions(self._report, self.native_export_button.isEnabled())
        self._refresh_category_budget(self.category.currentData())
        self.grid.retranslate_ui()
        if hasattr(self.dm, 'data_source_status'):
            self.points.setToolTip(self.dm.data_source_status())
        self._update_buttons()

    def _layout_states(self):
        return {
            'window': (self.saveGeometry, self.restoreGeometry),
            'cards': (self._deck_split.saveState, self._deck_split.restoreState),
            'work': (self.work_area.saveState, self.work_area.restoreState),
        }

    def _restore_layout(self):
        if self._settings is None:
            return
        state = self._settings.get('deck_editor_layout')
        if not isinstance(state, dict):
            return
        for name, (_, restore) in self._layout_states().items():
            encoded = state.get(name)
            if isinstance(encoded, str):
                restore(QByteArray.fromBase64(encoded.encode('utf-8')))
        self.issue_toggle.setChecked(state.get('issues_open') is not False)

    def done(self, result):
        if self.isVisible() and self._settings is not None:
            state = {name: bytes(save().toBase64()).decode('ascii')
                     for name, (save, _) in self._layout_states().items()}
            state['issues_open'] = self.issue_toggle.isChecked()
            if state != self._settings.get('deck_editor_layout'):
                self._settings.set('deck_editor_layout', state)
        super().done(result)

    def _toggle_issues(self, expanded):
        self.issue_toggle.setArrowType(Qt.ArrowType.DownArrow if expanded else Qt.ArrowType.RightArrow)
        self.issues.setVisible(expanded)

    @staticmethod
    def _make_table_icons(table):
        table.setIconSize(QSize(*_ICON_SIZE))
        header = table.verticalHeader()
        header.setDefaultSectionSize(max(header.defaultSectionSize(), _ICON_SIZE[1] + 4))
        return ArtworkIcons(table)

    def _empty_deck(self):
        return Deck('', self._countries[0]['Id'] if self._countries else 0)

    def _load_deck(self, deck):
        self._undo_stack.clear()
        self._redo_stack.clear()
        self._restore_edit((deck, (list(deck.specialization_ids) + [None, None])[:2]))

    def _restore_edit(self, state):
        self._close_configuration()
        deck, slots = state
        self._deck = deck
        self._spec_slots = list(slots)
        self.name.setText(deck.name)
        self.country.blockSignals(True)
        _items(self.country, self._countries, deck.country_id)
        if not deck.country_id and not self._countries:
            self.country.clear()
        self.country.blockSignals(False)
        self._refresh_specs()
        self._refresh()

    def _refresh_specs(self):
        rows = self.rules.specializations(self._deck.country_id)
        for slot, combo in enumerate(self.specs):
            selected, other = self._spec_slots[slot], self._spec_slots[1 - slot]
            combo.blockSignals(True)
            _items(combo, (row for row in rows if row['Id'] != other or row['Id'] == selected),
                   selected, empty='请选择专精')
            combo.blockSignals(False)

    def _edit_state(self):
        return self._deck, tuple(self._spec_slots)

    def _commit_edit(self, deck, slots=None, *, reload=False):
        state = (deck, tuple(self._spec_slots if slots is None else slots))
        before = self._edit_state()
        if before == state:
            return
        self._undo_stack.append(before)
        if len(self._undo_stack) > 100:
            del self._undo_stack[0]
        self._redo_stack.clear()
        if reload:
            self._restore_edit(state)
        else:
            self._deck, slots = state
            self._spec_slots = list(slots)
            self._refresh()

    def _undo_edit(self):
        if self._undo_stack and self._pending_card_form is None:
            self._redo_stack.append(self._edit_state())
            self._restore_edit(self._undo_stack.pop())

    def _redo_edit(self):
        if self._redo_stack and self._pending_card_form is None:
            self._undo_stack.append(self._edit_state())
            self._restore_edit(self._redo_stack.pop())

    def _name_changed(self, name):
        self._commit_edit(replace(self._deck, name=name))

    def _country_changed(self):
        self._commit_edit(replace(self._deck, country_id=self.country.currentData(), specialization_ids=()),
                          (None, None), reload=True)

    def _specs_changed(self, slot):
        slots = list(self._spec_slots)
        slots[slot] = self.specs[slot].currentData()
        proposed = replace(self._deck, specialization_ids=tuple(s for s in slots if s is not None))
        if self._deck.cards:
            impact = specialization_impact(self.rules, self._deck, proposed)
            if impact:
                lines = []
                for issue in impact:
                    name = (self._unit_name(self._deck.cards[issue.card_index].unit_id) + '：'
                            if issue.card_index is not None else '')
                    lines.append('• ' + name + self._issue_text(issue))
                if QMessageBox.question(self, tr('确认更换专精'),
                                        tr('更换专精后将保留所有卡片。请查看以下影响：') + '\n\n' + '\n'.join(lines),
                                        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                        QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
                    self._refresh_specs()
                    return
        self._commit_edit(proposed, slots, reload=True)

    def _unit_name(self, ident):
        if ident is None:
            return '—'
        return _name(self.units[ident]) if ident in self.units else tr('当前数据源缺少 ID {id}').format(id=ident)

    def _refresh(self):
        report = self._report = self.rules.validate(self._deck)
        native_ready = report.valid and bool(self._deck.cards)
        self.native_export_button.setEnabled(native_ready)
        self._refresh_deck_captions(report, native_ready)
        self._refresh_view()
        self.issues.clear()
        for issue in report.issues:
            index = issue.card_index
            category = issue.details.get('category')
            location = '' if index is None else tr('第 {n} 张卡 · {unit}：').format(
                n=index + 1, unit=self._unit_name(self._deck.cards[index].unit_id))
            message = self._issue_text(issue)
            item = QListWidgetItem(location + message, self.issues)
            item.setData(_ISSUE_ROLE, issue)
            item.setToolTip(location + message)
            if index is not None or category in range(len(_CATEGORIES)):
                item.setData(_USER, (index, category))
            else:
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsSelectable)
        if not report.issues:
            item = QListWidgetItem(tr('未发现已实现规则的违规项。'), self.issues)
            item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsSelectable)
        self.issue_toggle.setText(tr('校验问题（{n}）').format(n=len(report.issues)))
        self._update_buttons()

    def _refresh_deck_captions(self, report, native_ready):
        self.native_export_button.setToolTip('' if native_ready else tr('添加至少一张卡片并通过校验后可导出 .dek。'))
        for usage in report.categories:
            tab = self.category.findData(usage.category)
            name = tr(_CATEGORIES[usage.category])
            over_budget = ((usage.max_slots is not None and usage.slots > usage.max_slots)
                           or (usage.max_points is not None and usage.points is not None
                               and usage.points > usage.max_points))
            self.category.setTabText(tab, f'{"⚠ " if over_budget else ""}{name} {usage.slots}/{_amount(usage.max_slots)}')
            self.category.setTabToolTip(tab, tr('{category}：{points} / {max_points} 点，{slots} / {max_slots} 卡槽').format(
                category=name, points=_amount(usage.points), max_points=_amount(usage.max_points),
                slots=usage.slots, max_slots=_amount(usage.max_slots)))
        points = tr('卡组点数：{points}').format(points=f'{_amount(report.points)} / {_amount(report.max_points)}')
        if report.non_full and self._deck.cards:
            points += ' · ' + tr('未满编（不影响导出）')
        self.points.setText(points)
        remainder = report.max_points - report.points if None not in (report.max_points, report.points) else None
        self.remaining.setText((_t('超支 ', 'Over ') + str(-remainder) if remainder is not None and remainder < 0
                                else _t('剩余 ', 'Left ') + _amount(remainder)) + ' pt')
        _budget(self.deck_meter, self.points, report.points, report.max_points)

    @staticmethod
    def _issue_text(issue):
        details = ', '.join(f'{tr(key)}={tr(_CATEGORIES[value]) if key == "category" and type(value) is int and value in range(len(_CATEGORIES)) else value}'
                            for key, value in issue.details.items())
        return tr(_ISSUE_TEXT[issue.code]) + (f' ({details})' if details else '')

    def _activate_issue(self, item):
        target = item.data(_USER)
        if target is None:
            return
        index, category = target
        if index is not None:
            category = self._report.cards[index].category
        self.category.setCurrentIndex(self.category.findData(category))
        if index is not None:
            self.focus_card(index)
            issue = item.data(_ISSUE_ROLE)
            if issue and (issue.code in ('invalid_count', 'availability_exceeded', 'conflicting_options',
                                        'invalid_option', 'unknown_cost') or 'transport' in issue.code):
                self._edit_card(index, issue=issue)
        else:
            self.category.setFocus()

    def _card_equipment(self, card):
        names = []
        for ident, ids in ((card.unit_id, card.option_ids), (card.transport_id, card.transport_option_ids)):
            for option_id in ids:
                option = self.rules.selected_option(ident, option_id)
                names.append(_name(option[1]) if option else tr('当前数据源缺少 ID {id}').format(id=option_id))
        return ' · '.join(names) or '—'

    def _refresh_category_budget(self, category):
        if category is None:
            self.category_meter.hide()
            self.category_budget.setText(tr('选择类别标签查看剩余点数和卡槽。'))
        else:
            usage = self._report.categories[category]
            points = None if usage.points is None or usage.max_points is None else usage.max_points - usage.points
            slots = None if usage.max_slots is None else usage.max_slots - usage.slots
            self.category_budget.setText(tr('类别点数：{used} / {cap}（剩余 {points}） · 剩余卡槽：{slots}').format(
                used=_amount(usage.points), cap=_amount(usage.max_points), points=_amount(points), slots=_amount(slots)))
            _budget(self.category_meter, self.category_budget, usage.points, usage.max_points)

    def _refresh_view(self):
        category = self.category.currentData()
        self._refresh_category_budget(category)
        previous = self._selected_card()
        rows = []
        self._slot_cards = []
        self.cards.blockSignals(True)
        for index, (card, usage) in enumerate(zip(self._deck.cards, self._report.cards, strict=True)):
            if category is not None and usage.category != category:
                continue
            self._slot_cards.append(index)
            rows.append((self._unit_name(card.unit_id), card.count,
                         usage.max_count if usage.max_count is not None else '—',
                         self._unit_name(card.transport_id),
                         card.transport_count if card.transport_id is not None else '—',
                         _amount(usage.points), self._card_equipment(card)))
        if category is not None:
            limit = self._report.categories[category].max_slots
            for slot in range(len(rows), limit or 0):
                rows.append((tr('空卡槽 {n}').format(n=slot + 1), '', '', '', '', '', ''))
                self._slot_cards.append(None)
        self.cards.clearSelection()
        self.cards.setCurrentCell(-1, -1)
        self._card_icons.clear()
        _set_rows(self.cards, rows)
        card_issues = {}
        for issue in self._report.issues:
            if issue.card_index is not None:
                card_issues.setdefault(issue.card_index, []).append(self._issue_text(issue))
        for row, index in enumerate(self._slot_cards):
            if index is None:
                continue
            card = self._deck.cards[index]
            name = self.cards.item(row, 0)
            equipment = self.cards.item(row, 6)
            equipment.setToolTip(equipment.text())
            summary = [name.text(), tr('载具：{name}').format(name=self._unit_name(card.transport_id)),
                       tr('装备：{name}').format(name=equipment.text())]
            if index in card_issues:
                name.setText('⚠ ' + name.text())
                summary.extend(card_issues[index])
            name.setToolTip('\n'.join(summary))
            usage = self._report.cards[index]
            detail = equipment.text()
            if card.transport_id is not None:
                detail = f'{self._unit_name(card.transport_id)} × {card.transport_count}   ·   {detail}'
            name.setData(SUMMARY, (f'#{card.unit_id}', card.count, detail,
                                   _amount(usage.max_count), _amount(usage.points)))
            for column, ident in ((0, card.unit_id), (3, card.transport_id)):
                if ident in self.units:
                    self._card_icons.request('unit', self.units[ident], self.cards.item(row, column).setIcon,
                                             size=ART_SIZE if column == 0 else _ICON_SIZE)
        if previous is not None and previous in self._slot_cards:
            self.cards.selectRow(self._slot_cards.index(previous))
        self.cards.blockSignals(False)
        self._refresh_catalog()

    def _refresh_catalog(self):
        category = self.category.currentData()
        term = self.search.text().strip().casefold()
        previous = self._catalog_unit()
        used = {card.unit_id for card in self._deck.cards}
        entries = [row for row in self.rules.available_units(self._deck)
                   if (category is None or row.get('CategoryType') == category)
                   and (not self.hide_used.isChecked() or row['Id'] not in used)
                   and (term in _name(row).casefold() or term in str(row['Id']))]
        entries.sort(key=lambda row: (_name(row).casefold(), row['Id']))
        self._catalog_ids = [row['Id'] for row in entries]
        self.catalog.blockSignals(True)
        self.catalog.setCurrentCell(-1, -1)
        self._catalog_icons.clear()
        _set_rows(self.catalog, [(_name(row) + (' · ' + tr('已入组') if row['Id'] in used else ''),
                                  tr(_CATEGORIES[cat]) if (cat := row.get('CategoryType')) in range(len(_CATEGORIES)) else '—',
                                  row.get('Cost', '—'),
                                  limit if (limit := self.rules.max_count(self._deck, row['Id'])) is not None else '—')
                                 for row in entries])
        for index, row in enumerate(entries):
            self._catalog_icons.request('unit', row, self.catalog.item(index, 0).setIcon, size=_ICON_SIZE)
        if entries:
            row = self._catalog_ids.index(previous) if previous in self._catalog_ids else 0
            self.catalog.selectRow(row)
        self.catalog.blockSignals(False)
        if entries:
            status = tr('匹配单位：{n}').format(n=len(entries))
        elif term:
            status = tr('当前类别没有匹配的可用单位。')
        else:
            status = tr('当前类别没有可用单位。')
        self.catalog_status.setText(status)
        self._update_buttons()

    def _catalog_unit(self):
        row = self.catalog.currentRow()
        ids = getattr(self, '_catalog_ids', ())
        return ids[row] if 0 <= row < len(ids) else None

    def _selected_card(self):
        row = self.cards.currentRow()
        return self._slot_cards[row] if 0 <= row < len(self._slot_cards) else None

    def _valid_specializations(self):
        country_specs = {row['Id'] for row in self.rules.specializations(self._deck.country_id)}
        chosen = set(self._deck.specialization_ids)
        return len(self._deck.specialization_ids) == len(chosen) == 2 and chosen <= country_specs

    def _no_slots(self, ident):
        category = self.units[ident].get('CategoryType')
        if category not in range(len(_CATEGORIES)):
            return False
        usage = self._report.categories[category]
        return usage.max_slots is not None and usage.slots >= usage.max_slots

    def _update_buttons(self):
        index = self._selected_card()
        selected = index is not None
        ident = self._catalog_unit()
        tip = ''
        if not self._valid_specializations():
            tip = '请先选择两个不同的本国专精。'
        elif ident is None:
            tip = '请选择单位。'
        elif any(card.unit_id == ident for card in self._deck.cards):
            tip = '该单位已入组，请编辑已有卡片。'
        elif self._no_slots(ident):
            tip = '该类别没有剩余卡槽。'
        pending = self._pending_card_form is not None
        self.add_button.setEnabled(not tip and not pending)
        self.add_button.setToolTip(tr(tip))
        self.edit_button.setEnabled(selected and not pending)
        self.remove_button.setEnabled(selected and not pending)
        self.compare_card.setEnabled(selected and not pending and self.app_host is not None)
        self.simulate_card.setEnabled(selected and not pending and self.app_host is not None)
        self.undo_button.setEnabled(bool(self._undo_stack) and not pending)
        self.redo_button.setEnabled(bool(self._redo_stack) and not pending)
        self.analysis_button.setEnabled(not pending)
        self.comparison_button.setEnabled(not pending)
        self.copy_card.setEnabled(selected and not pending)
        self.replace_card.setEnabled(not pending and self._can_replace(index, ident))
        self.paste_card.setEnabled(not pending and self._copied_card is not None)
        self.catalog.setDragEnabled(not pending)
        self.grid.setDragEnabled(not pending)
        self.grid.setAcceptDrops(not pending)
        tip = ''
        if self._copied_card is not None:
            tip = self._unit_name(self._copied_card.unit_id) + ' · ' + _t(
                '粘贴会预览新增或更新同一单位的配装。', 'Preview adding or updating this unit before applying.')
        self.paste_card.setToolTip(tip)
        if selected:
            card = self._deck.cards[index]
            usage = self._report.cards[index]
            self._selection_name.setText(f'{self._unit_name(card.unit_id)}  ×{card.count}    ·    {_amount(usage.points)} pt')
            details = self.cards.item(self.cards.currentRow(), 0).toolTip()
            artwork = self.units.get(card.unit_id)
        else:
            artwork = self.units.get(ident)
            self._selection_name.setText((_t('候选预览', 'Candidate') + '   ·   ' + _name(artwork)
                                          + f"   ·   {_amount(artwork.get('Cost'))} pt") if artwork
                                         else _t('选择卡片或候选单位', 'Select a card or unit'))
            details = _t('将右侧单位拖入图卡区添加，拖到卡片上替换。',
                         'Drag a unit onto the grid to add it, or onto a card to replace it.')
        if artwork is not self._selection_record:
            self._selection_record = artwork
            self._selection_art.set_record('unit', artwork)
        self.loadout.setToolTip(details)
        self.loadout.setText(self.loadout.fontMetrics().elidedText(
            details.replace('\n', '   ·   '), Qt.ElideRight, max(120, self.card_views.width() - 136)))

    def _analyze(self):
        from .deck_analysis import open_analysis
        open_analysis(self)

    def _compare_decks(self):
        from .deck_analysis import open_comparison
        open_comparison(self)

    def _switch_cards(self, graphical):
        view = self.grid if graphical else self.cards
        self.card_views.setCurrentWidget(view)
        if self.cards.currentRow() >= 0:
            if graphical and self.cards.currentColumn() != 0:
                self.cards.setCurrentCell(self.cards.currentRow(), 0)
            view.scrollTo(self.cards.model().index(self.cards.currentRow(), 0))

    def _move_card(self, source, target):
        if self._pending_card_form is not None:
            return
        positions = [i for i in self._slot_cards if i is not None]
        if not 0 <= source < len(positions):
            return
        if not 0 <= target < len(positions):
            target = len(positions) - 1
        if source == target:
            return
        cards = list(self._deck.cards)
        visible = [cards[i] for i in positions]
        visible.insert(target, visible.pop(source))
        for i, card in zip(positions, visible, strict=True):
            cards[i] = card
        self._commit_edit(replace(self._deck, cards=tuple(cards)))
        self.focus_card(positions[target])

    def _can_replace(self, index, ident):
        if index is None or ident is None or not self._valid_specializations():
            return False
        if any(card.unit_id == ident for card in self._deck.cards):
            return False
        return (self.units[ident].get('CategoryType') == self._report.cards[index].category
                or not self._no_slots(ident))

    def _offer_card(self, source, target):
        if (self.dm.raw_data is not self._source_tables or self._pending_card_form is not None
                or not 0 <= source < len(self._catalog_ids)):
            return
        self.catalog.selectRow(source)
        if 0 <= target < len(self._slot_cards) and self._slot_cards[target] is not None:
            self.focus_card(self._slot_cards[target])
            self._replace_card()
        elif self.add_button.isEnabled():
            self._add()
        else:
            self.catalog_status.setText(self.add_button.toolTip())

    def _replace_card(self):
        index, ident = self._selected_card(), self._catalog_unit()
        if self._can_replace(index, ident):
            self._edit_card(index, preview=DeckCard(ident))
        else:
            self.catalog_status.setText(_t('请选择专精中尚未入组且有卡槽的单位。',
                                           'Select an unused unit with an available slot.'))

    def _copy_card(self):
        index = self._selected_card()
        if index is not None:
            self._copied_card = self._deck.cards[index]
            self._update_buttons()
            self.catalog_status.setText(_t('已复制卡片 ', 'Copied card ') + self._unit_name(self._copied_card.unit_id))

    def _paste_card(self):
        card = self._copied_card
        if card is None or self.dm.raw_data is not self._source_tables or self._pending_card_form is not None:
            return
        if not self._valid_specializations() or not any(
                unit['Id'] == card.unit_id for unit in self.rules.available_units(self._deck)):
            self.catalog_status.setText(_t('请先选择包含该单位的两个有效专精。',
                                           'Select two valid specializations that include the copied unit.'))
            return
        index = next((i for i, existing in enumerate(self._deck.cards) if existing.unit_id == card.unit_id), None)
        if index is None and self._no_slots(card.unit_id):
            self.catalog_status.setText(tr('该类别没有剩余卡槽。'))
            return
        self._edit_card(index, preview=card)

    def _activate_slot(self, _):
        if self._selected_card() is not None:
            self._edit()
        else:
            self.catalog.setFocus()

    def _card_options(self, unit_id, option_ids):
        if option_ids is None or unit_id not in self.units:
            return None
        options = [self.rules.selected_option(unit_id, opt) for opt in option_ids]
        if not all(options) or len({mod['Id'] for mod, _ in options}) != len(options):
            return None
        return [opt for _, opt in options]

    def _send_card(self, action):
        from .replay_unit_actions import send_configuration
        index = self._selected_card()
        if index is None or self.app_host is None or self.app_host.dm.raw_data is not self._source_tables:
            return
        card = self._deck.cards[index]
        options = self._card_options(card.unit_id, card.option_ids)
        if options is None:
            QMessageBox.warning(self, self.windowTitle(), _t('请先修复卡片的单位或配装问题。',
                                                              'Resolve the unit or loadout issues on this card first.'))
            return
        send_configuration(self.app_host, action, card.unit_id, options)

    def import_replay_card(self, unit_id, option_ids):
        if self._pending_card_form is not None:
            QMessageBox.information(self, self.windowTitle(), _t('请先应用或取消正在编辑的卡片。',
                                                                  'Apply or cancel the current edit first.'))
            return
        if not self._valid_specializations() or unit_id not in {unit['Id'] for unit in self.rules.available_units(self._deck)}:
            QMessageBox.information(self, self.windowTitle(), _t('请先选择包含该单位的两个有效专精。',
                                                                  'Select two valid specializations that include this unit.'))
            return
        if self._card_options(unit_id, option_ids) is None:
            QMessageBox.warning(self, self.windowTitle(), _t('实录配装与当前卡组不匹配。', 'Loadout does not match the deck.'))
            return
        index = next((i for i, row in enumerate(self._deck.cards) if row.unit_id == unit_id), None)
        if index is None and self._no_slots(unit_id):
            QMessageBox.information(self, self.windowTitle(), tr('该类别没有剩余卡槽。'))
            return
        previous = self._deck.cards[index] if index is not None else DeckCard(unit_id)
        self._edit_card(index, preview=replace(previous, option_ids=tuple(option_ids)))

    def _edit_card(self, index, *, unit_id=None, preview=None, issue=None):
        if self._pending_card_form is not None:
            return
        card = preview or (self._deck.cards[index] if index is not None else None)
        if self.width() < 1000 or self.height() < 680:
            dialog = _CardDialog(self.rules, self._deck, card, self.units, self, unit_id=unit_id, index=index)
            dialog.form.focus_issue(issue)
            if dialog.exec() == QDialog.DialogCode.Accepted:
                self._apply_configuration(index, dialog.card)
            dialog.deleteLater()
            return
        form = _CardForm(self.rules, self._deck, card, self.units, self._configuration, unit_id=unit_id,
                         index=index, report=self._report)
        self._pending_card_form = form
        form.applied.connect(lambda selected: self._apply_configuration(index, selected))
        form.cancelled.connect(self._close_configuration)
        self._closed_work_sizes = self.work_area.sizes()
        self._configuration.setWidget(form)
        self._configuration.show()
        available = max(240, self.work_area.height())
        panel = min(340, available // 2)
        issues = min(self.issues.height(), available // 5) if not self.issues.isHidden() else 0
        self.work_area.setSizes([available - panel - issues, issues, panel])
        for field in (self.name, self.country, *self.specs):
            field.setEnabled(False)
        self._update_buttons()
        form.focus_issue(issue)

    def _close_configuration(self):
        if self._pending_card_form is None:
            return
        self._pending_card_form = None
        self._configuration.hide()
        self._configuration.takeWidget().deleteLater()
        self.work_area.setSizes(self._closed_work_sizes)
        for field in (self.name, self.country, *self.specs):
            field.setEnabled(True)
        self._update_buttons()

    def _apply_configuration(self, index, card):
        row_index = len(self._deck.cards) if index is None else index
        self._close_configuration()
        self._commit_edit(card_candidate(self._deck, index, card))
        self.focus_card(row_index)

    def focus_card(self, row_index, *, edit=False):
        if not 0 <= row_index < len(self._deck.cards):
            return
        if row_index not in self._slot_cards:
            category = self._report.cards[row_index].category
            self.category.setCurrentIndex(max(0, self.category.findData(category)))
        if row_index in self._slot_cards:
            row = self._slot_cards.index(row_index)
            self.cards.setCurrentCell(row, 0)
            self.cards.selectRow(row)
            view = self.card_views.currentWidget()
            view.scrollTo(self.cards.model().index(row, 0))
            view.setFocus()
            if edit:
                self._edit_card(row_index)

    def _add(self):
        if self.add_button.isEnabled():
            self._edit_card(None, unit_id=self._catalog_unit())

    def _edit(self):
        index = self._selected_card()
        if index is not None:
            self._edit_card(index)

    def _remove(self):
        index = self._selected_card()
        if index is not None:
            self._commit_edit(replace(self._deck, cards=self._deck.cards[:index] + self._deck.cards[index + 1:]))

    def _discard_ok(self):
        return (self._deck == self._saved and self._pending_card_form is None) or QMessageBox.question(
            self, self.windowTitle(), tr('当前修改尚未导出，放弃这些修改？'),
            QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel) == QMessageBox.StandardButton.Discard

    def _new(self):
        if self._discard_ok():
            self._path = None
            self._saved = self._empty_deck()
            self._load_deck(self._saved)

    def _import(self):
        name, _ = QFileDialog.getOpenFileName(self, tr('导入卡组…'), str(self._path or ''),
                                              'BAData JSON (*.json);;Broken Arrow (*.dek)')
        if not name:
            return
        self.open_file(name)

    def open_file(self, name):
        try:
            deck = read_deck(name)
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, tr('导入卡组失败'), str(error))
            return
        if self._discard_ok():
            self._path, self._saved = Path(name), deck
            self._load_deck(deck)
            self._remember_file()

    def _export(self, *, native=False):
        extension = '.dek' if native else '.json'
        suggested = self._path.with_suffix(extension) if self._path else Path('deck' + extension)
        title = tr('导出游戏 .dek…' if native else '导出 JSON…')
        file_filter = 'Broken Arrow (*.dek)' if native else 'BAData JSON (*.json)'
        name, _ = QFileDialog.getSaveFileName(self, title, str(suggested), file_filter)
        if not name:
            return
        path = Path(name)
        needs_extension = not path.suffix
        if needs_extension:
            path = path.with_suffix(extension)
        if path.suffix.lower() != extension:
            QMessageBox.warning(self, tr('导出卡组失败'), tr('导出文件必须使用 {extension} 扩展名。').format(extension=extension))
            return
        if needs_extension and path.exists() and QMessageBox.question(
                self, title, tr('文件 {name} 已存在。覆盖吗？').format(name=path.name),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        try:
            data = dumps_native(self._deck, self.rules) if native else dumps(self._deck).encode('utf-8')
            target = QSaveFile(str(path))
            if not target.open(QIODevice.OpenModeFlag.WriteOnly):
                raise OSError(target.errorString())
            if target.write(data) != len(data):
                target.cancelWriting()
                raise OSError(target.errorString())
            if not target.commit():
                raise OSError(target.errorString())
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, tr('导出卡组失败'), str(error))
            return
        self._path, self._saved = path, self._deck
        self._remember_file()

    def _remember_file(self):
        if self.app_host is not None:
            self.app_host.remember_deck(self._path, self._deck.name)


class DeckPage(_DeckView, BasePage):
    def can_close(self):
        return self._discard_ok()


class DeckEditor(_DeckView, QDialog):
    def __init__(self, dm, parent=None, *, settings=None):
        super().__init__(dm, parent, settings=settings)
        self.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint, True)
        self.setSizeGripEnabled(True)

    def reject(self):
        if self._discard_ok():
            super().reject()
