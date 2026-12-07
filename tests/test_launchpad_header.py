"""The launchpad title band in the toon look (toon redesign handoff, "Window
shell"; reference/demo-launcher.css .tb .logo .hint .nav .nv .sess): hint
key, tilted logo plate, nav keys, session status, placement in both themes."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtCore import QPoint
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QWidget

from utils import toonkit as tk
from utils.toonkit import tokens as T
from utils.widgets.launchpad.header import (
    HEADER_H, HINT_H, HINT_LEFT, HINT_TOP, HINT_W, LOGO_GAP, LOGO_H, LOGO_TOP,
    NAV_GAP, NAV_LEFT, NAV_TOP, SHEET_ACCOUNTS, SHEET_BUTTONS, SHEET_KEYSETS,
    SHEET_SETTINGS, STATUS_RIGHT, STATUS_TOP, LaunchpadHeader, NavKeys, nav_tint,
    next_open_sheet, session_status_text,
)


def test_pressing_the_open_sheets_key_closes_and_another_swaps():
    assert next_open_sheet(None, SHEET_KEYSETS) == SHEET_KEYSETS
    assert next_open_sheet(SHEET_KEYSETS, SHEET_KEYSETS) is None
    assert next_open_sheet(SHEET_KEYSETS, SHEET_SETTINGS) == SHEET_SETTINGS


@pytest.mark.parametrize("count, running, text", [
    (0, True, "Idle"), (-2, True, "Idle"), (0, False, "Idle"),
    (1, True, "1 toon"), (2, True, "2 toons"), (4, True, "4 toons"),
    (1, False, "1 toon · stopped"), (3, False, "3 toons · stopped"),
])
def test_session_status_text(count, running, text):
    assert session_status_text(count, running) == text


def test_the_three_nav_keys_in_order_with_their_icons_and_tints():
    assert [(name, label, icon) for name, label, icon in SHEET_BUTTONS] == [
        ("accounts", "Accounts", "user"),
        ("keysets", "Keysets", "keys"),
        ("settings", "Settings", "gear"),
    ]
    assert [nav_tint(n, False).name() for n, _l, _i in SHEET_BUTTONS] == [
        "#0077ff", "#d99a00", "#1f9d4a"]
    # On the dark key face the design brightens them (filter: brightness 1.4).
    assert [nav_tint(n, True).name() for n, _l, _i in SHEET_BUTTONS] == [
        "#00a7ff", "#ffd800", "#2bdc68"]


def test_the_nav_keys_are_paper_keys_of_the_nav_size(qapp):
    row = NavKeys()
    for key in row.buttons.values():
        assert isinstance(key, tk.SoftKey)
        assert key.tone() == "paper"
        assert key.sizeHint().height() == T.H_KEY + T.LIP_KEY       # 34 + 3


def test_row_emits_the_pressed_keys_name(qapp):
    row = NavKeys()
    seen = []
    row.pressed.connect(seen.append)
    row.buttons[SHEET_SETTINGS].click()
    row.buttons[SHEET_ACCOUNTS].click()
    assert seen == [SHEET_SETTINGS, SHEET_ACCOUNTS]


def test_row_remembers_the_open_sheet_but_no_key_stays_lit(qapp):
    """The keys open sheets over the launcher; they are keys, not tabs."""
    row = NavKeys()
    assert row.open_sheet() is None
    row.set_open(SHEET_KEYSETS)
    assert row.open_sheet() == SHEET_KEYSETS
    assert not any(key.is_on() for key in row.buttons.values())
    row.set_open("no-such-sheet")
    assert row.open_sheet() is None


def test_nav_keys_sit_6_apart(qapp):
    row = NavKeys()
    keys = list(row.buttons.values())
    for left, right in zip(keys, keys[1:]):
        assert left.geometry().right() + 1 + NAV_GAP == right.geometry().left()
    assert row.width() == keys[-1].geometry().right() + 1


@pytest.fixture(params=[False, True], ids=["light", "dark"])
def mounted(request, qapp):
    """The band where it lives: at the top of an 852 wide window."""
    parent = QWidget()
    parent.resize(852, 400)
    header = LaunchpadHeader(parent)
    header.apply_theme(request.param)
    header.setGeometry(0, 0, 852, HEADER_H)
    parent.show()
    qapp.processEvents()
    yield header
    parent.close()


def test_placement_follows_the_design(mounted):
    assert mounted.height() == HEADER_H == 108
    hint = mounted.hint_btn.geometry()
    assert (hint.x(), hint.y(), hint.width(), hint.height()) == (
        HINT_LEFT, HINT_TOP, HINT_W, HINT_H) == (16, 14, 30, 28)
    assert (mounted.buttons.x(), mounted.buttons.y()) == (NAV_LEFT, NAV_TOP) == (16, 62)
    assert mounted.status.y() == STATUS_TOP == 70
    assert mounted.status.geometry().right() + 1 == 852 - STATUS_RIGHT
    plate = mounted.logo.plate_rect().translated(mounted.logo.pos())
    assert abs(plate.center().x() - 426) <= 1
    assert plate.top() == LOGO_TOP == 12
    assert mounted.logo.logo_height() == LOGO_H == 50


@pytest.mark.parametrize("width", [820, 852, 1280])
def test_the_plate_stays_clear_of_the_nav_keys_at_every_width(mounted, width):
    mounted.setGeometry(0, 0, width, HEADER_H)
    plate = mounted.logo.plate_rect().translated(mounted.logo.pos())
    assert abs(plate.center().x() - width / 2) <= 1
    gap = plate.left() - (mounted.buttons.geometry().right() + 1)
    assert gap >= LOGO_GAP - 1, (width, gap)
    assert not plate.toRect().intersects(mounted.status.geometry())


def test_the_logo_is_full_size_when_there_is_room(mounted):
    assert mounted.logo.logo_height() == LOGO_H
    mounted.setGeometry(0, 0, 800, HEADER_H)
    assert mounted.logo.logo_height() < LOGO_H            # shrunk to fit
    mounted.setGeometry(0, 0, 852, HEADER_H)
    assert mounted.logo.logo_height() == LOGO_H


def test_status_stays_right_aligned_and_idle_is_shown(mounted):
    assert mounted.status.text() == "Idle" and mounted.status.isVisible()
    assert not mounted.status.is_lit()
    mounted.set_toon_count(3)
    assert mounted.status.text() == "3 toons" and mounted.status.is_lit()
    assert mounted.status.geometry().right() + 1 == 852 - STATUS_RIGHT
    mounted.set_running(False)
    assert mounted.status.text() == "3 toons · stopped"
    assert not mounted.status.is_lit()
    assert mounted.status.geometry().right() + 1 == 852 - STATUS_RIGHT
    mounted.set_toon_count(0)
    assert mounted.status.text() == "Idle"


def _near(c: QColor, target, tol=6) -> bool:
    t = QColor(target)
    return (abs(c.red() - t.red()) <= tol and abs(c.green() - t.green()) <= tol
            and abs(c.blue() - t.blue()) <= tol)


def _on_sheet(header) -> "QImage":  # noqa: F821
    """The band grabbed over the sheet colour, as the window shows it."""
    from PySide6.QtGui import QImage, QPainter
    image = QImage(header.size(), QImage.Format_ARGB32)
    image.fill(T.tokens(header._dark).sheet)
    p = QPainter(image)
    header.render(p, QPoint(0, 0))
    p.end()
    return image


def test_the_band_paints_no_fill_of_its_own(mounted):
    """The sheet shows through between the pieces."""
    image = _on_sheet(mounted)
    sheet = T.tokens(mounted._dark).sheet
    assert _near(image.pixelColor(200, 40), sheet)
    assert _near(image.pixelColor(600, 100), sheet)


def test_the_pieces_paint_their_design_colours(mounted):
    t = T.tokens(mounted._dark)
    image = _on_sheet(mounted)
    # The logo plate's face, beside the wordmark, inside its padding.
    plate = mounted.logo.plate_rect().translated(mounted.logo.pos())
    assert _near(image.pixelColor(int(plate.left()) + 8, int(plate.center().y())), t.logo_bg)
    # A nav key's paper face, right of its label.
    key = mounted.buttons.buttons[SHEET_SETTINGS]
    face = key.geometry().translated(mounted.buttons.pos())
    face_colour = t.kbg if mounted._dark else t.paper
    assert _near(image.pixelColor(face.right() - 4, face.top() + 17), face_colour)
    # The nav key's lip, in the sheet's lip colour, under its face.
    assert _near(image.pixelColor(face.center().x(), face.top() + T.H_KEY + 1), t.lip)
    # The status dot: pale blue while idle.
    dot = mounted.status.geometry()
    assert _near(image.pixelColor(dot.left() + 4, dot.center().y()), t.session_idle, tol=12)


def test_hint_key_reports_its_state_and_emits(mounted):
    seen = []
    mounted.hints_toggled.connect(lambda: seen.append(1))
    mounted.hint_btn.click()
    assert seen == [1]
    mounted.set_hints_enabled(False)
    assert "off" in mounted.hint_btn.toolTip() and not mounted.hint_btn.is_on()
    mounted.set_hints_enabled(True)
    assert "on" in mounted.hint_btn.toolTip() and mounted.hint_btn.is_on()
    assert mounted.hint_btn.property("_always_tooltip") is True


def test_theme_switch_keeps_everything_placed(mounted):
    before = (mounted.buttons.geometry(), mounted.status.geometry(),
              mounted.logo.geometry())
    mounted.apply_theme(not mounted._dark)
    assert (mounted.buttons.geometry(), mounted.status.geometry(),
            mounted.logo.geometry()) == before
    key = mounted.buttons.buttons[SHEET_ACCOUNTS]
    assert key.is_dark == mounted._dark


def test_the_shell_is_on_the_look_line(qapp):
    assert "shell" in tk.look.surfaces()
