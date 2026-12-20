"""
Hotkey Manager — manages the pynput global keyboard listener.
It respects the WindowManager's active window to prevent keylogging
when the user is focused on a different application.
"""

import functools
import os
import sys
import time
import queue
import threading
from PySide6.QtCore import QObject, Signal

from services.chat_fsm import chord_types
from services import key_events
from utils import chord_capture_state
from utils.key_registry import PYNPUT_NAME_MAP_BASE
from utils.input_trace import trace as _itrace, ENABLED as _ITRACE

keyboard = None


def _keyboard_module():
    global keyboard
    if keyboard is None:
        from pynput import keyboard as pynput_keyboard
        keyboard = pynput_keyboard
    return keyboard

# Build the VK→keysym map at module level so the platform check runs once.
_PYNPUT_VK_MAP = {
    65437: "KP_5",         # KP_Begin (numpad 5 without numlock)
    65421: "KP_Enter",     # KP_Enter

    # X11 Numpad Keysyms (with numlock on)
    65456: "KP_0", 65457: "KP_1", 65458: "KP_2", 65459: "KP_3", 65460: "KP_4",
    65461: "KP_5", 65462: "KP_6", 65463: "KP_7", 65464: "KP_8", 65465: "KP_9",
    65450: "KP_Multiply", 65451: "KP_Add", 65453: "KP_Subtract",
    65454: "KP_Decimal", 65455: "KP_Divide",
}
if sys.platform == "win32":
    # Windows VK codes for numpad — these collide with X11 keysyms for
    # lowercase letters (a=97 … i=105) so they must ONLY be included on Windows.
    _PYNPUT_VK_MAP.update({
        96: "KP_0", 97: "KP_1", 98: "KP_2", 99: "KP_3", 100: "KP_4",
        101: "KP_5", 102: "KP_6", 103: "KP_7", 104: "KP_8", 105: "KP_9",
        106: "KP_Multiply", 107: "KP_Add", 109: "KP_Subtract",
        110: "KP_Decimal", 111: "KP_Divide",
    })


# Windows VK codes for the movement keys the grabber may suppress (both the
# WASD and arrow presets). These are the ONLY keys that ever enter the grabbed
# set, so this small static map is all the win32 event filter needs to translate
# a raw KBDLLHOOKSTRUCT.vkCode into the keysym the InputService router expects.
_WIN32_MOVEMENT_VK = {
    0x57: "w", 0x41: "a", 0x53: "s", 0x44: "d",
    0x26: "Up", 0x28: "Down", 0x25: "Left", 0x27: "Right",
}
# Win32 keyboard messages (incl. the SYS* variants for Alt-combos).
_WM_KEYDOWN, _WM_KEYUP = 0x0100, 0x0101
_WM_SYSKEYDOWN, _WM_SYSKEYUP = 0x0104, 0x0105

# Windows autorepeat, as the low-level hook sees it: further key-downs with
# no key-up between them, only ever for the key that went down LAST (a press
# of another key ends them for good), the first at most 1 s after the press
# (the slowest keyboard delay) and then at least one every 0.4 s (the slowest
# repeat rate). A key-down that does not fit that is a new press: the key's
# own key-up was lost (the secure desktop, a lock, a hook timeout), and the
# stale record must not make the press a "repeat".
_WIN32_REPEAT_GAP_S = 1.5
# The listener outlives the focus while a withheld key is still down (see
# _on_active_window_changed), at most this long: a withheld key's lost key-up
# cannot be seen any other way (the system never had its key-down).
_WIN32_STOP_DEFER_MAX_S = 30.0


class _WinHeld:
    """A physical key the filter saw go down and not yet up."""
    __slots__ = ("withheld", "keysym", "at", "elsewhere")

    def __init__(self, withheld: bool, keysym, at: float, elsewhere: bool = False):
        self.withheld = withheld   # its down was suppressed (and enqueued)
        self.keysym = keysym       # the keysym its down was enqueued under
        self.at = at               # its last down (the press or a repeat)
        # Another program was in front at its press: it is that program's
        # key alone, never withheld and never routed (_win_foreground_elsewhere).
        self.elsewhere = elsewhere


def _join_quietly(listener):
    try:
        listener.join(timeout=2.0)
    except Exception:
        pass


# pynput key.name -> side-agnostic modifier family, for the hotkey hook's
# modifier tracking (a chord binds "ctrl", never "ctrl_l" vs "ctrl_r").
_MOD_FAMILY = {
    "ctrl_l": "ctrl", "ctrl_r": "ctrl", "ctrl": "ctrl",
    "alt_l": "alt", "alt_r": "alt", "alt_gr": "alt", "alt": "alt",
    "shift_l": "shift", "shift_r": "shift", "shift": "shift",
    "cmd": "super", "cmd_l": "super", "cmd_r": "super",
}
_MODS = ("ctrl", "alt", "shift", "super")
# Keymap keysym of a modifier key -> its family, for the modifiers the
# Windows hook withholds (a keyset binds them: the Default set's Shift, Ctrl
# and Alt). suppress_event() keeps a withheld key from on_press, so they never
# reach pressed_keys; the hotkey match reads them from _win_held instead.
_KEYSYM_MOD_FAMILY = {
    "Shift_L": "shift", "Shift_R": "shift",
    "Control_L": "ctrl", "Control_R": "ctrl",
    "Alt_L": "alt", "Alt_R": "alt",
    "Super_L": "super", "Super_R": "super",
}


class HotkeyManager(QObject):
    # Fired (when fire_hotkeys) with the matched action_id. The emission
    # happens on the pynput listener thread; Qt auto-queues the cross-thread
    # emission to the GUI-thread receiver, which is the whole point -- the
    # listener thread must never touch Qt widgets directly.
    hotkey_triggered = Signal(str)
    # Windows: the last withheld key came up while the listener was kept on
    # past a focus change (emitted on the hook thread, run on the GUI thread).
    _withheld_released = Signal()

    PYNPUT_VK_MAP = _PYNPUT_VK_MAP

    # Derived from key_registry.py — all pynput key.name values across the
    # full registry, including side-agnostic modifier aliases (shift/ctrl/alt).
    PYNPUT_NAME_MAP: dict[str, str] = dict(PYNPUT_NAME_MAP_BASE)

    def __init__(self, window_manager, key_event_queue, suppress_predicate=None,
                 hotkey_hook=None, fire_hotkeys: bool = False,
                 hotkey_repeat_ok=frozenset(), vk_keysym_lookup=None,
                 router_running=None, withheld_now=None):
        super().__init__()
        # withheld_now(keysym) -> bool (X11): whether the key grab withholds
        # a key pressed now from the window in front, read when on_press
        # runs (the grabber's state then; XRecord reports a press after the
        # server routed it, so at a grab change the mark is read, not known).
        # Every key event this listener queues carries the hook's decision
        # for its press (services/key_events).
        self._withheld_now = withheld_now
        # macOS: the event on_press / on_release are handling now (pynput's
        # _handler hands the same event object to them and then to the
        # intercept: _wrap_darwin_messages), the decision on_press made for
        # that event, and whether it is an autorepeat.
        self._darwin_event = None
        self._darwin_foreign_pid = 0
        self._darwin_decision = None
        self._darwin_repeat = False
        # router_running() -> bool: True while the router (InputService's run
        # loop) takes this queue in key order. A typeable chord (chat_fsm.
        # chord_types) this listener would fire then goes to the router as a
        # "hotkey" event: fired there if no chat line is open, typed into the
        # lines if one is. Otherwise (no router, or it is stopped) it fires
        # here as before: no line is believed open without the router.
        self._router_running = router_running
        # A widget of ours that takes the keys (utils/text_focus): a typeable
        # chord typed there is a letter in it, never a hotkey (a letter typed
        # into a password field must not fire one). Chords with Ctrl, Alt or
        # Win, or with a key that does not type, fire as before.
        try:
            from utils import text_focus
            self._text_focus = text_focus.watch()
        except Exception:  # noqa: BLE001
            self._text_focus = None
        self.window_manager = window_manager
        self.key_event_queue = key_event_queue
        self.suppress_predicate = suppress_predicate
        # vk_keysym_lookup(vkCode) -> keysym|None: the win32 grabber's DYNAMIC
        # hook-side translation for the currently-installed grab set (all
        # keymap-bound keys of the focused game, not just the 8 preset
        # movement keys). None / a miss falls back to _WIN32_MOVEMENT_VK.
        self.vk_keysym_lookup = vk_keysym_lookup
        # Keysyms whose KEYDOWN this filter suppressed and that are still
        # physically held. A keyup is only suppressed when its keydown was
        # (else we would eat a release the OS/apps saw go down: for a
        # modifier like Alt that strands the system's async alt state DOWN
        # and turns the next Tab press into an accidental Alt+Tab).
        self._suppressed_down = set()
        # Windows: every physical key from its key-down to its key-up, by vk,
        # with the disposition its down got. Its repeats and its up follow
        # that disposition whatever the grabs became meanwhile (see
        # _win32_event_filter). _win_last_down: the vk of the last key-down
        # seen, any key.
        self._win_held: dict = {}
        self._win_last_down = None
        self._clock = time.monotonic
        # vk -> whether the system already holds the key down (its async key
        # state, which an LL hook reads before the current event is applied).
        self._async_key_down = None
        # Set by the filter for the key-down it lets through when that is a
        # repeat; read by on_global_key_press for the same event (pynput calls
        # the filter, then on_press, on the hook thread).
        self._win_native_repeat = False
        # Set by the filter for every key-down it lets through: another
        # program was in front at that key's press (one GetForegroundWindow,
        # _win_foreground_elsewhere). on_press then queues nothing for it.
        self._win_press_elsewhere = False

        # hotkey_hook(mods: frozenset, keys: frozenset) -> action_id|None is a
        # PURE exact-set lookup against the current bindings. The manager
        # consults it TWICE per press, larger set first: the full held
        # non-modifier key set (matches two-key chords), then the just-pressed
        # key alone (matches single-key bindings while an unbound key happens
        # to be held). A match is SKIPPED (never enters the input queue).
        # fire_hotkeys=True additionally emits hotkey_triggered for the match
        # (win/darwin, where this listener is the only global-hotkey source);
        # Linux passes False (the X11 provider fires the action instead).
        # Actions in hotkey_repeat_ok re-fire on OS auto-repeat while held;
        # all others fire once per physical press.
        self._hotkey_hook = hotkey_hook
        self._fire_hotkeys = bool(fire_hotkeys)
        # Provider mode (darwin Carbon, CP9): while a global provider is
        # armed, this tap fires ONLY what Carbon can never see - chords
        # whose key the darwin_intercept suppressed at the OS (the session
        # tap PRECEDES Carbon dispatch, probed) and two-key chords
        # (RegisterEventHotKey is single-key+modifiers). Everything else
        # is the provider's, or non-suppressed chords double-fire.
        self._hotkey_tap_fallback = False
        self._hotkey_repeat_ok = frozenset(hotkey_repeat_ok)
        # Normalized keys whose press was skipped as a hotkey; their release
        # must be skipped too. Cleared in _stop_listener (a focus-out can stop
        # the listener before the physical release arrives).
        self._hotkey_down = set()
        # Keys whose press went to the router as a "hotkey" event: their
        # repeats go the same way (not first presses), and their release is
        # enqueued like any key's (the router may have typed them).
        self._router_hotkey_down = set()
        # Held canonical NON-MODIFIER keys (ctrl-char presses tracked under
        # their mapped letter), feeding the hook's full-set consult. Cleared
        # in _stop_listener like _hotkey_down.
        self._held_keys = set()

        self.pressed_keys = set()
        self.listener = None
        self.is_listening = False

        # Known-game-PID set for the darwin target-PID suppression gate. Refreshed
        # on focus changes (NOT on the per-keystroke hot path); empty means the
        # gate is inactive / unknown. Off darwin it stays empty.
        self._darwin_game_pids: frozenset = frozenset()

        # Windows: a stop put off until the withheld keys are up (see
        # _on_active_window_changed); its deadline in monotonic seconds.
        self._stop_deferred_until = None
        self._withheld_released.connect(self._end_deferred_stop)

        # We hook into active window changes to start/stop the listener dynamically
        self.window_manager.active_window_changed.connect(self._on_active_window_changed)
        # The answer also reads the listed game windows, and the window manager
        # announces a new focus before its next scan lists a new window: a game
        # focused before it was listed kept the listener off (and, on macOS,
        # the game-PID gate empty) until the focus moved again.
        listed = getattr(self.window_manager, "window_ids_updated", None)
        if listed is not None:
            listed.connect(self._on_window_ids_changed)

        # macOS: precompute the keyboard layout on THIS (main) thread and shim
        # pynput's keycode_context, so the pynput listener thread never calls the
        # main-thread-only Text-Input-Source APIs (which SIGTRAP off-main around
        # focus/input-source transitions). Must happen before any Listener starts;
        # HotkeyManager is constructed on the main thread, so this is the place.
        # If the shim cannot be installed on darwin, leave capture DISABLED
        # rather than risk the off-main TIS SIGTRAP (see _start_listener).
        self._darwin_capture_ready = True
        self._darwin_capture_warned = False
        if sys.platform == "darwin":
            try:
                from utils.macos_keyboard_layout import (
                    install_main_thread_keycode_context,
                )
                self._darwin_capture_ready = bool(
                    install_main_thread_keycode_context())
            except Exception as e:  # noqa: BLE001 - never block construction
                self._darwin_capture_ready = False
                print(f"[HotkeyManager] macOS keycode_context shim failed: {e}")

    def _hotkey_to_router(self, mods, keys) -> bool:
        """A matched chord goes to the router (see router_running) when it
        is typeable and the router is taking the queue."""
        running = self._router_running
        if running is None or not chord_types(mods, keys):
            return False
        try:
            return bool(running())
        except Exception:  # noqa: BLE001
            return False

    def _typed_into_ours(self, mods, keys) -> bool:
        """True when this chord is typing into a widget of ours that takes
        the keys: a typeable chord (chord_types) while the text focus gate
        is on. Read at the key-down, so a chord queued while the gate is on
        never fires, whenever the router takes it."""
        tf = self._text_focus
        try:
            return bool(tf is not None and tf.active and chord_types(mods, keys))
        except Exception:  # noqa: BLE001
            return False

    def set_hotkey_provider_armed(self, armed: bool) -> None:
        """Flip to provider mode (see _hotkey_tap_fallback). Called by main
        after the platform hotkey provider starts successfully; a provider
        that failed to start leaves the tap firing everything (scoped
        pre-provider behavior)."""
        self._fire_hotkeys = not armed
        self._hotkey_tap_fallback = bool(armed)

    def start(self):
        """Start listening if the current window is an allowed target."""
        if self.is_listening:
            return
        # Trigger an initial check
        self._on_active_window_changed("")

    def stop(self):
        self._stop_listener()

    def _on_window_ids_changed(self, _ids=None):
        """The same decision as a focus change, for the focus there is now.
        Starting a running listener or stopping a stopped one does nothing."""
        try:
            active = self.window_manager.active_window_id or ""
        except Exception:
            active = ""
        self._on_active_window_changed(str(active))

    def _on_active_window_changed(self, active_win_id: str):
        capture = self.window_manager.should_capture_input()
        keep_alive = False
        if sys.platform == "darwin":
            # Refresh the darwin target-PID suppression gate off the hot path:
            # populate it while a game is focused, clear it otherwise so the
            # gate stays inactive when we are not capturing (empty set =
            # suppress nothing = pure passthrough).
            if capture:
                self._refresh_darwin_game_pids()
            else:
                self._darwin_game_pids = frozenset()
            # darwin LIFECYCLE RULE (live finding 2026-07-04): the listener's
            # CGEventTap is an ACTIVE tap gating the SYSTEM keyboard stream;
            # tearing it down / recreating it on every game-focus edge stalls
            # keystroke delivery machine-wide for the teardown window (the
            # user saw delayed typing in a terminal after leaving TTR, gone
            # the moment the app quit). Keep the listener RUNNING while any
            # game window EXISTS - the per-event gates (empty PID set +
            # uninstalled grabs + should_capture_input checks in the
            # handlers) already make unfocused keystrokes pass through
            # untouched. The tap now churns only on first-game-launch /
            # last-game-close, never on focus edges. That includes the TTMT
            # window's OWN focus edges: should_capture_input is now True
            # while TTMT is frontmost (the self-focused capture fix), but
            # with NO game windows there is nothing to broadcast to and a
            # tap created here would be torn down on the very next focus-out
            # - the exact churn class this rule outlaws. So on darwin the
            # tap exists IFF game windows exist; no-game global hotkeys are
            # the Carbon provider's job (no tap involved).
            try:
                game_windows = self.window_manager.has_game_windows()
            except Exception:
                game_windows = False
            capture = capture and game_windows
            keep_alive = (not capture) and game_windows
        if _ITRACE:
            _itrace("hk_listener", f"active={active_win_id!r} should_capture={capture} "
                                   f"keep_alive={keep_alive} "
                                   f"was_listening={self.is_listening} -> "
                                   f"{'START' if (capture or keep_alive) else 'STOP'}")
        if capture or keep_alive:
            self._stop_deferred_until = None
            self._start_listener()
        elif self._defer_stop():
            return
        else:
            self._stop_deferred_until = None
            self._stop_listener()

    def _withheld_down(self) -> bool:
        return any(h.withheld for h in list(self._win_held.values()))

    def _defer_stop(self) -> bool:
        """Windows: the focus left for a window the app does not capture
        while a key whose key-down was withheld is still down. Stopping the
        hook now would hand that key's repeats to the new window as a new
        press (the system never saw the key-down) and its key-up with them.
        So the hook stays on until the last such key is up (its events stay
        withheld; every other key passes and nothing is enqueued, as
        should_capture_input is False), at most _WIN32_STOP_DEFER_MAX_S."""
        if sys.platform != "win32" or not self.is_listening or not self._withheld_down():
            return False
        now = time.monotonic()
        if self._stop_deferred_until is None:
            self._stop_deferred_until = now + _WIN32_STOP_DEFER_MAX_S
            try:
                from PySide6.QtCore import QCoreApplication, QTimer
                if QCoreApplication.instance() is not None:
                    QTimer.singleShot(int(_WIN32_STOP_DEFER_MAX_S * 1000) + 50,
                                      self._end_deferred_stop)
            except Exception:  # noqa: BLE001
                pass
            if _ITRACE:
                _itrace("hk_listener", "STOP deferred: a withheld key is still down")
        return now < self._stop_deferred_until

    def _end_deferred_stop(self) -> None:
        """GUI thread: the withheld keys are up (or the deferral ran out):
        decide the listener again for the window that has the focus now."""
        if self._stop_deferred_until is None:
            return
        if self._withheld_down() and time.monotonic() < self._stop_deferred_until:
            return
        self._on_active_window_changed(getattr(self.window_manager, "active_window_id", ""))

    def _refresh_darwin_game_pids(self) -> None:
        """Refresh the known-game-PID set used by the darwin target-PID
        suppression gate. Called on focus changes (NOT on the per-keystroke hot
        path). No-op / empty off darwin or on any error."""
        if sys.platform != "darwin":
            return
        try:
            from utils import macos_discovery
            self._darwin_game_pids = frozenset(
                r.pid for r in macos_discovery._enumerate_game_windows()
            )
        except Exception:
            self._darwin_game_pids = frozenset()

    def _start_listener(self):
        if not self.is_listening:
            # Fail-safe: on darwin, never start the pynput listener unless the
            # main-thread keycode_context shim is installed. Without it the
            # listener thread would call Text-Input-Source APIs off-main and
            # SIGTRAP. Degrade to no capture (surfaced once) instead of crashing.
            if sys.platform == "darwin" and not getattr(
                    self, "_darwin_capture_ready", True):
                if not getattr(self, "_darwin_capture_warned", False):
                    self._darwin_capture_warned = True
                    print("[HotkeyManager] macOS keyboard capture disabled: the "
                          "keycode_context main-thread shim is unavailable, so "
                          "starting the pynput listener would risk a Text-Input-"
                          "Source SIGTRAP. Skipping listener start (no capture).")
                return
            keyboard_module = _keyboard_module()
            if sys.platform == "win32":
                # Windows suppression goes through the win32 event filter, NOT
                # by returning False from on_press (that raises StopException and
                # KILLS the listener). See _win32_event_filter.
                self.listener = keyboard_module.Listener(
                    on_press=self.on_global_key_press,
                    on_release=self.on_global_key_release,
                    win32_event_filter=self._win32_event_filter,
                )
            elif sys.platform == "darwin":
                self.listener = keyboard_module.Listener(
                    on_press=self.on_global_key_press,
                    on_release=self.on_global_key_release,
                    darwin_intercept=self._darwin_intercept,
                )
                self._wrap_darwin_messages(self.listener)
            else:
                self.listener = keyboard_module.Listener(
                    on_press=self.on_global_key_press,
                    on_release=self.on_global_key_release,
                )
            self.listener.start()
            self.is_listening = True

    def _win32_event_filter(self, msg, data):
        """pynput win32 event filter — the CORRECT Windows suppression channel.

        Returning False from on_press/on_release does NOT suppress on Windows;
        pynput interprets it as StopException and stops the listener entirely
        (the cause of the "first grabbed key sticks, then no input works" bug).
        The supported mechanism is this filter calling ``suppress_event()``.

        For a grabbed key that must be suppressed we enqueue the event here
        (because suppress_event() prevents on_press/on_release from firing)
        and then suppress it at the OS level. Every other key returns True and
        flows through on_press/on_release unchanged, so the listener never stops.

        vk translation is the grabber's dynamic map first (the installed grab
        set: every keymap-bound key of the focused game), then the static
        movement table as a no-grabber fallback.

        A physical key's disposition is decided at its key-down and holds for
        its repeats and its key-up, whatever the grabs become in between (the
        macOS tap's pairing law, _darwin_intercept). Every key-down is
        recorded by vk in _win_held, withheld or native; a key-down for a key
        in that record is a repeat (see _WIN32_REPEAT_GAP_S) and inherits;
        the key-up clears the record and follows the same disposition.
        Deciding each repeat afresh broke both ways: a key that went down
        natively and became withheld mid-hold (a keyset edit) had its key-up
        eaten, leaving it down in the focused game; a key that went down
        withheld and became native mid-hold (the focus moved to a toon on
        passthru or to another app, chat opened) reached that window as a new
        press (the system never saw the withheld down) and its key-up was
        eaten, so the window kept the key down. Changed behaviour: a key held
        across chat opening, a focus move to another window or a flip to
        passthru keeps its disposition until it is released.
        """
        keysym = None
        do_suppress = False
        # This event's listener: a deferred stop (see _defer_stop) may clear
        # self.listener on the GUI thread while this runs.
        listener = self.listener
        try:
            vk = getattr(data, "vkCode", None)
            if msg in (_WM_KEYDOWN, _WM_SYSKEYDOWN):
                self._win_native_repeat = False
                self._win_press_elsewhere = False
                at = self._clock()
                held = self._win_held.get(vk)
                repeat = (held is not None and self._win_last_down == vk
                          and at - held.at <= _WIN32_REPEAT_GAP_S)
                self._win_last_down = vk
                if repeat:
                    held.at = at
                    if not held.withheld:
                        self._win_native_repeat = True
                        self._win_press_elsewhere = held.elsewhere
                        return True      # a native press repeats natively
                    keysym = held.keysym
                    # Withheld press: its repeats are withheld too, and go
                    # to the router as repeats (a held key's hold dedups
                    # them; a repeat of a press the router never took, or
                    # one a drain released since, presses no toon).
                    if self.window_manager.should_capture_input():
                        try:
                            key_events.put_key(self.key_event_queue, "keyrepeat", keysym,
                                               True, timeout=0.05)
                        except queue.Full:
                            print("[HotkeyManager] queue full, dropping suppressed keydown")
                    do_suppress = True
                elif held is None and self._win_async_down(vk):
                    # Not in the record, yet the system already holds it down:
                    # it went down while this hook was not running (stopped
                    # and started again on a focus change: the foreground is
                    # NULL for a moment while activation moves, and the
                    # record went with the listener). Its key-down reached
                    # the window natively, so its repeats and its key-up do
                    # too. A withheld key-down never reached the system,
                    # which is why the stop waits for those (_defer_stop).
                    self._win_held[vk] = _WinHeld(False, None, at)
                    self._win_native_repeat = True
                    return True
                else:
                    # A new press. A record still here lost its key-up; this
                    # press replaces it.
                    if held is not None and held.withheld:
                        self._suppressed_down.discard(held.keysym)
                    keysym = self._win_keysym(vk)
                    withheld = False
                    # One read of the window in front decides both: another
                    # program's key is never withheld from it, and on_press
                    # never routes it (the poll's focus can be 0.1 s old).
                    elsewhere = self._win_foreground_elsewhere()
                    self._win_press_elsewhere = elsewhere
                    if keysym is not None and not elsewhere:
                        sp = self.suppress_predicate
                        if sp is not None and sp(keysym) \
                                and self.window_manager.should_capture_input():
                            # Suppressed: enqueue ourselves, honouring the
                            # same capture gate as on_press.
                            try:
                                key_events.put_key(self.key_event_queue, "keydown", keysym,
                                                   True, timeout=0.05)
                            except queue.Full:
                                print("[HotkeyManager] queue full, dropping suppressed keydown")
                            withheld = True
                    self._win_held[vk] = _WinHeld(withheld, keysym, at, elsewhere)
                    if not withheld:
                        if self._stop_deferred_until is not None and held is not None \
                                and held.withheld and not self._withheld_down():
                            self._withheld_released.emit()   # a stale one replaced
                        return True      # not suppressed: on_press enqueues it
                    self._suppressed_down.add(keysym)
                    do_suppress = True
            elif msg in (_WM_KEYUP, _WM_SYSKEYUP):
                held = self._win_held.pop(vk, None)
                if self._win_last_down == vk:
                    self._win_last_down = None
                if held is None or not held.withheld:
                    return True  # down was delivered natively; the up must be too
                keysym = held.keysym
                self._suppressed_down.discard(keysym)
                # Withheld down -> withhold the up and enqueue it so a held
                # key is never stranded down on a bg toon.
                try:
                    key_events.put_key(self.key_event_queue, "keyup", keysym, True, timeout=0.05)
                except queue.Full:
                    print("[HotkeyManager] queue full, dropping suppressed keyup")
                do_suppress = True
                if self._stop_deferred_until is not None and not self._withheld_down():
                    self._withheld_released.emit()
        except Exception as e:  # noqa: BLE001
            if _ITRACE:
                _itrace("hk_filter", f"error msg={msg} err={e}")
            return True
        if do_suppress and listener is not None:
            if _ITRACE:
                _itrace("hk_filter", f"suppress msg={msg} keysym={keysym}")
            # Raises SuppressException (NOT an error we catch) → OS-level suppress.
            listener.suppress_event()
        return True

    def _win_foreground_elsewhere(self) -> bool:
        """(The hook, Windows.) The window in front right now, read at the
        key: a window that is neither the game the poll last saw in front nor
        any other listed game. Its key is then that program's alone: never
        withheld and never routed. The poll reads the focus every 0.1 s, and a
        key typed in the next program within that time was taken from it and
        sent to the toons (security audit area 3, note 5). No window in front
        (the moment between two game windows) and another game in front leave
        the decision to the poll's reading: nobody would get the key natively,
        and a game would get it twice (natively and from the router)."""
        try:
            import ctypes
            hwnd = ctypes.windll.user32.GetForegroundWindow()
        except Exception:  # noqa: BLE001
            return False
        if not hwnd:
            return False
        wid = str(int(hwnd))
        try:
            if wid == str(self.window_manager.get_active_window()):
                return False
            return wid not in {str(w) for w in self.window_manager.get_window_ids()}
        except Exception:  # noqa: BLE001
            return False

    def _win_async_down(self, vk) -> bool:
        get = self._async_key_down
        if get is None:
            try:
                import ctypes
                user32 = ctypes.WinDLL("user32")
                user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
                user32.GetAsyncKeyState.restype = ctypes.c_short
                get = self._async_key_down = (
                    lambda v: bool(user32.GetAsyncKeyState(int(v)) & 0x8000))
            except Exception:  # noqa: BLE001
                get = self._async_key_down = (lambda v: False)
        try:
            return bool(vk is not None and get(vk))
        except Exception:  # noqa: BLE001
            return False

    def _win_keysym(self, vk):
        """The keysym a vk is grabbed under, or None: not a grabbable key."""
        keysym = None
        lookup = self.vk_keysym_lookup
        if lookup is not None:
            try:
                keysym = lookup(vk)
            except Exception:
                keysym = None
        if keysym is None:
            keysym = _WIN32_MOVEMENT_VK.get(vk)
        return keysym

    def _quartz_for_intercept(self):
        import Quartz
        return Quartz

    def _darwin_intercept(self, event_type, event):
        """macOS suppression channel (suppress-only; mirrors the Linux model).
        Return None to suppress OS delivery, or the event to pass it through.
        NEVER enqueues — on_global_key_press/on_global_key_release are the single
        enqueue point and fire even for events suppressed here.

        It decides nothing for a fresh press either: pynput calls on_press
        first for the same event, on_press decides (_darwin_decide_press) and
        queues the press with its decision, and this applies that decision
        to that event only. So the router always knows whether the focused
        game got the press, and a press is never withheld without being
        queued. No decision for an event = not withheld.

        Pairing law (the win32 _suppressed_down analog, hardened): the INITIAL
        (non-repeat) keydown's suppress decision owns the entire hold.
        Autorepeat keydowns inherit it without a fresh consult, and the keyup
        is suppressed IFF the keydown was. Deciding each event from CURRENT
        grab state stranded keys at the OS level whenever that state flipped
        mid-hold (grabs installed/uninstalled, chat opened/closed): a
        natively-delivered keydown whose release got eaten leaves the focused
        client holding the key forever. The repeat-inherit half: without it,
        the first autorepeat after a mid-hold flip re-decides suppress,
        enters the pairing set, and eats the release of a key the client
        received natively. _win32_event_filter keeps the same law."""
        try:
            Q = self._quartz_for_intercept()
        except Exception:
            return event
        # Only key-down/up flow through the suppress logic. pynput's keyboard tap
        # ALSO delivers flagsChanged (modifiers), NSSystemDefined (media keys),
        # and tap-disabled notifications; reading kCGKeyboardEventKeycode on those
        # is meaningless and could collide with a movement keycode, so pass them
        # all through untouched. Tap-disabled note: pynput 1.8 keeps its event tap
        # as a local and does not expose it, so it cannot be re-enabled from here;
        # the tap is instead recreated whenever the listener restarts on a focus
        # change (a dedicated tap-health monitor is deferred, spec Section 4).
        if event_type not in (Q.kCGEventKeyDown, Q.kCGEventKeyUp):
            return event
        # Fail-open: the tap thread must NEVER raise (a raising suppress
        # predicate or a failed import would otherwise silently kill capture).
        # Mirrors _win32_event_filter's broad guard; on any error pass the event
        # through unchanged.
        try:
            from utils import macos_keycodes
            keycode = Q.CGEventGetIntegerValueField(event, Q.kCGKeyboardEventKeycode)
            keysym = macos_keycodes.keysym_for_cgkeycode(keycode)
            if keysym is None:
                return event  # a key we don't translate -> normal processing
            if event_type == Q.kCGEventKeyUp:
                # Paired: eat the release IFF the press was eaten. A release
                # whose press the OS delivered must be delivered too, and a
                # release whose press we withheld must never leak (the client
                # never saw the down). No fresh predicate/PID consult — the
                # down's decision owns it.
                if keysym in self._suppressed_down:
                    self._suppressed_down.discard(keysym)
                    if _ITRACE:
                        _itrace("hk_intercept", f"suppress keyup (paired) keysym={keysym}")
                    return None
                return event
            # KeyDown. Autorepeats inherit the initial down's decision; only a
            # fresh physical press may change the pairing set.
            try:
                is_repeat = bool(Q.CGEventGetIntegerValueField(
                    event, Q.kCGKeyboardEventAutorepeat))
            except Exception:
                is_repeat = False
            if is_repeat:
                return None if keysym in self._suppressed_down else event
            # A fresh press: on_press decided it for THIS event (the same
            # object pynput handed it, _wrap_darwin_messages) and queued it
            # with that decision. An event on_press made no decision for
            # (it dropped the press, or it never saw it) is not withheld:
            # withholding it would send it nowhere.
            decided = self._darwin_decision
            if decided is not None and decided[0] is event:
                if decided[1]:
                    if _ITRACE:
                        _itrace("hk_intercept", f"suppress keysym={keysym}")
                    return None
                return event
            # Fresh native down supersedes any stale pairing entry (a
            # release lost while the tap was disabled would otherwise eat
            # this hold's future release).
            self._suppressed_down.discard(keysym)
            if _ITRACE:
                _itrace("hk_intercept", f"pass (no decision for this event) keysym={keysym}")
            return event
        except Exception as e:  # noqa: BLE001
            if _ITRACE:
                _itrace("hk_intercept", f"error keysym-path err={e}")
            return event

    def _wrap_darwin_messages(self, listener) -> None:
        """pynput 1.8's darwin _handler hands one event object to
        _handle_message (which calls on_press / on_release) and then to the
        intercept (pynput/_util/darwin.py; tests/test_hotkey_manager_darwin
        pins the order). The wrap names that event for on_press, which
        decides the press once and queues it with that decision; the
        intercept applies the decision to that same event only. A listener
        without _handle_message (a pynput that changed) gets no wrap: then
        no press is decided, so none is withheld (the focused game keeps its
        own keys; nothing is lost), said once."""
        orig = getattr(listener, "_handle_message", None)
        if orig is None:
            print("[HotkeyManager] macOS: this pynput has no _handle_message: "
                  "no key is held back from the focused game")
            return

        def handle(proxy, event_type, event, refcon, injected, _orig=orig):
            self._darwin_event = (event_type, event)
            self._darwin_foreign_pid = 0
            self._darwin_decision = None
            self._darwin_repeat = False
            try:
                return _orig(proxy, event_type, event, refcon, injected)
            finally:
                self._darwin_event = None
                self._darwin_foreign_pid = 0
        listener._handle_message = handle

    def _darwin_event_keysym(self, Q, event):
        from utils import macos_keycodes
        keycode = Q.CGEventGetIntegerValueField(event, Q.kCGKeyboardEventKeycode)
        return macos_keycodes.keysym_for_cgkeycode(keycode)

    def _darwin_decide_press(self) -> bool:
        """(macOS, on_press) The decision for the key-down being handled:
        True = withheld from the window in front. Made once per physical
        press: an autorepeat inherits the press's; a modifier (flagsChanged)
        is never withheld (the intercept passes those). Recorded with the
        event for the intercept that follows."""
        current = self._darwin_event
        if current is None:
            return False
        event_type, event = current
        try:
            Q = self._quartz_for_intercept()
            # The poll can still name a game after another app took focus.
            # Read once for routing AND suppression, including unbound keys,
            # modifiers and repeats. Unknown PID or game list keeps the poll.
            pids = self._darwin_game_pids
            try:
                pid = int(Q.CGEventGetIntegerValueField(event, Q.kCGEventTargetUnixProcessID))
            except Exception:
                pid = 0
            self._darwin_foreign_pid = pid if pid > 0 and pids and pid not in pids else 0
            if self._darwin_foreign_pid:
                return False
            if event_type != Q.kCGEventKeyDown:
                return False
            keysym = self._darwin_event_keysym(Q, event)
            if keysym is None:
                return False
            try:
                repeat = bool(Q.CGEventGetIntegerValueField(
                    event, Q.kCGKeyboardEventAutorepeat))
            except Exception:
                repeat = False
            self._darwin_repeat = repeat
            if repeat:
                withheld = keysym in self._suppressed_down
            else:
                withheld = self._darwin_fresh_decision(keysym)
            self._darwin_decision = (event, withheld, keysym)
            return withheld
        except Exception as e:  # noqa: BLE001
            if _ITRACE:
                _itrace("hk_intercept", f"error deciding err={e}")
            return False

    def _undecide_press(self) -> None:
        """The press on_press decided was not queued: its decision does not
        stand. macOS: the intercept that follows passes this event, and a
        fresh press leaves no pairing entry, so its key-up passes too. A
        repeat keeps its press's decision: let through alone it would be a
        second press, in the game, of a key the router holds (a lost repeat
        is harmless: the router's hold goes on). X11 and Windows: nothing to
        undo, the server or the filter has already routed the event."""
        decided = getattr(self, "_darwin_decision", None)
        if decided is None or self._darwin_repeat:
            return
        event, withheld, keysym = decided
        self._darwin_decision = (event, False, keysym)
        if withheld and keysym:
            self._suppressed_down.discard(keysym)
        if _ITRACE:
            _itrace("hk_intercept", f"undecided (not queued) keysym={keysym}")

    def _darwin_fresh_decision(self, keysym) -> bool:
        # Chord-capture holiday: a recording capture widget must SEE the
        # chord, so fresh keydowns are never suppressed while it runs.
        if chord_capture_state.is_active():
            self._suppressed_down.discard(keysym)
            return False
        sp = self.suppress_predicate
        if sp is None or not sp(keysym):
            self._suppressed_down.discard(keysym)
            return False
        self._suppressed_down.add(keysym)
        return True

    def _darwin_release_mark(self) -> bool:
        """(macOS, on_release) Whether the key-up being handled belongs to a
        withheld press (the intercept that follows eats it then)."""
        current = self._darwin_event
        if current is None:
            return False
        event_type, event = current
        try:
            Q = self._quartz_for_intercept()
            if event_type != Q.kCGEventKeyUp:
                return False
            return self._darwin_event_keysym(Q, event) in self._suppressed_down
        except Exception:  # noqa: BLE001
            return False

    def _press_mark(self, normalized) -> bool:
        """The hook's decision for the press on_press is handling: True when
        the window in front did not get it (the router is its only delivery
        there). Windows: on_press runs only for a press the filter let
        through. macOS: decided here (_darwin_decide_press). X11: the grab's
        state now (withheld_now)."""
        if sys.platform == "win32":
            return False
        if sys.platform == "darwin":
            return self._darwin_decide_press()
        return self._x11_mark(normalized)

    def _release_mark(self, normalized) -> bool:
        if sys.platform == "win32":
            return False
        if sys.platform == "darwin":
            return self._darwin_release_mark()
        return self._x11_mark(normalized, press=False)

    def _x11_mark(self, normalized, press=True) -> bool:
        lookup = self._withheld_now
        if lookup is None or not normalized:
            return False
        try:
            return bool(lookup(normalized) if press else lookup(normalized, press=False))
        except Exception:  # noqa: BLE001
            return False

    def _stop_listener(self):
        if not self.is_listening or not self.listener:
            return
        # _on_active_window_changed runs on the GUI thread via a Qt queued
        # connection from WindowManager's poll thread. listener.join blocks
        # for up to its timeout while pynput's X record session tears down,
        # which freezes the UI on every focus-out. Join in a background
        # thread so the GUI thread is unblocked immediately.
        listener = self.listener
        self.listener = None
        self.is_listening = False
        self.pressed_keys.clear()
        # Clearing _hotkey_down prevents a permanent wedge when a skipped key's
        # physical release is missed because it happened while the listener was
        # stopped (a focus-out). _held_keys goes stale the same way, and so
        # does _suppressed_down (a release that lands while the listener is
        # stopped is delivered natively and never clears its entry; a stale
        # entry would wrongly eat a future native keyup after restart).
        self._hotkey_down.clear()
        self._router_hotkey_down.clear()
        self._held_keys.clear()
        self._suppressed_down.clear()
        self._win_held.clear()
        self._win_last_down = None
        self._stop_deferred_until = None
        # Race guard: pynput's _stop_platform reaches for self._display_record
        # which the worker thread sets early in _run(). If stop() is called
        # before that line lands (very fast app launch + close cycle), pynput
        # raises AttributeError. We swallow the known cases so closeEvent's
        # remaining shutdown calls still run.
        try:
            listener.stop()
        except AttributeError:
            pass
        threading.Thread(
            target=lambda: _join_quietly(listener),
            daemon=True,
            name="hotkey-listener-cleanup",
        ).start()

    def normalize_key(self, key):
        # Check vk FIRST for numpad keys: on X11 a numpad key may have both
        # key.char (e.g. '.') and key.vk (e.g. 65454 = KP_Decimal) set.
        # The vk table takes priority so KP_Decimal is not confused with period.
        vk = getattr(key, 'vk', None) or (key if isinstance(key, int) else None)
        if vk is not None:
            mapped = self.PYNPUT_VK_MAP.get(int(vk))
            if mapped is not None:
                return mapped
        if hasattr(key, 'char') and key.char:
            # win32 ONLY: while Ctrl is physically down, pynput translates a
            # letter through ToUnicodeEx and reports the C0 control char
            # (Ctrl+W = '\x17'), on the press AND on the release. With Ctrl
            # bound as jump that turned every movement letter pressed or
            # released mid-jump into an unroutable key: the press was lost,
            # and a release stranded the toon walking. The virtual-key code
            # is the letter regardless of modifier state, so prefer it.
            if (sys.platform == "win32" and vk is not None
                    and len(key.char) == 1 and ord(key.char) < 32
                    and 0x41 <= int(vk) <= 0x5A):
                return chr(int(vk) + 32)
            return key.char.lower() if key.char.isalpha() else key.char
        name = getattr(key, 'name', None)
        if name:
            return self.PYNPUT_NAME_MAP.get(name.lower(), None)
        # win32 ONLY: with Ctrl/Alt held, pynput reports char=None for letter
        # and digit keys (the WM_CHAR translation is suppressed), leaving only
        # the raw virtual-key code. VK 0x30-0x39 / 0x41-0x5A ARE the ASCII
        # digit/uppercase-letter codes, so map them directly. NOT applied on
        # darwin (ANSI keycodes are layout-relative, not ASCII) or Linux
        # (X keysyms surface the char even under modifiers).
        if sys.platform == "win32" and vk is not None:
            vk = int(vk)
            if 0x30 <= vk <= 0x39:
                return chr(vk)           # '0'..'9'
            if 0x41 <= vk <= 0x5A:
                return chr(vk + 32)      # 'a'..'z' (lowercase, chord canonical)
        return None

    def _mods_down(self) -> frozenset:
        """The modifier families held for a hotkey match: those on_press saw
        go down, and on Windows those the hook is withholding. A withheld
        key-down never reaches on_press (suppress_event()), so with a keyset
        that binds Shift, Ctrl or Alt a chord on it matched as the bare key
        and never fired from a game. The withheld ones are read from
        _win_held, the hook's own record of each key from its key-down to its
        key-up (cleared with the listener), on this same hook thread."""
        down = set(self.pressed_keys)
        for held in list(self._win_held.values()):
            if held.withheld:
                fam = _KEYSYM_MOD_FAMILY.get(held.keysym)
                if fam:
                    down.add(fam)
        return frozenset(m for m in _MODS if m in down)

    def on_global_key_press(self, key):
        # Even though we stop the listener, double check capturing rules
        if not self.window_manager.should_capture_input():
            if _ITRACE:
                _itrace("hk_press", f"DROP keydown (should_capture=False) raw={key!r} "
                                    f"active={self.window_manager.active_window_id!r}")
            return None
        if sys.platform == "win32" and self._win_press_elsewhere:
            # The hook read another program in front at this key's press: its
            # key alone, whatever the poll still says.
            if _ITRACE:
                _itrace("hk_press", f"DROP keydown (another program in front) raw={key!r}")
            return None
        # Chord-capture holiday: the pressed keys belong to the recording
        # capture widget - no hotkey consult (re-recording a bound chord must
        # not fire it), no keydown enqueue (a recorded 'w' is a chord key,
        # not movement). Keyups below stay ungated so a hold enqueued before
        # the capture began still drains downstream.
        if chord_capture_state.is_active():
            if _ITRACE:
                _itrace("hk_press", f"DROP keydown (chord capture) raw={key!r}")
            return None

        normalized = None
        # The decision for this press stands only once the press is queued
        # (or eaten on purpose by a hotkey). A press dropped before that, by
        # an error or a full queue, must not stay withheld: nobody would
        # deliver it (_undecide_press).
        decided = keep = False
        try:
            normalized = self.normalize_key(key)
            # The hook's decision for this press, made once and carried by
            # every event queued for it below (services/key_events). A press
            # returned from above was not decided, so not withheld; nor is
            # one with no key name, which is never queued.
            withheld = self._press_mark(normalized) if normalized else False
            decided = bool(normalized)
            # A positive foreign target gets its own keys. Our own windows
            # still match hotkeys, but never send typing to a stale game.
            # Releases below must still pair a press made before the move.
            foreign = sys.platform == "darwin" and normalized and self._darwin_foreign_pid
            if foreign and foreign != os.getpid():
                return None
            fam = _MOD_FAMILY.get(getattr(key, "name", "") or "")
            if fam:
                self.pressed_keys.add(fam)
            elif hasattr(key, 'char') and key.char:
                self.pressed_keys.add(key.char)
            # `not fam` matters: modifiers DO normalize (ctrl_l -> Control_L),
            # so without it modifier presses would enter _held_keys and
            # poison the full-set consult.
            if normalized and not fam and self._hotkey_hook is not None:
                mods = self._mods_down()
                # Ctrl chords surface as control chars ('\x08' for ctrl+h);
                # map back to the letter so the binding table ('h') matches.
                # Accepted limitation: shifted symbols (shift+2 = '@') are not
                # reverse-mapped; letter/digit/F-key chords are the supported set.
                hook_key = normalized
                if (len(hook_key) == 1 and ord(hook_key) < 32
                        and "ctrl" in self.pressed_keys):
                    hook_key = chr(ord(hook_key) + 96)   # '\x08' -> 'h'
                self._held_keys.add(hook_key)
                # Two-step consult, larger set first: the full held set
                # matches a two-key chord on its SECOND key's press; on a
                # miss, the just-pressed key alone matches single-key
                # bindings even while an unbound key happens to be held.
                # A two-key chord's FIRST member missed the table when it
                # was pressed and was enqueued normally - this mirrors the
                # X-side replay semantics, where a partner-up member press
                # replays to the focused window.
                held = frozenset(self._held_keys)
                action_id = self._hotkey_hook(mods, held)
                # A full-set match with >1 held keys is a two-key-chord
                # binding (the hook is an exact-set lookup).
                two_key_match = action_id is not None and len(held) > 1
                if action_id is None and len(held) > 1:
                    action_id = self._hotkey_hook(mods, frozenset({hook_key}))
                if action_id is not None:
                    if _ITRACE:
                        _itrace("hk_press", f"HOTKEY {action_id} ({hook_key})")
                    fire = self._fire_hotkeys
                    if not fire and self._hotkey_tap_fallback:
                        # Provider mode: fire ONLY what the provider can
                        # never see - a chord whose key this tap suppressed
                        # at the OS (Carbon sits AFTER the session tap,
                        # CP9), or a two-key chord (not representable by
                        # RegisterEventHotKey). Everything else already
                        # fired (or will fire) provider-side.
                        fire = (two_key_match
                                or normalized in self._suppressed_down
                                or hook_key in self._suppressed_down)
                    chord_keys = held if two_key_match else frozenset({hook_key})
                    # Typed into a text field of ours: a letter there, no hotkey.
                    typed_here = self._typed_into_ours(mods, chord_keys)
                    if typed_here and _ITRACE:
                        _itrace("hk_press", f"HOTKEY {action_id} ({hook_key}) NOT FIRED: "
                                            "typed into a text field of ours")
                    if fire and not foreign and self._hotkey_to_router(mods, chord_keys):
                        # A typeable chord: whether it is a hotkey or a letter
                        # in a chat line is the router's call, made in key
                        # order against the line state that key meets.
                        first = hook_key not in self._router_hotkey_down
                        self._router_hotkey_down.add(hook_key)
                        emit = None
                        if (first or action_id in self._hotkey_repeat_ok) and not typed_here:
                            emit = functools.partial(self.hotkey_triggered.emit, action_id)
                        try:
                            key_events.put_hotkey(self.key_event_queue, normalized, first,
                                                  emit, withheld, timeout=0.05)
                            keep = True
                        except queue.Full:
                            print("[HotkeyManager] Warning: key event queue full after "
                                  "timeout, dropping a hotkey")
                        return None
                    first = hook_key not in self._hotkey_down
                    self._hotkey_down.add(hook_key)
                    if fire and not typed_here and (
                            first or action_id in self._hotkey_repeat_ok):
                        # Cross-thread emission auto-queues to the GUI-thread
                        # receiver (this runs on the pynput listener thread).
                        self.hotkey_triggered.emit(action_id)
                    keep = True       # the hotkey's own key: eaten on purpose
                    return None                       # never enqueue
                # No match: drop any tracked hold for BOTH key forms BEFORE the
                # enqueue. A chord key held while its modifiers are released
                # re-presses (auto-repeat) WITHOUT a match and is enqueued as a
                # keydown -- by construction its keyup must then pass too, or
                # the game is stuck with a stranded held key.
                self._hotkey_down.discard(normalized)
                self._hotkey_down.discard(hook_key)
                self._router_hotkey_down.discard(normalized)
                self._router_hotkey_down.discard(hook_key)
            if normalized and not foreign:
                # Windows and macOS: the hook knows this key-down repeats a
                # key still down; the router takes it as a press only for a
                # key it holds.
                repeat = self._win_native_repeat or self._darwin_repeat
                kind = "keyrepeat" if repeat else "keydown"
                try:
                    key_events.put_key(self.key_event_queue, kind, normalized, withheld,
                                       timeout=0.05)
                    keep = True
                    if _ITRACE and normalized in ("Return", "Escape"):
                        _itrace("hk_press", f"ENQUEUE keydown {normalized} "
                                            f"active={self.window_manager.active_window_id!r}")
                except queue.Full:
                    print("[HotkeyManager] Warning: key event queue full after timeout, dropping keydown event.")
        except Exception as e:
            print(f"[HotkeyManager] Keydown handler error: {e}")
        finally:
            if decided and not keep:
                self._undecide_press()

        # Suppression is handled by the platform layer, NOT by returning False
        # here: on Windows that stops the listener (use _win32_event_filter); on
        # Linux the X11 passive grab suppresses at the X level. Returning False
        # from a pynput callback ALWAYS stops the listener, so we never do it.
        return None

    def on_global_key_release(self, key):
        normalized = None
        try:
            fam = _MOD_FAMILY.get(getattr(key, "name", "") or "")
            if fam:
                self.pressed_keys.discard(fam)
            elif hasattr(key, 'char') and key.char:
                self.pressed_keys.discard(key.char)

            normalized = self.normalize_key(key)
            if normalized:
                # The press was tracked under the ctrl-mapped form when ctrl was
                # held; ctrl may be released before OR after the letter, so the
                # release can surface as EITHER form ('\x08' or 'h') -- skip if
                # either is tracked (no should_capture_input() gate, like the
                # keyup path below: this must run even when capture turned off
                # mid-hold).
                hook_key = normalized
                if (len(hook_key) == 1 and ord(hook_key) < 32
                        and "ctrl" in self.pressed_keys):
                    hook_key = chr(ord(hook_key) + 96)   # '\x08' -> 'h'
                # Held-set tracking: drop EVERY form this release can take.
                # The press may have been tracked under the ctrl-mapped
                # letter while this release surfaces as the raw control char
                # (ctrl already released), so the letter form is derived
                # unconditionally, not just while ctrl is still held.
                self._held_keys.discard(normalized)
                self._held_keys.discard(hook_key)
                if len(normalized) == 1 and ord(normalized) < 32:
                    self._held_keys.discard(chr(ord(normalized) + 96))
                # A press the router decided: its release goes to the router
                # like any key's (enqueued below), typed or not.
                self._router_hotkey_down.discard(normalized)
                self._router_hotkey_down.discard(hook_key)
                if normalized in self._hotkey_down or hook_key in self._hotkey_down:
                    self._hotkey_down.discard(normalized)
                    self._hotkey_down.discard(hook_key)
                    return None
            if normalized:
                try:
                    key_events.put_key(self.key_event_queue, "keyup", normalized,
                                       self._release_mark(normalized), timeout=0.05)
                    if _ITRACE and normalized in ("Return", "Escape"):
                        _itrace("hk_release", f"ENQUEUE keyup {normalized} (no capture gate) "
                                              f"active={self.window_manager.active_window_id!r}")
                except queue.Full:
                    print("[HotkeyManager] Warning: key event queue full after timeout, dropping keyup event.")
        except Exception as e:
            print(f"[HotkeyManager] Keyup handler error: {e}")

        # See on_global_key_press: never return False from a pynput callback
        # (it stops the listener). Suppression is the platform layer's job.
        return None
