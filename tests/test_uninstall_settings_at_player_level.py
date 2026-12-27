"""An elevated uninstall window deletes no user data itself (S12.1).

The uninstall window of an all-users install runs as administrator, and its
"remove my settings" step removed the folder TTMT_CONFIG_DIR or
XDG_CONFIG_HOME named. Those come from the player's environment, which any
program of theirs can set: it could have any folder deleted as
administrator. Now an elevated window starts this program again at the
player's level (utils/game_start, the desktop shell's token), which works
the folder out there and removes it; if that door refuses, the folder is
left. The elevated window can display the helper's profile fields, but
never acts on them or inherits an override from its own environment.
"""
from __future__ import annotations

import os
from types import SimpleNamespace

import pytest

from utils.rollcall import engine_inno as E

from tests.test_rollcall_engine_inno import FakeMachine, RECORD, last, make, tick  # noqa: F401


class Helper:
    """What start_as_player returns: a process that ends with ``code``."""

    def __init__(self, code=None):
        self.code = code
        self.pid = 3131
        self.killed = False
        self.profile_fields = {"USERPROFILE": "player"}

    def poll(self):
        return self.code

    def kill(self):
        self.killed = True


class ElevatedMachine(FakeMachine):
    def __init__(self, tmp_path, *, start=None, **kwargs):
        super().__init__(tmp_path, record=RECORD, **kwargs)
        self.helpers = []
        self.helper_start = start or (lambda argv, cwd: Helper(0))
        self.tree_removed = []

    def elevated(self):
        return True

    def profile_dir(self):
        return str(self.tmp / "profile")

    def helper_argv(self):
        return ["C:\\Windows\\Temp\\copy\\rollcall.exe"]

    def start_as_player(self, argv, cwd=""):
        self.helpers.append((list(argv), cwd))
        return self.helper_start(argv, cwd)

    def remove_tree(self, path):
        self.tree_removed.append(path)
        return super().remove_tree(path)


@pytest.fixture
def chosen(tmp_path, monkeypatch):
    """A folder the player's environment names (TTMT_CONFIG_DIR): an
    elevated window must not touch it."""
    folder = tmp_path / "chosen"
    folder.mkdir()
    (folder / "important.txt").write_text("not settings")
    return folder


def _uninstall(make, qapp, machine, chosen, monkeypatch):
    engine, machine, events = make(mode="uninstall", machine=machine,
                                   uninstaller=RECORD.uninstaller, app_dir=RECORD.directory,
                                   self_dir="C:\\Windows\\Temp\\copy")
    monkeypatch.setenv("TTMT_CONFIG_DIR", str(chosen))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(chosen))
    engine.uninstall(True)
    tick(engine, qapp)
    proc = machine.started[-1]
    proc.say("hello 1 v 1 uninstall", "removing", "removed", "end")
    proc.code = 0
    tick(engine, qapp, 6)
    return engine, events


def test_the_window_hands_the_removal_to_the_players_level(make, qapp, tmp_path, chosen,
                                                           monkeypatch):
    machine = ElevatedMachine(tmp_path)
    engine, events = _uninstall(make, qapp, machine, chosen, monkeypatch)
    assert last(events, "finished") and not engine.user_data_left()
    assert machine.helpers == [(["C:\\Windows\\Temp\\copy\\rollcall.exe", "--mode",
                                 "remove-settings", "--config-dir-name", "toontown_multitool"],
                                "C:\\Windows\\Temp\\copy")]
    # No path is passed down, and the window removed no user data itself.
    assert not any(str(chosen) in a for a in machine.helpers[0][0])
    assert not [p for p in machine.tree_removed if "chosen" in p or ".config" in p]
    assert (chosen / "important.txt").exists()


@pytest.mark.parametrize("code", [E.REMOVED_OK, E.REMOVED_NOTHING_THERE])
def test_removed_or_nothing_there_ends_on_removed_too(make, qapp, tmp_path, chosen,
                                                       monkeypatch, code):
    machine = ElevatedMachine(tmp_path, start=lambda argv, cwd: Helper(code))
    engine, events = _uninstall(make, qapp, machine, chosen, monkeypatch)
    assert last(events, "finished") and not engine.user_data_left()
    assert engine.user_data_absent() == (code == E.REMOVED_NOTHING_THERE)
    with open(engine._log_file(), encoding="utf-8") as log:
        output = log.read()
    assert ("no user data found" in output) == (code == E.REMOVED_NOTHING_THERE)
    assert ("user data removed at" in output) == (code == E.REMOVED_OK)


@pytest.mark.parametrize("folder", ["", "my-settings"])
def test_no_settings_found_is_not_reported_as_deletion(qapp, folder):
    from tests.test_rollcall_windows import _button, _uninstaller
    window, engine = _uninstaller(qapp)
    engine.config_dir_display = lambda: folder
    engine.user_data_absent = lambda: True
    window.set_wipe(True)
    _button(window, "Uninstall").click()
    engine.finished.emit()
    texts = window.stage.copy.texts()
    assert ("No settings were found in my-settings." if folder else
            "There were no settings to remove.") in texts
    assert not any("settings were removed" in text for text in texts)


def test_some_left_is_the_clean_up_failure(make, qapp, tmp_path, chosen, monkeypatch):
    machine = ElevatedMachine(tmp_path, start=lambda argv, cwd: Helper(E.REMOVED_SOME_LEFT))
    engine, events = _uninstall(make, qapp, machine, chosen, monkeypatch)
    failure = last(events, "failed")[1]
    assert failure.headline == "Couldn\u2019t clean up."
    assert failure.detail == os.path.join("player", ".config", "toontown_multitool")


@pytest.mark.parametrize("start, why", [
    (lambda argv, cwd: (_ for _ in ()).throw(RuntimeError("the desktop belongs to another user")),
     "the player's level could not be reached (the desktop belongs to another user)"),
    (lambda argv, cwd: Helper(E.REMOVED_REFUSED),
     "the player's level is administrator here (UAC off?)"),
    (lambda argv, cwd: Helper(-1073741819), "the removal ended with -1073741819"),
], ids=["door-refused", "uac-off", "crashed"])
def test_a_removal_that_cannot_happen_at_the_players_level_leaves_the_folder(
        make, qapp, tmp_path, chosen, monkeypatch, start, why):
    machine = ElevatedMachine(tmp_path, start=start)
    engine, events = _uninstall(make, qapp, machine, chosen, monkeypatch)
    assert last(events, "finished") and engine.user_data_left()
    assert (chosen / "important.txt").exists()
    log = open(engine._log_file(), encoding="utf-8").read()
    assert f"user data not removed: {why}" in log
    assert not engine.config_dir_display()
    assert "it stays in" not in log


def test_a_removal_that_does_not_end_is_stopped_and_the_folder_left(
        make, qapp, tmp_path, chosen, monkeypatch):
    helper = Helper(None)
    machine = ElevatedMachine(tmp_path, start=lambda argv, cwd: helper)
    clock = SimpleNamespace(t=1000.0)
    monkeypatch.setattr(E.time, "monotonic", lambda: clock.t)
    engine, events = _uninstall(make, qapp, machine, chosen, monkeypatch)
    assert not last(events, "finished")
    clock.t += E.SETTINGS_HELPER_WAIT_S + 1
    tick(engine, qapp)
    assert helper.killed and last(events, "finished") and engine.user_data_left()


def test_an_elevated_window_reads_neither_variable(make, qapp, tmp_path, chosen, monkeypatch):
    monkeypatch.setenv("TTMT_CONFIG_DIR", str(chosen))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(chosen))
    engine, machine, _ = make(mode="uninstall", machine=ElevatedMachine(tmp_path))
    monkeypatch.setenv("TTMT_CONFIG_DIR", str(chosen))
    assert not engine.config_dir_display()  # No helper has confirmed a location.
    assert engine._config_dir() == os.path.join(str(tmp_path / "profile"), ".config",
                                                "toontown_multitool")


@pytest.mark.parametrize("present", [True, False])
def test_a_window_at_the_players_level_removes_the_folder_itself(make, qapp, tmp_path,
                                                                 present):
    config = tmp_path / "config"
    if present:
        config.mkdir()
    engine, machine, events = make(mode="uninstall", record=RECORD,
                                   uninstaller=RECORD.uninstaller, app_dir=RECORD.directory)
    machine.start_as_player = lambda *a, **k: pytest.fail("no helper at the player's level")
    engine.uninstall(True)
    tick(engine, qapp)
    proc = machine.started[-1]
    proc.say("hello 1 v 1 uninstall", "removing", "removed", "end")
    proc.code = 0
    tick(engine, qapp, 6)
    assert last(events, "finished") and not config.exists()
    assert engine.user_data_absent() is (not present)


# ── the helper ────────────────────────────────────────────────────────────

class PlayerMachine(E.Machine):
    def __init__(self, elevated=False, remove_ok=True):
        self._elevated = elevated
        self._remove_ok = remove_ok

    def elevated(self):
        return self._elevated

    def remove_tree(self, path):
        if not self._remove_ok:
            return False
        return super().remove_tree(path)


def test_the_helper_removes_the_folder_its_own_environment_names(tmp_path, monkeypatch):
    folder = tmp_path / "mine"
    folder.mkdir()
    (folder / "settings.json").write_text("{}")
    monkeypatch.setenv("TTMT_CONFIG_DIR", str(folder))
    assert E.remove_settings_main(["--config-dir-name", "x"],
                                  machine=PlayerMachine()) == E.REMOVED_OK
    assert not folder.exists()


def test_the_helper_reports_nothing_there_and_some_left(tmp_path, monkeypatch):
    monkeypatch.setenv("TTMT_CONFIG_DIR", str(tmp_path / "missing"))
    assert E.remove_settings_main([], machine=PlayerMachine()) == E.REMOVED_NOTHING_THERE
    folder = tmp_path / "stuck"
    folder.mkdir()
    monkeypatch.setenv("TTMT_CONFIG_DIR", str(folder))
    assert E.remove_settings_main([], machine=PlayerMachine(remove_ok=False)) \
        == E.REMOVED_SOME_LEFT


def test_the_helper_never_removes_as_administrator(tmp_path, monkeypatch, capsys):
    folder = tmp_path / "mine"
    folder.mkdir()
    monkeypatch.setenv("TTMT_CONFIG_DIR", str(folder))
    assert E.remove_settings_main([], machine=PlayerMachine(elevated=True)) \
        == E.REMOVED_REFUSED
    assert folder.exists()
    assert "runs as administrator: nothing removed" in capsys.readouterr().out


def test_the_program_runs_the_helper_with_no_window(monkeypatch):
    from utils.rollcall import app
    seen = []
    monkeypatch.setattr(E, "remove_settings_main", lambda argv: seen.append(argv) or 4)
    assert app.main(["--mode", "remove-settings", "--config-dir-name", "x"]) == 4
    assert seen == [["--config-dir-name", "x"]]


# ── the done screen ───────────────────────────────────────────────────────

def test_the_done_screen_says_where_the_settings_are_when_they_were_left(qapp):
    from tests.test_rollcall_windows import _button, _uninstaller
    window, engine = _uninstaller(qapp)
    engine.user_data_left = lambda: True
    window.set_wipe(True)
    _button(window, "Uninstall").click()
    engine.finished.emit()
    texts = window.stage.copy.texts()
    assert any("Your accounts and settings were not removed. They are in "
               "%USERPROFILE%\\.config\\toontown_multitool; you can delete that folder "
               "yourself." in t for t in texts), texts
    assert "Accounts, keysets and settings were removed too." not in texts


@pytest.mark.parametrize("code", [E.REMOVED_OK, E.REMOVED_NOTHING_THERE, E.REMOVED_SOME_LEFT])
@pytest.mark.parametrize("key", ["TTMT_CONFIG_DIR", "XDG_CONFIG_HOME"])
def test_only_the_helpers_profile_supplies_the_display_name(
        make, qapp, tmp_path, chosen, monkeypatch, code, key):
    helper = Helper(code)
    marker = "other-folder<img src='x'>\n\u202e"
    helper.profile_fields = {key: marker, "USERPROFILE": "player"}
    machine = ElevatedMachine(tmp_path, start=lambda argv, cwd: helper)
    engine, events = _uninstall(make, qapp, machine, chosen, monkeypatch)
    expected = marker[:-2]
    if key == "XDG_CONFIG_HOME":
        expected = os.path.join(expected, "toontown_multitool")
    assert engine.config_dir_display() == expected
    if code == E.REMOVED_SOME_LEFT:
        assert last(events, "failed")[1].detail == expected
    assert not any("other-folder" in path for path in machine.tree_removed)
    assert "other-folder" not in open(engine._log_file(), encoding="utf-8").read()


def test_display_text_is_bounded_and_layout_is_literal(qapp):
    from utils.widget_text import plain_line
    from tests.test_rollcall_windows import _button, _uninstaller
    marker = "<img src='x'>" + "a" * 900
    window, engine = _uninstaller(qapp)
    engine.config_dir_display = lambda: plain_line(marker)
    window.set_wipe(True)
    _button(window, "Uninstall").click()
    engine.finished.emit()
    line, = [t for t in window.stage.copy.texts() if "<img" in t]
    assert "<img src='x'>" in line and len(line) < 300


@pytest.mark.parametrize("wipe", [True, False])
def test_no_folder_claim_if_no_helper_ran(qapp, wipe):
    from tests.test_rollcall_windows import _button, _uninstaller
    window, engine = _uninstaller(qapp)
    engine.config_dir_display = lambda: ""
    engine.user_data_left = lambda: wipe
    window.set_wipe(wipe)
    _button(window, "Uninstall").click()
    engine.finished.emit()
    action = "not removed" if wipe else "kept"
    assert f"Your accounts and settings were {action}." in window.stage.copy.texts()


def test_elevated_uninstaller_start_error_reaches_the_protected_log(
        make, qapp, tmp_path, monkeypatch):
    machine = ElevatedMachine(tmp_path)
    reason = "[WinError 5] Access is denied"

    def denied(exe, args, cwd=""):
        raise OSError(reason)

    monkeypatch.setattr(machine, "start", denied)
    engine, _, events = make(mode="uninstall", machine=machine,
                             uninstaller=RECORD.uninstaller, app_dir=RECORD.directory)
    engine.uninstall(True)
    tick(engine, qapp)
    assert last(events, "failed")[1].detail == reason
    with open(engine._log_file(), encoding="utf-8") as log:
        assert reason in log.read()
