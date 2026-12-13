"""Instant action: a toon whose Instant action is on gets its Perform Action
key as one tap at the moment of the press (keydown and keyup back to back,
the backend's one-call "key"), never a hold.

Harness as tests/test_input_service_perform_action_routing.py: an in-memory
keymap, stand-in window manager and registry, and _send_via_backend recorded.
"""

import queue
import sys
import time
from unittest.mock import MagicMock

import pytest

import services.input_service as input_service
from services.input_service import INSTANT_ACTION_TAP_GAP_S, InputService
from tests.key_event_helpers import HookQueue, bind, mark
from tests.test_input_service_perform_action_routing import (
    _FakeKeymap, _FakeRegistry, _FakeWindowManager,
)
from utils.held_key_registry import HoldKind

TTR_SET0 = {"forward": "Up", "reverse": "Down", "left": "Left", "right": "Right",
            "jump": "space", "gags": "g", "tasks": "t", "book": "Alt_L",
            "map": "Shift_L", "action": "Delete"}
# Set 1 moves with WASD and performs the action with "u".
TTR_SET1 = {"forward": "w", "reverse": "s", "left": "a", "right": "d",
            "jump": "space", "gags": "g", "tasks": "t", "book": "Alt_L",
            "map": "Shift_L", "action": "u"}
SETS = {"cc": [{"forward": "w", "reverse": "s", "left": "a", "right": "d"}],
        "ttr": [TTR_SET0, TTR_SET1]}


def _svc(monkeypatch, *, windows=("w1", "w2", "w3"), active="w1",
         assignments=None, instant=None, enabled=None, queue_obj=None,
         games=None, wire=True):
    assignments = list(assignments or [0] * len(windows))
    enabled = list(enabled or [True] * len(windows))
    from utils import game_registry as gr
    mapping = {w: (games or {}).get(w, "ttr") for w in windows}
    monkeypatch.setattr(gr.GameRegistry, "instance", lambda: _FakeRegistry(mapping))
    svc = InputService(
        window_manager=_FakeWindowManager(window_ids=list(windows), active_window=active),
        get_enabled_toons=lambda: list(enabled),
        get_movement_modes=lambda: ["both"] * len(windows),
        get_event_queue_func=lambda: queue_obj,
        settings_manager=MagicMock(),
        get_keymap_assignments=lambda: list(assignments),
        keymap_manager=_FakeKeymap(SETS),
    )
    flags = list(instant or [False] * len(windows))
    if wire:
        svc.get_instant_action = lambda: list(flags)
    sent = []
    monkeypatch.setattr(
        svc, "_send_via_backend",
        lambda action, win, keysym, modifiers=None: sent.append((action, win, keysym)))
    monkeypatch.setattr(svc, "_foreground_game", lambda: "ttr")
    return svc, sent, flags


def _drive(svc, q, events, settle=0.05):
    for ev in events:
        q.put(ev)
    svc.start()
    deadline = time.monotonic() + 1.0
    while time.monotonic() < deadline and not q.empty():
        time.sleep(0.005)
    time.sleep(settle)
    svc.stop(wait=True)


# ── the tap ─────────────────────────────────────────────────────────────────

def test_the_gap_is_zero_by_default():
    assert INSTANT_ACTION_TAP_GAP_S == 0.0


def test_the_instant_toon_gets_one_tap_and_the_other_a_held_keydown(monkeypatch):
    svc, sent, _ = _svc(monkeypatch, instant=[False, True, False])
    delivered = svc._send_logical_action_km("keydown", "Delete", [True] * 3, [0] * 3)
    assert sent == [("key", "w2", "Delete"), ("keydown", "w3", "Delete")]
    # Only the plain toon is recorded for the hold; the tap leaves nothing.
    assert delivered == [("w3", "Delete")]


def test_the_keyset_translation_is_honoured(monkeypatch):
    """The tap is the toon's own outbound Perform Action key: a toon on set 1
    acts on "u", and gets the game's default binding (Delete) as its tap."""
    svc, sent, _ = _svc(monkeypatch, assignments=[0, 1, 0], instant=[False, True, True])
    svc._send_logical_action_km("keydown", "u", [True] * 3, [0, 1, 0])
    assert sent == [("key", "w2", "Delete")]
    sent.clear()
    # Delete is not set 1's action key: w2 gets nothing, w3 (set 0) taps.
    svc._send_logical_action_km("keydown", "Delete", [True] * 3, [0, 1, 0])
    assert sent == [("key", "w3", "Delete")]


def test_every_other_key_is_untouched(monkeypatch):
    svc, sent, _ = _svc(monkeypatch, instant=[True, True, True])
    for key in ("Up", "space", "g", "t", "Alt_L", "Shift_L"):
        sent.clear()
        svc._send_logical_action_km("keydown", key, [True] * 3, [0] * 3)
        assert sent and all(a == "keydown" for a, _w, _k in sent), key


def test_without_the_flags_wired_nobody_taps(monkeypatch):
    """The classic window's InputService is built without it."""
    svc, sent, _ = _svc(monkeypatch, wire=False)
    assert svc.get_instant_action is None
    svc._send_logical_action_km("keydown", "Delete", [True] * 3, [0] * 3)
    assert sent == [("keydown", "w2", "Delete"), ("keydown", "w3", "Delete")]


@pytest.mark.parametrize("bad", [lambda: None, lambda: [True], lambda: 1 / 0])
def test_unreadable_flags_mean_no_tap(monkeypatch, bad):
    svc, sent, _ = _svc(monkeypatch)
    svc.get_instant_action = bad
    svc._send_logical_action_km("keydown", "Delete", [True] * 3, [0] * 3)
    assert ("keydown", "w3", "Delete") in sent
    assert not any(a == "key" for a, _w, _k in sent if _w == "w3")


def test_a_corporate_clash_toon_never_taps(monkeypatch):
    """Perform Action is TTR's; a CC toon has no binding to tap."""
    svc, sent, _ = _svc(monkeypatch, instant=[False, True, False],
                        games={"w2": "cc"})
    svc._send_logical_action_km("keydown", "Delete", [True] * 3, [0] * 3)
    assert sent == [("keydown", "w3", "Delete")]


def test_a_gap_sends_keydown_then_keyup_that_far_apart(monkeypatch):
    monkeypatch.setattr(input_service, "INSTANT_ACTION_TAP_GAP_S", 0.03)
    svc, sent, _ = _svc(monkeypatch, instant=[False, True, False])
    stamps = []
    record = svc._send_via_backend
    monkeypatch.setattr(svc, "_send_via_backend",
                        lambda a, w, k, m=None: (stamps.append(time.monotonic()),
                                                 record(a, w, k)))
    svc._send_logical_action_km("keydown", "Delete", [True] * 3, [0] * 3)
    assert sent[:2] == [("keydown", "w2", "Delete"), ("keyup", "w2", "Delete")]
    assert stamps[1] - stamps[0] >= 0.03


def test_each_tap_leaves_a_trace_line(monkeypatch):
    lines = []
    monkeypatch.setattr(input_service, "_ITRACE", True)
    monkeypatch.setattr(input_service, "_itrace", lambda tag, msg: lines.append((tag, msg)))
    svc, _sent, _ = _svc(monkeypatch, instant=[False, True, False])
    svc._send_logical_action_km("keydown", "Delete", [True] * 3, [0] * 3)
    taps = [m for t, m in lines if t == "instant"]
    assert taps == ["tap target=w2 key=Delete keysym=Delete gap_ms=0"]


# ── the run loop: one physical press = one tap ──────────────────────────────

def _run_loop_svc(monkeypatch, q, **kwargs):
    # No platform grabber (see the platform pin in
    # test_input_service_perform_action_routing.py).
    monkeypatch.setattr(sys, "platform", "freebsd14")
    svc, sent, flags = _svc(monkeypatch, queue_obj=q, **kwargs)
    bind(svc)
    return svc, sent, flags


def test_held_with_auto_repeat_is_one_tap_and_the_keyup_sends_nothing(monkeypatch):
    q = HookQueue()
    svc, sent, _ = _run_loop_svc(monkeypatch, q, instant=[False, True, False])
    _drive(svc, q, [
        ("keydown", "Delete"),
        ("keydown", "Delete"),      # OS auto-repeat
        ("keydown", "Delete"),      # OS auto-repeat
        ("keyup", "Delete"),
    ])
    to_w2 = [(a, k) for a, w, k in sent if w == "w2"]
    to_w3 = [(a, k) for a, w, k in sent if w == "w3"]
    assert to_w2 == [("key", "Delete")]
    assert to_w3 == [("keydown", "Delete"), ("keyup", "Delete")]


def test_no_hold_is_recorded_for_the_instant_toon(monkeypatch):
    q = HookQueue()
    svc, _sent, _ = _run_loop_svc(monkeypatch, q, instant=[False, True, False])
    q.put(("keydown", "Delete"))
    svc.start()
    def entry():
        return svc.holds._entries.get("Delete")

    deadline = time.monotonic() + 1.0
    while time.monotonic() < deadline and (entry() is None or entry().sends is None):
        time.sleep(0.005)
    try:
        entry = entry()
        assert entry is not None and entry.kind == HoldKind.MOVEMENT
        assert list(entry.sends) == [("w3", "Delete")]
    finally:
        svc.stop(wait=True)


def test_every_toon_instant_still_dedups_repeats_and_sends_no_keyup(monkeypatch):
    q = HookQueue()
    svc, sent, _ = _run_loop_svc(monkeypatch, q, instant=[True, True, True])
    _drive(svc, q, [("keydown", "Delete"), ("keydown", "Delete"), ("keyup", "Delete")])
    assert sorted(sent) == [("key", "w2", "Delete"), ("key", "w3", "Delete")]


def test_two_presses_are_two_taps(monkeypatch):
    q = HookQueue()
    svc, sent, _ = _run_loop_svc(monkeypatch, q, instant=[False, True, False])
    q.put(("keydown", "Delete"))
    q.put(("keyup", "Delete"))
    svc.start()
    time.sleep(0.15)                # past the auto-repeat dedup window
    q.put(("keydown", "Delete"))
    q.put(("keyup", "Delete"))
    time.sleep(0.15)
    svc.stop(wait=True)
    assert [a for a, w, _k in sent if w == "w2"] == ["key", "key"]


def test_a_drain_sends_the_instant_toon_nothing(monkeypatch):
    svc, sent, _ = _svc(monkeypatch, instant=[False, True, False])
    now = time.monotonic()
    assert svc.holds.acquire("Delete", HoldKind.MOVEMENT, now)
    svc.holds.record_sends(
        "Delete", svc._send_logical_action_km("keydown", "Delete", [True] * 3, [0] * 3))
    sent.clear()
    svc._drain_all_held([True] * 3, [0] * 3)
    assert sent == [("keyup", "w3", "Delete")]


def test_a_keyup_without_a_record_sends_the_instant_toon_nothing(monkeypatch):
    svc, sent, _ = _svc(monkeypatch, instant=[False, True, False])
    svc._send_logical_action_km("keyup", "Delete", [True] * 3, [0] * 3)
    assert sent == [("keyup", "w3", "Delete")]


# ── gates: as for a normal Perform Action press ─────────────────────────────

def test_nothing_is_sent_while_chat_is_open(monkeypatch):
    svc, sent, _ = _svc(monkeypatch, instant=[True, True, True])
    svc.global_chat_active = True
    svc._send_logical_action_km("keydown", "Delete", [True] * 3, [0] * 3)
    assert sent == []


def test_nothing_is_sent_while_routing_is_suspended(monkeypatch):
    """Suspended routing reports no toon enabled (set_routing_suspended's
    contract with its callers): no hold, and no tap either."""
    svc, sent, _ = _svc(monkeypatch, instant=[True, True, True], enabled=[False] * 3)
    svc.set_routing_suspended(True)
    svc._send_logical_action_km("keydown", "Delete", [False] * 3, [0] * 3)
    assert sent == []


@pytest.mark.parametrize("instant", [[False, True, False], [False, False, False]],
                         ids=["tap", "hold"])
def test_uipi_blocked_target_is_treated_like_a_normal_press(monkeypatch, instant):
    """A send to a window above MultiTool is still attempted, and no send
    (tap or hold) raises the administrator offer: only the window's process,
    read off the input path, does (E3)."""
    from utils.win32_integrity import Capability
    svc, sent, _ = _svc(monkeypatch, instant=instant)
    svc._capability_provider = lambda w: (Capability.BLOCKED_UIPI if w == "w2"
                                          else Capability.OK)
    offered = []
    svc.elevated_games_changed.connect(offered.append)
    svc._send_logical_action_km("keydown", "Delete", [True] * 3, [0] * 3)
    svc._send_logical_action_km("keyup", "Delete", [True] * 3, [0] * 3)
    assert ("key", "w2", "Delete") in sent or ("keydown", "w2", "Delete") in sent
    assert offered == [] and svc.elevated_game_details() == []


# ── the focused toon ────────────────────────────────────────────────────────

def test_under_strict_separation_the_focused_toon_taps_too(monkeypatch):
    """The grab path: MultiTool withholds the physical key and delivers the
    focused toon's keys itself, so it can tap."""
    svc, sent, _ = _svc(monkeypatch, instant=[True, False, False])
    monkeypatch.setattr(svc, "_strict_ttr_active", lambda: True)
    mark(svc, "Delete", True)               # the hook withheld the press
    svc._send_logical_action_km("keydown", "Delete", [True] * 3, [0] * 3)
    assert sent[0] == ("key", "w1", "Delete")


def test_without_strict_separation_the_focused_toon_gets_nothing_from_us(monkeypatch):
    """The game reads the player's own key there: MultiTool sends nothing,
    neither a tap nor a hold (it cannot shorten the player's hold)."""
    svc, sent, _ = _svc(monkeypatch, instant=[True, False, False])
    monkeypatch.setattr(svc, "_strict_ttr_active", lambda: False)
    svc._send_logical_action_km("keydown", "Delete", [True] * 3, [0] * 3)
    assert [w for _a, w, _k in sent] == ["w2", "w3"]


def test_a_key_the_grab_lets_through_is_not_tapped_on_the_focused_toon(monkeypatch):
    """A non-exclusive grab (Windows, macOS) that does not withhold the key:
    the window already has it natively."""
    svc, sent, _ = _svc(monkeypatch, instant=[True, False, False])
    monkeypatch.setattr(svc, "_strict_ttr_active", lambda: True)
    mark(svc, "Delete", False)              # the window got it natively
    svc._send_logical_action_km("keydown", "Delete", [True] * 3, [0] * 3)
    assert "w1" not in [w for _a, w, _k in sent]
