"""
TTR Local (Companion App) API client.

The game window set determines when discovery starts. Resolved games keep
their ports. An unresolved window or failed game backs off independently
of healthy games. The GUI owns the ticks. No retry timer outlives a session.

Docs: https://www.toontownrewritten.com/api/localapi
"""

from __future__ import annotations

from concurrent.futures import FIRST_COMPLETED, Future, wait
import http.client
import json
import re
import secrets
import socket
import subprocess
import threading
import time

TTR_API_PORT_START = 1547
TTR_API_PORT_END   = 1552
TTR_API_HOSTS      = ["::1", "127.0.0.1"]  # TTR prefers IPv6, fall back to IPv4
TTR_USER_AGENT     = "ToonTown MultiTool"
_AUTH_TOKEN        = secrets.token_hex(16)

# Approval of a new session can take longer than the five-second poll.
# Allow the socket to wait across polls. Limit the time each scan spends
# waiting for replies so the next tick can still update the other games.
_SCAN_WAIT = 4.5

_DEBUG = False
_log_callback = None
_last_logged = {}  # port -> log string (only log when values change)
_last_debug_logged = {}  # key -> log string (only log when values change)
_last_logged_lock = threading.Lock()
_last_debug_logged_lock = threading.Lock()


def set_debug(enabled: bool) -> None:
    """Enable or disable verbose toon-data logging (routed through the debug tab)."""
    global _DEBUG
    _DEBUG = enabled


def set_log_callback(callback) -> None:
    """Set a callback for API log messages (goes to debug tab, not terminal)."""
    global _log_callback
    _log_callback = callback


def _debug_log(key: str, msg: str) -> None:
    """Emit debug log lines only when content changes."""
    if not (_DEBUG and _log_callback):
        return
    with _last_debug_logged_lock:
        if _last_debug_logged.get(key) == msg:
            return
        _last_debug_logged[key] = msg
    _log_callback(msg)


def _fetch_toon(port: int, timeout: float = 5.0) -> dict | None:
    """Try another address only if no request could have reached the game."""
    for host in TTR_API_HOSTS:
        conn_host = f"[{host}]" if ":" in host else host
        conn = http.client.HTTPConnection(conn_host, port, timeout=timeout)
        try:
            try:
                conn.connect()
            except OSError as e:
                _debug_log(f"connect_failed_{host}_{port}", f"[TTR API] Connect failed on port {port}: {e}")
                continue
            # Both addresses can serve the same consent prompt. Even a
            # failed write could have delivered the request to the game.
            conn.request(
                "GET", "/all.json",
                headers={
                    "Host":          f"localhost:{port}",
                    "Authorization": _AUTH_TOKEN,
                    "User-Agent":    TTR_USER_AGENT,
                }
            )
            # A client timeout cannot cancel a request the game is still
            # holding for approval. Wait for a reply or a peer close. Only
            # this port's daemon waits (at most six, no joins at shutdown).
            conn.sock.settimeout(None)
            with _approved_ports_lock:
                request = _pending.get(port)
                if request is not None:
                    request.socket = conn.sock
            resp = conn.getresponse()
            if resp.status != 200:
                return None
            data = json.loads(resp.read().decode())
            return data if isinstance(data, dict) else None
        except (OSError, ValueError, http.client.HTTPException) as e:
            _debug_log(f"fetch_failed_{host}_{port}", f"[TTR API] Fetch failed on port {port}: {e}")
            return None
        finally:
            try:
                conn.close()
            except Exception:
                pass
    return None


# ── port → window_id cache ────────────────────────────────────────────────────
_port_to_wid: dict = {}
_port_to_wid_fingerprint = None
# The processes the last join saw: (port -> host PID, window -> host PID).
# Empty when the probe failed. Read by the partial fallback, which must
# never pair a port and a window whose processes are both known.
_port_to_wid_pids: tuple = ({}, {})
# Only discovery workers serialize their reads. GUI invalidation takes only
# the short state lock, which is never held across an OS call.
_scan_workers = threading.RLock()
# None means we cannot tell which ports are open. An empty set is a real
# socket table with no listeners in the game's range.
_listener_ports: set[int] | None = None


def _get_window_pids_xres(window_ids: list) -> dict:
    """Use XRes extension to get host PIDs for windows.

    The X server always sees the real host PID of each client, even when the
    client runs inside a Flatpak/container namespace. This bypasses the broken
    NSpid mapping that gives every Flatpak instance the same namespace PID.

    Returns {wid_str: host_pid} or {} if XRes is unavailable.
    """
    if not window_ids:
        return {}
    try:
        from Xlib.ext import res as xres
        from utils import x11_discovery

        d = x11_discovery._open_display()
        if d is None:
            return {}
        if not d.has_extension("X-Resource"):
            return {}
        result = {}
        for wid_str in window_ids:
            try:
                wid = int(wid_str)
                resp = d.res_query_client_ids(
                    [{"client": wid, "mask": xres.LocalClientPIDMask}]
                )
                for cid in resp.ids:
                    if cid.value:
                        result[wid_str] = cid.value[0]
                        break
            except Exception:
                continue
        return result
    except Exception:
        return {}


def _get_window_pids_nspid(window_ids: list, host_pids: set) -> dict:
    """Fallback: map window IDs to host PIDs via NSpid + xdotool."""
    host_to_ns_pid = {}
    for host_pid in host_pids:
        try:
            with open(f"/proc/{host_pid}/status") as f:
                for line in f:
                    if line.startswith("NSpid:"):
                        pids = line.split()[1:]
                        if len(pids) >= 2:
                            host_to_ns_pid[host_pid] = int(pids[1])
                        elif len(pids) == 1:
                            host_to_ns_pid[host_pid] = int(pids[0])
                        break
        except Exception:
            pass

    from utils import x11_discovery
    win_to_ns_pid = {}
    for wid in (window_ids or []):
        pid = x11_discovery.get_window_pid(wid)
        if pid is not None:
            win_to_ns_pid[wid] = pid

    ns_pid_to_host = {ns: host for host, ns in host_to_ns_pid.items()}

    result = {}
    for wid, ns_pid in win_to_ns_pid.items():
        host_pid = ns_pid_to_host.get(ns_pid)
        if host_pid is not None:
            result[wid] = host_pid
    return result


def _build_port_to_window_id(current_window_ids: list, active_ports: set | None = None) -> dict:
    """Join listeners to game processes. Discovery requests a fresh read
    with an explicit port set; web panels can reuse the last snapshot."""
    global _port_to_wid, _port_to_wid_fingerprint, _port_to_wid_pids, _listener_ports
    fingerprint = frozenset(current_window_ids or ())
    with _scan_workers:
        with _approved_ports_lock:
            generation = _poll
            if active_ports is None and fingerprint == _port_to_wid_fingerprint:
                return dict(_port_to_wid)
        listening = set()
        port_to_host_pid = {}
        # Single macOS window snapshot, shared by both the port fork and the
        # window fork below so they describe the same instant (set in the darwin
        # port branch). None on non-darwin / before the darwin branch runs.
        _darwin_game_recs = None
        try:
            import sys
            if sys.platform == "win32":
                # psutil instead of netstat: no subprocess, no console flash, and
                # avoids the Smart App Control heuristic that flagged netstat -ano
                # + CREATE_NO_WINDOW in the unsigned PyInstaller build.
                import psutil
                for conn in psutil.net_connections(kind="inet"):
                    if conn.status != psutil.CONN_LISTEN or conn.laddr is None:
                        continue
                    port = conn.laddr.port
                    if TTR_API_PORT_START <= port <= TTR_API_PORT_END:
                        listening.add(port)
                        if conn.pid:
                            port_to_host_pid[port] = conn.pid
            elif sys.platform == "darwin":
                # Enumerate the game windows ONCE; the window->pid fork below
                # reuses this same snapshot so a process exiting mid-pass cannot
                # leave a dangling port->window join.
                from utils import macos_ttr_ports, macos_discovery
                _darwin_game_recs = macos_discovery._enumerate_game_windows()
                # Per-process inspection can be denied silently on macOS.
                # An incomplete join there still needs loopback discovery.
                listening = None
                host_pids = {r.pid for r in _darwin_game_recs}
                port_to_host_pid = macos_ttr_ports.port_to_host_pid(
                    host_pids, TTR_API_PORT_START, TTR_API_PORT_END)
            else:
                from utils.host_spawn import host_check_output
                out = host_check_output(["ss", "-tlnp"], stderr=subprocess.DEVNULL, timeout=5).decode()
                for line in out.splitlines():
                    endpoint = re.search(r":(\d+)\s+", line)
                    if endpoint and TTR_API_PORT_START <= int(endpoint[1]) <= TTR_API_PORT_END:
                        listening.add(int(endpoint[1]))
                    m = re.search(r":(\d+)\s+.*TTREngine.*pid=(\d+)", line)
                    if m:
                        port = int(m.group(1))
                        pid  = int(m.group(2))
                        if TTR_API_PORT_START <= port <= TTR_API_PORT_END:
                            port_to_host_pid[port] = pid
        except Exception as error:
            if isinstance(error, subprocess.TimeoutExpired):
                _debug_log("port_pid_timeout", "[TTR API] Port->PID probe timed out; skipping this cycle.")
            with _approved_ports_lock:
                if generation is _poll:
                    _listener_ports = None
                    _port_to_wid_pids = ({}, {})
            return {}

        _debug_log(
            "port_to_host_pid",
            f"[TTR API] Port->Host PID candidates: {dict(sorted(port_to_host_pid.items()))}"
        )

        import sys
        if sys.platform == "win32":
            wid_to_host_pid = {}
            try:
                import win32process
                for wid_str in (current_window_ids or []):
                    try:
                        hwnd = int(wid_str)
                        _, pid = win32process.GetWindowThreadProcessId(hwnd)
                        wid_to_host_pid[wid_str] = pid
                    except Exception:
                        continue
            except Exception:
                pass
        elif sys.platform == "darwin":
            # Reuse the single enumeration taken in the port fork so both maps
            # describe the same instant; re-enumerate only as a defensive fallback.
            if _darwin_game_recs is None:
                from utils import macos_discovery
                _darwin_game_recs = macos_discovery._enumerate_game_windows()
            wanted = set(current_window_ids or [])
            wid_to_host_pid = {
                str(r.window_id): r.pid
                for r in _darwin_game_recs
                if str(r.window_id) in wanted
            }
        else:
            wid_to_host_pid = _get_window_pids_xres(current_window_ids)
            if not wid_to_host_pid:
                wid_to_host_pid = _get_window_pids_nspid(
                    current_window_ids, set(port_to_host_pid.values())
                )

        _debug_log(
            "wid_to_host_pid",
            f"[TTR API] Window->Host PID candidates: {dict(sorted(wid_to_host_pid.items()))}"
        )

        # Multiple top-level HWNDs can exist per process on Windows.
        # Keep all windows per PID and assign ports in stable order.
        host_pid_to_wids = {}
        for wid in (current_window_ids or []):
            pid = wid_to_host_pid.get(wid)
            if pid is None:
                continue
            host_pid_to_wids.setdefault(pid, []).append(wid)

        _debug_log(
            "host_pid_to_wids",
            f"[TTR API] Host PID->Window list: {dict(sorted(host_pid_to_wids.items()))}"
        )

        result = {}
        host_pid_to_next_idx = {}
        for port in sorted(port_to_host_pid):
            host_pid = port_to_host_pid[port]
            wids = host_pid_to_wids.get(host_pid, [])
            idx = host_pid_to_next_idx.get(host_pid, 0)
            if idx < len(wids):
                result[port] = wids[idx]
                host_pid_to_next_idx[host_pid] = idx + 1

        _debug_log(
            "port_to_wid_result",
            f"[TTR API] Final Port->Window mapping: {dict(sorted(result.items()))}"
        )

        with _approved_ports_lock:
            if generation is not _poll:
                return {}   # A window changed during this read.
            _listener_ports = listening
            _port_to_wid = result
            _port_to_wid_fingerprint = fingerprint
            _port_to_wid_pids = (port_to_host_pid, wid_to_host_pid)
            return dict(result)


def invalidate_port_to_wid_cache():
    """Manual Refresh or a window change starts a new discovery cycle."""
    global _poll, _listener_ports
    global _port_to_wid, _port_to_wid_fingerprint, _port_to_wid_pids
    with _approved_ports_lock:
        _port_to_wid = {}
        _port_to_wid_fingerprint = None
        _port_to_wid_pids = ({}, {})
        _listener_ports = None
        _poll = _Poll()
        _approved_ports.clear()
    with _last_debug_logged_lock:
        _last_debug_logged.clear()


# ── window_id → name + style + color cache ────────────────────────────────────
_wid_to_name: dict = {}
_wid_to_style: dict = {}   # window_id -> Rendition DNA string
_wid_to_color: dict = {}   # window_id -> headColor hex string
_wid_to_laff: dict = {}
_wid_to_max_laff: dict = {}
_wid_to_beans: dict = {}     # window_id -> jellybeans on hand (jar)
_wid_to_bank: dict = {}      # window_id -> jellybeans in the bank
_wid_to_tokens: dict = {}    # window_id -> Cartoonival tokens (absent outside the event)
_wid_to_timestamp: dict = {}
_wid_to_name_lock = threading.Lock()


class CounterReveal:
    """One per UI. A reveal may bring a poll forward, never multiply it.
    Use the last real reply (a skipped hidden tick did not update it).
    Limit requests too, while a game is silent or still answering.
    """
    def __init__(self):
        self._asked = float("-inf")

    def due(self, windows):
        now = time.monotonic()
        if now - self._asked <= 5:
            return False
        with _wid_to_name_lock:
            if windows and all(now - _wid_to_timestamp.get(wid, float("-inf")) <= 5
                               for wid in windows):
                return False
        self._asked = now
        return True


def clear_stale_names(current_window_ids: list):
    """Remove cached names for windows that no longer exist."""
    valid = set(current_window_ids) if current_window_ids else set()
    with _wid_to_name_lock:
        stale = [wid for wid in _wid_to_name if wid not in valid]
        for wid in stale:
            del _wid_to_name[wid]
            _wid_to_style.pop(wid, None)
            _wid_to_color.pop(wid, None)
            _wid_to_laff.pop(wid, None)
            _wid_to_max_laff.pop(wid, None)
            _wid_to_beans.pop(wid, None)
            _wid_to_bank.pop(wid, None)
            _wid_to_tokens.pop(wid, None)
            _wid_to_timestamp.pop(wid, None)


# ── Smart port scanning state (fix #7) ────────────────────────────────────────
_approved_ports: set = set()
_approved_ports_lock = threading.Lock()


class _Request(Future):
    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.started = time.monotonic()
        self.socket = None
        self.retired = False


_pending: dict[int, _Request] = {}  # the worker alone removes its live GET


def refresh_stale_requests():
    """Only the player's explicit Refresh can interrupt a very old reply.
    shutdown wakes getresponse/read, including on a socket with a file
    wrapper. No join on the GUI and no second GET until the first exits."""
    with _approved_ports_lock:
        now = time.monotonic()
        stale = []
        for request in _pending.values():
            if not request.retired and request.socket is not None and now - request.started > 30:
                request.retired = True
                stale.append(request.socket)
    for sock in stale:
        try:
            sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass  # the game just closed it


def _delay(attempt):
    return (5, 10, 20, 30)[min(attempt - 1, 3)]


class _Poll:
    """One window set. The listener snapshot is separate from the public
    web-panel map, which may be refreshed for a different set of strips.
    Times measure the polling tick at which the request began."""
    def __init__(self, windows=()):
        self.windows = frozenset(windows)
        self.pairs = {}
        self.pids = {}
        self.fallback = {}
        self.responsive = set()  # includes menu replies before the first name
        self.allow_order = False
        self.skip_once = set()  # healthy ports delivered on the previous tick
        self.failures = {}  # port -> (consecutive misses, next attempt)
        self.searches = 0
        self.next_search = 0.0
        self.empty_list = False
        self.recheck_at = None

    def searching(self, now):
        # A list-order guess can save connects, never a process recheck.
        unresolved = self.windows - set(self.pairs.values())
        return ((self.recheck_at is not None and now >= self.recheck_at)
                or (bool(unresolved) and now >= self.next_search)
                or any(now >= due for _, due in self.failures.values()))

    def discover(self, wids, now):
        # Read once before the GETs. A partial reply never starts an OS
        # scan and a late answer uses the same join as the other replies.
        pairs = _build_port_to_window_id(wids, set())
        with _approved_ports_lock:
            if self is not _poll:
                return set()
            port_pid, wid_pid = _port_to_wid_pids
            self.empty_list = _listener_ports == set()  # None means unavailable
            self.recheck_at = None
            # An empty listener snapshot can be a missed read too. Keep
            # checking confirmed ports until a nonempty view excludes
            # them or a process changes. Silent ports still back off.
            incomplete = not port_pid or not wid_pid
            if self.pids and not self.allow_order and incomplete:
                port_pid = {p: pid for p, pid in self.pids.items()
                            if (not _listener_ports or p in _listener_ports)
                            and port_pid.get(p, pid) == pid}
                pairs = {p: w for p, w in self.pairs.items() if p in port_pid
                         and wid_pid.get(w, port_pid[p]) == port_pid[p]}
                self.allow_order = False
            else:
                self.allow_order = incomplete
            # A hidden skip can carry old counters only for the very
            # same window, never across a correction of an order guess.
            for port, wid in pairs.items():
                if self.pairs.get(port, self.fallback.get(port)) != wid:
                    self.skip_once.discard(port)
            if _listener_ports is not None:
                self.responsive.intersection_update(_listener_ports)
                self.fallback = {p: w for p, w in self.fallback.items() if p in _listener_ports}
            if not self.allow_order:
                self.fallback.clear()
                self.responsive.clear()
            for port, old_pid in self.pids.items():
                if old_pid != port_pid.get(port):
                    self.skip_once.discard(port)
                    self.failures.pop(port, None)
                    self.fallback.pop(port, None)
                    self.responsive.discard(port)
                    _approved_ports.discard(port)
            # A retry for an order-only port must also end if the next
            # successful process view excludes that port.
            for port in list(self.failures):
                if port not in pairs and port not in self.responsive and port not in self.fallback:
                    del self.failures[port]
                    _approved_ports.discard(port)
            self.pids = port_pid
            self.pairs = {p: w for p, w in pairs.items() if w in self.windows}
            self.fallback = {p: w for p, w in self.fallback.items()
                             if p not in pairs and w not in pairs.values()}
            if self.allow_order:
                for port, (_, due) in list(self.failures.items()):
                    if now >= due:
                        self.fallback.pop(port, None)
            if now < self.next_search:
                return set()
            self.searches += 1
            self.next_search = now + _delay(self.searches)
            remaining = self.windows - set(self.pairs.values()) - set(self.fallback.values())
            if not remaining:
                return set()
            candidates = (_listener_ports if _listener_ports is not None else
                          set(range(TTR_API_PORT_START, TTR_API_PORT_END + 1)))
            # A listening process outside the listed windows gets no GET.
            return candidates - (set(port_pid) if wid_pid else set())

    def completed(self, port, data, started):
        if isinstance(data, dict):  # including the toon selection screen
            # A live answer contradicts an empty listener snapshot. The
            # port may have changed hands. Verify the owner on the next
            # tick without starting another round of discovery GETs.
            if self.empty_list and port in self.pairs and self.recheck_at is None:
                # Allow two consecutive 5 s ticks to drift 250 ms each
                # in opposite directions. This does not add a timer.
                self.recheck_at = started + 4.5
            if self.allow_order:
                self.responsive.add(port)
            self.failures.pop(port, None)
        elif port in self.pairs or port in self.fallback or port in self.responsive:
            n = self.failures.get(port, (0, 0))[0] + 1
            # A long-held approval can fail after many poll intervals.
            # In that case start a fresh delay rather than retry at once.
            finished = time.monotonic()
            base = started if finished - started < 1 else finished
            self.failures[port] = n, base + _delay(n)


_poll = _Poll()


def _should_full_scan(current_window_ids):
    with _approved_ports_lock:
        return (not current_window_ids or _poll.windows != frozenset(current_window_ids)
                or _poll.searching(time.monotonic()))


def _plan(wids, live):
    global _poll
    # Serialize only discovery, never HTTP or a wait for approval.
    with _scan_workers:
        now = time.monotonic()
        if not wids:  # single unscoped call, no window join to maintain
            return _Poll(), {}, range(TTR_API_PORT_START, TTR_API_PORT_END + 1), now, set()
        with _approved_ports_lock:
            if _poll.windows != frozenset(wids):
                _poll = _Poll(wids)
                _approved_ports.clear()
            state = _poll
        extra = state.discover(wids, now) if _should_full_scan(wids) else set()
        with _approved_ports_lock:
            if state is not _poll:
                return state, {}, set(), now, set(wids)
            ports = extra | state.pairs.keys() | state.fallback.keys() | state.responsive
            ports.update(p for p in _pending if p not in state.pids)
            due = {p for p in ports if state.failures.get(p, (0, 0))[1] <= now}
            # Skip only previously delivered answers. In particular, the
            # first reply after a long approval cannot be skipped here.
            skipped = set() if live else (state.skip_once & due) - _pending.keys()
            state.skip_once.clear()
            kept = {w for p, w in {**state.pairs, **state.fallback}.items() if p in skipped}
            return state, dict(state.pairs), due - skipped, now, kept


def _request(port: int, state: _Poll, started: float) -> Future | None:
    """Share one live GET per port, but never pass an old owner's reply
    to a new game on that port."""
    with _approved_ports_lock:
        owner = state.pids.get(port)
        if port in _pending:
            if _pending[port].owner != owner:
                return None
            return _pending[port]
        result = _pending[port] = _Request(owner)
        timeout = 0.5 if port in _approved_ports else 5.0

    def run():
        data = None
        try:
            data = _fetch_toon(port, timeout=timeout)
        finally:
            # Even if the scan has ended, a late approval has to put the
            # port in the next normal poll. Only this worker retires it.
            toon = data.get("toon") if isinstance(data, dict) else None
            with _approved_ports_lock:
                if result.retired:
                    data = None
                elif state is _poll and state.pids.get(port) == owner:
                    state.completed(port, data, started)
                    if isinstance(toon, dict) and "name" in toon:
                        _approved_ports.add(port)
                    else:
                        _approved_ports.discard(port)
                del _pending[port]
            result.set_result(data)

    try:
        threading.Thread(target=run, daemon=True).start()
    except RuntimeError:
        with _approved_ports_lock:
            del _pending[port]
        result.set_result(None)
        raise
    return result


def _parse_tokens(raw) -> int | None:
    """Normalise the `tokens` field of /all.json to an int, or None when the
    field is absent. The doc only says the field "contains the Toon's current
    quantity of Cartoonival Tokens", so accept a bare number or a
    {"current": N} object; anything else reads as absent."""
    if isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        return int(raw)
    if isinstance(raw, dict):
        cur = raw.get("current")
        if isinstance(cur, (int, float)) and not isinstance(cur, bool):
            return int(cur)
    return None


def _empty_slots(num_slots: int):
    """The all-None result tuple, one list per field, in return order."""
    return tuple([None] * num_slots for _ in range(8))


# ── Public API ────────────────────────────────────────────────────────────────

def get_toon_names_by_slot(num_slots: int, current_window_ids: list = None,
                           on_partial=None, *, live=True):
    """
    Fetch toon names, styles, head colors, laff, max laff, beans on hand, bank
    beans and Cartoonival tokens ordered by slot.
    Returns (names, styles, colors, laffs, max_laffs, beans, bank, tokens) -
    all lists of length num_slots. `tokens` is None when the API omits the
    field (outside Cartoonival), never 0 - the card keys the cell off presence.

    on_partial(result), when given, is called on the scanning thread
    when a port changes a name or counters, with the same tuple as it stands
    then: a name is delivered when its own port answers, not once the closed
    ports have been refused (about 2 s per address on Windows, where a
    connect to a closed loopback port is refused only after its retries). A
    partial answer pairs only the ports the process join pairs, reuses the
    cached join when it covers them, and forgets nothing. The final result
    covers the answers received within this scan's wait budget.
    """
    found = {}  # port -> (name, style, headColor, laff, max_laff, beans, bank, tokens)

    def _record(port, data):
        toon_data = data.get("toon") if data else None
        if isinstance(toon_data, dict) and "name" in toon_data:
            name = toon_data["name"]
            style = toon_data.get("style")
            headColor = toon_data.get("headColor")

            laff_data = data.get("laff", {})
            current_laff = laff_data.get("current")
            max_laff = laff_data.get("max")

            beans_data = data.get("beans") or {}
            jar_beans = (beans_data.get("jar") or {}).get("current")
            bank_beans = (beans_data.get("bank") or {}).get("current")
            tokens = _parse_tokens(data.get("tokens"))

            if _DEBUG and _log_callback:
                msg = (f"[TTR API] Port {port}: name={name!r}, laff={current_laff}/{max_laff}, "
                       f"beans={jar_beans}, bank={bank_beans}, tokens={tokens}")
                with _last_logged_lock:
                    if _last_logged.get(port) != msg:
                        _last_logged[port] = msg
                        _log_callback(msg)
            found[port] = (name, style, headColor, current_laff, max_laff,
                           jar_beans, bank_beans, tokens)

    state, pairs, ports, started, kept = _plan(current_window_ids or [], live)
    deadline = time.monotonic() + _SCAN_WAIT
    waiting = {}
    for port in ports:
        future = _request(port, state, started)
        if future is not None:
            waiting[future] = port
    if on_partial is not None:
        with _wid_to_name_lock:
            delivered = _snapshot(num_slots, current_window_ids)
    while waiting:
        ready, _ = wait(waiting, timeout=max(0, deadline - time.monotonic()),
                        return_when=FIRST_COMPLETED)
        if not ready:
            break
        before = len(found)
        for reply in ready:
            port = waiting.pop(reply)
            try:
                _record(port, reply.result())
            except (AttributeError, TypeError, ValueError, OverflowError):
                # Malformed counters on one port must not cost the other
                # games their names now that one thread collects them.
                _debug_log(f"bad_reply_{port}", f"[TTR API] Invalid reply on port {port}")
        if on_partial is not None and len(found) > before:
            try:
                res = _slots_from_found(found, num_slots, current_window_ids, final=False, port_to_wid=pairs)
                if res != delivered:
                    delivered = res
                    on_partial(res)
            except Exception as e:  # noqa: BLE001
                _debug_log("partial_failed", f"[TTR API] A partial answer failed: {e}")

    if current_window_ids:
        with _approved_ports_lock:
            if state.allow_order:
                # Without a PID join, retain each successful slot assignment
                # so a failed port cannot move another toon into its place.
                free = [w for w in current_window_ids
                        if w not in pairs.values() and w not in state.fallback.values()]
                for port in sorted(found):
                    if port not in pairs and port not in state.fallback and free:
                        state.fallback[port] = free.pop(0)
                # Do not publish a guess (and restore another toon's
                # controls) on a single missed read. Keep the ports warm
                # until the second discovery, five seconds later.
                if len(state.windows - set(pairs.values())) <= 1 or state.searches >= 2:
                    pairs.update(state.fallback)
            state.skip_once.update(p for p in found if p in pairs and found[p][0])
    return _slots_from_found(found, num_slots, current_window_ids, final=True,
                             port_to_wid=pairs, kept=kept)


def _columns():
    return (_wid_to_name, _wid_to_style, _wid_to_color, _wid_to_laff, _wid_to_max_laff,
            _wid_to_beans, _wid_to_bank, _wid_to_tokens)


def _snapshot(num_slots, wids):
    result = _empty_slots(num_slots)
    for i, wid in enumerate((wids or [])[:num_slots]):
        for slots, column in zip(result, _columns()):
            slots[i] = column.get(wid)
    return result


def _slots_from_found(found, num_slots, current_window_ids, final, port_to_wid, kept=frozenset()):
    """Partials use only known pairs and keep the other windows' values.
    The final answer clears windows whose ports did not return a toon."""
    if current_window_ids is None:
        result = _empty_slots(num_slots)
        for i, port in enumerate(sorted(found)[:num_slots]):
            for slots, value in zip(result, found[port]):
                slots[i] = value
        return result

    with _wid_to_name_lock:
        fresh = set()
        for port, values in found.items():
            wid = port_to_wid.get(port)
            if wid is None:
                continue
            fresh.add(wid)
            _wid_to_timestamp[wid] = time.monotonic()
            for column, value in zip(_columns(), values):
                if column is _wid_to_tokens and value is None:
                    column.pop(wid, None)  # event has ended
                elif column is _wid_to_name or (value is not None and value != ""):
                    column[wid] = value
        if final:
            for wid in set(current_window_ids) - fresh - kept:
                for column in _columns():
                    column.pop(wid, None)
                _wid_to_timestamp.pop(wid, None)
        return _snapshot(num_slots, current_window_ids)


def get_toon_names_threaded(num_slots: int, callback, current_window_ids: list = None) -> None:
    """
    Fetch toon names, styles, head colors, laff, max_laff, beans, bank and tokens in a background thread.
    callback(names, styles, colors, laffs, max_laffs, beans, bank, tokens) is called on completion.
    """
    def _run():
        res = get_toon_names_by_slot(num_slots, current_window_ids)
        callback(*res)

    t = threading.Thread(target=_run, daemon=True)
    t.start()
