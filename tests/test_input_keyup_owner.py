"""A key-up goes only to a window that still has the owner its key-down went to.

Case N, F2: a key held while a background game window closed sent, at the
release, a key-up to the closed window's id (the hold replays its key-down's
recorded sends). On Windows that post raised and ended the input thread
(W1); on X11 a new game's window can take the freed id, and the key-up then
reaches a window that never had the key-down. The owner of each window is
read when the key-down goes out and again before the key-up.
"""

import sys
import types
from unittest.mock import MagicMock

import pytest

from services.input_service import InputService
from utils.held_key_registry import HeldKeyRegistry, HoldKind


class _WM:
    def __init__(self, ids=("1001", "1002", "1003"), active="1001"):
        self._ids, self._active = list(ids), active

    def get_window_ids(self):
        return list(self._ids)

    def get_active_window(self):
        return self._active

    def assign_windows(self):
        pass


class _Backend:
    """Sends recorded; window_owner from a table (None: the window is gone)."""

    def __init__(self, owners):
        self.owners = dict(owners)
        self.sent = []

    def window_owner(self, wid):
        return self.owners.get(wid)

    def send_keydown(self, wid, keysym, state=0):
        self.sent.append(("down", wid, keysym))
        return True

    def send_keyup(self, wid, keysym, state=0):
        self.sent.append(("up", wid, keysym))
        return True


def _service(owners):
    svc = InputService(
        window_manager=_WM(),
        get_enabled_toons=lambda: [True, True, True],
        get_movement_modes=lambda: ["Default"] * 3,
        get_event_queue_func=lambda: None,
        settings_manager=MagicMock(),
    )
    svc._xlib = _Backend(owners)
    return svc


def _hold_up(svc, wins=("1002", "1003")):
    svc.holds.acquire("Up", HoldKind.MOVEMENT, 0.0)
    svc._record_sends("Up", [(w, "Up") for w in wins], "1001")


def _ups(svc):
    return [w for kind, w, _ in svc._xlib.sent if kind == "up"]


ENABLED, ASSIGNED = [True, True, True], [0, 0, 0]


def test_the_key_down_records_each_windows_owner():
    svc = _service({"1002": 111, "1003": 222})
    _hold_up(svc)
    assert dict(svc.holds.get("Up").owners) == {"1002": 111, "1003": 222}


def test_no_key_up_to_a_window_that_has_closed():
    svc = _service({"1002": 111, "1003": 222})
    _hold_up(svc)
    del svc._xlib.owners["1002"]            # the game closed
    svc._dispatch_keyup("Up", ENABLED, ASSIGNED)
    assert _ups(svc) == ["1003"]
    assert len(svc.holds) == 0


def test_no_key_up_to_a_new_owner_of_the_id():
    """X11 hands a freed id out again: another game's window has it now."""
    svc = _service({"1002": 111, "1003": 222})
    _hold_up(svc)
    svc._xlib.owners["1002"] = 333
    svc._dispatch_keyup("Up", ENABLED, ASSIGNED)
    assert _ups(svc) == ["1003"]


def test_a_drain_skips_them_too():
    svc = _service({"1002": 111, "1003": 222})
    _hold_up(svc)
    del svc._xlib.owners["1003"]
    svc._drain_all_held(ENABLED, ASSIGNED)
    assert _ups(svc) == ["1002"]


@pytest.mark.parametrize("at_down,at_up", [(0, 333), (111, 0), (0, 0), (111, 111)])
def test_an_owner_it_cannot_tell_or_the_same_one_gets_its_key_up(at_down, at_up):
    """Only a window that is gone, or one read with another owner, is
    skipped: when the backend cannot tell, the key-up goes out as before,
    so a key is never left down for lack of a reading."""
    svc = _service({"1002": at_down, "1003": 222})
    _hold_up(svc)
    svc._xlib.owners["1002"] = at_up
    svc._dispatch_keyup("Up", ENABLED, ASSIGNED)
    assert sorted(_ups(svc)) == ["1002", "1003"]


def test_a_backend_without_owners_sends_every_key_up():
    svc = _service({})
    svc._xlib = MagicMock()                 # no usable window_owner reading
    _hold_up(svc)
    svc._dispatch_keyup("Up", ENABLED, ASSIGNED)
    assert sorted(c.args[0] for c in svc._xlib.send_keyup.call_args_list) == ["1002", "1003"]


def test_a_key_pressed_again_in_a_window_records_its_owner():
    reg = HeldKeyRegistry()
    reg.acquire("Up", HoldKind.MOVEMENT, 0.0)
    reg.record_sends("Up", [("1002", "Up")], "1001", {"1002": 111})
    assert reg.add_send("Up", ("1001", "Up"), 444)
    assert dict(reg.get("Up").owners) == {"1002": 111, "1001": 444}


def test_the_focused_passthrough_key_up_skips_a_closed_window(monkeypatch):
    svc = _service({"1001": 101})
    monkeypatch.setattr(svc, "_focused_ttr_window_for", lambda key: "1001")
    svc._send_passthrough_to_focused("g")
    assert ("down", "1001", "g") in svc._xlib.sent
    del svc._xlib.owners["1001"]            # the focused game closed
    svc._drain_focused_passthrough()
    assert _ups(svc) == []
    assert svc._focused_passthrough_sent == {}
    assert svc._focused_passthrough_owner == {}


# ── the backends' readings ───────────────────────────────────────────────

class error(Exception):  # noqa: N801 - pywintypes.error's own name
    pass


def _win32_backend(monkeypatch, *, is_window, pid):
    gui = MagicMock()
    gui.IsWindow.side_effect = is_window
    proc = MagicMock()
    proc.GetWindowThreadProcessId.side_effect = pid
    monkeypatch.setitem(sys.modules, "win32api", MagicMock())
    monkeypatch.setitem(sys.modules, "win32gui", gui)
    monkeypatch.setitem(sys.modules, "win32con", MagicMock())
    monkeypatch.setitem(sys.modules, "win32process", proc)
    monkeypatch.setitem(sys.modules, "pywintypes", types.SimpleNamespace(error=error))
    monkeypatch.delitem(sys.modules, "utils.win32_backend", raising=False)
    from utils.win32_backend import Win32Backend
    return Win32Backend()


@pytest.fixture
def _fresh_win32_module():
    yield
    sys.modules.pop("utils.win32_backend", None)


def test_win32_owner_of_a_closed_window_is_none(monkeypatch, _fresh_win32_module):
    backend = _win32_backend(monkeypatch, is_window=lambda h: False,
                             pid=lambda h: (0, 0))
    assert backend.window_owner("197482") is None


def test_win32_owner_is_the_windows_process(monkeypatch, _fresh_win32_module):
    backend = _win32_backend(monkeypatch, is_window=lambda h: True,
                             pid=lambda h: (7, 4242))
    assert backend.window_owner("197482") == 4242


def test_win32_owner_that_cannot_be_read_is_zero(monkeypatch, _fresh_win32_module):
    def fails(h):
        raise error(5, "GetWindowThreadProcessId", "Access is denied.")
    backend = _win32_backend(monkeypatch, is_window=lambda h: True, pid=fails)
    assert backend.window_owner("197482") == 0


def test_xlib_owner_of_a_destroyed_window_is_none():
    xerror = pytest.importorskip("Xlib.error")
    from utils.xlib_backend import XlibBackend

    class _Win:
        def get_geometry(self):
            raise xerror.BadDrawable.__new__(xerror.BadDrawable)

    backend = XlibBackend()
    backend._display = MagicMock()
    backend._display.create_resource_object.return_value = _Win()
    assert backend.window_owner("4194306") is None


def test_xlib_owner_is_the_client_that_holds_the_id(monkeypatch):
    pytest.importorskip("Xlib.error")
    from utils import x11_discovery
    from utils.xlib_backend import XlibBackend
    backend = XlibBackend()
    backend._display = MagicMock()
    monkeypatch.setattr(x11_discovery, "xres_client_pid", lambda d, wid: 5150)
    assert backend.window_owner("4194306") == 5150
