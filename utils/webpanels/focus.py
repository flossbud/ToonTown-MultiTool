"""Keyboard focus for the docked web window, one policy per strip platform.

Every other strip surface never takes focus. The docked web window must:
the player types on the site. Three rules hold everywhere: showing it (and
loading a site in the background) never takes focus; a press inside it
does; closing it gives the keyboard back to its game window, unless the
player has already clicked somewhere else.

  x11-transient       The window is the popovers' managed, transient window
                      without WindowDoesNotAcceptFocus, so the window
                      manager gives it focus on a click (click-to-focus).
                      It is mapped with WA_ShowWithoutActivating, which Qt
                      maps with _NET_WM_USER_TIME 0: no focus on map. On
                      close, the game window is activated with a
                      _NET_ACTIVE_WINDOW request (source: pager).
  win32 / cocoa gate  The window stays the popovers' non-activating window
                      (WS_EX_NOACTIVATE tool window / non-activating
                      NSPanel). A press inside it starts the backend's key
                      session, the mechanism the strip's key capture already
                      uses: Windows drops NOACTIVATE and brings it to the
                      foreground, macOS makes the panel key without
                      activating the app. Closing ends the session, which
                      hands the foreground back (Windows) or the key status
                      back to the game's app (macOS).
  floating            Anything else (and offscreen tests): focusable, Qt
                      activates it on a press, nothing to give back.
"""
from __future__ import annotations

import sys

from PySide6.QtCore import Qt

from utils.overlay import key_session


class FocusPolicy:
    name = "focusable"

    def window_flags(self, flags):
        return flags & ~Qt.WindowDoesNotAcceptFocus

    def take(self, window) -> None:
        """A press landed inside the window."""
        try:
            if not window.isActiveWindow():
                window.activateWindow()
        except RuntimeError:
            pass

    def holds(self, window) -> bool:
        """True while the window has the keyboard."""
        try:
            return bool(window.isActiveWindow())
        except RuntimeError:
            return False

    def release(self, window, game_wid: str | None, give_back: bool) -> None:
        """The window is about to close. `give_back`: hand the keyboard to
        the game window (only when the window still holds it)."""

    def held(self, window) -> bool:
        """True while a key session is open for the window, whichever native
        window it is on now."""
        return False

    def carry(self, window) -> None:
        """Qt gave the window a new native window while it had a key
        session: the session goes on in the new one."""


class X11Focus(FocusPolicy):
    name = "focusable, click-to-focus"

    def release(self, window, game_wid, give_back) -> None:
        if not (give_back and game_wid and self.holds(window)):
            return
        try:
            requester = int(window.winId())
        except (RuntimeError, TypeError, ValueError):
            requester = 0
        x11_activate(game_wid, requester)


class KeySessionFocus(FocusPolicy):
    name = "non-activating, key session on press"

    def __init__(self) -> None:
        self._held: set[int] = set()

    def window_flags(self, flags):
        return flags                  # stays WindowDoesNotAcceptFocus

    def take(self, window) -> None:
        if id(window) in self._held and self.holds(window):
            return
        if key_session.begin(window):
            self._held.add(id(window))

    def holds(self, window) -> bool:
        if id(window) not in self._held:
            return False
        if sys.platform == "win32":
            try:
                import ctypes
                return int(ctypes.windll.user32.GetForegroundWindow() or 0) == int(window.winId())
            except Exception:
                return True
        if sys.platform == "darwin":
            try:
                backend = key_session._get_backend()
                win = backend._nswindow(window)
                return bool(win is not None and win.isKeyWindow())
            except Exception:
                return True
        return super().holds(window)

    def release(self, window, game_wid, give_back) -> None:
        if id(window) not in self._held:
            return
        restore = bool(give_back and self.holds(window))
        self._held.discard(id(window))
        key_session.end(window, restore=restore)

    def held(self, window) -> bool:
        return id(window) in self._held

    def carry(self, window) -> None:
        if id(window) not in self._held:
            return
        if not key_session.carry(window):
            # The new window did not get the keyboard: no session, and the
            # window is non-activating again (the player clicks to type).
            self._held.discard(id(window))
            key_session.end(window, restore=False)


def pick_focus_policy(strategy) -> FocusPolicy:
    name = getattr(strategy, "name", "")
    if name == "x11-transient":
        return X11Focus()
    if name in ("win32-topmost-gate", "cocoa-panel-gate"):
        return KeySessionFocus()
    return FocusPolicy()


def _user_time(display, xid: int) -> int:
    """The X server time of the last input our window saw (Qt keeps it in
    _NET_WM_USER_TIME, on its user-time window); 0 if it cannot be read."""
    if not xid:
        return 0
    try:
        from Xlib import Xatom
        win = display.create_resource_object("window", int(xid))
        holder = win.get_full_property(display.intern_atom("_NET_WM_USER_TIME_WINDOW"),
                                       Xatom.WINDOW)
        if holder is not None and holder.value:
            win = display.create_resource_object("window", int(holder.value[0]))
        prop = win.get_full_property(display.intern_atom("_NET_WM_USER_TIME"),
                                     Xatom.CARDINAL)
        return int(prop.value[0]) if prop is not None and prop.value else 0
    except Exception:
        return 0


def x11_activate(game_wid, requester: int = 0) -> bool:
    """Ask the window manager to activate the game window, as a pager does
    (source indication 2), so focus-stealing prevention lets it through."""
    try:
        from Xlib import X, protocol
        from utils.x11_display import open_display
        d = open_display()
    except Exception:
        return False
    try:
        root = d.screen().root
        target = d.create_resource_object("window", int(game_wid))
        event = protocol.event.ClientMessage(
            window=target, client_type=d.intern_atom("_NET_ACTIVE_WINDOW"),
            data=(32, [2, _user_time(d, requester) or X.CurrentTime, int(requester or 0), 0, 0]))
        root.send_event(event, event_mask=X.SubstructureRedirectMask | X.SubstructureNotifyMask)
        d.flush()
        return True
    except Exception:
        return False
    finally:
        try:
            d.close()
        except Exception:
            pass
