"""Pieces the chooser and its setup steps share: the stage background, the
gold and ghost buttons, and the footer bar (README sections 3, 7, 8)."""
from __future__ import annotations

from PySide6.QtCore import QRectF, QSize, Qt
from PySide6.QtGui import QFontMetricsF, QImage, QLinearGradient, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QPushButton, QWidget

from utils.rollcall.paint import TextBlock
from utils.widgets.extras import paint as X

FOOTER_H = 68
FOCUS_PAD = 4           # room for the keyboard focus ring around a button


# ── The stage ──────────────────────────────────────────────────────────────

_stage_cache: dict[tuple, QPixmap] = {}


def stage_pixmap(width: int, height: int, dpr: float, shade: tuple) -> QPixmap:
    """#1d4a7a, the stage pattern centred and scaled to cover, then a shade.
    shade = ("v", top_alpha, bottom_alpha) or ("h", left_alpha, right_alpha),
    in rgba(20,40,61,a)."""
    key = (width, height, round(dpr, 3), shade)
    cached = _stage_cache.get(key)
    if cached is not None:
        return cached
    pm = QPixmap(max(1, int(round(width * dpr))), max(1, int(round(height * dpr))))
    pm.setDevicePixelRatio(dpr)
    pm.fill(X.STAGE_BLUE)
    p = QPainter(pm)
    p.setRenderHint(QPainter.SmoothPixmapTransform, True)
    pattern = X.asset_image(X.extras_asset("stage-pattern.png"))
    if not pattern.isNull():
        scale = max(width / pattern.width(), height / pattern.height())
        w, h = pattern.width() * scale, pattern.height() * scale
        p.drawImage(QRectF((width - w) / 2, (height - h) / 2, w, h), pattern)
    kind, a0, a1 = shade
    grad = (QLinearGradient(0, 0, 0, height) if kind == "v"
            else QLinearGradient(0, 0, width, 0))
    grad.setColorAt(0.0, X.rgba(20, 40, 61, a0))
    grad.setColorAt(1.0, X.rgba(20, 40, 61, a1))
    p.fillRect(QRectF(0, 0, width, height), grad)
    p.end()
    if len(_stage_cache) > 8:
        _stage_cache.clear()
    _stage_cache[key] = pm
    return pm


_shadowed: dict[tuple, QImage] = {}


def toon_with_shadow(image: QImage, side: int, dpr: float) -> tuple[QImage, int]:
    """The toon fitted in a `side` square (contain, standing on the bottom),
    with its drop shadow 0 12px 12px black 40 %. Returns (image, pad): draw
    it at (x - pad, y - pad)."""
    from utils.rollcall.paint import blur_image
    key = (image.cacheKey(), side, round(dpr, 3))
    pad = 30
    if key in _shadowed:
        return _shadowed[key], pad
    s = int(round(side * dpr))
    pd = int(round(pad * dpr))
    toon = image.scaled(s, s, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    full = QSize(s + 2 * pd, s + 2 * pd)
    ox = pd + (s - toon.width()) // 2
    oy = pd + (s - toon.height())
    shadow = QImage(full, QImage.Format_ARGB32_Premultiplied)
    shadow.fill(Qt.transparent)
    p = QPainter(shadow)
    p.drawImage(ox, oy + int(round(12 * dpr)), toon)
    p.setCompositionMode(QPainter.CompositionMode_SourceIn)
    p.fillRect(shadow.rect(), X.rgba(0, 0, 0, 0.40))
    p.end()
    shadow = blur_image(shadow, 12 * dpr)
    out = QImage(full, QImage.Format_ARGB32_Premultiplied)
    out.fill(Qt.transparent)
    p = QPainter(out)
    p.drawImage(0, 0, shadow)
    p.drawImage(ox, oy, toon)
    p.end()
    out.setDevicePixelRatio(dpr)
    if len(_shadowed) > 6:
        _shadowed.clear()
    _shadowed[key] = out
    return out, pad


# ── Buttons ────────────────────────────────────────────────────────────────

class _Button(QPushButton):
    """A painted button with room around it for the keyboard focus ring."""

    H = 44.0
    PAD_X = 26.0

    def __init__(self, text: str, parent: QWidget | None = None):
        super().__init__(text, parent)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self._ring = False
        self.setAttribute(Qt.WA_Hover, True)
        self._sync_size()

    def font_for(self):
        raise NotImplementedError

    def label(self) -> str:
        return self.text()

    def _sync_size(self) -> None:
        fm = QFontMetricsF(self.font_for())
        w = fm.horizontalAdvance(self.label()) + 2 * self.PAD_X
        self.setFixedSize(int(round(w)) + 2 * FOCUS_PAD, int(self.H) + 3 + 2 * FOCUS_PAD)

    def setText(self, text: str) -> None:
        super().setText(text)
        self._sync_size()

    def focusInEvent(self, event) -> None:
        self._ring = event.reason() in (Qt.TabFocusReason, Qt.BacktabFocusReason,
                                        Qt.ShortcutFocusReason)
        super().focusInEvent(event)

    def focusOutEvent(self, event) -> None:
        self._ring = False
        super().focusOutEvent(event)

    def face(self) -> QRectF:
        r = QRectF(FOCUS_PAD, FOCUS_PAD, self.width() - 2 * FOCUS_PAD, self.H)
        return r.translated(0, 1) if self.isDown() else r

    def _paint_ring(self, p: QPainter, face: QRectF) -> None:
        if self._ring and self.hasFocus():
            p.setPen(QPen(X.FOCUS, 2.0))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(face.adjusted(-3, -3, 3, 3), 11, 11)


class GoldButton(_Button):
    """Continue / Next / Finish: fill #d4a017 (hover #e8c14d), 1 px #e8c14d,
    text #231a04 Inter 800 15 uppercase .06em, hard shadow 0 3px 0 black
    28 %, pressed moves down 1 px."""

    def font_for(self):
        return X.ui(15, 800, 15 * 0.06)

    def label(self) -> str:
        return self.text().upper()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        face = self.face()
        if not self.isDown():
            p.setPen(Qt.NoPen)
            p.setBrush(X.rgba(0, 0, 0, 0.28))
            p.drawRoundedRect(face.translated(0, 3), 8, 8)
        fill = X.GOLD_LIGHT if self.underMouse() else X.GOLD
        p.setBrush(fill)
        p.setPen(QPen(X.GOLD_LIGHT, 1.0))
        p.drawRoundedRect(face.adjusted(0.5, 0.5, -0.5, -0.5), 8, 8)
        p.setFont(self.font_for())
        p.setPen(X.GOLD_INK)
        p.drawText(face, int(Qt.AlignCenter), self.label())
        self._paint_ring(p, face)
        p.end()


class GhostButton(_Button):
    """Skip for now: h 44, padding 0 16, radius 8, 1 px border-light, Inter
    600 13 in text-secondary; hover white text on white 6 %."""

    PAD_X = 16.0

    def __init__(self, text: str, is_dark: bool, parent: QWidget | None = None):
        self._dark = bool(is_dark)
        super().__init__(text, parent)

    def set_dark(self, is_dark: bool) -> None:
        self._dark = bool(is_dark)
        self.update()

    def font_for(self):
        return X.ui(13, 600)

    def paintEvent(self, _event) -> None:
        th = X.theme(self._dark)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        face = self.face()
        hover = self.underMouse()
        p.setBrush(th["ghost_hover"] if hover else Qt.NoBrush)
        p.setPen(QPen(th["border_light"], 1.0))
        p.drawRoundedRect(face.adjusted(0.5, 0.5, -0.5, -0.5), 8, 8)
        p.setFont(self.font_for())
        p.setPen(th["text"] if hover else th["text2"])
        p.drawText(face, int(Qt.AlignCenter), self.text())
        self._paint_ring(p, face)
        p.end()


# ── The footer ─────────────────────────────────────────────────────────────

class FooterBar(QWidget):
    """68 px, --bg-deep, 1 px top border --border-muted, padding 0 16 0 20:
    a 16 px green gear and a sentence (the path in bold), then buttons."""

    def __init__(self, is_dark: bool, parent: QWidget | None = None):
        super().__init__(parent)
        self._dark = bool(is_dark)
        self._runs: list[tuple[str, bool]] = []
        self.buttons: list[QPushButton] = []
        self.setFixedHeight(FOOTER_H)

    def set_runs(self, runs: list[tuple[str, bool]]) -> None:
        self._runs = list(runs)
        self.setAccessibleDescription("".join(t for t, _ in runs))
        self.update()

    def text(self) -> str:
        return "".join(t for t, _ in self._runs)

    def add_button(self, button: QPushButton) -> None:
        button.setParent(self)
        self.buttons.append(button)
        self._place()

    def set_dark(self, is_dark: bool) -> None:
        self._dark = bool(is_dark)
        for b in self.buttons:
            if hasattr(b, "set_dark"):
                b.set_dark(is_dark)
        self.update()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._place()

    def _place(self) -> None:
        """Buttons from the right edge (16 px padding), 14 px apart; the
        sentence ends 14 px before the first of them."""
        face_right = self.width() - 16
        for b in reversed(self.buttons):
            face_w = b.width() - 2 * FOCUS_PAD
            b.move(face_right - face_w - FOCUS_PAD,
                   (FOOTER_H - int(_Button.H)) // 2 - FOCUS_PAD)
            face_right -= face_w + 14
        self._text_right = face_right

    def paintEvent(self, _event) -> None:
        th = X.theme(self._dark)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.fillRect(self.rect(), th["deep"])
        p.setPen(QPen(th["deep_border"], 1.0))
        p.drawLine(0, 0, self.width(), 0)
        X.paint_glyph(p, "gear", QRectF(20, (FOOTER_H - 16) / 2, 16, 16), X.GEAR_GREEN)
        right = getattr(self, "_text_right", self.width() - 160)
        width = max(60.0, right - (20 + 16 + 8))
        runs = [(t, X.ui(12.5, 600 if bold else 400), th["text"] if bold else th["text2"])
                for t, bold in self._runs]
        block = TextBlock(runs, X.ui(12.5), th["text2"], width, 12.5 * 1.4)
        block.draw(p, 20 + 16 + 8, (FOOTER_H - block.height) / 2)
        p.end()
