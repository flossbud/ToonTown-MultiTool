"""Optional QtWebEngine host for the web panels.

create_engine imports the bindings on demand. Every toon has its own copy of a
site: an instance, named by a key (utils/webpanels/sites.py: "toonhq@0"; a
bare site id is the site's first instance). The copies of one site are tabs of
one browser: they share the site's QWebEngineProfile (web-panels/<site>.<id>/), so
one sign-in serves them all, and each has its own page and view, so two toons
can look at different things side by side.

profile(key) returns the site's profile, creating the instance's hidden view
and page on first use without navigating. page_widget(key) returns the
existing view or None. The presenter may reparent the view and must release it
before teardown. _unload(key) frees an instance's page; Disconnect
(_clear_session(site)) frees every instance of the site and deletes its
storage.

handle_permission(site_id, page, request) handles each native permission
request. A grant requires the tracker as both requesting and top-level origin.
Where Qt has no such permission to grant (every release up to 6.12), the
tracker's profile is prepared by utils/webpanels/local_access.py instead;
local_access[site_id] says which of the two applies. The same module binds an
instance's page to the Companion port of its own toon's game, which the
controller supplies through game_port(key).
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import partial
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile
import time
from weakref import WeakValueDictionary

from PySide6.QtCore import QCoreApplication, QEvent, QEventLoop, Qt, QTimer, QUrl, qVersion
from shiboken6 import delete, isValid

from utils.build_flavor import config_dir
from utils.webpanels import local_access, policy, state as S
from utils.webpanels.panels import WebPanels
from utils.webpanels.profile_folders import ProfileFolders
from utils.webpanels.sites import (SITE_IDS, TOONHQ, TTRTRACKER, instance_key, is_site, site,
                                   site_of, slot_of)
from utils.open_url import open_url, web_link


def _open_external(url):
    # Encoded so even a browser registered with a bare %1 gets one argument.
    encoded = url.toString(QUrl.FullyEncoded)
    if not policy.external(url) or not web_link(encoded):
        return False
    # Not QDesktopServices: from the AppImage its xdg-open inherits our bundled
    # libraries and opens nothing, while Qt reports success.
    return open_url(encoded)


TRACKER_SIGN_IN_HINT = ". Use TTR Tracker in your normal browser to sign in."


def _sign_in_hint(sid, url):
    if sid == TTRTRACKER and policy.tracker_login_link(url):
        return TRACKER_SIGN_IN_HINT
    host = "." + url.host()
    other = sid == TOONHQ and host.endswith((".discord.com", ".discordapp.com", ".accounts.google.com"))
    return ". Use email to sign in here." if other else ""


def _new_window(request):
    return request.isUserInitiated() and _open_external(request.requestedUrl())


@dataclass
class _Tab:
    profile: object
    view: object
    page: object
    has_document: bool = False


# A controller owns the pages. The application owns persistent profiles.
# Reopening one on the same path while its last SQLite commit is still
# queued would give the new pages an empty cookie store until restart.
_FOLDERS = ProfileFolders()
_PROFILES = {}
_CONTROLLERS = WeakValueDictionary()


def close_profiles():
    """At application exit, after every window has released its pages."""
    while _PROFILES:
        _, (profile, _) = _PROFILES.popitem()
        if isValid(profile):
            delete(profile)



_HANG_UP_MS = 600      # how long a page going away waits for the game to hang up


class _ByInstance(dict):
    """A dict indexed by instance. "toonhq" and "toonhq@0" are the same
    instance, so they can never get two pages on one storage folder."""

    @staticmethod
    def _k(key):
        return instance_key(site_of(key), slot_of(key))

    def __getitem__(self, key):
        return super().__getitem__(self._k(key))

    def __setitem__(self, key, value):
        super().__setitem__(self._k(key), value)

    def __contains__(self, key):
        return super().__contains__(self._k(key))

    def get(self, key, default=None):
        return super().get(self._k(key), default)

    def pop(self, key, default=None):
        return super().pop(self._k(key), default)


def _profile_folder(home: Path, version: str) -> Path:
    """Do not let an older Chromium open a profile after an OS rollback.

    Existing unmarked installs upgrade in place. A downgrade uses its own
    version-specific storage and cache under the same Disconnect boundary.
    """
    def parts(text):
        if not re.fullmatch(r"[0-9]{1,9}(?:\.[0-9]{1,9}){3}", text):
            raise ValueError("unknown browser version")
        return tuple(map(int, text.split(".")))

    current = parts(version)
    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    marker = home / "chromium.version"
    try:
        with marker.open(encoding="ascii") as f:
            previous = parts(f.read(48))
    except FileNotFoundError:
        previous = ()
    except ValueError:
        previous = None
    if previous is None or previous > current:
        separate = home / ("compat-" + version)
        separate.mkdir(mode=0o700, exist_ok=True)
        return separate
    if previous != current:
        # Mark before Chromium is allowed to open the old session. If we
        # cannot record the upgrade, leave the profile unopened.
        with tempfile.NamedTemporaryFile(dir=home, delete=False) as tmp:
            tmp.write(version.encode("ascii"))
        try:
            os.replace(tmp.name, marker)
        finally:
            Path(tmp.name).unlink(missing_ok=True)
    return home


class QtWebPanels(WebPanels):
    ENGINE = "qtwebengine"

    def __init__(self, settings, parent, core, view_type, page_type):
        super().__init__(settings, parent)
        self.engine_stamp = f"{self.ENGINE} {qVersion()} chromium {core.qWebEngineChromiumVersion()}"
        self._core = core
        self._view_type = view_type
        self._page_type = page_type
        self._tabs = _ByInstance()   # instance -> _Tab
        self._root = Path(config_dir()).resolve() / "web-panels"
        if self._root in _CONTROLLERS:
            raise RuntimeError("site pages already have a controller")
        _CONTROLLERS[self._root] = self
        self.local_access = {}       # site id -> how its profile was prepared
        self._bound = _ByInstance()  # port prepared for Tracker, suspended on sign-in pages
        self._start_loads = {}       # instance loading its start page -> visit time before it
        for sid in SITE_IDS:
            try:
                active, cleared = _FOLDERS.sweep(self._root, sid)
                if cleared and not active:
                    self._update(sid, connected=False, account=None, load=S.UNLOADED)
                if self._root / sid in active:
                    self._one_profile_again(sid)
            except OSError as exc:
                self._update(sid, connected=False, account=None, load=S.UNLOADED)
                print(f"[WebPanels] could not finish clearing {sid}: {exc}")

    def available(self):
        return not self._closed

    # -- storage: web-panels/<site>.<id>/ ------------------------------------------

    def _one_profile_again(self, sid):
        """For a short while every toon had a profile of its own, in
        web-panels/<site>/toon-<n>/. Toon 1's, which was the single profile
        before that, is the site's again; the others are dropped."""
        home = self._root / sid
        try:
            first = home / "toon-1"
            if first.is_dir() and not (home / "storage").exists():
                for part in ("storage", "cache"):
                    if (first / part).is_dir():
                        (first / part).rename(home / part)
            for extra in home.glob("toon-*"):
                shutil.rmtree(extra, ignore_errors=True)
        except OSError as exc:
            print(f"[WebPanels] could not put the {sid} profile back in one place: {exc}")

    # -- one page per instance -------------------------------------------------

    def self_check_page(self, port):
        """The packaged probe gets a disposable profile limited to its own server."""
        if TOONHQ in self._tabs:
            raise RuntimeError("The web check must start with a fresh controller")
        profile = self._core.QWebEngineProfile(self)
        local_access.guard_profile(profile, policy.Rules("", f"http://127.0.0.1:{int(port)}"))
        return self._tab(TOONHQ, profile).page

    def _tab(self, key, profile=None):
        sid = site_of(key)
        if self._closed or not is_site(sid):
            return None
        if key in self._tabs:
            return self._tabs[key]
        if profile is None:
            profile = self._site_profile(sid)
        view = self._view_type()
        try:
            page = self._page_type(profile, view)
            # Asking page.profile() can tie the shared wrapper to this page's
            # lifetime on PySide. Keep the interceptor from the original owner.
            page.site_guard = profile.findChild(local_access._guard_type(), local_access.PROFILE_GUARD)
            page.address_changed = partial(self._nav, key)
            page.setVisible(False)
            attr = self._core.QWebEngineSettings.WebAttribute
            for option in (attr.FocusOnNavigationEnabled, attr.AllowWindowActivationFromJavaScript,
                           attr.JavascriptCanAccessClipboard, attr.JavascriptCanPaste):
                page.settings().setAttribute(option, False)
            page.settings().setUnknownUrlSchemePolicy(
                self._core.QWebEngineSettings.UnknownUrlSchemePolicy.DisallowUnknownUrlSchemes)
            view.setPage(page)
            view.setContextMenuPolicy(Qt.ActionsContextMenu)
            for action in (page.WebAction.Copy, page.WebAction.Paste):
                view.addAction(page.action(action))
            page.permissionRequested.connect(partial(self.handle_permission, sid, page))
            page.fileSystemAccessRequested.connect(lambda request: request.reject())
            page.registerProtocolHandlerRequested.connect(lambda request: request.reject())
            page.desktopMediaRequested.connect(lambda request: request.cancel())
            page.selectClientCertificate.connect(lambda request: request.selectNone())
            page.newWindowRequested.connect(page.open_window)
            page.loadFinished.connect(page.watch_input)
            page.watch_input()
            page.loadingChanged.connect(partial(self._loading, key))
            page.urlChanged.connect(partial(self._url_moved, key))
            page.renderProcessTerminated.connect(partial(self._crashed, key))
            self._bind(key, page)
        except Exception:
            delete(view)
            raise
        tab = _Tab(profile, view, page)
        self._tabs[key] = tab
        return tab

    def _site_profile(self, sid):
        """The one profile every instance of the site shares: the same
        cookies and storage, as tabs of one browser have."""
        key = self._root, sid
        if key in _PROFILES:
            profile, self.local_access[sid] = _PROFILES[key]
            return profile
        folder = _FOLDERS.open(*key)
        app = QCoreApplication.instance()
        cls = self._core.QWebEngineProfile
        version = self._core.qWebEngineChromiumVersion()
        if not isinstance(version, str):
            version = bytes(version).decode("ascii")
        folder = _profile_folder(folder, version)
        # Qt 6.8 configures a named profile before attaching its first page.
        # Newer Qt can apply the same settings before opening Chromium storage.
        builder_type = getattr(self._core, "QWebEngineProfileBuilder", None)
        config = builder_type() if builder_type else cls(sid, app)
        config.setPersistentStoragePath(str(folder / "storage"))
        config.setCachePath(str(folder / "cache"))
        config.setPersistentCookiesPolicy(cls.PersistentCookiesPolicy.ForcePersistentCookies)
        config.setPersistentPermissionsPolicy(cls.PersistentPermissionsPolicy.AskEveryTime)
        profile = config.createProfile(sid, app) if builder_type else config
        if profile is None:
            raise RuntimeError("profile storage is unavailable")
        profile.downloadRequested.connect(lambda download: download.cancel())
        # Tracker shares its profile with its sign-in pages. Only its own
        # origin gets the game scripts and permission checks.
        local_access.guard_profile(profile, policy.for_site(sid))
        self.local_access[sid] = local_access.install(profile, sid)
        _PROFILES[key] = profile, self.local_access[sid]
        return profile

    def _game_port(self, key):
        """No window-to-port match means no access to a game."""
        try:
            port = self.game_port(key)
        except Exception:
            return None
        return port if port in policy.COMPANION_PORTS else None

    def _bind(self, key, page):
        """Each instance's page reaches only the game of its own toon."""
        port = self._game_port(key)
        if local_access.bind_game_port(page, site_of(key), port):
            self._bound[key] = port

    def _hang_up(self, keys):
        """Close these pages' connections to the game with the WebSocket
        closing handshake, and wait (briefly) for the game's answer.

        Games have gone deaf to every program when MultiTool quit with
        tracker pages connected (utils/webpanels/local_access.py). Left to
        itself the engine says goodbye on its own schedule and does not
        wait; here the page closes each socket and nothing is torn down
        until the game has answered or the wait is over. In-page sign-in
        navigation starts the close in suspend_game without a nested wait."""
        pending = {}
        for key in keys:
            tab = self._tabs.get(key)
            if (tab is not None and tab.has_document and isValid(tab.page)
                    and local_access.needs_local_access(site_of(key)) and not tab.page.game_suspended):
                local_access.guard_game_port(tab.page, None)
                pending[key] = None                 # not answered yet
                tab.page.runJavaScript(local_access.HANG_UP, 0,
                                       partial(self._still_open, pending, key))
        deadline = time.monotonic() + _HANG_UP_MS / 1000.0
        loop = QEventLoop.ProcessEventsFlag.ExcludeUserInputEvents
        while pending and time.monotonic() < deadline:
            QCoreApplication.processEvents(loop, 10)
            for key, left in list(pending.items()):
                tab = self._tabs.get(key)
                if left == 0 or tab is None or not isValid(tab.page):
                    del pending[key]
                elif left is not None:              # asked; look again
                    pending[key] = None
                    tab.page.runJavaScript(local_access.STILL_OPEN, 0,
                                           partial(self._still_open, pending, key))
            time.sleep(0.005)
        if pending:
            print(f"[WebPanels] the game did not hang up in {_HANG_UP_MS} ms: "
                  + ", ".join(sorted(str(k) for k in pending)))

    @staticmethod
    def _still_open(pending, key, count):
        if key in pending:
            pending[key] = int(count or 0)

    def _game_port_changed(self, key):
        """The game on this instance's strip got, lost or changed its
        Companion port: later loads are bound to it, and a page that is
        already there is told and loaded again so it looks for the game."""
        tab = self._tabs.get(key)
        port = self._game_port(key)
        if tab is None or self._bound.get(key, "unbound") == port:
            return
        if not local_access.needs_local_access(site_of(key)):
            return
        # Do not authorise the next game while the old page is hanging up.
        if tab.has_document and not tab.page.game_suspended:
            self._hang_up([key])
            if self._tabs.get(key) is not tab:
                return
            port = self._game_port(key)
        if tab.page.game_suspended:
            # A restart of the game must neither reload a sign-in form nor
            # give it the new port. Prepare only the next Tracker document.
            local_access.prepare_game_script(tab.page, site_of(key), port)
            self._bound[key] = port
            return
        local_access.bind_game_port(tab.page, site_of(key), port)
        self._bound[key] = port
        if tab.has_document:
            tab.page.runJavaScript(local_access.set_game_port_source(port))
            tab.page.triggerAction(tab.page.WebAction.Reload)

    def profile(self, key):
        tab = self._tab(key)
        return tab.profile if tab else None

    def page_widget(self, key):
        tab = self._tabs.get(key)
        return tab.view if tab else None

    @staticmethod
    def handle_permission(site_id, page, request):
        # Only a native Qt permission can authorize the tracker. Prefer a
        # loopback-only grant if the embedding API distinguishes LAN and loopback.
        kind = request.permissionType()
        enum = type(kind)
        loopback = getattr(enum, "LoopbackNetworkAccess", None)
        allowed = loopback if loopback is not None else getattr(enum, "LocalNetworkAccess", None)
        if (site_id == TTRTRACKER and allowed is not None and kind == allowed
                and policy.for_site(TTRTRACKER).owns(request.origin())
                and policy.for_site(TTRTRACKER).owns(page.url())):
            request.grant()
        else:
            request.deny()

    def page_notice(self, key):
        tab = self._tabs.get(key)
        return tab.page.notice if tab else ""

    def page_url(self, key):
        tab = self._tabs.get(key)
        if tab and not tab.page.url().isEmpty():
            return tab.page.url().toString()
        sid = site_of(key)
        return site(sid).start_url if is_site(sid) else ""

    def _url_moved(self, key, *_):
        """The page moved or a load ended: Back and the address follow, a
        turn later, once the page's history has the new entry."""
        tab = self._tabs.get(key)
        if tab and site_of(key) == TTRTRACKER:
            page = tab.page
            if not page.site_guard.rules.owns(page.url()):
                page.suspend_game()
            elif page.game_suspended:
                # Only restore after a real Tracker address, never on the
                # strength of a requested callback that may redirect again.
                self._bind(key, page)
                page.game_suspended = False
                # Neither a page that never left after all nor, on Qt 6.12, one
                # that came back by itself was given the current port.
                page.runJavaScript(local_access.set_game_port_source(self._bound.get(key)))
        QTimer.singleShot(0, self, lambda k=key: self._tabs.get(k) and self._nav(k))

    def _loading(self, key, info):
        if self._closed or key not in self._tabs:
            return
        status = info.status()
        values = self._core.QWebEngineLoadingInfo.LoadStatus
        if status != values.LoadStartedStatus:
            self._url_moved(key)
        tab = self._tabs[key]
        if status == values.LoadStartedStatus:
            self._update(key, load=S.LOADING)
        elif status == values.LoadSucceededStatus or (
                status == values.LoadStoppedStatus and tab.page.refused
                and key in self._start_loads and not tab.has_document
                and tab.page.site_guard.rules.page_allowed(tab.page.history().currentItem().url())
                and tab.page.history().currentItem().lastVisited() != self._start_loads[key]):
            # A start page can try to leave from an inline script. Chromium
            # stops loading but keeps that committed page. A server redirect
            # before a document leaves the history as it was: empty, or at an
            # error page or a crashed page from an earlier try.
            tab.has_document = True
            if key in self._start_loads:
                # Where the start page ended (after any redirect) counts as
                # the start for Back.
                self._start_loads.pop(key, None)
                self._landed_at_start(key, tab.page.url().toString())
            self._update(key, load=S.READY)
        elif self._tabs[key].page.refused and self._tabs[key].has_document:
            # Qt can report a rejected navigation as a load failure. Keep the
            # document the player was reading and never retry the blocked URL.
            self._update(key, load=S.READY)
        elif status == values.LoadStoppedStatus:
            # For example a refused download leaves the previous page usable.
            self._update(key, load=S.READY if self._tabs[key].has_document else S.ERROR)
        elif status == values.LoadFailedStatus:
            self._tabs[key].has_document = False
            self._update(key, load=S.ERROR)

    def _crashed(self, key, *_):
        if not self._closed and key in self._tabs:
            self._tabs[key].has_document = False
            self._update(key, load=S.ERROR)

    def _load(self, key):
        sid = site_of(key)
        if self._closed or not is_site(sid):
            return
        try:
            tab = self._tab(key)
        except (OSError, RuntimeError) as exc:
            print(f"[WebPanels] cannot open the {key} profile: {exc}")
            self._update(key, load=S.ERROR)
            return
        self._game_port_changed(key)      # the game may have started since
        self._update(key, load=S.LOADING)
        if self._tabs.get(key) is tab:
            self._open_start(key, tab)

    def _open_start(self, key, tab):
        # When the page now in the history was opened. A new time later means
        # that this load brought a document of its own.
        self._start_loads[key] = tab.page.history().currentItem().lastVisited()
        tab.page.load(QUrl(site(site_of(key)).start_url))

    # -- Back: the page's own history, else the site's start page -------------

    def _history_can_go_back(self, key):
        tab = self._tabs.get(key)
        return bool(tab and isValid(tab.page) and tab.page.history().canGoBack())

    def _history_back(self, key):
        tab = self._tabs.get(key)
        if tab and isValid(tab.page):
            tab.page.history().back()

    def _load_start(self, key):
        tab = self._tabs.get(key)
        if tab and isValid(tab.page):
            self._open_start(key, tab)

    def _release(self, key, hung_up=False):
        if not hung_up:
            self._hang_up([key])
        tab = self._tabs.pop(key, None)
        if tab and key in self._bound and isValid(tab.page):
            local_access.guard_game_port(tab.page, None)
        self._bound.pop(key, None)
        self._start_loads.pop(key, None)
        if tab and isValid(tab.view):
            # The page is parented to the view: both go, on the GUI thread.
            delete(tab.view)
            if tab.profile.isOffTheRecord():
                delete(tab.profile)

    def _unload(self, key):
        """Free this instance's page and view. The site's sign-in is not
        its own to take: the other toons' copies share it."""
        if not self._closed:
            self._release(key)

    def _clear_session(self, site_id):
        """Disconnect: every toon's copy of the site goes, storage included."""
        if not is_site(site_id) or self._closed:
            return
        keys = [k for k in self._tabs if site_of(k) == site_id]
        self._hang_up(keys)
        for key in keys:
            self._release(key, hung_up=True)
        profile, _ = _PROFILES.pop((self._root, site_id), (None, None))
        if profile is not None and isValid(profile):
            delete(profile)
        try:
            _FOLDERS.disconnect(self._root, site_id)
        except OSError as exc:
            print(f"[WebPanels] could not finish clearing {site_id}: {exc}")

    def shutdown(self):
        if self._closed:
            return
        self._hang_up(list(self._tabs))      # before anything is torn down
        super().shutdown()
        for key in list(self._tabs):
            self._release(key, hung_up=True)
        _CONTROLLERS.pop(self._root, None)

    def close_profiles(self):
        close_profiles()


def refused_here(environ=None):
    """Why the engine must not be started in this process, or None.

    As root on Linux, Chromium ends the whole process the moment it starts
    ("Running as root without --no-sandbox is not supported"), and that
    process is MultiTool. Seen with Qt 6.11; with the sandbox switched off by
    the environment the same run loads its page."""
    environ = os.environ if environ is None else environ
    if (sys.platform.startswith("linux") and os.geteuid() == 0
            and not environ.get("QTWEBENGINE_DISABLE_SANDBOX")
            and "--no-sandbox" not in environ.get("QTWEBENGINE_CHROMIUM_FLAGS", "")):
        return "Chromium does not start as root"
    return None


RENDER_ENV = "TTMT_WEB_PANELS_GPU"


def prepare_rendering(environ=None):
    """Choose how pages are drawn, before anything of the engine exists, and
    say which: "software" or "gpu".

    On Linux the pages are drawn in software. Chromium ends the whole
    process when its GPU set-up fails, and that is not something a check
    beforehand can rule out: on an X display without GLX, Qt itself still
    makes a working OpenGL context (through EGL) and Qt 6.11's engine then
    aborts with "GLOzone not found"; on a display that has GLX but no usable
    configuration, Qt 6.8's aborts with "Could not initialize GLX". With Qt
    Quick's software backend the engine never sets a GPU up, so neither can
    happen, and a window that gets a page keeps its plain surface. The two
    sites are small, mostly static pages.

    Qt 6.8's engine (the packaged builds) still asks Qt's X11 plugin for a
    GLX context while it starts, software backend or not, and where the
    display's GLX has no configuration to offer (Xvfb with Mesa 25: Ubuntu
    24.04, Fedora, Arch) Qt ends the process there: "Could not initialize
    GLX". Nothing else in the app draws with OpenGL, so in software mode the
    plugin is told to load no OpenGL integration at all
    (QT_XCB_GL_INTEGRATION=none): with no GLX to ask, that cannot happen.
    Qt reads it when OpenGL is first wanted; main.py calls this before the
    QApplication exists, so it is always in time.

    TTMT_WEB_PANELS_GPU=1 asks for GPU drawing on Linux; a QT_QUICK_BACKEND
    or QT_XCB_GL_INTEGRATION already in the environment is left alone.
    Windows and macOS keep Qt's default."""
    environ = os.environ if environ is None else environ
    if not sys.platform.startswith("linux"):
        return "software" if environ.get("QT_QUICK_BACKEND") == "software" else "gpu"
    if environ.get(RENDER_ENV) == "1":
        return "software" if environ.get("QT_QUICK_BACKEND") == "software" else "gpu"
    environ.setdefault("QT_QUICK_BACKEND", "software")
    if environ["QT_QUICK_BACKEND"] != "software":
        return "gpu"
    environ.setdefault("QT_XCB_GL_INTEGRATION", "none")
    return "software"


def create_engine(settings=None, parent=None):
    """Return the real controller, or None if the optional bindings cannot load
    or the engine must not be started here (refused_here)."""
    reason = refused_here()
    if reason:
        print(f"[WebPanels] no engine: {reason}")
        return None
    render = prepare_rendering()
    try:
        from PySide6 import QtWebEngineCore as core
        from PySide6.QtWebEngineWidgets import QWebEngineView
    except (ImportError, OSError) as exc:
        # Say why: on a packaged build this is the only trace of a library
        # the engine could not find.
        print(f"[WebPanels] no engine: {type(exc).__name__}: {exc}")
        return None

    class PanelPage(core.QWebEnginePage):
        notice = ""
        refused = False
        pressed = None
        mouse_down = False
        game_suspended = False

        def suspend_game(self):
            if not self.game_suspended:
                self.game_suspended = True
                local_access.guard_game_port(self, None)
                # Start closing the old document's sockets without pumping
                # events inside Qt's navigation decision.
                if self.site_guard.rules.owns(self.url()):
                    self.runJavaScript(local_access.HANG_UP)

        def watch_input(self):
            # The web contents receive input on the view's focus proxy.
            # Reattach when a navigation replaces that widget.
            view = self.parent()
            target = view.focusProxy() or view
            target.installEventFilter(self)

        def eventFilter(self, watched, event):
            kind = event.type()
            if kind == QEvent.Hide:
                self.pressed = None
            elif event.spontaneous() and self.isVisible():
                if kind == QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
                    self.mouse_down = True
                    self.pressed = time.monotonic()
                elif kind == QEvent.MouseButtonRelease and event.button() == Qt.LeftButton:
                    # A long click follows the link on release. Never revive
                    # a press spent on a popup, navigation or hidden view.
                    if self.mouse_down and self.pressed is not None:
                        self.pressed = time.monotonic()
                    self.mouse_down = False
                elif (kind == QEvent.KeyPress and not event.isAutoRepeat()
                      and event.key() in (Qt.Key_Return, Qt.Key_Enter)):
                    self.mouse_down = False
                    self.pressed = time.monotonic()
            return super().eventFilter(watched, event)

        def tell(self, message):
            if not self.isVisible():
                return
            self.notice = message
            self.address_changed()
            if not hasattr(self, "notice_timer"):
                self.notice_timer = QTimer(self)
                self.notice_timer.setSingleShot(True)
                self.notice_timer.timeout.connect(self.clear_notice)
            self.notice_timer.start(5000)

        def clear_notice(self):
            self.notice = ""
            self.address_changed()

        def external_result(self, url, opened):
            host = url.host()
            message = f"Opened {host} in your browser" if opened else f"Couldn’t open {host}"
            self.tell(message + _sign_in_hint(self.site_guard.rules.sid, url))

        def refuse(self, url):
            # Also when the site's own address redirects there (its Discord button may).
            self.tell("This page can’t open here" + _sign_in_hint(self.site_guard.rules.sid, url))

        def open_window(self, request):
            self.pressed = None
            url = request.requestedUrl()
            if not self.isVisible() or not self.site_guard.rules.sid:
                return
            if not request.isUserInitiated() or not policy.external(url):
                self.refuse(url)
                return
            rules = self.site_guard.rules
            if rules.sid == TTRTRACKER:
                if rules.page_allowed(url):
                    self.load(url)
                    return
                if policy.tracker_login_link(url):
                    self.refuse(url)
                    return
            self.external_result(url, _new_window(request))

        def acceptNavigationRequest(self, url, navigation_type, is_main_frame):
            if not is_main_frame:
                return super().acceptNavigationRequest(url, navigation_type, False)
            pressed, self.pressed = self.pressed, None
            rules = self.site_guard.rules
            self.refused = not rules.page_allowed(url)
            if not self.refused:
                if rules.sid == TTRTRACKER and not rules.owns(url):
                    self.suspend_game()
                if self.notice:
                    self.clear_notice()
                return super().acceptNavigationRequest(url, navigation_type, True)
            if rules.sid == TTRTRACKER and policy.tracker_login_link(url):
                self.refuse(url)
                return False
            # LinkClicked alone also covers a script assigning location.href.
            if (self.isVisible() and rules.sid and policy.external(url)
                    and navigation_type == self.NavigationType.NavigationTypeLinkClicked
                    and pressed is not None and time.monotonic() - pressed <= 1):
                self.external_result(url, _open_external(url))
            else:
                self.refuse(url)
            return False

        def javaScriptConsoleMessage(self, *_):
            """Qt prints these, on Linux into the system's journal. Chromium's
            own messages quote the page's address, a sign-in code included."""

        # Hidden pages cannot open a modal dialog while the player is in-game.
        def javaScriptAlert(self, origin, text):
            if self.isVisible():
                super().javaScriptAlert(origin, text)

        def javaScriptConfirm(self, origin, text):
            return self.isVisible() and super().javaScriptConfirm(origin, text)

        def javaScriptPrompt(self, origin, text, default):
            if self.isVisible():
                return super().javaScriptPrompt(origin, text, default)
            return False, ""

        def chooseFiles(self, mode, old_files, accepted_mimes):
            if self.isVisible():
                return super().chooseFiles(mode, old_files, accepted_mimes)
            return []

    panels = QtWebPanels(settings, parent, core, QWebEngineView, PanelPage)
    binding = policy.for_site(TTRTRACKER)
    routes = "+".join(k for k, on in (("ws", binding.websocket), ("http", binding.http)) if on)
    panels.engine_stamp += f" render={render} game-binding={routes or 'none'} site-rules=direct"
    return panels
