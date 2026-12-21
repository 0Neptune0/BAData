"""Browsable replay records. Build the index off-thread; create widgets on the GUI thread."""
from collections import defaultdict
from dataclasses import dataclass
from types import MappingProxyType

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
    QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from badata.i18n.i18n import tr
from badata.replay.replay_buildings import decode_building_change
from badata.replay.replay_reader import ReplayError, iter_native_packets, iter_session_messages
from badata.replay.replay_scene import decode_destroy_id, decode_unit_deaths
from badata.replay.replay_transforms import decode_creation_batch, decode_single_creation
from badata.replay.replay_unit_identity import creation_owner_id, creation_unit_id
from badata_ui.chart_toolbar import chart_tool_row


_LABELS = {
    'create': '单位创建记录',
    'remove': '实体移除记录',
    'death': '单位阵亡通知',
    'damage': '建筑伤害记录',
    'remnant': '建筑销毁请求',
    'marker': '文件标记',
}
_FACTIONS = {'Alpha': '蓝方', 'Bravo': '红方'}
_PAGE_SIZE = 100
_MAX_NATIVE_ROWS = 200_000


@dataclass(frozen=True, slots=True)
class ReplayEvent:
    time_ms: int
    kind: str
    entity_id: int | None = None
    source: str = ''
    label: str = ''
    damage: float | None = None
    remain_index: int | None = None
    room_phase: bool = False
    faction: str | None = None
    player_id: int | None = None
    unit_id: int | None = None
    birth_ms: int | None = None


@dataclass(frozen=True, slots=True)
class ReplayEventIndex:
    rows: tuple[ReplayEvent, ...]
    _by_kind: MappingProxyType
    _by_id: MappingProxyType
    _by_kind_and_id: MappingProxyType
    stream_available: bool
    truncated: bool
    invalid_packets: int
    stream_error: str
    _by_faction: MappingProxyType | None = None

    @property
    def factions(self):
        return tuple(side for side in ('Alpha', 'Bravo') if self._by_faction and (side, None) in self._by_faction)

    def matches(self, kind=None, entity_id=None, *, faction=None):
        """Return ordered row indices; only explicit affiliations match a faction filter."""
        if faction is not None:
            if entity_id is None:
                return self._by_faction.get((faction, kind), ()) if self._by_faction else ()
            indices = self.matches(kind, entity_id)
            return tuple(i for i in indices if self.rows[i].faction == faction)
        if kind is None and entity_id is None:
            return range(len(self.rows))
        if kind is None:
            return self._by_id.get(entity_id, ())
        if entity_id is None:
            return self._by_kind.get(kind, ())
        return self._by_kind_and_id.get((kind, entity_id), ())


def _packet_events(time_ms, code, kind, payload, player_sides, active):
    if code in (0xcb, 0xd2):
        records = (decode_creation_batch(bytes(payload)) if code == 0xcb
                   else (decode_single_creation(bytes(payload)),))
        events = []
        for row in records:
            active.pop(row.net_id, None)  # NetIds can be reused, even by non-units.
            if row.type_name != 'Unit':
                continue
            try:
                owner = creation_owner_id(row.custom_data) or None
            except ReplayError:
                owner = None
            try:
                unit_id = creation_unit_id(row.custom_data)
            except ReplayError:
                unit_id = None
            birth = ReplayEvent(time_ms, 'create', row.net_id, faction=player_sides.get(owner),
                                player_id=owner, unit_id=unit_id, birth_ms=time_ms)
            active[row.net_id] = birth
            events.append(birth)
        return events
    if code in (0xd4, 0xd1):
        kind = 'remove' if code == 0xd4 else 'death'
        ids = (decode_destroy_id(payload),) if code == 0xd4 else decode_unit_deaths(payload)
        events = []
        for net_id in ids:
            birth = active.pop(net_id, None)
            events.append(ReplayEvent(time_ms, kind, net_id, faction=birth.faction if birth else None,
                                      player_id=birth.player_id if birth else None,
                                      unit_id=birth.unit_id if birth else None,
                                      birth_ms=birth.time_ms if birth else None))
        return events
    if code == 0 and kind in (0x53, 0x54):
        row = decode_building_change(payload)
        return (ReplayEvent(time_ms, 'damage' if kind == 0x53 else 'remnant', row.building_id,
                            damage=row.damage, remain_index=row.remain_index),)
    return ()


def build_event_index(data, streams, *, cancelled=None):
    """Read the native session once on a worker, without replaying checkpoint entities.

    Keep file markers even when the session is absent, partially readable, or capped.
    A cancellation raises InterruptedError; never publish a cancelled result.
    """
    def check_cancelled():
        if cancelled is not None and cancelled():
            raise InterruptedError()

    rows = []
    invalid_packets = 0
    stream_error = ''
    truncated = False
    player_sides = {owner: side for owner, side in getattr(data, 'player_sides', ())
                    if side in ('Alpha', 'Bravo')}
    active = {}
    check_cancelled()
    if streams is not None:
        try:
            for time_ms, _, packet in iter_session_messages(streams.session, validate_envelope=False):
                check_cancelled()
                for code, kind, payload in iter_native_packets(packet):
                    check_cancelled()
                    try:
                        for row in _packet_events(time_ms, code, kind, payload, player_sides, active):
                            if len(rows) >= _MAX_NATIVE_ROWS:
                                truncated = True
                                break
                            rows.append(row)
                            if len(rows) % 1024 == 0:
                                check_cancelled()
                    except ValueError:  # Creation decoders may raise plain ValueError.
                        invalid_packets += 1
                        if code in (0xcb, 0xd2, 0xd4, 0xd1):
                            active.clear()  # A lifecycle gap invalidates the known live-ID map.
                    if truncated:
                        break
                if truncated:
                    break
        except ReplayError as exc:
            stream_error = str(exc)
    for marker in data.timeline:
        check_cancelled()
        rows.append(ReplayEvent(marker.time_ms, 'marker', source=marker.source,
                                label=marker.label, room_phase=marker.is_room_phase))
    rows.sort(key=lambda row: row.time_ms)  # Stable within the stream and within file markers.
    kinds, ids, kind_ids, factions = (defaultdict(list) for _ in range(4))
    for i, row in enumerate(rows):
        if i % 1024 == 0:
            check_cancelled()
        kinds[row.kind].append(i)
        if row.entity_id is not None:
            ids[row.entity_id].append(i)
            kind_ids[row.kind, row.entity_id].append(i)
        if row.faction is not None:
            factions[row.faction, None].append(i)
            factions[row.faction, row.kind].append(i)

    def freeze(mapping):
        return MappingProxyType({key: tuple(indices) for key, indices in mapping.items()})

    result = ReplayEventIndex(tuple(rows), freeze(kinds), freeze(ids), freeze(kind_ids),
                              streams is not None, truncated, invalid_packets, stream_error, freeze(factions))
    check_cancelled()
    return result


class ReplayEventBrowser(QWidget):
    """Read-only paged browser; seek_requested carries the recorded replay-relative ms."""
    seek_requested = Signal(int)
    selected_event_changed = Signal(object)  # replay-relative ms, or None on clear

    def __init__(self, parent=None, *, embedded=False):
        super().__init__(parent)
        self._index = None
        self._empty_status = tr('尚无事件索引。')
        self._matches = ()
        self._page = 0
        self._selected_event_ms = None
        layout = QVBoxLayout(self)
        if embedded:
            layout.setContentsMargins(0, 0, 0, 0)
        filters = QHBoxLayout()
        self._kind = QComboBox()
        self._kind.addItem(tr('所有事件'), None)
        for kind, label in _LABELS.items():
            self._kind.addItem(tr(label), kind)
        self._faction = QComboBox()
        self._faction.setAccessibleName(tr('事件阵营筛选'))
        self._entity_id = QLineEdit()
        self._entity_id.setClearButtonEnabled(True)
        self._entity_id.setMaxLength(12)
        self._entity_id.setPlaceholderText(tr('NetId / 建筑 ID'))
        self._entity_id.setAccessibleName(tr('事件 ID 筛选'))
        filters.addWidget(self._kind)
        filters.addWidget(self._faction, 1)
        if not embedded:
            filters.addWidget(self._entity_id, 1)
        layout.addLayout(filters)
        if embedded:
            layout.addWidget(self._entity_id)
        self._status = QLabel()
        self._status.setProperty('orbit', 'meta')
        self._status.setTextFormat(Qt.TextFormat.PlainText)
        self._status.setWordWrap(True)
        layout.addWidget(self._status)
        self._table = QTableWidget(0, 5)
        self._table.setAlternatingRowColors(True)
        self._table.setHorizontalHeaderLabels([tr(label) for label in ('时间 (ms)', '事件', 'ID', '阵营', '详情')])
        if embedded:
            self._table.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
            self._table.setMinimumWidth(0)
        self._table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self._table.verticalHeader().hide()
        self._table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self._table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self._table)
        footer_row, footer = chart_tool_row()
        self._prev = QPushButton(tr('上一页'))
        self._next = QPushButton(tr('下一页'))
        self._seek = QPushButton(tr('跳转到事件'))
        self._seek.setProperty('orbit', 'primary')
        self._prev.setProperty('orbit', 'plain')
        self._next.setProperty('orbit', 'plain')
        for button in (self._prev, self._next, self._seek):
            button.setAutoDefault(False)
            footer.addWidget(button)
        layout.addWidget(footer_row)
        self._kind.currentIndexChanged.connect(self._refilter)
        self._faction.currentIndexChanged.connect(self._refilter)
        self._entity_id.textChanged.connect(self._refilter)
        self._prev.clicked.connect(lambda: self._step(-1))
        self._next.clicked.connect(lambda: self._step(1))
        self._seek.clicked.connect(lambda: self._seek_row(self._table.currentRow()))
        self._table.itemSelectionChanged.connect(self._sync_seek)
        self._table.cellActivated.connect(self._seek_row)
        self.set_index(None)

    def set_index(self, index):
        """Install a worker result, or pass None to clear the previous replay."""
        self._empty_status = tr('尚无事件索引。')
        self._set_index(index)

    def set_loading(self):
        self._empty_status = tr('正在整理回放事件…')
        self._set_index(None)

    def set_error(self, message):
        self._empty_status = tr('无法整理回放事件：{error}').format(error=message)
        self._set_index(None)

    def _set_index(self, index):
        self._index = index
        factions = index.factions if index is not None else ()
        with QSignalBlocker(self._faction):
            self._faction.clear()
            self._faction.addItem(tr('所有阵营'), None)
            for faction in factions:
                self._faction.addItem(tr(_FACTIONS[faction]), faction)
        self._faction.setVisible(bool(factions))
        self._table.setColumnHidden(3, not factions)
        self._refilter()

    def _refilter(self, *_):
        self._matches = ()
        self._page = 0
        self._invalid_id = False
        if self._index is not None:
            text = self._entity_id.text().strip()
            entity_id = None
            if text:
                try:
                    if '_' in text:
                        raise ValueError()
                    entity_id = int(text, 10)
                except ValueError:
                    self._invalid_id = True
            if not self._invalid_id:
                self._matches = self._index.matches(self._kind.currentData(), entity_id,
                                                    faction=self._faction.currentData())
        self._render_page()

    def _step(self, delta):
        page = self._page + delta
        if 0 <= page and page * _PAGE_SIZE < len(self._matches):
            self._page = page
            self._render_page()

    def _render_page(self):
        count = len(self._matches)
        first = self._page * _PAGE_SIZE
        page = self._matches[first:first + _PAGE_SIZE]
        self._table.clearSelection()
        self._table.setCurrentCell(-1, -1)
        self._table.setRowCount(len(page))
        for i, row_index in enumerate(page):
            row = self._index.rows[row_index]
            fields = []
            if row.kind == 'marker':
                fields.append(f'{row.source} · {row.label if row.room_phase else tr(row.label)}')
            if row.damage is not None:
                fields.append(tr('记录伤害：{damage}').format(damage=row.damage))
            if row.remain_index is not None:
                fields.append(tr('记录残骸索引：{index}').format(index=row.remain_index))
            for col, text in enumerate((str(row.time_ms), tr(_LABELS[row.kind]),
                                        '' if row.entity_id is None else str(row.entity_id),
                                        tr(_FACTIONS[row.faction]) if row.faction in _FACTIONS else '',
                                        '；'.join(fields))):
                self._table.setItem(i, col, QTableWidgetItem(text))
        self._prev.setEnabled(self._page > 0)
        self._next.setEnabled(first + len(page) < count)
        self._sync_seek()
        if self._index is None:
            self._status.setText(self._empty_status)
            return
        index = self._index
        status = [tr('请输入整数 ID。') if self._invalid_id else
                  tr('显示 {first}–{last} / {count} 条记录。').format(
                      first=first + 1 if count else 0, last=first + len(page), count=count)]
        if not index.stream_available:
            status.append(tr('会话流不可用，仅显示文件标记。'))
        if index.invalid_packets:
            status.append(tr('已跳过 {count} 个无法解码的数据包。').format(count=index.invalid_packets))
        if index.stream_error:
            status.append(tr('会话读取提前终止：{error}').format(error=index.stream_error))
        if index.truncated:
            status.append(tr('原生事件达到 {count} 条上限；后续记录未索引。').format(count=_MAX_NATIVE_ROWS))
        self._status.setText(' '.join(status))

    def _sync_seek(self):
        selected = self._table.selectionModel().selectedRows()
        event = self._event_at_row(selected[0].row()) if selected else None
        self._seek.setEnabled(event is not None)
        ms = event.time_ms if event is not None else None
        if ms != self._selected_event_ms:
            self._selected_event_ms = ms
            self.selected_event_changed.emit(ms)

    def _event_at_row(self, row):
        offset = self._page * _PAGE_SIZE + row
        if self._index is not None and 0 <= row < _PAGE_SIZE and offset < len(self._matches):
            return self._index.rows[self._matches[offset]]
        return None

    def _seek_row(self, row, _column=0):
        event = self._event_at_row(row)
        if event is not None:
            self.seek_requested.emit(event.time_ms)
