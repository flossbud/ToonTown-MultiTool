"""The Mac trace is confined to the config tree even if its name is exchanged."""
import importlib
import os
import stat
import sys

import pytest

from utils import input_trace

pytestmark = pytest.mark.skipif(os.name != "posix", reason="POSIX file safety")


@pytest.fixture
def mac(tmp_path, monkeypatch):
    config = tmp_path / "config"
    config.mkdir()
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setenv("TTMT_CONFIG_DIR", str(config))
    monkeypatch.setenv("TTMT_INPUT_TRACE", "1")

    def start(target=None):
        if target is not None:
            monkeypatch.setenv("TTMT_INPUT_TRACE_FILE", str(target))
        else:
            monkeypatch.delenv("TTMT_INPUT_TRACE_FILE", raising=False)
        t = importlib.reload(input_trace)
        t.ENABLED = True  # approval is tested separately
        return t

    yield config, start
    monkeypatch.undo()
    importlib.reload(input_trace)


@pytest.mark.parametrize("case", ["prefix", "parent", "directory-link", "file-link", "control", "root"])
def test_unsuitable_overrides_use_the_default_once(mac, tmp_path, capsys, case):
    config, start = mac
    outside = tmp_path / "config-other"
    outside.mkdir()
    (config / "alias").symlink_to(outside, target_is_directory=True)
    (config / "link").symlink_to(outside / "keys")
    target = {"prefix": outside / "keys", "parent": config / ".." / "config-other" / "keys",
              "directory-link": config / "alias" / "keys", "file-link": config / "link",
              "control": config / "a\nb", "root": config}[case]
    t = start(target)
    assert t.path() == str(config.resolve() / "input-trace.log")
    assert t.path() in t.on_line()
    t.trace("test", "sent")
    assert (config / "input-trace.log").read_text().endswith("sent\n")
    assert not (outside / "keys").exists()
    assert capsys.readouterr().out.count("TTMT_INPUT_TRACE_FILE ignored") == 1


def test_nested_file_is_private_on_every_append(mac):
    config, start = mac
    target = config / "new" / "trace.log"
    t = start(target)
    assert t.path() == str(target.resolve())
    t.trace("test", "first")
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    target.chmod(0o644)
    t.trace("test", "second")
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    assert "first" in target.read_text() and "second" in target.read_text()


@pytest.mark.parametrize("swap", ["file", "parent", "config"])
def test_no_link_followed_after_approval(mac, tmp_path, capsys, swap):
    config, start = mac
    folder = config / "logs"
    folder.mkdir()
    target = folder / "keys"
    t = start(target)
    t.path()  # the name in the prompt
    t.trace("test", "first")
    victim = tmp_path / "victim"
    victim.mkdir()
    if swap == "file":
        target.unlink()
        target.symlink_to(victim / "keys")
    else:
        replaced = folder if swap == "parent" else config
        replaced.rename(tmp_path / "previous")
        replaced.symlink_to(victim, target_is_directory=True)
        (victim / "logs").mkdir()
    t.trace("test", "next")
    t.trace("test", "again")
    assert not list(victim.rglob("keys"))
    assert capsys.readouterr().out.count("cannot safely write the key trace") == 1


@pytest.mark.parametrize("case", ["hardlink", "other-owner", "directory", "default-link"])
def test_unsafe_existing_files_are_never_written_or_chmodded(mac, tmp_path, monkeypatch, capsys, case):
    config, start = mac
    target = config / "input-trace.log"
    other = tmp_path / "other"
    other.write_text("old")
    other.chmod(0o644)
    if case == "hardlink":
        os.link(other, target)
    elif case == "default-link":
        target.symlink_to(other)
    elif case == "directory":
        target.mkdir()
    else:
        other.rename(target)
        other = target
        uid = os.getuid()
        monkeypatch.setattr(os, "getuid", lambda: uid + 1)
    t = start()
    t.trace("test", "sent")
    assert other.read_text() == "old" and stat.S_IMODE(other.stat().st_mode) == 0o644
    assert "cannot safely write the key trace for this run" in capsys.readouterr().out


def test_existing_fifo_is_refused_without_a_wait(mac, capsys):
    config, start = mac
    target = config / "input-trace.log"
    os.mkfifo(target)
    fd = os.open(target, os.O_RDONLY | os.O_NONBLOCK)
    try:
        start().trace("test", "sent")
        assert os.read(fd, 64) == b""
        assert "cannot safely write the key trace" in capsys.readouterr().out
    finally:
        os.close(fd)
