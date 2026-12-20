"""Keep partially readable player files available for recovery on first save."""

from __future__ import annotations

import json
import os
import shutil
import stat
import threading
from itertools import count


_CATEGORIES = {
    "accounts.json": "accounts",
    "profiles.json": "profiles",
    "toon_customizations.json": "toon looks",
    "keymaps.json": "key sets",
    "settings.json": "settings",
}


class SettingsRecovery:
    def __init__(self, path: str):
        self.path = path
        self.skipped = 0
        self._damaged = False
        self._reported = False
        self._needs_copy = False
        self._lock = threading.Lock()

    def load(self, expected, *, default_factory=None):
        empty = default_factory or expected
        try:
            with open(self.path, encoding="utf-8") as source:
                data = json.load(source)
            if isinstance(data, expected):
                return data
        except FileNotFoundError:
            return empty()
        except (OSError, ValueError, RecursionError):
            pass
        self.mark_damaged()
        return empty()

    def mark_damaged(self):
        self._damaged = True
        self._needs_copy = True

    def skipped_entries(self, number: int):
        if number:
            self.skipped += number
            self.mark_damaged()

    def take_notice(self):
        if self._reported or not self._damaged:
            return None
        self._reported = True
        name = os.path.basename(self.path)
        category = _CATEGORIES.get(name, "data")
        if not self.skipped:
            return f"Your saved {category} couldn't be read ({name})."
        entries = "entry" if self.skipped == 1 else "entries"
        return (f"Some of your saved {category} couldn't be read "
                f"({self.skipped} {entries} in {name}).")

    def before_save(self):
        """Raise on failure so the caller cannot truncate the only copy."""
        if not self._damaged:
            return
        with self._lock:
            if not self._needs_copy:
                return
            try:
                if not stat.S_ISREG(os.lstat(self.path).st_mode):
                    raise OSError("Can only back up a regular settings file")
                source = open(self.path, "rb")
            except FileNotFoundError:
                # The original went away. The next file here will be the
                # player's new settings and must never become a damage copy.
                self._needs_copy = False
                return
            with source:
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
                    self._needs_copy = False
                    return
