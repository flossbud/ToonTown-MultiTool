"""Where a popover goes. Pure geometry in Qt logical px, global coordinates.

Popovers drop DOWN from their anchor, are kept on the screen, and flip above
the anchor only when there is no room below and there is room above.

A strip the player moved can sit anywhere on its game window. Given the game
window's client area (`within`), a popover stays inside it when it can:
below if it fits there, else above if that fits, else the screen rule. A
strip at its default place (the top) always gets the screen rule's answer,
as before.

A strip turned into a column has its popovers BESIDE their block instead
(`place_beside`): on the side facing the middle of the game window,
vertically centred on the block and kept inside, the caret on the card's
side edge.

Either can be centred on something wider than its anchor (`centre_on`, the
whole strip for a docked web window) while its caret still points at the
anchor.
"""
from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QPoint, QRect, QSize

CENTER = "center"
LEFT = "left"
START = "start"          # beside: the card's top part level with the anchor
SCREEN_MARGIN = 4

# Where a popover sits against its anchor; its caret is on the edge facing it.
BELOW = "below"          # caret on the top edge (the usual)
ABOVE = "above"          # caret on the bottom edge (no room below)
RIGHT_OF = "right-of"    # beside, to the right: caret on the left edge
LEFT_OF = "left-of"      # beside, to the left: caret on the right edge
BESIDE = (RIGHT_OF, LEFT_OF)


@dataclass(frozen=True)
class Placement:
    pos: QPoint          # top-left of the popover
    flipped: bool        # True when it opened above its anchor
    caret_x: int         # anchor centre, measured from the popover's left edge
    side: str = BELOW    # BELOW, ABOVE, RIGHT_OF or LEFT_OF
    caret_y: int = 0     # beside: anchor centre, from the popover's top edge


def place_popover(anchor: QRect, size: QSize, screen: QRect, gap: int = 0,
                  align: str = CENTER, margin: int = SCREEN_MARGIN,
                  within: QRect | None = None, centre_on: QRect | None = None,
                  halo: int = 0) -> Placement:
    """`anchor` is the block (or group) the popover belongs to, `gap` the
    distance between the two, `screen` the usable screen rectangle, and
    `within` (optional) the game window's client area the popover would
    rather stay inside, vertically. With `centre_on` it is centred across
    that instead of the anchor and also kept inside `within` across when it
    fits, its card (`halo` px in from each side) rather than its halo."""
    w, h = size.width(), size.height()
    if align == LEFT:
        x = anchor.left()
    else:
        span = centre_on if centre_on is not None else anchor
        x = span.left() + (span.width() - w) // 2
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
    if centre_on is not None and within is not None and not within.isEmpty():
        lo, hi = within.left() - halo, within.left() + within.width() + halo - w
        if hi >= lo:
            x = max(lo, min(x, hi))
    left = screen.left() + margin
    right = screen.left() + screen.width() - margin - w
    x = max(left, min(x, right)) if right >= left else left
    centre = anchor.left() + anchor.width() // 2
    caret = max(0, min(w, centre - x))
    return Placement(QPoint(x, y), flipped, caret, ABOVE if flipped else BELOW)


def inward_side(anchor: QRect, within: QRect | None, screen: QRect) -> str:
    """The side of `anchor` that faces the middle of the game window (of
    the screen without one)."""
    area = within if within is not None and not within.isEmpty() else screen
    return RIGHT_OF if anchor.center().x() < area.center().x() else LEFT_OF


def place_beside(anchor: QRect, size: QSize, screen: QRect, gap: int = 0,
                 margin: int = SCREEN_MARGIN, within: QRect | None = None,
                 align: str = CENTER, start: int = 0,
                 halo: tuple[int, int] = (0, 0),
                 centre_on: QRect | None = None) -> Placement:
    """Beside `anchor`, `gap` away, on the side facing the middle of
    `within` when it fits inside it there, else on the other side if that
    fits, else on whichever side fits on the screen (the inward one first),
    else kept on the screen on the inward side. Vertically centred on the
    anchor (align START: the popover's `start` px line level with the
    anchor's centre), then kept inside `within` when it fits there, else on
    the screen. `halo` is the clear room (above, below) around the card in
    the popover: inside `within` it is the CARD that is kept in, so a card
    can reach the top of the game window with its halo hanging past it.
    With `centre_on` (align CENTER) it is centred down that instead of the
    anchor; the caret still points at the anchor."""
    w, h = size.width(), size.height()
    prefer = inward_side(anchor, within, screen)
    other = LEFT_OF if prefer == RIGHT_OF else RIGHT_OF

    def x_for(side: str) -> int:
        return anchor.left() + anchor.width() + gap if side == RIGHT_OF else anchor.left() - gap - w

    s_left, s_right = screen.left() + margin, screen.left() + screen.width() - margin
    has_within = within is not None and not within.isEmpty()
    bounds = []
    if has_within:
        bounds.append((max(s_left, within.left()), min(s_right, within.left() + within.width())))
    bounds.append((s_left, s_right))
    side, x = None, 0
    for lo, hi in bounds:
        for candidate in (prefer, other):
            cx = x_for(candidate)
            if cx >= lo and cx + w <= hi:
                side, x = candidate, cx
                break
        if side is not None:
            break
    if side is None:
        side = prefer
        x = max(s_left, min(x_for(prefer), s_right - w)) if s_right - w >= s_left else s_left

    centre = anchor.top() + anchor.height() // 2
    span = centre_on if centre_on is not None else anchor
    y = centre - start if align == START else span.top() + (span.height() - h) // 2
    top, bottom = screen.top() + margin, screen.top() + screen.height() - margin
    if has_within:
        above, below = halo
        w_top, w_bottom = max(top, within.top()), min(bottom, within.top() + within.height())
        if w_bottom - w_top >= h - above - below:
            top, bottom = w_top - above, w_bottom + below
    y = max(top, min(y, bottom - h)) if bottom - h >= top else top
    caret = max(0, min(h, centre - y))
    return Placement(QPoint(x, y), False, 0, side, caret)
