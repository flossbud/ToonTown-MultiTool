"""A physical shortcut press can cross from one X11 connection to the other."""
from __future__ import annotations

import threading


class ShortcutHolds:
    """The two event workers share only these marks. Each reads its own display.

    A toggle can ungrab the keyboard before the key is released. Its next
    repeat then activates the passive shortcut, or its release goes straight
    to the game. In the latter case neither worker gets a KeyRelease. Check
    only those detached holds until a worker sees the key again or it is up.
    """

    def __init__(self):
        self._lock = threading.Lock()
        self._down = {}
        self._detached = {}

    def first_press(self, code: int) -> bool:
        with self._lock:
            first = code not in self._down
            self._down[code] = object()
            self._detached.pop(code, None)
            return first

    def detach(self, code=None) -> None:
        with self._lock:
            if code is None:
                self._detached.update(self._down)
            elif code in self._down:
                self._detached[code] = self._down[code]

    def release(self, code, is_down) -> None:
        with self._lock:
            mark = self._down.get(code)
        if mark is not None:
            self._check(code, mark, is_down)

    def check_detached(self, is_down) -> None:
        with self._lock:
            pending = tuple(self._detached.items())
        for code, mark in pending:
            self._check(code, mark, is_down)

    def _check(self, code, mark, is_down):
        # No X round trip under the lock. A press on the other connection
        # during the read replaces this mark and must survive an old answer.
        if not is_down(code):
            with self._lock:
                if self._down.get(code) is mark:
                    del self._down[code]
                    self._detached.pop(code, None)
