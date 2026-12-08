"""Run by tests/test_no_python_accessibility.py in its own process.

The kit is imported as the app imports it, a kit key and a web view are shown,
and the web view's page takes the focus by a press inside it and by setFocus
on its focus proxy. Prints ALIVE and exits 0 when the process survives.
Exits 3 (the test skips) when QtWebEngine cannot start here.

usage: python tests/_a11y_web_focus.py inactive|active
"""
from __future__ import annotations

import faulthandler
import os
import sys

faulthandler.enable()
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PySide6.QtCore import QEvent, QPoint, Qt, QTimer  # noqa: E402
from PySide6.QtGui import QAccessible, QFocusEvent  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QVBoxLayout, QWidget  # noqa: E402

app = QApplication(sys.argv[:1])

import utils.toonkit as tk  # noqa: E402  the kit, as the app imports it
import utils.widgets.launchpad.popups  # noqa: E402,F401  the window's popups

try:
    from PySide6.QtWebEngineWidgets import QWebEngineView
except ImportError as exc:
    print("NOENGINE", exc, flush=True)
    sys.exit(3)

if sys.argv[1] == "active":
    QAccessible.setActive(True)

window = QWidget()
layout = QVBoxLayout(window)
key = tk.SoftKey("Play")
layout.addWidget(key)
view = QWebEngineView()
view.setMinimumSize(420, 260)
layout.addWidget(view)
view.setHtml("<body><input autofocus value='hello'></body>")
window.show()
key.setFocus()


def take_the_focus():
    proxy = view.focusProxy()
    target = proxy or view
    window.activateWindow()
    QTest.mouseClick(target, Qt.LeftButton, Qt.NoModifier, QPoint(40, 40))
    target.setFocus(Qt.MouseFocusReason)
    QApplication.sendEvent(target, QFocusEvent(QEvent.FocusIn, Qt.MouseFocusReason))
    key.setFocus()                      # and back to a kit control
    target.setFocus(Qt.TabFocusReason)
    QTimer.singleShot(1500, done)


def done():
    print("ALIVE", sys.argv[1], flush=True)
    app.quit()


def no_engine():
    print("NOENGINE the page never loaded", flush=True)
    os._exit(3)                         # SystemExit would not leave a Qt slot


view.loadFinished.connect(lambda ok: QTimer.singleShot(600, take_the_focus))
QTimer.singleShot(30000, no_engine)
app.exec()
