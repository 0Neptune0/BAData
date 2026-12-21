"""Orbit catalog tiles and compact instrument rows, painted only for visible records."""
from PySide6.QtCore import QRect, QSize, Qt
from PySide6.QtGui import QColor, QFont, QPen
from PySide6.QtWidgets import QListView, QStyle, QStyledItemDelegate, QToolTip

from badata_ui.catalog.readings import (
    FIELDS, ammo_keys, ammo_values, name_of, readings, target_text, weapon_values,
)
from badata_ui.theme import current_appearance, orbit_colors
from .unit.profiles import display, local


def field_menu(view):
    menu = view._mode_menu
    menu.clear()
    for mode, title in view._view_modes.items():
        action = menu.addAction(title)
        action.setCheckable(True)
        action.setChecked(view.catalog_mode() == mode)
        action.triggered.connect(lambda _, m=mode: view.set_catalog_view(m))
    menu.addSeparator()
    fields = FIELDS[view.data_key]
    selected = [k for k in view._card_fields if k in fields]

    def apply(keys):
        main = view._index_browser or view
        for page in {main, *main._record_panels(), view}:
            page._card_fields = list(keys)
            page.item_list.viewport().update()
        if view._catalog_host:
            settings = view._catalog_host.settings
            saved = settings.get('catalog_card_fields', {})
            settings.set('catalog_card_fields', {**(saved if isinstance(saved, dict) else {}),
                                                  view.data_key: list(keys)})

    auto = menu.addAction(local('自动匹配', 'Auto-select by type'))
    auto.setCheckable(True)
    auto.setChecked(not selected)
    auto.triggered.connect(lambda: apply([]))
    choices = menu.addMenu(local('图卡指标 · 最多 3 项', 'Card readings · up to 3'))
    for key, label in fields.items():
        action = choices.addAction(local(*label))
        action.setCheckable(True)
        action.setChecked(key in selected)
        action.setEnabled(len(selected) < 3 or key in selected)
        action.triggered.connect(lambda on, k=key: apply(selected + [k] if on else [x for x in selected if x != k]))


def grid_plate(painter, rect, palette):
    painter.save()
    painter.setClipRect(rect)
    painter.fillRect(rect, QColor(palette['night']))
    grid = QColor(palette['haze'])
    grid.setAlpha(22)
    painter.setPen(grid)
    for x in range(rect.x(), rect.right(), 16):
        painter.drawLine(x, rect.top(), x, rect.bottom())
    for y in range(rect.y(), rect.bottom(), 16):
        painter.drawLine(rect.left(), y, rect.right(), y)
    painter.setPen(QColor(palette['orange']))
    for point, sign in ((rect.topLeft(), 1), (rect.bottomRight(), -1)):
        painter.drawLine(point.x(), point.y(), point.x() + sign * 8, point.y())
        painter.drawLine(point.x(), point.y(), point.x(), point.y() + sign * 8)
    painter.restore()


class RecordCardsDelegate(QStyledItemDelegate):
    def __init__(self, explorer):
        super().__init__(explorer.item_list)
        self.explorer = explorer

    def compact(self):
        return self.explorer.catalog_mode() == 'compact'

    def sizeHint(self, option, index):
        h = option.fontMetrics.height()
        width = max(1, self.explorer.item_list.viewport().width() - 1)
        dense = current_appearance().density == 'compact'
        if self.explorer.catalog_mode() == self.explorer._row_mode:
            return QSize(width, h + (11 if dense else 16))
        if self.compact():
            return QSize(width, h * 4 + (12 if dense else 22))
        columns = 1 if self.explorer._index_browser is not None else max(1, width // max(246 if dense else 272, h * 14))
        return QSize(width // columns, h * 4 + (105 if dense else 135))

    def draw_card(self, painter, option, index, name, heading, metrics):
        selected = bool(option.state & QStyle.State_Selected)
        hover = bool(option.state & QStyle.State_MouseOver)
        palette = orbit_colors()
        painter.save()
        rect = option.rect.adjusted(3, 3, -3, -3)
        painter.setClipRect(rect)
        painter.setBrush(QColor(palette['selected' if selected else 'hover' if hover else 'sheet']))
        painter.setPen(QPen(QColor(palette['key' if selected or hover else 'line'])))
        painter.drawRoundedRect(rect.adjusted(0, 0, -1, -1), 4, 4)
        if selected:
            painter.fillRect(rect.left(), rect.top()+2, 4, rect.height()-4, QColor(palette['orange']))
        box = rect.adjusted(10, 4, -9, -4)
        h = option.fontMetrics.height()
        compact = self.compact()
        small = QFont(option.font)
        small.setPixelSize(max(11, int(h * .67)))
        title = QFont(option.font)
        title.setBold(True)
        mono = QFont()
        mono.setFamilies(['Cascadia Mono', 'Consolas'])
        mono.setStyleHint(QFont.Monospace)
        mono.setPixelSize(max(12, int(h * .8)))
        mono.setBold(True)

        def text(area, value, font, role='ink', align=Qt.AlignLeft):
            if area.width() <= 1:
                return
            painter.setFont(font)
            painter.setPen(QColor(palette[role]))
            painter.drawText(area, align | Qt.AlignVCenter,
                             painter.fontMetrics().elidedText(value, Qt.ElideRight, area.width()))

        icon = index.data(Qt.DecorationRole)
        has_icon = icon is not None and not icon.isNull()
        top = QRect(box.left(), box.top(), box.width(), h)
        if compact:
            image = QRect(box.x(), box.y(), min(box.width() // 4, 110), h * 2 + 1)
            if has_icon and box.width() >= 232:
                top.setLeft(image.right() + 8)
            else:
                image = QRect()
            title_y = box.top() + h
        else:
            image = QRect(box.x(), box.top()+h+3, box.width(), box.height()-4*h-10)
            title_y = image.bottom()+4
        if image.isValid():
            grid_plate(painter, image, palette)
            if has_icon:
                icon.paint(painter, image.adjusted(4, 3, -4, -3), Qt.AlignCenter)
            else:
                text(image, f"ID / {index.data(Qt.UserRole)}", mono, 'haze', Qt.AlignCenter)
        right = ('✓ ' if selected and self.explorer._selection_status.isHidden() else '') + heading[1]
        painter.setFont(small)
        space = painter.fontMetrics().horizontalAdvance(right) + 6
        text(top.adjusted(0, 0, -space, 0), heading[0], small, 'soft')
        text(top, right, small, 'key', Qt.AlignRight)
        text(QRect(top.x(), title_y, top.width(), h+1), name, title, 'key' if selected else 'ink')
        width = box.width() // max(1, len(metrics))
        for i, (label, value) in enumerate(metrics):
            area = QRect(box.x()+width*i, box.bottom()-2*h+1, width-3, h)
            text(area, label, small, 'soft')
            text(area.translated(0, h), value, mono)
        painter.restore()


class OrdnanceCardsDelegate(RecordCardsDelegate):
    def _summary(self, item, index):
        view = self.explorer
        uid = item['Id']
        category = view.get_item_category(item)
        extra = ''
        if view.data_key == 'Weapons':
            linked = {r.get('AmmunitionId') for r in view.dm.get_weapon_ammunitions(uid)}
            values = weapon_values(item, len(linked.intersection(view.dm.id_maps['Ammunitions'])))
            order = 'aim reload mag types'
            mode = view.sort_combo.currentIndex()
            need_dps = mode >= 2 or any(k in view._card_fields for k in ('burst', 'sustained'))
            if need_dps:
                burst, sustained = view._cached_filter_dps(item)
                values.update(burst='—' if burst is None else f'{burst:.1f}',
                              sustained='—' if sustained is None else f'{sustained:.1f}')
                if mode >= 2:
                    order = ('burst' if mode in (2, 3) else 'sustained') + ' reload types'
                extra = target_text(view.dm)
            elif item.get('Type') in (111, 112, 113, 114, 115, 116, 140):
                order = 'shots mag reload aim'
            elif item.get('Type') in (85, 86, 87, 88):
                order = 'aim tracking mag reload'
            row = (values['aim'], values['reload'], display(values['mag']))
        else:
            values, order = ammo_values(item), ammo_keys(item)
            row = tuple(display(values[k]) for k in ('ground', 'low', 'high'))
        metrics = readings(view.data_key, values, order, view._card_fields)
        return name_of(item), (category, f'#{uid}'), metrics, row, extra

    def paint(self, painter, option, index):
        view = self.explorer
        item = view.dm.id_maps[view.data_key].get(index.data(Qt.UserRole))
        if item is None:
            return
        name, heading, metrics, row, _ = self._summary(item, index)
        if view.catalog_mode() == view._row_mode:
            from .unit.browser import paint_table_row
            paint_table_row(painter, option, index, (name, heading[0], *row))
        else:
            self.draw_card(painter, option, index, name, heading, metrics)

    def helpEvent(self, event, view, option, index):
        if not index.isValid():
            return False
        item = self.explorer.dm.id_maps[self.explorer.data_key][index.data(Qt.UserRole)]
        _, heading, metrics, _, extra = self._summary(item, index)
        lines = [index.data(Qt.ToolTipRole), heading[0], '  ·  '.join(f'{k} {v}' for k, v in metrics), extra]
        if extra:
            ammo = self.explorer.dm.get_first_ammo_for_weapon(item['Id'])
            if ammo:
                lines.append(f"{name_of(ammo)}  #{ammo['Id']}")
        QToolTip.showText(event.globalPos(), '\n'.join(filter(None, lines)), view.viewport(), option.rect)
        return True


def set_card_mode(explorer, mode):
    view = explorer.item_list
    visible = view.indexAt(view.viewport().rect().topLeft())
    anchor = view.currentItem()
    if visible.isValid() and (anchor is None or not view.visualItemRect(anchor).intersects(view.viewport().rect())):
        anchor = view.item(visible.row())
    cards = mode == 'cards'
    table = mode == explorer._row_mode
    explorer._browser_icons.clear()
    explorer._browser_icon_rows.clear()
    view.setViewMode(QListView.IconMode if cards else QListView.ListMode)
    view.setMovement(QListView.Static)
    view.setResizeMode(QListView.Adjust)
    view.setWrapping(cards)
    view.setFlow(QListView.LeftToRight if cards else QListView.TopToBottom)
    view.setDragDropMode(QListView.DragOnly)
    view.setSelectionMode(QListView.ExtendedSelection)
    thumb = (48, 24) if table else (110, 50) if explorer._cards_delegate.compact() else (264, 102)
    view.setIconSize(QSize(*thumb))
    view.setItemDelegate(explorer._cards_delegate)
    explorer._table_header.setVisible(table)
    explorer._catalog_scroll = None
    view.doItemsLayout()
    if anchor is not None:
        view.scrollToItem(anchor)
    explorer._queue_browser_icons()
