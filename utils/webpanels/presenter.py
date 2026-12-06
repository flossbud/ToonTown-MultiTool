"""Shows, moves and hides the web windows (web panels handoff, sections 2,
3 and 5), so an engine never touches window code.

It listens to the controller (utils/webpanels/panels.py) and keeps two
kinds of window in step with each site's presentation:

  docked     one at a time, under the emblem it was opened from. The strip
             popovers' window (utils/strips/popovers/surface.py: translucent,
             frameless, staged until painted, transient for the strip on
             X11, gated on Windows and macOS), with the focus rules of
             utils/webpanels/focus.py. It follows the strip, hides while the
             game window moves, closes when the game is minimised or closed,
             on Esc, and on a click anywhere else when the setting says so
             (the click still reaches what was clicked).
  popped out one per site, a normal window on the app's frameless shell,
             its place remembered per site.

The site's page is the engine's widget (page_widget). It is reparented into
whichever window shows the site and, when none does, into a hidden holder
that is never shown; it is never destroyed here.
"""
from __future__ import annotations

import os
import sys

from PySide6.QtCore import QEvent, QObject, QPoint, QRect, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QWidget

from utils.widgets.native_window_filter import filter_native_window
from utils.strips.attach import pick_attach_strategy
from utils.strips.popovers.placement import CENTER, place_popover
from utils.strips.popovers.pointer_watch import PointerWatch
from utils.strips.popovers.surface import PopoverSurface
from utils.webpanels import state as S
from utils.webpanels.focus import FocusPolicy, pick_focus_policy
from utils.webpanels.sites import SITE_IDS, is_site, site
from utils.webpanels.window import (BORDER, PAGE_PAD, POP_INSET, POP_TITLE_H,
                                    DockedCard, PoppedWindow, address_line)

_stamped = False
_HOOKED = "ttmt_web_panels_hooked"     # a page whose urlChanged we follow


class DockedSurface(PopoverSurface):
    """The docked window: a strip popover's surface that may take the
    keyboard (see utils/webpanels/focus.py) and closes on Esc."""

    close_requested = Signal()      # the window manager's close
    minimized = Signal()            # minimised with its game (X11 transients)

    WM_WINDOW_TYPE = "strip"

    def __init__(self, strategy, backend, content: QWidget,
                 focus: FocusPolicy | None = None) -> None:
        super().__init__(strategy, backend, content)
        focus = focus or FocusPolicy()
        self.setWindowFlags(focus.window_flags(self.windowFlags()))
        self.setWindowTitle("TTMT web panel")

    def closeEvent(self, event) -> None:
        if event.spontaneous():
            event.ignore()
            self.close_requested.emit()
            return
        event.accept()

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.WindowStateChange and self.windowState() & Qt.WindowMinimized:
            self.minimized.emit()


class _Docked:
    def __init__(self, site_id: str, strip: str, card: DockedCard,
                 surface: DockedSurface, strip_surface) -> None:
        self.site = site_id
        self.strip = strip
        self.card = card
        self.surface = surface
        self.strip_surface = strip_surface
        self.connections: list = []
        self.screen: QRect | None = None


def _alive(obj) -> bool:
    try:
        import shiboken6
        return obj is not None and shiboken6.isValid(obj)
    except Exception:  # noqa: BLE001
        return obj is not None


class WebPanelsPresenter(QObject):
    def __init__(self, panels, settings=None, parent: QObject | None = None, *,
                 strategy=None, focus: FocusPolicy | None = None,
                 show_popped=None, popped_mode: str | None = None) -> None:
        super().__init__(parent)
        self._panels = panels
        self._settings = settings
        self._closed = False
        self._park = QWidget()                  # pages no window shows; never shown
        self._park.setObjectName("web_panels_park")
        self._park.setAttribute(Qt.WA_DontShowOnScreen, True)
        self._docked: _Docked | None = None
        self._popped: dict[str, PoppedWindow] = {}
        self._docked_rect: dict[str, QRect] = {}
        self._companion = None                  # (follower, own ids, sweep, refresh)
        self._click_away_closing = False
        self._env_cache: dict | None = None
        self._strategy = strategy if strategy is not None else pick_attach_strategy()
        self._focus = focus if focus is not None else pick_focus_policy(self._strategy)
        self._show_popped = show_popped or self._show_with_shell
        self._watch = PointerWatch(parent=self)
        self._watch.pause_escape(True)          # Esc is the window's own (focused)
        self._watch.pressed_outside.connect(self._click_away)
        panels.changed.connect(self._sync)
        panels.raise_requested.connect(self._raise)
        panels.options_changed.connect(self._sync_watch)
        panels.strips_updated.connect(self._strips_updated)
        self._stamp(popped_mode)
        for sid in SITE_IDS:
            self._sync(sid)

    # -- what it shows ---------------------------------------------------------

    def docked(self) -> _Docked | None:
        return self._docked

    def docked_surface(self) -> DockedSurface | None:
        return self._docked.surface if self._docked is not None else None

    def popped(self, site_id: str) -> PoppedWindow | None:
        return self._popped.get(site_id)

    def park(self) -> QWidget:
        return self._park

    def focus_policy(self) -> FocusPolicy:
        return self._focus

    def _stamp(self, popped_mode: str | None) -> None:
        global _stamped
        if popped_mode is None:
            try:
                from utils.x11_frameless_bootstrap import resolve_mode_for_env
                popped_mode = resolve_mode_for_env(self._settings, self._env()) \
                    if self._settings is not None else "plain"
            except Exception:  # noqa: BLE001
                popped_mode = "plain"
        self.window_stamp = (f"docked={self._strategy.name} ({self._focus.name})"
                             f" popped={popped_mode}")
        if not _stamped:
            _stamped = True
            print(f"[WebPanels] window={self.window_stamp}", flush=True)

    # -- keeping up with the controller -------------------------------------------

    def _sync(self, site_id: str) -> None:
        if self._closed or not is_site(site_id):
            return
        st = self._panels.state(site_id)
        d = self._docked
        if st.presentation == S.DOCKED and st.strip:
            if d is not None and (d.site, d.strip) != (site_id, st.strip):
                self._close_docked(give_back=True)
            if self._docked is None:
                self._open_docked(site_id, st.strip)
                if self._docked is None:
                    return
        elif d is not None and d.site == site_id:
            # Popping out hands the keyboard to the new window, not the game.
            self._close_docked(give_back=st.presentation != S.WINDOW)
        if st.presentation == S.WINDOW:
            if site_id not in self._popped:
                self._open_popped(site_id)
        elif site_id in self._popped:
            self._close_popped(site_id)
        self._refresh(site_id)

    def _refresh(self, site_id: str) -> None:
        """Every window that shows the site: the view, the page, the address."""
        view = self._panels.page_view(site_id)
        page = self._page(site_id)
        address = address_line(self._panels.page_url(site_id))
        hosts = []
        d = self._docked
        if d is not None and d.site == site_id:
            hosts.append(d.card.host)
            d.card.set_address(address)
        win = self._popped.get(site_id)
        if win is not None:
            hosts.append(win.host)
            win.set_address(address)
            win.set_can_dock(self._panels.can_dock(site_id))
        for host in hosts:
            host.set_view(view)
            self._park_page(host.set_page(page))

    def _page(self, site_id: str):
        """The engine's page widget, asked for afresh on every change and
        never kept: an engine deletes it on Disconnect and at shutdown, and
        has none until the site loads. None while the site is off or
        unloaded (no third-party page exists before the player's opt-in)."""
        st = self._panels.state(site_id)
        if not st.connected or st.load == S.UNLOADED:
            return None
        try:
            page = self._panels.page_widget(site_id)
        except Exception as exc:  # noqa: BLE001
            print(f"[WebPanels] page for {site_id} unavailable: {exc!r}")
            return None
        if page is None or not _alive(page):
            return None
        if not page.property(_HOOKED):
            signal = getattr(page, "urlChanged", None)
            if signal is not None:
                try:
                    signal.connect(lambda *_a, sid=site_id: self._address_changed(sid))
                    page.setProperty(_HOOKED, True)
                except Exception:  # noqa: BLE001
                    pass
        return page

    def _address_changed(self, site_id: str) -> None:
        if self._closed:
            return
        address = address_line(self._panels.page_url(site_id))
        d = self._docked
        if d is not None and d.site == site_id:
            d.card.set_address(address)
        win = self._popped.get(site_id)
        if win is not None:
            win.set_address(address)

    def _park_page(self, page) -> None:
        """A page no window shows waits, hidden, in a holder that is never
        shown (still loaded, never taking focus)."""
        if page is not None and _alive(page):
            page.hide()
            page.setParent(self._park)

    def _strips_updated(self) -> None:
        for sid, win in self._popped.items():
            win.set_can_dock(self._panels.can_dock(sid))

    # -- the docked window ------------------------------------------------------------

    def _open_docked(self, site_id: str, strip: str) -> None:
        host = self._panels.strip_host()
        strip_surface = host.surface(strip) if host is not None else None
        if strip_surface is None:
            self._panels.close_docked(strip)        # nothing to hang under
            return
        st = self._panels.state(site_id)
        card = DockedCard(site(site_id), strip_surface.strip.style_name(), st.panel_size)
        surface = DockedSurface(strip_surface.strategy, strip_surface.backend, card, self._focus)
        # Presses and keys are watched on this window alone, as its native
        # window gets them (before the widget under the pointer does). Never
        # an application event filter: with one, the pointer events
        # QtWebEngine forwards to its internal window crash the process.
        filter_native_window(surface, self)
        d = _Docked(site_id, strip, card, surface, strip_surface)
        self._docked = d
        panels = self._panels
        card.pop_out_clicked.connect(lambda sid=site_id: panels.pop_out(sid))
        card.browser_clicked.connect(lambda sid=site_id: panels.open_in_browser(sid))
        card.close_clicked.connect(lambda sid=site_id: panels.close_site(sid))
        card.resize_dragged.connect(self._resize_docked)
        card.resize_released.connect(
            lambda sid=site_id, c=card: panels.set_panel_size(sid, c.page_size()))
        self._wire_host(card.host, site_id)
        surface.close_requested.connect(lambda sid=site_id: panels.close_site(sid))
        surface.minimized.connect(self._game_gone)
        for signal, slot in ((strip_surface.presentation_changed, self._strip_presented),
                             (strip_surface.geometry_applied, self._strip_moved)):
            signal.connect(slot)
            d.connections.append((signal, slot))
        self._ensure_companion(getattr(host, "follower", None))
        self._place_docked(fresh_screen=True)
        self._sync_watch()

    def _wire_host(self, host, site_id: str) -> None:
        panels = self._panels
        host.connect_clicked.connect(lambda sid=site_id: panels.connect_site(sid))
        host.not_now_clicked.connect(lambda sid=site_id: panels.close_site(sid))
        host.retry_clicked.connect(lambda sid=site_id: panels.retry(sid))
        host.browser_clicked.connect(lambda sid=site_id: panels.open_in_browser(sid))

    def _close_docked(self, give_back: bool) -> None:
        d, self._docked = self._docked, None
        if d is None:
            return
        for signal, slot in d.connections:
            try:
                signal.disconnect(slot)
            except (RuntimeError, TypeError):
                pass
        try:
            card = d.card.card_rect().toAlignedRect()
            self._docked_rect[d.site] = QRect(d.surface.mapToGlobal(card.topLeft()), card.size())
        except RuntimeError:
            pass
        self._park_page(d.card.host.release_page())
        give_back = give_back and not self._click_away_closing
        try:
            self._focus.release(d.surface, d.strip, give_back)
        except Exception as exc:  # noqa: BLE001
            print(f"[WebPanels] focus hand-back failed: {exc!r}")
        d.surface.dismiss()
        self._sync_watch()

    def _resize_docked(self, width: int, height: int) -> None:
        d = self._docked
        if d is not None:
            d.card.set_page_size(width, height)
            self._place_docked()

    def _strip_moved(self) -> None:
        self._place_docked(fresh_screen=True)

    def _strip_presented(self, shown: bool) -> None:
        d = self._docked
        if d is None:
            return
        if shown:
            self._place_docked(fresh_screen=True)
            return
        host = self._panels.strip_host()
        try:
            absent = bool(host is not None and host.window_absent(d.strip))
        except Exception:  # noqa: BLE001
            absent = False
        if absent:
            self._game_gone()               # minimised or closed: close
        else:
            d.surface.conceal(immediate=True)   # moving or covered: wait

    def _game_gone(self) -> None:
        d = self._docked
        if d is not None:
            self._panels.close_docked(d.strip)

    def _place_docked(self, fresh_screen: bool = False) -> None:
        d = self._docked
        if d is None:
            return
        strip_surface = d.strip_surface
        if not _alive(strip_surface):
            self._panels.close_docked(d.strip)
            return
        if not strip_surface.is_presented():
            if d.surface.isVisible():
                d.surface.conceal(immediate=True)
            return
        anchor = self._panels.anchor_rect(d.site, d.strip)
        if anchor is None:
            # The emblem is gone (a narrow game window drops the group).
            self._panels.close_docked(d.strip)
            return
        d.card.set_style(strip_surface.strip.style_name())
        if fresh_screen or d.screen is None:
            d.screen = self._screen_rect(anchor)
        gap = int(round(DockedCard.ANCHOR_GAP))
        d.card.set_flipped(False)
        spot = place_popover(anchor, d.card.sizeHint(), d.screen, gap=gap, align=CENTER)
        if spot.flipped:
            d.card.set_flipped(True)
            spot = place_popover(anchor, d.card.sizeHint(), d.screen, gap=gap, align=CENTER)
        d.card.set_caret_x(spot.caret_x)
        self._gate_before_present(d, spot.pos)
        d.surface.present(spot.pos, int(strip_surface.winId()))

    @staticmethod
    def _screen_rect(anchor: QRect) -> QRect:
        screen = QGuiApplication.screenAt(anchor.center()) or QGuiApplication.primaryScreen()
        if screen is None:
            return QRect(0, 0, 100000, 100000)
        try:
            from utils.usable_area import usable_geometry
            return usable_geometry(screen)
        except Exception:  # noqa: BLE001
            return screen.availableGeometry()

    def _gate_before_present(self, d: _Docked, pos: QPoint) -> None:
        strategy = d.surface._strategy
        if not getattr(strategy, "gated", False):
            return
        follower = self._companion[0] if self._companion else None
        own = follower.own_window_ids() if follower is not None else []
        try:
            region = strategy.visible_region(QRect(pos, d.card.sizeHint()), d.strip,
                                             own, clip=False)
        except Exception:  # noqa: BLE001
            region = None
        d.surface.set_visible_region(region)

    # -- the gate's sweep (Windows, macOS) and the compositor watch ------------------------

    def _ensure_companion(self, follower) -> None:
        if follower is None:
            return
        if self._companion is not None and self._companion[0] is follower:
            return
        self._drop_companion()
        fns = (self._own_ids, self._sweep, self._refresh_presentation)
        follower.add_companion(*fns)
        self._companion = (follower, *fns)

    def _drop_companion(self) -> None:
        if self._companion is None:
            return
        follower, *fns = self._companion
        self._companion = None
        try:
            follower.remove_companion(*fns)
        except Exception:  # noqa: BLE001
            pass

    def _own_ids(self) -> list[int]:
        d = self._docked
        if d is not None and d.surface.isVisible():
            return [int(d.surface.winId())]
        return []

    def _sweep(self, strategy, own) -> None:
        d = self._docked
        if d is not None and d.surface.isVisible():
            d.surface.set_visible_region(
                strategy.visible_region(d.surface.geometry(), d.strip, own, clip=False))

    def _refresh_presentation(self) -> None:
        d = self._docked
        if d is not None and d.surface.isVisible():
            d.surface.refresh_presentation()

    # -- click away, and the keyboard ---------------------------------------------------

    def _sync_watch(self) -> None:
        if self._closed:
            return
        if self._docked is not None and self._panels.close_on_click_away():
            self._watch.watch(self._inside)
        else:
            self._watch.stop()

    def _inside(self, point: QPoint) -> bool:
        """The docked card, or the emblem it hangs from (whose own click
        toggles it)."""
        d = self._docked
        if d is None:
            return True
        card = d.card.card_rect().toAlignedRect().adjusted(0, -8, 0, 8)   # and its caret
        if QRect(d.surface.mapToGlobal(card.topLeft()), card.size()).contains(point):
            return True
        anchor = self._panels.anchor_rect(d.site, d.strip)
        return bool(anchor is not None and anchor.adjusted(-2, -2, 2, 2).contains(point))

    def _click_away(self) -> None:
        d = self._docked
        if d is None:
            return
        # The click went to another window: the keyboard follows the click.
        self._click_away_closing = True
        try:
            self._panels.close_docked(d.strip)
        finally:
            self._click_away_closing = False

    def eventFilter(self, obj, event) -> bool:
        """The docked window's native window: a press inside takes the
        keyboard; Esc closes it, before the page sees the key."""
        kind = event.type()
        if kind not in (QEvent.MouseButtonPress, QEvent.KeyPress):
            return False
        d = self._docked
        if d is None or not _alive(d.surface) or obj is not d.surface.windowHandle():
            return False
        if kind == QEvent.MouseButtonPress:
            self._focus.take(d.surface)
        elif event.key() == Qt.Key_Escape and not event.isAutoRepeat():
            self._panels.close_site(d.site)
            return True
        return False

    # -- popped out -----------------------------------------------------------------------

    def _native_title_bar(self) -> bool:
        try:
            return bool(self._settings.get("use_system_title_bar", False))
        except Exception:  # noqa: BLE001
            return False

    def _open_popped(self, site_id: str) -> None:
        st = self._panels.state(site_id)
        win = PoppedWindow(site(site_id), native_title_bar=self._native_title_bar())
        win.setGeometry(self._popped_geometry(site_id, st, win))
        panels = self._panels
        win.dock_clicked.connect(lambda sid=site_id: panels.dock(sid))
        win.browser_clicked.connect(lambda sid=site_id: panels.open_in_browser(sid))
        win.close_requested.connect(lambda sid=site_id: panels.close_site(sid))
        win.geometry_settled.connect(lambda sid=site_id: self._save_geometry(sid))
        self._wire_host(win.host, site_id)
        self._popped[site_id] = win
        self._refresh(site_id)
        self._show_popped(win)

    def _popped_geometry(self, site_id: str, st, win: PoppedWindow) -> QRect:
        """Where it was last; else where the docked window was, at its size;
        else the panel's size in the middle of the screen."""
        if st.window_geometry is not None:
            x, y, w, h = st.window_geometry
            saved = QRect(x, y, w, h)
            if self._on_screen(saved):
                return saved
        was = self._docked_rect.get(site_id)
        if was is not None:
            return was
        page_w, page_h = st.panel_size
        size = win.page_size_for(int(page_w - 2 * (BORDER + PAGE_PAD)), int(page_h))
        screen = QGuiApplication.screenAt(QGuiApplication.primaryScreen().geometry().center()) \
            if QGuiApplication.primaryScreen() is not None else None
        area = screen.availableGeometry() if screen is not None else QRect(0, 0, 1280, 800)
        return QRect(area.center() - QPoint(size.width() // 2, size.height() // 2), size)

    @staticmethod
    def _on_screen(rect: QRect) -> bool:
        """A saved place is used only while a screen still shows it (a
        monitor may have gone)."""
        return QGuiApplication.screenAt(rect.center()) is not None

    def _save_geometry(self, site_id: str) -> None:
        win = self._popped.get(site_id)
        if win is None or not win.isVisible() or win.isMaximized() or win.isMinimized():
            return
        g = win.geometry()
        self._panels.set_window_geometry(site_id, (g.x(), g.y(), g.width(), g.height()))

    def _close_popped(self, site_id: str) -> None:
        win = self._popped.get(site_id)
        if win is None:
            return
        self._save_geometry(site_id)
        self._popped.pop(site_id, None)
        self._park_page(win.host.release_page())
        win.dispose()

    def _raise(self, site_id: str) -> None:
        win = self._popped.get(site_id)
        if win is None:
            return
        if win.isMinimized():
            win.showNormal()
        win.raise_()
        win.activateWindow()

    def _env(self) -> dict:
        if self._env_cache is None:
            app = QGuiApplication.instance()
            wm = None
            if sys.platform == "linux" and os.environ.get("DISPLAY"):
                try:
                    from Xlib import display as xdisplay
                    from utils.x11_frameless_bootstrap import detect_wm_name
                    d = xdisplay.Display()
                    try:
                        wm = detect_wm_name(d)
                    finally:
                        d.close()
                except Exception:  # noqa: BLE001
                    wm = None
            try:
                from PySide6.QtCore import QLibraryInfo
                qt = QLibraryInfo.version().toString()
            except Exception:  # noqa: BLE001
                qt = ""
            self._env_cache = {
                "platform": sys.platform,
                "session_type": os.getenv("XDG_SESSION_TYPE", "").lower(),
                "qpa_platform": app.platformName() if app is not None else "",
                "wm_name": wm,
                "use_system_title_bar": self._native_title_bar(),
                "qt_version": qt,
            }
        return dict(self._env_cache, use_system_title_bar=self._native_title_bar())

    def _show_with_shell(self, win: PoppedWindow) -> None:
        """Shown the way the main window is: on GNOME under XWayland a
        frameless window needs the frame-then-strip bootstrap to be drawn at
        all (utils/x11_frameless_bootstrap.py)."""
        if self._settings is not None and not win.is_native():
            try:
                from utils.x11_frameless_bootstrap import show_with_bootstrap
                show_with_bootstrap(win, settings=self._settings, env=self._env())
            except Exception as exc:  # noqa: BLE001
                print(f"[WebPanels] popped-out window shown plainly: {exc!r}")
                win.show()
        else:
            win.show()
        win.raise_()
        win.activateWindow()

    # -- shutdown -------------------------------------------------------------------------

    def shutdown(self) -> None:
        """Close the windows and hand every page widget back unparented,
        before the engine shuts down (it owns them)."""
        if self._closed:
            return
        self._watch.shutdown()
        if self._docked is not None:
            self._close_docked(give_back=False)
        for sid in list(self._popped):
            self._close_popped(sid)
        self._closed = True
        self._drop_companion()
        for child in list(self._park.children()):
            if isinstance(child, QWidget) and _alive(child):
                child.setParent(None)        # the engine's to delete
        self._park.deleteLater()


def create_presenter(panels, settings=None, parent: QObject | None = None):
    """The app's presenter, or None when no engine can show a site."""
    try:
        if not panels.available():
            return None
    except Exception:  # noqa: BLE001
        return None
    return WebPanelsPresenter(panels, settings, parent)
