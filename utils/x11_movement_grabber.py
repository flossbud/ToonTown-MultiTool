"""X11 passive grab on selected keysyms.

Why: CC's executable accepts both WASD and arrow keys for movement and
ignores attempts to remove arrows from its preferences.json keymap.
Locking CC to a single canonical keyset only works for the BACKGROUND
toon (which TTMT controls via the wine bridge). The FOCUSED window
still receives the conflicting keyset natively because the OS delivers
the keystroke before CC has a chance to filter it.

This module installs a passive XGrabKey for the conflicting keyset
(e.g. arrows when canonical=WASD). When a grabbed key fires, the X
server delivers it to TTMT first. A per-event callback decides whether
to:
  - consume the event (the key never reaches the focused window) and
    route it via TTMT's existing input pipeline, or
  - replay it via XAllowEvents(ReplayKeyboard) so the focused window
    receives it normally (e.g. when CC chat is open and the user is
    moving the chat cursor with arrows).

The grab is global to the X server. python-xlib is the same dep used
by utils/x11_discovery.py; no new requirements. Under XWayland the
grab still works for X11 client windows (CC under wine is X11), but
native Wayland windows are out of scope and unaffected.
"""

from __future__ import annotations

import queue as _queue
import threading
import time
from typing import Callable, Optional

from utils.x11_display import open_display
from utils.x11_heartbeat import gui_heartbeat
from utils.input_trace import trace as _itrace, ENABLED as _ITRACE

try:
    from Xlib import X, XK
    from Xlib.error import BadAccess, ConnectionClosedError
    _HAS_XLIB = True
except ImportError:
    _HAS_XLIB = False


# Full modifier permutations. XGrabKey registers a grab for an exact
# modifier mask, so we must enumerate every combination of the three
# common lock states (Caps, Num, Scroll) AND every combination of the
# user-controlled modifiers (Shift, Ctrl, Alt) the user might be in.
# Without the lock combos the grab silently misses when, e.g., NumLock
# is on. Without the user-modifier combos the grab silently misses
# when, e.g., the user is holding Shift to sprint (so Shift+Up reaches
# the focused CC window and moves the wrong toon).
def _modifier_combos():
    if not _HAS_XLIB:
        return ()
    locks = (0, X.LockMask, X.Mod2Mask, X.Mod5Mask)
    user_mods = (0, X.ShiftMask, X.ControlMask, X.Mod1Mask)
    lock_combos = set()
    for a in locks:
        for b in locks:
            for c in locks:
                lock_combos.add(a | b | c)
    user_combos = set()
    for a in user_mods:
        for b in user_mods:
            for c in user_mods:
                user_combos.add(a | b | c)
    combos = set()
    for lc in lock_combos:
        for uc in user_combos:
            combos.add(lc | uc)
    return tuple(sorted(combos))


_LOCK_MODIFIERS = _modifier_combos()

_ALL_MOVEMENT_KEYSYMS = ("w", "a", "s", "d", "Up", "Down", "Left", "Right")


def xlib_available() -> bool:
    """Probe whether the module can do anything at all."""
    return _HAS_XLIB


class MovementKeyGrabber:
    """Lifecycle:
      construct -> prepare() -> install_grabs(set) [...-> uninstall/install_grabs()] -> stop()

    All Xlib mutations happen on the event-loop thread via an internal
    action queue; install_grabs() and uninstall_grabs() are safe to call
    from any thread (typically Qt main thread from the active_window
    signal slot)."""

    # The X11 active grab redirects ALL keyboard events to the grabbing client,
    # so the focused window's non-movement keys must be re-delivered (the
    # router delivers every press the hook marked withheld: withholds_now,
    # services/key_events). Contrast Win32 (non-exclusive hook).
    needs_focused_passthrough = True
    WORKER_TIMEOUT_S = 2.0

    def __init__(self):
        self._display = None
        self._root = None
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self._ready = threading.Event()
        self._opened = False
        self._beat = None
        self._heartbeat_slot = None
        self.authorized_epoch = None
        self._live_epoch = None
        self._lost = False
        self._recovery_epoch = None
        self._install_refusal = None
        self._actions: "_queue.Queue[tuple]" = _queue.Queue()
        self._grabbed: list[tuple[int, int]] = []
        self._keycode_to_name: dict[int, tuple[str, str]] = {}
        self._current_canonical: Optional[str] = None
        self._on_key: Optional[Callable[[str, str], None]] = None
        self._on_passthrough: Optional[Callable[[str, str], None]] = None
        self._should_consume: Optional[Callable[[str], bool]] = None
        self._on_grabs_changed: Optional[Callable[[Optional[str]], None]] = None
        self._route_all: bool = False
        self._grab_ok: bool = False
        # When the grab last changed (monotonic): a press read within
        # MARK_UNSURE_S of it is traced (withholds_now).
        self._grab_changed_at: float = 0.0
        self._keyboard_grabbed: bool = False  # holding a persistent XGrabKeyboard
        self._hotkey_lookup: Optional[
            Callable[[int, int, Callable[[int], bool]], Optional[str]]] = None
        self._hotkey_dispatch_cb: Optional[Callable[[str], None]] = None
        self._hotkey_repeat_ok_ids: frozenset = frozenset()
        self._hotkey_keys_down: set[int] = set()  # keycodes with a hotkey press held
        # route_all wanted but its XGrabKeyboard refused (another client holds
        # the keyboard): when the refusal began, and when the run loop tries
        # again. None while nothing is wanted or the grab is held.
        self._grab_refused_since: Optional[float] = None
        self._grab_retry_at: float = 0.0
        self._wanted_canonical: Optional[str] = None

    # ── the mark on a press (I1) ──────────────────────────────────────
    # The router must know whether the window in front got a press natively
    # (services/key_events). Here the X server decides that per event, by
    # the grab at the moment it routes the event; XRecord reports the press
    # to on_press after that, and pynput gives no event time. So on_press
    # reads the grab's state when it runs: a grab taken or dropped between
    # the server's routing and that read is misread for that one press (a
    # known limit, ruled 2026-12-13; the trace counts them).
    MARK_UNSURE_S = 0.05

    @property
    def _keyboard_grabbed(self) -> bool:
        return self._kb_grabbed

    @_keyboard_grabbed.setter
    def _keyboard_grabbed(self, value) -> None:
        value = bool(value)
        if value != getattr(self, "_kb_grabbed", False):
            self._grab_changed_at = time.monotonic()
        self._kb_grabbed = value

    def takes_the_keyboard(self) -> bool:
        """The route_all keyboard grab is held: every key goes to us, and the
        window in front got FocusOut(Grab) when it was taken (its engine
        released every key it held; InputService._take_over_native_presses)."""
        return self._keyboard_grabbed

    def take_recovery_epoch(self):
        """Called from the actual route_all grant callback on this worker."""
        epoch, self._recovery_epoch = self._recovery_epoch, None
        return epoch

    def withholds_now(self, keysym, press=True) -> bool:
        """Whether a key pressed now goes to us and not to the window in
        front: the route_all keyboard grab is held, or (the Corporate Clash
        passive grab) the key is grabbed and the consume rule takes it.
        ``press`` False: a key-up's reading, which the router does not use
        (a key-up follows its press's mark), so it is not traced."""
        if self._keyboard_grabbed:
            withheld = True
        elif self._route_all or not self._grabbed:
            withheld = False
        else:
            consume = self._should_consume
            try:
                # Read from the XRecord thread while the grabber's may
                # replace the table: a copy, and any failure is "native".
                names = {name for kind, name in list(self._keycode_to_name.values())
                         if kind == "grabbed"}
                withheld = keysym in names and consume is not None and bool(consume(keysym))
            except Exception:  # noqa: BLE001
                withheld = False
        if _ITRACE and press:
            since = time.monotonic() - self._grab_changed_at
            if since < self.MARK_UNSURE_S:
                _itrace("grab", f"grab changed {since * 1000:.0f} ms before this press: "
                                f"its mark is read, not known (key={keysym} withheld={withheld})")
        return withheld

    def make_hotkey_lookup(self, settings):
        """Resolve keycodes on the worker. Only the compiled table escapes."""
        if threading.current_thread() is not self._thread or self._display is None:
            return None
        from services.global_hotkeys import make_event_lookup
        return make_event_lookup(self._display, settings)

    def set_hotkey_lookup(self, lookup, dispatch_cb,
                          repeat_ok_ids: frozenset = frozenset()) -> None:
        """lookup(keycode:int, state:int, is_down) -> action_id|None, where
        is_down(keycode)->bool reports the server's physical key state (the
        grabber passes its own _key_physically_down); a two-key chord's
        member matches only while its partner key is held. dispatch_cb(
        action_id) runs the action. While the persistent route_all
        XGrabKeyboard is held it PREEMPTS the hotkey provider's passive
        grabs, so the router must recognize bound chords itself and hand
        them back instead of routing. Actions in repeat_ok_ids re-dispatch
        on X auto-repeat while held; all others fire once per physical
        press. dispatch_cb is assigned FIRST so a racing event at wiring
        instant can never be consumed without dispatch."""
        self._hotkey_dispatch_cb = dispatch_cb
        self._hotkey_repeat_ok_ids = frozenset(repeat_ok_ids)
        self._hotkey_keys_down = set()
        self._hotkey_lookup = lookup

    def prepare(
        self,
        on_key: Optional[Callable[[str, str], None]],
        should_consume: Callable[[str], bool],
        on_passthrough: Optional[Callable[[str, str], None]] = None,
        on_grabs_changed: Optional[Callable[[Optional[str]], None]] = None,
        on_heartbeat: Optional[Callable[[float], None]] = None,
    ) -> bool:
        """Open the Xlib display and start the event-loop thread.
        Installs zero grabs. Returns True on success, False if Xlib is
        unavailable or the display can't be opened."""
        if not _HAS_XLIB:
            return False
        if self._thread is not None and self._thread.is_alive():
            return self._opened and not self._stop.is_set()
        self._opened = False
        self._ready.clear()
        self._beat = gui_heartbeat()
        self._live_epoch = self.authorized_epoch = self._beat.epoch
        self._lost = False
        self._recovery_epoch = None
        self._install_refusal = None
        self._on_key = on_key
        self._on_passthrough = on_passthrough
        self._should_consume = should_consume
        self._on_grabs_changed = on_grabs_changed
        self._stop.clear()
        # Flush any actions that were enqueued after the previous stop() but
        # before this prepare(). Without this, a stale install_grabs() would
        # be picked up by the new thread and silently install grabs on behalf
        # of the previous caller.
        self._actions = _queue.Queue()
        self._thread = threading.Thread(
            target=self._run, daemon=True, name="MovementKeyGrabber"
        )
        self._thread.start()
        if not self._ready.wait(self.WORKER_TIMEOUT_S):
            self._stop.set()
            print("[Input] X11 grabber startup timeout, leaving connection to worker")
            return False
        if self._opened and on_heartbeat is not None:
            self._heartbeat_slot = on_heartbeat
            self._beat.tick.connect(on_heartbeat)
        return self._opened

    def install_grabs(
        self,
        canonical_set: str,
        passthrough_keysyms: Optional[list[str]] = None,
        route_all: bool = False,
        route_keys=None,
    ) -> None:
        """route_all=True (TTR strict, X11 only): grab BOTH keysets,
        GrabModeAsync + owner_events=False, to SUPPRESS native movement
        delivery. The grabber is suppress-only: ALL routing and delivery is
        driven by the pynput/XRecord feed in InputService (movement to the
        correct toon; non-movement to the focused toon). route_all=False (CC,
        default): passive conflicting-keyset grabs with GrabModeSync.
        The router uses XRecord here too, so on_key may be None. The
        passthrough callback still handles keys redirected during a grab.
        Safe from any thread.

        route_keys is accepted for signature parity with the Win32 grabber
        and ignored: the persistent XGrabKeyboard already redirects EVERY
        key, so per-key suppression sets are meaningless here."""
        self._actions.put(("install", self.authorized_epoch, canonical_set,
                           list(passthrough_keysyms or []), route_all))

    def uninstall_grabs(self) -> None:
        """Remove all currently-installed passive grabs. Safe to call
        from any thread. No-op if no grabs are installed."""
        self._actions.put(("uninstall",))

    def stop(self) -> None:
        if self._heartbeat_slot is not None:
            self._beat.tick.disconnect(self._heartbeat_slot)
            self._heartbeat_slot = None
        if self._thread is not None and self._thread.is_alive():
            self._actions.put(("uninstall",))
            self._actions.put(("shutdown",))
            self._stop.set()
            self._thread.join(timeout=self.WORKER_TIMEOUT_S)
            if self._thread.is_alive():
                print("[Input] X11 grabber still running, leaving connection to worker")
                return
        self._thread = None

    def _cleanup_display(self) -> None:
        if self._display is not None:
            if self._keyboard_grabbed:
                try:
                    self._display.ungrab_keyboard(X.CurrentTime)
                except Exception:
                    pass
                self._keyboard_grabbed = False
            try:
                self._display.sync()
            except Exception:
                pass
            try:
                self._display.close()
            except Exception:
                pass
            self._display = None
            self._root = None
            self._grabbed = []
            self._keycode_to_name = {}
            self._current_canonical = None
            self._route_all = False
            self._grab_ok = False
            self._keyboard_grabbed = False
            self._hotkey_keys_down = set()
            self._grab_refused_since = None
            self._wanted_canonical = None
        # Discard any pending actions so a subsequent prepare() starts with a
        # clean queue. Without this, an install_grabs() enqueued between
        # stop() and the thread's exit would survive into the next lifecycle
        # and silently install grabs the new caller didn't ask for.
        self._actions = _queue.Queue()

    def _conflicting_keysyms(self, canonical_set: str) -> tuple[str, ...]:
        if canonical_set == "wasd":
            return ("Up", "Down", "Left", "Right")
        if canonical_set == "arrows":
            return ("w", "a", "s", "d")
        return ()

    def _install_grabs_inline(self, canonical_set: str,
                              passthrough_keysyms: list[str],
                              route_all: bool = False) -> None:
        if route_all:
            # Persistent whole-keyboard grab for the focused session -- NOT
            # per-key passive grabs. Per-key XGrabKey makes each movement key
            # activate a transient active grab whose teardown (on releasing the
            # activating/first key) churns NotifyGrab/Ungrab focus events that
            # make the focused XWayland TTR (Panda3D) client clear its held-key
            # state, stopping still-held combos. ONE XGrabKeyboard fires a single
            # grab/ungrab (no per-key churn) and keeps the game window focused.
            # All keys redirect here (owner_events=False). The grabber is
            # suppress-only: movement is routed by the pynput/RECORD feed, and
            # non-movement (passthrough) is delivered to the focused window by
            # the same pynput feed. _handle_event_route_all is a no-op.
            # Idempotent on mode so a TTR->TTR focus switch does not re-grab.
            if self._route_all and self._grab_ok:
                self._current_canonical = canonical_set
                self._wanted_canonical = canonical_set
                return
            # A refusal still being retried stays one refusal (one log line)
            # across a re-install for another keyset.
            refused_since = self._grab_refused_since if self._route_all else None
            self._uninstall_grabs_inline()
            self._route_all = True
            self._grab_ok = False
            self._wanted_canonical = canonical_set
            # Register the movement keysyms so the handler classifies them as
            # "grabbed" (suppress-only; pynput routes them).
            for keysym_name in _ALL_MOVEMENT_KEYSYMS:
                ks = XK.string_to_keysym(keysym_name)
                if ks == 0:
                    continue
                keycode = self._display.keysym_to_keycode(ks)
                if keycode == 0:
                    continue
                self._keycode_to_name[keycode] = ("grabbed", keysym_name)
            # Pre-map common non-movement keys to their keysym NAMES so the
            # run-loop observer trace can label them "passthrough" (vs "grabbed"
            # movement). The grabber is suppress-only in route_all and does NOT
            # re-deliver; delivery is the pynput/XRecord feed's job. keysym_to_string
            # only resolves printables, so specials (Return/Escape/modifiers/Tab/
            # BackSpace) must be named here. setdefault so a movement entry is
            # never overwritten.
            for keysym_name in passthrough_keysyms:
                ks = XK.string_to_keysym(keysym_name)
                if ks == 0:
                    continue
                keycode = self._display.keysym_to_keycode(ks)
                if keycode == 0:
                    continue
                self._keycode_to_name.setdefault(keycode, ("passthrough", keysym_name))
            self._grab_refused_since = refused_since
            self._take_keyboard()
            return
        # ---- legacy CC path (unchanged) ----
        if self._current_canonical == canonical_set and not self._route_all:
            return
        self._uninstall_grabs_inline()
        keysyms = self._conflicting_keysyms(canonical_set)
        for keysym_name in keysyms:
            ks = XK.string_to_keysym(keysym_name)
            if ks == 0:
                continue
            keycode = self._display.keysym_to_keycode(ks)
            if keycode == 0:
                continue
            self._keycode_to_name[keycode] = ("grabbed", keysym_name)
            for mod in _LOCK_MODIFIERS:
                if self._live_epoch is None or self._beat.epoch != self._live_epoch:
                    self._check_heartbeat()
                    return
                try:
                    self._root.grab_key(keycode, mod, True,
                                        X.GrabModeAsync, X.GrabModeSync)
                    self._grabbed.append((keycode, mod))
                    self._grab_changed_at = time.monotonic()
                except BadAccess:
                    pass
        for keysym_name in passthrough_keysyms:
            ks = XK.string_to_keysym(keysym_name)
            if ks == 0:
                continue
            keycode = self._display.keysym_to_keycode(ks)
            if keycode == 0:
                continue
            self._keycode_to_name.setdefault(keycode, ("passthrough", keysym_name))
        try:
            self._display.sync()
        except Exception:
            pass
        self._current_canonical = canonical_set

    def _uninstall_grabs_inline(self, *, emergency=False) -> None:
        # Release the persistent route_all keyboard grab first so the keyboard is
        # never left captured (focus-away / toggle-off / shutdown all route here).
        if self._keyboard_grabbed and not emergency:
            try:
                self._display.ungrab_keyboard(X.CurrentTime)
            except Exception:
                pass
            self._keyboard_grabbed = False
        for keycode, mod in self._grabbed:
            try:
                self._root.ungrab_key(keycode, mod)
            except Exception:
                pass
        if self._grabbed:
            self._grab_changed_at = time.monotonic()
        if emergency:
            # Remove passive grabs first. A chord could otherwise activate
            # between UngrabKeyboard and its UngrabKey, freezing input again.
            self._display.ungrab_keyboard(X.CurrentTime)
            self._keyboard_grabbed = False
            # No reply, callback or log before the release reaches the socket.
            self._display.flush()
        else:
            try:
                self._display.sync()
            except Exception:
                pass
        self._grabbed = []
        self._keycode_to_name = {}
        self._current_canonical = None
        self._route_all = False
        self._grab_ok = False
        self._hotkey_keys_down = set()   # held-hotkey state is stale once ungrabbed
        # Nothing is wanted any more: a refused grab is not tried again.
        self._grab_refused_since = None
        self._wanted_canonical = None

    # How often a refused route_all keyboard grab is tried again.
    GRAB_RETRY_S = 0.25

    def _take_keyboard(self) -> bool:
        """Try the persistent route_all XGrabKeyboard for the wanted keyset.

        What routing wants (the grab: _route_all) and what the server granted
        (_grab_ok) are two states. While they differ the run loop calls this
        again every GRAB_RETRY_S, until the grab is granted or an uninstall
        says it is no longer wanted. XGrabKeyboard never takes the keyboard
        from a client that holds it (AlreadyGrabbed), so trying again only
        wins once that client has let go. The refusal is logged once, the
        grant after a refusal once. Returns whether the grab is held."""
        if self._live_epoch is None or self._beat.epoch != self._live_epoch:
            self._check_heartbeat()
            return False
        status, error = None, None
        try:
            status = self._root.grab_keyboard(
                False, X.GrabModeAsync, X.GrabModeAsync, X.CurrentTime)
            granted = (status == X.GrabSuccess)
        except Exception as e:  # noqa: BLE001
            error = e
            granted = False
        try:
            self._display.sync()
        except Exception:
            pass
        self._keyboard_grabbed = granted
        self._grab_ok = granted
        # If the grab was not granted, native is NOT suppressed; report
        # inactive so the router does not synthesize to an unsuppressed window.
        self._current_canonical = self._wanted_canonical if granted else None
        t = time.monotonic()
        if granted:
            if self._grab_refused_since is not None:
                print(f"[x11_movement_grabber] grab_keyboard granted after "
                      f"{t - self._grab_refused_since:.1f} s", flush=True)
            self._grab_refused_since = None
        else:
            if self._grab_refused_since is None:
                why = f"failed: {error}" if error is not None else f"not granted (status={status})"
                print(f"[x11_movement_grabber] grab_keyboard {why}; trying again every "
                      f"{self.GRAB_RETRY_S} s while routing wants it", flush=True)
                self._grab_refused_since = t
            self._grab_retry_at = t + self.GRAB_RETRY_S
        if _ITRACE:
            _itrace("grab", f"KEYBOARD {'granted' if granted else 'refused'} status={status} "
                            f"error={error} canon={self._current_canonical}")
        return granted

    def _retry_refused_grab(self) -> None:
        """Run-loop step: try a refused route_all grab again when it is due,
        and tell the caller when it is granted."""
        if not (self._route_all and not self._grab_ok
                and self._grab_refused_since is not None):
            return
        if time.monotonic() < self._grab_retry_at:
            return
        if self._take_keyboard():
            self._notify_grabs_changed()

    def _key_physically_down(self, keycode: int) -> bool:
        """True if `keycode` is currently held per the server's physical key
        state (query_keymap). Used to recognize X auto-repeat KeyRelease events
        (the key is still down) so they aren't mistaken for real releases.

        Defensive on purpose: any failure, unexpected shape, or out-of-range
        keycode returns False, so the caller falls back to the same-time-pair
        heuristic and existing behavior is preserved on servers/paths where
        query_keymap is unavailable (and so a raising query_keymap can never
        kill the event-loop thread)."""
        try:
            if keycode < 0 or keycode > 255:
                return False
            km = self._display.query_keymap()
            if not isinstance(km, (list, tuple)) or len(km) != 32:
                return False
            return bool(km[keycode >> 3] & (1 << (keycode & 7)))
        except Exception:
            return False

    def _notify_grabs_changed(self) -> None:
        """Tell the caller (InputService) that grabs ACTUALLY changed, with the
        now-current canonical set (None if uninstalled). Lets the caller gate
        focused-window synthesis on real grab state instead of enqueue time.
        Runs on the worker thread; the callback must be cheap and thread-safe."""
        cb = self._on_grabs_changed
        if cb is None:
            return
        try:
            cb(self._current_canonical)
        except Exception as e:  # noqa: BLE001
            print(f"[x11_movement_grabber] on_grabs_changed raised: {e}")

    def _check_heartbeat(self):
        epoch = self._beat.epoch
        if self._live_epoch != epoch:
            previous, self._live_epoch = self._live_epoch, epoch
            if previous is not None:
                self._lost = True
                self._grab_refused_since = self._wanted_canonical = None
                # Nobody can reinstall from the previous epoch. XRecord now
                # marks new presses native in front and still feeds the other
                # toons. The router itself is not suspended.
                held = self._keyboard_grabbed or bool(self._grabbed)
                self._uninstall_grabs_inline(emergency=True)
                status = "X11 keyboard released" if held else "no X11 keyboard grab was held"
                print(f"[Input] GUI heartbeat lost for 2 s, {status}", flush=True)
                self._notify_grabs_changed()
        return epoch

    def _drain_actions(self) -> bool:
        """Process queued install/uninstall actions. Returns True if a
        shutdown action was seen."""
        try:
            while True:
                action = self._actions.get_nowait()
                try:
                    if action[0] == "install":
                        _, epoch, canonical_set, passthrough, route_all = action
                        live = self._check_heartbeat()
                        if live is None or epoch != live:
                            why = ("no live GUI heartbeat" if live is None else
                                   "waiting for a fresh focus decision")
                            # Waiting for the first beat and focus poll is normal.
                            # Warn only after an observed heartbeat loss.
                            if self._lost and why != self._install_refusal:
                                self._install_refusal = why
                                print(f"[Input] X11 grab not taken, {why}", flush=True)
                            continue
                        self._install_refusal = None
                        if self._lost:
                            # Worker-owned from the first authorized decision
                            # through refusals and passive grabs to a real grant.
                            self._recovery_epoch = live
                            self._lost = False
                            print("[Input] GUI heartbeat restored, X11 routing rechecked", flush=True)
                        self._install_grabs_inline(canonical_set, passthrough, route_all)
                        self._notify_grabs_changed()
                    elif action[0] == "uninstall":
                        self._uninstall_grabs_inline()
                        self._notify_grabs_changed()
                    elif action[0] == "shutdown":
                        return True
                except Exception as e:  # noqa: BLE001
                    print(f"[x11_movement_grabber] action {action[0]!r} raised: {e}")
        except _queue.Empty:
            pass
        return False

    def _run(self) -> None:
        # Only the worker ever touches its connection, even after a timeout.
        try:
            try:
                self._display = open_display()
                self._root = self._display.screen().root
            except Exception as e:  # noqa: BLE001
                print(f"[x11_movement_grabber] cannot open display: {e}")
                return
            self._opened = True
            self._ready.set()
            if not self._stop.is_set():
                self._run_loop()
        finally:
            self._cleanup_display()
            self._opened = False
            self._ready.set()

    def _run_loop(self) -> None:
        while True:
            self._check_heartbeat()
            if self._drain_actions():
                break
            if self._stop.is_set():
                break
            self._retry_refused_grab()
            try:
                pending = self._display.pending_events()
            except Exception:
                break
            if pending == 0:
                self._stop.wait(0.01)
                continue
            try:
                event = self._display.next_event()
            except (ConnectionClosedError, OSError):
                break

            if event.type not in (X.KeyPress, X.KeyRelease):
                continue

            if _ITRACE:
                _ent = self._keycode_to_name.get(event.detail)
                _itrace("grab", f"EVENT {'PRESS' if event.type == X.KeyPress else 'RELEASE'} "
                                f"kc={event.detail} kind={_ent[0] if _ent else None} "
                                f"ks={_ent[1] if _ent else None} canon={self._current_canonical} "
                                f"xtime={event.time}")

            if self._route_all:
                self._handle_event_route_all(event)
                continue
            # ---- legacy KeyRelease guard + _handle_event below (unchanged) ----

            # Auto-repeat detection. X11 represents auto-repeat as a
            # KeyRelease immediately followed by a KeyPress for the same
            # key at the same timestamp. Without this dedup, every
            # auto-repeat tick fires a keyup+keydown to the routed toon,
            # which manifests as the bridge spamming rapid press/release
            # cycles instead of one held key. We treat any matched pair as
            # "no event" (the key is still logically held; no new keydown,
            # no real keyup) and let the InputService's existing
            # keys_held set keep the held state.
            if event.type == X.KeyRelease:
                # Robust auto-repeat guard. The same-time-pair heuristic below
                # only catches an auto-repeat KeyRelease when its matching
                # KeyPress is the very next queued event. During another key's
                # ACTIVE grab, a held passthrough key's (e.g. the focused toon's
                # WASD) auto-repeat events are redirected here, and the pairing
                # can break (a different key's event interleaves, or the matching
                # press isn't queued yet). A mispaired release used to be sent to
                # the focused window as a real keyup, stopping that toon while the
                # user controlled another toon. If the key is STILL physically
                # held, this release is an auto-repeat artifact -> drop it.
                _down = self._key_physically_down(event.detail)
                if _ITRACE:
                    _itrace("grab", f"RELEASE kc={event.detail} query_keymap_down={_down} "
                                    f"(guard {'DROPS' if _down else 'passes'})")
                if _down:
                    try:
                        self._display.allow_events(X.AsyncKeyboard, event.time)
                        self._display.sync()
                    except Exception:
                        break
                    continue
                try:
                    next_pending = self._display.pending_events()
                except Exception:
                    next_pending = 0
                if next_pending > 0:
                    try:
                        next_event = self._display.next_event()
                    except (ConnectionClosedError, OSError):
                        break
                    is_autorepeat = (
                        next_event.type == X.KeyPress
                        and next_event.detail == event.detail
                        and next_event.time == event.time
                    )
                    if is_autorepeat:
                        # Drop both halves of the auto-repeat pair.
                        # AllowEvents on the release's time keeps X
                        # processing happy; no callback fires.
                        try:
                            self._display.allow_events(X.AsyncKeyboard, event.time)
                            self._display.sync()
                        except Exception:
                            break
                        continue
                    else:
                        # Not auto-repeat. Process the release we already
                        # popped, then loop back so the next iteration
                        # picks up next_event from the queue... but we
                        # consumed it, so process it inline here too.
                        self._handle_event(event)
                        self._handle_event(next_event)
                        continue

            self._handle_event(event)

    def _handle_event(self, event) -> None:
        """Decide consume / passthrough / replay for a single key event."""
        entry = self._keycode_to_name.get(event.detail)
        kind = entry[0] if entry else None
        keysym_name = entry[1] if entry else None

        consume = False
        if kind == "grabbed" and self._should_consume is not None:
            try:
                consume = bool(self._should_consume(keysym_name))
            except Exception as e:  # noqa: BLE001
                print(f"[x11_movement_grabber] should_consume raised: {e}")
                consume = False

        mode = X.AsyncKeyboard if consume else X.ReplayKeyboard
        try:
            self._display.allow_events(mode, event.time)
            self._display.sync()
        except Exception:
            return

        action = "keydown" if event.type == X.KeyPress else "keyup"
        if _ITRACE:
            _cb = ("on_key" if (consume and self._on_key is not None)
                   else ("on_passthrough" if (kind == "passthrough" and keysym_name
                                              and self._on_passthrough is not None)
                         else "none"))
            _itrace("grab", f"HANDLE kc={event.detail} kind={kind} ks={keysym_name} "
                            f"action={action} consume={consume} "
                            f"allow={'Async' if consume else 'Replay'} cb={_cb}")
        if consume and self._on_key is not None:
            try:
                self._on_key(action, keysym_name)
            except Exception as e:  # noqa: BLE001
                print(f"[x11_movement_grabber] on_key raised: {e}")
        elif kind == "passthrough" and keysym_name and self._on_passthrough is not None:
            # Passthrough keys are not in a passive grab. They reach the
            # grabber only because the active grab activated by a grabbed
            # key redirects all keyboard events here; we hand them to the
            # focused window via the bridge. Grabbed keys with consume=
            # False (e.g. chat is active) are NOT routed here: under
            # GrabModeSync, AllowEvents(ReplayKeyboard) already re-delivers
            # them to the focused window. Calling on_passthrough for that
            # case would double-deliver.
            try:
                self._on_passthrough(action, keysym_name)
            except Exception as e:  # noqa: BLE001
                print(f"[x11_movement_grabber] on_passthrough raised: {e}")

    def _handle_event_route_all(self, event) -> None:
        """route_all (one persistent XGrabKeyboard): EVERY key is redirected here
        (owner_events=False), so native delivery to the focused window is fully
        suppressed. In route_all the grabber is SUPPRESS-ONLY: ALL routing AND
        delivery is driven by the reliable pynput (XRecord) feed in InputService
        -- movement keys are routed to the correct toon, and the focused toon's
        non-movement (passthrough) keys are delivered to the focused window from
        there too. The grabber does NOT re-deliver anything here, because its X
        event stream to this grabbing client is lossy under XWayland (it drops
        KeyPress events), which is the bug that motivated moving delivery to the
        pynput feed. The per-event observer trace is emitted by the run loop
        before this call. The grab is GrabModeAsync, so doing nothing here does
        not freeze the keyboard; never ReplayKeyboard (that would leak native
        delivery and double-send). The legacy CC path (route_all=False) is
        unchanged and still re-delivers via on_passthrough.

        ONE exception to suppress-only: a KeyPress matching a bound hotkey
        chord (per set_hotkey_lookup) is handed to the dispatcher instead --
        while this grab is held the provider's passive grabs never fire, so
        the router must recognize bound chords itself. The lookup receives
        _key_physically_down so a two-key chord's member matches only while
        its partner key is held; a partner-up member press simply misses and
        keeps the normal suppress-only handling. Repeat-gated: a held chord
        re-dispatches only for repeat_ok actions; keycode-only tracking on
        release (no lookup: a modifier-first release would miss the table)
        with the query_keymap physical guard filtering auto-repeat releases."""
        if (event.type == X.KeyRelease
                and event.detail in self._hotkey_keys_down
                and not self._key_physically_down(int(event.detail))):
            self._hotkey_keys_down.discard(int(event.detail))
            # fall through: releases keep today's suppress-only behavior
        if self._hotkey_lookup is not None and event.type == X.KeyPress:
            try:
                action_id = self._hotkey_lookup(int(event.detail),
                                                int(event.state),
                                                self._key_physically_down)
            except Exception:
                action_id = None
            if action_id is not None:
                detail = int(event.detail)
                repeat = detail in self._hotkey_keys_down
                self._hotkey_keys_down.add(detail)
                if not repeat or action_id in self._hotkey_repeat_ok_ids:
                    cb = self._hotkey_dispatch_cb
                    if cb is not None:
                        cb(action_id)
                return                     # consumed as a hotkey, never routed
        return
