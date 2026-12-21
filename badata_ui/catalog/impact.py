"""Ammunition reference plots and target-specific, per-hit estimates."""
from math import ceil, isfinite

from PySide6.QtCore import QPointF, QRect, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import (
    QComboBox, QFormLayout, QFrame, QLabel, QSpinBox, QVBoxLayout, QWidget,
)

from badata.battle.armor_mechanics import (
    ARMOR_BYPASS, ARMOR_KINETIC, FLOAT32_MAX, armor_for_ammo, armor_targeted,
    first_positive_range, penetration_at_distance,
)
from badata.battle.dps_mechanics import DpsTarget, battle_armor_settings, dps_damage
from badata.battle.trajectory_preview import BOMB_TYPES, PROFILE_TYPES
from badata_ui.theme import orbit_colors
from .instruments import ReadoutStrip
from .presentation import _damage_source_text
from .readings import name_of
from .unit.profiles import display, local, number


def _penetration(ammo, distance):
    if armor_targeted(ammo) == ARMOR_BYPASS or number(ammo.get('PenetrationAtGroundRange')) is None:
        return None
    if armor_targeted(ammo) == ARMOR_KINETIC and number(ammo.get('PenetrationAtMinRange')) is None:
        return None
    value = penetration_at_distance(ammo, distance)
    return value if isfinite(value) and value < FLOAT32_MAX else None


class AmmoEnvelope(QWidget):
    def __init__(self, ammo):
        super().__init__()
        self.ranges = [(local('地面', 'Ground'), number(ammo.get('GroundRange'))),
                       (local('低空', 'Low air'), number(ammo.get('LowAltRange'))),
                       (local('高空', 'High air'), number(ammo.get('HighAltRange')))]
        self.minimum = max(0, ammo.get('MinimalRange') or 0)
        self.radii = [(label, v) for label, key in (
            (local('杀伤半径', 'Damage'), 'HealthAOERadius'), (local('压制半径', 'Stress'), 'StressAOERadius'),
            (local('烟幕半径', 'Smoke'), 'SmokeRadius')) if (v := number(ammo.get(key))) and v > 0]
        self.radii.sort(key=lambda pair: -pair[1])
        self.dispersion = None
        if ammo.get('TrajectoryType') in BOMB_TYPES | PROFILE_TYPES and not ammo.get('Seeker'):
            horizontal = number(ammo.get('DispersionHorizontalRadius'))
            vertical = number(ammo.get('DispersionVerticalRadius'))
            if horizontal and vertical and min(horizontal, vertical) > 0:
                self.dispersion = horizontal, vertical
        self.curve = []
        end = first_positive_range(ammo)
        if end > self.minimum:
            for i in range(65):
                d = self.minimum + (end-self.minimum) * i/64
                pen = _penetration(ammo, d)
                if pen is None:
                    self.curve.clear()
                    break
                self.curve.append((d, pen))
        bands = 5 + 6*bool(self.curve) + 5*bool(self.radii) + 5*bool(self.dispersion)
        self.setMinimumHeight(self.fontMetrics().height() * bands + 18)
        self.setAccessibleName(' · '.join(f'{label} {display(n)} m' for label, n in self.ranges + self.radii))

    def paintEvent(self, event):
        colors = orbit_colors()
        h, w = self.fontMetrics().height(), self.width()
        span = max(1, *(n or 0 for _, n in self.ranges))
        left = max(self.fontMetrics().horizontalAdvance(s) for s, _ in self.ranges)+10
        right = max(self.fontMetrics().horizontalAdvance(display(n)+' m') for _, n in self.ranges)+10
        width = max(0, w-left-right)
        with QPainter(self) as p:
            p.setRenderHint(QPainter.Antialiasing)
            p.setPen(QColor(colors['soft']))
            p.drawText(QRect(0, 0, w, h+3), Qt.AlignVCenter | Qt.AlignLeft,
                       local('基础射程 · 最小 ', 'Base range · minimum ') + f'{self.minimum:g} m')
            for i, (label, value) in enumerate(self.ranges):
                y = 5+int(h*(1.3+i*1.25))
                p.drawText(QRect(0, y, left, h), Qt.AlignVCenter | Qt.AlignLeft, label)
                p.drawText(QRect(w-right, y, right, h), Qt.AlignVCenter | Qt.AlignRight, display(value)+' m')
                p.fillRect(left, y+h//3, width, h//3, QColor(colors['line']))
                if value and value > self.minimum:
                    offset = round(width*self.minimum/span)
                    p.fillRect(left+offset, y+h//3, round(width*value/span)-offset, h//3,
                               QColor(colors['key' if i == 0 else 'ochre']))
            y = 5+5*h
            if self.curve:
                peak = max(1, max(v for _, v in self.curve))
                p.drawText(0, y+h, local('穿深随距离变化', 'Penetration by distance'))
                y += h+3
                p.setPen(QColor(colors['line']))
                for i in range(4):
                    p.drawLine(4, y+h*i, w-4, y+h*i)
                p.setPen(QPen(QColor(colors['key']), 2))
                p.drawPolyline(QPolygonF([QPointF(4+(w-8)*i/64, y+3*h*(1-v/peak))
                                          for i, (_, v) in enumerate(self.curve)]))
                p.setPen(QColor(colors['ink']))
                for (d, value), alignment in ((self.curve[0], Qt.AlignLeft), (self.curve[-1], Qt.AlignRight)):
                    p.drawText(QRect(3, y+3*h+3, w-6, h+3), alignment | Qt.AlignVCenter, f'{d:g} m · {value:.4g}')
                y += 5*h
            if self.radii:
                r = min(2*h, w//6)
                for i, (label, value) in enumerate(self.radii):
                    color = QColor(colors[('ochre', 'key', 'soft')[i]])
                    p.setPen(QPen(color, 1.5))
                    color.setAlpha(36)
                    p.setBrush(color)
                    radius = r*value/self.radii[0][1]
                    p.drawEllipse(QPointF(r+4, y+2*h), radius, radius)
                    p.drawText(2*r+18, y+(i+1)*h+4, f'{label}  {value:g} m')
                y += 5*h
            if self.dispersion:
                x_radius, y_radius = self.dispersion
                r = min(2*h, w//6)
                scale = r / max(self.dispersion)
                p.setPen(QPen(QColor(colors['ochre']), 1.5, Qt.DashLine))
                p.setBrush(Qt.NoBrush)
                p.drawEllipse(QPointF(r+4, y+2*h), x_radius*scale, y_radius*scale)
                p.setPen(QColor(colors['soft']))
                p.drawText(2*r+18, y+h, local('散布半径 · 原始参数', 'Dispersion radii · raw'))
                p.drawText(2*r+18, y+2*h+3, local('水平 ', 'Horizontal ') + display(x_radius))
                p.drawText(2*r+18, y+3*h+6, local('垂直 ', 'Vertical ') + display(y_radius))


class ImpactPanel(QFrame):
    armor_changed = Signal(object)

    def __init__(self, dm, ammo):
        super().__init__()
        self.dm, self.ammo = dm, ammo
        self.setProperty('orbit', 'panel')
        layout = QVBoxLayout(self)
        heading = QLabel(local('单发命中估算 · 目标默认配装', 'Per-hit estimate · default target loadout'))
        heading.setProperty('orbit', 'heading')
        heading.setWordWrap(True)
        layout.addWidget(heading)
        form = QFormLayout()
        form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        layout.addLayout(form)
        self.unit = QComboBox()
        self.unit.setEditable(True)
        self.unit.setInsertPolicy(QComboBox.NoInsert)
        self.unit.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.unit.setMinimumContentsLength(12)
        self.unit.completer().setFilterMode(Qt.MatchContains)
        self.unit.completer().setCaseSensitivity(Qt.CaseInsensitive)
        self.unit.addItem(local('选择目标或输入型号', 'Select or type a model'), None)
        targets = [u for u in dm.id_maps.get('Units', {}).values()
                   if u.get('Type') in (2, 4, 8) and u.get('CategoryType') != 4]
        for u in sorted(targets, key=name_of):
            self.unit.addItem(f"{name_of(u)}  #{u['Id']}", u['Id'])
        self.side = QComboBox()
        for key, zh, en in [('Front', '正面', 'Front'), ('Sides', '侧面', 'Side'),
                            ('Rear', '后方', 'Rear'), ('Top', '顶部', 'Top')]:
            self.side.addItem(local(zh, en), key)
        if ammo.get('TopArmorAttack'):
            self.side.setCurrentIndex(3)
        self.distance = QSpinBox()
        maximum = max((v or 0 for v in (number(ammo.get(key)) for key in ('GroundRange', 'LowAltRange', 'HighAltRange'))))
        self.distance.setRange(0, min(2147483647, max(10000, int(maximum) + 1000)))
        self.distance.setSingleStep(25)
        self.distance.setSuffix(' m')
        self.distance.setValue(int(max(ammo.get('MinimalRange') or 0, min(500, first_positive_range(ammo)))))
        form.addRow(local('目标单位', 'Target'), self.unit)
        form.addRow(local('受击方向', 'Facing'), self.side)
        form.addRow(local('交战距离', 'Distance'), self.distance)
        self.results = ReadoutStrip()
        layout.addWidget(self.results)
        self.note = QLabel()
        self.note.setTextFormat(Qt.PlainText)
        self.note.setWordWrap(True)
        self.note.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(self.note)
        self.unit.currentIndexChanged.connect(self.refresh)
        self.unit.editTextChanged.connect(self.refresh)
        self.side.currentIndexChanged.connect(self.refresh)
        self.distance.valueChanged.connect(self.refresh)
        self.refresh()

    def selection(self):
        return self.unit.currentData(), self.side.currentIndex(), self.distance.value()

    def restore(self, state):
        uid, index, distance = state
        self.unit.setCurrentIndex(max(0, self.unit.findData(uid)))
        self.side.setCurrentIndex(index)
        self.distance.setValue(distance)
        self.refresh()

    def refresh(self):
        uid, _, distance = self.selection()
        ammo = self.ammo
        self.results.hide()
        self.side.setEnabled(False)
        if uid is None or self.unit.currentText() != self.unit.itemText(self.unit.currentIndex()):
            self.note.setText(local('支持步兵、地面载具与低空直升机。', 'Supports infantry, vehicles and low-flying helicopters.'))
            return
        options = self.dm.get_default_unit_options(uid)
        effective = self.dm.get_effective_unit(uid, options)
        armor = self.dm.get_unit_armor(uid, options)
        kind = {2: 'infantry', 4: 'vehicle', 8: 'helicopter'}.get(effective.get('Type'))
        if not kind or not armor or number(ammo.get('Damage')) is None:
            self.note.setText(local('缺少目标装甲或伤害记录。', 'Target armor or damage unavailable.'))
            return
        generic = number(armor.get('ArmorValue'))
        bypass = armor_targeted(ammo) == ARMOR_BYPASS
        directional = not generic and kind != 'infantry'
        self.side.setEnabled(directional and not bypass and not ammo.get('TopArmorAttack'))
        side = 'Top' if ammo.get('TopArmorAttack') else self.side.currentData()
        ke, heat = (number(armor.get(prefix + side)) for prefix in ('KinArmor', 'HeatArmor'))
        plate = armor_for_ammo(ammo, ke, heat) if directional else generic
        p = _penetration(ammo, distance)
        if not bypass and (plate is None or p is None):
            self.note.setText(local('缺少该方向装甲或穿深数据。', 'Missing armor or penetration data.'))
            return
        target = DpsTarget(kind, None if directional else generic or 0, ke or 0, heat or 0, distance)
        self.armor_changed.emit(target)
        maximum = number(ammo.get('LowAltRange' if kind == 'helicopter' else 'GroundRange'))
        if not maximum or maximum < 0:
            self.note.setText(local('该目标没有有效基础射程。', 'No valid base range for this target.'))
            return
        hit = dps_damage(ammo, target, battle_armor_settings(self.dm), max_range=maximum)
        if hit.unsupported_target:
            self.note.setText(local('此弹药不支持直接攻击该目标。', 'Direct fire against this target is unsupported.'))
            return
        if hit.out_of_range or distance < (ammo.get('MinimalRange') or 0):
            self.note.setText(local('距离不在基础射程内。', 'Outside the base range.'))
            return
        hp = number(armor.get('MaxHealthPoints'))
        hits = ceil(hp/hit.effective) if hp and hp > 0 and hit.effective > 0 else None
        rows = [] if bypass else [(local('当前穿深', 'Penetration'), display(p)),
                                   (local('目标装甲', 'Armor'), display(plate)),
                                   (local('穿深余量', 'Margin'), f'{p-plate:+.4g}')]
        rows += [(local('单发伤害', 'Damage'), f'{hit.effective:.4g}'),
                 (local('目标生命', 'HP'), display(hp)), (local('所需命中', 'Hits'), display(hits))]
        self.results.set_values(rows)
        self.note.setText(_damage_source_text(hit) + '\n' + local(
            '按连续同部位命中、生命值归零估算。未计命中率、拦截、溅射、掩体及成员分摊。穿深余量不等于击穿判定。',
            'Identical direct hits to zero HP. Excludes accuracy, interception, splash, cover and squad distribution. '
            'Margin is not a penetration verdict.'))
