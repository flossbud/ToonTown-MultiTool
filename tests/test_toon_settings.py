"""The Settings sheet in the toon look: its tabs, the Features page built from
the kit on the shared Settings rows, and the interim pages."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QImage, QKeyEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QWidget

import utils.motion as app_motion
from tests import settings_fakes as fakes
from utils import settings_keys as sk
from utils import toonkit as tk
from utils.widgets.launchpad import settings_toon as st
from utils.widgets.launchpad.settings_toon import ChordKey, ToonSettingsSheet
from utils.widgets.logs_console.model import LogLineModel
from utils.widgets.logs_console.records import make_line

_Settings = fakes.FakeSettings
quiet = fakes.quiet                  # the fixture: no game installs, reduced motion
panels = fakes.panels                # the fixture: a FakeWebPanels maker
_Arranger = fakes.Arranger
DP4, DP5 = fakes.DP4, fakes.DP5


class _LogsCard:
    """What the window hands the sheet as `logs_widget`: the logger's card,
    of which the sheet uses the model."""

    def __init__(self):
        self.model = LogLineModel()


def _key(widget, key):
    for kind in (QEvent.KeyPress, QEvent.KeyRelease):
        widget.event(QKeyEvent(kind, key, Qt.NoModifier))


@pytest.fixture(autouse=True)
def _still(qapp, monkeypatch):
    monkeypatch.setattr(app_motion, "_TEST_DURATION_SCALE", 0.0)
    tk.FocusRing.pointer_used()
    yield


def _sheet(sm=None, is_dark=False, **kw):
    return ToonSettingsSheet(sm or _Settings(), is_dark=is_dark, **kw)


def _opened(qapp, sm=None, is_dark=False, **kw):
    """The sheet open in a host, in an 852 x 830 window."""
    win = QWidget()
    win.resize(852, 830)
    win.show()
    host = tk.SheetHost(win, is_dark=is_dark)
    sheet = _sheet(sm, is_dark, **kw)
    host.open(sheet)
    for _ in range(4):
        qapp.processEvents()
    sheet._test_keep = (win, host)
    return sheet


def _row_titles(page):
    out = []
    for w in page.rows.items():
        if isinstance(w, tk.Row):
            out.append(w.title())
        elif isinstance(w, tk.SubRows) and not w.isHidden():
            out.extend("  " + r.title() for r in w.items() if isinstance(r, tk.Row))
    return out


# ── frame and tabs ──────────────────────────────────────────────────────
def test_settings_tabs_with_their_accents(qapp, quiet):
    s = _sheet()
    assert s.title() == "Settings"
    assert s.tabs.keys() == ["features", "hotkeys", "strips", "sites", "games", "app", "advanced",
                             "logs", "about"]
    labels = [s.tabs.key_widget(k).tab.label for k in s.tabs.keys()]
    assert labels == ["Features", "Hotkeys", "Float strips", "Sites", "Games", "App", "Advanced",
                      "Logs", "About"]
    accents = {k: s.tabs.key_widget(k).tab.accent.lower() for k in s.tabs.keys()}
    assert accents == {"features": "#ff9500", "hotkeys": "#5264da", "strips": "#1fb8a6", "sites": "#b03064",
                       "games": "#4a8fe7", "app": "#d4a017", "advanced": "#e05252",
                       "logs": "#8749e0", "about": "#0077ff"}
    logs = s.tabs.key_widget("logs")
    assert logs.tab.small and logs.tab.gap_before and s.tabs.key_widget("about").tab.small
    assert not s.tabs.key_widget("advanced").tab.small
    assert s.current() == "features" and s.tab() == "features"


def test_pages_carry_the_handoff_titles_and_descriptions(qapp, quiet):
    s = _sheet()
    assert {k: (p.title(), p.description()) for k, p in s.pages().items()} == {
        key: (label, description) for key, label, description in st.TABS}
    assert s.pages()["features"].description() == \
        "Extras that run with TTMT. All optional."


def test_tabs_switch_pages_and_report_once(qapp, quiet):
    s = _opened(qapp)
    seen = []
    s.tab_changed.connect(seen.append)
    QTest.mouseClick(s.tabs.key_widget("games"), Qt.LeftButton)
    assert s.tab() == "games" and seen == ["games"]
    assert s.pages()["games"].isVisible() and not s.pages()["features"].isVisible()
    s.set_tab("about")
    s.set_tab("about")
    assert seen == ["games", "about"] and s.tabs.current() == "about"
    s.set_tab("nonsense")
    assert s.tab() == "about"


def test_the_surface_is_named_on_the_look_line(qapp):
    assert "settings" in tk.look.surfaces()
    assert "surfaces=" in tk.look.stamp(False) and "settings" in tk.look.stamp(False)


# ── Features: what is on it ─────────────────────────────────────────────
def test_features_rows_in_order_with_the_handoff_copy(qapp, quiet):
    s = _sheet()
    titles = _row_titles(s.features_page)
    assert titles == [
        "Keep-Alive", "  Action", "  Interval", "Click Sync", "Ghost Cursors",
        "  Ghost cursors can use card controls", "Instant action", "Chat handling"]
    assert s.keep_alive_row().description() == (
        "Presses a key on idle toons so they don't automatically log off. Against TTR "
        "and CC ToS, so it is off by default. Use at your own risk.")
    rows = {w.title(): w for w in s.features_page.rows.items() if isinstance(w, tk.Row)}
    assert rows["Click Sync"].description() == (
        "Mirrors your clicks to your other toons. Works when the windows have matching "
        "proportions.")
    assert rows["Ghost Cursors"].description() == (
        "Shows each toon’s glove cursor on its own window while Click Sync mirrors "
        "your mouse there.")
    assert rows["Chat handling"].description() == "How chat input is forwarded to your toons."
    assert rows["Instant action"].description().startswith("Each toon's bolt button")
    # Sub-options show no description; what the builders say is the tooltip.
    assert s.rows._ka_action_row.description() == ""
    assert s.rows._ghost_control_field.description() == ""
    assert "ghost cursor" in s.rows._ghost_control_field.toolTip()


def test_features_controls_are_kit_widgets_in_their_accents(qapp, quiet):
    s = _sheet()
    r = s.rows
    assert isinstance(r._ka_master_switch, tk.Switch)
    assert r._ka_master_switch.accent().name() == "#ff9500"
    assert r._click_sync_switch.accent().name() == "#b03064"
    assert r._ghost_switch.accent().name() == "#0077ff"
    assert r._ghost_control_field.control_widget.accent().name() == "#0077ff"
    assert s._instant_toggle.accent().name() == "#2ec4c6"
    assert isinstance(r._ka_action_row.control_widget, tk.Segmented)
    assert r._ka_action_row.control_widget.options() == [
        "Jump", "Open / Close Book", "Move Forward"]
    assert isinstance(r._ka_delay_segment, tk.Segmented)
    assert r._ka_delay_segment.options() == [
        "Rapid Fire", "1 sec", "5 sec", "10 sec", "30 sec", "1 min", "3 min", "5 min"]
    assert isinstance(r._chat_handling_tiles, tk.OptionPicker)


def test_interval_takes_a_line_of_its_own_and_action_shares_one(qapp, quiet):
    s = _opened(qapp)
    r = s.rows
    action, interval = r._ka_action_row, r._ka_delay_row
    assert action.control_widget.geometry().right() == action.width() - 1
    seg = r._ka_delay_segment
    assert seg.x() == 0 and seg.width() == interval.width() and seg.y() > 17
    assert len({k.y() for k in seg.keys()}) == 2             # eight keys wrap to two lines


# ── Features: wired to the real settings ────────────────────────────────
def test_keep_alive_on_goes_through_the_one_consent(qapp, quiet, monkeypatch):
    sm = _Settings()
    s = _opened(qapp, sm)
    r = s.rows
    asked = []
    monkeypatch.setattr(r, "_show_keep_alive_warning_dialog",
                        lambda: asked.append(1) or False)
    assert r._ka_action_row.is_row_disabled() and r._ka_delay_row.is_row_disabled()
    QTest.mouseClick(r._ka_master_switch, Qt.LeftButton)     # declined
    assert asked == [1]
    assert not r._ka_master_switch.isChecked()
    assert sk.KEEP_ALIVE_ENABLED not in sm.data
    assert sk.KEEP_ALIVE_CONSENT_ACKNOWLEDGED not in sm.data
    assert r._ka_action_row.is_row_disabled()

    monkeypatch.setattr(r, "_show_keep_alive_warning_dialog",
                        lambda: asked.append(1) or True)
    QTest.mouseClick(r._ka_master_switch, Qt.LeftButton)     # accepted
    assert asked == [1, 1] and r._ka_master_switch.isChecked()
    assert sm.data[sk.KEEP_ALIVE_ENABLED] is True
    assert sm.data[sk.KEEP_ALIVE_CONSENT_ACKNOWLEDGED] is True
    assert not r._ka_action_row.is_row_disabled() and not r._ka_delay_row.is_row_disabled()
    assert r._ka_action_row.control_widget.isEnabled()

    QTest.mouseClick(r._ka_master_switch, Qt.LeftButton)     # off never asks
    assert asked == [1, 1] and sm.data[sk.KEEP_ALIVE_ENABLED] is False
    assert r._ka_delay_row.is_row_disabled()
    QTest.mouseClick(r._ka_master_switch, Qt.LeftButton)     # consent is remembered
    assert asked == [1, 1] and sm.data[sk.KEEP_ALIVE_ENABLED] is True


def test_the_keep_alive_switch_waits_for_the_answer(qapp, quiet, monkeypatch):
    """The switch does not move, and nothing is written, while the warning
    is up: a risky setting is applied only after its popup is confirmed."""
    sm = _Settings()
    s = _opened(qapp, sm)
    r = s.rows
    during = []

    def ask():
        during.append((r._ka_master_switch.isChecked(),
                       sk.KEEP_ALIVE_ENABLED in sm.data,
                       sk.KEEP_ALIVE_CONSENT_ACKNOWLEDGED in sm.data))
        return True
    monkeypatch.setattr(r, "_show_keep_alive_warning_dialog", ask)
    QTest.mouseClick(r._ka_master_switch, Qt.LeftButton)
    assert during == [(False, False, False)]        # asked once, nothing moved yet
    assert r._ka_master_switch.isChecked() and sm.data[sk.KEEP_ALIVE_ENABLED] is True


def test_the_xdotool_pick_waits_for_the_answer(qapp, quiet, monkeypatch):
    import sys
    if sys.platform == "win32":
        pytest.skip("there is no xdotool on Windows")
    sm = _Settings()
    s = _opened(qapp, sm)
    r = s.rows
    seg = r._backend_segment
    seg.setCurrentIndex(0)
    monkeypatch.setattr(r, "_is_gnome_wayland", lambda: True)
    changed = []
    r.input_backend_changed.connect(lambda: changed.append(sm.data.get("input_backend")))
    during, answer = [], [False]

    def ask():
        during.append(seg.currentIndex())
        return answer[0]
    monkeypatch.setattr(r, "_confirm_xdotool", ask)
    seg.keys()[1].click()                           # Keep Xlib
    assert during == [0] and seg.currentIndex() == 0 and changed == []
    answer[0] = True
    seg.keys()[1].click()                           # Switch anyway: asked once
    assert during == [0, 0] and seg.currentIndex() == 1 and changed == ["xdotool"]
    seg.keys()[0].click()                           # back to Xlib never asks
    assert during == [0, 0] and changed == ["xdotool", "xlib"]
    monkeypatch.setattr(r, "_is_gnome_wayland", lambda: False)
    seg.keys()[1].click()                           # elsewhere: no question
    assert during == [0, 0] and changed[-1] == "xdotool"


def test_the_consent_is_the_shared_one(qapp, quiet, monkeypatch):
    """The toon rows do not carry their own dialog: the shared handler asks
    utils.widgets.keep_alive_consent."""
    s = _sheet()
    calls = []
    monkeypatch.setattr("utils.widgets.keep_alive_consent.ask_keep_alive_consent",
                        lambda parent: calls.append(parent) or False)
    assert s.rows._show_keep_alive_warning_dialog() is False
    assert len(calls) == 1
    assert "_show_keep_alive_warning_dialog" not in vars(st.ToonSettingsRows)
    assert "_on_keep_alive_master_toggle" not in vars(st.ToonSettingsRows)


def test_keep_alive_options_write_their_settings(qapp, quiet):
    sm = _Settings({sk.KEEP_ALIVE_ENABLED: True, sk.KEEP_ALIVE_CONSENT_ACKNOWLEDGED: True,
                    "keep_alive_action": "book", "keep_alive_delay": "1 min"})
    s = _opened(qapp, sm)
    r = s.rows
    assert r._ka_master_switch.isChecked() and not r._ka_action_row.is_row_disabled()
    action = r._ka_action_row.control_widget
    assert action.currentIndex() == 1 and r._ka_delay_segment.currentIndex() == 5
    QTest.mouseClick(action.keys()[2], Qt.LeftButton)
    assert sm.data["keep_alive_action"] == "up"
    QTest.mouseClick(r._ka_delay_segment.keys()[0], Qt.LeftButton)
    assert sm.data["keep_alive_delay"] == "Rapid Fire"
    assert r.get_keep_alive_delay_seconds() == 0.25


def test_click_sync_and_ghost_switches(qapp, quiet):
    sm = _Settings()
    s = _opened(qapp, sm)
    r = s.rows
    QTest.mouseClick(r._click_sync_switch, Qt.LeftButton)
    assert sm.data[sk.CLICK_SYNC_ENABLED] is True
    sm.set(sk.CLICK_SYNC_ENABLED, False)                     # the hotkey, say
    assert not r._click_sync_switch.isChecked()
    control = r._ghost_control_field
    assert r._ghost_switch.isChecked() and not control.is_row_disabled()
    QTest.mouseClick(r._ghost_switch, Qt.LeftButton)
    assert sm.data[sk.GHOST_CURSORS_ENABLED] is False
    assert control.is_row_disabled() and not control.control_widget.isEnabled()
    QTest.mouseClick(r._ghost_switch, Qt.LeftButton)
    assert not control.is_row_disabled()
    QTest.mouseClick(control.control_widget, Qt.LeftButton)
    assert sm.data[sk.GHOST_CURSORS_CONTROL_CARDS] is False


def test_instant_action_switch_writes_and_follows(qapp, quiet):
    sm = _Settings()
    s = _opened(qapp, sm)
    toggle = s._instant_toggle
    assert isinstance(toggle, tk.Switch) and toggle.isChecked()
    assert toggle.objectName() == "instant_action_switch"
    QTest.mouseClick(toggle, Qt.LeftButton)
    assert sm.data[sk.INSTANT_ACTION_ENABLED] is False
    sm.set(sk.INSTANT_ACTION_ENABLED, True)                  # the extras chooser, say
    qapp.processEvents()
    assert toggle.isChecked()


def test_chat_handling_picker_writes_the_mode(qapp, quiet):
    sm = _Settings()
    s = _opened(qapp, sm)
    pick = s.rows._chat_handling_tiles
    assert pick.value() == sk.CHAT_HANDLING_MODE_DEFAULT
    assert [(k.title(), k.description()) for k in pick.keys()] == [
        ("Focused toon only", "Chat affects only the toon you are playing"),
        ("All toons", "Mirror chat to every active toon"),
        ("Keyset dynamic", "Mirror to toons on the default keyset"),
        ("Per-toon", "Pick the toons one by one")]
    seen = []
    s.rows.chat_handling_mode_changed.connect(seen.append)
    QTest.mouseClick(pick.keys()[1], Qt.LeftButton)
    assert sm.data[sk.CHAT_HANDLING_MODE] == sk.CHAT_HANDLING_ALL_TOONS
    assert seen == [sk.CHAT_HANDLING_ALL_TOONS]
    assert sm.order.count((sk.CHAT_HANDLING_MODE, sk.CHAT_HANDLING_ALL_TOONS)) == 1


def test_building_the_sheet_writes_nothing(qapp, quiet):
    sm = _Settings()
    _sheet(sm)
    assert sm.order == []


# ── Hotkeys ───────────────────────────────────────────────────
def test_hotkeys_list_the_launchpad_actions_by_scope(qapp, quiet):
    from utils.widgets.launchpad import hotkeys
    s = _opened(qapp)
    r = s.rows
    actions = hotkeys.actions()
    assert set(r._hotkey_rows) == {a.id for a in actions}
    assert all(isinstance(b, ChordKey) for b in r._hotkey_rows.values())
    s.set_tab("hotkeys")
    assert all(b.isVisibleTo(s.pages()["hotkeys"]) for b in r._hotkey_rows.values())
    assert {a.category for a in actions} == set(r._hotkey_groups)
    assert all(isinstance(c, tk.DropKey) for c in r._hotkey_slot_combos.values())


def test_hotkeys_leave_out_scaling_and_name_the_strips_toggle(qapp, quiet):
    s = _sheet()
    assert "overlay.scale_up" not in s.rows._hotkey_rows
    titles = [r.title() for r in s.pages()["hotkeys"].findChildren(tk.Row)]
    assert "Hide / show strips" in titles
    assert not any("Scale cluster" in t for t in titles)
    assert not any(t.startswith("Float UI") for t in titles)


def test_a_chord_a_hidden_action_holds_is_free(qapp, quiet, monkeypatch):
    """A chord a hidden scale action still holds is free on the launchpad:
    no prompt, no lookup of a row that is not there."""
    from PySide6.QtWidgets import QMessageBox
    import utils.widgets.settings_rows as sr
    sm = _Settings({sk.HOTKEY_BINDINGS: {"overlay.scale_up": "ctrl+alt+u"}})
    s = _sheet(sm)
    asked = []
    monkeypatch.setattr(sr.QMessageBox, "question",
                        staticmethod(lambda *a, **k: asked.append(a) or QMessageBox.Yes))
    s.rows._on_hotkey_chord("service.toggle", "ctrl+alt+u")
    assert asked == []
    assert sm.data[sk.HOTKEY_BINDINGS]["service.toggle"] == "ctrl+alt+u"


def test_a_chord_conflict_names_the_launchpads_label(qapp, quiet, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    import utils.widgets.settings_rows as sr
    sm = _Settings({sk.HOTKEY_BINDINGS: {"overlay.toggle_cards": "ctrl+alt+h"}})
    s = _sheet(sm)
    texts = []
    monkeypatch.setattr(sr.QMessageBox, "question",
                        staticmethod(lambda p, t, text, *a, **k:
                                     texts.append(text) or QMessageBox.No))
    s.rows._on_hotkey_chord("service.toggle", "ctrl+alt+h")
    assert texts and "Hide / show strips" in texts[0]


def test_hotkey_slot_pickers_fill_from_the_accounts(qapp, quiet):
    sm = _Settings({sk.HOTKEY_LAUNCH_SLOTS: {"2": "acct-b"}})
    s = _opened(qapp, sm)
    r = s.rows
    r.set_hotkey_accounts_provider(lambda: [("acct-a", "ttr", "Flossbud"),
                                            ("acct-b", "cc", "Second")])
    one, two = r._hotkey_slot_combos["1"], r._hotkey_slot_combos["2"]
    assert [one.itemText(i) for i in range(one.count())] == [
        "Choose account", "Flossbud (TTR)", "Second (CC)"]
    assert one.currentData() is None and two.currentData() == "acct-b"
    assert sm.order == []                                    # filling writes nothing
    one.setCurrentIndex(1)
    assert sm.data[sk.HOTKEY_LAUNCH_SLOTS] == {"2": "acct-b", "1": "acct-a"}


def test_hotkey_status_leaves_the_shortcut_readable(qapp, quiet):
    s = _opened(qapp)
    r = s.rows
    action_id = next(iter(r._hotkey_rows))
    key = r._hotkey_rows[action_id]
    base = key.text()
    r.set_hotkey_status({action_id: "in use by another app"})
    assert key.text() == base
    assert r._hotkey_lines[action_id].description() == "in use by another app"
    r.set_hotkey_status({})
    assert not r._hotkey_lines[action_id].description()
    assert key.text() == base


def test_chord_key_paints_bound_unbound_and_recording(qapp):
    t = tk.tokens(False)
    key = ChordKey("ctrl+alt+h", lambda _c: None, is_dark=False)
    key.resize(key.sizeHint())
    assert key.sizeHint().height() == 34 + 3 and key.sizeHint().width() >= ChordKey.MIN_W
    img = key.grab().toImage()
    assert img.pixelColor(5, key.height() // 2).name() == t.kbg.name()
    assert img.pixelColor(key.width() // 2, key.height() - 1).name() == t.kbd.name()
    key._capturing = True
    img = key.grab().toImage()
    assert img.pixelColor(5, key.height() // 2).name() == t.sel.name()
    key._capturing = False
    key.apply_theme(True)
    assert key.grab().toImage().pixelColor(5, key.height() // 2).name() == \
        tk.tokens(True).kbg.name()
    assert ChordKey(None, lambda _c: None).text() == "Set shortcut"


# ── the other tabs: every setting is still there ────────────────────────
def test_every_shared_row_is_on_some_page(qapp, quiet):
    """Nothing the shared builders make is lost in the regrouping, except
    the one row the launchpad drops (Start in Float UI)."""
    s = _sheet()
    pages = list(s.pages().values())
    missing = []
    for card_id, sink in s._sinks.items():
        for row in sink.rows:
            ctrl = getattr(row, "control_widget", None)
            if ctrl is not None and ctrl.objectName() == "start_in_float_ui_switch":
                assert not any(p.isAncestorOf(row) for p in pages)
                continue
            if not any(p.isAncestorOf(row) for p in pages):
                missing.append((card_id, getattr(row, "title", lambda: row)()))
    assert missing == []


def test_no_page_holds_a_styled_qt_label_or_button(qapp, quiet, panels):
    """Every page is the kit: no styled Qt label, and no Qt push button but
    the hotkey chord keys."""
    from PySide6.QtWidgets import QLabel, QPushButton
    s = _sheet(web_panels=panels(), arranger=_Arranger([DP4, DP5]),
               logs_widget=_LogsCard())
    for key, page in s.pages().items():
        labels = [w for w in page.findChildren(QLabel) if key != "logs"]
        assert labels == [], key
        buttons = [w for w in page.findChildren(QPushButton) if not isinstance(w, ChordKey)]
        assert buttons == [], key
    assert not hasattr(s, "_parts")


# ── Float strips ────────────────────────────────────────────────────────
def test_strips_rows_in_order(qapp, quiet):
    s = _opened(qapp)
    assert _row_titles(s.pages()["strips"]) == [
        "Strip style", "Strip size", "Strip background", "Reset strips",
        "Hide this window once toons are up", "Tray icon"]      # opacity: only with Solid
    assert s._strip_style.options() == ["Neon", "Flat"]
    assert s._strip_size.options() == ["Small", "Medium", "Large"]
    assert s._hide_toggle.accent().name() == "#1fb8a6"


def test_strip_controls_write_their_settings(qapp, quiet):
    sm = _Settings()
    s = _opened(qapp, sm)
    s.set_tab("strips")
    qapp.processEvents()
    QTest.mouseClick(s._strip_style.keys()[1], Qt.LeftButton)
    assert sm.data[sk.FLOAT_STRIP_STYLE] == sk.FLOAT_STRIP_STYLE_VALUES[1]
    QTest.mouseClick(s._strip_size.keys()[2], Qt.LeftButton)
    assert sm.data[sk.FLOAT_STRIP_SIZE] == sk.FLOAT_STRIP_SIZE_VALUES[2]
    was = s._hide_toggle.isChecked()
    QTest.mouseClick(s._hide_toggle, Qt.LeftButton)
    assert sm.data[sk.HIDE_WINDOW_WHEN_TOONS_UP] is (not was)
    was = s._tray_toggle.isChecked()
    QTest.mouseClick(s._tray_toggle, Qt.LeftButton)
    assert sm.data[sk.TRAY_ICON] is (not was)


def test_a_dragged_strip_size_shows_as_custom_until_a_preset_or_reset(qapp, quiet):
    sm = _Settings()
    s = _opened(qapp, sm)
    s.set_tab("strips")
    sm.set(sk.FLOAT_STRIP_SIZE_CUSTOM, 1.3)                  # dragged on a strip's corner
    qapp.processEvents()
    assert s._strip_size.options() == ["Small", "Medium", "Large", "Custom"]
    assert s._strip_size.currentIndex() == 3
    assert "130" in s._size_row.description()
    QTest.mouseClick(s._reset_strips, Qt.LeftButton)
    assert sm.data[sk.FLOAT_STRIP_PLACES] == {} and sm.data[sk.FLOAT_STRIP_SIZE_CUSTOM] is None
    assert s._strip_size.options() == ["Small", "Medium", "Large"]
    assert s._size_row.description() == s.SIZE_HELP


@pytest.fixture
def screen(monkeypatch):
    """Pins the primary screen's logical height the strip size rule reads."""
    from utils import ui_scale

    def pin(height):
        monkeypatch.setattr(ui_scale, "primary_screen_logical_height",
                            lambda environ=None: height)
    pin(1080)
    return pin


def test_strip_size_shows_the_size_in_use_nobody_chose(qapp, quiet, screen):
    """G3b: on a small screen a stored Medium nobody chose is Small, and the
    row says so; a chosen Medium stays Medium."""
    screen(956)
    s = _opened(qapp, _Settings({sk.FLOAT_STRIP_SIZE: "medium"}))
    assert s._strip_size.currentIndex() == 0                       # Small
    s = _opened(qapp, _Settings({sk.FLOAT_STRIP_SIZE: "medium",
                                 sk.FLOAT_STRIP_SIZE_CHOSEN: True}))
    assert s._strip_size.currentIndex() == 1                       # Medium
    screen(1080)
    s = _opened(qapp, _Settings())
    assert s._strip_size.currentIndex() == 1


def test_picking_a_strip_size_marks_it_chosen(qapp, quiet, screen):
    screen(956)
    sm = _Settings({sk.FLOAT_STRIP_SIZE: "medium"})
    s = _opened(qapp, sm)
    s.set_tab("strips")
    qapp.processEvents()
    assert s._strip_size.currentIndex() == 0
    QTest.mouseClick(s._strip_size.keys()[1], Qt.LeftButton)       # Medium, on purpose
    assert sm.data[sk.FLOAT_STRIP_SIZE] == "medium"
    assert sm.data[sk.FLOAT_STRIP_SIZE_CHOSEN] is True
    assert s._strip_size.currentIndex() == 1
    # The size first, then the mark: between the two the size in use is
    # still the screen's, never the stored one.
    keys = [k for k, _v in sm.order]
    assert keys.index(sk.FLOAT_STRIP_SIZE) < keys.index(sk.FLOAT_STRIP_SIZE_CHOSEN)


def test_the_strip_size_row_follows_another_primary_screen(qapp, quiet, screen):
    screen(956)
    s = _opened(qapp, _Settings())
    assert s._strip_size.currentIndex() == 0
    screen(1440)
    qapp.primaryScreenChanged.emit(qapp.primaryScreen())
    qapp.processEvents()
    assert s._strip_size.currentIndex() == 1


def test_opacity_is_a_sub_option_shown_only_with_a_solid_background(qapp, quiet, monkeypatch):
    from utils.strips import backdrop
    monkeypatch.setattr(backdrop, "available", lambda: ["none", "shadow", "solid"])
    sm = _Settings()
    s = _opened(qapp, sm)
    s.set_tab("strips")
    qapp.processEvents()
    block = s._backdrop_opacity_row
    assert isinstance(block, tk.SubRows) and isinstance(s._backdrop_opacity, tk.Slider)
    assert block.isHidden()
    QTest.mouseClick(s._strip_backdrop.keys()[2], Qt.LeftButton)
    qapp.processEvents()
    assert sm.data[sk.FLOAT_STRIP_BACKDROP] == "solid" and not block.isHidden()
    assert "  Background opacity" in _row_titles(s.pages()["strips"])
    s._backdrop_opacity.value_committed.emit(40)             # let go: written at once
    assert sm.data[sk.FLOAT_STRIP_BACKDROP_OPACITY] == 40
    QTest.mouseClick(s._strip_backdrop.keys()[0], Qt.LeftButton)
    assert block.isHidden()


# ── Sites ───────────────────────────────────────────────────────────────
def test_sites_page_without_a_web_engine_says_so(qapp, quiet):
    s = _sheet()
    page = s.pages()["sites"]
    assert len(page.findChildren(tk.Note)) == 1
    assert _row_titles(page) == [] and s.site_rows == {}


def test_sites_rows_show_the_real_state_and_call_the_controller(qapp, quiet, panels):
    p = panels()
    s = _opened(qapp, web_panels=p)
    s.set_tab("sites")
    qapp.processEvents()
    page = s.pages()["sites"]
    assert _row_titles(page) == ["ToonHQ", "TTR Tracker", "Big Brain Town",
                                 "Load when a game starts", "Close when I click away"]
    assert len(page.findChildren(tk.Note)) == 1
    row = s.site_rows["toonhq"]                              # the fake starts connected
    site, emblem, key, switch = s._site_parts["toonhq"]
    assert row.description().startswith("Connected")
    assert row.description().endswith("· toonhq.org")
    assert key.text() == "Disconnect" and not emblem.is_grey()
    assert switch.accent().name() == "#b03064"
    QTest.mouseClick(key, Qt.LeftButton)
    qapp.processEvents()
    assert not p.site_state("toonhq").connected
    assert row.description() == "Not connected · toonhq.org"
    assert key.text() == "Connect" and emblem.is_grey()
    QTest.mouseClick(switch, Qt.LeftButton)
    assert p.site_state("toonhq").show_on_strips is switch.isChecked()
    QTest.mouseClick(key, Qt.LeftButton)
    qapp.processEvents()
    assert p.site_state("toonhq").connected and key.text() == "Disconnect"
    tracker = s.site_rows["ttrtracker"]                      # and Tracker not
    assert tracker.description() == "Not connected · ttrtracker.com · Toontown Rewritten only"
    assert s._site_parts["ttrtracker"][2].text() == "Connect"
    # Big Brain Town: no sign-in, so no Connect key; its switch is all there is.
    bbt = s.site_rows["bigbraintown"]
    site, emblem, key, switch = s._site_parts["bigbraintown"]
    assert bbt.description() == "Gag calculator · big.brain.town · Toontown Rewritten only"
    assert key is None and not emblem.is_grey()
    assert [b.text() for b in bbt.findChildren(tk.SoftKey)] == []
    assert not switch.isChecked()                            # off until chosen
    QTest.mouseClick(switch, Qt.LeftButton)
    qapp.processEvents()
    assert p.site_state("bigbraintown").show_on_strips
    assert p.strip_sites("ttr")[-1] == "bigbraintown" and "bigbraintown" not in p.strip_sites("cc")
    p.disconnect_site("bigbraintown")                        # nothing happens
    qapp.processEvents()
    assert p.site_state("bigbraintown").connected and not emblem.is_grey()


def test_sites_options_write_and_follow_the_controller(qapp, quiet, panels):
    p = panels()
    s = _opened(qapp, web_panels=p)
    s.set_tab("sites")
    qapp.processEvents()
    was = p.preload()
    QTest.mouseClick(s._preload_toggle, Qt.LeftButton)
    assert p.preload() is (not was)
    p.set_close_on_click_away(not p.close_on_click_away())   # changed elsewhere
    qapp.processEvents()
    assert s._click_away_toggle.isChecked() is p.close_on_click_away()


class _Strips:
    """Strips as (window id, game, session slot, toon name): a Corporate
    Clash toon in slot 0, Toontown Rewritten toons after it."""

    def order(self):
        return [("5", "cc", 0, "Moe"), ("6", "ttr", 1, "Hector"), ("7", "ttr", 2, "")]

    def anchor_rect(self, site_id, strip):
        return None

    def surface(self, strip):
        return None


def test_connect_opens_toon_1s_window_and_the_row_follows_the_site(qapp, quiet, panels):
    from utils.webpanels import state as S
    p = panels(toonhq="ready", ttrtracker="not_connected")
    p.set_strip_host(_Strips())
    s = _opened(qapp, web_panels=p)
    s.set_tab("sites")
    qapp.processEvents()
    key = s._site_parts["ttrtracker"][2]
    QTest.mouseClick(key, Qt.LeftButton)
    # Toon 1 for TTR Tracker: the lowest strip that draws it (not a CC one).
    assert p.state("ttrtracker@1").presentation == S.WINDOW
    assert p.state("ttrtracker@0").presentation == S.BACKGROUND
    assert p.state("ttrtracker@2").presentation == S.BACKGROUND
    p.disconnect_site("ttrtracker")                # elsewhere: the row follows
    qapp.processEvents()
    assert key.text() == "Connect"


def test_a_sites_strip_switch_is_stored_and_follows_the_controller(qapp, quiet, panels):
    sm = _Settings()
    p = panels(sm)
    s = _opened(qapp, web_panels=p)
    s.set_tab("sites")
    qapp.processEvents()
    switch = s._site_parts["toonhq"][3]
    assert switch.isChecked()
    QTest.mouseClick(switch, Qt.LeftButton)
    assert p.strip_sites("ttr") == ("ttrtracker",) and p.strip_sites("cc") == ()
    assert sm.data[sk.WEB_PANELS_SITES]["toonhq"]["show_on_strips"] is False
    p.set_show_on_strips("toonhq", True)                 # changed elsewhere: follows
    qapp.processEvents()
    assert switch.isChecked()


def test_a_sites_status_words():
    from utils.webpanels import state as S
    from utils.webpanels.sites import site
    from utils.widgets.launchpad import integrations as sites_ui
    hq, tracker = site("toonhq"), site("ttrtracker")
    on = S.SiteState(connected=True, account="demouser")
    assert sites_ui.status_text(hq, on) == "Connected as demouser \u00b7 toonhq.org"
    assert sites_ui.status_text(hq, on.with_(account=None)) == "Connected \u00b7 toonhq.org"
    assert sites_ui.status_text(hq, S.SiteState()) == "Not connected \u00b7 toonhq.org"
    assert sites_ui.status_text(tracker, S.SiteState()) == (
        "Not connected \u00b7 ttrtracker.com \u00b7 Toontown Rewritten only")
    bbt = site("bigbraintown")
    for state in (S.SiteState(connected=True), S.SiteState(), on):   # the same in any state
        assert sites_ui.status_text(bbt, state) == (
            "Gag calculator \u00b7 big.brain.town \u00b7 Toontown Rewritten only")
    assert [sites_ui.has_connect(x) for x in (hq, tracker, bbt)] == [True, True, False]


# ── Games ───────────────────────────────────────────────────────────────
def test_games_page_has_each_game_under_its_head(qapp, quiet):
    s = _opened(qapp)
    page = s.pages()["games"]
    heads = page.findChildren(tk.SectionHead)
    assert [h.title() for h in heads] == ["Toontown Rewritten", "Corporate Clash"]
    titles = _row_titles(page)
    assert titles[:3] == ["Install folder", "TTR Companion App", "Strict keyset separation"]
    assert titles.count("Install folder") == 2
    assert "Hide CC launch console" in titles
    assert "External CC log directory (advanced)" in titles
    for row in s._path_rows.values():
        assert [k.text() for k in row.controls()] == ["Browse", "Auto-detect"]
        assert all(isinstance(k, tk.SoftKey) for k in row.controls())
    assert s.rows._ttr_panel is s._sinks["ttr"]              # the shared rows' own card


def test_install_folder_shows_what_the_shared_rows_report(qapp, quiet):
    s = _opened(qapp)
    row = s._path_rows["ttr"]
    assert row.description() == st.NO_FOLDER
    s.rows._refresh_game_path_display("ttr", "/opt/games/ToontownRewritten")
    assert row.description() == "/opt/games/ToontownRewritten"
    assert row._desc_boxed and row._desc_tone == "path_ink"
    s.rows._refresh_game_path_display("ttr", "")             # not found: plain, in red
    assert row.description().startswith("Not found") and not row._desc_boxed
    assert row._desc_tone == "danger_text"
    assert st.plain_text('~/cc  ·  <span style="x">STEAM</span> Corporate   Clash') == \
        "~/cc · STEAM Corporate Clash"


def test_browse_runs_the_shared_handler(qapp, quiet, monkeypatch):
    s = _opened(qapp)
    s.set_tab("games")
    qapp.processEvents()
    asked = []
    monkeypatch.setattr(type(s.rows), "_game_path_browse",
                        lambda self, game: asked.append(game))
    browse = s._path_rows["cc"].controls()[0]
    QTest.mouseClick(browse, Qt.LeftButton)
    assert asked == ["cc"]


def test_three_keys_on_a_row_go_under_its_title(qapp, quiet):
    s = _opened(qapp)
    s.set_tab("games")
    qapp.processEvents()
    row = s.rows._ext_log_field
    keys = row.controls()
    assert [k.text() for k in keys] == ["Browse", "Clear", "Detect"]
    assert all(k.y() > 30 for k in keys) and keys[0].x() == 0     # a line of their own
    assert keys[-1].geometry().right() < row.width()
    assert row.height() == row.height_for(row.width())


def test_game_windows_section_only_with_an_arranging_backend(qapp, quiet):
    assert _sheet().pages()["games"].findChildren(tk.SectionHead)[0].title() == \
        "Toontown Rewritten"
    off = _sheet(arranger=_Arranger([DP4], available=False))
    assert "Arrange game windows automatically" not in _row_titles(off.pages()["games"])
    sm = _Settings()
    arr = _Arranger([DP4, DP5])
    s = _opened(qapp, sm, arranger=arr)
    s.set_tab("games")
    qapp.processEvents()
    page = s.pages()["games"]
    assert [h.title() for h in page.findChildren(tk.SectionHead)][0] == "Game windows"
    assert _row_titles(page)[:3] == ["Arrange game windows automatically", "  Main screen",
                                     "  Arrange now"]
    assert s.main_picker.options() == ["DP-4", "DP-5"]
    QTest.mouseClick(s.main_picker.keys()[1], Qt.LeftButton)
    assert sm.data[sk.ARRANGE_MAIN_SCREEN] == "DP-5"
    QTest.mouseClick(s.now_button, Qt.LeftButton)
    assert arr.now == 1
    on = s.arrange_toggle.isChecked()
    QTest.mouseClick(s.arrange_toggle, Qt.LeftButton)
    assert sm.data[sk.ARRANGE_WINDOWS] is (not on)
    assert s.main_row.is_row_disabled() is on and s.now_row.is_row_disabled() is on
    arr._screens = [DP4]
    arr.screens_changed.emit([DP4])                          # one screen: no picker row
    assert s.main_row.isHidden()


def _games(qapp, sm=None, arranger=None):
    s = _opened(qapp, sm, arranger=arranger or _Arranger([DP4, DP5]))
    s.set_tab("games")
    qapp.processEvents()
    return s


def test_main_screen_starts_on_the_chosen_screen_else_the_primary(qapp, quiet):
    assert _games(qapp).main_picker.currentIndex() == 0
    chosen = _games(qapp, _Settings({sk.ARRANGE_MAIN_SCREEN: "DP-5"}))
    assert chosen.main_picker.currentIndex() == 1
    gone = _games(qapp, _Settings({sk.ARRANGE_MAIN_SCREEN: "HDMI-1"}))    # unplugged
    assert gone.main_picker.currentIndex() == 0


def test_picking_the_primary_screen_stores_nothing(qapp, quiet):
    """The primary is stored as "", so it follows the primary from then on."""
    sm = _Settings()
    s = _games(qapp, sm)
    QTest.mouseClick(s.main_picker.keys()[1], Qt.LeftButton)
    assert sm.data[sk.ARRANGE_MAIN_SCREEN] == "DP-5"
    QTest.mouseClick(s.main_picker.keys()[0], Qt.LeftButton)
    assert sm.data[sk.ARRANGE_MAIN_SCREEN] == ""


def test_a_second_screen_brings_the_main_screen_row(qapp, quiet):
    arr = _Arranger([DP4])
    s = _games(qapp, arranger=arr)
    assert s.main_row.isHidden()
    arr._screens = [DP4, DP5]
    arr.screens_changed.emit([DP4, DP5])
    assert not s.main_row.isHidden() and s.screen_names() == ["DP-4", "DP-5"]


def test_screens_from_the_worker_thread_reach_the_sheet(qapp, quiet):
    import threading
    arr = _Arranger([DP4])
    s = _games(qapp, arranger=arr)
    t = threading.Thread(target=lambda: arr.screens_changed.emit([DP4, DP5]))
    t.start()
    t.join()
    qapp.processEvents()
    assert s.screen_names() == ["DP-4", "DP-5"]


def test_the_screen_picker_shows_the_monitors_names_and_stores_the_device(qapp, quiet):
    from utils.arrange.layout import Screen
    d1 = Screen("\\\\.\\DISPLAY1", (0, 0, 1920, 1128), True)
    d2 = Screen("\\\\.\\DISPLAY2", (1920, 0, 1920, 1040), False)
    sm = _Settings()
    s = _games(qapp, sm, fakes.NamedArranger([d1, d2], {d1.id: "Built-in", d2.id: "DELL"}))
    assert s.main_picker.options() == ["Built-in", "DELL"]
    QTest.mouseClick(s.main_picker.keys()[1], Qt.LeftButton)
    assert sm.data[sk.ARRANGE_MAIN_SCREEN] == d2.id


def test_a_setting_changed_elsewhere_moves_the_switch_and_the_picker(qapp, quiet):
    sm = _Settings()
    s = _games(qapp, sm)
    sm.set(sk.ARRANGE_WINDOWS, False)
    assert not s.arrange_toggle.isChecked() and s.main_row.is_row_disabled()
    sm.set(sk.ARRANGE_WINDOWS, True)
    assert s.arrange_toggle.isChecked() and not s.now_row.is_row_disabled()
    sm.set(sk.ARRANGE_MAIN_SCREEN, "DP-5")
    assert s.main_picker.currentIndex() == 1


# ── App, Advanced ───────────────────────────────────────────────────────
def test_app_and_advanced_rows(qapp, quiet):
    s = _opened(qapp)
    app_titles = _row_titles(s.pages()["app"])
    assert app_titles[:5] == ["Appearance", "Reduce motion", "Use system title bar",
                              "Check for updates on startup", "Version"]
    assert "Start in Float UI mode" not in app_titles
    assert _row_titles(s.pages()["advanced"]) == [
        "Enable logging", "Input backend", "Clear stored credentials"]
    assert s.rows._theme_segment.options() == ["System", "Light", "Dark"]
    clear = s.pages()["advanced"].rows.items()[-1].control_widget
    assert isinstance(clear, tk.SoftKey) and clear.tone() == "danger"
    assert s.rows._check_now_btn.text() == "Check now"


def test_app_controls_run_the_shared_handlers(qapp, quiet, monkeypatch):
    sm = _Settings()
    s = _opened(qapp, sm)
    s.set_tab("app")
    qapp.processEvents()
    QTest.mouseClick(s.rows._theme_segment.keys()[2], Qt.LeftButton)
    assert sm.data["theme"] == "dark"
    asked = []
    s.rows.clear_credentials_requested.connect(lambda: asked.append(1))
    monkeypatch.setattr(type(s.rows), "_on_clear_credentials_clicked",
                        lambda self: asked.append("handler"))
    s.set_tab("advanced")
    qapp.processEvents()
    QTest.mouseClick(s.pages()["advanced"].rows.items()[-1].control_widget, Qt.LeftButton)
    assert asked == ["handler"]


def test_version_row_shows_the_build_and_what_the_check_reports(qapp, quiet):
    from utils import build_info
    s = _sheet()
    row = s.rows._check_now_field
    version = build_info.version_string()
    assert row.title() == "Version" and row.description() == version
    s.rows._on_check_complete_no_update()
    assert row.description() == f"{version} · up to date"
    s.rows._on_check_complete_failed("timed out")
    assert row.description() == "Couldn't reach GitHub: timed out"


def test_logging_switch_keeps_its_meaning(qapp, quiet):
    sm = _Settings()
    s = _opened(qapp, sm)
    seen = []
    s.rows.debug_visibility_changed.connect(seen.append)
    s.set_tab("advanced")
    qapp.processEvents()
    QTest.mouseClick(s._logging_switch, Qt.LeftButton)
    assert sm.data["show_debug_tab"] is True and seen == [True]


# ── Logs ────────────────────────────────────────────────────────────────
def test_logs_page_shows_the_loggers_own_lines(qapp, quiet):
    card = _LogsCard()
    card.model.append(make_line("[Input] Keyset 1 bound"))
    s = _opened(qapp, _Settings({"show_debug_tab": True}), logs_widget=card)
    s.set_tab("logs")
    qapp.processEvents()
    logs = s.logs
    assert s.logs_page.body() is logs and logs.model is card.model
    assert logs.isVisible() and logs.width() > 400 and logs.height() > 400
    assert logs.proxy.rowCount() == 1
    card.model.append(make_line("[TTR API] Session ok"))    # what the app logs next
    qapp.processEvents()
    assert logs.proxy.rowCount() == 2
    assert logs.status.text() == "Logging on · 2 lines · following"
    assert [c.label() for c in logs.chips()] == ["Input", "TTR API"]
    assert _sheet().logs.model.rowCount() == 0               # no logger: an empty console


def test_logs_turn_on_is_the_advanced_switch(qapp, quiet):
    sm = _Settings()
    s = _opened(qapp, sm, logs_widget=_LogsCard())
    s.set_tab("logs")
    qapp.processEvents()
    logs = s.logs
    assert not logs.logging() and logs.turn_on_btn.isVisible()
    assert logs.status.text() == "Logging is off · 0 lines kept"
    seen = []
    s.rows.debug_visibility_changed.connect(seen.append)
    QTest.mouseClick(logs.turn_on_btn, Qt.LeftButton)
    qapp.processEvents()
    assert sm.data["show_debug_tab"] is True and seen == [True]
    assert logs.logging() and not logs.turn_on_btn.isVisible()
    assert s._logging_switch.isChecked()
    sm.set("show_debug_tab", False)                          # switched off on Advanced
    qapp.processEvents()
    assert not logs.logging() and not s._logging_switch.isChecked()
    assert seen == [True]                                    # following it re-emits nothing


# ── About ───────────────────────────────────────────────────────────────
def test_about_has_the_version_the_line_and_the_links(qapp, quiet, monkeypatch):
    from utils import build_info
    s = _opened(qapp)
    s.set_tab("about")
    qapp.processEvents()
    about = s.about
    assert s.about_page.isAncestorOf(about) and about.version() == build_info.version_string()
    assert [k.text() for k in about.links] == [
        "github.com/flossbud/ToonTown-MultiTool", "Report a bug", "Privacy Policy"]
    opened = []
    monkeypatch.setattr("utils.open_url.open_url", lambda url: opened.append(url) or True)
    QTest.mouseClick(about.links[0], Qt.LeftButton)
    _key(about.links[2], Qt.Key_Return)
    assert opened == [st.REPO_URL, st.PRIVACY_URL]
    assert all(0 <= k.x() and k.geometry().right() < about.width() for k in about.links)
    assert about.links[1].y() == about.links[2].y() > about.links[0].y()


def test_theme_reaches_every_page(qapp, quiet, panels):
    s = _sheet(is_dark=False, web_panels=panels(), logs_widget=_LogsCard())
    s.apply_theme(True)
    assert s.is_dark and s.rows._ka_master_switch.is_dark
    assert s.rows._chat_handling_tiles.is_dark and s.features_page.is_dark
    assert s.rows._is_dark is True
    key = next(iter(s.rows._hotkey_rows.values()))
    assert key.t is tk.tokens(True)
    assert s._strip_style.is_dark and s.about.is_dark and s._path_rows["cc"].is_dark
    assert s.logs.is_dark and s.logs.search.is_dark and s.logs.pane._dark
    assert s._site_parts["toonhq"][1].is_dark
    s.apply_theme(False)
    assert not s.rows._hotkey_filter.is_dark and s.rows._is_dark is False
    assert not s.logs.search.is_dark


def test_highlight_keep_alive_shows_features(qapp, quiet):
    s = _opened(qapp)
    s.set_tab("about")
    s.highlight_keep_alive()
    assert s.tab() == "features" and s.keep_alive_row().isVisible()


# ── sticker ─────────────────────────────────────────────────────────────
def test_sticker_is_a_stock_head_until_the_app_knows_a_toon(qapp, quiet, monkeypatch):
    seen = []
    real = tk.art.head_for

    def spy(index, own=None):
        seen.append((index, bool(own)))
        return real(index, own)

    monkeypatch.setattr(tk.art, "head_for", spy)
    s = _opened(qapp)
    assert not s.sticker.is_empty() and seen[-1] == (0, False)
    s.set_tab("games")
    assert seen[-1] == (s.tabs.keys().index("games"), False)


def test_sticker_shows_the_players_own_toons_when_known(qapp, quiet, monkeypatch):
    own = QImage(64, 64, QImage.Format_ARGB32_Premultiplied)
    own.fill(Qt.red)
    monkeypatch.setattr(tk.art, "own_heads", lambda _sm, limit=8: [(own, (0, 0, 64, 64))])
    used = []
    s = _sheet()
    monkeypatch.setattr(s.sticker, "set_head", lambda image, crop=None: used.append(image))
    s.refresh_art()
    assert used[-1] is own
    s.set_tab("about")
    assert used[-1] is own                                   # one toon: every tab shows it


def test_own_heads_come_from_the_render_cache_last_played_first(qapp, monkeypatch):
    from PySide6.QtGui import QColor, QPainter, QPixmap
    from utils.recent_toons import ToonRecord

    def pm(color):
        img = QImage(40, 40, QImage.Format_ARGB32_Premultiplied)
        img.fill(Qt.transparent)
        p = QPainter(img)
        p.fillRect(10, 5, 20, 30, QColor(color))
        p.end()
        return QPixmap.fromImage(img)

    records = [("a", ToonRecord("Old", "ttr", "d1", played_at=10.0)),
               ("a", ToonRecord("Clash", "cc", "", played_at=99.0)),
               ("b", ToonRecord("New", "ttr", "d2", played_at=50.0)),
               ("b", ToonRecord("Unrendered", "ttr", "d3", played_at=70.0))]
    monkeypatch.setattr("utils.recent_toons.RecentToonsStore.all_records",
                        lambda self: records)

    class Renders:
        asked = []

        def pixmap_for(self, game, name, pose):
            self.asked.append((game, name, pose))
            return {"Old": (pm("#aa0000"), "current"), "New": (pm("#00aa00"), "current")}.get(name)

    monkeypatch.setattr("utils.toon_renders.ToonRenders.instance", classmethod(
        lambda cls: Renders()))
    heads = tk.art.own_heads(_Settings())
    assert [crop for _img, crop in heads] == [(10, 5, 20, 30), (10, 5, 20, 30)]
    assert heads[0][0].pixelColor(15, 15).name() == "#00aa00"    # New, played last
    assert Renders.asked == [("ttr", "Unrendered", "head"), ("ttr", "New", "head"),
                             ("ttr", "Old", "head")]
    assert tk.art.head_for(3, heads) is heads[1]
    assert tk.art.head_for(1)[1] == (141, 0, 230, 339)           # stock when none


def test_own_heads_failing_falls_back_to_stock(qapp, monkeypatch):
    def boom(self):
        raise RuntimeError("no store")

    monkeypatch.setattr("utils.recent_toons.RecentToonsStore.all_records", boom)
    assert tk.art.own_heads(_Settings()) == []


# ── a changed setting bops the sticker ──────────────────────────────────
def test_a_changed_feature_bops_the_sticker(qapp, quiet, monkeypatch):
    s = _opened(qapp)
    bops = []
    monkeypatch.setattr(s.sticker, "bop", lambda: bops.append(1))
    QTest.mouseClick(s.rows._click_sync_switch, Qt.LeftButton)
    QTest.mouseClick(s.rows._chat_handling_tiles.keys()[2], Qt.LeftButton)
    assert len(bops) == 2


# ── keyboard ────────────────────────────────────────────────────────────
def test_escape_closes_the_sheet_from_a_features_control(qapp, quiet):
    s = _opened(qapp)
    _win, host = s._test_keep
    sw = s.rows._click_sync_switch
    e = QKeyEvent(QEvent.KeyPress, Qt.Key_Escape, Qt.NoModifier)
    qapp.sendEvent(sw, e)
    assert not host.is_open()


def test_record_filter_clear_and_cancel_on_the_hotkeys_page(qapp, quiet):
    sm = _Settings()
    s = _opened(qapp, sm)
    s.set_tab("hotkeys")
    qapp.processEvents()
    assert s.tab() == "hotkeys"
    r = s.rows
    choose = r._hotkey_filter
    choose.setCurrentIndex(choose.findData("Keysets"))
    key = r._hotkey_rows["keyset.next"]
    clear = r._hotkey_clear["keyset.next"]
    assert key.isVisible() and not clear.isVisible()
    assert not r._hotkey_rows["app.refresh"].isVisible()
    QTest.mouseClick(key, Qt.LeftButton)
    QTest.keyClick(key, Qt.Key_J, Qt.ControlModifier)
    assert sm.get(sk.HOTKEY_BINDINGS)["keyset.next"] == "ctrl+j"
    assert key.text() == "Ctrl+J" and clear.isVisible()
    choose.setCurrentIndex(choose.findData("assigned"))
    assert key.isVisible() and not r._hotkey_rows["keyset.previous"].isVisible()
    QTest.mouseClick(key, Qt.LeftButton)
    QTest.keyClick(key, Qt.Key_Escape)
    assert key.text() == "Ctrl+J"
    QTest.mouseClick(clear, Qt.LeftButton)
    assert not key.isVisible()
    assert sm.get(sk.HOTKEY_BINDINGS)["keyset.next"] is None


def test_leaving_hotkeys_ends_recording_even_when_the_button_lacks_focus(qapp, quiet):
    from utils import chord_capture_state
    s = _opened(qapp)
    s.set_tab("hotkeys")
    qapp.processEvents()
    button = s.rows._hotkey_rows["clicksync.toggle"]
    button.begin_capture()
    try:
        assert chord_capture_state.is_active()
        s.set_tab("features")
        qapp.processEvents()
        assert not button.is_capturing() and not chord_capture_state.is_active()
    finally:
        button.cancel()


@pytest.mark.parametrize("binding", [None, "ctrl+shift+j", "ctrl+1+t"])
def test_hotkey_button_has_room_for_the_whole_label(qapp, binding):
    key = ChordKey(binding, lambda _c: None)
    assert key.sizeHint().width() - 2 * key.PAD >= tk.paint.text_width(key.text(), key._font())


def test_keysets_list_available_numbers_and_keep_missing_assignments_clearable(
        qapp, quiet, tmp_path, monkeypatch):
    from tests.toon_session_harness import make_keymaps
    monkeypatch.setenv("TTMT_CONFIG_DIR", str(tmp_path))
    km = make_keymaps()
    km.set_hidden("ttr", "t1", True)
    sm = _Settings({sk.HOTKEY_BINDINGS: {"keyset.select_7": "ctrl+7"}})
    s = _opened(qapp, sm, keymap_manager=km)
    s.set_tab("hotkeys")
    qapp.processEvents()
    r = s.rows
    assert not r._hotkey_rows["keyset.select_8"].isVisible()
    assert "Clash 2" in r._hotkey_lines["keyset.select_2"].description()
    assert "Arrows" not in r._hotkey_lines["keyset.select_2"].description()
    assert "Third" in r._hotkey_lines["keyset.select_3"].description()
    assert r._hotkey_clear["keyset.select_7"].isVisible()
    assert "unavailable" in r._hotkey_lines["keyset.select_7"].description()
    r._hotkey_clear["keyset.select_7"].click()
    assert not r._hotkey_rows["keyset.select_7"].isVisible()
    s.set_tab("features")
    km.set_hidden("ttr", "t1", False)
    s.set_tab("hotkeys")
    assert "Arrows" in r._hotkey_lines["keyset.select_2"].description()
