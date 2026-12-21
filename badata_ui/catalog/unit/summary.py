"""Configuration-aware equipment summary and side-by-side comparison."""
from os.path import commonprefix

from badata.i18n.display_formats import metric_change
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QHeaderView, QLabel, QPushButton, QTableWidgetItem,
    QHBoxLayout, QVBoxLayout, QWidget,
)
from badata_ui.catalog.instruments import ReadoutStrip
from badata_ui.catalog.presentation import get_unit_type_name
from badata_ui.catalog.readings import DISTANCE, UNIT, mount_quantities, name_of, readings, unit_keys
from badata_ui.compare_matrix import CopyableTable
from badata_ui.record_artwork import RecordArtwork
from .profiles import display, local, profile


def allocation(dm, uid, options):
    effective = dm.get_effective_unit(uid, options)
    mounts = {}
    for pair in dm.get_unit_weapons_and_ammo_all(effective['Id'], options):
        weapon = pair.get('weapon')
        if not weapon:
            continue
        wid = weapon['Id']
        if wid not in mounts:
            mounts[wid] = {}
        ammo = pair.get('ammo')
        if ammo:
            mounts[wid][ammo['Id']] = name_of(ammo)
    result = {}
    for wid, items in mounts.items():
        available = mount_quantities(dm, wid, effective['Id'])
        for aid, name in items.items():
            result[wid, aid] = (name, available.get(aid))
    return result


class ModelComparison(QWidget):
    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.dirty = True
        self.loaded = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        caption = QLabel(local('基准型号使用默认配装，当前型号随配装更新。挂载数量按配弹记录显示。',
                               'Reference uses defaults. Current uses the active loadout. Ammo counts follow bindings.'))
        caption.setWordWrap(True)
        caption.setProperty('orbit', 'meta')
        layout.addWidget(caption)
        self.base = QComboBox()
        self.base.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.base.setMinimumContentsLength(12)
        self.base.setAccessibleName(local('基准型号', 'Baseline model'))
        layout.addWidget(self.base)
        self.diff = QCheckBox(local('仅显示差异', 'Differences only'))
        self.diff.setChecked(True)
        layout.addWidget(self.diff)
        self.table = CopyableTable(0, 4)
        self.table.setHorizontalHeaderLabels([local('指标', 'Reading'), local('基准', 'Baseline'),
                                              local('当前', 'Current'), local('变化', 'Delta')])
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.table.setMinimumHeight(310)
        self.table.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        layout.addWidget(self.table)
        self.base.currentIndexChanged.connect(self.refresh)
        self.diff.toggled.connect(self.refresh)

    def showEvent(self, event):
        super().showEvent(event)
        if not self.loaded:
            owner = self.owner
            current = owner.dm.id_maps['Units'][owner.current_unit_id]
            self.base.blockSignals(True)
            self.base.addItem(local('本型号 · 默认配装', 'Current model · defaults'), current['Id'])
            peers = [v for v in owner.dm.raw_data['Units'] if v.get('Id') != current['Id']
                     and get_unit_type_name(v) == get_unit_type_name(current)]

            def rank(unit):
                shared = commonprefix([name_of(unit), name_of(current)])
                return unit.get('CountryId') != current.get('CountryId'), -len(shared), name_of(unit)

            for item in sorted(peers, key=rank):
                self.base.addItem(f"{name_of(item)}  #{item['Id']}", item['Id'])
            if peers and owner.current_selected_options == owner.dm.get_default_unit_options(current['Id']):
                self.base.setCurrentIndex(1)
            self.base.blockSignals(False)
            self.loaded = True
        if self.dirty:
            self.refresh()

    def invalidate(self):
        self.dirty = True
        if self.loaded and self.isVisible():
            self.refresh()

    def refresh(self):
        owner = self.owner
        dm, base, uid = owner.dm, self.base.currentData(), owner.current_unit_id
        if base is None:
            return
        self.dirty = False
        original = owner.profiles.default(base)
        current = profile(dm, uid, owner.current_selected_options)
        entries = [(local('部署点数', 'Cost'), original['cost'], current['cost'])]
        for kind, title in (('KinArmor', 'KE'), ('HeatArmor', 'HEAT')):
            for side, label in (('Sides', local('侧面', 'Side')), ('Rear', local('后方', 'Rear')),
                                ('Top', local('顶部', 'Top'))):
                key = kind + side
                entries.append((f'{label} {title}', original['plates'].get(key), current['plates'].get(key)))
        for key, label in UNIT.items():
            title = local(*label) + (local('（m）', ' (m)') if key in DISTANCE else '')
            entries.append((title, original[key], current[key]))
        left = allocation(dm, base, dm.get_default_unit_options(base))
        right = allocation(dm, uid, owner.current_selected_options)
        for wid, aid in sorted(left.keys() | right.keys()):
            label = (left.get((wid, aid)) or right[wid, aid])[0]
            weapon = name_of(dm.id_maps['Weapons'][wid])
            entries.append((f'{weapon} #{wid} · {label} #{aid}',
                            left.get((wid, aid), ('', 0))[1], right.get((wid, aid), ('', 0))[1]))
        self.table.setRowCount(0)
        for label, a, b in entries:
            if a is None and b is None or self.diff.isChecked() and a == b:
                continue
            row = self.table.rowCount()
            self.table.insertRow(row)
            delta = metric_change(b-a) if a is not None and b is not None else '—'
            for col, text in enumerate((label, display(a), display(b), delta)):
                item = QTableWidgetItem(text)
                if col:
                    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                item.setToolTip(text)
                self.table.setItem(row, col, item)
        if not self.table.rowCount():
            self.table.setRowCount(1)
            self.table.setItem(0, 0, QTableWidgetItem(local('所选指标无差异', 'No differences')))
        self.table.resizeRowsToContents()


class UnitSummary(QWidget):
    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.strip = ReadoutStrip()
        layout.addWidget(self.strip)
        self.note = QLabel()
        self.note.setWordWrap(True)
        self.note.setTextFormat(Qt.PlainText)
        self.note.setProperty('orbit', 'meta')
        layout.addWidget(self.note)
        self.mounts = QVBoxLayout()
        layout.addLayout(self.mounts)
        change = QPushButton(local('查看武器与配装 →', 'Weapons and loadout →'))
        change.clicked.connect(lambda: owner.dossier_tabs.setCurrentIndex(1))
        layout.addWidget(change, 0, Qt.AlignLeft)

    def refresh(self, effective):
        owner = self.owner
        uid, dm = owner.current_unit_id, owner.dm
        values = profile(dm, uid, owner.current_selected_options)
        defaults = owner.profiles.default(uid)
        measures = readings('Units', values, unit_keys(effective), limit=5)
        old = {local(*text): defaults[key] for key, text in UNIT.items()}
        new = {local(*text): values[key] for key, text in UNIT.items()}
        cost = local('部署点数', 'Cost')
        old[cost], new[cost] = defaults['cost'], values['cost']
        results = []
        for label, text in [(cost, display(values['cost'])), *measures]:
            if old[label] is not None and new[label] is not None and old[label] != new[label]:
                text += f' ({metric_change(new[label]-old[label])})'
            results.append((label, text))
        self.strip.set_values(results)
        info = [local('当前配装 · 括号内为相对默认配装的变化量', 'Current loadout · changes from defaults in parentheses')]
        if values['primary']:
            info.append(values['primary'])
        if values['ammo']:
            info.append(local('射程及穿深分别取各弹种最大值', 'Independent range and penetration maxima'))
        if values['radar']:
            info.append(local('配有雷达', 'Radar'))
        if values['aps'] is not None:
            info.append('APS ×' + display(values['aps']))
        self.note.setText('  ·  '.join(info))
        owner._clear_layout(self.mounts)
        groups = {}
        for (wid, aid), (name, amount) in allocation(dm, uid, owner.current_selected_options).items():
            groups.setdefault(wid, []).append((aid, name, amount))
        for wid, rounds in groups.items():
            weapon = dm.id_maps['Weapons'][wid]
            box = QWidget()
            line = QHBoxLayout(box)
            line.setContentsMargins(0, 2, 0, 2)
            art = RecordArtwork(max_size=(68, 32))
            line.addWidget(art)
            art.set_record('weapon', weapon)
            button = QPushButton(name_of(weapon))
            button.setToolTip(f'{name_of(weapon)} #{wid}')
            button.setProperty('orbit', 'plain')
            button.clicked.connect(lambda checked=False, w=wid, a=rounds[0][0]: self._open(w, a))
            line.addWidget(button)
            column = QVBoxLayout()
            line.addLayout(column, 1)
            for aid, name, amount in rounds:
                ammo = QPushButton(f'{name}   × {display(amount)}')
                ammo.setToolTip(f'{name} #{aid}')
                ammo.setProperty('orbit', 'plain')
                ammo.clicked.connect(lambda checked=False, w=wid, a=aid: self._open(w, a, 'Ammunitions'))
                column.addWidget(ammo)
            self.mounts.addWidget(box)

    def _open(self, wid, aid, table='Weapons'):
        combo = self.owner._loadout_links
        for i in range(combo.count()):
            if combo.itemData(i) == (wid, aid):
                combo.setCurrentIndex(i)
                break
        self.owner.request_navigate.emit(table, wid if table == 'Weapons' else aid)
