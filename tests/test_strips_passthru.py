"""Passthru on the strip: clicking the lit keyset leaves no keyset lit (the
toon on no keyset), clicking any keyset puts it back on one, and the strip
says so on hover."""

import pytest

from tests.test_strips_controller import click, model, rig  # noqa: F401  (fixture)
from tests.test_strips_widget import (FLOSSBUD, at, close, grab, mount,  # noqa: F401
                                      themed_app)
from utils.strips import layout as L
from utils.strips.model import StripModel


def test_clicking_the_lit_keyset_again_is_passthru(rig):
    session, controller, _rects = rig()
    assert model(controller, "101").active == 1
    click(controller, "101", L.KEYSET, 1)
    toon = session.toon("101")
    assert toon.passthru is True
    assert toon.keyset_id == controller.keysets.id_for("ttr", 1)     # kept
    m = model(controller, "101")
    assert (m.passthru, m.active, m.lit_keyset) == (True, 1, 0)
    assert model(controller, "102").passthru is False                # its own


@pytest.mark.parametrize("number", [1, 3])
def test_any_keyset_puts_it_back_on_one(rig, number):
    session, controller, _rects = rig()
    click(controller, "101", L.KEYSET, 1)
    click(controller, "101", L.KEYSET, number)
    toon = session.toon("101")
    assert toon.passthru is False
    assert toon.keyset_id == controller.keysets.id_for("ttr", number)
    assert model(controller, "101").lit_keyset == number


def test_another_keyset_is_still_a_plain_switch(rig):
    session, controller, _rects = rig()
    click(controller, "101", L.KEYSET, 2)
    assert session.toon("101").passthru is False
    assert model(controller, "101").lit_keyset == 2


def test_the_model_lights_no_keyset_on_passthru():
    m = StripModel(keysets=(1, 2, 3), active=2)
    assert m.lit_keyset == 2
    assert m.with_(passthru=True).lit_keyset == 0
    # Collapsed to one keyset, the one it comes back to still shows.
    assert L.visible_keysets(m.with_(passthru=True), L.ACTIVE_SET_ONLY) == (2,)


@pytest.mark.parametrize("style", ["neon", "flat"])
def test_on_passthru_its_keyset_is_drawn_unlit(mount, style):
    lit_host, lit = mount(FLOSSBUD, style)                         # keyset 1 lit
    off_host, off = mount(FLOSSBUD.with_(active=2), style)         # keyset 1 unlit
    host, strip = mount(FLOSSBUD.with_(passthru=True), style)

    def one(h, s):
        return at(grab(h), s, s.block_rect(L.KEYSET, 1), 6, 6)

    assert close(one(host, strip), one(off_host, off))
    assert not close(one(host, strip), one(lit_host, lit), 12)


def test_the_keysets_say_what_a_click_does(mount):
    _host, strip = mount(FLOSSBUD)
    one, two = (strip.strip_layout().find(L.KEYSET, n) for n in (1, 2))
    assert strip.tooltip_for(one) == ("Keyset 1 · click again for passthru (moves only in"
                                      " its own window) · right-click for options")
    assert strip.tooltip_for(two) == "Keyset 2 · right-click for options"
    strip.set_model(FLOSSBUD.with_(passthru=True))
    one, two = (strip.strip_layout().find(L.KEYSET, n) for n in (1, 2))
    assert strip.tooltip_for(one) == "Passthru · click for keyset 1 · right-click for options"
    assert strip.tooltip_for(two) == "Passthru · click for keyset 2 · right-click for options"
