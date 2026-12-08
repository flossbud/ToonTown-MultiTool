"""How long the input loop keeps a key before sending it on.

A key the strict router withholds from the game is re-sent by InputService's
loop, so what the loop waits is delay the player feels (found on macOS: one
focused toon, movement late and releases later still). Two rules:

- the loop rests ON the queue, so a key ends the rest (it used to sleep a
  tick and only then look);
- a release is held for X11's auto-repeat pairs only where auto-repeat
  arrives as pairs; on macOS it is sent in the pass that reads it.
"""
from __future__ import annotations

import threading
import time
import types

import pytest

from services import input_service as mod
from services.input_service import InputService
from tests.test_input_service_autorepeat_dedup import svc  # noqa: F401  (the loop fixture)


def _wait_until(predicate, limit=2.0):
    end = time.monotonic() + limit
    while time.monotonic() < end:
        if predicate():
            return True
        time.sleep(0.0005)
    return False


# ── the rest between passes ─────────────────────────────────────────────
def test_a_key_ends_the_rest_long_before_the_tick(svc):  # noqa: F811
    s, eq, _sent = svc
    threading.Timer(0.03, lambda: eq.put(("keydown", "w"))).start()
    started = time.monotonic()
    s._wait_for_key(eq, 2.0)
    took = time.monotonic() - started
    assert 0.02 < took < 1.0, took
    assert not eq.empty()                     # the key is still there to read


def test_a_waiting_key_means_no_rest_at_all(svc):  # noqa: F811
    s, eq, _sent = svc
    eq.put(("keydown", "w"))
    started = time.monotonic()
    s._wait_for_key(eq, 2.0)
    assert time.monotonic() - started < 0.5


def test_with_no_key_the_rest_lasts_the_tick(svc):  # noqa: F811
    s, eq, _sent = svc
    started = time.monotonic()
    s._wait_for_key(eq, 0.05)
    assert time.monotonic() - started >= 0.045


def test_a_queue_that_cannot_be_waited_on_is_slept_on(svc):  # noqa: F811
    s, _eq, _sent = svc
    started = time.monotonic()
    s._wait_for_key(object(), 0.03)
    assert time.monotonic() - started >= 0.025


def test_the_loop_sends_a_press_without_waiting_for_its_tick(svc, monkeypatch):  # noqa: F811
    """With a tick of 0.4 s, a press put in the queue still goes out at once:
    the loop was woken by the key, not by the clock."""
    s, eq, sent = svc
    monkeypatch.setattr(InputService, "LOOP_TICK", 0.4)
    s.start()
    try:
        time.sleep(0.15)                      # the loop is resting on the queue
        put_at = time.monotonic()
        eq.put(("keydown", "w"))
        assert _wait_until(lambda: ("keydown", "200", "w") in sent)
        assert time.monotonic() - put_at < 0.2
    finally:
        s.stop(wait=True)


def test_legacy_timing_sleeps_the_tick_whatever_arrives(svc, monkeypatch):  # noqa: F811
    s, eq, _sent = svc
    monkeypatch.setenv("TTMT_INPUT_LEGACY_TIMING", "1")
    eq.put(("keydown", "w"))
    started = time.monotonic()
    s._wait_for_key(eq, 0.05)
    assert time.monotonic() - started >= 0.045


# ── the hold on a release ───────────────────────────────────────────────
@pytest.mark.parametrize("platform, hold", [
    ("darwin", 0.0),
    ("linux", InputService.AUTO_REPEAT_DEDUP_WINDOW),
    ("win32", InputService.AUTO_REPEAT_DEDUP_WINDOW),   # unchanged until measured there
])
def test_a_release_is_held_only_where_auto_repeat_comes_in_pairs(svc, monkeypatch,  # noqa: F811
                                                                platform, hold):
    s, _eq, _sent = svc
    monkeypatch.setattr(mod, "sys", types.SimpleNamespace(platform=platform))
    assert s._release_hold() == hold


def test_legacy_timing_holds_a_release_on_macos_too(svc, monkeypatch):  # noqa: F811
    s, _eq, _sent = svc
    monkeypatch.setattr(mod, "sys", types.SimpleNamespace(platform="darwin"))
    monkeypatch.setenv("TTMT_INPUT_LEGACY_TIMING", "1")
    assert s._release_hold() == InputService.AUTO_REPEAT_DEDUP_WINDOW
    assert "timing=legacy" in s._timing_stamp() and "release_hold=15ms" in s._timing_stamp()


def test_the_stamp_names_the_timing_that_runs(svc, monkeypatch):  # noqa: F811
    s, _eq, _sent = svc
    monkeypatch.setattr(mod, "sys", types.SimpleNamespace(platform="darwin"))
    assert s._timing_stamp() == "[Input] timing=wake-on-key tick=5ms release_hold=0ms"


def test_with_no_hold_a_release_goes_out_in_the_pass_that_reads_it(svc, monkeypatch):  # noqa: F811
    """The macOS rule, driven through the real loop: with a 0.4 s tick the
    release cannot be waiting for a later pass if it is out within 0.2 s."""
    s, eq, sent = svc
    monkeypatch.setattr(InputService, "LOOP_TICK", 0.4)
    monkeypatch.setattr(InputService, "_release_hold", lambda self: 0.0)
    eq.put(("keydown", "w"))
    s.start()
    try:
        assert _wait_until(lambda: ("keydown", "200", "w") in sent)
        time.sleep(0.1)
        put_at = time.monotonic()
        eq.put(("keyup", "w"))
        assert _wait_until(lambda: ("keyup", "200", "w") in sent)
        assert time.monotonic() - put_at < 0.2
    finally:
        s.stop(wait=True)


def test_with_the_hold_a_release_still_waits_for_its_pair(svc, monkeypatch):  # noqa: F811
    """X11 keeps its guard: a release followed at once by a press of the
    same key is auto-repeat, and neither half goes out."""
    s, eq, sent = svc
    eq.put(("keydown", "w"))
    s.start()
    try:
        assert _wait_until(lambda: ("keydown", "200", "w") in sent)
        eq.put(("keyup", "w"))
        eq.put(("keydown", "w"))
        time.sleep(0.08)
        assert [c for c in sent if c[1] == "200"] == [("keydown", "200", "w")]
    finally:
        s.stop(wait=True)
