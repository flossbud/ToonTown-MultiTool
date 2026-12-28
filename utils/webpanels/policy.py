"""Direct checks shared by every site profile and each Tracker page.

Chromium 130 and 140 can follow any number of redirects before Qt asks
again, including requests that carry data. Neither interceptor sees all
DNS results, FedCM, WebRTC, WebTransport or existing worker activity.
Refuse shared and service worker scripts here. Previously installed service
workers can still run from cache.
Chromium 140's separate address check stays off because Qt
denies Tracker's HTTP permission unconditionally. Chromium 130 lacks it.
"""
from __future__ import annotations

from dataclasses import dataclass
import ipaddress
import re

from PySide6.QtCore import QUrl

from utils.webpanels.sites import TTRTRACKER, site

COMPANION_PORTS = range(1547, 1555)
_TRACKER_PROJECT = "hjiywpgsjgjcbdssanko.supabase.co"
_SIGN_IN_PATHS = ("/auth/v1/authorize", "/auth/v1/callback")
_GAME_HOSTS = ("localhost", "127.0.0.1", "::1")
_LOCAL = (".localhost", ".local", ".localdomain", ".home", ".lan", ".internal",
          ".intranet", ".corp", ".arpa", ".onion")
_WORKERS = ("ResourceTypeSharedWorker", "ResourceTypeServiceWorker",
            "ResourceTypeNavigationPreloadMainFrame", "ResourceTypeNavigationPreloadSubFrame")
_EMBEDDED = tuple(map(ipaddress.ip_network, (
    "::/96", "64:ff9b::/96", "64:ff9b:1::/48", "2001::/32", "2002::/16",
)))


def public_host(host: str) -> bool:
    """Classify a parsed host without performing a DNS lookup."""
    host = host.lower().rstrip(".")
    if not host or "%" in host:
        return False
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        # QUrl normalises most alternate numeric spellings. Never treat
        # ambiguous numeric forms or a single-label name as a public host.
        return ("." in host and ":" not in host and not host.endswith(_LOCAL)
                and not re.fullmatch(r"(?:0x[0-9a-f]+|[0-9]+)", host.split(".")[-1]))
    if ip.version == 6 and (ip.ipv4_mapped or any(ip in net for net in _EMBEDDED)):
        return False
    return (ip.is_global and not ip.is_multicast and not ip.is_reserved
            and not (ip.version == 6 and ip.is_site_local))


def _web(url):
    return url.isValid() and bool(url.host()) and "@" not in url.authority()


def external(url: QUrl) -> bool:
    return _web(url) and url.scheme() in ("http", "https") and public_host(url.host())


def tracker_login_link(url: QUrl) -> bool:
    """Never send a refused login hop or return to the desktop browser."""
    if url.path() in _SIGN_IN_PATHS:
        return True
    for fields in (url.query(QUrl.FullyDecoded), url.fragment(QUrl.FullyDecoded)):
        if re.search(r"(?:^|[?&#])(?:code|state|access_token|refresh_token|id_token|redirect_uri|redirect_to|response_type)=",
                     fields, re.IGNORECASE):
            return True
    return False


@dataclass(frozen=True)
class Rules:
    sid: str
    origin: str
    # Independent switches. A WebSocket-only Tracker still needs a live check.
    http: bool = True
    websocket: bool = True

    def owns(self, url):
        if not _web(url):
            return False
        root = QUrl(self.origin)
        default = 443 if root.scheme() == "https" else 80
        return (url.scheme() == root.scheme() and url.host() == root.host()
                and url.port(default) == root.port(default))

    def page_allowed(self, url):
        """Extra top pages in Tracker never count as the game's own origin."""
        if self.owns(url):
            return True
        if (self.sid != TTRTRACKER or not _web(url) or url.scheme() != "https"
                or url.port(443) != 443):
            return False
        return (url.host() == "discord.com"
                or (url.host() == _TRACKER_PROJECT and url.path(QUrl.FullyEncoded) in _SIGN_IN_PATHS))

    def allows(self, info, ports):
        kind = info.resourceType().name
        if kind in _WORKERS:
            return False
        url = info.requestUrl()
        if kind == "ResourceTypeMainFrame":
            return self.page_allowed(url)
        if url.scheme() in ("data", "blob", "about"):
            return True
        if not _web(url) or url.scheme() not in ("http", "https", "ws", "wss"):
            return False
        if self.owns(url):
            return True
        if not self.sid:  # The off-the-record self-check needs just its own server.
            return False
        if public_host(url.host()):
            return True
        # Qt reports the top page as every WebSocket's initiator. The
        # port check holds, but a foreign frame inside Tracker can use
        # that same port. The HTTP initiator distinguishes those frames.
        if (self.sid != TTRTRACKER or url.host() not in _GAME_HOSTS
                or url.port() not in COMPANION_PORTS or url.port() not in ports
                or not self.owns(info.firstPartyUrl()) or not self.owns(info.initiator())):
            return False
        method = bytes(info.requestMethod())
        if kind == "ResourceTypeWebSocket":
            return self.websocket and url.scheme() == "ws" and method == b"GET"
        return (self.http and url.scheme() == "http" and kind == "ResourceTypeXhr"
                and method in (b"OPTIONS", b"GET") and url.path() == "/all.json"
                and not url.hasQuery() and not url.hasFragment())


def for_site(sid):
    return Rules(sid, "https://" + site(sid).host)
