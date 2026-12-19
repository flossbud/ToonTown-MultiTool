"""The router's key events: one way in, and the hook's decision on each.

Every key event the keyboard hook hands the router says whether the hook
WITHHELD that press from the window in front (no program got it natively,
so the router is its only delivery to the focused game) or let it through
(the window in front has it already, and the router must not send it there
again). The router never works this out again later from the grabs, the
focus or the chat gate as they are by then: the hook decided once, at the
key-down, and the press's repeats and key-up follow that decision
(InputService, I1).

    ("keydown" | "keyrepeat" | "keyup", key, withheld)
    ("hotkey", (key, first, fire), withheld)   a typeable hotkey chord

put_key / put_hotkey are the only producers' way in: an event without the
decision raises at the producer. read() is the router's way out: an item
without the decision is refused there too (a log line, nothing routed).
"""
from __future__ import annotations

import queue

KEY_KINDS = frozenset({"keydown", "keyrepeat", "keyup"})


def _check(withheld) -> bool:
    if not isinstance(withheld, bool):
        raise TypeError("a key event needs the hook's decision for that press "
                        f"(withheld True or False), got {withheld!r}")
    return withheld


def put_key(q, kind: str, key, withheld: bool, timeout=None) -> None:
    if kind not in KEY_KINDS:
        raise ValueError(f"not a key event kind: {kind!r}")
    item = (kind, key, _check(withheld))
    if timeout is None:
        q.put_nowait(item)
    else:
        q.put(item, timeout=timeout)


def put_hotkey(q, key, first: bool, fire, withheld: bool, timeout=None) -> None:
    item = ("hotkey", (key, first, fire), _check(withheld))
    if timeout is None:
        q.put_nowait(item)
    else:
        q.put(item, timeout=timeout)


def read(item):
    """(kind, key, withheld) for a well-formed event, else None."""
    if not isinstance(item, tuple) or len(item) != 3:
        return None
    kind, key, withheld = item
    if not isinstance(withheld, bool):
        return None
    if kind in KEY_KINDS:
        return item
    if kind == "hotkey" and isinstance(key, tuple) and len(key) == 3:
        return item
    return None


class ModifierBoundary:
    """A control marker in the same FIFO as the keys, never a key event.

    Each return to a game gets its own marker. Draining an older marker
    cannot open a later focus interval. If the queue is full, conservatively
    wait for an empty queue instead of blocking the focus handler.
    """

    def __init__(self):
        self.reached = False
        self.full = False

    def enqueue(self, q):
        try:
            q.put_nowait(self)
        except queue.Full:
            self.full = True


def take(q):
    """Drain any focus markers before returning the next item or raising Empty."""
    while True:
        item = q.get_nowait()
        if not isinstance(item, ModifierBoundary):
            return item
        item.reached = True


def discard(q):
    """Discard queued keys on refresh or shutdown, honoring focus markers."""
    if q is not None:
        while True:
            try:
                take(q)
            except queue.Empty:
                return
