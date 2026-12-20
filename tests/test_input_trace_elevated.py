"""The key trace is never on in a process that runs as administrator,
wherever the switch came from (security audit, E3 check, 1): the elevated
copy's key hook sees keys a normal program cannot, and the trace file is
where a normal program said."""
from __future__ import annotations

import ast
import importlib
import pathlib
import sys

import pytest

from utils import game_start, input_trace

ROOT = pathlib.Path(__file__).resolve().parent.parent


@pytest.fixture
def reload_trace(monkeypatch):
    def load(*, platform, elevated, switch="1", path=None):
        monkeypatch.setattr(sys, "platform", platform)
        if isinstance(elevated, Exception):
            def boom(_api=None):
                raise elevated
            monkeypatch.setattr(game_start, "running_elevated", boom)
        else:
            monkeypatch.setattr(game_start, "running_elevated", lambda _api=None: elevated)
        if switch is None:
            monkeypatch.delenv("TTMT_INPUT_TRACE", raising=False)
        else:
            monkeypatch.setenv("TTMT_INPUT_TRACE", switch)
        if path is not None:
            monkeypatch.setenv("TTMT_INPUT_TRACE_FILE", str(path))
        return importlib.reload(input_trace)

    yield load
    monkeypatch.undo()
    importlib.reload(input_trace)


@pytest.mark.parametrize("platform, elevated, on", [
    ("linux", False, True),
    ("win32", False, True),
    ("win32", True, False),
    ("win32", RuntimeError("no token"), False),       # unreadable counts as above
])
def test_the_trace_is_on_only_below_administrator(reload_trace, platform, elevated, on):
    t = reload_trace(platform=platform, elevated=elevated)
    assert t.ENABLED is on
    assert t.IGNORED is (not on)


def test_no_switch_no_trace_and_nothing_said(reload_trace):
    t = reload_trace(platform="win32", elevated=True, switch=None)
    assert not t.ENABLED and not t.IGNORED


def test_elevated_nothing_is_written(reload_trace, tmp_path):
    f = tmp_path / "keys.log"
    t = reload_trace(platform="win32", elevated=True, path=f)
    t.trace("hook", "key a down")
    assert not f.exists()


def test_not_elevated_the_trace_is_written(reload_trace, tmp_path):
    f = tmp_path / "keys.log"
    t = reload_trace(platform="win32", elevated=False, path=f)
    t.trace("hook", "key a down")
    assert "key a down" in f.read_text()


def test_click_sync_follows_the_same_rule(reload_trace):
    from services import click_sync_service
    reload_trace(platform="win32", elevated=True)
    assert click_sync_service._trace_enabled() is False


def test_the_start_says_it_in_the_log_and_the_logs_page():
    """main.py prints the line and hands it to the window's log, as it does
    the elevation stamp."""
    src = (ROOT / "main.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    uses = [ast.unparse(n) for n in ast.walk(tree)
            if isinstance(n, ast.Call) and "IGNORED_LINE" in ast.unparse(n)]
    assert any(u.startswith("print(") for u in uses)
    assert any(u.startswith("window.log(") for u in uses)


def test_the_line():
    assert input_trace.IGNORED_LINE == (
        "[Elevation] key trace off: MultiTool runs as administrator (TTMT_INPUT_TRACE ignored)")


@pytest.mark.parametrize("platform", ["linux", "win32"])
def test_a_refused_write_gives_one_warning(reload_trace, tmp_path, platform, capsys):
    trace = reload_trace(platform=platform, elevated=False, path=tmp_path)
    for _ in range(3):
        trace.trace("test", "private details")
    out = capsys.readouterr().out
    assert out.count("cannot safely write the key trace") == 1
    assert "private details" not in out
