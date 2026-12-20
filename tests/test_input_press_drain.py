"""Held keys and hook decisions when routing stops or a text field gets focus."""
import sys
import threading
import time
from types import SimpleNamespace

import pytest

from tests.test_hotkey_manager_darwin import FakeQuartz, _event
from tests.test_win32_bound_key_delivery import WM_KEYDOWN, WM_KEYUP, _Rig


class Keyboard(_Rig):
    """Real hook callbacks and router, with a step between router passes."""

    def __init__(self, monkeypatch, tmp_path, platform):
        super().__init__(monkeypatch, tmp_path, setup=lambda km: None,
                         assignments=[0, 0], active="t1")
        monkeypatch.setattr(sys, "platform", platform)
        self.svc._text_focus = SimpleNamespace(active=False)
        self.hk._win_foreground_elsewhere = lambda: False
        self.hk._clock = lambda: 1.0
        self.quartz = FakeQuartz()
        self.hk._quartz_for_intercept = lambda: self.quartz
        self.hk.listener._handle_message = lambda _, kind, *_args: self.callback(
            kind == self.quartz.kCGEventKeyDown)
        self.hk._wrap_darwin_messages(self.hk.listener)
        self.finished = threading.Event()
        self.resume = threading.Event()
        self.svc._pass_finished = self.pause

    def pause(self):
        self.finished.set()
        self.resume.wait()
        self.resume.clear()

    def step(self):
        self.finished.clear()
        self.resume.set()
        assert self.finished.wait(5)
        assert self.q.empty()

    def typing(self, active):
        self.hk.overlay_typing = active
        self.svc.set_routing_suspended(active)
        self.svc._text_focus.active = active

    def callback(self, down):
        callback = self.hk.on_global_key_press if down else self.hk.on_global_key_release
        callback(SimpleNamespace(name="up", char=None))

    def withheld(self, down, repeat=False):
        if sys.platform == "win32":
            if self._hook(WM_KEYDOWN if down else WM_KEYUP, "Up"):
                return True
            self.callback(down)
            return False
        kind = self.quartz.kCGEventKeyDown if down else self.quartz.kCGEventKeyUp
        event = _event(keycode=0x7E, target_pid=101, autorepeat=int(repeat))
        self.hk.listener._handle_message(None, kind, event, None, False)
        result = self.hk._darwin_intercept(kind, event)
        assert result is None or result is event
        return result is None

    def assert_released(self):
        assert not self.hk._win_held
        assert not self.hk._suppressed_down
        assert len(self.svc.holds) == 0
        assert not self.svc._press_marks
        assert not self.svc._press_focus


@pytest.fixture(params=["win32", "darwin"])
def keyboard(request, monkeypatch, tmp_path):
    k = Keyboard(monkeypatch, tmp_path, request.param)
    k.svc.running = True
    thread = threading.Thread(target=k.svc.run, daemon=True)
    thread.start()
    try:
        assert k.finished.wait(5)
        yield k
    finally:
        k.svc.running = False
        k.resume.set()
        thread.join(5)
        assert not thread.is_alive()


def test_release_in_chat_after_withheld_press(keyboard):
    k = keyboard
    assert k.withheld(True)
    k.step()
    downs = [("keydown", w, "Up") for w in k.windows]
    assert sorted(k.sent) == downs
    k.typing(True)
    drained = downs + [("keyup", w, "Up") for w in k.windows]
    assert sorted(k.sent) == drained
    assert k.withheld(False)
    k.step()
    k.typing(False)
    k.step()
    assert sorted(k.sent) == drained
    k.assert_released()


def test_text_focus_drain_keeps_native_press_without_hold(keyboard):
    k = keyboard
    assert k.withheld(True)
    k.step()
    k.svc._press_marks["Left"] = False
    k.svc._press_focus["Left"] = "t1"
    k.svc._text_focus.active = True
    k.step()
    assert len(k.svc.holds) == 0
    assert k.svc._press_marks == {"Left": False}
    assert k.svc._press_focus == {"Left": "t1"}
    assert sorted(k.sent) == [(action, w, "Up") for action in ("keydown", "keyup")
                              for w in k.windows]


def test_suspension_before_physical_release_or_listener_stop(keyboard):
    k = keyboard
    assert k.withheld(True)
    k.step()
    k.svc.set_routing_suspended(True)
    assert not k.svc._press_marks and not k.svc._press_focus
    k.svc.set_routing_suspended(False)
    assert k.withheld(True, repeat=True)
    k.step()
    assert k.withheld(False)
    k.step()
    k.assert_released()
    assert sorted(k.sent) == [(action, w, "Up") for action in ("keydown", "keyup")
                              for w in k.windows]


def test_kind_drain_retires_only_released_entries(monkeypatch, tmp_path):
    from utils.held_key_registry import HoldKind

    k = Keyboard(monkeypatch, tmp_path, "win32")
    svc = k.svc
    for key, kind in (("Up", HoldKind.MOVEMENT), ("Delete", HoldKind.ACTION)):
        svc.holds.acquire(key, kind, 1.0)
        svc._press_marks[key] = True
        svc._press_focus[key] = "t1"
    svc._drain_kind(HoldKind.ACTION, [True, True], [0, 0])
    assert svc._press_marks == {"Up": True}
    assert svc._press_focus == {"Up": "t1"}
    assert svc.holds.contains("Up") and not svc.holds.contains("Delete")


def test_alt_released_away_cannot_modify_a_later_typed_key(keyboard):
    from tests.key_event_helpers import put

    k = keyboard
    typed = []
    k.svc._send_via_backend = lambda action, win, key, modifiers=None: typed.append(
        (action, win, key, tuple(modifiers or ())))
    put(k.q, "keydown", "Alt_L", False)
    k.step()
    assert k.svc._typed_modifiers() == ["Alt_L"]
    k.active = "other"
    put(k.q, "keyup", "Alt_L", False)
    k.step()
    assert not k.svc._typed_modifiers()
    k.active = "t1"
    put(k.q, "keyrepeat", "Alt_L", False)
    put(k.q, "keydown", "q", True)
    k.step()
    assert ("keydown", "t1", "q", ()) in typed
    assert not k.svc._typed_modifiers()


def test_focus_signal_clears_modifiers_even_between_passes(keyboard):
    k = keyboard
    k.svc._mods_down.add("Shift_R")
    k.svc._on_active_window_changed_for_grabber("t2")
    assert k.svc._typed_modifiers() == ["Shift_R"]
    k.svc._on_active_window_changed_for_grabber("other")
    assert not k.svc._typed_modifiers()


@pytest.mark.parametrize("already_routed", [False, True])
def test_alt_released_away_before_router_can_take_a_cleanup_pass(keyboard, already_routed):
    from tests.key_event_helpers import put

    k = keyboard
    put(k.q, "keydown", "Alt_L", False)
    if already_routed:
        k.step()
    k.active = "other"
    k.svc._on_active_window_changed_for_grabber(k.active)
    # No Alt-up: the listener stopped while the player was away.
    k.active = "t1"
    k.svc._on_active_window_changed_for_grabber(k.active)
    put(k.q, "keydown", "Shift_R", False)
    k.step()
    assert k.svc._typed_modifiers() == ["Shift_R"]


def test_modifier_held_through_a_focus_gap_needs_a_new_press(keyboard):
    from tests.key_event_helpers import put

    k = keyboard
    put(k.q, "keydown", "Alt_L", False)
    k.step()
    for k.active in ("other", "t1"):
        k.svc._on_active_window_changed_for_grabber(k.active)
    put(k.q, "keyrepeat", "Alt_L", False)
    k.step()
    assert not k.svc._typed_modifiers()
    put(k.q, "keyup", "Alt_L", False)
    k.step()
    put(k.q, "keydown", "Alt_L", False)
    k.step()
    assert k.svc._typed_modifiers() == ["Alt_L"]


def test_only_the_last_focus_marker_permits_modifiers(keyboard):
    from tests.key_event_helpers import put

    k = keyboard
    for key in ("Alt_L", "Control_L"):
        put(k.q, "keydown", key, False)
        for k.active in ("other", "t1"):
            k.svc._on_active_window_changed_for_grabber(k.active)
    put(k.q, "keydown", "Shift_L", False)
    k.step()
    assert k.svc._typed_modifiers() == ["Shift_L"]


def test_full_queue_cannot_lose_the_modifier_boundary(keyboard):
    from tests.key_event_helpers import put

    k = keyboard
    k.q.maxsize = 1
    put(k.q, "keydown", "Alt_L", False)
    for k.active in ("other", "t1"):
        k.svc._on_active_window_changed_for_grabber(k.active)
    k.step()
    assert not k.svc._typed_modifiers()
    k.step()  # the router has seen the queue empty
    put(k.q, "keydown", "Shift_R", False)
    k.step()
    assert k.svc._typed_modifiers() == ["Shift_R"]


@pytest.mark.parametrize("refresh", ["session", "tab", "discard"])
def test_refresh_before_a_router_pass_reaches_the_focus_marker(keyboard, monkeypatch, refresh):
    from unittest.mock import MagicMock

    from services import toon_session
    from tabs.multitoon import _tab
    from tests.key_event_helpers import put

    k = keyboard
    for k.active in ("other", "t1"):
        k.svc._on_active_window_changed_for_grabber(k.active)
    assert not k.q.empty()
    if refresh == "discard":
        k.svc._discard_queued_keys()
    else:
        mod = toon_session if refresh == "session" else _tab
        monkeypatch.setattr(mod, "invalidate_port_to_wid_cache", lambda: None)
        monkeypatch.setattr(mod, "clear_stale_names", lambda _: None)
        target = MagicMock()
        target._refresh_is_coalesced.return_value = False
        target._key_event_queue = target.key_event_queue = k.q
        if refresh == "session":
            toon_session.ToonSession.refresh(target)
        else:
            _tab.MultitoonTab.manual_refresh(target)
    assert k.q.empty()
    typed = []
    k.svc._send_via_backend = lambda action, win, key, modifiers=None: typed.append(
        (action, win, key, tuple(modifiers or ())))
    put(k.q, "keydown", "Shift_L", False)
    put(k.q, "keydown", "q", True)
    k.step()
    assert ("keydown", "t1", "q", ("Shift_L",)) in typed


def test_focus_returns_during_the_routers_check_of_an_old_alt_down(keyboard, monkeypatch):
    from tests.key_event_helpers import put

    k = keyboard
    sent = []
    k.svc._send_via_backend = lambda action, win, key, modifiers=None: sent.append(
        (action, win, key, tuple(modifiers or ())))
    put(k.q, "keydown", "Alt_L", False)
    k.active = "other"
    k.svc._modifier_focus(k.active)
    k.active = "t1"  # the poll sees the return before its signal is handled

    # Force the return just after the router has fetched the old marker.
    state = vars(k.svc).pop("_modifier_boundary")
    switched = False

    def read(svc):
        nonlocal switched
        previous = state
        if not switched and sys._getframe(1).f_code.co_name == "_in_current_focus":
            switched = True
            svc._modifier_focus(k.active)
        return previous

    def write(svc, value):
        nonlocal state
        state = value

    monkeypatch.setattr(type(k.svc), "_modifier_boundary", property(read, write), raising=False)
    k.step()
    assert switched
    assert not k.svc._typed_modifiers()
    put(k.q, "keydown", "Shift_L", False)
    put(k.q, "keydown", "q", True)
    k.step()
    assert ("keydown", "t1", "q", ("Shift_L",)) in sent


def test_paused_router_ignores_modifier_queued_before_suspension(keyboard):
    from tests.key_event_helpers import put

    k = keyboard
    put(k.q, "keydown", "Control_L", False)
    k.svc.set_routing_suspended(True)
    k.svc._modifier_focus("t1")
    k.svc.set_routing_suspended(False)
    put(k.q, "keydown", "Shift_L", False)
    k.step()
    assert k.svc._typed_modifiers() == ["Shift_L"]


@pytest.mark.parametrize("platform", ["win32", "darwin", "linux"])
@pytest.mark.parametrize("same_owner", [True, False])
@pytest.mark.parametrize("key, name, code", [("Shift_L", "shift_l", 0x38), ("Insert", "insert", 0x72)])
def test_focus_move_releases_shift_and_actions_in_the_windows_we_pressed(
        monkeypatch, tmp_path, platform, same_owner, key, name, code):
    """Press in t1, move to t2 and release. Only t2 and t3 got our down."""
    from services import key_events
    from utils.held_key_registry import HoldKind

    k = Keyboard(monkeypatch, tmp_path, platform)
    k.km.update_set_key("ttr", 0, "map", "m")  # plain Shift, not a game control
    k.windows.append("t3")
    k.assignments.append(0)
    k.svc.get_enabled_toons = lambda: [True] * 3
    k.svc._on_active_window_changed_for_grabber(k.active)
    if platform == "linux":
        from utils.x11_movement_grabber import MovementKeyGrabber
        k.hk._withheld_now = MovementKeyGrabber().withholds_now
    owners = {"t1": 1, "t2": 2, "t3": 3}
    k.svc._window_owner = owners.get

    def feed(down):
        callback = k.hk.on_global_key_press if down else k.hk.on_global_key_release
        physical = SimpleNamespace(name=name, char=None)
        if platform == "darwin":
            q = k.quartz
            kind = (q.kCGEventFlagsChanged if key == "Shift_L" else
                    q.kCGEventKeyDown if down else q.kCGEventKeyUp)
            event = _event(keycode=code, target_pid=101)
            listener = SimpleNamespace(_handle_message=lambda *_: callback(physical))
            k.hk._wrap_darwin_messages(listener)
            listener._handle_message(None, kind, event, None, False)
            assert k.hk._darwin_intercept(kind, event) is event
        else:
            if platform == "win32":
                assert not k._hook(WM_KEYDOWN if down else WM_KEYUP, key)
            callback(physical)
        assert key_events.take(k.q) == ("keydown" if down else "keyup", key, False)

    feed(True)
    k.svc._press_marks[key] = False
    k.svc._fsm_handle_keydown(key, time.monotonic(), *k._args(), k.windows)
    kind = HoldKind.MODIFIER if key == "Shift_L" else HoldKind.ACTION
    assert k.svc.holds.get(key).kind is kind
    downs = [("keydown", w, key) for w in ("t2", "t3")]
    assert k.sent == downs
    k.active = "t2"
    k.svc._on_active_window_changed_for_grabber(k.active)
    k.svc._run_focus_moves(*k._args()[:2], k.windows)
    if not same_owner:
        owners["t3"] = 4  # a new game reused the old window id
    feed(False)
    k.svc._release_key(key, time.monotonic(), *k._args())
    expected = ("t2", "t3") if same_owner else ("t2",)
    assert k.sent == downs + [("keyup", w, key) for w in expected]
    assert not k.svc.holds.contains(key)
