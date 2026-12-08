"""SoftKey: the toon look's button. A light face with a 2 px edge and a hard
3 px lip in the edge colour; pressing pushes it down 2 px onto a 1 px lip;
a key that is `on` stays pressed in and turns blue.

    SoftKey("Browse", display=True)                  a sheet action key
    SoftKey("Jump"); key.set_on(True)                a segment key
    SoftKey("Enable Keep-Alive", tone="warn", size="popup")
    SoftKey("Play 2 Toons", tone="play", size="play", icon="play")
    IconKey("pencil"); IconKey("trash", danger_hover=True)
    IconKey("x", tone="paper", width=32, height=30, icon_px=14)   the close key
    AddKey("New keyset")

Tones: plain, primary, warn, danger, play, paper (a paper piece on the blue
sheet: nav keys, the close key), hero (the key on a game banner).
Sizes: sheet 34, launcher 30, popup 40, play 50, nav 34.
"""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QSizePolicy

from utils.toonkit import a11y, fonts, icons, motion, paint
from utils.toonkit import tokens as T
from utils.toonkit.base import FocusRing, ToonWidget

TONES = ("plain", "primary", "warn", "danger", "play", "paper", "hero", "jump")

# height, side padding (border included), radius, lip, travel, face font, icon px, gap
SIZES = {
    "sheet": dict(h=T.H_KEY, pad=15, radius=T.R_KEY, lip=T.LIP_KEY, press=T.PRESS_DROP,
                  font=("ui", 12.5, 700), icon=15, gap=7),
    "launcher": dict(h=T.H_LKEY, pad=13, radius=T.R_LKEY, lip=T.LIP_KEY, press=T.PRESS_DROP,
                     font=("ui", 12, 700), icon=12, gap=6),
    "popup": dict(h=T.H_POPUP_KEY, pad=18, radius=T.R_KEY, lip=T.LIP_KEY, press=T.PRESS_DROP,
                  font=("display", 15, 600), icon=16, gap=8),
    "play": dict(h=T.H_PLAY, pad=26, radius=T.R_PLAY, lip=T.LIP_PLAY, press=3,
                 font=("display", 19, 600), icon=17, gap=9),
    "nav": dict(h=T.H_KEY, pad=12, radius=T.R_KEY, lip=T.LIP_KEY, press=T.PRESS_DROP,
                font=("display", 14, 600), icon=16, gap=7),
    "jump": dict(h=28, pad=12, radius=T.R_LKEY, lip=T.LIP_KEY, press=T.PRESS_DROP,
                 font=("ui", 12, 700), icon=11, gap=6),
    "tag": dict(h=24, pad=8, radius=T.R_TAG, lip=T.LIP_TAG, press=1,
                font=("mono", 10.5, 600), icon=7, gap=5),
}
DISPLAY_FONT = ("display", 14, 600)     # sheet action keys (Browse, Clear, Connect)

KEY_IN = motion.Keyframes([
    (0.0, dict(dy=0.0, sx=1.0, sy=1.0)),
    (0.55, dict(dy=3.0, sx=0.95, sy=0.9)),
    (1.0, dict(dy=2.0, sx=1.0, sy=1.0)),
])
KEY_OUT = motion.Keyframes([
    (0.0, dict(dy=2.0, sx=1.0, sy=1.0)),
    (0.55, dict(dy=-2.0, sx=1.04, sy=1.04)),
    (1.0, dict(dy=0.0, sx=1.0, sy=1.0)),
])
POP_SCALE = 1.1


def _font(spec):
    family, size, weight = spec
    return {"display": fonts.display, "mono": fonts.mono}.get(family, fonts.ui)(size, weight)


class SoftKey(ToonWidget):
    clicked = Signal()
    toggled = Signal(bool)
    # A screen reader hears a button; a checkable key (or one a group made a
    # radio button) says checked, any other key pressed in says pressed.
    a11y_role = a11y.Role.Button

    def __init__(self, text: str = "", tone: str = "plain", size: str = "sheet",
                 icon: str | None = None, display: bool = False, parent=None,
                 is_dark: bool | None = None):
        super().__init__(parent, is_dark)
        if tone == "on":                       # a plain key, pressed in
            tone, on = "plain", True
        else:
            on = False
        if tone not in TONES:
            raise ValueError(f"unknown tone {tone!r}")
        self._m = dict(SIZES[size])
        self._size = size
        self._tone = tone
        self._text = text
        self._icon = icon
        self._icon_color: QColor | None = None
        self._font = _font(DISPLAY_FONT if display and size == "sheet" else self._m["font"])
        self._on = on
        self._checkable = False
        self._busy = False
        self._hover = 0.0
        self._down = 0.0
        self._pressed = False
        self._mix = 1.0 if on else 0.0      # 0 plain colours .. 1 on colours
        self._move: dict | None = None        # dy, sx, sy while a move runs
        self.lip = self._m["lip"]
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.PointingHandCursor)
        self.setAttribute(Qt.WA_Hover, True)
        if text:
            self.setAccessibleName(text)

    # ── state ───────────────────────────────────────────────────────────
    def text(self) -> str:
        return self._text

    def setText(self, text: str) -> None:           # noqa: N802 (Qt naming)
        if text != self._text:
            self._text = text
            self.setAccessibleName(text)
            self.updateGeometry()
            self.update()

    def tone(self) -> str:
        return self._tone

    def set_tone(self, tone: str) -> None:
        if tone not in TONES:
            raise ValueError(f"unknown tone {tone!r}")
        self._tone = tone
        self.update()

    def set_icon(self, name: str | None, color=None) -> None:
        """An icon from utils.toonkit.icons before the label; `color` tints
        it (the nav keys), the label's ink otherwise."""
        self._icon = name
        self._icon_color = QColor(color) if color is not None else None
        self.updateGeometry()
        self.update()

    def set_busy(self, busy: bool) -> None:
        """The Play key while launching: its paler face. Disabled as well
        (a launch under way), it keeps that face over the off edge and ink."""
        busy = bool(busy)
        if busy != self._busy:
            self._busy = busy
            a11y.state_changed(self, busy=True)
        self.update()

    def setCheckable(self, checkable: bool) -> None:   # noqa: N802
        self._checkable = bool(checkable)

    def _a11y_checks(self) -> bool:
        return self._checkable or self.a11y_role in (a11y.Role.RadioButton,
                                                     a11y.Role.CheckBox)

    def a11y_state(self, state) -> None:
        if self._a11y_checks():
            state.checkable = True
            state.checked = self._on
        elif self._on:
            state.pressed = True
        if self._busy:
            state.busy = True

    def is_on(self) -> bool:
        return self._on

    isChecked = is_on                                  # noqa: N815

    def set_on(self, on: bool, animate: bool = False) -> None:
        """Press the key in (blue, travelled 2 px) or let it out. Animated,
        it squashes in or springs back; silent either way."""
        on = bool(on)
        if on == self._on:
            return
        self._on = on
        self._a11y_on_changed()
        if not animate or not self.isVisible():
            motion.stop(self, "on")
            self._mix, self._move = (1.0 if on else 0.0), None
            self.end_bleed()
            self.update()
            return
        frames, ms, curve = ((KEY_IN, T.MS_KEY_IN, T.ease_out()) if on
                             else (KEY_OUT, T.MS_KEY_OUT, T.ease_pop()))
        if not on and not motion.reduced():
            self.bleed(4)
        start = self._mix

        def frame(t: float) -> None:
            self._mix = start + ((1.0 if on else 0.0) - start) * min(1.0, max(0.0, t))
            self._move = frames.at(t, curve)
            self.update()

        def done() -> None:
            self._mix, self._move = (1.0 if on else 0.0), None
            self.end_bleed()
            self.update()

        motion.linear(self, "on", ms, frame, on_done=done)

    def setChecked(self, on: bool) -> None:            # noqa: N802
        was = self._on
        self.set_on(on)
        if was != self._on:
            self.toggled.emit(self._on)

    def pop(self) -> None:
        """The key pop: up to 110 % and back (a key that just did something)."""
        if motion.reduced() or not self.isVisible():
            return
        self.bleed(max(3, round(self.width() * (POP_SCALE - 1) / 2) + 1))

        def frame(t: float) -> None:
            s = 1.0 + (POP_SCALE - 1.0) * (1.0 - abs(2.0 * t - 1.0))
            self._move = dict(dy=self._rest_drop(), sx=s, sy=s)
            self.update()

        def done() -> None:
            self._move = None
            self.end_bleed()
            self.update()

        motion.ease(self, "on", T.MS_KEY_POP, frame, on_done=done)

    def click(self) -> None:
        if not self.isEnabled():
            return
        if self._checkable:
            self._on = not self._on
            self._mix = 1.0 if self._on else 0.0
            self._a11y_on_changed()
            self.update()
            self.toggled.emit(self._on)
        self.clicked.emit()

    def _a11y_on_changed(self) -> None:
        if self._a11y_checks():
            a11y.state_changed(self, checked=True)
        else:
            a11y.state_changed(self, pressed=True)

    # ── geometry ────────────────────────────────────────────────────────
    def _content_width(self) -> float:
        m = self._m
        w = paint.text_width(self._text, self._font) if self._text else 0.0
        if self._icon:
            w += m["icon"] + (m["gap"] if self._text else 0)
        return w

    def sizeHint(self) -> QSize:                       # noqa: N802
        m = self._m
        return QSize(round(self._content_width()) + 2 * m["pad"], m["h"] + m["lip"])

    minimumSizeHint = sizeHint                         # noqa: N815

    def face_rect(self) -> QRectF:
        """The key itself at rest: box() without the lip."""
        b = self.box()
        return QRectF(b.x(), b.y(), b.width(), b.height() - self.lip)

    def focus_shape(self):
        return self.face_rect(), self._m["radius"]

    def _rest_drop(self) -> float:
        return float(self._m["press"]) if self._on else 0.0

    # ── colours ─────────────────────────────────────────────────────────
    def _palette(self) -> dict:
        """face, edge (None: no border), ink, lip colour, hover face."""
        t, tone = self.t, self._tone
        if tone == "plain":
            return dict(face=t.kbg, edge=t.kbd, ink=t.ktx, lip=t.kbd, hover=t.key_hover)
        if tone == "primary":
            return dict(face=t.sel, edge=t.seld, ink=t.sel_ink, lip=t.seld,
                        hover=t.primary_hover)
        if tone == "warn":
            return dict(face=t.warn, edge=t.warn_edge, ink=t.warn_ink, lip=t.warn_edge,
                        hover=t.warn_hover)
        if tone == "danger":
            return dict(face=t.danger, edge=t.danger_edge, ink=t.danger_ink,
                        lip=t.danger_edge, hover=t.danger_hover)
        if tone == "play":
            if not self.isEnabled():
                # Launching: the key cannot be pressed, but keeps its busy face.
                face = t.play_busy if self._busy else t.off
                return dict(face=face, edge=t.offd, ink=t.tx2, lip=t.offd, hover=face)
            face = t.play_busy if self._busy else t.play
            return dict(face=face, edge=t.play_edge, ink=t.play_ink, lip=t.play_edge,
                        hover=face if self._busy else t.play_hover)
        if tone == "jump":                    # floats over the dark Logs pane
            return dict(face=t.sel, edge=t.jump_edge, ink=t.sel_ink, lip=t.jump_lip,
                        hover=t.primary_hover)
        if tone == "paper":
            if t.is_dark:
                return dict(face=t.kbg, edge=None, ink=t.tx, lip=t.lip, hover=t.key_hover)
            return dict(face=t.paper, edge=None, ink=t.tx, lip=t.lip, hover=t.kbg)
        # hero: the key on a game banner
        if t.is_dark:
            return dict(face=t.kbg, edge=t.kbd, ink=t.tx, lip=T.rgba(0, 0, 0, 0.30),
                        hover=t.key_hover)
        white = QColor("#ffffff")
        return dict(face=white, edge=white, ink=t.ktx, lip=T.rgba(0, 0, 0, 0.30), hover=white)

    def _hover_palette(self) -> dict | None:
        """Colours that replace the whole palette under the pointer."""
        return None

    def _colors(self) -> dict:
        c = self._palette()
        h = self._hover if self.isEnabled() else 0.0
        over = self._hover_palette()
        if over is not None and h > 0:
            c = {k: (T.mix(c[k], over[k], h) if c[k] is not None and over[k] is not None
                     else (over[k] if h >= 0.5 else c[k])) for k in c}
        elif h > 0:
            c = dict(c, face=T.mix(c["face"], c["hover"], h))
        if self._mix > 0 and self._tone in ("plain", "paper", "hero"):
            t = self.t
            on = dict(face=t.sel, edge=t.seld, ink=t.sel_ink, lip=t.seld)
            c = dict(c)
            for k, v in on.items():
                c[k] = v if c[k] is None else T.mix(c[k], v, self._mix)
        return c

    # ── paint ───────────────────────────────────────────────────────────
    def paintEvent(self, _e) -> None:
        m = self._m
        p = self.painter()
        if not self.isEnabled() and self._tone != "play" and self._dim >= 1.0:
            p.setOpacity(p.opacity() * T.DISABLED)     # a dimmed row already says it
        c = self._colors()
        face = self.face_rect()
        travel = float(m["press"])
        if self._move is not None:
            drop, sx, sy = self._move["dy"], self._move["sx"], self._move["sy"]
        else:
            drop = max(self._rest_drop(), travel * self._down)
            sx = sy = 1.0
        # The lip shrinks as the key travels: 3 px at rest, 1 px pressed in.
        gone = min(1.0, max(0.0, drop / travel))
        lip = m["lip"] - (m["lip"] - T.LIP_PRESSED) * gone
        if sx != 1.0 or sy != 1.0:
            centre = face.translated(0, drop).center()
            p.translate(centre)
            p.scale(sx, sy)
            p.translate(-centre)
        border = T.BORDER if c["edge"] is not None else 0
        inner = paint.slab(p, face, m["radius"], c["face"], edge=c["edge"], border=border,
                           lip=lip, lip_color=c["lip"], drop=drop)
        self._paint_content(p, inner, c)
        p.end()

    def _paint_content(self, p, inner: QRectF, c: dict) -> None:
        m = self._m
        w = self._content_width()
        x = inner.center().x() - w / 2.0
        if self._icon:
            size = m["icon"]
            icons.paint(p, self._icon, QRectF(x, inner.center().y() - size / 2.0, size, size),
                        self._icon_color if self._icon_color is not None and self._mix < 0.5
                        else c["ink"])
            x += size + m["gap"]
        if self._text:
            paint.text_line(p, QRectF(x, inner.y(), inner.right() - x + 2, inner.height()),
                            self._text, self._font, c["ink"], elide=False)

    # ── events ──────────────────────────────────────────────────────────
    def _set_hover(self, over: bool) -> None:
        motion.linear(self, "hover", T.MS_KEY_HOVER, self._hover_to,
                      start=self._hover, end=1.0 if over else 0.0)

    def _hover_to(self, v: float) -> None:
        self._hover = v
        self.update()

    def _set_down(self, down: bool) -> None:
        self._pressed = down
        motion.linear(self, "down", T.MS_KEY_PRESS, self._down_to,
                      start=self._down, end=1.0 if down else 0.0)

    def _down_to(self, v: float) -> None:
        self._down = v
        self.update()

    def enterEvent(self, e) -> None:
        self._set_hover(True)
        super().enterEvent(e)

    def leaveEvent(self, e) -> None:
        self._set_hover(False)
        super().leaveEvent(e)

    def mousePressEvent(self, e) -> None:
        FocusRing.pointer_used()
        if e.button() == Qt.LeftButton and self.isEnabled():
            self._set_down(True)
            e.accept()
            return
        e.ignore()

    def mouseReleaseEvent(self, e) -> None:
        if e.button() == Qt.LeftButton and self._pressed:
            self._set_down(False)
            if self.box().contains(QPointF(e.position())):
                self.click()
            e.accept()
            return
        e.ignore()

    def keyPressEvent(self, e) -> None:
        FocusRing.keyboard_used()
        if e.key() in (Qt.Key_Return, Qt.Key_Enter) and not e.isAutoRepeat():
            self.click()
            e.accept()
        elif e.key() == Qt.Key_Space and not e.isAutoRepeat():
            self._set_down(True)
            e.accept()
        else:
            e.ignore()

    def keyReleaseEvent(self, e) -> None:
        if e.key() == Qt.Key_Space and not e.isAutoRepeat() and self._pressed:
            self._set_down(False)
            self.click()
            e.accept()
        else:
            e.ignore()

    def changeEvent(self, e) -> None:
        super().changeEvent(e)
        if e.type() == e.Type.EnabledChange:
            self.setCursor(Qt.PointingHandCursor if self.isEnabled() else Qt.ArrowCursor)
            self.update()


class IconKey(SoftKey):
    """A square key with one icon: 34 x 34 on sheets. `danger_hover` turns it
    red under the pointer (delete)."""

    def __init__(self, icon: str, tone: str = "plain", size: str = "sheet",
                 danger_hover: bool = False, width: int | None = None,
                 height: int | None = None, icon_px: int | None = None,
                 tooltip: str = "", parent=None, is_dark: bool | None = None):
        super().__init__("", tone, size, icon=icon, parent=parent, is_dark=is_dark)
        self._danger_hover = danger_hover
        if height is not None:
            self._m["h"] = int(height)
        self._w = int(width) if width is not None else self._m["h"]
        if icon_px is not None:
            self._m["icon"] = int(icon_px)
        if tooltip:
            self.setToolTip(tooltip)
            self.setAccessibleName(tooltip)

    def sizeHint(self) -> QSize:                       # noqa: N802
        return QSize(self._w, self._m["h"] + self._m["lip"])

    minimumSizeHint = sizeHint                         # noqa: N815

    def _hover_palette(self) -> dict | None:
        if not self._danger_hover or self._on:
            return None
        t = self.t
        return dict(face=t.danger, edge=t.danger_edge, ink=t.danger_ink, lip=t.danger_edge,
                    hover=t.danger)


class TagKey(SoftKey):
    """A small key that switches a tag on or off (the Logs tag filters): a
    7 px dot in the tag's colour, then its name in the mono face. Pressed in
    and blue while on. `toggled(bool)` on a click."""

    def __init__(self, text: str, color, label: str | None = None, parent=None,
                 is_dark: bool | None = None):
        """`label` is what is painted when it is not `text` (a log tag is
        "[Input]"; its key reads "Input")."""
        super().__init__(text, "plain", "tag", parent=parent, is_dark=is_dark)
        self._dot = QColor(color)
        self._label = text if label is None else label
        self.setAccessibleName(self._label)         # what is painted, not "[Input]"
        self.setCheckable(True)

    def label(self) -> str:
        return self._label

    def dot_color(self) -> QColor:
        return QColor(self._dot)

    def _content_width(self) -> float:
        m = self._m
        return m["icon"] + m["gap"] + paint.text_width(self._label, self._font)

    def _paint_content(self, p, inner: QRectF, c: dict) -> None:
        m, t = self._m, self.t
        x = inner.center().x() - self._content_width() / 2.0
        size = float(m["icon"])
        dot = QRectF(x, inner.center().y() - size / 2.0, size, size)
        ring = T.mix(t.tag_dot_ring, "#ffffff", self._mix) if self._mix > 0 else t.tag_dot_ring
        grow = 1.0 + 0.5 * self._mix
        if ring.alpha() > 0:
            p.setBrush(ring)
            p.drawEllipse(dot.adjusted(-grow, -grow, grow, grow))
        p.setBrush(self._dot)
        p.drawEllipse(dot)
        p.setBrush(Qt.NoBrush)
        x += size + m["gap"]
        paint.text_line(p, QRectF(x, inner.y(), inner.right() - x + 2, inner.height()),
                        self._label, self._font, c["ink"], elide=False)


class AddKey(ToonWidget):
    """The dashed "add" key: a full-width dashed outline, a plus and a label
    ("New keyset", "Add account"). `vertical` stacks plus over label (the
    launcher shelf's add tile). With no text the plus sits alone in the
    middle: give the key a tooltip and an accessible name then."""

    clicked = Signal()
    a11y_role = a11y.Role.Button

    def __init__(self, text: str, icon: str = "plus", height: int = 44,
                 radius: int = T.R_OPT, vertical: bool = False, parent=None,
                 is_dark: bool | None = None):
        super().__init__(parent, is_dark)
        self._text = text
        self._icon = icon
        self._h = int(height)
        self._radius = radius
        self._vertical = vertical
        self._font = fonts.display(13 if vertical else 15, 600)
        self._hover = 0.0
        self._pressed = False
        self.setSizePolicy(QSizePolicy.Fixed if vertical else QSizePolicy.Expanding,
                           QSizePolicy.Expanding if vertical else QSizePolicy.Fixed)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.PointingHandCursor)
        self.setAccessibleName(text)

    def text(self) -> str:
        return self._text

    def click(self) -> None:
        """Press it from code, as SoftKey.click() does."""
        if self.isEnabled():
            self.clicked.emit()

    def sizeHint(self) -> QSize:                       # noqa: N802
        if self._vertical:
            return QSize(60, self._h)
        if not self._text:
            return QSize(15 + 28, self._h)
        return QSize(round(paint.text_width(self._text, self._font)) + 15 + 8 + 28, self._h)

    def focus_shape(self):
        return self.box(), self._radius

    def paintEvent(self, _e) -> None:
        t = self.t
        p = self.painter()
        if not self.isEnabled() and self._dim >= 1.0:
            p.setOpacity(p.opacity() * 0.4)
        box = self.box()
        if self._hover > 0 and self.isEnabled():
            hover = t.key_hover if t.is_dark else t.kbg
            paint.fill(p, box, self._radius, T.with_alpha(hover, self._hover))
        paint.dashed_outline(p, box, self._radius, t.edge)
        size = 20 if self._vertical else 15
        if not self._text:
            icons.paint(p, self._icon, QRectF(box.center().x() - size / 2.0,
                                              box.center().y() - size / 2.0, size, size), t.ktx)
        elif self._vertical:
            lines = self._text.split("\n")
            text_h = 16 * len(lines)
            y = box.center().y() - (size + 8 + text_h) / 2.0
            icons.paint(p, self._icon, QRectF(box.center().x() - size / 2.0, y, size, size), t.ktx)
            for i, line in enumerate(lines):
                paint.text_line(p, QRectF(box.x(), y + size + 8 + 16 * i, box.width(), 16),
                                line, self._font, t.ktx, Qt.AlignCenter, elide=False)
        else:
            w = size + 8 + paint.text_width(self._text, self._font)
            x = box.center().x() - w / 2.0
            icons.paint(p, self._icon, QRectF(x, box.center().y() - size / 2.0, size, size), t.ktx)
            paint.text_line(p, QRectF(x + size + 8, box.y(), box.right() - x, box.height()),
                            self._text, self._font, t.ktx, elide=False)
        p.end()

    def _hover_to(self, v: float) -> None:
        self._hover = v
        self.update()

    def enterEvent(self, e) -> None:
        motion.linear(self, "hover", T.MS_KEY_HOVER, self._hover_to, start=self._hover, end=1.0)
        super().enterEvent(e)

    def leaveEvent(self, e) -> None:
        motion.linear(self, "hover", T.MS_KEY_HOVER, self._hover_to, start=self._hover, end=0.0)
        super().leaveEvent(e)

    def mousePressEvent(self, e) -> None:
        FocusRing.pointer_used()
        self._pressed = e.button() == Qt.LeftButton and self.isEnabled()
        e.accept()

    def mouseReleaseEvent(self, e) -> None:
        if self._pressed and self.box().contains(QPointF(e.position())):
            self.clicked.emit()
        self._pressed = False
        e.accept()

    def keyPressEvent(self, e) -> None:
        FocusRing.keyboard_used()
        if e.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space) and not e.isAutoRepeat():
            self.clicked.emit()
            e.accept()
        else:
            e.ignore()
