from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QPixmap
from utils.widgets.primary_toon_slot import PrimaryToonSlot


def test_fixed_38px(qapp):
    w = PrimaryToonSlot(game="ttr")
    assert w.sizeHint() == QSize(38, 38)
    assert w.minimumSize() == QSize(38, 38)


def test_set_toon_marks_set(qapp):
    w = PrimaryToonSlot(game="ttr")
    w.set_toon(species="DOG", accent="#8ab6f0", slot_number=1)
    assert w.is_set() is True


def test_unset_is_default(qapp):
    w = PrimaryToonSlot(game="cc")
    assert w.is_set() is False


def test_clear_resets(qapp):
    w = PrimaryToonSlot(game="ttr")
    w.set_toon(species="DOG", accent="#8ab6f0", slot_number=1)
    w.clear()
    assert w.is_set() is False


def test_click_emits(qapp):
    w = PrimaryToonSlot(game="ttr")
    fired = []
    w.clicked.connect(lambda: fired.append(1))
    w._emit_click()
    assert fired == [1]


def test_paints_without_error_both_states(qapp):
    # grab() exercises paintEvent for set + unset; must not raise
    w = PrimaryToonSlot(game="ttr"); w.resize(38, 38)
    w.grab()
    w.set_toon(species="HORSE", accent=None, slot_number=2)  # accent None -> game accent
    w.grab()


def test_set_toon_none_species_is_unset_but_keeps_badge(qapp):
    w = PrimaryToonSlot(game="ttr")
    w.set_toon(species=None, accent=None, slot_number=3)
    assert w.is_set() is False
    w.grab()  # paints dashed + badge without error


def test_pose_ready_latches_after_load(qapp, monkeypatch, render_cache):
    """A second pose landing for a warm tile must not re-render it."""
    _, _, pf = render_cache
    import utils.overlay.radial_portrait as rp

    state = {"warm": False, "calls": 0}

    class _FakeRender:
        previous = False

        def __init__(self, warm):
            self.status = "complete" if warm else "pending"
            pm = QPixmap(38, 38)
            pm.fill(Qt.black)  # non-null -> has_portrait() True once assigned
            self.pixmap = pm

    def _fake_render(*args, **kwargs):
        state["calls"] += 1
        return _FakeRender(state["warm"])

    monkeypatch.setattr(rp, "render_account_portrait", _fake_render)

    dna = "74090202010000000000000000000000"
    w = PrimaryToonSlot(game="ttr")
    w.set_toon(toon_name="Moe", dna=dna, species="HORSE", slot_number=1)
    assert w.has_portrait() is False  # cold cache: silhouette still showing

    # The pose fetch completes and warms the disk cache.
    state["warm"] = True
    state["calls"] = 0
    pf.render_landed.emit("ttr", "Moe", "portrait")
    assert w.has_portrait() is True   # real portrait now loaded
    assert state["calls"] == 1

    # A duplicate notification must not start a feedback loop.
    pf.render_landed.emit("ttr", "Moe", "portrait")
    assert state["calls"] == 1, "pose_ready re-rendered after load -> feedback storm"


def test_an_already_visible_account_tile_tracks_the_current_set(qapp, render_cache):
    from tests._render_fixtures import complete_set
    _, store, pf = render_cache
    complete_set(store, "ttr", "Moe", "74000001", "#ff0000")
    w = PrimaryToonSlot("ttr")
    w.set_toon(toon_name="Moe", dna="74000001")
    assert w.has_portrait()
    assert w._portrait.toImage().pixelColor(19, 19).name() == "#ff0000"
    complete_set(store, "ttr", "Moe", "74000002", "#00ff00")
    pf.set_promoted.emit("ttr", "Moe")
    assert w._portrait.toImage().pixelColor(19, 19).name() == "#00ff00"


def test_a_repaired_pose_replaces_the_fallback_in_a_warm_tile(qapp, render_cache):
    from pathlib import Path
    from tests._render_fixtures import complete_set, real_png
    _, store, pf = render_cache
    complete_set(store, "ttr", "Moe", "74000001", "#ff0000")
    complete_set(store, "ttr", "Moe", "74000002", "#00ff00")
    path = store.path_for("ttr", "Moe", "74000002", "portrait")
    Path(path).unlink()
    w = PrimaryToonSlot("ttr")
    w.set_toon(toon_name="Moe", dna="74000002")
    assert w._portrait.toImage().pixelColor(19, 19).name() == "#ff0000"
    real_png(path, "#00ff00")
    pf.render_landed.emit("ttr", "Moe", "portrait")
    assert w._portrait.toImage().pixelColor(19, 19).name() == "#00ff00"
