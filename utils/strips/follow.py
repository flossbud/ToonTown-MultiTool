"""Keeps one strip surface on each tracked game window.

Owns the tracker, the attach strategy and the surfaces. What a strip SHOWS
is not decided here: the caller gets the surface back and feeds it models.
"""
from __future__ import annotations

import sys

from PySide6.QtCore import QObject, QTimer

from utils import settings_keys
from utils.overlay.backend import OverlayBackend, get_overlay_backend
from utils.strips import backdrop, tokens
from utils.strips.attach import AttachStrategy, pick_attach_strategy
from utils.strips.strip_surface import StripSurface, strip_scale
from utils.strips.tracker import StripTracker

GATE_INTERVAL_MS = 100
# How often to ask whether a compositing manager came or went.
COMPOSITOR_CHECK_MS = 2000

_stamped = False


def _platform_geometry(wid: str):
    from services.window_manager import _geometry_backend
    return _geometry_backend().get_window_geometry(wid)


def _darwin_batch(wids: tuple) -> dict:
    """Every tracked window's content rectangle from ONE window-list query.

    A window that is not on the active Space has no rectangle here, which
    hides its strip: strips are on every Space, the game is on one."""
    from utils import macos_discovery
    wanted = {str(w) for w in wids}
    out = {}
    for record in macos_discovery._enumerate_game_windows_uncached():
        wid = str(record.window_id)
        if wid in wanted and record.on_screen:
            # The frame less its title bar: a strip sits on the picture.
            out[wid] = macos_discovery.content_bounds(record)
    return out


class StripFollower(QObject):
    def __init__(self, strategy: AttachStrategy | None = None,
                 backend: OverlayBackend | None = None,
                 geometry_fn=None, batch_fn=None, style: str = tokens.NEON,
                 scale: float | None = None,
                 size: str = settings_keys.FLOAT_STRIP_SIZE_SMALL,
                 parent: QObject | None = None) -> None:
        """`scale` replaces the true-size scale (the inverse of the app's UI
        scale) for a caller that knows better; the strip size's factor
        applies on top of either."""
        super().__init__(parent)
        self._strategy = strategy if strategy is not None else pick_attach_strategy()
        self._backend = backend if backend is not None else get_overlay_backend()
        self._style = tokens.style_for(style).name
        self._base_scale = scale
        self._size = settings_keys.normalize_float_strip_size(size)
        self._custom: float | None = None      # a size dragged on a strip
        self._backdrop = backdrop.NONE
        self._backdrop_opacity = settings_keys.FLOAT_STRIP_BACKDROP_OPACITY_DEFAULT
        self._surfaces: dict[str, StripSurface] = {}
        if geometry_fn is None and batch_fn is None:
            if sys.platform == "darwin":
                batch_fn = _darwin_batch
            else:
                geometry_fn = _platform_geometry
        self._tracker = StripTracker(geometry_fn, parent=self, batch_fn=batch_fn)
        self._tracker.place.connect(self._on_place)
        self._tracker.hide.connect(self._on_hide)
        self._gate: QTimer | None = None
        self._running = False
        # Other surfaces of ours over the same windows (popovers): they never
        # occlude a strip, and they are swept by the same timer.
        self._extra_own = []       # callables returning window ids
        self._extra_sweeps = []    # callables taking (strategy, own ids)
        self._extra_refresh = []   # callables: the presentation mode changed

    # -- lifecycle ----------------------------------------------------------

    @property
    def strategy(self) -> AttachStrategy:
        return self._strategy

    @property
    def tracker(self) -> StripTracker:
        return self._tracker

    def start(self) -> None:
        global _stamped
        if self._running:
            return
        self._running = True
        if not _stamped:
            _stamped = True
            # move=grip: a strip can be dragged by its grip (strip_widget.py).
            # backdrop=: what is drawn behind the row (backdrop.py).
            # resize=corner: the corner handle scales the strips; places=seat:
            # a strip's place is kept per toon seat in settings; turn=edge:
            # dragged to a side it turns into a column; open=beside: what
            # hangs off a column opens beside it.
            print(f"[Strips] attach={self._strategy.name} style={self._style}"
                  f" size={self.size_stamp()} move=grip reach=zone"
                  f" backdrop={self.backdrop_stamp()} resize=corner places=seat turn=edge open=beside"
                  # client=content: on macOS a strip is placed on the picture
                  # under the game's title bar (macos_discovery.content_bounds).
                  + (" client=content" if sys.platform == "darwin" else "")
                  # focus=none: on X11 a strip offers no WM_TAKE_FOCUS, so a
                  # click never makes it the active window (attach.py).
                  + (" focus=none" if self._strategy.name == "x11-transient" else "")
                  + (" compositor=none (shaped windows)" if self._strategy.shaped() else ""),
                  flush=True)
        self._tracker.start()
        self._desktop = QTimer(self)
        self._desktop.setInterval(COMPOSITOR_CHECK_MS)
        self._desktop.timeout.connect(self.check_desktop)
        self._desktop.start()
        if self._strategy.gated:
            self._gate = QTimer(self)
            self._gate.setInterval(GATE_INTERVAL_MS)
            self._gate.timeout.connect(self._sweep)
            self._gate.start()

    def check_desktop(self) -> None:
        """Did translucency become available or go away? If so, every surface
        switches between translucent and shaped."""
        try:
            changed = self._strategy.refresh()
        except Exception:
            changed = False
        if not changed:
            return
        print(f"[Strips] compositing manager "
              f"{'gone: shaped windows' if self._strategy.shaped() else 'found: translucent windows'}",
              flush=True)
        for surface in self._surfaces.values():
            surface.refresh_presentation()
        for fn in self._extra_refresh:
            try:
                fn()
            except Exception:
                pass

    def stop(self) -> None:
        self._running = False
        desktop = getattr(self, "_desktop", None)
        if desktop is not None:
            desktop.stop()
        self._tracker.stop()
        if self._gate is not None:
            self._gate.stop()
            self._gate = None

    def shutdown(self) -> None:
        self.stop()
        for wid in list(self._surfaces):
            self.remove(wid)

    # -- strips -------------------------------------------------------------

    def surfaces(self) -> dict[str, StripSurface]:
        return dict(self._surfaces)

    def surface(self, window_id: str) -> StripSurface | None:
        return self._surfaces.get(str(window_id))

    def add(self, window_id: str) -> StripSurface:
        wid = str(window_id)
        surface = self._surfaces.get(wid)
        if surface is None:
            surface = StripSurface(self._strategy, self._backend, self.scale())
            surface.set_size_policy(self.factor(), self.base_scale())
            surface.set_style(self._style)
            surface.set_backdrop(self._backdrop, self._backdrop_opacity)
            surface.set_game_window(wid)
            if self._strategy.gated:
                # A strip the player moves is re-gated at each step, not on
                # the next sweep: its mask belongs to where it was.
                surface.moved_by_player.connect(
                    lambda wid=wid: self._regate(wid))
            self._surfaces[wid] = surface
            self._tracker.set_windows(self._surfaces)
        return surface

    def remove(self, window_id: str) -> None:
        surface = self._surfaces.pop(str(window_id), None)
        self._tracker.set_windows(self._surfaces)
        if surface is not None:
            surface.hide()
            surface.deleteLater()

    def set_style(self, name: str) -> None:
        self._style = tokens.style_for(name).name
        for surface in self._surfaces.values():
            surface.set_style(self._style)

    def backdrop(self) -> tuple[str, int]:
        return self._backdrop, self._backdrop_opacity

    def backdrop_stamp(self) -> str:
        if self._backdrop == backdrop.SOLID:
            return f"solid:{self._backdrop_opacity}%"
        return self._backdrop

    def set_backdrop(self, kind: str, opacity_percent=None) -> None:
        """What is drawn behind every strip's row, applied where it stands."""
        kind = backdrop.normalize(kind)
        opacity = (self._backdrop_opacity if opacity_percent is None else
                   settings_keys.normalize_float_strip_backdrop_opacity(opacity_percent))
        if (kind, opacity) == (self._backdrop, self._backdrop_opacity):
            return
        self._backdrop, self._backdrop_opacity = kind, opacity
        if self._running:
            print(f"[Strips] backdrop={self.backdrop_stamp()}", flush=True)
        for surface in self._surfaces.values():
            surface.set_backdrop(kind, opacity)

    def size(self) -> str:
        """The preset picked in Settings."""
        return self._size

    def custom_size(self) -> float | None:
        """A size dragged on a strip, which wins over the preset; None."""
        return self._custom

    def factor(self) -> float:
        return settings_keys.float_strip_factor(self._size, self._custom)

    def size_stamp(self) -> str:
        if self._custom is None:
            return self._size
        return f"custom:{self._custom:.3g}({self._size})"

    def base_scale(self) -> float:
        """The true-size scale every size factor multiplies."""
        if self._base_scale is None:
            return strip_scale()
        return float(self._base_scale)

    def scale(self) -> float:
        """Configured maximum scale; a narrow strip may step down a preset."""
        return self.base_scale() * self.factor()

    def set_size(self, name: str, custom=None) -> None:
        """Small, medium or large, and a size dragged on a strip (None:
        the preset), applied to every strip where it stands."""
        size = settings_keys.normalize_float_strip_size(name)
        custom = settings_keys.normalize_float_strip_size_custom(custom)
        if (size, custom) == (self._size, self._custom):
            return
        self._size, self._custom = size, custom
        if self._running:
            print(f"[Strips] size={self.size_stamp()}", flush=True)
        factor, base = self.factor(), self.base_scale()
        for surface in self._surfaces.values():
            surface.set_size_policy(factor, base)

    def own_window_ids(self) -> list[int]:
        ids = [int(s.winId()) for s in self._surfaces.values() if s.isVisible()]
        for fn in self._extra_own:
            try:
                ids.extend(int(i) for i in fn())
            except Exception:
                pass
        return ids

    def add_companion(self, own_ids_fn, sweep_fn, refresh_fn=None) -> None:
        """Register surfaces that hang off the strips (see _extra_own)."""
        self._extra_own.append(own_ids_fn)
        self._extra_sweeps.append(sweep_fn)
        if refresh_fn is not None:
            self._extra_refresh.append(refresh_fn)

    def remove_companion(self, own_ids_fn, sweep_fn, refresh_fn=None) -> None:
        """Release callbacks owned by a companion that has shut down."""
        for callbacks, fn in ((self._extra_own, own_ids_fn),
                              (self._extra_sweeps, sweep_fn),
                              (self._extra_refresh, refresh_fn)):
            try:
                callbacks.remove(fn)
            except ValueError:
                pass

    # -- tracker ------------------------------------------------------------

    def _on_place(self, wid: str, rect) -> None:
        surface = self._surfaces.get(wid)
        if surface is not None:
            surface.place(rect)
            if self._strategy.gated:
                self._gate_one(wid, surface, self.own_window_ids())

    def _on_hide(self, wid: str) -> None:
        surface = self._surfaces.get(wid)
        if surface is not None:
            surface.conceal()

    # -- gate ---------------------------------------------------------------

    def _gate_one(self, wid: str, surface: StripSurface, own) -> None:
        try:
            region = self._strategy.visible_region(surface.geometry(), wid, own)
        except Exception:
            region = None
        surface.set_visible_region(region)

    def _regate(self, wid: str) -> None:
        surface = self._surfaces.get(wid)
        if surface is not None and surface.isVisible():
            self._gate_one(wid, surface, self.own_window_ids())

    def _sweep(self) -> None:
        own = self.own_window_ids()
        for wid, surface in self._surfaces.items():
            if surface.isVisible() and self._tracker.placed_rect(wid) is not None:
                self._gate_one(wid, surface, own)
        for fn in self._extra_sweeps:
            try:
                fn(self._strategy, own)
            except Exception:
                pass
