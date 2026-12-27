"""The fake engine's page: a striped placeholder where a website would be.

It stands in for the engine's web view in every window, so the windows can
be seen and tried with no web engine. It has what the live checks need: a
text field to type in (keyboard focus), a line that says where the keyboard
is, and two links that move the address line (the urlChanged signal the
windows follow, as they follow a QWebEngineView's). Its moves keep a
history as a browser's do, so Back can be tried: a link adds a page,
navigate(url, replace=True) stands for a page that replaces the history (a
sign-in that does window.location.replace), back() steps back.
"""
from __future__ import annotations

from PySide6.QtCore import QEvent, QPointF, QRectF, Qt, QUrl, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (QApplication, QHBoxLayout, QLineEdit,
                               QPushButton, QVBoxLayout, QWidget)

from utils.widget_text import plain_label
from utils.strips import paint, tokens

STRIPE_A, STRIPE_B = "#eceef2", "#e3e6ec"
INK = "#5b6474"

# Two pages per site, to move the address line.
_LINKS = {
    "toonhq": (("Groups", "/groups/"), ("Invasions", "/invasions/")),
    "ttrtracker": (("Home", "/"), ("Tracker", "/tracker/")),
    "bigbraintown": (("Calculator", "/"), ("Help", "/help/")),
}


class FakePage(QWidget):
    urlChanged = Signal(QUrl)

    def __init__(self, site, parent: QWidget | None = None, instance: str = "") -> None:
        super().__init__(parent)
        self.site = site
        self.instance = instance
        self._start = QUrl(site.start_url)
        self._url = QUrl(self._start)
        self._history: list[QUrl] = [QUrl(self._start)]
        self._at = 0
        self.setObjectName(f"fake_page_{site.id}")
        self.setFocusPolicy(Qt.ClickFocus)
        self.setAttribute(Qt.WA_OpaquePaintEvent, True)
        mono = paint.strip_font(11, 400, tokens.MONO_FAMILIES)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 24, 24, 24)
        lay.setSpacing(8)
        lay.addStretch(1)
        self.where = plain_label(parent=self)
        self.where.setFont(paint.strip_font(11, 700, tokens.MONO_FAMILIES))
        self.where.setAlignment(Qt.AlignCenter)
        self.where.setStyleSheet(f"color: {INK}; background: transparent;")
        lay.addWidget(self.where)
        which = f" · {instance}" if instance else ""
        note = plain_label(f"live website · placeholder (fake engine){which}", self)
        note.setFont(mono)
        note.setAlignment(Qt.AlignCenter)
        note.setStyleSheet(f"color: {INK}; background: transparent;")
        lay.addWidget(note)
        links = QHBoxLayout()
        links.setSpacing(12)
        links.addStretch(1)
        self.links = []
        for label, path in _LINKS.get(site.id, ()):
            link = QPushButton(label, self)
            link.setFont(mono)
            link.setCursor(Qt.PointingHandCursor)
            link.setFocusPolicy(Qt.NoFocus)
            link.setFlat(True)
            link.setStyleSheet(f"QPushButton {{ color: #0a58ca; background: transparent;"
                               " border: none; text-decoration: underline; }")
            link.clicked.connect(lambda _c=False, p=path: self.set_path(p))
            links.addWidget(link)
            self.links.append(link)
        links.addStretch(1)
        lay.addLayout(links)
        self.field = QLineEdit(self)
        self.field.setPlaceholderText("Type here to try the keyboard")
        self.field.setFont(mono)
        self.field.setMaximumWidth(260)
        self.field.setStyleSheet("QLineEdit { color: #1b1f27; background: #ffffff;"
                                 " border: 1px solid #9aa3b2; border-radius: 4px; padding: 4px 6px; }"
                                 "QLineEdit:focus { border: 2px solid #0077ff; }")
        self.field.installEventFilter(self)
        lay.addWidget(self.field, 0, Qt.AlignHCenter)
        self.focus_line = plain_label(parent=self)
        self.focus_line.setFont(mono)
        self.focus_line.setAlignment(Qt.AlignCenter)
        self.focus_line.setStyleSheet(f"color: {INK}; background: transparent;")
        lay.addWidget(self.focus_line)
        lay.addStretch(1)
        self._refresh()

    # -- the address ---------------------------------------------------------

    def url(self) -> QUrl:
        return QUrl(self._url)

    def set_path(self, path: str) -> None:
        """A link on the site: another page of it."""
        url = QUrl(self._start)
        url.setPath(path)
        if url != self._url:
            self.navigate(url.toString())

    def navigate(self, address: str, replace: bool = False) -> None:
        """Go to `address`, as a link does (a new history entry), or as a
        page replacing itself (the history keeps its length)."""
        url = QUrl(address)
        if replace:
            self._history[self._at] = url
        else:
            del self._history[self._at + 1:]
            self._history.append(url)
            self._at = len(self._history) - 1
        self._go(url)

    def can_go_back(self) -> bool:
        return self._at > 0

    def back(self) -> None:
        if self._at > 0:
            self._at -= 1
            self._go(self._history[self._at])

    def load_start(self) -> None:
        """The engine loads the site's start page in this page."""
        self.navigate(self._start.toString())

    def history_urls(self) -> list[str]:
        return [u.toString() for u in self._history]

    def _go(self, url: QUrl) -> None:
        self._url = QUrl(url)
        self._refresh()
        self.urlChanged.emit(QUrl(url))

    # -- where the keyboard is ------------------------------------------------

    def has_keyboard(self) -> bool:
        window = self.window()
        return bool(self.field.hasFocus() and window is not None and window.isActiveWindow())

    def eventFilter(self, obj, event) -> bool:
        if obj is self.field and event.type() in (QEvent.FocusIn, QEvent.FocusOut):
            self._refresh()
        return False

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.ActivationChange:
            self._refresh()

    def _refresh(self) -> None:
        url = self._url
        self.where.setText(url.host() + (url.path().rstrip("/") or ""))
        self.focus_line.setText("Keyboard: in this page" if self.has_keyboard()
                                else "Keyboard: elsewhere (click the field)")

    # -- painting --------------------------------------------------------------

    def paintEvent(self, _event) -> None:
        """repeating-linear-gradient(135deg, A 0 14px, B 14px 28px)."""
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(STRIPE_A))
        p.setRenderHint(QPainter.Antialiasing, True)
        # 14 px bands across the stripes, which run bottom-left to top-right.
        pen = QPen(QColor(STRIPE_B), 14.0)
        pen.setCapStyle(Qt.FlatCap)
        p.setPen(pen)
        w, h = float(self.width()), float(self.height())
        step = 28.0 * 1.41421356
        x = -h
        while x < w + h:
            p.drawLine(QPointF(x, h), QPointF(x + h, 0.0))
            x += step
        p.end()


def _main() -> None:      # pragma: no cover - a look at it by hand
    import sys
    from utils.webpanels.sites import site
    app = QApplication.instance() or QApplication(sys.argv[:1])
    page = FakePage(site("toonhq"))
    page.resize(368, 500)
    page.show()
    app.exec()


if __name__ == "__main__":      # pragma: no cover
    _main()
