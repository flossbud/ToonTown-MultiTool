"""Optional QtWebEngine host for the web panels.

create_engine imports the bindings on demand. Every toon has its own copy of a
site: an instance, named by a key (utils/webpanels/sites.py: "toonhq@0"; a
bare site id is the site's first instance). Each instance has its own
QWebEngineProfile (web-panels/<site>/toon-<n>/), page and view, so two toons
can be signed in differently and looked at side by side.

profile(key) returns the instance's profile, creating its hidden view and page
on first use without navigating. page_widget(key) returns the existing view or
None. The presenter may reparent the view and must release it before teardown.
_unload(key) frees an instance and keeps its storage; Disconnect
(_clear_session(site)) frees every instance of the site and deletes them.

handle_permission(site_id, page, request) handles each native permission
request. A grant requires the tracker as both requesting and top-level origin.
Where Qt has no such permission to grant (every release up to 6.12), the
tracker's profiles are prepared by utils/webpanels/local_access.py instead;
local_access[key] says which of the two applies. The same module binds an
instance's pages to the Companion port of its own toon's game, which the
controller supplies through game_port(key).
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import partial
import os
from pathlib import Path
import shutil
import sys

from PySide6.QtCore import Qt, QUrl, qVersion
from PySide6.QtGui import QDesktopServices
from shiboken6 import delete, isValid

from utils.build_flavor import config_dir
from utils.webpanels import local_access, state as S
from utils.webpanels.panels import WebPanels
from utils.webpanels.sites import (SITE_IDS, TTRTRACKER, instance_key, is_site, site,
                                   site_of, slot_of)


def _tracker_origin(url):
    return (url.scheme() == "https" and url.host() == site(TTRTRACKER).host
            and url.port(443) == 443 and not url.userInfo())


def _new_window(request):
    url = request.requestedUrl()
    if (request.isUserInitiated() and url.isValid() and url.host()
            and url.scheme() in ("http", "https")):
        QDesktopServices.openUrl(url)


@dataclass
class _Tab:
    profile: object
    view: object
    page: object
    has_document: bool = False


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


class QtWebPanels(WebPanels):
    ENGINE = "qtwebengine"

    def __init__(self, settings, parent, core, view_type, page_type):
        super().__init__(settings, parent)
        self.engine_stamp = f"{self.ENGINE} {qVersion()} chromium {core.qWebEngineChromiumVersion()}"
        self._core = core
        self._view_type = view_type
        self._page_type = page_type
        self._tabs = _ByInstance()   # instance -> _Tab
        self._root = Path(config_dir()) / "web-panels"
        self._pending_clear = set()
        self.local_access = _ByInstance()   # instance -> how its profile was prepared
        self._bound = _ByInstance()  # instance -> the game port its pages may reach
        for sid in SITE_IDS:
            if self._marker(sid).exists():
                self._clear_session(sid)
                self._update(sid, connected=False, account=None, load=S.UNLOADED)
            else:
                self._adopt_single_profile(sid)

    def available(self):
        return not self._closed

    # -- storage: web-panels/<site>/toon-<n>/ ---------------------------------

    def _marker(self, sid):
        return self._root / (sid + ".disconnect")

    def _folder(self, key):
        return self._root / site_of(key) / f"toon-{slot_of(key) + 1}"

    def _adopt_single_profile(self, sid):
        """Before every toon had its own copy there was one profile per site,
        directly in web-panels/<site>/. It becomes toon 1's, sign-in and all."""
        old, first = self._root / sid, self._root / sid / "toon-1"
        try:
            parts = [old / name for name in ("storage", "cache") if (old / name).is_dir()]
            if parts and not first.exists():
                first.mkdir(mode=0o700, parents=True)
                for part in parts:
                    part.rename(first / part.name)
        except OSError as exc:
            print(f"[WebPanels] could not move the {sid} profile to toon 1: {exc}")

    def _erase(self, sid):
        path = self._root / sid
        if path.exists():
            shutil.rmtree(path)
        self._marker(sid).unlink(missing_ok=True)
        self._pending_clear.discard(sid)

    # -- one page per instance -------------------------------------------------

    def _tab(self, key):
        sid = site_of(key)
        if self._closed or not is_site(sid):
            return None
        if key in self._tabs:
            return self._tabs[key]
        if sid in self._pending_clear or self._marker(sid).exists():
            self._erase(sid)   # Never reopen a profile awaiting deletion.
        folder = self._folder(key)
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        profile = self._new_profile(key, folder)
        view = self._view_type()
        try:
            page = self._page_type(profile, view)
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
            page.newWindowRequested.connect(_new_window)
            page.loadingChanged.connect(partial(self._loading, key))
            page.renderProcessTerminated.connect(partial(self._crashed, key))
        except Exception:
            delete(view)
            delete(profile)
            raise
        tab = _Tab(profile, view, page)
        self._tabs[key] = tab
        return tab

    def _new_profile(self, key, folder):
        sid = site_of(key)
        name = f"{sid}-toon-{slot_of(key) + 1}"
        cls = self._core.QWebEngineProfile
        # Qt 6.8 configures a named profile before attaching its first page.
        # Newer Qt can apply the same settings before opening Chromium storage.
        builder_type = getattr(self._core, "QWebEngineProfileBuilder", None)
        config = builder_type() if builder_type else cls(name, self)
        config.setPersistentStoragePath(str(folder / "storage"))
        config.setCachePath(str(folder / "cache"))
        config.setPersistentCookiesPolicy(cls.PersistentCookiesPolicy.ForcePersistentCookies)
        config.setPersistentPermissionsPolicy(cls.PersistentPermissionsPolicy.AskEveryTime)
        profile = config.createProfile(name, self) if builder_type else config
        if profile is None:
            raise RuntimeError("profile storage is unavailable")
        profile.downloadRequested.connect(lambda download: download.cancel())
        # A site that reads the game from its own page (utils/webpanels/
        # local_access.py). The profile shows this one site and nothing else,
        # and its pages reach only the game of this instance's own toon.
        self.local_access[key] = local_access.install(profile, sid)
        self._bind(key, profile)
        return profile

    def _game_port(self, key):
        """(does the controller bind instances to games, this one's port)."""
        ask = getattr(self, "game_port", None)
        if not callable(ask):
            return False, None       # a controller that knows no ports: unbound
        try:
            port = ask(key)
        except Exception:  # noqa: BLE001
            port = None
        return True, (int(port) if port else None)

    def _bind(self, key, profile):
        binds, port = self._game_port(key)
        if binds and local_access.bind_game_port(profile, site_of(key), port):
            self._bound[key] = port

    def _game_port_changed(self, key):
        """The game on this instance's strip got, lost or changed its
        Companion port: later loads are bound to it, and a page that is
        already there is told and loaded again so it looks for the game."""
        tab = self._tabs.get(key)
        binds, port = self._game_port(key)
        if tab is None or not binds or self._bound.get(key, "unbound") == port:
            return
        if not local_access.bind_game_port(tab.profile, site_of(key), port):
            return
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
                and _tracker_origin(request.origin()) and _tracker_origin(page.url())):
            request.grant()
        else:
            request.deny()

    def page_url(self, key):
        tab = self._tabs.get(key)
        if tab and not tab.page.url().isEmpty():
            return tab.page.url().toString()
        sid = site_of(key)
        return site(sid).start_url if is_site(sid) else ""

    def _loading(self, key, info):
        if self._closed or key not in self._tabs:
            return
        status = info.status()
        values = self._core.QWebEngineLoadingInfo.LoadStatus
        if status == values.LoadStartedStatus:
            self._update(key, load=S.LOADING)
        elif status == values.LoadSucceededStatus:
            self._tabs[key].has_document = True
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
            tab.page.load(QUrl(site(sid).start_url))

    def _release(self, key):
        tab = self._tabs.pop(key, None)
        self._bound.pop(key, None)
        if tab:
            # The page is parented to the view. Flush and destroy both on
            # the GUI thread before freeing the profile or removing its files.
            if isValid(tab.view):
                delete(tab.view)
            delete(tab.profile)

    def _unload(self, key):
        """Free this instance's page, view and renderer. Its storage, and so
        its sign-in, stays on disk for the next time."""
        if not self._closed:
            self._release(key)

    def _clear_session(self, site_id):
        """Disconnect: every toon's copy of the site goes, storage included."""
        if not is_site(site_id) or self._closed:
            return
        self._pending_clear.add(site_id)
        for key in [k for k in self._tabs if site_of(k) == site_id]:
            self._release(key)
        try:
            self._root.mkdir(mode=0o700, parents=True, exist_ok=True)
            self._marker(site_id).touch()
            self._erase(site_id)
        except OSError as exc:
            print(f"[WebPanels] could not finish clearing {site_id}: {exc}")

    def shutdown(self):
        if self._closed:
            return
        super().shutdown()
        for key in list(self._tabs):
            self._release(key)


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

    TTMT_WEB_PANELS_GPU=1 asks for GPU drawing on Linux; a QT_QUICK_BACKEND
    already in the environment is left alone. Windows and macOS keep Qt's
    default."""
    environ = os.environ if environ is None else environ
    if not sys.platform.startswith("linux"):
        return "software" if environ.get("QT_QUICK_BACKEND") == "software" else "gpu"
    if environ.get(RENDER_ENV) == "1":
        return "software" if environ.get("QT_QUICK_BACKEND") == "software" else "gpu"
    environ.setdefault("QT_QUICK_BACKEND", "software")
    return "software" if environ["QT_QUICK_BACKEND"] == "software" else "gpu"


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
        def acceptNavigationRequest(self, url, navigation_type, is_main_frame):
            if is_main_frame and url.scheme() not in ("http", "https"):
                return False
            return super().acceptNavigationRequest(url, navigation_type, is_main_frame)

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
    panels.engine_stamp += f" render={render}"
    return panels
