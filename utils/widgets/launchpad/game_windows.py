"""Settings › Game windows: arranging the game windows (utils/arrange).

A group card after Float strips: the switch (on by default), the main
screen (only with more than one screen; "" in the setting means the
primary), and Arrange now. Hidden where there is no arranging backend
(Windows and macOS for now).

The screens come from the arranger's worker thread (screens_changed); the
card rebuilds its screen picker when they change.
"""
from __future__ import annotations

from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QIcon, QPainter, QPixmap

from utils import settings_keys as sk
from utils.widgets.launchpad.material import (
    GroupCard, SecondaryButton, SheetRow, SheetSegmented, SheetToggle,
)

COLOR = "#6a4fd8"          # the violet pair: fill / on
BORDER = "#8a74ec"         #                  border
TITLE = "Game windows"
SUB = "Where the toons open"
ARRANGE_TITLE = "Arrange game windows automatically"
ARRANGE_HELP = ("One toon fills the screen, two share it, and so on."
                " A window you move yourself is left alone.")
MAIN_TITLE = "Main screen"
MAIN_HELP = "Where the first toon goes. With more toons than fit, the next screen takes them."
NOW_TITLE = "Arrange now"
NOW_HELP = "Puts the windows you moved back in the layout, each on the screen it is on."
NOW_BUTTON = "Arrange now"
# Wider than this (long monitor names on Windows), the picker goes under
# the row's text instead of beside it.
WIDE_PICKER_PX = 240

# Four tiles, stroke 2.3 in a 24 box.
_TILES = ('<rect x="3" y="3" width="8" height="8" rx="1.5"/>'
          '<rect x="13" y="3" width="8" height="8" rx="1.5"/>'
          '<rect x="3" y="13" width="8" height="8" rx="1.5"/>'
          '<rect x="13" y="13" width="8" height="8" rx="1.5"/>')


def tiles_icon(size: int = 15, color: str = "#ffffff") -> QIcon:
    from PySide6.QtSvg import QSvgRenderer
    svg = QByteArray((
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none"'
        f' stroke="{color}" stroke-width="2.3" stroke-linejoin="round">{_TILES}</svg>').encode())
    pm = QPixmap(size * 2, size * 2)
    pm.setDevicePixelRatio(2.0)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, True)
    QSvgRenderer(svg).render(p, QRectF(0, 0, size, size))
    p.end()
    return QIcon(pm)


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
    card below and the toon Settings sheet's Games page share it.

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


class GameWindowsCard(GameWindowsLogic, GroupCard):
    def __init__(self, arranger, settings_manager, is_dark: bool = True, parent=None) -> None:
        super().__init__(COLOR, TITLE, tiles_icon(15), meta=SUB, is_dark=is_dark,
                         parent=parent)
        self.setObjectName("game_windows_card")
        self._arranger = arranger
        self._sm = settings_manager
        self._screens: list = []

        self.arrange_row = SheetRow(ARRANGE_TITLE, ARRANGE_HELP, is_dark=is_dark)
        self.arrange_toggle = SheetToggle(self._enabled(), COLOR, is_dark=is_dark)
        self.arrange_toggle.set_accent(COLOR, BORDER)
        self.arrange_toggle.setAccessibleName(ARRANGE_TITLE)
        self.arrange_toggle.toggled.connect(self._set_enabled)
        self.arrange_row.set_control(self.arrange_toggle)
        self.add_row(self.arrange_row)

        self.main_row = SheetRow(MAIN_TITLE, MAIN_HELP, is_dark=is_dark)
        self.main_picker: SheetSegmented | None = None
        self.add_row(self.main_row)

        self.now_row = SheetRow(NOW_TITLE, NOW_HELP, is_dark=is_dark)
        self.now_button = SecondaryButton(NOW_BUTTON, is_dark=is_dark)
        self.now_button.clicked.connect(self._arranger.arrange_now)
        self.now_row.set_control(self.now_button)
        self.add_row(self.now_row)

        self._watch_game_windows()
        self.setVisible(arranger.available())

    # -- the look's part of GameWindowsLogic ------------------------------

    def _show_picker(self, labels, index: int) -> None:
        old = self.main_picker
        picker = SheetSegmented(labels, COLOR, is_dark=self._is_dark)
        wide = picker.sizeHint().width() > WIDE_PICKER_PX
        if wide:                      # under the text, across the row
            picker.deleteLater()
            picker = SheetSegmented(labels, COLOR, is_dark=self._is_dark, stretch=True)
        picker.setAccessibleName(MAIN_TITLE)
        picker.setCurrentIndex(index)
        picker.index_changed.connect(self._pick)
        if wide:
            self.main_row.set_full_width_control(picker)
        else:
            self.main_row.set_control(picker)
        self.main_picker = picker
        if old is not None:
            old.hide()
            old.deleteLater()

    def _set_rows_off(self, off: bool) -> None:
        for row in (self.main_row, self.now_row):
            if row.isEnabled() == off:
                row.set_row_disabled(off)

    # -- look --------------------------------------------------------------

    def apply_theme(self, is_dark: bool) -> None:
        super().apply_theme(is_dark)
        for row in (self.arrange_row, self.main_row, self.now_row):
            row.apply_theme(is_dark)
        self.arrange_toggle.apply_theme(is_dark)
        self.now_button.apply_theme(is_dark)
        if self.main_picker is not None:
            self.main_picker.apply_sheet_theme(is_dark)
