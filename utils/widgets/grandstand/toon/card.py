"""The toon card (toon redesign handoff: "Toon card"; demo-launcher.css .cd
.art .st .rb .mini .go .nm .us .ft and demo-dark.css).

A tall key that fills the shelf: a 2 px edge, radius 20, padding 8, a 4 px
lip. The art window (radius 13) is the toon's backdrop and pattern with its
saved pose anchored at the bottom (104 % high, 8 % below the edge). The
star (top left) names the main toon; the badge (top right) is + or the
launch number. Name in Fredoka 15, username in mono 10.5, and a footer
behind a dashed rule. Hover or focus shows the pencil, the gear and the
Launch key. Picked: blue and pressed in. Running: a green dot, "Running",
and the key turns into a red Stop. A failed sign-in shows the reason in
the danger text; an account with no toon has a dashed art window with a
plus.

Behaviour, signals and states are RosterCard's.
"""
from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QPoint, QRect, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QWidget

from utils.widget_text import qt_text, tooltip_words
from utils import toonkit as tk
from utils.toon_silhouette import paint_race_silhouette
from utils.toonkit import tokens as T
from utils.widgets.grandstand.look_paint import paint_look_panel
from utils.widgets.grandstand.model import PORTRAIT_RENDER
from utils.widgets.grandstand.toon import motion as fx
from utils.widgets.grandstand.roster_card import (
    ACTION_MAP, CardLayout, RosterCard, _ActionButton, _Chip,
    art_frame as classic_art_frame,
)

RADIUS = 20
BORDER = 2
LIP = 4
PICKED_DY = 3              # pressed in: down 3, the lip 1
PICKED_LIP = 1
PRESSED_DY = 2             # .cd:active
PAD = 8
PAD_BOTTOM = 9
ART_RADIUS = 13
CHIP = 26
CHIP_DROP = 2              # the chips' 0 2px 0 shadow
CHIP_INSET = 14            # star and badge, inside the edge
MINI_INSET = 6             # pencil, gear and the key, inside the art
MINI_RADIUS = 9
GO_SIDE = 38
TEXT_PAD = 4
NAME_PX = 15
USER_PX = 10.5
FOOT_PX = 11.5
NAME_H = 18
USER_H = 14
FOOT_H = 16
NAME_TOP = 8
USER_TOP = 2
FOOT_TOP = 7
FOOT_RULE_GAP = 6
HEAD_SCALE = 1.04          # the pose: 104 % of the art's height ...
HEAD_DROP = 0.08           # ... reaching 8 % below its bottom edge
PLACEHOLDER_PLUS = 20
PATTERN_OPACITY = 0.4      # .art .pat

STAR_OFF = QColor("#8fb4e3")
STAR_HOVER = QColor("#d99a00")
STAR_ON = QColor("#f5b300")
CHIP_SHADOW = T.rgba(0, 0, 0, 0.20)
PLAY_LIP = QColor("#b87f00")
PICKED_SUB = QColor("#e6f1ff")
PICKED_RULE = T.rgba(255, 255, 255, 0.40)
PICKED_RUN = QColor("#d6ffe0")
PICKED_BAD = QColor("#ffd9d9")
RUN_DOT = QColor("#22b455")

# The toon look names the running toon's key Stop (the handoff); the rest
# keep the app's words.
LABELS = {"running": "Stop", "loading": "Stop", "need_2fa": "Enter 2FA"}
# Hover hints, the reference's words (demo-launcher.js, the card).
STAR_HINT, STAR_MAIN_HINT = "Make main toon", "Current main toon"
STAR_NO_TOON_HINT = ""          # a dimmed star says nothing
CARD_HINT = "Add {name} to this launch"
CARD_PICKED_HINT = "In this launch, position {n}"
CARD_RUNNING_HINT = "{name} is playing"
GO_HINT, STOP_HINT = "Launch only {name}", "Close this toon’s game"
GO_PX = 13                 # the key's label, shrunk to GO_MIN_PX before eliding
GO_MIN_PX = 11
GO_TEXT_PAD = 1
# The key's tone per state: play (yellow), danger (red), warn (orange) or
# paper (white).
TONES = {"idle": "play", "running": "danger", "loading": "danger",
         "queued": "paper", "need_2fa": "warn", "failed": "warn"}

# hdBop (400 ms ease-out, about the art's bottom centre), numPop (360 ms on
# the pop curve) and starPop (420 ms ease-out).
MS_HEAD_BOP = T.MS_HEAD_BOP
MS_NUMBER = T.MS_NUMBER
MS_STAR = T.MS_STAR
HEAD_BOP = tk.motion.Keyframes([(0.0, dict(head_dy=0, head_sx=1, head_sy=1)),
                                (0.28, dict(head_dy=4, head_sx=1.08, head_sy=0.9)),
                                (0.60, dict(head_dy=-9, head_sx=0.95, head_sy=1.1)),
                                (1.0, dict(head_dy=0, head_sx=1, head_sy=1))])
NUM_POP = tk.motion.Keyframes([(0.0, dict(num_scale=0.5, num_rot=-18)),
                               (1.0, dict(num_scale=1, num_rot=0))])
STAR_POP = tk.motion.Keyframes([(0.0, dict(star_scale=1, star_rot=0)),
                                (0.40, dict(star_scale=1.5, star_rot=-18)),
                                (0.70, dict(star_scale=0.92, star_rot=6)),
                                (1.0, dict(star_scale=1, star_rot=0))])


def toon_card_layout(w: int, h: int, dy: int = 0) -> CardLayout:
    """Every rectangle on a toon card `w` x `h` (its lip included), pushed
    down `dy` when pressed in."""
    face_h = h - LIP
    inner = BORDER + PAD
    content_bottom = face_h - BORDER - PAD_BOTTOM + dy
    foot_y = content_bottom - FOOT_H
    rule_y = foot_y - FOOT_RULE_GAP - BORDER // 2
    user_y = foot_y - FOOT_RULE_GAP - BORDER - FOOT_TOP - USER_H
    name_y = user_y - USER_TOP - NAME_H
    art = QRect(inner, inner + dy, w - 2 * inner, max(0, name_y - NAME_TOP - inner - dy))
    star = QPoint(BORDER + CHIP_INSET, BORDER + CHIP_INSET + dy)
    ribbon = QPoint(w - BORDER - CHIP_INSET - CHIP, star.y())
    mini_y = art.bottom() + 1 - MINI_INSET - CHIP
    pencil = QPoint(art.x() + MINI_INSET, mini_y)
    gear = QPoint(art.right() + 1 - MINI_INSET - CHIP, mini_y)
    action = QRect(art.x() + GO_SIDE, mini_y, max(0, art.width() - 2 * GO_SIDE), CHIP)
    text_x = BORDER + PAD + TEXT_PAD               # the content's 0 4 padding
    text_w = w - 2 * text_x
    name = QRect(text_x, name_y, text_w, NAME_H)
    user = QRect(text_x, user_y, text_w, USER_H)
    footer = QRect(text_x, foot_y, text_w, FOOT_H)
    return CardLayout(art, star, ribbon, pencil, gear, action, name, user,
                      rule_y, footer)


def _card_of(widget) -> Optional["ToonRosterCard"]:
    w = widget.parentWidget()
    return w if isinstance(w, ToonRosterCard) else None


class _Disc(_Chip):
    """The star (a white disc with a drop) or the launch badge (a white disc
    with the key edge, + or the number)."""

    def __init__(self, role: str, parent: QWidget, on_hover=None, on_focus=None):
        super().__init__(CHIP, parent, on_hover=on_hover, on_focus=on_focus)
        self.role = role
        self.setFixedSize(CHIP, CHIP + CHIP_DROP)

    def enterEvent(self, e) -> None:
        super().enterEvent(e)
        self.update()

    def leaveEvent(self, e) -> None:
        super().leaveEvent(e)
        self.update()

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        self.paint_into(p)
        p.end()

    def paint_into(self, p: QPainter) -> None:
        """Paint the disc at the painter's origin; a pop can reach past its
        box when the card's motion layer paints it."""
        card = _card_of(self)
        if card is None:
            return
        t = card.t
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setPen(Qt.NoPen)
        disc = QRectF(0, 0, CHIP, CHIP)
        face = t.paper
        if self.role == "star":
            if not self.isEnabled():
                p.setOpacity(0.4)
            scale = 1.15 if self.hovered and self.isEnabled() else 1.0
            scale *= card.fx("star_scale", 1.0)
            p.translate(CHIP / 2, CHIP / 2)
            p.rotate(card.fx("star_rot", 0.0))
            p.scale(scale, scale)
            p.translate(-CHIP / 2, -CHIP / 2)
            p.setBrush(CHIP_SHADOW)
            p.drawEllipse(disc.translated(0, CHIP_DROP))
            p.setBrush(face)
            p.drawEllipse(disc)
            if card.is_starred():
                colour, icon = STAR_ON, "star"
            else:
                colour = STAR_HOVER if self.hovered and self.isEnabled() and not t.is_dark \
                    else (t.tx2 if t.is_dark else STAR_OFF)
                icon = "star_outline"
            tk.icons.paint(p, icon, QRectF(5, 5, 16, 16), colour)
        else:
            picked = card.is_selected()
            edge = QColor("#ffffff") if picked else (t.edge if t.is_dark else t.kbd)
            if picked:
                ink = QColor("#ffffff") if t.is_dark else t.sel
            else:
                ink = t.tx if t.is_dark else t.ktx
            scale = card.fx("num_scale", 1.0)
            p.translate(CHIP / 2, CHIP / 2)
            p.rotate(card.fx("num_rot", 0.0))
            p.scale(scale, scale)
            p.translate(-CHIP / 2, -CHIP / 2)
            p.setBrush(edge)
            p.drawEllipse(disc)
            p.setBrush(face)
            p.drawEllipse(disc.adjusted(BORDER, BORDER, -BORDER, -BORDER))
            if self.text() in ("", "+"):
                tk.icons.paint(p, "plus", QRectF(7, 7, 12, 12), ink)
            else:
                tk.paint.text_line(p, disc, self.text(), tk.fonts.display(14, 700), ink,
                                   Qt.AlignCenter, elide=False)


class _Mini(_Chip):
    """Pencil or gear: a 26 px white key, radius 9, on the art."""

    def __init__(self, role: str, parent: QWidget, on_hover=None, on_focus=None):
        super().__init__(CHIP, parent, on_hover=on_hover, on_focus=on_focus)
        self.role = role
        self.setFixedSize(CHIP, CHIP + CHIP_DROP)

    def paintEvent(self, _e) -> None:
        card = _card_of(self)
        if card is None:
            return
        t = card.t
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setPen(Qt.NoPen)
        if not self.isEnabled():
            p.setOpacity(0.4)
        face = QRectF(0, 0, CHIP, CHIP)
        tk.paint.slab(p, face, MINI_RADIUS, t.paper, lip=CHIP_DROP, lip_color=CHIP_SHADOW,
                      drop=1 if self.isDown() else 0)
        icon = "pencil" if self.role == "pencil" else "gear"
        ink = t.tx if t.is_dark else t.ktx
        tk.icons.paint(p, icon, QRectF(6, 6 + (1 if self.isDown() else 0), 14, 14), ink)
        p.end()


class _GoKey(_ActionButton):
    """The card's key: Launch (yellow), Stop (red), Retry / Enter 2FA
    (orange), Cancel (white). 26 high, radius 9, a 2 px lip."""

    def __init__(self, parent: QWidget, on_focus=None):
        super().__init__(parent, on_focus=on_focus)
        self.setCursor(Qt.PointingHandCursor)
        self._hover = False

    def enterEvent(self, e) -> None:
        self._hover = True
        self.update()
        super().enterEvent(e)

    def leaveEvent(self, e) -> None:
        self._hover = False
        self.update()
        super().leaveEvent(e)

    def tone(self) -> str:
        card = _card_of(self)
        return TONES.get(card.state() if card is not None else "idle", "paper")

    def colours(self) -> tuple:
        card = _card_of(self)
        t = card.t if card is not None else tk.tokens(False)
        tone = self.tone()
        if tone == "play":
            return (t.play_hover if self._hover else t.play), t.play_ink, PLAY_LIP
        if tone == "danger":
            return (t.danger_hover if self._hover else t.danger), t.danger_ink, t.danger_edge
        if tone == "warn":
            return (t.warn_hover if self._hover else t.warn), t.warn_ink, t.warn_edge
        return t.paper, (t.tx if t.is_dark else t.ktx), CHIP_SHADOW

    def sizeHint(self) -> QSize:
        return QSize(80, CHIP + CHIP_DROP)

    def label_font(self):
        """Fredoka 13, or smaller down to 11 when the label would not fit
        the narrowest card's lane."""
        room = self.width() - 2 * GO_TEXT_PAD
        px = GO_PX
        while px > GO_MIN_PX and tk.paint.text_width(self.text(), tk.fonts.display(px, 600)) > room:
            px -= 1
        return tk.fonts.display(px, 600)

    def paintEvent(self, _e) -> None:
        face, ink, lip = self.colours()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setPen(Qt.NoPen)
        if not self.isEnabled():
            p.setOpacity(T.DISABLED)
        down = 1 if self.isDown() else 0
        rect = QRectF(0, 0, self.width(), CHIP)
        tk.paint.slab(p, rect, MINI_RADIUS, face, lip=CHIP_DROP, lip_color=lip, drop=down)
        text_rect = rect.translated(0, down).adjusted(GO_TEXT_PAD, 0, -GO_TEXT_PAD, 0)
        tk.paint.text_line(p, text_rect, self.text(), self.label_font(), ink, Qt.AlignCenter)
        p.end()


class ToonRosterCard(RosterCard):
    FOOTER_PX = 12             # 11.5 at the kit's half-up rounding
    FIX_PILL_H = 22
    COUNT_GAP = 8
    DOT_LEAD = 12
    DOT_SHIFT = -4

    _fx_values: dict = {}

    def __init__(self, parent: QWidget | None = None) -> None:
        self._fx_values = {}
        self._pressed = False
        self._settled = False          # no motion before the first entry lands
        super().__init__(parent)
        self.setObjectName("gs_card")
        self.setStyleSheet("#gs_card { background: transparent; }")
        self.action.setFixedHeight(CHIP + CHIP_DROP)
        self.name.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.user.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.apply_theme(tk.base.app_is_dark())

    # ── the kit's view of the card ──────────────────────────────────────
    @property
    def t(self):
        return tk.tokens(self._is_dark)

    def focus_shape(self):
        return self.face_rect(), RADIUS

    def focusInEvent(self, event) -> None:
        super().focusInEvent(event)
        tk.FocusRing.focus_in(self, event.reason())

    def focusOutEvent(self, event) -> None:
        super().focusOutEvent(event)
        tk.FocusRing.focus_out(self)

    def keyPressEvent(self, event) -> None:
        tk.FocusRing.keyboard_used()
        super().keyPressEvent(event)

    def mousePressEvent(self, event) -> None:
        tk.FocusRing.pointer_used()
        if event.button() == Qt.LeftButton:
            self._set_pressed(True)
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        self._set_pressed(False)
        super().mouseReleaseEvent(event)

    def _set_pressed(self, value: bool) -> None:
        """.cd:active: the whole card goes down 2 and its lip to 2."""
        if value != self._pressed:
            self._pressed = value
            self._place()
            self.update()

    # ── motion hooks (the shelf and the card's own pops set these) ──────
    def fx(self, key: str, default: float) -> float:
        return self._fx_values.get(key, default)

    def set_fx(self, key: str, value: float) -> None:
        self._fx_values[key] = value
        self.update()
        for chip in (self.star, self.ribbon):
            chip.update()
        fx.refresh(self)

    def settle_fx(self) -> None:
        """Every move stopped: the head and the discs back at rest."""
        self._fx_values = {}
        self.update()

    def _track(self, key: str, ms: int, frames, curve) -> bool:
        def frame(_layer, values, _t):
            for k, v in values.items():
                self._fx_values[k] = v
            self.update()

        return fx.play(self, key, ms, frames, curve, frame)

    # ── motion (the shelf starts these; behaviour never waits on them) ──
    def play_pick(self, before) -> None:
        """cdIn or cdOut from `before` (the card a moment ago), with the
        badge's numPop and, on a pick, the head's hdBop."""
        if not fx.pick(self, self._selected, before, PICKED_DY):
            return
        self._track("num", MS_NUMBER, NUM_POP, T.ease_pop())
        if self._selected:
            self.head_bop()

    def head_bop(self) -> bool:
        return self._track("head", MS_HEAD_BOP, HEAD_BOP, T.ease_css_out())

    def star_pop(self) -> bool:
        return self._track("star", MS_STAR, STAR_POP, T.ease_css_out())

    def run_pop(self) -> bool:
        """.cd.run.fx: the toon just went in."""
        if not fx.key_pop(self, fx.MS_RUN_POP):
            return False
        self.head_bop()
        return True

    def set_entry(self, entry) -> None:
        super().set_entry(entry)
        self._settled = True
        self._name_chips()

    def set_position(self, position) -> None:
        super().set_position(position)
        self._name_chips()

    def set_starred(self, value: bool) -> None:
        super().set_starred(value)
        self._name_chips()

    def _name_chips(self) -> None:
        """The chips paint a glyph ("★", "+", "2", a pencil); a screen reader
        is told what each one is for."""
        self.star.setAccessibleName("Main toon" if self._starred else "Make main toon")
        self.ribbon.setAccessibleName("Pick" if self._position is None
                                      else f"Number {self._position} in the launch")
        for chip in (self.pencil, self.gear):
            chip.setAccessibleName(tooltip_words(chip))
        self._hints()

    def _has_toon(self) -> bool:
        return self._entry is not None and self._entry.toon_name is not None

    def card_hint(self) -> str:
        """The card's hover hint: what a click on it does."""
        name = self.name_text()
        if self._state == "running":
            return CARD_RUNNING_HINT.format(name=name)
        if self._selected and self._position is not None:
            return CARD_PICKED_HINT.format(n=self._position)
        return CARD_HINT.format(name=name)

    def _hints(self) -> None:
        """Hover hints for the card, its star and its key (the hint key in
        the title band turns them all off). A tooltip never names a piece:
        each keeps the accessible name it was given. With no toon yet, the
        star has nothing to name and waits, as the pencil does, unless the
        account is already the main one and can be let go."""
        can_star = self._has_toon() or self._starred
        self.star.setEnabled(can_star)
        self.star.setToolTip(qt_text(STAR_MAIN_HINT if self._starred
                             else STAR_HINT if can_star else STAR_NO_TOON_HINT))
        label = self.action.text()
        self.action.setToolTip(qt_text(STOP_HINT if label == "Stop"
                               else GO_HINT.format(name=self.name_text()) if label == "Launch"
                               else ""))
        self.setToolTip(qt_text(self._portrait_tooltip()))

    def _portrait_tooltip(self) -> str:
        """The card's hint, and under it what the portrait is waiting on."""
        status = super()._portrait_tooltip()
        hint = self.card_hint() if self._entry is not None else ""
        return "\n".join(t for t in (hint, status) if t)

    def set_state(self, state: str, message: str = "", raw: str = "") -> None:
        was = self._state
        super().set_state(state, message, raw)
        if was != self._state:
            tk.a11y.refresh(self)
        if self._settled and was != "running" and self._state == "running":
            self.run_pop()

    # ── what a screen reader hears ──────────────────────────────────────
    # A toggle button named by its toon, checked when picked, busy while a
    # sign-in or a launch is under way; the account, its place in the launch
    # and the footer's words are the description. Its own keys (star,
    # pencil, gear, the action) are buttons of their own.
    a11y_role = tk.a11y.Role.Button
    _BUSY = frozenset({"logging_in", "launching", "queued", "loading"})

    def a11y_name(self) -> str:
        return self.name_text()

    def a11y_state(self, state) -> None:
        # Picked is said by the description ("number 2 in the launch"), not
        # as "On" / "Off".
        if self._state in self._BUSY:
            state.busy = True

    def event(self, e) -> bool:
        tk.a11y.on_event(self, e)   # not a ToonWidget: the same refresh, by hand
        return super().event(e)

    def a11y_description(self) -> str:
        parts = [self.user_text()]
        if self._selected and self._position is not None:
            parts.append(f"number {self._position} in the launch")
        parts.append(self.footer_text())
        return " · ".join(p for p in parts if p)

    def click(self) -> None:
        self._emit_click()

    # ── pieces ──────────────────────────────────────────────────────────
    def _make_chip(self, role: str, size: int, on_hover=None, on_focus=None):
        if role in ("star", "ribbon"):
            return _Disc(role, self, on_hover=on_hover, on_focus=on_focus)
        return _Mini(role, self, on_hover=on_hover, on_focus=on_focus)

    def _make_action(self, on_focus=None):
        return _GoKey(self, on_focus=on_focus)

    def press_dy(self) -> int:
        if self._selected:
            return PICKED_DY
        return PRESSED_DY if self._pressed else 0

    def _card_layout(self, w: int, h: int) -> CardLayout:
        return toon_card_layout(w, h, self.press_dy())

    def set_selected(self, value: bool) -> None:
        changed = bool(value) != self._selected
        super().set_selected(value)
        if changed:
            tk.a11y.refresh(self)
            self._place()
            self._hints()

    def face_rect(self) -> QRectF:
        return QRectF(0, self.press_dy(), self.width(), self.height() - LIP)

    def lip_height(self) -> int:
        if self._selected:
            return PICKED_LIP
        return LIP - PRESSED_DY if self._pressed else LIP

    # ── text ────────────────────────────────────────────────────────────
    def _set_identity_labels(self) -> None:
        e = self._entry
        if e is None:
            return
        for label, text, font in ((self.name, e.display_name, tk.fonts.display(NAME_PX, 600)),
                                  (self.user, e.username,
                                   tk.fonts.mono(USER_PX))):
            label.setFont(font)
            fitted = _elide(text, font, label.width())
            label.setText(fitted)
            label.setToolTip(qt_text(text if fitted != text else ""))
        self._hints()

    # ── colours ─────────────────────────────────────────────────────────
    def ink(self) -> dict:
        """Text colours for the card's state."""
        t = self.t
        if self._selected:
            return {"name": QColor("#ffffff"), "user": QColor("#ffffff"),
                    "foot": PICKED_SUB, "rule": PICKED_RULE, "run": PICKED_RUN,
                    "bad": PICKED_BAD if t.is_dark else QColor("#ffffff")}
        return {"name": t.tx, "user": t.tx2, "foot": t.tx2, "rule": t.ln,
                "run": t.ok_text, "bad": t.danger_text}

    def face_colours(self) -> tuple:
        """(face, edge, lip)."""
        t = self.t
        if self._selected:
            return t.sel, t.seld, t.seld
        if self.shows_fix_login():
            edge = t.danger_edge
        else:
            edge = t.kbd
        if self._hover and not (t.is_dark and self._state == "running"):
            face = t.key_hover if t.is_dark else t.paper
        else:
            face = t.kbg
        return face, edge, edge

    @staticmethod
    def _label_qss(font, colour: QColor) -> str:
        return (f"color: {T.css(colour)}; background: transparent;"
                f" font-family: '{font.family()}'; font-size: {font.pixelSize()}px;"
                f" font-weight: {font.weight()};")

    def _restyle(self) -> None:
        ink = self.ink()
        self.name.setStyleSheet(self._label_qss(tk.fonts.display(NAME_PX, 600), ink["name"]))
        self.user.setStyleSheet(self._label_qss(tk.fonts.mono(USER_PX), ink["user"]))
        t = self.t
        # A rejected sign-in: the card's edge and this pill are the danger
        # family, as the failed footer's text is.
        pill = tk.fonts.ui(11, 700)
        self.fix_pill.setStyleSheet(
            "QPushButton {"
            f" background: {T.css(t.danger)}; color: {T.css(t.danger_ink)};"
            f" border: 2px solid {T.css(t.danger_edge)};"
            f" border-radius: {self.FIX_PILL_H // 2}px; padding: 0 10px;"
            f" font-family: '{pill.family()}'; font-size: 11px; font-weight: 700; }}"
            f" QPushButton:hover {{ background: {T.css(t.danger_hover)}; }}")
        self.fix_pill.adjustSize()
        for chip in (self.star, self.ribbon, self.pencil, self.gear):
            chip.setStyleSheet("")
            chip.update()

    def _apply_state(self) -> None:
        label, _signal, enabled = ACTION_MAP[self._state]
        self.action.setText(LABELS.get(self._state, label or "") if label else "")
        self.action.setEnabled(bool(enabled))
        self.action.setVisible(self._should_show_action())
        self.action.update()
        self._hints()
        ink = self.ink()
        status = {"running": ink["run"], "failed": ink["bad"]}.get(self._state, ink["foot"])
        if self._shows_notice():
            status = ink["bad"]
        foot_font = tk.fonts.ui(FOOT_PX, 600)
        self.footer.setFont(foot_font)
        self.count.setFont(foot_font)
        self.footer.setStyleSheet(self._label_qss(foot_font, status))
        self.count.setStyleSheet(self._label_qss(foot_font, ink["foot"]))
        footer_text = self._footer_for_state()
        full_text = self._message if self._state == "failed" and self._message \
            else footer_text
        fix = self.shows_fix_login()
        self._place_footer(footer_text, full_text, fix)
        self.footer.setVisible(not fix)
        self.fix_pill.setVisible(fix)
        if fix:
            self.fix_pill.raise_()
        running = self._state == "running"
        self.dot.set_color((PICKED_RUN if self._selected else RUN_DOT).name(), pulse=running)
        self.dot.setVisible(running)
        # A running toon has no badge (it is not in a launch).
        self.ribbon.setVisible(not running)
        self.update()

    def apply_theme(self, is_dark: bool) -> None:
        self._is_dark = is_dark
        self._restyle()
        self._apply_state()
        self.update()

    # ── paint ───────────────────────────────────────────────────────────
    def art_frame(self) -> QRectF:
        """The square the saved pose is drawn into: 104 % of the art's
        height, centred, 8 % below the art's bottom edge."""
        art = QRectF(self._layout.art)
        side = art.height() * HEAD_SCALE
        return QRectF(art.center().x() - side / 2, art.bottom() + art.height() * HEAD_DROP - side,
                      side, side)

    def backdrop_fallback(self) -> QColor:
        """A look with no fill: 30 % of the toon's accent over white."""
        e = self._entry
        accent = QColor(getattr(e, "accent", None) or "#3399ff")
        return T.mix(QColor("#ffffff"), accent, 0.30)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        self.paint_body(p)
        p.end()

    def paint_body(self, p: QPainter) -> None:
        """The card without its child widgets, at the painter's origin (the
        motion layer paints it under a transform)."""
        e = self._entry
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        p.setPen(Qt.NoPen)
        face_c, edge, lip_c = self.face_colours()
        rect = self.face_rect()
        tk.paint.slab(p, rect, RADIUS, face_c, edge=edge, border=BORDER,
                      lip=self.lip_height(), lip_color=lip_c)
        if e is not None:
            self._paint_art(p, e)
            lay = self._layout
            ink = self.ink()
            tk.paint.dashed_rule(p, lay.footer.x(), lay.footer.right() + 1,
                                 lay.rule_y, ink["rule"], width=BORDER)

    def _paint_art(self, p: QPainter, e) -> None:
        t = self.t
        art = QRectF(self._layout.art)
        if e.toon_name is None:
            edge = t.edge if t.is_dark else t.kbd
            tk.paint.dashed_outline(p, art, ART_RADIUS, edge)
            c = art.center()
            half = PLACEHOLDER_PLUS / 2
            tk.icons.paint(p, "plus", QRectF(c.x() - half, c.y() - half, PLACEHOLDER_PLUS,
                                             PLACEHOLDER_PLUS), t.tx if t.is_dark else t.ktx)
            return
        fallback = self.backdrop_fallback()
        head = self.art_frame()
        hdy, hsx, hsy = self.fx("head_dy", 0.0), self.fx("head_sx", 1.0), self.fx("head_sy", 1.0)
        if hdy or hsx != 1.0 or hsy != 1.0:
            cx, bottom = head.center().x(), art.bottom()
            head = QRectF(cx - head.width() * hsx / 2,
                          bottom - (bottom - head.top()) * hsy + hdy,
                          head.width() * hsx, head.height() * hsy)
        if self._pixmap is not None and not self._pixmap.isNull():
            paint_look_panel(p, art, ART_RADIUS, e.look, fill_fallback=fallback,
                             art=self._pixmap, art_rect=head,
                             pattern_opacity=PATTERN_OPACITY)
            return
        if self._species_art is not None and not self._species_art.isNull():
            frame = classic_art_frame(self._layout.art, self.requested_pose(), e.species,
                                      getattr(e, "portrait_mode", PORTRAIT_RENDER))
            paint_look_panel(p, art, ART_RADIUS, e.look, fill_fallback=fallback,
                             art=self._species_art, art_rect=frame,
                             pattern_opacity=PATTERN_OPACITY)
            return
        paint_look_panel(p, art, ART_RADIUS, e.look, fill_fallback=fallback,
                         pattern_opacity=PATTERN_OPACITY)
        box = head.toAlignedRect().intersected(self._layout.art)
        ghost = T.with_alpha(t.tx if t.is_dark else t.ktx, 0.35)
        if not paint_race_silhouette(p, box, e.species, ghost.name(QColor.HexArgb)):
            c = art.center()
            half = PLACEHOLDER_PLUS / 2
            tk.icons.paint(p, "plus", QRectF(c.x() - half, c.y() - half, PLACEHOLDER_PLUS,
                                             PLACEHOLDER_PLUS), ghost)


def _elide(text: str, font, width: int) -> str:
    from PySide6.QtGui import QFontMetrics
    return QFontMetrics(font).elidedText(text, Qt.ElideRight, max(0, width))
