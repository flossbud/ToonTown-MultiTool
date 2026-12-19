"""The protocol between Setup (packaging/windows/installer.iss) and Roll Call.

Standard library only: the running app imports this (through handoff.py)
to start the update window, and it must not drag Qt or anything else in.

Setup flags (Inno parses ``/NAME=value``; values cannot contain a double
quote, and a backslash before a quote is not an escape):

    /RCPROGRESS=<file>   a window-driven silent run: append events to <file>,
                         honour <file>.pause and <file>.cancel
    /RCMODE=update /RCPID=<pid> /RCFROM=<tag> /RCREADY=<file>
                         start the update window (the app passes these)
    /RCARGS=<text>       desktop-test builds only, limited switches as administrator
    /RCLOG=<file>        the window's log file (default %TEMP%\\ttmt-rollcall.log)
    /RCWIZARD            the stock wizard, never the window
    /RCTESTFAIL=<permille>
                         stop the file copy with an error at that point (tests)

Progress lines, one event per line, written only by Setup:

    hello <pid> <version> <build> <yes|no admin mode | uninstall>
    step <n>             0 unpacking, 1 copying files, 2 shortcuts and registry
    progress <permille>  file copy, 0..1000 of everything Setup installs
    backup ok <dir> | backup none
    heal <dir>           a backup left by an unfinished run is taken as this run's
    paused | resumed
    cancelled <where>    a stop the window asked for was honoured
    error <what> [...]   backup in-use | test-failure | restore
    restored <dir>       the previous version is back after a failed run
    installed            Setup's part is done (ssPostInstall)
    removing | removed   uninstaller
    end                  Setup is exiting
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field

# rollcall.exe exit codes (utils/rollcall/app.py); Setup passes them on.
EXIT_OK = 0
EXIT_FAILED = 1
EXIT_CANCELLED = 2
EXIT_NO_WINDOW = 3          # Setup falls back to its wizard (installer.iss RC_EXIT_NO_WINDOW)

# Inno Setup exit codes this protocol relies on (checked in Inno's source).
SETUP_OK = 0
# Setup ran as administrator and could not make its own run folder (the name
# was taken, or the id was missing): it wrote nothing and started nothing.
# installer.iss RC_EXIT_NO_RUN_DIR.
SETUP_NO_RUN_DIR = 70

# The admin-only folders an elevated process of ours makes under {win}\Temp
# (installer.iss RcMakeAdminOnlyDir, winplat.make_admin_only_dir): only
# SYSTEM and Administrators can change them, other users may read and run,
# and Administrators own them. Nothing is inherited from the parent.
ADMIN_ONLY_SDDL = "O:BAD:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)(A;OICI;0x1200a9;;;BU)"
RUN_DIR_PREFIX = "ttmt-rollcall-run-"     # + the run id: Setup's progress, or the window's run
LOG_DIR_PREFIX = "ttmt-rollcall-log-"     # + a unique part: the elevated window log
SETUP_CANCELLED_BEFORE_INSTALL = 2   # also: the UAC prompt was declined
SETUP_INSTALL_ABORTED = 5            # cancel, or a file error answered "Abort"

PAUSE_SUFFIX = ".pause"
CANCEL_SUFFIX = ".cancel"

READY_UP = "up"                 # the window is on screen (update: the app may quit)
READY_NO_WINDOW = "no-window"   # Setup could not show the update window

BACKUP_SUFFIX = ".previous-version"
TRASH_SUFFIX = ".removing"

APP_EXE = "ToonTownMultiTool.exe"


def quote_arg(arg: str) -> str:
    """One argument for Inno's command-line parser, which toggles on double
    quotes and knows no escapes. A trailing backslash is dropped from a
    quoted value (it would escape the closing quote for the C runtime)."""
    if '"' in arg:
        raise ValueError(f"a Setup argument cannot contain a double quote: {arg!r}")
    if arg and not any(ch.isspace() for ch in arg):
        return arg
    return '"' + arg.rstrip("\\") + '"'


def command_line(exe: str, args) -> str:
    return " ".join([quote_arg(exe)] + [quote_arg(a) for a in args])


# The uninstall window runs from a temp copy (installer.iss RcHandOverUninstall)
# and leaves a cleaner behind to remove it. The cleaner's last word goes to
# the window log.
CLEANER_TRIES = 60
TEMP_COPY_REMOVED = "temp copy removed"
TEMP_COPY_STILL_THERE = "temp copy still there"


def temp_copy_cleaner(directory: str, log_path: str = "", tries: int = CLEANER_TRIES,
                      system_dir: str = "") -> str:
    """The cmd.exe line that removes the window's temp copy. The window's own
    files stay locked until its process has fully exited, and that is after
    the cleaner starts, so the cleaner tries again every second, up to
    ``tries`` times, then appends what became of the folder to the log.
    "" when the folder's path cannot pass through cmd (a double quote, or a
    percent sign cmd would expand); no log line when the log's path cannot.

    cmd.exe and PING.EXE are named by their full path in ``system_dir``
    (GetSystemDirectoryW): by a bare name Windows would look in the working
    folder (the temp copy's parent, which any program of the player can
    write) before the system folder. "" without a usable ``system_dir``."""
    directory = directory.rstrip("\\")
    system_dir = system_dir.rstrip("\\")
    if not directory or any(ch in directory for ch in '"%'):
        return ""
    if not system_dir or any(ch in system_dir for ch in '"%'):
        return ""
    folder = f'"{directory}"'
    present = f'"{directory}\\"'          # if exist "dir\" : the folder, not a file
    ping = f'"{system_dir}\\PING.EXE"'
    wait = f"{ping} -n 2 127.0.0.1 >nul"   # one second; timeout.exe needs a console
    line = (f"{ping} -n 3 127.0.0.1 >nul & "
            f"(for /l %i in (1,1,{int(tries)}) do @if exist {present} "
            f"(rmdir /s /q {folder} 2>nul & if exist {present} {wait}))")
    if log_path and not any(ch in log_path for ch in '"%'):
        log = f'"{log_path}"'
        line += (f" & (if exist {present} "
                 f"(echo [RollCall] {TEMP_COPY_STILL_THERE} after {int(tries)} tries>>{log}) "
                 f"else (echo [RollCall] {TEMP_COPY_REMOVED}>>{log}))")
    # cmd /c drops the first and the last quote of the line and runs the rest.
    return f'"{system_dir}\\cmd.exe" /d /c "{line}"'


@dataclass
class RunState:
    """What the progress lines of one Setup run said so far."""

    hello: bool = False
    admin_mode: bool = False
    step: int = -1
    permille: int = 0
    backup: str = ""            # "" unknown | "none" | "ok"
    backup_dir: str = ""
    heal: bool = False          # {app} held half of an unfinished run
    paused: bool = False
    cancelled: bool = False
    restored: bool = False
    installed: bool = False
    removing: bool = False
    removed: bool = False
    ended: bool = False
    errors: list = field(default_factory=list)   # the words after "error"

    def apply(self, line: str) -> None:
        line = line.strip()
        if not line:
            return
        word, _, rest = line.partition(" ")
        if word == "hello":
            self.hello = True
            parts = rest.split()
            self.admin_mode = bool(parts) and parts[-1] == "yes"
        elif word == "step":
            try:
                self.step = max(self.step, int(rest.split()[0]))
            except (ValueError, IndexError):
                pass
        elif word == "progress":
            try:
                self.permille = max(0, min(1000, int(rest.split()[0])))
            except (ValueError, IndexError):
                pass
        elif word == "backup":
            kind, _, where = rest.partition(" ")
            self.backup = kind
            self.backup_dir = where
        elif word == "heal":
            self.heal = True
        elif word == "paused":
            self.paused = True
        elif word == "resumed":
            self.paused = False
        elif word == "cancelled":
            self.cancelled = True
        elif word == "restored":
            self.restored = True
        elif word == "installed":
            self.installed = True
        elif word == "removing":
            self.removing = True
        elif word == "removed":
            self.removed = True
        elif word == "end":
            self.ended = True
        elif word == "error":
            self.errors.append(rest)

    def has_error(self, prefix: str) -> bool:
        return any(e == prefix or e.startswith(prefix + " ") for e in self.errors)


class LineReader:
    """Reads the lines a file gained since the last call. Setup opens the
    file exclusively for each line it appends, so a read that collides with
    a write just returns nothing this time."""

    def __init__(self, path: str):
        self.path = path
        self._offset = 0
        self._partial = b""

    def read(self) -> list:
        try:
            with open(self.path, "rb") as fh:
                fh.seek(self._offset)
                data = fh.read()
        except OSError:
            return []
        if not data:
            return []
        self._offset += len(data)
        data = self._partial + data
        *complete, self._partial = data.split(b"\n")
        return [chunk.rstrip(b"\r").decode("utf-8", "replace") for chunk in complete]


def write_ready(path: str, word: str) -> bool:
    if not path:
        return False
    try:
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(word + "\n")
        return True
    except OSError:
        return False


def read_ready(path: str) -> str:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return fh.read().strip()
    except OSError:
        return ""


def touch(path: str) -> None:
    try:
        with open(path, "a", encoding="utf-8"):
            pass
    except OSError:
        pass


def remove(path: str) -> None:
    try:
        os.remove(path)
    except OSError:
        pass


class FileHold:
    """A file kept open for reading. On Windows (hold_file) it is opened with
    read sharing only, so nobody can write, rename, replace or delete it
    until close(); elsewhere it is a plain read handle."""

    def __init__(self, fh):
        self._fh = fh

    def sha256(self) -> str:
        """The file's SHA-256, read from the top through this handle."""
        import hashlib
        self._fh.seek(0)
        digest = hashlib.sha256()
        for block in iter(lambda: self._fh.read(1024 * 1024), b""):
            digest.update(block)
        return digest.hexdigest()

    def close(self) -> None:
        try:
            self._fh.close()
        except OSError:
            pass


def hold_file(path: str):
    """Open ``path`` so that what is checked through the handle is what gets
    started (FileHold); None if it cannot be opened.

    Windows: read sharing only. While the handle is open nobody can open the
    file to write, rename, replace or delete it (each needs write or delete
    access, which the sharing refuses), and starting it still works (image
    loading asks for read and execute). Python's own open() shares writing
    too, so the file is opened with CreateFileW here. Elsewhere: open()."""
    import sys
    if sys.platform != "win32":
        try:
            return FileHold(open(path, "rb"))
        except OSError:
            return None
    import ctypes
    import msvcrt
    from ctypes import wintypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateFileW.restype = wintypes.HANDLE
    k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD,
                                wintypes.HANDLE]
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    generic_read, file_share_read, open_existing, attribute_normal = (
        0x80000000, 0x1, 3, 0x80)
    handle = k32.CreateFileW(path, generic_read, file_share_read, None,
                             open_existing, attribute_normal, None)
    if not handle or handle == wintypes.HANDLE(-1).value:
        return None
    try:
        fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | getattr(os, "O_BINARY", 0))
    except OSError:
        k32.CloseHandle(handle)
        return None
    return FileHold(os.fdopen(fd, "rb"))
