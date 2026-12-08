"""macOS backend mouse-method tests (fake delivery engine; no PyObjC)."""
from utils.macos_backend import MacOSBackend


class _FakeEngine:
    def __init__(self, available=True, psn=b"PSN"):
        self._available = available
        self._psn = psn
        self.calls = []

    @property
    def available(self):
        return self._available

    def resolve_psn(self, wid):
        return self._psn

    def resolve_owner(self, wid):
        return 555

    def press(self, pid, wid, psn, win, screen):
        self.calls.append(("press", pid, wid, psn, win, screen)); return True

    def motion(self, pid, wid, psn, win, screen, dragging):
        self.calls.append(("motion", pid, wid, psn, win, screen, dragging)); return True

    def release(self, pid, wid, psn, win, screen):
        self.calls.append(("release", pid, wid, psn, win, screen)); return True


def _backend(monkeypatch, engine, pid=4242, access=True):
    from utils import macos_platform_binary
    b = MacOSBackend()
    b._delivery = engine
    monkeypatch.setattr(b, "_resolve_pid", lambda wid: pid)
    monkeypatch.setattr(b, "has_post_access", lambda: access)
    monkeypatch.setattr(b, "_creation_identity", lambda pid: "C1")  # stable launch token
    # Pin platform-binary True so mouse_delivery_ready() skips the CLT gate (no real
    # xcode-select shell-out): keeps this helper hermetic regardless of the host interpreter.
    monkeypatch.setattr(macos_platform_binary, "is_platform_binary", lambda: True)
    return b


def test_press_binds_and_delivers(monkeypatch):
    eng = _FakeEngine(psn=b"PSNX")
    b = _backend(monkeypatch, eng)
    assert b.send_button_press("77", 100, 50, 1100, 80, button=1, state=0, time=0) is True
    assert eng.calls[0] == ("press", 4242, 77, b"PSNX", (100, 50), (1100, 80))
    assert b._bindings["77"] == (4242, 77, b"PSNX", 555, "C1")   # pid, wid, psn, owner, creation


def test_press_false_when_psn_unresolved(monkeypatch):
    eng = _FakeEngine()
    monkeypatch.setattr(eng, "resolve_psn", lambda wid: None)
    b = _backend(monkeypatch, eng)
    assert b.send_button_press("77", 1, 1, 1, 1) is False
    assert "77" not in b._bindings


def test_drag_uses_binding_hover_fresh_resolves(monkeypatch):
    eng = _FakeEngine()
    b = _backend(monkeypatch, eng)
    b.send_button_press("77", 1, 1, 1, 1)
    eng.calls.clear()
    b.send_motion("77", 10, 10, 20, 20, state=0x100, time=0)   # Button1 held -> drag
    assert eng.calls[-1][0] == "motion" and eng.calls[-1][-1] is True
    eng.calls.clear()
    b.send_motion("77", 11, 11, 21, 21, state=0, time=0)       # no button -> hover
    assert eng.calls[-1][0] == "motion" and eng.calls[-1][-1] is False


def test_release_uses_binding_and_clears(monkeypatch):
    eng = _FakeEngine()
    b = _backend(monkeypatch, eng)
    b.send_button_press("77", 1, 1, 1, 1)
    eng.calls.clear()
    assert b.send_button_release("77", 2, 2, 3, 3) is True
    assert eng.calls[-1][0] == "release"
    assert "77" not in b._bindings


def test_release_without_binding_returns_false_no_fresh_resolve(monkeypatch):
    eng = _FakeEngine()
    b = _backend(monkeypatch, eng)
    assert b.send_button_release("99", 1, 1, 1, 1) is False
    assert eng.calls == []


def test_press_failure_leaves_no_binding(monkeypatch):
    eng = _FakeEngine()
    monkeypatch.setattr(eng, "press", lambda *a: False)
    b = _backend(monkeypatch, eng)
    assert b.send_button_press("77", 1, 1, 1, 1) is False
    assert "77" not in b._bindings


def test_release_detects_pid_reuse(monkeypatch):
    # All TTR toons share one bundle, so a different toon could reuse a window id.
    eng = _FakeEngine()
    b = _backend(monkeypatch, eng)
    b.send_button_press("77", 1, 1, 1, 1)                            # binds creation="C1", owner=555
    eng.calls.clear()
    monkeypatch.setattr(b, "_creation_identity", lambda pid: "C2")   # wid now owned by another process
    assert b.send_button_release("77", 2, 2, 3, 3) is False          # do NOT up into a stranger
    assert all(call[0] != "release" for call in eng.calls)
    assert "77" not in b._bindings                                   # binding cleared regardless


def test_drag_without_binding_is_dropped(monkeypatch):
    eng = _FakeEngine()
    b = _backend(monkeypatch, eng)
    # Button1 held but no prior press binding -> dropped, NOT fresh-resolved (spec §3.2).
    assert b.send_motion("88", 5, 5, 6, 6, state=0x100, time=0) is False
    assert eng.calls == []


def test_mouse_delivery_ready_reason(monkeypatch):
    ready, reason = _backend(monkeypatch, _FakeEngine(True), access=False).mouse_delivery_ready()
    assert ready is False and "access" in reason.lower()
    ready, reason = _backend(monkeypatch, _FakeEngine(False), access=True).mouse_delivery_ready()
    assert ready is False and reason
    assert _backend(monkeypatch, _FakeEngine(True), access=True).mouse_delivery_ready() == (True, None)


def test_mouse_delivery_ready_fails_closed_on_probe_exception(monkeypatch):
    # the engine's lazy import (or .available) raising must yield (False, reason), never ready
    from utils import macos_platform_binary
    b = MacOSBackend()
    # Skip the CLT gate (fa5a1c40) as _backend() does, so the probe under test
    # is reached on any host interpreter, not only a platform-binary python.
    monkeypatch.setattr(macos_platform_binary, "is_platform_binary", lambda: True)
    monkeypatch.setattr(b, "has_post_access", lambda: True)
    def _boom():
        raise ImportError("no SkyLight on this host")
    monkeypatch.setattr(b, "_engine", _boom)
    ready, reason = b.mouse_delivery_ready()
    assert ready is False
    assert "probe failed" in reason and "ImportError" in reason


def _spy_resolve(monkeypatch, b, pid=4242):
    """Wrap _resolve_pid with a call counter to PROVE fresh-resolve vs binding reuse."""
    calls = {"n": 0}
    def _rp(wid):
        calls["n"] += 1
        return pid
    monkeypatch.setattr(b, "_resolve_pid", _rp)
    return calls


def test_drag_and_release_do_not_fresh_resolve(monkeypatch):
    eng = _FakeEngine()
    b = _backend(monkeypatch, eng)
    calls = _spy_resolve(monkeypatch, b)
    assert b.send_button_press("9", 1, 1, 10, 20) is True       # resolves once -> binds
    n_after_press = calls["n"]
    b.send_motion("9", 2, 2, 11, 21, state=0x100)               # drag uses the frozen binding
    b.send_button_release("9", 2, 2, 11, 21)                    # release uses the frozen binding
    assert calls["n"] == n_after_press                          # ZERO extra resolves


def test_hover_fresh_resolves(monkeypatch):
    eng = _FakeEngine()
    b = _backend(monkeypatch, eng)
    calls = _spy_resolve(monkeypatch, b)
    b.send_motion("9", 2, 2, 11, 21, state=0)                   # hover -> fresh-resolve
    assert calls["n"] == 1


def test_non_button1_state_is_hover(monkeypatch):
    eng = _FakeEngine()
    b = _backend(monkeypatch, eng)
    calls = _spy_resolve(monkeypatch, b)
    b.send_motion("9", 2, 2, 11, 21, state=0x200)              # button-2 held, NOT Button1 -> hover
    assert calls["n"] == 1                                      # fresh-resolved, not treated as drag
    assert eng.calls[-1][0] == "motion" and eng.calls[-1][-1] is False   # dragging=False


def test_release_owner_mismatch_rejects_no_release(monkeypatch):
    eng = _FakeEngine()
    b = _backend(monkeypatch, eng)
    b.send_button_press("9", 1, 1, 10, 20)                      # binds owner=555
    monkeypatch.setattr(eng, "resolve_owner", lambda wid: 999)  # wid now a different connection
    assert b.send_button_release("9", 1, 1, 10, 20) is False
    assert not any(c[0] == "release" for c in eng.calls)       # NO up posted into a reused wid


def test_release_survives_transient_none_identity(monkeypatch):
    # a transient None creation-identity must NOT drop the release (would strand a button-down)
    eng = _FakeEngine()
    b = _backend(monkeypatch, eng)
    b.send_button_press("9", 1, 1, 10, 20)                      # binds creation="C1", owner=555
    monkeypatch.setattr(b, "_creation_identity", lambda pid: None)   # transiently unavailable
    assert b.send_button_release("9", 1, 1, 10, 20) is True     # still releases (owner still matches)
    assert any(c[0] == "release" for c in eng.calls)


def test_disconnect_clears_bindings(monkeypatch):
    eng = _FakeEngine()
    b = _backend(monkeypatch, eng)
    b.send_button_press("9", 1, 1, 10, 20)
    b.disconnect()
    assert b.send_button_release("9", 1, 1, 10, 20) is False    # binding gone -> dropped


def test_set_echo_ledger_reaches_rebuilt_engine(monkeypatch):
    import utils.macos_mouse_delivery as d
    from utils import macos_platform_binary
    # This test is about the IN-PROCESS engine carrying the shared ledger; the helper path
    # intentionally has ledger=None (it records in its own process). Pin platform-binary True
    # so _engine() deterministically yields the in-process engine regardless of the host
    # interpreter (a non-platform-binary test python, e.g. CI, would otherwise get the remote).
    monkeypatch.setattr(macos_platform_binary, "is_platform_binary", lambda: True)
    b = MacOSBackend()
    led = d.EchoLedger()
    b.set_echo_ledger(led)
    assert b._engine()._ledger is led                          # rebuilt engine carries the shared ledger


# ---- backend teardown: shut a _RemoteDelivery helper down before dropping (Task 4c) ----


class _ShutdownRecorder:
    """Stand-in for a _RemoteDelivery: has a shutdown() the backend must call before drop."""
    def __init__(self):
        self.shutdown_calls = 0

    def shutdown(self):
        self.shutdown_calls += 1


class _NoShutdownEngine:
    """Stand-in for the in-process MacOSMouseDelivery: NO shutdown() method."""
    pass


def test_disconnect_shuts_down_remote_delivery():
    b = MacOSBackend()
    stub = _ShutdownRecorder()
    b._delivery = stub
    b.disconnect()
    assert stub.shutdown_calls == 1     # helper torn down BEFORE the reference is dropped
    assert b._delivery is None


def test_set_echo_ledger_shuts_down_remote_delivery():
    b = MacOSBackend()
    stub = _ShutdownRecorder()
    b._delivery = stub
    b.set_echo_ledger(object())
    assert stub.shutdown_calls == 1
    assert b._delivery is None


def test_drop_inprocess_engine_without_shutdown_is_safe():
    # the in-process engine has NO shutdown(); both drop sites must not raise on it
    b = MacOSBackend()
    b._delivery = _NoShutdownEngine()
    b.disconnect()
    assert b._delivery is None
    b._delivery = _NoShutdownEngine()
    b.set_echo_ledger(None)
    assert b._delivery is None
