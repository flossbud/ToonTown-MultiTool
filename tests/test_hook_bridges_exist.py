"""Every bridge the keyboard hook is given from the router exists.

The hook wiring reads some of them with getattr and a None default (so a
test's stand-in service can leave them out), and the hook treats None as
"nothing withheld": a bridge renamed or cut away by mistake fails nowhere
and silently routes nothing to the focused toon (found 2026-12-14: an edit
took InputService.grabber_withholds_now with it, and on X11 the focused
game got no key at all). So each name the wiring and main.py read from the
input service must be on InputService, and a bridge the wiring does not
find is said at start."""
from __future__ import annotations

import queue
import re
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from services.input_service import InputService

ROOT = Path(__file__).resolve().parent.parent
_READ = re.compile(r"""input_service\.(\w+)|getattr\(\s*(?:self\.)?(?:multitoon_tab\.)?input_service\s*,\s*["'](\w+)["']""")


@pytest.fixture
def svc():
    settings = MagicMock()
    settings.get.side_effect = lambda key, default=None: default
    wm = MagicMock()
    wm.get_window_ids.return_value = []
    s = InputService(window_manager=wm, get_enabled_toons=lambda: [],
                     get_movement_modes=lambda: [],
                     get_event_queue_func=lambda: queue.Queue(), settings_manager=settings)
    s._watchdog_stop.set()
    return s


def _names(path: Path) -> set:
    text = path.read_text(encoding="utf-8")
    return {a or b for a, b in _READ.findall(text)}


def test_the_hook_wiring_reads_only_what_the_router_has(svc):
    from utils import hotkey_wiring
    names = _names(ROOT / "utils" / "hotkey_wiring.py") | {n for n, _ in hotkey_wiring._BRIDGES}
    assert {"_suppress_predicate", "grabber_keysym_for_vk", "routes_hotkeys",
            "grabber_withholds_now"} <= names
    missing = sorted(n for n in names if not hasattr(svc, n))
    assert missing == []


def test_main_reads_only_what_the_router_has(svc):
    text = (ROOT / "main.py").read_text(encoding="utf-8")
    names = set(re.findall(r"multitoon_tab\.input_service\.(\w+)", text))
    assert "grabber_withholds_now" in names
    missing = sorted(n for n in names if not hasattr(svc, n))
    assert missing == []


def test_every_bridge_is_found_on_the_router_and_nothing_is_said(svc, capsys):
    from utils.hotkey_wiring import _bridges
    found = _bridges(svc)
    assert all(callable(fn) for fn in found.values())
    assert "no bridge" not in capsys.readouterr().out


def test_a_missing_bridge_is_said_at_start(capsys):
    from utils.hotkey_wiring import _BRIDGES, _bridges

    class _Partial:
        def routes_hotkeys(self):
            return True

    found = _bridges(_Partial())
    out = capsys.readouterr().out
    assert found["grabber_withholds_now"] is None
    assert "[Input] no bridge grabber_withholds_now: every press reads as the focused " \
           "window's own" in out
    assert "no bridge routes_hotkeys" not in out
    assert {n for n, _ in _BRIDGES} == set(found)
