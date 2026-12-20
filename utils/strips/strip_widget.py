"""The painted strip: one row of blocks for one game window.

The widget only paints a StripModel and reports what was pressed. It keeps
no toon state of its own, takes no focus and has no background, so it can
sit in a translucent, click-through surface.
"""
from __future__ import annotations

import time

import shiboken6
from PySide6.QtCore import (QAbstractAnimation, QEvent, QObject, QPointF, QRect,
                            QRectF, QSize, Qt, QTimer, Signal, QVariantAnimation)
from PySide6.QtGui import QColor, QCursor, QPainter, QPixmap
from PySide6.QtWidgets import QSizePolicy, QToolTip, QWidget

from utils.widget_text import qt_text
from utils import settings_keys as sk
from utils.asset_paths import asset_path
from utils.strips import layout as L
from utils.strips import backdrop as B
from utils.strips import paint, tokens
from utils.strips.model import StripModel

# Room around the row for the Neon halos (3 sigma of the widest, 9 px blur)
# and for the drop shadow under every block (11 px at its longest, below).
# Kept in both looks so switching look never moves the blocks.
MARGIN = 14.0

# The blocks that dim with a disabled toon: their shadows weaken with them.
_DIMMING = (L.PORTRAIT, L.NAME, L.KEEP_ALIVE, L.CLICK_SYNC, L.INSTANT_ACTION,
            L.CHAT, L.KEYSET, L.ADD)

INSTANT_ACTION_TIP = ("Instant action: the Perform Action key is sent as a "
                      "quick tap, never held.")
CHAT_ON_TIP = "Chat on"
CHAT_OFF_TIP = "Chat off"
CHAT_PASSTHRU_TIP = "Chat off (passthru)"
CHAT_LINE_TIP = "Chat line open"

# State changes cross-fade: fills and glows in 140 ms, the dim of a disabled
# toon in 200 ms. Nothing moves, so there is nothing to animate when the
# layout itself changes; and nothing at all under reduced motion.
FADE_MS = 140
DIM_FADE_MS = 200
# A loading emblem's spinner turns once in 900 ms; it stands still under
# reduced motion.
SPIN_MS = 900

# The move grip, at the row's right end: its pill is GRIP_W wide and a block
# high, one gap after the last block. Its room is always part of the strip (showing
# it never moves the row), but while hidden nothing is painted there and it
# takes no input. It shows while the pointer is in the strip's REACH: the
# row, the grip's room, and GRIP_REACH px around them, gaps between blocks
# included. That is read from the pointer (one shared poll), not from the
# strip's own pointer events, which only come over blocks: a player going
# for the grip's spot gets it there. Once the pointer has been out of the
# reach for GRIP_LINGER_MS it fades out. A press becomes a drag after
# DRAG_THRESHOLD px of travel.
GRIP = "grip"
GRIP_W = L.GRIP_W
GRIP_REACH = 6.0
GRIP_IN_MS = 120
GRIP_OUT_MS = 200
GRIP_LINGER_MS = 300
GRIP_POLL_MS = 50
DRAG_THRESHOLD = 3.0
GRIP_TIP = "Drag to move. Double-click to put it back."

# The corner handle: a small square at the box's bottom-right corner,
# under the grip and flush with its right edge, that comes and goes with the
# grip (same reach, same fades) and takes input only while it shows.
# Dragging it scales the whole strip. It sits HANDLE_GAP under the grip;
# where that takes it below the row, the overhang counts as part of the box
# kept inside the game window. It never reaches past the grip sideways, so
# the box is no wider than the row and the grip's room (what the narrow
# collapse and the size step-down measure). HANDLE_HIT is the extra room
# round it that takes the press.
HANDLE_SIZE = L.HANDLE_SIZE
HANDLE_GAP = L.HANDLE_GAP
HANDLE_HIT = 2.0
HANDLE_TIP = "Drag to resize. Double-click for the size in Settings."


def _grip_rect_for(layout, grid, ds: float) -> QRectF:
    """The grip's pill for `layout` on `grid`, row-local design px: after a
    row, upright; under a column, turned across."""
    if layout.vertical:
        x = (layout.width - grid.block) / 2.0
        if ds > 0 and x > 0:
            x = tokens.snap(x, ds)
        return QRectF(x, layout.height + grid.gap, grid.block, tokens.snap(GRIP_W, ds))
    x = layout.width + grid.gap
    y = (layout.height - grid.block) / 2.0
    if ds > 0 and y > 0:
        y = tokens.snap(y, ds)
    return QRectF(x, y, tokens.snap(GRIP_W, ds), grid.block)


def _handle_rect_for(layout, grid, ds: float) -> QRectF:
    """The corner handle's square, row-local design px."""
    grip = _grip_rect_for(layout, grid, ds)
    size = tokens.snap(HANDLE_SIZE, ds)
    return QRectF(grip.right() - size, grip.bottom() + tokens.snap(HANDLE_GAP, ds),
                  size, size)


def _box_extent(layout, grid, ds: float) -> tuple[float, float]:
    """(width, height) of the box kept inside the game window, design px:
    the row, the grip's room, and the corner handle where it hangs below."""
    grip = _grip_rect_for(layout, grid, ds)
    return (max(layout.width, grip.right()),
            max(layout.height, _handle_rect_for(layout, grid, ds).bottom()))


class _ReachPoll(QObject):
    """One pointer read every GRIP_POLL_MS for every strip whose grip may
    come or go, however many strips there are."""

    def __init__(self) -> None:
        super().__init__()
        self._widgets: list = []
        self._cursor_fn = QCursor.pos
        self._timer = QTimer(self)
        self._timer.setInterval(GRIP_POLL_MS)
        self._timer.timeout.connect(self._tick)

    def add(self, widget) -> None:
        if widget not in self._widgets:
            self._widgets.append(widget)
        if not self._timer.isActive():
            self._timer.start()

    def discard(self, widget) -> None:
        if widget in self._widgets:
            self._widgets.remove(widget)
        if not self._widgets:
            self._timer.stop()

    def watching(self, widget) -> bool:
        return widget in self._widgets

    def _tick(self) -> None:
        try:
            pos = self._cursor_fn()
        except Exception:
            return
        for widget in list(self._widgets):
            if not shiboken6.isValid(widget):
                self.discard(widget)
                continue
            try:
                widget._grip_tick(pos)
            except RuntimeError:
                self.discard(widget)


_reach_poll: _ReachPoll | None = None


def reach_poll() -> _ReachPoll:
    global _reach_poll
    if _reach_poll is None or not shiboken6.isValid(_reach_poll):
        _reach_poll = _ReachPoll()
    return _reach_poll


def _motion_reduced() -> bool:
    try:
        from utils import motion
        return bool(motion.is_reduced())
    except Exception:
        return False


_home_icons: dict[int, QPixmap] = {}


def _home_icon(device_px: int) -> QPixmap | None:
    """The app icon, smooth-scaled once per device size."""
    device_px = max(1, int(device_px))
    hit = _home_icons.get(device_px)
    if hit is not None:
        return hit
    source = QPixmap(asset_path("multitool.png"))
    if source.isNull():
        return None
    pm = source.scaled(device_px, device_px, Qt.KeepAspectRatioByExpanding,
                       Qt.SmoothTransformation)
    _home_icons[device_px] = pm
    return pm


_emblems: dict[tuple[str, int], QPixmap] = {}


def _emblem_icon(site_id: str, device_px: int) -> QPixmap | None:
    """A web panel site's emblem, smooth-scaled once per device size."""
    from utils.webpanels.sites import is_site, site
    device_px = max(1, int(device_px))
    key = (site_id, device_px)
    hit = _emblems.get(key)
    if hit is not None:
        return hit
    if not is_site(site_id):
        return None
    source = QPixmap(asset_path(site(site_id).emblem))
    if source.isNull():
        return None
    pm = source.scaled(device_px, device_px, Qt.KeepAspectRatioByExpanding,
                       Qt.SmoothTransformation)
    if len(_emblems) > 32:
        _emblems.clear()
    _emblems[key] = pm
    return pm


class StripWidget(QWidget):
    clicked = Signal(str, int)             # block kind, keyset number (0 if none)
    context_requested = Signal(str, int)   # right-click on a block
    hover_changed = Signal(str, int)       # "" when the pointer is on no block
    grip_changed = Signal()                # the grip came or went: input, shape
    drag_started = Signal(QPointF)         # where the press was, global
    drag_moved = Signal(QPointF)           # the pointer, global
    drag_finished = Signal()
    reset_requested = Signal()             # the grip was double-clicked
    resize_started = Signal(QPointF)       # a press on the corner handle, global
    resize_moved = Signal(QPointF)         # the pointer, global
    resize_finished = Signal()
    size_reset_requested = Signal()        # the corner handle was double-clicked

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._model = StripModel()
        self._style = tokens.NEON_STYLE
        self._scale = 1.0
        # The look's metrics on this strip's device pixel grid, the painter
        # that draws with them, and the margin on the same grid.
        self._grid = self._style
        self._painter = paint.painter_for(self._style)
        self._margin = MARGIN
        # What is drawn behind the row (backdrop.py) and the solid bar's
        # opacity, 0..1.
        self._backdrop = B.NONE
        self._backdrop_opacity = sk.FLOAT_STRIP_BACKDROP_OPACITY_DEFAULT / 100.0
        self._client_width: float | None = None
        self._client_height: float | None = None
        # A column (the blocks top to bottom) rather than a row.
        self._vertical = False
        self._layout = None
        self._hover: tuple[str, int] | None = None
        self._pressed: tuple[str, int] | None = None
        self._reduced_fn = _motion_reduced
        self._fade_from: QPixmap | None = None
        self._fade = QVariantAnimation(self)
        self._fade.setStartValue(0.0)
        self._fade.setEndValue(1.0)
        self._fade.valueChanged.connect(lambda _v: self.update())
        self._fade.finished.connect(self._end_fade)
        self._spin = QVariantAnimation(self)
        self._spin.setStartValue(0.0)
        self._spin.setEndValue(360.0)
        self._spin.setDuration(SPIN_MS)
        self._spin.setLoopCount(-1)
        self._spin.valueChanged.connect(lambda _v: self._repaint_spinners())
        # The grip: how much of it shows (0 hidden .. 1), whether it is there
        # at all (painted and taking input), the pointer on it, and a press
        # on it that may become a drag.
        self._grip_opacity = 0.0
        self._grip_present = False
        self._grip_hover = False
        self._grip_press: QPointF | None = None
        self._dragging = False
        # The corner handle: the pointer on it, a press that may become a
        # resize, and the resize.
        self._handle_hover = False
        self._handle_press: QPointF | None = None
        self._resizing = False
        self._away_since: float | None = None
        self._grip_armed = False          # on screen: the reach may bring the grip
        self._cursor_fn = QCursor.pos
        self._clock = time.monotonic
        self._grip_fade = QVariantAnimation(self)
        self._grip_fade.valueChanged.connect(self._grip_fade_step)
        self._grip_fade.finished.connect(self._grip_fade_done)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAutoFillBackground(False)
        self.setFocusPolicy(Qt.NoFocus)
        self.setMouseTracking(True)
        self.setContextMenuPolicy(Qt.PreventContextMenu)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self._relayout()

    # -- inputs -------------------------------------------------------------

    def model(self) -> StripModel:
        return self._model

    def set_model(self, model: StripModel) -> None:
        if model == self._model and model.portrait is self._model.portrait:
            return
        old, old_layout = self._model, self._layout
        before = self._snapshot() if self._may_animate() else None
        self._model = model
        self._relayout()
        self._describe()
        if before is not None and self._layout.blocks == old_layout.blocks:
            self._fade_from = before
            self._fade.stop()
            self._fade.setDuration(DIM_FADE_MS if old.dimmed != model.dimmed else FADE_MS)
            self._fade.start()
        else:
            self._end_fade()
        self._sync_spinner()

    def _describe(self) -> None:
        """The strip's accessible name and description: one painted widget,
        so its tools' states are one string (no accessibility factory:
        a Python one crashes once a web view takes the focus)."""
        m = self._model

        def state(on) -> str:
            return "on" if on else "off"

        parts = []
        if m.keep_alive is not None:
            parts.append(f"Keep-Alive {state(m.keep_alive)}")
        if m.click_sync is not None:
            parts.append("Click Sync not working" if m.click_sync_failed
                         else f"Click Sync {state(m.click_sync_lit)}")
        if m.instant_action is not None:
            parts.append(f"Instant action {state(m.instant_action)}")
        if m.chat is not None:
            parts.append(CHAT_PASSTHRU_TIP if m.chat_disabled
                         else f"Chat {state(m.chat)}")
        parts.append("passthru" if m.passthru else f"keyset {m.lit_keyset}")
        if m.chat_line:
            parts.append("chat line open")
        self.setAccessibleName(f"{m.name} strip")
        self.setAccessibleDescription(", ".join(parts))

    def _line_dot_kind(self) -> str | None:
        """Where the chat line dot is drawn: the chat block in Per-toon
        mode, else the name plate, else (a strip collapsed to its portrait)
        the home block. None while no line is open."""
        m = self._model
        if not m.chat_line:
            return None
        if m.chat is not None:
            return L.CHAT
        if self._layout.find(L.NAME) is not None:
            return L.NAME
        if self._layout.find(L.HOME) is not None:
            return L.HOME
        return None

    def _inert(self, block) -> bool:
        """A block that shows but cannot be switched: chat on passthru."""
        return block.kind == L.CHAT and self._model.chat_disabled

    def set_reduced_motion_fn(self, fn) -> None:
        """Replace the reduced-motion test (tests; a host with its own rule)."""
        self._reduced_fn = fn

    def motion_reduced(self) -> bool:
        try:
            return bool(self._reduced_fn())
        except Exception:
            return False

    def is_fading(self) -> bool:
        return self._fade_from is not None

    def _may_animate(self) -> bool:
        if not self.isVisible() or self.width() <= 0:
            return False
        try:
            return not self._reduced_fn()
        except Exception:
            return True

    def _end_fade(self) -> None:
        if self._fade_from is not None:
            self._fade.stop()
            self._fade_from = None
            self.update()

    def _snapshot(self) -> QPixmap:
        """The strip as it is painted now, at device resolution."""
        dpr = self.devicePixelRatioF() or 1.0
        pm = QPixmap(max(1, int(round(self.width() * dpr))),
                     max(1, int(round(self.height() * dpr))))
        pm.setDevicePixelRatio(dpr)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        self.render_strip(p)
        p.end()
        return pm

    def style_name(self) -> str:
        return self._style.name

    def set_style(self, name: str) -> None:
        style = tokens.style_for(name)
        if style is self._style:
            return
        self._style = style
        self._relayout()

    def backdrop(self) -> str:
        return self._backdrop

    def backdrop_opacity(self) -> float:
        return self._backdrop_opacity

    def set_backdrop(self, kind: str, opacity_percent=None) -> bool:
        """What is drawn behind the row, and the solid bar's opacity in
        percent (None keeps it). True when anything changed: a solid bar
        changes what takes input, so the surface presents again."""
        kind = B.normalize(kind)
        opacity = self._backdrop_opacity
        if opacity_percent is not None:
            opacity = sk.normalize_float_strip_backdrop_opacity(opacity_percent) / 100.0
        if kind == self._backdrop and abs(opacity - self._backdrop_opacity) < 1e-6:
            return False
        self._backdrop, self._backdrop_opacity = kind, opacity
        self.update()
        return True

    def scale(self) -> float:
        return self._scale

    def set_scale(self, scale: float) -> None:
        """Multiplier on every metric. The surface passes the inverse of the
        app's UI scale so the strip is true-size on the game window."""
        scale = float(scale) if scale and scale > 0 else 1.0
        if abs(scale - self._scale) < 1e-6:
            return
        self._scale = scale
        self._relayout()

    def set_client_width(self, width: float | None) -> None:
        """Width of the game window's client area in strip design px; drives
        the narrow-window collapse. None lays the strip out in full."""
        if width == self._client_width:
            return
        self._client_width = width
        if not self._vertical:
            self._relayout()

    def set_client_height(self, height: float | None) -> None:
        """Height of the client area in strip design px: what a column
        collapses by."""
        if height == self._client_height:
            return
        self._client_height = height
        if self._vertical:
            self._relayout()

    def set_vertical(self, vertical: bool) -> bool:
        """Lay the blocks out as a column (True) or a row. Returns whether
        anything changed."""
        vertical = bool(vertical)
        if vertical == self._vertical:
            return False
        self._vertical = vertical
        self._relayout()
        return True

    def is_vertical(self) -> bool:
        return self._vertical

    # -- geometry -----------------------------------------------------------

    def strip_layout(self) -> L.StripLayout:
        return self._layout

    def device_scale(self) -> float:
        """Device pixels per design pixel: the strip's scale times the
        screen's pixel ratio."""
        return self._scale * (self.devicePixelRatioF() or 1.0)

    def _relayout(self) -> None:
        ds = self.device_scale()
        grid = tokens.snapped_style(self._style, ds)
        if grid is not self._grid or self._painter.style is not grid:
            self._grid = grid
            self._painter = paint.painter_for(grid)
        self._margin = tokens.snap(MARGIN, ds)
        self._layout = L.fit_strip(
            self._model, grid,
            lambda text: paint.measure_name(self._style, text),
            self._client_width, ds, vertical=self._vertical,
            client_height=self._client_height)
        hint = self.sizeHint()
        if self.size() != hint:
            self.setFixedSize(hint)
        self.update()
        self._sync_spinner()

    def sizeHint(self) -> QSize:
        k = self._scale
        box = self._box_row_rect()
        return QSize(int(round((box.width() + 2 * self._margin) * k)),
                     int(round((box.height() + 2 * self._margin) * k)))

    def minimumSizeHint(self) -> QSize:
        return self.sizeHint()

    def row_offset(self) -> QPointF:
        """Widget-local position of the row's top-left corner."""
        return QPointF(self._margin * self._scale, self._margin * self._scale)

    def row_size(self) -> QSize:
        """Size of the row itself (halo margins excluded), widget px."""
        k = self._scale
        return QSize(int(round(self._layout.width * k)),
                     int(round(self._layout.height * k)))

    def grip_extra(self) -> float:
        """The grip's room after the row (under a column), design px: a gap
        and the pill's short side."""
        return self._grid.gap + tokens.snap(GRIP_W, self.device_scale())

    def _grip_row_rect(self) -> QRectF:
        """The grip's pill, row-local design px."""
        return _grip_rect_for(self._layout, self._grid, self.device_scale())

    def grip_rect(self) -> QRectF:
        """The grip's pill in widget coordinates (where it is, shown or not)."""
        return self._to_widget(self._grip_row_rect())

    def box_size(self) -> QSize:
        """The row, the grip's room and the corner handle where it hangs
        below the row, widget px: what is kept inside the game window's
        client area."""
        k = self._scale
        w, h = _box_extent(self._layout, self._grid, self.device_scale())
        return QSize(int(round(w * k)), int(round(h * k)))

    def box_size_at(self, scale: float, client_width: float | None,
                    client_height: float | None = None) -> tuple[int, int, int]:
        """(box width, box height, row width), widget px, that this strip
        would have at `scale` on a client `client_width` x `client_height`
        logical px (None: laid out in full). Nothing about the strip
        changes: what a resize uses to find the size that puts the handle
        under the pointer (the blocks snap to the device grid, so sizes are
        not proportional)."""
        scale = float(scale) if scale and scale > 0 else 1.0
        ds = scale * (self.devicePixelRatioF() or 1.0)
        grid = tokens.snapped_style(self._style, ds)
        layout = L.fit_strip(
            self._model, grid, lambda text: paint.measure_name(self._style, text),
            None if client_width is None else client_width / scale, ds,
            vertical=self._vertical,
            client_height=None if client_height is None else client_height / scale)
        w, h = _box_extent(layout, grid, ds)
        return (int(round(w * scale)), int(round(h * scale)),
                int(round(layout.width * scale)))

    def _box_rect(self) -> QRectF:
        k, m = self._scale, self._margin
        w, h = _box_extent(self._layout, self._grid, self.device_scale())
        return QRectF(m * k, m * k, w * k, h * k)

    def _handle_row_rect(self) -> QRectF:
        """The corner handle's square, row-local design px."""
        return _handle_rect_for(self._layout, self._grid, self.device_scale())

    def handle_rect(self) -> QRectF:
        """The corner handle in widget coordinates (where it is, shown or
        not)."""
        return self._to_widget(self._handle_row_rect())

    def handle_hit_rect(self) -> QRectF:
        """Where a press takes the corner handle, widget px."""
        r = HANDLE_HIT * self._scale
        return self.handle_rect().adjusted(-r, -r, r, r)

    def reach_rect(self) -> QRectF:
        """Where the pointer brings and keeps the grip, widget px: the row
        and the grip's room, gaps included, and GRIP_REACH around them. No
        input is taken there for it."""
        r = GRIP_REACH * self._scale
        return self._box_rect().adjusted(-r, -r, r, r)

    def _box_row_rect(self) -> QRectF:
        """The row and the grip's room (a column and the grip's room under
        it), row-local design px."""
        if self._layout.vertical:
            return QRectF(0.0, 0.0, self._layout.width,
                          self._layout.height + self.grip_extra())
        return QRectF(0.0, 0.0, self._layout.width + self.grip_extra(),
                      self._layout.height)

    def row_box_rect(self) -> QRectF:
        """The row and the grip's room in widget coordinates (no handle
        overhang): what a background wraps."""
        return self._to_widget(self._box_row_rect())

    def backdrop_rect(self) -> QRectF | None:
        """The solid bar in widget coordinates, or None with any other
        background."""
        if self._backdrop != B.SOLID:
            return None
        return self._to_widget(B.solid_rect(self._box_row_rect(), self.device_scale()))

    def _to_widget(self, rect: QRectF) -> QRectF:
        k, m = self._scale, self._margin
        return QRectF((rect.x() + m) * k, (rect.y() + m) * k,
                      rect.width() * k, rect.height() * k)

    def block_rect(self, kind: str, number: int = 0) -> QRectF | None:
        """A block's rectangle in widget coordinates, or None."""
        block = self._layout.find(kind, number)
        return None if block is None else self._to_widget(block.rect)

    def identity_rect(self) -> QRectF:
        return self._to_widget(self._layout.identity_rect())

    def input_rects(self) -> list[QRect]:
        """Widget-local rectangles that take the pointer: the union of these
        is the surface's input region. Everything else is click-through."""
        out = []
        for b in self._layout.blocks:
            if b.kind in L.INTERACTIVE:
                out.append(self._to_widget(b.rect).toAlignedRect())
        if self._grip_present:
            out.append(self.grip_rect().toAlignedRect())
            out.append(self.handle_hit_rect().toAlignedRect())
        if B.takes_input(self._backdrop):
            # The solid bar takes the click (and nothing comes of it): the
            # player cannot see what is under it. Its corners are rounded
            # by a few px; the rectangle is close enough to point at.
            out.append(self.backdrop_rect().toAlignedRect())
        return out

    def shape_region(self):
        """What the strip paints solid, widget-local: used as the window's
        shape where there is no compositor to make the rest transparent."""
        from PySide6.QtGui import QPainterPath, QRegion
        region = QRegion()
        k, m = self._scale, self._margin
        for b in self._layout.blocks:
            rect = b.rect.translated(m, m)
            path = paint.block_path(self._grid, b.kind, rect)
            emblem = self.web_emblem(L.web_site(b.kind) or "")
            state = emblem.state if emblem is not None else None
            if emblem is not None and emblem.open:
                path = QPainterPath()
                path.addEllipse(rect.adjusted(-2.0, -2.0, 2.0, 2.0))
            if state in ("needs_you", "popped_out"):
                # The badge and its dark ring hang past the circle.
                d, out = (9.0, 2.0) if state == "needs_you" else (13.0, 4.0)
                badge = QRectF(rect.right() + out - d, rect.top() - out, d, d)
                path.addEllipse(badge.adjusted(-2.0, -2.0, 2.0, 2.0))
            region = region.united(paint.path_region(path, k))
        if self._grip_present:
            path = paint.rounded(self._grip_row_rect().translated(m, m), self._grid.radius)
            region = region.united(paint.path_region(path, k))
            path = paint.rounded(self._handle_row_rect().translated(m, m),
                                 paint.HANDLE_RADIUS)
            region = region.united(paint.path_region(path, k))
        if self._backdrop == B.SOLID:
            ds = self.device_scale()
            bar = B.solid_rect(self._box_row_rect(), ds).translated(m, m)
            path = paint.rounded(bar, B.solid_radius(self._grid, ds))
            region = region.united(paint.path_region(path, k))
        return region

    def web_emblem(self, site_id: str):
        """A site's emblem on this strip (model.WebEmblem), or None."""
        for emblem in self._model.web:
            if emblem.site == site_id:
                return emblem
        return None

    def web_state(self, site_id: str) -> str | None:
        """The look of a site's emblem on this strip, or None when the model
        has no such emblem."""
        emblem = self.web_emblem(site_id)
        return emblem.state if emblem is not None else None

    def web_open(self, site_id: str) -> bool:
        emblem = self.web_emblem(site_id)
        return bool(emblem is not None and emblem.open)

    def _hit(self, pos) -> L.Block | None:
        k = self._scale
        return self._layout.hit(pos.x() / k - self._margin,
                                pos.y() / k - self._margin)

    # -- painting -----------------------------------------------------------

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        old = self._fade_from
        if old is None or old.size() != self._snapshot_size():
            self.render_strip(p)
        else:
            # A true cross-dissolve: old * (1 - t) + new * t, built on its own
            # layer so translucent parts neither dip nor double up.
            t = float(self._fade.currentValue() or 0.0)
            frame = self._weighted(old, 1.0 - t)
            fp = QPainter(frame)
            # Plus at full opacity: with a painter opacity Qt blends the sum
            # back toward the destination and the result comes out thin.
            fp.setCompositionMode(QPainter.CompositionMode_Plus)
            fp.drawPixmap(0, 0, self._weighted(self._snapshot(), t))
            fp.end()
            p.drawPixmap(0, 0, frame)
        p.end()

    @staticmethod
    def _weighted(pixmap: QPixmap, weight: float) -> QPixmap:
        """`pixmap` scaled by `weight` in every channel, alpha included."""
        out = QPixmap(pixmap.size())
        out.setDevicePixelRatio(pixmap.devicePixelRatio())
        out.fill(Qt.transparent)
        p = QPainter(out)
        p.setOpacity(max(0.0, min(1.0, weight)))
        p.drawPixmap(0, 0, pixmap)
        p.end()
        return out

    def _snapshot_size(self) -> QSize:
        dpr = self.devicePixelRatioF() or 1.0
        return QSize(max(1, int(round(self.width() * dpr))),
                     max(1, int(round(self.height() * dpr))))

    def render_strip(self, p: QPainter) -> None:
        """Paint the strip with the painter's origin at the widget's."""
        m, s, lay, pt = self._model, self._style, self._layout, self._painter
        p.save()
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.TextAntialiasing, True)
        p.scale(self._scale, self._scale)
        p.translate(self._margin, self._margin)

        dim = m.dimmed
        tone = (tokens.css_saturate_brightness
                if dim and s.is_neon else paint.identity)
        portrait = lay.find(L.PORTRAIT)
        name = lay.find(L.NAME)

        # The background behind the whole row (none by default), under
        # everything else: blocks, halos, badges and rings all go over it.
        if self._backdrop != B.NONE:
            B.paint_backdrop(p, self._backdrop, self._backdrop_opacity, self._grid,
                             QRectF(0.0, 0.0, lay.width, lay.height),
                             self._box_row_rect(), self._grip_opacity)

        # Pass 0: the drop shadow of every block, under everything, so the
        # row reads over a bright game scene. The halos go over it.
        for b in lay.blocks:
            weak = dim and b.kind in _DIMMING
            pt.shadow(p, b.kind, self._nudged(b),
                      paint.SHADOW_DIMMED if weak else 1.0)

        # Pass 1: halos, under every block.
        for b in lay.blocks:
            if b.kind == L.HOME:
                pt.glow_home(p, b.rect, m.home_open)
            elif b.kind == L.SEPARATOR:
                pt.glow_separator(p, b.rect)
            elif b.kind in (L.KEEP_ALIVE, L.CLICK_SYNC, L.INSTANT_ACTION, L.CHAT):
                on = self._tool_on(b.kind)
                pt.glow_tool(p, b.rect, pt.tool_colour(b.kind), on, tone)
            elif b.kind == L.KEYSET:
                pt.glow_tool(p, b.rect, tokens.set_color(b.number),
                             b.number == m.lit_keyset, tone)
            elif L.web_site(b.kind):
                pt.glow_emblem(p, b.rect, self.web_open(L.web_site(b.kind)))
        pt.glow_identity(p, portrait.rect, name.rect if name else None,
                         m.accent, dim)

        # Pass 2: identity. The portrait sits on top of the plate's tucked end.
        if name is not None:
            pt.name(p, name.rect, m.name, m.accent, dim)
            if self._line_dot_kind() == L.NAME:
                pt.warning_dot(p, name.rect, tone)
        pt.portrait(p, portrait.rect, m.accent, m.species, m.portrait, dim,
                    m.portrait_frame)

        # Pass 3: tools and keysets, the part that dims with the toon.
        if dim and not s.is_neon:
            self._paint_flat_dimmed(p)
        else:
            self._paint_dimmable(p, tone)

        # Pass 4: what never dims.
        for b in lay.blocks:
            if b.kind == L.SEPARATOR:
                pt.separator(p, b.rect)
            elif b.kind == L.HOME:
                size = int(round(b.rect.width() * paint._device_scale(p)))
                pt.home(p, self._nudged(b), _home_icon(size), m.home_open,
                        not m.running)
                if self._line_dot_kind() == L.HOME:
                    pt.warning_dot(p, self._nudged(b))
            elif L.web_site(b.kind):
                # App-level, like the home block: a stopped service never dims it.
                site_id = L.web_site(b.kind)
                emblem = self.web_emblem(site_id)
                size = int(round(b.rect.width() * paint._device_scale(p)))
                pt.emblem(p, self._nudged(b), _emblem_icon(site_id, size),
                          emblem.state if emblem is not None else "ready",
                          hover=self._hover == b.key, spin=self._spin_angle(),
                          open_=bool(emblem is not None and emblem.open),
                          grey=bool(emblem is not None and emblem.grey))

        # Pass 5: the move grip and the corner handle, while they show.
        if self._grip_opacity > 0.0:
            p.save()
            p.setOpacity(p.opacity() * self._grip_opacity)
            pt.grip(p, self._grip_row_rect(), self._grip_hover or self._dragging)
            pt.resize_handle(p, self._handle_row_rect(),
                             self._handle_hover or self._resizing)
            p.restore()
        p.restore()

    # -- the loading spinner -------------------------------------------------

    def _spinning_blocks(self) -> list:
        return [b for b in self._layout.blocks
                if L.web_site(b.kind) and self.web_state(L.web_site(b.kind)) == "loading"]

    def _sync_spinner(self) -> None:
        """Turn while an emblem is loading and the strip is on screen;
        under reduced motion the spinner is drawn standing still."""
        spin = getattr(self, "_spin", None)
        if spin is None:
            return
        want = bool(self._spinning_blocks()) and self.isVisible()
        if want:
            try:
                want = not self._reduced_fn()
            except Exception:
                pass
        running = spin.state() == QAbstractAnimation.Running
        if want and not running:
            spin.start()
        elif not want and running:
            spin.stop()
            self.update()

    def is_spinning(self) -> bool:
        return self._spin.state() == QAbstractAnimation.Running

    def _spin_angle(self) -> float:
        if self._spin.state() != QAbstractAnimation.Running:
            return 0.0
        return float(self._spin.currentValue() or 0.0)

    def _repaint_spinners(self) -> None:
        for b in self._spinning_blocks():
            self.update(self._to_widget(b.rect).toAlignedRect().adjusted(-2, -2, 2, 2))

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._sync_spinner()
        self._sync_reach_poll()

    def hideEvent(self, event) -> None:
        super().hideEvent(event)
        self._sync_spinner()
        if self._grip_press is not None or self._dragging:
            dragged, self._dragging, self._grip_press = self._dragging, False, None
            if dragged:
                self.drag_finished.emit()
        if self._handle_press is not None or self._resizing:
            resized, self._resizing, self._handle_press = self._resizing, False, None
            if resized:
                self.resize_finished.emit()
        self.hide_grip(animate=False)
        self._sync_reach_poll()

    def _nudged(self, block: L.Block) -> QRectF:
        """A pressed block sits one pixel lower (a whole device pixel)."""
        if self._pressed == block.key:
            return block.rect.translated(
                0.0, tokens.snap(1.0, self.device_scale()))
        return block.rect

    def _paint_dimmable(self, p: QPainter, tone) -> None:
        m, pt = self._model, self._painter
        for b in self._layout.blocks:
            hover = self._hover == b.key
            if b.kind in (L.KEEP_ALIVE, L.INSTANT_ACTION):
                pt.tool(p, self._nudged(b), b.kind, self._tool_on(b.kind), tone, hover)
            elif b.kind == L.CHAT:
                if m.chat_disabled:
                    p.save()
                    p.setOpacity(p.opacity() * tokens.FLAT_DIM_OPACITY)
                    pt.tool(p, b.rect, b.kind, False, tone, False)
                    p.restore()
                else:
                    pt.tool(p, self._nudged(b), b.kind, m.chat_lit, tone, hover)
                if m.chat_line:
                    pt.warning_dot(p, self._nudged(b), tone)
            elif b.kind == L.CLICK_SYNC:
                pt.tool(p, self._nudged(b), b.kind, m.click_sync_lit, tone, hover)
                if m.click_sync_failed:
                    pt.warning_dot(p, self._nudged(b), tone)
            elif b.kind == L.KEYSET:
                pt.keyset(p, self._nudged(b), b.number, b.number == m.lit_keyset,
                          tone, hover)
            elif b.kind == L.ADD:
                pt.add(p, self._nudged(b), m.hidden_sets, tone, hover)

    def _paint_flat_dimmed(self, p: QPainter) -> None:
        """Flat dims the group as a whole (42% opacity), so it is painted
        to a layer first: a ring over a fill must fade as one thing."""
        k = self._scale
        # Device pixels per widget pixel, whatever scales the painter.
        unit = paint._device_scale(p) / k
        layer = QPixmap(max(1, int(round(self.width() * unit))),
                        max(1, int(round(self.height() * unit))))
        layer.setDevicePixelRatio(unit)
        layer.fill(Qt.transparent)
        lp = QPainter(layer)
        lp.setRenderHint(QPainter.Antialiasing, True)
        lp.setRenderHint(QPainter.TextAntialiasing, True)
        lp.scale(k, k)
        lp.translate(self._margin, self._margin)
        self._paint_dimmable(lp, paint.identity)
        lp.end()
        p.save()
        p.translate(-self._margin, -self._margin)
        p.scale(1.0 / k, 1.0 / k)
        p.setOpacity(p.opacity() * tokens.FLAT_DIM_OPACITY)
        p.drawPixmap(QPointF(0.0, 0.0), layer)
        p.restore()

    # -- pointer ------------------------------------------------------------

    def _set_hover(self, key: tuple[str, int] | None) -> None:
        if key == self._hover:
            return
        self._hover = key
        clickable = key is not None and key[0] not in (L.PORTRAIT, L.NAME)
        self.setCursor(Qt.PointingHandCursor if clickable else Qt.ArrowCursor)
        self.hover_changed.emit(*(key or ("", 0)))
        self.update()

    def mouseMoveEvent(self, event) -> None:
        if self._grip_press is not None:
            self._grip_drag_move(event)
            return
        if self._handle_press is not None:
            self._handle_drag_move(event)
            return
        self.show_grip()                    # the pointer is on the strip
        on_grip = self.on_grip(event.position())
        if on_grip != self._grip_hover:
            self._grip_hover = on_grip
            self.update(self.grip_rect().toAlignedRect().adjusted(-2, -2, 2, 2))
        on_handle = not on_grip and self.on_handle(event.position())
        if on_handle != self._handle_hover:
            self._handle_hover = on_handle
            self.update(self.handle_hit_rect().toAlignedRect().adjusted(-2, -2, 2, 2))
        if on_grip or on_handle:
            if self._hover is not None:
                self._set_hover(None)
            self.setCursor(Qt.OpenHandCursor if on_grip else Qt.SizeFDiagCursor)
            return
        block = self._hit(event.position())
        self._set_hover(block.key if block and not self._inert(block) else None)

    def enterEvent(self, event) -> None:
        self.show_grip()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._set_hover(None)
        if self._grip_hover and self._grip_press is None:
            self._grip_hover = False
            self.update()
        if self._handle_hover and self._handle_press is None:
            self._handle_hover = False
            self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton and self.on_grip(event.position()):
            self._grip_press = QPointF(event.globalPosition())
            self._dragging = False
            event.accept()
            return
        if event.button() == Qt.LeftButton and self.on_handle(event.position()):
            self._handle_press = QPointF(event.globalPosition())
            self._resizing = False
            event.accept()
            return
        block = self._hit(event.position())
        if block is None:
            event.ignore()
            return
        if event.button() == Qt.LeftButton:
            if not self._inert(block):      # taken, so it does not reach the game
                self._pressed = block.key
                self.update()
        elif event.button() == Qt.RightButton:
            self.context_requested.emit(block.kind, block.number)
        event.accept()

    def mouseDoubleClickEvent(self, event) -> None:
        if event.button() == Qt.LeftButton and self.on_grip(event.position()):
            self._grip_press = None
            self._dragging = False
            self.reset_requested.emit()
            event.accept()
            return
        if event.button() == Qt.LeftButton and self.on_handle(event.position()):
            self._handle_press = None
            self._resizing = False
            self.size_reset_requested.emit()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() != Qt.LeftButton:
            return
        if self._grip_press is not None:
            dragged, self._dragging = self._dragging, False
            self._grip_press = None
            self.setCursor(Qt.OpenHandCursor if self.on_grip(event.position())
                           else Qt.ArrowCursor)
            self.update()
            if dragged:
                self.drag_finished.emit()
            return
        if self._handle_press is not None:
            resized, self._resizing = self._resizing, False
            self._handle_press = None
            self.setCursor(Qt.SizeFDiagCursor if self.on_handle(event.position())
                           else Qt.ArrowCursor)
            self.update()
            if resized:
                self.resize_finished.emit()
            return
        pressed, self._pressed = self._pressed, None
        self.update()
        block = self._hit(event.position())
        if pressed is not None and block is not None and block.key == pressed:
            self.clicked.emit(block.kind, block.number)

    def event(self, event) -> bool:
        if event.type() == getattr(QEvent, "DevicePixelRatioChange", None):
            self._relayout()        # another screen: another pixel grid
        if event.type() == QEvent.ToolTip:
            on_handle = self.on_handle(QPointF(event.pos()))
            if self.on_grip(QPointF(event.pos())) or on_handle:
                busy = self._dragging or self._resizing
                text = "" if busy else (HANDLE_TIP if on_handle else GRIP_TIP)
                if text:
                    QToolTip.showText(event.globalPos(), qt_text(text), self)
                else:
                    QToolTip.hideText()
                return True
            block = self._hit(event.pos())
            text = self.tooltip_for(block) if block else ""
            if text:
                QToolTip.showText(event.globalPos(), qt_text(text), self)
            else:
                QToolTip.hideText()
            return True
        return super().event(event)

    # -- the move grip ---------------------------------------------------------

    def grip_shown(self) -> bool:
        """True while the grip is there: painted (fading or not) and taking
        input."""
        return self._grip_present

    def grip_opacity(self) -> float:
        return self._grip_opacity

    def is_dragging(self) -> bool:
        return self._dragging

    def on_grip(self, pos) -> bool:
        """A widget-local point on the grip, while the grip is there."""
        return self._grip_present and self.grip_rect().contains(QPointF(pos))

    def on_handle(self, pos) -> bool:
        """A widget-local point on the corner handle, while it is there."""
        return (self._grip_present and not self.grip_rect().contains(QPointF(pos))
                and self.handle_hit_rect().contains(QPointF(pos)))

    def is_resizing(self) -> bool:
        return self._resizing

    def set_cursor_fn(self, fn) -> None:
        """Replace where the pointer is read from (tests)."""
        self._cursor_fn = fn

    def set_clock(self, fn) -> None:
        """Replace the clock the grip's linger is timed with (tests)."""
        self._clock = fn

    def set_grip_armed(self, armed: bool) -> None:
        """The strip is on screen (its surface presents it): the pointer in
        its reach brings the grip. Not armed, only the strip's own pointer
        events do (a strip outside a surface, in tests)."""
        self._grip_armed = bool(armed)
        self._sync_reach_poll()

    def grip_armed(self) -> bool:
        return self._grip_armed

    def _sync_reach_poll(self) -> None:
        poll = reach_poll()
        if (self._grip_armed and self.isVisible()) or self._grip_present:
            poll.add(self)
        else:
            poll.discard(self)

    def show_grip(self) -> None:
        """The pointer is on the strip: the grip comes (or stays)."""
        self._away_since = None
        if self._grip_present and (self._grip_fade.state() != QAbstractAnimation.Running
                                   or self._grip_fade.endValue() == 1.0):
            return
        if not self._grip_present:
            self._grip_present = True
            self._sync_reach_poll()
            self.grip_changed.emit()
        self._fade_grip_to(1.0, GRIP_IN_MS)

    def hide_grip(self, animate: bool = True) -> None:
        """The pointer has left the strip and the grip: it fades out, and
        takes no input once gone."""
        self._away_since = None
        if not self._grip_present:
            return
        if animate:
            self._fade_grip_to(0.0, GRIP_OUT_MS)
        else:
            self._grip_fade.stop()
            self._grip_opacity = 0.0
            self._grip_fade_done()

    def _fade_grip_to(self, target: float, ms: int) -> None:
        self._grip_fade.stop()
        if self.motion_reduced() or not self.isVisible():
            self._grip_opacity = target
            self.update()
            self._grip_fade_done()
            return
        self._grip_fade.setStartValue(float(self._grip_opacity))
        self._grip_fade.setEndValue(float(target))
        self._grip_fade.setDuration(int(ms * abs(target - self._grip_opacity)) or 1)
        self._grip_fade.start()

    def _grip_fade_step(self, value) -> None:
        self._grip_opacity = float(value)
        if self._backdrop == B.SHADOW:
            self.update()       # the row's shadow reaches over the grip's room
        else:
            both = self.grip_rect().united(self.handle_rect())
            self.update(both.toAlignedRect().adjusted(-14, -14, 14, 14))

    def _grip_fade_done(self) -> None:
        if (self._grip_opacity <= 0.0 and self._grip_present and not self._dragging
                and not self._resizing):
            self._grip_present = False
            self._grip_hover = False
            self._handle_hover = False
            self._sync_reach_poll()
            self.update()
            self.grip_changed.emit()

    def _grip_tick(self, pos=None) -> None:
        """Is the pointer (global, logical; read here when None) in the
        strip's reach? Read from the pointer, not from the strip's pointer
        events: those come only over blocks (the gaps and the hidden grip
        take no input), and the Windows and macOS input arbiters do not
        always send a leave."""
        if (self._dragging or self._grip_press is not None
                or self._resizing or self._handle_press is not None):
            self._away_since = None
            return
        try:
            here = self.mapFromGlobal(pos if pos is not None else self._cursor_fn())
        except Exception:
            return
        if self.reach_rect().contains(QPointF(here)):
            self._away_since = None
            if self._grip_armed and self.isVisible():
                self.show_grip()
            return
        if not self._grip_present:
            return
        now = self._clock()
        if self._away_since is None:
            self._away_since = now
        elif (now - self._away_since) * 1000.0 >= GRIP_LINGER_MS:
            self.hide_grip()

    def _grip_drag_move(self, event) -> None:
        if not self._dragging:
            travel = QPointF(event.globalPosition()) - self._grip_press
            if max(abs(travel.x()), abs(travel.y())) <= DRAG_THRESHOLD:
                return
            self._dragging = True
            self.setCursor(Qt.ClosedHandCursor)
            QToolTip.hideText()
            self.update()
            self.drag_started.emit(QPointF(self._grip_press))
        self.drag_moved.emit(QPointF(event.globalPosition()))

    def _handle_drag_move(self, event) -> None:
        if not self._resizing:
            travel = QPointF(event.globalPosition()) - self._handle_press
            if max(abs(travel.x()), abs(travel.y())) <= DRAG_THRESHOLD:
                return
            self._resizing = True
            self.setCursor(Qt.SizeFDiagCursor)
            QToolTip.hideText()
            self.update()
            self.resize_started.emit(QPointF(self._handle_press))
        self.resize_moved.emit(QPointF(event.globalPosition()))

    def _tool_on(self, kind: str) -> bool:
        """Whether a tool block is drawn lit."""
        m = self._model
        if kind == L.KEEP_ALIVE:
            return bool(m.keep_alive)
        if kind == L.INSTANT_ACTION:
            return bool(m.instant_action)
        if kind == L.CHAT:
            return m.chat_lit
        return m.click_sync_lit

    def tooltip_for(self, block: L.Block) -> str:
        m = self._model
        if block.kind == L.KEEP_ALIVE:
            return "Keep-Alive"
        if block.kind == L.INSTANT_ACTION:
            note = m.instant_action_note
            return f"{INSTANT_ACTION_TIP} {note}" if note else INSTANT_ACTION_TIP
        line = block.kind == self._line_dot_kind()
        if block.kind == L.CHAT:
            tip = (CHAT_PASSTHRU_TIP if m.chat_disabled
                   else CHAT_ON_TIP if m.chat else CHAT_OFF_TIP)
            return f"{tip}\n{CHAT_LINE_TIP}" if line else tip
        if block.kind == L.NAME and line:
            return CHAT_LINE_TIP
        if block.kind == L.CLICK_SYNC:
            if m.click_sync_state == "error":
                return f"Click Sync: {m.click_sync_error or 'not working'}"
            if m.click_sync_state == "armed":
                return "Click Sync: waiting for a second toon"
            return "Click Sync"
        if block.kind == L.KEYSET:
            if block.number == m.lit_keyset:
                return (f"Keyset {block.number} · click again for passthru (moves only in"
                        " its own window) · right-click for options")
            if m.passthru:
                return f"Passthru · click for keyset {block.number} · right-click for options"
            return f"Keyset {block.number} · right-click for options"
        if block.kind == L.ADD:
            return ("Show a hidden keyset or add one" if m.hidden_sets
                    else "Add keyset")
        if block.kind == L.HOME:
            return f"MultiTool\n{CHAT_LINE_TIP}" if line else "MultiTool"
        site_id = L.web_site(block.kind)
        if site_id:
            from utils.webpanels.state import tooltip
            return tooltip(site_id, self.web_state(site_id) or "ready")
        return ""
