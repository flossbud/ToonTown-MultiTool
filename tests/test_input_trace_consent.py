"""A macOS environment request cannot stand in for the player's choice."""
import importlib
import sys
from pathlib import Path

import pytest
from PySide6 import QtWidgets
from PySide6.QtCore import Qt

from services import hotkey_manager, input_service
from utils import input_trace, x11_movement_grabber


@pytest.fixture
def request_trace(tmp_path, monkeypatch):
    monkeypatch.setenv("TTMT_CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("TTMT_INPUT_TRACE", "1")
    monkeypatch.delenv("TTMT_INPUT_TRACE_FILE", raising=False)
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(sys, "argv", ["main.py"])
    choices = []
    dialogs = []

    class Dialog:
        ButtonRole = QtWidgets.QMessageBox.ButtonRole

        def __init__(self):
            dialogs.append(self)
            self.buttons = {}

        def setWindowTitle(self, title):
            self.title = title

        def setTextFormat(self, fmt):
            self.fmt = fmt

        def setText(self, text):
            self.text = text

        def addButton(self, label, role):
            self.buttons[label] = object()
            return self.buttons[label]

        def setDefaultButton(self, button):
            self.default = button

        def setEscapeButton(self, button):
            self.escape = button

        def exec(self):
            answer = choices.pop()
            if answer == "error":
                raise RuntimeError("dialog unavailable")
            self.clicked = self.buttons.get(answer)

        def clickedButton(self):
            return self.clicked

    monkeypatch.setattr(QtWidgets, "QMessageBox", Dialog)
    yield dialogs, choices, tmp_path / "input-trace.log"
    monkeypatch.undo()
    importlib.reload(input_trace)


@pytest.mark.parametrize("answer", ["Keep it off", "close", "error", "Turn it on"])
def test_only_an_explicit_yes_enables_this_run(request_trace, capsys, answer):
    dialogs, choices, target = request_trace
    choices.append(answer)
    t = importlib.reload(input_trace)
    assert t.REQUESTED and not t.ENABLED and not t.IGNORED
    t.trace("start", "before")
    assert not target.exists()
    t.confirm_on_start()
    t.confirm_on_start()
    assert len(dialogs) == 1
    dialog = dialogs[0]
    assert dialog.title == "Key trace"
    assert dialog.fmt == Qt.TextFormat.PlainText
    assert dialog.text == ("A key trace was requested for this run. It can record the names of keys "
                           "MultiTool sends to your games, including keys typed "
                           f"in game chat. It writes to {t.path()}. Turn it on?")
    assert set(dialog.buttons) == {"Keep it off", "Turn it on"}
    assert dialog.default is dialog.escape is dialog.buttons["Keep it off"]
    yes = answer == "Turn it on"
    assert t.ENABLED is yes
    # The listeners were imported before QApplication could ask.
    for module in (hotkey_manager, input_service, x11_movement_grabber):
        assert module.input_trace.ENABLED is yes
    t.trace("send", "after")
    assert target.exists() is yes
    if yes:
        assert "after" in target.read_text() and "before" not in target.read_text()
    out = capsys.readouterr().out
    assert out.count("[Input] key trace requested by the environment, not turned on") == int(not yes)


@pytest.mark.parametrize("platform", ["darwin", "win32", "linux"])
@pytest.mark.parametrize("mode", ["--self-check", "--self-check-web", "--self-check-keyring"])
def test_self_checks_never_trace_or_ask(request_trace, monkeypatch, platform, mode):
    dialogs, _, target = request_trace
    monkeypatch.setattr(sys, "platform", platform)
    sys.argv.append(mode)
    t = importlib.reload(input_trace)
    assert not t.ENABLED
    t.confirm_on_start()
    t.trace("test", "private")
    assert not dialogs and not target.exists()


def test_no_request_no_prompt(request_trace, monkeypatch):
    dialogs, _, _ = request_trace
    monkeypatch.delenv("TTMT_INPUT_TRACE")
    t = importlib.reload(input_trace)
    t.confirm_on_start()
    assert not dialogs and not t.ENABLED


def test_start_asks_after_qt_and_before_the_stamp():
    src = (Path(__file__).resolve().parents[1] / "main.py").read_text(encoding="utf-8")
    assert (src.rindex("app = QApplication(sys.argv[:1])") < src.index("_input_trace.confirm_on_start()")
            < src.index("print(_input_trace.on_line())"))


@pytest.mark.parametrize("platform", ["darwin", "win32", "linux"])
@pytest.mark.parametrize("value", ["0", "false", "OFF", " No ", "", "  "])
def test_a_negative_request_is_the_same_as_unset(request_trace, monkeypatch, value, platform):
    dialogs, _, target = request_trace
    monkeypatch.setattr(sys, "platform", platform)
    monkeypatch.setenv("TTMT_INPUT_TRACE", value)
    t = importlib.reload(input_trace)
    assert not t.REQUESTED and not t.IGNORED and not t.ENABLED
    t.confirm_on_start()
    t.trace("test", "disabled")
    assert not dialogs and not target.exists()
