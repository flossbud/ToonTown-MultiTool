"""What a hand-painted widget tells a screen reader.

Every kit control paints itself on a plain QWidget, so Qt's own account of it
is a nameless "client" with no state. A class, or one widget, says better with
these attributes, read each time a screen reader asks:

    a11y_role                   a QAccessible.Role (class or instance attribute)
    a11y_state(state)           sets .checkable / .checked / .selected / .busy ...
                                on the QAccessible.State it is handed
    a11y_value() -> str         the Value text: a slider's "120 %", a key's binding
    a11y_name() -> str          the name when accessibleName() is empty
    a11y_description() -> str   the description when accessibleDescription() is

The name falls back to the tooltip (an icon-only key), the description to the
tooltip when it says more than the name. A widget with a click() method offers
the Press action, one with a11y_toggle() the Toggle action, so a screen reader
can work a key without moving the keyboard focus.

install() puts the one factory in place; utils.toonkit runs it at import.
Every widget without an a11y_role is left to Qt.

Two limits of PySide6, both tried: a Python class cannot add Qt's value
interface (the two-base form crashes on the first query), so a slider gives
its number as Value text; and the factory must stay referenced from Python
for the life of the process (this module holds it).
"""
from __future__ import annotations

from PySide6.QtGui import (QAccessible, QAccessibleActionInterface, QAccessibleEvent,
                           QAccessibleStateChangeEvent, QAccessibleValueChangeEvent)
from PySide6.QtWidgets import QAccessibleWidget, QWidget

Role = QAccessible.Role

_installed = None          # the factory, kept alive here


def role_of(widget: QWidget):
    role = getattr(widget, "a11y_role", None)
    return role if role is not None else Role.Client


class ToonAccessible(QAccessibleWidget):
    """Qt's description of a widget, with the hooks above layered on."""

    def __init__(self, widget: QWidget):
        super().__init__(widget, role_of(widget))

    def role(self):
        return role_of(self.widget())

    def state(self):
        state = super().state()
        hook = getattr(self.widget(), "a11y_state", None)
        if hook is not None:
            hook(state)
        return state

    def text(self, kind):
        widget = self.widget()
        if kind == QAccessible.Name:
            return name_of(widget)
        if kind == QAccessible.Value:
            hook = getattr(widget, "a11y_value", None)
            return hook() if hook is not None else ""
        if kind == QAccessible.Description:
            told = widget.accessibleDescription()
            if told:
                return told
            hook = getattr(widget, "a11y_description", None)
            if hook is not None:
                told = hook()
                if told:
                    return told
            tip = widget.toolTip()
            return tip if tip and tip != name_of(widget) else ""
        return super().text(kind)

    def actionNames(self):                             # noqa: N802 (Qt naming)
        names = list(super().actionNames())
        widget = self.widget()
        if not widget.isEnabled():
            return names
        if hasattr(widget, "a11y_toggle"):
            names.insert(0, QAccessibleActionInterface.toggleAction())
        elif callable(getattr(widget, "click", None)):
            names.insert(0, QAccessibleActionInterface.pressAction())
        return names

    def doAction(self, name):                          # noqa: N802 (Qt naming)
        widget = self.widget()
        if name == QAccessibleActionInterface.toggleAction() and hasattr(widget, "a11y_toggle"):
            if widget.isEnabled():
                widget.a11y_toggle()
            return
        if name == QAccessibleActionInterface.pressAction() \
                and callable(getattr(widget, "click", None)):
            if widget.isEnabled():
                widget.click()
            return
        super().doAction(name)


def name_of(widget: QWidget) -> str:
    """The name a screen reader says: the accessible name, the widget's own
    a11y_name(), or its tooltip."""
    name = widget.accessibleName()
    if name:
        return name
    hook = getattr(widget, "a11y_name", None)
    if hook is not None:
        name = hook()
        if name:
            return name
    return widget.toolTip()


def _factory(_class_name, obj):
    try:
        if isinstance(obj, QWidget) and getattr(obj, "a11y_role", None) is not None:
            return ToonAccessible(obj)
    except Exception:                                   # noqa: BLE001 (never into Qt)
        return None
    return None


def install() -> None:
    """Once per process; later calls do nothing."""
    global _installed
    if _installed is None:
        _installed = _factory
        QAccessible.installFactory(_installed)


# ── telling a screen reader that something changed ─────────────────────────
# Qt says it for focus and names by itself; state and value changes of a
# painted widget are ours to say. Nothing is built unless a reader listens.

def state_changed(widget: QWidget, **flags) -> None:
    """state_changed(key, checked=True): the named flags changed."""
    if not QAccessible.isActive():
        return
    changed = QAccessible.State()
    for flag, on in flags.items():
        setattr(changed, flag, bool(on))
    QAccessible.updateAccessibility(QAccessibleStateChangeEvent(widget, changed))


def value_changed(widget: QWidget, value) -> None:
    if not QAccessible.isActive():
        return
    QAccessible.updateAccessibility(QAccessibleValueChangeEvent(widget, value))


def alert(widget: QWidget) -> None:
    """A notice that appeared by itself (a toast): read it out."""
    if not QAccessible.isActive():
        return
    QAccessible.updateAccessibility(QAccessibleEvent(widget, QAccessible.Alert))
