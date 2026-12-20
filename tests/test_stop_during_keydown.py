"""A Stop all between windows must leave no synthetic key down."""
from concurrent.futures import ThreadPoolExecutor, wait
import threading
import time

import pytest

from tests import test_grab_takes_over_native_presses as R


@pytest.mark.parametrize("key,target", [
    ("Up", "w1"), ("Up", "w2"), ("Control_L", "w2"), ("Insert", "w2"), ("h", "w1")])
def test_stop_while_one_send_is_in_flight(monkeypatch, key, target):
    svc, sent, _ = R.T._svc(monkeypatch)
    monkeypatch.setattr(svc, "_window_owner", lambda _: 42)
    entered, resume, stopping = threading.Event(), threading.Event(), threading.Event()
    send = svc._send_via_backend

    def block(action, win, sym, modifiers=None):
        if action == "keydown" and win == target:
            entered.set()
            assert resume.wait(5)
        send(action, win, sym, modifiers)

    real_release = svc.release_all_keys

    def stop():
        assert svc._routing_suspended
        stopping.set()
        real_release()

    monkeypatch.setattr(svc, "_send_via_backend", block)
    monkeypatch.setattr(svc, "release_all_keys", stop)
    with ThreadPoolExecutor(2) as pool:
        router = pool.submit(R._press, svc, key, True)
        try:
            assert entered.wait(5), sent
            gui = pool.submit(svc.set_routing_suspended, True)
            assert stopping.wait(5)
            wait([gui], timeout=.1)
        finally:
            resume.set()
        router.result(5)
        gui.result(5)
    before = sent.copy()
    svc._release_key(key, time.monotonic(), R.ON, R.SET0, svc._movement_keys())
    assert sent == before
    assert not svc.holds.contains(key)
    assert not svc._focused_passthrough_sent
    for win in R.WINDOWS:
        held = [act for act, w, k in sent if w == win and act != "key"]
        assert held == (["keydown", "keyup"] if win <= target else []), sent


def test_preparation_does_not_block_stop_and_cannot_resurrect_the_key(monkeypatch):
    svc, sent, _ = R.T._svc(monkeypatch)
    entered, resume = threading.Event(), threading.Event()
    binding = svc._toon_binding

    def block(*args):
        if threading.current_thread().name.startswith("router"):
            entered.set()
            assert resume.wait(5)
        return binding(*args)

    monkeypatch.setattr(svc, "_toon_binding", block)
    with ThreadPoolExecutor(1, thread_name_prefix="router") as pool:
        router = pool.submit(R._press, svc, "Up", True)
        try:
            assert entered.wait(5)
            svc.set_routing_suspended(True)
        finally:
            resume.set()
        router.result(5)
    assert not sent and not svc.holds.contains("Up")


def test_xdotool_late_down_is_paired_even_when_stop_has_already_returned(monkeypatch):
    import sys
    monkeypatch.setattr(sys, "platform", "linux")
    svc, _, _ = R.T._svc(monkeypatch)
    monkeypatch.delattr(svc, "_send_via_backend")
    svc._xlib = None
    svc._xlib_backend_failed = False
    calls = []
    entered, resume = threading.Event(), threading.Event()

    def run(cmd):
        if cmd[1] == "keydown":
            entered.set()
            assert resume.wait(5)
        calls.append((cmd[1], cmd[3]))
        return True

    monkeypatch.setattr(svc, "_safe_run", run)
    with ThreadPoolExecutor(1) as pool:
        router = pool.submit(R._press, svc, "Up", True)
        try:
            assert entered.wait(5)
            svc.set_routing_suspended(True)
        finally:
            resume.set()
        router.result(5)
    assert calls[-2:] == [("keydown", "w1"), ("keyup", "w1")]
    assert all(w == "w1" for _, w in calls)
    assert not svc.holds.contains("Up")


@pytest.mark.parametrize("opened_during_wait", [True, False])
def test_recheck_the_background_line_if_the_gui_changed_it(monkeypatch, opened_during_wait):
    svc, sent, _ = R.T._svc(monkeypatch)
    svc.running = True
    if not opened_during_wait:
        assert svc.set_chat_line("w2", True)
    decided, resume = threading.Event(), threading.Event()
    check = svc._line_blocks

    def pause(action, win):
        blocked = check(action, win)
        if win == "w2" and not decided.is_set():
            decided.set()
            assert resume.wait(5)
        return blocked

    monkeypatch.setattr(svc, "_line_blocks", pause)
    with ThreadPoolExecutor(1) as pool:
        router = pool.submit(R._press, svc, "Up", True)
        try:
            assert decided.wait(5)
            assert svc.set_chat_line("w2", opened_during_wait)
        finally:
            resume.set()
        router.result(5)
    assert (("keydown", "w2", "Up") in sent) == (not opened_during_wait)
    assert ("keydown", "w3", "Up") in sent
    svc._dispatch_keyup("Up", R.ON, R.SET0)
    assert sent.count(("keyup", "w2", "Up")) == 1


def test_three_line_changes_abandon_only_that_window_once(monkeypatch):
    from services import input_service
    svc, sent, _ = R.T._svc(monkeypatch)
    svc.running = True
    check = svc._line_blocks
    checks, trace = [], []

    def toggle(action, win):
        blocked = check(action, win)
        if win == "w2" and len(checks) < 6:
            checks.append(blocked)
            svc.set_chat_line("w2", not blocked)
        return blocked

    monkeypatch.setattr(svc, "_line_blocks", toggle)
    monkeypatch.setattr(input_service, "_ITRACE", True)
    monkeypatch.setattr(input_service, "_itrace", lambda tag, line: trace.append(line))
    R._press(svc, "Up", True)
    assert checks == [False, True, False]
    assert len([t for t in trace if "chat lines changed three times" in t]) == 1
    assert sent == [("keydown", "w1", "Up"), ("keydown", "w3", "Up")]


def test_xdotool_drain_of_typed_keys_leaves_a_walk_alone(monkeypatch):
    import sys
    monkeypatch.setattr(sys, "platform", "linux")
    svc, _, _ = R.T._svc(monkeypatch)
    monkeypatch.delattr(svc, "_send_via_backend")
    svc._xlib = None
    svc._xlib_backend_failed = False
    calls = []

    def run(cmd):
        assert not svc._hold_lock._is_owned()
        calls.append((cmd[1], cmd[3]))
        if cmd[1] == "keydown":
            svc._drain_focused_passthrough()
        return True

    monkeypatch.setattr(svc, "_safe_run", run)
    R._press(svc, "Up", True)
    assert calls == [("keydown", w) for w in R.WINDOWS]
    svc.set_routing_suspended(True)
    assert calls[3:] == [("keyup", w) for w in R.WINDOWS]


def test_only_the_prepared_wine_send_holds_the_lock(monkeypatch):
    import sys
    from utils import wine_input_bridge
    monkeypatch.setattr(sys, "platform", "linux")
    svc, _, _ = R.T._svc(monkeypatch, games={w: "cc" for w in R.WINDOWS})
    monkeypatch.delattr(svc, "_send_via_backend")
    calls = []

    class Bridge:
        def send_prepared(self, op, index, keysym, active):
            calls.append((op, index, svc._hold_lock._is_owned()))
            return True

    def prepare(win, wins):
        calls.append(("prepare", wins.index(win), svc._hold_lock._is_owned()))
        return Bridge(), wins.index(win), 0

    monkeypatch.setattr(wine_input_bridge, "prepare_window", prepare)
    from utils.held_key_registry import HoldKind
    press = svc._begin_hold("Up", HoldKind.MOVEMENT, time.monotonic())
    svc._press_window(press, "w2", "Up")
    svc.set_routing_suspended(True)
    assert calls == [("prepare", 1, False), ("down", 1, True),
                     ("prepare", 1, False), ("up", 1, True)]


@pytest.mark.parametrize("path,key,target", [
    ("focus", "Up", "w1"),
    ("seat", "Up", "w3"),
    ("seat-up", "Up", "w3"),
    ("demote", "Up", "w2"),
    ("demote", "w", "w1"),   # translated for the focused toon too
    ("demote", "Control_L", "w2"),
])
def test_stop_pairs_a_send_that_changes_an_existing_hold(monkeypatch, path, key, target):
    from dataclasses import replace
    from functools import partial

    sets = [1] * 3 if key == "w" else R.SET0
    svc, sent, _ = R.T._svc(monkeypatch, assignments=sets)
    monkeypatch.setattr(svc, "_window_owner", lambda _: 42)
    if path == "demote":
        svc._fsm_seen_down.add(key)
        svc._chat_fsm.config = replace(svc._chat_fsm.config, soft_mods_nowhere=True)
        monkeypatch.setattr(svc, "_key_phys_state", lambda k: True)
        change = partial(svc._press_held_after_demote, R.ON, sets)
    else:
        R._press(svc, key, True)
        if path == "seat-up":
            svc.get_enabled_toons = lambda: [True, True, False]
        else:
            assert svc.holds.remove_send(key, (target, "Up"))
        if path == "focus":
            entry = svc.holds.get(key)
            svc._repress_ready.put((target, [(key, entry.pressed_at, "Up")]))
            change = partial(svc._run_focus_moves, R.ON, sets, R.WINDOWS)
        else:
            change = partial(svc._redecide_holds_for, target)
        sent.clear()

    entered, resume, stopping = threading.Event(), threading.Event(), threading.Event()
    send, release = svc._send_via_backend, svc.release_all_keys
    action = "keyup" if path == "seat-up" else "keydown"

    def block(kind, win, sym, modifiers=None):
        if (kind, win) == (action, target) and not entered.is_set():
            entered.set()
            assert resume.wait(5)
        send(kind, win, sym, modifiers)

    def drain():
        stopping.set()
        release()

    monkeypatch.setattr(svc, "_send_via_backend", block)
    monkeypatch.setattr(svc, "release_all_keys", drain)
    with ThreadPoolExecutor(2) as pool:
        router = pool.submit(change)
        try:
            assert entered.wait(5), sent
            gui = pool.submit(svc.set_routing_suspended, True)
            assert stopping.wait(5)
            finished, _ = wait([gui], timeout=.1)
        finally:
            resume.set()
        router.result(5)
        gui.result(5)
    assert not finished, sent
    svc._release_key(key, time.monotonic(), R.ON, sets, svc._movement_keys())
    assert not svc.holds.contains(key)
    actions = [a for a, w, _ in sent if w == target]
    assert actions == (["keyup"] if path == "seat-up" else ["keydown", "keyup"])
    if path == "demote" and target == "w2":
        assert not any(w == "w3" for _, w, _ in sent)


def test_sustained_keydowns_go_through_the_hold_transaction():
    """Only the grab worker's direct pass-through follows native edges.
    Taps pair in the same call. Focused typing has a separate paired record.
    All other sustained downs must use _press_window or the grab takeover."""
    import ast
    import inspect
    from services.input_service import InputService

    tree = ast.parse(inspect.getsource(InputService))
    errors = []
    for method in tree.body[0].body:
        if not isinstance(method, ast.FunctionDef):
            continue
        for call in ast.walk(method):
            if not isinstance(call, ast.Call) or not isinstance(call.func, ast.Attribute):
                continue
            name = call.func.attr
            op = call.args[0] if call.args else None
            action = op.value if isinstance(op, ast.Constant) else None
            if name == "_send_via_backend" and action not in ("keyup", "key"):
                if method.name not in {"_press_window", "_take_over_held", "_send_typed",
                                       "_on_passthrough_key", "_send_instant_tap",
                                       "send_keep_alive_to_window"}:
                    errors.append((method.name, ast.unparse(call)))
            if name == "_send_typed" and method.name not in {
                    "_send_passthrough_to_focused", "_fsm_repeat"}:
                errors.append((method.name, ast.unparse(call)))
            if name == "send_keydown" and method.name != "_send_via_backend":
                errors.append((method.name, ast.unparse(call)))
    assert not errors


def test_seat_release_cannot_consume_a_new_press_of_the_same_key(monkeypatch):
    """A release prepared from a snapshot can lose to a drain and restart."""
    svc, sent, _ = R.T._svc(monkeypatch)
    monkeypatch.setattr(svc, "_window_owner", lambda _: 42)
    R._press(svc, "Up", True)
    entered, resume = threading.Event(), threading.Event()
    binding = svc._toon_binding

    def pause(*args):
        if threading.current_thread().name.startswith("seat"):
            entered.set()
            assert resume.wait(5)
            return None, None  # the new seat has no binding for Up
        return binding(*args)

    monkeypatch.setattr(svc, "_toon_binding", pause)
    with ThreadPoolExecutor(1, thread_name_prefix="seat") as pool:
        seat = pool.submit(svc._redecide_holds_for, "w3")
        try:
            assert entered.wait(5)
            svc.set_routing_suspended(True)
            svc.set_routing_suspended(False)
            R._press(svc, "Up", True)
        finally:
            resume.set()
        seat.result(5)
    assert ("w3", "Up") in svc.holds.get("Up").sends
    assert [a for a, w, _ in sent if w == "w3"] == ["keydown", "keyup", "keydown"]
    svc._release_key("Up", time.monotonic(), R.ON, R.SET0, svc._movement_keys())
    assert [a for a, w, _ in sent if w == "w3"] == ["keydown", "keyup"] * 2


@pytest.mark.parametrize("reply", [None, "", "ERR window gone"])
def test_drain_skips_only_the_silent_helper_and_only_until_the_next_drain(monkeypatch, reply):
    import sys
    from types import SimpleNamespace

    from services import input_service
    from utils import wine_input_bridge
    from utils.held_key_registry import HoldKind

    monkeypatch.setattr(sys, "platform", "linux")
    svc, _, _ = R.T._svc(monkeypatch, games={w: "cc" for w in R.WINDOWS})
    monkeypatch.delattr(svc, "_send_via_backend")
    monkeypatch.setattr(svc, "_window_owner", lambda _: 42)
    first = wine_input_bridge.WineInputBridge("a", "wine", {})
    second = wine_input_bridge.WineInputBridge("b", "wine", {})

    def prepare(w, ids):
        return first if w != "w3" else second, ids.index(w), 0

    monkeypatch.setattr(wine_input_bridge, "prepare_window", prepare)
    requests, fallback, logs = [], [], []

    def request(line, **kwargs):
        requests.append(line)
        return reply if len(requests) == 1 else "OK sent"

    def log(line, **kwargs):
        if "Wine" in line:
            logs.append((line, svc._hold_lock._is_owned()))

    first._request = second._request = request
    monkeypatch.setattr(input_service, "print", log, raising=False)
    svc._xlib = SimpleNamespace(send_keyup=lambda w, k: fallback.append((w, k)) or True)

    def release():
        for key in ("Up", "Left"):
            assert svc.holds.acquire(key, HoldKind.MOVEMENT, time.monotonic())
            svc._record_sends(key, [(w, key) for w in R.WINDOWS])
        svc._drain_all_held(R.ON, R.SET0)

    release()
    all_ups = [f"up {i} {key} 0" for key in ("Up", "Left") for i in range(3)]
    if reply:
        assert requests == all_ups
        assert fallback == [("w1", "Up")]
        assert not logs
    else:
        assert requests == [all_ups[i] for i in (0, 2, 5)]
        assert fallback == [(w, key) for key in ("Up", "Left") for w in ("w1", "w2")]
        assert len(logs) == 1
        line, locked = logs[0]
        assert not locked and all(f"{w}/{key}" in line for w, key in fallback)
        assert "w3" not in line
    previous = list(logs)
    fallback.clear()
    release()
    assert requests[-6:] == all_ups
    assert not fallback and logs == previous
