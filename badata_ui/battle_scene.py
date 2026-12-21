"""Event-synchronous schematic of a single simulated engagement."""
from collections import Counter

from PySide6.QtCore import QPointF, QRectF, QSignalBlocker, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import (
    QHBoxLayout, QLabel, QPushButton, QScrollArea, QSlider, QVBoxLayout, QWidget,
)

from badata.battle.battle_morale import level
from badata.battle.battle_simulation import battle_loadout_range
from badata.i18n.i18n import tr
from badata_ui.battle_analysis_view import CQC_EVENTS, EVENTS
from badata_ui.common.static_copy import caption, static_text
from badata_ui.record_artwork import ArtworkIcons
from badata_ui.theme import orbit_colors


def _label():
    label = QLabel()
    label.setTextFormat(Qt.PlainText)
    label.setWordWrap(True)
    label.setAlignment(Qt.AlignTop | Qt.AlignLeft)
    return label


class BattleScene(QWidget):
    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.report = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        controls = QHBoxLayout()
        self.play = QPushButton(tr('播放'), autoDefault=False)
        self.play.setProperty('orbit', 'primary')
        self.play.clicked.connect(owner._toggle_play)
        controls.addWidget(self.play)
        self.previous = static_text(QPushButton(autoDefault=False), ('上一帧', 'Previous'))
        self.previous.clicked.connect(lambda: self._seek(self.seek.value() - 1))
        controls.addWidget(self.previous)
        self.next = static_text(QPushButton(autoDefault=False), ('下一帧', 'Next'))
        self.next.clicked.connect(lambda: self._seek(self.seek.value() + 1))
        controls.addWidget(self.next)
        self.seek = QSlider(Qt.Horizontal)
        self.seek.setAccessibleName(tr('战斗时间线'))
        self.seek.valueChanged.connect(self._seek)
        controls.addStretch()
        self.clock = QLabel()
        self.clock.setProperty('orbit', 'mono')
        controls.addWidget(self.clock)
        scroll = QScrollArea(widgetResizable=True)
        content = QWidget()
        body = QVBoxLayout(content)
        body.setContentsMargins(4, 4, 4, 4)
        self.title = _label()
        self.title.setProperty('orbit', 'heading')
        body.addWidget(self.title)
        self.canvas = _EngagementCanvas(self)
        body.addWidget(self.canvas, 1)
        self.status = [_label(), _label()]
        states = QHBoxLayout()
        for label in self.status:
            label.setProperty('orbit', 'meta')
            states.addWidget(label, 1)
        body.addLayout(states)
        self.events = _label()
        self.events.setProperty('orbit', 'key')
        self.events.setTextInteractionFlags(Qt.TextSelectableByMouse)
        body.addWidget(self.events)
        note = static_text(_label(), (
            '按时间线逐帧显示。弧线表示当帧发射方向，× 表示成功拦截，位置和弧度仅作示意。射程取对应高度最大资料值，不保证能命中。— 表示不适用或缺少记录。',
            'Event frames. Arcs mark launches and × marks interceptions. Positions and paths are schematic. Listed range for the altitude does not guarantee a hit. — means unavailable or not applicable.'))
        note.setProperty('orbit', 'meta')
        body.addWidget(note)
        scroll.setWidget(content)
        layout.addWidget(scroll, 1)
        layout.addWidget(self.seek)
        layout.addLayout(controls)

    def set_report(self, report):
        self.report = report
        self.canvas.load_art(report.artwork_records)
        self.ranges = [None if report.use_cqc else battle_loadout_range(unit, report.units[1 - side])
                       for side, unit in enumerate(report.units)]
        with QSignalBlocker(self.seek):
            self.seek.setRange(0, len(report.result.steps))
        for widget in self.play, self.next, self.seek:
            widget.setEnabled(bool(report.result.steps))
        self.select_step(-1)

    def _seek(self, value):
        self.owner._stop_playback()
        self.owner._select_timeline_step(value - 1)

    def update_play_label(self):
        if self.owner._playing:
            self.play.setText(tr('暂停'))
        elif self.report and self.seek.maximum() and self.seek.value() == self.seek.maximum():
            self.play.setText(caption(('重播', 'Replay')))
        else:
            self.play.setText(tr('播放'))

    def select_step(self, index):
        if self.report is None:
            return
        with QSignalBlocker(self.seek):
            self.seek.setValue(index + 1)
        self.step = self.report.result.steps[index] if index >= 0 else None
        step = self.step
        self.update_play_label()
        self.previous.setEnabled(index >= 0)
        self.next.setEnabled(index + 1 < len(self.report.result.steps))
        self.seek.setAccessibleName(tr('战斗时间线'))
        self.clock.setText(f'{step.time if step else 0:.3f} / {self.report.result.time:.3f} s')
        self.title.setText(caption(('交战事件帧', 'Event frame')) +
                           f'  {index + 1} / {len(self.report.result.steps)}   ·   ' +
                           tr('随机种子：{seed}').format(seed=self.report.seed))
        self.distance = self.report.distance
        if step and self.report.result.contact_distance is not None:
            self.distance = self.report.result.contact_distance
        self.health = step.health if step else [unit.health for unit in self.report.units]
        for i, unit in enumerate(self.report.units):
            lines = [f'{tr(("甲方", "乙方")[i])} · {unit.name}']
            if step and step.hp_loss and step.hp_loss[i] > 0:
                lines.append(f'−{step.hp_loss[i]:.2f} HP')
            if self.report.morale and unit.max_stress > 0:
                stress = step.stress[i] if step else 0
                state = level(stress, unit.max_stress, unit.armor.kind == 'infantry')
                lines[-1] += ' · ' + tr(('镇定', '受压', '恐慌')[state]) + f' {stress/unit.max_stress:.0%}'
            reloads = '—'
            if step and step.reloading is not None:
                reloads = ', '.join(f'{name} ×{n}' for name, n in Counter(step.reloading[i]).items()) or '0'
            lines.append(caption(('装填中', 'Reloading')) + ' · ' + reloads)
            if step and step.stun_seconds and step.stun_seconds[i] > 0:
                lines.append(tr('航空单位眩晕') + f' · {step.stun_seconds[i]:.2f} s')
            self.status[i].setText('\n'.join(lines))
        labels = EVENTS | CQC_EVENTS
        counts = Counter()
        for event in step.events if step else ():
            side = 1 - event.side if event.kind == 'intercept' else event.side
            counts[side, event.kind, event.ammunition] += event.count
        self.events.setText(' · '.join(
            f'{tr(("甲方", "乙方")[side])} {tr(labels[kind])} {ammo} ×{n}'
            for (side, kind, ammo), n in counts.items()) or caption(('交战前状态', 'Initial state')))
        if step:
            flights = [event.flight_time for event in step.events if event.kind == 'launch']
            if flights:
                span = f'{min(flights):.3f}' if min(flights) == max(flights) else f'{min(flights):.3f}–{max(flights):.3f}'
                self.events.setText(self.events.text() + ' · ' + caption(('预计飞行', 'Planned flight')) + f' {span} s')
        self.canvas.update()


class _EngagementCanvas(QWidget):
    def __init__(self, scene):
        super().__init__()
        self.scene = scene
        self.setMinimumSize(285, 206)
        self.artwork = ArtworkIcons(self)
        self.icons = [None, None]

    def load_art(self, records):
        self.artwork.clear()
        self.icons = [None, None]
        for i, record in enumerate(records):
            if record:
                self.artwork.request('unit', record, lambda icon, side=i: self._received(side, icon),
                                     size=(280, 145))

    def _received(self, side, icon):
        self.icons[side] = icon if not icon.isNull() else None
        self.update()

    def paintEvent(self, event):
        scene = self.scene
        if scene.report is None:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        width, height = self.width(), self.height()
        size = painter.fontMetrics().height()
        palette = orbit_colors()
        colors = QColor(palette['key']), QColor(palette['ochre'])
        mid = height * .55
        span = min(width * .31, 280)
        positions = (QPointF(span / 2 + 6, mid), QPointF(width - span / 2 - 6, mid))
        field = QRectF(0, size + 18, width, height - 2 * size - 28)
        painter.fillRect(field, QColor(palette['strip']))
        grid = QColor(palette['soft'])
        grid.setAlpha(36)
        painter.setPen(grid)
        for x in range(0, width, 24):
            painter.drawLine(QPointF(x, field.top()), QPointF(x, field.bottom()))
        for y in range(int(field.top()), int(field.bottom()), 24):
            painter.drawLine(QPointF(0, y), QPointF(width, y))
        painter.setPen(QColor(palette['ink']))
        painter.drawText(QRectF(0, field.top() + 3, width, size + 2), Qt.AlignCenter,
                         'CQB' if scene.report.use_cqc else f'↔  {scene.distance:g} m')
        painter.setPen(QPen(QColor(palette['soft']), 1, Qt.DashLine))
        painter.drawLine(*positions)
        events = scene.step.events if scene.step else ()
        for i, point in enumerate(positions):
            color = colors[i]
            direction = 1 if i == 0 else -1
            painter.setPen(QPen(color, 2, Qt.DashLine))
            painter.setBrush(Qt.NoBrush)
            if any(e.kind == 'launch' and e.side == i for e in events):
                offset = QPointF((span / 2 + 4) * direction, 0)
                endpoint = positions[1 - i] - offset
                path = QPainterPath(point + offset)
                path.quadTo(QPointF(width / 2, mid - direction * field.height() * .54), endpoint)
                painter.drawPath(path)
                painter.setBrush(color)
                painter.setPen(Qt.NoPen)
                painter.drawPolygon(QPolygonF([endpoint, endpoint - QPointF(direction * 7, 4),
                                              endpoint - QPointF(direction * 7, -4)]))
            if any((e.kind == 'intercept' and e.victim == i)
                   or (e.kind == 'projectile_destroyed' and e.side == i) for e in events):
                painter.setPen(QPen(QColor(palette['down']), 3))
                p = point + QPointF(direction * (span / 2 + 11), 0)
                for slope in (-1, 1):
                    d = QPointF(6, slope * 6)
                    painter.drawLine(p - d, p + d)
            painter.save()
            if scene.health[i] <= 0:
                painter.setOpacity(.35)
            if self.icons[i] is not None:
                height_limit = min(145, field.height() * .62)
                area = QRectF(point.x() - span / 2, mid - height_limit / 2, span, height_limit)
                self.icons[i].paint(painter, area.toRect())
            else:
                painter.setPen(QPen(color, 2))
                painter.setBrush(QColor(palette['sheet']))
                painter.drawEllipse(point, 20, 20)
                painter.drawText(QRectF(point.x() - 20, mid - 20, 40, 40), Qt.AlignCenter, 'AB'[i])
            painter.restore()
            painter.setPen(color)
            half = width / 2
            x = i * half + 6
            unit = scene.report.units[i]
            amount = f'{"AB"[i]}  {scene.health[i]:.2f} / {unit.health:g} HP'
            painter.drawText(QRectF(x, 0, half - 12, size + 2), Qt.AlignLeft | Qt.AlignVCenter,
                             painter.fontMetrics().elidedText(amount, Qt.ElideRight, int(half - 12)))
            hp = QRectF(x, size + 5, half - 12, 6)
            painter.fillRect(hp, QColor(palette['line']))
            hp.setWidth(hp.width() * max(0, min(1, scene.health[i] / unit.health)))
            painter.fillRect(hp, color)
            text = f'{scene.ranges[i]:g} m' if scene.ranges[i] is not None else '—'
            painter.drawText(QRectF(i * width / 2, height - size - 3, width / 2, size + 2), Qt.AlignCenter,
                             f'{"AB"[i]} · {tr("射程")} {text}')
