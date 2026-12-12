"""Clear stored credentials: every saved login goes, the accounts stay.

Settings' "Clear stored credentials" calls CredentialsManager.clear_passwords:
each password (and each Corporate Clash launcher token) leaves the keyring,
and the accounts keep their place, label, username and game. Each then has
no password and is asked for one at its next launch.
"""

import json
import os

import keyring

from tests.test_credentials_manager_cc_tokens import cm  # noqa: F401  (fixture)
from utils.credentials_manager import (LOGIN_NONE, LOGIN_SAVED, CredentialsManager,
                                       keyring_service)


def _store() -> dict:
    return keyring.get_keyring()._store


def _seed(cm):
    cm.add_account(label="Main", username="flossbud27", password="pw-a", game="ttr")
    cm.add_account(label="", username="hirofloss", password="pw-b", game="ttr")
    cm.add_account(label="Clash", username="cc1@e.com", password="pw-c", game="cc")
    cm.add_account(label="", username="cc2@e.com", password="pw-d", game="cc")
    ids = [a.id for a in cm.get_accounts_metadata()]
    cm.set_launcher_token(ids[2], "tok-cc1")
    return ids


def test_the_accounts_stay_in_their_order_with_no_password(cm):
    ids = _seed(cm)
    ttr_order = [ids[1], ids[0]]
    assert cm.reorder_game("ttr", ttr_order)
    before = [(a.id, a.label, a.username, a.game) for a in cm.get_accounts_metadata()]
    assert all(cm.login_status(i) == LOGIN_SAVED for i in ids)

    cm.clear_passwords()

    after = [(a.id, a.label, a.username, a.game) for a in cm.get_accounts_metadata()]
    assert after == before
    assert [a.id for a in cm.get_accounts_metadata("ttr")] == ttr_order
    assert [cm.login_status(i) for i in ids] == [LOGIN_NONE] * 4
    assert all(a.password == "" for a in cm.get_accounts())


def test_nothing_is_left_in_the_keyring_for_them(cm):
    ids = _seed(cm)
    held = ids[1]
    cm.hold_password_for_session(held, "typed-once")
    assert any(user in ids for (_service, user) in _store())

    cm.clear_passwords()

    assert not [key for key in _store() if key[1] in ids], _store()
    assert not cm.has_session_password(held)
    assert cm.get_launcher_token(ids[2]) == ""


def test_the_launcher_tokens_come_back_to_be_revoked(cm):
    ids = _seed(cm)
    report = cm.clear_passwords()
    assert report.tokens == {ids[2]: "tok-cc1"} and report.complete
    again = cm.clear_passwords()
    assert again.tokens == {} and again.complete        # nothing left the second time


def test_a_rejected_sign_in_goes_with_its_login(cm):
    ids = _seed(cm)
    cm.set_login_failed(ids[0], True, "Incorrect password.")
    cm.clear_passwords()
    assert not cm.is_login_failed(ids[0])
    assert cm.login_failed_reason(ids[0]) is None
    assert cm.login_status(ids[0]) == LOGIN_NONE


def test_a_password_typed_after_the_clear_is_saved_again(cm):
    ids = _seed(cm)
    cm.clear_passwords()
    cm.update_account(0, password="new-pw")
    assert cm.login_status(ids[0]) == LOGIN_SAVED
    assert _store()[(keyring_service(), ids[0])] == "new-pw"


def test_the_kept_accounts_survive_a_restart(cm):
    ids = _seed(cm)
    cm.clear_passwords()
    with open(cm._path) as fh:
        saved = json.load(fh)
    saved = saved["accounts"] if isinstance(saved, dict) else saved
    assert [a["id"] for a in saved] == ids
    again = CredentialsManager()
    again._probe_complete = True
    assert [a.id for a in again.get_accounts_metadata()] == ids
    assert [again.login_status(i) for i in ids] == [LOGIN_NONE] * 4


def test_with_no_accounts_it_does_nothing(cm):
    report = cm.clear_passwords()
    assert report.tokens == {} and report.complete
    assert cm.get_accounts_metadata() == []
    assert os.path.exists(cm._path)
