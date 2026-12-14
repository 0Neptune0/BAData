from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QWidget
from badata_ui.theme import is_light_theme


class MissionMark(QWidget):
    """Tactical shield with a split arrow and wing bars."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("MissionMark")
        self.setFixedSize(56, 48)

    def paintEvent(self, event):
        from PySide6.QtGui import QPolygonF

        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        light = is_light_theme()
        ink = QColor('#202529' if light else '#E9E8E3')
        orange = QColor('#B83D12' if light else '#FF6B35')
        painter.setPen(QPen(ink, 1.8))
        painter.setBrush(QColor('#F3F4F1' if light else '#171A1D'))
        painter.drawPolygon(QPolygonF([QPointF(x, y) for x, y in (
            (28, 3), (45, 9), (43, 30), (28, 44), (13, 30), (11, 9))]))
        painter.setPen(Qt.NoPen)
        painter.setBrush(ink)
        for x, y, width in ((2, 15, 7), (5, 21, 5), (8, 27, 3)):
            painter.drawRect(x, y, width, 3)
            painter.drawRect(56 - x - width, y, width, 3)
        painter.setBrush(orange)
        for points in (((28, 9), (39, 25), (31, 21), (31, 23), (25, 26), (25, 21), (17, 25)),
                       ((25, 29), (31, 26), (31, 33), (28, 36), (25, 33))):
            painter.drawPolygon(QPolygonF([QPointF(x, y) for x, y in points]))
