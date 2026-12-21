"""Target controls shared by target-dependent DPS views."""

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtWidgets import (QBoxLayout, QComboBox, QDoubleSpinBox, QFormLayout, QFrame, QLabel,
                               QSlider, QVBoxLayout, QWidget)

from badata.battle.armor_mechanics import FLOAT32_MAX, first_positive_range, penetration_at_distance
from badata.battle.combat_mechanics import firing_cycle
from badata.battle.dps_mechanics import DpsTarget, battle_armor_settings, dps_damage, dps_from_damage
from badata.i18n.i18n import get_language, tr


class DpsTargetEditor(QWidget):
    """Edit infantry armor or a vehicle's single/kinetic-and-chemical armor."""

    target_changed = Signal(object)

    def __init__(self, initial, presets, parent=None, *, infantry_presets=()):
        super().__init__(parent)
        self._panels = QBoxLayout(QBoxLayout.LeftToRight, self)
        self._panels.setContentsMargins(0, 0, 0, 0)
        self._inputs = QFrame()
        self._panels.addWidget(self._inputs, 1)
        self._form = QFormLayout(self._inputs)
        self._form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        self._form.setContentsMargins(0, 0, 0, 0)

        self._kind = QComboBox()
        self._kind.addItem(tr("步兵 (Infantry)"), "infantry")
        self._kind.addItem(tr("载具"), "vehicle")
        self._mode = QComboBox()
        self._mode.addItem(tr("单一装甲"), False)
        self._mode.addItem(tr("抗穿 / 抗破"), True)
        self._preset = QComboBox()
        self._preset.addItem(tr("自定义装甲"))
        label = tr("装甲 {armor:g} / 抗穿 {kinetic:g} / 抗破 {chemical:g}（{count}）")
        for armor, kinetic, chemical, count in presets:
            self._preset.addItem(label.format(armor=armor, kinetic=kinetic, chemical=chemical, count=count),
                                 (armor, kinetic, chemical))
        self._preset.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._preset.setMinimumContentsLength(24)

        self._infantry_preset = QComboBox()
        self._infantry_preset.addItem(tr("自定义装甲"))
        for armor, count in infantry_presets:
            self._infantry_preset.addItem(f"{armor:g} ({count})", armor)
        self._armor = self._number_field()
        self._kinetic = self._number_field()
        self._chemical = self._number_field()
        self._distance = self._number_field()
        self._cover = self._number_field()
        self._cover.setDecimals(2)
        self._cover.setRange(0, 100)
        self._cover.setSuffix(" %")
        self._cover.setToolTip(tr("手动输入最终掩体减伤；0% 表示不计掩体。不自动套用地形、建筑或弹药无视掩体参数。"))
        for caption, control in (
            (tr("目标类型"), self._kind),
            (tr("装甲模式"), self._mode),
            (tr("装甲预设"), self._preset),
            (tr("装甲预设"), self._infantry_preset),
            (tr("装甲值"), self._armor),
            (tr("抗穿装甲 (动能弹):"), self._kinetic),
            (tr("抗破装甲 (化学能弹):"), self._chemical),
            (tr("距离 (m)"), self._distance),
            (tr("掩体减伤"), self._cover),
        ):
            control.setAccessibleName(caption)
            self._form.addRow(caption, control)

        self.set_target(initial)
        self._kind.currentIndexChanged.connect(self._update)
        self._mode.currentIndexChanged.connect(self._update)
        self._preset.currentIndexChanged.connect(self._apply_preset)
        self._infantry_preset.currentIndexChanged.connect(self._apply_infantry_preset)
        for field in (self._armor, self._kinetic, self._chemical, self._distance, self._cover):
            field.valueChanged.connect(lambda value, field=field: self._edit_value(field, value))

    def enable_preview(self, dm, ammo_id=None):
        """Preview a manual weapon/round pair without publishing the edited target."""
        from badata_ui.catalog.presentation import _damage_source_text

        en = get_language() == 'en'
        self._inputs.setProperty('orbit', 'panel')
        self._form.setContentsMargins(12, 12, 12, 12)
        heading = QLabel('Target conditions' if en else '靶标条件')
        heading.setProperty('orbit', 'heading')
        self._form.insertRow(0, heading)
        slider = QSlider(Qt.Horizontal)
        slider.setAccessibleName(tr('距离 (m)'))
        slider.setSingleStep(10)
        slider.setPageStep(100)
        slider.valueChanged.connect(self._distance.setValue)
        self._form.addRow(slider)
        preview = QFrame()
        preview.setProperty('orbit', 'panel')
        self._panels.addWidget(preview, 1)
        layout = QVBoxLayout(preview)
        title = QLabel('Target preview' if en else '目标预览')
        title.setProperty('orbit', 'heading')
        layout.addWidget(title)
        ammo, weapon = QComboBox(), QComboBox()
        for box, name in ((ammo, tr('弹药')), (weapon, tr('武器'))):
            box.setAccessibleName(name)
            box.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            box.setMinimumContentsLength(20)
            layout.addWidget(box)
        for uid, row in dm.id_maps.get('Ammunitions', {}).items():
            ammo.addItem(f"{row.get('HUDName') or row.get('Name') or '—'}  #{uid}", uid)
        ammo.setCurrentIndex(max(0, ammo.findData(ammo_id)))
        readout = QLabel()
        details = QLabel()
        for label, role in ((readout, 'key'), (details, 'meta')):
            label.setProperty('orbit', role)
            label.setWordWrap(True)
            label.setTextFormat(Qt.PlainText)
            label.setTextInteractionFlags(Qt.TextSelectableByMouse)
            layout.addWidget(label)
        layout.addStretch()

        def refresh(*_):
            target = self.target()
            row = dm.id_maps.get('Ammunitions', {}).get(ammo.currentData())
            if not row:
                readout.setText(tr('无关联弹药'))
                slider.setEnabled(False)
                return
            with QSignalBlocker(slider):
                slider.setRange(0, min(1_000_000, max(3500, round(first_positive_range(row)), round(target.distance))))
                slider.setValue(round(target.distance))
            damage = dps_damage(row, target, battle_armor_settings(dm))
            gun = dm.id_maps.get('Weapons', {}).get(weapon.currentData())
            readings = [f'{target.distance:g} m']
            pen = penetration_at_distance(row, target.distance)
            if not damage.out_of_range and not damage.unsupported_target and pen < FLOAT32_MAX:
                readings.append(('Penetration' if en else '穿深') + f'  {pen:.5g} mm')
            if gun:
                burst, sustained = dps_from_damage(firing_cycle(gun), damage)
                readings.extend((tr('爆发DPS') + f'  {burst:.4g}', tr('持续DPS') + f'  {sustained:.4g}'))
            else:
                readings.append(tr('无关联武器'))
            readout.setText('\n'.join(readings))
            details.setText(_damage_source_text(damage))

        def choose_ammo(*_):
            with QSignalBlocker(weapon):
                weapon.clear()
                if ammo.currentData() is not None:
                    for gun in dm.get_ammunition_weapons(ammo.currentData()):
                        if gun:
                            weapon.addItem(f"{dm.get_name('Weapons', gun['Id'])}  #{gun['Id']}", gun['Id'])
                weapon.setEnabled(weapon.count() > 0)
            refresh()

        ammo.currentIndexChanged.connect(choose_ammo)
        weapon.currentIndexChanged.connect(refresh)
        self.target_changed.connect(refresh)
        if self.screen().availableGeometry().width() < 860:
            self._panels.setDirection(QBoxLayout.TopToBottom)
        choose_ammo()

    @staticmethod
    def _number_field():
        field = QDoubleSpinBox()
        field.setDecimals(6)
        field.setRange(0.0, 1_000_000.0)
        field.setKeyboardTracking(False)
        return field

    def target(self):
        """Return the current immutable target."""
        return self._target

    def set_target(self, target):
        """Replace the displayed target without emitting target_changed."""
        self._target = target
        split = target.kind == "vehicle" and target.armor is None
        with QSignalBlocker(self._kind), QSignalBlocker(self._mode):
            self._kind.setCurrentIndex(self._kind.findData(target.kind))
            self._mode.setCurrentIndex(int(split))

        armor = target.armor
        if split:
            # Match the actual split values, including the preset's unused single-mode value.
            armor = next((row[0] for row in self._preset_triples()
                          if row[1:] == (target.kinetic, target.chemical)), 0.0)
        self._values = {}
        for field, value in ((self._armor, armor), (self._kinetic, target.kinetic),
                             (self._chemical, target.chemical), (self._distance, target.distance),
                             (self._cover, target.cover_reduction)):
            self._set_value(field, value)
        self._sync_preset()
        self._sync_visibility()

    def _set_value(self, field, value):
        # Keep unedited values exact even when the spin box rounds its display.
        self._values[field] = value
        with QSignalBlocker(field):
            field.setValue(0.0 if value is None else value)

    def _preset_triples(self):
        return (self._preset.itemData(index) for index in range(1, self._preset.count()))

    def _sync_preset(self):
        triple = tuple(self._values[field] for field in (self._armor, self._kinetic, self._chemical))
        index = next((index for index, row in enumerate(self._preset_triples(), 1) if row == triple), 0)
        with QSignalBlocker(self._preset):
            self._preset.setCurrentIndex(index)

        with QSignalBlocker(self._infantry_preset):
            self._infantry_preset.setCurrentIndex(max(0, self._infantry_preset.findData(triple[0])))

    def _sync_visibility(self):
        vehicle = self._kind.currentData() == "vehicle"
        split = vehicle and self._mode.currentData()
        self._form.setRowVisible(self._mode, vehicle)
        self._form.setRowVisible(self._preset, vehicle and self._preset.count() > 1)
        self._form.setRowVisible(self._infantry_preset, not vehicle and self._infantry_preset.count() > 1)
        self._form.setRowVisible(self._armor, not split)
        self._form.setRowVisible(self._kinetic, split)
        self._form.setRowVisible(self._chemical, split)

    def _apply_preset(self, _):
        triple = self._preset.currentData()
        if triple is not None:
            for field, value in zip((self._armor, self._kinetic, self._chemical), triple):
                self._set_value(field, value)
            with QSignalBlocker(self._mode):
                self._mode.setCurrentIndex(int(triple[0] == 0 and any(triple[1:])))
            self._update()

    def _apply_infantry_preset(self, _):
        armor = self._infantry_preset.currentData()
        if armor is not None:
            self._set_value(self._armor, armor)
            self._update()

    def _edit_value(self, field, value):
        self._values[field] = value
        if field in (self._armor, self._kinetic, self._chemical):
            self._sync_preset()
        self._update()

    def _update(self, *_):
        self._sync_visibility()
        kind = self._kind.currentData()
        armor = self._values[self._armor]
        if kind == "vehicle":
            armor = None if self._mode.currentData() else (armor or 0.0)
        target = DpsTarget(kind=kind, armor=armor, kinetic=self._values[self._kinetic],
                           chemical=self._values[self._chemical], distance=self._values[self._distance],
                           cover_reduction=self._values[self._cover])
        if target != self._target:
            self._target = target
            self.target_changed.emit(target)
