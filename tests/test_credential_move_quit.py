"""Quit at a known point in a real probe, using only synthetic stores."""
import json
import os
from pathlib import Path
import sys
import threading
import time

import keyring.core
import pytest

from services import macos_biometric_gate as gate
from tabs.launch_tab import LaunchTab
from tests.test_credentials_manager_macos_unlock import _RecordingBackend
from tests.test_credentials_v1_leftover import _v1_blob
from utils import credentials_manager as credentials
from utils.settings_manager import SettingsManager


@pytest.fixture
def stores(monkeypatch, tmp_path):
    ring = _RecordingBackend()
    monkeypatch.setenv("TTMT_CONFIG_DIR", str(tmp_path))
    monkeypatch.delenv("TTMT_MACOS_VAULT", raising=False)
    monkeypatch.delenv("TTMT_VAULT_KEEP_LEGACY", raising=False)
    monkeypatch.setattr(keyring.core, "_keyring_backend", ring)
    monkeypatch.setattr(keyring, "get_keyring", lambda: ring)
    monkeypatch.setattr(credentials.CredentialsManager, "_available_explicit_backends",
                        lambda self: [ring])
    monkeypatch.setattr(gate, "authenticate", lambda *a: gate.BiometricResult.SUCCESS)
    return ring


def _manager(system, monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(sys, "platform", system)
        return credentials.CredentialsManager()


def _prepare(system, tmp_path, ring):
    accounts = [{"id": str(i), "game": "ttr", "username": f"user{i}"} for i in range(3)]
    if system == "darwin":
        (tmp_path / "accounts.json").write_text(json.dumps(accounts))
        for row in accounts:
            ring.store[credentials.keyring_service(), row["id"]] = "fake-" + row["username"]
    else:
        if not any(os.path.exists(p) for p in ("/etc/machine-id", "/var/lib/dbus/machine-id")):
            pytest.skip("v1 migration needs a Linux machine ID")
        for row in accounts:
            row["password"] = "fake-" + row["username"]
        (tmp_path / "credentials.enc").write_bytes(_v1_blob(accounts))


def _saved(ring):
    return {uid: value for (_, uid), value in ring.store.items() if uid != "__ttmt_probe__"}


@pytest.mark.parametrize("system", ["linux", "darwin"])
def test_quit_finishes_only_the_current_login_then_restart_completes_the_rest(
        system, qapp, stores, tmp_path, monkeypatch):
    _prepare(system, tmp_path, stores)
    cm = _manager(system, monkeypatch)
    entered = threading.Event()
    workers = []
    obj, method = ((cm, "_set_password") if system == "linux"
                   else (cm._macos_vault, "set_password"))
    original = getattr(obj, method)

    def write(*args):
        answer = original(*args)
        workers.append(threading.current_thread())
        entered.set()
        cm._closing.wait(5)
        credentials._dbg("move in progress")
        return answer

    monkeypatch.setattr(obj, method, write)
    tab = LaunchTab(settings_manager=SettingsManager(), cred_manager=cm)
    try:
        assert entered.wait(3)
        start = time.monotonic()
        tab.shutdown()
        assert time.monotonic() - start < 1.5
        records = json.loads((tmp_path / "accounts.json").read_text())
        if system == "linux":
            assert len(records) == 1
            assert _saved(stores) == {records[0]["id"]: "fake-user0"}
            assert (tmp_path / "credentials.enc").exists()
        else:
            assert _saved(stores) == {"1": "fake-user1", "2": "fake-user2"}
    finally:
        cm._closing.set()
        for thread in workers:
            thread.join(3)
            assert not thread.is_alive()

    assert len(workers) == 1
    assert "move in progress" in Path(credentials._DEBUG_LOG_PATH).read_text(encoding="utf-8")
    again = _manager(system, monkeypatch)
    assert again.run_probe()
    assert [a["username"] for a in again._accounts] == ["user0", "user1", "user2"]
    expected = {a["id"]: "fake-" + a["username"] for a in again._accounts}
    if system == "linux":
        assert _saved(stores) == expected
        assert not (tmp_path / "credentials.enc").exists()
    else:
        assert not _saved(stores)
        assert {uid: again._macos_vault.get_password(uid) for uid in expected} == expected


@pytest.mark.parametrize("system", ["linux", "darwin"])
def test_quit_while_unlock_is_waiting_starts_no_move(
        system, qapp, stores, tmp_path, monkeypatch):
    _prepare(system, tmp_path, stores)
    cm = _manager(system, monkeypatch)
    before = _saved(stores)
    entered, release = threading.Event(), threading.Event()
    workers = []
    original = cm.run_probe

    def probe(timeout):
        workers.append(threading.current_thread())
        return original(timeout)

    def question(*args):
        entered.set()
        release.wait(5)
        return gate.BiometricResult.SUCCESS if system == "darwin" else "present"

    monkeypatch.setattr(cm, "run_probe", probe)
    if system == "darwin":
        monkeypatch.setattr(gate, "authenticate", question)
    else:
        monkeypatch.setattr(stores, "get_password", question)
    tab = LaunchTab(settings_manager=SettingsManager(), cred_manager=cm)
    try:
        assert entered.wait(3)
        start = time.monotonic()
        tab.shutdown()
        assert time.monotonic() - start < 1
    finally:
        release.set()
        for thread in workers:
            thread.join(3)
            assert not thread.is_alive()
    assert _saved(stores) == before
    assert not any(call[0] in ("set", "delete") for call in stores.calls)
    if system == "linux":
        assert not cm._accounts and (tmp_path / "credentials.enc").exists()


def test_shutdown_preserves_queued_probe_log_without_dispatching_a_result(
        qapp, stores, monkeypatch, tmp_path):
    cm = credentials.CredentialsManager()
    log = tmp_path / "probe.log"
    monkeypatch.setattr(credentials, "_DEBUG_LOG_PATH", str(log))
    done = threading.Event()
    results = []

    def probe(timeout):
        credentials._dbg("last line before quit")
        done.set()
        return True

    monkeypatch.setattr(cm, "run_probe", probe)
    monkeypatch.setattr(LaunchTab, "_on_keyring_probe_complete", lambda _, ok: results.append(ok))
    tab = LaunchTab(settings_manager=SettingsManager(), cred_manager=cm)
    assert done.wait(3)
    tab.shutdown()
    tab.shutdown()
    qapp.processEvents()
    assert not results
    assert log.read_text().count("last line before quit") == 1


def test_shutdown_has_one_two_second_budget_even_if_a_move_cannot_finish(
        qapp, stores, tmp_path, monkeypatch):
    _prepare("darwin", tmp_path, stores)
    cm = _manager("darwin", monkeypatch)
    entered, release = threading.Event(), threading.Event()
    workers = []

    def stuck(uid, game):
        workers.append(threading.current_thread())
        entered.set()
        release.wait(6)
        return False

    monkeypatch.setattr(cm, "_macos_migrate_one_account", stuck)
    tab = LaunchTab(settings_manager=SettingsManager(), cred_manager=cm)
    try:
        assert entered.wait(3)
        start = time.monotonic()
        tab.shutdown()
        tab.shutdown()
        assert 1.8 <= time.monotonic() - start < 3
    finally:
        release.set()
        for worker in workers:
            worker.join(3)
            assert not worker.is_alive()
    assert len(workers) == 1


def test_v1_reuses_an_unlisted_write_and_preserves_preexisting_accounts(
        stores, tmp_path, monkeypatch):
    _prepare("linux", tmp_path, stores)
    old = {"id": "original", "username": "user0"}
    (tmp_path / "accounts.json").write_text(json.dumps([old]))
    cm = _manager("linux", monkeypatch)

    class Interrupted(BaseException):
        pass

    def interrupt(*args):
        raise Interrupted

    with monkeypatch.context() as patch:
        patch.setattr(credentials, "write_accounts", interrupt)
        with pytest.raises(Interrupted):
            cm.run_probe()
    stranded = _saved(stores)
    assert len(stranded) == 1

    again = _manager("linux", monkeypatch)
    assert again.run_probe()
    assert again._accounts[0] == old
    expected = {a["id"]: "fake-" + a["username"] for a in again._accounts[1:]}
    assert len(expected) == 3 and stranded.items() <= expected.items()
    assert _saved(stores) == expected
    assert not (tmp_path / "credentials.enc").exists()


def test_probe_scheduled_before_shutdown_cannot_open_a_late_prompt(stores, monkeypatch):
    cm = _manager("linux", monkeypatch)
    cm.finish_moves()
    cm.run_probe()
    assert stores.calls == []
