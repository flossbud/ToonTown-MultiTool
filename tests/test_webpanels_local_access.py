"""A site that reads the game from its own page (TTR Tracker) is told it may
reach apps on this device; no other page is. The second half loads real
pages in the embedded browser and is skipped where there is none."""
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("TTMT_NO_VENV_REEXEC", "1")

import pytest

from utils.webpanels import local_access as la
from utils.webpanels.sites import TOONHQ, TTRTRACKER


def test_only_tracker_reads_the_game():
    assert la.needs_local_access(TTRTRACKER)
    assert not la.needs_local_access(TOONHQ)
    assert la.hosts_for(TTRTRACKER) == ("ttrtracker.com",)
    assert la.hosts_for(TOONHQ) == ()


@pytest.mark.parametrize("host, allowed", [
    ("ttrtracker.com", True), ("www.ttrtracker.com", True), ("TTRTracker.com.", True),
    ("ttrtracker.com.evil.example", False), ("notttrtracker.com", False),
    ("toonhq.org", False), ("", False), (None, False),
])
def test_the_answer_is_for_the_sites_own_hosts(host, allowed):
    assert la.host_allowed(host, ("ttrtracker.com",)) is allowed


def test_the_script_names_its_hosts_and_the_one_question():
    source = la.script_source(("ttrtracker.com",))
    assert '["ttrtracker.com"]' in source
    assert "local-network-access" in source
    for other in ("geolocation", "notifications", "camera", "microphone", "clipboard"):
        assert other not in source


class _Permission:
    def __init__(self, kind, host):
        self._kind, self._host, self.granted = kind, host, False

    def permissionType(self): return self._kind
    def origin(self): return type("U", (), {"host": lambda _s: self._host})()
    def grant(self): self.granted = True


def test_a_qt_with_the_permission_is_asked_properly(monkeypatch):
    monkeypatch.setattr(la, "real_permission", lambda: "LNA")
    ours = _Permission("LNA", "ttrtracker.com")
    assert la.grant_request(ours, TTRTRACKER) and ours.granted
    for request, site_id in ((_Permission("LNA", "toonhq.org"), TTRTRACKER),
                             (_Permission("LNA", "ttrtracker.com"), TOONHQ),
                             (_Permission("Geolocation", "ttrtracker.com"), TTRTRACKER)):
        assert not la.grant_request(request, site_id)
        assert not request.granted


def test_a_qt_without_the_permission_grants_nothing_by_request(monkeypatch):
    monkeypatch.setattr(la, "real_permission", lambda: None)
    request = _Permission("LNA", "ttrtracker.com")
    assert not la.grant_request(request, TTRTRACKER) and not request.granted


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
    monkeypatch.setattr(la, "hosts_for", lambda _site: ("127.0.0.1",))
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
    _delete_now(qapp, profile)
