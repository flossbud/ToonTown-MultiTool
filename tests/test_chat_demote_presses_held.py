"""When the chat gate demotes a capture (it decides the player is playing,
not typing), the keys still held are pressed for the background toons at
once, and released at their key-up (InputService._press_held_after_demote).
The focused game has the key natively; when its toon's keyset sends another
key for it (WASD w goes out as Up), that key is pressed there too.

Found by the stand-in chat check (case U, part f): w held with every toon on
WASD, or Up and Left held together, ended the capture, but only the focused
toon walked; the background toons stayed still until the keys were pressed
again.
"""
from __future__ import annotations

import queue
import sys
import time

from tests.key_event_helpers import HookQueue, bind


def _router(monkeypatch, q, **kwargs):
    monkeypatch.setattr(sys, "platform", "freebsd14")   # no platform grabber
    from tests.test_input_service_instant_action import _svc
    svc, sent, _ = _svc(monkeypatch, queue_obj=q, **kwargs)
    bind(svc)
    return svc, sent


def _run(svc, q, steps):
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


OPEN = [("keydown", "Return"), ("keyup", "Return"), 0.05]


def _to(sent, win):
    return [(a, k) for a, w, k in sent if w == win and a in ("keydown", "keyup")]


def test_two_arrows_held_together_walk_the_background_toons(monkeypatch):
    q = HookQueue()
    svc, sent = _router(monkeypatch, q)
    _run(svc, q, OPEN + [("keydown", "Up"), ("keydown", "Left"), 0.7,
                         ("keyup", "Up"), ("keyup", "Left")])
    for win in ("w2", "w3"):
        moves = _to(sent, win)
        assert ("keydown", "Up") in moves and ("keydown", "Left") in moves, moves
        assert moves.index(("keyup", "Up")) > moves.index(("keydown", "Up"))
        assert moves.index(("keyup", "Left")) > moves.index(("keydown", "Left"))
    # the focused game holds Up and Left natively: nothing sent to it
    assert not [m for m in _to(sent, "w1") if m[0] == "keydown"], _to(sent, "w1")


def test_w_held_on_wasd_walks_every_toon(monkeypatch):
    q = HookQueue()
    svc, sent = _router(monkeypatch, q, assignments=[1, 1, 1])
    _run(svc, q, OPEN + [("keydown", "w"), 1.0, ("keyup", "w")])
    # forward, sent as the game's own (Default set) key for it, the focused
    # game included: it took the native w as nothing
    for win in ("w1", "w2", "w3"):
        assert _to(sent, win)[-2:] == [("keydown", "Up"), ("keyup", "Up")], _to(sent, win)


def test_a_key_held_across_a_send_is_not_pressed(monkeypatch):
    """Enter closes the line: the player's close, not a demote."""
    q = HookQueue()
    svc, sent = _router(monkeypatch, q)
    _run(svc, q, OPEN + [("keydown", "Up"), 0.1, ("keydown", "Return"),
                         ("keyup", "Return"), 0.3, ("keyup", "Up")])
    assert ("keydown", "Up") not in _to(sent, "w2")
