"""Letting a site talk to the game on this computer, the same on every platform.

TTR Tracker reads the game from its own page: it opens a WebSocket to the
game's Companion App port on this machine (ws://localhost:1547 and up), and
the game then asks the player itself. Before it tries, the page asks the
browser whether it may reach "apps on this device"
(navigator.permissions.query, name "local-network-access") and gives up when
the answer is "denied".

A desktop browser answers that from a switch the player sets for the site.
An embedded Qt WebEngine has no such switch on any platform
(QWebEnginePermission.PermissionType has no local-network entry up to Qt
6.12), so the engine's default answers for it. Measured against the real
site, 2026-12-06:

- Qt 6.8 (Chromium 122, what the packaged builds carry): the question is
  unknown and fails; the page carries on and tries.
- Qt 6.11 and 6.12 (Chromium 140): the answer is "denied" although nothing
  blocks the connection; the page stops at "Allow in your browser: Blocked".
  No Chromium switch changes that answer.

Here the switch is MultiTool's own: the player turning the site on in
MultiTool is the consent, and the answer the page gets is made to match what
this browser really does, for that site's own pages only:

- a Qt that does have a local-network permission type is asked properly
  (the engine grants it: engine_qt.QtWebPanels.handle_permission); nothing
  is injected;
- otherwise one script, run before the page's own scripts, answers "granted"
  to that single question when, and only when, the page is the site's.

Every other page keeps the engine's own answer. The game keeps its own
prompt either way. With the script the page connected to a running game on
Chromium 140 and showed its toon.

One mechanism, inside the engine, so Windows, macOS and Linux behave alike.
Not covered, on purpose: Chromium 147 and later refuse the WebSocket itself
without the permission (Chrome 142 began with other requests). A Qt built on
one of those needs the real permission type; real_permission() is where
that shows up, and until such a Qt exists there is nothing to grant.
"""
from __future__ import annotations

import ipaddress
import json
from typing import Iterable

from utils.webpanels.sites import TTRTRACKER, site

# Sites that read the game from their page.
LOCAL_ACCESS_SITES = (TTRTRACKER,)

# What a page may ask: the first today; Chrome 145 split it into the other two.
PERMISSION_NAMES = ("local-network-access", "local-network", "loopback-network")

SCRIPT_NAME = "ttmt-local-access"

_QT_PERMISSION_TYPES = ("LoopbackNetworkAccess", "LocalNetworkAccess")


def needs_local_access(site_id: str) -> bool:
    return site_id in LOCAL_ACCESS_SITES


def hosts_for(site_id: str) -> tuple[str, ...]:
    """The hosts whose pages get the answer: the site's own, nothing else."""
    return (site(site_id).host,) if needs_local_access(site_id) else ()


def host_allowed(hostname: str, hosts: Iterable[str]) -> bool:
    """True for one of ``hosts`` or a subdomain of one. The script below
    applies the same rule in the page."""
    name = (hostname or "").lower().rstrip(".")
    return any(name == h or name.endswith("." + h) for h in hosts)


def script_source(hosts: Iterable[str]) -> str:
    """JavaScript for document creation, main world. Does nothing on any
    page whose host is not one of ``hosts``."""
    hosts = [h.lower() for h in hosts]
    return """(() => {
  const hosts = %s, names = %s;
  const here = (location.hostname || '').toLowerCase().replace(/\\.$/, '');
  if (location.protocol !== 'https:' && location.protocol !== 'http:') return;
  if (!hosts.some((h) => here === h || here.endsWith('.' + h))) return;
  const perms = navigator.permissions;
  if (!perms || typeof perms.query !== 'function') return;
  const ask = perms.query.bind(perms);
  const granted = (name) => {
    const status = new EventTarget();
    Object.defineProperties(status, {
      name: { value: name, enumerable: true },
      state: { value: 'granted', enumerable: true },
      onchange: { value: null, writable: true, enumerable: true },
    });
    return status;
  };
  perms.query = (descriptor) => (descriptor && names.includes(descriptor.name))
    ? Promise.resolve(granted(descriptor.name))
    : ask(descriptor);
})();
""" % (json.dumps(hosts), json.dumps(list(PERMISSION_NAMES)))


GAME_PORT_SCRIPT = "ttmt-game-port"
GAME_PORT_VARIABLE = "__ttmtGamePort"
GAME_PORT_GUARD = "ttmt-game-port-guard"
ANY_GAME = "any"       # a page bound to no particular game: every port goes through
COMPANION_PORTS = range(1547, 1555)     # the game's Companion App ports

# Run in a page: hang up on the game (returns how many sockets were open), and
# how many are still open. See game_port_script().
HANG_UP = "(window.__ttmtHangUp ? window.__ttmtHangUp() : 0)"
STILL_OPEN = "(window.__ttmtGameSockets ? window.__ttmtGameSockets() : 0)"


def game_port_script(hosts: Iterable[str], port) -> str:
    """JavaScript for document creation, main world: on the site's own pages
    a WebSocket to this computer goes through only for ``port``; one to any
    other port fails the way a closed port does.

    The tracker's page opens every port from 1547 to 1554 at once and keeps
    whatever answers, so each toon's copy of the page would track every
    game. Bound like this, a toon's copy tracks that toon's game and
    nothing else. ``port`` None binds the page to no game, ANY_GAME to none
    in particular. The app changes the port of a live page through
    window.__ttmtGamePort.

    The script also keeps count of the page's sockets to the game, so the app
    can hang up before a page goes and wait for the game's answer (HANG_UP,
    STILL_OPEN). Seen live, 2026-12-06: both games of a session stopped
    accepting connections, from every program and until they were
    restarted, the second MultiTool quit with a tracker page connected to
    each. How a client leaves is the one thing in that MultiTool controls."""
    hosts = [h.lower() for h in hosts]
    return """(() => {
  const hosts = %s;
  const here = (location.hostname || '').toLowerCase().replace(/\\.$/, '');
  if (location.protocol !== 'https:' && location.protocol !== 'http:') return;
  if (!hosts.some((h) => here === h || here.endsWith('.' + h))) return;
  window.%s = %s;
  const Real = window.WebSocket;
  if (typeof Real !== 'function') return;
  const localPort = (url) => {
    try {
      const u = new URL(url, location.href);
      const local = ['localhost', '127.0.0.1', '[::1]'].includes(u.hostname);
      return local && (u.protocol === 'ws:' || u.protocol === 'wss:') ? Number(u.port) : null;
    } catch (e) { return null; }
  };
  class Refused extends EventTarget {
    constructor(url) {
      super();
      this.url = String(url); this.readyState = 0; this.protocol = ''; this.extensions = '';
      this.bufferedAmount = 0; this.binaryType = 'blob';
      this.onopen = this.onmessage = this.onerror = this.onclose = null;
      setTimeout(() => {
        this.readyState = 3;
        const error = new Event('error');
        this.dispatchEvent(error); if (this.onerror) this.onerror(error);
        const close = new CloseEvent('close', { code: 1006, reason: '', wasClean: false });
        this.dispatchEvent(close); if (this.onclose) this.onclose(close);
      }, 0);
    }
    send() { throw new DOMException('Still in CONNECTING state.', 'InvalidStateError'); }
    close() { this.readyState = 3; }
  }
  const open = new Set();
  window.__ttmtGameSockets = () => open.size;
  window.__ttmtHangUp = () => {
    const n = open.size;
    for (const socket of Array.from(open)) { try { socket.close(1000); } catch (e) {} }
    return n;
  };
  function Bound(url, protocols) {
    const port = localPort(url);
    if (port === null) return protocols === undefined ? new Real(url) : new Real(url, protocols);
    const bound = window.%s;
    if (bound !== 'any' && port !== bound) return new Refused(url);
    const socket = protocols === undefined ? new Real(url) : new Real(url, protocols);
    open.add(socket);
    socket.addEventListener('close', () => open.delete(socket));
    return socket;
  }
  Bound.prototype = Real.prototype;
  for (const k of ['CONNECTING', 'OPEN', 'CLOSING', 'CLOSED']) {
    Bound[k] = Real[k]; Refused[k] = Real[k]; Refused.prototype[k] = Real[k];
  }
  window.WebSocket = Bound;
})();
""" % (json.dumps(hosts), GAME_PORT_VARIABLE, _port_literal(port), GAME_PORT_VARIABLE)


def _port_literal(port) -> str:
    if port is None:
        return "null"
    return json.dumps(ANY_GAME) if port == ANY_GAME else str(int(port))


def this_computer(host: str) -> bool:
    """A host name or address that reaches this computer: localhost and its
    subdomains, any loopback address (127.0.0.0/8, ::1, IPv4-mapped), and
    the unspecified address, which reaches it too."""
    h = (host or "").strip().lower().rstrip(".")
    if h.startswith("[") and h.endswith("]"):
        h = h[1:-1]
    if h == "localhost" or h.endswith(".localhost"):
        return True
    try:
        ip = ipaddress.ip_address(h)
    except ValueError:
        return False
    if ip.version == 6 and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return ip.is_loopback or ip.is_unspecified


def game_request_allowed(host: str, port, bound) -> bool:
    """May a tracker page bound to ``bound`` (a port; None: no game;
    ANY_GAME) send a request to ``host``:``port``? Only a request to this
    computer on a Companion port is ever refused: it goes through for the
    bound port, for none when bound is None, for all with ANY_GAME. Nothing
    else the page loads is touched."""
    try:
        port = int(port)
    except (TypeError, ValueError):
        return True
    if port not in COMPANION_PORTS or not this_computer(host):
        return True
    if bound == ANY_GAME:
        return True
    return bound is not None and port == int(bound)


_GUARD_TYPE = None


def _guard_type():
    """The page's network guard (made on first use: nothing of QtWebEngine
    is imported with this module)."""
    global _GUARD_TYPE
    if _GUARD_TYPE is None:
        from PySide6.QtWebEngineCore import QWebEngineUrlRequestInterceptor

        class GamePortGuard(QWebEngineUrlRequestInterceptor):
            """Blocks what game_request_allowed() refuses before it leaves
            the page: fetch, XHR, workers' requests and WebSocket handshakes
            alike. The page's script gives the page a clean refusal for its
            WebSockets; this is what makes the binding true. A child of its
            page, so it lives and goes with it."""

            def __init__(self, port):
                super().__init__()
                self.setObjectName(GAME_PORT_GUARD)
                self.port = port

            def interceptRequest(self, info):
                url = info.requestUrl()
                if not game_request_allowed(url.host(), url.port(), self.port):
                    info.block(True)

        _GUARD_TYPE = GamePortGuard
    return _GUARD_TYPE


def guard_game_port(page, port):
    """Install the page's guard, or point the one it has at ``port``. The
    next request the page makes is held to it, without a reload."""
    kind = _guard_type()
    guard = page.findChild(kind, GAME_PORT_GUARD)
    if guard is None:
        guard = kind(port)
        # setParent, not the constructor's parent: only setParent hands a
        # Python-made interceptor to its parent (seen on PySide6 6.8 and
        # 6.11; otherwise Python deletes it with the last reference).
        guard.setParent(page)
        page.setUrlRequestInterceptor(guard)
    else:
        guard.port = port
    return guard


def bind_game_port(page, site_id: str, port) -> bool:
    """Bind ``page`` (one toon's copy of ``site_id``; the copies share a
    profile, so the script and the guard are the page's own) to the game on
    ``port`` (None: to no game). False when the site does not read the game:
    other sites' pages get neither. The network guard holds from the next
    request; the script from the next load (a loaded page is told through
    set_game_port_source())."""
    if not needs_local_access(site_id):
        return False
    guard_game_port(page, port)
    from PySide6.QtWebEngineCore import QWebEngineScript
    scripts = page.scripts()
    for old in scripts.find(GAME_PORT_SCRIPT):
        scripts.remove(old)
    script = QWebEngineScript()
    script.setName(GAME_PORT_SCRIPT)
    script.setInjectionPoint(QWebEngineScript.DocumentCreation)
    script.setWorldId(QWebEngineScript.MainWorld)
    script.setRunsOnSubFrames(False)
    script.setSourceCode(game_port_script(hosts_for(site_id), port))
    scripts.insert(script)
    return True


def set_game_port_source(port) -> str:
    """JavaScript that gives a loaded page its new port."""
    return "window.%s = %s;" % (GAME_PORT_VARIABLE, _port_literal(port))


def real_permission():
    """Qt's own permission type for reaching local apps, or None when this
    Qt has none (every release up to 6.12)."""
    try:
        from PySide6.QtWebEngineCore import QWebEnginePermission
    except Exception:  # noqa: BLE001 (no engine, or one older than 6.8)
        return None
    kinds = QWebEnginePermission.PermissionType
    for name in _QT_PERMISSION_TYPES:
        kind = getattr(kinds, name, None)
        if kind is not None:
            return kind
    return None


def install(profile, site_id: str) -> str:
    """Prepare ``profile`` (the QWebEngineProfile that shows ``site_id`` and
    nothing else) and say how: "none" (the site does not read the game),
    "qt-permission" (this Qt asks; the engine's permission handler grants
    it) or "page-answer" (the script is installed). Safe to call again."""
    if not needs_local_access(site_id):
        return "none"
    if real_permission() is not None:
        return "qt-permission"
    from PySide6.QtWebEngineCore import QWebEngineScript
    scripts = profile.scripts()
    for old in scripts.find(SCRIPT_NAME):
        scripts.remove(old)
    script = QWebEngineScript()
    script.setName(SCRIPT_NAME)
    script.setInjectionPoint(QWebEngineScript.DocumentCreation)
    script.setWorldId(QWebEngineScript.MainWorld)
    script.setRunsOnSubFrames(False)
    script.setSourceCode(script_source(hosts_for(site_id)))
    scripts.insert(script)
    return "page-answer"
