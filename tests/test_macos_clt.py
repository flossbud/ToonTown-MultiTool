"""Tests for utils.macos_clt: CLT detection that never executes /usr/bin/python3."""

import os
import subprocess

import pytest


def test_fixed_interpreter_is_the_only_accepted_path(monkeypatch):
    from utils import macos_clt as clt
    path = "/Library/Developer/CommandLineTools/usr/bin/python3"
    monkeypatch.setattr(clt, "_path_executable", lambda name: name == path)
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: pytest.fail("selector ran"))
    assert clt.clt_state() == (True, None, path)


@pytest.mark.parametrize("override", [None, "/user/override"])
def test_xcode_only_machine_reports_missing_clt_and_starts_nothing(monkeypatch, override):
    from utils import macos_clt as clt, macos_inject_remote as remote

    if override:
        monkeypatch.setenv("DEVELOPER_DIR", override)
    else:
        monkeypatch.delenv("DEVELOPER_DIR", raising=False)
    selected = "/Applications/Xcode.app/Contents/Developer"
    monkeypatch.setattr(clt, "_path_executable",
                        lambda p: p.startswith((selected, "/user/override")))
    calls = []

    def query(args, **kwargs):
        calls.append(args)
        env = kwargs.get("env", os.environ)
        return subprocess.CompletedProcess(args, 0, env.get("DEVELOPER_DIR", selected))

    monkeypatch.setattr(subprocess, "run", query)
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: pytest.fail("child started"))
    assert clt.clt_state() == (False, clt.REASON_CLT_MISSING, None)
    delivery = remote._RemoteDelivery()
    assert not delivery.available and delivery.last_reason() == "clt-missing"
    delivery.shutdown()
    assert not calls


def test_open_clt_installer_invokes_xcode_select_install(monkeypatch):
    """User-initiated remediation: spawns `xcode-select --install` (the official GUI
    installer), absolute path, no shell, returns True; any failure -> False."""
    from utils import macos_clt

    calls = {}

    def fake_popen(argv, *a, **k):
        calls["argv"], calls["kw"] = argv, k
        return object()

    monkeypatch.setattr(macos_clt.subprocess, "Popen", fake_popen)
    assert macos_clt.open_clt_installer() is True
    assert calls["argv"] == ["/usr/bin/xcode-select", "--install"]  # absolute, list (no shell)
    assert calls["kw"]["env"] == {"PATH": "/usr/bin:/bin"}
    assert calls["kw"].get("shell") is None                         # never shell=True

    def boom(*a, **k):
        raise OSError("xcode-select missing")

    monkeypatch.setattr(macos_clt.subprocess, "Popen", boom)
    assert macos_clt.open_clt_installer() is False                  # exception -> False
