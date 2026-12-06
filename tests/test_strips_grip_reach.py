"""The move grip comes wherever the pointer is in the strip's reach.

Live on GNOME (2026-12-06) the grip came only once the pointer touched a
block: the hidden grip and the gaps between blocks take no input, so a player
going for the grip's spot from the right got nothing until Enable's right
edge. The grip now follows the pointer itself (one shared poll), over the
row, the grip's room and a few px around them, without taking input there.
"""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QPoint, QPointF
from PySide6.QtWidgets import QApplication, QWidget

from utils.strips import layout as L
from utils.strips import strip_widget as SW
from utils.strips.model import StripModel
from utils.strips.strip_widget import GRIP_LINGER_MS, GRIP_REACH, StripWidget

FLOSSBUD = StripModel(name="Flossbud", accent="#4a8fe7", species="rabbit")


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


@pytest.fixture
def strip(qapp):
    host = QWidget()
    host.resize(700, 140)
    w = StripWidget(host)
    w.set_style("neon")
    w.set_model(FLOSSBUD)
    w.move(20, 20)
    w.set_reduced_motion_fn(lambda: True)      # no fades: states settle at once
    clock = Clock()
    w.set_clock(clock)
    host.show()
    QApplication.processEvents()
    yield w, clock
    w.set_grip_armed(False)
    host.close()
    host.deleteLater()


def glob(w, local) -> QPoint:
    return w.mapToGlobal(QPointF(local).toPoint())


def far(w) -> QPoint:
    return glob(w, QPointF(w._box_rect().center().x(), w._box_rect().bottom() + 60))


def test_the_reach_is_the_row_the_grip_and_a_margin(strip):
    w, _clock = strip
    reach, box, k = w.reach_rect(), w._box_rect(), w.scale()
    assert reach == box.adjusted(-GRIP_REACH * k, -GRIP_REACH * k, GRIP_REACH * k, GRIP_REACH * k)
    assert reach.contains(w.grip_rect())
    two, three = w.block_rect(L.KEYSET, 2), w.block_rect(L.KEYSET, 3)
    assert reach.contains(QPointF((two.right() + three.left()) / 2, two.center().y()))


@pytest.mark.parametrize("where", ["grip", "gap", "below", "right"])
def test_an_armed_strip_shows_the_grip_anywhere_in_its_reach(strip, where):
    w, _clock = strip
    w.set_grip_armed(True)
    box, k = w._box_rect(), w.scale()
    two, three = w.block_rect(L.KEYSET, 2), w.block_rect(L.KEYSET, 3)
    local = {
        "grip": w.grip_rect().center(),          # the hidden grip's own spot
        "gap": QPointF((two.right() + three.left()) / 2, two.center().y()),
        "below": QPointF(box.center().x(), box.bottom() + (GRIP_REACH - 1) * k),
        "right": QPointF(box.right() + (GRIP_REACH - 1) * k, box.center().y()),
    }[where]
    assert not w.grip_shown()
    w._grip_tick(glob(w, local))
    assert w.grip_shown() and w.grip_opacity() == 1.0
    # ...and it takes input only now that it is there.
    assert any(r.contains(w.grip_rect().center().toPoint()) for r in w.input_rects())


def test_outside_the_reach_nothing_comes(strip):
    w, _clock = strip
    w.set_grip_armed(True)
    w._grip_tick(far(w))
    assert not w.grip_shown()
    assert not any(r.contains(w.grip_rect().center().toPoint()) for r in w.input_rects())


def test_a_strip_that_is_not_on_screen_never_brings_it(strip):
    w, _clock = strip
    assert not w.grip_armed()
    w._grip_tick(glob(w, w.grip_rect().center()))
    assert not w.grip_shown()


def test_it_lingers_then_goes_once_the_pointer_is_out_of_reach(strip):
    w, clock = strip
    w.set_grip_armed(True)
    w._grip_tick(glob(w, w.block_rect(L.NAME).center()))
    assert w.grip_shown()
    w._grip_tick(far(w))
    clock.t += (GRIP_LINGER_MS - 50) / 1000.0
    w._grip_tick(far(w))
    assert w.grip_shown()                        # still travelling
    w._grip_tick(glob(w, w.grip_rect().center()))  # back in reach: the wait restarts
    clock.t += 1.0
    w._grip_tick(far(w))
    clock.t += (GRIP_LINGER_MS - 50) / 1000.0
    w._grip_tick(far(w))
    assert w.grip_shown()
    clock.t += 0.1
    w._grip_tick(far(w))
    assert not w.grip_shown()


def test_one_pointer_read_serves_every_strip(qapp, monkeypatch):
    poll = SW._ReachPoll()
    reads = []
    poll._cursor_fn = lambda: reads.append(1) or QPoint(0, 0)
    seen = []

    class Fake(QWidget):
        def _grip_tick(self, pos):
            seen.append(pos)

    a, b = Fake(), Fake()
    poll.add(a)
    poll.add(b)
    poll._tick()
    assert len(reads) == 1 and len(seen) == 2
    poll.discard(a)
    poll.discard(b)
    assert not poll._timer.isActive()
    a.deleteLater()
    b.deleteLater()


def test_the_shared_poll_runs_only_while_some_strip_needs_it(strip):
    w, _clock = strip
    poll = SW.reach_poll()
    assert not poll.watching(w)
    w.set_grip_armed(True)
    assert poll.watching(w)
    w.set_grip_armed(False)
    assert not poll.watching(w)


def test_the_surface_arms_its_strip_only_while_it_presents_it(qapp):
    from utils.overlay.backend import OverlayBackend
    from utils.strips.attach import AttachStrategy
    from utils.strips.strip_surface import StripSurface

    class Backend(OverlayBackend):
        def apply_input_region(self, window, region):
            pass

    class Strategy(AttachStrategy):
        name = "test"
        logical_native = True

        def prepare(self, surface, backend):
            pass

        def attach(self, surface, backend, game_wid):
            return True

    surface = StripSurface(Strategy(), Backend(), 1.0)
    surface.set_game_window("4242")
    surface.set_model(FLOSSBUD)
    try:
        assert not surface.strip.grip_armed()
        surface.place((100, 50, 800, 600))
        for _ in range(4):
            QApplication.processEvents()
        assert surface.is_presented() and surface.strip.grip_armed()
        surface.conceal()                    # the game window moving
        assert not surface.strip.grip_armed()
    finally:
        surface.hide()
        surface.deleteLater()
