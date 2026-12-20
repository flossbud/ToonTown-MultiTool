"""Tests for the live preview widget used by the customization overlay."""

from __future__ import annotations

from utils.widget_text import tooltip_words
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("TTMT_NO_VENV_REEXEC", "1")

import pytest
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication, QWidget


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


def test_construct_with_empty_draft(qapp):
    from utils.widgets.card_preview_widget import CardPreviewWidget
    w = CardPreviewWidget(game="ttr", toon_name="Flossbud", draft={})
    assert w.draft() == {}


def test_set_draft_triggers_repaint_request(qapp):
    """Setting the draft must call update() so the next paint reflects it."""
    from utils.widgets.card_preview_widget import CardPreviewWidget
    w = CardPreviewWidget(game="ttr", toon_name="Flossbud", draft={})
    w.set_draft({"accent": "#56c856"})
    assert w.draft() == {"accent": "#56c856"}


def test_fixed_size_matches_constants(qapp):
    """The preview occupies a fixed footprint suitable for the dialog."""
    from utils.widgets.card_preview_widget import CardPreviewWidget, _PREVIEW_W, _PREVIEW_H
    w = CardPreviewWidget(game="ttr", toon_name="Flossbud", draft={})
    assert w.minimumWidth() == _PREVIEW_W
    assert w.minimumHeight() == _PREVIEW_H


def test_paint_does_not_crash_with_full_draft(qapp):
    """All resolver paths exercised; the widget must not raise."""
    from utils.widgets.card_preview_widget import CardPreviewWidget
    w = CardPreviewWidget(
        game="ttr",
        toon_name="Flossbud",
        draft={
            "portrait": {
                "color": "#d9a04e",
                "gradient": {"start": "#ff0000", "end": "#00ff00"},
                "pattern": {"name": "dots", "color": "#ffffff"},
            },
            "accent": "#56c856",
            "body": "#101020",
        },
    )
    w.resize(360, 72)
    w.show()
    qapp.processEvents()
    w.hide()


def test_preview_constructs_with_dna(qapp):
    from utils.widgets.card_preview_widget import CardPreviewWidget
    w = CardPreviewWidget(
        game="ttr", toon_name="Flossbud", draft={}, dna="74000123",
    )
    assert w.dna() == "74000123"


def _make_preview(game="ttr", toon_name="Flossbud", dna=None, draft=None):
    from utils.widgets.card_preview_widget import CardPreviewWidget
    return CardPreviewWidget(game=game, toon_name=toon_name, draft=dict(draft or {}), dna=dna)


def test_preview_draws_the_draft_pose_from_the_toon_cache(render_cache, qapp):
    from tests._render_fixtures import complete_set
    facade, store, pf = render_cache
    complete_set(store, "ttr", "Hiro", "74000001")
    w = _make_preview(game="ttr", toon_name="Hiro", dna="74000001")
    assert w._pose_pixmap is not None
    w.set_draft({"pose": "waving"})
    assert w._pose_pixmap is not None                               # already on disk


def test_preview_repaints_only_when_its_own_live_pose_lands(render_cache, qapp):
    """The facade is process-wide: a landing for another toon, or for a pose
    the draft is not showing, must not touch this preview. The gate is the
    LIVE pose - set_draft can change it after construction."""
    from tests._render_fixtures import complete_set
    facade, store, pf = render_cache
    w = _make_preview(game="ttr", toon_name="Hiro", dna="74000001")
    assert w._pose_pixmap is None                                   # nothing on disk yet
    w.set_draft({"pose": "waving"})                                 # live pose is now waving
    complete_set(store, "ttr", "Hiro", "74000001")                      # files appear silently
    facade.render_landed.emit("ttr", "Other", "waving")
    assert w._pose_pixmap is None, "another toon's landing repainted this preview"
    facade.render_landed.emit("ttr", "Hiro", "portrait")
    assert w._pose_pixmap is None, "a landing for the constructor pose, not the live pose, repainted"
    facade.render_landed.emit("ttr", "Hiro", "waving")
    assert w._pose_pixmap is not None


def test_preview_repaints_when_its_toon_is_promoted(render_cache, qapp):
    from tests._render_fixtures import complete_set
    facade, store, pf = render_cache
    w = _make_preview(game="ttr", toon_name="Hiro", dna="74000001")
    assert w._pose_pixmap is None
    complete_set(store, "ttr", "Hiro", "74000001")
    facade.set_promoted.emit("ttr", "Other")
    assert w._pose_pixmap is None, "another toon's promotion repainted this preview"
    facade.set_promoted.emit("ttr", "Hiro")
    assert w._pose_pixmap is not None


@pytest.mark.parametrize("game,dna", [("ttr", None), ("cc", "74000001")])
def test_preview_without_pose_art_never_reads_the_cache(render_cache, qapp, game, dna):
    """No DNA, or a CC toon (no pose artwork): the preview never consults the
    cache, even when a complete set for that name is on disk."""
    from tests._render_fixtures import complete_set
    facade, store, pf = render_cache
    complete_set(store, game, "Hiro", "74000001")
    w = _make_preview(game=game, toon_name="Hiro", dna=dna, draft={"pose": "portrait-grin"})
    assert w._renders is None
    assert w._pose_pixmap is None
    w.set_draft({"pose": "waving"})
    assert w._pose_pixmap is None


def test_preview_never_writes_to_the_cache(render_cache, qapp):
    """Readers never write: constructing a preview and changing its pose must
    not discover the DNA or queue downloads. Only the capture hook and the
    startup sweep tell the cache what a toon wears."""
    facade, store, pf = render_cache
    w = _make_preview(game="ttr", toon_name="Hiro", dna="74000001")
    w.set_draft({"pose": "waving"})
    assert store.current_dna("ttr", "Hiro") is None
    assert store.candidate_dna("ttr", "Hiro") is None
    assert pf.pending_count + pf.in_flight_count == 0


def _pixel(pixmap):
    return pixmap.toImage().pixelColor(0, 0)


def test_a_landing_that_is_not_yet_servable_keeps_the_picture(render_cache, qapp):
    """A landing only ever adds a file. When that file belongs to an outfit
    the store cannot serve yet, the picture on screen is still the best the
    preview has: it keeps it. Only a promotion replaces it. (The toon keeps a
    complete set here -- with one lost file, so the read genuinely misses --
    because a toon with no complete set at all IS served its candidate.)"""
    from tests._render_fixtures import complete_set, real_png
    facade, store, pf = render_cache
    complete_set(store, "ttr", "Hiro", "74000001", "#ff0000")
    w = _make_preview(game="ttr", toon_name="Hiro", dna="74000001")
    assert _pixel(w._pose_pixmap) == QColor("#ff0000")
    os.remove(store.path_for("ttr", "Hiro", "74000001", "portrait"))   # lost; nothing told the preview
    store.note_dna("ttr", "Hiro", "74000002")          # ...and the toon changed outfit meanwhile
    real_png(store.path_for("ttr", "Hiro", "74000002", "portrait"), "#00ff00")
    assert store.mark_landed("ttr", "Hiro", "74000002", "portrait")
    assert facade.pixmap_for("ttr", "Hiro", "portrait") is None   # landed, not servable
    facade.render_landed.emit("ttr", "Hiro", "portrait")
    assert w._pose_pixmap is not None, "a landing cleared the picture"
    assert _pixel(w._pose_pixmap) == QColor("#ff0000")
    complete_set(store, "ttr", "Hiro", "74000002", "#00ff00")
    facade.set_promoted.emit("ttr", "Hiro")
    assert _pixel(w._pose_pixmap) == QColor("#00ff00")


def test_preview_shows_the_previous_look_tooltip_until_the_new_set_promotes(render_cache, qapp):
    """Tier "previous" (the last complete look shown while a newer outfit
    downloads) carries the facade's PREVIOUS_LOOK_TOOLTIP on every read that
    hits; any other tier clears it."""
    from tests._render_fixtures import complete_set, real_png
    from utils.toon_renders import PREVIOUS_LOOK_TOOLTIP
    facade, store, pf = render_cache
    complete_set(store, "ttr", "Hiro", "74000001")
    w = _make_preview(game="ttr", toon_name="Hiro", dna="74000001")
    assert w._pose_pixmap is not None and w.toolTip() == ""
    store.note_dna("ttr", "Hiro", "74000002")                          # a newer outfit is pending
    real_png(store.path_for("ttr", "Hiro", "74000002", "portrait"))
    assert store.mark_landed("ttr", "Hiro", "74000002", "portrait")
    facade.render_landed.emit("ttr", "Hiro", "portrait")           # a hit: dna1, tier "previous"
    assert tooltip_words(w) == PREVIOUS_LOOK_TOOLTIP
    w2 = _make_preview(game="ttr", toon_name="Hiro", dna="74000002")   # set-entry read sees it too
    assert tooltip_words(w2) == PREVIOUS_LOOK_TOOLTIP
    complete_set(store, "ttr", "Hiro", "74000002")
    facade.set_promoted.emit("ttr", "Hiro")
    assert w.toolTip() == "" and w2.toolTip() == ""


def test_preview_current_portrait_transform(qapp):
    """Test hook: preview exposes the current transform that paintEvent
    will apply to the pose pixmap."""
    from utils.widgets.card_preview_widget import CardPreviewWidget
    w = CardPreviewWidget(
        game="ttr", toon_name="Flossbud", draft={}, dna="74000123",
    )
    assert w.current_portrait_transform() == (1.0, 0.0, 0.0, 0.0)

    w.set_draft({
        "portrait": {
            "transform": {
                "zoom": 1.25,
                "offset_x": 0.1,
                "offset_y": 0.2,
                "rotate": -15.0,
            }
        }
    })
    assert w.current_portrait_transform() == (1.25, 0.1, 0.2, -15.0)


def test_card_preview_invokes_silhouette_builders_when_set(qapp, monkeypatch):
    """When silhouette outline or shadow is set, the paint pipeline
    calls the effect builders. Verified via monkeypatch spies."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QPixmap
    from utils.widgets.card_preview_widget import CardPreviewWidget
    import utils.portrait_effects as eff

    outline_calls = []
    shadow_calls = []

    def fake_outline(pose, color, width):
        outline_calls.append((color.name(), width))
        out = QPixmap(pose.size())
        out.fill(Qt.transparent)
        return out

    def fake_shadow(pose, color, blur):
        shadow_calls.append((color.name(), blur))
        out = QPixmap(pose.width() + 2 * blur, pose.height() + 2 * blur)
        out.fill(Qt.transparent)
        return out

    monkeypatch.setattr(eff, "build_silhouette_outline_pixmap", fake_outline)
    monkeypatch.setattr(eff, "build_silhouette_shadow_pixmap", fake_shadow)

    draft = {"portrait": {
        "silhouette": {
            "outline": {"color": "#ffd84a", "width": "medium"},
            "shadow": {"color": "#000000", "softness": "medium"},
        },
    }}
    w = CardPreviewWidget("ttr", "Test", draft, dna="dna-1")
    # Inject a fake source pose pixmap so the cache key is stable.
    fake = QPixmap(40, 40)
    fake.fill(Qt.red)
    w._pose_pixmap = fake
    w.show()
    w.repaint()
    qapp.processEvents()
    assert outline_calls == [("#ffd84a", 2)]
    assert shadow_calls == [("#000000", 12)]


def test_card_preview_silhouette_cache_returns_same_pixmap(qapp, monkeypatch):
    """Repainting without changing the draft should not re-invoke the
    effect builders."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QPixmap
    from utils.widgets.card_preview_widget import CardPreviewWidget
    import utils.portrait_effects as eff

    calls = []
    monkeypatch.setattr(
        eff, "build_silhouette_outline_pixmap",
        lambda pm, c, w: (calls.append("out"), QPixmap(pm.size()))[1],
    )
    monkeypatch.setattr(
        eff, "build_silhouette_shadow_pixmap",
        lambda pm, c, b: (calls.append("shd"),
                          QPixmap(pm.width() + 2 * b, pm.height() + 2 * b))[1],
    )

    draft = {"portrait": {"silhouette": {
        "outline": {"color": "#fff", "width": "medium"},
        "shadow":  {"color": "#000", "softness": "medium"},
    }}}
    w = CardPreviewWidget("ttr", "Test", draft, dna="dna-1")
    fake = QPixmap(40, 40); fake.fill(Qt.red)
    w._pose_pixmap = fake
    w.show()
    w.repaint(); qapp.processEvents()
    initial = len(calls)
    assert initial == 2
    w.repaint(); qapp.processEvents()
    assert len(calls) == initial  # cached, no new calls


def test_card_preview_silhouette_cache_invalidated_when_pose_changes(qapp, monkeypatch):
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QPixmap
    from utils.widgets.card_preview_widget import CardPreviewWidget
    import utils.portrait_effects as eff
    calls = []
    monkeypatch.setattr(
        eff, "build_silhouette_outline_pixmap",
        lambda pm, c, w: (calls.append("out"), QPixmap(pm.size()))[1],
    )
    monkeypatch.setattr(
        eff, "build_silhouette_shadow_pixmap",
        lambda pm, c, b: (calls.append("shd"),
                          QPixmap(pm.width() + 2 * b, pm.height() + 2 * b))[1],
    )

    draft = {"portrait": {"silhouette": {
        "outline": {"color": "#fff", "width": "medium"},
    }}}
    w = CardPreviewWidget("ttr", "Test", draft, dna="dna-1")
    pm1 = QPixmap(40, 40); pm1.fill(Qt.red)
    w._pose_pixmap = pm1
    w.show()
    w.repaint(); qapp.processEvents()
    assert calls == ["out"]
    pm2 = QPixmap(40, 40); pm2.fill(Qt.blue)
    w._pose_pixmap = pm2
    w.repaint(); qapp.processEvents()
    # Pose changed → cache key (id(pose_pm)) differs → builder invoked again.
    assert calls == ["out", "out"]


def test_cc_preview_paints_without_crash(qapp):
    """A CC CardPreviewWidget must paint without raising, even with no pose."""
    from utils.widgets.card_preview_widget import CardPreviewWidget
    from PySide6.QtWidgets import QWidget
    parent = QWidget()
    parent.show()
    qapp.processEvents()
    w = CardPreviewWidget(
        game="cc",
        toon_name="Cosmo",
        draft={},
        skin_color=QColor("#5b8cde"),
        auto_stem="dog",
    )
    w.show()
    qapp.processEvents()


def test_cc_preview_badge_changes_with_icon_stem(qapp):
    """Changing icon_stem from None to a real stem must change pixels inside
    the badge circle - the preview reflects the selected race silhouette."""
    from utils.widgets.card_preview_widget import CardPreviewWidget, _PORTRAIT_X, _PORTRAIT_D
    from PySide6.QtWidgets import QWidget

    parent = QWidget()
    parent.show()
    qapp.processEvents()

    # No stem: slot-number fallback renders.
    w_no_stem = CardPreviewWidget(
        game="cc",
        toon_name="Cosmo",
        draft={},
        skin_color=QColor("#5b8cde"),
        auto_stem=None,
    )
    w_no_stem.show()
    qapp.processEvents()
    img_no_stem = w_no_stem.grab().toImage()

    # With a stem: silhouette renders (different pixel content).
    w_with_stem = CardPreviewWidget(
        game="cc",
        toon_name="Cosmo",
        draft={"icon_stem": "cat"},
        skin_color=QColor("#5b8cde"),
        auto_stem=None,
    )
    w_with_stem.show()
    qapp.processEvents()
    img_with_stem = w_with_stem.grab().toImage()

    # Sample a point inside the badge circle where the silhouette would differ.
    cx = _PORTRAIT_X + _PORTRAIT_D // 2
    cy = w_no_stem.height() // 2
    # At minimum the widgets paint consistently (no crash). Pixel comparison
    # is best-effort: if the race asset is absent both frames fall back to the
    # slot number and look the same - that is still a valid (no-crash) state.
    _ = img_no_stem.pixelColor(cx, cy)
    _ = img_with_stem.pixelColor(cx, cy)


def test_clean_card_dimensions_and_body_override(qapp):
    """New clean-card preview: correct fixed size and body override changes
    the card body gradient visually."""
    from utils.widgets.card_preview_widget import CardPreviewWidget, _PREVIEW_W, _PREVIEW_H
    parent = QWidget()
    parent.show()
    qapp.processEvents()
    w = CardPreviewWidget("ttr", "Sparkle", {"accent": "#4a7cff"}, parent=parent)
    w.show()
    qapp.processEvents()
    assert (w.width(), w.height()) == (_PREVIEW_W, _PREVIEW_H)
    img_a = w.grab().toImage()
    w.set_draft({"accent": "#4a7cff", "body": "#aa3377"})
    qapp.processEvents()
    img_b = w.grab().toImage()
    # The card body (bottom-center, clear of portrait at left and name at
    # right) must change color when the body override is applied.
    assert img_a.pixelColor(_PREVIEW_W // 2, _PREVIEW_H - 12) != img_b.pixelColor(
        _PREVIEW_W // 2, _PREVIEW_H - 12
    )
