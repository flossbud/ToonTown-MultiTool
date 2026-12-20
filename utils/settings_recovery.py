"""Keep partially readable player files available for recovery on first save."""

from __future__ import annotations

import json
import os
import shutil
import stat
import threading
from itertools import count


class SettingsRecovery:
    def __init__(self, path: str):
        self.path = path
        self.skipped = 0
        self._damaged = False
        self._reported = False
        self._copy = None
        self._lock = threading.Lock()

    def load(self, expected):
        try:
            with open(self.path, encoding="utf-8") as source:
                data = json.load(source)
            if isinstance(data, expected):
                return data
        except FileNotFoundError:
            return expected()
        except (OSError, ValueError, RecursionError):
            pass
        self._damaged = True
        return expected()

    def skipped_entries(self, number: int):
        if number:
            self.skipped = number
            self._damaged = True

    def take_notice(self):
        if self._reported or not self._damaged:
            return None
        self._reported = True
        name = os.path.basename(self.path)
        if not self.skipped:
            return f"MultiTool couldn't read {name}."
        entries = "entry" if self.skipped == 1 else "entries"
        return f"MultiTool skipped {self.skipped} unreadable {entries} in {name}."

    def before_save(self):
        """Raise on failure so the caller cannot truncate the only copy."""
        if not self._damaged:
            return
        with self._lock:
            if self._copy is not None:
                return
            if not stat.S_ISREG(os.lstat(self.path).st_mode):
                raise OSError("Can only back up a regular settings file")
            with open(self.path, "rb") as source:
                for n in count():
                    dest = self.path + ".damaged" + (f".{n}" if n else "")
                    try:
                        fd = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL
                                     | getattr(os, "O_BINARY", 0), 0o600)
                    except FileExistsError:
                        continue
                    try:
                        with os.fdopen(fd, "wb") as target:
                            shutil.copyfileobj(source, target)
                            target.flush()
                            os.fsync(target.fileno())
                    except OSError:
                        os.unlink(dest)
                        raise
                    self._copy = dest
                    return
