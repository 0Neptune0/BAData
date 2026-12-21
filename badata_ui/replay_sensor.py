"""Read-only sensor-style view of a game replay frame; never decodes replay data."""

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from math import atan2, cos, isfinite, sin
from html import escape

from PySide6.QtCore import QEvent, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QImage, QLinearGradient, QPaintEngine, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QApplication, QToolTip, QWidget

from badata_ui.replay_unit_icons import paint_category_glyph
from badata.i18n.i18n import tr


@dataclass(frozen=True)
class ReplayContact:
    """A decoded point with a decoder-supplied, nonblank contact meaning."""

    x: float
    y: float
    semantics: str
    net_id: int | None = None
    category: int | None = None  # Verified stock unit CategoryType.
    side: str | None = None  # Confirmed replay affiliation, not visibility.


@dataclass(frozen=True)
class ReplayBounds:
    """Stable replay-space viewport, in the same units as contacts (X right, Y up)."""

    x_min: float
    y_min: float
    x_max: float
    y_max: float

    def _is_valid(self):
        return all(isfinite(value) and value > 0 for value in (
            self.x_max - self.x_min, self.y_max - self.y_min,
        ))


_BACKGROUND = QColor('#050711')
_FIELD = QColor('#252733')
_FRAME = QColor('#3b525b')
_GRID = QColor('#27615f')
_MUTED = QColor('#99a7b4')
_TEXT = QColor('#e4e8eb')
_TIME = QColor('#d2e1e8')
_HUD = QColor(3, 6, 13, 226)
_CONTACT = QColor('#f7d384')
_BUILDING_COLORS = {'snapshot': '#7794aa', 'damage': '#cb8b4c', 'destroy': '#da7772'}


class ReplaySensorWidget(QWidget):
    """Render only verified contacts from the supplied frame, with no interpolation.

    The perspective grid is decorative, not a map or a coordinate scale.
    The caller supplies the decoded meaning of each contact and
    a stable viewport in the decoder's coordinate space; the widget never infers
    either from bytes, time, or the distribution of points.
    """

    # Use object so a Python int preserves the entire NetId.
    unit_picked = Signal(object)
    unit_double_clicked = Signal(object)
    map_position_clicked = Signal(float, float)
    tactical_picked = Signal(float, float)

    def __init__(self, parent=None, *, compact=False):
        super().__init__(parent)
        self.unit_tooltip = None
        self._compact = compact
        self._tactical_pick = False
        self._tactical_lines = ()
        self._tactical_field = QRectF()
        self.setMinimumSize(self.minimumSizeHint())
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self._map = None
        self._buildings = ()
        self._objectives = ()
        self._occupied_buildings = ()
        self._building_details = ()
        self._outline_cache = None
        self._detail_cache = None
        self._backdrop_cache = None
        self._building_hits = ()
        self._building_hit_field = QRectF()
        self._contact_hit_field = QRectF()
        self._contact_hits = ()
        self._pick_press = None
        self._selected_net_id = None
        self._followed_net_id = None
        self._hovered_net_id = None
        self.setMouseTracking(True)
        self._viewport_center = None
        self.set_frame(None)

    def set_objectives(self, objectives):
        if self._objectives != objectives:
            self._objectives = objectives
            self.update()

    def set_buildings(self, buildings, *, occupied=(), details=()):
        legend = self._grid_text()
        buildings = tuple(buildings)
        if buildings != self._buildings:
            self._buildings = buildings
            self._outline_cache = None
        self._occupied_buildings = tuple(occupied)
        details = tuple(details)
        legend_changed = legend != self._grid_text()
        details_changed = details != self._building_details
        if legend_changed and not self._compact:
            self._invalidate_contact_hits()
            self._pick_press = None
        if details_changed:
            self._building_details = details
            self._detail_cache = None
        if details_changed or legend_changed:
            self._invalidate_building_hits()
        self.update()

    def _invalidate_building_hits(self):
        self._building_hits = ()
        self._building_hit_field = QRectF()
        if QToolTip.isVisible() and self.underMouse():
            QToolTip.hideText()

    def _invalidate_contact_hits(self):
        self._contact_hit_field = QRectF()
        self._contact_hits = ()

    def resizeEvent(self, event):
        self.clear_unit_hover()
        self._invalidate_building_hits()
        self._invalidate_contact_hits()
        self._pick_press = None
        super().resizeEvent(event)

    def changeEvent(self, event):
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.LanguageChange):
            # HUD text metrics determine the field used to project hit polygons and markers.
            self._invalidate_building_hits()
            self._invalidate_contact_hits()
        super().changeEvent(event)

    def event(self, event):
        if event.type() in (QEvent.Type.Hide, QEvent.Type.UngrabMouse, QEvent.Type.WindowDeactivate, QEvent.Type.Leave):
            self._pick_press = None
            self.clear_unit_hover()
        if event.type() == QEvent.Type.ToolTip:
            if self._tactical_pick:
                event.ignore()
                return True
            point = QPointF(event.pos())
            net_id = self._unit_at(point)
            if net_id is not None and self.unit_tooltip and (summary := self.unit_tooltip(net_id)):
                QToolTip.showText(event.globalPos(), summary, self, msecShowTime=3000)
                return True
            matches = [(key, candidates) for polygon, key, candidates in self._building_hits
                       if self._building_hit_field.contains(point)
                       and polygon.containsPoint(point, Qt.FillRule.OddEvenFill)]
            if matches:
                heading = tr('原版初始槽位候选（非当前残骸）')
                lines = [f'{key}: {escape(", ".join(candidates))}' for key, candidates in matches]
                QToolTip.showText(event.globalPos(), '<b>' + heading + '</b><br>' + '<br>'.join(lines), self)
            else:
                QToolTip.hideText()
                event.ignore()
            return True
        return super().event(event)

    def _unit_at(self, point):
        if not self._contact_hit_field.contains(point):
            return None
        # Use the marker's center, never its label or an unpainted position.
        best_id, best_distance, tied = None, 7 ** 2, False
        for center, net_id in self._contact_hits:
            dx, dy = center.x() - point.x(), center.y() - point.y()
            distance = dx * dx + dy * dy
            if distance < best_distance:
                best_id, best_distance, tied = net_id, distance, False
            elif distance == best_distance and net_id != best_id:
                tied = True
        return best_id if not tied and best_id in self._pickable_ids else None

    def mousePressEvent(self, event):
        self.clear_unit_hover()
        self._pick_press = None
        if (event.button() == Qt.LeftButton and event.buttons() == Qt.LeftButton
                and event.modifiers() == Qt.NoModifier):
            net_id = self._unit_at(event.position())
            if self._tactical_pick or net_id is not None or (self._compact and self._bounds is not None):
                self._pick_press = event.position(), net_id
        event.accept()

    def mouseDoubleClickEvent(self, event):
        self._pick_press = None
        event.accept()
        if self._tactical_pick:
            return
        if (event.button() == Qt.LeftButton and event.buttons() == Qt.LeftButton
                and event.modifiers() == Qt.NoModifier):
            net_id = self._unit_at(event.position())
            if net_id is not None:
                self.unit_double_clicked.emit(net_id)

    def mouseMoveEvent(self, event):
        self._set_unit_hover(self._unit_at(event.position()) if event.buttons() == Qt.NoButton else None)
        if self._pick_press is not None and (
                (event.position() - self._pick_press[0]).manhattanLength() >= QApplication.startDragDistance()):
            self._pick_press = None
        event.accept()

    def mouseReleaseEvent(self, event):
        pressed, self._pick_press = self._pick_press, None
        event.accept()
        if (pressed is not None and event.button() == Qt.LeftButton and event.buttons() == Qt.NoButton
                and event.modifiers() == Qt.NoModifier
                and (event.position() - pressed[0]).manhattanLength() < QApplication.startDragDistance()
                and (self._tactical_pick or self._unit_at(event.position()) == pressed[1])):
            if not self._tactical_pick and pressed[1] is not None:
                self.unit_picked.emit(pressed[1])
            elif self._compact or self._tactical_pick:
                field = self._tactical_field
                project = self._projection(field) if field.contains(event.position()) else None
                if project is not None:
                    area = self._bounds
                    bottom_left = project(area.x_min, area.y_min)
                    top_right = project(area.x_max, area.y_max)
                    point = event.position()
                    if QRectF(bottom_left, top_right).normalized().contains(point):
                        x = area.x_min + (point.x() - bottom_left.x()) / (top_right.x() - bottom_left.x()) * (area.x_max - area.x_min)
                        z = area.y_min + (point.y() - bottom_left.y()) / (top_right.y() - bottom_left.y()) * (area.y_max - area.y_min)
                        signal = self.tactical_picked if self._tactical_pick else self.map_position_clicked
                        signal.emit(x, z)

    def wheelEvent(self, event):
        self.clear_unit_hover()
        self._pick_press = None
        event.accept()

    def _set_unit_hover(self, net_id):
        if getattr(self, '_hovered_net_id', None) != net_id:
            self._hovered_net_id = net_id
            self.update()

    def clear_unit_hover(self):
        self._set_unit_hover(None)

    def set_followed_unit(self, net_id):
        if self._followed_net_id != net_id:
            self._followed_net_id = net_id
            self.update()

    def set_selected_unit(self, net_id):
        if self._selected_net_id != net_id:
            self._selected_net_id = net_id
            self.update()

    def set_viewport_center(self, x: float | None = None, y: float | None = None):
        """Pan to a replay-space center at the overview scale. None restores the overview.

        Compact widgets always keep their overview. The caller owns when to pan.
        """
        if self._compact:
            return
        center = (x, y) if x is not None and y is not None and isfinite(x) and isfinite(y) else None
        if center != self._viewport_center:
            self._viewport_center = center
            self.clear_unit_hover()
            self._invalidate_building_hits()
            self._invalidate_contact_hits()
            self._pick_press = None
            self.update()

    def set_map(self, stock_map):
        self._set_map_layer(None if stock_map is None else (
            stock_map.width, stock_map.depth,
            QImage(stock_map.pixels, stock_map.pixel_width, stock_map.pixel_height,
                   stock_map.pixel_width * 4, QImage.Format.Format_RGBA8888).copy(),
        ))

    def copy_map_from(self, source):
        """Reuse another sensor's registered image without duplicating the pixels."""
        self._set_map_layer(source._map)

    def _set_map_layer(self, layer):
        if not self._compact and (self._map is None) != (layer is None):
            self._invalidate_building_hits()
        self._pick_press = None
        self._invalidate_contact_hits()
        self._map = layer
        self._backdrop_cache = None
        self.update()

    def minimumSizeHint(self):
        return QSize(80, 64) if self._compact else QSize(340, 190)

    def sizeHint(self):
        return QSize(256, 210) if self._compact else QSize(640, 380)

    def set_frame(self, elapsed_ms: int | None, *, contacts: Sequence[ReplayContact] | None = None,
                  bounds: ReplayBounds | None = None):
        """Replace the whole frame. None means unavailable; () means decoded empty.

        Pass only decoder-verified contacts. If the stable viewport is unknown,
        omit bounds: nonempty frames then show a notice instead of placing points.
        """
        self._elapsed_ms = elapsed_ms
        viewport = bounds if bounds is not None and bounds._is_valid() else None
        previous_viewport = getattr(self, '_bounds', None)
        previous_contacts = getattr(self, '_visible_contacts', ())
        previous_input_count = getattr(self, '_input_count', None)
        self._bounds = viewport
        self._input_count = None if contacts is None else len(contacts)
        self._visible_contacts = ()
        if contacts and self._bounds is not None:
            area = self._bounds
            self._visible_contacts = tuple(
                point for point in contacts
                if (point.semantics.strip() and area.x_min <= point.x <= area.x_max
                    and area.y_min <= point.y <= area.y_max)
            )
        counts = Counter(point.net_id for point in contacts if point.net_id is not None) if contacts else {}
        pickable = frozenset(point.net_id for point in self._visible_contacts if counts.get(point.net_id) == 1)
        # A full HUD can move the field when the contact status changes.
        if (viewport != previous_viewport or bool(previous_contacts) != bool(self._visible_contacts)
                or (not self._compact and previous_input_count != self._input_count)):
            self._invalidate_building_hits()
            self._invalidate_contact_hits()
            self._pick_press = None
        if self._visible_contacts != previous_contacts or pickable != getattr(self, '_pickable_ids', None):
            self._invalidate_contact_hits()
        self._pickable_ids = pickable
        if self._hovered_net_id not in pickable or viewport != previous_viewport:
            self.clear_unit_hover()
        name = tr('回放小地图') if self._compact else tr('回放传感器')
        if self.accessibleName() != name:
            self.setAccessibleName(name)
        description = ' · '.join(filter(None, (self._time_text(), self._status_text(), self._grid_text())))
        if self.accessibleDescription() != description:
            self.setAccessibleDescription(description)
        self.update()

    def _time_text(self):
        label = tr('回放时间')
        if self._elapsed_ms is None or self._elapsed_ms < 0:
            return f'{label}  —'
        seconds, ms = divmod(self._elapsed_ms, 1000)
        minutes, seconds = divmod(seconds, 60)
        hours, minutes = divmod(minutes, 60)
        return f'{label}  {hours:02d}:{minutes:02d}:{seconds:02d}.{ms:03d}'

    def _status_text(self):
        if self._input_count is None:
            return tr('接触坐标与语义未解码')
        if not self._input_count:
            return tr('此帧已解码，无接触点')
        if self._bounds is None:
            return tr('缺少可信坐标范围，未绘制接触点')
        count = len(self._visible_contacts)
        if not count:
            return tr('没有可绘制的已解码接触点')
        if count < self._input_count:
            return tr('已绘制 {count}/{total} 个接触点').format(count=count, total=self._input_count)
        return tr('已解码接触点：{count}').format(count=count)

    def _grid_text(self):
        if self._buildings or (self._occupied_buildings and not self._compact):
            legend = tr('原版建筑碰撞盒')
            if self._buildings:
                legend += tr(' · 蓝灰：快照 / 橙：受损消息 / 红：销毁消息')
            if self._occupied_buildings and not self._compact:
                legend += tr(' · 数字：驻留关联，非可见人数')
            return legend if self._compact else legend + tr(' · 网格仅作装饰')
        if self._map is not None:
            legend = tr('原版小地图底图')
            return legend if self._compact else legend + tr(' · 网格仅作装饰')
        return '' if self._compact else tr('背景网格仅作装饰，非战术坐标')

    @staticmethod
    def _paint_grid(painter, field):
        painter.save()
        painter.setClipRect(field)
        gradient = QLinearGradient(field.topLeft(), field.bottomRight())
        gradient.setColorAt(0, _BACKGROUND)
        gradient.setColorAt(0.45, QColor('#101420'))
        gradient.setColorAt(1, _FIELD)
        painter.fillRect(field, gradient)
        painter.setPen(QPen(_GRID, 1))
        painter.setOpacity(0.52)
        for step in range(-9, 19):
            x = field.left() + step * field.width() / 14
            painter.drawLine(QPointF(x, field.bottom()),
                             QPointF(field.center().x() + (x - field.center().x()) * 0.52 + field.width() * 0.23,
                                     field.top()))
        for step in range(1, 12):
            f = (step / 12) ** 1.7
            y = field.top() + field.height() * f
            painter.drawLine(QPointF(field.left(), y),
                             QPointF(field.right(), y - field.height() * (0.11 + 0.05 * f)))
        painter.restore()

    def _projection(self, field):
        area = self._bounds
        if area is None:
            return None
        span_x = area.x_max - area.x_min
        span_y = area.y_max - area.y_min
        inner = field.adjusted(8, 8, -8, -8)
        width = min(inner.width(), inner.height() * (span_x / span_y))
        height = min(inner.height(), inner.width() * (span_y / span_x))
        center_x, center_y = self._viewport_center or (area.x_min + span_x / 2, area.y_min + span_y / 2)
        origin = inner.center()
        scale_x, scale_y = width / span_x, height / span_y
        return lambda x, z: QPointF(origin.x() + (x - center_x) * scale_x,
                                    origin.y() - (z - center_y) * scale_y)

    def _paint_map(self, painter, field, project):
        width, depth, image = self._map
        target = QRectF(project(0, depth), project(width, 0))
        painter.save()
        painter.setClipRect(field)
        painter.setOpacity(0.46)
        painter.drawImage(target, image)
        painter.restore()

    def _paint_field_base(self, painter, field, project):
        if self._compact:
            painter.fillRect(field, _FIELD)
        else:
            self._paint_grid(painter, field)
        painter.setPen(QPen(_FRAME, 1))
        painter.drawRect(field)
        if self._map is not None and project is not None:
            self._paint_map(painter, field, project)

    def _paint_compact_base(self, painter, field, project, projection_key):
        # Cache only a 1:1 raster copy at this DPR. Offscreen/redirected paints
        # that would resample, shift subpixels, or allocate too much draw directly.
        dpr = painter.device().devicePixelRatioF()
        transform = painter.deviceTransform()
        size = self.size()
        pixel_width, pixel_height = size.width() * dpr, size.height() * dpr
        if (self._map is None or project is None
                or pixel_width != round(pixel_width) or pixel_height != round(pixel_height)
                or pixel_width * pixel_height > 2_000_000
                or painter.device().depth() != 32 or painter.paintEngine().type() != QPaintEngine.Type.Raster
                or not transform.isAffine() or transform.m12() != 0 or transform.m21() != 0
                or transform.m11() != dpr or transform.m22() != dpr
                or transform.dx() != round(transform.dx()) or transform.dy() != round(transform.dy())):
            self._backdrop_cache = None
            painter.fillRect(self.rect(), _BACKGROUND)
            self._paint_field_base(painter, field, project)
            return
        key = (projection_key, size, dpr)
        cached = self._backdrop_cache
        if cached is None or cached[0] != key:
            image = QImage(round(pixel_width), round(pixel_height), QImage.Format.Format_RGB32)
            if image.isNull():
                self._backdrop_cache = None
                painter.fillRect(self.rect(), _BACKGROUND)
                self._paint_field_base(painter, field, project)
                return
            image.setDevicePixelRatio(dpr)
            # Bake the translucent map onto its original opaque base, including
            # the frame underneath it. Copy the resulting pixels without rescaling.
            image.fill(_BACKGROUND)
            surface = QPainter(image)
            surface.setRenderHint(QPainter.RenderHint.Antialiasing)
            self._paint_field_base(surface, field, project)
            surface.end()
            self._backdrop_cache = key, image
        painter.drawImage(QPointF(), self._backdrop_cache[1])

    def _projected_buildings(self, project, projection_key):
        if self._outline_cache is None or self._outline_cache[0] != projection_key:
            self._outline_cache = projection_key, tuple(
                (QPolygonF([project(x, z) for x, z in corners]), QPen(QColor(_BUILDING_COLORS[kind]), 1.5))
                for corners, kind in self._buildings)
        if self._detail_cache is None or self._detail_cache[0] != projection_key:
            self._detail_cache = projection_key, tuple(
                (QPolygonF([project(x, z) for x, z in corners]), key, candidates)
                for corners, key, candidates in self._building_details)
        return self._outline_cache[1], self._detail_cache[1]

    def _paint_contacts(self, painter, field, project):
        painter.save()
        painter.setClipRect(field)
        metrics = painter.fontMetrics()
        markers = []
        for point in self._visible_contacts:
            center = project(point.x, point.y)
            if field.contains(center):
                markers.append((center, point))
        if not self._compact:
            for center, point in markers:
                text = metrics.elidedText(' '.join(point.semantics.split()), Qt.ElideRight, int(field.width() / 3))
                width = metrics.horizontalAdvance(text) + 12
                height = metrics.height() + 6
                label = QRectF(min(center.x() + 12, field.right() - width - 2),
                               max(field.top() + 2, center.y() - height - 8), width, height)
                painter.setPen(QPen(QColor('#ae9150'), 1))
                painter.setBrush(_HUD)
                painter.drawRect(label)
                painter.setPen(_TEXT)
                painter.drawText(label.adjusted(6, 0, -6, 0), Qt.AlignLeft | Qt.AlignVCenter, text)
        for center, point in markers:
            selected = point.net_id in self._pickable_ids and point.net_id == self._selected_net_id
            x, y = center.x(), center.y()
            team_color = {'blue': '#9deeff', 'red': '#ffaba3'}.get(point.side)
            if not paint_category_glyph(painter, center, point.category, compact=self._compact, selected=selected):
                radius = 6 if selected else 3 if self._compact else 5
                painter.setPen(QPen(QColor('#fff2bc' if selected else '#ae9150'), 2 if selected else 1))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawRect(QRectF(x - radius, y - radius, 2 * radius, 2 * radius))
                painter.fillRect(QRectF(x - 2, y - 2, 4, 4), QColor(team_color) if team_color else _CONTACT)
            if team_color is not None:
                # Blue: one tick; red: two. Unknown side has no tick.
                for dx in ((-2,) if point.side == 'blue' else (-4, 1)):
                    painter.fillRect(QRectF(x + dx, y + 7, 3, 2), QColor(team_color))
            if point.net_id in self._pickable_ids:
                painter.setBrush(Qt.BrushStyle.NoBrush)
                if point.net_id == self._hovered_net_id:
                    painter.setPen(QPen(_TEXT, 1, Qt.PenStyle.DashLine))
                    painter.drawEllipse(center, 9, 9)
                if point.net_id == self._followed_net_id:
                    painter.setPen(QPen(_TEXT, 2))
                    painter.drawPolyline(QPolygonF([QPointF(x - 5, y - 15), QPointF(x, y - 10),
                                                   QPointF(x + 5, y - 15)]))
        painter.restore()
        self._contact_hit_field = field
        # Keep ambiguous markers in the hit test so an overlapping point cannot pick through them.
        self._contact_hits = tuple((center, point.net_id) for center, point in markers)

    def _paint_full_hud(self, painter):
        margin = 12
        metrics = painter.fontMetrics()
        line = metrics.height() + 5
        wrap_center = int(Qt.AlignmentFlag.AlignCenter) | int(Qt.TextFlag.TextWordWrap)
        width = self.width() - 2 * margin
        title = tr('回放传感器')
        time_text = self._time_text()
        stack = metrics.horizontalAdvance(title) + metrics.horizontalAdvance(time_text) + 12 > width
        painter.setPen(_TEXT)
        painter.drawText(QRectF(margin, margin, width, line), Qt.AlignmentFlag.AlignLeft |
                         Qt.AlignmentFlag.AlignVCenter, title)
        painter.setPen(_TIME)
        painter.drawText(QRectF(margin, margin + line * stack, width, line),
                         (Qt.AlignmentFlag.AlignLeft if stack else Qt.AlignmentFlag.AlignRight) |
                         Qt.AlignmentFlag.AlignVCenter, time_text)

        grid_text = self._grid_text()
        grid_height = metrics.boundingRect(0, 0, width, 0, wrap_center, grid_text).height() + 5
        footer = QRectF(margin, self.height() - margin - grid_height, width, grid_height)
        painter.setPen(_MUTED)
        painter.drawText(footer, wrap_center, grid_text)
        status = self._status_text()
        bottom = footer.top()
        if self._visible_contacts:
            status_height = metrics.boundingRect(0, 0, width, 0, wrap_center, status).height() + 5
            bottom -= status_height
            painter.setPen(_TEXT)
            painter.drawText(QRectF(margin, bottom, width, status_height), wrap_center, status)
        top = margin + line * (1 + stack) + 5
        return QRectF(margin, top, width, bottom - top)

    def set_tactics(self, picking, lines):
        self._tactical_pick = picking
        self._tactical_lines = lines
        self._pick_press = None
        if picking:
            self.setCursor(Qt.CrossCursor)
        else:
            self.unsetCursor()
        self.update()

    def _draw_tactics(self, painter, field, project):
        painter.save()
        painter.setClipRect(field)
        for line in self._tactical_lines:
            pts = [project(x, z) for x, _, z in line['points']]
            color = QColor(line['color'])
            painter.setOpacity(.5 if line['grid'] else 1)
            painter.setPen(QPen(color, 1 if self._compact or line['grid'] else 2))
            painter.setBrush(Qt.NoBrush)
            if line['fill']:
                fill = QColor(color)
                fill.setAlpha(48)
                painter.setBrush(fill)
                painter.drawPolygon(QPolygonF(pts))
            elif len(pts) > 1:
                painter.drawPolyline(QPolygonF(pts))
            tip = pts[-1]
            if line['arrow'] and len(pts) > 1:
                delta = tip - pts[-2]
                angle = atan2(delta.y(), delta.x())
                for offset in (-.44, .44):
                    painter.drawLine(tip, tip - QPointF(cos(angle+offset), sin(angle+offset)) * 10)
            if line['label']:
                painter.drawEllipse(tip, 2, 2)
                if not self._compact:
                    painter.drawText(tip + QPointF(4, -4), line['label'])
        painter.restore()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self._compact:
            field = QRectF(self.rect()).adjusted(4, 4, -4, -4)
        else:
            painter.fillRect(self.rect(), _BACKGROUND)
            field = self._paint_full_hud(painter)
        self._building_hit_field = QRectF()
        self._building_hits = ()
        self._invalidate_contact_hits()
        self._tactical_field = QRectF()
        if field.width() <= 16 or field.height() <= 16:
            if self._compact:
                painter.fillRect(self.rect(), _BACKGROUND)
            painter.end()
            return
        project = self._projection(field)
        self._tactical_field = field
        projection_key = field, self._bounds, self._viewport_center
        if self._compact:
            self._paint_compact_base(painter, field, project, projection_key)
        else:
            self._paint_field_base(painter, field, project)
        if project is not None:
            outlines, details = self._projected_buildings(project, projection_key)
            if details:
                self._building_hit_field = field
                self._building_hits = details
            if outlines:
                painter.save()
                painter.setClipRect(field)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                for polygon, pen in outlines:
                    painter.setPen(pen)
                    painter.drawPolygon(polygon)
                painter.restore()
        if project is not None and self._occupied_buildings and not self._compact:
            painter.save()
            metrics = painter.fontMetrics()
            line = metrics.height() + 5
            painter.setClipRect(field)
            painter.setPen(QColor('#a3d7d2'))
            for corners, count in self._occupied_buildings:
                center = project(sum(x for x, _ in corners) / 4, sum(z for _, z in corners) / 4)
                label = str(count)
                width = metrics.horizontalAdvance(label) + 8
                badge = QRectF(center.x() - width / 2, center.y() - line / 2, width, line)
                painter.fillRect(badge, _HUD)
                painter.drawText(badge, Qt.AlignCenter, label)
            painter.restore()
        if project is not None and self._objectives:
            painter.save()
            painter.setClipRect(field)
            metrics = painter.fontMetrics()
            painter.setBrush(Qt.BrushStyle.NoBrush)
            for _x, _y, _z, _name, _owner, ring, _segments, color, _estimate in self._objectives:
                if ring:
                    painter.setPen(QPen(QColor(color), 1))
                    painter.drawPolygon(QPolygonF([project(x, z) for x, z in ring]))
            for x, _y, z, name, owner, _ring, _segments, color, estimate in self._objectives:
                point = project(x, z)
                if not field.contains(point):
                    continue
                if self._compact:
                    label = name.lstrip()[:1].upper()[:1]
                    if label:
                        width = metrics.horizontalAdvance(label) + 6
                        height = metrics.height() + 2
                        badge = QRectF(point.x() - width / 2, point.y() - height / 2, width, height)
                        painter.fillRect(badge, _HUD)
                        painter.setPen(QColor(color))
                        painter.drawText(badge, Qt.AlignCenter, label)
                    continue
                painter.setPen(QColor('#e8cf80'))
                painter.setBrush(QColor('#2b2720'))
                painter.drawEllipse(point, 4, 4)
                label = f'{name} · {owner}'
                if estimate:
                    label += f'  |  {estimate}'
                badge = QRectF(point.x() + 6, point.y() - metrics.height() / 2,
                               metrics.horizontalAdvance(label) + 8, metrics.height() + 2)
                painter.fillRect(badge, _HUD)
                painter.drawText(badge, Qt.AlignCenter, label)
            painter.restore()
        if project is not None and self._tactical_lines:
            self._draw_tactics(painter, field, project)
        if self._visible_contacts:
            self._paint_contacts(painter, field, project)
        elif not self._compact:
            metrics = painter.fontMetrics()
            line = metrics.height() + 5
            status = self._status_text()
            const_width = min(field.width() - 16, metrics.horizontalAdvance(status) + 24)
            hud = QRectF(field.left() + 8, field.top() + 8, const_width, line + 6)
            painter.fillRect(hud, _HUD)
            painter.setPen(_FRAME)
            painter.drawRect(hud)
            painter.setPen(_TEXT)
            painter.drawText(hud.adjusted(10, 0, -10, 0), Qt.AlignLeft | Qt.AlignVCenter,
                             metrics.elidedText(status, Qt.ElideRight, int(hud.width() - 20)))
        painter.end()
