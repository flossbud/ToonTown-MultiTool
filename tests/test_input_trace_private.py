"""The key trace is the player's alone (security audit area 3, finding 3).

TTMT_INPUT_TRACE wrote every key by name to /tmp/ttmt-input-trace.log,
created readable by every user of the machine (the auditor's proof 3:
mode 0644), appended for ever. It now goes to input-trace.log in the app's
own folder, made readable by this user alone (an older, wider file too), and
the log and the Logs page say the trace is on, that it names the keys, and
where it goes. Still off unless the player sets the switch, and never on in
a process that runs as administrator (test_input_trace_elevated).
"""
from __future__ import annotations

import importlib
import os
import pathlib
import stat
import sys

import pytest

from utils import input_trace

ROOT = pathlib.Path(__file__).resolve().parent.parent
OLD_DEFAULT = "/tmp/ttmt-input-trace.log"


@pytest.fixture
def load(monkeypatch, tmp_path):
    def _load(switch="1", file=None):
        if sys.platform == "darwin":
            monkeypatch.setattr(sys, "platform", "linux")  # macOS consent has its own tests
        if switch is None:
            monkeypatch.delenv("TTMT_INPUT_TRACE", raising=False)
        else:
            monkeypatch.setenv("TTMT_INPUT_TRACE", switch)
        monkeypatch.setenv("TTMT_CONFIG_DIR", str(tmp_path / "cfg"))
        if file is None:
            monkeypatch.delenv("TTMT_INPUT_TRACE_FILE", raising=False)
        else:
            monkeypatch.setenv("TTMT_INPUT_TRACE_FILE", str(file))
        return importlib.reload(input_trace)

    yield _load
    monkeypatch.undo()
    importlib.reload(input_trace)


def _old_default_state():
    try:
        st = os.stat(OLD_DEFAULT)
        return st.st_size, st.st_mtime_ns
    except OSError:
        return None


def test_the_trace_goes_to_the_app_s_folder_not_tmp(load, tmp_path):
    before = _old_default_state()
    trace = load()
    trace.trace("test", "keydown w")
    target = tmp_path / "cfg" / "input-trace.log"
    assert trace.path() == str(target)
    assert "keydown w" in target.read_text()
    assert _old_default_state() == before


@pytest.mark.skipif(os.name != "posix", reason="file modes")
def test_the_trace_file_is_readable_by_this_user_alone(load, tmp_path):
    os.umask(old := os.umask(0))              # the widest umask: still 0600
    try:
        trace = load()
        trace.trace("test", "keydown w")
    finally:
        os.umask(old)
    assert stat.S_IMODE(os.stat(trace.path()).st_mode) == 0o600


@pytest.mark.skipif(os.name != "posix", reason="file modes")
def test_an_older_wider_trace_file_is_made_private(load, tmp_path):
    old = tmp_path / "old-trace.log"
    old.write_text("earlier lines\n")
    old.chmod(0o644)
    trace = load(file=old)
    trace.trace("test", "keydown w")
    assert stat.S_IMODE(old.stat().st_mode) == 0o600
    assert old.read_text().endswith("keydown w\n")


def test_off_nothing_is_written(load, tmp_path):
    trace = load(switch=None)
    trace.trace("test", "keydown w")
    assert not (tmp_path / "cfg" / "input-trace.log").exists()


def test_the_on_line_says_keys_are_named_and_where(load, tmp_path):
    trace = load()
    line = trace.on_line()
    assert line.startswith("[Input] key trace on:")
    assert "the names of keys MultiTool sends to your games" in line
    assert "game chat" in line and str(tmp_path / "cfg" / "input-trace.log") in line


def test_the_start_says_so_in_the_log_and_the_logs_page():
    src = (ROOT / "main.py").read_text(encoding="utf-8")
    assert src.count("if _input_trace.ENABLED:") == 2
    assert "print(_input_trace.on_line())" in src
    assert "window.log(_input_trace.on_line())" in src


def test_no_tracked_file_names_the_old_shared_path():
    for rel in ("utils/input_trace.py", "PRIVACY.md"):
        assert OLD_DEFAULT not in (ROOT / rel).read_text(encoding="utf-8"), rel


@pytest.mark.skipif(os.name != "posix", reason="POSIX file ownership")
def test_a_changed_trace_owner_is_checked_again_before_each_write(load, tmp_path, monkeypatch, capsys):
    target = tmp_path / "trace"
    link = tmp_path / "link"
    link.symlink_to(target)
    t = load(file=link)
    t.trace("test", "ours")
    assert "ours" in target.read_text()
    uid = os.getuid()
    monkeypatch.setattr(os, "getuid", lambda: uid + 1)
    for _ in range(3):
        t.trace("test", "foreign")
    assert "foreign" not in target.read_text()
    assert capsys.readouterr().out.count("cannot safely write the key trace") == 1


@pytest.mark.skipif(os.name != "posix", reason="POSIX pipe")
def test_an_unread_pipe_does_not_hold_the_input_thread(load, tmp_path, monkeypatch, capsys):
    path = tmp_path / "pipe"
    os.mkfifo(path)
    t = load(file=path)
    original = os.open
    flags_seen = []

    def guarded(name, flags, *args, **kwargs):
        if str(name) == str(path):
            flags_seen.append(flags)
            if not flags & os.O_NONBLOCK:  # never hang the test on broken code
                raise RuntimeError("blocking pipe open")
        return original(name, flags, *args, **kwargs)

    monkeypatch.setattr(os, "open", guarded)
    t.trace("test", "before")
    assert flags_seen and flags_seen[0] & os.O_NONBLOCK
    assert capsys.readouterr().out.count("cannot safely write the key trace") == 1
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
    try:
        t.trace("test", "after")
        assert b"after" in os.read(fd, 256)
    finally:
        os.close(fd)


@pytest.mark.skipif(os.name != "posix", reason="POSIX FIFO ownership")
def test_trace_checks_the_open_pipe_owner_on_every_write(load, tmp_path, monkeypatch, capsys):
    pipe = tmp_path / "trace"
    os.mkfifo(pipe)
    t = load(file=pipe)
    reader = os.open(pipe, os.O_RDONLY | os.O_NONBLOCK)
    try:
        t.trace("test", "ours")
        uid = os.getuid()
        monkeypatch.setattr(os, "getuid", lambda: uid + 1)
        t.trace("test", "foreign")
        data = os.read(reader, 512)
        assert b"ours" in data and b"foreign" not in data
        assert capsys.readouterr().out.count("cannot safely write the key trace") == 1
    finally:
        os.close(reader)
