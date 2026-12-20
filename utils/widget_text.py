"""Literal text at Qt's automatic rich-text boundaries."""
from __future__ import annotations

import html


def qt_text(text: str) -> str:
    """For tooltips and static dialog APIs with no text-format switch.

    Qt must see our own markup first, even when the only special character
    in the input is an ampersand. Escape before inserting the line breaks.
    """
    if not text:
        return ""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return "<qt>" + html.escape(text).replace("\n", "<br>") + "</qt>"


def set_tooltip(widget, text: str) -> None:
    """Keep Qt's wrapped tooltip out of the default accessible description.

    Refresh only the description we supplied. An explicit description,
    including one added later, belongs to the widget.
    """
    words = text or ""
    description = widget.accessibleDescription()
    if not description or description == getattr(widget, "_tooltip_description", None):
        widget.setAccessibleDescription(words)
        widget._tooltip_description = words
    widget.setToolTip(qt_text(words))


def tooltip_words(widget) -> str:
    """The words of a hint for a screen reader, without parsing arbitrary HTML."""
    tip = widget.toolTip()
    if tip.startswith("<qt>") and tip.endswith("</qt>"):
        return html.unescape(tip[4:-5].replace("<br>", "\n"))
    return tip


def plain_label(text: str = "", parent=None):
    """Set the format before giving QLabel even its first string."""
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QLabel

    label = QLabel(parent)
    label.setTextFormat(Qt.PlainText)
    if text:
        label.setText(text)
    return label
