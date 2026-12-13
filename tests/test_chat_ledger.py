"""The chat ledger (services/chat_ledger.py): a chat line open per game
window. The focus moving never closes a line; a routed key never reaches a
background window whose line is open; a line closes on Enter or Escape in
its own window, a demote or the TTL there, or with its window.

The service tests use the real send funnel (_send_via_backend) over a fake
input backend, so the ledger's rules are tested where they are enforced."""
from __future__ import annotations

import queue
import threading
import time
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from services.chat_fsm import ChatState
from services.chat_ledger import KEYBOARD, MIRROR, SOFT, TYPED, ChatLedger


# ── the record ──────────────────────────────────────────────────────────────

class TestLedger:
    def test_open_close_and_an_open_line_is_not_replaced(self):
        led = ChatLedger()
        assert not led and led.get("a") is None
        assert led.open("a", KEYBOARD, 1.0) is not None
        assert led.open("a", MIRROR, 2.0, source="b") is None      # kept as it was
        assert led.snapshot() == {"a": (KEYBOARD, None)}
        assert led.close("a").how == KEYBOARD and not led

    def test_mirrors_belong_to_their_source(self):
        led = ChatLedger()
        led.open("a", KEYBOARD, 1.0)
        led.open("b", MIRROR, 1.0, source="a")
        led.open("c", MIRROR, 1.0, source="a")
        led.open("d", MIRROR, 1.0, source="x")
        led.open("e", TYPED, 1.0)
        assert sorted(led.mirrors_of("a")) == ["b", "c"]
        assert led.mirrors_of(None) == []                    # a typed line has no source
        assert sorted(led.close_mirrors_of("a")) == ["b", "c"]
        assert sorted(led.snapshot()) == ["a", "d", "e"]

    def test_a_line_dies_with_its_window(self):
        led = ChatLedger()
        for w in ("a", "b", "c"):
            led.open(w, KEYBOARD, 1.0)
        gone = led.retain(["a", "c"])
        assert [e.window for e in gone] == ["b"] and sorted(led.snapshot()) == ["a", "c"]

    def test_a_click_makes_a_line_the_focused_toon_s_alone(self):
        led = ChatLedger()
        led.open("a", KEYBOARD, 1.0)
        led.make_soft("a")
        assert (led.get("a").how, led.get("a").soft) == (SOFT, True)


# ── the service ─────────────────────────────────────────────────────────────

class FakeX:
    """The input backend: every key it is asked to send, and owners."""

    def __init__(self, sent, owners):
        self.sent, self.owners = sent, owners

    def send_keydown(self, win, keysym):
        self.sent.append(("keydown", str(win), keysym))
        return True

    def send_keyup(self, win, keysym):
        self.sent.append(("keyup", str(win), keysym))
        return True

    def send_key(self, win, keysym, modifiers=None):
        self.sent.append(("key", str(win), keysym))
        return True

    def window_owner(self, win):
        return self.owners.get(str(win), 0)


@pytest.fixture
def rig(monkeypatch, tmp_path):
    made = []

    def _rig(windows=("t1", "t2", "t3"), active="t1", chat=None, block=None,
             games=None):
        monkeypatch.setenv("TTMT_CHAT_FSM", "1")
        monkeypatch.setenv("TTMT_CONFIG_DIR", str(tmp_path))
        monkeypatch.setattr("services.input_service.InputService._start_key_grabber",
                            lambda self: None)
        monkeypatch.setattr("services.input_service.InputService._apply_backend_setting",
                            lambda self: None)
        registry = MagicMock()
        registry.get_game_for_window.side_effect = lambda w: (games or {}).get(str(w), "ttr")
        monkeypatch.setattr("utils.game_registry.GameRegistry.instance", lambda: registry)
        from services.input_service import InputService
        from utils.keymap_manager import KeymapManager

        state = SimpleNamespace(active=active, windows=list(windows),
                                chat=list(chat) if chat else [True] * len(windows))
        wm = SimpleNamespace(get_active_window=lambda: state.active,
                             get_window_ids=lambda: list(state.windows),
                             assign_windows=lambda: None)
        store = {}
        sm = SimpleNamespace(get=lambda k, d=None: store.get(k, d),
                             set=lambda k, v: store.__setitem__(k, v),
                             on_change=lambda cb: None)
        n = len(windows)
        svc = InputService(
            window_manager=wm,
            get_enabled_toons=lambda: [True] * len(state.windows),
            get_movement_modes=lambda: ["both"] * len(state.windows),
            get_event_queue_func=lambda: queue.Queue(),
            keymap_manager=KeymapManager(),
            get_keymap_assignments=lambda: [0] * len(state.windows),
            settings_manager=sm,
            get_chat_enabled=lambda: list(state.chat),
            get_chat_block_list=(lambda: set(block)) if block else None,
        )
        sent, owners = [], {}
        svc._xlib = FakeX(sent, owners)
        svc._resolve_keysym = lambda k: k
        made.append(svc)
        return SimpleNamespace(svc=svc, sent=sent, owners=owners, state=state, n=n)

    yield _rig


def _args(r):
    svc = r.svc
    enabled = svc.get_enabled_toons()
    return (enabled, svc._get_assignments(enabled), svc._movement_keys(),
            svc.window_manager.get_window_ids())


def _key(r, key, t, up_after=0.05):
    """A tap of ``key`` in the focused window, through the gate and the router."""
    enabled, assignments, mk, wids = _args(r)
    r.svc._fsm_handle_keydown(key, t, enabled, assignments, mk, wids)
    r.svc._fsm_handle_keyup(key, t + up_after, enabled, assignments, mk)
    r.svc._dispatch_keyup(key, enabled, assignments)


def _focus(r, win):
    """The focus moves: the window manager's answer, then the focus slot."""
    r.state.active = win
    r.svc._fsm_handle_focus_change(win)


def _presses(r, win):
    return [s for s in r.sent if s[1] == win and s[0] != "keyup"]


def _open_in_all(r):
    """Enter in t1: the line opens there and is mirrored into t2 and t3."""
    _focus(r, r.state.active)                      # the slot has seen it
    _key(r, "Return", time.monotonic())
    assert r.svc._chat_fsm.state is ChatState.CAPTURE
    assert r.svc._ledger.snapshot() == {
        "t1": (KEYBOARD, None), "t2": (MIRROR, "t1"), "t3": (MIRROR, "t1")}
    r.sent.clear()


class TestFocus:
    def test_a_focus_move_sends_nothing_and_keeps_every_line(self, rig):
        """(a): no Escape to the window the focus left, none to its mirrors."""
        r = rig()
        _open_in_all(r)
        _focus(r, "t2")
        assert r.sent == []
        assert sorted(r.svc._ledger.snapshot()) == ["t1", "t2", "t3"]

    def test_the_gate_follows_the_focus_to_each_window_s_own_line(self, rig):
        r = rig(windows=("t1", "t2", "t3", "t4"))
        r.state.chat = [True, True, True, False]       # t4 takes no chat
        _open_in_all(r)
        _focus(r, "t4")                                # no line there
        assert r.svc._chat_fsm.state is ChatState.ROUTE and r.svc._gate_window is None
        _focus(r, "t2")                                # its mirrored line
        assert r.svc._chat_fsm.state is ChatState.CAPTURE and r.svc._gate_window == "t2"
        _focus(r, "t1")
        assert r.svc._chat_fsm.state is ChatState.CAPTURE and r.svc._gate_window == "t1"
        assert [s for s in r.sent if s[2] in ("Escape", "Return")] == []

    def test_a_soft_line_comes_back_soft(self, rig):
        r = rig()
        r.svc._phantom_active = True                   # typing with no open seen
        assert r.svc._ledger.get("t1").soft
        _focus(r, "t2")
        _focus(r, "t1")
        assert r.svc._chat_fsm.state is ChatState.CAPTURE_SOFT

    def test_a_focus_move_the_slot_missed_is_put_right_by_the_next_pass(self, rig):
        r = rig()
        _open_in_all(r)
        r.state.active = "t2"                          # no slot call
        r.svc._fsm_sync_gate("t2")                     # the run loop's pass
        assert r.svc._gate_window == "t2" and r.svc._chat_fsm.in_capture

    def test_the_grab_reseed_re_entering_the_focus_slot_finds_the_state_whole(
            self, rig, monkeypatch):
        """Leaving a capture re-seeds the grabs through the focus slot, which
        syncs the gate again on the same thread: one leave, one resume."""
        r = rig()
        _open_in_all(r)
        causes = []
        real = r.svc._fsm_apply_transitions

        def spy(trs, *a, **k):
            causes.extend(t.cause for t in trs)
            return real(trs, *a, **k)

        monkeypatch.setattr(r.svc, "_fsm_apply_transitions", spy)
        monkeypatch.setattr(r.svc, "_resync_grabs_for_input_capture",
                            lambda capturing: (None if capturing else
                                               r.svc._fsm_handle_focus_change(r.state.active)))
        _focus(r, "t2")
        assert causes == ["focus_away", "focus_back"]
        assert r.svc._gate_window == "t2" and r.svc._chat_fsm.in_capture

    def test_q7_escape_after_a_round_trip_closes_every_line_it_opened(self, rig):
        """Q7: all toons, Enter in Alpha, the focus goes to a text field of
        ours (the router's cleanup branch) and comes back: Escape in Alpha
        closes its line and the two it mirrored."""
        r = rig()
        _open_in_all(r)
        r.state.active = "launchpad"
        r.svc._focus_left_the_games()
        assert r.sent == [] and r.svc._chat_fsm.state is ChatState.ROUTE
        _focus(r, "t1")
        assert r.svc._chat_fsm.state is ChatState.CAPTURE
        _key(r, "Escape", time.monotonic())
        assert sorted(s for s in r.sent if s[2] == "Escape" and s[1] != "t1") == [
            ("key", "t2", "Escape"), ("key", "t3", "Escape")]
        assert r.svc._ledger.snapshot() == {}


class TestOneLock:
    def test_a_focus_sync_waits_for_the_close_being_applied(self, rig, monkeypatch):
        """Enter in t1 is closing t1's line and its mirrors (the router's
        thread) when the focus slot syncs the gate to t2 (the GUI's): the
        sync waits, and finds t2's mirrored line closed, so no capture
        starts in a line that is gone (it would hold every toon until its
        TTL)."""
        r = rig()
        _open_in_all(r)
        entered, release = threading.Event(), threading.Event()
        real = r.svc._fsm_close_lines

        def slow(gate, key):
            entered.set()
            release.wait(2)
            return real(gate, key)

        monkeypatch.setattr(r.svc, "_fsm_close_lines", slow)
        a = threading.Thread(target=_key, args=(r, "Return", time.monotonic()))
        a.start()
        assert entered.wait(2)
        r.state.active = "t2"
        b = threading.Thread(target=r.svc._fsm_sync_gate, args=("t2",))
        b.start()
        b.join(0.3)
        waited = b.is_alive()
        release.set()
        a.join(2)
        b.join(2)
        assert waited
        assert r.svc._ledger.snapshot() == {}
        assert not r.svc._chat_fsm.in_capture


class TestRoutedKeysKeptOut:
    def test_a_background_window_with_a_line_gets_no_routed_press(self, rig):
        """(b): t1's line is open with its mirror in t2; from t3, Up walks
        only the toon whose window has no line (t4), and is said once."""
        r = rig(windows=("t1", "t2", "t3", "t4"))
        r.state.chat = [True, True, False, False]      # t3, t4 not mirrored
        _open_in_all_but(r, "t3")
        _focus(r, "t3")
        r.sent.clear()
        logs = []
        r.svc.logging_enabled = True
        from PySide6.QtCore import Qt
        r.svc.input_log.connect(logs.append, Qt.ConnectionType.DirectConnection)
        t = time.monotonic()
        enabled, assignments, mk, wids = _args(r)
        for n in range(2):
            r.svc._fsm_handle_keydown("Up", t + n, enabled, assignments, mk, wids)
            r.svc._fsm_handle_keyup("Up", t + n + 0.3, enabled, assignments, mk)
            r.svc._dispatch_keyup("Up", enabled, assignments)
        assert _presses(r, "t1") == [] and _presses(r, "t2") == []
        assert _presses(r, "t4") and all(k == "Up" for (_a, _w, k) in _presses(r, "t4"))
        said = [m for m in logs if "its chat line is open" in m]
        assert sorted(m.split(":")[0] for m in said) == ["[Input] t1", "[Input] t2"]

    def test_key_ups_always_go(self, rig):
        r = rig(windows=("t1", "t2"))
        r.svc._ledger.open("t2", MIRROR, 1.0, source="x")
        r.svc._send_via_backend("keydown", "t2", "w")
        r.svc._send_via_backend("keyup", "t2", "w")
        assert r.sent == [("keyup", "t2", "w")]

    def test_the_focused_window_s_line_is_the_gate_s(self, rig):
        r = rig(windows=("t1", "t2"))
        r.svc._ledger.open("t1", KEYBOARD, 1.0)
        r.svc._send_via_backend("key", "t1", "h")
        assert r.sent == [("key", "t1", "h")]

    def test_keep_alive_skips_every_window_with_a_line(self, rig):
        r = rig()
        _open_in_all(r)
        _focus(r, "t3")
        assert [r.svc.keep_alive_skip_window(w) for w in ("t1", "t2", "t3")] == [
            True, True, True]

    def test_typing_in_a_mirrored_line_goes_into_no_other_line(self, rig):
        """(e): the mirror in t2 is a line of its own: typed there, its
        letters go nowhere else; Enter there closes t2's alone."""
        r = rig()
        _open_in_all(r)
        _focus(r, "t2")
        r.sent.clear()
        _key(r, "h", time.monotonic())
        assert [s for s in r.sent if s[1] != "t2"] == []
        _key(r, "Return", time.monotonic())
        assert r.svc._ledger.snapshot() == {"t1": (KEYBOARD, None), "t3": (MIRROR, "t1")}
        _focus(r, "t1")
        r.sent.clear()
        _key(r, "Escape", time.monotonic())
        assert [s for s in r.sent if s[1] != "t1"] == [("key", "t3", "Escape")]
        assert r.svc._ledger.snapshot() == {}


def _open_in_all_but(r, skip):
    _focus(r, r.state.active)                      # the slot has seen it
    _key(r, "Return", time.monotonic())
    assert r.svc._chat_fsm.state is ChatState.CAPTURE
    assert skip not in r.svc._ledger.snapshot()
    r.sent.clear()


class TestCloses:
    def test_enter_in_its_window_closes_it_and_its_mirrors(self, rig):
        r = rig()
        _open_in_all(r)
        _key(r, "h", time.monotonic())
        r.sent.clear()
        _key(r, "Return", time.monotonic())
        assert sorted(s for s in r.sent if s[1] != "t1") == [
            ("key", "t2", "Return"), ("key", "t3", "Return")]
        assert r.svc._ledger.snapshot() == {}

    def test_a_mirror_whose_chat_went_off_mid_line_gets_escape(self, rig):
        """Its part of the line is not said (U1: the strip's chat switch
        turned off, or passthru, while the line was open)."""
        r = rig()
        _open_in_all(r)
        _key(r, "h", time.monotonic())
        r.state.chat = [True, True, False]
        r.sent.clear()
        _key(r, "Return", time.monotonic())
        assert sorted(s for s in r.sent if s[1] != "t1") == [
            ("key", "t2", "Return"), ("key", "t3", "Escape")]

    def test_a_demote_in_its_window_closes_it_and_its_mirrors(self, rig):
        r = rig()
        _open_in_all(r)
        t = time.monotonic()
        enabled, assignments, mk, wids = _args(r)
        r.svc._fsm_handle_keydown("g", t, enabled, assignments, mk, wids)
        r.svc._fsm_tick(t + 0.8, enabled, assignments, mk)
        assert r.svc._chat_fsm.state is ChatState.GRACE
        assert r.svc._ledger.snapshot() == {}
        assert ("key", "t2", "Escape") in r.sent and ("key", "t3", "Escape") in r.sent

    def test_a_background_line_has_no_ttl(self, rig):
        """(d): the TTL ends the focused window's line only."""
        r = rig(windows=("t1", "t2", "t3"))
        r.state.chat = [True, True, False]
        _open_in_all_but(r, "t3")
        _focus(r, "t3")
        enabled, assignments, mk, _w = _args(r)
        r.svc._fsm_tick(time.monotonic() + 60, enabled, assignments, mk)
        assert sorted(r.svc._ledger.snapshot()) == ["t1", "t2"]

    def test_the_focused_line_s_ttl_closes_it_and_its_mirrors(self, rig):
        r = rig()
        _open_in_all(r)
        enabled, assignments, mk, _w = _args(r)
        r.svc._fsm_tick(time.monotonic() + 16, enabled, assignments, mk)
        assert r.svc._ledger.snapshot() == {}

    def test_a_line_dies_with_its_window_and_its_mirrors_close(self, rig):
        r = rig(windows=("t1", "t2", "t3", "t4"))
        r.state.chat = [True, True, True, False]
        _open_in_all_but(r, "t4")
        _focus(r, "t4")
        r.sent.clear()
        r.state.windows = ["t2", "t3", "t4"]           # t1's game closed
        r.svc._on_window_ids_changed_for_grabber()
        assert r.svc._ledger.snapshot() == {}
        assert sorted(r.sent) == [("key", "t2", "Escape"), ("key", "t3", "Escape")]

    def test_an_id_that_comes_back_on_another_game_starts_clean(self, rig):
        """X11 hands a freed id out again, sometimes inside one window scan
        (the list never changes): the entry knows its window's process."""
        r = rig(windows=("t1", "t2"))
        r.owners.update({"t1": 101, "t2": 202})
        r.svc._ledger.open("t2", MIRROR, 1.0, source="t1", owner=202)
        r.owners["t2"] = 303                           # a new game has t2's id
        r.svc._send_via_backend("keydown", "t2", "Up")
        assert r.sent == [("keydown", "t2", "Up")] and not r.svc._ledger.is_open("t2")

    def test_a_window_with_no_owner_any_more_starts_clean(self, rig):
        r = rig(windows=("t1", "t2"))
        r.svc._ledger.open("t2", MIRROR, 1.0, source="t1", owner=202)
        r.owners["t2"] = None                          # gone (XRes: no client)
        r.svc._send_via_backend("keydown", "t2", "Up")
        assert r.sent == [("keydown", "t2", "Up")] and not r.svc._ledger.is_open("t2")

    def test_the_focus_coming_to_a_reused_id_does_not_capture(self, rig):
        r = rig(windows=("t1", "t2"))
        r.svc._ledger.open("t2", MIRROR, 1.0, source="t1", owner=202)
        r.owners["t2"] = 303
        _focus(r, "t2")
        assert not r.svc._chat_fsm.in_capture and not r.svc._ledger.is_open("t2")

    def test_an_unreadable_owner_changes_nothing(self, rig):
        r = rig(windows=("t1", "t2"))
        r.svc._ledger.open("t2", MIRROR, 1.0, source="t1", owner=202)
        r.owners["t2"] = 0                             # unreadable this time
        r.svc._send_via_backend("keydown", "t2", "Up")
        assert r.sent == [] and r.svc._ledger.is_open("t2")

    def test_the_list_the_signal_carried_decides_not_a_later_read(self, rig):
        """A reused id is announced gone, then added; the queued slot can
        run when the window manager lists it again."""
        r = rig(windows=("t1", "t2"))
        r.svc._ledger.open("t2", MIRROR, 1.0, source="t1")
        r.svc._on_window_ids_changed_for_grabber(["t1"])      # "gone"
        assert not r.svc._ledger.is_open("t2")

    def test_a_list_change_drops_a_line_whose_window_another_game_has(self, rig):
        r = rig(windows=("t1", "t2", "t3"))
        r.owners.update({"t2": 202})
        r.svc._ledger.open("t2", MIRROR, 1.0, source="t1", owner=202)
        r.owners["t2"] = 303
        r.svc._on_window_ids_changed_for_grabber(["t1", "t2", "t3"])
        assert not r.svc._ledger.is_open("t2")

    def test_the_same_process_keeps_its_line(self, rig):
        r = rig(windows=("t1", "t2"))
        r.owners.update({"t1": 101, "t2": 202})
        r.svc._ledger.open("t2", MIRROR, 1.0, source="t1", owner=202)
        r.svc._send_via_backend("keydown", "t2", "w")
        assert r.sent == [] and r.svc._ledger.is_open("t2")


class TestChatByTyping:
    LETTERS = {"Return", "Escape", *"abcdefghijklmnopqrstuvwxyz"}

    def test_a_routed_letter_opens_a_line_the_ledger_records(self, rig):
        """(f): with chat by typing on, the others' game reads a routed
        letter as "open chat"; the next routed keys are kept out of it."""
        r = rig(windows=("t1", "t2"), block=self.LETTERS)
        r.svc._send_via_backend("keydown", "t2", "g")
        assert r.svc._ledger.snapshot() == {"t2": (TYPED, None)}
        r.svc._send_via_backend("keyup", "t2", "g")
        r.svc._send_via_backend("keydown", "t2", "g")
        assert r.sent == [("keydown", "t2", "g"), ("keyup", "t2", "g")]

    def test_not_without_chat_by_typing_nor_for_a_non_letter(self, rig):
        r = rig(windows=("t1", "t2"))
        r.svc._send_via_backend("keydown", "t2", "g")
        r.svc._send_via_backend("keydown", "t2", "Up")
        assert r.svc._ledger.snapshot() == {}

    def test_not_for_the_focused_window_nor_a_clash_window(self, rig):
        r = rig(windows=("t1", "c2"), block=self.LETTERS, games={"c2": "cc"})
        r.svc._send_via_backend("keydown", "t1", "g")
        r.svc._send_via_backend("keydown", "c2", "g")
        assert r.svc._ledger.snapshot() == {}

    def test_the_stop_closes_it_with_the_mirrors_and_leaves_the_player_s(self, rig):
        r = rig(windows=("t1", "t2", "t3"), block=self.LETTERS)
        r.svc._ledger.open("t1", KEYBOARD, 1.0)
        r.svc._send_via_backend("keydown", "t2", "g")
        r.svc._ledger.open("t3", MIRROR, 1.0, source="t1")
        r.sent.clear()
        r.svc._fsm_close_ours()
        assert sorted(r.sent) == [("key", "t2", "Escape"), ("key", "t3", "Escape")]


class TestStamp:
    @pytest.mark.parametrize("fsm, line", [("1", "[Input] chat_ledger=on"),
                                           ("0", "[Input] chat_ledger=off (TTMT_CHAT_FSM=0)")])
    def test_the_run_loop_names_the_ledger(self, rig, monkeypatch, fsm, line):
        r = rig()
        monkeypatch.setenv("TTMT_CHAT_FSM", fsm)
        from services.input_service import InputService
        svc = InputService(
            window_manager=r.svc.window_manager,
            get_enabled_toons=lambda: [True],
            get_movement_modes=lambda: ["both"],
            get_event_queue_func=lambda: queue.Queue(),
            settings_manager=None,
        )
        logs = []
        from PySide6.QtCore import Qt
        svc.input_log.connect(logs.append, Qt.ConnectionType.DirectConnection)
        try:
            svc.start()
            end = time.monotonic() + 3
            while line not in logs and time.monotonic() < end:
                time.sleep(0.01)
        finally:
            svc.stop(wait=True)
        assert line in logs
