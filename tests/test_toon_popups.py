"""The launcher window's popups on the toon card: their words, their keys,
what each answer means, and which windows get them."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QKeyEvent
from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QLineEdit, QMessageBox, QWidget

import utils.motion as app_motion
from utils import toonkit as tk
from utils.toonkit import look
from utils.widgets.launchpad import popups


@pytest.fixture(autouse=True)
def _still(qapp, monkeypatch):
    monkeypatch.setattr(app_motion, "_TEST_DURATION_SCALE", 0.0, raising=False)
    monkeypatch.setattr(app_motion, "is_reduced", lambda: True)


@pytest.fixture
def win(qapp):
    w = QWidget()
    w.resize(852, 830)
    w.toon_popup_host = tk.PopupHost(w, is_dark=False)
    w.errors = []
    w.show()
    qapp.processEvents()
    yield w
    w.toon_popup_host.abort()
    w.close()
    if w.errors:
        raise w.errors[0]


def _answering(win, value, seen=None, before=None):
    """Answer the popup once it is up, as its key would. A failure in here
    would leave the popup waiting for good, so it closes the popup and is
    raised when the test ends."""
    def go():
        host = win.toon_popup_host
        try:
            card = host.current()
            assert card is not None, "no popup came up"
            if seen is not None:
                seen.append(card)
            if before is not None:
                before(card)
            if value is None:
                host.event(QKeyEvent(QEvent.KeyPress, Qt.Key_Escape, Qt.NoModifier))
            else:
                card.key(value).click()
        except BaseException as e:  # noqa: BLE001
            win.errors.append(e)
            host.abort()
    QTimer.singleShot(0, go)


def _texts(card):
    return [text for _kind, text in card.blocks()]


def _keys(card):
    return [(k.text(), k.tone()) for k in card.keys()]


def test_popups_is_a_registered_surface():
    assert "popups" in look.surfaces()


def test_only_a_window_with_a_popup_host_asks_on_the_card(qapp, win):
    child = QWidget(win)
    assert popups.can_ask(win) and popups.can_ask(child)
    plain = QWidget()
    assert not popups.can_ask(plain) and not popups.can_ask(None)
    with pytest.raises(RuntimeError):
        popups.confirm_xdotool(plain)


# ── the design's five, word for word ─────────────────────────────────────
def test_keep_alive_asks_with_the_warning_and_cancel_is_the_default(qapp, win):
    seen = []
    _answering(win, "ok", seen)
    assert popups.ask_keep_alive(win) is True
    card = seen[0]
    assert card.title() == "Enable Keep-Alive?" and card.plate._tone == "danger"
    assert [k for k, _ in card.blocks()] == ["text", "risk", "fine"]
    assert _texts(card) == [
        "Keep-Alive sends key presses to your toon windows while you are not playing.",
        "Toontown Rewritten and Corporate Clash both prohibit automation tools like this. "
        "Using Keep-Alive, especially in public areas, can lead to warnings, suspension or "
        "permanent termination of your account.",
        "ToonTown MultiTool is provided as-is and accepts no responsibility for what happens "
        "if you use it."]
    assert _keys(card) == [("Cancel", "plain"), ("Enable Keep-Alive", "warn")]
    assert card.default_key().text() == "Cancel"
    _answering(win, None)
    assert popups.ask_keep_alive(win) is False          # Esc
    _answering(win, "")
    assert popups.ask_keep_alive(win) is False          # Cancel


def test_the_one_consent_goes_to_the_card_in_a_toon_window(qapp, win, monkeypatch):
    from utils.widgets import keep_alive_consent as consent
    monkeypatch.setattr(QMessageBox, "exec", lambda self: pytest.fail("the old box came up"))
    asked = []
    monkeypatch.setattr(popups, "ask_keep_alive", lambda parent: asked.append(parent) or True)
    assert consent.ask_keep_alive_consent(win) is True
    assert asked == [win]


def test_the_one_consent_keeps_its_message_box_elsewhere(qapp, monkeypatch):
    from utils.widgets import keep_alive_consent as consent
    monkeypatch.setattr(popups, "ask_keep_alive", lambda parent: pytest.fail("the card came up"))
    shown = []
    monkeypatch.setattr(QMessageBox, "exec", lambda self: shown.append(self.windowTitle()))
    plain = QWidget()
    assert consent.ask_keep_alive_consent(plain) is False
    assert shown == [consent.TITLE]


def test_xdotool_warns_and_keeps_xlib_by_default(qapp, win):
    seen = []
    _answering(win, "ok", seen)
    assert popups.confirm_xdotool(win) is True
    card = seen[0]
    assert card.title() == "Switch to xdotool?"
    assert card.blocks() == [
        ("risk", "On GNOME Wayland, xdotool triggers repeated Remote Desktop permission "
                 "prompts and will likely break input sending."),
        ("text", "Xlib is strongly recommended here."),
        ("fine", "Switching restarts the input service.")]
    assert _keys(card) == [("Keep Xlib", "plain"), ("Switch anyway", "warn")]
    assert card.default_key().text() == "Keep Xlib"
    _answering(win, None)
    assert popups.confirm_xdotool(win) is False


def test_clear_credentials_says_what_clearing_does_here(qapp, win):
    seen = []
    _answering(win, "", seen)
    assert popups.confirm_clear_credentials(win) is False
    card = seen[0]
    assert card.title() == "Clear stored credentials?"
    assert _texts(card) == [
        "This deletes every saved Toontown Rewritten and Corporate Clash password from "
        "your system keyring. It can’t be undone.",
        "Your accounts stay in the list. You will need to enter each password again "
        "before launching."]                    # the design's words, true again
    assert _keys(card) == [("Cancel", "plain"), ("Clear credentials", "danger")]
    assert card.default_key().text() == "Cancel"
    _answering(win, "ok")
    assert popups.confirm_clear_credentials(win) is True


def test_login_failed_names_the_game_the_account_and_the_reason(qapp):
    card = popups.login_failed_card("ttr", 1, "No password is saved for demouser27.")
    assert card.title() == "Toontown Rewritten login failed"
    assert card.blocks() == [("text", "Account 1 couldn’t sign in."),
                             ("message", "No password is saved for demouser27.")]
    assert _keys(card) == [("Edit sign-in", "plain"), ("OK", "primary")]
    assert card.default_key().text() == "OK"
    card = popups.login_failed_card("cc", 3, "x", more=2)
    assert card.title() == "Corporate Clash login failed"
    assert card.blocks()[-1] == ("fine", "2 more accounts failed the same way.")
    card = popups.login_failed_card("cc", 3, "x", more=1, can_edit=False)
    assert card.blocks()[-1] == ("fine", "1 more account failed the same way.")
    assert _keys(card) == [("OK", "primary")]


def _fails(win, edits=None):
    return popups.LoginFailedCards(win, edits.append if edits is not None else None)


def _answer_now(win, value):
    host = win.toon_popup_host
    card = host.current()
    assert card is not None, "no popup is up"
    if value is None:
        host.event(QKeyEvent(QEvent.KeyPress, Qt.Key_Escape, Qt.NoModifier))
    else:
        card.key(value).click()


def _settle(qapp):
    for _ in range(3):
        qapp.processEvents()


def test_failures_with_one_message_share_one_card_that_counts_them(qapp, win):
    host = win.toon_popup_host
    cards = _fails(win)
    cards.add("ttr", "a1", 1, "Server is down.")
    card = host.current()
    assert card is not None and card.blocks()[-1] == ("message", "Server is down.")
    height = host.card_rect().height()
    for n, aid in enumerate(("a2", "a3", "a4"), start=1):
        cards.add("ttr", aid, n + 1, "Server is down.")
        assert host.current() is card                    # the same card, counted live
        word = "account" if n == 1 else "accounts"
        assert card.blocks()[-1] == ("fine", f"{n} more {word} failed the same way.")
    assert card.blocks()[0] == ("text", "Account 1 couldn’t sign in.")
    assert host.card_rect().height() > height            # the line made room for itself
    assert card.geometry() == host.card_rect()
    assert cards.waiting() == [("ttr", "Server is down.", 3)]
    _answer_now(win, "ok")
    _settle(qapp)
    assert host.current() is None and cards.waiting() == []


def test_a_different_message_gets_its_own_card_after_the_first(qapp, win):
    host = win.toon_popup_host
    cards = _fails(win)
    cards.add("ttr", "a1", 1, "Wrong password.")
    cards.add("ttr", "a2", 2, "Server is down.")
    cards.add("ttr", "a3", 3, "Server is down.")
    first = host.current()
    assert first.blocks() == [("text", "Account 1 couldn’t sign in."),
                              ("message", "Wrong password.")]
    _answer_now(win, "ok")
    _settle(qapp)
    second = host.current()
    assert second is not None and second is not first
    assert second.blocks() == [("text", "Account 2 couldn’t sign in."),
                               ("message", "Server is down."),
                               ("fine", "1 more account failed the same way.")]
    _answer_now(win, None)                               # Esc answers it too
    _settle(qapp)
    assert host.current() is None and cards.waiting() == []


def test_the_same_message_in_another_game_is_another_card(qapp, win):
    cards = _fails(win)
    cards.add("ttr", "a1", 1, "Server is down.")
    cards.add("cc", "c1", 1, "Server is down.")
    assert cards.waiting() == [("ttr", "Server is down.", 0), ("cc", "Server is down.", 0)]


def test_a_failure_after_the_card_was_answered_opens_a_new_one(qapp, win):
    host = win.toon_popup_host
    cards = _fails(win)
    cards.add("ttr", "a1", 1, "Server is down.")
    first = host.current()
    _answer_now(win, "ok")
    cards.add("ttr", "a2", 2, "Server is down.")         # the batch ended with the answer
    assert first.blocks()[-1] == ("message", "Server is down.")
    _settle(qapp)
    second = host.current()
    assert second is not None and second is not first
    assert second.blocks() == [("text", "Account 2 couldn’t sign in."),
                               ("message", "Server is down.")]
    _answer_now(win, "ok")
    _settle(qapp)


def test_failures_wait_behind_another_popup_and_are_counted_there(qapp, win):
    host = win.toon_popup_host
    other = tk.PopupCard("Something else", "x", [tk.PopupKey("OK", "ok", default=True)])
    assert host.open(other)
    cards = _fails(win)
    cards.add("ttr", "a1", 1, "Server is down.")
    cards.add("ttr", "a2", 2, "Server is down.")
    assert host.current() is other
    assert cards.waiting() == [("ttr", "Server is down.", 1)]
    _answer_now(win, "ok")
    _settle(qapp)
    card = host.current()
    assert card is not None and card is not other
    assert card.blocks()[-1] == ("fine", "1 more account failed the same way.")
    _answer_now(win, "ok")
    _settle(qapp)


def test_edit_sign_in_is_for_the_first_account_of_the_batch(qapp, win):
    host = win.toon_popup_host
    edits = []
    cards = _fails(win, edits)
    cards.add("ttr", "a1", 1, "Wrong password.")
    cards.add("ttr", "a2", 2, "Wrong password.")
    assert _keys(host.current()) == [("Edit sign-in", "plain"), ("OK", "primary")]
    _answer_now(win, "edit")
    _settle(qapp)
    assert edits == ["a1"]
    no_edit = _fails(win)
    no_edit.add("ttr", "a3", 3, "Wrong password.")
    assert _keys(host.current()) == [("OK", "primary")]
    _answer_now(win, "ok")
    _settle(qapp)


def test_a_card_body_can_change_while_it_flies_in(qapp, win, monkeypatch):
    """With motion on, the card flies in as a picture; a count landing then
    is in the card that lands."""
    monkeypatch.setattr(app_motion, "is_reduced", lambda: False)
    monkeypatch.setattr(app_motion, "_TEST_DURATION_SCALE", 1.0, raising=False)
    host = win.toon_popup_host
    cards = _fails(win)
    cards.add("ttr", "a1", 1, "Server is down.")
    card = host.current()
    assert card.isHidden() and host.picture.isVisible()  # still flying
    cards.add("ttr", "a2", 2, "Server is down.")
    assert card.geometry() == host.card_rect()
    assert host.picture._rest.toRect() == host.card_rect()
    pm = host.picture._pm                                # a picture of the grown card
    assert round(pm.height() / pm.devicePixelRatio()) == host.card_rect().height()
    host.answer("ok")
    host.abort()


def test_cc_update_failed_offers_the_official_launcher(qapp, win):
    seen = []
    _answering(win, "ok", seen)
    assert popups.cc_update_failed(win, "Patch server timed out.") is True
    card = seen[0]
    assert card.title() == "Corporate Clash update failed"
    assert card.blocks() == [
        ("text", "Could not update Corporate Clash automatically."),
        ("message", "Patch server timed out."),
        ("text", "Open the official Corporate Clash launcher to update?")]
    assert _keys(card) == [("Cancel", "plain"), ("Open official launcher", "primary")]
    assert card.default_key().text() == "Cancel"
    _answering(win, None)
    assert popups.cc_update_failed(win, "x") is False


# ── ToonGuard ────────────────────────────────────────────────────────────
def test_toonguard_returns_what_was_typed_or_none(qapp, win):
    seen = []

    def type_code(card):
        field = card.first_focus()
        assert isinstance(field, tk.Field) and field.echoMode() == QLineEdit.Password
        field.setText(" 123 456 ")
    _answering(win, "ok", seen, type_code)
    assert popups.ask_toonguard(win, "Hector Pepperoni", "Check your app.") == " 123 456 "
    card = seen[0]
    assert card.title() == "Enter your ToonGuard code"
    assert card.blocks() == [
        ("text", "Hector Pepperoni needs the code from your authenticator to sign in."),
        ("fine", "Check your app.")]
    assert _keys(card) == [("Cancel", "plain"), ("Sign in", "primary")]
    _answering(win, "", None, type_code)
    assert popups.ask_toonguard(win, "Hector") is None
    _answering(win, None, None, type_code)
    assert popups.ask_toonguard(win, "Hector") is None


def test_toonguard_enter_confirms_and_the_eye_shows_the_code(qapp, win):
    def press_enter(card):
        field = card.first_focus()
        eye = field.trailing()
        eye.click()
        assert field.echoMode() == QLineEdit.Normal
        eye.click()
        assert field.echoMode() == QLineEdit.Password
        field.setText("424242")
        field.returnPressed.emit()
    _answering(win, "", None, press_enter)              # Enter answers before the key
    assert popups.ask_toonguard(win, "Hector") == "424242"


# ── the rest of the launcher's dialogs ───────────────────────────────────
def test_hotkey_move_keeps_the_binding_by_default(qapp, win):
    seen = []
    _answering(win, "ok", seen)
    assert popups.confirm_hotkey_move(win, "Ctrl+1", "Load keyset 1") is True
    assert seen[0].title() == "Hotkey in use"
    assert _texts(seen[0])[0] == "Ctrl+1 is already bound to Load keyset 1."
    assert seen[0].default_key().text() == "Keep it there"
    _answering(win, None)
    assert popups.confirm_hotkey_move(win, "Ctrl+1", "Load keyset 1") is False


def test_delete_and_quit_confirms(qapp, win):
    seen = []
    _answering(win, "ok", seen)
    assert popups.confirm_delete_account(win, "Hector") is True
    assert seen[0].title() == "Delete Hector?" and seen[0].default_key().text() == "Cancel"
    assert _keys(seen[0])[-1] == ("Delete", "danger")
    _answering(win, None)
    assert popups.confirm_delete_account(win, "Hector") is False

    _answering(win, "ok", seen)
    assert popups.confirm_quit_game(win) == (True, False)
    assert seen[1].title() == "Quit this game?" and seen[1].default_key().text() == "Cancel"
    _answering(win, "never")
    assert popups.confirm_quit_game(win) == (True, True)
    _answering(win, None)
    assert popups.confirm_quit_game(win) == (False, False)


def test_launch_error_copies_without_closing(qapp, win, monkeypatch):
    copied = []
    monkeypatch.setattr("utils.clipboard.copy_text", lambda text: copied.append(text) or True)
    seen = []

    def copy_then_close(card):
        seen.append(card)
        copy = card.keys()[0]
        copy.click()
        assert copied == ["Traceback: boom"] and copy.text() == "Copied"
        assert win.toon_popup_host.current() is card        # still up
    _answering(win, "ok", None, copy_then_close)
    popups.launch_error(win, "Hector", "ttr", "Traceback: boom")
    card = seen[0]
    assert card.title() == "Launch failed"
    assert card.blocks()[0][1].startswith("Hector · Toontown Rewritten · ")
    assert card.blocks()[1] == ("message", "Traceback: boom")
    assert [k.text() for k in card.keys()][1] == "Close"


def test_uipi_elevation_answers(qapp, win):
    seen = []
    _answering(win, "restart", seen)
    assert popups.uipi_elevation(win) == "restart"
    card = seen[0]
    assert card.title() == "This game is running as administrator"
    assert ("text", "MultiTool can't send it keys or move its window.") in card.blocks()
    assert [k.text() for k in card.keys()] == [
        "Not now", "Restart MultiTool as administrator"]
    assert card.default_key().text() == "Not now"
    _answering(win, None)
    assert popups.uipi_elevation(win) == ""


def test_uipi_elevation_for_an_account_that_cannot_restart_is_ok_only(qapp, win):
    seen = []
    _answering(win, None, seen)
    assert popups.uipi_elevation(win, can_restart=False) == ""
    card = seen[0]
    assert card.title() == "This game is running as administrator"
    assert [k.text() for k in card.keys()] == ["OK"]
    assert len(card.blocks()) == 1               # no advice line


def test_update_questions(qapp, win, monkeypatch):
    seen = []
    _answering(win, "ok", seen)
    assert popups.confirm_install_update(win, "v9.9.9") is True
    assert _texts(seen[0])[0] == "Install v9.9.9 now?"
    _answering(win, "")
    assert popups.confirm_install_update(win, "v9.9.9") is False

    copied = []
    monkeypatch.setattr("utils.clipboard.copy_text", lambda text: copied.append(text) or True)
    _answering(win, "ok", seen, lambda card: card.keys()[0].click())
    popups.copy_command(win, "Update", "yay -S ttmt", "Run this command yourself.")
    assert copied == ["yay -S ttmt"]
    assert seen[1].blocks() == [("text", "Run this command yourself."),
                                ("message", "yay -S ttmt")]


def test_macos_permissions_shows_live_states_and_asks(qapp, win, monkeypatch):
    from utils import macos_permissions as mp
    opened = []
    monkeypatch.setattr(mp, "open_settings", opened.append)

    class Manager:
        PERMS = ("accessibility", "input_monitoring")

        def __init__(self):
            self.state = {"accessibility": "request", "input_monitoring": "open_settings"}
            self.requested = []

        def next_action(self, perm):
            return self.state[perm]

        def request(self, perm):
            self.requested.append(perm)
            self.state[perm] = "granted"

    class Probe:
        def present(self):
            return True

    manager = Manager()

    def use(card):
        rows = [w for w in card.findChildren(tk.Row)]
        assert [r.title() for r in rows] == ["Accessibility", "Input Monitoring",
                                             "Command Line Tools"]
        assert [r.description() for r in rows[:2]] == ["Not granted", "Open Settings"]
        grant, open_settings, install = (r.control_widget for r in rows)
        assert (grant.text(), open_settings.text(), install.text()) == (
            "Grant", "Open Settings", "Installed")
        assert not install.isEnabled()
        grant.click()
        assert manager.requested == ["accessibility"]
        assert rows[0].description() == "Granted" and not grant.isEnabled()
        open_settings.click()
        assert opened == ["input_monitoring"]
    _answering(win, "ok", None, use)
    popups.macos_permissions(win, manager, True, clt_probe=Probe())

    def moved(card):
        assert card.blocks()[0][0] == "risk"
        assert all(not r.control_widget.isEnabled() for r in card.findChildren(tk.Row)[:2])
    manager = Manager()
    _answering(win, "ok", None, moved)
    popups.macos_permissions(win, manager, False, clt_probe=Probe())


def test_the_old_macos_dialog_still_reads_the_shared_words(qapp):
    from utils.widgets import macos_permissions_dialog as old
    assert old.status_text("request") == "Not granted" and old.button_text("request") == "Grant"
    assert old.button_text("open_settings") == "Open Settings"
    assert old.status_text("granted") == old.button_text("granted") == "Granted"


def test_toast_speaks_on_the_window(qapp, win):
    child = QWidget(win)
    popups.toast(child, "Hover hints are off.")
    toast = tk.Toast.show_in(win, "Hover hints are on.")
    assert toast.text() == "Hover hints are on." and toast.parent() is win
    popups.toast(None, "nobody")                        # no window: nothing, no error


def test_a_question_the_app_raises_waits_for_the_open_popup(qapp, win):
    order = []
    popups.when_free(win, lambda: order.append("at once"))
    assert order == ["at once"]

    def while_open(card):
        popups.when_free(win, lambda: order.append("after"))
        assert order == ["at once"]                 # held back: a popup is up
    _answering(win, "", None, while_open)
    popups.confirm_xdotool(win)
    for _ in range(3):
        qapp.processEvents()
    assert order == ["at once", "after"]
    popups.when_free(QWidget(), lambda: order.append("no host"))
    assert order[-1] == "no host"


def test_a_real_click_on_a_guarded_switch_asks_on_the_card(qapp, win):
    """End to end: the click opens the card from inside the switch's own
    mouse release, the card's key is clicked with the mouse, and only then
    does the switch move."""
    from PySide6.QtTest import QTest
    sw = tk.Switch(False, parent=win)
    sw.move(20, 20)
    sw.resize(sw.sizeHint())
    sw.show()
    sw.set_guard(lambda on: (not on) or popups.ask_keep_alive(win))
    moved = []
    sw.toggled.connect(moved.append)

    def click(value):
        def go():
            card = win.toon_popup_host.current()
            try:
                assert card is not None and not sw.isChecked() and moved == []
                QTest.mouseClick(card.key(value), Qt.LeftButton)
            except BaseException as e:  # noqa: BLE001
                win.errors.append(e)
                win.toon_popup_host.abort()
        QTimer.singleShot(0, go)

    click("")
    QTest.mouseClick(sw, Qt.LeftButton)
    assert moved == [] and not sw.isChecked() and not win.toon_popup_host.is_open()
    click("ok")
    QTest.mouseClick(sw, Qt.LeftButton)
    assert moved == [True] and sw.isChecked()
    QTest.mouseClick(sw, Qt.LeftButton)                 # off: no question
    assert moved == [True, False]


# ── the two Corporate Clash pickers ──────────────────────────────────────
def _installs(tmp_path, n=3):
    from services.wine_runtimes import WineInstall
    out = []
    for i in range(n):
        folder = tmp_path / f"cc{i}"
        folder.mkdir()
        exe = folder / "CorporateClash.exe"
        exe.write_text("x")
        out.append(WineInstall(exe_path=str(exe), launcher=("bottles", "lutris", "wine")[i % 3],
                               prefix_path=str(folder), display_name=f"Install {i}",
                               metadata={}))
    return out


def _with_card(win, act):
    """Run `act(card)` on the popup once it is up; a failure closes it."""
    def run():
        try:
            act(win.toon_popup_host.current())
        except Exception as e:                      # noqa: BLE001
            win.errors.append(e)
            win.toon_popup_host.abort()
    QTimer.singleShot(0, run)


def test_install_picker_lists_installs_and_returns_the_pick(win, tmp_path):
    from services.wine_runtimes import install_signature
    installs = _installs(tmp_path)
    active = install_signature(installs[1])
    seen = {}

    def act(card):
        seen["title"] = card.title()
        seen["titles"] = [k.title() for k in card.picker.keys()]
        seen["descs"] = [k.description() for k in card.picker.keys()]
        seen["on"] = card.picker.value()
        seen["ok"] = (card.key("ok").text(), card.key("ok").isEnabled())
        card.picker.keys()[2].click()
        seen["ok2"] = card.key("ok").text()
        card.key("ok").click()

    _with_card(win, act)
    picked = popups.pick_cc_install(win, installs, active)
    assert picked is installs[2]
    assert seen["title"] == "Choose Corporate Clash install"
    assert seen["titles"] == ["Install 0", "Install 1", "Install 2"]
    assert seen["descs"][1].endswith("· In use now") and "In use" not in seen["descs"][0]
    assert seen["on"] == "1" and seen["ok"] == ("Keep this install", True)
    assert seen["ok2"] == "Use this install"


def test_install_picker_keep_cancel_and_double_click(win, tmp_path):
    from services.wine_runtimes import install_signature
    installs = _installs(tmp_path)
    active = install_signature(installs[0])
    _with_card(win, lambda card: card.key("ok").click())
    assert popups.pick_cc_install(win, installs, active) is installs[0]     # keep
    _with_card(win, lambda card: (card.picker.keys()[1].click(), card.answer("")))
    assert popups.pick_cc_install(win, installs, active) is None            # cancel
    _with_card(win, lambda card: card.picker.keys()[2].double_clicked.emit())
    assert popups.pick_cc_install(win, installs, active) is installs[2]     # double click


def test_install_picker_with_nothing_in_use_and_a_stale_pick(win, tmp_path):
    import os
    from services.wine_runtimes import install_signature
    installs = _installs(tmp_path)
    seen = {}

    def nothing_on(card):
        seen["on"] = card.picker.value()
        seen["ok"] = card.key("ok").isEnabled()
        card.key("ok").click()                      # dimmed: nothing happens
        seen["still"] = win.toon_popup_host.is_open()
        card.picker.keys()[0].click()
        seen["ok2"] = card.key("ok").isEnabled()
        card.key("ok").click()

    _with_card(win, nothing_on)
    assert popups.pick_cc_install(win, installs, None) is installs[0]
    assert seen == {"on": "", "ok": False, "still": True, "ok2": True}

    stale_sig = install_signature(installs[1])
    os.remove(installs[1].exe_path)                 # the one in use is gone from disk
    os.remove(installs[2].exe_path)                 # an unused one too: not listed

    def stale(card):
        seen["titles"] = [k.title() for k in card.picker.keys()]
        seen["enabled"] = [k.isEnabled() for k in card.picker.keys()]
        seen["desc"] = card.picker.keys()[1].description()
        seen["on"] = card.picker.value()
        card.picker.keys()[1].click()               # cannot be picked
        card.picker.keys()[1].double_clicked.emit()
        seen["on2"] = card.picker.value()
        card.answer("")

    _with_card(win, stale)
    assert popups.pick_cc_install(win, installs, stale_sig) is None
    assert seen["titles"] == ["Install 0", "Install 1"] and seen["enabled"] == [True, False]
    assert seen["desc"].endswith("· No longer on disk") and seen["on"] == seen["on2"] == ""


def test_compat_picker_returns_what_the_dialog_does(win):
    from services.steam_proton_tools import ProtonTool
    tools = [ProtonTool(name=f"proton_{i}", display_name=f"Proton {i}", nickname=f"Proton {i}",
                        proton_dir=f"/steam/proton{i}", source=src, steam_root="/steam",
                        version_key=(i,))
             for i, src in enumerate(("official", "compatibilitytools.d"), start=8)]
    seen = {}

    def look(card):
        seen["title"] = card.title()
        seen["titles"] = [k.title() for k in card.picker.keys()]
        seen["descs"] = [k.description() for k in card.picker.keys()]
        seen["on"] = card.picker.value()
        seen["ok"] = card.key("ok").text()
        card.key("ok").click()

    _with_card(win, look)
    assert popups.pick_cc_compat(win, tools, "/steam/proton9", "Proton 8") == "/steam/proton9"
    assert seen["title"] == "Compatibility runtime" and seen["ok"] == "Save"
    assert seen["titles"][0] == "Use Steam's selection" and len(seen["titles"]) == 3
    assert seen["descs"] == ["Resolves to: Proton 8", "From Steam", "Added by you"]
    assert seen["on"] == "2"
    _with_card(win, lambda card: (card.picker.keys()[0].click(), card.key("ok").click()))
    assert popups.pick_cc_compat(win, tools, "/steam/proton9", "Proton 8") == ""
    _with_card(win, lambda card: card.answer(""))
    assert popups.pick_cc_compat(win, tools, "/steam/proton9", "Proton 8") is None
    _with_card(win, lambda card: card.key("ok").click())       # an override that is gone
    assert popups.pick_cc_compat(win, tools, "/steam/uninstalled", "Proton 8") == ""
    _with_card(win, lambda card: card.key("ok").click())       # no builds at all
    assert popups.pick_cc_compat(win, [], "", "(none installed)") == ""


def test_a_long_list_of_choices_scrolls_inside_the_card(win):
    from services.steam_proton_tools import ProtonTool
    tools = [ProtonTool(name=f"p{i}", display_name=f"Proton {i}", nickname=f"Proton {i}",
                        proton_dir=f"/p{i}", source="official", steam_root="/steam",
                        version_key=(i,)) for i in range(14)]
    seen = {}

    def look(card):
        box = card.list_box
        seen["over"] = box.overflows()
        seen["h"] = box.height()
        seen["fits"] = win.toon_popup_host.card_rect(card).bottom() <= win.height()
        seen["thumb"] = box._thumb.isVisible()
        card.answer("")

    _with_card(win, look)
    popups.pick_cc_compat(win, tools, "/p13", "Proton 1")
    assert seen["over"] and seen["thumb"] and seen["fits"]
    assert popups.LIST_MIN <= seen["h"] <= popups.LIST_MAX
