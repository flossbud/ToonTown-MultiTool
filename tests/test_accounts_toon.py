"""The Accounts sheet in the toon look (utils/widgets/launchpad/accounts_toon.py)
over the in-memory backend: the rows, the editor under a row, what is
written when, the launch question, reorder by drag and by keys.

Construction checks, offscreen; the editor lands at once (reduced motion).
"""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget

from utils import toonkit as tk
from utils.widgets.launchpad import accounts_model as m
from utils.widgets.launchpad import accounts_toon as at
from utils.widgets.launchpad.accounts_backend import FakeAccountsBackend


class Stage:
    def __init__(self, sheet, backend, host, win):
        self.sheet, self.backend, self.host, self.win = sheet, backend, host, win

    def calls(self, name):
        return [c for c in self.backend.calls if c[0] == name]

    def editor(self):
        QApplication.processEvents()                 # the panel lands
        return self.sheet.editor()

    def rows(self, game="ttr"):
        return self.sheet.lists[game].rows


@pytest.fixture
def still(monkeypatch):
    import utils.motion as app_motion
    monkeypatch.setattr(app_motion, "is_reduced", lambda: True)


def _stage(qapp, backend, dark=False):
    win = QWidget()
    win.resize(852, 830)
    host = tk.SheetHost(win, is_dark=dark)
    sheet = at.ToonAccountsSheet(backend, is_dark=dark)
    win.show()
    host.open(sheet)
    qapp.processEvents()
    return Stage(sheet, backend, host, win)


def _dispose(stage, qapp):
    focused = qapp.focusWidget()
    if focused is not None:
        focused.clearFocus()
    stage.win.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)


@pytest.fixture
def stage(qapp, still):
    s = _stage(qapp, FakeAccountsBackend.demo())
    yield s
    _dispose(s, qapp)


def _mouse(widget, kind, global_pos: QPoint):
    local = widget.mapFromGlobal(global_pos)
    buttons = Qt.NoButton if kind == QEvent.MouseButtonRelease else Qt.LeftButton
    event = QMouseEvent(kind, QPointF(local), QPointF(global_pos), Qt.LeftButton, buttons,
                        Qt.NoModifier)
    QApplication.sendEvent(widget, event)


# ── The list ───────────────────────────────────────────────────────────────

def test_the_surface_is_registered():
    assert "accounts" in tk.look.surfaces()


def test_rows_follow_the_backends_order_with_their_launch_numbers(stage):
    sheet = stage.sheet
    assert [r.account_id() for r in stage.rows()] == ["t1", "t2", "t3", "t4", "t5"]
    assert [r.number() for r in stage.rows()] == [1, 2, 3, 4, 5]
    assert sheet.counts["ttr"].text() == "5 accounts"
    assert sheet.counts["cc"].text() == "3 accounts"
    assert sheet.title() == "Accounts"


def test_an_empty_game_says_so(qapp, still):
    backend = FakeAccountsBackend(
        [a for a in FakeAccountsBackend.demo().accounts("ttr")])
    s = _stage(qapp, backend)
    try:
        assert s.sheet.counts["cc"].text() == "No accounts yet"
        assert s.sheet.lists["cc"].is_empty() and s.rows("cc") == []
        assert at.EMPTY_TITLE.format(game="Corporate Clash") == \
            "No Corporate Clash accounts yet"
    finally:
        _dispose(s, qapp)


def test_a_rows_status_and_keys(stage):
    row = {r.account_id(): r for r in stage.rows()}
    assert row["t5"].status() == ("Sign-in failed", "bad")
    assert row["t1"].status() == ("", "")
    assert not row["t4"].pencil.isEnabled()                  # no toon seen yet
    assert row["t4"].pencil.toolTip() == ""                  # dimmed, and says nothing
    running = stage.sheet.row("c2")
    assert running.status() == ("Running", "run")
    assert not running.trash.isEnabled()
    assert running.trash.toolTip() == "Stop the game before removing"


# ── The editor ─────────────────────────────────────────────────────────────

def test_the_gear_opens_the_editor_under_its_row_and_closes_it(stage):
    sheet = stage.sheet
    row = sheet.row("t2")
    click = lambda w: QTest.mouseClick(w, Qt.LeftButton)  # noqa: E731
    click(row.gear)
    stage.editor()
    assert (sheet.account_id(), sheet.open_mode()) == ("t2", sheet.EDIT)
    assert row.is_open() and row.gear.is_on()
    panel = sheet.panel()
    # The pointer stands in the row's padding; the panel 2 px under the row.
    assert panel.y() + tk.T.EDIT_POINTER_H == row.y() + row.height() + at.PANEL_TOP
    below = sheet.row("t3")
    assert below.y() >= panel.y() + panel.height() - panel.lip + at.PANEL_BOTTOM - 1
    click(row.gear)
    assert sheet.open_mode() is None and not row.is_open()


def test_a_failed_account_opens_on_its_fix(stage):
    sheet = stage.sheet
    sheet._on_gear("t5")
    editor = stage.editor()
    assert sheet.open_mode() == sheet.FIX
    assert editor.failed == "The last sign-in was rejected. Incorrect username or password."
    assert editor.password.hasFocus()


def test_the_label_and_username_are_saved_as_you_type(stage):
    sheet = stage.sheet
    sheet.open_account("t1")
    editor = stage.editor()
    QTest.keyClicks(editor.label, "Alt")
    assert stage.calls("set_label") == []                     # not per keystroke
    QTest.qWait(at.TYPE_DELAY_MS + 150)
    assert stage.calls("set_label") == [("set_label", "t1", "Alt")]
    editor.username.selectAll()
    QTest.keyClicks(editor.username, "newname")
    QTest.qWait(at.TYPE_DELAY_MS + 150)
    assert stage.calls("save_login") == [("save_login", "t1", "newname", "", True)]


def test_an_emptied_username_is_not_written(stage):
    sheet = stage.sheet
    sheet.open_account("t1")
    editor = stage.editor()
    editor.username.selectAll()
    QTest.keyClick(editor.username, Qt.Key_Backspace)
    QTest.qWait(at.TYPE_DELAY_MS + 150)
    assert stage.calls("save_login") == []
    assert not sheet.close_editor()                           # Done keeps it open
    assert editor.username_error == m.USERNAME_REQUIRED and editor.username.is_bad()
    assert sheet.close_editor(force=True)                     # a close drops the edit
    assert stage.backend.account("t1").username == "demouser"


def test_the_password_is_saved_on_done_not_per_keystroke(stage):
    sheet = stage.sheet
    sheet.open_account("t1")
    editor = stage.editor()
    assert editor.password.placeholderText() == at.SAVED_PLACEHOLDER
    QTest.keyClicks(editor.password, "pw")
    QTest.qWait(at.TYPE_DELAY_MS + 150)
    assert stage.calls("save_login") == []
    QTest.mouseClick(sheet.done_key, Qt.LeftButton)
    assert stage.calls("save_login") == [("save_login", "t1", "demouser", "pw", True)]
    assert sheet.open_mode() is None


def test_enter_is_done(stage):
    sheet = stage.sheet
    sheet.open_account("t1")
    editor = stage.editor()
    QTest.keyClicks(editor.password, "pw")
    QTest.keyClick(editor.password, Qt.Key_Return)
    assert stage.calls("save_login") == [("save_login", "t1", "demouser", "pw", True)]
    assert sheet.open_mode() is None


def test_save_password_off_forgets_the_stored_one_on_done(stage):
    sheet = stage.sheet
    sheet.open_account("t1")
    stage.editor()
    assert sheet.panel().foot_text() == at.FOOT_SAVED
    sheet.save_switch.setChecked(False)
    assert sheet.panel().foot_text() == at.FOOT_ONCE
    QTest.mouseClick(sheet.done_key, Qt.LeftButton)
    assert stage.calls("save_login") == [("save_login", "t1", "demouser", "", False)]


def test_without_a_keyring_the_switch_is_off_and_says_why(qapp, still):
    backend = FakeAccountsBackend.demo()
    backend.set_keyring_available(False)
    s = _stage(qapp, backend)
    try:
        s.sheet.open_account("t1")
        s.editor()
        assert not s.sheet.save_switch.isEnabled() and not s.sheet.save_switch.isChecked()
        assert s.sheet.panel().foot_text() == m.KEYRING_UNAVAILABLE
        assert not s.sheet.forget_key.isVisibleTo(s.sheet.panel())
    finally:
        _dispose(s, qapp)


def test_closing_the_editor_gives_the_focus_back_to_the_gear(stage):
    sheet = stage.sheet
    sheet.open_account("t2")
    assert stage.editor().username.hasFocus()
    sheet.close_editor()
    assert QApplication.focusWidget() is sheet.row("t2").gear


def test_esc_closes_the_editor_not_the_sheet(stage):
    sheet = stage.sheet
    sheet.open_account("t2")
    QTest.keyClick(stage.editor().username, Qt.Key_Escape)
    assert sheet.open_mode() is None
    assert stage.host.is_open()


def test_hiding_the_sheet_writes_the_editor(stage, qapp):
    sheet = stage.sheet
    sheet.open_account("t1")
    stage.editor().label.setText("Main")
    sheet.hide()
    assert stage.calls("set_label") == [("set_label", "t1", "Main")]
    assert sheet.open_mode() is None


# ── Adding ─────────────────────────────────────────────────────────────────

def test_adding_needs_a_username_and_writes_on_done(stage):
    sheet = stage.sheet
    assert sheet.open_add_form("cc")
    editor = stage.editor()
    assert (sheet.current(), sheet.open_mode()) == ("cc", sheet.ADD)
    draft = stage.rows("cc")[-1]
    assert draft.is_draft() and draft.title() == "New account" and draft.number() == 4
    QTest.mouseClick(sheet.done_key, Qt.LeftButton)
    assert editor.username_error == m.USERNAME_REQUIRED and sheet.open_mode() == sheet.ADD
    assert stage.calls("add_account") == []
    editor.label.setText("Alt")
    editor.username.setText("newbie")
    editor.password.setText("pw")
    QTest.mouseClick(sheet.done_key, Qt.LeftButton)
    assert stage.calls("add_account") == [("add_account", "cc", "newbie", "pw", True)]
    new_id = stage.rows("cc")[-1].account_id()
    assert stage.calls("set_label") == [("set_label", new_id, "Alt")]
    assert [r.title() for r in stage.rows("cc")][-1] == "Alt"
    assert sheet.open_mode() is None


def test_a_draft_without_a_username_is_dropped_on_close_with_a_word(stage, monkeypatch):
    sheet = stage.sheet
    said = []
    monkeypatch.setattr(sheet, "_toast", said.append)
    sheet.open_add_form("ttr")
    stage.editor()
    sheet.hide()
    assert said == [at.DROPPED_TOAST]
    assert stage.calls("add_account") == []
    assert [r.account_id() for r in stage.rows()] == ["t1", "t2", "t3", "t4", "t5"]


def test_a_full_game_cannot_add(qapp, still):
    accounts = [m.AccountInfo(f"x{i}", "ttr", f"user{i}", login=m.LOGIN_SAVED)
                for i in range(m.MAX_ACCOUNTS_PER_GAME)]
    s = _stage(qapp, FakeAccountsBackend(accounts))
    try:
        assert not s.sheet.lists["ttr"].add_key.isEnabled()
        assert not s.sheet.open_add_form("ttr")
    finally:
        _dispose(s, qapp)


# ── Toons, forget, remove ──────────────────────────────────────────────────

def test_the_toons_strip_shows_only_when_there_is_a_choice(stage):
    sheet = stage.sheet
    sheet.open_account("t1")                                 # three toons
    editor = stage.editor()
    assert [p.toon.name for p in editor.picks] == ["Flossbud", "Sir Hopper", "Blue Cat"]
    assert [p.shown for p in editor.picks] == [True, False, False]
    QTest.mouseClick(editor.picks[1], Qt.LeftButton)
    assert stage.calls("set_primary") == [("set_primary", "t1", "Sir Hopper")]
    sheet.open_account("t5")                                 # one toon: nothing to pick
    assert not stage.editor().shows_toons()
    sheet.open_account("t4")                                 # none yet: no strip either
    editor = stage.editor()
    assert editor.picks == [] and not editor.shows_toons()


def test_forget_password_asks_in_the_foot_first(stage):
    sheet = stage.sheet
    sheet.open_account("t1")
    editor = stage.editor()
    panel = sheet.panel()
    assert sheet.forget_key in panel.foot_widgets()
    assert sheet.forget_key.isVisibleTo(panel)
    QTest.mouseClick(sheet.forget_key, Qt.LeftButton)
    assert panel.foot_text() == at.FORGET_ASK
    assert not sheet.forget_key.isVisibleTo(panel)          # its confirm in its place
    assert sheet.keep_key.isVisibleTo(sheet.panel()) and sheet.forget_yes.isVisibleTo(
        sheet.panel())
    QTest.mouseClick(sheet.keep_key, Qt.LeftButton)
    assert stage.calls("forget_login") == []
    QTest.mouseClick(sheet.forget_key, Qt.LeftButton)
    QTest.mouseClick(sheet.forget_yes, Qt.LeftButton)
    assert stage.calls("forget_login") == [("forget_login", "t1")]
    assert not sheet.forget_key.isVisibleTo(panel)


def test_a_saved_password_does_not_move_the_password_field(stage):
    """Forget password is in the foot: the field sits where it does with
    or without a saved password (the Designer's 07 note)."""
    sheet = stage.sheet
    sheet.open_account("t1")                                  # saved
    editor = stage.editor()
    saved_y = editor.password.geometry().y()
    assert sheet.forget_key.isVisibleTo(sheet.panel())
    QTest.mouseClick(sheet.forget_key, Qt.LeftButton)
    QTest.mouseClick(sheet.forget_yes, Qt.LeftButton)
    assert not sheet.forget_key.isVisibleTo(sheet.panel())
    assert editor.password.geometry().y() == saved_y


def test_remove_asks_then_removes(stage, monkeypatch):
    asked = []

    def answer(parent, title, body, yes, on_yes):
        asked.append((title, body, yes))
        on_yes()

    monkeypatch.setattr(at, "_confirm", answer)
    QTest.mouseClick(stage.sheet.row("t3").trash, Qt.LeftButton)
    assert asked == [("Remove this account?", m.REMOVE_DETAIL, "Remove")]
    assert stage.calls("remove_account") == [("remove_account", "t3")]
    assert stage.sheet.row("t3") is None
    assert [r.number() for r in stage.rows()] == [1, 2, 3, 4]


def test_remove_uses_the_kit_popup_where_the_window_has_one(stage, monkeypatch):
    monkeypatch.setattr(tk.popup, "host_for", lambda _w: object())
    seen = []
    monkeypatch.setattr(tk, "confirm",
                        lambda parent, title, body, yes: seen.append((title, yes)) or False)
    QTest.mouseClick(stage.sheet.row("t3").trash, Qt.LeftButton)
    assert seen == [("Remove this account?", "Remove")]
    assert stage.calls("remove_account") == []                # Cancel


def test_the_pencil_opens_the_shown_toons_look(stage):
    QTest.mouseClick(stage.sheet.row("t2").pencil, Qt.LeftButton)
    assert stage.calls("open_appearance") == [("open_appearance", "t2", "Hector Pepperoni")]


# ── Order ──────────────────────────────────────────────────────────────────

def test_alt_arrows_move_a_row(stage):
    row = stage.sheet.row("t1")
    row.setFocus()
    QTest.keyClick(row, Qt.Key_Down, Qt.AltModifier)
    assert stage.calls("reorder_accounts") == [
        ("reorder_accounts", "ttr", ["t2", "t1", "t3", "t4", "t5"])]
    assert [r.account_id() for r in stage.rows()] == ["t2", "t1", "t3", "t4", "t5"]
    assert stage.sheet.row("t1").number() == 2 and stage.sheet.row("t1").hasFocus()
    QTest.keyClick(stage.sheet.row("t2"), Qt.Key_Up, Qt.AltModifier)   # already first
    assert len(stage.calls("reorder_accounts")) == 1


def test_dragging_a_row_reorders_and_a_wobble_does_not(stage, qapp):
    lst = stage.sheet.lists["ttr"]
    row = stage.sheet.row("t1")
    start = row.mapToGlobal(QPoint(200, 30))
    _mouse(row, QEvent.MouseButtonPress, start)
    _mouse(row, QEvent.MouseMove, start + QPoint(0, tk.T.DRAG_THRESHOLD - 1))
    assert not lst.is_dragging()
    _mouse(row, QEvent.MouseButtonRelease, start + QPoint(0, tk.T.DRAG_THRESHOLD - 1))
    assert stage.calls("reorder_accounts") == []

    _mouse(row, QEvent.MouseButtonPress, start)
    for dy in (8, 40, 90, 2 * at.ROW_H + 4):
        _mouse(row, QEvent.MouseMove, start + QPoint(0, dy))
    assert lst.is_dragging()
    _mouse(row, QEvent.MouseButtonRelease, start + QPoint(0, 2 * at.ROW_H + 4))
    qapp.processEvents()
    assert stage.calls("reorder_accounts") == [
        ("reorder_accounts", "ttr", ["t2", "t3", "t1", "t4", "t5"])]
    assert [r.number() for r in stage.rows()] == [1, 2, 3, 4, 5]
    assert stage.sheet.row("t1").number() == 3


def test_the_dragged_row_follows_the_pointer_on_paper_and_numbers_pop(stage, qapp, monkeypatch):
    lst = stage.sheet.lists["ttr"]
    rows = list(stage.rows())
    slots = [r.y() for r in rows]
    popped = []
    monkeypatch.setattr(tk.NumKey, "pop", lambda self, delay=0: popped.append(self.number()))
    row = rows[0]
    start = row.mapToGlobal(QPoint(200, 30))
    _mouse(row, QEvent.MouseButtonPress, start)
    for dy in (8, 40, 90):
        _mouse(row, QEvent.MouseMove, start + QPoint(0, dy))
    assert lst.is_dragging() and lst.dragged() is row
    assert row.y() == slots[0] + 90                       # under the pointer
    assert rows[1].y() == slots[0]                        # made room (reduced motion: at once)
    backing = lst._backing
    assert backing is not None and backing.isVisible() and backing.geometry() == row.geometry()
    _mouse(row, QEvent.MouseButtonRelease, start + QPoint(0, 90))
    qapp.processEvents()
    assert not backing.isVisible()
    assert [r.account_id() for r in stage.rows()][:2] == ["t2", "t1"]
    assert sorted(popped) == ["1", "2"]                   # the two numbers that changed


def test_the_grip_lifts_a_row_at_once(stage):
    lst = stage.sheet.lists["ttr"]
    row = stage.sheet.row("t3")
    grip = row.grip
    assert grip.is_active() and grip.toolTip()
    start = grip.mapToGlobal(grip.rect().center())
    _mouse(grip, QEvent.MouseButtonPress, start)
    assert lst.is_dragging() and lst.dragged() is row     # no threshold on the grip
    _mouse(grip, QEvent.MouseMove, start - QPoint(0, 2 * at.ROW_H))
    _mouse(grip, QEvent.MouseButtonRelease, start - QPoint(0, 2 * at.ROW_H))
    assert stage.calls("reorder_accounts") == [
        ("reorder_accounts", "ttr", ["t3", "t1", "t2", "t4", "t5"])]


def test_a_drag_closes_the_open_editor_first(stage):
    sheet = stage.sheet
    sheet.open_account("t2")
    stage.editor().label.setText("Kept")
    row = sheet.row("t4")
    start = row.mapToGlobal(QPoint(200, 30))
    _mouse(row, QEvent.MouseButtonPress, start)
    _mouse(row, QEvent.MouseMove, start + QPoint(0, -20))
    assert sheet.open_mode() is None
    assert stage.calls("set_label") == [("set_label", "t2", "Kept")]
    lst = sheet.lists["ttr"]
    assert lst.is_dragging() and lst.dragged() is row and lst.panel is None
    # It starts from its place with the panel gone, not where it was pressed.
    assert row.y() == 3 * at.ROW_H - 20
    assert [r.y() for r in stage.rows() if r is not row] == [i * at.ROW_H for i in (0, 1, 2, 4)]
    _mouse(row, QEvent.MouseButtonRelease, start + QPoint(0, -20))


# ── The launch question ────────────────────────────────────────────────────

def test_the_launch_question_asks_for_the_password_alone(stage):
    sheet = stage.sheet
    done = []
    sheet.launch_login_finished.connect(lambda aid, ok: done.append((aid, ok)))
    assert sheet.open_launch_login("t4")
    editor = stage.editor()
    assert sheet.launch_login_account() == "t4" and sheet.open_mode() == sheet.LAUNCH
    assert editor.failed == "Enter the password to launch examplename."
    assert editor.username.isReadOnly() and editor.label.isReadOnly()
    assert editor.password.hasFocus() and not editor.shows_toons()
    panel = sheet.panel()
    assert sheet.launch_key.isVisibleTo(panel) and sheet.cancel_key.isVisibleTo(panel)
    assert not sheet.done_key.isVisibleTo(panel)
    assert panel.foot_text() == at.FOOT_SAVED_LAUNCH
    sheet.save_switch.setChecked(False)
    assert panel.foot_text() == at.FOOT_ONCE_LAUNCH

    QTest.mouseClick(sheet.launch_key, Qt.LeftButton)          # nothing typed
    assert editor.password_error == m.PASSWORD_REQUIRED and done == []
    QTest.keyClicks(editor.password, "pw")
    QTest.keyClick(editor.password, Qt.Key_Return)
    assert stage.calls("launch_with_password") == [("launch_with_password", "t4", "pw", False)]
    assert done == [("t4", True)] and sheet.launch_login_account() is None


def test_esc_on_the_launch_question_is_this_accounts_cancel(stage):
    sheet = stage.sheet
    done = []
    sheet.launch_login_finished.connect(lambda aid, ok: done.append((aid, ok)))
    sheet.open_launch_login("t4")
    QTest.keyClick(stage.editor().password, Qt.Key_Escape)
    assert done == [("t4", False)]
    assert sheet.launch_login_account() is None and sheet.open_mode() is None
    assert stage.host.is_open()                                # the sheet stays
    assert stage.calls("launch_with_password") == []


def test_a_drag_does_not_drop_a_launch_question(stage):
    sheet = stage.sheet
    sheet.open_launch_login("t4")
    stage.editor()
    row = sheet.row("t1")
    start = row.mapToGlobal(QPoint(200, 30))
    _mouse(row, QEvent.MouseButtonPress, start)
    _mouse(row, QEvent.MouseMove, start + QPoint(0, 30))
    assert not sheet.lists["ttr"].is_dragging()
    assert sheet.launch_login_account() == "t4"
    _mouse(row, QEvent.MouseButtonRelease, start + QPoint(0, 30))


def test_the_editor_lands_with_motion_on_too(qapp, monkeypatch):
    """With motion, the panel pops in and the field gets the focus when it
    has landed; the rows under it make room at once."""
    import utils.motion as app_motion
    monkeypatch.setattr(app_motion, "is_reduced", lambda: False)
    monkeypatch.setattr(app_motion, "_TEST_DURATION_SCALE", 0.0, raising=False)
    s = _stage(qapp, FakeAccountsBackend.demo())
    try:
        s.sheet.open_account("t1")
        for _ in range(20):
            qapp.processEvents()
        assert s.sheet.editor().username.hasFocus()
        s.sheet.close_editor()
        for _ in range(20):
            qapp.processEvents()
        assert s.sheet.lists["ttr"].panel is None
    finally:
        _dispose(s, qapp)


def test_a_removed_row_slides_out_before_it_goes_and_a_new_one_drops_in(qapp, monkeypatch):
    import utils.motion as app_motion
    fx = tk.fx                                       # the stack's rowNew / rowOut
    monkeypatch.setattr(app_motion, "is_reduced", lambda: False)
    s = _stage(qapp, FakeAccountsBackend.demo())
    try:
        moves = []
        real_play = fx.play
        monkeypatch.setattr(fx, "play", lambda w, key, ms, *a, **k: moves.append(
            (getattr(w, "account_id", lambda: "?")(), key, ms)) or real_play(w, key, ms, *a, **k))
        monkeypatch.setattr(at, "_confirm", lambda parent, title, body, yes, on_yes: on_yes())
        QTest.mouseClick(s.sheet.row("t3").trash, Qt.LeftButton)
        assert moves == [("t3", "row", tk.T.MS_ROW_OUT)]
        assert s.calls("remove_account") == []                 # not until it has gone
        QTest.qWait(tk.T.MS_ROW_OUT + 200)
        assert s.calls("remove_account") == [("remove_account", "t3")]
        assert s.sheet.row("t3") is None

        s.sheet.open_add_form("ttr")
        assert moves[-1] == ("draft:ttr", "row", tk.T.MS_ROW_NEW)
    finally:
        _dispose(s, qapp)


@pytest.mark.parametrize("refused", [(), ("head", "portrait")])
def test_open_account_pictures_update_on_a_cached_outfit_change(
        qapp, still, render_cache, monkeypatch, refused):
    from tests._render_fixtures import complete_set
    facade, store, _ = render_cache
    complete_set(store, "ttr", "Flossbud", "74000002", "#00ff00", refused=refused)
    complete_set(store, "ttr", "Flossbud", "74000001", "#ff0000")
    backend = FakeAccountsBackend.demo()
    backend.main_toon = lambda game: backend.account("t1").primary
    stage = _stage(qapp, backend)
    try:
        stage.sheet.open_account("t1")
        stage.editor()
        QCoreApplication.sendPostedEvents(None, QEvent.UpdateRequest)
        assert stage.sheet.sticker._head.pixelColor(0, 0).name() == "#ff0000"
        drawn = []
        paint = at.paint_disc

        def record(p, rect, toon, *args, **kwargs):
            if toon and toon.name == "Flossbud":
                drawn.append(type(p.device()))
            paint(p, rect, toon, *args, **kwargs)

        monkeypatch.setattr(at, "paint_disc", record)
        facade.discovered("ttr", "Flossbud", "74000002")
        # Deliver only the requested repaints. A later mouse move or an
        # animation could repaint the row even with no cache notification.
        QCoreApplication.sendPostedEvents(None, QEvent.UpdateRequest)
        assert at.AccountRow in drawn
        assert at._ToonPick in drawn
        assert stage.sheet.sticker._head.pixelColor(0, 0).name() == "#00ff00"
    finally:
        _dispose(stage, qapp)
