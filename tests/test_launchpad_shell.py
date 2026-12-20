"""The launchpad window's shell in the toon look (toon redesign handoff,
"Window shell"): the blue dotted sheet, the warn notice strip, the window
lights. Construction checks, offscreen."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtGui import QColor, QImage, QPainter, QRegion  # noqa: E402
from PySide6.QtWidgets import QFrame, QWidget  # noqa: E402

from utils.widget_text import tooltip_words
from utils.toonkit import tokens as T  # noqa: E402
from utils.widgets.launchpad.shell import (  # noqa: E402
    ADMIN_TEXT, NOTICE_H, NOTICE_LIP, AdminNoticeStrip, NoticeStrip, WindowSheet,
)


def _near(c: QColor, target, tol=4) -> bool:
    t = QColor(target)
    return (abs(c.red() - t.red()) <= tol and abs(c.green() - t.green()) <= tol
            and abs(c.blue() - t.blue()) <= tol)


def _grab(widget) -> QImage:
    image = QImage(widget.size(), QImage.Format_ARGB32)
    image.fill(Qt.transparent)
    p = QPainter(image)
    # Only what the widget paints itself (no palette background behind it).
    widget.render(p, QPoint(0, 0), QRegion(), QWidget.RenderFlag.DrawChildren)
    p.end()
    return image


# ── the sheet ───────────────────────────────────────────────────────────

@pytest.mark.parametrize("dark", [False, True], ids=["light", "dark"])
def test_the_sheet_is_logo_blue_with_a_white_dot_every_20_px(qapp, dark):
    sheet = WindowSheet(is_dark=dark)
    sheet.resize(200, 120)
    image = _grab(sheet)
    t = T.tokens(dark)
    assert _near(image.pixelColor(20, 20), t.sheet)           # between dots
    # A dot at the centre of each 20 px cell: lighter than the sheet.
    dot = image.pixelColor(30, 30)
    assert dot.lightness() > t.sheet.lightness() + 8
    assert image.pixelColor(50, 50).lightness() > t.sheet.lightness() + 8


def test_the_sheets_corners_are_round_and_square_when_maximized(qapp):
    sheet = WindowSheet(is_dark=False)
    sheet.resize(200, 120)
    assert sheet.corner_radius() == T.R_WIN == 16
    assert _grab(sheet).pixelColor(1, 1).alpha() == 0         # outside the corner
    sheet.set_corner_radius(0)
    assert _grab(sheet).pixelColor(1, 1).alpha() == 255


# ── the notice strip ────────────────────────────────────────────────────

@pytest.fixture
def host(qapp):
    parent = QWidget()
    parent.resize(820, 200)
    parent.show()
    yield parent
    parent.close()


def test_a_one_line_strip_elides_and_keeps_the_copy_as_tooltip(host, qapp):
    copy = "Your keyring is locked, so passwords are not saved between runs. " * 3
    strip = NoticeStrip(copy, wrap=False, parent=host)
    strip.show()
    strip.setGeometry(0, 0, 420, 40)
    qapp.processEvents()
    assert strip.height() == NOTICE_H + NOTICE_LIP
    assert strip.text().endswith("…") and strip.text() != copy
    assert tooltip_words(strip) == copy
    strip.setGeometry(0, 0, 800, 40)
    qapp.processEvents()
    assert len(strip.text()) > 60


def test_a_wrapping_strip_grows_to_fit_its_copy(host, qapp):
    strip = AdminNoticeStrip(parent=host)
    strip.show()
    strip.setGeometry(0, 0, 820, 40)
    qapp.processEvents()
    assert strip.full_text() == ADMIN_TEXT
    assert strip.height() > NOTICE_H + NOTICE_LIP              # two lines
    assert strip.heightForWidth(820) == strip.height()
    assert strip.action_key.text() == "Restart MultiTool as administrator"
    assert strip.action_key.isVisible() and strip.close_key.isVisible()
    strip.set_restart_shown(False)              # an account that cannot restart as itself
    assert not strip.action_key.isVisibleTo(strip) and strip.close_key.isVisible()
    strip.set_restart_shown(True)
    assert strip.action_key.isVisibleTo(strip)


def test_the_admin_strip_keeps_the_classic_banners_signals(host, qapp):
    strip = AdminNoticeStrip(parent=host)
    assert strip.objectName() == "admin_notice_banner"
    assert strip.isHidden()                                   # shown by the window
    strip.show()
    restarts, dismissed = [], []
    strip.restart_as_admin.connect(lambda: restarts.append(1))
    strip.dismissed.connect(lambda: dismissed.append(1))
    strip.action_key.click()
    assert restarts == [1]
    strip.set_restart_enabled(False)
    assert not strip.action_key.isEnabled()
    strip.close_key.click()
    assert dismissed == [1] and strip.isHidden()


@pytest.mark.parametrize("dark", [False, True], ids=["light", "dark"])
def test_the_strip_is_paper_in_the_warn_tint_with_the_sheets_lip(host, qapp, dark):
    strip = NoticeStrip("Checking your keyring…", wrap=False, parent=host,
                        is_dark=dark)
    strip.setGeometry(0, 0, 400, 40)
    qapp.processEvents()
    t = T.tokens(dark)
    image = _grab(strip)
    face = image.pixelColor(300, NOTICE_H // 2)
    if dark:            # the tint is translucent over the navy paper
        expected = T.mix(t.paper, QColor(t.warn_tint.red(), t.warn_tint.green(),
                                         t.warn_tint.blue()), t.warn_tint.alphaF())
    else:
        expected = t.warn_tint
    assert _near(face, expected, tol=6)
    assert _near(image.pixelColor(200, NOTICE_H + 1), t.lip)
    assert strip.height() == NOTICE_H + NOTICE_LIP
    assert _near(image.pixelColor(14 + 3, NOTICE_H // 2), t.warn, tol=10)   # the mark


# ── the window lights ───────────────────────────────────────────────────

class _Window(QWidget):
    pass


def _controller(qapp, toon):
    from utils.widgets.window_chrome import WindowChromeController
    window = _Window()
    window.resize(852, 300)
    header = QFrame(window)
    header.setGeometry(0, 0, 852, 108)
    chrome = WindowChromeController(window, header, toon=toon)
    chrome._cluster.layout().activate()
    chrome.reposition()
    return window, header, chrome


def test_the_toon_lights_are_15_px_8_apart_at_right_14_top_16(qapp):
    from utils.widgets.window_chrome import TOON_LIGHTS
    window, header, chrome = _controller(qapp, toon=True)
    dots = []
    for button in (chrome.btn_min, chrome.btn_max, chrome.btn_close):
        assert button._VISUAL_DIAMETER == 15 and button._lip == 2
        inset = (button._HIT - 15) / 2
        left = button.mapTo(header, QPoint(0, 0)).x() + inset
        top = button.mapTo(header, QPoint(0, 0)).y() + inset
        dots.append((left, top))
    assert [top for _l, top in dots] == [16, 16, 16]
    assert dots[1][0] - dots[0][0] == 15 + 8 and dots[2][0] - dots[1][0] == 15 + 8
    assert dots[2][0] + 15 == 852 - 14
    assert TOON_LIGHTS["colors"]["close"][0] == "#ff5f57"
    window.deleteLater()


def test_the_classic_lights_are_unchanged(qapp):
    window, header, chrome = _controller(qapp, toon=False)
    assert chrome.btn_close._VISUAL_DIAMETER == 16 and chrome.btn_close._lip == 0
    assert chrome._cluster.pos() == QPoint(852 - 12 - chrome._cluster.width(), 12)
    window.deleteLater()
