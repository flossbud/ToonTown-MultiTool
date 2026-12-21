"""The updater window ("Glow-up", utils/rollcall/glowup.py) as a state machine
over the engine contract, plus the toon it shows (glowup_toon.py) and the
version names. The timer engine's clock is stopped: the tests emit its
signals themselves, and the window's own clock is motion's frozen one."""
import json
import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt                                        # noqa: E402
from PySide6.QtGui import QColor, QImage                             # noqa: E402
from PySide6.QtTest import QTest                                     # noqa: E402

from utils.rollcall import glowup as G                               # noqa: E402
from utils.rollcall import glowup_toon as toons                      # noqa: E402
from utils.rollcall import motion                                    # noqa: E402
from utils.rollcall.engine import (                                  # noqa: E402
    GLOWUP_CLOSING, GLOWUP_INSTALLING, GLOWUP_UNPACKING, INDETERMINATE, Failure,
    FakeEngine, Flavor, Installed,
)

FLAVOR = Flavor(version="v0.8.0-alpha.2", build=412)
OLD = Installed("v0.8.0-alpha.1", 380, "C:\\x", False)
DNA = "t\x05\x01\x00".encode().hex() + "00" * 20          # hex, as recent_toons stores it
_OPEN = []


def _png(color="#3366cc", size=64) -> bytes:
    """A small opaque square: a stand-in toon render."""
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice
    image = QImage(size, size, QImage.Format_ARGB32)
    image.fill(QColor(color))
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.WriteOnly)
    image.save(buffer, "PNG")
    return bytes(data)


TOON = toons.ToonPick("file", "", b"")


@pytest.fixture(autouse=True)
def frozen_clock(qapp):
    motion.set_now(0)
    motion.set_reduced(False)
    yield
    motion.set_now(None)
    motion.set_reduced(False)
    while _OPEN:
        window = _OPEN.pop()
        window.engine._timer.stop()
        window._frame.stop()
        window._poll.stop()
        window.close_now()
        window.deleteLater()


def _engine(**kwargs):
    kwargs.setdefault("installed", OLD)
    engine = FakeEngine(flavor=FLAVOR, **kwargs)
    engine._timer.setInterval(10_000_000)        # the tests are the clock
    return engine


def _window(engine=None, *, toon=TOON, handoff=False, logs=None, opened=None):
    engine = engine or _engine()
    window = G.GlowupWindow(engine, toon=toon, handoff=handoff,
                            log=(logs.append if logs is not None else (lambda m: None)),
                            open_file=(opened.append if opened is not None else (lambda p: None)))
    _OPEN.append(window)
    window.start()
    window._on_check_min()
    return window


def _ready(**kwargs):
    window = _window(**kwargs)
    assert window.state == G.READY
    return window


def _labels(window):
    return [(c.kind, c.text()) for c in window.controls() if isinstance(c, G.GlowButton)]


# ── Version names (README question 6) ──────────────────────────────────────

@pytest.mark.parametrize("old,new,expected", [
    ("v0.8.0-alpha.1", "v0.8.0-alpha.2", ("alpha.1", "alpha.2")),
    ("v0.8.0", "v0.8.1", ("0.8.0", "0.8.1")),
    ("v0.8.0-alpha.3", "v0.8.0", ("0.8.0-alpha.3", "0.8.0")),
    ("v0.7.9-alpha.2", "v0.8.0-alpha.3", ("0.7.9-alpha.2", "0.8.0-alpha.3")),
    ("v0.8.0-alpha.2", "v0.8.0-beta.1", ("0.8.0-alpha.2", "0.8.0-beta.1")),
    ("", "v0.8.0", ("", "0.8.0")),
    ("garbage", "v1.0.0", ("garbage", "1.0.0")),
])
def test_version_names(old, new, expected):
    assert G.version_names(old, new) == expected


def test_relation_follows_the_build_number():
    assert G.relation(None, FLAVOR) == "absent"
    assert G.relation(OLD, FLAVOR) == "older"
    assert G.relation(Installed("v0.8.0-alpha.2", 412, "", False), FLAVOR) == "same"
    assert G.relation(Installed("v0.8.1", 460, "", False), FLAVOR) == "newer"
    # No build number recorded: the tag decides, and anything else is older.
    assert G.relation(Installed("v0.8.0-alpha.2", 0, "", False), FLAVOR) == "same"
    assert G.relation(Installed("v0.7.0", 0, "", False), FLAVOR) == "older"


# ── Check, and what it ends in ─────────────────────────────────────────────

def test_check_waits_for_the_minimum_and_the_toon(qapp):
    window = G.GlowupWindow(_engine(), toon=None, log=lambda m: None)
    _OPEN.append(window)
    window._loader.start = lambda config_dir: None     # the fetch never answers
    window.start()
    assert window.state == G.CHECK
    window._on_check_min()
    assert window.state == G.CHECK                     # the toon is still out
    window._on_toon_wait_over()
    assert window.state == G.READY and window.pick.stamp == "default:timeout"


def test_the_stamp_names_engine_versions_and_toon():
    logs = []
    _window(logs=logs)
    assert logs == ["glowup window, engine=fake, v0.8.0-alpha.1 -> v0.8.0-alpha.2, toon=file"]


@pytest.mark.parametrize("installed,state,title", [
    (None, G.ABSENT, "MultiTool isn\u2019t on this PC"),
    (Installed("v0.8.0-alpha.2", 412, "", False), G.CURRENT, "You\u2019re already on alpha.2"),
    (Installed("v0.8.1", 460, "", False), G.NEWER, "You\u2019re already on 0.8.1"),
])
def test_nothing_to_do_states(installed, state, title):
    window = _window(_engine(installed=installed))
    assert window.state == state
    assert window.texts()[0] == title
    assert _labels(window) == [("ghost", "Close")]
    assert window.engine.opened == 0


def test_not_installed_never_looks_for_a_toon():
    logs = []
    _window(_engine(installed=None), toon=None, logs=logs)
    assert logs[0].endswith("toon=default:not-installed")


def test_newer_names_both_versions():
    window = _window(_engine(installed=Installed("v0.8.1", 460, "", False)))
    assert window.texts()[1] == "That\u2019s newer than this updater (0.8.0-alpha.2). Nothing to do."


# ── Ready ──────────────────────────────────────────────────────────────────

def test_ready_has_one_option_and_no_backup_switch():
    window = _ready()
    assert window.texts() == ("Ready to update",
                              "Found alpha.1. Your accounts, keysets and settings stay as they are.")
    options = [c for c in window.controls() if isinstance(c, G.GlowOption)]
    assert [o.text() for o in options] == ["Open MultiTool when it\u2019s done"]
    assert options[0].isChecked()
    assert _labels(window) == [("gold", "Update now")]


def test_update_now_runs_and_shows_unpacking():
    window = _ready()
    window.gold.click()
    assert window.state == G.UNPACK
    assert window.texts() == ("Unpacking alpha.2", "Cancel now and alpha.1 stays exactly as it was.")
    assert _labels(window) == [("ghost", "Cancel")]
    assert window.close_button.isEnabled()


def test_progress_maps_onto_the_split_and_never_goes_back():
    window = _ready()
    window.gold.click()
    engine = window.engine
    engine.step_progress.emit(GLOWUP_UNPACKING, INDETERMINATE)
    assert window.progress() == 0.0
    engine.step_progress.emit(GLOWUP_UNPACKING, 0.5)
    assert window.progress() == pytest.approx(G.SPLIT * 0.5)
    engine.step_progress.emit(GLOWUP_UNPACKING, 0.2)        # late and lower: ignored
    assert window.progress() == pytest.approx(G.SPLIT * 0.5)
    engine.step_progress.emit(GLOWUP_INSTALLING, 0.0)
    assert window.state == G.INSTALL and window.progress() == pytest.approx(G.SPLIT)
    assert window.texts() == ("Installing", "Clearing out the old files.")
    assert _labels(window) == [] and not window.close_button.isEnabled()
    engine.step_progress.emit(GLOWUP_INSTALLING, 0.5)
    assert window.progress() == pytest.approx(G.SPLIT + (1 - G.SPLIT) * 0.5)
    assert window.layout_now().percent is not None


def test_the_percent_follows_the_progress():
    window = _ready()
    window.gold.click()
    window.engine.step_progress.emit(GLOWUP_UNPACKING, 0.25)
    assert round(window.progress() * 100) == round(G.SPLIT * 25)
    # The percent's text block is rebuilt when the whole number changes.
    assert window._layout.percent is not None


# ── Cancel ─────────────────────────────────────────────────────────────────

def test_cancel_stops_then_drains_back_to_ready():
    logs = []
    window = _ready(logs=logs)
    window.gold.click()
    window.engine.step_progress.emit(GLOWUP_UNPACKING, 0.4)
    window.ghost.click()
    assert window.state == G.STOPPING
    assert window.texts() == ("Unpacking alpha.2", "Stopping. alpha.1 stays as it was.")
    assert _labels(window) == [] and not window.close_button.isEnabled()
    window.engine.cancelled.emit()
    assert window.state == G.READY and window.progress() == 0.0
    assert window.shown_progress() == pytest.approx(G.SPLIT * 0.4)   # the drain starts full
    motion.advance(G.DRAIN_MS)
    assert window.shown_progress() == 0.0
    assert "glowup: stopped; back to Ready" in logs


def test_the_close_button_is_cancel_while_unpacking():
    window = _ready()
    window.gold.click()
    window.close_button.click()
    assert window.state == G.STOPPING


def test_cancel_is_refused_once_the_engine_says_so():
    window = _ready()
    window.gold.click()
    window.engine._cancel_asked = True                  # can_cancel() is now False
    window.ghost.click()
    assert window.state == G.UNPACK


def test_a_declined_prompt_returns_to_ready():
    window = _ready(engine=_engine(declined=True))
    window.gold.click()
    assert window.state == G.UNPACK
    QTest.qWait(FakeEngine.GLOW_START_MS + 200)
    assert window.state == G.READY


# ── Done ───────────────────────────────────────────────────────────────────

def test_done_opens_the_app_after_two_seconds():
    window = _ready()
    window.gold.click()
    window.engine.finished.emit()
    assert window.state == G.DONE and window.progress() == 1.0
    assert window.texts() == ("You\u2019re on alpha.2", "Everything carried over. Opening MultiTool\u2026")
    assert _labels(window) == [] and window._open_timer.isActive()
    assert window._open_timer.interval() == G.DONE_OPEN_MS
    window._open_timer.timeout.emit()
    assert window.engine.opened == 1 and not window.isVisible()


def test_done_with_the_option_off_offers_open_and_close():
    window = _ready()
    window.option.click()
    assert window.open_when_done is False
    window.gold.click()
    window.engine.finished.emit()
    assert window.texts() == ("You\u2019re on alpha.2", "Everything carried over.")
    assert _labels(window) == [("gold", "Open MultiTool"), ("ghost", "Close")]
    window.ghost.click()
    assert window.engine.opened == 0


def test_the_lift_peaks_and_lands():
    window = _ready()
    window.gold.click()
    window.engine.finished.emit()
    assert window.lift() == 0.0
    motion.advance(G.LIFT_MS * 0.4)
    assert window.lift() == pytest.approx(G.LIFT_PX)
    motion.advance(G.LIFT_MS * 0.6)
    assert window.lift() == 0.0


def test_reduced_motion_has_no_lift_no_pulse_no_drain():
    motion.set_reduced(True)
    window = _ready()
    assert window.silhouette_alpha() == G.SIL_ALPHA
    window.gold.click()
    window.engine.step_progress.emit(GLOWUP_UNPACKING, 0.5)
    window.engine.failed.emit(Failure(1, "", "", previous_intact=True))
    assert window.shown_progress() == 0.0 and window.grey() == G.GREY
    window._run()
    window.engine.finished.emit()
    motion.advance(G.LIFT_MS * 0.4)
    assert window.lift() == 0.0


def test_check_pulses_between_the_two_opacities():
    window = G.GlowupWindow(_engine(), toon=TOON, log=lambda m: None)
    _OPEN.append(window)
    assert window.state == G.CHECK
    assert window.silhouette_alpha() == pytest.approx(G.SIL_ALPHA)
    motion.advance(G.PULSE_MS / 2)
    assert window.silhouette_alpha() == pytest.approx(G.PULSE_LOW)
    motion.advance(G.PULSE_MS / 2)
    assert window.silhouette_alpha() == pytest.approx(G.SIL_ALPHA)


# ── Fail ───────────────────────────────────────────────────────────────────

def test_a_failure_with_the_old_version_back_offers_try_again_and_details():
    opened = []
    window = _ready(opened=opened)
    window.gold.click()
    window.engine.step_progress.emit(GLOWUP_UNPACKING, 0.7)
    window.engine.failed.emit(Failure(1, "h", "b", log_path="C:\\rc.log", previous_intact=True))
    assert window.state == G.FAIL
    assert window.texts() == ("That didn\u2019t work",
                              "alpha.1 has been put back exactly as it was. Nothing was lost.")
    assert _labels(window) == [("gold", "Try again"), ("ghost", "Details")]
    window.ghost.click()
    assert opened == ["C:\\rc.log"]
    motion.advance(G.GREY_MS)
    assert window.grey() == pytest.approx(G.GREY)
    window.gold.click()
    assert window.state == G.UNPACK and window.progress() == 0.0 and window.grey() == 0.0


def test_a_failure_that_cannot_vouch_for_the_restore_says_so():
    window = _ready()
    window.gold.click()
    window.engine.failed.emit(Failure(2, "", "", previous_intact=False))
    assert window.texts() == ("The update didn\u2019t finish.",
                              "Run the updater again to repair MultiTool.")
    assert _labels(window) == [("gold", "Try again"), ("ghost", "Close")]


def test_signals_outside_a_run_are_ignored():
    window = _ready()
    window.engine.finished.emit()
    window.engine.failed.emit(Failure(1, "", ""))
    window.engine.step_progress.emit(GLOWUP_INSTALLING, 0.5)
    assert window.state == G.READY and window.progress() == 0.0


# ── The app is open ────────────────────────────────────────────────────────

def test_update_now_with_the_app_open_asks_first():
    window = _ready(engine=_engine(running=True))
    window.gold.click()
    assert window.state == G.RUNNING
    assert window.texts() == ("MultiTool is still open",
                              "It has to close before its files can be replaced. Your games stay open.")
    assert _labels(window) == [("gold", "Close it for me"), ("ghost", "Cancel")]


def test_close_it_for_me_shows_closing_then_runs():
    window = _ready(engine=_engine(running=True, close_ms=50))
    window.gold.click()
    window.gold.click()
    assert window.gold.text() == "Closing\u2026" and not window.gold.isEnabled()
    QTest.qWait(150)
    assert window.state == G.UNPACK


def test_an_app_that_will_not_close_gets_the_fallback_body():
    logs = []
    window = _ready(engine=_engine(running=True, close_fails=True, close_ms=10), logs=logs)
    window.gold.click()
    window.gold.click()
    QTest.qWait(100)
    assert window.state == G.RUNNING and window.copy_key == "running_stuck"
    # No tray icon in it: 0.8.0-alpha.2, the version most players update
    # from, has none.
    assert window.texts()[1] == "It didn\u2019t close. Quit it yourself and this carries on by itself."
    assert "tray" not in window.texts()[1]
    assert window.gold.isEnabled() and window.gold.text() == "Close it for me"
    # The player quits it by hand: the poll carries on by itself.
    window.engine._running = False
    window._poll_app()
    assert window.state == G.UNPACK


def test_cancel_on_running_goes_back_to_ready():
    window = _ready(engine=_engine(running=True))
    window.gold.click()
    window.ghost.click()
    assert window.state == G.READY


# ── The in-app handoff ─────────────────────────────────────────────────────

def test_handoff_skips_ready_and_waits_for_the_app():
    window = _window(_engine(running=True, previous_version="v0.8.0-alpha.1"), handoff=True)
    assert window.state == G.CLOSING
    assert window.texts() == ("Closing MultiTool\u2026",
                              "It has to close before its files can be replaced. Your games stay open.")
    assert not window.close_button.isEnabled() and _labels(window) == []
    window.engine.step_progress.emit(GLOWUP_CLOSING, 1.0)
    window.engine.step_progress.emit(GLOWUP_UNPACKING, 0.1)
    assert window.state == G.UNPACK


def test_handoff_done_always_opens():
    window = _window(_engine(previous_version="v0.8.0-alpha.1"), handoff=True)
    window.engine.finished.emit()
    assert window.copy_key == "done_open" and window._open_timer.isActive()


def test_handoff_that_ends_without_updating_reopens_the_old_version():
    logs = []
    window = _window(_engine(previous_version="v0.8.0-alpha.1"), handoff=True, logs=logs)
    window.engine.failed.emit(Failure(1, "", "", previous_intact=True))
    window.ghost.click()                                # Details: stays
    assert window.engine.opened == 0
    window.close_button.click()
    assert window.engine.opened == 1
    assert "glowup: no update; reopening alpha.1" in logs


def test_a_plain_close_does_not_open_anything():
    window = _ready()
    window.close_button.click()
    assert window.engine.opened == 0 and not window.isVisible()


# ── Keys and closing ───────────────────────────────────────────────────────

def test_enter_is_the_gold_button_and_escape_the_ghost():
    window = _ready(engine=_engine(running=True))
    QTest.keyClick(window, Qt.Key_Return)
    assert window.state == G.RUNNING
    QTest.keyClick(window, Qt.Key_Escape)
    assert window.state == G.READY


def test_escape_without_a_ghost_closes():
    window = _ready()
    QTest.keyClick(window, Qt.Key_Escape)
    assert not window.isVisible()


def test_every_control_takes_keyboard_focus():
    window = _ready()
    for control in (window.option, window.gold, window.ghost, window.close_button):
        assert control.focusPolicy() & Qt.TabFocus


def test_a_close_during_install_is_refused():
    window = _ready()
    window.gold.click()
    window.engine.step_progress.emit(GLOWUP_INSTALLING, 0.2)
    window.show()
    window.close()
    assert window.isVisible() and window.state == G.INSTALL


def test_a_close_while_unpacking_cancels():
    window = _ready()
    window.gold.click()
    window.show()
    window.close()
    assert window.isVisible() and window.state == G.STOPPING


# ── Paint ──────────────────────────────────────────────────────────────────

def _pixel(image, x, y):
    return image.pixelColor(x, y)


def test_the_fill_line_colours_from_the_feet_up():
    pick = toons.ToonPick("file", "", _png("#ff0000", 256))
    window = _ready(toon=pick)
    window.gold.click()
    window.engine.step_progress.emit(GLOWUP_UNPACKING, 0.5 / G.SPLIT)   # p = 0.5
    image = window.grab_stage()
    dpr = image.devicePixelRatio()
    fig = window.figure(dpr)
    box_x = G.WIDTH - G.FIG
    cx = box_x + G.FIG // 2
    line_y = G.FIG_DROP + fig.fill_y(0.5)
    below = _pixel(image, int(cx * dpr), int((line_y + 40) * dpr))
    above = _pixel(image, int(cx * dpr), int((line_y - 40) * dpr))
    assert below.red() > 200 and below.green() < 60            # the colour
    assert above.red() < 80                                    # the silhouette


def test_the_figure_maps_p_over_the_opaque_rows():
    image = QImage(100, 200, QImage.Format_ARGB32)
    image.fill(Qt.transparent)
    for y in range(50, 150):
        for x in range(40, 60):
            image.setPixelColor(x, y, QColor("#00ff00"))
    fig = G.Figure(image, 1.0)
    scale = G.FIG / 200
    left = (G.FIG - 100 * scale) / 2
    assert left >= 0
    assert fig.fill_y(0.0) == pytest.approx(150 * scale, abs=2)
    assert fig.fill_y(1.0) == pytest.approx(50 * scale, abs=2)


def test_every_state_paints(qapp):
    window = _ready(engine=_engine(running=True))
    for state in (G.READY, G.UNPACK, G.STOPPING, G.INSTALL, G.DONE, G.RUNNING, G.FAIL,
                  G.ABSENT, G.CURRENT, G.NEWER, G.CLOSING):
        window._enter(state)
        assert not window.grab_stage().isNull()


def test_assets_are_present():
    assert G.assets_missing() == []


# ── The toon (glowup_toon.py) ──────────────────────────────────────────────

def _settings(tmp_path, recent):
    (tmp_path / "settings.json").write_text(json.dumps({"recent_toons": recent}),
                                            encoding="utf-8")
    return str(tmp_path)


def _recent(*toons_):
    return {"_v": 2, "accounts": {"a1": {"toons": list(toons_)}}}


def _rec(name, at, game="ttr", dna=DNA):
    rec = {"toon_name": name, "game": game, "dna": dna}
    if at is not None:
        rec["played_at"] = at
    return rec


def test_the_last_toon_is_the_newest_played_at(tmp_path):
    config = _settings(tmp_path, {"_v": 2, "accounts": {
        "a1": {"toons": [_rec("Old", 100), _rec("Never", None)]},
        "a2": {"toons": [_rec("Hector", 300), _rec("Mid", 200)]},
    }})
    toon = toons.last_toon(toons.read_settings(config))
    assert toon.name == "Hector"


@pytest.mark.parametrize("content", [
    "", "{", "[]", '"x"', json.dumps({"recent_toons": []}),
    json.dumps({"recent_toons": {"_v": 1, "accounts": {}}}),
    json.dumps({"recent_toons": {"_v": 2, "accounts": []}}),
    json.dumps({"recent_toons": {"_v": 2, "accounts": {"a": {"toons": "x"}}}}),
    json.dumps({"recent_toons": {"_v": 2, "accounts": {"a": {"toons": [
        {"toon_name": "", "game": "ttr", "played_at": 1},
        {"toon_name": "X", "game": "zz", "played_at": 1}, 7]}}}}),
])
def test_malformed_settings_end_at_the_default(tmp_path, content):
    (tmp_path / "settings.json").write_text(content, encoding="utf-8")
    pick = toons.pick(str(tmp_path), network=False)
    assert pick.source == "default" and pick.reason in (toons.NO_CONFIG, toons.NO_TOON)


def test_a_played_at_that_is_not_a_number_counts_as_none(tmp_path):
    config = _settings(tmp_path, {"_v": 2, "accounts": {"a": {"toons": [
        {"toon_name": "Y", "game": "ttr", "played_at": True},
        {"toon_name": "Z", "game": "ttr", "played_at": "yesterday"}]}}})
    toon, rule = toons.choose(toons.read_settings(config))
    assert (toon.name, rule) == ("Y", toons.PICK_PRIMARY)


def test_no_config_dir(tmp_path):
    assert toons.pick(str(tmp_path / "missing")).stamp == "default:no-config"
    assert toons.pick("").stamp == "default:no-config"


def test_a_cc_toon_shows_the_default(tmp_path):
    config = _settings(tmp_path, _recent(_rec("Clashy", 5, game="cc")))
    assert toons.pick(config, fetch=pytest.fail).stamp == "default:cc-toon pick=played_at"


def test_the_legacy_flat_file_is_used(tmp_path):
    config = _settings(tmp_path, _recent(_rec("Hector", 5)))
    cache = tmp_path / "rendition_cache"
    cache.mkdir()
    (cache / f"{DNA}__waving__512.png").write_bytes(_png())
    pick = toons.pick(config, fetch=pytest.fail)
    assert pick.stamp == "cached pick=played_at" and pick.toon.name == "Hector"


@pytest.mark.parametrize("substitute", ["cake-topper", "crying", "portrait", None])
def test_refused_waving_never_tries_the_flat_file_or_the_network(tmp_path, monkeypatch, substitute):
    from tests._render_fixtures import complete_set
    from utils.toon_render_store import ToonRenderStore
    config = _settings(tmp_path, _recent(_rec("Hector", 5)))
    cache = tmp_path / "rendition_cache"
    store = ToonRenderStore(str(cache))
    complete_set(store, "ttr", "Hector", "74000001", "#ff0000")
    complete_set(store, "ttr", "Hector", DNA, "#00ff00", refused={"waving"})
    if substitute != "cake-topper":
        os.remove(store.path_for("ttr", "Hector", DNA, "cake-topper"))
    if substitute not in ("crying", "cake-topper"):
        os.remove(store.path_for("ttr", "Hector", DNA, "crying"))
    if not substitute:
        for file in Path(store.toon_dir("ttr", "Hector"), DNA).glob("*.png"):
            file.unlink()

    read = toons._read_png
    reads = []

    def record(path):
        reads.append(Path(path))
        return read(path)

    monkeypatch.setattr(toons, "_read_png", record)
    pick = toons.pick(config, fetch=pytest.fail)
    if substitute:
        assert reads == [Path(store.toon_dir("ttr", "Hector"), DNA, substitute + ".png")]
        assert pick.source == "cached" and pick.data == reads[0].read_bytes()
    else:
        assert not reads and pick.source == "default" and not pick.data


@pytest.mark.parametrize("shared", [False, True])
def test_roll_call_follows_the_selected_accounts_latest_outfit(tmp_path, shared):
    from tests._render_fixtures import complete_set
    from utils.toon_render_store import AccountToon, ToonRenderStore

    recent = _recent(_rec("Ace", 10))
    store = ToonRenderStore(str(tmp_path / "rendition_cache"))
    complete_set(store, "ttr", "Ace", "74000001", "#ff0000")
    if shared:
        recent["accounts"]["a2"] = {"toons": [_rec("Ace", 9, dna="74000002")]}
        complete_set(store, "ttr", AccountToon("Ace", "a2"), "74000002", "#0000ff")
    owner = AccountToon("Ace", "a1")
    complete_set(store, "ttr", owner, DNA, "#00ff00")
    config = _settings(tmp_path, recent)
    result = toons.pick(config, fetch=pytest.fail)
    assert result.data == Path(store.path_for("ttr", owner, DNA, "waving")).read_bytes()
    assert result.stamp == "cached pick=played_at"


@pytest.mark.parametrize("case", ["ambiguous", "pending", "refused"])
def test_roll_call_never_guesses_from_the_old_name_folder(tmp_path, case):
    from tests._render_fixtures import complete_set
    from utils.toon_render_store import AccountToon, ToonRenderStore

    recent = _recent(_rec("Ace", 10))
    cache = tmp_path / "rendition_cache"
    store = ToonRenderStore(str(cache))
    complete_set(store, "ttr", "Ace", "74000001", "#ff0000")
    owner = AccountToon("Ace", "a1")
    if case == "ambiguous":
        recent["accounts"]["a2"] = {"toons": [_rec("Ace", 9, dna="74000001")]}
    elif case == "pending":
        store.note_dna("ttr", owner, DNA)
    else:
        complete_set(store, "ttr", owner, DNA, refused={"waving"})
        for image in Path(store.toon_dir("ttr", owner)).rglob("*.png"):
            image.unlink()
        (cache / f"{DNA}__waving__512.png").write_bytes(_png())
    config = _settings(tmp_path, recent)
    before = set(cache.rglob("*"))
    asked = []
    result = toons.pick(config, fetch=lambda dna: (asked.append(dna), (_png(), ""))[1])
    assert set(cache.rglob("*")) == before
    if case == "refused":
        assert result.reason == toons.POSE_UNAVAILABLE and not asked
    else:
        assert result.source == "fetched" and asked == [DNA]


def test_roll_call_reads_the_account_cache_without_qt(tmp_path):
    import subprocess
    import sys
    from tests._render_fixtures import complete_set
    from utils.toon_render_store import AccountToon, ToonRenderStore

    config = _settings(tmp_path, _recent(_rec("Ace", 10)))
    store = ToonRenderStore(str(tmp_path / "rendition_cache"))
    complete_set(store, "ttr", AccountToon("Ace", "a1"), DNA)
    subprocess.run([sys.executable, "-S", "-c", """
import sys
sys.modules['PySide6'] = None
from utils.rollcall import glowup_toon
assert glowup_toon.pick(sys.argv[1], network=False).source == "cached"
""", config], cwd=Path(__file__).resolve().parents[1], check=True)


def test_the_render_store_comes_first(tmp_path, monkeypatch):
    config = _settings(tmp_path, _recent(_rec("Hector", 5)))
    stored = tmp_path / "store.png"
    stored.write_bytes(_png("#00ff00"))

    class Store:
        def __init__(self, root, poses):
            assert root == os.path.join(config, "rendition_cache")
            assert poses.index("cake-topper") < poses.index("crying")

        def has_entry(self, game, name):
            from utils.toon_render_store import AccountToon
            assert (game, name) == ("ttr", AccountToon("Hector", "a1"))
            return False

        def render_options(self, game, name, pose):
            assert (game, name, pose) == ("ttr", "Hector", "waving")
            yield str(stored), "current", pose

    monkeypatch.setattr("utils.toon_render_store.ToonRenderStore", Store)
    pick = toons.pick(config, fetch=pytest.fail)
    assert pick.stamp == "cached pick=played_at" and pick.data == stored.read_bytes()


def test_a_broken_store_falls_back_to_the_flat_file(tmp_path, monkeypatch):
    config = _settings(tmp_path, _recent(_rec("Hector", 5)))

    class Broken:
        def __init__(self, *a, **k):
            raise ValueError("manifest")

    monkeypatch.setattr("utils.toon_render_store.ToonRenderStore", Broken)
    cache = tmp_path / "rendition_cache"
    cache.mkdir()
    (cache / f"{DNA}__waving__512.png").write_bytes(_png())
    assert toons.pick(config, fetch=pytest.fail).stamp == "cached pick=played_at"


def test_a_cached_file_that_is_not_a_png_is_skipped(tmp_path):
    config = _settings(tmp_path, _recent(_rec("Hector", 5)))
    cache = tmp_path / "rendition_cache"
    cache.mkdir()
    (cache / f"{DNA}__waving__512.png").write_bytes(b"<html>nope</html>")
    fetched = []
    pick = toons.pick(config, fetch=lambda dna: (fetched.append(dna), (_png(), ""))[1])
    assert fetched == [DNA] and pick.stamp == "fetched pick=played_at"


def test_a_cached_render_means_no_network_call(tmp_path):
    config = _settings(tmp_path, _recent(_rec("Hector", 5)))
    cache = tmp_path / "rendition_cache"
    cache.mkdir()
    (cache / f"{DNA}__waving__512.png").write_bytes(_png())
    assert toons.pick(config, fetch=pytest.fail).stamp == "cached pick=played_at"


@pytest.mark.parametrize("dna", ["", "zz", "../../etc", "ab" * 200])
def test_bad_dna_never_reaches_a_file_or_the_network(tmp_path, dna):
    config = _settings(tmp_path, _recent(_rec("Hector", 5, dna=dna)))
    assert toons.pick(config, fetch=pytest.fail).stamp == "default:no-dna pick=played_at"


@pytest.mark.parametrize("answer,stamp", [
    ((b"", toons.TIMEOUT), "default:timeout pick=played_at"),
    ((b"", toons.FETCH_FAILED), "default:fetch-failed pick=played_at"),
    ((b"", toons.BAD_IMAGE), "default:bad-image pick=played_at"),
])
def test_fetch_failures_are_named(tmp_path, answer, stamp):
    config = _settings(tmp_path, _recent(_rec("Hector", 5)))
    assert toons.pick(config, fetch=lambda dna: answer).stamp == stamp


# Settings files 0.8.0-alpha.2 wrote itself, through its own settings manager
# and history stores (tests/fixtures/rollcall/make_alpha2_settings.py): no
# record has played_at, so the orders alpha.2 kept choose the toon.

ALPHA2 = json.loads((Path(__file__).parent / "fixtures" / "rollcall" /
                     "alpha2_settings.json").read_text(encoding="utf-8"))


def _alpha2(tmp_path, scenario, drop=()):
    settings = {k: v for k, v in ALPHA2[scenario].items() if k not in drop}
    (tmp_path / "settings.json").write_text(json.dumps(settings), encoding="utf-8")
    return str(tmp_path)


def test_alpha2_settings_carry_no_played_at():
    for scenario, settings in ALPHA2.items():
        if scenario.startswith("_"):
            continue
        for account in settings["recent_toons"]["accounts"].values():
            assert all("played_at" not in rec for rec in account["toons"])


def test_alpha2_last_launched_account_newest_toon(tmp_path):
    # B was launched last and Pickles is its newest toon; A comes first in
    # the history and has a main toon, and neither wins.
    config = _alpha2(tmp_path, "last_launched_ttr")
    fetched = []
    pick = toons.pick(config, fetch=lambda dna: (fetched.append(dna), (_png(), ""))[1])
    assert pick.toon.name == "Pickles" and pick.stamp == "fetched pick=legacy-order"
    assert fetched == [pick.toon.dna]


def test_alpha2_waving_render_on_disk_is_used(tmp_path):
    # alpha.2 caches <dna>__<pose>__512.png; waving is there only if the
    # player opened the toon's poses. Its default pose is the portrait,
    # which the updater does not use.
    config = _alpha2(tmp_path, "last_launched_ttr")
    toon = toons.last_toon(toons.read_settings(config))
    cache = tmp_path / "rendition_cache"
    cache.mkdir()
    (cache / f"{toon.dna}__portrait__512.png").write_bytes(_png("#0000ff"))
    assert toons.cached_render(config, toon) == b""
    (cache / f"{toon.dna}__waving__512.png").write_bytes(_png())
    pick = toons.pick(config, fetch=pytest.fail)
    assert pick.stamp == "cached pick=legacy-order"


def test_alpha2_clash_account_launched_last(tmp_path):
    config = _alpha2(tmp_path, "last_launched_cc")
    pick = toons.pick(config, fetch=pytest.fail)
    assert pick.toon.name == "Clashy" and pick.stamp == "default:cc-toon pick=legacy-order"


def test_alpha2_last_launch_that_saw_no_toon_is_passed_over(tmp_path):
    config = _alpha2(tmp_path, "last_launch_saw_no_toon")
    toon, rule = toons.choose(toons.read_settings(config))
    assert (toon.name, rule) == ("Flossbud", toons.PICK_LEGACY_ORDER)


def test_alpha2_without_launch_order_takes_the_first_accounts_main(tmp_path):
    config = _alpha2(tmp_path, "last_launched_ttr", drop=("recent_launches",))
    toon, rule = toons.choose(toons.read_settings(config))
    assert (toon.name, rule) == ("Flossbud", toons.PICK_PRIMARY)


def test_one_played_at_anywhere_wins_over_the_old_orders(tmp_path):
    settings = json.loads(json.dumps(ALPHA2["last_launched_ttr"]))
    settings["recent_toons"]["accounts"]["acct-C"]["toons"][0]["played_at"] = 1
    (tmp_path / "settings.json").write_text(json.dumps(settings), encoding="utf-8")
    toon, rule = toons.choose(toons.read_settings(str(tmp_path)))
    assert (toon.name, rule) == ("Clashy", toons.PICK_PLAYED_AT)


@pytest.mark.parametrize("launches", ["acct-B", [7, None], [], {"acct-B": 1}])
def test_a_malformed_launch_order_falls_to_the_main_toon(tmp_path, launches):
    settings = dict(ALPHA2["last_launched_ttr"], recent_launches=launches)
    (tmp_path / "settings.json").write_text(json.dumps(settings), encoding="utf-8")
    toon, rule = toons.choose(toons.read_settings(str(tmp_path)))
    assert (toon.name, rule) == ("Flossbud", toons.PICK_PRIMARY)


def test_the_window_waits_for_the_fetch_and_stamps_the_rule(qapp, tmp_path):
    # The check stays up while the render is fetched (alpha.2 players
    # rarely have it cached), and the fetched toon is the one shown.
    logs = []
    window = G.GlowupWindow(_engine(), toon=None, log=logs.append)
    _OPEN.append(window)
    window._loader.start = lambda config_dir: None
    window.start()
    window._on_check_min()
    assert window.state == G.CHECK and window.figure(1.0) is None
    config = _alpha2(tmp_path, "last_launched_ttr")
    window._on_toon(toons.pick(config, fetch=lambda dna: (_png(), "")))
    assert window.state == G.READY and window.pick.stamp == "fetched pick=legacy-order"
    assert logs[-1].endswith("toon=fetched pick=legacy-order")
    window._on_toon_wait_over()                       # the timer, later: no swap
    assert window.pick.stamp == "fetched pick=legacy-order"


def test_a_fetch_later_than_the_wait_is_not_swapped_in(qapp, tmp_path):
    window = G.GlowupWindow(_engine(), toon=None, log=lambda m: None)
    _OPEN.append(window)
    window._loader.start = lambda config_dir: None
    window.start()
    window._on_check_min()
    window._on_toon_wait_over()
    assert window.state == G.READY and window.pick.stamp == "default:timeout"
    config = _alpha2(tmp_path, "last_launched_ttr")
    window._on_toon(toons.pick(config, fetch=lambda dna: (_png(), "")))
    assert window.pick.stamp == "default:timeout"


def test_the_pick_never_writes(tmp_path):
    config = _settings(tmp_path, _recent(_rec("Hector", 5)))
    before = sorted(p.name for p in tmp_path.rglob("*"))
    toons.pick(config, fetch=lambda dna: (_png(), ""))
    assert sorted(p.name for p in tmp_path.rglob("*")) == before


def test_fetch_render_reads_through_the_opener():
    seen = {}

    class Response:
        def __init__(self, data):
            self.data = data

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self, n):
            return self.data[:n]

    def opener(request, timeout):
        seen["url"], seen["timeout"] = request.full_url, timeout
        seen["agent"] = request.get_header("User-agent")
        return Response(_png())

    data, reason = toons.fetch_render("abcd" * 4, opener=opener)
    assert data and reason == ""
    assert seen == {"url": f"https://rendition.toontownrewritten.com/render/{'abcd' * 4}"
                           "/waving/512x512.png", "timeout": 2.0,
                    "agent": "ToonTownMultiTool-Updater"}
    assert toons.fetch_render("abcd" * 4, opener=lambda r, timeout: Response(b"x"))[1] == \
        toons.BAD_IMAGE

    def slow(request, timeout):
        raise TimeoutError()

    assert toons.fetch_render("abcd" * 4, opener=slow) == (b"", toons.TIMEOUT)


def test_a_bad_image_from_the_pick_falls_back_in_the_window():
    logs = []
    window = _window(toon=toons.ToonPick("fetched", "", b"\x89PNG\r\n\x1a\nbroken"), logs=logs)
    assert window.pick.stamp == "default:bad-image"
    assert logs[0].endswith("toon=default:bad-image")
    assert window.figure(1.0) is not None


# ── Which window takes a run (app.py) ──────────────────────────────────────

@pytest.mark.parametrize("mode,installed,expected", [
    ("glowup", None, ("glowup", False)),
    ("glowup", OLD, ("glowup", False)),
    ("update", OLD, ("glowup", True)),
    ("install", OLD, ("glowup", False)),
    ("install", None, ("install", False)),
    ("install", Installed("v0.8.0-alpha.2", 412, "", False), ("install", False)),
    ("install", Installed("v0.8.1", 460, "", False), ("install", False)),
    ("uninstall", OLD, ("uninstall", False)),
])
def test_updates_go_to_the_updater_window(mode, installed, expected):
    from utils.rollcall import app as rollcall_app
    assert rollcall_app.window_for(mode, _engine(installed=installed)) == expected


def test_the_switch_puts_updates_back(monkeypatch):
    from utils.rollcall import app as rollcall_app
    monkeypatch.setattr(rollcall_app, "GLOWUP_FOR_UPDATES", False)
    assert rollcall_app.window_for("update", _engine()) == ("update", False)
    assert rollcall_app.window_for("install", _engine()) == ("install", False)
    assert rollcall_app.window_for("glowup", _engine()) == ("glowup", False)


def test_the_handoff_runs_even_on_the_same_build():
    """The app found this update and waits to be told to quit: no "already
    on" stop."""
    same = Installed("v0.8.0-alpha.2", 412, "C:\\x", False)
    window = _window(_engine(installed=same, previous_version="v0.8.0-alpha.2"), handoff=True)
    assert window.state == G.UNPACK


def test_unattended_done_waits_for_the_app_to_open(qapp):
    from utils.rollcall import app as rollcall_app
    window = _ready()
    driver = rollcall_app.AutoDriver(qapp, window, "glowup", False)
    exits = []
    driver._QTimer = type("T", (), {"singleShot": staticmethod(
        lambda ms, fn: exits.append(ms))})
    window.gold.click()
    window.engine.finished.emit()
    assert driver.exit_code == rollcall_app.EXIT_OK
    assert exits[-1] > G.DONE_OPEN_MS
