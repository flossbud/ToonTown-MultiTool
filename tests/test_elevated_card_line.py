"""Windows: a running game that runs as administrator says so on its
toon's card ("Runs as administrator", in the failed footer's colour), kept
across rebuilds, gone when the game is no longer above us
(utils/elevation_offer.py)."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("TTMT_NO_VENV_REEXEC", "1")

from types import SimpleNamespace

import pytest

from utils.elevation_offer import CARD_LINE
from utils.toon_capture_bridge import ToonCaptureBridge
from utils.widgets.grandstand.model import RosterEntry
from utils.widgets.grandstand.party import LaunchParty
from utils.widgets.grandstand.view import GrandstandView


def _entry(aid, toon):
    return RosterEntry(account_id=aid, game="ttr", label=f"L{aid}",
                       username=f"u{aid}", toon_name=toon, species="cat",
                       dna="7400", accent="#4a8fe7", footer="Primary",
                       portrait_mode="render", state="idle", message="", raw_error="")


@pytest.fixture
def view(qapp):
    v = GrandstandView(LaunchParty(None))
    v.resize(880, 688)
    v.set_accounts("ttr", [_entry("a", "Pip"), _entry("b", "Hiro")])
    return v


def test_a_running_card_says_its_game_runs_as_administrator(view):
    view.set_account_state("ttr", "b", "running")
    card = view.shelf.card_for("b")
    assert card.footer_text() == "Running"
    view.set_account_notice("ttr", "b", CARD_LINE)
    assert card.footer_text() == CARD_LINE
    assert view.shelf.card_for("a").footer_text() != CARD_LINE
    view.set_account_notice("ttr", "b", "")
    assert card.footer_text() == "Running"


def test_the_line_is_shown_only_while_the_game_runs(view):
    view.set_account_notice("ttr", "b", CARD_LINE)
    card = view.shelf.card_for("b")
    assert card.footer_text() != CARD_LINE            # idle: its usual footer
    view.set_account_state("ttr", "b", "running")
    assert card.footer_text() == CARD_LINE


def test_the_line_is_kept_when_the_cards_are_built_again(view):
    view.set_account_notice("ttr", "b", CARD_LINE)
    view.set_accounts("ttr", [_entry("a", "Pip"),
                              RosterEntry(**{**_entry("b", "Hiro").__dict__, "state": "running"})])
    assert view.shelf.card_for("b").footer_text() == CARD_LINE


class _Gs:
    def __init__(self):
        self.calls = []

    def set_account_notice(self, game, aid, text):
        self.calls.append((game, aid, text))


def test_the_launch_tab_finds_the_card_by_the_windows_process(monkeypatch):
    """window -> its process -> the account it was launched as; a game not
    launched from here has no card and is skipped."""
    from tabs.launch_tab import LaunchTab
    from utils.game_registry import GameRegistry
    pids = {"0x2": 4242, "0x3": 5151}
    monkeypatch.setattr(GameRegistry, "pid_for_window", staticmethod(lambda w: pids.get(w)))
    bridge = ToonCaptureBridge(recent_toons_store=None)
    bridge.record_launch(4242, "ttr", "b")
    tab = SimpleNamespace(_toon_bridge=bridge, grandstand=_Gs())
    LaunchTab.set_elevated_windows(tab, ["0x2", "0x3"])
    assert tab.grandstand.calls == [("ttr", "b", CARD_LINE)]
    LaunchTab.set_elevated_windows(tab, [])
    assert tab.grandstand.calls[-1] == ("ttr", "b", "")


def _colour(card):
    import re
    return re.search(r"(?<![-\w])color:\s*([^;]+);", card.footer.styleSheet()).group(1).strip()


def test_the_line_has_the_failed_footers_colour(view):
    card = view.shelf.card_for("b")
    view.set_account_state("ttr", "b", "failed", "Wrong password")
    failed = _colour(card)
    view.set_account_state("ttr", "b", "running")
    running = _colour(card)
    view.set_account_notice("ttr", "b", CARD_LINE)
    assert _colour(card) == failed != running
