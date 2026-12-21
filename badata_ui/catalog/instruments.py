"""Scalable equipment readouts using the shell's live Orbit palette."""
from PySide6.QtCore import QPointF, QRect, Qt
from PySide6.QtGui import QColor, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QFrame, QGridLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget

from badata_ui.record_artwork import RecordArtwork
from badata_ui.theme import orbit_colors
from .record_cards import grid_plate
from .unit.profiles import local


class PlateArtwork(RecordArtwork):
    def __init__(self):
        super().__init__((232, 100))
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.setFixedHeight(96)

    def paintEvent(self, event):
        with QPainter(self) as painter:
            grid_plate(painter, self.rect(), orbit_colors())
            image = self.pixmap()
            if image and not image.isNull():
                area = self.rect().adjusted(6, 5, -6, -5)
                size = image.size().scaled(area.size(), Qt.KeepAspectRatio)
                target = QRect(0, 0, size.width(), size.height())
                target.moveCenter(area.center())
                painter.setRenderHint(QPainter.SmoothPixmapTransform)
                painter.drawPixmap(target, image, image.rect())


class ReadoutStrip(QFrame):
    def __init__(self):
        super().__init__()
        self.setProperty('orbit', 'strip')
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(8, 6, 8, 6)
        self.cells = []
        self.columns = 0

    def set_values(self, values):
        while len(self.cells) < len(values):
            box = QWidget(self)
            layout = QVBoxLayout(box)
            layout.setContentsMargins(3, 1, 3, 1)
            layout.setSpacing(1)
            label, value = QLabel(), QLabel()
            for w, role in ((label, 'meta'), (value, 'instrument')):
                w.setProperty('orbit', role)
                w.setTextFormat(Qt.PlainText)
                w.setWordWrap(True)
                w.setTextInteractionFlags(Qt.TextSelectableByMouse)
                layout.addWidget(w)
            self.cells.append((box, label, value))
        for i, (box, label, value) in enumerate(self.cells):
            box.setVisible(i < len(values))
            if i < len(values):
                title, text = values[i]
                label.setText(title)
                value.setText(text)
                value.setAccessibleName(title)
        self.count = len(values)
        self.columns = 0
        self._reflow()
        self.setVisible(bool(values))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._reflow()

    def _reflow(self):
        count = getattr(self, 'count', 0)
        if not count:
            return
        maximum = max(1, (self.width() - 16) // max(100, self.fontMetrics().height() * 6))
        columns = count if maximum >= count else min(maximum, (count + 1) // 2)
        if self.columns == columns:
            return
        self.columns = columns
        while self.grid.count():
            self.grid.takeAt(0)
        for i in range(len(self.cells)):
            self.grid.setColumnStretch(i, int(i < columns))
        for i, (box, _, _) in enumerate(self.cells[:count]):
            self.grid.addWidget(box, i // columns, i % columns)


class ArmorDiagram(QWidget):
    """Front faces up. Show each surface against the same scale for the selected material."""
    def __init__(self):
        super().__init__()
        self.setMinimumHeight(max(200, self.fontMetrics().height() * 12))
        self.values = []
        self.setAccessibleName(local('装甲分布', 'Armor coverage'))

    def show_armor(self, current, base, heat):
        prefix = 'HeatArmor' if heat else 'KinArmor'
        self.values = []
        for key, name in (('Front', local('正面', 'Front')), ('Sides', local('侧面', 'Side')),
                          ('Rear', local('后方', 'Rear')), ('Top', local('顶部', 'Top'))):
            a, b = current.get(prefix + key), base.get(prefix + key)
            delta = f' ({a-b:+g})' if a is not None and b is not None and a != b else ''
            self.values.append((name, a, ('—' if a is None else f'{a:g}') + delta))
        self.setAccessibleDescription(' · '.join(f'{n} {text}' for n, _, text in self.values))
        self.update()

    def paintEvent(self, event):
        if not self.values:
            return
        colors = orbit_colors()
        peak = max(1, *(v or 0 for _, v, _ in self.values))
        w, h = self.width(), self.height()
        cx, cy = w // 2, h // 2
        rw, rh = min(w // 8, h // 5), int(h * .29)
        with QPainter(self) as p:
            p.setRenderHint(QPainter.Antialiasing)
            grid_plate(p, self.rect(), colors)
            p.translate(cx, cy)
            p.setPen(QPen(QColor(colors['night']), 2))
            # Four projected armor surfaces, with a mirrored side plate.
            surfaces = [
                (0, [(-1,-.7),(-.63,-1),(.63,-1),(1,-.7),(.68,-.5),(-.68,-.5)]),
                (1, [(-1,-.7),(-.68,-.5),(-.68,.67),(-1,.91)]),
                (1, [(1,-.7),(.68,-.5),(.68,.67),(1,.91)]),
                (2, [(-1,.91),(-.68,.67),(.68,.67),(1,.91),(.8,1),(-.8,1)]),
                (3, [(-.68,-.5),(.68,-.5),(.68,.67),(-.68,.67)]),
            ]
            for index, points in surfaces:
                fill = QColor(colors['orange'])
                value = self.values[index][1]
                fill.setAlpha(0 if value is None else 42 + round(210 * max(0, value) / peak))
                p.setBrush(fill)
                p.drawPolygon(QPolygonF([QPointF(x*rw, y*rh) for x, y in points]))
            p.setPen(QColor(colors['haze']))
            p.drawLine(0, -rh+4, 0, -rh-7)
            p.drawLine(-rw, 0, -rw-10, 0)
            p.drawLine(0, 0, rw+10, 0)
            p.drawLine(0, rh-2, 0, rh+6)
            side = max(1, cx-rw-12)
            boxes = [QRect(-cx, -cy, w, cy-rh-2), QRect(-cx, -cy, side, h),
                     QRect(-cx, rh+2, w, cy-rh-2), QRect(rw+12, -cy, side, h)]
            for i, (name, _, text) in enumerate(self.values):
                caption = name + (' ' if i in (0, 2) else '\n') + text
                p.drawText(boxes[i], Qt.AlignCenter | Qt.TextWordWrap, caption)


class FiringTimeline(QWidget):
    def __init__(self):
        super().__init__()
        self.setMinimumHeight(73)
        self.timing = None

    def set_cycle(self, timing, aim):
        self.timing, self.aim = timing, aim
        self.update()

    def paintEvent(self, event):
        t = self.timing
        if t is None:
            return
        colors = orbit_colors()
        with QPainter(self) as p:
            grid_plate(p, self.rect(), colors)
            w = self.width() - 24
            span = self.aim + t.sustained
            if span <= 0 or w < 1:
                return
            scale = w / span
            y = self.height() // 2
            for start, end, role in ((0, self.aim, 'soft'), (self.aim, self.aim+t.firing, 'ochre'),
                                     (self.aim+t.firing, span, 'orange')):
                x = round(start*scale)
                p.fillRect(12+x, y-6, round(end*scale)-x, 12, QColor(colors[role]))
            p.setPen(QPen(QColor(colors['haze']), 2))
            # Bound draw calls even for very large autocannon belts.
            for shot in range(0, t.magazine, max(1, t.magazine // max(1, w))):
                gaps = shot // t.shots_per_burst
                elapsed = self.aim + gaps*t.burst_interval + (shot-gaps)*t.shot_interval
                x = 12 + round(elapsed*scale)
                p.drawLine(x, y-12, x, y+12)
            p.drawLine(w+12, y-12, w+12, y+12)
            p.setPen(QColor(colors['haze']))
            p.drawText(QRect(10, 0, w, y-10), Qt.AlignLeft | Qt.AlignVCenter, '0 s')
            p.drawText(QRect(10, y+10, w, y-10), Qt.AlignRight | Qt.AlignVCenter,
                       local('下一轮 ', 'Next ') + f'{span:.3g} s')
