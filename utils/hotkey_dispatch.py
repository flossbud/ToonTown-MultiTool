"""Map hotkey action ids to app behavior. Pure wiring: every target is
injected, every handler no-ops cleanly when inapplicable (framed mode,
unassigned slot), and unknown ids simply aren't in the map - the caller
(main._on_hotkey_action) drops them with a trace."""
from __future__ import annotations

from utils.hotkey_actions import KEYSET_NUMBERS
from utils.settings_keys import CLICK_SYNC_ENABLED, HOTKEY_LAUNCH_SLOTS


def build_dispatch(*, mode_controller, launch_tab, settings_manager,
                   multitoon_tab=None, session=None,
                   window_manager=None, keymap_manager=None):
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

    def _focused():
        # Resolve on every press. A missing focus must never select the first
        # toon, the last used toon, or a new occupant of a vacated slot.
        if window_manager is None:
            return None
        wid = window_manager.get_active_window()
        windows = window_manager.get_window_ids()
        if not wid or wid not in windows:
            return None
        slot = windows.index(wid)
        if session is not None:
            toon = session.toon(wid)
            if toon is None or toon.slot != slot:
                return None
            return toon
        if slot < len(multitoon_tab.set_selectors):
            return slot
        return None

    def _switch_keyset(number=None, step=0):
        target = _focused()
        if target is None or keymap_manager is None:
            return
        if session is not None:
            game = target.game
        else:
            selector = multitoon_tab.set_selectors[target]
            game = selector.toon_game
        sets = keymap_manager.get_sets(game)
        visible = [i for i, entry in enumerate(sets)
                   if entry.get("id") and entry.get("hidden") is not True]
        if not visible:
            return
        if step:
            if session is not None:
                current = next((i for i in visible
                                if sets[i]["id"] == target.keyset_id), None)
            else:
                current = selector.currentIndex()
            if current in visible:
                index = visible[(visible.index(current) + step) % len(visible)]
            else:
                index = visible[0 if step > 0 else -1]
        else:
            index = number - 1
            if index not in visible:
                return
        if session is not None:
            session.set_keyset(target.window_id, sets[index]["id"])
        else:
            selector.setCurrentIndex(index)

    def _toggle_focused(kind):
        target = _focused()
        if target is None:
            return
        if session is None:
            multitoon_tab.toggle_keep_alive(target)
            return
        wid = target.window_id
        if kind == "keepalive" and session.keep_alive_available():
            session.set_keep_alive(wid, not target.keep_alive)
        elif kind == "instant" and session.instant_action_available():
            session.set_instant_action(wid, not target.instant_action)
        elif kind == "passthru":
            session.set_passthru(wid, not target.passthru)
        elif kind == "chat" and session.chat_switch_shown():
            session.set_chat(wid, not target.chat)

    def _click_sync(all_toons=False):
        from services.click_sync_wiring import click_sync_slot_window
        if window_manager is None or not settings_manager.get(CLICK_SYNC_ENABLED, False):
            return
        if session is not None:
            if not session.click_sync_available():
                return
            eligible = [t for t in session.toons()
                        if click_sync_slot_window(window_manager, t.slot) == t.window_id]
            if not all_toons:
                focus = window_manager.get_active_window()
                eligible = [t for t in eligible if t.window_id == focus]
            # Like Keep-Alive, a mixed group switches off together.
            on = not any(t.click_sync for t in eligible)
            for toon in eligible:
                session.set_click_sync(toon.window_id, on)
        else:
            service = multitoon_tab.click_sync_service
            if service is None:
                return
            slots = range(len(multitoon_tab.click_sync_buttons)) if all_toons else [_focused()]
            eligible = [i for i in slots if i is not None
                        and click_sync_slot_window(window_manager, i)]
            members = service.members()
            active = [i for i in eligible if i in members]
            for i in active or eligible:
                multitoon_tab.toggle_click_sync(i)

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
        "clicksync.toggle": _click_sync,
        "clicksync.toggle_all": lambda: _click_sync(all_toons=True),
        "keepalive.toggle": lambda: _toggle_focused("keepalive"),
        "keyset.next": lambda: _switch_keyset(step=1),
        "keyset.previous": lambda: _switch_keyset(step=-1),
        "chat.line_toggle": _toggle_chat_line,
        "app.refresh": refresh,
    }
    if session is not None:
        for kind in ("instant", "passthru", "chat"):
            dispatch[f"{kind}.toggle"] = lambda k=kind: _toggle_focused(k)
    for n in KEYSET_NUMBERS:
        dispatch[f"keyset.select_{n}"] = lambda number=n: _switch_keyset(number)
    for n in (1, 2, 3, 4):
        dispatch[f"launch.slot_{n}"] = (
            lambda slot=str(n): _launch_slot(slot))
    return dispatch
