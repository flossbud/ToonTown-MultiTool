"""
TTR Local (Companion App) API client.

Architecture:
  - port -> window_id  : built once per session, only recomputed if windows open/close
  - window_id -> name  : refreshed every fetch cycle (handles logout/re-login)
  - slot i -> window_ids[i] -> name : slot order comes from input_service (already left-to-right)

Fix #7: Smart port scanning
  - Known-good ports (previously responded) are queried every 5s cycle
  - Full port range scan only triggers when new windows are detected or
    every 30 seconds, avoiding 6 thread spawns on every refresh

Docs: https://www.toontownrewritten.com/api/localapi
"""

from __future__ import annotations

import http.client
import json
import queue
import re
import secrets
import subprocess
import threading
import time

TTR_API_PORT_START = 1547
TTR_API_PORT_END   = 1552
TTR_API_HOSTS      = ["::1", "127.0.0.1"]  # TTR prefers IPv6, fall back to IPv4
TTR_USER_AGENT     = "ToonTown MultiTool"
_AUTH_TOKEN        = secrets.token_hex(16)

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
    """Query /all.json on the given port to get toon, laff, bean, bank and token data. Tries IPv6 then IPv4."""
    for host in TTR_API_HOSTS:
        conn_host = f"[{host}]" if ":" in host else host
        try:
            conn = http.client.HTTPConnection(conn_host, port, timeout=timeout)
            conn.request(
                "GET", "/all.json",
                headers={
                    "Host":          f"localhost:{port}",
                    "Authorization": _AUTH_TOKEN,
                    "User-Agent":    TTR_USER_AGENT,
                }
            )
            resp = conn.getresponse()
            if resp.status == 200:
                return json.loads(resp.read().decode())
        except (OSError, ValueError, KeyError) as e:
            _debug_log(f"fetch_failed_{host}_{port}", f"[TTR API] Fetch failed on port {port}: {e}")
            continue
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
_port_to_wid_lock = threading.Lock()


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
    """
    Build and cache a stable mapping of API port -> window ID.
    Only recomputes if current_window_ids has changed since last call.
    """
    global _port_to_wid, _port_to_wid_fingerprint, _port_to_wid_pids

    windows_fp = frozenset(current_window_ids) if current_window_ids else frozenset()
    active_ports_fp = frozenset(active_ports) if active_ports else frozenset()
    with _approved_ports_lock:
        approved_ports_fp = frozenset(_approved_ports)
    fingerprint = (windows_fp, active_ports_fp, approved_ports_fp)

    with _port_to_wid_lock:
        if fingerprint == _port_to_wid_fingerprint and _port_to_wid:
            return dict(_port_to_wid)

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
                    if conn.status != psutil.CONN_LISTEN or conn.laddr is None or conn.pid is None:
                        continue
                    port = conn.laddr.port
                    if TTR_API_PORT_START <= port <= TTR_API_PORT_END:
                        port_to_host_pid[port] = conn.pid
            elif sys.platform == "darwin":
                # Enumerate the game windows ONCE; the window->pid fork below
                # reuses this same snapshot so a process exiting mid-pass cannot
                # leave a dangling port->window join.
                from utils import macos_ttr_ports, macos_discovery
                _darwin_game_recs = macos_discovery._enumerate_game_windows()
                host_pids = {r.pid for r in _darwin_game_recs}
                port_to_host_pid = macos_ttr_ports.port_to_host_pid(
                    host_pids, TTR_API_PORT_START, TTR_API_PORT_END)
            else:
                from utils.host_spawn import host_check_output
                out = host_check_output(["ss", "-tlnp"], stderr=subprocess.DEVNULL, timeout=5).decode()
                for line in out.splitlines():
                    m = re.search(r":(\d+)\s+.*TTREngine.*pid=(\d+)", line)
                    if m:
                        port = int(m.group(1))
                        pid  = int(m.group(2))
                        if TTR_API_PORT_START <= port <= TTR_API_PORT_END:
                            port_to_host_pid[port] = pid
        except subprocess.TimeoutExpired:
            _debug_log("port_pid_timeout", "[TTR API] Port->PID probe timed out; skipping this cycle.")
            _port_to_wid_pids = ({}, {})
            return {}
        except Exception:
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

        _port_to_wid = result
        _port_to_wid_fingerprint = fingerprint
        _port_to_wid_pids = (dict(port_to_host_pid), dict(wid_to_host_pid))
        return dict(result)


def invalidate_port_to_wid_cache():
    """Force port->window_id to be rebuilt on next fetch."""
    global _port_to_wid, _port_to_wid_fingerprint, _port_to_wid_pids
    with _port_to_wid_lock:
        _port_to_wid = {}
        _port_to_wid_fingerprint = None
        _port_to_wid_pids = ({}, {})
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
_last_full_scan_time: float = 0.0
_last_full_scan_wids: frozenset = frozenset()
_full_scan_state_lock = threading.Lock()
_FULL_SCAN_COOLDOWN = 30.0


def _should_full_scan(current_window_ids: list) -> bool:
    global _last_full_scan_time, _last_full_scan_wids
    now = time.monotonic()
    current_fp = frozenset(current_window_ids) if current_window_ids else frozenset()
    with _approved_ports_lock:
        approved_ports_snapshot = set(_approved_ports)
    with _full_scan_state_lock:
        last_scan_time = _last_full_scan_time
        last_scan_wids = _last_full_scan_wids
    if not approved_ports_snapshot:
        return True
    if current_fp != last_scan_wids:
        return True
    if now - last_scan_time >= _FULL_SCAN_COOLDOWN:
        return True
    return False


def _mark_full_scan_done(current_window_ids: list):
    global _last_full_scan_time, _last_full_scan_wids
    with _full_scan_state_lock:
        _last_full_scan_time = time.monotonic()
        _last_full_scan_wids = frozenset(current_window_ids) if current_window_ids else frozenset()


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
                           on_partial=None):
    """
    Fetch toon names, styles, head colors, laff, max laff, beans on hand, bank
    beans and Cartoonival tokens ordered by slot.
    Returns (names, styles, colors, laffs, max_laffs, beans, bank, tokens) -
    all lists of length num_slots. `tokens` is None when the API omits the
    field (outside Cartoonival), never 0 - the card keys the cell off presence.

    on_partial(result), when given, is called (from a thread of this scan)
    when a port's answer changes a name, with the same tuple as it stands
    then: a name is delivered when its own port answers, not once the closed
    ports have been refused (about 2 s per address on Windows, where a
    connect to a closed loopback port is refused only after its retries). A
    partial answer pairs only the ports the process join pairs, reuses the
    cached join when it covers them, and forgets nothing; the return value
    is the whole scan's, as before.
    """
    found = {}  # port -> (name, style, headColor, laff, max_laff, beans, bank, tokens)
    found_lock = threading.Lock()
    answered = queue.SimpleQueue() if on_partial is not None else None

    def _query(port):
        with _approved_ports_lock:
            already_approved = port in _approved_ports
        timeout = 0.5 if already_approved else 5.0
        data = _fetch_toon(port, timeout=timeout)
        if data and "toon" in data and "name" in data["toon"]:
            with _approved_ports_lock:
                _approved_ports.add(port)
            toon_data = data["toon"]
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
            with found_lock:
                found[port] = (name, style, headColor, current_laff, max_laff,
                               jar_beans, bank_beans, tokens)
            if answered is not None:
                answered.put(port)

    do_full_scan = _should_full_scan(current_window_ids)
    with _approved_ports_lock:
        ports_to_scan = (
            list(range(TTR_API_PORT_START, TTR_API_PORT_END + 1))
            if do_full_scan else list(_approved_ports)
        )

    if not ports_to_scan:
        return _empty_slots(num_slots)

    threads = [
        threading.Thread(target=_query, args=(port,), daemon=True)
        for port in ports_to_scan
    ]
    for t in threads:
        t.start()
    delivering = None
    if on_partial is not None:
        done = threading.Event()
        delivered = [_names_now(num_slots, current_window_ids)]
        # Closed before the whole answer is made: no partial comes after it.
        gate = threading.Lock()
        closed = [False]

        def _deliver():
            while not done.is_set():
                try:
                    answered.get(timeout=0.05)
                except queue.Empty:
                    continue
                with found_lock:
                    so_far = dict(found)
                try:
                    res = _slots_from_found(so_far, num_slots, current_window_ids,
                                            final=False)
                    with gate:
                        if not closed[0] and res[0] != delivered[0]:
                            delivered[0] = list(res[0])
                            on_partial(res)
                except Exception as e:  # noqa: BLE001
                    _debug_log("partial_failed", f"[TTR API] A partial answer failed: {e}")

        delivering = threading.Thread(target=_deliver, daemon=True)
        delivering.start()
    for t in threads:
        t.join(timeout=6.0)
    if delivering is not None:
        done.set()
        delivering.join(timeout=2.0)
        with gate:
            closed[0] = True

    if do_full_scan:
        _mark_full_scan_done(current_window_ids)
        # Prune ports that didn't respond (toon closed/logged out)
        with _approved_ports_lock:
            _approved_ports.intersection_update(found.keys())
        # Clean stale log cache entries
        with _last_logged_lock:
            for p in list(_last_logged):
                if p not in found:
                    _last_logged.pop(p, None)

    with found_lock:
        so_far = dict(found)
    return _slots_from_found(so_far, num_slots, current_window_ids, final=True)


def _names_now(num_slots: int, current_window_ids) -> list:
    """The names the slots have now, before a scan (as its answer lists them)."""
    names = [None] * num_slots
    with _wid_to_name_lock:
        for i, wid in enumerate((current_window_ids or [])[:num_slots]):
            names[i] = _wid_to_name.get(wid)
    return names


def _joined_ports(current_window_ids: list, ports: set) -> dict:
    """The port -> window join for a partial answer: the cached one when it
    was made for these windows and pairs every port that answered, so a port
    answering costs no probe; else a fresh one (it lists every port that
    listens, so the ports answering after it find it cached)."""
    windows_fp = frozenset(current_window_ids) if current_window_ids else frozenset()
    with _port_to_wid_lock:
        fp = _port_to_wid_fingerprint
        if fp is not None and fp[0] == windows_fp and ports <= set(_port_to_wid):
            return {p: _port_to_wid[p] for p in ports}
    return _build_port_to_window_id(current_window_ids, ports)


def _slots_from_found(found: dict, num_slots: int, current_window_ids, final: bool):
    """The slot tuple from the ports that answered. final=False (a partial
    answer, while other ports may still answer): only the pairs the process
    join makes, never the in-order guess for the rest, and no name is
    dropped for a window whose port has not answered yet."""
    if not found:
        return _empty_slots(num_slots)

    found_names  = {p: v[0] for p, v in found.items()}
    found_styles = {p: v[1] for p, v in found.items()}
    found_colors = {p: v[2] for p, v in found.items()}
    found_laff   = {p: v[3] for p, v in found.items()}
    found_max_laff = {p: v[4] for p, v in found.items()}
    found_beans  = {p: v[5] for p, v in found.items()}
    found_bank   = {p: v[6] for p, v in found.items()}
    found_tokens = {p: v[7] for p, v in found.items()}

    if final:
        port_to_wid = _build_port_to_window_id(current_window_ids or [], set(found_names.keys()))
    else:
        port_to_wid = _joined_ports(current_window_ids or [], set(found_names.keys()))

    expected_mappings = min(len(found_names), len(current_window_ids or []))
    if final and current_window_ids and found_names and len(port_to_wid) < expected_mappings:
        # The in-order guess only when the probe saw no process on one side
        # (it failed, or a sandbox cannot see the game's sockets): then it
        # is the only guess there is. Once it sees processes on both sides,
        # the join is the whole answer, also when it paired nothing. A port
        # or window it left over is a game whose window is not in this
        # scan's list (started, closed or past the session's windows while
        # the scan ran: a closed game's port can have answered after its
        # process is gone) or a window whose game's API does not answer;
        # pairing them in order lends one game's toon to another's window.
        # Both lists are host PIDs on every platform (psutil and the
        # window's thread on Windows, ss on the host and XRes or NSpid on
        # Linux, one snapshot on macOS).
        with _port_to_wid_lock:
            port_pid, wid_pid = _port_to_wid_pids
        if not port_pid or not wid_pid:
            mapped_wids = set(port_to_wid.values())
            remaining_wids = [wid for wid in current_window_ids if wid not in mapped_wids]
            for port in sorted(found_names.keys()):
                if port not in port_to_wid and remaining_wids:
                    port_to_wid[port] = remaining_wids.pop(0)

        _debug_log(
            "port_to_wid_fallback",
            f"[TTR API] Applied partial fallback mapping: {dict(sorted(port_to_wid.items()))}"
        )

    with _wid_to_name_lock:
        active_wids_with_data = set()
        for port, name in found_names.items():
            wid = port_to_wid.get(port)
            if wid:
                active_wids_with_data.add(wid)
                _wid_to_name[wid] = name
                _wid_to_timestamp[wid] = time.monotonic()
                style = found_styles.get(port)
                if style:
                    _wid_to_style[wid] = style
                color = found_colors.get(port)
                if color:
                    _wid_to_color[wid] = color
                laff = found_laff.get(port)
                if laff is not None:
                    _wid_to_laff[wid] = laff
                max_laff = found_max_laff.get(port)
                if max_laff is not None:
                    _wid_to_max_laff[wid] = max_laff
                beans = found_beans.get(port)
                if beans is not None:
                    _wid_to_beans[wid] = beans
                bank = found_bank.get(port)
                if bank is not None:
                    _wid_to_bank[wid] = bank
                # Tokens are presence-keyed: drop the entry when the event
                # field disappears so the card hides the cell.
                tokens = found_tokens.get(port)
                if tokens is not None:
                    _wid_to_tokens[wid] = tokens
                else:
                    _wid_to_tokens.pop(wid, None)

        # Clear out any windows that are open but no longer returned API data (e.g. logged out back to menu)
        for wid in (current_window_ids or []) if final else []:
            if wid not in active_wids_with_data:
                _wid_to_name.pop(wid, None)
                _wid_to_style.pop(wid, None)
                _wid_to_color.pop(wid, None)
                _wid_to_laff.pop(wid, None)
                _wid_to_max_laff.pop(wid, None)
                _wid_to_beans.pop(wid, None)
                _wid_to_bank.pop(wid, None)
                _wid_to_tokens.pop(wid, None)
                _wid_to_timestamp.pop(wid, None)

        name_snapshot  = dict(_wid_to_name)
        style_snapshot = dict(_wid_to_style)
        color_snapshot = dict(_wid_to_color)
        laff_snapshot  = dict(_wid_to_laff)
        max_laff_snapshot = dict(_wid_to_max_laff)
        beans_snapshot = dict(_wid_to_beans)
        bank_snapshot  = dict(_wid_to_bank)
        tokens_snapshot = dict(_wid_to_tokens)

    names  = [None] * num_slots
    styles = [None] * num_slots
    colors = [None] * num_slots
    laffs  = [None] * num_slots
    max_laffs = [None] * num_slots
    beans  = [None] * num_slots
    bank   = [None] * num_slots
    tokens = [None] * num_slots

    if current_window_ids is not None:
        for i, wid in enumerate(current_window_ids):
            if i < num_slots:
                names[i]  = name_snapshot.get(wid)
                styles[i] = style_snapshot.get(wid)
                colors[i] = color_snapshot.get(wid)
                laffs[i]  = laff_snapshot.get(wid)
                max_laffs[i] = max_laff_snapshot.get(wid)
                beans[i]  = beans_snapshot.get(wid)
                bank[i]   = bank_snapshot.get(wid)
                tokens[i] = tokens_snapshot.get(wid)
    else:
        for i, (port, name) in enumerate(sorted(found_names.items())):
            if i < num_slots:
                names[i]  = name
                styles[i] = found_styles.get(port)
                colors[i] = found_colors.get(port)
                laffs[i]  = found_laff.get(port)
                max_laffs[i] = found_max_laff.get(port)
                beans[i]  = found_beans.get(port)
                bank[i]   = found_bank.get(port)
                tokens[i] = found_tokens.get(port)

    return names, styles, colors, laffs, max_laffs, beans, bank, tokens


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
