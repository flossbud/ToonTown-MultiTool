"""Parent-side mouse delivery, using fake CLT and RPC endpoints."""
import sys
from pathlib import Path

import pytest


def test_frozen_missing_payload_never_runs_a_loose_file(monkeypatch, tmp_path):
    import utils.macos_inject_remote as rem

    loose = tmp_path / "ttmt_inject"
    loose.mkdir()
    (loose / "macos_inject_helper.py").write_text("raise AssertionError()")
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    monkeypatch.delattr(sys, "_ttmt_mouse_sources", raising=False)
    monkeypatch.setattr(rem.macos_clt, "clt_state", lambda: (True, None, "/fake/python3"))
    monkeypatch.setattr(rem.subprocess, "Popen", lambda *a, **k: pytest.fail("spawn"))
    d = rem._RemoteDelivery()
    assert not d.available and d.last_reason() == "helper-spawn-failed"


def test_frozen_hook_contains_both_sources(monkeypatch, tmp_path):
    import utils.macos_inject_remote as rem

    repo = Path(__file__).resolve().parents[1]
    spec = (repo / "ToonTownMultiTool.spec").read_text()
    monkeypatch.setattr(sys, "platform", "darwin")
    source = rem._helper_source()
    namespace = dict(SPECPATH=str(repo), workpath=str(tmp_path))
    exec(spec.split("a = Analysis(")[0], namespace)
    assert not any("ttmt_inject" in path for _, path in namespace["datas"])
    assert "runtime_hooks=runtime_hooks" in spec
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_ttmt_mouse_sources", None, raising=False)
    hook = [Path(p) for p in namespace["runtime_hooks"] if Path(p).parent == tmp_path]
    assert len(hook) == 1
    exec(hook[0].read_text(), {})
    assert rem._helper_source() == source
    assert "class MacOSMouseDelivery" in source
    assert "REPLYING_OPS" in source
    compile(source, "<mouse>", "exec")


def test_clt_missing_latches_reason(monkeypatch):
    """clt_state not-ok -> no spawn, latched reason 'clt-missing'."""
    import utils.macos_inject_remote as rem

    spawned = {"called": False}

    def _boom(*a, **k):
        spawned["called"] = True
        raise AssertionError("must NOT spawn when CLT is missing")

    monkeypatch.setattr(
        rem.macos_clt, "clt_state",
        lambda: (False, "Mouse click sync needs Xcode Command Line Tools", None))
    monkeypatch.setattr(rem.subprocess, "Popen", _boom)

    d = rem._RemoteDelivery()
    try:
        assert spawned["called"] is False
        assert d.available is False
        assert d.last_reason() == "clt-missing"
    finally:
        d.shutdown()

# The pure correlation-id read tests (platform-independent) live in
# tests/test_macos_inject_remote_rpc.py so they run on ALL CI, not just macOS.


def _bare(rem):
    """A _RemoteDelivery whose __init__ (and thus spawn) is bypassed, with just the
    attributes _handshake touches initialised. Lets us drive the handshake matrix by
    stubbing _rpc, no real helper."""
    d = rem._RemoteDelivery.__new__(rem._RemoteDelivery)
    d._available = False
    d._reason = None
    return d


def test_handshake_success_sets_available(monkeypatch):
    """A reply with platform_binary + objc_ok + skylight_ok all True -> available, no reason."""
    import utils.macos_inject_remote as rem

    d = _bare(rem)
    monkeypatch.setattr(d, "_rpc", lambda op, **k: {
        "ok": True, "platform_binary": True, "objc_ok": True, "skylight_ok": True})
    assert d._handshake() is True
    # Check the raw flag _handshake sets (the `available` property layers liveness/respawn
    # on top, which is exercised by the lifecycle tests; _bare() has no _proc/lock state).
    assert d._available is True
    assert d.last_reason() is None


@pytest.mark.parametrize("reply,expected", [
    (None, "helper-timeout"),                                    # no reply / timeout
    ({"ok": True}, "helper-not-platform-binary"),                # platform_binary absent
    ({"platform_binary": True}, "objc-init-failed"),             # objc_ok absent
    ({"platform_binary": True, "objc_ok": True}, "skylight-symbol-missing"),  # skylight_ok absent
    # all structural checks pass but the helper reports a DEFINITE post-access denial:
    ({"platform_binary": True, "objc_ok": True, "skylight_ok": True,
      "preflight_post_access": False}, "tcc-denied"),
])
def test_handshake_reason_matrix(monkeypatch, reply, expected):
    """Each handshake field maps to its distinct latched reason, in spec order."""
    import utils.macos_inject_remote as rem

    d = _bare(rem)
    monkeypatch.setattr(d, "_rpc", lambda op, **k: reply)
    assert d._handshake() is False
    assert d._available is False   # raw flag (the property layers liveness; see above)
    assert d.last_reason() == expected


def test_spawn_env_is_scrubbed(monkeypatch):
    """The child env must be EXACTLY {"PATH": "/usr/bin:/bin"} (no DYLD_*/PYTHON*/venv
    leakage) and the interpreter runs isolated. Capture the Popen kwargs, then abort the spawn."""
    import utils.macos_inject_remote as rem

    captured = {}

    def fake_popen(argv, **kwargs):
        captured["argv"] = argv
        captured["env"] = kwargs.get("env")
        raise OSError("captured; abort spawn before a real child starts")

    monkeypatch.setattr(rem.macos_clt, "clt_state", lambda: (True, None, "/fake/clt/python3"))
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(rem.subprocess, "Popen", fake_popen)

    d = rem._RemoteDelivery()
    try:
        assert captured["argv"] == [
            "/fake/clt/python3", "-I", "-S", "-c", rem._helper_source()]
        env = captured["env"]
        assert env == {"PATH": "/usr/bin:/bin"}
        assert not any(k.startswith("DYLD_") or k.startswith("PYTHON") for k in env)
        # Popen raised -> spawn failed -> latched reason, not-available.
        assert d.available is False
        assert d.last_reason() == "helper-spawn-failed"
    finally:
        d.shutdown()
