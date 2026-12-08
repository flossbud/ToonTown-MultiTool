"""A strip size nobody chose follows the screen (G3b).

Small on a primary screen under 1000 logical pixels high (a 13" MacBook is
1470 x 956), Medium otherwise. float_strip_size was written as "medium" on
any save, so float_strip_size_chosen tells a choice from that default: set
by a pick in Settings > Float strips (tests/test_toon_settings.py) and by a
drag of a strip's corner (here). One pure rule in settings_keys, read by the
strips controller and the Settings row.
"""
import json
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("TTMT_NO_VENV_REEXEC", "1")

import pytest
from PySide6.QtGui import QGuiApplication

from tests.test_strips_controller import Settings, rig, settle  # noqa: F401  (fixtures)
from utils import settings_keys as sk
from utils import ui_scale
from utils.strips import controller as controller_mod


# -- the rule ------------------------------------------------------------------

@pytest.mark.parametrize("height,size", [
    (956, "small"), (999.5, "small"), (768, "small"),
    (1000, "medium"), (1080, "medium"), (1440, "medium"),
    (None, "medium"), (0, "medium"), (-5, "medium"), (float("nan"), "medium"),
    ("956", "medium"), (True, "medium"),
])
def test_the_screen_decides_small_under_1000_high(height, size):
    assert sk.float_strip_size_for_screen(height) == size


def test_unset_or_a_stored_medium_on_a_small_screen_is_small():
    assert sk.float_strip_size_in_use(None, None, None, 956) == "small"
    assert sk.float_strip_size_in_use("medium", None, None, 956) == "small"
    assert sk.float_strip_size_in_use("medium", False, None, 956) == "small"
    assert sk.float_strip_size_in_use("not a size", False, None, 956) == "small"
    assert sk.float_strip_size_in_use("medium", False, None, 1080) == "medium"
    assert sk.float_strip_size_in_use("medium", False, None, 1000) == "medium"


def test_a_chosen_size_stays_whatever_the_screen():
    assert sk.float_strip_size_in_use("medium", True, None, 956) == "medium"
    assert sk.float_strip_size_in_use("small", True, None, 1080) == "small"
    assert sk.float_strip_size_in_use("large", True, None, 956) == "large"
    assert sk.float_strip_size_in_use("not a size", True, None, 956) == "medium"


def test_a_stored_dragged_size_counts_as_chosen():
    assert sk.float_strip_size_in_use("medium", False, 1.3, 956) == "medium"
    assert sk.float_strip_size_in_use("medium", None, 0.9, 956) == "medium"
    assert sk.float_strip_size_in_use("medium", None, "junk", 956) == "small"


def test_a_stored_small_or_large_was_a_players_choice():
    """The default was always Medium, so only a player stored the others."""
    assert sk.float_strip_size_in_use("large", None, None, 956) == "large"
    assert sk.float_strip_size_in_use("small", None, None, 1080) == "small"
    assert sk.float_strip_size_is_chosen("large", None, None)
    assert not sk.float_strip_size_is_chosen("medium", None, None)
    assert not sk.float_strip_size_is_chosen("medium", "yes", None)   # only a true True


def test_a_fresh_settings_file_says_no_size_was_chosen(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("TTMT_CONFIG_DIR", str(tmp_path / "cfg"))
    from utils.settings_manager import SettingsManager
    sm = SettingsManager()
    assert sm.get(sk.FLOAT_STRIP_SIZE_CHOSEN) is False
    sm.set("theme", "dark")                                        # any save
    with open(sm.settings_path) as f:
        stored = json.load(f)
    assert stored[sk.FLOAT_STRIP_SIZE] == "medium"                 # written, but...
    assert stored[sk.FLOAT_STRIP_SIZE_CHOSEN] is False             # ...not chosen


# -- the screen's height -------------------------------------------------------

def test_the_height_is_the_systems_not_the_scaled_apps(qapp):
    """The app shrinks itself with QT_SCALE_FACTOR on a small screen, which
    makes Qt's screen taller by 1 / scale: multiplied back."""
    height = QGuiApplication.primaryScreen().geometry().height()
    assert ui_scale.primary_screen_logical_height({}) == height
    assert ui_scale.primary_screen_logical_height(
        {ui_scale.ENV_ACTIVE: "0.8"}) == pytest.approx(height * 0.8)
    assert ui_scale.primary_screen_logical_height({ui_scale.ENV_ACTIVE: "junk"}) == height
    assert ui_scale.primary_screen_logical_height(
        {"QT_SCALE_FACTOR": "1.25"}) == pytest.approx(height * 1.25)   # the user's own
    assert ui_scale.primary_screen_logical_height(
        {ui_scale.ENV_ACTIVE: "0.8", "QT_SCALE_FACTOR": "0.8"}) == pytest.approx(height * 0.8)


# -- the strips ----------------------------------------------------------------

@pytest.fixture
def screen(monkeypatch):
    """Pins the primary screen's logical height the rule goes by."""
    def pin(height):
        monkeypatch.setattr(ui_scale, "primary_screen_logical_height",
                            lambda environ=None: height)
    pin(1080)
    return pin


def _scales(controller):
    return {s.strip.scale() for s in controller.follower.surfaces().values()}


def test_a_stored_medium_nobody_chose_is_small_on_a_small_screen(rig, screen):
    screen(956)
    settings = Settings(**{sk.FLOAT_STRIP_SIZE: "medium"})        # an old save's default
    _session, controller, _rects = rig(settings=settings, size=None)
    assert controller.follower.size() == "small" and _scales(controller) == {1.0}
    assert settings.values == {sk.FLOAT_STRIP_SIZE: "medium"}      # the file is left alone
    # Medium picked in Settings: the stored size does not change, the mark does.
    settings.set(sk.FLOAT_STRIP_SIZE, "medium")
    settings.set(sk.FLOAT_STRIP_SIZE_CHOSEN, True)
    settle()
    assert controller.follower.size() == "medium" and _scales(controller) == {1.25}


def test_a_chosen_medium_stays_medium_on_a_small_screen(rig, screen):
    screen(956)
    settings = Settings(**{sk.FLOAT_STRIP_SIZE: "medium", sk.FLOAT_STRIP_SIZE_CHOSEN: True})
    _session, controller, _rects = rig(settings=settings, size=None)
    assert controller.follower.size() == "medium" and _scales(controller) == {1.25}


def test_a_stored_dragged_size_stays(rig, screen):
    screen(956)
    settings = Settings(**{sk.FLOAT_STRIP_SIZE: "medium", sk.FLOAT_STRIP_SIZE_CUSTOM: 1.4})
    _session, controller, _rects = rig(settings=settings, size=None)
    assert controller.follower.size() == "medium" and _scales(controller) == {1.4}


def test_another_primary_screen_moves_a_size_nobody_chose(rig, screen, qapp):
    screen(956)
    settings = Settings()
    _session, controller, _rects = rig(settings=settings, size=None)
    assert controller.follower.size() == "small"
    screen(1440)                                                   # a monitor plugged in
    qapp.primaryScreenChanged.emit(qapp.primaryScreen())
    settle()
    assert controller.follower.size() == "medium" and _scales(controller) == {1.25}
    settings.set(sk.FLOAT_STRIP_SIZE, "small")                     # then a choice...
    settings.set(sk.FLOAT_STRIP_SIZE_CHOSEN, True)
    settle()
    screen(1080)
    qapp.primaryScreenChanged.emit(qapp.primaryScreen())           # ...stays put
    settle()
    assert controller.follower.size() == "small"


def test_a_corner_drag_is_a_choice_and_its_reset_returns_to_the_size_in_use(rig, screen):
    screen(956)
    settings = Settings(**{sk.FLOAT_STRIP_SIZE: "medium"})
    _session, controller, _rects = rig(settings=settings, size=None)
    surface = controller.follower.surface("101")
    surface.resized_by_player.emit(1.4)                            # let go of the corner
    settle()
    assert settings.values[sk.FLOAT_STRIP_SIZE_CHOSEN] is True
    assert settings.values[sk.FLOAT_STRIP_SIZE] == "small"         # the size that was in use
    assert settings.values[sk.FLOAT_STRIP_SIZE_CUSTOM] == 1.4
    assert _scales(controller) == {1.4}
    surface.size_reset_requested.emit()                            # a double-click on it
    settle()
    assert controller.follower.size() == "small" and _scales(controller) == {1.0}
    screen(1440)
    assert controller._size_from_settings() == "small"             # chosen now


def test_a_second_drag_leaves_the_chosen_size_alone(rig, screen):
    screen(1080)
    settings = Settings(**{sk.FLOAT_STRIP_SIZE: "large", sk.FLOAT_STRIP_SIZE_CHOSEN: True})
    _session, controller, _rects = rig(settings=settings, size=None)
    controller.follower.surface("101").resized_by_player.emit(1.2)
    settle()
    assert settings.values[sk.FLOAT_STRIP_SIZE] == "large"
    assert settings.values[sk.FLOAT_STRIP_SIZE_CUSTOM] == 1.2


def test_the_size_line_says_what_decided(rig, screen, capsys, monkeypatch):
    monkeypatch.setattr(controller_mod, "_size_stamped", False)
    screen(956)
    rig(settings=Settings(**{sk.FLOAT_STRIP_SIZE: "medium"}), size=None)
    out = capsys.readouterr().out
    assert "[StripSize] in use=small by the screen, 956 high (Small below 1000)" in out
    rig(settings=Settings(), size=None)
    assert "[StripSize]" not in capsys.readouterr().out             # once per process
    monkeypatch.setattr(controller_mod, "_size_stamped", False)
    rig(settings=Settings(**{sk.FLOAT_STRIP_SIZE: "large"}), size=None)
    assert "[StripSize] in use=large by the player's choice" in capsys.readouterr().out
