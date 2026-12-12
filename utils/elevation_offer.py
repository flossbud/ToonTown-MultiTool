"""Windows: a game that runs as administrator, and the one offer for it.

MultiTool starts at the level it was started at. A game started the normal
way runs at the same level, so nothing is blocked. Only a game the player
runs as administrator themselves is above an unelevated MultiTool: Windows
then drops every key MultiTool sends it and refuses to move its window
(UIPI). The input service reads that from the window's process, off the hot
path, with no send, and keeps the list of such games as a state
(InputService.elevated_games_changed / elevated_game_details): a window
connects, then reads the list once, so a game already listed when the window
is built is offered like one that comes later (the session starts the
service before the window connects).

What the player sees, the same in both windows:
- once per game window (its id and its process): a popup with TITLE and
  LINE, "Not now" and "Restart MultiTool as administrator"; for an account
  that is not an administrator (the restart would need another account's
  password and run as that account) only "OK";
- while such a game is listed: the banner (the classic window's, the
  launchpad's strip) with BANNER_TEXT and the restart key, and on that toon's
  card CARD_LINE.
A stored "don't ask again" (UIPI_ELEVATION_PROMPT_DISMISSED, from before)
still means no popup; the banner and the card line still show.
"""
from __future__ import annotations

TITLE = "This game is running as administrator"
LINE = "MultiTool can't send it keys or move its window."
BANNER_TEXT = "A game is running as administrator: MultiTool can't send it keys or move its window."
CARD_LINE = "Runs as administrator"
RESTART = "Restart MultiTool as administrator"
NOT_NOW = "Not now"
OK = "OK"


class Offers:
    """The games one window has offered the restart for, by window id and
    process id: each is offered once, whenever the window learns of it."""

    def __init__(self) -> None:
        self._done: set = set()

    def new(self, games) -> list:
        """The games in ``games`` ([{"window_id", "pid"}]) not offered yet,
        now counted as offered."""
        out = []
        for g in games or ():
            key = (str(g.get("window_id")), g.get("pid"))
            if key not in self._done:
                self._done.add(key)
                out.append(g)
        return out


def window_ids(games) -> list:
    return [str(g.get("window_id")) for g in games or ()]


def popup_wanted(settings) -> bool:
    """False when the player said "don't ask again" in an earlier version."""
    from utils.settings_keys import UIPI_ELEVATION_PROMPT_DISMISSED
    try:
        return not bool(settings.get(UIPI_ELEVATION_PROMPT_DISMISSED, False))
    except Exception:  # noqa: BLE001
        return True


def banner_shows(is_windows: bool, elevated: bool, dismissed: bool, games_above) -> bool:
    """The banner: Windows, not elevated, not dismissed, and a listed game
    reads above us now. Never on a plain start."""
    return bool(is_windows and not elevated and not dismissed and games_above)


def can_restart() -> bool:
    from utils.win32_elevation import can_restart_elevated
    return can_restart_elevated()
