"""What the Float strips settings and the Instant action switch do, apart
from how they look. The Settings sheet (settings_toon.py) builds its rows
on it.

The surface is a QObject that provides:

    _sm                     the settings manager
    _strip_setting          Signal(str), declared on the class
    _strip_size             the size picker: options(), set_options(labels,
                            index), setCurrentIndex(index) (silent)
    _size_row               its row: helper_widget.setText(text)
    _strip_backdrop         the background picker: currentIndex()
    _backdrop_opacity_row   what shows only while Solid is picked: setVisible()

and calls _backdrop_state() before it builds the background rows, and
_watch_strip_settings() once every row exists.
"""
from __future__ import annotations

from PySide6.QtCore import QTimer

from utils import settings_keys as sk
from utils import ui_scale


class StripSettingsLogic:
    # -- the size --
    STYLE_TITLE = "Strip style"
    STYLE_HELP = "How the strip on each game window is drawn."
    STYLE_LABELS = ("Neon", "Flat")
    SIZE_TITLE = "Strip size"
    SIZE_LABELS = ("Small", "Medium", "Large")
    SIZE_HELP = "How large the strips are on the game window."
    SIZE_HELP_CUSTOM = ("Custom: {pct} %, dragged on a strip's corner."
                        " Pick a size to replace it.")
    RESET_TITLE = "Reset strips"
    RESET_HELP = "Every strip back to top centre, at the size picked above."
    HIDE_TITLE = "Hide this window once toons are up"
    HIDE_HELP = "Bring it back from the home block or the tray icon."
    TRAY_TITLE = "Tray icon"
    TRAY_HELP = "Keeps MultiTool reachable when every strip is covered."

    def _strip_style_index(self) -> int:
        current = sk.normalize_float_strip_style(self._sm.get(sk.FLOAT_STRIP_STYLE))
        return sk.FLOAT_STRIP_STYLE_VALUES.index(current)

    def _pick_strip_style(self, index: int) -> None:
        self._sm.set(sk.FLOAT_STRIP_STYLE, sk.FLOAT_STRIP_STYLE_VALUES[index])

    def _custom_size(self):
        return sk.normalize_float_strip_size_custom(self._sm.get(sk.FLOAT_STRIP_SIZE_CUSTOM))

    def _size_in_use(self) -> str:
        """The preset the strips are at: the player's, or the screen's while
        they never chose one (sk.float_strip_size_in_use)."""
        return sk.float_strip_size_in_use(
            self._sm.get(sk.FLOAT_STRIP_SIZE), self._sm.get(sk.FLOAT_STRIP_SIZE_CHOSEN),
            self._sm.get(sk.FLOAT_STRIP_SIZE_CUSTOM), ui_scale.primary_screen_logical_height())

    def _sync_size_row(self) -> None:
        """Small / Medium / Large, the one in use selected, and a fourth,
        Custom, selected while a size dragged on a strip is in force."""
        custom = self._custom_size()
        labels = list(self.SIZE_LABELS) + (["Custom"] if custom is not None else [])
        preset = self._size_in_use()
        index = 3 if custom is not None else sk.FLOAT_STRIP_SIZE_VALUES.index(preset)
        if self._strip_size.options() != labels:
            self._strip_size.set_options(labels, index)
        else:
            self._strip_size.setCurrentIndex(index)
        helper = self._size_row.helper_widget
        if helper is not None:
            helper.setText(self.SIZE_HELP if custom is None else
                           self.SIZE_HELP_CUSTOM.format(pct=int(round(custom * 100))))

    def _pick_size(self, index: int) -> None:
        if index >= len(sk.FLOAT_STRIP_SIZE_VALUES):
            return                                  # Custom: it already is
        # The size first, then the mark that it was chosen: between the two
        # the strips stay at the size in use, never at a stored one.
        self._sm.set(sk.FLOAT_STRIP_SIZE, sk.FLOAT_STRIP_SIZE_VALUES[index])
        if self._sm.get(sk.FLOAT_STRIP_SIZE_CHOSEN) is not True:
            self._sm.set(sk.FLOAT_STRIP_SIZE_CHOSEN, True)
        if self._custom_size() is not None:
            self._sm.set(sk.FLOAT_STRIP_SIZE_CUSTOM, None)   # a preset replaces it
        self._sync_size_row()

    def _reset_strips_clicked(self) -> None:
        """Every seat's strip back to top centre, at the size in Settings."""
        self._sm.set(sk.FLOAT_STRIP_PLACES, {})
        self._sm.set(sk.FLOAT_STRIP_SIZE_CUSTOM, None)
        self._sync_size_row()

    def _on_strip_setting(self, key, _value) -> None:
        if key in (sk.FLOAT_STRIP_SIZE, sk.FLOAT_STRIP_SIZE_CUSTOM, sk.FLOAT_STRIP_SIZE_CHOSEN,
                   sk.INSTANT_ACTION_ENABLED):
            self._strip_setting.emit(key)     # to this thread before touching widgets

    def _watch_strip_settings(self) -> None:
        """A strip resized by its corner handle while this is open: Strip
        size shows Custom at once. Instant action switched elsewhere (its
        hotkey): the switch follows."""
        self._strip_setting.connect(
            lambda key: self._sync_instant_action() if key == sk.INSTANT_ACTION_ENABLED
            else self._sync_size_row())
        self._sm.on_change(self._on_strip_setting)
        # A size nobody chose follows the screen, which may change under it.
        from PySide6.QtGui import QGuiApplication
        app = QGuiApplication.instance()
        if app is not None:
            app.primaryScreenChanged.connect(self._screen_changed)

    def _screen_changed(self, _screen) -> None:
        self._sync_size_row()

    # -- the window and the tray --
    def _hide_window_on(self) -> bool:
        return bool(self._sm.get(sk.HIDE_WINDOW_WHEN_TOONS_UP,
                                 sk.HIDE_WINDOW_WHEN_TOONS_UP_DEFAULT))

    def _set_hide_window(self, on: bool) -> None:
        self._sm.set(sk.HIDE_WINDOW_WHEN_TOONS_UP, bool(on))

    def _tray_on(self) -> bool:
        return bool(self._sm.get(sk.TRAY_ICON, sk.TRAY_ICON_DEFAULT))

    def _set_tray(self, on: bool) -> None:
        self._sm.set(sk.TRAY_ICON, bool(on))

    # -- Features: Instant action (the launchpad's own; the classic window
    # has no Instant action) --

    INSTANT_ACTION_ACCENT = "#2ec4c6"
    INSTANT_ACTION_HELP = ("Each toon's bolt button on its strip sends the Perform "
                           "Action key as a quick tap, never held. Toontown "
                           "Rewritten only.")

    def _instant_action_on(self) -> bool:
        return bool(self._sm.get(sk.INSTANT_ACTION_ENABLED, sk.INSTANT_ACTION_ENABLED_DEFAULT))

    def _wire_instant_toggle(self, toggle) -> None:
        """Make `toggle` (isChecked, setChecked, toggled) the Instant action
        switch: it writes the setting, and follows it when it changes
        elsewhere (_sync_instant_action)."""
        toggle.setObjectName("instant_action_switch")
        toggle.toggled.connect(lambda v: self._sm.set(sk.INSTANT_ACTION_ENABLED, bool(v)))
        self._instant_toggle = toggle

    def _sync_instant_action(self) -> None:
        on = self._instant_action_on()
        toggle = getattr(self, "_instant_toggle", None)
        if toggle is not None and toggle.isChecked() != on:
            toggle.setChecked(on)

    # -- the background behind the strips --

    BACKDROP_TITLE = "Strip background"
    BACKDROP_HELP = "What is drawn behind each strip's buttons."
    OPACITY_TITLE = "Background opacity"
    OPACITY_HELP = "How much of the game shows through the bar."
    BACKDROP_LABELS = {"none": "None", "shadow": "Shadow", "solid": "Solid", "blur": "Blur"}
    # While the opacity slider is dragged the strips follow it, through the
    # setting, at most this often (each set writes settings.json).
    BACKDROP_PREVIEW_MS = 80

    def _backdrop_state(self) -> tuple[list[str], int, int]:
        """The background choices this platform can draw (a fourth, Blur,
        only where backdrop.available() has it), which is picked, and the
        solid bar's opacity. Sets up the slider's preview timer."""
        from utils.strips import backdrop
        self._backdrop_values = list(backdrop.available())
        current = backdrop.normalize(self._sm.get(sk.FLOAT_STRIP_BACKDROP))
        opacity = sk.normalize_float_strip_backdrop_opacity(self._sm.get(
            sk.FLOAT_STRIP_BACKDROP_OPACITY, sk.FLOAT_STRIP_BACKDROP_OPACITY_DEFAULT))
        self._opacity_pending = None
        self._opacity_timer = QTimer(self)
        self._opacity_timer.setSingleShot(True)
        self._opacity_timer.setInterval(self.BACKDROP_PREVIEW_MS)
        self._opacity_timer.timeout.connect(self._flush_backdrop_opacity)
        return ([self.BACKDROP_LABELS[v] for v in self._backdrop_values],
                self._backdrop_values.index(current), opacity)

    def _pick_backdrop(self, index: int) -> None:
        self._sm.set(sk.FLOAT_STRIP_BACKDROP, self._backdrop_values[index])
        self._sync_backdrop_rows()

    def _sync_backdrop_rows(self) -> None:
        solid = self._backdrop_values[self._strip_backdrop.currentIndex()] == "solid"
        self._backdrop_opacity_row.setVisible(solid)

    def _preview_backdrop_opacity(self, value: int) -> None:
        self._opacity_pending = int(value)
        if not self._opacity_timer.isActive():
            self._opacity_timer.start()

    def _flush_backdrop_opacity(self) -> None:
        value, self._opacity_pending = self._opacity_pending, None
        if value is not None and self._sm.get(sk.FLOAT_STRIP_BACKDROP_OPACITY) != value:
            self._sm.set(sk.FLOAT_STRIP_BACKDROP_OPACITY, value)

    def _commit_backdrop_opacity(self, value: int) -> None:
        self._opacity_timer.stop()
        self._opacity_pending = int(value)
        self._flush_backdrop_opacity()
