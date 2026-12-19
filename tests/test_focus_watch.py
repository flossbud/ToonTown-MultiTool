"""The focus thread is watched (security audit area 3, finding 2).

Every reader of the focus (the router, the keyboard hook, the X11 grab, the
hotkeys) gets it from the window manager's poll thread. That loop had no
guard: one error and the thread ended, the focus stayed on the game it was
last on, and the Windows hook went on taking the keyset's keys typed in any
program (on X11 with strict routing, the whole keyboard stayed grabbed). The
fail-open watch looked at the router thread only (the auditor's proof 5).

Now an error in a pass is caught and logged once per place and the loop goes
on; a focus that has not been read in full for FOCUS_SILENT_S (the thread
dead, or a read that fails every time, or one that never returns) reports
the key router down, which withholds nothing.
"""

import queue
import threading
import time
from unittest.mock import MagicMock

import pytest
from PySide6.QtCore import QCoreApplication

from services.input_service import InputService
from services.window_manager import WindowManager

pytestmark = pytest.mark.filterwarnings(
    "ignore::pytest.PytestUnhandledThreadExceptionWarning")


def _until(cond, timeout=3.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        QCoreApplication.processEvents()
        if cond():
            return True
        time.sleep(0.01)
    return cond()


@pytest.fixture
def wms(qapp):
    made = []

    def make(reads, silent=0.4):
        wm = WindowManager()
        wm.FOCUS_SILENT_S = silent
        wm._detection_enabled = True
        wm.ttr_window_ids = ["4242", "4343"]
        wm.assign_windows = lambda: None
        wm.refresh_geometry = lambda: None
        it = iter(reads)

        def read_active():
            step = next(it, None)
            if isinstance(step, BaseException):
                raise step
            if callable(step):
                return step()
            if step is None:
                raise RuntimeError("an error on the focus thread (test)")
            return step

        wm._read_active = read_active
        made.append(wm)
        return wm

    yield make
    for wm in made:
        wm.stop()


def test_an_error_in_a_pass_does_not_end_the_focus_thread(wms, capsys):
    # Before: the thread ended at the first error, and the focus stayed on
    # 4242 for good (proof 5).
    wm = wms([("4242", False)] + [RuntimeError("boom (test)")] * 3 + [("4343", False)] * 1000)
    wm.start()
    assert _until(lambda: wm.get_active_window() == "4343")
    assert wm._thread.is_alive()
    out = capsys.readouterr().out
    assert out.count("the focus watch caught RuntimeError") == 1     # once per place
    assert wm.focus_watch_problem(time.monotonic()) is None


def test_a_focus_that_is_never_read_again_is_reported(wms):
    wm = wms([("4242", False)])          # every read after the first fails
    wm.start()
    assert _until(lambda: wm.get_active_window() == "4242")
    assert wm.focus_watch_problem(time.monotonic()) is None
    assert _until(lambda: wm.focus_watch_problem(time.monotonic()) is not None, timeout=2.0)
    assert wm.focus_watch_problem(time.monotonic()).startswith("the focus has not been read for")
    assert wm._thread.is_alive()


def test_a_read_that_never_returns_is_reported(wms):
    stuck = threading.Event()
    wm = wms([("4242", False), lambda: (stuck.wait(5), ("4242", False))[1]])
    wm.start()
    assert _until(lambda: wm.focus_watch_problem(time.monotonic()) is not None, timeout=2.0)
    stuck.set()
    assert _until(lambda: wm.focus_watch_problem(time.monotonic()) is None)


def test_a_slow_window_scan_is_given_longer_and_then_reported(wms):
    # The scan runs between two reads on the same thread; a slow one (a loaded
    # Wayland session) must not stop the toons, one that never returns must.
    wm = wms([("4242", False)] * 100000, silent=0.3)
    wm.FOCUS_SCAN_SILENT_S = 1.0
    scanning = threading.Event()
    free = threading.Event()

    def slow_scan():
        scanning.set()
        free.wait(5)

    wm.assign_windows = slow_scan
    wm.start()
    assert scanning.wait(3)
    time.sleep(0.6)                                    # past FOCUS_SILENT_S
    assert wm.focus_watch_problem(time.monotonic()) is None
    assert _until(lambda: wm.focus_watch_problem(time.monotonic()) is not None, timeout=2.0)
    assert wm.focus_watch_problem(time.monotonic()).startswith(
        "the window scan has not finished for")
    free.set()
    wm.assign_windows = lambda: None
    assert _until(lambda: wm.focus_watch_problem(time.monotonic()) is None)


def test_a_focus_thread_that_ended_is_reported(wms):
    wm = wms([("4242", False), SystemExit()])      # nothing a pass catches
    wm.start()
    assert _until(lambda: not wm._thread.is_alive())
    assert wm.focus_watch_problem(time.monotonic()) == "the focus watch has stopped"


def test_a_watch_that_was_itself_held_up_waits_again(wms):
    wm = wms([("4242", False)])
    wm.start()
    time.sleep(0.6)
    now = time.monotonic()
    assert wm.focus_watch_problem(now) is not None
    assert wm.focus_watch_problem(now, since=now - 0.1) is None


def test_a_stopped_or_unstarted_focus_thread_is_no_fault(wms):
    wm = wms([("4242", False)] * 1000)
    assert wm.focus_watch_problem(time.monotonic()) is None
    wm.start()
    wm.stop()
    assert wm.focus_watch_problem(time.monotonic() + 60) is None


def test_with_detection_off_nothing_is_reported(wms):
    wm = wms([])
    wm._detection_enabled = False
    wm.start()
    time.sleep(0.6)
    assert wm.focus_watch_problem(time.monotonic()) is None


def test_a_slow_gap_is_said_in_the_log_once_per_period(wms, capsys):
    wm = wms([("4242", False)] * 1000, silent=5.0)
    wm.FOCUS_SLOW_S = 0.05
    wm._focus_read_at = time.monotonic()
    wm._focus_read(time.monotonic() + 0.2)
    wm._focus_read(time.monotonic() + 0.5)
    lines = [ln for ln in capsys.readouterr().out.splitlines() if "focus was not read" in ln]
    assert len(lines) == 1 and lines[0].startswith("[Windows] the focus was not read for")


# ── the router watch reads it: fail open ────────────────────────────────

def _service(wm):
    settings = MagicMock()
    settings.get.side_effect = lambda key, default=None: default
    q = queue.Queue(maxsize=200)
    svc = InputService(
        window_manager=wm,
        get_enabled_toons=lambda: [True, True],
        get_movement_modes=lambda: ["WASD", "WASD"],
        get_event_queue_func=lambda: q,
        settings_manager=settings,
    )
    svc._xlib = MagicMock()
    return svc


@pytest.fixture
def services(qapp):
    made = []
    yield made
    for svc in made:
        svc._watchdog_stop.set()
        svc.stop(wait=True)


def test_the_router_is_reported_down_when_the_focus_is_no_longer_read(wms, services):
    # The auditor's chain: the focus thread fails while a game has the focus.
    wm = wms([("4242", False)])
    svc = _service(wm)
    services.append(svc)
    reported = []
    svc.router_failed.connect(reported.append)
    wm.start()
    svc.start()
    assert _until(lambda: reported, timeout=3.0)
    assert reported[0].startswith("the focus has not been read for")
    assert svc._router_down()
    assert svc._should_consume_grabbed_key("Up") is False       # nothing withheld
    assert svc.routes_hotkeys() is False


def test_the_router_is_reported_down_when_the_focus_thread_ended(wms, services):
    wm = wms([("4242", False), SystemExit()])
    svc = _service(wm)
    services.append(svc)
    reported = []
    svc.router_failed.connect(reported.append)
    wm.start()
    svc.start()
    assert _until(lambda: reported == ["the focus watch has stopped"], timeout=3.0)
    # Starting the toons again starts the focus thread again.
    wm._read_active = lambda: ("4242", False)
    assert svc.recover_router() is True
    assert wm._thread.is_alive() and not svc._router_down()


def test_a_focus_still_not_read_keeps_the_router_down(wms, services):
    wm = wms([("4242", False)])
    svc = _service(wm)
    services.append(svc)
    wm.start()
    svc.start()
    assert _until(lambda: svc._router_failure is not None, timeout=3.0)
    assert svc.recover_router() is False


def test_a_live_focus_thread_is_not_reported(wms, services):
    wm = wms([("4242", False)] * 100000)
    svc = _service(wm)
    services.append(svc)
    reported = []
    svc.router_failed.connect(reported.append)
    wm.start()
    svc.start()
    time.sleep(1.0)
    QCoreApplication.processEvents()
    assert reported == [] and not svc._router_down()


def test_a_window_manager_without_the_watch_is_no_fault(qapp, services):
    wm = MagicMock()                      # other tests' fakes: never a failure
    wm.get_active_window.return_value = None
    wm.get_window_ids.return_value = []
    svc = _service(wm)
    assert svc._focus_watch_problem(time.monotonic()) is None


def test_restarting_watcher_cannot_authorize_grabs_before_first_read(monkeypatch):
    wm = WindowManager()
    wm._watch_started_at = time.monotonic()
    wm._focus_read(time.monotonic())
    epoch = time.monotonic()
    hold = threading.Event()
    monkeypatch.setattr(wm, "_poll_loop", lambda: hold.wait(3))
    wm.start()
    try:
        assert not wm.focus_read_since(epoch)
        assert wm.focus_watch_problem(time.monotonic()) is None
        wm._focus_read(time.monotonic())
        assert wm.focus_read_since(epoch)
    finally:
        hold.set()
        wm._thread.join(2)
