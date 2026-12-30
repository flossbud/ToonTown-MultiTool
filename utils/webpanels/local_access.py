"""Letting a site talk to the game on this computer, the same on every platform.

TTR Tracker has used GET /all.json to read the game from its own page.
The direct rules also allow a WebSocket on the bound Companion App port.
Whether a socket alone suffices for the live page remains to be checked.
The game still asks the player itself. Before it tries, the page asks the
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

import json
from typing import Iterable

from utils.webpanels import policy
from utils.webpanels.sites import TTRTRACKER

# Sites that read the game from their page.
LOCAL_ACCESS_SITES = (TTRTRACKER,)

# What a page may ask: the first today; Chrome 145 split it into the other two.
PERMISSION_NAMES = ("local-network-access", "local-network", "loopback-network")

SCRIPT_NAME = "ttmt-local-access"

_QT_PERMISSION_TYPES = ("LoopbackNetworkAccess", "LocalNetworkAccess")


def needs_local_access(site_id: str) -> bool:
    return site_id in LOCAL_ACCESS_SITES


def origins_for(site_id: str) -> tuple[str, ...]:
    return (policy.for_site(site_id).origin,) if needs_local_access(site_id) else ()


def script_source(origins: Iterable[str]) -> str:
    """JavaScript for document creation, main world. Does nothing on any
    page outside the allowed origins."""
    return """(() => {
  const origins = %s, names = %s;
  if (!origins.includes(location.origin)) return;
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
""" % (json.dumps(list(origins)), json.dumps(list(PERMISSION_NAMES)))


GAME_PORT_SCRIPT = "ttmt-game-port"
GAME_SOCKETS_SCRIPT = "ttmt-game-sockets"
GAME_PORT_VARIABLE = "__ttmtGamePort"
GAME_PORT_GUARD = "ttmt-game-port-guard"
PROFILE_GUARD = "ttmt-site-requests"

# Run in a page: hang up on the game (returns how many sockets were open), and
# how many are still open. See game_sockets_script().
HANG_UP = "(window.__ttmtHangUp ? window.__ttmtHangUp() : 0)"
STILL_OPEN = "(window.__ttmtGameSockets ? window.__ttmtGameSockets() : 0)"


def game_port_script(origins: Iterable[str], port) -> str:
    """JavaScript for document creation, main world: tell the site's own
    page which game is its toon's. A script of the page, as every toon's
    copy has another port. Qt 6.12 leaves a page's scripts (never the
    profile's) out of a document that the page itself brings back from
    another site, as a sign-in's return does; there the app says the port
    once the page has arrived."""
    return "if (%s.includes(location.origin)) window.%s = %s;" % (
        json.dumps(list(origins)), GAME_PORT_VARIABLE, _port_literal(port))


def game_sockets_script(origins: Iterable[str]) -> str:
    """JavaScript for document creation, main world, the same for every page
    of the profile: on the site's own pages a WebSocket to this computer goes
    through only for the page's port; one to any other port fails the way a
    closed port does. A page that has not been told its port yet leaves the
    answer to the network guard, which holds either way.

    The tracker's page opens every port from 1547 to 1554 at once and keeps
    whatever answers, so each toon's copy of the page would track every
    game. Bound like this, a toon's copy tracks that toon's game and
    nothing else. The port null binds the page to no game. The app changes
    the port of a live page through window.__ttmtGamePort.

    The script also keeps count of the page's sockets to the game, so the app
    can hang up before a page goes and wait for the game's answer (HANG_UP,
    STILL_OPEN). Seen live, 2026-12-06: both games of a session stopped
    accepting connections, from every program and until they were
    restarted, the second MultiTool quit with a tracker page connected to
    each. How a client leaves is the one thing in that MultiTool controls."""
    return """(() => {
  const origins = %s;
  if (!origins.includes(location.origin)) return;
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
    if (bound !== undefined && port !== bound) return new Refused(url);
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
""" % (json.dumps(list(origins)), GAME_PORT_VARIABLE)


def _port_literal(port) -> str:
    if port is None:
        return "null"
    return str(int(port))


_GUARD_TYPE = None


def _guard_type():
    """Load optional WebEngine bindings only when a page needs them."""
    global _GUARD_TYPE
    if _GUARD_TYPE is None:
        from PySide6.QtWebEngineCore import QWebEngineUrlRequestInterceptor

        class Guard(QWebEngineUrlRequestInterceptor):
            def __init__(self, owner, name, rules):
                super().__init__()
                self.rules = rules
                self.bindings = {}
                self.ports = frozenset()
                self.setObjectName(name)
                # Only setParent hands the Python interceptor to its Qt owner.
                self.setParent(owner)
                owner.setUrlRequestInterceptor(self)

            def interceptRequest(self, info):
                # Only read immutable policy and ports here. Calling back into
                # a page or profile while Qt waits for this can deadlock.
                try:
                    allowed = self.rules.allows(info, self.ports)
                except Exception:
                    allowed = False
                if not allowed:
                    info.block(True)

        _GUARD_TYPE = Guard
    return _GUARD_TYPE


def guard_profile(profile, rules):
    return _guard_type()(profile, PROFILE_GUARD, rules)


def guard_game_port(page, port):
    """First filter the shared profile to active ports, then each page to
    its own. Revoke before changing the profile, including on unload."""
    kind = _guard_type()
    shared = page.site_guard
    if shared is None or shared.rules.sid != TTRTRACKER:
        raise RuntimeError("Tracker profile guard missing")
    guard = page.findChild(kind, GAME_PORT_GUARD)
    if guard is None:
        guard = kind(page, GAME_PORT_GUARD, shared.rules)
    guard.ports = frozenset()
    shared.bindings.pop(id(guard), None)
    if port in policy.COMPANION_PORTS:
        shared.bindings[id(guard)] = port
    shared.ports = frozenset(shared.bindings.values())
    if port in shared.ports:
        guard.ports = frozenset((port,))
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
    prepare_game_script(page, site_id, port)
    return True


def prepare_game_script(page, site_id, port):
    """Only Tracker's own origin sees this value on its next document.
    Updating it does not grant the current document a network binding."""
    _put_script(page.scripts(), GAME_PORT_SCRIPT, game_port_script(origins_for(site_id), port))


def _put_script(scripts, name, source):
    from PySide6.QtWebEngineCore import QWebEngineScript
    for old in scripts.find(name):
        scripts.remove(old)
    script = QWebEngineScript()
    script.setName(name)
    script.setInjectionPoint(QWebEngineScript.DocumentCreation)
    script.setWorldId(QWebEngineScript.MainWorld)
    script.setRunsOnSubFrames(False)
    script.setSourceCode(source)
    scripts.insert(script)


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
    scripts = profile.scripts()
    _put_script(scripts, GAME_SOCKETS_SCRIPT, game_sockets_script(origins_for(site_id)))
    if real_permission() is not None:
        return "qt-permission"
    _put_script(scripts, SCRIPT_NAME, script_source(origins_for(site_id)))
    return "page-answer"
