"""Qt-free toon-capture bridge for the emblem radial menu.

Maps launched host pids to (game, account_id) and records the in-world toon for
an account into a RecentToonsStore. Extracted from LaunchTab so the value-based
exit cleanup and capture logic are unit-testable without constructing the tab.
"""
from __future__ import annotations

from typing import NamedTuple

from utils.toon_render_store import AccountToon, ExtraToon, LivePortrait, UNRESOLVED


class ToonCaptureBridge:
    def __init__(self, recent_toons_store):
        self._store = recent_toons_store
        self._pid_to_account: dict[int, tuple[str, str]] = {}

    def record_launch(self, pid: int, game: str, account_id: str) -> None:
        self._pid_to_account[pid] = (game, account_id)

    def account_for_pid(self, pid):
        """(game, account_id) launched as process ``pid``, or None."""
        return self._pid_to_account.get(pid)

    def clear_account(self, game: str, account_id: str) -> None:
        """Drop every pid mapped to (game, account_id). The game_exited signal
        carries no pid, so we clear by value; this also self-heals a leaked stale
        pid from a superseded launcher whose exit was swallowed by the guard."""
        target = (game, account_id)
        self._pid_to_account = {p: ga for p, ga in self._pid_to_account.items() if ga != target}

    def capture(self, pid: int, toon_name: str, dna: str = "", *,
                laff=None, max_laff=None, species=None,
                accent=None) -> tuple[str, str] | None:
        ga = self._pid_to_account.get(pid)
        if not ga:
            return None
        game, account_id = ga
        self._store.record(account_id, toon_name, game, dna,
                           laff=laff, max_laff=max_laff, species=species, accent=accent)
        return ga


def toon_changed(last_seen: dict, wid_key: str, toon_name: str, dna: str,
                 laff=None) -> bool:
    """True if (toon_name, dna, laff) for wid_key differs from the last captured value."""
    return last_seen.get(wid_key, ())[:3] != (toon_name, dna, laff)


class WindowRender(NamedTuple):
    name: str
    dna: str
    owner: tuple[str, str] | None
    portrait: LivePortrait


def _manual_portrait(rendered, previous, game, name, dna, renders):
    if previous and not previous.owner and previous.name == name and previous.portrait.game == game:
        last = previous.portrait
        current = renders.store.current_dna(game, last.identity)
        fallback = current if current in (last.dna, last.fallback) else None
        return LivePortrait(game, last.identity, dna, fallback)
    # Use the original folder first. Only concurrent namesakes need another
    # slot. Never derive a folder from a PID, window id or screen position.
    taken = {r.portrait.identity for r in rendered.values()
             if not r.owner and r.portrait.game == game and r.name == name}
    identity = name
    number = 2
    while identity in taken:
        identity = ExtraToon(name, number)
        number += 1
    return LivePortrait(game, identity, dna)


def window_portrait(rendered: dict, wid: str, name, dna) -> LivePortrait | None:
    row = rendered.get(wid)
    if row and row.name == name and row.dna == dna:
        return row.portrait
    return UNRESOLVED if name and dna else None


def capture_window(wid: str, game: str | None, name: str, dna: str, *,
                   sink, account_for_pid, captured: dict, rendered: dict,
                   laff=None, max_laff=None, species=None, accent=None) -> None:
    """Resolve an account by launched host PID before selecting an outfit.
    Shared by the classic and launchpad windows. A manual game still gets
    renders, but its window is never assigned to an account by toon name."""
    if not name:
        return
    changed = sink and toon_changed(captured, wid, name, dna, laff)
    previous = rendered.get(wid)
    if not changed and (not dna or (previous and previous[:2] == (name, dna))):
        # The launcher may learn the owner after the first window poll.
        # Use the last PID only to check its in-memory mapping. Re-read the
        # actual window PID before accepting a new link, even for the same DNA.
        if not (sink and account_for_pid and dna):
            return
        if account_for_pid(captured[wid][3]) == previous[2]:
            return

    from utils.game_registry import GameRegistry
    pid = GameRegistry.pid_for_window(wid) if sink else None
    owner = account_for_pid(pid) if pid is not None and account_for_pid else None
    if game is None and (dna or owner):
        game = GameRegistry.instance().get_game_for_window(wid)
    if owner and owner[0] != game:
        # A reused PID is not evidence for linking different games.
        owner = pid = None
    rediscover = not previous or previous[:3] != (name, dna, owner) or previous.portrait.game != game
    if dna and rediscover and game in ("ttr", "cc"):
        rendered.pop(wid, None)
        try:
            from utils.toon_renders import ToonRenders
            renders = ToonRenders.instance()
            if owner:
                portrait = LivePortrait(game, AccountToon(name, owner[1]), dna)
                renders.discovered(game, name, dna, account_id=owner[1])
            else:
                portrait = _manual_portrait(rendered, previous, game, name, dna, renders)
                renders.discovered(game, portrait.identity, dna)
            rendered[wid] = WindowRender(name, dna, owner, portrait)
        except Exception as exc:  # noqa: BLE001
            print(f"[ToonRenders] discovery hook failed: {exc}")
    if sink and pid is not None and (changed or (owner and rediscover)):
        sink(pid, name, dna, laff=laff, max_laff=max_laff, species=species, accent=accent)
        captured[wid] = (name, dna, laff, pid)
