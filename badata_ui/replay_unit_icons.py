"""Small vector glyphs for stock game CategoryType values."""

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPen, QPolygonF


# Cache the silhouettes once; compact maps may draw hundreds per frame.
_SHAPES = {
    0: ((0, -5), (6, 0), (0, 5), (-6, 0)),
    2: ((-3, -4), (3, -4), (6, -1), (6, 1), (3, 4), (-3, 4), (-6, 1), (-6, -1)),
    3: ((0, -6), (6, 4), (-6, 4)),
    4: ((-2, -5), (2, -5), (2, -2), (5, -2), (5, 2), (2, 2),
        (2, 5), (-2, 5), (-2, 2), (-5, 2), (-5, -2), (-2, -2)),
    5: ((-6, -5), (6, -5), (6, -2), (2, -2), (3, 2), (0, 6), (-3, 2), (-2, -2), (-6, -2)),
    6: ((0, -6), (2, -2), (6, 1), (6, 3), (2, 2), (2, 5), (-2, 5), (-2, 2), (-6, 3), (-6, 1), (-2, -2)),
}
_POLYGONS = {key: QPolygonF([QPointF(x, y) for x, y in points]) for key, points in _SHAPES.items()}
_BACKGROUND = QColor('#111820')
_GLYPH = QColor('#EDF3F5')
_SELECTED = QColor('#FF8848')


def paint_category_glyph(painter, center, category, *, compact, selected):
    if type(category) is not int or (category != 1 and category not in _POLYGONS):
        return False
    painter.save()
    try:
        painter.setRenderHint(painter.RenderHint.Antialiasing)
        painter.translate(center)
        if not compact:
            painter.scale(1.25, 1.25)
        outline = QPen(_BACKGROUND, 1.5)
        outline.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(outline)
        painter.setBrush(_GLYPH)
        if category == 1:
            painter.drawEllipse(QRectF(-5, -5, 10, 10))
            painter.drawLine(-2, -2, 2, 2)
            painter.drawLine(-2, 2, 2, -2)
        else:
            painter.drawPolygon(_POLYGONS[category])
            if category == 0:
                painter.setBrush(_BACKGROUND)
                painter.drawEllipse(QRectF(-1, -1, 2, 2))
            elif category == 2:
                painter.drawLine(-3, 0, 3, 0)
            elif category == 3:
                painter.drawLine(-1, 1, 1, 1)
        if selected:
            for color, width in ((_BACKGROUND, 3.0), (_SELECTED, 1.5)):
                painter.setPen(QPen(color, width))
                for x in (-7, 7):
                    for y in (-7, 7):
                        painter.drawLine(x, y, x, 4 if y > 0 else -4)
                        painter.drawLine(x, y, 4 if x > 0 else -4, y)
    finally:
        painter.restore()
    return True
