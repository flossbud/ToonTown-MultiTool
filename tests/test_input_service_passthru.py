"""Passthru in the router: a toon on no keyset. Its window, focused, gets
its keys natively (no grabs, nothing withheld), the other toons still get
theirs from there, and nothing is routed to it from anywhere else.

Run: TTMT_NO_VENV_REEXEC=1 QT_QPA_PLATFORM=offscreen pytest tests/test_input_service_passthru.py
"""
from services.input_service import STRICT_TTR_SEPARATION
from tests.key_event_helpers import press_logical
from tests.test_ttr_strict_separation import (_FakeGrabber, _capture_sends, _make_service,
                                              _two_ttr_toons)


def _passthru(svc, flags):
    box = {"flags": list(flags)}
    svc.get_passthru = lambda: box["flags"]
    return box


def test_a_focused_passthru_toon_gets_no_grabs_and_its_keys_natively(monkeypatch, tmp_path):
    svc, _ = _two_ttr_toons(monkeypatch, tmp_path, "ttr-2")
    _passthru(svc, [False, True, False, False])
    fg = _FakeGrabber(on_grabs_changed=svc._on_grabs_changed)
    svc._key_grabber = fg
    svc._on_active_window_changed_for_grabber("ttr-2")
    assert fg.calls[-1] == ("uninstall",)
    assert "passthru" in svc._routing.reason
    assert svc._intended_ttr_strict is False and svc._ttr_grabs_active is False
    assert svc._should_consume_grabbed_key("w") is False
    assert svc._should_consume_grabbed_key("Up") is False


def test_the_other_toons_still_move_from_its_window(monkeypatch, tmp_path):
    """ttr-2 on passthru and focused (so it reads as not enabled); ttr-1 on
    the arrows set moves on Up, and nothing is sent to ttr-2."""
    svc, _ = _two_ttr_toons(monkeypatch, tmp_path, "ttr-2")
    _passthru(svc, [False, True, False, False])
    sends = _capture_sends(svc)
    svc._ttr_grabs_active = False                 # no grabs while it is focused
    press_logical(svc, "Up", [True, False], [0, 1])
    assert ("keydown", "ttr-1", "Up") in sends
    assert not any(w == "ttr-2" for (_, w, _) in sends)


def test_from_another_window_nothing_reaches_a_passthru_toon(monkeypatch, tmp_path):
    svc, _ = _two_ttr_toons(monkeypatch, tmp_path, "ttr-1")
    _passthru(svc, [False, True, False, False])
    sends = _capture_sends(svc)
    press_logical(svc, "w", [True, False], [0, 1])    # ttr-2's keys
    assert not any(w == "ttr-2" for (_, w, _) in sends)


def test_a_keyset_toon_focused_is_routed_as_before(monkeypatch, tmp_path):
    svc, _ = _make_service(monkeypatch, tmp_path, active_wid="ttr-1",
                           windows=["ttr-1", "ttr-2"],
                           games={"ttr-1": "ttr", "ttr-2": "ttr"},
                           assignments=[0, 0], settings={STRICT_TTR_SEPARATION: True})
    _passthru(svc, [False, True, False, False])
    fg = _FakeGrabber(on_grabs_changed=svc._on_grabs_changed)
    svc._key_grabber = fg
    svc._on_active_window_changed_for_grabber("ttr-1")
    assert ("install", "arrows") in fg.calls and svc._ttr_grabs_active is True
    assert svc._should_consume_grabbed_key("Up") is True


def test_a_corporate_clash_toon_on_passthru_is_not_grabbed_either(monkeypatch, tmp_path):
    svc, _ = _make_service(monkeypatch, tmp_path, active_wid="cc-1",
                           windows=["cc-1"], games={"cc-1": "cc"}, assignments=[0])
    _passthru(svc, [True, False, False, False])
    fg = _FakeGrabber(on_grabs_changed=svc._on_grabs_changed)
    svc._key_grabber = fg
    svc._on_active_window_changed_for_grabber("cc-1")
    assert fg.calls[-1] == ("uninstall",)
    assert svc._should_consume_grabbed_key("w") is False


def test_going_on_passthru_while_focused_releases_then_ungrabs(monkeypatch, tmp_path):
    """The focus does not move when the strip's keyset is clicked: the grabs
    come off at once, after every held key was released."""
    svc, _ = _two_ttr_toons(monkeypatch, tmp_path, "ttr-2")
    box = _passthru(svc, [False, False, False, False])
    fg = _FakeGrabber(on_grabs_changed=svc._on_grabs_changed)
    svc._key_grabber = fg
    svc._on_active_window_changed_for_grabber("ttr-2")
    assert fg.calls[-1][0] == "install"
    order = []
    monkeypatch.setattr(svc, "release_all_keys", lambda: order.append("release"))

    def change():
        order.append("change")
        box["flags"] = [False, True, False, False]

    svc.reroute_after(change)
    assert order == ["release", "change"]
    assert fg.calls[-1] == ("uninstall",) and svc._ttr_grabs_active is False
    calls = len(fg.calls)
    svc.recheck_focused()                         # the same answer: no churn
    assert len(fg.calls) == calls
    svc.reroute_after(lambda: box.update(flags=[False] * 4))     # back on a keyset
    assert fg.calls[-1][0] == "install" and svc._ttr_grabs_active is True


def test_with_no_passthru_hook_nothing_changes(monkeypatch, tmp_path):
    svc, _ = _two_ttr_toons(monkeypatch, tmp_path, "ttr-2")
    assert svc.get_passthru is None
    assert svc._passthru_for(1) is False and svc._passthru_window("ttr-2") is False
