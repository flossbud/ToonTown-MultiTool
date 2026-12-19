"""The GUI can abandon a worker, but it cannot touch that worker's Display."""
import os
import threading
from types import SimpleNamespace

import pytest

pytest.importorskip("Xlib")
from services import global_hotkeys
from utils import x11_movement_grabber


# Capture before the autouse fixture disables all root grabs. The test
# replaces the connection factory before invoking it.
_start_fake = global_hotkeys.X11GlobalHotkeys.start


class Connection:
    def __init__(self):
        self.calls = []
        self.enter = threading.Event()
        self.leave = threading.Event()
        self.closed = threading.Event()
        self.reader, self.writer = os.pipe()
        self.block = None

    def visit(self, what):
        self.calls.append((what, threading.current_thread()))
        if what == self.block:
            self.enter.set()
            assert self.leave.wait(8)

    def open(self):
        self.visit("open")
        return self

    def screen(self):
        self.visit("screen")
        return SimpleNamespace(root=self)

    def change_attributes(self, **kw):
        self.visit("root")

    def fileno(self):
        return self.reader

    def pending_events(self):
        self.visit("events")
        return 0

    def sync(self):
        self.visit("sync")

    def close(self):
        self.visit("close")
        os.close(self.reader)
        os.close(self.writer)
        self.closed.set()


@pytest.fixture(params=["movement", "hotkeys"])
def worker(monkeypatch, request):
    display = Connection()
    if request.param == "movement":
        module = x11_movement_grabber
        obj = module.MovementKeyGrabber()
        start = lambda: obj.prepare(None, lambda key: False)
    else:
        module = global_hotkeys
        obj = module.X11GlobalHotkeys()
        start = lambda: _start_fake(obj)
    monkeypatch.setattr(module, "open_display", display.open)
    try:
        yield obj, start, display
    finally:
        display.leave.set()
        obj.stop()
        if not display.closed.is_set():
            assert display.closed.wait(5)


def test_open_to_close_on_one_worker(worker):
    obj, start, display = worker
    assert start()
    thread = obj._thread
    obj.stop()
    assert display.closed.is_set()
    assert {t for op, t in display.calls} == {thread}
    assert display.calls[0][0] == "open"
    assert display.calls[-1][0] == "close"


def test_timed_out_join_never_closes_under_the_worker(worker, capsys):
    obj, start, display = worker
    obj.WORKER_TIMEOUT_S = .1
    display.block = "events"
    assert start() and display.enter.wait(5)
    thread = obj._thread
    obj.stop()
    assert not display.closed.is_set()
    assert "still running" in capsys.readouterr().out
    display.leave.set()
    assert display.closed.wait(5)
    assert {t for op, t in display.calls} == {thread}


def test_slow_open_times_out_and_worker_owns_eventual_cleanup(worker, capsys):
    obj, start, display = worker
    obj.WORKER_TIMEOUT_S = .1
    display.block = "open"
    assert not start()
    assert "timeout" in capsys.readouterr().out
    assert not display.closed.is_set()
    display.leave.set()
    assert display.closed.wait(5)
    assert "events" not in [op for op, t in display.calls]
