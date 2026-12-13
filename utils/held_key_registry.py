"""Unified held-key registry used by the InputService to track keys the
user is currently holding, tagged by dispatch kind.

Replaces three previous disjoint sets in InputService (keys_held,
modifiers_held, action_held). A single container with a HoldKind
discriminator eliminates the bug class of forgetting to drain one bucket
on focus loss or shutdown.

See docs/superpowers/specs/2026-05-26-held-key-registry-design.md.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from enum import Enum, auto
from typing import Optional


class HoldKind(Enum):
    MOVEMENT = auto()
    MODIFIER = auto()
    ACTION = auto()


@dataclass(frozen=True)
class HeldKey:
    key: str
    kind: HoldKind
    pressed_at: float
    # The (window_id, keysym) pairs the keydown ACTUALLY delivered, recorded
    # at dispatch time. A keyup/drain that finds a non-None value replays
    # keyups to exactly these targets instead of re-translating the physical
    # key through the CURRENT keymap assignments — re-translation is what
    # stranded a synthesized key when the toon's keyset was switched mid-hold
    # (the new set no longer binds the physical key, so the keyup resolved to
    # nothing). None means "not recorded" (paths that never dispatch through
    # the movement router) and keeps the legacy re-translate dispatch.
    sends: Optional[tuple[tuple[str, str], ...]] = None
    # The window that had the focus at the keydown. It may have taken the
    # key natively (no recorded send), and its engine holds it all the same.
    focus: Optional[str] = None
    # Who owned each window of `sends` when its keydown went out: (window_id,
    # owner) pairs, the owner as the input backend's window_owner reads it
    # (a process id; 0 when it cannot tell; None when the window was already
    # gone). A keyup goes only to a window with the same owner: a window that
    # has closed, or whose id a new game's window has taken since (X11 hands
    # a freed id out again), never had this keydown.
    owners: tuple[tuple[str, Optional[int]], ...] = ()


class HeldKeyRegistry:
    def __init__(self) -> None:
        self._entries: dict[str, HeldKey] = {}

    def acquire(self, key: str, kind: HoldKind, pressed_at: float) -> bool:
        if key in self._entries:
            return False
        self._entries[key] = HeldKey(key=key, kind=kind, pressed_at=pressed_at)
        return True

    def record_sends(self, key: str, sends, focus: Optional[str] = None,
                     owners=None) -> None:
        """Attach the delivered (window_id, keysym) pairs to an existing
        entry, the window focused at the keydown, and each window's owner
        ({window_id: owner}, see HeldKey.owners). No-op when the key is not
        held (a dispatch raced a drain) — the drain already released
        everything the keydown sent."""
        entry = self._entries.get(key)
        if entry is None:
            return
        self._entries[key] = replace(entry, sends=tuple(sends),
                                     focus=None if focus is None else str(focus),
                                     owners=tuple((owners or {}).items()))

    def add_send(self, key: str, pair, owner: Optional[int] = 0) -> bool:
        """Record one more delivered (window_id, keysym) pair on a held key
        (a key pressed again in a window), so its keyup goes there too, and
        the window's owner then. False when the key is not held or the pair
        is already recorded."""
        entry = self._entries.get(key)
        if entry is None:
            return False
        sends = tuple(entry.sends or ())
        if tuple(pair) in sends:
            return False
        owners = dict(entry.owners)
        owners[str(pair[0])] = owner
        self._entries[key] = replace(entry, sends=sends + (tuple(pair),),
                                     owners=tuple(owners.items()))
        return True

    def remove_send(self, key: str, pair) -> bool:
        """Forget one delivered (window_id, keysym) pair of a held key (its
        key-up was sent on its own), and the window's owner once the window
        has no pair left. False when the key is not held or has no such pair."""
        entry = self._entries.get(key)
        if entry is None or entry.sends is None:
            return False
        pair = tuple(pair)
        sends = tuple(p for p in entry.sends if tuple(p) != pair)
        if len(sends) == len(entry.sends):
            return False
        win = str(pair[0])
        owners = entry.owners
        if not any(str(w) == win for w, _ in sends):
            owners = tuple((w, o) for w, o in entry.owners if str(w) != win)
        self._entries[key] = replace(entry, sends=sends, owners=owners)
        return True

    def get(self, key: str) -> Optional[HeldKey]:
        return self._entries.get(key)

    def entries(self) -> list[HeldKey]:
        return list(self._entries.values())

    def release(self, key: str) -> Optional[HeldKey]:
        return self._entries.pop(key, None)

    def contains(self, key: str) -> bool:
        return key in self._entries

    def keys_by_kind(self, kind: HoldKind) -> list[str]:
        return [k for k, e in self._entries.items() if e.kind == kind]

    def drain(self) -> list[HeldKey]:
        entries = list(self._entries.values())
        self._entries.clear()
        return entries

    def __len__(self) -> int:
        return len(self._entries)
