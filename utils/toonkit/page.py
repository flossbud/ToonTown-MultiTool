"""Page: a white paper page with a 6 px lip, a tilted plate, a description
and rows that scroll.

    page = Page("Features", "Extras that run while you play. All optional.")
    page.add(Row(...)); page.add(SubRows()); page.add(Note(...))
    page.play_in()          plate pops, description fades up, rows slide in

A tabbed page (the default) has a square-ish top-left corner, where the
active tab joins it. The header leaves 150 px on the right for the sticker
that sits over the page's corner (the sheet frame owns the sticker).
"""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRect, QRectF, QSize, Qt
from PySide6.QtWidgets import QFrame, QScrollArea, QSizePolicy, QWidget

from utils.toonkit import a11y, fonts, motion, paint
from utils.toonkit import tokens as T
from utils.toonkit.base import FocusRing, ToonWidget, mark_focus_host
from utils.toonkit.plate import Plate
from utils.toonkit.row import RowStack

HEAD_MIN_H = 96
HEAD_PAD = (22, 18, 150, 12)         # left, top, right (the sticker's room), bottom
HEAD_PAD_RIGHT_PLAIN = 22
ROWS_PAD = (22, 0, 22, 16)
BODY_PAD = (22, 16)                  # beside and under a set_body widget, as the rows have
THUMB_W = 8


class ScrollThumb(ToonWidget):
    """The page's 8 px scroll thumb: a grey pill at the right edge of the
    rows, there only while the rows overflow. Drag it to scroll."""

    def __init__(self, area: QScrollArea, parent=None, is_dark: bool | None = None):
        super().__init__(parent, is_dark)
        self._area = area
        self._drag: tuple[float, int] | None = None
        bar = area.verticalScrollBar()
        bar.rangeChanged.connect(lambda *_: self._sync())
        bar.valueChanged.connect(lambda *_: self.update())
        self.setFocusPolicy(Qt.NoFocus)
        self.setCursor(Qt.ArrowCursor)
        self._sync()

    @property
    def _bar(self):
        """The area's scroll bar, asked for each time. Qt made it, so a
        Python handle kept from earlier can go stale while the bar lives:
        a focus walk (nextInFocusChain) ties each handle to the one before
        it, and deleting any widget in that chain drops the Qt-made handles
        after it. The area is ours, so its handle stays good."""
        return self._area.verticalScrollBar()

    def _overflows(self) -> bool:
        return self._bar.maximum() > self._bar.minimum()

    def _sync(self) -> None:
        self.setVisible(self._overflows())
        self.update()

    def _thumb(self) -> QRectF:
        bar, h = self._bar, self.height()
        span = bar.maximum() - bar.minimum() + bar.pageStep()
        if span <= 0 or h <= 0:
            return QRectF()
        length = max(24.0, h * bar.pageStep() / span)
        room = h - length
        pos = room * (bar.value() - bar.minimum()) / max(1, bar.maximum() - bar.minimum())
        return QRectF(0, pos, self.width(), length)

    def paintEvent(self, _e) -> None:
        if not self._overflows():
            return
        p = self.painter()
        paint.fill(p, self._thumb(), self.width() / 2.0, self.t.scroll_thumb)
        p.end()

    def mousePressEvent(self, e) -> None:
        thumb = self._thumb()
        y = e.position().y()
        if not thumb.contains(QPointF(e.position())):
            # A click on the track pages toward it.
            step = self._bar.pageStep() * (1 if y > thumb.bottom() else -1)
            self._bar.setValue(self._bar.value() + step)
            return
        self._drag = (y, self._bar.value())

    def mouseMoveEvent(self, e) -> None:
        if self._drag is None:
            return
        y0, v0 = self._drag
        room = self.height() - self._thumb().height()
        if room <= 0:
            return
        span = self._bar.maximum() - self._bar.minimum()
        self._bar.setValue(round(v0 + (e.position().y() - y0) * span / room))

    def mouseReleaseEvent(self, _e) -> None:
        self._drag = None


class ScrollBox(ToonWidget):
    """A widget that grows to `max_height` and scrolls past it, with the
    page's thumb: a long list of choices inside a popup card."""

    GAP = 6                              # between the content and the thumb

    def __init__(self, content: QWidget, max_height: int, parent=None,
                 is_dark: bool | None = None):
        super().__init__(parent, is_dark)
        self._content = content
        self._max = int(max_height)
        self._scroll = QScrollArea(self)
        self._scroll.setFrameShape(QFrame.NoFrame)
        self._scroll.setWidgetResizable(True)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._scroll.setFocusPolicy(Qt.NoFocus)
        self._scroll.viewport().setAutoFillBackground(False)
        self._scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        content.setAutoFillBackground(False)
        mark_focus_host(content)
        self._scroll.setWidget(content)
        self._scroll.viewport().setStyleSheet("background: transparent;")
        self._thumb = ScrollThumb(self._scroll, parent=self, is_dark=self._dark)
        policy = QSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)

    def content(self) -> QWidget:
        return self._content

    def scroll_area(self) -> QScrollArea:
        return self._scroll

    def set_max_height(self, max_height: int) -> None:
        self._max = int(max_height)
        self.updateGeometry()

    def ensure_visible(self, widget: QWidget, margin: int = 12) -> None:
        self._scroll.ensureWidgetVisible(widget, 0, margin)

    def _content_height(self, width: int) -> int:
        c = self._content
        if c.hasHeightForWidth():
            return c.heightForWidth(max(1, width))
        return max(c.sizeHint().height(), c.minimumHeight())

    def overflows(self, width: int | None = None) -> bool:
        return self._content_height(self.width() if width is None else width) > self._max

    def hasHeightForWidth(self) -> bool:               # noqa: N802
        return True

    def heightForWidth(self, width: int) -> int:       # noqa: N802
        full = self._content_height(width)
        if full <= self._max:
            return full
        return self._max

    def sizeHint(self) -> QSize:                       # noqa: N802
        w = self.width() if self.width() > 0 else 400
        return QSize(w, self.heightForWidth(w))

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        w, h = self.width(), self.height()
        room = THUMB_W + self.GAP if self.overflows(w) else 0
        # Its height at this width, said outright: a scroll area otherwise
        # goes by the content's smallest size hint, taken at a narrower width.
        self._content.setFixedHeight(self._content_height(w - room))
        self._scroll.setGeometry(QRect(0, 0, w - room, h))
        self._thumb.setGeometry(QRect(w - THUMB_W, 2, THUMB_W, max(0, h - 4)))
        self._thumb.raise_()


class Page(ToonWidget):
    lip = T.LIP_PAGE
    # A screen reader hears a pane named by its plate, its words as the
    # description.
    a11y_role = a11y.Role.Pane

    def a11y_name(self) -> str:
        return self.plate.text()

    def __init__(self, title: str = "", description: str = "", tabbed: bool = True,
                 sticker_room: bool = True, plate_px: float = 26, parent=None,
                 is_dark: bool | None = None):
        super().__init__(parent, is_dark)
        self._tabbed = tabbed
        self._sticker_room = sticker_room
        self._desc = paint.Wrapped(description, fonts.ui(13, 400), 1.4)
        self.setAccessibleDescription(description)
        self._desc_state = dict(dy=0.0, opacity=1.0)
        self._extra: QWidget | None = None
        self._body: QWidget | None = None
        self.plate = Plate(title, plate_px, parent=self, is_dark=self._dark)

        self._scroll = QScrollArea(self)
        self._scroll.setFrameShape(QFrame.NoFrame)
        self._scroll.setWidgetResizable(True)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._scroll.setFocusPolicy(Qt.NoFocus)
        self._scroll.viewport().setAutoFillBackground(False)
        self._scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        self.rows = RowStack(parent=None, is_dark=self._dark)
        self.rows.set_insets(*ROWS_PAD)
        self.rows.setAutoFillBackground(False)
        mark_focus_host(self.rows)
        self._scroll.setWidget(self.rows)
        self._scroll.viewport().setStyleSheet("background: transparent;")
        self._thumb = ScrollThumb(self._scroll, parent=self, is_dark=self._dark)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self._place()

    # ── content ─────────────────────────────────────────────────────────
    def title(self) -> str:
        return self.plate.text()

    def description(self) -> str:
        return self._desc.text

    def set_header(self, title: str, description: str = "") -> None:
        self.plate.set_text(title)
        self._desc.set_text(description)
        self.setAccessibleDescription(description)
        self._place()
        self.update()

    def set_header_widget(self, widget: QWidget | None) -> None:
        """A widget under the description, inside the header (the Keysets
        page's count line)."""
        self._extra = widget
        if widget is not None:
            widget.setParent(self)
            widget.show()
        self._place()

    def add(self, widget: QWidget) -> QWidget:
        """Append a row (any widget) to the page."""
        return self.rows.add(widget)

    def set_body(self, widget: QWidget | None) -> None:
        """Give the whole area under the header to one widget that scrolls
        itself (the Logs console), in place of the rows."""
        self._body = widget
        if widget is not None:
            widget.setParent(self)
            widget.show()
        self._scroll.setVisible(widget is None)
        self._thumb.setVisible(widget is None)
        self._place()

    def body(self) -> QWidget | None:
        return self._body

    def scroll_to_top(self) -> None:
        self._scroll.verticalScrollBar().setValue(0)

    def ensure_visible(self, widget: QWidget, margin: int = 40) -> None:
        self._scroll.ensureWidgetVisible(widget, 0, margin)

    def scroll_area(self) -> QScrollArea:
        return self._scroll

    def radius(self):
        return T.R_TABPAGE if self._tabbed else T.R_PAGE

    # ── layout ──────────────────────────────────────────────────────────
    def _head_right(self) -> int:
        return HEAD_PAD[2] if self._sticker_room else HEAD_PAD_RIGHT_PLAIN

    def _desc_top(self) -> int:
        return HEAD_PAD[1] + round(self.plate.box_size().height()) + 11

    def _head_height(self, width: int | None = None) -> int:
        full = self.width() if width is None else width
        w = max(1, full - HEAD_PAD[0] - self._head_right())
        h = self._desc_top() + self._desc.layout(w)
        if self._extra is not None:
            h += 3 + self._extra.sizeHint().height()
        return max(HEAD_MIN_H, h + HEAD_PAD[3])

    def wanted_height(self, width: int) -> int:
        """The height at which nothing scrolls: header, every row, the lip.
        For a sheet that is only as tall as what it holds."""
        self.plate.set_max_width(max(40, width - HEAD_PAD[0] - self._head_right()))
        return self._head_height(width) + self.rows.height_for(width) + self.lip

    def _place(self) -> None:
        w, h = self.width(), self.height() - self.lip
        if w <= 0 or h <= 0:
            return
        self.plate.set_max_width(max(40, w - HEAD_PAD[0] - self._head_right()))
        origin = self.plate.box_origin()
        hint = self.plate.sizeHint()
        self.plate.setGeometry(QRect(HEAD_PAD[0] - origin.x(), HEAD_PAD[1] - origin.y(),
                                     hint.width(), hint.height()))
        head = self._head_height()
        if self._extra is not None:
            eh = self._extra.sizeHint().height()
            self._extra.setGeometry(QRect(HEAD_PAD[0], head - HEAD_PAD[3] - eh,
                                          w - HEAD_PAD[0] - self._head_right(), eh))
        self._scroll.setGeometry(QRect(0, head, w, max(0, h - head)))
        if self._body is not None:
            self._body.setGeometry(QRect(BODY_PAD[0], head, max(0, w - 2 * BODY_PAD[0]),
                                         max(0, h - head - BODY_PAD[1])))
        self._thumb.setGeometry(QRect(w - THUMB_W - 4, head + 4, THUMB_W,
                                      max(0, h - head - 8 - T.R_PAGE // 2)))
        self._thumb.raise_()
        self.plate.raise_()

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        self._place()
        self._fit_rows()

    def showEvent(self, e) -> None:
        super().showEvent(e)
        self._fit_rows()

    def _fit_rows(self) -> None:
        """Size the rows as the scroll area would. A page that was sized
        while hidden never hears its rows' new height, and would come up
        with the scroll range of its old width."""
        view = self._scroll.viewport().size()
        if view.width() <= 0:
            return
        size = QSize(view.width(), max(view.height(), self.rows.height_for(view.width())))
        if self.rows.size() != size:
            self.rows.resize(size)

    def sizeHint(self) -> QSize:                       # noqa: N802
        return QSize(504, 600)

    # ── motion ──────────────────────────────────────────────────────────
    def play_in(self) -> None:
        """The page-open motion: the plate pops, the description fades up,
        the rows slide in one after another."""
        self.plate.pop()

        def frame(t: float) -> None:
            self._desc_state = dict(dy=6.0 * (1.0 - t), opacity=min(1.0, max(0.0, t)))
            self.update()

        motion.ease(self, "desc", T.MS_FADE_UP, frame, delay=T.MS_FADE_UP_DELAY)
        self.rows.play_in()

    # ── paint ───────────────────────────────────────────────────────────
    def paintEvent(self, _e) -> None:
        t = self.t
        p = self.painter()
        face = QRectF(0, 0, self.width(), self.height() - self.lip)
        paint.slab(p, face, self.radius(), t.paper, lip=self.lip, lip_color=t.lip)
        if self._desc.text:
            w = max(1, self.width() - HEAD_PAD[0] - self._head_right())
            self._desc.layout(w)
            p.setOpacity(p.opacity() * self._desc_state["opacity"])
            self._desc.draw(p, HEAD_PAD[0], self._desc_top() + self._desc_state["dy"], t.tx2)
        p.end()

    def keyPressEvent(self, e) -> None:
        FocusRing.keyboard_used()
        e.ignore()
