"""A game the app ends itself (the card's Quit, a relaunch) is a stop, not a
crash, whatever its exit code. On Windows Popen.kill() ends the process
with code 1, and the card went to "Failed: code 1" beside the "has left the
game" toast (the stand-in check's case L on Windows, "signs in").

Run: TTMT_NO_VENV_REEXEC=1 pytest tests/test_launch_stop_exit_code.py -v
"""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from PySide6.QtWidgets import QApplication

from services.cc_launcher import CCLauncher
from services.ttr_launcher import TTRLauncher
from services.ttr_login_service import LoginState
from tabs.launch_tab import LaunchTab


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def _tab(qapp):
    meta = SimpleNamespace(id="a", game="ttr", label="a", username="a", password="pw",
                           launcher_token="")
    cred = MagicMock()
    cred.keyring_available = True
    cred.keyring_probe_pending = False
    cred.get_accounts_metadata.return_value = [meta]
    cred.get_account.side_effect = lambda gi: [meta][gi]
    sm = MagicMock()
    sm.get.return_value = None
    tab = LaunchTab(cred_manager=cred, settings_manager=sm)
    tab._build_ui()
    return tab


class _Running:
    """A game process that runs until killed, then exits with `code`."""

    def __init__(self, code):
        self.code, self.done = code, False

    def poll(self):
        return self.code if self.done else None

    def kill(self):
        self.done = True


def test_a_game_the_app_killed_on_windows_leaves_the_card_idle(qapp):
    tab = _tab(qapp)
    slot = tab._slots["ttr"]["a"]
    launcher = TTRLauncher()
    launcher._game_process = _Running(1)
    slot.launcher = launcher
    slot.state = LoginState.RUNNING
    launcher.kill()
    tab._on_game_exited("ttr", "a", launcher, 1, "")
    assert slot.state == LoginState.IDLE


def test_a_game_that_exits_with_1_by_itself_still_fails_the_card(qapp):
    tab = _tab(qapp)
    slot = tab._slots["ttr"]["a"]
    launcher = TTRLauncher()
    launcher._game_process = _Running(1)
    slot.launcher = launcher
    slot.state = LoginState.RUNNING
    tab._on_game_exited("ttr", "a", launcher, 1, "boom")
    assert slot.state == LoginState.FAILED


@pytest.mark.parametrize("make", [TTRLauncher, CCLauncher])
def test_kill_marks_the_stop_and_only_a_running_game(qapp, make):
    launcher = make()
    assert launcher.stopped_by_request() is False
    launcher.kill()                                  # nothing running: nothing asked
    assert launcher.stopped_by_request() is False
    launcher._game_process = _Running(1)
    launcher.kill()
    assert launcher.stopped_by_request() is True


def test_a_new_launch_forgets_the_last_stop(service_job, qapp, tmp_path):
    launcher = service_job(TTRLauncher)
    launcher._game_process = _Running(1)
    launcher.kill()
    failed = []
    launcher.launch_failed.connect(failed.append)
    launcher.launch("127.0.0.1:9", "cookie", str(tmp_path))     # no engine there
    assert failed and launcher.stopped_by_request() is False
