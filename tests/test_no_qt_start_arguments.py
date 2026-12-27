"""Only the program name may reach Qt. MultiTool parses its own argv."""
import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
APPLICATIONS = {"QApplication", "QCoreApplication", "QGuiApplication"}
PROGRAM_NAME = ast.dump(ast.parse("sys.argv[:1]", mode="eval").body)


def _unsafe_lines(source):
    """Keep constructors in sight. A later call through an alias, subclass
    or getattr cannot be checked just by looking at that call's arguments.
    PyInstaller's freeze_support would also interpret command-line input
    before our own option handling.
    """
    tree = ast.parse(source)
    parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
    names = APPLICATIONS.copy()
    bad = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            for alias in node.names:
                if alias.name in APPLICATIONS and alias.asname:
                    names.add(alias.asname)
                if alias.name == "freeze_support":
                    bad.add(node.lineno)

    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            name = node.id
        elif isinstance(node, ast.Attribute):
            name = node.attr
            # Protect the slice as well as the call that consumes it.
            if name == "argv" and isinstance(node.value, ast.Name) and node.value.id == "sys":
                target = parents[node]
                if isinstance(node.ctx, (ast.Store, ast.Del)) or (
                        isinstance(target, ast.Subscript) and isinstance(target.ctx, (ast.Store, ast.Del))):
                    bad.add(node.lineno)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            name = node.value
        else:
            continue
        if name == "freeze_support":
            bad.add(node.lineno)
        if name not in (names if isinstance(node, ast.Name) else APPLICATIONS):
            continue
        parent = parents[node]
        if isinstance(parent, ast.Attribute) and not parent.attr.startswith("__"):
            continue
        if isinstance(parent, ast.Call):
            if (parent.func is node and not parent.keywords and len(parent.args) == 1
                    and ast.dump(parent.args[0]) == PROGRAM_NAME):
                continue
            if (isinstance(parent.func, ast.Name) and parent.func.id in ("isinstance", "issubclass")
                    and len(parent.args) == 2 and parent.args[1] is node):
                continue
        if (isinstance(parent, ast.arg) or getattr(parent, "returns", None) is node
                or isinstance(parent, ast.AnnAssign) and parent.annotation is node):
            continue
        bad.add(node.lineno)
    return sorted(bad)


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


@pytest.mark.parametrize("source", [
    pytest.param('class App(QApplication):\n    pass\nApp(sys.argv)', id='subclass'),
    pytest.param('class App(QApplication):\n    def __init__(s):\n        super().__init__(sys.argv)\nApp()', id='subclass-super'),
    pytest.param('A: type = QApplication\nA(sys.argv)', id='annotated-alias'),
    pytest.param('(A := QApplication)(sys.argv)', id='walrus'),
    pytest.param('(QApplication or X)(sys.argv)', id='or-expression'),
    pytest.param("getattr(QtWidgets,'QApplication')(sys.argv)", id='getattr'),
    pytest.param('QApplication()', id='no-args'),
    pytest.param('QApplication(*x)', id='star'),
    pytest.param('self.cls = QApplication\nself.cls(sys.argv)', id='attribute-alias'),
    pytest.param('B = A\nA = QApplication\nB(sys.argv)', id='alias-of-alias'),
    pytest.param("sys.argv[:1] = ['a','-platform','x']\nQApplication(sys.argv[:1])", id='argv-rebuilt-first'),
    pytest.param('QApplication.__init__(app, sys.argv)', id='private-init'),
    pytest.param('import PySide6.QtWidgets as W\nW.QApplication(sys.argv)', id='module-alias'),
    pytest.param('from PySide6.QtWidgets import QApplication as Q\nQ(sys.argv)', id='import-as'),
    pytest.param('import multiprocessing as mp\nmp.freeze_support()', id='qualified-freeze'),
    pytest.param('from multiprocessing import freeze_support\nfreeze_support()', id='direct-freeze'),
    pytest.param('from multiprocessing import freeze_support as run\nrun()', id='aliased-freeze'),
    pytest.param("getattr(mp, 'freeze_support')()", id='reflective-freeze'),
])
def test_guard_refuses_indirect_start_arguments_and_freeze_support(source):
    assert _unsafe_lines(source)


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
