"""Prove the lab switch records a real last release and worker connects."""
import os
from pathlib import Path
import subprocess
import sys


def test_probe_is_opt_in_and_omits_values():
    result = subprocess.run([sys.executable, "-c", """
import os, threading
from functools import partial
from PySide6.QtCore import QObject, Signal, SignalInstance, Slot
from scripts import qt_thread_probe

original = SignalInstance.connect
os.environ.pop("TTMT_QOBJECT_TRACE", None)
qt_thread_probe.install()
assert SignalInstance.connect is original
os.environ["TTMT_QOBJECT_TRACE"] = "1"
qt_thread_probe.install()
qt_thread_probe.install()

class Receiver(QObject):
    __module__ = "services.trial"
    ping = Signal()
    @Slot()
    def receive(self):
        pass

def wire():
    r = Receiver()
    r.ping.connect(lambda: None)
    r.ping.connect(r.receive)
    r.ping.connect(partial(print, "sensitive-value"))
    child = Receiver(r)

r = Receiver()
r.ping.connect(r.receive)
t = threading.Thread(target=wire, name="probe-thread")
t.start()
t.join()
"""], cwd=Path(__file__).resolve().parents[1], text=True, capture_output=True, timeout=20)
    assert result.returncode == 0, result.stderr
    assert result.stderr.count("[QtThreads] watching") == 1
    assert result.stderr.count("[QtThreads] finalize services.trial.Receiver") == 1
    assert result.stderr.count("[QtThreads] connect ") == 3
    assert result.stderr.count("thread='probe-thread'") == 4
    assert ":wire" in result.stderr and "sensitive-value" not in result.stderr
