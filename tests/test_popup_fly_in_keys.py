"""Keys typed while a popup card flies in.

The card flies in as a picture for MS_POPUP_IN (340 ms) while the card
itself is hidden. The host had the focus then and dropped every key but
Esc, and the field got the focus only when the card landed. So a ToonGuard
code typed as the card showed lost its start (case L: the stub got "23" of
"890323"). A card that asks for text now shows its field outside the host's
area while the picture flies in, the field holding the focus, so the keys
go where they go after it lands. A card that asks for a choice takes keys
when it lands, as before: a key typed earlier is no answer to a question
not yet seen.
"""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLineEdit, QWidget

import utils.motion as app_motion
from utils import toonkit as tk
from utils.widgets.launchpad import popups


@pytest.fixture(autouse=True)
def _moving(qapp, monkeypatch):
    monkeypatch.setattr(app_motion, "_TEST_DURATION_SCALE", 1.0, raising=False)
    monkeypatch.setattr(app_motion, "is_reduced", lambda: False)


@pytest.fixture
def win(qapp):
    w = QWidget()
    w.resize(852, 830)
    w.toon_popup_host = tk.PopupHost(w, is_dark=False)
    w.show()
    w.activateWindow()
    qapp.processEvents()
    yield w
    w.toon_popup_host.abort()
    w.close()


def _code_card():
    field = tk.Field("Code", size="editor")
    field.setEchoMode(QLineEdit.Password)
    card = tk.PopupCard("Enter your ToonGuard code", [tk.popup.text("Type it."), field],
                        [tk.PopupKey("Cancel", ""),
                         tk.PopupKey("Sign in", "ok", "primary", default=True)])
    card.set_first_focus(field)
    field.returnPressed.connect(lambda: card.answer("ok"))
    return card, field


def _wait(qapp, ms):
    end = QTimer()
    end.setSingleShot(True)
    end.start(ms)
    while end.isActive():
        qapp.processEvents()


def _flying(host):
    return host.picture.isVisible()


def test_a_code_typed_while_the_card_flies_in_is_in_the_field(qapp, win):
    host = win.toon_popup_host
    card, field = _code_card()
    answers = []
    host.open(card, answers.append)
    assert _flying(host)
    assert QApplication.focusWidget() is field
    QTest.keyClicks(QApplication.focusWidget(), "890323")
    assert _flying(host)                           # all of it typed before landing
    _wait(qapp, 600)
    assert not _flying(host)
    assert field.text() == "890323"
    assert card.geometry() == host.card_rect()
    assert QApplication.focusWidget() is field
    QTest.keyClick(field, Qt.Key_Return)
    _wait(qapp, 400)
    assert answers == ["ok"]


def test_the_waiting_card_is_outside_the_host_not_under_the_picture(qapp, win):
    host = win.toon_popup_host
    card, _field = _code_card()
    host.open(card)
    assert card.isVisible()
    assert not card.geometry().intersects(host.rect())
    win.resize(900, 860)                           # placed again while flying
    qapp.processEvents()
    assert _flying(host) and not card.geometry().intersects(host.rect())
    _wait(qapp, 600)
    assert card.geometry() == host.card_rect()


def test_code_and_enter_typed_at_once_answer_with_the_code(qapp, win):
    """What an auto-type tool does the moment the card shows."""
    def type_all():
        QTest.keyClicks(QApplication.focusWidget(), "424242")
        QTest.keyClick(QApplication.focusWidget(), Qt.Key_Return)
    QTimer.singleShot(0, type_all)
    QTimer.singleShot(3000, win.toon_popup_host.abort)   # not answered: give up
    assert popups.ask_toonguard(win, "Hector") == "424242"


def test_esc_while_flying_cancels_at_once(qapp, win):
    host = win.toon_popup_host
    card, field = _code_card()
    answers = []
    host.open(card, answers.append)
    QTest.keyClicks(field, "12")
    QTest.keyClick(QApplication.focusWidget(), Qt.Key_Escape)
    qapp.processEvents()
    assert answers == [""] and not host.is_open()
    assert not host.picture.isVisible()


def test_a_card_that_asks_for_a_choice_takes_no_key_while_it_flies_in(qapp, win):
    host = win.toon_popup_host
    card = tk.PopupCard("Quit this game?", [tk.popup.text("It closes.")],
                        [tk.PopupKey("Cancel", ""),
                         tk.PopupKey("Quit", "ok", "danger", default=True)])
    answers = []
    host.open(card, answers.append)
    assert _flying(host) and card.isHidden()
    assert QApplication.focusWidget() is host
    QTest.keyClick(host, Qt.Key_Return)
    QTest.keyClick(host, Qt.Key_Space)
    _wait(qapp, 600)
    assert answers == [] and host.is_open()
    assert QApplication.focusWidget() is card.default_key()


def test_a_list_of_choices_is_a_choice_not_typing(qapp, win):
    picker = tk.OptionPicker([("a", "A", ""), ("b", "B", "")], "", columns=1)
    card = tk.PopupCard("Pick", [picker],
                        [tk.PopupKey("Cancel", ""), tk.PopupKey("Use", "ok", "primary", default=True)])
    card.set_first_focus(picker.keys()[0])
    assert card.typing_field() is None
    field = tk.Field("Code")
    card2 = tk.PopupCard("Code", [field], [tk.PopupKey("OK", "ok", default=True)])
    card2.set_first_focus(field)
    assert card2.typing_field() is field
