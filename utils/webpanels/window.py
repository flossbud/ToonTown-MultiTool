"""The web windows' widgets (web panels handoff, sections 2, 3 and 5).

DockedCard is what the docked window shows: the strip card recipe in brand
blue (as the home panel), with a caret at the emblem, a header (emblem,
name, address, Back / Expand / Pop out / Open in browser / Close) and the
page area. Its size is the presenter's (it follows the game window).
Expanded, it is the game window's whole client area: no caret, no halo,
square corners, and Expand turns into Shrink. PoppedWindow is the
popped-out window on the app's frameless shell. Both hold a PageHost: the
site's page (the engine's widget) or one of MultiTool's cards in its place
(Connect, Loading, Can't load, Allow in game).

Back is on every surface that shows a site's page (these two and the extras
setup step): BackButton in the header, the mouse's Back button over the page
area (PageHost.back_requested) and BACK_KEYS. What it does is the
controller's (WebPanels.can_go_back / go_back).

Nothing here decides anything: utils/webpanels/presenter.py places these,
feeds them state and forwards their buttons to the controller.
"""
from __future__ import annotations

import sys
from html import escape

from PySide6.QtCore import (QAbstractAnimation, QEvent, QKeyCombination, QRect, QRectF,
                            QSize, Qt, QTimer, QUrl, QVariantAnimation, Signal)
from PySide6.QtGui import (QBrush, QColor, QFontMetrics, QIcon, QKeySequence, QPainter,
                           QPainterPath, QPen, QPixmap, QRegion, QShortcut)
from PySide6.QtWidgets import (QAbstractButton, QHBoxLayout, QLabel, QPushButton,
                               QSizePolicy, QStackedLayout, QVBoxLayout, QWidget)

from utils.widget_text import plain_label, set_tooltip
from utils import motion
from utils.asset_paths import asset_path
from utils.strips import paint, tokens
from utils.strips.tokens import dk, lt, tr
from utils.webpanels import glyphs as G
from utils.webpanels import state as S
from utils.widgets.native_window_filter import filter_native_window
from utils.widgets.window_chrome import WindowChromeController

BLUE = tokens.BRAND_BLUE
ADDRESS = lt(BLUE, 45)          # #8cc2ff: address, icon glyphs, grip
TEXT_BUTTON = lt(BLUE, 55)      # #73b4ff
RING = lt(BLUE, 62)             # #61abff
BODY = "#c4c9d4"
FOOTNOTE = "#8b93a3"
FONTS = "Inter, 'Segoe UI', 'Noto Sans', 'DejaVu Sans', sans-serif"
MONO = "'JetBrains Mono', Consolas, Menlo, 'DejaVu Sans Mono', monospace"

# The docked card, logical px.
MARGIN = 18.0                   # room for the halo around the card
CARET = 10.0
CARET_RISE = 8.0                # room for the caret above (or below) the card
BORDER = 2.0
HEADER_H = 34.0
PAGE_PAD = 4.0                  # page area margin: 0 4px 4px
BELOW_EMBLEM = 11.0             # the card's top edge under the emblem's bottom

# The popped-out window.
POP_TITLE_H = 38
POP_RADIUS = 12
POP_FILL = "#1a1a1a"
POP_INSET = 4                   # the page stays inside the rounded corners

_WHAT = {"toonhq": "groups open", "ttrtracker": "your tracker opens"}


def address_line(url) -> str:
    """Host and path of a page, without the scheme or a trailing slash:
    `toonhq.org/groups`."""
    u = url if isinstance(url, QUrl) else QUrl(str(url or ""))
    if not u.isValid() or not u.host():
        return str(url or "").split("?", 1)[0].split("#", 1)[0]
    # Never put a sign-in query or fragment in a label or its tooltip.
    path = u.path().rstrip("/")
    if len(path) > 160:
        path = path[:159] + "…"
    return u.host() + path


def _style(px: float, weight: int, colour: str, family: str = FONTS) -> str:
    # A widget's own style sheet wins over the app's, which may size QLabel.
    return (f"QLabel {{ font-family: {family}; font-size: {int(round(px))}px;"
            f" font-weight: {weight}; color: {colour}; background: transparent;"
            " border: none; padding: 0; }")


def _label(text: str, px: float, weight: int, colour: str, parent=None,
           family: str = FONTS) -> QLabel:
    label = plain_label(text, parent)
    label.setStyleSheet(_style(px, weight, colour, family))
    label.setFont(paint.strip_font(px, weight, tokens.MONO_FAMILIES if family == MONO
                                   else tokens.FONT_FAMILIES))
    return label


# -- small parts ---------------------------------------------------------------

class RoundEmblem(QWidget):
    """A site's emblem clipped to a circle."""

    def __init__(self, site, size: int, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._source = QPixmap(asset_path(site.emblem))
        self._size = int(size)
        self._cache: dict[int, QPixmap] = {}
        self.setFixedSize(self._size, self._size)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        rect = QRectF(0, 0, self._size, self._size)
        clip = QPainterPath()
        clip.addEllipse(rect)
        p.setClipPath(clip)
        px = max(1, int(round(self._size * (self.devicePixelRatioF() or 1.0))))
        pm = self._cache.get(px)
        if pm is None and not self._source.isNull():
            pm = self._source.scaled(px, px, Qt.KeepAspectRatioByExpanding,
                                     Qt.SmoothTransformation)
            self._cache[px] = pm
        if pm is not None:
            p.drawPixmap(rect, pm, QRectF(pm.rect()))
        else:
            p.fillPath(clip, QColor("#2e2e2e"))
        p.end()


class ElidedLabel(QLabel):
    """One line that ends in an ellipsis when it does not fit."""

    def __init__(self, px: float, colour: str, parent=None, family: str = MONO) -> None:
        super().__init__(parent)
        self.setTextFormat(Qt.PlainText)
        self._full = ""
        self.setStyleSheet(_style(px, 400, colour, family))
        self.setFont(paint.strip_font(px, 400, tokens.MONO_FAMILIES))
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.setMinimumWidth(0)

    def full_text(self) -> str:
        return self._full

    def set_full_text(self, text: str) -> None:
        self._full = str(text or "")
        set_tooltip(self, self._full)
        self._elide()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._elide()

    def _elide(self) -> None:
        width = max(0, self.width())
        shown = QFontMetrics(self.font()).elidedText(self._full, Qt.ElideRight, width)
        if shown != self.text():
            self.setText(shown)


class IconButton(QAbstractButton):
    """24 x 24, radius 6, a 13 px stroke glyph; hover fills white at 12 %
    and turns the glyph white."""

    def __init__(self, paths: str, tip: str, colour: str = ADDRESS, parent=None) -> None:
        super().__init__(parent)
        self._paths = paths
        self._colour = colour
        self._hover = False
        self.setFixedSize(24, 24)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)
        self.set_tip(tip)

    def glyph(self) -> str:
        return self._paths

    def set_glyph(self, paths: str) -> None:
        if paths != self._paths:
            self._paths = paths
            self.update()

    def set_tip(self, tip: str) -> None:
        set_tooltip(self, tip)
        self.setAccessibleName(tip)

    def enterEvent(self, event) -> None:
        self._hover = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hover = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        if self._hover or self.isDown():
            p.setPen(Qt.NoPen)
            p.setBrush(tokens.rgba(255, 255, 255, 0.12))
            p.drawRoundedRect(QRectF(self.rect()), 6.0, 6.0)
        colour = "#ffffff" if (self._hover or self.isDown()) else self._colour
        G.paint(p, QRectF(5.5, 5.5, 13.0, 13.0), self._paths, colour)
        p.end()


def back_key_for(platform: str):
    """Back's key and modifiers: Alt+Left, Cmd+[ on macOS (where Qt's
    Control is the Command key)."""
    if platform == "darwin":
        return Qt.Key_BracketLeft, Qt.ControlModifier
    return Qt.Key_Left, Qt.AltModifier


_BACK_KEY, _BACK_MODS = back_key_for(sys.platform)
BACK_KEYS = QKeySequence(QKeyCombination(_BACK_MODS, _BACK_KEY))


def is_back_key(event) -> bool:
    """A press of Back's key (not a held key repeating)."""
    if event.type() != QEvent.KeyPress or event.isAutoRepeat():
        return False
    mods = event.modifiers() & ~Qt.KeypadModifier
    return event.key() == _BACK_KEY and mods == _BACK_MODS


def is_back_button(event) -> bool:
    """A press, release or double-click of the mouse's Back button."""
    return (event.type() in (QEvent.MouseButtonPress, QEvent.MouseButtonRelease,
                             QEvent.MouseButtonDblClick)
            and event.button() == Qt.BackButton)


def back_tip(kind: str, site_name: str) -> str:
    """What Back says: "Back" for a step back in the page's history, "Back
    to ToonHQ" when it loads the site's start page."""
    return f"Back to {site_name}" if kind == "start" else "Back"


class BackButton(IconButton):
    """Back, a left arrow: 24 px among a window header's icon buttons, 28 px
    in the extras setup step's address row. `kind` is the controller's
    can_go_back: "" disables it (dimmed, no hover, out of the Tab chain).
    With `tab_stop`, Tab reaches it while enabled (a click still leaves the
    keyboard where it was) and Space or Enter presses it. The windows' headers
    pass tab_stop=False, as their other buttons are: a window that comes up
    hands its keyboard to its first Tab stop, which would then be Back and
    not the page (Space would go back instead of scrolling); BACK_KEYS is
    the keyboard's way there."""

    def __init__(self, site_name: str, size: int = 24, colour: str = ADDRESS,
                 tab_stop: bool = True, parent=None) -> None:
        super().__init__(G.BACK, "Back", colour, parent)
        self._site_name = site_name
        self._tab_stop = bool(tab_stop)
        self._kind = ""
        self.setFixedSize(size, size)
        self._apply()

    def kind(self) -> str:
        return self._kind

    def set_kind(self, kind: str) -> None:
        kind = kind or ""
        if kind != self._kind:
            self._kind = kind
            self._apply()

    def _apply(self) -> None:
        on = bool(self._kind)
        self.setEnabled(on)
        self.setFocusPolicy(Qt.TabFocus if on and self._tab_stop else Qt.NoFocus)
        self.setCursor(Qt.PointingHandCursor if on else Qt.ArrowCursor)
        tip = back_tip(self._kind, self._site_name)
        set_tooltip(self, tip)
        self.setAccessibleName(tip)
        self.update()

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key_Return, Qt.Key_Enter) and self.isEnabled():
            self.click()
            return
        super().keyPressEvent(event)

    def focusInEvent(self, event) -> None:
        super().focusInEvent(event)
        self.update()

    def focusOutEvent(self, event) -> None:
        super().focusOutEvent(event)
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        on = self.isEnabled()
        lit = on and (self._hover or self.isDown())
        size = float(self.width())
        if not on:
            p.setOpacity(0.45)
        if lit:
            p.setPen(Qt.NoPen)
            p.setBrush(tokens.rgba(255, 255, 255, 0.12))
            p.drawRoundedRect(QRectF(self.rect()), 6.0, 6.0)
        if on and self.hasFocus():
            p.setPen(QPen(QColor(RING), 1.5))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(QRectF(self.rect()).adjusted(0.75, 0.75, -0.75, -0.75), 6.0, 6.0)
        glyph = round(size * 13.0 / 24.0)
        inset = (size - glyph) / 2.0
        G.paint(p, QRectF(inset, inset, glyph, glyph), self._paths,
                "#ffffff" if lit else self._colour)
        p.end()


class PrimaryButton(QAbstractButton):
    """Height 34, padding 0 16, 13 / 700 white on brand blue. Neon: radius 8,
    2 px #61abff border (its glow is painted by the card behind it). Flat:
    radius 4, no border."""

    def __init__(self, text: str, neon: bool = True, parent=None) -> None:
        super().__init__(parent)
        self.setText(text)
        self._neon = bool(neon)
        self._font = paint.strip_font(13, 700)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)

    def set_neon(self, neon: bool) -> None:
        self._neon = bool(neon)
        self.update()

    def sizeHint(self) -> QSize:
        w = QFontMetrics(self._font).horizontalAdvance(self.text())
        return QSize(int(w) + 32, 34)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        rect = QRectF(self.rect())
        radius = 8.0 if self._neon else 4.0
        fill = QColor(lt(BLUE, 88) if self.underMouse() else BLUE)
        path = paint.rounded(rect, radius)
        p.fillPath(path, fill)
        if self._neon:
            paint._border(p, paint.rounded, rect, radius, 2.0, QColor(RING))
        p.setPen(QColor("#ffffff"))
        p.setFont(self._font)
        p.drawText(rect, Qt.AlignCenter, self.text())
        p.end()


class TextButton(QAbstractButton):
    """12 / 600 #73b4ff, padding 4 8."""

    def __init__(self, text: str, parent=None) -> None:
        super().__init__(parent)
        self.setText(text)
        self._font = paint.strip_font(12, 600)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)

    def sizeHint(self) -> QSize:
        fm = QFontMetrics(self._font)
        return QSize(int(fm.horizontalAdvance(self.text())) + 16, fm.height() + 8)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setFont(self._font)
        p.setPen(QColor("#ffffff" if self.underMouse() else TEXT_BUTTON))
        p.drawText(QRectF(self.rect()), Qt.AlignCenter, self.text())
        p.end()


class LoadingBar(QWidget):
    """Indeterminate: 120 x 3, radius 3, track white at 14 %, a #61abff run
    sliding across; still under reduced motion."""

    RUN = 0.45

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setFixedSize(120, 3)
        self._t = 0.0
        self._anim = QVariantAnimation(self)
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(1.0)
        self._anim.setDuration(1100)
        self._anim.setLoopCount(-1)
        self._anim.valueChanged.connect(self._tick)

    def _tick(self, value) -> None:
        self._t = float(value or 0.0)
        self.update()

    def is_running(self) -> bool:
        return self._anim.state() == QAbstractAnimation.Running

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if not motion.is_reduced():
            self._anim.start()

    def hideEvent(self, event) -> None:
        super().hideEvent(event)
        self._anim.stop()
        self._t = 0.0

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        rect = QRectF(self.rect())
        track = paint.rounded(rect, 1.5)
        p.fillPath(track, tokens.rgba(255, 255, 255, 0.14))
        w = rect.width() * self.RUN
        x = (rect.width() + w) * self._t - w if self.is_running() else 0.0
        p.setClipPath(track)
        p.fillPath(paint.rounded(QRectF(x, 0.0, w, rect.height()), 1.5), QColor(RING))
        p.end()


# -- the page area --------------------------------------------------------------

class CardView(QWidget):
    """One of MultiTool's cards in the page area: white text centred on
    black at 40 %, gap 10, side padding 34."""

    def __init__(self, site, view: str, neon: bool = True, parent=None) -> None:
        super().__init__(parent)
        self.site = site
        self.view = view
        self._neon = bool(neon)
        self.primary: PrimaryButton | None = None
        self.secondary: TextButton | None = None
        self.title: QLabel | None = None
        self.body: QLabel | None = None
        self.footnote: QLabel | None = None
        self.bar: LoadingBar | None = None
        lay = QVBoxLayout(self)
        lay.setContentsMargins(34, 16, 34, 16)
        lay.setSpacing(10)
        lay.addStretch(1)
        name, host = site.name, site.host
        emblem = RoundEmblem(site, 64 if view == S.V_CONNECT else 48, self)
        lay.addWidget(emblem, 0, Qt.AlignHCenter)
        if view == S.V_CONNECT:
            self._title(lay, f"Connect {name}")
            self._body(lay, f"Sign in once on {host}. After that, "
                            f"{_WHAT.get(site.id, 'it opens')} here from any toon's strip.")
            self._primary(lay, f"Sign in on {host}")
            self._secondary(lay, "Not now")
            self._footnote(lay, "You sign in on the site itself, inside this window.")
        elif view == S.V_LOADING:
            self.bar = LoadingBar(self)
            lay.addWidget(self.bar, 0, Qt.AlignHCenter)
            self._body(lay, f"Loading {host}")
        elif view == S.V_ERROR:
            self._title(lay, f"Can't reach {host}")
            self._body(lay, "Check your connection, or open the site in your browser.")
            self._primary(lay, "Try again")
            self._secondary(lay, "Open in browser")
        elif view == S.V_ALLOW:
            # The reduced form (handoff question 2): MultiTool cannot see
            # which toons allowed the site, so there are no per-toon rows.
            self._title(lay, f"Allow {name} in game")
            self._body(lay, "Toontown Rewritten asks before it shares toon info. "
                            "Click Allow on the prompt in each game window.")
            self._footnote(lay, "MultiTool asks the same way, so expect two prompts per toon.")
        lay.addStretch(1)

    def _title(self, lay, text: str) -> None:
        lay.addSpacing(6)
        self.title = _label(text, 17, 700, "#ffffff", self)
        self.title.setAlignment(Qt.AlignHCenter)
        lay.addWidget(self.title, 0, Qt.AlignHCenter)

    def _para(self, text: str, px: float, colour: str) -> QLabel:
        label = _label(f'<p style="line-height:150%; margin:0">{escape(text)}</p>', px, 400, colour, self)
        label.setTextFormat(Qt.RichText)
        label.setWordWrap(True)
        label.setAlignment(Qt.AlignHCenter)
        return label

    def _body(self, lay, text: str) -> None:
        self.body = self._para(text, 12.5, BODY)
        lay.addWidget(self.body)

    def _footnote(self, lay, text: str) -> None:
        self.footnote = self._para(text, 11, FOOTNOTE)
        lay.addWidget(self.footnote)

    def _primary(self, lay, text: str) -> None:
        lay.addSpacing(6)
        self.primary = PrimaryButton(text, self._neon, self)
        lay.addWidget(self.primary, 0, Qt.AlignHCenter)

    def _secondary(self, lay, text: str) -> None:
        self.secondary = TextButton(text, self)
        lay.addWidget(self.secondary, 0, Qt.AlignHCenter)

    def set_neon(self, neon: bool) -> None:
        self._neon = bool(neon)
        if self.primary is not None:
            self.primary.set_neon(neon)
        self.update()

    def plain_texts(self) -> list[str]:
        """The card's words, top to bottom (tests, accessibility checks)."""
        from PySide6.QtGui import QTextDocument
        out = []
        for w in (self.title, self.body, self.primary, self.secondary, self.footnote):
            if w is None:
                continue
            text = w.text()
            if isinstance(w, QLabel) and w.textFormat() == Qt.RichText:
                doc = QTextDocument()
                doc.setHtml(text)
                text = doc.toPlainText()
            out.append(text)
        return out

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.fillPath(paint.rounded(QRectF(self.rect()), 6.0), tokens.rgba(0, 0, 0, 0.4))
        if self._neon and self.primary is not None and self.primary.isVisible():
            # The primary button's glow: 0 0 8px rgba(0, 119, 255, .45).
            g = QRectF(self.primary.geometry())
            paint.paint_glow(p, g, 8.0, tr(BLUE, 45), 8.0)
        p.end()


class PageHost(QWidget):
    """The page area: the site's page edge to edge, or a card in its place.
    It never owns the page widget: the presenter hands it in and takes it
    back (release_page)."""

    connect_clicked = Signal()
    not_now_clicked = Signal()
    retry_clicked = Signal()
    browser_clicked = Signal()
    live_page_visible = Signal()
    back_requested = Signal()       # the mouse's Back button over the page area

    def __init__(self, site, neon: bool = True, parent=None) -> None:
        super().__init__(parent)
        self.site = site
        self._neon = bool(neon)
        self._watched = None            # the top-level whose native window we watch
        self._notice = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self._stack = QStackedLayout()
        layout.addLayout(self._stack, 1)
        self._stack.setContentsMargins(0, 0, 0, 0)
        self._cards: dict[str, CardView] = {}
        self._page: QWidget | None = None
        self._blank = QWidget(self)          # Live with no page widget
        self._blank.setAttribute(Qt.WA_StyledBackground, True)
        self._blank.setStyleSheet("background: #0c0f14;")
        self._stack.addWidget(self._blank)
        self._view = ""

    def view(self) -> str:
        return self._view

    def card(self, view: str) -> CardView | None:
        return self._cards.get(view)

    def page(self) -> QWidget | None:
        """The page it shows, None if none (or the engine deleted it)."""
        if self._page is not None and not _alive(self._page):
            self._page = None
        return self._page

    def current(self) -> QWidget:
        return self._stack.currentWidget()

    def set_neon(self, neon: bool) -> None:
        self._neon = bool(neon)
        for card in self._cards.values():
            card.set_neon(neon)

    def set_view(self, view: str) -> None:
        if view not in S.VIEWS:
            view = S.V_LIVE
        self._view = view
        if view != S.V_LIVE and view not in self._cards:
            card = CardView(self.site, view, self._neon, self)
            if card.primary is not None:
                card.primary.clicked.connect(
                    self.connect_clicked if view == S.V_CONNECT else self.retry_clicked)
            if card.secondary is not None:
                card.secondary.clicked.connect(
                    self.not_now_clicked if view == S.V_CONNECT else self.browser_clicked)
            self._cards[view] = card
            self._stack.addWidget(card)
        self._show_current()

    def set_page(self, widget: QWidget | None) -> QWidget | None:
        """Show this page widget (None: none). Returns the page it held
        before, still alive, for the caller to park; None otherwise."""
        old = self.page()
        if widget is old:
            self._show_current()
            return None
        released = self.release_page()
        if widget is not None and _alive(widget):
            self._page = widget
            self._stack.addWidget(widget)
        self._show_current()
        return released

    def release_page(self) -> QWidget | None:
        """Take the page widget out (the caller parks it); None if it held
        none or the engine has deleted it."""
        page, self._page = self.page(), None
        if page is not None:
            self._stack.removeWidget(page)
        self._show_current()
        return page

    # -- the mouse's Back button ---------------------------------------------
    # QtWebEngine takes every press inside its view and does nothing with
    # this button, so no widget of ours sees it there. Its window's native
    # window does, first (utils/widgets/native_window_filter.py): never an
    # application filter, nothing on the view's own widgets.

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._page_visibility()
        top = self.window()
        if top is not self._watched and top is not self:
            self._watched = top
            filter_native_window(top, self, owner=self)

    def eventFilter(self, obj, event) -> bool:
        if not is_back_button(event) or not self.isVisible():
            return False
        try:
            if obj is not self.window().windowHandle():
                return False
            inside = self.rect().contains(self.mapFromGlobal(event.globalPosition().toPoint()))
        except RuntimeError:
            return False
        if not inside:
            return False
        if event.type() == QEvent.MouseButtonPress:
            self.back_requested.emit()
        return True

    def _show_current(self) -> None:
        if self._view == S.V_LIVE or not self._view:
            target = self.page() or self._blank
        else:
            target = self._cards.get(self._view, self._blank)
        if self._stack.currentWidget() is not target:
            self._stack.setCurrentWidget(target)
        self._page_visibility()

    def _page_visibility(self):
        # The notice stays through the page's own Loading and Can't load
        # cards (every link shows one) and goes with OK or with the page.
        page = self.page()
        if page is None:
            if self._notice is not None:
                self._notice.hide()
        elif self.current() is page and self.isVisible():
            self.live_page_visible.emit()

    def show_legacy_notice(self):
        message = (
            "This Mac uses an older built-in browser that no longer gets security fixes. "
            "The current one needs macOS 14.4 or later. ToonHQ, TTR Tracker and Big Brain Town "
            "still work here. Sign in to any other site in your normal browser."
        )
        bar = QWidget(self)
        bar.setObjectName("legacyBrowserNotice")
        bar.setStyleSheet("#legacyBrowserNotice { background: #1c2c46; }")
        row = QHBoxLayout(bar)
        label = _label(message, 14, 500, "#ffffff", bar)
        label.setObjectName("legacyBrowserText")
        label.setWordWrap(True)
        row.addWidget(label, 1)
        ok = QPushButton("OK", bar)
        ok.setObjectName("legacyBrowserOK")
        ok.setAccessibleDescription(message)
        ok.setFocusPolicy(Qt.StrongFocus)
        ok.clicked.connect(bar.hide)
        row.addWidget(ok)
        self._notice = bar
        self.layout().insertWidget(0, bar)
        bar.show()


def _alive(obj) -> bool:
    try:
        import shiboken6
        return obj is not None and shiboken6.isValid(obj)
    except Exception:  # noqa: BLE001
        return obj is not None


# -- the docked window's card -----------------------------------------------------

class DockedCard(QWidget):
    """The docked window's content, in widget px (logical)."""

    pop_out_clicked = Signal()
    browser_clicked = Signal()
    close_clicked = Signal()
    expand_clicked = Signal()           # Expand, or Shrink while expanded
    back_clicked = Signal()             # its Back button, or the mouse's over the page

    # Read by the presenter: the window's top edge sits this far under the
    # emblem, so the card's sits BELOW_EMBLEM under it.
    ANCHOR_GAP = BELOW_EMBLEM - CARET_RISE
    # The card's header, border and page margin: what it has besides the page.
    CHROME_H = 2 * BORDER + HEADER_H + PAGE_PAD

    EXPAND_TIP = "Expand over the whole game window"
    SHRINK_TIP = "Shrink back under the strip (Esc)"

    def __init__(self, site, style_name: str = tokens.NEON, card_size=None,
                 parent=None) -> None:
        super().__init__(parent)
        self.site = site
        self._style = tokens.style_for(style_name)
        self._w, self._h = 0, 0                 # the card's width, the page's height
        self._side = paint.CARD_BELOW
        self._expanded = False
        self._caret_at: float | None = None     # px along the caret's edge
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self.setFocusPolicy(Qt.NoFocus)
        self.emblem = RoundEmblem(site, 20, self)
        self.name = _label(site.name, 12.5, 700, "#ffffff", self)
        self.address = ElidedLabel(10, ADDRESS, self)
        self.address.set_full_text(address_line(site.start_url))
        self.back_button = BackButton(site.name, tab_stop=False, parent=self)
        self.expand_button = IconButton(G.EXPAND, self.EXPAND_TIP, parent=self)
        self.pop_button = IconButton(G.POP, "Pop out to its own window", parent=self)
        self.browser_button = IconButton(G.GLOBE, "Open in browser", parent=self)
        self.close_button = IconButton(G.X, "Close (Esc)", parent=self)
        self.back_button.clicked.connect(self.back_clicked)
        self.expand_button.clicked.connect(self.expand_clicked)
        self.pop_button.clicked.connect(self.pop_out_clicked)
        self.browser_button.clicked.connect(self.browser_clicked)
        self.close_button.clicked.connect(self.close_clicked)
        self.host = PageHost(site, self._style.is_neon, self)
        self.host.back_requested.connect(self.back_clicked)
        w, h = card_size if card_size is not None else S.docked_card_size(1280, 720)
        self.set_card_size(w, h)

    # -- state ---------------------------------------------------------------

    def style_name(self) -> str:
        return self._style.name

    def set_style(self, name: str) -> None:
        style = tokens.style_for(name)
        if style.name != self._style.name:
            self._style = style
            self.host.set_neon(style.is_neon)
            self.update()

    def page_size(self) -> tuple[int, int]:
        """The card's width and the page's height."""
        return self._w, self._h

    def card_size(self) -> tuple[int, int]:
        return self._w, int(round(self._h + self.CHROME_H))

    def set_card_size(self, width: int, height: int) -> None:
        """The whole card, header and border in (logical px)."""
        w = max(int(self.CHROME_H) * 2, int(width))
        h = max(0, int(round(int(height) - self.CHROME_H)))
        if (w, h) != (self._w, self._h):
            self._w, self._h = w, h
            self._relayout()

    def is_expanded(self) -> bool:
        return self._expanded

    def set_expanded(self, expanded: bool) -> None:
        """Over the whole game window (the presenter sizes and places it),
        or back under the strip. Shrink takes Expand's place, and Esc
        shrinks it before it closes it."""
        if bool(expanded) == self._expanded:
            return
        self._expanded = bool(expanded)
        self.expand_button.set_glyph(G.SHRINK if expanded else G.EXPAND)
        self.expand_button.set_tip(self.SHRINK_TIP if expanded else self.EXPAND_TIP)
        self.close_button.set_tip("Close" if expanded else "Close (Esc)")
        self._relayout()

    def is_flipped(self) -> bool:
        return self._side == paint.CARD_ABOVE

    def set_flipped(self, flipped: bool) -> None:
        self.set_side(paint.card_side(flipped))

    def side(self) -> str:
        return self._side

    def set_side(self, side: str) -> None:
        """BELOW, ABOVE, RIGHT_OF or LEFT_OF the emblem (a strip turned into
        a column docks it beside): the caret is on the edge facing it."""
        if side != self._side:
            self._side = side
            self._relayout()

    def set_caret_x(self, widget_x: float) -> None:
        """Where the caret points along its edge (the emblem's centre)."""
        self._caret_at = float(widget_x)
        self.update()

    set_caret_y = set_caret_x

    def caret_x(self) -> float:
        """The caret's place along its edge: an x below or above, a y beside."""
        return paint.caret_along(self._card, self._caret_at, self._side, self._radius() + 4.0)

    caret_at = caret_x

    def set_address(self, text: str) -> None:
        self.address.set_full_text(text)

    def set_back(self, kind: str) -> None:
        """Where Back would take the page (WebPanels.can_go_back)."""
        self.back_button.set_kind(kind)

    # -- geometry ------------------------------------------------------------

    def _radius(self) -> float:
        if self._expanded:
            return 0.0
        return 10.0 if self._style.is_neon else 5.0

    def card_rect(self) -> QRectF:
        return QRectF(self._card)

    def page_rect(self) -> QRectF:
        c = self._card
        return QRectF(c.left() + BORDER + PAGE_PAD, c.top() + BORDER + HEADER_H,
                      self._w - 2 * (BORDER + PAGE_PAD), float(self._h))

    def sizeHint(self) -> QSize:
        return self._size

    def _relayout(self) -> None:
        left, top, right, bottom = ((0.0, 0.0, 0.0, 0.0) if self._expanded
                                    else paint.card_pads(self._side, MARGIN, CARET_RISE))
        card_h = BORDER + HEADER_H + self._h + PAGE_PAD + BORDER
        self._card = QRectF(left, top, float(self._w), card_h)
        self._size = QSize(int(round(left + self._w + right)), int(round(top + card_h + bottom)))
        c = self._card
        cy = c.top() + BORDER + HEADER_H / 2.0
        x = c.left() + BORDER + 8.0
        self.emblem.move(int(x), int(round(cy - 10)))
        x += 20 + 7
        name_w = self.name.sizeHint().width()
        self.name.setGeometry(int(x), int(round(cy - 9)), name_w, 18)
        x += name_w + 7
        right = c.right() - BORDER - 5.0
        buttons = (self.close_button, self.browser_button, self.pop_button,
                   self.expand_button, self.back_button)
        for button in buttons:
            right -= 24
            button.move(int(round(right)), int(round(cy - 12)))
            right -= 7
        self.address.setGeometry(int(x), int(round(cy - 8)), max(0, int(right - x)), 16)
        self.host.setGeometry(self.page_rect().toRect())
        self.resize(self._size)
        self.updateGeometry()
        self.update()

    def input_rects(self) -> list[QRect]:
        return [self._card.toAlignedRect()]

    def shape_region(self):
        """The card and its caret, for a window shape (no compositor)."""
        radius = self._radius()
        if self._expanded:
            return QRegion(self._card.toAlignedRect())
        region = paint.path_region(paint.rounded(self._card, radius))
        caret = QPainterPath()
        caret.addPolygon(paint.caret_triangle(self._card, self.caret_x(), CARET * 0.7071,
                                              self._side))
        caret.closeSubpath()
        return region.united(paint.path_region(caret))

    def set_backed(self, _backed: bool) -> None:
        """Shaped windows: the card is opaque already."""

    # -- painting --------------------------------------------------------------

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        card, radius = self._card, self._radius()
        if self._expanded:
            # The game window's whole client area: no room for a halo, and
            # nothing for a caret to point at.
            fill = (QBrush(tokens.css_gradient(card, tokens.BODY_ANGLE, dk(BLUE, 24), dk(BLUE, 11)))
                    if self._style.is_neon else QBrush(QColor(tokens.POPOVER_BASE)))
            p.fillRect(card, fill)
            paint._border(p, paint.rounded, card, radius, BORDER, QColor(BLUE))
            p.end()
            return
        if self._style.is_neon:
            paint.paint_glow(p, card.translated(0, 8), radius, tokens.rgba(0, 0, 0, 0.4), 22.0)
            paint.paint_glow(p, card, radius, tr(BLUE, 42), 16.0)
            fill = QBrush(tokens.css_gradient(card, tokens.BODY_ANGLE, dk(BLUE, 24), dk(BLUE, 11)))
            caret_fill = QColor(dk(BLUE, 22))
        else:
            # As the home panel: Flat has no halo, the card still lifts off.
            paint.paint_drop_shadow(p, card, radius)
            fill = QBrush(QColor(tokens.POPOVER_BASE))
            caret_fill = QColor(tokens.POPOVER_BASE)
        p.fillPath(paint.rounded(card, radius), fill)
        paint._border(p, paint.rounded, card, radius, BORDER, QColor(BLUE))
        paint.paint_card_caret(p, card, self.caret_x(), BLUE, caret_fill, CARET,
                               BORDER, self._side)
        p.end()


# -- the popped-out window ------------------------------------------------------------

class DockPill(QAbstractButton):
    """Height 24, padding 0 9, fill #2e2e2e, 1 px #444, a 12 px dock glyph
    and "Dock" at 11 / 700."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setText("Dock")
        self._font = paint.strip_font(11, 700)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)
        self.setToolTip("Dock back under the strip")
        self.setAccessibleName("Dock back under the strip")
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)

    def sizeHint(self) -> QSize:
        w = QFontMetrics(self._font).horizontalAdvance(self.text())
        return QSize(int(9 + 12 + 5 + w + 9 + 2), 24)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        enabled = self.isEnabled()
        p.setOpacity(1.0 if enabled else 0.45)
        p.setPen(QPen(QColor("#444444"), 1.0))
        p.setBrush(QColor("#3a3a3a" if (enabled and self.underMouse()) else "#2e2e2e"))
        p.drawRoundedRect(rect, rect.height() / 2.0, rect.height() / 2.0)
        G.paint(p, QRectF(9.5, 6.0, 12.0, 12.0), G.DOCK, "#ffffff")
        p.setPen(QColor("#ffffff"))
        p.setFont(self._font)
        p.drawText(QRectF(9 + 12 + 5, 0, rect.width(), rect.height()),
                   Qt.AlignVCenter | Qt.AlignLeft, self.text())
        p.end()


class PopTitleBar(QWidget):
    """Height 38, padding 0 12 0 10, 1 px #363636 under it, gap 7: emblem,
    name, address, Back, Dock, Open in browser, then the window controls."""

    CONTROLS_W = 3 * 22 + 2 * 8        # the app's traffic-light cluster

    def __init__(self, site, controls: bool = True, parent=None) -> None:
        super().__init__(parent)
        self.setFixedHeight(POP_TITLE_H)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(10, 0, 12, 0)
        lay.setSpacing(7)
        self.emblem = RoundEmblem(site, 20, self)
        self.name = _label(site.name, 12.5, 700, "#ffffff", self)
        self.address = ElidedLabel(10, "#888888", self)
        self.address.set_full_text(address_line(site.start_url))
        self.back = BackButton(site.name, tab_stop=False, parent=self)
        self.dock = DockPill(self)
        self.browser = IconButton(G.GLOBE, "Open in browser", parent=self)
        lay.addWidget(self.emblem)
        lay.addWidget(self.name)
        lay.addWidget(self.address, 1)
        lay.addWidget(self.back)
        lay.addWidget(self.dock)
        lay.addWidget(self.browser)
        if controls:
            lay.addSpacing(4 + self.CONTROLS_W - 7)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.fillRect(QRectF(0, self.height() - 1, self.width(), 1), QColor("#363636"))
        p.end()


class PoppedWindow(QWidget):
    """A normal, focusable, resizable window for one site, on the app's
    frameless shell (custom chrome, or the native title bar when the app
    uses it)."""

    dock_clicked = Signal()
    browser_clicked = Signal()
    back_clicked = Signal()         # Back: its button, the mouse's, or BACK_KEYS
    close_requested = Signal()
    geometry_settled = Signal()     # moved or resized, then still for a moment

    SETTLE_MS = 400

    def __init__(self, site, native_title_bar: bool = False, parent=None) -> None:
        super().__init__(parent, Qt.Window)
        self.site = site
        self._native = bool(native_title_bar)
        self._disposing = False
        self.setWindowTitle(site.name)
        self.setWindowIcon(QIcon(asset_path(site.emblem)))
        self.setObjectName(f"web_panel_window_{site.id}")
        if not self._native:
            self.setWindowFlag(Qt.FramelessWindowHint, True)
            self.setAttribute(Qt.WA_TranslucentBackground, True)
        lay = QVBoxLayout(self)
        inset = 0 if self._native else 1
        lay.setContentsMargins(inset, inset, inset, inset)
        lay.setSpacing(0)
        self.title = PopTitleBar(site, controls=not self._native, parent=self)
        lay.addWidget(self.title)
        body = QWidget(self)
        body.setAttribute(Qt.WA_TranslucentBackground, True)
        body_lay = QVBoxLayout(body)
        body_lay.setContentsMargins(POP_INSET, POP_INSET, POP_INSET, POP_INSET)
        self.host = PageHost(site, False, body)
        body_lay.addWidget(self.host)
        lay.addWidget(body, 1)
        self.setMinimumSize(S.PANEL_SIZE_MIN[0], S.PANEL_SIZE_MIN[1] // 2 + POP_TITLE_H)
        self.title.dock.clicked.connect(self.dock_clicked)
        self.title.browser.clicked.connect(self.browser_clicked)
        self.title.back.clicked.connect(self.back_clicked)
        self.host.back_requested.connect(self.back_clicked)
        # Anywhere in this window, the page included (QtWebEngine leaves
        # Alt+Left and Cmd+[ to the shortcut).
        self.back_keys = QShortcut(BACK_KEYS, self)
        self.back_keys.setContext(Qt.WindowShortcut)
        self.back_keys.activated.connect(self.back_clicked)
        self._settle = QTimer(self)
        self._settle.setSingleShot(True)
        self._settle.setInterval(self.SETTLE_MS)
        self._settle.timeout.connect(self.geometry_settled)
        self.chrome = None
        if not self._native:
            self.chrome = _PopChrome(self, self.title)
            self.chrome.set_theme(True)          # the frame is always dark
            self.chrome.reposition()

    def is_native(self) -> bool:
        return self._native

    def set_toon(self, label: str) -> None:
        """Which toon's instance this is: "ToonHQ · Flossbud", in the title
        bar and the window's title."""
        text = f"{self.site.name} · {label}" if label else self.site.name
        self.setWindowTitle(text)
        self.title.name.setText(text)

    def toon_title(self) -> str:
        return self.windowTitle()

    def set_address(self, text: str) -> None:
        self.title.address.set_full_text(text)

    def set_back(self, kind: str) -> None:
        """Where Back would take the page (WebPanels.can_go_back)."""
        self.title.back.set_kind(kind)

    def set_can_dock(self, can: bool) -> None:
        self.title.dock.setEnabled(bool(can))
        self.title.dock.setToolTip("Dock back under the strip" if can
                                   else "Dock back under the strip (no strip shows this site)")

    def page_size_for(self, page_w: int, page_h: int) -> QSize:
        """The window size that gives the page area this size."""
        inset = 0 if self._native else 1
        return QSize(page_w + 2 * (inset + POP_INSET),
                     page_h + POP_TITLE_H + 2 * (inset + POP_INSET))

    def dispose(self) -> None:
        """Gone for good (its page was taken out first)."""
        self._disposing = True
        self._settle.stop()
        self.hide()
        self.deleteLater()

    def closeEvent(self, event) -> None:
        if self._disposing:
            event.accept()
            return
        # The close control, Alt+F4, the taskbar: the controller decides.
        event.ignore()
        self.close_requested.emit()

    def moveEvent(self, event) -> None:
        super().moveEvent(event)
        if self.isVisible():
            self._settle.start()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self.chrome is not None:
            self.chrome.reposition()
        if self.isVisible():
            self._settle.start()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        if self._native or self.isMaximized():
            p.fillRect(self.rect(), QColor(POP_FILL))
        else:
            rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
            p.setPen(QPen(tokens.rgba(255, 255, 255, 0.14), 1.0))
            p.setBrush(QColor(POP_FILL))
            p.drawRoundedRect(rect, POP_RADIUS, POP_RADIUS)
        p.end()


class _PopChrome(WindowChromeController):
    """The app's window controls, centred in the 38 px title bar."""

    def reposition(self):
        x = self._header.width() - 12 - self._cluster.width()
        self._cluster.move(x, (self._header.height() - self._cluster.height()) // 2)
