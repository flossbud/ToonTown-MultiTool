"""Shows, moves and hides the web windows (web panels handoff, sections 2,
3 and 5), so an engine never touches window code.

It listens to the controller (utils/webpanels/panels.py) and keeps two
kinds of window in step with each instance's presentation (an instance is
one toon's copy of a site):

  docked     at most one per strip, any number across strips: centred under
             its strip whichever emblem opened it, its caret at that emblem,
             sized to its game window (state.docked_card_size); Expand
             covers the game window's whole client area, Shrink or Esc puts
             it back. The strip popovers' window
             (utils/strips/popovers/surface.py: translucent, frameless,
             staged until painted, transient for the strip on X11, gated on
             Windows and macOS), with the focus rules of
             utils/webpanels/focus.py. It follows its strip, hides while the
             game window moves, closes when the game is minimised or closed,
             on Esc (the one it is in), and on a click anywhere but a docked
             window or a web emblem when the setting says so (all of them;
             the click still reaches what was clicked). Esc shrinks an
             expanded one first.
  popped out one per instance, a normal window on the app's frameless shell,
             titled with the site and the toon, its place remembered per
             instance.

An instance's page is the engine's widget (page_widget). It is reparented
into whichever window shows the instance and, when none does, into a hidden
holder that is never shown; it is never destroyed here.
"""
from __future__ import annotations

import os
import sys

from PySide6.QtCore import QEvent, QObject, QPoint, QRect, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QWidget

from utils import engine_payload, settings_keys as sk
from utils.widgets.native_window_filter import filter_native_window
from utils.strips.attach import pick_attach_strategy
from utils.strips.popovers.placement import (CENTER, inward_side, place_beside,
                                             place_popover)
from utils.strips.popovers.pointer_watch import PointerWatch
from utils.strips.popovers.surface import PopoverSurface
from utils.webpanels import state as S
from utils.webpanels.focus import FocusPolicy, pick_focus_policy
from utils.webpanels.panels import is_instance, key_of
from utils.webpanels.sites import site, site_of, slot_of
from utils.webpanels.window import (BORDER, PAGE_PAD, POP_INSET, POP_TITLE_H,
                                    DockedCard, PoppedWindow, address_line, is_back_key)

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
        self._focus_policy = focus
        self.setWindowFlags(focus.window_flags(self.windowFlags()))
        self.setWindowTitle("TTMT web panel")

    def _native_window_replaced(self) -> None:
        # The player was typing in it: the key session goes on in the new
        # window once it is attached (queued behind the attach).
        if self._focus_policy.held(self):
            QTimer.singleShot(0, self, self._carry_keys)

    def _carry_keys(self) -> None:
        if not self._gone:
            self._focus_policy.carry(self)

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
    def __init__(self, key: str, strip: str, card: DockedCard,
                 surface: DockedSurface, strip_surface) -> None:
        self.key = key
        self.strip = strip
        self.card = card
        self.surface = surface
        self.strip_surface = strip_surface
        self.connections: list = []
        self.screen: QRect | None = None

    @property
    def site(self) -> str:
        return site_of(self.key)


def _alive(obj) -> bool:
    try:
        import shiboken6
        return obj is not None and shiboken6.isValid(obj)
    except Exception:  # noqa: BLE001
        return obj is not None


# A popped-out window with no place of its own opens this far right and
# down of the last toon's, so two never open exactly on top of each other.
CASCADE = 32


class WebPanelsPresenter(QObject):
    def __init__(self, panels, settings=None, parent: QObject | None = None, *,
                 strategy=None, focus: FocusPolicy | None = None,
                 show_popped=None, popped_mode: str | None = None) -> None:
        super().__init__(parent)
        self._panels = panels
        self._settings = settings
        self._notice_pending = engine_payload.legacy_notice_needed()
        self._closed = False
        self._park = QWidget()                  # pages no window shows; never shown
        self._park.setObjectName("web_panels_park")
        self._park.setAttribute(Qt.WA_DontShowOnScreen, True)
        self._docked: dict[str, _Docked] = {}           # by strip
        self._popped: dict[str, PoppedWindow] = {}      # by instance key
        self._docked_rect: dict[str, QRect] = {}        # by instance key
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
        panels.nav_changed.connect(self._address_changed)
        self._stamp(popped_mode)
        for key in panels.keys():
            self._sync(key)

    # -- what it shows ---------------------------------------------------------

    def docked(self, strip=None) -> _Docked | None:
        """The docked window under `strip`; without one, the first docked."""
        if strip is not None:
            return self._docked.get(str(strip))
        return next(iter(self._docked.values()), None)

    def docked_all(self) -> list[_Docked]:
        return list(self._docked.values())

    def docked_surface(self, strip=None) -> DockedSurface | None:
        d = self.docked(strip)
        return d.surface if d is not None else None

    def popped(self, key: str) -> PoppedWindow | None:
        return self._popped.get(key_of(key))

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
        share = "x".join(str(int(round(f * 100))) for f in S.DOCKED_SHARE)
        self.window_stamp = (f"docked={self._strategy.name} ({self._focus.name})"
                             f" centred size={share}% expand popped={popped_mode}")
        if not _stamped:
            _stamped = True
            print(f"[WebPanels] window={self.window_stamp}", flush=True)

    # -- keeping up with the controller -------------------------------------------

    def _sync(self, key: str) -> None:
        if self._closed or not is_instance(key):
            return
        key = key_of(key)
        st = self._panels.state(key)
        mine = [d for d in self._docked.values() if d.key == key]
        if st.presentation == S.DOCKED and st.strip:
            # Its popped-out window lets the page go first, for the docked
            # window to have it before it is shown (_open_docked).
            self._close_popped(key)
            here = self._docked.get(st.strip)
            if here is not None and here.key != key:
                self._close_docked(st.strip, give_back=True)    # the other site's
            for d in mine:
                if d.strip != st.strip:
                    self._close_docked(d.strip, give_back=True)
            if st.strip not in self._docked:
                self._open_docked(key, st.strip)
                if st.strip not in self._docked:
                    return
        else:
            # Popping out hands the keyboard to the new window, not the game.
            for d in mine:
                self._close_docked(d.strip, give_back=st.presentation != S.WINDOW)
        if st.presentation == S.WINDOW:
            if key not in self._popped:
                self._open_popped(key)
        elif key in self._popped:
            self._close_popped(key)
        self._refresh(key)

    def _refresh(self, key: str) -> None:
        """Every window that shows the instance: the view, the page, the address."""
        view = self._panels.page_view(key)
        page = self._page(key)
        address = self._panels.page_notice(key) or address_line(self._panels.page_url(key))
        back = self._panels.can_go_back(key)
        hosts = []
        for d in self._docked.values():
            if d.key == key:
                hosts.append(d.card.host)
                d.card.set_address(address)
                d.card.set_back(back)
        win = self._popped.get(key)
        if win is not None:
            hosts.append(win.host)
            win.set_address(address)
            win.set_back(back)
            win.set_can_dock(self._panels.can_dock(key))
        for host in hosts:
            host.set_view(view)
            self._park_page(host.set_page(page))

    def _page(self, key: str):
        """The engine's page widget, asked for afresh on every change and
        never kept: an engine deletes it when the instance unloads, on
        Disconnect and at shutdown, and has none until it loads. None while
        the site is off or the instance unloaded (no third-party page exists
        before the player's opt-in)."""
        st = self._panels.state(key)
        if not st.connected or st.load == S.UNLOADED:
            return None
        try:
            page = self._panels.page_widget(key)
        except Exception as exc:  # noqa: BLE001
            print(f"[WebPanels] page for {key} unavailable: {exc!r}")
            return None
        if page is None or not _alive(page):
            return None
        if not page.property(_HOOKED):
            signal = getattr(page, "urlChanged", None)
            if signal is not None:
                try:
                    signal.connect(lambda *_a, k=key: self._address_changed(k))
                    page.setProperty(_HOOKED, True)
                except Exception:  # noqa: BLE001
                    pass
        return page

    def _address_changed(self, key: str) -> None:
        """The page moved: its address, and where Back would take it."""
        if self._closed:
            return
        address = self._panels.page_notice(key) or address_line(self._panels.page_url(key))
        back = self._panels.can_go_back(key)
        for d in self._docked.values():
            if d.key == key:
                d.card.set_address(address)
                d.card.set_back(back)
        win = self._popped.get(key)
        if win is not None:
            win.set_address(address)
            win.set_back(back)

    def _park_page(self, page) -> None:
        """A page no window shows waits, hidden, in a holder that is never
        shown (still loaded, never taking focus)."""
        if page is not None and _alive(page):
            page.hide()
            page.setParent(self._park)

    def _strips_updated(self) -> None:
        for key, win in self._popped.items():
            win.set_can_dock(self._panels.can_dock(key))
            win.set_toon(self._panels.toon_label(key))

    # -- the docked windows: at most one per strip --------------------------------------

    def _open_docked(self, key: str, strip: str) -> None:
        host = self._panels.strip_host()
        strip_surface = host.surface(strip) if host is not None else None
        if strip_surface is None:
            self._panels.close_docked(strip)        # nothing to hang under
            return
        card = DockedCard(site(site_of(key)), strip_surface.strip.style_name())
        surface = DockedSurface(strip_surface.strategy, strip_surface.backend, card, self._focus)
        # Presses and keys are watched on this window alone, as its native
        # window gets them (before the widget under the pointer does). Never
        # an application event filter: with one, the pointer events
        # QtWebEngine forwards to its internal window crash the process.
        filter_native_window(surface, self)
        d = _Docked(key, strip, card, surface, strip_surface)
        self._docked[strip] = d
        panels = self._panels
        card.pop_out_clicked.connect(lambda k=key: panels.pop_out(k))
        card.back_clicked.connect(lambda k=key: panels.go_back(k))
        card.browser_clicked.connect(lambda k=key: panels.open_in_browser(k))
        card.close_clicked.connect(lambda k=key: panels.close_window(k))
        card.expand_clicked.connect(lambda s=strip: self._toggle_expanded(s))
        self._wire_host(card.host, key)
        surface.close_requested.connect(lambda k=key: panels.close_window(k))
        surface.minimized.connect(lambda s=strip: self._game_gone(s))
        presented = lambda shown, s=strip: self._strip_presented(s, shown)  # noqa: E731
        moved = lambda s=strip: self._place_docked(s, fresh_screen=True)    # noqa: E731
        dragged = lambda _on, s=strip: self._place_docked(s, fresh_screen=True)  # noqa: E731
        signals = [(strip_surface.presentation_changed, presented),
                   (strip_surface.geometry_applied, moved)]
        if hasattr(strip_surface, "dragging_changed"):
            signals.append((strip_surface.dragging_changed, dragged))
        for signal, slot in signals:
            signal.connect(slot)
            d.connections.append((signal, slot))
        self._ensure_companion(getattr(host, "follower", None))
        # The page goes in before the window is first made: a page that draws
        # on the GPU put into a window already shown makes Qt replace that
        # window (PopoverSurface, "a native window made again"), a second map
        # and a flicker on every docked open of a loaded site.
        self._refresh(key)
        self._place_docked(strip, fresh_screen=True)
        self._sync_watch()

    def _wire_host(self, host, key: str) -> None:
        panels = self._panels
        self.watch_first_page(host)
        host.connect_clicked.connect(lambda k=key: panels.connect_site(site_of(k)))
        host.not_now_clicked.connect(lambda k=key: panels.close_window(k))
        host.retry_clicked.connect(lambda k=key: panels.retry(k))
        host.browser_clicked.connect(lambda k=key: panels.open_in_browser(k))

    def watch_first_page(self, host) -> None:
        """Every place that shows a site page calls this, the first-launch
        sign-in steps (utils/extras/flow.py) included."""
        if self._notice_pending:
            host.live_page_visible.connect(self._first_visible_page)

    def _first_visible_page(self):
        # Preload and Connect cards have no visible page. Claim the first
        # one before changing layout, which can cause another show event.
        if not self._notice_pending or self._settings is None:
            return
        self._notice_pending = False
        if not self._settings.get(sk.LEGACY_BROWSER_NOTICE_SHOWN, False):
            self.sender().show_legacy_notice()
            self._settings.set(sk.LEGACY_BROWSER_NOTICE_SHOWN, True)

    def _close_docked(self, strip: str, give_back: bool) -> None:
        d = self._docked.pop(strip, None)
        if d is None:
            return
        for signal, slot in d.connections:
            try:
                signal.disconnect(slot)
            except (RuntimeError, TypeError):
                pass
        self._park_page(d.card.host.release_page())
        give_back = give_back and not self._click_away_closing
        try:
            self._focus.release(d.surface, d.strip, give_back)
        except Exception as exc:  # noqa: BLE001
            print(f"[WebPanels] focus hand-back failed: {exc!r}")
        d.surface.dismiss()
        self._sync_watch()

    def _toggle_expanded(self, strip: str) -> None:
        d = self._docked.get(strip)
        if d is not None:
            d.card.set_expanded(not d.card.is_expanded())
            self._place_docked(strip)

    def _strip_presented(self, strip: str, shown: bool) -> None:
        d = self._docked.get(strip)
        if d is None:
            return
        if shown:
            self._place_docked(strip, fresh_screen=True)
            return
        host = self._panels.strip_host()
        try:
            absent = bool(host is not None and host.window_absent(strip))
        except Exception:  # noqa: BLE001
            absent = False
        if absent:
            self._game_gone(strip)          # minimised or closed: close
        else:
            d.surface.conceal(immediate=True)   # moving or covered: wait

    def _game_gone(self, strip: str) -> None:
        if strip in self._docked:
            self._panels.close_docked(strip)

    def _place_docked(self, strip: str, fresh_screen: bool = False) -> None:
        d = self._docked.get(strip)
        if d is None:
            return
        strip_surface = d.strip_surface
        if not _alive(strip_surface):
            self._panels.close_docked(strip)
            return
        dragging = getattr(strip_surface, "is_dragging", None)
        if not strip_surface.is_presented() or (callable(dragging) and dragging()):
            # Moving or covered (the game window, or the player dragging the
            # strip): hidden until the strip settles, then placed again.
            if d.surface.isVisible():
                d.surface.conceal(immediate=True)
            return
        anchor = self._panels.anchor_rect(d.site, strip)
        if anchor is None:
            # The emblem is gone (a narrow game window drops the group).
            self._panels.close_docked(strip)
            return
        d.card.set_style(strip_surface.strip.style_name())
        if fresh_screen or d.screen is None:
            d.screen = self._screen_rect(anchor)
        gap = int(round(DockedCard.ANCHOR_GAP))
        client = getattr(strip_surface, "client_logical", None)
        within = client() if callable(client) else None
        if within is not None and within.isEmpty():
            within = None
        if d.card.is_expanded() and within is None:
            d.card.set_expanded(False)          # no game window to cover
        if d.card.is_expanded():
            # Expanded: the game window's whole client area, over the strip.
            d.card.set_card_size(within.width(), within.height())
            self._gate_before_present(d, within.topLeft())
            d.surface.present(within.topLeft(), int(strip_surface.winId()))
            return
        box_fn = getattr(strip_surface, "box_rect", None)
        box = box_fn() if callable(box_fn) else None
        vertical = getattr(strip_surface, "is_vertical", None)
        column = callable(vertical) and vertical()
        if within is not None:
            spans = ((0, box.height()) if column else (box.width(), 0)) if box else (0, 0)
            d.card.set_card_size(*S.docked_card_size(within.width(), within.height(), spans))
        if column:
            # A column: beside it, facing the middle of the game window,
            # centred down the column, kept inside; the caret at the emblem.
            d.card.set_side(inward_side(anchor, within, d.screen))
            card = d.card.card_rect().toAlignedRect()
            halo = (card.top(), d.card.sizeHint().height() - 1 - card.bottom())
            span = (QRect(anchor.left(), box.top(), anchor.width(), box.height())
                    if box is not None else None)
            spot = place_beside(anchor, d.card.sizeHint(), d.screen, gap=gap, within=within,
                                halo=halo, centre_on=span)
            d.card.set_side(spot.side)
            d.card.set_caret_y(spot.caret_y)
            self._present_docked(d, spot.pos)
            return
        # A row: under it (over it with no room below), centred on the
        # whole strip whichever emblem opened it, the caret at the emblem.
        span = (QRect(box.left(), anchor.top(), box.width(), anchor.height())
                if box is not None else None)
        d.card.set_flipped(False)
        halo = int(round(d.card.card_rect().left()))
        spot = place_popover(anchor, d.card.sizeHint(), d.screen, gap=gap, align=CENTER,
                             within=within, centre_on=span, halo=halo)
        if spot.flipped:
            d.card.set_flipped(True)
            spot = place_popover(anchor, d.card.sizeHint(), d.screen, gap=gap, align=CENTER,
                                 within=within, centre_on=span, halo=halo)
        d.card.set_caret_x(spot.caret_x)
        self._present_docked(d, spot.pos)

    def _present_docked(self, d: _Docked, pos: QPoint) -> None:
        """Under (or beside) the strip. Where the card hangs is where its
        popped-out window first opens, even when popped out expanded."""
        card = d.card.card_rect().toAlignedRect()
        self._docked_rect[d.key] = QRect(pos + card.topLeft(), card.size())
        self._gate_before_present(d, pos)
        d.surface.present(pos, int(d.strip_surface.winId()))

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

    def _shown(self) -> list[_Docked]:
        return [d for d in self._docked.values() if d.surface.isVisible()]

    def _own_ids(self) -> list[int]:
        return [int(d.surface.winId()) for d in self._shown()]

    def _sweep(self, strategy, own) -> None:
        for d in self._shown():
            d.surface.set_visible_region(
                strategy.visible_region(d.surface.geometry(), d.strip, own, clip=False))

    def _refresh_presentation(self) -> None:
        for d in self._shown():
            d.surface.refresh_presentation()

    # -- click away, and the keyboard ---------------------------------------------------

    def _sync_watch(self) -> None:
        if self._closed:
            return
        if self._docked and self._panels.close_on_click_away():
            self._watch.watch(self._inside)
        else:
            self._watch.stop()

    def _inside(self, point: QPoint) -> bool:
        """In a docked card, or on any web emblem of any strip (whose own
        click opens, swaps or closes a window). Several toons' windows are
        used side by side: a press in one, or opening another, is not away
        from the rest. Anywhere else (a game, another strip block, the
        desktop) is away from all of them."""
        if not self._docked:
            return True
        for d in self._docked.values():
            card = d.card.card_rect().toAlignedRect().adjusted(-8, -8, 8, 8)  # and its caret
            if QRect(d.surface.mapToGlobal(card.topLeft()), card.size()).contains(point):
                return True
            # The move grip of the strip it hangs from: a drag hides the
            # window and puts it back under the strip's new place.
            grip = getattr(d.strip_surface, "grip_global", None)
            grip = grip() if callable(grip) and _alive(d.strip_surface) else None
            if grip is not None and grip.adjusted(-2, -2, 2, 2).contains(point):
                return True
        for strip in self._panels.strips():
            for sid in self._panels.strip_sites(strip.game):
                anchor = self._panels.anchor_rect(sid, strip.window_id)
                if anchor is not None and anchor.adjusted(-2, -2, 2, 2).contains(point):
                    return True
        return False

    def _click_away(self) -> None:
        if not self._docked:
            return
        # The click went to another window: the keyboard follows the click.
        self._click_away_closing = True
        try:
            self._panels.close_docked()
        finally:
            self._click_away_closing = False

    def eventFilter(self, obj, event) -> bool:
        """A docked window's native window: a press inside takes the
        keyboard; Esc closes it and Back's key (Alt+Left, Cmd+[) goes back,
        before the page sees the key (Esc shrinks an expanded one first).
        Keys are taken here, not by a
        shortcut: a docked window may hold the keyboard without being Qt's
        active window (utils/webpanels/focus.py)."""
        kind = event.type()
        if kind not in (QEvent.MouseButtonPress, QEvent.KeyPress):
            return False
        d = next((d for d in self._docked.values()
                  if _alive(d.surface) and obj is d.surface.windowHandle()), None)
        if d is None:
            return False
        if kind == QEvent.MouseButtonPress:
            self._focus.take(d.surface)
        elif event.key() == Qt.Key_Escape and not event.isAutoRepeat():
            if d.card.is_expanded():
                self._toggle_expanded(d.strip)      # back under the strip first
            else:
                self._panels.close_window(d.key)
            return True
        elif is_back_key(event):
            self._panels.go_back(d.key)
            return True
        return False

    # -- popped out: any number, one per instance -------------------------------------------

    def _native_title_bar(self) -> bool:
        try:
            return bool(self._settings.get("use_system_title_bar", False))
        except Exception:  # noqa: BLE001
            return False

    def _open_popped(self, key: str) -> None:
        st = self._panels.state(key)
        win = PoppedWindow(site(site_of(key)), native_title_bar=self._native_title_bar())
        win.set_toon(self._panels.toon_label(key))
        win.setGeometry(self._popped_geometry(key, st, win))
        panels = self._panels
        win.dock_clicked.connect(lambda k=key: panels.dock(k))
        win.back_clicked.connect(lambda k=key: panels.go_back(k))
        win.browser_clicked.connect(lambda k=key: panels.open_in_browser(k))
        win.close_requested.connect(lambda k=key: panels.close_window(k))
        win.geometry_settled.connect(lambda k=key: self._save_geometry(k))
        self._wire_host(win.host, key)
        self._popped[key] = win
        self._refresh(key)
        self._show_popped(win)

    def _popped_geometry(self, key: str, st, win: PoppedWindow) -> QRect:
        """Where it was last; else where its docked window was, at its size;
        else the panel's size in the middle of the screen, a step right and
        down for each toon after the first."""
        if st.window_geometry is not None:
            x, y, w, h = st.window_geometry
            saved = QRect(x, y, w, h)
            if self._on_screen(saved):
                return saved
        was = self._docked_rect.get(key)
        if was is not None:
            return was
        page_w, page_h = st.panel_size
        size = win.page_size_for(int(page_w - 2 * (BORDER + PAGE_PAD)), int(page_h))
        screen = QGuiApplication.screenAt(QGuiApplication.primaryScreen().geometry().center()) \
            if QGuiApplication.primaryScreen() is not None else None
        area = screen.availableGeometry() if screen is not None else QRect(0, 0, 1280, 800)
        step = CASCADE * slot_of(key)
        return QRect(area.center() - QPoint(size.width() // 2, size.height() // 2)
                     + QPoint(step, step), size)

    @staticmethod
    def _on_screen(rect: QRect) -> bool:
        """A saved place is used only while a screen still shows it (a
        monitor may have gone)."""
        return QGuiApplication.screenAt(rect.center()) is not None

    def _save_geometry(self, key: str) -> None:
        win = self._popped.get(key)
        if win is None or not win.isVisible() or win.isMaximized() or win.isMinimized():
            return
        g = win.geometry()
        self._panels.set_window_geometry(key, (g.x(), g.y(), g.width(), g.height()))

    def _close_popped(self, key: str) -> None:
        win = self._popped.get(key)
        if win is None:
            return
        self._save_geometry(key)
        self._popped.pop(key, None)
        self._park_page(win.host.release_page())
        win.dispose()

    def _raise(self, key: str) -> None:
        win = self._popped.get(key_of(key))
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
                    from utils.x11_display import open_display
                    from utils.x11_frameless_bootstrap import detect_wm_name
                    d = open_display()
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
        for strip in list(self._docked):
            self._close_docked(strip, give_back=False)
        for key in list(self._popped):
            self._close_popped(key)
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
