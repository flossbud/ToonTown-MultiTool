"""Unreadable settings must leave both the app and the original file available."""

import json
import os
import stat
from types import SimpleNamespace

import pytest

from utils.credentials_manager import CredentialsManager
from utils.profile_manager import DEFAULT_NAMES, ProfileManager
from utils.toon_customizations_manager import ToonCustomizationsManager


@pytest.mark.parametrize("name, contents", [
    ("accounts.json", b"null"),
    ("accounts.json", b"{}"),
    ("accounts.json", b"\x80"),
    ("profiles.json", b"[1, 2, 3]"),
    ("toon_customizations.json", b"\x80"),
    ("cc_race_overrides.json", b"\x80"),
])
def test_unreadable_data_starts_with_defaults_and_keeps_original(
        tmp_path, monkeypatch, name, contents):
    monkeypatch.setenv("TTMT_CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr(CredentialsManager, "_init_macos_vault", lambda self: None)
    original = tmp_path / name
    original.write_bytes(contents)

    if name == "accounts.json":
        assert CredentialsManager()._accounts == []
    elif name == "profiles.json":
        assert ProfileManager().get_all_names() == DEFAULT_NAMES
    else:
        assert ToonCustomizationsManager().all() == {}
    assert original.read_bytes() == contents


@pytest.fixture
def stores(monkeypatch, tmp_path):
    monkeypatch.setenv("TTMT_CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr(CredentialsManager, "_init_macos_vault", lambda self: None)
    return tmp_path


def test_partial_accounts_renew_the_list_without_losing_good_ids(stores):
    good = [{"id": str(i), "game": "ttr", "label": f"Saved {i}", "username": "u"}
            for i in range(3)]
    path = stores / "accounts.json"
    original = json.dumps([good[0], None, *good[1:], "bad"]).encode()
    path.write_bytes(original)
    manager = CredentialsManager()
    assert manager._accounts == good
    assert manager.recovery.skipped == 2
    assert not (stores / "accounts.json.damaged").exists()
    manager.add_account("New", "name", "", "ttr")
    assert json.loads(path.read_bytes())[:3] == good
    assert (stores / "accounts.json.damaged").read_bytes() == original


def test_profile_positions_survive_bad_entries(stores):
    path = stores / "profiles.json"
    data = b'[{"name":"A"},null,{"name":"C"}]'
    path.write_bytes(data)
    manager = ProfileManager()
    assert manager.get_all_names()[:3] == ["A", DEFAULT_NAMES[1], "C"]
    assert manager.recovery.skipped == 1
    manager.rename_profile(1, "B")
    assert ProfileManager().get_all_names()[:3] == ["A", "B", "C"]
    assert (stores / "profiles.json.damaged").read_bytes() == data


def test_good_toon_entries_survive(stores):
    path = stores / "toon_customizations.json"
    data = b'{"cc::A":{"accent":"red"}, "cc::B":42, "invalid":{}}'
    path.write_bytes(data)
    manager = ToonCustomizationsManager()
    assert manager.recovery.skipped == 2
    manager.set("ttr", "C", {"accent": "blue"})
    assert ToonCustomizationsManager().get("cc", "A") == {"accent": "red"}
    assert (stores / "toon_customizations.json.damaged").read_bytes() == data


@pytest.mark.parametrize("filename,make", [
    ("accounts.json", CredentialsManager),
    ("profiles.json", ProfileManager),
    ("toon_customizations.json", ToonCustomizationsManager),
])
def test_unreadable_file_is_saved_privately_once_before_replacement(stores, filename, make):
    path = stores / filename
    original = b"\xffnot-json"
    path.write_bytes(original)
    old = stores / (filename + ".damaged")
    old.write_bytes(b"older")
    manager = make()
    assert path.read_bytes() == original
    assert not (stores / (old.name + ".1")).exists()
    manager._save()
    manager._save()
    assert old.read_bytes() == b"older"
    backup = stores / (old.name + ".1")
    assert backup.read_bytes() == original
    if os.name != "nt":
        assert stat.S_IMODE(backup.stat().st_mode) == 0o600
    assert not (stores / (old.name + ".2")).exists()
    assert json.loads(path.read_bytes()) is not None


def test_refuse_to_replace_original_when_backup_cannot_be_written(stores, monkeypatch):
    path = stores / "accounts.json"
    path.write_bytes(b"not json")
    manager = CredentialsManager()
    with monkeypatch.context() as patch:
        def refuse(*a, **kw):
            raise PermissionError
        patch.setattr(os, "open", refuse)
        manager._save()
        assert path.read_bytes() == b"not json"
    manager._save()
    assert (stores / "accounts.json.damaged").read_bytes() == b"not json"
    assert json.loads(path.read_bytes()) == []


@pytest.mark.parametrize("classic", [True, False])
def test_both_windows_tell_the_player_once_without_disclosing_data(stores, monkeypatch, classic):
    from PySide6.QtWidgets import QMessageBox
    from utils.keymap_manager import KeymapManager
    from utils.settings_manager import SettingsManager
    from utils.widgets.launchpad import popups
    (stores / "accounts.json").write_bytes(b'[{"label":"private"},null]')
    (stores / "profiles.json").write_bytes(b"null")
    window = SimpleNamespace(launch_tab=SimpleNamespace(cred_manager=CredentialsManager()),
                             keymap_manager=KeymapManager(), settings_manager=SettingsManager(),
                             profile_manager=ProfileManager())
    owner = SimpleNamespace(customizations=ToonCustomizationsManager())
    setattr(window, "multitoon_tab" if classic else "session", owner)
    shown = []
    monkeypatch.setattr(popups, "can_ask", lambda parent: not classic)
    monkeypatch.setattr(QMessageBox, "warning", lambda parent, title, text: shown.append(text))
    monkeypatch.setattr(popups, "notice", lambda parent, title, body: shown.append(body))
    from main import _report_damaged_settings
    _report_damaged_settings(window)
    _report_damaged_settings(window)
    assert len(shown) == 1
    words = str(shown[0])
    if classic:
        from PySide6.QtGui import QTextDocument
        message = QTextDocument()
        message.setHtml(words)
        words = message.toPlainText()
    assert "Some of your saved accounts couldn't be read (1 entry in accounts.json)." in words
    assert "Your saved profiles couldn't be read (profiles.json)." in words
    assert ".damaged" in words and "private" not in words


def test_incomplete_backup_does_not_replace_profiles_or_occupy_the_backup_name(
        stores, monkeypatch):
    path = stores / "profiles.json"
    path.write_bytes(b"null")
    manager = ProfileManager()
    with monkeypatch.context() as patch:
        def disk_full(_fd):
            raise OSError("disk full")
        patch.setattr(os, "fsync", disk_full)
        manager.rename_profile(0, "A")
        assert path.read_bytes() == b"null"
        assert not (stores / "profiles.json.damaged").exists()
    manager.rename_profile(0, "B")
    assert (stores / "profiles.json.damaged").read_bytes() == b"null"
    assert ProfileManager().get_name(0) == "B"


def test_clean_files_and_first_run_need_no_notice_or_copy(stores):
    for make in (CredentialsManager, ProfileManager, ToonCustomizationsManager):
        make()._save()
        manager = make()
        assert manager.recovery.take_notice() is None
        manager._save()
    assert not list(stores.glob("*.damaged*"))


@pytest.mark.parametrize("after_stat", [False, True])
def test_missing_original_needs_no_copy_and_later_saves_still_work(stores, monkeypatch, after_stat):
    path = stores / "accounts.json"
    path.write_bytes(b"[")
    manager = CredentialsManager()
    if after_stat:
        original = os.lstat

        def disappear(name, *args, **kwargs):
            info = original(name, *args, **kwargs)
            if os.fspath(name) == str(path):
                path.unlink()
            return info

        monkeypatch.setattr(os, "lstat", disappear)
    else:
        path.unlink()
    assert manager.add_account("A", "a", "")
    assert manager.add_account("B", "b", "")
    assert [a["username"] for a in json.loads(path.read_bytes())] == ["a", "b"]
    assert not list(stores.glob("*.damaged*"))


@pytest.mark.parametrize("bad_id", [5, 0, True, ["broken"], {"bad": "id"}, None])
def test_non_text_account_ids_are_counted_and_never_reach_the_store(stores, monkeypatch, bad_id):
    good = {"id": "kept", "username": "name"}
    path = stores / "accounts.json"
    original = json.dumps([{"id": bad_id}, good]).encode()
    path.write_bytes(original)
    manager = CredentialsManager()
    seen = []
    monkeypatch.setattr(manager, "_get_password", lambda key: seen.append(key) or "")
    assert [account.id for account in manager.get_accounts()] == ["kept"]
    assert seen == ["kept"]
    assert manager.recovery.skipped == 1
    manager._save()
    assert json.loads(path.read_bytes()) == [good]
    assert (stores / "accounts.json.damaged").read_bytes() == original


@pytest.mark.parametrize("filename,category", [
    ("accounts.json", "accounts"),
    ("profiles.json", "profiles"),
    ("toon_customizations.json", "toon looks"),
    ("keymaps.json", "key sets"),
    ("settings.json", "settings"),
])
def test_notice_names_the_players_data_before_the_file(stores, filename, category):
    from utils.settings_recovery import SettingsRecovery
    for count, detail in [(0, filename), (1, f"1 entry in {filename}"), (2, f"2 entries in {filename}")]:
        recovery = SettingsRecovery(str(stores / filename))
        recovery.mark_damaged()
        recovery.skipped_entries(count)
        subject = "Some of your" if count else "Your"
        assert recovery.take_notice() == f"{subject} saved {category} couldn't be read ({detail})."
        assert recovery.take_notice() is None
