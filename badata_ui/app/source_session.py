"""Own the selection transaction; widgets only render state and publication receipts."""
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal, Slot

from badata_ui.data_source import DataSourceLoader


@dataclass(frozen=True)
class SourceState:
    active: Path | None
    selected: Path | None
    loading: bool
    show_progress: bool
    failure: tuple[Path | None, object] | None


class SourceSession(QObject):
    changed = Signal()
    published = Signal(object, object)  # previous source, selection captured before commit

    def __init__(self, manager, confirm, capture, parent=None):
        super().__init__(parent)
        self.manager = manager
        self.confirm = confirm
        self.capture = capture
        self.loader = DataSourceLoader(manager.build_mod_snapshot, self)
        self.loader.completed.connect(self.finish)
        self.delay = QTimer(self, singleShot=True, interval=200)
        self.delay.timeout.connect(self.changed.emit)
        self._failure = None
        self._revision = 0
        self._closed = False

    @property
    def state(self):
        active = self.manager.mod_dir
        pending = self.loader.pending
        return SourceState(active, self.loader.path if pending else active, pending,
                           pending and not self.delay.isActive(), self._failure)

    def request(self, path):
        if self._closed:
            return
        self._revision += 1
        self._failure = None
        if path == self.manager.mod_dir:
            self.loader.cancel()
            self.delay.stop()
        else:
            if not self.loader.pending:
                self.delay.start()
            self.loader.request(self.manager.base_tables, path)
        self.changed.emit()

    def retry(self):
        if self._failure is not None:
            self.request(self._failure[0])

    @Slot(object, object, object, object)
    def finish(self, path, base, snapshot, error):
        if self._closed:
            return
        if base is not self.manager.base_tables:
            self.request(path)
            return
        self.delay.stop()
        if error is not None:
            self._failure = (path, error)
            self.changed.emit()
            return
        revision = self._revision
        accepted = self.confirm()
        # A modal confirmation runs a nested event loop. Revalidate the selection
        # and base, even though the loader already rejected stale worker results.
        if revision != self._revision:
            return
        if not accepted:
            self.changed.emit()
            return
        if base is not self.manager.base_tables:
            self.request(path)
            return
        previous = self.manager.mod_dir
        selection = self.capture()
        try:
            self.manager.install_mod_snapshot(path, snapshot)
        except (ValueError, TypeError, KeyError, OSError) as exc:
            self._failure = (path, exc)
            self.changed.emit()
            return
        self._failure = None
        self.changed.emit()
        self.published.emit(previous, selection)

    def shutdown(self):
        self._closed = True
        self._revision += 1
        self.delay.stop()
        self.loader.dispose()
