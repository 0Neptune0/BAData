"""Carrier-scoped weapon readings. All-ammo mode keeps distinct same-name ammo IDs."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox, QLabel, QPushButton, QVBoxLayout, QWidget

from badata.battle.combat_mechanics import firing_cycle
from badata.catalog.configuration import effective_aim_times
from badata.i18n.i18n import tr
from .instruments import FiringTimeline, ReadoutStrip
from .presentation import _dps_with_source
from .readings import mount_quantities, name_of, target_text
from .unit.profiles import display, local


class WeaponPanel(QWidget):
    def __init__(self, view, weapon, rounds, carriers):
        super().__init__()
        self.view = view
        self.weapon = weapon
        self.rounds = {a['Id']: a for a in rounds}
        self.cycle = firing_cycle(weapon)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.carrier = QComboBox()
        self.ammo = QComboBox()
        for box, label in ((self.carrier, local('搭载单位', 'Platform')), (self.ammo, local('当前弹药', 'Round'))):
            box.setAccessibleName(label)
            box.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            box.setMinimumContentsLength(10)
            layout.addWidget(box)
        self.carrier.addItem(local('武器总览 · 所有关联弹药', 'Weapon · All linked ammunition'), None)
        self.ids = {u['Id'] for u in carriers}
        self.ids.update(link['UnitId'] for link in view.dm.get_weapon_ammunitions(weapon['Id'])
                        if link.get('UnitId') in view.dm.id_maps.get('Units', {}))
        for uid in sorted(self.ids):
            unit = view.dm.id_maps['Units'][uid]
            self.carrier.addItem(local('挂载 · ', 'Mounted · ') + f'{name_of(unit)}  #{uid}', uid)
        self.strip = ReadoutStrip()
        layout.addWidget(self.strip)
        self.timeline = FiringTimeline()
        self.legend = QLabel()
        self.legend.setWordWrap(True)
        self.legend.setProperty('orbit', 'meta')
        layout.addWidget(self.timeline)
        layout.addWidget(self.legend)
        summary = QLabel(local('估算目标 · ', 'DPS target · ') + target_text(view.dm))
        summary.setWordWrap(True)
        layout.addWidget(summary)
        self.open = QPushButton(local('查看当前弹药 →', 'Open selected round →'))
        self.open.clicked.connect(lambda: view.request_navigate.emit('Ammunitions', self.ammo.currentData()))
        layout.addWidget(self.open, 0, Qt.AlignLeft)
        self.unit_link = QPushButton(local('查看挂载单位 →', 'Open carrier →'))
        self.unit_link.clicked.connect(lambda: view.request_navigate.emit('Units', self.carrier.currentData()))
        layout.addWidget(self.unit_link, 0, Qt.AlignLeft)
        self.target_button = None
        if view.in_catalog:
            self.target_button = QPushButton(tr('DPS 目标'))
            self.target_button.clicked.connect(lambda: view.target_requested.emit(self.ammo.currentData()))
            view.dossier_actions.addWidget(self.target_button)
        self.table = None
        self.carrier.currentIndexChanged.connect(self._filter)
        self.ammo.currentIndexChanged.connect(self._update)
        self._filter()

    def bind_table(self, table):
        self.table = table
        table.setMinimumHeight(max(125, table.fontMetrics().height() * 8))
        table.itemSelectionChanged.connect(self._select_row)
        self._filter()

    def _select_row(self):
        items = self.table.selectedItems()
        if items:
            uid = list(self.rounds)[items[0].data(Qt.UserRole)]
            index = self.ammo.findData(uid)
            if index >= 0:
                self.ammo.setCurrentIndex(index)

    def select_mount(self, uid, aid=None):
        self.carrier.setCurrentIndex(max(0, self.carrier.findData(uid)))
        index = self.ammo.findData(aid)
        if index >= 0:
            self.ammo.setCurrentIndex(index)

    def _filter(self):
        uid = self.carrier.currentData()
        self.unit_link.setVisible(uid is not None)
        amounts = mount_quantities(self.view.dm, self.weapon['Id'], uid) if uid is not None else {}
        previous = self.ammo.currentData()
        self.ammo.blockSignals(True)
        self.ammo.clear()
        for aid, record in self.rounds.items():
            if uid is not None and aid not in amounts:
                continue
            count = f'   × {display(amounts[aid])}' if uid is not None else ''
            self.ammo.addItem(f'{name_of(record)}  #{aid}{count}', aid)
        if self.ammo.count():
            self.ammo.setCurrentIndex(max(0, self.ammo.findData(previous)))
        else:
            self.ammo.setPlaceholderText(local('没有该平台的配弹记录', 'No ammo binding for this carrier'))
        self.ammo.blockSignals(False)
        self.ammo.setEnabled(bool(self.ammo.count()))
        if self.table is not None:
            self.table.clearSelection()
            ids = list(self.rounds)
            for row in range(self.table.rowCount()):
                aid = ids[self.table.item(row, 0).data(Qt.UserRole)]
                self.table.setRowHidden(row, uid is not None and aid not in amounts)
        self._update()

    def _update(self):
        record = self.rounds.get(self.ammo.currentData())
        self.open.setEnabled(record is not None)
        if self.target_button is not None:
            self.target_button.setEnabled(record is not None)
        self.strip.setVisible(record is not None)
        if record:
            burst, sustained, source = _dps_with_source(self.weapon, record, self.view.dm)
            self.strip.set_values([(local('有效瞄准时间', 'Aim time'), self.view._aim_cell(self.weapon, record)[0] + ' s'),
                                   (tr('爆发DPS'), f'{burst:.2f}'), (tr('持续DPS'), f'{sustained:.2f}')])
            self.strip.setToolTip(source)
        lo, hi = effective_aim_times(self.weapon, record)
        aim = (lo + hi) / 2
        t = self.cycle
        self.timeline.set_cycle(t, aim)
        self.timeline.setVisible(aim + t.sustained > 0)
        wait = max(t.reload, t.last_gate)
        self.legend.setText(local(
            f'估算 · 瞄准 {aim:g} s → {t.magazine} 发 / {t.firing:.3g} s → 装填或冷却 {wait:.3g} s。'
            f'竖线为射击时刻，每组 {t.shots_per_burst} 发，发间 {t.shot_interval:g} s，组间 {t.burst_interval:g} s。',
            f'Estimate · Aim {aim:g} s → {t.magazine} shots / {t.firing:.3g} s → reload or cooldown {wait:.3g} s. '
            f'Ticks mark shots. {t.shots_per_burst} per burst, {t.shot_interval:g} s between shots, '
            f'{t.burst_interval:g} s between bursts.'))
        self.timeline.setAccessibleName(self.legend.text())
