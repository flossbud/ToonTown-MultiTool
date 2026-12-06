"""The top-level window that carries one strip over one game window.

Translucent, frameless, never focused, click-through outside the strip's
blocks. It never chases its game window: the follower tells it where to be
once the window has come to rest, and conceals it the moment the window
moves. Concealing is opacity 0 with an empty input region, not an unmap: a
remap would drop the tie to the game window and land on top of the stack.
"""
from __future__ import annotations

import math
import os

from PySide6.QtCore import (QEasingCurve, QPoint, QPointF, QRect, QRectF, QSize, Qt,
                            QTimer, QVariantAnimation, Signal)
from PySide6.QtGui import QRegion
from PySide6.QtWidgets import QWidget

from utils import settings_keys, ui_scale
from utils.overlay.backend import OverlayBackend, get_overlay_backend
from utils.overlay.region import controls_region
from utils.strips.attach import AttachStrategy, pick_attach_strategy
from utils.strips.model import StripModel
from utils.strips.strip_widget import StripWidget
from utils.strips import layout as L
from utils.strips import position as P
from utils.strips.position import ANCHOR_INSET  # noqa: F401  (re-exported)


def strip_scale(environ=os.environ, size: str | None = None) -> float:
    """What to multiply strip metrics by: the inverse of the UI scale the
    app shrank itself by, so a strip is true-size on the game window, times
    the factor of the strip size the user picked (`size`, a FLOAT_STRIP_SIZE
    value; None for no factor). Everything that hangs off a strip takes its
    scale from the strip, so this is the one place the two meet."""
    factor = 1.0 if size is None else settings_keys.float_strip_size_factor(size)
    try:
        active = float(environ.get(ui_scale.ENV_ACTIVE, "") or 1.0)
    except ValueError:
        return factor
    return (1.0 / active if 0.3 <= active <= 3.0 else 1.0) * factor


# A double-click on the grip slides the strip back to its default place.
RESET_SLIDE_MS = 150


def strip_origin(client: QRect, row: QSize, row_offset, scale: float,
                 box: QSize | None = None, place: P.Place | None = None) -> QPoint:
    """Top-left of the surface for its strip's place on the client area.

    The default (`place` None): the ROW centred on the client area with its
    top edge ANCHOR_INSET inside it. A moved place: fractions of the free
    travel (utils/strips/position.py). Either way the BOX (the row and the
    move grip's room on its right; the row alone when `box` is None) stays
    inside the client area. All Qt logical px. Keep the row's edges on
    pixels: an odd row width may leave its centre half a pixel from the
    client's centre. Halo/surface bounds do not decide placement.
    """
    box = box if box is not None else row
    x, y = P.box_origin(client, row.width(), box.width(), box.height(), scale, place)
    return QPoint(int(round(x - row_offset.x())), int(round(y - row_offset.y())))


class StripSurface(QWidget):
    # For whatever hangs off a strip (counters, menus): it is on show or not,
    # and it has moved or changed size.
    presentation_changed = Signal(bool)
    geometry_applied = Signal()
    scale_changing = Signal()     # dismiss popovers/capture before a preset step
    # The player is dragging the strip by its grip (True), or let go (False).
    # What hangs off a strip closes or hides for the drag, as for a moving
    # game window, and anchors to the new place afterwards.
    dragging_changed = Signal(bool)
    # The player moved the strip (a drag step or the reset slide), as
    # opposed to its game window moving: gated platforms re-gate at once.
    moved_by_player = Signal()
    # The player is done placing it (a drag let go, a reset finished): where
    # it is now is worth keeping (place_on_client()).
    place_settled = Signal()
    # The player let go of the corner handle at this size factor, or
    # double-clicked it (back to the size in Settings).
    resized_by_player = Signal(float)
    size_reset_requested = Signal()

    # Read by the macOS backend when it picks a window level: anything that
    # is not the cluster's type gets the floating panel level.
    WM_WINDOW_TYPE = "strip"

    def __init__(self, strategy: AttachStrategy | None = None,
                 backend: OverlayBackend | None = None,
                 scale: float | None = None) -> None:
        super().__init__(None)       # parentless: its own top-level window
        self._strategy = strategy if strategy is not None else pick_attach_strategy()
        self._backend = backend if backend is not None else get_overlay_backend()
        self.setWindowFlags(self._strategy.window_flags())
        self.setWindowTitle("TTMT strip")
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WA_DeleteOnClose, False)
        self.setAttribute(Qt.WA_ContentsMarginsRespectsSafeArea, False)
        self.setFocusPolicy(Qt.NoFocus)

        self.strip = StripWidget(self)
        self.strip.move(0, 0)
        self.strip.set_scale(strip_scale() if scale is None else scale)
        # The size: the largest factor it may be drawn at and the true-size
        # base scale (None: a fixed scale), and the factor it is drawn at
        # (a narrow game window may step it down).
        self._size_policy: tuple[float, float] | None = None
        self._effective: float | None = None
        self._sizing = False
        # A resize by the corner handle: (base, the fixed point, the box's
        # corner, the grab offset, the top-left kept for a moved strip).
        self._resize: tuple | None = None

        self._game_wid: str | None = None
        self._client: tuple | None = None      # native client rect, if placed
        self._prepared = False
        self._attached = False                 # tied to the game, this map
        self._concealed = True                 # the follower's wish
        self._user_hidden = False
        self._covered = False                  # gate: nothing may show
        self._visible: QRegion | None = None   # gate: strip-local mask
        self._shown = False
        # Where the player put the strip (None: the default, top centre), and
        # the drag that is moving it: the box's top-left and the pointer, both
        # global, when the drag began.
        self._place: P.Place | None = None
        self._drag: tuple[QPointF, QPointF] | None = None
        self.strip.grip_changed.connect(self._present)
        self.strip.drag_started.connect(self._drag_started)
        self.strip.drag_moved.connect(self._drag_moved)
        self.strip.drag_finished.connect(self._drag_finished)
        self.strip.reset_requested.connect(self.reset_place)
        self.strip.resize_started.connect(self._resize_started)
        self.strip.resize_moved.connect(self._resize_moved)
        self.strip.resize_finished.connect(self._resize_finished)
        self.strip.size_reset_requested.connect(self.size_reset_requested)
        self._slide = QVariantAnimation(self)
        self._slide.setDuration(RESET_SLIDE_MS)
        self._slide.setEasingCurve(QEasingCurve.OutCubic)
        self._slide.valueChanged.connect(self._slide_step)
        self._slide.finished.connect(self._slide_done)
        self._slide_from: P.Place | None = None
        self._slide_to: P.Place | None = None
        self.resize(self.strip.sizeHint())

    # -- what it shows ------------------------------------------------------

    def set_model(self, model: StripModel) -> None:
        current = self.strip.model()
        if model == current and model.portrait is current.portrait:
            return                 # nothing to repaint, resize or re-shape
        self.strip.set_model(model)
        self._fit()

    def set_style(self, name: str) -> None:
        self.strip.set_style(name)
        self._fit()

    def set_backdrop(self, kind: str, opacity_percent=None) -> None:
        """What is drawn behind the row. The solid bar takes input where it
        is (and is part of the window's shape with no compositor), so the
        surface presents again: the input region and shape are rebuilt from
        the strip on every attach strategy."""
        if self.strip.set_backdrop(kind, opacity_percent):
            self._present()

    def set_scale(self, scale: float) -> None:
        """A new strip size: same place on the game window, larger or
        smaller around the row's centre."""
        self._size_policy = None
        self._effective = None
        self.strip.set_scale(scale)
        self._fit()

    def set_size_policy(self, maximum, base_scale: float) -> None:
        """The size picked (a preset name, or a factor: a size dragged on a
        strip) is a maximum; a narrow client may use a lower preset."""
        if isinstance(maximum, str):
            maximum = settings_keys.float_strip_size_factor(maximum)
        policy = (float(maximum), float(base_scale))
        if policy == self._size_policy:
            return
        self._size_policy = policy
        if self._effective is None:
            self._effective = policy[0]
        if self._client is None:
            self._set_effective_scale(policy[0], policy[1] * policy[0])
        self._fit()

    def size_factor(self) -> float | None:
        """The factor the strip is drawn at now (None: a fixed scale)."""
        return self._effective

    @staticmethod
    def size_label(factor: float | None) -> str:
        """A factor as the log names it: a preset, or custom:<factor>."""
        if factor is None:
            return "None"
        for name, f in settings_keys.FLOAT_STRIP_SIZE_FACTORS.items():
            if abs(f - factor) < 1e-6:
                return name
        return f"custom:{factor:.3g}"

    def _set_effective_scale(self, factor: float, scale: float, quiet: bool = False) -> None:
        if abs(self.strip.scale() - scale) < 1e-6:
            self._effective = factor
            return
        previous = self._effective
        self._sizing = True
        try:
            self.scale_changing.emit()
            self.strip.set_scale(scale)
            self._effective = factor
        finally:
            self._sizing = False
        if not quiet:
            print(f"[Strips] window={self._game_wid} size {self.size_label(previous)}"
                  f" -> {self.size_label(factor)}", flush=True)

    def _fit(self) -> None:
        """The strip changed size: keep it centred where it was placed."""
        if self._client is not None:
            self._apply_geometry()
        elif self.size() != self.strip.size():
            self.resize(self.strip.size())
        self._present()

    # -- where it is --------------------------------------------------------

    def game_window(self) -> str | None:
        return self._game_wid

    def set_game_window(self, wid: str | None) -> None:
        wid = str(wid) if wid else None
        if wid == self._game_wid:
            return
        self._game_wid = wid
        if wid is not None and self._attached:
            self._reassert()

    def is_presented(self) -> bool:
        """True while the strip is really on show (not concealed, not
        covered, tied to its window)."""
        return self._shown

    def place(self, client_native) -> None:
        """Put the strip on a game window that has come to rest. `client`
        is its client rectangle in the platform's native units."""
        self._client = tuple(client_native)
        self._apply_geometry()
        self._concealed = False
        if not self.isVisible():
            self._map()
        else:
            self._present()

    def conceal(self) -> None:
        """The window is moving, minimized or gone: show nothing, take no
        input, stay mapped."""
        self._concealed = True
        self._present()

    def set_user_hidden(self, hidden: bool) -> None:
        """User suppression composes with movement, coverage and attachment."""
        if self._user_hidden != bool(hidden):
            self._user_hidden = bool(hidden)
            self._present()

    def client_logical(self) -> QRect | None:
        if self._client is None:
            return None
        return self._strategy.rect_to_logical(self._client)

    def _apply_geometry(self) -> None:
        if self._sizing:
            return
        client = self.client_logical()
        if client is None:
            return
        vertical = self.strip.is_vertical()
        if self._size_policy is not None and self._resize is None:
            maximum, base = self._size_policy
            factor = L.fitted_factor(self.strip.model(), self.strip.style_name(), maximum,
                                     self._effective,
                                     client.height() if vertical else client.width(), base,
                                     self.devicePixelRatioF() or 1.0, vertical)
            self._set_effective_scale(factor, base * factor)
        k = self.strip.scale()
        # The client in strip design px decides the collapse: its width a
        # row's, its height a column's.
        self.strip.set_client_width(client.width() / k)
        self.strip.set_client_height(client.height() / k)
        size = self.strip.sizeHint()
        # The offset stays fractional: rounding it first would shift a
        # scaled strip by a pixel.
        origin = strip_origin(client, self.strip.row_size(),
                              self.strip.row_offset(), k,
                              self.strip.box_size(), self._place)
        target = QRect(origin, size)
        if target != self.geometry():
            self.setGeometry(target)
        self.geometry_applied.emit()

    # -- moved by the player ------------------------------------------------

    def place_on_client(self) -> P.Place | None:
        """Where the player put the strip (None: the default place)."""
        return self._place

    def set_place(self, place: P.Place | None) -> None:
        self._slide.stop()
        self._place = None if place is None else P.Place(*place)
        self._apply_geometry()

    def reset_place(self) -> None:
        """Back to the default place, top centre, as a row: a 150 ms slide,
        or at once under reduced motion, while hidden, or with no game
        window. A column first turns into a row where it stands."""
        client = self.client_logical()
        if self._drag is not None:
            return
        if self.strip.is_vertical():
            self.set_vertical(False)
        if self._place is None:
            return
        if self.strip.motion_reduced() or client is None or not self.is_presented():
            self.set_place(None)
            self.moved_by_player.emit()
            self.place_settled.emit()
            return
        box = self.strip.box_size()
        x, y = P.box_origin(client, self.strip.row_size().width(), box.width(),
                            box.height(), self.strip.scale(), self._place)
        self._slide_from = P.place_for(client, box.width(), box.height(), x, y)
        self._slide_to = P.default_place(client, self.strip.row_size().width(),
                                         box.width(), box.height(), self.strip.scale())
        self._slide.stop()
        self._slide.setStartValue(0.0)
        self._slide.setEndValue(1.0)
        self._slide.start()

    def is_sliding(self) -> bool:
        return self._slide.state() == QVariantAnimation.Running

    def _slide_step(self, t) -> None:
        a, b = self._slide_from, self._slide_to
        if a is None or b is None or self._drag is not None:
            return
        t = float(t)
        self._place = P.Place(a.fx + (b.fx - a.fx) * t, a.fy + (b.fy - a.fy) * t)
        self._apply_geometry()
        self.moved_by_player.emit()

    def _slide_done(self) -> None:
        if self._drag is not None or self._slide_to is None:
            return
        self._slide_from = self._slide_to = None
        self._place = None              # exactly the default, not its fractions
        self._apply_geometry()
        self.moved_by_player.emit()
        self.place_settled.emit()

    def is_dragging(self) -> bool:
        return self._drag is not None

    def grip_global(self) -> QRect | None:
        """The grip in global logical px, while it shows."""
        if not self.strip.grip_shown():
            return None
        local = self.strip.grip_rect().toAlignedRect()
        return QRect(self.strip.mapToGlobal(local.topLeft()), local.size())

    def box_rect(self) -> QRect:
        """The row and the grip's room, global logical px."""
        off = self.strip.row_offset()
        top_left = self.pos() + QPoint(int(round(off.x())), int(round(off.y())))
        return QRect(top_left, self.strip.box_size())

    def _drag_started(self, press: QPointF) -> None:
        if self.client_logical() is None:
            return
        if self.is_sliding():
            self._slide.stop()          # the strip stays where the slide had it
            self._slide_from = self._slide_to = None
        off = self.strip.row_offset()
        box = QPointF(self.pos()) + off
        self._drag = (box, QPointF(press))
        self.dragging_changed.emit(True)

    def _drag_moved(self, pointer: QPointF) -> None:
        """The box follows the pointer 1:1, kept inside the client area.
        Near the left or right edge it turns into a column, and back."""
        client = self.client_logical()
        if self._drag is None or client is None:
            return
        pointer = QPointF(pointer)
        vertical = self.strip.is_vertical()
        if P.column_wanted(vertical, client, pointer.x(), pointer.y()) != vertical:
            self._turn(not vertical, pointer)
            return
        box, press = self._drag
        want = box + (pointer - press)
        size = self.strip.box_size()
        self._place = P.place_for(client, size.width(), size.height(), want.x(), want.y())
        self._apply_geometry()
        self.moved_by_player.emit()

    # -- a row or a column ---------------------------------------------------

    def is_vertical(self) -> bool:
        return self.strip.is_vertical()

    def set_vertical(self, vertical: bool) -> None:
        """Lay the strip out as a column or a row where it stands (its place
        kept as fractions, re-clamped for the new box)."""
        if self.strip.set_vertical(vertical):
            self._fit()

    def _turn(self, vertical: bool, pointer: QPointF) -> None:
        """Mid-drag: the strip turns under the hand, its grip (a row's end,
        a column's foot) brought under the pointer, and the drag goes on
        1:1 from there."""
        client = self.client_logical()
        self.strip.set_vertical(vertical)
        self._apply_geometry()                 # the size that fits this form
        size = self.strip.box_size()
        grip = self.strip.grip_rect().center() - self.strip.row_offset()
        want = pointer - grip
        self._place = P.place_for(client, size.width(), size.height(), want.x(), want.y())
        self._drag = (want, QPointF(pointer))
        self._apply_geometry()
        self._present()                        # a new shape: cut the window again
        self.moved_by_player.emit()
        print(f"[Strips] window={self._game_wid} turned "
              f"{'vertical' if vertical else 'horizontal'}", flush=True)

    def _drag_finished(self) -> None:
        if self._drag is None:
            return
        self._drag = None
        self.dragging_changed.emit(False)
        self.geometry_applied.emit()        # hangers anchor to the new place
        self.place_settled.emit()

    # -- resized by the player ---------------------------------------------

    def is_resizing(self) -> bool:
        return self._resize is not None

    def _resize_started(self, press: QPointF) -> None:
        """A drag on the corner handle: the whole strip scales so the
        handle stays under the pointer. A moved strip keeps its top-left
        where it is; one at the default place stays at the default (top
        centre), growing both ways."""
        if self.client_logical() is None or self._drag is not None:
            return
        if self.is_sliding():
            self._slide.stop()
            self._slide_from = self._slide_to = None
        base = (self._size_policy[1] if self._size_policy is not None
                else self.strip.scale())
        box = QRectF(self.box_rect())
        corner = box.bottomRight()
        if self._place is None:
            off = self.strip.row_offset()
            fixed = QPointF(self.x() + off.x() + self.strip.row_size().width() / 2.0,
                            box.top())
        else:
            fixed = box.topLeft()
        self._resize = (base, fixed, corner, QPointF(press) - corner,
                        box.topLeft() if self._place is not None else None)
        self.dragging_changed.emit(True)

    def _resize_cap(self, base: float) -> float:
        """The largest factor the strip may be dragged to on this client."""
        client = self.client_logical()
        hi = settings_keys.FLOAT_STRIP_SIZE_CUSTOM_MAX
        lo = settings_keys.FLOAT_STRIP_SIZE_CUSTOM_MIN
        if client is None:
            return hi
        vertical = self.strip.is_vertical()
        return max(lo, L.largest_fitting_factor(
            self.strip.model(), self.strip.style_name(),
            client.height() if vertical else client.width(), base,
            self.devicePixelRatioF() or 1.0, lo, hi, vertical))

    def _resize_factor(self, base: float, fixed: QPointF, corner: QPointF,
                       want: QPointF, centred: bool, client) -> float:
        """The size factor that brings the box's corner nearest `want`
        along the line the drag started on (fixed point to corner), between
        the smallest size and the largest that fits the client. Sizes are
        not proportional (every block snaps to the device grid), so the
        corner's reach is measured at each candidate, by bisection."""
        lo = settings_keys.FLOAT_STRIP_SIZE_CUSTOM_MIN
        hi = self._resize_cap(base)
        v = corner - fixed
        length = math.hypot(v.x(), v.y())
        if length <= 0.0:
            return lo
        ux, uy = v.x() / length, v.y() / length
        d = want - fixed
        target = d.x() * ux + d.y() * uy

        def reach(factor: float) -> float:
            w, h, row = self.strip.box_size_at(base * factor, client.width(), client.height())
            # From the row's top centre (a strip at the default place grows
            # both ways) or from the box's top-left.
            return ((w - row / 2.0) if centred else w) * ux + h * uy

        # On whole thousandths, the precision the size is kept at: a factor
        # rounded after the search could fall back across a pixel step.
        lo_i, hi_i = int(math.ceil(lo * 1000 - 1e-6)), int(math.floor(hi * 1000 + 1e-6))
        if hi_i <= lo_i:
            return lo_i / 1000.0
        if reach(hi_i / 1000.0) <= target:
            return hi_i / 1000.0
        if reach(lo_i / 1000.0) >= target:
            return lo_i / 1000.0
        while hi_i - lo_i > 1:
            mid = (lo_i + hi_i) // 2
            if reach(mid / 1000.0) < target:
                lo_i = mid
            else:
                hi_i = mid
        a, b = lo_i / 1000.0, hi_i / 1000.0
        return a if target - reach(a) <= reach(b) - target else b

    def _resize_moved(self, pointer: QPointF) -> None:
        client = self.client_logical()
        if self._resize is None or client is None:
            return
        base, fixed, corner, grab, top_left = self._resize
        factor = round(self._resize_factor(base, fixed, corner,
                                           QPointF(pointer) - grab, top_left is None,
                                           client), 3)
        self._size_policy = (factor, base)
        self._set_effective_scale(factor, base * factor, quiet=True)
        if top_left is not None:
            box = self.strip.box_size()
            self._place = P.place_for(client, box.width(), box.height(),
                                      top_left.x(), top_left.y())
        self._apply_geometry()
        # The strip changed size: cut the window's shape and input again
        # (the grip stays shown throughout, so nothing else would).
        self._present()
        self.moved_by_player.emit()

    def _resize_finished(self) -> None:
        if self._resize is None:
            return
        self._resize = None
        factor = self._effective if self._effective is not None else 1.0
        self._apply_geometry()
        self._present()
        self.dragging_changed.emit(False)
        self.geometry_applied.emit()
        print(f"[Strips] window={self._game_wid} resized by the player to"
              f" {self.size_label(factor)}", flush=True)
        self.resized_by_player.emit(float(factor))
        self.place_settled.emit()

    @property
    def strategy(self) -> AttachStrategy:
        return self._strategy

    @property
    def backend(self) -> OverlayBackend:
        return self._backend

    # -- mapping and the tie to the game window -----------------------------

    def _map(self) -> None:
        if not self._prepared:
            self._prepared = True
            self.winId()             # native handle, still unmapped
            try:
                self._strategy.prepare(self, self._backend)
            except Exception:
                pass
        # Staged: invisible until the first paint has happened and the tie
        # is in place, so it can never flash over a window covering the
        # game, and a late first paint never shows as black bands.
        self.setWindowOpacity(0.0)
        try:
            self._backend.apply_input_region(self, QRegion())
        except Exception:
            pass
        if self._strategy.shaped():
            self._apply_shape(False)      # opacity does nothing here
        self.show()

    def paintEvent(self, _event) -> None:
        # Paints nothing itself; the first paint after a map is the proof
        # the window is really mapped, so the tie can land.
        if not self._attached:
            QTimer.singleShot(0, self, self._after_map)

    def _after_map(self) -> None:
        if self._attached or not self.isVisible():
            return
        ok = True
        if self._game_wid is not None:
            try:
                ok = bool(self._strategy.attach(self, self._backend, self._game_wid))
            except Exception:
                ok = False
        if not ok:
            print(f"[Strips] attach failed for window {self._game_wid}; "
                  "strip stays hidden")
            return
        self._attached = True
        # A window manager may have placed the fresh window itself.
        self._apply_geometry()
        self._present()

    def hideEvent(self, event) -> None:
        super().hideEvent(event)
        if self._shown:
            self._shown = False
            self.presentation_changed.emit(False)
        if event.spontaneous():
            # Unmapped by the window manager (minimized along with its game
            # window). Qt did not touch the tie, and no paint is guaranteed
            # on the way back, so the spontaneous show re-asserts it.
            return
        # Our own unmap drops the tie (Qt rewrites the property on the next
        # show): the next map must stage and attach again.
        self._attached = False

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if event.spontaneous() and self._attached:
            QTimer.singleShot(0, self, self._reassert)

    def _reassert(self) -> None:
        """Mapped again by the window manager: restack over the game window
        and put the presentation back."""
        if not self.isVisible():
            return
        self._attached = True
        if self._game_wid is not None:
            try:
                self._attached = bool(self._strategy.attach(
                    self, self._backend, self._game_wid))
            except Exception:
                self._attached = False
        self._present()

    def closeEvent(self, event) -> None:
        # Only the follower destroys a strip; a stray window-manager close
        # must not.
        if event.spontaneous():
            event.ignore()
            return
        event.accept()

    # -- gate (platforms that compute visibility) ---------------------------

    def set_visible_region(self, region: QRegion | None) -> None:
        """Strip-local region that may show. None lifts the mask; an empty
        region means the game window is fully covered."""
        if region is None or region == QRegion(self.rect()):
            covered, visible = False, None
        elif region.isEmpty():
            # Never setMask(empty): on cocoa that means "no mask".
            covered, visible = True, None
        else:
            covered, visible = False, QRegion(region)
        if covered == self._covered and visible == self._visible:
            return
        self._covered, self._visible = covered, visible
        if visible is None:
            self.clearMask()
        else:
            self.setMask(visible)
        self._present()

    # -- presentation -------------------------------------------------------

    def input_region(self) -> QRegion:
        """Where the strip takes the pointer, in the units the backend
        wants: the blocks, less whatever the gate masks off."""
        ratio = self._strategy.region_ratio(self)
        region = controls_region(self.strip.input_rects(), 1.0, ratio)
        if self._visible is not None:
            mask = QRegion()
            for r in self._visible:
                mask = mask.united(QRegion(
                    round(r.x() * ratio), round(r.y() * ratio),
                    round(r.width() * ratio), round(r.height() * ratio)))
            region = region.intersected(mask)
        return region

    def _apply_shape(self, shown: bool) -> None:
        """No compositor: the window is cut to the blocks, or to nothing."""
        try:
            self._strategy.set_shape(
                self, self.strip.shape_region() if shown else QRegion())
            self._shape_set = True
        except Exception:
            pass

    def refresh_presentation(self) -> None:
        """A compositing manager came or went."""
        if not self._strategy.shaped() and getattr(self, "_shape_set", False):
            self._shape_set = False
            try:
                self._strategy.set_shape(self, None)
            except Exception:
                pass
        self._present()

    def _present(self) -> None:
        shown = (self._attached and not self._concealed and not self._covered
                 and not self._user_hidden
                 and self.isVisible())
        changed, self._shown = shown != self._shown, shown
        if not shown and self.strip.grip_shown():
            self.strip.hide_grip(animate=False)   # nothing to grab on a hidden strip
        self.strip.set_grip_armed(shown)
        if changed:
            self.presentation_changed.emit(shown)
        if not self.isVisible():
            return
        try:
            self._backend.apply_input_region(
                self, self.input_region() if shown else QRegion())
        except Exception:
            pass
        if self._strategy.shaped():
            self._apply_shape(shown)
        self.setWindowOpacity(1.0 if shown else 0.0)
