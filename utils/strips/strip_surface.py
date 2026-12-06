"""The top-level window that carries one strip over one game window.

Translucent, frameless, never focused, click-through outside the strip's
blocks. It never chases its game window: the follower tells it where to be
once the window has come to rest, and conceals it the moment the window
moves. Concealing is opacity 0 with an empty input region, not an unmap: a
remap would drop the tie to the game window and land on top of the stack.
"""
from __future__ import annotations

import os

from PySide6.QtCore import (QEasingCurve, QPoint, QPointF, QRect, QSize, Qt,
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
        self._size_policy: tuple[str, float] | None = None
        self._effective_size: str | None = None
        self._sizing = False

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
        self._effective_size = None
        self.strip.set_scale(scale)
        self._fit()

    def set_size_policy(self, maximum: str, base_scale: float) -> None:
        """Configured size is a maximum; a narrow client may use a lower preset."""
        maximum = settings_keys.normalize_float_strip_size(maximum)
        policy = (maximum, float(base_scale))
        if policy == self._size_policy:
            return
        self._size_policy = policy
        if self._effective_size is None:
            self._effective_size = maximum
        if self._client is None:
            self._set_effective_scale(maximum, base_scale * settings_keys.float_strip_size_factor(maximum))
        self._fit()

    def _set_effective_scale(self, name: str, scale: float) -> None:
        if abs(self.strip.scale() - scale) < 1e-6:
            self._effective_size = name
            return
        previous = self._effective_size
        self._sizing = True
        try:
            self.scale_changing.emit()
            self.strip.set_scale(scale)
            self._effective_size = name
        finally:
            self._sizing = False
        print(f"[Strips] window={self._game_wid} size {previous} -> {name}", flush=True)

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
        if self._size_policy is not None:
            maximum, base = self._size_policy
            name = L.fitted_size(self.strip.model(), self.strip.style_name(), maximum,
                                 self._effective_size, client.width(), base,
                                 self.devicePixelRatioF() or 1.0)
            self._set_effective_scale(name, base * settings_keys.float_strip_size_factor(name))
        k = self.strip.scale()
        # Client width in strip design px decides the narrow collapse.
        self.strip.set_client_width(client.width() / k)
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
        """Back to the default place, top centre: a 150 ms slide, or at once
        under reduced motion, while hidden, or with no game window."""
        client = self.client_logical()
        if self._place is None or self._drag is not None:
            return
        if self.strip.motion_reduced() or client is None or not self.is_presented():
            self.set_place(None)
            self.moved_by_player.emit()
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
        """The box follows the pointer 1:1, kept inside the client area."""
        client = self.client_logical()
        if self._drag is None or client is None:
            return
        box, press = self._drag
        want = box + (QPointF(pointer) - press)
        size = self.strip.box_size()
        self._place = P.place_for(client, size.width(), size.height(), want.x(), want.y())
        self._apply_geometry()
        self.moved_by_player.emit()

    def _drag_finished(self) -> None:
        if self._drag is None:
            return
        self._drag = None
        self.dragging_changed.emit(False)
        self.geometry_applied.emit()        # hangers anchor to the new place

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
