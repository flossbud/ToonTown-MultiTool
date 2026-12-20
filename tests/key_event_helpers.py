"""Tests' way to hand the router key events: every event says whether the
hook withheld its press (services/key_events). Say it in the test.

    put(q, "keydown", "w", withheld=True)    the hook took it from the window
    events(q, [("keydown", "w"), ...], withheld=False)
    mark(svc, "w", True)                     a press a test drives directly
"""
import queue
import time

from services import key_events


def put(q, kind, key, withheld):
    key_events.put_key(q, kind, key, withheld)


def events(q, items, withheld):
    """Queue (kind, key) pairs, all with one decision."""
    for kind, key in items:
        key_events.put_key(q, kind, key, withheld)


def mark(svc, key, withheld=True):
    """A press driven straight into the router (_fsm_handle_keydown,
    _send_logical_action_km) carries the hook's decision as a queued one
    would."""
    svc._press_marks[key] = bool(withheld)


def press_logical(svc, key, enabled, assignments, **kwargs):
    """Drive keymap delivery with a real press, as the router does."""
    from utils.held_key_registry import HoldKind
    press = svc.holds.get(key) or svc._begin_hold(key, HoldKind.MOVEMENT, time.monotonic())
    if press is None:  # Stop all
        return []
    return svc._send_logical_action_km("keydown", key, enabled, assignments, press=press, **kwargs)


def stand_in_hook(svc, key) -> bool:
    """What the hook a test's grabber stands for decides for a press now: a
    Windows/macOS hook (non-exclusive) its predicate; the X11 full grab
    every key while the grabs are in (_strict_ttr_active, which these tests
    set to say so). The X11 grabber's own reading is tested on its own
    (tests/test_withheld_press_delivery.py)."""
    g = getattr(svc, "_key_grabber", None)
    if g is not None and not getattr(g, "needs_focused_passthrough", True):
        return bool(svc._suppress_predicate(key))
    return bool(svc._strict_ttr_active())


class HookQueue(queue.Queue):
    """For router tests whose subject is not the hook: a (kind, key) item put
    without a decision is decided by stand_in_hook when the router takes it
    (a test queues its keys before the router starts, so that is when the
    hook would have seen them). Marked items pass unchanged. Bind the
    service with ``q.svc = svc`` (or pass it)."""

    def __init__(self, svc=None, maxsize=0):
        super().__init__(maxsize)
        self.svc = svc

    def _get(self):
        item = super()._get()
        if isinstance(item, tuple) and len(item) == 2 and item[0] in (
                "keydown", "keyup", "keyrepeat", "hotkey"):
            kind, key = item
            svc = self.svc
            name = key[0] if kind == "hotkey" else key
            withheld = bool(svc is not None and kind in ("keydown", "hotkey")
                            and stand_in_hook(svc, name))
            return (kind, key, withheld)
        return item


def bind(svc):
    """Bind the service's HookQueue (if it uses one) to the service, so the
    stand-in hook can decide its unmarked items. Returns svc."""
    try:
        q = svc.get_event_queue()
    except Exception:  # noqa: BLE001
        q = None
    if isinstance(q, HookQueue):
        q.svc = svc
    return svc


def record_chat_delivery(monkeypatch, svc):
    """Record actual deliveries after the ledger, including a tap's modifiers."""
    from types import SimpleNamespace
    sent = []

    def record(kind):
        def send(win, key, modifiers=None):
            sent.append((kind, win, key, modifiers))
            return True
        return send

    monkeypatch.delattr(svc, "_send_via_backend")
    monkeypatch.setattr(svc, "_apply_backend_setting", lambda: None)
    svc._xlib = SimpleNamespace(send_keydown=record("keydown"), send_keyup=record("keyup"),
                                send_key=record("key"))
    return sent
