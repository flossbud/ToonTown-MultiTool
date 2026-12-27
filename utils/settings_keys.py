"""Centralized settings key definitions for type-safe access."""
from __future__ import annotations

import math

THEME = "theme"
SHOW_DEBUG_TAB = "show_debug_tab"
KEEP_ALIVE_ACTION = "keep_alive_action"
KEEP_ALIVE_DELAY = "keep_alive_delay"
INPUT_BACKEND = "input_backend"
STRICT_TTR_SEPARATION = "strict_ttr_separation"
TTR_ENGINE_DIR = "ttr_engine_dir"
CC_ENGINE_DIR = "cc_engine_dir"
CC_ENGINE_INSTALL_SIGNATURE = "cc_engine_install_signature"
CC_ENGINE_INSTALL_SET_HASH = "cc_engine_install_set_hash"
CC_HIDE_LAUNCH_CONSOLE = "cc_hide_launch_console"
CC_EXTERNAL_LOG_DIR = "cc_external_log_dir"
LAUNCH_QUIT_CONFIRM_DISMISSED = "launch_quit_confirm_dismissed"
REDUCE_MOTION = "reduce_motion"
REDUCE_MOTION_SET_EXPLICITLY = "reduce_motion_set_explicitly"

# Update flow (added 2026-05-16)
CHECK_FOR_UPDATES_AT_STARTUP = "check_for_updates_at_startup"
UPDATE_SKIPPED_VERSION = "update_skipped_version"
UPDATE_LAST_CHECK_AT = "update_last_check_at"
UPDATE_LAST_CHECK_RESULT = "update_last_check_result"
# A downloaded installer waiting for "Next launch": JSON {tag, path, size}.
UPDATE_PENDING_INSTALL = "update_pending_install"
# The release tag whose offer sheet has already opened by itself once.
UPDATE_OFFER_SHOWN_VERSION = "update_offer_shown_version"
# The version whose What's new sheet has been shown (or skipped on a first run).
WHATS_NEW_SEEN_VERSION = "whats_new_seen_version"

# Launch tab section collapse (added 2026-05-23)
LAUNCH_SECTION_TTR_COLLAPSED = "launch_section_ttr_collapsed"
LAUNCH_SECTION_CC_COLLAPSED  = "launch_section_cc_collapsed"

# Settings tab navigation (added 2026-05-23)
SETTINGS_ACTIVE_CATEGORY = "settings_active_category"

# Chat handling mode (added 2026-05-26; extended 2026-06-09)
CHAT_HANDLING_MODE = "chat_handling_mode"

# Canonical mode values (2026-06-09: replaces the simple/advanced switch)
CHAT_HANDLING_FOCUSED_ONLY = "focused_only"
CHAT_HANDLING_ALL_TOONS = "all_toons"
CHAT_HANDLING_KEYSET_DYNAMIC = "keyset_dynamic"
CHAT_HANDLING_PER_TOON = "per_toon"

CHAT_HANDLING_MODE_VALUES = (
    CHAT_HANDLING_FOCUSED_ONLY,
    CHAT_HANDLING_ALL_TOONS,
    CHAT_HANDLING_KEYSET_DYNAMIC,
    CHAT_HANDLING_PER_TOON,
)

CHAT_HANDLING_MODE_DEFAULT = CHAT_HANDLING_FOCUSED_ONLY

# Legacy values from the original Simple/Advanced switch, mapped to canonical
# modes at read time. No write migration: the canonical value persists only
# when the user next touches the Chat Handling selector.
#
# Legacy "simple" is intentionally NOT mapped: it was the old implicit
# default, not an explicit mode selection, so it falls through
# to CHAT_HANDLING_MODE_DEFAULT below. Only "advanced" (an explicit opt-in
# to the per-card chat buttons) is preserved.
_LEGACY_CHAT_HANDLING = {
    "advanced": CHAT_HANDLING_PER_TOON,
}


def normalize_chat_handling_mode(raw) -> str:
    """Map any stored/legacy/None chat-handling value to a canonical mode.

    - the four canonical values pass through unchanged
    - legacy 'advanced' -> 'per_toon'
    - anything else (including legacy 'simple', None, unknown strings, or a
      non-string such as a corrupt list/dict from a malformed settings
      file) -> default
    """
    if isinstance(raw, str):
        if raw in CHAT_HANDLING_MODE_VALUES:
            return raw
        if raw in _LEGACY_CHAT_HANDLING:
            return _LEGACY_CHAT_HANDLING[raw]
    return CHAT_HANDLING_MODE_DEFAULT

# Windows UIPI elevation prompt (added 2026-06-05)
UIPI_ELEVATION_PROMPT_DISMISSED = "uipi_elevation_prompt_dismissed"

# Windows administrator notice banner (added 2026-06-05)
WINDOWS_ADMIN_NOTICE_DISMISSED = "windows_admin_notice_dismissed"

# Click sync (added 2026-06-10): mirror left-button gestures between
# same-aspect TTR windows. Default OFF (opt-in posture).
CLICK_SYNC_ENABLED = "click_sync_enabled"

# Ghost cursors (added 2026-06-11): per-toon glove overlays on windows
# receiving synthetic click-sync input. Pure display (no input fired),
# so default ON; no consent gate needed.
GHOST_CURSORS_ENABLED = "click_sync_ghost_cursors"

# Ghost cursors can press card controls (added 2026-06-20): in transparent
# overlay mode, a ghost cursor over a card control fires it like the real
# cursor. Driven by a live user click on the app's own UI, so default ON; gated
# at runtime on GHOST_CURSORS_ENABLED too.
GHOST_CURSORS_CONTROL_CARDS = "click_sync_ghost_control_cards"

# Start in Float UI mode (added 2026-06-24): open directly into the transparent
# overlay at launch instead of the windowed UI. Default OFF (explicit opt-in).
# Read at startup by main.py; written by the General -> Appearance toggle.
START_IN_FLOAT_UI_MODE = "start_in_float_ui_mode"

# Float UI startup crash-loop breaker (added 2026-06-24): set just before the
# startup auto-enter and cleared right after it returns. If a launch finds it
# already set, the previous auto-enter crashed/hung mid-enter, so Float UI is
# skipped that launch (fall back to the windowed UI + a one-time notice).
FLOAT_UI_STARTUP_PENDING = "float_ui_startup_pending"

# Global hotkeys (docs/superpowers/specs/2026-07-02-hotkey-support-design.md)
HOTKEY_BINDINGS = "hotkey_bindings"          # {action_id: chord-string | None}
HOTKEY_LAUNCH_SLOTS = "hotkey_launch_slots"  # {"1".."4": account_id | None}

# Grandstand launcher party (added 2026-08-14)
LAUNCHER_PARTY_TTR = "launcher_party_ttr"
LAUNCHER_PARTY_CC = "launcher_party_cc"
LAUNCHER_STAR_TTR = "launcher_star_ttr"
LAUNCHER_STAR_CC = "launcher_star_cc"
LAUNCHER_ACTIVE_GAME = "launcher_active_game"

# Keep-alive opt-in and its ToS consent (named 2026-11-16; the stored strings
# are unchanged from the original bare-string keys).
KEEP_ALIVE_ENABLED = "keep_alive_enabled"
KEEP_ALIVE_CONSENT_ACKNOWLEDGED = "keep_alive_consent_acknowledged"

# Next UI: float strips + launchpad window (added 2026-11-16). Defaults are
# registered in SettingsManager; the *_DEFAULT constants are for call sites
# that read through a fake or a missing manager.
FLOAT_STRIP_STYLE = "float_strip_style"
FLOAT_STRIP_STYLE_NEON = "neon"
FLOAT_STRIP_STYLE_FLAT = "flat"
FLOAT_STRIP_STYLE_VALUES = (FLOAT_STRIP_STYLE_NEON, FLOAT_STRIP_STYLE_FLAT)
FLOAT_STRIP_STYLE_DEFAULT = FLOAT_STRIP_STYLE_NEON

# How large the strips are drawn: a factor on top of their true size on the
# game window. Small is the size they were first built at.
FLOAT_STRIP_SIZE = "float_strip_size"
FLOAT_STRIP_SIZE_SMALL = "small"
FLOAT_STRIP_SIZE_MEDIUM = "medium"
FLOAT_STRIP_SIZE_LARGE = "large"
FLOAT_STRIP_SIZE_VALUES = (FLOAT_STRIP_SIZE_SMALL, FLOAT_STRIP_SIZE_MEDIUM,
                           FLOAT_STRIP_SIZE_LARGE)
FLOAT_STRIP_SIZE_DEFAULT = FLOAT_STRIP_SIZE_MEDIUM
FLOAT_STRIP_SIZE_FACTORS = {FLOAT_STRIP_SIZE_SMALL: 1.0,
                            FLOAT_STRIP_SIZE_MEDIUM: 1.25,
                            FLOAT_STRIP_SIZE_LARGE: 1.5}
# A size dragged on a strip (its corner handle): a factor like the presets'
# (Small is 1.0), 0.8 to 1.75. Unset (None): the preset above. Picking a
# preset clears it; float_strip_size keeps meaning the preset.
FLOAT_STRIP_SIZE_CUSTOM = "float_strip_size_custom"
FLOAT_STRIP_SIZE_CUSTOM_MIN = 0.8
FLOAT_STRIP_SIZE_CUSTOM_MAX = 1.75
# Whether the player chose a strip size: picked one in Settings > Float
# strips or dragged a strip's corner. Until then the size follows the screen
# (float_strip_size_in_use): float_strip_size was written as "medium" on any
# save, so the stored value alone cannot tell a choice from the default.
FLOAT_STRIP_SIZE_CHOSEN = "float_strip_size_chosen"
FLOAT_STRIP_SIZE_CHOSEN_DEFAULT = False
# A primary screen shorter than this, in the system's logical pixels, starts
# the strips at Small (a 13" MacBook's 956, 1366x768, 1080p at 125 %).
FLOAT_STRIP_SMALL_SCREEN_BELOW = 1000

# Where the player put each toon seat's strip, so it comes back there, in
# this run or the next: {"<seat>": {"fx": 0..1, "fy": 0..1}}, the place as
# fractions of the free travel on the game window (utils/strips/position.py),
# plus "o": "v" for a strip turned into a column (no "o": a row). Seats are
# 0..FLOAT_STRIP_SEATS-1, in launch order. A seat with no entry starts at
# top centre, as a row.
FLOAT_STRIP_PLACES = "float_strip_places"
FLOAT_STRIP_SEATS = 4

# What is drawn behind a strip's blocks (utils/strips/backdrop.py): nothing
# (as the strips always were), a soft shadow behind the whole row, or one
# solid bar that also takes the clicks on it. "blur" is kept for platforms
# that can draw one; where a platform cannot, it reads as "none".
FLOAT_STRIP_BACKDROP = "float_strip_backdrop"
FLOAT_STRIP_BACKDROP_NONE = "none"
FLOAT_STRIP_BACKDROP_SHADOW = "shadow"
FLOAT_STRIP_BACKDROP_SOLID = "solid"
FLOAT_STRIP_BACKDROP_BLUR = "blur"
FLOAT_STRIP_BACKDROP_VALUES = (FLOAT_STRIP_BACKDROP_NONE, FLOAT_STRIP_BACKDROP_SHADOW,
                               FLOAT_STRIP_BACKDROP_SOLID, FLOAT_STRIP_BACKDROP_BLUR)
FLOAT_STRIP_BACKDROP_DEFAULT = FLOAT_STRIP_BACKDROP_NONE
# How opaque the solid bar is, in percent.
FLOAT_STRIP_BACKDROP_OPACITY = "float_strip_backdrop_opacity"
FLOAT_STRIP_BACKDROP_OPACITY_MIN = 20
FLOAT_STRIP_BACKDROP_OPACITY_MAX = 100
FLOAT_STRIP_BACKDROP_OPACITY_DEFAULT = 70

# Hide the launchpad window once toons are up.
HIDE_WINDOW_WHEN_TOONS_UP = "hide_window_when_toons_up"
HIDE_WINDOW_WHEN_TOONS_UP_DEFAULT = True

TRAY_ICON = "tray_icon"
TRAY_ICON_DEFAULT = True

KEYSET_EDITOR_LAYOUT = "keyset_editor_layout"
KEYSET_EDITOR_LAYOUT_LIST = "list"
KEYSET_EDITOR_LAYOUT_KEYS = "keys"
KEYSET_EDITOR_LAYOUT_VALUES = (KEYSET_EDITOR_LAYOUT_LIST, KEYSET_EDITOR_LAYOUT_KEYS)
KEYSET_EDITOR_LAYOUT_DEFAULT = KEYSET_EDITOR_LAYOUT_LIST

# Web panels (ToonHQ, TTR Tracker, Big Brain Town on the strips). Per site, by id:
# {"show_on_strips", "connected", "account", "panel_size": [w, h] (the popped-out
#  window's first page size), "windows": {slot: [x, y, w, h]}};
#  see utils/webpanels/state.py.
WEB_PANELS_SITES = "web_panels_sites"
LEGACY_BROWSER_NOTICE_SHOWN = "legacy_browser_notice_shown"
# Load every connected site in the background once a game starts.
WEB_PANELS_PRELOAD = "web_panels_preload"
WEB_PANELS_PRELOAD_DEFAULT = True
# A click outside the docked window closes it.
WEB_PANELS_CLOSE_ON_CLICK_AWAY = "web_panels_close_on_click_away"
WEB_PANELS_CLOSE_ON_CLICK_AWAY_DEFAULT = True

# Arrange the game windows: one fills the main screen, two share it, and so
# on (utils/arrange/). The main screen is a screen name ("" = the primary).
ARRANGE_WINDOWS = "arrange_windows"
ARRANGE_WINDOWS_DEFAULT = True
ARRANGE_MAIN_SCREEN = "arrange_main_screen"
ARRANGE_MAIN_SCREEN_DEFAULT = ""

# Instant action as a whole: the bolt block on the strips and the taps it
# asks for. Each toon's own flag is kept underneath (ToonSession);
# with this off nothing taps and no strip shows the block.
INSTANT_ACTION_ENABLED = "instant_action_enabled"
INSTANT_ACTION_ENABLED_DEFAULT = True

# The first-launch extras chooser (utils/extras): the keys of the extras the
# player has been shown and answered with Continue. Absent before the first
# Continue; an extra whose key is missing is new to the player.
EXTRAS_PRESENTED = "extras_presented"


def normalize_float_strip_style(raw) -> str:
    """A stored strip style, or the default for anything unknown."""
    return raw if raw in FLOAT_STRIP_STYLE_VALUES else FLOAT_STRIP_STYLE_DEFAULT


def normalize_float_strip_size(raw) -> str:
    """A stored strip size, or the default for anything unknown."""
    return raw if raw in FLOAT_STRIP_SIZE_VALUES else FLOAT_STRIP_SIZE_DEFAULT


def float_strip_size_for_screen(screen_height) -> str:
    """The strip size a player who never chose one gets: Small on a primary
    screen under FLOAT_STRIP_SMALL_SCREEN_BELOW logical pixels high, Medium
    on a taller one or when the height is unknown."""
    height = _finite_number(screen_height)
    if height is None or height <= 0:
        return FLOAT_STRIP_SIZE_DEFAULT
    return FLOAT_STRIP_SIZE_SMALL if height < FLOAT_STRIP_SMALL_SCREEN_BELOW \
        else FLOAT_STRIP_SIZE_MEDIUM


def float_strip_size_is_chosen(stored, chosen, custom) -> bool:
    """Whether the player chose the strip size: picked one in Settings or
    dragged a strip's corner (`chosen`, float_strip_size_chosen), has a
    dragged size stored (`custom`), or has Small or Large stored (`stored`):
    the default was always Medium, so only a player put those there. A
    stored Medium alone says nothing: it may be the default written on a
    save."""
    return chosen is True or normalize_float_strip_size_custom(custom) is not None \
        or (stored in FLOAT_STRIP_SIZE_VALUES and stored != FLOAT_STRIP_SIZE_DEFAULT)


def float_strip_size_in_use(stored, chosen, custom, screen_height) -> str:
    """The strip size preset in use, from float_strip_size (`stored`),
    float_strip_size_chosen, float_strip_size_custom and the primary screen's
    logical height: the stored size once the player chose one, else the
    screen's default (float_strip_size_for_screen), whatever the file says.
    The one rule; the strips and the Settings row both read it."""
    if float_strip_size_is_chosen(stored, chosen, custom):
        return normalize_float_strip_size(stored)
    return float_strip_size_for_screen(screen_height)


def float_strip_size_factor(raw) -> float:
    """What a stored strip size multiplies the strip's scale by."""
    return FLOAT_STRIP_SIZE_FACTORS[normalize_float_strip_size(raw)]


def _finite_number(raw) -> float | None:
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return None
    value = float(raw)
    return value if math.isfinite(value) else None


def normalize_float_strip_size_custom(raw) -> float | None:
    """A stored dragged size kept in range (3 decimals), or None: unset, or
    anything that is not a number."""
    value = _finite_number(raw)
    if value is None:
        return None
    value = max(FLOAT_STRIP_SIZE_CUSTOM_MIN, min(FLOAT_STRIP_SIZE_CUSTOM_MAX, value))
    return round(value, 3)


def float_strip_factor(size, custom=None) -> float:
    """The factor strips are drawn at: a dragged size if one is set, else
    the preset's."""
    value = normalize_float_strip_size_custom(custom)
    return value if value is not None else float_strip_size_factor(size)


def normalize_float_strip_places(raw) -> dict:
    """{seat: {"fx": f, "fy": f}} from a stored value: seats in range,
    fractions finite and kept to 0..1; whatever else is dropped, and
    anything that is not a dict reads as nothing saved."""
    out = {}
    if not isinstance(raw, dict):
        return out
    for key, entry in raw.items():
        if isinstance(key, bool) or not isinstance(key, (str, int)):
            continue
        text = str(key).strip()
        if not text.isdigit():
            continue
        seat = int(text)
        if not 0 <= seat < FLOAT_STRIP_SEATS or not isinstance(entry, dict):
            continue
        fx, fy = _finite_number(entry.get("fx")), _finite_number(entry.get("fy"))
        if fx is None or fy is None:
            continue
        out[seat] = {"fx": max(0.0, min(1.0, fx)), "fy": max(0.0, min(1.0, fy))}
        if entry.get("o") == "v":
            out[seat]["o"] = "v"
    return out


def float_strip_places_for_storage(places: dict) -> dict:
    """The JSON form of places: string seats, fractions to 4 decimals."""
    clean = normalize_float_strip_places({str(s): e for s, e in places.items()})
    return {str(seat): {k: (v if k == "o" else round(float(v), 4)) for k, v in entry.items()}
            for seat, entry in sorted(clean.items())}


def normalize_float_strip_backdrop(raw, available=FLOAT_STRIP_BACKDROP_VALUES) -> str:
    """A stored strip background this platform can draw, else "none"."""
    return raw if raw in FLOAT_STRIP_BACKDROP_VALUES and raw in available \
        else FLOAT_STRIP_BACKDROP_DEFAULT


def normalize_float_strip_backdrop_opacity(raw) -> int:
    """A stored bar opacity in percent, kept in range; the default for
    anything that is not a number."""
    try:
        value = int(round(float(raw)))
    except (TypeError, ValueError, OverflowError):
        return FLOAT_STRIP_BACKDROP_OPACITY_DEFAULT
    return max(FLOAT_STRIP_BACKDROP_OPACITY_MIN, min(FLOAT_STRIP_BACKDROP_OPACITY_MAX, value))


def normalize_keyset_editor_layout(raw) -> str:
    """A stored keyset editor layout, or the default for anything unknown."""
    return raw if raw in KEYSET_EDITOR_LAYOUT_VALUES else KEYSET_EDITOR_LAYOUT_DEFAULT
