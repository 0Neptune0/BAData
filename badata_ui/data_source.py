"""Asynchronous, latest-wins preparation of the selected data source."""
from PySide6.QtCore import QObject, QThreadPool, Signal, Slot

from badata_ui.common.tasks import BackgroundTask, TaskSlot


class _Completion(QObject):
    result = Signal(object, object, object)


class _PrepareSource(BackgroundTask):
    def __init__(self, build, request):
        super().__init__(_Completion())
        self.build = build
        self.request = request
        self.completion = self.events

    def run(self):
        _, base_tables, path = self.request
        snapshot = error = None
        try:
            if not self.cancel.is_set():
                snapshot = self.build(base_tables, path)
        except Exception as exc:
            error = str(exc) or type(exc).__name__
        # The builder cannot be interrupted. Always release the serial lane, but
        # don't enqueue a large obsolete snapshot once cancellation is known.
        self.completion.result.emit(self.request, None if self.cancel.is_set() else snapshot, error)


class DataSourceLoader(QObject):
    """Run at most one build and keep only the most recently queued selection."""
    completed = Signal(object, object, object, object)  # path, base tables, snapshot, error

    def __init__(self, build, parent):
        super().__init__(parent)
        self._build = build
        self._tasks = TaskSlot(self)
        self._generation = 0
        self._queued = None
        self.pending = False
        self.path = None

    @property
    def _busy(self):
        return self._tasks.current is not None

    def request(self, base_tables, path):
        if self._tasks.closed:
            return
        self._generation += 1
        self._tasks.cancel(drain=True)
        self._queued = (self._generation, base_tables, path)
        self.path = path
        self.pending = True
        self._start()

    def cancel(self):
        self._generation += 1
        self._tasks.cancel(drain=True)
        self._queued = None
        self.pending = False
        self.path = None

    def dispose(self):
        self.cancel()
        self._tasks.dispose()

    def _start(self):
        if self._busy or self._queued is None or self._tasks.closed:
            return
        task = _PrepareSource(self._build, self._queued)
        self._queued = None
        try:
            self._tasks.submit(task, QThreadPool.globalInstance(), [(task.completion.result, self._prepared)])
        except RuntimeError as exc:
            self._prepared(task.request, None, str(exc) or type(exc).__name__)

    @Slot(object, object, object)
    def _prepared(self, request, snapshot, error):
        if self._tasks.closed:
            return
        if self._busy and self._tasks.finish(self.sender()) is None:
            return
        generation, base_tables, path = request
        if generation == self._generation and self.pending:
            self.pending = False
            self.path = None
            self.completed.emit(path, base_tables, snapshot, error)
        self._start()
