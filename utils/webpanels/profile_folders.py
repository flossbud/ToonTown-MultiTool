"""One disk profile per site, with a different path after each Disconnect.

Chromium can create missing directories *after* QWebEngineProfile destruction.
The old path belongs to those writers until process exit. Keep an empty file
in its place and its pending marker until the next start has swept it.
"""
from __future__ import annotations

import os
from pathlib import Path
import re
import secrets
import shutil
import stat
import time


def _marker(folder):
    return folder.with_name(folder.name + ".disconnect")


def _kind(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise OSError("unexpected profile link")
    if stat.S_ISDIR(info.st_mode):
        return "folder"
    if stat.S_ISREG(info.st_mode):
        return "file"
    raise OSError("unexpected profile file type")


def _erase(folder, *, block):
    # An open handle can prevent deletion on Windows. Keep the marker on
    # failure and refuse to use the site until cleanup can finish.
    for attempt in range(20):
        try:
            kind = _kind(folder)
            if kind == "folder":
                shutil.rmtree(folder)
            elif kind == "file" and not block:
                folder.unlink()
            if block and kind != "file":
                folder.touch(mode=0o600, exist_ok=False)
            return
        except OSError:
            if attempt == 19:
                raise
            time.sleep(0.05)


class ProfileFolders:
    """Shared by the GUI controllers in this process, including restarts."""

    def __init__(self):
        self._retired = set()
        self._pending = set()

    def _entries(self, root, sid):
        # Only the old fixed name and our own complete generated names.
        pattern = re.compile(re.escape(sid) + r"(?:\.[0-9a-f]{16})?(?:\.disconnect)?")
        try:
            names = os.listdir(root)
        except FileNotFoundError:
            return set()
        return {root / name.removesuffix(".disconnect") for name in names
                if pattern.fullmatch(name)}

    def disconnect(self, root, sid):
        self._pending.add((root, sid))
        for folder in self._entries(root, sid):
            if folder not in self._retired:
                # Persist the decision before the first destructive operation.
                marker = _marker(folder)
                if _kind(marker) is None:
                    marker.touch(mode=0o600, exist_ok=False)
                _erase(folder, block=folder.name != sid)
                self._retired.add(folder)
        self._pending.discard((root, sid))

    def sweep(self, root, sid):
        if (root, sid) in self._pending:
            self.disconnect(root, sid)
        active = []
        cleared = False
        for folder in self._entries(root, sid):
            if folder in self._retired:
                cleared = True
                continue
            marker = _marker(folder)
            if _kind(marker) is not None:
                _erase(folder, block=False)
                marker.unlink()
                cleared = True
            elif _kind(folder) == "folder":
                active.append(folder)
        return active, cleared

    def open(self, root: Path, sid: str):
        active, _ = self.sweep(root, sid)
        if len(active) > 1:
            raise OSError("ambiguous site profiles")
        legacy = root / sid
        if active and active[0] != legacy:
            return active[0]

        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        folder = root / (sid + "." + secrets.token_hex(8))
        if folder in self._retired or _kind(folder) or _kind(_marker(folder)):
            raise OSError("profile name is already in use")
        if active:
            legacy.rename(folder)
        else:
            folder.mkdir(mode=0o700)
        return folder
