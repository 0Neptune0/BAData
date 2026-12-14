"""Read-only presentation of verified links and events from an offline replay.

The caller resolves replay identity, filters to the selected lifetime, and owns
all navigation. These widgets do not infer relationships or change the camera.
"""
from bisect import bisect_right
from collections import defaultdict
from dataclasses import dataclass

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtWidgets import (
    QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QPushButton, QScrollArea, QSizePolicy, QVBoxLayout, QWidget,
)

from badata.i18n.i18n import get_language, tr


def _format_time(ms):
    minutes, rest = divmod(ms, 60_000)
    seconds, millis = divmod(rest, 1000)
    return f'{minutes:02d}:{seconds:02d}.{millis:03d}'


@dataclass(frozen=True)
class ReplayHistoryRow:
    time_ms: int
    label: str
    key: object = None  # Optional stable, hashable identifier within this lifetime.


@dataclass(frozen=True)
class ReplayUnitLink:
    net_id: int
    label: str
    relation: str


class _CardList(QListWidget):
    """Static-height list; the unit card owns scrolling."""

    enter_pressed = Signal()

    def __init__(self):
        super().__init__()
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setAutoScroll(False)

    def fit_rows(self):
        height = 2 * self.frameWidth() + sum(
            self.sizeHintForRow(i) for i in range(self.count()))
        self.setFixedHeight(height)

    def wheelEvent(self, event):
        event.ignore()

    def scrollTo(self, index, hint=None):
        pass

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            event.accept()
            self.enter_pressed.emit()
        else:
            previous = self.currentItem()
            super().keyPressEvent(event)
            current = self.currentItem()
            if current is None or current is previous:
                return
            area = self.parentWidget()
            while area is not None and not isinstance(area, QScrollArea):
                area = area.parentWidget()
            if area is not None and area.widget() is not None:
                point = self.viewport().mapTo(area.widget(), self.visualItemRect(current).center())
                area.ensureVisible(point.x(), point.y(), 0, 12)


class ReplayUnitHistoryWidget(QWidget):
    preview_requested = Signal(object)  # Recorded event time in ms, or None to clear.
    seek_requested = Signal(object)  # Original recorded event time, not the displayed checkpoint.

    _TIME = Qt.UserRole
    _TARGET = Qt.UserRole + 1
    _TEXT = Qt.UserRole + 2

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.playhead = QLabel()
        layout.addWidget(self.playhead)
        self.events = _CardList()
        self.events.setAccessibleName(tr('单位记录事件'))
        self.jump = QPushButton()
        self.jump.setAutoDefault(False)
        layout.addWidget(self.jump)
        layout.addWidget(self.events)
        self._items = {}
        self._ordered_items = []
        self._times = ()
        self._marker = self._empty = self._content = self._identity = None
        self._position = None
        self.events.itemSelectionChanged.connect(self._preview_selection)
        self.events.itemDoubleClicked.connect(self._activate)
        self.events.enter_pressed.connect(self._activate_selection)
        self.jump.clicked.connect(self._activate_selection)
        self.set_history((), 0)

    def set_history(self, rows, current_ms, checkpoints=(), *, exact_end_ms=None, identity=None):
        """Show verified rows; keep the selection only within the same identity."""
        language = get_language()
        content = tuple(rows), tuple(checkpoints), exact_end_ms, language
        identity_changed = identity != self._identity
        self._identity = identity
        selected = self._selected_item()
        if identity_changed or content != self._content:
            self._content = content
            self.jump.setText(tr('跳转到事件') if exact_end_ms is not None else tr('跳到事件检查点'))
            with QSignalBlocker(self.events):
                if identity_changed:
                    self.events.clear()
                    self._items.clear()
                    self._marker = self._empty = None
                self._reconcile_rows(content[0], content[1], exact_end_ms)
                if not identity_changed and selected is not None and selected.listWidget() is self.events:
                    if self._selected_item() is not selected:
                        self.events.setCurrentItem(selected)
                else:
                    self.events.setCurrentRow(-1)
                    self.events.clearSelection()
            self._sync_jump()
        if self._position != (current_ms, language):
            self._position = current_ms, language
            self.playhead.setText(tr('回放位置：{time}').format(time=_format_time(int(current_ms))))
        index = bisect_right(self._times, current_ms) - 1
        marker = self._ordered_items[index] if index >= 0 else None
        if marker is not self._marker:
            if self._marker is not None:
                self._set_marker(self._marker, False)
            self._marker = marker
            if marker is not None:
                self._set_marker(marker, True)
        if selected is not None and self._selected_item() is None:
            self.preview_requested.emit(None)

    def _reconcile_rows(self, rows, points, exact_end_ms):
        # Keep stream order for equal timestamps. Callers with a sliding window
        # should supply keys to distinguish identical observations across updates.
        rows = sorted(rows, key=lambda row: row.time_ms)
        occurrences = defaultdict(int)
        keys = []
        for row in rows:
            signature = (row.time_ms, row.label) if row.key is None else row.key
            base = row.key is not None, signature
            keys.append((base, occurrences[base]))
            occurrences[base] += 1
        keep = set(keys)
        if rows and self._empty is not None:
            self.events.takeItem(self.events.row(self._empty))
            self._empty = None
        for key, item in tuple(self._items.items()):
            if key not in keep:
                self.events.takeItem(self.events.row(item))
                del self._items[key]
                if self._marker is item:
                    self._marker = None
        self._ordered_items = []
        for i, (key, row) in enumerate(zip(keys, rows)):
            item = self._items.get(key)
            if item is None:
                item = self._items[key] = QListWidgetItem()
                self.events.insertItem(i, item)
            elif self.events.row(item) != i:
                self.events.takeItem(self.events.row(item))
                self.events.insertItem(i, item)
            self._ordered_items.append(item)
            if exact_end_ms is not None:
                target = row.time_ms if 0 <= row.time_ms <= exact_end_ms else None
            else:
                index = bisect_right(points, row.time_ms) - 1
                target = points[index] if index >= 0 else None
            text = tr('{time} · {event} · 跳至 {checkpoint}').format(
                time=_format_time(row.time_ms), event=row.label,
                checkpoint=_format_time(target) if target is not None else tr('不可用'))
            if item.data(self._TIME) != row.time_ms:
                item.setData(self._TIME, row.time_ms)
            if item.data(self._TARGET) != target:
                item.setData(self._TARGET, target)
            if item.data(self._TEXT) != text:
                item.setData(self._TEXT, text)
                item.setToolTip(text)
                self._set_marker(item, self._marker is item)
        self._times = tuple(row.time_ms for row in rows)
        if not rows:
            if self._empty is None:
                self._empty = QListWidgetItem()
                self._empty.setFlags(Qt.ItemFlag.NoItemFlags)
                self.events.addItem(self._empty)
            self._empty.setText(tr('没有该单位生命周期内可确认的事件。'))
        self.events.fit_rows()

    def _set_marker(self, item, marked):
        text = item.data(self._TEXT)
        item.setText(f'▶ {text}' if marked else text)

    def _selected_item(self):
        items = self.events.selectedItems()
        return items[0] if items else None

    def _sync_jump(self):
        item = self._selected_item()
        self.jump.setEnabled(item is not None and item.data(self._TARGET) is not None)

    def _preview_selection(self):
        self._sync_jump()
        item = self._selected_item()
        self.preview_requested.emit(item.data(self._TIME) if item is not None else None)

    def _activate_selection(self):
        self._activate(self._selected_item())

    def _activate(self, item):
        if item is not None and item.data(self._TARGET) is not None:
            self.seek_requested.emit(item.data(self._TIME))


class ReplayUnitLinksWidget(QWidget):
    unit_requested = Signal(object)
    locate_requested = Signal(object)
    _labels = {'carrier': '载具', 'passenger': '搭载单位', 'target': '记录目标'}

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.links = _CardList()
        self.links.setAccessibleName(tr('已核实的关联单位'))
        layout.addWidget(self.links)
        buttons = QHBoxLayout()
        self.select = QPushButton(tr('选择关联单位'))
        self.locate = QPushButton(tr('定位镜头'))
        for button in (self.select, self.locate):
            button.setAutoDefault(False)
            buttons.addWidget(button)
        layout.addLayout(buttons)
        self._rows = None
        self.links.currentItemChanged.connect(self._sync_buttons)
        self.links.itemDoubleClicked.connect(lambda item: self._activate(self.unit_requested, item))
        self.links.enter_pressed.connect(lambda: self._activate(self.unit_requested, self.links.currentItem()))
        self.select.clicked.connect(lambda: self._activate(self.unit_requested, self.links.currentItem()))
        self.locate.clicked.connect(lambda: self._activate(self.locate_requested, self.links.currentItem()))
        self.set_links(())

    def set_links(self, rows):
        rows = tuple(row for row in rows if row.relation in self._labels)
        if rows == self._rows:
            return
        self._rows = rows
        old_item = self.links.currentItem()
        old_selection = old_item.data(Qt.UserRole + 1) if old_item is not None else None
        with QSignalBlocker(self.links):
            self.links.clear()
            for row in rows:
                item = QListWidgetItem(f'{tr(self._labels[row.relation])} · {row.label} · NetId {row.net_id}')
                item.setData(Qt.UserRole, row.net_id)
                item.setData(Qt.UserRole + 1, (row.relation, row.net_id))
                self.links.addItem(item)
                if self.links.currentItem() is None and item.data(Qt.UserRole + 1) == old_selection:
                    self.links.setCurrentItem(item)
            if not rows:
                item = QListWidgetItem(tr('当前没有可确认的关联单位。'))
                item.setFlags(Qt.ItemFlag.NoItemFlags)
                self.links.addItem(item)
        self.links.fit_rows()
        self._sync_buttons()

    def _sync_buttons(self, *_):
        item = self.links.currentItem()
        available = item is not None and item.data(Qt.UserRole) is not None
        self.select.setEnabled(available)
        self.locate.setEnabled(available)

    @staticmethod
    def _activate(signal, item):
        if item is not None and item.data(Qt.UserRole) is not None:
            signal.emit(item.data(Qt.UserRole))
