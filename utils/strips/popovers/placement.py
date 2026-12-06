"""Where a popover goes. Pure geometry in Qt logical px, global coordinates.

Popovers drop DOWN from their anchor, are kept on the screen, and flip above
the anchor only when there is no room below and there is room above.

A strip the player moved can sit anywhere on its game window. Given the game
window's client area (`within`), a popover stays inside it when it can:
below if it fits there, else above if that fits, else the screen rule. A
strip at its default place (the top) always gets the screen rule's answer,
as before.
"""
from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QPoint, QRect, QSize

CENTER = "center"
LEFT = "left"
SCREEN_MARGIN = 4


@dataclass(frozen=True)
class Placement:
    pos: QPoint          # top-left of the popover
    flipped: bool        # True when it opened above its anchor
    caret_x: int         # anchor centre, measured from the popover's left edge


def place_popover(anchor: QRect, size: QSize, screen: QRect, gap: int = 0,
                  align: str = CENTER, margin: int = SCREEN_MARGIN,
                  within: QRect | None = None) -> Placement:
    """`anchor` is the block (or group) the popover belongs to, `gap` the
    distance between the two, `screen` the usable screen rectangle, and
    `within` (optional) the game window's client area the popover would
    rather stay inside, vertically."""
    w, h = size.width(), size.height()
    if align == LEFT:
        x = anchor.left()
    else:
        x = anchor.left() + (anchor.width() - w) // 2
    y = anchor.top() + anchor.height() + gap
    above = anchor.top() - gap - h
    flipped = False
    floor = screen.top() + screen.height() - margin
    ceiling = screen.top() + margin
    decided = False
    if within is not None and not within.isEmpty():
        if y + h <= min(floor, within.top() + within.height()):
            decided = True                          # fits below, inside
        elif above >= max(ceiling, within.top()):
            y, flipped, decided = above, True, True  # fits above, inside
    if decided:
        pass
    elif y + h > floor:
        if above >= ceiling:
            y, flipped = above, True
        else:
            y = max(ceiling, floor - h)
    left = screen.left() + margin
    right = screen.left() + screen.width() - margin - w
    x = max(left, min(x, right)) if right >= left else left
    centre = anchor.left() + anchor.width() // 2
    caret = max(0, min(w, centre - x))
    return Placement(QPoint(x, y), flipped, caret)
