"""The flag routes the launcher's view, and says so in the log."""
import os
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("TTMT_NO_VENV_REEXEC", "1")

import pytest
from unittest.mock import MagicMock

from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QLabel

import utils.motion as motion
from utils.widgets.grandstand.draft import MODE_ADD, MODE_EDIT, AccountDraft
from utils.widgets.grandstand.model import RosterEntry
from utils.widgets.grandstand.party import LaunchParty
from utils.widgets.grandstand.view import (
    COLLAPSE_FADE_MS, COLLAPSE_MS, HERO_H, MILESTONE, PAGE_ROSTER, PAGE_SHEET,
    SELECTOR_H, SHEET_STAMP_PREFIX, SLOT_SHELF, STAMP_PREFIX, GrandstandView,
    grandstand_enabled,
)


@pytest.fixture(autouse=True)
def _fresh_stamp(monkeypatch):
    """Each test sees the startup line as if its view were the process's
    first (the view emits it only when it changes)."""
    import utils.widgets.grandstand.view as view
    monkeypatch.setattr(view, "_last_stamp", None)


def test_flag_defaults_off(monkeypatch):
    """Inside the suite: conftest pins the default off, so every test written
    before Grandstand became the default still means what it said."""
    monkeypatch.delenv("TTMT_GRANDSTAND", raising=False)
    assert grandstand_enabled() is False


def test_grandstand_is_the_shipped_default(monkeypatch,
                                           _previous_launcher_unless_asked):
    """A build with nothing set opens on Grandstand; 0 is the way back."""
    import utils.widgets.grandstand.view as view
    assert _previous_launcher_unless_asked is True       # what ships
    monkeypatch.setattr(view, "GRANDSTAND_DEFAULT", True)
    monkeypatch.delenv("TTMT_GRANDSTAND", raising=False)
    assert grandstand_enabled() is True
    monkeypatch.setenv("TTMT_GRANDSTAND", "")
    assert grandstand_enabled() is True
    monkeypatch.setenv("TTMT_GRANDSTAND", "0")
    assert grandstand_enabled() is False
    monkeypatch.setenv("TTMT_GRANDSTAND", "1")
    assert grandstand_enabled() is True


def test_the_stamp_says_default_when_nothing_selected_it(qapp, monkeypatch, capsys):
    monkeypatch.setenv("TTMT_NEXT_UI", "0")          # the classic window
    monkeypatch.delenv("TTMT_GRANDSTAND", raising=False)
    GrandstandView(LaunchParty(None))
    assert ("[Grandstand] view active — default, TTMT_GRANDSTAND=0 restores the "
            "previous launcher (milestone 1)") in capsys.readouterr().out


@pytest.mark.parametrize("value,expected", [("1", True), ("0", False), ("", False)])
def test_flag_reads_the_env_var(monkeypatch, value, expected):
    monkeypatch.setenv("TTMT_GRANDSTAND", value)
    assert grandstand_enabled() is expected


def test_init_emits_the_startup_stamp(qapp, monkeypatch):
    """Running-code proof: never let the operator validate without evidence
    of which path is live. A human greps this exact line during live
    validation, so it is pinned verbatim, not by prefix."""
    monkeypatch.setenv("TTMT_NEXT_UI", "0")          # the classic window
    monkeypatch.setenv("TTMT_GRANDSTAND", "1")
    lines = []
    GrandstandView(LaunchParty(None), log=lines.append)
    assert lines, "no stamp emitted"
    assert lines[0] == (
        f"{STAMP_PREFIX} — TTMT_GRANDSTAND=1 (milestone {MILESTONE})")
    assert lines[0] == "[Grandstand] view active — TTMT_GRANDSTAND=1 (milestone 1)"


def test_init_emits_the_startup_stamp_to_stdout_too(qapp, capsys, monkeypatch):
    """M2 (re-review): self._log alone only reaches the Debug tab, which
    drops it unless logging is switched on, so live validation could never
    confirm the flagged path from a plain startup. Printed plainly, like
    the sheet stamps and utils/toon_renders.py."""
    monkeypatch.setenv("TTMT_NEXT_UI", "0")          # the classic window
    monkeypatch.setenv("TTMT_GRANDSTAND", "1")
    GrandstandView(LaunchParty(None))   # default log: a no-op lambda
    out = capsys.readouterr().out
    assert "[Grandstand] view active — TTMT_GRANDSTAND=1 (milestone 1)" in out


def test_a_rebuilt_view_does_not_repeat_the_stamp(qapp, capsys, monkeypatch):
    """The launcher rebuilds its view when the keyring probe finishes: one
    line per process, not one per view, so a live check reads it once."""
    monkeypatch.setenv("TTMT_GRANDSTAND", "1")
    lines = []
    GrandstandView(LaunchParty(None), log=lines.append)
    GrandstandView(LaunchParty(None), log=lines.append)
    stamps = [l for l in lines if l.startswith(STAMP_PREFIX)]
    assert len(stamps) == 1
    assert capsys.readouterr().out.count(STAMP_PREFIX) == 1


def test_a_changed_stamp_is_emitted_again(qapp, capsys, monkeypatch):
    """A different line means a different shell or launcher: say so."""
    import utils.widgets.grandstand.view as view
    lines = []
    GrandstandView(LaunchParty(None), log=lines.append)
    monkeypatch.setattr(view, "startup_stamp", lambda: f"{STAMP_PREFIX} — elsewhere")
    GrandstandView(LaunchParty(None), log=lines.append)
    stamps = [l for l in lines if l.startswith(STAMP_PREFIX)]
    assert len(stamps) == 2 and stamps[1].endswith("elsewhere")


def test_stack_fits_the_content_band(qapp):
    """main.py: 860 - HEADER_H(112) - NAV_BAND_H(60) = 688, no scrolling."""
    v = GrandstandView(LaunchParty(None))
    v.resize(880, 688)
    v.show()
    qapp.processEvents()
    assert v.selector.height() == SELECTOR_H
    assert v.hero.height() == HERO_H
    assert v.shelf.height() > 0
    total = (v.selector.height() + v.hero.height() + v.shelf.height())
    assert total <= 688


def test_set_accounts_is_callable_before_any_wiring(qapp):
    v = GrandstandView(LaunchParty(None))
    v.set_accounts("ttr", [])
    v.set_account_state("ttr", "nobody", "idle")   # unknown id must not raise


def test_theme_is_forwarded_to_the_crew_lineup(qapp):
    v = GrandstandView(LaunchParty(None))

    v.apply_theme(False)

    assert v.hero.crew_area._is_dark is False


def test_declares_every_signal_the_spec_names(qapp):
    v = GrandstandView(LaunchParty(None))
    for name in ("game_changed", "party_changed", "star_changed",
                 "launch_requested", "party_launch_requested", "edit_requested",
                 "cancel_requested", "quit_requested", "enter_2fa_requested",
                 "retry_requested", "add_account_requested", "manage_requested",
                 "official_launcher_requested",
                 "account_save_requested", "account_remove_requested",
                 "toon_chosen"):
        assert hasattr(v, name), f"missing signal {name}"


def test_layout_mode_does_not_resurrect_the_old_launcher(qapp, monkeypatch):
    """main.py calls this on resize; on the flagged path it must do nothing."""
    monkeypatch.setenv("TTMT_GRANDSTAND", "1")
    from utils.settings_manager import SettingsManager
    from tabs.launch_tab import LaunchTab
    tab = LaunchTab(settings_manager=SettingsManager())
    try:
        assert getattr(tab, "_sections_container", None) is None
        for mode in ("full", "compact", "full"):
            tab.set_layout_mode(mode)
            assert getattr(tab, "_sections_container", None) is None
    finally:
        tab.shutdown()


def _probe_handled(tab, qapp, limit_s=10.0):
    """LaunchTab starts the keyring probe on a thread, and its result
    rebuilds the launcher (_on_keyring_probe_complete -> _build_ui): a new
    GrandstandView, or a new sections container. A widget added to a shown
    parent is shown by a call Qt queues for the next event pass, so a check
    made one processEvents() after show() could read the launcher the probe
    was replacing (it failed that way under load, whenever the probe was
    done before the test's processEvents()). Wait until the probe has been
    handled: its thread is cleared only after its result has run (the
    result, the thread's quit and its finished signal are queued in that
    order). The limit is for a probe that never answers, not a timing."""
    end = time.monotonic() + limit_s
    while tab._probe_thread is not None and time.monotonic() < end:
        qapp.processEvents()
        time.sleep(0.005)
    assert tab._probe_thread is None, "the keyring probe did not finish"


def test_legacy_sections_are_hidden_on_the_flagged_path(qapp, monkeypatch):
    """Live-validated defect: both LaunchSections were parented to the scroll
    widget unconditionally and, being in no layout, painted at (0,0) over the
    Grandstand stack. The container test could not see this — the sections are
    visible independently of the container."""
    monkeypatch.setenv("TTMT_GRANDSTAND", "1")
    from utils.settings_manager import SettingsManager
    from tabs.launch_tab import LaunchTab
    tab = LaunchTab(settings_manager=SettingsManager())
    try:
        _probe_handled(tab, qapp)                        # the launcher after its rebuild
        tab.show()
        qapp.processEvents()
        assert tab.grandstand.isVisible() is True        # the baseline is real
        assert tab.ttr_section.isVisible() is False
        assert tab.cc_section.isVisible() is False
        for mode in ("full", "compact", "full"):
            tab.set_layout_mode(mode)
            tab.refresh_theme()
            qapp.processEvents()
            assert tab.ttr_section.isVisible() is False
            assert tab.cc_section.isVisible() is False
    finally:
        tab.shutdown()
        tab.close()


def test_legacy_sections_still_show_when_the_flag_is_off(qapp, monkeypatch):
    """The other direction: with the flag unset the old launcher is untouched."""
    monkeypatch.delenv("TTMT_GRANDSTAND", raising=False)
    from utils.settings_manager import SettingsManager
    from tabs.launch_tab import LaunchTab
    tab = LaunchTab(settings_manager=SettingsManager())
    try:
        _probe_handled(tab, qapp)                        # the launcher after its rebuild
        tab.show()
        qapp.processEvents()
        assert tab.ttr_section.isVisible() is True
        assert tab.cc_section.isVisible() is True
    finally:
        tab.shutdown()
        tab.close()


def test_populated_demo_fixtures_feed_the_grandstand_shelf(
        qapp, monkeypatch):
    """With both flags set the shelf shows the fixture accounts, and each
    card carries its fixture state — the way every card state is put on
    screen for milestone validation."""
    monkeypatch.setenv("TTMT_GRANDSTAND", "1")
    monkeypatch.setenv("TTMT_DEMO_LAUNCH_TAB", "populated")
    from tabs.launch_tab import LaunchTab
    from utils.launch_tab_demo_mode import get_demo_fixtures

    monkeypatch.setattr(LaunchTab, "_start_keyring_probe", lambda self: None)
    cred = MagicMock(keyring_available=True, keyring_probe_pending=False)
    cred.get_accounts_metadata.return_value = []
    settings = MagicMock()
    settings.get.side_effect = lambda _key, default=None: default
    tab = LaunchTab(cred_manager=cred, settings_manager=settings)
    try:
        fixtures = get_demo_fixtures()
        assert fixtures is not None
        for game in ("ttr", "cc"):
            if tab.grandstand.active_game() != game:
                tab.grandstand.selector.game_clicked.emit(game)
            cards = tab.grandstand.shelf.cards()
            assert [(card.entry().label, card.state()) for card in cards] == [
                (fixture["label"], fixture["state"])
                for fixture in fixtures[game]
            ]
        # The failure detail rides along with the state, not just its name.
        failed = next(f for f in fixtures["ttr"] if f["state"] == "failed")
        tab.grandstand.selector.game_clicked.emit("ttr")
        card = next(c for c in tab.grandstand.shelf.cards()
                    if c.entry().label == failed["label"])
        assert card.raw_error() == failed["raw"]
    finally:
        tab.shutdown()
        tab.close()


def test_demo_fixtures_survive_a_slot_reconcile(qapp, monkeypatch):
    """Demo mode exists to be clicked around. Account dialogs reconcile the
    slots against the credential store, which drops the fixture slots; the
    next render must rebuild them from the fixtures, not raise."""
    monkeypatch.setenv("TTMT_GRANDSTAND", "1")
    monkeypatch.setenv("TTMT_DEMO_LAUNCH_TAB", "populated")
    from tabs.launch_tab import LaunchTab
    from utils.launch_tab_demo_mode import get_demo_fixtures

    monkeypatch.setattr(LaunchTab, "_start_keyring_probe", lambda self: None)
    cred = MagicMock(keyring_available=True, keyring_probe_pending=False)
    cred.get_accounts_metadata.return_value = []
    settings = MagicMock()
    settings.get.side_effect = lambda _key, default=None: default
    tab = LaunchTab(cred_manager=cred, settings_manager=settings)
    try:
        tab._reconcile_slots()
        assert tab._slots["ttr"] == {}
        tab._render_current_view("ttr")
        assert [(c.entry().label, c.state())
                for c in tab.grandstand.shelf.cards()] == [
            (f["label"], f["state"]) for f in get_demo_fixtures()["ttr"]]
    finally:
        tab.shutdown()
        tab.close()


def test_starring_restyles_the_shelf_without_rebuilding_it(qapp, monkeypatch):
    """A star click is a refresh, not a render: the party persists the star
    itself, so rebuilding every card would only discard hover and focus."""
    from types import SimpleNamespace
    monkeypatch.setenv("TTMT_GRANDSTAND", "1")
    from tabs.launch_tab import LaunchTab

    monkeypatch.setattr(LaunchTab, "_start_keyring_probe", lambda self: None)
    accounts = [
        SimpleNamespace(id=aid, game="ttr", label=aid, username=aid,
                        password="pw", launcher_token="")
        for aid in ("a", "b")
    ]
    cred = MagicMock(keyring_available=True, keyring_probe_pending=False)
    cred.get_accounts_metadata.return_value = accounts
    settings = MagicMock()
    settings.get.side_effect = lambda _key, default=None: default
    tab = LaunchTab(cred_manager=cred, settings_manager=settings)
    try:
        before = tab.grandstand.shelf.card_for("a")
        before.clicked.emit("a")
        before.star_clicked.emit("a")
        after = tab.grandstand.shelf.card_for("a")
        assert after is before
        assert after.is_starred() is True
        assert tab._party.star("ttr") == "a"
    finally:
        tab.shutdown()
        tab.close()


def test_layout_mode_keeps_the_old_launcher_when_flag_is_off(qapp, monkeypatch):
    """The legacy launcher retains compact/full switching until cut-over."""
    monkeypatch.delenv("TTMT_GRANDSTAND", raising=False)
    from utils.settings_manager import SettingsManager
    from tabs.launch_tab import LaunchTab
    tab = LaunchTab(settings_manager=SettingsManager())
    try:
        original = tab._sections_container
        assert original is not None
        tab.set_layout_mode("full")
        assert tab._sections_container is not None
        assert tab._sections_container is not original
        assert tab._layout_mode == "full"
    finally:
        tab.shutdown()


# ── focus mode: the account sheet (sub-project C) ───────────────────────────

def _entry(aid, state="idle"):
    return RosterEntry(account_id=aid, game="ttr", label=f"L{aid}",
                       username=f"u{aid}", toon_name="Flossbud", species="cat",
                       dna="7400", accent="#4a8fe7", footer="Primary",
                       portrait_mode="render", state=state, message="",
                       raw_error="")


def _draft(aid="a", mode=MODE_EDIT, **kw):
    base = dict(id=aid if mode == MODE_EDIT else "", game="ttr", mode=mode,
                label=f"L{aid}", username=f"u{aid}", password="pw",
                keyring_has_password=True)
    base.update(kw)
    return AccountDraft(**base)


@pytest.fixture
def roster(qapp):
    lines = []
    v = GrandstandView(LaunchParty(None), log=lines.append)
    v.set_accounts("ttr", [_entry("a"), _entry("b")])
    v.lines = lines
    yield v
    v.close()
    v.deleteLater()
    qapp.processEvents()


def test_open_account_sheet_enters_focus_mode_and_stamps(roster):
    assert roster.in_focus_mode() is False
    roster.open_account_sheet("ttr", _draft(), [], None)
    assert roster.in_focus_mode() is True
    assert roster.pages.currentIndex() == PAGE_SHEET
    assert roster.account_sheet.is_open() is True
    assert roster.sheet.header.title_text() == "Account · La"
    assert roster.sheet.header.subtitle_text() == (
        "Toontown Rewritten · changes apply to this account only")
    assert roster.sheet.note_text() == "No toons discovered yet"
    assert roster.lines[-1] == f"{SHEET_STAMP_PREFIX} account a"
    assert roster.lines[-1] == "[Grandstand] sheet: account a"


def test_the_sheet_stamps_reach_stdout_not_only_the_log(roster, capsys):
    """Whole-branch review M1: LaunchTab.log routes to the Debug tab, which
    drops anything that is not [Credentials] unless logging is enabled, so on
    a default install these lines never reach journalctl — and live
    validation begins by confirming one. This roster's log only appends to a
    list, so only a real print can satisfy this."""
    roster.open_account_sheet("ttr", _draft(), _toons(), "Flossbud")
    roster.account_sheet.choose_button.click()
    roster.close_toon_browser()
    roster.close_sheet()
    roster.open_account_sheet("ttr", _draft(mode=MODE_ADD, id=""), [], None)
    out = capsys.readouterr().out
    assert "[Grandstand] sheet: account a" in out
    assert "[Grandstand] sheet: toon-browser a" in out
    assert "[Grandstand] sheet: account add" in out


def test_the_sheet_takes_the_roster_entry_as_its_preview_base(roster):
    roster.set_account_state("ttr", "a", "running")
    roster.open_account_sheet("ttr", _draft(), [], None)
    assert roster.account_sheet.preview.state() == "running"


def test_launch_state_reaches_the_open_sheets_preview(roster):
    roster.open_account_sheet("ttr", _draft(), [], None)
    roster.set_account_state("ttr", "a", "need_2fa")
    assert roster.account_sheet.preview.state() == "need_2fa"
    roster.set_account_state("ttr", "b", "failed", "nope")   # someone else's
    assert roster.account_sheet.preview.state() == "need_2fa"


def test_close_sheet_returns_to_the_roster_and_drops_the_draft(roster):
    roster.open_account_sheet("ttr", _draft(), [], None)
    roster.account_sheet.label_input.setText("edited")
    roster.close_sheet()
    assert roster.in_focus_mode() is False
    assert roster.pages.currentIndex() == PAGE_ROSTER
    assert roster.account_sheet.is_open() is False
    assert roster.account_sheet.draft() is None


def test_back_and_cancel_close_without_emitting(roster):
    seen = []
    roster.account_save_requested.connect(lambda g, d: seen.append(d))
    for button in (roster.sheet.back_button, roster.sheet.cancel_button):
        roster.open_account_sheet("ttr", _draft(), [], None)
        roster.account_sheet.label_input.setText("edited")
        button.click()
        assert roster.in_focus_mode() is False
    assert seen == []


def test_save_with_a_clean_draft_emits_the_intent_and_stays_open(roster):
    """The view never writes and never closes on its own: LaunchTab performs
    the write and calls close_sheet() afterwards (spec §3)."""
    seen = []
    roster.account_save_requested.connect(lambda g, d: seen.append((g, d)))
    roster.open_account_sheet("ttr", _draft(), [], None)
    roster.account_sheet.label_input.setText("Main")
    roster.sheet.save_button.click()
    assert len(seen) == 1
    game, draft = seen[0]
    assert game == "ttr"
    assert (draft.id, draft.label, draft.username, draft.password) == (
        "a", "Main", "ua", "pw")
    assert roster.in_focus_mode() is True


def test_the_saved_draft_is_a_snapshot_not_the_live_one(roster):
    """The sheet stays open across the emit and its fields keep writing into
    the live draft, so the object handed to the owner must be a copy — or a
    consumer that holds it (a confirm dialog, a queued write) would read
    edits made after the Save it was told about."""
    seen = []
    roster.account_save_requested.connect(lambda g, d: seen.append(d))
    roster.open_account_sheet("ttr", _draft(), [], None)
    roster.account_sheet.label_input.setText("Main")
    roster.sheet.save_button.click()
    recorded = seen[0]
    assert recorded is not roster.account_sheet.draft()
    assert recorded.label == "Main"
    roster.account_sheet.label_input.setText("edited after the save")
    assert roster.account_sheet.draft().label == "edited after the save"
    assert recorded.label == "Main"


def test_save_with_errors_does_not_emit(roster):
    seen = []
    roster.account_save_requested.connect(lambda g, d: seen.append(d))
    roster.open_account_sheet("ttr", _draft(), [], None)
    roster.account_sheet.username_input.setText("")
    roster.sheet.save_button.click()
    assert seen == []
    assert roster.in_focus_mode() is True


def test_the_cross_link_routes_to_the_appearance_editor(roster):
    """The cross-link does what the pencil does."""
    seen = []
    roster.edit_requested.connect(lambda g, a, s: seen.append((g, a, s)))
    roster.open_account_sheet("ttr", _draft(), _toons(), "Flossbud")
    assert roster.sheet.header.cross_link_text() == "✏ Customize appearance"
    roster.sheet.header.cross_link.click()
    assert seen == [("ttr", "a", "appearance")]


def test_no_cross_link_for_an_account_with_no_discovered_toon(roster):
    """A look is stored per toon; with none there is nothing to link to."""
    roster.open_account_sheet("ttr", _draft(), [], None)
    assert roster.sheet.header.cross_link_text() == ""
    assert roster.sheet.header.cross_link.isVisibleTo(roster.sheet) is False


def test_a_game_click_in_focus_mode_closes_the_sheet_first(roster):
    roster.open_account_sheet("ttr", _draft(), [], None)
    roster.selector.game_clicked.emit("cc")
    assert roster.in_focus_mode() is False
    assert roster.active_game() == "cc"


def test_the_sheet_page_never_outgrows_the_content_band(roster, qapp):
    """QStackedWidget's minimum is the max over ALL pages, current or not."""
    roster.resize(880, 688)
    roster.show()
    qapp.processEvents()
    assert roster.minimumSizeHint().height() <= 688
    roster.open_account_sheet("ttr", _draft(), [], None)
    qapp.processEvents()
    assert roster.minimumSizeHint().height() <= 688
    assert roster.sheet.isVisible() is True
    assert roster.roster_page.isVisible() is False


def test_save_with_errors_renders_them_inline(roster):
    roster.open_account_sheet("ttr", _draft(), [], None)
    roster.account_sheet.username_input.setText("")
    roster.sheet.save_button.click()
    assert roster.account_sheet.username_error.text() == "Username is required"
    assert roster.account_sheet.errors() == {"username": "Username is required"}
    seen = []
    roster.account_save_requested.connect(lambda g, d: seen.append(d))
    roster.account_sheet.username_input.setText("ua")
    roster.sheet.save_button.click()
    assert len(seen) == 1
    assert roster.account_sheet.errors() == {}


def test_add_mode_has_no_cross_link_and_stamps_add(roster):
    roster.open_account_sheet(
        "ttr", _draft(mode=MODE_ADD, label="", username="", password=""), [], None)
    assert roster.in_focus_mode() is True
    assert roster.sheet.header.title_text() == "Add account"
    assert roster.sheet.header.cross_link_text() == ""
    assert roster.sheet.note_text() == "No toons discovered yet"
    assert roster.lines[-1] == "[Grandstand] sheet: account add"
    seen = []
    roster.account_save_requested.connect(lambda g, d: seen.append(d))
    roster.account_sheet.username_input.setText("newbie")
    roster.account_sheet.password_input.setText("secret")
    roster.sheet.save_button.click()
    assert len(seen) == 1
    assert (seen[0].mode, seen[0].id, seen[0].username, seen[0].password) == (
        MODE_ADD, "", "newbie", "secret")


# ── remove + pruning (spec §3 "Remove", §4 "Account removed underneath") ────

def test_the_danger_button_emits_the_remove_intent(roster):
    seen = []
    roster.account_remove_requested.connect(lambda g, a: seen.append((g, a)))
    roster.open_account_sheet("ttr", _draft(), [], None)
    assert roster.account_sheet.remove_button.text().endswith(
        "Remove La from the launcher")
    roster.account_sheet.remove_button.click()
    assert seen == [("ttr", "a")]
    assert roster.in_focus_mode() is True        # the owner confirms and closes


def test_pruning_closes_the_sheet_for_a_vanished_account(roster):
    roster.open_account_sheet("ttr", _draft(), [], None)
    roster.set_accounts("ttr", [_entry("b")])     # "a" removed underneath
    assert roster.in_focus_mode() is False
    assert roster.account_sheet.is_open() is False


def test_a_refresh_keeps_a_surviving_sheet_and_updates_its_base(roster):
    roster.open_account_sheet("ttr", _draft(), [], None)
    roster.set_accounts("ttr", [_entry("a", state="failed"), _entry("b")])
    assert roster.in_focus_mode() is True
    assert roster.account_sheet.preview.state() == "failed"


def test_pruning_leaves_an_add_mode_sheet_alone(roster):
    roster.open_account_sheet(
        "ttr", _draft(mode=MODE_ADD, label="", username="", password=""), [], None)
    roster.set_accounts("ttr", [])
    assert roster.in_focus_mode() is True


def test_the_note_counts_merged_toons(roster):
    from types import SimpleNamespace
    ghosts = [SimpleNamespace(toon_name="Katsuro", dna="7400", game="ttr",
                              species="cat", accent=None, laff=None),
              SimpleNamespace(toon_name="Blue Cat", dna="7400", game="ttr",
                              species="cat", accent=None, laff=None)]
    roster.open_account_sheet("ttr", _draft(), ghosts, None)
    assert roster.sheet.note_text() == "1 toon discovered"
    assert roster.account_sheet.frow_name_text() == "Katsuro"


# ── the choose-a-toon browser (spec §3 "Choose toon", handoff §4.7) ─────────

def _toons():
    from types import SimpleNamespace
    return [SimpleNamespace(toon_name="Pepper", dna="7401", game="ttr", species="dog",
                            accent=None, laff=52),
            SimpleNamespace(toon_name="Flossbud", dna="7400", game="ttr", species="cat",
                            accent=None, laff=137)]


def test_choose_toon_swaps_the_shelf_for_the_browser_and_keeps_the_hero(roster, qapp):
    roster.resize(880, 688)
    roster.show()
    qapp.processEvents()
    hero_before = roster.hero.geometry()
    slot_before = roster.shelf_stack.geometry()
    roster.open_account_sheet("ttr", _draft(), _toons(), "Flossbud")
    roster.account_sheet.choose_button.click()
    qapp.processEvents()
    assert roster.browser_open() is True
    assert roster.in_focus_mode() is False            # page 0: selector + hero stay
    assert roster.roster_page.isVisible() is True
    assert roster.hero.geometry() == hero_before
    assert roster.shelf_stack.geometry() == slot_before
    assert roster.browser.title_text() == "Choose a toon · La"
    assert roster.browser.current_card().toon_name() == "Flossbud"
    assert roster.lines[-1] == "[Grandstand] sheet: toon-browser a"
    assert roster.account_sheet.is_open() is True     # the draft is kept


def test_the_browser_title_uses_the_drafts_edited_label(roster):
    roster.open_account_sheet("ttr", _draft(), _toons(), "Flossbud")
    roster.account_sheet.label_input.setText("Main")
    roster.account_sheet.choose_button.click()
    assert roster.browser.title_text() == "Choose a toon · Main"


def test_a_pick_emits_toon_chosen_and_nothing_else(roster):
    seen = []
    roster.toon_chosen.connect(lambda g, a, n: seen.append((g, a, n)))
    roster.open_account_sheet("ttr", _draft(), _toons(), "Flossbud")
    roster.account_sheet.choose_button.click()
    roster.browser.card_for("Pepper").ribbon.click()
    assert seen == [("ttr", "a", "Pepper")]
    assert roster.browser_open() is True              # the owner closes it


def test_close_toon_browser_returns_to_the_sheet_with_the_new_primary(roster):
    roster.open_account_sheet("ttr", _draft(), _toons(), "Flossbud")
    roster.account_sheet.label_input.setText("Main")
    roster.account_sheet.choose_button.click()
    roster.close_toon_browser(primary_name="Pepper")
    assert roster.browser_open() is False
    assert roster.in_focus_mode() is True
    assert roster.account_sheet.draft().label == "Main"        # same draft
    assert roster.account_sheet.frow_name_text() == "Pepper"
    assert roster.account_sheet.preview.name_text() == "Pepper"


def test_esc_backs_out_of_a_toonless_browser(roster, qapp):
    """Whole-branch review I2: on an account with no toons there is no card
    for focus_current() to land on, so unless the panel itself takes focus
    nothing on the surface can receive Esc and Back is mouse-only."""
    roster.resize(880, 688)
    roster.show()
    qapp.processEvents()
    roster.open_account_sheet("ttr", _draft(), [], None)
    roster.account_sheet.choose_button.click()
    qapp.processEvents()
    assert roster.browser_open() is True
    assert roster.browser.is_empty_state() is True
    assert qapp.focusWidget() is roster.browser
    # And the panel can be focused in its own right, so focus that wanders off
    # can come back: with NoFocus a click could not return to an empty
    # surface, and it would be a dead end again. (This pins the click path
    # only; Tab-focus is StrongFocus's job, not asserted here.)
    roster.browser.clearFocus()
    QTest.mouseClick(roster.browser, Qt.LeftButton, pos=QPoint(5, 5))
    assert qapp.focusWidget() is roster.browser
    QTest.keyClick(qapp.focusWidget(), Qt.Key_Escape)
    assert roster.browser_open() is False
    assert roster.shelf_stack.currentIndex() == SLOT_SHELF


def test_the_browsers_back_arrow_returns_to_the_sheet_unchanged(roster):
    roster.open_account_sheet("ttr", _draft(), _toons(), "Flossbud")
    roster.account_sheet.choose_button.click()
    roster.browser.header.back_button.click()
    assert roster.browser_open() is False
    assert roster.in_focus_mode() is True
    assert roster.account_sheet.frow_name_text() == "Flossbud"


def test_a_pick_rebuilds_the_lineup_rather_than_diffing_it(roster):
    """Handoff §6.3: a new identity, not an animation between two."""
    roster.shelf.card_for("a").clicked.emit("a")
    before = roster.hero.crew_area.slot_for("a")
    assert before is not None
    roster.open_account_sheet("ttr", _draft(), _toons(), "Flossbud")
    roster.account_sheet.choose_button.click()
    # The owner re-renders with the new primary, then closes the browser.
    roster.set_accounts("ttr", [RosterEntry(
        account_id="a", game="ttr", label="La", username="ua", toon_name="Pepper",
        species="dog", dna="7401", accent="#4a8fe7", footer="Primary",
        portrait_mode="render", state="idle", message="", raw_error=""), _entry("b")])
    roster.close_toon_browser(primary_name="Pepper")
    after = roster.hero.crew_area.slot_for("a")
    assert after is not None and after is not before
    assert after.toon_name == "Pepper"


def test_open_toon_browser_from_the_roster_returns_to_the_roster(roster):
    """The future B entry point: return_to="roster" never reopens a sheet."""
    roster.open_toon_browser("ttr", "b", _toons(), None, return_to="roster")
    assert roster.browser_open() is True
    assert roster.browser.title_text() == "Choose a toon · Lb"
    roster.close_toon_browser(primary_name="Pepper")
    assert roster.browser_open() is False
    assert roster.in_focus_mode() is False


def test_pruning_closes_an_open_browser_too(roster):
    roster.open_account_sheet("ttr", _draft(), _toons(), "Flossbud")
    roster.account_sheet.choose_button.click()
    roster.set_accounts("ttr", [_entry("b")])
    assert roster.browser_open() is False
    assert roster.in_focus_mode() is False
    assert roster.account_sheet.is_open() is False


def test_theme_reaches_the_browser(roster):
    roster.apply_theme(False)
    assert roster.browser._is_dark is False


def test_a_stale_browser_account_cannot_close_an_unrelated_sheet(roster):
    """F2 (Task 6 review): open_account_sheet reset the shelf slot but left
    _browser_account set, so a browser left open under account A leaves a
    stale id that _reconcile_focus would use to close B's sheet once A's
    account is pruned underneath — B never asked for anything to close."""
    roster.open_account_sheet("ttr", _draft("a"), _toons(), "Flossbud")
    roster.account_sheet.choose_button.click()          # browser open for "a"
    roster.open_account_sheet("ttr", _draft("b"), _toons(), "Flossbud")
    roster.account_sheet.label_input.setText("Lb main")
    roster.set_accounts("ttr", [_entry("b")])            # "a" pruned underneath
    assert roster.in_focus_mode() is True
    assert roster.account_sheet.is_open() is True
    assert roster.account_sheet.draft().id == "b"
    assert roster.account_sheet.draft().label == "Lb main"


def test_a_game_switch_closes_an_open_browser(roster):
    """F3 (Task 6 review): the browser only ever closed on a game switch by
    coincidence, via _reconcile_focus's id-mismatch branch. Close it here
    explicitly so the shelf slot is back for the new game's own cards."""
    roster.open_account_sheet("ttr", _draft(), _toons(), "Flossbud")
    roster.account_sheet.choose_button.click()
    assert roster.browser_open() is True
    roster.selector.game_clicked.emit("cc")
    assert roster.browser_open() is False
    assert roster.shelf_stack.currentIndex() == SLOT_SHELF
    assert roster.active_game() == "cc"


def test_a_pick_emits_the_browsers_own_game_not_the_active_one(roster):
    """F3: open_toon_browser's own `game` argument, not active_game(), is
    what must reach toon_chosen — right today only because nothing yet opens
    the browser for a game other than the active one."""
    seen = []
    roster.toon_chosen.connect(lambda g, a, n: seen.append((g, a, n)))
    roster.open_toon_browser("cc", "b", _toons(), "Flossbud", return_to="roster")
    roster.browser.card_for("Pepper").ribbon.click()   # unchecked: "Flossbud" is current
    assert seen == [("cc", "b", "Pepper")]


# ── motion (handoff §5: focus-mode collapse 320 ms basis / 200 ms opacity) ──

@pytest.fixture
def shown(roster, qapp):
    roster.resize(880, 688)
    roster.show()
    qapp.processEvents()
    return roster


def test_reduced_motion_is_a_plain_page_switch(shown, monkeypatch):
    monkeypatch.setattr(motion, "is_reduced", lambda: True)
    shown.open_account_sheet("ttr", _draft(), [], None)
    assert shown.pages.currentIndex() == PAGE_SHEET
    assert shown._transition is None
    assert shown.pages.findChildren(QLabel, "gs_page_proxy") == []


def test_the_collapse_uses_the_handoff_durations(shown, monkeypatch):
    monkeypatch.setattr(motion, "is_reduced", lambda: False)
    monkeypatch.setattr(motion, "_TEST_DURATION_SCALE", 1.0)
    monkeypatch.delenv("TTMT_NO_EFFECTS", raising=False)
    shown.open_account_sheet("ttr", _draft(), [], None)
    assert shown.pages.currentIndex() == PAGE_SHEET          # end state first
    group, proxy = shown._transition
    durations = [group.animationAt(i).duration()
                 for i in range(group.animationCount())]
    assert durations == [COLLAPSE_MS, COLLAPSE_FADE_MS] == [320, 200]
    assert proxy.objectName() == "gs_page_proxy"
    assert proxy.isVisible() is True
    assert proxy.geometry() == shown.pages.rect()
    shown._finish_transition()
    assert shown._transition is None
    assert shown.pages.findChildren(QLabel, "gs_page_proxy") == []


def test_the_transition_completes_and_removes_its_proxy(shown, monkeypatch):
    monkeypatch.setattr(motion, "is_reduced", lambda: False)
    monkeypatch.setattr(motion, "_TEST_DURATION_SCALE", 0.0)
    shown.open_account_sheet("ttr", _draft(), [], None)
    assert shown.pages.currentIndex() == PAGE_SHEET
    assert shown._transition is None
    assert shown.pages.findChildren(QLabel, "gs_page_proxy") == []
    shown.close_sheet()                                     # back the same way
    assert shown.pages.currentIndex() == PAGE_ROSTER
    assert shown._transition is None


def test_a_second_switch_finishes_the_first(shown, monkeypatch):
    monkeypatch.setattr(motion, "is_reduced", lambda: False)
    monkeypatch.setattr(motion, "_TEST_DURATION_SCALE", 1.0)
    shown.open_account_sheet("ttr", _draft(), [], None)
    first = shown._transition
    shown.close_sheet()
    assert shown._transition is not first
    assert shown.pages.findChildren(QLabel, "gs_page_proxy") == [shown._transition[1]]
    shown._finish_transition()


def test_a_hidden_view_switches_without_animating(roster, monkeypatch):
    monkeypatch.setattr(motion, "is_reduced", lambda: False)
    roster.open_account_sheet("ttr", _draft(), [], None)     # never shown
    assert roster.pages.currentIndex() == PAGE_SHEET
    assert roster._transition is None


def test_fields_tab_in_visual_order_then_cancel_then_save(shown, qapp, monkeypatch):
    monkeypatch.setattr(motion, "is_reduced", lambda: True)
    shown.open_account_sheet("ttr", _draft(), [], None)
    qapp.processEvents()
    s = shown.account_sheet
    expected = [s.label_input, s.username_input, s.password_input,
                s.password_input.eye, s.choose_button, s.remove_button,
                shown.sheet.cancel_button, shown.sheet.save_button]
    assert qapp.focusWidget() is s.label_input            # open focuses Label
    seen = []
    for _ in expected:
        seen.append(qapp.focusWidget())
        QTest.keyClick(qapp.focusWidget(), Qt.Key_Tab)
        qapp.processEvents()
    assert seen == expected


def test_escape_in_the_sheet_is_back(shown, monkeypatch):
    monkeypatch.setattr(motion, "is_reduced", lambda: True)
    shown.open_account_sheet("ttr", _draft(), [], None)
    shown.account_sheet.label_input.setText("edited")
    QTest.keyClick(shown.account_sheet.label_input, Qt.Key_Escape)
    assert shown.in_focus_mode() is False
    assert shown.account_sheet.is_open() is False


def test_enter_in_a_field_saves(shown, monkeypatch):
    monkeypatch.setattr(motion, "is_reduced", lambda: True)
    seen = []
    shown.account_save_requested.connect(lambda g, d: seen.append(d))
    shown.open_account_sheet("ttr", _draft(), [], None)
    QTest.keyClick(shown.account_sheet.username_input, Qt.Key_Return)
    assert len(seen) == 1


def test_theme_reaches_the_sheet_its_body_and_the_browser(roster):
    roster.apply_theme(False)
    assert roster.sheet._is_dark is False
    assert roster.account_sheet._is_dark is False
    assert roster.browser._is_dark is False
    assert roster.account_sheet.preview._is_dark is False
    roster.apply_theme(True)
    assert roster.account_sheet._is_dark is True



@pytest.mark.parametrize("next_ui", [None, "1"])
@pytest.mark.parametrize("grandstand", ["", "0", "1"])
def test_the_stamp_in_the_launchpad_window(qapp, monkeypatch, capsys, grandstand, next_ui):
    """In the launchpad window (the default) the view is the only launcher
    and TTMT_GRANDSTAND has no say (the window forces it on), so the line
    must not offer it."""
    if next_ui is None:
        monkeypatch.delenv("TTMT_NEXT_UI", raising=False)
    else:
        monkeypatch.setenv("TTMT_NEXT_UI", next_ui)
    monkeypatch.setenv("TTMT_GRANDSTAND", grandstand)
    GrandstandView(LaunchParty(None))
    out = capsys.readouterr().out
    assert ("[Grandstand] view active — launchpad window, the only "
            "launcher there (milestone 1)") in out
    assert "restores the previous launcher" not in out
