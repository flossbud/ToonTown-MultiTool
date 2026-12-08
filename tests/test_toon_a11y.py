"""Screen readers and the toon look.

Every kit control paints itself, so what a screen reader hears comes from
utils/toonkit/a11y.py: a role, its state (checked, selected, busy), a value,
a name, and a Press or Toggle action. The first half pins those per widget;
the second walks every toon surface of the real window and fails on any
control a player can work that has no name or no role, or that Tab cannot
reach without a reason written down here.

Construction checks: offscreen, no screen reader listening (one test turns
Qt's accessibility on to run the change notices).
"""

import os

os.environ.setdefault("TTMT_NO_VENV_REEXEC", "1")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, Qt
from PySide6.QtGui import QAccessible
from PySide6.QtGui import QAccessibleActionInterface as Act
from PySide6.QtWidgets import (QAbstractButton, QAbstractSlider, QApplication, QComboBox,
                               QLineEdit, QScrollBar, QWidget)

from tests.test_launchpad_accounts import add, stage  # noqa: F401
from tests.test_launchpad_window import _dispose, isolated  # noqa: F401
from utils import toonkit as tk

R = QAccessible.Role


def face(widget):
    return QAccessible.queryAccessibleInterface(widget)


def name(widget) -> str:
    return face(widget).text(QAccessible.Name)


def actions(widget) -> list:
    return list(face(widget).actionInterface().actionNames())


@pytest.fixture
def made(qapp):
    """Widgets built by a test, deleted after it."""
    widgets = []
    yield widgets.append
    for widget in widgets:
        widget.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)


# ── one widget at a time ───────────────────────────────────────────────────

def test_a_key_is_a_button_a_screen_reader_can_press(made):
    key = tk.SoftKey("Play")
    made(key)
    pressed = []
    key.clicked.connect(lambda: pressed.append(1))
    assert face(key).role() == R.Button and name(key) == "Play"
    face(key).actionInterface().doAction(Act.pressAction())
    assert pressed == [1]
    key.setEnabled(False)
    assert Act.pressAction() not in actions(key)
    assert face(key).state().disabled


def test_a_key_pressed_in_or_busy_says_so(made):
    key = tk.IconKey("pencil", tooltip="Edit bindings")
    made(key)
    assert not face(key).state().pressed
    key.set_on(True)
    assert face(key).state().pressed and not face(key).state().checkable
    play = tk.SoftKey("Launching…", tone="play", size="play")
    made(play)
    play.set_busy(True)
    assert face(play).state().busy


def test_an_icon_key_is_named_by_its_tooltip(made):
    trash = tk.IconKey("trash", tooltip="Remove account")
    late = tk.IconKey("x")
    late.setToolTip("Close")
    for w in (trash, late):
        made(w)
    assert name(trash) == "Remove account" and name(late) == "Close"


def test_a_tag_key_is_a_toggle_named_by_what_it_shows(made):
    tag = tk.TagKey("[Input]", "#ff0000", label="Input")
    made(tag)
    assert name(tag) == "Input"
    assert face(tag).state().checkable and not face(tag).state().checked
    tag.click()
    assert face(tag).state().checked


def test_a_switch_is_a_check_box_that_toggles_through_its_guard(made):
    switch = tk.Switch(False)
    made(switch)
    assert face(switch).role() == R.CheckBox
    assert face(switch).state().checkable and not face(switch).state().checked
    assert actions(switch)[0] == Act.toggleAction()
    face(switch).actionInterface().doAction(Act.toggleAction())
    assert switch.isChecked() and face(switch).state().checked
    switch.set_guard(lambda wanted: False)           # "Keep-Alive?" answered Cancel
    face(switch).actionInterface().doAction(Act.toggleAction())
    assert switch.isChecked()


def test_segmented_options_are_radio_buttons_in_a_group(made):
    seg = tk.Segmented(["System", "Light", "Dark"], 1)
    made(seg)
    assert face(seg).role() == R.Grouping
    keys = seg.keys()
    assert [face(k).role() for k in keys] == [R.RadioButton] * 3
    assert [face(k).state().checked for k in keys] == [False, True, False]
    seg.setCurrentIndex(2)
    assert [face(k).state().checked for k in keys] == [False, False, True]


def test_an_option_picker_says_its_options_and_their_words(made):
    picker = tk.OptionPicker([("a", "Steam", "Steam's own runtime"),
                              ("b", "Proton", "A version you pick")], "b")
    made(picker)
    first, second = picker.keys()
    assert face(first).role() == R.RadioButton
    assert face(first).text(QAccessible.Description) == "Steam's own runtime"
    assert [face(first).state().checked, face(second).state().checked] == [False, True]


def test_sheet_tabs_say_which_is_selected(made):
    frame = tk.SheetFrame("Settings")
    made(frame)
    frame.set_tabs([tk.Tab("features", "Features"), tk.Tab("app", "App")])
    first, second = (frame.tabs.key_widget(k) for k in ("features", "app"))
    assert face(frame).role() == R.Dialog and name(frame) == "Settings"
    assert face(frame.tabs).role() == R.PageTabList
    assert face(first).role() == R.PageTab and name(first) == "Features"
    assert face(first).state().selected and not face(second).state().selected
    frame.tabs.set_current("app")
    assert face(second).state().selected and not face(first).state().selected
    face(first).actionInterface().doAction(Act.pressAction())
    assert frame.tabs.current() == "features"


def test_a_slider_says_its_value_and_a_meter_its_progress(made):
    slider = tk.Slider(120, 50, 200, step=5, suffix=" %")
    slider.setAccessibleName("Zoom")
    meter = tk.Meter("Downloading", "20 %", 0.2)
    for w in (slider, meter):
        made(w)
    assert face(slider).role() == R.Slider and name(slider) == "Zoom"
    assert face(slider).text(QAccessible.Value) == "120 %"
    slider.setFocus()
    slider._move_to(125)
    assert face(slider).text(QAccessible.Value) == "125 %"
    assert face(meter).role() == R.ProgressBar
    assert face(meter).text(QAccessible.Value) == "20 %"


def test_a_drop_key_is_a_combo_box_named_by_its_label(made):
    drop = tk.DropKey()
    made(drop)
    drop.setAccessibleName("Other toons")
    drop.addItem("Flossbud")
    drop.addItem("Lil Dumpling")
    drop.setCurrentIndex(1)
    assert face(drop).role() == R.ComboBox and face(drop).state().hasPopup
    assert name(drop) == "Other toons"                 # the item is the value, not the name
    assert face(drop).text(QAccessible.Value) == "Lil Dumpling"
    menu = drop.menu()
    made(menu)
    assert face(menu).role() == R.List and name(menu) == "Other toons"
    assert face(menu).text(QAccessible.Value) == "Lil Dumpling, 2 of 2"


def test_a_row_names_the_control_it_holds_and_keeps_a_named_one(made):
    row = tk.Row("Keep-Alive", "Presses a key on idle toons.")
    switch = tk.Switch()
    row.set_control(switch)
    made(row)
    assert name(switch) == "Keep-Alive"
    assert face(switch).text(QAccessible.Description) == "Presses a key on idle toons."
    row.set_title("Keep alive")
    row.set_description("Off by default.")
    assert name(switch) == "Keep alive"
    assert face(switch).text(QAccessible.Description) == "Off by default."
    other = tk.Row("Updates")
    key = tk.SoftKey("Check now")
    other.add_control(key)
    made(other)
    assert name(key) == "Check now"


def test_a_key_cap_reads_as_text_and_keeps_up_with_its_key(made):
    cap = tk.KeyCap("W", "Forward")
    made(cap)
    assert face(cap).role() == R.StaticText and name(cap) == "Forward: W"
    cap.set_text("I")
    assert name(cap) == "Forward: I"


def test_a_bind_key_is_a_button_busy_while_it_listens(made):
    key = tk.BindKey("Jump", "Space")
    made(key)
    assert face(key).role() == R.Button and face(key).text(QAccessible.Value) == "Space"
    key.set_listening(True)
    assert face(key).state().busy and name(key) == "Jump: press a key"


def test_decoration_and_text_are_not_controls(made):
    for w, role in ((tk.NumKey(2), R.StaticText), (tk.Plate("Features"), R.Heading),
                    (tk.Sticker(), R.Graphic), (tk.Note("Saved as you type."), R.StaticText),
                    (tk.SectionHead("Toontown Rewritten"), R.Heading),
                    (tk.Grip(True, "Drag to renumber"), R.Grip)):
        made(w)
        assert face(w).role() == role
    note = tk.Note("Saved as you type.")
    made(note)
    assert name(note) == "Saved as you type."


def test_a_toast_is_an_alert_and_a_popup_a_modal_dialog(made, qapp):
    parent = QWidget()
    made(parent)
    toast = tk.Toast.show_in(parent, "Hover hints are off.")
    assert face(toast).role() == R.AlertMessage
    assert face(toast).text(QAccessible.Description) == "Hover hints are off."
    card = tk.PopupCard("Remove this account?", "The saved login is forgotten too.",
                        [tk.PopupKey("Cancel", "", default=True)])
    risk = tk.PopupCard("Turn on Keep-Alive?", "Against the rules.",
                        [tk.PopupKey("Cancel", "")], tone="danger")
    for w in (card, risk):
        made(w)
    assert face(card).role() == R.Dialog and face(card).state().modal
    assert name(card) == "Remove this account?"
    assert face(card).text(QAccessible.Description).startswith("The saved login")
    assert face(risk).role() == R.AlertMessage


def test_the_change_notices_run_while_a_reader_listens(made, qapp):
    """Nothing is sent while no screen reader listens (every other test);
    with one, each change goes out as Qt's own event without an error."""
    switch, key = tk.Switch(), tk.SoftKey("Dark")
    slider = tk.Slider(50)
    drop = tk.DropKey()
    parent = QWidget()
    for w in (switch, key, slider, drop, parent):
        made(w)
    QAccessible.setActive(True)
    try:
        switch.setChecked(True)
        key.a11y_role = R.RadioButton
        key.set_on(True)
        key.set_busy(True)
        slider._move_to(60)
        drop.addItem("One")
        drop.addItem("Two")
        drop.setCurrentIndex(1)
        tk.Toast.show_in(parent, "Saved.")
    finally:
        QAccessible.setActive(False)
    assert face(switch).state().checked and face(key).state().checked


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


def _ours(widget) -> bool:
    module = type(widget).__module__
    return module.startswith(("utils.toonkit", "utils.widgets.launchpad",
                              "utils.widgets.grandstand.toon")) \
        or module.endswith("launchpad_window")


def audit(win, where: str) -> list[str]:
    QApplication.processEvents()
    problems = []
    for w in win.findChildren(QWidget):
        if not w.isVisible() or w.width() <= 0 or not _controllable(w):
            continue
        if isinstance(w, QScrollBar):
            continue                        # Qt's own, with a real value interface
        what = f"{where}: {type(w).__module__}.{type(w).__qualname__}"
        iface = face(w)
        if not iface.text(QAccessible.Name).strip():
            problems.append(f"{what} has no name (tooltip {w.toolTip()!r})")
        if _ours(w) and iface.role() == R.Client:
            problems.append(f"{what} ({iface.text(QAccessible.Name)!r}) has no role")
        if w.isEnabled() and not (w.focusPolicy() & Qt.TabFocus) and not _pointer_only(w):
            problems.append(f"{what} ({iface.text(QAccessible.Name)!r}) is not reachable by Tab")
    return problems


def test_every_control_on_every_toon_surface_has_a_name_a_role_and_a_tab_stop(stage, qapp):
    win, tab = stage, stage.launch_tab
    first = add(win, "ttr", "flossbud27")
    second = add(win, "ttr", "hirofloss")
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
