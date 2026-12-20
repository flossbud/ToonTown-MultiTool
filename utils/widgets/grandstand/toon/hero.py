"""The toon hero banner (toon redesign handoff: "Hero banner";
demo-launcher.css .hero .copy .hi .plate .party .play .hl .crew*,
demo-dark.css .hero, demo-ui.css .play.busy).

228 high, radius 24, a 6 px lip in the game's colour. The game's art under
its two-stop scrim; "Welcome back," over a white plate with the main toon's
name (or "Ready to play?" with no main); the party line; the Play key
("Select a Toon", "Play N Toons", "Launching…"); the official launcher key
top right; and the crew, up to four of the picked toons, springing in and
out on the right.

Behaviour is HeroStage's and CrewLineup's; this changes painting, metrics
and motion.
"""
from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QPointF, QRect, QRectF, Qt
from PySide6.QtGui import (
    QColor, QFontMetricsF, QLinearGradient, QPainter, QPainterPath, QPixmap, QTextLayout,
)
from PySide6.QtWidgets import QLabel, QWidget

from utils.widget_text import plain_label
from utils import toonkit as tk
from utils.toon_silhouette import paint_race_silhouette
from utils.toonkit import tokens as T
from utils.widgets.grandstand.crew_lineup import CrewLineup
from utils.widgets.grandstand.hero_stage import HeroStage
from utils.widgets.grandstand.model import STAGE_POSE

HEIGHT = 228
LIP = 6
RADIUS = 24
COPY_LEFT = 26
COPY_W = 330
HI_PX = 19
PLATE_PX = 28
PARTY_PX = 12.5
PARTY_H = 34
PARTY_LINE = 17            # 12.5 px at line-height 1.36
GAP_PLATE = 5
GAP_PARTY = 13
GAP_PLAY = 10
GAP_BLOCKED = 12
BLOCKED_PX = 14
OFFICIAL_INSET = 14
CREW_LEFT = 330

GAME_SHORT = {"ttr": "TTR", "cc": "CC"}
GAME_NAME = {"ttr": "Toontown Rewritten", "cc": "Corporate Clash"}

# .hero.ttr and .hero.cc: the art, then the scrims over it.
TTR_SCRIM = ((0.0, T.rgba(0, 40, 116, 0.92)), (0.56, T.rgba(0, 62, 158, 0.55)),
             (1.0, T.rgba(0, 84, 184, 0.14)))
CC_WARM = ((0.0, T.rgba(242, 109, 33, 0.5)), (1.0, T.rgba(150, 55, 12, 0.55)))
CC_SCRIM = ((0.0, T.rgba(58, 30, 14, 0.9)), (0.56, T.rgba(58, 30, 14, 0.5)),
            (1.0, T.rgba(58, 30, 14, 0.24)))

# The crew (.crew-toon, .crew-toon.bust, .crew-cameo, .crew-ph).
SLOTS = {1: [150], 2: [236, 76], 3: [288, 160, 32], 4: [318, 212, 106, 0]}
ROT = [-3, 2, -2, 3]
Z = {0: 1, 1: 3, 2: 4, 3: 2}              # the middle toons stand in front
STANDING = (212, 300, -62)               # width, height, bottom
BUST = (196, 196, -14)
CAMEO = (164, 164, 26)
CAMEO_RIGHT = 16
PLACEHOLDER = (212, 96, 40)
PLACEHOLDER_D = 96
PLACEHOLDER_RING = 3
PLACEHOLDER_PX = 18
CAMEO_ART = 0.74
SHADOW_DY = 6
SHADOW = T.rgba(0, 0, 0, 0.26)
RING = T.rgba(255, 255, 255, 0.6)
ORIGIN_Y = 0.9                           # transform-origin: 50% 90%
OFF_DY = 40                              # .crew .off: translateY(40px) scale(.55)
OFF_SCALE = 0.55
MS_FADE = 220
MS_GONE = 320                            # a leaving toon is removed after this


def party_lines(text: str, font, width: float, max_lines: int = 2) -> list[str]:
    """`text` wrapped at `width` into at most `max_lines` lines, the last one
    elided when the rest does not fit (-webkit-line-clamp: 2)."""
    if not text or width <= 0:
        return [text] if text else []
    layout = QTextLayout(text, font)
    layout.beginLayout()
    spans = []
    while True:
        line = layout.createLine()
        if not line.isValid():
            break
        line.setLineWidth(width)
        spans.append((line.textStart(), line.textLength()))
    layout.endLayout()
    lines = [text[a:a + n].rstrip() for a, n in spans]
    if len(lines) > max_lines:
        rest = text[spans[max_lines - 1][0]:].strip()
        lines = lines[:max_lines - 1] + [
            QFontMetricsF(font).elidedText(rest, Qt.ElideRight, width)]
    return lines


class _PartyLine(QWidget):
    """The names of the picked toons (or the hint): two lines at most."""

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self._text = ""
        self._color = QColor("#ffffff")
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setFixedHeight(PARTY_H)

    def text(self) -> str:
        return self._text

    def setText(self, text: str) -> None:            # noqa: N802 (Qt naming)
        self._text = text or ""
        self.setAccessibleName(self._text)
        self.update()

    def lines(self) -> list[str]:
        return party_lines(self._text, tk.fonts.ui(PARTY_PX), self.width())

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.TextAntialiasing, True)
        for i, line in enumerate(self.lines()):
            tk.paint.text_line(p, QRectF(0, i * PARTY_LINE, self.width(), PARTY_LINE),
                               line, tk.fonts.ui(PARTY_PX), self._color, elide=False)
        p.end()


class ToonHeroStage(HeroStage):
    COPY_LEFT = COPY_LEFT
    COPY_W = COPY_W
    SHOWS_LAUNCHING = True
    LAUNCHING_LABEL = "Launching…"

    def __init__(self, parent: QWidget | None = None) -> None:
        self.lip = LIP
        self._ready = False
        super().__init__(parent)
        self._ready = True
        self.apply_theme(tk.base.app_is_dark())

    # ── pieces ──────────────────────────────────────────────────────────
    def _build_copy(self) -> None:
        self.greeting = QLabel("Welcome back,", self.copy)
        self.plate = tk.Plate("Ready to play?", px=PLATE_PX, tone="hero", parent=self.copy)
        self.plate.set_max_width(COPY_W)
        self.names = _PartyLine(self.copy)
        self.play_button = tk.SoftKey("Select a Toon", tone="play", size="play",
                                      icon="play", parent=self.copy)
        self.blocked_label = plain_label(parent=self.copy)
        self.blocked_label.setWordWrap(True)
        self.blocked_button = tk.SoftKey("", tone="hero", size="sheet", parent=self.copy)

    def _make_official_button(self):
        return tk.SoftKey("Official TTR launcher", tone="hero", size="launcher",
                          icon="external", parent=self)

    def _make_crew(self):
        return ToonCrewLineup(self)

    def _crew_rect(self) -> QRect:
        return QRect(CREW_LEFT, 0, max(0, self.width() - CREW_LEFT), self.face_h())

    def _play_label(self, n: int) -> str:
        if n == 0:
            return "Select a Toon"
        return "Play 1 Toon" if n == 1 else f"Play {n} Toons"

    def _hint(self) -> str:
        if self._accounts == 0:
            return f"Add a {GAME_NAME.get(self._game, 'game')} account to get started."
        if self._playing:
            n = self._playing
            return (f"{n} toon is" if n == 1 else f"{n} toons are") \
                + " playing."
        return "Choose one or more toons below."

    def face_h(self) -> int:
        return max(0, self.height() - LIP)

    # ── inbound ─────────────────────────────────────────────────────────
    def set_game(self, game: str) -> None:
        switched = getattr(self, "_shown_game", None) not in (None, game)
        self._shown_game = game
        super().set_game(game)
        if not self._party:
            self.set_party([])                       # the hint names the game
        if self._ready:
            self._place_official()
            if switched and self.plate.isVisible():
                self.plate.pop()                     # the deal pops the plate

    def set_party(self, names: list[str]) -> None:
        before = self.play_button.text() if self._ready else ""
        super().set_party(names)
        # .play.fx: the key pops when its words change.
        if before and self.play_button.text() != before:
            self.play_button.pop()

    def set_main(self, toon_name: str | None) -> None:
        before = self.plate.text()
        super().set_main(toon_name)
        self.greeting.setText("Welcome back,")
        self.plate.set_text(f"{self._main}!" if self._main else "Ready to play?")
        if self._ready and self.plate.text() != before and self.plate.isVisible():
            self.plate.pop()
        self._show_copy()

    def set_blocked(self, reason: str | None, action_text: str = "",
                    on_action=None) -> None:
        super().set_blocked(reason, action_text, on_action)
        self._show_copy()

    def _show_copy(self) -> None:
        blocked = self.is_blocked()
        self.greeting.setVisible(not blocked and self._main is not None)
        self.plate.setVisible(not blocked)
        if self._ready:
            self._place_copy()

    def greeting_text(self) -> str:
        if self._main:
            return f"{self.greeting.text()} {self.plate.text()}"
        return self.plate.text()

    # ── look ────────────────────────────────────────────────────────────
    def _restyle_play(self) -> None:
        self.play_button.set_busy(self.is_launching())
        if self._ready:
            self._place_copy()

    def apply_theme(self, is_dark: bool) -> None:
        self._is_dark = is_dark
        if not self._ready:
            return
        white = "#ffffff"
        hi = tk.fonts.display(HI_PX, 600)
        self.greeting.setStyleSheet(
            f"color: {white}; background: transparent; font-family: '{hi.family()}';"
            f" font-size: {hi.pixelSize()}px; font-weight: {hi.weight()};")
        blocked = tk.fonts.ui(BLOCKED_PX, 600)
        self.blocked_label.setStyleSheet(
            f"color: {white}; background: transparent; font-family: '{blocked.family()}';"
            f" font-size: {blocked.pixelSize()}px; font-weight: {blocked.weight()};")
        for w in (self.plate, self.play_button, self.official_button, self.blocked_button):
            w.apply_theme(is_dark)
        self.crew_area.apply_theme(is_dark)
        self._place_copy()
        self.update()

    # ── layout ──────────────────────────────────────────────────────────
    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self._ready:
            self._place_official()
            self._place_copy()

    def _place_official(self) -> None:
        key = self.official_button
        key.adjustSize()
        key.move(self.width() - key.width() - OFFICIAL_INSET, OFFICIAL_INSET)

    def _place_copy(self) -> None:
        """The copy column, centred in the face (justify-content: center)."""
        self.copy.setGeometry(COPY_LEFT, 0, COPY_W, self.face_h())
        rows = []                                       # (widget, gap, height)
        if self.is_blocked():
            self.blocked_label.setFixedWidth(COPY_W)
            rows.append((self.blocked_label, 0, self.blocked_label.heightForWidth(COPY_W)))
            if self.blocked_button.isVisibleTo(self):
                self.blocked_button.adjustSize()
                rows.append((self.blocked_button, GAP_BLOCKED, self.blocked_button.height()
                             - self.blocked_button.lip))
        else:
            if self._main is not None:
                hi_h = round(QFontMetricsF(tk.fonts.display(HI_PX, 600)).height())
                rows.append((self.greeting, 0, hi_h))
            box = self.plate.box_size()
            rows.append((self.plate, GAP_PLATE if rows else 0, round(box.height())))
            rows.append((self.names, GAP_PARTY, PARTY_H))
            self.play_button.adjustSize()
            rows.append((self.play_button, GAP_PLAY,
                         self.play_button.height() - self.play_button.lip))
        total = sum(gap + h for _w, gap, h in rows)
        y = (self.face_h() - total) / 2.0
        for widget, gap, h in rows:
            y += gap
            top = round(y)
            if widget is self.plate:
                origin = self.plate.box_origin()
                self.plate.adjustSize()
                self.plate.move(-origin.x(), top - origin.y())
            elif widget is self.greeting or widget is self.names:
                widget.setGeometry(0, top, COPY_W, h)
            else:
                widget.move(0, top)
            y += h

    # ── paint ───────────────────────────────────────────────────────────
    def lip_color(self) -> QColor:
        t = tk.tokens(self._is_dark)
        if self._is_dark:
            return t.lip
        return t.cc_lip if self._game == "cc" else t.ttr_lip

    def paintEvent(self, _event) -> None:
        t = tk.tokens(self._is_dark)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        face = QRectF(0, 0, self.width(), self.face_h())
        cc = self._game == "cc"
        tk.paint.slab(p, face, RADIUS, t.cc_banner if cc else t.ttr_banner,
                      lip=LIP, lip_color=self.lip_color())
        clip = QPainterPath()
        clip.addRoundedRect(face, RADIUS, RADIUS)
        p.setClipPath(clip)
        art = self._art.get(self._game)
        if art is not None and not art.isNull():
            # background-size: cover; centred (TTR) or from the bottom (CC).
            scale = max(face.width() / art.width(), face.height() / art.height())
            w, h = art.width() * scale, art.height() * scale
            x = (face.width() - w) / 2.0
            y = face.height() - h if cc else (face.height() - h) / 2.0
            p.drawPixmap(QRectF(x, y, w, h), art, QRectF(art.rect()))
        if cc:
            p.fillRect(face, self._gradient(face, CC_WARM, vertical=True))
        p.fillRect(face, self._gradient(face, CC_SCRIM if cc else TTR_SCRIM))
        p.end()

    @staticmethod
    def _gradient(rect: QRectF, stops, vertical: bool = False) -> QLinearGradient:
        end = QPointF(rect.left(), rect.bottom()) if vertical else QPointF(rect.right(), rect.top())
        g = QLinearGradient(rect.topLeft(), end)
        for pos, colour in stops:
            g.setColorAt(pos, colour)
        return g


class ToonCrewLineup(CrewLineup):
    """Up to four picked toons on the banner's right. A toon springs in
    (opacity 220 ms, transform 420 ms on the pop curve from 40 px down at
    55 %), slides when the party changes (320 ms), and springs out the same
    way; a pose change swaps the figure."""

    SLOTS = SLOTS
    ROT = ROT

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._fx: dict[int, dict] = {}
        self._leaving: list = []
        self._shadows: dict = {}

    def _read_render(self, slot) -> Optional[QPixmap]:
        """The saved pose; the stage's pose stands in until it lands (as on
        the card), so a figure is not left blank by one missing file."""
        hit = super()._read_render(slot)
        if hit is None and slot.pose != STAGE_POSE and slot.treatment in ("bust", "standing") \
                and slot.dna and slot.toon_name:
            got = self._renders.pixmap_for(slot.game, slot.toon_name, STAGE_POSE)
            hit = got[0] if got else None
        return hit

    # ── motion ──────────────────────────────────────────────────────────
    @staticmethod
    def _art_key(o) -> tuple:
        return (o.treatment, o.pose, o.dna, o.game, o.toon_name, o.icon_stem, o.species)

    def set_entries(self, entries: list) -> None:
        entries = list(entries)[:4]
        old = {s.account_id: s for s in self._slots}
        wanted = {e.account_id: e for e in entries}
        swapped = {aid for aid, e in wanted.items()
                   if aid in old and self._art_key(old[aid]) != self._art_key(e)}
        if swapped:
            # The old figure drops out and a new one springs in.
            self._slots = [s for s in self._slots if s.account_id not in swapped]
        leaving = [s for aid, s in old.items() if aid not in wanted or aid in swapped]
        super().set_entries(entries)
        self._anim.stop()                     # the toon crew runs on its own clock
        for slot in leaving:
            self._leave(slot)
        for index, slot in enumerate(self._slots):
            fx = self._fx.get(id(slot))
            if fx is None:
                fx = {"a": 0.0, "op": 0.0, "right": slot.target_right, "rot": slot.rotation,
                      "z": Z.get(index, 1)}
                self._fx[id(slot)] = fx
                self._spring(slot, fx, 1.0)
            else:
                fx["z"] = Z.get(index, 1)
                self._run(slot, "right", tk.T.MS_CREW_SLIDE, T.ease_slide(), fx["right"],
                          slot.target_right)
                self._run(slot, "rot", tk.T.MS_CREW, T.ease_pop(), fx["rot"], slot.rotation)
        self.update()

    def _run(self, slot, key: str, ms: int, curve, start: float, end: float,
             on_done=None) -> None:
        fx = self._fx[id(slot)]

        def value(v: float, fx=fx, key=key) -> None:
            fx[key] = v
            self.update()

        tk.motion.run(self, f"{id(slot)}:{key}", ms, curve, value, start=start, end=end,
                      on_done=on_done)

    def _spring(self, slot, fx: dict, to: float, on_done=None) -> None:
        self._run(slot, "op", MS_FADE, T.ease_out(), fx["op"], to)
        self._run(slot, "a", tk.T.MS_CREW, T.ease_pop(), fx["a"], to, on_done=on_done)

    def _leave(self, slot) -> None:
        fx = self._fx.get(id(slot))
        if fx is None:
            return
        self._leaving.append(slot)
        for key in ("right", "rot"):
            tk.motion.stop(self, f"{id(slot)}:{key}")
        self._spring(slot, fx, 0.0)
        tk.motion.run(self, f"{id(slot)}:gone", MS_GONE, None, lambda _v: None,
                      on_done=lambda s=slot: self._gone(s))

    def _gone(self, slot) -> None:
        if slot in self._leaving:
            self._leaving.remove(slot)
        for key in ("a", "op", "right", "rot"):
            tk.motion.stop(self, f"{id(slot)}:{key}")
        if all(s is not slot for s in self._slots):
            self._fx.pop(id(slot), None)
        self.update()

    def settle(self) -> None:
        super().settle()
        tk.motion.stop(self)
        for slot in list(self._leaving):
            self._fx.pop(id(slot), None)
        self._leaving = []
        for index, slot in enumerate(self._slots):
            self._fx[id(slot)] = {"a": 1.0, "op": 1.0, "right": slot.target_right,
                                  "rot": slot.rotation, "z": Z.get(index, 1)}
        self.update()

    def figure(self, account_id: str) -> Optional[dict]:
        """A shown toon's current motion values (tests)."""
        slot = self.slot_for(account_id)
        return dict(self._fx[id(slot)]) if slot is not None and id(slot) in self._fx else None

    def leaving_count(self) -> int:
        return len(self._leaving)

    # ── paint ───────────────────────────────────────────────────────────
    def paintEvent(self, _event) -> None:
        if not self._slots and not self._leaving:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        # The banner's rounded right corners cut the crew too.
        hero_w = self.parentWidget().width() if self.parentWidget() is not None else self.width()
        clip = QPainterPath()
        clip.addRoundedRect(QRectF(-self.x(), 0, hero_w, self.height()), RADIUS, RADIUS)
        p.setClipPath(clip)
        for slot in self._leaving:
            self._paint_figure(p, slot)
        for slot in sorted(self._slots, key=lambda s: self._fx.get(id(s), {}).get("z", 1)):
            self._paint_figure(p, slot)
        p.end()

    @staticmethod
    def metrics(treatment: str) -> tuple:
        return {"standing": STANDING, "bust": BUST, "cameo": CAMEO}.get(treatment, PLACEHOLDER)

    def figure_box(self, slot) -> QRectF:
        """Where a toon stands at rest, before its tilt."""
        fx = self._fx.get(id(slot), {})
        w, h, bottom = self.metrics(slot.treatment)
        right = fx.get("right", slot.target_right)
        if slot.treatment == "cameo":
            right += CAMEO_RIGHT
        return QRectF(self.width() - right - w, self.height() - h - bottom, w, h)

    def _paint_figure(self, p: QPainter, slot) -> None:
        fx = self._fx.get(id(slot))
        if fx is None or fx["op"] <= 0.0:
            return
        box = self.figure_box(slot)
        a = fx["a"]
        origin = QPointF(box.center().x(), box.top() + box.height() * ORIGIN_Y)
        p.save()
        p.setOpacity(max(0.0, min(1.0, fx["op"])))
        p.translate(origin)
        p.translate(0, OFF_DY * (1.0 - a))
        scale = OFF_SCALE + (1.0 - OFF_SCALE) * a
        p.scale(scale, scale)
        p.rotate(fx["rot"])
        p.translate(-origin)
        if slot.treatment == "cameo":
            self._paint_cameo(p, box, slot)
        elif slot.treatment == "placeholder":
            self._paint_placeholder(p, box)
        else:
            pm = slot.pixmap
            if pm is not None and not pm.isNull():
                side = min(box.width(), box.height())        # object-fit: contain
                art = QRectF(box.center().x() - side / 2, box.center().y() - side / 2,
                             side, side)
                p.drawPixmap(art.translated(0, SHADOW_DY), self._shadow(pm, art.size()),
                             QRectF(0, 0, art.width() * self._dpr(), art.height() * self._dpr()))
                p.drawPixmap(art, pm, QRectF(pm.rect()))
            else:
                paint_race_silhouette(p, box.toAlignedRect(), slot.species, slot.accent)
        p.restore()

    def _dpr(self) -> float:
        return max(1.0, self.devicePixelRatioF())

    def _shadow(self, pm: QPixmap, size) -> QPixmap:
        """The figure's drop-shadow: its silhouette in SHADOW."""
        dpr = self._dpr()
        key = (pm.cacheKey(), round(size.width() * dpr), round(size.height() * dpr))
        hit = self._shadows.get(key)
        if hit is not None:
            return hit
        out = QPixmap(key[1], key[2])
        out.fill(Qt.transparent)
        q = QPainter(out)
        q.setRenderHint(QPainter.SmoothPixmapTransform, True)
        q.drawPixmap(out.rect(), pm, pm.rect())
        q.setCompositionMode(QPainter.CompositionMode_SourceIn)
        q.fillRect(out.rect(), SHADOW)
        q.end()
        if len(self._shadows) > 16:
            self._shadows.clear()
        self._shadows[key] = out
        return out

    def _paint_cameo(self, p: QPainter, box: QRectF, slot) -> None:
        p.setPen(Qt.NoPen)
        p.setBrush(SHADOW)
        p.drawEllipse(box.translated(0, SHADOW_DY))
        p.setBrush(QColor("#ffffff"))
        p.drawEllipse(box)
        inset = box.width() * (1.0 - CAMEO_ART) / 2.0
        inner = box.adjusted(inset, inset, -inset, -inset)
        if slot.pixmap is not None and not slot.pixmap.isNull():
            p.drawPixmap(inner, slot.pixmap, QRectF(slot.pixmap.rect()))
        else:
            paint_race_silhouette(p, inner.toAlignedRect(), slot.species, slot.accent)

    def _paint_placeholder(self, p: QPainter, box: QRectF) -> None:
        d = PLACEHOLDER_D
        ring = QRectF(box.center().x() - d / 2, box.bottom() - d, d, d)
        tk.paint.dashed_outline(p, ring, d / 2, RING, width=PLACEHOLDER_RING)
        tk.paint.text_line(p, ring, "?", tk.fonts.display(PLACEHOLDER_PX, 600),
                           QColor("#ffffff"), Qt.AlignCenter, elide=False)
