"""What MultiTool knows about each site and each toon's instance of it, and
the button it makes.

Web panels handoff, section 8. Pure: no Qt, no web engine.

Each toon has its own instance of each site (utils/webpanels/sites.py,
instance_key). What the player sets is per site: switched on (connected),
the button on strips, the popped-out window's first size, and the two app-wide
switches. What happens is per instance: its page loads, shows docked or
popped out, and its popped-out window has its own place. The state of an
instance is the two together (merged): a SiteState whose load,
presentation, strip and window_geometry are the instance's.

The persisted part goes through the SettingsManager (get / set), one dict
per site under WEB_PANELS_SITES, with each instance's window place under
"windows" by slot; the runtime part lives only in the controller.
"""
from __future__ import annotations

from dataclasses import dataclass, replace

from utils import settings_keys as sk
from utils.webpanels.sites import SITE_IDS, site

# load: where the site's page is.
UNLOADED = "unloaded"
LOADING = "loading"
READY = "ready"
SIGNED_OUT = "signed_out"
NEEDS_ALLOW = "needs_allow"        # TTR Tracker: the game's Allow prompt is pending
ERROR = "error"
LOADS = (UNLOADED, LOADING, READY, SIGNED_OUT, NEEDS_ALLOW, ERROR)
NEEDS_YOU_LOADS = (SIGNED_OUT, NEEDS_ALLOW, ERROR)

# presentation: where the page is shown.
BACKGROUND = "background"
DOCKED = "docked"                  # under one strip's emblem (see SiteState.strip)
WINDOW = "window"                  # popped out into its own window
PRESENTATIONS = (BACKGROUND, DOCKED, WINDOW)

# The emblem's look on one strip (section 1, "Button states"). The Open
# ring is not one of them: it is drawn on top of any of them while the docked
# window hangs under that emblem (Button.open).
B_READY = "ready"
B_NOT_CONNECTED = "not_connected"
B_NEEDS_YOU = "needs_you"
B_LOADING = "loading"
B_POPPED_OUT = "popped_out"
BUTTON_STATES = (B_READY, B_NOT_CONNECTED, B_NEEDS_YOU, B_LOADING, B_POPPED_OUT)

# What the window's page area shows (section 5, as decided 2026-12-06: no
# sign-in step and no per-toon Allow rows).
V_CONNECT = "connect"
V_LOADING = "loading"
V_LIVE = "live"
V_ALLOW = "allow"
V_ERROR = "error"
VIEWS = (V_CONNECT, V_LOADING, V_LIVE, V_ALLOW, V_ERROR)

# Page area of the popped-out window when it first opens, in logical px
# (section 2).
PANEL_SIZE_DEFAULT = (380, 500)
PANEL_SIZE_MIN = (320, 320)
PANEL_SIZE_MAX = (720, 900)

# The docked window's card (header and border in), as a share of its game
# window's client area: about half its width, a bit over half its height,
# the same for every site (the player's mockup, 2026-12-09: a 656 x 405 card
# on a 1280 x 694 game). Wider than 16:9 counts as 16:9 for the width, so an
# ultrawide game gets the card a 16:9 one of its height would.
DOCKED_SHARE = (0.53, 0.58)
DOCKED_WIDEST = 16 / 9
DOCKED_MIN = (320, 240)


@dataclass(frozen=True)
class SiteState:
    """A site's settings; merged with an instance (merged()), also that
    instance's state."""
    # The site's, persisted.
    show_on_strips: bool = True
    connected: bool = False
    account: str | None = None
    panel_size: tuple[int, int] = PANEL_SIZE_DEFAULT
    # The instance's (in a merged state).
    window_geometry: tuple[int, int, int, int] | None = None   # persisted, per slot
    load: str = UNLOADED
    presentation: str = BACKGROUND
    strip: str | None = None       # the window id it is docked under

    def with_(self, **changes) -> "SiteState":
        return replace(self, **changes)

    def docked_on(self, strip) -> bool:
        return self.presentation == DOCKED and self.strip == str(strip)


@dataclass(frozen=True)
class Instance:
    """One toon's instance of a site: what happens to it."""
    load: str = UNLOADED
    presentation: str = BACKGROUND
    strip: str | None = None       # the window id it is docked under
    window_geometry: tuple[int, int, int, int] | None = None

    def with_(self, **changes) -> "Instance":
        return replace(self, **changes)


INSTANCE_FIELDS = ("load", "presentation", "strip", "window_geometry")


def merged(site_state: SiteState, instance: Instance) -> SiteState:
    """An instance's state: its site's settings with its own load,
    presentation, strip and window place."""
    return site_state.with_(**{f: getattr(instance, f) for f in INSTANCE_FIELDS})


# The site fields written to settings.json (the window places are written
# per instance, under "windows").
PERSISTED = ("show_on_strips", "connected", "account", "panel_size")


@dataclass(frozen=True)
class Button:
    """One emblem on one strip."""
    state: str = B_READY      # its look, and the one badge it carries
    open: bool = False        # the docked window hangs under it: the ring
    grey: bool = False        # not connected: the emblem is greyed


def button_state(state: SiteState, strip=None) -> str:
    """Section 8's function, with the badge priority of section 1 (popped
    out > needs you > loading). Popped out wins even while not connected:
    Settings' Connect opens the site that way, and a click raises it."""
    if state.presentation == WINDOW:
        return B_POPPED_OUT
    if not state.connected:
        return B_NOT_CONNECTED
    if state.load in NEEDS_YOU_LOADS:
        return B_NEEDS_YOU
    if state.load == LOADING:
        return B_LOADING
    return B_READY


def button(state: SiteState, strip) -> Button:
    """The emblem on strip `strip`: its look, the ring whenever the docked
    window is under this very emblem (whatever else the site is doing), and
    grey whenever the site is not connected."""
    return Button(button_state(state), state.docked_on(strip), not state.connected)


def page_view(state: SiteState) -> str:
    """What the page area shows: the Connect card until the player switches
    the site on, Loading until the page is ready, Can't load on a failure,
    the reduced Allow card while the engine reports the game's prompt, and
    otherwise the page itself (a site's own sign-in page included)."""
    if not state.connected:
        return V_CONNECT
    if state.load == ERROR:
        return V_ERROR
    if state.load == NEEDS_ALLOW:
        return V_ALLOW
    if state.load in (UNLOADED, LOADING):
        return V_LOADING
    return V_LIVE


_TIP_SUFFIX = {
    B_NOT_CONNECTED: "not connected",
    B_NEEDS_YOU: "needs you",
    B_LOADING: "loading",
    B_POPPED_OUT: "in its own window",
}


def tooltip(site_id: str, look: str) -> str:
    """`ToonHQ`, or `ToonHQ · not connected` and the like."""
    name = site(site_id).name
    suffix = _TIP_SUFFIX.get(look)
    return f"{name} · {suffix}" if suffix else name


# What an emblem click does (section 2 "Behaviour", section 3).
RAISE = "raise"       # popped out: raise and focus that window
CLOSE = "close"       # docked under this very emblem: close it
DOCK = "dock"         # anything else: dock under this emblem (moving it here)


def click_action(state: SiteState, strip) -> str:
    if state.presentation == WINDOW:
        return RAISE
    if state.docked_on(strip):
        return CLOSE
    return DOCK


def docked_card_size(client_width, client_height, spans=(0, 0)) -> tuple[int, int]:
    """The docked window's card for a game window's client area, logical
    px: its share (DOCKED_SHARE), at least DOCKED_MIN and at least `spans`
    (its strip: a row's width, a column's height, so the card centred on it
    reaches every emblem with its caret), never more than the area itself."""
    cw, ch = max(1, int(client_width)), max(1, int(client_height))
    across = min(cw, ch * DOCKED_WIDEST)
    w = max(DOCKED_MIN[0], int(round(across * DOCKED_SHARE[0])), int(spans[0]))
    h = max(DOCKED_MIN[1], int(round(ch * DOCKED_SHARE[1])), int(spans[1]))
    return min(w, cw), min(h, ch)


def clamp_panel_size(width, height) -> tuple[int, int]:
    (lo_w, lo_h), (hi_w, hi_h) = PANEL_SIZE_MIN, PANEL_SIZE_MAX
    return (max(lo_w, min(hi_w, int(width))), max(lo_h, min(hi_h, int(height))))


# -- persistence ------------------------------------------------------------

def _ints(value, count: int):
    if not isinstance(value, (list, tuple)) or len(value) != count:
        return None
    try:
        return tuple(int(v) for v in value)
    except (TypeError, ValueError):
        return None


def _geometry(value):
    geometry = _ints(value, 4)
    return geometry if geometry and geometry[2] > 0 and geometry[3] > 0 else None


def default_panel_size(site_id: str | None = None) -> tuple[int, int]:
    """A site's page area until the player resizes it."""
    own = site(site_id).panel_size if site_id in SITE_IDS else None
    return clamp_panel_size(*own) if own else PANEL_SIZE_DEFAULT


def from_saved(raw, site_id: str | None = None) -> SiteState:
    """A site's settings from what settings.json holds for it. Anything
    missing or malformed falls back to its default (the site's own, given
    its id). A site with no sign-in is always connected, has no account, and
    starts off the strips: its button there is the player's whole opt-in (a
    site you sign in to shows its button greyed until you connect it)."""
    raw = raw if isinstance(raw, dict) else {}
    account = raw.get("account")
    account = account.strip() if isinstance(account, str) and account.strip() else None
    size = _ints(raw.get("panel_size"), 2)
    connected = raw.get("connected") is True
    shown = raw.get("show_on_strips", True) is not False
    if site_id in SITE_IDS and not site(site_id).sign_in:
        connected, account = True, None
        shown = raw.get("show_on_strips") is True
    return SiteState(
        show_on_strips=shown,
        connected=connected,
        account=account if connected else None,
        panel_size=clamp_panel_size(*size) if size else default_panel_size(site_id),
    )


def windows_from_saved(raw) -> dict[int, tuple[int, int, int, int]]:
    """Each instance's popped-out window place, by slot. A place saved
    before instances (one per site) becomes Toon 1's."""
    raw = raw if isinstance(raw, dict) else {}
    out: dict[int, tuple[int, int, int, int]] = {}
    windows = raw.get("windows")
    if isinstance(windows, dict):
        for slot, value in windows.items():
            geometry = _geometry(value)
            if str(slot).isdigit() and geometry is not None:
                out[int(slot)] = geometry
    elif _geometry(raw.get("window_geometry")) is not None:
        out[0] = _geometry(raw.get("window_geometry"))
    return out


def to_saved(state: SiteState, windows: dict | None = None) -> dict:
    return {
        "show_on_strips": bool(state.show_on_strips),
        "connected": bool(state.connected),
        "account": state.account if state.connected else None,
        "panel_size": list(state.panel_size),
        "windows": {str(slot): list(g) for slot, g in sorted((windows or {}).items())},
    }


def load_sites(settings) -> dict[str, SiteState]:
    raw = _get(settings, sk.WEB_PANELS_SITES, None)
    raw = raw if isinstance(raw, dict) else {}
    return {sid: from_saved(raw.get(sid), sid) for sid in SITE_IDS}


def load_windows(settings) -> dict[str, dict[int, tuple[int, int, int, int]]]:
    raw = _get(settings, sk.WEB_PANELS_SITES, None)
    raw = raw if isinstance(raw, dict) else {}
    return {sid: windows_from_saved(raw.get(sid)) for sid in SITE_IDS}


def save_site(settings, site_id: str, state: SiteState, windows: dict | None = None) -> None:
    """Write one site's persisted part and its instances' window places
    (as saved when `windows` is None), leaving the other sites' as saved."""
    if settings is None:
        return
    raw = _get(settings, sk.WEB_PANELS_SITES, None)
    out = {k: dict(v) for k, v in raw.items() if isinstance(v, dict)} if isinstance(raw, dict) else {}
    if windows is None:
        windows = windows_from_saved(out.get(site_id))
    saved = to_saved(state, windows)
    if out.get(site_id) == saved:
        return
    out[site_id] = saved
    try:
        settings.set(sk.WEB_PANELS_SITES, out)
    except Exception as exc:  # noqa: BLE001 (a settings write never breaks a click)
        print(f"[WebPanels] could not save {site_id}: {exc}")


def preload(settings) -> bool:
    return _get(settings, sk.WEB_PANELS_PRELOAD, sk.WEB_PANELS_PRELOAD_DEFAULT) is not False


def close_on_click_away(settings) -> bool:
    return _get(settings, sk.WEB_PANELS_CLOSE_ON_CLICK_AWAY,
                sk.WEB_PANELS_CLOSE_ON_CLICK_AWAY_DEFAULT) is not False


def _get(settings, key, default):
    if settings is None:
        return default
    try:
        return settings.get(key, default)
    except Exception:  # noqa: BLE001
        return default
