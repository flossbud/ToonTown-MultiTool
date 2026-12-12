"""Open external URLs from a packaged build without poisoning the child env.

PyInstaller's onefile bootloader sets LD_LIBRARY_PATH (and LD_PRELOAD) to its
extraction dir so the bundled libs load. When Qt's QDesktopServices.openUrl
fork+execs xdg-open, the helper inherits those values and tries to load the
bundled libstdc++ / libQt6* against the system's KF6/Qt6 libs, which fails
with `GLIBCXX_*` and `Qt_*_PRIVATE_API` symbol errors. The link silently
no-ops.

PyInstaller saves the host values as `<VAR>_ORIG` siblings precisely so child
processes can be re-pointed at the host environment. This module restores
those before exec'ing xdg-open. Inside Flatpak we route through host_popen,
which already strips the same vars when proxying via flatpak-spawn.

On Windows and macOS Qt's openUrl works fine (no LD_* injection), so we
delegate there; except on Windows while MultiTool runs as administrator,
where a link or a file goes to the desktop shell and opens as the player
(through_desktop_shell; utils/game_start.py). Every place the app opens a
link or a file asks through_desktop_shell first.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys

from utils.host_spawn import host_popen, in_flatpak


_LD_VARS = ("LD_LIBRARY_PATH", "LD_PRELOAD")


def web_link(url) -> bool:
    """An absolute http(s) address with a host, written out encoded (no
    space, control character, quote, angle bracket, pipe, caret or
    backquote). The check for callers that mean a link: a
    file path or any other scheme handed to the shell's "open", or to
    webbrowser.open on Windows, would be run, not shown."""
    if not isinstance(url, str) or not url:
        return False
    if any(c.isspace() or ord(c) < 0x20 or ord(c) == 0x7F for c in url):
        return False
    # Characters an encoded address never holds and a shell line reads as
    # its own (the release-page openers hand the address on as it is).
    if any(c in '"<>|^`' for c in url):
        return False
    from urllib.parse import urlsplit
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    return parts.scheme.lower() in ("http", "https") and bool(parts.hostname)


def _clean_env() -> dict[str, str]:
    """Return a copy of os.environ with PyInstaller's LD_* overrides reverted.

    Only mutates the env when running from a frozen bundle. In dev mode the
    user's LD_LIBRARY_PATH (if any) is theirs to keep.
    """
    env = os.environ.copy()
    if not getattr(sys, "frozen", False):
        return env
    for var in _LD_VARS:
        orig_key = f"{var}_ORIG"
        if orig_key in env:
            env[var] = env[orig_key]
        else:
            env.pop(var, None)
        env.pop(orig_key, None)
    return env


def through_desktop_shell(target: str):
    """Windows, MultiTool elevated: hand ``target`` (a URL or a file path)
    to the desktop shell, which opens it as the player, and return whether
    it was handed over (False: it is not opened at all). None everywhere
    else: the caller opens it its usual way."""
    if sys.platform != "win32" or not target:
        return None
    from utils import game_start
    if not game_start.running_elevated():
        return None
    return game_start.open_as_desktop_user(target)


def open_file(path: str) -> bool:
    """Open a local file with the program the system has for it."""
    if not path:
        return False
    handed = through_desktop_shell(os.path.abspath(path))
    if handed is not None:
        return handed
    try:
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices
    except ImportError:
        return False
    return bool(QDesktopServices.openUrl(QUrl.fromLocalFile(path)))


def open_url(url: str) -> bool:
    """Open `url` in the user's default browser. Returns True on a successful spawn."""
    if not url:
        return False

    if sys.platform.startswith("linux"):
        try:
            if in_flatpak():
                host_popen(["xdg-open", url])
                return True
            xdg = shutil.which("xdg-open") or "xdg-open"
            subprocess.Popen(
                [xdg, url],
                env=_clean_env(),
                start_new_session=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return True
        except OSError:
            pass  # fall through to Qt as a last resort

    handed = through_desktop_shell(url)
    if handed is not None:
        return handed
    try:
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices
    except ImportError:
        return False
    return bool(QDesktopServices.openUrl(QUrl(url)))
