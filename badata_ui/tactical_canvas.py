"""Registered stock map layers and a pan/zoom surface in native X/Z metres."""
from hashlib import sha256
from math import atan2, cos, floor, log10, sin

from PySide6.QtCore import QObject, QPointF, QRectF, Qt, QThreadPool, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPixmap, QPolygonF, QTransform
from PySide6.QtWidgets import QApplication, QGraphicsScene, QGraphicsView

from badata.replay.replay_map import read_stock_map
from badata.replay.replay_terrain import read_stock_terrain
from badata.replay.tactical_objectives import objective_layouts
from .common.tasks import BackgroundTask
from .theme import orbit_colors


# Unity deserialization can retain a full scene until an in-progress read returns.
MAP_POOL = QThreadPool()
MAP_POOL.setMaxThreadCount(1)
OBJECTIVE_INK = '#ffdb74'
SPAWN_INK = ('#65c7ff', '#ff8179')


def _layers(stock, tiles):
    if stock is not None:
        image = QImage(stock.pixels, stock.pixel_width, stock.pixel_height,
                       stock.pixel_width * 4, QImage.Format_RGBA8888).copy()
        if not image.isNull():
            return [((0, 0, stock.width, stock.depth), image)], sha256(stock.pixels).hexdigest(), True
    if not tiles:
        return [], None, False
    import numpy as np
    low = min(min(tile.elevations) for tile in tiles)
    high = max(max(tile.elevations) for tile in tiles)
    layers, digest = [], sha256()
    for tile in tiles:
        x, _, z = tile.origin
        sx, sz = tile.spacing
        side = tile.side
        bounds = (x, z, x + (side - 1) * sx, z + (side - 1) * sz)
        # Average four corner samples per cell so pixel edges match world extents.
        y = np.asarray(tile.elevations).reshape((side, side))[::-1]
        level = ((y[:-1, :-1] + y[:-1, 1:] + y[1:, :-1] + y[1:, 1:]) * .25 - low) / max(1, high - low)
        rgb = np.array([26., 66., 84.]) + level[..., None] * [191., 136., 35.]
        pixels = rgb.astype('uint8').tobytes()
        image = QImage(pixels, side - 1, side - 1, (side - 1) * 3, QImage.Format_RGB888).copy()
        if image.isNull():
            raise ValueError('Could not render terrain')
        digest.update(repr(bounds).encode())
        digest.update(pixels)
        layers.append((bounds, image))
    return layers, digest.hexdigest(), False


def registered_layers(scene, stock, tiles):
    layers, digest, image = _layers(stock, tiles)
    if not layers:
        return [], None
    bounds = [op(rect[i] for rect, _ in layers) for i, op in enumerate((min, min, max, max))]
    return layers, dict(scene=scene, bounds=bounds, image=image, digest=digest)


class _Events(QObject):
    ready = Signal(object, object, object, object, object, str)


class MapJob(BackgroundTask):
    def __init__(self, name, fa_dir):
        super().__init__(_Events())
        self.name = name
        self.fa_dir = fa_dir

    def run(self):
        if self.cancel.is_set():
            return
        errors = []
        stock, tiles, geometry = None, (), None
        layers, registration = [], None
        try:
            try:
                stock = read_stock_map(self.name)
            except Exception as exc:
                errors.append(str(exc))
            if self.cancel.is_set():
                return
            try:
                tiles = read_stock_terrain(self.name)
            except Exception as exc:
                errors.append(str(exc))
            if self.cancel.is_set():
                return
            layers, registration = registered_layers(self.name, stock, tiles)
            if layers:
                from badata.replay.replay_spotting_geometry import build_spotting_geometry
                geometry = build_spotting_geometry(self.name, cancelled=self.cancel.is_set)
        except Exception as exc:
            errors.append(str(exc))
        layouts = ()
        if registration and not self.cancel.is_set():
            try:
                layouts = objective_layouts(self.name, self.fa_dir, self.cancel.is_set)
            except Exception as exc:
                errors.append(str(exc))
        if not self.cancel.is_set():
            self.events.ready.emit(registration, layers, tiles, geometry, layouts, '\n'.join(errors))


class MapCanvas(QGraphicsView):
    picked = Signal(float, float)

    def __init__(self):
        super().__init__()
        self.setScene(QGraphicsScene(self))
        self.setBackgroundBrush(QColor(orbit_colors()['night']))
        self.setDragMode(QGraphicsView.ScrollHandDrag)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)
        self.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        self.setMinimumSize(260, 200)
        self.layers = []
        self.overlay = []
        self.objectives = ()
        self.spawns = ()
        self.selected_index = -1
        self.zoom = 0
        self.press = None

    def set_layers(self, layers):
        self.press = None
        self.scene().clear()
        self.layers, self.overlay = [], []
        self.objectives = ()
        self.spawns = ()
        self.selected_index = -1
        for (x, z, xmax, zmax), image in layers:
            rect = QRectF(x, -zmax, xmax - x, zmax - z)
            item = self.scene().addPixmap(QPixmap.fromImage(image))
            item.setPos(rect.topLeft())
            item.setTransform(QTransform.fromScale(rect.width() / image.width(), rect.height() / image.height()))
            item.setTransformationMode(Qt.SmoothTransformation)
            self.layers.append(rect)
        self.setSceneRect(self.scene().itemsBoundingRect())
        self.fit()

    def fit(self):
        self.zoom = 0
        if self.layers:
            self.fitInView(self.sceneRect(), Qt.KeepAspectRatio)

    def focus_zone(self, zone):
        if self.zoom < 6:
            self.scale(1.22 ** (6 - self.zoom), 1.22 ** (6 - self.zoom))
            self.zoom = 6
        self.centerOn(zone.x, -zone.z)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not self.zoom:
            self.fit()

    def wheelEvent(self, event):
        step = event.angleDelta().y()
        if self.layers and step:
            if step > 0 and self.zoom < 15:
                self.zoom += 1
                self.scale(1.22, 1.22)
            elif step < 0 and self.zoom:
                self.zoom -= 1
                if self.zoom:
                    self.scale(1 / 1.22, 1 / 1.22)
                else:
                    self.fit()
        event.accept()

    def contains(self, x, z):
        return any(layer.contains(QPointF(x, -z)) for layer in self.layers)

    def mousePressEvent(self, event):
        self.press = event.position() if event.button() == Qt.LeftButton else None
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        start, self.press = self.press, None
        if (start is not None and event.button() == Qt.LeftButton and
                (event.position() - start).manhattanLength() < QApplication.startDragDistance()):
            point = self.mapToScene(event.position().toPoint())
            if self.contains(point.x(), -point.y()):
                self.picked.emit(point.x(), -point.y())

    def drawForeground(self, painter, rect):
        if not self.layers:
            return
        painter.save()
        transform = painter.worldTransform()
        painter.resetTransform()
        colors = orbit_colors()
        backing = QColor(colors['night'])
        backing.setAlpha(225)
        if self.objectives or self.spawns:
            self._draw_positions(painter, transform, backing)
        for index, (kind, points, color, label, radius) in enumerate(self.overlay):
            pts = [transform.map(QPointF(x, -z)) for x, z in points]
            tip = pts[-1]
            ink = QColor(color)
            selected = index == self.selected_index
            painter.setPen(QPen(ink, 3 if selected else 2))
            painter.setBrush(Qt.NoBrush)
            if radius:
                size = radius * transform.m11()
                painter.drawEllipse(tip, size, size)
            if kind == 'area':
                fill = QColor(ink)
                fill.setAlpha(50)
                painter.setBrush(fill)
                painter.drawPolygon(QPolygonF(pts))
            elif len(pts) > 1:
                painter.drawPolyline(QPolygonF(pts))
            if kind == 'arrow':
                d = tip - pts[-2]
                angle = atan2(d.y(), d.x())
                for a in (angle + .45, angle - .45):
                    painter.drawLine(tip, tip - QPointF(12 * cos(a), 12 * sin(a)))
            painter.setBrush(ink)
            painter.drawEllipse(tip, 4., 4.)
            if len(pts) > 1:
                painter.drawEllipse(pts[0], 3., 3.)
            if selected:
                painter.setBrush(Qt.NoBrush)
                painter.setPen(QPen(QColor('white'), 2))
                painter.drawEllipse(pts[0], 8., 8.)
            if label:
                metrics = painter.fontMetrics()
                label = metrics.elidedText(label, Qt.ElideRight, min(240, self.viewport().width() - 20))
                width = metrics.horizontalAdvance(label) + 12
                x = tip.x() + 7 if tip.x() + width + 7 < self.viewport().width() else tip.x() - width - 7
                y = tip.y() - metrics.height() - 4 if tip.y() > metrics.height() + 4 else tip.y() + 4
                box = QRectF(x, y, width, metrics.height() + 4)
                painter.fillRect(box, backing)
                painter.setPen(ink)
                painter.drawText(box, Qt.AlignCenter, label)
        self._scale_bar(painter, transform.m11(), backing)
        painter.restore()

    def _draw_positions(self, painter, transform, backing):
        ink = QColor(OBJECTIVE_INK)
        fill = QColor(ink)
        fill.setAlpha(48)
        painter.setBrush(fill)
        painter.setPen(QPen(ink, 1.5))
        for zone in self.objectives:
            painter.drawPolygon(QPolygonF([transform.map(QPointF(x, -z)) for x, z in zone.ring]))
        metrics = painter.fontMetrics()
        markers = [(zone, transform.map(QPointF(zone.x, -zone.z)), False) for zone in self.objectives]
        markers.extend((spawn, transform.map(QPointF(spawn.x, -spawn.z)), True) for spawn in self.spawns)
        boxes = [QRectF(tip.x()-6, tip.y()-6, 12, 12) for _, tip, _ in markers]
        for zone, tip, spawn in markers:
            color = QColor(SPAWN_INK[zone.side]) if spawn else ink
            painter.setBrush(color)
            if spawn:
                painter.setPen(QPen(backing, 2))
                painter.drawPolygon(QPolygonF([tip + QPointF(x, y) for x, y in
                                               ((0, -7), (7, 0), (0, 7), (-7, 0))]))
            else:
                painter.setPen(QPen(color, 1.5))
                painter.drawEllipse(tip, 3., 3.)
            painter.setPen(color)
            labels = (zone.name, zone.short) if not spawn and transform.m11() >= .15 else (zone.short,)
            for label in labels:
                label = metrics.elidedText(label, Qt.ElideRight, 154)
                w, h = metrics.horizontalAdvance(label) + 8, metrics.height() + 2
                choices = (QRectF(tip.x() + dx, tip.y() + dy, w, h)
                           for dx, dy in ((8, -h), (-w-8, -h), (8, 0), (-w-8, 0),
                                          (-w/2, -h-8), (-w/2, 8)))
                box = next((b for b in choices if QRectF(self.viewport().rect()).contains(b)
                            and not any(b.intersects(old) for old in boxes)), None)
                if box is not None:
                    boxes.append(box)
                    painter.fillRect(box, backing)
                    painter.drawText(box, Qt.AlignCenter, label)
                    break

    def _scale_bar(self, painter, pixels_per_metre, backing):
        limit = 122 / pixels_per_metre
        base = 10 ** floor(log10(limit))
        metres = max(n * base for n in (1, 2, 5) if n * base <= limit)
        width = metres * pixels_per_metre
        text = f'{metres:g} m'
        metrics = painter.fontMetrics()
        y = self.viewport().height() - 18
        box = QRectF(10, y - metrics.height() - 10, max(width, metrics.horizontalAdvance(text)) + 16,
                     metrics.height() + 18)
        painter.fillRect(box, backing)
        painter.setPen(QPen(QColor('white'), 2))
        painter.drawText(box.adjusted(8, 2, -8, -10), Qt.AlignLeft | Qt.AlignVCenter, text)
        painter.drawPolyline(QPolygonF([QPointF(18, y - 5), QPointF(18, y),
                                        QPointF(18 + width, y), QPointF(18 + width, y - 5)]))
