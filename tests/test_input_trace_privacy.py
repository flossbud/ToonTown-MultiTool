"""Hooks can observe input that has no business in a diagnostic log."""
import ast
import re
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt

from tests.test_hotkey_manager_darwin import _event
from tests.test_input_press_drain import Keyboard
from tests.test_win32_bound_key_delivery import WM_KEYDOWN, WM_KEYUP
from utils import chord_capture_state, input_trace, x11_movement_grabber


@pytest.fixture
def tracing(monkeypatch, tmp_path):
    target = tmp_path / "trace.log"
    monkeypatch.setenv("TTMT_CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr(input_trace, "_PATH", str(target))
    monkeypatch.setattr(input_trace, "_mac_target", None)
    monkeypatch.setattr(input_trace, "ENABLED", True)
    monkeypatch.setattr(input_trace, "_made_private", False)
    input_trace.trace("start", "trace enabled")
    return target


@pytest.mark.parametrize("platform", ["win32", "darwin", "linux"])
@pytest.mark.parametrize("mode", ["other", "field", "suspended", "stopped", "chord"])
def test_hook_and_router_keep_unrouted_letters_out_of_diagnostics(
        monkeypatch, tmp_path, tracing, capsys, platform, mode):
    k = Keyboard(monkeypatch, tmp_path, platform)
    # Leave the real send and its last diagnostic gate in the test.
    del k.svc._send_via_backend
    k.svc._xlib = SimpleNamespace(send_keydown=lambda *a, **kw: True,
                                  send_keyup=lambda *a, **kw: True,
                                  send_key=lambda *a, **kw: True)
    logs = []
    k.svc.input_log.connect(logs.append, Qt.ConnectionType.DirectConnection)
    k.svc.logging_enabled = True
    k.svc._text_focus.active = mode == "field"
    k.hk._text_focus = k.svc._text_focus
    k.hk.window_manager.should_capture_input = lambda: mode != "other"
    k.hk._darwin_game_pids = frozenset({101})
    k.hk._win_foreground_elsewhere = lambda: mode == "other"
    k.hk.suppress_predicate = lambda sym: False
    monkeypatch.setattr(chord_capture_state, "is_active", lambda: mode == "chord")
    if mode == "other":
        k.active = "browser"
    if mode == "suspended":
        k.svc.set_routing_suspended(True)

    g = x11_movement_grabber.MovementKeyGrabber()
    g._keyboard_grabbed = True
    k.hk._withheld_now = g.withholds_now
    for letter, code in zip("qjzx", (12, 38, 6, 7)):
        key = SimpleNamespace(char=letter, name=None)
        for down in (True, False):
            callback = k.hk.on_global_key_press if down else k.hk.on_global_key_release
            if platform == "darwin":
                kind = k.quartz.kCGEventKeyDown if down else k.quartz.kCGEventKeyUp
                event = _event(keycode=code, target_pid=555 if mode == "other" else 101)
                listener = SimpleNamespace(_handle_message=lambda *_: callback(key))
                k.hk._wrap_darwin_messages(listener)
                listener._handle_message(None, kind, event, None, False)
                k.hk._darwin_intercept(kind, event)
            else:
                if platform == "win32":
                    assert not k._hook(WM_KEYDOWN if down else WM_KEYUP, letter)
                callback(key)
    if mode != "stopped":
        k.svc.running = True
        thread = threading.Thread(target=k.svc.run, daemon=True)
        thread.start()
        try:
            assert k.finished.wait(5)
        finally:
            k.svc.running = False
            k.resume.set()
            thread.join(5)
        assert not thread.is_alive()
    captured = capsys.readouterr()
    text = tracing.read_text() + captured.out + captured.err + "\n".join(logs)
    assert "trace enabled" in text
    assert not re.search(r"\b[qjzx]\b|raw=|kc=|keysym=|keycode=", text), text


def test_only_successful_game_sends_get_a_name(monkeypatch, tmp_path, tracing):
    k = Keyboard(monkeypatch, tmp_path, "linux")
    del k.svc._send_via_backend
    k.svc._xlib = SimpleNamespace(send_keydown=lambda *_: True)
    k.svc.running = True
    k.svc._send_via_backend("keydown", "t2", "q")
    k.svc._xlib.send_keydown = lambda *_: False
    k.svc._send_via_backend("keydown", "t2", "j")
    k.svc._xlib.send_keydown = lambda *_: True
    k.svc._send_via_backend("keydown", "unknown", "x")
    k.svc._text_focus.active = True
    k.svc._send_via_backend("keydown", "t2", "z")
    k.svc._text_focus.active = False
    k.active = "elsewhere"
    k.svc._send_via_backend("keydown", "t2", "z")
    k.active = "t1"
    k.svc._routing_suspended = True
    k.svc._send_via_backend("keydown", "t2", "z")
    k.svc._routing_suspended = False
    k.svc.running = False
    k.svc._send_via_backend("keydown", "t2", "z")
    k.svc.running = True
    monkeypatch.setattr(chord_capture_state, "is_active", lambda: True)
    k.svc._send_via_backend("keydown", "t2", "z")
    text = tracing.read_text()
    assert "keysym=q" in text
    assert text.count("keysym=") == 1


def test_key_data_is_formatted_only_by_the_game_send_trace():
    root = Path(__file__).resolve().parents[1]
    paths = ("services/hotkey_manager.py", "services/input_service.py", "services/key_events.py",
             "services/chat_fsm.py", "utils/x11_movement_grabber.py", "services/global_hotkeys.py")
    sensitive = {"key", "keysym", "keysym_name", "normalized", "hook_key", "stale_key", "raw",
                 "keycode", "vk", "vkCode", "char", "detail", "scanCode", "drained", "event", "symbol", "scan_code", "raw_key", "key_name",
                 "modifiers", "outbound", "ks", "want", "chord_keys", "action_id", "_ent"}
    errors = []
    sinks = {"_itrace", "_trace", "trace", "print", "_said_line", "_log_key",
             "self.input_log.emit", "self.log_signal.emit"}
    for path in paths:
        tree = ast.parse((root / path).read_text(encoding="utf-8"))
        for fn in ast.walk(tree):
            if not isinstance(fn, ast.FunctionDef):
                continue
            if path == "services/input_service.py" and fn.name == "_trace_send":
                continue
            for call in ast.walk(fn):
                if not isinstance(call, ast.Call):
                    continue
                sink = ast.unparse(call.func)
                if sink == "after_delivery" and call.args:
                    sink = ast.unparse(call.args[0])
                if sink not in sinks:
                    continue
                fields = {n.id for n in ast.walk(call) if isinstance(n, ast.Name)}
                fields.update(n.attr for n in ast.walk(call) if isinstance(n, ast.Attribute))
                if fields & sensitive:
                    errors.append((path, call.lineno, sorted(fields & sensitive)))
    assert not errors


def test_input_callback_errors_report_class_without_lookup_values(capsys):
    from services.chat_ledger import ChatLedger
    from services.input_service import InputService
    from utils.hotkey_wiring import HotkeyWiring
    from utils.macos_movement_grabber import MacOSMovementKeyGrabber
    from utils.win32_movement_grabber import Win32MovementKeyGrabber

    def fail(*_):
        raise KeyError("private lookup value")

    for grabber in (MacOSMovementKeyGrabber(), Win32MovementKeyGrabber()):
        grabber._on_grabs_changed = fail
        grabber._notify_grabs_changed(None)
    ChatLedger(on_change=fail).open("game", "keyboard", 1.0)
    HotkeyWiring.stop(SimpleNamespace(hotkey_manager=SimpleNamespace(stop=fail), global_hotkeys=None))
    svc = SimpleNamespace(_redecide=fail, release_all_keys=fail)
    InputService.recheck_focused(svc)
    InputService._on_chord_capture_edge(svc, True)
    out = capsys.readouterr().out
    assert "private lookup value" not in out
    assert out.count("KeyError") == 6
