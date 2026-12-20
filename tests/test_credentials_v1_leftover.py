"""Linux: the v1 credentials file does not outlive its migration.

The oldest Linux versions kept passwords in credentials.enc, encrypted with a
key made from /etc/machine-id (readable by everyone) and the user id with a
fixed salt, so anyone who can read the file and knows those two can open it.
Once its accounts are in the keyring the file is overwritten and removed; a
credentials.enc.migrated an older version left behind is removed at start;
and "Clear stored credentials" removes one too.
"""
from __future__ import annotations

import base64
import json
import os

import pytest

import keyring
import keyring.core
from keyring.backend import KeyringBackend

pytestmark = pytest.mark.skipif(not os.path.exists("/etc/machine-id")
                                and not os.path.exists("/var/lib/dbus/machine-id"),
                                reason="needs a machine id, as the v1 file's key does")


class _Ring(KeyringBackend):
    priority = 999

    def __init__(self):
        self.store = {}

    def get_password(self, s, u):
        return self.store.get((s, u))

    def set_password(self, s, u, p):
        self.store[(s, u)] = p

    def delete_password(self, s, u):
        self.store.pop((s, u), None)


@pytest.fixture
def ring(tmp_path, monkeypatch):
    monkeypatch.setenv("TTMT_CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr("sys.platform", "linux")
    backend = _Ring()
    previous = keyring.core._keyring_backend
    keyring.set_keyring(backend)
    monkeypatch.setattr(keyring, "get_keyring", lambda: backend)
    yield backend
    keyring.core._keyring_backend = previous


def _v1_blob(accounts) -> bytes:
    from cryptography.fernet import Fernet
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
    machine_id = ""
    for path in ("/etc/machine-id", "/var/lib/dbus/machine-id"):
        if os.path.exists(path):
            machine_id = open(path).read().strip()
            break
    kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32,
                     salt=b"toontown-multitool-v1-cred-salt", iterations=480_000)
    key = base64.urlsafe_b64encode(kdf.derive(f"{machine_id}:{os.getuid()}".encode()))
    return Fernet(key).encrypt(json.dumps(accounts).encode())


def _left(tmp_path):
    return sorted(f for f in os.listdir(tmp_path) if f.startswith("credentials"))


def test_the_v1_file_is_removed_once_migrated(ring, tmp_path):
    (tmp_path / "credentials.enc").write_bytes(
        _v1_blob([{"label": "x", "username": "u", "password": "SENTINEL-v1"}]))
    from utils.credentials_manager import CredentialsManager
    cm = CredentialsManager()
    cm.run_probe(timeout=2)                  # the deferred migration runs here

    assert [a.password for a in cm.get_accounts()] == ["SENTINEL-v1"]
    assert _left(tmp_path) == []


def test_a_migrated_copy_left_by_an_older_version_is_removed_at_start(ring, tmp_path):
    (tmp_path / "credentials.enc.migrated").write_bytes(_v1_blob([{"password": "SENTINEL-v1"}]))
    from utils.credentials_manager import CredentialsManager
    CredentialsManager()

    assert _left(tmp_path) == []


def test_clear_stored_credentials_removes_a_migrated_copy(ring, tmp_path):
    from utils.credentials_manager import CredentialsManager
    cm = CredentialsManager()
    cm._probe_complete = True
    (tmp_path / "credentials.enc.migrated").write_bytes(_v1_blob([{"password": "SENTINEL-v1"}]))

    cm.clear_passwords()

    assert _left(tmp_path) == []


def test_the_v1_file_stays_until_every_password_reads_back(ring, tmp_path, monkeypatch):
    """A keyring that drops the write: the file is kept and no account is
    added, so the next start migrates it once, with no doubles."""
    (tmp_path / "credentials.enc").write_bytes(
        _v1_blob([{"label": "x", "username": "u", "password": "SENTINEL-v1"}]))
    from utils.credentials_manager import CredentialsManager
    monkeypatch.setattr(ring, "set_password", lambda s, u, p: None)
    cm = CredentialsManager()
    cm.run_probe(timeout=2)
    assert cm.get_accounts_metadata() == []
    assert _left(tmp_path) == ["credentials.enc"]

    monkeypatch.undo()
    monkeypatch.setenv("TTMT_CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr("sys.platform", "linux")
    monkeypatch.setattr(keyring, "get_keyring", lambda: ring)
    again = CredentialsManager()
    again.run_probe(timeout=2)
    assert [a.password for a in again.get_accounts()] == ["SENTINEL-v1"]
    assert _left(tmp_path) == []


def test_clear_removes_a_v1_file_whose_migration_never_ran(ring, tmp_path):
    from utils.credentials_manager import CredentialsManager
    cm = CredentialsManager()               # the probe never ran: migration deferred
    (tmp_path / "credentials.enc").write_bytes(_v1_blob([{"password": "SENTINEL-v1"}]))

    cm.clear_passwords()

    assert _left(tmp_path) == []


def _restart():
    from utils.credentials_manager import CredentialsManager
    cm = CredentialsManager()
    cm._recover_password_from_compatible_backends = lambda _: "stale-wallet"
    cm.run_probe(timeout=2)
    return cm


@pytest.fixture
def unfinished(ring, tmp_path, monkeypatch):
    path = tmp_path / "credentials.enc"
    path.write_bytes(_v1_blob([{"username": name, "password": pw} for name, pw in
                               [("same", "first"), ("same", "second"), ("last", "third")]]))
    real = ring.set_password

    def refuse_last(service, user, password):
        if password == "third":
            raise RuntimeError("test wallet stopped")
        real(service, user, password)

    with monkeypatch.context() as patch:
        patch.setattr(ring, "set_password", refuse_last)
        cm = _restart()
    cm._use_keyring = True
    assert path.exists() and cm.count() == 2
    return cm, path


@pytest.mark.parametrize("action", ["delete", "forget", "clear", "blocked-copy"])
def test_removing_a_moved_login_also_removes_its_v1_copy(unfinished, ring, tmp_path, action):
    cm, path = unfinished
    old = path.read_bytes()
    first, second = [a.id for a in cm.get_accounts_metadata()]
    if action == "delete":
        assert cm.delete_account(0).complete
    elif action == "forget":
        cm.update_account(0, password="")
    elif action == "blocked-copy":
        (tmp_path / "accounts.json.damaged").mkdir()
        assert cm.delete_account(0).account_only_remains
    else:
        assert cm.clear_passwords().complete

    if action == "clear":
        assert not path.exists()
    else:
        assert path.read_bytes() != old
        _, source, rows = cm._read_v1(path)
        assert rows == [None, {"username": "same", "password": "second"},
                        {"username": "last", "password": "third"}]
    assert "first" not in ring.store.values()
    again = _restart()
    ids = [a.id for a in again.get_accounts_metadata()]
    assert (first in ids) == (action != "delete")
    assert second in ids and not path.exists()
    assert "first" not in ring.store.values()
    if first in ids:
        assert again._get_password(first) == ""
    if action == "clear":
        assert len(ids) == 2 and again._get_password(second) == ""
    else:
        assert again._get_password(second) == "second"
        assert len(ids) == (2 if action == "delete" else 3)
        import uuid
        assert ids[-1] == str(uuid.uuid5(source, "2"))
        assert again._get_password(ids[-1]) == "third"


@pytest.mark.parametrize("action", ["delete", "forget"])
def test_failed_v1_rewrite_preserves_the_original_and_allows_retry(
        unfinished, ring, tmp_path, monkeypatch, action):
    cm, path = unfinished
    old = path.read_bytes()
    ids = [a.id for a in cm.get_accounts_metadata()]
    replace = os.replace

    def refuse(src, dst):
        if os.fspath(dst) == str(path):
            raise PermissionError
        return replace(src, dst)

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", refuse)
        if action == "delete":
            report = cm.delete_account(0)
            assert not report.complete and "credentials.enc" in report.not_removed[ids[0]]
        else:
            assert cm.update_account(0, password="") is False
    assert path.read_bytes() == old and not list(tmp_path.glob("*.tmp"))
    assert [a.id for a in cm.get_accounts_metadata()] == ids
    again = _restart()
    assert [a.id for a in again.get_accounts_metadata()][:2] == ids and again.count() == 3
    assert again.delete_account(0).complete
    assert ids[0] not in [a.id for a in _restart().get_accounts_metadata()]


def test_clear_reports_a_v1_file_it_cannot_remove(unfinished, monkeypatch):
    cm, path = unfinished
    monkeypatch.setattr(cm, "_shred", lambda name, **kwargs: False)
    report = cm.clear_passwords()
    assert path.exists() and not report.complete
    assert "credentials.enc" in report.failure_log()


def test_removal_during_v1_migration_offers_retry_without_waiting(unfinished):
    cm, path = unfinished
    original = path.read_bytes()
    with cm._v1_lock:
        assert not cm.delete_account(0).complete
        assert cm.update_account(0, password="") is False
        assert not cm.clear_passwords().complete
    assert path.read_bytes() == original
    assert cm.count() == 2 and cm.delete_account(0).complete


def test_multiple_deletions_before_probe_keep_the_last_rows_id(unfinished):
    from utils.credentials_manager import CredentialsManager
    import uuid
    cm, path = unfinished
    _, source, _ = cm._read_v1(path)
    before_probe = CredentialsManager()
    assert before_probe.delete_account(0).complete
    assert before_probe.delete_account(0).complete
    again = _restart()
    last = str(uuid.uuid5(source, "2"))
    assert [a.id for a in again.get_accounts_metadata()] == [last]
    assert again._get_password(last) == "third"


@pytest.mark.parametrize("action", ["delete", "forget"])
@pytest.mark.parametrize("contents", [b"", bytes(5000), b"cut short"])
def test_unusable_v1_file_does_not_block_removal(unfinished, ring, contents, action):
    cm, path = unfinished
    path.write_bytes(contents)
    warnings = []
    if action == "delete":
        report = cm.delete_account(0)
        assert report.complete
        assert report.unreadable_v1 == bool(any(contents))
    else:
        assert cm.update_account(0, password="", on_v1_unreadable=lambda: warnings.append(1))
        assert len(warnings) == int(any(contents))
    assert "first" not in ring.store.values()
    if any(contents):
        assert path.read_bytes() == contents
    else:
        assert not path.exists()


def test_start_cleans_an_interrupted_zero_overwrite_before_the_wallet_probe(ring, tmp_path):
    from utils.credentials_manager import CredentialsManager
    path = tmp_path / "credentials.enc"
    path.write_bytes(bytes(10000))
    CredentialsManager()
    assert not path.exists()


@pytest.mark.parametrize("deny_read", [False, True])
def test_clear_removes_an_undecryptable_original_and_temp(unfinished, tmp_path, deny_read):
    cm, path = unfinished
    path.write_bytes(b"truncated")
    path.with_name("credentials.enc.tmp").write_bytes(b"unfinished rewrite")
    if deny_read:
        path.chmod(0)
    assert cm.clear_passwords().complete
    assert _left(tmp_path) == []


def test_clear_reports_failure_to_remove_an_undecryptable_original(unfinished, monkeypatch):
    from utils.credentials_manager import NOT_REMOVED_V1
    cm, path = unfinished
    path.write_bytes(b"truncated")
    temp = path.with_name("credentials.enc.tmp")
    temp.write_bytes(b"unfinished rewrite")
    remove = os.remove

    def refuse(name):
        if os.fspath(name) == str(path):
            raise PermissionError
        return remove(name)

    monkeypatch.setattr(os, "remove", refuse)
    report = cm.clear_passwords()
    assert report.not_removed == {"": NOT_REMOVED_V1}
    assert path.exists() and not temp.exists()


def test_v1_rewrite_uses_private_fixed_temp(unfinished, monkeypatch):
    import stat
    cm, path = unfinished
    temp = path.with_name("credentials.enc.tmp")
    replace = os.replace
    seen = []

    def inspect(src, dst):
        if os.fspath(dst) == str(path):
            seen.append((os.fspath(src), stat.S_IMODE(os.stat(src).st_mode)))
        return replace(src, dst)

    monkeypatch.setattr(os, "replace", inspect)
    assert cm.delete_account(0).complete
    assert seen == [(str(temp), 0o600)]
    assert not temp.exists()


@pytest.mark.parametrize("action", ["startup", "clear"])
def test_old_v1_temporary_file_is_cleaned(ring, tmp_path, action):
    from utils.credentials_manager import CredentialsManager
    cm = CredentialsManager()
    temp = tmp_path / "credentials.enc.tmp"
    temp.write_bytes(_v1_blob([{"password": "other"}]))
    if action == "startup":
        CredentialsManager()
    else:
        assert cm.clear_passwords().complete
    assert not temp.exists()


def test_clear_cannot_report_success_with_a_blocked_temporary_file(ring, tmp_path):
    from utils.credentials_manager import CredentialsManager
    cm = CredentialsManager()
    (tmp_path / "credentials.enc.tmp").mkdir()
    assert not cm.clear_passwords().complete


def test_rewrite_never_follows_an_existing_temp_link(unfinished):
    cm, path = unfinished
    temp = path.with_name("credentials.enc.tmp")
    target = path.with_name("unrelated")
    target.write_bytes(b"untouched")
    temp.symlink_to(target)
    assert not cm.delete_account(0).complete
    assert target.read_bytes() == b"untouched"
    assert cm.clear_passwords().complete
    assert target.read_bytes() == b"untouched" and not temp.is_symlink()


@pytest.mark.parametrize("action", ["delete", "forget"])
def test_temporary_v1_read_failure_keeps_login_for_retry(unfinished, action, monkeypatch):
    cm, _ = unfinished
    aid = cm.get_accounts_metadata()[0].id

    def unavailable(*args):
        raise PermissionError

    with monkeypatch.context() as patch:
        patch.setattr(cm, "_read_v1", unavailable)
        if action == "delete":
            report = cm.delete_account(0)
            assert not report.complete and not report.unreadable_v1
        else:
            assert cm.update_account(0, password="") is False
        assert cm.get_accounts_metadata()[0].id == aid
        assert cm._get_password(aid) == "first"
    assert cm.delete_account(0).complete
    assert aid not in {a.id for a in _restart().get_accounts_metadata()}


@pytest.mark.parametrize("action", ["delete_account", "forget_login"])
def test_unrelated_account_never_needs_the_legacy_file(unfinished, monkeypatch, action):
    cm, _ = unfinished
    cm.add_account("", "new", "secret")
    monkeypatch.setattr(cm, "_v1_present", lambda *a, **kw: pytest.fail("checked unrelated file"))
    assert getattr(cm, action)(cm.count() - 1).complete


def test_dangling_legacy_symlink_cannot_restore_a_login(unfinished):
    cm, path = unfinished
    path.unlink()
    path.symlink_to(path.with_name("missing"))
    assert cm.delete_account(0).complete
    assert path.is_symlink()


@pytest.mark.parametrize("link", [os.link, os.symlink])
def test_empty_linked_legacy_file_is_left_alone(tmp_path, link):
    from utils.credentials_manager import CredentialsManager

    source = tmp_path / "saved"
    source.touch()
    path = tmp_path / "credentials.enc"
    link(source, path)
    assert CredentialsManager._v1_present(path)
    assert path.samefile(source)


@pytest.mark.parametrize("link", [os.link, os.symlink])
def test_link_moves_legacy_logins_without_overwriting_the_target(ring, tmp_path, link):
    target = tmp_path / "old"
    original = _v1_blob([{"username": "one", "password": "secret"}])
    target.write_bytes(original)
    path = tmp_path / "credentials.enc"
    link(target, path)

    again = _restart()
    assert [a.password for a in again.get_accounts()] == ["secret"]
    assert target.read_bytes() == original and not path.is_symlink()


@pytest.mark.parametrize("name", ["credentials.enc", "credentials.enc.migrated"])
@pytest.mark.parametrize("link", [os.link, os.symlink])
def test_clear_warns_about_the_other_copy_without_overwriting_it(unfinished, name, link):
    from utils.widgets.launchpad.popups import removal_lines
    cm, path = unfinished
    backup = path.with_name("backup")
    original = path.read_bytes()
    path.rename(backup)
    linked = path.with_name(name)
    link(backup, linked)
    report = cm.clear_passwords()
    assert not linked.exists() and backup.read_bytes() == original
    assert not report.complete
    notice = " ".join(removal_lines(list(report.not_removed.items()), [],
                                    again="clear again", vault=False))
    assert "another copy" in notice.lower() and "old password file" in notice
    assert "Unlock your keyring" not in notice and str(backup) not in notice


def test_replaced_v1_temp_is_neither_published_nor_removed(unfinished, monkeypatch):
    cm, path = unfinished
    original = path.read_bytes()
    temp = path.with_name("credentials.enc.tmp")
    sync = os.fsync

    def swap(fd):
        sync(fd)
        if temp.exists():
            temp.unlink()
            temp.write_bytes(b"another writer")

    monkeypatch.setattr(os, "fsync", swap)
    assert not cm.delete_account(0).complete
    assert path.read_bytes() == original
    assert temp.read_bytes() == b"another writer"


@pytest.mark.parametrize("action", ["delete_account", "forget_login"])
def test_missing_service_decision_precedes_any_v1_or_memory_change(
        unfinished, ring, action, monkeypatch):
    from keyring.errors import NoKeyringError

    cm, path = unfinished
    aid = cm.get_accounts_metadata()[0].id
    before = path.read_bytes()
    cm.hold_password_for_session(aid, "temporary")

    def offline(*args):
        raise NoKeyringError("offline")

    with monkeypatch.context() as patch:
        patch.setattr(ring, "get_password", offline)
        patch.setattr(ring, "delete_password", offline)
        assert getattr(cm, action)(0).needs_confirmation
        assert path.read_bytes() == before and cm.has_session_password(aid)
        assert getattr(cm, action)(0, allow_missing_keyring=True).complete
        assert not cm.has_session_password(aid)
        assert cm._read_v1(path)[2][0] is None
    assert (aid in {a.id for a in _restart().get_accounts_metadata()}) == (action == "forget_login")
