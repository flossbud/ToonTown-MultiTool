"""The web panels controller: the one object the strips, Settings and the
windows talk to.

The strips ask it which emblems to draw and in what state, and hand it every
emblem click; Settings hands it Connect, Disconnect and the switches; the
windows (utils/webpanels/presenter.py) show what it says and hand it their
buttons. It owns each site's state (utils/webpanels/state.py), saves the
persisted part, and decides when a site loads.

What actually shows a site is an engine. WebPanels itself is the no-engine
controller: available() is False, so no strip draws the group, Settings
hides its card, and every action does nothing. An engine subclasses it,
reports available(), and supplies exactly this:

  _load(site_id)            start loading; report through
                            _update(site_id, load=...)
  _clear_session(site_id)   sign out, drop the site's storage, unload it
  page_widget(site_id)      the page's widget, or None
  page_url(site_id)         the address the page is on

Everything else (what a click does, one docked window at a time, when a site
loads, what is saved) stays here, and no engine touches window code.

FakeWebPanels is an engine with no web view (a striped placeholder page),
for seeing and testing the strips, the windows and Settings without one:
TTMT_WEB_PANELS_FAKE=1. Its pages "load" on a timer, and it can start each
site in any state: TTMT_WEB_PANELS_FAKE=toonhq=error,ttrtracker=popped_out.
"""
from __future__ import annotations

import os
from typing import Callable

from PySide6.QtCore import QObject, QTimer, QUrl, Signal

from utils import settings_keys as sk
from utils.webpanels import state as S
from utils.webpanels.sites import SITES, SITE_IDS, TTRTRACKER, is_site, site

ENGINE_ENV = "TTMT_WEB_PANELS"          # 0: no web panels at all
FAKE_ENV = "TTMT_WEB_PANELS_FAKE"


class WebPanels(QObject):
    """The controller, with no engine: nothing is available, nothing happens."""

    changed = Signal(str)          # site id: its state (and so its buttons) changed
    options_changed = Signal()     # preload or close-on-click-away was switched
    raise_requested = Signal(str)  # site id: bring its popped-out window forward
    strips_updated = Signal()      # strips came or went (where Dock can go)

    ENGINE = "none"
    # The fields this controller writes to settings.json.
    PERSIST = S.PERSISTED

    def __init__(self, settings=None, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._settings = settings
        self._states: dict[str, S.SiteState] = S.load_sites(settings)
        self._host = None                  # the strips (set_strip_host)
        self._last_strip: dict[str, str] = {}
        self._started = False
        self._closed = False

    # -- what it is ---------------------------------------------------------

    @property
    def engine(self) -> str:
        return self.ENGINE

    def available(self) -> bool:
        """True when a site can be shown. False: no strip draws the group,
        Settings hides the Integrations card."""
        return False

    def start(self) -> None:
        """The app is up: "Load when a game starts" may begin."""
        self._started = True
        self._preload()

    def shutdown(self) -> None:
        self._closed = True
        self._host = None

    # -- state --------------------------------------------------------------

    def sites(self):
        return SITES

    def state(self, site_id: str) -> S.SiteState:
        return self._states[site_id]

    def button(self, site_id: str, strip) -> S.Button:
        return S.button(self._states[site_id], str(strip))

    def button_state(self, site_id: str, strip=None) -> str:
        return S.button_state(self._states[site_id])

    def page_view(self, site_id: str) -> str:
        return S.page_view(self._states[site_id])

    def strip_sites(self, game: str) -> tuple[str, ...]:
        """The sites a strip of `game` draws, in strip order: none without an
        engine, only the game's own sites, only those switched on."""
        if not self.available():
            return ()
        return tuple(s.id for s in SITES
                     if s.shows_for(game) and self._states[s.id].show_on_strips)

    def preload(self) -> bool:
        return S.preload(self._settings)

    def close_on_click_away(self) -> bool:
        return S.close_on_click_away(self._settings)

    # -- what an engine supplies (besides the hooks at the end) --------------

    def page_widget(self, site_id: str):
        """The page's widget, or None. The windows reparent it between the
        docked and the popped-out window (and a hidden holder in between);
        they never destroy it."""
        return None

    def page_url(self, site_id: str) -> str:
        """The address the page is on (the address line, Open in browser)."""
        return site(site_id).start_url if is_site(site_id) else ""

    # -- Settings -----------------------------------------------------------

    def set_preload(self, on: bool) -> None:
        self._set_option(sk.WEB_PANELS_PRELOAD, bool(on))
        self._preload()

    def set_close_on_click_away(self, on: bool) -> None:
        self._set_option(sk.WEB_PANELS_CLOSE_ON_CLICK_AWAY, bool(on))

    def _set_option(self, key: str, on: bool) -> None:
        if self._settings is not None:
            try:
                self._settings.set(key, on)
            except Exception as exc:  # noqa: BLE001
                print(f"[WebPanels] could not save {key}: {exc}")
        self.options_changed.emit()

    def set_show_on_strips(self, site_id: str, on: bool) -> None:
        """The row switch: that site's button on every strip, or on none."""
        if not is_site(site_id):
            return
        changes = {"show_on_strips": bool(on)}
        if not on and self._states[site_id].presentation == S.DOCKED:
            changes.update(presentation=S.BACKGROUND, strip=None)   # its button is gone
        self._update(site_id, **changes)

    def connect_site(self, site_id: str) -> None:
        """Switch the site on (the player's opt-in: the Connect card's
        button, or Settings' Connect pill, which then pops it out). No page
        of a site loads before this. It loads now if a window shows it or a
        game it serves is running; otherwise when one starts."""
        if not self.available() or not is_site(site_id):
            return
        self._update(site_id, connected=True)
        st = self._states[site_id]
        if st.presentation != S.BACKGROUND:
            self._load_if_needed(site_id)
        else:
            self._preload()

    def disconnect_site(self, site_id: str) -> None:
        """Settings' Disconnect: sign out, clear the stored session, and the
        emblem is Not connected again. A window that shows the site stays,
        on the Connect card. No confirmation."""
        if not self.available() or not is_site(site_id):
            return
        self._clear_session(site_id)
        self._update(site_id, connected=False, account=None, load=S.UNLOADED)

    # -- the windows --------------------------------------------------------

    def toggle(self, site_id: str, strip) -> None:
        """An emblem on strip `strip` (its game window id) was clicked."""
        if not self.available() or not is_site(site_id):
            return
        strip = str(strip)
        action = S.click_action(self._states[site_id], strip)
        if action == S.RAISE:
            self.raise_window(site_id)
        elif action == S.CLOSE:
            self._update(site_id, presentation=S.BACKGROUND, strip=None)
        else:
            self._dock(site_id, strip)

    def raise_window(self, site_id: str) -> None:
        """Raise and focus the site's popped-out window."""
        if (self.available() and is_site(site_id)
                and self._states[site_id].presentation == S.WINDOW):
            self.raise_requested.emit(site_id)

    def pop_out(self, site_id: str) -> None:
        """Into its own window (section 3). Already out: raised instead."""
        if not self.available() or not is_site(site_id):
            return
        st = self._states[site_id]
        if st.presentation == S.WINDOW:
            self.raise_window(site_id)
            return
        if st.presentation == S.DOCKED and st.strip is not None:
            self._last_strip[site_id] = st.strip
        self._update(site_id, presentation=S.WINDOW, strip=None)
        self._load_if_needed(site_id)

    def dock(self, site_id: str) -> bool:
        """The popped-out window's Dock: back under the strip it was last
        opened from if that strip still draws the site, else under the first
        toon's strip that does. False (nothing happens) with no such strip."""
        if not self.available() or not is_site(site_id):
            return False
        target = self._dock_target(site_id)
        if target is None:
            return False
        self._dock(site_id, target)
        return True

    def can_dock(self, site_id: str) -> bool:
        return self.available() and is_site(site_id) and self._dock_target(site_id) is not None

    def close_site(self, site_id: str) -> None:
        """Its window closes (docked or popped out); the site keeps running
        in the background."""
        if is_site(site_id) and self._states[site_id].presentation != S.BACKGROUND:
            self._update(site_id, presentation=S.BACKGROUND, strip=None)

    def close_docked(self, strip=None) -> None:
        """Close the docked window: whichever is docked, or only one docked
        under `strip`. A strip popover opening, or the strip going away."""
        for sid in SITE_IDS:
            st = self._states[sid]
            if st.presentation == S.DOCKED and (strip is None or st.strip == str(strip)):
                self._update(sid, presentation=S.BACKGROUND, strip=None)

    def strip_removed(self, strip) -> None:
        self.close_docked(strip)

    def docked(self) -> tuple[str, str] | None:
        """(site id, strip) of the docked window, if one is docked."""
        for sid in SITE_IDS:
            st = self._states[sid]
            if st.presentation == S.DOCKED and st.strip is not None:
                return sid, st.strip
        return None

    def retry(self, site_id: str) -> None:
        """Can't load's Try again."""
        if self.available() and is_site(site_id) and self._states[site_id].connected:
            self._load(site_id)

    def open_in_browser(self, site_id: str) -> bool:
        """The page's current address in the system's default browser. The
        window stays as it was."""
        if not is_site(site_id):
            return False
        url = self.page_url(site_id) or site(site_id).start_url
        try:
            from PySide6.QtGui import QDesktopServices
            return bool(QDesktopServices.openUrl(QUrl(url)))
        except Exception as exc:  # noqa: BLE001
            print(f"[WebPanels] could not open {url}: {exc}")
            return False

    def set_panel_size(self, site_id: str, size) -> None:
        """The docked window was resized: (width, page height), remembered
        per site and kept within the limits."""
        if is_site(site_id):
            self._update(site_id, panel_size=S.clamp_panel_size(*size))

    def set_window_geometry(self, site_id: str, geometry) -> None:
        """The popped-out window moved or was resized: (x, y, w, h)."""
        if not is_site(site_id):
            return
        try:
            x, y, w, h = (int(v) for v in geometry)
        except (TypeError, ValueError):
            return
        if w > 0 and h > 0:
            self._update(site_id, window_geometry=(x, y, w, h))

    # -- the strips -----------------------------------------------------------

    def set_strip_host(self, host) -> None:
        """Set by the strips controller: host.anchor_rect(site, strip) gives
        an emblem's global rectangle, host.order() the strips as (window id,
        game) in toon order, host.surface(strip) a strip's surface."""
        self._host = host

    def release_strip_host(self, host) -> None:
        """Drop `host` if it is still the one (a replaced strips controller
        must not clear its successor's)."""
        if self._host is host:
            self._host = None

    def strip_host(self):
        return self._host

    def anchor_rect(self, site_id: str, strip):
        if self._host is None:
            return None
        try:
            return self._host.anchor_rect(site_id, str(strip))
        except Exception:  # noqa: BLE001
            return None

    def strips(self) -> list[tuple[str, str]]:
        """(window id, game) of every strip, toon 1 first."""
        if self._host is None:
            return []
        try:
            return [(str(w), str(g)) for w, g in self._host.order()]
        except Exception:  # noqa: BLE001
            return []

    def strips_changed(self) -> None:
        """The strips controller added or removed strips: a docked window
        whose strip is gone closes, and a game that started may preload."""
        docked = self.docked()
        if docked is not None and docked[1] not in {w for w, _g in self.strips()}:
            self.close_docked(docked[1])
        self._preload()
        if not self._closed:
            self.strips_updated.emit()

    # -- the rules every engine shares ---------------------------------------

    def _dock(self, site_id: str, strip: str) -> None:
        """Dock under this strip's emblem. Only one web window is docked at
        a time: the other site's goes back to the background."""
        for other in SITE_IDS:
            if other != site_id and self._states[other].presentation == S.DOCKED:
                self._update(other, presentation=S.BACKGROUND, strip=None)
        self._last_strip[site_id] = strip
        self._update(site_id, presentation=S.DOCKED, strip=strip)
        self._load_if_needed(site_id)        # not loaded in the background: load now

    def _dock_target(self, site_id: str) -> str | None:
        if not self._states[site_id].show_on_strips:
            return None
        drawn = [w for w, g in self.strips() if site(site_id).shows_for(g)]
        last = self._last_strip.get(site_id)
        if last in drawn:
            return last
        return drawn[0] if drawn else None

    def _load_if_needed(self, site_id: str) -> None:
        st = self._states[site_id]
        if st.connected and st.load == S.UNLOADED and not self._closed:
            self._load(site_id)

    def _preload(self) -> None:
        """Section 4: with "Load when a game starts" on, every connected
        site loads once a game it serves is running (TTR Tracker only once a
        Toontown Rewritten window exists)."""
        if not (self._started and not self._closed and self.available()
                and self.preload()):
            return
        games = {g for _w, g in self.strips()}
        for s in SITES:
            if any(s.shows_for(g) for g in games):
                self._load_if_needed(s.id)

    def _update(self, site_id: str, **changes) -> None:
        old = self._states[site_id]
        new = old.with_(**changes)
        if new == old:
            return
        self._states[site_id] = new
        if any(getattr(old, f) != getattr(new, f) for f in self.PERSIST):
            S.save_site(self._settings, site_id, self._saved_view(site_id, new))
        if not self._closed:
            self.changed.emit(site_id)

    def _saved_view(self, site_id: str, new: S.SiteState) -> S.SiteState:
        """What is written for a site: only the PERSIST fields change from
        what settings.json already holds."""
        if set(self.PERSIST) == set(S.PERSISTED):
            return new
        saved = S.load_sites(self._settings)[site_id]
        return saved.with_(**{f: getattr(new, f) for f in self.PERSIST})

    # -- engine hooks: nothing without an engine ------------------------------

    def _load(self, site_id: str) -> None:
        """Start loading the site's page in the background (never taking
        focus). Report through _update(site_id, load=...)."""

    def _clear_session(self, site_id: str) -> None:
        """Sign out, forget the site's stored session, unload its page."""


# -- the fake engine ---------------------------------------------------------

FAKE_LOAD_MS = 2500

# A state each site can be started in, and what it is made of. A pin holds
# until the player acts on the site (Connect, Disconnect, Try again).
_PINS = {
    "not_connected": dict(connected=False, load=S.UNLOADED),
    "ready": dict(connected=True, load=S.READY),
    "loading": dict(connected=True, load=S.LOADING),
    "allow": dict(connected=True, load=S.NEEDS_ALLOW),
    "error": dict(connected=True, load=S.ERROR),
    "popped_out": dict(connected=True, load=S.READY, presentation=S.WINDOW),
}
_PIN_ALIASES = {"needs_you": "allow"}


def parse_fake_env(value: str | None):
    """None when the fake is off; else {site id: state} pins (empty for
    plain "1")."""
    value = (value or "").strip()
    if not value or value.lower() in ("0", "false", "no", "off"):
        return None
    pins = {}
    for part in value.split(","):
        sid, _, pin = part.strip().partition("=")
        sid, pin = sid.strip(), _PIN_ALIASES.get(pin.strip(), pin.strip())
        if is_site(sid) and pin in _PINS:
            pins[sid] = pin
        elif part.strip() and part.strip().lower() not in ("1", "true", "yes", "on"):
            print(f"[WebPanels] fake: ignored {part.strip()!r}"
                  f" (site=state, states: {', '.join(_PINS)})")
    return pins


class FakeWebPanels(WebPanels):
    """An engine with no web view: its page is a striped placeholder with a
    text field (to try keyboard focus) and two links (to move the address).
    Pages "load" in FAKE_LOAD_MS. ToonHQ starts connected, TTR Tracker not
    connected; TTR Tracker's first load ends on the Allow card, which the
    fake clears FAKE_LOAD_MS after a window shows it (as if the player had
    clicked Allow in game). Connections are pretend and never saved: the
    fake writes only the switches, the panel size and the window place."""

    ENGINE = "fake"
    PERSIST = ("show_on_strips", "panel_size", "window_geometry")

    def __init__(self, settings=None, pins: dict | None = None,
                 parent: QObject | None = None, load_ms: int = FAKE_LOAD_MS) -> None:
        super().__init__(settings, parent)
        self._load_ms = int(load_ms)
        self._timers: dict[str, QTimer] = {}
        self._pending: dict[str, Callable] = {}
        self._allowed: set[str] = set()
        self._pages: dict = {}
        self._pins = dict(pins or {})
        for sid in SITE_IDS:
            start = dict(connected=sid != TTRTRACKER, load=S.UNLOADED)
            if sid in self._pins:
                start = dict(_PINS[self._pins[sid]])
            self._states[sid] = self._states[sid].with_(
                **{"presentation": S.BACKGROUND, "strip": None, "account": None, **start})
        self.changed.connect(self._settle_allow)

    def available(self) -> bool:
        return True

    def pins(self) -> dict:
        return dict(self._pins)

    def shutdown(self) -> None:
        for timer in self._timers.values():
            timer.stop()
        self._pending.clear()
        for sid in list(self._pages):
            self._delete_page(sid)
        super().shutdown()

    # -- the page -------------------------------------------------------------
    # Its lifetime is the real engine's: there is a page from the site's
    # first load until Disconnect or shutdown, which delete it outright.

    def page_widget(self, site_id: str):
        if not is_site(site_id) or self._closed:
            return None
        page = self._pages.get(site_id)
        if page is None:
            st = self._states[site_id]
            if not st.connected or st.load == S.UNLOADED:
                return None
            from utils.webpanels.fake_page import FakePage
            page = FakePage(site(site_id))
            self._pages[site_id] = page
        return page

    def page_url(self, site_id: str) -> str:
        page = self._pages.get(site_id)
        if page is not None:
            return page.url().toString()
        return super().page_url(site_id)

    def _delete_page(self, site_id: str) -> None:
        page = self._pages.pop(site_id, None)
        if page is not None:
            import shiboken6
            if shiboken6.isValid(page):
                shiboken6.delete(page)

    # -- the player acting on a pinned site releases the pin -------------------

    def connect_site(self, site_id: str) -> None:
        self._pins.pop(site_id, None)
        super().connect_site(site_id)

    def disconnect_site(self, site_id: str) -> None:
        self._pins.pop(site_id, None)
        super().disconnect_site(site_id)

    def retry(self, site_id: str) -> None:
        self._pins.pop(site_id, None)
        super().retry(site_id)

    # -- timers -----------------------------------------------------------------

    def _after(self, site_id: str, fn) -> None:
        """Run `fn` in FAKE_LOAD_MS, replacing whatever was pending for the site."""
        timer = self._timers.get(site_id)
        if timer is None:
            timer = QTimer(self)
            timer.setSingleShot(True)
            timer.timeout.connect(lambda sid=site_id: self._fire(sid))
            self._timers[site_id] = timer
        self._pending[site_id] = fn
        timer.start(self._load_ms)

    def _fire(self, site_id: str) -> None:
        fn = self._pending.pop(site_id, None)
        if fn is not None and not self._closed:
            fn()

    # -- engine hooks -------------------------------------------------------------

    def _load(self, site_id: str) -> None:
        print(f"[WebPanels] fake: loading {site_id}")
        self._update(site_id, load=S.LOADING)
        self.page_widget(site_id)
        self._after(site_id, lambda sid=site_id: self._loaded(sid))

    def _loaded(self, site_id: str) -> None:
        waits = site_id == TTRTRACKER and site_id not in self._allowed
        self._update(site_id, load=S.NEEDS_ALLOW if waits else S.READY)

    def _settle_allow(self, site_id: str) -> None:
        """A window shows the Allow card: the pretend player allows."""
        st = self._states[site_id]
        if (st.load == S.NEEDS_ALLOW and st.presentation != S.BACKGROUND
                and site_id not in self._pins and site_id not in self._pending):
            def allowed(sid=site_id):
                self._allowed.add(sid)
                if self._states[sid].load == S.NEEDS_ALLOW:
                    self._update(sid, load=S.READY)
            self._after(site_id, allowed)

    def _clear_session(self, site_id: str) -> None:
        self._pending.pop(site_id, None)
        self._allowed.discard(site_id)
        self._delete_page(site_id)
        print(f"[WebPanels] fake: {site_id} signed out")


def create_web_panels(settings=None, parent: QObject | None = None,
                      environ=None) -> WebPanels:
    """The app's controller, and its startup stamp "[WebPanels] engine=...".

    TTMT_WEB_PANELS=0 switches the web panels off (no engine, "none"). Else
    TTMT_WEB_PANELS_FAKE gives the fake engine. Else the QtWebEngine engine
    (utils/webpanels/engine_qt.py, imported only here: nothing of
    QtWebEngine loads with this module), or no engine when its bindings are
    missing or it must not start in this process."""
    environ = os.environ if environ is None else environ
    if _switched_off(environ.get(ENGINE_ENV)):
        return _no_engine(settings, parent, "switched off")
    pins = parse_fake_env(environ.get(FAKE_ENV))
    if pins is not None:
        panels: WebPanels = FakeWebPanels(settings, pins=pins, parent=parent)
        pinned = ",".join(f"{k}={v}" for k, v in pins.items())
        print(f"[WebPanels] engine={panels.engine}" + (f" pins={pinned}" if pinned else ""))
        return panels
    try:
        from utils.webpanels.engine_qt import create_engine
        panels = create_engine(settings, parent=parent)
    except Exception as exc:  # noqa: BLE001 - never stop the app over this
        print(f"[WebPanels] engine failed to start: {exc!r}")
        panels = None
    if panels is None:
        return _no_engine(settings, parent)
    print(f"[WebPanels] engine={getattr(panels, 'engine_stamp', panels.engine)}")
    return panels


def _switched_off(value) -> bool:
    return (value or "").strip().lower() in ("0", "false", "no", "off")


def _no_engine(settings, parent, why: str = "") -> WebPanels:
    panels = WebPanels(settings, parent=parent)
    print(f"[WebPanels] engine={panels.engine}" + (f" ({why})" if why else ""))
    return panels
