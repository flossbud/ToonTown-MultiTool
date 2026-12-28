"""A site's setup step after Continue (README section 8): the head band,
the web box with the real site in it, and Skip for now / Next. The box's
address row starts with Back, as the web panels' windows have it
(utils/webpanels/window.py): a step back in the page, or to the site's start.

The page itself is the web panels' (utils/webpanels): the presenter lends
it to this step's PageHost while the step shows, as it does to a docked or
popped-out window, and takes it back after.
"""
from __future__ import annotations

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QPainter, QPainterPath, QPen, QRegion
from PySide6.QtWidgets import QWidget

from utils.extras import catalogue as C
from utils.rollcall.fonts import asset_path
from utils.rollcall.paint import TextBlock, elide
from utils.widgets.extras import paint as X
from utils.widgets.extras.parts import (
    FOOTER_H, FooterBar, GhostButton, GoldButton, stage_pixmap,
)

HEAD_PAD = (14, 22, 13)          # top, sides, bottom
EMBLEM = 48
BOX_MARGIN = 14
BOX_RADIUS = 12.0
ADDRESS_H = 36
BACK_SIZE = 28
BACK_LEFT = 4                     # the key's left edge in the address row
LOCK_LEFT = BACK_LEFT + BACK_SIZE + 6
INNER_RADIUS = BOX_RADIUS - 1     # inside the 1 px border

TRACKER_SIGN_IN = ("Sign in on the real site below and MultiTool remembers it. The "
                   "game may also ask you to allow TTR Tracker when a toon starts.")
BODIES = {
    C.TOONHQ: ("Sign in on the real site below. MultiTool remembers it, so the "
               "strip button opens straight to your groups."),
    C.TTRTRACKER: TRACKER_SIGN_IN,
}
ADDRESSES = {C.TOONHQ: "https://toonhq.org/groups/", C.TTRTRACKER: "https://ttrtracker.com"}
EMBLEMS = {C.TOONHQ: "toonhq.png", C.TTRTRACKER: "ttrtracker.png"}
BROWSER_LINK = "Open in my browser instead"


def _rounded(rect: QRectF, radius: float, *, top: bool) -> QPainterPath:
    """`rect` with only its top (or only its bottom) corners rounded."""
    path = QPainterPath()
    path.addRoundedRect(rect, radius, radius)
    square = QPainterPath()
    half = rect.height() / 2
    square.addRect(QRectF(rect.x(), rect.y() + (half if top else 0), rect.width(), half))
    return path.united(square)


class AddressRow(QWidget):
    """36 px, #1c1f26: Back (a 28 px key), a green padlock, the address in
    mono (read-only: the player sees it is the real site before typing a
    password), and the 'Open in my browser instead' link on the right."""

    browser_clicked = Signal()

    def __init__(self, address: str, site_name: str = "", parent: QWidget | None = None):
        super().__init__(parent)
        from utils.webpanels.window import BackButton
        self.setFixedHeight(ADDRESS_H)
        self.setMouseTracking(True)
        self._address = address
        self._hover = False
        self.setAccessibleName(address)
        self.back = BackButton(site_name, size=BACK_SIZE, colour="#cfd3da", parent=self)
        self.back.move(BACK_LEFT, (ADDRESS_H - BACK_SIZE) // 2)

    def address(self) -> str:
        return self._address

    def set_address(self, address: str) -> None:
        if address and address != self._address:
            self._address = address
            self.setAccessibleName(address)
            self.update()

    def link_rect(self) -> QRectF:
        from PySide6.QtGui import QFontMetricsF
        w = QFontMetricsF(X.ui(11.5, 600)).horizontalAdvance(BROWSER_LINK)
        return QRectF(self.width() - 12 - w, 0, w, ADDRESS_H)

    def mouseMoveEvent(self, event) -> None:
        hover = self.link_rect().contains(event.position())
        if hover != self._hover:
            self._hover = hover
            self.setCursor(Qt.PointingHandCursor if hover else Qt.ArrowCursor)
            self.update()

    def leaveEvent(self, event) -> None:
        self._hover = False
        self.update()
        super().leaveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.LeftButton and self.link_rect().contains(event.position()):
            self.browser_clicked.emit()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.fillPath(_rounded(QRectF(self.rect()), INNER_RADIUS, top=True),
                   X.rgba(28, 31, 38, 1))
        X.paint_glyph(p, "lock", QRectF(LOCK_LEFT, (ADDRESS_H - 13) / 2, 13, 13),
                      X.rgba(86, 214, 106, 1))
        link = self.link_rect()
        font = X.mono(12)
        p.setFont(font)
        p.setPen(X.rgba(207, 211, 218, 1))
        text_x = LOCK_LEFT + 13 + 8
        text_rect = QRectF(text_x, 0, max(10.0, link.x() - 12 - text_x), ADDRESS_H)
        p.drawText(text_rect, int(Qt.AlignVCenter | Qt.AlignLeft),
                   elide(self._address, font, text_rect.width()))
        lf = X.ui(11.5, 600)
        lf.setUnderline(self._hover)
        p.setFont(lf)
        p.setPen(X.rgba(255, 255, 255, 1) if self._hover else X.rgba(159, 201, 245, 1))
        p.drawText(link, int(Qt.AlignVCenter | Qt.AlignRight), BROWSER_LINK)
        p.end()


class SetupStep(QWidget):
    """One site's step. `host` is the PageHost the page is lent to."""

    skipped = Signal(str)
    done = Signal(str)
    browser_clicked = Signal(str)
    retry_requested = Signal(str)
    back_requested = Signal(str)    # Back: its key, the mouse's over the page, Alt+Left

    def __init__(self, site_id: str, index: int, count: int, next_name: str | None,
                 is_dark: bool, neon: bool = True, parent: QWidget | None = None):
        super().__init__(parent)
        from utils.webpanels.sites import site as site_record
        from utils.webpanels.window import PageHost
        self.site_id = site_id
        self.setObjectName(f"extras_setup_{site_id}")
        self._dark = bool(is_dark)
        self._index, self._count = index, count
        self._title = f"Set up {C.SITE_NAMES[site_id]}"
        record = site_record(site_id)
        self.address = AddressRow(ADDRESSES[site_id], record.name, self)
        self.address.browser_clicked.connect(lambda: self.browser_clicked.emit(self.site_id))
        self.back_button = self.address.back
        self.back_button.clicked.connect(lambda: self.back_requested.emit(self.site_id))
        self.host = PageHost(record, neon=neon, parent=self)
        self.host.retry_clicked.connect(lambda: self.retry_requested.emit(self.site_id))
        self.host.browser_clicked.connect(lambda: self.browser_clicked.emit(self.site_id))
        self.host.back_requested.connect(lambda: self.back_requested.emit(self.site_id))
        # Anywhere in the step, the page included (QtWebEngine leaves Alt+Left
        # and Cmd+[ to the shortcut); never the whole window, whose launcher
        # takes Alt+Left for moving a card.
        from PySide6.QtGui import QShortcut
        from utils.webpanels.window import BACK_KEYS
        self.back_keys = QShortcut(BACK_KEYS, self)
        self.back_keys.setContext(Qt.WidgetWithChildrenShortcut)
        self.back_keys.activated.connect(lambda: self.back_requested.emit(self.site_id))
        self.footer = FooterBar(is_dark, self)
        self.footer.set_runs([("Skip it and connect later in ", False),
                              (f"Settings › {C.INTEGRATIONS}", True), (".", False)])
        self.skip_button = GhostButton("Skip for now", is_dark)
        self.skip_button.setObjectName("extras_skip")
        self.next_button = GoldButton(f"Next: {next_name}" if next_name else "Finish")
        self.next_button.setObjectName("extras_next")
        self.footer.add_button(self.skip_button)
        self.footer.add_button(self.next_button)
        self.skip_button.clicked.connect(lambda: self.skipped.emit(self.site_id))
        self.next_button.clicked.connect(lambda: self.done.emit(self.site_id))

    # -- reading -------------------------------------------------------------

    def title(self) -> str:
        return self._title

    def step_text(self) -> str:
        return f"{self._index + 1} of {self._count}" if self._count > 1 else ""

    def set_dark(self, is_dark: bool) -> None:
        self._dark = bool(is_dark)
        self.footer.set_dark(is_dark)
        self.update()

    def set_address(self, address: str) -> None:
        self.address.set_address(address)

    def set_back(self, kind: str) -> None:
        """Where Back would take the page (WebPanels.can_go_back)."""
        self.back_button.set_kind(kind)

    # -- layout --------------------------------------------------------------

    def _head(self, width: float):
        top, side, bottom = HEAD_PAD
        pill_w = self._pill_size()[0]
        text_w = width - 2 * side - EMBLEM - 14 - (pill_w + 14 if pill_w else 0)
        title = TextBlock(self._title, X.display(26), X.rgba(255, 255, 255, 1),
                          text_w, 26 * 1.1)
        body = TextBlock(BODIES[self.site_id], X.ui(13), X.rgba(255, 255, 255, 0.9),
                         text_w, 13 * 1.5)
        height = top + max(EMBLEM, title.height + 4 + body.height) + bottom
        return title, body, height

    def _pill_size(self) -> tuple[float, float]:
        text = self.step_text()
        if not text:
            return 0.0, 0.0
        from PySide6.QtGui import QFontMetricsF
        fm = QFontMetricsF(X.mono(12, 700))
        return fm.horizontalAdvance(text) + 20, fm.height() + 8

    def head_height(self) -> int:
        return int(round(self._head(self.width())[2]))

    def box_rect(self) -> QRectF:
        head = self.head_height()
        return QRectF(BOX_MARGIN, head + BOX_MARGIN, self.width() - 2 * BOX_MARGIN,
                      max(0, self.height() - FOOTER_H - head - 2 * BOX_MARGIN))

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        box = self.box_rect()
        self.address.setGeometry(int(box.x() + 1), int(box.y() + 1),
                                 int(box.width() - 2), ADDRESS_H)
        self.host.setGeometry(int(box.x() + 1), int(box.y() + 1 + ADDRESS_H + 1),
                              int(box.width() - 2),
                              int(max(0, box.height() - ADDRESS_H - 3)))
        self.footer.setGeometry(0, self.height() - FOOTER_H, self.width(), FOOTER_H)
        # The page is square; the box's bottom corners clip it (the address
        # row paints its own rounded top).
        host = QRectF(self.host.rect())
        if host.width() > 0 and host.height() > 0:
            self.host.setMask(QRegion(_rounded(host, INNER_RADIUS, top=False)
                                      .toFillPolygon().toPolygon()))

    # -- painting ------------------------------------------------------------

    def paintEvent(self, _event) -> None:
        th = X.theme(self._dark)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        p.fillRect(self.rect(), th["bg"])
        w = self.width()
        title, body, head_h = self._head(w)
        p.drawPixmap(0, 0, stage_pixmap(w, int(round(head_h)), self.devicePixelRatioF(),
                                        ("h", 0.94, 0.55)))
        top, side, _bottom = HEAD_PAD
        content_h = max(EMBLEM, title.height + 4 + body.height)
        mid = top + content_h / 2
        emblem = X.asset_image(asset_path(EMBLEMS[self.site_id]))
        if not emblem.isNull():
            clip = QPainterPath()
            er = QRectF(side, mid - EMBLEM / 2, EMBLEM, EMBLEM)
            clip.addEllipse(er)
            p.save()
            p.setClipPath(clip)
            p.drawImage(er, emblem)
            p.restore()
        tx = side + EMBLEM + 14
        ty = mid - (title.height + 4 + body.height) / 2
        title.draw(p, tx, ty)
        body.draw(p, tx, ty + title.height + 4)
        pill_w, pill_h = self._pill_size()
        if pill_w:
            pr = QRectF(w - side - pill_w, mid - pill_h / 2, pill_w, pill_h)
            p.setPen(Qt.NoPen)
            p.setBrush(X.rgba(0, 0, 0, 0.4))
            p.drawRoundedRect(pr, pill_h / 2, pill_h / 2)
            p.setFont(X.mono(12, 700))
            p.setPen(X.rgba(255, 255, 255, 1))
            p.drawText(pr, int(Qt.AlignCenter), self.step_text())
        # The web box: radius 12, 1 px border-light around the address row
        # and the page.
        box = self.box_rect()
        p.setPen(QPen(th["border_light"], 1.0))
        p.setBrush(X.PICTURE_BG)
        p.drawRoundedRect(box.adjusted(0.5, 0.5, -0.5, -0.5), BOX_RADIUS, BOX_RADIUS)
        p.setPen(QPen(th["border"], 1.0))
        y = box.y() + 1 + ADDRESS_H + 0.5
        p.drawLine(int(box.x() + 1), int(y), int(box.right() - 1), int(y))
        p.end()
