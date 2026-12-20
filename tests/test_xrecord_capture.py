"""XRecordCapture dispatch/lifecycle/parse tests (no real X connections).

Real 32-byte event buffers are built via the keyword path of the protocol
classes (`cls(**fields)._binary` packs without a display); the reply
callback is exercised with stub reply objects.
"""
import threading
from types import SimpleNamespace

from Xlib import X
from Xlib.ext import record
from Xlib.protocol import event as xevent

from utils.xrecord_capture import XRecordCapture


def _ev(type_, detail=1, send_event=0):
    return SimpleNamespace(type=type_, detail=detail, send_event=send_event,
                           root_x=10, root_y=20, state=0, time=111)


def test_dispatch_button1_press_release_and_motion():
    got = []
    cap = XRecordCapture(lambda *a: got.append(a))
    cap._dispatch(_ev(X.ButtonPress))
    cap._dispatch(_ev(X.ButtonRelease))
    cap._dispatch(_ev(X.MotionNotify, detail=0))
    kinds = [g[0] for g in got]
    assert kinds == ["press", "release", "motion"]
    assert got[0][1:] == (10, 20, 0, 111)  # root_x, root_y, state, time


def test_dispatch_ignores_other_buttons_and_synthetic():
    got = []
    cap = XRecordCapture(lambda *a: got.append(a))
    cap._dispatch(_ev(X.ButtonPress, detail=3))          # right button
    cap._dispatch(_ev(X.ButtonPress, send_event=1))      # defensive: synthetic
    assert got == []


def test_not_running_initially_and_stop_idempotent():
    cap = XRecordCapture(lambda *a: None)
    assert cap.is_running() is False
    cap.stop()
    cap.stop()  # second stop must not raise


def test_on_died_callback_optional():
    # Constructing without on_died must work (default None).
    cap = XRecordCapture(lambda *a: None)
    assert cap._on_died is None
    died = []
    cap2 = XRecordCapture(lambda *a: None, on_died=lambda: died.append(1))
    assert cap2._on_died is not None


def _reply(category=record.FromServer, swapped=False, data=b""):
    return SimpleNamespace(category=category, client_swapped=swapped,
                           data=data)


def _binary_event(cls, **kw):
    fields = dict(detail=1, time=1000, root=0, window=0, child=0,
                  root_x=10, root_y=20, event_x=0, event_y=0,
                  state=0, same_screen=1)
    fields.update(kw)
    return cls(**fields)._binary


def _stub_data_display(cap, event_classes=None):
    if event_classes is None:
        event_classes = {4: xevent.ButtonPress, 5: xevent.ButtonRelease,
                         6: xevent.MotionNotify}
    cap._data = SimpleNamespace(
        display=SimpleNamespace(
            event_classes=event_classes,
            # Window-field parsing calls display.get_resource_class();
            # None means "leave the value as a raw int", which is fine.
            get_resource_class=lambda name: None))
    # Direct _reply_callback tests run on this thread; satisfy the
    # generation guard the way a real capture thread would.
    cap._thread = threading.current_thread()


def test_reply_callback_guards_drop_non_event_replies():
    got = []
    cap = XRecordCapture(lambda *a: got.append(a))
    _stub_data_display(cap)
    press = _binary_event(xevent.ButtonPress)
    cap._reply_callback(_reply(category=record.StartOfData, data=press))
    cap._reply_callback(_reply(swapped=True, data=press))
    cap._reply_callback(_reply(data=b""))
    cap._reply_callback(_reply(data=b"\x01" + bytes(31)))  # code < 2: reply
    cap._stopping = True
    cap._reply_callback(_reply(data=press))
    assert got == []


def test_reply_callback_parses_multi_event_buffer():
    got = []
    cap = XRecordCapture(lambda *a: got.append(a))
    _stub_data_display(cap)
    press = _binary_event(xevent.ButtonPress, root_x=10)
    release = _binary_event(xevent.ButtonRelease, root_x=11, state=256)
    cap._reply_callback(_reply(data=press + release))
    assert [g[0] for g in got] == ["press", "release"]
    assert got[0][1] == 10 and got[1][1] == 11


def test_reply_callback_skips_malformed_chunk_keeps_rest():
    class _Boom:
        def __init__(self, *a, **kw):
            raise ValueError("bad chunk")

    got = []
    cap = XRecordCapture(lambda *a: got.append(a))
    _stub_data_display(cap, {4: _Boom, 5: xevent.ButtonRelease,
                             6: xevent.MotionNotify})
    press = _binary_event(xevent.ButtonPress)        # parses via _Boom: raises
    release = _binary_event(xevent.ButtonRelease, state=256)
    cap._reply_callback(_reply(data=press + release))
    assert [g[0] for g in got] == ["release"]  # bad chunk skipped, not the rest


def test_stale_generation_reply_callback_rejected():
    # After a restart publishes a NEW thread, a zombie generation's stream
    # must not dispatch through the shared callback.
    got = []
    cap = XRecordCapture(lambda *a: got.append(a))
    _stub_data_display(cap)
    cap._thread = SimpleNamespace()  # newer generation, not us
    press = _binary_event(xevent.ButtonPress)
    cap._reply_callback(_reply(data=press))
    assert got == []


def test_consumer_exception_does_not_kill_stream():
    calls = []

    def boom(*a):
        calls.append(a)
        raise RuntimeError("consumer bug")

    cap = XRecordCapture(boom)
    _stub_data_display(cap)
    press = _binary_event(xevent.ButtonPress)
    cap._reply_callback(_reply(data=press + press))  # must not propagate
    assert len(calls) == 2


def test_on_died_fires_only_on_unexpected_death():
    died = []
    cap = XRecordCapture(lambda *a: None, on_died=lambda: died.append(1))
    cap._ctx = object()

    def _raise(ctx, cb):
        raise RuntimeError("conn lost")

    cap._data = SimpleNamespace(record_enable_context=_raise)
    cap._thread = threading.current_thread()  # direct _run(): we ARE the thread
    cap._stopping = False
    cap._run()
    assert died == [1]
    died.clear()
    cap._thread = threading.current_thread()
    cap._stopping = True  # a normal stop() in flight: no death callback
    cap._run()
    assert died == []


def test_zombie_thread_does_not_touch_new_generation_state():
    # A foreign worker finishing late must
    # not clear the NEW capture generation's flags or fire on_died.
    died = []
    cap = XRecordCapture(lambda *a: None, on_died=lambda: died.append(1))
    cap._ctx = object()

    def _raise(ctx, cb):
        raise RuntimeError("zombie finally exits")

    cap._data = SimpleNamespace(record_enable_context=_raise)
    cap._stopping = False
    cap._running = True
    cap._thread = SimpleNamespace()  # a NEWER generation's thread, not us
    cap._run()  # we are the zombie
    assert cap._running is True  # new generation untouched
    assert died == []


def test_start_lifecycle_and_clean_stream_end_fires_on_died(monkeypatch):
    # Exercises start() with stub displays: connection order (ctl, data),
    # context creation, running-before-start ordering, and the clean-end
    # (record_enable_context returns without stop()) death notification.
    import utils.xrecord_capture as xc

    class _StubCtl:
        def __init__(self):
            self.freed = []

        def has_extension(self, name):
            return name == "RECORD"

        def record_create_context(self, *a):
            return "CTX"

        def sync(self):
            pass

        def record_disable_context(self, ctx):
            pass

        def flush(self):
            pass

        def record_free_context(self, ctx):
            self.freed.append(ctx)

        def close(self):
            pass

    class _StubData:
        def record_enable_context(self, ctx, cb):
            return None  # clean stream end, no stop() in flight

        def close(self):
            pass

    made = []

    def fake_display():
        d = _StubCtl() if not made else _StubData()
        made.append(d)
        return d

    monkeypatch.setattr(xc, "open_display", fake_display)
    died = threading.Event()
    cap = xc.XRecordCapture(lambda *a: None, on_died=died.set)
    assert cap.start() is True
    assert died.wait(2.0)  # clean end without stop() = unexpected death
    cap.stop()
    assert cap.is_running() is False
    assert made[0].freed == ["CTX"]


def test_stop_from_on_died_is_safe_and_cleans_up():
    # A consumer can call stop() on the capture thread inside on_died.
    freed, closed = [], []
    cap = XRecordCapture(lambda *a: None)
    cap._on_died = lambda: cap.stop()
    cap._ctx = "CTX"
    cap._ctl = SimpleNamespace(
        record_disable_context=lambda ctx: None,
        flush=lambda: None,
        record_free_context=lambda ctx: freed.append(ctx),
        close=lambda: closed.append("ctl"))

    def _raise(ctx, cb):
        raise RuntimeError("dead")

    cap._data = SimpleNamespace(record_enable_context=_raise,
                                close=lambda: closed.append("data"))
    cap._running = True
    cap._thread = threading.current_thread()  # we ARE the capture thread
    cap._run()
    assert freed == ["CTX"]
    assert "ctl" in closed and "data" in closed
    assert cap.is_running() is False
    assert cap._thread is None


def _ranges(monkeypatch, **kw):
    """The device_events range start() asks the server to record."""
    asked = []

    class _Display:
        def has_extension(self, name):
            return True

        def record_create_context(self, *a):
            asked.append(a[2][0]["device_events"])
            raise RuntimeError("stop here")

        def close(self):
            pass

    monkeypatch.setattr("utils.xrecord_capture.open_display", _Display)
    cap = XRecordCapture(lambda *a: None, **kw)
    assert cap.start() is False
    return asked[0]


def test_records_buttons_and_motion_by_default(monkeypatch):
    assert _ranges(monkeypatch) == (X.ButtonPress, X.MotionNotify)


def test_motion_false_records_the_buttons_alone(monkeypatch):
    # The chat gate's clicks (services/chat_click_source.py): the server
    # sends no motion at all, not motion the callback throws away.
    assert _ranges(monkeypatch, motion=False) == (X.ButtonPress, X.ButtonRelease)


def test_stop_before_enable_waits_for_server_on_worker_only(monkeypatch):
    from unittest.mock import MagicMock
    from utils import xrecord_capture as xc

    ctl, data = MagicMock(), MagicMock()
    allow_enable, disabled = threading.Event(), threading.Event()
    closed = []
    data.close.side_effect = lambda: closed.append(threading.current_thread())
    ctl.record_disable_context.side_effect = lambda ctx: disabled.set()

    def enable(ctx, cb):
        allow_enable.wait(3)
        cb(_reply(record.StartOfData))
        disabled.wait(2)

    data.record_enable_context.side_effect = enable
    displays = iter((ctl, data))
    monkeypatch.setattr(xc, "open_display", lambda: next(displays))
    cap = xc.XRecordCapture(lambda *a: None)
    assert cap.start()
    worker = cap._thread
    try:
        cap.stop()
        assert not cap.is_running()
        assert not disabled.is_set() and not closed
        assert not cap.start()  # previous worker cannot finish yet
        assert cap._thread is worker
    finally:
        allow_enable.set()
        worker.join(2)
    assert disabled.is_set() and not worker.is_alive()
    assert closed == [worker]
    ctl.record_disable_context.assert_called_once()
    ctl.record_free_context.assert_called_once()


def test_immediate_stop_on_private_xvfb():
    import shutil
    import subprocess
    import sys
    from pathlib import Path
    import pytest

    if not shutil.which("xvfb-run") or not shutil.which("xauth"):
        pytest.skip("private Xvfb unavailable")
    subprocess.run(["xvfb-run", "-a", sys.executable, "-c", """
import time
from utils.x11_display import open_display
from utils.xrecord_capture import XRecordCapture

# A desktop always has other clients. Xvfb resets when its last one leaves.
keeper = open_display()
cap = XRecordCapture(lambda *args: None)
workers, times = [], []
for i in range(24):
    assert cap.start(), i
    workers.append(cap._thread)
    start = time.monotonic()
    cap.stop()
    times.append(time.monotonic() - start)
    assert times[-1] < .5, times
for worker in workers:
    worker.join(1)
    assert not worker.is_alive()
print(f"24 starts, 24 exits, longest stop {1000*max(times):.3f} ms")
keeper.close()
"""], check=True, cwd=Path(__file__).resolve().parents[1], timeout=25)


def test_failed_disable_names_the_capture_once_without_the_exception_text(capsys):
    def fail(ctx):
        raise ConnectionError("private details")

    cap = XRecordCapture(lambda *a: None)
    cap._ctl = SimpleNamespace(record_disable_context=fail)
    cap._enabled = cap._running = True
    cap.stop()
    cap.stop()
    assert capsys.readouterr().out.splitlines() == [
        "[XRecordCapture] disable failed: ConnectionError, mouse capture left to its worker"]


def test_missing_enable_acknowledgement_reports_only_the_still_waiting_worker(monkeypatch, capsys):
    from unittest.mock import MagicMock
    from utils import xrecord_capture as xc

    callbacks = []

    def timer(delay, callback, args):
        assert delay == .25
        callbacks.append(lambda: callback(*args))
        return MagicMock()

    monkeypatch.setattr(threading, "Timer", timer)
    allow = threading.Event()
    ctl, data = MagicMock(), MagicMock()

    def enable(ctx, reply):
        allow.wait(5)
        reply(_reply(record.StartOfData))

    data.record_enable_context.side_effect = enable
    ctl.record_disable_context.side_effect = ConnectionError("private details")
    displays = iter((ctl, data))
    monkeypatch.setattr(xc, "open_display", lambda: next(displays))
    cap = XRecordCapture(lambda *a: None, owner="chat click")
    assert cap.start()
    worker = cap._thread
    try:
        cap.stop()
        cap.stop()
        assert len(callbacks) == 1
        assert capsys.readouterr().out == ""
        callbacks[0]()
        callbacks[0]()
        assert capsys.readouterr().out.splitlines() == [
            "[XRecordCapture] no start acknowledgement after stop, chat click capture left to its worker"]
    finally:
        allow.set()
        worker.join(2)
    callbacks[0]()
    assert capsys.readouterr().out == ""
    assert not worker.is_alive()


def test_quick_ack_and_a_new_capture_never_get_the_stale_warning(monkeypatch, capsys):
    from unittest.mock import MagicMock

    cap = XRecordCapture(lambda *a: None, owner="radial menu")
    cap._thread = threading.current_thread()
    cap._ctl = MagicMock()
    cap._running = cap._awaiting_enable = True
    with monkeypatch.context() as m:
        timer = MagicMock()
        m.setattr(threading, "Timer", timer)
        cap.stop()
        _, callback, args = timer.call_args.args
    cap._reply_callback(_reply(record.StartOfData))
    callback(*args)
    cap._thread = threading.Thread()
    cap._awaiting_enable = cap._stopping = True
    callback(*args)
    assert capsys.readouterr().out == ""


def test_capture_diagnostics_allow_another_thread_to_take_the_lifecycle_lock(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from utils import xrecord_capture as xc

    cap = XRecordCapture(lambda *a: None)
    cap._thread = threading.current_thread()
    messages = []

    def acquire():
        if cap._lifecycle.acquire(blocking=False):
            cap._lifecycle.release()
            return True
        return False

    def fail(*args):
        raise ConnectionError("unavailable")

    with ThreadPoolExecutor(1) as pool:
        def log(line):
            messages.append((line, pool.submit(acquire).result(5)))

        monkeypatch.setattr(xc, "print", log, raising=False)
        cap._ctl = SimpleNamespace(record_disable_context=fail)
        cap._running = cap._enabled = True
        cap.stop()
        cap._stop_warned = False
        cap._awaiting_enable = True
        cap._check_start(cap._thread)
        cap._stop_warned = False
        cap._reply_callback(_reply(record.StartOfData))
        assert not cap.start()  # the previous worker has not finished
        cap._thread = None
        monkeypatch.setattr(xc, "open_display", fail)
        assert not cap.start()
    assert len(messages) == 5
    assert all(free for _, free in messages), messages


def test_failed_transition_still_reports_after_unlock(monkeypatch):
    import pytest
    from utils import xrecord_capture as xc

    cap = XRecordCapture(lambda *a: None)
    logs = []
    monkeypatch.setattr(xc, "print", lambda line: logs.append((line, cap._lifecycle._is_owned())),
                        raising=False)
    with pytest.raises(RuntimeError, match="unavailable"):
        with cap._transition() as report:
            report("capture stopped")
            raise RuntimeError("unavailable")
    assert logs == [("[XRecordCapture] capture stopped", False)]
