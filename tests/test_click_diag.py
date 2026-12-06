"""TTMT_CLICK_DIAG: the click and activation lines, from window filters
only (never an application event filter, which a QtWebEngine page crashes)."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QObject, QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QPushButton, QVBoxLayout, QWidget

from utils.click_diag import ClickDiag


def test_a_click_is_traced_at_the_window_and_at_the_widget(qapp):
    lines = []
    diag = ClickDiag(qapp, lines.append)
    try:
        top = QWidget()
        button = QPushButton("go", top)
        QVBoxLayout(top).addWidget(button)
        top.resize(200, 120)
        top.show()
        QTest.qWait(10)
        diag.sweep()                                 # a window that came later
        at = button.mapTo(top, button.rect().center())
        QTest.mouseClick(top.windowHandle(), Qt.LeftButton, Qt.NoModifier, at)
        presses = [l for l in lines if "press" in l]
        releases = [l for l in lines if "release" in l]
        assert presses[0].startswith("clickdiag press win=")
        assert presses[1] == "clickdiag press@widget QPushButton down=False enabled=True"
        assert releases[1] == "clickdiag release@widget QPushButton down=True enabled=True"
        top.close()
    finally:
        diag._sweeper.stop()
        diag.deleteLater()


def test_it_never_filters_the_application(qapp):
    diag = ClickDiag(qapp, lambda line: None)
    try:
        seen = []
        real = diag.eventFilter
        diag.eventFilter = lambda obj, ev: (seen.append(obj), real(obj, ev))[1]
        probe = QObject()
        qapp.sendEvent(probe, QEvent(QEvent.Type.User))
        del diag.eventFilter
        assert probe not in seen
    finally:
        diag._sweeper.stop()
        diag.deleteLater()
