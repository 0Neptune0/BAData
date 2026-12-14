"""Owner-thread task slots for Qt's global pool. No UI references on workers."""
from threading import Event

from PySide6.QtCore import QRunnable, Qt


class BackgroundTask(QRunnable):
    """Each submission gets its own cancellation token and signal emitter."""

    def __init__(self, events):
        super().__init__()
        self.cancel = Event()
        self.events = events


class TaskSlot:
    """Keep one task alive through queued delivery, not just until run() returns.

    All methods run on the owner's thread. A unique signal emitter identifies a
    submission, even when payloads or paths are identical. Only the Event crosses
    threads. Never parent the emitter to a widget: a worker can outlive its owner.
    """

    def __init__(self, owner):
        self.current = None
        self.closed = False
        # Keep a plain Python slot alive until destruction. A QObject child can
        # lose its Python wrapper before its parent's destroyed signal is sent.
        owner.destroyed.connect(lambda: self.dispose())

    def replace(self, task):
        if self.current is task:
            return
        self.cancel()
        if self.closed:
            if task is not None:
                task.cancel.set()
            return
        self.current = task

    def submit(self, task, pool, connections, *, priority=0):
        """Bind QObject receiver methods before launch; roll back on submit failure."""
        self.replace(task)
        if self.closed:
            return False
        try:
            for signal, receiver in connections:
                signal.connect(receiver, Qt.ConnectionType.QueuedConnection)
            pool.start(task, priority)
        except Exception:
            self.cancel()
            raise
        return True

    def accepts(self, sender, *, terminal=False):
        task = self.current
        return (not self.closed and task is not None and sender is task.events
                and (terminal or not task.cancel.is_set()))

    def finish(self, sender):
        """Drain a matching terminal signal even after cooperative cancellation."""
        if not self.accepts(sender, terminal=True):
            return None
        task, self.current = self.current, None
        return task

    def cancel(self, *, drain=False):
        """Keep a serial task until its terminal signal, or revoke it immediately."""
        if self.current is not None:
            self.current.cancel.set()
            if not drain:
                self.current = None

    def dispose(self):
        self.closed = True
        self.cancel()
