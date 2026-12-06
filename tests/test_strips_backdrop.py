"""The strip background (float_strip_backdrop): nothing, a shadow behind the
whole row, or one solid bar that also takes the clicks on it."""
import os
from dataclasses import replace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QRegion
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from tests.test_strips_controller import (            # noqa: F401  (fixtures)
    Backend, Keymaps, Launcher, Settings, Strategy, WIDS, _session_with_ids,
    model, rig, settle,
)
from tests.test_strips_shaped import Shaped
from utils import settings_keys as sk
from utils.strips import backdrop as B
from utils.strips import layout as L
from utils.strips import paint, tokens
from utils.strips.model import StripModel, WebEmblem
from utils.strips.strip_surface import StripSurface
from utils.strips.strip_widget import MARGIN, StripWidget

MAGENTA = QColor(255, 0, 255)
FLOSSBUD = StripModel(name="Flossbud", accent="#4a8fe7", species="rabbit")
CLIENT = (100, 50, 800, 600)


@pytest.fixture(autouse=True)
def _app(qapp):
    yield qapp


# -- the setting ---------------------------------------------------------------

def test_stored_strings():
    assert sk.FLOAT_STRIP_BACKDROP == "float_strip_backdrop"
    assert sk.FLOAT_STRIP_BACKDROP_OPACITY == "float_strip_backdrop_opacity"
    assert sk.FLOAT_STRIP_BACKDROP_VALUES == ("none", "shadow", "solid", "blur")
    assert sk.FLOAT_STRIP_BACKDROP_DEFAULT == "none"
    assert sk.FLOAT_STRIP_BACKDROP_OPACITY_DEFAULT == 70


@pytest.mark.parametrize("raw,want", [
    ("none", "none"), ("shadow", "shadow"), ("solid", "solid"),
    ("blur", "none"),            # no platform draws one yet
    ("SOLID", "none"), ("", "none"), (None, "none"), (3, "none"), (["solid"], "none"),
])
def test_a_stored_background_is_one_this_platform_draws(raw, want):
    assert B.normalize(raw) == want


def test_blur_is_kept_for_a_platform_that_has_it():
    assert sk.normalize_float_strip_backdrop("blur", ("none", "blur")) == "blur"
    assert sk.normalize_float_strip_backdrop("solid", ("none", "blur")) == "none"
    assert "blur" not in B.available()
    assert B.available()[0] == "none"


@pytest.mark.parametrize("raw,want", [
    (70, 70), (20, 20), (100, 100), (5, 20), (150, 100), (-3, 20),
    ("55", 55), (47.6, 48), ("abc", 70), (None, 70), (float("nan"), 70),
    (float("inf"), 70), ([50], 70), (True, 20),
])
def test_a_stored_opacity_is_kept_in_range(raw, want):
    assert sk.normalize_float_strip_backdrop_opacity(raw) == want


def test_defaults_are_registered(tmp_path, monkeypatch):
    monkeypatch.setenv("TTMT_CONFIG_DIR", str(tmp_path))
    from utils.settings_manager import SettingsManager
    sm = SettingsManager()
    assert sm.get(sk.FLOAT_STRIP_BACKDROP) == "none"
    assert sm.get(sk.FLOAT_STRIP_BACKDROP_OPACITY) == 70


# -- painting --------------------------------------------------------------------

def render(kind="none", opacity=70, style="neon", scale=1.0, grip=0.0, model=FLOSSBUD,
           base=MAGENTA, client_width=None):
    w = StripWidget()
    w.set_style(style)
    w.set_scale(scale)
    w.set_client_width(client_width)
    w.set_model(model)
    w.set_backdrop(kind, opacity)
    if grip:
        w._grip_present, w._grip_opacity = True, grip
    image = QImage(w.size(), QImage.Format_ARGB32)
    image.fill(base)
    p = QPainter(image)
    w.render_strip(p)
    p.end()
    return w, image


def px(image, x, y) -> QColor:
    return image.pixelColor(int(x), int(y))


def near(a: QColor, b, tol=3) -> bool:
    b = QColor(b)
    return all(abs(x - y) <= tol for x, y in ((a.red(), b.red()), (a.green(), b.green()),
                                               (a.blue(), b.blue())))


def blend(colour: str, alpha: float, base=MAGENTA) -> QColor:
    c = QColor(colour)
    return QColor(round(c.red() * alpha + base.red() * (1 - alpha)),
                  round(c.green() * alpha + base.green() * (1 - alpha)),
                  round(c.blue() * alpha + base.blue() * (1 - alpha)))


def gap_point(w) -> QPoint:
    """Between keysets 2 and 3, half way down the row."""
    two, three = w.block_rect(L.KEYSET, 2), w.block_rect(L.KEYSET, 3)
    return QPoint(int((two.right() + three.left()) / 2), int(two.center().y()))


def grip_room_centre(w) -> QPoint:
    """The middle of the grip's room: no block shadow reaches there."""
    return w.grip_rect().center().toPoint()


@pytest.mark.parametrize("style", ["neon", "flat"])
def test_none_paints_exactly_what_the_strips_always_painted(style):
    plain = StripWidget()
    plain.set_style(style)
    plain.set_model(FLOSSBUD)
    image = QImage(plain.size(), QImage.Format_ARGB32)
    image.fill(MAGENTA)
    p = QPainter(image)
    plain.render_strip(p)
    p.end()
    _w, none = render("none", style=style)
    assert none == image
    # The corners and the grip's room show the game.
    assert px(none, 1, 1) == MAGENTA
    assert px(none, *grip_room_centre(_w).toTuple()) == MAGENTA


@pytest.mark.parametrize("style", ["neon", "flat"])
def test_shadow_darkens_the_row_and_round_it_and_stops_at_the_window_edge(style):
    w, none = render("none", style=style)
    _w, shadow = render("shadow", style=style)
    g = gap_point(w)
    # Between two blocks: much darker than the blocks' own shadows make it.
    assert px(shadow, g.x(), g.y()).red() < px(none, g.x(), g.y()).red() - 60
    # Just above the row: darker; the hue is the game's (only black was added).
    box = w.row_box_rect()
    above = px(shadow, g.x(), box.top() - 2)
    assert above.red() < 230 and above.green() == 0 and above.red() == above.blue()
    # The window's edges: untouched, nothing is cut off there.
    assert px(shadow, g.x(), 0) == MAGENTA
    assert px(shadow, g.x(), shadow.height() - 1) == MAGENTA
    assert px(shadow, 0, g.y()) == MAGENTA
    # With the grip hidden its room stays clear; as the grip fades in the
    # shadow reaches over it.
    room = grip_room_centre(w)
    assert px(shadow, room.x() + 4, room.y()).red() > 200
    _w, faded_in = render("shadow", style=style, grip=1.0)
    assert px(faded_in, room.x() + 4, room.y()).red() < 150


@pytest.mark.parametrize("style,colour", [("neon", B.SOLID_NEON), ("flat", B.SOLID_FLAT)])
@pytest.mark.parametrize("opacity", [20, 70, 100])
def test_solid_is_one_bar_in_the_looks_colour_at_the_players_opacity(style, colour, opacity):
    w, image = render("solid", opacity, style)
    room = grip_room_centre(w)
    assert near(px(image, room.x(), room.y()), blend(colour, opacity / 100.0))
    bar = w.backdrop_rect()
    box = w.row_box_rect()
    pad = B.SOLID_PAD
    assert bar == box.adjusted(-pad, -pad, pad, pad)
    # The padding above the grip's room, where no block casts a shadow: the
    # bar again.
    assert near(px(image, room.x(), box.top() - pad / 2), blend(colour, opacity / 100.0))
    # Past the bar and its shadow: the game.
    g = gap_point(w)
    assert px(image, 1, 1) == MAGENTA
    assert px(image, g.x(), 0) == MAGENTA


def test_solid_bar_has_the_blocks_corner_family():
    for style in (tokens.NEON_STYLE, tokens.FLAT_STYLE):
        assert B.solid_radius(style, 1.0) == style.radius + B.SOLID_PAD


@pytest.mark.parametrize("style", ["neon", "flat"])
def test_badges_and_the_open_ring_are_drawn_over_the_bar(style):
    m = replace(FLOSSBUD, web=(WebEmblem(site="toonhq", state="popped_out", open=True),))
    w, none = render("none", style=style, model=m)
    _w, solid = render("solid", 100, style=style, model=m)
    block = w.block_rect("web:toonhq")
    assert block is not None
    # The popped-out badge hangs past the emblem's top-right: the same pixel
    # with and without the bar.
    badge = QPointF(block.right() + 4 - 6.5, block.top() - 4 + 6.5).toPoint()
    assert near(px(solid, badge.x(), badge.y()), px(none, badge.x(), badge.y()), 4)


@pytest.mark.parametrize("kind", ["shadow", "solid"])
def test_neon_halos_are_not_cut_by_the_background(kind):
    m = FLOSSBUD
    w, none = render("none", style="neon", model=m)
    _w, other = render(kind, 100, style="neon", model=m)
    lit = w.block_rect(L.KEYSET, 1)
    # The lit keyset's halo just outside its edge is painted over the
    # background: bluer than the background is there by itself.
    halo = QPoint(int(lit.center().x()), int(lit.top() - 2))
    c = px(other, halo.x(), halo.y())
    _w, unlit = render(kind, 100, style="neon", model=replace(m, active=0))
    bare = px(unlit, halo.x(), halo.y())
    assert c.blue() > c.red() and c.blue() >= bare.blue() + 10


def test_the_backdrop_follows_the_size_and_the_narrow_collapse():
    wide, _ = render("solid", scale=1.0)
    big, _ = render("solid", scale=1.5)
    narrow, _ = render("solid", scale=1.0, client_width=300)
    for w in (wide, big, narrow):
        pad = tokens.snap(B.SOLID_PAD, w.device_scale()) * w.scale()
        assert w.backdrop_rect() == w.row_box_rect().adjusted(-pad, -pad, pad, pad)
        # Always inside the strip's margin: the strip keeps its size.
        assert QRectF(0, 0, w.width(), w.height()).contains(w.backdrop_rect())
    assert narrow.backdrop_rect().width() < wide.backdrop_rect().width()
    assert big.backdrop_rect().width() > wide.backdrop_rect().width()


def test_no_backdrop_changes_the_strips_size_or_its_rows_place():
    sizes = {k: render(k)[0] for k in ("none", "shadow", "solid")}
    assert len({(w.size().width(), w.size().height()) for w in sizes.values()}) == 1
    assert len({w.row_offset().toTuple() for w in sizes.values()}) == 1


def test_the_glow_fits_the_margin():
    assert B.GLOW_REACH <= MARGIN
    assert B.SOLID_PAD + paint.SHADOW_REACH <= MARGIN + 2.0


# -- input and shape ---------------------------------------------------------------

def _union(rects) -> QRegion:
    region = QRegion()
    for r in rects:
        region = region.united(QRegion(r))
    return region


@pytest.mark.parametrize("kind", ["none", "shadow"])
def test_none_and_shadow_take_input_on_the_blocks_only(qapp, kind):
    w, _ = render(kind)
    plain, _ = render("none")
    assert w.input_rects() == plain.input_rects()
    region = _union(w.input_rects())
    assert not region.contains(gap_point(w))
    assert not region.contains(grip_room_centre(w))
    assert w.backdrop_rect() is None


def test_solid_takes_input_on_the_whole_bar(qapp):
    w, _ = render("solid")
    region = _union(w.input_rects())
    bar = w.backdrop_rect().toAlignedRect()
    for p in (gap_point(w), grip_room_centre(w), bar.topLeft() + QPoint(8, 2),
              bar.bottomRight() - QPoint(8, 2)):
        assert region.contains(p), p
    assert not region.contains(QPoint(1, 1))
    assert not region.contains(QPoint(bar.center().x(), bar.top() - 3))


def test_solid_is_part_of_the_window_shape_without_a_compositor(qapp):
    w, _ = render("solid")
    plain, _ = render("none")
    shape, plain_shape = w.shape_region(), plain.shape_region()
    for p in (gap_point(w), grip_room_centre(w)):
        assert shape.contains(p) and not plain_shape.contains(p)
    # The bar's rounded corner is not a square one.
    bar = w.backdrop_rect().toAlignedRect()
    assert not shape.contains(bar.topLeft())


def test_shadow_adds_nothing_to_the_shape(qapp):
    w, _ = render("shadow")
    plain, _ = render("none")
    assert w.shape_region() == plain.shape_region()


def test_set_backdrop_reports_a_change_only_once(qapp):
    w = StripWidget()
    assert w.set_backdrop("none", 70) is False
    assert w.set_backdrop("solid") is True
    assert w.set_backdrop("solid", 70) is False
    assert w.set_backdrop("solid", 40) is True
    assert w.backdrop_opacity() == pytest.approx(0.40)
    assert w.set_backdrop("nonsense") is True and w.backdrop() == "none"
    assert w.backdrop_opacity() == pytest.approx(0.40)    # kept for the next solid


# -- the surface ---------------------------------------------------------------------

@pytest.fixture
def surface_rig(qapp):
    made = []

    def _make(strategy=None):
        from tests.test_strips_surface import Backend as SurfaceBackend, Strategy as SurfaceStrategy
        strategy = strategy or SurfaceStrategy()
        backend = SurfaceBackend()
        surface = StripSurface(strategy, backend, 1.0)
        surface.set_game_window("4242")
        surface.set_model(FLOSSBUD)
        surface.place(CLIENT)
        for _ in range(4):
            QApplication.processEvents()
        made.append(surface)
        return surface, strategy, backend

    yield _make
    for s in made:
        s.hide()
        s.deleteLater()


def test_solid_grows_the_live_input_region_and_none_gives_it_back(surface_rig):
    surface, _strategy, backend = surface_rig()
    assert surface.is_presented()
    room = grip_room_centre(surface.strip)
    assert not backend.last.contains(room)
    n = len(backend.regions)
    surface.set_backdrop("solid", 70)
    assert len(backend.regions) == n + 1               # applied at once
    assert backend.last.contains(room)
    assert backend.last.contains(gap_point(surface.strip))
    surface.set_backdrop("solid", 40)                  # opacity only: same region
    assert backend.last.contains(room)
    surface.set_backdrop("shadow")
    assert not backend.last.contains(room)
    assert not backend.last.contains(gap_point(surface.strip))


def test_a_hidden_strip_takes_no_input_even_with_a_solid_bar(surface_rig):
    surface, _strategy, backend = surface_rig()
    surface.set_backdrop("solid")
    surface.conceal()
    assert backend.last.isEmpty()
    surface.place(CLIENT)
    for _ in range(4):
        QApplication.processEvents()
    assert backend.last.contains(grip_room_centre(surface.strip))


def test_solid_grows_the_shape_without_a_compositor(surface_rig):
    strategy = Shaped(shaped=True)
    surface, strategy, _backend = surface_rig(strategy)
    room = grip_room_centre(surface.strip)
    assert not strategy.shapes[-1].contains(room)
    surface.set_backdrop("solid")
    assert strategy.shapes[-1].contains(room)
    surface.set_backdrop("none")
    assert not strategy.shapes[-1].contains(room)


def test_solid_on_a_gated_strip_is_cut_by_the_visible_mask(surface_rig):
    """Windows and macOS: what covers the strip also takes away its input."""
    surface, _strategy, backend = surface_rig()
    surface.set_backdrop("solid")
    keep = QRegion(QRect(0, 0, surface.width() // 2, surface.height()))
    surface.set_visible_region(keep)
    room = grip_room_centre(surface.strip)
    assert not backend.last.contains(room)               # covered: no input there
    assert backend.last.contains(QPoint(surface.width() // 4, room.y()))
    surface.set_visible_region(None)
    assert backend.last.contains(room)


# -- live, through the settings ------------------------------------------------------

def test_the_background_comes_from_settings_and_applies_live(rig, capsys):
    settings = Settings(**{sk.FLOAT_STRIP_BACKDROP: "shadow"})
    _session, controller, _rects = rig(settings=settings, size=None)
    follower = controller.follower
    assert follower.backdrop() == ("shadow", 70)
    assert {s.strip.backdrop() for s in follower.surfaces().values()} == {"shadow"}
    settings.set(sk.FLOAT_STRIP_BACKDROP, "solid")
    settle()
    assert {s.strip.backdrop() for s in follower.surfaces().values()} == {"solid"}
    settings.set(sk.FLOAT_STRIP_BACKDROP_OPACITY, 35)
    settle()
    assert {round(s.strip.backdrop_opacity(), 2) for s in follower.surfaces().values()} == {0.35}
    assert "[Strips] backdrop=solid:35%" in capsys.readouterr().out
    settings.set(sk.FLOAT_STRIP_BACKDROP, "blur")       # none here: reads as none
    settle()
    assert follower.backdrop()[0] == "none"
    settings.set(sk.FLOAT_STRIP_BACKDROP_OPACITY, "junk")
    settle()
    assert follower.backdrop() == ("none", 70)


def test_bad_stored_values_start_as_the_defaults(rig):
    settings = Settings(**{sk.FLOAT_STRIP_BACKDROP: 42,
                           sk.FLOAT_STRIP_BACKDROP_OPACITY: "lots"})
    _session, controller, _rects = rig(settings=settings, size=None)
    assert controller.follower.backdrop() == ("none", 70)


def test_a_new_strip_starts_with_the_background(rig):
    settings = Settings(**{sk.FLOAT_STRIP_BACKDROP: "solid",
                           sk.FLOAT_STRIP_BACKDROP_OPACITY: 55})
    _session, controller, _rects = rig(settings=settings, size=None)
    surface = controller.follower.add("999")
    assert surface.strip.backdrop() == "solid"
    assert surface.strip.backdrop_opacity() == pytest.approx(0.55)
    controller.follower.remove("999")


def test_the_stamp_names_the_background(capsys, qapp, monkeypatch):
    from utils.strips import follow
    monkeypatch.setattr(follow, "_stamped", False)
    from tests.test_strips_surface import Backend as SurfaceBackend, Strategy as SurfaceStrategy
    f = follow.StripFollower(SurfaceStrategy(), SurfaceBackend(), geometry_fn=lambda wid: None,
                             scale=1.0)
    f.set_backdrop("solid", 60)
    f.start()
    out = capsys.readouterr().out
    f.shutdown()
    line = [l for l in out.splitlines() if l.startswith("[Strips] attach=")][0]
    assert line.split(" backdrop=")[1].split()[0] == "solid:60%"


def test_on_windows_and_macos_the_arbiter_makes_the_bar_take_the_click(surface_rig):
    """The gate platforms have no input shape: a cursor poll flips the whole
    strip window between click-through and not, from the same input region.
    Fed the strip's region, it holds the bar for solid and lets it through
    otherwise."""
    from utils.overlay.cursor_arbiter import CursorRegionArbiter
    surface, _strategy, backend = surface_rig()
    where = {"pos": (0, 0)}
    flips = {}
    arbiter = CursorRegionArbiter(lambda: where["pos"], lambda key: (0, 0),
                                  lambda key, t: flips.__setitem__(key, t))

    def transparent_at(point):
        arbiter.set_region("strip", backend.last)
        where["pos"] = (point.x(), point.y())
        arbiter.tick()
        return flips["strip"]

    room, gap = grip_room_centre(surface.strip), gap_point(surface.strip)
    block = surface.strip.block_rect(L.KEYSET, 2).center().toPoint()
    for kind in ("none", "shadow"):
        surface.set_backdrop(kind)
        assert transparent_at(room) and transparent_at(gap), kind
        assert not transparent_at(block), kind
    surface.set_backdrop("solid")
    assert not transparent_at(room) and not transparent_at(gap)
    assert not transparent_at(block)
    assert transparent_at(QPoint(1, 1))
