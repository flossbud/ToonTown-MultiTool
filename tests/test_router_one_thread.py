"""One router thread at a time.

ToonSession.refresh stops the router without waiting and starts it again.
start() set `running` back to True at once, and the old thread reads only
`running`, at the top of its loop: an old thread in the middle of a pass
then never saw the stop and went on beside the new one, two threads taking
keys from one queue, and the old one's exit (it lets go of every held key)
could come after the new one had begun. A router now waits for the one
before it to end before its first pass, and a router that a newer start
replaced leaves at its next turn.
"""
import queue
import threading
import time

from services.input_service import InputService


class _WM:
    ttr_window_ids = []

    def get_active_window(self):
        return None

    def get_window_ids(self):
        return []

    def assign_windows(self):
        pass


class _Probe:
    """A service whose passes record their thread and can be held up."""

    def __init__(self, monkeypatch):
        self.svc = InputService(window_manager=_WM(),
                                get_enabled_toons=lambda: [False] * 4,
                                get_movement_modes=lambda: ["Default"] * 4,
                                get_event_queue_func=queue.Queue)
        self.passes = []                      # (time, thread ident)
        self.order = []
        self.hold = threading.Event()
        self.hold.set()
        self.held = threading.Event()
        self.first = None
        monkeypatch.setattr(self.svc, "_apply_backend_setting", lambda: None)
        monkeypatch.setattr(self.svc, "should_send_input", self._pass)
        real_release = self.svc.release_all_keys

        def release():
            self.order.append(("ended", threading.get_ident()))
            real_release()
        monkeypatch.setattr(self.svc, "release_all_keys", release)

    def _pass(self):
        me = threading.get_ident()
        if not self.passes or self.passes[-1][1] != me:
            self.order.append(("pass", me))
        self.passes.append((time.monotonic(), me))
        if me == self.first and not self.hold.is_set():
            self.held.set()
            self.hold.wait(10)
        return False                          # the cleanup branch: no backend needed

    def start_and_hold_the_first(self):
        self.svc.start()
        self.first = self.svc.thread.ident
        self.hold.clear()
        assert self.held.wait(2), "the first router never entered a pass"

    def routers_in(self, seconds):
        since = time.monotonic()
        time.sleep(seconds)
        return {t for at, t in list(self.passes) if at >= since}

    def done(self):
        self.hold.set()
        self.svc.stop(wait=True)


def test_after_a_refresh_one_router_takes_the_keys(monkeypatch):
    p = _Probe(monkeypatch)
    try:
        p.start_and_hold_the_first()
        p.svc.stop()                          # ToonSession.refresh: no wait
        p.svc.start()
        p.hold.set()                          # the old pass goes on
        routers = p.routers_in(0.3)
        assert len(routers) == 1, f"{len(routers)} router threads took passes"
        assert routers == {p.svc.thread.ident}
        assert not any(t.ident == p.first and t.is_alive() for t in threading.enumerate())
    finally:
        p.done()


def test_the_new_router_begins_after_the_old_one_has_ended(monkeypatch):
    p = _Probe(monkeypatch)
    try:
        p.start_and_hold_the_first()
        p.svc.stop()
        p.svc.start()
        new = p.svc.thread.ident
        time.sleep(0.2)                       # the old one is still in its pass
        assert ("pass", new) not in p.order
        p.hold.set()
        time.sleep(0.3)
        assert ("pass", new) in p.order
        assert p.order.index(("ended", p.first)) < p.order.index(("pass", new))
    finally:
        p.done()


def test_an_old_router_that_does_not_end_leaves_the_router_down(monkeypatch):
    """Not two routers: the new one does not route, the router reads down
    (the fail-open path), and starting again later works."""
    p = _Probe(monkeypatch)
    monkeypatch.setattr(p.svc, "ROUTER_STALL_S", 0.3)
    try:
        p.start_and_hold_the_first()
        p.svc.stop()
        p.svc.start()
        new = p.svc.thread
        new.join(2)
        assert not new.is_alive()
        assert ("pass", new.ident) not in p.order
        assert p.svc._router_down()
        assert p.svc.recover_router()         # started again: the old one is still in its pass
        again = p.svc.thread
        again.join(2)
        assert ("pass", again.ident) not in p.order and p.svc._router_down()
        p.hold.set()                          # the old one ends at last
        time.sleep(0.3)
        assert not any(t.ident == p.first and t.is_alive() for t in threading.enumerate())
        p.svc.start()                         # the player starts the toons again
        assert p.routers_in(0.3) == {p.svc.thread.ident}
        assert not p.svc._router_down()
    finally:
        p.done()


def test_stopped_while_waiting_for_the_old_one_nothing_routes(monkeypatch):
    p = _Probe(monkeypatch)
    try:
        p.start_and_hold_the_first()
        p.svc.stop()
        p.svc.start()
        new = p.svc.thread
        p.svc.stop()                          # stopped before the old one ended
        p.hold.set()
        time.sleep(0.3)
        assert p.routers_in(0.3) == set()
        assert not new.is_alive()
    finally:
        p.done()


def test_two_starts_in_a_row_start_one_router(monkeypatch):
    p = _Probe(monkeypatch)
    try:
        p.svc.start()
        first = p.svc.thread
        p.svc.start()                         # running: nothing to do
        assert p.svc.thread is first
        assert p.routers_in(0.2) == {first.ident}
    finally:
        p.done()
