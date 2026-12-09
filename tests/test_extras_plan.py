"""The extras chooser's rules (utils/extras/plan.py, bindings.py): when the
screen shows, what each switch starts at, and what Continue writes."""

import pytest

from utils import settings_keys as sk
from utils.extras import bindings
from utils.extras import catalogue as C
from utils.extras import plan as P

ALL = C.EXTRAS
KEYS = [e.key for e in ALL]
DEFAULTS = {e.key: e.default for e in ALL}


def _plan(current=None, stored=(), presented=None, first_run=False, **kw):
    now = dict(DEFAULTS)
    now.update(current or {})
    return P.make_plan(ALL, current=now, stored=stored, presented_raw=presented,
                       first_run=first_run, **kw)


# ── the catalogue ───────────────────────────────────────────────────────────

def test_seven_extras_in_the_handoffs_order_with_the_apps_icons():
    assert KEYS == ["keep_alive", "click_sync", "instant_action", "arrange_windows",
                    "toonhq", "ttrtracker", "bigbraintown"]
    bb = C.by_key("bigbraintown")
    assert (bb.name, bb.glyph, bb.picture, bb.section) == (
        "Big Brain Town", "emblem:bigbraintown.png", "drawn:site:bigbraintown.png", "Sites")
    ia = C.by_key("instant_action")
    assert (ia.glyph, ia.colour) == ("bolt", "#2ec4c6")       # not the gold keycap
    ka = C.by_key("keep_alive")
    assert (ka.glyph, ka.colour) == ("stopwatch", "#ff9500")


def test_suggested_defaults_follow_the_handoff():
    assert DEFAULTS == {"keep_alive": False, "click_sync": False, "instant_action": True,
                        "arrange_windows": True, "toonhq": False, "ttrtracker": False,
                        "bigbraintown": False}


def test_rewritten_only_tags():
    assert [e.key for e in ALL if e.ttr_only] == ["instant_action", "ttrtracker",
                                                  "bigbraintown"]


# ── a brand-new player ──────────────────────────────────────────────────────

def test_first_launch_shows_the_suggestions():
    plan = _plan(first_run=True)
    assert (plan.reason, plan.show, plan.writes) == (P.FIRST_LAUNCH, True, True)
    assert plan.starting_values() == DEFAULTS
    assert not any(t.new or t.kept for t in plan.tiles)
    assert plan.title == "Pick your extras"
    assert plan.body.startswith("All optional.")
    assert plan.focus == "keep_alive"


def test_an_installer_choice_wins_over_the_suggestion_on_first_launch():
    """The Windows installer can switch Keep-alive on before the first run."""
    plan = _plan(first_run=True, current={"keep_alive": True}, stored={"keep_alive"})
    assert plan.tile("keep_alive").start is True


# ── an updating player ──────────────────────────────────────────────────────

def test_an_update_from_before_the_screen_keeps_what_they_had_and_marks_the_rest_new():
    plan = _plan(current={"keep_alive": True, "click_sync": False},
                 stored={"keep_alive"})
    assert (plan.reason, plan.show) == (P.UPDATE, True)
    assert [t.key for t in plan.tiles if t.new] == [
        "instant_action", "arrange_windows", "toonhq", "ttrtracker", "bigbraintown"]
    assert plan.tile("keep_alive").start is True          # kept, never reset
    assert plan.tile("click_sync").start is False          # kept (never touched)
    assert plan.tile("click_sync").kept and not plan.tile("click_sync").new
    assert plan.title == "Five new extras"
    assert plan.body.startswith("Your existing choices")
    assert plan.focus == "instant_action"                  # the first new tile


def test_a_stored_setting_counts_as_had_even_without_the_list():
    plan = _plan(current={"arrange_windows": False}, stored={"arrange_windows"})
    tile = plan.tile("arrange_windows")
    assert (tile.new, tile.kept, tile.start) == (False, True, False)


def test_an_updating_player_with_nothing_new_does_not_see_it():
    plan = _plan(presented=KEYS)
    assert (plan.reason, plan.show) == (P.ALREADY, False)


def test_a_later_extra_brings_it_back_with_only_that_one_new():
    plan = _plan(presented=[k for k in KEYS if k != "ttrtracker"],
                 current={"toonhq": True})
    assert (plan.reason, plan.show) == (P.NEW_EXTRA, True)
    assert [t.key for t in plan.tiles if t.new] == ["ttrtracker"]
    assert plan.tile("toonhq").start is True
    assert plan.title == "One new extra"


def test_a_player_who_saw_six_is_shown_big_brain_town_alone_switched_off():
    six = [k for k in KEYS if k != "bigbraintown"]
    plan = _plan(presented=six, stored={"toonhq"}, current={"toonhq": True})
    assert (plan.reason, plan.show) == (P.NEW_EXTRA, True)
    assert [t.key for t in plan.tiles if t.new] == ["bigbraintown"]
    assert plan.tile("bigbraintown").start is False
    assert plan.focus == "bigbraintown" and plan.title == "One new extra"


def test_question_1_is_one_constant(monkeypatch):
    monkeypatch.setattr(P, "SHOW_FOR_NEW_EXTRA", False)
    plan = _plan(presented=[k for k in KEYS if k != "ttrtracker"])
    assert (plan.reason, plan.show) == (P.ALREADY, False)


@pytest.mark.parametrize("raw", ["keep_alive", 5, {"keep_alive": True}])
def test_an_unreadable_list_reads_as_absent(raw):
    assert P.presented_list(raw) is None
    assert _plan(presented=raw).reason == P.UPDATE


def test_junk_in_the_list_is_ignored():
    assert P.presented_list(["keep_alive", 3, None, "click_sync"]) == ("keep_alive", "click_sync")


# ── switches ────────────────────────────────────────────────────────────────

def test_force_shows_it_and_writes():
    plan = _plan(presented=KEYS, force="1")
    assert (plan.reason, plan.show, plan.writes) == (P.FORCED, True, True)


def test_dry_shows_it_and_writes_nothing():
    plan = _plan(presented=KEYS, force="dry")
    assert (plan.reason, plan.show, plan.writes) == (P.FORCED, True, False)


def test_zero_never_shows_it():
    plan = _plan(first_run=True, force="0")
    assert (plan.reason, plan.show) == (P.OFF, False)


def test_headless_skips_it_unless_forced():
    assert _plan(first_run=True, headless=True).reason == P.HEADLESS
    assert _plan(first_run=True, headless=True, force="1").show is True


def test_self_check_never_shows_it_even_forced():
    plan = _plan(first_run=True, force="1", self_check=True)
    assert (plan.reason, plan.show) == (P.HEADLESS, False)


# ── notes and copy ──────────────────────────────────────────────────────────

def test_keep_alive_switched_on_here_says_a_confirmation_follows():
    plan = _plan(first_run=True)
    tile = plan.tile("keep_alive")
    assert P.note_for(plan, tile, False) == (C.by_key("keep_alive").note, P.NOTE_WARN)
    assert P.note_for(plan, tile, True) == (C.KEEP_ALIVE_CONFIRM_NOTE, P.NOTE_WARN)


def test_no_confirmation_note_once_consent_was_given():
    plan = _plan(first_run=True, keep_alive_consented=True)
    assert P.note_for(plan, plan.tile("keep_alive"), True)[0] == C.by_key("keep_alive").note


def test_a_kept_extra_without_a_note_says_so():
    plan = _plan(stored={"keep_alive", "instant_action"})
    assert P.note_for(plan, plan.tile("instant_action"), True) == (C.KEPT_NOTE, P.NOTE_KEPT)
    assert P.note_for(plan, plan.tile("arrange_windows"), True) == ("", "")


def test_the_footer_names_the_real_settings_cards():
    plan = _plan(first_run=True)
    assert P.sections(plan) == ["Features", "Games", "Sites"]
    assert P.footer_html(plan, plan.starting_values()) == (
        "Change these any time in <b>Settings › Features</b>, <b>Games</b> "
        "and <b>Sites</b>.")


def test_the_footer_warns_of_sign_in_for_the_sites_switched_on():
    plan = _plan(first_run=True)
    values = dict(plan.starting_values(), toonhq=True, ttrtracker=True)
    assert P.footer_html(plan, values).startswith(
        "Next you’ll sign in to ToonHQ and TTR Tracker. ")


def test_a_site_with_no_sign_in_gets_no_step_and_no_sign_in_line():
    plan = _plan(first_run=True)                 # even if nobody said it is connected
    values = dict(plan.starting_values(), bigbraintown=True)
    assert P.sites_on(plan, values) == []
    assert P.footer_html(plan, values).startswith("Change these any time")
    values.update(ttrtracker=True)
    assert P.sites_on(plan, values) == ["ttrtracker"]
    assert P.footer_html(plan, values).startswith("Next you’ll sign in to TTR Tracker. ")
    assert bindings.connected(_Settings(), None, "bigbraintown") is True
    assert bindings.connected(_Settings(), None, "ttrtracker") is False


def test_a_site_already_signed_in_gets_no_setup_step():
    plan = _plan(stored={"toonhq"}, current={"toonhq": True}, connected=["toonhq"])
    assert P.sites_on(plan, {"toonhq": True, "ttrtracker": True}) == ["ttrtracker"]


def test_without_the_sites_only_features_is_named():
    extras = [e for e in ALL if e.key not in C.SITES and e.key != "arrange_windows"]
    plan = P.make_plan(extras, current=DEFAULTS, stored=(), presented_raw=None,
                       first_run=True)
    assert P.footer_html(plan, DEFAULTS) == (
        "Change these any time in <b>Settings › Features</b>.")


# ── Continue ────────────────────────────────────────────────────────────────

def test_continue_writes_only_what_changed_and_lists_every_tile():
    plan = _plan(first_run=True, current={"instant_action": True, "arrange_windows": True})
    values = dict(plan.starting_values(), click_sync=True)
    res = P.result(plan, values, dict(DEFAULTS))
    assert res.changes == {"click_sync": True}
    assert res.presented == tuple(KEYS)
    assert (res.consent_needed, res.sites) == (False, ())


def test_continue_keeps_keys_of_extras_this_build_did_not_show():
    plan = P.make_plan([e for e in ALL if e.key != "toonhq"], current=DEFAULTS,
                       stored=(), presented_raw=["gone_extra"], first_run=False)
    res = P.result(plan, plan.starting_values(), DEFAULTS)
    assert res.presented[0] == "gone_extra"
    assert "toonhq" not in res.presented


def test_keep_alive_on_without_consent_asks_for_it():
    plan = _plan(first_run=True)
    res = P.result(plan, dict(plan.starting_values(), keep_alive=True), DEFAULTS)
    assert res.consent_needed is True


# ── bindings: each extra's real setting ─────────────────────────────────────

class _Settings:
    def __init__(self, data=None, loaded=()):
        self.data = dict(data or {})
        self.loaded_keys = frozenset(loaded)

    def get(self, key, default=None):
        return self.data.get(key, default)

    def set(self, key, value):
        self.data[key] = value


class _Available:
    def __init__(self, on):
        self.on = on

    def available(self):
        return self.on


def test_extras_that_cannot_work_here_are_not_offered():
    keys = [e.key for e in bindings.offered(_Available(False), _Available(False))]
    assert keys == ["keep_alive", "click_sync", "instant_action"]
    assert len(bindings.offered(_Available(True), _Available(True))) == 7


def test_current_reads_the_apps_settings_and_defaults():
    s = _Settings({sk.CLICK_SYNC_ENABLED: True,
                   sk.WEB_PANELS_SITES: {"toonhq": {"show_on_strips": False}}})
    now = bindings.current(s)
    assert now == {"keep_alive": False, "click_sync": True, "instant_action": True,
                   "arrange_windows": True, "toonhq": False, "ttrtracker": True,
                   "bigbraintown": False}           # a site with no sign-in starts off


def test_stored_is_what_the_file_held_at_start():
    s = _Settings({sk.WEB_PANELS_SITES: {"toonhq": {"show_on_strips": True}, "ttrtracker": 3}},
                  loaded={sk.KEEP_ALIVE_ENABLED, sk.WEB_PANELS_SITES, "theme"})
    assert bindings.stored(s) == {"keep_alive", "toonhq"}


def test_write_sets_each_extras_own_key():
    s = _Settings()
    calls = []

    class Panels:
        def set_show_on_strips(self, sid, on):
            calls.append((sid, on))

    for key in KEYS:
        bindings.write(s, Panels(), key, True)
    assert s.data == {sk.KEEP_ALIVE_ENABLED: True, sk.CLICK_SYNC_ENABLED: True,
                      sk.INSTANT_ACTION_ENABLED: True, sk.ARRANGE_WINDOWS: True}
    assert calls == [("toonhq", True), ("ttrtracker", True), ("bigbraintown", True)]
