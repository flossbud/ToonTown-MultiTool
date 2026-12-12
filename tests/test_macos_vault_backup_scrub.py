"""macOS vault: vault.enc.bak never keeps a secret the vault no longer holds.

Before each write the vault keeps the last good file as vault.enc.bak, to roll
a failed write back. Once a write has read back clean, the backup is rewritten
to the same state, so a deleted or replaced password or launcher token does
not live on in it (it opens with vault.key, which sits beside it).
"""
from __future__ import annotations

import os

from utils.macos_credential_vault import MacOSCredentialVault, VaultState


def _backup(tmp_path) -> dict:
    vault = MacOSCredentialVault(str(tmp_path))
    key = vault._read_master_key()
    data = vault._try_decrypt_file(os.path.join(str(tmp_path), "vault.enc.bak"), key)
    assert data is not None, "the backup must still open (it is the roll-back copy)"
    return data


def test_deleted_passwords_are_not_left_in_the_backup(tmp_path):
    v = MacOSCredentialVault(str(tmp_path))
    v.load()
    v.set_password("acct-1", "SENTINEL-one")
    v.set_password("acct-2", "SENTINEL-two")
    v.delete_password("acct-1")
    v.delete_password("acct-2")      # what clear_passwords does, account by account

    assert _backup(tmp_path)["passwords"] == {}


def test_a_cleared_token_is_not_left_in_the_backup(tmp_path):
    v = MacOSCredentialVault(str(tmp_path))
    v.load()
    v.set_token("acct-1", "SENTINEL-token")
    v.clear_token("acct-1")

    assert _backup(tmp_path)["cc_tokens"] == {}


def test_a_replaced_password_is_not_left_in_the_backup(tmp_path):
    v = MacOSCredentialVault(str(tmp_path))
    v.load()
    v.set_password("acct-1", "SENTINEL-old")
    v.set_password("acct-1", "new-password")

    assert _backup(tmp_path)["passwords"] == {"acct-1": "new-password"}


def test_a_damaged_vault_file_is_still_recovered_from_the_backup(tmp_path):
    v = MacOSCredentialVault(str(tmp_path))
    v.load()
    v.set_password("acct-1", "kept")
    with open(os.path.join(str(tmp_path), "vault.enc"), "wb") as fh:
        fh.write(b"damaged")

    again = MacOSCredentialVault(str(tmp_path))
    assert again.load() == VaultState.LOADED
    assert again.get_password("acct-1") == "kept"
