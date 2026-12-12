"""A key posted to a window that has just closed is "not sent", never an error.

win32gui.PostMessage reports a closed window with pywintypes.error (1400,
invalid window handle), which is not an OSError. Escaping Win32Backend._send
it killed the input thread, and the keyboard hook went on withholding the
keys (case N, W1). pywin32 is absent here, so a stand-in pywintypes module
supplies an exception class of that name, as the real one is: a plain
Exception subclass.
"""

import sys
import types
from unittest.mock import MagicMock

import pytest


class error(Exception):  # noqa: N801 - pywintypes.error's own name
    """Stand-in for pywintypes.error."""


def _backend(monkeypatch, post_message):
    fake_win32api = MagicMock()
    fake_win32api.MapVirtualKey.return_value = 0x48
    fake_win32gui = MagicMock()
    fake_win32gui.PostMessage.side_effect = post_message
    fake_win32con = MagicMock()
    fake_win32con.WM_KEYDOWN = 0x100
    fake_win32con.WM_KEYUP = 0x101
    fake_win32con.VK_UP = 0x26
    monkeypatch.setitem(sys.modules, "win32api", fake_win32api)
    monkeypatch.setitem(sys.modules, "win32gui", fake_win32gui)
    monkeypatch.setitem(sys.modules, "win32con", fake_win32con)
    monkeypatch.setitem(sys.modules, "win32process", MagicMock())
    monkeypatch.setitem(sys.modules, "pywintypes", types.SimpleNamespace(error=error))
    monkeypatch.delitem(sys.modules, "utils.win32_backend", raising=False)
    from utils.win32_backend import Win32Backend
    return Win32Backend(), fake_win32gui


def _closed_window(hwnd, msg, wparam, lparam):
    raise error(1400, "PostMessage", "Invalid window handle.")


@pytest.fixture(autouse=True)
def _fresh_backend_module(monkeypatch):
    yield
    sys.modules.pop("utils.win32_backend", None)


def test_keyup_to_a_closed_window_is_not_sent(monkeypatch):
    backend, gui = _backend(monkeypatch, _closed_window)
    assert backend.send_keyup("197482", "Up") is False
    assert gui.PostMessage.call_count == 1


def test_keydown_to_a_closed_window_is_not_sent(monkeypatch):
    backend, _ = _backend(monkeypatch, _closed_window)
    assert backend.send_keydown("197482", "Up") is False


def test_key_tap_to_a_closed_window_is_not_sent(monkeypatch):
    backend, gui = _backend(monkeypatch, _closed_window)
    assert backend.send_key("197482", "Up", ["shift"]) is False
    # Every part was tried: a failing one does not stop the rest.
    assert gui.PostMessage.call_count == 4


def test_a_window_that_takes_the_key_is_sent(monkeypatch):
    backend, gui = _backend(monkeypatch, lambda *a: None)
    assert backend.send_keyup("197482", "Up") is True
    assert gui.PostMessage.call_count == 1


def test_an_unforeseen_error_still_escapes(monkeypatch):
    """Only the failures that mean "not sent" are caught here; anything else
    is the input loop's to report (it survives it, see the input service)."""
    def _bug(*a):
        raise RuntimeError("a bug")
    backend, _ = _backend(monkeypatch, _bug)
    with pytest.raises(RuntimeError):
        backend.send_keyup("197482", "Up")
