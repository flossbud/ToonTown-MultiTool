"""The Appearance sheet's own pieces in the toon look: a Look's swatch and
the grid of them, a colour well and its twelve-swatch palette, a pose tile
and its grid, and the round framing preview (reference/demo-ui.css .p-look,
.p-well, .p-pal, .p-pose). They belong to Appearance alone, so they live with
the launcher's toon pieces rather than in the kit; what they paint comes from
the kit's tokens, fonts and painters.

A selected piece in the reference wears a 3 px outline 2 px outside itself
(`outline: 3px solid var(--sel); outline-offset: 2px`), which reaches past
the widget. A Halo paints it: a mouse-transparent sibling that follows its
target, so neither the target nor its layout has to grow."""
from __future__ import annotations

import math
from typing import Optional

from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QSizePolicy, QWidget

from utils.widget_text import set_tooltip
from utils import toonkit as tk
from utils.toonkit import tokens as T
from utils.widgets.grandstand.look_paint import paint_look_panel

# The reference's palette (demo-ui.js SW): twelve swatches, white and ink last.
SWATCHES = ("#e74a4a", "#e7894a", "#d9a04e", "#e6d35a", "#56c856", "#4ae7d9",
            "#4a8fe7", "#4a5fe7", "#b04ae7", "#e74ab0", "#ffffff", "#1a1d29")
# What a screen reader says for each (a hex code read aloud says nothing).
SWATCH_NAMES = dict(zip(SWATCHES, ("Red", "Orange", "Gold", "Yellow", "Green", "Turquoise",
                                   "Sky blue", "Blue", "Purple", "Pink", "White", "Black")))

OUTLINE_W = 3                   # outline: 3px solid var(--sel)
OUTLINE_OFF = 2                 # outline-offset: 2px
HALO = OUTLINE_W + OUTLINE_OFF  # how far a halo reaches past its target

LOOK_H = 46                     # .p-look i height
LOOK_R = 12
LOOK_COLS = 4
POSE_COLS = 5
GRID_GAP_X = 8                  # gap: 10px 8px
GRID_GAP_Y = 10
LABEL_GAP = 5                   # .p-look gap
LABEL_PT = 11.5
TILE_LIP = 3                    # box-shadow 0 3px 0
PRESS_DY = 2                    # :active translateY(2px)
EDGE_INK = QColor(11, 42, 74)   # rgba(11,42,74,.22 / .28)

WELL_W, WELL_H, WELL_R = 44, 34, 12
WELL_GAP = 6                    # .p-wells gap
SW_D = 28                       # .p-sw
PAL_GAP = 8
PAL_PAD_X, PAL_PAD_Y = 12, 10
PAL_R = 14
MS_PAL_IN = 240                 # edIn 240ms cubic-bezier(.34,1.4,.64,1)
MS_KEY_IN = 240                 # .p-pose.fx i: keyIn 240ms

FRAME_D = 112                   # the round preview's diameter


def _edge(alpha: float) -> QColor:
    return T.with_alpha(EDGE_INK, alpha)


def _label_font():
    return tk.fonts.ui(LABEL_PT, 700)


def _label_h() -> int:
    from PySide6.QtGui import QFontMetrics
    return QFontMetrics(_label_font()).height()


HALO_HOST = "toon_halo_host"     # property marking the widget halos live in


class Halo(QWidget):
    """The selection outline of `target`, painted beside it. `target`
    provides halo_rect() (in its own coordinates) and halo_radius(). The
    halo lives in the nearest ancestor marked HALO_HOST (the page's rows),
    so no container between them clips it, and follows the target through
    every container in between."""

    def __init__(self, target: QWidget):
        super().__init__(target.parentWidget())
        self._target = target
        self._color = QColor("#0070f0")
        self._on = False
        self._watched: list[QWidget] = []
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setFocusPolicy(Qt.NoFocus)
        target.installEventFilter(self)
        self.hide()

    def target(self) -> QWidget:
        return self._target

    def set_color(self, color: QColor) -> None:
        self._color = QColor(color)
        self.update()

    def is_on(self) -> bool:
        return self._on

    def set_on(self, on: bool) -> None:
        self._on = bool(on)
        if self._on:
            host = self._host()
            if self.parentWidget() is not host:
                self.setParent(host)
            self._rewatch(host)
        self._sync()

    def _host(self) -> QWidget:
        w = self._target.parentWidget()
        while w is not None and not w.property(HALO_HOST):
            w = w.parentWidget()
        return w if w is not None else self._target.parentWidget()

    def _rewatch(self, host: QWidget) -> None:
        for w in self._watched:
            w.removeEventFilter(self)
        self._watched = []
        w = self._target.parentWidget()
        while w is not None and w is not host:
            w.installEventFilter(self)
            self._watched.append(w)
            w = w.parentWidget()

    def _sync(self) -> None:
        visible = self._on and self._target.isVisible()
        if visible:
            self._follow()
        self.setVisible(visible)

    def eventFilter(self, obj: QObject, e: QEvent) -> bool:  # noqa: N802
        if self._on and e.type() in (QEvent.Move, QEvent.Resize, QEvent.Show, QEvent.Hide):
            self._sync()
        return False

    def _follow(self) -> None:
        host = self.parentWidget()
        if host is None:
            return
        origin = QPointF(self._target.mapTo(host, QPoint(0, 0)))
        rect = self._target.halo_rect().translated(origin)
        self.setGeometry(rect.adjusted(-HALO, -HALO, HALO, HALO).toAlignedRect())
        self.raise_()
        self.update()

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        half = OUTLINE_W / 2.0
        r = self._target.halo_radius() + OUTLINE_OFF + half
        p.setPen(QPen(self._color, OUTLINE_W))
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(QRectF(self.rect()).adjusted(half, half, -half, -half), r, r)
        p.end()


class _Pressable(tk.ToonWidget):
    """A painted key of the sheet: hover, press, click by mouse or by
    Space / Enter, the kit's focus ring round focus_shape()."""

    clicked = Signal()
    a11y_role = tk.a11y.Role.Button

    def __init__(self, parent=None, is_dark=None):
        super().__init__(parent, is_dark)
        self._hover = False
        self._down = False
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.PointingHandCursor)

    def enterEvent(self, e) -> None:
        self._hover = True
        self.update()
        super().enterEvent(e)

    def leaveEvent(self, e) -> None:
        self._hover = False
        self.update()
        super().leaveEvent(e)

    def mousePressEvent(self, e) -> None:
        super().mousePressEvent(e)
        if e.button() == Qt.LeftButton:
            self._down = True
            self.update()

    def mouseReleaseEvent(self, e) -> None:
        was, self._down = self._down, False
        self.update()
        if was and e.button() == Qt.LeftButton and self.rect().contains(e.position().toPoint()):
            self.clicked.emit()

    def keyPressEvent(self, e) -> None:
        if e.key() in (Qt.Key_Space, Qt.Key_Return, Qt.Key_Enter) and not e.isAutoRepeat():
            tk.FocusRing.keyboard_used()
            self.clicked.emit()
            return
        super().keyPressEvent(e)

    def click(self) -> None:
        """A click from code (tests, the render script)."""
        self.clicked.emit()


# ── Looks ───────────────────────────────────────────────────────────────
class LookSwatch(_Pressable):
    """.p-look: the look's backdrop in a 46 px tile over a 3 px shadow, its
    name under it; on = the name in the selected ink (the outline is the
    grid's halo)."""

    def __init__(self, index: int, name: str, entry: dict, parent=None, is_dark=None):
        super().__init__(parent, is_dark)
        self.index = index
        self.name = name
        self.entry = dict(entry or {})
        self._on = False
        self.setAccessibleName(f"Look: {name}")
        set_tooltip(self, name)

    # One of a group: a radio button, checked when it is the toon's look.
    a11y_role = tk.a11y.Role.RadioButton

    def a11y_state(self, state) -> None:
        state.checkable = True
        state.checked = self._on

    def set_on(self, on: bool) -> None:
        if bool(on) != self._on:
            self._on = bool(on)
            tk.a11y.refresh(self)
        self.update()

    def is_on(self) -> bool:
        return self._on

    @staticmethod
    def height_for() -> int:
        return LOOK_H + LABEL_GAP + _label_h()

    def tile_rect(self) -> QRectF:
        dy = PRESS_DY if self._down else 0
        return QRectF(0, dy, self.width(), LOOK_H)

    def halo_rect(self) -> QRectF:
        return QRectF(0, 0, self.width(), LOOK_H)

    def halo_radius(self) -> float:
        return LOOK_R

    def focus_shape(self):
        return QRectF(0, 0, self.width(), LOOK_H), LOOK_R

    def paintEvent(self, _e) -> None:
        t = self.t
        p = self.painter()
        tile = self.tile_rect()
        lip = 1 if self._down else TILE_LIP
        shadow = QPainterPath()
        shadow.addRoundedRect(tile.translated(0, lip), LOOK_R, LOOK_R)
        p.fillPath(shadow, _edge(0.22))
        paint_look_panel(p, tile, LOOK_R, self.entry, fill_fallback=t.kbg,
                         pattern_opacity=0.4)
        p.setFont(_label_font())
        p.setPen(t.sel_text if self._on else t.tx2)
        text_rect = QRectF(0, LOOK_H + LABEL_GAP, self.width(), _label_h())
        text = p.fontMetrics().elidedText(self.name, Qt.ElideRight, self.width())
        p.drawText(text_rect, Qt.AlignHCenter | Qt.AlignTop, text)
        p.end()


class _Grid(tk.ToonWidget):
    """Equal columns of pieces, the row's full width; its height follows."""

    def __init__(self, columns: int, parent=None, is_dark=None):
        super().__init__(parent, is_dark)
        self._columns = columns
        self.items: list[QWidget] = []
        policy = QSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)

    def _item_h(self, col_w: float) -> int:
        raise NotImplementedError

    def _col_w(self, width: int) -> float:
        return max(1.0, (width - GRID_GAP_X * (self._columns - 1)) / self._columns)

    def height_for(self, width: int) -> int:
        rows = max(1, math.ceil(len(self.items) / self._columns))
        return rows * self._item_h(self._col_w(width)) + (rows - 1) * GRID_GAP_Y + TILE_LIP

    def hasHeightForWidth(self) -> bool:               # noqa: N802
        return True

    def heightForWidth(self, width: int) -> int:       # noqa: N802
        return self.height_for(width)

    def sizeHint(self) -> QSize:                       # noqa: N802
        return QSize(400, self.height_for(400))

    def minimumSizeHint(self) -> QSize:                # noqa: N802
        return QSize(200, self.height_for(200))

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        self._place()

    def _place(self) -> None:
        col_w = self._col_w(self.width())
        item_h = self._item_h(col_w)
        for i, item in enumerate(self.items):
            row, col = divmod(i, self._columns)
            x = round(col * (col_w + GRID_GAP_X))
            right = round(col * (col_w + GRID_GAP_X) + col_w)
            item.setGeometry(x, row * (item_h + GRID_GAP_Y), right - x, item_h)


class LooksGrid(_Grid):
    """.p-looks: the eight Looks, four to a row."""

    picked = Signal(int)

    def __init__(self, looks: list[tuple[str, dict]], parent=None, is_dark=None):
        super().__init__(LOOK_COLS, parent, is_dark)
        self._halos: list[Halo] = []
        for index, (name, entry) in enumerate(looks):
            swatch = LookSwatch(index, name, entry, parent=self, is_dark=self._dark)
            swatch.clicked.connect(lambda i=index: self.picked.emit(i))
            self.items.append(swatch)
            self._halos.append(Halo(swatch))
        self._theme_changed()

    def _item_h(self, col_w: float) -> int:
        return LookSwatch.height_for()

    def swatches(self) -> list[LookSwatch]:
        return list(self.items)

    def set_current(self, index: Optional[int]) -> None:
        for i, (swatch, halo) in enumerate(zip(self.items, self._halos)):
            swatch.set_on(i == index)
            halo.set_on(i == index)

    def current(self) -> Optional[int]:
        return next((s.index for s in self.items if s.is_on()), None)

    def _theme_changed(self) -> None:
        for halo in getattr(self, "_halos", []):
            halo.set_color(self.t.sel)



# ── Colour wells and their palette ──────────────────────────────────────
class ColorWell(_Pressable):
    """.p-well: 44 x 34, the colour itself, a 2 px edge and a 3 px lip."""

    lip = TILE_LIP

    def a11y_value(self) -> str:
        name = self._color.name()
        return SWATCH_NAMES.get(name, name)

    def a11y_state(self, state) -> None:
        state.hasPopup = True
        state.expanded = self._open

    def __init__(self, label: str, parent=None, is_dark=None):
        super().__init__(parent, is_dark)
        self._color = QColor("#ffffff")
        self._label = label
        self._open = False
        self.setFixedSize(WELL_W, WELL_H + TILE_LIP)
        self.setAccessibleName(label)
        set_tooltip(self, label)

    def sizeHint(self) -> QSize:                       # noqa: N802
        return QSize(WELL_W, WELL_H + TILE_LIP)

    def set_color(self, color) -> None:
        self._color = QColor(color)
        set_tooltip(self, f"{self._label}: {self._color.name()}")
        self.update()

    def color(self) -> str:
        return self._color.name()

    def set_open(self, value: bool) -> None:
        self._open = bool(value)
        self.update()

    def is_open(self) -> bool:
        return self._open

    def halo_rect(self) -> QRectF:
        return QRectF(0, 0, WELL_W, WELL_H)

    def halo_radius(self) -> float:
        return WELL_R

    def focus_shape(self):
        return QRectF(0, 0, WELL_W, WELL_H), WELL_R

    def paintEvent(self, _e) -> None:
        p = self.painter()
        dy = PRESS_DY if self._down else 0
        lip = 1 if self._down else TILE_LIP
        face = QRectF(0, dy, WELL_W, WELL_H)
        under = QPainterPath()
        under.addRoundedRect(face.translated(0, lip), WELL_R, WELL_R)
        p.fillPath(under, _edge(0.28))
        path = QPainterPath()
        path.addRoundedRect(face, WELL_R, WELL_R)
        p.fillPath(path, self._color)
        p.setPen(QPen(_edge(0.28), 2))
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(face.adjusted(1, 1, -1, -1), WELL_R - 1, WELL_R - 1)
        p.end()


class _Swatch(_Pressable):
    """.p-sw: a 28 px round colour; it grows 15 % under the pointer."""

    def __init__(self, color: str, parent=None, is_dark=None):
        super().__init__(parent, is_dark)
        self.color = color
        self._on = False
        self.setFixedSize(SW_D, SW_D)
        self.setAccessibleName(SWATCH_NAMES.get(color, color))
        set_tooltip(self, color)

    a11y_role = tk.a11y.Role.RadioButton

    def a11y_state(self, state) -> None:
        state.checkable = True
        state.checked = self._on

    def sizeHint(self) -> QSize:                       # noqa: N802
        return QSize(SW_D, SW_D)

    def set_on(self, on: bool) -> None:
        if bool(on) != self._on:
            self._on = bool(on)
            tk.a11y.refresh(self)
        self.update()

    def halo_rect(self) -> QRectF:
        return QRectF(0, 0, SW_D, SW_D)

    def halo_radius(self) -> float:
        return SW_D / 2

    def focus_shape(self):
        return QRectF(0, 0, SW_D, SW_D), SW_D / 2

    def paintEvent(self, _e) -> None:
        p = self.painter()
        rect = QRectF(1, 1, SW_D - 2, SW_D - 2)
        if self._hover:
            c = rect.center()
            rect = QRectF(c.x() - rect.width() * 0.575, c.y() - rect.height() * 0.575,
                          rect.width() * 1.15, rect.height() * 1.15)
            # Grown past its box: the swatch is drawn smaller than its box
            # instead, so the hover never clips (the gap is 8 px).
            rect = rect.intersected(QRectF(0, 0, SW_D, SW_D))
        p.setBrush(QColor(self.color))
        p.setPen(QPen(_edge(0.28), 2))
        p.drawEllipse(rect.adjusted(1, 1, -1, -1))
        p.end()


class SwatchPalette(tk.ToonWidget):
    """.p-pal: the twelve colours on a key-coloured card with a hard lip,
    full width under the row whose well opened it; it drops in (edIn)."""

    picked = Signal(str)
    lip = TILE_LIP

    def __init__(self, parent=None, is_dark=None):
        super().__init__(parent, is_dark)
        self.swatches: list[_Swatch] = []
        self._halos: list[Halo] = []
        self._drop = 1.0             # edIn's progress: 0 = 10 px up, 1 = in place
        for color in SWATCHES:
            swatch = _Swatch(color, parent=self, is_dark=self._dark)
            swatch.clicked.connect(lambda c=color: self.picked.emit(c))
            self.swatches.append(swatch)
            self._halos.append(Halo(swatch))
        policy = QSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)
        self.setAccessibleName("Colours")
        self._theme_changed()

    def _per_row(self, width: int) -> int:
        inner = width - 2 * PAL_PAD_X - 4
        return max(1, (inner + PAL_GAP) // (SW_D + PAL_GAP))

    def height_for(self, width: int) -> int:
        rows = math.ceil(len(self.swatches) / self._per_row(width))
        return 2 * PAL_PAD_Y + 4 + rows * SW_D + (rows - 1) * PAL_GAP + self.lip

    def hasHeightForWidth(self) -> bool:               # noqa: N802
        return True

    def heightForWidth(self, width: int) -> int:       # noqa: N802
        return self.height_for(width)

    def sizeHint(self) -> QSize:                       # noqa: N802
        return QSize(400, self.height_for(400))

    def minimumSizeHint(self) -> QSize:                # noqa: N802
        return QSize(160, self.height_for(160))

    def set_current(self, color: Optional[str]) -> None:
        want = (color or "").lower()
        for swatch, halo in zip(self.swatches, self._halos):
            on = swatch.color.lower() == want
            swatch.set_on(on)
            halo.set_on(on)

    def current(self) -> Optional[str]:
        return next((s.color for s in self.swatches if s._on), None)

    def drop_in(self) -> None:
        """edIn: from 10 px up at 94 % and transparent; instant under
        reduced motion."""
        def frame(v: float) -> None:
            self._drop = v
            self.set_fade(max(0.0, min(1.0, v)))
            self._place_swatches()
            self.update()
        frame(0.0)
        # The fade is clamped; the spring's overshoot only lifts.
        tk.motion.plate(self, "pal_in", MS_PAL_IN, frame)

    def _lift(self) -> float:
        return (1.0 - min(1.0, self._drop)) * 10.0

    def _theme_changed(self) -> None:
        for halo in getattr(self, "_halos", []):
            halo.set_color(self.t.sel)

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        self._place_swatches()
        self.set_current(self.current())

    def _place_swatches(self) -> None:
        per_row = self._per_row(self.width())
        lift = round(self._lift())
        for i, swatch in enumerate(self.swatches):
            row, col = divmod(i, per_row)
            swatch.move(PAL_PAD_X + 2 + col * (SW_D + PAL_GAP),
                        PAL_PAD_Y + 2 + row * (SW_D + PAL_GAP) - lift)

    def paintEvent(self, _e) -> None:
        t = self.t
        p = self.painter()
        lift = self._lift()
        if lift:
            p.translate(0, -lift)
        card = QRectF(0, 0, self.width(), self.height() - self.lip)
        tk.paint.slab(p, card, PAL_R, face=t.kbg, edge=t.kbd, border=2, lip=self.lip)
        p.end()


# ── Poses ───────────────────────────────────────────────────────────────
class PoseTile(_Pressable):
    """.p-pose: a square key with the pose's render, its name under it; on
    = pressed in, blue."""

    def __init__(self, pose: str, label: str, parent=None, is_dark=None):
        super().__init__(parent, is_dark)
        self.pose = pose
        self.label = label
        self._on = False
        self._art: Optional[QPixmap] = None
        self._squash = 0.0
        self.setAccessibleName(f"Pose: {label}")
        set_tooltip(self, label)

    a11y_role = tk.a11y.Role.RadioButton

    def a11y_state(self, state) -> None:
        state.checkable = True
        state.checked = self._on

    def set_art(self, art: Optional[QPixmap], *, refused: bool = False) -> None:
        self.setEnabled(not refused)
        set_tooltip(self, f"{self.label} is unavailable for this outfit." if refused else self.label)
        self._art = art if not refused and art is not None and not art.isNull() else None
        self.update()

    def has_art(self) -> bool:
        return self._art is not None

    def set_on(self, on: bool) -> None:
        if bool(on) != self._on:
            self._on = bool(on)
            tk.a11y.refresh(self)
        self.update()

    def is_on(self) -> bool:
        return self._on

    def key_in(self) -> None:
        """keyIn: pressed down past its rest, then settling in."""
        def frame(v: float) -> None:
            self._squash = math.sin(math.pi * min(1.0, v))
            self.update()
        tk.motion.run(self, "key_in", MS_KEY_IN, T.ease_css_out(), frame)

    def side(self) -> float:
        return float(self.width())

    def focus_shape(self):
        return QRectF(0, 0, self.width(), self.width()), LOOK_R

    def paintEvent(self, _e) -> None:
        t = self.t
        p = self.painter()
        side = self.side()
        pressed = self._on or self._down
        dy = PRESS_DY if pressed else 0
        dy += self._squash * 1.0
        lip = 1 if pressed else TILE_LIP
        face_c = t.sel if self._on else (t.key_hover if self._hover else t.kbg)
        edge_c = t.seld if self._on else t.kbd
        face = QRectF(0, dy, side, side)
        if self._squash:
            c = face.center()
            sx, sy = 1 - 0.05 * self._squash, 1 - 0.1 * self._squash
            face = QRectF(c.x() - face.width() * sx / 2, face.bottom() - face.height() * sy,
                          face.width() * sx, face.height() * sy)
        tk.paint.slab(p, face, LOOK_R, face=face_c, edge=edge_c, lip=lip, border=2)
        if self._art is not None:
            inner = face.adjusted(2, 2, -2, -2)
            clip = QPainterPath()
            clip.addRoundedRect(inner, LOOK_R - 2, LOOK_R - 2)
            p.save()
            p.setClipPath(clip)
            p.setRenderHint(QPainter.SmoothPixmapTransform, True)
            dpr = self.devicePixelRatioF()
            target = QSize(max(1, round(inner.width() * dpr)), max(1, round(inner.height() * dpr)))
            art = self._art.scaled(target, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            art.setDevicePixelRatio(dpr)
            w, h = art.width() / dpr, art.height() / dpr
            p.drawPixmap(QPointF(inner.center().x() - w / 2, inner.center().y() - h / 2), art)
            p.restore()
        p.setFont(_label_font())
        p.setPen(t.sel_text if self._on else t.tx2)
        if not self.isEnabled():
            p.drawText(face, Qt.AlignCenter, "×")
        text = p.fontMetrics().elidedText(self.label, Qt.ElideRight, self.width())
        p.drawText(QRectF(0, side + LABEL_GAP, self.width(), _label_h()),
                   Qt.AlignHCenter | Qt.AlignTop, text)
        p.end()


class PoseGrid(_Grid):
    """.p-poses: the poses five to a row, square tiles."""

    picked = Signal(str)

    def __init__(self, poses: list[tuple[str, str]], parent=None, is_dark=None):
        super().__init__(POSE_COLS, parent, is_dark)
        for pose, label in poses:
            tile = PoseTile(pose, label, parent=self, is_dark=self._dark)
            tile.clicked.connect(lambda p=pose: self.picked.emit(p))
            self.items.append(tile)

    def _item_h(self, col_w: float) -> int:
        return round(col_w) + LABEL_GAP + _label_h()

    def tiles(self) -> list[PoseTile]:
        return list(self.items)

    def tile(self, pose: str) -> Optional[PoseTile]:
        return next((t for t in self.items if t.pose == pose), None)

    def set_current(self, pose: Optional[str]) -> None:
        for tile in self.items:
            tile.set_on(tile.pose == pose)

    def current(self) -> Optional[str]:
        return next((t.pose for t in self.items if t.is_on()), None)


# ── Framing ─────────────────────────────────────────────────────────────
class FramingDisc(tk.ToonWidget):
    """The toon's round portrait as a float strip draws it (the strip's own
    painter at the strip's own size, scaled up), with the stored framing.
    Dragging it moves the toon: the reported offsets keep the picture under
    the pointer, as the old editor's canvas did."""

    framing_dragged = Signal(float, float)        # off_x, off_y
    drag_finished = Signal()
    # The arrow keys move the toon too (Shift for a bigger step), each press
    # one move and one let-go, so the keyboard can do what the drag does.
    NUDGE, NUDGE_FAR = 2, 10                      # disc pixels per press
    a11y_role = tk.a11y.Role.Graphic
    KEYS_HINT = "Drag, or use the arrow keys (Shift for bigger steps), to move the toon."

    def __init__(self, diameter: int = FRAME_D, parent=None, is_dark=None):
        super().__init__(parent, is_dark)
        self._d = diameter
        self._accent = "#4a8fe7"
        self._species: Optional[str] = None
        self._art: Optional[QPixmap] = None
        self._frame = (1.0, 0.0, 0.0, 0.0)
        self._style_name: Optional[str] = None
        self._draggable = False
        self._drag_from: Optional[QPointF] = None
        self._drag_initial = self._frame
        self.setFixedSize(diameter, diameter)
        self.setAccessibleName("Portrait framing")

    def sizeHint(self) -> QSize:                       # noqa: N802
        return QSize(self._d, self._d)

    def set_style_name(self, name: Optional[str]) -> None:
        self._style_name = name
        self.update()

    def set_portrait(self, accent: str, species: Optional[str], art: Optional[QPixmap],
                     frame: tuple) -> None:
        self._accent = accent or "#4a8fe7"
        self._species = species
        self._art = art if art is not None and not art.isNull() else None
        self._frame = tuple(frame)
        self.update()

    def frame(self) -> tuple:
        return self._frame

    def has_art(self) -> bool:
        return self._art is not None

    def set_draggable(self, value: bool) -> None:
        self._draggable = bool(value)
        self._drag_from = None
        self.setCursor(Qt.OpenHandCursor if value else Qt.ArrowCursor)
        self.setToolTip("Drag to move" if value else "")
        self.setAccessibleDescription(self.KEYS_HINT if value else "")
        self.setFocusPolicy(Qt.StrongFocus if value else Qt.NoFocus)

    def focus_shape(self):
        return QRectF(0, 0, self._d, self._d), self._d / 2.0

    def is_draggable(self) -> bool:
        return self._draggable

    def _style(self):
        from utils.strips import tokens as strip_tokens
        return strip_tokens.style_for(self._style_name)

    def inner_diameter(self) -> float:
        """The circle the render is framed in, in this widget's pixels."""
        style = self._style()
        k = self._d / style.portrait
        return (style.portrait - 2 * style.portrait_border) * k

    def mousePressEvent(self, e) -> None:
        if self._draggable and e.button() == Qt.LeftButton:
            self._drag_from = e.position()
            self._drag_initial = self._frame
            self.setCursor(Qt.ClosedHandCursor)
            e.accept()
            return
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e) -> None:
        if self._drag_from is None:
            super().mouseMoveEvent(e)
            return
        self.framing_dragged.emit(*self._moved(self._drag_initial,
                                               e.position() - self._drag_from))
        e.accept()

    def _moved(self, frame: tuple, delta: QPointF) -> tuple[float, float]:
        """The offsets that put the picture `delta` disc pixels from where
        `frame` has it. The badge paints rotate-then-offset, the offset
        scaled by the zoom: undo both so the portrait follows."""
        zoom, off_x, off_y, rotate = frame
        angle = math.radians(-rotate)
        dx = delta.x() * math.cos(angle) - delta.y() * math.sin(angle)
        dy = delta.x() * math.sin(angle) + delta.y() * math.cos(angle)
        scale = self.inner_diameter() * max(zoom, 0.01)
        return off_x + dx / scale, off_y + dy / scale

    def keyPressEvent(self, e) -> None:
        step = {Qt.Key_Left: (-1, 0), Qt.Key_Right: (1, 0),
                Qt.Key_Up: (0, -1), Qt.Key_Down: (0, 1)}.get(e.key())
        if not self._draggable or step is None or self._drag_from is not None:
            super().keyPressEvent(e)
            return
        tk.FocusRing.keyboard_used()
        n = self.NUDGE_FAR if e.modifiers() & Qt.ShiftModifier else self.NUDGE
        self.framing_dragged.emit(*self._moved(self._frame, QPointF(step[0] * n, step[1] * n)))
        self.drag_finished.emit()
        e.accept()

    def mouseReleaseEvent(self, e) -> None:
        if self._drag_from is not None and e.button() == Qt.LeftButton:
            self._drag_from = None
            self.setCursor(Qt.OpenHandCursor)
            self.drag_finished.emit()
            e.accept()
            return
        super().mouseReleaseEvent(e)

    def paintEvent(self, _e) -> None:
        from utils.strips import paint as strip_paint
        style = self._style()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        k = self._d / style.portrait
        p.scale(k, k)
        strip_paint.painter_for(style).portrait(
            p, QRectF(0, 0, style.portrait, style.portrait), self._accent, self._species,
            self._art, False, self._frame)
        p.end()
