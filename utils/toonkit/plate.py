"""Plate and Sticker: the two pieces that give a page its character.

Plate: a title in Fredoka 700 on a coloured label tilted -1.5 degrees with a
4 px lip. It pops in when its page opens.

Sticker: a toon head with a sticker edge, tilted 8 degrees, sitting over the
corner of a page. It pops in when the page opens and bops on every change.
"""
from __future__ import annotations

from PySide6.QtCore import QPoint, QRectF, QSize, QSizeF, Qt
from PySide6.QtGui import QColor, QImage, QPixmap
from PySide6.QtWidgets import QSizePolicy

from utils.toonkit import a11y, fonts, motion, paint
from utils.toonkit import tokens as T
from utils.toonkit.base import ToonWidget, device_ratio

PLATE_POP = motion.Keyframes([
    (0.0, dict(tilt=-9.0, scale=0.6)),
    (0.6, dict(tilt=1.0, scale=1.06)),
    (1.0, dict(tilt=T.PLATE_TILT, scale=1.0)),
])


class Plate(ToonWidget):
    """`tone`: "page" (blue, on paper), "hero" (paper, on a game banner) or
    "danger" (red, the Keep-Alive popup). `color` overrides the tone's face;
    its lip is then 72 % colour and 28 % black. A heading to a screen
    reader."""

    a11y_role = a11y.Role.Heading

    def __init__(self, text: str = "", px: float = 26, tone: str = "page", color=None,
                 pad=paint.PLATE_PAD, parent=None, is_dark: bool | None = None):
        super().__init__(parent, is_dark)
        self._text = text
        self._px = px
        self._tone = tone
        self._color = QColor(color) if color is not None else None
        self._pad = pad
        self._font = fonts.display(px, 700)
        self._state = dict(tilt=T.PLATE_TILT, scale=1.0)
        self._opacity = 1.0
        self._max_box_w: int | None = None
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setAccessibleName(text)

    def text(self) -> str:
        return self._text

    def set_text(self, text: str) -> None:
        if text != self._text:
            self._text = text
            self.setAccessibleName(text)
            self.updateGeometry()
            self.update()

    setText = set_text                                 # noqa: N815

    def set_color(self, color) -> None:
        self._color = QColor(color) if color is not None else None
        self.update()

    def set_max_width(self, width: int | None) -> None:
        """Widest the plate box may be; longer text is elided."""
        self._max_box_w = width
        self.updateGeometry()
        self.update()

    def _colors(self) -> tuple[QColor, QColor, QColor]:
        t = self.t
        if self._color is not None:
            return self._color, T.ink_on(self._color), T.plate_lip(self._color)
        if self._tone == "hero":
            return t.plate_hero, t.plate_hero_ink, t.plate_hero_lip
        if self._tone == "danger":
            return t.danger, t.danger_ink, T.plate_lip(t.danger)
        return t.plate, t.plate_ink, T.plate_lip(t.plate)

    # ── geometry ────────────────────────────────────────────────────────
    def box_size(self) -> QSizeF:
        """The untilted plate."""
        s = paint.plate_size(self._text, self._font, self._pad)
        if self._max_box_w is not None and s.width() > self._max_box_w:
            s.setWidth(self._max_box_w)
        return s

    def margins(self) -> tuple[int, int]:
        """Room around the box inside this widget (x, y): the tilt, the lip
        and the pop's overshoot stay inside."""
        return paint.plate_margins(self.box_size())

    def box_origin(self) -> QPoint:
        """Where the untilted box's top-left is inside this widget: move the
        widget to (x - origin.x, y - origin.y) to put the plate at (x, y)."""
        mx, my = self.margins()
        return QPoint(mx, my)

    def sizeHint(self) -> QSize:                       # noqa: N802
        s = self.box_size()
        mx, my = self.margins()
        return QSize(round(s.width()) + 2 * mx, round(s.height()) + 2 * my)

    minimumSizeHint = sizeHint                         # noqa: N815

    # ── motion ──────────────────────────────────────────────────────────
    def pop(self, delay: int = 0) -> None:
        """Pop in: from -9 degrees at 60 %, past the mark, to rest."""
        def frame(t: float) -> None:
            self._state = PLATE_POP.at(t, T.ease_plate())
            self._opacity = min(1.0, max(0.0, T.ease_plate().valueForProgress(t)))
            self.update()

        def done() -> None:
            self._state, self._opacity = PLATE_POP.end(), 1.0
            self.update()

        motion.linear(self, "pop", T.MS_PLATE, frame, delay=delay, on_done=done)

    def paintEvent(self, _e) -> None:
        if not self._text:
            return
        p = self.painter()
        bg, ink, lip = self._colors()
        s = self.box_size()
        mx, my = self.margins()
        paint.plate(p, QRectF(mx, my, s.width(), s.height()), self._text, self._font,
                    bg, ink, lip, tilt=self._state["tilt"], scale=self._state["scale"],
                    opacity=self._opacity, pad=self._pad)
        p.end()


HEAD_POP = motion.Keyframes([
    (0.0, dict(rot=-12.0, dy=30.0, sx=0.3, sy=0.3)),
    (0.40, dict(rot=13.0, dy=-9.0, sx=1.1, sy=1.2)),
    (0.64, dict(rot=5.0, dy=3.0, sx=1.07, sy=0.92)),
    (0.84, dict(rot=9.5, dy=-1.0, sx=0.99, sy=1.03)),
    (1.0, dict(rot=T.STICKER_TILT, dy=0.0, sx=1.0, sy=1.0)),
])
HEAD_BOP = motion.Keyframes([
    (0.0, dict(rot=T.STICKER_TILT, dy=0.0, sx=1.0, sy=1.0)),
    (0.28, dict(rot=4.0, dy=3.0, sx=1.07, sy=0.91)),
    (0.60, dict(rot=12.0, dy=-7.0, sx=0.96, sy=1.09)),
    (1.0, dict(rot=T.STICKER_TILT, dy=0.0, sx=1.0, sy=1.0)),
])


class Sticker(ToonWidget):
    """A 100 x 104 box holding a toon head (bottom-centred in it), a CC
    species silhouette, or the warning triangle. The widget is larger than
    the box so the tilt, the pop and the bop stay inside: place it with
    box_origin(). Decoration: a screen reader is told it is a picture."""

    MARGIN_X, MARGIN_TOP, MARGIN_BOTTOM = 30, 34, 16
    a11y_role = a11y.Role.Graphic

    def __init__(self, parent=None, is_dark: bool | None = None):
        super().__init__(parent, is_dark)
        self._head: QImage | None = None
        self._crop = None
        self._warning = False
        self._pm = QPixmap()
        self._head_size = QSizeF(0, 0)
        self._pm_key = None
        self._state = HEAD_POP.end()
        self._opacity = 1.0
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setFocusPolicy(Qt.NoFocus)

    # ── what it shows ───────────────────────────────────────────────────
    def set_head(self, image, crop: tuple[int, int, int, int] | None = None) -> None:
        """A toon render (QImage, QPixmap or a file path) and the head's
        bounds in it (x, y, w, h); the head is scaled to fit the box."""
        if isinstance(image, str):
            image = QImage(image)
        elif isinstance(image, QPixmap):
            image = image.toImage()
        self._head = image if image is not None and not image.isNull() else None
        self._crop = crop
        self._warning = False
        self._pm_key = None
        self.update()

    def set_species(self, mask, color) -> None:
        """A Corporate Clash species mask filled with one colour."""
        if isinstance(mask, str):
            mask = QImage(mask)
        elif isinstance(mask, QPixmap):
            mask = mask.toImage()
        self.set_head(paint.silhouette(mask, color) if not mask.isNull() else None)

    def set_warning(self) -> None:
        """The Keep-Alive popup's warning triangle."""
        self._head, self._warning, self._pm_key = None, True, None
        self.update()

    def is_empty(self) -> bool:
        return self._head is None and not self._warning

    def _theme_changed(self) -> None:
        self._pm_key = None

    # ── geometry ────────────────────────────────────────────────────────
    def box_origin(self) -> QPoint:
        """Where the 100 x 104 box's top-left is inside this widget."""
        return QPoint(self.MARGIN_X, self.MARGIN_TOP)

    def sizeHint(self) -> QSize:                       # noqa: N802
        w, h = paint.STICKER_BOX
        return QSize(w + 2 * self.MARGIN_X, h + self.MARGIN_TOP + self.MARGIN_BOTTOM)

    minimumSizeHint = sizeHint                         # noqa: N815

    # ── motion ──────────────────────────────────────────────────────────
    def pop_in(self, delay: int = T.MS_STICKER_DELAY) -> None:
        def frame(t: float) -> None:
            self._state = HEAD_POP.at(t, T.ease_css_out())
            self._opacity = min(1.0, t / 0.4)
            self.update()

        def done() -> None:
            self._state, self._opacity = HEAD_POP.end(), 1.0
            self.update()

        motion.linear(self, "move", T.MS_STICKER_IN, frame, delay=delay, on_done=done)

    def bop(self) -> None:
        """Squash, stretch, settle: something on the page changed."""
        self._opacity = 1.0
        motion.track(self, "move", T.MS_STICKER_BOP, HEAD_BOP, T.ease_css_out(), self._frame)

    def _frame(self, values: dict) -> None:
        self._state = values
        self.update()

    # ── paint ───────────────────────────────────────────────────────────
    def _pixmap(self) -> QPixmap:
        dpr = device_ratio(self)
        key = (self._dark, round(dpr * 1000))
        if key != self._pm_key and self._head is not None:
            self._pm, self._head_size = paint.sticker_pixmap(
                self._head, self.t.sticker_edge, self.t.sticker_drop, dpr, crop=self._crop)
            self._pm_key = key
        return self._pm

    def paintEvent(self, _e) -> None:
        if self.is_empty():
            return
        p = self.painter()
        s = self._state
        bw, bh = paint.STICKER_BOX
        if self._warning:
            ww, wh = paint.WARNING_BOX
            rect = QRectF(self.MARGIN_X + (bw - ww) / 2.0, self.MARGIN_TOP + bh - wh, ww, wh)
            paint.warning_sticker(p, rect, self.t, tilt=s["rot"], sx=s["sx"], sy=s["sy"],
                                  dy=s["dy"], opacity=self._opacity)
        else:
            pm = self._pixmap()
            w, h = self._head_size.width(), self._head_size.height()
            head = QRectF(self.MARGIN_X + (bw - w) / 2.0, self.MARGIN_TOP + bh - h, w, h)
            paint.sticker(p, pm, head, tilt=s["rot"], sx=s["sx"], sy=s["sy"], dy=s["dy"],
                          opacity=self._opacity)
        p.end()
