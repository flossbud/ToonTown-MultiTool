"""The strip's per-toon chat block: in the Per-toon chat mode only, after
Instant action in the tool group, a speech bubble in the strip's neutral grey.
On passthru it is drawn off and cannot be switched."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from services.toon_session import ToonState
from services.toon_session_fake import FakeToonSession
from tests.test_strips_controller import WIDS, click, model, rig, settle  # noqa: F401
from tests.test_strips_widget import (  # noqa: F401  (fixtures)
    FLOSSBUD, MAGENTA, at, close, grab, mount, shade_only, themed_app,
)
from utils.strips import glyphs, paint, tokens
from utils.strips import layout as L
from utils.strips.controller import KeysetView, build_model
from utils.strips.strip_widget import CHAT_OFF_TIP, CHAT_ON_TIP, CHAT_PASSTHRU_TIP

GREY = tokens.ADD_MENU
ON = FLOSSBUD.with_(instant_action=False, chat=True)
OFF = FLOSSBUD.with_(instant_action=False, chat=False)
PASSTHRU = ON.with_(passthru=True)


def _measure(text):
    return 7.0 * len(text)


# ── model ───────────────────────────────────────────────────────────────────

def _toon(**fields):
    base = dict(window_id="1", slot=0, game="ttr", name="Flossbud", species=None,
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


def _build(toon, chat_switch):
    return build_model(toon, home=False, running=True, keep_alive_available=True,
                       click_sync_available=True, keysets=_Keysets(),
                       chat_switch=chat_switch)


def test_the_block_is_there_in_per_toon_mode_only():
    assert _build(_toon(chat=False), chat_switch=True).chat is False
    assert _build(_toon(), chat_switch=True).chat is True          # a new toon: on
    assert _build(_toon(chat=False), chat_switch=False).chat is None
    assert L.CHAT not in L.tool_kinds(FLOSSBUD)


def test_a_corporate_clash_strip_has_it_too():
    assert _build(_toon(game="cc"), chat_switch=True).chat is True


def test_passthru_keeps_the_value_and_draws_it_off():
    m = _build(_toon(chat=True, passthru=True), chat_switch=True)
    assert (m.chat, m.chat_lit, m.chat_disabled) == (True, False, True)
    assert (ON.chat_lit, ON.chat_disabled) == (True, False)
    assert (OFF.chat_lit, OFF.chat_disabled) == (False, False)


# ── layout ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("style", [tokens.NEON_STYLE, tokens.FLAT_STYLE])
def test_it_follows_instant_action_and_widens_the_row_by_one_block(style):
    without = L.layout_strip(ON.with_(chat=None), style, _measure)
    with_ = L.layout_strip(ON, style, _measure)
    assert with_.width == pytest.approx(without.width + style.block + style.gap)
    kinds = [b.kind for b in with_.blocks]
    i = kinds.index(L.CHAT)
    assert kinds[i - 1] == L.INSTANT_ACTION and kinds[i + 1] == L.SEPARATOR
    assert L.tool_kinds(ON) == [L.KEEP_ALIVE, L.CLICK_SYNC, L.INSTANT_ACTION, L.CHAT]


@pytest.mark.parametrize("style", [tokens.NEON_STYLE, tokens.FLAT_STYLE])
def test_a_column_holds_it_under_instant_action(style):
    lay = L.layout_column(ON, style)
    kinds = [b.kind for b in lay.blocks]
    i = kinds.index(L.CHAT)
    assert kinds[i - 1] == L.INSTANT_ACTION and kinds[i + 1] == L.SEPARATOR


@pytest.mark.parametrize("collapse", [L.FULL, L.NO_NAME, L.NO_WEB, L.ACTIVE_SET_ONLY])
def test_no_narrow_form_drops_it(collapse):
    lay = L.layout_strip(ON, tokens.NEON_STYLE, _measure, collapse=collapse)
    assert lay.find(L.CHAT) is not None


# ── paint ───────────────────────────────────────────────────────────────────

def test_its_colour_is_the_strips_neutral_grey_not_a_new_one():
    assert tokens.CHAT == tokens.ADD_MENU
    assert paint.StripPainter.tool_colour("chat") == tokens.ADD_MENU


def test_neon_lit_is_a_grey_sign_with_a_halo(mount):
    host, strip = mount(ON, "neon")
    image = grab(host)
    rect = strip.block_rect(L.CHAT)
    assert close(at(image, strip, rect, 5, 5), GREY)
    halo = at(image, strip, rect, 14, -2)
    assert halo != MAGENTA


def test_neon_unlit_has_no_halo(mount):
    host, strip = mount(OFF, "neon")
    rect = strip.block_rect(L.CHAT)
    assert shade_only(at(grab(host), strip, rect, 14, 31))


def test_flat_lit_is_the_grey_block_with_dark_ink(mount):
    host, strip = mount(ON, "flat")
    image = grab(host)
    rect = strip.block_rect(L.CHAT)
    assert close(at(image, strip, rect, 4, 4), GREY)
    darkest = min(at(image, strip, rect, x, y).lightness()
                  for x in range(4, int(rect.width()) - 4)
                  for y in range(4, int(rect.height()) - 4))
    assert darkest < 120                          # the bubble shows on the grey
    host, strip = mount(OFF, "flat")
    assert close(at(grab(host), strip, strip.block_rect(L.CHAT), 4, 4), tokens.dk(GREY, 30))


def test_on_passthru_it_is_drawn_fainter_than_off(mount):
    host, strip = mount(OFF, "flat")
    off = at(grab(host), strip, strip.block_rect(L.CHAT), 4, 4)
    host, strip = mount(PASSTHRU, "flat")
    dim = at(grab(host), strip, strip.block_rect(L.CHAT), 4, 4)
    assert dim != off


def test_its_glyph_is_the_bubble(mount, monkeypatch):
    drawn = []
    real = glyphs.paint_bubble
    monkeypatch.setattr(glyphs, "paint_bubble",
                        lambda p, r, c: (drawn.append(round(r.width())), real(p, r, c)))
    host, strip = mount(ON, "neon")
    grab(host)
    assert drawn and set(drawn) == {round(tokens.NEON_STYLE.glyph_bubble)}


# ── words ───────────────────────────────────────────────────────────────────

def test_the_tooltips(mount):
    for m, tip in ((ON, CHAT_ON_TIP), (OFF, CHAT_OFF_TIP), (PASSTHRU, CHAT_PASSTHRU_TIP)):
        _host, strip = mount(m)
        assert strip.tooltip_for(strip.strip_layout().find(L.CHAT)) == tip
    assert (CHAT_ON_TIP, CHAT_OFF_TIP, CHAT_PASSTHRU_TIP) == (
        "Chat on", "Chat off", "Chat off (passthru)")


def test_the_strip_has_an_accessible_name_and_its_tools_states(mount):
    _host, strip = mount(OFF.with_(keep_alive=True, click_sync=False))
    assert strip.accessibleName() == "Flossbud strip"
    assert strip.accessibleDescription() == (
        "Keep-Alive on, Click Sync off, Instant action off, Chat off, keyset 1")
    _host, strip = mount(PASSTHRU.with_(keep_alive=None, click_sync=None,
                                        instant_action=None))
    assert strip.accessibleDescription() == "Chat off (passthru), passthru"


# ── interaction ─────────────────────────────────────────────────────────────

def test_a_click_reports_the_block(mount):
    host, strip = mount(OFF)
    clicks = []
    strip.clicked.connect(lambda kind, n: clicks.append((kind, n)))
    QTest.mouseClick(strip, Qt.LeftButton, Qt.NoModifier,
                     strip.block_rect(L.CHAT).center().toPoint())
    assert clicks == [(L.CHAT, 0)]


def test_on_passthru_a_click_does_nothing_and_does_not_reach_the_game(mount):
    host, strip = mount(PASSTHRU)
    clicks = []
    strip.clicked.connect(lambda kind, n: clicks.append((kind, n)))
    centre = strip.block_rect(L.CHAT).center().toPoint()
    QTest.mouseMove(strip, centre)
    QTest.mouseClick(strip, Qt.LeftButton, Qt.NoModifier, centre)
    assert clicks == []
    assert strip.cursor().shape() != Qt.PointingHandCursor
    assert any(r.contains(centre) for r in strip.input_rects())   # still ours


def test_clicks_switch_it_through_the_session_in_per_toon_mode(rig):
    session = FakeToonSession.demo(window_ids=WIDS)
    session.set_features(chat_switch_shown=True)
    session, controller, _rects = rig(session=session)
    assert all(model(controller, w).chat is True for w in WIDS)
    click(controller, WIDS[1], L.CHAT)
    assert session.toon(WIDS[1]).chat is False
    assert model(controller, WIDS[1]).chat is False
    click(controller, WIDS[1], L.CHAT)
    assert session.toon(WIDS[1]).chat is True


def test_the_block_comes_and_goes_with_the_mode(rig):
    session, controller, _rects = rig()
    assert all(model(controller, w).chat is None for w in WIDS)
    assert controller.follower.surface(WIDS[0]).strip.block_rect(L.CHAT) is None
    session.set_features(chat_switch_shown=True)
    settle()
    assert all(model(controller, w).chat is True for w in WIDS)
    assert controller.follower.surface(WIDS[0]).strip.block_rect(L.CHAT) is not None
    session.set_features(chat_switch_shown=False)
    settle()
    assert controller.follower.surface(WIDS[0]).strip.block_rect(L.CHAT) is None


def test_a_passthru_toons_chat_is_not_switched_by_the_controller(rig):
    session = FakeToonSession.demo(window_ids=WIDS)
    session.set_features(chat_switch_shown=True)
    session, controller, _rects = rig(session=session)
    session.set_passthru(WIDS[0], True)
    settle()
    controller._on_click(WIDS[0], L.CHAT, 0)
    assert session.toon(WIDS[0]).chat is True
