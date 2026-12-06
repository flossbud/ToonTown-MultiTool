"""Where a strip sits on its game window. Pure geometry, Qt logical px.

The thing placed is the strip's BOX: its row of blocks plus, on the right,
the move grip's room (the grip is drawn only on hover, but its room is
always there, so showing it never moves the row).

A strip that was never moved is at the default: its row centred on the
client area, its top ANCHOR_INSET (times the strip's scale) inside it,
which is where every strip has always been. A moved strip keeps its place
as fractions of the free travel on each axis (0 = flush left / top, 1 =
flush right / bottom), so when the game window moves or changes size the
strip keeps its relative place and still fits. Either way the whole box
stays inside the client area; a client too small for it centres it.

Nothing here is saved: a place lives as long as its strip (its game
window), and a new game window, like every app start, begins at the default.
"""
from __future__ import annotations

from typing import NamedTuple

# The row's top edge sits this far inside the top of the client area (times
# the strip's scale) at the default place.
ANCHOR_INSET = 10.0

# A strip dragged near the left or right edge turns into a column: within
# TURN_IN of the client width it turns, and it turns back only past
# TURN_OUT (hysteresis). Within TURN_IN of the top or bottom as well (a
# corner) it keeps the form it has.
TURN_IN = 0.12
TURN_OUT = 0.16


class Place(NamedTuple):
    """A moved strip: fractions of the free travel, each 0..1."""
    fx: float
    fy: float


def _clamp01(v: float) -> float:
    return 0.0 if v < 0.0 else 1.0 if v > 1.0 else float(v)


def _clamp_axis(start: float, length: float, size: float, at: float) -> float:
    """`at` (the box's near edge) kept inside [start, start + length]; a
    box longer than the room is centred on it."""
    free = length - size
    if free < 0:
        return start + free / 2.0
    return min(max(at, start), start + free)


def default_box(client, row_w: float, scale: float) -> tuple[float, float]:
    """The default place's box top-left, unclamped: the row centred, its top
    ANCHOR_INSET inside the client area."""
    return (client.x() + (client.width() - row_w) / 2.0,
            client.y() + ANCHOR_INSET * scale)


def box_origin(client, row_w: float, box_w: float, box_h: float, scale: float,
               place: Place | None = None) -> tuple[float, float]:
    """Top-left of the box on the client area (`client` has x(), y(),
    width(), height()), for the default (`place` None) or a moved place."""
    if place is None:
        x, y = default_box(client, row_w, scale)
    else:
        x = client.x() + _clamp01(place.fx) * (client.width() - box_w)
        y = client.y() + _clamp01(place.fy) * (client.height() - box_h)
    return (_clamp_axis(client.x(), client.width(), box_w, x),
            _clamp_axis(client.y(), client.height(), box_h, y))


def place_for(client, box_w: float, box_h: float, x: float, y: float) -> Place:
    """The place of a box whose top-left is wanted at (x, y): clamped into
    the client area and turned into fractions. An axis with no free travel
    reads as the middle."""
    free_x = client.width() - box_w
    free_y = client.height() - box_h
    fx = _clamp01((x - client.x()) / free_x) if free_x > 0 else 0.5
    fy = _clamp01((y - client.y()) / free_y) if free_y > 0 else 0.5
    return Place(fx, fy)


def default_place(client, row_w: float, box_w: float, box_h: float,
                  scale: float) -> Place:
    """The default place as fractions (where a reset slides to)."""
    x, y = box_origin(client, row_w, box_w, box_h, scale, None)
    return place_for(client, box_w, box_h, x, y)


def column_wanted(vertical: bool, client, x: float, y: float) -> bool:
    """Whether a strip being dragged with its grip at (x, y) should be a
    column. Read at the grip, the hand: a column's grip is on its centre
    line, and a row's grip is the end that would become the column's foot
    (a wide row's own centre could never get that close to an edge, its
    box being kept inside the client area)."""
    if client.width() <= 0 or client.height() <= 0:
        return vertical
    fx = (x - client.x()) / client.width()
    fy = (y - client.y()) / client.height()
    near_side = fx < TURN_IN or fx > 1.0 - TURN_IN
    near_end = fy < TURN_IN or fy > 1.0 - TURN_IN
    if near_side and near_end:
        return vertical                      # a corner keeps what it is
    if not vertical:
        return near_side
    return not (TURN_OUT <= fx <= 1.0 - TURN_OUT)
