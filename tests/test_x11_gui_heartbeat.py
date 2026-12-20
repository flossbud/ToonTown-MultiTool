"""A responsive input worker must not keep the keyboard for an unresponsive GUI."""
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

pytest.importorskip("Xlib")
from Xlib import X

from services.input_service import InputService
from utils.x11_movement_grabber import MovementKeyGrabber


def movement():
    g = MovementKeyGrabber()
    g._display = MagicMock()
    g._root = g._display.screen().root
    g._root.grab_keyboard.return_value = X.GrabSuccess
    g._display.keysym_to_keycode.return_value = 42
    g._beat = SimpleNamespace(epoch=None)
    return g


def run(g):
    g._check_heartbeat()
    g._drain_actions()
    g._retry_refused_grab()


@pytest.mark.parametrize("active", [True, False])
def test_requires_beat_and_fresh_decision_after_loss(active, capsys):
    g = movement()
    g.install_grabs("wasd", route_all=active)
    run(g)
    assert not g._root.grab_keyboard.called and not g._root.grab_key.called
    g._beat.epoch = 10.
    g.authorized_epoch = 10.
    run(g)
    assert not g._root.grab_keyboard.called and not g._root.grab_key.called
    g.install_grabs("wasd", route_all=active)
    run(g)
    assert g._keyboard_grabbed or g._grabbed
    g.install_grabs("wasd", route_all=active)  # worker has not read this one yet
    g._display.reset_mock()
    g._beat.epoch = None
    run(g)
    run(g)
    assert not g.withholds_now("Up")
    assert not g._keyboard_grabbed and not g._grabbed
    assert not g._root.grab_keyboard.called and not g._root.grab_key.called
    g._display.ungrab_keyboard.assert_called_once()
    assert bool(g._root.ungrab_key.called) == (not active)
    assert g._display.method_calls[-1][0] == "flush"
    assert "sync" not in [c[0] for c in g._display.method_calls]
    assert capsys.readouterr().out.count(
        "[Input] GUI heartbeat lost for 2 s, X11 keyboard released") == 1
    g.install_grabs("wasd", route_all=active)
    g._beat.epoch = 20.
    run(g)
    g.install_grabs("wasd", route_all=active)  # no fresh focus decision yet
    run(g)
    assert not g._keyboard_grabbed and not g._grabbed
    g.authorized_epoch = 20.
    g.install_grabs("wasd", route_all=active)
    run(g)
    assert g._keyboard_grabbed or g._grabbed
    assert capsys.readouterr().out.count("GUI heartbeat restored") == 1


def test_worker_missing_the_entire_pause_cancels_retry():
    g = movement()
    g.authorized_epoch = g._beat.epoch = 1.
    g._root.grab_keyboard.return_value = X.AlreadyGrabbed
    g.install_grabs("wasd", route_all=True)
    run(g)
    assert g._grab_refused_since is not None
    g._beat.epoch = 5.
    g._grab_retry_at = 0.
    run(g)
    assert g._grab_refused_since is None
    g._root.grab_keyboard.assert_called_once()


def test_recovery_rechecks_even_an_unchanged_decision_after_focus_poll():
    g = movement()
    g._beat.epoch = 10.
    svc = MagicMock()
    svc._key_grabber = g
    wm = svc.window_manager
    wm.focus_read_since.return_value = False
    InputService._on_x11_heartbeat(svc, 10.)
    assert not svc._apply_routing.called
    wm.focus_read_since.return_value = True
    wm.get_active_window.return_value = "4359"
    svc._routing_decision.return_value = svc._routing
    InputService._on_x11_heartbeat(svc, 10.)
    InputService._on_x11_heartbeat(svc, 10.)
    svc._routing_decision.assert_called_once_with("4359")
    svc._apply_routing.assert_called_once()
    assert g.authorized_epoch == 10.


def test_hotkeys_release_and_do_not_arm_pairs_without_a_live_beat(capsys):
    from tests.test_global_hotkeys_x11 import _bare_provider
    hot = _bare_provider()
    hot._display.flush = MagicMock()
    hot._display.ungrab_keyboard = MagicMock()
    hot._beat = SimpleNamespace(epoch=None)
    hot._live_epoch = None
    hot._bindings = {"a.pair": "ctrl+1+h"}
    hot._check_heartbeat()
    assert not hot._root.grabs
    hot._beat.epoch = 10.
    hot._check_heartbeat()
    assert hot._grab_sync
    hot._beat.epoch = None
    hot._check_heartbeat()
    assert not hot._grabbed and not hot._grab_sync
    hot._display.flush.assert_called_once()
    hot._check_heartbeat()
    assert capsys.readouterr().out.count("GUI heartbeat lost for 2 s, X11 hotkeys released") == 1
    n = len(hot._root.grabs)
    hot._apply_compiled({(10, 0): [("a.pair", 43)]})
    assert len(hot._root.grabs) == n


def test_beat_is_live_in_nested_dialog_and_expires_at_two_seconds(qapp):
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QDialog
    from utils.x11_heartbeat import gui_heartbeat
    beat = gui_heartbeat()
    times = []
    dialog = QDialog()
    def record(epoch):
        times.append(epoch)
        if len(times) == 3:
            dialog.accept()
    beat.tick.connect(record)
    QTimer.singleShot(3500, dialog.reject)
    try:
        assert dialog.exec()
        assert len(set(times)) == 1
    finally:
        beat.tick.disconnect(record)
    assert beat.epoch == times[0]


def test_epoch_changes_even_when_worker_did_not_see_the_gap(qapp):
    from utils.x11_heartbeat import Heartbeat
    now = [10.]
    beat = Heartbeat(clock=lambda: now[0])
    assert beat.epoch is None
    beat.pulse()
    now[0] += 1.
    assert beat.epoch == 10.
    now[0] += 1.
    assert beat.epoch is None
    beat.pulse()
    assert beat.epoch == 12.


def test_startup_waits_quietly_for_the_first_beat_and_focus_decision(capsys):
    g = movement()
    for _ in range(3):
        g.install_grabs("wasd", route_all=True)
        run(g)
    g._beat.epoch = 10.
    g.install_grabs("wasd", route_all=True)  # still waiting on the focus poll
    run(g)
    assert not g._root.grab_keyboard.called
    assert "X11 grab not taken" not in capsys.readouterr().out
    g.authorized_epoch = 10.
    g.install_grabs("wasd", route_all=True)
    run(g)
    g._root.grab_keyboard.assert_called_once()


def test_refused_install_is_reported_once_until_a_fresh_decision(capsys):
    g = movement()
    g.authorized_epoch = g._beat.epoch = 10.
    g.install_grabs("wasd", route_all=True)
    run(g)
    g._beat.epoch = None
    for _ in range(3):
        g.install_grabs("wasd", route_all=True)
        run(g)
    g._beat.epoch = 20.
    for _ in range(3):
        g.install_grabs("wasd", route_all=True)
        run(g)
    lines = capsys.readouterr().out
    assert lines.count("X11 keyboard released") == 1
    assert lines.count("X11 grab not taken, no live GUI heartbeat") == 1
    assert lines.count("X11 grab not taken, waiting for a fresh focus decision") == 1


def test_loss_without_a_grab_does_not_claim_a_release(capsys):
    g = movement()
    g._beat.epoch = 1.
    run(g)
    g._beat.epoch = None
    run(g)
    run(g)
    lines = capsys.readouterr().out
    assert lines.count("GUI heartbeat lost") == 1
    assert "released" not in lines


def test_only_a_real_grant_consumes_the_latest_recovery():
    g = movement()
    delivered = []

    def changed(_):
        if g.takes_the_keyboard():
            delivered.append(g.take_recovery_epoch())

    g._on_grabs_changed = changed
    for epoch, active, status in [
            (1., True, X.GrabSuccess),     # initial install
            (4., True, X.AlreadyGrabbed),
            (7., False, X.GrabSuccess),    # second gap, passive grab
            (7., True, X.AlreadyGrabbed),
            (7., True, X.GrabSuccess),
            (7., True, X.GrabSuccess),
            (10., True, X.GrabSuccess)]:
        g._root.grab_keyboard.return_value = status
        g.authorized_epoch = g._beat.epoch = epoch
        g.install_grabs("wasd", route_all=active)
        run(g)
    assert delivered == [None, 7., None, 10.]


def test_both_workers_release_on_private_xvfb_while_hold_lock_is_stuck():
    import shutil
    import subprocess
    import sys

    if not shutil.which("xvfb-run") or not shutil.which("xauth"):
        pytest.skip("private Xvfb unavailable")
    subprocess.run(["xvfb-run", "-a", sys.executable, "-c",
                    "from tests.test_x11_gui_heartbeat import _stale_with_locked_holds; "
                    "_stale_with_locked_holds()"], check=True, timeout=20)


def _stale_with_locked_holds():
    """Only on a private display. No GUI beats after the initial grant."""
    import threading
    import time
    from services import global_hotkeys
    from tests.test_input_service_instant_action import _svc
    from utils import x11_movement_grabber
    from utils.x11_display import open_display
    from utils.x11_heartbeat import Heartbeat

    def wait(predicate, deadline):
        while not predicate():
            assert time.monotonic() < deadline
            time.sleep(.01)

    beat = Heartbeat()
    hot = global_hotkeys.X11GlobalHotkeys()
    grabber = MovementKeyGrabber()
    probe = open_display()
    root = probe.screen().root

    def keyboard():
        return root.grab_keyboard(False, X.GrabModeAsync, X.GrabModeAsync, X.CurrentTime)

    with pytest.MonkeyPatch.context() as patch:
        svc, _, _ = _svc(patch)
        svc._key_grabber = grabber
        svc._intended_ttr_strict = True
        patch.setattr(global_hotkeys, "gui_heartbeat", lambda: beat)
        patch.setattr(x11_movement_grabber, "gui_heartbeat", lambda: beat)
        locked, resume = threading.Event(), threading.Event()

        def block():
            with svc._hold_lock:
                locked.set()
                resume.wait(8)

        blocker = threading.Thread(target=block)
        blocker.start()
        try:
            assert locked.wait(2)
            beat.pulse()
            assert hot.start()
            hot.apply_bindings({"test.pair": "ctrl+1+h"})
            assert grabber.prepare(None, lambda _: True, on_grabs_changed=svc._on_grabs_changed)
            grabber.install_grabs("wasd", route_all=True)
            wait(lambda: svc._ttr_grabs_active and hot._grab_sync, time.monotonic() + 1.5)
            code, mask = next(iter(hot._grab_sync))
            assert keyboard() == X.AlreadyGrabbed

            def passive():
                refused = []
                root.grab_key(code, mask, False, X.GrabModeAsync, X.GrabModeSync,
                              onerror=lambda *args: refused.append(True) or True)
                probe.sync()
                return not refused

            assert not passive()
            beat.pulse()
            start = time.monotonic()
            wait(lambda: keyboard() == X.GrabSuccess, start + 2.5)
            keyboard_ms = (time.monotonic() - start) * 1000
            wait(passive, start + 2.5)
            hotkey_ms = (time.monotonic() - start) * 1000
            assert min(keyboard_ms, hotkey_ms) >= 1950 and blocker.is_alive()
            print(f"Independent grants after {keyboard_ms:.1f} ms (keyboard) and "
                  f"{hotkey_ms:.1f} ms (hotkey) with the hold lock still held")
        finally:
            resume.set()
            blocker.join(2)
            hot.stop()
            grabber.stop()
            probe.close()
