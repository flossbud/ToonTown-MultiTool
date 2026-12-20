"""The GUI can abandon a worker, but it cannot touch that worker's Display."""
import os
from pathlib import Path
import subprocess
import sys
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
def worker(monkeypatch, request, join_workers):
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
        thread = obj._thread
        display.leave.set()
        obj.stop()
        # Display.close can precede Thread.run deleting its bound target.
        if thread is not None:
            join_workers(obj, (thread,))
        if not display.closed.is_set():
            assert thread is None
            display.close()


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


def _late_provider(fail, destroy_app):
    """Child process only. Keep the real worker blocked across GUI abandonment."""
    import shiboken6
    from PySide6.QtWidgets import QApplication

    app = QApplication([])
    cls = global_hotkeys.X11GlobalHotkeys
    entered = threading.Event()
    release = threading.Event()
    display = Connection()

    def open_late():
        entered.set()
        assert release.wait(8)
        if fail:
            raise OSError("simulated failure opening X")
        return display.open()

    global_hotkeys.open_display = open_late
    provider = cls()
    provider.WORKER_TIMEOUT_S = .1
    try:
        assert not provider.start() and entered.is_set()
        thread = provider._thread
        assert provider.parent() is app and not shiboken6.ownedByPython(provider)
        assert thread.is_alive() and not provider.start()
        assert app.findChildren(cls) == [provider]
        del provider
        if destroy_app:
            shiboken6.delete(app)
        release.set()
        thread.join(5)
        assert not thread.is_alive()
        if not destroy_app:
            assert len(app.findChildren(cls)) == 1
            # A second provider adds only itself. Repeated start is idempotent.
            other = Connection()
            global_hotkeys.open_display = other.open
            second = cls()
            assert second.start()
            assert second.start()
            assert len(app.findChildren(cls)) == 2
            second.stop()
            second._thread.join(5)
            assert not second._thread.is_alive()
        if not fail:
            assert display.closed.is_set()
            assert {t for op, t in display.calls} == {thread}
            assert "events" not in [op for op, t in display.calls]
    finally:
        release.set()
        if not display.closed.is_set():
            display.close()


@pytest.mark.parametrize("fail", [False, True])
@pytest.mark.parametrize("destroy_app", [False, True])
def test_app_owns_the_provider_through_a_late_open(fail, destroy_app):
    result = subprocess.run(
        [sys.executable, "-c",
         "from tests.test_x11_worker_ownership import _late_provider; "
         f"_late_provider({fail}, {destroy_app})"],
        cwd=Path(__file__).resolve().parents[1],
        env=dict(os.environ, QT_QPA_PLATFORM="offscreen"),
        capture_output=True, text=True, timeout=20)
    assert result.returncode == 0, (result.stdout, result.stderr)
    assert "[GlobalHotkeys] X11 provider owner=QApplication" in result.stdout
