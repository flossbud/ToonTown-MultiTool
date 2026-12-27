"""Only the program name may reach Qt. MultiTool parses its own argv."""
import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
APPLICATIONS = {"QApplication", "QCoreApplication", "QGuiApplication"}
PROGRAM_NAME = ast.dump(ast.parse("sys.argv[:1]", mode="eval").body)


def _unsafe_lines(source):
    tree = ast.parse(source)
    names = APPLICATIONS.copy()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            names.update(n.asname for n in node.names if n.name in APPLICATIONS and n.asname)

    def constructor(expr):
        return ((isinstance(expr, ast.Name) and expr.id in names)
                or (isinstance(expr, ast.Attribute) and expr.attr in APPLICATIONS))

    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and constructor(node.value):
            names.update(t.id for t in node.targets if isinstance(t, ast.Name))
    return [node.lineno for node in ast.walk(tree)
            if isinstance(node, ast.Call) and constructor(node.func)
            and (node.keywords or len(node.args) != 1 or ast.dump(node.args[0]) != PROGRAM_NAME)]


def test_only_the_program_name_goes_to_qt_in_every_entry_point():
    paths = list(ROOT.glob("*.py"))
    for directory in ("utils", "services", "tabs", "packaging"):
        paths.extend((ROOT / directory).rglob("*.py"))
    assert not [(str(path.relative_to(ROOT)), lines) for path in sorted(paths)
                if (lines := _unsafe_lines(path.read_text(encoding="utf-8")))]


@pytest.mark.parametrize("source", [
    "QApplication(sys.argv)",
    "QtGui.QGuiApplication(sys.argv[:2])",
    "from PySide6.QtCore import QCoreApplication as Core\nCore(argv)",
    "App = QtWidgets.QApplication\nApp(['app', extra])",
    "QApplication(argv=args)",
])
def test_guard_catches_direct_qualified_and_aliased_constructors(source):
    assert _unsafe_lines(source)
    assert not _unsafe_lines("QApplication(sys.argv[:1])")


def test_roll_call_preserves_the_setup_update_handoff_outside_qt(monkeypatch, qapp):
    import sys
    from utils import gui_gc
    from utils.rollcall import app, engine_inno

    # Stop at the engine boundary, before an installer or update can run.
    class HandoffReached(BaseException):
        pass

    def inspect(mode, extra):
        assert mode == "glowup"
        args = engine_inno.parse_args(extra)
        assert (args.app_pid, args.from_version, args.ready_file) == (4242, "v1", "ready file")
        raise HandoffReached

    monkeypatch.setattr(sys, "argv", ["rollcall", "--mode", "glowup", "--app-pid", "4242",
                                     "--from-version=v1", "--ready-file", "ready file"])
    monkeypatch.setattr(gui_gc, "install", lambda *a, **kw: None)
    monkeypatch.setattr(engine_inno, "build_engine", inspect)
    with pytest.raises(HandoffReached):
        app.main()


def test_real_qt_application_keeps_only_the_program_name_in_a_fresh_process():
    # On Windows Qt can reconstruct arguments from GetCommandLine. Check
    # the actual Qt object as well as what Python passed to its constructor.
    import os
    import subprocess
    import sys

    check = """
import sys
from utils import ghost_renderer, gui_gc

def inspect(app):
    assert len(app.arguments()) == 1, app.arguments()
    assert sys.argv[1:] == ["--ghost-renderer", "--probe"]
    raise SystemExit(0)

gui_gc.install = inspect
ghost_renderer.run_ghost_renderer()
raise AssertionError("renderer did not initialize Qt")
"""
    result = subprocess.run(
        [sys.executable, "-c", check, "--ghost-renderer", "--probe"], cwd=ROOT,
        env=dict(os.environ, QT_QPA_PLATFORM="offscreen"),
        stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
