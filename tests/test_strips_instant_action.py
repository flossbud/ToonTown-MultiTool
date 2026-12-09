"""The strip's Instant action block: after Click Sync in the tool group, a
teal bolt, TTR strips only."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QColor
from PySide6.QtTest import QTest

from services.toon_session import INSTANT_NOTE_STRICT_OFF, ToonState
from services.toon_session_fake import FakeToonSession
from tests.test_strips_controller import WIDS, click, model, rig, settle  # noqa: F401
from tests.test_strips_widget import (  # noqa: F401  (fixtures)
    FLOSSBUD, MAGENTA, at, close, grab, mount, shade_only, themed_app,
)
from utils.strips import glyphs, paint, tokens
from utils.strips import layout as L
from utils.strips.controller import KeysetView, build_model
from utils.strips.strip_widget import INSTANT_ACTION_TIP

TEAL = "#2ec4c6"
ON = FLOSSBUD.with_(instant_action=True)
OFF = FLOSSBUD.with_(instant_action=False)


def _measure(text):
    return 7.0 * len(text)


# ── model ───────────────────────────────────────────────────────────────────

def _toon(game="ttr", **fields):
    base = dict(window_id="1", slot=0, game=game, name="Flossbud", species=None,
                dna=None, accent="#4a8fe7", keep_alive=True,
                click_sync=True, click_sync_supported=True, keyset_id="k1",
                counters_locked=False, beans=None, bank=None, tokens=None,
                laff=None, max_laff=None)
    base.update(fields)
    return ToonState(**base)


class _Keysets(KeysetView):
    def __init__(self):
        pass

    def hidden_numbers(self, game):
        return ()

    def visible_numbers(self, game):
        return (1, 2)

    def number_for(self, game, keyset_id):
        return 1

    def can_add(self, game):
        return True


def _build(toon):
    return build_model(toon, home=False, running=True, keep_alive_available=True,
                       click_sync_available=True, keysets=_Keysets())


def test_a_ttr_strip_carries_the_toons_flag_and_caveat():
    m = _build(_toon(instant_action=True, instant_action_note=INSTANT_NOTE_STRICT_OFF))
    assert (m.instant_action, m.instant_action_note) == (True, INSTANT_NOTE_STRICT_OFF)
    assert _build(_toon()).instant_action is False


def test_a_corporate_clash_strip_has_no_block():
    m = _build(_toon(game="cc", instant_action=True, instant_action_note="x"))
    assert (m.instant_action, m.instant_action_note) == (None, "")


def test_off_app_wide_no_strip_has_the_block():
    m = build_model(_toon(instant_action=True, instant_action_note="x"), home=False,
                    running=True, keep_alive_available=True, click_sync_available=True,
                    keysets=_Keysets(), instant_action_available=False)
    assert (m.instant_action, m.instant_action_note) == (None, "")


def test_a_strip_built_without_it_has_no_block():
    assert FLOSSBUD.instant_action is None
    assert L.INSTANT_ACTION not in L.tool_kinds(FLOSSBUD)


# ── layout ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("style", [tokens.NEON_STYLE, tokens.FLAT_STYLE])
def test_the_block_follows_click_sync_and_widens_the_row_by_one_block(style):
    without = L.layout_strip(FLOSSBUD, style, _measure)
    with_ = L.layout_strip(OFF, style, _measure)
    assert with_.width == pytest.approx(without.width + style.block + style.gap)
    kinds = [b.kind for b in with_.blocks]
    i = kinds.index(L.INSTANT_ACTION)
    assert kinds[i - 1] == L.CLICK_SYNC and kinds[i + 1] == L.SEPARATOR
    block = with_.find(L.INSTANT_ACTION).rect
    assert block.width() == block.height() == style.block
    sync = with_.find(L.CLICK_SYNC).rect
    assert block.left() == pytest.approx(sync.right() + style.gap)


def test_it_stands_alone_when_the_other_tools_are_off_app_wide():
    m = OFF.with_(keep_alive=None, click_sync=None)
    assert L.tool_kinds(m) == [L.INSTANT_ACTION]
    kinds = [b.kind for b in L.layout_strip(m, tokens.NEON_STYLE, _measure).blocks]
    assert kinds[kinds.index(L.INSTANT_ACTION) + 1] == L.SEPARATOR


@pytest.mark.parametrize("collapse", [L.FULL, L.NO_NAME, L.NO_WEB, L.ACTIVE_SET_ONLY])
def test_no_narrow_form_drops_it(collapse):
    lay = L.layout_strip(OFF, tokens.NEON_STYLE, _measure, collapse=collapse)
    assert lay.find(L.INSTANT_ACTION) is not None


def test_a_narrow_window_collapses_in_the_same_order_one_block_sooner(mount):
    """The row is one block wider, so the name goes at a client 34 px wider
    than before; the order (name, web group, keysets) is unchanged."""
    _host, plain = mount(FLOSSBUD, client_width=10_000)
    _host, wide = mount(OFF, client_width=10_000)
    extra = wide.row_size().width() - plain.row_size().width()
    assert extra == pytest.approx(tokens.NEON_STYLE.block + tokens.NEON_STYLE.gap)
    _host, strip = mount(OFF, client_width=320)
    assert strip.strip_layout().collapse > L.FULL
    assert strip.block_rect(L.INSTANT_ACTION) is not None


@pytest.mark.parametrize("style", [tokens.NEON_STYLE, tokens.FLAT_STYLE])
def test_a_column_holds_it_under_click_sync(style):
    lay = L.layout_column(OFF, style)
    kinds = [b.kind for b in lay.blocks]
    i = kinds.index(L.INSTANT_ACTION)
    assert kinds[i - 1] == L.CLICK_SYNC and kinds[i + 1] == L.SEPARATOR
    block, sync = lay.find(L.INSTANT_ACTION).rect, lay.find(L.CLICK_SYNC).rect
    assert block.top() == pytest.approx(sync.bottom() + style.gap)
    assert block.center().x() == pytest.approx(sync.center().x())


# ── paint ───────────────────────────────────────────────────────────────────

def test_neon_lit_is_a_teal_sign_with_a_halo(mount):
    host, strip = mount(ON, "neon")
    image = grab(host)
    rect = strip.block_rect(L.INSTANT_ACTION)
    assert close(at(image, strip, rect, 5, 5), TEAL)
    assert close(at(image, strip, rect, 14, 1), tokens.lt(TEAL, 62))
    halo = at(image, strip, rect, 14, -2)
    assert halo != MAGENTA and halo.green() > 20          # teal over magenta


def test_neon_unlit_has_no_halo(mount):
    host, strip = mount(OFF, "neon")
    image = grab(host)
    rect = strip.block_rect(L.INSTANT_ACTION)
    assert shade_only(at(image, strip, rect, 14, 31))         # shadow, no halo
    # body(TEAL): a dark teal, green and blue well above red, nowhere near lit.
    unlit = at(image, strip, rect, 6, 6)
    assert unlit.green() > 2 * unlit.red() and unlit.blue() > 2 * unlit.red()
    assert unlit.green() < 0x60


def test_flat_lit_and_unlit(mount):
    host, strip = mount(ON, "flat")
    assert close(at(grab(host), strip, strip.block_rect(L.INSTANT_ACTION), 4, 4), TEAL)
    host, strip = mount(OFF, "flat")
    assert close(at(grab(host), strip, strip.block_rect(L.INSTANT_ACTION), 4, 4),
                 tokens.dk(TEAL, 30))


def test_a_stopped_service_dims_it_like_the_other_tools(mount):
    host, strip = mount(ON.with_(running=False), "neon")
    lit = at(grab(host), strip, strip.block_rect(L.INSTANT_ACTION), 6, 6)
    assert close(lit, tokens.css_saturate_brightness(QColor(TEAL)))


def test_its_glyph_is_the_bolt_and_keep_alive_is_not(mount, monkeypatch):
    drawn = []
    real = glyphs.paint_bolt
    monkeypatch.setattr(glyphs, "paint_bolt",
                        lambda p, r, c: (drawn.append(round(r.width())), real(p, r, c)))
    host, strip = mount(ON, "neon")
    grab(host)
    assert drawn and set(drawn) == {round(tokens.NEON_STYLE.glyph_bolt)}
    # The glyph's white ink sits in the middle of the lit sign.
    image = grab(host)
    centre = strip.block_rect(L.INSTANT_ACTION).center()
    p = strip.pos() + QPoint(int(centre.x()), int(centre.y()))
    assert image.pixelColor(p).lightness() > 200


def test_its_accent_is_not_any_other_strip_colour():
    others = {tokens.KEEP_ALIVE, tokens.CLICK_SYNC, "#4fc95c",        # the old power green
              tokens.BRAND_BLUE, *tokens.SET_COLORS}
    assert tokens.INSTANT_ACTION.lower() not in {c.lower() for c in others}
    assert paint.StripPainter.tool_colour("instant_action") == tokens.INSTANT_ACTION


# ── interaction ─────────────────────────────────────────────────────────────

def test_a_click_reports_the_block(mount):
    host, strip = mount(OFF)
    clicks = []
    strip.clicked.connect(lambda kind, n: clicks.append((kind, n)))
    QTest.mouseClick(strip, Qt.LeftButton, Qt.NoModifier,
                     strip.block_rect(L.INSTANT_ACTION).center().toPoint())
    assert clicks == [(L.INSTANT_ACTION, 0)]
    rects = strip.input_rects()
    assert any(r.contains(strip.block_rect(L.INSTANT_ACTION).center().toPoint())
               for r in rects)


def test_the_tooltip_says_what_it_does_and_where_it_does_not(mount):
    _host, strip = mount(OFF)
    block = strip.strip_layout().find(L.INSTANT_ACTION)
    assert strip.tooltip_for(block) == (
        "Instant action: the Perform Action key is sent as a quick tap, never held.")
    _host, strip = mount(OFF.with_(instant_action_note=INSTANT_NOTE_STRICT_OFF))
    block = strip.strip_layout().find(L.INSTANT_ACTION)
    assert strip.tooltip_for(block) == f"{INSTANT_ACTION_TIP} {INSTANT_NOTE_STRICT_OFF}"


def test_clicks_toggle_it_through_the_session_on_ttr_strips_only(rig):
    session, controller, _rects = rig()
    ttr = [w for w in WIDS if session.toon(w).game == "ttr"]
    cc = [w for w in WIDS if session.toon(w).game == "cc"]
    assert ttr and cc
    assert all(model(controller, w).instant_action is False for w in ttr)
    assert all(model(controller, w).instant_action is None for w in cc)
    assert controller.follower.surface(cc[0]).strip.block_rect(L.INSTANT_ACTION) is None
    click(controller, ttr[0], L.INSTANT_ACTION)
    assert session.toon(ttr[0]).instant_action is True
    assert model(controller, ttr[0]).instant_action is True
    click(controller, ttr[0], L.INSTANT_ACTION)
    assert session.toon(ttr[0]).instant_action is False


def test_the_fake_session_refuses_it_for_a_cc_toon(qapp):
    session = FakeToonSession.demo(window_ids=WIDS)
    cc = next(t for t in session.toons() if t.game == "cc")
    session.set_instant_action(cc.window_id, True)
    assert session.toon(cc.window_id).instant_action is False
