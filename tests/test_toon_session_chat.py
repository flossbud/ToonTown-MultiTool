"""Per-toon chat in the session: the toon's own flag, which decides in the
Per-toon chat mode; remembered by toon name like the keyset; kept, but not in
force, while the toon is on passthru."""

from tests.test_toon_session import make  # noqa: F401  (fixture)
from utils.settings_keys import (
    CHAT_HANDLING_ALL_TOONS, CHAT_HANDLING_FOCUSED_ONLY, CHAT_HANDLING_MODE,
    CHAT_HANDLING_PER_TOON,
)


def _per_toon(rig):
    rig.settings.set(CHAT_HANDLING_MODE, CHAT_HANDLING_PER_TOON)


def _effective(rig):
    return list(rig.session._get_chat_enabled()[:2])


# ── the flag ────────────────────────────────────────────────────────────────

def test_a_new_toon_is_on(make):
    rig = make(windows=["a", "b"])
    _per_toon(rig)
    assert [t.chat for t in rig.session.toons()] == [True, True]
    assert _effective(rig) == [True, True]


def test_switching_it_off_takes_the_toon_out_of_per_toon_chat(make):
    rig = make(windows=["a", "b"])
    _per_toon(rig)
    rig.spy.events.clear()
    rig.session.set_chat("b", False)
    assert rig.session.toon("b").chat is False
    assert _effective(rig) == [True, False]
    assert rig.spy.events == [("toon", "b")]
    assert any("(slot 2): chat off" in m for m in rig.logs)
    rig.session.set_chat("b", True)
    assert _effective(rig) == [True, True]


def test_a_setter_that_changes_nothing_emits_nothing(make):
    rig = make(windows=["a"])
    rig.spy.events.clear()
    rig.session.set_chat("a", True)
    rig.session.set_chat("nope", False)
    assert rig.spy.events == []


def test_the_other_modes_do_not_read_it(make):
    rig = make(windows=["a", "b"])
    rig.session.set_chat("b", False)
    rig.settings.set(CHAT_HANDLING_MODE, CHAT_HANDLING_ALL_TOONS)
    assert _effective(rig)[1] is True              # every toon chats in that mode
    rig.settings.set(CHAT_HANDLING_MODE, CHAT_HANDLING_FOCUSED_ONLY)
    assert _effective(rig) == [False, False]
    assert rig.session.toon("b").chat is False     # kept underneath


# ── passthru ────────────────────────────────────────────────────────────────

def test_on_passthru_it_cannot_be_switched_and_its_value_comes_back(make):
    rig = make(windows=["a", "b"])
    _per_toon(rig)
    rig.session.set_chat("b", False)
    rig.session.set_passthru("b", True)
    rig.session.set_chat("b", True)                # its block is disabled
    assert rig.session.toon("b").chat is False
    rig.session.set_passthru("b", False)
    assert _effective(rig) == [True, False]


def test_a_toon_on_passthru_takes_no_chat_whatever_its_flag(make):
    rig = make(windows=["a", "b"])
    _per_toon(rig)
    rig.session.set_passthru("b", True)
    assert rig.session.toon("b").chat is True
    assert _effective(rig) == [True, False]


# ── the mode ────────────────────────────────────────────────────────────────

def test_the_switch_is_shown_in_per_toon_mode_only(make):
    rig = make(windows=["a"])
    seen = []
    rig.session.features_changed.connect(lambda: seen.append(True))
    assert rig.session.chat_switch_shown() is False
    _per_toon(rig)
    assert rig.session.chat_switch_shown() is True and len(seen) == 1
    rig.settings.set(CHAT_HANDLING_MODE, CHAT_HANDLING_ALL_TOONS)
    assert rig.session.chat_switch_shown() is False and len(seen) == 2
    rig.settings.set(CHAT_HANDLING_MODE, CHAT_HANDLING_FOCUSED_ONLY)
    assert len(seen) == 2                          # no block either way


# ── remembered by toon name ─────────────────────────────────────────────────

def test_it_is_remembered_by_toon_name(make):
    rig = make()
    rig.wm.set_windows(["a"])
    rig.ttr("a", "Flossbud")
    rig.session.set_chat("a", False)
    from services.toon_prefs import ToonPrefs
    assert ToonPrefs(rig.prefs_path).get("ttr::Flossbud") == {"chat": False}


def test_it_comes_back_when_the_toon_is_named(make):
    rig = make()
    _per_toon(rig)
    rig.prefs.update("ttr::Flossbud", chat=False)
    rig.wm.set_windows(["w9"])
    assert rig.session.toon("w9").chat is True
    rig.ttr("w9", "Flossbud")
    assert rig.session.toon("w9").chat is False
    assert _effective(rig)[0] is False


def test_a_choice_before_the_name_arrives_wins_and_is_remembered(make):
    rig = make()
    rig.prefs.update("ttr::Flossbud", chat=True)
    rig.wm.set_windows(["a"])
    rig.session.set_chat("a", False)
    rig.ttr("a", "Flossbud")
    assert rig.session.toon("a").chat is False
    assert rig.prefs.get("ttr::Flossbud")["chat"] is False


def test_a_different_toon_in_the_same_window_gets_its_own(make):
    rig = make()
    rig.prefs.update("ttr::Hector", chat=False)
    rig.wm.set_windows(["a"])
    rig.ttr("a", "Flossbud")
    rig.session.set_chat("a", False)
    rig.ttr("a", "Linux")                          # nothing remembered: on
    assert rig.session.toon("a").chat is True
    rig.ttr("a", "Hector")
    assert rig.session.toon("a").chat is False
    assert rig.prefs.get("ttr::Flossbud") == {"chat": False}


def test_the_flag_follows_the_toon_when_its_slot_changes(make):
    rig = make(windows=["a", "b"])
    _per_toon(rig)
    rig.session.set_chat("b", False)
    rig.wm.set_windows(["b"])                      # a's game closed: b is slot 0
    assert rig.session._get_chat_enabled()[0] is False
