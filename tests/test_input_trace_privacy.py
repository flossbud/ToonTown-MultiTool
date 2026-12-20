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
    assert not _marker_in(text), text


def _marker_in(text):
    # Q J Z X, Windows virtual-key numbers and the fake Darwin keycodes.
    # A timing such as 81.000ms isn't a stand-alone key number.
    return re.search(r"\b[qjzx]\b|(?<![\w.])(?:81|74|90|88|12|38|6|7)(?![\w.])"
                     r"|\b(?:raw|kc|keysym|keycode|vk|scancode)=", text, re.I)


@pytest.mark.parametrize("line", ["key Q", "vk=81", "key 81", "code 38"])
def test_marker_catches_case_and_code(line):
    assert _marker_in(line)
    assert not _marker_in("81.000ms [hook] keydown")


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


# Include hook consumers too. A new module importing a hook, a grabber or a
# synthetic keyboard backend must not become an unchecked diagnostic path.
_INPUT_MODULES = {
    "hotkey_manager", "input_service", "key_events", "chat_fsm", "chat_ledger",
    "global_hotkeys", "hotkey_wiring", "xrecord_capture", "input_trace",
    "win32_backend", "macos_backend", "xlib_backend", "wine_input_bridge",
    "win32_movement_grabber", "macos_movement_grabber", "x11_movement_grabber",
    "pynput", "keyboard",
}
_KEY_FIELDS = {
    "held", "held_keys", "k",
    "key", "keysym", "keysym_name", "keysym_str", "normalized", "hook_key",
    "stale_key", "raw", "keycode", "vk", "vkCode", "char", "detail", "scanCode",
    "drained", "event", "symbol", "sym", "scan_code", "raw_key", "key_name",
    "modifiers", "outbound", "ks", "want", "chord_keys", "action_id", "_ent",
}
_OUTPUTS = {
    "_itrace", "_trace", "trace", "print", "_said_line", "_log_key", "log",
    "_log", "debug", "info", "warning", "error", "exception", "critical",
    "sys.stderr.write", "sys.stdout.write",
}


def _input_modules(root):
    files = [*root.glob("*.py"), *(p for d in ("services", "utils", "tabs")
                                   for p in (root / d).rglob("*.py"))]
    for path in files:
        source = path.read_text(encoding="utf-8")
        if path.stem in _INPUT_MODULES or any(word in source for word in _INPUT_MODULES):
            tree = ast.parse(source)
            imports = {part for node in ast.walk(tree) if isinstance(node, (ast.Import, ast.ImportFrom))
                       for alias in node.names
                       for part in ((getattr(node, "module", "") or "") + "." + alias.name).split(".")}
            if path.stem in _INPUT_MODULES or imports & _INPUT_MODULES:
                yield path.relative_to(root).as_posix(), tree


def _output(expr):
    name = ast.unparse(expr)
    return (name in _OUTPUTS or name.split(".")[-1] in _OUTPUTS
            or name.endswith((".input_log.emit", ".log_signal.emit")))


def _private_fields(expr, fields):
    # An exception's type is useful. Its message can include the lookup key.
    if (isinstance(expr, ast.Attribute) and expr.attr == "__name__"
            and isinstance(expr.value, ast.Call) and ast.unparse(expr.value.func) == "type"):
        return set()
    if isinstance(expr, ast.Call) and ast.unparse(expr.func) == "event.isAccepted":
        return set()  # Qt close event
    names = {expr.id} if isinstance(expr, ast.Name) else set()
    if isinstance(expr, ast.Attribute):
        names.add(expr.attr)
    for child in ast.iter_child_nodes(expr):
        names.update(_private_fields(child, fields))
    return fields & names


# Setup failures (e.g. a display that cannot connect) have no key event.
# Keep their reason. In general UI/launcher consumers of the input modules
# check exception messages only in scopes which handle key data.
_SETUP = {
    "services/input_service.py": {"_start_key_grabber", "_apply_backend_setting",
                                  "_start_uipi_refresh", "shutdown"},
    "services/global_hotkeys.py": {"start"},
    "services/hotkey_manager.py": {"__init__"},
    "utils/x11_movement_grabber.py": {"_run", "_take_keyboard"},
    "utils/wine_input_bridge.py": {"_write_record", "shutdown_for_prefix",
                                    "shutdown_all", "ensure_running", "_ensure_compiled"},
}


def _copies_text(expr):
    # Follow aliases and built-up lines, not arbitrary results such as
    # the Boolean returned by is_down(key) or the id of a focused game.
    if isinstance(expr, ast.Call):
        return ast.unparse(expr.func).split(".")[-1] in {"format", "str", "repr", "join"}
    return isinstance(expr, (ast.Name, ast.Attribute, ast.JoinedStr, ast.BinOp, ast.Subscript))


def _unsafe_diagnostics(path, tree):
    # Track local formatting and sink aliases within each scope. Include
    # module statements, lambdas and coroutines as well as ordinary functions.
    scopes = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)
    parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
    for scope in [tree, *(n for n in ast.walk(tree) if isinstance(n, scopes))]:
        nodes = [scope]
        for node in nodes:
            nodes.extend(n for n in ast.iter_child_nodes(node) if not isinstance(n, scopes))
        fields = _KEY_FIELDS.copy()
        aliases = set()
        fn = getattr(scope, "name", "")
        if fn == "_on_hotkey_action" and path in {"main.py", "utils/launchpad_window.py"}:
            fields.remove("action_id")  # a command name, never the physical key
        if fn == "_bridge_for_pid" and path == "utils/wine_input_bridge.py":
            fields.remove("key")  # canonical Wine prefix
        core = Path(path).stem in _INPUT_MODULES and fn not in _SETUP.get(path, ())
        for handler in (n for n in nodes if isinstance(n, ast.ExceptHandler) and n.name):
            if core or any(_private_fields(stmt, fields) for stmt in parents[handler].body):
                fields.add(handler.name)
        for node in sorted((n for n in nodes if isinstance(n, (ast.Assign, ast.AnnAssign))
                            and n.value is not None), key=lambda n: n.lineno):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in targets:
                if not isinstance(target, ast.Name):
                    continue
                if _output(node.value) or ast.unparse(node.value) in aliases:
                    aliases.add(target.id)
                if _copies_text(node.value) and _private_fields(node.value, fields):
                    fields.add(target.id)
        for call in (n for n in nodes if isinstance(n, ast.Call)):
            sink, args = call.func, call.args
            if ast.unparse(sink) == "after_delivery" and args:
                sink, *args = args
            if not (_output(sink) or ast.unparse(sink) in aliases):
                continue
            owner = parents.get(scope)
            if (path == "services/input_service.py" and isinstance(owner, ast.ClassDef)
                    and owner.name == "InputService" and getattr(scope, "name", "") == "_trace_send"
                    and call is getattr(scope.body[-1], "value", None)
                    and ast.unparse(sink) == "_itrace" and ast.unparse(args[0]) == "'send'"):
                continue  # only the final, post-delivery, gated trace call
            for value in [*args, *call.keywords]:
                if hits := _private_fields(value, fields):
                    yield path, call.lineno, sorted(hits)


def test_key_data_is_formatted_only_by_the_game_send_trace():
    root = Path(__file__).resolve().parents[1]
    errors = [err for rel, tree in _input_modules(root) for err in _unsafe_diagnostics(rel, tree)]
    assert not errors, errors


@pytest.mark.parametrize("body", [
    "def f(key):\n    line = f'pressed {key}'\n    print(line)",
    "def f(sym): print(sym)",
    "def f(held): print(held)",
    "def f(held_keys): print(held_keys)",
    "def f(mapping):\n    for k in mapping: print(k)",
    "def f(table, key):\n    try: table[key]\n    except Exception as problem: print(problem)",
    "def f(key): sys.stderr.write(str(key))",
    "def f(key): logging.getLogger().warning('pressed %s', key)",
    "def f(self, key):\n    say = self.input_log.emit\n    say(key)",
    "report = lambda key: print(key)",
    "async def f(key): print(key)",
    "def _trace_send(key): print(key)",
])
def test_guard_rejects_unrouted_diagnostics(tmp_path, monkeypatch, body):
    for rel in ("services/hotkey_manager.py", "services/key_events.py",
                "services/chat_fsm.py", "utils/x11_movement_grabber.py",
                "services/global_hotkeys.py"):
        path = tmp_path / rel
        path.parent.mkdir(exist_ok=True)
        path.touch()
    # The same guard must reach new files, including one that only imports
    # a backend, and must never exempt a function by its name alone.
    for rel, prefix in (("services/input_service.py", ""),
                        ("utils/new_hook.py", "from utils import xlib_backend\n")):
        path = tmp_path / rel
        path.parent.mkdir(exist_ok=True)
        path.write_text(prefix + body + "\n", encoding="utf-8")
        monkeypatch.setitem(globals(), "__file__", str(tmp_path / "tests/test_guard.py"))
        with pytest.raises(AssertionError, match=rel):
            test_key_data_is_formatted_only_by_the_game_send_trace()
        path.write_text("", encoding="utf-8")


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
