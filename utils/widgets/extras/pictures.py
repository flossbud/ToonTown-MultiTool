"""The speech bubble's picture, 124 px tall on #0b0d12 (README section 6).

Keep-alive, Click sync and Instant action play real footage (animated WebP
through QMovie, 504 x 248 at 12 fps). Arrange game windows, ToonHQ and TTR
Tracker are drawn loops, as in the design's index.html. A picture moves only
while its extra is on: off, it rests on its first frame, desaturated
(saturate .2, brightness .75); with reduced motion it rests on its first
frame in colour.
"""
from __future__ import annotations

from PySide6.QtCore import QElapsedTimer, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import (
    QColor, QImage, QImageReader, QLinearGradient, QMovie, QPainter, QPainterPath,
    QPen,
)
from PySide6.QtWidgets import QWidget

from utils import motion
from utils.rollcall.fonts import asset_path
from utils.widgets.extras import paint as X

HEIGHT = 124
RADIUS = 10.0
FPS_MS = 33


def previews_format() -> str:
    """What the footage plays through: 'webp' when Qt reads animated WebP
    here (the image-format plugin is present), else 'none' (the pictures
    rest on a drawn stand-in). The stamp's previews= field."""
    formats = {bytes(f).decode().lower() for f in QMovie.supportedFormats()}
    return "webp" if "webp" in formats else "none"


# ── Drawn pieces ───────────────────────────────────────────────────────────

def _ease(t: float) -> float:
    """CSS 'ease' between two keyframes, near enough: smoothstep."""
    t = max(0.0, min(1.0, t))
    return t * t * (3 - 2 * t)


def _keyframes(t: float, frames: list[tuple[float, float]]) -> float:
    """Value at loop fraction t from (fraction, value) keyframes."""
    if t <= frames[0][0]:
        return frames[0][1]
    for (f0, v0), (f1, v1) in zip(frames, frames[1:]):
        if t <= f1:
            if f1 == f0:
                return v1
            return v0 + (v1 - v0) * _ease((t - f0) / (f1 - f0))
    return frames[-1][1]


def game_window(p: QPainter, rect: QRectF, radius: float = 5.0, bust: str | None = None) -> None:
    """A sky-over-grass window, white border at 40 %, a toon bust standing
    in it (height = the window's, 20 % below its bottom edge)."""
    path = QPainterPath()
    path.addRoundedRect(rect, radius, radius)
    grad = QLinearGradient(rect.topLeft(), rect.bottomLeft())
    grad.setColorAt(0.0, QColor("#78bcff"))
    grad.setColorAt(0.62, QColor("#4a90dc"))
    grad.setColorAt(0.6201, QColor("#58b464"))
    grad.setColorAt(1.0, QColor("#3f9149"))
    p.save()
    p.fillPath(path, grad)
    if bust:
        img = X.asset_image(X.extras_asset(bust))
        if not img.isNull():
            p.setClipPath(path)
            side = rect.height()
            p.drawImage(QRectF(rect.center().x() - side / 2, rect.bottom() + 0.2 * side - side,
                               side, side), img)
            p.setClipping(False)
    p.setPen(QPen(X.rgba(255, 255, 255, 0.4), 1.0))
    p.setBrush(Qt.NoBrush)
    p.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), radius, radius)
    p.restore()


def draw_arrange(p: QPainter, area: QRectF, t: float) -> None:
    """One window, then two side by side, then four; a 6 s loop."""
    a = area.adjusted(18, 10, -18, -10)
    w, h = a.width(), a.height()
    aw = _keyframes(t, [(0, 1.0), (0.28, 1.0), (0.36, 0.49), (1.0, 0.49)])
    ah = _keyframes(t, [(0, 1.0), (0.62, 1.0), (0.70, 0.47), (1.0, 0.47)])
    b_op = _keyframes(t, [(0, 0.0), (0.28, 0.0), (0.36, 1.0), (1.0, 1.0)])
    bh = ah
    cd_op = _keyframes(t, [(0, 0.0), (0.62, 0.0), (0.70, 1.0), (1.0, 1.0)])
    game_window(p, QRectF(a.x(), a.y(), aw * w, ah * h), 4.0)
    if b_op > 0:
        p.save()
        p.setOpacity(b_op)
        game_window(p, QRectF(a.right() - 0.49 * w, a.y(), 0.49 * w, bh * h), 4.0)
        p.restore()
    if cd_op > 0:
        p.save()
        p.setOpacity(cd_op)
        game_window(p, QRectF(a.x(), a.bottom() - 0.47 * h, 0.49 * w, 0.47 * h), 4.0)
        game_window(p, QRectF(a.right() - 0.49 * w, a.bottom() - 0.47 * h, 0.49 * w, 0.47 * h), 4.0)
        p.restore()


_STRIP_SWATCHES = ("#3399ff", "#ff9500", "#d4548a", "#e8c14d")


def draw_site(p: QPainter, area: QRectF, t: float, emblem: str) -> None:
    """A game window with a strip along its top carrying the site's emblem;
    a small page drops down from it (4 s loop)."""
    win = area.adjusted(22, 10, -22, -10)
    game_window(p, win, 5.0, "bust-a.png")
    # The strip: four 9 px keyset squares and the 11 px emblem in a dark pill.
    pill_w = 3 + 4 * 9 + 4 * 3 + 11 + 3
    pill = QRectF(win.center().x() - pill_w / 2, win.y() + 7, pill_w, 17)
    p.save()
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setPen(Qt.NoPen)
    p.setBrush(X.rgba(10, 12, 18, 0.84))
    p.drawRoundedRect(pill, 5, 5)
    x = pill.x() + 3
    for c in _STRIP_SWATCHES:
        p.setBrush(QColor(c))
        p.drawRoundedRect(QRectF(x, pill.y() + 4, 9, 9), 2, 2)
        x += 12
    img = X.asset_image(asset_path(emblem))
    if not img.isNull():
        clip = QPainterPath()
        er = QRectF(x, pill.y() + 3, 11, 11)
        clip.addEllipse(er)
        p.setClipPath(clip)
        p.drawImage(er, img)
        p.setClipping(False)
    # The page: 0-12 % hidden 6 px up, 24-88 % shown, gone by 100 %.
    op = _keyframes(t, [(0, 0.0), (0.12, 0.0), (0.24, 1.0), (0.88, 1.0), (1.0, 0.0)])
    dy = _keyframes(t, [(0, -6.0), (0.12, -6.0), (0.24, 0.0), (1.0, 0.0)])
    if op > 0:
        page = QRectF(win.x() + 0.44 * win.width(), win.y() + 30 + dy,
                      0.44 * win.width(), 0.58 * win.height())
        p.setOpacity(op)
        p.setBrush(QColor("#f4f5f7"))
        p.setPen(QPen(QColor("#cfd3da"), 1.0))
        p.drawRoundedRect(page.adjusted(0.5, 0.5, -0.5, -0.5), 5, 5)
        p.setPen(Qt.NoPen)
        lx, lw = page.x() + 0.08 * page.width(), 0.84 * page.width()
        ly = page.y() + 0.16 * page.height()
        for i, c in enumerate(("#9aa2b1", "#c9ced8", "#c9ced8", "#c9ced8")):
            if ly + 9 * i + 3 > page.bottom() - 2:
                break
            p.setBrush(QColor(c))
            p.drawRoundedRect(QRectF(lx, ly + 9 * i, lw, 3), 2, 2)
    p.restore()


# ── The widget ─────────────────────────────────────────────────────────────

class BubblePicture(QWidget):
    """Shows one extra's picture: set(kind, on)."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setFixedHeight(HEIGHT)
        self._kind = ""
        self._on = False
        self._movie: QMovie | None = None
        self._first: QImage | None = None
        self._clock = QElapsedTimer()
        self._timer = QTimer(self)
        self._timer.setInterval(FPS_MS)
        self._timer.timeout.connect(self.update)

    def sizeHint(self) -> QSize:
        return QSize(252, HEIGHT)

    def kind(self) -> str:
        return self._kind

    def playing(self) -> bool:
        if self._movie is not None:
            return self._movie.state() == QMovie.Running
        return self._timer.isActive()

    def set(self, kind: str, on: bool) -> None:
        if kind != self._kind:
            self._stop_movie()
            self._kind = kind
            self._first = None
            if kind.startswith("footage:"):
                self._open_movie(kind.split(":", 1)[1])
        self._on = bool(on)
        self._sync_motion()
        self.update()

    def _moves(self) -> bool:
        return self._on and not motion.is_reduced() and self.isVisible()

    def _open_movie(self, name: str) -> None:
        path = X.extras_asset(name)
        reader = QImageReader(path)
        self._first = reader.read() if reader.canRead() else None
        if self._first is not None and self._first.isNull():
            self._first = None
        movie = QMovie(path, parent=self)
        if not movie.isValid():
            movie.deleteLater()
            return
        movie.setCacheMode(QMovie.CacheNone)
        movie.frameChanged.connect(lambda _n: self.update())
        self._movie = movie

    def _stop_movie(self) -> None:
        if self._movie is not None:
            self._movie.stop()
            self._movie.deleteLater()
            self._movie = None

    def _sync_motion(self) -> None:
        moves = self._moves()
        if self._movie is not None:
            if moves and self._movie.state() != QMovie.Running:
                self._movie.start()
            elif not moves and self._movie.state() != QMovie.NotRunning:
                self._movie.stop()
                self._movie.jumpToFrame(0)
            self._timer.stop()
            return
        drawn = self._kind.startswith("drawn:")
        if moves and drawn:
            if not self._timer.isActive():
                self._clock.start()
                self._timer.start()
        else:
            self._timer.stop()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._sync_motion()

    def hideEvent(self, event) -> None:
        super().hideEvent(event)
        if self._movie is not None:
            self._movie.stop()
        self._timer.stop()

    # -- painting ------------------------------------------------------------

    def _frame(self, area: QRectF) -> QImage:
        """This moment's picture, in colour, at device pixels."""
        dpr = self.devicePixelRatioF()
        img = QImage(int(round(area.width() * dpr)), int(round(area.height() * dpr)),
                     QImage.Format_ARGB32_Premultiplied)
        img.setDevicePixelRatio(dpr)
        img.fill(X.PICTURE_BG)
        p = QPainter(img)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        local = QRectF(0, 0, area.width(), area.height())
        if self._kind.startswith("footage:"):
            moving = self._movie is not None and self._movie.state() == QMovie.Running
            frame = self._movie.currentImage() if moving else self._first
            if frame is not None and not frame.isNull():
                _draw_cover(p, frame, local)
            else:
                game_window(p, local.adjusted(22, 10, -22, -10), 5.0, "bust-a.png")
        elif self._kind == "drawn:arrange":
            draw_arrange(p, local, self._phase(6000))
        elif self._kind.startswith("drawn:site:"):
            draw_site(p, local, self._phase(4000), self._kind.split(":", 2)[2])
        p.end()
        return img

    def _phase(self, period_ms: int) -> float:
        if not self._timer.isActive():
            return 0.0
        return (self._clock.elapsed() % period_ms) / float(period_ms)

    def paintEvent(self, _event) -> None:
        area = QRectF(self.rect())
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        clip = QPainterPath()
        clip.addRoundedRect(area, RADIUS, RADIUS)
        p.setClipPath(clip)
        frame = self._frame(area)
        if not self._on:
            frame = X.greyed(frame, 0.2, 0.75)
        p.drawImage(area, frame)
        p.end()


def _draw_cover(p: QPainter, image: QImage, rect: QRectF) -> None:
    """object-fit: cover, centred."""
    iw, ih = image.width(), image.height()
    if iw <= 0 or ih <= 0:
        return
    scale = max(rect.width() / iw, rect.height() / ih)
    w, h = iw * scale, ih * scale
    p.drawImage(QRectF(rect.center().x() - w / 2, rect.center().y() - h / 2, w, h), image)
