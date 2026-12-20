"""Env-gated diagnostic trace for the input / movement-grabber pipeline.

Request by setting TTMT_INPUT_TRACE=1 before launching the app. On macOS
only the player's explicit consent at startup enables it. One line per
event is appended to TTMT_INPUT_TRACE_FILE, by default input-trace.log in the
app's own folder (config_dir), each tagged with a millisecond timestamp.
Timing and routing lines can include events outside games. Only a successful
send to a listed game during active routing can name a key, including game
chat. Regular files on POSIX are made private (0600). The Logs page says
when tracing is enabled and where the file goes (on_line).
Completely inert when the env var is unset (the module-level flag
short-circuits) and never raises.

Never on in a process that runs as administrator, wherever the switch came
from (this start, the user's registry environment): its key hook sees keys
a normal program cannot, and the file is where a normal program said.

This exists to capture an actual runtime event trace at the grabber and
InputService boundaries when a bug cannot be reproduced from code alone.
"""
from __future__ import annotations

import os
import stat
import sys
import time
from pathlib import Path


def _runs_as_administrator() -> bool:
    """Windows: elevated, or a level that cannot be read."""
    if sys.platform != "win32":
        return False
    try:
        from utils.game_start import running_elevated
        return running_elevated()
    except Exception:                                       # noqa: BLE001
        return True


_switch = os.environ.get("TTMT_INPUT_TRACE", "").strip().casefold()
REQUESTED = _switch not in {"", "0", "false", "off", "no"} and not any(
    arg.startswith("--self-check") for arg in sys.argv[1:])
IGNORED = REQUESTED and _runs_as_administrator()
_pending = REQUESTED and sys.platform == "darwin"
ENABLED = REQUESTED and not (IGNORED or _pending)
IGNORED_LINE = ("[Elevation] key trace off: MultiTool runs as administrator "
                "(TTMT_INPUT_TRACE ignored)")
# Not /tmp: there every user of the machine could read the keys. Worked out
# at the first line, not at import (the config folder can change before).
_PATH = os.environ.get("TTMT_INPUT_TRACE_FILE") or ""
_mac_target = None
_warned = False
_made_private = False
_t0 = time.monotonic()


def confirm_on_start() -> None:
    """Ask once on the GUI thread, before any hook starts. The environment
    is writable by programs without the player's Input Monitoring grant."""
    global _pending, ENABLED
    if not _pending:
        return
    _pending = False
    try:
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QMessageBox
        box = QMessageBox()
        box.setWindowTitle("Key trace")
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.setText(f"A key trace was requested for this run. {_description()} Turn it on?")
        no = box.addButton("Keep it off", QMessageBox.ButtonRole.RejectRole)
        yes = box.addButton("Turn it on", QMessageBox.ButtonRole.AcceptRole)
        box.setDefaultButton(no)
        box.setEscapeButton(no)
        box.exec()
        ENABLED = yes is not None and box.clickedButton() is yes
    except Exception:
        ENABLED = False
    if not ENABLED:
        print("[Input] key trace requested by the environment, not turned on")


def path() -> str:
    """Resolve the Mac destination once, for both the prompt and the writer."""
    global _PATH, _mac_target
    if sys.platform == "darwin":
        if _mac_target is None:
            from utils.build_flavor import config_dir
            root = Path(config_dir()).resolve()
            target = root / "input-trace.log"
            if _PATH:
                try:
                    requested = Path(_PATH)
                    resolved = requested.resolve()
                    if (resolved == root or not resolved.is_relative_to(root)
                            or requested.is_symlink() or not str(resolved).isprintable()):
                        raise ValueError
                    target = resolved
                except (OSError, ValueError, RuntimeError):
                    print("[Input] TTMT_INPUT_TRACE_FILE ignored, using the default key trace")
            _mac_target = target
        return str(_mac_target)
    if not _PATH:
        from utils.build_flavor import config_dir
        _PATH = os.path.join(config_dir(), "input-trace.log")
    return _PATH


def _open_mac_trace(target: Path) -> int:
    """An approved name is not permission to follow a link substituted later.
    Open each directory relative to its checked parent, including config itself.
    A second link or a foreign owner also rules out chmod and append."""
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    parent = os.open(target.anchor, flags)
    try:
        for part in target.parent.parts[1:]:
            try:
                child = os.open(part, flags, dir_fd=parent)
            except FileNotFoundError:
                os.mkdir(part, 0o700, dir_fd=parent)
                child = os.open(part, flags, dir_fd=parent)
            os.close(parent)
            parent = child
        flags = os.O_WRONLY | os.O_APPEND | os.O_NOFOLLOW | os.O_NONBLOCK
        try:
            fd = os.open(target.name, flags | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=parent)
        except FileExistsError:
            info = os.stat(target.name, dir_fd=parent, follow_symlinks=False)
            if not stat.S_ISREG(info.st_mode):
                raise PermissionError
            fd = os.open(target.name, flags, dir_fd=parent)
    finally:
        os.close(parent)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1:
            raise PermissionError
        if stat.S_IMODE(info.st_mode) != 0o600:
            os.fchmod(fd, 0o600)
        return fd
    except BaseException:
        os.close(fd)
        raise


def _description() -> str:
    return ("It can record the names of keys MultiTool sends to your games, including keys "
            f"typed in game chat. It writes to {path()}.")


def on_line() -> str:
    """The line for the log and the Logs page while the trace is on."""
    return f"[Input] key trace on: {_description()}"


def trace(tag: str, msg: str) -> None:
    """Append one trace line. No-op unless TTMT_INPUT_TRACE is set."""
    global _made_private, _warned
    if not ENABLED:
        return
    try:
        line = f"{(time.monotonic() - _t0) * 1000:10.1f}ms [{tag}] {msg}\n"
        target = path()
        if sys.platform == "darwin":
            fd = _open_mac_trace(Path(target))
            try:
                os.write(fd, line.encode("utf-8", "replace"))
            finally:
                os.close(fd)
            return
        if not _made_private:
            folder = os.path.dirname(target)
            if folder:
                os.makedirs(folder, mode=0o700, exist_ok=True)
        flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT
        if os.name == "posix":
            # A rig may use a pipe. A missing or slow reader must not
            # stall the hook or the router.
            flags |= os.O_NONBLOCK
        fd = os.open(target, flags, 0o600)
        try:
            if os.name == "posix":
                # Check the opened file every time, even through a link
                # whose target changed after the first write.
                info = os.fstat(fd)
                regular = stat.S_ISREG(info.st_mode)
                if (regular or stat.S_ISFIFO(info.st_mode)) and info.st_uid != os.getuid():
                    raise PermissionError
                if regular and stat.S_IMODE(info.st_mode) != 0o600:
                    os.fchmod(fd, 0o600)
            _made_private = True
            os.write(fd, line.encode("utf-8", "replace"))
        finally:
            os.close(fd)
    except Exception:
        if not _warned:
            _warned = True
            try:
                print("[Input] cannot safely write the key trace for this run. "
                      "Some or all lines may be missing.")
            except Exception:
                pass
