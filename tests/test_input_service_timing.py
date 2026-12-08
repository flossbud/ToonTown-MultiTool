"""How long the input loop keeps a key before sending it on.

A key the strict router withholds from the game is re-sent by InputService's
loop, so what the loop waits is delay the player feels (found on macOS: one
focused toon, movement late and releases later still). Two rules:

- the loop rests ON the queue, so a key ends the rest (it used to sleep a
  tick and only then look);
- a release is held for auto-repeat pairs only where they can arrive: macOS
  and Windows repeat a held key as key-downs only, so there a release is sent
  in the pass that reads it; on X11 the key is read when its release is
  drained: up = a real release, sent at once; down = held and cancelled by
  its press; unknown = the 15 ms hold.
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
    # Microsoft: a held key gives "a number of WM_KEYDOWN ... messages in a
    # row", then a single WM_KEYUP; pynput's hook maps them one to one.
    ("win32", 0.0),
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


@pytest.mark.parametrize("platform", ["darwin", "win32"])
def test_the_stamp_names_the_timing_that_runs(svc, monkeypatch, platform):  # noqa: F811
    s, _eq, _sent = svc
    monkeypatch.setattr(mod, "sys", types.SimpleNamespace(platform=platform))
    assert s._timing_stamp() == "[Input] timing=wake-on-key tick=5ms release_hold=0ms"


def test_on_x11_the_stamp_says_whether_a_release_can_skip_the_hold(svc, monkeypatch):  # noqa: F811
    s, _eq, _sent = svc
    monkeypatch.setattr(mod, "sys", types.SimpleNamespace(platform="linux"))
    assert s._timing_stamp() == "[Input] timing=wake-on-key tick=5ms release_hold=15ms"
    s._xlib = _Keymap(False)
    assert s._timing_stamp() == ("[Input] timing=wake-on-key tick=5ms "
                                 "release_hold=15ms unless the key reads up")
    monkeypatch.setenv("TTMT_INPUT_LEGACY_TIMING", "1")
    assert s._timing_stamp() == "[Input] timing=legacy poll=5ms release_hold=15ms"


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


# ── X11: the key is read when its release is drained ────────────────────
class _Keymap:
    """The Xlib backend's key check, answering what the test says."""

    def __init__(self, reads):
        self.reads = reads
        self.asked = []

    def key_physically_down(self, keysym):
        self.asked.append(keysym)
        return self.reads

    def disconnect(self):
        pass


@pytest.fixture
def x11(svc, monkeypatch):  # noqa: F811
    """The loop on X11 with a keymap to ask (the fixture's own settings pick
    no Xlib backend, which would drop it at start)."""
    s, eq, sent = svc
    monkeypatch.setattr(mod, "sys", types.SimpleNamespace(platform="linux"))
    monkeypatch.setattr(InputService, "_apply_backend_setting", lambda self: None)
    s._xlib = _Keymap(False)
    return s, eq, sent, s._xlib


def _pressed(s, eq, sent):
    eq.put(("keydown", "w"))
    s.start()
    assert _wait_until(lambda: ("keydown", "200", "w") in sent)


def test_a_release_whose_key_reads_up_goes_out_in_the_pass_that_reads_it(x11, monkeypatch):
    """With a 5 s hold and a 0.4 s tick, the release can only be out within
    0.2 s if it was sent in the pass that read it."""
    s, eq, sent, keymap = x11
    monkeypatch.setattr(InputService, "AUTO_REPEAT_DEDUP_WINDOW", 5.0)
    monkeypatch.setattr(InputService, "LOOP_TICK", 0.4)
    _pressed(s, eq, sent)
    try:
        time.sleep(0.1)
        put_at = time.monotonic()
        eq.put(("keyup", "w"))
        assert _wait_until(lambda: ("keyup", "200", "w") in sent)
        assert time.monotonic() - put_at < 0.2
        assert keymap.asked == ["w"]
    finally:
        s.stop(wait=True)


def test_a_release_whose_key_reads_down_is_held_and_its_press_cancels_it(x11):
    """A release followed at once by a press of the same key, with the key
    down when the release is read: an auto-repeat's two halves, and neither
    goes out. The real release later reads up and goes out once."""
    s, eq, sent, keymap = x11
    _pressed(s, eq, sent)
    try:
        keymap.reads = True
        eq.put(("keyup", "w"))
        eq.put(("keydown", "w"))
        time.sleep(0.08)
        assert [c for c in sent if c[1] == "200"] == [("keydown", "200", "w")]
        keymap.reads = False
        eq.put(("keyup", "w"))
        assert _wait_until(lambda: ("keyup", "200", "w") in sent)
        time.sleep(0.05)
        assert [c for c in sent if c[1] == "200"] == [
            ("keydown", "200", "w"), ("keyup", "200", "w")]
    finally:
        s.stop(wait=True)


def test_a_release_whose_key_cannot_be_read_waits_the_whole_hold(x11, monkeypatch):
    s, eq, sent, keymap = x11
    monkeypatch.setattr(InputService, "AUTO_REPEAT_DEDUP_WINDOW", 0.3)
    keymap.reads = None
    _pressed(s, eq, sent)
    try:
        put_at = time.monotonic()
        eq.put(("keyup", "w"))
        time.sleep(0.1)
        assert ("keyup", "200", "w") not in sent
        assert _wait_until(lambda: ("keyup", "200", "w") in sent)
        assert time.monotonic() - put_at >= 0.28
        assert keymap.asked == ["w", "w"]      # drained, then the flush
    finally:
        s.stop(wait=True)


def test_a_held_release_is_read_when_drained_and_when_the_hold_ends_only(x11, monkeypatch):
    """A release read down whose press never comes waits out the hold through
    dozens of passes: read when drained and once more when the hold ends,
    never per pass. Still down then: dropped, as before (its real release
    comes as a release of its own)."""
    s, eq, sent, keymap = x11
    monkeypatch.setattr(InputService, "AUTO_REPEAT_DEDUP_WINDOW", 0.25)
    keymap.reads = True
    _pressed(s, eq, sent)
    try:
        eq.put(("keyup", "w"))
        for _ in range(50):                   # wake the loop: a pass each
            eq.put(("keydown", "x"))
            time.sleep(0.008)
        time.sleep(0.1)
        assert keymap.asked == ["w", "w"]
        assert ("keyup", "200", "w") not in sent
    finally:
        s.stop(wait=True)


def test_a_first_reading_that_was_wrong_delays_a_release_and_never_drops_it(x11, monkeypatch):
    """The key reads down when its release is drained (a keymap a moment
    behind) and up when the hold ends, and no press comes: the release goes
    out after the hold. A dropped release is a toon that keeps walking."""
    s, eq, sent, keymap = x11
    monkeypatch.setattr(InputService, "AUTO_REPEAT_DEDUP_WINDOW", 0.2)
    _pressed(s, eq, sent)
    try:
        keymap.reads = True
        put_at = time.monotonic()
        eq.put(("keyup", "w"))
        assert _wait_until(lambda: keymap.asked == ["w"])
        keymap.reads = False
        assert _wait_until(lambda: ("keyup", "200", "w") in sent)
        assert time.monotonic() - put_at >= 0.18
        assert keymap.asked == ["w", "w"]
        assert [c for c in sent if c[1] == "200"] == [
            ("keydown", "200", "w"), ("keyup", "200", "w")]
    finally:
        s.stop(wait=True)


def test_legacy_timing_holds_a_release_whose_key_reads_up(x11, monkeypatch):
    """TTMT_INPUT_LEGACY_TIMING=1: the old rule, the key read only after the
    hold."""
    s, eq, sent, keymap = x11
    monkeypatch.setenv("TTMT_INPUT_LEGACY_TIMING", "1")
    monkeypatch.setattr(InputService, "AUTO_REPEAT_DEDUP_WINDOW", 0.3)
    _pressed(s, eq, sent)
    try:
        put_at = time.monotonic()
        eq.put(("keyup", "w"))
        time.sleep(0.1)
        assert ("keyup", "200", "w") not in sent
        assert _wait_until(lambda: ("keyup", "200", "w") in sent)
        assert time.monotonic() - put_at >= 0.28
        assert keymap.asked == ["w"]
    finally:
        s.stop(wait=True)
