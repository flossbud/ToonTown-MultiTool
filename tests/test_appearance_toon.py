"""The Appearance sheet in the toon look (utils/widgets/launchpad/
appearance_toon.py): one toon's look, written as it is changed, with an undo
for the visit. A fake backend stands in for the launcher's stores."""
from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import copy  # noqa: E402
import random

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest

from utils.widgets.grandstand import palette as gp
from utils.widgets.grandstand.appearance_draft import (
    FILL_GRADIENT, FILL_SOLID, AppearanceDraft,
)
from utils.widgets.grandstand.toon import look_pieces as lp
from utils.widgets.launchpad import appearance_toon as at

FLOSSBUD = {"portrait": {"gradient": {"start": "#82a4ff", "end": "#002a97"},
                         "pattern": {"name": "stars", "color": "#ffffff"}}}


class FakeLooks(at.AppearanceBackend):
    def __init__(self, toons=("Flossbud",)):
        self.store: dict[str, dict] = {}
        self.writes: list[dict] = []
        self.restores: list[tuple] = []
        self.retargets: list[tuple] = []
        self._toons = list(toons)

    def write(self, draft):
        entry = draft.apply_to(copy.deepcopy(self.store.get(draft.toon_name, {})))
        self.store[draft.toon_name] = entry
        self.writes.append(copy.deepcopy(entry))
        return copy.deepcopy(entry)

    def restore(self, game, toon_name, entry):
        self.store[toon_name] = copy.deepcopy(entry)
        self.restores.append((game, toon_name, copy.deepcopy(entry)))

    def toons(self, game, account_id):
        return list(self._toons)

    def retarget(self, game, account_id, toon_name):
        self.retargets.append((game, account_id, toon_name))

    def is_starred(self, game, account_id):
        return account_id == "a1"

    def portrait(self, game, toon_name, pose):
        return None


def _draft(entry=None, *, game="ttr", toon="Flossbud", dna="7401", species="dog"):
    return AppearanceDraft.from_entry(
        account_id="a1", account_name="demouser", game=game, toon_name=toon,
        species=species, dna=dna, accent_fallback="#4a8fe7",
        entry=copy.deepcopy(entry if entry is not None else FLOSSBUD))


@pytest.fixture
def reduced(monkeypatch):
    from utils.toonkit import motion
    monkeypatch.setattr(motion, "reduced", lambda: True)


@pytest.fixture
def sheet(qapp, reduced):
    backend = FakeLooks(toons=("Flossbud", "Hector"))
    backend.store["Flossbud"] = copy.deepcopy(FLOSSBUD)
    s = at.ToonAppearanceSheet(backend, is_dark=False)
    s.resize(820, 760)
    s.load(_draft())
    s.show()
    qapp.processEvents()
    s.backend = backend
    yield s
    s._write_timer.stop()
    s.hide()
    s.deleteLater()
    qapp.processEvents()


def pick(seg, index):
    """Press a segmented control's key, as the player does (setCurrentIndex
    is silent)."""
    seg.keys()[index].click()


def press(slider, key, times=1):
    for _ in range(times):
        QTest.keyClick(slider, key)


def _wait_write(qapp, sheet):
    """Let the debounce run out."""
    assert sheet._write_timer.isActive()
    sheet._write_timer.stop()
    sheet.write_now()
    qapp.processEvents()


# ── registration and the frame ──────────────────────────────────────────
def test_the_sheet_registers_its_look_and_is_a_toon_sheet(sheet):
    from utils.toonkit import SheetFrame, look
    assert "appearance" in look.surfaces()
    assert isinstance(sheet, SheetFrame)
    assert sheet.page_.plate.text() == "Flossbud"
    assert sheet.page_.description() == "Customize your Toon Card."
    assert not hasattr(sheet.side, "caption")           # the card needs no label


def test_a_visit_opens_with_nothing_to_undo(sheet):
    assert not sheet.can_undo() and not sheet.undo_key.isEnabled()
    assert sheet.backend.writes == []


# ── writing as it changes ───────────────────────────────────────────────
def test_a_change_is_written_once_after_the_pause(sheet, qapp):
    sheet._on_look(1)                                    # Sunbeam
    sheet._on_look(2)                                    # Bubblegum, inside the pause
    assert sheet.backend.writes == []
    assert sheet._write_timer.interval() == at.WRITE_DELAY_MS
    _wait_write(qapp, sheet)
    assert len(sheet.backend.writes) == 1
    stored = sheet.backend.store["Flossbud"]["portrait"]
    _n, _f, start, end, pattern, _pc, _a = gp.LOOKS[2]
    assert stored["gradient"] == {"start": start, "end": end}
    assert sheet.can_undo() and sheet.undo_key.isEnabled()


def test_a_change_made_and_unmade_is_written_back(sheet, qapp):
    """After each write the draft measures from what was written, so going
    back to how the visit began writes that back too."""
    pick(sheet.fill_seg, 1)                    # Solid
    _wait_write(qapp, sheet)
    assert sheet.draft().fill == FILL_SOLID
    pick(sheet.fill_seg, 2)                    # Gradient again
    _wait_write(qapp, sheet)
    assert len(sheet.backend.writes) == 2
    assert sheet.backend.store["Flossbud"]["portrait"]["gradient"]["start"] == "#82a4ff"


def test_hiding_the_sheet_writes_what_is_waiting(sheet, qapp):
    sheet._on_look(3)
    assert sheet.backend.writes == []
    sheet.hide()                                          # closed, or another sheet's turn
    assert len(sheet.backend.writes) == 1
    assert not sheet._write_timer.isActive()


# ── Undo changes, Reset, Surprise me ────────────────────────────────────
def test_undo_puts_back_the_whole_entry_the_visit_opened_with(sheet, qapp):
    opened = copy.deepcopy(sheet.backend.store["Flossbud"])
    sheet._on_look(4)
    sheet.poses.tile("waving").click()
    press(sheet.framing.zoom, Qt.Key_Right, 16)               # 100 -> 180 %
    _wait_write(qapp, sheet)
    assert sheet.backend.store["Flossbud"] != opened
    sheet.undo_key.click()
    assert sheet.backend.restores[-1] == ("ttr", "Flossbud", opened)
    assert sheet.backend.store["Flossbud"] == opened
    assert not sheet.can_undo() and not sheet.undo_key.isEnabled()
    d = sheet.draft()
    assert (d.pose, d.zoom, d.pat_name) == ("portrait", 1.0, "stars")
    assert sheet.looks.current() == sheet._matching_look()


def test_reset_writes_the_defaults(sheet, qapp):
    sheet.reset_key.click()
    _wait_write(qapp, sheet)
    d = sheet.draft()
    assert d.fill == FILL_SOLID and d.color is None and d.pat_name is None
    assert sheet.fill_seg.currentIndex() == 0            # Auto
    assert sheet.can_undo()


def test_surprise_me_is_a_look_a_pose_and_a_framing_and_keeps_the_accent(sheet):
    sheet.draft().accent = "#d9a04e"
    sheet._rng = random.Random(4)
    sheet.surprise_key.click()
    d = sheet.draft()
    assert d.accent == "#d9a04e"
    assert sheet._matching_look() is not None
    assert d.zoom != 1.0


# ── Looks ───────────────────────────────────────────────────────────────
def test_a_look_sets_the_backdrop_and_pattern_and_leaves_the_accent(sheet):
    """The reference's applyLook: fill, colours, pattern and its colour;
    the accent has its own row (demo-ui.js)."""
    sheet.draft().accent = "#123456"
    for index, look in enumerate(gp.LOOKS):
        sheet._on_look(index)
        d = sheet.draft()
        _n, fill, start, end, pattern, pattern_color, _a = look
        assert (d.fill, d.pat_name) == (fill, pattern)
        assert d.accent == "#123456"
        assert sheet.looks.current() == index


def test_the_look_the_values_amount_to_is_lit(sheet):
    """However they were reached: Flossbud's saved gradient and stars are
    the Sky Look's, so Sky is lit; a hand edit off it unlights it."""
    assert gp.LOOKS[0][0] == "Sky" and sheet.looks.current() == 0
    sheet.swap_key.click()
    assert sheet.looks.current() is None
    sheet.swap_key.click()
    assert sheet.looks.current() == 0


# ── Backdrop, wells and the palette ─────────────────────────────────────
def test_the_fill_shows_its_wells(sheet):
    pick(sheet.fill_seg, 0)
    assert not any(w.isVisibleTo(sheet) for w in
                   (sheet.well_color, sheet.well_g0, sheet.swap_key, sheet.well_g1))
    pick(sheet.fill_seg, 1)
    assert sheet.well_color.isVisibleTo(sheet) and not sheet.well_g0.isVisibleTo(sheet)
    pick(sheet.fill_seg, 2)
    assert all(w.isVisibleTo(sheet) for w in (sheet.well_g0, sheet.swap_key, sheet.well_g1))
    assert sheet.draft().fill == FILL_GRADIENT


def test_the_swap_key_swaps_the_gradients_ends(sheet):
    d = sheet.draft()
    start, end = d.g_start, d.g_end
    sheet.swap_key.click()
    assert (sheet.draft().g_start, sheet.draft().g_end) == (end, start)
    assert sheet.well_g0.color().lower() == end.lower()


def test_one_well_open_at_a_time_and_a_swatch_closes_it(sheet, qapp):
    sheet.well_g0.click()
    assert sheet.open_well() == "g0" and sheet.backdrop_pal.isVisibleTo(sheet)
    assert sheet.well_g0.is_open()
    sheet.well_pc.click()
    assert sheet.open_well() == "pc"
    assert not sheet.backdrop_pal.isVisibleTo(sheet) and sheet.pattern_pal.isVisibleTo(sheet)
    assert not sheet.well_g0.is_open()
    swatch = sheet.pattern_pal.palette_card.swatches[0]
    swatch.click()
    assert sheet.draft().pat_color.lower() == lp.SWATCHES[0].lower()
    assert sheet.open_well() is None and not sheet.pattern_pal.isVisibleTo(sheet)


def test_a_palette_opens_under_its_own_row(sheet, qapp):
    sheet.well_g0.click()
    qapp.processEvents()
    rows = sheet.page_.rows
    row_bottom = sheet.backdrop_row.mapTo(rows, QPoint(0, sheet.backdrop_row.height())).y()
    pal_top = sheet.backdrop_pal.mapTo(rows, QPoint(0, 0)).y()
    assert 0 <= pal_top - row_bottom + at._PaletteSlot.PULL_UP <= 2


def test_a_well_shows_its_halo_and_the_halo_goes_with_it(sheet, qapp):
    sheet.well_g0.click()
    qapp.processEvents()
    halo = sheet.halo("g0")
    assert halo.target() is sheet.well_g0 and halo.is_on() and halo.isVisible()
    assert halo.parentWidget() is sheet.page_.rows        # not clipped by the wells
    origin = sheet.well_g0.mapTo(sheet.page_.rows, QPoint(0, 0))
    assert halo.geometry().topLeft() == origin - QPoint(lp.HALO, lp.HALO)
    sheet.well_g0.click()
    assert not halo.isVisible()


# ── Pattern and Accent ──────────────────────────────────────────────────
def test_pattern_none_hides_its_well(sheet):
    assert sheet.well_pc.isVisibleTo(sheet)              # stars
    pick(sheet.pattern_seg, 0)
    assert sheet.draft().pat_name is None and not sheet.well_pc.isVisibleTo(sheet)
    pick(sheet.pattern_seg, 1)
    assert sheet.draft().pat_name == "dots" and sheet.well_pc.isVisibleTo(sheet)


def test_accent_game_or_custom(sheet):
    assert sheet.accent_seg.currentIndex() == 0 and not sheet.well_accent.isVisibleTo(sheet)
    pick(sheet.accent_seg, 1)
    assert sheet.draft().accent == "#4a8fe7"              # starts from the game's
    assert sheet.well_accent.isVisibleTo(sheet) and sheet.open_well() == "accent"
    sheet.accent_pal.palette_card.swatches[3].click()
    assert sheet.draft().accent.lower() == lp.SWATCHES[3].lower()
    pick(sheet.accent_seg, 0)
    assert sheet.draft().accent is None


def test_the_sections_are_titles_alone(sheet):
    """The toon's accent is the Color row. Looks, Color and Pose carry no
    helper line: the controls say what they are."""
    assert sheet.accent_row.title() == "Color"
    assert sheet.accent_seg.accessibleName() == "Color"
    for row in (sheet.looks_row, sheet.accent_row, sheet.pose_row):
        assert not row.description()


# ── Pose and Framing ────────────────────────────────────────────────────
def test_a_pose_tile_picks_the_pose(sheet):
    tile = sheet.poses.tile("waving")
    tile.click()
    assert sheet.draft().pose == "waving"
    assert tile.is_on() and not sheet.poses.tile("portrait").is_on()


def test_zoom_turn_and_centre(sheet):
    press(sheet.framing.zoom, Qt.Key_Right, 10)               # 100 -> 150 %
    press(sheet.framing.turn, Qt.Key_Left, 6)                 # 0 -> -30 degrees
    d = sheet.draft()
    assert (d.zoom, d.rotate) == (1.5, -30.0)
    sheet.framing.centre.click()
    d = sheet.draft()
    assert (d.zoom, d.off_x, d.off_y, d.rotate) == (1.0, 0.0, 0.0, 0.0)
    assert sheet.framing.zoom.value() == 100 and sheet.framing.turn.value() == 0


def test_dragging_the_disc_moves_the_toon_and_writes_on_release(sheet, qapp):
    disc = sheet.framing.disc
    centre = disc.rect().center()
    QTest.mousePress(disc, Qt.LeftButton, pos=centre)
    QTest.mouseMove(disc, centre + QPoint(20, 10))
    d = sheet.draft()
    assert d.off_x != 0.0 and d.off_y != 0.0
    QTest.mouseRelease(disc, Qt.LeftButton, pos=centre + QPoint(20, 10))
    _wait_write(qapp, sheet)
    stored = sheet.backend.store["Flossbud"]
    assert "transform" in stored.get("portrait", {})


def test_the_framing_hint_is_under_the_disc(sheet):
    assert sheet.framing.hint.text() == at.DRAG_HINT
    assert sheet.framing_row.description() == at.FRAMING_HELP
    assert sheet.framing.disc.cursor().shape() == Qt.OpenHandCursor


def test_a_clash_toon_has_no_pose_grid_and_no_framing(sheet, qapp):
    sheet.load(_draft(game="cc", toon="Moe", dna="", species="duck"))
    qapp.processEvents()
    assert not sheet.pose_row.isVisibleTo(sheet) and sheet.pose_note_row.isVisibleTo(sheet)
    assert "duck" in sheet.pose_note_row.description()
    assert not sheet.framing_row.isVisibleTo(sheet)
    assert sheet.backdrop_row.isVisibleTo(sheet) and sheet.accent_row.isVisibleTo(sheet)


def test_an_account_with_no_toon_says_so_and_offers_nothing(sheet, qapp):
    sheet.load(_draft(toon="", dna=""))
    qapp.processEvents()
    assert sheet.waiting_row.isVisibleTo(sheet)
    for row in (sheet.looks_row, sheet.backdrop_row, sheet.pattern_row, sheet.accent_row,
                sheet.pose_row, sheet.pose_note_row, sheet.framing_row, sheet.acts):
        assert not row.isVisibleTo(sheet)


# ── the account's other toons ───────────────────────────────────────────
def test_other_toons_only_with_more_than_one(sheet, qapp):
    assert sheet.side.toons.isVisibleTo(sheet)
    sheet.backend._toons = ["Flossbud"]
    sheet.load(_draft())
    assert not sheet.side.toons.isVisibleTo(sheet)


def test_choosing_another_toon_writes_first_then_retargets(sheet):
    sheet._on_look(5)
    box = sheet.side.toons
    box.setCurrentIndex([box.itemData(i) for i in range(box.count())].index("Hector"))
    assert len(sheet.backend.writes) == 1                 # the waiting change first
    assert sheet.backend.retargets == [("ttr", "a1", "Hector")]


def test_a_new_visit_starts_a_new_undo(sheet, qapp):
    sheet._on_look(1)
    _wait_write(qapp, sheet)
    sheet.backend.store["Hector"] = {}
    sheet.load(_draft({}, toon="Hector"))
    assert not sheet.can_undo()
    sheet._on_look(2)
    sheet.undo_key.click()
    assert sheet.backend.restores[-1] == ("ttr", "Hector", {})


# ── the live card ───────────────────────────────────────────────────────
def test_the_card_shows_the_draft_and_takes_no_input(sheet):
    card = sheet.side.card
    assert card.testAttribute(Qt.WA_TransparentForMouseEvents)
    assert card.focusPolicy() == Qt.NoFocus
    sheet._on_look(1)
    _n, fill, start, end, pattern, _pc, _a = gp.LOOKS[1]
    look = card.entry().look if hasattr(card, "entry") else card._entry.look
    assert look == sheet.draft().preview_entry()


def test_the_card_wears_the_star_of_the_main_account(sheet):
    assert sheet.side.card.is_starred()


@pytest.mark.parametrize("dark,ink", [(False, "#0054b8"), (True, "#6ab4ff")])
def test_a_picked_looks_name_is_the_selected_ink(sheet, dark, ink):
    """--seld in light, #6ab4ff in dark (demo-dark.css .p-look.on)."""
    from utils import toonkit as tk
    assert tk.tokens(dark).sel_text.name() == ink


def test_the_sheet_names_no_file_or_store_key(sheet):
    """The player is not told a file name or an internal key: the header
    already says changes apply as they are made."""
    from utils import toonkit as tk
    words = [n.text() for n in sheet.findChildren(tk.Note)]
    assert not any("toon_customizations" in w or "::" in w for w in words)


def test_the_card_follows_the_theme(sheet):
    sheet.apply_theme(True)
    assert sheet.side.card._is_dark is True
    sheet.apply_theme(False)
    assert sheet.side.card._is_dark is False


def test_nothing_in_the_sheet_walks_the_focus_chain_itself():
    import inspect
    src = inspect.getsource(at) + inspect.getsource(lp)
    assert "nextInFocusChain" not in src and "previousInFocusChain" not in src
    for stored in ("= self.verticalScrollBar()", "= self.viewport()"):
        assert stored not in src


def test_the_palette_comes_in_at_once_under_reduced_motion(sheet, qapp):
    sheet.well_g0.click()
    card = sheet.backdrop_pal.palette_card
    assert card._drop == 1.0 and card._fx == 1.0
    sw = card.swatches[0]
    assert sw.y() == lp.PAL_PAD_Y + 2




def test_refused_pose_keeps_selection_but_only_the_preview_shows_the_substitute(
        sheet, render_cache, monkeypatch):
    from tests._render_fixtures import complete_set
    from utils.widget_text import tooltip_words
    facade, store, _ = render_cache
    monkeypatch.setattr(sheet.backend, "portrait", at.AppearanceBackend().portrait)
    complete_set(store, "ttr", "Flossbud", "74000001", "#ff0000")
    sheet.load(_draft({"pose": "waving"}, dna="74000001"))
    complete_set(store, "ttr", "Flossbud", "74000002", "#00ff00", refused={"waving"})
    facade.set_promoted.emit("ttr", "Flossbud")
    tile = sheet.poses.tile("waving")
    assert tile.is_on() and sheet.draft().pose == "waving"
    assert not tile.isEnabled() and not tile.has_art()
    assert "unavailable" in tooltip_words(tile).lower()
    assert sheet.framing.disc._art.toImage().pixelColor(0, 0).name() == "#00ff00"
    assert not sheet.backend.writes
    facade.discovered("ttr", "Flossbud", "74000001")
    assert tile.isEnabled() and tile.has_art() and tile.is_on()
    assert tooltip_words(tile) == "Waving"


def test_a_cached_outfit_updates_the_open_pose_picker_without_editing_the_draft(
        sheet, render_cache, monkeypatch):
    from tests._render_fixtures import complete_set
    facade, store, _ = render_cache
    monkeypatch.setattr(sheet.backend, "portrait", at.AppearanceBackend().portrait)
    complete_set(store, "ttr", "Flossbud", "74000002", "#00ff00")
    complete_set(store, "ttr", "Flossbud", "74000001", "#ff0000")
    sheet.load(_draft(dna="74000001"))
    disc = sheet.framing.disc
    assert disc._art.toImage().pixelColor(0, 0).name() == "#ff0000"
    facade.discovered("ttr", "Flossbud", "74000002")
    assert disc._art.toImage().pixelColor(0, 0).name() == "#00ff00"
    assert all(tile._art.toImage().pixelColor(0, 0).name() == "#00ff00"
               for tile in sheet.poses.tiles())
    assert not sheet._write_timer.isActive()
    assert sheet.backend.writes == []
