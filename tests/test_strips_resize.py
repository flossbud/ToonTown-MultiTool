"""Strips the player resizes by a corner handle, and the places kept per
toon seat: one size for every strip, a dragged size shown as Custom, a
moved strip coming back where it was left, in this run or the next."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QRegion
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from services.toon_session_fake import FakeToonSession
from tests.test_strips_controller import (            # noqa: F401  (fixtures)
    Backend, Settings, Strategy, WIDS, rig, settle,
)
from utils import settings_keys as sk
from utils.strips import layout as L
from utils.strips import position as P
from utils.strips.model import StripModel
from utils.strips.strip_surface import StripSurface
from utils.strips.strip_widget import (DRAG_THRESHOLD, HANDLE_GAP, HANDLE_TIP,
                                       StripWidget)

FLOSSBUD = StripModel(name="Flossbud", accent="#4a8fe7", species="rabbit")
MAGENTA = QColor(255, 0, 255)


@pytest.fixture(autouse=True)
def _app(qapp):
    yield qapp


# -- the settings -------------------------------------------------------------------

@pytest.mark.parametrize("raw,want", [
    (None, None), (1.375, 1.375), (0.5, 0.8), (3, 1.75), (1, 1.0), ("1.2", None),
    (True, None), (float("nan"), None), (float("-inf"), None), ([1.2], None),
    (1.23456, 1.235),
])
def test_a_stored_dragged_size(raw, want):
    assert sk.normalize_float_strip_size_custom(raw) == want


def test_the_factor_is_the_dragged_size_else_the_preset():
    assert sk.float_strip_factor("large", None) == 1.5
    assert sk.float_strip_factor("large", 1.1) == 1.1
    assert sk.float_strip_factor("nonsense", "junk") == 1.25


@pytest.mark.parametrize("raw,want", [
    ({"0": {"fx": 0.25, "fy": 1.0}}, {0: {"fx": 0.25, "fy": 1.0}}),
    ({"1": {"fx": -2, "fy": 7}}, {1: {"fx": 0.0, "fy": 1.0}}),        # kept in range
    ({"4": {"fx": 0, "fy": 0}}, {}),                                  # no such seat
    ({"-1": {"fx": 0, "fy": 0}}, {}),
    ({"x": {"fx": 0, "fy": 0}, "2": "here"}, {}),
    ({"0": {"fx": "left", "fy": 0}}, {}), ({"0": {"fx": float("nan"), "fy": 0}}, {}),
    ({"0": {"fx": True, "fy": 0}}, {}), ({"0": {"fy": 0.5}}, {}),
    ([1, 2], {}), ("places", {}), (None, {}), (42, {}),
    ({3: {"fx": 0.5, "fy": 0.5}}, {3: {"fx": 0.5, "fy": 0.5}}),
])
def test_stored_places(raw, want):
    assert sk.normalize_float_strip_places(raw) == want


def test_places_are_stored_as_json_with_string_seats():
    stored = sk.float_strip_places_for_storage({2: {"fx": 0.123456, "fy": 1}, 9: {"fx": 0, "fy": 0}})
    assert stored == {"2": {"fx": 0.1235, "fy": 1.0}}
    assert sk.normalize_float_strip_places(stored) == {2: {"fx": 0.1235, "fy": 1.0}}


def test_defaults_are_registered(tmp_path, monkeypatch):
    monkeypatch.setenv("TTMT_CONFIG_DIR", str(tmp_path))
    from utils.settings_manager import SettingsManager
    sm = SettingsManager()
    assert sm.get(sk.FLOAT_STRIP_SIZE_CUSTOM) is None
    assert sm.get(sk.FLOAT_STRIP_PLACES) == {}


# -- the size ladder ----------------------------------------------------------------

def test_the_ladder_is_the_presets_under_the_size_then_the_size():
    assert L.size_ladder(1.5) == (1.0, 1.25, 1.5)
    assert L.size_ladder(1.4) == (1.0, 1.25, 1.4)
    assert L.size_ladder(1.75) == (1.0, 1.25, 1.5, 1.75)
    assert L.size_ladder(0.8) == (0.8,)
    assert L.size_ladder(1.0) == (1.0,)


def test_a_dragged_size_steps_down_on_a_narrow_window_and_back_up():
    m, look = FLOSSBUD, "neon"
    wide = L.needed_width(m, look, 1.6, 1.0, 1.0) + 50
    assert L.fitted_factor(m, look, 1.6, 1.6, wide, 1.0, 1.0) == 1.6
    narrow = L.needed_width(m, look, 1.25, 1.0, 1.0) + 1
    assert L.fitted_factor(m, look, 1.6, 1.6, narrow, 1.0, 1.0) == 1.25
    assert L.fitted_factor(m, look, 1.6, 1.25, wide, 1.0, 1.0) == 1.6      # back up
    # The smallest rung stays, whatever the width (the collapse goes on).
    assert L.fitted_factor(m, look, 0.8, 0.8, 10, 1.0, 1.0) == 0.8


def test_the_largest_factor_that_fits():
    m = FLOSSBUD
    width = L.needed_width(m, "neon", 1.3, 1.0, 1.0)
    got = L.largest_fitting_factor(m, "neon", width, 1.0, 1.0, 0.8, 1.75)
    assert 1.29 <= got <= 1.301
    assert L.largest_fitting_factor(m, "neon", 10_000, 1.0, 1.0, 0.8, 1.75) == 1.75
    assert L.largest_fitting_factor(m, "neon", 10, 1.0, 1.0, 0.8, 1.75) == 0.8


def test_preset_names_still_step_as_before():
    width = L.needed_width(FLOSSBUD, "neon", 1.25, 1.0, 1.0) + 1
    assert L.fitted_size(FLOSSBUD, "neon", "large", "large", width, 1.0, 1.0) == "medium"


# -- the corner handle on the widget ---------------------------------------------------

def strip(style="neon", shown=False, scale=1.0):
    w = StripWidget()
    w.set_style(style)
    w.set_scale(scale)
    w.set_model(FLOSSBUD)
    if shown:
        w._grip_present, w._grip_opacity = True, 1.0
    return w


def paint(w, base=MAGENTA) -> QImage:
    image = QImage(w.size(), QImage.Format_ARGB32)
    image.fill(base)
    p = QPainter(image)
    w.render_strip(p)
    p.end()
    return image


def _union(rects) -> QRegion:
    region = QRegion()
    for r in rects:
        region = region.united(QRegion(r))
    return region


@pytest.mark.parametrize("style", ["neon", "flat"])
def test_the_handle_comes_and_goes_with_the_grip(style):
    hidden, shown = strip(style), strip(style, shown=True)
    centre = shown.handle_rect().center().toPoint()
    assert paint(hidden).pixelColor(centre) == MAGENTA                # nothing painted
    assert paint(shown).pixelColor(centre) != MAGENTA
    assert not _union(hidden.input_rects()).contains(centre)          # no input
    assert _union(shown.input_rects()).contains(centre)
    assert not hidden.shape_region().contains(centre)
    assert shown.shape_region().contains(centre)
    assert shown.on_handle(QPointF(centre)) and not hidden.on_handle(QPointF(centre))


@pytest.mark.parametrize("style", ["neon", "flat"])
@pytest.mark.parametrize("scale", [1.0, 1.25, 1.75])
def test_the_handle_sits_under_the_grip_flush_right_and_never_on_it(style, scale):
    w = strip(style, shown=True, scale=scale)
    handle, grip, row_box = w.handle_rect(), w.grip_rect(), w.row_box_rect()
    assert not handle.intersects(grip)
    assert handle.right() == pytest.approx(grip.right())
    assert handle.top() == pytest.approx(grip.bottom() + HANDLE_GAP * scale, abs=1.0)
    assert w.rect().contains(w.handle_hit_rect().toAlignedRect())
    # The box kept inside the game window covers it but is no wider than the
    # row and the grip's room; the reach covers its hit area.
    box = w._box_rect()
    assert box.contains(handle) and box.width() == pytest.approx(row_box.width())
    assert w.reach_rect().contains(w.handle_hit_rect())
    # A press beside the grip's bottom edge goes to the grip, not the handle.
    assert not w.on_handle(grip.center())


def test_box_size_at_matches_the_strip_at_that_scale():
    w = strip()
    for scale in (0.8, 1.0, 1.137, 1.4, 1.75):
        other = strip(scale=scale)
        box = other.box_size()
        assert w.box_size_at(scale, None) == (box.width(), box.height(),
                                               other.row_size().width())
    assert w.scale() == 1.0                                         # untouched


def test_the_handle_never_moves_the_row():
    hidden, shown = strip(), strip(shown=True)
    assert hidden.size() == shown.size() and hidden.row_offset() == shown.row_offset()


def test_a_press_on_the_handle_becomes_a_resize_after_the_threshold(qapp):
    w = strip(shown=True)
    w.show()
    seen = []
    w.resize_started.connect(lambda p: seen.append("start"))
    w.resize_moved.connect(lambda p: seen.append("move"))
    w.resize_finished.connect(lambda: seen.append("end"))
    clicked = []
    w.clicked.connect(lambda *a: clicked.append(a))
    at = w.handle_rect().center().toPoint()
    QTest.mousePress(w, Qt.LeftButton, Qt.NoModifier, at)
    QTest.mouseMove(w, at + QPoint(int(DRAG_THRESHOLD) - 1, 0))
    assert seen == [] and not w.is_resizing()
    QTest.mouseMove(w, at + QPoint(20, 2))
    assert seen == ["start", "move"] and w.is_resizing()
    w._grip_tick(QPointF(5000, 5000))           # the pointer far away: it stays
    assert w.grip_shown()
    QTest.mouseRelease(w, Qt.LeftButton, Qt.NoModifier, at + QPoint(20, 2))
    assert seen[-1] == "end" and not w.is_resizing()
    assert clicked == []                         # never a block click
    w.close()


def test_a_double_click_on_the_handle_asks_for_the_settings_size(qapp):
    w = strip(shown=True)
    w.show()
    asked, moved = [], []
    w.size_reset_requested.connect(lambda: asked.append(1))
    w.reset_requested.connect(lambda: moved.append(1))
    QTest.mouseDClick(w, Qt.LeftButton, Qt.NoModifier, w.handle_rect().center().toPoint())
    assert asked == [1] and moved == []
    w.close()


def test_the_handle_has_its_own_cursor_and_tooltip(qapp):
    w = strip(shown=True)
    w.show()
    QTest.mouseMove(w, w.handle_rect().center().toPoint())
    assert w.cursor().shape() == Qt.SizeFDiagCursor
    QTest.mouseMove(w, w.grip_rect().center().toPoint())
    assert w.cursor().shape() == Qt.OpenHandCursor
    assert "resize" in HANDLE_TIP
    w.close()


def test_a_hidden_strip_ends_a_resize(qapp):
    w = strip(shown=True)
    w.show()
    ended = []
    w.resize_finished.connect(lambda: ended.append(1))
    at = w.handle_rect().center().toPoint()
    QTest.mousePress(w, Qt.LeftButton, Qt.NoModifier, at)
    QTest.mouseMove(w, at + QPoint(30, 0))
    w.hide()
    assert ended == [1] and not w.is_resizing()


# -- the surface: a live resize -------------------------------------------------------

class _Backend:
    def apply_input_region(self, window, region):
        self.last = QRegion(region)


@pytest.fixture
def surface(qapp):
    made = []

    def _make(client=(100, 50, 1600, 900), factor=1.25):
        from tests.test_strips_move import Backend as MoveBackend, Strategy as MoveStrategy
        s = StripSurface(MoveStrategy(), MoveBackend(), 1.0)
        s.set_size_policy(factor, 1.0)
        s.set_game_window("4242")
        s.set_model(FLOSSBUD)
        s.strip.set_reduced_motion_fn(lambda: True)
        s.place(client)
        settle()
        made.append(s)
        return s

    yield _make
    for s in made:
        s.hide()
        s.deleteLater()
    settle()


def resize(s, dx, dy, steps=4):
    """The handle's resize signals as the widget sends them, global px."""
    press = QPointF(s.mapToGlobal(s.strip.handle_rect().center().toPoint()))
    s.strip.resize_started.emit(press)
    for i in range(1, steps + 1):
        s.strip.resize_moved.emit(press + QPointF(dx * i / steps, dy * i / steps))
    s.strip.resize_finished.emit()
    settle()


def test_a_resize_scales_the_whole_strip_and_keeps_the_default_place(surface):
    s = surface()
    before_w = s.strip.row_size().width()
    done, settled, dragging = [], [], []
    s.resized_by_player.connect(done.append)
    s.place_settled.connect(lambda: settled.append(1))
    s.dragging_changed.connect(dragging.append)
    resize(s, 120, 0)
    assert s.strip.row_size().width() > before_w
    assert done and done[0] > 1.25 and s.size_factor() == pytest.approx(done[0])
    assert s.strip.scale() == pytest.approx(done[0])
    assert s.place_on_client() is None                       # still top centre
    row_centre = s.box_rect().x() + s.strip.row_size().width() / 2
    assert abs(row_centre - (100 + 800)) <= 1
    assert dragging == [True, False] and settled == [1]


@pytest.mark.parametrize("dx", [30, 90, 210, -60])
def test_the_handle_stays_as_near_the_pointer_as_a_size_allows(surface, dx):
    """The blocks snap to whole device pixels, so the box grows in steps
    (up to ~13 px at once): the resize picks the size whose corner is
    nearest the pointer, and a moved strip grows from its top-left."""
    s = surface()
    s.set_place(P.Place(0.2, 0.5))
    settle()
    top_left = s.box_rect().topLeft()
    corner0 = s.box_rect().right() + 1
    press = QPointF(s.mapToGlobal(s.strip.handle_rect().center().toPoint()))
    s.strip.resize_started.emit(press)
    s.strip.resize_moved.emit(press + QPointF(dx, 0))
    assert s.box_rect().topLeft() == top_left
    want = corner0 + dx
    got = abs(s.box_rect().right() + 1 - want)
    best = min(abs(top_left.x() + s.strip.box_size_at(f / 1000.0, 1600)[0] - want)
               for f in range(800, 1751, 2))
    assert got <= best + 1.5
    s.strip.resize_finished.emit()
    assert s.place_on_client() is not None


def test_the_input_region_follows_a_resize(surface):
    """The grip stays shown through a resize, so the resize itself must cut
    the window's input again: a press on the grown strip's handle must not
    fall through to the game."""
    s = surface()
    s.strip.show_grip()
    settle()
    assert s._backend.last.contains(s.strip.handle_rect().center().toPoint())
    press = QPointF(s.mapToGlobal(s.strip.handle_rect().center().toPoint()))
    s.strip.resize_started.emit(press)
    s.strip.resize_moved.emit(press + QPointF(200, 0))
    assert s._backend.last.contains(s.strip.handle_rect().center().toPoint())   # live
    s.strip.resize_finished.emit()
    settle()
    handle = s.strip.handle_rect().center().toPoint()
    assert s._backend.last.contains(handle)
    assert s._backend.last.contains(s.strip.block_rect(L.ENABLE).center().toPoint())


@pytest.mark.parametrize("dx, want", [(5000, sk.FLOAT_STRIP_SIZE_CUSTOM_MAX),
                                      (-5000, sk.FLOAT_STRIP_SIZE_CUSTOM_MIN)])
def test_a_resize_stops_at_both_ends(surface, dx, want):
    s = surface()
    done = []
    s.resized_by_player.connect(done.append)
    resize(s, dx, 0)
    assert done == [pytest.approx(want)]
    assert s.client_logical().contains(s.box_rect())


def test_a_resize_stops_where_the_strip_no_longer_fits_its_window(surface):
    width = int(L.needed_width(FLOSSBUD, "neon", 1.4, 1.0, 1.0)) + 2
    s = surface(client=(100, 50, width, 600), factor=1.0)
    done = []
    s.resized_by_player.connect(done.append)
    resize(s, 5000, 0)
    assert 1.38 <= done[0] <= 1.41
    assert s.client_logical().contains(s.box_rect())


def test_no_size_line_per_step_one_at_the_end(surface, capsys):
    s = surface()
    capsys.readouterr()
    resize(s, 80, 0, steps=12)
    out = capsys.readouterr().out
    assert out.count("resized by the player") == 1
    assert " size " not in out


# -- the controller: one size for every strip ------------------------------------------

def _resize_strip(controller, wid, dx):
    surface = controller.follower.surface(wid)
    resize(surface, dx, 0)
    return surface


def test_the_dragged_strip_follows_live_and_the_others_on_release(rig):
    settings = Settings(**{sk.FLOAT_STRIP_SIZE: "small"})
    _session, controller, _rects = rig(settings=settings, size=None)
    follower = controller.follower
    surface = follower.surface("101")
    press = QPointF(surface.mapToGlobal(surface.strip.handle_rect().center().toPoint()))
    surface.strip.resize_started.emit(press)
    surface.strip.resize_moved.emit(press + QPointF(100, 0))
    live = surface.strip.scale()
    assert live > 1.0
    assert follower.surface("102").strip.scale() == 1.0          # not yet
    surface.strip.resize_finished.emit()
    settle()
    factor = settings.values[sk.FLOAT_STRIP_SIZE_CUSTOM]
    assert factor == pytest.approx(live, abs=1e-3)
    assert settings.values[sk.FLOAT_STRIP_SIZE] == "small"        # the preset stays
    for wid in WIDS:
        assert follower.surface(wid).strip.scale() == pytest.approx(factor, abs=1e-3)
    assert follower.custom_size() == pytest.approx(factor)


def test_a_double_click_on_a_handle_is_the_settings_size_again(rig):
    settings = Settings(**{sk.FLOAT_STRIP_SIZE: "small", sk.FLOAT_STRIP_SIZE_CUSTOM: 1.6})
    _session, controller, _rects = rig(settings=settings, size=None)
    assert controller.follower.surface("103").strip.scale() == pytest.approx(1.6)
    controller.follower.surface("103").size_reset_requested.emit()
    settle()
    assert settings.values[sk.FLOAT_STRIP_SIZE_CUSTOM] is None
    for wid in WIDS:
        assert controller.follower.surface(wid).strip.scale() == 1.0


def test_picking_a_preset_replaces_the_dragged_size(rig):
    settings = Settings(**{sk.FLOAT_STRIP_SIZE: "small", sk.FLOAT_STRIP_SIZE_CUSTOM: 1.6})
    _session, controller, _rects = rig(settings=settings, size=None)
    settings.set(sk.FLOAT_STRIP_SIZE, "large")
    settings.set(sk.FLOAT_STRIP_SIZE_CUSTOM, None)
    settle()
    assert {s.strip.scale() for s in controller.follower.surfaces().values()} == {1.5}


def test_a_resize_closes_whats_open_on_the_strip(rig):
    from tests.test_strips_controller import right_click
    _session, controller, _rects = rig(settings=Settings(), size=None)
    right_click(controller, "102", L.KEYSET, 2)
    assert controller.popovers.open_tag("102") == "set:2"
    _resize_strip(controller, "102", 60)
    assert controller.popovers.open_tag("102") == ""


def test_the_stamp_names_the_size_and_the_new_paths(capsys, monkeypatch):
    from tests.test_strips_surface import Backend as SB, Strategy as SS
    from utils.strips import follow
    monkeypatch.setattr(follow, "_stamped", False)
    f = follow.StripFollower(SS(), SB(), geometry_fn=lambda wid: None, scale=1.0)
    f.set_size("medium", 1.4)
    f.start()
    line = [l for l in capsys.readouterr().out.splitlines() if l.startswith("[Strips] attach=")][0]
    f.shutdown()
    assert " size=custom:1.4(medium) " in line
    assert line.rstrip().endswith("resize=corner places=seat") or " resize=corner places=seat" in line


# -- places kept per seat ---------------------------------------------------------------

def finish_slides():
    """Let a reset's slide (150 ms) end."""
    from utils.strips.strip_surface import RESET_SLIDE_MS
    QTest.qWait(RESET_SLIDE_MS + 120)
    settle()


def _drag_strip(controller, wid, dx, dy):
    from tests.test_strips_move import drag
    drag(controller.follower.surface(wid), dx, dy)


def test_a_moved_strip_is_kept_for_its_seat(rig):
    settings = Settings()
    _session, controller, _rects = rig(settings=settings, size=None)
    _drag_strip(controller, "102", 0, 400)
    stored = sk.normalize_float_strip_places(settings.values[sk.FLOAT_STRIP_PLACES])
    seat = controller.seat_of("102")
    assert seat == 1 and set(stored) == {1}
    place = controller.follower.surface("102").place_on_client()
    assert stored[1] == {"fx": pytest.approx(place.fx, abs=1e-4),
                         "fy": pytest.approx(place.fy, abs=1e-4)}


def test_a_seats_strip_comes_back_where_it_was_left_after_its_game_closes(rig):
    from dataclasses import replace
    settings = Settings()
    session, controller, rects = rig(settings=settings, size=None)
    _drag_strip(controller, "102", 0, 400)
    left = controller.follower.surface("102").place_on_client()
    state = session.toon("102")
    session.remove_toon("102")                     # seat 1's game closes
    settle()
    assert controller.follower.surface("102") is None
    rects["202"] = rects["102"]
    session.add_toon(replace(state, window_id="202"))    # and comes back
    settle()
    controller.follower.tracker.sample_now()
    controller.follower.tracker.sample_now()
    settle()
    back = controller.follower.surface("202")
    assert controller.seat_of("202") == 1
    assert back.place_on_client() == P.Place(pytest.approx(left.fx, abs=1e-3),
                                             pytest.approx(left.fy, abs=1e-3))
    assert back.box_rect().topLeft().y() > back.client_logical().top() + 300


def test_a_new_controller_with_the_same_settings_puts_the_strip_back(rig):
    settings = Settings()
    _session, controller, _rects = rig(settings=settings, size=None)
    _drag_strip(controller, "103", 300, 300)
    left = controller.follower.surface("103").place_on_client()
    controller.shutdown()
    settle()
    _session, again, _rects = rig(settings=settings, size=None)     # the next run
    back = again.follower.surface("103").place_on_client()
    assert back is not None
    assert (back.fx, back.fy) == (pytest.approx(left.fx, abs=1e-3),
                                  pytest.approx(left.fy, abs=1e-3))
    # The others were never moved: top centre.
    assert again.follower.surface("101").place_on_client() is None


def test_reset_strips_sends_every_strip_back_to_top_centre(rig):
    settings = Settings(**{sk.FLOAT_STRIP_SIZE: "small"})
    _session, controller, _rects = rig(settings=settings, size=None)
    _drag_strip(controller, "101", 200, 300)
    _drag_strip(controller, "104", -200, 300)
    _resize_strip(controller, "102", 100)
    assert len(sk.normalize_float_strip_places(settings.values[sk.FLOAT_STRIP_PLACES])) == 2
    settings.set(sk.FLOAT_STRIP_PLACES, {})              # what Settings > Reset strips writes
    settings.set(sk.FLOAT_STRIP_SIZE_CUSTOM, None)
    finish_slides()
    for wid in WIDS:
        surface = controller.follower.surface(wid)
        assert surface.place_on_client() is None, wid
        assert surface.strip.scale() == 1.0
    assert sk.normalize_float_strip_places(settings.values[sk.FLOAT_STRIP_PLACES]) == {}


def test_a_double_click_on_the_grip_forgets_that_seats_place(rig):
    settings = Settings()
    _session, controller, _rects = rig(settings=settings, size=None)
    _drag_strip(controller, "101", 200, 300)
    _drag_strip(controller, "103", 200, 300)
    controller.follower.surface("101").reset_place()
    finish_slides()
    stored = sk.normalize_float_strip_places(settings.values[sk.FLOAT_STRIP_PLACES])
    assert set(stored) == {2}


def test_bad_stored_places_start_at_top_centre(rig):
    settings = Settings(**{sk.FLOAT_STRIP_PLACES: {"0": "here", "1": {"fx": "x"}, "9": {"fx": 0, "fy": 0}}})
    _session, controller, _rects = rig(settings=settings, size=None)
    assert all(s.place_on_client() is None for s in controller.follower.surfaces().values())


def test_a_stored_place_lands_inside_the_window(rig):
    settings = Settings(**{sk.FLOAT_STRIP_PLACES: {"2": {"fx": 1.0, "fy": 1.0}}})
    _session, controller, _rects = rig(settings=settings, size=None)
    surface = controller.follower.surface("103")
    assert surface.place_on_client() == P.Place(1.0, 1.0)
    client = surface.client_logical()
    box = surface.box_rect()
    assert client.contains(box)
    assert box.right() == client.right() and box.bottom() == client.bottom()


def test_seats_are_kept_while_the_games_live():
    """A strip keeps its seat when an earlier game closes; a new one takes
    its session slot if free, else the lowest free seat."""
    from types import SimpleNamespace as NS
    from utils.strips.controller import StripController
    c = StripController.__new__(StripController)
    c._seats = {}
    toons = [NS(window_id="a", slot=0), NS(window_id="b", slot=1), NS(window_id="c", slot=2)]
    assert c._assign_seats(toons) == ["a", "b", "c"]
    assert c._seats == {"a": 0, "b": 1, "c": 2}
    # a closes: b and c move up a session slot, but keep their seats.
    c._assign_seats([NS(window_id="b", slot=0), NS(window_id="c", slot=1)])
    assert c._seats == {"b": 1, "c": 2}
    # A new game takes the free seat 0.
    c._assign_seats([NS(window_id="b", slot=0), NS(window_id="c", slot=1),
                     NS(window_id="d", slot=2)])
    assert c._seats["d"] == 0
