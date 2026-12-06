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
  (grant_request); nothing is injected;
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

from utils.webpanels.sites import TTRTRACKER, site

# Sites that read the game from their page.
LOCAL_ACCESS_SITES = (TTRTRACKER,)

# What a page may ask: the first today; Chrome 145 split it into the other two.
PERMISSION_NAMES = ("local-network-access", "local-network", "loopback-network")

SCRIPT_NAME = "ttmt-local-access"

_QT_PERMISSION_TYPES = ("LocalNetworkAccess", "LocalNetwork", "LoopbackNetwork")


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


def grant_request(permission, site_id: str) -> bool:
    """For a page's permissionRequested: grant a local-network request that
    comes from this site's own pages. True when it was granted; any other
    request is left for the caller (which denies it)."""
    kind = real_permission()
    if kind is None or not needs_local_access(site_id):
        return False
    try:
        if permission.permissionType() != kind:
            return False
        if not host_allowed(permission.origin().host(), hosts_for(site_id)):
            return False
        permission.grant()
        return True
    except Exception:  # noqa: BLE001
        return False


def install(profile, site_id: str) -> str:
    """Prepare ``profile`` (the QWebEngineProfile that shows ``site_id`` and
    nothing else) and say how: "none" (the site does not read the game),
    "qt-permission" (this Qt asks; route permissionRequested through
    grant_request) or "page-answer" (the script is installed). Safe to call
    again."""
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
