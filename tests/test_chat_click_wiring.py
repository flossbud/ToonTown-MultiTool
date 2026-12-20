"""TTMT_CHAT_CLICK: a left click in the focused game window as evidence for
the chat gate, wired into InputService (services/chat_fsm.py has the rules,
services/chat_click_source.py the mouse source).

The switch is off by default and the gate then behaves as before. With it
on: the source turns each button-up into one queue item; the run loop hands
the gate the clicks made in the focused managed game window, after the focus
change they caused; a click inside a keyboard-opened line closes the lines
the app opened for the others (unmirror); a capture that rests on one letter
after a click lapses or yields to a held caret key, and the keys held then
are pressed for the others, a plain Shift the soft capture kept from them
included.

Run: TTMT_NO_VENV_REEXEC=1 QT_QPA_PLATFORM=offscreen pytest tests/test_chat_click_wiring.py -v
"""
from __future__ import annotations

import time

import pytest

from services.chat_click_source import ChatClickSource, is_click
from services.chat_fsm import ChatState, KeyClass, click_config
from tests.test_chat_fsm_integration import _args, _build_service


# ── the switch ───────────────────────────────────────────────────────────────

class TestSwitch:
    def test_off_by_default(self):
        assert click_config(None) == ({}, "off")
        assert click_config("0") == ({}, "off")
        assert click_config("") == ({}, "off")

    def test_on_is_every_feature(self):
        kw, text = click_config("1")
        assert text == "burst,unmirror,softmods,lapse,caret,updown"
        assert kw == {"click_burst": True, "click_unmirror": True,
                      "soft_mods_nowhere": True, "click_lapse": 2.0,
                      "click_caret_demote": True, "click_updown_demote": True}

    def test_the_first_key_s_arm_is_five_seconds(self):
        """Ruling P1: 5 s, not 4 (case W: 14 cells left in a capture -> 3)."""
        from services.chat_fsm import ChatFsmConfig
        assert ChatFsmConfig().click_first == 5.0

    def test_a_list_picks_and_names_the_rest(self):
        kw, text = click_config("burst, unmirror,arms,nonsense")
        assert kw == {"click_burst": True, "click_unmirror": True}
        # holding bound letters after a click (click_arms) is not offered
        assert text == "burst,unmirror (ignored: arms,nonsense)"

    def test_service_off_keeps_the_gate_as_before(self, monkeypatch, tmp_path):
        monkeypatch.delenv("TTMT_CHAT_CLICK", raising=False)
        svc, _, _ = _build_service(monkeypatch, tmp_path)
        cfg = svc._chat_fsm.config
        assert not (cfg.click_arms or cfg.click_burst or cfg.click_unmirror
                    or cfg.soft_mods_nowhere or cfg.click_lapse or cfg.click_caret_demote
                    or cfg.click_updown_demote)
        assert svc._chat_click_source is None
        assert svc._chat_click_stamp() == "[Input] chat_click=off"

    def test_service_on_stamps_the_features_and_the_capture(self, monkeypatch, tmp_path):
        monkeypatch.setenv("TTMT_CHAT_CLICK", "1")
        svc, _, _ = _build_service(monkeypatch, tmp_path)
        assert svc._chat_fsm.config.click_burst and svc._chat_fsm.config.click_lapse == 2.0
        caps = []
        svc._chat_click_source = ChatClickSource(capture_factory=lambda on_event, on_died:
                                                 caps.append(_FakeCapture(True)) or caps[-1])
        assert svc._chat_click_stamp() == (
            "[Input] chat_click=burst,unmirror,softmods,lapse,caret,updown capture=started")
        svc._chat_click_source = ChatClickSource(capture_factory=lambda on_event, on_died:
                                                 _FakeCapture(False))
        assert svc._chat_click_stamp().endswith("capture=FAILED (no clicks reach the gate)")

    def test_the_kill_switch_wins(self, monkeypatch, tmp_path):
        monkeypatch.setenv("TTMT_CHAT_CLICK", "1")
        svc, _, _ = _build_service(monkeypatch, tmp_path, fsm=False)
        assert svc._chat_click_source is None
        assert svc._chat_click_stamp() == "[Input] chat_click=off"


class _FakeCapture:
    def __init__(self, ok):
        self.ok, self.stopped = ok, False

    def start(self):
        return self.ok

    def stop(self):
        self.stopped = True

    def is_running(self):
        return self.ok and not self.stopped


# ── the source (the capture's thread) ────────────────────────────────────────

class TestSource:
    def test_a_button_up_is_one_queue_item_and_motion_nothing(self):
        src = ChatClickSource(capture_factory=lambda *a: _FakeCapture(True))
        src._stream.on_event("motion", 5, 5, 0, 0)
        src._stream.on_event("press", 100, 200, 0, 0)
        src._stream.on_event("motion", 101, 201, 256, 0)
        assert src.queue.empty()
        src._stream.on_event("release", 102, 203, 256, 0)
        press, release, t = src.queue.get_nowait()
        assert (press, release) == ((100, 200), (102, 203))
        assert abs(t - time.monotonic()) < 1.0
        assert src.queue.empty()

    def test_a_release_with_no_press_seen_is_no_click(self):
        src = ChatClickSource(capture_factory=lambda *a: _FakeCapture(True))
        src._stream.on_event("release", 10, 10, 0, 0)
        press, release, _ = src.queue.get_nowait()
        assert press is None and not is_click(press, release)

    def test_a_drag_is_no_click(self):
        assert is_click((10, 10), (18, 2))
        assert not is_click((10, 10), (19, 10))

    def test_death_is_reported_once_by_the_drain(self, monkeypatch, tmp_path):
        monkeypatch.setenv("TTMT_CHAT_CLICK", "1")
        svc, _, _ = _build_service(monkeypatch, tmp_path)
        said = []
        svc.input_log.connect(said.append)
        svc._chat_click_source._stream.on_died()
        enabled, assignments, _mk, _w = _args(svc)
        svc._fsm_drain_clicks(time.monotonic(), enabled, assignments)
        svc._fsm_drain_clicks(time.monotonic(), enabled, assignments)
        assert said == ["[Input] chat_click capture died: no clicks reach the gate"]


# ── the run loop's drain ─────────────────────────────────────────────────────

@pytest.fixture
def clicky(monkeypatch, tmp_path):
    """A two-toon FSM service with every click feature on, t1 focused, and a
    hit test that says yes for points with x < 1000 in the active window."""
    monkeypatch.setenv("TTMT_CHAT_CLICK", "1")
    svc, eq, sent = _build_service(monkeypatch, tmp_path)
    hits = []

    def hit(wid, x, y, geometry=None):
        hits.append((wid, x, y))
        return x < 1000
    monkeypatch.setattr("services.chat_click_source.window_hit", hit)
    svc._fsm_prev_game_window = "t1"
    svc._hits = hits
    return svc, sent



def _mirror(svc, win):
    """A line the app mirrored into ``win`` from the focused one's."""
    from services.chat_ledger import MIRROR
    svc._ledger.open(win, MIRROR, time.monotonic(), source=svc._gate_window)


def _click(svc, t, at=(50, 50), to=None):
    svc._chat_click_source.queue.put((at, to or at, t))


def _drain(svc, now):
    enabled, assignments, _mk, _w = _args(svc)
    svc._fsm_drain_clicks(now, enabled, assignments)


def _down(svc, key, t):
    svc._fsm_handle_keydown(key, t, *_args(svc))


def _up(svc, key, t):
    enabled, assignments, mk, _w = _args(svc)
    svc._release_key(key, t, enabled, assignments, mk)


def _tick(svc, t0, t1, step=0.05):
    enabled, assignments, mk, _w = _args(svc)
    t = t0
    while t <= t1 + 1e-9:
        svc._fsm_tick(t, enabled, assignments, mk)
        t += step


class TestDrain:
    def test_a_click_in_the_focused_game_arms_the_gate(self, clicky):
        svc, _ = clicky
        t = time.monotonic()
        _click(svc, t)
        _drain(svc, t + 0.005)
        assert svc._chat_fsm.armed(t + 0.01)
        assert svc._hits == [("t1", 50, 50)]
        # one unbound letter then reads as a line the mouse opened
        _down(svc, "x", t + 0.5)
        assert svc._chat_fsm.state is ChatState.CAPTURE_SOFT

    def test_without_a_click_the_letter_is_routed_as_before(self, clicky):
        svc, _ = clicky
        _down(svc, "x", time.monotonic())
        assert svc._chat_fsm.state is ChatState.ROUTE

    def test_a_drag_never_reaches_the_gate(self, clicky):
        svc, _ = clicky
        t = time.monotonic()
        _click(svc, t, at=(50, 50), to=(200, 50))
        _drain(svc, t + 0.005)
        assert not svc._chat_fsm.armed(t + 0.01) and svc._click_pending == []

    def test_a_click_outside_the_focused_game_is_dropped_after_the_wait(self, clicky):
        svc, _ = clicky
        t = time.monotonic()
        _click(svc, t, at=(1500, 50))          # a strip, another window
        _drain(svc, t + 0.005)
        assert len(svc._click_pending) == 1    # the focus may still move
        _drain(svc, t + 0.2)
        assert len(svc._hits) == 1             # one hit test per window
        _drain(svc, t + 0.6)
        assert svc._click_pending == [] and not svc._chat_fsm.armed(t + 0.6)

    def test_the_click_waits_for_the_focus_change_it_caused(self, clicky):
        """A click into the other game: the window list reports t2, then
        the queued focus slot runs. Applied before the slot, the slot's
        reset would undo it; it is applied after."""
        svc, _ = clicky
        state = {"active": "t1"}
        svc.window_manager.get_active_window = lambda: state["active"]
        t = time.monotonic()
        _click(svc, t)
        state["active"] = "t2"                 # polled, slot not run yet
        _drain(svc, t + 0.01)
        assert len(svc._click_pending) == 1 and svc._hits == []
        svc._fsm_handle_focus_change("t2")     # the slot
        _drain(svc, t + 0.05)
        assert svc._click_pending == [] and svc._hits == [("t2", 50, 50)]
        assert svc._chat_fsm.armed(t + 0.06)

    def test_a_stale_click_is_dropped_even_in_the_window(self, clicky):
        """Clicks queued while the focus was outside the games (the loop's
        cleanup branch does not drain) must not arm the gate later."""
        svc, _ = clicky
        t = time.monotonic()
        _click(svc, t - 5.0)
        _drain(svc, t)
        assert svc._click_pending == [] and svc._hits == []
        assert not svc._chat_fsm.armed(t)

    def test_a_click_in_an_unmanaged_window_is_dropped(self, clicky):
        svc, _ = clicky
        svc.window_manager.get_active_window = lambda: "browser"
        t = time.monotonic()
        _click(svc, t)
        _drain(svc, t + 0.01)
        _drain(svc, t + 0.6)
        assert svc._click_pending == [] and svc._hits == []


# ── what the gate's click features do through the dispatcher ─────────────────

class TestFeatures:
    def test_unmirror_closes_the_lines_the_app_opened(self, clicky):
        svc, sent = clicky
        t = time.monotonic()
        svc.global_chat_active = True          # a keyboard-opened capture
        _mirror(svc, "t2")                     # its mirror in t2
        sent.clear()
        _click(svc, t)
        _drain(svc, t + 0.01)
        assert svc._chat_fsm.state is ChatState.CAPTURE_SOFT
        assert ("key", "t2", "Escape") in sent
        assert not svc._ledger.is_open("t2")

    def test_one_letter_then_a_held_caret_key_walks_the_others_soon(self, clicky):
        """click, x, hold Up: the others walk 0.75 s into the hold (the
        caret demote), not at the 15 s TTL."""
        svc, sent = clicky
        t = time.monotonic()
        _click(svc, t)
        _drain(svc, t + 0.01)
        _down(svc, "x", t + 0.5)
        _up(svc, "x", t + 0.55)
        assert svc._chat_fsm.state is ChatState.CAPTURE_SOFT
        sent.clear()
        _down(svc, "Up", t + 1.0)
        _tick(svc, t + 1.0, t + 1.7)
        assert not [s for s in sent if s[1] == "t2"]
        _tick(svc, t + 1.75, t + 1.85)
        assert svc._chat_fsm.state is ChatState.GRACE
        assert ("keydown", "t2", "Up") in sent
        sent.clear()
        _up(svc, "Up", t + 2.5)
        assert ("keyup", "t2", "Up") in sent

    def test_one_letter_then_nothing_lapses_and_a_tapped_arrow_routes(self, clicky):
        svc, sent = clicky
        t = time.monotonic()
        _click(svc, t)
        _drain(svc, t + 0.01)
        _down(svc, "x", t + 0.5)
        _up(svc, "x", t + 0.55)
        _tick(svc, t + 0.6, t + 2.6)
        assert svc._chat_fsm.state is ChatState.ROUTE
        sent.clear()
        _down(svc, "Up", t + 3.0)
        assert ("keydown", "t2", "Up") in sent

    def test_an_enter_after_the_lapse_is_still_a_send(self, clicky):
        svc, _ = clicky
        t = time.monotonic()
        _click(svc, t)
        _drain(svc, t + 0.01)
        _down(svc, "x", t + 0.5)
        _up(svc, "x", t + 0.55)
        _tick(svc, t + 0.6, t + 2.6)
        dec = svc._fsm_handle_keydown("Return", t + 3.0, *_args(svc))
        assert dec.kind is KeyClass.CHORD_SEND             # a send, not an open
        assert not svc._chat_fsm.in_capture

    def test_an_enter_soon_after_a_click_with_nothing_typed_is_a_send(self, clicky):
        """Kept on purpose (ruling 4): "click something, press Enter to
        talk within 5 s" reads as a send, said by the focused toon alone."""
        svc, sent = clicky
        t = time.monotonic()
        _click(svc, t)
        _drain(svc, t + 0.01)
        sent.clear()
        dec = svc._fsm_handle_keydown("Return", t + 1.0, *_args(svc))
        assert dec.kind is KeyClass.CHORD_SEND
        assert not svc._chat_fsm.in_capture
        assert not [s for s in sent if s[1] == "t2"]

    def test_a_plain_modifier_kept_from_the_others_goes_down_at_the_demote(self, clicky):
        """softmods: in a soft capture a modifier reaches no background
        window. Held across the end of the capture by a demote, a plain one
        (Control_L: no stock keyset binds it; Shift_R would count as bound,
        the twin of the map's Shift_L) is pressed for the others then, as
        routing would hold it, and released at its key-up."""
        svc, sent = clicky
        assert "Control_L" not in svc._movement_keys()
        t = time.monotonic()
        _click(svc, t)
        _drain(svc, t + 0.01)
        _down(svc, "x", t + 0.5)
        _up(svc, "x", t + 0.55)
        sent.clear()
        _down(svc, "Control_L", t + 0.8)
        assert not [s for s in sent if s[1] == "t2"]       # kept from t2
        _down(svc, "Up", t + 1.0)
        _tick(svc, t + 1.0, t + 1.85)                      # caret demote
        assert svc._chat_fsm.state is ChatState.GRACE
        assert ("keydown", "t2", "Control_L") in sent
        assert ("keydown", "t2", "Up") in sent
        sent.clear()
        _up(svc, "Control_L", t + 2.0)
        assert ("keyup", "t2", "Control_L") in sent

    def test_a_bound_shift_held_at_the_demote_is_not_pressed(self, clicky):
        """Shift_L is the map in the stock keyset (Shift_R its twin): a tap
        control, never pressed late (REPRESS_ACTIONS), so it stays off the
        others."""
        svc, sent = clicky
        t = time.monotonic()
        _click(svc, t)
        _drain(svc, t + 0.01)
        _down(svc, "x", t + 0.5)
        _up(svc, "x", t + 0.55)
        sent.clear()
        _down(svc, "Shift_L", t + 0.8)
        _down(svc, "Up", t + 1.0)
        _tick(svc, t + 1.0, t + 1.85)
        assert svc._chat_fsm.state is ChatState.GRACE
        assert not [s for s in sent if s[2] == "Shift_L"]
        sent.clear()
        _up(svc, "Shift_L", t + 2.0)
        assert not [s for s in sent if s[2] == "Shift_L"]

    def test_a_backspace_that_starts_the_capture_reaches_the_focused_line(self, clicky):
        """Under the X11 grab every press reaches only the app, which sends
        each non-movement key on to the focused game (BackSpace by its EDIT
        branch). A BackSpace inside the arm starts a soft capture (verdict
        SUPPRESS): it must still reach the focused line, and only there.
        Case W m93 ("sd<BackSpace>ad" with the game's own keys WASD) sent
        "sdad" without this."""
        svc, sent = clicky
        svc._focused_ttr_window_for = lambda key: "t1"   # the hook withheld it
        t = time.monotonic()
        _click(svc, t)
        _drain(svc, t + 0.01)
        sent.clear()
        dec = svc._fsm_handle_keydown("BackSpace", t + 0.5, *_args(svc))
        assert dec.kind is KeyClass.SUPPRESS
        assert svc._chat_fsm.state is ChatState.CAPTURE_SOFT
        assert sent == [("key", "t1", "BackSpace")]

    def test_a_backspace_in_a_soft_capture_without_the_grab_is_left_native(self, clicky):
        svc, sent = clicky
        svc._focused_ttr_window_for = lambda key: None   # it went natively
        t = time.monotonic()
        _click(svc, t)
        _drain(svc, t + 0.01)
        sent.clear()
        svc._fsm_handle_keydown("BackSpace", t + 0.5, *_args(svc))
        assert svc._chat_fsm.state is ChatState.CAPTURE_SOFT
        assert sent == []

    def test_without_softmods_a_shift_in_a_soft_capture_reaches_the_others(
            self, monkeypatch, tmp_path):
        monkeypatch.setenv("TTMT_CHAT_CLICK", "burst")
        svc, _, sent = _build_service(monkeypatch, tmp_path)
        svc._phantom_active = True             # a soft capture
        sent.clear()
        _down(svc, "Shift_L", time.monotonic())
        assert ("keydown", "t2", "Shift_L") in sent


def test_switch_off_a_plain_modifier_is_not_pressed_at_a_demote(monkeypatch, tmp_path):
    """The off path stays as shipped: no new press at a demote."""
    monkeypatch.delenv("TTMT_CHAT_CLICK", raising=False)
    svc, _, sent = _build_service(monkeypatch, tmp_path)
    t = time.monotonic()
    _down(svc, "Control_L", t)                 # plain: down in t2 by routing
    svc._phantom_active = True                 # a soft capture: entry drains it
    svc._fsm_seen_down.add("Control_L")
    sent.clear()
    svc._fsm_handle_keydown("Up", t + 0.1, *_args(svc))
    svc._fsm_handle_keydown("Left", t + 0.15, *_args(svc))
    _tick(svc, t + 0.15, t + 0.5)              # two held: demote_chord
    assert not svc._chat_fsm.in_capture
    assert ("keydown", "t2", "Up") in sent     # the demote did press what it presses
    assert ("keydown", "t2", "Control_L") not in sent


# ── updown: a held Up or Down the focused toon walks with ends any capture ────

def _own_wasd(svc, focused_set=1):
    """The game's own keys are WASD (set 0) and the second set walks with
    the arrows (jump on Control_L); t1, focused, is on `focused_set`, t2 on
    set 0: the row where a reply's letters went missing and the toons
    stood after it."""
    km = svc.keymap_manager
    for action, key in {"forward": "w", "reverse": "s", "left": "a", "right": "d",
                        "jump": "space"}.items():
        km.update_set_key("ttr", 0, action, key)
    km.add_set("ttr", "Arrows", {"forward": "Up", "reverse": "Down", "left": "Left",
                                 "right": "Right", "jump": "Control_L"})
    svc.get_keymap_assignments = lambda: [focused_set, 0]


class TestUpDown:
    def test_a_held_up_ends_a_keyboard_opened_capture_and_its_mirrors(self, clicky):
        """The orphan guard runs as for a bound letter held: the line the
        app opened in t2 is closed, and the focused toon walks (its Up goes
        out as the game's own w)."""
        svc, sent = clicky
        _own_wasd(svc)
        t = time.monotonic()
        svc.global_chat_active = True          # a keyboard-opened capture
        _mirror(svc, "t2")                     # its mirror in t2
        sent.clear()
        _down(svc, "Up", t)
        _tick(svc, t, t + 0.7)
        # in the line: Up is a caret key, mirrored into t2's line, no walk
        assert svc._chat_fsm.in_capture and sent == [("key", "t2", "Up")]
        sent.clear()
        _tick(svc, t + 0.75, t + 0.85)
        assert svc._chat_fsm.state is ChatState.GRACE
        assert [s for s in sent if s[1] == "t2"] == [("key", "t2", "Escape")]
        assert not svc._ledger.is_open("t2")
        assert ("keydown", "t1", "w") in sent
        sent.clear()
        _up(svc, "Up", t + 1.5)
        assert ("keyup", "t1", "w") in sent

    def test_the_same_as_a_held_bound_letter(self, clicky):
        """The reverse row (t1 on WASD): w held ends the capture by the
        existing rule, and closes the same lines."""
        svc, sent = clicky
        _own_wasd(svc, focused_set=0)
        t = time.monotonic()
        svc.global_chat_active = True
        _mirror(svc, "t2")
        sent.clear()
        _down(svc, "w", t)
        _tick(svc, t, t + 0.85)
        assert svc._chat_fsm.state is ChatState.GRACE
        assert ("key", "t2", "Escape") in sent and not svc._ledger.is_open("t2")

    def test_up_held_by_a_wasd_toon_stays_a_caret_key(self, clicky):
        svc, sent = clicky
        _own_wasd(svc, focused_set=0)
        t = time.monotonic()
        svc.global_chat_active = True
        _down(svc, "Up", t)
        _tick(svc, t, t + 3.0)
        assert svc._chat_fsm.state is ChatState.CAPTURE

    def test_left_held_stays_a_caret_key(self, clicky):
        svc, _ = clicky
        _own_wasd(svc)
        t = time.monotonic()
        svc.global_chat_active = True
        _down(svc, "Left", t)
        _tick(svc, t, t + 3.0)
        assert svc._chat_fsm.state is ChatState.CAPTURE

    def test_left_out_by_name_it_is_off(self, monkeypatch, tmp_path):
        monkeypatch.setenv("TTMT_CHAT_CLICK", "burst,unmirror,softmods,lapse,caret")
        svc, _, _ = _build_service(monkeypatch, tmp_path)
        _own_wasd(svc)
        t = time.monotonic()
        svc.global_chat_active = True
        _down(svc, "Up", t)
        _tick(svc, t, t + 3.0)
        assert svc._chat_fsm.state is ChatState.CAPTURE


@pytest.mark.parametrize("order", ["queued", "late", "in_flight"])
def test_restart_rejects_the_previous_capture_click(clicky, order):
    """Even inside the 500 ms acceptance period, a previous run's click
    must not turn the new run's first letter into a soft chat line."""
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    svc, _ = clicky
    captures = []

    def factory(on_event, on_died):
        captures.append((on_event, on_died))
        return _FakeCapture(True)

    source = svc._chat_click_source = ChatClickSource(capture_factory=factory)
    svc._chat_click_stamp()
    old, died = captures[0]
    old("press", 50, 50, 0, 0)
    entered, resume = Event(), Event()

    class DelayedX:
        def __int__(self):
            entered.set()
            assert resume.wait(5)
            return 50

    with ThreadPoolExecutor(1) as pool:
        if order == "queued":
            old("release", 50, 50, 0, 0)
        if order == "in_flight":
            pending = pool.submit(old, "release", DelayedX(), 50, 0, 0)
            assert entered.wait(5)
        try:
            source.stop()
            svc._chat_click_stamp()
        finally:
            resume.set()
        if order == "in_flight":
            pending.result(timeout=5)
        if order == "late":
            old("release", 50, 50, 0, 0)

    now = time.monotonic()
    _drain(svc, now)
    assert not svc._chat_fsm.armed(now)
    _down(svc, "x", now + .01)
    assert svc._chat_fsm.state is ChatState.ROUTE
    assert not svc._hits
    died()
    assert not source.died
    # A live press survives an old release and a live click still arms.
    live, _ = captures[1]
    live("press", 55, 50, 0, 0)
    old("release", 700, 50, 0, 0)
    live("release", 55, 50, 0, 0)
    now = time.monotonic()
    _drain(svc, now)
    assert svc._chat_fsm.armed(now)
    assert svc._hits == [("t1", 55, 50)]
    source.stop()
