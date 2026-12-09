"""Settings > Sites: the web panel sites' words and the Connect key's
action, with no widgets in it (web panels handoff, section 6).

The toon Settings sheet (settings_toon.py) draws one row per site (emblem,
name, status line, Connect / Disconnect, the "show on strips" switch) and
the two app-wide switches. A site with no sign-in has no Connect key.
Every control calls the web panels controller (utils/webpanels/panels.py);
the sheet only shows its state.
"""
from __future__ import annotations

from utils.webpanels.sites import SITES  # noqa: F401  (SITES: the sheet's rows)

PRELOAD_TITLE = "Load when a game starts"
CLICK_AWAY_TITLE = "Close when I click away"
CLICK_AWAY_HELP = "Off keeps the window open until you press Esc or its close button."
TTR_ONLY = "Toontown Rewritten only"


def status_text(site, state) -> str:
    """A site's line under its name: 'Connected as name · host',
    'Connected · host' when the name could not be read, or
    'Not connected · host' (a Rewritten-only site adds that it is). A site
    with no sign-in says what it is instead: 'Gag calculator · host ·
    Toontown Rewritten only'."""
    if not site.sign_in:
        return " · ".join(p for p in (site.about, site.host,
                                      TTR_ONLY if site.ttr_only() else "") if p)
    if state.connected:
        if state.account:
            return f"Connected as {state.account} · {site.host}"
        return f"Connected · {site.host}"
    text = f"Not connected · {site.host}"
    if site.ttr_only():
        text += f" · {TTR_ONLY}"
    return text


def has_connect(site) -> bool:
    """The row carries Connect / Disconnect: only a site you sign in to."""
    return bool(site.sign_in)


def toggle_connection(panels, site_id: str) -> None:
    """The Connect / Disconnect key. Connect is the player's opt-in: the
    site is switched on and opens in its own window (there may be no strip
    to dock under), Loading, then the page. Disconnect: back to Not
    connected."""
    if panels.site_state(site_id).connected:
        panels.disconnect_site(site_id)
    else:
        panels.connect_site(site_id)
        # On for every toon; Toon 1's opens (slot 0 with no game open).
        panels.pop_out(panels.lead_instance(site_id))
