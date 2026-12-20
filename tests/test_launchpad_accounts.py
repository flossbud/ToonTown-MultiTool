"""The Accounts sheet on the real launcher: the backend over LaunchTab and
CredentialsManager, the routes into the sheet (the toon sheet, its editor
under a row), and asking for a password at launch. The keyring is an in-process one, so "nothing was written to the
keyring" is something a test can look at.

Construction checks: real window, real launcher, offscreen; no game is
started (the launcher's workers are stand-ins).
"""

import os

os.environ.setdefault("TTMT_NO_VENV_REEXEC", "1")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from tests.test_launchpad_window import _dispose, isolated  # noqa: F401
from utils.widget_text import tooltip_words
from utils.widgets.launchpad import accounts_model as m
from utils.widgets.grandstand import palette as gp
from utils.widgets.launchpad import appearance_toon as at
from utils.widgets.launchpad.header import SHEET_ACCOUNTS, SHEET_KEYSETS, SHEET_SETTINGS


class FakeWorker:
    def __init__(self, log, account_id):
        self._log, self._account_id = log, account_id

    def login(self, username, password):
        self._log.append(("login", self._account_id, username, password))

    def login_with_token(self, token):
        self._log.append(("token", self._account_id, token))

    def register_and_login(self, username, password, label=""):
        self._log.append(("register", self._account_id, username, password))

    cancelled = False

    def cancel(self):
        self.cancelled = True

    class _Signal:
        def connect(self, _slot):
            pass

    launcher_token_obtained = _Signal()


class FakeLauncher:
    running = killed = False

    def is_running(self):
        return self.running

    def kill(self):
        self.killed = True


@pytest.fixture
def stage(isolated, monkeypatch, qapp, tmp_path):
    """The launchpad window with a working in-process keyring and a launcher
    whose workers only record what they were asked to do."""
    import keyring
    import keyring.core
    from keyring.backend import KeyringBackend

    class MemoryKeyring(KeyringBackend):
        priority = 999

        def __init__(self):
            self.store = {}

        def get_password(self, service, username):
            return self.store.get((service, username))

        def set_password(self, service, username, password):
            self.store[(service, username)] = password

        def delete_password(self, service, username):
            self.store.pop((service, username), None)

    backend = MemoryKeyring()
    previous = keyring.core._keyring_backend
    keyring.set_keyring(backend)
    monkeypatch.setattr(keyring, "get_keyring", lambda: backend)

    from utils.launchpad_window import LaunchpadWindow
    win = LaunchpadWindow()
    win.resize(880, 860)
    win.show()
    tab = win.launch_tab
    creds = tab.cred_manager
    creds._probe_complete = True
    creds._use_keyring = True
    # An empty read makes the manager look through every other keyring
    # backend on the machine (seconds, headless). Not what is under test.
    monkeypatch.setattr(creds, "_recover_password_from_compatible_backends",
                        lambda account_id: "")
    tab._grandstand_credential_kind = "ok"

    # No game is started: every launch stops at the worker.
    win.launches = []
    win.failures = []

    def fake_launchers(game, account_id):
        slot = tab._slots[game][account_id]
        slot.worker = FakeWorker(win.launches, account_id)
        slot.launcher = FakeLauncher()
        return slot.worker, slot.launcher

    # A game "install": the files the launcher checks for before signing in.
    # (Real files, not a patched os.path.isfile: that function is the whole
    # process's, and everything else that asks it would be lied to.)
    import tabs.launch_tab as launch_tab_module
    engine = tmp_path / "engine"
    engine.mkdir()
    for binary in (launch_tab_module.engine_binary_path(str(engine)),
                   os.path.join(str(engine),
                                launch_tab_module.get_cc_engine_executable_name())):
        os.makedirs(os.path.dirname(binary), exist_ok=True)
        open(binary, "w").close()
    monkeypatch.setattr(tab, "_make_launchers", fake_launchers)
    monkeypatch.setattr(tab, "_get_engine_dir", lambda game: str(engine))
    monkeypatch.setattr(tab, "_cc_gate_ok", lambda game, account_id: True)
    monkeypatch.setattr(tab, "_show_failure_dialog",
                        lambda game, account_id, msg: win.failures.append((account_id, msg)))

    win.keyring = backend
    # The account editor lands at once (its pop-in is not under test here).
    import utils.motion as app_motion
    monkeypatch.setattr(app_motion, "is_reduced", lambda: True)
    qapp.processEvents()
    # Most tests read the backend directly, as the open sheet would.
    win.accounts_backend.set_active(True)
    yield win
    _dispose(win, qapp)
    keyring.core._keyring_backend = previous


def add(win, game, username, password="pw", label=""):
    creds = win.launch_tab.cred_manager
    before = {a.id for a in creds.get_accounts_metadata(game)}
    assert creds.add_account(label=label, username=username, password=password, game=game)
    win.launch_tab._reconcile_slots()
    win.launch_tab._render_current_view(game)
    return next(a.id for a in creds.get_accounts_metadata(game) if a.id not in before)


def stored_passwords(win):
    return sorted(v for v in win.keyring.store.values() if v)


def click(widget):
    QTest.mouseClick(widget, Qt.LeftButton)


def editor(win):
    """The open account editor, once it has landed."""
    from PySide6.QtWidgets import QApplication
    QApplication.processEvents()
    return win.accounts_sheet.editor()


def rows(win, game="ttr"):
    return win.accounts_sheet.lists[game].rows


# ── Mounted ────────────────────────────────────────────────────────────────

def test_the_accounts_button_opens_the_real_sheet_on_its_list(stage):
    from utils.widgets.launchpad.accounts_toon import ToonAccountsSheet
    add(stage, "ttr", "demouser")
    stage.header.buttons.buttons[SHEET_ACCOUNTS].click()
    sheet = stage.toon_sheet_host.current()
    assert isinstance(sheet, ToonAccountsSheet) and sheet is stage.accounts_sheet
    assert sheet.current() == "ttr" and sheet.counts["ttr"].text() == "1 account"
    assert [r.title() for r in rows(stage)] == ["demouser"]
    assert sheet.open_mode() is None


def test_the_button_always_opens_the_list_even_after_an_account_editor(stage):
    account_id = add(stage, "ttr", "demouser")
    stage.open_account(account_id)
    assert stage.accounts_sheet.account_id() == account_id
    stage.open_sheet(None)
    stage.header.buttons.buttons[SHEET_ACCOUNTS].click()
    assert stage.accounts_sheet.account_id() is None


def test_keysets_over_an_open_account_takes_its_place(stage):
    """Keysets opens in the toon host, as Settings does: the account editor
    does not stay open under it."""
    account_id = add(stage, "ttr", "demouser")
    stage.open_account(account_id)
    stage.open_sheet(SHEET_KEYSETS)
    assert stage.open_sheet_name() == SHEET_KEYSETS
    assert stage.toon_sheet_host.is_open()
    assert stage.toon_sheet_host.current().title() == "Keysets"


def test_settings_over_an_open_account_closes_its_editor(stage, qapp):
    """Settings takes the sheet's place: the account editor is written and
    closed, and the Accounts button comes back at the list."""
    account_id = add(stage, "ttr", "demouser")
    stage.open_account(account_id)
    editor(stage).label.setText("Gag grind alt")
    stage.open_sheet(SHEET_SETTINGS)
    qapp.processEvents()
    assert stage.open_sheet_name() == SHEET_SETTINGS
    assert stage.accounts_sheet.account_id() is None
    assert stage.accounts_backend.account(account_id).label == "Gag grind alt"
    stage.header.buttons.buttons[SHEET_ACCOUNTS].click()
    assert stage.open_sheet_name() == SHEET_ACCOUNTS
    assert stage.accounts_sheet.account_id() is None


# ── The backend reads ──────────────────────────────────────────────────────

def test_accounts_come_from_the_launcher_in_its_order(stage):
    first = add(stage, "ttr", "demouser", label="Main")
    second = add(stage, "ttr", "alt", password="")
    clash = add(stage, "cc", "clashdemo")
    backend = stage.accounts_backend
    ttr = backend.accounts("ttr")
    assert [(a.id, a.title, a.username, a.login) for a in ttr] == [
        (first, "Main", "demouser", m.LOGIN_SAVED),
        (second, "alt", "alt", m.LOGIN_NONE)]
    assert [a.id for a in backend.accounts("cc")] == [clash]
    assert backend.keyring_available() is True
    assert backend.account(clash).game == "cc"


def test_a_rejected_sign_in_reads_failed_with_the_servers_words(stage):
    account_id = add(stage, "ttr", "demouser")
    stage.launch_tab.cred_manager.set_login_failed(account_id, True, "Wrong password.")
    account = stage.accounts_backend.account(account_id)
    assert (account.login, account.failed_reason) == (m.LOGIN_FAILED, "Wrong password.")


def test_running_and_toons_come_from_the_launcher(stage):
    from services.ttr_login_service import LoginState
    tab = stage.launch_tab
    account_id = add(stage, "ttr", "demouser")
    tab._recent_toons.record(account_id, "Hector", "ttr", dna="aa", laff=40, species="DOG")
    tab._recent_toons.record(account_id, "Flossbud", "ttr", dna="bb", laff=137)
    tab._recent_toons.set_primary(account_id, "Hector")
    tab._slots["ttr"][account_id].state = LoginState.LOADING
    account = stage.accounts_backend.account(account_id)
    assert not account.running                       # loading is not running yet
    assert [t.name for t in account.toons] == ["Flossbud", "Hector"]
    assert account.primary.name == "Hector"
    assert account.toons[1].species == "DOG" and account.toons[1].played_at is not None
    tab._slots["ttr"][account_id].launcher = type(
        "Live", (), {"is_running": lambda self: True, "kill": lambda self: None})()
    assert stage.accounts_backend.account(account_id).running


def test_looks_come_from_the_shared_store(stage):
    stage.session.customizations.set("ttr", "Flossbud", {"accent": "#e74a4a"})
    assert stage.accounts_backend.look_entry("ttr", "Flossbud") == {"accent": "#e74a4a"}
    assert stage.accounts_backend.look_entry("ttr", "Nobody") == {}


def test_the_keyring_is_asked_once_per_account_until_something_changes(stage, monkeypatch):
    first = add(stage, "ttr", "one")
    add(stage, "ttr", "two")
    creds = stage.launch_tab.cred_manager
    calls = []
    original = creds.login_status
    monkeypatch.setattr(creds, "login_status",
                        lambda account_id: calls.append(account_id) or original(account_id))
    backend = stage.accounts_backend
    backend._login_cache.clear()
    for _ in range(3):
        backend.accounts("ttr")
    assert len(calls) == 2
    backend.set_label(first, "Renamed")              # a write: that account again
    backend.accounts("ttr")
    assert calls.count(first) == 2 and len(calls) == 3


def test_the_sheet_follows_the_launcher(stage):
    stage.open_list()
    seen = []
    stage.accounts_backend.changed.connect(lambda: seen.append(1))
    account_id = add(stage, "cc", "clashdemo")
    assert seen and stage.accounts_sheet.row(account_id) is not None
    count = len(seen)
    stage.launch_tab._render_current_view("cc")      # a re-render, nothing new
    assert len(seen) == count


def test_nothing_is_read_from_the_keyring_while_the_sheet_is_closed(stage, monkeypatch):
    creds = stage.launch_tab.cred_manager
    reads = []
    original = creds.login_status
    monkeypatch.setattr(creds, "login_status",
                        lambda account_id: reads.append(account_id) or original(account_id))
    seen = []
    stage.accounts_backend.changed.connect(lambda: seen.append(1))
    stage.accounts_backend.set_active(False)        # the sheet is closed
    first = add(stage, "ttr", "one")
    second = add(stage, "ttr", "two")
    stage.launch_tab._render_current_view("ttr")
    assert reads == [] and seen == []               # launcher changes, sheet closed
    stage.open_list()                               # now someone is looking
    assert sorted(reads) == sorted([first, second])
    assert {r.account_id() for r in rows(stage)} == {first, second}
    stage.open_sheet(None)
    stage.accounts_sheet.hide()                      # as the close animation ends
    reads.clear()
    add(stage, "ttr", "three")
    assert reads == []


# ── The backend writes ─────────────────────────────────────────────────────

def test_adding_an_account_from_the_sheet(stage):
    stage.open_add("ttr")
    sheet = stage.accounts_sheet
    assert (sheet.open_mode(), sheet.current()) == (sheet.ADD, "ttr")
    form = editor(stage)
    form.username.setText("newbie")
    form.password.setText("s3cret")
    click(sheet.done_key)
    accounts = stage.launch_tab.cred_manager.get_accounts("ttr")
    assert [(a.username, a.password) for a in accounts] == [("newbie", "s3cret")]
    assert stored_passwords(stage) == ["s3cret"]
    assert [a.label for a in stage.launcher_port.accounts()] == ["newbie"]
    assert sheet.open_mode() is None
    assert [r.title() for r in rows(stage)] == ["newbie"]
    assert rows(stage)[0].status() == ("", "")       # a saved login says nothing


def test_adding_an_account_without_keeping_its_login_stores_nothing(stage):
    stage.open_add("ttr")
    sheet = stage.accounts_sheet
    form = editor(stage)
    form.username.setText("newbie")
    form.password.setText("s3cret")
    sheet.save_switch.setChecked(False)
    click(sheet.done_key)
    assert stored_passwords(stage) == []
    account = stage.accounts_backend.accounts("ttr")[0]
    assert (account.username, account.login) == ("newbie", m.LOGIN_NONE)
    assert rows(stage)[0].status()[0] == "No password"


def test_saving_a_login_and_keeping_the_stored_one_on_a_blank_password(stage):
    account_id = add(stage, "ttr", "demouser", password="old")
    backend = stage.accounts_backend
    assert backend.save_login(account_id, "renamed", "", True) is True
    assert stored_passwords(stage) == ["old"]
    assert backend.account(account_id).username == "renamed"
    backend.save_login(account_id, "renamed", "new", True)
    assert stored_passwords(stage) == ["new"]


def test_saving_a_login_with_keep_off_removes_the_stored_one(stage):
    account_id = add(stage, "ttr", "demouser", password="old")
    stage.accounts_backend.save_login(account_id, "demouser", "typed", False)
    assert stored_passwords(stage) == []
    assert stage.accounts_backend.account(account_id).login == m.LOGIN_NONE


def test_a_new_password_clears_a_rejected_sign_in(stage):
    account_id = add(stage, "ttr", "demouser", password="wrong")
    stage.launch_tab.cred_manager.set_login_failed(account_id, True, "Nope.")
    stage.accounts_backend.save_login(account_id, "demouser", "right", True)
    assert stage.accounts_backend.account(account_id).login == m.LOGIN_SAVED


def test_forgetting_a_login(stage):
    account_id = add(stage, "ttr", "demouser", password="old")
    clash = add(stage, "cc", "clashdemo", password="")
    stage.launch_tab.cred_manager.set_launcher_token(clash, "token-123")
    backend = stage.accounts_backend
    # A sign-in stores its token mid-launch and the launch state then moves,
    # which is what makes the backend ask again; here it is set directly.
    backend._login_cache.clear()
    assert backend.account(clash).login == m.LOGIN_SAVED       # by its token
    backend.forget_login(account_id)
    backend.forget_login(clash)
    assert stored_passwords(stage) == []
    assert backend.account(account_id).login == m.LOGIN_NONE
    assert backend.account(clash).login == m.LOGIN_NONE
    assert stage.launch_tab.cred_manager.get_launcher_token(clash) == ""


def test_the_label_reaches_the_launcher_card(stage):
    account_id = add(stage, "ttr", "demouser")
    stage.accounts_backend.set_label(account_id, "Gag grind alt")
    assert stage.launcher_port.accounts()[0].label == "Gag grind alt"
    assert stage.launch_tab.grandstand.entry_for("ttr", account_id) is not None


def test_removing_an_account_asks_nothing_more(stage, monkeypatch):
    def no_dialog(*args, **kwargs):
        raise AssertionError("the sheet has already asked")

    monkeypatch.setattr("tabs.launch_tab.ConfirmDialog", no_dialog)
    account_id = add(stage, "ttr", "demouser", password="pw")
    stage.accounts_backend.remove_account(account_id)
    assert stage.launch_tab.cred_manager.get_accounts_metadata("ttr") == []
    assert stored_passwords(stage) == []
    assert stage.launcher_port.accounts() == []


def test_the_star_sets_the_launchers_primary_toon(stage):
    tab = stage.launch_tab
    account_id = add(stage, "ttr", "demouser")
    tab._recent_toons.record(account_id, "Hector", "ttr", dna="aa")
    tab._recent_toons.record(account_id, "Flossbud", "ttr", dna="bb")
    stage.accounts_backend.set_primary(account_id, "Hector")
    assert tab._recent_toons.primary_name(account_id) == "Hector"
    assert stage.accounts_backend.account(account_id).primary.name == "Hector"


def test_a_newly_discovered_toon_shows_up(stage):
    tab = stage.launch_tab
    account_id = add(stage, "ttr", "demouser")
    tab._toon_bridge.register_launch(1234, account_id, "ttr") \
        if hasattr(tab._toon_bridge, "register_launch") else None
    seen = []
    stage.accounts_backend.changed.connect(lambda: seen.append(1))
    tab._recent_toons.record(account_id, "Flossbud", "ttr", dna="bb")
    tab._render_current_view("ttr")
    assert seen
    assert [t.name for t in stage.accounts_backend.account(account_id).toons] == ["Flossbud"]


# ── Routes from the launcher ───────────────────────────────────────────────

def test_the_launchers_link_reads_accounts_and_opens_the_list(stage):
    add(stage, "ttr", "demouser")
    link = stage.launch_tab.grandstand.shelf.manage_link
    assert link.text() == "Accounts"
    stage.launch_tab.grandstand.manage_requested.emit("ttr")
    assert stage.open_sheet_name() == SHEET_ACCOUNTS
    assert stage.accounts_sheet.account_id() is None


def test_the_link_survives_the_launcher_rebuilding_itself(stage):
    stage.launch_tab._rebuild_sections_container() \
        if hasattr(stage.launch_tab, "_rebuild_sections_container") else None
    stage.launch_tab._apply_accounts_router()
    assert stage.launch_tab.grandstand.shelf.manage_link.text() == "Accounts"


def test_a_cards_gear_opens_that_account(stage):
    account_id = add(stage, "ttr", "demouser")
    stage.launch_tab.grandstand.edit_requested.emit("ttr", account_id, "account")
    sheet = stage.accounts_sheet
    assert stage.open_sheet_name() == SHEET_ACCOUNTS
    assert sheet.account_id() == account_id and sheet.open_mode() == sheet.EDIT
    assert sheet.row(account_id).is_open()
    assert not stage.launch_tab.grandstand.in_focus_mode()     # not the old page


def test_the_gear_on_a_rejected_login_opens_fix_login(stage):
    account_id = add(stage, "ttr", "demouser")
    stage.launch_tab.cred_manager.set_login_failed(account_id, True, "Incorrect password.")
    stage.open_account(account_id)
    assert stage.accounts_sheet.open_mode() == stage.accounts_sheet.FIX
    assert editor(stage).failed == "The last sign-in was rejected. Incorrect password."


def test_add_account_opens_the_add_form_for_the_active_game(stage):
    stage.launch_tab.grandstand._party.set_active_game("cc")
    stage.launch_tab.grandstand.add_account_requested.emit("cc")
    sheet = stage.accounts_sheet
    assert stage.open_sheet_name() == SHEET_ACCOUNTS
    assert (sheet.open_mode(), sheet.current()) == (sheet.ADD, "cc")
    assert not stage.launch_tab.grandstand.in_focus_mode()


def test_without_a_router_the_launcher_keeps_its_own_pages(stage, monkeypatch):
    account_id = add(stage, "ttr", "demouser")
    tab = stage.launch_tab
    tab.set_accounts_router(None)
    assert tab.grandstand.shelf.manage_link.text() == "Manage"
    opened = []
    monkeypatch.setattr(tab, "_open_account_sheet", lambda g, a: opened.append(a))
    monkeypatch.setattr(tab, "_on_reorder", lambda g: opened.append("reorder"))
    tab.grandstand.edit_requested.emit("ttr", account_id, "account")
    tab.grandstand.manage_requested.emit("ttr")
    assert opened == [account_id, "reorder"]
    assert stage.open_sheet_name() is None


# ── A password asked for at launch ─────────────────────────────────────────

def test_launching_an_account_with_a_login_just_launches(stage):
    account_id = add(stage, "ttr", "demouser", password="pw")
    stage.launch_tab.launch_account("ttr", account_id)
    assert stage.launches == [("login", account_id, "demouser", "pw")]
    assert stage.open_sheet_name() is None and stage.failures == []


def test_launching_without_a_login_asks_instead_of_failing(stage):
    from services.ttr_login_service import LoginState
    account_id = add(stage, "ttr", "demouser", password="")
    stage.hide()
    stage.launch_tab.launch_account("ttr", account_id)
    assert stage.launches == [] and stage.failures == []
    assert stage.isVisible()
    assert stage.open_sheet_name() == SHEET_ACCOUNTS
    sheet = stage.accounts_sheet
    assert sheet.open_mode() == sheet.LAUNCH and sheet.launch_login_account() == account_id
    form = editor(stage)
    assert form.failed == "Enter the password to launch demouser."
    assert form.username.text() == "demouser" and form.username.isReadOnly()
    assert sheet.save_switch.isChecked()
    assert sheet.launch_key.isVisibleTo(sheet.panel()) and not sheet.done_key.isVisibleTo(
        sheet.panel())
    assert stage.launch_tab._slots["ttr"][account_id].state != LoginState.FAILED


def test_launch_and_keep_saves_the_login_then_launches(stage, qapp):
    account_id = add(stage, "ttr", "demouser", password="")
    stage.launch_tab.launch_account("ttr", account_id)
    editor(stage).password.setText("typed")
    click(stage.accounts_sheet.launch_key)
    assert stage.launches == [("login", account_id, "demouser", "typed")]
    assert stored_passwords(stage) == ["typed"]
    assert stage.accounts_backend.account(account_id).login == m.LOGIN_SAVED
    qapp.processEvents()
    assert stage.open_sheet_name() is None           # back on the launcher


def test_launch_for_this_launch_only_writes_nothing(stage, qapp):
    account_id = add(stage, "ttr", "demouser", password="")
    creds = stage.launch_tab.cred_manager
    before = dict(stage.keyring.store)
    stage.launch_tab.launch_account("ttr", account_id)
    editor(stage).password.setText("typed")
    stage.accounts_sheet.save_switch.setChecked(False)
    assert stage.accounts_sheet.panel().foot_text() == \
        "The password is used for this launch and not saved."
    click(stage.accounts_sheet.launch_key)
    assert stage.launches == [("login", account_id, "demouser", "typed")]
    assert stage.keyring.store == before             # nothing written to the keyring
    assert not creds.has_session_password(account_id)     # and not kept in memory
    assert creds.login_status(account_id) == "none"
    assert stage.accounts_backend.account(account_id).login == m.LOGIN_NONE
    assert account_id not in stage.launch_tab._one_time_logins


def test_cancel_leaves_the_account_idle(stage):
    from services.ttr_login_service import LoginState
    account_id = add(stage, "ttr", "demouser", password="")
    stage.launch_tab.launch_account("ttr", account_id)
    editor(stage)
    click(stage.accounts_sheet.cancel_key)
    assert stage.launches == [] and stage.failures == []
    assert stage._login_requests == []
    assert stage.launch_tab._slots["ttr"][account_id].state == LoginState.IDLE
    assert stored_passwords(stage) == []


def test_closing_the_sheet_on_the_question_is_a_cancel(stage):
    account_id = add(stage, "ttr", "demouser", password="")
    stage.launch_tab.launch_account("ttr", account_id)
    stage.toon_sheet_host.close()
    assert stage.accounts_sheet.launch_login_account() is None
    assert stage._login_requests == [] and stage.launches == []


def test_esc_on_the_question_skips_that_account_only(stage, qapp):
    """Esc is this account's Cancel: the next one waiting is asked, the
    sheet stays up for it, and nothing is dropped without a word."""
    first = add(stage, "ttr", "no-login-1", password="")
    second = add(stage, "ttr", "no-login-2", password="")
    for account_id in (first, second):
        stage.launch_tab.launch_account("ttr", account_id)
    QTest.keyClick(editor(stage).password, Qt.Key_Escape)
    qapp.processEvents()
    assert stage._login_requests == [second]
    assert stage.accounts_sheet.launch_login_account() == second
    assert stage.open_sheet_name() == SHEET_ACCOUNTS
    assert editor(stage).username.text() == "no-login-2"
    assert stage.launches == []


def test_closing_the_sheet_on_a_party_question_asks_the_next(stage, qapp):
    first = add(stage, "ttr", "no-login-1", password="")
    second = add(stage, "ttr", "no-login-2", password="")
    for account_id in (first, second):
        stage.launch_tab.launch_account("ttr", account_id)
    stage.toon_sheet_host.close()
    qapp.processEvents()
    assert stage._login_requests == [second]
    assert stage.open_sheet_name() == SHEET_ACCOUNTS
    assert stage.accounts_sheet.launch_login_account() == second


def test_another_sheet_over_the_question_is_a_cancel_too(stage, qapp):
    account_id = add(stage, "ttr", "demouser", password="")
    stage.launch_tab.launch_account("ttr", account_id)
    editor(stage)
    stage.open_sheet(SHEET_SETTINGS)
    qapp.processEvents()
    assert stage.open_sheet_name() == SHEET_SETTINGS
    assert stage.accounts_sheet.launch_login_account() is None
    assert stage._login_requests == [] and stage.launches == []
    stage.launch_tab.launch_account("ttr", account_id)       # asked again, not stuck
    assert stage.accounts_sheet.launch_login_account() == account_id


def test_a_party_asks_one_after_another_and_launches_the_rest_meanwhile(stage, qapp):
    first = add(stage, "ttr", "no-login-1", password="")
    saved = add(stage, "ttr", "has-login", password="pw")
    second = add(stage, "ttr", "no-login-2", password="")
    for account_id in (first, saved, second):       # the party, in order
        stage.launch_tab.launch_account("ttr", account_id)
    assert stage.launches == [("login", saved, "has-login", "pw")]
    assert stage._login_requests == [first, second]
    sheet = stage.accounts_sheet
    assert sheet.launch_login_account() == first

    editor(stage).password.setText("one")
    click(sheet.launch_key)
    qapp.processEvents()
    assert sheet.launch_login_account() == second
    assert stage.open_sheet_name() == SHEET_ACCOUNTS
    assert editor(stage).username.text() == "no-login-2"

    click(sheet.cancel_key)                          # skip this one
    qapp.processEvents()
    assert stage._login_requests == []
    assert [entry[1] for entry in stage.launches] == [saved, first]


def test_launching_the_same_account_twice_asks_once(stage):
    account_id = add(stage, "ttr", "demouser", password="")
    stage.launch_tab.launch_account("ttr", account_id)
    stage.launch_tab.launch_account("ttr", account_id)
    assert stage._login_requests == [account_id]


def test_corporate_clash_without_token_or_password_asks_too(stage):
    account_id = add(stage, "cc", "clashdemo", password="")
    stage.launch_tab.launch_account("cc", account_id)
    assert stage.launches == [] and stage.failures == []
    sheet = stage.accounts_sheet
    assert (sheet.open_mode(), sheet.current()) == (sheet.LAUNCH, "cc")


def test_clearing_stored_credentials_keeps_the_accounts_and_asks_at_the_next_launch(
        stage, qapp, monkeypatch):
    """Settings > Advanced > Clear stored credentials, answered Clear: every
    password leaves the keyring, the accounts stay in their order, each reads
    "No password", and launching one asks for its password."""
    import tabs.launch_tab as launch_tab_module
    from utils.widgets.launchpad import popups
    tab, creds = stage.launch_tab, stage.launch_tab.cred_manager
    first = add(stage, "ttr", "demouser27", label="Main")
    second = add(stage, "ttr", "samplealt")
    clash = add(stage, "cc", "cc1@e.com")
    creds.set_launcher_token(clash, "tok-cc1")
    assert creds.reorder_game("ttr", [second, first])
    tab._render_current_view("ttr")
    revoked = []
    monkeypatch.setattr(launch_tab_module, "revoke_launcher_token",
                        lambda token: revoked.append(token) or True)
    monkeypatch.setattr(popups, "confirm_clear_credentials", lambda parent: True)
    assert any(stage.keyring.store.values())

    stage.open_sheet(SHEET_SETTINGS)
    stage.settings_sheet.rows._on_clear_credentials_clicked()
    qapp.processEvents()

    assert not any(stage.keyring.store.values())
    assert [a.id for a in creds.get_accounts_metadata("ttr")] == [second, first]
    assert [a.id for a in creds.get_accounts_metadata("cc")] == [clash]
    assert [a.label for a in creds.get_accounts_metadata("ttr")] == ["", "Main"]
    assert tab.grandstand.shelf.order() == [second, first]
    for _ in range(50):                     # the revoke runs on its own thread
        if revoked:
            break
        QTest.qWait(10)
    assert revoked == ["tok-cc1"]

    stage.open_sheet(SHEET_ACCOUNTS)
    qapp.processEvents()
    sheet = stage.accounts_sheet
    assert [r.account_id() for r in rows(stage)] == [second, first]
    assert [r.status() for r in rows(stage)] == [("No password", "quiet")] * 2
    assert sheet.row(clash).status() == ("No password", "quiet")

    stage.open_sheet(None)
    tab.launch_account("ttr", first)
    assert stage.launches == [] and stage.failures == []
    assert stage.open_sheet_name() == SHEET_ACCOUNTS
    assert sheet.open_mode() == sheet.LAUNCH and sheet.launch_login_account() == first


def _record_removal_popups(stage, monkeypatch):
    """The toast, the two removal popups and the window's log, recorded
    (a popup would wait for an answer)."""
    from utils.widgets.launchpad import popups
    seen = {"toast": [], "not_cleared": [], "not_deleted": [], "log": []}
    monkeypatch.setattr(popups, "confirm_clear_credentials", lambda parent: True)
    monkeypatch.setattr(popups, "toast", lambda parent, text: seen["toast"].append(text))
    monkeypatch.setattr(popups, "not_cleared", lambda parent, still, revoked, vault=False:
                        seen["not_cleared"].append((still, revoked)))
    def not_deleted(parent, name, still, revoked, vault=False, blocked_files=(), no_keyring=False):
        seen["not_deleted"].append((name, still, revoked))
        seen["blocked_files"] = list(blocked_files)

    monkeypatch.setattr(popups, "not_deleted", not_deleted)
    real_log = stage.log
    monkeypatch.setattr(stage, "log", lambda message, level=None: (
        seen["log"].append(message), real_log(message, level)))
    return seen


def test_a_clear_that_removed_everything_says_so_once(stage, qapp, monkeypatch):
    seen = _record_removal_popups(stage, monkeypatch)
    add(stage, "ttr", "demouser27", label="Main")

    stage.open_sheet(SHEET_SETTINGS)
    stage.settings_sheet.rows._on_clear_credentials_clicked()
    qapp.processEvents()

    assert seen["toast"] == ["Stored credentials cleared."]
    assert seen["not_cleared"] == []
    assert any("All stored credentials have been cleared" in line for line in seen["log"])


def test_a_clear_that_left_a_login_says_which_and_why(stage, qapp, monkeypatch):
    """No toast and no "all cleared" line: a popup names what is left."""
    import tabs.launch_tab as launch_tab_module
    from utils.credentials_manager import NOT_REMOVED_STILL_THERE
    seen = _record_removal_popups(stage, monkeypatch)
    first = add(stage, "ttr", "demouser27", label="Main")
    add(stage, "ttr", "samplealt")
    clash = add(stage, "cc", "cc1@e.com", label="Clash")
    stage.launch_tab.cred_manager.set_launcher_token(clash, "tok-cc1")
    monkeypatch.setattr(launch_tab_module, "revoke_launcher_token", lambda token: False)
    real_delete = stage.keyring.delete_password

    def delete(service, username):                  # Main's entry will not go
        if username != first:
            real_delete(service, username)

    monkeypatch.setattr(stage.keyring, "delete_password", delete)

    stage.open_sheet(SHEET_SETTINGS)
    stage.settings_sheet.rows._on_clear_credentials_clicked()
    for _ in range(100):                            # the revoke answers on its own thread
        if seen["not_cleared"]:
            break
        QTest.qWait(10)

    assert seen["toast"] == []
    assert seen["not_cleared"] == [([("Main", NOT_REMOVED_STILL_THERE)], ["Clash"])]
    assert not any("All stored credentials have been cleared" in line for line in seen["log"])
    assert any(line.startswith("[Credentials] Clear: 1 still stored") for line in seen["log"])
    assert first[:8] in next(line for line in seen["log"] if line.startswith("[Credentials] Clear:"))


def test_an_account_whose_login_stays_is_kept_and_the_window_says_why(stage, qapp, monkeypatch):
    from utils.credentials_manager import NOT_REMOVED_STILL_THERE
    seen = _record_removal_popups(stage, monkeypatch)
    main = add(stage, "ttr", "demouser27", label="Main")
    monkeypatch.setattr(stage.keyring, "delete_password", lambda service, username: None)

    assert stage.launch_tab.delete_account_confirmed("ttr", main) is False
    qapp.processEvents()

    creds = stage.launch_tab.cred_manager
    assert [a.id for a in creds.get_accounts_metadata("ttr")] == [main]
    assert seen["not_deleted"] == [("Main", [("Main", NOT_REMOVED_STILL_THERE)], [])]


def test_a_blocked_recovery_copy_keeps_the_account_and_warns_the_player(stage, qapp, monkeypatch):
    from utils.credentials_manager import NOT_REMOVED_COPIES
    seen = _record_removal_popups(stage, monkeypatch)
    main = add(stage, "ttr", "demouser27", label="Main")
    credentials = stage.launch_tab.cred_manager
    stage.open_sheet(SHEET_ACCOUNTS)
    qapp.processEvents()
    assert rows(stage)[0].status() == ("", "")
    blocked = credentials.recovery.path + ".damaged"
    os.mkdir(blocked)
    try:
        assert not stage.launch_tab.delete_account_confirmed("ttr", main)
        qapp.processEvents()
        assert [a.id for a in credentials.get_accounts_metadata("ttr")] == [main]
        assert stored_passwords(stage) == []
        assert stage.accounts_backend.account(main).login == m.LOGIN_NONE
        assert rows(stage)[0].status()[0] == "No password"
        assert seen["not_deleted"] == [("Main", [("Main", NOT_REMOVED_COPIES)], [])]
        assert seen["blocked_files"] == [os.path.basename(blocked)]
        assert not any(os.path.basename(blocked) in line for line in seen["log"])
    finally:
        os.rmdir(blocked)
    assert stage.launch_tab.delete_account_confirmed("ttr", main)


def test_clearing_stored_credentials_stops_a_sign_in_but_not_a_game(stage, qapp, monkeypatch):
    from services.ttr_login_service import LoginState
    from utils.widgets.launchpad import popups
    tab = stage.launch_tab
    playing = add(stage, "ttr", "demouser27")
    signing = add(stage, "ttr", "samplealt")
    tab.launch_account("ttr", playing)
    tab.launch_account("ttr", signing)
    game = tab._slots["ttr"][playing]
    game.launcher.running = True
    tab._update_status("ttr", playing, LoginState.RUNNING, "Game running")
    sign_in = tab._slots["ttr"][signing].worker
    assert sign_in is not None and stage.launches[-1][:2] == ("login", signing)
    tab._update_status("ttr", signing, LoginState.LOGGING_IN, "")   # the worker would say so
    monkeypatch.setattr(popups, "confirm_clear_credentials", lambda parent: True)

    stage.open_sheet(SHEET_SETTINGS)
    stage.settings_sheet.rows._on_clear_credentials_clicked()

    assert sign_in.cancelled and tab._slots["ttr"][signing].state == LoginState.IDLE
    assert game.state == LoginState.RUNNING and not game.launcher.killed
    assert game.launcher.is_running()


def test_a_clash_launch_for_this_launch_only_does_not_keep_its_token(stage):
    tab = stage.launch_tab
    account_id = add(stage, "cc", "clashdemo", password="")
    tab.launch_account_once("cc", account_id, "typed")
    assert stage.launches == [("register", account_id, "clashdemo", "typed")]
    assert account_id in tab._one_time_logins        # a sign-in is under way
    worker = tab._slots["cc"][account_id].worker
    tab._on_token_obtained("cc", account_id, worker, "earned-token")
    assert tab.cred_manager.get_launcher_token(account_id) == ""
    assert stage.keyring.store == {} or not any(stage.keyring.store.values())
    assert account_id not in tab._one_time_logins


def test_a_normal_clash_sign_in_still_keeps_its_token(stage):
    tab = stage.launch_tab
    account_id = add(stage, "cc", "clashdemo", password="pw")
    tab.launch_account("cc", account_id)
    worker = tab._slots["cc"][account_id].worker
    tab._on_token_obtained("cc", account_id, worker, "earned-token")
    assert tab.cred_manager.get_launcher_token(account_id) == "earned-token"


def test_without_a_router_a_missing_login_fails_as_it_always_did(stage):
    account_id = add(stage, "ttr", "demouser", password="")
    stage.launch_tab.set_accounts_router(None)
    stage.launch_tab.launch_account("ttr", account_id)
    assert stage.failures == [(account_id, "Missing username or password. Click Edit.")]
    assert stage.open_sheet_name() is None


# ── Looks from an account page ─────────────────────────────────────────────

def test_a_rows_pencil_opens_its_shown_toon_and_closing_returns_to_the_list(stage, qapp):
    tab = stage.launch_tab
    account_id = add(stage, "ttr", "demouser")
    tab._recent_toons.record(account_id, "Hector", "ttr", dna="aa")
    tab._recent_toons.record(account_id, "Flossbud", "ttr", dna="bb")
    tab._render_current_view("ttr")
    stage.accounts_backend.set_primary(account_id, "Hector")
    stage.open_list()
    click(stage.accounts_sheet.row(account_id).pencil)
    # The Appearance sheet takes the Accounts sheet's place in the toon host.
    assert stage.toon_sheet_host.current() is stage.appearance_sheet
    assert not tab.grandstand.in_focus_mode()
    assert stage.appearance_sheet.draft().toon_name == "Hector"
    click(stage.appearance_sheet.close_key)
    qapp.processEvents()
    assert stage.open_sheet_name() == SHEET_ACCOUNTS
    assert stage.accounts_sheet.account_id() is None     # the list, not the sign-in
    assert stage.accounts_sheet.focusWidget() is stage.accounts_sheet.row(account_id)


def test_closing_an_editor_opened_from_a_card_goes_nowhere(stage, qapp):
    tab = stage.launch_tab
    account_id = add(stage, "ttr", "demouser")
    tab._recent_toons.record(account_id, "Flossbud", "ttr", dna="bb")
    tab._render_current_view("ttr")
    tab._open_appearance_sheet("ttr", account_id)
    assert stage.toon_sheet_host.current() is stage.appearance_sheet
    click(stage.appearance_sheet.close_key)
    qapp.processEvents()
    assert stage.open_sheet_name() is None and not stage.toon_sheet_host.is_open()


def test_another_sheet_over_a_look_from_accounts_does_not_lead_back(stage, qapp):
    tab = stage.launch_tab
    account_id = add(stage, "ttr", "demouser")
    tab._recent_toons.record(account_id, "Flossbud", "ttr", dna="bb")
    tab._render_current_view("ttr")
    stage._open_look_from_account(account_id, "ttr", "Flossbud")
    assert stage.toon_sheet_host.current() is stage.appearance_sheet
    stage.open_sheet(SHEET_SETTINGS)
    stage.open_sheet(None)
    qapp.processEvents()
    assert stage.open_sheet_name() is None and not stage.toon_sheet_host.is_open()


def test_a_change_in_the_appearance_sheet_is_stored_and_passed_on(stage, qapp):
    tab = stage.launch_tab
    account_id = add(stage, "ttr", "demouser")
    tab._recent_toons.record(account_id, "Flossbud", "ttr", dna="bb")
    tab._render_current_view("ttr")
    saved = []
    tab.look_saved.connect(lambda game, name: saved.append((game, name)))
    tab._open_appearance_sheet("ttr", account_id)
    sheet = stage.appearance_sheet
    sheet._on_look(1)
    sheet.write_now()
    entry = tab._customizations.get("ttr", "Flossbud")
    assert entry["portrait"]["gradient"]["start"] == gp.LOOKS[1][2]
    assert saved == [("ttr", "Flossbud")]
    assert tab.grandstand.entry_for("ttr", account_id).look == sheet.draft().preview_entry()
    click(sheet.undo_key)
    assert tab._customizations.get("ttr", "Flossbud") == {}
    assert saved == [("ttr", "Flossbud")] * 2


def test_a_launch_state_change_makes_the_backend_ask_the_keyring_again(stage):
    """A first Corporate Clash sign-in earns a token mid-launch: once the
    launch state moves, the account must read as saved."""
    from services.ttr_login_service import LoginState
    tab = stage.launch_tab
    clash = add(stage, "cc", "clashdemo", password="")
    backend = stage.accounts_backend
    assert backend.account(clash).login == m.LOGIN_NONE
    tab.cred_manager.set_launcher_token(clash, "earned")
    assert backend.account(clash).login == m.LOGIN_NONE        # still the cached answer
    tab._slots["cc"][clash].state = LoginState.LAUNCHING
    tab._render_current_view("cc")
    assert backend.account(clash).login == m.LOGIN_SAVED


# ── The launcher card of a rejected sign-in ────────────────────────────────

def _card(stage, account_id):
    return stage.launch_tab.grandstand.shelf.card_for(account_id)


def _reject(stage, game, account_id, reason="Incorrect password."):
    stage.launch_tab.cred_manager.set_login_failed(account_id, True, reason)
    stage.launch_tab._render_current_view(game)


def test_a_rejected_sign_in_turns_the_card_into_a_fix_login_card(stage, qapp):
    account_id = add(stage, "ttr", "demouser")
    card = _card(stage, account_id)
    assert not card.shows_fix_login() and card.fix_pill.isHidden()
    _reject(stage, "ttr", account_id)
    card = _card(stage, account_id)
    qapp.processEvents()
    assert card.shows_fix_login()
    assert card.fix_pill.isVisibleTo(card) and card.fix_pill.text() == "Fix login"
    assert card.fix_pill.height() == 22
    assert not card.footer.isVisibleTo(card)              # the pill replaces it
    assert not card.action.isVisibleTo(card)              # no Launch / Retry on it
    assert card.rect().contains(card.fix_pill.geometry())


def test_the_fix_login_pill_opens_the_account_on_its_login_form(stage):
    account_id = add(stage, "ttr", "demouser")
    _reject(stage, "ttr", account_id)
    click(_card(stage, account_id).fix_pill)
    sheet = stage.accounts_sheet
    assert stage.open_sheet_name() == SHEET_ACCOUNTS
    assert sheet.account_id() == account_id and sheet.open_mode() == sheet.FIX
    assert editor(stage).failed == "The last sign-in was rejected. Incorrect password."


def test_pressing_a_failed_card_opens_fix_login_and_does_not_stage_it(stage):
    account_id = add(stage, "ttr", "demouser")
    _reject(stage, "ttr", account_id)
    party = stage.launch_tab._party
    stage.launch_tab.grandstand._on_card_clicked(account_id)
    assert not party.is_selected("ttr", account_id)
    assert stage.accounts_sheet.open_mode() == stage.accounts_sheet.FIX


def test_a_failed_account_is_not_left_selected_for_launch(stage):
    good = add(stage, "ttr", "good")
    bad = add(stage, "ttr", "bad")
    party = stage.launch_tab._party
    party.toggle("ttr", good)
    party.toggle("ttr", bad)
    _reject(stage, "ttr", bad)
    assert party.selected("ttr") == [good]


def test_fixing_the_login_gives_the_card_back(stage, qapp):
    account_id = add(stage, "ttr", "demouser", password="wrong")
    _reject(stage, "ttr", account_id)
    stage.accounts_backend.save_login(account_id, "demouser", "right", True)
    qapp.processEvents()
    card = _card(stage, account_id)
    assert not card.shows_fix_login() and not card.fix_pill.isVisibleTo(card)
    stage.launch_tab.grandstand._on_card_clicked(account_id)
    assert stage.launch_tab._party.is_selected("ttr", account_id)


def test_a_running_account_shows_running_not_the_pill(stage):
    account_id = add(stage, "ttr", "demouser")
    stage.launch_tab.cred_manager.set_login_failed(account_id, True)
    stage.launch_tab._slots["ttr"][account_id].launcher = type(
        "Live", (), {"is_running": lambda self: True, "kill": lambda self: None})()
    stage.launch_tab._render_current_view("ttr")
    card = _card(stage, account_id)
    assert not card.shows_fix_login() and card.footer_text() == "Running"


def test_without_an_accounts_sheet_there_is_no_fix_login_card(stage):
    account_id = add(stage, "ttr", "demouser")
    stage.launch_tab.cred_manager.set_login_failed(account_id, True)
    stage.launch_tab.set_accounts_router(None)
    card = _card(stage, account_id)
    assert not card.shows_fix_login() and card.fix_pill.isHidden()


def test_the_failed_card_is_drawn_with_a_red_border(stage, qapp):
    from PySide6.QtGui import QColor
    account_id = add(stage, "ttr", "demouser")
    stage.resize(880, 860)
    qapp.processEvents()

    def border_colour():
        card = _card(stage, account_id)
        origin = card.mapTo(stage, card.rect().topLeft())
        image = stage.grab().toImage()
        return image.pixelColor(origin.x() + card.width() // 2, origin.y())

    plain = border_colour()
    _reject(stage, "ttr", account_id)
    qapp.processEvents()
    failed = border_colour()
    from utils.widgets.grandstand import palette
    red = QColor(palette.fix_login(stage._is_dark())["card_border"])
    distance = (abs(failed.red() - red.red()) + abs(failed.green() - red.green())
                + abs(failed.blue() - red.blue()))
    assert distance < 90, failed.name()
    assert failed.red() - failed.blue() > 60 and plain.red() - plain.blue() < 60


# ── The Appearance editor's contract with an Accounts sheet ────────────────

def _two_toons(stage):
    tab = stage.launch_tab
    account_id = add(stage, "ttr", "demouser", label="Main")
    tab._recent_toons.record(account_id, "Hector", "ttr", dna="aa")
    tab._recent_toons.record(account_id, "Flossbud", "ttr", dna="bb")
    tab._recent_toons.set_primary(account_id, "Flossbud")
    tab._render_current_view("ttr")
    return account_id


def test_other_toons_only_retargets_the_sheet(stage):
    tab = stage.launch_tab
    account_id = _two_toons(stage)
    tab._open_appearance_sheet("ttr", account_id)
    sheet = stage.appearance_sheet
    assert sheet.draft().toon_name == "Flossbud"
    box = sheet.side.toons
    assert box.isVisibleTo(sheet) and tooltip_words(box) == at.OTHER_TOONS
    names = [box.itemData(i) for i in range(box.count())]
    assert sorted(names) == ["Flossbud", "Hector"]
    box.setCurrentIndex(names.index("Hector"))
    assert sheet.draft().toon_name == "Hector"                       # re-targeted
    assert stage.toon_sheet_host.current() is sheet
    assert tab._recent_toons.primary_name(account_id) == "Flossbud"  # untouched
    assert tab.grandstand.entry_for("ttr", account_id).toon_name == "Flossbud"


def test_a_look_saved_for_a_named_toon_goes_under_that_toons_key(stage):
    tab = stage.launch_tab
    account_id = _two_toons(stage)
    assert tab.open_appearance_for_toon("ttr", "Hector", account_id) is True
    sheet = stage.appearance_sheet
    draft = sheet.draft()
    assert draft.toon_name == "Hector" and draft.game == "ttr"
    sheet._on_look(2)
    sheet.write_now()
    assert tab._customizations.get("ttr", "Hector")["portrait"]
    assert tab._customizations.get("ttr", "Flossbud") == {}


def test_without_an_accounts_sheet_the_editor_is_as_it_was(stage):
    from utils.widgets.grandstand import appearance_sheet as appearance
    from utils.widgets.grandstand.appearance_controls import SWITCHER_NOTE
    tab = stage.launch_tab
    account_id = _two_toons(stage)
    tab.set_accounts_router(None)
    tab.set_appearance_host(None)                  # the classic window's launcher
    tab._open_appearance_sheet("ttr", account_id)
    editor = tab.grandstand.appearance_sheet
    assert tab.grandstand.sheet.header.cross_link_text() == appearance.CROSS_LINK
    editor._on_pill_clicked()
    assert editor.switcher.heading_text() == "2 toons on Main"
    assert editor.switcher.note.text() == SWITCHER_NOTE
    editor._close_popovers()
    tab.grandstand.subject_toon_chosen.emit("ttr", account_id, "Hector")
    assert tab._recent_toons.primary_name(account_id) == "Hector"    # the old write


# ── ToonGuard on the popup card ──────────────────────────────────────────
def _asking_worker(stage, game, account_id):
    from unittest.mock import MagicMock
    from tabs.launch_tab import AccountSlot
    worker = MagicMock(name="asker")
    stage.launch_tab._slots[game][account_id] = AccountSlot(
        account_id=account_id, worker=worker)
    return worker


@pytest.mark.parametrize("typed", ["123 456", None])
def test_a_toonguard_code_is_asked_on_the_card(stage, qapp, monkeypatch, typed):
    import tabs.launch_tab as lt
    monkeypatch.setattr(lt.QInputDialog, "getText", staticmethod(
        lambda *a, **k: pytest.fail("the toon window asked through QInputDialog")))
    tab = stage.launch_tab
    account_id = add(stage, "ttr", "demouser")
    tab._recent_toons.record(account_id, "Hector", "ttr", dna="aa")
    worker = _asking_worker(stage, "ttr", account_id)
    seen = []

    def on_open(card):
        seen.append((card.title(), card.body_text()))
        if typed is None:
            card.answer("")
        else:
            card.first_focus().setText(typed)
            card.answer("ok")
    stage.toon_popup_host.opened.connect(on_open)
    try:
        tab._prompt_2fa("ttr", account_id, "Check your authenticator app.")
        qapp.processEvents()
    finally:
        stage.toon_popup_host.opened.disconnect(on_open)
    assert seen and seen[0][0] == "Enter your ToonGuard code"
    assert "Hector needs the code" in seen[0][1]           # the account's toon
    if typed is None:
        worker.cancel.assert_called_once_with()
        worker.submit_2fa.assert_not_called()
        slot = tab._slots["ttr"][account_id]
        assert slot.state == "idle" and slot.message == "2FA cancelled"
    else:
        worker.submit_2fa.assert_called_once_with("123 456")
        worker.cancel.assert_not_called()
    assert tab._pending_2fa == set()


def test_a_code_asked_while_another_popup_is_up_waits_for_it(stage, qapp, monkeypatch):
    """The sign-in asks on its own: the question is not lost (nor refused)
    because the player is answering another popup."""
    from utils import toonkit as tk
    from utils.widgets.launchpad import popups
    tab = stage.launch_tab
    account_id = add(stage, "ttr", "demouser")
    worker = _asking_worker(stage, "ttr", account_id)
    asked = []
    monkeypatch.setattr(popups, "ask_toonguard",
                        lambda parent, name, banner="": asked.append(name) or "777")
    other = tk.PopupCard("Something else", "Answer me first.",
                         [tk.PopupKey("OK", "ok", "primary", default=True)])
    assert stage.toon_popup_host.open(other)
    tab._prompt_2fa("ttr", account_id, "")
    qapp.processEvents()
    assert asked == [] and not worker.submit_2fa.called
    tab._prompt_2fa("ttr", account_id, "")                   # asked again: still one question
    stage.toon_popup_host.answer("ok")
    for _ in range(20):
        qapp.processEvents()
        if asked:
            break
    assert asked == ["demouser"]
    worker.submit_2fa.assert_called_once_with("777")


def test_a_code_answered_after_a_relaunch_goes_nowhere(stage, qapp, monkeypatch):
    """The card waits like the dialog did; a relaunch meanwhile replaced the
    worker, and the answer belongs to the one that asked."""
    from unittest.mock import MagicMock
    from utils import toonkit as tk
    from utils.widgets.launchpad import popups
    tab = stage.launch_tab
    account_id = add(stage, "ttr", "demouser")
    asker = _asking_worker(stage, "ttr", account_id)
    newcomer = MagicMock(name="newcomer")
    monkeypatch.setattr(popups, "ask_toonguard", lambda *a, **k: "777")
    other = tk.PopupCard("Something else", "Answer me first.",
                         [tk.PopupKey("OK", "ok", "primary", default=True)])
    assert stage.toon_popup_host.open(other)
    tab._prompt_2fa("ttr", account_id, "")
    tab._slots["ttr"][account_id].worker = newcomer
    stage.toon_popup_host.answer("ok")
    for _ in range(20):
        qapp.processEvents()
    for w in (asker, newcomer):
        w.submit_2fa.assert_not_called()
        w.cancel.assert_not_called()
    assert tab._pending_2fa == set()


def test_a_dropped_draft_says_so_on_the_windows_toast(stage, qapp):
    from utils import toonkit as tk
    from utils.widgets.launchpad import accounts_toon as at
    stage.open_list()
    sheet = stage.accounts_sheet
    assert sheet.open_add_form("ttr")
    qapp.processEvents()
    stage.toon_sheet_host.close()
    qapp.processEvents()
    toasts = [t for t in stage.findChildren(tk.Toast) if t.isVisible()]
    assert [t.text() for t in toasts] == [at.DROPPED_TOAST]


def test_a_party_that_fails_one_way_gets_one_card_that_counts(stage, qapp, monkeypatch):
    """Four accounts that fail with the same server message: one login-failed
    card, its fine print counting the other three as they land; Edit sign-in
    opens the first account. A failure after the card was answered is a new
    card: nothing is gathered across that."""
    monkeypatch.delattr(stage.launch_tab, "_show_failure_dialog")   # the real card
    tab, host = stage.launch_tab, stage.toon_popup_host
    ids = [add(stage, "ttr", f"user{n}") for n in range(1, 5)]
    for account_id in ids:
        tab.launch_account("ttr", account_id)
    assert [entry[1] for entry in stage.launches] == ids
    for n, account_id in enumerate(ids):
        tab._on_login_failed("ttr", account_id, tab._slots["ttr"][account_id].worker,
                             "Server is down.")
        qapp.processEvents()
        card = host.current()
        assert card is not None and card.title() == "Toontown Rewritten login failed"
        if n:
            word = "account" if n == 1 else "accounts"
            assert card.blocks()[-1] == ("fine", f"{n} more {word} failed the same way.")
    assert card.blocks()[:2] == [("text", "Account 1 couldn’t sign in."),
                                 ("message", "Server is down.")]
    card.key("edit").click()
    for _ in range(3):
        qapp.processEvents()
    assert host.current() is None
    assert stage.open_sheet_name() == SHEET_ACCOUNTS
    assert stage.accounts_sheet.account_id() == ids[0]

    stage.toon_sheet_host.close()
    qapp.processEvents()
    tab.launch_account("ttr", ids[1])
    tab._on_login_failed("ttr", ids[1], tab._slots["ttr"][ids[1]].worker, "Server is down.")
    qapp.processEvents()
    again = host.current()
    assert again is not None and again is not card
    assert again.blocks() == [("text", "Account 2 couldn’t sign in."),
                              ("message", "Server is down.")]
    again.key("ok").click()


def test_stop_on_a_card_closes_the_game_and_says_so(stage, qapp, monkeypatch):
    """A card's Stop, confirmed: the game closes and the window's toast
    says "{name} has left the game." Cancelled: nothing closes, nothing is
    said. A game that exits by itself is no toast."""
    from utils import toonkit as tk
    from utils.widgets.launchpad import popups
    tab = stage.launch_tab
    account_id = add(stage, "ttr", "demouser", label="Gag alt")
    slot = tab._slots["ttr"][account_id]
    slot.launcher = FakeLauncher()
    slot.launcher.running = True

    def toasts():
        return [t.text() for t in stage.findChildren(tk.Toast) if t.isVisible()]

    asked = []
    monkeypatch.setattr(popups, "confirm_quit_game",
                        lambda parent: (asked.append(parent), (False, False))[1])
    tab.grandstand.quit_requested.emit("ttr", account_id)       # the card's Stop
    assert len(asked) == 1 and not slot.launcher.killed and toasts() == []
    monkeypatch.setattr(popups, "confirm_quit_game", lambda parent: (True, False))
    tab.grandstand.quit_requested.emit("ttr", account_id)
    assert slot.launcher.killed
    assert toasts() == ["Gag alt has left the game."]

    for toast in stage.findChildren(tk.Toast):
        toast.clear()
    tab._on_game_exited("ttr", account_id, slot.launcher, 0)       # it went by itself
    qapp.processEvents()
    assert toasts() == []
