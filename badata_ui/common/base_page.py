"""Lifecycle of embedded tools. Window and dialog semantics belong to their hosts."""
from PySide6.QtCore import Signal
from PySide6.QtWidgets import QWidget


class BasePage(QWidget):
    close_requested = Signal()

    def initialize(self):
        """Called once after the page has been mounted, before the first activation."""

    def on_activate(self):
        """Page is visible, including when hosted in a floating window."""

    def on_deactivate(self):
        """Suspend transient interactions without discarding the session."""

    def on_data_changed(self, snapshot):
        """React to a published data source when not rebuilt by the manager."""

    def retranslate_ui(self):
        """Refresh translated labels without reconstructing the page."""

    def can_close(self):
        return True

    def dispose(self):
        """Cancel outstanding work on reset or shutdown, not on tab changes."""

    def closeEvent(self, event):
        if self.isWindow():
            if not self.can_close():
                event.ignore()
                return
            self.dispose()
            super().closeEvent(event)
        else:
            # A permanent tab cannot be closed. A temporary navigation (e.g. help)
            # may interpret close as a request to return to the previous screen.
            event.ignore()
            self.close_requested.emit()
