# Deferred annotations: the deb/AppImage bundles run Python 3.9, where a
# def-time `tuple[...] | None` annotation raises TypeError without this.
from __future__ import annotations

import sys
import threading
import time
from PySide6.QtCore import QObject, Signal
from utils.game_registry import GameRegistry
from utils import input_trace, x11_discovery
from utils.window_cell_assignment import assign_window_cells


def _geometry_backend():
    """Platform dispatch for window-geometry queries."""
    if sys.platform == "win32":
        from utils import win32_discovery
        return win32_discovery
    if sys.platform == "darwin":
        from utils import macos_discovery
        return macos_discovery
    return x11_discovery

def _order_geometry_reader():
    """What the window list's order reads for each window: where it is when
    shown. On Windows a minimized window's client area is empty, so the
    restored one is read; elsewhere a hidden window keeps its geometry."""
    backend = _geometry_backend()
    return getattr(backend, "get_restored_window_geometry", backend.get_window_geometry)


# Windows: a NULL foreground (no window has it) is reported only once it has
# lasted this long; until then the last active window stays reported. A
# click from one game window to another passes through such a moment:
# Windows deactivates the old window before it activates the new one (1 to
# 8 ms between the two WM_ACTIVATE, measured over 12 switches of stand-in
# windows on the game's engine). A poll that landed there reported "" and
# every reader took it as the focus leaving the games: the input router's
# cleanup drained every held key (each toon stopped, though the focus went
# from game to game), strict routing went off and on, and the key hook
# stopped and started again. A lasting NULL (the lock screen, the secure
# desktop of an elevation prompt) is still reported, this much later.
NULL_FOREGROUND_GRACE_S = 0.5
# While a NULL is held back, look again this often, so the window that
# takes the foreground is seen within about this long (the press-again of
# a held key waits on it), not at the next ordinary poll.
NULL_FOREGROUND_POLL_S = 0.01

# Openbox writes zero between the two game IDs (0 to 7 ms observed).
# Two waits span 30 ms. One shorter gap cannot cover all three reads.
# A longer gap can still drain. A lasting loss costs 30 ms plus the
# reads and scheduling. A real non-game ID is accepted on sight.
X11_FOCUS_RECHECK_S = 0.015


def find_game_window_candidates() -> tuple[list[str], dict[str, str]]:
    """The game windows open now, in detection order, and the game of each
    ("ttr" or "cc"): the candidates of one detection pass, before any
    ordering. Blocking (an X11 tree walk can take a while under load):
    the poll thread calls it, and the start's probe (utils/quiet_start.py)
    calls it on a thread of its own."""
    registry = GameRegistry.instance()
    game_by_wid: dict[str, str] = {}

    def _accept_candidate_window(wid: str, found_as: str | None = None) -> bool:
        game, confirmed = registry.classify_window_for_filtering(wid)
        if confirmed:
            return game is not None
        # The program could not be read. On X11 a Corporate Clash window is
        # found by its title, which any window can carry: its class must say
        # it is a Wine or Proton program as well (TTR is found by its class).
        if found_as == "cc":
            return registry.x11_class_is_cc_program(wid)
        return True

    wids: list[str] = []
    import sys
    if sys.platform == "win32":
        try:
            import win32gui
            import win32con

            def _is_candidate_toon_window(hwnd, title: str) -> bool:
                if not title:
                    return False
                if "Toontown Rewritten" not in title and "Corporate Clash" not in title:
                    return False
                # Exclude non-primary/utility windows that can appear for the same process.
                if win32gui.GetParent(hwnd):
                    return False
                if win32gui.GetWindow(hwnd, win32con.GW_OWNER):
                    return False
                style = win32gui.GetWindowLong(hwnd, win32con.GWL_STYLE)
                ex_style = win32gui.GetWindowLong(hwnd, win32con.GWL_EXSTYLE)
                if style & win32con.WS_CHILD:
                    return False
                if ex_style & win32con.WS_EX_TOOLWINDOW:
                    return False
                try:
                    l, t, r, b = win32gui.GetClientRect(hwnd)
                    w = max(0, r - l)
                    h = max(0, b - t)
                    if w < 300 or h < 200:
                        # A minimized window's client area is empty:
                        # read the size it has when restored. Dropped
                        # here, a minimized game lost its seat, strip
                        # state and arrange entry (case N, W2).
                        from utils import win32_discovery
                        g = win32_discovery.get_restored_window_geometry(str(hwnd))
                        if g is None or g[2] < 300 or g[3] < 200:
                            return False
                except Exception:
                    return False
                return True

            def enum_windows_proc(hwnd, lParam):
                if win32gui.IsWindowVisible(hwnd):
                    title = win32gui.GetWindowText(hwnd)
                    if _is_candidate_toon_window(hwnd, title):
                        wid = str(hwnd)
                        if not _accept_candidate_window(wid):
                            return
                        wids.append(wid)
                        game_by_wid[wid] = (
                            "ttr" if "Toontown Rewritten" in title else "cc"
                        )
            win32gui.EnumWindows(enum_windows_proc, 0)
        except Exception:
            wids = []
    elif sys.platform == "darwin":
        try:
            from utils import macos_discovery
            for wid, game in macos_discovery.find_game_windows():
                if not _accept_candidate_window(wid):
                    continue
                wids.append(wid)
                game_by_wid[wid] = game
        except Exception:
            wids = []
    else:
        try:
            for wid, game in x11_discovery.find_game_windows():
                if not _accept_candidate_window(wid, game):
                    continue
                wids.append(wid)
                game_by_wid[wid] = game
        except Exception:
            wids = []
    return wids, game_by_wid


class WindowManager(QObject):
    window_ids_updated = Signal(list)
    active_window_changed = Signal(str)
    window_geometry_updated = Signal()
    # The per-slot 2x2 cluster cell (0=TL,1=TR,2=BL,3=BR) changed without the
    # window LIST changing - e.g. two stacked windows move from the right column
    # to the left (dense order stays [top,bottom] but cells flip {1,3}->{0,2}).
    # window_ids_updated does NOT fire then, so the card layout listens to this to
    # re-route content into the matching cell shells.
    cell_assignment_changed = Signal(list)

    POLL_INTERVAL = 0.1
    # The focus watch (focus_watch_problem): every reader of the focus (the
    # router, the keyboard hook, the X11 grab, the hotkeys) gets it from the
    # poll loop below. Read in full longer ago than FOCUS_SILENT_S, it is no
    # longer trusted and the key router is reported down (fail open). A gap
    # longer than FOCUS_SLOW_S is said in the log, at most one line per
    # FOCUS_SLOW_EVERY_S, with the longest since the last line.
    # The window scan runs on the same thread between two reads, and takes
    # longer than a read: 664 ms with ten stand-in windows on an idle Xvfb,
    # "several seconds" on a loaded Wayland session (enable_detection). While
    # one is under way the bound is FOCUS_SCAN_SILENT_S, so a slow scan does
    # not stop the player's toons; one that never returns still does.
    FOCUS_SILENT_S = 2.0
    FOCUS_SCAN_SILENT_S = 10.0
    FOCUS_SLOW_S = 0.5
    FOCUS_SLOW_EVERY_S = 10.0

    def __init__(self, settings_manager=None):
        super().__init__()
        self.settings_manager = settings_manager

        self.ttr_window_ids = []
        # Per-card-slot 2x2 cluster cell (length 4 bijection of 0..3): slot i's
        # window sits in cell slot_cells[i]; unused slots hold the empty cells.
        self.slot_cells: list[int] = [0, 1, 2, 3]
        self.window_games: dict[str, str] = {}  # window_id -> "ttr" | "cc"
        self.window_geometry: dict[str, tuple[int, int, int, int]] = {}
        # The tracked windows that are minimized, read with the geometry
        # (an iconified X11 window keeps its geometry, so it says nothing).
        self.window_minimized: set[str] = set()
        self._active_id = None
        # Readers preparing a key send take this token BEFORE reading
        # the id. Replace it under _lock before publishing a different id.
        # A reader seeing the new token must therefore get the new id
        # from get_active_window(). Even a move away and back invalidates
        # the old token, which the sender can check without taking _lock.
        self.focus_token = object()
        # The poll's last report (active_window_changed) and, on Windows,
        # since when the foreground has been NULL (None: it is not).
        self._reported_active = None
        self._null_since = None
        self._hold_back_null = sys.platform == "win32"
        # darwin/win32: whether the frontmost app is THIS process, recorded by
        # the poll loop. The multitool_window_id id-compare in
        # is_multitool_active can never be True off Linux (capture is
        # xdotool/X11-only, and darwin _active_id only ever holds game ids),
        # so self-focus is detected by frontmost PID instead.
        self._self_frontmost = False
        self._detection_enabled = False
        # While game windows are arranged (utils/arrange), the list is in
        # LAUNCH ORDER instead of on-screen cell order: arranging moves the
        # windows, and a list that followed them would renumber every toon.
        self._launch_mode = False
        self._launch_order: list[str] = []
        # The process that owns each listed window, as last read: part of the
        # window's identity (assign_windows).
        self._window_owners: dict[str, int] = {}

        self._lock = threading.Lock()
        self._running = False
        self._poll_stop = threading.Event()
        self._thread = None
        # When the poll loop last read the focus in full, the longest gap not
        # said yet and when the last such line was written, and the errors
        # the loop caught, counted by place (focus_watch_problem).
        self._watch_started_at = self._focus_read_at = 0.0
        self._scan_started_at: float | None = None
        self._slow_focus_s = 0.0
        self._slow_focus_said_at: float | None = None
        self._poll_errors: dict = {}

        self.multitool_id = None

    def start(self):
        if self._thread is not None and self._thread.is_alive():
            return
        if self.settings_manager:
            self.multitool_id = str(self.settings_manager.get("multitool_window_id", ""))
        self._poll_stop.clear()
        self._running = True
        # Give the watchdog its initial grace without authorizing a grab
        # from the previous watcher's cached window.
        self._focus_read_at = 0.0
        self._watch_started_at = time.monotonic()
        self._thread = threading.Thread(
            target=self._poll_loop, name="ttmt-focus-watch", daemon=True)
        self._thread.start()

    def focus_watch_problem(self, now: float, since: float = 0.0) -> str | None:
        """Why the focus this object reports can no longer be trusted, or
        None: the poll loop has ended, or has not read the focus in full for
        FOCUS_SILENT_S (an error on every read, or one call that never
        returns). ``since``: the caller was itself held up until then (the
        whole process paused), so the wait counts from there. A loop that
        was never started, or was stopped on purpose, is no fault."""
        thread = self._thread
        if thread is None or not self._running:
            return None
        if not thread.is_alive():
            return "the focus watch has stopped"
        last = self._focus_read_at or self._watch_started_at
        silent = now - max(last, since)
        scan = self._scan_started_at
        if scan is not None and scan >= last:
            if silent > self.FOCUS_SCAN_SILENT_S:
                return f"the window scan has not finished for {now - scan:.1f} s"
            return None
        if silent > self.FOCUS_SILENT_S:
            return f"the focus has not been read for {now - last:.1f} s"
        return None

    def enable_detection(self):
        self._detection_enabled = True
        # Don't run assign_windows() synchronously on the caller's thread —
        # this is invoked from the GUI thread on service start, and the X11
        # tree walk inside can block for 100ms-several seconds on Wayland
        # under load. The poll loop will pick up windows within ~2s on its
        # own.

    def disable_detection(self):
        self._detection_enabled = False
        self._null_since = None
        with self._lock:
            if self._active_id is not None:
                self.focus_token = object()
            self._active_id = None
            self._self_frontmost = False
            had_ids = bool(self.ttr_window_ids)
            self.ttr_window_ids = []
            self.window_games = {}
            self.window_geometry = {}
            self.window_minimized = set()
            snapshot = list(self.ttr_window_ids)
        if had_ids:
            self.window_ids_updated.emit(snapshot)

    def set_launch_order(self, on: bool) -> None:
        """On: the window list keeps first-seen order (the windows there
        now keep today's order; a new window goes last), and slot_cells
        still says which 2x2 cell each of the first four slots is in. Off:
        the list follows the on-screen cells again. Applied on the next
        detection pass."""
        with self._lock:
            on = bool(on)
            if on == self._launch_mode:
                return
            self._launch_mode = on
            self._launch_order = list(self.ttr_window_ids) if on else []

    def launch_order(self) -> bool:
        with self._lock:
            return self._launch_mode

    def stop(self):
        self._running = False
        self._poll_stop.set()
        with self._lock:
            self.focus_token = object()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=2.0)

    def owner_of(self, wid: str) -> int | None:
        """The process that owned window ``wid`` at the last scan (the
        window's identity, see assign_windows); None when not read."""
        with self._lock:
            return self._window_owners.get(str(wid))

    def get_window_ids(self) -> list:
        with self._lock:
            return list(self.ttr_window_ids)

    def has_game_windows(self) -> bool:
        """Any tracked game window exists (focused or not)."""
        with self._lock:
            return bool(self.ttr_window_ids)

    def count_for_game(self, game: str) -> int:
        """Number of currently-detected windows belonging to `game`."""
        with self._lock:
            return sum(1 for g in self.window_games.values() if g == game)

    def clear_window_ids(self):
        with self._lock:
            self.ttr_window_ids = []
            self.window_games = {}
            self.window_geometry = {}
            self.window_minimized = set()
            snapshot = list(self.ttr_window_ids)
        self.window_ids_updated.emit(snapshot)

    def refresh_geometry(self):
        """Refresh the geometry cache for all currently-tracked windows
        (x11_discovery on Linux, win32_discovery on Windows)."""
        with self._lock:
            wids = list(self.ttr_window_ids)
        backend = _geometry_backend()
        minimized_reader = getattr(backend, "is_window_minimized", None)
        fresh = {}
        minimized = set()
        for wid in wids:
            g = backend.get_window_geometry(wid)
            if g is not None:
                fresh[wid] = g
            if minimized_reader is not None and minimized_reader(wid):
                minimized.add(wid)
        with self._lock:
            # Commit-time guard: detection may have been disabled or the
            # window list changed during the off-lock X queries. Keep only
            # wids STILL tracked so a concurrent cache-clear stays cleared
            # (otherwise this swap would resurrect stale entries).
            fresh = {w: g for w, g in fresh.items()
                     if w in self.ttr_window_ids}
            minimized = {w for w in minimized if w in self.ttr_window_ids}
            changed = (fresh != self.window_geometry
                       or minimized != self.window_minimized)
            self.window_geometry = fresh
            self.window_minimized = minimized
        if changed:
            # Resizes do not change the window LIST, so click sync needs its
            # own signal to re-check aspect compatibility (live mismatch
            # pause/recovery; see spec), and to skip a minimized member.
            self.window_geometry_updated.emit()

    def get_window_geometry(self, wid: str) -> tuple[int, int, int, int] | None:
        """Cached client-window geometry, with an on-demand live query as
        fallback so per-gesture snapshots are never stale-or-missing.
        Non-None is NOT a liveness/membership test — untracked windows can
        still resolve via the live query (returned uncached)."""
        with self._lock:
            cached = self.window_geometry.get(wid)
        if cached is not None:
            return cached
        g = _geometry_backend().get_window_geometry(wid)
        if g is not None:
            with self._lock:
                # Cache only tracked windows: caching an untracked wid
                # would resurrect it and spuriously fire the change signal
                # on the next refresh.
                if wid in self.ttr_window_ids:
                    self.window_geometry[wid] = g
        return g

    def is_window_minimized(self, wid: str) -> bool:
        """Cached: the window was minimized at the last geometry refresh."""
        with self._lock:
            return wid in self.window_minimized

    @property
    def active_window_id(self):
        with self._lock:
            return self._active_id

    def _poll_loop(self):
        last_assign_time = 0

        # An error in a pass is caught, logged and the loop goes on: if this
        # thread ended, the focus every reader gets would stay on the game it
        # was last on, and the hook or the grab would go on taking the keys
        # typed anywhere. A pass that fails to read the focus does not count
        # as a read: focus_watch_problem then says so after FOCUS_SILENT_S.
        while self._running:
            wait = self.POLL_INTERVAL
            try:
                if not self._detection_enabled:
                    self._focus_read(time.monotonic())   # no focus is kept
                else:
                    wait = self._poll_active(time.monotonic())
                    if self._poll_stop.is_set():
                        return
                    now = time.monotonic()
                    self._focus_read(now)
                    # Periodically re-assign windows (e.g. every 2 seconds) just in case
                    if now - last_assign_time > 2.0:
                        last_assign_time = now
                        self._scan_started_at = time.monotonic()
                        try:
                            self.assign_windows()
                            self.refresh_geometry()
                        finally:
                            self._scan_started_at = None
            except Exception as e:  # noqa: BLE001
                self._note_poll_error(e)
            time.sleep(wait)

    def _focus_read(self, now: float) -> None:
        """The focus was read in full: mark it for focus_watch_problem, and
        say in the log when the gap since the last read was over FOCUS_SLOW_S
        (evidence for the FOCUS_SILENT_S bound from real machines; the window
        scan runs on this thread between two reads)."""
        took = now - (self._focus_read_at or self._watch_started_at)
        self._focus_read_at = now
        if took > self.FOCUS_SLOW_S and took > self._slow_focus_s:
            self._slow_focus_s = took
        if not self._slow_focus_s:
            return
        if (self._slow_focus_said_at is not None
                and now - self._slow_focus_said_at < self.FOCUS_SLOW_EVERY_S):
            return
        print(f"[Windows] the focus was not read for {self._slow_focus_s * 1000:.0f} ms",
              flush=True)
        self._slow_focus_s = 0.0
        self._slow_focus_said_at = now

    def _note_poll_error(self, exc: BaseException) -> None:
        """An error a pass of the poll loop caught: its traceback the first
        time it comes from a place, a count after that."""
        import traceback
        frames = traceback.extract_tb(exc.__traceback__)
        last = frames[-1] if frames else None
        place = (type(exc).__name__, last.filename if last else "?",
                 last.lineno if last else 0)
        seen = self._poll_errors.get(place, 0)
        self._poll_errors[place] = seen + 1
        if seen:
            return
        import os
        text = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
        print(f"[Windows] the focus watch caught {type(exc).__name__} at "
              f"{os.path.basename(place[1])}:{place[2]} (reported once per place):\n{text}",
              end="", flush=True)

    def _poll_active(self, now: float) -> float:
        """One look at the active window: record it, report a change
        (active_window_changed), and say how long to wait before the next
        look. Every reader gets the focus from here (get_active_window,
        should_capture_input, the signal), so a NULL foreground held back
        here is held back for all of them."""
        current_active, self_frontmost = self._read_active()
        if self._hold_back_null:
            if current_active is None:
                if self._null_since is None:
                    self._null_since = now
                if now - self._null_since < NULL_FOREGROUND_GRACE_S:
                    return NULL_FOREGROUND_POLL_S     # the last report stands
            else:
                self._null_since = None
        elif current_active is None and sys.platform.startswith("linux") and self.is_ttr_active():
            # Finish within this pass. Returning a shorter poll interval
            # would allow a full window scan and a freshness stamp between
            # samples. No lock is held during the waits or the X reads.
            for count in ("one read", "two reads"):
                if self._poll_stop.wait(X11_FOCUS_RECHECK_S):
                    return self.POLL_INTERVAL
                current_active, self_frontmost = self._read_active()
                if current_active is not None:
                    if input_trace.ENABLED:
                        input_trace.trace("focus", f"no active window for {count}, then {current_active}")
                    break
        with self._lock:
            if self._active_id != current_active:
                self.focus_token = object()
            self._active_id = current_active
            self._self_frontmost = self_frontmost
        if current_active != self._reported_active:
            self._reported_active = current_active
            self.active_window_changed.emit(current_active or "")
        return self.POLL_INTERVAL

    def _read_active(self):
        """(active window id or None, whether this process is frontmost)."""
        self_frontmost = False
        if sys.platform == "win32":
            try:
                import win32gui
                hwnd = win32gui.GetForegroundWindow()
                current_active = str(hwnd) if hwnd else None
            except Exception:
                current_active = None
            if current_active:
                try:
                    import os
                    import win32process
                    self_frontmost = (
                        win32process.GetWindowThreadProcessId(
                            int(current_active))[1] == os.getpid())
                except Exception:
                    self_frontmost = False
        elif sys.platform == "darwin":
            # macos_discovery.get_active_window_id() touches CGWindowList /
            # NSWorkspace and is not internally guarded the way
            # x11_discovery is, so wrap it like the win32 branch: a transient
            # CG/AppKit error must not crash the poll thread.
            try:
                from utils import macos_discovery
                current_active = macos_discovery.get_active_window_id()
                self_frontmost = macos_discovery.frontmost_is_self()
            except Exception:
                current_active = None
                self_frontmost = False
        else:
            current_active = x11_discovery.get_active_window_id()
        return current_active, self_frontmost

    def focus_read_since(self, when: float) -> bool:
        """A completed focus poll after GUI startup or recovery."""
        return self._focus_read_at > 0 and self._focus_read_at >= when

    def get_active_window(self):
        with self._lock:
            return self._active_id

    def assign_windows(self):
        """Detect TTR/CC windows and order them by 2x2 cluster cell.

        Each platform branch collects the candidate window ids (in detection
        order); a shared post-step (_order_wids_by_cell) maps each window to its
        on-screen quadrant cell (TL/TR/BL/BR) so card slot i shows the window in
        cell i. This replaces the old pure left-to-right (x) sort, which scrambled
        the cards for any non-row arrangement.
        """
        if not self._detection_enabled:
            return

        wids, game_by_wid = find_game_window_candidates()

        # The window's process is part of its identity (case N, F1). X11 hands
        # a freed id out again, and a new game's window that got a closed
        # one's id between two scans was taken for the old toon: its seat, its
        # place in launch order, its arrange entry. An id whose process
        # changed is reported gone, then added (last in launch order), so
        # everything that keys on the id starts it fresh. A process that
        # cannot be read changes nothing: the id alone decides, as before.
        # The owner comes from one source (owner_for_window: XRes only on
        # X11), never a fallback that names another number for the same
        # window, so a read that fails once cannot look like a new process.
        owners = {}
        for wid in wids:
            try:
                owners[wid] = GameRegistry.owner_for_window(wid)
            except Exception:  # noqa: BLE001
                owners[wid] = None
        gone_snapshot = None
        with self._lock:
            replaced = [w for w in self.ttr_window_ids
                        if owners.get(w) and self._window_owners.get(w)
                        and owners[w] != self._window_owners[w]]
            if replaced:
                self.ttr_window_ids = [w for w in self.ttr_window_ids if w not in replaced]
                self._launch_order = [w for w in self._launch_order if w not in replaced]
                for w in replaced:
                    self.window_games.pop(w, None)
                    self._window_owners.pop(w, None)
                gone_snapshot = list(self.ttr_window_ids)
        if gone_snapshot is not None:
            print(f"[Windows] a new process has the id of {replaced}: gone, then added",
                  flush=True)
            self.window_ids_updated.emit(gone_snapshot)

        ordered, slot_cells = self._assign_cells_to_wids(wids)
        if self.launch_order():
            ordered, slot_cells = self._launch_ordered(ordered)
        new_ids = ordered[:16]

        with self._lock:
            changed = new_ids != self.ttr_window_ids
            cells_changed = slot_cells != self.slot_cells
            if changed:
                self.ttr_window_ids = list(new_ids)
            if cells_changed:
                self.slot_cells = list(slot_cells)
            self.window_games = {
                wid: game_by_wid[wid] for wid in new_ids if wid in game_by_wid
            }
            self._window_owners = {
                wid: owners.get(wid) or self._window_owners.get(wid)
                for wid in new_ids if owners.get(wid) or self._window_owners.get(wid)
            }
            snapshot = list(self.ttr_window_ids)
            cells_snapshot = list(self.slot_cells)
        if changed:
            self.window_ids_updated.emit(snapshot)
        if cells_changed:
            # Geometry-only cell changes (dense list unchanged) reach the layout
            # only through this signal; window_ids_updated would not fire.
            self.cell_assignment_changed.emit(cells_snapshot)

    def _assign_cells_to_wids(self, wids):
        """Return ``(ordered_wids, slot_cells)`` for the detected windows.

        ordered_wids: ids ordered by their 2x2 cluster cell (0=TL, 1=TR, 2=BL,
        3=BR) so card slot i shows the window in cell i. Dedupes preserving first
        occurrence. Each window's center comes from the geometry backend; the pure
        ``assign_window_cells`` does the matching. Windows whose geometry is
        unavailable, and any beyond the four placed, keep detection order AFTER the
        placed four, so an odd/partial set never drops a real window.

        slot_cells: a length-4 bijection of cells - slot i's window sits in cell
        slot_cells[i]; the unused slots hold the remaining (empty) cells. For
        contiguous fills (4-window, side-by-side, 2-top-1-bottom) this is the
        identity [0,1,2,3]; a vertical stack gives [0,2,1,3], etc.
        """
        seen: list[str] = []
        for w in wids:
            if w not in seen:
                seen.append(w)
        if not seen:
            return [], [0, 1, 2, 3]
        read = _order_geometry_reader()
        centers = []
        for w in seen:
            try:
                g = read(w)
            except Exception:
                g = None
            if g is None:
                centers.append(None)
            else:
                x, y, cw, ch = g
                centers.append((x + cw // 2, y + ch // 2))
        known = [i for i, c in enumerate(centers) if c is not None]
        cells = assign_window_cells([centers[i] for i in known])
        cell_of = {i: cells[pos] for pos, i in enumerate(known)}

        def _key(i):
            c = cell_of.get(i, -1)
            if c is not None and c >= 0:
                return (0, c, i)   # placed: grouped first, ordered by cell
            return (1, 0, i)       # unknown geometry / extras: detection order, last

        ordered = [seen[i] for i in sorted(range(len(seen)), key=_key)]

        placed_cells = sorted(c for c in cell_of.values() if c is not None and c >= 0)
        empty_cells = [c for c in range(4) if c not in placed_cells]
        slot_cells = (placed_cells + empty_cells)[:4]
        while len(slot_cells) < 4:  # belt: placed+empty already == 4
            slot_cells.append(len(slot_cells))
        return ordered, slot_cells

    def _launch_ordered(self, cell_ordered):
        """``(ordered, slot_cells)`` in launch order: the windows already
        known keep their places, new ones follow in today's (cell) order;
        slot_cells from where the first four windows are on screen."""
        with self._lock:
            keep = [w for w in self._launch_order if w in cell_ordered]
            ordered = keep + [w for w in cell_ordered if w not in keep]
            if self._launch_mode:
                self._launch_order = list(ordered)
        return ordered, self._slot_cells_for(ordered)

    def _slot_cells_for(self, ordered):
        """The 2x2 cell (0=TL, 1=TR, 2=BL, 3=BR) of each of the first four
        windows in ``ordered``, matched from their on-screen centres; slots
        with no window, or no geometry, take the free cells in order. With
        ``ordered`` sorted by cell this is what _assign_cells_to_wids gives."""
        read = _order_geometry_reader()
        slots: list = [None, None, None, None]
        known, centers = [], []
        for i, w in enumerate(ordered[:4]):
            try:
                g = read(w)
            except Exception:
                g = None
            if g is not None:
                x, y, cw, ch = g
                known.append(i)
                centers.append((x + cw // 2, y + ch // 2))
        for i, cell in zip(known, assign_window_cells(centers)):
            if cell is not None and cell >= 0:
                slots[i] = cell
        free = [c for c in range(4) if c not in slots]
        return [c if c is not None else free.pop(0) for c in slots]

    def _order_wids_by_cell(self, wids):
        """Detected window ids ordered by 2x2 cluster cell (just the ordered ids;
        see _assign_cells_to_wids for the slot->cell bijection)."""
        return self._assign_cells_to_wids(wids)[0]

    def is_multitool_active(self) -> bool:
        # darwin/win32: the id-compare below is a dead path there (see
        # _self_frontmost); the poll loop's frontmost-PID fact is the truth.
        # Hotkey capture while MultiTool is in front, matching the Linux
        # multitool_window_id behavior. Keys are not routed then
        # (InputService.should_send_input needs a game window in front).
        if sys.platform in ("darwin", "win32"):
            with self._lock:
                return self._self_frontmost
        active = self.active_window_id
        return bool(active and self.multitool_id and active == self.multitool_id)
        
    def is_ttr_active(self) -> bool:
        active = self.active_window_id
        with self._lock:
            return bool(active and active in self.ttr_window_ids)

    def should_capture_input(self) -> bool:
        """Only capture global hotkeys if TTR or the MultiTool itself is focused."""
        return self.is_ttr_active() or self.is_multitool_active()
