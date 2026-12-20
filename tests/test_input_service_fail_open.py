"""The key router survives a failing pass, and fails open when it is down.

Case N, W1: a key-up posted to a game window that had just closed raised in
the input thread and ended it. The key-ups after the failing one never went
out (a toon walked on), and the keyboard hook went on withholding the routed
keys with nothing left to deliver them: no key reached any game, the focused
one included, until the app was restarted.

  - a pass that raises is reported (once per place), every key the router
    holds down gets its key-up, and the loop goes on;
  - a send that raises does not stop the sends after it;
  - a router that is down (its thread ended, or no pass finished for
    ROUTER_STALL_S) withholds nothing: the hook's decision and the grabs
    read it, the watch reports it, and the session stops the broadcast.
"""

import queue
import threading
import time
from unittest.mock import MagicMock

import pytest
from PySide6.QtCore import QCoreApplication, Signal

from services.input_service import InputService
from tests.key_event_helpers import HookQueue, bind
import tests.toon_session_harness as harness

# Some cases end the router thread on purpose (SystemExit, which no pass
# catches); pytest reports any thread that ends that way.
pytestmark = pytest.mark.filterwarnings(
    "ignore::pytest.PytestUnhandledThreadExceptionWarning")


class _FakeWindowManager:
    def __init__(self, window_ids, active):
        self._ids = list(window_ids)
        self._active = active

    def get_active_window(self):
        return self._active

    _get_active = get_active_window

    def get_window_ids(self):
        return list(self._ids)

    def assign_windows(self):
        pass


class _FakeGrabber:
    def __init__(self):
        self.calls = []

    def install_grabs(self, **kwargs):
        self.calls.append("install")

    def uninstall_grabs(self):
        self.calls.append("uninstall")

    def stop(self):
        self.calls.append("stop")


def _service(window_ids=("1001", "1002", "1003"), active="1001"):
    wm = _FakeWindowManager(window_ids, active)
    settings = MagicMock()
    settings.get.side_effect = lambda key, default=None: (
        "1001" if key == "multitool_window_id" else default)
    q = HookQueue(maxsize=200)
    svc = InputService(
        window_manager=wm,
        get_enabled_toons=lambda: [True] * len(window_ids),
        get_movement_modes=lambda: ["WASD"] * len(window_ids),
        get_event_queue_func=lambda: q,
        settings_manager=settings,
    )
    svc._xlib = MagicMock()
    svc._xlib.send_keydown.return_value = True
    svc._xlib.send_keyup.return_value = True
    svc._xlib.send_key.return_value = True
    bind(svc)
    return svc, q


def _until(cond, timeout=2.0):
    """Wait for cond(), running the event loop: router_failed comes from the
    watch's thread, so Qt queues it to this one."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        QCoreApplication.processEvents()
        if cond():
            return True
        time.sleep(0.005)
    return cond()


def _keyups(svc, key):
    return [c.args[0] for c in svc._xlib.send_keyup.call_args_list if c.args[1] == key]


def _keydowns(svc, key):
    return [c.args[0] for c in svc._xlib.send_keydown.call_args_list if c.args[1] == key]


@pytest.fixture
def started(qapp):
    services = []

    def _start(svc):
        services.append(svc)
        svc.start()
        return svc

    yield _start
    for svc in services:
        svc._watchdog_stop.set()
        svc.stop(wait=True)


# ── (b) the loop survives a pass that raises ─────────────────────────────

def test_a_pass_that_raises_releases_every_held_key_and_goes_on(started, capsys):
    svc, q = _service()
    release = svc.holds.release
    failures = []

    def release_once_failing(key):
        if not failures:
            failures.append(key)
            raise RuntimeError("an unforeseen fault")
        return release(key)

    svc.holds.release = release_once_failing
    q.put(("keydown", "Delete"))
    q.put(("keydown", "Insert"))
    started(svc)
    assert _until(lambda: _keydowns(svc, "Insert") == ["1002", "1003"])

    q.put(("keyup", "Delete"))          # its dispatch raises
    assert _until(lambda: failures and len(svc.holds) == 0)
    # Both held keys got their key-up in every background game, the one
    # whose own release failed included.
    assert _until(lambda: sorted(_keyups(svc, "Delete")) == ["1002", "1003"])
    assert sorted(_keyups(svc, "Insert")) == ["1002", "1003"]
    assert svc.thread.is_alive()

    # The loop goes on: the next key is routed as before.
    q.put(("keydown", "End"))
    q.put(("keyup", "End"))
    assert _until(lambda: _keyups(svc, "End") == ["1002", "1003"])
    assert _keydowns(svc, "End") == ["1002", "1003"]
    assert not svc._router_down()
    out = capsys.readouterr().out
    assert out.count("caught RuntimeError") == 1
    assert "test_input_service_fail_open.py:" in out
    assert "an unforeseen fault" not in out  # exception text may include the key


def test_the_same_fault_is_reported_once(started, capsys):
    svc, q = _service()
    calls = []

    def always_failing(key):
        calls.append(key)
        raise RuntimeError("the same fault")

    svc.holds.release = always_failing
    started(svc)
    for key in ("Delete", "Insert", "End"):
        q.put(("keydown", key))
        q.put(("keyup", key))
    # The router counts a fault after the call raised: wait for the count,
    # not only for the third call.
    assert _until(lambda: len(calls) == 3 and sum(svc._router_errors.values()) == 3)
    out = capsys.readouterr().out
    assert out.count("caught RuntimeError") == 1
    assert svc.thread.is_alive()


def test_a_send_that_raises_does_not_stop_the_sends_after_it(started):
    svc, q = _service()

    def keyup(win, keysym):
        if win == "1002":
            raise RuntimeError("this window cannot take it")
        return True

    svc._xlib.send_keyup.side_effect = keyup
    q.put(("keydown", "Delete"))
    started(svc)
    assert _until(lambda: _keydowns(svc, "Delete") == ["1002", "1003"])
    q.put(("keyup", "Delete"))
    assert _until(lambda: _keyups(svc, "Delete") == ["1002", "1003"])
    assert len(svc.holds) == 0
    assert svc.thread.is_alive()


# ── (c) a router that is down withholds nothing ──────────────────────────

def _give_grabber(svc, monkeypatch):
    grabber = _FakeGrabber()
    svc._key_grabber = grabber
    monkeypatch.setattr(svc, "_start_key_grabber", lambda: None)
    return grabber


def test_a_router_whose_thread_ended_withholds_nothing(started, monkeypatch):
    svc, q = _service()
    grabber = _give_grabber(svc, monkeypatch)
    reported = []
    svc.router_failed.connect(reported.append)
    started(svc)
    # Something no pass can catch ends the thread.
    monkeypatch.setattr(svc, "should_send_input",
                        lambda: (_ for _ in ()).throw(SystemExit()))
    assert _until(lambda: not svc.thread.is_alive())
    # At once, before the watch has looked: nothing withheld, no hotkey
    # handed to a queue nobody reads.
    assert svc._router_down()
    assert svc._should_consume_grabbed_key("Up") is False
    assert svc.routes_hotkeys() is False
    # The watch reports it and lets the grabs go.
    assert _until(lambda: reported == ["the key router has stopped"])
    assert "uninstall" in grabber.calls
    assert svc._routing_decision("1001").reason == "the key router is down"


def test_the_queue_is_emptied_while_the_router_is_down(started, monkeypatch):
    svc, q = _service()
    started(svc)
    monkeypatch.setattr(svc, "should_send_input",
                        lambda: (_ for _ in ()).throw(SystemExit()))
    assert _until(lambda: svc._router_failure is not None)
    for _ in range(200):
        q.put_nowait(("keydown", "Up"))
    # The hook puts with a timeout: a full queue would hold every key up.
    assert _until(lambda: q.empty(), timeout=1.0)


def test_a_router_whose_every_pass_fails_ends_and_withholds_nothing(started, monkeypatch,
                                                                    capsys):
    """A fault that fails every pass (here a window manager without
    get_active_window, as a test's fake had) is not one failed dispatch: the
    router ends once no pass has finished for ROUTER_STALL_S. Left looping,
    a process that never stopped it could not exit."""
    svc, q = _service()
    monkeypatch.setattr(InputService, "ROUTER_STALL_S", 0.3)
    del svc.window_manager.__class__.get_active_window
    try:
        started(svc)
        assert _until(lambda: not svc.thread.is_alive(), timeout=2.0)
        assert svc._router_down()
        assert svc._should_consume_grabbed_key("Up") is False
        out = capsys.readouterr().out
        assert out.count("caught AttributeError") == 1
        assert "each one failed: it stops" in out
    finally:
        svc.window_manager.__class__.get_active_window = _FakeWindowManager._get_active
    assert svc.recover_router() is True     # starting the toons again starts a new one
    assert _until(lambda: svc.thread.is_alive())


def test_a_router_that_stops_finishing_passes_is_reported(started, monkeypatch):
    svc, q = _service()
    monkeypatch.setattr(InputService, "ROUTER_STALL_S", 0.4)
    reported = []
    svc.router_failed.connect(reported.append)
    started(svc)
    stuck = threading.Event()
    free = threading.Event()

    def blocks():
        stuck.set()
        free.wait(5)
        return False

    monkeypatch.setattr(svc, "should_send_input", blocks)
    assert stuck.wait(1)
    assert _until(lambda: reported, timeout=2.0)
    assert reported[0].startswith("the key router has not finished a pass for")
    assert svc._should_consume_grabbed_key("Up") is False
    # Still stuck: starting the toons again keeps it down.
    assert svc.recover_router() is False
    free.set()
    monkeypatch.setattr(svc, "should_send_input", lambda: False)
    assert _until(lambda: time.monotonic() - svc._loop_turned_at < 0.1)
    assert svc.recover_router() is True
    assert not svc._router_down()


def test_recover_starts_a_new_router(started, monkeypatch):
    svc, q = _service()
    started(svc)
    first = svc.thread
    monkeypatch.setattr(svc, "should_send_input",
                        lambda: (_ for _ in ()).throw(SystemExit()))
    assert _until(lambda: svc._router_failure is not None)
    monkeypatch.undo()
    assert svc.recover_router() is True
    assert svc.thread is not first and svc.thread.is_alive()
    assert not svc._router_down()
    q.put(("keydown", "Delete"))
    q.put(("keyup", "Delete"))
    assert _until(lambda: _keyups(svc, "Delete") == ["1002", "1003"])


def test_a_live_router_is_not_reported(started):
    svc, q = _service()
    reported = []
    svc.router_failed.connect(reported.append)
    started(svc)
    time.sleep(3 * InputService.ROUTER_WATCH_S)
    assert reported == []
    assert not svc._router_down()


def test_a_stopped_router_is_not_a_failure(started):
    svc, q = _service()
    reported = []
    svc.router_failed.connect(reported.append)
    started(svc)
    svc.stop(wait=True)
    time.sleep(3 * InputService.ROUTER_WATCH_S)
    assert reported == []


# ── the session stops the broadcast ──────────────────────────────────────

class _RouterStub(harness.StubInputService):
    router_failed = Signal(str)

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.recovers = True

    def recover_router(self):
        self.calls.append("recover")
        return self.recovers


@pytest.fixture
def rig(qapp, tmp_path, monkeypatch):
    monkeypatch.setenv("TTMT_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setattr(harness, "StubInputService", _RouterStub)
    rig = harness.Rig(tmp_path)
    rig.wm.set_windows(["a", "b"])
    yield rig
    rig.close()


def test_a_router_down_stops_the_broadcast(rig):
    assert rig.session.is_running()
    rig.input.router_failed.emit("the key router has stopped")
    assert not rig.session.is_running()
    assert rig.session._get_enabled_toons() == [False] * 4
    assert any("The key router has stopped: the broadcast is stopped" in m
               for m in rig.logs)


def test_starting_again_recovers_the_router_first(rig):
    rig.input.router_failed.emit("the key router has stopped")
    rig.session.toggle_running()
    assert rig.input.calls[-1] == "recover"
    assert rig.session.is_running()


def test_a_router_still_stuck_keeps_the_broadcast_stopped(rig):
    rig.input.router_failed.emit("the key router has not finished a pass for 2.3 s")
    rig.input.recovers = False
    rig.session.toggle_running()
    assert not rig.session.is_running()
    assert any("still stuck" in m for m in rig.logs)
