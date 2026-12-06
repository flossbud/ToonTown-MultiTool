"""No Python event filter on the application, anywhere in MultiTool.

Why: with QtWebEngine in the process (the web panels), a Python event
filter installed on the QApplication crashes it with SIGSEGV the first
time the pointer enters or clicks a page. Even a filter that only returns
False does it. QtWebEngine's internal QQuickWidget forwards pointer events to
its own offscreen QQuickWindow, and handing those to a Python application
filter crashes. Reproduced with a bare QWebEngineView (no MultiTool code)
on PySide6 6.8.3, 6.11.1 and 6.12.1, under xcb and offscreen, with the GPU
and with the software Quick backend (2026-12-06).

What to do instead: filter the widget itself, or the window's native
window (utils/widgets/native_window_filter.py), which gets every press,
release and key of that window before the widget under the pointer does.
Never filter QtWebEngine's internal windows (they are not widget windows,
so going through top-level widgets keeps away from them). Hover hints go
through the application style (utils/app_style.py).

This test reads every tracked source file outside tests/ and fails on any
installEventFilter call whose receiver is the application. The allowlist is
empty on purpose: do not add to it.
"""

from __future__ import annotations

import ast
import os
import subprocess

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ALLOWED: set[str] = set()          # "path:line"; keep it empty

_APP_CLASSES = {"QApplication", "QCoreApplication", "QGuiApplication"}
_APP_NAMES = {"app", "qApp", "qapp", "application", "_app"}


def _sources() -> list[str]:
    try:
        out = subprocess.run(["git", "ls-files", "*.py"], cwd=ROOT,
                             capture_output=True, text=True, check=True).stdout
        files = out.split()
    except (OSError, subprocess.CalledProcessError):
        files = []
        for top in ("main.py", "rollcall_main.py", "utils", "tabs", "services",
                    "scripts", "packaging", "tools"):
            path = os.path.join(ROOT, top)
            if path.endswith(".py"):
                files.append(top)
                continue
            for d, _dirs, names in os.walk(path):
                files += [os.path.relpath(os.path.join(d, n), ROOT)
                          for n in names if n.endswith(".py")]
    return sorted(f for f in files if not f.startswith("tests/"))


def _dotted(node) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        base = _dotted(node.value)
        return f"{base}.{node.attr}" if base else None
    return None


def _is_app_value(node) -> bool:
    """QApplication.instance(), QApplication(...), and `a or b` of those."""
    if isinstance(node, ast.BoolOp):
        return any(_is_app_value(v) for v in node.values)
    if isinstance(node, ast.Call):
        func = node.func
        name = _dotted(func) or ""
        last = name.rsplit(".", 1)[-1]
        if last in _APP_CLASSES:
            return True                                   # QApplication(argv)
        if last == "instance" and isinstance(func, ast.Attribute):
            owner = (_dotted(func.value) or "").rsplit(".", 1)[-1]
            return owner in _APP_CLASSES
    return False


def app_filter_calls(source: str) -> list[int]:
    """Lines of installEventFilter calls whose receiver is the application."""
    tree = ast.parse(source)
    app_names = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Assign, ast.AnnAssign, ast.NamedExpr)):
            value = node.value
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            if value is not None and _is_app_value(value):
                app_names |= {t for t in map(_dotted, targets) if t}
    lines = []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr == "installEventFilter"):
            continue
        recv = node.func.value
        name = _dotted(recv)
        if (_is_app_value(recv)
                or (name is not None and (name in app_names
                                          or name.rsplit(".", 1)[-1] in _APP_NAMES))):
            lines.append(node.lineno)
    return lines


def test_no_source_installs_an_application_event_filter():
    found = []
    for rel in _sources():
        with open(os.path.join(ROOT, rel), encoding="utf-8") as fh:
            source = fh.read()
        for line in app_filter_calls(source):
            if f"{rel}:{line}" not in ALLOWED:
                found.append(f"{rel}:{line}")
    assert not found, (
        "Python event filter on the application (crashes the process once a "
        "QtWebEngine page gets a pointer event; see this test's docstring): "
        + ", ".join(found))


def test_the_sources_were_read():
    files = _sources()
    assert "main.py" in files and "utils/launchpad_window.py" in files
    assert not any(f.startswith("tests/") for f in files)


@pytest.mark.parametrize("snippet", [
    "QApplication.instance().installEventFilter(self)",
    "QCoreApplication.instance().installEventFilter(f)",
    "QtWidgets.QApplication.instance().installEventFilter(f)",
    "app.installEventFilter(f)",
    "qApp.installEventFilter(f)",
    "self._app.installEventFilter(f)",
    "a = QApplication.instance()\na.installEventFilter(f)",
    "a = QApplication.instance() or QApplication([])\na.installEventFilter(f)",
    "self.thing = QGuiApplication.instance()\nself.thing.installEventFilter(f)",
    "QApplication(sys.argv).installEventFilter(f)",
])
def test_the_check_catches(snippet):
    assert app_filter_calls(snippet)


@pytest.mark.parametrize("snippet", [
    "self.installEventFilter(f)",
    "widget.installEventFilter(self)",
    "window.windowHandle().installEventFilter(self)",
    "handle.installEventFilter(self)",
    "w = QWidget()\nw.installEventFilter(f)",
])
def test_the_check_lets_through(snippet):
    assert app_filter_calls(snippet) == []
