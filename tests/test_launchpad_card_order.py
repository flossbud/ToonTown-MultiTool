"""Card order is launch order, on the real launchpad window (toon redesign
handoff, 2026-12-07): one stored order per game, set by moving a card on the
shelf or a row in the Accounts sheet, read by the shelf, the crew, the
Accounts list and Play. The star only names the main toon.

Construction checks: real window, real launcher, offscreen; no game is
started (the launcher's workers only record the sign-ins they are asked for).
"""
import os

os.environ.setdefault("TTMT_NO_VENV_REEXEC", "1")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from tabs.launch_tab import PARTY_STAGGER_MS
from tests.test_launchpad_accounts import add, stage  # noqa: F401
from tests.test_launchpad_window import isolated  # noqa: F401


def _three(stage):
    from PySide6.QtWidgets import QApplication
    ids = [add(stage, "ttr", user) for user in ("first", "second", "third")]
    # A card added to a shown row is shown by a queued call.
    QApplication.processEvents()
    return ids


def _stored(stage, game="ttr"):
    return [a.id for a in stage.launch_tab.cred_manager.get_accounts_metadata(game)]


def _signed_in(stage):
    return [entry[1] for entry in stage.launches if entry[0] == "login"]


def test_moving_a_card_stores_the_order_everywhere(stage):
    a, b, c = _three(stage)
    view = stage.launch_tab.grandstand
    card = view.shelf.card_for(c)
    card.setFocus()
    QTest.keyClick(card, Qt.Key_Left, Qt.AltModifier)
    QTest.keyClick(view.shelf.card_for(c), Qt.Key_Left, Qt.AltModifier)

    assert _stored(stage) == [c, a, b]
    assert view.shelf.order() == [c, a, b]
    assert [x.id for x in stage.accounts_backend.accounts("ttr")] == [c, a, b]
    # The render that stored it kept the card: the focus did not move.
    assert view.shelf.card_for(c).hasFocus()


def test_a_row_moved_in_the_accounts_sheet_moves_the_card(stage):
    a, b, c = _three(stage)
    assert stage.accounts_backend.reorder_accounts("ttr", [b, c, a]) is True
    assert stage.launch_tab.grandstand.shelf.order() == [b, c, a]
    assert _stored(stage) == [b, c, a]


def test_play_launches_in_card_order_and_the_star_does_not_go_first(stage, qapp):
    """BEHAVIOUR CHANGE (replaces "the starred account is dispatched
    first", grandstand spec Q3): picked c, b, a with c starred, the cards
    standing a, b, c - Play signs in a, then b, then c."""
    a, b, c = _three(stage)
    view = stage.launch_tab.grandstand
    view.shelf.card_for(c).star_clicked.emit(c)
    for aid in (c, b, a):
        view.shelf.card_for(aid).clicked.emit(aid)
    assert view.party().star("ttr") == c

    view.hero.play_clicked.emit()
    assert _signed_in(stage) == [a]                 # the first goes at once
    QTest.qWait(PARTY_STAGGER_MS * 2 + 150)
    assert _signed_in(stage) == [a, b, c]


def test_play_follows_a_card_moved_to_the_front(stage, qapp):
    a, b, c = _three(stage)
    view = stage.launch_tab.grandstand
    for aid in (a, b, c):
        view.shelf.card_for(aid).clicked.emit(aid)
    assert view.shelf.move_card(c, -1) and view.shelf.move_card(c, -1)
    assert [view.shelf.card_for(x).ribbon_text() for x in (c, a, b)] == ["1", "2", "3"]

    view.hero.play_clicked.emit()
    QTest.qWait(PARTY_STAGGER_MS * 2 + 150)
    assert _signed_in(stage) == [c, a, b]


def test_an_account_that_cannot_sign_in_does_not_stop_the_others(stage, qapp):
    """The middle account has no username: it fails (a box the stage
    records instead of showing) and the one after it still goes."""
    a, b, c = _three(stage)
    creds = stage.launch_tab.cred_manager
    index = next(i for i, x in enumerate(creds.get_accounts_metadata()) if x.id == b)
    creds.update_account(index, username="")
    view = stage.launch_tab.grandstand
    for aid in (a, b, c):
        view.shelf.card_for(aid).clicked.emit(aid)

    view.hero.play_clicked.emit()
    QTest.qWait(PARTY_STAGGER_MS * 2 + 150)
    assert _signed_in(stage) == [a, c]
    assert [failed for failed, _msg in stage.failures] == [b]
