"""Held keys and hook decisions when routing stops or a text field gets focus."""
import sys
import threading
from types import SimpleNamespace

import pytest

from tests.test_hotkey_manager_darwin import FakeQuartz, _event
from tests.test_win32_bound_key_delivery import WM_KEYDOWN, WM_KEYUP, _Rig


class Keyboard(_Rig):
    """Real hook callbacks and router, with a step between router passes."""

    def __init__(self, monkeypatch, tmp_path, platform):
        super().__init__(monkeypatch, tmp_path, setup=lambda km: None,
                         assignments=[0, 0], active="t1")
        monkeypatch.setattr(sys, "platform", platform)
        self.svc._text_focus = SimpleNamespace(active=False)
        self.hk._win_foreground_elsewhere = lambda: False
        self.hk._clock = lambda: 1.0
        self.quartz = FakeQuartz()
        self.hk._quartz_for_intercept = lambda: self.quartz
        self.hk.listener._handle_message = lambda _, kind, *_args: self.callback(
            kind == self.quartz.kCGEventKeyDown)
        self.hk._wrap_darwin_messages(self.hk.listener)
        self.finished = threading.Event()
        self.resume = threading.Event()
        self.svc._pass_finished = self.pause

    def pause(self):
        self.finished.set()
        self.resume.wait()
        self.resume.clear()

    def step(self):
        self.finished.clear()
        self.resume.set()
        assert self.finished.wait(5)
        assert self.q.empty()

    def typing(self, active):
        self.hk.overlay_typing = active
        self.svc.set_routing_suspended(active)
        self.svc._text_focus.active = active

    def callback(self, down):
        callback = self.hk.on_global_key_press if down else self.hk.on_global_key_release
        callback(SimpleNamespace(name="up", char=None))

    def withheld(self, down, repeat=False):
        if sys.platform == "win32":
            if self._hook(WM_KEYDOWN if down else WM_KEYUP, "Up"):
                return True
            self.callback(down)
            return False
        kind = self.quartz.kCGEventKeyDown if down else self.quartz.kCGEventKeyUp
        event = _event(keycode=0x7E, target_pid=101, autorepeat=int(repeat))
        self.hk.listener._handle_message(None, kind, event, None, False)
        result = self.hk._darwin_intercept(kind, event)
        assert result is None or result is event
        return result is None

    def assert_released(self):
        assert not self.hk._win_held
        assert not self.hk._suppressed_down
        assert len(self.svc.holds) == 0
        assert not self.svc._press_marks
        assert not self.svc._press_focus


@pytest.fixture(params=["win32", "darwin"])
def keyboard(request, monkeypatch, tmp_path):
    k = Keyboard(monkeypatch, tmp_path, request.param)
    k.svc.running = True
    thread = threading.Thread(target=k.svc.run, daemon=True)
    thread.start()
    try:
        assert k.finished.wait(5)
        yield k
    finally:
        k.svc.running = False
        k.resume.set()
        thread.join(5)
        assert not thread.is_alive()


def test_release_in_chat_after_withheld_press(keyboard):
    k = keyboard
    assert k.withheld(True)
    k.step()
    downs = [("keydown", w, "Up") for w in k.windows]
    assert sorted(k.sent) == downs
    k.typing(True)
    drained = downs + [("keyup", w, "Up") for w in k.windows]
    assert sorted(k.sent) == drained
    assert k.withheld(False)
    k.step()
    k.typing(False)
    k.step()
    assert sorted(k.sent) == drained
    k.assert_released()


def test_text_focus_drain_keeps_native_press_without_hold(keyboard):
    k = keyboard
    assert k.withheld(True)
    k.step()
    k.svc._press_marks["Left"] = False
    k.svc._press_focus["Left"] = "t1"
    k.svc._text_focus.active = True
    k.step()
    assert len(k.svc.holds) == 0
    assert k.svc._press_marks == {"Left": False}
    assert k.svc._press_focus == {"Left": "t1"}
    assert sorted(k.sent) == [(action, w, "Up") for action in ("keydown", "keyup")
                              for w in k.windows]


def test_suspension_before_physical_release_or_listener_stop(keyboard):
    k = keyboard
    assert k.withheld(True)
    k.step()
    k.svc.set_routing_suspended(True)
    assert not k.svc._press_marks and not k.svc._press_focus
    k.svc.set_routing_suspended(False)
    assert k.withheld(True, repeat=True)
    k.step()
    assert k.withheld(False)
    k.step()
    k.assert_released()
    assert sorted(k.sent) == [(action, w, "Up") for action in ("keydown", "keyup")
                              for w in k.windows]


def test_kind_drain_retires_only_released_entries(monkeypatch, tmp_path):
    from utils.held_key_registry import HoldKind

    k = Keyboard(monkeypatch, tmp_path, "win32")
    svc = k.svc
    for key, kind in (("Up", HoldKind.MOVEMENT), ("Delete", HoldKind.ACTION)):
        svc.holds.acquire(key, kind, 1.0)
        svc._press_marks[key] = True
        svc._press_focus[key] = "t1"
    svc._drain_kind(HoldKind.ACTION, [True, True], [0, 0])
    assert svc._press_marks == {"Up": True}
    assert svc._press_focus == {"Up": "t1"}
    assert svc.holds.contains("Up") and not svc.holds.contains("Delete")
