"""A window is not a Corporate Clash toon for its title alone (security audit
area 3, finding 4).

On X11 a Clash window is found by a title that starts with "Corporate
Clash"; the program behind it is then checked. In the Flatpak build that
check cannot be made (the host's /proc is out of reach) and the window was
taken anyway (the auditor's proof 6): a browser on the game's site or a file
manager in a folder of that name got a seat, keep-alive and mirrored keys.
Now, when the program cannot be read, the window's class must be a Wine or
Proton program's as well. Wine 10 gave a program copied to CorporateClash.exe
the class ("corporateclash.exe", "corporateclash.exe").
"""
from __future__ import annotations

import pytest

from services import window_manager as wm_mod
from utils import x11_discovery
from utils.game_registry import GameRegistry

CLASSES = {
    "1": ("navigator", "firefox"),                       # "Corporate Clash - Mozilla Firefox"
    "2": ("dolphin", "dolphin"),                         # "Corporate Clash — Dolphin"
    "3": ("corporateclash.exe", "corporateclash.exe"),   # the game under Wine
    "4": ("steam_app_3555655912", "steam_app_3555655912"),  # the game under Proton
    "5": ("toontown rewritten", "toontown rewritten"),   # TTR: found by its class
    "6": (),                                             # no class at all
}


@pytest.fixture
def scan(monkeypatch):
    def run(confirmed):
        monkeypatch.setattr(wm_mod.sys, "platform", "linux")
        monkeypatch.setattr(x11_discovery, "find_game_windows", lambda: [
            ("1", "cc"), ("2", "cc"), ("3", "cc"), ("4", "cc"), ("5", "ttr"), ("6", "cc")])
        monkeypatch.setattr(GameRegistry, "_x11_class_tokens",
                            staticmethod(lambda wid: CLASSES[wid]), raising=False)

        def classify(wid):
            if confirmed:
                return ("ttr" if wid == "5" else "cc"), True
            return None, False               # the Flatpak: the program cannot be read

        # The instance the scan uses (another test may have left an attribute on it).
        monkeypatch.setattr(GameRegistry.instance(), "classify_window_for_filtering", classify)
        return wm_mod.find_game_window_candidates()[0]

    return run


def test_without_the_program_a_title_alone_is_not_a_clash_window(scan):
    assert scan(confirmed=False) == ["3", "4", "5"]


def test_a_program_read_as_the_game_is_taken_whatever_its_class(scan):
    assert scan(confirmed=True) == ["1", "2", "3", "4", "5", "6"]


def test_the_class_check_itself(monkeypatch):
    for wid, want in [("1", False), ("2", False), ("3", True), ("4", True), ("6", False)]:
        monkeypatch.setattr(GameRegistry, "_x11_class_tokens",
                            staticmethod(lambda w, _c=CLASSES[wid]: _c))
        assert GameRegistry.x11_class_is_cc_program(wid) is want, wid
