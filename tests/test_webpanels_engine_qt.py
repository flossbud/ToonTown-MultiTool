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


@pytest.mark.parametrize('platform,env,render,backend,gl', [
    ('linux', {}, 'software', 'software', 'none'),
    ('linux', {'QT_XCB_GL_INTEGRATION': 'xcb_egl'}, 'software', 'software', 'xcb_egl'),
    ('linux', {'TTMT_WEB_PANELS_GPU': '1'}, 'gpu', None, None),
    ('linux', {'QT_QUICK_BACKEND': 'rhi'}, 'gpu', 'rhi', None),
    ('win32', {}, 'gpu', None, None),
    ('darwin', {}, 'gpu', None, None),
    ('darwin', {'QT_QUICK_BACKEND': 'software'}, 'software', 'software', None),
])
def test_pages_are_drawn_in_software_on_linux(monkeypatch, platform, env, render, backend, gl):
    """In software mode on Linux Qt's X11 plugin loads no OpenGL integration:
    Qt 6.8's engine asks it for a GLX context and ends the app where the
    display has none to give."""
    monkeypatch.setattr(sys, 'platform', platform)
    env = dict(env)
    assert engine.prepare_rendering(env) == render
    assert env.get('QT_QUICK_BACKEND') == backend
    assert env.get('QT_XCB_GL_INTEGRATION') == gl
    assert engine.prepare_rendering(env) == render      # safe to call again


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
    monkeypatch.setattr(engine, 'open_url', lambda text: urls.append(QUrl(text)) or True)
    engine._new_window(SimpleNamespace(requestedUrl=lambda: QUrl(url), isUserInitiated=lambda: gesture))
    assert urls == ([QUrl(url)] if opened else [])


def test_a_link_goes_to_the_desktop_shell_encoded(monkeypatch):
    """Elevated, a new window's link goes to the desktop shell as text. The
    decoded form would turn %20 into a space, which a browser registered
    with a bare %1 reads as more arguments (security audit, S1 check, P3)."""
    handed = []
    from utils import open_url
    monkeypatch.setattr(open_url.sys, "platform", "win32")
    monkeypatch.setattr(open_url, "through_desktop_shell", lambda t: handed.append(t) or True)
    monkeypatch.setattr("PySide6.QtGui.QDesktopServices.openUrl",
                        lambda u: pytest.fail("opened with MultiTool's own rights"))
    raw = "https://example.org/a%22%20--flag%20b"
    engine._new_window(SimpleNamespace(requestedUrl=lambda: QUrl(raw), isUserInitiated=lambda: True))
    assert handed == [raw]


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
    engine.close_profiles()
    app.processEvents()


@pytest.fixture
def local_site(monkeypatch):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            body = b'<title>Local fixture</title><p>Panel document</p>'
            if self.path == '/frame-probe':
                body += ('<script>' + _KNOCK + '''
                    const timer = setInterval(() => {
                      if (window.__knocked === 16) {
                        clearInterval(timer); parent.postMessage("done", "*");
                      }
                    }, 20);</script>''').encode()
            if self.path == '/leave':
                body += b"<script>location.href='https://example.org/'</script>"
            if self.path == '/elsewhere':
                self.send_response(302)
                self.send_header('Location', 'https://example.org/')
                self.end_headers()
                return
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
        url = f'http://127.0.0.1:{server.server_port}'
        monkeypatch.setattr(engine.policy, "for_site", lambda sid: engine.policy.Rules(sid, url))
        yield url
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
    retired = Path(second.profile(TOONHQ).persistentStoragePath()).parent
    assert retired.is_dir()
    second.disconnect_site(TOONHQ)
    assert not retired.is_dir()
    assert second.page_widget(TOONHQ) is None
    assert not (tmp_path / 'web-panels' / TOONHQ).exists()
    blank = open_page(second, TOONHQ)
    assert js(blank, "localStorage.getItem('player') || ''") == ''
    assert Path(second.profile(TOONHQ).persistentStoragePath()).parent != retired
    assert js(blank, "document.cookie") == ''
    assert js(page, "localStorage.getItem('player')") == TTRTRACKER
    view.setParent(None)
    second.shutdown()


def test_controller_restart_keeps_the_live_store_until_application_exit(real_engine):
    first = real_engine()
    before = first.profile(TOONHQ)
    first.shutdown()
    second = real_engine()
    assert second.profile(TOONHQ) is before
    second.shutdown()
    engine.close_profiles()
    assert not engine.isValid(before)


def test_disconnect_retires_the_whole_path_across_reconnect(real_engine, tmp_path):
    ctl = real_engine()
    old = Path(ctl.profile(TOONHQ).persistentStoragePath()).parent
    assert old.is_dir()
    ctl.disconnect_site(TOONHQ)
    assert not old.is_dir()
    assert (old.parent / (old.name + '.disconnect')).is_file()
    ctl.shutdown()
    reopened = real_engine()
    current = Path(reopened.profile(TOONHQ).persistentStoragePath()).parent
    assert current != old
    for relative in ('cache/Cache/Cache_Data/index-dir', 'storage/Service Worker/ScriptCache',
                     'storage/IndexedDB', 'storage/Local Storage', 'storage'):
        with pytest.raises(OSError):
            (old / relative).mkdir(parents=True, exist_ok=True)
    assert current.is_dir()
    assert not (tmp_path / 'web-panels' / TOONHQ).exists()


_PROFILE_PROCESS = r"""
import sys
from PySide6.QtCore import QUrl, Qt
from PySide6.QtWidgets import QApplication
from utils.webpanels import engine_qt as engine, state as S
from utils.webpanels.sites import TOONHQ
from test_webpanels_engine_qt import Settings, wait_for, js
engine.policy.for_site = lambda sid: engine.policy.Rules(sid, sys.argv[1])

QApplication.setAttribute(Qt.AA_ShareOpenGLContexts)
app = QApplication(sys.argv[:1])
ctl = engine.create_engine(Settings())
if ctl is None:
    sys.exit(3)
ctl.profile(TOONHQ)
page = ctl.page_widget(TOONHQ).page()
page.load(QUrl(sys.argv[1]))
wait_for(lambda: ctl.state(TOONHQ).load == S.READY)
if sys.argv[2] == 'write':
    js(page, "localStorage.setItem('player', 'scratch')")
    js(page, "document.cookie='session=scratch'")
    js(page, "document.cookie='login=scratch; max-age=3600'")
elif sys.argv[2] == 'disconnect':
    assert js(page, "localStorage.getItem('player')") == 'scratch'
    assert set(js(page, "document.cookie").split('; ')) == {'session=scratch', 'login=scratch'}
    ctl.disconnect_site(TOONHQ)
else:
    assert js(page, "localStorage.getItem('player') || ''") == ''
    assert js(page, "document.cookie") == ''
ctl.shutdown()
engine.close_profiles()
"""


def test_real_process_exit_persists_the_login_and_a_disconnect_stays_signed_out(local_site, tmp_path):
    if sys.platform.startswith('linux') and os.geteuid() == 0:
        pytest.skip('the sandboxed Chromium renderer requires an unprivileged user')
    tests = Path(__file__).resolve().parent
    env = dict(os.environ, TTMT_CONFIG_DIR=str(tmp_path), QT_QPA_PLATFORM='offscreen',
               TTMT_NO_VENV_REEXEC='1', PYTHONPATH=os.pathsep.join(
                   [str(tests.parent), str(tests), os.environ.get('PYTHONPATH', '')]))
    for step in ('write', 'disconnect', 'check'):
        done = subprocess.run([sys.executable, '-c', _PROFILE_PROCESS, local_site, step],
                              env=env, capture_output=True, text=True, timeout=90)
        if done.returncode == 3:
            pytest.skip('QtWebEngine is optional')
        assert done.returncode == 0, (step, done.stderr[-2000:])
    assert not list((tmp_path / 'web-panels').glob('*.disconnect'))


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


def test_back_walks_the_pages_history_then_returns_to_the_start(real_engine, local_site,
                                                                monkeypatch):
    """Back on the real engine: a link, then Back through the page's own
    history; a page that replaces its history (location.replace, as some
    sign-ins do) is off the start with no history, and Back loads the start."""
    import dataclasses
    from utils.webpanels import panels as P, sites
    start = local_site + '/start'
    real = sites.site(TOONHQ)

    def patched(sid):
        return dataclasses.replace(real, start_url=start) if sid == TOONHQ else sites.site(sid)
    monkeypatch.setattr(P, 'site', patched)
    monkeypatch.setattr(engine, 'site', patched)
    ctl = real_engine()
    key = TOONHQ + '@0'
    moved = []
    ctl.nav_changed.connect(moved.append)
    ctl.connect_site(TOONHQ)
    ctl.load(key)
    wait_for(lambda: ctl.state(key).load == S.READY)
    assert ctl.page_url(key) == start and ctl.can_go_back(key) == ''
    page = ctl.page_widget(key).page()

    js(page, "location.href = '/second'")
    wait_for(lambda: ctl.page_url(key).endswith('/second') and ctl.can_go_back(key) == 'history')
    assert ctl.go_back(key) == 'history'
    wait_for(lambda: ctl.page_url(key) == start and ctl.can_go_back(key) == '')

    js(page, "location.replace('/signin')")
    wait_for(lambda: ctl.page_url(key).endswith('/signin') and ctl.state(key).load == S.READY)
    assert not page.history().canGoBack()
    assert ctl.can_go_back(key) == 'start'
    assert ctl.go_back(key) == 'start'
    wait_for(lambda: ctl.page_url(key) == start and ctl.state(key).load == S.READY)
    wait_for(lambda: ctl.can_go_back(key) == 'history')       # and on, to the sign-in
    assert key in moved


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


@pytest.mark.parametrize("mark", ["999.0.0.1", "140.bad", "", "130", "140.0.0.1\nmore"])
def test_older_browser_uses_a_fresh_profile_until_disconnect(real_engine, tmp_path, mark):
    home = tmp_path / "web-panels" / TOONHQ
    (home / "storage").mkdir(parents=True)
    marker = home / "chromium.version"
    marker.write_text(mark)
    kept = home / "storage" / "kept"
    kept.write_text("newer login")
    ctl = real_engine()
    target = Path(ctl.profile(TOONHQ).persistentStoragePath())
    home, = (p for p in home.parent.iterdir() if p.is_dir() and p.name.startswith(TOONHQ))
    kept = home / "storage" / "kept"
    marker = home / "chromium.version"
    assert target.parent.parent == home and target != home / "storage"
    assert target.parent == Path(ctl.profile(TOONHQ).cachePath()).parent
    assert marker.read_text() == mark and kept.read_text() == "newer login"
    ctl.shutdown()
    ctl = real_engine()
    assert Path(ctl.profile(TOONHQ).persistentStoragePath()) == target
    ctl._clear_session(TOONHQ)
    assert not kept.exists() and not marker.exists() and not target.exists()


def test_profile_upgrade_keeps_the_session_and_marks_before_use(tmp_path):
    from utils.webpanels.engine_qt import _profile_folder
    home = tmp_path / "site"
    (home / "storage").mkdir(parents=True)
    kept = home / "storage" / "kept"
    kept.write_text("session")
    marker = home / "chromium.version"
    assert _profile_folder(home, "130.0.0.1") == home
    assert marker.read_text() == "130.0.0.1"
    assert _profile_folder(home, "140.0.0.2") == home
    assert marker.read_text() == "140.0.0.2" and kept.read_text() == "session"
    old = _profile_folder(home, "140.0.0.1")
    assert old != home and not (old / "storage" / "kept").exists()
    assert _profile_folder(home, "140.0.0.2") == home
    assert marker.read_text() == "140.0.0.2"


def test_only_the_trackers_own_pages_are_told_they_may_reach_the_game(real_engine, local_site, monkeypatch):
    from utils.webpanels import local_access
    if local_access.real_permission() is not None:
        pytest.skip('this Qt grants the permission itself')
    # The local fixture stands in for the tracker's host.
    ctl = real_engine()
    answers = {}
    for sid in (TTRTRACKER, TOONHQ):
        monkeypatch.setattr(engine, 'site', lambda _sid: SimpleNamespace(start_url=local_site + '/', host='127.0.0.1'))
        ctl._load(sid)
        wait_for(lambda: ctl.state(sid).load == S.READY)
        answers[sid] = ask(ctl.page_widget(sid).page())
    assert (ctl.local_access[TTRTRACKER], ctl.local_access[TOONHQ]) == ('page-answer', 'none')
    assert answers[TTRTRACKER] == 'granted'
    assert answers[TOONHQ] != 'granted'


def _instances(ctl):
    """Follow instances the base controller may not know yet."""
    seen = {}
    ctl._update = lambda key, **changes: seen.setdefault(key, {}).update(changes)
    return seen


def test_a_sites_copies_are_tabs_of_one_browser(real_engine, local_site, tmp_path, monkeypatch):
    """Every toon has its own page; the sign-in and storage are the site's."""
    from utils.webpanels.sites import instance_key
    monkeypatch.setattr(engine, 'site', lambda _sid: SimpleNamespace(start_url=local_site + '/', host='127.0.0.1'))
    one, two = instance_key(TOONHQ, 0), instance_key(TOONHQ, 1)
    ctl = real_engine()
    seen = _instances(ctl)
    for key in (one, two):
        ctl._load(key)
        wait_for(lambda: seen.get(key, {}).get('load') == S.READY)
    first, second = ctl.page_widget(one).page(), ctl.page_widget(two).page()
    assert ctl.page_widget(one) is not ctl.page_widget(two) and first is not second
    assert ctl.profile(one) is ctl.profile(two)
    # A bare site id is the first toon's copy, not a third page.
    assert ctl.page_widget(TOONHQ) is ctl.page_widget(one)

    # Signed in on one, signed in on the other...
    js(first, "localStorage.setItem('player', 'demouser')")
    js(first, "document.cookie='session=abc; max-age=3600'")
    assert js(second, "localStorage.getItem('player')") == 'demouser'
    assert js(second, "document.cookie") == 'session=abc'
    # ...while each looks at its own thing.
    js(first, "window.mine = 'groups'; sessionStorage.setItem('toon', 'one')")
    assert js(second, "String(window.mine) + ' ' + String(sessionStorage.getItem('toon'))") == 'undefined null'
    home = Path(ctl.profile(one).persistentStoragePath()).parent
    assert (home / 'storage').is_dir()
    assert not list(home.glob('toon-*'))

    # Its game closed: only that page goes; the sign-in is still the site's.
    ctl._unload(two)
    assert ctl.page_widget(two) is None and ctl.page_widget(one) is not None
    assert js(first, "localStorage.getItem('player')") == 'demouser'
    ctl._load(two)
    wait_for(lambda: ctl.page_widget(two) is not None
             and js(ctl.page_widget(two).page(), "localStorage.getItem('player') || ''") == 'demouser')

    # Disconnect: every toon's copy, and the sign-in.
    ctl._clear_session(TOONHQ)
    assert not home.is_dir()
    assert ctl.page_widget(one) is None and ctl.page_widget(two) is None
    assert not (tmp_path / 'web-panels' / TOONHQ).exists()
    ctl._load(one)
    wait_for(lambda: seen[one].get('load') == S.READY and ctl.page_widget(one) is not None)
    assert js(ctl.page_widget(one).page(), "localStorage.getItem('player') || ''") == ''


def test_the_profiles_per_toon_go_back_to_one(real_engine, tmp_path):
    """A build that was only ever on a test machine gave every toon a profile.
    Toon 1's was the original one and is the site's again."""
    home = tmp_path / 'web-panels' / TTRTRACKER
    (home / 'toon-1' / 'storage').mkdir(parents=True)
    (home / 'toon-1' / 'storage' / 'kept').write_text('sign-in')
    (home / 'toon-1' / 'cache').mkdir()
    (home / 'toon-2' / 'storage').mkdir(parents=True)
    untouched = tmp_path / 'web-panels' / TOONHQ
    (untouched / 'storage').mkdir(parents=True)
    (untouched / 'storage' / 'kept').write_text('older')
    ctl = real_engine()
    assert (home / 'storage' / 'kept').read_text() == 'sign-in' and (home / 'cache').is_dir()
    assert not list(home.glob('toon-*'))
    assert (untouched / 'storage' / 'kept').read_text() == 'older'
    moved = Path(ctl.profile(TTRTRACKER).persistentStoragePath())
    assert moved.name == 'storage' and moved.parent.name.startswith(TTRTRACKER + '.')
    assert (moved / 'kept').read_text() == 'sign-in' and not home.exists()


def test_a_toons_tracker_is_bound_to_that_toons_game(real_engine, local_site, monkeypatch):
    from utils.webpanels import local_access
    from utils.webpanels.sites import instance_key
    monkeypatch.setattr(engine, 'site', lambda _sid: SimpleNamespace(start_url=local_site + '/', host='127.0.0.1'))
    one, two, hq = instance_key(TTRTRACKER, 0), instance_key(TTRTRACKER, 1), instance_key(TOONHQ, 0)
    ports = {one: 1547, two: 1548, hq: 1547}
    ctl = real_engine()
    seen = _instances(ctl)
    ctl.game_port = lambda key: ports.get(key)
    port = lambda key: js(ctl.page_widget(key).page(), "String(window.__ttmtGamePort)")
    for key in (one, two, hq):
        ctl._load(key)
        wait_for(lambda: seen.get(key, {}).get('load') == S.READY)
    assert (port(one), port(two)) == ('1547', '1548')
    assert port(hq) == 'undefined'          # ToonHQ does not read the game

    # Toon 2's game restarts on another port: its page is told and reloads.
    ports[two] = 1550
    seen[two]['load'] = None
    ctl._game_port_changed(two)
    wait_for(lambda: seen[two].get('load') == S.READY and port(two) == '1550')
    assert port(one) == '1547'

    # Its game closes: bound to no game at all.
    ports[two] = None
    ctl._game_port_changed(two)
    wait_for(lambda: port(two) == 'null')


# -- the binding holds for every request, not only WebSockets ---------------

@pytest.mark.parametrize('host,port,bound,allowed', [
    ('localhost', 1547, None, False),
    ('127.0.0.1', 1554, None, False),
    ('[::1]', 1550, None, False),
    ('::1', 1550, None, False),
    ('localhost', 1547, 1547, True),
    ('localhost', 1548, 1547, False),
    ('127.0.0.1', 1548, 1548, True),
    ('LOCALHOST.', 1551, 1547, False),
    ('game.localhost', 1549, 1547, False),
    ('127.0.0.2', 1547, None, False),           # any loopback address
    ('0.0.0.0', 1547, None, False),             # reaches this computer too
    ('::ffff:127.0.0.1', 1547, None, False),
    ('127.0.0.1', 1553, 'any', False),          # no wildcard
    ('localhost', 1546, None, False),            # not a Companion port
    ('localhost', 1555, None, False),
    ('localhost', -1, None, False),              # no port in the address
    ('127.0.0.1', 43210, None, False),           # the page's own local server
    ('ttrtracker.com', 1547, None, True),       # not this computer
    ('192.168.1.20', 1548, None, False),
    ('', 1547, None, False),
])
def test_only_the_bound_game_port_is_allowed_among_local_targets(host, port, bound, allowed):
    url = QUrl("http://tracker.invalid/all.json")
    url.setHost(host.strip("[]"))
    url.setPort(port)
    source = QUrl("https://ttrtracker.com")
    info = SimpleNamespace(requestUrl=lambda: url, firstPartyUrl=lambda: source, initiator=lambda: source,
                           resourceType=lambda: SimpleNamespace(name="ResourceTypeXhr"),
                           requestMethod=lambda: b"GET")
    assert engine.policy.for_site(TTRTRACKER).allows(info, (bound,)) is allowed


class _Ports:
    """Listeners on every Companion port, IPv4 and IPv6 loopback, counting
    the connections each gets."""

    def __init__(self):
        import socket
        self.hits = []
        self._socks = []
        self._stop = False
        for port in range(1547, 1555):
            for family, address in ((socket.AF_INET, '127.0.0.1'), (socket.AF_INET6, '::1')):
                sock = socket.socket(family, socket.SOCK_STREAM)
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                if family == socket.AF_INET6:
                    sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
                try:
                    sock.bind((address, port))
                except OSError as exc:
                    sock.close()
                    self.close()
                    pytest.skip(f'{address} port {port} is not free here: {exc}')
                sock.listen(16)
                sock.settimeout(0.1)
                self._socks.append(sock)
                threading.Thread(target=self._serve, args=(sock, port), daemon=True).start()

    def _serve(self, sock, port):
        while not self._stop:
            try:
                conn, _addr = sock.accept()
            except OSError:
                continue
            conn.settimeout(1)
            try:
                line = conn.recv(256).split(b'\r\n', 1)[0].decode('latin1')
            except OSError:
                line = ''
            self.hits.append((port, line))
            conn.close()

    def ports(self, since=0):
        return sorted({port for port, _line in self.hits[since:]})

    def close(self):
        self._stop = True
        for sock in self._socks:
            sock.close()


@pytest.fixture
def game_ports():
    ports = _Ports()
    yield ports
    ports.close()


_KNOCK = """(() => {
  window.__knocked = 0;
  const done = () => { window.__knocked += 1; };
  for (let p = 1547; p <= 1554; p++) {
    fetch(`http://localhost:${p}/all.json`, {headers: {Authorization: 'test'}})
      .catch(() => {}).finally(done);
    try {
      const ws = new WebSocket(`ws://localhost:${p}/`);
      const end = () => { ws.onerror = ws.onclose = null; done(); };
      ws.onerror = end; ws.onclose = end;
    } catch (e) { done(); }
  }
  return 16;
})()"""


def test_a_tracker_page_reaches_only_its_bound_port_by_any_request(
        real_engine, local_site, game_ports, monkeypatch):
    """fetch and WebSocket to every Companion port, from a tracker page: bound
    to no game none goes out, bound to P only P, and re-pointed to Q while
    loaded (no reload) only Q. The page's own script is switched off here
    (its host list matches nothing), so this is the network guard alone."""
    import shiboken6
    from utils.webpanels import local_access
    from utils.webpanels.sites import instance_key
    monkeypatch.setattr(local_access, 'origins_for', lambda sid: ('https://script-off.invalid',))
    monkeypatch.setattr(engine, 'site', lambda _sid: SimpleNamespace(start_url=local_site + '/', host='127.0.0.1'))
    key, hq = instance_key(TTRTRACKER, 0), instance_key(TOONHQ, 0)
    bound = {key: None}
    ctl = real_engine()
    seen = _instances(ctl)
    ctl.game_port = lambda k: bound.get(k)
    for k in (key, hq):
        ctl._load(k)
        wait_for(lambda: seen.get(k, {}).get('load') == S.READY)
    page = ctl.page_widget(key).page()
    guard = page.findChild(local_access._guard_type(), local_access.GAME_PORT_GUARD)
    assert guard is not None
    assert ctl.page_widget(hq).page().findChild(
        local_access._guard_type(), local_access.GAME_PORT_GUARD) is None   # ToonHQ: none

    def knock():
        """What reached which port: {(port, 'http' | 'ws')}."""
        since = len(game_ports.hits)
        js(page, _KNOCK)
        wait_for(lambda: js(page, 'window.__knocked') >= 16)
        time.sleep(0.3)                     # the listeners note what reached them
        return {(port, 'ws' if line.startswith('GET / ') else 'http')
                for port, line in game_ports.hits[since:]}

    assert knock() == set()                 # bound to no game

    bound[key] = 1549                       # the engine's own path: told, reloaded
    seen[key]['load'] = None
    ctl._game_port_changed(key)
    wait_for(lambda: seen[key].get('load') == S.READY)
    assert knock() == {(1549, 'http'), (1549, 'ws')}
    assert page.findChild(local_access._guard_type(), local_access.GAME_PORT_GUARD) is guard

    local_access.guard_game_port(page, 1552)   # live, without a reload
    assert knock() == {(1552, 'http'), (1552, 'ws')}

    ctl._unload(key)                        # the guard goes with its page
    assert not shiboken6.isValid(guard)


class _Game:
    """A stand-in for the game's Companion port: a WebSocket server that
    notes how each client left, with the closing handshake ("goodbye") or
    by simply vanishing ("dropped")."""

    def __init__(self):
        import socket
        self.sock = socket.socket()
        self.sock.bind(('127.0.0.1', 0))
        self.sock.listen(4)
        self.sock.settimeout(0.1)
        self.port = self.sock.getsockname()[1]
        self.events = []
        self._stop = False
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def _serve(self):
        import base64, hashlib
        while not self._stop:
            try:
                conn, _addr = self.sock.accept()
            except OSError:
                continue
            conn.settimeout(15)
            try:
                head = b''
                while b'\r\n\r\n' not in head:
                    head += conn.recv(4096)
                key = [l.split(b':', 1)[1].strip() for l in head.split(b'\r\n')
                       if l.lower().startswith(b'sec-websocket-key')][0]
                accept = base64.b64encode(hashlib.sha1(
                    key + b'258EAFA5-E914-47DA-95CA-C5AB0DC85B11').digest())
                conn.sendall(b'HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\n'
                             b'Connection: Upgrade\r\nSec-WebSocket-Accept: ' + accept + b'\r\n\r\n')
                self.events.append('open')
                while True:
                    frame = conn.recv(4096)
                    if not frame:
                        self.events.append('dropped')
                        break
                    if frame[0] & 0x0F == 8:
                        self.events.append('goodbye')
                        conn.sendall(b'\x88\x00')
                        break
            except OSError:
                self.events.append('dropped')
            finally:
                conn.close()

    def close(self):
        self._stop = True
        self._thread.join(2)
        self.sock.close()


@pytest.fixture
def game(monkeypatch):
    stand_in = _Game()
    monkeypatch.setattr(engine.policy, "COMPANION_PORTS", (stand_in.port,))
    yield stand_in
    stand_in.close()


@pytest.mark.parametrize('how', ['unload', 'disconnect', 'game port changes', 'app quits', 'sign in'])
def test_a_tracker_page_says_goodbye_to_the_game_before_it_goes(real_engine, local_site, game,
                                                               monkeypatch, how):
    """Real games stopped accepting connections when MultiTool quit with
    tracker pages connected. Every way a page can go ends with the closing
    handshake, never with a socket that simply vanishes."""
    from utils.webpanels import local_access
    from utils.webpanels.sites import instance_key
    monkeypatch.setattr(engine, 'site', lambda _sid: SimpleNamespace(start_url=local_site + '/', host='127.0.0.1'))
    key = instance_key(TTRTRACKER, 0)
    ports = {key: game.port}
    ctl = real_engine()
    seen = _instances(ctl)
    ctl.game_port = lambda k: ports.get(k)
    ctl._load(key)
    wait_for(lambda: seen.get(key, {}).get('load') == S.READY)
    page = ctl.page_widget(key).page()
    js(page, "window.toGame = new WebSocket('ws://127.0.0.1:%d'); true" % game.port)
    wait_for(lambda: game.events == ['open'])
    if how == 'unload':
        ctl._unload(key)
    elif how == 'disconnect':
        ctl._clear_session(TTRTRACKER)
    elif how == 'sign in':
        other = local_site.replace('127.0.0.1', 'localhost') + "/login"
        original = engine.policy.Rules.page_allowed
        monkeypatch.setattr(engine.policy.Rules, "page_allowed",
                            lambda rules, url: url == QUrl(other) or original(rules, url))
        page.load(QUrl(other))
        wait_for(lambda: js(page, 'location.href') == other)
    elif how == 'game port changes':
        ports[key] = game.port + 1
        ctl._game_port_changed(key)
    else:
        ctl.shutdown()
    wait_for(lambda: len(game.events) == 2)
    assert game.events == ['open', 'goodbye']


@pytest.mark.parametrize('moved', [False, True])
def test_a_page_back_from_signing_in_still_says_goodbye_to_its_own_game(real_engine, local_site, game,
                                                                       monkeypatch, moved):
    """The page itself goes and comes back, as in a sign-in: Qt 6.12 then
    leaves the page's own scripts out of the new document."""
    from utils.webpanels import local_access
    from utils.webpanels.sites import instance_key
    other = local_site.replace('127.0.0.1', 'localhost') + "/login"
    original = engine.policy.Rules.page_allowed
    monkeypatch.setattr(engine.policy.Rules, "page_allowed",
                        lambda rules, url: url == QUrl(other) or original(rules, url))
    monkeypatch.setattr(engine.policy, "COMPANION_PORTS", (game.port, game.port + 1))
    key = instance_key(TTRTRACKER, 0)
    ports = {key: game.port + 1 if moved else game.port}
    ctl = real_engine()
    ctl.game_port = ports.get
    ctl.profile(key)
    page = ctl.page_widget(key).page()
    page.load(QUrl(local_site + "/"))
    arrived = lambda address: page.url() == QUrl(address) and not page.isLoading()
    wait_for(lambda: arrived(local_site + "/"))
    for turn in range(3):       # the first return can still find a page script
        page.runJavaScript("location.href = %r" % other)
        wait_for(lambda: arrived(other))
        ports[key] = game.port
        ctl._game_port_changed(key)
        page.runJavaScript("location.href = %r" % (local_site + "/"))
        wait_for(lambda: arrived(local_site + "/"))
        wait_for(lambda: js(page, "window.__ttmtGamePort || 0") == game.port)
        assert js(page, "typeof window.__ttmtHangUp") == "function"
        game.events.clear()
        js(page, "window.toGame = new WebSocket('ws://127.0.0.1:%d'); true" % game.port)
        wait_for(lambda: game.events == ['open'])
        assert js(page, local_access.STILL_OPEN) == 1
        ctl._hang_up([key])
        assert game.events == ['open', 'goodbye']
        local_access.guard_game_port(page, game.port)


def test_what_a_page_writes_to_its_console_is_not_printed(real_engine, local_site, monkeypatch, capfd):
    ctl = real_engine()
    monkeypatch.setattr(engine.policy.Rules, "page_allowed", lambda rules, url: True)
    ctl.profile(TTRTRACKER)
    page = ctl.page_widget(TTRTRACKER).page()
    page.load(QUrl(local_site + "/?code=private"))
    wait_for(lambda: page.url().hasQuery() and not page.isLoading())
    js(page, "console.error('at ' + location.href); true")
    js(page, "true")
    assert "private" not in "".join(capfd.readouterr())


_QUIT_SCRIPT = r"""
import os, sys, time
from types import SimpleNamespace
from PySide6.QtWidgets import QApplication
from utils.webpanels import engine_qt as engine, local_access, state as S
from utils.webpanels.sites import TTRTRACKER, instance_key

page_url, port = sys.argv[1], int(sys.argv[2])
app = QApplication(sys.argv[:1])
engine.policy.for_site = lambda sid: engine.policy.Rules(sid, page_url.rstrip('/'))
engine.policy.COMPANION_PORTS = (port,)
engine.site = lambda _sid: SimpleNamespace(start_url=page_url, host='127.0.0.1')
class Settings(dict):
    set = dict.__setitem__
ctl = engine.create_engine(Settings())
if ctl is None:
    sys.exit(3)
key = instance_key(TTRTRACKER, 0)
seen = {}
ctl._update = lambda k, **changes: seen.update(changes)
ctl.game_port = lambda k: port

def spin(until, seconds=20):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline and not until():
        app.processEvents()
        time.sleep(.01)
    return until()

ctl._load(key)
assert spin(lambda: seen.get('load') == S.READY)
page = ctl.page_widget(key).page()
state = []
page.runJavaScript("window.toGame = new WebSocket('ws://127.0.0.1:%d'); true" % port)
def opened():
    page.runJavaScript("window.toGame.readyState", 0, state.append)
    return bool(state) and state[-1] == 1
assert spin(opened)
ctl.shutdown()
os._exit(0)          # the process is gone the moment the engine has shut down
"""


def test_the_game_gets_its_goodbye_even_when_the_app_is_gone_at_once(local_site, game, tmp_path):
    """The process ends the moment the engine has shut down, as at quit:
    the game has had its closing handshake by then."""
    if sys.platform.startswith('linux') and os.geteuid() == 0:
        pytest.skip('the sandboxed Chromium renderer requires an unprivileged user')
    env = dict(os.environ, TTMT_CONFIG_DIR=str(tmp_path), QT_QPA_PLATFORM='offscreen',
               TTMT_NO_VENV_REEXEC='1', PYTHONPATH=str(Path(__file__).resolve().parent.parent))
    env.pop('TTMT_WEB_PANELS', None)
    done = subprocess.run([sys.executable, '-c', _QUIT_SCRIPT, local_site + '/', str(game.port)],
                          env=env, capture_output=True, text=True, timeout=120)
    if done.returncode == 3:
        pytest.skip('QtWebEngine is optional')
    assert done.returncode == 0, done.stderr[-2000:]
    deadline = time.monotonic() + 5
    while len(game.events) < 2 and time.monotonic() < deadline:
        time.sleep(.02)
    assert game.events == ['open', 'goodbye']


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


def test_sign_out_closes_profiles_immediately_after_pages_before_tray(real_engine):
    # Windows may terminate the process once aboutToQuit returns, without
    # returning from app.exec(). Let the profile flush during the other steps.
    from utils.launchpad_window import LaunchpadWindow

    panels = real_engine()
    profile = panels.profile(TOONHQ)
    assert engine.isValid(profile)
    events = []
    window = SimpleNamespace(
        _shutdown_complete=False, _release_references=lambda: None,
        web_panels=panels,
        tray=SimpleNamespace(shutdown=lambda: events.append(
            (panels.available(), engine.isValid(profile)))),
    )
    LaunchpadWindow.shutdown(window)
    assert events == [(False, False)]


def test_one_controller_at_a_time_per_storage_root(real_engine):
    first = real_engine()
    with pytest.raises(RuntimeError, match="already have a controller"):
        real_engine()
    first.shutdown()
    assert real_engine().available()


def test_external_links_need_a_real_visible_click_on_that_view(real_engine, local_site, monkeypatch):
    from PySide6.QtTest import QTest
    from PySide6.QtCore import QPoint
    opened = []
    monkeypatch.setattr(engine, "open_url", lambda text: opened.append(text) or True)
    ctl = real_engine()
    ctl.profile(TOONHQ)
    view = ctl.page_widget(TOONHQ)
    page = view.page()
    view.resize(450, 240)
    view.show()
    page.load(QUrl(local_site))
    wait_for(lambda: ctl.state(TOONHQ).load == S.READY and page.isVisible())
    external = 'https://discord.com/login?secret=hidden#fragment'
    js(page, f"""document.body.innerHTML='<a style="position:fixed;inset:0" href="{external}">Link</a>'; true""")
    js(page, "document.querySelector('a').click();true")
    QTest.qWait(250)
    assert opened == []
    assert page.url().host() == "127.0.0.1"
    assert ctl.state(TOONHQ).load == S.READY
    QTest.mouseClick(view.focusProxy(), Qt.LeftButton, pos=QPoint(24, 24))
    wait_for(lambda: opened)
    assert opened == [external]
    notice = ctl.page_notice(TOONHQ)
    assert "discord.com" in notice and "email" in notice and "hidden" not in notice
    assert js(page, "document.querySelector('a').textContent") == "Link"
    js(page, "location.href = 'https://example.org/';true")
    QTest.qWait(250)
    assert opened == [external]
    assert ctl.state(TOONHQ).load == S.READY
    page.pressed = time.monotonic() - 2
    assert not page.acceptNavigationRequest(QUrl(external), page.NavigationType.NavigationTypeLinkClicked, True)
    assert opened == [external]
    # Chromium 140 sees the offscreen QTest Return as keydown/up without
    # the native keypress that activates a link. Use a keyboard handler.
    js(page, """const link = document.querySelector('a');
                link.onkeydown = event => {
                  if (event.key === 'Enter' && event.isTrusted) {
                    event.preventDefault(); link.click();
                  }
                };
                link.focus(); true""")
    QTest.keyClick(view.focusProxy(), Qt.Key_Return)
    wait_for(lambda: len(opened) == 2)
    assert opened == [external, external]
    view.hide()
    page.open_window(SimpleNamespace(requestedUrl=lambda: QUrl(external), isUserInitiated=lambda: True))
    assert opened == [external, external]


def test_reused_profile_drops_the_last_active_game_on_unload(real_engine, local_site):
    from utils.webpanels import local_access
    from utils.webpanels.sites import instance_key
    ctl = real_engine()
    keys = [instance_key(TTRTRACKER, i) for i in range(2)]
    ctl.game_port = dict(zip(keys, (1547, 1548))).get
    profile = ctl.profile(keys[0])
    assert ctl.profile(keys[1]) is profile
    shared = profile.findChild(local_access._guard_type(), local_access.PROFILE_GUARD)
    assert shared.ports == {1547, 1548}
    for key, ports in zip(keys, ({1547}, {1548})):
        guard = ctl.page_widget(key).page().findChild(local_access._guard_type(), local_access.GAME_PORT_GUARD)
        assert guard.ports == ports
    ctl._unload(keys[1])
    assert shared.ports == {1547}
    ctl.shutdown()
    assert shared.ports == set()


@pytest.mark.parametrize('http,websocket', [(True, True), (True, False), (False, True)])
def test_two_tracker_pages_never_borrow_the_other_binding(
        real_engine, local_site, game_ports, monkeypatch, http, websocket):
    from dataclasses import replace
    from PySide6.QtTest import QTest
    from utils.webpanels.sites import instance_key
    from utils.webpanels import local_access
    rules = replace(engine.policy.for_site(TTRTRACKER), http=http, websocket=websocket)
    monkeypatch.setattr(engine.policy, "for_site", lambda sid: rules)
    # Count the native checks independently of the JavaScript convenience wrapper.
    monkeypatch.setattr(local_access, "origins_for", lambda _: ())
    ctl = real_engine()
    both = {instance_key(TTRTRACKER, 0): 1547, instance_key(TTRTRACKER, 1): 1548}
    ctl.game_port = both.get
    ready = _instances(ctl)
    pages = {}
    for key in both:
        ctl.profile(key)
        pages[key] = ctl.page_widget(key).page()
        pages[key].load(QUrl(local_site))
        wait_for(lambda: ready.get(key, {}).get("load") == S.READY)
    for key, page in pages.items():
        start = len(game_ports.hits)
        js(page, _KNOCK)
        wait_for(lambda: js(page, 'window.__knocked') >= 16)
        QTest.qWait(80)
        seen = {(port, "ws" if line.startswith("GET / ") else "http")
                for port, line in game_ports.hits[start:] if line}
        expected = {(both[key], transport) for transport, on in
                    (("http", http), ("ws", websocket)) if on}
        assert seen == expected


@pytest.mark.parametrize("path,ready", [("/leave", True), ("/elsewhere", False), ("/missing", False)])
def test_start_page_tries_to_leave_during_load(real_engine, local_site, monkeypatch, path, ready):
    """An inline script runs in a committed document. A server redirect has no such document."""
    monkeypatch.setattr(engine, "site", lambda _: SimpleNamespace(start_url=local_site + path))
    ctl = real_engine()
    ctl.profile(TOONHQ)
    view = ctl.page_widget(TOONHQ)
    view.show()
    page = view.page()
    ended = []
    page.loadFinished.connect(ended.append)
    ctl._load(TOONHQ)
    wait_for(lambda: ended and not page.isLoading())
    if ready:
        assert page.refused and "Panel document" in js(page, "document.body.textContent")
    assert ctl.state(TOONHQ).load == (S.READY if ready else S.ERROR)
    assert ctl._tabs[TOONHQ].has_document == ready


@pytest.mark.parametrize("earlier", ["error page", "crash"])
def test_a_page_from_an_earlier_try_never_counts_as_a_loaded_start_page(
        real_engine, local_site, monkeypatch, earlier):
    """After a failure the site moves away. What the last try left in the history is not this start page."""
    import os
    import signal
    start = SimpleNamespace(start_url=local_site + ("/missing" if earlier == "error page" else ""))
    monkeypatch.setattr(engine, "site", lambda _: start)
    ctl = real_engine()
    ctl.profile(TOONHQ)
    view = ctl.page_widget(TOONHQ)
    view.show()
    page = view.page()
    ended = []
    page.loadFinished.connect(ended.append)
    ctl._load(TOONHQ)
    wait_for(lambda: ended and not page.isLoading())
    if earlier == "crash":
        os.kill(page.renderProcessPid(), signal.SIGKILL if hasattr(signal, "SIGKILL") else signal.SIGTERM)
    wait_for(lambda: ctl.state(TOONHQ).load == S.ERROR)
    start.start_url = local_site + "/elsewhere"
    ended.clear()
    ctl._load(TOONHQ)
    wait_for(lambda: ended and not page.isLoading())
    assert page.refused
    assert ctl.state(TOONHQ).load == S.ERROR and not ctl._tabs[TOONHQ].has_document


def test_a_long_click_on_an_external_link_opens_once(real_engine, local_site, monkeypatch):
    from PySide6.QtCore import QPoint
    from PySide6.QtTest import QTest
    opened = []
    monkeypatch.setattr(engine, "open_url", lambda text: opened.append(text) or True)
    ctl = real_engine()
    ctl.profile(TOONHQ)
    view = ctl.page_widget(TOONHQ)
    view.resize(450, 240)
    view.show()
    page = view.page()
    page.load(QUrl(local_site))
    wait_for(lambda: ctl.state(TOONHQ).load == S.READY and page.isVisible())
    link = "https://example.org/"
    js(page, f"""document.body.innerHTML='<a style="position:fixed;inset:0" href="{link}">Link</a>'; true""")
    QTest.mousePress(view.focusProxy(), Qt.LeftButton, pos=QPoint(24, 24))
    assert page.pressed is not None
    QTest.qWait(1100)
    QTest.mouseRelease(view.focusProxy(), Qt.LeftButton, pos=QPoint(24, 24))
    wait_for(lambda: page.notice)
    assert opened == [link]
    page.acceptNavigationRequest(QUrl(link), page.NavigationType.NavigationTypeLinkClicked, True)
    assert opened == [link]


@pytest.mark.parametrize("case", ["hidden", "synthetic", "popup", "navigation", "hide while held"])
def test_a_browser_gesture_is_visible_native_and_used_once(real_engine, monkeypatch, case):
    from PySide6.QtCore import QEvent, QPointF
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtTest import QTest
    opened = []
    monkeypatch.setattr(engine, "open_url", lambda text: opened.append(text) or True)
    ctl = real_engine()
    ctl.profile(TOONHQ)
    view = ctl.page_widget(TOONHQ)
    page = view.page()
    link = QUrl("https://example.org/")
    clicked = page.NavigationType.NavigationTypeLinkClicked
    if case != "hidden":
        view.show()
        wait_for(page.isVisible)
    page.watch_input()
    target = view.focusProxy() or view
    if case == "synthetic":
        event = QMouseEvent(QEvent.MouseButtonPress, QPointF(), QPointF(), Qt.LeftButton,
                            Qt.LeftButton, Qt.NoModifier)
        assert not event.spontaneous()
        page.eventFilter(target, event)
    else:
        QTest.mousePress(target, Qt.LeftButton)
        assert (page.pressed is not None) == (case != "hidden")
        if case == "popup":
            page.open_window(SimpleNamespace(requestedUrl=lambda: link, isUserInitiated=lambda: True))
            assert opened == [link.toString()]
        elif case == "navigation":
            page.acceptNavigationRequest(link, clicked, True)
            assert opened == [link.toString()]
        elif case == "hide while held":
            view.hide()
            view.show()
        QTest.mouseRelease(target, Qt.LeftButton)
    if case == "hidden":
        view.show()
        wait_for(page.isVisible)
    page.acceptNavigationRequest(link, clicked, True)
    assert len(opened) == int(case in ("popup", "navigation"))


def test_the_game_port_is_revoked_before_hang_up_begins(real_engine, monkeypatch):
    from utils.webpanels import local_access
    ctl = real_engine()
    ctl.game_port = lambda _: 1547
    ctl.profile(TTRTRACKER)
    page = ctl.page_widget(TTRTRACKER).page()
    guard = page.findChild(local_access._guard_type(), local_access.GAME_PORT_GUARD)
    ctl._tabs[TTRTRACKER].has_document = True
    assert guard.ports == page.site_guard.ports == {1547}
    seen = []

    def hang_up(source, world, done):
        seen.append((source, guard.ports, page.site_guard.ports))
        done(0)

    monkeypatch.setattr(page, "runJavaScript", hang_up)
    ctl._hang_up([TTRTRACKER])
    assert seen == [(local_access.HANG_UP, set(), set())]


def test_an_exception_in_the_interceptor_blocks_the_request(real_engine):
    ctl = real_engine()
    ctl.profile(TOONHQ)
    guard = ctl.page_widget(TOONHQ).page().site_guard
    blocked = []

    def invalid_type():
        raise RuntimeError("no request type")

    guard.interceptRequest(SimpleNamespace(resourceType=invalid_type, block=blocked.append))
    assert blocked == [True]


def test_self_check_does_not_grant_a_site_access_to_its_server(real_engine):
    local_site = "http://127.0.0.1:45555"
    ctl = real_engine()
    page = ctl.self_check_page(QUrl(local_site).port())
    assert page.site_guard.rules.owns(QUrl(local_site))
    assert not page.site_guard.rules.owns(QUrl("https://toonhq.org/"))
    assert not page.site_guard.rules.owns(QUrl("http://127.0.0.1:1547/"))
    assert ctl.profile(TOONHQ).isOffTheRecord()
    ctl._unload(TOONHQ)
    assert not ctl.profile(TOONHQ).isOffTheRecord()
    assert not ctl.page_widget(TOONHQ).page().site_guard.rules.owns(QUrl(local_site))


def test_the_refusal_names_email_when_toonhqs_own_address_leads_to_discord(real_engine, monkeypatch):
    """Its Discord button may be a toonhq.org address that redirects."""
    ctl = real_engine()
    for sid, says in ((TOONHQ, True), (TTRTRACKER, False)):
        ctl.profile(sid)
        page = ctl.page_widget(sid).page()
        monkeypatch.setattr(page, "isVisible", lambda: True)
        kinds = page.NavigationType
        for url in ("https://discord.com/oauth2/authorize?state=x", "https://ptb.discord.com/login",
                    "https://accounts.google.com/o/oauth2/v2/auth?client_id=x"):
            stays = sid == TTRTRACKER and QUrl(url).host() == "discord.com"
            assert page.acceptNavigationRequest(QUrl(url), kinds.NavigationTypeRedirect, True) == stays
            assert ("Use email" in ctl.page_notice(sid)) == says
        page.open_window(SimpleNamespace(requestedUrl=lambda: QUrl("https://discord.com/"),
                                         isUserInitiated=lambda: False))
        assert ("Use email" in ctl.page_notice(sid)) == says
        assert not page.acceptNavigationRequest(QUrl("https://notdiscord.com/"), kinds.NavigationTypeRedirect, True)
        assert "Use email" not in ctl.page_notice(sid)


def test_tracker_sign_in_navigation_and_browser_handoff(real_engine, monkeypatch):
    ctl = real_engine()
    ctl.profile(TTRTRACKER)
    page = ctl.page_widget(TTRTRACKER).page()
    monkeypatch.setattr(page, "isVisible", lambda: True)
    external, same = [], []
    monkeypatch.setattr(engine, 'open_url', lambda text: external.append(text) or True)
    monkeypatch.setattr(page, "load", lambda url: same.append(url.toString()))
    kind = page.NavigationType

    def popup(address, gesture=True):
        page.open_window(SimpleNamespace(requestedUrl=lambda: QUrl(address),
                                         isUserInitiated=lambda: gesture))

    for address in ("https://hjiywpgsjgjcbdssanko.supabase.co/auth/v1/authorize?provider=discord",
                    "https://discord.com/api/oauth2/authorize?state=private",
                    "https://discord.com/login", "https://discord.com/channels/@me",
                    "https://hjiywpgsjgjcbdssanko.supabase.co/auth/v1/callback?code=private",
                    "https://ttrtracker.com/?signin=private"):
        assert page.acceptNavigationRequest(QUrl(address), kind.NavigationTypeRedirect, True)
        popup(address, False)
        assert not same and not external
        popup(address)
        assert same.pop() == address and not external

    for target in ("https://another.supabase.co/auth/v1/authorize?provider=discord",
                   "https://other.example/auth/v1/callback",
                   "https://other.example/?%73tate=private", "https://other.example/#access_token=fake"):
        page.pressed = time.monotonic()
        assert not page.acceptNavigationRequest(QUrl(target), kind.NavigationTypeLinkClicked, True)
        popup(target)
        assert not same and not external
        assert ctl.page_notice(TTRTRACKER) == (
            "This page can’t open here. Use TTR Tracker in your normal browser to sign in.")
    public = "https://example.org/article?id=1"
    assert not page.acceptNavigationRequest(QUrl(public), kind.NavigationTypeLinkClicked, True)
    assert not external
    page.pressed = time.monotonic()
    assert not page.acceptNavigationRequest(QUrl(public), kind.NavigationTypeLinkClicked, True)
    assert external == [public]
    # No suffix rule for an unrelated public article, even on a hosted project.
    article = "https://another.supabase.co/article"
    page.pressed = time.monotonic()
    assert not page.acceptNavigationRequest(QUrl(article), kind.NavigationTypeLinkClicked, True)
    assert external == [public, article]


def test_tracker_suspends_only_the_visiting_tab_until_it_returns(
        real_engine, local_site, game_ports, monkeypatch):
    """Real WebEngine pages on loopback. The two sign-in origins have no
    game port even when the game changes or a sibling remains connected."""
    from PySide6.QtTest import QTest
    from utils.webpanels import local_access

    class SignIn(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(b"<title>Sign in</title>")

        def log_message(self, *args):
            pass

    ctl = real_engine()
    one, two = "ttrtracker@0", "ttrtracker@1"
    bound = {one: 1547, two: 1548}
    ctl.game_port = bound.get
    profile = ctl.profile(one)
    assert ctl.profile(two) is profile
    page = ctl.page_widget(one).page()
    guard = page.findChild(local_access._guard_type(), local_access.GAME_PORT_GUARD)
    shared = page.site_guard
    ended = []
    page.loadFinished.connect(ended.append)

    def load(url):
        ended.clear()
        page.load(QUrl(url))
        wait_for(lambda: ended)
        assert ended == [True]

    def knock(port):
        since = len(game_ports.hits)
        assert js(page, _KNOCK) == 16
        wait_for(lambda: js(page, "window.__knocked") == 16)
        if port is None:
            # Even a Tracker frame cannot borrow a sibling's active game.
            js(page, f"""window.frameDone = false;
                window.onmessage = e => {{ if (e.data === "done") window.frameDone = true; }};
                var f = document.createElement("iframe");
                f.src = "{local_site}/frame-probe"; document.body.appendChild(f); true""")
            wait_for(lambda: js(page, "window.frameDone"))
        QTest.qWait(100)
        lines = game_ports.hits[since:]
        if port is None:
            assert not lines
        else:
            assert {(p, "ws" if line.startswith("GET / ") else "http") for p, line in lines
                    if line} == {(port, "http"), (port, "ws")}

    load(local_site)
    knock(1547)
    with ThreadingHTTPServer(("127.0.0.1", 0), SignIn) as server:
        server.daemon_threads = True
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            # Use two distinct local origins for the login service and Discord.
            signin = {f"http://127.0.0.1:{server.server_port}": "hjiywpgsjgjcbdssanko.supabase.co",
                      f"http://localhost:{server.server_port}": "discord.com"}
            original = engine.policy.Rules.page_allowed

            def mapped(rules, url):
                origin = f"{url.scheme()}://{url.authority()}"
                if origin in signin:
                    url = QUrl("https://" + signin[origin] + url.path())
                return original(rules, url)

            monkeypatch.setattr(engine.policy.Rules, "page_allowed", mapped)
            for port, (origin, path) in enumerate(zip(signin, ("/auth/v1/authorize", "/login")), 1549):
                load(origin + path)
                assert not guard.ports and shared.ports == {1548}
                assert js(page, "typeof window.__ttmtGamePort") == "undefined"
                js(page, "localStorage.setItem('test', 'signed in')")
                knock(None)
                bound[one] = port
                ctl._game_port_changed(one)
                assert not guard.ports and shared.ports == {1548}
                assert js(page, "typeof window.__ttmtGamePort") == "undefined"
                assert ended == [True] and not page.isLoading()
                knock(None)
            load(local_site)
            assert guard.ports == {1550} and shared.ports == {1548, 1550}
            assert js(page, "window.__ttmtGamePort") == 1550
            knock(1550)
            old = Path(profile.persistentStoragePath()).parent
            ctl.disconnect_site(TTRTRACKER)
            assert not old.is_dir()
            assert Path(ctl.profile(one).persistentStoragePath()).parent != old
            page = ctl.page_widget(one).page()
            page.loadFinished.connect(ended.append)
            for origin, path in zip(signin, ("/auth/v1/callback", "/login")):
                load(origin + path)
                assert js(page, "localStorage.getItem('test') || ''") == ""
        finally:
            server.shutdown()
            thread.join()
