"""The web panel group on the strip (web panels handoff, section 1): where it
sits and how wide it is, when it is left out, the narrow-window order, the
six emblem states in both looks, and the controller's wiring."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QColor, QPainter
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget

from utils.strips import layout as L
from utils.strips import tokens
from utils.strips.model import StripModel, WebEmblem
from utils.strips.strip_widget import StripWidget

BOTH = (WebEmblem("toonhq"), WebEmblem("ttrtracker"))
HQ_ONLY = (WebEmblem("toonhq"),)
TOON = StripModel(name="Flossbud", accent="#4a8fe7", species="rabbit")
NAME_W = 40.0


def lay(model, style=tokens.NEON_STYLE, collapse=L.FULL):
    return L.layout_strip(model, style, lambda _t: NAME_W, collapse)


def kinds(layout):
    return [b.kind for b in layout.blocks]


# ── layout ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("style, added, cc_less", [
    (tokens.NEON_STYLE, 78.0, 34.0),     # 2 x 28 + 6 + 6 + 4 separator + 6
    (tokens.FLAT_STYLE, 69.0, 31.0),     # 2 x 26 + 5 + 5 + 2 separator + 5
])
def test_the_group_adds_the_handoffs_widths(style, added, cc_less):
    plain = lay(TOON, style).width
    both = lay(TOON.with_(web=BOTH), style).width
    hq = lay(TOON.with_(web=HQ_ONLY), style).width
    assert both - plain == pytest.approx(added)
    assert both - hq == pytest.approx(cc_less)


def test_a_three_keyset_neon_strip_grows_from_373_to_451():
    assert lay(TOON).width == pytest.approx(373.0)
    assert lay(TOON.with_(web=BOTH)).width == pytest.approx(451.0)


def test_the_group_sits_between_the_keysets_and_enable_with_its_own_separator():
    layout = lay(TOON.with_(web=BOTH))
    assert kinds(layout)[-6:] == [L.ADD, L.SEPARATOR, "web:toonhq", "web:ttrtracker",
                                  L.SEPARATOR, L.ENABLE]
    hq, tk = layout.find("web:toonhq"), layout.find("web:ttrtracker")
    style = tokens.NEON_STYLE
    assert hq.rect.width() == tk.rect.width() == style.block == 28
    assert tk.rect.x() - hq.rect.right() == pytest.approx(style.gap)
    assert hq.rect.center().y() == pytest.approx(layout.height / 2)


def test_a_third_site_joins_the_group_one_emblem_wider():
    three = BOTH + (WebEmblem("bigbraintown"),)
    layout = lay(TOON.with_(web=three))
    assert kinds(layout)[-7:] == [L.ADD, L.SEPARATOR, "web:toonhq", "web:ttrtracker",
                                  "web:bigbraintown", L.SEPARATOR, L.ENABLE]
    style = tokens.NEON_STYLE
    tk, bb = layout.find("web:ttrtracker"), layout.find("web:bigbraintown")
    assert bb.rect.width() == style.block
    assert bb.rect.x() - tk.rect.right() == pytest.approx(style.gap)
    assert layout.width - lay(TOON.with_(web=BOTH)).width == pytest.approx(style.block + style.gap)
    assert L.web_site("web:bigbraintown") == "bigbraintown"


def test_with_nothing_to_draw_the_group_and_its_separator_are_left_out():
    assert kinds(lay(TOON.with_(web=()))) == kinds(lay(TOON))
    assert kinds(lay(TOON)).count(L.SEPARATOR) == 2


def test_emblems_take_the_pointer():
    layout = lay(TOON.with_(web=BOTH))
    for kind in ("web:toonhq", "web:ttrtracker"):
        block = layout.find(kind)
        assert kind in L.INTERACTIVE
        assert layout.hit(block.rect.center().x(), block.rect.center().y()) is block
    assert L.web_site("web:ttrtracker") == "ttrtracker" and L.web_site(L.KEYSET) is None


def test_narrow_windows_drop_the_name_then_the_group_then_the_keysets():
    model = TOON.with_(web=BOTH)
    full = lay(model).width
    no_name = lay(model, collapse=L.NO_NAME).width
    no_web = lay(model, collapse=L.NO_WEB).width
    minimal = lay(model, collapse=L.ACTIVE_SET_ONLY).width
    assert full > no_name > no_web > minimal
    margin = L.CLIENT_MARGIN

    def fit(client):
        return L.fit_strip(model, tokens.NEON_STYLE, lambda _t: NAME_W, client)

    assert fit(full + margin).collapse == L.FULL
    step = fit(full + margin - 1)
    assert step.collapse == L.NO_NAME and step.find("web:toonhq") is not None
    step = fit(no_name + margin - 1)
    assert step.collapse == L.NO_WEB and step.find("web:toonhq") is None
    assert [b.number for b in step.blocks if b.kind == L.KEYSET] == [1, 2, 3]
    assert kinds(step).count(L.SEPARATOR) == 2
    step = fit(no_web + margin - 1)
    assert step.collapse == L.ACTIVE_SET_ONLY
    assert [b.number for b in step.blocks if b.kind == L.KEYSET] == [1]


def test_the_strip_size_step_ignores_the_group():
    """Only the final collapsed row decides the size, and it has no group."""
    args = ("neon", "large", "large", 420.0, 1.0, 1.0)
    assert L.fitted_size(TOON.with_(web=BOTH), *args) == L.fitted_size(TOON, *args)


# ── painting ────────────────────────────────────────────────────────────────

MAGENTA = QColor(255, 0, 255)


class Host(QWidget):
    def paintEvent(self, _event):
        QPainter(self).fillRect(self.rect(), MAGENTA)


@pytest.fixture
def mount(qapp):
    hosts = []

    def _mount(model, style="neon", scale=1.0):
        host = Host()
        host.resize(700, 120)
        strip = StripWidget(host)
        strip.set_reduced_motion_fn(lambda: True)
        strip.set_style(style)
        strip.set_scale(scale)
        strip.set_model(model)
        strip.move(20, 20)
        host.show()
        QApplication.processEvents()
        hosts.append(host)
        return host, strip

    yield _mount
    for host in hosts:
        host.close()
        host.deleteLater()


def grab(host):
    QApplication.processEvents()
    return host.grab().toImage()


def px(image, strip, x, y):
    return image.pixelColor(strip.pos() + QPoint(int(x), int(y)))


def close(a, b, tolerance=12):
    b = QColor(b)
    return all(abs(x - y) <= tolerance for x, y in
               ((a.red(), b.red()), (a.green(), b.green()), (a.blue(), b.blue())))


def emblem_samples(image, strip, kind="web:toonhq"):
    """Pixels a quarter in from the emblem's left and right, mid height:
    on the image, clear of the spinner ring and the badges."""
    r = strip.block_rect(kind)
    cy = r.center().y()
    return [px(image, strip, r.x() + r.width() * f, cy) for f in (0.3, 0.5, 0.7)]


def model_with(state, enabled=True, open_=False, grey=None):
    if state == "open":                      # the docked window hangs under it
        state, open_ = "ready", True
    grey = (state == "not_connected") if grey is None else grey
    return TOON.with_(enabled=enabled, web=(WebEmblem("toonhq", state, open_, grey),
                                            WebEmblem("ttrtracker")))


@pytest.mark.parametrize("look", ["neon", "flat"])
def test_ready_is_the_emblem_in_full_colour(mount, look):
    host, strip = mount(model_with("ready"), look)
    samples = emblem_samples(grab(host), strip)
    assert any(max(c.red(), c.green(), c.blue()) - min(c.red(), c.green(), c.blue()) > 40
               for c in samples)                        # it has colour
    assert all(c != MAGENTA for c in samples)


@pytest.mark.parametrize("look", ["neon", "flat"])
def test_not_connected_is_grey_and_darker(mount, look):
    host, strip = mount(model_with("ready"), look)
    ready = emblem_samples(grab(host), strip)
    strip.set_model(model_with("not_connected"))
    grey = emblem_samples(grab(host), strip)
    for before, after in zip(ready, grey):
        assert abs(after.red() - after.green()) <= 2 and abs(after.green() - after.blue()) <= 2
        assert after.value() <= before.value()


@pytest.mark.parametrize("look", ["neon", "flat"])
def test_loading_is_darker_with_a_white_arc_on_top(mount, look):
    host, strip = mount(model_with("ready"), look)
    ready = emblem_samples(grab(host), strip)
    strip.set_model(model_with("loading"))
    image = grab(host)
    for before, after in zip(ready, emblem_samples(image, strip)):
        assert after.value() <= before.value() * 0.55 + 2       # brightness(.5)
    r = strip.block_rect("web:toonhq")
    top = px(image, strip, r.center().x(), r.y() + 1)
    assert close(top, "#ffffff", 40)                            # still: arc at the top


@pytest.mark.parametrize("look, ring", [("neon", "#61abff"), ("flat", "#ffffff")])
def test_open_has_a_ring_outside_the_circle(mount, look, ring):
    host, strip = mount(model_with("open"), look)
    image = grab(host)
    r = strip.block_rect("web:toonhq")
    assert close(px(image, strip, r.x() - 1, r.center().y()), ring, 40)
    strip.set_model(model_with("ready"))
    assert not close(px(grab(host), strip, r.x() - 1, r.center().y()), ring, 40)


@pytest.mark.parametrize("look, ring", [("neon", "#61abff"), ("flat", "#ffffff")])
@pytest.mark.parametrize("state", ["loading", "needs_you", "not_connected"])
def test_the_ring_is_drawn_whatever_else_the_site_is_doing(mount, look, ring, state):
    host, strip = mount(model_with(state, open_=True), look)
    image = grab(host)
    r = strip.block_rect("web:toonhq")
    assert close(px(image, strip, r.x() - 1, r.center().y()), ring, 40)
    if state == "needs_you":
        dot = px(image, strip, r.right() + 2 - 4.5, r.y() - 2 + 4.5)
        assert close(dot, tokens.WARNING, 16)
    if state == "not_connected":                       # the grey emblem inside it
        for c in emblem_samples(image, strip):
            assert abs(c.red() - c.green()) <= 2 and abs(c.green() - c.blue()) <= 2


@pytest.mark.parametrize("look", ["neon", "flat"])
def test_popped_out_while_not_connected_is_grey_with_the_badge(mount, look):
    host, strip = mount(model_with("popped_out", grey=True), look)
    image = grab(host)
    r = strip.block_rect("web:toonhq")
    for c in emblem_samples(image, strip):
        assert abs(c.red() - c.green()) <= 2 and abs(c.green() - c.blue()) <= 2
    bx, by = r.right() + 4 - 6.5, r.y() - 4 + 6.5
    assert close(px(image, strip, bx - 4, by + 3), tokens.BRAND_BLUE, 30)


@pytest.mark.parametrize("look", ["neon", "flat"])
def test_needs_you_is_an_amber_dot_at_the_top_right(mount, look):
    host, strip = mount(model_with("needs_you"), look)
    r = strip.block_rect("web:toonhq")
    dot = px(grab(host), strip, r.right() + 2 - 4.5, r.y() - 2 + 4.5)
    assert close(dot, tokens.WARNING, 16)


@pytest.mark.parametrize("look", ["neon", "flat"])
def test_popped_out_is_a_blue_badge_with_an_arrow(mount, look):
    host, strip = mount(model_with("popped_out"), look)
    image = grab(host)
    r = strip.block_rect("web:toonhq")
    bx, by = r.right() + 4 - 6.5, r.y() - 4 + 6.5       # the badge's centre
    assert close(px(image, strip, bx - 4, by + 3), tokens.BRAND_BLUE, 30)
    # The arrow's stroke is under a pixel wide at scale 1 (2.3 in a 24 box,
    # drawn 8 px): it lightens the blue rather than covering it.
    centre = px(image, strip, bx, by)
    assert centre.red() > 60 and centre.green() > QColor(tokens.BRAND_BLUE).green() + 30


@pytest.mark.parametrize("look", ["neon", "flat"])
@pytest.mark.parametrize("state", ["ready", "open", "not_connected", "needs_you",
                                   "loading", "popped_out"])
def test_a_disabled_toon_never_dims_the_group(mount, look, state):
    host, strip = mount(model_with(state), look)
    on = grab(host)
    strip.set_model(model_with(state, enabled=False))
    off = grab(host)
    for kind in ("web:toonhq", "web:ttrtracker"):
        r = strip.block_rect(kind).toAlignedRect().adjusted(-5, -5, 5, 5)
        for x in range(r.left(), r.right(), 3):
            for y in range(r.top(), r.bottom(), 3):
                assert px(on, strip, x, y) == px(off, strip, x, y), (kind, x, y)


def test_tooltips_follow_the_state(qapp):
    strip = StripWidget()
    for state, text in (("ready", "ToonHQ"), ("open", "ToonHQ"),
                        ("not_connected", "ToonHQ · not connected"),
                        ("needs_you", "ToonHQ · needs you"),
                        ("loading", "ToonHQ · loading"),
                        ("popped_out", "ToonHQ · in its own window")):
        strip.set_model(model_with(state))
        block = strip.strip_layout().find("web:toonhq")
        assert strip.tooltip_for(block) == text
    assert strip.tooltip_for(strip.strip_layout().find("web:ttrtracker")) == "TTR Tracker"


def test_the_spinner_turns_only_while_loading_shown_and_motion_allowed(mount):
    host, strip = mount(model_with("ready"))
    strip.set_reduced_motion_fn(lambda: False)
    strip.set_model(model_with("loading"))
    assert strip.is_spinning()
    strip._spin.setCurrentTime(225)                    # a quarter turn
    assert strip._spin_angle() == pytest.approx(90.0, abs=1.0)
    strip.set_model(model_with("ready"))
    assert not strip.is_spinning()
    strip.set_model(model_with("loading"))
    host.hide()
    assert not strip.is_spinning()
    host.show()
    QApplication.processEvents()
    assert strip.is_spinning()
    strip.set_reduced_motion_fn(lambda: True)
    strip.set_model(model_with("loading").with_(name="Other"))
    assert not strip.is_spinning() and strip._spin_angle() == 0.0


def test_a_click_reports_the_emblem_and_nudges_it(mount):
    host, strip = mount(model_with("ready"))
    seen = []
    strip.clicked.connect(lambda kind, n: seen.append((kind, n)))
    point = strip.block_rect("web:ttrtracker").center().toPoint()
    QTest.mousePress(strip, Qt.LeftButton, Qt.NoModifier, point)
    assert strip._nudged(strip.strip_layout().find("web:ttrtracker")).y() == \
        strip.strip_layout().find("web:ttrtracker").rect.y() + 1
    QTest.mouseRelease(strip, Qt.LeftButton, Qt.NoModifier, point)
    assert seen == [("web:ttrtracker", 0)]


def test_the_input_region_and_the_shape_cover_emblems_and_badges(mount):
    host, strip = mount(model_with("popped_out"))
    r = strip.block_rect("web:toonhq")
    assert any(rect.contains(r.center().toPoint()) for rect in strip.input_rects())
    shape = strip.shape_region()
    badge = QPointF(r.right() + 4 - 6.5, r.y() - 4 + 6.5).toPoint()
    assert shape.contains(r.center().toPoint()) and shape.contains(badge)
    strip.set_model(model_with("ready"))
    assert not strip.shape_region().contains(badge)


# ── the controller ──────────────────────────────────────────────────────────

from services.toon_session_fake import DEMO_KEYSET_IDS, FakeToonSession  # noqa: E402
from utils.overlay.backend import OverlayBackend  # noqa: E402
from utils.strips.attach import AttachStrategy  # noqa: E402
from utils.strips.controller import StripController  # noqa: E402
from utils.strips.follow import StripFollower  # noqa: E402
from utils.webpanels.panels import FakeWebPanels, WebPanels  # noqa: E402
from utils.webpanels import state as S  # noqa: E402

WIDS = ["101", "102", "103", "104"]      # 103 is Moe, the Corporate Clash toon


class _Backend(OverlayBackend):
    def apply_input_region(self, window, region):
        pass


class _Strategy(AttachStrategy):
    name = "test"
    logical_native = True


class _Settings:
    def __init__(self):
        self.values = {}

    def get(self, key, default=None):
        return self.values.get(key, default)

    def set(self, key, value):
        self.values[key] = value

    def on_change(self, cb):
        pass


def settle():
    for _ in range(4):
        QApplication.processEvents()


@pytest.fixture
def rig(qapp, monkeypatch):
    monkeypatch.setattr("utils.motion._TEST_DURATION_SCALE", 0.0)
    made = []

    def _rig(web=None):
        session = FakeToonSession.demo(window_ids=WIDS)
        rects = {wid: (100 + 900 * i, 50, 800, 600) for i, wid in enumerate(WIDS)}
        follower = StripFollower(_Strategy(), _Backend(), geometry_fn=rects.get, scale=1.0)
        controller = StripController(session, follower, keyset_ids=DEMO_KEYSET_IDS,
                                     size="small", settings_manager=_Settings(),
                                     web_panels=web)
        controller.start()
        follower.tracker.stop()
        follower.tracker.sample_now()
        follower.tracker.sample_now()
        settle()
        made.append((controller, web))
        return session, controller

    yield _rig
    for controller, web in made:
        controller.shutdown()
        if web is not None:
            web.shutdown()
    settle()


def fake_panels(**pins):
    return FakeWebPanels(_Settings(), pins=pins or {"toonhq": "ready", "ttrtracker": "ready"},
                         load_ms=10_000)


def web_of(controller, wid):
    return controller.follower.surface(wid).strip.model().web


def click(controller, wid, kind):
    strip = controller.follower.surface(wid).strip
    QTest.mouseClick(strip, Qt.LeftButton, Qt.NoModifier,
                     strip.block_rect(kind).center().toPoint())
    settle()


def test_every_strip_draws_its_games_sites(rig):
    _session, controller = rig(fake_panels())
    for wid in ("101", "102", "104"):
        assert web_of(controller, wid) == BOTH
    assert web_of(controller, "103") == HQ_ONLY         # Corporate Clash: ToonHQ only


@pytest.mark.parametrize("web", [None, "no engine"])
def test_without_an_engine_no_strip_draws_the_group(rig, web):
    _session, controller = rig(WebPanels(_Settings()) if web else None)
    for wid in WIDS:
        strip = controller.follower.surface(wid).strip
        assert web_of(controller, wid) == ()
        assert not any(L.web_site(b.kind) for b in strip.strip_layout().blocks)


def test_a_click_opens_under_that_emblem_and_a_second_closes(rig):
    web = fake_panels()
    _session, controller = rig(web)
    click(controller, "102", "web:toonhq")
    assert web.docked_all() == [("toonhq@1", "102")]           # Hector's own ToonHQ
    assert web_of(controller, "102")[0] == WebEmblem("toonhq", "ready", True, False)
    assert web_of(controller, "101")[0].open is False
    click(controller, "101", "web:toonhq")                     # toon 1's opens too
    assert web.docked_all() == [("toonhq@0", "101"), ("toonhq@1", "102")]
    assert web_of(controller, "102")[0].open is True
    click(controller, "101", "web:toonhq")
    assert web.docked_all() == [("toonhq@1", "102")]
    assert web_of(controller, "101")[0].open is False


def test_the_strips_give_each_toons_slot_and_name(rig):
    web = fake_panels()
    session, controller = rig(web)
    assert [(s.window_id, s.game, s.slot, s.name) for s in web.strips()] == [
        ("101", "ttr", 0, "Flossbud"), ("102", "ttr", 1, "Hector"),
        ("103", "cc", 2, "Moe"), ("104", "ttr", 3, "Linux")]
    seen = []
    web.strips_updated.connect(lambda: seen.append(1))
    session.update_toon("102", name="Hectorious")
    settle()
    assert web.toon_label("toonhq@1") == "Hectorious" and seen


def test_a_not_connected_emblem_opens_with_the_ring_on_grey(rig):
    web = fake_panels(toonhq="ready", ttrtracker="not_connected")
    _session, controller = rig(web)
    click(controller, "101", "web:ttrtracker")
    assert web_of(controller, "101")[1] == WebEmblem("ttrtracker", "not_connected", True, True)


def test_an_emblem_click_closes_the_strips_open_popover(rig):
    web = fake_panels()
    _session, controller = rig(web)
    controller._on_context("102", L.KEYSET, 1)
    settle()
    assert controller.popovers.open_tag("102") == "set:1"
    click(controller, "102", "web:ttrtracker")
    assert controller.popovers.open_tag("102") == ""
    assert web.docked_all() == [("ttrtracker@1", "102")]


def test_a_popover_opening_closes_the_web_window_docked_on_that_strip(rig):
    web = fake_panels()
    _session, controller = rig(web)
    click(controller, "101", "web:toonhq")
    click(controller, "102", "web:toonhq")
    controller._on_context("101", L.KEYSET, 1)                 # toon 1's strip
    settle()
    assert web.docked_all() == [("toonhq@1", "102")]
    controller._on_context("102", L.KEYSET, 1)
    settle()
    assert web.docked_all() == []
    assert web_of(controller, "102")[0].open is False


def test_switching_sites_off_removes_them_and_then_the_group(rig):
    web = fake_panels()
    _session, controller = rig(web)
    web.set_show_on_strips("ttrtracker", False)
    settle()
    assert web_of(controller, "101") == HQ_ONLY
    web.set_show_on_strips("toonhq", False)
    settle()
    layout = controller.follower.surface("101").strip.strip_layout()
    assert web_of(controller, "101") == ()
    assert [b.kind for b in layout.blocks].count(L.SEPARATOR) == 2


def test_a_closed_game_window_closes_the_window_docked_on_it(rig):
    web = fake_panels()
    session, controller = rig(web)
    click(controller, "101", "web:toonhq")
    click(controller, "102", "web:toonhq")
    session.remove_toon("102")
    settle()
    assert web.docked_all() == [("toonhq@0", "101")]
    assert web.state("toonhq@1").load == S.UNLOADED          # its page is freed


def test_a_ghost_cursor_presses_an_emblem(rig):
    web = fake_panels()
    _session, controller = rig(web)
    surface = controller.follower.surface("102")
    spot = surface.mapToGlobal(surface.strip.block_rect("web:toonhq").center().toPoint())
    assert controller.ghost_clicks.press(1, spot) is True      # slot 1 is Hector, 102
    settle()
    assert web.docked_all() == [("toonhq@1", "102")]


def test_the_web_controller_can_find_an_emblem_on_screen(rig):
    web = fake_panels()
    _session, controller = rig(web)
    surface = controller.follower.surface("104")
    local = surface.strip.block_rect("web:ttrtracker").toAlignedRect()
    rect = web.anchor_rect("ttrtracker", "104")
    assert rect is not None and rect.topLeft() == surface.mapToGlobal(local.topLeft())
    assert web.anchor_rect("ttrtracker", "103") is None        # not on a CC strip
    controller.shutdown()
    assert web.anchor_rect("toonhq", "101") is None


def test_a_replaced_controller_leaves_its_successors_anchor_alone(rig):
    web = fake_panels()
    _session, first = rig(web)
    second = StripController(FakeToonSession.demo(window_ids=WIDS),
                             StripFollower(_Strategy(), _Backend(), scale=1.0),
                             keyset_ids=DEMO_KEYSET_IDS, web_panels=web)
    first.shutdown()
    assert web.strip_host() is second._web_host
    second.shutdown()
    assert web.strip_host() is None
