"""Map hotkey action ids to app behavior. Pure wiring: every target is
injected, every handler no-ops cleanly when inapplicable (framed mode,
unassigned slot), and unknown ids simply aren't in the map - the caller
(main._on_hotkey_action) drops them with a trace."""
from __future__ import annotations

from utils.settings_keys import CLICK_SYNC_ENABLED, HOTKEY_LAUNCH_SLOTS


def build_dispatch(*, mode_controller, launch_tab, settings_manager,
                   load_profile, multitoon_tab=None, session=None):
    """Exactly one of ``multitoon_tab`` (the Multitoon tab) and ``session``
    (a ToonSession) supplies the service, keep-alive and refresh targets."""
    if (multitoon_tab is None) == (session is None):
        raise ValueError("pass exactly one of multitoon_tab and session")
    if session is not None:
        toggle_service = session.toggle_running
        toggle_keep_alive_all = session.toggle_keep_alive_all
        refresh = session.refresh
        line_owner = session
    else:
        toggle_service = multitoon_tab.toggle_service
        toggle_keep_alive_all = multitoon_tab.toggle_keep_alive_all
        refresh = multitoon_tab._on_refresh_requested
        line_owner = getattr(multitoon_tab, "input_service", None)

    def _toggle_chat_line():
        fn = getattr(line_owner, "toggle_chat_line", None)
        if callable(fn):
            fn()

    def _overlay(method, *args, **kwargs):
        if not getattr(mode_controller, "is_active", False):
            return
        fn = getattr(mode_controller, method, None)
        if fn is not None:
            fn(*args, **kwargs)

    def _launch_slot(slot: str):
        slots = settings_manager.get(HOTKEY_LAUNCH_SLOTS, {}) or {}
        if not isinstance(slots, dict):
            slots = {}
        account_id = slots.get(slot)
        if not account_id:
            return
        game = launch_tab.game_of_account(account_id)
        if game is None:
            return
        launch_tab.launch_account(game, account_id)

    def _flip_click_sync():
        current = bool(settings_manager.get(CLICK_SYNC_ENABLED, False))
        settings_manager.set(CLICK_SYNC_ENABLED, not current)

    def _dismiss_radial():
        if getattr(mode_controller, "is_radial_open", False):
            fn = getattr(mode_controller, "dismiss_radial_menu", None)
            if fn is not None:
                fn()

    def _toggle_cards():
        # Mirror the radial spoke (main._radial_toggle_cards): an open ring is
        # dismissed first so it never floats stale over the tucked cards.
        _dismiss_radial()
        _overlay("toggle_cards_hidden", animate=True)

    dispatch = {
        "overlay.toggle_cards": _toggle_cards,
        "overlay.scale_up": lambda: _overlay("set_scale_by_notches", 1),
        "overlay.scale_down": lambda: _overlay("set_scale_by_notches", -1),
        "service.toggle": toggle_service,
        "keepalive.toggle_all": toggle_keep_alive_all,
        "clicksync.toggle": _flip_click_sync,
        "chat.line_toggle": _toggle_chat_line,
        "app.refresh": refresh,
    }
    for n in (1, 2, 3, 4):
        dispatch[f"launch.slot_{n}"] = (
            lambda slot=str(n): _launch_slot(slot))
    for n in (1, 2, 3, 4, 5):
        dispatch[f"profile.load_{n}"] = (
            lambda idx=n - 1: load_profile(idx))
    return dispatch
