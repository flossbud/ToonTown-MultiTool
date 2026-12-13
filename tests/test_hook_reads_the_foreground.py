"""Windows: the keyboard hook reads the window in front at the key before it
withholds a key (security audit area 3, note 5).

The focus the hook acted on was the window manager's poll, read every
0.1 s: a bound key pressed in the next program within that time of leaving
a game was withheld from that program and routed to the toons. Now one
GetForegroundWindow at the key: another program in front gets its key.
No window in front (between two game windows) and another game in front
keep the poll's decision: nobody would get the key natively, and a game
would get it twice."""
from __future__ import annotations

import ctypes
import queue
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from services.input_service import InputService
from tests.key_event_helpers import mark

GAME_A, GAME_B, BROWSER = 1001, 1002, 5555


class _WM:
    def get_active_window(self):
        return str(GAME_A)

    def get_window_ids(self):
        return [str(GAME_A), str(GAME_B)]


@pytest.fixture
def hook(monkeypatch):
    front = {"hwnd": GAME_A}
    monkeypatch.setattr(sys, "platform", "win32")
    user32 = SimpleNamespace(GetForegroundWindow=lambda: front["hwnd"])
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(user32=user32), raising=False)
    settings = MagicMock()
    settings.get.side_effect = lambda key, default=None: default
    svc = InputService(window_manager=_WM(), get_enabled_toons=lambda: [True, True],
                       get_movement_modes=lambda: ["WASD", "WASD"],
                       get_event_queue_func=lambda: queue.Queue(), settings_manager=settings)
    svc._watchdog_stop.set()
    decided = {"withhold": True}
    svc._key_grabber = SimpleNamespace(should_suppress=lambda k: decided["withhold"])
    return svc, front, decided


def test_a_key_typed_in_another_program_is_not_withheld(hook):
    svc, front, _ = hook
    front["hwnd"] = BROWSER                  # the poll still says game A
    assert svc._suppress_predicate("w") is False


def test_the_game_the_poll_saw_in_front_still_has_its_keys_withheld(hook):
    svc, front, _ = hook
    assert svc._suppress_predicate("w") is True


def test_another_game_in_front_keeps_the_poll_s_decision(hook):
    svc, front, _ = hook
    front["hwnd"] = GAME_B                   # no double: natively and from the router
    assert svc._suppress_predicate("w") is True


def test_no_window_in_front_keeps_the_poll_s_decision(hook):
    svc, front, _ = hook
    front["hwnd"] = 0                        # the moment between two game windows
    assert svc._suppress_predicate("w") is True


def test_a_key_the_grabber_does_not_withhold_is_never_withheld(hook):
    svc, front, decided = hook
    decided["withhold"] = False
    assert svc._suppress_predicate("w") is False


def test_the_router_s_own_question_is_not_changed(hook):
    # The router reads the mark the hook put on the press (services/
    # key_events): the foreground at routing time never undoes what the
    # hook decided at the key.
    svc, front, _ = hook
    svc._key_grabber.needs_focused_passthrough = False
    mark(svc, "w", svc._suppress_predicate("w"))      # the hook, game A in front
    front["hwnd"] = BROWSER
    assert svc._press_withheld("w") is True


def test_other_platforms_are_unchanged(hook, monkeypatch):
    svc, front, _ = hook
    monkeypatch.setattr(sys, "platform", "darwin")
    front["hwnd"] = BROWSER
    assert svc._suppress_predicate("w") is True
