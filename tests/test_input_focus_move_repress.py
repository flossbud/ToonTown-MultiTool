"""A focus move between game windows while a key is held.

The game's engine drops every key it holds when its window loses the focus,
so the app presses a held key again in the window that lost the focus when
that toon takes the key in the background under the new focus. Pressed
again: the walk directions and jump, by the toon's own keyset; nothing for
a toon on passthru or one that never had the press; the window that gained
the focus keeps what it holds. Each window the app pressed gets exactly one
key-up at the release.
"""
from __future__ import annotations

import queue
from unittest.mock import MagicMock

from services.input_service import InputService, REPRESS_ACTIONS
from utils import logical_actions
from utils.held_key_registry import HoldKind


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
A, B = "100", "200"


def _svc(monkeypatch, enabled=(True, True), assignments=(0, 0), active=A):
    monkeypatch.setattr("utils.game_registry.GameRegistry.instance", lambda: _FakeRegistry())
    wm = _FakeWindowManager([A, B], active)
    sent = []
    svc = InputService(
        window_manager=wm,
        get_enabled_toons=lambda: list(enabled),
        get_movement_modes=lambda: ["both", "both"],
        get_event_queue_func=lambda: None,
        settings_manager=MagicMock(),
        get_keymap_assignments=lambda: list(assignments),
        keymap_manager=_FakeKeymap(_SETS),
    )
    svc._send_via_backend = lambda action, win, keysym, mods=None: sent.append(
        (action, win, keysym))
    svc._resolve_keysym = lambda k: k
    gates = []
    svc._start_gate = lambda win, items: gates.append((win, items))
    return svc, wm, sent, gates


def _press(svc, wm, key, sends, at=1.0):
    svc.holds.acquire(key, HoldKind.MOVEMENT, at)
    svc.holds.record_sends(key, sends, wm.get_active_window())


def _move(svc, wm, gates, lost, gained, enabled=(True, True), assignments=(0, 0)):
    """The focus moves; the gate opens at once."""
    wm.active = gained
    svc._focus_moves.put((lost, gained))
    svc._run_focus_moves(list(enabled), list(assignments), [A, B])
    for win, items in gates:
        svc._repress_ready.put((win, items))
    gates.clear()
    svc._run_focus_moves(list(enabled), list(assignments), [A, B])


def test_the_walk_directions_and_jump_are_pressed_again_nothing_else():
    assert REPRESS_ACTIONS == {"forward", "reverse", "left", "right", "jump"}


def test_same_keyset_the_window_that_lost_the_focus_is_pressed_again_once(monkeypatch):
    svc, wm, sent, gates = _svc(monkeypatch)
    _press(svc, wm, "Up", [(A, "Up"), (B, "Up")])
    _move(svc, wm, gates, A, B)
    assert sent == [("keydown", A, "Up")]
    sent.clear()
    svc._dispatch_keyup("Up", [True, True], [0, 0])
    assert sorted(sent) == [("keyup", A, "Up"), ("keyup", B, "Up")]


def test_it_is_pressed_again_with_its_own_keyset_s_key(monkeypatch):
    """The window that lost the focus is on WASD: w held is its forward, sent
    as the game's own forward key."""
    svc, wm, sent, gates = _svc(monkeypatch, assignments=(1, 1))
    _press(svc, wm, "w", [(A, "Up"), (B, "Up")])
    _move(svc, wm, gates, A, B, assignments=(1, 1))
    assert sent == [("keydown", A, "Up")]


def test_a_toon_on_passthru_that_loses_the_focus_stops(monkeypatch):
    svc, wm, sent, gates = _svc(monkeypatch, enabled=(False, True))
    _press(svc, wm, "Up", [(B, "Up")])           # A took it natively
    _move(svc, wm, gates, A, B, enabled=(False, True))
    assert sent == []


def test_a_toon_that_never_had_the_press_is_not_pressed(monkeypatch):
    """B had the focus at the key-down; A (on WASD) does not take Up. The
    focus goes to A and back: B, which lost it first, is pressed again; A
    gained it mid-hold, never had the press, and gets nothing when it loses
    the focus in turn."""
    svc, wm, sent, gates = _svc(monkeypatch, assignments=(1, 0), active=B)
    _press(svc, wm, "Up", [(B, "Up")])
    _move(svc, wm, gates, B, A, assignments=(1, 0))
    _move(svc, wm, gates, A, B, assignments=(1, 0))
    assert sent == [("keydown", B, "Up")]
    sent.clear()
    svc._dispatch_keyup("Up", [True, True], [1, 0])
    assert sent == [("keyup", B, "Up")]


def test_the_window_focused_at_the_key_down_had_it_even_with_no_send(monkeypatch):
    """Strict separation off: the focused window took the key natively, so
    nothing was sent to it; it had the press all the same."""
    svc, wm, sent, gates = _svc(monkeypatch)
    _press(svc, wm, "Up", [(B, "Up")])          # focus A, native there
    _move(svc, wm, gates, A, B)
    assert sent == [("keydown", A, "Up")]
    sent.clear()
    svc._dispatch_keyup("Up", [True, True], [0, 0])
    assert sorted(sent) == [("keyup", A, "Up"), ("keyup", B, "Up")]


def test_a_one_shot_key_is_not_pressed_again(monkeypatch):
    svc, wm, sent, gates = _svc(monkeypatch)
    _press(svc, wm, "g", [(A, "g"), (B, "g")])
    _move(svc, wm, gates, A, B)
    assert sent == []


def test_a_move_to_a_window_that_is_not_a_listed_game_presses_nothing(monkeypatch):
    svc, wm, sent, gates = _svc(monkeypatch)
    _press(svc, wm, "Up", [(A, "Up"), (B, "Up")])
    _move(svc, wm, gates, A, "999")
    assert sent == [] and gates == []


def test_a_key_released_before_the_gate_opened_is_not_pressed(monkeypatch):
    svc, wm, sent, gates = _svc(monkeypatch)
    _press(svc, wm, "Up", [(A, "Up"), (B, "Up")])
    wm.active = B
    svc._focus_moves.put((A, B))
    svc._run_focus_moves([True, True], [0, 0], [A, B])
    svc._dispatch_keyup("Up", [True, True], [0, 0])
    sent.clear()
    for win, items in gates:
        svc._repress_ready.put((win, items))
    svc._run_focus_moves([True, True], [0, 0], [A, B])
    assert sent == []


def test_a_key_pressed_anew_meanwhile_is_not_pressed_for_the_old_hold(monkeypatch):
    svc, wm, sent, gates = _svc(monkeypatch)
    _press(svc, wm, "Up", [(A, "Up"), (B, "Up")], at=1.0)
    wm.active = B
    svc._focus_moves.put((A, B))
    svc._run_focus_moves([True, True], [0, 0], [A, B])
    svc._dispatch_keyup("Up", [True, True], [0, 0])
    _press(svc, wm, "Up", [(B, "Up")], at=2.0)
    sent.clear()
    for win, items in gates:
        svc._repress_ready.put((win, items))
    svc._run_focus_moves([True, True], [0, 0], [A, B])
    assert sent == []


def test_moving_back_and_forth_presses_each_window_once_and_releases_each_once(monkeypatch):
    svc, wm, sent, gates = _svc(monkeypatch)
    _press(svc, wm, "Up", [(A, "Up"), (B, "Up")])
    _move(svc, wm, gates, A, B)
    _move(svc, wm, gates, B, A)
    assert sent == [("keydown", A, "Up"), ("keydown", B, "Up")]
    sent.clear()
    svc._dispatch_keyup("Up", [True, True], [0, 0])
    assert sorted(sent) == [("keyup", A, "Up"), ("keyup", B, "Up")]


def test_nothing_is_pressed_while_chat_has_the_keys(monkeypatch):
    svc, wm, sent, gates = _svc(monkeypatch)
    _press(svc, wm, "Up", [(A, "Up"), (B, "Up")])
    svc.global_chat_active = True
    _move(svc, wm, gates, A, B)
    assert sent == []


def test_a_repeat_of_a_press_the_router_never_took_presses_nothing(monkeypatch):
    svc, wm, sent, gates = _svc(monkeypatch)
    assert svc._repeat_continues_a_press("Up") is False
    _press(svc, wm, "Up", [(A, "Up")])
    assert svc._repeat_continues_a_press("Up") is True


def test_the_cleanup_drops_pending_presses(monkeypatch):
    svc, wm, sent, gates = _svc(monkeypatch)
    svc._focus_moves.put((A, B))
    svc._repress_ready.put((A, [("Up", 1.0, "Up")]))
    svc._drop_focus_moves()
    assert svc._focus_moves.empty() and svc._repress_ready.empty()


def test_a_key_still_down_when_the_focus_comes_back_from_another_app_presses_nothing(monkeypatch):
    """Up went down in A (withheld, routed to both); the focus went to
    another app (the cleanup released both); it comes back to A with Up
    still down. Up's repeats (the hook marks them) press no toon and its
    key-up sends nothing: each window got one key-up, at the cleanup."""
    svc, wm, sent, gates = _svc(monkeypatch)
    _press(svc, wm, "Up", [(A, "Up"), (B, "Up")])
    wm.active = "999"
    svc._focus_moves.put((A, "999"))
    svc._focus_left_the_games()
    assert sorted(sent) == [("keyup", A, "Up"), ("keyup", B, "Up")]
    sent.clear()
    wm.active = A
    svc._focus_moves.put(("999", A))
    svc._run_focus_moves([True, True], [0, 0], [A, B])
    for _ in range(3):
        assert svc._repeat_continues_a_press("Up") is False
    svc._dispatch_keyup("Up", [True, True], [0, 0])
    assert sent == [] and gates == []
