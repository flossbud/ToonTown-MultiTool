"""One account's card on the shelf (handoff §4.1d; tall cards, 2026-12-06).

A tall card: the shelf sizes it to its own height (card_size_for), and every
rectangle on it comes from one pure function (card_layout). The top is the art
area, a rounded rectangle painted with THAT toon's saved backdrop and pattern
and the toon in its saved pose, cut by the area's bottom edge, so an
Appearance edit shows where toons are picked. Under it: the name, the user
name, a hairline and one footer line ("Played yesterday" left, "4 toons"
right; a live status takes the left side).

Four controls, each a distinct job: the party chip (top-right of the art)
adds the account to the launch party and then shows its place on stage, the
star (top-left) sets the game-wide main, the pencil (bottom-left of the art)
opens the appearance editor and the gear (bottom-right) opens account
settings. Pencil, gear and the state action, which sits between them, reveal
on hover *or focus* so they are keyboard-reachable.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QColor, QFontMetrics, QLinearGradient, QPainter, QPen, QPixmap,
)
from PySide6.QtWidgets import (
    QApplication, QFrame, QPushButton, QToolButton, QWidget,
)

from utils.widget_text import plain_label, qt_text
from utils.shared_widgets import PulsingDot
from utils.toon_renders import AWAITING_RENDER_TOOLTIP, PREVIOUS_LOOK_TOOLTIP, ToonRenders
from utils.toon_silhouette import paint_race_silhouette
from utils.error_summary import summarize_error
from utils import cc_race_assets
from utils.widgets.grandstand import palette as gp
from utils.widgets.grandstand.look_paint import ART_INSET as SPECIES_ART_INSET
from utils.widgets.grandstand.look_paint import paint_look_panel
from utils.widgets.grandstand.model import (
    FULL_BODY_POSES, PORTRAIT_RENDER, PORTRAIT_SPECIES, STAGE_POSE,
)

# A rejected sign-in (launchpad handoff, section 3).
FIX_LOGIN_TEXT = "Fix login"
FIX_PILL_H = 22

# The smallest card (the shelf's floor: below it the launch tab scrolls) is
# 164x216: the old fixed card's height, and wide enough for the longest
# state action ("Enter 2FA →") between the pencil and the gear. The width
# follows the height at the mockup's 196:356 up to CARD_MAX_W; past
# CARD_MAX_H the card stops growing.
CARD_W = 164
CARD_H = 216
CARD_ASPECT = 0.55
CARD_MAX_W = 248
CARD_MAX_H = 450
CARD_RADIUS = 16
# The account sheet's "Live preview · launcher card" (a 184 px column).
PREVIEW_CARD_H = 300

ART_INSET = 8              # the art area's margin inside the card
ART_RADIUS = 10            # CARD_RADIUS - ART_INSET: the corners run parallel
TEXT_BLOCK = 86            # name, user name, hairline and footer under the art
TEXT_X = 10
CHIP_INSET = 5             # chips' margin inside the art area
CHIP = 24                  # party chip, pencil, gear
STAR = 26
LANE_GAP = 4               # pencil | action | gear
ACTION_MAX_W = 104
ACTION_PAD = 4             # the action's own side padding (the style's is ~13)
NAME_H = 18
USER_H = 14
FOOTER_H = 14
COUNT_GAP = 8              # between the status and the toon count

PLACEHOLDER_D = 76
PLACEHOLDER_INITIAL_PX = 28
FOOTER_PX = 11

PENCIL_TOOLTIP = "Customize appearance"
GEAR_TOOLTIP = "Account settings"
PENCIL_NO_TOON_TOOLTIP = ""     # a dimmed pencil says nothing

# How a pose sits in the art area. Renders are square, with the head near the
# top. The square's side is the smaller of (art width x across) and (art
# height x down); it is centred across and its top sits `top` of its side
# from the art's top (negative: above it), so the head stays in view at any
# card size and the body runs past the art's bottom edge, which cuts it (a
# bust at the chest, a standing toon at the legs). Should the square ever be
# shorter than the art, it stands on the art's bottom edge instead. A `head` render is a head
# alone and a race icon is a head too: both are centred instead.
FIT_BUST = "bust"
FIT_FULL = "full"
FIT_HEAD = "head"
FIT_SPECIES = "species"
POSE_FIT = {
    # family: (across, down, top)
    FIT_BUST: (1.56, 1.20, 0.0),
    FIT_FULL: (1.50, 1.30, -0.02),
    FIT_HEAD: (1.00, 0.86, 0.0),
    FIT_SPECIES: (SPECIES_ART_INSET, SPECIES_ART_INSET, 0.0),
}
# Per-species nudges on top: (scale, shift down as a fraction of the side).
SPECIES_FIT: dict[str, tuple[float, float]] = {}
NEUTRAL_FIT = (1.0, 0.0)


def fit_family(pose: str, portrait_mode: str = PORTRAIT_RENDER) -> str:
    if portrait_mode == PORTRAIT_SPECIES:
        return FIT_SPECIES
    if pose in FULL_BODY_POSES:
        return FIT_FULL
    if pose == "head":
        return FIT_HEAD
    return FIT_BUST


def art_frame(art: QRect, pose: str, species: Optional[str] = None,
              portrait_mode: str = PORTRAIT_RENDER) -> QRectF:
    """The square a render (or a race icon) is drawn into for one art area.
    It may reach past the art area's edges: the painter clips it there."""
    family = fit_family(pose, portrait_mode)
    across, down, top = POSE_FIT[family]
    scale, shift = (NEUTRAL_FIT if family == FIT_SPECIES
                    else SPECIES_FIT.get((species or "").lower(), NEUTRAL_FIT))
    side = min(art.width() * across, art.height() * down) * scale
    left = art.x() + (art.width() - side) / 2.0
    if family in (FIT_HEAD, FIT_SPECIES):
        y = art.y() + (art.height() - side) / 2.0
    else:
        # Top-anchored, but never ending above the art's bottom edge: a
        # render's bust (or legs) stops at its own edge, and that edge must
        # not show inside the art area.
        y = max(art.y() + side * top, art.y() + art.height() - side)
    return QRectF(left, y + side * shift, side, side)


def card_size_for(height: int) -> QSize:
    """The card for a shelf row `height` tall: never below the old fixed card,
    never past CARD_MAX_H; the width follows at CARD_ASPECT."""
    h = max(CARD_H, min(int(height), CARD_MAX_H))
    w = max(CARD_W, min(round(h * CARD_ASPECT), CARD_MAX_W))
    return QSize(w, h)


@dataclass(frozen=True)
class CardLayout:
    """Every rectangle on a card of one size. Pure: no widget involved."""
    art: QRect
    star: QPoint
    ribbon: QPoint
    pencil: QPoint
    gear: QPoint
    action: QRect
    name: QRect
    user: QRect
    rule_y: int
    footer: QRect


def card_layout(w: int, h: int) -> CardLayout:
    art = QRect(ART_INSET, ART_INSET, w - 2 * ART_INSET, h - ART_INSET - TEXT_BLOCK)
    right = art.x() + art.width()
    bottom = art.y() + art.height()
    star = QPoint(art.x() + CHIP_INSET, art.y() + CHIP_INSET)
    ribbon = QPoint(right - CHIP_INSET - CHIP, art.y() + CHIP_INSET + (STAR - CHIP) // 2)
    pencil = QPoint(art.x() + CHIP_INSET, bottom - CHIP_INSET - CHIP)
    gear = QPoint(right - CHIP_INSET - CHIP, pencil.y())
    lane_left = pencil.x() + CHIP + LANE_GAP
    lane_w = gear.x() - LANE_GAP - lane_left
    action_w = max(0, min(lane_w, ACTION_MAX_W))
    action = QRect(lane_left + (lane_w - action_w) // 2, pencil.y(), action_w, CHIP)
    text_w = w - 2 * TEXT_X
    name = QRect(TEXT_X, bottom + 12, text_w, NAME_H)
    user = QRect(TEXT_X, name.y() + NAME_H + 1, text_w, USER_H)
    rule_y = user.y() + USER_H + 8
    footer = QRect(TEXT_X, rule_y + 8, text_w, FOOTER_H)
    return CardLayout(art, star, ribbon, pencil, gear, action, name, user,
                      rule_y, footer)

# state -> (action label, signal attribute, enabled). None means "no action".
ACTION_MAP = {
    "idle":       ("Launch", "launch_clicked", True),
    "logging_in": (None, None, False),
    "launching":  (None, None, False),
    "loading":    ("Quit", "quit_clicked", True),
    "queued":     ("Cancel", "cancel_clicked", True),
    "need_2fa":   ("Enter 2FA →", "enter_2fa_clicked", True),
    "running":    ("Quit", "quit_clicked", True),
    "failed":     ("Retry", "retry_clicked", True),
}

# States that need the user. Their action ignores both the hover-reveal rule
# and the checked-defers-to-Play rule (spec Q2, Q7).
URGENT_STATES = frozenset({"need_2fa", "failed"})

# States whose action is about an in-flight session, so party membership is
# irrelevant to it.
_SESSION_STATES = frozenset({"loading", "queued", "running"})


class _Chip(QToolButton):
    """A card control. Click never reaches the card body underneath.

    `on_hover` lets the card restyle this chip from the palette when the
    pointer crosses it — handoff §4.1d gives pencil and gear a brighter
    resting/hover pair, and `palette.control_chip` models exactly that.
    """

    def __init__(self, size: int, parent: QWidget, on_hover=None,
                 on_focus=None) -> None:
        super().__init__(parent)
        self.setFixedSize(size, size)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.TabFocus)
        self._on_hover = on_hover
        self._on_focus = on_focus
        self.hovered = False

    def enterEvent(self, event) -> None:
        self.hovered = True
        if self._on_hover is not None:
            self._on_hover()

    def leaveEvent(self, event) -> None:
        self.hovered = False
        if self._on_hover is not None:
            self._on_hover()

    def focusInEvent(self, event) -> None:
        if self._on_focus is not None:
            self._on_focus()
        super().focusInEvent(event)

    def focusOutEvent(self, event) -> None:
        if self._on_focus is not None:
            self._on_focus()
        super().focusOutEvent(event)

    def mousePressEvent(self, event) -> None:
        event.accept()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        event.accept()
        super().mouseReleaseEvent(event)


class _ActionButton(QPushButton):
    """The card's state action (Launch, Retry, Enter 2FA, Quit, Cancel).

    Keyboard-reachable like the pencil and gear: Tab lands on it and it tells
    the card when focus arrives or leaves, so the focus-within reveal keeps it
    on screen while it is the focused control. Return activates it as Space
    does — QPushButton only clicks on Return as a dialog default, and left
    alone the key would fall through to the card body, whose Return toggles
    selection instead.
    """

    def __init__(self, parent: QWidget, on_focus=None) -> None:
        super().__init__(parent)
        self.setFocusPolicy(Qt.TabFocus)
        self._on_focus = on_focus

    def focusInEvent(self, event) -> None:
        if self._on_focus is not None:
            self._on_focus()
        super().focusInEvent(event)

    def focusOutEvent(self, event) -> None:
        if self._on_focus is not None:
            self._on_focus()
        super().focusOutEvent(event)

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            self.click()
            event.accept()
            return
        super().keyPressEvent(event)


class RosterCard(QFrame):
    clicked = Signal(str)
    star_clicked = Signal(str)
    edit_clicked = Signal(str)
    gear_clicked = Signal(str)
    launch_clicked = Signal(str)
    cancel_clicked = Signal(str)
    quit_clicked = Signal(str)
    enter_2fa_clicked = Signal(str)
    retry_clicked = Signal(str)
    fix_login_clicked = Signal(str)

    # Footer metrics a subclass may change (the classic values).
    FOOTER_PX = FOOTER_PX
    FIX_PILL_H = FIX_PILL_H
    COUNT_GAP = COUNT_GAP
    DOT_LEAD = 14              # the running dot's room before the status
    DOT_SHIFT = -4             # PulsingDot's halo reaches left of its core

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedSize(CARD_W, CARD_H)
        # The card paints its own rounded wash. Without this the app's global
        # `QWidget { background-color }` rule fills the card's square first:
        # the app background showed in all four corners, and the translucent
        # wash was blended over it instead of over the chooser panel.
        self.setObjectName("gs_card")
        self.setStyleSheet("#gs_card { background: transparent; }")
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.PointingHandCursor)

        self._entry = None
        self._selected = False
        self._starred = False
        self._position: Optional[int] = None
        self._hover = False
        self._is_dark = True
        self._pixmap: Optional[QPixmap] = None
        self._state = "idle"
        self._message = ""
        # A fact about the running game for its footer, in the failed
        # footer's colour (a game that runs as administrator:
        # utils/elevation_offer.py). Shown only while running.
        self._notice = ""
        self._raw_error = ""

        self._species_art: Optional[QPixmap] = None
        self._renders = ToonRenders.instance()
        self._renders.render_landed.connect(self._on_render_landed)
        self._renders.set_promoted.connect(self._on_set_promoted)
        self._tier: Optional[str] = None

        self.ribbon = self._make_chip("ribbon", CHIP, on_focus=self._refresh_controls)
        self.ribbon.setObjectName("card_ribbon")
        self.ribbon.clicked.connect(self._emit_click)

        self.star = self._make_chip("star", STAR, on_focus=self._refresh_controls)
        self.star.setObjectName("card_star")
        self.star.clicked.connect(lambda: self._emit(self.star_clicked))

        self.pencil = self._make_chip("pencil", CHIP, on_hover=self._restyle,
                                      on_focus=self._refresh_controls)
        self.pencil.setObjectName("card_pencil")
        self.pencil.setText("✏")
        self.pencil.clicked.connect(lambda: self._emit(self.edit_clicked))

        self.gear = self._make_chip("gear", CHIP, on_hover=self._restyle,
                                    on_focus=self._refresh_controls)
        self.gear.setObjectName("card_gear")
        self.gear.setText("⚙")
        self.gear.setToolTip(qt_text(GEAR_TOOLTIP))
        self.pencil.setToolTip(qt_text(PENCIL_TOOLTIP))
        self.gear.clicked.connect(lambda: self._emit(self.gear_clicked))

        self.name = plain_label(parent=self)
        self.name.setObjectName("card_name")
        self.user = plain_label(parent=self)
        self.user.setObjectName("card_user")
        self.footer = plain_label(parent=self)
        self.footer.setObjectName("card_footer")
        # The footer's right half: how many toons the account has been seen
        # with. It gives way to a status that needs the whole line.
        self.count = plain_label(parent=self)
        self.count.setObjectName("card_count")
        self.count.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        # Takes the status line's place on a card whose sign-in was rejected.
        self.fix_pill = self._make_fix_pill()
        self.fix_pill.setObjectName("card_fix_login")
        self.fix_pill.setCursor(Qt.PointingHandCursor)
        self.fix_pill.setFixedHeight(self.FIX_PILL_H)
        self.fix_pill.adjustSize()
        self.fix_pill.hide()
        self.fix_pill.clicked.connect(lambda: self._emit(self.fix_login_clicked))
        # The size has to be set twice. The app stylesheet's `QWidget
        # { font-size: 12pt }` beats setFont() on any styled widget, so the
        # label's own stylesheet carries the 11px that is drawn; the QFont
        # carries the same 11px so the elision in _set_footer_text measures
        # the glyphs that are drawn rather than the 12pt it would inherit.
        footer_font = self.footer.font()
        footer_font.setPixelSize(self.FOOTER_PX)
        self.footer.setFont(footer_font)
        self.count.setFont(footer_font)

        self.action = self._make_action(on_focus=self._refresh_controls)
        self.action.setObjectName("card_action")
        # The action owns the lane between pencil and gear at the art's
        # bottom edge (card_layout), whether or not the two are showing.
        self.action.setCursor(Qt.PointingHandCursor)
        self.action.clicked.connect(self._on_action)
        self.action.setVisible(False)

        # PulsingDot's signature is (size, parent) and it setFixedSize's itself
        # to size+8 for the pulse halo — so pass the 6px dot handoff §4.1d asks
        # for and move it; setGeometry would be overridden by that fixed size.
        self.dot = PulsingDot(6, self)
        self.dot.setObjectName("card_running_dot")
        self.dot.setVisible(False)
        self._layout = self._card_layout(CARD_W, CARD_H)
        self._place()

        # Seed both stateful chips so a card reads correctly before the shelf
        # has told it anything. Must follow the labels: these setters restyle.
        self.ribbon.setText("+")
        self.star.setText("☆")

        self._set_controls_visible(False)
        self.apply_theme(True)

    # ── pieces (a subclass's own look: grandstand/toon/card.py) ─────────────

    def _make_chip(self, role: str, size: int, on_hover=None, on_focus=None):
        """One of the art's chips: "ribbon", "star", "pencil" or "gear"."""
        return _Chip(size, self, on_hover=on_hover, on_focus=on_focus)

    def _make_action(self, on_focus=None):
        return _ActionButton(self, on_focus=on_focus)

    def _make_fix_pill(self):
        return QPushButton(FIX_LOGIN_TEXT, self)

    def _card_layout(self, w: int, h: int) -> "CardLayout":
        return card_layout(w, h)

    # ── size ───────────────────────────────────────────────────────────────

    def set_card_size(self, size: QSize) -> None:
        """The shelf (or the account sheet's preview) decides the size; the
        card lays itself out for it."""
        if size != self.size():
            self.setFixedSize(size)
            self._place()

    def layout_rects(self) -> CardLayout:
        return self._layout

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._place()

    def _place(self) -> None:
        lay = self._card_layout(self.width(), self.height())
        self._layout = lay
        self.star.move(lay.star)
        self.ribbon.move(lay.ribbon)
        self.pencil.move(lay.pencil)
        self.gear.move(lay.gear)
        self.action.setGeometry(lay.action)
        self.name.setGeometry(lay.name)
        self.user.setGeometry(lay.user)
        self._set_identity_labels()
        self._apply_state()

    def _set_identity_labels(self) -> None:
        """Name and user name, elided to the card's width (QLabel would cut
        them mid-glyph). The full text is the label's tooltip when cut."""
        e = self._entry
        if e is None:
            return
        for label, text, px, bold in ((self.name, e.display_name, 13, True),
                                      (self.user, e.username, 10, False)):
            font = label.font()
            font.setPixelSize(px)
            font.setBold(bold)
            if not bold:
                font.setFamily("monospace")
            fitted = QFontMetrics(font).elidedText(text, Qt.ElideRight, label.width())
            label.setText(fitted)
            label.setToolTip(qt_text(text if fitted != text else ""))

    # ── inbound ────────────────────────────────────────────────────────────

    def entry(self):
        return self._entry

    def account_id(self) -> str:
        return self._entry.account_id if self._entry is not None else ""

    def set_entry(self, entry) -> None:
        self._entry = entry
        self._set_identity_labels()
        # A look is stored per toon. With no toon discovered there is nothing
        # for the pencil to open, and the card says why instead of going
        # quiet on a click.
        has_toon = entry.toon_name is not None
        self.pencil.setEnabled(has_toon)
        self.pencil.setToolTip(
            qt_text(PENCIL_TOOLTIP if has_toon else PENCIL_NO_TOON_TOOLTIP))
        self.pencil.setCursor(
            Qt.PointingHandCursor if has_toon else Qt.ArrowCursor)
        self._load_portrait()
        self._restyle()
        self.set_state(entry.state, entry.message, entry.raw_error)
        self.update()

    def set_identity_text(self, entry) -> None:
        """Text-only refresh: the two identity labels and the entry they came
        from, nothing else.

        set_entry() is the identity path — it re-reads the portrait (about
        four manifest reads through pixmap_for on a cold toon) and reparses
        five stylesheets. The account sheet's live preview runs on every
        keystroke, where only the label and the username can change, and
        neither touches the portrait, the accent or the state machine. The
        entry is stored so entry() keeps telling the truth.
        """
        self._entry = entry
        self._set_identity_labels()

    def set_selected(self, value: bool) -> None:
        self._selected = bool(value)
        self._restyle()
        self._apply_state()
        self.update()

    def is_selected(self) -> bool:
        return self._selected

    def set_position(self, position: Optional[int]) -> None:
        self._position = position
        self.ribbon.setText("+" if position is None else str(position))
        self._restyle()
        self.update()

    def set_starred(self, value: bool) -> None:
        self._starred = bool(value)
        self.star.setText("★" if self._starred else "☆")
        self._restyle()
        self.update()

    def is_starred(self) -> bool:
        return self._starred

    # ── readouts (test surface) ────────────────────────────────────────────

    def name_text(self) -> str:
        e = self._entry
        return e.display_name if e is not None else self.name.text()

    def user_text(self) -> str:
        e = self._entry
        return e.username if e is not None else self.user.text()

    def footer_text(self) -> str:
        return self.footer.text()

    def count_text(self) -> str:
        """The footer's right half as shown ('' when hidden or none)."""
        return self.count.text() if self.count.isVisibleTo(self) else ""

    def state(self) -> str:
        return self._state

    def raw_error(self) -> str:
        return self._raw_error

    def set_notice(self, text: str) -> None:
        if (text or "") != self._notice:
            self._notice = text or ""
            self._apply_state()

    def notice(self) -> str:
        return self._notice

    def _shows_notice(self) -> bool:
        return self._state == "running" and bool(self._notice)

    def set_state(self, state: str, message: str = "", raw: str = "") -> None:
        self._state = state if state in ACTION_MAP else "idle"
        self._message = message or ""
        self._raw_error = raw or message or ""
        self._apply_state()

    def action_label(self) -> str:
        return self.action.text()

    def action_visible(self) -> bool:
        return self.action.isVisibleTo(self)

    def dot_visible(self) -> bool:
        return self.dot.isVisibleTo(self)

    def ribbon_text(self) -> str:
        return self.ribbon.text()

    def requested_pose(self) -> str:
        """The pose the art area draws: the toon's saved pose."""
        e = self._entry
        return e.pose if e is not None and e.pose else STAGE_POSE

    def art_frame(self) -> QRectF:
        e = self._entry
        return art_frame(self._layout.art, self.requested_pose(),
                         e.species if e is not None else None,
                         e.portrait_mode if e is not None else PORTRAIT_RENDER)

    def controls_revealed(self) -> bool:
        return self.pencil.isVisibleTo(self)

    def portrait_pixmap(self) -> Optional[QPixmap]:
        return self._pixmap

    # ── portrait ───────────────────────────────────────────────────────────

    def _wants_render(self) -> bool:
        """Only a `render`-mode entry with a toon name draws a Rendition. A
        Corporate Clash account can carry a dna and still be `species` mode —
        `model.portrait_mode` decides, and `model.lineup_entries` branches on
        the same field, so the card and the hero agree by construction. No
        name, no read: the cache is keyed by toon name, and asking it about
        "" would be asking about nobody (mirrors card_preview_widget)."""
        e = self._entry
        return (e is not None and e.portrait_mode == PORTRAIT_RENDER
                and bool(e.dna) and bool(e.toon_name))

    def portrait_tier(self) -> Optional[str]:
        """`"current"`, `"previous"` (older outfit shown while a newer one
        downloads), `"candidate"` (the toon has no complete set; what has
        landed of its newest outfit), or None when nothing is drawn."""
        return self._tier

    def _read_portrait(self) -> Optional[tuple[QPixmap, str]]:
        """One sync read of this entry's render in its saved pose: (pixmap,
        tier) or None. While the saved pose has not landed the stage's pose
        stands in (asked for, so it lands too), so a card is not left blank
        by one missing file; the saved pose replaces it when it lands."""
        if not self._wants_render():
            return None
        e = self._entry
        pose = self.requested_pose()
        hit = self._renders.pixmap_for(e.game, e.toon_name, pose)
        if hit is None and pose != STAGE_POSE:
            hit = self._renders.pixmap_for(e.game, e.toon_name, STAGE_POSE)
        return hit

    def _show_portrait(self, hit: Optional[tuple[QPixmap, str]]) -> None:
        self._pixmap, self._tier = hit if hit is not None else (None, None)
        self.setToolTip(qt_text(self._portrait_tooltip()))

    def _portrait_tooltip(self) -> str:
        if self._tier == "previous":
            return PREVIOUS_LOOK_TOOLTIP
        e = self._entry
        if self._pixmap is None and self._wants_render() and e is not None \
                and self._renders.awaiting_render(e.game, e.toon_name):
            return AWAITING_RENDER_TOOLTIP.format(name=e.toon_name)
        return ""

    def _load_portrait(self) -> None:
        """Clear-or-replace: the set-entry and promotion path."""
        self._show_portrait(self._read_portrait())
        self._species_art = self._read_species_art()

    def _read_species_art(self) -> Optional[QPixmap]:
        """A species-mode (Corporate Clash) toon's race icon, as the
        Appearance editor draws it: the look's own icon choice before the
        species'."""
        e = self._entry
        if e is None or e.portrait_mode != PORTRAIT_SPECIES or e.toon_name is None:
            return None
        chosen = e.look.get("icon_stem") if isinstance(e.look, dict) else None
        stem = chosen if isinstance(chosen, str) and chosen else None
        if stem is None or cc_race_assets.load_race_pixmap(stem) is None:
            stem = cc_race_assets.asset_stem_for_species(e.species)
        return cc_race_assets.load_race_pixmap(stem) if stem else None

    def _on_render_landed(self, game: str, name: str, pose: str) -> None:
        # The facade is process-wide, so this fires for every card. Only a
        # landing of THIS card's pose for THIS toon is worth a repaint.
        # A landing never clears: it only ever adds a file, so a miss means
        # the file belongs to an outfit the store cannot serve yet and what
        # is showing is still exactly what the store would serve.
        e = self._entry
        if e is None or pose not in (self.requested_pose(), STAGE_POSE) \
                or game != e.game or name != (e.toon_name or ""):
            return
        hit = self._read_portrait()
        if hit is None:
            return
        self._show_portrait(hit)
        self.update()

    def _on_set_promoted(self, game: str, name: str) -> None:
        e = self._entry
        if e is None or game != e.game or name != (e.toon_name or ""):
            return
        self._load_portrait()
        self.update()

    # ── interaction ────────────────────────────────────────────────────────

    def _emit(self, signal) -> None:
        if self._entry is not None:
            signal.emit(self._entry.account_id)

    def _emit_click(self) -> None:
        self._emit(self.clicked)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.LeftButton and self.rect().contains(
                event.position().toPoint()):
            self._emit_click()
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key_Space, Qt.Key_Return, Qt.Key_Enter):
            self._emit_click()
            event.accept()
            return
        super().keyPressEvent(event)

    def enterEvent(self, event) -> None:
        self._hover = True
        self._refresh_controls()
        self.update()

    def leaveEvent(self, event) -> None:
        self._hover = False
        self._refresh_controls()
        self.update()

    def focusInEvent(self, event) -> None:
        self._refresh_controls()
        super().focusInEvent(event)

    def focusOutEvent(self, event) -> None:
        # Qt moves QApplication.focusWidget() before delivering FocusOut, so
        # _focus_within() already sees the new owner and can decide now.
        self._refresh_controls()
        super().focusOutEvent(event)

    def _focus_within(self) -> bool:
        """True when this card or any of its chips holds focus. Tabbing from
        the card to its own pencil must not read as leaving the card."""
        focused = QApplication.focusWidget()
        return focused is not None and (focused is self
                                        or self.isAncestorOf(focused))

    def _refresh_controls(self) -> None:
        self._set_controls_visible(self._hover or self._focus_within())

    def _set_controls_visible(self, value: bool) -> None:
        self.pencil.setVisible(value)
        self.gear.setVisible(value)
        self._apply_state()

    def _footer_for_state(self) -> str:
        if self._state == "failed":
            return summarize_error(self._message)
        if self._state == "queued" and self._message:
            return f"In queue · {self._message}"
        if self._state == "running":
            return self._notice or "Running"
        if self._state in ("logging_in", "launching", "loading"):
            return self._message or {"logging_in": "Logging in…",
                                     "launching": "Launching…",
                                     "loading": "Loading…"}[self._state]
        if self._state == "need_2fa":
            return "2FA required"
        e = self._entry
        if e is None:
            return ""
        # Idle: when the account was last played; today's footer when no toon
        # of it was ever stamped.
        return e.played or e.footer

    def _count_for_state(self) -> str:
        from utils.widgets.grandstand.model import toons_text
        e = self._entry
        return toons_text(e.toon_count) if e is not None else ""

    def _set_footer_text(self, text: str, full_text: Optional[str] = None,
                         width: Optional[int] = None) -> None:
        """Elide to `width` (the footer's own by default) and retain the full
        status as a tooltip. A narrow card cannot hold an arbitrary error
        summary, and QLabel would otherwise cut it mid-glyph."""
        font = self.footer.font()
        font.setPixelSize(self.FOOTER_PX)
        metrics = QFontMetrics(font)
        self.footer.setText(metrics.elidedText(
            text, Qt.ElideRight, self.footer.width() if width is None else width))
        tooltip = text if full_text is None else full_text
        self.footer.setToolTip(qt_text(tooltip if tooltip else ""))

    def _place_footer(self, text: str, full_text: str, fix: bool) -> None:
        """The footer line: the status (or the Fix login pill) on the left,
        the toon count on the right. The count stays beside the status while
        both fit; a status that needs the whole line takes it."""
        row = self._layout.footer
        font = self.footer.font()
        font.setPixelSize(self.FOOTER_PX)
        metrics = QFontMetrics(font)
        count = self._count_for_state()
        count_w = metrics.horizontalAdvance(count) if count else 0
        left = row.x()
        if self._state == "running":
            # PulsingDot pads the 6px core to a 14x14 halo; it leads the line.
            self.dot.move(left + self.DOT_SHIFT, row.y())
            left += self.DOT_LEAD
        if fix:
            self.fix_pill.move(row.x(), row.y() - (self.FIX_PILL_H - row.height()) // 2)
            status_w = self.fix_pill.width()
        else:
            status_w = metrics.horizontalAdvance(text)
        room = row.x() + row.width() - left
        show_count = bool(count) and status_w + self.COUNT_GAP + count_w <= room
        status_room = room - (count_w + self.COUNT_GAP if show_count else 0)
        self.footer.setGeometry(left, row.y(), max(0, status_room), row.height())
        self.count.setGeometry(row.x() + row.width() - count_w, row.y(),
                               count_w, row.height())
        self.count.setText(count)
        self.count.setVisible(show_count)
        self._set_footer_text(text, full_text)

    def shows_fix_login(self) -> bool:
        """A rejected sign-in, and nothing under way that outranks it."""
        entry = self._entry
        return bool(entry is not None and getattr(entry, "login_failed", False)
                    and self._state in ("idle", "failed"))

    def _should_show_action(self) -> bool:
        label, _, _ = ACTION_MAP[self._state]
        if label is None:
            return False
        if self.shows_fix_login():
            return False                     # retrying the same login is no fix
        if self._state in URGENT_STATES:
            return True                      # spec Q2: never hidden
        if self._state in _SESSION_STATES:
            return self._hover or self._focus_within()
        # idle: a checked card defers its Launch to Play (spec Q7)
        if self._selected:
            return False
        return self._hover or self._focus_within()

    def _apply_state(self) -> None:
        label, _, enabled = ACTION_MAP[self._state]
        self.action.setText(label or "")
        self.action.setEnabled(bool(enabled))
        self.action.setVisible(self._should_show_action())
        act = gp.card_action(
            self._state,
            self._entry.accent if self._entry is not None else gp.game_accent("ttr"),
            self._is_dark)
        self.action.setStyleSheet(
            "QPushButton {"
            f" background: {act['bg'].name()};"
            f" color: {act['ink'].name()};"
            " border: none; border-radius: 8px; font-size: 11px;"
            f" font-weight: 700; padding: 0 {ACTION_PAD}px; }}")
        running = self._state == "running"
        ink = gp.status_ink("failed" if self._shows_notice() else self._state, self._is_dark)
        self.footer.setStyleSheet(
            f"color: {ink['text'].name()}; font-size: {FOOTER_PX}px;"
            " background: transparent;")
        self.count.setStyleSheet(
            f"color: {gp.card_ink(self._selected, self._is_dark)['user'].name()};"
            f" font-size: {FOOTER_PX}px; background: transparent;")
        footer_text = self._footer_for_state()
        full_text = self._message if self._state == "failed" and self._message \
            else footer_text
        fix = self.shows_fix_login()
        self._place_footer(footer_text, full_text, fix)
        self.footer.setVisible(not fix)
        self.fix_pill.setVisible(fix)
        if fix:
            self.fix_pill.raise_()
        self.dot.set_color(ink["dot"].name(), pulse=running)
        self.dot.setVisible(running)
        self.update()

    def _on_action(self) -> None:
        _, signal_name, _ = ACTION_MAP[self._state]
        if signal_name and self._entry is not None:
            getattr(self, signal_name).emit(self._entry.account_id)

    # ── paint ──────────────────────────────────────────────────────────────

    def apply_theme(self, is_dark: bool) -> None:
        self._is_dark = is_dark
        self._restyle()
        self._apply_state()
        self.update()

    def _restyle(self) -> None:
        fix = gp.fix_login(self._is_dark)
        self.fix_pill.setStyleSheet(
            "QPushButton#card_fix_login {"
            f" background: {fix['pill_bg']}; border: 1px solid {fix['pill_border']};"
            f" border-radius: {FIX_PILL_H // 2}px; padding: 0 10px;"
            f" color: {fix['pill_text']}; font-size: 10.5px; font-weight: 700; }}"
            "QPushButton#card_fix_login:hover {"
            f" background: {fix['pill_bg_hover']}; }}")
        self.fix_pill.adjustSize()
        ink = gp.card_ink(self._selected, self._is_dark)
        self.name.setStyleSheet(
            f"color: {ink['name'].name()}; font-size: 13px; font-weight: 700;"
            " background: transparent;")
        self.user.setStyleSheet(
            f"color: {ink['user'].name()}; font-size: 10px;"
            " font-family: monospace; background: transparent;")
        # Every chip sits on the toon's own backdrop, which can be any colour,
        # so each carries its own glass (palette.art_chip). The party chip
        # turns blue when the card is on stage, the star's ink turns gold when
        # it marks the game-wide main, and pencil/gear brighten on hover.
        for btn, size in ((self.pencil, 13), (self.gear, 14)):
            chip = gp.art_chip(self._is_dark, hover=btn.hovered,
                               enabled=btn.isEnabled())
            btn.setStyleSheet(self._chip_qss(chip, size))
        self.star.setStyleSheet(self._chip_qss(
            gp.art_chip(self._is_dark, gold=self._starred), 14))
        if self._selected:
            rib = gp.ribbon(True, self._is_dark)
        else:
            rib = gp.art_chip(self._is_dark)
        self.ribbon.setStyleSheet(self._chip_qss(rib, 13))

    @staticmethod
    def _chip_qss(chip: dict, size: int) -> str:
        return ("QToolButton {"
                f" background: {chip['bg'].name(QColor.HexArgb)};"
                f" color: {chip['ink'].name(QColor.HexArgb)};"
                f" border: 1px solid {chip['border'].name(QColor.HexArgb)};"
                f" border-radius: 8px; font-size: {size}px; }}")

    def paintEvent(self, event) -> None:
        e = self._entry
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)

        if e is None:
            # No entry yet: there is no accent to wash with, so paint the plain
            # app surface rather than inventing a colour here.
            base = gp.panel(self._is_dark)
            p.setPen(Qt.NoPen)
            p.setBrush(base["bg"])
            p.drawRoundedRect(r, CARD_RADIUS, CARD_RADIUS)
            p.setBrush(Qt.NoBrush)
            p.setPen(base["border"])
            p.drawRoundedRect(r, CARD_RADIUS, CARD_RADIUS)
            p.end()
            return

        d = gp.card_surface(e.accent, self._selected, self._is_dark)
        # Handoff §4.1d is a 180° wash, not a flat fill: both stops are painted.
        wash = QLinearGradient(QPointF(r.left(), r.top()),
                               QPointF(r.left(), r.bottom()))
        wash.setColorAt(0.0, d["top"])
        wash.setColorAt(1.0, d["bot"])
        p.setPen(Qt.NoPen)
        p.setBrush(wash)
        p.drawRoundedRect(r, CARD_RADIUS, CARD_RADIUS)

        self._paint_art(p, e)

        lay = self._layout
        p.setPen(QPen(gp.card_ink(self._selected, self._is_dark)["rule"], 1))
        p.drawLine(QPointF(lay.footer.x(), lay.rule_y + 0.5),
                   QPointF(lay.footer.x() + lay.footer.width(), lay.rule_y + 0.5))

        p.setBrush(Qt.NoBrush)
        if self.shows_fix_login():
            p.setPen(QPen(gp.fix_login(self._is_dark)["card_border"], 1))
            p.drawRoundedRect(r, CARD_RADIUS, CARD_RADIUS)
        elif self._selected:
            # In the party: the blue outline, two pixels so it reads at a
            # glance across the row.
            p.setPen(QPen(d["border"], 2))
            p.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1),
                              CARD_RADIUS - 0.5, CARD_RADIUS - 0.5)
        else:
            p.setPen(QPen(d["border"], 1))
            p.drawRoundedRect(r, CARD_RADIUS, CARD_RADIUS)
        p.end()

    def _paint_art(self, p: QPainter, e) -> None:
        """The art area: the toon's backdrop and pattern, and the toon in its
        saved pose (or its race icon) cut by the area's bottom edge. An
        account with no toon gets a neutral area holding its placeholder."""
        art = QRectF(self._layout.art)
        if e.toon_name is None:
            paint_look_panel(p, art, ART_RADIUS, {},
                             fill_fallback=gp.card_art_empty(self._is_dark))
            self._paint_placeholder(p, self._layout.art, e)
            return
        fallback = gp.portrait_fallback(self._is_dark)
        if self._pixmap is not None and not self._pixmap.isNull():
            paint_look_panel(p, art, ART_RADIUS, e.look, fill_fallback=fallback,
                             art=self._pixmap, art_rect=self.art_frame())
            return
        if self._species_art is not None and not self._species_art.isNull():
            paint_look_panel(p, art, ART_RADIUS, e.look, fill_fallback=fallback,
                             art=self._species_art, art_rect=self.art_frame())
            return
        # A render-mode toon whose render has not landed (or a species with no
        # icon): the backdrop, and the species' silhouette as a ghost.
        paint_look_panel(p, art, ART_RADIUS, e.look, fill_fallback=fallback)
        box = self.art_frame().toAlignedRect().intersected(self._layout.art)
        ghost = gp.card_placeholder(self._is_dark)["initial"].name(QColor.HexArgb)
        if not paint_race_silhouette(p, box, e.species, ghost):
            self._paint_placeholder(p, self._layout.art, e)

    def _paint_placeholder(self, p: QPainter, box: QRect, e) -> None:
        """No render and no species to silhouette: an account nobody has
        played yet. The hero's empty slot is a dashed ring holding the
        account's initial; the card says the same thing at card size rather
        than leaving its art area blank."""
        ink = gp.card_placeholder(self._is_dark)
        ring = QRect(0, 0, PLACEHOLDER_D, PLACEHOLDER_D)
        ring.moveCenter(box.center())
        pen = QPen(ink["ring"])
        pen.setWidthF(1.5)
        pen.setStyle(Qt.DashLine)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(ring)
        font = p.font()
        font.setPixelSize(PLACEHOLDER_INITIAL_PX)
        font.setBold(True)
        p.setFont(font)
        p.setPen(ink["initial"])
        p.drawText(ring, Qt.AlignCenter, e.initial)
