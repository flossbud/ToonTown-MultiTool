"""Exercise Remove and retry through the real controls, with an in-memory keyring."""
import os
from dataclasses import replace
from pathlib import Path

import pytest
from PySide6.QtCore import QTimer
from PySide6.QtGui import QTextDocument
from PySide6.QtWidgets import QMessageBox

import utils.motion as motion
from tests.test_credentials_removal_report import ring  # noqa: F401
from tests.test_launchpad_accounts import add, click, stage  # noqa: F401
from tests.test_launchpad_window import _dispose, isolated  # noqa: F401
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


@pytest.fixture
def dialogs(monkeypatch):
    questions, notices = [], []
    confirm, popup = ConfirmDialog.exec, PopupHost.exec

    def classic_ask(dialog):
        questions.append(dialog.windowTitle())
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
