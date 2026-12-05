"""The web panels controller: the one object the strips and Settings talk to.

The strips ask it which emblems to draw and in what state, and hand it every
emblem click; Settings hands it Connect, Disconnect and the switches. It owns
each site's state (utils/webpanels/state.py) and saves the persisted part.

What actually shows a site is an engine, and none ships yet: WebPanels
itself is the no-engine controller. available() is False, so no strip draws
the group and Settings hides its card, and every action does nothing. An
engine subclasses it, reports available(), and implements the hooks marked
"engine" below (load a page, raise its window, begin a sign-in, clear a
session); the state rules around them (what a click does, one docked window
at a time, what is saved) stay here.

FakeWebPanels is an engine with no web view, for seeing and testing the
strips and Settings before a real one exists: TTMT_WEB_PANELS_FAKE=1. Its
pages "load" on a timer, and it can start each site in any button state:
TTMT_WEB_PANELS_FAKE=toonhq=needs_you,ttrtracker=popped_out.
"""
from __future__ import annotations

import os
from typing import Callable

from PySide6.QtCore import QObject, QTimer, Signal

from utils import settings_keys as sk
from utils.webpanels import state as S
from utils.webpanels.sites import SITES, SITE_IDS, TTRTRACKER, is_site, site

FAKE_ENV = "TTMT_WEB_PANELS_FAKE"


class WebPanels(QObject):
    """The controller, with no engine: nothing is available, nothing happens."""

    changed = Signal(str)          # site id: its state (and so its buttons) changed
    options_changed = Signal()     # preload or close-on-click-away was switched

    ENGINE = "none"
    # The fields this controller writes to settings.json.
    PERSIST = S.PERSISTED

    def __init__(self, settings=None, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._settings = settings
        self._states: dict[str, S.SiteState] = S.load_sites(settings)
        self._anchor_fn: Callable | None = None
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
        """The app is up (strips started). An engine may begin loading."""

    def shutdown(self) -> None:
        self._closed = True
        self._anchor_fn = None

    # -- state --------------------------------------------------------------

    def sites(self):
        return SITES

    def state(self, site_id: str) -> S.SiteState:
        return self._states[site_id]

    def button_state(self, site_id: str, strip) -> str:
        return S.button_state(self._states[site_id], str(strip))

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

    # -- Settings -----------------------------------------------------------

    def set_preload(self, on: bool) -> None:
        self._set_option(sk.WEB_PANELS_PRELOAD, bool(on))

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
        """Settings' Connect: the site in its own window, on its sign-in page
        (there may be no strip to dock under). Connected once signed in."""
        if not self.available() or not is_site(site_id):
            return
        self._update(site_id, presentation=S.WINDOW, strip=None, load=S.SIGNED_OUT)
        self._begin_sign_in(site_id)

    def disconnect_site(self, site_id: str) -> None:
        """Settings' Disconnect: sign out, clear the stored session, and the
        emblem is Not connected again. No confirmation."""
        if not self.available() or not is_site(site_id):
            return
        self._clear_session(site_id)
        self._update(site_id, connected=False, account=None, load=S.UNLOADED)

    # -- strips -------------------------------------------------------------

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
            self._raise(site_id)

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

    def set_anchor_provider(self, fn: Callable | None) -> None:
        """fn(site_id, strip) -> QRect | None: an emblem's global rectangle,
        for docking the window under it. Set by the strips controller."""
        self._anchor_fn = fn

    def release_anchor_provider(self, fn: Callable) -> None:
        """Drop `fn` if it is still the provider (a replaced strips
        controller must not clear its successor's)."""
        if self._anchor_fn == fn:
            self._anchor_fn = None

    def anchor_rect(self, site_id: str, strip):
        if self._anchor_fn is None:
            return None
        try:
            return self._anchor_fn(site_id, str(strip))
        except Exception:  # noqa: BLE001
            return None

    # -- the rules every engine shares ---------------------------------------

    def _dock(self, site_id: str, strip: str) -> None:
        """Dock under this strip's emblem. Only one web window is docked at
        a time: the other site's goes back to the background."""
        for other in SITE_IDS:
            if other != site_id and self._states[other].presentation == S.DOCKED:
                self._update(other, presentation=S.BACKGROUND, strip=None)
        self._update(site_id, presentation=S.DOCKED, strip=strip)
        st = self._states[site_id]
        if st.connected and st.load == S.UNLOADED:
            self._load(site_id)      # not loaded in the background: load now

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
        """Start loading the site's page in the background."""

    def _raise(self, site_id: str) -> None:
        """Raise and focus the popped-out window."""

    def _begin_sign_in(self, site_id: str) -> None:
        """Show the site's sign-in page in its popped-out window."""

    def _clear_session(self, site_id: str) -> None:
        """Sign out and forget the site's stored session."""


# -- the fake engine ---------------------------------------------------------

FAKE_LOAD_MS = 2500
FAKE_ACCOUNT = "Fake account"

# A button state each site can be started in: the state that gives it.
_PINS = {
    S.B_NOT_CONNECTED: dict(connected=False, account=None, load=S.UNLOADED),
    S.B_READY: dict(connected=True, account=FAKE_ACCOUNT, load=S.READY),
    S.B_LOADING: dict(connected=True, account=FAKE_ACCOUNT, load=S.LOADING),
    S.B_NEEDS_YOU: dict(connected=True, account=FAKE_ACCOUNT, load=S.SIGNED_OUT),
    S.B_POPPED_OUT: dict(connected=True, account=FAKE_ACCOUNT, load=S.READY,
                         presentation=S.WINDOW),
}


def parse_fake_env(value: str | None):
    """None when the fake is off; else {site id: button state} pins
    (empty for plain "1")."""
    value = (value or "").strip()
    if not value or value.lower() in ("0", "false", "no", "off"):
        return None
    pins = {}
    for part in value.split(","):
        sid, _, button = part.strip().partition("=")
        sid, button = sid.strip(), button.strip()
        if is_site(sid) and button in _PINS:
            pins[sid] = button
        elif part.strip() and part.strip().lower() not in ("1", "true", "yes", "on"):
            print(f"[WebPanels] fake: ignored {part.strip()!r}"
                  f" (site=state, states: {', '.join(_PINS)})")
    return pins


class FakeWebPanels(WebPanels):
    """An engine with no web view. Pages "load" in FAKE_LOAD_MS. ToonHQ
    starts connected; TTR Tracker starts not connected, and its first load
    ends waiting for the in-game Allow (Needs you) until it is opened once.
    The fake writes only the "show on strips" switches to settings.json: its
    connections are pretend and never saved."""

    ENGINE = "fake"
    PERSIST = ("show_on_strips",)

    def __init__(self, settings=None, pins: dict | None = None,
                 parent: QObject | None = None, load_ms: int = FAKE_LOAD_MS) -> None:
        super().__init__(settings, parent)
        self._load_ms = int(load_ms)
        self._timers: dict[str, QTimer] = {}
        self._pending: dict[str, Callable] = {}
        self._allowed: set[str] = set()
        self._pins = dict(pins or {})
        for sid in SITE_IDS:
            start = dict(_PINS[S.B_READY if sid != TTRTRACKER else S.B_NOT_CONNECTED])
            start["load"] = S.UNLOADED if start["connected"] else start["load"]
            if sid in self._pins:
                start = dict(_PINS[self._pins[sid]])
            self._states[sid] = self._states[sid].with_(
                **{"presentation": S.BACKGROUND, "strip": None, **start})

    def available(self) -> bool:
        return True

    def pins(self) -> dict:
        return dict(self._pins)

    def start(self) -> None:
        """Load when a game starts: every connected site that is not pinned."""
        if self._closed or not self.preload():
            return
        for sid in SITE_IDS:
            st = self._states[sid]
            if sid not in self._pins and st.connected and st.load == S.UNLOADED:
                self._load(sid)

    def shutdown(self) -> None:
        for timer in self._timers.values():
            timer.stop()
        self._pending.clear()
        super().shutdown()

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

    def _load(self, site_id: str) -> None:
        self._update(site_id, load=S.LOADING)
        self._after(site_id, lambda sid=site_id: self._loaded(sid))

    def _loaded(self, site_id: str) -> None:
        # TTR Tracker waits for the game's Allow prompt until it is opened.
        waits = site_id == TTRTRACKER and site_id not in self._allowed
        self._update(site_id, load=S.NEEDS_ALLOW if waits else S.READY)

    def _dock(self, site_id: str, strip: str) -> None:
        super()._dock(site_id, strip)
        anchor = self.anchor_rect(site_id, strip)
        where = (f" at {anchor.x()},{anchor.y()} {anchor.width()}x{anchor.height()}"
                 if anchor is not None else "")
        print(f"[WebPanels] fake: {site_id} docked under strip {strip}{where}")
        st = self._states[site_id]
        if st.connected and st.load in S.NEEDS_YOU_LOADS:
            # Opened on what is pending: it gets sorted out in the window.
            self._allowed.add(site_id)
            self._after(site_id, lambda sid=site_id: self._update(sid, load=S.READY))

    def _raise(self, site_id: str) -> None:
        # There is no window to raise: the fake closes it instead, so the
        # emblem comes back and the rest of the states stay reachable.
        print(f"[WebPanels] fake: raise {site_id}'s own window (none: closed instead)")
        self._update(site_id, presentation=S.BACKGROUND, strip=None)

    def _begin_sign_in(self, site_id: str) -> None:
        print(f"[WebPanels] fake: {site_id} sign-in page in its own window")

        def signed_in(sid=site_id):
            self._update(sid, connected=True, account=FAKE_ACCOUNT, load=S.UNLOADED)
            self._load(sid)

        self._after(site_id, signed_in)

    def _clear_session(self, site_id: str) -> None:
        self._pending.pop(site_id, None)
        self._allowed.discard(site_id)
        print(f"[WebPanels] fake: {site_id} signed out")


def create_web_panels(settings=None, parent: QObject | None = None,
                      environ=None) -> WebPanels:
    """The app's controller, and its startup stamp. Today there is no
    engine: the fake when TTMT_WEB_PANELS_FAKE is set, else none."""
    environ = os.environ if environ is None else environ
    pins = parse_fake_env(environ.get(FAKE_ENV))
    if pins is not None:
        panels: WebPanels = FakeWebPanels(settings, pins=pins, parent=parent)
        pinned = ",".join(f"{k}={v}" for k, v in pins.items())
        print(f"[WebPanels] engine={panels.engine}" + (f" pins={pinned}" if pinned else ""))
    else:
        panels = WebPanels(settings, parent=parent)
        print(f"[WebPanels] engine={panels.engine}")
    return panels
