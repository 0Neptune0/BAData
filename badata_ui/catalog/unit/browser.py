"""Unit card delegate and saved, composable default-loadout filters."""
from math import isfinite

from PySide6.QtCore import QRect, QSize, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QGridLayout, QHBoxLayout, QInputDialog, QLabel,
    QLineEdit, QMessageBox, QPushButton, QStyle, QToolTip, QVBoxLayout, QWidget,
)

from badata_ui.catalog.record_cards import RecordCardsDelegate
from badata_ui.catalog.readings import name_of, readings, unit_keys
from badata_ui.catalog.presentation import get_unit_type_name, get_weapon_type_name
from badata_ui.catalog.unit.profiles import METRICS, display, local
from badata_ui.theme import orbit_colors


def _columns(width, em):
    numeric = min(width // 5, em * 6)
    detail = width >= em * 31
    remaining = width - numeric * 3
    category = remaining // 3 if detail else 0
    return remaining - category, category, numeric, numeric, numeric


def _draw_row(painter, box, texts, em, icon=None):
    thumb = min(54, box.width() // 6) if box.width() >= em * 22 else 0
    if thumb and icon is not None and not icon.isNull():
        area = QRect(box.left() + 3, box.top() + 3, thumb - 4, box.height() - 6)
        painter.save()
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(orbit_colors()['night']))
        painter.drawRoundedRect(area, 4, 4)
        icon.paint(painter, area.adjusted(2, 1, -2, -1), Qt.AlignCenter)
        painter.restore()
    x = box.left() + thumb
    for i, (value, width) in enumerate(zip(texts, _columns(box.width() - thumb, em))):
        if width:
            rect = QRect(x + 4, box.top(), width - 8, box.height())
            painter.drawText(rect, Qt.AlignVCenter | (Qt.AlignRight if i > 1 else Qt.AlignLeft),
                             painter.fontMetrics().elidedText(value, Qt.ElideRight, rect.width()))
        x += width


def paint_table_row(painter, option, index, values):
    selected = option.state & QStyle.State_Selected
    hover = option.state & QStyle.State_MouseOver
    painter.save()
    colors = orbit_colors()
    painter.fillRect(option.rect, QColor(colors['selected' if selected else 'hover' if hover else 'sheet']))
    painter.setPen(QColor(colors['key' if selected else 'line']))
    painter.drawLine(option.rect.bottomLeft(), option.rect.bottomRight())
    painter.setPen(QColor(colors['key' if selected else 'ink']))
    _draw_row(painter, option.rect, values, option.fontMetrics.height(), index.data(Qt.DecorationRole))
    painter.restore()


class UnitTableHeader(QWidget):
    def __init__(self, view, table='Units'):
        super().__init__()
        self.view = view
        self.table = table
        self.setProperty('orbit', 'strip')

    def sizeHint(self):
        return QSize(0, self.fontMetrics().height() + 10)

    def paintEvent(self, event):
        from PySide6.QtGui import QPainter
        painter = QPainter(self)
        painter.setPen(QColor(orbit_colors()['soft']))
        box = QRect(0, 0, self.view.viewport().width(), self.height())
        columns = {
            'Units': (local('点数', 'Cost'), local('抗穿', 'KE'), local('最大（m）', 'Max (m)')),
            'Weapons': (local('瞄准（s）', 'Aim (s)'), local('装填（s）', 'Reload (s)'), local('弹匣', 'Mag')),
            'Ammunitions': (local('对地（m）', 'Ground (m)'), local('低空（m）', 'Low (m)'), local('高空（m）', 'High (m)')),
        }
        _draw_row(painter, box, (local('型号', 'Model'), local('类型', 'Type'), *columns[self.table]),
                  self.fontMetrics().height())


class UnitCardsDelegate(RecordCardsDelegate):
    def helpEvent(self, event, view, option, index):
        if not index.isValid():
            return False
        profiles = self.explorer.profiles
        uid = index.data(Qt.UserRole)
        specs = (self.explorer.dm.get_name('Specializations', sid) for sid in sorted(profiles.specs[uid]))
        info = profiles.default(uid)
        lines = [index.data(Qt.ToolTipRole), ' / '.join(specs), local('默认配装', 'Default loadout'), info.get('primary')]
        unit = self.explorer.dm.id_maps['Units'][uid]
        lines.extend(f'{k}   {v}' for k, v in readings('Units', info, unit_keys(unit), self.explorer._card_fields))
        lines.extend(f'{local(*title)}   {display(info[k])}' for k, title in METRICS.items() if info[k] is not None)
        QToolTip.showText(event.globalPos(), '\n'.join(filter(None, lines)), view.viewport(), option.rect)
        return True

    def paint(self, painter, option, index):
        view = self.explorer
        uid = index.data(Qt.UserRole)
        unit = view.dm.id_maps['Units'].get(uid)
        if not unit:
            return
        profiles = view.profiles
        info = profiles.default(uid)
        fav = '★ ' if uid in view._favorite_ids else ''
        name = fav + name_of(unit)
        cost, ke, distance = (display(info[k]) for k in ('cost', 'ke', 'range'))
        kind = get_unit_type_name(unit)
        if view.catalog_mode() == view._row_mode:
            paint_table_row(painter, option, index, (name, kind, cost, ke, distance))
            return
        metrics = readings('Units', info, unit_keys(unit), view._card_fields)
        self.draw_card(painter, option, index, name,
                       (f'{view.get_item_category(unit)} · {kind}', f'{cost} pt'), metrics)


def matches_profile(profiles, uid, filters):
    if 'spec' in filters and filters['spec'] not in profiles.specs[uid]:
        return False
    values = profiles.default(uid)
    if 'weapon' in filters and filters['weapon'] not in values['weapons']:
        return False
    for key in filters.keys() & METRICS.keys():
        low, high = filters[key]
        value = values[key]
        if value is None or (low is not None and value < low) or (high is not None and value > high):
            return False
    return True


def filter_label(dm, filters):
    parts = []
    for key, value in filters.items():
        if key == 'spec':
            parts.append(dm.get_name('Specializations', value))
        elif key == 'weapon':
            parts.append(get_weapon_type_name(value))
        else:
            low, high = value
            bounds = (f'≤ {high:g}' if low is None else f'≥ {low:g}' if high is None else f'{low:g}–{high:g}')
            parts.append(f'{local(*METRICS[key])} {bounds}')
    return ' · '.join(parts)


class UnitFilterDialog(QDialog):
    def __init__(self, explorer):
        super().__init__(explorer)
        self.explorer = explorer
        self.setWindowTitle(local('组合筛选 · 默认配装', 'Advanced filters · Default loadout'))
        self.settings = getattr(explorer._catalog_host, 'settings', None)
        layout = QVBoxLayout(self)
        presets = QHBoxLayout()
        self.presets = QComboBox()
        self.presets.setAccessibleName(local('已保存的筛选', 'Saved filters'))
        self.presets.setMinimumContentsLength(12)
        self.presets.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        presets.addWidget(self.presets, 1)
        for title, action in ((('载入', 'Load'), self.load), (('保存', 'Save'), self.save),
                              (('删除', 'Delete'), self.remove)):
            button = QPushButton(local(*title))
            button.clicked.connect(action)
            button.setEnabled(self.settings is not None)
            presets.addWidget(button)
        layout.addLayout(presets)
        self.saved = self.settings.get('unit_filters') if self.settings else {}
        self.saved = dict(self.saved) if isinstance(self.saved, dict) else {}
        self.presets.addItems(sorted(self.saved))
        grid = QGridLayout()
        layout.addLayout(grid)
        grid.addWidget(QLabel(local('属性', 'Attribute')), 0, 0)
        grid.addWidget(QLabel(local('最小值', 'Min')), 0, 1)
        grid.addWidget(QLabel(local('最大值', 'Max')), 0, 2)
        self.fields = {}
        for row, (key, title) in enumerate(METRICS.items(), 1):
            grid.addWidget(QLabel(local(*title)), row, 0)
            self.fields[key] = QLineEdit(), QLineEdit()
            for col, edit in enumerate(self.fields[key], 1):
                edit.setPlaceholderText(local('不限', 'Any'))
                edit.setAccessibleName(local(*title) + (' ≥' if col == 1 else ' ≤'))
                grid.addWidget(edit, row, col)
        dm = explorer.dm
        self.choices = {'spec': QComboBox(), 'weapon': QComboBox()}
        types = sorted({w['Type'] for w in dm.raw_data.get('Weapons', ()) if type(w.get('Type')) is int})
        specs = sorted({sid for values in explorer.profiles.specs.values() for sid in values})
        for key, title, ids, label in (
                ('spec', ('专精', 'Specialization'), specs, lambda sid: dm.get_name('Specializations', sid)),
                ('weapon', ('武器类型', 'Weapon type'), types, get_weapon_type_name)):
            combo = self.choices[key]
            combo.setAccessibleName(local(*title))
            combo.addItem(local('全部', 'All'))
            for code in ids:
                combo.addItem(f'{label(code)}  #{code}', code)
            row = grid.rowCount()
            grid.addWidget(QLabel(local(*title)), row, 0)
            grid.addWidget(combo, row, 1, 2)
        note = QLabel(local('各条件同时满足。射程、穿深分别取所有弹药的最大基础值，含 DPS 黑名单。方案保存本窗口条件，可与外部搜索和类别叠加。',
                            'All conditions must match. Range and penetration are independent maxima across all '
                            'rounds, including DPS exclusions. Saved rules combine with the main search and category.'))
        note.setWordWrap(True)
        layout.addWidget(note)
        controls = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel | QDialogButtonBox.Reset)
        controls.accepted.connect(self.apply)
        controls.rejected.connect(self.reject)
        controls.button(QDialogButtonBox.Reset).clicked.connect(lambda: self.populate({}))
        layout.addWidget(controls)
        self.populate(explorer.unit_filters)

    def populate(self, rules):
        for key, edits in self.fields.items():
            for edit, value in zip(edits, rules.get(key, (None, None))):
                edit.setText('' if value is None else str(value))
        for key, combo in self.choices.items():
            combo.setCurrentIndex(combo.findData(rules[key]) if key in rules else 0)

    def read(self):
        rules = {}
        for key, edits in self.fields.items():
            try:
                bounds = [float(e.text()) if e.text().strip() else None for e in edits]
                if any(v is not None and not isfinite(v) for v in bounds):
                    raise ValueError
                if None not in bounds and bounds[0] > bounds[1]:
                    raise ValueError
            except ValueError:
                QMessageBox.warning(self, local(*METRICS[key]), local('请输入有效区间。', 'Enter a valid interval.'))
                return None
            if bounds != [None, None]:
                rules[key] = bounds
        for key, combo in self.choices.items():
            if combo.currentIndex() > 0:
                rules[key] = combo.currentData()
        return rules

    def apply(self):
        rules = self.read()
        if rules is not None:
            self.explorer.unit_filters = rules
            self.explorer.filter_items()
            self.accept()

    def load(self):
        if self.presets.currentIndex() < 0:
            return
        rules = self.saved[self.presets.currentText()]
        if (not isinstance(rules, dict) or any(
                (type(value) is not int or self.choices[key].findData(value) < 0) if key in self.choices else
                (key not in self.fields or not isinstance(value, list) or len(value) != 2
                 or any(v is not None and type(v) not in (float, int) for v in value))
                for key, value in rules.items())):
            QMessageBox.warning(self, self.windowTitle(), local('当前数据源无法载入此方案。', 'Unavailable in this source.'))
            return
        self.populate(rules)

    def save(self):
        rules = self.read()
        if rules is None:
            return
        name, ok = QInputDialog.getText(self, self.windowTitle(), local('方案名称', 'Preset name'))
        name = name.strip()
        if not ok or not name:
            return
        if name in self.saved and QMessageBox.question(self, name, local('覆盖已有方案？', 'Replace preset?')) != QMessageBox.Yes:
            return
        self.saved[name] = rules
        self.settings.set('unit_filters', self.saved.copy())
        if self.presets.findText(name) < 0:
            self.presets.addItem(name)
        self.presets.setCurrentText(name)

    def remove(self):
        name = self.presets.currentText()
        if name in self.saved and QMessageBox.question(self, name, local('删除此方案？', 'Delete preset?')) == QMessageBox.Yes:
            del self.saved[name]
            self.settings.set('unit_filters', self.saved.copy())
            self.presets.removeItem(self.presets.currentIndex())
