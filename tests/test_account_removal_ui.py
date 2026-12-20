"""Exercise Remove and retry through the real controls, with an in-memory keyring."""
import os
from dataclasses import replace
from pathlib import Path

import pytest
from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtGui import QTextDocument
from PySide6.QtWidgets import QMessageBox

import utils.motion as motion
from tests.test_credentials_removal_report import ring  # noqa: F401
from tests.test_launchpad_accounts import FakeLauncher, add, click, stage  # noqa: F401
from tests.test_launchpad_window import _dispose, isolated  # noqa: F401
from tests.test_strips_controller import rig as strip_rig  # noqa: F401
from utils import credentials_manager as cm
from utils.toonkit.popup import PopupHost
from utils.widgets.confirm_dialog import ConfirmDialog


@pytest.fixture(autouse=True)
def fake_only(monkeypatch):
    monkeypatch.setattr(cm.CredentialsManager, "_init_macos_vault", lambda self: None)
    monkeypatch.setattr(cm.CredentialsManager, "_recover_password_from_compatible_backends",
                        lambda self, aid: "")


@pytest.fixture
def classic(isolated, ring, monkeypatch, qapp):
    import main
    monkeypatch.setenv("TTMT_NEXT_UI", "0")
    monkeypatch.setattr(main, "_quit_app_after_main_window_close", lambda: None)
    monkeypatch.setattr(motion, "is_reduced", lambda: True)
    win = main._main_window_class()()
    win.keyring = ring
    tab = win.launch_tab
    tab.cred_manager._probe_complete = tab.cred_manager._use_keyring = True
    tab._grandstand_credential_kind = "ok"
    win.resize(1080, 920)
    win.show()
    win.stack.setCurrentWidget(tab)
    qapp.processEvents()
    yield win
    _dispose(win, qapp)


class Questions(list):
    """Click through confirmations unless the test chooses another answer."""
    def __init__(self):
        super().__init__()
        self.answer = "anyway"
        self.prompts = []


@pytest.fixture
def dialogs(monkeypatch):
    questions, notices = Questions(), []
    confirm, popup = ConfirmDialog.exec, PopupHost.exec

    def choose(title, body, keep, proceed, default, close):
        questions.prompts.append((title, body, keep.text(), proceed.text(), default))
        answer = questions.answer
        if answer == "close":
            close()
        elif answer == "escape":
            QTest.keyClick(keep, Qt.Key_Escape)
        else:
            click(proceed if answer == "anyway" else keep)

    def classic_ask(dialog):
        questions.append(dialog.windowTitle())
        if dialog.windowTitle().endswith("anyway?"):
            QTimer.singleShot(0, dialog, lambda: choose(
                dialog.windowTitle(), dialog.body_label.text(), dialog.cancel_btn,
                dialog.confirm_btn, dialog.cancel_btn.isDefault(), dialog.close))
        else:
            QTimer.singleShot(0, dialog, lambda: click(dialog.confirm_btn))
        return confirm(dialog)

    def warning(owner, title, words):
        text = QTextDocument()
        text.setHtml(words)
        notices.append(text.toPlainText())

    def toon_ask(host, card, *args):
        if len(card.keys()) == 2:
            questions.append(card.title())
        else:
            notices.append(card.body_text())
        if card.title().endswith("anyway?"):
            QTimer.singleShot(0, card, lambda: choose(
                card.title(), card.body_text(), card.key(""), card.key("ok"),
                card.default_key() is card.key(""), host.abort))
        else:
            QTimer.singleShot(0, card, lambda: click(card.key("ok")))
        return popup(host, card, *args)

    monkeypatch.setattr(ConfirmDialog, "exec", classic_ask)
    monkeypatch.setattr(QMessageBox, "warning", warning)
    monkeypatch.setattr(PopupHost, "exec", toon_ask)
    return questions, notices


def saved(win, aid):
    return bool(win.keyring.store.get((cm.keyring_service(), aid)))


def block_copy(win):
    path = Path(win.launch_tab.cred_manager.recovery.path + ".damaged.7")
    assert path.parent == Path(os.environ["TTMT_CONFIG_DIR"])
    path.mkdir()
    return path


def test_remove_then_label_save_cannot_restore_the_prefilled_password(classic, dialogs, qapp):
    tab = classic.launch_tab
    aid = add(classic, "ttr", "first", label="First")
    block_copy(classic)
    tab._open_account_sheet("ttr", aid)
    qapp.processEvents()
    sheet = tab.grandstand.account_sheet
    assert sheet.password_input.text() and sheet.remove_button.isVisible()
    click(sheet.remove_button)
    qapp.processEvents()
    assert list(map(len, dialogs)) == [1, 1]
    assert not saved(classic, aid)
    if not sheet.is_open():
        tab._open_account_sheet("ttr", aid)
        qapp.processEvents()
    sheet.label_input.setText("Updated")
    click(tab.grandstand.sheet.save_button)
    qapp.processEvents()
    assert not saved(classic, aid)
    assert not sheet.password_input.text()


def test_old_save_snapshot_is_refused_even_after_reopening(classic, dialogs, qapp):
    tab = classic.launch_tab
    aid = add(classic, "ttr", "first")
    block_copy(classic)
    tab._open_account_sheet("ttr", aid)
    qapp.processEvents()
    sheet = tab.grandstand.account_sheet
    live = sheet.draft()
    old = replace(live)
    click(sheet.remove_button)
    qapp.processEvents()
    closed = not sheet.is_open() and not sheet.password_input.text()
    tab._open_account_sheet("ttr", aid)
    sheet.label_input.setText("New draft")
    QTimer.singleShot(0, lambda: tab._on_account_save("ttr", old))
    qapp.processEvents()
    assert not saved(classic, aid)
    assert closed and not live.password
    assert sheet.is_open() and sheet.label_input.text() == "New draft"
    sheet.password_input.setText("replacement")
    click(tab.grandstand.sheet.save_button)
    assert classic.keyring.store[cm.keyring_service(), aid] == "replacement"


def test_clear_invalidates_the_open_classic_draft(classic, qapp):
    tab = classic.launch_tab
    aid = add(classic, "ttr", "first")
    tab._open_account_sheet("ttr", aid)
    qapp.processEvents()
    sheet = tab.grandstand.account_sheet
    old = replace(sheet.draft())
    tab.clear_all_credentials()
    tab._on_account_save("ttr", old)
    assert not saved(classic, aid)
    assert not sheet.is_open() and not sheet.password_input.text()


def test_launchpad_drops_only_the_removed_accounts_draft(stage, dialogs, qapp):
    first = add(stage, "ttr", "first")
    other = add(stage, "ttr", "other")
    block_copy(stage)
    stage.open_account(first)
    qapp.processEvents()
    sheet = stage.accounts_sheet
    sheet.editor().password.setText("typed")
    assert not stage.launch_tab.delete_account_confirmed("ttr", other)
    assert sheet.editor().password.text() == "typed"
    assert not stage.launch_tab.delete_account_confirmed("ttr", first)
    sheet.close_editor(force=True)
    assert not saved(stage, first) and not saved(stage, other)
    qapp.processEvents()


def test_a_second_modal_editor_cannot_save_a_previous_login(classic, dialogs, monkeypatch):
    from utils.widgets.account_editor import AccountEditor
    tab = classic.launch_tab
    aid = add(classic, "ttr", "first")
    block_copy(classic)
    closed = []

    def show(editor):
        old = editor.password_input.text()
        assert old and not tab.delete_account_confirmed("ttr", aid)
        closed.append(not editor.password_input.text())
        editor.account_saved.emit("Late", "first", old)

    monkeypatch.setattr(AccountEditor, "exec", show)
    tab._on_tile_edit("ttr", aid)
    assert not saved(classic, aid) and closed == [True]


def test_forget_discards_the_password_typed_before_confirmation(stage, qapp):
    aid = add(stage, "ttr", "first")
    stage.open_account(aid)
    qapp.processEvents()
    sheet = stage.accounts_sheet
    sheet.editor().password.setText("typed")
    click(sheet.forget_key)
    click(sheet.forget_yes)
    assert not saved(stage, aid)
    click(sheet.done_key)
    assert not saved(stage, aid)


def settle_until(condition):
    from time import monotonic
    from PySide6.QtTest import QTest

    end = monotonic() + 4
    while not condition() and monotonic() < end:
        QTest.qWait(15)
    assert condition()


@pytest.mark.parametrize("animated,reopen", [(False, False), (False, True), (True, True)])
def test_surviving_row_accepts_another_trash_click(stage, dialogs, monkeypatch, qapp, animated, reopen):
    from utils.widgets.launchpad.header import SHEET_ACCOUNTS
    aid = add(stage, "ttr", "first")
    neighbor = add(stage, "ttr", "second")
    blocked = block_copy(stage)
    stage.open_sheet(SHEET_ACCOUNTS)
    qapp.processEvents()
    sheet = stage.accounts_sheet
    initial = sheet.row(aid).geometry()
    monkeypatch.setattr(motion, "is_reduced", lambda: not animated)
    questions, notices = dialogs
    click(sheet.row(aid).trash)
    settle_until(lambda: len(notices) == 1)
    blocked.rmdir()
    row = sheet.row(aid)
    assert row.isVisible() and row.graphicsEffect() is None
    assert row.geometry() == initial and row.fade() == 1.0
    if reopen:
        stage.open_sheet(None)
        settle_until(lambda: not sheet.isVisible())
        stage.open_sheet(SHEET_ACCOUNTS)
        settle_until(lambda: sheet.isVisible() and sheet.row(aid).fade() == 1.0)
    row = sheet.row(aid)
    enabled = row.isEnabled() and row.gear.isEnabled() and row.trash.isEnabled()
    click(row.trash)
    assert len(questions) == 2 and enabled
    settle_until(lambda: sheet.row(aid) is None)
    assert sheet.row(neighbor).isEnabled() and saved(stage, neighbor)


def test_restoring_a_surviving_row_does_not_reenable_trash_for_a_running_game(
        stage, dialogs, monkeypatch, qapp):
    from services.ttr_login_service import LoginState
    from utils.widgets.launchpad.header import SHEET_ACCOUNTS
    aid = add(stage, "ttr", "first")
    stage.open_sheet(SHEET_ACCOUNTS)
    qapp.processEvents()
    tab = stage.launch_tab

    def start_during_removal(game, account_id):
        slot = tab._slots[game][account_id]
        slot.launcher = FakeLauncher()
        slot.launcher.running = True
        tab._update_status(game, account_id, LoginState.RUNNING, "Running")
        return False

    monkeypatch.setattr(tab, "delete_account_confirmed", start_during_removal)
    click(stage.accounts_sheet.row(aid).trash)
    qapp.processEvents()
    row = stage.accounts_sheet.row(aid)
    assert row.account.running and row.isEnabled() and row.gear.isEnabled()
    assert not row.trash.isEnabled()


@pytest.mark.parametrize("window", ["classic", "stage"])
@pytest.mark.parametrize("failure", ["folder", "readback", "no-login"])
def test_the_notice_and_logs_say_only_what_was_verified(
        request, window, failure, dialogs, monkeypatch, qapp):
    from utils.widgets.launchpad.header import SHEET_ACCOUNTS
    win = request.getfixturevalue(window)
    tab = win.launch_tab
    aid = add(win, "ttr", "first", password="" if failure == "no-login" else "pw")
    if window == "stage":
        win.open_sheet(SHEET_ACCOUNTS)
        button = win.accounts_sheet.row(aid).trash
    else:
        tab._open_account_sheet("ttr", aid)
        button = tab.grandstand.account_sheet.remove_button
    qapp.processEvents()
    folder = Path(tab.cred_manager.recovery.path).parent
    log, debug = [], []
    monkeypatch.setattr(tab, "log", lambda line, *a, **kw: log.append(line))
    monkeypatch.setattr(cm, "_dbg", debug.append)
    if failure == "folder":
        original = os.listdir

        def listing(path="."):
            if str(path) == str(folder):
                raise PermissionError
            return original(path)

        monkeypatch.setattr(os, "listdir", listing)
    elif failure == "readback":
        def unavailable(service, user):
            raise RuntimeError("test service unavailable")

        monkeypatch.setattr(win.keyring, "get_password", unavailable)
    else:
        assert not saved(win, aid)
        block_copy(win)
    click(button)
    questions, notices = dialogs
    settle_until(lambda: len(notices) == 1)
    assert len(questions) == 1 and not saved(win, aid)
    line = next(line for line in log if line.startswith("[Credentials] Delete:"))
    assert aid[:8] in line and "accounts.json" not in line
    assert tab._global_index_of(aid) is not None
    body = notices[0]
    if failure == "folder":
        assert "could not be checked" in body and "could not be checked" in line
        assert "could not be cleaned" not in body
    elif failure == "readback":
        for words in (body, line, " ".join(debug)):
            assert "could not be confirmed" in words
            assert "still saved" not in words and "still stored" not in words
    else:
        assert "login was removed" not in body and "no saved login" in body
        assert "accounts.json.damaged.7" in body


def test_blocked_copy_cancels_clash_sign_in_and_ignores_a_late_token(stage, dialogs):
    from services.ttr_login_service import LoginState

    tab = stage.launch_tab
    aid = add(stage, "cc", "clash")
    block_copy(stage)
    worker, _ = tab._make_launchers("cc", aid)
    tab._update_status("cc", aid, LoginState.LOGGING_IN, "Signing in")

    assert not tab.delete_account_confirmed("cc", aid)
    settle_until(lambda: len(dialogs[1]) == 1)
    # A token already queued on the GUI thread can still arrive after disconnect.
    tab._on_token_obtained("cc", aid, worker, "late-token")
    assert not any(key[1] == aid for key in stage.keyring.store)
    slot = tab._slots["cc"][aid]
    assert slot.worker is None and slot.state == LoginState.IDLE


@pytest.mark.parametrize("window", ["classic", "stage"])
def test_missing_keyring_delete_from_real_controls(window, request, dialogs, monkeypatch, qapp):
    from utils.widgets.launchpad.header import SHEET_ACCOUNTS

    questions, notices = dialogs

    win = request.getfixturevalue(window)
    aid = add(win, "ttr", "one")
    tab = win.launch_tab
    creds = tab.cred_manager
    # Rows from released versions have neither marker, even without a wallet.
    creds._accounts[0].pop(cm.NO_SAVED_PASSWORD_KEY, None)
    creds._save()
    tab._toon_bridge.record_launch(503, "ttr", aid)
    tab.capture_toon(503, "First")
    tab._recent_launches.record(aid)
    path = Path(creds._path)
    copy = Path(str(path) + ".damaged.1")
    before = path.read_bytes()
    copy.write_bytes(before)
    _offline(win, monkeypatch)
    for n, answer in enumerate(("keep", "escape", "close", "anyway"), 1):
        creds = cm.CredentialsManager()
        creds._probe_complete, creds._use_keyring = True, False
        tab.cred_manager = creds
        creds.hold_password_for_session(aid, "temporary")
        questions.answer = answer
        if window == "stage":
            if n == 1:
                win.open_sheet(SHEET_ACCOUNTS)
                win.accounts_sheet.open_account(aid)
                win.accounts_sheet.editor().password.setText("draft")
            button = win.accounts_sheet.row(aid).trash
        else:
            if n == 1:
                tab._open_account_sheet("ttr", aid)
                tab.grandstand.account_sheet.password_input.setText("draft")
            button = tab.grandstand.account_sheet.remove_button
        qapp.processEvents()
        assert button.isVisible() and button.isEnabled()
        click(button)
        settle_until(lambda: notices or len(questions.prompts) == n)
        assert not notices
        title, body, keep, go, default = questions.prompts[-1]
        assert (title, keep, go, default) == ("Delete anyway?", "Keep account", "Delete anyway", True)
        assert ("MultiTool can't reach a keyring. If a password for this account was saved "
                "in one earlier, it stays there, and MultiTool can't remove it later.") in body
        assert "Start the keyring service, restart MultiTool and try again." in body
        if answer != "anyway":
            if window == "stage":
                assert win.accounts_sheet.editor().password.text() == "draft"
            else:
                assert tab.grandstand.account_sheet.password_input.text() == "draft"
            assert path.read_bytes() == copy.read_bytes() == before
            assert creds.has_session_password(aid)
            assert tab._toon_bridge.account_for_pid(503) is not None
            assert tab._recent_toons.list(aid) and aid in tab._recent_launches.ordered_ids()
    assert not creds.has_session_password(aid)
    assert not copy.exists() and cm.CredentialsManager().count() == 0
    assert tab._toon_bridge.account_for_pid(503) is None
    assert not tab._recent_toons.list(aid) and aid not in tab._recent_launches.ordered_ids()
    assert saved(win, aid)


def _offline(win, monkeypatch):
    from keyring.errors import NoKeyringError

    def offline(service, user):
        raise NoKeyringError("service offline")

    monkeypatch.setattr(win.keyring, "delete_password", offline)
    monkeypatch.setattr(win.keyring, "get_password", offline)


@pytest.mark.parametrize("window", ["classic", "stage"])
def test_missing_keyring_clear_warns_after_clearing_memory(window, request, dialogs, monkeypatch):
    win = request.getfixturevalue(window)
    aid = add(win, "ttr", "one")
    creds = win.launch_tab.cred_manager
    creds.hold_password_for_session(aid, "temporary")
    _offline(win, monkeypatch)
    if window == "stage":
        win._on_clear_credentials()
    else:
        win.on_clear_credentials_requested()
    settle_until(lambda: len(dialogs[1]) == 1)
    assert not dialogs[0] and saved(win, aid) and not creds.has_session_password(aid)
    assert "stays there" in dialogs[1][0]
    assert "Start the keyring service, restart MultiTool and try again." in dialogs[1][0]


@pytest.mark.parametrize("window", ["classic", "stage"])
def test_missing_keyring_forget_keeps_login_until_confirmed(
        window, request, dialogs, monkeypatch, qapp):
    from utils.widgets.launchpad.header import SHEET_ACCOUNTS

    questions, notices = dialogs
    win = request.getfixturevalue(window)
    aid = add(win, "ttr", "one")
    tab = win.launch_tab
    if window == "stage":
        win.open_sheet(SHEET_ACCOUNTS)
        sheet = win.accounts_sheet
        sheet.open_account(aid)
        qapp.processEvents()
    tab.cred_manager.hold_password_for_session(aid, "temporary")
    _offline(win, monkeypatch)
    for answer in ("keep", "anyway"):
        questions.answer = answer
        if window == "stage":
            assert sheet.forget_key.isVisible()
            click(sheet.forget_key)
            click(sheet.forget_yes)
        else:
            assert tab.sheet_update_account(aid, password="") == (answer == "anyway")
        assert not notices
        title, body, keep, go, default = questions.prompts[-1]
        assert (title, keep, go, default) == ("Forget anyway?", "Keep login", "Forget anyway", True)
        assert "restart MultiTool" in body
        assert tab.cred_manager.has_session_password(aid) == (answer == "keep")
        assert saved(win, aid) and tab._global_index_of(aid) is not None


@pytest.mark.parametrize("action", ["delete", "forget"])
def test_missing_keyring_anyway_cancels_pending_sign_in(stage, action, dialogs, monkeypatch):
    from services.ttr_login_service import LoginState

    questions, notices = dialogs
    tab = stage.launch_tab
    aid = add(stage, "cc", "clash")
    worker, _ = tab._make_launchers("cc", aid)
    tab._update_status("cc", aid, LoginState.LOGGING_IN, "Signing in")
    _offline(stage, monkeypatch)
    if action == "delete":
        assert tab.delete_account_confirmed("cc", aid)
    else:
        assert tab.sheet_update_account(aid, password="")
    tab._on_token_obtained("cc", aid, worker, "late-token")
    assert (cm.cc_token_service(), aid) not in stage.keyring.store
    assert len(questions.prompts) == 1 and not notices


@pytest.mark.parametrize("action", ["delete", "forget", "clear"])
def test_legacy_file_failure_leaves_a_retry_notice(stage, dialogs, monkeypatch, action):
    tab = stage.launch_tab
    cmgr = tab.cred_manager
    aid = add(stage, "ttr", "one")
    monkeypatch.setattr(cmgr, "_remove_v1_login", lambda uid: False)
    monkeypatch.setattr(cmgr, "_remove_v1_files", lambda report: False)
    if action == "delete":
        assert not tab.delete_account_confirmed("ttr", aid)
    elif action == "forget":
        stage.accounts_backend.forget_login(aid)
    else:
        stage._on_clear_credentials()
    settle_until(lambda: len(dialogs[1]) == 1)
    body = dialogs[1][0]
    assert "credentials.enc" in body and "settings folder" in body
    assert "no saved login" not in body and "Unlock your keyring" not in body
    assert tab._global_index_of(aid) is not None
    if action != "clear":
        assert saved(stage, aid)


@pytest.mark.parametrize("action", ["classic-delete", "stage-delete", "forget"])
def test_unreadable_legacy_file_warns_without_blocking_removal(action, request, dialogs, monkeypatch):
    win = request.getfixturevalue("classic" if action == "classic-delete" else "stage")
    tab = win.launch_tab
    aid = add(win, "ttr", "one")
    monkeypatch.setattr(tab.cred_manager, "_remove_v1_login", lambda uid: None)
    if action == "forget":
        win.accounts_backend.forget_login(aid)
    else:
        assert tab.delete_account_confirmed("ttr", aid)
    settle_until(lambda: len(dialogs[1]) == 1)
    assert not saved(win, aid)
    body = dialogs[1][0]
    assert "credentials.enc" in body and "read" in body and "by hand" in body


def test_removed_account_loses_history_and_capture_but_not_live_strip_or_sync(
        stage, strip_rig, tmp_path, monkeypatch):
    from tests.test_strips_controller import click as press, model, settle
    from tests.toon_session_harness import Rig
    from utils.game_registry import GameRegistry
    from utils.settings_keys import CLICK_SYNC_ENABLED
    from utils.strips import layout

    tab = stage.launch_tab
    removed = add(stage, "ttr", "first")
    kept = add(stage, "ttr", "other")
    launcher = FakeLauncher()
    launcher.running = True
    tab._slots["ttr"][removed].launcher = launcher
    tab._toon_bridge.record_launch(501, "ttr", removed)
    tab._toon_bridge.record_launch(502, "ttr", kept)
    tab._recent_launches.record(kept)
    tab._recent_launches.record(removed)
    monkeypatch.setattr(GameRegistry, "pid_for_window", staticmethod({"101": 501, "102": 502}.get))

    live = Rig(tmp_path, windows=["101", "102"], settings={CLICK_SYNC_ENABLED: True})
    try:
        live.session.set_toon_capture_sink(tab.capture_toon)
        live.ttr("101", "First Toon", laff=9)
        live.ttr("102", "Other Toon", laff=20)
        tab._recent_toons.set_primary(removed, "First Toon")
        assert tab._recent_toons.primary_name(removed) == "First Toon"
        _, controller, _ = strip_rig(session=live.session)
        surface = controller.follower.surface("101")
        press(controller, "101", layout.CLICK_SYNC)
        press(controller, "102", layout.CLICK_SYNC)
        assert model(controller, "101").click_sync_state == "active"

        assert tab.delete_account_confirmed("ttr", removed)
        live.ttr("101", "New Toon", laff=11)
        live.ttr("102", "Other Toon", laff=21)
        settle()
        assert launcher.running and not launcher.killed
        assert controller.follower.surface("101") is surface and surface.is_presented()
        assert model(controller, "101").name == "New Toon"
        assert model(controller, "101").click_sync_state == "active"
        press(controller, "101", layout.CLICK_SYNC)
        assert live.click_sync.members() == {1}
        press(controller, "101", layout.CLICK_SYNC)
        assert live.click_sync.members() == {0, 1}
        assert tab._toon_bridge.account_for_pid(501) is None
        assert tab._recent_toons.list(removed) == []
        assert tab._recent_toons.primary_name(removed) is None
        assert tab._recent_launches.ordered_ids() == [kept]
        assert tab._recent_toons.get(kept).laff == 21
    finally:
        live.close()


def test_blocked_delete_keeps_toon_history_and_capture(stage, dialogs):
    tab = stage.launch_tab
    aid = add(stage, "cc", "clash")
    tab._toon_bridge.record_launch(503, "cc", aid)
    tab.capture_toon(503, "First")
    block_copy(stage)
    assert not tab.delete_account_confirmed("cc", aid)
    settle_until(lambda: len(dialogs[1]) == 1)
    tab.capture_toon(503, "Second")
    assert {r.toon_name for r in tab._recent_toons.list(aid)} == {"First", "Second"}
