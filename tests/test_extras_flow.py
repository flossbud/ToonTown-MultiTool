"""The extras chooser in the app (utils/extras/flow.py, the launchpad
window): the start-up stamp, Continue writing the settings, Keep-alive's
consent, an updating player's settings file, and the window around it.

Offscreen construction checks; the live look is for a run on a desktop.
"""
import json
import os

os.environ.setdefault("TTMT_NO_VENV_REEXEC", "1")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from utils import settings_keys as sk
from utils.extras import plan as P
from utils.extras.flow import ExtrasFlow, stamp

KEYS = ["keep_alive", "click_sync", "instant_action", "arrange_windows", "toonhq", "ttrtracker",
        "bigbraintown"]


class _Settings:
    def __init__(self, data=None, loaded=()):
        self.data = dict(data or {})
        self.loaded_keys = frozenset(loaded)
        self.writes = []

    def get(self, key, default=None):
        return self.data.get(key, default)

    def set(self, key, value):
        self.data[key] = value
        self.writes.append(key)


class _Thing:
    """An arranger or web panels controller that is available here."""

    def __init__(self):
        self.shown = {}

    def available(self):
        return True

    def site_state(self, sid):
        """As the real controller has it with nothing saved: ToonHQ and TTR
        Tracker shown and not connected, Big Brain Town off and connected."""
        from utils.webpanels.state import from_saved
        return from_saved({"show_on_strips": self.shown[sid]} if sid in self.shown else None,
                          sid)

    def set_show_on_strips(self, sid, on):
        self.shown[sid] = on


def _flow(settings, force="1", panels=None, qapp=None):
    panels = panels if panels is not None else _Thing()
    flow = ExtrasFlow(settings, panels, _Thing(), environ={"TTMT_EXTRAS_CHOOSER": force})
    return flow, panels


# ── the stamp ───────────────────────────────────────────────────────────────

def test_the_stamp_says_why_and_what(qapp, capsys):
    flow, _ = _flow(_Settings(), force="dry")         # an empty file: a new player
    assert capsys.readouterr().out.splitlines()[-1] == (
        "[Extras] chooser=forced writes=no presented=absent offered=[keep_alive,"
        "click_sync,instant_action,arrange_windows,toonhq,ttrtracker,bigbraintown] previews="
        + flow.previews)
    _flow(_Settings({"theme": "dark"}, loaded={"theme"}), force="1")
    assert capsys.readouterr().out.splitlines()[-1] == (
        "[Extras] chooser=forced writes=yes presented=absent offered=[keep_alive,"
        "click_sync,instant_action*,arrange_windows*,toonhq*,ttrtracker*,bigbraintown*] "
        "previews="
        + flow.previews)


def test_the_stamp_for_a_player_who_has_answered():
    plan = P.make_plan([], current={}, stored=(), presented_raw=KEYS, first_run=False)
    assert stamp(plan, "webp") == (
        f"[Extras] chooser=skipped:already-presented presented=[{','.join(KEYS)}] "
        "offered=[] previews=webp")


def test_offscreen_it_is_skipped_and_builds_nothing(qapp, capsys):
    flow, _ = _flow(_Settings(), force="")
    assert flow.plan.reason == P.HEADLESS
    assert flow.start() is None and not flow.active()


def test_webp_plays_here(qapp):
    """The from-source venv's Qt reads animated WebP (the footage)."""
    from utils.widgets.extras.pictures import previews_format
    assert previews_format() == "webp"


# ── Continue ────────────────────────────────────────────────────────────────

def test_continue_writes_the_changes_and_the_presented_list(qapp, capsys):
    settings = _Settings()
    flow, panels = _flow(settings)
    flow.start()
    widget = flow.widget
    widget.tile("click_sync").click()
    widget.tile("arrange_windows").click()
    capsys.readouterr()
    done = []
    flow.finished.connect(lambda: done.append(1))
    widget.press_continue()
    assert settings.data[sk.CLICK_SYNC_ENABLED] is True
    assert settings.data[sk.ARRANGE_WINDOWS] is False
    assert settings.data[sk.EXTRAS_PRESENTED] == KEYS
    # Unchanged values are not written; sites switched off by default are
    # (Big Brain Town starts off the strips: nothing to write).
    assert sk.INSTANT_ACTION_ENABLED not in settings.data
    assert panels.shown == {"toonhq": False, "ttrtracker": False}
    assert done == [1] and not flow.active()
    line = [l for l in capsys.readouterr().out.splitlines() if "continue" in l][0]
    assert line.startswith("[Extras] continue: wrote click_sync_enabled=on, "
                           "arrange_windows=off, ")
    assert line.endswith(f"presented=[{','.join(KEYS)}]")


def test_dry_writes_nothing(qapp, capsys):
    settings = _Settings()
    flow, panels = _flow(settings, force="dry")
    flow.start()
    widget = flow.widget
    widget.tile("click_sync").click()
    widget.press_continue()
    assert settings.data == {} and panels.shown == {}
    assert "[Extras] continue (dry, nothing written): would write click_sync_enabled=on" \
        in capsys.readouterr().out


def test_keep_alive_switched_on_asks_and_a_yes_turns_it_on(qapp, capsys):
    settings = _Settings()
    flow, _ = _flow(settings)
    asked = []
    flow.ask_consent = lambda: asked.append(1) or True
    flow.start()
    widget = flow.widget
    widget.tile("keep_alive").click()
    widget.press_continue()
    assert asked == [1]
    assert settings.data[sk.KEEP_ALIVE_ENABLED] is True
    assert settings.data[sk.KEEP_ALIVE_CONSENT_ACKNOWLEDGED] is True
    # The switch is written only after the answer.
    assert settings.writes.index(sk.KEEP_ALIVE_ENABLED) > settings.writes.index(
        sk.EXTRAS_PRESENTED)
    assert "[Extras] keep-alive consent: accepted" in capsys.readouterr().out


def test_declining_the_consent_leaves_keep_alive_off(qapp, capsys):
    settings = _Settings()
    flow, _ = _flow(settings)
    flow.ask_consent = lambda: False
    flow.start()
    widget = flow.widget
    widget.tile("keep_alive").click()
    widget.press_continue()
    assert settings.data.get(sk.KEEP_ALIVE_ENABLED) is None
    assert sk.KEEP_ALIVE_CONSENT_ACKNOWLEDGED not in settings.data
    assert "keep-alive consent: declined; keep-alive stays off" in capsys.readouterr().out


def test_consent_already_given_is_not_asked_again(qapp):
    settings = _Settings({sk.KEEP_ALIVE_CONSENT_ACKNOWLEDGED: True})
    flow, _ = _flow(settings)
    flow.ask_consent = lambda: pytest.fail("asked twice")
    flow.start()
    widget = flow.widget
    widget.tile("keep_alive").click()
    widget.press_continue()
    assert settings.data[sk.KEEP_ALIVE_ENABLED] is True


def test_enter_continues(qapp):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    flow, _ = _flow(_Settings())
    flow.start()
    widget = flow.widget
    widget.resize(880, 748)
    widget.show()
    QTest.keyClick(widget.tile("click_sync"), Qt.Key_Return)
    assert not flow.active()


# ── an updating player's real settings file ─────────────────────────────────

def _manager(tmp_path, monkeypatch, data):
    cfg = tmp_path / "config"
    cfg.mkdir(parents=True, exist_ok=True)
    (cfg / "settings.json").write_text(json.dumps(data))
    monkeypatch.setenv("TTMT_CONFIG_DIR", str(cfg))
    from utils.settings_manager import SettingsManager
    return SettingsManager()


def test_big_brain_town_switched_on_needs_no_setup_step(qapp):
    settings = _Settings()
    flow, panels = _flow(settings)
    flow.start()
    widget = flow.widget
    assert not widget.tile("bigbraintown").isChecked()        # suggested off
    widget.tile("bigbraintown").click()
    assert not widget.footer_text().startswith("Next you")   # nothing to sign in to
    done = []
    flow.finished.connect(lambda: done.append(1))
    widget.press_continue()
    assert panels.shown["bigbraintown"] is True
    assert flow.result.sites == () and flow.step is None
    assert done == [1] and not flow.active()


ALPHA2 = {"keep_alive_enabled": True, "keep_alive_consent_acknowledged": True,
          "click_sync_enabled": False, "hints_enabled": True, "theme": "dark",
          "whats_new_seen_version": "v0.8.0-alpha.2"}


def test_an_alpha2_settings_file_starts_from_what_it_had(qapp, tmp_path, monkeypatch):
    settings = _manager(tmp_path, monkeypatch, ALPHA2)
    from utils.extras import bindings
    from utils.update_flow import is_first_run
    assert not is_first_run(settings)
    assert bindings.stored(settings) == {"keep_alive", "click_sync"}
    flow, _ = _flow(settings, force="1")
    plan = flow.plan
    assert plan.title == "Five new extras"
    assert plan.tile("keep_alive").start is True
    assert plan.tile("click_sync").start is False
    assert [t.key for t in plan.tiles if t.new] == [
        "instant_action", "arrange_windows", "toonhq", "ttrtracker", "bigbraintown"]
    # Without the force switch it is the update showing.
    real = P.make_plan(bindings.offered(_Thing(), _Thing()),
                       current=bindings.current(settings), stored=bindings.stored(settings),
                       presented_raw=settings.get(sk.EXTRAS_PRESENTED), first_run=False)
    assert (real.reason, real.show) == (P.UPDATE, True)


def test_continue_on_an_alpha2_file_never_resets_a_choice(qapp, tmp_path, monkeypatch):
    settings = _manager(tmp_path, monkeypatch, ALPHA2)
    flow, _ = _flow(settings, force="1")
    flow.ask_consent = lambda: pytest.fail("keep-alive was already on")
    flow.start()
    widget = flow.widget
    assert widget.tile("keep_alive").isChecked()
    widget.press_continue()
    assert settings.get(sk.KEEP_ALIVE_ENABLED) is True
    assert settings.get(sk.CLICK_SYNC_ENABLED) is False
    assert settings.get(sk.EXTRAS_PRESENTED) == KEYS
    # Read back from disk: a later launch has nothing new.
    again = _manager(tmp_path, monkeypatch, json.loads(
        (tmp_path / "config" / "settings.json").read_text()))
    from utils.extras import bindings
    later = P.make_plan(bindings.offered(_Thing(), _Thing()),
                        current=bindings.current(again), stored=bindings.stored(again),
                        presented_raw=again.get(sk.EXTRAS_PRESENTED), first_run=False)
    assert (later.reason, later.show) == (P.ALREADY, False)


def test_closing_without_continue_writes_nothing(qapp, tmp_path, monkeypatch):
    settings = _manager(tmp_path, monkeypatch, ALPHA2)
    before = (tmp_path / "config" / "settings.json").read_text()
    flow, _ = _flow(settings, force="1")
    flow.start()
    widget = flow.widget
    widget.tile("click_sync").click()
    widget.close()
    assert settings.get(sk.EXTRAS_PRESENTED) is None
    assert json.loads((tmp_path / "config" / "settings.json").read_text()) == json.loads(before)


# ── the host toon (question 7) ──────────────────────────────────────────────

def test_the_host_is_the_last_played_toon():
    from utils.extras.flow import last_played_toon
    settings = _Settings({"recent_toons": {"_v": 2, "accounts": {
        "a": {"primary": None, "toons": [
            {"toon_name": "Old", "game": "ttr", "dna": "", "played_at": 10.0},
            {"toon_name": "Never", "game": "ttr", "dna": ""}]},
        "b": {"primary": None, "toons": [
            {"toon_name": "Newest", "game": "cc", "dna": "", "played_at": 20.0}]}}}})
    rec = last_played_toon(settings)
    assert (rec.toon_name, rec.game) == ("Newest", "cc")
    assert last_played_toon(_Settings()) is None


def test_an_alpha2_players_host_is_the_last_launched_accounts_toon(qapp, capsys):
    # A settings file 0.8.0-alpha.2 wrote (no played_at anywhere): the rule
    # the updater window uses too (utils/last_toon.py), and the stamp says so.
    from pathlib import Path
    from utils.extras.flow import last_played_toon
    alpha2 = json.loads((Path(__file__).parent / "fixtures" / "rollcall" /
                         "alpha2_settings.json").read_text(encoding="utf-8"))
    settings = _Settings(alpha2["last_launched_ttr"])
    assert last_played_toon(settings).toon_name == "Pickles"
    flow, _ = _flow(settings, force="dry")
    capsys.readouterr()
    flow.start()
    assert "[Extras] host toon: ttr pick=legacy-order" in capsys.readouterr().out
    flow.widget.close()
    assert settings.writes == []


def test_an_open_chooser_replaces_the_old_host_when_waving_is_refused(qapp, render_cache):
    from tests._render_fixtures import complete_set
    facade, store, _ = render_cache
    settings = _Settings({"recent_toons": {"_v": 2, "accounts": {
        "a": {"toons": [{"toon_name": "Hiro", "game": "ttr", "dna": "74000001",
                         "played_at": 1}]}}}})
    complete_set(store, "ttr", "Hiro", "74000001", "#ff0000")
    flow, _ = _flow(settings, force="dry")
    flow.start()
    host = flow.widget.host
    assert host.toon_image().pixelColor(0, 0).name() == "#ff0000"
    complete_set(store, "ttr", "Hiro", "74000002", "#00ff00", refused={"waving"})
    facade.set_promoted.emit("ttr", "Hiro")
    assert host.toon_image().pixelColor(0, 0).name() == "#00ff00"
    flow.widget.close()


def test_a_new_player_has_the_default_host(qapp, capsys):
    flow, _ = _flow(_Settings(), force="dry")
    capsys.readouterr()
    flow.start()
    assert "[Extras] host toon: default (no toon recorded)" in capsys.readouterr().out
    flow.widget.close()
