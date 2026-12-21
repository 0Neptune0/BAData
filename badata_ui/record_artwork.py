"""Load local game artwork off the GUI thread for dossier headers."""
import atexit

from PySide6.QtCore import QObject, QSize, QThreadPool, Qt, Signal, Slot
from badata_ui.common.tasks import BackgroundTask
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QLabel
from shiboken6 import isValid

from badata.catalog.ba_icons import IconResolver
from badata_ui.theme import orbit_colors

# Replay-local bytes, filled by the matched package reader, never by the archive.
REPLAY_ART_FIELD = '_replay_artwork_png'
UNIT_ART_FIELDS = ('ThumbnailFileName', 'PortraitFileName', REPLAY_ART_FIELD)


def unit_artwork_key(record):
    return tuple(value if isinstance(value := record.get(field), tuple if field == REPLAY_ART_FIELD else str)
                 else None for field in UNIT_ART_FIELDS)


_resolver = IconResolver()
_pool = None


def set_artwork_source(game_path, *, mod_dir=None):
    """Publish a fresh lookup cache for the committed data source."""
    global _resolver
    previous, _resolver = _resolver, IconResolver(game_path=game_path, mod_dir=mod_dir)
    if _pool is not None:
        # The same serial worker finishes old lookups before closing their files.
        _pool.start(previous.close)


class _ArtworkSignals(QObject):
    ready = Signal(int, object)


class _Lookup(BackgroundTask):
    def __init__(self, generation, kind, record):
        super().__init__(_ArtworkSignals())
        self.signals = self.events
        self.resolver = _resolver
        self.generation, self.kind, self.record = generation, kind, record
        self.cancelled = self.cancel

    def run(self):
        if not self.cancelled.is_set():
            embedded = self.record.get(REPLAY_ART_FIELD) if self.kind == 'unit' else None
            if isinstance(embedded, tuple) and len(embedded) == 2:
                data = None
                for field, image in zip(UNIT_ART_FIELDS, embedded):
                    data = image or self.resolver.png(self.kind, {field: self.record.get(field)})
                    if data:
                        break
            else:
                data = self.resolver.png(self.kind, self.record)
            if not self.cancelled.is_set() and isValid(self.signals):
                self.signals.ready.emit(self.generation, data)


@atexit.register
def _stop_artwork_worker():
    if _pool is not None:
        _pool.clear()
        _pool.waitForDone()


def _submit(task):
    global _pool
    if _pool is None:
        _pool = QThreadPool()
        _pool.setMaxThreadCount(1)
    _pool.start(task)


def _pixmap(data, size, scale):
    image = QPixmap()
    if data and image.loadFromData(data, 'PNG'):
        limit = QSize(*(round(value * scale) for value in size))
        if image.width() > limit.width() or image.height() > limit.height():
            image = image.scaled(limit, Qt.AspectRatioMode.KeepAspectRatio,
                                 Qt.TransformationMode.SmoothTransformation)
        image.setDevicePixelRatio(scale)
    return image


class ArtworkIcons(QObject):
    """Manage asynchronous icon requests for one view and its current items."""

    def __init__(self, owner):
        super().__init__(owner)
        self._serial = 0
        self._pending = {}
        pending = self._pending
        self.destroyed.connect(lambda *_: ArtworkIcons._cancel(pending))

    @staticmethod
    def _cancel(pending):
        for event, _, _, _ in pending.values():
            event.set()
        pending.clear()

    def clear(self):
        self._cancel(self._pending)

    def request(self, kind, record, callback, *, size=(64, 32)):
        self._serial += 1
        task = _Lookup(self._serial, kind, dict(record))
        self._pending[self._serial] = (task.cancelled, callback, size, self.parent().devicePixelRatioF())
        task.signals.ready.connect(self._ready, Qt.ConnectionType.QueuedConnection)
        _submit(task)

    @Slot(int, object)
    def _ready(self, serial, data):
        if entry := self._pending.pop(serial, None):
            _, callback, size, scale = entry
            pixmap = _pixmap(data, size, scale)
            callback(QIcon() if pixmap.isNull() else QIcon(pixmap))


class RecordArtwork(QLabel):
    def __init__(self, max_size=(116, 64), *, placeholder=None):
        super().__init__()
        self.setObjectName('RecordArtwork')
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.hide()
        self._max_size = max_size
        self._placeholder = placeholder
        self._generation = 0
        self._pending = [None]
        pending = self._pending
        self.destroyed.connect(lambda *_: pending[0].set() if pending[0] is not None else None)

    def paintEvent(self, event):
        image = self.pixmap()
        if not image.isNull():
            bounds = image.deviceIndependentSize().toSize()
            bounds += QSize(2 * self.margin(), 2 * self.margin())
            rect = self.rect()
            rect.setSize(bounds.boundedTo(rect.size()))
            rect.moveCenter(self.rect().center())
            with QPainter(self) as painter:
                painter.setRenderHint(QPainter.Antialiasing)
                painter.setPen(Qt.NoPen)
                painter.setBrush(QColor(orbit_colors()['night']))
                painter.drawRoundedRect(rect, 5, 5)
        super().paintEvent(event)

    def set_record(self, kind, record):
        if self._pending[0] is not None:
            self._pending[0].set()
        self._generation += 1
        self.clear()
        self.setMargin(0)
        self.hide()
        self._pending[0] = None
        if record is None:
            return
        task = _Lookup(self._generation, kind, dict(record))
        self._pending[0] = task.cancelled
        task.signals.ready.connect(self._show_artwork, Qt.ConnectionType.QueuedConnection)
        _submit(task)

    @Slot(int, object)
    def _show_artwork(self, generation, data):
        if generation != self._generation:
            return
        image = _pixmap(data, self._max_size, self.devicePixelRatioF())
        if not image.isNull():
            self.setMargin(3)
            self.setPixmap(image)
            self.show()
        elif self._placeholder:
            self.setText(self._placeholder)
            self.show()
