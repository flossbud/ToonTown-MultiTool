"""Reordering the roster shelf: drag a card sideways or Alt + Left / Right.

Toon redesign handoff: card order is launch order. A press that moves 6 px
sideways is a drag (it follows the pointer, the neighbours slide into the
gap over 320 ms, and the release is not a pick); a smaller one is a pick.
"""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("TTMT_NO_VENV_REEXEC", "1")

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

import utils.motion as motion
from utils.widgets.grandstand import card_shelf as cs
from utils.widgets.grandstand.card_shelf import CardShelf, drop_index, moved
from utils.widgets.grandstand.model import RosterEntry


def _entry(aid, toon=None):
    return RosterEntry(account_id=aid, game="ttr", label=f"L{aid}",
                       username=f"u{aid}", toon_name=toon, species="cat",
                       dna="", accent="#4a8fe7", footer="Primary",
                       portrait_mode="render", state="idle", message="",
                       raw_error="")


@pytest.fixture
def reduced(monkeypatch):
    monkeypatch.setattr(motion, "is_reduced", lambda: True)


@pytest.fixture
def shelf(qapp):
    s = CardShelf()
    s.resize(880, 330)
    s.set_entries([_entry(a, f"T{a}") for a in "abcd"])
    s.show()
    qapp.processEvents()
    s.orders = []
    s.order_changed.connect(lambda ids: s.orders.append(list(ids)))
    s.clicks = []
    s.card_clicked.connect(s.clicks.append)
    yield s
    s.close()
    s.deleteLater()


def _mouse(widget, kind, glob, buttons=Qt.LeftButton, button=Qt.LeftButton):
    """A mouse event at a SCREEN point, as the pointer is: the card moves
    under it while it is dragged."""
    glob = QPointF(glob)
    local = QPointF(widget.mapFromGlobal(glob.toPoint()))
    ev = QMouseEvent(kind, local, glob,
                     Qt.NoButton if kind == QEvent.MouseMove else button,
                     buttons, Qt.NoModifier)
    QApplication.sendEvent(widget, ev)


def _drag(card, dx, steps=6, release=True):
    start = card.mapToGlobal(QPoint(card.width() // 2, card.height() // 2))
    _mouse(card, QEvent.MouseButtonPress, start)
    for i in range(1, steps + 1):
        _mouse(card, QEvent.MouseMove, start + QPoint(round(dx * i / steps), 0),
               button=Qt.NoButton)
    if release:
        _mouse(card, QEvent.MouseButtonRelease, start + QPoint(dx, 0),
               buttons=Qt.NoButton)


# ── the arithmetic ─────────────────────────────────────────────────────────

def test_moved_steps_one_place_and_stops_at_the_ends():
    assert moved(["a", "b", "c"], "b", -1) == ["b", "a", "c"]
    assert moved(["a", "b", "c"], "b", 1) == ["a", "c", "b"]
    assert moved(["a", "b", "c"], "a", -1) == ["a", "b", "c"]
    assert moved(["a", "b", "c"], "c", 1) == ["a", "b", "c"]
    assert moved(["a", "b"], "zzz", 1) == ["a", "b"]


def test_drop_index_is_the_nearest_slot_clamped():
    assert drop_index(0, 0, 100, 4) == 0
    assert drop_index(49, 0, 100, 4) == 0
    assert drop_index(51, 0, 100, 4) == 1
    assert drop_index(260, 0, 100, 4) == 3
    assert drop_index(-500, 0, 100, 4) == 0
    assert drop_index(900, 0, 100, 4) == 3
    assert drop_index(10, 0, 100, 1) == 0


# ── keyboard ───────────────────────────────────────────────────────────────

def test_alt_arrows_move_the_focused_card_and_keep_its_focus(shelf, reduced):
    card = shelf.card_for("c")
    card.setFocus()
    QTest.keyClick(card, Qt.Key_Left, Qt.AltModifier)
    assert shelf.order() == ["a", "c", "b", "d"]
    QTest.keyClick(card, Qt.Key_Left, Qt.AltModifier)
    assert shelf.order() == ["c", "a", "b", "d"]
    QTest.keyClick(card, Qt.Key_Right, Qt.AltModifier)
    assert shelf.order() == ["a", "c", "b", "d"]
    assert shelf.orders == [["a", "c", "b", "d"], ["c", "a", "b", "d"],
                            ["a", "c", "b", "d"]]
    assert shelf.card_for("c") is card and card.hasFocus()
    assert shelf.strip_widgets()[:4] == ["a", "c", "b", "d"]
    assert shelf.clicks == []                 # moving is not picking


def test_alt_arrows_work_while_one_of_the_cards_chips_has_focus(shelf, reduced):
    """A button takes plain arrows for moving focus; Alt + arrow on a
    card's own chip (Tab reaches them) still moves the card."""
    card = shelf.card_for("c")
    chip = card.star
    chip.setFocus()
    QTest.keyClick(chip, Qt.Key_Left, Qt.AltModifier)
    assert shelf.order() == ["a", "c", "b", "d"]
    assert chip.hasFocus()


def test_alt_left_on_the_first_card_does_nothing(shelf, reduced):
    card = shelf.card_for("a")
    card.setFocus()
    QTest.keyClick(card, Qt.Key_Left, Qt.AltModifier)
    assert shelf.order() == ["a", "b", "c", "d"] and shelf.orders == []


def test_space_and_enter_still_pick(shelf):
    card = shelf.card_for("b")
    card.setFocus()
    QTest.keyClick(card, Qt.Key_Space)
    QTest.keyClick(card, Qt.Key_Return)
    assert shelf.clicks == ["b", "b"] and shelf.orders == []


def test_a_moved_card_lands_in_its_new_slot(shelf, reduced):
    slots = [shelf.card_for(a).x() for a in "abcd"]
    shelf.move_card("a", 1)
    assert [shelf.card_for(a).x() for a in "bacd"] == slots


# ── drag ───────────────────────────────────────────────────────────────────

def test_a_small_wobble_is_a_pick_not_a_drag(shelf, reduced):
    _drag(shelf.card_for("b"), cs.DRAG_THRESHOLD - 1)
    assert shelf.clicks == ["b"]
    assert shelf.orders == [] and shelf.order() == ["a", "b", "c", "d"]


def test_dragging_past_a_neighbour_reorders_and_does_not_pick(shelf, reduced):
    a, b = shelf.card_for("a"), shelf.card_for("b")
    pitch = b.x() - a.x()
    _drag(shelf.card_for("c"), -pitch - 10)      # c over b's slot
    assert shelf.order() == ["a", "c", "b", "d"]
    assert shelf.orders == [["a", "c", "b", "d"]]
    assert shelf.clicks == []
    assert not shelf.is_dragging()


def test_dragging_to_the_far_end_clamps(shelf, reduced):
    _drag(shelf.card_for("a"), 5000)
    assert shelf.order() == ["b", "c", "d", "a"]


def test_dropping_where_it_started_changes_nothing(shelf, reduced):
    _drag(shelf.card_for("b"), 20)               # a drag, back in its own slot
    assert shelf.order() == ["a", "b", "c", "d"]
    assert shelf.orders == [] and shelf.clicks == []


def test_the_dragged_card_follows_the_pointer(shelf, reduced):
    card = shelf.card_for("b")
    x0 = card.x()
    _drag(card, 40, release=False)
    assert shelf.is_dragging() and card.x() == x0 + 40
    _mouse(card, QEvent.MouseButtonRelease, card.mapToGlobal(QPoint(5, 5)),
           buttons=Qt.NoButton)
    assert not shelf.is_dragging()


def test_neighbours_slide_into_the_gap_on_the_out_easing(shelf, monkeypatch):
    monkeypatch.setattr(motion, "is_reduced", lambda: False)
    a, b = shelf.card_for("a"), shelf.card_for("b")
    pitch = b.x() - a.x()
    slot_a = a.x()
    _drag(b, -pitch, release=False)              # b over a's slot: a slides right
    anim = shelf._slides.get("a")
    assert anim is not None
    assert anim.duration() == cs.SLIDE_MS == 320
    curve = anim.easingCurve()
    assert curve.type() == curve.Type.BezierSpline
    assert anim.endValue() == QPoint(slot_a + pitch, a.y())
    _mouse(b, QEvent.MouseButtonRelease, b.mapToGlobal(QPoint(5, 5)),
           buttons=Qt.NoButton)


def test_reduced_motion_moves_the_neighbours_at_once(shelf, reduced):
    a, b = shelf.card_for("a"), shelf.card_for("b")
    pitch = b.x() - a.x()
    slot_a = a.x()
    _drag(b, -pitch, release=False)
    assert shelf._slides == {}
    assert a.x() == slot_a + pitch
    _mouse(b, QEvent.MouseButtonRelease, b.mapToGlobal(QPoint(5, 5)),
           buttons=Qt.NoButton)


# ── the owner's render after a move ────────────────────────────────────────

def test_the_same_accounts_in_a_new_order_keep_their_cards(shelf, reduced):
    cards = {a: shelf.card_for(a) for a in "abcd"}
    cards["c"].setFocus()
    shelf.set_entries([_entry(a, f"T{a}") for a in "cabd"])
    assert shelf.order() == ["c", "a", "b", "d"]
    assert all(shelf.card_for(a) is cards[a] for a in "abcd")
    assert cards["c"].hasFocus()
    assert shelf.orders == []                    # told, not asked


def test_a_different_set_of_accounts_rebuilds(shelf, reduced):
    old = shelf.card_for("a")
    shelf.set_entries([_entry(a, f"T{a}") for a in "abce"])
    assert shelf.card_for("a") is not old
    assert shelf.order() == ["a", "b", "c", "e"]
