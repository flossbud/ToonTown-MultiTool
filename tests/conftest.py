import sys
import os
from queue import Empty, SimpleQueue

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
# Qt's offscreen platform unless the run asks for another. A file that makes
# its QApplication without saying so otherwise aborts when it runs first on
# a machine with no display (it only ever passed after a file that set it).
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from utils import gui_gc

gui_gc.install()

import pytest
from PySide6.QtWidgets import QApplication

from scripts import qt_thread_probe

_qt_events = SimpleQueue()
_qt_counts = {"finalize": 0, "connect": 0, "signal": 0}
qt_thread_probe.install(events=_qt_events)


def _take_qt_errors():
    lines = []
    while True:
        try:
            kind, line = _qt_events.get_nowait()
        except Empty:
            break
        _qt_counts[kind] += 1
        lines.append(line)
    if not lines:
        return ""
    return ("A late worker event may belong to an earlier test. "
            "Check the thread and stack below.\n" + "".join(lines))


@pytest.hookimpl(hookwrapper=True, tryfirst=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    errors = _take_qt_errors()
    if errors:
        report = outcome.get_result()
        if report.failed:
            report.sections.append(("Qt worker violations", errors))
        else:
            report.outcome = "failed"
            report.longrepr = errors


@pytest.hookimpl(trylast=True)
def pytest_sessionfinish(session, exitstatus):
    # Include finalizers after the last teardown report. The event belongs
    # to the observed phase, which may differ from where the worker started.
    late = _take_qt_errors()
    terminal = session.config.pluginmanager.get_plugin("terminalreporter")
    if terminal:
        terminal.ensure_newline()
        if late:
            terminal.write_line(late)
        terminal.write_line("[QtThreads] " + " ".join(
            f"{kind}={count}" for kind, count in _qt_counts.items()))
    if any(_qt_counts.values()) and not exitstatus:
        session.exitstatus = pytest.ExitCode.TESTS_FAILED


@pytest.hookimpl(hookwrapper=True, tryfirst=True)
def pytest_runtest_protocol(item, nextitem):
    # After fixture teardown and reporting, on the thread owning Qt.
    yield
    gui_gc.collect()


# Retain the parent through session teardown if a worker outlives its test.
_live_job_owners = []


@pytest.fixture
def join_workers(request):
    import time

    def join(owner, threads):
        # A signal or fake process exit can precede Thread.run releasing its
        # target. Join while the service fakes and Qt parent are still intact.
        deadline = time.monotonic() + 5
        for thread in threads:  # a job can also launch a follow-up job
            if thread.ident is not None:
                thread.join(max(0, deadline - time.monotonic()))
            if thread.is_alive():
                _live_job_owners.append(owner)
                pytest.fail(f"{request.node.name} still has a live worker {thread.name}")

    return join


@pytest.fixture
def keep_worker_owners(monkeypatch, join_workers):
    """Track threads in a service module without changing threading globally."""
    import threading

    owners, threads = [], []

    class JobThreads:
        def Thread(self, *args, **kwargs):
            thread = threading.Thread(*args, **kwargs)
            threads.append(thread)
            return thread

        def __getattr__(self, name):
            return getattr(threading, name)

    factory = JobThreads()

    def track(module, owner):
        owners.append(owner)
        if module.threading is not factory:
            monkeypatch.setattr(module, "threading", factory)

    yield track
    join_workers(owners, threads)


@pytest.fixture
def service_job(keep_worker_owners):
    """Mirror LaunchTab parenting and outlive the worker's target cleanup."""
    from PySide6.QtCore import QObject

    owner = QObject()

    def make(cls, **kwargs):
        keep_worker_owners(sys.modules[cls.__module__], owner)
        return cls(owner, **kwargs)

    return make


@pytest.fixture(autouse=True)
def _isolate_real_config(tmp_path, monkeypatch):
    """Hard guard: no test may touch the developer's REAL config dir.

    macOS ``config_dir()`` ignores ``XDG_CONFIG_HOME`` and derives from ``HOME``
    (``~/Library/Application Support/...``). Tests that isolate only via
    ``XDG_CONFIG_HOME`` therefore write to the REAL dir on darwin and can wipe
    real ``accounts.json`` / vault files (this happened: the credential suites
    clobbered live accounts on a dev Mac). Redirecting ``HOME`` to a per-test
    tmp dir makes ``config_dir()`` land in tmp on every platform (darwin via
    ``HOME``; Linux via ``HOME/.config`` when no ``XDG_CONFIG_HOME`` is set),
    while leaving tests free to set their own ``TTMT_CONFIG_DIR`` /
    ``XDG_CONFIG_HOME`` on top (both take precedence in ``config_dir()``).
    """
    home = tmp_path / "_isolated_home"
    home.mkdir(exist_ok=True)
    monkeypatch.setenv("HOME", str(home))
    # A developer's own XDG_CONFIG_HOME wins over HOME in config_dir().
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    if sys.platform in ("win32", "darwin"):
        # The native store ignores PYTHON_KEYRING_BACKEND. Finish its
        # selection before any fixture installs a recording backend, and
        # keep tests without one away from the player's credential store.
        from utils.keyring_macos_stub import install_stub
        install_stub()
        from utils.native_keyring import keyring
        from keyring.backends import null
        keyring.set_keyring(null.Keyring())
    # keyring-debug.log's path is fixed when utils.credentials_manager is
    # imported. A test file that imports it at the top does so at collection,
    # before HOME is redirected, and every test after it then appended to the
    # real log. (Imported later, during a test, it lands in that test's HOME.)
    credentials = sys.modules.get("utils.credentials_manager")
    if credentials is not None:
        monkeypatch.setattr(credentials, "_DEBUG_LOG_PATH",
                            str(tmp_path / "keyring-debug.log"))


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture(autouse=True)
def _app_theme_put_back():
    """A theme applied in a test (a Settings row, a window's theme switch)
    restyles the whole test application: its stylesheet, its palette, and
    theme_manager's idea of what is applied. Put all three back after every
    test, or each later test that paints sees the dark #1a1a1a and fails
    depending on the order the files ran in. A bare QCoreApplication (a
    few service tests make one) has no stylesheet or palette to put back."""
    app = QApplication.instance()
    if not isinstance(app, QApplication):
        yield
        return
    from utils import theme_manager
    sheet, palette = app.styleSheet(), app.palette()
    applied = getattr(theme_manager, "_APPLIED_THEME", None)
    yield
    if app.styleSheet() != sheet:
        app.setStyleSheet(sheet)
    if app.palette() != palette:
        app.setPalette(palette)
    theme_manager._APPLIED_THEME = applied


@pytest.fixture(autouse=True)
def _shutdown_multitoon_input_services():
    """Defense in depth: after every test, walk all top-level Qt widgets,
    find any MultitoonTab (anything that owns an `input_service` attribute),
    and call `.shutdown()` on the service so its non-daemon worker thread
    exits and its Xlib MovementKeyGrabber connection is released.

    Without this, tests that construct MultitoonTab leak a non-daemon
    thread that blocks process exit. After enough leaked Python processes
    accumulate, the system's X11 server runs out of client slots and even
    unrelated apps (like the user's real TTMT launching a game) start
    failing with `Xlib.error.DisplayConnectionError: Maximum number of
    clients reached`.

    See: docs/handoff-pynput-x11-client-leak-bug.md
    """
    yield
    from PySide6.QtCore import QObject
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance()
    if not isinstance(app, QApplication):
        return   # none, or a bare QCoreApplication: no widgets to walk
    for top in app.topLevelWidgets():
        candidates = [top] + top.findChildren(QObject)
        for w in candidates:
            svc = getattr(w, "input_service", None)
            if svc is not None and hasattr(svc, "shutdown"):
                try:
                    svc.shutdown()
                except Exception:
                    pass
    # Deterministically destroy any lingering top-level widget trees while the
    # GIL is held. A built MultiToonTool window holds QGraphicsScene-backed
    # effects (glow / blur) deep in its tree; if those survive to the
    # interpreter's final GC, Python frees their Shiboken wrappers in a racy
    # order against Qt's C++ destruction, double-freeing the scene and crashing
    # the process with SIGSEGV (pytest then exits 139 even though every test
    # passed). Closing + deleteLater + draining the event loop here destroys the
    # C++ objects now, so the wrappers are already invalidated at exit.
    for top in list(app.topLevelWidgets()):
        try:
            top.close()
            top.deleteLater()
        except Exception:
            pass
    for _ in range(5):
        app.processEvents()


@pytest.fixture(autouse=True)
def _keep_headless_heartbeats(monkeypatch, join_workers):
    """A failed display open can outlive prepare() and the input service.

    The app owns its heartbeat. Without a Qt application each grabber has
    its own, so keep that reference on the test thread through target exit.
    """
    if not sys.platform.startswith("linux") or QApplication.instance() is not None:
        yield
        return
    from utils.x11_movement_grabber import MovementKeyGrabber

    beats, threads = [], []
    prepare = MovementKeyGrabber.prepare

    def track(grabber, *args, **kwargs):
        try:
            return prepare(grabber, *args, **kwargs)
        finally:
            if grabber._thread is not None and QApplication.instance() is None:
                beats.append(grabber._beat)
                threads.append(grabber._thread)

    monkeypatch.setattr(MovementKeyGrabber, "prepare", track)
    yield
    if threads:
        join_workers(beats, threads)


@pytest.fixture(autouse=True)
def _no_real_hotkey_grabs(monkeypatch):
    """Full-window tests must never install real X root grabs (F5, Ctrl+1..5)
    on the developer's live session; provider behavior is unit-tested against
    fakes in tests/test_global_hotkeys_x11.py."""
    try:
        from services.global_hotkeys import X11GlobalHotkeys
    except Exception:
        return
    # Close the wake pipe __init__ opened so the stubbed provider leaks no fds.
    monkeypatch.setattr(X11GlobalHotkeys, "start",
                        lambda self: (self._close_wake_pipe(), False)[1])


@pytest.fixture(autouse=True)
def _offline_renders(tmp_path):
    """Offline by construction: every test runs against an isolated ToonRenders
    whose downloads never run, so a widget that asks `ToonRenders.instance()`
    can never lazily build the real facade (real `download_pose`, real pool)
    just because a test forgot to request `render_cache`. The store lives
    under this test's tmp_path; the singleton is reset afterwards."""
    from utils.render_prefetcher import RenderPrefetcher
    from utils.toon_render_store import ToonRenderStore
    from utils.toon_renders import ToonRenders
    from utils.rendition_poses import DownloadError

    def _offline(dna, pose):
        raise DownloadError("timeout", None, "tests are offline")

    store = ToonRenderStore(str(tmp_path / "renders"))
    pf = RenderPrefetcher(store, downloader=_offline, executor=_NeverRuns())
    facade = ToonRenders(store, pf)
    ToonRenders.install_for_tests(facade)
    yield facade, store, pf
    ToonRenders.install_for_tests(None)


@pytest.fixture
def render_cache(qapp, _offline_renders):
    """The isolated ToonRenders `_offline_renders` already installed for this
    test, as (facade, store, prefetcher). Every grandstand/radial/preview test
    that puts renders on disk or fires the cache's signals asks for this."""
    return _offline_renders


class _NeverRuns:
    """Executor that accepts work and never runs it: tests must never wait on
    a download, and a queued item is observable via prefetcher.pending_count."""
    def submit(self, fn, *a):
        from concurrent.futures import Future
        return Future()


@pytest.fixture(autouse=True)
def _previous_launcher_unless_asked(monkeypatch):
    """Grandstand is the shipped default, but this suite was written while it
    sat behind TTMT_GRANDSTAND=1: hundreds of launcher tests leave the
    variable unset and mean the previous launcher. Pin that meaning here, so
    a test gets Grandstand only by asking for it. Returns the shipped value
    for the one test that checks it."""
    import utils.widgets.grandstand.view as view
    shipped = view.GRANDSTAND_DEFAULT
    monkeypatch.setattr(view, "GRANDSTAND_DEFAULT", False)
    return shipped


@pytest.fixture(autouse=True)
def _pointer_put_back():
    """The pointer where it was before the test. QTest.mouseMove moves the
    test application's one global pointer (offscreen too), and nothing puts
    it back: a strip a later test shows under that point gets an enter
    event and shows its grip, as it should with a pointer on it, and the
    grip tests that expect no pointer there fail depending on the order
    the files ran in (test_strips_chat's passthru click before
    test_strips_grip_reach: 9 failures)."""
    from PySide6.QtGui import QGuiApplication
    if not isinstance(QGuiApplication.instance(), QGuiApplication):
        yield
        return
    from PySide6.QtGui import QCursor
    # Read through the function as it is now: a test may monkeypatch
    # QCursor.pos, and monkeypatch is undone only after this teardown.
    pos, set_pos = QCursor.pos, QCursor.setPos
    before = pos()
    yield
    if pos() != before:
        set_pos(before)


@pytest.fixture(autouse=True)
def _app_environment_put_back():
    """The app's own TTMT_* switches as they were before the test. One
    written straight into os.environ (by a test, or by the code under test)
    otherwise changes what every later test runs: the launchpad window's
    TTMT_GRANDSTAND=1 once turned 18 classic launcher tests into Grandstand
    ones whenever they ran after a window test."""
    before = {k: v for k, v in os.environ.items() if k.startswith("TTMT_")}
    yield
    for key in [k for k in os.environ if k.startswith("TTMT_") and k not in before]:
        del os.environ[key]
    for key, value in before.items():
        if os.environ.get(key) != value:
            os.environ[key] = value


@pytest.fixture(autouse=True)
def _no_web_engine_unless_asked(monkeypatch):
    """The app starts QtWebEngine for its web panels when the bindings are
    installed. No test should build a Chromium engine by accident (every
    window test would): the web panels are off unless a test asks, by
    passing its own environment to create_web_panels or by building an
    engine itself. Nor does a test scan the system's processes and sockets
    for the games' Companion App ports (a test passes its own port map)."""
    monkeypatch.setenv("TTMT_WEB_PANELS", "0")
    monkeypatch.setattr("utils.webpanels.panels._ttr_port_scan", None)
