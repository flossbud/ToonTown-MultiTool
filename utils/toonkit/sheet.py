"""The sheet: a blue card that opens centred over the launcher.

TabColumn   the 128 px column of tabs on a sheet's left; the active tab is
            paper-coloured and joins the page.
SheetFrame  the card itself: title, close key, optional tabs or side
            column, the page, and the sticker over the page's corner.
SheetHost   the overlay that shows one SheetFrame at a time on a flat scrim:
            664 wide, the window's height minus 82, 24 px corners, 8 px lip.
            It rises 60 px and fades in, Esc and a click on the scrim close
            it, Tab stays inside it, and focus goes back to whatever opened
            it.

    frame = SheetFrame("Settings")
    frame.set_tabs([Tab("features", "Features", T.CATEGORY["features"]), ...])
    frame.add_page("features", page)
    host = SheetHost(window_central_widget)
    host.open(frame, opener=settings_key)
"""
from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QEvent, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPixmap, QRegion
from PySide6.QtWidgets import QApplication, QSizePolicy, QWidget

from utils.toonkit import a11y, fonts, motion, paint
from utils.toonkit import tokens as T
from utils.toonkit.base import FocusRing, ToonWidget, focus_chain_step, mark_focus_host
from utils.toonkit.page import Page
from utils.toonkit.plate import Sticker
from utils.toonkit.soft_key import IconKey

TAB_GAP = 6
TABS_TOP = 20
TAB_GROUP_GAP = 14
PAGE_BOTTOM = 6                      # under the page, for its lip
STICKER_TOP = -14                    # the sticker box against the page's top
STICKER_RIGHT = 36                   # and its right edge


@dataclass
class Tab:
    key: str
    label: str
    accent: str = "#0077ff"
    small: bool = False              # the lower group (Logs, About): 36 px
    gap_before: bool = False         # 14 px of extra room above
    logo: QPixmap | None = None      # in place of the dot (game tabs)
    accessible: str = ""


class _TabKey(ToonWidget):
    clicked = Signal()
    a11y_role = a11y.Role.PageTab

    def __init__(self, tab: Tab, parent=None, is_dark: bool | None = None):
        super().__init__(parent, is_dark)
        self.tab = tab
        self._on = False
        self._w = float(T.TAB_W)
        self._dot = 1.0
        self._pressed = False
        self._font = fonts.display(14 if tab.small else 15, 600)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.PointingHandCursor)
        self.setAttribute(Qt.WA_Hover, True)
        self.setAccessibleName(tab.accessible or tab.label)

    def sizeHint(self) -> QSize:                       # noqa: N802
        return QSize(T.TABS_W, T.TAB_H_SMALL if self.tab.small else T.TAB_H)

    def is_on(self) -> bool:
        return self._on

    def click(self) -> None:
        self.clicked.emit()

    def a11y_state(self, state) -> None:
        state.selectable = True
        state.selected = self._on

    def set_on(self, on: bool, animate: bool = False) -> None:
        on = bool(on)
        if on == self._on:
            return
        self._on = on
        a11y.refresh(self)
        motion.stop(self, "w")
        if on and animate:
            # The active tab grows out to the page; its dot pops.
            motion.out(self, "w", T.MS_TAB, self._w_to, start=float(T.TAB_W),
                       end=float(T.TABS_W))
            motion.ease(self, "dot", T.MS_TAB_DOT,
                        lambda t: self._dot_to(1.0 + 0.1 * (1.0 - abs(2.0 * t - 1.0))),
                        delay=T.MS_TAB_DOT_DELAY, on_done=lambda: self._dot_to(1.0))
        else:
            self._w = float(T.TABS_W if on else T.TAB_W)
        self.update()

    def _w_to(self, v: float) -> None:
        self._w = v
        self.update()

    def _dot_to(self, v: float) -> None:
        self._dot = v
        self.update()

    def shape_rect(self) -> QRectF:
        return QRectF(self.width() - self._w, 0, self._w, self.height())

    def focus_shape(self):
        return self.shape_rect(), (T.R_TAB, 0, 0, T.R_TAB)

    def paintEvent(self, _e) -> None:
        t = self.t
        p = self.painter()
        r = self.shape_rect()
        hovering = self.underMouse() and not self._on
        fill = t.paper if self._on else (t.chip_hover if hovering else t.chip)
        paint.fill(p, r, (T.R_TAB, 0, 0, T.R_TAB), fill)
        x = r.x() + 12
        cy = r.center().y()
        if self.tab.logo is not None and not self.tab.logo.isNull():
            size = 20 * self._dot
            p.setRenderHint(p.RenderHint.SmoothPixmapTransform, True)
            src = self.tab.logo
            k = min(size / src.width(), size / src.height())
            w, h = src.width() * k, src.height() * k
            p.drawPixmap(QRectF(x + (20 - w) / 2.0, cy - h / 2.0, w, h), src, QRectF(src.rect()))
            x += 20 + 7
        else:
            rad = 5.5 * self._dot
            if not self._on:
                p.setBrush(QColor("#ffffff"))
                p.drawEllipse(QRectF(x + 5.5 - rad - 2, cy - rad - 2, 2 * rad + 4, 2 * rad + 4))
            p.setBrush(QColor(self.tab.accent))
            p.drawEllipse(QRectF(x + 5.5 - rad, cy - rad, 2 * rad, 2 * rad))
            x += 11 + 7
        ink = t.tx if self._on else QColor("#ffffff")
        paint.text_line(p, QRectF(x, r.y(), r.right() - x - 4, r.height()), self.tab.label,
                        self._font, ink)
        p.end()

    def enterEvent(self, e) -> None:
        if not self._on:
            motion.out(self, "w", T.MS_TAB_HOVER, self._w_to, start=self._w,
                       end=float(T.TAB_W_HOVER))
        super().enterEvent(e)

    def leaveEvent(self, e) -> None:
        if not self._on:
            motion.out(self, "w", T.MS_TAB_HOVER, self._w_to, start=self._w,
                       end=float(T.TAB_W))
        super().leaveEvent(e)

    def mousePressEvent(self, e) -> None:
        FocusRing.pointer_used()
        self._pressed = e.button() == Qt.LeftButton
        e.accept()

    def mouseReleaseEvent(self, e) -> None:
        if self._pressed and self.rect().contains(e.position().toPoint()):
            self.clicked.emit()
        self._pressed = False
        e.accept()

    def keyPressEvent(self, e) -> None:
        FocusRing.keyboard_used()
        if e.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space) and not e.isAutoRepeat():
            self.clicked.emit()
            e.accept()
        elif e.key() in (Qt.Key_Up, Qt.Key_Down):
            column = self.parentWidget()
            if isinstance(column, TabColumn):
                column.step_focus(self, 1 if e.key() == Qt.Key_Down else -1)
            e.accept()
        else:
            e.ignore()


class TabColumn(ToonWidget):
    changed = Signal(str)            # the player picked another tab
    a11y_role = a11y.Role.PageTabList

    def __init__(self, tabs: list[Tab], current: str | None = None, parent=None,
                 is_dark: bool | None = None):
        super().__init__(parent, is_dark)
        self._keys: list[_TabKey] = []
        self._current = ""
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Expanding)
        for tab in tabs:
            key = _TabKey(tab, parent=self, is_dark=self._dark)
            key.clicked.connect(lambda k=tab.key: self._pick(k))
            self._keys.append(key)
        self._place()
        if tabs:
            self.set_current(current or tabs[0].key)

    def keys(self) -> list[str]:
        return [k.tab.key for k in self._keys]

    def key_widget(self, key: str) -> QWidget | None:
        return next((k for k in self._keys if k.tab.key == key), None)

    def current(self) -> str:
        return self._current

    def set_current(self, key: str, animate: bool = False) -> None:
        """Select silently."""
        if key not in self.keys():
            return
        self._current = key
        for k in self._keys:
            k.set_on(k.tab.key == key, animate)

    def _pick(self, key: str) -> None:
        if key == self._current:
            return
        self.set_current(key, animate=True)
        self.changed.emit(key)

    def step_focus(self, from_key: _TabKey, step: int) -> None:
        i = self._keys.index(from_key) + step
        if 0 <= i < len(self._keys):
            self._keys[i].setFocus(Qt.TabFocusReason)

    def sizeHint(self) -> QSize:                       # noqa: N802
        return QSize(T.TABS_W, self._bottom())

    def _bottom(self) -> int:
        y = TABS_TOP
        for k in self._keys:
            y += (TAB_GROUP_GAP if k.tab.gap_before else 0) + k.sizeHint().height() + TAB_GAP
        return y

    def _place(self) -> None:
        y = TABS_TOP
        for k in self._keys:
            if k.tab.gap_before:
                y += TAB_GROUP_GAP
            h = k.sizeHint().height()
            k.setGeometry(QRect(0, y, T.TABS_W, h))
            y += h + TAB_GAP

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        self._place()


class SheetFrame(ToonWidget):
    """The blue card. Give it a title, then either tabs with a page each
    (add_page) or one page (set_page); set_side puts a widget in a column on
    the page's left instead of tabs (the Appearance sheet's live card)."""

    close_requested = Signal()
    page_changed = Signal(str)       # the player switched tab
    lip = T.LIP_SHEET
    a11y_role = a11y.Role.Dialog

    def __init__(self, title: str, parent=None, is_dark: bool | None = None):
        super().__init__(parent, is_dark)
        self._title = title
        self._title_font = fonts.display(24, 600)
        self._pages: dict[str, Page] = {}
        self._current = ""
        self._side: QWidget | None = None
        self._side_w = 0
        self._fit = False
        self._rise = 0.0
        self.tabs: TabColumn | None = None
        self.close_key = IconKey("x", tone="paper", width=32, height=30, icon_px=14,
                                 tooltip=f"Close {title.lower()}", parent=self,
                                 is_dark=self._dark)
        self.close_key.clicked.connect(self.close_requested)
        self.sticker = Sticker(parent=self, is_dark=self._dark)
        self.setFocusPolicy(Qt.NoFocus)
        self.setAccessibleName(title)
        mark_focus_host(self)

    # ── content ─────────────────────────────────────────────────────────
    def title(self) -> str:
        return self._title

    def set_title(self, title: str) -> None:
        self._title = title
        self.setAccessibleName(title)
        self.update()

    def set_tabs(self, tabs: list[Tab], current: str | None = None) -> TabColumn:
        if self.tabs is not None:
            self.tabs.setParent(None)
            self.tabs.deleteLater()
        self.tabs = TabColumn(tabs, current, parent=self, is_dark=self._dark)
        self.tabs.changed.connect(self._on_tab)
        self.tabs.show()
        self._place()
        return self.tabs

    def set_side(self, widget: QWidget | None, width: int = 190) -> None:
        self._side, self._side_w = widget, (width if widget is not None else 0)
        if widget is not None:
            widget.setParent(self)
            widget.show()
        self._place()

    def add_page(self, key: str, page: Page) -> Page:
        page.setParent(self)
        page.setVisible(False)
        self._pages[key] = page
        if not self._current:
            self.show_page(key, animate=False)
        return page

    def set_page(self, page: Page) -> Page:
        return self.add_page("page", page)

    def page(self, key: str | None = None) -> Page | None:
        return self._pages.get(self._current if key is None else key)

    def pages(self) -> dict[str, Page]:
        return dict(self._pages)

    def current(self) -> str:
        return self._current

    def show_page(self, key: str, animate: bool = True) -> None:
        """Show a page, with its open motion; selects its tab silently."""
        if key not in self._pages:
            return
        changed = key != self._current
        self._current = key
        for k, page in self._pages.items():
            page.setVisible(k == key)
        if self.tabs is not None and self.tabs.current() != key:
            self.tabs.set_current(key, animate and changed)
        self._place()
        if changed:
            self._pages[key].scroll_to_top()
        if animate:
            self.play_in()

    def _on_tab(self, key: str) -> None:
        self.show_page(key, animate=True)
        self.page_changed.emit(key)

    def play_in(self) -> None:
        """The current page's open motion, and the sticker's pop."""
        page = self.page()
        if page is not None:
            page.play_in()
        if not self.sticker.is_empty():
            self.sticker.pop_in()

    def bop(self) -> None:
        """Something on the page changed: the sticker bops."""
        if not self.sticker.is_empty():
            self.sticker.bop()

    # ── layout ──────────────────────────────────────────────────────────
    def set_fit(self, fit: bool) -> None:
        """A sheet that is only as tall as its page needs (a single short
        page), instead of the window's height. The host asks wanted_height;
        call the host's refit() when the page's content changes."""
        self._fit = bool(fit)

    def fits(self) -> bool:
        return self._fit

    def wanted_height(self, width: int) -> int:
        """The card's height (without its lip) at which the page shows all
        it holds."""
        page = self.page()
        if page is None:
            return T.SHEET_FIT_MIN
        left = T.TABS_W if self.tabs is not None else self._side_w
        inner = page.wanted_height(max(1, width - 2 * T.SHEET_PAD - left))
        return max(T.SHEET_FIT_MIN,
                   T.SHEET_TOP_H + inner - T.LIP_PAGE + PAGE_BOTTOM + T.SHEET_PAD)

    def body_rect(self) -> QRect:
        """Tabs and page: below the title row, inside the card's padding."""
        w, h = self.width(), self.height() - self.lip
        return QRect(T.SHEET_PAD, T.SHEET_TOP_H, w - 2 * T.SHEET_PAD,
                     h - T.SHEET_TOP_H - T.SHEET_PAD)

    def page_rect(self) -> QRect:
        body = self.body_rect()
        left = T.TABS_W if self.tabs is not None else self._side_w
        return QRect(body.x() + left, body.y(), body.width() - left,
                     body.height() - PAGE_BOTTOM + T.LIP_PAGE)

    def _place(self) -> None:
        if self.width() <= 0 or self.height() <= 0:
            return
        w = self.width()
        key = self.close_key.sizeHint()
        self.close_key.setGeometry(QRect(w - T.SHEET_PAD - key.width(),
                                         (T.SHEET_TOP_H - 30) // 2, key.width(), key.height()))
        body = self.body_rect()
        if self.tabs is not None:
            self.tabs.setGeometry(QRect(body.x(), body.y(), T.TABS_W, body.height()))
        if self._side is not None:
            self._side.setGeometry(QRect(body.x(), body.y(), self._side_w, body.height()))
        page_rect = self.page_rect()
        for page in self._pages.values():
            page.setGeometry(page_rect)
        origin = self.sticker.box_origin()
        hint = self.sticker.sizeHint()
        box_w = paint.STICKER_BOX[0]
        self.sticker.setGeometry(QRect(
            page_rect.right() + 1 - STICKER_RIGHT - box_w - origin.x(),
            page_rect.y() + STICKER_TOP - origin.y(), hint.width(), hint.height()))
        if self.tabs is not None:
            self.tabs.raise_()
        self.sticker.raise_()
        self.close_key.raise_()

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        self._place()

    # ── paint ───────────────────────────────────────────────────────────
    def paintEvent(self, _e) -> None:
        t = self.t
        p = self.painter()
        card = QRectF(0, 0, self.width(), self.height() - self.lip)
        paint.slab(p, card, T.R_SHEET, t.sheet, lip=self.lip, lip_color=t.sheet_shadow)
        p.setClipPath(paint.shape(paint.snap_rect(p, card), T.R_SHEET))
        paint.dot_grid(p, card, t.dot)
        p.setClipping(False)
        paint.text_line(p, QRectF(T.SHEET_PAD, 0, self.width() - 2 * T.SHEET_PAD - 44,
                                  T.SHEET_TOP_H), self._title, self._title_font,
                        QColor("#ffffff"))
        p.end()

    def keyPressEvent(self, e) -> None:
        FocusRing.keyboard_used()
        e.ignore()


def _is_inside(host: QWidget, widget: QWidget) -> bool:
    try:
        return widget is host or host.isAncestorOf(widget)
    except RuntimeError:                     # already deleted
        return True


class _Scrim(QWidget):
    """The dimmed window behind a sheet or a popup. Its owner names it and
    says whether a click on it does anything (a sheet's closes)."""

    clicked = Signal()
    a11y_role = a11y.Role.Pane

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self._color = QColor(0, 22, 66, 158)
        self._opacity = 0.0

    def set_color(self, color: QColor) -> None:
        self._color = QColor(color)
        self.update()

    def set_opacity(self, value: float) -> None:
        self._opacity = min(1.0, max(0.0, value))
        self.update()

    def opacity(self) -> float:
        return self._opacity

    def paintEvent(self, _e) -> None:
        from PySide6.QtGui import QPainter
        p = QPainter(self)
        p.setOpacity(self._opacity)
        p.fillRect(self.rect(), self._color)
        p.end()

    def mousePressEvent(self, e) -> None:
        FocusRing.pointer_used()
        if e.button() == Qt.LeftButton:
            self.clicked.emit()
        e.accept()


class _Ghost(QWidget):
    """A picture of the sheet, shown in its place while it closes, so the
    whole sheet fades as one piece: a key over the paper does not show the
    paper through it, and the parts that are not kit widgets (a text field,
    the log lines) fade with the rest."""

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self._picture: QPixmap | None = None
        self._opacity = 1.0
        self.hide()

    def set_picture(self, picture: QPixmap | None) -> None:
        self._picture = picture
        self.update()

    def set_opacity(self, value: float) -> None:
        self._opacity = min(1.0, max(0.0, float(value)))
        self.update()

    def opacity(self) -> float:
        return self._opacity

    def paintEvent(self, _e) -> None:
        if self._picture is None:
            return
        p = QPainter(self)
        p.setOpacity(self._opacity)
        p.drawPixmap(0, 0, self._picture)
        p.end()


class SheetHost(QWidget):
    """Shows one SheetFrame at a time over its parent.

    Signals mark state changes, not animation ends: `opened` when a sheet
    opens, `closed` when close() starts, `finished` when the closing motion
    is over and the host is hidden."""

    opened = Signal(object)          # the frame
    closed = Signal(object)
    finished = Signal()

    def __init__(self, parent: QWidget, is_dark: bool | None = None, inset: int = 0,
                 radius: int = 0):
        super().__init__(parent)
        from utils.theme_manager import is_dark_palette
        self._dark = is_dark_palette() if is_dark is None else bool(is_dark)
        self._inset = max(0, int(inset))
        self._radius = max(0, int(radius))
        self._frame: SheetFrame | None = None
        self._opener: QWidget | None = None
        self._open = False
        self._shift = 0.0            # px below its resting place
        self.scrim = _Scrim(self)
        self.scrim.clicked.connect(self.close)
        self.scrim.a11y_role = a11y.Role.Button
        self.scrim.click = self.close
        self.scrim.setAccessibleName("Close the sheet")
        self.scrim.set_color(T.tokens(self._dark).scrim)
        self.ghost = _Ghost(self)
        self.setFocusPolicy(Qt.NoFocus)
        self.hide()
        parent.installEventFilter(self)
        self._sync_geometry()

    # ── public API ──────────────────────────────────────────────────────
    def is_open(self) -> bool:
        return self._open

    def current(self) -> SheetFrame | None:
        return self._frame if self._open else None

    def _popup_hosts(self) -> list:
        """The popup hosts beside this host (children of the same parent):
        a popup card is above every sheet."""
        from utils.toonkit.popup import PopupHost     # popup.py imports this module
        parent = self.parentWidget()
        if parent is None:
            return []
        return [c for c in parent.children() if isinstance(c, PopupHost)]

    def _asking(self):
        """The popup host beside this one with a card up, or None."""
        return next((h for h in self._popup_hosts() if h.is_open()), None)

    def open(self, frame: SheetFrame, opener: QWidget | None = None) -> None:
        """Show `frame`. `opener` gets the focus back on close (default: the
        widget that has it now). Opening while another sheet is open swaps
        it in place, without the rise.

        A sheet never covers a popup card: it is raised to just under any
        popup host beside it. While a card is up (a sheet the app opens by
        itself; a click cannot reach a sheet's key through the card's scrim)
        the keyboard stays with the card, and the sheet gets it when the card
        goes."""
        swap = self._open and self._frame is not None and self._frame is not frame
        if self._open and self._frame is frame:
            return
        asking = self._asking()
        if swap:
            self._frame.hide()
            try:
                self._frame.close_requested.disconnect(self.close)
            except (RuntimeError, TypeError):
                pass
        elif opener is not None:
            self._opener = opener
        elif asking is not None:
            self._opener = asking.focus_after()      # where the focus was before the card
        else:
            self._opener = QApplication.focusWidget()
        self._frame = frame
        frame.setParent(self)
        frame.apply_theme(self._dark)
        frame.close_requested.connect(self.close)
        self._open = True
        self._sync_geometry()
        self._drop_ghost()                  # opened again while closing
        self.show()
        self.raise_()
        for host in self._popup_hosts():
            self.stackUnder(host)
        frame.show()
        frame.raise_()
        if asking is None:
            frame.close_key.setFocus(Qt.OtherFocusReason)
        else:
            asking.set_focus_after(frame.close_key)
        if swap:
            frame.set_fade(1.0)
            self._set_shift(0.0)
            self.scrim.set_opacity(1.0)
        else:
            self._animate(opening=True)
        frame.play_in()
        self.opened.emit(frame)

    def close(self, restore_focus: bool = True) -> bool:  # noqa: A003 (replaces QWidget.close)
        """Close the sheet. Returns False if nothing was open. With
        restore_focus=False the opener does not get the focus back (something
        else is opening in the sheet's place)."""
        if not self._open:
            return False
        self._open = False
        if not restore_focus:
            self._opener = None
        frame = self._frame
        self._animate(opening=False)
        self.closed.emit(frame)
        return True

    def set_frame(self, inset: int, radius: int) -> None:
        """Keep inside the window card's outline (`inset` px) and round the
        host's corners to it (`radius` px); 0, 0 for a square window."""
        self._inset, self._radius = max(0, int(inset)), max(0, int(radius))
        self._sync_geometry()

    def apply_theme(self, is_dark: bool) -> None:
        self._dark = bool(is_dark)
        self.scrim.set_color(T.tokens(self._dark).scrim)
        if self._frame is not None:
            self._frame.apply_theme(self._dark)

    def sheet_rect(self) -> QRect:
        """Where the sheet rests: centred, 664 wide, the host's height minus
        82 (its lip hangs below that)."""
        w = min(T.SHEET_W, max(0, self.width() - 2 * T.SHEET_PAD))
        h = max(200, self.height() - T.SHEET_MARGIN_V)
        if self._frame is not None and self._frame.fits():
            h = min(h, self._frame.wanted_height(w))    # past that, its page scrolls
        return QRect((self.width() - w) // 2, (self.height() - h) // 2, w, h + T.LIP_SHEET)

    def refit(self) -> None:
        """The open sheet's content changed: a sheet that fits its page
        takes its new height."""
        self._place_frame()

    # ── internals ───────────────────────────────────────────────────────
    def _sync_geometry(self) -> None:
        parent = self.parentWidget()
        i = self._inset
        self.setGeometry(QRect(i, i, max(0, parent.width() - 2 * i),
                               max(0, parent.height() - 2 * i)))
        if self._radius > 0 and self.width() > 0 and self.height() > 0:
            path = paint.shape(QRectF(0, 0, self.width(), self.height()), self._radius)
            self.setMask(QRegion(path.toFillPolygon().toPolygon()))
        else:
            self.clearMask()
        self.scrim.setGeometry(0, 0, self.width(), self.height())
        self._place_frame()

    def _place_frame(self) -> None:
        if self._frame is not None:
            r = self.sheet_rect()
            self._frame.setGeometry(r.translated(0, round(self._shift)))

    def _set_shift(self, value: float) -> None:
        self._shift = value
        self._place_frame()

    def _animate(self, opening: bool) -> None:
        frame = self._frame
        if frame is None:
            return
        if opening:
            def rise(t: float) -> None:
                self._set_shift(T.MS_SHEET_RISE * (1.0 - t))
                frame.set_fade(min(1.0, max(0.0, t)))

            motion.out(self, "sheet", T.MS_SHEET_IN, rise,
                       on_done=lambda: (self._set_shift(0.0), frame.set_fade(1.0)))
            motion.ease(self, "scrim", T.MS_SCRIM_IN, self.scrim.set_opacity,
                        start=self.scrim.opacity(), end=1.0)
        else:
            start = self.scrim.opacity()
            rest = self.sheet_rect()
            ghost = self.ghost
            if frame.isVisible() and not motion.reduced():
                # One picture of the sheet sinks and fades in its place.
                frame.set_fade(1.0)
                ghost.set_picture(frame.grab())
                ghost.set_opacity(1.0)
                ghost.setGeometry(frame.geometry())
                ghost.show()
                ghost.raise_()
                frame.hide()

            def sink(t: float) -> None:
                self._shift = T.MS_SHEET_SINK * t
                ghost.move(rest.x(), rest.y() + round(self._shift))
                ghost.set_opacity(1.0 - min(1.0, max(0.0, t)))

            motion.run(self, "sheet", T.MS_SHEET_OUT, T.ease_css_in(), sink,
                       on_done=self._finish_close)
            motion.ease(self, "scrim", T.MS_SHEET_OUT, self.scrim.set_opacity,
                        start=start, end=0.0)

    def _drop_ghost(self) -> None:
        self.ghost.hide()
        self.ghost.set_picture(None)

    def _finish_close(self) -> None:
        if self._open:
            return                   # opened again while closing
        self._drop_ghost()
        self.hide()
        if self._frame is not None:
            self._frame.hide()
            self._frame.set_fade(1.0)
            try:
                self._frame.close_requested.disconnect(self.close)
            except (RuntimeError, TypeError):
                pass
        self._shift = 0.0
        opener, self._opener = self._opener, None
        asking = self._asking()
        if asking is not None:
            # A card is up: the keyboard stays with it. When it goes, the
            # focus goes where this sheet would have put it, if the card
            # meant to give it to something in this sheet.
            after = asking.focus_after()
            if after is None or _is_inside(self, after):
                asking.set_focus_after(opener)
        elif opener is not None:
            try:
                if opener.isVisible():
                    opener.setFocus(Qt.OtherFocusReason)
            except RuntimeError:
                pass
        self.finished.emit()

    # ── events ──────────────────────────────────────────────────────────
    def eventFilter(self, obj, event) -> bool:
        if obj is self.parentWidget() and event.type() == QEvent.Resize:
            self._sync_geometry()
        return super().eventFilter(obj, event)

    def keyPressEvent(self, e) -> None:
        FocusRing.keyboard_used()
        if e.key() == Qt.Key_Escape and self._open:
            self.close()
            e.accept()
            return
        super().keyPressEvent(e)

    def focusNextPrevChild(self, forward: bool) -> bool:   # noqa: N802
        """Tab and Shift+Tab stay inside the sheet. (Qt also calls this when
        the focused widget is hidden, so it says nothing about the keyboard.)"""
        frame = self._frame
        if frame is None or not self._open:
            return super().focusNextPrevChild(forward)
        start = QApplication.focusWidget()
        if start is None or not frame.isAncestorOf(start):
            start = frame.close_key
        w = start
        for _ in range(2000):
            w = focus_chain_step(w, forward)
            if w is start:
                break
            if (frame.isAncestorOf(w) and w.isVisibleTo(frame) and w.isEnabled()
                    and w.focusPolicy() & Qt.TabFocus):
                w.setFocus(Qt.TabFocusReason if forward else Qt.BacktabFocusReason)
                return True
        return True
