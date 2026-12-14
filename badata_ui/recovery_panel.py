"""Editable health and magazine scenario for a unit's active recovery."""
from PySide6.QtWidgets import QCheckBox, QDoubleSpinBox, QGridLayout, QLabel, QLineEdit, QSpinBox, QVBoxLayout, QWidget

from badata.i18n.i18n import tr
from badata.battle.respawn_mechanics import DISABLED, configured_ammo, recovery_cooldown


def format_cooldown(seconds):
    minutes, remainder = divmod(round(seconds, 1), 60)
    return tr('{minutes} 分 {seconds:g} 秒').format(minutes=int(minutes), seconds=remainder)


class RecoveryPanel(QWidget):
    def __init__(self, dm, parent=None):
        super().__init__(parent)
        self.dm = dm
        self.layout_box = QVBoxLayout(self)
        self.layout_box.setContentsMargins(5, 0, 5, 0)
        grid = QGridLayout()
        self.layout_box.addLayout(grid)
        self.health = QDoubleSpinBox()
        self.health.setRange(0.1, 100)
        self.health.setDecimals(1)
        self.health.setSuffix(' %')
        self.health.setValue(100)
        self.result = QLineEdit()
        self.result.setReadOnly(True)
        grid.addWidget(QLabel(tr('剩余血量')), 0, 0)
        grid.addWidget(self.health, 0, 1)
        grid.addWidget(QLabel(tr('回收冷却')), 1, 0)
        grid.addWidget(self.result, 1, 1)
        self.cargo_mode = QCheckBox(tr('有补给货物组件'))
        self.cargo_mode.setToolTip(tr('如果单位仍有补给货物组件，即使空载也要勾选。'))
        self.layout_box.addWidget(self.cargo_mode)
        self.cargo_panel = QWidget()
        cargo_grid = QGridLayout(self.cargo_panel)
        self.cargo_weight = QDoubleSpinBox()
        self.cargo_weight.setRange(0, 100000000)
        self.need_refund = QCheckBox(tr('回收流程允许退款'))
        cargo_grid.addWidget(self.need_refund, 0, 0, 1, 2)
        cargo_grid.addWidget(QLabel(tr('剩余补给货物重量')), 1, 0)
        cargo_grid.addWidget(self.cargo_weight, 1, 1)
        self.cargo_weight.setEnabled(False)
        self.need_refund.toggled.connect(self.cargo_weight.setEnabled)
        self.need_refund.toggled.connect(self.refresh)
        self.cargo_weight.valueChanged.connect(self.refresh)
        self.layout_box.addWidget(self.cargo_panel)
        self.cargo_panel.hide()
        self.cargo_mode.toggled.connect(self.cargo_panel.setVisible)
        self.cargo_mode.toggled.connect(self.refresh)
        self.ammo_widget = QWidget()
        self.ammo_grid = QGridLayout(self.ammo_widget)
        self.ammo_grid.setContentsMargins(0, 0, 0, 0)
        self.layout_box.addWidget(self.ammo_widget)
        note = QLabel(tr('主动回收估算。换装时弹量重置为满载；步兵血量按存活人数比例输入。不计能力充能或任务脚本修正。'))
        note.setWordWrap(True)
        self.layout_box.addWidget(note)
        self.rows = []
        self.ammo_available = False
        self.loadout_key = None
        self.health.valueChanged.connect(self.refresh)

    def set_loadout(self, unit, options, cost, refund):
        self.unit, self.cost, self.refund = unit, cost, refund
        key = unit.get('Id'), tuple(o.get('Id') for o in options)
        if key != self.loadout_key:
            new_unit = self.loadout_key is None or key[0] != self.loadout_key[0]
            self.loadout_key = key
            self._rebuild_ammo(configured_ammo(self.dm, unit.get('Id'), options, include_squad=True))
            if new_unit:
                self.cargo_mode.setChecked(False)
                self.need_refund.setChecked(False)
                self.cargo_weight.setValue(0)
        self.refresh()

    def _rebuild_ammo(self, load):
        while self.ammo_grid.count():
            self.ammo_grid.takeAt(0).widget().deleteLater()
        self.rows = []
        self.ammo_available = load is not None
        load = load or []
        self.ammo_widget.setVisible(bool(load))
        if load:
            self.ammo_grid.addWidget(QLabel(tr('弹药')), 0, 0)
            self.ammo_grid.addWidget(QLabel(tr('剩余弹量 / 满载')), 0, 1)
        for row, (mount, weapon, ammo, count) in enumerate(load, 1):
            name = ammo.get('Name') or f"ID:{ammo['Id']}"
            weapon_name = self.dm.id_maps.get('Weapons', {}).get(weapon, {}).get('Name') or str(weapon)
            label = QLabel(f'{mount + 1}. {weapon_name} / {name}')
            label.setWordWrap(True)
            control = QSpinBox()
            control.setRange(0, count)
            control.setSuffix(f' / {count}')
            control.setValue(count)
            self.rows.append((mount, weapon, ammo, count, control))
            self.ammo_grid.addWidget(label, row, 0)
            self.ammo_grid.addWidget(control, row, 1)
            control.valueChanged.connect(self.refresh)

    def refresh(self):
        if not hasattr(self, 'unit'):
            return
        seconds = None
        if self.ammo_available:
            missing = [(mount, weapon, ammo, total - control.value())
                       for mount, weapon, ammo, total, control in self.rows]
            seconds = recovery_cooldown(self.dm, self.unit, self.cost, self.refund,
                                        self.health.value() / 100, missing, has_cargo=self.cargo_mode.isChecked(),
                                        cargo_weight=self.cargo_weight.value(), need_refund=self.need_refund.isChecked())
        if seconds == DISABLED:
            text = tr('回收不恢复名额')
        else:
            text = tr('回收冷却数据不足') if seconds is None else format_cooldown(seconds)
        self.result.setText(text)
