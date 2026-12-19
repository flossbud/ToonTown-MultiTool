"""An elevated process of ours writes only in an admin-only folder it made
itself (S12.3).

Setup and the uninstaller as administrator, the uninstall window they start
and its cleaner wrote where the player's programs chose: Setup's /LOG and
/RCPROGRESS in the window's run folder in %TEMP%, the window log in %TEMP%
(or /RCLOG), the ready file. Any program of the player's can point those
names elsewhere (a link, a junction, a planted folder) and have an
administrator write or delete there. Now:

- the window gives each Setup run an id (/RCRUN); Setup as administrator
  writes its progress only in {win}\\Temp\\ttmt-rollcall-run-<id>, a folder it
  makes itself, admin-only; the window reads that folder once it sees that
  its owner and protected access list match exactly;
- an all-users Setup gets no /LOG (Inno opens it elevated before any of our
  code runs);
- an elevated window's run folder and log are admin-only folders of its own
  under {win}\\Temp, never %TEMP%;
- the installer: RcTempDir refuses to run as administrator, the elevated
  window log is an admin-only folder of Setup's own, the window started by
  an elevated Setup gets no --log, no ready file is written or deleted, the
  all-users re-run takes no /LOG, RedirectionGuard is written out.
"""
from __future__ import annotations

import os
import re

import pytest

from utils.rollcall import engine_inno as E
from utils.rollcall import protocol as P
from utils.rollcall.engine import GLOWUP_UNPACKING, InstallOptions

from tests import test_rollcall_engine_inno as engine_tests
from tests.test_rollcall_engine_inno import FLAVOR, RECORD, FakeMachine, last, tick

make = engine_tests.make

ISS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "packaging", "windows",
                   "installer.iss")
HEX32 = re.compile(r"^[0-9a-f]{32}$")


def _setup_dir(machine, proc):
    return os.path.join(machine.windows_temp(), P.RUN_DIR_PREFIX + proc.arg("/RCRUN="))


def _say_elevated(machine, proc, *lines):
    """What Setup as administrator does: its lines in a folder it made."""
    folder = _setup_dir(machine, proc)
    assert machine.make_admin_only_dir(folder)
    with open(os.path.join(folder, "progress.txt"), "a", encoding="utf-8") as fh:
        for line in lines:
            fh.write(line + "\r\n")


def _install(make, qapp, *, all_users):
    engine, machine, events = make(mode="install")
    if all_users:
        machine.admin_dirs.add("C:\\Program Files\\ToonTown MultiTool")
        options = InstallOptions(directory="C:\\Program Files\\ToonTown MultiTool")
    else:
        options = InstallOptions(directory="C:\\Users\\P\\AppData\\Local\\Programs\\T")
    engine.install(options)
    tick(engine, qapp)
    return engine, machine, events, machine.started[-1]


# ── the window's side ─────────────────────────────────────────────────────

def test_an_all_users_setup_gets_a_run_id_and_no_log(make, qapp):
    engine, machine, events, setup = _install(make, qapp, all_users=True)
    assert "/ALLUSERS" in setup.args
    assert HEX32.match(setup.arg("/RCRUN="))
    assert setup.arg("/RCPROGRESS=")              # the window's .pause / .cancel requests
    assert setup.arg("/LOG") is None


def test_a_per_user_setup_keeps_its_log_and_gets_a_run_id_too(make, qapp):
    # A per-user Setup runs at the player's level; with UAC off it runs as
    # administrator, and then it needs the run id as well.
    engine, machine, events, setup = _install(make, qapp, all_users=False)
    assert "/CURRENTUSER" in setup.args
    assert setup.arg("/LOG=") and HEX32.match(setup.arg("/RCRUN="))


def test_each_run_has_its_own_id(make, qapp):
    a = _install(make, qapp, all_users=True)[3].arg("/RCRUN=")
    b = _install(make, qapp, all_users=True)[3].arg("/RCRUN=")
    assert a != b


def test_the_window_reads_the_folder_setup_made(make, qapp):
    engine, machine, events, setup = _install(make, qapp, all_users=True)
    _say_elevated(machine, setup, "hello 1 v 1 yes", "step 0", "step 1", "copy 500")
    tick(engine, qapp)
    assert engine._state.hello and engine._state.step == 1
    # From then on the window's own file is not read: lines planted there
    # by a program of the player's change nothing.
    setup.say("installed", "end")
    setup.code = 0
    tick(engine, qapp, 3)
    assert not engine._state.installed
    log = open(engine._log_file(), encoding="utf-8").read()
    assert f"setup writes its progress in {_setup_dir(machine, setup)}" in log


def test_an_admin_owned_but_writable_run_folder_is_never_read(make, qapp):
    engine, machine, events, setup = _install(make, qapp, all_users=True)
    _say_elevated(machine, setup, "hello 1 v 1 yes", "installed", "end")
    machine.descriptors[_setup_dir(machine, setup)] = "O:BAD:P(A;OICI;FA;;;BU)"
    tick(engine, qapp, 2)
    assert not engine._state.hello
    log = open(engine._log_file(), encoding="utf-8").read()
    assert "failed the admin-only folder check: not read" in log


@pytest.mark.parametrize("mode", ["install", "update", "glowup"])
def test_setup_that_could_not_make_its_folder_changed_nothing(make, qapp, mode):
    if mode == "install":
        engine, machine, events, setup = _install(make, qapp, all_users=True)
    else:
        engine, machine, events = make(mode=mode, record=RECORD, app_pid=4242,
                                       setup_sha256="")
        if mode == "update":
            engine.update()
        else:
            engine.glow_update()
        tick(engine, qapp, 3)
        setup = machine.started[-1]
    setup.code = P.SETUP_NO_RUN_DIR
    tick(engine, qapp, 3)
    failure = last(events, "failed")[1]
    assert failure.body.startswith("Setup couldn't make a private folder.")
    assert failure.previous_intact
    assert failure.log_path == engine._log_file()
    if mode == "glowup":
        assert failure.step == GLOWUP_UNPACKING


def test_an_all_users_failure_points_copy_details_at_the_window_log(make, qapp):
    engine, machine, events, setup = _install(make, qapp, all_users=True)
    _say_elevated(machine, setup, "hello 1 v 1 yes", "step 0", "error copy", "end")
    setup.code = 4
    tick(engine, qapp, 3)
    failure = last(events, "failed")[1]
    assert failure.log_path == engine._log_file() and failure.log_path


class ElevatedMachine(FakeMachine):
    """The uninstall window of an all-users install: it runs as administrator."""

    def __init__(self, tmp_path, *, can_make=True, **kwargs):
        super().__init__(tmp_path, **kwargs)
        self.can_make = can_make
        self.made = []
        self.wintemp = tmp_path / "wintemp"
        self.wintemp.mkdir()

    def elevated(self):
        return True

    def windows_temp(self):
        return str(self.wintemp)

    def temp_dir(self):
        raise AssertionError("an elevated window never uses %TEMP%")

    def make_admin_only_dir(self, path):
        if not self.can_make:
            return False
        self.made.append(path)
        return super().make_admin_only_dir(path)


def _elevated_engine(qapp, machine, log_path, **kwargs):
    engine = E.InnoEngine(machine=machine, mode="uninstall", flavor=FLAVOR,
                          setup_path="C:\\Temp\\Setup.exe", log_path=log_path, **kwargs)
    engine._timer.stop()
    events = []
    engine.failed.connect(lambda failure: events.append(("failed", failure)))
    engine.finished.connect(lambda: events.append(("finished",)))
    return engine, events


def test_an_elevated_window_runs_in_admin_only_folders_of_its_own(make, qapp, tmp_path):
    machine = ElevatedMachine(tmp_path, record=RECORD)
    engine, events = _elevated_engine(qapp, machine, str(tmp_path / "planted" / "rollcall.log"),
                                      uninstaller=RECORD.uninstaller, app_dir=RECORD.directory)
    # The log the window was given is not in a folder an administrator
    # made: it keeps its own.
    log = engine._log_file()
    assert os.path.dirname(log) in machine.made
    assert os.path.basename(os.path.dirname(log)).startswith(P.LOG_DIR_PREFIX)
    engine.uninstall(False)
    tick(engine, qapp)
    proc = machine.started[-1]
    progress = proc.arg("/RCPROGRESS=")
    run = os.path.dirname(progress)
    assert run in machine.made and os.path.basename(run).startswith(P.RUN_DIR_PREFIX)
    assert proc.arg("/LOG=") is None
    assert HEX32.fullmatch(proc.arg("/RCRUN="))
    assert not (tmp_path / "planted").exists()


def test_an_elevated_window_keeps_a_log_an_administrator_made_the_folder_for(make, qapp,
                                                                            tmp_path):
    machine = ElevatedMachine(tmp_path, record=RECORD)
    given = machine.wintemp / (P.LOG_DIR_PREFIX + "0" * 32) / "rollcall.log"
    assert FakeMachine.make_admin_only_dir(machine, str(given.parent))
    engine, events = _elevated_engine(qapp, machine, str(given))
    assert engine._log_file() == str(given)
    assert machine.made == []                      # the folder it was given is used, no new one


def test_an_elevated_window_with_no_folder_of_its_own_logs_nowhere_and_starts_nothing(
        make, qapp, tmp_path):
    machine = ElevatedMachine(tmp_path, record=RECORD, can_make=False)
    engine, events = _elevated_engine(qapp, machine, str(tmp_path / "rollcall.log"),
                                      uninstaller=RECORD.uninstaller, app_dir=RECORD.directory)
    assert engine._log_file() == ""
    engine.uninstall(False)
    tick(engine, qapp, 2)
    assert machine.started == []
    failure = last(events, "failed")[1]
    assert failure.headline == "Couldn\u2019t remove the files."
    assert failure.body.startswith("No private folder could be made for the uninstaller.")


@pytest.mark.parametrize("where", ["app", "main"])
def test_the_window_programs_own_log_skips_temp_when_elevated(monkeypatch, tmp_path, where):
    import tempfile
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    import utils.game_start as G
    monkeypatch.setattr(G, "running_elevated", lambda _api=None: True)
    if where == "app":
        from utils.rollcall import app
        app.log("hello")
    else:
        import rollcall_main
        try:
            raise RuntimeError("x")
        except RuntimeError:
            rollcall_main._log("boom", [])
    assert not (tmp_path / "ttmt-rollcall.log").exists()


def test_the_sddl_is_the_installers(make):
    text = open(ISS, encoding="utf-8").read()
    assert f"'{P.ADMIN_ONLY_SDDL}'" in text


# ── the installer ─────────────────────────────────────────────────────────

def _text():
    return open(ISS, encoding="utf-8").read()


def _routine(name):
    text = _text()
    m = re.search(rf"\n(?:function|procedure) {name}\b[^\n]*\n", text)
    assert m, name
    end = re.search(r"\n(?:function|procedure)\s", text[m.end():])
    return text[m.start():m.end() + (end.start() if end else len(text))]


def test_the_rule_is_at_the_top_of_the_notes():
    head = _text()[:4000]
    assert "An elevated process of ours writes only in an admin-only folder it made" in head


def test_redirection_guard_is_written_out():
    setup = _text().split("[Setup]", 1)[1].split("\n[", 1)[0]
    assert re.search(r"^RedirectionGuard=yes$", setup, re.M)


def test_the_players_temp_is_refused_as_administrator():
    body = _routine("RcTempDir")
    assert body.index("if IsAdmin then") < body.index("GetEnv('TEMP')")
    assert "RaiseException" in body


def test_the_window_log_as_administrator_is_an_admin_only_folder_of_setups_own():
    body = _routine("RcWindowLog")
    admin = body.split("if IsAdmin then", 1)[1].split("Result := RcParam('RCLOG')", 1)[0]
    code = "\n".join(line.split("//", 1)[0] for line in admin.splitlines())
    assert "RcNewAdminOnlyDir('ttmt-rollcall-log-')" in code and "Exit;" in code
    assert "RcTempDir" not in code and "RCLOG" not in code
    assert "if RcWindowLog <> '' then" in _routine("RcStampWindowLog")


def test_setup_as_administrator_writes_progress_only_in_its_own_run_folder():
    init = _routine("InitializeSetup")
    assert "if (RcRequestFile <> '') and IsAdmin then" in init
    assert "RcProgressFile := RcAdminRunFile;" in init
    assert "RcCleanTempAndExit(RC_EXIT_NO_RUN_DIR)" in init
    run = _routine("RcAdminRunFile")
    assert "RcIsHex(Id, 32)" in run and "RcMakeAdminOnlyDir(Dir)" in run
    assert "ExpandConstant('{win}') + '\\Temp\\ttmt-rollcall-run-' + Id" in run
    assert re.search(r"RC_EXIT_NO_RUN_DIR = (\d+);", _text()).group(1) == str(P.SETUP_NO_RUN_DIR)
    # The window's requests are only looked for, never written.
    assert "FileExists(RcRequestFile + '.cancel')" in _routine("RcCancelRequested")
    assert "FileExists(RcRequestFile + '.pause')" in _routine("RcHoldWhilePaused")


def test_the_window_started_by_an_elevated_setup_gets_no_log_and_no_ready_file_is_touched():
    run = _routine("RcRunWindow")
    assert "if not IsAdmin then\n    Params := Params + ' --log '" in run
    init = _routine("InitializeSetup")
    assert "if (ReadyFile = '') and (not IsAdmin) then" in init
    assert init.count("(Mode <> 'update') and (not IsAdmin)") == 2
    no_window = init.split("if Mode = 'update' then", 1)[1]
    assert no_window.index("if not IsAdmin then") < no_window.index("SaveStringsToUTF8FileWithoutBOM")


def test_the_all_users_rerun_takes_no_log_path():
    body = _routine("RcRespawnAllUsers")
    assert "Pos('/LOG=', Uppercase(P)) = 1) then\n      Continue;" in body
    assert ".allusers.log" not in body


def test_an_elevated_uninstaller_ignores_the_supplied_progress_path():
    body = _routine("InitializeUninstall")
    assert "RcProgressFile := RcAdminRunFile;" in body
    assert "ExtractFileDir(RcRequestFile)" not in body
    assert "if not IsAdmin then" in body.split("RcProgressFile := RcRequestFile;")[0]


def test_the_sweep_checks_the_opened_directory_and_protected_descriptor():
    body = _routine("RcAdminOwned")
    assert "ExpandConstant('{win}')" in body
    assert "ttmt-rollcall-log-" in body and "ttmt-rollcall-run-" in body
    assert "$02200000" in body                     # BACKUP_SEMANTICS + OPEN_REPARSE_POINT
    assert "RcGetFileInformationByHandle(Handle, Info)" in body
    assert "(Info.Attributes and $400)" in body
    assert "RcGetSecurityInfo(Handle, 1, RC_OWNER_DACL" in body
    assert "RC_OWNER_DACL = 5;" in _text()
    assert "RcSameAdminSecurity(Descriptor)" in body
    check = _routine("RcSameAdminSecurity")
    assert "RcSddlToDescriptor(RC_ADMIN_ONLY" in check
    assert check.count("RcDescriptorToSddl(") == 2
    assert "RcCompareStringOrdinal" in check


def test_the_stock_uninstaller_as_administrator_removes_no_settings():
    body = _routine("InitializeUninstall")
    admin = body.split("if IsAdmin then", 1)[1].split("Exit;", 1)[0]
    assert "Your accounts and settings will not be removed." in admin
    assert "you can delete that folder yourself." in admin
    assert "ShouldPurgeUserData := True" not in admin
    assert "if ShouldPurgeUserData and (not IsAdmin) then" in _routine("CurUninstallStepChanged")


def test_old_admin_folders_are_swept_only_when_an_administrator_owns_them():
    body = _routine("RcSweepOldAdminDirs")
    assert body.index("RcAdminOwned(Dir)") < body.index("DeleteFile(")
    assert "(FindRec.Attributes and $400) = 0" in body      # not a reparse point
    assert "DelTree" not in body                            # known files, then the empty folder
    sweep = _routine("RcSweepOldAdminFolders")
    assert "if not IsAdmin then Exit;" in sweep
    assert "RcSweepOldAdminFolders;" in _routine("InitializeSetup")
    assert "RcSweepOldAdminFolders;" in _routine("InitializeUninstall")


@pytest.mark.parametrize("case", ["outside", "writable", "wrong-name", "other-file", "run-dir"])
def test_a_folder_owner_alone_cannot_authorize_a_log(qapp, tmp_path, case):
    machine = ElevatedMachine(tmp_path, record=RECORD)
    parent = tmp_path if case == "outside" else machine.wintemp
    prefix = {"wrong-name": "other-", "run-dir": P.RUN_DIR_PREFIX}.get(case, P.LOG_DIR_PREFIX)
    folder = parent / (prefix + "2" * 32)
    if case == "writable":
        folder.mkdir()
        machine.descriptors[str(folder)] = "O:BAD:P(A;OICI;FA;;;BU)"
    else:
        assert machine.make_admin_only_dir(str(folder))
    given = folder / ("other.txt" if case == "other-file" else "rollcall.log")
    engine, _ = _elevated_engine(qapp, machine, str(given))
    assert engine._log_file() != str(given)
    assert not given.exists()


def test_uninstaller_creates_its_own_progress_folder(qapp, tmp_path):
    machine = ElevatedMachine(tmp_path, record=RECORD)
    engine, _ = _elevated_engine(qapp, machine, "", uninstaller=RECORD.uninstaller,
                                 app_dir=RECORD.directory, uninstall_all_users=True)
    engine.uninstall(False)
    tick(engine, qapp)
    proc = machine.started[-1]
    assert HEX32.fullmatch(proc.arg("/RCRUN=") or "")
    assert proc.arg("/LOG=") is None
    _say_elevated(machine, proc, "hello 1 v 1 uninstall", "removing")
    assert _setup_dir(machine, proc) != os.path.dirname(proc.arg("/RCPROGRESS="))
    tick(engine, qapp)
    assert engine._state.hello


def test_sweep_exceptions_cannot_abort_setup_or_uninstall():
    sweep = _routine("RcSweepOldAdminFolders")
    protected, handler = sweep.split("\n  except\n")
    assert protected.index("try") < protected.index("RcSweepOldAdminDirs(")
    assert protected.count("RcSweepOldAdminDirs(") == 2
    assert handler.count("Log(") == 1
    assert "old folder cleanup failed" in handler
    assert "raise" not in handler.lower()
    # A missing sweep export must fail inside that try, never at load time.
    imports = _text().split("function RcGetFileInformationByHandle", 1)[1].split("GetSystemTimeAsFileTime@kernel32.dll", 1)
    assert imports[0].count("stdcall delayload") == 6
    assert imports[1].startswith(" stdcall delayload")


def test_cardinal_handle_declarations_stay_in_an_x86_installer():
    setup = _text().split("[Setup]", 1)[1].split("\n[", 1)[0]
    assert "#if Ver >= 0x07000000\nSetupArchitecture=x86\n#endif" in setup


@pytest.mark.parametrize("all_users", [False, True])
def test_elevated_uninstall_never_asks_for_per_user_shortcuts(qapp, tmp_path, monkeypatch, all_users):
    monkeypatch.setattr(E, "STEP_DWELL_S", 0)
    machine = ElevatedMachine(tmp_path, record=RECORD)
    scopes, removed, lines = [], [], []
    machine.shortcut_paths = lambda name, common: scopes.append(common) or ["app.lnk", "group"]
    machine.remove_file = machine.remove_dir_if_empty = removed.append
    engine, _ = _elevated_engine(qapp, machine, "", uninstall_all_users=all_users)
    engine.log = lines.append
    engine._follow_remove_shortcuts()
    assert scopes == ([True] if all_users else [])
    assert removed == (["app.lnk", "group"] if all_users else [])
    assert lines == ([] if all_users else ["skipping per-user shortcut cleanup while elevated"])
    assert engine._phase == "remove-cleanup"
