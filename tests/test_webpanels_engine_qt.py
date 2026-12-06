"""Web panel policy, lifecycle and isolated Chromium storage."""
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
from enum import Enum, auto
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QUrl, Qt
from PySide6.QtWidgets import QApplication, QWidget

from utils.webpanels import engine_qt as engine, state as S
from utils.webpanels.sites import TOONHQ, TTRTRACKER


def test_module_import_and_unavailable_factory():
    code = """
import sys
from importlib.abc import MetaPathFinder
class Missing(MetaPathFinder):
    def find_spec(self, name, *args):
        if name.startswith('PySide6.QtWebEngine'):
            raise ModuleNotFoundError(name)
from utils.webpanels.engine_qt import create_engine
assert not any(n.startswith('PySide6.QtWebEngine') for n in sys.modules)
sys.meta_path.insert(0, Missing())
assert create_engine() is None
"""
    subprocess.run([sys.executable, '-c', code], check=True, timeout=15)


@pytest.mark.parametrize('platform,euid,env,refused', [
    ('linux', 0, {}, True),
    ('linux', 1000, {}, False),
    ('linux', 0, {'QTWEBENGINE_DISABLE_SANDBOX': '1'}, False),
    ('linux', 0, {'QTWEBENGINE_CHROMIUM_FLAGS': '--no-sandbox'}, False),
    ('win32', 0, {}, False),
    ('darwin', 0, {}, False),
])
def test_root_on_linux_gets_no_engine_instead_of_a_dead_app(monkeypatch, platform, euid, env, refused):
    monkeypatch.setattr(sys, 'platform', platform)
    monkeypatch.setattr(os, 'geteuid', lambda: euid, raising=False)
    assert bool(engine.refused_here(env)) is refused
    if refused:
        for name in ('QTWEBENGINE_DISABLE_SANDBOX', 'QTWEBENGINE_CHROMIUM_FLAGS'):
            monkeypatch.delenv(name, raising=False)
        assert engine.create_engine() is None


@pytest.mark.parametrize('platform,env,render,backend', [
    ('linux', {}, 'software', 'software'),
    ('linux', {'TTMT_WEB_PANELS_GPU': '1'}, 'gpu', None),
    ('linux', {'QT_QUICK_BACKEND': 'rhi'}, 'gpu', 'rhi'),
    ('win32', {}, 'gpu', None),
    ('darwin', {}, 'gpu', None),
    ('darwin', {'QT_QUICK_BACKEND': 'software'}, 'software', 'software'),
])
def test_pages_are_drawn_in_software_on_linux(monkeypatch, platform, env, render, backend):
    monkeypatch.setattr(sys, 'platform', platform)
    env = dict(env)
    assert engine.prepare_rendering(env) == render
    assert env.get('QT_QUICK_BACKEND') == backend


class Permission(Enum):
    LoopbackNetworkAccess = auto()
    LocalNetworkAccess = auto()
    Geolocation = auto()


@pytest.mark.parametrize('sid,top,origin,perm,granted', [
    (TTRTRACKER, 'https://ttrtracker.com/', 'https://ttrtracker.com', Permission.LoopbackNetworkAccess, True),
    (TTRTRACKER, 'https://ttrtracker.com/', 'https://ttrtracker.com', Permission.LocalNetworkAccess, False),
    (TOONHQ, 'https://ttrtracker.com/', 'https://ttrtracker.com', Permission.LoopbackNetworkAccess, False),
    (TTRTRACKER, 'https://other.test', 'https://ttrtracker.com', Permission.LoopbackNetworkAccess, False),
    (TTRTRACKER, 'https://ttrtracker.com', 'https://sub.ttrtracker.com', Permission.LoopbackNetworkAccess, False),
    (TTRTRACKER, 'https://ttrtracker.com', 'https://ttrtracker.com:8443', Permission.LoopbackNetworkAccess, False),
    (TTRTRACKER, 'https://ttrtracker.com', 'http://ttrtracker.com', Permission.LoopbackNetworkAccess, False),
    (TTRTRACKER, 'https://ttrtracker.com', 'https://ttrtracker.com', Permission.Geolocation, False),
])
def test_native_permission_is_scoped_to_tracker_and_loopback(sid, top, origin, perm, granted):
    decisions = []
    request = SimpleNamespace(permissionType=lambda: perm, origin=lambda: QUrl(origin),
                              grant=lambda: decisions.append(True), deny=lambda: decisions.append(False))
    engine.QtWebPanels.handle_permission(sid, SimpleNamespace(url=lambda: QUrl(top)), request)
    assert decisions == [granted]


@pytest.mark.parametrize('url,gesture,opened', [('https://example.org/a', True, True),
                                                ('https://example.org/', False, False),
                                                ('file:///tmp/local', True, False)])
def test_external_window(monkeypatch, url, gesture, opened):
    urls = []
    monkeypatch.setattr(engine.QDesktopServices, 'openUrl', urls.append)
    engine._new_window(SimpleNamespace(requestedUrl=lambda: QUrl(url), isUserInitiated=lambda: gesture))
    assert urls == ([QUrl(url)] if opened else [])


class Settings(dict):
    set = dict.__setitem__


def wait_for(predicate, seconds=10):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        QApplication.processEvents()
        if predicate():
            return
        time.sleep(.01)
    pytest.fail('timed out waiting for the Chromium page')


def js(page, script):
    values = []
    page.runJavaScript(script, 0, values.append)
    wait_for(lambda: values)
    return values[0]


@pytest.fixture
def real_engine(tmp_path, monkeypatch, request):
    if sys.platform.startswith('linux') and os.geteuid() == 0:
        pytest.skip('the sandboxed Chromium renderer requires an unprivileged user')
    if QApplication.instance() is None:
        QApplication.setAttribute(Qt.AA_ShareOpenGLContexts)
    app = request.getfixturevalue("qapp")
    monkeypatch.setenv('TTMT_CONFIG_DIR', str(tmp_path))
    controllers = []
    def create():
        controller = engine.create_engine(Settings())
        if controller is None:
            pytest.skip('QtWebEngine is optional')
        controllers.append(controller)
        return controller
    yield create
    for ctl in controllers:
        ctl.shutdown()
    app.processEvents()


@pytest.fixture
def local_site():
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            body = b'<title>Local fixture</title><p>Panel document</p>'
            self.send_response(404 if self.path == '/missing' else 200)
            self.send_header('Content-Type', 'text/html')
            self.send_header('Content-Length', str(len(body)))
            if self.path == '/download':
                self.send_header('Content-Disposition', 'attachment; filename=test.html')
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = threading.Thread(target=server.serve_forever)
    thread.start()
    try:
        yield f'http://127.0.0.1:{server.server_port}'
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def test_profile_storage_survives_restart_and_disconnect_erases_only_one(real_engine, local_site, tmp_path):
    def open_page(ctl, sid):
        profile = ctl.profile(sid)
        assert Path(profile.persistentStoragePath()).is_relative_to(tmp_path)
        view = ctl.page_widget(sid)
        assert not view.isVisible() and not view.hasFocus()
        page = view.page()
        page.load(QUrl(local_site))
        wait_for(lambda: ctl.state(sid).load == S.READY)
        assert ctl.page_url(sid) == local_site + '/'
        return page

    first = real_engine()
    for sid in (TOONHQ, TTRTRACKER):
        page = open_page(first, sid)
        assert js(page, "localStorage.getItem('player') || ''") == ''
        js(page, f"localStorage.setItem('player', {json.dumps(sid)})")
        js(page, f"document.cookie='player={sid}; max-age=3600'")
        js(page, f"document.cookie='session={sid}'")
    first.shutdown()
    second = real_engine()
    for sid in (TOONHQ, TTRTRACKER):
        page = open_page(second, sid)
        assert js(page, "localStorage.getItem('player')") == sid
        assert set(js(page, "document.cookie").split('; ')) == {'player=' + sid, 'session=' + sid}
    view = second.page_widget(TTRTRACKER)
    page = view.page()
    js(page, 'window.reparentMarker=42')
    parents = [QWidget(), QWidget()]
    for parent in parents:
        view.setParent(parent)
        assert view.page() is page and js(page, 'window.reparentMarker') == 42
    second.disconnect_site(TOONHQ)
    assert second.page_widget(TOONHQ) is None
    assert not (tmp_path / 'web-panels' / TOONHQ).exists()
    blank = open_page(second, TOONHQ)
    assert js(blank, "localStorage.getItem('player') || ''") == ''
    assert js(blank, "document.cookie") == ''
    assert js(page, "localStorage.getItem('player')") == TTRTRACKER
    view.setParent(None)
    second.shutdown()


def test_main_frame_error_and_retry(real_engine, local_site):
    ctl = real_engine()
    ctl.profile(TOONHQ)
    page = ctl.page_widget(TOONHQ).page()
    page.load(QUrl(local_site + '/missing'))
    wait_for(lambda: ctl.state(TOONHQ).load == S.ERROR)

    page.load(QUrl(local_site))
    wait_for(lambda: ctl.state(TOONHQ).load == S.READY)
    # Exercise the native signal on both PySide versions. 6.8 cannot emit
    # this enum from Python. Only terminate our own test page's child.
    import psutil
    child = next(p for p in psutil.Process().children(recursive=True)
                 if p.pid == page.renderProcessPid())
    child.kill()
    wait_for(lambda: ctl.state(TOONHQ).load == S.ERROR)


def test_refused_download_leaves_previous_page_ready(real_engine, local_site, tmp_path):
    ctl = real_engine()
    profile = ctl.profile(TOONHQ)
    folder = tmp_path / 'downloads'
    folder.mkdir()
    profile.setDownloadPath(str(folder))
    requests = []
    profile.downloadRequested.connect(lambda request: requests.append(request.isFinished()))
    view = ctl.page_widget(TOONHQ)
    assert view.actions() == [view.pageAction(action) for action in
                              (view.page().WebAction.Copy, view.page().WebAction.Paste)]
    view.load(QUrl(local_site))
    wait_for(lambda: ctl.state(TOONHQ).load == S.READY)
    view.load(QUrl(local_site + '/download'))
    wait_for(lambda: requests and ctl.state(TOONHQ).load != S.LOADING)
    assert ctl.state(TOONHQ).load == S.READY
    assert ctl.page_url(TOONHQ) == local_site + '/'
    assert not list(folder.iterdir())


QUESTION = """(async () => { try {
  return (await navigator.permissions.query({name: 'local-network-access'})).state;
} catch (e) { return 'error'; } })()"""


def ask(page):
    values = []
    page.runJavaScript("window.__ttmt = null; " + QUESTION + ".then((s) => { window.__ttmt = s; });")
    wait_for(lambda: js(page, "window.__ttmt") is not None)
    return js(page, "window.__ttmt")


def test_only_the_trackers_own_pages_are_told_they_may_reach_the_game(real_engine, local_site, monkeypatch):
    from utils.webpanels import local_access
    if local_access.real_permission() is not None:
        pytest.skip('this Qt grants the permission itself')
    # The local fixture stands in for the tracker's host.
    monkeypatch.setattr(local_access, 'hosts_for',
                        lambda sid: ('127.0.0.1',) if sid == TTRTRACKER else ())
    ctl = real_engine()
    answers = {}
    for sid in (TTRTRACKER, TOONHQ):
        monkeypatch.setattr(engine, 'site', lambda _sid: SimpleNamespace(start_url=local_site + '/', host='127.0.0.1'))
        ctl._load(sid)
        wait_for(lambda: ctl.state(sid).load == S.READY)
        answers[sid] = ask(ctl.page_widget(sid).page())
    assert ctl.local_access == {TTRTRACKER: 'page-answer', TOONHQ: 'none'}
    assert answers[TTRTRACKER] == 'granted'
    assert answers[TOONHQ] != 'granted'


@pytest.mark.skipif(os.environ.get('TTMT_WEB_PANELS_LIVE_TEST') != '1', reason='opt-in external site checks')
@pytest.mark.parametrize('sid', [TOONHQ, TTRTRACKER])
def test_real_site_loads_without_showing_a_window(real_engine, sid):
    ctl = real_engine()
    ctl._load(sid)
    wait_for(lambda: ctl.state(sid).load in (S.READY, S.ERROR), seconds=60)
    assert ctl.state(sid).load == S.READY
    view = ctl.page_widget(sid)
    assert view.title() and view.url().host() == engine.site(sid).host
    assert not view.isVisible() and not view.hasFocus()
