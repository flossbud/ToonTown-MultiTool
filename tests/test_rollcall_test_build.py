"""Release packages have no test command line and elevated windows ignore ready paths."""
from pathlib import Path

import pytest

from utils.rollcall import app, protocol as P
from tests.test_elevated_writes_only_its_own_folders import ElevatedMachine, _elevated_engine

ROOT = Path(__file__).resolve().parents[1]
ISS = (ROOT / "packaging/windows/installer.iss").read_text(encoding="utf-8")
TEST = (ROOT / ".github/workflows/test-windows.yml").read_text(encoding="utf-8")
BUILD = (ROOT / ".github/workflows/build-windows.yml").read_text(encoding="utf-8")
STAMP = "[Setup] test arguments compiled in"


@pytest.mark.parametrize("word", [P.READY_UP, P.READY_NO_WINDOW])
def test_elevated_window_never_writes_the_callers_ready_file(qapp, tmp_path, word):
    ready = tmp_path / "ready"
    ready.write_bytes(b"unchanged")
    machine = ElevatedMachine(tmp_path)
    engine, _ = _elevated_engine(qapp, machine, "", ready_file=str(ready))
    engine._write_ready(word)
    qapp.processEvents()
    assert ready.read_bytes() == b"unchanged"


def test_elevated_error_path_does_not_open_an_unchecked_log(monkeypatch, tmp_path):
    import rollcall_main

    monkeypatch.setattr(rollcall_main, "_elevated", lambda: True)
    target = tmp_path / "ignored"
    rollcall_main._log("could not load", ["--log", str(target)])
    assert not target.exists()


def test_production_omits_the_test_argument_reader_and_stamp():
    # Examine both compile-time branches. An innocent /RCARGS=--auto cannot
    # even be read by the production installer, updater or uninstaller.
    import re
    code = ISS.split("[Code]", 1)[1]
    gated = r'#if RollcallTestArgs == "1"\n(.*?)#endif'
    default = re.sub(gated, "", code, flags=re.S)
    assert "RcParam('RCARGS')" not in default
    assert STAMP not in default
    assert "RcTestFail" not in default and "RCTESTFAIL" not in default
    assert code.count("RcParam('RCTESTFAIL')") == 1
    assert "Simulated failure (/RCTESTFAIL)" in code
    assert '#define RollcallTestArgs "0"' in ISS
    assert code.count("RcParam('RCARGS')") == 1
    assert code.count(STAMP) == 2
    assert "if (ReadyFile <> '') and (not IsAdmin)" in code
    assert "IntToStr(StrToIntDef(RcParam('RCPID'), 0))" in code


def test_test_pair_is_local_to_the_desktop_job():
    smoke, ui = TEST.split("  test-windows-rollcall:", 1)
    assert "RollcallTestArgs" not in BUILD + smoke
    assert "/DRollcallTestArgs=1" in ui
    assert STAMP in smoke and STAMP in ui
    assert "/RCARGS=--auto" in smoke and "windows-updater" in smoke
    assert smoke.count("/RCTESTFAIL=0") == 2
    assert "/RCPROGRESS=" in smoke
    assert "windows-zip" in ui and "windows-rollcall" in ui
    upload = ui.split("actions/upload-artifact@", 1)[1]
    assert "ROLLCALL_OUT" in upload and "*.exe" not in upload


def test_only_known_state_names_go_to_the_protected_log():
    lines = []
    app._log_auto_state(lines.append, "current")
    app._log_auto_state(lines.append, "anything from the player")
    app._log_auto_state(lines.append, "idle\nother")
    assert lines == ["state: current"]


def test_elevated_test_build_reconstructs_only_the_path_free_arguments():
    import re

    function = ISS.split("function RcTestArguments: String;", 1)[1].split("function RcRunWindow", 1)[0]
    elevated = function.split("if not IsAdmin then", 1)[1].split("else if", 1)[1]
    assert re.findall(r"Result := (.*?)(?:;|\n)", elevated) == [
        "' --auto'", "' --auto --test-fail-at 500'", "' --auto --test-cancel-at 300'"]
    assert "RcParam(" not in elevated
    assert ISS.count("Params := Params + RcTestArguments;") == 2


def test_elevated_fallback_ignores_a_preexisting_ready_signal(monkeypatch, tmp_path):
    import rollcall_main

    monkeypatch.setattr(rollcall_main, "_elevated", lambda: True)
    ready = tmp_path / "ready"
    ready.write_text("up\n", encoding="utf-8")
    assert not rollcall_main._window_was_up(["--ready-file", str(ready)])


def test_all_users_check_observes_the_real_and_decoy_folders():
    script = (ROOT / "scripts/rollcall_windows_check.ps1").read_text(encoding="utf-8")
    assert "-Phase all-users" in TEST
    case = script.split("function Test-AllUsers", 1)[1].split("$phaseMark =", 1)[0]
    for required in ("HKLM:", "CommonPrograms", "CommonDesktopDirectory", "/ALLUSERS",
                     "state: maint", "temp copy removed", "$env:PUBLIC = $decoy",
                     "$env:PROGRAMDATA = $decoy", "[IO.FileSystemWatcher]",
                     "unexpected player temp activity"):
        assert required in case


def test_all_users_check_keeps_evidence_if_a_marker_disappears():
    script = (ROOT / "scripts/rollcall_windows_check.ps1").read_text(encoding="utf-8")
    body = script.split("function Test-AllUsers", 1)[1].split("$phaseMark =", 1)[0]
    probe = body.index("rollcall_shell_check.py")
    assert body.index("$env:PROGRAMDATA = $decoy") < probe < body.index("Start-And-Wait $unins")
    assert "-ceq 'unchanged'" in script.split("function Test-Markers", 1)[1].split("function Save-WatcherEvents", 1)[0]
    cleanup = body.split("} finally {", 1)[1]
    assert cleanup.index("Save-WatcherEvents") < cleanup.index("Unregister-Event")
    assert cleanup.index("Test-Markers") < cleanup.index("Check $markersOk")
    assert "all-users-watchers" in script


def test_probe_reports_both_known_folders_without_paths(capsys, monkeypatch):
    from scripts import rollcall_shell_check as probe

    for actual, expected in [(("real-desktop", "fake-group"), ("original", "decoy")),
                             (("fake-desktop", "real-group"), ("decoy", "original")),
                             (("", "some-other-path"), ("unavailable", "other"))]:
        answers = iter(actual)
        monkeypatch.setattr(probe, "known_folder", lambda folder: next(answers))
        probe.report("real-desktop", "fake-desktop", "real-group", "fake-group")
        assert capsys.readouterr().out.splitlines() == [
            f"PublicDesktop={expected[0]}", f"CommonPrograms={expected[1]}"]


def test_elevated_repair_exercises_the_real_old_folder_sweep():
    script = (ROOT / "scripts/rollcall_windows_check.ps1").read_text(encoding="utf-8")
    check = script.split("function Test-OldFolders", 1)[1].split("function Test-AllUsers", 1)[0]
    for required in ("Window-Logs", "setup writes its progress in", "AddDays(-3)",
                     "Junction", "TTMT-ROLLCALL-RUN-", "start_at_normal_level.py",
                     "AreAccessRulesProtected", "removed an old folder", "old folder cleanup failed",
                     "/LOG=", "$code -eq 0", "$removed.Count -eq 2"):
        assert required in check
    assert "icacls.exe" in script and "S-1-5-32-544" in script
    assert P.ADMIN_ONLY_SDDL.removeprefix("O:BA") in script
    case = script.split("function Test-AllUsers", 1)[1]
    assert case.index("Repair used the machine record") < case.index("Test-OldFolders") < case.index("$env:PUBLIC = $decoy")


def test_all_users_requires_a_live_decoy_and_every_marker_before_uninstall():
    script = (ROOT / "scripts/rollcall_windows_check.ps1").read_text(encoding="utf-8")
    case = script.split("function Test-AllUsers", 1)[1].split("$phaseMark =", 1)[0]
    setup, cleanup = case.split("Start-And-Wait $unins", 1)
    assert setup.index("$env:PUBLIC = $decoy") < setup.index("$answers =")
    assert setup.index("if ($answers -cnotcontains 'PublicDesktop=decoy')") < setup.index(
        "Fail 'PublicDesktop did not follow the PUBLIC override")
    assert setup.index("rollcall_shell_check.py") < setup.index("Check (Test-Markers $markers)")
    assert "Test-Markers $markers" in cleanup
    step = TEST.split("Measure shell folder sources", 1)[1].split("- name:", 1)[0]
    assert "continue-on-error: true" in step
    assert "rollcall_shell_check.py --measure" in step


def test_measurement_changes_only_one_variable_in_a_fresh_child(monkeypatch, tmp_path):
    import os
    from scripts import rollcall_shell_check as probe

    cases = []
    for name in ("PUBLIC", "PROGRAMDATA", "ALLUSERSPROFILE"):
        monkeypatch.setenv(name, "original")
    monkeypatch.setattr(probe, "known_folder", lambda guid: "original")
    monkeypatch.setattr(probe.subprocess, "run",
                        lambda cmd, **kw: cases.append((cmd, kw["env"])))
    probe.measure_transient(tmp_path)
    assert len(cases) == 3
    for (cmd, env), expected in zip(cases, ["PUBLIC", "PROGRAMDATA", "ALLUSERSPROFILE"]):
        assert cmd[1:3] == ["-I", "-B"]
        assert {k: v for k, v in env.items() if v != os.environ.get(k)} == {
            expected: str(tmp_path)}


@pytest.mark.parametrize("outcome", ["wins", "loses", "error", "existing"])
def test_saved_public_measurement_is_scoped_and_never_prints_values(outcome, capsys):
    from scripts import rollcall_shell_check as probe

    class Registry:
        REG_SZ = 1
        value = "already saved" if outcome == "existing" else None

        def QueryValueEx(self, key, name):
            assert name == "PUBLIC"
            if self.value is None:
                raise FileNotFoundError
            return self.value, self.REG_SZ

        def SetValueEx(self, key, name, reserved, kind, value):
            assert name == "PUBLIC" and self.value is None
            self.value = value

        def DeleteValue(self, key, name):
            assert name == "PUBLIC"
            self.value = None

    registry = Registry()

    def snapshot():
        assert registry.value == "decoy-folder"
        if outcome == "error":
            raise OSError("a private path")
        return {"PUBLIC": "decoy-folder" if outcome == "wins" else "system-folder"}

    if outcome == "error":
        with pytest.raises(OSError):
            probe.measure_saved(registry, object(), "decoy-folder", snapshot)
    else:
        probe.measure_saved(registry, object(), "decoy-folder", snapshot)
    assert registry.value == ("already saved" if outcome == "existing" else None)
    text = capsys.readouterr().out
    if outcome in ("wins", "loses"):
        assert f"saved PUBLIC wins={outcome == 'wins'}" in text
    assert not any(value in text for value in ("decoy-folder", "system-folder", "already saved"))


@pytest.mark.parametrize("runner", [None, "self-hosted"])
def test_the_measurement_touches_nothing_on_a_players_computer(runner, monkeypatch, capsys):
    from scripts import rollcall_shell_check as probe

    monkeypatch.delenv("RUNNER_ENVIRONMENT", raising=False)
    if runner:
        monkeypatch.setenv("RUNNER_ENVIRONMENT", runner)
    monkeypatch.setitem(__import__("sys").modules, "winreg", None)      # importing it fails
    for name in ("measure_transient", "measure_saved", "runner_environment"):
        monkeypatch.setattr(probe, name, lambda *a: pytest.fail("measured"))
    probe.measure()
    assert "disposable hosted runner" in capsys.readouterr().out
