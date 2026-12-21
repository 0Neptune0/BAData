"""Read-only replay profiles and explicit transfers to catalog tools."""
from json import dumps
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QHeaderView, QLabel, QMessageBox,
                               QPlainTextEdit, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout)

from badata.i18n.i18n import get_language, tr
from .record_artwork import REPLAY_ART_FIELD


def _t(zh, en):
    return en if get_language() == 'en' else zh


def _detail_window(parent, title, heading):
    window = QDialog(parent)
    window.setAttribute(Qt.WA_DeleteOnClose)
    window.setWindowTitle(title)
    window.resize(630, 510)
    layout = QVBoxLayout(window)
    label = QLabel()
    label.setTextFormat(Qt.PlainText)
    label.setText(heading)
    label.setWordWrap(True)
    layout.addWidget(label)
    return window


def show_ranges(parent, heading, pairs):
    from .charts.range_display import WeaponRangeWidget
    title = _t('配装射程', 'Loadout range')
    if not pairs:
        QMessageBox.information(parent, title, _t('没有可核实的武器与弹药对应关系。', 'No verified weapon and ammunition pairs.'))
        return
    window = _detail_window(parent, title, heading)
    window.layout().addWidget(QLabel(_t('资料库最大射程，未考虑地形、视野与库存。',
                                       'Catalog maximum, excluding terrain, visibility and ammunition stock.')))
    window.layout().addWidget(WeaponRangeWidget(pairs))
    window.exec()


def show_record(parent, record, source):
    from .catalog.detail import BaseDetailView
    name = record.get('HUDName') or record.get('Name') or record.get('UIName') or ''
    window = _detail_window(parent, tr('回放资料卡'), f"{name}  ·  ID {record['Id']}  ·  {source}")
    fields = {key: value for key, value in record.items() if key != REPLAY_ART_FIELD}
    simple = [(key, value) for key, value in fields.items() if type(value) in (int, float, str, bool) and value != '']
    table = QTableWidget(len(simple), 2)
    table.setHorizontalHeaderLabels([_t('字段', 'Field'), _t('资料值', 'Catalog value')])
    table.setEditTriggers(QAbstractItemView.NoEditTriggers)
    table.verticalHeader().hide()
    table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
    for row, (key, value) in enumerate(simple):
        field = QTableWidgetItem(BaseDetailView._translate_key(key))
        field.setToolTip(key)
        table.setItem(row, 0, field)
        table.setItem(row, 1, QTableWidgetItem(str(value)))
    window.layout().addWidget(table, 1)
    raw = QPlainTextEdit(readOnly=True)
    raw.hide()
    toggle = QPushButton(_t('原始数据', 'Raw data'), checkable=True)

    def reveal(active):
        if active and raw.document().isEmpty():
            raw.setPlainText(dumps(fields, ensure_ascii=False, indent=2, default=str))
        raw.setVisible(active)

    toggle.toggled.connect(reveal)
    window.layout().addWidget(toggle)
    window.layout().addWidget(raw, 1)
    window.exec()


def _resolve_options(dm, unit_id, ids):
    if ids is None:
        return None
    selected = []
    wanted = set(ids)
    for slot in dm.get_unit_modifications(unit_id):
        matches = [opt for opt in dm.get_modification_options(slot['Id']) if opt['Id'] in wanted]
        if len(matches) > 1:
            return None
        selected.extend(matches)
    return selected if len(selected) == len(ids) and {opt['Id'] for opt in selected} == wanted else None


def _matching_catalog(page):
    host = page._app_host
    dm = getattr(host, 'dm', None)
    catalog = page._replay_catalog
    title = _t('回放单位', 'Replay unit')
    if dm is None or not hasattr(host, 'unit_explorer'):
        QMessageBox.information(page, title, _t('请在主窗口打开回放。', 'Open the replay in the main window.'))
        return
    source = dm.raw_data
    if catalog is None:
        matched = (dm.mod_dir is None and page._data is not None and page._data.freedom_match is None
                   and not page._data.has_freedom_sidecar)
    else:
        matched = (dm.mod_dir and catalog.root and Path(dm.mod_dir) == Path(catalog.root)
                   and all(source.get(key) == rows for key, rows in catalog.tables.items()))
    if not matched or getattr(dm, 'mod_error', ''):
        QMessageBox.information(page, title, _t('请先将资料库切换到与回放匹配的版本。',
                                               'Switch to a catalog matching this replay first.'))
        return
    verified_tables = page._configuration_tables
    if catalog is None and verified_tables is not None:
        if not all(verified_tables.get(key) == source.get(key) for key in ('Units', 'Modifications', 'Options')):
            verified_tables = None
    return dm, verified_tables is not None


def transfer_unit(page, action, unit_id, ids):
    match = _matching_catalog(page)
    if not match:
        return
    dm, verified = match
    host, source = page._app_host, dm.raw_data
    title = _t('回放单位', 'Replay unit')
    record = dm.id_maps.get('Units', {}).get(unit_id)
    if not record:
        QMessageBox.information(page, title, _t('资料中缺少该型号。', 'This unit is missing from the catalog.'))
        return
    options = _resolve_options(dm, unit_id, ids) if verified else None
    if action == 'deck':
        if options is None:
            QMessageBox.information(page, title, _t('实录配置无法核实，未加入卡组。', 'Cannot verify this loadout. Deck unchanged.'))
            return
        deck = host._open_deck_editor()
        if deck is not None:
            deck.import_replay_card(unit_id, tuple(o['Id'] for o in options))
        return
    if options is None:
        prompt = _t('无法核实这套实录配装。使用资料库默认配装进行假设分析？',
                    'The recorded loadout could not be verified. Use the catalog default as a hypothetical setup?')
        if QMessageBox.question(page, title, prompt, QMessageBox.Yes | QMessageBox.Cancel,
                                QMessageBox.Cancel) != QMessageBox.Yes or dm.raw_data is not source:
            return
        options = dm.get_default_unit_options(unit_id)
    send_configuration(host, action, unit_id, options)


def send_configuration(host, action, unit_id, options):
    dm = host.dm
    source = dm.raw_data
    title = _t('单位配置', 'Unit setup')
    record = dm.id_maps['Units'][unit_id]
    if action == 'battle' and (record.get('Type') not in (2, 4, 8) or record.get('CategoryType') == 4):
        QMessageBox.information(host, title, tr('仅支持地面步兵、载具和直升机。'))
        return
    if action == 'compare':
        host.unit_explorer.add_loadout_to_comparison(unit_id, options)
        return
    battle = host._open_battle()
    if battle is None:
        return
    side = None
    if battle._batch_cancel is not None:
        QMessageBox.information(battle, title, _t('请等待当前模拟完成。', 'Wait for the active simulation to finish.'))
        return
    slots = battle.left, battle.right
    if all(slot.unit_id is not None for slot in slots):
        if any(slot.unit_id == unit_id and {o['Id'] for o in slot.selected_options()} ==
               {o['Id'] for o in options} for slot in slots):
            battle.drop_zone.show_message(tr('该配置已加入模拟战斗'))
            return
        prompt = QMessageBox(battle)
        prompt.setWindowTitle(title)
        prompt.setText(_t('双方已有单位，选择要替换的一方。', 'Both slots are occupied. Choose a side to replace.'))
        choices = [prompt.addButton(label, QMessageBox.ActionRole)
                   for label in (_t('替换甲方', 'Replace A'), _t('替换乙方', 'Replace B'))]
        prompt.setDefaultButton(prompt.addButton(QMessageBox.Cancel))
        prompt.exec()
        prompt.deleteLater()
        if prompt.clickedButton() not in choices or dm.raw_data is not source:
            return
        side = choices.index(prompt.clickedButton())
    battle.add_compare_item('Units', unit_id, options, side=side)
