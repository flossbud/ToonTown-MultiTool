"""A site that reads the game from its own page (TTR Tracker) is told it may
reach apps on this device; no other page is. The second half loads real
pages in the embedded browser and is skipped where there is none."""
import json
import os
import time
import threading
from types import SimpleNamespace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("TTMT_NO_VENV_REEXEC", "1")

import pytest

from utils.webpanels import local_access as la
from utils.webpanels.sites import TOONHQ, TTRTRACKER


def test_only_tracker_reads_the_game():
    assert la.needs_local_access(TTRTRACKER)
    assert not la.needs_local_access(TOONHQ)
    assert la.origins_for(TTRTRACKER) == ("https://ttrtracker.com",)
    assert la.origins_for(TOONHQ) == ()


@pytest.mark.parametrize("host, allowed", [
    ("ttrtracker.com", True), ("www.ttrtracker.com", False), ("TTRTracker.com.", False),
    ("ttrtracker.com.evil.example", False), ("notttrtracker.com", False),
    ("toonhq.org", False), ("", False), (None, False),
])
def test_the_answer_is_for_the_sites_own_hosts(host, allowed):
    from PySide6.QtCore import QUrl
    assert la.policy.for_site(TTRTRACKER).owns(QUrl("https://" + (host or ""))) is allowed


def test_the_script_names_its_hosts_and_the_one_question():
    source = la.script_source(("https://ttrtracker.com",))
    assert '["https://ttrtracker.com"]' in source
    assert "local-network-access" in source
    for other in ("geolocation", "notifications", "camera", "microphone", "clipboard"):
        assert other not in source


def test_a_qt_with_the_permission_gets_no_script(monkeypatch):
    monkeypatch.setattr(la, "real_permission", lambda: "LoopbackNetworkAccess")
    put = []
    monkeypatch.setattr(la, "_put_script", lambda scripts, name, source: put.append(name))
    assert la.install(SimpleNamespace(scripts=list), TTRTRACKER) == "qt-permission"
    assert put == [la.GAME_SOCKETS_SCRIPT]      # no answer to the permission question


# -- real pages ---------------------------------------------------------------

pytest.importorskip("PySide6.QtWebEngineCore")

PAGE = b"""<!doctype html><title>pending</title><script>
(async () => {
  const out = [];
  for (const name of ['local-network-access', 'geolocation']) {
    try { out.push(name + '=' + (await navigator.permissions.query({name})).state); }
    catch (e) { out.push(name + '=error'); }
  }
  document.title = 'done ' + out.join(' ');
})();
</script>"""


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(PAGE)))
        self.end_headers()
        self.wfile.write(PAGE)

    def log_message(self, *_a):
        pass


@pytest.fixture
def server():
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield httpd.server_address[1]
    httpd.shutdown()


def _delete_now(qapp, obj):
    from PySide6.QtCore import QEvent
    obj.deleteLater()
    qapp.sendPostedEvents(None, QEvent.DeferredDelete)


def _title_after_load(qapp, profile, url):
    from PySide6.QtCore import QEventLoop, QTimer, QUrl
    from PySide6.QtWebEngineCore import QWebEnginePage
    page = QWebEnginePage(profile)
    loop = QEventLoop()
    page.titleChanged.connect(lambda t: t.startswith("done") and loop.quit())
    QTimer.singleShot(20000, loop.quit)
    page.load(QUrl(url))
    loop.exec()
    title = page.title()
    _delete_now(qapp, page)
    return title


def test_the_sites_page_is_told_granted_and_another_page_is_not(qapp, server, monkeypatch):
    """Two names for the same local server stand in for two sites: the
    profile is prepared for 127.0.0.1 only."""
    from PySide6.QtWebEngineCore import QWebEngineProfile
    if la.real_permission() is not None:
        pytest.skip("this Qt asks through permissionRequested")
    monkeypatch.setattr(la, "origins_for", lambda _site: (f"http://127.0.0.1:{server}",))
    profile = QWebEngineProfile()                         # off the record
    assert la.install(profile, TTRTRACKER) == "page-answer"
    assert la.install(profile, TTRTRACKER) == "page-answer"      # again: still one script
    assert len(profile.scripts().find(la.SCRIPT_NAME)) == 1

    ours = _title_after_load(qapp, profile, f"http://127.0.0.1:{server}/")
    other = _title_after_load(qapp, profile, f"http://localhost:{server}/")

    assert "local-network-access=granted" in ours
    assert "local-network-access=granted" not in other
    # The one question only: every other permission keeps the engine's answer.
    assert ours.split("geolocation=")[1] == other.split("geolocation=")[1]
    _delete_now(qapp, profile)


def test_a_site_that_does_not_read_the_game_gets_no_script(qapp):
    from PySide6.QtWebEngineCore import QWebEngineProfile
    profile = QWebEngineProfile()
    assert la.install(profile, TOONHQ) == "none"
    assert profile.scripts().find(la.SCRIPT_NAME) == []
    assert profile.scripts().find(la.GAME_SOCKETS_SCRIPT) == []
    _delete_now(qapp, profile)


def test_binding_is_only_for_a_site_that_reads_the_game():
    assert la.bind_game_port(object(), TOONHQ, 1547) is False
    source = la.game_port_script(("https://ttrtracker.com",), 1548)
    assert '"https://ttrtracker.com"' in source and "window.__ttmtGamePort = 1548;" in source
    assert "window.__ttmtGamePort = null;" in la.game_port_script(("https://ttrtracker.com",), None)
    assert la.set_game_port_source(1549) == "window.__ttmtGamePort = 1549;"
    assert la.set_game_port_source(None) == "window.__ttmtGamePort = null;"


def test_a_bound_page_reaches_its_own_game_and_no_other(qapp, server, monkeypatch):
    """Two listeners stand in for two games. The page tries both, as the
    tracker's does; only the one it is bound to is ever connected to."""
    import socket
    from PySide6.QtCore import QUrl
    from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile

    games, hits = [], {}
    for _ in range(2):
        sock = socket.socket(); sock.bind(("127.0.0.1", 0)); sock.listen(4); sock.settimeout(0.05)
        games.append(sock); hits[sock.getsockname()[1]] = 0
    mine, other = (g.getsockname()[1] for g in games)
    rules = la.policy.Rules(TTRTRACKER, f"http://127.0.0.1:{server}")
    monkeypatch.setattr(la.policy, "for_site", lambda sid: rules)
    monkeypatch.setattr(la.policy, "COMPANION_PORTS", (mine, other))
    profile = QWebEngineProfile()
    guard = la.guard_profile(profile, rules)
    page = QWebEnginePage(profile)
    page.site_guard = guard
    la.install(profile, TTRTRACKER)
    assert la.bind_game_port(page, TTRTRACKER, mine) is True
    done = []
    page.loadFinished.connect(done.append)
    page.load(QUrl(f"http://127.0.0.1:{server}/"))
    answers = []
    script = """(() => { window.__r = {};
      for (const p of [%d, %d]) { const w = new WebSocket('ws://127.0.0.1:' + p);
        window.__r[p] = 'pending';
        w.onerror = () => { window.__r[p] = (w instanceof EventTarget && !(w instanceof WebSocket)) ? 'refused' : 'network'; }; }
      return true; })()""" % (mine, other)
    deadline = time.monotonic() + 20
    started = False
    try:
        while time.monotonic() < deadline and not (hits[mine] and answers and answers[-1].get(str(other)) == 'refused'):
            qapp.processEvents()
            if done and not started:
                started = True
                page.runJavaScript(script, 0, lambda _v: None)
            if started:
                page.runJavaScript("JSON.stringify(window.__r || {})", 0,
                                   lambda v: answers.append(json.loads(v or "{}")))
            for sock in games:
                try:
                    conn, _addr = sock.accept()
                except OSError:
                    continue
                hits[sock.getsockname()[1]] += 1
                conn.close()
        result = dict(answers[-1]) if answers else {}   # before the page goes
    finally:
        for sock in games:
            sock.close()
        _delete_now(qapp, page)
        _delete_now(qapp, profile)
    assert hits[mine] >= 1, "the page never reached its own game"
    assert hits[other] == 0, "the page reached another toon's game"
    assert result.get(str(other)) == 'refused'
