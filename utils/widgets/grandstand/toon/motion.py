"""Whole-widget motion for the toon launcher's shelf (demo-launcher.css
cdIn, cdOut, keyPop, rowIn and .dl; demo-ui.css .cd.drop and .cd.run.fx),
built on the kit's moving layer (utils/toonkit/fx.py), whose names this
module passes on.
"""
from __future__ import annotations

from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QWidget

from utils import toonkit as tk
from utils.toonkit import tokens as T
from utils.toonkit.fx import (  # noqa: F401  (the shelf's code and tests reach them here)
    MARGIN, FxLayer, can_move, end, hold, layer_of, moving, paint_widget, picture, play,
    refresh, release,
)

DEAL_DX = 18               # rowIn: from opacity 0, 18 px to the right
DEAL_DELAY = 60            # .dl: 60 ms + 40 ms per place
MS_RUN_POP = 300           # .cd.run.fx

KEY_POP = tk.motion.Keyframes([(0.0, dict(s=1.0)), (0.5, dict(s=1.08)), (1.0, dict(s=1.0))])
# cdIn and cdOut. dy is the whole card's, its picked rest (3 px) included.
PICK_IN = tk.motion.Keyframes([(0.0, dict(dy=0, sx=1, sy=1)),
                               (0.55, dict(dy=5, sx=0.97, sy=0.94)),
                               (1.0, dict(dy=3, sx=1, sy=1))])
PICK_OUT = tk.motion.Keyframes([(0.0, dict(dy=3, sx=1, sy=1)),
                                (0.55, dict(dy=-4, sx=1.03, sy=1.03)),
                                (1.0, dict(dy=0, sx=1, sy=1))])


# ── the shelf's moves ─────────────────────────────────────────────────────

def deal_in(widget: QWidget, place: int) -> bool:
    """rowIn: from transparent and 18 px to the right, 320 ms out, starting
    60 ms + 40 ms per place (and held at the start until then)."""
    curve = T.ease_out()

    def frame(layer, _v, t):
        eased = curve.valueForProgress(t)
        layer.alpha = eased
        layer.dx = DEAL_DX * (1.0 - eased)

    return play(widget, "deal", T.MS_DEAL, None, None, frame,
                delay=DEAL_DELAY + place * T.MS_DEAL_STAGGER)


def key_pop(widget: QWidget, ms: int = T.MS_DROP) -> bool:
    """keyPop: the whole widget swells to 108 % and back (a dropped card
    260 ms, a card whose toon just went in 300 ms)."""
    def frame(layer, v, _t):
        layer.sx = layer.sy = v["s"]

    return play(widget, "pop", ms, KEY_POP, T.ease_css(), frame)


def pick(widget: QWidget, picked: bool, before: QPixmap, rest_dy: float) -> bool:
    """cdIn (260 ms, out) or cdOut (320 ms, pop): the card squashes into its
    pressed place or springs up out of it, fading from how it looked
    (`before`) to how it looks now. rest_dy is the picked card's own drop,
    which the live card already paints."""
    frames, ms, curve = ((PICK_IN, T.MS_CARD_IN, T.ease_out()) if picked
                         else (PICK_OUT, T.MS_CARD_OUT, T.ease_pop()))
    fade = T.ease_out()

    def frame(layer, v, t):
        layer.dy = v["dy"]
        layer.sx, layer.sy = v["sx"], v["sy"]
        layer.mix = fade.valueForProgress(t)

    return play(widget, "pick", ms, frames, curve, frame, before=before,
                before_dy=0.0 if picked else rest_dy,
                live_dy=rest_dy if picked else 0.0)
