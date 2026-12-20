"""What a hand-painted widget tells a screen reader, and why it is so little.

Every kit control paints itself on a plain QWidget. Qt describes such a widget
to a screen reader with its own C++ QAccessibleWidget, which reads two things
off the widget: accessibleName() and accessibleDescription() (the tooltip when
the description is empty). That is all the kit can safely say, so it says it
there: refresh() works out a control's name and description and pushes them
onto the widget. ToonWidget runs it again whenever the widget is polished,
shown, painted or given a new tooltip, so what a reader hears follows what is
drawn. Code that changes a control's state calls refresh() too, so the words
are right at once and not only at the next paint.

A widget opts in with a11y_role and may add:

    a11y_name() -> str          the name, when no caller named the widget
    a11y_description() -> str   the description, when no caller described it
    a11y_state(state)           sets .checkable / .checked / .selected /
                                .pressed / .busy on a QAccessible.State;
                                refresh() turns them into words at the head of
                                the description: "On", "Off", "Selected",
                                "Pressed", "Busy"
    a11y_value() -> str         a value ("120 %", a key's binding), also said
                                in the description

The name falls back to the tooltip (an icon-only key). A name or description
that a caller set with setAccessibleName / setAccessibleDescription is kept;
the kit only ever replaces what it wrote itself (own_name, own_description).
a11y_role is the kit's own note of what a control is, used to pick the state
words. Qt never sees it.

WHAT IS LOST, on purpose (2026-12-08). Every control reads as a plain
"client": no roles. Checked, selected and busy arrive only as words, not as
states. There are no Press or Toggle actions and no value text. D3 gave all of
these through a Python QAccessible factory (QAccessible.installFactory) and a
QAccessibleWidget subclass, and that crashed the app. Qt calls every installed
factory for every object it wants an interface for, and PySide wraps that
object in Python before the factory runs. QtWebEngine's view item is a
QQuickItem that PySide cannot wrap. It asks for an interface when it takes the
focus, and the wrap dereferences null: a segfault on a click into a site page,
seen on macOS and reproduced on Linux. Registering a Python interface per
widget fails as well: Python keeps ownership of an object that Qt's cache also
deletes. So shipped code has no Python factory, no registered interface and no
Python QAccessibleInterface subclass anywhere;
tests/test_no_python_accessibility.py reads the source for them. The way back
to roles and states is to base the kit's controls on Qt classes that bring
their own C++ interface (QAbstractButton, QAbstractSlider, ...). That is a
redesign of the kit's base class, left for later.
"""
from __future__ import annotations

import sys

from PySide6.QtCore import QEvent
from PySide6.QtGui import QAccessible, QAccessibleEvent
from PySide6.QtWidgets import QWidget

from utils.widget_text import tooltip_words

Role = QAccessible.Role

# When the pushed words are worked out again (ToonWidget.event).
_REFRESH_ON = frozenset({QEvent.Polish, QEvent.Show, QEvent.Paint, QEvent.ToolTipChange})
_reported: set = set()      # (class, error) already printed: a hook bug, said once


def on_event(widget: QWidget, event) -> None:
    """Called from a widget's event(): refresh on the events that can change
    what it says."""
    if event.type() in _REFRESH_ON:
        refresh(widget)


def refresh(widget: QWidget) -> None:
    """Push the name and description the hooks work out onto the widget.
    Never raises: it runs inside paint events."""
    if getattr(widget, "a11y_role", None) is None:
        return
    try:
        _push(widget)
    except Exception as exc:                            # noqa: BLE001 (inside a paint)
        key = (type(widget), type(exc))
        if key not in _reported:
            _reported.add(key)
            sys.stderr.write(f"[a11y] {type(widget).__name__}: "
                             f"{type(exc).__name__}: {exc}\n")


def own_name(widget: QWidget) -> str:
    """The name a caller gave the widget ('' when it has none, or the kit
    wrote the one it shows)."""
    name = widget.accessibleName()
    return "" if name == getattr(widget, "_a11y_name_pushed", None) else name


def own_description(widget: QWidget) -> str:
    """The description a caller gave the widget, without the words the kit
    put in front of it."""
    told = widget.accessibleDescription()
    if told == getattr(widget, "_a11y_desc_pushed", None):
        return getattr(widget, "_a11y_desc_base", "")
    return told


def name_of(widget: QWidget) -> str:
    """The name a screen reader says: the caller's, the widget's own
    a11y_name(), or its tooltip."""
    return own_name(widget) or _worked_out_name(widget)


def state_words(widget: QWidget) -> list[str]:
    """The widget's state as the words its description starts with."""
    hook = getattr(widget, "a11y_state", None)
    if hook is None:
        return []
    state = QAccessible.State()          # a plain value; Qt keeps nothing of it
    hook(state)
    role = getattr(widget, "a11y_role", None)
    words = []
    if state.checkable or state.checked:
        if role in (Role.RadioButton, Role.PageTab):
            if state.checked:
                words.append("Selected")
        else:
            words.append("On" if state.checked else "Off")
    elif state.pressed:
        words.append("Pressed")
    if state.selected and "Selected" not in words:
        words.append("Selected")
    if state.busy:
        words.append("Busy")
    return words


def alert(widget: QWidget) -> None:
    """A notice that appeared by itself (a toast): read it out. Qt's own
    event, about Qt's own description of the widget."""
    if not QAccessible.isActive():
        return
    QAccessible.updateAccessibility(QAccessibleEvent(widget, QAccessible.Alert))


# ── inside ─────────────────────────────────────────────────────────────────

def _worked_out_name(widget: QWidget) -> str:
    hook = getattr(widget, "a11y_name", None)
    if hook is not None:
        name = hook()
        if name:
            return name
    return tooltip_words(widget)


def _sentence(parts: list[str]) -> str:
    parts = [p.strip() for p in parts if p and p.strip()]
    out = []
    for i, part in enumerate(parts):
        if i < len(parts) - 1 and part[-1] not in ".!?:…":
            part += "."
        out.append(part)
    return " ".join(out)


def _push(widget: QWidget) -> None:
    if not own_name(widget):
        name = _worked_out_name(widget)
        widget._a11y_name_pushed = name
        if widget.accessibleName() != name:
            widget.setAccessibleName(name)
    told = widget.accessibleDescription()
    if told == getattr(widget, "_tooltip_description", None):
        # set_tooltip supplied a fallback. The row, value and current
        # state still take precedence over it on every refresh.
        widget._a11y_desc_base = ""
    elif told != getattr(widget, "_a11y_desc_pushed", None):
        widget._a11y_desc_base = told          # a caller's own (maybe '')
    base = getattr(widget, "_a11y_desc_base", "")
    if not base:
        hook = getattr(widget, "a11y_description", None)
        base = hook() if hook is not None else ""
    if not base:
        tip = tooltip_words(widget)
        base = tip if tip and tip != name_of(widget) else ""
    value = getattr(widget, "a11y_value", None)
    description = _sentence(state_words(widget) + [value() if value else "", base])
    if not description and widget.toolTip():
        # With no description Qt reads the tooltip markup verbatim, even
        # if its plain words already serve as the accessible name.
        words = tooltip_words(widget)
        if words != widget.toolTip():
            description = words
    widget._a11y_desc_pushed = description
    if told != description:
        widget.setAccessibleDescription(description)
