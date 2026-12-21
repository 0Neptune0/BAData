from PySide6.QtCore import QRect, QSize, Qt
from PySide6.QtGui import QColor, QPalette, QPen
from PySide6.QtWidgets import QApplication, QHeaderView, QStyle, QStyleOptionHeader, QStyledItemDelegate
from badata.i18n.i18n import tr
from badata_ui.comparison.artwork import _COMPARE_THUMBNAIL_SIZE
from badata_ui.theme import chart_label, chart_orange, chart_series_colors, chart_text, is_light_theme


_COMPARE_STATES = {
    "different": ("#FFD879", "#634414"),
    "missing": ("#BAC1CB", "#485463"),
}


class CompareTableHeader(QHeaderView):
    def paintSection(self, painter, rect, index):
        if index <= 0 or not rect.isValid():
            super().paintSection(painter, rect, index)
            return
        option = QStyleOptionHeader()
        self.initStyleOptionForIndex(option, index)
        option.rect = rect
        self.style().drawControl(QStyle.CE_HeaderSection, option, painter, self)
        colors = chart_series_colors()
        ink = colors[(index - 1) % len(colors)]
        painter.fillRect(rect.x() + 4, rect.bottom() - 2, rect.width() - 8, 2, ink)
        if index == self.property('locatedColumn'):
            painter.setPen(QPen(chart_orange(), 2))
            painter.drawRect(rect.adjusted(1, 1, -2, -2))
        painter.save()
        text_rect = rect.adjusted(6, 2, -6, -3)
        painter.setClipRect(text_rect, Qt.IntersectClip)
        painter.setPen(chart_text())
        font = self.font()
        font.setBold(True)
        painter.setFont(font)
        title = str(self.model().headerData(index, self.orientation()) or "")
        metrics = painter.fontMetrics()
        if self.model().headerData(index, self.orientation(), Qt.UserRole) == 'baseline':
            badge = tr('基准')
            width = metrics.horizontalAdvance(badge) + 10
            badge_rect = text_rect.adjusted(0, 1, width - text_rect.width(), -1)
            painter.fillRect(badge_rect, self.palette().highlight())
            painter.setPen(self.palette().highlightedText().color())
            painter.drawText(badge_rect, Qt.AlignCenter, badge)
            painter.setPen(chart_text())
            text_rect.setLeft(text_rect.left() + width + 4)
            title = title.removeprefix(f'{badge} · ')
        suffix = "  ▾"
        available = text_rect.width() - metrics.horizontalAdvance(suffix)
        icon_width = min(_COMPARE_THUMBNAIL_SIZE[0], 2 * text_rect.height())
        icon_gap = 4
        show_icon = (not option.icon.isNull() and icon_width > 0
                     and available > icon_width + icon_gap + metrics.horizontalAdvance("…"))
        reserve = icon_width + icon_gap if show_icon else 0
        title = metrics.elidedText(title.removesuffix(suffix), Qt.ElideRight, max(0, available - reserve)) + suffix
        if show_icon:
            left = text_rect.left() + max(0, (text_rect.width() - reserve - metrics.horizontalAdvance(title)) // 2)
            icon_rect = QRect(left, text_rect.top(), icon_width, text_rect.height())
            option.icon.paint(painter, icon_rect, Qt.AlignCenter)
            text_rect.setLeft(left + reserve)
        painter.drawText(text_rect, Qt.AlignVCenter | (Qt.AlignLeft if show_icon else Qt.AlignHCenter), title)
        painter.restore()


class CompareCellDelegate(QStyledItemDelegate):
    def initStyleOption(self, option, index):
        super().initStyleOption(option, index)
        pinned = index.data(Qt.UserRole + 4)
        if pinned is not None:
            option.text += '\n' + pinned
        state = index.data(Qt.UserRole)
        if state in _COMPARE_STATES and not option.state & QStyle.State_Selected:
            option.palette.setColor(QPalette.ColorRole.Text, QColor(_COMPARE_STATES[state][is_light_theme()]))

    def sizeHint(self, option, index):
        delta = index.data(Qt.UserRole + 3)
        if delta is None:
            return super().sizeHint(option, index)
        reading = type(option)(option)
        self.initStyleOption(reading, index)
        reading.text = f'{index.data(Qt.UserRole + 1)}\nΔ {delta}'
        style = reading.widget.style() if reading.widget else QApplication.style()
        return style.sizeFromContents(QStyle.CT_ItemViewItem, reading, QSize(), reading.widget)

    def paint(self, painter, option, index):
        delta = index.data(Qt.UserRole + 3)
        if delta is None:
            return super().paint(painter, option, index)
        reading = type(option)(option)
        self.initStyleOption(reading, index)
        reading.text = ''
        style = reading.widget.style() if reading.widget else QApplication.style()
        style.drawControl(QStyle.CE_ItemViewItem, reading, painter, reading.widget)
        rect = option.rect.adjusted(6, 1, -6, -1)
        height = reading.fontMetrics.lineSpacing()
        rect.setTop(rect.center().y() - height)
        rect.setHeight(height)
        painter.save()
        painter.setClipRect(option.rect, Qt.IntersectClip)
        selected = reading.state & QStyle.State_Selected
        painter.setFont(reading.font)
        painter.setPen(reading.palette.highlightedText().color() if selected else reading.palette.text().color())
        painter.drawText(rect, Qt.AlignRight | Qt.AlignVCenter,
                         painter.fontMetrics().elidedText(index.data(Qt.UserRole + 1), Qt.ElideLeft, rect.width()))
        rect.translate(0, height)
        font = reading.font
        font.setBold(False)
        painter.setFont(font)
        ink = chart_orange() if delta != '0' else chart_label()
        painter.setPen(reading.palette.highlightedText().color() if selected else ink)
        painter.drawText(rect, Qt.AlignRight | Qt.AlignVCenter,
                         painter.fontMetrics().elidedText(f'Δ {delta}', Qt.ElideLeft, rect.width()))
        painter.restore()
