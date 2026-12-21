"""Default-loadout catalogue metrics and live comparisons for a single data source."""
from collections import defaultdict
from math import isfinite

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QGridLayout, QLabel, QProgressBar, QWidget

from badata.i18n.display_formats import metric_change, metric_number as display
from badata.i18n.i18n import get_language
from badata_ui.catalog.presentation import get_unit_type_name, loadout_dps


def local(zh, en):
    return en if get_language() == 'en' else zh


METRICS = {
    'cost': ('部署点数', 'Cost'),
    'hp': ('生命值', 'HP'),
    'ke': ('正面抗穿', 'Front KE'),
    'heat': ('正面抗破', 'Front HEAT'),
    'range': ('最大射程（m）', 'Max range (m)'),
    'pen': ('最大远端穿深', 'Max ground penetration'),
    'speed': ('越野速度', 'Cross-country speed'),
    'flight': ('最大飞行速度', 'Max flight speed'),
    'optics': ('地面侦察', 'Ground optics'),
}
DPS = {'burst': ('爆发 DPS', 'Burst DPS'), 'sustained': ('持续 DPS', 'Sustained DPS')}


def number(value):
    return value if type(value) in (int, float) and isfinite(value) else None


def profile(dm, uid, options):
    armor = dm.get_unit_armor(uid, options)
    mobility = dm.get_unit_mobility(uid, options)
    fly = dm.id_maps.get('FlyPresets', {}).get(mobility.get('FlyPresetId'), {})
    sensor = dm.get_unit_sensor(uid, options)
    effective = dm.get_effective_unit(uid, options)
    pairs = dm.get_unit_weapons_and_ammo_all(effective['Id'], options)
    ammo = {p['ammo']['Id']: p['ammo'] for p in pairs if p.get('ammo')}
    members = dm.relation_maps.get('unit_squad_member', {}).get(effective['Id'], ())
    weapons = {p['weapon']['Id']: p['weapon'] for p in pairs if p.get('weapon')}
    abilities = dm.get_unit_abilities(uid, options)
    air_ammo = [number(r.get('Quantity')) for wid, w in weapons.items()
                if w.get('Type') in (85, 86, 87, 88, 115)
                for r in dm.get_weapon_ammunitions(wid)
                if r.get('UnitId') in (None, effective['Id']) and r.get('AmmunitionId') in ammo]

    def capacity(flag, field):
        return max((v for a in abilities if a.get(flag) and (v := number(a.get(field))) is not None),
                   default=None)

    def maximum(*keys):
        return max((v for row in ammo.values() for key in keys
                    if (v := number(row.get(key))) is not None and v >= 0), default=None)

    return {
        'cost': number(dm.compute_unit_config_stats(uid, options)[0]),
        'hp': number(armor.get('MaxHealthPoints')),
        'plates': {k: number(v) for k, v in armor.items() if k.startswith(('KinArmor', 'HeatArmor'))},
        'ke': number(armor.get('KinArmorFront')),
        'heat': number(armor.get('HeatArmorFront')),
        'speed': number(mobility.get('MaxCrossCountrySpeed')),
        'flight': number(fly.get('MaxSpeed')),
        'optics': number(sensor.get('OpticsGround')),
        'range': maximum('GroundRange', 'LowAltRange', 'HighAltRange'),
        'pen': maximum('PenetrationAtGroundRange'),
        'ground': maximum('GroundRange'),
        'low': maximum('LowAltRange'),
        'high': maximum('HighAltRange'),
        'area': maximum('HealthAOERadius'),
        'slots': number(effective.get('InfantrySlots')),
        'stealth': number(effective.get('Stealth')),
        'members': sum(m.get('Quantity', m.get('Count', 1)) or 1 for m in members) if members else None,
        'mounts': len(weapons),
        'salvo': max((n for w in weapons.values() if w.get('Type') in (111, 112, 113)
                      and (n := number(w.get('ShotsPerBurstMax'))) is not None), default=None),
        'air_optics': number(sensor.get('OpticsHighAltitude')),
        'air_rounds': sum(air_ammo) if air_ammo and all(n is not None and n >= 0 for n in air_ammo) else None,
        'supply': capacity('IsResupplyAbility', 'ResupplyPoints'),
        'aps': capacity('IsAPS', 'APSQuantity'),
        'decoys': capacity('IsDecoy', 'DecoyQuantity'),
        'radar': any(a.get('IsRadar') for a in abilities),
        'primary': next((w.get('HUDName') or w.get('Name') for w in weapons.values()
                         if w.get('Type') in (110, 111, 112, 113, 114, 116, 80, 86)), None),
        'weapons': {w.get('Type') for w in weapons.values()},
        'ammo': {aid: row.get('HUDName') or row.get('Name') or str(aid) for aid, row in ammo.items()},
    }


class UnitProfiles:
    def __init__(self, dm):
        self.dm = dm
        self.defaults = {}
        self.groups = {}
        self.specs = defaultdict(set)
        for row in dm.raw_data.get('SpecializationAvailabilities', ()):
            if row.get('SpecializationId') is not None:
                self.specs[row.get('UnitId')].add(row['SpecializationId'])

    def default(self, uid):
        if uid not in self.defaults:
            self.defaults[uid] = profile(self.dm, uid, self.dm.get_default_unit_options(uid))
        return self.defaults[uid]

    def peers(self, uid):
        category = get_unit_type_name(self.dm.id_maps['Units'][uid])
        if category not in self.groups:
            values = defaultdict(list)
            for unit in self.dm.raw_data['Units']:
                if get_unit_type_name(unit) == category:
                    row = self.default(unit['Id'])
                    for key in METRICS:
                        if row[key] is not None:
                            values[key].append(row[key])
            self.groups[category] = values
        return self.groups[category]


class PeerBars(QWidget):
    """Mid-rank percentile among valid defaults of the same catalogue category."""

    def __init__(self, parent=None):
        super().__init__(parent)
        grid = QGridLayout(self)
        grid.setContentsMargins(4, 3, 4, 3)
        grid.setColumnStretch(1, 1)
        self.category = QLabel()
        self.category.setProperty('orbit', 'meta')
        self.category.setWordWrap(True)
        grid.addWidget(self.category, 0, 0, 1, 4)
        self.rows = {}
        for i, (key, title) in enumerate(METRICS.items(), 1):
            label = QLabel(local(*title))
            bar = QProgressBar()
            bar.setAccessibleName(label.text())
            bar.setRange(0, 100)
            bar.setMinimumWidth(76)
            bar.setTextVisible(False)
            percentile = QLabel()
            percentile.setProperty('orbit', 'key')
            value = QLabel()
            value.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            for col, widget in enumerate((label, bar, value, percentile)):
                grid.addWidget(widget, i, col)
            self.rows[key] = label, bar, value, percentile
        note = QLabel(local('同类默认配装的数值百分位，★ 表示前 20%（至少 5 个样本）。射程和穿深分别取全部弹药的基础最大值。',
                            'Rank vs. category defaults. ★ marks the top 20% with at least 5 samples. '
                            'Range and penetration use independent maxima across all ammunition.'))
        note.setWordWrap(True)
        note.setProperty('orbit', 'meta')
        grid.addWidget(note, len(METRICS) + 1, 0, 1, 4)

    def refresh(self, profiles, uid, options):
        current = profile(profiles.dm, uid, options)
        peers = profiles.peers(uid)
        category = get_unit_type_name(profiles.dm.id_maps['Units'][uid])
        self.category.setText(category + '  ·  ' + local('各项有效样本数见读数提示', 'Hover a reading for sample size'))
        for key, (label, bar, value, percentile) in self.rows.items():
            v, sample = current[key], peers[key]
            for widget in (label, bar, value, percentile):
                widget.setVisible(v is not None)
            if v is None:
                continue
            value.setText(display(v))
            count = len(sample)
            rank = (100 * (sum(x < v for x in sample) + sample.count(v) / 2) / count if count else None)
            bar.setValue(round(rank) if count else 0)
            star = count >= 5 and rank >= 80 and key != 'cost'
            percentile.setText(('★ ' if star else '') + (f'P{round(rank)}' if count else '—'))
            for widget in (label, bar, value, percentile):
                widget.setToolTip(f'{label.text()}   {v}   ·   n = {count}')


def loadout_changes(dm, uid, original, current):
    from badata_ui.catalog.readings import DISTANCE, UNIT

    if original == current:
        return []
    before, after = profile(dm, uid, original), profile(dm, uid, current)
    for row, options in ((before, original), (after, current)):
        row['burst'], row['sustained'] = loadout_dps(uid, options, dm)
    lines = []
    for key, title in (UNIT | METRICS | DPS).items():
        old, new = before[key], after[key]
        if old == new:
            continue
        delta = metric_change(new - old) if old is not None and new is not None else '—'
        label = local(*title)
        if key in DISTANCE:
            label += local('（m）', ' (m)')
        lines.append((label, display(old), display(new), delta))
    for sign, a, b in (('+', after, before), ('−', before, after)):
        ids = sorted(a['ammo'].keys() - b['ammo'].keys())
        if ids:
            lines.append((local('弹种 ', 'Ammunition ') + sign,
                          ', '.join(f"{a['ammo'][aid]} #{aid}" for aid in ids)))
    return lines


class LoadoutChanges(QFrame):
    def __init__(self):
        super().__init__()
        self.grid = QGridLayout(self)
        self.grid.setColumnStretch(0, 1)

    def refresh(self, dm, uid, original, current):
        while self.grid.count():
            widget = self.grid.takeAt(0).widget()
            widget.hide()
            widget.deleteLater()
        rows = loadout_changes(dm, uid, original, current)
        if not rows:
            message = QLabel(local('与原配置相比，所列读数和弹种未变。', 'Readings and rounds match the original loadout.'))
            message.setProperty('orbit', 'meta')
            message.setWordWrap(True)
            self.grid.addWidget(message, 0, 0, 1, 4)
            return
        headers = (local('相对原配置', 'Original loadout'), local('原值', 'Before'),
                   local('现值', 'Now'), local('变化', 'Change'))
        for i, row in enumerate([headers, *rows]):
            for j, text in enumerate(row):
                label = QLabel(text)
                label.setTextFormat(Qt.PlainText)
                label.setTextInteractionFlags(Qt.TextSelectableByMouse)
                label.setWordWrap(j == 0 or len(row) == 2)
                if j and len(row) == 4:
                    label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
                if i == 0 or j == 3:
                    label.setProperty('orbit', 'meta' if i == 0 else 'key')
                self.grid.addWidget(label, i, j, 1, 4 - j if j == len(row) - 1 else 1)
