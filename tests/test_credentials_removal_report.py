"""Clear stored credentials and Delete account say what they could not remove.

Each delete is read back. A keyring that is slow to delete (a locked wallet
showing its unlock prompt) is waited for, and is never switched off for the
rest of the session; one that does not answer in time ends that clear, and
every login it could not remove is reported, with why. An account whose login
could not be removed is not deleted. A session whose start-up keyring probe
failed still tries the keyring when clearing. On macOS a locked or damaged
vault is reported, not swallowed.
"""
from __future__ import annotations

import sys
import time

import pytest

import keyring
import keyring.core
from keyring.backend import KeyringBackend
from keyring.errors import KeyringError, PasswordDeleteError

import utils.credentials_manager as cmod
from utils.credentials_manager import (LOGIN_NONE, LOGIN_SAVED, NOT_REMOVED_NO_ANSWER,
                                       NOT_REMOVED_STILL_THERE, NOT_REMOVED_UNREACHABLE,
                                       NOT_REMOVED_VAULT, CredentialsManager,
                                       cc_token_service, keyring_service)


class FlakyKeyring(KeyringBackend):
    """In memory. `delete_delays` are taken one per delete, in order;
    `delete_does_nothing` answers a delete without deleting; `broken`
    raises on every call (a wallet service that cannot be reached)."""
    priority = 999

    def __init__(self):
        self.store = {}
        self.delete_delays: list[float] = []
        self.delete_does_nothing = False
        self.broken: Exception | None = None

    def get_password(self, service, username):
        if self.broken:
            raise self.broken
        return self.store.get((service, username))

    def set_password(self, service, username, password):
        if self.broken:
            raise self.broken
        self.store[(service, username)] = password

    def delete_password(self, service, username):
        if self.broken:
            raise self.broken
        if self.delete_delays:
            time.sleep(self.delete_delays.pop(0))
        if self.delete_does_nothing:
            return
        if (service, username) not in self.store:
            raise PasswordDeleteError("not found")
        del self.store[(service, username)]


@pytest.fixture
def ring(tmp_path, monkeypatch):
    monkeypatch.setenv("TTMT_CONFIG_DIR", str(tmp_path))
    backend = FlakyKeyring()
    previous = keyring.core._keyring_backend
    keyring.set_keyring(backend)
    monkeypatch.setattr(keyring, "get_keyring", lambda: backend)
    yield backend
    keyring.core._keyring_backend = previous


def _manager(probe_ok=True):
    cm = CredentialsManager()
    cm._probe_complete = True
    cm._use_keyring = probe_ok
    # An empty read walks every other keyring backend on the machine.
    cm._recover_password_from_compatible_backends = lambda account_id: ""
    return cm


def _ids(cm):
    return [a.id for a in cm.get_accounts_metadata()]


def _left(ring, ids):
    return {k: v for k, v in ring.store.items() if k[1] in ids}


# ── the auditor's case A1: a delete slower than the old 1.5 s ─────────────

def test_a_slow_delete_still_removes_the_login_and_keeps_the_keyring(ring):
    cm = _manager()
    cm.add_account(label="Main", username="user-a", password="pw-a", game="ttr")
    cm.add_account(label="Clash", username="cc@e.com", password="pw-c", game="cc")
    ids = _ids(cm)
    cm.set_launcher_token(ids[1], "tok-c")
    ring.delete_delays = [1.7]          # the wallet's prompt, answered after 1.7 s

    report = cm.clear_passwords()

    assert report.complete, report.not_removed
    assert _left(ring, ids) == {}
    assert report.tokens == {ids[1]: "tok-c"}
    assert cm._use_keyring is True                      # not switched off for the session
    again = _manager()
    assert [again.login_status(i) for i in ids] == [LOGIN_NONE, LOGIN_NONE]


def test_a_delete_that_does_not_answer_is_reported_and_ends_the_clear(ring, monkeypatch):
    monkeypatch.setattr(cmod, "REMOVAL_TIMEOUT_S", 0.3)
    cm = _manager()
    for name in ("one", "two", "three"):
        cm.add_account(label=name, username=name, password=f"pw-{name}", game="ttr")
    ids = _ids(cm)
    ring.delete_delays = [3.0]          # the first delete never answers in time

    started = time.monotonic()
    report = cm.clear_passwords()
    took = time.monotonic() - started

    assert took < 1.5, took                             # one wait, not one per account
    assert report.not_removed == {i: NOT_REMOVED_NO_ANSWER for i in ids}
    assert not report.complete
    assert cm._use_keyring is True
    # Not claimed as gone: no "known to have none" mark, still read as saved.
    assert not any(cm._known_no_password(i) for i in ids)
    assert ring.store[(keyring_service(), ids[2])] == "pw-three"
    assert cm.login_status(ids[2]) == LOGIN_SAVED


# ── the auditor's case A2: the start-up probe had failed ──────────────────

def test_a_clear_after_a_failed_probe_still_removes_the_login(ring):
    cm = _manager()
    cm.add_account(label="Main", username="user-a", password="pw-a", game="ttr")
    ids = _ids(cm)
    after_failed_probe = _manager(probe_ok=False)        # what a failed probe leaves

    report = after_failed_probe.clear_passwords()

    assert report.complete, report.not_removed
    assert _left(ring, ids) == {}


def test_a_keyring_that_cannot_be_reached_is_reported(ring):
    cm = _manager()
    cm.add_account(label="Main", username="user-a", password="pw-a", game="ttr")
    ids = _ids(cm)
    ring.broken = KeyringError("the wallet service is not running")

    report = cm.clear_passwords()

    assert report.not_removed == {ids[0]: NOT_REMOVED_UNREACHABLE}
    assert not cm._known_no_password(ids[0])


def test_the_read_back_catches_a_delete_that_left_the_entry(ring):
    cm = _manager()
    cm.add_account(label="Main", username="user-a", password="pw-a", game="ttr")
    ids = _ids(cm)
    ring.delete_does_nothing = True

    report = cm.clear_passwords()

    assert report.not_removed == {ids[0]: NOT_REMOVED_STILL_THERE}


def test_no_keyring_on_this_machine_is_nothing_left_to_remove(tmp_path, monkeypatch):
    monkeypatch.setenv("TTMT_CONFIG_DIR", str(tmp_path))
    from keyring.backends import fail
    backend = fail.Keyring()
    previous = keyring.core._keyring_backend
    keyring.set_keyring(backend)
    monkeypatch.setattr(keyring, "get_keyring", lambda: backend)
    try:
        cm = _manager(probe_ok=False)
        cm.add_account(label="Main", username="user-a", password="pw-a", game="ttr")
        ids = _ids(cm)
        assert cm._get_password(ids[0]) == "pw-a"          # held in memory only

        report = cm.clear_passwords()

        assert report.complete, report.not_removed
        assert cm._get_password(ids[0]) == ""
    finally:
        keyring.core._keyring_backend = previous


def test_a_clash_token_is_revoked_even_when_its_local_copy_stays(ring):
    cm = _manager()
    cm.add_account(label="Clash", username="cc@e.com", password="", game="cc")
    ids = _ids(cm)
    cm.set_launcher_token(ids[0], "tok-c")
    ring.delete_does_nothing = True

    report = cm.clear_passwords()

    assert report.tokens == {ids[0]: "tok-c"}
    assert report.not_removed == {ids[0]: NOT_REMOVED_STILL_THERE}


# ── Delete account ─────────────────────────────────────────────────────────

def test_delete_with_a_slow_keyring_still_deletes(ring):
    cm = _manager()
    cm.add_account(label="Main", username="user-a", password="pw-a", game="ttr")
    ids = _ids(cm)
    ring.delete_delays = [1.7]

    report = cm.delete_account(0)

    assert report.complete and report.account_id == ids[0]
    assert _ids(cm) == []
    assert _left(ring, ids) == {}
    assert cm._use_keyring is True


def test_an_account_whose_login_stays_is_not_deleted(ring, monkeypatch):
    monkeypatch.setattr(cmod, "REMOVAL_TIMEOUT_S", 0.3)
    cm = _manager()
    cm.add_account(label="Main", username="user-a", password="pw-a", game="ttr")
    ids = _ids(cm)
    ring.delete_delays = [3.0]

    report = cm.delete_account(0)

    assert report.not_removed == {ids[0]: NOT_REMOVED_NO_ANSWER}
    assert _ids(cm) == ids                  # still in the list: it can be deleted again
    assert cm._use_keyring is True
    ring.delete_delays = []
    time.sleep(3.0)                         # the first delete finishes late
    assert cm.delete_account(0).complete
    assert _ids(cm) == []


# ── macOS: a locked or damaged vault ──────────────────────────────────────

def _darwin_manager(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("TTMT_CONFIG_DIR", str(tmp_path))
    monkeypatch.delenv("TTMT_MACOS_VAULT", raising=False)
    monkeypatch.setattr(sys, "platform", "darwin")
    return CredentialsManager()


def test_a_damaged_macos_vault_is_reported_not_swallowed(monkeypatch, tmp_path):
    cm = _darwin_manager(monkeypatch, tmp_path)
    assert cm._macos_vault is not None
    cm.add_account(label="Main", username="user-a", password="pw-a", game="ttr")
    ids = _ids(cm)
    (tmp_path / "vault.enc").write_bytes(b"not a vault")
    if (tmp_path / "vault.enc.bak").exists():
        (tmp_path / "vault.enc.bak").unlink()
    damaged = _darwin_manager(monkeypatch, tmp_path)

    report = damaged.clear_passwords()

    assert report.not_removed == {ids[0]: NOT_REMOVED_VAULT}
    gone = damaged.delete_account(0)
    assert gone.not_removed == {ids[0]: NOT_REMOVED_VAULT}
    assert _ids(damaged) == ids


def test_clear_reports_confirmed_and_uncertain_removals_separately(ring, monkeypatch):
    from utils.widgets.launchpad.popups import removal_lines
    manager = _manager()
    for name in ("stays", "unknown"):
        manager.add_account(name, name, "pw", "ttr")
    stays, unknown = _ids(manager)
    delete, read = ring.delete_password, ring.get_password

    def remove(service, account_id):
        if account_id != stays:
            delete(service, account_id)

    def check(service, account_id):
        if account_id == unknown:
            raise KeyringError("no read-back")
        return read(service, account_id)

    debug = []
    monkeypatch.setattr(cmod, "_dbg", debug.append)
    monkeypatch.setattr(ring, "delete_password", remove)
    monkeypatch.setattr(ring, "get_password", check)
    report = manager.clear_passwords()
    assert report.not_removed[stays] == NOT_REMOVED_STILL_THERE
    assert report.not_removed[unknown] == cmod.NOT_REMOVED_UNCONFIRMED
    lines = removal_lines(list(report.not_removed.items()), [], again="clear again", vault=False)
    assert "still saved" in lines[0]
    assert "could not be confirmed" in lines[1] and "still saved" not in lines[1]
    assert any("1 still stored" in line and "could not be confirmed" in line for line in debug)


@pytest.mark.parametrize("action", ["clear", "delete", "forget"])
def test_offline_keyring_keeps_a_token_only_login_retryable(ring, action):
    from keyring.errors import NoKeyringError
    cm = _manager()
    cm.add_account("", "clash", "", game="cc")
    aid = _ids(cm)[0]
    cm.set_launcher_token(aid, "old-token")
    cm = _manager(probe_ok=False)
    ring.broken = NoKeyringError("offline")
    if action == "clear":
        report = cm.clear_passwords()
    elif action == "forget":
        report = cm.forget_login(0)
    else:
        report = cm.delete_account(0)
    assert report.no_keyring and not report.complete
    assert _ids(cm) == [aid]
    ring.broken = None
    assert cm.delete_account(0).complete and not _left(ring, [aid])


@pytest.mark.parametrize("probe_ok", [True, False])
def test_memory_only_accounts_remain_removable_offline_even_after_restart(ring, probe_ok):
    from keyring.errors import NoKeyringError
    ring.broken = NoKeyringError("offline")
    cm = _manager(probe_ok=probe_ok)
    cm.add_account("", "ttr", "volatile")
    cm.add_account("", "clash", "", game="cc")
    cm = _manager(probe_ok=False)
    assert cm.clear_passwords().complete
    assert cm.delete_account(0).complete and cm.delete_account(0).complete


def test_clear_names_only_accounts_that_could_have_used_the_missing_service(ring):
    from keyring.errors import NoKeyringError
    cm = _manager()
    cm.add_account("", "saved", "pw")
    cm.add_account("", "empty", "", game="cc")
    cm.add_account("", "token", "", game="cc")
    saved, empty, token = _ids(cm)
    cm.set_launcher_token(token, "token")
    ring.broken = NoKeyringError("offline")
    report = cm.clear_passwords()
    assert set(report.not_removed) == {saved, token}
    assert cm.delete_account(1).complete and empty not in _ids(cm)


def test_failed_empty_write_does_not_hide_an_old_password(ring):
    from keyring.errors import NoKeyringError, PasswordSetError

    cm = _manager()
    cm.add_account("", "clash", "original", game="cc")
    aid = _ids(cm)[0]
    ring.broken = PasswordSetError("failed")
    cm.update_account(0, password="")
    ring.broken = NoKeyringError("offline")
    assert not _manager(probe_ok=False).delete_account(0).complete
    assert ring.store[cmod.keyring_service(), aid] == "original"


@pytest.mark.parametrize("action", ["delete_account", "forget_login"])
def test_only_a_missing_service_can_be_overridden(ring, action):
    from keyring.errors import NoKeyringError

    cm = _manager()
    cm.add_account("", "one", "saved")
    aid = _ids(cm)[0]
    ring.broken = NoKeyringError("offline")
    assert getattr(cm, action)(0).needs_confirmation
    ring.broken = RuntimeError("locked")
    refused = getattr(cm, action)(0, allow_missing_keyring=True)
    assert not refused.complete and not refused.needs_confirmation
    ring.broken = None
    ring.delete_does_nothing = True
    left = getattr(cm, action)(0, allow_missing_keyring=True)
    assert not left.complete and not left.needs_confirmation
    assert _ids(cm) == [aid]


def test_one_refused_entry_rules_out_anyway_for_clash(ring, monkeypatch):
    from keyring.errors import NoKeyringError

    cm = _manager()
    cm.add_account("", "one", "saved", game="cc")
    cm.set_launcher_token(_ids(cm)[0], "token")

    def blocked(service, account):
        if service == cmod.cc_token_service():
            raise NoKeyringError("offline")
        raise RuntimeError("refused")

    monkeypatch.setattr(ring, "get_password", blocked)
    monkeypatch.setattr(ring, "delete_password", blocked)
    report = cm.delete_account(0)
    assert not report.complete and not report.needs_confirmation
    assert cmod.NOT_REMOVED_NO_SERVICE not in report.not_removed.values()


def test_confirmation_cannot_override_a_later_refusal(ring, monkeypatch):
    from keyring.errors import NoKeyringError

    cm = _manager()
    cm.add_account("", "one", "saved")
    ring.broken = NoKeyringError("offline")
    assert cm.delete_account(0).needs_confirmation

    def refused(*args):
        raise RuntimeError("wallet locked")

    monkeypatch.setattr(ring, "delete_password", refused)
    assert not cm.delete_account(0, allow_missing_keyring=True).complete
    assert cm.count() == 1


def test_unmarked_older_accounts_can_leave_without_ever_having_a_wallet(ring):
    from keyring.errors import NoKeyringError

    ring.broken = NoKeyringError("offline")
    cm = _manager(probe_ok=False)
    cm.add_account("", "one", "typed", game="cc")
    cm._accounts[0].pop(cmod.NO_SAVED_PASSWORD_KEY)
    cm._accounts[0].pop(cmod.NO_SAVED_TOKEN_KEY)
    cm._save()

    for _ in range(3):
        cm = _manager(probe_ok=False)
        assert cm.delete_account(0).needs_confirmation
    assert cm.delete_account(0, allow_missing_keyring=True).complete
    assert _manager(probe_ok=False).count() == 0 and not ring.store
