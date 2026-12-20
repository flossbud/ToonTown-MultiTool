"""While a chat line is open, each repeat of a typing or edit key that the
focused window gets is posted once to each background line, the way its
press was, and nothing else repeats it (InputService._fsm_repeat).

Found by the stand-in chat check (case U, part b): a held 'x' typed once in
the background lines while the focused line got 17 (the repeats were
dropped as duplicates), and a held BackSpace deleted 10-11 characters in the
focused line and 8 in the others (the router's own timer, 0.4 s then every
50 ms, against the keyboard's delay and rate).
"""
from __future__ import annotations

import queue
import sys
import time

import pytest

from tests.key_event_helpers import HookQueue, bind, record_chat_delivery


def _router(monkeypatch, q):
    monkeypatch.setattr(sys, "platform", "freebsd14")   # no platform grabber
    from tests.test_input_service_instant_action import _svc
    svc, sent, _ = _svc(monkeypatch, queue_obj=q)
    bind(svc)
    return svc, sent


def _run(svc, q, steps):
    """steps: events, or a float to sleep that long with the loop running."""
    svc.start()
    try:
        for step in steps:
            if isinstance(step, float):
                time.sleep(step)
                continue
            q.put(step)
        deadline = time.monotonic() + 1.0
        while time.monotonic() < deadline and not q.empty():
            time.sleep(0.005)
        time.sleep(0.08)
    finally:
        svc.stop(wait=True)


def _taps(sent, win, keysym):
    return len([1 for a, w, k in sent if w == win and a == "key" and k == keysym])


OPEN = [("keydown", "Return"), ("keyup", "Return"), 0.05]


def test_a_held_letter_repeats_in_every_background_line(monkeypatch):
    q = HookQueue()
    svc, sent = _router(monkeypatch, q)
    _run(svc, q, OPEN + [("keydown", "x")] + [("keyrepeat", "x")] * 16
         + [("keyup", "x")])
    assert _taps(sent, "w2", "x") == 17
    assert _taps(sent, "w3", "x") == 17


def test_a_held_backspace_deletes_as_often_as_the_keyboard_repeats(monkeypatch):
    q = HookQueue()
    svc, sent = _router(monkeypatch, q)
    _run(svc, q, OPEN + [("keydown", "BackSpace")] + [("keyrepeat", "BackSpace")] * 9
         + [("keyup", "BackSpace")])
    assert _taps(sent, "w2", "BackSpace") == 10
    assert _taps(sent, "w3", "BackSpace") == 10


def test_in_a_line_nothing_else_repeats_backspace(monkeypatch):
    """No repeat comes from the keyboard (a hold shorter than its delay, or
    a slow repeat): the background lines get the press alone, however long
    the key stays down."""
    q = HookQueue()
    svc, sent = _router(monkeypatch, q)
    _run(svc, q, OPEN + [("keydown", "BackSpace"), 0.7, ("keyup", "BackSpace")])
    assert _taps(sent, "w2", "BackSpace") == 1


def test_outside_a_line_the_backspace_timer_still_repeats(monkeypatch):
    """Unchanged outside a line: on X11 under the grab that timer is the
    focused window's only BackSpace repeat."""
    q = HookQueue()
    svc, sent = _router(monkeypatch, q)
    _run(svc, q, [("keydown", "BackSpace"), 0.7, ("keyup", "BackSpace")])
    assert _taps(sent, "w2", "BackSpace") > 1


def test_x11_repeats_come_as_a_release_and_a_press(monkeypatch):
    """The X server repeats a held key as a release and a press; the press
    that finds its release still buffered is a repeat."""
    q = HookQueue()
    svc, sent = _router(monkeypatch, q)
    pairs = [("keyup", "x"), ("keydown", "x")] * 5
    _run(svc, q, OPEN + [("keydown", "x")] + pairs + [0.05, ("keyup", "x")])
    assert _taps(sent, "w2", "x") == 6


def test_a_capital_repeats_as_a_capital(monkeypatch):
    q = HookQueue()
    svc, _ = _router(monkeypatch, q)
    sent = record_chat_delivery(monkeypatch, svc)
    _run(svc, q, OPEN + [("keydown", "Shift_L"), ("keydown", "x"),
                         ("keyrepeat", "x"), ("keyrepeat", "x"),
                         ("keyup", "x"), ("keyup", "Shift_L")])
    # The ledger blocks a separate Shift down in an open line. Every
    # delivered tap carries Shift itself. The release still passes.
    assert sent == [(action, win, key, mods)
                    for action, key, mods in [
                        ("key", "Return", None),
                        *([("key", "x", ["shift"])] * 3),
                        ("keyup", "Shift_L", None),
                        ("key", "Escape", None)]
                    for win in ("w2", "w3")]


def test_outside_a_line_a_letter_does_not_repeat_in_the_background(monkeypatch):
    q = HookQueue()
    svc, sent = _router(monkeypatch, q)
    _run(svc, q, [("keydown", "x")] + [("keyrepeat", "x")] * 5 + [("keyup", "x")])
    assert _taps(sent, "w2", "x") <= 1


def test_after_the_send_its_repeats_stop(monkeypatch):
    """Enter sends the line with the letter still held: its later repeats
    reach no background line (the focused line is closed too)."""
    q = HookQueue()
    svc, sent = _router(monkeypatch, q)
    _run(svc, q, OPEN + [("keydown", "x"), ("keyrepeat", "x"),
                         ("keydown", "Return"), ("keyup", "Return"),
                         ("keyrepeat", "x"), ("keyrepeat", "x"), ("keyup", "x")])
    assert _taps(sent, "w2", "x") == 2
