"""The real Roll Call engine: Setup does the work, this reads and steers it.

The window (utils/rollcall/app.py) calls ``build_engine(mode, argv)`` with
the flags Setup put on its command line (installer.iss RcRunWindow /
RcHandOverUninstall). Everything that touches the PC goes through a
``Machine`` (utils/rollcall/winplat.py on Windows), so the run logic here is
plain Python and Qt timers and is tested on Linux with a fake machine.

Install: run Setup again with /VERYSILENT and the player's choices, follow
its progress file (utils/rollcall/protocol.py), then run the installed app's
--apply-installer-config as the player ("Saving your choices").
Update: tell the app to quit (the ready file), wait for it, run Setup
silently in the existing install's mode, reopen the app, finish once its
window is on screen.
Uninstall: run the uninstaller silently, sweep its shortcuts, remove the
user data when asked.
Glow-up (the updater window, glowup.py): as Update, but the window decides
when (Update now), Cancel works for as long as Setup is still copying, and
the window reopens the app itself. Its last line gives the copy's measured
share of the run ("split=") and the longest time the progress stood still.
"""
from __future__ import annotations

import argparse
import ntpath
import os
import re
import secrets
import sys
import tempfile
import threading
import time
from dataclasses import dataclass

from PySide6.QtCore import QCoreApplication, QTimer

from utils.rollcall import protocol as P
from utils.rollcall.engine import (
    GLOWUP_CLOSING, GLOWUP_INSTALLING, GLOWUP_UNPACKING, INDETERMINATE, Engine, Failure,
    Flavor, InstallOptions, Installed,
)

EXIT_NO_WINDOW = P.EXIT_NO_WINDOW

TICK_MS = 100
APP_QUIT_WAIT_S = 20.0        # update: the app quits on its own after the handoff
APP_ASK_WAIT_S = 15.0         # a quit request, answered
APP_RM_WAIT_S = 40.0          # the Restart Manager's close, end to end
SETUP_CANCEL_GRACE_S = 120.0  # a stop asked for, until Setup has rolled back
CONFIG_WAIT_S = 90.0
REOPEN_WAIT_S = 120.0         # the app's window after an update (a UAC prompt may be up)
UNINSTALLER_FREE_WAIT_S = 15.0
STEP_DWELL_S = 0.35           # uninstall steps 3 and 4 are quick: let each be seen
SETTINGS_HELPER_WAIT_S = 60.0  # the settings removal at the player's level

# The settings removal's exit codes (remove_settings_main).
REMOVED_OK, REMOVED_SOME_LEFT, REMOVED_NOTHING_THERE, REMOVED_REFUSED = 0, 3, 4, 5

INSTALL_STEP_UNPACK, INSTALL_STEP_COPY, INSTALL_STEP_SHORTCUTS, INSTALL_STEP_SAVE = range(4)


# ── The PC ─────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class InstallRecord:
    """An existing install as Inno recorded it."""

    version: str
    build: int
    directory: str
    all_users: bool
    uninstaller: str = ""
    selected_tasks: tuple = ()
    deselected_tasks: tuple = ()


FileHold = P.FileHold      # utils/rollcall/protocol.py: the app holds Setup the same way


def _config_override(env, name):
    if env.get("TTMT_CONFIG_DIR"):
        return env["TTMT_CONFIG_DIR"]
    if env.get("XDG_CONFIG_HOME"):
        return os.path.join(env["XDG_CONFIG_HOME"], name)
    return ""


def _helper_location(fields, name):
    # Strings only. No stat, resolution, logging or deletion at this level.
    from utils.widget_text import plain_line
    path = _config_override(fields, name)
    if not path:
        home = fields.get("USERPROFILE") or fields.get("HOMEPATH")
        if not home:
            return ""
        if not fields.get("USERPROFILE"):
            home = os.path.join(fields.get("HOMEDRIVE", ""), home)
        path = os.path.join(home, ".config", name)
    return plain_line(path)


class Machine:
    """The calls the engine makes. Pure-Python parts live here; the Windows
    ones in winplat.WindowsMachine."""

    def hold_file(self, path: str) -> FileHold | None:
        """Open ``path`` to check it and keep it as checked (FileHold); None
        if it cannot be opened."""
        try:
            return FileHold(open(path, "rb"))
        except OSError:
            return None

    # Registry and settings
    def read_install(self, app_id: str, app_name: str) -> InstallRecord | None:
        raise NotImplementedError

    def read_installs(self, app_id: str, app_name: str) -> list:
        """Every install record Windows lists for the app (all-users and
        per-user)."""
        record = self.read_install(app_id, app_name)
        return [record] if record is not None else []

    def image_of(self, pid: int) -> str:
        """The program file process ``pid`` runs, or "" when it cannot be
        read."""
        return ""

    def delete_empty_app_key(self, app_name: str, all_users: bool) -> None:
        """Software\\flossbud\\<app name>, once the uninstaller emptied it."""

    def config_dir(self, config_dir_name: str) -> str:
        """Where the app keeps its settings: utils/build_flavor.config_dir."""
        return _config_override(os.environ, config_dir_name) or os.path.join(
            os.path.expanduser("~"), ".config", config_dir_name)

    def elevated(self) -> bool:
        """This process runs as administrator (or its level cannot be read)."""
        return False

    def profile_dir(self) -> str:
        """This user's profile folder, from the account, not the
        environment (Windows: the known folder)."""
        return os.path.expanduser("~")

    def helper_argv(self) -> list:
        """This program, to be started again with other arguments."""
        if getattr(sys, "frozen", False):
            return [sys.executable]
        return [sys.executable, "-m", "utils.rollcall.app"]

    def start_as_player(self, argv, cwd: str = ""):
        """Start ``argv`` at the player's level and return a Popen-like
        object. Windows: the game-start door (utils/game_start.start_game:
        the desktop shell's token when this process is elevated); raises
        when that door refuses. Never with this process's own token when
        it is elevated."""
        import subprocess
        return subprocess.Popen(list(argv), cwd=cwd or None)

    def read_settings(self, config_dir: str) -> dict:
        import json
        try:
            with open(os.path.join(config_dir, "settings.json"), "r", encoding="utf-8") as fh:
                data = json.load(fh)
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def user_programs_dir(self) -> str:
        base = os.environ.get("LOCALAPPDATA") or ntpath.join(
            os.path.expanduser("~"), "AppData", "Local")
        return ntpath.join(base, "Programs")

    def shortcut_paths(self, app_name: str, all_users: bool) -> list:
        """The .lnk files an install makes, and the Start Menu folder last."""
        return []

    def temp_dir(self) -> str:
        return tempfile.gettempdir()

    def windows_temp(self) -> str:
        """{win}\\Temp, Inno's: where an elevated process of ours makes its
        admin-only folders. Other users may add to it but cannot rename or
        delete what is not theirs."""
        return self.temp_dir()

    def admin_made_dir(self, path: str) -> bool:
        """Only our direct children of Windows Temp with the exact access list."""
        parent, name = os.path.split(path)
        if not any(name.startswith(prefix) and re.fullmatch(r"[a-z0-9-]+", name[len(prefix):])
                   for prefix in (P.RUN_DIR_PREFIX, P.LOG_DIR_PREFIX)):
            return False
        try:
            return parent == self.windows_temp() and self._has_admin_security(path)
        except OSError:
            return False

    def _has_admin_security(self, path: str) -> bool:
        """Windows checks the directory handle, owner and protected DACL."""
        return False

    def make_admin_only_dir(self, path: str) -> bool:
        """A new folder with P.ADMIN_ONLY_SDDL, made in one step. False when
        the name is taken or it cannot be made: an existing one is never used."""
        try:
            os.mkdir(path, 0o755)
            return True
        except OSError:
            return False

    # Files
    def needs_admin(self, directory: str) -> bool:
        """True when this process cannot create ``directory`` and write in it."""
        probe = directory
        while probe and not os.path.isdir(probe):
            parent = os.path.dirname(probe)
            if parent == probe:
                break
            probe = parent
        if not probe or not os.path.isdir(probe):
            return True
        try:
            scratch = tempfile.mkdtemp(prefix=".ttmt-write-test-", dir=probe)
        except OSError:
            return True
        try:
            with open(os.path.join(scratch, "probe"), "w", encoding="utf-8") as fh:
                fh.write("x")
            return False
        except OSError:
            return True
        finally:
            import shutil
            shutil.rmtree(scratch, ignore_errors=True)

    def count_files(self, directory: str) -> int:
        total = 0
        for _root, _dirs, files in os.walk(directory):
            total += len(files)
        return total

    def remove_tree(self, path: str) -> bool:
        import shutil
        shutil.rmtree(path, ignore_errors=True)
        return not os.path.exists(path)

    def remove_dir_if_empty(self, path: str) -> None:
        try:
            os.rmdir(path)
        except OSError:
            pass

    def remove_file(self, path: str) -> None:
        P.remove(path)

    def file_free(self, path: str) -> bool:
        """False while a running program holds ``path`` (its own exe)."""
        return True

    # Processes and windows
    def is_elevated(self) -> bool:
        return False

    def app_pids(self, exe_path: str) -> list:
        raise NotImplementedError

    def pid_alive(self, pid: int) -> bool:
        raise NotImplementedError

    def has_visible_window(self, pids) -> bool:
        raise NotImplementedError

    def ask_quit(self, server_name: str) -> bool:
        """Ask a running copy to quit through its single-copy messenger. True
        once it said it will (versions older than the quit request answer
        nothing)."""
        return False

    def restart_manager_close(self, paths) -> bool:
        """Blocking. Ask Windows to close the programs using ``paths``."""
        return False

    def start(self, exe: str, args, cwd: str = ""):
        """Start a program; returns an object with poll() -> int | None."""
        raise NotImplementedError

    def launch_app(self, exe: str, args=()) -> bool:
        """Start the app detached from this process. False if it did not start."""
        raise NotImplementedError

    def delete_self_later(self, directory: str, log_path: str = "") -> str:
        """The uninstall window runs from a temp copy: remove it after exit.
        Returns what was done, for the log ("" for nothing)."""
        return ""


def server_name(config_dir: str, user: str) -> str:
    """The app's single-copy messenger (utils/instance_guard.server_name on
    Windows): kept in step by tests/test_rollcall_engine_inno.py."""
    import hashlib
    resolved = os.path.normcase(os.path.realpath(config_dir))
    key = hashlib.sha256(f"{user}\0{resolved}".encode("utf-8"))
    return f"ttmt-{key.hexdigest()[:24]}"


def current_user() -> str:
    import getpass
    try:
        return getpass.getuser()
    except Exception:  # noqa: BLE001
        return "user"


# ── Failure copy ───────────────────────────────────────────────────────────

_STEP_VERB = {
    0: "start the install",
    1: "copy the files",
    2: "create the shortcuts",
    3: "save your choices",
}

_CAUSES = {
    5: "Windows blocked writing to the install folder.",
    32: "A file in the install folder is in use by another program.",
    33: "A file in the install folder is in use by another program.",
    39: "The drive is full.",
    112: "The drive is full.",
    225: "Windows Security blocked one of the files.",
    1224: "A file in the install folder is in use by another program.",
}

_CODE_RE = re.compile(r"code (\d+)\.\s*$", re.IGNORECASE)


def same_folder(a: str, b: str) -> bool:
    """Two Windows paths name the same folder (case, separators and a
    trailing backslash aside)."""
    def norm(path: str) -> str:
        return ntpath.normcase(ntpath.normpath(path.rstrip("\\/"))) if path else ""
    return bool(a) and norm(a) == norm(b)


def record_for_folder(records, folder: str):
    """The install record that names ``folder``: the all-users one first
    (only administrators write HKLM), then a per-user one. None when none
    does, or when ``folder`` is not known."""
    if not folder:
        return None
    for record in sorted(records, key=lambda r: not r.all_users):
        if same_folder(record.directory, folder):
            return record
    return None


def hresult(code: int) -> str:
    return f"0x{(0x80070000 | (code & 0xFFFF)):08X}"


def read_setup_error(log_text: str) -> tuple:
    """(win32 code or 0, message) of the error that stopped a Setup run, from
    its /LOG file: the text of the suppressed message box Inno answered with
    Abort, or of a fatal exception."""
    lines = log_text.splitlines()
    strong: list = []      # the box Inno answered with Abort, or a fatal exception
    weak: list = []        # any other suppressed box (an exception message)
    for index, line in enumerate(lines):
        if "Defaulting to Abort for suppressed message box" in line or \
                "Fatal exception during installation process" in line:
            target = strong
        elif "Defaulting to OK for suppressed message box" in line:
            target = weak
        else:
            continue
        found = []
        for follow in lines[index + 1:]:
            if follow[:1].isdigit():     # the next timestamped entry
                break
            if follow.strip():
                found.append(follow.strip())
        if found:
            target[:] = found
    block = strong or weak
    if not block:
        return 0, ""
    code = 0
    message = ""
    for i, text in enumerate(block):
        match = _CODE_RE.search(text)
        if match:
            code = int(match.group(1))
            message = block[i + 1] if i + 1 < len(block) else ""
    if not message:
        message = block[-1]
    return code, message.rstrip(".")


def install_failure(step: int, state: P.RunState, code: int, message: str, *,
                    upgrade: bool, log_path: str, short_name: str) -> Failure:
    """README pattern: "Couldn't <step>." + one plain sentence on the cause +
    what state the PC is in."""
    step = max(0, min(3, step))
    if state.has_error("backup"):
        cause = f"Something is using the {short_name} folder (a File Explorer or command window, maybe)."
    elif state.has_error("test-failure"):
        cause = "The test run asked for this failure."
    else:
        cause = _CAUSES.get(code, "Setup stopped with an error.")
    intact = previous_intact(state, upgrade)
    if not upgrade:
        where = "Anything already copied was removed."
    elif intact:
        where = ("Nothing was changed." if state.backup != "ok"
                 else "Your previous version is back. Nothing was lost.")
    else:
        where = f"Run the installer again to repair {short_name}."
    detail = message
    if code:
        detail = f"{message} · {hresult(code)}" if message else hresult(code)
    return Failure(step=step, headline=f"Couldn’t {_STEP_VERB[step]}.",
                   body=f"{cause} {where}", detail=detail, log_path=log_path,
                   previous_intact=intact)


def previous_intact(state: P.RunState, upgrade: bool) -> bool:
    """Whether the version that was installed before a failed run still is."""
    if not upgrade:
        return True
    if state.backup == "ok":
        return state.restored
    if state.backup == "none":
        # Setup found nothing of ours in the folder: nothing was moved.
        return True
    if state.has_error("backup"):
        # The folder could not be moved (a file in it is in use): Setup
        # stops at the first file (RcFileDestDir), after "step 1" but before
        # anything is written. Unless the run was healing: then {app} holds
        # half of an earlier run that never finished, which is not a version.
        return not state.heal
    # Stopped before the move (or never started).
    return not state.installed and state.step < INSTALL_STEP_COPY


# ── The engine ─────────────────────────────────────────────────────────────

class InnoEngine(Engine):
    """See the module docstring. ``machine`` is the PC."""

    def __init__(self, *, machine: Machine, mode: str, flavor: Flavor, setup_path: str = "",
                 ready_file: str = "", app_pid: int = 0, from_version: str = "",
                 uninstaller: str = "", app_dir: str = "", self_dir: str = "",
                 log_path: str = "", test_fail_at: int = -1, test_cancel_at: int = -1,
                 setup_sha256: str = "", uninstall_all_users: bool = False, parent=None):
        super().__init__(parent)
        self._m = machine
        self._mode = mode
        self._flavor = flavor
        self._setup = setup_path
        # Update mode: the installer's SHA-256 as the app checked it (--sha256);
        # "" from an app that passes none. See _hold_setup.
        self._setup_sha256 = setup_sha256
        self._setup_hold: FileHold | None = None
        self._ready = ready_file
        self._app_pid = app_pid
        self._from = from_version
        self._uninstaller_arg = uninstaller
        # Inno passes its own scope. A separate per-user registry record
        # cannot select the folders or registry hive an uninstall sweeps.
        self._uninstall_all_users = uninstall_all_users
        self._app_dir_arg = app_dir
        self._self_dir = self_dir
        self._log_path = log_path
        self._test_fail_at = test_fail_at       # CI: Setup fails the copy at this permille
        self._test_cancel_at = test_cancel_at   # CI: stop the install at this permille
        self._record: InstallRecord | None = None
        self._record_read = False
        self._timer = QTimer(self)
        self._timer.setInterval(TICK_MS)
        self._timer.timeout.connect(self._tick)
        self._phase = ""            # what _tick is following
        self._started = 0.0
        self._phase_started = 0.0
        self._proc = None
        self._reader: P.LineReader | None = None
        self._state = P.RunState()
        self._run_dir = ""
        self._progress = ""
        self._setup_log = ""
        self._options: InstallOptions | None = None
        self._upgrade = False
        self._cancel_asked = False
        self._paused = False
        self._resume_step = 0       # Try again restarts here (the failed step)
        self._last_failure: Failure | None = None
        self._failed_options: InstallOptions | None = None
        self._closing = None        # close_app / update step 0 helper
        self._files_total = 0
        self._wipe = False
        self._reopen_launched = False
        self._step_sent = (-1, -2.0)
        self._wrote_ready = False
        self._glow = _GlowRun()
        self._elevated = bool(machine.elevated())
        self._helper = None
        self._user_data_left = False
        self._user_data_absent = False
        # Until the helper replies, do not guess even the default folder.
        self._helper_display = "" if self._elevated and self._mode == "uninstall" else None
        self._run_id = ""
        if self._elevated:
            # Nothing elevated writes where the player's programs chose: the
            # log given (an elevated uninstaller passes its own) only when an
            # elevated process made its folder; else one of our own, or none.
            self._log_path = self._elevated_log(log_path)
        self.log(f"engine inno {mode}: {flavor.app_name} {flavor.version} build {flavor.build}"
                 f" ({flavor.channel}) setup={setup_path or '-'}"
                 f"{' (runs as administrator)' if self._elevated else ''}")
        # Update mode: the install updated is the one the running app runs
        # from, read from its process while it waits for this window, never
        # whichever record the registry lists first: a per-user record any
        # program can write must not choose the folder (U11).
        self._running_dir = ""
        if mode == "update":
            image = self._m.image_of(app_pid) if app_pid else ""
            self._running_dir = ntpath.dirname(image) if image else ""
            self.log(f"update: the app (pid {app_pid}) runs from "
                     f"{self._running_dir or 'a folder that cannot be read'}")
        if mode != "update":
            # The window shows before the event loop runs: by the first turn
            # of the loop it is on screen. Setup reads this to tell a window
            # that came up and then crashed from one that never started.
            QTimer.singleShot(0, lambda: self._write_ready(P.READY_UP))
        if self_dir:
            app = QCoreApplication.instance()
            if app is not None:
                app.aboutToQuit.connect(self._delete_temp_copy)

    # ── Log ────────────────────────────────────────────────────────────────

    def log(self, message: str) -> None:
        line = f"[RollCall] {message}"
        try:
            print(line, flush=True)
        except Exception:  # noqa: BLE001 (no console in the frozen build)
            pass
        path = self._log_file()
        if not path:
            return
        try:
            with open(path, "a", encoding="utf-8") as fh:
                fh.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {line}\n")
        except OSError:
            pass

    def _log_file(self) -> str:
        if self._log_path or self._elevated:
            return self._log_path
        return os.path.join(tempfile.gettempdir(), "ttmt-rollcall.log")

    def _new_admin_dir(self, prefix: str) -> str:
        base = self._m.windows_temp()
        for _ in range(20):
            path = os.path.join(base, prefix + secrets.token_hex(16))
            if self._m.make_admin_only_dir(path):
                return path
        return ""

    def _elevated_log(self, given: str) -> str:
        folder, name = os.path.split(given)
        if (name == "rollcall.log" and os.path.basename(folder).startswith(P.LOG_DIR_PREFIX)
                and self._m.admin_made_dir(folder)):
            return given
        folder = self._new_admin_dir(P.LOG_DIR_PREFIX)
        return os.path.join(folder, "rollcall.log") if folder else ""

    def _delete_temp_copy(self) -> None:
        said = self._m.delete_self_later(self._self_dir, self._log_file())
        if said:
            self.log(f"temp copy: {said}")

    def _write_ready(self, word: str) -> None:
        if not self._elevated and self._ready and not self._wrote_ready:
            self._wrote_ready = P.write_ready(self._ready, word)
            self.log(f"ready file {self._ready}: {word}")

    # ── What is there ──────────────────────────────────────────────────────

    def flavor(self) -> Flavor:
        return self._flavor

    def _install_record(self, refresh: bool = False) -> InstallRecord | None:
        if refresh or not self._record_read:
            if self._mode == "update":
                self._record = record_for_folder(
                    self._m.read_installs(self._flavor.app_id, self._flavor.app_name),
                    self._running_dir)
            else:
                self._record = self._m.read_install(self._flavor.app_id, self._flavor.app_name)
            self._record_read = True
        return self._record

    def installed(self) -> Installed | None:
        record = self._install_record(refresh=True)
        if record is None:
            return None
        return Installed(record.version, record.build, record.directory, record.all_users)

    def _config_dir(self) -> str:
        if self._elevated:
            # TTMT_CONFIG_DIR and XDG_CONFIG_HOME come from the player's
            # environment, which any program of theirs can set: an elevated
            # window acts on neither.
            return os.path.join(self._m.profile_dir(), ".config", self._flavor.config_dir_name)
        return self._m.config_dir(self._flavor.config_dir_name)

    def user_data_left(self) -> bool:
        return self._user_data_left

    def user_data_absent(self) -> bool:
        return self._user_data_absent

    def default_options(self) -> InstallOptions:
        record = self._install_record()
        settings = self._m.read_settings(self._config_dir())
        check = settings.get("check_for_updates_at_startup", True)
        keep_alive = bool(settings.get("keep_alive_enabled")
                          and settings.get("keep_alive_consent_acknowledged"))
        if record is not None:
            return InstallOptions(
                directory=record.directory,
                desktop_shortcut="desktopicon" in record.selected_tasks,
                # Installs older than the switch always had the entry.
                start_menu=("startmenuicon" in record.selected_tasks
                            or "startmenuicon" not in record.deselected_tasks),
                check_updates=bool(check),
                keep_alive=keep_alive)
        return InstallOptions(
            directory=ntpath.join(self._m.user_programs_dir(), self._flavor.app_name),
            check_updates=bool(check), keep_alive=keep_alive)

    def config_dir_display(self) -> str:
        if self._helper_display is not None:
            return self._helper_display
        if not self._elevated and (os.environ.get("TTMT_CONFIG_DIR")
                                   or os.environ.get("XDG_CONFIG_HOME")):
            return self._config_dir()
        return "%USERPROFILE%\\.config\\" + self._flavor.config_dir_name

    def previous_version(self) -> str:
        if self._from:
            return self._from
        record = self._install_record()
        return record.version if (record and self._mode == "update") else ""

    def _app_dir(self) -> str:
        if self._app_dir_arg:
            return self._app_dir_arg
        record = self._install_record()
        return record.directory if record else ""

    def _app_exe(self) -> str:
        directory = self._app_dir()
        return ntpath.join(directory, P.APP_EXE) if directory else ""

    def app_running(self) -> bool:
        exe = self._app_exe()
        return bool(exe and self._m.app_pids(exe))

    # ── Closing the running app ────────────────────────────────────────────

    def close_app(self) -> None:
        exe = self._app_exe()
        if not exe or not self._m.app_pids(exe):
            QTimer.singleShot(0, lambda: self.app_closed.emit(True))
            return
        self._closing = _Closer(self, exe)
        self._closing.done.connect_to(self._on_closer_done)
        self._ensure_timer()

    def _on_closer_done(self, closed: bool) -> None:
        self._closing = None
        self.log(f"close app: {'closed' if closed else 'still running'}")
        self.app_closed.emit(closed)

    # ── Runs ───────────────────────────────────────────────────────────────

    def _ensure_timer(self) -> None:
        if not self._timer.isActive():
            self._timer.start()

    def _new_run_dir(self, kind: str, *, setup_run: bool = False,
                     all_users: bool = False) -> bool:
        """The run's own folder: the window's progress file (Setup's lines at
        the player's level), its .pause and .cancel requests, and Setup's
        /LOG. An elevated window makes it admin-only under {win}\\Temp, never
        in the player's %TEMP%; False when it cannot.

        A Setup run carries a run id (/RCRUN): Setup, when it runs as
        administrator, writes its lines in a folder it makes itself,
        {win}\\Temp\\ttmt-rollcall-run-<id>, and nothing in a path the window
        named. An all-users Setup gets no /LOG: Inno opens that file
        elevated, before any of our code runs."""
        if self._elevated:
            self._run_dir = self._new_admin_dir(P.RUN_DIR_PREFIX)
            if not self._run_dir:
                self.log("no admin-only folder for this run could be made")
                return False
        else:
            self._run_dir = tempfile.mkdtemp(prefix=f"ttmt-{kind}-", dir=self._m.temp_dir())
        self._progress = os.path.join(self._run_dir, "progress.txt")
        self._setup_log = "" if all_users else os.path.join(self._run_dir, "setup.log")
        self._run_id = secrets.token_hex(16) if setup_run else ""
        setup_dir = (os.path.join(self._m.windows_temp(), P.RUN_DIR_PREFIX + self._run_id)
                     if self._run_id else "")
        self._reader = _RunReader(self._m, self._progress, setup_dir, self.log)
        self._state = P.RunState()
        return True

    def _setup_had_no_run_dir(self, step: int, headline: str, result: str) -> None:
        self.log("setup ran as administrator and could not make its own run folder "
                 "(the name was taken): it changed nothing")
        self._fail(Failure(step=step, headline=headline,
                           body=f"Setup couldn't make a private folder. {result}",
                           log_path=self._log_path, previous_intact=True))

    def _run_args(self) -> list:
        args = [f"/LOG={self._setup_log}"] if self._setup_log else []
        if self._run_id:
            args.append(f"/RCRUN={self._run_id}")
        return args + [f"/RCPROGRESS={self._progress}"]

    def _details_log(self) -> str:
        """What Copy details points at: Setup's /LOG, or with none (an
        all-users run) the window's own log."""
        return self._setup_log or self._log_path

    def _no_run_dir(self, step: int, headline: str, body: str, intact: bool = True) -> None:
        self._fail(Failure(step=step, headline=headline, body=body,
                           log_path=self._log_path, previous_intact=intact))

    def _emit(self, step: int, fraction: float) -> None:
        if (step, fraction) == self._step_sent:
            return
        self._step_sent = (step, fraction)
        self.step_progress.emit(step, fraction)

    def _set_phase(self, phase: str) -> None:
        self._phase = phase
        self._phase_started = time.monotonic()

    def _fail(self, failure: Failure, *, private_detail: bool = False) -> None:
        self._timer.stop()
        self._set_phase("")
        self._release_setup()
        self._last_failure = failure
        detail = "" if private_detail else failure.detail
        self.log(f"failed at step {failure.step}: {failure.headline} {failure.body}"
                 f" [{detail}] intact={failure.previous_intact} log={failure.log_path}")
        self.failed.emit(failure)

    def _finish(self) -> None:
        self._timer.stop()
        self._set_phase("")
        self._release_setup()
        self._last_failure = None
        self._resume_step = 0
        self._record_read = False
        self._drop_run_dir()
        self.log(f"{self._mode} finished")
        self.finished.emit()

    def _cancelled(self) -> None:
        self._timer.stop()
        self._set_phase("")
        self._release_setup()
        self._resume_step = 0
        self._record_read = False
        self._drop_run_dir()
        self.log("cancelled; the PC is as it was")
        self.cancelled.emit()

    def _drop_run_dir(self) -> None:
        # Progress, flags and Setup's log of a run that ended well or was
        # undone. A failed run keeps them: Copy details points at the log.
        if self._run_dir:
            self._m.remove_tree(self._run_dir)
        self._run_dir = ""
        self._progress = ""

    def _hold_setup(self) -> bool:
        """Update mode, when the app passed the installer's SHA-256: open
        Setup so that nobody can write, rename or replace it (FileHold),
        check it through that handle, and keep it held until this run ends.
        An all-users Setup asks for administrator, and the consent is for
        this file, in a folder any program of the user can write: held, it
        is given to the bytes the app checked. True with no checksum (an
        older app passes none: Setup starts as before)."""
        if not self._setup_sha256:
            return True
        self._release_setup()
        if not re.fullmatch(r"[0-9a-f]{64}", self._setup_sha256):
            self.log("setup not started: the checksum passed for it is not a SHA-256")
            return False
        hold = self._m.hold_file(self._setup)
        if hold is None:
            self.log(f"setup not started: {self._setup} could not be opened to check it")
            return False
        try:
            matches = hold.sha256() == self._setup_sha256
        except OSError as error:
            self.log(f"setup not started: {self._setup} could not be read: {error}")
            matches = False
        if not matches:
            hold.close()
            self.log(f"setup not started: {self._setup} no longer matches the update "
                     "that was checked")
            return False
        self._setup_hold = hold
        self.log("setup checked against the update and held until this run ends")
        return True

    def _release_setup(self) -> None:
        if self._setup_hold is not None:
            self._setup_hold.close()
            self._setup_hold = None

    def _start_setup(self, args) -> bool:
        self.log("setup: " + P.command_line(self._setup, args))
        try:
            self._proc = self._m.start(self._setup, args)
        except OSError as error:
            self.log(f"setup did not start: {error}")
            self._proc = None
            return False
        return True

    def _tasks(self, options: InstallOptions, settings: dict) -> str:
        tasks = []
        if options.start_menu:
            tasks.append("startmenuicon")
        if options.desktop_shortcut:
            tasks.append("desktopicon")
        if options.check_updates:
            tasks.append("checkupdates")
        if options.keep_alive:
            tasks.append("keepalive")
        return ",".join(tasks)

    # Install ----------------------------------------------------------------

    def install(self, options: InstallOptions) -> None:
        self._options = options
        self._cancel_asked = False
        self._paused = False
        record = self._install_record(refresh=True)
        self._upgrade = record is not None
        if (self._last_failure is not None and self._last_failure.step == INSTALL_STEP_SAVE
                and self._failed_options == options):
            # Setup's part is done; only "Saving your choices" failed.
            self._last_failure = None
            self._start_config()
            return
        self._resume_step = self._last_failure.step if self._last_failure else 0
        self._last_failure = None
        self._failed_options = options
        if record is not None:
            all_users = record.all_users
            directory = record.directory
        else:
            directory = options.directory
            all_users = self._m.needs_admin(directory)
        settings = self._m.read_settings(self._config_dir())
        if not self._new_run_dir("setup", setup_run=True, all_users=all_users):
            self._no_run_dir(0, "Couldn’t start the install.",
                             "No private folder could be made for Setup. Nothing was installed.")
            return
        args = ["/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART",
                "/ALLUSERS" if all_users else "/CURRENTUSER",
                f"/DIR={directory}", f"/TASKS={self._tasks(options, settings)}"]
        args += self._run_args()
        if self._test_fail_at >= 0:
            args.append(f"/RCTESTFAIL={self._test_fail_at}")
        self._started = time.monotonic()
        self._emit_install(INSTALL_STEP_UNPACK, INDETERMINATE)
        if not self._start_setup(args):
            self._fail(Failure(
                step=0, headline="Couldn’t start the install.",
                body="Windows didn't start Setup. Nothing was installed." if not self._upgrade
                else "Windows didn't start Setup. Nothing was changed.",
                detail=self._setup, log_path=self._log_path))
            return
        self._set_phase("setup")
        self._ensure_timer()

    def _emit_install(self, step: int, fraction: float) -> None:
        # Try again restarts the failed step: steps before it stay done.
        if step < self._resume_step:
            step, fraction = self._resume_step, INDETERMINATE
        self._emit(step, fraction)

    def can_cancel(self) -> bool:
        if self._phase == "glow-setup":
            # Up to the last file: Setup raises at the next file, Inno removes
            # what was copied and the old folder is renamed back.
            return (not self._cancel_asked and not self._state.installed
                    and self._state.step < INSTALL_STEP_SHORTCUTS)
        if self._mode != "install" or self._upgrade or self._cancel_asked:
            return False
        if self._phase != "setup":
            return False
        return not self._state.installed and self._state.step < INSTALL_STEP_SHORTCUTS

    def set_paused(self, paused: bool) -> None:
        self._paused = bool(paused)
        if not self._progress:
            return
        if paused:
            P.touch(self._progress + P.PAUSE_SUFFIX)
        else:
            P.remove(self._progress + P.PAUSE_SUFFIX)

    def cancel(self) -> None:
        self.log("cancel asked")
        self._cancel_asked = True
        if self._progress:
            P.touch(self._progress + P.CANCEL_SUFFIX)
            P.remove(self._progress + P.PAUSE_SUFFIX)
        if self._phase == "":
            QTimer.singleShot(0, self._cancelled)

    def _follow_setup(self) -> None:
        for line in self._reader.read() if self._reader else []:
            self._state.apply(line)
        s = self._state
        if (self._test_cancel_at >= 0 and not self._cancel_asked and s.step == INSTALL_STEP_COPY
                and s.permille >= self._test_cancel_at and self.can_cancel()):
            self.log(f"test: stopping the install at {s.permille}")
            self.cancel()
        if self._mode == "install":
            if s.step >= INSTALL_STEP_SHORTCUTS or s.installed:
                self._emit_install(INSTALL_STEP_SHORTCUTS, INDETERMINATE)
            elif s.step == INSTALL_STEP_COPY:
                self._emit_install(INSTALL_STEP_COPY, s.permille / 1000.0)
            else:
                self._emit_install(INSTALL_STEP_UNPACK, INDETERMINATE)
        code = self._proc.poll() if self._proc is not None else 0
        if code is None:
            if (self._cancel_asked and
                    time.monotonic() - self._phase_started > SETUP_CANCEL_GRACE_S):
                self.log("setup did not stop in time")
            return
        for line in self._reader.read() if self._reader else []:
            self._state.apply(line)
        self.log(f"setup exited with {code}; {self._summary()}")
        if self._mode == "install":
            self._install_setup_exited(code)
        else:
            self._update_setup_exited(code)

    def _summary(self) -> str:
        s = self._state
        return (f"hello={s.hello} step={s.step} backup={s.backup or '-'} cancelled={s.cancelled}"
                f" restored={s.restored} installed={s.installed} errors={s.errors}")

    def _read_log(self) -> str:
        try:
            with open(self._setup_log, "r", encoding="utf-8-sig", errors="replace") as fh:
                return fh.read()
        except OSError:
            return ""

    def _install_setup_exited(self, code: int) -> None:
        s = self._state
        if code == P.SETUP_OK and s.installed:
            if self._cancel_asked:
                if self._upgrade:
                    # Not offered on an upgrade (can_cancel); a stop that
                    # arrived anyway is too late: report what is true.
                    self._start_config()
                    return
                self._start_undo()
                return
            self._start_config()
            return
        if not s.hello and code == P.SETUP_NO_RUN_DIR:
            self._setup_had_no_run_dir(INSTALL_STEP_UNPACK, "Couldn’t start the install.",
                                       "Nothing was installed." if not self._upgrade
                                       else "Nothing was changed.")
            return
        if not s.hello and code == P.SETUP_CANCELLED_BEFORE_INSTALL:
            self.log("setup never started its install: the administrator prompt was declined")
            self._cancelled()
            return
        if self._cancel_asked and (s.cancelled or not s.installed):
            self._cancelled()
            return
        error_code, message = read_setup_error(self._read_log())
        failed_step = max(0, s.step)
        if s.has_error("backup"):
            failed_step = INSTALL_STEP_UNPACK
        self._fail(install_failure(failed_step, s, error_code, message, upgrade=self._upgrade,
                                   log_path=self._details_log(),
                                   short_name=self._flavor.short_name))

    # Fresh install stopped after Setup had already finished: take it out.
    def _start_undo(self) -> None:
        record = self._install_record(refresh=True)
        uninstaller = record.uninstaller if record else ""
        if not uninstaller:
            uninstaller = ntpath.join(self._options.directory, "unins000.exe")
        self.log("stop arrived after Setup finished: removing the fresh install")
        try:
            self._proc = self._m.start(uninstaller, ["/VERYSILENT", "/SUPPRESSMSGBOXES",
                                                     "/NORESTART"])
        except OSError as error:
            self.log(f"could not run the uninstaller: {error}")
            self._fail(Failure(
                step=INSTALL_STEP_SHORTCUTS, headline="Couldn’t stop the install.",
                body="It finished before it could be stopped. Uninstall it from Settings > Apps.",
                log_path=self._details_log()))
            return
        self._set_phase("undo")

    def _follow_undo(self) -> None:
        code = self._proc.poll()
        if code is None:
            return
        self.log(f"uninstaller (undo) exited with {code}")
        if code == 0:
            self._cancelled()
        else:
            self._fail(Failure(
                step=INSTALL_STEP_SHORTCUTS, headline="Couldn’t stop the install.",
                body="It finished before it could be stopped. Uninstall it from Settings > Apps.",
                log_path=self._details_log()))

    # "Saving your choices": the installed app merges them into settings.json.
    def _start_config(self) -> None:
        options = self._options
        record = self._install_record(refresh=True)
        directory = record.directory if record else options.directory
        settings = self._m.read_settings(self._config_dir())
        already = bool(settings.get("keep_alive_enabled")
                       and settings.get("keep_alive_consent_acknowledged"))
        # An existing consent is never rewritten (installer_merge never strips one).
        keep_alive = options.keep_alive and not already
        args = ["--apply-installer-config",
                f"--check-updates={1 if options.check_updates else 0}",
                f"--keep-alive={1 if keep_alive else 0}"]
        self._emit_install(INSTALL_STEP_SAVE, INDETERMINATE)
        exe = ntpath.join(directory, P.APP_EXE)
        self.log("saving choices: " + P.command_line(exe, args))
        try:
            self._proc = self._m.start(exe, args, cwd=directory)
        except OSError as error:
            self._config_failed(f"{error}")
            return
        self._set_phase("config")
        self._ensure_timer()

    def _follow_config(self) -> None:
        code = self._proc.poll()
        if code is None:
            if time.monotonic() - self._phase_started > CONFIG_WAIT_S:
                self._config_failed("timed out")
            return
        self.log(f"saving choices exited with {code}")
        if code == 0:
            self._emit_install(INSTALL_STEP_SAVE, 1.0)
            self._finish()
        else:
            self._config_failed(f"exit code {code}")

    def _config_failed(self, detail: str) -> None:
        self._fail(Failure(
            step=INSTALL_STEP_SAVE, headline="Couldn’t save your choices.",
            body=f"{self._flavor.short_name} is installed, but its settings file couldn't be "
                 "updated. You can set these in Settings.",
            detail=detail, log_path=self._log_path))

    # Update -----------------------------------------------------------------

    def update(self) -> None:
        self._cancel_asked = False
        record = self._install_record(refresh=True)
        if record is None:
            # No install record names the folder the app runs from: nothing
            # is updated, and the app is told there is no window (it stays).
            self._write_ready(P.READY_NO_WINDOW)
            self.log(f"update: no install record names {self._running_dir or 'the app'}"
                     f"'s folder: nothing started")
            self._fail(Failure(
                step=0, headline="The update didn’t start.",
                body=f"Couldn't find where {self._flavor.short_name} is installed, "
                     f"so nothing was changed.",
                log_path=self._log_path, previous_intact=True))
            return
        self._upgrade = True
        self._started = time.monotonic()
        self._write_ready(P.READY_UP)       # the app quits once it reads this
        self._emit(0, INDETERMINATE)
        self._closing = None
        self._set_phase("update-wait-app")
        self.log(f"update {self.previous_version() or '?'} -> {self._flavor.version}; "
                 f"waiting for the app (pid {self._app_pid}) to quit; install "
                 f"{record.directory if record else 'not found'}")
        self._ensure_timer()

    def _app_gone(self) -> bool:
        if self._app_pid and self._m.pid_alive(self._app_pid):
            return False
        exe = self._app_exe()
        return not (exe and self._m.app_pids(exe))

    def _follow_update_wait_app(self) -> None:
        if self._app_gone():
            self._closing = None
            self._emit(0, 1.0)
            self._start_update_setup()
            return
        waited = time.monotonic() - self._phase_started
        if waited > APP_QUIT_WAIT_S and self._closing is None:
            self.log("the app has not quit on its own: asking it")
            self._closing = _Closer(self, self._app_exe())
            self._closing.done.connect_to(self._on_update_closer_done)

    def _on_update_closer_done(self, closed: bool) -> None:
        if self._phase != "update-wait-app":
            return
        if closed or self._app_gone():
            self._closing = None
            self._emit(0, 1.0)
            self._start_update_setup()
            return
        self._fail(Failure(
            step=0, headline="The update didn’t finish.",
            body=f"{self._flavor.short_name} didn't close, so nothing was changed.",
            log_path=self._log_path, previous_intact=True))

    def _start_update_setup(self) -> None:
        record = self._install_record(refresh=True)
        if record is None:
            self.log("update: the install record is gone: nothing started")
            self._fail(Failure(
                step=1, headline="The update didn’t finish.",
                body=f"Couldn't find where {self._flavor.short_name} is installed, "
                     f"so nothing was changed.",
                log_path=self._log_path, previous_intact=True))
            return
        if not self._new_run_dir("update", setup_run=True, all_users=record.all_users):
            self._no_run_dir(1, "The update didn’t finish.",
                             "No private folder could be made for Setup, so nothing was changed.")
            return
        args = ["/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART",
                "/ALLUSERS" if record.all_users else "/CURRENTUSER",
                f"/DIR={record.directory}"]
        args += self._run_args()
        if self._test_fail_at >= 0:
            args.append(f"/RCTESTFAIL={self._test_fail_at}")
        if not self._hold_setup():
            self._fail(Failure(
                step=1, headline="The update didn’t finish.",
                body="The update file changed after it was checked, so nothing was changed.",
                detail=self._setup, log_path=self._log_path, previous_intact=True))
            return
        self._emit(1, 0.0)
        if not self._start_setup(args):
            self._fail(Failure(
                step=1, headline="The update didn’t finish.",
                body="Windows didn't start Setup, so nothing was changed.",
                detail=self._setup, log_path=self._log_path, previous_intact=True))
            return
        self._set_phase("update-setup")

    def _follow_update_setup(self) -> None:
        s = self._state
        if s.installed or s.step >= INSTALL_STEP_SHORTCUTS:
            fraction = 0.97
        elif s.step == INSTALL_STEP_COPY:
            fraction = 0.05 + 0.9 * s.permille / 1000.0
        else:
            fraction = 0.02
        self._emit(1, fraction)
        self._follow_setup()

    def _update_setup_exited(self, code: int) -> None:
        s = self._state
        if code == P.SETUP_OK and s.installed:
            self._emit(1, 1.0)
            self._start_reopen()
            return
        if not s.hello and code == P.SETUP_NO_RUN_DIR:
            self._setup_had_no_run_dir(1, "The update didn’t finish.", "Nothing was changed.")
            return
        if not s.hello and code == P.SETUP_CANCELLED_BEFORE_INSTALL:
            self._fail(Failure(
                step=1, headline="The update didn’t finish.",
                body="Windows asked for permission and it wasn't given, so nothing was changed.",
                log_path=self._details_log(), previous_intact=True))
            return
        error_code, message = read_setup_error(self._read_log())
        intact = previous_intact(s, True)
        if intact:
            body = ("Your previous version is back. Nothing was lost." if s.backup == "ok"
                    else "Nothing was changed.")
        else:
            body = f"Run the installer again to repair {self._flavor.short_name}."
        detail = message
        if error_code:
            detail = f"{message} · {hresult(error_code)}" if message else hresult(error_code)
        self._fail(Failure(step=1, headline="The update didn’t finish.", body=body,
                           detail=detail, log_path=self._details_log(), previous_intact=intact))

    def _start_reopen(self) -> None:
        self._emit(2, INDETERMINATE)
        self._reopen_launched = self.open_app()
        self._set_phase("update-reopen")

    def _follow_update_reopen(self) -> None:
        exe = self._app_exe()
        pids = self._m.app_pids(exe) if exe else []
        if pids and self._m.has_visible_window(pids):
            self._emit(2, 1.0)
            self._finish()
            return
        waited = time.monotonic() - self._phase_started
        if waited < REOPEN_WAIT_S and (pids or waited < 15.0):
            return
        if pids:
            # Running, but no window yet (an administrator prompt, perhaps):
            # the update is done either way.
            self.log("the app is running but its window is not up yet: done anyway")
            self._finish()
            return
        self._fail(Failure(
            step=2, headline=f"Couldn’t reopen {self._flavor.short_name}.",
            body=f"The update is installed. Open {self._flavor.short_name} from the Start Menu.",
            log_path=self._log_path, previous_intact=False))

    # Glow-up ----------------------------------------------------------------

    def glow_update(self, wait_for_app: bool = False) -> None:
        self._cancel_asked = False
        self._upgrade = True
        self._last_failure = None
        self._step_sent = (-1, -2.0)
        self._glow = _GlowRun()
        record = self._install_record(refresh=True)
        self._started = time.monotonic()
        self._closing = None
        self.log(f"glowup {self.previous_version() or (record.version if record else '?')} -> "
                 f"{self._flavor.version}; install "
                 f"{record.directory if record else 'not found'}"
                 f"{'; waiting for the app to quit' if wait_for_app else ''}")
        if wait_for_app:
            self._write_ready(P.READY_UP)       # the app quits once it reads this
            self._emit(GLOWUP_CLOSING, INDETERMINATE)
            self._set_phase("glow-wait-app")
            self._ensure_timer()
            return
        self._emit(GLOWUP_CLOSING, 1.0)
        self._start_glow_setup()

    def _follow_glow_wait_app(self) -> None:
        if self._app_gone():
            self._closing = None
            self._emit(GLOWUP_CLOSING, 1.0)
            self._start_glow_setup()
            return
        waited = time.monotonic() - self._phase_started
        if waited > APP_QUIT_WAIT_S and self._closing is None:
            self.log("the app has not quit on its own: asking it")
            self._closing = _Closer(self, self._app_exe())
            self._closing.done.connect_to(self._on_glow_closer_done)

    def _on_glow_closer_done(self, closed: bool) -> None:
        if self._phase != "glow-wait-app":
            return
        self._closing = None
        if closed or self._app_gone():
            self._emit(GLOWUP_CLOSING, 1.0)
            self._start_glow_setup()
            return
        self._fail(Failure(
            step=GLOWUP_CLOSING, headline="The update didn’t finish.",
            body=f"{self._flavor.short_name} didn't close, so nothing was changed.",
            log_path=self._log_path, previous_intact=True))

    def _start_glow_setup(self) -> None:
        record = self._install_record(refresh=True)
        if record is None:
            # The window never offers this; the Updater never installs fresh.
            self._fail(Failure(
                step=GLOWUP_UNPACKING, headline="The update didn’t finish.",
                body=f"{self._flavor.short_name} isn't installed on this PC.",
                log_path=self._log_path, previous_intact=True))
            return
        if not self._new_run_dir("glowup", setup_run=True, all_users=record.all_users):
            self._no_run_dir(GLOWUP_UNPACKING, "The update didn’t finish.",
                             "No private folder could be made for Setup, so nothing was changed.")
            return
        args = ["/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART",
                "/ALLUSERS" if record.all_users else "/CURRENTUSER", f"/DIR={record.directory}"]
        args += self._run_args()
        if self._test_fail_at >= 0:
            args.append(f"/RCTESTFAIL={self._test_fail_at}")
        self._glow.directory = record.directory
        self._emit(GLOWUP_UNPACKING, INDETERMINATE)
        if not self._start_setup(args):
            self._fail(Failure(
                step=GLOWUP_UNPACKING, headline="The update didn’t finish.",
                body="Windows didn't start Setup, so nothing was changed.",
                detail=self._setup, log_path=self._log_path, previous_intact=True))
            return
        self._glow.setup_started = time.monotonic()
        self._set_phase("glow-setup")
        self._ensure_timer()

    def _glow_emit(self, step: int, fraction: float) -> None:
        before = self._step_sent
        self._emit(step, fraction)
        if self._step_sent != before:
            self._glow.moved(step, fraction, self._state.hello)

    def _follow_glow_setup(self) -> None:
        for line in self._reader.read() if self._reader else []:
            self._state.apply(line)
        s = self._state
        g = self._glow
        if s.hello:
            g.working()
        if (self._test_cancel_at >= 0 and not self._cancel_asked and s.step == INSTALL_STEP_COPY
                and s.permille >= self._test_cancel_at and self.can_cancel()):
            self.log(f"test: stopping the update at {s.permille}")
            self.cancel()
        if s.backup == "ok" and g.old_files < 0:
            g.old_files = max(1, self._m.count_files(s.backup_dir))
        if s.installed or s.step >= INSTALL_STEP_SHORTCUTS:
            if g.copy_done <= 0.0:
                g.copy_done = time.monotonic()
            self._glow_emit(GLOWUP_INSTALLING, 1.0 if s.installed else self._glow_cleared())
        elif s.step == INSTALL_STEP_COPY:
            self._glow_emit(GLOWUP_UNPACKING, s.permille / 1000.0)
        else:
            self._glow_emit(GLOWUP_UNPACKING, INDETERMINATE)
        code = self._proc.poll() if self._proc is not None else 0
        if code is None:
            if (self._cancel_asked and
                    time.monotonic() - self._phase_started > SETUP_CANCEL_GRACE_S):
                self.log("setup did not stop in time")
            return
        for line in self._reader.read() if self._reader else []:
            self._state.apply(line)
        self.log(f"setup exited with {code}; {self._summary()}")
        self._glow_setup_exited(code)

    def _glow_cleared(self) -> float:
        """Phase 5: the old version's files going (RcDropBackup renames the
        backup to <app>.removing, then deletes it)."""
        g = self._glow
        if g.old_files <= 0 or not g.directory:
            return INDETERMINATE
        backup = self._state.backup_dir or (g.directory + P.BACKUP_SUFFIX)
        left = self._m.count_files(g.directory + P.TRASH_SUFFIX) + self._m.count_files(backup)
        return max(0.0, min(0.99, 1.0 - left / g.old_files))

    def _glow_setup_exited(self, code: int) -> None:
        s = self._state
        self.log("glowup run: " + self._glow.summary(time.monotonic()))
        if code == P.SETUP_OK and s.installed:
            # A cancel that lost the race to the last file ends here too: the
            # update is in, and Done is true.
            self._glow_emit(GLOWUP_INSTALLING, 1.0)
            self._finish()
            return
        if not s.hello and code == P.SETUP_NO_RUN_DIR:
            self._setup_had_no_run_dir(GLOWUP_UNPACKING, "The update didn’t finish.",
                                       "Nothing was changed.")
            return
        if not s.hello and code == P.SETUP_CANCELLED_BEFORE_INSTALL:
            self.log("setup never started its install: the administrator prompt was declined")
            self._cancelled()
            return
        intact = previous_intact(s, True)
        if self._cancel_asked and (s.cancelled or not s.installed) and intact:
            self._cancelled()
            return
        error_code, message = read_setup_error(self._read_log())
        detail = message
        if error_code:
            detail = f"{message} · {hresult(error_code)}" if message else hresult(error_code)
        step = GLOWUP_INSTALLING if s.step >= INSTALL_STEP_SHORTCUTS else GLOWUP_UNPACKING
        self._fail(Failure(step=step, headline="The update didn’t finish.",
                           body=("Nothing was changed." if intact and s.backup != "ok" else
                                 "Your previous version is back. Nothing was lost." if intact
                                 else f"Run the updater again to repair {self._flavor.short_name}."),
                           detail=detail, log_path=self._details_log(), previous_intact=intact))

    # Uninstall --------------------------------------------------------------

    def uninstall(self, remove_user_data: bool) -> None:
        self._wipe = bool(remove_user_data)
        self._user_data_left = False
        self._user_data_absent = False
        self._cancel_asked = False
        self._started = time.monotonic()
        self._emit(0, INDETERMINATE)
        self._set_phase("remove-close")
        if self.app_running():
            self._closing = _Closer(self, self._app_exe())
            self._closing.done.connect_to(self._on_remove_closer_done)
        self._ensure_timer()

    def _on_remove_closer_done(self, closed: bool) -> None:
        self._closing = None
        if not closed:
            self._fail(Failure(
                step=0, headline="Couldn’t close the app.",
                body=f"{self._flavor.short_name} is still running, so nothing was removed.",
                log_path=self._log_path))

    def _uninstaller(self) -> str:
        if self._uninstaller_arg:
            return self._uninstaller_arg
        record = self._install_record()
        if record and record.uninstaller:
            return record.uninstaller
        return ntpath.join(self._app_dir(), "unins000.exe")

    def _follow_remove_close(self) -> None:
        if self._closing is not None:
            return
        uninstaller = self._uninstaller()
        # The uninstaller that handed over to this window may still be
        # exiting: the silent one cannot delete a running unins000.exe.
        waited = time.monotonic() - self._phase_started
        if not self._m.file_free(uninstaller) and waited < UNINSTALLER_FREE_WAIT_S:
            return
        self._emit(0, 1.0)
        if not self._new_run_dir("uninstall", setup_run=True,
                                 all_users=self._elevated or self._uninstall_all_users):
            self._no_run_dir(1, "Couldn’t remove the files.",
                             "No private folder could be made for the uninstaller. "
                             f"{self._flavor.short_name} is still installed.")
            return
        directory = self._app_dir()
        self._files_total = max(1, self._m.count_files(directory)) if directory else 1
        # Like Setup, the elevated uninstaller creates its own progress
        # folder from the run id and never receives a /LOG path.
        args = ["/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"] + self._run_args()
        self.log("uninstaller: " + P.command_line(uninstaller, args))
        try:
            self._proc = self._m.start(uninstaller, args)
        except OSError as error:
            self._fail(Failure(
                step=1, headline="Couldn’t remove the files.",
                body=f"Windows didn't start the uninstaller. {self._flavor.short_name} is still installed.",
                detail=f"{error}", log_path=self._log_path))
            return
        self._emit(1, 0.0)
        self._set_phase("remove-files")

    def _follow_remove_files(self) -> None:
        for line in self._reader.read() if self._reader else []:
            self._state.apply(line)
        directory = self._app_dir()
        if directory:
            left = self._m.count_files(directory)
            self._emit(1, min(0.98, max(0.0, 1.0 - left / self._files_total)))
        code = self._proc.poll()
        if code is None:
            return
        for line in self._reader.read() if self._reader else []:
            self._state.apply(line)
        self.log(f"uninstaller exited with {code}; {self._summary()}")
        if code != 0:
            declined = not self._state.hello
            error_code, message = read_setup_error(self._read_log())
            self._fail(Failure(
                step=1, headline="Couldn’t remove the files.",
                body=("Windows asked for permission and it wasn't given. "
                      if declined else "The uninstaller stopped with an error. ")
                + f"{self._flavor.short_name} is still installed.",
                detail=(f"{message} · {hresult(error_code)}" if error_code else message),
                log_path=self._details_log()))
            return
        self._emit(1, 1.0)
        self._emit(2, 0.0)
        self._set_phase("remove-shortcuts")

    def _follow_remove_shortcuts(self) -> None:
        # A short dwell per step so each toon visibly leaves.
        if time.monotonic() - self._phase_started < STEP_DWELL_S:
            return
        all_users = self._uninstall_all_users
        if self._elevated and not all_users:
            # The player's shell folders can be redirected through HKCU.
            # Inno already removed the shortcuts it installed.
            self.log("skipping per-user shortcut cleanup while elevated")
        else:
            for path in self._m.shortcut_paths(self._flavor.app_name, all_users):
                if path.lower().endswith(".lnk"):
                    self._m.remove_file(path)
                else:
                    self._m.remove_dir_if_empty(path)
        self._emit(2, 1.0)
        self._emit(3, 0.0)
        self._set_phase("remove-cleanup")

    def _follow_remove_cleanup(self) -> None:
        if time.monotonic() - self._phase_started < STEP_DWELL_S:
            return
        all_users = self._uninstall_all_users
        directory = self._app_dir()
        if directory:
            for leftover in (directory + P.BACKUP_SUFFIX, directory + P.TRASH_SUFFIX):
                self._m.remove_tree(leftover)
            self._m.remove_dir_if_empty(directory)
        self._m.delete_empty_app_key(self._flavor.app_name, all_users)
        if self._wipe and self._elevated:
            self._hand_over_user_data()
            return
        if self._wipe:
            config = self._config_dir()
            self.log(f"removing the user data in {config}")
            self._user_data_absent = not os.path.isdir(config)
            if not self._user_data_absent and not self._m.remove_tree(config):
                self._user_data_not_all_removed(config)
                return
        self._remove_done()

    def _remove_done(self) -> None:
        self._emit(3, 1.0)
        self._record_read = False
        self._finish()

    def _user_data_not_all_removed(self, detail: str) -> None:
        # The helper’s folder is for display only. Other uninstall errors
        # keep their diagnostics in the protected log.
        self._fail(Failure(
            step=3, headline="Couldn’t clean up.",
            body=f"{self._flavor.short_name} is removed, but some of your settings "
                 "couldn't be deleted.",
            detail=detail, log_path=self._details_log()), private_detail=self._elevated)

    def _hand_over_user_data(self) -> None:
        """An elevated window deletes no user data itself: the folder is
        named by the player's environment, which any program of theirs can
        set. It starts this program again at the player's level (the
        game-start door), which works the folder out there and removes it.
        If the door refuses, we do not know which folder it would use."""
        self._helper_display = ""
        argv = self._m.helper_argv() + [
            "--mode", "remove-settings", "--config-dir-name", self._flavor.config_dir_name]
        try:
            self._helper = self._m.start_as_player(argv, cwd=self._self_dir)
        except Exception as error:  # noqa: BLE001 (GameStartRefused, or any failure)
            self._helper = None
            self._leave_user_data(f"the player's level could not be reached ({error})")
            return
        self.log(f"removing the user data at the player's level (pid "
                 f"{getattr(self._helper, 'pid', '?')})")
        self._set_phase("remove-settings")

    def _follow_remove_settings(self) -> None:
        helper = self._helper
        code = helper.poll()
        if code is None:
            if time.monotonic() - self._phase_started < SETTINGS_HELPER_WAIT_S:
                return
            try:
                helper.kill()
            except Exception:  # noqa: BLE001
                pass
            self._helper = None
            self._leave_user_data(f"the removal did not end in {int(SETTINGS_HELPER_WAIT_S)} s")
            return
        self._helper = None
        if code in (REMOVED_OK, REMOVED_NOTHING_THERE, REMOVED_SOME_LEFT):
            self._helper_display = _helper_location(
                getattr(helper, "profile_fields", {}), self._flavor.config_dir_name)
        if code in (REMOVED_OK, REMOVED_NOTHING_THERE):
            self._user_data_absent = code == REMOVED_NOTHING_THERE
            result = "no user data found" if self._user_data_absent else "user data removed"
            self.log(f"{result} at the player's level (exit {code})")
            self._remove_done()
        elif code == REMOVED_SOME_LEFT:
            self.log("user data: some of it could not be removed at the player's level")
            self._user_data_not_all_removed(self.config_dir_display())
        elif code == REMOVED_REFUSED:
            self._leave_user_data("the player's level is administrator here (UAC off?)")
        else:
            self._leave_user_data(f"the removal ended with {code}")

    def _leave_user_data(self, why: str) -> None:
        self.log(f"user data not removed: {why}")
        self._user_data_left = True
        self._remove_done()

    # Open ---------------------------------------------------------------------

    def open_app(self) -> bool:
        exe = ntpath.join(self._app_dir_now(), P.APP_EXE)
        ok = self._m.launch_app(exe)
        self.log(f"open {exe}: {'started' if ok else 'did not start'}")
        return ok

    def _app_dir_now(self) -> str:
        record = self._install_record(refresh=True)
        if record is not None:
            return record.directory
        if self._options is not None:
            return self._options.directory
        return self._app_dir()

    def open_uninstaller(self) -> bool:
        record = self._install_record(refresh=True)
        if record is None or not record.uninstaller:
            return False
        try:
            self._m.start(record.uninstaller, [])
        except OSError as error:
            self.log(f"could not open the uninstaller: {error}")
            return False
        return True

    # ── The clock ──────────────────────────────────────────────────────────

    def _tick(self) -> None:
        try:
            if self._closing is not None:
                self._closing.tick()
            phase = self._phase
            if phase == "setup":
                self._follow_setup()
            elif phase == "undo":
                self._follow_undo()
            elif phase == "config":
                self._follow_config()
            elif phase == "update-wait-app":
                self._follow_update_wait_app()
            elif phase == "update-setup":
                self._follow_update_setup()
            elif phase == "update-reopen":
                self._follow_update_reopen()
            elif phase == "glow-wait-app":
                self._follow_glow_wait_app()
            elif phase == "glow-setup":
                self._follow_glow_setup()
            elif phase == "remove-close":
                self._follow_remove_close()
            elif phase == "remove-files":
                self._follow_remove_files()
            elif phase == "remove-shortcuts":
                self._follow_remove_shortcuts()
            elif phase == "remove-cleanup":
                self._follow_remove_cleanup()
            elif phase == "remove-settings":
                self._follow_remove_settings()
            elif self._closing is None:
                self._timer.stop()
        except Exception as error:  # noqa: BLE001 (a bug must not freeze the window)
            import traceback
            self.log(f"engine error: {error}\n{traceback.format_exc()}")
            self._fail(Failure(
                step=max(0, self._step_sent[0]), headline="Something went wrong.",
                body="The installer hit an unexpected error.", detail=str(error),
                log_path=self._log_path,
                previous_intact=previous_intact(self._state, self._upgrade)))


class _RunReader:
    """A run's progress lines. A Setup at the player's level appends them to
    the window's own file. A Setup that runs as administrator writes them
    only in a folder it made itself ({win}\\Temp\\ttmt-rollcall-run-<id>):
    that folder is read only after its location, owner and protected access
    list have been checked. From then on the window's own file is not read.
    Setup exits with P.SETUP_NO_RUN_DIR if the name is taken."""

    def __init__(self, machine: Machine, own: str, setup_dir: str, log):
        self._m = machine
        self._own = P.LineReader(own)
        self._setup_dir = setup_dir
        self._setup: P.LineReader | None = None
        self._refused = False
        self._log = log

    def read(self) -> list:
        if (self._setup is None and self._setup_dir and not self._refused
                and os.path.lexists(self._setup_dir)):
            if self._m.admin_made_dir(self._setup_dir):
                self._setup = P.LineReader(os.path.join(self._setup_dir, "progress.txt"))
                self._log(f"setup writes its progress in {self._setup_dir}")
            else:
                self._refused = True
                self._log(f"{self._setup_dir} failed the admin-only folder check: not read")
        if self._setup is not None:
            return self._setup.read()
        return self._own.read()


class _GlowRun:
    """What a Glow-up run measured: where the copy ends in time (the split
    the window uses, glowup.SPLIT) and the longest the progress stood still
    while Setup was working (from its hello line: before it, an
    administrator prompt may be waiting on the player)."""

    def __init__(self):
        self.directory = ""
        self.setup_started = 0.0
        self.copy_done = 0.0
        self.old_files = -1
        self._last_move = 0.0
        self._last_where = ""
        self.still = 0.0
        self.still_at = ""

    def working(self) -> None:
        """Setup said hello: from now on, the progress standing still counts."""
        if self._last_move <= 0.0:
            self._last_move = time.monotonic()
            self._last_where = "setup starting"

    def _gap(self, now: float, where: str) -> None:
        if self._last_move > 0.0 and now - self._last_move > self.still:
            self.still = now - self._last_move
            self.still_at = f"after {self._last_where}, until {where}"

    def moved(self, step: int, fraction: float, working: bool) -> None:
        if not working or fraction < 0.0:
            return
        now = time.monotonic()
        where = f"step {step} at {fraction:.3f}"
        self._gap(now, where)
        self._last_move = now
        self._last_where = where

    def summary(self, now: float) -> str:
        if self.setup_started <= 0.0:
            return "setup did not run"
        self._gap(now, "setup exited")
        total = max(0.001, now - self.setup_started)
        parts = [f"setup {total:.1f} s"]
        if self.copy_done > 0.0:
            copy = self.copy_done - self.setup_started
            parts.append(f"copy {copy:.1f} s, split={copy / total:.2f}")
        parts.append(f"longest-still={self.still:.1f} s"
                     + (f" ({self.still_at})" if self.still_at else ""))
        return ", ".join(parts)


class _Signal:
    """A one-shot callback (the closer lives inside the engine's tick)."""

    def __init__(self):
        self._slot = None

    def connect_to(self, slot) -> None:
        self._slot = slot

    def emit(self, value) -> None:
        if self._slot is not None:
            self._slot(value)


class _Closer:
    """Closes the running app politely, driven by the engine's tick: the quit
    request (versions with the single-copy messenger), then the Restart
    Manager (any version), never a kill."""

    def __init__(self, engine: InnoEngine, exe: str):
        self.engine = engine
        self.exe = exe
        self.done = _Signal()
        self._m = engine._m
        self._started = time.monotonic()
        self._stage = "ask"
        self._rm_thread: threading.Thread | None = None
        self._rm_result: list = []
        self._finished = False

    def _running(self) -> bool:
        return bool(self.exe and self._m.app_pids(self.exe))

    def tick(self) -> None:
        if self._finished:
            return
        if not self._running():
            self._end(True)
            return
        elapsed = time.monotonic() - self._started
        if self._stage == "ask":
            name = server_name(self._m.config_dir(self.engine._flavor.config_dir_name),
                               current_user())
            answered = self._m.ask_quit(name)
            self.engine.log(f"quit request to {name}: {'accepted' if answered else 'no answer'}")
            self._stage = "wait-ask" if answered else "rm"
            self._started = time.monotonic()
        elif self._stage == "wait-ask":
            if elapsed > APP_ASK_WAIT_S:
                self._stage = "rm"
        elif self._stage == "rm":
            self.engine.log("closing the app with the Restart Manager")
            self._rm_thread = threading.Thread(
                target=lambda: self._rm_result.append(self._m.restart_manager_close([self.exe])),
                daemon=True)
            self._rm_thread.start()
            self._stage = "wait-rm"
            self._started = time.monotonic()
        elif self._stage == "wait-rm":
            if elapsed > APP_RM_WAIT_S:
                self._end(False)

    def _end(self, closed: bool) -> None:
        self._finished = True
        self.done.emit(closed)


# ── The settings removal at the player's level ─────────────────────────────

def remove_settings_main(argv, *, machine: Machine | None = None) -> int:
    """``--mode remove-settings``: started by an elevated uninstall window
    through the game-start door. Works the settings folder out from this
    process's own environment (the player's: TTMT_CONFIG_DIR,
    XDG_CONFIG_HOME, else ~/.config) and removes it. Never as
    administrator. Exit: 0 removed, 3 some of it left, 4 nothing there,
    5 refused (this process is elevated: UAC off, or the door failed)."""
    parser = argparse.ArgumentParser(prog="rollcall-remove-settings", add_help=False)
    parser.add_argument("--config-dir-name", default="toontown_multitool")
    args, _unknown = parser.parse_known_args(list(argv))
    if machine is None:
        if sys.platform == "win32":
            from utils.rollcall.winplat import WindowsMachine
            machine = WindowsMachine()
        else:
            machine = Machine()
    if machine.elevated():
        print("[RollCall] remove-settings: runs as administrator: nothing removed", flush=True)
        return REMOVED_REFUSED
    path = machine.config_dir(args.config_dir_name)
    if not os.path.isdir(path):
        print(f"[RollCall] remove-settings: nothing at {path}", flush=True)
        return REMOVED_NOTHING_THERE
    ok = machine.remove_tree(path)
    print(f"[RollCall] remove-settings: {path} {'removed' if ok else 'not all removed'}",
          flush=True)
    return REMOVED_OK if ok else REMOVED_SOME_LEFT


# ── Building it from Setup's flags ─────────────────────────────────────────

def parse_args(argv) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="rollcall-engine", add_help=False)
    parser.add_argument("--setup", default="")
    parser.add_argument("--log", default="")
    parser.add_argument("--ready-file", default="")
    parser.add_argument("--app-name", default="ToonTown MultiTool")
    parser.add_argument("--app-version", default="vDEV")
    parser.add_argument("--build", type=int, default=0)
    parser.add_argument("--app-id", default="")
    parser.add_argument("--config-dir-name", default="toontown_multitool")
    parser.add_argument("--channel", default="stable")
    parser.add_argument("--payload-bytes", type=int, default=0)
    parser.add_argument("--app-pid", type=int, default=0)
    parser.add_argument("--from-version", default="")
    parser.add_argument("--uninstaller", default="")
    parser.add_argument("--uninstall-all-users", action="store_true")
    parser.add_argument("--app-dir", default="")
    parser.add_argument("--self-dir", default="")
    parser.add_argument("--sha256", default="")
    parser.add_argument("--test-fail-at", type=int, default=-1)
    parser.add_argument("--test-cancel-at", type=int, default=-1)
    args, unknown = parser.parse_known_args(list(argv))
    args.unknown = unknown
    return args


def build_engine(mode: str, argv, *, machine: Machine | None = None) -> Engine:
    args = parse_args(argv)
    flavor = Flavor(app_name=args.app_name, version=args.app_version, build=args.build,
                    app_id=args.app_id, config_dir_name=args.config_dir_name,
                    channel=args.channel, payload_bytes=max(0, args.payload_bytes))
    if machine is None:
        if sys.platform != "win32":
            raise RuntimeError("the Inno engine runs on Windows only (use --demo elsewhere)")
        from utils.rollcall.winplat import WindowsMachine
        machine = WindowsMachine()
    engine = InnoEngine(machine=machine, mode=mode, flavor=flavor, setup_path=args.setup,
                        ready_file=args.ready_file, app_pid=args.app_pid,
                        from_version=args.from_version, uninstaller=args.uninstaller,
                        uninstall_all_users=args.uninstall_all_users,
                        app_dir=args.app_dir, self_dir=args.self_dir, log_path=args.log,
                        test_fail_at=args.test_fail_at, test_cancel_at=args.test_cancel_at,
                        setup_sha256=args.sha256)
    if args.unknown:
        engine.log(f"engine ignored unknown flags: {args.unknown}")
    return engine
