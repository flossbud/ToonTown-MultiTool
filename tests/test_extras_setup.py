"""The setup steps after Continue (README section 8): one per site switched on
and not connected, in the same window, with the site's real page lent to the
step. Driven by the web panels' fake engine (utils/webpanels/panels.py)."""
import os

os.environ.setdefault("TTMT_NO_VENV_REEXEC", "1")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtGui import QColor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QWidget

from utils.widget_text import tooltip_words
from utils.extras.flow import ENV, ExtrasFlow
from utils.webpanels import state as S
from utils.webpanels.panels import SETUP_SLOT
from utils.widgets.extras import setup_step
from utils.widgets.extras.setup_step import BOX_RADIUS, SetupStep


class _Settings:
    def __init__(self, data=None, loaded=()):
        self.data = dict(data or {})
        self.loaded_keys = frozenset(loaded)

    def get(self, key, default=None):
        return self.data.get(key, default)

    def set(self, key, value):
        self.data[key] = value


class _Arranger:
    def available(self):
        return True


def _wait(qapp, cond, ms=2000):
    for _ in range(ms // 5):
        if cond():
            return True
        QTest.qWait(5)
    return cond()


@pytest.fixture
def made(qapp):
    flows = []
    yield flows
    for flow, panels in flows:
        flow.shutdown()
        if flow.screen is not None:
            flow.screen.close()
            flow.screen.deleteLater()
        panels.shutdown()
    qapp.processEvents()


class _Host:
    """The strips: (window id, game, session slot, toon name) of each."""

    def __init__(self, order=()):
        self.rows = list(order)

    def order(self):
        return list(self.rows)

    def anchor_rect(self, site_id, strip):
        return None

    def surface(self, strip):
        return None


def _steps(made, sites=("toonhq", "ttrtracker"), force="1", pins=None, games=(),
           ports=None, settings=None, presenter=False):
    """A new player switches `sites` on and presses Continue, with `games`
    (strip rows) open on `ports` (window id -> Companion port)."""
    from utils.webpanels.panels import FakeWebPanels
    panels = FakeWebPanels(settings or _Settings(),
                           pins={"toonhq": "not_connected"} if pins is None else pins,
                           load_ms=5, port_map=lambda: dict(ports or {}))
    if games:
        panels.set_strip_host(_Host(games))
        panels.strips_changed()
        panels.start()
    flow = ExtrasFlow(_Settings(), panels, _Arranger(), environ={ENV: force})
    if presenter:
        from utils.webpanels.presenter import WebPanelsPresenter
        flow.presenter = WebPanelsPresenter(panels, settings)
    made.append((flow, panels))
    flow.start()
    flow.screen.resize(880, 776)
    flow.screen.show()
    for sid in sites:
        flow.widget.tile(sid).click()
    flow.widget.press_continue()
    return flow, panels


def test_both_sites_run_two_steps_toonhq_first(qapp, made, capsys):
    flow, panels = _steps(made)
    step = flow.step
    assert flow.active() and step.site_id == "toonhq"
    assert flow.screen.currentWidget() is step and flow.widget is None
    assert (step.title(), step.step_text(), step.next_button.text()) == (
        "Set up ToonHQ", "1 of 2", "Next: TTR Tracker")
    # Switched on by Continue: connected, Toon 1's page loading.
    assert panels.site_state("toonhq").connected is True
    assert panels.state("toonhq@99").load == S.LOADING
    assert step.host.view() == S.V_LOADING
    assert "[Extras] setup toonhq: shown (1 of 2), page of toonhq@99" in capsys.readouterr().out
    # The page arrives in the step, its address above it.
    assert _wait(qapp, lambda: step.host.view() == S.V_LIVE)
    page = panels.page_widget("toonhq@99")
    assert step.host.page() is page and page.isVisible()
    assert step.address.address() == panels.page_url("toonhq@99")


def test_next_keeps_the_site_connected_and_frees_its_page(qapp, made, capsys):
    flow, panels = _steps(made)
    assert _wait(qapp, lambda: flow.step.host.page() is not None)
    flow.step.next_button.click()
    assert panels.site_state("toonhq").connected is True
    assert panels.state("toonhq@99").load == S.UNLOADED       # no game: nothing kept
    step = flow.step
    assert (step.site_id, step.step_text(), step.next_button.text()) == (
        "ttrtracker", "2 of 2", "Finish")
    out = capsys.readouterr().out
    assert "[Extras] setup toonhq: next; connected" in out
    assert "[Extras] setup ttrtracker: shown (2 of 2), page of ttrtracker@99" in out


def test_the_step_page_is_at_a_seat_no_strip_takes(qapp, made):
    flow, panels = _steps(made, sites=("toonhq",))
    assert flow._step_key == f"toonhq@{SETUP_SLOT}" and SETUP_SLOT >= 4


def test_a_tracker_page_in_a_step_is_bound_to_no_game(qapp, made, capsys):
    """Condition 1: with a Rewritten game open on seat 0 (port 1547) the
    step's TTR Tracker page still reaches no game, and is never re-bound."""
    games = [("11", "ttr", 0, "Flossbud")]
    flow, panels = _steps(made, sites=("ttrtracker",), games=games, ports={"11": 1547})
    key = flow._step_key
    assert panels.game_port("ttrtracker@0") == 1547          # the toon's own copy
    assert panels.game_port(key) is None
    assert f"fake: loading {key} (game port None)" in capsys.readouterr().out
    assert _wait(qapp, lambda: panels.state(key).load != S.LOADING)
    panels._refresh_ports()
    assert all(k != key for k, _port in panels.ports_told)


def test_a_page_arriving_never_takes_the_keyboard(qapp, made, monkeypatch):
    """Condition 3: the keyboard stays on what had it, even when that was a
    button on a card the stack hides as the page arrives."""
    flow, panels = _steps(made, sites=("toonhq",))
    flow.screen.activateWindow()
    step = flow.step
    # The fake's 5 ms load must not finish while the error card is forced.
    # That would consume its only change signal with Retry still showing.
    load = panels._timers["toonhq@99"]
    load.stop()
    with monkeypatch.context() as patch:
        patch.setattr(panels, "page_view", lambda key: S.V_ERROR)
        flow._refresh_step()
        retry = step.host.card(S.V_ERROR).primary
        retry.setFocus()
        qapp.processEvents()
        assert retry.hasFocus()
        assert panels.state("toonhq@99").load == S.LOADING
    load.timeout.emit()
    assert step.host.view() == S.V_LIVE
    page = step.host.page()
    focus = qapp.focusWidget()
    assert focus is step.next_button
    assert not (focus is page or page.isAncestorOf(focus))
    # A click in the page gives it the keyboard; a refresh keeps it there.
    page.setFocus()
    flow._refresh_step()
    assert qapp.focusWidget() is page or page.isAncestorOf(qapp.focusWidget())


def test_waiting_for_the_game_shows_the_page_not_the_allow_card(qapp, made):
    flow, panels = _steps(made, sites=("ttrtracker",))
    assert _wait(qapp, lambda: panels.state("ttrtracker@99").load == S.NEEDS_ALLOW)
    assert flow.step.host.view() == S.V_LIVE and flow.step.host.page() is not None


def test_skip_leaves_the_site_on_but_not_connected(qapp, made, capsys):
    flow, panels = _steps(made, sites=("ttrtracker",))
    done = []
    flow.finished.connect(lambda: done.append(1))
    step = flow.step
    assert (step.step_text(), step.next_button.text()) == ("", "Finish")
    assert _wait(qapp, lambda: step.host.page() is not None)
    step.skip_button.click()
    st = panels.site_state("ttrtracker")
    assert (st.show_on_strips, st.connected) == (True, False)
    assert _nothing_loaded(panels, "ttrtracker")
    assert done == [1] and not flow.active() and flow.step is None
    out = capsys.readouterr().out
    assert "[Extras] setup ttrtracker: skipped; switched on, not connected" in out
    assert out.rstrip().endswith("[Extras] chooser done: launcher")


def _nothing_loaded(panels, sid):
    return (not panels.site_state(sid).connected
            and all(panels.page_widget(k) is None and panels.state(k).load == S.UNLOADED
                    for k in panels.keys(sid)))


def test_closing_the_window_mid_step_is_skip_for_the_rest(qapp, made, capsys):
    """Condition 2: the window steps aside while games are up; the step and
    those after it count as Skip and nothing of those sites stays loaded."""
    flow, panels = _steps(made, games=[("11", "ttr", 0, "Flossbud")])
    done = []
    flow.finished.connect(lambda: done.append(1))
    assert _wait(qapp, lambda: flow.step.host.page() is not None)
    flow.window_closed()
    assert done == [1] and not flow.active() and flow.step is None
    for sid in ("toonhq", "ttrtracker"):
        assert panels.site_state(sid).show_on_strips is True
        assert _nothing_loaded(panels, sid), sid
    assert ("[Extras] setup: window closed; counted as Skip for toonhq,ttrtracker "
            "(switched on, not connected)") in capsys.readouterr().out


def test_quitting_mid_step_is_skip_and_leaves_nothing(qapp, made, capsys):
    flow, panels = _steps(made)
    flow.step.next_button.click()                     # ToonHQ connected
    assert _wait(qapp, lambda: flow.step.host.page() is not None)
    done = []
    flow.finished.connect(lambda: done.append(1))
    flow.shutdown()
    assert done == [] and not flow.active()           # the app is going: no launcher
    assert panels.site_state("toonhq").connected is True
    assert _nothing_loaded(panels, "ttrtracker")
    assert "app quitting; counted as Skip for ttrtracker" in capsys.readouterr().out


def test_closing_before_continue_changes_nothing(qapp, made):
    from utils.webpanels.panels import FakeWebPanels
    panels = FakeWebPanels(_Settings(), pins={"toonhq": "not_connected"}, load_ms=5)
    settings = _Settings()
    flow = ExtrasFlow(settings, panels, _Arranger(), environ={ENV: "1"})
    made.append((flow, panels))
    flow.start()
    flow.widget.tile("toonhq").click()
    flow.window_closed()
    flow.shutdown()
    assert flow.active() and flow.widget is not None   # still there when it comes back
    assert settings.data == {} and not panels.site_state("toonhq").connected


def test_dry_shows_the_steps_and_connects_nothing(qapp, made, capsys):
    flow, panels = _steps(made, force="dry")
    assert flow.step.site_id == "toonhq"
    QTest.qWait(30)
    assert panels.site_state("toonhq").connected is False
    assert flow.step.host.page() is None
    assert "(dry: not connected, no page)" in capsys.readouterr().out
    flow.step.next_button.click()
    flow.step.next_button.click()
    assert not flow.active()
    assert panels.site_state("ttrtracker").connected is False


def test_a_site_already_connected_gets_no_step(qapp, made):
    flow, panels = _steps(made, sites=("toonhq",), pins={"toonhq": "ready"})
    assert not flow.active() and flow.step is None


def test_closing_the_app_mid_step_frees_the_page_before_the_engine_stops(qapp, made):
    import shiboken6
    flow, panels = _steps(made, sites=("toonhq",))
    step = flow.step
    assert _wait(qapp, lambda: step.host.page() is not None)
    page = step.host.page()
    flow.shutdown()
    assert step.host.page() is None and not shiboken6.isValid(page)
    panels.shutdown()                       # nothing left for the engine: no crash


def test_open_in_browser_and_try_again_reach_the_panels(qapp, made, monkeypatch):
    flow, panels = _steps(made, sites=("toonhq",))
    opened, retried = [], []
    monkeypatch.setattr(panels, "open_in_browser", lambda key: opened.append(key) or True)
    monkeypatch.setattr(panels, "retry", lambda key: retried.append(key))
    row = flow.step.address
    QTest.mouseClick(row, Qt.LeftButton, pos=row.link_rect().center().toPoint())
    flow.step.host.retry_clicked.emit()
    assert opened == ["toonhq@99"] and retried == ["toonhq@99"]
    assert flow.active()                    # the step stays


# ── the step's look ─────────────────────────────────────────────────────────

GROUPS = "https://toonhq.org/groups/"
GOOGLE = "https://accounts.google.com/o/oauth2/v2/auth?client_id=toonhq"


def _step_page(qapp, flow):
    assert _wait(qapp, lambda: flow.step.host.page() is not None)
    return flow.step.host.page()


def test_back_is_first_in_the_address_row_and_follows_the_page(qapp, made):
    flow, panels = _steps(made, sites=("toonhq",))
    step = flow.step
    page = _step_page(qapp, flow)
    back = step.back_button
    assert back.parent() is step.address
    assert back.geometry() == QRect(4, 4, 28, 28)
    assert back.geometry().right() < setup_step.LOCK_LEFT     # before the padlock
    assert not back.isEnabled() and back.focusPolicy() == Qt.NoFocus
    page.set_path("/invasions/")
    assert step.address.address() == "https://toonhq.org/invasions/"
    assert back.isEnabled() and tooltip_words(back) == back.accessibleName() == "Back"
    assert back.focusPolicy() == Qt.TabFocus                  # Tab reaches it here
    QTest.mouseClick(back, Qt.LeftButton)
    assert page.url().toString() == GROUPS and not back.isEnabled()
    # The player's slip: Google's sign-in, which leaves no history behind.
    page.navigate(GOOGLE, replace=True)
    assert tooltip_words(back) == "Back to ToonHQ"
    QTest.mouseClick(back, Qt.LeftButton)
    assert page.url().toString() == GROUPS
    assert step.address.address() == GROUPS


def test_the_mouses_back_button_and_backs_key_in_the_setup_step(qapp, made):
    from utils.webpanels.window import back_key_for
    import sys
    flow, panels = _steps(made, sites=("toonhq",))
    step = flow.step
    page = _step_page(qapp, flow)
    window = step.window()
    handle = window.windowHandle()

    def press(spot):
        QTest.mousePress(handle, Qt.BackButton, Qt.NoModifier, spot)
        QTest.mouseRelease(handle, Qt.BackButton, Qt.NoModifier, spot)

    page.set_path("/invasions/")
    press(step.footer.mapTo(window, QPoint(10, 10)))          # not over the page
    assert page.url().toString().endswith("/invasions/")
    press(page.mapTo(window, QPoint(40, 40)))
    assert page.url().toString() == GROUPS
    page.set_path("/invasions/")
    window.activateWindow()
    assert QTest.qWaitForWindowActive(window)
    page.field.setFocus()
    QTest.keyClick(handle, *back_key_for(sys.platform))
    assert page.url().toString() == GROUPS


def test_the_step_follows_the_engines_word_that_the_page_moved(qapp, made, monkeypatch):
    flow, panels = _steps(made, sites=("toonhq",))
    _step_page(qapp, flow)
    assert not flow.step.back_button.isEnabled()
    monkeypatch.setattr(panels, "_history_can_go_back", lambda key: True)
    panels.nav_changed.emit("toonhq@0")                    # another instance: not ours
    assert not flow.step.back_button.isEnabled()
    panels.nav_changed.emit(flow._step_key)
    assert flow.step.back_button.isEnabled()


def test_the_step_says_why_a_link_did_not_open_and_hides_a_sign_in_code(qapp, made, monkeypatch):
    flow, panels = _steps(made, sites=("toonhq",))
    page = _step_page(qapp, flow)
    say = "This page can’t open here. Use email to sign in here."
    monkeypatch.setattr(panels, "page_notice", lambda key: say if key == flow._step_key else "")
    panels.nav_changed.emit(flow._step_key)
    assert flow.step.address.address() == say
    monkeypatch.setattr(panels, "page_notice", lambda key: "")
    page.navigate("https://toonhq.org/confirm?code=secret#x")
    panels.nav_changed.emit(flow._step_key)
    assert flow.step.address.address() == "https://toonhq.org/confirm"


def test_a_dry_step_has_no_page_and_no_back(qapp, made):
    flow, panels = _steps(made, sites=("toonhq",), force="dry")
    assert flow.step.host.page() is None
    assert not flow.step.back_button.isEnabled()
    flow.step.back_button.click()
    flow.step.back_requested.emit("toonhq")               # nothing to do, no harm
    assert flow.active()


def _step(qapp, sid="toonhq", dark=True):
    step = SetupStep(sid, 0, 2, "TTR Tracker", dark)
    step.resize(880, 776)
    page = QWidget()
    page.setStyleSheet("background: #ff0000;")
    step.host.set_view(S.V_LIVE)
    step.host.set_page(page)
    step.show()
    qapp.processEvents()
    return step


def test_the_box_corners_clip_the_page(qapp):
    step = _step(qapp)
    img = step.grab().toImage()
    box = step.box_rect()
    corner = img.pixelColor(int(box.x() + 2), int(box.bottom() - 2))
    middle = img.pixelColor(int(box.center().x()), int(box.bottom() - 2))
    assert middle == QColor("#ff0000")
    assert corner != QColor("#ff0000")
    assert BOX_RADIUS == 12.0


def test_the_head_band_is_the_stage_and_the_footer_names_settings(qapp):
    step = _step(qapp)
    band = step.grab().toImage().pixelColor(step.width() // 2, 4)
    assert band.blue() > band.red() + 30
    assert step.footer.text() == "Skip it and connect later in Settings › Sites."
    assert step.address.address() == "https://toonhq.org/groups/"
    tracker = _step(qapp, "ttrtracker", dark=False)
    assert tracker.address.address() == "https://ttrtracker.com"
    assert tracker.footer.geometry().bottom() == tracker.height() - 1


def test_the_page_takes_the_rest_of_the_box(qapp):
    step = _step(qapp)
    box = step.box_rect()
    host = step.host.geometry()
    assert host.left() == int(box.x() + 1) and host.width() == int(box.width() - 2)
    assert step.address.geometry().bottom() < host.top()
    assert host.bottom() <= box.bottom()
    p = step.host.mapTo(step, QPoint(host.width() // 2, host.height() // 2))
    assert step.grab().toImage().pixelColor(p) == QColor("#ff0000")


def test_first_launch_sign_in_shows_the_legacy_notice(qapp, made, monkeypatch):
    from utils import engine_payload, settings_keys as sk
    monkeypatch.setattr(engine_payload, "legacy_notice_needed", lambda: True)
    settings = _Settings()
    flow, _ = _steps(made, settings=settings, presenter=True)
    try:
        assert _wait(qapp, lambda: flow.step.host.view() == S.V_LIVE)
        label = flow.step.host.findChild(QWidget, "legacyBrowserText")
        assert label and label.isVisible()
        assert settings.get(sk.LEGACY_BROWSER_NOTICE_SHOWN)
    finally:
        flow.presenter.shutdown()
