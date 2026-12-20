from __future__ import annotations

import os
import queue
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from functools import lru_cache
from PySide6.QtCore import QObject, Signal

from services.chat_fsm import ChatCtx, ChatFsm, ChatFsmConfig, ChatState, KeyClass, click_config
from services.chat_fsm import _is_typeable as _typeable
from services import key_events
from services.chat_ledger import KEYBOARD, MIRROR, OURS, SOFT, TYPED, ChatLedger
from utils.cc_isolation import MOVEMENT_ACTIONS as _MOVEMENT_ACTIONS
from utils.held_key_registry import HoldKind, HeldKeyRegistry
from utils.hold_delivery import after_delivery, hold_delivery, prepared_routes
from utils.key_registry import NAMED_KEYSYMS_FROM_REGISTRY, PASSTHROUGH_KEYSYMS
from utils import input_trace
from utils.input_trace import trace as _itrace
# Re-exported so existing `from services.input_service import STRICT_TTR_SEPARATION`
# call sites keep working; the canonical home is utils/settings_keys.py.
from utils.settings_keys import STRICT_TTR_SEPARATION

# Instant action (per toon, TTR): the toon's Perform Action key goes out as
# one tap at the moment of the press, whatever the player's finger does.
INSTANT_ACTION = "action"
# Seconds between the tap's keydown and keyup. 0 = one call to the backend's
# send_key (press and release back to back, the shape MultiTool's earliest
# releases used: `xdotool key`); the game takes a zero-length tap. Any other
# value sends keydown, waits on the input thread, then keyup.
INSTANT_ACTION_TAP_GAP_S = 0.0

# A held key is pressed again in the window that lost the focus (its engine
# dropped every key it held) when, by that toon's own keyset, it is one of
# these actions: the walk directions and jump. No other key: a one-shot or a
# charge key (book, throw) pressed again would act twice.
REPRESS_ACTIONS = frozenset({"forward", "reverse", "left", "right", "jump"})

# The chat gate's healers: it ends a capture because what is held cannot be
# chat (a bound tap or hold, two bound keys held together, or no typing for
# its TTL). The keys still down then are pressed for the background toons
# at once (_press_held_after_demote), as REPRESS_ACTIONS decides. A close by
# the player (send, Escape) or a focus move is not a demote.
# With TTMT_CHAT_CLICK (services/chat_fsm.py): a capture that rested on one
# letter after a click lapses (click_lapse) or a caret key held in it demotes
# (demote_caret); the keys held then are the player's too.
DEMOTE_CAUSES = frozenset({"demote_tap", "demote_hold", "demote_chord", "ttl",
                           "click_lapse", "demote_caret", "demote_updown"})
# TTMT_CHAT_CLICK updown: the walk actions that make a held Up or Down the
# focused toon's movement (ChatCtx.focused_moves).
UPDOWN_WALK = frozenset({"forward", "reverse"})
# A click waits this long after its button came up for the focus change it
# caused to reach the gate (the window list polls; the slot is queued), then
# is dropped: not a click in the focused game window.
CLICK_FOCUS_WAIT_S = 0.5
# The chat gate's window when a capture starts while the focus reads as no
# window (macOS reads None while MultiTool's own window is in front): the
# lines mirrored from it then have a source, so what is typed and the
# closing key reach them, as with the app's own window id on X11 and
# Windows. Never a listed window, so no line of its own is kept.
OWN_WINDOW = "multitool"

# Keys are routed only while a listed game window has the focus.
OWN_WINDOW_STAMP = ("[Input] keys in a window of MultiTool's move no toon: "
                    "only a game window in front routes")
# A BackSpace that a keyset binds (Perform Action) is that action outside a
# chat line, never a chat edit there (services/chat_fsm.py).
BOUND_BACKSPACE_STAMP = "[Input] a bound BackSpace is its action outside a chat line"

# How a press the keyboard hook WITHHELD reaches the focused game, for each
# chat-gate verdict (I1). The law: a withheld press reaches the focused game
# by exactly one path, or is eaten on purpose; a press the hook let through
# is never sent there again. The hook's decision rides with each press
# (services/key_events) and is kept for its repeats and its key-up
# (_press_marks); nothing works it out again later.
#   ROUTER:   the router's own send for the toon (_send_logical_action_km):
#             its keyset's binding, a tap with Instant action or the key held.
#             A key the focused toon's own keyset does not bind is another
#             toon's key under strict separation: eaten on purpose.
#   AS_TYPED: the key itself, as the player typed it (_deliver_as_typed):
#             once, its modifiers down at that moment, its key-up paired,
#             its repeats forwarded; BackSpace as taps.
# A verdict without an answer here fails at import.
ROUTER, AS_TYPED = "router", "as typed"
FOCUSED_DELIVERY = {
    KeyClass.MOVEMENT: ROUTER,
    KeyClass.MODIFIER: AS_TYPED,
    KeyClass.TYPING: AS_TYPED,
    KeyClass.SUPPRESS: AS_TYPED,
    KeyClass.EDIT: AS_TYPED,
    KeyClass.ACTION: AS_TYPED,
    KeyClass.CHORD_OPEN: AS_TYPED,
    KeyClass.CHORD_SEND: AS_TYPED,
    KeyClass.CHORD_CLOSE: AS_TYPED,
    KeyClass.ESCAPE_CLEAR: AS_TYPED,
}
if set(FOCUSED_DELIVERY) != set(KeyClass):
    raise ImportError("FOCUSED_DELIVERY has no answer for "
                      f"{sorted(k.name for k in set(KeyClass) - set(FOCUSED_DELIVERY))}")
WITHHELD_STAMP = ("[Input] withheld keys: each reaches the focused game once, "
                  "from the router (the hook marks each press)")

WASD_KEYS     = frozenset({'w', 'a', 's', 'd'})
MOVEMENT_KEYS = WASD_KEYS | frozenset({'Up', 'Down', 'Left', 'Right', 'space'})
ARROW_KEYS    = frozenset({'Up', 'Down', 'Left', 'Right'})
ARROW_TO_WASD = {'Up': 'w', 'Down': 's', 'Left': 'a', 'Right': 'd'}

MODIFIER_KEYS = frozenset({'Shift_L', 'Shift_R', 'Control_L', 'Control_R', 'Alt_L', 'Alt_R'})
MODIFIER_PREFIX = {
    'Shift_L': 'shift', 'Shift_R': 'shift',
    'Control_L': 'ctrl', 'Control_R': 'ctrl',
    'Alt_L': 'alt', 'Alt_R': 'alt',
}

# Alias so the existing _KEYSYM_LOOKUP.update(NAMED_KEYSYMS) line below works unchanged.
# The registry adds Home, End, Prior, Next, Insert to what was previously here.
NAMED_KEYSYMS: dict[str, str] = NAMED_KEYSYMS_FROM_REGISTRY

CHAR_TO_PHYSICAL_KEYSYM = {
    **{c: c for c in 'abcdefghijklmnopqrstuvwxyz'},
    **{c: c for c in '0123456789'},
    '-': 'minus',        '=': 'equal',
    '[': 'bracketleft',  ']': 'bracketright',
    '\\': 'backslash',   ';': 'semicolon',
    "'": 'apostrophe',   ',': 'comma',
    '.': 'period',       '/': 'slash',
    '`': 'grave',
    '!': '1',  '@': '2',  '#': '3',  '$': '4',  '%': '5',
    '^': '6',  '&': '7',  '*': '8',  '(': '9',  ')': '0',
    '_': 'minus',        '+': 'equal',
    '{': 'bracketleft',  '}': 'bracketright',
    '|': 'backslash',    ':': 'semicolon',
    '"': 'apostrophe',   '<': 'comma',
    '>': 'period',       '?': 'slash',
    '~': 'grave',
}

# Fix #8: Pre-built combined lookup dict for O(1) keysym resolution
_KEYSYM_LOOKUP = {}
_KEYSYM_LOOKUP.update(NAMED_KEYSYMS)
_KEYSYM_LOOKUP.update(CHAR_TO_PHYSICAL_KEYSYM)
# Add lowercase alpha mappings (handles the .lower() case)
for c in 'abcdefghijklmnopqrstuvwxyz':
    _KEYSYM_LOOKUP[c] = CHAR_TO_PHYSICAL_KEYSYM[c]


def _resolve_keysym(key):
    """Module-level send-time keysym resolver. O(1) lookup from the
    pre-built _KEYSYM_LOOKUP. Returns the X11 keysym string for a stored
    key, or None if unmapped. The InputService method below delegates here
    so both the instance call sites and registry tests share one resolver."""
    result = _KEYSYM_LOOKUP.get(key)
    if result:
        return result
    if len(key) == 1 and key.isalpha():
        return _KEYSYM_LOOKUP.get(key.lower())
    return None





class _Routing:
    """One routing decision for the focused window: the grabber command
    (("install", canonical, passthrough, route_all, route_keys), ("uninstall",)
    or None for none), the TTR strict intent, the game whose keys are routed
    (None: routing is off) and, when it is off, why."""

    __slots__ = ("command", "intent", "game", "window_id", "reason")

    def __init__(self, command, intent, game, window_id, reason):
        self.command = command
        self.intent = intent
        self.game = game
        self.window_id = window_id
        self.reason = reason

    def same_as(self, other: "_Routing") -> bool:
        return (self.command == other.command and self.intent == other.intent
                and self.game == other.game and self.window_id == other.window_id)


class _DrainRoutes(dict):
    """Prepared Wine targets for one drain. A silent helper gets one wait."""

    def __init__(self, routes):
        super().__init__(routes)
        self.silent = set()
        self.missed = {}

    def release(self, win, keysym):
        bridge, index, active = self[win]
        helper = (id(bridge), getattr(bridge, "port", None))
        if helper not in self.silent:
            result = bridge.send_prepared("up", index, keysym, active)
            if result is not None:
                return result
            self.silent.add(helper)
        if not self.missed:
            after_delivery(self._report)
        self.missed[win] = self.missed.get(win, 0) + 1
        return False  # try the ordinary fallback for every affected pair

    def _report(self):
        print("[Input] Wine helper did not answer, falling back for key-ups in "
              + ", ".join(f"{win} ({count})" for win, count in self.missed.items()))


class InputService(QObject):
    log_signal = Signal(str)
    input_log = Signal(str)
    window_ids_updated = Signal(list)
    chat_state_changed = Signal(bool)  # True = chat active, False = chat inactive
    # The windows with a chat line open (the ledger) changed: ask
    # chat_line_windows(). Emitted on whatever thread changed it.
    chat_lines_changed = Signal()
    # Windows: the listed game windows whose process reads above our
    # integrity level (UIPI: no key we send them arrives) changed. Carries
    # the whole list, [{"window_id", "pid"}], in the window list's order: a
    # state, not an event, so a window that connects late reads
    # elevated_game_details() once and misses nothing (utils/elevation_offer.py).
    # Emitted on whatever thread read it.
    elevated_games_changed = Signal(object)
    # The key router is down (_router_failed): why, in words. The session
    # stops the broadcast on it.
    router_failed = Signal(str)
    # KeymapManager calls its listeners on whichever thread edited the keymaps;
    # this carries the change to this object's thread (see _start_key_grabber).
    _keymaps_changed = Signal()

    BACKSPACE_REPEAT_DELAY    = 0.4
    BACKSPACE_REPEAT_INTERVAL = 0.05
    AUTO_REPEAT_DEDUP_WINDOW  = 0.015
    LOOP_TICK                 = 0.005
    # Fail open (_watch_router): how often the watch looks, and how long a
    # router may go without finishing a pass before it is reported down.
    ROUTER_WATCH_S            = 0.25
    ROUTER_STALL_S            = 2.0
    # Evidence from real machines, no behaviour (_pass_finished): a pass
    # longer than ROUTER_SLOW_S is said in the log, at most one line per
    # ROUTER_SLOW_EVERY_S, with the longest since the last line.
    ROUTER_SLOW_S             = 0.5
    ROUTER_SLOW_EVERY_S       = 10.0

    def __init__(self, window_manager, get_enabled_toons, get_movement_modes, get_event_queue_func,
                 get_chat_enabled=None, settings_manager=None,
                 get_keymap_assignments=None, keymap_manager=None,
                 get_chat_block_list=None, get_chat_handling_mode=None,
                 capability_provider=None):
        super().__init__()
        self.window_manager = window_manager
        self.get_enabled_toons = get_enabled_toons
        self.get_movement_modes = get_movement_modes
        self.get_event_queue = get_event_queue_func
        self.get_chat_enabled = get_chat_enabled
        self.settings_manager = settings_manager
        self.get_keymap_assignments = get_keymap_assignments
        self.keymap_manager = keymap_manager
        # Per-window UIPI delivery capability (Windows only). On Windows the hot
        # path reads a cached snapshot via peek(); focus/assignment handlers
        # refresh via the cache's get(). Off Windows the feature is a no-op: the
        # provider resolves to OK directly (no cache), so strict separation and
        # every other capability check behave exactly as before this feature.
        # Tests inject a provider directly (no cache).
        from utils.win32_integrity import _IS_WINDOWS, Capability, WindowCapabilityCache
        if capability_provider is not None:
            self._capability_provider = capability_provider
            self._capability_cache = None
        elif not _IS_WINDOWS:
            self._capability_cache = None
            self._capability_provider = lambda w: Capability.OK
        else:
            self._capability_cache = WindowCapabilityCache()
            self._capability_provider = lambda w: self._capability_cache.peek(int(w))
        # Resolved per call so changes to TTR's settings.json after service start
        # are honored without restarting the input thread. Default preserves the
        # legacy hard-coded behavior for callers that don't wire the helper.
        self.get_chat_block_list = get_chat_block_list or (lambda: {"Return", "Escape"})
        self.get_chat_handling_mode = get_chat_handling_mode
        # Routing suspended (set_routing_suspended): the service keeps running
        # but installs no key grabs, so the focused game window receives its
        # keys natively. Callers pair it with reporting no toon as enabled.
        self._routing_suspended = False
        # The last routing decision applied (_apply_routing), and the game whose
        # keys the log last said were routed (None: off).
        self._routing: _Routing | None = None
        self._routing_said: str | None = None
        self.running = False
        self.thread = None
        # Which start the router thread belongs to: a router a newer start
        # replaced leaves at its next turn; and every router thread started,
        # so a new one waits for each one before it to end (_run_after).
        self._router_gen = 0
        self._router_threads: list = []
        self._stop_event = threading.Event()
        # Fail open (_watch_router): when the run loop last finished a pass,
        # why the router is down (None: it is not), and the errors a pass
        # caught, counted by place (_note_router_error).
        self._loop_turned_at = 0.0
        # The longest pass over ROUTER_SLOW_S not said yet, and when the last
        # such line was written (_pass_finished).
        self._slow_pass_s = 0.0
        self._slow_pass_said_at: float | None = None
        self._router_failure: str | None = None
        self._router_errors: dict = {}
        self._watchdog = None
        self._watchdog_stop = threading.Event()
        # A text field of ours with the keyboard focus (utils/text_focus):
        # nothing is routed, mirrored or withheld meanwhile.
        try:
            from utils import text_focus
            self._text_focus = text_focus.watch()
        except Exception:  # noqa: BLE001
            self._text_focus = None
        self.logging_enabled = False

        # ── Chat gate FSM (DEFAULT ON; TTMT_CHAT_FSM=0 = legacy kill switch)
        # Redesign of the chat-open inference; see
        # docs/superpowers/plans/2026-07-03-chat-fsm-redesign.md. Default
        # flipped 2026-07-03 after Fedora live validation. With the kill
        # switch: the legacy Return-toggle/phantom path runs unchanged and
        # the global_chat_active/_phantom_active properties read/write plain
        # backing fields, so every legacy writer and test seed keeps
        # working. FSM mode: the properties reflect/force FSM state. The
        # legacy path (and this switch) is deleted after one beta cycle.
        self._fsm_enabled = os.environ.get("TTMT_CHAT_FSM", "1") != "0"
        # TTMT_CHAT_CLICK (off by default): a left click in the focused game
        # window is evidence for the gate (services/chat_fsm.py, "the click").
        # "1" turns on burst,unmirror,softmods,lapse,caret,updown; a comma list picks.
        # Not default-on until it has been tried in the real game. Stamped as
        # "[Input] chat_click=..." at run(); chat_fsm.CLICK_FEATURES has what
        # each does, and the one known cost (Enter soon after a click is a send).
        click_kw, self._chat_click_text = click_config(os.environ.get("TTMT_CHAT_CLICK"))
        if not self._fsm_enabled:
            click_kw, self._chat_click_text = {}, "off"
        self._chat_fsm: ChatFsm | None = (
            ChatFsm(ChatFsmConfig(**click_kw)) if self._fsm_enabled else None)
        self._chat_click_source = None
        if click_kw:
            from services.chat_click_source import ChatClickSource
            self._chat_click_source = ChatClickSource()
        # Clicks drained from the source, waiting for the focus they caused:
        # [press point, release point, release time, the active window the
        # hit test ran for, whether the release point was in it].
        self._click_pending: list = []
        self._chat_click_died_said = False
        self._fsm_focused_moves = frozenset()  # ChatCtx.focused_moves (updown)
        # The [Input] chat_click line as last said (run() completes it with
        # the capture's start); read by status reports, never starts anything.
        self.chat_click_stamp = f"[Input] chat_click={self._chat_click_text}"
        self._legacy_global_chat_active = False
        self._legacy_phantom_active = False
        # The chat lines open per game window (services/chat_ledger.py; part
        # of the gate: none with TTMT_CHAT_FSM=0). The gate is in capture
        # exactly when the focused window has an entry; _gate_window is the
        # window its capture belongs to. Window-id keyed: toon indices remap
        # whenever assign_windows re-sorts.
        self._ledger: ChatLedger | None = (
            ChatLedger(on_change=self.chat_lines_changed.emit) if self._fsm_enabled else None)
        self._gate_window: str | None = None
        # Every change of the gate (the FSM's state) is decided AND applied
        # under this one lock, on whichever thread makes it (the router's
        # keys, tick and clicks; the focus slot; a release from the GUI): the
        # FSM's state, _gate_window and the ledger change together, so no
        # apply can find the window of another thread's capture. Re-entrant:
        # an apply re-seeds the grabs through the focus slot, which syncs.
        self._gate_lock = threading.RLock()
        # Sends that belong to a line (typed into it, its open or close):
        # per thread, the windows they may go to while their line is open.
        self._line_tls = threading.local()
        # FSM-mode autorepeat guard: Windows delivers repeated WM_KEYDOWNs
        # for a held key; a repeat must not reset the FSM's hold-duration
        # tracking (750ms demote would never fire).
        self._fsm_seen_down: set = set()
        # True only during the FSM capture-entry drain: lets the drain's
        # keyups (for keydowns dispatched pre-capture) pass the
        # global_chat_active gate in _send_logical_action_km.
        self._fsm_draining = False
        # Previous managed game window, for the focus-switch-mid-capture
        # hook (the open box belongs to the PREVIOUS window).
        self._fsm_prev_game_window = None
        # Wired post-construction (main.py) like get_chat_block_list;
        # resolves TTR's configured chat/groupChat chords per event.
        self.get_chat_open_chords = None
        # Per-slot Instant action flags (ToonSession wires it after
        # construction). None: no toon taps.
        self.get_instant_action = None
        # Per-slot passthru flags (ToonSession wires it after construction):
        # a toon on no keyset. It reads as not enabled (nothing is routed to
        # it) and its window, focused, gets its keys natively: no grabs.
        # None: no toon is on passthru.
        self.get_passthru = None
        # The sets toons are on, by game: {game: positions} (ToonSession
        # wires it after construction, published with the assignments). None:
        # worked out here from the enabled slots (see _sets_in_use).
        self.get_sets_in_use = None

        # Lock order: chat gate (when already held), hold, backend. Neither
        # X11 worker takes this lock, even to publish a loss or a grant.
        self._hold_lock = threading.RLock()
        self._drain_count = 0
        self.holds = HeldKeyRegistry()
        # Focus moves (window that lost the focus, window that gained it),
        # handed from the GUI thread to the run loop, where the holds live;
        # and keys to press again whose gate opened (_repress_gate).
        self._focus_moves: queue.Queue = queue.Queue()
        # The X11 route_all grab was granted (_on_grabs_changed, the grabber's
        # thread): the run loop takes over the presses the window in front had
        # natively (_take_over_native_presses).
        self._grab_takeovers: queue.Queue = queue.Queue()
        # Toons whose seat came from their names (or whose name wait ended)
        # while keys may be held: redecide_holds, _run_seat_changes.
        self._seat_changes: queue.Queue = queue.Queue()
        self._repress_ready: queue.Queue = queue.Queue()
        self._focus_prev = None
        self._start_gate = self._start_repress_gate
        self.bg_typing_held = set()
        # Keys whose press was typed into the background lines while a line
        # was open, and how ("typing" or "edit"): each repeat of that key the
        # router sees is posted the same way, once (_fsm_repeat). Cleared at
        # the key-up and wherever the chat gate is reset.
        self._line_typed: dict = {}
        self.chat_active = set()
        self.global_chat_active = False

        # Phantom chat detection — catches whisper replies opened via mouse click
        self._phantom_char_count = 0
        self._phantom_active = False
        self._chat_last_activity = 0.0
        self.CHAT_IDLE_TIMEOUT = 15.0

        self._xlib = None
        # _xlib_backend_failed: True when a REQUESTED delivery backend could not
        # be initialized (import, construct, or connect) -- the xlib backend on
        # Linux (input_backend == "xlib") or the Win32 backend on Windows.
        # Distinct from the user explicitly selecting the xdotool backend on
        # Linux. _send_via_backend reads this to REFUSE a silent xdotool/XTEST
        # fallback, which would re-trigger the Wayland input-control portal the
        # app deliberately avoids (and can stick an auto-repeating key).
        self._xlib_backend_failed = False
        # One-shot guard so the "input delivery disabled" surfacing fires once
        # per failure episode, not on every dropped keystroke. Reset whenever a
        # working backend is (re)established.
        self._xlib_unavailable_logged = False
        # Focused-toon passthrough delivery (strict TTR). Maps a key to the
        # (window, keysym) its keydown was actually sent to, so the release is
        # paired to the exact target regardless of later focus/strict/chat
        # changes. Delivered via the reliable pynput/XRecord path because the
        # grabber's X stream is lossy under XWayland. See
        # docs/superpowers/specs/2026-06-02-focused-passthrough-delivery-design.md
        # Accessed from the run-loop thread (record on keydown, release on the
        # keyup flush) and, on focus change / shutdown, from the GUI/settings
        # thread via _drain_focused_passthrough. The hold lock pairs each
        # send with its target record before a focus change can drain it.
        self._focused_passthrough_sent: dict[str, tuple[str, str]] = {}
        # key -> the hook's decision for the press now down (True: withheld
        # from the window in front). Set at the press's key-down, used for
        # its repeats and its key-up, dropped at the key-up (I1).
        self._press_marks: dict[str, bool] = {}
        # key -> the window in front at that press's key-down (the poll's
        # reading), kept and dropped with its mark: which window had a native
        # press when the X11 grab takes it (_take_over_native_presses).
        self._press_focus: dict[str, str] = {}
        # Native presses whose releases could have been missed while away.
        self._prior_focus_presses: set[str] = set()
        # Modifier keys physically down, from the hook's events in order:
        # what a key sent "as typed" carries.
        self._mods_down: set = set()
        # Publish (away, marker) together so the router cannot pair a
        # previous marker with the return to a game.
        self._modifier_boundary = (False, None)
        self._unmarked_said: set = set()
        # key -> the owner of that window at the keydown (_window_owner)
        self._focused_passthrough_owner: dict[str, object] = {}
        self._focused_passthrough_focus: dict[str, object] = {}
        self._key_grabber = None
        # Fired (if set) right after _key_grabber is created and BEFORE the seed
        # focus call, so main can wire hotkey interop before route_all can arm.
        self.grabber_created_callback = None
        # True only while movement grabs are actually INSTALLED for a focused
        # TTR preset window. Set by _on_active_window_changed_for_grabber. Gates
        # the focused-window synth in _send_logical_action_km so we never
        # synthesize to a focused window whose physical key isn't suppressed.
        self._ttr_grabs_active = False
        # Whether the CURRENT focus should be under TTR strict suppression.
        # Set by the focus handler; read by the grabber's on_grabs_changed
        # callback (which owns _ttr_grabs_active) so the gate reflects real grab
        # state rather than enqueue-time intent.
        self._intended_ttr_strict = False
        # Transient flag: True only during an explicit synchronous drain that
        # fires while strict is being torn down (toggle-off or capture-open).
        # Allows the focused-window keyup to pass through _send_logical_action_km
        # even though _strict_ttr_active() is already False at that point, so
        # the focused toon's synthesized keydown is properly balanced.
        self._strict_drain_active: bool = False

        # Track the most recent foreground game so keys pressed while TTMT
        # itself has focus still resolve through a meaningful default set.
        self._last_known_foreground_game: str | None = None

        # Chord-capture holiday: when a Settings capture button starts
        # recording, drain every held key immediately. A movement key
        # physically held across the mode flip would otherwise strand its
        # synthetic keydown in a game client (the capture gates block the
        # keyup's normal delivery path) - the V2 stuck-key class.
        from utils import chord_capture_state as _ccs
        self._chord_capture_state = _ccs
        _ccs.register(self._on_chord_capture_edge)

        # Games that run above us (Windows): read off the hot path from each
        # window's process, never from a send.
        self._uipi_refresh_timer = None  # periodic off-hot-path capability refresh
        self._uipi_refresh_wired = False  # window_ids_updated connected once
        self._elevated: list[dict] = []              # listed windows reading above us
        self._elevated_lock = threading.RLock()
        self._elevated_said: set[tuple[str, object]] = set()   # (window id, pid) logged

    @property
    def keys_held(self) -> set[str]:
        return set(self.holds.keys_by_kind(HoldKind.MOVEMENT))

    @property
    def modifiers_held(self) -> set[str]:
        return set(self.holds.keys_by_kind(HoldKind.MODIFIER))

    @property
    def action_held(self) -> set[str]:
        return set(self.holds.keys_by_kind(HoldKind.ACTION))

    # ── chat-state compat aliases ────────────────────────────────────────
    # Every enforcement seam (routing early-return, consume predicate, focus
    # handler, UIPI disarm) and ~24 test seed sites read/write these names.
    # Legacy mode: plain backing fields, bit-identical behavior. FSM mode:
    # reads reflect FSM state (CAPTURE / CAPTURE_SOFT); writes FORCE the FSM
    # without running capture side effects — _set_chat_active and the FSM
    # transition applier own drains/grab resync.

    @property
    def global_chat_active(self) -> bool:
        if self._fsm_enabled:
            return self._chat_fsm.state is ChatState.CAPTURE
        return self._legacy_global_chat_active

    @global_chat_active.setter
    def global_chat_active(self, value) -> None:
        self._legacy_global_chat_active = bool(value)
        if self._fsm_enabled:
            with self._gate_lock:
                if value:
                    self._chat_fsm.force_capture(time.monotonic())
                    self._ledger_seed_gate(soft=False)
                elif self._chat_fsm.state is ChatState.CAPTURE:
                    self._chat_fsm.force_route(time.monotonic())
                    self._ledger_unseed_gate()

    @property
    def _phantom_active(self) -> bool:
        if self._fsm_enabled:
            return self._chat_fsm.state is ChatState.CAPTURE_SOFT
        return self._legacy_phantom_active

    @_phantom_active.setter
    def _phantom_active(self, value) -> None:
        self._legacy_phantom_active = bool(value)
        if self._fsm_enabled:
            with self._gate_lock:
                if value:
                    self._chat_fsm.force_capture_soft(time.monotonic())
                    self._ledger_seed_gate(soft=True)
                elif self._chat_fsm.state is ChatState.CAPTURE_SOFT:
                    self._chat_fsm.force_route(time.monotonic())
                    self._ledger_unseed_gate()

    def _ledger_seed_gate(self, soft: bool) -> None:
        """A capture forced through the properties above belongs to the
        focused window, as one the keyboard opened would."""
        try:
            active = self.window_manager.get_active_window()
        except Exception:  # noqa: BLE001
            active = None
        self._gate_window = str(active) if active else OWN_WINDOW
        if self._listed(self._gate_window):
            self._ledger.open(self._gate_window, SOFT if soft else KEYBOARD,
                              time.monotonic(), soft=soft,
                              owner=self._window_owner(self._gate_window))

    def _ledger_unseed_gate(self) -> None:
        if self._gate_window is not None:
            self._ledger.close(self._gate_window)
        self._gate_window = None

    def start(self):
        if self.running and self.thread is not None and self.thread.is_alive():
            return
        self._stop_event.clear()
        self.running = True
        self._router_failure = None
        self._loop_turned_at = time.monotonic()
        self._router_gen += 1
        before = [t for t in self._router_threads if t.is_alive()]
        self.thread = threading.Thread(target=self._run_after,
                                       args=(before, self._router_gen), daemon=False)
        self._router_threads = before + [self.thread]
        self.thread.start()
        self._start_key_grabber()
        self._start_uipi_refresh()
        self._start_watchdog()

    # ── Fail open ───────────────────────────────────────────────────────────
    # The keyboard hook (Windows, macOS) and the X11 grab withhold the routed
    # keys from the focused game and leave their delivery to the run loop.
    # With the loop gone nothing delivers them: the player's keys reach no
    # game at all, the focused one included (case N, W1). So a router that
    # is down withholds nothing. Every withhold decision reads _router_down()
    # (the hook's per key, the grabs' per focus change), and the watch below
    # reports the router down when its thread has died or has stopped
    # finishing passes: the grabs are let go, and the session stops the
    # broadcast, which drains the held keys and shows the strips stopped.
    # Keys then reach only the focused game, natively, and the player can
    # keep playing; starting the toons again starts a new router
    # (recover_router).

    def _router_down(self) -> bool:
        """Nothing routes the keys: the router was reported down, or its
        thread has ended."""
        if self._router_failure is not None:
            return True
        thread = self.thread
        return thread is not None and not thread.is_alive()

    def _start_watchdog(self) -> None:
        if self._watchdog is not None and self._watchdog.is_alive():
            return
        self._watchdog_stop.clear()
        self._watchdog = threading.Thread(
            target=self._watch_router, name="ttmt-router-watch", daemon=True)
        self._watchdog.start()

    def _watch_router(self) -> None:
        """Report the router down when its thread has died, or when it has not
        finished a pass for ROUTER_STALL_S.

        The bound: a live router finishes a pass every few milliseconds (it
        waits at most LOOP_TICK for a key, 10 ms while no game has the focus),
        and the slowest work a pass can do (sends to four games, a window scan
        after a failed send) takes tens of milliseconds. The longest gap
        between two passes measured in the stand-in checks (sampled every
        5 ms) was 40.5 ms on X11 over the default cases and case N, and
        203 ms on Windows over case N, where game windows open and close in
        bursts: 2 s is ten times the worst seen. A key that does nothing for 2 s is already a
        fault the player feels, so waiting longer only leaves them without
        keys longer.

        When this watch was itself held up (the whole process paused: a
        debugger, a suspended machine, one long call holding the interpreter),
        a late pass is no sign of a stuck router, so the wait for one starts
        again from then."""
        last = time.monotonic()
        since = last
        while not self._watchdog_stop.wait(self.ROUTER_WATCH_S):
            now = time.monotonic()
            if now - last > 4 * self.ROUTER_WATCH_S:
                since = now
            last = now
            thread = self.thread
            if not self.running or thread is None:
                continue
            stalled = now - max(self._loop_turned_at, since) > self.ROUTER_STALL_S
            if self._router_failure is not None:
                if not thread.is_alive() or stalled:
                    self._discard_queued_keys()
                continue
            if not thread.is_alive():
                self._router_failed("the key router has stopped")
            elif stalled:
                self._router_failed("the key router has not finished a pass for "
                                    f"{now - self._loop_turned_at:.1f} s")
            else:
                # The router decides with the focus the window manager's
                # thread reads: if that is dead or silent, the router is as
                # good as down (a game would keep the keys typed anywhere).
                problem = self._focus_watch_problem(now, since)
                if problem is not None:
                    self._router_failed(problem)

    def _focus_watch_problem(self, now: float, since: float = 0.0) -> str | None:
        """The window manager's word on its focus thread (WindowManager.
        focus_watch_problem): a reason it is dead or silent, or None."""
        check = getattr(self.window_manager, "focus_watch_problem", None)
        if not callable(check):
            return None
        try:
            problem = check(now, since)
        except Exception:  # noqa: BLE001
            return None
        return problem if isinstance(problem, str) else None

    def _pass_finished(self, now: float | None = None) -> None:
        """A pass of the run loop has finished: mark it for the watch, and
        say in the log when it took longer than ROUTER_SLOW_S.

        A pass is what the watch measures against ROUTER_STALL_S: the time
        from the pass before. The 2 s bound was measured on stand-ins only;
        "[Input] a pass of the key router took N ms", at most one line per
        ROUTER_SLOW_EVERY_S with the longest since the last line, shows how
        near a real machine with its games comes to it before anybody is
        stopped by it. Nothing else changes."""
        if now is None:
            now = time.monotonic()
        took = now - self._loop_turned_at
        self._loop_turned_at = now
        if took > self.ROUTER_SLOW_S and took > self._slow_pass_s:
            self._slow_pass_s = took
        if not self._slow_pass_s:
            return
        if (self._slow_pass_said_at is not None
                and now - self._slow_pass_said_at < self.ROUTER_SLOW_EVERY_S):
            return
        line = f"[Input] a pass of the key router took {self._slow_pass_s * 1000:.0f} ms"
        self._slow_pass_s = 0.0
        self._slow_pass_said_at = now
        print(line, flush=True)
        self.input_log.emit(line)

    def _router_failed(self, reason: str) -> None:
        """The router is down: say so, let the grabs go (nothing is withheld
        from here on, _router_down) and tell the session, which stops the
        broadcast."""
        if self._router_failure is not None:
            return
        self._router_failure = reason
        line = (f"[Input] {reason}: no key is withheld from the games any more, "
                "each game gets its own keys")
        print(line, flush=True)
        self.input_log.emit(line)
        try:
            self._redecide("the key router is down")
        except Exception as e:  # noqa: BLE001
            print(f"[InputService] letting the key grabs go failed: {e}")
        self._discard_queued_keys()
        self.router_failed.emit(reason)

    def _discard_queued_keys(self) -> None:
        """While the router is down nothing reads the key queue: empty it, or
        the hook would wait on a full queue for every key."""
        try:
            event_queue = self.get_event_queue()
        except Exception:  # noqa: BLE001
            return
        key_events.discard(event_queue)

    def recover_router(self) -> bool:
        """Before the broadcast starts again after the router was reported
        down: a router thread that has ended is started again, one that
        finishes passes again is taken back. False: it is still stuck, and
        stays down."""
        thread = self.thread
        ended = bool(self.running and thread is not None and not thread.is_alive())
        if self._router_failure is None and not ended:
            return True                 # (ended: before the watch's next look)
        focus = self._focus_watch_problem(time.monotonic())
        if focus == "the focus watch has stopped":
            self.window_manager.start()
            line = "[Input] the focus watch was started again"
            print(line, flush=True)
            self.input_log.emit(line)
        elif focus is not None:
            return False                # the focus is still not read
        if thread is not None and thread.is_alive():
            if time.monotonic() - self._loop_turned_at > self.ROUTER_STALL_S:
                return False
            self._router_failure = None
            line = "[Input] the key router finishes its passes again"
        else:
            self.start()
            line = "[Input] the key router was started again"
        print(line, flush=True)
        self.input_log.emit(line)
        self._redecide("the key router is back")
        return True

    def _note_router_error(self, exc: BaseException) -> None:
        """An error the run loop (or a send) caught: its traceback the first
        time it comes from a place, a count after that, so a fault that fires
        on every key does not write a traceback per key."""
        import traceback
        frames = traceback.extract_tb(exc.__traceback__)
        last = frames[-1] if frames else None
        place = (type(exc).__name__, last.filename if last else "?",
                 last.lineno if last else 0)
        seen = self._router_errors.get(place, 0)
        self._router_errors[place] = seen + 1
        if seen:
            return
        where = f"{os.path.basename(place[1])}:{place[2]}"
        # Exception messages and source lines can contain the input itself.
        text = "".join(f"  {os.path.basename(f.filename)}:{f.lineno} in {f.name}\n"
                       for f in frames)
        print(f"[Input] caught {type(exc).__name__} at {where} "
              f"(reported once per place):\n{text}", end="", flush=True)
        self.input_log.emit(f"[Input] caught {type(exc).__name__} at {where}; "
                            "the keys go on")

    def _release_after_error(self) -> None:
        """After a pass that failed: every key the router holds down gets its
        key-up, as far as each can be sent, and the loop goes on."""
        try:
            enabled = self.get_enabled_toons()
            assignments = self._get_assignments(enabled)
        except Exception as e:  # noqa: BLE001
            self._note_router_error(e)
            enabled, assignments = [], []
        self._strict_drain_active = True
        try:
            self._drain_held(enabled, assignments, best_effort=True)
            try:
                self._drain_focused_passthrough()
            except Exception as e:  # noqa: BLE001
                self._note_router_error(e)
        finally:
            self._strict_drain_active = False

    def _start_key_grabber(self) -> None:
        """Install the platform-appropriate movement key grabber in
        focus-aware mode.

        Linux gate: only when an X11 display is available. The grabber now
        arms for CC OR TTR windows, controlled per-focus by
        _on_active_window_changed_for_grabber; the actual passive XGrabKeys are
        installed/uninstalled there. Without a display, strict separation
        degrades to a no-op.

        Windows gate: only the platform check. The Win32 grabber is purely
        a state machine queried by HotkeyManager's pynput hook; there is
        nothing to install at the OS level.

        Common lifecycle: prepare() at startup, install_grabs only while a
        CC or TTR window has focus, uninstall on focus-change away. The
        canonical set is the focused toon's assigned set.
        """
        if self._key_grabber is not None:
            return  # already initialized; stop()/start() cycle preserves the grabber

        import sys as _sys

        if _sys.platform == "win32":
            from utils.win32_movement_grabber import Win32MovementKeyGrabber
            grabber = Win32MovementKeyGrabber()
            ok = grabber.prepare(
                should_consume=self._should_consume_grabbed_key,
                on_grabs_changed=self._on_grabs_changed,
            )
            if not ok:
                return
            self._key_grabber = grabber
        elif _sys.platform == "darwin":
            from utils.macos_movement_grabber import MacOSMovementKeyGrabber
            grabber = MacOSMovementKeyGrabber()
            ok = grabber.prepare(
                should_consume=self._should_consume_grabbed_key,
                on_grabs_changed=self._on_grabs_changed,
            )
            if not ok:
                return
            self._key_grabber = grabber
        else:
            try:
                from utils.x11_movement_grabber import MovementKeyGrabber, xlib_available
            except ImportError as e:
                print(f"[InputService] key grabber unavailable: {e}")
                return
            if not xlib_available():
                return  # no X11 display: strict separation degrades to no-op
            grabber = MovementKeyGrabber()
            ok = grabber.prepare(
                # XRecord sees passive grabs too. HotkeyManager already
                # queues each press with grabber_withholds_now's decision.
                on_key=None,
                on_heartbeat=self._on_x11_heartbeat,
                should_consume=self._should_consume_grabbed_key,
                on_passthrough=self._on_passthrough_key,
                on_grabs_changed=self._on_grabs_changed,
            )
            if not ok:
                return
            self._key_grabber = grabber

            # Only X11 relies on the grabber for the hook's press mark
            # and the XGrabKeyboard takeover. Report missing bridges once
            # here, never on the per-key path.
            for name, effect in (
                ("takes_the_keyboard", "held native keys are not taken over on an X11 grab"),
                ("take_recovery_epoch", "held sends are not restored after an X11 heartbeat loss"),
                ("withholds_now", "X11 presses read native, so the focused game misses grabbed keys"),
            ):
                if not callable(getattr(grabber, name, None)):
                    print(f"[Input] no bridge {name}: {effect}", flush=True)

        cb = getattr(self, "grabber_created_callback", None)
        if cb is not None:
            try:
                cb()          # main wires hotkey interop before the seed can arm route_all
            except Exception:
                pass

        # Subscribe to focus changes; seed with current focus. (Both
        # platforms share this wiring because both grabbers honor
        # install_grabs/uninstall_grabs.)
        try:
            self.window_manager.active_window_changed.connect(
                self._on_active_window_changed_for_grabber
            )
        except Exception as e:  # noqa: BLE001
            print(f"[InputService] active_window_changed connect failed: {e}")
        # ... and to the window list, which the decision reads as well.
        try:
            self.window_manager.window_ids_updated.connect(
                self._on_window_ids_changed_for_grabber
            )
        except Exception as e:  # noqa: BLE001
            print(f"[InputService] window_ids_updated connect failed: {e}")
        # ... and to the keymaps: the keys withheld from the focused window are
        # every key bound in its game's sets, and the focused toon's keyset
        # decides whether any are withheld at all.
        if self.keymap_manager is not None:
            try:
                self._keymaps_changed.connect(self._on_keymaps_changed_for_grabber)
                self.keymap_manager.on_change(self._keymaps_changed.emit)
            except Exception as e:  # noqa: BLE001
                print(f"[InputService] keymap on_change connect failed: {e}")
        try:
            seed = self.window_manager.get_active_window()
        except Exception:
            seed = None
        self._on_active_window_changed_for_grabber(seed or "")
        if self.settings_manager is not None:
            try:
                self.settings_manager.on_change(self._on_strict_ttr_setting_changed)
            except Exception as e:  # noqa: BLE001
                print(f"[InputService] settings on_change connect failed: {e}")

    def _on_x11_heartbeat(self, epoch: float) -> None:
        """Re-evaluate unchanged focus too, but only after a new poll.
        A queued pre-pause focus signal cannot authorize the next epoch."""
        grabber = self._key_grabber
        if grabber is None or grabber.authorized_epoch == epoch:
            return
        if not self.window_manager.focus_read_since(epoch):
            return
        decision = self._routing_decision(self.window_manager.get_active_window() or "")
        grabber.authorized_epoch = epoch
        self._apply_routing(decision, "after GUI heartbeat")

    def _canonical_set_for_toon_index(self, toon_index: int) -> str | None:
        """Return 'wasd' or 'arrows' for the keyset assigned to the toon at
        toon_index, for whichever game that toon's window belongs to. Returns
        None for any non-preset set (which causes the grabber to uninstall and
        the window to fall back to today's behavior).

        Staleness note: changes to the focused toon's assignment are picked up
        on the NEXT focus-change event, not live.
        """
        if self.keymap_manager is None:
            return None
        try:
            window_ids = self.window_manager.get_window_ids()
        except Exception:
            return None
        if toon_index < 0 or toon_index >= len(window_ids):
            return None
        try:
            from utils.game_registry import GameRegistry
            game = GameRegistry.instance().get_game_for_window(
                str(window_ids[toon_index])
            )
        except Exception:
            game = None
        if game is None:
            return None
        try:
            assignments = self._get_assignments(self.get_enabled_toons())
        except Exception:
            return None
        if toon_index >= len(assignments):
            return None
        set_idx = assignments[toon_index]
        try:
            forward = self.keymap_manager.get_key_for_action(game, set_idx, "forward")
        except Exception:
            return None
        if forward == "w":
            return "wasd"
        if forward == "Up":
            return "arrows"
        return None

    def _on_active_window_changed_for_grabber(self, window_id: str) -> None:
        """Slot for WindowManager.active_window_changed. Installs grabs for the
        focused CC or TTR toon's keyset, or uninstalls them. Records
        self._intended_ttr_strict (whether the focused window SHOULD be under TTR
        strict suppression); the grabber's on_grabs_changed callback then sets
        self._ttr_grabs_active once grabs ACTUALLY change, so the router never
        synthesizes to a focused TTR window whose keys aren't yet suppressed.

        The routing itself is _routing_decision's; what is done here and not on
        a window-list change belongs to a focus change only.
        """
        self._modifier_focus(window_id)
        # A focus move while keys are held: the run loop presses again, in
        # the window that lost the focus, what that toon should keep doing.
        prev, self._focus_prev = self._focus_prev, (str(window_id) if window_id else None)
        if prev and prev != self._focus_prev:
            self._focus_moves.put((prev, self._focus_prev))
        # FSM hook, BEFORE the chat/phantom grabs-off branch below: the gate
        # follows the focus to the new window's own line (the ledger). A line
        # open in the window the focus left stays open there, and nothing is
        # sent to it; a line open in the new one puts the gate in capture, so
        # this handler keeps the grabs off for it.
        self._fsm_handle_focus_change(window_id)
        # Record intent before any grabber call so the (possibly synchronous in
        # tests, async in production) completion callback observes the right
        # value. Default: not a TTR strict focus.
        self._intended_ttr_strict = False
        # Any focus change releases held focused-passthrough keys to the window
        # they were sent to, so a modifier/char is never left down on the old
        # focused toon when focus moves.
        self._drain_focused_passthrough()
        self._apply_routing(self._routing_decision(window_id), "focused")

    def _on_keymaps_changed_for_grabber(self) -> None:
        """A keyset was edited, added, removed, hidden or moved (the game's
        own controls imported at start-up land here too). The router
        classifies every key by the keymaps as they are now, so the keys
        withheld from the focused window must follow at once: a key no set
        binds any more would stay withheld while the router already treats
        it as unbound (sent to the other windows only, so the focused toon
        never gets it), and a newly bound key would be routed to every toon
        and reach the focused window natively as well."""
        self._redecide("keysets changed")

    def _redecide(self, cause: str) -> None:
        """Decide the focused window's routing again from its inputs as they
        are now; applied only when the answer changed.

        _routing_decision is the one function of those inputs, and every
        change of one comes back to it:
          the focused window        a focus change (with side effects of its
                                    own: _on_active_window_changed_for_grabber)
          the listed game windows   window_ids_updated
          the keymaps               keymap_manager.on_change
          each toon's keyset and    the session calls recheck_focused when
          passthru                  either changes
          strict separation, the    release held keys, then re-seed
          suspension
          an open chat              its capture resync re-seeds
        A new input of the decision needs its change wired here as well."""
        if self._key_grabber is None:
            return
        try:
            window_id = self.window_manager.get_active_window() or ""
        except Exception:
            return
        decision = self._routing_decision(window_id)
        if self._routing is not None and decision.same_as(self._routing):
            return
        self._apply_routing(decision, cause)

    def _on_window_ids_changed_for_grabber(self, _ids=None) -> None:
        """Slot for WindowManager.window_ids_updated.

        Routing depends on the listed game windows as well as on the focus,
        and the window manager announces a new focus before its next scan
        lists a new window: a game that had the keyboard before it was listed
        was judged "not a game" and nothing looked again until the focus
        moved. So the same decision is made again whenever the list changes,
        and applied only when its answer changed (no grab churn, and none of
        a focus change's side effects: the focus did not move).

        A chat line dies with its window: its entry goes, and the lines the
        app mirrored from it are closed (nothing else would close them). The
        list is the one the signal carried: the scan runs on its own thread,
        and a window id another process took is announced gone, then added
        (two signals), so by the time this queued slot runs the id can be
        back in the window manager's list."""
        self._ledger_retain(_ids)
        self._modifier_focus(self.window_manager.get_active_window())
        self._redecide("listed while focused")

    def _routing_decision(self, window_id: str) -> "_Routing":
        """The one place that decides the key grabs for the focused window.
        Nothing here changes state except the UIPI capability refresh, which
        the delivery-safe gate below reads."""
        if self._key_grabber is None:
            return _Routing(None, False, None, window_id, "there is no key grabber")
        if self._router_down():
            # Fail open: a grabbed key is delivered only by the router.
            return _Routing(("uninstall",), False, None, window_id,
                            "the key router is down")
        if not window_id:
            return _Routing(("uninstall",), False, None, window_id,
                            "no window has the focus")
        if self._routing_suspended:
            # No grabs while suspended: a grabbed key is only ever re-delivered
            # to an ENABLED toon, so grabbing now would swallow the focused
            # window's keys outright.
            return _Routing(("uninstall",), False, None, window_id, "the broadcast is stopped")
        try:
            from utils.game_registry import GameRegistry
            game = GameRegistry.instance().get_game_for_window(str(window_id))
        except Exception:
            game = None
        # Refresh the UIPI capability of EVERY enabled managed game window off the
        # hot path, so both the focused-window delivery-safe gate AND the
        # background-window modal trigger (which read via peek) see fresh values.
        # Refreshing only the focused window would leave never-focused background
        # targets stuck at UNKNOWN, so the blocked-movement modal would never fire
        # for an elevated background game (the feature's primary case).
        self._refresh_uipi_capabilities()
        # TTR strict separation is supported on Linux/X11, Windows, and macOS;
        # other platforms keep pre-feature behavior (_ttr_strict_supported).
        if game == "ttr":
            if not self._strict_ttr_enabled():
                return _Routing(("uninstall",), False, None, window_id,
                                "strict separation is off in Settings")
            if not self._ttr_strict_supported():
                return _Routing(("uninstall",), False, None, window_id,
                                "strict separation is not supported here")
            if not self._focused_strict_delivery_safe():
                return _Routing(("uninstall",), False, None, window_id,
                                "keys cannot be sent to this game window")
        if game not in ("cc", "ttr"):
            return _Routing(("uninstall",), False, None, window_id,
                            "the focused window is not a game")
        try:
            window_ids = self.window_manager.get_window_ids()
            toon_index = next(
                (i for i, w in enumerate(window_ids) if str(w) == str(window_id)),
                -1,
            )
        except Exception:
            toon_index = -1
        if toon_index < 0:
            return _Routing(("uninstall",), False, None, window_id,
                            "the focused game window is not listed")
        if self._passthru_for(toon_index):
            # No keyset: the toon moves on its own keys, natively, and the
            # router still sends the other toons theirs from here.
            return _Routing(("uninstall",), False, None, window_id,
                            "this toon is on passthru (no keyset)")
        canonical = self._canonical_set_for_toon_index(toon_index)
        if canonical is None:
            return _Routing(("uninstall",), False, None, window_id,
                            "this toon's keyset is neither WASD nor the arrows")
        passthrough = tuple(_passthrough_keysyms_for_canonical(canonical))
        if game == "ttr":
            # Linux (X11 passive grab), Windows (Win32 LL hook), and macOS
            # (darwin_intercept filter), gated above: route both keysets,
            # suppress native delivery.
            if self.global_chat_active or self._phantom_active:
                # Input capture (chat/whisper) is active: keep grabs OFF so
                # keystrokes land natively in the focused TTR window. Intent
                # stays True so the capture-close resync reinstalls route_all.
                return _Routing(("uninstall",), True, game, window_id, "chat is open")
            # Every key bound in ANY of the foreground game's sets must be
            # suppressed, not just the 8 preset movement keys: an unsuppressed
            # bound key reaches the focused client natively (raw Alt_R read as
            # the side-agnostic 'alt' book binding) AND the router refuses to
            # synthesize its action to the focused toon (double-delivery
            # guard), so rebound non-movement keys were dead for the focused
            # toon on Windows. Same union the router uses for is_movement, so
            # suppression and re-synthesis stay in lockstep. The X11 grabber
            # ignores route_keys (its whole-keyboard grab already covers all).
            route_keys = None
            if self.keymap_manager is not None:
                try:
                    route_keys = self.keymap_manager.get_keys_for_game(
                        game, self._sets_in_use(game))
                except Exception:
                    route_keys = None
            return _Routing(("install", canonical, passthrough, True, route_keys),
                            True, game, window_id, "")
        # CC: legacy path. Omit route_all so CC keeps opposite-keyset-only
        # suppression on both platforms; both grabbers default route_all=False.
        # CC has its own always-on routing and must not flip the TTR gate.
        return _Routing(("install", canonical, passthrough, False, None),
                        False, game, window_id, "")

    def _apply_routing(self, decision: "_Routing", cause: str) -> None:
        """Carry out a routing decision and say so when routing turns on or off."""
        # Intent BEFORE install so on_grabs_changed credits this as a TTR
        # strict focus.
        self._intended_ttr_strict = decision.intent
        grabber = self._key_grabber
        command = decision.command
        if input_trace.ENABLED:
            _itrace("focus", f"win={decision.window_id or '<empty>'} cause={cause} "
                             f"game={decision.game} command={command and command[:2]} "
                             f"intent={decision.intent} reason={decision.reason!r}")
        if grabber is not None and command is not None:
            if command[0] == "install":
                _, canonical, passthrough, route_all, route_keys = command
                if route_all:
                    grabber.install_grabs(
                        canonical_set=canonical, passthrough_keysyms=list(passthrough),
                        route_all=True, route_keys=route_keys)
                else:
                    grabber.install_grabs(
                        canonical_set=canonical, passthrough_keysyms=list(passthrough))
            else:
                grabber.uninstall_grabs()
        self._routing = decision
        routed = decision.game
        if routed != self._routing_said:     # turned on, off, or to the other game
            if routed:
                line = (f"[Input] strict routing on: {routed.upper()} window "
                        f"{decision.window_id} {cause}")
            else:
                line = f"[Input] strict routing off: {decision.reason}"
            self._routing_said = routed
            print(line, flush=True)
            self.input_log.emit(line)

    def _on_grabs_changed(self, canonical) -> None:
        """Called by the grabber AFTER grabs actually change (worker thread on
        Linux). Sets _ttr_grabs_active to reflect REAL suppression state, not the
        enqueue-time intent: True only when the latest focus intends TTR strict
        AND a grab is now installed (canonical is not None) AND the platform
        supports it. This closes the enqueue-vs-install timing gap."""
        self._ttr_grabs_active = bool(
            self._intended_ttr_strict
            and canonical is not None
            and self._ttr_strict_supported()
        )
        if input_trace.ENABLED:
            _itrace("grabs_changed", f"canonical={canonical} intent={self._intended_ttr_strict} "
                                     f"-> ttr_grabs_active={self._ttr_grabs_active}")
        if self._ttr_grabs_active:
            takes = getattr(self._key_grabber, "takes_the_keyboard", None)
            try:
                took = bool(takes()) if takes is not None else False
            except Exception:  # noqa: BLE001
                took = False
            if took:
                take = getattr(self._key_grabber, "take_recovery_epoch", None)
                self._grab_takeovers.put(take() if callable(take) else None)

    def _on_strict_ttr_setting_changed(self, key: str = "", value=None) -> None:
        """React to the strict_ttr_separation toggle changing at runtime.
        Release any held keys (so a toon isn't left walking when grabs are torn
        down), then re-seed the grabber for the current focus. settings_manager
        broadcasts (key, value) for every change, so ignore unrelated keys."""
        if key and key != STRICT_TTR_SEPARATION:
            return
        try:
            self._strict_drain_active = True
            self.release_all_keys()
        except Exception as e:  # noqa: BLE001
            print(f"[InputService] release_all_keys on toggle failed: {type(e).__name__}")
        finally:
            self._strict_drain_active = False
        try:
            seed = self.window_manager.get_active_window()
        except Exception:
            seed = None
        try:
            self._on_active_window_changed_for_grabber(seed or "")
        except Exception as e:  # noqa: BLE001
            # This runs inside settings_manager's change-callback loop; never let
            # a reseed failure propagate and break other listeners.
            print(f"[InputService] grabber reseed on toggle failed: {e}")

    def recheck_focused(self) -> None:
        """Decide the focused window's grabs again (a toon went on or off
        passthru, or onto another keyset): applied only when the answer
        changed, with none of a focus change's side effects, as on a
        window-list change."""
        try:
            self._redecide("toon changed")
        except Exception as e:  # noqa: BLE001
            print(f"[InputService] routing recheck failed: {e}")

    def reroute_after(self, change) -> None:
        """A toon's routing is about to change (it goes on or off passthru):
        release every held key while the toons still read as before (a hold
        is released by re-translating it for the toons that were enabled,
        so one held for a toon going on passthru is released for it too),
        then run `change` and decide the focused window's grabs again. The
        same release-then-reseed order as the strict-separation toggle."""
        try:
            self._strict_drain_active = True
            self.release_all_keys()
        except Exception as e:  # noqa: BLE001
            print(f"[InputService] release_all_keys before a reroute failed: {type(e).__name__}")
        finally:
            self._strict_drain_active = False
        change()
        self.recheck_focused()

    def set_routing_suspended(self, suspended: bool) -> None:
        """Suspend or resume key routing without stopping the service.

        Suspending releases every held key and removes the key grabs, and no
        grab is installed again until routing resumes: the focused game window
        gets its keys natively, exactly as if this app were not there.
        Resuming re-seeds the grabs for whichever window has focus. Same
        release-then-reseed sequence as the strict-separation toggle.
        """
        suspended = bool(suspended)
        if suspended == self._routing_suspended:
            return
        # Flag first: releasing the keys ends any chat capture, which re-seeds
        # the grabs, and that re-seed must already see the new state.
        self._routing_suspended = suspended
        if suspended:
            # Every key routing pressed gets its keyup now. Call this BEFORE
            # the toons stop reading as enabled: a hold without a delivery
            # record is released by re-translating for the enabled toons.
            try:
                self._strict_drain_active = True
                self.release_all_keys()
            except Exception as e:  # noqa: BLE001
                print(f"[InputService] release_all_keys on suspend failed: {type(e).__name__}")
            finally:
                self._strict_drain_active = False
        try:
            seed = self.window_manager.get_active_window()
        except Exception:
            seed = None
        try:
            self._on_active_window_changed_for_grabber(seed or "")
        except Exception as e:  # noqa: BLE001
            print(f"[InputService] grabber reseed on suspend change failed: {e}")

    def _on_passthrough_key(self, action: str, keysym: str) -> None:
        """Hand a non-grabbed key that arrived during an active grab back to the
        focused game window (X redirects all keyboard events to the grabbing
        client during an active grab). CC routes via the wine bridge and TTR via
        native X11 -- both handled by _send_via_backend.
        """
        try:
            active = self.window_manager.get_active_window()
        except Exception:
            return
        if not active:
            return
        try:
            from utils.game_registry import GameRegistry
            game = GameRegistry.instance().get_game_for_window(str(active))
        except Exception:
            return
        if game not in ("cc", "ttr"):
            return
        if game == "ttr" and not (self._strict_ttr_enabled() and self._ttr_strict_supported()):
            if input_trace.ENABLED:
                _itrace("passthru", f"action={action} active={active} "
                                    f"game={game} -> SKIP (ttr strict off/unsupported)")
            return
        if input_trace.ENABLED:
            _itrace("passthru", f"action={action} active={active} "
                                f"game={game} -> send")
        try:
            self._send_via_backend(action, str(active), keysym)
        except Exception as e:  # noqa: BLE001
            print(f"[InputService] passthrough send failed: {type(e).__name__}")

    def _press_withheld(self, key) -> bool:
        """The hook's decision for the press of ``key`` now down: True when
        the window in front did not get it natively (services/key_events).
        No press known: False (nothing to deliver)."""
        return bool(self._press_marks.get(key, False))

    def _focused_ttr_window_for(self, key) -> str | None:
        """The focused window, when it is a TTR window and the hook WITHHELD
        the press of ``key`` from it: the router is then its only delivery
        there. None for a press the window got natively (sending it again
        would double it). Exception-safe: any failure is None."""
        if not self._press_withheld(key):
            return None
        try:
            active = self.window_manager.get_active_window()
            if not active:
                return None
            from utils.game_registry import GameRegistry
            if GameRegistry.instance().get_game_for_window(str(active)) != "ttr":
                return None
            return str(active)
        except Exception:
            return None

    def _modifier_focus(self, window_id):
        # A release can be lost away from games or while suspended,
        # including when a router failure discards queued key-ups.
        # set_routing_suspended re-seeds this slot on both transitions.
        if self._routing_suspended or not self._listed(window_id):
            self._modifier_boundary = (True, None)
            self._mods_down = set()
            self._prior_focus_presses.update(self._press_marks)
        elif self._modifier_boundary[0]:
            boundary = key_events.ModifierBoundary()
            self._modifier_boundary = (False, boundary)
            q = self.get_event_queue()
            if q is not None:
                boundary.enqueue(q)
            else:
                boundary.reached = True

    def _in_current_focus(self) -> bool:
        away, boundary = self._modifier_boundary
        return not away and (boundary is None or boundary.reached)

    def _typed_modifiers(self) -> list:
        """The modifier keys down now, as the hook's events say: what a key
        sent as typed carries (a capital stays a capital)."""
        return sorted(self._mods_down)

    def _send_typed(self, action, win, keysym) -> None:
        mods = self._typed_modifiers()
        if mods:
            self._send_via_backend(action, win, keysym, mods)
        else:
            self._send_via_backend(action, win, keysym)

    def _deliver_as_typed(self, key) -> None:
        """FOCUSED_DELIVERY's AS_TYPED: a withheld press to the focused game
        as the player typed it. BackSpace as a tap (its repeats are taps
        too); any other key down now, its key-up paired at the release."""
        if key == "BackSpace":
            self._send_backspace_to_focused()
        else:
            self._send_passthrough_to_focused(key)

    def _delivery_stamp(self):
        """Take BEFORE selecting a window or asking the ledger. Checking
        again at commit needs neither the window manager nor the ledger
        lock. WindowManager changes the token before publishing a new id.
        Static window lists in standalone callers have no poll token."""
        return (getattr(self.window_manager, "focus_token", None),
                self._ledger.revision if self._ledger is not None else None)

    def _send_passthrough_to_focused(self, key: str) -> None:
        """Deliver a key to the focused TTR window as typed, recording it for
        a paired release. Only for a press the hook withheld from it
        (_focused_ttr_window_for); its modifiers down at that moment ride
        with it (X11: the event's state; macOS: its flags; Windows: the game
        reads its own key state, so a Shift it did not get natively is not
        carried)."""
        checked_at = self._drain_count
        stamp = self._delivery_stamp()
        active = self._focused_ttr_window_for(key)
        if active is None:
            return
        # Defensive: a duplicate keydown without an intervening release would
        # orphan the prior record (and could leave that key down on the old
        # target). Release any stale entry first so every keydown is paired.
        if key in self._focused_passthrough_sent:
            self._release_focused_passthrough(key)
        keysym = self._resolve_keysym(key) or key
        owner = self._window_owner(active)
        if input_trace.ENABLED:
            _itrace("focus_passthru",
                    f"keydown target={active}")
        try:
            self._commit_typed_down(key, (active, keysym), stamp, checked_at, owner)
        except Exception as e:  # noqa: BLE001
            print(f"[InputService] focused passthrough keydown failed: {type(e).__name__}")

    def _commit_typed_down(self, key, target, stamp, checked_at=None, owner=None):
        """Never redirect a typed press to a new focus. A dropped repeat
        leaves the original release owed to the original window."""
        win, keysym = target
        repeat = checked_at is None
        for _ in range(3):
            if self._line_blocks("keydown", win) or str(self.window_manager.get_active_window()) != win:
                return
            with hold_delivery(self._hold_lock, {}, gate=self._gate_lock):
                if self._routing_suspended or self._router_down():
                    return
                if repeat:
                    if (self._focused_passthrough_sent.get(key) is not target
                            or self._focused_passthrough_focus.get(key) is not stamp[0]):
                        return
                elif self._drain_count != checked_at:
                    return
                current = self._delivery_stamp()
                if current[0] is not stamp[0]:
                    return
                if current != stamp:
                    # The ledger covers all games. Recheck this one outside
                    # both locks, keeping the original focus and drain.
                    stamp = current
                    continue
                self._send_typed("keydown", win, keysym)
                if not repeat:
                    self._focused_passthrough_sent[key] = target
                    self._focused_passthrough_owner[key] = owner
                    self._focused_passthrough_focus[key] = stamp[0]
                return
        if input_trace.ENABLED:
            _itrace("send", "delivery skipped: chat lines changed three times")

    def _release_focused_passthrough(self, key: str) -> None:
        """Release a previously-delivered focused passthrough key to the SAME
        (window, keysym) its keydown was sent to, regardless of current
        strict/active state. No-op if the key was not recorded as sent."""
        with self._hold_lock:
            target = self._focused_passthrough_sent.pop(key, None)
            owner = self._focused_passthrough_owner.pop(key, 0)
            self._focused_passthrough_focus.pop(key, None)
        if target is None:
            return
        win, keysym = target
        if self._owner_changed(win, owner):
            self._say_not_released(key, win)
            return
        if input_trace.ENABLED:
            _itrace("focus_passthru", f"keyup target={win}")
        try:
            self._send_via_backend("keyup", win, keysym)
        except Exception as e:  # noqa: BLE001
            print(f"[InputService] focused passthrough keyup failed: {type(e).__name__}")

    def _drain_focused_passthrough(self) -> None:
        """Release every recorded focused passthrough key (focus-away /
        toggle-off / shutdown). Independent of HeldKeyRegistry, since
        Return/Escape/printables never enter `holds`."""
        with self._hold_lock:
            self._drain_count += 1
            keys = list(self._focused_passthrough_sent)
        for key in keys:
            self._release_focused_passthrough(key)

    # ------------------------------------------------------------------
    # Games that run above us (Windows)
    # ------------------------------------------------------------------

    def elevated_games(self) -> list:
        """The listed game windows that read above our integrity level now."""
        return [g["window_id"] for g in self.elevated_game_details()]

    def elevated_game_details(self) -> list:
        """The same, as [{"window_id", "pid"}]: what elevated_games_changed
        carries."""
        with self._elevated_lock:
            return [dict(g) for g in self._elevated]

    def _note_elevated(self, blocked: dict, ids: list) -> None:
        """``blocked``: window id -> its process id, for every listed window
        whose process reads above ours. The list is said whenever it changes
        (a new process behind the same window id is a change); the log line
        once per window and process."""
        now = [{"window_id": w, "pid": blocked[w]} for w in ids if w in blocked]
        # Said under the lock (re-entrant: a handler on this thread may read
        # the list back), so the changes arrive in the order they were made
        # when the router thread and the timer both read.
        with self._elevated_lock:
            if now == self._elevated:
                return
            self._elevated = now
            for g in now:
                if (g["window_id"], g["pid"]) not in self._elevated_said:
                    self._elevated_said.add((g["window_id"], g["pid"]))
                    print(f"[Elevation] a game runs as administrator: window {g['window_id']} "
                          f"pid {g['pid']} (no key MultiTool sends it arrives)")
            self.elevated_games_changed.emit([dict(g) for g in now])

    def _send_backspace_to_focused(self) -> None:
        """Deliver a BackSpace key-tap to the focused TTR window, for a
        BackSpace press the hook withheld from it. BackSpace uses a 'key' tap
        (like the bg path) rather than the keydown/keyup registry, so the
        repeat timer can re-send it; no paired release is needed."""
        active = self._focused_ttr_window_for("BackSpace")
        if active is None:
            return
        try:
            self._send_via_backend("key", active, "BackSpace")
        except Exception as e:  # noqa: BLE001
            print(f"[InputService] focused passthrough tap failed: {type(e).__name__}")

    def _should_consume_grabbed_key(self, keysym: str) -> bool:
        """Decide per-event whether to suppress the grabbed key from the
        focused window. Consume only when no typing capture is active AND the
        active window is a CC window, or a TTR window with strict separation
        on. The phantom/CAPTURE_SOFT check closes a documented gap: during a
        soft capture the grabs are (being) uninstalled, but this per-event
        predicate must never disagree with the capture state in the interim.
        """
        if self._router_down():
            return False            # fail open: nothing would deliver it
        if self._text_focused():
            return False            # typed into a text field of ours
        if self.global_chat_active or self._phantom_active:
            return False
        if self._routing_suspended:
            # Nothing is re-delivered while suspended, so nothing may be
            # withheld: this holds from the instant routing is suspended, also
            # on a grabber that removes its grabs a moment later on its own
            # thread.
            return False
        try:
            active = self.window_manager.get_active_window()
        except Exception:
            return False
        if not active:
            return False
        if self._passthru_window(active):
            return False            # its keys are its own, never withheld
        try:
            from utils.game_registry import GameRegistry
            game = GameRegistry.instance().get_game_for_window(str(active))
        except Exception:
            return False
        if game == "cc":
            return True
        if game == "ttr":
            return (
                self._strict_ttr_enabled()
                and self._ttr_strict_supported()
                and self._delivery_backend_ready()
                and self._focused_strict_delivery_safe()
            )
        return False

    def _suppress_predicate(self, keysym: str) -> bool:
        """Bridge from HotkeyManager's pynput callback to the platform
        grabber's should_suppress query. Returns False when no grabber
        is installed or the grabber doesn't expose should_suppress
        (Linux's MovementKeyGrabber does its own X-level suppression
        and has no should_suppress method)."""
        grabber = self._key_grabber
        if grabber is None:
            return False
        should_suppress = getattr(grabber, "should_suppress", None)
        if should_suppress is None:
            return False
        # Windows: another program in front at the key is the hook's own
        # read (HotkeyManager._win_foreground_elsewhere), made before it asks
        # this, so one read decides both the withholding and the routing.
        return bool(should_suppress(keysym))

    def grabber_withholds_now(self, keysym, press=True) -> bool:
        """(X11) Bridge from HotkeyManager's on_press to the key grab: whether
        a key pressed now is withheld from the window in front, read now
        (utils/x11_movement_grabber.withholds_now). False with no grabber or
        one that withholds by its own hook (Windows, macOS: there the hook's
        own decision rides with the press)."""
        grabber = self._key_grabber
        read = getattr(grabber, "withholds_now", None)
        if read is None:
            return False
        try:
            return bool(read(keysym, press=press))
        except Exception:  # noqa: BLE001
            return False

    def grabber_keysym_for_vk(self, vk):
        """Bridge from HotkeyManager's win32 event filter to the grabber's
        dynamic vk -> keysym map (built from the installed grab set). None
        when no grabber, no map, or the vk is not grabbed; the filter then
        falls back to its static movement table."""
        grabber = self._key_grabber
        lookup = getattr(grabber, "keysym_for_vk", None)
        if lookup is None:
            return None
        try:
            return lookup(vk)
        except Exception:
            return None

    def _apply_backend_setting(self):
        """Connect or disconnect backend based on platform and current settings."""
        import sys
        if sys.platform == "darwin":
            if self._xlib is None:
                try:
                    from utils.macos_backend import MacOSBackend
                    self._xlib = MacOSBackend()
                    self._xlib.connect()
                    self._xlib_backend_failed = False
                    self._xlib_unavailable_logged = False
                except Exception as e:
                    print(f"[InputService] macOS input backend unavailable; "
                          f"synthetic input disabled: {e}")
                    self._xlib = None
                    self._xlib_backend_failed = True
                    # Leave _xlib_unavailable_logged as-is: it is reset only on
                    # recovery, so the drop message surfaces once per failure
                    # episode rather than every keystroke (mirrors win32/xlib).
                    if self.logging_enabled:
                        self.input_log.emit(
                            "[Input] Input delivery unavailable; the input backend failed to start."
                        )
            return

        if sys.platform == "win32":
            if self._xlib is None:
                try:
                    from utils.win32_backend import Win32Backend
                    self._xlib = Win32Backend()
                    self._xlib.connect()
                    self._xlib_backend_failed = False
                    self._xlib_unavailable_logged = False
                except Exception as e:
                    print(f"[InputService] input backend unavailable; synthetic "
                          f"input disabled (not emulating): {e}")
                    self._xlib = None
                    self._xlib_backend_failed = True
                    # Leave _xlib_unavailable_logged as-is: it is reset only on
                    # recovery, so the drop message surfaces once per
                    # failure episode rather than every keystroke.
                    if self.logging_enabled:
                        self.input_log.emit(
                            "[Input] Input delivery unavailable; the input backend failed to start."
                        )
            return

        use_xlib = (self.settings_manager.get("input_backend", "xlib") == "xlib") if self.settings_manager else True
        if use_xlib:
            if self._xlib is None:
                try:
                    from utils.xlib_backend import XlibBackend
                    self._xlib = XlibBackend()
                    self._xlib.connect()
                    self._xlib_backend_failed = False
                    self._xlib_unavailable_logged = False
                    if input_trace.ENABLED:
                        _itrace("backend", "xlib backend connected")
                except Exception as e:
                    # Do NOT fall back to xdotool/XTEST: that re-triggers the
                    # Wayland input-control portal the app deliberately avoids
                    # and can leave a stuck auto-repeating key. Disable
                    # synthetic input and surface the failure instead.
                    print(f"[InputService] input backend unavailable; synthetic "
                          f"input disabled (not emulating): {e}")
                    self._xlib = None
                    self._xlib_backend_failed = True
                    # Leave _xlib_unavailable_logged as-is: it is reset only on
                    # recovery, so the drop message surfaces once per
                    # failure episode rather than every keystroke.
                    if input_trace.ENABLED:
                        _itrace("backend", f"xlib connect FAILED: {e}")
                    if self.logging_enabled:
                        self.input_log.emit(
                            "[Input] Input delivery unavailable; the input backend failed to start."
                        )
        else:
            # User explicitly selected the xdotool backend (intended; the
            # settings UI warns about the Wayland portal on GNOME).
            if self._xlib is not None:
                self._xlib.disconnect()
                self._xlib = None
            self._xlib_backend_failed = False
            self._xlib_unavailable_logged = False

    def stop(self, wait: bool = False):
        self.running = False
        self._stop_event.set()
        if wait and self.thread is not None and self.thread.is_alive():
            self.thread.join(timeout=2.0)

    def shutdown(self):
        """Call once on app exit to clean up the Xlib connection."""
        self._chord_capture_state.unregister(self._on_chord_capture_edge)
        self._watchdog_stop.set()
        self.stop(wait=True)
        self._stop_uipi_refresh()
        if self._key_grabber is not None:
            try:
                self._key_grabber.stop()
            except Exception as e:
                print(f"[InputService] key grabber shutdown error: {e}")
            self._key_grabber = None
        self._ttr_grabs_active = False  # grabs are gone; keep the flag accurate
        self._intended_ttr_strict = False
        self._routing = None
        try:
            from utils import wine_input_bridge
            wine_input_bridge.shutdown_all()
        except Exception as e:
            print(f"[InputService] wine_input_bridge shutdown error: {e}")
        self._drain_focused_passthrough()
        if self._xlib:
            self._xlib.disconnect()
            self._xlib = None



    # ── Keymap helpers ─────────────────────────────────────────────────────

    def _movement_keys(self) -> frozenset:
        """Keys (across all sets) that classify as routable actions for the
        keydown dispatcher's `is_movement` gate.

        Scoped to the FOREGROUND game's key universe, NOT a cross-game union: a
        physical key must be interpreted through the game the user is actually
        playing. Otherwise a key bound only in the other game leaks in -- e.g.
        CC's book=Escape made Escape count as movement in a TTR session, which
        shadowed the `elif key == "Escape":` chat-close branch and stranded the
        background toon (chat stuck open) until a service refresh.

        When the foreground game is not yet known there is no coherent action
        namespace, so classify nothing (the literal Return/Escape/BackSpace
        branches still handle those keys); we deliberately do NOT fall back to
        the cross-game union, which would reintroduce the collision. The legacy
        no-keymap-manager path keeps the hard-coded MOVEMENT_KEYS."""
        if self.keymap_manager is None:
            return MOVEMENT_KEYS
        game = self._foreground_game()
        if game is None:
            return frozenset()
        return self.keymap_manager.get_keys_for_game(game, self._sets_in_use(game))

    def _sets_in_use(self, game: str) -> frozenset:
        """The positions of `game`'s sets that a toon is on: set 0, and the
        set of every enabled toon (in a listed game window, not on
        passthru) of that game. The keys of any other set are free: not
        withheld from the focused window and not routed, so they go to the
        focused game like normal typing (KeymapManager.get_keys_for_game).
        The withheld keys, the classifier and the translation all read this,
        so a key is routed exactly when it is withheld.

        The session publishes it with the assignments it is worked out from
        (get_sets_in_use), and asks for the grabs to be decided again
        whenever it changes. Without a session it is worked out here from
        the enabled slots, their sets and their windows' games."""
        get = self.get_sets_in_use
        if get is not None:
            try:
                return frozenset(get().get(game, ())) | {0}
            except Exception:  # noqa: BLE001
                return frozenset({0})
        in_use = {0}
        try:
            enabled = self.get_enabled_toons()
            assignments = self._get_assignments(enabled)
            window_ids = self.window_manager.get_window_ids()
            from utils.game_registry import GameRegistry
            registry = GameRegistry.instance()
            for i, on in enumerate(enabled):
                if on and i < len(window_ids) and i < len(assignments) \
                        and registry.get_game_for_window(str(window_ids[i])) == game:
                    in_use.add(assignments[i])
        except Exception:  # noqa: BLE001
            pass
        return frozenset(in_use)

    def _get_assignments(self, enabled) -> list:
        """Return per-toon set indices."""
        if self.get_keymap_assignments:
            return self.get_keymap_assignments()
        return [0] * len(enabled)

    def _strict_ttr_enabled(self) -> bool:
        """Whether the strict-separation toggle is ON for TTR. Default ON;
        the toggle is the escape hatch back to focus-passthrough behavior.
        This reflects ONLY the user setting, not whether the grabber is armed."""
        if self.settings_manager is None:
            return True
        return bool(self.settings_manager.get(STRICT_TTR_SEPARATION, True))

    def _strict_ttr_active(self) -> bool:
        """Whether strict separation can actually be enforced for the focused
        TTR window right now: the toggle is ON AND grabs are currently INSTALLED
        for it (`_ttr_grabs_active`). Mere existence of a grabber object is not
        enough -- the focus handler uninstalls grabs for non-game focus and for
        non-preset/custom sets, and in that state the focused window's physical
        key is NOT suppressed. If the router synthesized then, it would move the
        focused toon both natively (unsuppressed key) and via the synth -> a
        double-move. So the gate must reflect ACTUAL suppression, not object
        existence. When grabs are not installed, strict separation degrades to
        today's unconditional focused-window skip.

        Supported on Linux/X11, Windows, and macOS (`_ttr_strict_supported`);
        other platforms keep pre-feature behavior. Also requires a usable delivery
        backend (`_delivery_backend_ready`) so suppression never outlives the
        ability to re-synthesize (which would freeze the focused toon). The
        `_key_grabber is not None` check is a safety net against a stale flag
        after teardown."""
        return (
            self._strict_ttr_enabled()
            and self._ttr_strict_supported()
            and self._key_grabber is not None
            and self._ttr_grabs_active
            and self._delivery_backend_ready()
            and self._focused_strict_delivery_safe()
        )


    def _capability_for(self, win_id):
        """UIPI delivery capability for a window id, via the injected provider.
        Never raises; never coerces win_id (the provider owns conversion)."""
        from utils.win32_integrity import Capability
        try:
            return self._capability_provider(win_id)
        except Exception:
            return Capability.UNKNOWN

    def _focused_strict_delivery_safe(self) -> bool:
        """True when arming strict TTR suppression for the FOCUSED window is safe:
        either the focused window is not a TTR game window, or its UIPI capability
        is OK. BLOCKED_UIPI/UNKNOWN -> unsafe (fail closed): never suppress native
        input we cannot redeliver."""
        from utils.win32_integrity import Capability
        try:
            active = self.window_manager.get_active_window()
        except Exception:
            return True
        if not active:
            return True
        try:
            from utils.game_registry import GameRegistry
            game = GameRegistry.instance().get_game_for_window(str(active))
        except Exception:
            return True
        if game != "ttr":
            return True
        return self._capability_for(active) is Capability.OK

    def _refresh_uipi_capabilities(self) -> None:
        """Refresh the UIPI capability of EVERY managed game window via the cache's
        get() (which does the OpenProcess token read). Runs OFF the input hot path
        (focus change, window-assignment change, periodic timer) so the hot path
        only ever peeks. No-op when there is no cache (injected provider in tests,
        or off Windows where the feature is inert)."""
        if self._capability_cache is None:
            return
        try:
            ids = [str(w) for w in self.window_manager.get_window_ids()]
        except Exception:
            return
        from utils.game_registry import GameRegistry
        from utils.win32_integrity import Capability
        blocked = {}
        for w in ids:
            try:
                if self._capability_cache.get(int(w)) is not Capability.BLOCKED_UIPI:
                    continue
                pid = self._capability_cache.pid_of(int(w))
                # Offered only for a game's own program: a window is listed
                # by its title when its program cannot be read, and any
                # program can take a game's title.
                if GameRegistry.game_of_program(pid) is not None:
                    blocked[w] = pid
                else:
                    with self._elevated_lock:
                        said = (w, pid) in self._elevated_said
                        self._elevated_said.add((w, pid))
                    if not said:
                        print(f"[Elevation] window {w} pid {pid} runs above MultiTool "
                              f"but is not a game's program: nothing offered")
            except Exception:
                pass
        self._note_elevated(blocked, ids)

    def _start_uipi_refresh(self) -> None:
        """Wire the off-hot-path UIPI capability refresh: on window-assignment
        change (window_ids_updated) and on a periodic timer (the cache TTL). No-op
        when there is no cache (off Windows / injected provider in tests)."""
        if self._capability_cache is None:
            return
        if not self._uipi_refresh_wired:
            try:
                self.window_manager.window_ids_updated.connect(
                    self._on_window_ids_updated_refresh)
                self._uipi_refresh_wired = True
            except Exception as e:  # noqa: BLE001
                print(f"[InputService] uipi window_ids_updated connect failed: {e}")
        try:
            from PySide6.QtCore import QTimer
            from utils.win32_integrity import CAPABILITY_TTL_SECONDS
            if self._uipi_refresh_timer is None:
                self._uipi_refresh_timer = QTimer(self)
                self._uipi_refresh_timer.setInterval(int(CAPABILITY_TTL_SECONDS * 1000))
                self._uipi_refresh_timer.timeout.connect(self._refresh_uipi_capabilities)
            self._uipi_refresh_timer.start()
        except Exception as e:  # noqa: BLE001
            print(f"[InputService] uipi refresh timer start failed: {e}")

    def _on_window_ids_updated_refresh(self, *args) -> None:
        self._refresh_uipi_capabilities()

    def _stop_uipi_refresh(self) -> None:
        t = self._uipi_refresh_timer
        if t is not None:
            try:
                t.stop()
            except Exception:
                pass

    def _ttr_strict_supported(self) -> bool:
        """TTR strict separation is implemented for Linux/X11, Windows, and
        macOS. Any other platform stays unsupported. This is the single
        platform-capability gate."""
        import sys
        return sys.platform in ("linux", "win32", "darwin")

    def _delivery_backend_ready(self) -> bool:
        """Whether _send_via_backend can ACTUALLY deliver synthetic input right
        now. Mirrors _send_via_backend's delivery capability exactly so strict
        separation never suppresses native movement while delivery is dead (which
        would freeze the focused toon). When not ready, strict degrades to native
        delivery (the toon still moves)."""
        import sys
        if self._xlib is not None:
            # On darwin a connected backend is NOT sufficient: CGEventPostToPid
            # silently no-ops without Accessibility (TCC), which is revocable at
            # runtime. If posting permission is gone, reporting ready would let
            # strict suppression eat native movement while delivery fails ->
            # frozen focused toon. Require live post-permission so suppression
            # instead degrades to native delivery.
            if sys.platform == "darwin":
                check = getattr(self._xlib, "has_post_access", None)
                if check is not None and not check():
                    return False
            return True                       # XlibBackend / Win32Backend / MacOSBackend connected
        if self._xlib_backend_failed:
            return False                      # requested backend failed -> events dropped
        return sys.platform == "linux"        # _xlib None, not failed: only Linux has the explicit-xdotool delivery path

    # ── Keymap-aware send methods ──────────────────────────────────────────

    def _begin_hold(self, key, kind, now):
        """A drain can arrive before the first send. An empty record then
        owes no releases, even for a modifier or a non-movement action."""
        focus = self.window_manager.get_active_window()
        with self._hold_lock:
            if self._routing_suspended or self._router_down() or not self.holds.acquire(key, kind, now):
                return None
            self.holds.record_sends(key, (), focus)
            return self.holds.get(key)

    def _press_window(self, press, win, keysym):
        """One window per transaction. A drain between windows removes the
        hold, so the remaining sends for this press are no longer eligible."""
        ledger = self._ledger
        for _ in range(3):
            stamp = self._delivery_stamp()
            blocked = ledger is not None and self._line_blocks("keydown", win)
            routes = {} if blocked else self._prepare_routes([win])
            owner = self._window_owner(win)
            # The strip menu and focus slot can edit the ledger while
            # delivery is being prepared. Recheck without calling the
            # owner lookup or taking the chat gate under the hold lock.
            with hold_delivery(self._hold_lock, routes, gate=self._gate_lock):
                current = self.holds.get(press.key)
                if (self._routing_suspended or self._router_down() or current is None
                        or current.pressed_at != press.pressed_at or current.kind != press.kind):
                    return False
                if stamp != self._delivery_stamp():
                    continue
                if not blocked:
                    self._send_via_backend("keydown", win, keysym)
                # As before, a line keeps the key-down out but lets its
                # key-up through (including Shift around typed capitals).
                self.holds.add_send(press.key, (win, keysym), owner)
            if not blocked and ledger is not None:
                self._note_typed_line("keydown", win, keysym)
            return not blocked
        if input_trace.ENABLED:
            _itrace("send", f"target={win} skipped: focus or chat lines changed three times")
        return False

    def _send_logical_action_km(self, action, key, enabled, assignments,
                                only_windows=None, skip_windows=None, *, plan_release=False, press=None):
        """Route a movement-class action to toons.

        only_windows / skip_windows (optional sets of window ids) restrict
        delivery — generic filters kept for FSM-mode callers that need to
        split focused vs background delivery (e.g. a future
        re-synth-on-flip for in-flight suppressed keys).

        Strict per-toon routing: each toon responds only to keys that its
        own assigned set binds. No cross-game broadcast fallback.

        CC: each enabled toon's assigned set is consulted independently for
        the pressed key. When a toon's set binds the key, TTMT emits CC's
        canonical key for that action to that toon's window. For movement,
        canonical is the WASD that TTMT locks CC's prefs to
        (utils/cc_isolation.py). For other actions, canonical is CC's
        default (set 0) binding.

        The foreground toon is skipped only when the pressed key already
        matches the canonical -- in that case the OS-delivered key reaches
        the focused window naturally. When the pressed key differs from the
        canonical (e.g. user pressed Up but CC's prefs lock means Up is
        ignored), the foreground also gets a bridge-sent canonical key.

        TTR (and any future non-CC game): same strict per-toon rule. The
        set is an input-translation layer only; outbound is always the
        game's default (set 0) binding so the bg toon's settings.json
        (the user's native customization) is honored.

        plan_release computes the same key-up targets without sending, so a
        drain can resolve the session and prepare its backends before locking.
        Down calls record each pair on the hold at delivery. Direct calls
        without a press use the same transaction as the router.
        """
        sent: list[tuple[str, str]] = []
        # _fsm_draining: the FSM applies its capture transition BEFORE the
        # entry drain runs (the pure module cannot defer its own state), so
        # the drain's keyups — for keydowns that WERE dispatched pre-capture —
        # must bypass this gate. FSM-only; the legacy paths drain before the
        # flag flips (chat-open) or intentionally skip keyups (release_all
        # while chat active) and are unaffected.
        if self.global_chat_active and not self._fsm_draining:
            return sent
        if self.keymap_manager is None:
            return sent
        if action == "keydown" and press is None:
            press = self.holds.get(key) or self._begin_hold(key, HoldKind.MOVEMENT, time.monotonic())
            if press is None:
                return sent

        from utils.game_registry import GameRegistry

        active_window = self.window_manager.get_active_window()
        window_ids = self.window_manager.get_window_ids()
        registry = GameRegistry.instance()

        for i, is_enabled in enumerate(enabled):
            if not is_enabled or i >= len(window_ids):
                continue
            win = window_ids[i]
            if only_windows is not None and win not in only_windows:
                continue
            if skip_windows is not None and win in skip_windows:
                continue
            toon_game = registry.get_game_for_window(str(win))
            if toon_game is None:
                toon_game = "ttr"  # Windows fallback: TTMT pre-dates CC support and TTR is the safe default
            set_idx = assignments[i] if i < len(assignments) else 0

            toon_action, out_key = self._toon_binding(toon_game, set_idx, key)
            if toon_action is None:
                continue
            if toon_game == "cc":
                canonical = out_key
                if win == active_window and key == canonical:
                    continue
                keysym = self._resolve_keysym(canonical)
                if keysym:
                    if press is not None:
                        if not self._press_window(press, win, keysym):
                            continue
                    elif not plan_release:
                        self._send_via_backend("keyup", win, keysym)
                    sent.append((win, keysym))
                    if self.logging_enabled and action == "keydown" and key != canonical:
                        self.input_log.emit(
                            f"[Input] mapped keydown (cc set {set_idx + 1})"
                        )
            else:
                outbound = out_key
                if win == active_window and not self._strict_drain_active:
                    # FOCUSED_DELIVERY's ROUTER: the focused window gets the
                    # router's send only for a press the hook withheld from it
                    # (the hook's own decision for this press, _press_marks).
                    # A press it got natively is never sent again (the
                    # macOS/Win32 "space/t double" bug); a withheld one is
                    # sent here, or eaten on purpose when its keyset does
                    # not bind the key (another toon's key). Never worked
                    # out again from the grabs as they are now.
                    # _strict_drain_active bypasses this skip during an explicit
                    # synchronous drain on toggle-off / capture-open, so the
                    # focused toon's synthesized keydown is paired with a keyup.
                    if not self._press_withheld(key):
                        continue
                keysym = self._resolve_keysym(outbound)
                if keysym and toon_action == INSTANT_ACTION and self._instant_action_for(i):
                    # Instant action: a tap now, and nothing recorded, so no
                    # hold exists for this toon: the player's keyup, a drain
                    # and auto-repeat (the hold dedups it) send it nothing.
                    # A keyup re-translated here (a hold with no record)
                    # sends nothing to it either.
                    if action == "keydown":
                        self._send_instant_tap(win, keysym, key)
                        if self.logging_enabled and key != outbound:
                            self.input_log.emit(
                                f"[Input] mapped tap ({toon_game} set {set_idx + 1})"
                            )
                    continue
                if keysym:
                    if press is not None:
                        if not self._press_window(press, win, keysym):
                            continue
                    elif not plan_release:
                        self._send_via_backend("keyup", win, keysym)
                    sent.append((win, keysym))
                    if self.logging_enabled and action == "keydown" and key != outbound:
                        self.input_log.emit(
                            f"[Input] mapped keydown ({toon_game} set {set_idx + 1})"
                        )
        return sent

    # ── a focus move while keys are held ───────────────────────────────

    def _represses_for(self, lost, gained, enabled, assignments, window_ids) -> list:
        """What to press again in the game window that lost the focus to
        another game window: the engine there dropped every key it held, and
        a toon keeps walking when it takes that key in the background under
        the new focus. So for each held key the window had (sent to it, or
        it had the focus at the keydown), the toon's own keyset binding, if
        that is a REPRESS_ACTIONS action: [(key, pressed_at, keysym)].

        Nothing for a toon on passthru (it moves only in its own window),
        for a key the window never had (it stays still until a new press:
        the app invents none), or when the focus went to a window that is
        not a listed game (the cleanup drain stops every toon then). The
        window that gained the focus keeps what it holds: its engine drops
        nothing on a focus gain."""
        if not lost or not gained or self.keymap_manager is None or len(self.holds) == 0:
            return []
        ids = [str(w) for w in window_ids]
        if lost not in ids or gained not in ids:
            return []
        i = ids.index(lost)
        if i >= len(enabled) or not enabled[i]:
            return []
        from utils.game_registry import GameRegistry
        game = GameRegistry.instance().get_game_for_window(lost) or "ttr"
        set_idx = assignments[i] if i < len(assignments) else 0
        items = []
        for entry in self.holds.entries():
            if entry.kind is not HoldKind.MOVEMENT or entry.sends is None:
                continue
            if entry.focus != lost and not any(str(w) == lost for w, _ in entry.sends):
                continue
            action, out_key = self._toon_binding(game, set_idx, entry.key)
            if action not in REPRESS_ACTIONS:
                continue
            keysym = self._resolve_keysym(out_key)
            if keysym:
                items.append((entry.key, entry.pressed_at, keysym))
        return items

    def _start_repress_gate(self, win, items) -> None:
        threading.Thread(target=self._repress_gate, args=(win, items),
                         name="repress-gate", daemon=True).start()

    def _repress_gate(self, win, items) -> None:
        """Off the run loop: wait until the window's engine has had its focus
        loss (utils.focus_gate), then hand the keys back to the run loop,
        which sends them if they are still held. A key-down read before the
        loss would be dropped with the rest."""
        from utils import focus_gate
        t0 = time.monotonic()
        if focus_gate.focus_left(win):
            if input_trace.ENABLED:
                _itrace("focus_move", f"gate open win={win} after "
                        f"{(time.monotonic() - t0) * 1000:.1f}ms held={len(items)}")
            self._repress_ready.put((win, items))
        else:
            print(f"[InputService] {win} lost the focus but its loss was not seen within "
                  f"{focus_gate.GATE_TIMEOUT_S:g} s: its held keys are not pressed again",
                  flush=True)

    def _run_focus_moves(self, enabled, assignments, window_ids) -> None:
        """Run-loop side of focus moves: start the gate for each window that
        lost the focus with keys to press again, and send those whose gate
        opened, if the key is still held (the same hold: a release or a new
        press since drops it). Each one sent is recorded on the hold, so the
        key's release sends that window exactly one key-up."""
        while True:
            try:
                lost, gained = self._focus_moves.get_nowait()
            except queue.Empty:
                break
            items = self._represses_for(lost, gained, enabled, assignments, window_ids)
            if items:
                self._start_gate(lost, items)
        while True:
            try:
                win, items = self._repress_ready.get_nowait()
            except queue.Empty:
                break
            if self.global_chat_active or self._phantom_active:
                continue
            for key, pressed_at, keysym in items:
                entry = self.holds.get(key)
                if entry is None or entry.pressed_at != pressed_at:
                    continue
                if self._press_window(entry, win, keysym) and self.logging_enabled:
                    self.input_log.emit(f"[Input] key pressed again in {win}: it lost "
                                        "the focus while the key was held")

    # ── the X11 grab taken while keys are held ──────────────────────────
    # Taking the route_all keyboard grab sends the window in front
    # FocusOut(Grab), and its engine releases every key it held. A press it
    # had natively (the hook's mark: not withheld) then has no delivery
    # there: the router never sent it, and the window lost it. So when the
    # grab is granted, the router becomes its delivery: its mark turns
    # withheld, and the walk directions and jump are pressed again in that
    # window. No other key: the game dropped a one-shot or a charge key, and
    # pressing it again would act twice; its release sends the window
    # nothing (no send to it is recorded). A key the router never saw (its
    # listener was not running yet) is not taken over: whose it is waits on
    # a ruling.
    # No focus gate is waited on (as a focus move's re-press does): the
    # focus stays on the window under a grab, and the grant is the gate.
    # The server queued the window's FocusOut(Grab) before it answered the
    # grab request, and one server orders every event to that window, so a
    # key-down sent after the grant reaches it after its FocusOut.

    def _run_grab_takeovers(self, enabled, assignments, window_ids) -> None:
        took = False
        recovery = None
        while True:
            try:
                recovery = self._grab_takeovers.get_nowait() or recovery
            except queue.Empty:
                break
            took = True
        if took:
            self._take_over_native_presses(enabled, assignments, window_ids, recovery)

    def _take_over_native_presses(self, enabled, assignments, window_ids, recovery=None) -> None:
        if not self._press_marks:
            return
        # Resolve focus, game and the session's keysets before the transaction.
        # Only the router creates native marks. A drain can remove a candidate
        # in the meantime, so the decision uses the live records under the lock.
        stamp = self._delivery_stamp()
        try:
            active = str(self.window_manager.get_active_window() or "")
        except Exception:  # noqa: BLE001
            active = ""
        ids = [str(w) for w in window_ids]
        i = ids.index(active) if active in ids else -1
        bindings = {}
        if 0 <= i < len(enabled) and enabled[i] and self.keymap_manager is not None:
            from utils.game_registry import GameRegistry
            if (GameRegistry.instance().get_game_for_window(active) or "ttr") == "ttr":
                set_idx = assignments[i] if i < len(assignments) else 0
                bindings = {key: self._toon_binding("ttr", set_idx, key)
                            for key in self._press_marks.copy()}
        said = []
        restored = set()
        for attempt in range(3):
            # The ledger can change during a physical-key or owner read.
            # Check the focused line again outside the hold lock before
            # retrying. Its gate may still be catching up with the ledger.
            if attempt and self._ledger is not None and self._ledger.is_open(active):
                break
            with hold_delivery(self._hold_lock, {}):
                if self._routing_suspended or self._router_down() or not self._ttr_grabs_active:
                    break
                if self._delivery_stamp() == stamp:
                    native = [key for key, withheld in self._press_marks.items() if not withheld]
                    if bindings and not self._line_open():
                        self._take_over_held(active, native, bindings, recovery, said, stamp, restored)
                    # Only a current grant consumes the remaining native marks.
                    if self._delivery_stamp() == stamp:
                        for key in native:
                            if key in self._press_marks:
                                self._press_marks[key] = True
                        break
                current = self._delivery_stamp()
                if current[0] is not stamp[0]:
                    break
                stamp = current
        else:
            if input_trace.ENABLED:
                _itrace("send", "delivery skipped: chat lines changed three times")
        if said:
            line = (f"[Input] held keys pressed again in {active}: the keyboard grab took "
                    f"them from it ({len(said)})")
            print(line, flush=True)
            if self.logging_enabled:
                self.input_log.emit(line)

    def _take_over_held(self, active, native, bindings, recovery, said, stamp, restored):
        """Only the focused TTR window qualifies for the ledger exemption.
        Physical and owner reads can outlast its turn in front."""
        now = time.monotonic()
        restore = []
        if recovery is not None and self._ttr_grabs_active:
            # FocusOut(Grab) also dropped keys we already sent in front.
            # A repeat in the gap can read native. Use the hold's actual
            # sends, independent of that mark. Background toons kept theirs.
            restore = [entry.key for entry in self.holds.entries()
                       if entry.key not in restored and entry.pressed_at < recovery
                       and any(str(w) == active for w, _ in entry.sends or ())]
        for key in dict.fromkeys([*native, *restore]):
            if self._press_focus.get(key) != active:
                continue        # the window did not have it at its press
            if key in restore or key in self._prior_focus_presses:
                # A release outside the games may never have reached us.
                if not self._key_still_physically_down(key):
                    continue
            elif self._key_phys_state(key) is False:
                continue        # released: its key-up is on its way
            action, out_key = bindings.get(key, (None, None))
            if action not in REPRESS_ACTIONS:
                continue
            keysym = self._resolve_keysym(out_key)
            if not keysym:
                continue
            entry = self.holds.get(key)
            if key in restore:
                # Reuse the original send and owner record for one key-up.
                if (entry is None or entry.kind is not HoldKind.MOVEMENT
                        or not any(str(w) == active and ks == keysym for w, ks in entry.sends or ())
                        or self._owner_changed(active, dict(entry.owners).get(active))
                        or self.holds.get(key) is not entry):
                    continue
            elif entry is None:
                # A caret key held through chat, or a native press whose
                # background sends drained. Resume it for this window alone.
                if not self.holds.acquire(key, HoldKind.MOVEMENT, now) or not self.holds.contains(key):
                    continue
            elif entry.kind is HoldKind.MOVEMENT and entry.sends is not None:
                if any(str(w) == active and ks == keysym for w, ks in entry.sends):
                    continue
            else:
                continue
            if self._delivery_stamp() != stamp:
                if entry is None:
                    self.holds.release(key)  # undo only our provisional hold
                return
            self._send_via_backend("keydown", active, keysym)
            if key in restore:
                restored.add(key)
            if key in native:
                self._press_marks[key] = True
            if entry is None:
                self.bg_typing_held.discard(key)
                self._line_typed.pop(key, None)
                self._record_sends(key, [(active, keysym)], active)
            elif key not in restore:
                self.holds.add_send(key, (active, keysym), self._window_owner(active))
            said.append("down")

    # ── a seat that came from a toon's name while keys are held ─────────

    def redecide_holds(self, window_id) -> None:
        """(Any thread.) The toon in ``window_id`` took the seat remembered
        for it from its name, or stopped waiting for its name at a start
        (ToonSession, "The name wait at a start"): the run loop decides each
        key still held again for it. Not for a seat the player changes: a
        hold keeps what its key-down decided then."""
        self._seat_changes.put(str(window_id))

    def _run_seat_changes(self) -> None:
        while True:
            try:
                wid = self._seat_changes.get_nowait()
            except queue.Empty:
                return
            self._redecide_holds_for(wid)

    def _redecide_holds_for(self, wid: str) -> None:
        """Each held movement key again for one toon, as a key-down now would
        decide it (_send_logical_action_km, _toon_binding): what its seat
        takes goes down in its window, what its seat does not take comes up.
        Only the keys a toon keeps walking on (REPRESS_ACTIONS, as for a
        focus move); nothing while a chat line is open (keys are not routed
        then). The focused window's own keys stay its own: it gets a key from
        here only where the key-down would have sent it one (TTR: strict, the
        key withheld from it; CC: a key that is not CC's own)."""
        if len(self.holds) == 0 or self.keymap_manager is None:
            return
        if self.global_chat_active or self._phantom_active:
            return
        try:
            ids = [str(w) for w in self.window_manager.get_window_ids()]
            active = str(self.window_manager.get_active_window() or "")
        except Exception:  # noqa: BLE001
            return
        if wid not in ids:
            return
        i = ids.index(wid)
        enabled = self.get_enabled_toons()
        assignments = self._get_assignments(enabled)
        routed = i < len(enabled) and bool(enabled[i])
        from utils.game_registry import GameRegistry
        game = GameRegistry.instance().get_game_for_window(wid) or "ttr"
        set_idx = assignments[i] if i < len(assignments) else 0
        said = []
        for entry in self.holds.entries():
            if entry.kind is not HoldKind.MOVEMENT or entry.sends is None:
                continue
            want = None
            if routed:
                action, out_key = self._toon_binding(game, set_idx, entry.key)
                if action not in REPRESS_ACTIONS:
                    pass
                elif wid != active:
                    want = self._resolve_keysym(out_key)
                elif game == "cc":
                    # As the key-down: the canonical key reaches it natively.
                    want = None if entry.key == out_key else self._resolve_keysym(out_key)
                elif self._press_withheld(entry.key):
                    want = self._resolve_keysym(out_key)
            had = [(str(w), ks) for w, ks in entry.sends if str(w) == wid]
            for w, ks in had:
                if ks == want:
                    continue
                routes = self._prepare_routes([w])
                with hold_delivery(self._hold_lock, routes):
                    # A drain can take this release while we prepare it.
                    current = self.holds.get(entry.key)
                    if (current is None or current.kind != entry.kind or current.pressed_at != entry.pressed_at
                            or (w, ks) not in (current.sends or ())):
                        continue
                    self._dispatch_keyup_for_entry(current, enabled, assignments, [(w, ks)])
                    self.holds.remove_send(entry.key, (w, ks))
                said.append("up")
            if want and (wid, want) not in had and self._press_window(entry, wid, want):
                said.append("down")
        if said:
            print(f"[Input] held keys decided again for {wid} (a seat from its name, or "
                  f"its wait for one over): {', '.join(said)}", flush=True)

    def _repeat_continues_a_press(self, key) -> bool:
        """A key-down repeating a key that is still down (the Windows hook
        knows: "keyrepeat"). A press the router took repeats as a keydown
        (its hold dedups it). A repeat of a press it never took (the key went
        down while another app had the focus, or a drain released it since)
        is not a press: it presses no toon in the background. (The focused
        game gets the key's native repeats from Windows; a Panda 1.10.16
        engine there takes the first as a press, as it would with no app.)"""
        return (self.holds.contains(key) or key in self.bg_typing_held
                or key in self._fsm_seen_down)

    def _focus_left_the_games(self) -> None:
        """The cleanup branch (the focus is on no game window: a window of
        the app, another program, nothing): every hold is released, its
        key-ups sent; the
        background typing, the focused passthrough and the chat capture are
        reset; nothing pending is pressed again. A key still down when the
        focus comes back is then no press the router took: its repeats press
        no toon (_repeat_continues_a_press) and its key-up sends nothing."""
        # The router just discarded queued releases. This also covers an
        # editor taking focus and installations with no grabber signal.
        self._mods_down.clear()
        self._prior_focus_presses.update(self._press_marks)
        if len(self.holds) > 0:
            enabled     = self.get_enabled_toons()
            assignments = self._get_assignments(enabled)
            self._drain_all_held(enabled, assignments)
        self.bg_typing_held.clear()
        self._drain_focused_passthrough()
        self._drop_focus_moves()
        if self._fsm_enabled:
            # Owns the reset (incl. orphan guard) and stays
            # allocation-free at this ~100Hz call rate; the
            # legacy resets below would only re-spam the GATED
            # resync trace every iteration.
            self._fsm_route_cleanup()
        else:
            self._phantom_reset()
            if self.global_chat_active:
                self._set_chat_active(False, cause="cleanup")
                self.chat_active.clear()

    def _drop_focus_moves(self) -> None:
        """The focus is on no game: the cleanup drain released every hold,
        so nothing is pressed again."""
        for q in (self._focus_moves, self._repress_ready, self._seat_changes):
            while True:
                try:
                    q.get_nowait()
                except queue.Empty:
                    break

    def _toon_binding(self, toon_game: str, set_idx: int, key: str):
        """What a physical key is for one toon, by that toon's own keyset:
        (logical action, the key sent to its window for it), or (None, None)
        when its set does not take the key. The router's one translation:
        a keydown (_send_logical_action_km) and a key pressed again after a
        focus move (_represses_for) both read it.

        Strict per-toon for movement; default-set fallback for non-movement
        actions ONLY when this toon's set leaves the action unbound. A set
        may rebind any non-movement action (jump, book, etc.) to its own
        key; when it does, the action's default key is no longer this
        toon's trigger, so forwarding it would cross-fire (e.g. Toon1
        jump=space leaking into a toon whose set rebinds jump to
        Control_R). The fallback therefore inherits the default binding only
        when get_key_for_action is falsy (action missing/empty in this set).

        Sent key: TTR (and any non-CC game) gets the default (set 0)
        binding, so the toon's own settings.json is honoured. CC gets its
        canonical key: for movement the WASD that TTMT locks CC's prefs to
        (utils/cc_isolation.py), for other actions CC's default binding."""
        from utils import logical_actions, cc_isolation
        km = self.keymap_manager
        in_use = self._sets_in_use(toon_game)
        toon_action = km.get_action_in_set(toon_game, set_idx, key, in_use)
        if toon_action is None and set_idx != 0:
            default_action = km.get_action_in_set(toon_game, 0, key, in_use)
            if default_action is not None and default_action not in _MOVEMENT_ACTIONS \
                    and not km.get_key_for_action(toon_game, set_idx, default_action):
                toon_action = default_action
        if toon_action is None or not logical_actions.supports(toon_game, toon_action):
            return None, None
        out_key = None
        if toon_game == "cc":
            out_key = cc_isolation.canonical_to_ttmt_keysyms(
                cc_isolation.DEFAULT_CANONICAL).get(toon_action)
        if out_key is None:
            out_key = km.get_key_for_action(toon_game, 0, toon_action)
        if out_key is None:
            return None, None
        return toon_action, out_key

    def _passthru_for(self, toon_index: int) -> bool:
        """Whether the toon at `toon_index` is on passthru (no keyset)."""
        get = self.get_passthru
        if get is None:
            return False
        try:
            flags = get()
            return 0 <= toon_index < len(flags) and bool(flags[toon_index])
        except Exception:  # noqa: BLE001
            return False

    def _passthru_window(self, window_id) -> bool:
        if self.get_passthru is None:
            return False
        try:
            ids = [str(w) for w in self.window_manager.get_window_ids()]
        except Exception:  # noqa: BLE001
            return False
        return str(window_id) in ids and self._passthru_for(ids.index(str(window_id)))

    def _instant_action_for(self, toon_index: int) -> bool:
        """Whether the toon at `toon_index` has Instant action on."""
        get = self.get_instant_action
        if get is None:
            return False
        try:
            flags = get()
            return 0 <= toon_index < len(flags) and bool(flags[toon_index])
        except Exception:  # noqa: BLE001
            return False

    def _send_instant_tap(self, win, keysym: str, key: str) -> None:
        """One tap of `keysym` to `win`: keydown and keyup back to back (or
        INSTANT_ACTION_TAP_GAP_S apart)."""
        gap = INSTANT_ACTION_TAP_GAP_S
        if input_trace.ENABLED:
            _itrace("instant", f"tap target={win} "
                               f"gap_ms={gap * 1000:g}")
        if gap > 0:
            self._send_via_backend("keydown", win, keysym)
            time.sleep(gap)
            self._send_via_backend("keyup", win, keysym)
        else:
            self._send_via_backend("key", win, keysym)

    def _release_targets(self, entry, enabled, assignments):
        """Release movement, modifiers and actions where we pressed them.
        Focus, enabled windows and keysets can all change during a hold.
        Only an unrecorded press needs the current routing as a fallback."""
        if entry.kind is HoldKind.MOVEMENT:
            if self.global_chat_active and not self._fsm_draining:
                return ()
            if entry.sends is None:
                return self._send_logical_action_km(
                    "keyup", entry.key, enabled, assignments, plan_release=True)
        if entry.sends is not None:
            return entry.sends
        active = self.window_manager.get_active_window()
        keysym = self._resolve_keysym(entry.key)
        if not keysym:
            return ()
        return [(win, keysym) for on, win in zip(enabled, self.window_manager.get_window_ids())
                if on and win != active]

    def _dispatch_keyup_for_entry(self, entry, enabled, assignments, targets=None) -> None:
        """Pair a recorded send only if its window is still there
        and still has the same owner, including during a bulk drain."""
        if targets is None:
            targets = self._release_targets(entry, enabled, assignments)
        owners = dict(entry.owners)
        for win, keysym in targets:
            if entry.sends is not None and self._owner_changed(win, owners.get(str(win), 0)):
                after_delivery(self._say_not_released, entry.key, win)
                continue
            self._send_via_backend("keyup", win, keysym)

    # ── Whose window a key-up goes to ───────────────────────────────────────
    # A key-up is replayed to the windows its key-down went to (HeldKey.sends,
    # the focused passthrough record). A window can close while the key is
    # held, and on X11 a new game's window can take its id (the server hands
    # a freed id out again): a key-up to it then goes to a dead id (on
    # Windows that post failed and ended the input thread, case N, W1) or to
    # a window that never had the key-down. So the owner of each window is
    # read when the key-down goes out, and again before the key-up: no
    # key-up goes to a window that is gone or has a new owner. Read at the
    # send, this holds whatever the window scan has seen yet.

    def _window_owner(self, win):
        """The process that owns window ``win`` now, as the input backend
        reads it: None when the window no longer exists, 0 when it is there
        but the backend cannot tell (or has no way to read it)."""
        read = getattr(self._xlib, "window_owner", None)
        if read is None:
            return 0
        try:
            owner = read(str(win))
        except Exception:  # noqa: BLE001
            return 0
        return owner if owner is None or isinstance(owner, int) else 0

    def _owners_of(self, sends) -> dict:
        return {str(win): self._window_owner(win) for win in {w for w, _ in sends}}

    def _record_sends(self, key, sends, focus=None) -> None:
        sends = list(sends)
        self.holds.record_sends(key, sends, focus, self._owners_of(sends))

    def _owner_changed(self, win, recorded) -> bool:
        """True when a key-up must not go to ``win``: the window is gone, or
        another process owns it than the one its key-down went to."""
        now = self._window_owner(win)
        if now is None:
            return True
        return bool(recorded and now and now != recorded)

    def _say_not_released(self, key, win) -> None:
        if input_trace.ENABLED:
            _itrace("send", f"keyup target={win} SKIPPED: the window is gone "
                            "or has a new owner")
        if self.logging_enabled:
            self.input_log.emit(f"[Input] key released: no key-up to {win}, "
                                "the window is gone or another game's now")

    def _dispatch_keyup(self, key, enabled, assignments) -> bool:
        """Process a single keyup event.

        Returns True if the released key was BackSpace (so the caller can
        reset BackSpace repeat timing); False otherwise.

        Routes by HoldKind discriminator captured at acquire time, so chat
        state changes between keydown and keyup do not affect dispatch.
        """
        with self._hold_lock:
            entry = self.holds.release(key)
        if entry is None:
            self.bg_typing_held.discard(key)
            return False
        # MOVEMENT and ACTION log the release; MODIFIER does not (matches
        # pre-refactor behavior).
        if entry.kind in (HoldKind.MOVEMENT, HoldKind.ACTION):
            self._log_key("released")
        self._dispatch_keyup_for_entry(entry, enabled, assignments)
        return key == "BackSpace" and entry.kind == HoldKind.MOVEMENT

    def _send_modifier_to_bg(self, action, key, enabled, assignments, *, press=None):
        active = self.window_manager.get_active_window()
        keysym = self._resolve_keysym(key)
        if not keysym:
            return
        for on, win in zip(enabled, self.window_manager.get_window_ids()):
            if on and win != active:
                if action == "keyup":
                    self._send_via_backend("keyup", win, keysym)
                elif press is not None:
                    self._press_window(press, win, keysym)

    def _send_action_keydown_to_bg(self, key, enabled, assignments, *, press=None):
        if press is None:
            press = self._begin_hold(key, HoldKind.ACTION, time.monotonic())
        self._send_modifier_to_bg("keydown", key, enabled, assignments, press=press)

    def _send_action_keyup_to_bg(self, key, enabled, assignments):
        self._send_modifier_to_bg("keyup", key, enabled, assignments)

    def _release_drained(self, entry, enabled, assignments, targets):
        # A drain fully releases a withheld press, even if its physical
        # key-up never arrives. For a native press the focused game still
        # has the key, so keep its mark and focus for X11 grab takeover.
        try:
            self._dispatch_keyup_for_entry(entry, enabled, assignments, targets)
        finally:
            if self._press_withheld(entry.key):
                self._retire_press(entry.key)

    def _drain_kind(self, kind, enabled, assignments):
        self._drain_held(enabled, assignments, kind=kind)

    def _drain_all_held(self, enabled, assignments):
        self._drain_held(enabled, assignments)

    def _drain_held(self, enabled, assignments, *, kind=None, best_effort=False):
        """Prepare outside the lock. If a takeover changed a hold, its new
        send belongs in this drain too. Retry before removing anything."""
        while True:
            snapshot = self.holds.entries()
            plan = []
            for entry in snapshot:
                if kind is not None and entry.kind != kind:
                    continue
                try:
                    targets = self._release_targets(entry, enabled, assignments)
                except Exception as exc:
                    if not best_effort:
                        raise
                    self._note_router_error(exc)
                    targets = ()
                plan.append((entry, targets))
            routes = self._prepare_routes(win for _, pairs in plan for win, _ in pairs)
            with hold_delivery(self._hold_lock, _DrainRoutes(routes)):
                if self.holds.entries() != snapshot:
                    continue
                self._drain_count += 1
                if kind is None:
                    # Independent of release(): that operation itself may
                    # have failed and brought us to the error drain.
                    self.holds.drain()
                for entry, targets in plan:
                    if kind is not None and self.holds.release(entry.key) is not entry:
                        continue
                    try:
                        self._release_drained(entry, enabled, assignments, targets)
                    except Exception as exc:
                        if not best_effort:
                            raise
                        after_delivery(self._note_router_error, exc)
                return

    def _send_typing_to_bg(self, key, enabled, assignments, movement_keys=None,
                           only=None):
        """A typed key for the background toons. In a line (the gate in
        CAPTURE) it goes into the lines mirrored from the focused one that
        are still open, and nowhere else; ``only`` names the windows a line
        is opening in (the mirrored open)."""
        from utils.game_registry import GameRegistry
        from utils import logical_actions

        active_window = self.window_manager.get_active_window()
        if movement_keys is None:
            movement_keys = self._movement_keys()
        window_ids = self.window_manager.get_window_ids()
        registry = GameRegistry.instance()
        lines = self._line_targets(only)
        if lines is not None:
            with self._line_sends(lines):
                self._send_typing_to_windows(key, enabled, assignments, window_ids,
                                             active_window, registry, lines)
            return
        self._send_typing_to_windows(key, enabled, assignments, window_ids,
                                     active_window, registry, None)

    def _line_targets(self, only=None):
        """The windows a key typed in the focused line goes to: ``only`` when
        given, else (the gate in CAPTURE) the lines mirrored from the
        focused one that are open, else None (not a line's key)."""
        if only is not None:
            return {str(w) for w in only}
        if self._ledger is None or not self.global_chat_active:
            return None
        return set(self._ledger.mirrors_of(self._gate_window))

    def _send_typing_to_windows(self, key, enabled, assignments, window_ids,
                                active_window, registry, lines) -> None:
        for i, is_enabled in enumerate(enabled):
            if not is_enabled or i >= len(window_ids):
                continue
            win = window_ids[i]
            if win == active_window:
                continue
            if lines is not None and str(win) not in lines:
                continue

            toon_game = registry.get_game_for_window(str(win))
            set_idx = assignments[i] if i < len(assignments) else 0

            if self.keymap_manager and toon_game is not None:
                is_toon_movement_key = (
                    self.keymap_manager.get_action_in_set(
                        toon_game, set_idx, key, self._sets_in_use(toon_game)) is not None
                )
                # Movement-class keys ride the keydown path in _send_logical_action_km,
                # which produces native typed input in Panda3D chat anyway.
                if is_toon_movement_key and not self.global_chat_active:
                    continue

            if self.global_chat_active and not self._is_chat_allowed(i):
                continue
            if key in self.get_chat_block_list() and not self._is_chat_allowed(i):
                continue

            keysym = self._resolve_keysym(key)
            if not keysym:
                continue
            mods = self._active_modifiers()
            self._send_via_backend("key", win, keysym, mods if mods else None)

    def _send_backspace_to_background(self, enabled, assignments):
        active_window = self.window_manager.get_active_window()
        window_ids = self.window_manager.get_window_ids()
        lines = self._line_targets()
        if lines is not None:
            with self._line_sends(lines):
                self._send_backspace_to_windows(enabled, window_ids, active_window, lines)
            return
        self._send_backspace_to_windows(enabled, window_ids, active_window, None)

    def _send_backspace_to_windows(self, enabled, window_ids, active_window, lines) -> None:
        for i, is_enabled in enumerate(enabled):
            if not is_enabled or i >= len(window_ids):
                continue
            win = window_ids[i]
            if win == active_window:
                continue
            if lines is not None and str(win) not in lines:
                continue
            if not self._is_chat_allowed(i):
                # Backspace follows the same per-toon chat permission as the
                # typed-character path (_send_typing_to_bg). In focused_only the
                # effective list is all-False, so no background toon gets a
                # chat-editing key; a chat-blocked toon in any mode is likewise
                # skipped. Runs whenever Backspace is held, not only during
                # detected chat.
                continue
            self._send_via_backend("key", win, "BackSpace")

    # ── Chat gate FSM integration (TTMT_CHAT_FSM=1) ────────────────────────
    # The FSM (services/chat_fsm.py) is pure; these helpers execute its
    # decisions/transitions through the existing side-effect helpers so the
    # pinned contracts hold: drain-then-ungrab on capture entry, reinstall at
    # GRACE entry, close-key mirroring scoped to the boxes WE opened.

    def _fsm_ctx(self, movement_keys, full: bool = True) -> ChatCtx:
        """Per-event context. full=False (ticks/keyups, ~200Hz) skips the
        settings.json-backed chord/mode lookups the classifier only needs on
        keydowns — on_tick/on_keyup read bound_keys alone."""
        if not full:
            return ChatCtx(bound_keys=movement_keys,
                           focused_moves=self._fsm_focused_moves)
        game = self._foreground_game()
        chords = ChatCtx.__dataclass_fields__["open_chords"].default
        mode_b = False
        if game == "ttr":
            if self.get_chat_open_chords is not None:
                try:
                    resolved = tuple(self.get_chat_open_chords() or ())
                    if resolved:
                        chords = resolved
                except Exception:
                    pass
            try:
                mode_b = "a" in self.get_chat_block_list()
            except Exception:
                mode_b = False
        if self._chat_fsm.config.click_updown_demote:
            self._fsm_focused_moves = self._focused_updown()
        return ChatCtx(bound_keys=movement_keys, open_chords=chords, mode_b=mode_b,
                       focused_moves=self._fsm_focused_moves)

    def _focused_updown(self) -> frozenset:
        """Up and Down where the focused toon's own keyset walks with them
        (TTMT_CHAT_CLICK updown). Worked out at each keydown (the full
        context) and kept for the ticks and key-ups after it, so the ~200 Hz
        tick reads no keymap. Empty for a window outside the session."""
        if self.keymap_manager is None:
            return frozenset()
        try:
            from utils.game_registry import GameRegistry
            active = self.window_manager.get_active_window()
            window_ids = self.window_manager.get_window_ids()
            if active not in window_ids:
                return frozenset()
            i = window_ids.index(active)
            assignments = self._get_assignments(self.get_enabled_toons())
            set_idx = assignments[i] if i < len(assignments) else 0
            game = GameRegistry.instance().get_game_for_window(str(active)) or "ttr"
            return frozenset(k for k in ("Up", "Down")
                             if self._toon_binding(game, set_idx, k)[0] in UPDOWN_WALK)
        except Exception:  # noqa: BLE001
            return frozenset()

    def _fsm_apply_transitions(self, transitions, enabled, assignments,
                               pressed_key=None) -> None:
        _capture_states = (ChatState.CAPTURE, ChatState.CAPTURE_SOFT)
        for tr in transitions:
            if input_trace.ENABLED:
                _itrace("fsm", f"{tr.old.name}->{tr.new.name}")
            entering = tr.new in _capture_states and tr.old not in _capture_states
            leaving = tr.old in _capture_states and tr.new not in _capture_states
            if entering:
                self._ledger_enter(tr)
                # Pinned order: drain ALL held keys (movement, action AND
                # modifier holds — a held W at chat-open must stop the bg
                # toons), THEN ungrab so typing lands natively. The FSM state
                # already reads as captured here, so _fsm_draining lets the
                # drain keyups pass the routing gate.
                try:
                    self._strict_drain_active = True
                    self._fsm_draining = True
                    self._drain_all_held(enabled, assignments)
                except Exception as e:  # noqa: BLE001
                    print(f"[InputService] fsm capture-entry drain failed: {type(e).__name__}")
                finally:
                    self._fsm_draining = False
                    self._strict_drain_active = False
                self.chat_state_changed.emit(True)
                self._resync_grabs_for_input_capture(True)
            elif leaving:
                gate, self._gate_window = self._gate_window, None
                if tr.cause == "focus_away":
                    # The focus left the window: its line stays open there
                    # (the ledger keeps it, with its mirrors), nothing sent.
                    self.chat_state_changed.emit(False)
                    self._resync_grabs_for_input_capture(False)
                    continue
                # The line ends: its window's entry goes, and the lines the
                # app mirrored from it close, with the pressed chord/Escape
                # for the player's close, Escape for ttl/demote/focus/force.
                close_key = (pressed_key
                             if tr.cause in ("send", "close_empty", "escape")
                             and pressed_key is not None else "Escape")
                self._fsm_close_lines(gate, close_key)
                self.chat_state_changed.emit(False)
                self._resync_grabs_for_input_capture(False)
                if tr.cause in DEMOTE_CAUSES:
                    self._press_held_after_demote(enabled, assignments,
                                                  skip_key=pressed_key)
            elif tr.cause == "click_in_capture":
                # TTMT_CHAT_CLICK unmirror: a click inside a line the keyboard
                # opened (a whisper's reply, the chat button) may have made
                # it a line the others must not get; the capture goes on as
                # the focused toon's alone and the lines WE opened close.
                self._fsm_close_mirrors(self._gate_window, "Escape")
                if self._gate_window is not None:
                    self._ledger.make_soft(self._gate_window)

    def _press_held_after_demote(self, enabled, assignments, skip_key=None) -> None:
        """The chat gate demoted a capture (DEMOTE_CAUSES): the player is
        playing, not typing. Each key still down whose press the capture
        kept from the background toons (it went to the focused window
        alone) is pressed for them now, in each background window whose
        toon's keyset makes it a REPRESS_ACTIONS action, and held there
        until its key-up (recorded on the hold, which releases exactly
        what it pressed). The focused window already has the key natively;
        when its toon's keyset sends another key for it (WASD w goes out
        as the game's Up), the game took the native key as nothing, so
        that key is pressed there too, as a press in routing would have.
        skip_key: the key whose press caused the demote; the caller routes
        it as a fresh press."""
        if self.keymap_manager is None:
            return
        from utils.game_registry import GameRegistry
        registry = GameRegistry.instance()
        active = self.window_manager.get_active_window()
        window_ids = self.window_manager.get_window_ids()
        now = time.monotonic()
        movement_keys = None
        for key in list(self._fsm_seen_down):
            if key == skip_key or self.holds.contains(key):
                continue
            if self._key_phys_state(key) is False:
                continue
            if key in MODIFIER_KEYS and self._chat_fsm.config.soft_mods_nowhere:
                if movement_keys is None:
                    movement_keys = self._movement_keys()
                if key not in movement_keys:
                    # A plain modifier that a soft capture kept from every
                    # window (TTMT_CHAT_CLICK softmods), or one the capture's
                    # entry released there: routing holds it down in each
                    # background window, so it goes down there now and its
                    # key-up releases it. A bound one is a game control and
                    # goes by its action below. (Without softmods: as before.)
                    press = self._begin_hold(key, HoldKind.MODIFIER, now)
                    if press is not None:
                        self.bg_typing_held.discard(key)
                        self._send_modifier_to_bg("keydown", key, enabled, assignments, press=press)
                    continue
            targets, focus_out = set(), None
            for i, on in enumerate(enabled):
                if not on or i >= len(window_ids):
                    continue
                game = registry.get_game_for_window(str(window_ids[i])) or "ttr"
                set_idx = assignments[i] if i < len(assignments) else 0
                action, out = self._toon_binding(game, set_idx, key)
                if action not in REPRESS_ACTIONS:
                    continue
                if window_ids[i] != active:
                    targets.add(window_ids[i])
                elif out and out != key:
                    focus_out = self._resolve_keysym(out)
            if not targets and not focus_out:
                continue
            press = self._begin_hold(key, HoldKind.MOVEMENT, now)
            if press is None:
                continue
            # No longer a letter in a line: its key-up releases the hold.
            self.bg_typing_held.discard(key)
            self._line_typed.pop(key, None)
            self._send_logical_action_km("keydown", key, enabled, assignments,
                                         only_windows=targets, press=press)
            if focus_out:
                self._press_window(press, active, focus_out)
            if self.logging_enabled:
                self.input_log.emit(f"[Input] key pressed for the background toons: "
                                    "it was held when the chat capture was demoted")

    def _fsm_close_lines(self, gate, key: str) -> None:
        """The gate's line ended (closed by the player, demoted, the TTL, a
        reset): the window's entry goes, and the lines the app mirrored from
        it close (a mirrored line never outlives the line that opened it)."""
        self._fsm_close_mirrors(gate, key)
        if gate is not None:
            self._ledger.close(gate)
            self._said_line(gate, "closed")

    def _fsm_close_mirrors(self, gate, key: str) -> None:
        """Close the lines the app mirrored from ``gate``'s line with ``key``.
        A toon whose chat is off now (switched off, or put on passthru, while
        the line was open) gets Escape, never Enter: its part of the line is
        not said."""
        mirrors = self._ledger.close_mirrors_of(gate)
        if not mirrors:
            return
        allowed = set()
        if key != "Escape":
            window_ids = self.window_manager.get_window_ids()
            for i, wid in enumerate(window_ids):
                if self._is_chat_allowed(i):
                    allowed.add(str(wid))
        with self._line_sends(mirrors):
            for win in mirrors:
                close = key if win in allowed else "Escape"
                try:
                    self._send_via_backend("key", win, close)
                except Exception as e:  # noqa: BLE001
                    print(f"[InputService] fsm bg-chat close to {win} failed: {type(e).__name__}")
                self._said_line(win, "closed")

    def _fsm_mirror_open(self, open_key, enabled, assignments, movement_keys,
                         window_ids) -> None:
        """Mirror the open chord (or Mode B letter) to the chat-allowed bg
        toons and record a line open in each (the ledger): the scope for
        what is typed into it and for its close. A window whose own line is
        open already is left out: the chord would send that line."""
        active = self.window_manager.get_active_window()
        recipients = []
        for i, is_en in enumerate(enabled):
            if not is_en or i >= len(window_ids):
                continue
            win = window_ids[i]
            if win == active or self._ledger.is_open(win):
                continue
            if self._is_chat_allowed(i):
                recipients.append(str(win))
        if not recipients:
            return
        self._send_typing_to_bg(open_key, enabled, assignments, movement_keys,
                                only=recipients)
        now = time.monotonic()
        for win in recipients:
            if self._ledger.open(win, MIRROR, now, source=self._gate_window,
                                 owner=self._window_owner(win)) is not None:
                self._said_line(win, f"open (mirrored from {self._gate_window})")

    # ── the ledger: lines open per window ──────────────────────────────────

    def _listed(self, window) -> bool:
        try:
            return str(window) in {str(w) for w in self.window_manager.get_window_ids()}
        except Exception:  # noqa: BLE001
            return False

    @contextmanager
    def _line_sends(self, windows):
        """Sends made inside are a line's own (typed into it, its open or its
        close): they may reach those windows while their line is open."""
        tls = self._line_tls
        before = getattr(tls, "windows", frozenset())
        tls.windows = before | frozenset(str(w) for w in windows)
        try:
            yield
        finally:
            tls.windows = before

    def _said_line(self, window, what: str, journal: bool = False) -> None:
        """A line opened or closed (the log panel, the trace); ``journal``
        for the rare ones that explain a toon standing or freed, printed."""
        msg = f"[Input] chat line {what} in {window}"
        if journal:
            print(msg, flush=True)
        if input_trace.ENABLED:
            _itrace("ledger", f"{window}: {what}; open {self._ledger.snapshot()}")
        if self.logging_enabled:
            self.input_log.emit(msg)

    def _ledger_enter(self, tr) -> None:
        """The gate captures: its window is the focused one, and a line the
        player opened there is recorded (one coming back is there already)."""
        try:
            active = self.window_manager.get_active_window()
        except Exception:  # noqa: BLE001
            active = None
        self._gate_window = str(active) if active else OWN_WINDOW
        if tr.cause == "focus_back":
            return
        if not self._listed(self._gate_window):
            return              # the app's own window: no game line to keep
        soft = tr.new is ChatState.CAPTURE_SOFT
        if self._ledger.open(self._gate_window, SOFT if soft else KEYBOARD,
                             time.monotonic(), soft=soft,
                             owner=self._window_owner(self._gate_window)) is not None:
            self._said_line(self._gate_window, "open")

    def _ledger_current(self, window, entry) -> bool:
        """False (and the entry dropped) when another process has the window
        id now: an id that comes back on a new window starts clean."""
        if not entry.owner:
            return True
        owner = self._window_owner(window)
        if owner is None or (owner and owner != entry.owner):
            self._ledger_drop(entry, "its window is gone or another game has its id")
            return False
        return True

    def _ledger_drop(self, entry, why: str) -> None:
        """An entry whose window went: the lines mirrored from it close
        (Escape: nothing else would close them)."""
        self._ledger.close(entry.window)
        self._said_line(entry.window, f"forgotten ({why})", journal=True)
        self._fsm_close_mirrors(entry.window, "Escape")

    def _ledger_retain(self, listed=None) -> None:
        """(GUI thread, the window list changed.) A line dies with its
        window, and with its window's process: an id another game has now
        starts clean even when the list shows the id the whole time."""
        if self._ledger is None or not self._ledger:
            return
        if listed is None:
            try:
                listed = self.window_manager.get_window_ids()
            except Exception:  # noqa: BLE001
                return
        with self._gate_lock:
            for entry in self._ledger.retain(listed):
                self._said_line(entry.window, "forgotten (its window is gone)", journal=True)
                self._fsm_close_mirrors(entry.window, "Escape")
            for w in list(self._ledger.snapshot()):
                entry = self._ledger.get(w)
                if entry is not None:
                    self._ledger_current(w, entry)

    def _fsm_sync_gate(self, active) -> None:
        """The gate is in capture exactly when the focused window has a line
        open (the ledger). Called by the focus slot and on every pass of the
        run loop, so a focus move the slot missed or raced is put right
        within one pass. Leaving a window keeps its line; coming to one with
        a line open captures again."""
        if not self._fsm_enabled:
            return
        fsm = self._chat_fsm
        active = str(active) if active else OWN_WINDOW
        # One step at a time, each decided and applied under the gate lock
        # before the next is decided: leaving re-seeds the grabs through the
        # focus slot, which syncs again (re-entrant, same thread) and must
        # find the state whole.
        with self._gate_lock:
            gate = self._gate_window
            if fsm.in_capture and gate != active:
                keep = gate is not None and self._listed(gate)
                self._fsm_apply_sync(
                    fsm.on_focus_change_managed(time.monotonic(), keep=keep), active)
        with self._gate_lock:
            if not fsm.in_capture and self._ledger:
                entry = self._ledger.get(active)
                if entry is not None and self._ledger_current(active, entry):
                    self._fsm_apply_sync(
                        fsm.resume_capture(time.monotonic(), soft=entry.soft), active)

    def _fsm_apply_sync(self, trs, active) -> None:
        if not trs:
            return
        if input_trace.ENABLED:
            _itrace("fsm", f"gate follows the focus to {active}: "
                           f"{[t.new.name for t in trs]}")
        enabled = self.get_enabled_toons()
        self._fsm_apply_transitions(trs, enabled, self._get_assignments(enabled))

    def _line_blocks(self, action, win_id) -> bool:
        """Rule (b) of the ledger: a press or key for a background window
        whose chat line is open is kept from it unless it belongs to that
        line; it would type into the line. Key-ups always go."""
        ledger = self._ledger
        if ledger is None or not ledger or action == "keyup":
            return False
        w = str(win_id)
        entry = ledger.get(w)
        if entry is None or w in getattr(self._line_tls, "windows", ()):
            return False
        try:
            active = self.window_manager.get_active_window()
        except Exception:  # noqa: BLE001
            active = None
        if active is not None and str(active) == w:
            return False            # the focused window's line is the gate's
        if not self._ledger_current(w, entry):
            return False
        if not entry.said:
            entry.said = True
            msg = (f"[Input] {w}: its chat line is open, so its toon gets no keys "
                   "until the line closes there")
            print(msg, flush=True)
            if input_trace.ENABLED:
                _itrace("ledger", msg)
            if self.logging_enabled:
                self.input_log.emit(msg)
        return True

    def _note_typed_line(self, action, win_id, keysym) -> None:
        """Rule (f): a letter the router sends to a background TTR window
        with chat by typing on opens a line there (the game reads any letter
        as "open chat" then), so the ledger records it, and rule (b) keeps
        the next keys out of it until it closes."""
        ledger = self._ledger
        if ledger is None or action == "keyup":
            return
        if not (isinstance(keysym, str) and len(keysym) == 1 and keysym.isalpha()):
            return
        w = str(win_id)
        if w in getattr(self._line_tls, "windows", ()) or ledger.is_open(w):
            return
        try:
            active = self.window_manager.get_active_window()
            if active is not None and str(active) == w:
                return
            from utils.game_registry import GameRegistry
            if GameRegistry.instance().get_game_for_window(w) != "ttr":
                return
            if keysym.lower() not in self.get_chat_block_list():
                return
        except Exception:  # noqa: BLE001
            return
        if ledger.open(w, TYPED, time.monotonic(), owner=self._window_owner(w)) is not None:
            self._said_line(w, "open (chat by typing)")

    # ── the player's word on a line (the strip's menu, the hotkey) ────────────

    def chat_line_windows(self) -> frozenset:
        """The game windows the app believes have a chat line open."""
        return self._ledger.windows() if self._ledger is not None else frozenset()

    def chat_line_available(self) -> bool:
        """The player can say a line is open or not: the gate and its ledger
        are on (TTMT_CHAT_FSM) and the router runs."""
        return self._ledger is not None and bool(self.running)

    def set_chat_line(self, window, open_: bool) -> bool:
        """The player says whether ``window`` has a chat line open. Nothing
        is sent to that window. Open: its toon gets no routed keys (rule
        (b)); for the focused window the gate captures as for a line the
        mouse opened (nothing mirrored). Closed: the line's record goes,
        and the lines the app mirrored from it close with Escape, as at any
        close of that line. True when the belief changed."""
        if not self.chat_line_available() or not window:
            return False
        w = str(window)
        if not self._listed(w):
            return False
        try:
            active = self.window_manager.get_active_window()
        except Exception:  # noqa: BLE001
            active = None
        active = str(active) if active else None
        now = time.monotonic()
        with self._gate_lock:
            was = self._ledger.is_open(w)
            if bool(open_) == was:
                return False
            fsm = self._chat_fsm
            if w == active and (open_ or (fsm.in_capture and self._gate_window == w)):
                enabled = self.get_enabled_toons()
                self._fsm_apply_transitions(fsm.set_by_player(now, bool(open_)), enabled,
                                            self._get_assignments(enabled))
            if open_ and not self._ledger.is_open(w):
                self._ledger.open(w, SOFT, now, soft=True, owner=self._window_owner(w))
            elif not open_ and self._ledger.is_open(w):
                self._ledger.close(w)
                self._fsm_close_mirrors(w, "Escape")
        self._said_line(w, f"{'open' if open_ else 'closed'} (the player's word)",
                        journal=True)
        return True

    def toggle_chat_line(self) -> bool:
        """The hotkey: the focused game window's line, open or closed."""
        try:
            active = self.window_manager.get_active_window()
        except Exception:  # noqa: BLE001
            return False
        if not active or self._ledger is None:
            return False
        return self.set_chat_line(active, not self._ledger.is_open(active))

    def _fsm_close_ours(self) -> None:
        """The service stops: the lines the app opened (mirrored, or opened
        by a routed letter) close with Escape and the ledger empties; the
        player's own lines are left as they are."""
        if self._ledger is None:
            return
        with self._gate_lock:
            gone = self._ledger.clear()
            self._gate_window = None
        ours = [e.window for e in gone if e.how in OURS]
        with self._line_sends(ours):
            for win in ours:
                try:
                    self._send_via_backend("key", win, "Escape")
                except Exception as e:  # noqa: BLE001
                    print(f"[InputService] closing the chat line in {win} failed: {type(e).__name__}")

    def _fsm_handle_keydown(self, key, now, enabled, assignments,
                            movement_keys, window_ids):
        """FSM-mode keydown dispatch. Returns the decision (None for an OS
        autorepeat, which must not reset hold-duration tracking)."""
        if key in self._fsm_seen_down:
            self._fsm_repeat(key, enabled, assignments, movement_keys)
            return None
        self._fsm_seen_down.add(key)
        ctx = self._fsm_ctx(movement_keys)
        with self._gate_lock:
            dec = self._chat_fsm.on_keydown(key, now, ctx)
            if dec.transitions:
                self._fsm_apply_transitions(dec.transitions, enabled, assignments,
                                            pressed_key=key)
        if input_trace.ENABLED and dec.kind in (KeyClass.CHORD_OPEN, KeyClass.CHORD_SEND,
                                    KeyClass.CHORD_CLOSE, KeyClass.ESCAPE_CLEAR):
            _itrace("fsm", f"keydown state={self._chat_fsm.state.name}")

        # The focused game: a press the hook withheld from it reaches it by
        # the path FOCUSED_DELIVERY names for this verdict (ROUTER: in the
        # MOVEMENT branch below); a press it got natively, by none.
        if FOCUSED_DELIVERY[dec.kind] is AS_TYPED:
            self._deliver_as_typed(key)

        if dec.kind is KeyClass.MODIFIER:
            press = self._begin_hold(key, HoldKind.MODIFIER, now)
            if press is not None:
                self._send_modifier_to_bg("keydown", key, enabled, assignments, press=press)
        elif dec.kind is KeyClass.MOVEMENT:
            press = self._begin_hold(key, HoldKind.MOVEMENT, now)
            if press is not None:
                if self.logging_enabled:
                    self._log_key("pressed")
                self._send_logical_action_km("keydown", key, enabled, assignments, press=press)
        elif dec.kind is KeyClass.TYPING:
            if key not in self.bg_typing_held:
                self.bg_typing_held.add(key)
                self._send_typing_to_bg(key, enabled, assignments, movement_keys)
                if self.global_chat_active:
                    self._line_typed[key] = "typing"
        elif dec.kind is KeyClass.EDIT:
            # BackSpace. In a line its repeats are the keyboard's
            # (_fsm_repeat); outside one the run loop's timer repeats it.
            if self.holds.acquire(key, HoldKind.MOVEMENT, now):
                # Its sends are taps, which need no key-up: an empty record,
                # so the release sends none (re-translated, a BackSpace bound
                # to Perform Action sent every toon a key-up with no key-down).
                self._record_sends(key, [], self.window_manager.get_active_window())
                self._log_key("pressed")
                self._send_backspace_to_background(enabled, assignments)
                if self.global_chat_active:
                    self._line_typed[key] = "edit"
        elif dec.kind is KeyClass.CHORD_OPEN:
            self._log_key("pressed")
            self._fsm_mirror_open(dec.open_key or key, enabled, assignments,
                                  movement_keys, window_ids)
        elif dec.kind is KeyClass.SUPPRESS:
            # Kept from the others, not from the focused line: a withheld one
            # (a BackSpace that starts a capture under the X11 grab, which
            # takes every press) went to it as typed above.
            if key not in self.bg_typing_held:
                self.bg_typing_held.add(key)
        else:
            # CHORD_SEND / CHORD_CLOSE / ESCAPE_CLEAR: terminal — never fall
            # through to typing or ACTION broadcast (an unbound Escape must
            # not reach _send_action_keydown_to_bg). CHORD_CLOSE mirroring
            # already ran in the transition applier. ACTION handled here:
            if dec.kind is KeyClass.ACTION:
                press = self._begin_hold(key, HoldKind.ACTION, now)
                if press is not None:
                    self._log_key("pressed")
                    self._send_action_keydown_to_bg(key, enabled, assignments, press=press)
            elif key not in self.bg_typing_held:
                self.bg_typing_held.add(key)
        return dec

    def _fsm_repeat(self, key, enabled, assignments, movement_keys) -> None:
        """A repeat of a key still down, as the focused window gets it: on
        Windows and macOS the hook's "keyrepeat", on X11 a press that finds
        its release still buffered (the server repeats a key as a release and
        a press). It follows its press's decision, never the state now: a
        typeable key the focused game got as typed repeats there as typed,
        and one it got natively repeats there natively. While a line is
        open, a key whose press was typed into the background lines is
        posted to them once more, the way its press was: each line then
        gets exactly the presses and repeats the focused line got, whatever
        the keyboard's repeat delay and rate, and nothing else repeats them
        (the BackSpace timer runs only outside a line). Every other repeat
        does nothing here, as before."""
        # A typeable key the hook withheld and the focused game got as typed
        # repeats there as typed (BackSpace: its taps, below and in the
        # run loop's timer).
        stamp = self._delivery_stamp()
        sent = self._focused_passthrough_sent.get(key)
        if sent is not None and key != "BackSpace" and _typeable(key):
            try:
                self._commit_typed_down(key, sent, stamp)
            except Exception as e:  # noqa: BLE001
                print(f"[InputService] focused passthrough repeat failed: {type(e).__name__}")
        how = self._line_typed.get(key)
        if how is None or not self.global_chat_active:
            return
        if how == "typing":
            self._send_typing_to_bg(key, enabled, assignments, movement_keys)
        else:
            self._send_backspace_to_background(enabled, assignments)
            self._send_backspace_to_focused()

    def _fsm_handle_keyup(self, key, event_t, enabled, assignments,
                          movement_keys) -> None:
        """Evidence bookkeeping for a flushed keyup. event_t is the
        pending_keyups buffered_at time so tap measurements avoid the flush
        skew. The actual keyup routing stays with _dispatch_keyup."""
        self._fsm_seen_down.discard(key)
        self._line_typed.pop(key, None)
        ctx = self._fsm_ctx(movement_keys, full=False)
        with self._gate_lock:
            res = self._chat_fsm.on_keyup(key, event_t, ctx)
            if res.transitions:
                self._fsm_apply_transitions(res.transitions, enabled, assignments)

    def _fsm_tick(self, now, enabled, assignments, movement_keys) -> None:
        ctx = self._fsm_ctx(movement_keys, full=False)
        with self._gate_lock:
            res = self._chat_fsm.on_tick(now, ctx)
            if res.transitions:
                self._fsm_apply_transitions(res.transitions, enabled, assignments)

    def _fsm_route_cleanup(self) -> None:
        """Cleanup-branch / release_all_keys hook: force ROUTE. Idempotent
        and allocation-free when already ROUTE (the cleanup branch runs at
        ~100Hz).

        The lines stay as they are (the ledger keeps them, nothing is sent):
        the focus going outside the games, a text field of ours taking the
        keys, a suspension, a reroute or the strict toggle close no line in
        any game. When the focus is next on a window whose line is open, the
        gate captures again (_fsm_sync_gate). The service's stop closes the
        lines the app opened (_fsm_close_ours)."""
        if not self._fsm_enabled:
            return
        with self._gate_lock:
            trs = self._chat_fsm.force_route(time.monotonic())
            if trs:
                if input_trace.ENABLED:
                    _itrace("fsm", f"force_route from {trs[0].old.name} "
                                   f"(lines kept: {self._ledger.snapshot()})")
                self._gate_window = None
                self.chat_state_changed.emit(False)
        self._fsm_seen_down.clear()
        self._line_typed.clear()

    def _chat_click_stamp(self) -> str:
        """The [Input] line naming the click features in force
        (TTMT_CHAT_CLICK) and whether the mouse capture for them started:
        live validation of the click begins by confirming it. Starts the
        capture (run(), the service's own thread)."""
        src = self._chat_click_source
        if src is None:
            line = f"[Input] chat_click={self._chat_click_text}"
        else:
            self._click_pending.clear()
            self._chat_click_died_said = False
            started = src.start()
            line = (f"[Input] chat_click={self._chat_click_text} "
                    f"capture={'started' if started else 'FAILED (no clicks reach the gate)'}")
        self.chat_click_stamp = line
        return line

    def _fsm_drain_clicks(self, now, enabled, assignments) -> None:
        """TTMT_CHAT_CLICK: hand the gate each left click made in the focused
        managed game window (services/chat_click_source.py), once the focus
        change the click caused has reached the gate (_fsm_handle_focus_change
        has seen that window), so that change cannot undo what the click
        set. A click waits CLICK_FOCUS_WAIT_S for it, then is dropped: it
        was not in the focused game window (another app, a strip, a window
        that never took the focus). A press and release apart is a drag."""
        from services.chat_click_source import is_click, window_hit
        src = self._chat_click_source
        if src.died and not self._chat_click_died_said:
            self._chat_click_died_said = True
            msg = "[Input] chat_click capture died: no clicks reach the gate"
            print(msg, flush=True)
            self.input_log.emit(msg)
        while True:
            try:
                press, release, t = src.queue.get_nowait()
            except queue.Empty:
                break
            if is_click(press, release):
                self._click_pending.append([press, release, t, None, False])
        if not self._click_pending:
            return
        active = self.window_manager.get_active_window()
        active = str(active) if active else None
        managed = active is not None and active in {
            str(w) for w in self.window_manager.get_window_ids()}
        settled = self._fsm_prev_game_window in (None, active)
        while self._click_pending:
            item = self._click_pending[0]
            if now - item[2] > CLICK_FOCUS_WAIT_S:
                self._click_pending.pop(0)   # stale, or never in the focused game
                continue
            if not (managed and settled):
                return                  # wait: the focus may still be moving
            if item[3] != active:       # one hit test per focused window
                item[3] = active
                item[4] = window_hit(active, *item[1],
                                     geometry=self._window_geometry) is True
            if not item[4]:
                return
            self._click_pending.pop(0)
            with self._gate_lock:
                trs = self._chat_fsm.on_click(now)
                if input_trace.ENABLED:
                    _itrace("fsm", f"click win={active} at={item[1]} "
                                   f"state={self._chat_fsm.state.name}")
                if trs:
                    self._fsm_apply_transitions(trs, enabled, assignments)

    def _window_geometry(self, wid):
        try:
            return self.window_manager.get_window_geometry(wid)
        except Exception:  # noqa: BLE001
            return None

    def _fsm_handle_focus_change(self, window_id) -> None:
        """The focus moved to a game window: the gate follows it to that
        window's own line (see call site). Nothing is sent to the window the
        focus left: its line, if one is open, stays open there."""
        if not self._fsm_enabled:
            return
        try:
            from utils.game_registry import GameRegistry
            wid = str(window_id) if window_id else None
            is_game = bool(wid) and GameRegistry.instance().get_game_for_window(wid) is not None
        except Exception:
            return
        if is_game:
            self._fsm_sync_gate(wid)
            self._fsm_prev_game_window = wid

    def keep_alive_skip_window(self, win_id) -> bool:
        """Keep-alive must not type its key into an open chat box: skip the
        focused window during any capture, and any window whose line is open
        (the ledger). Fail-open by construction — no line, no skips."""
        try:
            wid = str(win_id)
            if self._ledger is not None and self._ledger.is_open(wid):
                return True
            if self.global_chat_active or self._phantom_active:
                active = self.window_manager.get_active_window()
                return active is not None and str(active) == wid
        except Exception:
            return False
        return False

    # ── Run loop ───────────────────────────────────────────────────────────

    # ── timing ──────────────────────────────────────────────────────────
    # A key the strict router withholds from the game is re-sent by this
    # loop, so whatever the loop waits is delay the player feels.
    #
    # 1. The loop used to sleep LOOP_TICK between passes and only then look
    #    at the queue: a press waited up to one tick (a "5 ms" sleep takes
    #    7.5 ms on macOS). It now waits ON the queue: a key ends the wait.
    # 2. A release used to be held AUTO_REPEAT_DEDUP_WINDOW everywhere, for
    #    X11 auto-repeat arriving as release + press pairs.
    #    - macOS and Windows repeat a held key as key-downs only (Windows:
    #      "a number of WM_KEYDOWN ... messages in a row", then a single
    #      WM_KEYUP; pynput's hook maps them one to one and our filter keeps
    #      that), so there a release goes out in the pass that reads it.
    #    - X11: an ordinary X client gets the pairs, the XRecord stream
    #      pynput reads carried none (measured, scripts/input_latency_x11.py).
    #      Either way the server can answer: a key-up reaches us after the
    #      server processed it, so XQueryKeymap reading the key UP means a
    #      real release, sent at once; DOWN means it was pressed again (a
    #      repeat's half), held and cancelled by its press as before, and
    #      read once more when the hold ends (never per pass). Unknown (no
    #      Xlib backend, a failed query) keeps the 15 ms hold.
    #
    # TTMT_INPUT_LEGACY_TIMING=1 puts both back, to measure one against the
    # other on the same build.
    @staticmethod
    def _legacy_timing() -> bool:
        return bool(os.environ.get("TTMT_INPUT_LEGACY_TIMING"))

    def _release_hold(self) -> float:
        """How long a key-up waits for a key-down that would make it an
        auto-repeat pair. Zero where auto-repeat never arrives as pairs."""
        if self._legacy_timing():
            return self.AUTO_REPEAT_DEDUP_WINDOW
        if sys.platform in ("darwin", "win32"):
            return 0.0
        return self.AUTO_REPEAT_DEDUP_WINDOW

    def _reads_release_state(self) -> bool:
        """Whether a key-up's key is read when the key-up is drained, so one
        that reads up goes out at once (X11 with a keymap to ask)."""
        return (self._release_hold() > 0 and not self._legacy_timing()
                and getattr(self._xlib, "key_physically_down", None) is not None)

    def _wait_for_key(self, event_queue, timeout: float) -> None:
        """Rest until the next pass is due, or until a key arrives."""
        waiters = getattr(event_queue, "not_empty", None)
        if waiters is None or self._legacy_timing():
            time.sleep(timeout)
            return
        with waiters:                       # the queue's own condition
            if not event_queue._qsize():
                waiters.wait(timeout)

    def _timing_stamp(self) -> str:
        if self._legacy_timing():
            return (f"[Input] timing=legacy poll={self.LOOP_TICK * 1000:g}ms "
                    f"release_hold={self.AUTO_REPEAT_DEDUP_WINDOW * 1000:g}ms")
        hold = f"release_hold={self._release_hold() * 1000:g}ms"
        if self._reads_release_state():
            hold += " unless the key reads up"
        return f"[Input] timing=wake-on-key tick={self.LOOP_TICK * 1000:g}ms {hold}"

    def _run_after(self, before: list, gen: int) -> None:
        """One router at a time. A stop that does not wait (ToonSession's
        refresh) followed by a start left the router before still in its
        pass, and `running` was True again when it came back to the top of
        its loop, so it went on beside the new one: two threads taking keys
        from one queue, and the old one's exit, which lets go of every held
        key, landing after the new one had begun. The new router waits here,
        off the window's thread, for every router before it to end (its exit
        included) before it does anything, and those leave at their next
        turn because their start is no longer the latest. One that has not
        ended within the stall bound is stuck: the new one does not run
        beside it but reports the router down (fail open, _router_failed);
        starting the toons again (recover_router) waits for it again."""
        me = threading.current_thread()
        deadline = time.monotonic() + self.ROUTER_STALL_S
        for thread in before:
            if thread is not me:
                thread.join(max(0.0, deadline - time.monotonic()))
        if any(thread.is_alive() for thread in before if thread is not me):
            self._router_failed("the key router before this one did not end")
            return
        if gen != self._router_gen or not self.running:
            return                          # stopped, or replaced, while waiting
        self.run(gen)

    def run(self, gen=None):
        self._apply_backend_setting()
        event_queue    = self.get_event_queue()
        release_hold   = self._release_hold()
        # Read each key-up's key when it is drained (X11): see "timing" above.
        # Without a backend the read is None, which keeps the hold.
        read_release   = release_hold > 0 and not self._legacy_timing()
        stamp = self._timing_stamp()
        print(stamp, flush=True)
        self.input_log.emit(stamp)
        stamp = self._chat_click_stamp()
        print(stamp, flush=True)
        self.input_log.emit(stamp)
        try:
            stamp = getattr(self._xlib, "lock_stamp", None)
            stamp = stamp() if callable(stamp) else None
        except Exception:
            stamp = None
        if isinstance(stamp, str):
            print(stamp, flush=True)
            self.input_log.emit(stamp)
        bs_press_time  = None
        bs_last_repeat = 0.0
        # key -> when its key-up was drained (held: not sent yet)
        pending_keyups: dict[str, float] = {}
        cleanup_was_active = False  # edge-trigger for cleanup-branch trace
        ours_said = False           # the line for a window of ours, once per stay

        if self._fsm_enabled:
            # Fresh service run starts from ROUTE (a restart must never
            # resurrect a stale capture), and the startup stamp is the
            # running-code proof: live validation BEGINS by confirming it.
            with self._gate_lock:
                self._chat_fsm.force_route(time.monotonic())
                self._ledger.clear()
                self._gate_window = None
            self._fsm_seen_down.clear()
            self._line_typed.clear()
            try:
                _ctx = self._fsm_ctx(frozenset())
                stamp = (f"[chat] ChatFSM ACTIVE v3 (bound modifiers route per-toon; client modifier twins) "
                         f"open_chords={len(_ctx.open_chords)} mode_b={_ctx.mode_b}")
            except Exception:
                stamp = "[chat] ChatFSM ACTIVE v3 (bound modifiers route per-toon; client modifier twins)"
            _itrace("chat", stamp)
            self.input_log.emit(stamp)
        # The ledger is part of the gate: TTMT_CHAT_FSM=0 turns both off.
        stamp = ("[Input] chat_ledger=on" if self._ledger is not None
                 else "[Input] chat_ledger=off (TTMT_CHAT_FSM=0)")
        print(stamp, flush=True)
        self.input_log.emit(stamp)
        print(OWN_WINDOW_STAMP, flush=True)
        self.input_log.emit(OWN_WINDOW_STAMP)
        print(WITHHELD_STAMP, flush=True)
        self.input_log.emit(WITHHELD_STAMP)
        if self._fsm_enabled:
            print(BOUND_BACKSPACE_STAMP, flush=True)
            self.input_log.emit(BOUND_BACKSPACE_STAMP)

        try:
            while self.running and (gen is None or gen == self._router_gen):
                try:
                    _, boundary = self._modifier_boundary
                    if boundary and not boundary.reached and boundary.full and event_queue.empty():
                        boundary.reached = True
                    if not self.should_send_input():
                        if not ours_said:
                            # Looked at on every pass, not only the first: the
                            # focus poll can see our window before Qt says the
                            # app is active.
                            ours_said = self._say_ours_in_front()
                        # Edge-triggered entry log only (this branch runs ~100Hz; never
                        # log per-iteration). Captures cached vs real X11 focus + the
                        # chat/intent/phantom state at the instant focus leaves.
                        if input_trace.ENABLED and not cleanup_was_active:
                            cached = self.window_manager.get_active_window()
                            try:
                                from utils import x11_discovery
                                real = x11_discovery.get_active_window_id()
                            except Exception:
                                real = "?"
                            _itrace("cleanup", f"ENTER cached_active={cached} real_active={real} "
                                    f"qsize={event_queue.qsize()} chat={self.global_chat_active} "
                                    f"intent={self._intended_ttr_strict} phantom={self._phantom_active}")
                        cleanup_was_active = True
                        discard_count = 0
                        while not event_queue.empty():
                            try:
                                item = key_events.take(event_queue)
                                discard_count += 1
                                if item[0] == "hotkey" and not self._line_open():
                                    # Not a letter in a line: the hotkey still
                                    # fires (the key went where the focus was).
                                    fire = item[1][2]
                                    if fire is not None:
                                        fire()
                            except queue.Empty:
                                break
                        if input_trace.ENABLED and discard_count:
                            _itrace("cleanup", f"discarded {discard_count} queued events")
                        self._focus_left_the_games()
                        pending_keyups.clear()
                        bs_press_time  = None
                        bs_last_repeat = 0.0
                        self._pass_finished()
                        self._stop_event.wait(0.01)
                        continue

                    if input_trace.ENABLED and cleanup_was_active:
                        _itrace("cleanup", f"EXIT (should_send_input True) "
                                f"active={self.window_manager.get_active_window()} "
                                f"chat={self.global_chat_active} intent={self._intended_ttr_strict}")
                    cleanup_was_active = False
                    ours_said = False

                    now            = time.monotonic()
                    enabled        = self.get_enabled_toons()
                    assignments    = self._get_assignments(enabled)
                    movement_keys  = self._movement_keys()

                    if not self._fsm_enabled:
                        # Legacy-only maintenance. The FSM owns its own TTL (and
                        # movement never refreshes it) via _fsm_tick below.

                        # Idle timeout — reset chat state if no typing for 15s
                        if (self.global_chat_active or self._phantom_active) and self._chat_last_activity > 0:
                            if now - self._chat_last_activity > self.CHAT_IDLE_TIMEOUT:
                                self._timeout_reset_chat(enabled, assignments)

                        # Phantom gate — clear stale phantom state if the gate has
                        # closed since activation (e.g. user toggled chat off on the
                        # last chat-enabled bg toon while phantom was suppressing).
                        if self._phantom_active and not self._phantom_gate_open():
                            self._phantom_reset()

                    window_ids = self.window_manager.get_window_ids()
                    if not window_ids:
                        self.window_manager.assign_windows()
                        window_ids = self.window_manager.get_window_ids()

                    self._run_focus_moves(enabled, assignments, window_ids)
                    self._run_grab_takeovers(enabled, assignments, window_ids)
                    if self._fsm_enabled:
                        self._fsm_sync_gate(self.window_manager.get_active_window())
                    self._run_seat_changes()

                    if self._chat_click_source is not None:
                        self._fsm_drain_clicks(now, enabled, assignments)

                    while not event_queue.empty():
                        try:
                            item = key_events.take(event_queue)
                        except queue.Empty:
                            break
                        parsed = key_events.read(item)
                        if parsed is None:
                            self._refuse_unmarked(item)
                            continue
                        action, key, withheld = parsed

                        if action == "hotkey":
                            # A typeable hotkey chord (HotkeyManager): a hotkey
                            # unless this key meets an open line, where it is a
                            # letter like any other.
                            key, first, fire = key
                            if not self._line_open():
                                if fire is not None:
                                    fire()
                                continue
                            action = "keydown" if first else "keyrepeat"

                        if key in MODIFIER_KEYS:
                            if action == "keyup":
                                self._mods_down.discard(key)
                            elif action == "keydown":
                                # A late repeat is not a fresh modifier press.
                                mods = self._mods_down
                                if self._in_current_focus() and self.should_send_input():
                                    mods.add(key)
                                elif input_trace.ENABLED:
                                    _itrace("focus", "modifier down ignored outside current game focus")
                        # A new press: the hook's decision for it holds for
                        # its repeats and its key-up (X11 repeats come as a
                        # buffered key-up and a key-down: the dedup below).
                        fresh = action == "keydown" and key not in pending_keyups

                        if action == "keyrepeat":
                            if not self._repeat_continues_a_press(key):
                                continue
                            action = "keydown"

                        # Auto-repeat dedup: pynput delivers X11 auto-repeat as
                        # KeyRelease+KeyPress pairs (XKB DetectableAutoRepeat is
                        # off by default). Buffer each keyup; if a matching keydown
                        # arrives within AUTO_REPEAT_DEDUP_WINDOW, drop both halves
                        # (the key is still logically held). If no matching keydown
                        # arrives in time, flush the keyup as a real release in the
                        # post-drain block below. The grabber does this for grabbed
                        # keys at the X level; this is the equivalent for keys that
                        # reach InputService via pynput. Where the key's state can
                        # be read (X11), a key-up whose key already reads up is a
                        # real release and goes out at once, never held.
                        if action == "keydown" and key in pending_keyups:
                            del pending_keyups[key]
                            if input_trace.ENABLED:
                                _itrace("chat", "keydown DEDUPED (treated as autorepeat)")
                            if self._fsm_enabled:
                                self._fsm_repeat(key, enabled, assignments, movement_keys)
                            continue
                        if action == "keyup":
                            if not read_release:
                                pending_keyups[key] = now
                                continue
                            phys = self._key_phys_state(key)
                            if input_trace.ENABLED:
                                _itrace("flush", f"keyup phys_on_drain={phys} "
                                                 f"-> {'dispatch' if phys is False else 'hold'}")
                            if phys is False:
                                # The key is up: a real release. Send it now.
                                pending_keyups.pop(key, None)
                                if self._release_key(key, now, enabled, assignments,
                                                     movement_keys):
                                    bs_press_time  = None
                                    bs_last_repeat = 0.0
                                continue
                            pending_keyups[key] = now
                            continue

                        if action == "keydown":
                            if fresh:
                                self._press_marks[key] = withheld
                                # The same FIFO boundary as typed modifiers:
                                # a delayed down from before the return is old.
                                if self._in_current_focus():
                                    self._prior_focus_presses.discard(key)
                                else:
                                    self._prior_focus_presses.add(key)
                                self._press_focus[key] = str(
                                    self.window_manager.get_active_window() or "")

                            if self._fsm_enabled:
                                dec = self._fsm_handle_keydown(
                                    key, now, enabled, assignments,
                                    movement_keys, window_ids)
                                if (dec is not None and key == "BackSpace"
                                        and dec.kind is KeyClass.EDIT
                                        and key not in self._line_typed):
                                    bs_press_time  = now
                                    bs_last_repeat = 0.0
                                continue

                            # When keymap is active, movement keys take priority over
                            # modifiers — e.g. Control_L as jump, Alt_L as book.
                            # BUT when chat is active, modifier keys (e.g. Shift_L mapped
                            # to "map") must act as modifiers so shifted typing works.
                            is_movement = key in movement_keys
                            is_modifier = key in MODIFIER_KEYS and (
                                not is_movement or self.global_chat_active or self._phantom_active
                            )
                            if is_modifier:
                                is_movement = False

                            # Focused-toon passthrough: deliver every key to the
                            # focused TTR window via the reliable pynput path, EXCEPT
                            # (a) the movement-as-movement case _send_logical_action_km
                            # already delivers, and (b) BackSpace (handled as key-taps
                            # with repeat in its own branch). Verbatim; gated inside
                            # the helper so it no-ops when strict is off.
                            if key != "BackSpace" and not (
                                is_movement and not self.global_chat_active
                                and not self._phantom_active
                            ):
                                self._send_passthrough_to_focused(key)

                            if is_modifier:
                                press = self._begin_hold(key, HoldKind.MODIFIER, now)
                                if press is not None:
                                    self._send_modifier_to_bg("keydown", key, enabled, assignments, press=press)

                            elif is_movement:
                                press = self._begin_hold(key, HoldKind.MOVEMENT, now)
                                if press is not None:
                                    if self.logging_enabled:
                                        self._log_key("pressed")
                                    if input_trace.ENABLED:
                                        _route = ("phantom-suppress" if self._phantom_active
                                                  else "typing-broadcast" if self.global_chat_active
                                                  else "movement-route")
                                        _itrace("movement", f"keydown route={_route} "
                                                f"active={self.window_manager.get_active_window()} "
                                                f"chat={self.global_chat_active} phantom={self._phantom_active} "
                                                f"strict_active={self._strict_ttr_active()}")
                                    if self._phantom_active:
                                        # Stealth chat — suppress movement to bg toons
                                        self._chat_last_activity = now
                                    else:
                                        self._send_logical_action_km(
                                            "keydown", key, enabled, assignments, press=press)
                                        # When global chat is active, movement keys (including space)
                                        # are suppressed natively, so we must broadcast them via typing.
                                        if self.global_chat_active:
                                            self._chat_last_activity = now
                                            self._send_typing_to_bg(key, enabled, assignments, movement_keys)

                            elif key == "BackSpace":
                                if self.holds.acquire(key, HoldKind.MOVEMENT, now):
                                    self._log_key("pressed")
                                    bs_press_time  = now
                                    bs_last_repeat = 0.0
                                    if self._phantom_active:
                                        self._chat_last_activity = now
                                    else:
                                        self._send_backspace_to_background(enabled, assignments)
                                        self._send_backspace_to_focused()

                            elif key == "Return":
                                if key not in self.bg_typing_held:
                                    self.bg_typing_held.add(key)
                                    self._log_key("pressed")
                                    if input_trace.ENABLED:
                                        _itrace("chat", f"chat chord dispatch phantom={self._phantom_active} "
                                                        f"chat={self.global_chat_active}")
                                    if self._phantom_active:
                                        # Whisper send detected — don't toggle chat on bg toons
                                        self._phantom_reset()
                                    else:
                                        self._set_chat_active(not self.global_chat_active, cause="return")
                                        self._chat_last_activity = now if self.global_chat_active else 0.0
                                        if self.global_chat_active:
                                            # Chat just opened. Release any in-game keys the user
                                            # is still holding so they do not stick on bg toons.
                                            self._drain_kind(HoldKind.ACTION, enabled, assignments)
                                        for i in range(min(len(assignments), len(enabled))):
                                            if i < len(window_ids) and enabled[i]:
                                                if not self._is_chat_allowed(i):
                                                    pass
                                                elif i in self.chat_active:
                                                    self.chat_active.discard(i)
                                                else:
                                                    self.chat_active.add(i)
                                        self._send_typing_to_bg(key, enabled, assignments, movement_keys)

                            elif key == "Escape":
                                if key not in self.bg_typing_held:
                                    self.bg_typing_held.add(key)
                                    self._log_key("pressed")
                                    if input_trace.ENABLED:
                                        _itrace("chat", f"chat chord dispatch phantom={self._phantom_active} "
                                                        f"chat={self.global_chat_active}")
                                    was_chatting = self.global_chat_active
                                    self._set_chat_active(False, cause="escape")
                                    self.chat_active.clear()
                                    self._phantom_reset()
                                    if was_chatting:
                                        self._send_typing_to_bg(key, enabled, assignments, movement_keys)

                            else:
                                if self._phantom_active:
                                    # Stealth chat — suppress forwarding (chat is open in spirit)
                                    if key not in self.bg_typing_held:
                                        self.bg_typing_held.add(key)
                                        self._chat_last_activity = now
                                elif self.global_chat_active:
                                    # Chat open — tap each character through typing path
                                    if key not in self.bg_typing_held:
                                        self.bg_typing_held.add(key)
                                        self._chat_last_activity = now
                                        self._send_typing_to_bg(key, enabled, assignments, movement_keys)
                                elif len(key) == 1 and key.isprintable():
                                    # Possible whisper reply (3 printable chars with no chat open).
                                    # Gated by _phantom_gate_open(): when no chat-enabled bg toon
                                    # exists, phantom serves no purpose and is skipped entirely.
                                    if key not in self.bg_typing_held:
                                        self.bg_typing_held.add(key)
                                        if self._phantom_gate_open():
                                            self._phantom_char_count += 1
                                            if self._phantom_char_count >= 3:
                                                # NOTE: _phantom_active is set before draining here
                                                # (unlike chat-open, where global_chat_active must
                                                # be False during the drain). Safe because
                                                # _send_logical_action_km has no _phantom_active
                                                # early-return guard; if one is ever added, the
                                                # drain must move above this assignment.
                                                self._phantom_active = True
                                                self._chat_last_activity = now
                                                if self.logging_enabled:
                                                    self.input_log.emit("[Input] Whisper reply detected; input suppressed")
                                                # Drain held movement before ungrabs so no toon
                                                # is left walking while whisper mode is active.
                                                try:
                                                    self._strict_drain_active = True
                                                    self._drain_all_held(enabled, assignments)
                                                except Exception as _e:  # noqa: BLE001
                                                    print(f"[InputService] phantom-open drain failed: {type(_e).__name__}")
                                                finally:
                                                    self._strict_drain_active = False
                                                self._resync_grabs_for_input_capture(True)
                                            else:
                                                self._send_typing_to_bg(key, enabled, assignments, movement_keys)
                                        else:
                                            self._phantom_char_count = 0
                                            self._send_typing_to_bg(key, enabled, assignments, movement_keys)
                                else:
                                    # In-game non-printable key (Delete, F-keys, numpad, etc.)
                                    # Hold for as long as the user holds it so TTR's action-key
                                    # duration replicates on background toons.
                                    press = self._begin_hold(key, HoldKind.ACTION, now)
                                    if press is not None:
                                        self._log_key("pressed")
                                        self._send_action_keydown_to_bg(key, enabled, assignments, press=press)

                    # Flush keyups that have been buffered past the auto-repeat
                    # window. These look like real releases — no matching keydown
                    # arrived in time — BUT X11 has one more ambiguity the timer
                    # can't catch: when two keys are held, only the most-recent one
                    # auto-repeats, and releasing the OTHER key ends that repeat with
                    # a final, UNPAIRED release. That unpaired release waits out the
                    # window and would stop a still-held toon. So before treating a
                    # buffered keyup as real, confirm the key is actually physically
                    # up. If it is still held (positive XQueryKeymap), it's an
                    # auto-repeat artifact — drop it; the genuine release will buffer
                    # and flush later. Unknown/non-X paths fall back to time-based.
                    # A key-up that read "down" when it was drained is read AGAIN
                    # here, as every held key-up always was: a first reading that
                    # was wrong for a moment can delay a release by the hold, it
                    # can never drop one. Dropping needs the key down at both
                    # readings, which is the rule from before the early read.
                    for stale_key, buffered_at in list(pending_keyups.items()):
                        if now - buffered_at >= release_hold:
                            del pending_keyups[stale_key]
                            _phys = self._key_phys_state(stale_key)
                            if input_trace.ENABLED:
                                _itrace("flush", f"keyup phys={_phys} "
                                                 f"-> {'DROP(held)' if _phys is True else 'dispatch'}")
                            if _phys is True:
                                continue
                            if self._release_key(stale_key, buffered_at, enabled,
                                                 assignments, movement_keys):
                                bs_press_time  = None
                                bs_last_repeat = 0.0

                    if self._fsm_enabled:
                        self._fsm_tick(now, enabled, assignments, movement_keys)

                    if bs_press_time is not None and self.holds.contains("BackSpace") and not self._phantom_active:
                        held_for = now - bs_press_time
                        if held_for >= self.BACKSPACE_REPEAT_DELAY:
                            if now - bs_last_repeat >= self.BACKSPACE_REPEAT_INTERVAL:
                                bs_last_repeat = now
                                self._send_backspace_to_background(enabled, assignments)
                                self._send_backspace_to_focused()

                    self._pass_finished()
                    self._wait_for_key(event_queue, self.LOOP_TICK)
                except Exception as e:  # noqa: BLE001
                    # One pass failed (case N, W1: a send raised and ended the
                    # thread). Say where, once per place; release every key
                    # the router holds down; go on with the next pass. A pass
                    # that fails every time never marks the loop as turned,
                    # so the watch reports the router down (_watch_router).
                    self._note_router_error(e)
                    bs_press_time  = None
                    bs_last_repeat = 0.0
                    self._release_after_error()
                    if time.monotonic() - self._loop_turned_at > self.ROUTER_STALL_S:
                        # Not one failed dispatch but a fault that fails every
                        # pass: the router ends, and a router that has ended
                        # withholds nothing (_router_down reads the thread).
                        # Left looping, it ran forever where nothing reads the
                        # watch's report, and a process that never stopped it
                        # could not exit (the thread is not a daemon).
                        print(f"[Input] no pass of the key router has finished for "
                              f"{self.ROUTER_STALL_S:.0f} s, each one failed: it stops",
                              flush=True)
                        break
                    self._stop_event.wait(0.01)
        finally:
            try:
                if self._chat_click_source is not None:
                    self._chat_click_source.stop()
            except Exception as e:  # noqa: BLE001
                self._note_router_error(e)
            try:
                self.release_all_keys()
            except Exception as e:  # noqa: BLE001
                self._note_router_error(e)
            try:
                self._fsm_close_ours()
            except Exception as e:  # noqa: BLE001
                self._note_router_error(e)

    def _release_key(self, key, at, enabled, assignments, movement_keys) -> bool:
        """Send a real release on. True when it ended a routed hold (the
        BackSpace repeat stops). It follows its press's decision (the mark,
        dropped after it)."""
        try:
            if self._fsm_enabled:
                # Evidence bookkeeping. `at` is the event time (avoids the flush
                # skew on tap measurements); routing stays with the dispatch below.
                self._fsm_handle_keyup(key, at, enabled, assignments, movement_keys)
            self._release_focused_passthrough(key)
            return bool(self._dispatch_keyup(key, enabled, assignments))
        finally:
            self._retire_press(key)

    def _retire_press(self, key):
        self._press_marks.pop(key, None)
        self._press_focus.pop(key, None)
        self._prior_focus_presses.discard(key)

    def _refuse_unmarked(self, item) -> None:
        """A queued item without the hook's decision for its press is not
        routed (services/key_events): said once per kind."""
        kind = item[0] if isinstance(item, tuple) and item else type(item).__name__
        if kind not in ("keydown", "keyup", "repeat", "hotkey"):
            kind = "unknown"
        if kind in self._unmarked_said:
            return
        self._unmarked_said.add(kind)
        # The kind only: the key is the player's (the key trace is theirs alone).
        print(f"[Input] a key event without the hook's decision was not routed ({kind})",
              flush=True)

    def _line_open(self) -> bool:
        """The app believes a chat line is open in the focused game (the
        chat gate in CAPTURE or CAPTURE_SOFT; the legacy flags without it)."""
        return bool(self.global_chat_active or self._phantom_active)

    def routes_hotkeys(self) -> bool:
        """True while the run loop takes the key queue in order: HotkeyManager
        then hands it the typeable hotkey chords (chat_fsm.chord_types)."""
        thread = self.thread
        return bool(self.running and thread is not None and thread.is_alive()
                    and self._router_failure is None)

    def _text_focused(self) -> bool:
        tf = getattr(self, "_text_focus", None)
        return bool(tf is not None and tf.active)

    def should_send_input(self):
        """Keys are routed only while a listed game window has the focus.

        A window of MultiTool's in front (the launchpad, the classic window,
        a site window, a dialog) routes nothing and withholds nothing, text
        field or not: the player chose that a key pressed in MultiTool's own
        window moves no toon. Until then Windows and macOS routed every key
        typed there to every toon (the frontmost process was ours), and
        Linux did when the window id the window manager read at its start
        (the one saved by the previous session) matched the new window.
        Strips and docked panels never take the focus, so the game under
        them keeps it; a text field in one is the text focus gate's. Another
        program in front, or nothing, routes nothing as before. Hotkeys are
        not keys routed: they still fire (the cleanup branch fires a
        typeable chord the hook handed over)."""
        if self._text_focused():
            # A text field of ours has the keys: what is typed there is the
            # player's (a password, a name), never the toons'. The run loop
            # then takes its cleanup branch: held keys are let go, queued
            # keys discarded.
            return False
        active = self.window_manager.get_active_window()
        return bool(active) and active in self.window_manager.get_window_ids()

    def _say_ours_in_front(self) -> None:
        """(Router thread, in the cleanup branch.) One line when the reason
        is a window of ours with the focus, so the player's log says why no
        toon moved. True once said."""
        tf = getattr(self, "_text_focus", None)
        if tf is None or not getattr(tf, "app_active", False) or tf.active:
            return False
        msg = "[Input] a window of MultiTool's has the focus: nothing is routed"
        print(msg, flush=True)
        if self.logging_enabled:
            self.input_log.emit(msg)
        return True

    def _foreground_game(self) -> str | None:
        from utils.game_registry import GameRegistry
        wid = self.window_manager.get_active_window()
        game = None
        if wid:
            game = GameRegistry.instance().get_game_for_window(str(wid))
        if game is not None:
            self._last_known_foreground_game = game
        return self._last_known_foreground_game

    def _resolve_logical_action(self, pressed_key: str) -> str | None:
        if self.keymap_manager is None:
            return None
        game = self._foreground_game()
        if game is None:
            return None
        default_set = self.keymap_manager.get_default(game)
        from utils import logical_actions
        for action in logical_actions.actions_for(game):
            if default_set.get(action) == pressed_key:
                return action
        return None

    def _active_modifiers(self):
        seen = set()
        mods = []
        for key in self.holds.keys_by_kind(HoldKind.MODIFIER):
            prefix = MODIFIER_PREFIX.get(key)
            if prefix and prefix not in seen:
                seen.add(prefix)
                mods.append(prefix)
        return mods

    def _is_chat_allowed(self, toon_index):
        if self.get_chat_enabled is None:
            return True
        chat_enabled = self.get_chat_enabled()
        return toon_index < len(chat_enabled) and chat_enabled[toon_index]

    def _is_chat_active(self, toon_index):
        return toon_index in self.chat_active

    def _focused_toon_tag(self):
        active_wid = self.window_manager.get_active_window()
        for i, wid in enumerate(self.window_manager.get_window_ids()):
            if wid == active_wid:
                return f" [Toon {i + 1}]"
        return ""

    def _log_key(self, state):
        if not self.logging_enabled:
            return
        tag = self._focused_toon_tag()
        self.input_log.emit(f"[Input]{tag} key {state}")

    def _resync_grabs_for_input_capture(self, capturing: bool) -> None:
        """A focused TTR window under route_all has its movement keys suppressed
        from native delivery. When the game needs native typing (chat box,
        whisper/stealth), ungrab so keystrokes land; reinstall when it ends.
        Callers MUST drain held movement (with _strict_drain_active set) before
        invoking with capturing=True, so no toon is left walking.
        No-op without a grabber or where TTR strict is unsupported."""
        if (self._key_grabber is None
                or not self._ttr_strict_supported()
                or not self._intended_ttr_strict):
            if input_trace.ENABLED:
                _itrace("chat", f"resync capturing={capturing} GATED "
                                f"(grabber={self._key_grabber is not None} "
                                f"supported={self._ttr_strict_supported()} "
                                f"intended_strict={self._intended_ttr_strict})")
            return
        try:
            if capturing:
                if input_trace.ENABLED:
                    _itrace("chat", "resync -> uninstall_grabs (capture on)")
                self._key_grabber.uninstall_grabs()
            else:
                seed = self.window_manager.get_active_window()
                if input_trace.ENABLED:
                    _itrace("chat", f"resync -> reinstall via focus seed={seed}")
                self._on_active_window_changed_for_grabber(seed or "")
        except Exception as e:  # noqa: BLE001
            print(f"[InputService] capture grab resync failed: {type(e).__name__}")

    def _set_chat_active(self, active: bool, cause: str = ""):
        """Set global_chat_active and emit signal on change."""
        if input_trace.ENABLED:
            _itrace("chat", f"set_chat_active({active}) cur={self.global_chat_active} "
                            f"phantom={self._phantom_active} intended_strict={self._intended_ttr_strict}")
        if self.global_chat_active != active:
            if active:
                try:
                    self._strict_drain_active = True
                    enabled = self.get_enabled_toons()
                    self._drain_all_held(enabled, self._get_assignments(enabled))
                except Exception as e:  # noqa: BLE001
                    print(f"[InputService] chat-open drain failed: {type(e).__name__}")
                finally:
                    self._strict_drain_active = False
            self.global_chat_active = active
            self.chat_state_changed.emit(active)
            if self.logging_enabled:
                self.input_log.emit(f"[Input] Chat broadcast {'activated' if active else 'deactivated'}")
            if active:
                self._resync_grabs_for_input_capture(True)
            elif not self._phantom_active:
                # Don't reinstall grabs while phantom capture is still live.
                # release_all_keys() calls _set_chat_active(False) THEN
                # _phantom_reset(), so phantom hasn't been cleared yet here;
                # _phantom_reset() will reinstall once it clears.
                self._resync_grabs_for_input_capture(False)
            elif input_trace.ENABLED:
                _itrace("chat", "set_chat_active(False) skipped resync (phantom active)")

    def _phantom_gate_open(self) -> bool:
        """Return True iff phantom suppression has a purpose given the
        current per-toon chat-enable state.

        Phantom protects bg toons from accidentally receiving whisper-reply
        text. If no enabled bg toon has chat enabled, the protection is moot:
        chat block-list entries (Return, Escape, and letters when TTR has
        chat-by-typing on) are already filtered out by _send_typing_to_bg.

        Foreground toon is excluded because its chat state does not affect
        what gets broadcast to other toons.
        """
        # Hard gate: phantom suppression runs ONLY in the per_toon (manual)
        # mode. In every other mode (focused_only / all_toons / keyset_dynamic)
        # the whisper-reply detector is off regardless of per-toon chat state.
        # get_chat_handling_mode returns canonical values; legacy callers that
        # pass get_chat_handling_mode=None keep the manual-equivalent path so
        # existing test fixtures are unaffected.
        from utils.settings_keys import CHAT_HANDLING_PER_TOON
        if self.get_chat_handling_mode is not None:
            if self.get_chat_handling_mode() != CHAT_HANDLING_PER_TOON:
                return False
        enabled = self.get_enabled_toons()
        if not enabled:
            return False
        chat = self.get_chat_enabled() if self.get_chat_enabled else [True] * len(enabled)
        window_ids = self.window_manager.get_window_ids()
        active_window = self.window_manager.get_active_window()
        for i, is_enabled in enumerate(enabled):
            if not is_enabled or i >= len(window_ids):
                continue
            if window_ids[i] == active_window:
                continue
            if i < len(chat) and chat[i]:
                return True
        return False

    def _phantom_reset(self):
        """Reset phantom (stealth whisper) detection state."""
        if input_trace.ENABLED and self._phantom_active:
            _itrace("chat", "phantom_reset (was active)")
        self._phantom_char_count = 0
        self._phantom_active = False
        self._chat_last_activity = 0.0
        # Reinstall grabs if neither phantom nor chat is active; if chat is
        # still active _set_chat_active(False) will handle the reinstall.
        if not self.global_chat_active:
            self._resync_grabs_for_input_capture(False)

    def _timeout_reset_chat(self, enabled, assignments):
        """Idle timeout fired — send Escape to bg toons to close any open chat, then reset."""
        if self.logging_enabled:
            self.input_log.emit("[Input] Chat idle timeout; resetting chat state")
        # Defensive: in case any action key was somehow held during chat,
        # release it now. Normal flow drains on chat-open so this is empty.
        self._drain_kind(HoldKind.ACTION, enabled, assignments)
        if self.global_chat_active:
            active_window = self.window_manager.get_active_window()
            window_ids = self.window_manager.get_window_ids()
            for i, is_enabled in enumerate(enabled):
                if not is_enabled or i >= len(window_ids):
                    continue
                win = window_ids[i]
                if win != active_window:
                    self._send_via_backend("key", win, "Escape")
        self._set_chat_active(False, cause="timeout")
        self.chat_active.clear()
        self._phantom_reset()

    def _resolve_keysym(self, key):
        """Fix #8: O(1) lookup. Delegates to the module-level _resolve_keysym
        so instance call sites and registry tests share one implementation."""
        return _resolve_keysym(key)

    def _key_phys_state(self, key):
        """Raw tri-state physical check (True held / False up / None unknown)
        via the Xlib backend's XQueryKeymap. None when no backend / unmappable
        / failure."""
        backend = self._xlib
        probe = getattr(backend, "key_physically_down", None)
        if probe is None:
            return None
        keysym = self._resolve_keysym(key) or key
        try:
            return probe(keysym)
        except Exception:
            return None

    def _key_still_physically_down(self, key) -> bool:
        """True ONLY when we can positively confirm (via XQueryKeymap on the
        Xlib backend) that `key` is still physically held. Returns False for
        every other case — no Xlib backend (Windows / xdotool), an unmappable
        key, or any query failure — so the caller falls back to the existing
        time-based release handling and behavior is unchanged off Linux/Xlib.
        Used to drop unpaired auto-repeat releases of a still-held co-key."""
        return self._key_phys_state(key) is True

    def _cc_window_ids(self) -> list:
        """Return the subset of managed windows that are CC windows.

        The wine bridge's helper only knows about CC windows in its
        prefix; passing the full window list (which may include TTR
        windows in mixed layouts) makes cross_check_sort_order's length
        comparison fail and forces a fallback to the xlib backend that
        Wine ignores. This helper provides the CC-only subset the bridge
        expects. Left-to-right sort order is preserved because the
        original list is already sorted that way by
        WindowManager.assign_windows.

        Known limitation: when multiple CC installs are running from
        different Wine prefixes (rare), the filter still returns all CC
        windows across prefixes. The per-prefix helper would then see a
        length mismatch. Out of scope for this fix; addressing it would
        require per-window prefix resolution at the routing layer.
        """
        try:
            from utils.game_registry import GameRegistry
            registry = GameRegistry.instance()
        except Exception:
            return []
        return [
            str(w) for w in self.window_manager.get_window_ids()
            if registry.get_game_for_window(str(w)) == "cc"
        ]

    def _prepare_routes(self, windows):
        """Resolve games and start a Wine helper before taking the hold lock.
        The protected path can issue one request to an existing helper."""
        routes = {}
        if sys.platform == "linux":
            for win in dict.fromkeys(windows):
                try:
                    from utils.game_registry import GameRegistry
                    if GameRegistry.instance().get_game_for_window(str(win)) == "cc":
                        from utils import wine_input_bridge
                        routes[win] = wine_input_bridge.prepare_window(str(win), self._cc_window_ids())
                except Exception as exc:
                    if self.logging_enabled:
                        self.input_log.emit(f"[Input] Wine bridge unavailable; falling back ({type(exc).__name__})")
        return routes

    def _trace_send(self, action, win, keysym, modifiers):
        # The only diagnostic that may name a key. Even a successful
        # backend call can be a cleanup release after routing stopped.
        # Check after delivery, outside both the hold and backend locks.
        try:
            if (not self.running or self._routing_suspended or self._router_down()
                    or self._chord_capture_state.is_active() or self._text_focused()):
                return
            active = self.window_manager.get_active_window()
            listed = self.window_manager.get_window_ids()
            if not active or active not in listed or win not in listed:
                return
        except Exception:
            return
        _itrace("send", f"action={action} target={win} active={active} "
                        f"keysym={keysym} mods={modifiers}")

    def _send_via_backend(self, action: str, win_id: str, keysym: str, modifiers: list = None):
        """Route a synthetic key event through the active backend: the
        platform backend (Xlib / Win32 / MacOS), dropped-with-notice when that
        backend failed to initialize or is unavailable (win32/darwin have no
        fallback), or the Linux user's explicit xdotool backend.

        Every synthetic key goes through here, so the chat ledger's two
        rules hold for all of them: a press for a background window whose
        line is open is kept from it unless it is that line's own (b), and a
        letter that opens a line by chat by typing is recorded (f)."""
        routes = prepared_routes()
        if routes is None and self._ledger is not None:
            if self._line_blocks(action, win_id):
                if input_trace.ENABLED:
                    _itrace("send", f"KEPT (its chat line is open) action={action} "
                                    f"target={win_id}")
                return
            self._note_typed_line(action, win_id, keysym)
        if sys.platform == "linux":
            try:
                if routes is not None:
                    target = routes.get(win_id)
                    if target is not None:
                        if action == "keyup" and isinstance(routes, _DrainRoutes):
                            if routes.release(win_id, keysym):
                                return
                        else:
                            bridge, index, active = target
                            op = "up" if action == "keyup" else "down"
                            if bridge.send_prepared(op, index, keysym, active):
                                if input_trace.ENABLED:
                                    after_delivery(self._trace_send, action, win_id, keysym, modifiers)
                                return
                else:
                    from utils.game_registry import GameRegistry
                    if GameRegistry.instance().get_game_for_window(str(win_id)) == "cc":
                        from utils import wine_input_bridge
                        if wine_input_bridge.send_to_window(
                                str(win_id), self._cc_window_ids(), action, keysym, modifiers):
                            if input_trace.ENABLED:
                                after_delivery(self._trace_send, action, win_id, keysym, modifiers)
                            return
            except Exception as e:
                if self.logging_enabled:
                    after_delivery(self.input_log.emit,
                                   f"[Input] Wine bridge unavailable; falling back ({type(e).__name__})")

        success = True
        # A send that raises is a send that failed: reported, and the next
        # one is tried, so one window cannot stop a drain half way (case N,
        # W1: the key-ups after the failing one never went out).
        try:
            if self._xlib:
                # A key-down or key-up with modifiers: a key sent as typed
                # (_deliver_as_typed), its modifiers down at that moment.
                if action == "keydown":
                    success = (self._xlib.send_keydown(win_id, keysym, modifiers=modifiers)
                               if modifiers else self._xlib.send_keydown(win_id, keysym))
                elif action == "keyup":
                    success = (self._xlib.send_keyup(win_id, keysym, modifiers=modifiers)
                               if modifiers else self._xlib.send_keyup(win_id, keysym))
                elif action == "key":
                    success = self._xlib.send_key(win_id, keysym, modifiers)
            elif self._xlib_backend_failed or sys.platform != "linux":
                # The requested backend failed to initialize, OR this is darwin/win32
                # which have no xdotool fallback. NEVER silently emulate via
                # xdotool/XTEST here: XTEST re-triggers the Wayland input-control
                # portal the app deliberately avoids and can leave a stuck
                # auto-repeating key. Drop the event and surface once.
                if input_trace.ENABLED:
                    after_delivery(_itrace, "send", f"DROP (xlib unavailable) action={action} "
                                    f"target={win_id}")
                if not self._xlib_unavailable_logged:
                    self._xlib_unavailable_logged = True
                    after_delivery(print, "[InputService] input backend unavailable; dropping synthetic input")
                    if self.logging_enabled:
                        after_delivery(self.input_log.emit,
                            "[Input] Input delivery unavailable; key input is being skipped."
                        )
                return
            else:
                # User explicitly selected the xdotool backend (intended; the
                # settings UI warns about the Wayland portal on GNOME).
                after_delivery(self._send_xdotool, action, win_id, keysym, modifiers,
                               self._drain_count if routes is not None else None)
                return
        except Exception as e:  # noqa: BLE001
            after_delivery(self._note_router_error, e)
            success = False

        if not success:
            after_delivery(self.window_manager.assign_windows)
        elif input_trace.ENABLED:
            after_delivery(self._trace_send, action, win_id, keysym, modifiers)

    def _send_xdotool(self, action, win_id, keysym, modifiers, checked_at):
        """A subprocess can wait indefinitely. Run it outside the lock and
        repair a down overtaken by a drain, even if that drain sent up first."""
        try:
            if action == "key" and modifiers:
                keysym = "+".join(modifiers + [keysym])
            ok = self._safe_run(["xdotool", action, "--window", win_id, keysym])
            if ok and input_trace.ENABLED:
                self._trace_send(action, win_id, keysym, modifiers)
            if ok and action == "keydown" and checked_at is not None:
                with self._hold_lock:
                    # A drain of unrelated keys (e.g. focused typing)
                    # must not stop a walk that still owns this send.
                    pair = (win_id, keysym)
                    drained = (self._drain_count != checked_at
                               and pair not in self._focused_passthrough_sent.values()
                               and not any(pair in (h.sends or ()) for h in self.holds.entries()))
                if drained:
                    ok = self._safe_run(["xdotool", "keyup", "--window", win_id, keysym])
        except Exception as exc:
            self._note_router_error(exc)
            ok = False
        if not ok:
            self.window_manager.assign_windows()

    def _safe_run(self, cmd):
        try:
            subprocess.run(cmd, check=True, stderr=subprocess.DEVNULL)
            return True
        except subprocess.CalledProcessError:
            return False

    def _on_chord_capture_edge(self, active: bool) -> None:
        """chord_capture_state listener (GUI thread, capture begin/end).

        Begin: full drain via release_all_keys - held synthetic keys are
        released NOW, while their delivery paths still exist; the capture
        gates (tap pass-through, router keydown drop, provider ignore) then
        own the keyboard until the capture ends. End needs no reinstall:
        the gates read the flag live and nothing was torn down."""
        if not active:
            _itrace("capture", "chord-capture holiday END")
            return
        try:
            self.release_all_keys()
        except Exception as e:  # noqa: BLE001 - capture must start regardless
            print(f"[InputService] chord-capture drain error: {e}")
        _itrace("capture", "chord-capture holiday BEGIN (release_all)")

    def release_all_keys(self):
        assignments = self._get_assignments(self.get_enabled_toons())
        enabled = self.get_enabled_toons()

        # Drain via _drain_all_held; for MOVEMENT keys this routes through
        # _send_logical_action_km which early-returns when global_chat_active
        # is True. Intentional: if chat is active, in-game keydowns were
        # never dispatched to bg toons, so the matching keyups must not be
        # either (see docs/superpowers/specs/2026-05-26-held-key-registry-design.md).
        self._drain_all_held(enabled, assignments)

        self.bg_typing_held.clear()
        self.chat_active.clear()
        # FSM orphan guard BEFORE the legacy resets (which are property-safe
        # no-ops afterwards): a mirrored bg box must not outlive the service
        # run that opened it.
        self._fsm_route_cleanup()
        self._set_chat_active(False, cause="release_all")
        self._phantom_reset()
        self._drain_focused_passthrough()

    def send_keep_alive_to_window(self, win_id, key, modifiers=None):
        """Send a single keep-alive keypress to a specific window."""
        keysym = self._resolve_keysym(key) or key
        if modifiers:
            self._send_via_backend("key", win_id, keysym, modifiers)
        else:
            self._send_via_backend("keydown", win_id, keysym)
            time.sleep(0.05)
            self._send_via_backend("keyup", win_id, keysym)


def _passthrough_keysyms_for_canonical(canonical: str) -> tuple[str, ...]:
    """Keys to recognize as passthrough while the grabber's active
    grab is in effect (so the focused window keeps responding to them).

    The set covers: the canonical movement keyset, modifiers, common
    action keys mapped by CC defaults, letters used by CC bindings
    (q, e for gags/tasks), digits, space/Tab/Return/Escape/Backspace.

    This is intentionally broad. The cost of recognizing an extra key
    is just a dict entry and a synthetic bridge send when it fires;
    the cost of MISSING a key is the focused toon losing that input
    while an arrow is held.
    """
    canonical_keys = tuple(
        _canonical_keys_for(canonical)
    )
    letters = tuple("abcdefghijklmnopqrstuvwxyz")
    digits = tuple("0123456789")
    return canonical_keys + PASSTHROUGH_KEYSYMS + letters + digits


def _canonical_keys_for(canonical: str) -> tuple[str, ...]:
    if canonical == "wasd":
        return ("w", "a", "s", "d")
    if canonical == "arrows":
        return ("Up", "Down", "Left", "Right")
    return ()
