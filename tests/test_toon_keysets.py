"""The Keysets sheet in the toon look, on a real KeymapManager (tmp config
dir), in the toon sheet host."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QEvent, QPoint, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QWidget

import utils.motion as app_motion
from utils import logical_actions
from utils import toonkit as tk
from utils.keymap_manager import KeymapManager
from utils.toonkit import look
from utils.toonkit import tokens as T
from utils.widgets.launchpad import keysets_model as model
from utils.widgets.launchpad import keysets_toon as kt
from utils.widgets.launchpad.keysets_toon import ToonKeysetsSheet


@pytest.fixture(autouse=True)
def _still(qapp, monkeypatch):
    """Animations land at once unless a test asks otherwise."""
    monkeypatch.setattr(app_motion, "_TEST_DURATION_SCALE", 0.0, raising=False)
    monkeypatch.setattr(app_motion, "is_reduced", lambda: False)
    tk.FocusRing.pointer_used()


@pytest.fixture
def km(tmp_path, monkeypatch):
    monkeypatch.setenv("TTMT_CONFIG_DIR", str(tmp_path))
    return KeymapManager()


def _sheet(km, locked=False, is_dark=False, game="ttr", sm=None):
    return ToonKeysetsSheet(km, settings_manager=sm, is_dark=is_dark, game=game,
                            default_locked=lambda g: locked)


def _mounted(qapp, km, **kw):
    win = QWidget()
    win.resize(852, 830)
    host = tk.SheetHost(win, is_dark=kw.get("is_dark", False))
    sheet = _sheet(km, **kw)
    win.show()
    host.open(sheet)
    _flush(qapp)
    return win, host, sheet


def _flush(qapp, n=4):
    for _ in range(n):
        qapp.processEvents()


def _press(widget, key, text=""):
    widget.event(QKeyEvent(QEvent.KeyPress, key, Qt.NoModifier, text))


def test_keysets_is_a_registered_surface():
    assert "keysets" in look.surfaces()


# ── the list ─────────────────────────────────────────────────────────────
def test_rows_follow_the_manager(qapp, km):
    s = _sheet(km)
    assert [r.number for r in s.rows()] == [1]
    km.add_set("ttr", keys={"forward": "i", "left": "j", "reverse": "k", "right": "l",
                            "jump": "Shift_R"})
    assert [r.number for r in s.rows()] == [1, 2]
    row = s.rows()[1]
    assert [c.text() for c in row.caps] == ["I", "J", "K", "L", "R Shift"]
    assert row.num.number() == "2" and row.num.accent() == T.keyset(2)
    assert s.game_page().title() == "Toontown Rewritten"
    assert s.game_page().description() == model.SUB
    assert s.game_page().note is not None and s.TITLE == "Keysets"


def test_count_line_mentions_hidden_only_when_there_are_some(qapp, km):
    s = _sheet(km)
    assert s.game_page().count.text() == "1 shown on strips · 1 of 8 used"
    sid = km.add_set("ttr")
    km.set_hidden("ttr", sid, True)
    assert s.game_page().count.text() == "1 shown on strips · 1 hidden · 2 of 8 used"


def test_keyset_one_is_pinned(qapp, km):
    km.add_set("ttr")
    one, two = _sheet(km).rows()
    assert not one.grip.is_active() and two.grip.is_active()
    assert not one.delete_key.isEnabled() and two.delete_key.isEnabled()
    assert "base set" in one.delete_key.toolTip() and "base set" in one.grip.toolTip()
    assert one.hide_key.isEnabled()


def test_hide_disabled_on_the_last_shown_set_and_the_hidden_look(qapp, km):
    s = _sheet(km)
    assert not s.rows()[0].hide_key.isEnabled()         # the only one on the strips
    sid = km.add_set("ttr")
    assert all(r.hide_key.isEnabled() for r in s.rows())
    s.rows()[1].hide_key.click()
    assert km.is_hidden("ttr", sid)
    one, two = s.rows()
    assert two.hidden and two.num.is_hidden_look() and two.hide_key._icon == "eye_off"
    assert two.caps[0]._dim == T.CAPS_HIDDEN and one.caps[0]._dim == 1.0
    assert not one.hide_key.isEnabled() and two.hide_key.isEnabled()    # show it again
    two.hide_key.click()
    assert not km.is_hidden("ttr", sid)


def test_add_opens_the_new_set_and_stops_at_the_limit(qapp, km):
    s = _sheet(km)
    s.game_page().add_key.click()
    assert len(km.get_sets("ttr")) == 2
    assert s.open_set() == km.id_at("ttr", 1) and s.editor() is not None
    while len(km.get_sets("ttr")) < km.MAX_SETS_PER_GAME:
        km.add_set("ttr")
    assert not s.game_page().add_key.isEnabled()


def test_delete_has_no_confirm_and_renumbers(qapp, km):
    a = km.add_set("ttr")
    b = km.add_set("ttr")
    win, host, s = _mounted(qapp, km)
    s.rows()[1].delete_key.click()
    _flush(qapp)
    assert km.get_set_ids("ttr")[1:] == [b]
    assert [r.number for r in s.rows()] == [1, 2] and s.rows()[1].set_id == b
    assert a not in km.get_set_ids("ttr")
    win.close()


def test_the_game_tabs_switch_game(qapp, km):
    km.add_set("cc")
    s = _sheet(km)
    seen = []
    s.game_changed.connect(seen.append)
    assert [t for t in s.tabs.keys()] == ["ttr", "cc"]
    s.tabs.key_widget("cc").clicked.emit()
    assert s.game() == "cc" and seen == ["cc"] and len(s.rows()) == 2
    assert s.game_page().title() == "Corporate Clash"
    s.set_game("ttr")
    assert s.game() == "ttr" and seen == ["cc", "ttr"] and s.current() == "ttr"
    s.set_game("ttr")                                   # no change: silent
    assert seen == ["cc", "ttr"]


# ── the editor ───────────────────────────────────────────────────────────
@pytest.mark.parametrize("game", ["ttr", "cc"])
def test_the_editor_has_every_action_as_a_cross_and_a_grid(qapp, km, game):
    win, host, s = _mounted(qapp, km, game=game)
    s.expand_index(0)
    _flush(qapp)
    board = s.board()
    assert set(board.keys) == set(logical_actions.actions_for(game)) and len(board.keys) == 10
    assert board.move_actions == ["forward", "left", "reverse", "right"]
    assert len(board.other_actions) == 6
    f, l, r, rt = (board.keys[a].geometry() for a in board.move_actions)
    assert f.width() == T.BIND_W and f.x() == l.x() + T.BIND_W + kt.MOVE_GAP == r.x()
    assert l.y() == r.y() == rt.y() > f.y() and rt.x() > r.x()         # ↑ over ← ↓ →
    grid = [board.keys[a].geometry() for a in board.other_actions]
    assert grid[0].y() == grid[1].y() == grid[2].y() < grid[3].y() == grid[5].y()
    assert grid[0].x() > rt.right() and grid[0].x() == grid[3].x()
    assert s.rows()[0].is_open() and s.editor().accent() == T.keyset(1)
    assert s.editor().foot_text() == kt.EDIT_HINT
    win.close()


def test_one_editor_at_a_time_and_done_closes_it(qapp, km):
    a = km.add_set("ttr")
    win, host, s = _mounted(qapp, km)
    s.rows()[0].edit_key.click()
    assert s.open_set() == km.id_at("ttr", 0)
    s.rows()[1].edit_key.click()
    assert s.open_set() == a and s.is_expanded(a)
    assert [r.is_open() for r in s.rows()] == [False, True]
    assert len(s.game_page().findChildren(tk.EditPanel)) >= 1
    s.game_page().done_key.click()
    _flush(qapp)
    assert s.open_set() is None and s.editor() is None
    s.rows()[1].edit_key.click()
    s.rows()[1].edit_key.click()                        # the pencil again closes it
    _flush(qapp)
    assert s.open_set() is None
    win.close()


def test_the_open_editor_follows_its_set_through_renumbering(qapp, km):
    a = km.add_set("ttr")
    b = km.add_set("ttr")
    s = _sheet(km)
    s.expand_index(2)
    assert s.open_set() == b
    km.move_set("ttr", b, 1)
    assert s.open_set() == b and s.rows()[1].set_id == b and s.rows()[1].is_open()
    km.delete_set("ttr", 1)
    assert s.open_set() is None and [r.set_id for r in s.rows()][1:] == [a]


def test_click_a_key_then_press_the_new_one(qapp, km):
    sid = km.add_set("ttr")
    win, host, s = _mounted(qapp, km)
    win.activateWindow()
    s.expand_index(1)
    _flush(qapp)
    key = s.board().keys["jump"]
    QTest.mouseClick(key, Qt.LeftButton)
    assert key.is_listening() and s.board().listening() == "jump"
    assert key.shown_text() == "…" and key.shown_label() == "Press a key"
    QTest.mouseClick(s.board().keys["book"], Qt.LeftButton)     # another key takes over
    assert s.board().listening() == "book"
    _press(s.board().keys["book"], Qt.Key_Escape)               # Esc cancels, sheet stays
    assert s.board().listening() is None and host.is_open()
    before = km.get_set("ttr", 1)["book"]
    QTest.mouseClick(s.board().keys["jump"], Qt.LeftButton)
    _press(s.board().keys["jump"], Qt.Key_Q, "q")
    _flush(qapp)
    assert km.get_set("ttr", 1)["jump"] == "q" and km.get_set("ttr", 1)["book"] == before
    assert s.board().keys["jump"].text() == "Q" and s.board().listening() is None
    assert s.rows()[1].caps[4].text() == "Q" and s.open_set() == sid
    win.close()


def test_enter_on_a_key_listens_and_special_keys_bind(qapp, km):
    km.add_set("ttr")
    win, host, s = _mounted(qapp, km)
    s.expand_index(1)
    _flush(qapp)
    key = s.board().keys["forward"]
    _press(key, Qt.Key_Return)
    assert key.is_listening()
    _press(key, Qt.Key_Up)
    _flush(qapp)
    assert km.get_set("ttr", 1)["forward"] == "Up"
    assert s.board().keys["forward"].text() == "↑"
    win.close()


def test_a_locked_base_set_cannot_be_rebound(qapp, km):
    win, host, s = _mounted(qapp, km, locked=True)
    s.expand_index(0)
    _flush(qapp)
    key = s.board().keys["forward"]
    before = km.get_set("ttr", 0)["forward"]
    assert key.is_locked() and key.toolTip() == model.LOCK_TIP
    QTest.mouseClick(key, Qt.LeftButton)
    _press(key, Qt.Key_Q, "q")
    assert not key.is_listening() and km.get_set("ttr", 0)["forward"] == before
    assert s.editor().foot_text() == model.LOCK_TEXT
    win.close()


def test_an_in_set_conflict_marks_the_caps_and_says_so(qapp, km):
    km.add_set("ttr", keys={"forward": "w", "jump": "w"})
    s = _sheet(km)
    s.expand_index(1)
    row = s.rows()[1]
    assert row.caps[0].tone() == "conflict" and row.caps[4].tone() == "conflict"
    assert row.caps[1].tone() == "plain"
    board = s.board()
    assert board.keys["jump"].tone() == "conflict" and board.keys["left"].tone() == "plain"
    assert ("conflict", kt.CONFLICT_TEXT) in board.notes()
    assert row.caps[0].colors()["edge"] == tk.tokens(False).field_bad


def test_a_cross_set_conflict_is_listed(qapp, km):
    km.add_set("ttr", keys={"forward": "w"})
    km.add_set("ttr", keys={"gags": "w"})
    s = _sheet(km)
    s.expand_index(1)
    assert s.rows()[1].caps[0].tone() == "warn"
    assert ("warn", "W is Forward here and Gags in keyset 3.") in s.board().notes()
    plain = s.board().height_for(440)
    s.expand_index(0)
    assert s.board().height_for(440) < plain            # no note, less room


# ── drag to renumber ─────────────────────────────────────────────────────
def test_drag_renumbers_through_move_set_and_pops_the_numbers(qapp, km, monkeypatch):
    a = km.add_set("ttr")
    b = km.add_set("ttr")
    c = km.add_set("ttr")
    win, host, s = _mounted(qapp, km)
    rows = s.rows()
    grip = rows[1].grip
    start = grip.mapToGlobal(grip.rect().center())
    below_last = rows[3].mapToGlobal(QPoint(10, rows[3].height() - 2))
    popped = []
    monkeypatch.setattr(tk.NumKey, "pop", lambda self, delay=0: popped.append(self.number()))
    s._drag_start(a, start)
    assert rows[1]._dim == T.DRAG_DIM
    s._drag_move(below_last)
    assert s._drag["to"] == 3 and s.game_page().drop_line.isVisible()
    s._drag_end(below_last)
    _flush(qapp)
    assert km.get_set_ids("ttr")[1:] == [b, c, a]
    assert not s.game_page().drop_line.isVisible()
    assert [r.set_id for r in s.rows()][1:] == [b, c, a]
    assert sorted(popped) == ["2", "3", "4"]            # every number that changed
    win.close()


def test_drag_never_reaches_index_zero_and_the_base_set_does_not_drag(qapp, km):
    a = km.add_set("ttr")
    b = km.add_set("ttr")
    win, host, s = _mounted(qapp, km)
    top = s.rows()[0].mapToGlobal(QPoint(5, 1))
    s._drag_start(b, s.rows()[2].grip.mapToGlobal(QPoint(3, 3)))
    s._drag_move(top)
    assert s._drag["to"] == 1
    s._drag_end(top)
    _flush(qapp)
    assert km.get_set_ids("ttr")[1:] == [b, a]
    s._drag_start(km.id_at("ttr", 0), QPoint(0, 0))
    assert s._drag is None
    s._drag_start(a, s.rows()[2].grip.mapToGlobal(QPoint(3, 3)))    # dropped where it was
    s._drag_end(QPoint(0, 0))
    assert s.rows()[2]._dim == 1.0 and km.get_set_ids("ttr")[1:] == [b, a]
    win.close()


def test_a_real_drag_by_the_grip(qapp, km):
    a = km.add_set("ttr")
    b = km.add_set("ttr")
    win, host, s = _mounted(qapp, km)
    grip = s.rows()[1].grip
    target = s.rows()[2]
    QTest.mousePress(grip, Qt.LeftButton, pos=grip.rect().center())
    end = grip.mapFromGlobal(target.mapToGlobal(QPoint(10, target.height() - 2)))
    QTest.mouseMove(grip, end)
    QTest.mouseRelease(grip, Qt.LeftButton, pos=end)
    _flush(qapp)
    assert km.get_set_ids("ttr")[1:] == [b, a]
    win.close()


def test_rows_that_stay_slide_from_where_they_were(qapp, km, monkeypatch):
    """With motion on, opening an editor starts the rows under it from their
    old places (first, last, invert, play)."""
    km.add_set("ttr")
    km.add_set("ttr")
    win, host, s = _mounted(qapp, km)
    monkeypatch.setattr(app_motion, "_TEST_DURATION_SCALE", 1.0, raising=False)
    stack = s.game_page().rows
    before = {r.set_id: r.y() for r in s.rows()}
    s.rows()[0].edit_key.click()
    rows = s.rows()
    lifts = {r.set_id: stack._lifts.get(r, 0) for r in rows}
    assert lifts[rows[0].set_id] == 0                   # above the editor: stays
    assert lifts[rows[1].set_id] < 0 and lifts[rows[2].set_id] < 0
    assert rows[1].y() == before[rows[1].set_id]        # starts where it was
    tk.motion.stop(stack)
    monkeypatch.setattr(app_motion, "_TEST_DURATION_SCALE", 0.0, raising=False)
    s.refresh()
    assert not s.game_page().rows._lifts
    win.close()


# ── detect, theme, lifetime ──────────────────────────────────────────────
@pytest.mark.parametrize("locked", [False, True])
def test_detect_uses_the_shared_helper_relocks_and_says_so(qapp, km, monkeypatch, locked):
    from utils.widgets.keysets import detect
    calls, lock_checks = [], []
    sm = object()

    def fake_detect(game, keymap_manager, settings_manager):
        calls.append((game, keymap_manager, settings_manager))
        keymap_manager.update_set_key(game, 0, "forward", "i")
        return 1

    monkeypatch.setattr(detect, "detect_settings_for_game", fake_detect)
    state = {"locked": locked}

    def lock_rule(game):
        lock_checks.append(game)
        return state["locked"]

    win = QWidget()
    win.resize(852, 830)
    host = tk.SheetHost(win)
    s = ToonKeysetsSheet(km, settings_manager=sm, is_dark=False, default_locked=lock_rule)
    win.show()
    host.open(s)
    _flush(qapp)
    s.expand_index(0)
    assert s.game_page().detect_key.isEnabled()         # there locked or not
    km.add_set("ttr")
    s.rows()[1].edit_key.click()
    assert s.game_page().detect_key is None             # keyset 1 only
    s.rows()[0].edit_key.click()
    state["locked"] = True                              # a settings file appears
    before = len(lock_checks)
    s.game_page().detect_key.click()
    _flush(qapp)
    assert calls == [("ttr", km, sm)]
    assert km.get_set("ttr", 0)["forward"] == "i"
    assert len(lock_checks) > before                    # the lock rule is read again
    assert s.board().keys["forward"].is_locked() and s.open_set() == km.id_at("ttr", 0)
    assert tk.Toast.show_in(win, "x").parent() is win
    win.close()


def test_detect_says_what_it_found(qapp, km, monkeypatch):
    from utils.widgets.keysets import detect
    monkeypatch.setattr(detect, "detect_settings_for_game", lambda g, k, s: 0)
    assert model.detect(km, None, "ttr", "TTR") == "No changes found in TTR's settings."
    monkeypatch.setattr(detect, "detect_settings_for_game", lambda g, k, s: 3)
    assert model.detect(km, None, "cc", "CC") == "Updated 3 keys from CC's settings."


def test_both_themes_build_and_a_theme_change_reaches_the_rows(qapp, km):
    km.add_set("ttr")
    win, host, s = _mounted(qapp, km, is_dark=True)
    s.expand_index(1)
    assert s.rows()[0].is_dark and s.board().is_dark and s.editor().is_dark
    s.apply_theme(False)
    assert not s.rows()[0].is_dark and not s.board().keys["jump"].is_dark
    assert not s.rows()[0].caps[0].is_dark
    km.add_set("ttr")                                   # rebuilt rows take the theme
    assert not s.rows()[2].is_dark
    win.close()


def test_a_keymap_callback_after_the_sheet_is_gone_is_harmless(qapp, km):
    s = _sheet(km)
    s.deleteLater()
    del s
    _flush(qapp)
    km.add_set("ttr")                                   # no error


def test_the_model_is_the_old_sheets_too():
    """One set of rules: the sheet this replaces reads the same module."""
    from utils.widgets.launchpad import keysets_sheet as old
    assert old.cap_text is model.cap_text and old.model is model
    assert model.drop_index([10, 60, 110], 0, 4) == 1   # never above keyset 1
    assert model.drop_index([10, 60, 110], 200, 4) == 3
    assert model.cap_text("Control_R") == "R Ctrl" and model.cap_text(None) == "–"


def test_a_delete_finishes_though_the_list_is_rebuilt_under_it(qapp, km, monkeypatch):
    """With motion on a deleted row slides out first. A second delete, or a
    change from outside, inside that time must not swallow the first."""
    a = km.add_set("ttr")
    b = km.add_set("ttr")
    c = km.add_set("ttr")
    win, host, s = _mounted(qapp, km)
    monkeypatch.setattr(app_motion, "_TEST_DURATION_SCALE", 1.0, raising=False)
    s.rows()[1].delete_key.click()                      # a starts to leave
    assert a in km.get_set_ids("ttr")
    s.rows()[3].delete_key.click()                      # c too, before a has gone
    s.rows()[1].delete_key.click()                      # a again: nothing new
    km.add_set("ttr")                                   # and the list changes under both
    assert a not in km.get_set_ids("ttr") and c not in km.get_set_ids("ttr")
    assert km.get_set_ids("ttr")[1] == b and len(km.get_sets("ttr")) == 3
    QTest.qWait(260)                                    # the stopped slides leave nothing behind
    assert len(km.get_sets("ttr")) == 3 and [r.number for r in s.rows()] == [1, 2, 3]
    win.close()
