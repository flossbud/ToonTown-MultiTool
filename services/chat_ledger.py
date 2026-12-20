"""The chat gate's ledger: which game windows have a chat line open.

The game keeps a half-typed line when its window loses the focus ("still
open, text kept"), so the app's belief that a line is open is per window,
not one flag for the focused game. Rules (InputService owns the side
effects; this module only keeps the record):

- No close is ever sent to a window because the focus moved. The focus
  leaving a window leaves its entry, and the gate is in capture exactly
  when the focused window has an entry.
- A routed key never reaches a background window with an open entry: it
  would type into the line. That toon stands until its line closes.
  Key-ups always go through (a key-up types nothing, and a key-down that
  went out before the line opened must be released).
- An entry closes on Enter or Escape pressed while its window has the
  focus (its mirrors close with it), on a demote or the hands-off TTL
  there, and when its window is no longer listed. A background entry has
  no TTL. A window id that comes back on another process starts clean.

What an entry is (`how`):
  keyboard  the player opened it in the focused window (a chat chord, or a
            letter with chat by typing on)
  soft      the gate saw typing with no open it could see (a line the
            mouse opened); nothing was mirrored for it
  mirror    the app opened it by mirroring the source window's open
  typed     the app routed a letter to a TTR window with chat by typing on,
            which opens a line there

HOW AN ENTRY GOES STALE, the way out, and how long the toon stands:

1. The game closed the line itself (a zone change, a battle starting, a
   teleport: not known yet whether it does).
2. The player closed it with the mouse (not known yet whether a click
   elsewhere in the window closes it).
3. A close the app did not see: Enter or Escape pressed in the game while
   routing was suspended (the game gets its keys natively then). The
   service stopping is not one: the stop empties the ledger, and the start
   begins empty.

For all three the entry is wrong the same way: the app believes a line is
open that is not.
  - In a background window the toon stands (it gets no routed keys) until
    the player gives that window the focus. There is no timeout for it: a
    player who never looks at that window has a toon that never follows.
  - In the focused window the gate is in capture: the toon moves on its
    own keys (the game gets them natively), the others stand.
  - Ways out, with that window focused: Escape; a walk key held 0.75 s
    (the demote: the others are pressed at once); 15 s with no key that
    looks like chat (the TTL). An arrows player's Up or Down alone never
    demotes (they move the caret in a line): two arrows held together do.
  - Enter closes the entry too, but in a game whose line was already shut
    it opens a new line there.
  - From any window: the player's word, the strip menu's "Chat line open"
    (checked) or the "Chat line open / closed" hotkey (the focused
    window's; unbound by default). Nothing is sent to that window.
  - No stale entry needs the menu or the hotkey to get out: each ends by
    focusing its window and walking.
Every window with an entry shows an amber dot on its strip.

The reverse, a line the ledger does not know: after the app starts (the
ledger starts empty), and a line opened by a click (a whisper's reply)
with nothing typed yet. Routed keys type into those until the player
closes them or says the line is open (the menu, the hotkey), which records
a soft entry.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import Optional

KEYBOARD = "keyboard"
SOFT = "soft"
MIRROR = "mirror"
TYPED = "typed"
# The lines the app opened itself (it closes them when its service stops).
OURS = (MIRROR, TYPED)


@dataclass
class LineEntry:
    window: str
    since: float
    how: str
    source: Optional[str] = None    # MIRROR: the window whose line opened it
    soft: bool = False              # the gate reads it as CAPTURE_SOFT there
    owner: int = 0                  # the window's process at open (0: unread)
    said: bool = False              # a kept-out key has been logged for it


class ChatLedger:
    """Thread-safe: the router thread sends and records, the GUI thread
    moves the focus and reads it for the strips."""

    def __init__(self, on_change=None) -> None:
        self._lock = threading.Lock()
        self._entries: dict[str, LineEntry] = {}
        # Publish with each mutation, before the unlocked notification.
        # The sender can compare snapshots without taking a second lock.
        self.revision = 0
        # Called with no argument, outside the lock, after the set of
        # windows with a line open changed (the strips' amber dot). The
        # receiver reads windows() itself: two threads' calls may cross.
        self._on_change = on_change
        self._shown: frozenset = frozenset()

    def _changed(self) -> None:
        with self._lock:
            now = frozenset(self._entries)
            moved = now != self._shown
            self._shown = now
        if moved and self._on_change is not None:
            try:
                self._on_change()
            except Exception as e:  # noqa: BLE001
                print(f"[ChatLedger] change listener failed: {type(e).__name__}")

    def windows(self) -> frozenset:
        """The windows with a line open."""
        with self._lock:
            return frozenset(self._entries)

    def __len__(self) -> int:
        return len(self._entries)

    def __bool__(self) -> bool:
        return bool(self._entries)

    def open(self, window, how: str, now: float, *, source=None,
             soft: bool = False, owner: int = 0) -> Optional[LineEntry]:
        """Record a line open in ``window``. An entry already there is
        kept as it is (the line was open before): returns None then."""
        w = str(window)
        with self._lock:
            if w in self._entries:
                return None
            entry = LineEntry(w, now, how, str(source) if source is not None else None,
                              bool(soft), int(owner or 0))
            self._entries[w] = entry
            self.revision += 1
        self._changed()
        return entry

    def get(self, window) -> Optional[LineEntry]:
        if not self._entries:
            return None
        with self._lock:
            return self._entries.get(str(window))

    def is_open(self, window) -> bool:
        if not self._entries:
            return False
        with self._lock:
            return str(window) in self._entries

    def make_soft(self, window) -> None:
        """The line is the focused toon's alone now (a click in it ended
        the mirror)."""
        with self._lock:
            entry = self._entries.get(str(window))
            if entry is not None:
                self.revision += 1
                entry.soft = True
                if entry.how == KEYBOARD:
                    entry.how = SOFT

    def close(self, window) -> Optional[LineEntry]:
        with self._lock:
            entry = self._entries.pop(str(window), None)
            if entry is not None:
                self.revision += 1
        if entry is not None:
            self._changed()
        return entry

    def mirrors_of(self, source) -> list[str]:
        """The open lines the app mirrored from ``source``'s line."""
        if source is None:
            return []
        s = str(source)
        with self._lock:
            return [w for w, e in self._entries.items() if e.how == MIRROR and e.source == s]

    def close_mirrors_of(self, source) -> list[str]:
        if source is None:
            return []
        s = str(source)
        with self._lock:
            gone = [w for w, e in self._entries.items() if e.how == MIRROR and e.source == s]
            for w in gone:
                del self._entries[w]
            if gone:
                self.revision += 1
        if gone:
            self._changed()
        return gone

    def retain(self, listed) -> list[LineEntry]:
        """Drop the entries of windows no longer listed; returns them."""
        keep = {str(w) for w in listed}
        with self._lock:
            gone = [e for w, e in self._entries.items() if w not in keep]
            for e in gone:
                del self._entries[e.window]
            if gone:
                self.revision += 1
        if gone:
            self._changed()
        return gone

    def clear(self) -> list[LineEntry]:
        with self._lock:
            gone = list(self._entries.values())
            self._entries.clear()
            if gone:
                self.revision += 1
        if gone:
            self._changed()
        return gone

    def snapshot(self) -> dict:
        """{window: (how, source)} for status and logs."""
        with self._lock:
            return {w: (e.how, e.source) for w, e in self._entries.items()}
