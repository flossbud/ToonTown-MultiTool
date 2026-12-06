"""Where each block of a strip sits. Pure geometry in logical px at scale 1.0,
origin at the top-left of the row (glow margins are the widget's business)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from PySide6.QtCore import QRectF

from utils.strips.model import StripModel
from utils.strips.tokens import StripStyle, snap, snap_up
from utils import settings_keys
from utils.strips.tokens import snapped_style, style_for
from utils.webpanels.sites import SITE_IDS

HOME = "home"
PORTRAIT = "portrait"
NAME = "name"
KEEP_ALIVE = "keep_alive"
CLICK_SYNC = "click_sync"
INSTANT_ACTION = "instant_action"
SEPARATOR = "sep"
KEYSET = "keyset"
ADD = "add"
ENABLE = "enable"
# A web panel emblem: "web:" plus the site id (utils/webpanels/sites.py).
WEB_PREFIX = "web:"
WEB_SITES = SITE_IDS


def web_kind(site: str) -> str:
    return WEB_PREFIX + site


def web_site(kind: str) -> str | None:
    """The site id of a web emblem's kind; None for any other block."""
    return kind[len(WEB_PREFIX):] if kind.startswith(WEB_PREFIX) else None


WEB_KINDS = tuple(web_kind(s) for s in WEB_SITES)

# Kinds that take the pointer. Separators are decoration.
INTERACTIVE = (HOME, PORTRAIT, NAME, KEEP_ALIVE, CLICK_SYNC, INSTANT_ACTION,
               KEYSET, ADD, *WEB_KINDS, ENABLE)


def tool_kinds(model: StripModel) -> list[str]:
    """The tool group's blocks in strip order; a tool that is None in the
    model has no block."""
    return [k for k, on in ((KEEP_ALIVE, model.keep_alive),
                            (CLICK_SYNC, model.click_sync),
                            (INSTANT_ACTION, model.instant_action))
            if on is not None]

# Narrow-window collapse, in the order it is applied.
FULL = 0
NO_NAME = 1          # portrait only; the name moves into the counters
NO_WEB = 2           # and the web panel group is dropped
ACTIVE_SET_ONLY = 3  # and only the active keyset number plus the +

# A strip must leave this much of the client width free (12 px each side).
CLIENT_MARGIN = 24.0

# The move grip and the corner handle (strip_widget draws them; the layout
# needs their room to fit a column on a short window). The grip is GRIP_W
# across its short side; its long side is a block's. The handle is a
# HANDLE_SIZE square HANDLE_GAP under the grip.
GRIP_W = 16.0
HANDLE_SIZE = 10.0
HANDLE_GAP = 2.0


def column_tail(style: StripStyle, device_scale: float = 0.0) -> float:
    """What a column's box adds under its last block, design px: a gap,
    the grip turned across, and the corner handle under it."""
    def sn(v: float) -> float:
        return snap(v, device_scale) if device_scale > 0 else v
    return style.gap + sn(GRIP_W) + sn(HANDLE_GAP) + sn(HANDLE_SIZE)
SIZE_HYSTERESIS = 4.0   # logical px of spare client width before stepping up


def size_ladder(maximum: float) -> tuple[float, ...]:
    """The factors a strip may be drawn at under `maximum`: the presets below
    it, then `maximum` itself (a preset, or a size dragged on a strip)."""
    presets = sorted(settings_keys.FLOAT_STRIP_SIZE_FACTORS.values())
    return tuple([f for f in presets if f < maximum - 1e-6] + [float(maximum)])


def needed_width(model: StripModel, look: str, factor: float, base_scale: float,
                 dpr: float, vertical: bool = False) -> float:
    """Client width (logical px) the strip needs at `factor`: its most
    collapsed row and the margin it leaves. For a column (`vertical`), the
    client HEIGHT: its most collapsed column with the grip and the handle
    under it, and the same margin."""
    scale = base_scale * factor
    ds = scale * dpr
    grid = snapped_style(style_for(look), ds)
    row = layout_strip(model, grid, lambda _text: 0.0, ACTIVE_SET_ONLY, ds,
                       vertical=vertical)
    if vertical:
        return (row.height + column_tail(grid, ds) + CLIENT_MARGIN) * scale
    return (row.width + CLIENT_MARGIN) * scale


def fitted_factor(model: StripModel, look: str, maximum: float, previous: float | None,
                  client_width: float, base_scale: float, dpr: float,
                  vertical: bool = False) -> float:
    """Largest factor of the ladder under `maximum` that fits the client
    (its width; a column's: its height), with hysteresis when restoring.
    The smallest rung stays even on a client too small for it (the collapse
    goes on below it)."""
    ladder = size_ladder(maximum)
    limit = len(ladder) - 1
    if previous is None:
        index = limit
    else:
        index = max([i for i, f in enumerate(ladder) if f <= previous + 1e-6] or [0])

    def needed(i):
        return needed_width(model, look, ladder[i], base_scale, dpr, vertical)

    while index > 0 and needed(index) > client_width + 1e-6:
        index -= 1
    while index < limit and needed(index + 1) + SIZE_HYSTERESIS <= client_width + 1e-6:
        index += 1
    return ladder[index]


def largest_fitting_factor(model: StripModel, look: str, client_width: float,
                           base_scale: float, dpr: float, low: float, high: float,
                           vertical: bool = False) -> float:
    """The largest factor in [low, high] whose strip fits the client (to a
    thousandth), or `low` when none does: the cap a strip being resized
    by the player stops at. For a column, `client_width` is the client's
    height."""
    def needed(f):
        return needed_width(model, look, f, base_scale, dpr, vertical)

    if needed(high) <= client_width + 1e-6:
        return high
    if needed(low) > client_width + 1e-6:
        return low
    lo, hi = low, high
    while hi - lo > 0.001:
        mid = (lo + hi) / 2.0
        if needed(mid) <= client_width + 1e-6:
            lo = mid
        else:
            hi = mid
    return lo


def fitted_size(model: StripModel, look: str, maximum: str, previous: str,
                client_width: float, base_scale: float, dpr: float) -> str:
    """Largest allowed preset that fits, with hysteresis when restoring.

    Only the final collapsed row decides a step. Small keeps the existing
    collapse behaviour even on a client too narrow for that minimum row.
    (fitted_factor with preset names.)"""
    factors = settings_keys.FLOAT_STRIP_SIZE_FACTORS
    got = fitted_factor(model, look, settings_keys.float_strip_size_factor(maximum),
                        settings_keys.float_strip_size_factor(previous),
                        client_width, base_scale, dpr)
    return next(name for name, f in factors.items() if abs(f - got) < 1e-6)


@dataclass(frozen=True)
class Block:
    kind: str
    rect: QRectF
    number: int = 0          # keyset number for KEYSET blocks

    @property
    def key(self) -> tuple[str, int]:
        return (self.kind, self.number)


@dataclass(frozen=True)
class StripLayout:
    blocks: tuple[Block, ...]
    width: float
    height: float
    collapse: int
    vertical: bool = False       # a column: the blocks top to bottom

    def find(self, kind: str, number: int = 0) -> Block | None:
        for b in self.blocks:
            if b.kind == kind and b.number == number:
                return b
        return None

    def identity_rect(self) -> QRectF:
        """Portrait plus name plate: the hover and right-click target, and
        what the counters centre under."""
        rect = QRectF()
        for b in self.blocks:
            if b.kind in (PORTRAIT, NAME):
                rect = rect.united(b.rect) if rect.isValid() else QRectF(b.rect)
        return rect

    def hit(self, x: float, y: float) -> Block | None:
        """The interactive block under a row-local point, top-most first
        (the portrait overlaps the name plate's tucked end)."""
        found = None
        for b in self.blocks:
            if b.kind in INTERACTIVE and b.rect.contains(x, y):
                if b.kind == PORTRAIT:
                    return b
                found = found or b
        return found


def name_plate_width(style: StripStyle, text_width: float) -> float:
    natural = (style.name_border * 2 + style.name_pad_left
               + text_width + style.name_pad_right)
    return max(style.name_min_w, natural)


def visible_keysets(model: StripModel, collapse: int) -> tuple[int, ...]:
    if collapse >= ACTIVE_SET_ONLY:
        if model.active in model.keysets:
            return (model.active,)
        return model.keysets[:1]
    return model.keysets


def layout_strip(model: StripModel, style: StripStyle,
                 measure_name: Callable[[str], float],
                 collapse: int = FULL, device_scale: float = 0.0,
                 vertical: bool = False) -> StripLayout:
    """Lay the row out left to right, everything vertically centred; or,
    `vertical`, the column (layout_column).

    With a `device_scale` (design px to device px) and a style snapped to it
    (tokens.snapped_style), every edge lands on a whole device pixel: the
    two things the style cannot settle, a block's centred top and the name
    plate's text-driven width, are snapped here."""
    if vertical:
        return layout_column(model, style, collapse, device_scale)
    h = style.height
    blocks: list[Block] = []
    x = 0.0

    def top(height: float) -> float:
        y = (h - height) / 2.0
        return snap(y, device_scale) if device_scale > 0 and y > 0 else y

    def centred(width: float, height: float) -> QRectF:
        return QRectF(x, top(height), width, height)

    def advance(width: float, extra: float = 0.0) -> None:
        nonlocal x
        x += width + extra + style.gap

    if model.home:
        blocks.append(Block(HOME, centred(style.home, style.home)))
        advance(style.home, style.home_margin)

    # Identity: the plate is tucked under the portrait, no gap inside.
    blocks.append(Block(PORTRAIT, centred(style.portrait, style.portrait)))
    identity_w = style.portrait
    if collapse < NO_NAME:
        plate_w = name_plate_width(style, measure_name(model.name))
        if device_scale > 0:
            plate_w = snap_up(plate_w, device_scale)
        plate_x = x + style.portrait - style.name_tuck
        blocks.append(Block(NAME, QRectF(plate_x, top(style.name_h),
                                         plate_w, style.name_h)))
        identity_w = style.portrait - style.name_tuck + plate_w
    advance(identity_w)

    tools = tool_kinds(model)
    for kind in tools:
        blocks.append(Block(kind, centred(style.block, style.block)))
        advance(style.block)

    def separator() -> None:
        nonlocal x
        x += style.sep_margin
        blocks.append(Block(SEPARATOR, centred(style.sep_w, style.sep_h)))
        advance(style.sep_w, style.sep_margin)

    if tools:
        separator()

    for number in visible_keysets(model, collapse):
        blocks.append(Block(KEYSET, centred(style.block, style.block), number))
        advance(style.block)
    if model.show_add:
        blocks.append(Block(ADD, centred(style.block, style.block)))
        advance(style.block)

    separator()
    # The web panel group, between the keysets and Enable with a separator
    # of its own; with nothing in it, neither is drawn.
    web = model.web if collapse < NO_WEB else ()
    for emblem in web:
        blocks.append(Block(web_kind(emblem.site), centred(style.block, style.block)))
        advance(style.block)
    if web:
        separator()
    blocks.append(Block(ENABLE, centred(style.block, style.block)))
    x += style.block

    return StripLayout(tuple(blocks), x, h, collapse)


def layout_column(model: StripModel, style: StripStyle, collapse: int = FULL,
                  device_scale: float = 0.0) -> StripLayout:
    """The vertical strip: the row's blocks top to bottom, in the row's
    order, each centred across a column as wide as the row is tall. The
    name plate is never drawn (its narrow form: the portrait alone, the
    name in the counters), so a column is at least NO_NAME. Separators lie
    across. Home and Enable are in every form."""
    collapse = max(collapse, NO_NAME)
    w = style.height
    blocks: list[Block] = []
    y = 0.0

    def left(width: float) -> float:
        x = (w - width) / 2.0
        return snap(x, device_scale) if device_scale > 0 and x > 0 else x

    def centred(width: float, height: float) -> QRectF:
        return QRectF(left(width), y, width, height)

    def advance(height: float, extra: float = 0.0) -> None:
        nonlocal y
        y += height + extra + style.gap

    if model.home:
        blocks.append(Block(HOME, centred(style.home, style.home)))
        advance(style.home, style.home_margin)

    blocks.append(Block(PORTRAIT, centred(style.portrait, style.portrait)))
    advance(style.portrait)

    tools = tool_kinds(model)
    for kind in tools:
        blocks.append(Block(kind, centred(style.block, style.block)))
        advance(style.block)

    def separator() -> None:
        nonlocal y
        y += style.sep_margin
        blocks.append(Block(SEPARATOR, centred(style.sep_h, style.sep_w)))
        advance(style.sep_w, style.sep_margin)

    if tools:
        separator()

    for number in visible_keysets(model, collapse):
        blocks.append(Block(KEYSET, centred(style.block, style.block), number))
        advance(style.block)
    if model.show_add:
        blocks.append(Block(ADD, centred(style.block, style.block)))
        advance(style.block)

    separator()
    web = model.web if collapse < NO_WEB else ()
    for emblem in web:
        blocks.append(Block(web_kind(emblem.site), centred(style.block, style.block)))
        advance(style.block)
    if web:
        separator()
    blocks.append(Block(ENABLE, centred(style.block, style.block)))
    y += style.block

    return StripLayout(tuple(blocks), w, y, collapse, vertical=True)


def fit_strip(model: StripModel, style: StripStyle,
              measure_name: Callable[[str], float],
              client_width: float | None,
              device_scale: float = 0.0, vertical: bool = False,
              client_height: float | None = None) -> StripLayout:
    """The widest layout that fits the game window's client width. With no
    width to fit (None) the strip is laid out in full. A column fits the
    client HEIGHT instead, its grip and handle included: the web group goes
    first, then the keysets but the active one; Home and Enable stay."""
    if vertical:
        result = layout_column(model, style, NO_NAME, device_scale)
        if client_height is None:
            return result
        limit = client_height - CLIENT_MARGIN - column_tail(style, device_scale)
        for collapse in (NO_WEB, ACTIVE_SET_ONLY):
            if result.height <= limit:
                break
            result = layout_column(model, style, collapse, device_scale)
        return result
    result = layout_strip(model, style, measure_name, FULL, device_scale)
    if client_width is None:
        return result
    limit = client_width - CLIENT_MARGIN
    for collapse in (NO_NAME, NO_WEB, ACTIVE_SET_ONLY):
        if result.width <= limit:
            break
        result = layout_strip(model, style, measure_name, collapse, device_scale)
    return result
