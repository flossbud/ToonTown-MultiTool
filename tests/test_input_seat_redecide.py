"""A seat that came from a toon's name while keys are held.

A toon sits on the lowest keyset, off passthru, until its name brings back
the seat remembered for it. A key held across that moment was decided at
its key-down (the hold keeps the toons it was sent to), so a toon saved on
WASD kept walking on the arrows, and one saved on passthru kept walking,
until the key came up (case Q, R1). Now the session asks the router to
decide each key still held again for that toon (redecide_holds): a key its
seat takes goes down in it, a key its seat does not take comes up. A seat
the player changes keeps today's behaviour: the session never asks then
(tests/test_toon_session_name_wait.py).
"""
from __future__ import annotations

from unittest.mock import MagicMock

from services.input_service import InputService
from tests.key_event_helpers import mark
from utils import logical_actions
from utils.held_key_registry import HeldKeyRegistry, HoldKind


class _FakeKeymap:
    def __init__(self, sets):
        self._sets = sets

    def get_action_in_set(self, game, set_idx, key, in_use=frozenset()):
        for a in logical_actions.actions_for(game):
            if self._sets[game][set_idx].get(a) == key:
                return a
        return None

    def get_key_for_action(self, game, set_idx, action):
        return self._sets[game][set_idx].get(action)

    def get_keys_for_game(self, game, in_use=frozenset()):
        return frozenset(k for s in self._sets[game] for k in s.values())


class _FakeWindowManager:
    def __init__(self, window_ids, active):
        self._wids, self.active = window_ids, active

    def get_window_ids(self):
        return list(self._wids)

    def get_active_window(self):
        return self.active


class _FakeRegistry:
    def get_game_for_window(self, wid):
        return "ttr"


_SETS = {"ttr": [
    {"forward": "Up", "reverse": "Down", "left": "Left", "right": "Right",
     "jump": "Control_L", "gags": "g"},
    {"forward": "w", "reverse": "s", "left": "a", "right": "d", "jump": "space",
     "gags": "g"},
]}
A, B, C = "100", "200", "300"


class _Rig:
    def __init__(self, monkeypatch, enabled=(True, True, True), assignments=(0, 0, 0),
                 active=A):
        monkeypatch.setattr("utils.game_registry.GameRegistry.instance",
                            lambda: _FakeRegistry())
        self.enabled, self.assignments = list(enabled), list(assignments)
        self.wm = _FakeWindowManager([A, B, C], active)
        self.sent = []
        svc = InputService(
            window_manager=self.wm,
            get_enabled_toons=lambda: list(self.enabled),
            get_movement_modes=lambda: ["both"] * 3,
            get_event_queue_func=lambda: None,
            settings_manager=MagicMock(),
            get_keymap_assignments=lambda: list(self.assignments),
            keymap_manager=_FakeKeymap(_SETS),
        )
        svc._send_via_backend = lambda action, win, keysym, mods=None: self.sent.append(
            (action, win, keysym))
        svc._resolve_keysym = lambda k: k
        svc._window_owner = lambda win: 0
        self.svc = svc

    def press(self, key, sends):
        self.svc.holds.acquire(key, HoldKind.MOVEMENT, 1.0)
        self.svc.holds.record_sends(key, sends, self.wm.get_active_window())

    def seat_from_name(self, wid):
        self.svc.redecide_holds(wid)
        self.svc._run_seat_changes()

    def release(self, key):
        self.sent.clear()
        self.svc._dispatch_keyup(key, self.enabled, self.assignments)
        return sorted(self.sent)


def test_a_name_that_restores_wasd_lifts_the_arrow_it_was_walking_on(monkeypatch):
    rig = _Rig(monkeypatch)
    rig.press("Up", [(B, "Up"), (C, "Up")])
    rig.assignments[1] = 1                      # B's name: WASD
    rig.seat_from_name(B)
    assert rig.sent == [("keyup", B, "Up")]
    assert rig.release("Up") == [("keyup", C, "Up")]      # B gets no second key-up


def test_a_name_that_restores_passthru_lifts_every_held_key(monkeypatch):
    rig = _Rig(monkeypatch)
    rig.press("Up", [(B, "Up")])
    rig.press("Left", [(B, "Left")])
    rig.enabled[1] = False                      # passthru: not routed
    rig.seat_from_name(B)
    assert sorted(rig.sent) == [("keyup", B, "Left"), ("keyup", B, "Up")]
    assert rig.release("Up") == []


def test_a_toon_that_waited_for_its_name_takes_the_held_key_when_its_seat_takes_it(
        monkeypatch):
    """C waited (nothing was routed to it at the key-down); its name keeps
    the arrows: it goes down in C now, and comes up with the release."""
    rig = _Rig(monkeypatch, enabled=(True, True, False))
    rig.press("Up", [(B, "Up")])
    rig.enabled[2] = True
    rig.seat_from_name(C)
    assert rig.sent == [("keydown", C, "Up")]
    assert rig.release("Up") == [("keyup", B, "Up"), ("keyup", C, "Up")]


def test_a_toon_that_waited_gets_nothing_its_seat_does_not_take(monkeypatch):
    rig = _Rig(monkeypatch, enabled=(True, True, False))
    rig.press("Up", [(B, "Up")])
    rig.enabled[2], rig.assignments[2] = True, 1          # its name: WASD
    rig.seat_from_name(C)
    assert rig.sent == []


def test_a_seat_that_takes_the_key_as_before_changes_nothing(monkeypatch):
    rig = _Rig(monkeypatch)
    rig.press("Up", [(B, "Up")])
    rig.seat_from_name(B)
    assert rig.sent == []
    assert rig.release("Up") == [("keyup", B, "Up")]


def test_jump_is_decided_again_a_book_key_is_not(monkeypatch):
    """The keys a toon keeps walking on, as for a focus move."""
    rig = _Rig(monkeypatch, enabled=(True, True, False))
    rig.press("Control_L", [(B, "Control_L")])
    rig.press("g", [(B, "g")])
    rig.enabled[2] = True
    rig.seat_from_name(C)
    assert rig.sent == [("keydown", C, "Control_L")]


def test_the_focused_window_keeps_its_own_key(monkeypatch):
    """Strict off: the focused game took the key natively; nothing is sent
    to it, before or after its seat changed."""
    rig = _Rig(monkeypatch, active=A)
    rig.press("Up", [(B, "Up")])
    rig.assignments[0] = 1
    rig.seat_from_name(A)
    assert rig.sent == []


def test_the_focused_window_under_strict_is_decided_like_its_key_down(monkeypatch):
    """Strict on, the key withheld from it: the router sent it the key at the
    key-down, and lifts it when its name restores WASD."""
    rig = _Rig(monkeypatch, active=A)
    rig.svc._strict_ttr_active = lambda: True
    mark(rig.svc, "Up", True)                # the hook withheld the press
    rig.press("Up", [(A, "Up"), (B, "Up")])
    rig.assignments[0] = 1
    rig.seat_from_name(A)
    assert rig.sent == [("keyup", A, "Up")]


def test_nothing_while_a_chat_line_is_open(monkeypatch):
    rig = _Rig(monkeypatch)
    rig.press("Up", [(B, "Up")])
    rig.svc.global_chat_active = True
    rig.assignments[1] = 1
    rig.seat_from_name(B)
    assert rig.sent == []


def test_a_window_with_a_new_owner_gets_no_key_up_and_is_forgotten(monkeypatch):
    rig = _Rig(monkeypatch)
    rig.press("Up", [(B, "Up")])
    rig.svc.holds._entries["Up"] = rig.svc.holds.get("Up").__class__(
        **{**rig.svc.holds.get("Up").__dict__, "owners": ((B, 111),)})
    rig.svc._window_owner = lambda win: 222
    rig.enabled[1] = False
    rig.seat_from_name(B)
    assert rig.sent == []
    assert rig.svc.holds.get("Up").sends == ()


def test_a_window_no_longer_listed_is_left_alone(monkeypatch):
    rig = _Rig(monkeypatch)
    rig.press("Up", [(B, "Up")])
    rig.seat_from_name("999")
    assert rig.sent == []


def test_seat_changes_are_dropped_with_the_holds_when_the_focus_leaves_the_games(
        monkeypatch):
    rig = _Rig(monkeypatch)
    rig.svc.redecide_holds(B)
    rig.svc._drop_focus_moves()
    assert rig.svc._seat_changes.empty()


def test_remove_send_forgets_the_pair_and_then_the_window_s_owner():
    reg = HeldKeyRegistry()
    reg.acquire("Up", HoldKind.MOVEMENT, 0.0)
    reg.record_sends("Up", [(B, "Up"), (B, "Left"), (C, "Up")], A,
                     {B: 111, C: 222})
    assert reg.remove_send("Up", (B, "Up"))
    assert dict(reg.get("Up").owners) == {B: 111, C: 222}     # B still has Left
    assert reg.remove_send("Up", (B, "Left"))
    assert dict(reg.get("Up").owners) == {C: 222}
    assert not reg.remove_send("Up", (B, "Left"))
    assert not reg.remove_send("Down", (B, "Down"))
    assert reg.get("Up").sends == ((C, "Up"),)
