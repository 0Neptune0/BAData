from badata_ui.theme import current_appearance


class WindowLayout:
    """Preserve the source and search controls at narrow widths and large text sizes."""

    def _sync_header(self):
        if not hasattr(self, 'navigation'):
            return
        row = self._header_row
        compact = current_appearance().density == 'compact'
        row.setSpacing(7 if compact else 10)
        self.navigation.set_compact(self.width() < 980)
        self.mod_selector.parentWidget().layout().setContentsMargins(14, 6 if compact else 10, 14, 9 if compact else 12)
        actions = self.dps_target_button, self.theme_button
        required = sum(w.sizeHint().width() for w in (
            self.home_button, self.mod_selector, self.source_light, self.mod_folder_button,
            self.help_button, self.settings_button, *actions))
        wrap = self.width() < required + 8 * row.spacing() + 224
        if wrap != (row.indexOf(actions[0]) < 0):
            for button in actions:
                if wrap:
                    row.removeWidget(button)
                    self._action_row.addWidget(button)
                else:
                    self._action_row.removeWidget(button)
                    row.insertWidget(row.indexOf(self.help_button), button)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._sync_header()
