"""A window's process is part of its identity in the window list (case N, F1).

X11 hands a freed id out again. A new game's window that got a closed game's
id between two window scans (every 2 s) was taken for the old toon: its
seat, its place in launch order, its arrange entry (on Xvfb 14 reuses within
2 s of the close in one run, 349 ms the fastest). Now an id whose process
changed is reported gone, then added: the list is sent once without it, then
with it, last in launch order. A process that cannot be read changes
nothing: the id alone decides, as before.

The owner is read from one source per platform (GameRegistry.owner_for_window;
XRes only on X11). pid_for_window falls back to the window's _NET_WM_PID when
XRes gives nothing, and for a game in a sandbox that is another number for the
same window: one failed XRes read then looked like a new process, and the
toon lost its seat in the middle of play.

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
    monkeypatch.setattr(GameRegistry, "owner_for_window", staticmethod(owners.get))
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


def _detecting_by_readers(monkeypatch, found, xres, netwm):
    """As _detecting, with the platform readers themselves: XRes answers
    from the iterator ``xres`` (one value per read), and the window's
    _NET_WM_PID (a sandbox's namespace PID) answers ``netwm``."""
    from utils.game_registry import GameRegistry
    from utils import x11_discovery
    monkeypatch.setattr(wm_mod.sys, "platform", "linux", raising=False)
    monkeypatch.setattr(x11_discovery, "find_game_windows",
                        lambda: [(w, "ttr") for w in found])
    monkeypatch.setattr(wm_mod, "_geometry_backend",
                        lambda: types.SimpleNamespace(get_window_geometry=GEOMS.get))
    monkeypatch.setattr(GameRegistry.instance(), "classify_window_for_filtering",
                        lambda wid: ("ttr", True))
    monkeypatch.setattr(GameRegistry, "_get_host_pid_for_window_xres",
                        staticmethod(lambda wid: next(xres[wid])))
    monkeypatch.setattr(x11_discovery, "get_window_pid", lambda wid: netwm)
    wm = WindowManager()
    wm._detection_enabled = True
    sent = []
    wm.window_ids_updated.connect(lambda ids: sent.append(list(ids)))
    return wm, sent


def test_an_xres_read_that_fails_once_replaces_nothing(monkeypatch):
    """XRes answers the game, then nothing (an X error, a busy server), then
    the game again; the window's _NET_WM_PID is the sandbox's number. The
    toon keeps its place: nothing is reported gone or added."""
    found = ["10", "20"]
    xres = {"10": iter([101, None, 101]), "20": iter([201, 201, 201])}
    wm, sent = _detecting_by_readers(monkeypatch, found, xres, netwm=2)
    wm.set_launch_order(True)
    wm.assign_windows()
    assert wm.ttr_window_ids == ["10", "20"]
    sent.clear()
    wm.assign_windows()
    wm.assign_windows()
    assert sent == []
    assert wm.ttr_window_ids == ["10", "20"]
    assert wm._window_owners == {"10": 101, "20": 201}


def test_a_new_process_is_still_seen_through_xres(monkeypatch):
    found = ["10", "20"]
    xres = {"10": iter([101, 999]), "20": iter([201, 201])}
    wm, sent = _detecting_by_readers(monkeypatch, found, xres, netwm=2)
    wm.set_launch_order(True)
    wm.assign_windows()
    sent.clear()
    wm.assign_windows()
    assert sent == [["20"], ["20", "10"]]


def test_on_x11_the_owner_is_xres_only(monkeypatch):
    """Where the fallback would answer another number, the owner is None."""
    from utils.game_registry import GameRegistry
    from utils import x11_discovery
    monkeypatch.setattr(wm_mod.sys, "platform", "linux", raising=False)
    monkeypatch.setattr(x11_discovery, "get_window_pid", lambda wid: 2)
    monkeypatch.setattr(GameRegistry, "_get_host_pid_for_window_xres",
                        staticmethod(lambda wid: None))
    assert GameRegistry.owner_for_window("10") is None
    assert GameRegistry.pid_for_window("10") == 2      # launch matching keeps its fallback
    monkeypatch.setattr(GameRegistry, "_get_host_pid_for_window_xres",
                        staticmethod(lambda wid: 101))
    assert GameRegistry.owner_for_window("10") == 101


def test_an_owner_reader_that_raises_reads_as_none(monkeypatch):
    from utils.game_registry import GameRegistry

    def boom(wid):
        raise RuntimeError("X error")
    monkeypatch.setattr(wm_mod.sys, "platform", "linux", raising=False)
    monkeypatch.setattr(GameRegistry, "_get_host_pid_for_window_xres", staticmethod(boom))
    assert GameRegistry.owner_for_window("10") is None


class _FakeXRes:
    """A Display with X-Resource that knows one client's PID."""
    def __init__(self, pids, has_ext=True):
        self.pids, self.has_ext, self.asked = pids, has_ext, []

    def has_extension(self, name):
        return self.has_ext and name == "X-Resource"

    def res_query_client_ids(self, specs):
        self.asked.append(specs[0]["client"])
        pid = self.pids.get(specs[0]["client"])
        return types.SimpleNamespace(ids=[types.SimpleNamespace(value=[pid] if pid else [])])


def test_the_window_list_and_the_input_backend_share_one_xres_reader(monkeypatch):
    """GameRegistry (the window list) and XlibBackend (the key-up owner) read
    through x11_discovery.xres_client_pid: the same number for the same window."""
    import pytest
    pytest.importorskip("Xlib.ext.res")
    from utils import x11_discovery
    from utils.game_registry import GameRegistry
    from utils.xlib_backend import XlibBackend
    d = _FakeXRes({10: 4242})
    monkeypatch.setattr(x11_discovery, "_open_display", lambda: d)
    backend = XlibBackend()
    backend._display = d
    assert GameRegistry._get_host_pid_for_window_xres("10") == 4242
    assert backend.get_window_pid("10") == 4242
    assert d.asked == [10, 10]
    assert GameRegistry._get_host_pid_for_window_xres("11") is None
    assert x11_discovery.xres_client_pid(_FakeXRes({10: 4242}, has_ext=False), "10") is None
    assert x11_discovery.xres_client_pid(None, "10") is None
