"""Settings > Games > Game windows: what arranging the game windows
(utils/arrange) offers, with no widgets in it.

The switch (on by default), the main screen (only with more than one
screen; "" in the setting means the primary), and Arrange now. Shown only
where there is an arranging backend (not Windows and macOS for now).

The screens come from the arranger's worker thread (screens_changed); the
surface rebuilds its screen picker when they change.
"""
from __future__ import annotations

from utils import settings_keys as sk

ARRANGE_TITLE = "Arrange game windows automatically"
ARRANGE_HELP = ("One toon fills the screen, two share it, and so on."
                " A window you move yourself is left alone.")
MAIN_TITLE = "Main screen"
MAIN_HELP = "Where the first toon goes. With more toons than fit, the next screen takes them."
NOW_TITLE = "Arrange now"
NOW_HELP = "Puts the windows you moved back in the layout, each on the screen it is on."
NOW_BUTTON = "Arrange now"


def chosen_index(screens, setting: str) -> int:
    """Which screen the picker shows: the one the setting names while it is
    there, else the primary, else the first."""
    for i, s in enumerate(screens):
        if setting and s.id == setting:
            return i
    for i, s in enumerate(screens):
        if s.primary:
            return i
    return 0


def setting_for(screen) -> str:
    """What picking a screen stores: "" for the primary (it follows the
    primary from then on), else the screen's name."""
    return "" if screen.primary else screen.id


class GameWindowsLogic:
    """What the Game windows settings do, apart from how they look; the
    toon Settings sheet's Games page (settings_toon.py) draws them.

    The surface provides _arranger, _sm, _screens (a list), arrange_toggle
    (isChecked / setChecked / blockSignals), main_row (setVisible),
    main_picker (None until built; setCurrentIndex, silent) and:

        _show_picker(labels, index)   build the screen picker, connect its
                                      index_changed to _pick, put it in
                                      main_row, set main_picker
        _set_rows_off(off)            dim the rows that need arranging on
    """

    def _watch_game_windows(self) -> None:
        """Call once the rows exist."""
        self.set_screens(self._arranger.screens())
        self._arranger.screens_changed.connect(self.set_screens)
        self._sm.on_change(self._on_setting)
        self._sync_enabled()

    def _enabled(self) -> bool:
        return bool(self._sm.get(sk.ARRANGE_WINDOWS, sk.ARRANGE_WINDOWS_DEFAULT))

    def _set_enabled(self, on: bool) -> None:
        self._sm.set(sk.ARRANGE_WINDOWS, bool(on))

    def _main(self) -> str:
        return str(self._sm.get(sk.ARRANGE_MAIN_SCREEN, sk.ARRANGE_MAIN_SCREEN_DEFAULT) or "")

    def screen_names(self) -> list[str]:
        return [s.id for s in self._screens]

    def screen_labels(self) -> list[str]:
        """What the picker shows: the arranger's names for people (Windows:
        the monitors' own names), else the ids."""
        label = getattr(self._arranger, "screen_label", None)
        return [(label(s.id) if label else s.id) or s.id for s in self._screens]

    def set_screens(self, screens) -> None:
        """Rebuild the picker for these screens; hide its row with one."""
        screens = list(screens)
        if screens == self._screens and self.main_picker is not None:
            return
        self._screens = screens
        self._show_picker(self.screen_labels() or ["-"], chosen_index(screens, self._main()))
        self.main_row.setVisible(len(screens) > 1)
        self._sync_enabled()

    def _pick(self, index: int) -> None:
        if 0 <= index < len(self._screens):
            self._sm.set(sk.ARRANGE_MAIN_SCREEN, setting_for(self._screens[index]))

    def _on_setting(self, key, value) -> None:
        if key == sk.ARRANGE_WINDOWS:
            if self.arrange_toggle.isChecked() != bool(value):
                self.arrange_toggle.blockSignals(True)
                self.arrange_toggle.setChecked(bool(value))
                self.arrange_toggle.blockSignals(False)
            self._sync_enabled()
        elif key == sk.ARRANGE_MAIN_SCREEN and self.main_picker is not None:
            self.main_picker.setCurrentIndex(chosen_index(self._screens, str(value or "")))

    def _sync_enabled(self) -> None:
        self._set_rows_off(not self._enabled())
