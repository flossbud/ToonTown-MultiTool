"""The Logs page of the toon Settings sheet: the design's look and words on
the console's own model, filter and follow contract."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from datetime import datetime

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget

import utils.motion as app_motion
from utils.widget_text import tooltip_words
from utils import toonkit as tk
from utils.toonkit import tokens as T
from utils.widgets.launchpad import logs_toon as lt
from utils.widgets.logs_console.logic import LogsLogic
from utils.widgets.logs_console.logs_card import LogsCard
from utils.widgets.logs_console.model import LogLineModel
from utils.widgets.logs_console.pane import LogConsolePane
from utils.widgets.logs_console.records import make_line

NOW = datetime(2026, 12, 7, 21, 35, 2)


@pytest.fixture(autouse=True)
def _still(qapp, monkeypatch):
    monkeypatch.setattr(app_motion, "_TEST_DURATION_SCALE", 0.0)
    monkeypatch.setattr(app_motion, "is_reduced", lambda: False)
    tk.FocusRing.pointer_used()
    yield


def _logs(qapp, lines=(), logging_on=True, is_dark=False, height=560):
    """The page body at the size the sheet gives it, in a window."""
    win = QWidget()
    win.resize(520, height + 40)
    model = LogLineModel(win)
    for message in lines:
        model.append(make_line(message, now=NOW))
    logs = lt.ToonLogs(model, logging_on, parent=win, is_dark=is_dark)
    logs.setGeometry(20, 20, 460, height)
    win.show()
    for _ in range(3):
        qapp.processEvents()
    logs._test_win = win
    return logs


LINES = ("[Input] Keyset 1 bound to Flossbud (TTR)", "[TTR API] Login OK · cookie issued",
         "[Hotkey] Registered 4 global chords", "plain terminal line",
         "[TTR API] Login attempt 1 failed: timeout, retrying")


def test_the_surface_is_named_on_the_look_line(qapp):
    assert "logs" in tk.look.surfaces()


def test_the_page_shares_the_consoles_logic(qapp):
    assert issubclass(lt.ToonLogs, LogsLogic) and issubclass(LogsCard, LogsLogic)
    assert issubclass(lt.ToonLogPane, LogConsolePane)
    for name in ("_on_copy", "_on_export", "_on_clear", "_rebuild_chips", "_scoped_tags",
                 "_on_scope_changed", "_on_query_changed", "_visible_lines"):
        assert name not in vars(lt.ToonLogs) and name not in vars(LogsCard), name
    for name in ("set_following", "_on_scroll_value", "_on_rows_inserted", "_on_clicked"):
        assert name not in vars(lt.ToonLogPane), name


def test_layout_is_the_designs(qapp):
    logs = _logs(qapp, LINES)
    keys = (logs.copy_btn, logs.export_btn, logs.clear_btn)
    assert [k.text() for k in keys] == ["Copy", "Export", "Clear"]
    assert logs.clear_btn.tone() == "danger" and logs.clear_btn.geometry().right() == 459
    assert all(k.height() == 37 and k.y() == 14 for k in keys)          # rule 2 + 12
    assert logs.export_btn.x() - logs.copy_btn.geometry().right() - 1 == 6
    assert logs.status.x() == 0 and logs.status.geometry().right() < logs.copy_btn.x()
    assert logs.segment.options() == ["All", "Terminal", "Input", "TTR API"]
    assert len({k.y() for k in logs.segment.keys()}) == 1               # never wraps
    assert logs.segment.y() == logs.search.y() == logs.follow_btn.y() == 14 + 37 + 10
    assert logs.search.height() == 34 and logs.search.x() == logs.segment.width() + 8
    assert logs.follow_btn.geometry().right() == 459
    chips = logs.chips()
    assert [c.label() for c in chips] == ["Input", "TTR API", "Hotkey"]
    assert chips[0].y() == logs.segment.y() + 37 + 10
    assert logs.pane.y() > chips[0].geometry().bottom() and logs.pane.width() == 460
    assert logs.pane.geometry().bottom() == logs.height() - 1
    assert not logs.turn_on_btn.isVisible()


def test_tag_keys_wrap_and_take_their_tag_colours(qapp):
    tags = ["[Credentials]", "[Service]", "[Hotkey]", "[TTR API]", "[Launch]", "[CCLauncher]",
            "[Input]", "[Profile]", "[KeepAlive]", "[Mystery]"]
    logs = _logs(qapp, [f"{tag} a line" for tag in tags])
    chips = logs.chips()
    assert len({c.y() for c in chips}) >= 2
    assert all(c.geometry().right() < 460 for c in chips)
    assert chips[0].dot_color().name() == T.LOG_TAG["[Credentials]"]
    assert chips[-1].dot_color().name() == T.LOG_TAG_FALLBACK
    assert logs.pane.y() > max(c.geometry().bottom() for c in chips)


def test_status_line_says_what_is_shown(qapp):
    logs = _logs(qapp, LINES)
    assert logs.status.text() == "Logging on · 5 lines · following"
    assert logs.status.is_on() and logs.status.shown_text() == logs.status.text()
    logs.search.setText("login")
    assert logs.status.text() == "Logging on · 2 lines matching · following"
    logs.search.setText("")
    QTest.mouseClick(logs.chips()[0], Qt.LeftButton)                    # [Input]
    assert logs.proxy.rowCount() == 1
    assert logs.status.text() == "Logging on · 1 line matching · following"
    QTest.mouseClick(logs.chips()[0], Qt.LeftButton)
    QTest.mouseClick(logs.follow_btn, Qt.LeftButton)
    assert logs.status.text() == "Logging on · 5 lines · paused"
    assert tooltip_words(logs.follow_btn) == "Resume auto-scroll"
    QTest.mouseClick(logs.follow_btn, Qt.LeftButton)
    assert logs.pane.is_following() and tooltip_words(logs.follow_btn) == "Pause auto-scroll"


def test_status_line_shortens_rather_than_cut_a_word(qapp):
    line = lt.StatusLine()
    line.set_state(True, "Logging on", " · 2,000 lines matching · following",
                   (" · 2,000 lines · following", " · following"))
    line.resize(400, 34)
    assert line.shown_text() == "Logging on · 2,000 lines matching · following"
    line.resize(240, 34)
    assert line.shown_text() == "Logging on · 2,000 lines · following"
    line.resize(160, 34)
    assert line.shown_text() == "Logging on · following"
    line.resize(90, 34)
    assert line.shown_text() == "Logging on"
    assert line.text() == "Logging on · 2,000 lines matching · following"     # for a reader


def test_source_picker_scopes_lines_and_tags(qapp):
    logs = _logs(qapp, LINES)
    QTest.mouseClick(logs.segment.keys()[3], Qt.LeftButton)             # TTR API
    assert logs.proxy.rowCount() == 2 and [c.label() for c in logs.chips()] == ["TTR API"]
    QTest.mouseClick(logs.segment.keys()[1], Qt.LeftButton)             # Terminal
    assert logs.proxy.rowCount() == 1 and logs.chips() == []
    assert logs.pane.y() == logs.segment.y() + 37 + 10                  # the tags' line is gone


def test_logging_off_shows_turn_on_and_says_so(qapp):
    logs = _logs(qapp, (), logging_on=False)
    asked = []
    logs.turn_on_requested.connect(lambda: asked.append(1))
    assert logs.turn_on_btn.isVisible() and logs.turn_on_btn.text() == "Turn on"
    assert logs.turn_on_btn.geometry().right() < logs.copy_btn.x()
    assert logs.status.text() == "Logging is off · 0 lines kept" and not logs.status.is_on()
    assert logs.pane.empty_label.isVisible()
    assert logs.pane.empty_label.text() == "Logging is off, so nothing is being recorded."
    QTest.mouseClick(logs.turn_on_btn, Qt.LeftButton)
    assert asked == [1] and not logs.logging()                 # the owner switches it
    logs.set_logging(True)
    assert not logs.turn_on_btn.isVisible()
    assert logs.status.text() == "Logging on · 0 lines · following"
    assert logs.pane.empty_label.text() == "Nothing logged yet."
    assert logs.status.width() > 150


def test_empty_words_for_a_filter_with_no_match(qapp):
    logs = _logs(qapp, LINES)
    assert not logs.pane.empty_label.isVisible()
    logs.search.setText("zzz")
    assert logs.pane.empty_label.isVisible()
    assert logs.pane.empty_label.text() == 'No matching lines for "zzz".'
    logs.search.setText("")
    QTest.mouseClick(logs.segment.keys()[2], Qt.LeftButton)             # Input: one line
    logs.model.clear_scope("input")
    logs._refresh_empty_state()
    assert logs.pane.empty_label.text() == "No matching lines."


def test_the_dot_breathes_only_while_logging_and_on_screen(qapp, monkeypatch):
    monkeypatch.setattr(app_motion, "_TEST_DURATION_SCALE", 1.0)
    logs = _logs(qapp, LINES)
    assert logs.status.pulsing()
    logs.set_logging(False)
    assert not logs.status.pulsing()
    logs.set_logging(True)
    assert logs.status.pulsing()
    logs._test_win.hide()
    assert not logs.status.pulsing()                            # no timer on a hidden page
    monkeypatch.setattr(app_motion, "is_reduced", lambda: True)
    logs._test_win.show()
    qapp.processEvents()
    assert not logs.status.pulsing()                            # still under reduced motion


def test_copy_export_and_clear_speak_through_the_windows_toast(qapp, monkeypatch, tmp_path):
    said = []
    monkeypatch.setattr(tk.Toast, "show_in",
                        classmethod(lambda cls, parent, text, *a, **k: said.append(text)))
    logs = _logs(qapp, LINES)
    QTest.mouseClick(logs.copy_btn, Qt.LeftButton)
    assert said[-1] == "Copied 5 lines."
    copied = QApplication.clipboard().text().splitlines()
    assert copied[0] == "[21:35:02] [Input] Keyset 1 bound to Flossbud (TTR)" and len(copied) == 5
    out = tmp_path / "x.log"
    monkeypatch.setattr("PySide6.QtWidgets.QFileDialog.getSaveFileName",
                        staticmethod(lambda *a, **k: (str(out), "")))
    QTest.mouseClick(logs.export_btn, Qt.LeftButton)
    assert said[-1] == "Exported 5 lines to a .log file."
    assert out.read_text(encoding="utf-8").count("\n") == 5
    QTest.mouseClick(logs.segment.keys()[2], Qt.LeftButton)             # Input
    QTest.mouseClick(logs.clear_btn, Qt.LeftButton)
    assert said[-1] == "Input lines cleared." and logs.model.rowCount() == 3   # [Hotkey] too
    QTest.mouseClick(logs.segment.keys()[0], Qt.LeftButton)
    QTest.mouseClick(logs.clear_btn, Qt.LeftButton)
    assert said[-1] == "Logs cleared." and logs.model.rowCount() == 0
    QTest.mouseClick(logs.copy_btn, Qt.LeftButton)
    assert said[-1] == "Nothing to copy"
    assert logs.pane.toast.isHidden()                           # the old pane toast is unused


def test_a_click_copies_the_line(qapp):
    logs = _logs(qapp, LINES)
    index = logs.proxy.index(1, 0)
    rect = logs.pane.view.visualRect(index)
    QTest.mouseClick(logs.pane.view.viewport(), Qt.LeftButton, pos=rect.center())
    assert QApplication.clipboard().text() == "[21:35:02] [TTR API] Login OK · cookie issued"
    assert logs.pane.delegate._copied is not None
    assert tooltip_words(logs.pane.view) == "Click to copy line"


def test_scrolling_away_pauses_and_the_jump_key_comes_back(qapp):
    logs = _logs(qapp, [f"[Input] line {i}" for i in range(80)], height=420)
    qapp.processEvents()
    pane = logs.pane
    bar = pane.view.verticalScrollBar()
    assert pane.is_following() and bar.maximum() > 0 and not pane.jump_pill.isVisible()
    bar.setValue(bar.maximum())
    bar.setValue(0)                                             # scrolled up
    assert not pane.is_following() and tooltip_words(logs.follow_btn) == "Resume auto-scroll"
    logs.model.append(make_line("[Input] newer", now=NOW))
    logs.model.append(make_line("[Input] newest", now=NOW))
    qapp.processEvents()
    jump = pane.jump_pill
    assert isinstance(jump, tk.SoftKey) and jump.tone() == "jump" and jump.isVisible()
    assert jump.text() == "2 new lines"
    assert abs(jump.geometry().center().x() - pane.width() // 2) <= 1
    assert pane.height() - jump.geometry().bottom() - 1 == 12
    QTest.mouseClick(jump, Qt.LeftButton)
    qapp.processEvents()
    assert pane.is_following() and not jump.isVisible()


def test_the_pane_is_dark_in_both_themes(qapp):
    for dark in (False, True):
        logs = _logs(qapp, LINES, is_dark=dark)
        t = tk.tokens(dark)
        img = logs.pane.grab().toImage()
        assert img.pixelColor(230, 1).name() == t.log_edge.name()       # the 2 px edge
        assert img.pixelColor(230, logs.pane.height() - 20).name() == t.log_bg.name()
        lines = logs.pane.delegate
        assert (lines.LINE_H, lines.PAD_V, lines.PAD_H, lines.GAP) == (17, 2, 8, 8)
        colours = lines._tokens(dark)
        assert colours["levels"]["error"] == "#ff8f8f" and colours["ts"] == "#8fa3bd"
        assert colours["tags"]["[Hotkey]"] == "#e77aa8"
    logs.apply_theme(False)
    assert not logs.search.is_dark and not logs.pane._dark and not logs.pane.jump_pill.is_dark


def test_lines_wrap_inside_the_pane(qapp):
    long = "[CCLauncher] " + "resolve_proton: Proton 9.0-4 (Steam library), cached " * 4
    logs = _logs(qapp, [long, "[Input] short"])
    view = logs.pane.view
    tall = view.visualRect(logs.proxy.index(0, 0))
    short = view.visualRect(logs.proxy.index(1, 0))
    assert short.height() == 17 + 4 and tall.height() > 3 * 17
    assert tall.right() <= view.viewport().width()
