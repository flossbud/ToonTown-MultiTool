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
  LINE, "Not now" and "Restart MultiTool as administrator"; only "OK" and advice
  when the account or the running installation cannot be elevated safely;
- while such a game is listed: the banner (the classic window's, the
  launchpad's strip) with BANNER_TEXT and the restart key, and on that toon's
  card CARD_LINE.
A stored "don't ask again" (UIPI_ELEVATION_PROMPT_DISMISSED, from before)
still means no popup; the banner and the card line still show.
"""
from __future__ import annotations

from queue import Empty, SimpleQueue
from threading import Event, Thread
import weakref

from utils import win32_elevation as elevation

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


def _refusal(decision):
    problem = "MultiTool can’t send it keys or move its window."
    advice = "Start the game without administrator rights"
    if decision.reason == elevation.SOURCE:
        return ("MultiTool can’t restart as administrator from source.",
                advice + ", or install MultiTool for all users in Program Files.")
    if decision.reason == elevation.NOT_AN_ADMINISTRATOR:
        return problem, advice + "."
    return problem, advice + ", or reinstall MultiTool for all users in Program Files."


def message(decision):
    return LINE if decision.eligible else " ".join(_refusal(decision))


def banner_text(decision, *, advice_first=False):
    if decision.eligible:
        return BANNER_TEXT
    context = "A game is running as administrator."
    problem, advice = _refusal(decision)
    if advice_first:
        return f"{advice} {context} {problem}"
    return f"{context} {problem} {advice}"


def _check_worker(launch, cancel, results):
    # No QWidget, Qt signal or bound window method crosses this boundary.
    # Even errors become plain data before the GUI sees them.
    try:
        answer = elevation.restart_attempt(launch=launch, cancelled=cancel.is_set)
    except Exception:
        answer = elevation.RestartDecision(False, elevation.UNVERIFIED), False
    results.put(answer)


class RestartCheck:
    """One check shared by the banner and popup, only while a game is above us.

    The GUI owns every callback and polls a plain queue. The result can
    display a button, never authorize it. Clicking runs a separate check.
    """

    def __init__(self, owner):
        from PySide6.QtCore import QTimer
        self._owner = weakref.ref(owner)
        self._window = None
        self._offered = Offers()
        self._games = []
        self._stopped = False
        self._quit = None
        self.decision = None
        self._results = SimpleQueue()
        self._cancel = None
        self._timer = QTimer(owner)
        self._timer.setInterval(40)
        self._timer.timeout.connect(self._poll)

    @property
    def busy(self):
        return self._cancel is not None

    def attach(self, window):
        self._window = weakref.ref(window)
        self._banner()

    def current(self, game):
        return not self._stopped and self.decision is not None and game in self._games

    def _banner(self):
        window = self._window() if self._window else None
        if window is not None:
            window._maybe_show_admin_notice(self._games)

    def changed(self, games):
        if self._stopped:
            return
        self._games = list(games or ())
        if not self._games:
            if self.busy:
                self._cancel.set()
            self.decision = None
            self._banner()
        elif not self.busy:
            if self.decision is None:
                self._begin(False)
            else:
                self._publish()

    def _begin(self, launch):
        refusal = elevation.immediate_refusal()
        if refusal:
            self._finish(refusal, False)
            return
        self._cancel = Event()
        self._banner()
        try:
            Thread(target=_check_worker, args=(launch, self._cancel, self._results),
                   daemon=True, name="install-check").start()
        except RuntimeError:
            self._finish(elevation.RestartDecision(False, elevation.UNVERIFIED), False)
            return
        self._timer.start()

    def _poll(self):
        try:
            decision, started = self._results.get_nowait()
        except Empty:
            return
        self._timer.stop()
        self._finish(decision, started)

    def _finish(self, decision, started):
        cancelled = self.busy and self._cancel.is_set()
        self._cancel = None
        quit_app, self._quit = self._quit, None
        if self._stopped:
            return
        if cancelled and not started:
            self.changed(self._games)
            return
        line = decision.stamp()
        print(line)
        window = self._window() if self._window else None
        log = getattr(window, "debug_tab", None)
        if log is not None and log.logging_enabled:
            log.append_log(line)
        if started:
            quit_app()
            return
        self.decision = decision
        self._publish(explain=quit_app is not None and not decision.eligible)

    def _publish(self, *, explain=False):
        self._banner()
        owner = self._owner()
        if owner is None or not self._games:
            return
        # Even a previously dismissed question needs an answer when the
        # player explicitly tried to restart and the recheck refused.
        if explain:
            owner._on_elevated_game(self._games[0], explain=True)
        for game in self._offered.new(self._games):
            if not self._stopped and game in self._games:
                owner._on_elevated_game(game)

    def restart(self, flush, quit_app):
        if (self._stopped or self.busy or not self._games or self.decision is None
                or not self.decision.eligible):
            return
        if flush is not None:
            flush()
        self._quit = quit_app
        self._begin(True)

    def shutdown(self):
        self._stopped = True
        self._timer.stop()
        self._quit = None
        if self.busy:
            self._cancel.set()
