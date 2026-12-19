"""A complete backend operation owns its connection until the last reply or flush."""
import ast
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("Xlib")
from tests.test_input_keyup_owner import _service
from utils import xlib_backend
from utils.game_registry import GameRegistry

ROOT = Path(__file__).resolve().parents[1]


class Display:
    def __init__(self):
        self.blocked = threading.Event()
        self.resume = threading.Event()
        self.overlap = threading.Event()
        self.calls = []

    def set_error_handler(self, handler):
        self.handler = handler

    def record(self, name):
        self.calls.append((threading.get_ident(), name))
        if self.blocked.is_set() and not self.resume.is_set():
            self.overlap.set()

    def keysym_to_keycodes(self, key):
        self.record("mapping")
        return [(38, 0)]

    def keysym_to_keycode(self, key):
        self.record("code")
        return 38

    def query_keymap(self):
        self.record("query")
        self.blocked.set()
        if not self.resume.wait(10):
            raise RuntimeError("test did not release the query")
        return [0] * 32

    def pending_events(self):
        self.record("pending")
        return 0

    def get_modifier_mapping(self):
        self.record("modifiers")
        return [[] for _ in range(8)]

    def screen(self):
        self.record("screen")
        return SimpleNamespace(root=self)

    def query_pointer(self):
        self.record("pointer")
        return SimpleNamespace(mask=0)

    def create_resource_object(self, kind, wid):
        self.record("window")
        return self

    def get_geometry(self):
        self.record("geometry")

    def has_extension(self, name):
        self.record("extension")
        return False

    def __window__(self):
        return 1

    def send_event(self, event, **kw):
        self.record("send")

    def flush(self):
        self.record("flush")

    def sync(self):
        self.record("sync")

    def close(self):
        self.record("close")


@pytest.mark.parametrize("gui", ["suspend", "strict", "capture", "shutdown"])
def test_concurrent_callers_wait_for_the_router_reply(monkeypatch, gui):
    svc = _service({})
    backend = svc._xlib = xlib_backend.XlibBackend()
    display = backend._display = Display()
    monkeypatch.setattr(GameRegistry, "instance", lambda: SimpleNamespace(
        get_game_for_window=lambda wid: "ttr"))
    monkeypatch.setattr(svc, "_strict_ttr_enabled", lambda: True)
    monkeypatch.setattr(svc, "_ttr_strict_supported", lambda: True)
    svc._focused_passthrough_sent["h"] = ("1001", "h")
    action = {
        "suspend": lambda: svc.set_routing_suspended(True),
        "strict": svc._on_strict_ttr_setting_changed,
        "capture": lambda: svc._on_chord_capture_edge(True),
        "shutdown": svc.shutdown,
    }[gui]
    ready = threading.Barrier(5, timeout=10)

    def attempt(callback, *args):
        ready.wait()
        return callback(*args)

    with ThreadPoolExecutor(max_workers=5) as pool:
        router = pool.submit(svc._key_phys_state, "Up")
        assert display.blocked.wait(5)
        try:
            callers = [
                pool.submit(attempt, action),
                pool.submit(attempt, svc._on_passthrough_key, "keydown", "g"),
                pool.submit(attempt, svc.send_keep_alive_to_window, "1002", "F1", ["shift"]),
                pool.submit(attempt, backend.sync),
            ]
            ready.wait()
            assert not display.overlap.wait(.1), display.calls
        finally:
            display.resume.set()
        assert router.result(5) is False
        for task in callers:
            task.result(5)
    ops = [name for tid, name in display.calls]
    assert "geometry" in ops
    assert "flush" in ops
    if gui == "shutdown":
        assert ops[-1] == "close"
    else:
        assert ops.count("send") == 4  # drain, passthrough and a two-event tap
        assert "sync" in ops
        svc.shutdown()


def test_display_lock_is_per_backend():
    first, second = xlib_backend.XlibBackend(), xlib_backend.XlibBackend()
    first._display, second._display = Display(), Display()
    with ThreadPoolExecutor(max_workers=2) as pool:
        query = pool.submit(first.key_physically_down, "Up")
        assert first._display.blocked.wait(5)
        try:
            assert pool.submit(second.window_owner, "1").result(2) == 0
        finally:
            first._display.resume.set()
        assert query.result(5) is False


def test_no_backend_operation_bypasses_the_leaf_lock():
    tree = ast.parse(Path(xlib_backend.__file__).read_text())
    cls = next(node for node in tree.body if isinstance(node, ast.ClassDef) and
               node.name == "XlibBackend")
    for method in cls.body:
        if not isinstance(method, ast.FunctionDef):
            continue
        nodes = list(ast.walk(method))
        access = [n for n in nodes if isinstance(n, ast.Attribute) and n.attr == "_display"]
        if method.name == "__init__":
            assert all(isinstance(a.ctx, ast.Store) for a in access)
            continue
        if not access:
            continue
        assert "_serialized" in [ast.unparse(d) for d in method.decorator_list], method.name
        assert not any(isinstance(n, (ast.Yield, ast.YieldFrom, ast.With)) for n in nodes)
        for node in nodes:
            if isinstance(node, ast.Call):
                assert ast.unparse(node.func).split(".")[-1] not in {
                    "emit", "acquire", "wait", "join", "print", "log"}
            if isinstance(node, ast.Return) and node.value:
                assert node.value not in access
                assert "create_resource_object" not in ast.unparse(node.value)


def test_click_sync_motion_and_disconnect_wait_for_mouse_connection():
    mouse = xlib_backend.XlibBackend()
    display = mouse._display = Display()
    with ThreadPoolExecutor(max_workers=3) as pool:
        query = pool.submit(mouse.key_physically_down, "Up")
        assert display.blocked.wait(5)
        try:
            motion = pool.submit(mouse.send_motion, "1001", 1, 1, 2, 2)
            close = pool.submit(mouse.disconnect)
            assert not display.overlap.wait(.1), display.calls
        finally:
            display.resume.set()
        assert query.result(5) is False
        sent = motion.result(5)
        close.result(5)
    ops = [op for tid, op in display.calls]
    assert ops[-1] == "close"
    assert ("flush" in ops) == sent


@pytest.fixture
def diagnostics(monkeypatch):
    """A second thread must be able to acquire the lock during the print."""
    backend = xlib_backend.XlibBackend()
    backend._display = Display()
    lines = []

    def probe():
        if not backend._display_lock.acquire(timeout=2):
            return False
        backend._display_lock.release()
        return True

    with ThreadPoolExecutor(max_workers=1) as peer:
        def report(line, **kwargs):
            assert peer.submit(probe).result(5), "logging under the Display lock"
            lines.append(line)

        monkeypatch.setattr(xlib_backend, "print", report, raising=False)
        yield backend, lines


@pytest.mark.parametrize("first", ["window_owner", "get_window_pid"])
def test_xres_failure_logged_outside_the_outer_lock_once_until_recovery(
        diagnostics, monkeypatch, first):
    from utils import x11_discovery

    backend, lines = diagnostics
    result = None

    def lookup(display, wid):
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setattr(x11_discovery, "xres_client_pid", lookup)
    assert backend.get_window_pid("1") is None
    assert backend.window_owner("1") == 0
    assert not lines  # no X-Resource or no host PID is normal
    result = xlib_backend.error.BadValue(None, bytes([0, 2]) + bytes(30))
    assert getattr(backend, first)("1") == (0 if first == "window_owner" else None)
    assert backend.get_window_pid("2") is None
    assert backend.window_owner("3") == 0
    assert lines == ["[Input] Could not identify the window owner with XRes (BadValue, code 2)."]
    result = 5150
    assert backend.window_owner("1") == 5150
    result = RuntimeError("private content")
    assert backend.get_window_pid("1") is None
    assert lines[1:] == ["[Input] Could not identify the window owner with XRes (RuntimeError)."]


def test_failed_close_reports_once_after_releasing_the_lock(diagnostics):
    backend, lines = diagnostics

    def fail():
        raise OSError(5, "private content")

    backend._display.close = fail
    assert backend.disconnect() is None
    assert backend._display is None
    assert lines == ["[Input] Could not close the X11 input connection (OSError, code 5)."]
    assert backend.disconnect() is None
    assert len(lines) == 1


def test_failed_xres_does_not_block_the_key_up(diagnostics, monkeypatch):
    from tests.test_input_keyup_owner import _hold_up
    from utils import x11_discovery

    backend, lines = diagnostics
    svc = _service({})
    svc._xlib = backend
    monkeypatch.setattr(GameRegistry, "instance", lambda: SimpleNamespace(
        get_game_for_window=lambda wid: "ttr"))
    monkeypatch.setattr(x11_discovery, "xres_client_pid", lambda d, wid: 5150)
    _hold_up(svc, ("1002",))

    def fail(display, wid):
        raise RuntimeError("private content")

    monkeypatch.setattr(x11_discovery, "xres_client_pid", fail)
    svc.release_all_keys()
    assert [op for _, op in backend._display.calls].count("send") == 1
    assert len(lines) == 1


def test_unreadable_error_code_does_not_break_teardown(diagnostics):
    backend, lines = diagnostics

    class CloseError(Exception):
        @property
        def code(self):
            raise AttributeError("no code")

        @property
        def errno(self):
            raise ValueError("no number")

    def fail():
        raise CloseError("private content")

    backend._display.close = fail
    assert backend.disconnect() is None
    assert backend._display is None
    assert lines == ["[Input] Could not close the X11 input connection (CloseError)."]


def test_xres_failure_is_shared_by_concurrent_readers(diagnostics, monkeypatch):
    from utils import x11_discovery

    backend, lines = diagnostics

    def fail(display, wid):
        raise RuntimeError("private content")

    monkeypatch.setattr(x11_discovery, "xres_client_pid", fail)
    with ThreadPoolExecutor(max_workers=4) as pool:
        assert list(pool.map(backend.window_owner, map(str, range(20)))) == [0] * 20
    assert len(lines) == 1
    monkeypatch.setattr(xlib_backend, "open_display", Display)
    backend.disconnect()
    backend.connect()
    assert backend.window_owner("1") == 0
    assert len(lines) == 2


def test_async_x_error_logged_once_outside_nested_send_until_clean_round_trip(
        diagnostics, monkeypatch):
    backend, lines = diagnostics
    d = Display()
    monkeypatch.setattr(xlib_backend, "open_display", lambda: d)
    backend.connect()
    err = xlib_backend.error.BadWindow(SimpleNamespace(get_resource_class=lambda cls: None), bytes([0, 3]) + bytes(30))

    def reject():
        d.handler(err, None)
        d.handler(err, None)

    d.flush = reject
    assert backend.send_key("1", "Up")
    assert backend.send_keyup("1", "Up")
    expected = "[Input] X11 rejected an input request (BadWindow, code 3)."
    assert lines == [expected]
    d.sync = reject
    backend.sync()  # also sees an error
    assert lines == [expected]
    d.flush = lambda: None
    d.sync = lambda: None
    assert backend.send_keyup("2", "Up")
    backend.sync()
    d.flush = reject
    assert backend.send_key("1", "Up")
    assert lines == [expected, expected]
