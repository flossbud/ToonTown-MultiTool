"""Each extra's real setting: which extras this build can offer, what each
is set to now, whether the player's settings file holds it, and writing it.

Keep-alive, Click sync, Instant action and Arrange are app-wide switches in
the settings file. A site's switch is its button on the strips (Settings >
Sites, the per-site switch); signing in to it is the setup step that
follows Continue, the same as Settings' Connect. A site with no sign-in is
always connected, so it has no step.
"""
from __future__ import annotations

from utils import settings_keys as sk
from utils.extras import catalogue as C
from utils.extras.catalogue import Extra

_KEYS = {
    C.KEEP_ALIVE: (sk.KEEP_ALIVE_ENABLED, False),
    C.CLICK_SYNC: (sk.CLICK_SYNC_ENABLED, False),
    C.INSTANT_ACTION: (sk.INSTANT_ACTION_ENABLED, sk.INSTANT_ACTION_ENABLED_DEFAULT),
    C.ARRANGE_WINDOWS: (sk.ARRANGE_WINDOWS, sk.ARRANGE_WINDOWS_DEFAULT),
}


def _sites_raw(settings) -> dict:
    raw = settings.get(sk.WEB_PANELS_SITES, None) if settings is not None else None
    return raw if isinstance(raw, dict) else {}


def offered(web_panels=None, arranger=None) -> tuple[Extra, ...]:
    """The extras this build can offer here, in display order. Arranging
    needs a window backend (X11 and Windows today); the sites need a web
    engine. One that cannot work here is not shown, and not marked as
    presented, so it is offered once it can be."""
    out = []
    for extra in C.EXTRAS:
        if extra.key == C.ARRANGE_WINDOWS and not _available(arranger):
            continue
        if extra.key in C.SITES and not _available(web_panels):
            continue
        out.append(extra)
    return tuple(out)


def _available(thing) -> bool:
    if thing is None:
        return False
    read = getattr(thing, "available", None)
    try:
        return bool(read()) if callable(read) else False
    except Exception:  # noqa: BLE001
        return False


def current(settings, web_panels=None) -> dict[str, bool]:
    """What the app uses now, for every extra."""
    out = {}
    for key, (setting, default) in _KEYS.items():
        out[key] = bool(settings.get(setting, default)) if settings is not None else default
    for sid in C.SITES:
        out[sid] = _site_shown(settings, web_panels, sid)
    return out


def _site_shown(settings, web_panels, sid: str) -> bool:
    if web_panels is not None and hasattr(web_panels, "site_state"):
        try:
            return bool(web_panels.site_state(sid).show_on_strips)
        except Exception:  # noqa: BLE001
            pass
    from utils.webpanels.state import from_saved
    return bool(from_saved(_sites_raw(settings).get(sid), sid).show_on_strips)


def connected(settings, web_panels, sid: str) -> bool:
    if web_panels is not None and hasattr(web_panels, "site_state"):
        try:
            return bool(web_panels.site_state(sid).connected)
        except Exception:  # noqa: BLE001
            pass
    from utils.webpanels.state import from_saved
    return bool(from_saved(_sites_raw(settings).get(sid), sid).connected)


def stored(settings) -> set[str]:
    """The extras whose setting the settings file held when the app started
    (SettingsManager.loaded_keys): a choice the player has, which the
    chooser never replaces with a suggestion."""
    loaded = set(getattr(settings, "loaded_keys", ()) or ())
    out = {key for key, (setting, _d) in _KEYS.items() if setting in loaded}
    if sk.WEB_PANELS_SITES in loaded:
        raw = _sites_raw(settings)
        out |= {sid for sid in C.SITES
                if isinstance(raw.get(sid), dict) and "show_on_strips" in raw[sid]}
    return out


def write(settings, web_panels, key: str, on: bool) -> None:
    on = bool(on)
    if key in _KEYS:
        settings.set(_KEYS[key][0], on)
    elif key in C.SITES and web_panels is not None:
        web_panels.set_show_on_strips(key, on)


def setting_name(key: str) -> str:
    """For the Continue line: the settings key each extra writes."""
    if key in _KEYS:
        return _KEYS[key][0]
    return f"{sk.WEB_PANELS_SITES}.{key}.show_on_strips"
