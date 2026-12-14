"""Replay library background worker, independent of the player and library widgets."""
import hashlib
from pathlib import Path

from PySide6.QtCore import QObject, Signal

from badata_ui.common.tasks import BackgroundTask

from badata.analytics.store import Store
from badata.i18n.i18n import get_language
from badata.replay.source_identity import stamp


def text(zh, en):
    return en if get_language() == 'en' else zh


class Events(QObject):
    progress = Signal(str)
    completed = Signal(str, str, object, str)
    done = Signal()


class Import(BackgroundTask):
    def __init__(self, paths, force=False, expected=None):
        super().__init__(Events())
        self.paths, self.force, self.expected = paths, force, expected
        self.known = {}
        self.existing = {}

    def files(self):
        for path in map(Path, self.paths):
            if path.is_dir():
                for item in path.rglob('*'):
                    if self.cancel.is_set():
                        return
                    if item.name.lower().endswith(('.replay.zip', '.replay')) and item.is_file():
                        yield item
            else:
                yield path

    def run(self):
        try:
            if self.cancel.is_set():
                return
            from badata.analytics.engine import analyze
            store = Store()
            for path in self.files():
                if self.cancel.is_set():
                    break
                try:
                    before = stamp(path)
                    if self.known.get(path) == before:
                        continue
                    self.events.progress.emit(path.name)
                    sha = hashlib.sha256()
                    with path.open('rb') as stream:
                        while chunk := stream.read(1024 * 1024):
                            if self.cancel.is_set():
                                return
                            sha.update(chunk)
                    digest = sha.hexdigest()
                    if self.expected:
                        if self.expected != digest:
                            raise ValueError(text('文件已更改，请重新导入', 'File changed; import it again'))
                    elif (self.force or digest not in self.existing or
                          (self.existing[digest] != path and not self.existing[digest].is_file())):
                        data = None if self.force else store.load(digest)
                        if not data:
                            data = analyze(str(path), self.cancel.is_set)
                        if self.cancel.is_set():
                            return
                        if stamp(path) != before:
                            raise ValueError(text('分析过程中文件已更改', 'File changed during analysis'))
                        store.save(str(path), digest, data)
                        self.existing[digest] = path
                    if stamp(path) != before:
                        raise ValueError(text('文件已更改', 'File changed'))
                    self.known[path] = before
                    self.events.completed.emit(str(path), digest, before, '')
                except Exception as exc:
                    if not self.cancel.is_set():
                        self.events.completed.emit(str(path), '', None, str(exc) or type(exc).__name__)
        except Exception as exc:
            self.events.completed.emit('', '', None, str(exc) or type(exc).__name__)
        finally:
            self.events.done.emit()
