"""One strip per toon, driven by a ToonSession.

The controller owns no toon state. It turns what the session and the keymap
manager say into a StripModel per window, keeps a strip surface on each
window through the follower, and turns clicks back into session calls.
"""
from __future__ import annotations

import weakref
from typing import Callable

from PySide6.QtCore import QObject, Signal

from utils import cartoonival, logical_actions, settings_keys, ui_scale
from utils.strips import layout as L
from utils.strips import backdrop, tokens
from utils.strips.follow import StripFollower
from utils.strips.model import StripModel, WebEmblem
from utils.strips.popovers import editor as editor_mod
from utils.strips.popovers.counters import CountersModel
from utils.strips.launcher_port import read_accounts
from utils.strips.popovers import home as home_mod
from utils.strips.popovers.editor import EditorModel, KeysetEditor
from utils.strips.popovers.home import HomePanel
from utils.strips.popovers.placement import LEFT
from utils.strips.popovers.manager import IDENTITY, StripPopovers
from utils.strips.popovers.menu import MenuItem
from utils.widgets.keysets import rules as keyset_rules

# Where the shell should take the user when a strip asks for the window.
WINDOW_MAIN = "main"
WINDOW_SETTINGS = "settings"
WINDOW_LAUNCHER = "launcher"

class KeysetView:
    """The keysets of a game as a strip needs them: every set has an id, a
    NUMBER (its position + 1, which is also its colour) and may be hidden.
    The one place that maps between the session's keyset ids and the numbers
    on the buttons."""

    def __init__(self, keymap_manager=None, fixed_ids: dict | None = None) -> None:
        """`fixed_ids` ({game: [id, ...]}, none hidden) stands in where there
        is no keymap manager: demos and tests on the fake session."""
        self._km = keymap_manager
        self._fixed = {g: [str(i) for i in ids]
                       for g, ids in (fixed_ids or {}).items()}

    def entries(self, game: str) -> list[tuple[str, int, bool]]:
        """(id, number, hidden) for every set of `game`, in order."""
        if self._km is None:
            return [(set_id, i + 1, False)
                    for i, set_id in enumerate(self._fixed.get(game, ()))]
        try:
            sets = self._km.get_sets(game) or []
        except Exception:
            sets = []
        return [(str(entry.get("id")), index + 1, entry.get("hidden") is True)
                for index, entry in enumerate(sets) if entry.get("id")]

    def visible_numbers(self, game: str) -> tuple[int, ...]:
        return tuple(n for _id, n, hidden in self.entries(game) if not hidden)

    def hidden_numbers(self, game: str) -> tuple[int, ...]:
        return tuple(n for _id, n, hidden in self.entries(game) if hidden)

    def number_for(self, game: str, keyset_id: str) -> int:
        """Number of the set with this id; 0 when the game has no such set."""
        for set_id, number, _hidden in self.entries(game):
            if set_id == keyset_id:
                return number
        return 0

    def id_for(self, game: str, number: int) -> str | None:
        for set_id, n, _hidden in self.entries(game):
            if n == number:
                return set_id
        return None

    def entry_for_number(self, game: str, number: int):
        for entry in self.entries(game):
            if entry[1] == number:
                return entry
        return None

    def can_add(self, game: str) -> bool:
        """True while the game has room for another set (and there is a
        keymap manager to add it to)."""
        return self._km is not None and len(self.entries(game)) < tokens.MAX_SETS


def _instant_action_available(session) -> bool:
    read = getattr(session, "instant_action_available", None)
    return bool(read()) if callable(read) else True


def _chat_switch_shown(session) -> bool:
    read = getattr(session, "chat_switch_shown", None)
    return bool(read()) if callable(read) else False


def _chat_line_open(session, window_id) -> bool:
    read = getattr(session, "chat_line_open", None)
    return bool(read(window_id)) if callable(read) else False


def _chat_line_available(session) -> bool:
    read = getattr(session, "chat_line_available", None)
    return bool(read()) if callable(read) else False


def build_model(toon, *, home: bool, running: bool,
                keep_alive_available: bool, click_sync_available: bool,
                keysets: KeysetView, portrait=None,
                home_open: bool = False, click_sync_state: str = "",
                click_sync_error: str = "",
                portrait_frame: tuple = (1.0, 0.0, 0.0, 0.0),
                web: tuple = (),
                instant_action_available: bool = True,
                chat_switch: bool = False,
                chat_line: bool = False) -> StripModel:
    """What one toon's strip shows. Pure: same inputs, same model. `web` is
    the web panel emblems, (site id, Button) pairs in strip order (see
    utils/webpanels/state.py)."""
    hidden = keysets.hidden_numbers(toon.game)
    return StripModel(
        name=toon.name or f"Toon {toon.slot + 1}",
        accent=toon.accent,
        game=toon.game,
        species=toon.species,
        portrait=portrait,
        portrait_frame=tuple(portrait_frame),
        running=bool(running),
        # A feature that is off app-wide has no block at all. The toon keeps
        # its own flag underneath for when the feature comes back.
        keep_alive=bool(toon.keep_alive) if keep_alive_available else None,
        click_sync=(bool(toon.click_sync)
                    if click_sync_available and toon.click_sync_supported
                    else None),
        click_sync_state=click_sync_state,
        click_sync_error=click_sync_error if click_sync_state == "error" else "",
        # Instant action is TTR's: a Corporate Clash strip has no block, and
        # nor does any strip while it is off app-wide.
        instant_action=(bool(getattr(toon, "instant_action", False))
                        if toon.game == "ttr" and instant_action_available else None),
        instant_action_note=(getattr(toon, "instant_action_note", "") or ""
                             if toon.game == "ttr" and instant_action_available else ""),
        # Per-toon chat has a block in the Per-toon chat mode only, where the
        # toon's own flag decides; the toon keeps it underneath otherwise.
        chat=bool(getattr(toon, "chat", True)) if chat_switch else None,
        chat_line=bool(chat_line),
        keysets=keysets.visible_numbers(toon.game),
        active=keysets.number_for(toon.game, toon.keyset_id),
        passthru=bool(getattr(toon, "passthru", False)),
        show_add=keysets.can_add(toon.game) or bool(hidden),
        hidden_sets=bool(hidden),
        home=home,
        home_open=home and home_open,
        web=tuple(WebEmblem(site_id, b.state, b.open, b.grey) for site_id, b in web),
    )


def build_counters(toon, *, collapsed: bool, today=None) -> CountersModel:
    """The counters under one toon's name. The token cell exists only for a
    TTR toon during Cartoonival when the game reported a value."""
    show = cartoonival.show_tokens(toon.game, today, toon.tokens)
    return CountersModel(
        beans=toon.beans, bank=toon.bank,
        tokens=toon.tokens if show else None,
        locked=bool(toon.counters_locked),
        accent=toon.accent,
        # With the name plate collapsed, the name leads the counters.
        name=(toon.name or f"Toon {toon.slot + 1}") if collapsed else "",
    )


def build_editor_model(keymap_manager, game: str, number: int, *,
                       settings_manager=None) -> EditorModel | None:
    """What the editor shows for keyset `number` of `game`: its actions in
    the game's own order, their keys, and any key shared by two actions."""
    try:
        sets = keymap_manager.get_sets(game) or []
    except Exception:
        return None
    index = number - 1
    if not 0 <= index < len(sets):
        return None
    entry = sets[index]
    actions = logical_actions.actions_for(game)
    labels = logical_actions.ACTION_LABELS
    binds = tuple((a, entry.get(a) or "") for a in actions)
    by_key: dict[str, list[str]] = {}
    for action, key in binds:
        if key:
            by_key.setdefault(key, []).append(action)
    clashing = [(key, acts) for key, acts in by_key.items() if len(acts) > 1]
    note = ""

    def short(action):
        return editor_mod.action_label(action, labels.get(action, action))

    if clashing:
        key, acts = clashing[0]
        note = (f"{editor_mod.key_name(key)} is used by "
                + " and ".join(short(a) for a in acts[:2]))
    else:
        # The same key meaning different things in two sets is usually an
        # accident too; say so, without marking anything red.
        try:
            cross = keymap_manager.cross_set_conflicts(game)
        except Exception:
            cross = []
        for set_a, act_a, set_b, act_b, key in cross:
            if index in (set_a, set_b):
                other_set, other_act = ((set_b, act_b) if set_a == index
                                        else (set_a, act_a))
                note = (f"{editor_mod.key_name(key)} is {short(other_act)} "
                        f"in keyset {other_set + 1}")
                break
    if not note and any(key == "Escape" for _action, key in binds):
        # Escape cancels a capture here, so this card can move an action
        # off Esc but never onto it.
        note = "Esc can only be assigned in the Keysets sheet"
    return EditorModel(
        number=number,
        actions=tuple((a, short(a)) for a in actions),
        binds=binds,
        conflicts=frozenset(a for _key, acts in clashing for a in acts),
        note=note,
        read_only=index == 0 and keyset_rules.default_set_locked(game, settings_manager),
    )


# The size line is printed once per process, like the strips' own.
_size_stamped = False


class StripController(QObject):
    # What a strip cannot do alone: the shell connects these.
    open_window_requested = Signal(str)         # WINDOW_MAIN | _SETTINGS | _LAUNCHER
    quit_requested = Signal()                   # the home menu's Quit MultiTool
    user_hidden_changed = Signal(bool)
    _keymaps_changed = Signal()
    _style_changed = Signal(str)
    _size_changed = Signal(str, object)      # preset, dragged size or None
    _backdrop_changed = Signal(str, int)
    _places_changed = Signal()

    def __init__(self, session, follower: StripFollower | None = None,
                 keymap_manager=None, settings_manager=None,
                 style: str | None = None, size: str | None = None,
                 keyset_ids: dict | None = None,
                 portrait_fn: Callable | None = None,
                 popovers: StripPopovers | None = None,
                 today_fn: Callable | None = None,
                 launcher=None,
                 web_panels=None,
                 parent: QObject | None = None) -> None:
        """`launcher` is the compact launcher's source (see
        utils/strips/launcher_port.py); without one "Launch accounts" asks
        the shell for the full launcher instead. `web_panels` is the web
        panels controller (utils/webpanels/panels.py); without one, or
        while it has no engine, no strip draws the web group."""
        super().__init__(parent)
        self._connections = []
        self._closed = False
        self._session = session
        self._keymap_manager = keymap_manager
        self._settings = settings_manager
        self._keysets = KeysetView(keymap_manager, keyset_ids)
        self._portrait_fn = portrait_fn
        self._portraits = None
        # With the real session there is a looks store: use the render
        # pipeline the launcher cards use. The fake has none: silhouettes.
        if portrait_fn is None and getattr(session, "customizations", None) is not None:
            from utils.strips.portraits import PortraitProvider
            self._portraits = PortraitProvider(
                customizations=session.customizations, parent=self)
            self._portrait_fn = self._portraits.pixmap
            self._connect(self._portraits.changed, self._portrait_changed)
        if style is None:
            style = self._style_from_settings()
        custom = None
        if size is None:
            size = self._size_from_settings()
            custom = self._custom_size_from_settings()
        self._follower = follower if follower is not None else StripFollower(
            style=style, size=size, parent=self)
        self._follower.set_style(style)
        self._follower.set_size(size, custom)
        # Each strip's seat (0..FLOAT_STRIP_SEATS-1) while its game lives,
        # and the places kept per seat when there is no settings manager.
        self._seats: dict[str, int] = {}
        self._places_mem: dict = {}
        self._follower.set_backdrop(*self._backdrop_from_settings())
        self._today_fn = today_fn
        self._popovers = popovers if popovers is not None else StripPopovers(
            self._follower, parent=self)
        from utils.strips.ghost_clicks import GhostClicks
        self._ghost_clicks = GhostClicks(
            self, getattr(session, "click_sync_service", None), settings_manager,
            parent=self)
        self._launcher = launcher
        if launcher is not None:
            try:
                self._connect(launcher.changed, self._refresh_home_panel)
            except Exception:
                pass
        self._web = web_panels
        self._web_host = _WebHost(self)
        if web_panels is not None:
            self._connect(web_panels.changed, lambda _key: self._refresh_all())
            self._connect(web_panels.site_changed, lambda _site: self._refresh_all())
            web_panels.set_strip_host(self._web_host)
        self._connect(self._popovers.opened, self._popover_opened)
        self._connect(self._popovers.closed, self._popover_closed)
        self._connect(self._popovers.lock_toggled, self._toggle_lock)
        if hasattr(session, "counters_shown"):
            self._connect(self._popovers.counters_changed, session.counters_shown)
        self._connect(self._popovers.menu_chosen, self._on_menu)
        self._connect(self._keymaps_changed, self._refresh_editors)
        self._wired: set[str] = set()
        self._editor_targets: dict[str, str] = {}
        self._home_open: set[str] = set()       # strips whose quick menu is open
        self._started = False
        self._user_hidden = False

        self._connect(session.toons_changed, self._sync)
        self._connect(session.toon_changed, self._refresh_one)
        self._connect(session.running_changed, self._on_running_changed)
        self._connect(session.features_changed, self._refresh_all)
        # Membership of the click-sync group, or its error, changed: any
        # strip's Click Sync block may read differently.
        changed = getattr(session, "click_sync_state_changed", None)
        if changed is not None:
            self._connect(changed, self._refresh_all)
        # A chat line opened or closed in some window: its strip's dot.
        lines = getattr(session, "chat_lines_changed", None)
        if lines is not None:
            self._connect(lines, self._refresh_all)
        # The keymap manager calls back on whatever thread edited it.
        self._connect(self._keymaps_changed, self._refresh_all)
        if keymap_manager is not None:
            keymap_manager.on_change(self._weak_callback("_notify_keymaps_changed"))
        self._connect(self._style_changed, self.set_style)
        self._connect(self._size_changed, self.set_size)
        self._connect(self._backdrop_changed, self.set_backdrop)
        self._connect(self._places_changed, self._apply_places)
        if settings_manager is not None:
            settings_manager.on_change(self._weak_callback("_on_setting"))
            # A size nobody chose follows the screen: another primary screen
            # (a laptop plugged into a monitor) may change it.
            from PySide6.QtGui import QGuiApplication
            app = QGuiApplication.instance()
            if app is not None:
                self._connect(app.primaryScreenChanged,
                              lambda _screen: self._size_setting_changed())
            self._stamp_size()
        print("[Strips] home block on every strip; toon menu: start/stop,"
              " chat line open; chat line dot; no power button", flush=True)

    # -- lifecycle ----------------------------------------------------------

    def _connect(self, signal, slot) -> None:
        self._connections.append(signal.connect(slot))

    def _weak_callback(self, method: str):
        # Plain callback registries have no per-listener unsubscribe. Keep
        # their entries inert after shutdown without retaining this object.
        reference = weakref.ref(self)
        def notify(*args):
            controller = reference()
            if controller is not None and not controller._closed:
                try:
                    getattr(controller, method)(*args)
                except RuntimeError:
                    pass       # the native QObject has already been deleted
        return notify

    def _notify_keymaps_changed(self) -> None:
        self._keymaps_changed.emit()

    def _on_running_changed(self, _on: bool) -> None:
        self._refresh_all()
        self._refresh_home_panel()

    @property
    def follower(self) -> StripFollower:
        return self._follower

    @property
    def keysets(self) -> KeysetView:
        return self._keysets

    def start(self) -> None:
        if self._started or self._closed:
            return
        self._started = True
        self._sync()
        self._follower.start()

    @property
    def popovers(self) -> StripPopovers:
        return self._popovers

    @property
    def ghost_clicks(self):
        return self._ghost_clicks

    def shutdown(self) -> None:
        """Release surfaces and subscriptions; a new controller starts a new lifetime."""
        if self._closed:
            return
        self._closed = True
        self._started = False
        self._popovers.shutdown()
        self._follower.shutdown()
        self._ghost_clicks.shutdown()
        if self._web is not None:
            try:
                self._web.close_docked()       # nothing left to hang under
                self._web.release_strip_host(self._web_host)
            except RuntimeError:
                pass
            self._web = None
        if self._portraits is not None:
            self._portraits.shutdown()
        for connection in self._connections:
            try:
                QObject.disconnect(connection)
            except (RuntimeError, TypeError):
                pass
        self._connections.clear()
        self._wired.clear()
        self._editor_targets.clear()
        self._home_open.clear()

    def user_hidden(self) -> bool:
        return self._user_hidden

    def toggle_user_hidden(self) -> None:
        self.set_user_hidden(not self._user_hidden)

    def set_user_hidden(self, hidden: bool) -> None:
        if self._closed:
            return
        hidden = bool(hidden)
        if hidden == self._user_hidden:
            return
        self._user_hidden = hidden
        if hidden:
            # Return the keyboard and release Escape before hiding surfaces.
            self._popovers.close_all()
        else:
            self._refresh_all()
        for surface in self._follower.surfaces().values():
            surface.set_user_hidden(hidden)
        self.user_hidden_changed.emit(hidden)

    def _style_from_settings(self) -> str:
        if self._settings is None:
            return tokens.NEON
        try:
            return tokens.style_for(self._settings.get(
                settings_keys.FLOAT_STRIP_STYLE,
                settings_keys.FLOAT_STRIP_STYLE_DEFAULT)).name
        except Exception:
            return tokens.NEON

    def _size_from_settings(self) -> str:
        """The size preset in use (settings_keys.float_strip_size_in_use):
        the player's choice, or the screen's default while there is none."""
        if self._settings is None:
            return settings_keys.FLOAT_STRIP_SIZE_DEFAULT
        try:
            get = self._settings.get
            return settings_keys.float_strip_size_in_use(
                get(settings_keys.FLOAT_STRIP_SIZE),
                get(settings_keys.FLOAT_STRIP_SIZE_CHOSEN),
                get(settings_keys.FLOAT_STRIP_SIZE_CUSTOM),
                ui_scale.primary_screen_logical_height())
        except Exception:
            return settings_keys.FLOAT_STRIP_SIZE_DEFAULT

    def _stamp_size(self) -> None:
        """Once per process: the size in use and what decided it."""
        global _size_stamped
        if _size_stamped:
            return
        _size_stamped = True
        get = self._settings.get
        try:
            height = ui_scale.primary_screen_logical_height()
            chosen = settings_keys.float_strip_size_is_chosen(
                get(settings_keys.FLOAT_STRIP_SIZE), get(settings_keys.FLOAT_STRIP_SIZE_CHOSEN),
                get(settings_keys.FLOAT_STRIP_SIZE_CUSTOM))
        except Exception as exc:                          # noqa: BLE001
            print(f"[StripSize] unreadable: {exc}", flush=True)
            return
        screen = "unknown" if height is None else f"{height:.0f} high"
        how = "the player's choice" if chosen else (
            f"the screen, {screen} (Small below "
            f"{settings_keys.FLOAT_STRIP_SMALL_SCREEN_BELOW})")
        print(f"[StripSize] in use={self._size_from_settings()} by {how}", flush=True)

    def _custom_size_from_settings(self) -> float | None:
        if self._settings is None:
            return None
        try:
            return settings_keys.normalize_float_strip_size_custom(
                self._settings.get(settings_keys.FLOAT_STRIP_SIZE_CUSTOM))
        except Exception:
            return None

    def _backdrop_from_settings(self) -> tuple[str, int]:
        """(background, solid bar opacity in percent), each read safely."""
        kind = backdrop.NONE
        opacity = settings_keys.FLOAT_STRIP_BACKDROP_OPACITY_DEFAULT
        if self._settings is None:
            return kind, opacity
        try:
            kind = backdrop.normalize(self._settings.get(
                settings_keys.FLOAT_STRIP_BACKDROP,
                settings_keys.FLOAT_STRIP_BACKDROP_DEFAULT))
        except Exception:
            pass
        try:
            opacity = settings_keys.normalize_float_strip_backdrop_opacity(
                self._settings.get(settings_keys.FLOAT_STRIP_BACKDROP_OPACITY,
                                   settings_keys.FLOAT_STRIP_BACKDROP_OPACITY_DEFAULT))
        except Exception:
            pass
        return kind, opacity

    def _on_setting(self, key, value) -> None:
        if key == settings_keys.FLOAT_STRIP_STYLE:
            self._style_changed.emit(tokens.style_for(value).name)
        elif key in (settings_keys.FLOAT_STRIP_SIZE, settings_keys.FLOAT_STRIP_SIZE_CUSTOM,
                     settings_keys.FLOAT_STRIP_SIZE_CHOSEN):
            # Any of them: read them all back (a preset picked clears the
            # dragged size in the same breath).
            self._size_setting_changed()
        elif key == settings_keys.FLOAT_STRIP_PLACES:
            self._places_changed.emit()
        elif key in (settings_keys.FLOAT_STRIP_BACKDROP,
                     settings_keys.FLOAT_STRIP_BACKDROP_OPACITY):
            # Either key: read both back, so the pair always agrees.
            self._backdrop_changed.emit(*self._backdrop_from_settings())

    def set_style(self, name: str) -> None:
        if self._closed:
            return
        self._follower.set_style(name)
        self._popovers.set_style(tokens.style_for(name).name)

    def set_backdrop(self, kind: str, opacity_percent: int) -> None:
        """What is drawn behind every strip's row, live."""
        if self._closed:
            return
        self._follower.set_backdrop(kind, opacity_percent)

    def set_size(self, name: str, custom=None) -> None:
        """Every strip, and whatever hangs off it, at a new size (a preset,
        or a size dragged on a strip). Open menus and cards were laid out
        for the old one: they close first."""
        if self._closed:
            return
        self._popovers.close_all()
        self._follower.set_size(name, custom)
        self._popovers.rescale()

    # -- what the player did to a strip, kept ----------------------------------

    def seat_of(self, window_id: str) -> int | None:
        """The seat a strip's place is kept under, while its game lives."""
        return self._seats.get(str(window_id))

    def _assign_seats(self, toons) -> list[str]:
        """Give every new strip a seat; returns the window ids that got
        one. A strip keeps its seat while its game lives (session slots move
        up when an earlier game closes); a new one sits at its session slot
        when that seat is free, else at the lowest free one, so games
        started in the usual order find their own places again. The same
        rule as the web panels' seats."""
        live = {t.window_id for t in toons}
        for wid in [w for w in self._seats if w not in live]:
            del self._seats[wid]
        taken = set(self._seats.values())
        new = []
        for toon in toons:
            if toon.window_id in self._seats:
                continue
            seat = toon.slot
            if seat in taken:
                seat = next(n for n in range(len(taken) + 1) if n not in taken)
            self._seats[toon.window_id] = seat
            taken.add(seat)
            new.append(toon.window_id)
        return new

    def _stored_places(self) -> dict:
        if self._settings is None:
            return dict(self._places_mem)
        try:
            return settings_keys.normalize_float_strip_places(
                self._settings.get(settings_keys.FLOAT_STRIP_PLACES))
        except Exception:
            return {}

    def _stored_place(self, wid: str):
        """(Place, is a column) kept for this strip's seat, or None."""
        seat = self._seats.get(wid)
        entry = self._stored_places().get(seat) if seat is not None else None
        if entry is None:
            return None
        from utils.strips.position import Place
        return Place(entry["fx"], entry["fy"]), entry.get("o") == "v"

    def _save_place(self, wid: str) -> None:
        """The player is done placing a strip: keep its place for its seat
        (none: back to top centre)."""
        surface = self._follower.surface(wid)
        seat = self._seats.get(wid)
        if surface is None or seat is None or seat >= settings_keys.FLOAT_STRIP_SEATS:
            return
        places = self._stored_places()
        place = surface.place_on_client()
        if place is None:
            if seat not in places:
                return
            places.pop(seat)
        else:
            places[seat] = {"fx": float(place.fx), "fy": float(place.fy)}
            if surface.is_vertical():
                places[seat]["o"] = "v"
        if self._settings is None:
            self._places_mem = settings_keys.normalize_float_strip_places(
                {str(k): v for k, v in places.items()})
            return
        self._settings.set(settings_keys.FLOAT_STRIP_PLACES,
                           settings_keys.float_strip_places_for_storage(places))

    def _apply_places(self) -> None:
        """The kept places changed (Settings > Reset strips, or our own
        save): every strip goes where its seat says; one with nothing kept
        slides back to top centre."""
        if self._closed:
            return
        for wid, surface in self._follower.surfaces().items():
            if wid not in self._seats or surface.is_dragging() or surface.is_resizing():
                continue
            stored, have = self._stored_place(wid), surface.place_on_client()
            if stored is None:
                if have is not None or surface.is_vertical():
                    surface.reset_place()
                continue
            want, vertical = stored
            if vertical != surface.is_vertical():
                surface.set_vertical(vertical)
                have = None
            if have is None or max(abs(want.fx - have.fx), abs(want.fy - have.fy)) > 1e-3:
                surface.set_place(want)

    def _size_setting_changed(self) -> None:
        """Read the size back from the settings (and the screen); any thread."""
        self._size_changed.emit(self._size_from_settings(), self._custom_size_from_settings())

    def _player_resized(self, factor: float) -> None:
        """The player let go of a strip's corner handle: every strip takes
        that size (the dragged one has it already). It is a choice: the
        preset in use is written down first, so a reset of the dragged size
        (a double-click on the handle, Reset strips) comes back to it rather
        than to whatever the file held."""
        if self._settings is None:
            self.set_size(self._follower.size(), factor)
            return
        if self._settings.get(settings_keys.FLOAT_STRIP_SIZE_CHOSEN) is not True:
            self._settings.set(settings_keys.FLOAT_STRIP_SIZE, self._size_from_settings())
            self._settings.set(settings_keys.FLOAT_STRIP_SIZE_CHOSEN, True)
        self._settings.set(settings_keys.FLOAT_STRIP_SIZE_CUSTOM, round(float(factor), 3))

    def _player_size_reset(self) -> None:
        """A double-click on a corner handle: back to the size in Settings."""
        if self._settings is None:
            self.set_size(self._follower.size(), None)
        else:
            self._settings.set(settings_keys.FLOAT_STRIP_SIZE_CUSTOM, None)

    def _set_home_open(self, wid: str, is_open: bool) -> None:
        """A strip's quick menu opened or closed: its home block shows the
        ring."""
        if bool(is_open) != (wid in self._home_open):
            if is_open:
                self._home_open.add(wid)
            else:
                self._home_open.discard(wid)
            self._refresh_one(wid)

    def window_for_slot(self, slot: int) -> str | None:
        """The window id of the toon in a session slot, if it has a strip."""
        for toon in self._session.toons():
            if toon.slot == slot:
                return toon.window_id if self._follower.surface(toon.window_id) else None
        return None

    # -- session -> strips --------------------------------------------------

    def _sync(self) -> None:
        """A toon appeared, vanished or changed slot."""
        if not self._started:
            return
        toons = self._session.toons()
        wanted = {t.window_id for t in toons}
        self._assign_seats(toons)
        for wid in list(self._follower.surfaces()):
            if wid not in wanted:
                self._popovers.detach_strip(wid)
                self._follower.remove(wid)
                self._wired.discard(wid)
                self._home_open.discard(wid)
                if self._portraits is not None:
                    self._portraits.closed(wid)
                if self._web is not None:
                    self._web.strip_removed(wid)      # its game window closed
        for toon in toons:
            fresh = self._follower.surface(toon.window_id) is None
            surface = self._follower.add(toon.window_id)
            if fresh:
                stored = self._stored_place(toon.window_id)
                if stored is not None:
                    # Where the player left this seat's strip, row or column.
                    surface.set_vertical(stored[1])
                    surface.set_place(stored[0])
            surface.set_user_hidden(self._user_hidden)
            if toon.window_id not in self._wired:
                self._wired.add(toon.window_id)
                self._wire(toon.window_id, surface)
        self._refresh_all()
        if self._web is not None:
            self._web.strips_changed()               # a game started: preload

    def _wire(self, wid: str, surface) -> None:
        strip = surface.strip
        self._popovers.attach_strip(wid)
        self._connect(strip.clicked, lambda kind, n, wid=wid: self._on_click(wid, kind, n))
        self._connect(strip.context_requested,
            lambda kind, n, wid=wid: self._on_context(wid, kind, n))
        self._connect(strip.hover_changed,
            lambda kind, _n, wid=wid: self._popovers.set_identity_hover(
                wid, kind in (L.PORTRAIT, L.NAME)))
        # The narrow collapse is decided when the strip is placed, and the
        # counters carry the name once the plate is gone.
        self._connect(surface.geometry_applied, lambda wid=wid: self._refresh_counters(wid))
        # What the player does to a strip is kept: its place per seat, its
        # size for every strip.
        self._connect(surface.place_settled, lambda wid=wid: self._save_place(wid))
        self._connect(surface.resized_by_player, self._player_resized)
        self._connect(surface.size_reset_requested, self._player_size_reset)

    def model_for(self, window_id: str) -> StripModel | None:
        toon = self._session.toon(window_id)
        if toon is None:
            return None
        portrait = None
        if self._portrait_fn is not None:
            try:
                portrait = self._portrait_fn(toon)
            except Exception:
                portrait = None
        state, error = "", ""
        try:
            state = self._session.click_sync_state(window_id) or ""
            error = self._session.click_sync_error() or ""
        except Exception:
            pass
        return build_model(
            toon,
            click_sync_state=state,
            click_sync_error=error,
            portrait_frame=(self._portraits.frame(toon) if self._portraits is not None
                            else (1.0, 0.0, 0.0, 0.0)),
            home=True,                                  # every strip has it
            running=self._session.is_running(),
            keep_alive_available=self._session.keep_alive_available(),
            click_sync_available=self._session.click_sync_available(),
            instant_action_available=_instant_action_available(self._session),
            chat_switch=_chat_switch_shown(self._session),
            chat_line=_chat_line_open(self._session, window_id),
            keysets=self._keysets,
            portrait=portrait,
            home_open=window_id in self._home_open,
            web=self._web_buttons(toon.game, window_id),
        )

    def _web_buttons(self, game: str, window_id: str) -> tuple:
        """(site id, Button) for each web emblem this strip draws."""
        web = self._web
        if web is None:
            return ()
        try:
            return tuple((site_id, web.button(site_id, window_id))
                         for site_id in web.strip_sites(game))
        except Exception as exc:  # noqa: BLE001 (a strip never fails over this)
            print(f"[Strips] web panels unavailable: {exc!r}")
            return ()

    def _web_anchor(self, site_id: str, window_id: str):
        """A web emblem's global rectangle, for docking a window under it."""
        if self._closed:
            return None
        return self._popovers.anchor_rect(window_id, L.web_kind(site_id))

    def _refresh_one(self, window_id: str) -> None:
        if self._closed:
            return
        surface = self._follower.surface(window_id)
        model = self.model_for(window_id)
        if surface is not None and model is not None:
            surface.set_model(model)
            self._refresh_counters(window_id)
        if self._web is not None:
            self._web.strips_renamed()               # a popped-out window's title

    def counters_for(self, window_id: str) -> CountersModel | None:
        toon = self._session.toon(window_id)
        surface = self._follower.surface(window_id)
        if toon is None or surface is None:
            return None
        collapsed = surface.strip.strip_layout().collapse >= L.NO_NAME
        today = self._today_fn() if self._today_fn is not None else None
        return build_counters(toon, collapsed=collapsed, today=today)

    def _refresh_counters(self, window_id: str) -> None:
        self._popovers.set_counters(window_id, self.counters_for(window_id))

    def _toggle_lock(self, window_id: str) -> None:
        toon = self._session.toon(window_id)
        if toon is not None:
            self._session.set_counters_locked(window_id, not toon.counters_locked)

    def customization_changed(self, game: str | None = None,
                              name: str | None = None) -> None:
        """The looks editor saved (the shell calls this next to the
        session's method of the same name): the pose may have changed, so
        the portrait is looked up again. The accent arrives through the
        session's toon_changed."""
        for toon in self._session.toons():
            if (game is None or toon.game == game) and (name is None or toon.name == name):
                if self._portraits is not None and toon.name:
                    self._portraits.forget(toon.game, toon.name)
                self._refresh_one(toon.window_id)

    def _portrait_changed(self, game: str, name: str) -> None:
        """A render landed for this toon: repaint its strip."""
        for toon in self._session.toons():
            if toon.game == game and toon.name == name:
                self._refresh_one(toon.window_id)

    def _refresh_all(self) -> None:
        for wid in self._follower.surfaces():
            self._refresh_one(wid)

    # -- strips -> session --------------------------------------------------

    def _on_click(self, wid: str, kind: str, number: int) -> None:
        toon = self._session.toon(wid)
        if toon is None:
            return
        if kind == L.KEYSET:
            set_id = self._keysets.id_for(toon.game, number)
            if set_id is None:
                pass
            elif set_id == toon.keyset_id and not getattr(toon, "passthru", False):
                # The lit keyset again: passthru, no keyset at all.
                self._session.set_passthru(wid, True)
            else:
                self._session.set_keyset(wid, set_id)       # off passthru too
        elif kind == L.KEEP_ALIVE:
            self._session.set_keep_alive(wid, not toon.keep_alive)
        elif kind == L.CLICK_SYNC:
            self._session.set_click_sync(wid, not toon.click_sync)
        elif kind == L.INSTANT_ACTION:
            self._session.set_instant_action(wid, not toon.instant_action)
        elif kind == L.CHAT:
            if not getattr(toon, "passthru", False):
                self._session.set_chat(wid, not getattr(toon, "chat", True))
        elif kind == L.ADD:
            hidden = self._keysets.hidden_numbers(toon.game)
            if hidden:
                items = [MenuItem(f"show:{n}", f"Show keyset {n}") for n in hidden]
                items.append(MenuItem("new", "New keyset",
                                      disabled=not self._keysets.can_add(toon.game)))
                self._popovers.toggle_menu(wid, "add", L.ADD, 0, tokens.ADD_MENU, items)
            elif self._keymap_manager is not None:
                self._keymap_manager.add_set(toon.game)
        elif kind == L.HOME:
            self.toggle_home_panel(wid)
        elif L.web_site(kind) and self._web is not None:
            # The web window counts as the strip's one open popover.
            self._popovers.close(wid)
            self._web.toggle(L.web_site(kind), wid)

    # -- home block: quick menu and compact launcher -----------------------------

    def toggle_home_panel(self, wid: str) -> HomePanel | None:
        if self._popovers.open_tag(wid) == "home":
            self._popovers.close(wid)
            return None
        surface = self._follower.surface(wid)
        if surface is None:
            return None
        panel = HomePanel(surface.strip.style_name(), surface.strip.scale(),
                          running=self._session.is_running(),
                          accounts=read_accounts(self._launcher),
                          can_launch=self._launcher is not None)
        self._connect(panel.row_chosen, lambda key, wid=wid: self._home_row(wid, key))
        self._connect(panel.launch_requested, self._launch_account)
        self._connect(panel.full_launcher_requested,
            lambda wid=wid: self._leave_for(wid, WINDOW_LAUNCHER))
        self._connect(panel.view_changed, lambda _view, wid=wid: self._popovers.refit(wid))
        if self._popovers.open_card(wid, "home", L.HOME, 0, panel, align=LEFT) is None:
            return None
        return panel

    def _leave_for(self, wid: str, target: str) -> None:
        self._popovers.close(wid)
        self.open_window_requested.emit(target)

    def _home_row(self, wid: str, key: str) -> None:
        if key == home_mod.SETTINGS:
            self._leave_for(wid, WINDOW_SETTINGS)
        elif key == home_mod.OPEN_WINDOW:
            self._leave_for(wid, WINDOW_MAIN)
        elif key == home_mod.TOGGLE_RUNNING:
            self._popovers.close(wid)
            self._toggle_running()
        elif key == home_mod.QUIT:
            self._popovers.close(wid)
            self.quit_requested.emit()

    def _toggle_running(self) -> None:
        toggle = getattr(self._session, "toggle_running", None)
        if callable(toggle):
            toggle()
        elif self._session.is_running():
            self._session.stop()
        else:
            self._session.start()

    def _launch_account(self, account_id: str) -> None:
        if self._launcher is None:
            return
        try:
            self._launcher.launch(account_id)
        except Exception as exc:
            print(f"[Strips] launch of account {account_id[:8]} failed: {exc}")
        self._refresh_home_panel()

    def _home_panels(self) -> list[tuple[str, HomePanel]]:
        """Every strip's open quick menu."""
        found = []
        for wid in sorted(self._home_open):
            if self._popovers.open_tag(wid) != "home":
                continue
            panel = self._popovers.open_content(wid)
            if isinstance(panel, HomePanel):
                found.append((wid, panel))
        return found

    def _refresh_home_panel(self) -> None:
        """Accounts or the service changed while a panel is open."""
        accounts = None
        for wid, panel in self._home_panels():
            if accounts is None:
                accounts = read_accounts(self._launcher)
            before = panel.sizeHint()
            panel.set_running(self._session.is_running())
            panel.set_accounts(accounts)
            if panel.sizeHint() != before:
                self._popovers.refit(wid)

    def _popover_opened(self, wid: str, tag: str) -> None:
        if tag == "home":
            self._set_home_open(wid, True)
        if self._web is not None:
            # One open popover per strip: a menu, editor or panel opening
            # here closes a web window docked here.
            self._web.close_docked(wid)

    def _popover_closed(self, wid: str, tag: str) -> None:
        if tag.startswith("edit:"):
            self._editor_targets.pop(wid, None)
        if tag == "home":
            self._set_home_open(wid, False)

    # -- menus ----------------------------------------------------------------

    def _on_context(self, wid: str, kind: str, number: int) -> None:
        toon = self._session.toon(wid)
        if toon is None:
            return
        if kind == L.KEYSET:
            last_visible = len(self._keysets.visible_numbers(toon.game)) < 2
            items = [
                MenuItem("edit", "Edit keyset",
                         disabled=self._keymap_manager is None),
                MenuItem("hide", "Hide keyset",
                         disabled=last_visible or self._keymap_manager is None),
            ]
            self._popovers.toggle_menu(wid, f"set:{number}", L.KEYSET, number,
                                       tokens.set_color(number), items)
        elif kind in (L.PORTRAIT, L.NAME):
            running = self._session.is_running()
            items = [
                MenuItem("stop", "Stop all toons" if running else "Start all toons"),
            ]
            # The player's word on this window's chat line, while the gate
            # runs (a click on the strip never changes it).
            if _chat_line_available(self._session):
                items.append(MenuItem("line", "Chat line open",
                                      checked=_chat_line_open(self._session, wid)))
            self._popovers.toggle_menu(wid, "toon", IDENTITY, 0, toon.accent, items)

    def _on_menu(self, wid: str, tag: str, key: str) -> None:
        toon = self._session.toon(wid)
        if toon is None:
            return
        km = self._keymap_manager
        if tag == "toon":
            if key == "stop":
                self._toggle_running()
            elif key == "line":
                setter = getattr(self._session, "set_chat_line", None)
                if callable(setter):
                    setter(wid, not _chat_line_open(self._session, wid))
        elif tag.startswith("set:"):
            number = int(tag.split(":", 1)[1])
            if key == "edit":
                self.open_editor(wid, number)
            elif key == "hide" and km is not None:
                set_id = self._keysets.id_for(toon.game, number)
                if set_id is not None:
                    km.set_hidden(toon.game, set_id, True)
        elif tag == "add" and km is not None:
            if key == "new":
                km.add_set(toon.game)
            elif key.startswith("show:"):
                set_id = self._keysets.id_for(toon.game, int(key.split(":", 1)[1]))
                if set_id is not None:
                    km.set_hidden(toon.game, set_id, False)

    # -- keyset editor ----------------------------------------------------------

    def _editor_kind(self) -> str:
        raw = None
        if self._settings is not None:
            try:
                raw = self._settings.get(settings_keys.KEYSET_EDITOR_LAYOUT)
            except Exception:
                raw = None
        return settings_keys.normalize_keyset_editor_layout(raw)

    def open_editor(self, wid: str, number: int) -> KeysetEditor | None:
        """The editor card for keyset `number`, under its button on this strip."""
        toon = self._session.toon(wid)
        surface = self._follower.surface(wid)
        km = self._keymap_manager
        if toon is None or surface is None or km is None:
            return None
        model = build_editor_model(km, toon.game, number, settings_manager=self._settings)
        set_id = self._keysets.id_for(toon.game, number)
        if model is None or set_id is None:
            return None
        card = KeysetEditor(model, self._editor_kind(), surface.strip.style_name(),
                            surface.strip.scale())
        game = toon.game
        def bind(action, key):
            # A notification may still be queued after another thread edits
            # the library. Never write through the number the card opened on.
            if self._popovers.open_content(wid) is not card:
                return
            # The first library set is the game's imported destination keys,
            # independent of which set this toon currently uses as input.
            if card.model().read_only or (number == 1 and
                    keyset_rules.default_set_locked(game, self._settings)):
                return
            entry = self._keysets.entry_for_number(game, number)
            if entry is not None and entry[0] == set_id and not entry[2]:
                km.update_set_key_by_id(game, set_id, action, key)

        self._connect(card.bind_requested, bind)
        self._connect(card.layout_changed, lambda kind, wid=wid: self._editor_kind_changed(wid, kind))
        self._connect(card.close_requested, lambda wid=wid: self._popovers.close(wid))
        # While the card waits for a key, Escape belongs to the capture.
        self._connect(card.capture_changed, self._popovers.watch.pause_escape)
        if self._popovers.open_card(wid, f"edit:{number}", L.KEYSET, number, card) is None:
            return None
        self._editor_targets[wid] = set_id
        return card

    def _editor_kind_changed(self, wid: str, kind: str) -> None:
        if self._settings is not None:
            try:
                self._settings.set(settings_keys.KEYSET_EDITOR_LAYOUT, kind)
            except Exception:
                pass
        self._popovers.refit(wid)

    def _refresh_editors(self) -> None:
        """A binding changed, or the set was hidden, moved or deleted."""
        for wid in list(self._follower.surfaces()):
            tag = self._popovers.open_tag(wid)
            if tag.startswith("set:") or tag == "add":
                # These menus contain numbers and availability captured when
                # opened; a library edit can replace their targets.
                self._popovers.close(wid)
                continue
            if not tag.startswith("edit:"):
                continue
            card = self._popovers.open_content(wid)
            toon = self._session.toon(wid)
            number = int(tag.split(":", 1)[1])
            model = (build_editor_model(self._keymap_manager, toon.game, number,
                                        settings_manager=self._settings)
                     if toon is not None else None)
            visible = toon is not None and number in self._keysets.visible_numbers(toon.game)
            same_target = (toon is not None and self._keysets.id_for(toon.game, number)
                           == self._editor_targets.get(wid))
            if model is None or not visible or not same_target or not isinstance(card, KeysetEditor):
                self._popovers.close(wid)
                continue
            before = card.sizeHint()
            card.set_model(model)
            if card.sizeHint() != before:
                self._popovers.refit(wid)


class _WebHost:
    """What the web panels (and their windows) see of the strips: where an
    emblem is, the strips in toon order, and a strip's surface and tracker.
    Handed to the web panels controller with set_strip_host()."""

    def __init__(self, controller: StripController) -> None:
        self._controller = controller

    def anchor_rect(self, site_id: str, window_id: str):
        return self._controller._web_anchor(site_id, window_id)

    def order(self) -> list[tuple[str, str, int, str]]:
        """(window id, game, session slot, toon name) of every strip, toon 1
        first. The slot says whose instance of a site the strip opens."""
        c = self._controller
        if c._closed:
            return []
        return [(t.window_id, t.game, t.slot, t.name or "") for t in c._session.toons()
                if c._follower.surface(t.window_id) is not None]

    def surface(self, window_id: str):
        c = self._controller
        return None if c._closed else c._follower.surface(window_id)

    @property
    def follower(self):
        return self._controller._follower

    def window_absent(self, window_id: str) -> bool:
        """True when the game window's last sample had no rectangle
        (minimized, gone, off screen), not merely moving or covered."""
        try:
            return self._controller._follower.tracker.window_absent(window_id)
        except Exception:  # noqa: BLE001
            return False
