"""Every app module must import on Python 3.9.

The AppImage, the .deb and the Debian 11 source run are on Python 3.9, where
an annotation is evaluated when its function or class is defined. There
``int | None`` is a TypeError, so one such signature in a module without
``from __future__ import annotations`` stops the whole app at import, and
only on those builds. Newer syntax (``match``, a parenthesised ``with``)
fails the same way. This test reads the source, so it holds on any Python.
"""
from __future__ import annotations

import ast
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
OLDEST = (3, 9)
NOT_SHIPPED = ("tests/", "scripts/", "docs/")


def _app_modules() -> list[str]:
    out = subprocess.run(["git", "ls-files", "*.py"], cwd=ROOT,
                         capture_output=True, text=True)
    if out.returncode != 0:                 # a copy without git: walk the tree
        found = [str(p.relative_to(ROOT)).replace("\\", "/")
                 for p in ROOT.rglob("*.py")]
    else:
        found = out.stdout.split()
    return sorted(f for f in found if not f.startswith(NOT_SHIPPED)
                  and not f.startswith("."))


def _postponed(tree: ast.Module) -> bool:
    return any(isinstance(n, ast.ImportFrom) and n.module == "__future__"
               and any(a.name == "annotations" for a in n.names)
               for n in tree.body)


def _is_union(node: ast.AST) -> bool:
    return any(isinstance(n, ast.BinOp) and isinstance(n.op, ast.BitOr)
               for n in ast.walk(node))


class _Evaluated(ast.NodeVisitor):
    """The annotations Python 3.9 evaluates: every signature, and a variable
    annotation at module or class level (not one inside a function)."""

    def __init__(self) -> None:
        self.found: list[str] = []
        self._in_function = 0

    def _signature(self, node) -> None:
        a = node.args
        every = a.posonlyargs + a.args + a.kwonlyargs
        every += [x for x in (a.vararg, a.kwarg) if x is not None]
        for arg in every:
            if arg.annotation is not None and _is_union(arg.annotation):
                self.found.append(
                    f"line {arg.annotation.lineno}: {node.name}({arg.arg}: ... | ...)")
        if node.returns is not None and _is_union(node.returns):
            self.found.append(f"line {node.returns.lineno}: {node.name}() -> ... | ...")
        self._in_function += 1
        self.generic_visit(node)
        self._in_function -= 1

    visit_FunctionDef = _signature
    visit_AsyncFunctionDef = _signature

    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        if not self._in_function and _is_union(node.annotation):
            self.found.append(f"line {node.lineno}: a variable annotated ... | ...")
        self.generic_visit(node)


def problems(source: str) -> list[str]:
    try:
        tree = ast.parse(source, feature_version=OLDEST)
    except SyntaxError as exc:
        return [f"line {exc.lineno}: not Python {OLDEST[0]}.{OLDEST[1]} syntax ({exc.msg})"]
    if _postponed(tree):
        return []
    seen = _Evaluated()
    seen.visit(tree)
    return seen.found


def test_the_check_sees_what_python_39_refuses():
    assert problems("def f(a: int | None = None): pass\n")
    assert problems("def f() -> int | None: pass\n")
    assert problems("class C:\n    x: int | None = None\n")
    assert problems("x: int | None = None\n")
    assert problems("match x:\n    case 1: pass\n")


def test_the_check_passes_what_python_39_accepts():
    assert not problems(
        "from __future__ import annotations\ndef f(a: int | None = None): pass\n")
    assert not problems("def f():\n    x: int | None = None\n")     # never evaluated
    assert not problems("def f(a=1 | 2): return a | 4\n")           # not an annotation
    assert not problems("from typing import Optional\ndef f(a: Optional[int] = None): pass\n")


def test_there_are_app_modules_to_check():
    modules = _app_modules()
    assert "main.py" in modules and len(modules) > 100


@pytest.mark.parametrize("module", _app_modules())
def test_module_imports_on_python_39(module):
    found = problems((ROOT / module).read_text(encoding="utf-8"))
    assert not found, (
        f"{module} cannot be imported on Python 3.9 (the AppImage and .deb): "
        + "; ".join(found[:4])
        + ". Add 'from __future__ import annotations' at its top.")
