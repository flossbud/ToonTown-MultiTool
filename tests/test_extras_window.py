"""The extras chooser in the real launchpad window: it stands in front of
the launcher, hides the sheet pills, holds What's new back, and gives the
launcher back on Continue. Plus Instant action's row in Settings."""
import os

os.environ.setdefault("TTMT_NO_VENV_REEXEC", "1")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from tests.test_launchpad_window import _dispose
from utils import settings_keys as sk
from utils.extras import plan as P


@pytest.fixture
def make_window(qapp, monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("TTMT_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("TTMT_GRANDSTAND", "1")
    monkeypatch.setenv("TTMT_WEB_PANELS", "0")
    monkeypatch.setattr("utils.update_checker.UpdateChecker.check_async",
                        lambda self, *, manual: True)
    monkeypatch.setattr("utils.launchpad_window._quit_app", lambda: None)
    from utils.launchpad_window import LaunchpadWindow
    # No What's new timer, no update thread: the tests call what they need.
    monkeypatch.setattr(LaunchpadWindow, "_maybe_kick_off_startup_check", lambda self: None)
    made = []

    def _make(chooser="1", self_check=False):
        if self_check:
            monkeypatch.setenv("TTMT_SELF_CHECK", "1")
        else:
            monkeypatch.delenv("TTMT_SELF_CHECK", raising=False)
        if chooser is None:
            monkeypatch.delenv("TTMT_EXTRAS_CHOOSER", raising=False)
        else:
            monkeypatch.setenv("TTMT_EXTRAS_CHOOSER", chooser)
        win = LaunchpadWindow()
        win.resize(880, 860)
        win.show()
        qapp.processEvents()
        made.append(win)
        return win

    yield _make
    for win in made:
        _dispose(win, qapp)


def test_forced_it_stands_in_front_of_the_launcher(make_window):
    win = make_window("1")
    assert win.extras.active()
    chooser = win.extras.widget
    assert chooser.isVisible()
    assert not win.launch_tab.isVisible()
    assert not win.header.buttons.isVisible()
    assert chooser.geometry().top() >= win.header.geometry().bottom()


def test_no_sheet_opens_over_it(make_window, capsys):
    from utils.widgets.launchpad.header import SHEET_SETTINGS
    win = make_window("1")
    win.open_sheet(SHEET_SETTINGS)
    assert win.open_sheet_name() is None
    assert "the chooser is up" in capsys.readouterr().out


def test_whats_new_waits_for_continue(make_window, monkeypatch):
    win = make_window("dry")
    shown = []
    win._maybe_show_whats_new()
    assert win._whats_new_deferred is True
    monkeypatch.setattr(type(win), "_show_whats_new", lambda self: shown.append(1))
    import utils.update_flow as uf
    monkeypatch.setattr(uf, "whats_new_to_show", lambda *a, **k: object())
    win.extras.widget.press_continue()
    assert not win.extras.active()
    assert win.launch_tab.isVisible() and win.header.buttons.isVisible()
    assert shown == [1] and win._whats_new_deferred is False


def test_continue_writes_through_the_real_settings(make_window):
    win = make_window("1")
    win.extras.widget.tile("click_sync").click()
    win.extras.widget.press_continue()
    assert win.settings_manager.get(sk.CLICK_SYNC_ENABLED) is True
    assert win.settings_manager.get(sk.EXTRAS_PRESENTED)[:3] == [
        "keep_alive", "click_sync", "instant_action"]


def test_offscreen_and_self_check_never_show_it(make_window, capsys):
    win = make_window(None)
    assert win.extras.plan.reason == P.HEADLESS and not win.extras.active()
    assert win.launch_tab.isVisible() and win.header.buttons.isVisible()
    win2 = make_window("1", self_check=True)
    assert win2.extras.plan.reason == P.HEADLESS and win2.extras.widget is None
    out = capsys.readouterr().out
    assert out.count("[Extras] chooser=skipped:headless") == 2


def test_the_theme_follows_into_the_chooser(make_window):
    win = make_window("1")
    win.settings_manager.set("theme", "light")
    win.on_theme_changed()
    assert win.extras.widget._dark is False
