"""A press the keyboard hook withheld reaches the focused game by exactly one
path, or is eaten on purpose; a press the hook let through is never sent
there again (I1, slice 2).

The hook decides once per press and the decision rides with the press
(services/key_events). The router keeps it for the press's repeats and
key-up (_press_marks) and never works it out again from the grabs, the
focus or the chat gate as they are later. FOCUSED_DELIVERY names the path
for each chat-gate verdict.
"""
import ast
import queue
import time
from pathlib import Path

import pytest

import services.input_service as input_service
from services import key_events
from services.chat_fsm import KeyClass, KeyDecision
from services.input_service import AS_TYPED, FOCUSED_DELIVERY, ROUTER, WITHHELD_STAMP
from tests import test_input_service_instant_action as T
from tests.key_event_helpers import events, mark, put


# ── the table ──────────────────────────────────────────────────────────────

def test_every_verdict_has_an_answer():
    """A new verdict without one fails here (and at import)."""
    assert set(FOCUSED_DELIVERY) == set(KeyClass)
    assert FOCUSED_DELIVERY[KeyClass.MOVEMENT] is ROUTER
    assert {v for k, v in FOCUSED_DELIVERY.items() if k is not KeyClass.MOVEMENT} == {AS_TYPED}


# ── one key per verdict, withheld or not ───────────────────────────────────

# The harness's set 0 moves with the arrows (Perform Action on Delete).
_KEY = {KeyClass.MOVEMENT: "Up", KeyClass.EDIT: "BackSpace", KeyClass.MODIFIER: "Control_L"}


@pytest.fixture
def rig(monkeypatch):
    def make(instant=None):
        svc, _sent, _ = T._svc(monkeypatch, instant=instant, queue_obj=queue.Queue())
        sent = []
        monkeypatch.setattr(svc, "_send_via_backend",
                            lambda action, win, keysym, modifiers=None:
                            sent.append((action, win, keysym, tuple(modifiers or ()))))
        return svc, sent
    return make


def _focused(sent):
    return [s[:3] for s in sent if s[1] == "w1"]


@pytest.mark.parametrize("withheld", [True, False], ids=["withheld", "native"])
@pytest.mark.parametrize("kind", list(KeyClass), ids=lambda k: k.name)
def test_a_press_reaches_the_focused_game_once_if_withheld_never_if_not(rig, monkeypatch,
                                                                         kind, withheld):
    svc, sent = rig()
    key = _KEY.get(kind, "q")
    monkeypatch.setattr(svc._chat_fsm, "on_keydown",
                        lambda k, now, ctx: KeyDecision(kind=kind))
    mark(svc, key, withheld)
    svc._fsm_handle_keydown(key, time.monotonic(), [True] * 3, [0] * 3,
                            svc._movement_keys(), ["w1", "w2", "w3"])
    got = _focused(sent)
    if not withheld:
        assert got == []
    elif kind is KeyClass.EDIT:
        assert got == [("key", "w1", "BackSpace")]
    else:
        assert got == [("keydown", "w1", key)]


# ── one decision per press: the two bad mixes, at the router ───────────────

def test_a_native_press_whose_key_up_comes_withheld_sends_the_focused_game_nothing(rig):
    """Down native, up withheld: the router follows the press. Had it sent
    the game a key-down it would owe a key-up; it sends neither."""
    svc, sent = rig()
    q = queue.Queue()
    svc.get_event_queue = lambda: q
    put(q, "keydown", "Up", False)
    put(q, "keyrepeat", "Up", True)
    put(q, "keyup", "Up", True)
    T._drive(svc, q, [])
    assert _focused(sent) == []
    assert ("keydown", "w2", "Up") in [s[:3] for s in sent]    # the others walk


def test_a_withheld_press_whose_repeats_come_native_gets_no_second_press(rig):
    """Down withheld, repeats native (the hook let go mid-hold): with Instant
    action the focused toon gets one tap, never a second."""
    svc, sent = rig(instant=[True, True, True])
    q = queue.Queue()
    svc.get_event_queue = lambda: q
    put(q, "keydown", "Delete", True)
    for _ in range(5):
        put(q, "keyrepeat", "Delete", False)
    put(q, "keyup", "Delete", False)
    T._drive(svc, q, [])
    assert _focused(sent) == [("key", "w1", "Delete")]


def test_a_withheld_press_is_held_down_to_its_own_key_up(rig):
    svc, sent = rig()
    q = queue.Queue()
    svc.get_event_queue = lambda: q
    put(q, "keydown", "Delete", True)
    for _ in range(5):
        put(q, "keyrepeat", "Delete", False)
    put(q, "keyup", "Delete", False)
    T._drive(svc, q, [])
    assert _focused(sent) == [("keydown", "w1", "Delete"), ("keyup", "w1", "Delete")]


def test_the_mark_goes_with_the_key_up(rig):
    svc, sent = rig()
    q = queue.Queue()
    svc.get_event_queue = lambda: q
    events(q, [("keydown", "w"), ("keyup", "w")], withheld=True)
    T._drive(svc, q, [])
    assert svc._press_marks == {}


def test_a_new_press_takes_its_own_decision(rig, monkeypatch):
    """A key-up lost: the next key-down is a new press, with its own mark."""
    svc, sent = rig()
    q = queue.Queue()
    svc.get_event_queue = lambda: q
    decisions = []
    dispatch = svc._fsm_handle_keydown

    def record(key, *args):
        # Observe each press before _drive stops the router and drains it.
        decisions.append(svc._press_marks.get(key))
        return dispatch(key, *args)

    monkeypatch.setattr(svc, "_fsm_handle_keydown", record)
    for withheld in (True, False, True):
        put(q, "keydown", "w", withheld)
        T._drive(svc, q, [])
        if withheld:
            assert "w" not in svc._press_marks and "w" not in svc._press_focus
        else:
            # The drain released only the background sends. The next
            # fresh press must replace this native mark on its own.
            assert svc._press_marks == {"w": False}
            assert svc._press_focus == {"w": "w1"}
    assert decisions == [True, False, True]


# ── as typed ───────────────────────────────────────────────────────────────

def test_as_typed_carries_the_modifiers_down_then(rig, monkeypatch):
    svc, sent = rig()
    monkeypatch.setattr(svc._chat_fsm, "on_keydown",
                        lambda k, now, ctx: KeyDecision(kind=KeyClass.TYPING))
    svc._mods_down = {"Shift_L"}
    mark(svc, "q", True)
    svc._fsm_handle_keydown("q", time.monotonic(), [True] * 3, [0] * 3,
                            svc._movement_keys(), ["w1", "w2", "w3"])
    assert [s for s in sent if s[1] == "w1"] == [("keydown", "w1", "q", ("Shift_L",))]


def test_the_router_keeps_the_modifiers_the_hook_reports(rig):
    svc, _sent = rig()
    q = queue.Queue()
    svc.get_event_queue = lambda: q
    put(q, "keydown", "Shift_R", False)
    T._drive(svc, q, [])
    assert svc._typed_modifiers() == ["Shift_R"]
    put(q, "keyup", "Shift_R", False)
    T._drive(svc, q, [])
    assert svc._typed_modifiers() == []


@pytest.mark.parametrize("withheld", [True, False], ids=["withheld", "native"])
def test_a_typed_keys_repeats_follow_its_press(rig, monkeypatch, withheld):
    svc, sent = rig()
    monkeypatch.setattr(svc._chat_fsm, "on_keydown",
                        lambda k, now, ctx: KeyDecision(kind=KeyClass.TYPING))
    mark(svc, "q", withheld)
    args = ([True] * 3, [0] * 3, svc._movement_keys(), ["w1", "w2", "w3"])
    svc._fsm_handle_keydown("q", time.monotonic(), *args)
    for _ in range(3):
        svc._fsm_handle_keydown("q", time.monotonic(), *args)     # the keyboard's repeats
    assert _focused(sent) == ([("keydown", "w1", "q")] * 4 if withheld else [])


def test_x11_carries_the_modifiers_in_the_events_state():
    from Xlib import X
    from utils.xlib_backend import XlibBackend
    b = XlibBackend.__new__(XlibBackend)
    assert b._mask_for_keysyms(["Shift_L"]) == X.ShiftMask
    assert b._mask_for_keysyms(["Shift_R", "Control_L"]) == X.ShiftMask | X.ControlMask
    assert b._mask_for_keysyms(None) == 0


def test_macos_carries_the_modifiers_in_the_events_flags(monkeypatch):
    from utils import macos_backend
    from utils import macos_keycodes as mk
    b = macos_backend.MacOSBackend.__new__(macos_backend.MacOSBackend)
    b._held_mod_keys = set()
    got = []
    monkeypatch.setattr(b, "_send_once", lambda w, k, down, flags: got.append(flags) or True,
                        raising=False)
    b.send_keydown("1", "a", modifiers=["Shift_L"])
    b.send_keydown("1", "a")
    assert got == [mk.FLAG_SHIFT, 0]
    assert b._held_mod_keys == set()         # riding along, not held


# ── the one way in ─────────────────────────────────────────────────────────

def test_an_event_needs_the_hooks_decision():
    q = queue.Queue()
    with pytest.raises(TypeError):
        key_events.put_key(q, "keydown", "w", None)
    with pytest.raises(TypeError):
        key_events.put_key(q, "keydown", "w", 1)
    with pytest.raises(ValueError):
        key_events.put_key(q, "keypress", "w", True)
    assert key_events.read(("keydown", "w")) is None
    assert key_events.read(("keydown", "w", "yes")) is None
    assert key_events.read(("keydown", "w", True)) == ("keydown", "w", True)
    assert key_events.read(("hotkey", ("h", True, None), False)) == ("hotkey", ("h", True, None), False)


def test_the_router_refuses_an_unmarked_event_and_says_so_once(rig, capsys):
    svc, sent = rig()
    q = queue.Queue()
    svc.get_event_queue = lambda: q
    q.put(("keydown", "w"))
    q.put(("keydown", "s"))
    T._drive(svc, q, [])
    assert sent == []
    assert capsys.readouterr().out.count("without the hook's decision was not routed") == 1


def test_the_run_loop_names_the_law(monkeypatch):
    from PySide6.QtCore import Qt
    from services.input_service import InputService
    svc = InputService(
        window_manager=T._FakeWindowManager(window_ids=["w1"], active_window="w1"),
        get_enabled_toons=lambda: [True],
        get_movement_modes=lambda: ["both"],
        get_event_queue_func=lambda: queue.Queue(),
        settings_manager=None,
    )
    logs = []
    svc.input_log.connect(logs.append, Qt.ConnectionType.DirectConnection)
    try:
        svc.start()
        end = time.monotonic() + 3
        while WITHHELD_STAMP not in logs and time.monotonic() < end:
            time.sleep(0.01)
    finally:
        svc.stop(wait=True)
    assert WITHHELD_STAMP == ("[Input] withheld keys: each reaches the focused game once, "
                              "from the router (the hook marks each press)")
    assert WITHHELD_STAMP in logs


def test_no_producer_queues_an_event_by_hand():
    """Every producer goes through services/key_events."""
    root = Path(__file__).resolve().parents[1]
    for rel in ("services/hotkey_manager.py", "services/input_service.py"):
        tree = ast.parse((root / rel).read_text(encoding="utf-8"))
        for call in ast.walk(tree):
            if not isinstance(call, ast.Call) or not isinstance(call.func, ast.Attribute):
                continue
            if call.func.attr in {"put", "put_nowait"}:
                # Check the destination, including puts with a variable kind.
                assert ast.unparse(call.func.value) in {
                    "self._focus_moves", "self._repress_ready",
                    "self._seat_changes", "self._grab_takeovers",
                }, (rel, call.lineno, ast.unparse(call))


# ── X11: the grab's state, read when the press is reported ─────────────────

def _x11_grabber():
    from utils.x11_movement_grabber import MovementKeyGrabber
    return MovementKeyGrabber()


def test_x11_a_held_keyboard_grab_withholds_every_key():
    g = _x11_grabber()
    g._route_all = True
    g._keyboard_grabbed = True
    assert g.withholds_now("q") and g.withholds_now("w")


def test_x11_a_refused_keyboard_grab_withholds_nothing():
    g = _x11_grabber()
    g._route_all = True
    g._keyboard_grabbed = False
    assert not g.withholds_now("w")


def test_x11_the_clash_grab_withholds_the_keys_it_takes():
    g = _x11_grabber()
    g._grabbed = [(111, 0)]
    g._keycode_to_name = {111: ("grabbed", "Up"), 25: ("passthrough", "w")}
    g._should_consume = lambda ks: True
    assert g.withholds_now("Up")
    assert not g.withholds_now("w")
    g._should_consume = lambda ks: False
    assert not g.withholds_now("Up")


def test_x11_a_press_read_just_after_a_grab_change_is_traced(monkeypatch):
    import utils.x11_movement_grabber as xg
    lines = []
    monkeypatch.setattr(xg.input_trace, "ENABLED", True)
    monkeypatch.setattr(xg, "_itrace", lambda cat, msg: lines.append(msg))
    g = _x11_grabber()
    g._route_all = True
    g._keyboard_grabbed = True                     # changed just now
    g.withholds_now("w")
    assert lines and "ms before this press: its mark is read, not known" in lines[0]
    lines.clear()
    g.withholds_now("w", press=False)              # a key-up: its mark is not used
    assert lines == []
    g._grab_changed_at -= 1.0
    g.withholds_now("w")
    assert lines == []


def test_x11_a_release_reads_the_grab_without_the_trace(monkeypatch):
    from services.hotkey_manager import HotkeyManager
    import services.hotkey_manager as hm_mod
    monkeypatch.setattr(hm_mod.sys, "platform", "linux")
    from unittest.mock import MagicMock
    from types import SimpleNamespace
    wm = MagicMock()
    wm.should_capture_input.return_value = True
    q = queue.Queue()
    calls = []

    def reading(ks, press=True):
        calls.append((ks, press))
        return True
    hm = HotkeyManager(wm, q, withheld_now=reading)
    hm.on_global_key_press(SimpleNamespace(char="w"))
    hm.on_global_key_release(SimpleNamespace(char="w"))
    assert calls == [("w", True), ("w", False)]
    assert [key_events.take(q), key_events.take(q)] == [("keydown", "w", True), ("keyup", "w", True)]


def test_x11_on_press_marks_with_the_grabs_reading(monkeypatch):
    from services.hotkey_manager import HotkeyManager
    import services.hotkey_manager as hm_mod
    monkeypatch.setattr(hm_mod.sys, "platform", "linux")
    from unittest.mock import MagicMock
    wm = MagicMock()
    wm.should_capture_input.return_value = True
    q = queue.Queue()
    reading = {"w": True}
    hm = HotkeyManager(wm, q, withheld_now=lambda ks: reading.get(ks, False))
    from types import SimpleNamespace
    hm.on_global_key_press(SimpleNamespace(char="w"))
    hm.on_global_key_press(SimpleNamespace(char="q"))
    assert [key_events.take(q), key_events.take(q)] == [("keydown", "w", True), ("keydown", "q", False)]


# ── macOS: pynput's order ─────────────────────────────────────────────────

def test_pynput_hands_on_press_and_the_intercept_one_event_in_that_order():
    """Read against pynput 1.8.2: _handler calls _handle_message (which calls
    on_press) and then the intercept, with the same event object. B rests
    on it (HotkeyManager._wrap_darwin_messages); a pynput that changes it
    fails here, not on a player's Mac."""
    import importlib.util
    spec = importlib.util.find_spec("pynput")
    if spec is None or not spec.submodule_search_locations:
        pytest.skip("pynput is not installed here")
    src = (Path(list(spec.submodule_search_locations)[0]) / "_util" / "darwin.py").read_text()
    body = src[src.index("def _handler(self, proxy, event_type, event, refcon):"):]
    body = body[:body.index("\n    def ", 1)]
    handle = body.index("self._handle_message(proxy, event_type, event, refcon, is_injected)")
    intercept = body.index("return self._intercept(event_type, event)")
    assert handle < intercept


# ── the strip's note ───────────────────────────────────────────────────────

from services import toon_session  # noqa: E402
from services.toon_session import INSTANT_NOTE_MAC_MODIFIER  # noqa: E402
from tests.test_toon_session import make  # noqa: E402,F401  (fixture)


@pytest.mark.parametrize("platform, note", [("darwin", INSTANT_NOTE_MAC_MODIFIER),
                                            ("win32", ""), ("linux", "")])
def test_a_modifier_as_perform_action_is_named_on_a_mac_only(make, monkeypatch, platform, note):
    monkeypatch.setattr(toon_session.sys, "platform", platform)
    rig = make(windows=["a"])
    rig.keymaps.update_set_key("ttr", 2, "action", "Control_R")
    rig.session.set_keyset("a", "t2")
    assert rig.session.toon("a").instant_action_note == note


@pytest.mark.parametrize("platform", ["darwin", "win32", "linux"])
def test_a_typing_key_as_perform_action_has_no_note(make, monkeypatch, platform):
    monkeypatch.setattr(toon_session.sys, "platform", platform)
    rig = make(windows=["a"])
    rig.keymaps.update_set_key("ttr", 2, "action", "BackSpace")
    rig.session.set_keyset("a", "t2")
    assert rig.session.toon("a").instant_action_note == ""


def test_the_mac_note_reads_as_ruled():
    assert INSTANT_NOTE_MAC_MODIFIER == (
        "While its own window has focus it gets your real key, held as long as "
        "you hold it: on a Mac a modifier key cannot be held back.")


def test_no_consumer_bypasses_the_key_queue_boundary():
    import ast

    root = Path(__file__).resolve().parents[1]
    paths = [root / "main.py"]
    for folder in ("services", "tabs", "utils", "scripts"):
        paths.extend((root / folder).rglob("*.py"))
    violations = []
    for path in paths:
        source = path.read_text(encoding="utf-8-sig")
        if "event_queue" not in source and "key_queue" not in source:
            continue
        tree = ast.parse(source)
        names = {"event_queue", "key_event_queue", "_key_event_queue", "key_queue"}

        def key_queue(node):
            if isinstance(node, ast.Call):
                return isinstance(node.func, ast.Attribute) and node.func.attr in {
                    "get_event_queue", "get_key_event_queue", "_get_key_event_queue"}
            if isinstance(node, ast.Attribute):
                return node.attr in names
            return isinstance(node, ast.Name) and node.id in names

        for scope in ast.walk(tree):
            if not isinstance(scope, ast.FunctionDef):
                continue
            aliases = {target.id for stmt in ast.walk(scope) if isinstance(stmt, ast.Assign)
                       and key_queue(stmt.value) for target in stmt.targets if isinstance(target, ast.Name)}
            for call in ast.walk(scope):
                if not isinstance(call, ast.Call) or not isinstance(call.func, ast.Attribute):
                    continue
                if call.func.attr not in {"get", "get_nowait"}:
                    continue
                obj = call.func.value
                if key_queue(obj) or (isinstance(obj, ast.Name) and obj.id in aliases):
                    violations.append((str(path.relative_to(root)), call.lineno, ast.unparse(obj)))
    assert violations == []
