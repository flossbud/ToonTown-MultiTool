"""The launchpad window's title band, in the toon look (toon redesign
handoff, "Window shell"; reference/demo-launcher.css .tb .logo .hint .nav .nv
.sess). It sits on the window's blue dotted sheet and paints no fill of its
own. The traffic lights are added by the window's chrome controller, which
takes this frame as its header.

Metrics are the design's, in logical px:

* band 108 high;
* hint key at left 16 / top 14, 30 x 28, radius 10, the sheet's chip fill,
  at 60 % while hints are off;
* the logo on a white plate (dark: navy) centred at top 12: padding 8 / 18,
  radius 18, tilted -1 deg, a 4 px lip; the logo is 50 high, less only when
  the window is too narrow to keep the plate clear of the nav keys;
* nav keys Accounts / Keysets / Settings at left 16 / top 62, 6 apart: paper
  keys (34 + 3 lip) with tinted icons. They open sheets over the launcher, so
  they are keys, not tabs, and do not stay lit;
* session status at right 16 / top 70: an 8 px dot and "Idle" or "N toons",
  Inter 12.5 / 600 in white. The update chip takes its place while it shows.
"""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFontMetricsF, QPixmap
from PySide6.QtWidgets import QFrame, QWidget

from utils.widget_text import qt_text
from utils import toonkit as tk
from utils.asset_paths import asset_path
from utils.toonkit import tokens as T
from utils.toonkit.base import app_is_dark
from utils.widgets.launchpad.update_chip import FOCUS_PAD as CHIP_FOCUS_PAD
from utils.widgets.launchpad.update_chip import UpdateChip

tk.look.register("shell")

HEADER_H = 108

SHEET_ACCOUNTS = "accounts"
SHEET_KEYSETS = "keysets"
SHEET_SETTINGS = "settings"

# name, label, kit icon. Order is the row's order; the tint is T.NAV[name].
SHEET_BUTTONS = (
    (SHEET_ACCOUNTS, "Accounts", "user"),
    (SHEET_KEYSETS, "Keysets", "keys"),
    (SHEET_SETTINGS, "Settings", "gear"),
)
NAV_ICONS = {name: icon for name, _label, icon in SHEET_BUTTONS}

HINT_LEFT, HINT_TOP, HINT_W, HINT_H, HINT_RADIUS, HINT_ICON = 16, 14, 30, 28, 10, 17
HINT_OFF_OPACITY = 0.6

LOGO_TOP = 12
LOGO_H = 50
LOGO_MIN_H = 30
LOGO_PAD_X, LOGO_PAD_Y = 18, 8
LOGO_GAP = 8                  # kept between the plate and the nav keys
LOGO_BLEED = 6                # room for the tilt and the lip

NAV_LEFT = 16
NAV_TOP = 62
NAV_GAP = 6

STATUS_RIGHT = 16
STATUS_TOP = 70
STATUS_FONT_PX = 12.5
STATUS_DOT = 8
STATUS_GAP = 6

# The update chip stands where the status does, centred on the nav keys' face.
CHIP_RIGHT = 16
CHIP_CENTRE_Y = NAV_TOP + T.H_KEY / 2

WHITE = QColor("#ffffff")


def next_open_sheet(current: str | None, clicked: str) -> str | None:
    """Which sheet is open after ``clicked``'s key is pressed: pressing the
    key of the open sheet closes it, pressing another swaps to it."""
    return None if current == clicked else clicked


def session_status_text(toon_count: int, running: bool = True) -> str:
    """"Idle" with no toons, "N toons" while the broadcast runs, "N toons ·
    stopped" while it is stopped."""
    if toon_count <= 0:
        return "Idle"
    text = "1 toon" if toon_count == 1 else f"{toon_count} toons"
    return text if running else f"{text} · stopped"


def nav_tint(name: str, is_dark: bool) -> QColor:
    """A nav key's icon tint; on the dark key face it is brightened by 1.4,
    as the design's filter is."""
    color = QColor(T.NAV[name])
    if not is_dark:
        return color
    return QColor(*(min(255, round(c * 1.4)) for c in (color.red(), color.green(), color.blue())))


class HintKey(tk.ToonWidget):
    """The hover-hints toggle: a flat chip key with a white help icon. A
    toggle button to a screen reader, reachable by Tab like the nav keys."""

    clicked = Signal()
    a11y_role = tk.a11y.Role.Button

    def a11y_state(self, state) -> None:
        state.checkable = True
        state.checked = self._on

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._on = True
        self._hover = False
        self._down = False
        self.setFixedSize(HINT_W, HINT_H)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAttribute(Qt.WA_Hover, True)
        self.setProperty("_always_tooltip", True)
        self.setAccessibleName("Hover hints")

    def is_on(self) -> bool:
        return self._on

    def set_on(self, on: bool) -> None:
        if bool(on) != self._on:
            self._on = bool(on)
            tk.a11y.refresh(self)
        self.update()

    def click(self) -> None:
        self.clicked.emit()

    def focus_shape(self):
        return self.box(), HINT_RADIUS

    def keyPressEvent(self, e) -> None:
        if e.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space) and not e.isAutoRepeat():
            super().keyPressEvent(e)          # the focus ring learns it was the keyboard
            self.clicked.emit()
            e.accept()
            return
        super().keyPressEvent(e)

    def enterEvent(self, e) -> None:
        self._hover = True
        self.update()
        super().enterEvent(e)

    def leaveEvent(self, e) -> None:
        self._hover = False
        self.update()
        super().leaveEvent(e)

    def mousePressEvent(self, e) -> None:
        if e.button() == Qt.LeftButton:
            self._down = True
            self.update()
        super().mousePressEvent(e)

    def mouseReleaseEvent(self, e) -> None:
        was_down, self._down = self._down, False
        self.update()
        if was_down and e.button() == Qt.LeftButton and self.rect().contains(e.position().toPoint()):
            self.clicked.emit()
        super().mouseReleaseEvent(e)

    def paintEvent(self, _e) -> None:
        p = self.painter()
        if not self._on:
            p.setOpacity(p.opacity() * HINT_OFF_OPACITY)
        box = self.box()
        tk.paint.fill(p, box, HINT_RADIUS, self.t.chip_hover if self._hover else self.t.chip)
        s = HINT_ICON
        tk.icons.paint(p, "help", QRectF(box.center().x() - s / 2, box.center().y() - s / 2,
                                         s, s), WHITE)
        p.end()


class LogoPlate(tk.ToonWidget):
    """The wordmark on its plate: white (dark: navy), tilted -1 deg, with a
    hard 4 px lip. The widget is the plate plus LOGO_BLEED on every side for
    the tilt and the lip; plate_rect() is the plate itself."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self._source = QPixmap(asset_path("logos/ttmt_logo_textonly.png"))
        self._logo_h = LOGO_H
        self._scaled: QPixmap | None = None
        self._resize()

    def logo_height(self) -> int:
        return self._logo_h

    def set_logo_height(self, height: int) -> None:
        height = max(LOGO_MIN_H, min(LOGO_H, int(height)))
        if height != self._logo_h:
            self._logo_h = height
            self._scaled = None
            self._resize()
            self.update()

    def logo_size(self) -> QSize:
        if self._source.isNull():
            return QSize(0, self._logo_h)
        aspect = self._source.width() / self._source.height()
        return QSize(round(self._logo_h * aspect), self._logo_h)

    def plate_size(self) -> QSize:
        logo = self.logo_size()
        return QSize(logo.width() + 2 * LOGO_PAD_X, logo.height() + 2 * LOGO_PAD_Y)

    @staticmethod
    def plate_width_for(logo_h: int, aspect: float) -> float:
        return logo_h * aspect + 2 * LOGO_PAD_X

    def aspect(self) -> float:
        if self._source.isNull():
            return 3.0
        return self._source.width() / self._source.height()

    def plate_rect(self) -> QRectF:
        plate = self.plate_size()
        return QRectF(LOGO_BLEED, LOGO_BLEED, plate.width(), plate.height())

    def _resize(self) -> None:
        plate = self.plate_size()
        self.setFixedSize(plate.width() + 2 * LOGO_BLEED,
                          plate.height() + T.LIP_PLATE + 2 * LOGO_BLEED)

    def _pixmap(self) -> QPixmap | None:
        if self._source.isNull():
            return None
        dpr = self.devicePixelRatioF()
        logo = self.logo_size()
        want = QSize(round(logo.width() * dpr), round(logo.height() * dpr))
        if self._scaled is None or self._scaled.size() != want:
            self._scaled = self._source.scaled(want, Qt.KeepAspectRatio,
                                               Qt.SmoothTransformation)
            self._scaled.setDevicePixelRatio(dpr)
        return self._scaled

    def paintEvent(self, _e) -> None:
        p = self.painter()
        p.setRenderHint(p.RenderHint.SmoothPixmapTransform, True)
        plate = self.plate_rect()
        centre = plate.center()
        p.translate(centre)
        p.rotate(T.LOGO_TILT)
        p.translate(-centre)
        tk.paint.slab(p, plate, T.R_LOGO, self.t.logo_bg,
                      lip=T.LIP_PLATE, lip_color=self.t.logo_lip)
        pixmap = self._pixmap()
        if pixmap is not None:
            logo = self.logo_size()
            p.drawPixmap(QRectF(plate.x() + LOGO_PAD_X, plate.y() + LOGO_PAD_Y,
                                logo.width(), logo.height()), pixmap,
                         QRectF(pixmap.rect()))
        p.end()


class NavKeys(QWidget):
    """Accounts / Keysets / Settings. Emits the name of the key pressed; the
    owner decides what opens and tells the row with ``set_open``, which it
    keeps for ``next_open_sheet`` (the keys themselves do not stay lit)."""

    pressed = Signal(str)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self._open: str | None = None
        self.buttons: dict[str, tk.SoftKey] = {}
        for name, label, icon in SHEET_BUTTONS:
            key = tk.SoftKey(label, tone="paper", size="nav", parent=self)
            key.set_icon(icon, nav_tint(name, key.is_dark))
            key.setObjectName(f"nav_{name}")
            key.clicked.connect(lambda n=name: self.pressed.emit(n))
            self.buttons[name] = key
        self._lay_out()

    def _lay_out(self) -> None:
        x = 0
        height = 0
        for key in self.buttons.values():
            hint = key.sizeHint()
            key.setFixedSize(hint)
            key.move(x, 0)
            x += hint.width() + NAV_GAP
            height = max(height, hint.height())
        self.setFixedSize(max(0, x - NAV_GAP), height)

    def open_sheet(self) -> str | None:
        return self._open

    def widest(self) -> int:
        """The row's width (kept for callers that size against it)."""
        return self.width()

    def set_open(self, name: str | None) -> None:
        self._open = name if name in self.buttons else None

    def set_dark(self, is_dark: bool) -> None:
        for name, key in self.buttons.items():
            key.apply_theme(is_dark)
            key.set_icon(NAV_ICONS[name], nav_tint(name, is_dark))
        self._lay_out()


# Kept for callers that still name the old row.
SheetButtonRow = NavKeys


class SessionStatus(tk.ToonWidget):
    """An 8 px dot and "Idle" / "N toons" / "N toons · stopped", in white on
    the sheet. The dot is green while toons are up and the broadcast runs,
    pale blue otherwise."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self._count = 0
        self._running = True
        self._suppressed = False
        self._font = tk.fonts.ui(STATUS_FONT_PX, 600)
        self._resize()

    def set_suppressed(self, suppressed: bool) -> None:
        """Step aside while the update chip has the spot."""
        self._suppressed = bool(suppressed)
        self.setVisible(not self._suppressed)

    def text(self) -> str:
        return session_status_text(self._count, self._running)

    def is_running(self) -> bool:
        return self._running

    def is_lit(self) -> bool:
        return self._count > 0 and self._running

    def set_running(self, running: bool) -> None:
        running = bool(running)
        if running != self._running:
            self._running = running
            self._resize()
            self.update()

    def toon_count(self) -> int:
        return self._count

    def set_toon_count(self, count: int) -> None:
        count = max(0, int(count))
        if count != self._count:
            self._count = count
            self._resize()
            self.update()

    def set_dark(self, is_dark: bool) -> None:
        self.apply_theme(is_dark)

    def _resize(self) -> None:
        metrics = QFontMetricsF(self._font)
        width = STATUS_DOT + STATUS_GAP + metrics.horizontalAdvance(self.text())
        self.setFixedSize(int(width + 1.999), int(max(metrics.height(), STATUS_DOT) + 0.999))
        self.setAccessibleName(self.text())

    def paintEvent(self, _e) -> None:
        p = self.painter()
        cy = self.height() / 2
        p.setBrush(self.t.session_on if self.is_lit() else self.t.session_idle)
        p.drawEllipse(QPointF(STATUS_DOT / 2, cy), STATUS_DOT / 2, STATUS_DOT / 2)
        p.setBrush(Qt.NoBrush)
        tk.paint.text_line(p, QRectF(STATUS_DOT + STATUS_GAP, 0, self.width(), self.height()),
                           self.text(), self._font, WHITE, elide=False)
        p.end()


class LaunchpadHeader(QFrame):
    """The title band. Object name ``app_header``: the window's chrome moves
    the window by it. It is transparent: the sheet behind it shows."""

    sheet_pressed = Signal(str)       # a nav key was pressed
    hints_toggled = Signal()
    update_chip_clicked = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("app_header")
        self.setFixedHeight(HEADER_H)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self._dark = False
        self._hints_enabled = True

        self.logo = LogoPlate(self)
        self.logo.setObjectName("header_logo")

        self.hint_btn = HintKey(self)
        self.hint_btn.setObjectName("hint_toggle")
        self.hint_btn.clicked.connect(self.hints_toggled.emit)

        self.buttons = NavKeys(self)
        self.buttons.pressed.connect(self.sheet_pressed.emit)
        self.status = SessionStatus(self)
        self.update_chip = UpdateChip(self)
        self.update_chip.clicked.connect(self.update_chip_clicked.emit)

        self.apply_theme(app_is_dark())
        self._place()

    # ── State ──────────────────────────────────────────────────────────────

    def set_open_sheet(self, name: str | None) -> None:
        self.buttons.set_open(name)

    def open_sheet(self) -> str | None:
        return self.buttons.open_sheet()

    def set_toon_count(self, count: int) -> None:
        self.status.set_toon_count(count)
        self._place()

    def set_running(self, running: bool) -> None:
        """The broadcast service's state: "N toons" or "N toons · stopped"."""
        self.status.set_running(running)
        self._place()

    def set_update_chip(self, chip) -> None:
        """Show an ``update_flow.Chip`` in the session status's place, or
        give the place back with None."""
        self.update_chip.set_chip(chip)
        self.status.set_suppressed(chip is not None)
        self._place()

    def set_sheet_buttons_shown(self, shown: bool) -> None:
        """The Accounts / Keysets / Settings keys: hidden while the extras
        chooser stands in front of the launcher."""
        self.buttons.setVisible(bool(shown))

    def set_hints_enabled(self, enabled: bool) -> None:
        self._hints_enabled = bool(enabled)
        self.hint_btn.set_on(self._hints_enabled)
        state = "on" if self._hints_enabled else "off"
        self.hint_btn.setToolTip(qt_text(f"Hover hints are {state}. Click to toggle."))

    def apply_theme(self, is_dark: bool, _icon_color: QColor | None = None) -> None:
        self._dark = bool(is_dark)
        for widget in (self.logo, self.hint_btn, self.status):
            widget.apply_theme(self._dark)
        self.buttons.set_dark(self._dark)
        self.update_chip.set_dark(self._dark)
        self.set_hints_enabled(self._hints_enabled)
        self._place()

    # ── Internals ──────────────────────────────────────────────────────────

    def _fit_logo(self, width: int) -> None:
        """The logo at 50 high, smaller only if the plate would come closer
        than LOGO_GAP to the nav keys (the two share the band's middle)."""
        nav_right = NAV_LEFT + self.buttons.width()
        room = 2 * (width / 2 - (nav_right + LOGO_GAP))
        aspect = self.logo.aspect()
        height = LOGO_H
        if LogoPlate.plate_width_for(height, aspect) > room:
            height = int((room - 2 * LOGO_PAD_X) / aspect)
        self.logo.set_logo_height(height)

    def _place(self) -> None:
        width = self.width() if self.isVisible() or self.width() >= 400 else 852
        self._fit_logo(width)
        plate = self.logo.plate_rect()
        self.hint_btn.move(HINT_LEFT, HINT_TOP)
        self.logo.move(round(width / 2 - plate.center().x()), LOGO_TOP - LOGO_BLEED)
        self.buttons.move(NAV_LEFT, NAV_TOP)
        self.status.move(width - STATUS_RIGHT - self.status.width(), STATUS_TOP)
        chip_w = self.update_chip.visual_width()
        self.update_chip.move(width - CHIP_RIGHT - chip_w - CHIP_FOCUS_PAD,
                              round(CHIP_CENTRE_Y - self.update_chip.face_height() / 2)
                              - CHIP_FOCUS_PAD)
        self.logo.lower()
        self.update_chip.raise_()
        self.hint_btn.raise_()
        self.buttons.raise_()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._place()
