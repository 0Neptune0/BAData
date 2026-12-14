"""Opt-in UI captions. Never infer translation keys from rendered/user-provided text."""
from PySide6.QtCore import QSignalBlocker
from PySide6.QtWidgets import QAbstractButton, QLabel

from badata.i18n.i18n import get_language, tr


def caption(source):
    """Existing dictionary keys or explicit (Chinese, English) pairs for local UI copy."""
    if isinstance(source, tuple):
        return source[1 if get_language() == 'en' else 0]
    return tr(source)


def static_text(widget, source, **values):
    """Mark a label or button at construction, including anonymous form labels."""
    if not isinstance(widget, (QLabel, QAbstractButton)):
        raise TypeError('Only bind static labels and buttons, never input widgets')
    widget._static_caption = (source, values)
    widget.setText(caption(source).format(**values) if values else caption(source))
    return widget


def refresh_static(root):
    # Look up only explicit bindings. Dynamic forms removed by Qt need no deregistration.
    for kind in (QAbstractButton, QLabel):
        for widget in root.findChildren(kind):
            binding = getattr(widget, '_static_caption', None)
            if binding is not None:
                source, values = binding
                widget.setText(caption(source).format(**values) if values else caption(source))


def combo_captions(combo, sources):
    """Only patch the specified prefix. Facet values after the sentinel belong to users."""
    with QSignalBlocker(combo):
        for index, source in enumerate(sources):
            combo.setItemText(index, caption(source))


def tab_captions(tabs, sources):
    with QSignalBlocker(tabs):
        for index, source in enumerate(sources):
            tabs.setTabText(index, caption(source))


def header_captions(table, sources):
    # Existing header items keep their identity, size, visual order and sort indicator.
    with QSignalBlocker(table):
        table.setHorizontalHeaderLabels([caption(source) for source in sources])
