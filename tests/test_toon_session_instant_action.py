"""Instant action in the session: the per-toon flag, what InputService reads,
the focused-window caveat and the stamps."""

import pytest

from services import toon_session
from services.toon_session import (
    INSTANT_NOTE_KEYSET, INSTANT_NOTE_PLATFORM, INSTANT_NOTE_STRICT_OFF,
)
from tests.test_toon_session import make  # noqa: F401  (fixture)
from utils.settings_keys import INSTANT_ACTION_ENABLED, STRICT_TTR_SEPARATION


def _instant(rig):
    return rig.session._get_instant_action()


# ── the flag ────────────────────────────────────────────────────────────────

def test_off_by_default_and_wired_into_the_input_service(make):
    rig = make(windows=["a", "b"])
    assert [t.instant_action for t in rig.session.toons()] == [False, False]
    assert rig.input.get_instant_action() == [False] * 4


def test_turning_it_on_reaches_the_input_service_by_slot(make):
    rig = make(windows=["a", "b"])
    rig.spy.events.clear()
    rig.session.set_instant_action("b", True)
    assert rig.session.toon("b").instant_action is True
    assert rig.input.get_instant_action() == [False, True, False, False]
    assert rig.spy.events == [("toon", "b")]
    assert any("(slot 2): instant action on" in m for m in rig.logs)


def test_a_setter_that_changes_nothing_emits_nothing(make):
    rig = make(windows=["a"])
    rig.spy.events.clear()
    rig.session.set_instant_action("a", False)
    rig.session.set_instant_action("nope", True)
    assert rig.spy.events == []


def test_a_corporate_clash_toon_cannot_have_it(make):
    rig = make(windows=["a", "c"], games={"c": "cc"})
    rig.session.set_instant_action("c", True)
    assert rig.session.toon("c").instant_action is False
    assert _instant(rig) == [False] * 4
    assert rig.session.toon("c").instant_action_note == ""


def test_the_flag_follows_the_toon_when_its_slot_changes(make):
    rig = make(windows=["a", "b"])
    rig.session.set_instant_action("b", True)
    rig.wm.set_windows(["b"])                  # a's game closed: b is slot 0
    assert _instant(rig) == [True, False, False, False]


# ── the focused-window caveat ───────────────────────────────────────────────

def test_no_caveat_under_strict_separation_with_a_wasd_or_arrows_keyset(make):
    rig = make(windows=["a"])
    assert rig.session.toon("a").instant_action_note == ""


def test_strict_separation_off_gives_the_caveat_and_follows_the_setting(make):
    rig = make(windows=["a"])
    rig.spy.events.clear()
    rig.settings.set(STRICT_TTR_SEPARATION, False)
    rig.session._on_setting_changed(STRICT_TTR_SEPARATION, False)
    assert rig.session.toon("a").instant_action_note == INSTANT_NOTE_STRICT_OFF
    assert ("toon", "a") in rig.spy.events
    rig.settings.set(STRICT_TTR_SEPARATION, True)
    rig.session._on_setting_changed(STRICT_TTR_SEPARATION, True)
    assert rig.session.toon("a").instant_action_note == ""


def test_a_keyset_that_moves_with_other_keys_gives_the_caveat(make):
    rig = make(windows=["a"])
    rig.keymaps.update_set_key("ttr", 2, "forward", "i")
    rig.session.set_keyset("a", "t2")
    assert rig.session.toon("a").instant_action_note == INSTANT_NOTE_KEYSET
    rig.session.set_keyset("a", "t1")
    assert rig.session.toon("a").instant_action_note == ""


def test_an_unsupported_platform_gives_the_plain_caveat(make, monkeypatch):
    monkeypatch.setattr(toon_session.sys, "platform", "freebsd14")
    rig = make(windows=["a"])
    assert rig.session.toon("a").instant_action_note == INSTANT_NOTE_PLATFORM


# ── stamps ──────────────────────────────────────────────────────────────────

def test_start_stamps_the_seats_and_the_gap(make, capsys):
    rig = make(windows=["a", "b"])
    rig.session.set_instant_action("b", True)
    rig.logs.clear()
    capsys.readouterr()
    rig.session.activate()
    assert "[Input] instant action: seats=[2] gap=0ms" in rig.logs
    # On stdout too, whether or not the log console is recording.
    assert "[Input] instant action: seats=[2] gap=0ms" in capsys.readouterr().out.splitlines()


def test_a_toggle_line_reaches_stdout(make, capsys):
    rig = make(windows=["a"])
    capsys.readouterr()
    rig.session.set_instant_action("a", True)
    assert "[Input] Toon 1 (slot 1): instant action on" in capsys.readouterr().out


def test_a_change_of_seats_is_stamped_after_start(make):
    rig = make(windows=["a", "b"], activate=True)
    rig.logs.clear()
    rig.session.set_instant_action("a", True)
    assert "[Input] instant action: seats=[1] gap=0ms" in rig.logs
    rig.session.set_instant_action("a", False)
    assert rig.logs[-1] == "[Input] instant action: seats=[] gap=0ms"


# ── the app-wide switch ─────────────────────────────────────────────────────

def _switch(rig, on):
    rig.settings.set(INSTANT_ACTION_ENABLED, on)
    rig.session._on_setting_changed(INSTANT_ACTION_ENABLED, on)


def test_on_app_wide_when_the_setting_was_never_written(make):
    rig = make(windows=["a"])
    assert rig.session.instant_action_available() is True


def test_off_app_wide_nothing_taps_and_each_toon_keeps_its_flag(make):
    rig = make(windows=["a", "b"])
    rig.session.set_instant_action("b", True)
    fired = []
    rig.session.features_changed.connect(lambda: fired.append(1))
    _switch(rig, False)
    assert rig.session.instant_action_available() is False
    assert _instant(rig) == [False] * 4
    assert rig.session.toon("b").instant_action is True      # kept underneath
    assert fired == [1]
    _switch(rig, True)
    assert _instant(rig) == [False, True, False, False]
    assert fired == [1, 1]


def test_off_app_wide_a_toggle_still_records_the_toons_choice(make):
    rig = make(windows=["a"], settings={INSTANT_ACTION_ENABLED: False})
    rig.session.set_instant_action("a", True)
    assert rig.session.toon("a").instant_action is True
    assert _instant(rig) == [False] * 4


def test_the_switch_is_stamped(make, capsys):
    rig = make(windows=["a"], activate=True)
    rig.session.set_instant_action("a", True)
    capsys.readouterr()
    _switch(rig, False)
    out = capsys.readouterr().out.splitlines()
    assert "[Input] instant action off app-wide" in out
    assert "[Input] instant action: seats=[] gap=0ms app-wide=off" in out
