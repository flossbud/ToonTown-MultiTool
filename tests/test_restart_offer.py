"""Both windows wait for the same plain worker result before offering a restart."""

import ast
import inspect
import threading
import time

import pytest
from PySide6.QtCore import QObject
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from utils import elevation_offer as offer, win32_elevation as elevation


GAME = {"window_id": "10", "pid": 44}
YES = elevation.RestartDecision(True, "protected all-users installation")
NO = elevation.RestartDecision(False, "writable install path")


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def wait_until(done):
    deadline = time.monotonic() + 6
    while not done() and time.monotonic() < deadline:
        QTest.qWait(10)
    assert done()


class Page(QObject):
    def __init__(self):
        super().__init__()
        self.ui = threading.get_ident()
        self.offers = offer.RestartCheck(self)
        self.banners = []
        self.asked = []
        self.offers.attach(self)

    def _maybe_show_admin_notice(self, games):
        assert threading.get_ident() == self.ui
        self.banners.append((list(games), self.offers.decision, self.offers.busy))

    def _on_elevated_game(self, details, *, explain=False):
        assert threading.get_ident() == self.ui
        self.asked.append((details, self.offers.decision, explain))


def test_a_tree_walk_runs_only_for_an_above_us_game_and_repeats_on_click(app, monkeypatch, capsys):
    page = Page()
    calls = []
    first = threading.Event()
    release = threading.Event()

    def check(*, launch, cancelled):
        assert threading.get_ident() != page.ui
        calls.append(launch)
        first.set()
        assert release.wait(5)
        return NO if launch else YES, False

    monkeypatch.setattr(elevation, "immediate_refusal", lambda: None)
    monkeypatch.setattr(elevation, "restart_attempt", check)
    page.offers.changed([])
    assert not calls and not page.offers.busy
    page.offers.changed([GAME])
    page.offers.changed([GAME])
    assert first.wait(3)
    assert page.offers.busy and not page.asked and page.offers.decision is None
    release.set()
    wait_until(lambda: len(page.asked) == 1)
    assert page.asked == [(GAME, YES, False)]
    assert page.banners[-1] == ([GAME], YES, False)
    page.offers.changed([GAME])
    assert calls == [False]
    page.offers.restart(lambda: calls.append("flush"), lambda: calls.append("quit"))
    page.offers.restart(lambda: calls.append("duplicate"), lambda: calls.append("quit"))
    wait_until(lambda: not page.offers.busy)
    assert calls == [False, "flush", True]
    assert page.banners[-1] == ([GAME], NO, False)
    assert page.asked[-1] == (GAME, NO, True)
    lines = capsys.readouterr().out
    assert lines.count(YES.stamp()) == lines.count(NO.stamp()) == 1
    page.offers.restart(lambda: calls.append("wrong"), lambda: calls.append("wrong"))
    assert calls == [False, "flush", True]


@pytest.mark.parametrize("stopped", [True, False])
def test_no_stale_offer_when_the_game_or_window_closes(app, monkeypatch, stopped):
    done = threading.Event()
    page = Page()

    def check(*, launch, cancelled):
        deadline = time.monotonic() + 4
        while not cancelled() and time.monotonic() < deadline:
            time.sleep(.005)
        if cancelled():
            done.set()
        return YES, False

    monkeypatch.setattr(elevation, "immediate_refusal", lambda: None)
    monkeypatch.setattr(elevation, "restart_attempt", check)
    page.offers.changed([GAME])
    if stopped:
        page.offers.shutdown()
    else:
        page.offers.changed([])
    assert done.wait(3)
    QTest.qWait(100)
    assert not page.asked and page.offers.decision is None


@pytest.mark.parametrize("started", [True, False])
def test_only_successful_restart_quits_and_on_the_gui_thread(app, monkeypatch, started):
    page = Page()
    monkeypatch.setattr(elevation, "immediate_refusal", lambda: None)
    monkeypatch.setattr(elevation, "restart_attempt",
                        lambda *, launch, cancelled: (YES, started and launch))
    page.offers.changed([GAME])
    wait_until(lambda: bool(page.asked))
    exits = []
    page.offers.restart(None, lambda: exits.append(threading.get_ident()))
    wait_until(lambda: not page.offers.busy)
    assert exits == ([page.ui] if started else [])
    assert len(page.asked) == 1
    if not started:
        assert page.banners[-1] == ([GAME], YES, False)


def test_worker_is_a_free_function_with_no_ui_arguments_or_imports():
    assert list(inspect.signature(offer._check_worker).parameters) == ["launch", "cancel", "results"]
    tree = ast.parse(inspect.getsource(offer._check_worker))
    assert not any(isinstance(n, (ast.Import, ast.ImportFrom)) for n in ast.walk(tree))
    assert all(name not in inspect.getsource(offer._check_worker)
               for name in ("QObject", "QTimer", "Signal", "self.", "PySide"))


@pytest.mark.parametrize("reason,expected", [
    (elevation.SOURCE, "MultiTool can’t restart as administrator from source. "
     "Start the game without administrator rights, or install MultiTool for all users in Program Files."),
    (elevation.NOT_AN_ADMINISTRATOR, "MultiTool can’t send it keys or move its window. "
     "Start the game without administrator rights."),
    (NO.reason, "MultiTool can’t send it keys or move its window. "
     "Start the game without administrator rights, or reinstall MultiTool for all users in Program Files."),
])
def test_both_dialogs_and_banners_explain_refusals_without_a_restart_button(
        app, monkeypatch, reason, expected):
    from utils.widget_text import tooltip_words
    from utils.widgets.admin_notice_banner import AdminNoticeBanner
    from utils.widgets.launchpad import popups
    from utils.widgets.launchpad.shell import AdminNoticeStrip
    from utils.widgets.uipi_elevation_dialog import UipiElevationDialog

    decision = elevation.RestartDecision(False, reason)
    line = offer.message(decision)
    assert line == expected
    dialog = UipiElevationDialog(can_restart=False, line=line)
    assert dialog.keys() == ["OK"] and dialog._body.text() == expected
    seen = []
    monkeypatch.setattr(popups.tk, "ask", lambda _, title, blocks, keys: seen.append((blocks, keys)))
    assert popups.uipi_elevation(None, False, line=line) == ""
    blocks, keys = seen[0]
    assert expected in str(blocks) and len(keys) == 1
    classic, strip = AdminNoticeBanner(), AdminNoticeStrip()
    classic.set_decision(decision)
    strip.set_decision(decision)
    assert classic._restart_btn.isHidden() and strip.action_key.isHidden()
    assert expected in tooltip_words(classic._label)
    assert expected in strip.full_text() and expected in tooltip_words(strip)


def test_plain_data_failure_and_decision_in_the_window_log(app, monkeypatch, capsys):
    from types import SimpleNamespace
    page = Page()
    log = []
    page.debug_tab = SimpleNamespace(logging_enabled=True, append_log=log.append)
    monkeypatch.setattr(elevation, "immediate_refusal", lambda: None)
    def error(**kwargs):
        raise PermissionError("private path")
    monkeypatch.setattr(elevation, "restart_attempt", error)
    page.offers.changed([GAME])
    wait_until(lambda: not page.offers.busy)
    refusal = elevation.RestartDecision(False, elevation.UNVERIFIED)
    assert page.offers.decision.reason == refusal.reason
    assert not page.offers.decision.eligible
    line = "[Elevation] restart refused (could not verify the installation: PermissionError)"
    assert log == [line]
    text = capsys.readouterr().out
    assert "private path" not in text and text.count(line) == 1
