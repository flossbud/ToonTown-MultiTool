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
from tests import test_launchpad_settings_sheet as legacy
from utils import settings_keys as sk
from utils import toonkit as tk
from utils.widgets.launchpad import settings_toon as st
from utils.widgets.launchpad.settings_toon import ChordKey, ToonSettingsSheet

_Settings = legacy._Settings
quiet = legacy.quiet                 # the fixture: no game installs, reduced motion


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
        elif isinstance(w, tk.SubRows):
            out.extend("  " + r.title() for r in w.items() if isinstance(r, tk.Row))
    return out


# ── frame and tabs ──────────────────────────────────────────────────────
def test_eight_tabs_with_their_accents(qapp, quiet):
    s = _sheet()
    assert s.title() == "Settings"
    assert s.tabs.keys() == ["features", "strips", "sites", "games", "app", "advanced",
                             "logs", "about"]
    labels = [s.tabs.key_widget(k).tab.label for k in s.tabs.keys()]
    assert labels == ["Features", "Float strips", "Sites", "Games", "App", "Advanced",
                      "Logs", "About"]
    accents = {k: s.tabs.key_widget(k).tab.accent.lower() for k in s.tabs.keys()}
    assert accents == {"features": "#ff9500", "strips": "#1fb8a6", "sites": "#b03064",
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
        "Extras that run while you play. All optional."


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
    assert titles[:9] == [
        "Keep-Alive", "  Action", "  Interval", "Click Sync", "Ghost Cursors",
        "  Ghost cursors can use card controls", "Instant action", "Chat handling",
        "Hotkeys"]
    assert s.keep_alive_row().description() == (
        "Presses a key on idle toons so they stay in the game. Against TTR and CC ToS, "
        "so it is off by default. Use at your own risk.")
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
    assert s._parts._instant_toggle.accent().name() == "#2ec4c6"
    assert isinstance(r._ka_action_row.control_widget, tk.Segmented)
    assert r._ka_action_row.control_widget.options() == [
        "Jump", "Open / Close Book", "Move Forward"]
    assert isinstance(r._ka_delay_segment, tk.Segmented)
    assert r._ka_delay_segment.options() == [
        "Rapid Fire", "1 sec", "5 sec", "10 sec", "30 sec", "1 min", "3 min", "5 min"]
    assert isinstance(r._chat_handling_tiles, tk.OptionPicker)
    # Nothing on Features is the old material.
    from utils.widgets.launchpad.material import SheetRow, SheetSegmented, SheetToggle
    for old in (SheetRow, SheetToggle, SheetSegmented):
        assert s.features_page.findChildren(old) == []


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
    toggle = s._parts._instant_toggle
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


# ── Features: hotkeys ───────────────────────────────────────────────────
def test_hotkeys_list_the_launchpad_actions_folded(qapp, quiet):
    from utils.widgets.launchpad import hotkeys
    s = _opened(qapp)
    r = s.rows
    actions = hotkeys.actions()
    assert set(r._hotkey_rows) == {a.id for a in actions}
    assert all(isinstance(b, ChordKey) for b in r._hotkey_rows.values())
    more = r._hotkey_more_container
    assert isinstance(more, tk.SubRows) and more.isHidden()
    first = actions[0].category
    below = [a for a in actions if a.category != first]
    toggle = r._hotkey_more_toggle
    assert toggle.text() == f"Show {len(below)} more"
    assert len([w for w in more.items() if isinstance(w, tk.Row)]) == len(below)
    QTest.mouseClick(toggle, Qt.LeftButton)
    assert not more.isHidden() and toggle.text() == "Show less"
    QTest.mouseClick(toggle, Qt.LeftButton)
    assert more.isHidden()
    assert all(isinstance(c, tk.DropKey) for c in r._hotkey_slot_combos.values())


def test_hotkey_slot_pickers_fill_from_the_accounts(qapp, quiet):
    sm = _Settings({sk.HOTKEY_LAUNCH_SLOTS: {"2": "acct-b"}})
    s = _opened(qapp, sm)
    r = s.rows
    r.set_hotkey_accounts_provider(lambda: [("acct-a", "ttr", "Flossbud"),
                                            ("acct-b", "cc", "Second")])
    one, two = r._hotkey_slot_combos["1"], r._hotkey_slot_combos["2"]
    assert [one.itemText(i) for i in range(one.count())] == [
        "(none)", "Flossbud (TTR)", "Second (CC)"]
    assert one.currentData() is None and two.currentData() == "acct-b"
    assert sm.order == []                                    # filling writes nothing
    one.setCurrentIndex(1)
    assert sm.data[sk.HOTKEY_LAUNCH_SLOTS] == {"2": "acct-b", "1": "acct-a"}


def test_hotkey_status_shows_on_the_key(qapp, quiet):
    s = _opened(qapp)
    r = s.rows
    action_id = next(iter(r._hotkey_rows))
    key = r._hotkey_rows[action_id]
    base = key.text()
    r.set_hotkey_status({action_id: "in use by another app"})
    assert key.text() == base + " - in use by another app"
    r.set_hotkey_status({})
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
    assert ChordKey(None, lambda _c: None).text() == "Not set"


# ── the other tabs: every setting is still there ────────────────────────
def test_every_shared_row_is_on_some_page(qapp, quiet):
    """Nothing the shared builders make is lost in the regrouping, except
    the one row the launchpad drops (Start in Float UI)."""
    s = _sheet()
    pages = list(s.pages().values())
    missing = []
    for card_id, sink in s._parts._sinks.items():
        for row in sink.rows:
            ctrl = getattr(row, "control_widget", None)
            if ctrl is not None and ctrl.objectName() == "start_in_float_ui_switch":
                continue
            if not any(p.isAncestorOf(row) for p in pages):
                missing.append((card_id, getattr(row, "title", lambda: row)()))
    assert missing == []


def test_interim_pages_hold_todays_controls(qapp, quiet):
    s = _sheet()
    parts, rows, pages = s._parts, s.rows, s.pages()
    for widget in (parts._strip_style, parts._strip_size, parts._strip_backdrop,
                   parts._backdrop_opacity, parts._reset_strips, parts._hide_toggle,
                   parts._tray_toggle):
        assert pages["strips"].isAncestorOf(widget)
    assert pages["app"].isAncestorOf(rows._theme_segment)
    assert pages["app"].isAncestorOf(rows._rm_segment)
    assert pages["app"].isAncestorOf(rows._check_now_btn)
    assert pages["games"].isAncestorOf(parts._cards["ttr"])
    assert pages["games"].isAncestorOf(parts._cards["cc"])
    advanced = [r.label_widget.text() for r in parts._cards["advanced"].rows()
                if hasattr(r, "label_widget")]
    assert "Verbose logging" in advanced and "Clear Stored Credentials" in advanced
    assert "Theme" not in advanced
    assert pages["advanced"].isAncestorOf(parts._cards["advanced"])
    assert pages["about"].isAncestorOf(parts.about_card)
    assert parts.isHidden()                                  # the builder is never shown


def test_logs_page_holds_the_console_it_is_given(qapp, quiet):
    console = QWidget()
    s = _opened(qapp, logs_widget=console)
    assert s.logs_page.body() is console
    s.set_tab("logs")
    qapp.processEvents()
    assert console.isVisible() and console.width() > 400 and console.height() > 400
    assert _sheet().logs_page.body() is None                 # none given: a note instead


def test_sites_page_without_a_web_engine_says_so(qapp, quiet):
    s = _sheet()
    notes = s.pages()["sites"].findChildren(tk.Note)
    assert len(notes) == 1


def test_theme_reaches_the_kit_rows_and_the_interim_cards(qapp, quiet):
    s = _sheet(is_dark=False)
    s.apply_theme(True)
    assert s.is_dark and s.rows._ka_master_switch.is_dark
    assert s.rows._chat_handling_tiles.is_dark and s.features_page.is_dark
    assert s._parts._is_dark is True and s.rows._is_dark is True
    key = next(iter(s.rows._hotkey_rows.values()))
    assert key.t is tk.tokens(True)
    s.apply_theme(False)
    assert not s.rows._hotkey_more_toggle.is_dark and s._parts._is_dark is False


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
    assert seen[-1] == (3, False)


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


def test_interim_logs_status_line_gives_way_to_the_console_keys(qapp, quiet):
    """Today's console is narrower on the page than it was in the old sheet:
    its status text may shrink, so Copy / Export / Clear keep their words."""
    from PySide6.QtWidgets import QHBoxLayout, QLabel, QSizePolicy
    console = QWidget()
    row = QWidget(console)
    lay = QHBoxLayout(row)
    console.status = QLabel("Logging active · 2,000 lines · following", row)
    lay.addWidget(console.status)
    lay.addStretch()
    _sheet(logs_widget=console)
    assert console.status.sizePolicy().horizontalPolicy() == QSizePolicy.Ignored
    assert lay.stretch(0) == 1
