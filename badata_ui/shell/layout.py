from PySide6.QtWidgets import QHBoxLayout


class WindowLayout:
    """shell / layout behavior for MainWindow."""

    def _sync_header(self):
        header = self.mod_selector.parentWidget().layout()
        row = header.itemAt(0).layout()
        actions = (self.dps_target_button,)
        if not hasattr(self, '_action_row'):
            self._action_row = QHBoxLayout()
            self._action_row.setSpacing(6)
            header.insertLayout(1, self._action_row)
            self._action_row.addStretch()
            # Keep the one-row minimum below its wrap threshold during interactive resizing.
            for button in actions:
                button.setMinimumWidth(1)
        fixed = [row.itemAt(i) for i in range(row.count())
                 if row.itemAt(i).widget() not in actions and row.itemAt(i).spacerItem() is None]
        required = sum(item.sizeHint().width() for item in fixed) + sum(b.sizeHint().width() for b in actions)
        required += (len(fixed) + len(actions) - 1) * row.spacing()
        required += self.shell.layout().contentsMargins().left() + self.shell.layout().contentsMargins().right()
        required += header.contentsMargins().left() + header.contentsMargins().right() + 4
        stacked = self.width() < required
        if stacked != (row.indexOf(actions[0]) < 0):
            for button in actions:
                if stacked:
                    row.removeWidget(button)
                    self._action_row.addWidget(button)
                else:
                    self._action_row.removeWidget(button)
                    row.insertWidget(row.indexOf(self.help_button), button)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, '_action_row'):
            self._sync_header()
