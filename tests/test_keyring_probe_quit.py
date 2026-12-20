"""LaunchTab must be safe to close even with the wallet dialog still open."""
import threading
import time

from PySide6.QtCore import QThread
from PySide6.QtTest import QTest

from tabs.launch_tab import LaunchTab
from utils import credentials_manager as credentials
from utils.settings_manager import SettingsManager


def _until(predicate):
    deadline = time.monotonic() + 5
    while not predicate() and time.monotonic() < deadline:
        QTest.qWait(10)
    assert predicate()


def test_quit_detaches_a_blocked_probe_and_drops_late_messages(qapp, monkeypatch):
    entered, release, returned = threading.Event(), threading.Event(), threading.Event()
    results, messages = [], []

    def probe(self, timeout):
        entered.set()
        try:
            release.wait(8)
            credentials._dbg("late probe diagnostic")
            return True
        finally:
            returned.set()

    monkeypatch.setattr(credentials.CredentialsManager, "run_probe", probe)
    monkeypatch.setattr(LaunchTab, "_on_keyring_probe_complete", lambda _, ok: results.append(ok))
    monkeypatch.setattr(credentials, "_DEBUG_LOG_CALLBACK", messages.append)
    tab = LaunchTab(settings_manager=SettingsManager())
    try:
        assert entered.wait(3)
        tab._start_keyring_probe()
        start = time.monotonic()
        tab.shutdown()
        elapsed = time.monotonic() - start
    finally:
        release.set()
        assert returned.wait(3)
        _until(lambda: not any(t.isRunning() for t in tab.findChildren(QThread)))
    assert elapsed < 1
    assert results == []
    assert "late probe diagnostic" not in messages


def test_probe_diagnostics_and_results_reach_gui_in_order_and_can_retry(qapp, monkeypatch):
    calls, seen = [], []
    gui = threading.current_thread()

    def probe(self, timeout):
        calls.append((threading.current_thread(), timeout))
        credentials._dbg("probe diagnostic")
        return len(calls) > 1

    def log(message):
        if message == "probe diagnostic":
            seen.append(("log", threading.current_thread()))

    monkeypatch.setattr(credentials.CredentialsManager, "run_probe", probe)
    monkeypatch.setattr(credentials, "_DEBUG_LOG_CALLBACK", log)
    monkeypatch.setattr(LaunchTab, "_on_keyring_probe_complete",
                        lambda _, ok: seen.append((ok, threading.current_thread())))
    tab = LaunchTab(settings_manager=SettingsManager())
    try:
        tab._start_keyring_probe()
        _until(lambda: len(seen) == 2)
        tab._start_keyring_probe()
        _until(lambda: len(seen) == 4)
        assert seen == [("log", gui), (False, gui), ("log", gui), (True, gui)]
        assert len(calls) == 2
        assert all(t is not gui and t.daemon and timeout == 45 for t, timeout in calls)
    finally:
        tab.shutdown()


def test_closing_before_poll_drops_queued_diagnostics_and_exceptions(
        qapp, monkeypatch, capsys):
    from services import macos_biometric_gate
    from utils import macos_credential_vault

    done = threading.Event()
    results = []

    def probe(self, timeout):
        macos_biometric_gate._dbg("queued gate trace")
        macos_credential_vault._dbg("queued vault trace")
        done.set()
        raise RuntimeError("probe failed")

    monkeypatch.setenv("TTMT_BIOMETRIC_TRACE", "1")
    monkeypatch.setenv("TTMT_VAULT_TRACE", "1")
    monkeypatch.setattr(credentials.CredentialsManager, "run_probe", probe)
    monkeypatch.setattr(LaunchTab, "_on_keyring_probe_complete", lambda _, ok: results.append(ok))
    tab = LaunchTab(settings_manager=SettingsManager())
    assert done.wait(3)
    tab.shutdown()
    tab._start_keyring_probe()
    qapp.processEvents()
    assert not tab._probe_job.busy
    assert not results
    logs = capsys.readouterr()
    assert "queued gate trace" not in logs.out and "queued vault trace" not in logs.out
    assert "probe failed" not in logs.err
