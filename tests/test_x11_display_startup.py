"""Check both the normal entry point and imports from alternate entry points."""
import ast
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
x11 = pytest.mark.skipif(sys.platform in ("win32", "darwin"), reason="X11 only")
STAMP = "[Input] X11 threading on before first Display"


def test_no_direct_display_constructors_or_keyboard_connection_borrowers():
    # A private Display belongs to its instance, even under getattr and
    # through an alias such as g or service._key_grabber.
    owners = {"utils/xlib_backend.py", "utils/x11_movement_grabber.py",
              "services/global_hotkeys.py", "utils/overlay/x11_backend.py",
              "utils/arrange/x11.py"}
    violations = []
    for path in [*ROOT.glob("*.py"), *(ROOT / "services").rglob("*.py"),
                 *(ROOT / "tabs").rglob("*.py"), *(ROOT / "utils").rglob("*.py")]:
        if path == ROOT / "utils/x11_display.py":
            continue
        source = path.read_text(encoding="utf-8")
        if not any(word in source for word in ("Display", "_display")):
            continue
        for n in ast.walk(ast.parse(source)):
            if (isinstance(n, ast.Attribute) and n.attr == "Display"
                    or isinstance(n, ast.ImportFrom) and n.module == "Xlib.display"
                    and any(a.name == "Display" for a in n.names)
                    or isinstance(n, ast.Attribute) and n.attr == "_display"
                    and (path.relative_to(ROOT).as_posix() not in owners
                         or not isinstance(n.value, ast.Name) or n.value.id != "self")
                    or isinstance(n, ast.Constant) and n.value == "_display"):
                violations.append(f"{path.relative_to(ROOT)}:{n.lineno}")
    assert not violations


@x11
def test_startup_initializes_threads_before_tracing_or_scale():
    pytest.importorskip("Xlib")
    entry = (ROOT / "main.py").read_text()
    prelude, _, _ = entry.partition('if os.environ.get("TTMT_TRACE_XLIB")')
    assert "enable_x11_threads()" in prelude
    assert "from utils import ui_scale" not in prelude
    env = dict(os.environ, TTMT_NO_VENV_REEXEC="1", PYTHONDONTWRITEBYTECODE="1")
    result = subprocess.run([sys.executable, "-c", '''
import sys, _thread
from utils.x11_display import enable_x11_threads, open_display
assert "Xlib.threaded" not in sys.modules
enable_x11_threads()
enable_x11_threads()
from Xlib.support import lock
assert isinstance(lock.allocate_lock(), _thread.LockType)
'''], capture_output=True, text=True, cwd=ROOT, env=env, timeout=20)
    assert result.returncode == 0, result.stderr
    assert result.stdout.count(STAMP) == 1


@x11
def test_opener_alone_sets_real_locks_before_construction():
    pytest.importorskip("Xlib")
    result = subprocess.run([sys.executable, "-c", '''
import sys, _thread
from Xlib import display
from Xlib.support import lock
from utils.x11_display import open_display
def create():
    assert "Xlib.threaded" in sys.modules
    mutex = lock.allocate_lock()
    assert isinstance(mutex, _thread.LockType)
    return type("Connection", (), {"display":type("Protocol", (), {"send_recv_lock":mutex})()})()
display.Display = create
assert open_display()
'''], capture_output=True, text=True, cwd=ROOT, timeout=20)
    assert result.returncode == 0, result.stderr


@x11
def test_dummy_display_is_closed_and_refused(monkeypatch, capsys):
    display = pytest.importorskip("Xlib.display")
    from utils.x11_display import open_display
    closed = []
    bad = SimpleNamespace(display=SimpleNamespace(send_recv_lock=object()),
                          close=lambda: closed.append(True))
    monkeypatch.setattr(display, "Display", lambda: bad)
    with pytest.raises(RuntimeError, match="thread"):
        open_display()
    assert closed == [True]
    assert "refusing" in "".join(capsys.readouterr()).lower()


def test_non_x11_platform_makes_no_connection(monkeypatch):
    from utils.x11_display import enable_x11_threads, open_display
    monkeypatch.setattr(sys, "platform", "win32")
    assert not enable_x11_threads()
    with pytest.raises(ImportError):
        open_display()
