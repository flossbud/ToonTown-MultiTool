"""The application style: no focus rectangles, and the hover-hints switch.

Hints off must hide every tooltip but the hints toggle's own, as the old
application event filter did, without any application event filter (one
crashes the process once a QtWebEngine page gets a pointer event). Checked
with real tooltips: offscreen, Qt's own tooltip timer, real pointer moves.
"""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QPoint
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication, QPushButton, QStyle, QToolTip, QVBoxLayout, QWidget,
)

from utils import app_style
from utils.app_style import ALWAYS_TOOLTIP, AppStyle


@pytest.fixture(params=["widget sheet", "application sheet"])
def styled(qapp, request):
    """Both ways a stylesheet wraps the style: on a widget, and on the
    application (the themes set one; Qt then puts its stylesheet style in
    front of the application style)."""
    before = qapp.style().objectName()
    sheet_before = qapp.styleSheet()
    qapp.setStyle(AppStyle(qapp.style().objectName() or "fusion"))
    if request.param == "application sheet":
        qapp.setStyleSheet("QPushButton { color: #0c0; } QToolTip { color: #fff; }")
    top = QWidget()
    top.setStyleSheet("QPushButton { color: #c00; }")    # widgets with a sheet too
    lay = QVBoxLayout(top)
    plain = QPushButton("plain")
    plain.setToolTip("plain tip")
    toggle = QPushButton("toggle")
    toggle.setToolTip("toggle tip")
    toggle.setProperty(ALWAYS_TOOLTIP, True)
    lay.addWidget(plain)
    lay.addWidget(toggle)
    top.resize(300, 200)
    top.show()
    top.activateWindow()
    QTest.qWaitForWindowActive(top)
    yield top, plain, toggle
    QToolTip.hideText()
    app_style.set_hints_enabled(True)
    top.close()
    qapp.setStyleSheet(sheet_before)
    qapp.setStyle(before or "fusion")


def hover(top, widget, wait=1100):
    """Move the pointer onto `widget` through the window, as the system
    does, and return every tooltip text seen while waiting."""
    handle = top.windowHandle()
    at = widget.mapTo(top, widget.rect().center())
    QTest.mouseMove(handle, at - QPoint(3, 0))
    QTest.mouseMove(handle, at)
    seen = set()
    for _ in range(wait // 50):
        QTest.qWait(50)
        if QToolTip.isVisible():
            seen.add(QToolTip.text())
    return seen


def away(top):
    QTest.mouseMove(top.windowHandle(), QPoint(2, 2))
    QToolTip.hideText()
    QTest.qWait(400)


def test_hints_on_shows_tooltips(styled):
    top, plain, toggle = styled
    assert hover(top, plain) == {"plain tip"}


def test_hints_off_hides_every_tooltip_but_the_toggles(styled):
    top, plain, toggle = styled
    app_style.set_hints_enabled(False)
    assert hover(top, plain) == set()
    away(top)
    assert hover(top, toggle) == {"toggle tip"}


def test_hints_off_no_tooltip_right_after_the_toggles_own(styled):
    """Qt shows the next tooltip at once for a while after one showed; with
    hints off, moving off the toggle must not show the next widget's."""
    top, plain, toggle = styled
    app_style.set_hints_enabled(False)
    assert hover(top, toggle) == {"toggle tip"}
    assert "plain tip" not in hover(top, plain)


def test_hints_back_on_shows_tooltips_again(styled):
    top, plain, toggle = styled
    app_style.set_hints_enabled(False)
    assert hover(top, plain) == set()
    app_style.set_hints_enabled(True)
    away(top)
    assert hover(top, plain) == {"plain tip"}


def test_no_focus_rectangles(qapp):
    from PySide6.QtGui import QImage, QPainter
    from PySide6.QtWidgets import QStyleOptionFocusRect
    style = AppStyle("fusion")
    img = QImage(40, 40, QImage.Format_ARGB32)
    img.fill(0)
    opt = QStyleOptionFocusRect()
    opt.rect = img.rect().adjusted(4, 4, -4, -4)
    p = QPainter(img)
    style.drawPrimitive(QStyle.PE_FrameFocusRect, opt, p)
    p.end()
    assert all(img.pixel(x, y) == 0 for x in range(40) for y in range(40))
