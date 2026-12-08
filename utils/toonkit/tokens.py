"""Every value of the toon look, light and dark ("Blue sheet").

The source is docs/design/design_handoff_toon_redesign/tokens.css plus the
values its reference CSS adds (demo-dark.css, demo-sheets.css, demo-modal.css,
demo-ui.css). A colour, radius, lip, duration or easing that is not here does
not appear in any surface: add it here first.

    t = tokens(is_dark)
    painter.fillRect(rect, t.paper)

Colours are QColor. Values that do not change with the theme (accents, radii,
lips, durations) are module constants.

The module is callable, so `tokens` means one thing wherever it is imported
from: `from utils.toonkit import tokens` gives this module, and both
tokens(is_dark) and tokens.tokens(is_dark) return the themed colours.
"""
from __future__ import annotations

import sys
import types
from dataclasses import dataclass
from functools import lru_cache

from PySide6.QtCore import QEasingCurve, QPointF
from PySide6.QtGui import QColor


def rgba(r: int, g: int, b: int, a: float = 1.0) -> QColor:
    c = QColor(r, g, b)
    c.setAlphaF(a)
    return c


def mix(a, b, t: float) -> QColor:
    """CSS color-mix(in srgb, a (1-t), b t). `a` and `b` are QColor or hex."""
    a, b = QColor(a), QColor(b)
    u = 1.0 - t
    return QColor(round(a.red() * u + b.red() * t),
                  round(a.green() * u + b.green() * t),
                  round(a.blue() * u + b.blue() * t),
                  round(a.alpha() * u + b.alpha() * t))


def with_alpha(color, a: float) -> QColor:
    c = QColor(color)
    c.setAlphaF(a)
    return c


def css(color) -> str:
    """A QColor as a CSS / QSS colour, alpha kept."""
    c = QColor(color)
    if c.alpha() == 255:
        return c.name()
    return f"rgba({c.red()},{c.green()},{c.blue()},{c.alphaF():.3f})"


def ink_on(color) -> QColor:
    """White or near-black, whichever reads on `color` (the mock's K())."""
    c = QColor(color)

    def lin(v: int) -> float:
        v /= 255.0
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4

    lum = 0.2126 * lin(c.red()) + 0.7152 * lin(c.green()) + 0.0722 * lin(c.blue())
    return QColor("#ffffff") if 1.05 / (lum + 0.05) >= 3.6 else QColor("#111111")


# ── Accents (the same in both themes) ───────────────────────────────────
CATEGORY = {
    "features": "#ff9500", "strips": "#1fb8a6", "sites": "#b03064",
    "games": "#4A8FE7", "app": "#d4a017", "advanced": "#E05252",
    "logs": "#8749E0", "about": "#0077ff",
}
# Switches that do not take their page's accent.
FEATURE = {"click_sync": "#b03064", "ghost": "#0077ff", "instant_action": "#2ec4c6"}
NAV = {"accounts": "#0077ff", "keysets": "#d99a00", "settings": "#1f9d4a"}
KEYSET = ("#4A8FE7", "#E05252", "#DAA520", "#4CB960",
          "#E08640", "#C4A46C", "#9B6BE0", "#8B6948")
KEYSETS_PAGE = "#DAA520"


# The Logs pane: dark in both themes, so its inks are the same in both.
LOG_TAG = {
    "[Credentials]": "#4dd2c3", "[CCLauncher]": "#ff8f4d", "[Input]": "#6ba8f0",
    "[Service]": "#6ba8f0", "[KeepAlive]": "#ffb04d", "[Hotkey]": "#e77aa8",
    "[TTR API]": "#6ba8f0", "[Profile]": "#6fe08a", "[Launch]": "#e8c14d",
}
LOG_TAG_FALLBACK = "#9fb3c8"
LOG_LEVEL = {"info": "#d5dde8", "ok": "#6fe08a", "warn": "#ffbe5c", "error": "#ff8f8f"}
LOG_COPIED = "#6fe08a"
LOG_EMPTY = "#9fb3c8"


def category(key: str) -> QColor:
    return QColor(CATEGORY[key])


def keyset(number: int) -> QColor:
    """Keyset colour for a 1-based keyset number."""
    return QColor(KEYSET[(int(number) - 1) % len(KEYSET)])


# ── Shape ───────────────────────────────────────────────────────────────
R_WIN = 16
R_SHEET = 24
R_PAGE = 24
R_TABPAGE = (8, 24, 24, 24)        # top-left, top-right, bottom-right, bottom-left
R_TAB = 14                          # a sheet tab's two left corners
R_CARD = 20
R_ART = 13
R_KEY = 12
R_LKEY = 11                         # launcher small keys, keyset numbers
R_NUM = 11                          # the numbered badge of a list row
R_EDIT = 16                         # the panel that opens under a row
R_FIELD_KEY = 8                     # the icon key inside a field
R_MSG = 10                          # a popup's message box
R_OPT = 14                          # option picker keys, risk boxes, the add key
R_PLAY = 16
R_CAP = 8
R_PLATE = 12
R_LOGO = 18
R_TOAST = 14
R_PATH = 8
R_TAG = 9                           # a Logs tag key
R_MENU = 14                         # the list a drop key opens
R_LOG_LINE = 6
R_LOG_PANE = 14

BORDER = 2                          # every key edge, switch edge, dashed rule
LIP_KEY = 3
LIP_SWITCH = 2
LIP_CAP = 2
LIP_CARD = 4
LIP_PLATE = 4
LIP_PLAY = 4
LIP_TOAST = 4
LIP_PAGE = 6
LIP_SHEET = 8
LIP_TAG = 2
LIP_PRESSED = 1                     # what is left of a lip while pressed in
PRESS_DROP = 2                      # how far a pressed key travels

FOCUS_WIDTH = 2
FOCUS_OFFSET = 2
PLATE_TILT = -1.5                   # degrees
LOGO_TILT = -1.0
STICKER_TILT = 8.0
DIM = 0.42                          # sub-rows whose parent is off
DISABLED = 0.45                     # a disabled key

DOT_RADIUS = 2.0
DOT_FADE = 2.6                      # the dot's soft edge ends here
DOT_GRID = 20
DASH = (6, 6)                       # a 2 px dashed rule: dash, gap

# Heights
H_KEY = 34                          # sheet keys
H_LKEY = 30                         # launcher keys
H_POPUP_KEY = 40
H_PLAY = 50
H_CAP = 26
CAP_PAD = 7                         # a row cap's side padding, inside its edge
CAP_MIN_W = 28
H_BIND = 40                         # the tall cap in a binding editor
R_BIND = 11
BIND_W = 54                         # a column of the movement cross
BIND_LABEL_GAP = 4                  # between the cap's lip and its action's name
BIND_LABEL_H = 14
BIND_IN_SCALE = 0.8                 # a bind key coming in: from 80 %, 8 px low
BIND_IN_RISE = 8.0
KEY_POP_SCALE = 1.1                 # the swell of a key that was just bound
GRIP = 16                           # the six-dot drag handle
ROW_OUT = (24.0, 0.96)              # a removed row leaves 24 px right at 96 %
ROW_NEW = (-12.0, 0.96)             # a new row drops in from 12 px up at 96 %
DRAG_DIM = 0.45                     # the row being dragged
DRAG_THRESHOLD = 6                  # a press that moves this far is a drag (rows, cards)
EDGE_ZONE = 48                      # a drag this near a scrolling edge scrolls it,
EDGE_STEP = 14                      # up to this many px a tick at the very edge,
EDGE_MIN_STEP = 2                   # at least this many,
EDGE_TICK_MS = 16                   # every this many ms
CAPS_HIDDEN = 0.5                   # the caps of a row that is switched off
SWITCH_W, SWITCH_H, SWITCH_KNOB = 52, 30, 22

# Sheet geometry
SHEET_W = 664
SHEET_MARGIN_V = 82                 # sheet height = window height minus this
SHEET_FIT_MIN = 220                 # the least height of a sheet that fits its page
SHEET_PAD = 16
SHEET_TOP_H = 54
POPUP_PAD = (24, 34, 24, 22)        # left, top, right, bottom
POPUP_DROP = 36                     # the card sits half of this below the middle
POPUP_PLATE_PX = 22
POPUP_RISE = 18                     # px below its place when it starts to pop in
POPUP_SCALE = 0.82                  # and its size then
POPUP_TILT = -2.0                   # and its turn, in degrees
POPUP_OUT_SCALE = 0.9               # the size it shrinks to as it goes
TABS_W = 128
TAB_W, TAB_W_HOVER, TAB_H, TAB_H_SMALL = 114, 121, 42, 36
POPUP_W = 460
NUM_ACCENT = "#0070f0"              # a list row's number, where the row has no colour of its own
NUM_POP_SCALE = 0.6
NUM_POP_TILT = -14.0
EDIT_PAD = (14, 12)                 # the edit panel's padding: sides, top and bottom
EDIT_POINTER_X = 43                 # its pointer's tip, from the panel's left edge
EDIT_POINTER_H = 10                 # and how far the tip stands above the panel
EDIT_RISE = (-10.0, 0.94)           # where it comes in from: dy, scale
EDIT_SINK = (-8.0, 0.95)            # and where it goes
EDIT_ORIGIN_X = 41
H_EDIT_FIELD = 38
R_EDIT_FIELD = 11

# ── Motion (ms) ─────────────────────────────────────────────────────────
MS_SHEET_IN = 320
MS_SHEET_OUT = 180
MS_SCRIM_IN = 200
MS_SHEET_RISE = 60                  # px the sheet rises on opening
MS_SHEET_SINK = 40                  # px it sinks on closing
MS_POPUP_IN = 340
MS_POPUP_OUT = 150
MS_POPUP_SCRIM = 160
MS_POPUP_STICKER_DELAY = 120
MS_PLATE = 380
MS_FADE_UP = 300
MS_FADE_UP_DELAY = 80
MS_ROW_IN = 320
MS_ROW_STAGGER = 32
MS_ROW_DELAY = 60
MS_STICKER_IN = 560
MS_STICKER_DELAY = 60
MS_STICKER_BOP = 340
MS_SWITCH_KNOB = 340
MS_SWITCH_TRACK = 260
MS_KEY_IN = 240
MS_KEY_OUT = 300
MS_KEY_POP = 280
MS_KEY_PRESS = 90
MS_KEY_HOVER = 120
MS_SUB_ON = 320
MS_SUB_OFF = 260
MS_TAB = 260
MS_TAB_HOVER = 160
MS_TAB_DOT = 320
MS_TAB_DOT_DELAY = 80
MS_CARD_IN = 260
MS_CARD_OUT = 320
MS_HEAD_BOP = 400
MS_NUMBER = 360
MS_STAR = 420
MS_DEAL = 320
MS_DEAL_STAGGER = 40
MS_DROP = 260
MS_CREW = 420
MS_CREW_SLIDE = 320
MS_EDITOR_IN = 280
MS_EDITOR_OUT = 150
MS_EDITOR_KEY = 300
MS_EDITOR_STAGGER = 28
MS_ROW_NEW = 360
MS_FLIP = 280                       # rows sliding to their new places
MS_DRAG_SLIDE = 320                 # neighbours sliding into a dragged item's gap (the shelf's)
MS_EDITOR_KEY_DELAY = 60            # before an opened editor's first key comes in
MS_ROW_OUT = 180
MS_LISTEN = 900
MS_THEME = 320
MS_TOAST = 260
MS_TOAST_FADE = 160


def _bezier(x1: float, y1: float, x2: float, y2: float) -> QEasingCurve:
    curve = QEasingCurve(QEasingCurve.BezierSpline)
    curve.addCubicBezierSegment(QPointF(x1, y1), QPointF(x2, y2), QPointF(1.0, 1.0))
    return curve


def ease_out() -> QEasingCurve:
    """cubic-bezier(.22, 1, .36, 1): settling."""
    return _bezier(0.22, 1.0, 0.36, 1.0)


def ease_pop() -> QEasingCurve:
    """cubic-bezier(.34, 1.56, .64, 1): springy overshoot."""
    return _bezier(0.34, 1.56, 0.64, 1.0)


def ease_plate() -> QEasingCurve:
    """cubic-bezier(.34, 1.4, .64, 1): plates and editors."""
    return _bezier(0.34, 1.4, 0.64, 1.0)


def ease_slide() -> QEasingCurve:
    """cubic-bezier(.4, 0, .2, 1): a piece sliding from one place to
    another (the crew's toons)."""
    return _bezier(0.4, 0.0, 0.2, 1.0)


def ease_css() -> QEasingCurve:
    """CSS `ease`, cubic-bezier(.25, .1, .25, 1): what an animation with no
    timing function uses (key pop, colour cross-fades)."""
    return _bezier(0.25, 0.1, 0.25, 1.0)


def ease_css_out() -> QEasingCurve:
    """CSS `ease-out`, cubic-bezier(0, 0, .58, 1)."""
    return _bezier(0.0, 0.0, 0.58, 1.0)


def ease_css_in() -> QEasingCurve:
    """CSS `ease-in`, cubic-bezier(.42, 0, 1, 1): closing."""
    return _bezier(0.42, 0.0, 1.0, 1.0)


def ease_css_in_out() -> QEasingCurve:
    """CSS `ease-in-out`, cubic-bezier(.42, 0, .58, 1): the listening key's dip."""
    return _bezier(0.42, 0.0, 0.58, 1.0)


# ── Themed colours ──────────────────────────────────────────────────────
@dataclass(frozen=True)
class Tokens:
    is_dark: bool
    # Sheet: the logo-blue table with its dot grid
    sheet: QColor
    dot: QColor
    lip: QColor                 # the drop under paper pieces on the sheet
    chip: QColor                # idle game keys, idle tabs, hint button
    chip_hover: QColor
    # Paper
    paper: QColor
    tx: QColor
    tx2: QColor
    ln: QColor                  # dashed dividers
    # Soft keys
    kbg: QColor                 # face
    kbd: QColor                 # edge and lip
    ktx: QColor                 # label
    key_hover: QColor           # white in light; one shade up in dark
    sel: QColor                 # pressed-in / selected face
    seld: QColor
    sel_ink: QColor
    sel_sub: QColor             # an option's description while selected
    primary_hover: QColor
    off: QColor                 # switch off, disabled Play
    offd: QColor
    knob: QColor
    knob_lip: QColor
    edge: QColor                # dashed outlines, rings, dotted sub-row rule
    field: QColor               # inputs
    field_edge: QColor
    field_focus: QColor
    field_bad: QColor               # the edge of an input whose value is refused
    # Plates
    plate: QColor
    plate_ink: QColor
    plate_lip: QColor
    plate_hero: QColor
    plate_hero_ink: QColor
    plate_hero_lip: QColor
    # Actions
    play: QColor
    play_edge: QColor
    play_ink: QColor
    play_hover: QColor
    play_busy: QColor
    warn: QColor
    warn_edge: QColor
    warn_ink: QColor
    warn_hover: QColor
    warn_tint: QColor
    warn_tint_ink: QColor
    danger: QColor
    danger_edge: QColor
    danger_hover: QColor
    danger_ink: QColor
    danger_text: QColor
    ok: QColor
    ok_text: QColor
    session_on: QColor
    session_idle: QColor
    focus: QColor
    link: QColor
    link_hover: QColor
    sel_text: QColor            # a picked item's name (.p-look.on, .p-pose.on): --seld,
                                # #6ab4ff in dark (demo-dark.css)
    path_ink: QColor            # install paths on the Games page
    # Layers
    scrim: QColor
    sheet_shadow: QColor        # the 8 px lip under sheets and popups
    sticker_edge: QColor
    sticker_drop: QColor
    toast_bg: QColor
    toast_ink: QColor
    toast_ring: QColor          # transparent in light
    toast_lip: QColor
    logo_bg: QColor
    logo_lip: QColor
    scroll_thumb: QColor
    # Game banners
    ttr_banner: QColor
    ttr_lip: QColor
    ttr_accent: QColor
    cc_banner: QColor
    cc_lip: QColor
    cc_accent: QColor
    # Logs pane
    log_bg: QColor
    log_edge: QColor
    log_tx: QColor
    log_ts: QColor
    log_hover: QColor           # a line under the pointer
    tag_dot_ring: QColor        # round a tag key's dot
    menu_shadow: QColor         # the lip under a drop key's list
    jump_edge: QColor           # the "N new lines" key over the Logs pane
    jump_lip: QColor


_SHARED = dict(
    sel=QColor("#0070f0"), seld=QColor("#0054b8"), sel_ink=QColor("#ffffff"),
    sel_sub=QColor("#e6f1ff"), primary_hover=QColor("#1a82ff"),
    plate=QColor("#0077ff"), plate_ink=QColor("#ffffff"), plate_lip=QColor("#0054b8"),
    play=QColor("#ffcc33"), play_edge=QColor("#d99a00"), play_ink=QColor("#3d2a00"),
    play_hover=QColor("#ffd95c"), play_busy=QColor("#ffe08a"),
    warn=QColor("#ff9500"), warn_edge=QColor("#c76f00"), warn_ink=QColor("#2e1a00"),
    warn_hover=QColor("#ffab33"),
    danger=QColor("#d13c3c"), danger_edge=QColor("#a82c2c"),
    danger_hover=QColor("#e04a4a"), danger_ink=QColor("#ffffff"),
    ok=QColor("#22b455"), session_on=QColor("#6dff9c"), session_idle=QColor("#bcd6f7"),
    focus=QColor("#ffcc33"), dot=rgba(255, 255, 255, 0.10),
    scroll_thumb=rgba(128, 128, 128, 0.45),
    ttr_banner=QColor("#1d5fc4"), ttr_lip=QColor("#0054b8"), ttr_accent=QColor("#3399ff"),
    cc_banner=QColor("#7a3a12"), cc_lip=QColor("#8a380b"), cc_accent=QColor("#ff8f4d"),
    log_tx=QColor("#d5dde8"), log_ts=QColor("#8fa3bd"),
    log_hover=rgba(255, 255, 255, 0.08), jump_lip=rgba(0, 0, 0, 0.45),
)

_LIGHT = Tokens(
    is_dark=False,
    sheet=QColor("#0077ff"), lip=QColor("#0054b8"),
    chip=rgba(0, 36, 100, 0.38), chip_hover=rgba(0, 36, 100, 0.52),
    paper=QColor("#ffffff"), tx=QColor("#0b2a4a"), tx2=QColor("#4a6585"),
    ln=QColor("#d3e3f6"),
    kbg=QColor("#edf5ff"), kbd=QColor("#b5d2f5"), ktx=QColor("#0b3d7a"),
    key_hover=QColor("#ffffff"),
    off=QColor("#dbe6f3"), offd=QColor("#bccde2"),
    knob=QColor("#ffffff"), knob_lip=rgba(0, 0, 0, 0.16),
    edge=QColor("#b5d2f5"), field=QColor("#ffffff"), field_edge=QColor("#b5d2f5"),
    field_focus=QColor("#0070f0"), field_bad=QColor("#d13c3c"),
    plate_hero=QColor("#ffffff"), plate_hero_ink=QColor("#0b2a4a"),
    plate_hero_lip=rgba(0, 0, 0, 0.30),
    warn_tint=QColor("#fff1dc"), warn_tint_ink=QColor("#4a2c00"),
    danger_text=QColor("#b02a2a"), ok_text=QColor("#157a36"),
    link=QColor("#0054b8"), link_hover=QColor("#0077ff"), path_ink=QColor("#14532d"),
    sel_text=QColor("#0054b8"),
    scrim=rgba(0, 22, 66, 0.62), sheet_shadow=rgba(0, 18, 56, 0.55),
    sticker_edge=QColor("#ffffff"), sticker_drop=rgba(11, 42, 74, 0.25),
    toast_bg=QColor("#ffffff"), toast_ink=QColor("#0b2a4a"),
    toast_ring=rgba(0, 0, 0, 0.0), toast_lip=rgba(0, 18, 56, 0.50),
    logo_bg=QColor("#ffffff"), logo_lip=QColor("#0054b8"),
    log_bg=QColor("#0a1a30"), log_edge=QColor("#06101f"),
    tag_dot_ring=rgba(11, 42, 74, 0.35), menu_shadow=rgba(0, 18, 56, 0.35),
    jump_edge=QColor("#ffffff"),
    **_SHARED,
)

_DARK = Tokens(
    is_dark=True,
    sheet=QColor("#0068e6"), lip=QColor("#003f94"),
    chip=rgba(0, 26, 80, 0.45), chip_hover=rgba(0, 26, 80, 0.60),
    paper=QColor("#0f1d36"), tx=QColor("#e8f1ff"), tx2=QColor("#9db4d6"),
    ln=QColor("#263c63"),
    kbg=QColor("#1b3360"), kbd=QColor("#071226"), ktx=QColor("#d6e6ff"),
    key_hover=QColor("#24406f"),
    off=QColor("#273a5c"), offd=QColor("#13213b"),
    knob=QColor("#c9dcf7"), knob_lip=rgba(0, 0, 0, 0.16),
    edge=QColor("#4468a8"), field=QColor("#0a1629"), field_edge=QColor("#4468a8"),
    field_focus=QColor("#3399ff"), field_bad=QColor("#ff7575"),
    plate_hero=QColor("#0f1d36"), plate_hero_ink=QColor("#e8f1ff"),
    plate_hero_lip=rgba(0, 0, 0, 0.45),
    warn_tint=rgba(255, 149, 0, 0.16), warn_tint_ink=QColor("#ffd9a3"),
    danger_text=QColor("#ff9b9b"), ok_text=QColor("#6fe08a"),
    link=QColor("#6ab4ff"), link_hover=QColor("#6ab4ff"), path_ink=QColor("#8fe0a8"),
    sel_text=QColor("#6ab4ff"),
    scrim=rgba(0, 22, 66, 0.66), sheet_shadow=rgba(0, 0, 0, 0.70),
    sticker_edge=QColor("#4468a8"), sticker_drop=rgba(0, 0, 0, 0.35),
    toast_bg=QColor("#1b3360"), toast_ink=QColor("#e8f1ff"),
    toast_ring=QColor("#4468a8"), toast_lip=QColor("#000000"),
    logo_bg=QColor("#0f1d36"), logo_lip=QColor("#003f94"),
    log_bg=QColor("#060f20"), log_edge=QColor("#030812"),
    tag_dot_ring=rgba(0, 0, 0, 0.0), menu_shadow=rgba(0, 0, 0, 0.55),
    jump_edge=QColor("#4468a8"),
    **_SHARED,
)


@lru_cache(maxsize=2)
def tokens(is_dark: bool) -> Tokens:
    """The one accessor: every themed colour for light or dark."""
    return _DARK if is_dark else _LIGHT


def switch_edge(accent) -> QColor:
    """A switch's edge and lip while on: 78 % accent, 22 % black."""
    return mix(accent, "#000000", 0.22)


def plate_lip(plate) -> QColor:
    """A coloured plate's lip: 72 % plate, 28 % black."""
    return mix(plate, "#000000", 0.28)


def number_edge(color) -> QColor:
    """A keyset number key's edge and lip: 76 % colour, 24 % black."""
    return mix(color, "#000000", 0.24)


class _Callable(types.ModuleType):
    def __call__(self, is_dark: bool) -> Tokens:
        return tokens(is_dark)


sys.modules[__name__].__class__ = _Callable
