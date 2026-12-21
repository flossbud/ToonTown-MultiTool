"""Grandstand widgets under the app's REAL stylesheet.

Every other grandstand test runs with no application stylesheet, so a plain
QWidget that inherits the app's `QWidget { background-color }` rule and paints
an opaque block over a custom-painted surface is invisible to them. This file
loads the actual theme and samples pixels.
"""
import os
from contextlib import contextmanager

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("TTMT_NO_VENV_REEXEC", "1")

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QColor, QImage, QPalette, QPixmap, QRegion
from PySide6.QtWidgets import QApplication, QWidget

from tests._render_fixtures import complete_set
from utils import theme_manager
from utils.toon_render_store import AccountToon
from utils.recent_toons import ToonRecord
from utils.widgets.grandstand import palette as gp
from utils.widgets.grandstand.account_sheet import PREVIEW_COL_W, AccountSheet
from utils.widgets.grandstand.card_shelf import CardShelf, SHELF_GAP
from utils.widgets.grandstand.draft import MODE_EDIT, AccountDraft
from utils.widgets.grandstand.game_selector import GameSelector
from utils.widgets.grandstand.hero_stage import COPY_LEFT, HERO_RADIUS, HeroStage
from utils.widgets.grandstand.model import RosterEntry
from utils.widgets.grandstand.roster_card import (
    CARD_H, CARD_W, RosterCard,
)
from utils.widgets.grandstand.sheet import SheetShell
from utils.widgets.grandstand.toon_browser import (
    CARD_H as BROWSER_CARD_H, CARD_W as BROWSER_CARD_W, FIGURE_H, FIGURE_TOP,
    ToonBrowser,
)


def _art_probe(card):
    """The middle of the square the card draws its toon into, clipped to the
    art area: a solid-colour render covers it."""
    frame = card.art_frame().toAlignedRect().intersected(card.layout_rects().art)
    return frame.center().x(), frame.center().y()


def _distance(a, b):
    return (abs(a.red() - b.red()) + abs(a.green() - b.green())
            + abs(a.blue() - b.blue()))


@contextmanager
def _temporary_theme(qapp, theme):
    """Apply one real theme and restore the preceding application state."""
    before_sheet = qapp.styleSheet()
    before_palette = QPalette(qapp.palette())
    before_marker = theme_manager._APPLIED_THEME
    try:
        theme_manager.apply_theme(qapp, theme)
        yield
    finally:
        qapp.setStyleSheet(before_sheet)
        qapp.setPalette(before_palette)
        theme_manager._APPLIED_THEME = before_marker


@pytest.fixture(params=["light", "dark"])
def themed_app(qapp, request):
    with _temporary_theme(qapp, request.param):
        yield qapp, request.param


def _render(widget, w, h):
    widget.resize(w, h)
    widget.show()
    QApplication.instance().processEvents()
    pm = QPixmap(w, h)
    pm.fill(Qt.magenta)          # a colour nothing legitimate paints
    widget.render(pm)
    return pm.toImage()


def _entry(account_id):
    return RosterEntry(
        account_id=account_id, game="ttr", label=f"L{account_id}",
        username=f"u{account_id}", toon_name=f"T{account_id}", species="cat",
        dna="74000000", accent="#4a8fe7", footer="Primary",
        portrait_mode="render", state="idle", message="", raw_error="",
    )


def test_hero_copy_container_does_not_paint_the_app_background(themed_app):
    """The copy column must reveal the custom-painted hero below it."""
    _qapp, theme = themed_app
    hero = HeroStage()
    hero.set_game("ttr")
    img = _render(hero, 818, 232)
    # Inside copy, below every child: this is untouched hero artwork + scrim.
    probe = img.pixelColor(COPY_LEFT + 24, 200)
    base = gp.hero_base("ttr", theme == "dark")
    assert _distance(probe, base) < 60, (
        f"{theme}: copy container painted {probe.name()} over hero base "
        f"{base.name()}")
    hero.close()


def _label_probe(label, host):
    """A glyph-free pixel inside `label`, in `host` coordinates: the right
    end of the rect at mid-height. Every label probed here is left-aligned
    and narrower than its rect, so its right end holds no text."""
    origin = label.mapTo(host, label.rect().topLeft())
    return origin.x() + label.width() - 4, origin.y() + label.height() // 2


def _bare_pixel(host, widget, w, h, x, y):
    """The pixel at (x, y) with `widget` hidden but its layout slot kept, so
    nothing reflows onto the probe and the only difference is the widget's
    own paint."""
    policy = widget.sizePolicy()
    policy.setRetainSizeWhenHidden(True)
    widget.setSizePolicy(policy)
    widget.hide()
    try:
        return _render(host, w, h).pixelColor(x, y)
    finally:
        widget.show()


@pytest.mark.parametrize("label_name", ["greeting", "names"])
def test_hero_labels_do_not_paint_the_app_background(themed_app, label_name):
    """The live defect one level below the copy container: QLabel is a
    styled-background widget, so without its own `background: transparent`
    the app's global QWidget rule paints each hero label as an opaque box
    (#1a1a1a dark, near-white light) over the art. The copy-container probe
    sits below both labels, which is why it never saw this."""
    _qapp, theme = themed_app
    hero = HeroStage()
    hero.set_game("ttr")
    hero.set_party(["Flossbud"])           # a short names line: "Flossbud"
    label = getattr(hero, label_name)
    img = _render(hero, 818, 232)
    x, y = _label_probe(label, hero)
    text_w = label.fontMetrics().horizontalAdvance(label.text())
    assert text_w < label.width() - 8, "probe would land on a glyph"
    face = img.pixelColor(x, y)
    bare = _bare_pixel(hero, label, 818, 232, x, y)

    base = gp.hero_base("ttr", theme == "dark")
    assert bare != Qt.magenta and face != Qt.magenta
    assert _distance(face, bare) < 4, (
        f"{theme}: {label_name} painted {face.name()} over the hero's "
        f"{bare.name()} at ({x},{y})")
    assert _distance(face, base) < 60, (
        f"{theme}: {label_name} at ({x},{y}) reads {face.name()}, not the "
        f"hero base {base.name()}")
    hero.close()


def test_selector_logo_labels_do_not_paint_the_app_background(themed_app):
    """Same class of defect on the game selector: the logo is a pixmap
    QLabel with no stylesheet, so the global rule squared it off over the
    card art. Probe a corner of the label, clear of the centred logo."""
    _qapp, theme = themed_app
    selector = GameSelector()
    img = _render(selector, 818, 72)
    cards = [c for c in selector.children() if hasattr(c, "_logo")]
    assert len(cards) == 2
    for card in cards:
        logo = card._logo
        origin = logo.mapTo(selector, logo.rect().topLeft())
        x, y = origin.x() + 1, origin.y() + 1
        face = img.pixelColor(x, y)
        bare = _bare_pixel(selector, logo, 818, 72, x, y)
        assert bare != Qt.magenta and face != Qt.magenta
        assert _distance(face, bare) < 4, (
            f"{theme}: {card.game()} logo painted {face.name()} over the "
            f"card's {bare.name()} at ({x},{y})")
    selector.close()


def test_shelf_containers_do_not_paint_the_app_background(themed_app,
                                                           render_cache):
    """The head and gaps between cards must reveal the shelf panel.

    The shelf is rendered inside a host, the way the view mounts it. As a
    top-level window Qt fills a plain QWidget's stylesheet background for it,
    which is how this test passed for weeks while the embedded shelf painted
    no panel at all (found by rendering the whole view, 2026-11-16)."""
    _qapp, theme = themed_app
    host = QWidget()
    shelf = CardShelf(host)
    shelf.setGeometry(0, 0, 818, 300)
    shelf.apply_theme(theme == "dark")
    shelf.set_entries([_entry("a"), _entry("b")])
    img = _render(host, 818, 300)
    panel = gp.panel(theme == "dark")["bg"]
    first = shelf.cards()[0]
    gap = first.mapTo(host, QPoint(first.width() + SHELF_GAP // 2,
                                   first.height() // 2))
    probes = {
        "head": img.pixelColor(400, 20),
        "strip": img.pixelColor(gap.x(), gap.y()),
    }
    for area, probe in probes.items():
        assert _distance(probe, panel) < 10, (
            f"{theme}: shelf {area} painted {probe.name()} over panel "
            f"{panel.name()}")
    host.close()


def test_the_shelf_panel_differs_from_the_app_background_in_both_themes(
        themed_app, render_cache):
    """Guards the probe above against a vacuous pass: were the panel token
    ever to equal the app background, 'reveals the panel' would be satisfied
    by painting nothing."""
    _qapp, theme = themed_app
    host = QWidget()
    bare = _render(host, 40, 40).pixelColor(20, 20)
    panel = gp.panel(theme == "dark")["bg"]
    assert _distance(bare, panel) >= 10, (theme, bare.name(), panel.name())
    host.close()


def test_card_corners_reveal_the_panel_not_the_app_background(
        themed_app, render_cache):
    """A card paints a rounded wash; its square corners must stay clear so
    the panel shows through, and the wash blends over the panel."""
    _qapp, theme = themed_app
    host = QWidget()
    shelf = CardShelf(host)
    shelf.setGeometry(0, 0, 818, 300)
    shelf.apply_theme(theme == "dark")
    shelf.set_entries([_entry("a")])
    img = _render(host, 818, 300)
    card = shelf.cards()[0]
    origin = card.mapTo(host, QPoint(0, 0))
    corner = img.pixelColor(origin.x() + 1, origin.y() + 1)
    panel = gp.panel(theme == "dark")["bg"]
    assert _distance(corner, panel) < 10, (
        f"{theme}: card corner painted {corner.name()} over panel {panel.name()}")
    host.close()


def test_card_portrait_is_the_disk_render_under_the_real_stylesheet(
        themed_app, render_cache):
    """The migrated card, under the real theme: with a complete set on disk
    the portrait box shows the render's own pixels. A solid-colour PNG from
    `complete_set` makes the expected colour exact; a silhouette, the card
    wash or a styled child painting over the box would all read far from it,
    which the bare-card probe at the same pixel confirms."""
    _qapp, theme = themed_app
    _facade, store, _pf = render_cache
    expected = QColor("#ff0000")
    bare = RosterCard()
    bare.set_entry(_entry("a"))                   # nothing on disk: silhouette
    x, y = _art_probe(bare)                       # centre of the toon's frame
    without = _render(bare, CARD_W, CARD_H).pixelColor(x, y)
    bare.close()
    assert without != Qt.magenta
    assert _distance(without, expected) > 100, (
        f"{theme}: probe at ({x},{y}) is not discriminating")

    complete_set(store, "ttr", AccountToon("Ta", "a"), "74000000", expected.name())
    card = RosterCard()
    card.set_entry(_entry("a"))
    face = _render(card, CARD_W, CARD_H).pixelColor(x, y)
    card.close()
    assert _distance(face, expected) < 4, (
        f"{theme}: portrait box painted {face.name()}, not the disk render "
        f"{expected.name()}")
    assert card.portrait_tier() == "current"


def test_themed_app_fixture_restores_global_state(qapp):
    """Everything apply_theme touches must be back to its prior value."""
    before_sheet = qapp.styleSheet()
    before_palette = QPalette(qapp.palette())
    before_marker = theme_manager._APPLIED_THEME
    theme = "light" if before_marker == "dark" else "dark"

    with _temporary_theme(qapp, theme):
        assert theme_manager._APPLIED_THEME == theme

    assert qapp.styleSheet() == before_sheet
    assert qapp.palette() == before_palette
    assert theme_manager._APPLIED_THEME == before_marker


# Probes across the Clash art, clear of the copy column and the crew slots:
# top, middle and bottom of the stage at three widths.
_CC_ART_PROBES = [(x, y) for x in (450, 600, 780) for y in (40, 120, 220)]


def test_clash_hero_reads_warm_not_blue_teal(themed_app):
    """Handoff §4.1b: the Clash skyline is natively blue-teal, and the
    horizontal scrim alone leaves it so. The warm overlay must be painted,
    so every sampled art pixel reads red-dominant; the TTR stage, which has
    no warm layer, must still read blue — the overlay is a Clash treatment,
    not a global tint."""
    _qapp, theme = themed_app
    hero = HeroStage()
    hero.set_game("cc")
    img = _render(hero, 818, 232)
    for x, y in _CC_ART_PROBES:
        probe = img.pixelColor(x, y)
        assert (probe.red() - probe.blue() >= 10
                and probe.red() > probe.green()), (
            f"{theme}: cc hero at ({x},{y}) painted {probe.name()}, not warm")
    hero.set_game("ttr")
    img = _render(hero, 818, 232)
    for x, y in _CC_ART_PROBES:
        probe = img.pixelColor(x, y)
        assert probe.blue() > probe.red(), (
            f"{theme}: ttr hero at ({x},{y}) painted {probe.name()}, warmed")
    hero.close()


def test_disabled_play_renders_translucent_under_the_real_stylesheet(
        themed_app):
    """The alpha-loss defect painted a solid white Play with an invisible
    label. Under the real stylesheet the disabled button must let the hero
    show through: its face is a white wash over the backdrop, so it reads
    lighter than the bare backdrop at the same pixel yet nowhere near opaque
    white. Both bounds matter — "not white" alone also holds for a button
    that paints no face at all."""
    _qapp, theme = themed_app
    hero = HeroStage()
    hero.set_game("ttr")
    hero.set_party([])
    assert hero.play_enabled() is False
    button = hero.play_button
    img = _render(hero, 818, 232)
    origin = button.mapTo(hero, button.rect().topLeft())
    # Inside the border, left of the label: face colour only.
    x, y = origin.x() + 8, origin.y() + button.height() // 2
    face = img.pixelColor(x, y)

    button.hide()
    bare = _render(hero, 818, 232).pixelColor(x, y)
    button.show()

    white = QColor("#ffffff")
    assert bare != Qt.magenta and face != Qt.magenta
    assert _distance(face, white) > 300, (
        f"{theme}: disabled Play face painted {face.name()}")
    assert _distance(face, QColor("#000000")) > _distance(bare, QColor("#000000")), (
        f"{theme}: disabled Play face {face.name()} is no lighter than the "
        f"bare backdrop {bare.name()} — nothing was painted")
    hero.close()


def test_disabled_play_keeps_its_translucency(qapp):
    """`.name()` drops alpha; all disabled Play colours must carry ARGB."""
    hero = HeroStage()
    hero.set_party([])
    assert hero.play_enabled() is False
    style = hero.play_button.styleSheet()
    colours = gp.play_button(False, True)
    for name in ("bg", "ink", "border"):
        expected = colours[name].name(QColor.HexArgb)
        assert expected in style
        assert len(expected) == 9
        assert expected.lower() != "#ffffffff"
    hero.close()


def test_the_hero_art_does_not_fill_the_corners(themed_app):
    """Live 2026-09-21: the hero's corners were square. paintEvent drew the
    rounded base, then clipped to the plain rect and painted the art over it
    — square. Rendered alone into a transparent image (`QWidget.render` with
    DrawChildren only, since `grab()` fills the window background and the hero
    is opaque RGB32 to it), nothing may land outside the rounded outline. Under
    the real stylesheet that also means the hero's own styled background: the
    global `QWidget { background-color }` rule would otherwise paint a square
    block (the page colour, or in light mode the hero's OWN copy of the page
    gradient) under the rounded base."""
    _qapp, theme = themed_app
    hero = HeroStage()
    hero.set_game("ttr")
    hero.resize(818, 232)
    hero.show()
    QApplication.instance().processEvents()
    img = QImage(hero.size(), QImage.Format_ARGB32_Premultiplied)
    img.fill(Qt.transparent)
    hero.render(img, QPoint(), QRegion(), QWidget.RenderFlag.DrawChildren)
    w, h = hero.width(), hero.height()
    for x, y in ((1, 1), (w - 2, 1), (1, h - 2), (w - 2, h - 2)):
        px = img.pixelColor(x, y)
        assert px.alpha() == 0, (
            f"{theme}: hero painted {px.name(QColor.HexArgb)} at ({x},{y}), "
            "outside its rounded outline")
    inside = img.pixelColor(HERO_RADIUS + 2, HERO_RADIUS + 2)
    assert inside.alpha() == 255, f"{theme}: inside the outline is not opaque"
    hero.close()


# ── sub-project C: the sheet and the browser under the real stylesheet ──────

def _toon(name, dna):
    return ToonRecord(name, "ttr", dna, 137, None, "cat", None)


def _sheet(theme):
    shell = SheetShell()
    body = AccountSheet(shell)
    shell.set_body(body)
    shell.apply_theme(theme == "dark")
    draft = AccountDraft(id="a", game="ttr", mode=MODE_EDIT, label="La",
                         username="ua", password="pw", keyring_has_password=True)
    body.open(draft, [_toon("Ta", "74000000")], "Ta", _entry("a"))
    shell.set_header("Account · La", "Toontown Rewritten · changes apply to this account only")
    shell.set_cross_link("✏ Customize appearance")
    shell.set_note("1 toon discovered")
    return shell, body


def _browser(theme, toons):
    browser = ToonBrowser()
    browser.apply_theme(theme == "dark")
    browser.open("ttr", "a", "La", toons, "Ta")
    return browser


def test_sheet_containers_do_not_paint_the_app_background(themed_app, render_cache):
    """The header, the preview column and the space around the body are
    plain containers and labels: under the real stylesheet each must show the
    sheet surface, not a square of page colour (bg_app is #1a1a1a dark and
    #f8fafc light; the surface is #252525 / #ffffff — both discriminable)."""
    _qapp, theme = themed_app
    shell, body = _sheet(theme)
    img = _render(shell, 818, 520)
    surface = gp.sheet_surface(theme == "dark")["bg"]
    origin = body.preview.mapTo(shell, QPoint(0, 0))
    fields_origin = body.fields.mapTo(shell, QPoint(0, 0))
    label_block = body.label_field.geometry()          # relative to `fields`
    probes = {
        # left of the card, inside the 184 px preview column
        "inside the preview column": (origin.x() - 9, origin.y() + 20),
        # the 26 px gap between the column and the fields (the body itself)
        "column gap": (origin.x() + body.preview.width()
                       + (PREVIEW_COL_W - body.preview.width()) // 2 + 13,
                       origin.y() + 20),
        # the 16 px gap between the two grid columns (the fields container)
        "fields column gap": (fields_origin.x() + label_block.right() + 8,
                              fields_origin.y() + label_block.top() + 30),
        "below the body": (origin.x() + body.preview.width() // 2,
                           origin.y() + body.preview.height() + 40),
        "header": (shell.width() // 2, 16),
    }
    for area, (x, y) in probes.items():
        probe = img.pixelColor(x, y)
        assert probe != Qt.magenta
        assert _distance(probe, surface) < 6, (
            f"{theme}: sheet {area} painted {probe.name()} over surface "
            f"{surface.name()} at ({x},{y})")
    shell.close()


def test_sheet_preview_shows_the_disk_render_under_the_real_stylesheet(
        themed_app, render_cache):
    _qapp, theme = themed_app
    _facade, store, _pf = render_cache
    expected = QColor("#ff0000")
    complete_set(store, "ttr", AccountToon("Ta", "a"), "74000000", expected.name())
    _facade.discovered("ttr", "Ta", "74000000", account_id="a")
    shell, body = _sheet(theme)
    img = _render(shell, 818, 520)
    origin = body.preview.mapTo(shell, QPoint(0, 0))
    px, py = _art_probe(body.preview)
    x, y = origin.x() + px, origin.y() + py
    face = img.pixelColor(x, y)
    assert _distance(face, expected) < 4, (
        f"{theme}: preview portrait painted {face.name()}, not the disk render")
    assert body.frow_portrait.pixmap() is not None
    shell.close()


def test_browser_containers_do_not_paint_the_app_background(themed_app, render_cache):
    _qapp, theme = themed_app
    browser = _browser(theme, [_toon("Ta", "74000000"), _toon("Tb", "74000001")])
    img = _render(browser, 818, 320)
    surface = gp.sheet_surface(theme == "dark")["bg"]
    first = browser.cards()[0]
    origin = first.mapTo(browser, QPoint(0, 0))
    probes = {
        "gap between cards": (origin.x() + BROWSER_CARD_W + SHELF_GAP // 2,
                              origin.y() + BROWSER_CARD_H // 2),
        "header": (browser.width() // 2, 16),
        "strip margin": (origin.x() + BROWSER_CARD_W // 2, origin.y() - 8),
    }
    for area, (x, y) in probes.items():
        probe = img.pixelColor(x, y)
        assert probe != Qt.magenta
        assert _distance(probe, surface) < 6, (
            f"{theme}: browser {area} painted {probe.name()} over surface "
            f"{surface.name()} at ({x},{y})")
    browser.close()


def test_browser_empty_state_copy_is_not_clipped(themed_app, render_cache):
    """Live on Windows, 2026-11-16: the title and body wrapped into a narrow
    column and were cut off top and bottom. Measured the way it is mounted:
    inside a host, under the real stylesheet, at the live shelf size."""
    _qapp, theme = themed_app
    host = QWidget()
    browser = ToonBrowser(host)
    browser.setGeometry(0, 0, 800, 292)
    browser.apply_theme(theme == "dark")
    browser.open("ttr", "a", "samplealt", [], None)
    _render(host, 800, 292)
    for label in (browser.empty_title, browser.empty_body):
        needed = label.heightForWidth(label.width())
        assert label.height() >= needed, (theme, label.text()[:20],
                                          label.height(), needed)
        # One line of title, and a body that wraps at a readable measure
        # rather than the ~265 px sliver the layout guessed.
        assert label.width() >= 400, (theme, label.width())
        top = label.mapTo(browser, QPoint(0, 0)).y()
        assert 0 <= top and top + label.height() <= browser.height()
    assert browser.empty_title.height() < 2 * browser.empty_title.fontMetrics().height()
    host.close()


def test_browser_empty_state_shrinks_back_after_opening_narrow(themed_app,
                                                             render_cache):
    """Second live run, 2026-11-16: the copy fit but sat 100 px apart. The
    browser is opened while it is still a hidden, unsized page, so the labels
    were first measured at the 120 px floor (many lines) and fixed that tall;
    QLabel then expands heightForWidth() to its own minimum, so widening the
    panel never shrank them. This opens narrow and widens, as the view does."""
    _qapp, theme = themed_app
    host = QWidget()
    browser = ToonBrowser(host)
    browser.setGeometry(0, 0, 100, 30)              # an unsized hidden page
    browser.apply_theme(theme == "dark")
    browser.open("ttr", "a", "samplealt", [], None)
    narrow = browser.empty_body.height()
    browser.setGeometry(0, 0, 800, 292)
    _render(host, 800, 292)
    title, body = browser.empty_title, browser.empty_body
    assert title.height() < 2 * title.fontMetrics().height(), title.height()
    assert body.height() < narrow
    assert body.height() <= 4 * body.fontMetrics().height(), body.height()
    gap = (body.mapTo(browser, QPoint(0, 0)).y()
           - (title.mapTo(browser, QPoint(0, 0)).y() + title.height()))
    assert 0 <= gap <= 12, gap
    host.close()


def test_browser_empty_state_does_not_paint_the_app_background(themed_app, render_cache):
    _qapp, theme = themed_app
    browser = _browser(theme, [])
    img = _render(browser, 818, 320)
    surface = gp.sheet_surface(theme == "dark")["bg"]
    origin = browser.empty_title.mapTo(browser, QPoint(0, 0))
    x, y = origin.x() - 12, origin.y() + browser.empty_title.height() // 2
    probe = img.pixelColor(x, y)
    assert _distance(probe, surface) < 6, (
        f"{theme}: empty state painted {probe.name()} over {surface.name()}")
    browser.close()


def test_browser_card_shows_the_waving_render_under_the_real_stylesheet(
        themed_app, render_cache):
    _qapp, theme = themed_app
    _facade, store, _pf = render_cache
    expected = QColor("#00ff00")
    complete_set(store, "ttr", "Ta", "74000000", expected.name())
    browser = _browser(theme, [_toon("Ta", "74000000")])
    img = _render(browser, 818, 320)
    card = browser.card_for("Ta")
    origin = card.mapTo(browser, QPoint(0, 0))
    # An 8x8 PNG scales to 124x124 and sits at the BOTTOM of the 132 box
    # (rows 18..141): probe 4 px above the box's floor, which a top-anchored
    # figure (rows 10..133) would leave to the card wash.
    x = origin.x() + BROWSER_CARD_W // 2
    y = origin.y() + FIGURE_TOP + FIGURE_H - 4
    face = img.pixelColor(x, y)
    assert _distance(face, expected) < 4, (
        f"{theme}: figure painted {face.name()}, not the disk render")
    assert card.portrait_pixmap() is not None
    browser.close()


# ── sub-project B: the appearance editor, in the whole view ─────────────────
# Mounted in the assembled GrandstandView inside a host, never as a top-level
# window: Qt fills a top-level's background whatever the widget does, which is
# how a missing styled background passed here before (HANDOFF 2026-11-16).

from utils.widgets.grandstand.appearance_draft import AppearanceDraft   # noqa: E402
from utils.widgets.grandstand.party import LaunchParty                  # noqa: E402
from utils.widgets.grandstand.view import GrandstandView                # noqa: E402


def _editor_view(theme, entry, *, game="ttr", toon="Ta", dna="74000000",
                 species="cat", size=(880, 688)):
    host = QWidget()
    view = GrandstandView(LaunchParty(None), parent=host)
    view.setGeometry(0, 0, *size)
    view.apply_theme(theme == "dark")
    view.set_accounts("ttr", [_entry("a")])
    rec = ToonRecord(toon, game, dna, 137, None, species, None) if toon else None
    draft = AppearanceDraft.for_record(
        account_id="a", account_name="La", game=game, rec=rec, entry=entry)
    view.open_appearance_sheet(game, draft, [rec] if rec else [], toon)
    _render(host, *size)
    # A second pass: the first show lays the scroll area out.
    QApplication.instance().processEvents()
    img = _render(host, *size)
    return host, view, view.appearance_sheet, img


def _at(widget, host, dx, dy):
    point = widget.mapTo(host, QPoint(dx, dy))
    return point.x(), point.y()


def test_the_sheet_surface_differs_from_the_app_background_in_both_themes(
        themed_app):
    """Guards the probes below against a vacuous pass."""
    _qapp, theme = themed_app
    host = QWidget()
    bare = _render(host, 40, 40).pixelColor(20, 20)
    surface = gp.sheet_surface(theme == "dark")["bg"]
    stage = gp.appearance_stage(theme == "dark")["bg"]
    assert _distance(bare, surface) >= 10
    assert _distance(surface, stage) >= 10
    host.close()


def test_appearance_containers_do_not_paint_the_app_background(
        themed_app, render_cache):
    """The subject row, the columns, each group and each row are plain
    containers: under the real stylesheet each must show the sheet surface,
    not a block of page colour."""
    _qapp, theme = themed_app
    host, _view, editor, img = _editor_view(theme, {})
    surface = gp.sheet_surface(theme == "dark")["bg"]
    none_chip = editor.pattern_chips.chip(None)
    probes = {
        "subject row, between the scope line and the links":
            _at(editor.surprise, host, -30, editor.surprise.height() // 2),
        "gap between the stage and the controls":
            _at(editor.stage, host, editor.stage.width() + 10, 120),
        "controls column, below the last group":
            _at(editor.controls, host, editor.controls.width() // 2,
                editor.controls.height() - 6),
        "pattern row, right of the chips":
            _at(editor.pattern_row, host, editor.pattern_row.width() - 8,
                editor.pattern_row.height() // 2),
        "between two chips":
            _at(none_chip, host, none_chip.width() + 3, none_chip.height() // 2),
        "looks row, between two labels":
            _at(editor.looks.swatches[1], host, -2,
                editor.looks.swatches[1].height() - 6),
        "group header, between label and note":
            _at(editor.backdrop_header.label, host,
                editor.backdrop_header.label.width() + 12, 6),
        "accent row, right of the readout":
            _at(editor.accent_row, host, editor.accent_row.width() - 8,
                editor.accent_row.height() // 2),
        "pose strip, between two tiles":
            _at(editor.pose_strip.tiles[1], host, -4, 30),
    }
    for area, (x, y) in probes.items():
        probe = img.pixelColor(x, y)
        assert _distance(probe, surface) < 6, (
            f"{theme}: appearance {area} painted {probe.name()} over surface "
            f"{surface.name()} at ({x},{y})")
    host.close()


def test_the_stage_paints_its_panel_and_its_corners_show_the_sheet(
        themed_app, render_cache):
    _qapp, theme = themed_app
    host, _view, editor, img = _editor_view(theme, {})
    stage = gp.appearance_stage(theme == "dark")
    surface = gp.sheet_surface(theme == "dark")["bg"]
    inside = img.pixelColor(*_at(editor.stage, host, 8, editor.stage.height() // 2))
    assert _distance(inside, stage["bg"]) < 6, (theme, inside.name())
    corner = img.pixelColor(*_at(editor.stage, host, 1, 1))
    assert _distance(corner, surface) < 6, (
        f"{theme}: the stage's square corner painted {corner.name()}")
    # The hint and the sliders sit on the panel, not on blocks of their own.
    beside_sliders = img.pixelColor(*_at(editor.sliders, host, -6, 10))
    assert _distance(beside_sliders, stage["bg"]) < 6, (theme, beside_sliders.name())
    between_rows = img.pixelColor(*_at(editor.zoom_row, host, 60, editor.zoom_row.height() + 3))
    assert _distance(between_rows, stage["bg"]) < 6, (theme, between_rows.name())
    host.close()


def test_the_canvas_paints_the_backdrop_and_the_ring_and_nothing_else(
        themed_app, render_cache):
    """No render on disk, so the disc is the look alone: backdrop inside,
    accent ring at the rim, and the stage untouched at the canvas's own
    square corners."""
    _qapp, theme = themed_app
    entry = {"accent": "#e74a4a", "portrait": {"color": "#56c856"}}
    host, _view, editor, img = _editor_view(theme, entry)
    canvas = editor.canvas
    centre = img.pixelColor(*_at(canvas, host, 120, 120))
    assert _distance(centre, QColor("#56c856")) < 4, (theme, centre.name())
    rim = img.pixelColor(*_at(canvas, host, 120, 2))
    assert _distance(rim, QColor("#e74a4a")) < 12, (theme, rim.name())
    corner = img.pixelColor(*_at(canvas, host, 4, 4))
    stage = gp.appearance_stage(theme == "dark")["bg"]
    assert _distance(corner, stage) < 6, (
        f"{theme}: the canvas painted {corner.name()} in its corner")
    host.close()


def test_an_unset_backdrop_paints_the_neutral_disc_not_a_colour(
        themed_app, render_cache):
    _qapp, theme = themed_app
    host, _view, editor, img = _editor_view(theme, {})
    centre = img.pixelColor(*_at(editor.canvas, host, 120, 120))
    assert _distance(centre, gp.portrait_fallback(theme == "dark")) < 4
    host.close()


def test_the_canvas_a_pose_tile_and_a_look_show_the_disk_render(
        themed_app, render_cache):
    _qapp, theme = themed_app
    _facade, store, _pf = render_cache
    expected = QColor("#ff0000")
    complete_set(store, "ttr", "Ta", "74000000", expected.name())
    host, _view, editor, img = _editor_view(theme, {})
    face = img.pixelColor(*_at(editor.canvas, host, 120, 120))
    assert _distance(face, expected) < 4, (
        f"{theme}: canvas painted {face.name()}, not the disk render")
    tile = editor.pose_strip.tiles[0]
    tile_face = img.pixelColor(*_at(tile, host, 34, 34))
    assert _distance(tile_face, expected) < 4, (theme, tile_face.name())
    swatch = editor.looks.swatches[4]                     # Lagoon: no pattern
    disc = swatch.disc_rect().center().toPoint()
    look_face = img.pixelColor(*_at(swatch, host, disc.x(), disc.y()))
    assert _distance(look_face, expected) < 4, (theme, look_face.name())
    host.close()


def test_the_pattern_is_tiled_over_the_backdrop(themed_app, render_cache):
    """Both the pattern colour and the backdrop must show down the disc."""
    _qapp, theme = themed_app
    entry = {"portrait": {"color": "#1a1d29",
                          "pattern": {"name": "stripes_horiz", "color": "#ff00ff"}}}
    host, _view, editor, img = _editor_view(theme, entry)
    ox, oy = _at(editor.canvas, host, 0, 0)
    column = [img.pixelColor(ox + 120, oy + y) for y in range(20, 220)]
    stripe = sum(1 for c in column if _distance(c, QColor("#ff00ff")) < 60)
    backdrop = sum(1 for c in column if _distance(c, QColor("#1a1d29")) < 60)
    assert stripe > 10 and backdrop > 10, (theme, stripe, backdrop)
    host.close()


def test_the_swatch_popover_paints_its_own_floating_surface(
        themed_app, render_cache):
    _qapp, theme = themed_app
    host, _view, editor, _img = _editor_view(theme, {})
    editor.wells["accent"].click()
    img = _render(host, 880, 688)
    popover = editor.swatch_popover
    assert popover.isVisible()
    d = gp.well_popover(theme == "dark")
    inside = img.pixelColor(*_at(popover, host, popover.width() // 2, 4))
    assert _distance(inside, d["bg"]) < 6, (theme, inside.name(), d["bg"].name())
    # The swatches are their own colours, on that surface.
    first = popover.swatches()[0]
    swatch = img.pixelColor(*_at(first, host, 12, 12))
    assert _distance(swatch, QColor(gp.SWATCHES[0])) < 6, (theme, swatch.name())
    between = img.pixelColor(*_at(first, host, 24 + 3, 12))
    assert _distance(between, d["bg"]) < 6, (theme, between.name())
    host.close()


def test_the_toon_switcher_paints_its_own_floating_surface(
        themed_app, render_cache):
    _qapp, theme = themed_app
    host, _view, editor, _img = _editor_view(theme, {})
    editor.pill.click()
    img = _render(host, 880, 688)
    switcher = editor.switcher
    assert switcher.isVisible()
    d = gp.switcher_popover(theme == "dark")
    inside = img.pixelColor(*_at(switcher, host, switcher.width() - 12, 4))
    assert _distance(inside, d["bg"]) < 6, (theme, inside.name(), d["bg"].name())
    # The row of the toon the account shows is tinted over that surface.
    row = switcher.rows()[0]
    row_px = img.pixelColor(*_at(row, host, row.width() - 40, row.height() // 2))
    assert _distance(row_px, d["bg"]) >= 6, (theme, row_px.name())
    host.close()


def test_the_species_panel_and_tag_paint_on_their_surfaces(themed_app, render_cache):
    _qapp, theme = themed_app
    host, _view, editor, img = _editor_view(
        theme, {}, game="cc", toon="Cogsworth", dna="", species="DOG")
    d = gp.standin(theme == "dark")
    panel = editor.standin
    assert panel.isVisible() and editor.tag.isVisible()
    inside = img.pixelColor(*_at(panel, host, panel.width() - 6, panel.height() - 6))
    assert _distance(inside, d["bg"]) < 6, (theme, inside.name())
    corner = img.pixelColor(*_at(panel, host, 1, 1))
    assert _distance(corner, gp.sheet_surface(theme == "dark")["bg"]) < 6
    # The race icon is drawn: the disc's centre is not the bare backdrop.
    centre = img.pixelColor(*_at(editor.canvas, host, 120, 130))
    assert _distance(centre, gp.portrait_fallback(theme == "dark")) >= 10
    host.close()


@pytest.mark.parametrize("size", [(880, 688), (828, 646)])
def test_the_editor_renders_whole_at_the_short_band(themed_app, render_cache, size):
    """A real laptop's band measured 646 px, not the handoff's 688. The last
    group and the footer must both be on screen, unclipped, with no scroll."""
    _qapp, theme = themed_app
    host, view, editor, img = _editor_view(theme, {}, size=size)
    assert editor.scroll.verticalScrollBar().maximum() == 0
    surface = gp.sheet_surface(theme == "dark")["bg"]
    strip_bottom = editor.pose_strip.mapTo(host, QPoint(0, editor.pose_strip.height())).y()
    save_top = view.sheet.save_button.mapTo(host, QPoint(0, 0)).y()
    assert strip_bottom <= save_top, (size, strip_bottom, save_top)
    assert view.sheet.save_button.mapTo(
        host, QPoint(0, view.sheet.save_button.height())).y() <= size[1]
    # Save is the blue button, painted, inside the frame.
    blue = gp.sheet_footer_button(True, False, theme == "dark")["bg"]
    save_px = img.pixelColor(*_at(view.sheet.save_button, host, 6, 15))
    assert _distance(save_px, blue) < 6, (theme, size, save_px.name())
    assert _distance(surface, blue) >= 10
    host.close()
