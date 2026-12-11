"""The sets toons are on, as the session publishes them to the router.

Only set 0 and the sets an enabled toon (in a listed game window, not on
passthru) is on are routed; the keys of any other set go to the focused game
like normal typing (KeymapManager.get_keys_for_game, InputService
._sets_in_use). The session publishes the sets past 0 per game with the
assignments they come from, and asks for the focused window's grabs to be
decided again whenever they change, and only then.
"""

import pytest

from tests.test_toon_session import make  # noqa: F401  (fixture)
from tests.toon_session_harness import StubInputService


@pytest.fixture
def rechecks(monkeypatch):
    calls = []

    def recheck_focused(self):
        calls.append(dict(self.get_sets_in_use()))

    monkeypatch.setattr(StubInputService, "recheck_focused", recheck_focused, raising=False)
    return calls


def test_wired_into_the_input_service_and_empty_on_set_0(make, rechecks):
    rig = make(windows=["a", "b"])
    assert rig.input.get_sets_in_use() == {}
    assert rechecks == []                         # set 0 is always routed: no change


def test_a_toon_onto_a_set_publishes_it_and_rechecks(make, rechecks):
    rig = make(windows=["a", "b"])
    rig.session.set_keyset("b", "t1")
    assert rig.input.get_sets_in_use() == {"ttr": frozenset({1})}
    assert rechecks == [{"ttr": frozenset({1})}]


def test_off_it_again_frees_it_and_rechecks(make, rechecks):
    rig = make(windows=["a", "b"])
    rig.session.set_keyset("b", "t1")
    rechecks.clear()
    rig.session.set_keyset("b", "t0")
    assert rig.input.get_sets_in_use() == {}
    assert rechecks == [{}]


def test_two_toons_on_one_set_count_it_once_and_the_second_changes_nothing(make, rechecks):
    rig = make(windows=["a", "b"])
    rig.session.set_keyset("a", "t1")
    rechecks.clear()
    rig.session.set_keyset("b", "t1")
    assert rig.input.get_sets_in_use() == {"ttr": frozenset({1})}
    # The assignments changed, so the session asks again; the answer is the same.
    assert rechecks == [{"ttr": frozenset({1})}]
    rechecks.clear()
    rig.session.set_keyset("a", "t0")             # b is still on it
    assert rig.input.get_sets_in_use() == {"ttr": frozenset({1})}


def test_a_toon_on_passthru_is_on_no_set(make, rechecks):
    rig = make(windows=["a", "b"])
    rig.session.set_keyset("b", "t2")
    rechecks.clear()
    rig.session.set_passthru("b", True)
    assert rig.input.get_sets_in_use() == {}
    assert rechecks == [{}]
    rig.session.set_passthru("b", False)
    assert rig.input.get_sets_in_use() == {"ttr": frozenset({2})}


def test_its_game_closing_frees_its_set(make, rechecks):
    rig = make(windows=["a", "b"])
    rig.session.set_keyset("b", "t1")
    rechecks.clear()
    rig.wm.set_windows(["a"])
    assert rig.input.get_sets_in_use() == {}
    assert rechecks == [{}]


def test_each_game_has_its_own(make, rechecks):
    rig = make(windows=["a", "b"], games={"a": "ttr", "b": "cc"})
    rig.session.set_keyset("a", "t2")
    rig.session.set_keyset("b", "c1")
    assert rig.input.get_sets_in_use() == {"ttr": frozenset({2}), "cc": frozenset({1})}


def test_a_stopped_session_routes_only_set_0(make, rechecks):
    rig = make(windows=["a", "b"])
    rig.session.set_keyset("b", "t1")
    rechecks.clear()
    rig.session._set_running(False)
    assert rig.input.get_sets_in_use() == {}


def test_the_router_reads_it_with_set_0(make):
    """InputService._sets_in_use, on what the session published."""
    from services.input_service import InputService
    rig = make(windows=["a", "b"])
    rig.session.set_keyset("b", "t1")
    reader = InputService._sets_in_use
    assert reader(rig.input, "ttr") == frozenset({0, 1})
    assert reader(rig.input, "cc") == frozenset({0})
