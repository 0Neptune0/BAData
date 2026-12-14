"""Read-only current-frame unit list and fixed selection details."""
from collections import Counter, OrderedDict

from PySide6.QtCore import QSize, QSignalBlocker, Qt, Signal
from PySide6.QtWidgets import QComboBox, QLabel, QLineEdit, QListWidget, QListWidgetItem, QPushButton, QVBoxLayout, QWidget

from badata.i18n.i18n import tr
from badata.replay.replay_unit_identity import creation_unit_id
from .record_artwork import ArtworkIcons, UNIT_ART_FIELDS, unit_artwork_key
from .replay_sides import _creation_owner


_THUMBNAIL_SIZE = (48, 28)
_THUMBNAIL_FIELDS = UNIT_ART_FIELDS


class ReplayUnitPanel(QWidget):
    selected = Signal(object)
    locate = Signal(object)

    def __init__(self, *, show_details=True):
        super().__init__()
        self._show_details = show_details
        self._selected = None
        self._rows = None
        self._frame = {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        self.search = QLineEdit()
        self.search.setPlaceholderText(tr('筛选单位名或 NetId'))
        self.players = QComboBox()
        self.players.setAccessibleName(tr('筛选录制玩家'))
        self.units = QListWidget()
        self.units.setIconSize(QSize(*_THUMBNAIL_SIZE))
        self._artwork = ArtworkIcons(self)
        self._icons = OrderedDict()
        self._pending_icons = set()
        self._items_by_art = {}
        self.units.setAccessibleName(tr('已定位单位'))
        self.details = QLabel()
        self.details.setWordWrap(True)
        self.details.setTextFormat(Qt.PlainText)
        self.focus_button = QPushButton(tr('定位镜头'))
        self.focus_button.setAutoDefault(False)
        self.focus_button.clicked.connect(self._locate)
        widgets = (self.search, self.players, self.units)
        if show_details:
            widgets += (self.details,)
        else:
            self.details.setParent(self)
            self.details.hide()
        for widget in (*widgets, self.focus_button):
            layout.addWidget(widget)
        self.search.textChanged.connect(self._filter)
        self.players.currentIndexChanged.connect(self._filter)
        self.units.currentItemChanged.connect(self._selection_changed)

    def set_frame(self, units, player_sides, unit_records, can_focus, *, player_names, ammo_records):
        self._ammo_records = ammo_records
        player_ids = player_sides.keys() | player_names.keys()
        players = tuple((player, player_sides.get(player), player_names.get(player)) for player in sorted(player_ids))
        roster_changed = players != getattr(self, '_players', None)
        if roster_changed:
            self._players = players
            labels = {player: name or tr('玩家 {id}').format(id=player) for player, _, name in players}
            counts = Counter(label.casefold() for label in labels.values())
            self._player_labels = {player: f'{label} ({player})' if counts[label.casefold()] > 1 else label
                                   for player, label in labels.items()}
            current = self.players.currentData()
            with QSignalBlocker(self.players):
                self.players.clear()
                self.players.addItem(tr('所有玩家'), 'all')
                for player, side, _ in players:
                    label = self._player_labels[player]
                    if side == 'Alpha':
                        label += f" · {tr('蓝方')}"
                    elif side == 'Bravo':
                        label += f" · {tr('红方')}"
                    self.players.addItem(label, player)
                self.players.addItem(tr('未知玩家'), 'unknown')
                self.players.setCurrentIndex(max(0, self.players.findData(current)))
        counts = Counter(unit.net_id for unit in units)
        self._frame = {unit.net_id: unit for unit in units if counts[unit.net_id] == 1}
        self._can_focus = can_focus
        rows = {}
        for net_id, unit in self._frame.items():
            try:
                unit_id = creation_unit_id(unit.custom_data)
            except ValueError:
                unit_id = None
            record = unit_records.get(unit_id, {})
            name = record.get('HUDName') or record.get('Name')
            owner = _creation_owner(unit.custom_data)
            artwork = unit_artwork_key(record)
            rows[net_id] = (unit_id, name, owner if owner in player_ids else None, artwork)
        if roster_changed or rows != self._rows:
            self._rows = rows
            self._filter()
        else:
            self._update_details()

    def _filter(self):
        query, player = self.search.text().strip().casefold(), self.players.currentData()
        with QSignalBlocker(self.units):
            self.units.clear()
            self._items_by_art.clear()
            for net_id, (unit_id, name, owner, artwork) in sorted((self._rows or {}).items()):
                if player != 'all' and player != (owner if owner is not None else 'unknown'):
                    continue
                if query not in f'{name or ""} {net_id}'.casefold():
                    continue
                label = name or (tr('单位 ID {id}').format(id=unit_id) if unit_id is not None else tr('未知单位'))
                item = QListWidgetItem(f'{label} · NetId {net_id}')
                item.setData(Qt.UserRole, net_id)
                self.units.addItem(item)
                if any(artwork):
                    self._attach_thumbnail(item, artwork)
                if net_id == self._selected:
                    self.units.setCurrentItem(item)
        self._update_details()

    def _attach_thumbnail(self, item, artwork):
        self._items_by_art.setdefault(artwork, []).append(item)
        if artwork in self._icons:
            self._icons.move_to_end(artwork)
            item.setIcon(self._icons[artwork])
        elif artwork not in self._pending_icons:
            self._pending_icons.add(artwork)
            self._artwork.request('unit', dict(zip(_THUMBNAIL_FIELDS, artwork)),
                                  lambda icon: self._thumbnail_ready(artwork, icon), size=_THUMBNAIL_SIZE)

    def _thumbnail_ready(self, artwork, icon):
        self._pending_icons.discard(artwork)
        self._icons[artwork] = icon
        if len(self._icons) > 256:
            self._icons.popitem(last=False)
        for item in self._items_by_art.get(artwork, ()):
            item.setIcon(icon)

    def select_picked(self, net_id):
        self._selected = net_id
        with QSignalBlocker(self.search), QSignalBlocker(self.players):
            self.search.clear()
            self.players.setCurrentIndex(0)
        self._filter()
        if self.units.currentItem() is not None:
            self.units.scrollToItem(self.units.currentItem())

    def clear_selection(self):
        self._selected = None
        self._filter()

    def _selection_changed(self, current, _):
        self._selected = current.data(Qt.UserRole) if current is not None else None
        self._update_details()

    def _update_details(self):
        unit = self._frame.get(self._selected)
        self.focus_button.setEnabled(unit is not None and self._can_focus)
        self.selected.emit(self._selected if unit is not None else None)
        if not self._show_details:
            return
        if unit is None:
            text = tr('所选单位当前不可定位。') if self._selected is not None else tr('请选择单位；选择不会移动镜头。')
        else:
            unit_id, name, owner, _ = self._rows[self._selected]
            identity = (tr('{name}（当前 BAData 数据库，ID {id}）').format(name=name, id=unit_id) if name else
                        tr('单位数据库 ID：{id}').format(id=unit_id if unit_id is not None else '—'))
            x, y, z = unit.position
            player = (tr('创建记录玩家：{name}').format(name=self._player_labels[owner])
                      if owner is not None else tr('未知玩家'))
            text = (f'{identity}\nNetId {self._selected} · {player}\n'
                    + tr('回放世界坐标：{x:.2f}, {y:.2f}, {z:.2f}').format(x=x, y=y, z=z))
            status = unit.status
            health = tr('生命值：不可用')
            if status.health_points is not None:
                health = tr('最近记录的生命值：{points}').format(points=f'{status.health_points:.6g}')
            ammo = tr('弹药：不可用')
            if status.ammo is not None:
                entries = []
                for ammunition_id, quantity in status.ammo:
                    record = self._ammo_records.get(ammunition_id, {})
                    name = record.get('HUDName') or record.get('Name')
                    label = f'{name} (ID {ammunition_id})' if name else f'ID {ammunition_id}'
                    entries.append(f'{label} × {quantity}')
                ammo = tr('最近记录的弹药：{entries}').format(entries=', '.join(entries) or tr('无记录条目'))
            text += f'\n{health}\n{ammo}'
            if status.recorded_at_ms is not None:
                minutes, rest = divmod(status.recorded_at_ms, 60_000)
                seconds, millis = divmod(rest, 1000)
                time = f'{minutes:02d}:{seconds:02d}.{millis:03d}'
                source = tr('检查点快照') if status.source == 'checkpoint' else tr('单位创建记录')
                text += '\n' + tr('记录时间：{time} · {source}').format(time=time, source=source)
        if text != self.details.text():
            self.details.setText(text)

    def _locate(self):
        unit = self._frame.get(self._selected)
        if self._can_focus and unit is not None:
            self.locate.emit(unit.position)
