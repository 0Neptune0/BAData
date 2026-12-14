"""Search the current replay frame without moving the camera."""
from dataclasses import dataclass

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QLabel, QLineEdit, QListWidget, QListWidgetItem, QSizePolicy, QVBoxLayout, QWidget

from badata.i18n.i18n import tr


@dataclass(frozen=True, slots=True)
class ReplaySearchUnit:
    net_id: int
    name: str
    player: str = ''


class ReplayUnitSearch(QWidget):
    unit_selected = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._rows = ()
        self._selected_id = None
        self._rendered = None
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.query = QLineEdit(self)
        self.query.setPlaceholderText(tr('搜索当前单位：名称、玩家或 NetId'))
        self.query.setAccessibleName(tr('搜索当前单位'))
        self.results = QListWidget(self)
        self.results.setAccessibleName(tr('单位搜索结果'))
        self.results.setMaximumHeight(132)
        self.status = QLabel(self)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        for widget in (self.query, self.status, self.results):
            layout.addWidget(widget)
        self.query.textChanged.connect(self._refresh)
        self.query.returnPressed.connect(self._select_first)
        self.results.itemClicked.connect(self._select)
        self.results.itemActivated.connect(self._select)
        self._refresh()

    def set_units(self, rows, *, selected_id=None):
        """Replace the searchable current-frame units; selection updates are silent."""
        self._rows = tuple(sorted(rows, key=lambda row: (row.name.casefold(), row.net_id)))
        self._selected_id = selected_id
        self._refresh()

    def _refresh(self, *_):
        tokens = self.query.text().casefold().split()
        matches = ()
        if tokens:
            matches = tuple(row for row in self._rows if all(
                token in f'{row.name} {row.player} NetId {row.net_id}'.casefold() for token in tokens))
        message = ('输入名称、玩家或 NetId 搜索。' if not tokens else
                   '当前帧没有可搜索的单位。' if not self._rows else '未找到匹配单位。' if not matches else '')
        self.status.setText(tr(message) if message else '')
        self.status.setVisible(bool(tokens and message))
        self.results.setVisible(bool(matches))
        if matches != self._rendered:
            self._rendered = matches
            self.results.clear()
            for row in matches:
                label = f'{row.name or tr("未知单位")} · NetId {row.net_id}'
                if row.player:
                    label += f' · {row.player}'
                item = QListWidgetItem(label)
                item.setData(Qt.ItemDataRole.UserRole, row.net_id)
                self.results.addItem(item)
        current = self.results.currentItem()
        if current is None or current.data(Qt.ItemDataRole.UserRole) != self._selected_id:
            chosen = next((self.results.item(i) for i in range(self.results.count())
                           if self.results.item(i).data(Qt.ItemDataRole.UserRole) == self._selected_id), None)
            self.results.setCurrentItem(chosen)

    def _select_first(self):
        item = self.results.currentItem() or self.results.item(0)
        if item is not None:
            self._select(item)

    def _select(self, item):
        net_id = item.data(Qt.ItemDataRole.UserRole)
        if net_id != self._selected_id:
            self._selected_id = net_id
            self.unit_selected.emit(net_id)
        self.query.clear()
