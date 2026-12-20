"""Env-gated diagnostic trace for the input / movement-grabber pipeline.

Request by setting TTMT_INPUT_TRACE=1 before launching the app. On macOS
only the player's explicit consent at startup enables it. One line per
event is appended to TTMT_INPUT_TRACE_FILE, by default input-trace.log in the
app's own folder (config_dir), each tagged with a millisecond timestamp. The
lines name the keys pressed, so the file is made readable by this user alone
(0600), and the Logs page says the trace is on and where it goes (on_line).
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
import sys
import time


def _runs_as_administrator() -> bool:
    """Windows: elevated, or a level that cannot be read."""
    if sys.platform != "win32":
        return False
    try:
        from utils.game_start import running_elevated
        return running_elevated()
    except Exception:                                       # noqa: BLE001
        return True


REQUESTED = bool(os.environ.get("TTMT_INPUT_TRACE")) and not any(
    arg.startswith("--self-check") for arg in sys.argv[1:])
IGNORED = REQUESTED and _runs_as_administrator()
_pending = REQUESTED and sys.platform == "darwin"
ENABLED = REQUESTED and not (IGNORED or _pending)
IGNORED_LINE = ("[Elevation] key trace off: MultiTool runs as administrator "
                "(TTMT_INPUT_TRACE ignored)")
# Not /tmp: there every user of the machine could read the keys. Worked out
# at the first line, not at import (the config folder can change before).
_PATH = os.environ.get("TTMT_INPUT_TRACE_FILE") or ""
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
        box.setText("A key trace was requested for this run. It writes the keys "
                    f"you press in your games, by name, to {path()}. Turn it on?")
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
    """Where the trace goes."""
    global _PATH
    if not _PATH:
        from utils.build_flavor import config_dir
        _PATH = os.path.join(config_dir(), "input-trace.log")
    return _PATH


def on_line() -> str:
    """The line for the log and the Logs page while the trace is on."""
    return f"[Input] key trace on: every key you press is written by name to {path()}"


def trace(tag: str, msg: str) -> None:
    """Append one trace line. No-op unless TTMT_INPUT_TRACE is set."""
    global _made_private
    if not ENABLED:
        return
    try:
        line = f"{(time.monotonic() - _t0) * 1000:10.1f}ms [{tag}] {msg}\n"
        target = path()
        if not _made_private:
            folder = os.path.dirname(target)
            if folder:
                os.makedirs(folder, mode=0o700, exist_ok=True)
        fd = os.open(target, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        try:
            if not _made_private:
                # A file left by an older version may be readable by all.
                if os.name == "posix" and os.fstat(fd).st_uid == os.getuid():
                    os.fchmod(fd, 0o600)
                _made_private = True
            os.write(fd, line.encode("utf-8", "replace"))
        finally:
            os.close(fd)
    except Exception:
        pass
