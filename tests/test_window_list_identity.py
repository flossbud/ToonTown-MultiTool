"""A window's process is part of its identity in the window list (case N, F1).

X11 hands a freed id out again. A new game's window that got a closed game's
id between two window scans (every 2 s) was taken for the old toon: its
seat, its place in launch order, its arrange entry (on Xvfb 14 reuses within
2 s of the close in one run, 349 ms the fastest). Now an id whose process
changed is reported gone, then added: the list is sent once without it, then
with it, last in launch order. A process that cannot be read changes
nothing: the id alone decides, as before.

Run: TTMT_NO_VENV_REEXEC=1 pytest tests/test_window_list_identity.py -v
"""
from __future__ import annotations

import types

from services import window_manager as wm_mod
from services.window_manager import WindowManager


def _detecting(monkeypatch, found, geoms, owners):
    """A WindowManager whose scan sees ``found`` at ``geoms``, each window
    owned by ``owners[wid]`` (None: cannot be read). All three can change."""
    from utils.game_registry import GameRegistry
    from utils import x11_discovery
    monkeypatch.setattr(wm_mod.sys, "platform", "linux", raising=False)
    monkeypatch.setattr(x11_discovery, "find_game_windows",
                        lambda: [(w, "ttr") for w in found])
    monkeypatch.setattr(wm_mod, "_geometry_backend",
                        lambda: types.SimpleNamespace(get_window_geometry=geoms.get))
    monkeypatch.setattr(GameRegistry.instance(), "classify_window_for_filtering",
                        lambda wid: ("ttr", True))
    monkeypatch.setattr(GameRegistry, "pid_for_window", staticmethod(owners.get))
    wm = WindowManager()
    wm._detection_enabled = True
    sent = []
    wm.window_ids_updated.connect(lambda ids: sent.append(list(ids)))
    return wm, sent


GEOMS = {"10": (0, 0, 100, 100), "20": (200, 0, 100, 100), "30": (0, 200, 100, 100)}


def test_an_id_a_new_process_took_is_gone_then_added_last(monkeypatch):
    found, owners = ["10", "20", "30"], {"10": 101, "20": 201, "30": 301}
    wm, sent = _detecting(monkeypatch, found, dict(GEOMS), owners)
    wm.set_launch_order(True)
    wm.assign_windows()
    assert wm.ttr_window_ids == ["10", "20", "30"]
    sent.clear()
    owners["10"] = 999                      # the game in 10 closed, a new one has its id
    wm.assign_windows()
    assert sent == [["20", "30"], ["20", "30", "10"]]
    assert wm.ttr_window_ids == ["20", "30", "10"]


def test_in_cell_order_it_is_gone_then_added_in_its_cell(monkeypatch):
    found, owners = ["10", "20"], {"10": 101, "20": 201}
    wm, sent = _detecting(monkeypatch, found, dict(GEOMS), owners)
    wm.assign_windows()
    sent.clear()
    owners["10"] = 999
    wm.assign_windows()
    assert sent == [["20"], ["10", "20"]]


def test_the_same_process_changes_nothing(monkeypatch):
    found, owners = ["10", "20"], {"10": 101, "20": 201}
    wm, sent = _detecting(monkeypatch, found, dict(GEOMS), owners)
    wm.assign_windows()
    sent.clear()
    wm.assign_windows()
    assert sent == []


def test_a_process_that_cannot_be_read_changes_nothing(monkeypatch):
    """XRes missing, a window going away, a sandbox: the id decides alone."""
    found, owners = ["10", "20"], {"10": 101, "20": 201}
    wm, sent = _detecting(monkeypatch, found, dict(GEOMS), owners)
    wm.assign_windows()
    sent.clear()
    owners["10"] = None
    wm.assign_windows()
    assert sent == []
    owners["10"] = 101                      # read again: the same process
    wm.assign_windows()
    assert sent == []


def test_a_window_first_read_without_a_process_is_judged_once_it_has_one(monkeypatch):
    found, owners = ["10"], {"10": None}
    wm, sent = _detecting(monkeypatch, found, dict(GEOMS), owners)
    wm.assign_windows()
    owners["10"] = 101                      # first reading: recorded, nothing reported
    wm.assign_windows()
    sent.clear()
    owners["10"] = 999
    wm.assign_windows()
    assert sent == [[], ["10"]]


def test_a_closed_window_s_process_is_forgotten(monkeypatch):
    """Closed and listed again (a slow reuse, after a scan without it): it is
    new anyway; the old process is not kept to compare with."""
    found, owners = ["10", "20"], {"10": 101, "20": 201}
    wm, sent = _detecting(monkeypatch, found, dict(GEOMS), owners)
    wm.assign_windows()
    found.remove("10")
    wm.assign_windows()
    assert "10" not in wm._window_owners
    found.insert(0, "10")
    owners["10"] = 999
    sent.clear()
    wm.assign_windows()
    assert sent == [["10", "20"]]           # added once, no "gone" first


def test_its_game_is_read_again(monkeypatch):
    found, owners = ["10", "20"], {"10": 101, "20": 201}
    wm, sent = _detecting(monkeypatch, found, dict(GEOMS), owners)
    wm.assign_windows()
    games = []
    wm.window_ids_updated.connect(lambda ids: games.append(dict(wm.window_games)))
    owners["10"] = 999
    wm.assign_windows()
    assert "10" not in games[0]             # while gone, no game for it
    assert wm.window_games == {"10": "ttr", "20": "ttr"}
