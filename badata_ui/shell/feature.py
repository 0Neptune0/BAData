"""Live unit overview over a scalable orbital landscape."""
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QSizePolicy, QVBoxLayout, QWidget

from badata.i18n.i18n import get_language
from badata_ui.catalog.presentation import get_unit_type_name
from badata_ui.catalog.unit.profiles import display, profile
from badata_ui.record_artwork import ArtworkIcons
from badata_ui.theme import current_appearance, orbit_colors
from .header import symbol


def _t(zh, en):
    return en if get_language() == 'en' else zh


_RIDGES = (
    ('#55747d', ((0, 128), (205, 163), (300, 98), (318, 114), (353, 92), (403, 136), (442, 124),
                 (468, 137), (517, 104), (551, 125), (593, 113), (650, 143), (717, 89), (730, 100),
                 (757, 79), (781, 108), (810, 96), (810, 245), (0, 245))),
    ('#819897', ((548, 170), (717, 89), (690, 118), (727, 102), (709, 128), (757, 79),
                 (736, 119), (784, 107), (799, 118), (810, 116), (810, 234), (610, 234))),
    ('#304957', ((0, 100), (209, 121), (317, 154), (382, 125), (461, 169), (529, 122),
                 (607, 165), (708, 122), (733, 135), (810, 95), (810, 245), (0, 245))),
    ('#203741', ((0, 159), (310, 192), (410, 164), (449, 172), (621, 155),
                 (681, 165), (810, 136), (810, 245), (0, 245))),
    ('#142832', ((200, 212), (443, 196), (636, 202), (810, 188), (810, 245), (200, 245))),
)


def _landscape(p, w, h):
    sky = QLinearGradient(0, 0, w, 0)
    for position, color in ((0, '#12242f'), (.35, '#162d39'), (1, '#254352')):
        sky.setColorAt(position, QColor(color))
    p.fillRect(0, 0, w, h, sky)
    p.save()
    p.translate(w * .724, h * .54)
    r = min(h / 245, w / 623)
    p.scale(r, r)
    sun = QLinearGradient(0, -104, 0, 104)
    sun.setColorAt(0, QColor('#ff9954'))
    sun.setColorAt(.76, QColor('#eb502a'))
    disc = QPainterPath()
    disc.addEllipse(QPointF(0, 0), 104, 104)
    p.fillPath(disc, sun)
    p.save()
    p.setClipPath(disc, Qt.IntersectClip)
    for i in range(15):
        p.setPen(QPen(QColor('#122534'), .4 + i * .35))
        p.drawLine(-107, -53 + 9 * i, 107, -53 + 9 * i)
    p.restore()
    p.setPen(QPen(QColor(160, 191, 199, 110), 1, Qt.DotLine))
    p.drawEllipse(-118, -118, 236, 236)
    p.setPen(QPen(QColor(160, 191, 199, 68), .85))
    p.drawEllipse(-128, -128, 256, 256)
    p.restore()
    p.save()
    p.scale(w / 810, h / 245)
    path = QPainterPath(QPointF(310, 208))
    path.quadTo(550, -36, 810, 32)
    p.setPen(QPen(QColor(160, 191, 199, 126), .8))
    p.drawPath(path)
    p.drawLine(409, 225, 791, 15)
    for x, y in ((726, 82), (415, 51), (447, 74)):
        p.drawLine(x-6, y, x+6, y)
        p.drawLine(x, y-6, x, y+6)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor('#e0e6de'))
    for i in range(42):
        radius = 1.15 if i % 3 == 1 else .6
        p.drawEllipse(QPointF(310 + i * 269 % 496, 6 + i * i * 27 % 107), radius, radius)
    for color, points in _RIDGES:
        p.setBrush(QColor(color))
        p.drawPolygon(QPolygonF([QPointF(x, y) for x, y in points]))
    p.restore()
    p.setPen(QPen(QColor(215, 241, 243, 40), .7))
    for x in range(0, w, 32):
        p.drawLine(x, 0, x, h)
    for y in range(0, h, 32):
        p.drawLine(0, y, w, y)
    fog = QLinearGradient(0, 0, w, 0)
    fog.setColorAt(0, QColor('#11222d'))
    fog.setColorAt(.29, QColor(17, 34, 45, 235))
    fog.setColorAt(.62, QColor(17, 34, 45, 0))
    p.fillRect(0, 0, w, h, fog)
    p.setPen(QColor(184, 201, 198, 152))
    for x, dx in ((16, 14), (w - 16, -14)):
        for y, dy in ((14, 14), (h - 14, -14)):
            p.drawLine(x, y, x+dx, y)
            p.drawLine(x, y, x, y+dy)


class Feature(QWidget):
    def __init__(self, host):
        super().__init__()
        self.host, self.uid = host, None
        self.setProperty('orbit', 'hero')
        self.icons = ArtworkIcons(self)
        self.vehicle = None
        self.body = QHBoxLayout(self)
        self.body.setContentsMargins(29, 22, 25, 23)
        left = QVBoxLayout()
        self.body.addLayout(left, 4)
        self.body.addStretch(5)
        eyebrow = QHBoxLayout()
        self.slashes = QLabel()
        eyebrow.addWidget(self.slashes)
        self.tag = QLabel()
        self.tag.setProperty('orbit', 'mono')
        eyebrow.addWidget(self.tag, 1)
        left.addLayout(eyebrow)
        self.name = QLabel()
        self.name.setProperty('orbit', 'heroTitle')
        self.info = QLabel()
        self.info.setProperty('orbit', 'heroMeta')
        self.readings = QLabel()
        for label in (self.name, self.info, self.readings):
            label.setTextFormat(Qt.PlainText)
            label.setWordWrap(True)
            label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            left.addWidget(label)
        actions = QHBoxLayout()
        left.addLayout(actions)
        self.open = QPushButton()
        self.open.setProperty('orbit', 'primary')
        self.open.clicked.connect(self._open)
        self.compare = QPushButton()
        self.compare.clicked.connect(lambda: host.open_comparison(self.uid))
        actions.addWidget(self.open)
        actions.addWidget(self.compare)
        actions.addStretch()
        self.apply_style()

    def _open(self):
        if self.uid is None:
            self.host.open_settings()
        else:
            self.host.open_loadout(self.uid)

    def apply_style(self):
        self.slashes.setPixmap(symbol('slashes', orbit_colors()['orange']).pixmap(29, 29))
        self.setMinimumHeight(225 if current_appearance().density == 'compact' else 253)
        self.update()

    def refresh(self, recent):
        self.icons.clear()
        self.vehicle = None
        dm = self.host.dm
        units = dm.id_maps.get('Units', {})
        record = next((units[uid] for uid in recent if uid in units), None)
        resume = record is not None
        if not record:
            record = next((r for r in units.values() if r.get('Role') == 11 and r.get('DisplayInArmory')
                           and (r.get('ThumbnailFileName') or r.get('PortraitFileName'))), None)
        if not record:
            record = next((r for r in units.values() if r.get('DisplayInArmory')), next(iter(units.values()), None))
        self.uid = record.get('Id') if record else None
        self.update()
        self.compare.setVisible(self.uid is not None)
        if self.uid is None:
            self.tag.setText('BA DATA   /   00')
            self.name.setText(_t('暂无单位数据', 'No unit data'))
            self.info.setText(_t('选择数据源或在设置中提取本机游戏资源。', 'Choose a source or extract local game resources in Settings.'))
            self.readings.clear()
            self.open.setText(_t('打开设置', 'Open settings'))
            return
        self.tag.setText((_t('继续工作', 'RESUME') if resume else _t('单位', 'UNITS')) +
                         f'    /    UNIT {self.uid:03d}')
        self.open.setText(_t('继续配装', 'Resume loadout') if resume else _t('查看配装', 'View loadout'))
        self.compare.setText(_t('查看对比', 'Compare'))
        options = dm.get_unit_option_state(self.uid)
        defaults = dm.get_default_unit_options(self.uid)
        if options is None:
            options = defaults
        unit = dm.get_effective_unit(self.uid, options)
        self.name.setText(str(unit.get('HUDName') or unit.get('Name') or f'#{self.uid}'))
        mode = _t('默认配装', 'Default loadout') if options == defaults else _t('当前配装', 'Current loadout')
        self.info.setText('   /   '.join((str(dm.get_name('Countries', unit.get('CountryId'))),
                                          get_unit_type_name(unit), mode)))
        stats = profile(dm, self.uid, options)
        self.readings.setText('    '.join((display(stats['cost']) + _t(' 点', ' pts'),
                                          display(stats['ke']) + _t(' 正面抗穿', ' front KE'),
                                          display(stats['range']) + _t(' m 射程', ' m range'))))
        self.icons.request('unit', unit, self._art_ready, size=(1024, 420))

    def _art_ready(self, icon):
        self.vehicle = None if icon.isNull() else icon.pixmap(1024, 420)
        self.update()

    def paintEvent(self, event):
        w, h = self.width(), self.height()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        clip = QPainterPath()
        clip.addRoundedRect(QRectF(self.rect()), 6, 6)
        p.setClipPath(clip)
        _landscape(p, w, h)
        p.setPen(QColor(209, 223, 224, 40))
        p.drawRoundedRect(QRectF(5, 5, w-10, h-10), 3, 3)
        left, right = max(round(.45 * w), self.compare.geometry().right() + 12), w - 33
        y = h - 42
        if self.vehicle is not None and not self.vehicle.isNull() and right > left:
            p.setRenderHint(QPainter.SmoothPixmapTransform)
            image = self.vehicle
            k = min((right - left) / image.width(), (y - 25) / image.height())
            a, b = image.width() * k, image.height() * k
            target = QRectF((left + right - a) / 2, y - b - 5, a, b)
            p.drawPixmap(target, image, QRectF(image.rect()))
        p.setPen(QColor(222, 235, 232, 150))
        p.drawLine(left, y, right, y)
        for n in range(31):
            x = round(left + (right - left) * n / 30)
            p.drawLine(x, y, x, y + (7 if n % 5 == 0 else 4))
        font = p.font()
        font.setFamily('Consolas')
        font.setPixelSize(11)
        p.setFont(font)
        p.drawText(left, y + 20, '+   X / Z')
        caption = 'BA–01   /   ' + ('UNIT ART' if self.vehicle else 'OVERVIEW')
        p.drawText(self.rect().adjusted(0, y + 4, -33, -15), Qt.AlignRight | Qt.AlignVCenter, caption)
