"""A window the player moved out of the layout by hand stays out of it
across a restart (T4, Q-R4): the arranger's floating set is written as
window id + owning process when it changes and at quit, and a start that
lists the same window of the same process keeps it floating from the first
pass. Arrange now takes it back."""
from __future__ import annotations

import json
import os
import time

import pytest
from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication

from utils.arrange import controller as C
from utils.arrange import hand_record
from utils.arrange.controller import ArrangeCore

from tests.test_arrange_controller import (WIDE, Clock, FakeWM, Settings, at_plan,  # noqa: F401
                                           plan_for, run)

START = (300, 300, 900, 600)         # where the player left window 1


@pytest.fixture
def rig():
    clock = Clock()
    wm = FakeWM([WIDE])
    lines: list[str] = []
    told: list[list] = []
    core = ArrangeCore(wm, clock=clock, sleep=clock.sleep, log=lines.append,
                       on_floating=told.append)
    return core, wm, clock, lines, told


# ── the core ──────────────────────────────────────────────────────────────

def test_a_window_kept_floating_at_the_start_is_not_moved_the_others_tile_around_it(rig):
    core, wm, clock, lines, told = rig
    wm.add("1", START)
    wm.add("2")
    wm.add("3")
    core.set_windows(["1", "2", "3"], keep_floating=["1"])
    core.set_enabled(True)
    run(core, clock, 3)
    assert wm.rects["1"] == START and all(w != "1" for w, _r in wm.placed)
    assert at_plan(wm, ["2", "3"])
    assert core.wins["1"].floating
    assert ("[Arrange] toon 1 (0x1) was moved by hand before the restart: left where it is"
            " until Arrange now") in lines
    assert told == [["1"]]


def test_arrange_now_takes_it_back(rig):
    core, wm, clock, lines, told = rig
    wm.add("1", START)
    wm.add("2")
    core.set_windows(["1", "2"], keep_floating=["1"])
    core.set_enabled(True)
    run(core, clock, 3)
    core.arrange_now()
    run(core, clock, 3)
    assert not core.wins["1"].floating and at_plan(wm, ["1", "2"])
    assert told == [["1"], []]


def test_only_a_new_window_comes_in_floating(rig):
    core, wm, clock, lines, told = rig
    wm.add("1")
    core.set_windows(["1"])
    core.set_enabled(True)
    run(core, clock, 3)
    core.set_windows(["1"], keep_floating=["1"])
    assert not core.wins["1"].floating and told == []


def test_the_floating_set_is_told_each_time_it_changes_and_only_then(rig):
    core, wm, clock, lines, told = rig
    for w in ("1", "2"):
        wm.add(w)
    core.set_windows(["1", "2"])
    core.set_enabled(True)
    run(core, clock, C.GRACE_S + 1)
    assert told == []
    wm.rects["1"] = START                       # moved by hand
    run(core, clock, 2)
    assert told == [["1"]]
    run(core, clock, 5)
    assert told == [["1"]]                      # nothing changed since
    core.set_windows(["2"])                     # the floating window closed
    assert told == [["1"], []]
    run(core, clock, C.GRACE_S + 1)             # 2 is re-tiled and settles
    wm.rects["2"] = START
    run(core, clock, 2)
    core.set_enabled(False)                     # off forgets it
    assert told == [["1"], [], ["2"], []]


def test_a_failing_listener_is_said_and_changes_nothing(rig):
    core, wm, clock, lines, _told = rig

    def boom(_wids):
        raise OSError("disk")

    core._on_floating = boom
    wm.add("1", START)
    core.set_windows(["1"], keep_floating=["1"])
    assert core.wins["1"].floating
    assert any(l.startswith("[Arrange] the hand-moved record was not updated: OSError")
               for l in lines)


# ── the record file ───────────────────────────────────────────────────────

def test_the_record_is_app_state_beside_the_toon_session_never_settings(monkeypatch, tmp_path):
    import utils.build_flavor as bf
    monkeypatch.setattr(bf, "config_dir", lambda: str(tmp_path))
    assert hand_record.default_path() == os.path.join(str(tmp_path), "arrange_state.json")


def test_the_record_round_trips_and_ignores_what_it_cannot_use(tmp_path, capsys):
    path = str(tmp_path / "arrange_state.json")
    assert hand_record.load(path) == []
    assert hand_record.save(path, [("0x1400007", 4242), ("77", 5)])
    assert hand_record.load(path) == [("0x1400007", 4242), ("77", 5)]
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"version": 1, "floating": [{"window": "1", "process": 3},
                                              {"window": "2"}, {"window": "3", "process": "x"},
                                              {"window": "", "process": 9},
                                              {"window": "4", "process": 0}, "junk",
                                              {"window": "1", "process": 3}]}, f)
    assert hand_record.load(path) == [("1", 3)]
    with open(path, "w", encoding="utf-8") as f:
        f.write("{not json")
    assert hand_record.load(path) == []
    assert "the hand-moved record could not be read" in capsys.readouterr().out


# ── the Qt side: a restart ────────────────────────────────────────────────

class WM(QObject):
    window_ids_updated = Signal(list)

    def __init__(self, wids, owners):
        super().__init__()
        self.wids = list(wids)
        self.owners = dict(owners)

    def get_window_ids(self):
        return list(self.wids)

    def set_launch_order(self, _on):
        pass

    def owner_of(self, wid):
        return self.owners.get(wid)


def wait(cond, timeout=6.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end and not cond():
        QApplication.processEvents()
        time.sleep(0.02)
    return cond()


def _arranger(tmp_path, record, owners, wids=("1", "2")):
    path = str(tmp_path / "arrange_state.json")
    if record is not None:
        hand_record.save(path, record)
    fake = FakeWM([WIDE])
    fake.add("1", START)
    fake.add("2")
    lines: list[str] = []
    wm = WM(wids, owners)
    arr = C.WindowArranger(fake, Settings(), wm, log=lines.append, record_path=path)
    return arr, fake, wm, lines, path


def test_a_restart_keeps_the_same_window_of_the_same_process_out_of_the_layout(qapp, tmp_path):
    arr, fake, wm, lines, path = _arranger(tmp_path, [("1", 111)], {"1": 111, "2": 222})
    arr.start()
    try:
        assert wait(lambda: fake.rects["2"] == plan_for(["2"])["2"].rect)
        time.sleep(0.4)
        assert fake.rects["1"] == START and all(w != "1" for w, _r in fake.placed)
        assert arr.core().wins["1"].floating
        assert "[Arrange] hand-moved record: 1 window(s) from the last run" in lines
        assert hand_record.load(path) == [("1", 111)]
        arr.arrange_now()
        assert wait(lambda: at_plan(fake, ["1", "2"]))
        assert wait(lambda: hand_record.load(path) == [])
    finally:
        arr.shutdown()


@pytest.mark.parametrize("owner, why", [(999, "another process has it now"),
                                        (None, "its process cannot be read")])
def test_an_id_that_is_not_the_same_process_is_forgotten_and_arranged(qapp, tmp_path, owner, why):
    owners = {"2": 222}
    if owner is not None:
        owners["1"] = owner
    arr, fake, wm, lines, path = _arranger(tmp_path, [("1", 111)], owners)
    arr.start()
    try:
        assert wait(lambda: at_plan(fake, ["1", "2"]))
        assert not arr.core().wins["1"].floating
        assert (f"[Arrange] window 1 was moved by hand in the last run, but {why}: forgotten"
                in lines)
    finally:
        arr.shutdown()
    assert hand_record.load(path) == []


def test_a_window_that_never_comes_back_is_forgotten(qapp, tmp_path):
    arr, fake, wm, lines, path = _arranger(tmp_path, [("9", 999)], {"1": 111, "2": 222},
                                           wids=["1", "2"])
    arr.start()
    try:
        assert wait(lambda: at_plan(fake, ["1", "2"]))
        with arr._record_lock:
            arr._record_until = time.monotonic() - 1
        wm.window_ids_updated.emit(["1", "2"])
        assert wait(lambda: "[Arrange] 1 hand-moved window(s) of the last run never came back:"
                            " forgotten" in lines)
    finally:
        arr.shutdown()
    assert hand_record.load(path) == []


def test_with_arrange_off_the_record_is_forgotten(qapp, tmp_path):
    arr, fake, wm, lines, path = _arranger(tmp_path, [("1", 111)], {"1": 111, "2": 222})
    arr._settings.values[C.sk.ARRANGE_WINDOWS] = False
    arr.start()
    try:
        assert wait(lambda: "[Arrange] off (switch)" in lines)
        assert ("[Arrange] off: the 1 hand-moved window(s) of the last run are forgotten"
                in lines)
        assert not any("before the restart" in l for l in lines)
        assert fake.placed == []
    finally:
        arr.shutdown()
    assert hand_record.load(path) == []


def test_one_still_expected_survives_a_quick_quit(qapp, tmp_path):
    """A quit before a recorded window was listed keeps its entry."""
    arr, fake, wm, lines, path = _arranger(tmp_path, [("9", 999)], {"1": 111, "2": 222})
    arr.start()
    arr.shutdown()
    assert hand_record.load(path) == [("9", 999)]


def test_a_hand_move_is_written_at_once_and_at_quit(qapp, tmp_path):
    arr, fake, wm, lines, path = _arranger(tmp_path, None, {"1": 111, "2": 222})
    arr.start()
    try:
        assert wait(lambda: at_plan(fake, ["1", "2"]))
        time.sleep(C.GRACE_S + 0.2)
        fake.rects["1"] = START                 # the player's hand
        assert wait(lambda: hand_record.load(path) == [("1", 111)], timeout=8)
    finally:
        os.remove(path)
        arr.shutdown()
    assert hand_record.load(path) == [("1", 111)]


def test_the_window_list_names_the_owner_it_read(qapp):
    from services.window_manager import WindowManager
    wm = WindowManager()
    wm._window_owners = {"0x1400007": 4242}
    assert wm.owner_of("0x1400007") == 4242 and wm.owner_of("0x9") is None


# ── homes: a window dragged to another screen (ruled 2026-12-13) ─────────

from tests.test_arrange_controller import SIDE  # noqa: E402
from utils.arrange import layout  # noqa: E402

ON_B = (3000, 200, 1000, 700)


def test_homes_round_trip_beside_the_floating_list(tmp_path):
    path = str(tmp_path / "arrange_state.json")
    assert hand_record.save(path, [("1", 111)], [("2", 222, "B")])
    assert hand_record.load_all(path) == ([("1", 111)], [("2", 222, "B")])
    assert hand_record.load(path) == [("1", 111)]      # what a version-1 reader takes
    with open(path, encoding="utf-8") as f:
        assert json.load(f)["version"] == 2
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"version": 2, "floating": [{"window": "1", "process": 111}],
                   "homes": [{"window": "1", "process": 111, "screen": "B"},   # floating
                             {"window": "2", "process": 222},                  # no screen
                             {"window": "3", "process": 333, "screen": ""},
                             {"window": "4", "process": 444, "screen": "B"},
                             {"window": "4", "process": 444, "screen": "C"}]}, f)
    assert hand_record.load_all(path) == ([("1", 111)], [("4", 444, "B")])


def test_a_version_1_record_has_no_homes(tmp_path):
    path = str(tmp_path / "arrange_state.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"version": 1, "floating": [{"window": "1", "process": 3}]}, f)
    assert hand_record.load_all(path) == ([("1", 3)], [])


@pytest.fixture
def two_screens():
    clock = Clock()
    wm = FakeWM([WIDE, SIDE])
    lines: list[str] = []
    homes: list[dict] = []
    core = ArrangeCore(wm, clock=clock, sleep=clock.sleep, log=lines.append,
                       on_homes=homes.append)
    return core, wm, clock, lines, homes


def test_a_window_kept_on_its_screen_at_the_start_joins_that_screen_s_layout(two_screens):
    core, wm, clock, lines, homes = two_screens
    for w in "123":
        wm.add(w)
    core.set_windows(["1", "2", "3"], keep_homes={"2": "B"})
    core.set_enabled(True)
    run(core, clock, 3)
    plan = layout.arrange([layout.Window("1"), layout.Window("2", "B"), layout.Window("3")],
                          [WIDE, SIDE])
    assert all(wm.rects[w] == plan[w].rect for w in "123")
    assert wm.rects["2"] == SIDE.area
    assert ("[Arrange] toon 2 (0x2) was moved by hand to B before the restart: it joins that"
            " screen's layout") in lines
    assert homes == [{"2": "B"}]


def test_a_home_whose_screen_is_gone_at_the_start_joins_the_main_screen(rig):
    core, wm, clock, lines, _told = rig                  # one screen: A
    for w in "12":
        wm.add(w)
    core.set_enabled(True)
    core.set_windows(["1", "2"], keep_homes={"2": "B"})
    run(core, clock, 3)
    assert core.wins["2"].home is None and at_plan(wm, ["1", "2"])
    assert ("[Arrange] toon 2 (0x2) was moved by hand to B before the restart, and that"
            " screen is gone: it joins the main screen's layout") in lines


def test_a_home_whose_screen_is_found_gone_later_is_said(rig):
    """The screens not read yet when the windows come: the first read drops
    the home, in one line."""
    core, wm, clock, lines, _told = rig
    for w in "12":
        wm.add(w)
    core.set_windows(["1", "2"], keep_homes={"2": "B"})
    assert core.wins["2"].home == "B"                    # no screens read yet
    core.set_enabled(True)
    run(core, clock, 3)
    assert core.wins["2"].home is None and at_plan(wm, ["1", "2"])
    assert "[Arrange] toon 2 (0x2)'s screen B is gone: it joins the main screen's layout" \
        in lines


def test_a_drag_to_another_screen_is_told_and_arrange_now_keeps_it(two_screens):
    core, wm, clock, lines, homes = two_screens
    for w in "12":
        wm.add(w)
    core.set_windows(["1", "2"])
    core.set_enabled(True)
    run(core, clock, C.GRACE_S + 1)
    wm.rects["2"] = ON_B
    run(core, clock, 2 * C.TICK_S + 0.01)
    assert homes[-1] == {"2": "B"}
    core.set_enabled(False)                              # off forgets homes
    assert homes[-1] == {}


def test_a_restart_puts_a_homed_window_back_on_its_screen(qapp, tmp_path):
    path = str(tmp_path / "arrange_state.json")
    hand_record.save(path, [], [("2", 222, "B")])
    fake = FakeWM([WIDE, SIDE])
    fake.add("1")
    fake.add("2")
    lines: list[str] = []
    wm = WM(["1", "2"], {"1": 111, "2": 222})
    arr = C.WindowArranger(fake, Settings(), wm, log=lines.append, record_path=path)
    arr.start()
    try:
        assert wait(lambda: fake.rects["2"] == SIDE.area)
        assert "[Arrange] hand-moved record: 0 window(s) from the last run, 1 on a screen of" \
               " their own" in lines
        assert arr.core().wins["2"].home == "B"
        assert wait(lambda: hand_record.load_all(path) == ([], [("2", 222, "B")]))
    finally:
        arr.shutdown()
    assert hand_record.load_all(path) == ([], [("2", 222, "B")])


def test_a_homed_window_of_another_process_is_forgotten(qapp, tmp_path):
    path = str(tmp_path / "arrange_state.json")
    hand_record.save(path, [], [("2", 222, "B")])
    fake = FakeWM([WIDE, SIDE])
    fake.add("1")
    fake.add("2")
    lines: list[str] = []
    wm = WM(["1", "2"], {"1": 111, "2": 999})
    arr = C.WindowArranger(fake, Settings(), wm, log=lines.append, record_path=path)
    arr.start()
    try:
        assert wait(lambda: at_plan(fake, ["1", "2"], screens=(WIDE, SIDE)))
        assert arr.core().wins["2"].home is None
        assert ("[Arrange] window 2 was moved by hand in the last run, but another process"
                " has it now: forgotten") in lines
    finally:
        arr.shutdown()
    assert hand_record.load_all(path) == ([], [])
