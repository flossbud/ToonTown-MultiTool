"""Where each game window goes. Pure arithmetic: no Qt, no X.

One toon fills the main screen; two share it left and right; three sit two
above and one below; four take the quarters; and so on. Rectangles here are
a window's OUTER rectangle (frame and title bar included) in the units the
caller's screens are in (device pixels on X11).

Two rules shape every layout:

- Every window on a screen gets the same size. Click sync only mirrors
  between windows of one shape, so a third toon stretched across the bottom
  would switch it off. A last row with fewer windows is centred. (STRETCH
  is the other way: the last row shares the whole width.)
- The number of rows is the one that keeps the windows closest to the
  game's own shape (TARGET_ASPECT), so the same rule gives left and right
  on a desktop monitor, one above the other on a monitor turned upright,
  and three columns on an ultrawide.

Screens: with one screen every window goes on it. With more, a screen takes
PER_SCREEN windows and the next ones go to the nearest other screen. A
window can carry a home screen (the player dragged it there): it stays on
that screen and the others fill around it.
"""
from __future__ import annotations

import math
from typing import Iterable, NamedTuple, Optional, Sequence

Rect = tuple[int, int, int, int]        # x, y, w, h

TARGET_ASPECT = 1.5      # between the game's 4:3 and a 16:9 monitor
MAX_WINDOWS = 8          # windows past this are left alone
PER_SCREEN = 4           # per screen, when there is more than one

CENTRE = "centre"
STRETCH = "stretch"


class Screen(NamedTuple):
    id: str              # a name that stays the same while it is plugged in
    area: Rect           # what a window may cover: the screen less its panels
    primary: bool = False


class Window(NamedTuple):
    id: str
    home: Optional[str] = None      # a screen id the player chose, or None


class Placement(NamedTuple):
    screen: str
    rect: Rect


def rows_for(n: int, width: int, height: int,
             target: float = TARGET_ASPECT) -> tuple[int, ...]:
    """How many windows go in each row, top to bottom, for ``n`` windows
    of one size on an area: the row count whose cell is closest to
    ``target`` (width / height). Fewer rows wins a tie."""
    if n <= 0:
        return ()
    if width <= 0 or height <= 0:
        return (n,)
    best = None
    for rows in range(1, n + 1):
        cols = math.ceil(n / rows)
        if math.ceil(n / cols) != rows:
            continue                     # this many rows would leave one empty
        aspect = (width / cols) / (height / rows)
        score = abs(math.log(aspect / target))
        if best is None or score < best[0] - 1e-9:
            best = (score, rows, cols)
    _, rows, cols = best
    return (cols,) * (rows - 1) + (n - cols * (rows - 1),)


def _edges(start: int, length: int, parts: int) -> list[int]:
    """``parts`` + 1 edges that cut a length into flush pieces whose sizes
    differ by at most one."""
    return [start + (length * i) // parts for i in range(parts + 1)]


def tiles(area: Rect, n: int, *, last_row: str = CENTRE,
          target: float = TARGET_ASPECT) -> list[Rect]:
    """The rectangles of ``n`` windows on ``area``, in reading order."""
    x, y, w, h = (int(v) for v in area)
    per_row = rows_for(n, w, h, target)
    if not per_row:
        return []
    cols = per_row[0]
    ys = _edges(y, h, len(per_row))
    xs = _edges(x, w, cols)
    out: list[Rect] = []
    for r, count in enumerate(per_row):
        top, bottom = ys[r], ys[r + 1]
        if count == cols:
            cuts = xs
        elif last_row == STRETCH:
            cuts = _edges(x, w, count)
        else:
            cell = w // cols
            left = x + (w - cell * count) // 2
            cuts = [left + cell * i for i in range(count + 1)]
        for c in range(count):
            out.append((cuts[c], top, cuts[c + 1] - cuts[c], bottom - top))
    return out


def _centre(rect: Rect) -> tuple[float, float]:
    return (rect[0] + rect[2] / 2.0, rect[1] + rect[3] / 2.0)


def _overlap(a: Rect, b: Rect) -> int:
    w = min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0])
    h = min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1])
    return w * h if w > 0 and h > 0 else 0


def main_screen(screens: Sequence[Screen], main: Optional[str] = None) -> Optional[Screen]:
    """The screen the first toon fills: the one named ``main`` while it is
    there, else the primary, else the first."""
    if not screens:
        return None
    for s in screens:
        if main is not None and s.id == main:
            return s
    for s in screens:
        if s.primary:
            return s
    return screens[0]


def screen_order(screens: Sequence[Screen], main: Optional[str] = None) -> list[Screen]:
    """The screens in the order they fill: the main one, then the others
    from nearest to farthest (left before right, top before bottom on a
    tie)."""
    first = main_screen(screens, main)
    if first is None:
        return []
    cx, cy = _centre(first.area)

    def key(s: Screen):
        sx, sy = _centre(s.area)
        return ((sx - cx) ** 2 + (sy - cy) ** 2, s.area[0], s.area[1], s.id)

    return [first] + sorted((s for s in screens if s is not first), key=key)


def screen_of(rect: Rect, screens: Iterable[Screen]) -> Optional[str]:
    """The screen a window is on: the one holding its centre, else the one
    it covers most of; None when it touches none."""
    screens = list(screens)
    cx, cy = _centre(rect)
    for s in screens:
        x, y, w, h = s.area
        if x <= cx < x + w and y <= cy < y + h:
            return s.id
    best = max(screens, key=lambda s: _overlap(rect, s.area), default=None)
    return best.id if best is not None and _overlap(rect, best.area) > 0 else None


def assign(windows: Sequence[Window], screens: Sequence[Screen], *,
           main: Optional[str] = None, cap: int = MAX_WINDOWS,
           per_screen: int = PER_SCREEN) -> dict[str, list[str]]:
    """Which windows go on which screen: screen id -> window ids in order.
    Only the first ``cap`` windows are placed. A window keeps its home
    screen while that screen exists; the others fill the screens in
    screen_order(), ``per_screen`` to a screen (no limit with one screen),
    and when every screen is full, the emptiest."""
    order = screen_order(screens, main)
    placed: dict[str, list[str]] = {s.id: [] for s in order}
    if not order:
        return placed
    limit = per_screen if len(order) > 1 else max(cap, 1)
    managed = list(windows)[:max(cap, 0)]
    where: dict[str, str] = {}
    for w in managed:
        if w.home is not None and w.home in placed:
            where[w.id] = w.home
    counts = {sid: sum(1 for v in where.values() if v == sid) for sid in placed}
    for w in managed:
        if w.id in where:
            continue
        target = next((s.id for s in order if counts[s.id] < limit), None)
        if target is None:
            target = min(order, key=lambda s: counts[s.id]).id
        where[w.id] = target
        counts[target] += 1
    for w in managed:                    # keep the windows' own order per screen
        placed[where[w.id]].append(w.id)
    return placed


def arrange(windows: Sequence[Window], screens: Sequence[Screen], *,
            main: Optional[str] = None, cap: int = MAX_WINDOWS,
            per_screen: int = PER_SCREEN, last_row: str = CENTRE,
            target: float = TARGET_ASPECT) -> dict[str, Placement]:
    """Window id -> where it goes. Windows past ``cap`` are not in the
    result, and with no screen nothing is."""
    by_id = {s.id: s for s in screens}
    out: dict[str, Placement] = {}
    for sid, ids in assign(windows, screens, main=main, cap=cap,
                           per_screen=per_screen).items():
        rects = tiles(by_id[sid].area, len(ids), last_row=last_row, target=target)
        for wid, rect in zip(ids, rects):
            out[wid] = Placement(sid, rect)
    return out


def moved(expected: Rect, actual: Rect, tolerance: int = 6) -> bool:
    """True when a window is no longer where it was put (the player moved
    or resized it)."""
    return any(abs(a - b) > tolerance for a, b in zip(expected, actual))
