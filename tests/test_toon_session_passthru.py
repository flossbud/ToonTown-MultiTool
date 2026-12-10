"""Passthru in the session: a toon on no keyset. It reads as not enabled to
the router, its keyset is kept for when it comes off, the router releases
held keys before the change and decides the focused window's grabs again
after it, and it is remembered per toon and per profile seat."""

import pytest

from services.toon_prefs import ToonPrefs
from tests.test_toon_session import make  # noqa: F401  (fixture)
from tests.toon_session_harness import FakeProfiles, StubInputService, profile


@pytest.fixture
def routed(monkeypatch):
    """The stub input service with the two calls passthru makes, recorded
    with what the router reads as enabled at the time."""
    calls = []

    def reroute_after(self, change):
        calls.append(("release", list(self.kwargs["get_enabled_toons"]())))
        change()
        calls.append(("after", list(self.kwargs["get_enabled_toons"]())))

    def recheck_focused(self):
        calls.append(("recheck", list(self.get_passthru())))

    monkeypatch.setattr(StubInputService, "reroute_after", reroute_after, raising=False)
    monkeypatch.setattr(StubInputService, "recheck_focused", recheck_focused, raising=False)
    return calls


def _started(rig):
    rig.session._set_running(True)
    return rig


# ── the flag ────────────────────────────────────────────────────────────────

def test_off_by_default_and_wired_into_the_input_service(make):
    rig = make(windows=["a", "b"])
    assert [t.passthru for t in rig.session.toons()] == [False, False]
    assert rig.input.get_passthru() == [False] * 4


def test_on_passthru_a_toon_is_not_routed_to_and_keeps_its_keyset(make, routed):
    rig = _started(make(windows=["a", "b"]))
    rig.session.set_keyset("b", "t2")
    rig.spy.events.clear()
    routed.clear()
    rig.session.set_passthru("b", True)
    toon = rig.session.toon("b")
    assert (toon.passthru, toon.keyset_id) == (True, "t2")
    assert rig.input.get_passthru() == [False, True, False, False]
    assert rig.session._get_enabled_toons() == [True, False, False, False]
    assert rig.session._get_keymap_assignments()[1] == 2      # kept for after
    # Held keys are released while b still reads as enabled; then it is not,
    # and the focused window's grabs are decided again.
    assert routed == [("release", [True, True, False, False]),
                      ("recheck", [False, True, False, False]),
                      ("after", [True, False, False, False])]
    assert rig.spy.events == [("toon", "b")]
    assert any("(slot 2): passthru on" in m for m in rig.logs)


def test_its_chat_is_not_sent_either(make):
    rig = _started(make(windows=["a", "b"]))
    rig.session.set_passthru("b", True)
    assert rig.session._get_chat_enabled()[1] is False


def test_any_keyset_takes_it_off_passthru_even_its_own(make, routed):
    rig = _started(make(windows=["a"]))
    rig.session.set_keyset("a", "t1")
    rig.session.set_passthru("a", True)
    routed.clear()
    rig.session.set_keyset("a", "t1")                       # the same keyset
    toon = rig.session.toon("a")
    assert (toon.passthru, toon.keyset_id) == (False, "t1")
    assert routed[0] == ("release", [False, False, False, False])
    assert rig.session._get_enabled_toons()[0] is True
    rig.session.set_passthru("a", True)
    rig.session.set_keyset("a", "t2")                       # another one
    toon = rig.session.toon("a")
    assert (toon.passthru, toon.keyset_id) == (False, "t2")


def test_a_setter_that_changes_nothing_emits_nothing(make, routed):
    rig = make(windows=["a"])
    rig.spy.events.clear()
    rig.session.set_passthru("a", False)
    rig.session.set_passthru("nope", True)
    rig.session.set_keyset("a", rig.session.toon("a").keyset_id)
    assert rig.spy.events == [] and routed == []


def test_without_the_reroute_hook_the_change_still_happens(make):
    rig = _started(make(windows=["a"]))
    rig.session.set_passthru("a", True)
    assert rig.session.toon("a").passthru is True


def test_it_follows_the_toon_when_its_slot_changes(make, routed):
    rig = make(windows=["a", "b"])
    rig.session.set_passthru("b", True)
    routed.clear()
    rig.wm.set_windows(["b"])                  # a's game closed: b is slot 0
    assert rig.input.get_passthru() == [True, False, False, False]
    assert routed == [("recheck", [True, False, False, False])]


# ── remembered ──────────────────────────────────────────────────────────────

def test_it_is_remembered_per_toon_and_comes_back_with_its_name(make, routed):
    rig = make()
    rig.wm.set_windows(["a"])
    rig.ttr("a", "Flossbud")
    rig.session.set_keyset("a", "t2")
    assert ToonPrefs(rig.prefs_path).get("ttr::Flossbud") == {"keyset_id": "t2"}
    rig.session.set_passthru("a", True)
    assert ToonPrefs(rig.prefs_path).get("ttr::Flossbud") == {
        "keyset_id": "t2", "passthru": True}
    other = make()
    other.prefs.update("ttr::Flossbud", keyset_id="t2", passthru=True)
    other.wm.set_windows(["w9"])
    routed.clear()
    other.ttr("w9", "Flossbud")
    toon = other.session.toon("w9")
    assert (toon.passthru, toon.keyset_id) == (True, "t2")
    # The name comes after the window had the focus: routing looks again.
    assert ("recheck", [True, False, False, False]) in routed
    other.session.set_passthru("w9", False)
    assert ToonPrefs(other.prefs_path).get("ttr::Flossbud") == {
        "keyset_id": "t2", "passthru": False}


def test_a_different_toon_in_the_same_window_starts_off_passthru(make):
    rig = make(windows=["a"])
    rig.ttr("a", "Flossbud")
    rig.session.set_passthru("a", True)
    rig.ttr("a", "Hector")
    assert rig.session.toon("a").passthru is False


def test_a_refresh_carries_it(make):
    rig = make(windows=["a"])
    rig.session.set_passthru("a", True)
    rig.session.refresh()
    rig.wm.set_windows(["a"])
    assert rig.session.toon("a").passthru is True


def test_it_is_saved_per_seat_with_the_active_profile_and_loaded_from_it(make):
    profiles = FakeProfiles({0: profile([True, True], passthru=[False, True]),
                             1: profile([True, True])})
    rig = make(windows=["a", "b"], profiles=profiles)
    rig.session.load_profile(0)
    assert [t.passthru for t in rig.session.toons()] == [False, True]
    rig.session.set_passthru("a", True)
    assert profiles.saved_passthru[-1] == [True, True, False, False]
    rig.session.load_profile(1)                            # a profile without it
    assert [t.passthru for t in rig.session.toons()] == [False, False]


# ── any change to what the router reads ─────────────────────────────────────

def test_a_toon_put_on_another_keyset_has_the_focused_window_s_grabs_decided_again(make, routed):
    """The focused toon's keyset decides whether its window's keys are
    withheld at all (a keyset that is neither WASD nor the arrows is not), so
    a keyset chosen from a strip, which leaves the focus on the game, must be
    decided again at once, not at the next focus change."""
    rig = _started(make(windows=["a", "b"]))
    routed.clear()
    rig.session.set_keyset("a", "t2")
    assert rig.session._get_keymap_assignments()[0] == rig.session._keysets.index(
        "ttr", "t2")
    assert [c for c in routed if c[0] == "recheck"], routed

