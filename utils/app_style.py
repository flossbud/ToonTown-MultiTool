"""The application's style: the platform style with two changes.

- No focus rectangles.
- Hover hints. While the player has them off, no tooltip shows except on a
  widget marked with the ALWAYS_TOOLTIP property (the hints toggle, which
  says whether hints are on).

Hover hints used to be an event filter on the application that swallowed
every QEvent.ToolTip. Any Python event filter on the application crashes
the process once a QtWebEngine page gets a pointer event, so there must be
none (tests/test_no_app_event_filters.py). Qt asks the style instead: on
every pointer move it asks how long to wait before showing the tooltip of
the widget under the pointer (SH_ToolTip_WakeUpDelay). While hints are off
the answer is "never" for every widget but a marked one; that covers every
tooltip Qt shows on hover, including the tabs', the menus', the strips' own
and the web pages'. After a tooltip shows, Qt shows the next one almost at
once for as long as SH_ToolTip_FallAsleepDelay says (2 s by default),
without asking about the wait again; that is 0 while hints are off, or
moving off the hints toggle would show the next widget's tooltip.
"""

from __future__ import annotations

from PySide6.QtWidgets import QProxyStyle, QStyle

ALWAYS_TOOLTIP = "_always_tooltip"
NEVER_MS = 2**31 - 1

_WAKE_UP = QStyle.StyleHint.SH_ToolTip_WakeUpDelay
_FALL_ASLEEP = QStyle.StyleHint.SH_ToolTip_FallAsleepDelay

_hints = True


def set_hints_enabled(on: bool) -> None:
    global _hints
    _hints = bool(on)


def hints_enabled() -> bool:
    return _hints


def _always(widget) -> bool:
    while widget is not None:
        if widget.property(ALWAYS_TOOLTIP):
            return True
        widget = widget.parentWidget()
    return False


def tooltip_timing(hint, widget, value: int) -> int:
    """The style's answer for a tooltip timing hint, given Qt's own."""
    if _hints:
        return value
    if hint == _WAKE_UP:
        return value if _always(widget) else NEVER_MS
    if hint == _FALL_ASLEEP:
        return 0
    return value


class AppStyle(QProxyStyle):
    def drawPrimitive(self, element, option, painter, widget=None):
        if element == QStyle.PE_FrameFocusRect:
            return
        super().drawPrimitive(element, option, painter, widget)

    def styleHint(self, hint, option=None, widget=None, returnData=None):
        value = super().styleHint(hint, option, widget, returnData)
        if hint == _WAKE_UP or hint == _FALL_ASLEEP:
            return tooltip_timing(hint, widget, value)
        return value
