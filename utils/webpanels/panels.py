"""The web panels controller: the one object the strips, Settings and the
windows talk to.

Each toon has its own instance of each site (utils/webpanels/sites.py): its
own page and window, keyed "toonhq@0" for Toon 1's ToonHQ. The instances of
a site are tabs of one browser: one sign-in serves them all. A
strip's emblem shows and opens its own toon's instance. At most one docked
window hangs under a strip (the other emblem on that strip swaps), any
number across strips, and any instance can be popped out on its own.

The strips ask it which emblems to draw and in what state, and hand it every
emblem click; Settings hands it Connect, Disconnect and the switches (per
site, for every toon); the windows (utils/webpanels/presenter.py) show what
it says and hand it their buttons. It owns the sites' settings and the
instances' state (utils/webpanels/state.py), saves the persisted part, and
decides when an instance loads and unloads: with "Load when a game starts"
on, when its strip appears, else on its first click; never for a slot with
no strip, except the window Settings' Connect opens; and when a strip's
game closes, its instances are unloaded (page and renderer freed, sign-in
kept) and their windows close.

What actually shows a page is an engine. WebPanels itself is the no-engine
controller: available() is False, so no strip draws the group, Settings
hides its card, and every action does nothing. An engine subclasses it,
reports available(), and supplies exactly this (key = an instance key):

  _load(key)               start loading; report through _update(key, load=...)
  _unload(key)             free the page, its view and renderer; keep the
                           stored sign-in. page_widget(key) is None afterwards
  _clear_session(site_id)  every instance of the site: unload, and delete
                           its stored session
  page_widget(key)         the page's widget, or None
  page_url(key)            the address the page is on
  _game_port_changed(key)  optional: game_port(key) has a new answer
  _history_can_go_back(key), _history_back(key), _load_start(key)
                           for Back (can_go_back / go_back): the page's own
                           history, and loading the site's start page in it;
                           an engine reports a move with _nav(key) and where
                           a load of the start page ended with
                           _landed_at_start(key, url)

and may ask game_port(key): the Companion App port of the game on that
instance's strip (None while unknown), so a page that reads the game sees
only its own toon's. Everything else stays here, and no engine touches
window code.

FakeWebPanels is an engine with no web view (a striped placeholder page),
for seeing and testing the strips, the windows and Settings without one:
TTMT_WEB_PANELS_FAKE=1. Its pages "load" on a timer, and it can start each
site in any state: TTMT_WEB_PANELS_FAKE=toonhq=error,ttrtracker=popped_out.
"""
from __future__ import annotations

import os
import sys
from typing import Callable, NamedTuple

from PySide6.QtCore import QObject, QTimer, QUrl, Signal

from utils import settings_keys as sk
from utils.webpanels import policy, state as S
from utils.webpanels.sites import (SITES, SITE_IDS, TTRTRACKER, instance_key,
                                   is_site, site, site_of, slot_of)
from utils.open_url import through_desktop_shell, web_link

ENGINE_ENV = "TTMT_WEB_PANELS"          # 0: no web panels at all
FAKE_ENV = "TTMT_WEB_PANELS_FAKE"
PORT_POLL_MS = 2000

# Where Back takes a page (WebPanels.can_go_back): one step back in its own
# history, or the site's start page when it has no history but is off it.
BACK_HISTORY = "history"
BACK_START = "start"


class Strip(NamedTuple):
    """A toon's strip as the web panels see it. `slot` is the strip's seat:
    whose copy of a site it opens (see WebPanels.strips). `toon` is its place
    in the session, which moves up when an earlier game closes."""
    window_id: str
    game: str
    slot: int
    name: str = ""
    toon: int = 0


# The extras chooser's setup step (utils/extras/flow.py) shows each site's
# page in the main window from an instance at this seat. No strip ever sits
# here (seats are 0 to MAX_TOONS - 1), and game_port() answers None for it
# whatever the strips do: a TTR Tracker page it loads is bound to no game, so
# it opens no socket to one, and Next can free it (close_window: no strip).
SETUP_SLOT = 99


def setup_key(site_id: str) -> str:
    """The setup step's instance of `site_id`."""
    return instance_key(site_id, SETUP_SLOT)


def key_of(key) -> str:
    """The instance key, normalised: a bare site id is its first instance
    ("toonhq" is "toonhq@0")."""
    return instance_key(site_of(key), slot_of(key))


def is_instance(key) -> bool:
    return isinstance(key, str) and is_site(site_of(key))


def same_page(a: str, b: str) -> bool:
    """Two addresses name the same page: the same host (any case) and path,
    whatever the query, the fragment or a trailing slash."""
    if not a or not b:
        return False
    ua, ub = QUrl(a), QUrl(b)
    return (ua.host().lower() == ub.host().lower()
            and ua.path().rstrip("/") == ub.path().rstrip("/"))


def _ttr_port_map() -> dict[str, int]:
    """Window id -> Companion App port, from utils/ttr_api.py's map. It is
    built from the system's listening sockets and the games' process ids,
    not from the games' answers, so it holds whether or not a game answers.

    Read the published snapshot without waiting for an OS scan. The worker
    replaces the whole dict, never changes one in place."""
    from utils import ttr_api
    current = ttr_api._port_to_wid
    return {str(wid): int(port) for port, wid in current.items()}


def _ttr_port_scan(window_ids) -> None:
    """Build that map for these windows (a process and socket scan: run off
    the GUI thread)."""
    from utils import ttr_api
    ttr_api._build_port_to_window_id(list(window_ids))


class WebPanels(QObject):
    """The controller, with no engine: nothing is available, nothing happens."""

    changed = Signal(str)          # instance key: its state (and so its button) changed
    site_changed = Signal(str)     # site id: its settings changed (Settings' row)
    options_changed = Signal()     # preload or close-on-click-away was switched
    raise_requested = Signal(str)  # instance key: bring its popped-out window forward
    strips_updated = Signal()      # strips came or went (where Dock can go, toon names)
    nav_changed = Signal(str)      # instance key: its page moved (address, can_go_back)

    ENGINE = "none"
    # The site fields this controller writes to settings.json, and whether it
    # writes the instances' window places.
    PERSIST = S.PERSISTED
    PERSIST_WINDOWS = True

    def __init__(self, settings=None, parent: QObject | None = None,
                 port_map: Callable | None = None, port_scan: Callable | None = None) -> None:
        super().__init__(parent)
        self._settings = settings
        self._sites: dict[str, S.SiteState] = S.load_sites(settings)
        self._windows = S.load_windows(settings)          # site -> {slot: place}
        self._instances: dict[str, S.Instance] = {}
        self._setup_pages: set[str] = set()  # shown in the extras step, without a strip
        self._host = None                  # the strips (set_strip_host)
        self._seats: dict[str, int] = {}         # strip -> its seat while it lives
        self._slot_strips: dict[int, str] = {}   # slot -> strip, as last seen
        self._names: dict[int, str] = {}         # slot -> toon name, as last seen
        # Game ports: the map (window id -> port), how to rebuild it, each
        # strip's port as last seen (kept while the strip lives), and each
        # instance's as last told to the engine.
        self._port_map = port_map or _ttr_port_map
        self._port_scan = port_scan if (port_scan or port_map) else _ttr_port_scan
        self._scanning = False
        self._strip_ports: dict[str, int] = {}
        self._ports: dict[str, int | None] = {}
        self._port_timer: QTimer | None = None
        self._started = False
        self._closed = False
        # Where each instance's last load of its site's start page ended (a
        # site may redirect it): that page counts as the start for Back.
        self._start_landing: dict[str, str] = {}

    # -- what it is ---------------------------------------------------------

    @property
    def engine(self) -> str:
        return self.ENGINE

    def available(self) -> bool:
        """True when a site can be shown. False: no strip draws the group,
        and Settings' Sites page says this build cannot show sites."""
        return False

    def start(self) -> None:
        """The app is up: "Load when a game starts" may begin, and the game
        ports are followed."""
        self._started = True
        if self.available() and self._port_timer is None:
            self._port_timer = QTimer(self)
            self._port_timer.setInterval(PORT_POLL_MS)
            self._port_timer.timeout.connect(self._refresh_ports)
            self._port_timer.start()
        self._preload()

    def shutdown(self) -> None:
        self._closed = True
        if self._port_timer is not None:
            self._port_timer.stop()
        self._host = None

    # -- state --------------------------------------------------------------

    def sites(self):
        return SITES

    def site_state(self, site_id: str) -> S.SiteState:
        """A site's settings (Settings' row)."""
        return self._sites[site_id]

    def state(self, key: str) -> S.SiteState:
        """An instance's state: its site's settings with its own load,
        presentation, strip and window place."""
        key = key_of(key)
        return S.merged(self._sites[site_of(key)], self._instance(key))

    def keys(self, site_id: str | None = None) -> list[str]:
        """The instances that have done anything (loaded, shown, placed), in
        site then slot order."""
        out = [k for k in self._instances if site_id is None or site_of(k) == site_id]
        return sorted(out, key=lambda k: (SITE_IDS.index(site_of(k)), slot_of(k)))

    def button(self, site_id: str, strip) -> S.Button:
        """The emblem of `site_id` on strip `strip`: its own toon's instance."""
        return S.button(self._strip_state(site_id, strip), str(strip))

    def button_state(self, site_id: str, strip=None) -> str:
        return S.button_state(self._strip_state(site_id, strip))

    def page_view(self, key: str) -> str:
        return S.page_view(self.state(key))

    def strip_sites(self, game: str) -> tuple[str, ...]:
        """The sites a strip of `game` draws, in strip order: none without an
        engine, only the game's own sites, only those switched on."""
        if not self.available():
            return ()
        return tuple(s.id for s in SITES
                     if s.shows_for(game) and self._sites[s.id].show_on_strips)

    def preload(self) -> bool:
        return S.preload(self._settings)

    def close_on_click_away(self) -> bool:
        return S.close_on_click_away(self._settings)

    def toon_label(self, key: str) -> str:
        """Which toon an instance is: the toon's name, else "Toon N"."""
        key = key_of(key)
        if slot_of(key) == SETUP_SLOT:
            return "Setup"
        strip = self._strip_of_slot(slot_of(key))
        if strip is not None:
            return strip.name or f"Toon {strip.toon + 1}"
        return f"Toon {slot_of(key) + 1}"

    def lead_instance(self, site_id: str) -> str:
        """Toon 1's instance: that of the first strip that draws the site,
        else the first seat (no game open)."""
        slots = [s.slot for s in self.strips() if site(site_id).shows_for(s.game)]
        return instance_key(site_id, slots[0] if slots else 0)

    # -- what an engine supplies (besides the hooks at the end) --------------

    def page_widget(self, key: str):
        """The page's widget, or None. The windows reparent it between the
        docked and the popped-out window (and a hidden holder in between);
        they never destroy it."""
        return None

    def page_notice(self, key: str) -> str:
        """A temporary navigation message in the address line."""
        return ""

    def page_url(self, key: str) -> str:
        """The address the page is on (the address line, Open in browser)."""
        sid = site_of(key)
        return site(sid).start_url if is_site(sid) else ""

    # -- Back ------------------------------------------------------------------

    def can_go_back(self, key: str) -> str:
        """Where the page's Back control takes it: BACK_HISTORY (one step
        back in the page's own history), BACK_START (no history to go back
        through, but the page is off the site's start page, so Back loads
        it: a sign-in page that replaced the history is never a dead end),
        or "" when neither applies (the control is disabled)."""
        if self._closed or not self.available() or not is_instance(key):
            return ""
        key = key_of(key)
        st = self.state(key)
        if not st.connected or st.load == S.UNLOADED:
            return ""
        try:
            if self._history_can_go_back(key):
                return BACK_HISTORY
            url = self.page_url(key)
        except Exception as exc:  # noqa: BLE001 - a page going away
            print(f"[WebPanels] back {key}: cannot read the page: {exc!r}")
            return ""
        return "" if self.at_start(key, url) else BACK_START

    def go_back(self, key: str) -> str:
        """Do what can_go_back says; returns what it did ("" for nothing)."""
        kind = self.can_go_back(key)
        if kind == BACK_HISTORY:
            self._history_back(key_of(key))
        elif kind == BACK_START:
            self._load_start(key_of(key))
        if kind:
            print(f"[WebPanels] back {key_of(key)}: {kind}", flush=True)
        return kind

    def at_start(self, key: str, url: str) -> bool:
        """`url` is the site's start page (or where its last load of the
        start page ended). An empty address is a page not loaded yet."""
        if not url:
            return True
        start = site(site_of(key)).start_url
        return same_page(url, start) or same_page(url, self._start_landing.get(key_of(key), ""))

    def _nav(self, key: str) -> None:
        """An engine's page moved (or finished loading)."""
        if not self._closed:
            self.nav_changed.emit(key_of(key))

    def _landed_at_start(self, key: str, url: str) -> None:
        if url:
            self._start_landing[key_of(key)] = url

    def _history_can_go_back(self, key: str) -> bool:
        return False

    def _history_back(self, key: str) -> None:
        pass

    def _load_start(self, key: str) -> None:
        pass

    # -- what the base tells an engine ---------------------------------------

    def game_port(self, key: str) -> int | None:
        """The Companion App port of the game on this instance's strip, or
        None while unknown (no strip, not mapped yet)."""
        return self._port_for(key, None)

    def _port_for(self, key: str, current: dict | None) -> int | None:
        """game_port(), with the map already read (None: read it now)."""
        if not is_instance(key) or slot_of(key) == SETUP_SLOT:
            return None                     # the setup step's: never a game's
        strip = self._strip_of_slot(slot_of(key))
        if strip is None:
            return None
        wid = strip.window_id
        if current is None:
            try:
                current = self._port_map()
            except Exception:  # noqa: BLE001
                current = {}
        port = current.get(wid)
        if port is not None:
            port = int(port)
            for other in [w for w, p in self._strip_ports.items() if p == port and w != wid]:
                del self._strip_ports[other]          # the port moved to this game
            self._strip_ports[wid] = port
            return port
        return self._strip_ports.get(wid)

    def _refresh_ports(self) -> None:
        """Tell the engine about every instance whose game port changed."""
        if self._closed or not self.available():
            return
        try:
            current = self._port_map()
        except Exception:  # noqa: BLE001
            current = {}
        for key in self.keys():
            port = self._port_for(key, current)
            if key not in self._ports or self._ports[key] != port:
                told = key in self._ports
                self._ports[key] = port
                if told or port is not None:
                    self._game_port_changed(key)

    def _scan_ports(self) -> None:
        """A strip's game has no port yet: rebuild the map off the GUI
        thread; the next _refresh_ports() announces what it found."""
        if self._port_scan is None or self._scanning or self._closed:
            return
        # Only Toontown Rewritten games have a Companion App port (and draw
        # TTR Tracker); Corporate Clash's never will.
        strips = [s for s in self.strips() if site(TTRTRACKER).shows_for(s.game)]
        if not strips or all(self.game_port(instance_key(TTRTRACKER, s.slot)) is not None
                             for s in strips):
            return
        wids = [s.window_id for s in strips]
        self._scanning = True

        def run(scan=self._port_scan):
            try:
                scan(wids)
            except Exception as exc:  # noqa: BLE001
                print(f"[WebPanels] port scan failed: {exc!r}")
            finally:
                self._scanning = False

        import threading
        threading.Thread(target=run, name="web-panels-ports", daemon=True).start()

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
        """A hidden sign-in site may have a page only while a window
        shows it. No toon may preload, keep or retry one in the background.
        Its profile and sign-in survive hiding the button."""
        if not is_site(site_id):
            return
        self._update_site(site_id, show_on_strips=bool(on))
        if on:
            self._preload()
            return
        if not site(site_id).sign_in:
            # With no sign-in the switch is the entire opt-in.
            self._close_and_clear(site_id)
            return
        for key in self.keys(site_id):  # includes instances without a strip
            if self._instance(key).presentation != S.WINDOW and key not in self._setup_pages:
                self._unload_instance(key)

    def connect_site(self, site_id: str) -> None:
        """Switch the site on for every toon (the player's opt-in: the
        Connect card's button, or Settings' Connect pill, which then pops
        out lead_instance()). No page of a site loads before this. An
        instance a window shows loads now; the others as their strips
        appear (or on their first click). A site with no sign-in is
        connected already."""
        if not self.available() or not is_site(site_id) or not self._can_open(site_id):
            return
        self._update_site(site_id, connected=True)
        for key in self.keys(site_id):
            if self._instance(key).presentation != S.BACKGROUND:
                self._load_if_needed(key)
        self._preload()

    def disconnect_site(self, site_id: str) -> None:
        """Settings' Disconnect: every instance of the site closes and is
        cleared (signed out, its stored session deleted), and the emblems
        are Not connected again. No confirmation. A site with no sign-in
        has nothing to disconnect."""
        if not self.available() or not is_site(site_id) or not site(site_id).sign_in:
            return
        self._close_and_clear(site_id)

    def _close_and_clear(self, site_id: str) -> None:
        for key in self.keys(site_id):
            self._setup_pages.discard(key)
            self._update(key, presentation=S.BACKGROUND, strip=None)
        self._clear_session(site_id)
        for key in self.keys(site_id):
            self._update(key, load=S.UNLOADED)
        self._update_site(site_id, connected=False, account=None)

    # -- the windows --------------------------------------------------------

    def toggle(self, site_id: str, strip) -> None:
        """An emblem on strip `strip` (its game window id) was clicked."""
        if not self.available() or not is_site(site_id):
            return
        if not self._sites[site_id].show_on_strips:
            return
        key = self.key_for(site_id, strip)
        if key is None:
            return
        strip = str(strip)
        action = S.click_action(self.state(key), strip)
        if action == S.RAISE:
            self.raise_window(key)
        elif action == S.CLOSE:
            self.close_window(key)
        else:
            self._dock(key, strip)

    def raise_window(self, key: str) -> None:
        """Raise and focus the instance's popped-out window."""
        key = key_of(key) if is_instance(key) else key
        if (self.available() and is_instance(key)
                and self._instance(key).presentation == S.WINDOW):
            self.raise_requested.emit(key)

    def pop_out(self, key: str) -> None:
        """Into its own window (section 3). Already out: raised instead."""
        key = key_of(key) if is_instance(key) else key
        if not self.available() or not is_instance(key):
            return
        if not self._can_open(site_of(key)):
            return
        if self._instance(key).presentation == S.WINDOW:
            self.raise_window(key)
            return
        self._update(key, presentation=S.WINDOW, strip=None)
        self._load_if_needed(key)

    def dock(self, key: str) -> bool:
        """The popped-out window's Dock: back under its own toon's strip.
        False (nothing happens) while that strip does not draw the site."""
        key = key_of(key) if is_instance(key) else key
        if not self.available() or not is_instance(key):
            return False
        target = self._dock_target(key)
        if target is None:
            return False
        self._dock(key, target)
        return True

    def can_dock(self, key: str) -> bool:
        key = key_of(key) if is_instance(key) else key
        return self.available() and is_instance(key) and self._dock_target(key) is not None

    def close_window(self, key: str) -> None:
        """Its window closes (docked or popped out). The instance keeps
        running only while its toon has a strip and its button is shown."""
        key = key_of(key) if is_instance(key) else key
        if not is_instance(key):
            return
        if self._instance(key).presentation != S.BACKGROUND:
            self._update(key, presentation=S.BACKGROUND, strip=None)
        self._setup_pages.discard(key)
        if not self._sites[site_of(key)].show_on_strips or self._strip_of_slot(slot_of(key)) is None:
            self._unload_instance(key)

    def close_docked(self, strip=None) -> None:
        """Close the docked windows: all, or only the one under `strip`. A
        strip popover opening, or the strip going away."""
        for key, on in self.docked_all():
            if strip is None or on == str(strip):
                self._update(key, presentation=S.BACKGROUND, strip=None)

    def strip_removed(self, strip) -> None:
        self.close_docked(strip)

    def docked_on(self, strip) -> str | None:
        """The instance docked under `strip`, if any."""
        for key, on in self.docked_all():
            if on == str(strip):
                return key
        return None

    def docked_all(self) -> list[tuple[str, str]]:
        """(key, strip) of every docked window."""
        return [(k, inst.strip) for k in self.keys()
                if (inst := self._instances[k]).presentation == S.DOCKED and inst.strip]

    def load(self, key: str) -> None:
        """Load the instance now, though no strip window shows it: the extras
        chooser's setup step lends the page of setup_key(site) to the main
        window. Nothing while the site is off (no page of a site loads
        before the player's opt-in) or once it is loading or loaded."""
        key = key_of(key) if is_instance(key) else key
        if (self.available() and is_instance(key) and self._can_open(site_of(key))
                and self._sites[site_of(key)].connected):
            if slot_of(key) == SETUP_SLOT:
                self._setup_pages.add(key)
            self._load_if_needed(key)

    def retry(self, key: str) -> None:
        """Can't load's Try again."""
        key = key_of(key) if is_instance(key) else key
        if (self.available() and is_instance(key)
                and self._sites[site_of(key)].connected):
            self._start_load(key)

    def open_in_browser(self, key: str) -> bool:
        """The page's current address in the system's default browser. The
        window stays as it was."""
        key = key_of(key) if is_instance(key) else key
        if not is_instance(key):
            return False
        url = self.page_url(key) or site(site_of(key)).start_url
        # The address line's form is decoded (%20 as a space); a link goes
        # out encoded, and only a web address goes out at all.
        url = QUrl(url).toString(QUrl.FullyEncoded)
        if not web_link(url) or not policy.external(QUrl(url)):
            print("[WebPanels] not opened in the browser: not a web address")
            return False
        handed = through_desktop_shell(url)
        if handed is not None:
            return handed
        try:
            from PySide6.QtGui import QDesktopServices
            return bool(QDesktopServices.openUrl(QUrl(url)))
        except Exception as exc:  # noqa: BLE001
            print(f"[WebPanels] could not open the page: {type(exc).__name__}")
            return False

    def set_window_geometry(self, key: str, geometry) -> None:
        """A popped-out window moved or was resized: (x, y, w, h)."""
        key = key_of(key) if is_instance(key) else key
        if not is_instance(key):
            return
        try:
            x, y, w, h = (int(v) for v in geometry)
        except (TypeError, ValueError):
            return
        if w > 0 and h > 0:
            self._update(key, window_geometry=(x, y, w, h))

    # -- the strips -----------------------------------------------------------

    def set_strip_host(self, host) -> None:
        """Set by the strips controller: host.anchor_rect(site, strip) gives
        an emblem's global rectangle, host.order() the strips as (window id,
        game, slot, toon name) in toon order, host.surface(strip) a strip's
        surface."""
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

    def strips(self) -> list[Strip]:
        """Every strip, toon 1 first, each with its seat.

        A strip takes a seat when it appears and keeps it while its game
        lives. Session slots do not do: they move up when an earlier game
        closes, and a toon's open windows would then close and its emblem
        open the page of the toon that left. A new strip sits at its session
        slot when that seat is free, else at the lowest free one, so games
        started in the usual order find their own window places again."""
        if self._host is None:
            return []
        try:
            rows = [tuple(row) for row in self._host.order()]
        except Exception:  # noqa: BLE001
            return []
        live = {str(row[0]) for row in rows}
        for wid in [w for w in self._seats if w not in live]:
            del self._seats[wid]
        taken = set(self._seats.values())
        out = []
        for i, row in enumerate(rows):
            wid = str(row[0])
            toon = int(row[2]) if len(row) > 2 else i
            name = str(row[3] or "") if len(row) > 3 else ""
            if wid not in self._seats:
                seat = toon
                if seat in taken:
                    seat = next(n for n in range(len(taken) + 1) if n not in taken)
                self._seats[wid] = seat
                taken.add(seat)
            out.append(Strip(wid, str(row[1]), self._seats[wid], name, toon))
        return out

    def key_for(self, site_id: str, strip) -> str | None:
        """The instance an emblem on `strip` opens: its toon's."""
        slot = self._slot_of_strip(strip)
        return instance_key(site_id, slot) if slot is not None and is_site(site_id) else None

    def strips_changed(self) -> None:
        """The strips controller added or removed strips. A docked window
        whose strip is gone closes; an instance whose toon's game closed is
        unloaded and its windows close; a game that started may preload."""
        before = dict(self._slot_strips)
        strips = self.strips()
        self._slot_strips = {s.slot: s.window_id for s in strips}
        self._names = {s.slot: s.name for s in strips}
        for key in self.keys():
            inst = self._instances[key]
            now = self._slot_strips.get(slot_of(key))
            if inst.presentation == S.DOCKED and inst.strip != now:
                self._update(key, presentation=S.BACKGROUND, strip=None)
            was = before.get(slot_of(key))
            if was is not None and was != now:
                self._unload_instance(key)            # its game closed
        live = set(self._slot_strips.values())
        for wid in [w for w in self._strip_ports if w not in live]:
            del self._strip_ports[wid]
        self._refresh_ports()            # before preloading: a tracker loads bound
        self._preload()
        self._scan_ports()
        if not self._closed:
            self.strips_updated.emit()

    def strips_renamed(self) -> None:
        """A toon changed (its name may have been read): the popped-out
        windows' titles follow."""
        names = {s.slot: s.name for s in self.strips()}
        if names != self._names:
            self._names = names
            if not self._closed:
                self.strips_updated.emit()

    # -- the rules every engine shares ---------------------------------------

    def _instance(self, key: str) -> S.Instance:
        key = key_of(key)
        inst = self._instances.get(key)
        if inst is None:
            inst = self._new_instance(key)
        return inst

    def _new_instance(self, key: str) -> S.Instance:
        """An instance that has not done anything yet: unloaded, in the
        background, at its saved window place."""
        place = self._windows.get(site_of(key), {}).get(slot_of(key))
        return S.Instance(window_geometry=place)

    def _strip_state(self, site_id: str, strip) -> S.SiteState:
        key = self.key_for(site_id, strip) if strip is not None else None
        if key is None:
            return self._sites[site_id]
        return self.state(key)

    def _strip_of_slot(self, slot: int) -> Strip | None:
        for s in self.strips():
            if s.slot == slot:
                return s
        return None

    def _slot_of_strip(self, strip) -> int | None:
        if strip is None:
            return None
        for s in self.strips():
            if s.window_id == str(strip):
                return s.slot
        for slot, wid in self._slot_strips.items():
            if wid == str(strip):
                return slot
        return None

    def _dock(self, key: str, strip: str) -> None:
        """Dock under this strip's emblem. One docked window per strip: the
        other site's instance on the same strip goes back to the background."""
        other = self.docked_on(strip)
        if other is not None and other != key:
            self._update(other, presentation=S.BACKGROUND, strip=None)
        self._update(key, presentation=S.DOCKED, strip=strip)
        self._load_if_needed(key)        # not loaded in the background: load now

    def _dock_target(self, key: str) -> str | None:
        sid = site_of(key)
        if not self._sites[sid].show_on_strips:
            return None
        strip = self._strip_of_slot(slot_of(key))
        if strip is None or not site(sid).shows_for(strip.game):
            return None
        return strip.window_id

    def _load_if_needed(self, key: str) -> None:
        if (self._sites[site_of(key)].connected and not self._closed
                and self._instance(key).load == S.UNLOADED):
            self._start_load(key)

    def _start_load(self, key: str) -> None:
        """Load it. The engine reads game_port(key) as it loads, so that
        answer counts as told (no _game_port_changed for it)."""
        # The same check covers a retry that arrives after the window closed.
        if (not self._sites[site_of(key)].show_on_strips
                and self._instance(key).presentation != S.WINDOW and key not in self._setup_pages):
            return
        self._ports[key] = self.game_port(key)
        self._load(key)

    def _unload_instance(self, key: str) -> None:
        """Its windows close and its page, view and renderer are freed; the
        stored sign-in stays."""
        self._setup_pages.discard(key)
        if self._instance(key).presentation != S.BACKGROUND:
            self._update(key, presentation=S.BACKGROUND, strip=None)
        if self._instance(key).load != S.UNLOADED:
            self._unload(key)
            self._update(key, load=S.UNLOADED)

    def _preload(self) -> None:
        """Section 4: with "Load when a game starts" on, each switched-on
        site's instance loads once its toon's strip is up, for the sites
        that toon's game draws (TTR Tracker only for Toontown Rewritten)."""
        if not (self._started and not self._closed and self.available()
                and self.preload()):
            return
        for strip in self.strips():
            for s in SITES:
                if s.shows_for(strip.game) and self._switched_on(s.id):
                    self._load_if_needed(instance_key(s.id, strip.slot))

    def _can_open(self, site_id: str) -> bool:
        """Only a sign-in site can be opened deliberately while hidden."""
        return site(site_id).sign_in or self._sites[site_id].show_on_strips

    def _switched_on(self, site_id: str) -> bool:
        """A background page needs both the connection and a visible button."""
        st = self._sites[site_id]
        return st.connected and st.show_on_strips

    def _update(self, key: str, **changes) -> None:
        """Change an instance (load, presentation, strip, window place). A
        site field among the changes (connected, account, show_on_strips,
        panel_size) changes the instance's site."""
        site_fields = {f: changes.pop(f) for f in list(changes) if f not in S.INSTANCE_FIELDS}
        if site_fields:
            self._update_site(site_of(key), **site_fields)
        if not changes:
            return
        key = key_of(key)
        old = self._instance(key)
        new = old.with_(**changes)
        if new == old and key in self._instances:
            return
        self._instances[key] = new
        if old.window_geometry != new.window_geometry and new.window_geometry is not None:
            self._windows.setdefault(site_of(key), {})[slot_of(key)] = new.window_geometry
            if self.PERSIST_WINDOWS:
                self._save_site(site_of(key))
        if not self._closed and new != old:
            self.changed.emit(key)

    def _update_site(self, site_id: str, **changes) -> None:
        """Change a site's settings; every instance of it changes with it.
        A site with no sign-in stays connected, whoever asks."""
        if not site(site_id).sign_in:
            changes.update(connected=True, account=None)
        old = self._sites[site_id]
        new = old.with_(**changes)
        if new == old:
            return
        self._sites[site_id] = new
        if any(getattr(old, f) != getattr(new, f) for f in self.PERSIST):
            self._save_site(site_id)
        if not self._closed:
            self.site_changed.emit(site_id)
            for key in self.keys(site_id):
                self.changed.emit(key)

    def _save_site(self, site_id: str) -> None:
        """What is written for a site: only the PERSIST fields (and, with
        PERSIST_WINDOWS, the window places) change from what is saved."""
        new = self._sites[site_id]
        saved = S.load_sites(self._settings)[site_id]
        state = saved.with_(**{f: getattr(new, f) for f in self.PERSIST})
        windows = self._windows.get(site_id, {}) if self.PERSIST_WINDOWS else None
        S.save_site(self._settings, site_id, state, windows)

    # -- engine hooks: nothing without an engine ------------------------------

    def close_profiles(self) -> None:
        """The app is quitting and every page is gone: save the sites'
        stored sessions."""

    def _load(self, key: str) -> None:
        """Start loading the instance's page in the background (never taking
        focus). Report through _update(key, load=...)."""

    def _unload(self, key: str) -> None:
        """Free the instance's page, view and renderer; the site's stored
        sign-in stays. page_widget(key) is None afterwards."""

    def _clear_session(self, site_id: str) -> None:
        """Every instance of the site: unload it and delete its stored
        session."""

    def _game_port_changed(self, key: str) -> None:
        """game_port(key) has a new answer."""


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
    """An engine with no web view: each instance's page is a striped
    placeholder with a text field (to try keyboard focus) and two links (to
    move the address). Pages "load" in FAKE_LOAD_MS. ToonHQ starts
    connected, TTR Tracker not connected, Big Brain Town (no sign-in) always
    connected; an instance of TTR Tracker's first load ends on the Allow
    card, which the fake clears FAKE_LOAD_MS after a window shows it (as if
    the player had clicked Allow in game).
    Connections are pretend and never saved: the fake writes only the
    switches, the panel size and the window places.

    A pin is for a site: every instance of it starts in that state, and
    popped_out pops out Toon 1's at start. It holds until the player acts on
    the site (Connect, Disconnect, Try again)."""

    ENGINE = "fake"
    PERSIST = ("show_on_strips", "panel_size")

    def __init__(self, settings=None, pins: dict | None = None,
                 parent: QObject | None = None, load_ms: int = FAKE_LOAD_MS,
                 port_map: Callable | None = None, port_scan: Callable | None = None) -> None:
        super().__init__(settings, parent, port_map=port_map, port_scan=port_scan)
        self._load_ms = int(load_ms)
        self._timers: dict[str, QTimer] = {}
        self._pending: dict[str, Callable] = {}
        self._allowed: set[str] = set()
        self._pages: dict = {}
        self.ports_told: list[tuple[str, int | None]] = []
        self._pins = dict(pins or {})
        for sid in SITE_IDS:
            connected = sid != TTRTRACKER
            if sid in self._pins:
                connected = _PINS[self._pins[sid]]["connected"]
            if not site(sid).sign_in:
                connected = True              # nothing to connect, pinned or not
            self._sites[sid] = self._sites[sid].with_(connected=connected, account=None)
            if self._pins.get(sid) == "popped_out":
                self._instances[instance_key(sid, 0)] = self._new_instance(instance_key(sid, 0))
        self.changed.connect(self._settle_allow)

    def available(self) -> bool:
        return True

    def pins(self) -> dict:
        return dict(self._pins)

    def _instance(self, key: str) -> S.Instance:
        """A pinned instance keeps its pinned start once anything has looked
        at it, even after the pin is released."""
        key = key_of(key)
        if key not in self._instances and site_of(key) in self._pins:
            self._instances[key] = self._new_instance(key)
        return super()._instance(key)

    def _new_instance(self, key: str) -> S.Instance:
        inst = super()._new_instance(key)
        pin = self._pins.get(site_of(key))
        if pin is None:
            return inst
        changes = {k: v for k, v in _PINS[pin].items() if k in S.INSTANCE_FIELDS}
        if changes.get("presentation") == S.WINDOW and slot_of(key) != 0:
            changes.pop("presentation")           # only Toon 1's pops out
        return inst.with_(**changes)

    def shutdown(self) -> None:
        for timer in self._timers.values():
            timer.stop()
        self._pending.clear()
        for key in list(self._pages):
            self._delete_page(key)
        super().shutdown()

    # -- the page -------------------------------------------------------------
    # Its lifetime is the real engine's: there is a page from the instance's
    # first load until it is unloaded, Disconnect or shutdown, which delete it.

    def page_widget(self, key: str):
        if not is_instance(key) or self._closed:
            return None
        key = key_of(key)
        page = self._pages.get(key)
        if page is None:
            st = self.state(key)
            if not st.connected or st.load == S.UNLOADED:
                return None
            from utils.webpanels.fake_page import FakePage
            page = FakePage(site(site_of(key)), instance=self.toon_label(key))
            page.urlChanged.connect(lambda _url, k=key: self._nav(k))
            self._pages[key] = page
        return page

    def page_url(self, key: str) -> str:
        page = self._pages.get(key_of(key)) if is_instance(key) else None
        if page is not None:
            return page.url().toString()
        return super().page_url(key)

    def _history_can_go_back(self, key: str) -> bool:
        page = self._pages.get(key_of(key))
        return bool(page is not None and page.can_go_back())

    def _history_back(self, key: str) -> None:
        page = self._pages.get(key_of(key))
        if page is not None:
            page.back()

    def _load_start(self, key: str) -> None:
        page = self._pages.get(key_of(key))
        if page is not None:
            page.load_start()
            self._landed_at_start(key, page.url().toString())

    def _delete_page(self, key: str) -> None:
        page = self._pages.pop(key, None)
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

    def retry(self, key: str) -> None:
        self._pins.pop(site_of(key), None)
        super().retry(key)

    # -- timers -----------------------------------------------------------------

    def _after(self, key: str, fn) -> None:
        """Run `fn` in FAKE_LOAD_MS, replacing whatever was pending for it."""
        timer = self._timers.get(key)
        if timer is None:
            timer = QTimer(self)
            timer.setSingleShot(True)
            timer.timeout.connect(lambda k=key: self._fire(k))
            self._timers[key] = timer
        self._pending[key] = fn
        timer.start(self._load_ms)

    def _fire(self, key: str) -> None:
        fn = self._pending.pop(key, None)
        if fn is not None and not self._closed:
            fn()

    # -- engine hooks -------------------------------------------------------------

    def _load(self, key: str) -> None:
        key = key_of(key)
        print(f"[WebPanels] fake: loading {key} (game port {self.game_port(key)})")
        self._update(key, load=S.LOADING)
        if self.state(key).load != S.LOADING:  # a change listener closed it
            return
        self.page_widget(key)
        self._after(key, lambda k=key: self._loaded(k))

    def _loaded(self, key: str) -> None:
        waits = site_of(key) == TTRTRACKER and key not in self._allowed
        self._update(key, load=S.NEEDS_ALLOW if waits else S.READY)

    def _settle_allow(self, key: str) -> None:
        """A window shows the Allow card: the pretend player allows."""
        st = self.state(key)
        if (st.load == S.NEEDS_ALLOW and st.presentation != S.BACKGROUND
                and site_of(key) not in self._pins and key not in self._pending):
            def allowed(k=key):
                self._allowed.add(k)
                if self.state(k).load == S.NEEDS_ALLOW:
                    self._update(k, load=S.READY)
            self._after(key, allowed)

    def _unload(self, key: str) -> None:
        key = key_of(key)
        if key in self._timers:
            self._timers[key].stop()
        self._pending.pop(key, None)
        self._delete_page(key)
        print(f"[WebPanels] fake: {key} unloaded")

    def _clear_session(self, site_id: str) -> None:
        for key in [k for k in set(self._pages) | set(self._pending) | set(self._allowed)
                    if site_of(k) == site_id]:
            self._allowed.discard(key)
            self._unload(key)
        print(f"[WebPanels] fake: {site_id} signed out")

    def _game_port_changed(self, key: str) -> None:
        self.ports_told.append((key, self.game_port(key)))


def _payload_stamp() -> str:
    """The browser parts for the start-up line. A line in the log never loads
    the browser (site pages may be off) and never stops the app (its files
    may be what failed). The packaged self-checks are the strict ones."""
    from utils import engine_payload
    if sys.platform == "win32" and "PySide6.QtWebEngineCore" not in sys.modules:
        return ""
    try:
        components = engine_payload.description()
    except Exception as exc:  # noqa: BLE001
        return f" payload=unknown ({type(exc).__name__})"
    return f" {components}" if components else ""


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
        print(f"[WebPanels] engine={panels.engine}" + (f" pins={pinned}" if pinned else "")
              + f"{_payload_stamp()} {sites_stamp()}")
        return panels
    try:
        from utils.webpanels.engine_qt import create_engine
        panels = create_engine(settings, parent=parent)
    except Exception as exc:  # noqa: BLE001 - never stop the app over this
        print(f"[WebPanels] engine failed to start: {exc!r}")
        panels = None
    if panels is None:
        return _no_engine(settings, parent)
    print(f"[WebPanels] engine={getattr(panels, 'engine_stamp', panels.engine)}"
          f"{_payload_stamp()} {sites_stamp()}")
    return panels


def sites_stamp() -> str:
    """"sites=toonhq,ttrtracker,bigbraintown", on the start-up line of an
    engine that can show them: which sites this build has."""
    return "sites=" + ",".join(SITE_IDS)


def _switched_off(value) -> bool:
    return (value or "").strip().lower() in ("0", "false", "no", "off")


def _no_engine(settings, parent, why: str = "") -> WebPanels:
    panels = WebPanels(settings, parent=parent)
    print(f"[WebPanels] engine={panels.engine}" + (f" ({why})" if why else "")
          + _payload_stamp())
    return panels
