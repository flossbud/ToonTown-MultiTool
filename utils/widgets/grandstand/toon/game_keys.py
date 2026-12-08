"""The two game keys over the launcher (toon redesign handoff: "Game keys
(68 high, 2 columns, gap 10)"; demo-launcher.css .games .gm).

The active key is a white key with the sheet's 4 px lip, the other a chip on
the sheet. Logo 40, Fredoka 17 name, "4 accounts" / "No accounts" under it.
In dark the active key takes the key face, a 2 px #3399ff ring inside and
the dark lip. Same API as game_selector.GameSelector / GameCard.
"""
from __future__ import annotations

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPen, QPixmap
from PySide6.QtWidgets import QHBoxLayout, QWidget

from utils import toonkit as tk
from utils.asset_paths import asset_path
from utils.toonkit.base import device_ratio

GAMES = ("ttr", "cc")
NAME = {"ttr": "Toontown Rewritten", "cc": "Corporate Clash"}
LOGO = {"ttr": "ttr.png", "cc": "cc.png"}

FACE_H = 68
LIP = 4
HEIGHT = FACE_H + LIP
GAP = 10
RADIUS = 16
PAD_X = 18
LOGO_PX = 40
LOGO_GAP = 14
NAME_PX = 17
META_PX = 12
RING = QColor("#3399ff")          # the dark active key's inner ring
RING_W = 2


def meta_text(count: int) -> str:
    count = max(0, int(count))
    if count == 0:
        return "No accounts"
    return f"{count} account" if count == 1 else f"{count} accounts"


class ToonGameKey(tk.ToonWidget):
    """One game key. clicked(game) on a click, Space or Enter. A tab to a
    screen reader: the two keys switch the page below."""

    clicked = Signal(str)
    lip = LIP
    a11y_role = tk.a11y.Role.PageTab

    def a11y_state(self, state) -> None:
        state.selectable = True
        state.selected = self._active

    def click(self) -> None:
        self.clicked.emit(self._game)

    def __init__(self, game: str, parent: QWidget | None = None,
                 is_dark: bool | None = None) -> None:
        super().__init__(parent, is_dark=is_dark)
        self._game = game
        self._active = game == "ttr"
        self._count = 0
        self._hover = False
        self._logo = QPixmap(asset_path(LOGO[game]))
        self._logo_cache: tuple | None = None
        self.setFixedHeight(HEIGHT)
        self.setMinimumWidth(120)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAccessibleName(NAME[game])

    # ── the GameCard API ─────────────────────────────────────────────────
    def game(self) -> str:
        return self._game

    def name_text(self) -> str:
        return NAME[self._game]

    def meta_text(self) -> str:
        return meta_text(self._count)

    def set_count(self, n: int) -> None:
        self._count = max(0, int(n))
        self.setAccessibleDescription(self.meta_text())
        self.update()

    def is_active(self) -> bool:
        return self._active

    def set_active(self, value: bool) -> None:
        if bool(value) != self._active:
            self._active = bool(value)
            tk.a11y.state_changed(self, selected=True)
        self.update()

    # ── input ────────────────────────────────────────────────────────────
    def enterEvent(self, e) -> None:
        self._hover = True
        self.update()
        super().enterEvent(e)

    def leaveEvent(self, e) -> None:
        self._hover = False
        self.update()
        super().leaveEvent(e)

    def mouseReleaseEvent(self, e) -> None:
        if (e.button() == Qt.LeftButton
                and self.rect().contains(e.position().toPoint())):
            self.clicked.emit(self._game)
        super().mouseReleaseEvent(e)

    def keyPressEvent(self, e) -> None:
        if e.key() in (Qt.Key_Space, Qt.Key_Return, Qt.Key_Enter) and not e.modifiers():
            tk.FocusRing.keyboard_used()
            self.clicked.emit(self._game)
            return
        super().keyPressEvent(e)

    def focus_shape(self):
        return self.face_rect(), RADIUS

    # ── paint ────────────────────────────────────────────────────────────
    def face_rect(self) -> QRectF:
        b = self.box()
        return QRectF(b.x(), b.y(), b.width(), FACE_H)

    def colours(self) -> dict:
        """face, ink, meta ink, lip (None: no lip) and ring (None: none)."""
        t = self.t
        if self._active:
            if self.is_dark:
                return {"face": t.kbg, "ink": QColor("#ffffff"), "meta": t.tx2,
                        "lip": t.lip, "ring": RING}
            return {"face": t.paper, "ink": t.tx, "meta": t.tx2,
                    "lip": t.lip, "ring": None}
        face = t.chip_hover if self._hover else t.chip
        white = QColor("#ffffff")
        return {"face": face, "ink": white, "meta": white, "lip": None, "ring": None}

    def _logo_pixmap(self) -> QPixmap | None:
        if self._logo.isNull():
            return None
        dpr = device_ratio(self)
        if self._logo_cache is None or self._logo_cache[0] != dpr:
            side = round(LOGO_PX * dpr)
            pm = self._logo.scaled(side, side, Qt.KeepAspectRatio,
                                   Qt.SmoothTransformation)
            pm.setDevicePixelRatio(dpr)
            self._logo_cache = (dpr, pm)
        return self._logo_cache[1]

    def paintEvent(self, _e) -> None:
        c = self.colours()
        p = self.painter()
        face = self.face_rect()
        if c["lip"] is not None:
            tk.paint.slab(p, face, RADIUS, c["face"], lip=LIP, lip_color=c["lip"])
        else:
            tk.paint.fill(p, face, RADIUS, c["face"])
        if c["ring"] is not None:
            inner = face.adjusted(RING_W / 2, RING_W / 2, -RING_W / 2, -RING_W / 2)
            p.setPen(QPen(c["ring"], RING_W))
            p.setBrush(Qt.NoBrush)
            p.drawPath(tk.paint.shape(inner, RADIUS - RING_W / 2))
            p.setPen(Qt.NoPen)
        x = face.x() + PAD_X
        logo = self._logo_pixmap()
        if logo is not None:
            w = logo.width() / logo.devicePixelRatio()
            h = logo.height() / logo.devicePixelRatio()
            p.drawPixmap(QRectF(x + (LOGO_PX - w) / 2, face.center().y() - h / 2, w, h),
                         logo, QRectF(logo.rect()))
        x += LOGO_PX + LOGO_GAP
        name_font = tk.fonts.display(NAME_PX, 600)
        meta_font = tk.fonts.ui(META_PX, 600)
        name_h = round(NAME_PX * 1.2)
        meta_h = round(META_PX * 1.36)
        top = face.center().y() - (name_h + meta_h) / 2
        width = face.right() - PAD_X - x
        tk.paint.text_line(p, QRectF(x, top, width, name_h), NAME[self._game],
                           name_font, c["ink"])
        tk.paint.text_line(p, QRectF(x, top + name_h, width, meta_h), self.meta_text(),
                           meta_font, c["meta"])
        p.end()


class ToonGameKeys(QWidget):
    """Two keys side by side, 10 apart; exactly one is active. The
    GameSelector API: game_clicked, card(game), active(), set_active(),
    set_counts(), apply_theme()."""

    game_clicked = Signal(str)

    def __init__(self, parent: QWidget | None = None,
                 is_dark: bool | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("gs_game_keys")
        self.setStyleSheet("#gs_game_keys { background: transparent; }")
        self.setFixedHeight(HEIGHT)
        self._active = "ttr"
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(GAP)
        self._keys: dict[str, ToonGameKey] = {}
        for game in GAMES:
            key = ToonGameKey(game, self, is_dark=is_dark)
            key.clicked.connect(self.game_clicked.emit)
            self._keys[game] = key
            row.addWidget(key, 1)
        self.set_active("ttr")

    def card(self, game: str) -> ToonGameKey:
        return self._keys[game]

    key = card

    def active(self) -> str:
        return self._active

    def set_active(self, game: str) -> None:
        if game not in self._keys:
            return
        self._active = game
        for name, key in self._keys.items():
            key.set_active(name == game)

    def set_counts(self, ttr: int, cc: int) -> None:
        self._keys["ttr"].set_count(ttr)
        self._keys["cc"].set_count(cc)

    def apply_theme(self, is_dark: bool) -> None:
        for key in self._keys.values():
            key.apply_theme(is_dark)
