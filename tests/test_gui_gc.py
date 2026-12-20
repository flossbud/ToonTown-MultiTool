"""The interpreter's cyclic collector can otherwise delete a QObject on any worker."""
from __future__ import annotations

import ast
import gc
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def probe(code):
    result = subprocess.run([sys.executable, "-c", code], cwd=ROOT,
                            env=dict(os.environ, QT_QPA_PLATFORM="offscreen"),
                            capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, (result.stdout, result.stderr)
    return result.stdout + result.stderr


def test_suite_has_the_policy():
    assert not gc.isenabled()


def test_timer_and_startup_in_a_fresh_interpreter():
    out = probe("""
import gc, threading
from utils import gui_gc
gui_gc.install()
assert not gc.isenabled()
from PySide6.QtCore import QCoreApplication
app = QCoreApplication([])
timer = gui_gc.install(app, freeze=True)
assert timer is gui_gc.install(app, freeze=True)
assert gc.get_freeze_count() == 0
app.processEvents()
assert gc.get_freeze_count() > 0
assert timer.interval() == 1000 and timer.isActive()
seen = []
def record(phase, info):
    if phase == 'start':
        seen.append((info['generation'], threading.get_ident()))
gc.callbacks.append(record)
for _ in range(300):
    timer.timeout.emit()
assert seen == [(2 if i == 300 else 1 if i % 10 == 0 else 0, threading.get_ident())
                for i in range(1, 301)]
""")
    assert out.count("[GC] collector on the GUI thread") == 1
    assert "1/10/300 s" in out and "frozen " in out and "gc.garbage=0" in out


def test_refuse_worker_calls_but_observe_explicit_library_collections():
    out = probe("""
import gc, threading
from utils import gui_gc
gui_gc.install()
def worker():
    seen = []
    def record(phase, info):
        if phase == 'start':
            seen.append(info['generation'])
    gc.callbacks.append(record)
    gui_gc.collect(0)
    gui_gc.collect(2)
    gc.collect(0)
    gc.collect(1)
    gc.callbacks.remove(record)
    print('seen', seen)
for name in ['same', 'same', 'other']:
    t = threading.Thread(target=worker, name=name)
    t.start()
    t.join()
""")
    assert out.count("seen [0, 1]") == 3
    assert out.count("[GC] refused") == 1
    assert out.count("[GC] off-GUI collection on same") == 1
    assert out.count("[GC] off-GUI collection on other") == 1


def test_worker_allocation_and_gui_connections():
    # The unsafe reproducer hangs the interpreter. Keep its two-thread workload
    # here, with automatic collection off and collection on the Qt thread.
    out = probe("""
import gc, sys, threading, weakref
from utils import gui_gc
gui_gc.install()
from PySide6.QtCore import QObject, Signal, Slot
from PySide6.QtWidgets import QApplication, QPushButton
app = QApplication([])
timer = gui_gc.install(app)
assert not gc.isenabled() and not gc.get_freeze_count()
sys.setswitchinterval(1e-4)
class Sender(QObject):
    ping = Signal()
class Receiver(QObject):
    @Slot()
    def receive(self): pass
def make():
    s = Sender()
    s.loop = s
    s.r = Receiver()
    s.ping.connect(s.r.receive)
    return weakref.ref(s.r)
rounds = 32
barrier = threading.Barrier(2, timeout=5)
def allocate():
    for _ in range(rounds):
        barrier.wait()
        objects = [[] for _ in range(5000)]
        barrier.wait()
t = threading.Thread(target=allocate)
t.start()
for _ in range(rounds):
    refs = [make() for _ in range(128)]
    buttons = [QPushButton() for _ in range(128)]
    barrier.wait()
    for button in buttons:
        button.clicked.connect(lambda: None)
    barrier.wait()
    assert all(r() is not None for r in refs)
    timer.timeout.emit()
    assert all(r() is None for r in refs)
t.join()
print('done', rounds)
""")
    assert "done 32" in out and "off-GUI" not in out


def test_collector_has_one_owner():
    forbidden = {"collect", "enable", "disable", "set_threshold", "freeze", "unfreeze"}
    errors = []
    paths = [*ROOT.glob("*.py"), *(ROOT / "services").rglob("*.py"),
             *(ROOT / "tabs").rglob("*.py"), *(ROOT / "utils").rglob("*.py")]
    for path in paths:
        if path == ROOT / "utils/gui_gc.py":
            continue
        source = path.read_text(encoding="utf-8")
        if "gc" not in source:
            continue
        nodes = list(ast.walk(ast.parse(source)))
        names = {a.asname or a.name for n in nodes if isinstance(n, ast.Import)
                 for a in n.names if a.name == "gc"}
        for n in nodes:
            if (isinstance(n, ast.ImportFrom) and n.module == "gc"
                    and any(a.name in forbidden or a.name == "*" for a in n.names)
                    or isinstance(n, ast.Attribute) and n.attr in forbidden
                    and isinstance(n.value, ast.Name) and n.value.id in names):
                errors.append(f"{path.relative_to(ROOT)}:{n.lineno}")
    assert not errors


def test_no_signal_connect_in_worker_bodies():
    """Tripwire for direct wiring in Python workers, not a call graph.

    A Python-callable connect can hold the GIL while locking Qt's signal
    mutex, including @Slot methods in PySide 6.8. Wire them on the GUI.
    """
    errors = []
    for path in [ROOT / "main.py", *(ROOT / "services").rglob("*.py"),
                 *(ROOT / "tabs").rglob("*.py"), *(ROOT / "utils").rglob("*.py")]:
        source = path.read_text(encoding="utf-8")
        if ".connect" not in source or not any(s in source for s in
                                               ("Thread", "threading.", ".submit(")):
            continue
        tree = ast.parse(source)
        names = {"run"} if "QThread" in source or "moveToThread" in source else set()
        bodies = []
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            callee = ast.unparse(node.func)
            if callee in {"threading.Thread", "Thread"}:
                target = next((kw.value for kw in node.keywords if kw.arg == "target"),
                              node.args[1] if len(node.args) > 1 else None)
            elif callee == "threading.Timer" and len(node.args) > 1:
                target = node.args[1]
            elif callee.endswith(".submit") and node.args:
                target = node.args[0]
            else:
                continue
            if isinstance(target, ast.Lambda):
                bodies.append(target)
            elif isinstance(target, (ast.Name, ast.Attribute)):
                names.add(ast.unparse(target).split(".")[-1])
        bodies.extend(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)
                      and n.name in names)
        for body in bodies:
            for call in ast.walk(body):
                if (isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)
                        and call.func.attr == "connect" and (call.args or call.keywords)):
                    errors.append(f"{path.relative_to(ROOT)}:{call.lineno}")
    assert not errors


def test_unwritable_startup_log_cannot_stop_the_collector():
    probe("""
import contextlib, gc
from utils import gui_gc
gui_gc.install()
from PySide6.QtCore import QCoreApplication

class Closed:
    def write(self, text):
        raise BrokenPipeError()
    def flush(self):
        pass

app = QCoreApplication([])
with contextlib.redirect_stdout(Closed()):
    timer = gui_gc.install(app, freeze=True)
    app.processEvents()
assert timer.isActive() and timer.interval() == 1000
assert gc.get_freeze_count() > 0
seen = []
gc.callbacks.append(lambda phase, info: seen.append(info['generation']) if phase == 'start' else None)
timer.timeout.emit()
assert seen == [0]
""")


def test_tick_restores_the_policy_after_external_enable():
    probe("""
import gc
from utils import gui_gc
from PySide6.QtCore import QCoreApplication
app = QCoreApplication([])
timer = gui_gc.install(app)
gc.enable()
timer.timeout.emit()
assert not gc.isenabled()
""")
