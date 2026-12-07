"""Motion for the toon look: timed values on the design's three easings, and
keyframe tracks for the squash-and-stretch moves.

Every helper goes instant when utils.motion.is_reduced() says so (Settings >
App > Reduce motion, or the system setting): the callback gets the end value
once, synchronously, and nothing is scheduled.

    motion.pop(widget, "knob", T.MS_SWITCH_KNOB, self._set_knob)
    motion.out(widget, "rise", T.MS_SHEET_IN, self._set_rise, on_done=...)

`key` names the thing being animated on that owner: starting it again
replaces the run in flight, so two runs never fight over one value.
"""
from __future__ import annotations

from typing import Callable

from PySide6.QtCore import QEasingCurve, QObject, QVariantAnimation

import utils.motion as app_motion
from utils.toonkit import tokens as T

_STORE = "_toon_motion"


def reduced() -> bool:
    return app_motion.is_reduced()


def _scale() -> float:
    # Tests set utils.motion._TEST_DURATION_SCALE to 0 to make every
    # animation land at once without switching reduced motion on.
    return float(getattr(app_motion, "_TEST_DURATION_SCALE", 1.0))


def stop(owner: QObject, key: str | None = None) -> None:
    """Stop the run named `key` on `owner` (every run when key is None).
    The value stays where it was."""
    store = getattr(owner, _STORE, None)
    if not store:
        return
    for k in ([key] if key is not None else list(store)):
        anim = store.pop(k, None)
        if anim is not None:
            anim.stop()
            anim.deleteLater()


def running(owner: QObject, key: str) -> bool:
    store = getattr(owner, _STORE, None)
    return bool(store and key in store)


def run(owner: QObject, key: str, ms: int, curve: QEasingCurve | None,
        on_value: Callable[[float], None], *, start: float = 0.0, end: float = 1.0,
        delay: int = 0, on_done: Callable[[], None] | None = None):
    """Drive on_value from `start` to `end` over `ms` on `curve` (linear when
    None), after `delay` ms during which the start value holds. Returns the
    animation, or None when it ran instantly."""
    stop(owner, key)
    scale = _scale()
    total = (ms + delay) * scale
    if reduced() or total <= 0:
        on_value(end)
        if on_done is not None:
            on_done()
        return None
    span = end - start
    lead = delay / float(ms + delay)
    anim = QVariantAnimation(owner)
    anim.setDuration(max(1, int(total)))
    anim.setStartValue(0.0)
    anim.setEndValue(1.0)

    def step(v) -> None:
        t = float(v)
        t = 0.0 if t <= lead else (t - lead) / (1.0 - lead)
        eased = curve.valueForProgress(t) if curve is not None else t
        on_value(start + span * eased)

    def finish() -> None:
        store = getattr(owner, _STORE, None)
        if store is not None and store.get(key) is anim:
            del store[key]
        anim.deleteLater()
        if on_done is not None:
            on_done()

    anim.valueChanged.connect(step)
    anim.finished.connect(finish)
    store = getattr(owner, _STORE, None)
    if store is None:
        store = {}
        setattr(owner, _STORE, store)
    store[key] = anim
    on_value(start)
    anim.start()
    return anim


def out(owner, key, ms, on_value, **kw):
    """Settle: cubic-bezier(.22, 1, .36, 1)."""
    return run(owner, key, ms, T.ease_out(), on_value, **kw)


def pop(owner, key, ms, on_value, **kw):
    """Spring past the end and back: cubic-bezier(.34, 1.56, .64, 1)."""
    return run(owner, key, ms, T.ease_pop(), on_value, **kw)


def plate(owner, key, ms, on_value, **kw):
    """The plates' gentler spring: cubic-bezier(.34, 1.4, .64, 1)."""
    return run(owner, key, ms, T.ease_plate(), on_value, **kw)


def ease(owner, key, ms, on_value, **kw):
    """CSS `ease`: colour cross-fades and the plain key pop."""
    return run(owner, key, ms, T.ease_css(), on_value, **kw)


def linear(owner, key, ms, on_value, **kw):
    return run(owner, key, ms, None, on_value, **kw)


class Keyframes:
    """A CSS keyframe track: stops at 0 .. 1, each a dict of numbers. As in
    CSS, each property runs between the stops that name it (a stop that
    leaves a property out does not hold it), and the easing applies to each
    of those spans. A property first named after 0, or last named before 1,
    holds that value to the end it is missing from.

        BOP = Keyframes([(0, dict(rot=8, dy=0, sx=1, sy=1)),
                         (.28, dict(rot=4, dy=3, sx=1.07, sy=.91)), ...])
        BOP.at(t, T.ease_css_out())   ->   {"rot": .., "dy": .., ...}
    """

    def __init__(self, stops: list[tuple[float, dict]]):
        self.tracks: dict[str, list[tuple[float, float]]] = {}
        for pos, values in sorted(stops, key=lambda s: s[0]):
            for k, v in values.items():
                self.tracks.setdefault(k, []).append((float(pos), float(v)))

    def start(self) -> dict:
        return {k: track[0][1] for k, track in self.tracks.items()}

    def end(self) -> dict:
        return {k: track[-1][1] for k, track in self.tracks.items()}

    def at(self, t: float, curve: QEasingCurve | None = None) -> dict:
        t = min(1.0, max(0.0, float(t)))
        out = {}
        for k, track in self.tracks.items():
            if t <= track[0][0]:
                out[k] = track[0][1]
                continue
            value = track[-1][1]
            for (p0, v0), (p1, v1) in zip(track, track[1:]):
                if t <= p1:
                    local = (t - p0) / (p1 - p0) if p1 > p0 else 1.0
                    if curve is not None:
                        local = curve.valueForProgress(local)
                    value = v0 + (v1 - v0) * local
                    break
            out[k] = value
        return out


def track(owner, key: str, ms: int, frames: Keyframes, curve: QEasingCurve | None,
          on_frame: Callable[[dict], None], *, delay: int = 0,
          on_done: Callable[[], None] | None = None):
    """Play a keyframe track; on_frame gets the interpolated values."""
    if reduced() or (ms + delay) * _scale() <= 0:
        stop(owner, key)
        on_frame(frames.end())
        if on_done is not None:
            on_done()
        return None
    return run(owner, key, ms, None, lambda t: on_frame(frames.at(t, curve)),
               delay=delay, on_done=on_done)
