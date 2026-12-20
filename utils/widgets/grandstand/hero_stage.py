"""The hero stage (handoff §4.1b): greeting, launch party, and the one CTA.

Two modes. Normal greets the main toon and offers Play. Blocked replaces the
copy column with a credential reason and its action, and removes Play — when
nothing can launch, "Welcome back / PLAY 4 TOONS" is a lie (spec Q6).

The party count appears on the Play button and nowhere else. That is a design
contract, not a stylistic preference: pinned by test_the_count_appears_nowhere.
"""
from __future__ import annotations

from PySide6.QtCore import QRect, QRectF, Qt, Signal
from PySide6.QtGui import (
    QColor, QLinearGradient, QPainter, QPainterPath, QPixmap,
)
from PySide6.QtWidgets import (
    QFrame, QGraphicsDropShadowEffect, QPushButton, QVBoxLayout,
    QWidget,
)

from utils.widget_text import plain_label
from utils.asset_paths import asset_path
from utils.widgets.grandstand import palette as gp
from utils.widgets.grandstand.game_selector import ART

COPY_LEFT = 26
COPY_W = 340
PLAY_H = 46
HERO_RADIUS = 9

GAME_SHORT = {"ttr": "TTR", "cc": "CC"}


class HeroStage(QFrame):
    play_clicked = Signal()
    official_clicked = Signal()

    # Metrics and words a subclass may change (the classic values).
    COPY_LEFT = COPY_LEFT
    COPY_W = COPY_W
    # While a party launch is under way the toon look says so on Play and
    # takes Play away until it is done; the classic look keeps its label.
    SHOWS_LAUNCHING = False
    LAUNCHING_LABEL = "LAUNCHING…"

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("gs_hero")
        # A QFrame is a styled-background widget, so the app's global
        # `QWidget { background-color }` rule would paint a square block
        # under the rounded base — the page colour, or in light mode this
        # widget's own copy of the page gradient. paintEvent covers the whole
        # rounded outline itself; nothing may land outside it.
        self.setStyleSheet("#gs_hero { background: transparent; }")
        self._game = "ttr"
        self._is_dark = True
        self._main: str | None = None
        self._party: list[str] = []
        self._blocked: str | None = None
        self._launching = False
        self._accounts = 0
        self._playing = 0
        self._on_action = None
        self._art = {g: QPixmap(asset_path(ART[g])) for g in ("ttr", "cc")}

        self.copy = QWidget(self)
        self.copy.setObjectName("gs_hero_copy")
        self.copy.setStyleSheet(
            "#gs_hero_copy { background: transparent; }")
        self._build_copy()
        self.play_button.clicked.connect(self._on_play)
        self.blocked_label.setVisible(False)
        self.blocked_button.setVisible(False)
        self.blocked_button.clicked.connect(self._on_blocked_action)

        self.official_button = self._make_official_button()
        self.official_button.clicked.connect(self.official_clicked.emit)

        # The crew draws over the copy block when the window is narrow. It is
        # transparent to the mouse (CrewLineup sets that on itself), so Play
        # and the official-launcher link underneath still take the click.
        self.crew_area = self._make_crew()
        self.crew_area.raise_()

        self.set_game("ttr")
        self.set_party([])
        self.set_main(None)
        self.apply_theme(True)

    # ── pieces (a subclass's own look: grandstand/toon/hero.py) ────────────

    def _build_copy(self) -> None:
        """The copy column inside self.copy: greeting, names, play_button,
        blocked_label and blocked_button (the base wires their clicks)."""
        col = QVBoxLayout(self.copy)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(10)
        col.addStretch()

        self.greeting = plain_label(parent=self.copy)
        self.greeting.setWordWrap(True)
        col.addWidget(self.greeting)

        self.names = plain_label(parent=self.copy)
        self.names.setWordWrap(True)
        self.names.setFixedHeight(32)
        col.addWidget(self.names)

        self.play_button = QPushButton(self.copy)
        self.play_button.setFixedHeight(PLAY_H)
        self.play_button.setCursor(Qt.PointingHandCursor)
        col.addWidget(self.play_button, 0, Qt.AlignLeft)

        self.blocked_label = plain_label(parent=self.copy)
        self.blocked_label.setWordWrap(True)
        col.addWidget(self.blocked_label)

        self.blocked_button = QPushButton(self.copy)
        self.blocked_button.setFixedHeight(PLAY_H)
        self.blocked_button.setCursor(Qt.PointingHandCursor)
        col.addWidget(self.blocked_button, 0, Qt.AlignLeft)

        col.addStretch()

    def _make_official_button(self):
        button = QPushButton(self)
        button.setFixedHeight(28)
        button.setCursor(Qt.PointingHandCursor)
        return button

    def _make_crew(self):
        from utils.widgets.grandstand.crew_lineup import CrewLineup
        return CrewLineup(self, corner_radius=HERO_RADIUS)

    def _crew_rect(self) -> QRect:
        """The whole stage: CREW_SLOTS right-anchors up to four figures, and
        a narrower child clipped the leftmost one at its own edge."""
        return QRect(0, 0, self.width(), self.height())

    def _play_label(self, n: int) -> str:
        if n == 0:
            return "SELECT A TOON"
        if n == 1:
            return "PLAY 1 TOON"
        return f"PLAY {n} TOONS"

    # ── inbound ────────────────────────────────────────────────────────────

    def game(self) -> str:
        return self._game

    def set_game(self, game: str) -> None:
        if game not in ("ttr", "cc"):
            return
        self._game = game
        self.official_button.setText(f"Official {GAME_SHORT[game]} launcher")
        self.update()

    def set_main(self, toon_name: str | None) -> None:
        self._main = toon_name or None
        self.greeting.setText(
            f"Welcome back,\n{self._main}!" if self._main else "Welcome back!")

    def set_party(self, names: list[str]) -> None:
        self._party = list(names)
        n = len(self._party)
        self.names.setText(" · ".join(self._party) if n else self._hint())
        launching = self.SHOWS_LAUNCHING and self._launching
        self.play_button.setText(self.LAUNCHING_LABEL if launching
                                 else self._play_label(n))
        self.play_button.setEnabled(n > 0 and not launching)
        self._restyle_play()

    def set_roster_counts(self, accounts: int, playing: int) -> None:
        """How many accounts the game has and how many of them are playing:
        what the empty party's hint may speak of."""
        self._accounts, self._playing = int(accounts), int(playing)
        if not self._party:
            self.set_party([])

    def _hint(self) -> str:
        """The party line when nobody is picked."""
        return "Choose one or more toons below to build your launch party."

    def set_launching(self, value: bool) -> None:
        """A party launch is under way (some of it signing in or waiting
        its turn). Only a look with SHOWS_LAUNCHING shows it."""
        value = bool(value)
        if value != self._launching:
            self._launching = value
            if self.SHOWS_LAUNCHING:
                self.set_party(self._party)

    def is_launching(self) -> bool:
        return self.SHOWS_LAUNCHING and self._launching

    def set_lineup(self, entries: list) -> None:
        self.crew_area.set_entries(entries)

    def set_blocked(self, reason: str | None, action_text: str = "",
                    on_action=None) -> None:
        """Enter or leave blocked mode. `reason=None` restores normal mode."""
        self._blocked = reason or None
        self._on_action = on_action
        blocked = self._blocked is not None
        self.blocked_label.setText(self._blocked or "")
        self.blocked_label.setVisible(blocked)
        self.blocked_button.setText(action_text)
        self.blocked_button.setVisible(blocked and bool(action_text))
        self.greeting.setVisible(not blocked)
        self.names.setVisible(not blocked)
        self.play_button.setVisible(not blocked)
        self.official_button.setVisible(not blocked)
        self.official_button.setEnabled(not blocked)

    def is_blocked(self) -> bool:
        return self._blocked is not None

    # ── readouts (test surface) ────────────────────────────────────────────

    def greeting_text(self) -> str:
        return self.greeting.text().replace("\n", " ")

    def names_text(self) -> str:
        return self.names.text()

    def blocked_text(self) -> str:
        return self.blocked_label.text()

    def play_label(self) -> str:
        return self.play_button.text()

    def play_enabled(self) -> bool:
        return self.play_button.isEnabled()

    # ── internals ──────────────────────────────────────────────────────────

    def _on_play(self) -> None:
        if self.play_button.isEnabled():
            self.play_clicked.emit()

    def _on_blocked_action(self) -> None:
        if callable(self._on_action):
            self._on_action()

    def apply_theme(self, is_dark: bool) -> None:
        self._is_dark = is_dark
        ink = gp.hero_ink(is_dark)
        # Every label carries `background: transparent`: QLabel is styled-
        # background, so the app's global `QWidget { background-color }` rule
        # would otherwise paint each one as an opaque box over the hero art
        # (the copy container's rule does not reach its children).
        self.greeting.setStyleSheet(
            f"color: {ink['greeting'].name()}; font-family: 'Fredoka';"
            " font-size: 29px; font-weight: 700; background: transparent;")
        self.names.setStyleSheet(
            f"color: {ink['names'].name(QColor.HexArgb)}; font-size: 12px;"
            " background: transparent;")
        self.blocked_label.setStyleSheet(
            f"color: {ink['blocked'].name()}; font-size: 14px;"
            " font-weight: 600; background: transparent;")
        g = gp.hero_ghost_button(is_dark)
        ghost = (f" background: {g['bg'].name(QColor.HexArgb)};"
                 f" color: {g['ink'].name()};"
                 f" border: 1px solid {g['border'].name(QColor.HexArgb)};")
        self.blocked_button.setStyleSheet(
            "QPushButton {" + ghost + " border-radius: 8px; padding: 0 18px;"
            " font-size: 13px; font-weight: 700; }")
        self.official_button.setStyleSheet(
            "QPushButton {" + ghost + " border-radius: 14px; padding: 0 11px;"
            " font-size: 11px; font-weight: 500; }")
        self._restyle_play()
        self.update()

    def _restyle_play(self) -> None:
        d = gp.play_button(self.play_button.isEnabled(), self._is_dark)
        hover = gp.play_button(True, self._is_dark)["border"].name()
        self.play_button.setStyleSheet(
            "QPushButton {"
            f" background: {d['bg'].name(QColor.HexArgb)};"
            f" color: {d['ink'].name(QColor.HexArgb)};"
            f" border: 1px solid {d['border'].name(QColor.HexArgb)};"
            " border-radius: 8px; padding: 0 22px; font-size: 15px;"
            " font-weight: 800; letter-spacing: 0.9px; }"
            f"QPushButton:hover:enabled {{ background: {hover}; }}")
        # Qt stylesheets cannot express the design's `box-shadow: 0 3px 0`, so
        # the CTA's lift is a zero-blur drop shadow. Disabled loses it entirely
        # (handoff §4.1b).
        if d["shadow"] is None:
            self.play_button.setGraphicsEffect(None)
            return
        effect = QGraphicsDropShadowEffect(self.play_button)
        effect.setOffset(0, 3)
        effect.setBlurRadius(0)
        effect.setColor(d["shadow"])
        self.play_button.setGraphicsEffect(effect)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.copy.setGeometry(self.COPY_LEFT, 0, self.COPY_W, self.height())
        self.official_button.adjustSize()
        bw = self.official_button.width()
        self.official_button.move(self.width() - bw - 14, 14)
        self.crew_area.setGeometry(self._crew_rect())

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.save()
        # The art is a rectangle: clipping to the rounded outline is what
        # keeps the corners round once it is painted over the base.
        outline = QPainterPath()
        outline.addRoundedRect(r, HERO_RADIUS, HERO_RADIUS)
        p.setClipPath(outline)
        p.setPen(Qt.NoPen)
        p.setBrush(gp.hero_base(self._game, self._is_dark))
        p.drawRoundedRect(r, HERO_RADIUS, HERO_RADIUS)

        art = self._art.get(self._game)
        if art is not None and not art.isNull():
            scaled = art.scaled(self.size(), Qt.KeepAspectRatioByExpanding,
                                Qt.SmoothTransformation)
            y = self.height() - scaled.height() if self._game == "cc" else \
                (self.height() - scaled.height()) // 2
            p.drawPixmap(0, y, scaled)

        if self._game == "cc":
            # The Clash skyline is natively blue-teal. A top-to-bottom warm
            # layer goes on before the legibility scrim so the largest element
            # on screen still reads orange (handoff §4.1b).
            warm = QLinearGradient(0, 0, 0, self.height())
            top, bottom = gp.CC_WARM_SCRIM
            warm.setColorAt(0.0, top)
            warm.setColorAt(1.0, bottom)
            p.setBrush(warm)
            p.drawRoundedRect(r, HERO_RADIUS, HERO_RADIUS)

        grad = QLinearGradient(0, 0, self.width(), 0)
        for pos, colour in gp.hero_scrim(self._game, self._is_dark):
            grad.setColorAt(pos, colour)
        p.setBrush(grad)
        p.drawRoundedRect(r, HERO_RADIUS, HERO_RADIUS)
        p.restore()

        p.setBrush(Qt.NoBrush)
        p.setPen(Qt.PenStyle.SolidLine)
        p.end()
