"""Check pytest's failure path in fresh processes, outside the real test run."""
import os
from pathlib import Path
import subprocess
import sys

import pytest


CASES = """
import threading
import pytest
from PySide6.QtCore import QObject, Signal

class Receiver(QObject):
    __module__ = 'services.trial'
    ping = Signal()


def run(target):
    t = threading.Thread(target=target, name='trial')
    t.start()
    t.join(5)
    assert not t.is_alive()


def test_gui():
    owner = QObject()
    child = Receiver(owner)
    child.ping.connect(lambda: None)
    run(lambda held=child: None)


def drop():
    obj = Receiver()
    del obj


def test_drop():
    run(drop)


def test_connect():
    obj = Receiver()
    called = []
    def wire():
        try:
            obj.ping.connect(lambda: called.append(1))
        except RuntimeError:
            pass
    run(wire)
    obj.ping.emit()
    assert not called


@pytest.fixture
def cleanup():
    yield
    run(drop)


def test_late(cleanup):
    pass


def test_orphan():
    pass
"""


@pytest.mark.parametrize("case,counts", [
    ("gui", "finalize=0 connect=0"),
    ("drop", "finalize=1 connect=0"),
    ("connect", "finalize=0 connect=1"),
    ("late", "finalize=1 connect=0"),
    ("orphan", "finalize=1 connect=0"),
])
def test_pytest_enforces_worker_ownership(tmp_path, case, counts):
    test = tmp_path / "test_trial.py"
    test.write_text(CASES, encoding="utf-8")
    if case == "orphan":
        (tmp_path / "conftest.py").write_text("""
import pytest

@pytest.hookimpl(tryfirst=True)
def pytest_sessionfinish(session, exitstatus):
    from test_trial import run, drop
    run(drop)
""", encoding="utf-8")
    env = os.environ.copy()
    env.pop("TTMT_QOBJECT_TRACE", None)
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-p", "tests.conftest", "-p", "no:cacheprovider",
         "-q", f"{test}::test_{case}"],
        cwd=Path(__file__).resolve().parents[1], env=env, text=True,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=30)
    assert result.returncode == (0 if case == "gui" else 1), result.stdout
    assert f"[QtThreads] {counts}" in result.stdout, result.stdout
    if case != "gui":
        assert "thread='trial'" in result.stdout and "test_trial.py" in result.stdout
