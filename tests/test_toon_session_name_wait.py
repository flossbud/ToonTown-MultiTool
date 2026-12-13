"""The name wait at a start (services/toon_session.py, NAME_WAIT_S).

A toon is on the lowest keyset, off passthru, until its name brings back
the seat remembered for it. At a start, keys held or pressed meanwhile drove
it on that seat (case Q, R1). So a toon seen before its game's first name
scan has answered is routed nothing from another window until its name is
in, the scan has answered for it, the player picks its seat, or the bound
has passed; only while toon_session.json holds a seat that differs from the
default and no profile is in force. Its own window keeps its own keys.

When it stops waiting because of its name, the scan or the bound, and when
a name restores a seat, the router decides the held keys again for it
(redecide_holds; tests/test_input_seat_redecide.py). A seat the player
picks does not.
"""
from __future__ import annotations

import time

import pytest

from tests.test_toon_session import make, pump  # noqa: F401  (fixtures)
from tests.toon_session_harness import profile, FakeProfiles


def _rig(make, saved=None, settings=None, **kw):
    rig = make(settings=settings, **kw)
    for identity, fields in (saved or {}).items():
        rig.prefs.update(identity, **fields)
    rig.redecided = []
    rig.input.redecide_holds = rig.redecided.append
    return rig


def _waiting(rig):
    return [i + 1 for i, on in enumerate(rig.session._slot_waiting) if on]


def _routed(rig):
    return [i + 1 for i, on in enumerate(rig.session._get_enabled_toons()) if on]


BRAVO_ON_ARROWS = {"ttr::Bravo": {"keyset_id": "t1"}}


def test_toons_seen_before_the_first_scan_wait_when_a_saved_seat_differs(make):
    rig = _rig(make, BRAVO_ON_ARROWS)
    rig.wm.set_windows(["a", "b", "c"])
    assert _waiting(rig) == [1, 2, 3]
    assert _routed(rig) == []


def test_the_focused_toon_keeps_its_own_keys(make):
    rig = _rig(make, BRAVO_ON_ARROWS)
    rig.wm.active = "a"
    rig.wm.set_windows(["a", "b"])
    assert _waiting(rig) == [1, 2]
    assert _routed(rig) == [1]
    # Its grabs follow its seat as before: it does not read as passthru.
    assert rig.session._get_passthru()[:2] == [False, False]


def test_chat_is_not_routed_to_a_waiting_toon(make):
    rig = _rig(make, BRAVO_ON_ARROWS)
    rig.wm.active = "a"
    rig.wm.set_windows(["a", "b"])
    assert rig.session._get_chat_enabled()[1] is False


@pytest.mark.parametrize("saved", [
    {},                                                    # nothing saved
    {"ttr::Bravo": {"keyset_id": "t0"}},                   # the default
    {"ttr::Bravo": {"keyset_id": "gone"}},                 # not a keyset any more
    {"ttr::Bravo": {"counters_locked": True}},             # no seat at all
])
def test_no_wait_when_no_name_can_change_a_seat(make, saved):
    rig = _rig(make, saved)
    rig.wm.set_windows(["a", "b"])
    assert _waiting(rig) == []
    assert _routed(rig) == [1, 2]


def test_a_saved_passthru_differs_from_the_default(make):
    rig = _rig(make, {"ttr::Charlie": {"passthru": True}})
    rig.wm.set_windows(["a"])
    assert _waiting(rig) == [1]


def test_no_wait_under_a_profile(make):
    rig = _rig(make, BRAVO_ON_ARROWS, profiles=FakeProfiles([profile([True] * 4)]))
    rig.session._active_profile = 0
    rig.wm.set_windows(["a", "b"])
    assert _waiting(rig) == []


def test_no_wait_when_the_game_s_names_are_switched_off(make):
    rig = _rig(make, BRAVO_ON_ARROWS, settings={"enable_companion_app": False})
    rig.wm.set_windows(["a", "b"])
    assert _waiting(rig) == []


def test_a_name_ends_the_wait_and_its_held_keys_are_decided_again(make):
    rig = _rig(make, BRAVO_ON_ARROWS)
    rig.wm.set_windows(["a", "b"])
    rig.ttr("b", "Bravo")
    assert rig.session.toon("b").keyset_id == "t1"           # its seat came back
    assert _waiting(rig) == [1]
    assert _routed(rig) == [2]
    assert rig.redecided == ["b"]


def test_a_name_with_the_default_seat_ends_the_wait_too(make):
    rig = _rig(make, BRAVO_ON_ARROWS)
    rig.wm.set_windows(["a", "b"])
    rig.ttr("a", "Alpha")
    assert _waiting(rig) == [2]
    assert rig.redecided == ["a"]


def test_the_scan_s_whole_answer_without_a_name_ends_the_wait(make):
    rig = _rig(make, BRAVO_ON_ARROWS)
    rig.wm.set_windows(["a", "b"])
    rig.ttr("b", None)
    assert _waiting(rig) == [1]
    assert rig.redecided == ["b"]


def test_a_partial_answer_without_its_name_does_not_end_the_wait(make):
    rig = _rig(make, BRAVO_ON_ARROWS)
    rig.wm.set_windows(["a", "b"])
    s = rig.session
    s._apply_ttr_data((s._refresh_gen, ["a", "b"],
                       (["Alpha", None], [""] * 2, [None] * 2, [None] * 2, [None] * 2,
                        [None] * 2, [None] * 2, [None] * 2), False))
    assert _waiting(rig) == [2]
    assert rig.redecided == ["a"]


def test_the_bound_ends_the_wait(make, qapp, monkeypatch):
    monkeypatch.setattr("services.toon_session.ToonSession.NAME_WAIT_S", 0.2)
    rig = _rig(make, BRAVO_ON_ARROWS)
    rig.wm.set_windows(["a", "b"])
    assert _waiting(rig) == [1, 2]
    t0 = time.monotonic()
    assert pump(qapp, lambda: _waiting(rig) == [])
    assert time.monotonic() - t0 >= 0.15
    assert sorted(rig.redecided) == ["a", "b"]
    assert _routed(rig) == [1, 2]


def test_an_answer_after_the_deadline_before_the_bound_fires_still_ends_the_wait(make):
    """The bound's pass can run after the deadline (a timer fires late). The
    scan's whole answer landing in between still ends the wait: the router
    decides the held keys again for that toon, then the bound's pass does
    for the toon still waiting. Each once (case Q3, 1 run in 5)."""
    rig = _rig(make, BRAVO_ON_ARROWS)
    rig.wm.set_windows(["a", "b"])
    s = rig.session
    passed = time.monotonic() - 0.05
    for wid in ("a", "b"):
        s._toons[wid].name_wait_until = passed          # the deadline is behind us
    rig.ttr("b", None)                                  # the request timed out: no name
    assert rig.redecided == ["b"]
    s._end_name_waits()                                 # the bound's pass, late
    assert rig.redecided == ["b", "a"]
    assert _waiting(rig) == [] and _routed(rig) == [1, 2]


def test_the_wait_lasts_until_its_bound_ends_it_not_by_the_clock_alone(make):
    """A toon whose deadline has passed is still waiting until the bound's
    pass ends it: the one place that reads the clock is the one that has
    its keys decided again."""
    rig = _rig(make, BRAVO_ON_ARROWS)
    rig.wm.set_windows(["a", "b"])
    s = rig.session
    for wid in ("a", "b"):
        s._toons[wid].name_wait_until = time.monotonic() - 0.05
    s._publish()                                        # anything else publishing
    assert _waiting(rig) == [1, 2] and rig.redecided == []
    s._end_name_waits()
    assert _waiting(rig) == [] and sorted(rig.redecided) == ["a", "b"]


def test_the_bound_is_a_precise_timer(make):
    from PySide6.QtCore import Qt
    rig = _rig(make, BRAVO_ON_ARROWS)
    assert rig.session._name_wait_timer.timerType() == Qt.PreciseTimer


def test_a_seat_the_player_picks_ends_the_wait_without_a_new_decision(make):
    rig = _rig(make, BRAVO_ON_ARROWS)
    rig.wm.set_windows(["a", "b"])
    rig.session.set_keyset("b", "t2")
    assert _waiting(rig) == [1]
    assert rig.redecided == []


def test_a_toon_seen_after_the_first_scan_does_not_wait(make):
    rig = _rig(make, BRAVO_ON_ARROWS)
    rig.wm.set_windows(["a"])
    rig.ttr("a", "Alpha")
    rig.wm.set_windows(["a", "b"])
    assert _waiting(rig) == []


def test_a_name_that_restores_a_seat_after_the_wait_has_the_keys_decided_again(make):
    """c without b: the toon did not wait (it came after the first scan), and
    its name changes its seat while a key may be held."""
    rig = _rig(make, BRAVO_ON_ARROWS)
    rig.wm.set_windows(["a"])
    rig.ttr("a", "Alpha")
    rig.wm.set_windows(["a", "b"])
    rig.redecided.clear()
    rig.ttr("b", "Bravo")
    assert rig.session.toon("b").keyset_id == "t1"
    assert rig.redecided == ["b"]


def test_a_name_that_keeps_the_seat_after_the_wait_changes_nothing(make):
    rig = _rig(make, BRAVO_ON_ARROWS)
    rig.wm.set_windows(["a"])
    rig.ttr("a", "Alpha")
    rig.redecided.clear()
    rig.ttr("a", "Alpha")
    assert rig.redecided == []


def test_nothing_is_decided_again_while_the_broadcast_is_stopped(make):
    rig = _rig(make, BRAVO_ON_ARROWS)
    rig.wm.set_windows(["a", "b"])
    rig.session._running = False
    rig.ttr("b", "Bravo")
    assert rig.redecided == []


def test_the_stamp_says_which_seats_wait(make):
    rig = _rig(make, BRAVO_ON_ARROWS, activate=True)
    rig.wm.set_windows(["a", "b"])
    rig.ttr("a", "Alpha")
    rig.ttr("b", "Bravo")
    stamps = [m for m in rig.logs if m.startswith("[Input] name wait:")]
    assert stamps[0].startswith("[Input] name wait: seats=[1, 2]")
    assert stamps[-1].startswith("[Input] name wait: seats=[]")
