"""The header chip, the update sheet and What's new, in a stand-in window and
in the real launchpad window."""
import json
import os

import pytest
from PySide6.QtCore import QObject, QPoint, Qt, Signal
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QWidget

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from utils import release_highlights, update_flow                    # noqa: E402
from utils.install_method import InstallMethod                       # noqa: E402
from utils.rollcall import motion                                    # noqa: E402
from utils.settings_keys import WHATS_NEW_SEEN_VERSION               # noqa: E402

SIZE = 88_300_000
NOTES = {"version": "v0.8.0-alpha.2",
         "highlights": [{"title": "Light theme", "text": "Follows your system."},
                        {"title": "Logs console", "text": "One live console."},
                        {"title": "Feature discovery", "text": "Hints point things out."}],
         "fixes": ["a", "b", "c"]}


def _info():
    block = "<!-- ttmt:highlights\n" + json.dumps(NOTES) + "\n-->"
    return {"tag_name": "v0.8.0-alpha.2", "body": block, "html_url": "https://example.invalid/r",
            "assets": [{"name": "Setup.exe", "size": SIZE,
                        "browser_download_url": "https://example.invalid/s.exe"}]}


class Settings:
    def __init__(self):
        self.settings = {}
        self.loaded_keys = frozenset({"theme"})

    def get(self, key, default=None):
        return self.settings.get(key, default)

    def set(self, key, value):
        self.settings[key] = value


class Downloader(QObject):
    progress = Signal(int, int)
    finished = Signal(str)
    failed = Signal(str)

    def start(self, _asset):
        return True

    def shutdown(self):
        pass


@pytest.fixture(autouse=True)
def frozen_clock(tmp_path, monkeypatch):
    from utils import update_download
    monkeypatch.setattr(update_download, "download_dir", lambda: str(tmp_path / "dl"))
    os.makedirs(tmp_path / "dl", exist_ok=True)
    motion.set_now(0)
    motion.set_reduced(False)
    yield
    motion.set_now(None)


@pytest.fixture
def standin(qapp):
    """The header and the update sheets on a bare widget: the chip, the
    flow and the toon sheets, without the rest of the window."""
    from utils import toonkit as tk
    from utils.widgets.launchpad.header import HEADER_H, LaunchpadHeader
    from utils.widgets.launchpad.update_toon import ToonUpdateSheets
    window = QWidget()
    window.resize(880, 860)
    window.header = LaunchpadHeader(window)
    window.header.setGeometry(0, 0, 880, HEADER_H)
    window.host = tk.SheetHost(window, is_dark=False)
    window.sheet = ToonUpdateSheets(window.host)
    toons = {"up": False}
    downloader = Downloader()
    flow = update_flow.UpdateFlow(
        Settings(), install_method=InstallMethod.WINDOWS_INSTALLER,
        local_tag="v0.8.0-alpha.1", downloader=downloader,
        start_update_window=lambda *a, **k: True, toons_running=lambda: toons["up"])
    flow.changed.connect(lambda: window.header.set_update_chip(flow.chip()))
    flow.sheet_requested.connect(
        lambda show: window.sheet.show_update() if show else window.sheet.hide_sheet())
    window.sheet.set_flow(flow)
    window.flow, window.downloader, window.toons = flow, downloader, toons
    window.show()
    yield window
    window.header.update_chip._ticker.stop()
    window.host.close(restore_focus=False)
    window.close()
    window.deleteLater()


# ── The chip ───────────────────────────────────────────────────────────────


def test_the_chip_takes_the_session_statuss_place_and_gives_it_back(standin):
    header = standin.header
    header.set_toon_count(2)
    assert header.status.isVisible() and not header.update_chip.isVisible()
    standin.flow.on_update_available(_info())
    assert header.update_chip.isVisible() and not header.status.isVisible()
    assert header.update_chip.chip().label == "Update ready"
    standin.flow.skip()
    assert not header.update_chip.isVisible() and header.status.isVisible()


def test_the_chip_sits_right_16_and_never_reaches_the_wordmark(standin):
    """In the session status's place (right 16), a 30 high key with its 3 px
    lip, centred on the nav keys' face (top 62, 34 high)."""
    from utils.widgets.launchpad.update_chip import FOCUS_PAD
    header = standin.header
    standin.flow.on_check_started(True)
    standin.flow.on_check_failed("offline")           # the longest label
    chip = header.update_chip
    right = chip.x() + chip.width() - FOCUS_PAD
    assert right == header.width() - 16
    assert chip.y() + FOCUS_PAD == 64 and chip.height() - 2 * FOCUS_PAD == 33
    logo_right = header.logo.x() + header.logo.width()
    assert chip.x() + FOCUS_PAD > logo_right


def test_a_quiet_chip_is_not_clickable(standin, qapp):
    clicks = []
    standin.header.update_chip_clicked.connect(lambda: clicks.append(1))
    standin.flow.on_check_started(True)
    chip = standin.header.update_chip
    QTest.mouseClick(chip, Qt.LeftButton, pos=QPoint(chip.width() // 2, chip.height() // 2))
    assert clicks == []
    standin.flow.on_update_available(_info())
    QTest.mouseClick(chip, Qt.LeftButton, pos=QPoint(chip.width() // 2, chip.height() // 2))
    assert clicks == [1]


def test_the_downloading_chip_carries_the_percentage(standin):
    standin.flow.on_update_available(_info())
    standin.flow.update_now()
    standin.downloader.progress.emit(int(SIZE * 0.42), SIZE)
    chip = standin.header.update_chip
    assert chip.chip().percent == 42 and chip.accessibleName() == "Downloading 42%"
    width = chip.width()
    standin.downloader.progress.emit(SIZE, SIZE)
    assert chip.width() == width                      # counting does not resize it


# ── The update sheet ───────────────────────────────────────────────────────


def _keys(sheet):
    return {k.text(): k for k in sheet.update_frame.actions.keys()}


def test_the_offer_shows_the_highlights_and_one_primary_key(standin):
    standin.flow.on_update_available(_info())
    sheet = standin.sheet
    assert sheet.is_open() and sheet.mode() == "update"
    texts = sheet.texts()
    assert "A new build is ready." in texts
    for title in ("Light theme", "Logs console", "Feature discovery"):
        assert title in texts
    assert "84.2 MB \u00b7 installs after a restart" in texts
    frame = sheet.update_frame
    assert frame.primary.text() == "Update now"
    assert [k.tone() for k in frame.actions.keys()].count("primary") == 1


def test_as_administrator_the_offer_shows_the_line_and_no_key_that_installs(
        standin, monkeypatch):
    """utils/update_level: an elevated copy shows the new version with one
    line; no meter, no primary key, nothing that downloads or installs."""
    from utils import update_level
    monkeypatch.setattr("utils.game_start.running_elevated", lambda *a, **k: True)
    standin.flow.on_update_available(_info())
    sheet = standin.sheet
    standin.flow.chip_clicked()
    assert sheet.is_open() and sheet.mode() == "update"
    texts = sheet.texts()
    assert "A new build is ready." in texts and update_level.SHEET_LINE in texts
    frame = sheet.update_frame
    assert frame.primary is None and frame.meter is None
    assert set(_keys(sheet)) == {"Later", "Skip this version"}
    started = []
    monkeypatch.setattr(standin.downloader, "start", lambda asset: started.append(asset))
    standin.flow.update_now()
    assert started == []


def test_the_sheet_follows_the_download_without_rebuilding_its_rows(standin):
    standin.flow.on_update_available(_info())
    _keys(standin.sheet)["Update now"].click()
    frame = standin.sheet.update_frame
    assert "Getting it ready." in standin.sheet.texts()
    actions = frame.actions
    standin.downloader.progress.emit(int(SIZE * 0.5), SIZE)
    assert frame.actions is actions                       # same rows, new numbers
    assert frame.meter.tail() == "50%"
    assert frame.meter.fraction() == pytest.approx(0.5)
    standin.downloader.failed.emit("network")
    assert "Lost the connection." in standin.sheet.texts()


def test_closing_the_sheet_cancels_nothing(standin):
    standin.flow.on_update_available(_info())
    standin.flow.update_now()
    standin.host.close()                                  # Esc, the scrim, the close key
    assert not standin.sheet.is_open()
    assert standin.flow.state == update_flow.DOWNLOADING
    assert standin.header.update_chip.chip().kind == update_flow.CHIP_DOWNLOADING


def test_ready_shows_in_game_copy_while_toons_are_up(standin):
    standin.flow.on_update_available(_info())
    standin.flow.update_now()
    standin.sheet.hide_sheet()
    standin.toons["up"] = True
    standin.downloader.finished.emit("C:\\Temp\\setup.exe")
    assert not standin.sheet.is_open()
    standin.sheet.show_update()
    assert "Your toons are still in game." in standin.sheet.texts()
    assert standin.sheet.update_frame.primary.text() == "Next launch"


# ── What's new ─────────────────────────────────────────────────────────────


def test_whats_new_lists_the_highlights_and_closes_on_got_it(standin):
    notes = release_highlights._parse(NOTES)
    urls, closed = [], []
    sheet = standin.sheet
    sheet.open_url.connect(urls.append)
    sheet.closed.connect(closed.append)
    sheet.show_whats_new(notes, "https://example.invalid/tag")
    assert sheet.mode() == "whats_new"
    texts = sheet.texts()
    assert "New in v0.8.0-alpha.2" in texts
    for title, text in (("Light theme", "Follows your system."),
                        ("Logs console", "One live console."),
                        ("Feature discovery", "Hints point things out.")):
        assert title in texts and text in texts
    keys = {k.text(): k for k in sheet.whats_new_frame.actions.keys()}
    keys["Release notes"].click()
    assert urls == ["https://example.invalid/tag"]
    keys["Got it"].click()
    assert not sheet.is_open() and closed == ["whats_new"]


def test_whats_new_with_two_highlights_lists_two(standin):
    """A release may have fewer than three highlights (the shipped file has
    two): the sheet shows what there is."""
    notes = release_highlights._parse({**NOTES, "highlights": NOTES["highlights"][1:]})
    standin.sheet.show_whats_new(notes, "")
    texts = standin.sheet.texts()
    assert "Light theme" not in texts
    assert "Logs console" in texts and "Feature discovery" in texts
    keys = [k.text() for k in standin.sheet.whats_new_frame.actions.keys()]
    assert keys == ["Got it"]                              # no link without a URL


# ── In the real window ─────────────────────────────────────────────────────


def _dispose(window, qapp):
    window._quitting = True
    window.close()
    qapp.processEvents()


@pytest.fixture
def launchpad(qapp, monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("TTMT_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("TTMT_SELF_CHECK", "1")
    monkeypatch.setenv("TTMT_GRANDSTAND", "1")
    checks = []
    monkeypatch.setattr("utils.update_checker.UpdateChecker.check_async",
                        lambda self, *, manual: checks.append(manual) or True)
    quits = []
    monkeypatch.setattr("utils.launchpad_window._quit_app", lambda: quits.append(1))
    from utils.launchpad_window import LaunchpadWindow
    window = LaunchpadWindow()
    window.resize(880, 860)
    window.show()
    qapp.processEvents()
    window.checks, window.quits = checks, quits
    yield window
    _dispose(window, qapp)


def test_the_launchpad_wires_the_checker_to_the_chip_and_the_sheet(launchpad, capsys):
    window = launchpad
    assert window.update_flow.local_tag.startswith("v")
    window.update_checker.check_started.emit(True)
    assert window.header.update_chip.chip().kind == update_flow.CHIP_CHECKING
    window.update_checker.update_available.emit(_info_newer(window))
    assert window.header.update_chip.chip().kind == update_flow.CHIP_UPDATE
    assert window.update_sheet.is_open()
    assert "A new build is ready." in window.update_sheet.texts()


def _info_newer(window):
    info = _info()
    info["tag_name"] = "v99.0.0"
    return info


def test_the_chip_toggles_the_sheet(launchpad, qapp):
    window = launchpad
    window.update_checker.update_available.emit(_info_newer(window))
    window.header.update_chip_clicked.emit()
    assert not window.update_sheet.is_open()
    window.header.update_chip_clicked.emit()
    assert window.update_sheet.is_open()


def test_retry_from_the_chip_checks_again(launchpad):
    window = launchpad
    window.update_checker.check_started.emit(True)
    window.update_checker.check_failed.emit("offline")
    window.header.update_chip_clicked.emit()
    assert window.checks == [True]


def test_a_handed_over_update_quits_the_app(launchpad):
    window = launchpad
    window.update_flow.quit_requested.emit()
    assert window._quitting is True


def test_whats_new_shows_once_for_an_updated_install(launchpad, monkeypatch):
    window = launchpad
    tag = window.update_flow.local_tag
    notes = release_highlights._parse(dict(NOTES, version=tag))
    monkeypatch.setattr(release_highlights, "shipped", lambda: notes)
    monkeypatch.setattr("utils.update_flow.is_first_run", lambda _sm: False)
    window._maybe_show_whats_new()
    assert window.update_sheet.mode() == "whats_new"
    texts = window.update_sheet.texts()
    assert f"New in {tag}" in texts and "3 new things" in texts
    assert all(h["title"] in texts and h["text"] in texts for h in NOTES["highlights"])
    assert window.toon_sheet_host.current() is window.update_sheet.whats_new_frame
    assert window.header.open_sheet() is None           # no header button is lit for it
    window.update_sheet.whats_new_frame.primary.click()  # "Got it"
    assert not window.update_sheet.is_open()
    assert window.settings_manager.get(WHATS_NEW_SEEN_VERSION) == tag
    assert window.header.update_chip.chip().kind == update_flow.CHIP_WHATS_NEW
    window.header.update_chip_clicked.emit()             # the chip reopens it at page 1
    assert window.update_sheet.mode() == "whats_new" and window.update_sheet.page() == 0


def test_a_first_run_is_not_shown_whats_new(launchpad, monkeypatch):
    window = launchpad
    tag = window.update_flow.local_tag
    monkeypatch.setattr(release_highlights, "shipped",
                        lambda: release_highlights._parse(dict(NOTES, version=tag)))
    monkeypatch.setattr("utils.update_flow.is_first_run", lambda _sm: True)
    window._maybe_show_whats_new()
    assert not window.update_sheet.is_open()
    assert window.settings_manager.get(WHATS_NEW_SEEN_VERSION) == tag


# ── The toon sheets in the window's centred host ───────────────────────────


def test_the_update_sheet_is_a_toon_sheet_that_follows_the_flow(launchpad, qapp):
    from utils import toonkit as tk
    from utils.widgets.launchpad.header import SHEET_ACCOUNTS, SHEET_SETTINGS
    window = launchpad
    sheets = window.update_sheet
    window.update_checker.update_available.emit(_info_newer(window))
    frame = sheets.update_frame
    assert window.toon_sheet_host.current() is frame and isinstance(frame, tk.SheetFrame)
    assert frame.title() == "Update" and frame.body.title() == "A new build is ready."
    assert frame.view_key() == "offer" and not frame.status.is_bad()
    view = window.update_flow.view()
    assert frame.status.text() == view.micro and frame.meter is None    # an offer: no meter
    assert view.floor_label in sheets.texts()
    assert [k.text() for k in frame.actions.keys()] == ["Skip this version", "Later", "Update now"]
    assert frame.primary.text() == "Update now"
    seen = []
    sheets.closed.connect(seen.append)
    window.open_sheet(SHEET_SETTINGS)                   # another sheet takes its place
    assert seen == ["update"] and not sheets.is_open()
    assert window.open_sheet_name() == SHEET_SETTINGS
    sheets.show_update()                                # and it takes Settings' place
    assert sheets.mode() == "update" and window.open_sheet_name() is None
    assert window.header.open_sheet() is None
    window.open_sheet(SHEET_ACCOUNTS)                   # Accounts closes it too
    assert not sheets.is_open() and seen == ["update", "update"]
    window.update_flow.sheet_requested.emit(True)
    assert sheets.is_open() and window.open_sheet_name() is None    # one sheet at a time
    frame.actions.keys()[1].click()                     # Later
    assert not sheets.is_open()


def test_a_key_of_the_update_sheet_calls_the_flow_and_the_meter_moves(qapp):
    from utils import toonkit as tk
    from utils.widgets.launchpad.update_toon import ToonUpdateSheets
    win = QWidget()
    win.resize(852, 830)
    host = tk.SheetHost(win, is_dark=False)
    sheets = ToonUpdateSheets(host)
    calls = []

    class Flow(QObject):
        changed = Signal()
        view_now = None

        def view(self):
            return self.view_now

        def update_now(self):
            calls.append("update_now")

        def later(self):
            calls.append("later")

    flow = Flow()
    sheets.set_flow(flow)
    sheets.show_update()                                # nothing to show: stays shut
    assert not sheets.is_open()
    flow.view_now = update_flow.SheetView(
        key="offer", micro="Update \u00b7 v1 \u2192 v2", headline="A new build is ready.",
        highlights=("One", "Two"), primary=("Update now", "update_now"),
        secondary=("Later", "later"), floor_label="48 MB")
    win.show()
    sheets.show_update()
    frame = sheets.update_frame
    assert sheets.mode() == "update" and "One" in sheets.texts() and "In this version" in sheets.texts()
    frame.primary.click()
    frame.actions.keys()[0].click()
    assert calls == ["update_now", "later"]
    flow.view_now = update_flow.SheetView(
        key="dl", micro="Downloading v2", headline="Getting it ready.",
        body="Keep playing.", secondary=("Hide", "later"),
        floor_label="Downloading \u00b7 10 of 48 MB", floor_tail="21%", fraction=0.21)
    flow.changed.emit()
    assert frame.view_key() == "dl" and frame.body.title() == "Getting it ready."
    assert frame.primary is None and [k.text() for k in frame.actions.keys()] == ["Hide"]
    meter = frame.meter
    assert isinstance(meter, tk.Meter) and meter.fraction() == 0.21
    flow.view_now = update_flow.SheetView(
        key="dl", micro="Downloading v2", headline="Getting it ready.",
        body="Keep playing.", secondary=("Hide", "later"),
        floor_label="Downloading \u00b7 24 of 48 MB", floor_tail="50%", fraction=0.5)
    flow.changed.emit()
    assert frame.meter is meter and meter.fraction() == 0.5 and meter.tail() == "50%"
    flow.view_now = update_flow.SheetView(
        key="fail", micro="Download paused", micro_bad=True, headline="Lost the connection.",
        primary=("Try again", "update_now"), floor_label="Paused", fraction=0.5,
        floor_bad=True)
    flow.changed.emit()
    assert frame.status.is_bad() and frame.meter.is_bad() and frame.meter is not meter
    flow.view_now = None                                # the flow has nothing left: it shuts
    flow.changed.emit()
    assert not sheets.is_open()
    win.close()
