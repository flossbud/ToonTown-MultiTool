"""Screen readers and the toon look: names and descriptions only.

Every kit control paints itself, and Qt describes it to a screen reader with
its own C++ QAccessibleWidget, which reads the widget's accessibleName() and
accessibleDescription(). The kit pushes both (utils/toonkit/a11y.py): a name
from the caller, the row, the control's own label or its tooltip, and a
description that starts with its state in words ("On", "Off", "Selected",
"Pressed", "Busy") and its value ("120 %"). Roles, states as states and
actions are not given: a Python accessibility factory crashed the app (see
tests/test_no_python_accessibility.py). So this file reads only the widget's
own name and description, never a QAccessibleInterface.

The first half pins those per widget, and that they follow a change. The
second walks every toon surface of the real window and fails on any control
a player can work that has no name, or that Tab cannot reach without a reason
written down here.

Construction checks: offscreen; one test turns Qt's accessibility on.
"""

import os

os.environ.setdefault("TTMT_NO_VENV_REEXEC", "1")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, Qt
from PySide6.QtGui import QAccessible
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (QAbstractButton, QAbstractSlider, QApplication, QComboBox,
                               QLineEdit, QScrollBar, QWidget)

from tests.test_launchpad_accounts import add, stage  # noqa: F401
from tests.test_launchpad_window import _dispose, isolated  # noqa: F401
from utils import toonkit as tk


def name(widget) -> str:
    return widget.accessibleName()


def told(widget) -> str:
    return widget.accessibleDescription()


@pytest.fixture
def made(qapp):
    """Widgets built by a test, shown (a screen reader meets only shown ones),
    deleted after it."""
    widgets = []

    def keep(widget):
        widgets.append(widget)
        widget.show()
        QApplication.processEvents()
        return widget
    yield keep
    for widget in widgets:
        widget.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)


# ── one widget at a time ───────────────────────────────────────────────────

def test_a_key_is_named_by_its_label(made):
    key = made(tk.SoftKey("Play"))
    assert name(key) == "Play" and told(key) == ""
    key.setEnabled(False)
    QApplication.processEvents()
    assert name(key) == "Play"


def test_a_key_pressed_in_or_busy_says_so(made):
    key = made(tk.IconKey("pencil", tooltip="Edit bindings"))
    # Empty would let Qt fall back to the tooltip's HTML wrapper.
    assert name(key) == "Edit bindings" and told(key) == "Edit bindings"
    key.set_on(True)
    assert told(key) == "Pressed"
    key.set_on(False)
    assert told(key) == "Edit bindings"
    play = made(tk.SoftKey("Launching…", tone="play", size="play"))
    play.set_busy(True)
    assert told(play) == "Busy"
    play.set_busy(False)
    assert told(play) == ""


def test_an_icon_key_is_named_by_its_tooltip_and_follows_it(made):
    trash = made(tk.IconKey("trash", tooltip="Remove account"))
    late = made(tk.IconKey("x"))
    late.setToolTip("Close")
    QApplication.processEvents()
    assert name(trash) == "Remove account" and name(late) == "Close"
    trash.setToolTip("Remove Flossbud")
    QApplication.processEvents()
    assert name(trash) == "Remove Flossbud"


def test_a_name_the_caller_gave_is_never_replaced(made):
    key = made(tk.IconKey("trash", tooltip="Remove"))
    key.setAccessibleName("Remove Hiro")
    key.setToolTip("Remove this account")
    key.update()
    QApplication.processEvents()
    assert name(key) == "Remove Hiro"
    assert told(key) == "Remove this account"      # the tooltip says more: described


def test_tooltip_fallback_does_not_replace_a_state_or_a_rows_description(made):
    from utils.widget_text import set_tooltip
    key = made(tk.IconKey("trash", tooltip="Tom & Jerry"))
    key.set_on(True)
    set_tooltip(key, "One <two>")
    assert told(key) == "Pressed"
    key.set_on(False)
    assert name(key) == told(key) == "One <two>"
    row = tk.Row("Remove", "Remove this account.")
    row.add_control(key)
    made(row)
    assert told(key) == "Remove this account."


def test_a_tag_key_says_on_or_off(made):
    tag = made(tk.TagKey("[Input]", "#ff0000", label="Input"))
    assert name(tag) == "Input" and told(tag) == "Off"
    tag.click()
    assert told(tag) == "On"


def test_a_switch_says_on_or_off_and_its_row_says_why(made):
    row = tk.Row("Keep-Alive", "Presses a key on idle toons.")
    switch = tk.Switch(False)
    row.set_control(switch)
    made(row)
    assert name(switch) == "Keep-Alive"
    assert told(switch) == "Off. Presses a key on idle toons."
    switch.setChecked(True)
    assert told(switch) == "On. Presses a key on idle toons."
    switch.set_guard(lambda wanted: False)           # "Keep-Alive?" answered Cancel
    switch.toggle()
    assert switch.isChecked() and told(switch).startswith("On.")


def test_segmented_options_say_which_is_selected(made):
    seg = made(tk.Segmented(["System", "Light", "Dark"], 1))
    keys = seg.keys()
    assert [name(k) for k in keys] == ["System", "Light", "Dark"]
    assert [told(k) for k in keys] == ["", "Selected", ""]
    seg.setCurrentIndex(2)
    assert [told(k) for k in keys] == ["", "", "Selected"]


def test_an_option_picker_says_its_options_and_their_words(made):
    picker = made(tk.OptionPicker([("a", "Steam", "Steam's own runtime"),
                                   ("b", "Proton", "A version you pick")], "b"))
    first, second = picker.keys()
    assert name(first) == "Steam" and told(first) == "Steam's own runtime"
    assert told(second) == "Selected. A version you pick"


def test_sheet_tabs_say_which_is_selected(made):
    frame = tk.SheetFrame("Settings")
    frame.set_tabs([tk.Tab("features", "Features"), tk.Tab("app", "App")])
    made(frame)
    first, second = (frame.tabs.key_widget(k) for k in ("features", "app"))
    assert name(frame) == "Settings"
    assert name(first) == "Features" and told(first) == "Selected" and told(second) == ""
    frame.tabs.set_current("app")
    assert told(second) == "Selected" and told(first) == ""


def test_a_slider_says_its_value_and_a_meter_its_progress(made):
    slider = tk.Slider(120, 50, 200, step=5, suffix=" %")
    slider.setAccessibleName("Zoom")
    made(slider)
    meter = made(tk.Meter("Downloading", "20 %", 0.2))
    assert name(slider) == "Zoom" and told(slider) == "120 %"
    slider.setFocus()
    slider._move_to(125)
    assert told(slider) == "125 %"
    assert told(meter) == "20 %" and name(meter)


def test_a_drop_key_keeps_its_label_as_the_name_and_says_the_item(made):
    drop = made(tk.DropKey())
    drop.setAccessibleName("Other toons")
    drop.addItem("Flossbud")
    drop.addItem("Lil Dumpling")
    drop.setCurrentIndex(1)
    assert name(drop) == "Other toons"                 # the item is in the description
    assert told(drop) == "Lil Dumpling"
    menu = made(drop.menu())
    assert name(menu) == "Other toons"
    assert told(menu) == "Lil Dumpling, 2 of 2"


def test_a_row_names_the_control_it_holds_and_keeps_a_named_one(made):
    row = tk.Row("Keep-Alive", "Presses a key on idle toons.")
    switch = tk.Switch()
    row.set_control(switch)
    made(row)
    assert name(switch) == "Keep-Alive"
    row.set_title("Keep alive")
    row.set_description("Off by default.")
    assert name(switch) == "Keep alive"
    assert told(switch) == "Off. Off by default."
    other = tk.Row("Updates")
    key = tk.SoftKey("Check now")
    other.add_control(key)
    made(other)
    assert name(key) == "Check now"


def test_a_key_cap_keeps_up_with_its_key(made):
    cap = made(tk.KeyCap("W", "Forward"))
    assert name(cap) == "Forward: W"
    cap.set_text("I")
    assert name(cap) == "Forward: I"


def test_a_bind_key_says_its_binding_and_that_it_listens(made):
    key = made(tk.BindKey("Jump", "Space"))
    assert told(key) == "Space"
    key.set_listening(True)
    assert name(key) == "Jump: press a key" and told(key).startswith("Busy")


def test_text_pieces_are_named_by_their_text(made):
    note = made(tk.Note("Saved as you type."))
    head = made(tk.SectionHead("Toontown Rewritten"))
    plate = made(tk.Plate("Features"))
    assert name(note) == "Saved as you type."
    assert name(head) == "Toontown Rewritten" and name(plate) == "Features"


def test_a_toast_and_a_popup_say_their_words(made):
    parent = made(QWidget())
    toast = tk.Toast.show_in(parent, "Hover hints are off.")
    QApplication.processEvents()
    assert told(toast) == "Hover hints are off."
    card = made(tk.PopupCard("Remove this account?", "The saved login is forgotten too.",
                             [tk.PopupKey("Cancel", "", default=True)]))
    assert name(card) == "Remove this account?"
    assert told(card).startswith("The saved login")


def test_the_words_change_while_a_reader_listens(made, qapp):
    """With Qt's accessibility on, every change goes out as Qt's own name or
    description change, without an error, and the words follow."""
    switch = made(tk.Switch())
    key = made(tk.SoftKey("Dark"))
    slider = made(tk.Slider(50))
    drop = made(tk.DropKey())
    parent = made(QWidget())
    QAccessible.setActive(True)
    try:
        switch.setChecked(True)
        key.a11y_role = tk.a11y.Role.RadioButton
        key.set_on(True)
        key.set_busy(True)
        slider._move_to(60)
        drop.addItem("One")
        drop.addItem("Two")
        drop.setCurrentIndex(1)
        tk.Toast.show_in(parent, "Saved.")
        QApplication.processEvents()
    finally:
        QAccessible.setActive(False)
    assert told(switch) == "On" and told(key) == "Selected. Busy"
    assert told(slider) == "60 %" and told(drop) == "Two"


# ── every toon surface of the real window ──────────────────────────────────

def _controllable(widget) -> bool:
    """A widget a player can work: by Tab, or by a click."""
    w = widget
    while w is not None and not w.isWindow():
        if w.testAttribute(Qt.WA_TransparentForMouseEvents) and not (
                widget.focusPolicy() & Qt.TabFocus):
            return False                    # it, or a parent, lets the pointer through
        w = w.parentWidget()
    if isinstance(widget, (QAbstractButton, QLineEdit, QAbstractSlider, QComboBox)):
        return True
    if widget.focusPolicy() & Qt.TabFocus:
        return True
    if hasattr(type(widget), "clicked"):
        return True
    return widget.testAttribute(Qt.WA_SetCursor) and widget.cursor().shape() in (
        Qt.PointingHandCursor, Qt.OpenHandCursor)


# Off the Tab order on purpose, each with its keyboard way written down.
def _pointer_only(widget) -> str:
    from utils.toonkit.sheet import _Scrim
    from utils.widgets.window_chrome import _TrafficDot
    if isinstance(widget, tk.Grip):
        return "the row's Alt + Up / Down moves it"
    if isinstance(widget, _Scrim):
        return "Esc and the sheet's close key"
    if isinstance(widget, _TrafficDot):
        return "the desktop's own window keys"
    return ""


def audit(win, where: str) -> list[str]:
    QApplication.processEvents()
    problems = []
    for w in win.findChildren(QWidget):
        if not w.isVisible() or w.width() <= 0 or not _controllable(w):
            continue
        if isinstance(w, QScrollBar):
            continue                        # Qt's own, with its own description
        what = f"{where}: {type(w).__module__}.{type(w).__qualname__}"
        if not w.accessibleName().strip():
            problems.append(f"{what} has no name (tooltip {w.toolTip()!r})")
        if w.isEnabled() and not (w.focusPolicy() & Qt.TabFocus) and not _pointer_only(w):
            problems.append(f"{what} ({w.accessibleName()!r}) is not reachable by Tab")
    return problems


def test_every_control_on_every_toon_surface_has_a_name_and_a_tab_stop(stage, qapp):
    win, tab = stage, stage.launch_tab
    first = add(win, "ttr", "demouser27")
    second = add(win, "ttr", "samplealt")
    tab._recent_toons.record(first, "Hector Pepperoni", "ttr", dna="bb")
    tab._render_current_view("ttr")
    problems = audit(win, "launcher")
    shelf = tab.grandstand.shelf
    shelf.card_for(first).click()
    problems += audit(win, "launcher, a card picked")

    win.open_sheet("accounts")
    problems += audit(win, "accounts")
    win.accounts_sheet.row(second).gear.click()
    problems += audit(win, "accounts, sign-in editor")
    win.accounts_sheet.close_editor(force=True)
    win.accounts_sheet.lists["ttr"].add_key.click()
    problems += audit(win, "accounts, new account")
    win.open_sheet(None)

    tab._open_appearance_sheet("ttr", first)
    problems += audit(win, "appearance")
    win.appearance_sheet.well_pc.click()                # the pattern colour's palette
    problems += audit(win, "appearance, a palette open")
    win.open_sheet(None)

    win.open_sheet("keysets")
    keysets = win._sheets["keysets"]
    keysets.game_page().add_key.click()
    QApplication.processEvents()
    keysets.rows()[1].edit_key.click()
    problems += audit(win, "keysets, editor open")
    win.open_sheet(None)

    win.open_sheet("settings")
    settings = win.settings_sheet
    for key in settings.tabs.keys():
        settings.set_tab(key)
        problems += audit(win, f"settings, {key}")
    win.open_sheet(None)

    card = tk.PopupCard("Remove this account?", "The saved login is forgotten too.",
                        [tk.PopupKey("Cancel", "", default=True),
                         tk.PopupKey("Remove", "ok", "danger")])
    assert win.toon_popup_host.open(card)
    problems += audit(win, "popup")
    win.toon_popup_host.abort()

    assert not problems, "\n".join(problems)


def test_names_follow_a_renumbered_row_and_a_rebound_key(stage, qapp):
    """A name that carries a number or a binding changes with it."""
    win = stage
    first = add(win, "ttr", "demouser27")
    second = add(win, "ttr", "samplealt")
    win.open_sheet("accounts")
    sheet = win.accounts_sheet
    row = sheet.row(second)
    QApplication.processEvents()
    assert name(row).endswith("launches number 2")
    row.setFocus()
    QTest.keyClick(row, Qt.Key_Up, Qt.AltModifier)
    QApplication.processEvents()
    assert name(sheet.row(second)).endswith("launches number 1")
    assert name(sheet.row(first)).endswith("launches number 2")
    win.open_sheet(None)

    win.open_sheet("keysets")
    keysets = win._sheets["keysets"]
    page = keysets.game_page()
    page.add_key.click()
    QApplication.processEvents()
    set2 = keysets.rows()[1].set_id
    assert name(page.row(set2)).startswith("Keyset 2")
    if keysets._open[keysets._game] != set2:     # a new keyset opens its editor
        page.row(set2).edit_key.click()
    for _ in range(100):                    # the editor opens with a motion
        QTest.qWait(10)
        board = keysets.board()
        if board is not None and board.keys["forward"].isVisible():
            break
    bind = keysets.board().keys["forward"]
    label = name(bind).split(":")[0]
    bind.click()
    QApplication.processEvents()
    assert name(bind) == f"{label}: press a key" and told(bind).startswith("Busy")
    QTest.keyClick(bind, Qt.Key_K)
    QApplication.processEvents()
    bind = keysets.board().keys["forward"]          # the board is rebuilt
    assert name(bind).startswith(f"{label}: K") and told(bind).startswith("K")
    win.open_sheet(None)
