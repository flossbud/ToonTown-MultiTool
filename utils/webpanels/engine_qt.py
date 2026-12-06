"""Optional QtWebEngine host for the two web panels.

create_engine imports the bindings on demand. profile(site_id) returns the
site's dedicated QWebEngineProfile, creating its hidden view and page on first
use without navigating. page_widget(site_id) returns the existing view or
None. The presenter may reparent the view and must release it before teardown.
Disconnect invalidates all three objects for that site.
handle_permission(site_id, page, request) handles each native permission
request. A grant requires the tracker as both requesting and top-level origin.
Where Qt has no such permission to grant (every release up to 6.12), the
tracker's profile is prepared by utils/webpanels/local_access.py instead;
local_access[site_id] says which of the two applies.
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
from utils.webpanels.sites import SITE_IDS, TTRTRACKER, is_site, site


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


class QtWebPanels(WebPanels):
    ENGINE = "qtwebengine"

    def __init__(self, settings, parent, core, view_type, page_type):
        super().__init__(settings, parent)
        self.engine_stamp = f"{self.ENGINE} {qVersion()} chromium {core.qWebEngineChromiumVersion()}"
        self._core = core
        self._view_type = view_type
        self._page_type = page_type
        self._tabs = {}
        self._root = Path(config_dir()) / "web-panels"
        self._pending_clear = set()
        self.local_access = {}       # site id -> how its profile was prepared
        for sid in SITE_IDS:
            if self._marker(sid).exists():
                self._clear_session(sid)
                self._update(sid, connected=False, account=None, load=S.UNLOADED)

    def available(self):
        return not self._closed

    def _marker(self, sid):
        return self._root / (sid + ".disconnect")

    def _erase(self, sid):
        path = self._root / sid
        if path.exists():
            shutil.rmtree(path)
        self._marker(sid).unlink(missing_ok=True)
        self._pending_clear.discard(sid)

    def _tab(self, sid):
        if self._closed or not is_site(sid):
            return None
        if sid in self._tabs:
            return self._tabs[sid]
        if sid in self._pending_clear or self._marker(sid).exists():
            self._erase(sid)   # Never reopen a profile awaiting deletion.
        folder = self._root / sid
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        profile = self._new_profile(sid, folder)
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
            page.loadingChanged.connect(partial(self._loading, sid))
            page.renderProcessTerminated.connect(partial(self._crashed, sid))
        except Exception:
            delete(view)
            delete(profile)
            raise
        tab = _Tab(profile, view, page)
        self._tabs[sid] = tab
        return tab

    def _new_profile(self, sid, folder):
        cls = self._core.QWebEngineProfile
        # Qt 6.8 configures a named profile before attaching its first page.
        # Newer Qt can apply the same settings before opening Chromium storage.
        builder_type = getattr(self._core, "QWebEngineProfileBuilder", None)
        config = builder_type() if builder_type else cls(sid, self)
        config.setPersistentStoragePath(str(folder / "storage"))
        config.setCachePath(str(folder / "cache"))
        config.setPersistentCookiesPolicy(cls.PersistentCookiesPolicy.ForcePersistentCookies)
        config.setPersistentPermissionsPolicy(cls.PersistentPermissionsPolicy.AskEveryTime)
        profile = config.createProfile(sid, self) if builder_type else config
        if profile is None:
            raise RuntimeError("profile storage is unavailable")
        profile.downloadRequested.connect(lambda download: download.cancel())
        # A site that reads the game from its own page (utils/webpanels/
        # local_access.py). The profile shows this one site and nothing else.
        self.local_access[sid] = local_access.install(profile, sid)
        return profile

    def profile(self, site_id):
        tab = self._tab(site_id)
        return tab.profile if tab else None

    def page_widget(self, site_id):
        tab = self._tabs.get(site_id)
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

    def page_url(self, site_id):
        tab = self._tabs.get(site_id)
        if tab and not tab.page.url().isEmpty():
            return tab.page.url().toString()
        return site(site_id).start_url if is_site(site_id) else ""

    def _loading(self, sid, info):
        if self._closed or sid not in self._tabs:
            return
        status = info.status()
        values = self._core.QWebEngineLoadingInfo.LoadStatus
        if status == values.LoadStartedStatus:
            self._update(sid, load=S.LOADING)
        elif status == values.LoadSucceededStatus:
            self._tabs[sid].has_document = True
            self._update(sid, load=S.READY)
        elif status == values.LoadStoppedStatus:
            # For example a refused download leaves the previous page usable.
            self._update(sid, load=S.READY if self._tabs[sid].has_document else S.ERROR)
        elif status == values.LoadFailedStatus:
            self._tabs[sid].has_document = False
            self._update(sid, load=S.ERROR)

    def _crashed(self, sid, *_):
        if not self._closed and sid in self._tabs:
            self._tabs[sid].has_document = False
            self._update(sid, load=S.ERROR)

    def _load(self, site_id):
        if self._closed or not is_site(site_id):
            return
        try:
            tab = self._tab(site_id)
        except (OSError, RuntimeError) as exc:
            print(f"[WebPanels] cannot open {site_id} profile: {exc}")
            self._update(site_id, load=S.ERROR)
            return
        self._update(site_id, load=S.LOADING)
        if self._tabs.get(site_id) is tab:
            tab.page.load(QUrl(site(site_id).start_url))

    def _release(self, sid):
        tab = self._tabs.pop(sid, None)
        if tab:
            # The page is parented to the view. Flush and destroy both on
            # the GUI thread before freeing the profile or removing its files.
            if isValid(tab.view):
                delete(tab.view)
            delete(tab.profile)

    def _clear_session(self, site_id):
        if not is_site(site_id) or self._closed:
            return
        self._pending_clear.add(site_id)
        self._release(site_id)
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
        for sid in list(self._tabs):
            self._release(sid)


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
