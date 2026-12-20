"""Deleting an account removes its saved identity from recovery copies too."""

import json
import os
import stat

import pytest

from utils.credentials_manager import CredentialsManager, NO_SAVED_PASSWORD_KEY


FIRST = {"id": "a", "username": "one", "game": "ttr"}
SECOND = {"id": "b", "username": "two", "game": "ttr"}


@pytest.fixture
def accounts(tmp_path, monkeypatch):
    monkeypatch.setenv("TTMT_CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr(CredentialsManager, "_init_macos_vault", lambda self: None)
    monkeypatch.setattr(CredentialsManager, "_remove_password", lambda *args: None)
    path = tmp_path / "accounts.json"
    path.write_text(json.dumps([FIRST, SECOND]))
    return path


def test_delete_cleans_all_copies_including_one_created_on_first_save(accounts):
    accounts.write_text(json.dumps([FIRST, None, SECOND]))
    old = accounts.with_suffix(".json.damaged")
    old.write_text(json.dumps([dict(FIRST, username="previous"), FIRST, "one",
                               {"username": "one"}, {"id": 7, "username": "one"}, SECOND]))
    other = accounts.with_name("profiles.json.damaged")
    other.write_bytes(b"leave me")
    report = CredentialsManager().delete_account(0)
    assert report.complete
    for path in (accounts, old, accounts.with_suffix(".json.damaged.1")):
        assert json.loads(path.read_bytes()) == [SECOND]
        if os.name != "nt":
            assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert report.copies.updated == 2
    assert other.read_bytes() == b"leave me"


@pytest.mark.parametrize("raw", [b'[{"username":"one"', b'{"username":"one"}', b"\xff",
                                  b'["one", null, {}]', b'[{"id":"a"}]', b"[]"])
def test_no_usable_entries_left_means_no_copy(accounts, raw):
    copy = accounts.with_suffix(".json.damaged.3")
    copy.write_bytes(raw)
    report = CredentialsManager().delete_account(0)
    assert not copy.exists()
    assert report.complete and report.copies.deleted == 1


def test_clear_logins_and_failed_login_removal_leave_the_copies_alone(accounts, monkeypatch):
    copy = accounts.with_suffix(".json.damaged")
    copy.write_bytes(b"one")
    manager = CredentialsManager()
    assert manager.clear_passwords().complete
    monkeypatch.setattr(manager, "_remove_password", lambda *args: "busy")
    assert not manager.delete_account(0).complete
    assert copy.read_bytes() == b"one"


@pytest.mark.parametrize("blocked", ["replace", "unlink"])
def test_failed_copy_cleanup_reports_the_problem_and_allows_retry(accounts, monkeypatch, blocked):
    from utils.widgets.launchpad.popups import removal_lines
    copy = accounts.with_suffix(".json.damaged")
    other = accounts.with_suffix(".json.damaged.1")
    other.write_bytes(b"broken too")
    raw = accounts.read_bytes() if blocked == "replace" else b"broken"
    copy.write_bytes(raw)
    manager = CredentialsManager()
    original = getattr(os, blocked)

    def refuse(*args, **kwargs):
        if os.fspath(args[-1]) == str(copy):
            raise PermissionError
        return original(*args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(os, blocked, refuse)
        report = manager.delete_account(0)
    assert not report.complete and report.copies.failed == 1 and report.copies.deleted == 1
    assert manager.count() == 2
    assert json.loads(accounts.read_bytes()) == [{**FIRST, NO_SAVED_PASSWORD_KEY: True}, SECOND]
    assert copy.read_bytes() == raw and not other.exists()
    assert not list(accounts.parent.glob("*.tmp"))
    assert report.copies.blocked_files == [copy.name]
    message = " ".join(removal_lines([("Test", report.not_removed["a"])], [],
                                     again="delete it again", vault=False,
                                     blocked_files=report.copies.blocked_files))
    assert message.startswith("Test is still in your list: a copy of the account list could not be cleaned up.")
    assert "still saved" not in message and "This account has no saved login" in message
    assert copy.name in message and str(accounts.parent) not in message
    assert "recovery" in message and "delete it again" in message and "keyring" not in message
    assert manager.delete_account(0).complete
    assert not copy.exists() or json.loads(copy.read_bytes()) == [SECOND]


def test_a_link_cannot_redirect_a_copy_rewrite(accounts):
    target = accounts.with_name("unrelated")
    target.write_bytes(accounts.read_bytes())
    try:
        accounts.with_suffix(".json.damaged").symlink_to(target)
    except OSError:
        pytest.skip("cannot create a symlink")
    report = CredentialsManager().delete_account(0)
    assert not report.complete and report.copies.failed == 1
    assert json.loads(target.read_bytes()) == [FIRST, SECOND]


def test_each_hard_link_blocking_deletion_is_named_without_a_path(accounts):
    names = ["accounts.json.damaged.1", "accounts.json.damaged.7"]
    for name in names:
        os.link(accounts, accounts.with_name(name))
    report = CredentialsManager().delete_account(0)
    assert not report.complete and report.copies.failed == 2
    assert sorted(report.copies.blocked_files) == names
    assert json.loads(accounts.read_bytes()) == [{**FIRST, NO_SAVED_PASSWORD_KEY: True}, SECOND]
    for name in names:
        assert json.loads(accounts.with_name(name).read_bytes()) == [FIRST, SECOND]


def test_a_failed_save_of_the_active_list_is_reported_and_retryable(accounts, monkeypatch):
    from utils.credentials_manager import NOT_REMOVED_FILE
    from utils.widgets.launchpad.popups import removal_lines
    manager = CredentialsManager()
    changes = []
    manager.on_change(lambda: changes.append(manager.count()))
    with monkeypatch.context() as patch:
        def refuse(*args):
            raise PermissionError
        patch.setattr(os, "replace", refuse)
        report = manager.delete_account(0)
    assert report.not_removed == {"a": NOT_REMOVED_FILE}
    assert changes == [2] and report.account_only_remains
    message = " ".join(removal_lines([("Test", report.not_removed["a"])], [],
                                     again="delete it again", vault=False))
    assert "accounts.json" in message and "still saved" not in message
    assert not list(accounts.parent.glob("*.tmp"))
    assert manager.count() == CredentialsManager().count() == 2
    assert manager.delete_account(0).complete
    assert json.loads(accounts.read_bytes()) == [SECOND]


@pytest.mark.parametrize("blocked", ["copy", "listing"])
def test_retained_account_skips_other_wallets_after_restart(accounts, monkeypatch, blocked):
    manager = CredentialsManager()
    if blocked == "copy":
        accounts.with_suffix(".json.damaged").mkdir()
    else:
        def refuse(path):
            raise PermissionError
        monkeypatch.setattr(os, "listdir", refuse)

    assert manager.delete_account(0).account_only_remains
    restarted = CredentialsManager()
    restarted._probe_complete = True
    monkeypatch.setattr(restarted, "_try_keyring_call", lambda *a, **kw: (True, None))
    monkeypatch.setattr(restarted, "_recover_password_from_compatible_backends",
                        lambda account_id: "old-password")
    assert restarted._get_password("a") == ""
    assert restarted._get_password("b") == "old-password"


def test_no_password_marker_cannot_overwrite_the_only_damaged_copy(accounts, monkeypatch):
    from utils.credentials_manager import NOT_REMOVED_FILE
    manager = CredentialsManager()
    accounts.write_bytes(b"damaged original")

    def refuse():
        raise PermissionError

    monkeypatch.setattr(manager.recovery, "before_save", refuse)
    assert manager.delete_account(0).not_removed == {"a": NOT_REMOVED_FILE}
    assert accounts.read_bytes() == b"damaged original"


@pytest.mark.parametrize("blocked", [True, False])
def test_failed_write_closes_temp_before_cleanup_and_preserves_error(tmp_path, monkeypatch, blocked):
    from utils.account_recovery import atomic_account_file

    unlink = os.unlink
    seen = []

    def remove(path):
        seen.append(out.closed)
        if blocked:
            raise PermissionError
        unlink(path)

    monkeypatch.setattr(os, "unlink", remove)
    with pytest.raises(ValueError, match="first error"):
        with atomic_account_file(tmp_path / "accounts.json") as out:
            raise ValueError("first error")
    assert seen == [True]
