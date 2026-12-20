"""Back on every site page: where it goes (WebPanels.can_go_back / go_back,
on the fake engine's page history) and the control itself (BackButton,
Back's key, the hint key). The three surfaces' wiring is tested with them:
tests/test_webpanels_windows.py (the docked and popped windows),
tests/test_extras_setup.py (the setup step); the real engine's history in
tests/test_webpanels_engine_qt.py."""
import os

os.environ.setdefault("TTMT_NO_VENV_REEXEC", "1")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QEvent, QKeyCombination, QPoint, Qt
from PySide6.QtGui import QImage, QKeyEvent, QKeySequence, QRegion
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QStyleFactory, QWidget

from utils.widget_text import tooltip_words
from utils import app_style
from utils.webpanels.panels import (BACK_HISTORY, BACK_START, FakeWebPanels, WebPanels,
                                    same_page)
from utils.webpanels.window import (BACK_KEYS, BackButton, back_key_for, back_tip,
                                    is_back_key)

KEY = "toonhq@0"
START = "https://toonhq.org/groups/"
GOOGLE = "https://accounts.google.com/o/oauth2/v2/auth?client_id=toonhq"


class Settings(dict):
    loaded_keys = frozenset()

    def set(self, key, value):
        self[key] = value


@pytest.fixture
def panels(qapp):
    made = []

    def make(pins=None):
        web = FakeWebPanels(Settings(), pins=pins if pins is not None
                            else {"toonhq": "ready", "ttrtracker": "ready"}, load_ms=5)
        made.append(web)
        return web

    yield make
    for web in made:
        web.shutdown()
    qapp.processEvents()


# -- where Back goes ------------------------------------------------------------

def test_at_the_start_with_no_history_back_goes_nowhere(panels):
    web = panels()
    page = web.page_widget(KEY)
    assert page.url().toString() == START and not page.can_go_back()
    assert web.can_go_back(KEY) == ""
    assert web.go_back(KEY) == "" and page.url().toString() == START


def test_after_a_link_back_steps_back_through_the_history(panels, capsys):
    web = panels()
    page = web.page_widget(KEY)
    page.set_path("/invasions/")
    assert web.can_go_back(KEY) == BACK_HISTORY
    assert web.go_back(KEY) == BACK_HISTORY
    assert page.url().toString() == START
    assert web.can_go_back(KEY) == ""
    assert f"[WebPanels] back {KEY}: history" in capsys.readouterr().out


def test_a_sign_in_page_that_replaced_the_history_goes_back_to_the_site(panels):
    """The player's case: Google's sign-in instead of Discord's, and a page
    that leaves nothing to go back through: Back still reaches ToonHQ."""
    web = panels()
    page = web.page_widget(KEY)
    page.navigate(GOOGLE, replace=True)
    assert not page.can_go_back()
    assert web.can_go_back(KEY) == BACK_START
    assert web.go_back(KEY) == BACK_START
    assert page.url().toString() == START
    assert page.history_urls() == [GOOGLE, START]
    assert web.can_go_back(KEY) == BACK_HISTORY       # and on, back to the sign-in


@pytest.mark.parametrize("a,b,same", [
    (START, "https://toonhq.org/groups", True),                       # trailing slash
    (START, "https://toonhq.org/groups/?ref=strip#top", True),        # query, fragment
    (START, "https://TOONHQ.org/groups/", True),                      # host case
    (START, "https://toonhq.org/invasions/", False),
    (START, "https://ttrtracker.com/groups/", False),
    (START, "", False),
])
def test_the_start_page_is_its_host_and_path(a, b, same):
    assert same_page(a, b) is same


def test_a_page_at_the_start_by_another_spelling_has_nowhere_to_go(panels):
    web = panels()
    page = web.page_widget(KEY)
    page.navigate("https://toonhq.org/groups?ref=strip#top", replace=True)
    assert web.can_go_back(KEY) == ""


def test_where_a_load_of_the_start_page_ended_counts_as_the_start(panels):
    """A site that redirects its start page: the page it lands on is the
    start, so Back is not lit there (it would only load it again)."""
    web = panels()
    page = web.page_widget(KEY)
    page.navigate("https://toonhq.org/accounts/login/", replace=True)
    assert web.can_go_back(KEY) == BACK_START
    web._landed_at_start(KEY, "https://toonhq.org/accounts/login/")
    assert web.can_go_back(KEY) == ""


def test_nothing_to_go_back_to_without_an_engine_a_page_or_the_site(panels):
    assert WebPanels(Settings()).can_go_back(KEY) == ""
    web = panels(pins={"toonhq": "not_connected"})
    assert web.can_go_back(KEY) == ""
    assert web.can_go_back("toonhq@3") == ""            # never loaded
    assert web.can_go_back("nowhere@0") == ""


def test_the_page_moving_says_so(panels):
    web = panels()
    page = web.page_widget(KEY)
    moved = []
    web.nav_changed.connect(moved.append)
    page.set_path("/invasions/")
    web.go_back(KEY)
    page.navigate(GOOGLE, replace=True)
    web.go_back(KEY)
    assert moved == [KEY] * 4


# -- the control ------------------------------------------------------------------

def test_the_button_says_where_it_goes_and_is_off_with_nowhere_to_go(qapp):
    b = BackButton("ToonHQ")
    assert b.size().width() == b.size().height() == 24
    assert not b.isEnabled() and b.focusPolicy() == Qt.NoFocus
    assert tooltip_words(b) == b.accessibleName() == "Back"
    b.set_kind(BACK_HISTORY)
    assert b.isEnabled() and b.focusPolicy() == Qt.TabFocus
    assert tooltip_words(b) == b.accessibleName() == "Back"
    b.set_kind(BACK_START)
    assert tooltip_words(b) == b.accessibleName() == "Back to ToonHQ"
    b.set_kind("")
    assert not b.isEnabled() and b.focusPolicy() == Qt.NoFocus
    assert BackButton("TTR Tracker", size=28).width() == 28
    assert back_tip(BACK_START, "TTR Tracker") == "Back to TTR Tracker"


def test_a_window_header_button_is_never_a_tab_stop(qapp):
    """A window that comes up hands its keyboard to its first Tab stop: it
    must be the page, not Back (Space would go back)."""
    b = BackButton("ToonHQ", tab_stop=False)
    b.set_kind(BACK_HISTORY)
    assert b.isEnabled() and b.focusPolicy() == Qt.NoFocus


def _picture(b, hover=False):
    b._hover = hover
    img = QImage(b.size(), QImage.Format_ARGB32_Premultiplied)
    img.fill(0)
    b.render(img, QPoint(), QRegion(), QWidget.RenderFlag.DrawChildren)   # no background
    return img


def _ink(img):
    """How much is painted: the sum of alpha over the picture."""
    return sum(img.pixelColor(x, y).alpha() for x in range(img.width())
               for y in range(img.height()))


def test_off_it_is_dimmed_and_never_lights_under_the_pointer(qapp):
    b = BackButton("ToonHQ")
    b.resize(24, 24)
    off, off_hover = _picture(b), _picture(b, hover=True)
    b.set_kind(BACK_HISTORY)
    on, on_hover = _picture(b), _picture(b, hover=True)
    assert off == off_hover                                  # no hover when off
    assert _ink(off) < 0.6 * _ink(on)                        # dimmed
    assert _ink(on_hover) > _ink(on)                         # the hover fill


def test_space_or_enter_presses_it_and_only_while_it_goes_somewhere(qapp):
    b = BackButton("ToonHQ")
    pressed = []
    b.clicked.connect(lambda: pressed.append(1))
    QTest.keyClick(b, Qt.Key_Return)
    assert pressed == []
    b.set_kind(BACK_HISTORY)
    for key in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
        QTest.keyClick(b, key)
    assert pressed == [1, 1, 1]


def test_its_tooltip_follows_the_hint_key(qapp):
    """Tooltips follow the hint key through the app's style, for every
    widget: Back's as well."""
    style = app_style.AppStyle(QStyleFactory.create("Fusion"))
    b = BackButton("ToonHQ")
    b.set_kind(BACK_START)
    wake = app_style._WAKE_UP
    try:
        app_style.set_hints_enabled(False)
        assert style.styleHint(wake, None, b) == app_style.NEVER_MS
        app_style.set_hints_enabled(True)
        assert style.styleHint(wake, None, b) != app_style.NEVER_MS
    finally:
        app_style.set_hints_enabled(True)


# -- Back's key ---------------------------------------------------------------------

def test_backs_key_is_alt_left_and_cmd_bracket_on_macos():
    assert back_key_for("linux") == (Qt.Key_Left, Qt.AltModifier)
    assert back_key_for("win32") == (Qt.Key_Left, Qt.AltModifier)
    key, mods = back_key_for("darwin")
    assert (key, mods) == (Qt.Key_BracketLeft, Qt.ControlModifier)   # Control is Command
    assert QKeySequence(QKeyCombination(mods, key)).toString() == "Ctrl+["


@pytest.mark.skipif(os.sys.platform == "darwin", reason="Alt+Left is the other platforms'")
def test_only_a_fresh_alt_left_is_backs_key():
    def press(key, mods, repeat=False):
        return QKeyEvent(QEvent.KeyPress, key, mods, "", repeat)
    assert BACK_KEYS.toString() == "Alt+Left"
    assert is_back_key(press(Qt.Key_Left, Qt.AltModifier))
    assert is_back_key(press(Qt.Key_Left, Qt.AltModifier | Qt.KeypadModifier))
    assert not is_back_key(press(Qt.Key_Left, Qt.AltModifier, repeat=True))
    assert not is_back_key(press(Qt.Key_Left, Qt.NoModifier))
    assert not is_back_key(press(Qt.Key_Left, Qt.ControlModifier))
    assert not is_back_key(press(Qt.Key_Left, Qt.AltModifier | Qt.ShiftModifier))
    assert not is_back_key(QKeyEvent(QEvent.KeyRelease, Qt.Key_Left, Qt.AltModifier))
