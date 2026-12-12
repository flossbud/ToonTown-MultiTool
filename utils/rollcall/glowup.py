"""The updater window, "Glow-up" (docs/design/design_handoff_updater_exe).

One 780 x 480 frameless window: the toon this PC last played, as a
silhouette that colours in from the feet up as the update runs. The edge of
the colour is the progress bar; when it reaches the head the update is done,
and if it fails the colour drains back out.

The window only draws and decides. Everything that touches the PC goes
through the engine contract (engine.py): ``glow_update`` runs Setup, and its
step 1 (up to the last file) is the only part a Cancel can still undo.

Progress is the engine's real work, never a timer: p runs 0..SPLIT over the
file copy (Setup's permille) and SPLIT..1 over what follows the last file.
SPLIT is the copy's share of a real run; the engine logs the share it
measured ("split=") so the constant can follow the machines.
"""
from __future__ import annotations

import math
import re
import threading

from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, QRectF, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import (
    QColor, QDesktopServices, QFont, QGuiApplication, QIcon, QImage, QLinearGradient,
    QPainter, QPainterPath, QPen, QPixmap,
)
from PySide6.QtWidgets import QAbstractButton, QWidget

from utils.rollcall import fonts, motion, paint
from utils.rollcall import glowup_toon as toons
from utils.rollcall import tokens as T
from utils.rollcall.engine import (
    GLOWUP_CLOSING, GLOWUP_INSTALLING, GLOWUP_UNPACKING, Engine, Failure,
)
from utils.rollcall.fonts import asset_path

# ── Geometry and timing (README sections 1-3 and 6) ─────────────────────────

WIDTH, HEIGHT, RADIUS = 780, 480, 16
FIG = 480                     # the figure's box, right edge flush with the window
FIG_DROP = 34                 # ...and its bottom 34 px below the window's
COPY_X, COPY_W = 36, 320
SHADOW_BLUR, SHADOW_DROP, SHADOW_ALPHA = 60, 24, 0.55
CLOSE_SIZE, CLOSE_INSET = 28, 12

# The file copy's share of p, as measured on the Windows runner (CI run
# 47723758596: split=0.97 and 0.98 in two real updates of 14 s). What
# follows the last file takes about 0.3 s, and gets that share, unpadded.
SPLIT = 0.97
CHECK_MIN_MS = 600            # check never flashes
TOON_WAIT_MS = 2600           # the render fetch's 2 s, with room
DONE_OPEN_MS = 2000           # Done, then the app opens and the window goes
RUNNING_POLL_MS = 1000
FRAME_MS = 33                 # 30 fps while something moves (spec: 20 or better)
PULSE_MS, PULSE_LOW = 2400, 0.32
LIFT_MS, LIFT_PX = 500, 8.0
DRAIN_MS, GREY_MS, GREY = 1000, 700, 0.6
CONTROL_MS = 150

SIL_ALPHA, RUNNING_ALPHA = 0.5, 0.6
LINE_INSET = 0.14
FOCUS = QColor("#3399ff")
GOLD, GOLD_HOVER, GOLD_INK = QColor("#d4a017"), QColor("#e8c14d"), QColor("#231a04")
SWITCH_ON, SWITCH_ON_B = QColor("#0077ff"), QColor("#3399ff")
CLOSE_HOVER = QColor("#e05252")
APP_GLOW = QColor("#e8a23a")
STAGE_BASE = QColor("#1d4a7a")
PAD = 5                       # room for the 2 px focus ring, 2 px off the edge

ASSET_DIR = "rollcall/glowup"
DEFAULT_TOON = f"{ASSET_DIR}/default-toon-waving.png"
PATTERN = f"{ASSET_DIR}/stage-pattern.png"
ICON = f"{ASSET_DIR}/icon.png"
ASSETS = (DEFAULT_TOON, PATTERN, ICON)

# ── States and copy ─────────────────────────────────────────────────────────

CHECK, CLOSING, READY, UNPACK, STOPPING, INSTALL = (
    "check", "closing", "ready", "unpack", "stopping", "install")
DONE, RUNNING, FAIL, ABSENT, CURRENT, NEWER = (
    "done", "running", "fail", "absent", "current", "newer")
RUN_STATES = (CLOSING, UNPACK, STOPPING, INSTALL)
PERCENT_STATES = (UNPACK, STOPPING, INSTALL)
FULL_COLOUR_STATES = (DONE, CURRENT, NEWER)

# Every sentence the window can show. {app} is the flavor's short name; the
# version names follow version_names(). Where a line differs from the
# README, the reason is beside it.
COPY = {
    "check": ("Looking for {app}…", "Checking this PC for an installed copy."),
    # In-app handoff only: the app quits by itself once the window is up.
    "closing": ("Closing {app}…",
                "It has to close before its files can be replaced. Your games stay open."),
    "ready": ("Ready to update",
              "Found {old}. Your accounts, keysets and settings stay as they are."),
    # README: "Nothing on this PC has changed yet." Untrue once Setup has
    # moved the old folder aside; this is true before and after the move.
    "unpack": ("Unpacking {new}", "Cancel now and {old} stays exactly as it was."),
    "stopping": ("Unpacking {new}", "Stopping. {old} stays as it was."),
    # README: "Swapping the old files for the new ones." By now the new files
    # are all in; what is left is removing the old ones.
    "install": ("Installing", "Clearing out the old files."),
    "done": ("You’re on {new}", "Everything carried over."),
    "done_open": ("You’re on {new}", "Everything carried over. Opening {app}…"),
    "running": ("{app} is still open",
                "It has to close before its files can be replaced. Your games stay open."),
    # True for every version: the app may have no tray icon (0.8.0-alpha.2
    # has none), and the window keeps checking once a second.
    "running_stuck": ("{app} is still open",
                      "It didn’t close. Quit it yourself and this carries on by itself."),
    "fail": ("That didn’t work",
             "{old} has been put back exactly as it was. Nothing was lost."),
    # README question 2's fallback: the restore cannot be vouched for.
    "fail_unsure": ("The update didn’t finish.", "Run the updater again to repair {app}."),
    "absent": ("{app} isn’t on this PC",
               "This updates an existing copy. Use the installer to set it up first."),
    "current": ("You’re already on {new}", "Nothing to do."),
    "newer": ("You’re already on {installed}",
              "That’s newer than this updater ({new}). Nothing to do."),
}
OPEN_WHEN_DONE = "Open {app} when it’s done"
# README question 2 asked for a second switch, "Keep {old} as a backup". It
# is gone: Setup keeps the old version until the new one is in, and a backup
# kept after a good run would be harmful: Setup reads a leftover
# <app>.previous-version as "the last run did not finish" (installer.iss
# RcMoveAside, its heal branch), so the next update would throw the good
# install away and treat the old copy as the current one.

_TAG = re.compile(r"^[vV]?(\d+(?:\.\d+)*)(?:-([0-9A-Za-z][0-9A-Za-z.-]*))?$")


def _open_file(path) -> bool:
    """The failure log, with the program the system has for it; as the
    player when this window runs as administrator (utils/open_url.py)."""
    from utils.open_url import open_file
    return open_file(path)


def _plain(tag: str) -> str:
    tag = (tag or "").strip()
    return tag[1:] if tag[:1] in ("v", "V") and tag[1:2].isdigit() else tag


def version_names(old: str, new: str) -> tuple[str, str]:
    """Short names for two release tags (README question 6). Two
    prereleases of one version that differ only in their last part show that
    part ("alpha.1", "alpha.2"); everything else shows both in full, without
    the v ("0.8.0", "0.8.1"; "0.8.0-alpha.3", "0.8.0")."""
    a, b = _TAG.match((old or "").strip()), _TAG.match((new or "").strip())
    if a and b and a.group(2) and b.group(2) and a.group(1) == b.group(1):
        pa, pb = a.group(2).rsplit(".", 1), b.group(2).rsplit(".", 1)
        if len(pa) == 2 and len(pb) == 2 and pa[0] == pb[0]:
            return a.group(2), b.group(2)
    return _plain(old), _plain(new)


def relation(installed, flavor) -> str:
    """"older" | "same" | "newer" of the install against this updater, by
    build number as Setup's ConfirmDowngrade compares them. An install with
    no build number counts as older unless its tag is this one."""
    if installed is None:
        return "absent"
    if installed.build > 0 and flavor.build > 0:
        if installed.build == flavor.build:
            return "same"
        return "newer" if installed.build > flavor.build else "older"
    return "same" if _plain(installed.version) == _plain(flavor.version) else "older"


def _ease_in(t: float) -> float:
    return t * t * t


def _ease_out(t: float) -> float:
    return 1.0 - (1.0 - t) ** 3


def _ease_in_out(t: float) -> float:
    return 0.5 - 0.5 * math.cos(math.pi * t)


def _mix(a: QColor, b: QColor, t: float) -> QColor:
    t = max(0.0, min(1.0, t))
    return QColor(round(a.red() + (b.red() - a.red()) * t),
                  round(a.green() + (b.green() - a.green()) * t),
                  round(a.blue() + (b.blue() - a.blue()) * t),
                  round(a.alpha() + (b.alpha() - a.alpha()) * t))


def _white(alpha: float) -> QColor:
    return T.rgba(255, 255, 255, alpha)


def _image(name: str) -> QImage:
    image = QImage(asset_path(name))
    return image if not image.isNull() else QImage()


def assets_missing() -> list[str]:
    """The window's art that is missing or does not decode (self-check)."""
    return [name for name in ASSETS if _image(name).isNull()]


# ── Controls (README section 3) ─────────────────────────────────────────────

class _Control(QAbstractButton):
    """Hover tween, a press that moves 1 px down, and a focus ring (2 px
    #3399ff, 2 px off the edge) for keyboard focus only."""

    radius = 8.0

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.TabFocus)
        self.setAttribute(Qt.WA_Hover, True)
        self._hover = motion.Tween(0.0)
        self._keyboard_focus = False
        self._ticker = QTimer(self)
        self._ticker.setInterval(16)
        self._ticker.timeout.connect(self._on_tick)

    def visual_rect(self) -> QRectF:
        return QRectF(PAD, PAD, self.width() - 2 * PAD, self.height() - 2 * PAD)

    def _animating(self) -> bool:
        return self._hover.active()

    def _kick(self) -> None:
        if not self._ticker.isActive():
            self._ticker.start()
        self.update()

    def _on_tick(self) -> None:
        if not self._animating():
            self._ticker.stop()
        self.update()

    def _hover_to(self, value: float) -> None:
        self._hover.to(value, 0 if motion.is_reduced() else CONTROL_MS)
        self._kick()

    def enterEvent(self, event) -> None:
        self._hover_to(1.0)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hover_to(0.0)
        super().leaveEvent(event)

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.EnabledChange:
            self.setCursor(Qt.PointingHandCursor if self.isEnabled() else Qt.ArrowCursor)
            if not self.isEnabled():
                self._hover.snap(0.0)
            self.update()

    def focusInEvent(self, event) -> None:
        self._keyboard_focus = event.reason() in (
            Qt.TabFocusReason, Qt.BacktabFocusReason, Qt.ShortcutFocusReason)
        super().focusInEvent(event)
        self.update()

    def focusOutEvent(self, event) -> None:
        self._keyboard_focus = False
        super().focusOutEvent(event)
        self.update()

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            if self.isEnabled():
                self.click()
            return
        super().keyPressEvent(event)

    def hover(self) -> float:
        return self._hover.value() if self.isEnabled() else 0.0

    def _focus_ring(self, p: QPainter, rect: QRectF, radius: float) -> None:
        if not (self.hasFocus() and self._keyboard_focus):
            return
        p.save()
        p.setOpacity(1.0)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(FOCUS, 2.0))
        p.drawRoundedRect(rect.adjusted(-3, -3, 3, 3), radius + 3, radius + 3)
        p.restore()


class GlowButton(_Control):
    """Gold: the launcher's Play button. Ghost: the quiet one beside it."""

    def __init__(self, text: str, kind: str = "ghost", parent=None):
        super().__init__(parent)
        self.kind = kind
        self._label = ""
        self.set_label(text)

    def _font(self) -> QFont:
        if self.kind == "gold":
            return fonts.ui(14, 800, spacing=0.05 * 14)
        return fonts.ui(13, 600)

    def _shown(self) -> str:
        return self._label.upper() if self.kind == "gold" else self._label

    def set_label(self, text: str) -> None:
        if text == self._label:
            return
        self._label = text
        self.setText(text)
        self.setAccessibleName(text)
        pad = 20 if self.kind == "gold" else 16
        width = paint.text_width(self._shown(), self._font())
        if self.kind == "gold":
            width -= 0.05 * 14             # no tracking after the last letter
        self.setFixedSize(int(math.ceil(width)) + 2 * pad + 2 * PAD, 44 + 2 * PAD)
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        if not self.isEnabled():
            p.setOpacity(0.6)
        rect = self.visual_rect()
        down = self.isDown()
        if down:
            rect.translate(0, 1)
        hover = self.hover()
        if self.kind == "gold":
            if not down:
                p.setPen(Qt.NoPen)
                p.setBrush(T.rgba(0, 0, 0, 0.28))
                p.drawRoundedRect(rect.translated(0, 3), 8, 8)
            bg, border, ink = _mix(GOLD, GOLD_HOVER, hover), GOLD_HOVER, GOLD_INK
        else:
            bg = _mix(T.rgba(0, 0, 0, 0.3), _white(0.12), hover)
            border, ink = _white(0.3), QColor("#ffffff")
        p.setPen(Qt.NoPen)
        p.setBrush(bg)
        p.drawRoundedRect(rect, 8, 8)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(border, 1.0))
        p.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), 7.5, 7.5)
        paint.draw_text_line(p, self._shown(), self._font(), ink, rect,
                             Qt.AlignCenter)
        self._focus_ring(p, self.visual_rect(), 8)
        p.end()


class GlowOption(_Control):
    """A switch row on Ready: the whole row toggles. The Settings v2 switch,
    44 x 24, blue when on."""

    def __init__(self, text: str, on: bool = True, parent=None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setChecked(on)
        self.setText(text)
        self.setAccessibleName(text)
        self._knob = motion.Tween(1.0 if on else 0.0)
        width = 44 + 10 + paint.text_width(text, fonts.ui(12.5))
        self.setFixedSize(int(math.ceil(width)) + 2 * PAD, 24 + 2 * PAD)
        self.toggled.connect(self._on_toggled)

    def _on_toggled(self, on: bool) -> None:
        if motion.is_reduced():
            self._knob.snap(1.0 if on else 0.0)
        else:
            self._knob.to(1.0 if on else 0.0, 160, T.EASE_SETTLE)
        self._kick()

    def _animating(self) -> bool:
        return self._hover.active() or self._knob.active()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        rect = self.visual_rect()
        k = self._knob.value()
        track = QRectF(rect.x(), rect.y(), 44, 24)
        p.setPen(QPen(_mix(_white(0.25), SWITCH_ON_B, k), 1.0))
        p.setBrush(_mix(T.rgba(0, 0, 0, 0.4), SWITCH_ON, k))
        p.drawRoundedRect(track.adjusted(0.5, 0.5, -0.5, -0.5), 11.5, 11.5)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#ffffff"))
        p.drawEllipse(QRectF(track.x() + 2 + 20 * k, track.y() + 3, 18, 18))
        paint.draw_text_line(p, self.text(), fonts.ui(12.5), _white(0.92),
                             QRectF(track.right() + 10, rect.y(), rect.width() - 54,
                                    rect.height()))
        self._focus_ring(p, rect, 12)
        p.end()


class GlowClose(_Control):
    """28 x 28 at the top right. Disabled while the run cannot stop."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAccessibleName("Close")
        self.setFixedSize(CLOSE_SIZE + 2 * PAD, CLOSE_SIZE + 2 * PAD)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setOpacity(1.0 if self.isEnabled() else 0.35)
        rect = self.visual_rect()
        p.setPen(Qt.NoPen)
        p.setBrush(_mix(T.rgba(0, 0, 0, 0.32), CLOSE_HOVER, self.hover()))
        p.drawRoundedRect(rect, 8, 8)
        # The cross, drawn: 16 px type's x-height reads as about 8 px.
        c = rect.center()
        p.setPen(QPen(_white(0.85), 1.6, Qt.SolidLine, Qt.RoundCap))
        p.drawLine(QPointF(c.x() - 4, c.y() - 4), QPointF(c.x() + 4, c.y() + 4))
        p.drawLine(QPointF(c.x() + 4, c.y() - 4), QPointF(c.x() - 4, c.y() + 4))
        self._focus_ring(p, rect, 8)
        p.end()


# ── The figure (README section 2) ───────────────────────────────────────────

class Figure:
    """The toon's layers at one device pixel ratio: the silhouette, the
    colour with its drop shadow, the amber glow, the greyed colour; and the
    opaque rows of the render, so p maps from the shoes to the top of the
    head whatever the toon's height."""

    # CSS blur lengths, and the Qt blur radius that draws the same spread:
    # measured against the README's 08 screenshot (the glow's ramp).
    QT_PER_CSS_BLUR = 10.0 / 6.0
    SHADOW_DY, SHADOW_BLUR, SHADOW_ALPHA = 12.0, 12.0 * QT_PER_CSS_BLUR, 0.4
    GLOW_BLUR = 6.0 * QT_PER_CSS_BLUR
    MARGIN = 30                   # logical px around the box for shadow and glow

    def __init__(self, image: QImage, dpr: float):
        self.dpr = dpr
        size = int(round(FIG * dpr))
        m = int(round(self.MARGIN * dpr))
        fitted = image.scaled(size, size, Qt.KeepAspectRatio, Qt.SmoothTransformation) \
            .convertToFormat(QImage.Format_ARGB32_Premultiplied)
        ox = m + (size - fitted.width()) // 2
        oy = m + (size - fitted.height()) // 2
        canvas = QSize(size + 2 * m, size + 2 * m)

        def blank() -> QImage:
            out = QImage(canvas, QImage.Format_ARGB32_Premultiplied)
            out.fill(Qt.transparent)
            return out

        def tinted(color: QColor) -> QImage:
            out = blank()
            p = QPainter(out)
            p.drawImage(ox, oy, fitted)
            p.setCompositionMode(QPainter.CompositionMode_SourceIn)
            p.fillRect(out.rect(), color)
            p.end()
            return out

        self.silhouette = tinted(QColor("#000000"))
        # The app-is-open look: the amber glow with the silhouette over it,
        # one layer, so the window's 60 % covers both (no amber inside).
        self.running = paint.blur_image(tinted(APP_GLOW), self.GLOW_BLUR * dpr)
        p = QPainter(self.running)
        p.drawImage(0, 0, self.silhouette)
        p.end()
        shadow = paint.blur_image(tinted(T.rgba(0, 0, 0, self.SHADOW_ALPHA)),
                                  self.SHADOW_BLUR * dpr)
        colour = blank()
        p = QPainter(colour)
        p.drawImage(0, int(round(self.SHADOW_DY * dpr)), shadow)
        p.drawImage(ox, oy, fitted)
        p.end()
        self.colour = colour
        grey = colour.convertToFormat(QImage.Format_Grayscale8) \
            .convertToFormat(QImage.Format_ARGB32_Premultiplied)
        p = QPainter(grey)
        p.setCompositionMode(QPainter.CompositionMode_DestinationIn)
        p.drawImage(0, 0, colour)
        p.end()
        self.grey = grey
        for layer in (self.silhouette, self.running, self.colour, self.grey):
            layer.setDevicePixelRatio(dpr)
        top, bottom = self._opaque_rows(fitted)
        # In the figure box's own logical coordinates (0 = the box's top).
        self.top = (oy - m + top) / dpr
        self.bottom = (oy - m + bottom + 1) / dpr
        self._mixed: tuple[float, QImage] | None = None

    @staticmethod
    def _opaque_rows(image: QImage) -> tuple[int, int]:
        """First and last rows with a visible pixel (alpha above 8)."""
        alpha = image.convertToFormat(QImage.Format_Alpha8)
        width, height = alpha.width(), alpha.height()
        stride = alpha.bytesPerLine()
        data = bytes(alpha.constBits())[: stride * height]
        rows = [y for y in range(height)
                if max(data[y * stride: y * stride + width], default=0) > 8]
        if not rows:
            return 0, max(0, height - 1)
        return rows[0], rows[-1]

    def fill_y(self, p: float) -> float:
        """The fill line's y in box coordinates for progress p."""
        return self.bottom - max(0.0, min(1.0, p)) * (self.bottom - self.top)

    def coloured(self, grey: float) -> QImage:
        """The colour layer, ``grey`` of the way to grey (the fail state)."""
        if grey <= 0.001:
            return self.colour
        key = round(grey, 2)
        if self._mixed is not None and self._mixed[0] == key:
            return self._mixed[1]
        out = self.colour.copy()
        p = QPainter(out)
        p.setCompositionMode(QPainter.CompositionMode_SourceAtop)
        p.setOpacity(key)
        p.drawImage(QPointF(0, 0), self.grey)
        p.end()
        self._mixed = (key, out)
        return out


class _ToonLoader(QObject):
    """Runs glowup_toon.pick off the GUI thread (the fetch blocks)."""

    done = Signal(object)

    def start(self, config_dir: str) -> None:
        def work():
            try:
                result = toons.pick(config_dir)
            except Exception:  # noqa: BLE001
                result = toons.default(toons.NO_CONFIG)
            self.done.emit(result)
        threading.Thread(target=work, name="glowup-toon", daemon=True).start()


# ── The stage ───────────────────────────────────────────────────────────────

class GlowStage(QWidget):
    """780 x 480: background, figure and copy column. Controls are its
    children, placed by the window."""

    background_pressed = Signal(object)

    def __init__(self, window: "GlowupWindow"):
        super().__init__(window)
        self.w = window
        self.setFixedSize(WIDTH, HEIGHT)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self._bg: tuple[float, QPixmap] | None = None
        self._icon: tuple[float, QPixmap] | None = None

    def mousePressEvent(self, event) -> None:
        self.background_pressed.emit(event)

    def _background(self, dpr: float) -> QPixmap:
        if self._bg is not None and self._bg[0] == dpr:
            return self._bg[1]
        pix = QPixmap(int(round(WIDTH * dpr)), int(round(HEIGHT * dpr)))
        pix.setDevicePixelRatio(dpr)
        pix.fill(STAGE_BASE)
        p = QPainter(pix)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        pattern = _image(PATTERN)
        if not pattern.isNull():
            scale = max(WIDTH / pattern.width(), HEIGHT / pattern.height())
            w, h = pattern.width() * scale, pattern.height() * scale
            p.drawImage(QRectF((WIDTH - w) / 2, (HEIGHT - h) / 2, w, h), pattern)
        shade = QLinearGradient(0, 0, WIDTH, 0)
        shade.setColorAt(0.0, T.rgba(20, 40, 61, 0.95))
        shade.setColorAt(0.55, T.rgba(20, 40, 61, 0.5))
        shade.setColorAt(1.0, T.rgba(20, 40, 61, 0.2))
        p.fillRect(QRectF(0, 0, WIDTH, HEIGHT), shade)
        p.end()
        self._bg = (dpr, pix)
        return pix

    def _app_icon(self, dpr: float) -> QPixmap:
        if self._icon is not None and self._icon[0] == dpr:
            return self._icon[1]
        size = int(round(20 * dpr))
        pix = QPixmap(size, size)
        pix.fill(Qt.transparent)
        icon = _image(ICON)
        if not icon.isNull():
            p = QPainter(pix)
            p.setRenderHint(QPainter.Antialiasing, True)
            p.setRenderHint(QPainter.SmoothPixmapTransform, True)
            clip = QPainterPath()
            clip.addEllipse(QRectF(0, 0, size, size))
            p.setClipPath(clip)
            p.drawImage(QRectF(0, 0, size, size), icon)
            p.end()
        pix.setDevicePixelRatio(dpr)
        self._icon = (dpr, pix)
        return pix

    def paintEvent(self, _event) -> None:
        dpr = self.devicePixelRatioF()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        frame = paint.rounded_path(QRectF(0, 0, WIDTH, HEIGHT), RADIUS)
        p.save()
        p.setClipPath(frame)
        p.drawPixmap(0, 0, self._background(dpr))
        self._paint_figure(p, dpr)
        self._paint_copy(p, dpr)
        p.restore()
        p.setPen(QPen(_white(0.14), 1.0))
        p.setBrush(Qt.NoBrush)
        p.drawPath(paint.rounded_path(QRectF(0.5, 0.5, WIDTH - 1, HEIGHT - 1), RADIUS - 0.5))
        p.end()

    def _paint_figure(self, p: QPainter, dpr: float) -> None:
        fig = self.w.figure(dpr)
        if fig is None:
            return
        w = self.w
        box_x, box_y = WIDTH - FIG, FIG_DROP - w.lift()
        origin = QPointF(box_x - Figure.MARGIN, box_y - Figure.MARGIN)
        state = w.state
        # Silhouette (below), glowing amber while the app is open.
        p.save()
        if state == RUNNING:
            p.setOpacity(RUNNING_ALPHA)
            p.drawImage(origin, fig.running)
        else:
            p.setOpacity(w.silhouette_alpha())
            p.drawImage(origin, fig.silhouette)
        p.restore()
        # Colour (above), clipped to everything below the fill line.
        shown = w.shown_progress()
        colour = fig.coloured(w.grey())
        if state in FULL_COLOUR_STATES:
            p.drawImage(origin, colour)
        elif shown > 0.0:
            y = box_y + fig.fill_y(shown)
            p.save()
            p.setClipRect(QRectF(0, y, WIDTH, HEIGHT - y + 1), Qt.IntersectClip)
            p.drawImage(origin, colour)
            p.restore()
        # The line itself: 2 px, white 70 %, 14 % in from each side.
        if state in PERCENT_STATES:
            y = box_y + fig.fill_y(shown)
            p.setPen(Qt.NoPen)
            p.setBrush(_white(0.7))
            p.drawRoundedRect(QRectF(box_x + FIG * LINE_INSET, y - 2,
                                     FIG * (1 - 2 * LINE_INSET), 2), 1, 1)

    def _paint_copy(self, p: QPainter, dpr: float) -> None:
        layout = self.w.layout_now()
        x = COPY_X
        y = layout.top
        p.drawPixmap(QPointF(x, y), self._app_icon(dpr))
        paint.draw_text_line(p, layout.eyebrow, fonts.ui(11, 800, spacing=0.08 * 11),
                             _white(0.78), QRectF(x + 28, y, COPY_W - 28, 20))
        if layout.percent is not None:
            layout.percent.draw(p, x, layout.percent_y)
        layout.title.draw(p, x, layout.title_y)
        layout.body.draw(p, x, layout.body_y)


class _Layout:
    __slots__ = ("eyebrow", "percent", "percent_y", "title", "title_y", "body", "body_y",
                 "options_y", "actions_y", "top", "key")


# ── The window ──────────────────────────────────────────────────────────────

class GlowupWindow(QWidget):
    """See the module docstring. ``handoff``: started by the app's own
    'Restart & update' (no Ready, no running state; the app quits by
    itself). ``toon``: a ToonPick to show instead of resolving one (demos,
    renders). ``log``: where the stamp goes."""

    state_changed = Signal(str)

    def __init__(self, engine: Engine, *, handoff: bool = False, engine_name: str = "fake",
                 toon: toons.ToonPick | None = None, log=None, open_file=None):
        super().__init__(None, Qt.Window | Qt.FramelessWindowHint | Qt.WindowMinimizeButtonHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self.engine = engine
        self.flavor = engine.flavor()
        self.app = self.flavor.short_name
        self.handoff = bool(handoff)
        self.engine_name = engine_name
        self._log = log or (lambda message: print(f"[RollCall] {message}", flush=True))
        self._open_file = open_file or _open_file
        self.setWindowTitle(f"{self.app} Updater")
        import os
        ico = asset_path("ToonTownMultiTool.ico")
        if os.path.exists(ico):
            self.setWindowIcon(QIcon(ico))
        self._margin = int(SHADOW_BLUR * 1.25)
        self.setFixedSize(WIDTH + 2 * self._margin, HEIGHT + 2 * self._margin + SHADOW_DROP)
        self.stage = GlowStage(self)
        self.stage.move(self._margin, self._margin)
        self.stage.background_pressed.connect(self._on_background_pressed)

        self.state = ""
        self.copy_key = ""
        self.installed = None
        self.names = ("", "")
        self.installed_name = ""
        self.open_when_done = True
        self.updated = False
        self.failure: Failure | None = None
        self.pick: toons.ToonPick | None = toon
        self._preset_toon = toon is not None
        self._toon_image = QImage()
        self._figures: dict[float, Figure] = {}
        self._progress = 0.0               # the engine's word, mapped; never backwards
        self._drain = motion.Tween(0.0)    # the colour leaving (fail, cancel)
        self._grey = motion.Tween(0.0)
        self._lift_t0: float | None = None
        self._pulse_t0 = motion.now()
        self._check_min_over = False
        self._toon_ready = False
        self._layout: _Layout | None = None
        self._allow_close = False
        self._closing_app = False
        self._old_tag = ""

        self.close_button = GlowClose(self.stage)
        self.close_button.move(WIDTH - CLOSE_INSET - CLOSE_SIZE - PAD, CLOSE_INSET - PAD)
        self.close_button.clicked.connect(self._on_close_clicked)
        self.option = GlowOption(OPEN_WHEN_DONE.format(app=self.app), True, self.stage)
        self.option.toggled.connect(self._on_option)
        self.gold = GlowButton("", "gold", self.stage)
        self.gold.clicked.connect(self._on_gold)
        self.ghost = GlowButton("", "ghost", self.stage)
        self.ghost.clicked.connect(self._on_ghost)

        self._frame = QTimer(self)
        self._frame.setInterval(FRAME_MS)
        self._frame.timeout.connect(self._on_frame)
        self._poll = QTimer(self)
        self._poll.setInterval(RUNNING_POLL_MS)
        self._poll.timeout.connect(self._poll_app)
        self._open_timer = QTimer(self)
        self._open_timer.setSingleShot(True)
        self._open_timer.timeout.connect(self._open_and_go)
        self._loader = _ToonLoader(self)
        self._loader.done.connect(self._on_toon)

        engine.step_progress.connect(self._on_progress)
        engine.finished.connect(self._on_finished)
        engine.failed.connect(self._on_failed)
        engine.cancelled.connect(self._on_cancelled)
        engine.app_closed.connect(self._on_app_closed)
        self._set_toon_image(QImage())
        self._enter(CHECK)

    # ── Reading (tests, shots, the stage) ──────────────────────────────────

    def controls(self) -> list:
        return [c for c in (self.option, self.gold, self.ghost) if not c.isHidden()]

    def texts(self) -> tuple[str, str]:
        title, body = COPY[self.copy_key]
        return self._fill(title), self._fill(body)

    def progress(self) -> float:
        return self._progress

    def shown_progress(self) -> float:
        if self.state in PERCENT_STATES:
            return self._progress
        return self._drain.value()

    def grey(self) -> float:
        return self._grey.value() if self.state == FAIL else 0.0

    def lift(self) -> float:
        if self._lift_t0 is None:
            return 0.0
        t = (motion.now() - self._lift_t0) / LIFT_MS
        if t <= 0.0 or t >= 1.0:
            return 0.0
        if t < 0.4:
            return LIFT_PX * _ease_out(t / 0.4)
        return LIFT_PX * (1.0 - _ease_out((t - 0.4) / 0.6))

    def silhouette_alpha(self) -> float:
        if self.state in (CHECK, CLOSING) and not motion.is_reduced():
            t = ((motion.now() - self._pulse_t0) % PULSE_MS) / PULSE_MS
            wave = _ease_in_out(t * 2) if t < 0.5 else _ease_in_out(2 - t * 2)
            return SIL_ALPHA + (PULSE_LOW - SIL_ALPHA) * wave
        return SIL_ALPHA

    def figure(self, dpr: float) -> Figure | None:
        """None until the toon is resolved: the check never shows one toon
        and then swaps it for another."""
        if self._toon_image.isNull() or not self._toon_ready:
            return None
        key = round(dpr, 3)
        fig = self._figures.get(key)
        if fig is None:
            fig = Figure(self._toon_image, dpr)
            self._figures = {key: fig}
        return fig

    def layout_now(self) -> _Layout:
        if self._layout is None:
            self._relayout()
        return self._layout

    # ── Start ──────────────────────────────────────────────────────────────

    def start(self) -> None:
        """Detect, resolve the toon, then show what is true. Separate from
        construction so the window is on screen first."""
        self._pulse_t0 = motion.now()
        self.installed = self.engine.installed()
        new_tag = self.flavor.version
        old_tag = (self.engine.previous_version() if self.handoff else "") or (
            self.installed.version if self.installed else "")
        self.names = version_names(old_tag, new_tag)
        if self.installed is not None:
            self.installed_name = version_names(self.installed.version, new_tag)[0]
        self._old_tag = old_tag
        QTimer.singleShot(CHECK_MIN_MS, self._on_check_min)
        if self.pick is not None:
            self._on_toon(self.pick)
        elif self.installed is None:
            self._on_toon(toons.default(toons.NOT_INSTALLED))
        else:
            QTimer.singleShot(TOON_WAIT_MS, self._on_toon_wait_over)
            self._loader.start(self.engine.config_dir())

    def _on_toon(self, pick) -> None:
        if self._toon_ready:
            return
        image = QImage()
        if pick.data:
            image.loadFromData(pick.data)
            if image.isNull():
                pick = toons.default(toons.BAD_IMAGE, pick.toon, pick.rule)
        self.pick = pick
        self._set_toon_image(image)
        self._toon_ready = True
        self._log(f"glowup window, engine={self.engine_name}, {self._old_tag or 'none'} -> "
                  f"{self.flavor.version}, toon={pick.stamp}")
        self._after_check()

    def _on_toon_wait_over(self) -> None:
        if not self._toon_ready:
            self._on_toon(toons.default(toons.TIMEOUT))

    def _on_check_min(self) -> None:
        self._check_min_over = True
        self._after_check()

    def _after_check(self) -> None:
        if self.state != CHECK or not (self._check_min_over and self._toon_ready):
            return
        where = relation(self.installed, self.flavor)
        if where == "absent":
            self._enter(ABSENT)
        elif self.handoff:
            # The app found this update and is waiting to be told to quit:
            # run it whatever the build numbers say.
            self._run()
        elif where == "same":
            self._enter(CURRENT)
        elif where == "newer":
            self._enter(NEWER)
        else:
            self._enter(READY)

    def _set_toon_image(self, image: QImage) -> None:
        if image.isNull():
            image = _image(DEFAULT_TOON)
        self._toon_image = image
        self._figures = {}
        self.stage.update()

    # ── States ─────────────────────────────────────────────────────────────

    def _fill(self, text: str) -> str:
        old, new = self.names
        return text.format(app=self.app, old=old or "the installed version", new=new,
                           installed=self.installed_name)

    def _enter(self, state: str, copy_key: str = "") -> None:
        self.state = state
        self.copy_key = copy_key or state
        if state == DONE and not copy_key:
            self.copy_key = "done_open" if self._opens_when_done() else "done"
        if state == FAIL and not copy_key:
            unsure = self.failure is not None and not self.failure.previous_intact
            self.copy_key = "fail_unsure" if unsure else "fail"
        self._poll.stop()
        if state == RUNNING:
            self._poll.start()
        self._relayout()
        self._kick()
        self.state_changed.emit(state)

    def _buttons(self) -> tuple[str, str]:
        """(gold, ghost) labels for the state; "" for none."""
        key = self.copy_key
        if key == "ready":
            return "Update now", ""
        if key == "unpack":
            return "", "Cancel"
        if key == "done":
            return f"Open {self.app}", "Close"
        if key in ("running", "running_stuck"):
            return ("Closing…" if self._closing_app else "Close it for me"), "Cancel"
        if key == "fail":
            return "Try again", "Details"
        if key == "fail_unsure":
            return "Try again", "Close"
        if key in ("absent", "current", "newer"):
            return "", "Close"
        return "", ""

    def _relayout(self) -> None:
        title_text, body_text = self.texts() if self.copy_key else ("", "")
        lay = _Layout()
        lay.key = self.copy_key
        lay.eyebrow = f"{self.app} Updater".upper()
        show_percent = self.state in PERCENT_STATES
        lay.percent = None
        if show_percent:
            font = fonts.display(72)
            if hasattr(font, "setFeature"):
                try:
                    font.setFeature(QFont.Tag("tnum"), 1)
                except Exception:  # noqa: BLE001 (an older Qt: Fredoka's figures as they are)
                    pass
            lay.percent = paint.TextBlock(f"{round(self._progress * 100)}%", font,
                                          QColor("#ffffff"), COPY_W, 72, single_line=True)
        lay.title = paint.TextBlock(title_text, fonts.display(34), QColor("#ffffff"),
                                    COPY_W, 34 * 1.1)
        lay.body = paint.TextBlock(body_text, fonts.ui(13), _white(0.88), COPY_W, 13 * 1.5)
        gold, ghost = self._buttons()
        options = self.state == READY and not self.handoff
        height = 20.0
        if show_percent:
            height += 10 + 72
        height += 8 + lay.title.height + 8 + lay.body.height
        if options:
            height += 14 + 24
        if gold or ghost:
            height += 16 + 44
        lay.top = round((HEIGHT - height) / 2.0)
        y = lay.top + 20.0
        if show_percent:
            lay.percent_y = y + 10
            y += 10 + 72
        lay.title_y = y + 8
        y += 8 + lay.title.height
        lay.body_y = y + 8
        y += 8 + lay.body.height
        lay.options_y = y + 14 if options else y
        if options:
            y += 14 + 24
        lay.actions_y = y + 16
        self._layout = lay
        self.option.setHidden(not options)
        if options:
            self.option.move(COPY_X - PAD, int(lay.options_y) - PAD)
        x = COPY_X
        for button, label in ((self.gold, gold), (self.ghost, ghost)):
            button.setHidden(not label)
            if label:
                button.set_label(label)
                button.setEnabled(not (button is self.gold and self._closing_app))
                button.move(x - PAD, int(lay.actions_y) - PAD)
                x += button.width() - 2 * PAD + 8
        self.close_button.setEnabled(self.state not in (INSTALL, STOPPING, CLOSING))
        if self.focusWidget() is not None and self.focusWidget().isHidden():
            self.setFocus(Qt.OtherFocusReason)
        self.stage.update()

    def _opens_when_done(self) -> bool:
        return self.handoff or self.open_when_done

    # ── The run ────────────────────────────────────────────────────────────

    def _run(self) -> None:
        self._progress = 0.0
        self._drain.snap(0.0)
        self._grey.snap(0.0)
        self.failure = None
        self._lift_t0 = None
        wait = self.handoff and self.engine.app_running()
        self._enter(CLOSING if wait else UNPACK)
        self.engine.glow_update(wait_for_app=self.handoff)

    def _on_progress(self, step: int, fraction: float) -> None:
        if self.state not in RUN_STATES:
            return
        if step == GLOWUP_CLOSING:
            if fraction < 1.0 and self.state != CLOSING:
                self._enter(CLOSING)
            return
        if step == GLOWUP_UNPACKING:
            if self.state == CLOSING:
                self._enter(UNPACK)
            if fraction >= 0.0:
                self._advance(SPLIT * min(1.0, fraction))
            return
        if step == GLOWUP_INSTALLING:
            if self.state != INSTALL:
                self._enter(INSTALL)
            self._advance(SPLIT + (1.0 - SPLIT) * max(0.0, min(1.0, fraction)))

    def _advance(self, p: float) -> None:
        if p > self._progress:
            before = round(self._progress * 100)
            self._progress = p
            if round(p * 100) != before:
                self._relayout()
            self.stage.update()

    def _on_finished(self) -> None:
        if self.state not in RUN_STATES:
            return
        self.updated = True
        self._progress = 1.0
        self._lift_t0 = None if motion.is_reduced() else motion.now()
        self._enter(DONE)
        if self._opens_when_done():
            self._open_timer.start(DONE_OPEN_MS)

    def _on_failed(self, failure: Failure) -> None:
        if self.state not in RUN_STATES:
            return
        self.failure = failure
        reduced = motion.is_reduced()
        self._drain.restart(self._progress, 0.0, 0 if reduced else DRAIN_MS, T.bezier(0.42, 0, 1, 1))
        self._grey.restart(0.0, GREY, 0 if reduced else GREY_MS, T.bezier(0.25, 0.1, 0.25, 1))
        self._log(f"glowup: failed at step {failure.step}, intact={failure.previous_intact}: "
                  f"{failure.detail or failure.headline}")
        self._enter(FAIL)

    def _on_cancelled(self) -> None:
        if self.state not in RUN_STATES:
            return
        reduced = motion.is_reduced()
        self._drain.restart(self._progress, 0.0, 0 if reduced else DRAIN_MS, T.bezier(0.42, 0, 1, 1))
        self._progress = 0.0
        self._log("glowup: stopped; back to Ready")
        self._enter(READY)

    # ── The app is open ────────────────────────────────────────────────────

    def _poll_app(self) -> None:
        if self.state == RUNNING and not self._closing_app and not self.engine.app_running():
            self._run()

    def _on_app_closed(self, closed: bool) -> None:
        if not self._closing_app:
            return
        self._closing_app = False
        if self.state != RUNNING:
            return
        if closed or not self.engine.app_running():
            self._run()
        else:
            self._log("glowup: the app did not close")
            self._enter(RUNNING, "running_stuck")

    # ── Buttons and keys ───────────────────────────────────────────────────

    def _on_option(self, on: bool) -> None:
        self.open_when_done = bool(on)

    def _on_gold(self) -> None:
        key = self.copy_key
        if key == "ready":
            if self.engine.app_running():
                self._enter(RUNNING)
            else:
                self._run()
        elif key in ("running", "running_stuck"):
            self._closing_app = True
            self._relayout()
            self.engine.close_app()
        elif key in ("fail", "fail_unsure"):
            self._run()
        elif key == "done":
            self._open_and_go()

    def _on_ghost(self) -> None:
        key = self.copy_key
        if key == "unpack":
            self._cancel()
        elif key in ("running", "running_stuck"):
            self._closing_app = False
            self._enter(READY)
        elif key == "fail":
            path = (self.failure.log_path if self.failure else "") or self.engine.log_file()
            self._open_file(path)
        else:
            self.quit()

    def _cancel(self) -> None:
        if self.state == UNPACK and self.engine.can_cancel():
            self.engine.cancel()
            self._enter(STOPPING)

    def _on_close_clicked(self) -> None:
        if self.state == UNPACK:
            self._cancel()
        elif self.state not in (INSTALL, STOPPING, CLOSING):
            self.quit()

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            if not self.gold.isHidden() and self.gold.isEnabled():
                self.gold.click()
            return
        if event.key() == Qt.Key_Escape:
            if not self.ghost.isHidden() and self.ghost.isEnabled():
                self.ghost.click()
            elif self.close_button.isEnabled():
                self.close_button.click()
            return
        super().keyPressEvent(event)

    # ── Leaving ────────────────────────────────────────────────────────────

    def _open_and_go(self) -> None:
        self._open_timer.stop()
        if not self.engine.open_app():
            self._log(f"glowup: {self.app} did not start")
            if self.state == DONE:
                self.open_when_done = False
                self.handoff = False
                self._enter(DONE, "done")
            return
        self.close_now()

    def _before_leave(self) -> None:
        """A Done that was about to open the app opens it; an in-app update
        that ends without updating reopens the version it closed."""
        if self.state == DONE and self._open_timer.isActive():
            self._open_timer.stop()
            if not self.engine.open_app():
                self._log(f"glowup: {self.app} did not start")
        elif self.handoff and not self.updated:
            self._log(f"glowup: no update; reopening {self.names[0] or self.app}")
            self.engine.open_app()

    def quit(self) -> None:
        self._before_leave()
        self.close_now()

    def request_close(self) -> bool:
        """Whether a close (x, Alt+F4) may end the window now."""
        return self.state not in (INSTALL, STOPPING, CLOSING, UNPACK)

    def close_now(self) -> None:
        self._allow_close = True
        self.close()

    def closeEvent(self, event) -> None:
        if not self._allow_close:
            if self.state == UNPACK:
                self._cancel()               # x and Alt+F4 are Cancel here
            if not self.request_close():
                event.ignore()
                return
            self._before_leave()
            self._allow_close = True
        self._frame.stop()
        self._poll.stop()
        self._open_timer.stop()
        event.accept()

    # ── Frames ─────────────────────────────────────────────────────────────

    def _moving(self) -> bool:
        if self.state in (CHECK, CLOSING) and not motion.is_reduced():
            return True
        if self._drain.active() or self._grey.active():
            return True
        return self._lift_t0 is not None and motion.now() - self._lift_t0 < LIFT_MS

    def _kick(self) -> None:
        if self._moving() and not self._frame.isActive():
            self._frame.start()
        self.stage.update()

    def _on_frame(self) -> None:
        if not self._moving():
            self._frame.stop()
        self.stage.update()

    # ── Window ─────────────────────────────────────────────────────────────

    def _on_background_pressed(self, event) -> None:
        if event.button() == Qt.LeftButton and self.windowHandle() is not None:
            self.windowHandle().startSystemMove()

    def centre_on_screen(self, screen=None) -> None:
        screen = screen or QGuiApplication.primaryScreen()
        if screen is None:
            return
        area = screen.availableGeometry()
        self.move(area.x() + (area.width() - WIDTH) // 2 - self._margin,
                  area.y() + (area.height() - HEIGHT) // 2 - self._margin)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        shadow, margin = paint.box_shadow(WIDTH, HEIGHT, RADIUS, SHADOW_BLUR, SHADOW_ALPHA,
                                          self.devicePixelRatioF())
        p.drawPixmap(QPoint(self._margin - margin, self._margin - margin + SHADOW_DROP), shadow)
        p.end()

    def grab_stage(self) -> QImage:
        return self.stage.grab().toImage()
