"""The update window updates the install the running app runs from (U11).

It used to take whichever install record the registry listed first, and a
per-user record (HKCU, which any program of the player can write) won over
the all-users one: a planted record chose the folder Setup was given and
the one the app was reopened from. Now the window reads the running app's
program file from its pid (the app is still waiting for the window) and
takes the record that names that folder, the all-users one first. When no
record names it, nothing is started and the app is told there is no
window, so it stays open.
"""
from __future__ import annotations

from dataclasses import replace

from utils.rollcall import engine_inno as E
from utils.rollcall import protocol as P

from tests.test_rollcall_engine_inno import FakeMachine, RECORD, last, make, tick  # noqa: F401

PROGRAM_FILES = "C:\\Program Files\\ToonTown MultiTool"
ALL_USERS = replace(RECORD, directory=PROGRAM_FILES, all_users=True,
                    uninstaller=PROGRAM_FILES + "\\unins000.exe")
PLANTED = replace(RECORD, directory="C:\\Users\\P\\Planted", all_users=False,
                  uninstaller="C:\\Users\\P\\Planted\\unins000.exe")


def _update(make, tmp_path, records, image):
    """The update window, with the registry listing ``records`` and the app
    (pid 4242) running ``image`` ("" = cannot be read)."""
    ready = tmp_path / "ready.txt"
    machine = FakeMachine(tmp_path)
    machine.records = records
    machine.image = image
    engine, machine, events = make(mode="update", machine=machine, ready_file=str(ready),
                                   app_pid=4242, from_version="v0.8.0-alpha.1")
    return engine, machine, events, ready


def _run(engine, machine, qapp):
    engine.update()
    tick(engine, qapp)
    return machine.started[-1] if machine.started else None


# ── choosing the record ───────────────────────────────────────────────────

def test_the_all_users_record_that_names_the_folder_wins():
    assert E.record_for_folder([PLANTED, ALL_USERS], PROGRAM_FILES) is ALL_USERS
    same = replace(PLANTED, directory=PROGRAM_FILES)
    assert E.record_for_folder([same, ALL_USERS], PROGRAM_FILES) is ALL_USERS


def test_a_per_user_record_is_taken_only_for_its_own_folder():
    assert E.record_for_folder([RECORD, ALL_USERS], RECORD.directory) is RECORD
    assert E.record_for_folder([PLANTED, ALL_USERS], "C:\\Elsewhere") is None
    assert E.record_for_folder([PLANTED], "") is None


def test_the_folder_is_compared_as_windows_compares_it():
    assert E.record_for_folder([ALL_USERS], "c:\\program files\\toontown multitool\\") \
        is ALL_USERS
    assert E.record_for_folder([ALL_USERS], "C:/Program Files/ToonTown MultiTool") is ALL_USERS
    assert not E.same_folder("", "")


def test_the_window_reads_the_running_app_from_its_pid(make, qapp, tmp_path):
    class Machine(FakeMachine):
        asked = []

        def image_of(self, pid):
            Machine.asked.append(pid)
            return PROGRAM_FILES + "\\ToonTownMultiTool.exe"

    machine = Machine(tmp_path)
    machine.records = [PLANTED, ALL_USERS]
    engine, _, _ = make(mode="update", machine=machine, app_pid=4242,
                        ready_file=str(tmp_path / "r.txt"))
    assert Machine.asked == [4242]
    assert engine._install_record(refresh=True) is ALL_USERS


# ── the update run ────────────────────────────────────────────────────────

def test_a_planted_per_user_record_does_not_choose_the_folder(make, qapp, tmp_path):
    """read_install's order (per-user first) would have given PLANTED."""
    engine, machine, events, ready = _update(
        make, tmp_path, [PLANTED, ALL_USERS], PROGRAM_FILES + "\\ToonTownMultiTool.exe")
    setup = _run(engine, machine, qapp)
    assert "/ALLUSERS" in setup.args and setup.arg("/DIR=") == PROGRAM_FILES
    assert P.read_ready(str(ready)) == P.READY_UP


def test_an_app_running_from_its_per_user_install_updates_that_one(make, qapp, tmp_path):
    engine, machine, events, ready = _update(
        make, tmp_path, [RECORD, ALL_USERS], RECORD.directory + "\\ToonTownMultiTool.exe")
    setup = _run(engine, machine, qapp)
    assert "/CURRENTUSER" in setup.args and setup.arg("/DIR=") == RECORD.directory


def _refused(engine, machine, events, ready, qapp):
    engine.update()
    tick(engine, qapp, 2)
    assert machine.started == []
    assert P.read_ready(str(ready)) == P.READY_NO_WINDOW       # the app stays
    failure = last(events, "failed")[1]
    assert failure.headline == "The update didn\u2019t start."
    assert failure.body == "Couldn't find where MultiTool is installed, so nothing was changed."
    assert failure.previous_intact


def test_no_record_names_the_running_folder_nothing_starts(make, qapp, tmp_path):
    engine, machine, events, ready = _update(
        make, tmp_path, [PLANTED, ALL_USERS], "C:\\Elsewhere\\ToonTownMultiTool.exe")
    _refused(engine, machine, events, ready, qapp)


def test_a_running_folder_that_cannot_be_read_starts_nothing(make, qapp, tmp_path):
    engine, machine, events, ready = _update(make, tmp_path, [PLANTED, ALL_USERS], "")
    _refused(engine, machine, events, ready, qapp)


def test_a_record_gone_while_the_app_closed_starts_nothing(make, qapp, tmp_path):
    engine, machine, events, ready = _update(
        make, tmp_path, [ALL_USERS], PROGRAM_FILES + "\\ToonTownMultiTool.exe")
    machine.alive = {4242}
    engine.update()
    tick(engine, qapp)
    machine.records = []
    machine.alive.clear()
    tick(engine, qapp, 2)
    assert machine.started == []
    assert last(events, "failed")[1].body == (
        "Couldn't find where MultiTool is installed, so nothing was changed.")
