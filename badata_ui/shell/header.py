"""Vector artwork and scalable controls for the application header."""
from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import QAbstractButton, QHBoxLayout, QLabel, QSizePolicy

from badata_ui.theme import orbit_colors


_PATHS = {
    'home': ((3, 11, 12, 3, 21, 11, 21, 21, 15, 21, 15, 14, 9, 14, 9, 21, 3, 21, 3, 11),),
    'units': tuple((x, y, x+7, y, x+7, y+7, x, y+7, x, y) for x in (3, 14) for y in (3, 14)),
    'weapons': ((3, 19, 7, 15, 10, 17, 13, 14, 7, 8, 4, 10, 8, 14),
                (10, 10, 17, 3, 21, 7, 14, 14), (3, 21, 13, 21)),
    'ammunition': ((9, 20, 9, 8, 12, 2, 15, 8, 15, 20), (8, 20, 16, 20), (9, 10, 15, 10)),
    'compare': ((5, 20, 5, 9), (12, 20, 12, 3), (19, 20, 19, 13)),
    'matrix': ((3, 3, 21, 3, 21, 21, 3, 21, 3, 3), (3, 9, 21, 9), (9, 3, 9, 21),
               (12, 12, 18, 18), (18, 12, 12, 18)),
    'battle': ((12, 2, 12, 6), (12, 18, 12, 22), (2, 12, 6, 12), (18, 12, 22, 12), (10, 12, 14, 12)),
    'deck': ((2, 7, 12, 2, 22, 7, 12, 12, 2, 7), (2, 12, 12, 17, 22, 12), (2, 17, 12, 22, 22, 17)),
    'map': ((3, 6, 9, 3, 15, 6, 21, 3, 21, 18, 15, 21, 9, 18, 3, 21, 3, 6), (9, 3, 9, 18), (15, 6, 15, 21)),
    'replay': ((3, 4, 21, 4, 21, 19, 3, 19, 3, 4), (10, 9, 15, 12, 10, 15, 10, 9), (3, 22, 21, 22)),
    'plots': ((3, 3, 3, 21, 21, 21), (5, 16, 10, 9, 15, 13, 21, 4), (16, 4, 21, 4, 21, 9)),
    'analytics': ((4, 3, 4, 20, 21, 20), (8, 16, 8, 11), (13, 16, 13, 5), (18, 16, 18, 8)),
    'history': ((3, 3, 3, 9, 9, 9), (12, 7, 12, 12, 16, 15)),
    'folder': ((2, 5, 9, 5, 11, 8, 22, 8, 22, 20, 2, 20, 2, 5), (2, 11, 22, 11)),
    'search': ((16, 16, 22, 22),),
    'slashes': tuple((x, 17, x+5, 7) for x in (2, 7, 12, 17)),
}


def symbol(key, color):
    image = QPixmap(48, 48)
    image.fill(Qt.transparent)
    p = QPainter(image)
    p.setRenderHint(QPainter.Antialiasing)
    p.scale(2, 2)
    p.setPen(QPen(QColor(color), 3.3 if key == 'slashes' else 1.85, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    for path in _PATHS[key]:
        p.drawPolyline(QPolygonF([QPointF(x, y) for x, y in zip(path[::2], path[1::2])]))
    if key == 'battle':
        p.drawEllipse(4, 4, 16, 16)
    elif key == 'history':
        p.drawArc(4, 4, 16, 16, 180 * 16, 325 * 16)
    elif key == 'search':
        p.drawEllipse(2, 2, 16, 16)
    p.end()
    image.setDevicePixelRatio(2)
    return QIcon(image)


class Brand(QAbstractButton):
    def __init__(self):
        super().__init__()
        row = QHBoxLayout(self)
        row.setContentsMargins(48, 0, 4, 0)
        self.title = QLabel('BA DATA')
        self.title.setObjectName('MissionTitle')
        self.title.setAttribute(Qt.WA_TransparentForMouseEvents)
        row.addWidget(self.title)

    def sizeHint(self):
        return QSize(self.title.sizeHint().width() + 52, max(39, self.title.sizeHint().height() + 4))

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        factor = min(1, self.height() / 44)
        p.translate(0, (self.height() - 44 * factor) / 2)
        p.scale(factor, factor)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(orbit_colors()['orange']))
        p.drawEllipse(5, 5, 34, 34)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor('#f7f4e6'), 1.7))
        ring = QPainterPath(QPointF(3, 28))
        ring.cubicTo(5, 18, 46, 3, 42, 14)
        ring.cubicTo(34, 24, 10, 34, 3, 28)
        p.drawPath(ring)
        p.setBrush(QColor('#fbf7ea'))
        p.drawPolygon(QPolygonF([QPointF(x, y) for x, y in (
            (13, 34), (21, 9), (25, 7), (29, 24), (24, 28), (22, 19), (18, 32))]))
        p.drawEllipse(32, 11, 2, 2)
        if self.hasFocus() or self.underMouse():
            p.drawLine(2, 42, 42, 42)


class SearchButton(QAbstractButton):
    def __init__(self):
        super().__init__()
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def sizeHint(self):
        return QSize(246, max(35, self.fontMetrics().height() + 16))

    def minimumSizeHint(self):
        return QSize(120, self.sizeHint().height())

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QColor(orbit_colors()['orange'] if self.hasFocus() or self.underMouse() else '#425662'))
        p.setBrush(QColor('#0f202a'))
        p.drawRoundedRect(QRectF(self.rect()).adjusted(.5, .5, -.5, -.5), 4, 4)
        self.icon().paint(p, 11, (self.height() - 17) // 2, 17, 17)
        p.setPen(QColor('#c5d3d8'))
        key = 'Ctrl K'
        w = self.fontMetrics().horizontalAdvance(key) + 14
        box = self.rect().adjusted(self.width() - w - 9, 6, -9, -6)
        p.drawRoundedRect(box, 3, 3)
        p.drawText(box, Qt.AlignCenter, key)
        area = self.rect().adjusted(37, 0, -w - 18, 0)
        p.drawText(area, Qt.AlignLeft | Qt.AlignVCenter, self.fontMetrics().elidedText(self.text(), Qt.ElideRight, area.width()))
