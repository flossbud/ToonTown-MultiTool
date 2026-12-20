"""
Xlib-based input backend for ToonTown MultiTool.

Replaces xdotool keydown/keyup/key calls with direct Xlib send_event calls
from within the Python process. Since the process is already authorized
through the GNOME RemoteDesktop portal, no per-subprocess auth dialogs
appear.

Window discovery still uses xdotool (search, getwindowpid) as those don't
trigger the portal. Geometry lookups use Xlib directly (fix #6).
"""

from __future__ import annotations

import threading
from functools import wraps

from Xlib import X, XK, error
from Xlib.protocol import event as xevent

from utils.x11_display import open_display
from utils.hold_delivery import after_delivery


# Map xdotool-style modifier names to X modifier masks
MODIFIER_MASKS = {
    "shift":   X.ShiftMask,
    "ctrl":    X.ControlMask,
    "alt":     X.Mod1Mask,
}


# The modifier rows Num Lock may sit in: Mod1 to Mod5 (Shift, Lock and
# Control are never a lock key's row; Mod2 on most setups).
_MOD_ROWS = range(3, 8)


def _serialized(method):
    """Keep the whole request, reply and flush on one thread at a time."""
    @wraps(method)
    def call(self, *args, **kwargs):
        reason = None
        try:
            with self._display_lock:
                self._depth += 1
                try:
                    return method(self, *args, **kwargs)
                finally:
                    self._depth -= 1
                    if not self._depth:
                        reason, self._pending_error = self._pending_error, None
        finally:
            if reason:
                _report(reason)
    return call


def _failure_reason(operation: str, exc: Exception) -> str:
    """Copy only plain diagnostics. An X error can carry a live resource."""
    try:
        code = getattr(exc, "code", None)
        if type(code) is not int:
            code = getattr(exc, "errno", None)
    except Exception:
        code = None  # Even an incomplete X error must not break cleanup.
    detail = f", code {code}" if type(code) is int else ""
    return f"{operation} ({type(exc).__name__}{detail})."


def _report(reason: str | None) -> None:
    if reason:
        after_delivery(_write_report, reason)


def _write_report(reason: str) -> None:
    try:
        print(f"[Input] {reason}", flush=True)
    except (OSError, ValueError):
        pass  # A closed output stream must not affect a release or teardown.


class XlibBackend:
    """One leaf lock per connection, also used for connect and close.

    Only Xlib calls and local computation under it. Never wait on another
    app lock, signal Qt, call a service or let a window or reply escape.
    RLock lets a tap include both sends and an owner read include XRes.
    Two concurrent readers can consume each other's replies and leave
    the GUI waiting in select while the keyboard is grabbed.
    """

    def __init__(self):
        self._display_lock = threading.RLock()
        self._depth = 0
        self._pending_error = None
        self._x_failed = False
        self._awaiting_delivery = False
        self._display = None
        self._xres_failed = False
        # The modifier bit Num Lock sets, read from the server's modifier
        # mapping at the first send and again when it changes; None: unread.
        self._num_lock_mask = None

    @_serialized
    def connect(self):
        self._display = open_display()
        self._display.set_error_handler(self._on_x_error)
        self._x_failed = self._awaiting_delivery = False
        self._xres_failed = False
        self._num_lock_mask = None

    def _on_x_error(self, exc, request):
        # python-xlib would write an unsolicited protocol error to stderr
        # while parsing a reply under our lock. Retain no X resources.
        if not self._x_failed:
            self._pending_error = _failure_reason("X11 rejected an input request", exc)
        self._x_failed = True
        self._awaiting_delivery = False

    def _delivery_checked(self):
        # Only a round trip after a send can confirm a clean delivery.
        # Repeated failures interleaved with unrelated reads stay quiet.
        if self._awaiting_delivery:
            self._x_failed = self._awaiting_delivery = False

    def disconnect(self) -> None:
        _, reason = self._disconnect()
        _report(reason)

    @_serialized
    def _disconnect(self) -> tuple[None, str | None]:
        try:
            if self._display:
                self._display.close()
        except Exception as exc:
            return None, _failure_reason("Could not close the X11 input connection", exc)
        finally:
            self._display = None
        return None, None

    @_serialized
    def get_window_x(self, win_id_str: str) -> int | None:
        """Get window X position via Xlib — no subprocess needed.

        Returns the raw translate_coords value. On XWayland compositors this
        may be negated; the caller (assign_windows) corrects for that by
        looking at all positions as a batch.
        """
        if not self._display:
            return None
        try:
            win = self._display.create_resource_object("window", int(win_id_str))
            coords = win.translate_coords(self._display.screen().root, 0, 0)
            return coords.x
        except Exception:
            return None

    def get_window_pid(self, win_id_str: str) -> int | None:
        """Get the host PID for a window using the XRes extension.

        Returns the real host-namespace PID even for Flatpak/containerized
        clients, since the X server always sees the true PID.
        Returns None if XRes is unavailable or the query fails.
        """
        pid, reason = self._read_pid(win_id_str)
        _report(reason)
        return pid

    @_serialized
    def _read_pid(self, win_id_str: str) -> tuple[int | None, str | None]:
        # This also runs inside _window_owner's lock. Decide once per
        # failure episode here, let the outer public caller print the line.
        if not self._display:
            return None, None
        try:
            from utils.x11_discovery import xres_client_pid
            pid = xres_client_pid(self._display, win_id_str)
        except Exception as exc:
            if self._xres_failed:
                return None, None
            self._xres_failed = True
            return None, _failure_reason("Could not identify the window owner with XRes", exc)
        if pid is not None:
            self._xres_failed = False
        return pid, None

    def window_owner(self, win_id_str: str) -> int | None:
        """The process that owns the window: None when the window no longer
        exists, 0 when it is there but its owner cannot be read (see
        InputService._window_owner). XRes names the client that holds the
        id, so a freed id that a new client has taken reads as the new one."""
        owner, reason = self._window_owner(win_id_str)
        _report(reason)
        return owner

    @_serialized
    def _window_owner(self, win_id_str: str) -> tuple[int | None, str | None]:
        if not self._display:
            return 0, None
        try:
            win = self._display.create_resource_object("window", int(win_id_str))
            win.get_geometry()
        except (error.BadWindow, error.BadDrawable):
            return None, None
        except Exception:
            return 0, None
        pid, reason = self._read_pid(win_id_str)
        return (int(pid) if pid else 0), reason

    @_serialized
    def _keycode_for(self, keysym_str: str):
        """Convert an xdotool-style keysym string to an X keycode."""
        ks = XK.string_to_keysym(keysym_str)
        if not ks and len(keysym_str) == 1:
            ks = ord(keysym_str)
        if not ks:
            return None
        kc = self._display.keysym_to_keycode(ks)
        return kc if kc else None

    @_serialized
    def key_physically_down(self, keysym_str: str):
        """Tri-state physical-key check via XQueryKeymap.

        Returns True if the key is currently held, False if it is up, or None
        when the answer is unknown (no display, unmappable keysym, or query
        failure) so callers can fall back to their default behavior rather than
        guess. Querying the server's keymap is a direct physical-state read and
        is unaffected by the GrabModeAsync movement grab (no freeze). Reads share the
        same connection lock as key delivery and shutdown."""
        if not self._display:
            return None
        try:
            ks = XK.string_to_keysym(keysym_str)
            if not ks and len(keysym_str) == 1:
                ks = ord(keysym_str)
            if not ks:
                return None
            # All keycodes that map to this keysym (handles duplicate/layout keys).
            keycodes = []
            try:
                for item in self._display.keysym_to_keycodes(ks):
                    kc = item[0] if isinstance(item, (tuple, list)) else item
                    keycodes.append(kc)
            except Exception:
                keycodes = []
            if not keycodes:
                kc = self._display.keysym_to_keycode(ks)
                if kc:
                    keycodes = [kc]
            if not keycodes:
                return None
            km = self._display.query_keymap()
            self._delivery_checked()
            if not isinstance(km, (list, tuple)) or len(km) != 32:
                return None
            for kc in keycodes:
                if 0 <= kc <= 255 and (km[kc >> 3] & (1 << (kc & 7))):
                    return True
            return False
        except Exception:
            return None

    def _modifier_mask(self, modifiers: list) -> int:
        mask = 0
        for m in modifiers:
            mask |= MODIFIER_MASKS.get(m.lower(), 0)
        return mask

    # ── Lock keys ──────────────────────────────────────────────────────
    # A key press from the keyboard carries the server's lock state: Caps
    # Lock (the Lock modifier) and Num Lock (the modifier it is mapped to).
    # The window reads the key with it: a letter types a capital with Caps
    # Lock on, a numpad key is a digit with Num Lock on (Panda3D reads
    # KP_End with Num Lock as "1", without it as "end"). A sent key carries
    # the same bits, read from the server at the send, so a background
    # window reads it as the focused window reads the player's own press.
    # Only the lock bits are copied: the modifiers that are held (Shift,
    # Control, Alt) are the router's to send, as before.

    @_serialized
    def _read_num_lock_mask(self) -> int:
        try:
            codes = set()
            for item in self._display.keysym_to_keycodes(XK.XK_Num_Lock):
                codes.add(item[0] if isinstance(item, (tuple, list)) else item)
            if not codes:
                return 0
            rows = self._display.get_modifier_mapping()
            for row in _MOD_ROWS:
                if codes & set(rows[row]):
                    return 1 << row
        except Exception:
            pass
        return 0

    @_serialized
    def _mapping_changed(self) -> bool:
        """Take this connection's events (it selects none, but the server
        sends every client MappingNotify) and say whether a mapping changed.
        A keyboard mapping change also refreshes python-xlib's keycode table,
        so a keysym is looked up in the layout in use."""
        changed = False
        try:
            # The events queued now, no more: the drain cannot wait.
            for _ in range(min(int(self._display.pending_events()), 256)):
                ev = self._display.next_event()
                if ev.type != X.MappingNotify:
                    continue
                if ev.request == X.MappingKeyboard:
                    self._display.refresh_keyboard_mapping(ev)
                    changed = True
                elif ev.request == X.MappingModifier:
                    changed = True
        except Exception:
            pass
        return changed

    @_serialized
    def lock_stamp(self) -> str:
        """The startup line: sent keys carry the lock keys, and the modifier
        Num Lock is on. Call on the thread that sends."""
        if self._display and self._num_lock_mask is None:
            self._num_lock_mask = self._read_num_lock_mask()
        row = {1 << r: f"Mod{r - 2}" for r in _MOD_ROWS}.get(self._num_lock_mask or 0, "none")
        return f"[Input] sent keys carry Caps Lock and Num Lock (Num Lock is {row})"

    @_serialized
    def _lock_state(self) -> int:
        """The lock bits the keyboard has now (0 when they cannot be read:
        a key is then sent as before)."""
        if self._mapping_changed() or self._num_lock_mask is None:
            self._num_lock_mask = self._read_num_lock_mask()
        try:
            mask = int(self._display.screen().root.query_pointer().mask)
            self._delivery_checked()
        except Exception:
            return 0
        return mask & (X.LockMask | self._num_lock_mask)

    @_serialized
    def _send(self, win_id_str: str, event_type: int, keysym_str: str, state: int = 0) -> bool:
        if not self._display:
            return False
        try:
            # Read first: it takes a mapping change, so the keycode below is
            # the layout's in use.
            locks = self._lock_state()
            kc = self._keycode_for(keysym_str)
            if not kc:
                return False
            win = self._display.create_resource_object("window", int(win_id_str))
            cls = xevent.KeyPress if event_type == X.KeyPress else xevent.KeyRelease
            ev = cls(time=X.CurrentTime, root=self._display.screen().root,
                     window=win, same_screen=1, child=X.NONE, root_x=0, root_y=0,
                     event_x=0, event_y=0, state=state | locks, detail=kc)
            win.send_event(ev, propagate=True)
            self._awaiting_delivery = True
            self._display.flush()
            return True
        except error.BadWindow:
            return False
        except Exception:
            return False

    def send_keydown(self, win_id_str: str, keysym_str: str, state: int = 0,
                     modifiers=None) -> bool:
        """modifiers: modifier keysyms down (Shift_L...), carried in the
        event's state as the server would for a real press."""
        return self._send(win_id_str, X.KeyPress, keysym_str,
                          state | self._mask_for_keysyms(modifiers))

    def send_keyup(self, win_id_str: str, keysym_str: str, state: int = 0,
                   modifiers=None) -> bool:
        return self._send(win_id_str, X.KeyRelease, keysym_str,
                          state | self._mask_for_keysyms(modifiers))

    def _mask_for_keysyms(self, modifiers) -> int:
        if not modifiers:
            return 0
        names = {"Shift": "shift", "Control": "ctrl", "Alt": "alt"}
        return self._modifier_mask([names[m.split("_")[0]] for m in modifiers
                                    if m.split("_")[0] in names])

    @_serialized
    def send_key(self, win_id_str: str, keysym_str: str, modifiers: list = None) -> bool:
        state = self._modifier_mask(modifiers) if modifiers else 0
        if not self._send(win_id_str, X.KeyPress, keysym_str, state): return False
        self._display.flush()
        return self._send(win_id_str, X.KeyRelease, keysym_str, state)

    # ── Pointer events (click sync) ────────────────────────────────────
    # Spike-resolved delivery mode: True = ButtonPressMask/etc.,
    # False = event_mask=0 (deliver to the window's creator client).
    _POINTER_MASKED = True

    @_serialized
    def _send_pointer_event(self, win_id_str: str, ev_cls, mask: int,
                            x: int, y: int, root_x: int, root_y: int,
                            detail: int, state: int, time: int) -> bool:
        if not self._display:
            return False
        try:
            win = self._display.create_resource_object("window", int(win_id_str))
            ev = ev_cls(
                # X.CurrentTime == 0; the sentinel passes through verbatim
                # (SendEvent never substitutes server time).
                time=time,
                root=self._display.screen().root,
                window=win,
                same_screen=1,
                child=X.NONE,
                root_x=root_x, root_y=root_y,
                event_x=x, event_y=y,
                state=state,
                detail=detail,
            )
            win.send_event(ev, propagate=False,
                           event_mask=(mask if self._POINTER_MASKED else 0))
            self._awaiting_delivery = True
            self._display.flush()
            return True
        except error.BadWindow:
            return False
        except Exception:
            return False

    def send_button_press(self, win_id_str: str, x: int, y: int,
                          root_x: int, root_y: int, button: int = 1,
                          state: int = 0, time: int = 0) -> bool:
        return self._send_pointer_event(
            win_id_str, xevent.ButtonPress, X.ButtonPressMask,
            x, y, root_x, root_y, button, state, time)

    def send_button_release(self, win_id_str: str, x: int, y: int,
                            root_x: int, root_y: int, button: int = 1,
                            state: int = 0, time: int = 0) -> bool:
        return self._send_pointer_event(
            win_id_str, xevent.ButtonRelease, X.ButtonReleaseMask,
            x, y, root_x, root_y, button, state, time)

    def send_motion(self, win_id_str: str, x: int, y: int,
                    root_x: int, root_y: int,
                    state: int = 0, time: int = 0) -> bool:
        # Dragging clients select ButtonMotionMask/Button1MotionMask rather
        # than PointerMotionMask; the masked variant must cover all three.
        motion_mask = (X.PointerMotionMask | X.ButtonMotionMask
                       | X.Button1MotionMask)
        return self._send_pointer_event(
            win_id_str, xevent.MotionNotify, motion_mask,
            x, y, root_x, root_y, 0, state, time)

    @_serialized
    def sync(self):
        if self._display:
            self._display.sync()
            self._delivery_checked()
