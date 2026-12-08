"""No Python accessibility interface, anywhere in MultiTool.

Why: a Python QAccessible factory crashes the app with SIGSEGV the first time
a QtWebEngine page takes the focus (a click into a docked site page; seen on
macOS on 2026-12-08, reproduced on Linux under offscreen and xcb).
QAccessible.installFactory hands Qt a factory that it calls for EVERY object it
wants an interface for. PySide wraps that object in Python before the factory
runs. QtWebEngine's view item is a QQuickItem that PySide cannot wrap. It asks
for its interface in its focusInEvent, and the wrap dereferences null. No check
inside the factory helps, because it is never reached. It crashes whether or
not a screen reader is on.

Registering a Python interface per widget (QAccessible.
registerAccessibleInterface) is no way out either: Python keeps ownership of an
object that Qt's interface cache also deletes, so dropping the wrapper or
deleting the widget segfaults.

So: no installFactory, no registerAccessibleInterface, no Python subclass of a
QAccessible*Interface or QAccessibleWidget / QAccessibleObject in any source
file outside tests/. The kit pushes names and descriptions onto the widgets
instead (utils/toonkit/a11y.py). The second test runs the crash's own case in
a child process: the kit imported, a web view given the focus.
"""
from __future__ import annotations

import ast
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
NOT_CHECKED = ("tests/", "docs/")
FORBIDDEN_CALLS = {"installFactory", "registerAccessibleInterface"}


def _sources() -> list[str]:
    out = subprocess.run(["git", "ls-files", "*.py"], cwd=ROOT,
                         capture_output=True, text=True)
    if out.returncode != 0:                 # a copy without git: walk the tree
        found = [str(p.relative_to(ROOT)).replace("\\", "/") for p in ROOT.rglob("*.py")]
    else:
        found = out.stdout.split()
    return sorted(f for f in found if not f.startswith(NOT_CHECKED) and not f.startswith("."))


def _base_name(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return ""


def _accessibility_base(name: str) -> bool:
    """A Qt class whose Python subclass would be handed to Qt as an interface
    (QAccessibleWidget, QAccessibleObject, QAccessibleInterface,
    QAccessibleActionInterface, ...). Events (QAccessibleEvent and kin) are
    not interfaces."""
    return name.startswith("QAccessible") and not name.endswith("Event") and (
        name.endswith("Interface") or name in {"QAccessibleWidget", "QAccessibleObject",
                                               "QAccessibleApplication"})


def problems(source: str, where: str = "<source>") -> list[str]:
    found = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Call):
            called = _base_name(node.func)
            if called in FORBIDDEN_CALLS:
                found.append(f"{where}:{node.lineno}: {called}(...)")
        elif isinstance(node, ast.ClassDef):
            for base in node.bases:
                if _accessibility_base(_base_name(base)):
                    found.append(f"{where}:{node.lineno}: class {node.name}"
                                 f"({_base_name(base)})")
    return found


def test_the_check_sees_each_forbidden_form():
    source = (
        "from PySide6.QtGui import QAccessible\n"
        "from PySide6.QtWidgets import QAccessibleWidget\n"
        "QAccessible.installFactory(lambda n, o: None)\n"
        "QAccessible.registerAccessibleInterface(None)\n"
        "class A(QAccessibleWidget): pass\n"
        "class B(QtGui.QAccessibleActionInterface): pass\n"
    )
    assert len(problems(source)) == 4


def test_the_check_lets_qt_events_and_names_through():
    source = (
        "from PySide6.QtGui import QAccessible, QAccessibleEvent\n"
        "QAccessible.updateAccessibility(QAccessibleEvent(w, QAccessible.Alert))\n"
        "w.setAccessibleName('Play')\n"
        "class E(QAccessibleEvent): pass\n"
    )
    assert problems(source) == []


def test_no_python_accessibility_interface_in_any_source_file():
    sources = _sources()
    assert any(f.endswith("utils/toonkit/a11y.py") for f in sources)
    found = []
    for rel in sources:
        found += problems((ROOT / rel).read_text(encoding="utf-8"), rel)
    assert found == [], "\n".join(found)


@pytest.mark.parametrize("reader", ["inactive", "active"])
def test_a_web_page_can_take_the_focus_with_the_kit_loaded(reader):
    """The crash's own case: the kit imported, a page pressed and focused.
    Exits 0 on a tree without a Python factory; SIGSEGV with one."""
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", TTMT_NO_VENV_REEXEC="1")
    run = subprocess.run([sys.executable, str(ROOT / "tests" / "_a11y_web_focus.py"), reader],
                         cwd=ROOT, env=env, capture_output=True, text=True, timeout=120)
    said = run.stdout + run.stderr
    if run.returncode == 3 and "NOENGINE" in said:
        pytest.skip("QtWebEngine cannot start here: " + said.strip().splitlines()[-1])
    assert run.returncode == 0 and "ALIVE" in said, (
        f"exit {run.returncode}\n{said[-3000:]}")
