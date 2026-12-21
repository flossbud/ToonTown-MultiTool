"""Qt-free toon-capture bridge for the emblem radial menu.

Maps launched host pids to (game, account_id) and records the in-world toon for
an account into a RecentToonsStore. Extracted from LaunchTab so the value-based
exit cleanup and capture logic are unit-testable without constructing the tab.
"""
from __future__ import annotations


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
    render_key = (name, dna, owner)
    if dna and previous != render_key and game in ("ttr", "cc"):
        try:
            from utils.toon_renders import ToonRenders
            renders = ToonRenders.instance()
            if owner:
                renders.discovered(game, name, dna, account_id=owner[1])
            else:
                renders.discovered(game, name, dna)
            rendered[wid] = render_key
        except Exception as exc:  # noqa: BLE001
            print(f"[ToonRenders] discovery hook failed: {exc}")
    if sink and pid is not None and (changed or (owner and previous != render_key)):
        sink(pid, name, dna, laff=laff, max_laff=max_laff, species=species, accent=accent)
        captured[wid] = (name, dna, laff, pid)
