"""No network. The controls in the engine tests exercise the same rules in Qt."""
from types import SimpleNamespace

from PySide6.QtCore import QUrl
import pytest

from utils.webpanels.sites import TOONHQ, TTRTRACKER, BIGBRAINTOWN, site

TRACKER = "https://ttrtracker.com"
MINE = "http://localhost:1547/all.json"


@pytest.mark.parametrize("target", [
    "http://localhost/", "http://LOCALHOST./", "https://www.localhost/",
    "http://printer", "http://printer.local/", "https://foo.home.arpa/",
    "https://router.lan", "http://ip6-localhost", "http://foo.internal",
    "http://127.1/", "https://2130706433", "http://0177.0.0.1/", "http://0x7f000001",
    "http://0.0.0.0", "http://10.2.3.4", "http://100.64.0.1", "https://172.17.2.1",
    "https://192.168.8.1", "http://169.254.1.2/", "http://224.0.0.1",
    "http://[::1]", "http://[::]", "http://[fc00::1]", "http://[fe80::1]",
    "http://[::ffff:127.0.0.1]", "http://[::127.0.0.1]", "http://[64:ff9b::7f00:1]",
    "http://[2002:7f00:1::]", "http://[ff02::1]", "file:///tmp/pic", "mailto:x@example.org", "xyz://example.org/",
    "https://user@external.example/", "https://example.org@localhost/",
])
def test_external_handoff_refuses_local_and_non_web_targets(monkeypatch, target):
    from utils.webpanels import engine_qt
    opened = []
    monkeypatch.setattr(engine_qt, "open_url", lambda s: opened.append(s) or True)
    engine_qt._new_window(SimpleNamespace(requestedUrl=lambda: QUrl(target), isUserInitiated=lambda: True))
    assert opened == []


def request(url, kind="ResourceTypeXhr", method="GET", top=TRACKER, origin=TRACKER):
    return SimpleNamespace(
        requestUrl=lambda: QUrl(url), resourceType=lambda: SimpleNamespace(name=kind),
        requestMethod=lambda: method.encode(), firstPartyUrl=lambda: QUrl(top),
        initiator=lambda: QUrl(origin))


@pytest.mark.parametrize("sid", [TOONHQ, TTRTRACKER, BIGBRAINTOWN])
def test_every_profile_restricts_pages_and_workers_but_allows_public_resources(sid):
    from utils.webpanels import policy
    rules = policy.for_site(sid)
    host = site(sid).host
    assert rules.owns(QUrl(f"https://{host}:443/welcome?q=1#x"))
    for url in (f"http://{host}/", f"https://{host}:8443", f"https://test.{host}",
                f"https://user@{host}", "https://discord.com/login"):
        assert not rules.owns(QUrl(url))
    cdn = "https://cdn.example.org/image.png"
    assert rules.allows(request(cdn, "ResourceTypeImage"), ())
    assert rules.allows(request("wss://example.org/", "ResourceTypeWebSocket"), ())
    assert not rules.allows(request(cdn, "ResourceTypeMainFrame"), ())
    for kind in ("ResourceTypeServiceWorker", "ResourceTypeSharedWorker"):
        assert not rules.allows(request(site(sid).start_url, kind), ())
    for url in ("file:///tmp/x", "ws://127.0.0.1:4500", "http://foo.local", "http://192.168.1.100"):
        assert not rules.allows(request(url), (1547,))
    assert rules.allows(request(MINE), (1547,)) == (sid == TTRTRACKER)


@pytest.mark.parametrize("http,ws", [(False, False), (True, False), (False, True), (True, True)])
def test_both_tracker_routes_require_own_port_and_exact_origins(http, ws):
    from dataclasses import replace
    from utils.webpanels import policy
    rules = replace(policy.for_site(TTRTRACKER), http=http, websocket=ws)
    for host in ("127.0.0.1", "[::1]", "localhost"):
        assert rules.allows(request(f"http://{host}:1547/all.json"), (1547,)) == http
        assert rules.allows(request(f"ws://{host}:1547/", "ResourceTypeWebSocket"), (1547,)) == ws
    assert rules.allows(request(MINE, method="OPTIONS"), (1547,)) == http
    for wrong in ("", "https://toonhq.org", "http://ttrtracker.com", TRACKER + ":444", "null"):
        assert not rules.allows(request(MINE, top=wrong), (1547,))
        assert not rules.allows(request(MINE, origin=wrong), (1547,))
    for denied in (request(MINE, method="POST"), request(MINE, "ResourceTypeImage"),
                   request(MINE + "?token=x"), request(MINE + "/extra"),
                   request(MINE.replace("localhost", "127.0.0.2")),
                   request(MINE.replace("1547", "1555"))):
        assert not rules.allows(denied, (1547, 1555))
    assert not rules.allows(request(MINE), (1548,))
    assert not rules.allows(request(MINE), ())


def test_a_link_from_the_appimage_opens_without_our_bundled_libraries(monkeypatch):
    """Qt's own openUrl hands xdg-open our library folder: nothing opens and Qt says it did."""
    import sys
    from utils import open_url
    from utils.webpanels import engine_qt
    ran = []
    monkeypatch.setattr(open_url.sys, "platform", "linux")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setenv("LD_LIBRARY_PATH", "/tmp/_MEIxxx")
    monkeypatch.delenv("LD_LIBRARY_PATH_ORIG", raising=False)
    monkeypatch.setattr(open_url, "in_flatpak", lambda: False)
    monkeypatch.setattr(open_url.subprocess, "Popen", lambda args, env, **_: ran.append((args[1:], env)))
    assert engine_qt._open_external(QUrl("https://example.org/a%20b"))
    assert ran[0][0] == ["https://example.org/a%20b"] and "LD_LIBRARY_PATH" not in ran[0][1]


PROJECT = "hjiywpgsjgjcbdssanko.supabase.co"


@pytest.mark.parametrize("url", [
    "https://discord.com/login?redirect_to=x",
    "https://discord.com:443/channels/@me",
    f"https://{PROJECT}/auth/v1/authorize?provider=discord&redirect_to=x",
    f"https://{PROJECT}/auth/v1/callback?code=fake&state=fake",
])
def test_only_tracker_can_show_the_sign_in_pages_without_giving_them_game_access(url):
    from utils.webpanels import policy

    for sid in (TTRTRACKER, TOONHQ, BIGBRAINTOWN):
        rules = policy.for_site(sid)
        assert rules.allows(request(url, "ResourceTypeMainFrame"), ()) == (sid == TTRTRACKER)
        assert not rules.owns(QUrl(url))
        for origin, top in [(TRACKER, url), (url, TRACKER), (url, url)]:
            for dest, kind in [(MINE, "ResourceTypeXhr"),
                               ("ws://localhost:1547/", "ResourceTypeWebSocket")]:
                assert not rules.allows(request(dest, kind, top=top, origin=origin), (1547,))


@pytest.mark.parametrize("url", [
    "http://discord.com/", "https://discord.com:8443", "https://@discord.com/",
    "https://user@discord.com/", "https://discord.com./", "https://m.discord.com/",
    "https://discord.com.example.org/", "https://discordapp.com/",
    "https://another.supabase.co/auth/v1/authorize", f"https://x.{PROJECT}/auth/v1/callback",
    f"https://{PROJECT}/", f"https://{PROJECT}/auth/v1/authorize/",
    f"https://{PROJECT}/auth/v1%2Fauthorize", f"https://{PROJECT}/auth/v1/callback/extra",
    f"https://{PROJECT}:445/auth/v1/callback", f"http://{PROJECT}/auth/v1/callback",
    f"https://x@{PROJECT}/auth/v1/callback",
])
def test_tracker_sign_in_is_exact_on_both_hosts_and_project_paths(url):
    from utils.webpanels import policy

    rules = policy.for_site(TTRTRACKER)
    assert not rules.allows(request(url, "ResourceTypeMainFrame"), (1547,))
