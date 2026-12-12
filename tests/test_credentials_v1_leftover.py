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
