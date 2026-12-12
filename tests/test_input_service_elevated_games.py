"""Windows: a listed game that runs above us is known from its window's
process, off the hot path, with no key pressed (utils/elevation_offer.py).
The list of such games is a state: said whenever it changes, and readable
by a window that connects late. The offer comes once per window and
process (elevation_offer.Offers, the window's own record)."""
import queue
from unittest.mock import MagicMock

import pytest

from services.input_service import InputService
from utils.game_registry import GameRegistry
from utils.win32_integrity import Capability, WindowCapabilityCache

NOT_A_GAME = {}       # pid -> what the program check answers, when not "ttr"


@pytest.fixture(autouse=True)
def programs(monkeypatch):
    """Every process is the game's program unless a test says otherwise."""
    NOT_A_GAME.clear()
    monkeypatch.setattr(GameRegistry, "game_of_program",
                        staticmethod(lambda pid: NOT_A_GAME.get(pid, "ttr")))
    return NOT_A_GAME


class _Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def _svc(caps, pids, ids=("1", "2", "3")):
    """caps: hwnd -> Capability (read from the process); pids: hwnd -> pid."""
    wm = MagicMock()
    wm.get_active_window.return_value = ids[0]
    wm.get_window_ids.return_value = list(ids)
    s = InputService(
        window_manager=wm,
        get_enabled_toons=lambda: [True] * len(ids),
        get_movement_modes=lambda: ["both"] * len(ids),
        get_event_queue_func=lambda: queue.Queue(),
        settings_manager=MagicMock(),
        get_keymap_assignments=lambda: [0] * len(ids),
        keymap_manager=MagicMock(),
        capability_provider=lambda w: Capability.OK,
    )
    clock = _Clock()
    reads = []

    def reader(h):
        reads.append(h)
        return caps.get(h, Capability.OK)

    s._capability_cache = WindowCapabilityCache(
        reader=reader, pid_of=lambda h: pids.get(h, 100 + h), ttl=3.0, clock=clock)
    changes = []
    s.elevated_games_changed.connect(changes.append)
    return s, changes, clock, reads, wm


def test_an_elevated_game_is_known_from_its_process_with_no_key_pressed(capsys):
    s, changes, _clock, reads, _wm = _svc({2: Capability.BLOCKED_UIPI}, {2: 4242})
    s._refresh_uipi_capabilities()
    assert sorted(reads) == [1, 2, 3]          # every listed window's process read
    assert changes == [[{"window_id": "2", "pid": 4242}]]
    assert s.elevated_games() == ["2"]
    assert s.elevated_game_details() == [{"window_id": "2", "pid": 4242}]
    assert "[Elevation] a game runs as administrator: window 2 pid 4242" in capsys.readouterr().out


def test_said_once_while_nothing_changes(capsys):
    s, changes, clock, _reads, _wm = _svc({2: Capability.BLOCKED_UIPI}, {2: 4242})
    for t in (0.0, 4.0, 8.0):
        clock.t = t
        s._refresh_uipi_capabilities()
    assert len(changes) == 1
    assert capsys.readouterr().out.count("a game runs as administrator") == 1


def test_a_new_process_behind_the_same_window_id_is_a_change():
    pids = {2: 4242}
    s, changes, clock, _reads, _wm = _svc({2: Capability.BLOCKED_UIPI}, pids)
    s._refresh_uipi_capabilities()
    pids[2] = 5151
    clock.t = 4.0
    s._refresh_uipi_capabilities()
    assert [c[0]["pid"] for c in changes] == [4242, 5151]


def test_games_at_our_level_or_unreadable_are_not_listed():
    s, changes, _clock, _reads, _wm = _svc(
        {1: Capability.OK, 2: Capability.UNKNOWN, 3: Capability.OK}, {})
    s._refresh_uipi_capabilities()
    assert changes == [] and s.elevated_games() == []


def test_the_list_is_said_when_it_changes_in_the_window_list_order():
    caps = {3: Capability.BLOCKED_UIPI}
    s, changes, clock, _reads, wm = _svc(caps, {})
    s._refresh_uipi_capabilities()
    caps[1] = Capability.BLOCKED_UIPI
    clock.t = 4.0
    s._refresh_uipi_capabilities()
    wm.get_window_ids.return_value = ["1", "2"]        # game 3 closed
    clock.t = 8.0
    s._refresh_uipi_capabilities()
    assert [[g["window_id"] for g in c] for c in changes] == [["3"], ["1", "3"], ["1"]]


def test_a_window_that_connects_late_misses_nothing():
    """The session starts the service before the launchpad connects: what
    was said then is read back, and offered once whichever way it came."""
    from utils.elevation_offer import Offers
    s, _changes, _clock, _reads, _wm = _svc({2: Capability.BLOCKED_UIPI}, {2: 4242})
    s._refresh_uipi_capabilities()                 # said to nobody
    offers, late = Offers(), []
    s.elevated_games_changed.connect(lambda games: late.extend(offers.new(games)))
    late.extend(offers.new(s.elevated_game_details()))    # the window's read
    s._refresh_uipi_capabilities()
    assert late == [{"window_id": "2", "pid": 4242}]


def test_the_offer_record_is_once_per_window_and_process():
    from utils.elevation_offer import Offers
    o = Offers()
    a, b = {"window_id": "2", "pid": 1}, {"window_id": "2", "pid": 2}
    assert o.new([a]) == [a]
    assert o.new([a]) == []
    assert o.new([a, b]) == [b]


def test_no_cache_no_reads():
    s, changes, _clock, _reads, _wm = _svc({}, {})
    s._capability_cache = None
    s._refresh_uipi_capabilities()         # off Windows: nothing, never raises
    assert changes == []


def test_the_movement_key_heuristic_is_gone():
    for name in ("_note_blocked_movement", "_release_uipi_hold", "reset_uipi_latch",
                 "uipi_blocked_movement_detected", "elevated_game_seen"):
        assert not hasattr(InputService, name), name


# ── only a game's program is offered (security audit, E3 check, 3) ─────────

def test_a_window_above_us_that_is_not_a_game_s_program_is_not_offered(programs, capsys):
    """A window is listed by its title when its program cannot be read, and
    any program can take a game's title."""
    programs[4242] = None
    s, changes, clock, _reads, _wm = _svc({2: Capability.BLOCKED_UIPI}, {2: 4242})
    for t in (0.0, 4.0):
        clock.t = t
        s._refresh_uipi_capabilities()
    assert changes == [] and s.elevated_games() == []
    out = capsys.readouterr().out
    assert out.count("window 2 pid 4242 runs above MultiTool but is not a game's program") == 1
    assert "a game runs as administrator" not in out


def test_only_the_game_among_two_windows_above_us_is_offered(programs):
    programs[5151] = None
    s, changes, _clock, _reads, _wm = _svc(
        {2: Capability.BLOCKED_UIPI, 3: Capability.BLOCKED_UIPI}, {2: 4242, 3: 5151})
    s._refresh_uipi_capabilities()
    assert changes == [[{"window_id": "2", "pid": 4242}]]
