"""The toon kit: tokens, fonts, painting, motion and the widgets' states,
sizes and keyboard."""
import os
import re

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
import shiboken6
from PySide6.QtCore import QEvent, QPoint, QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFocusEvent, QFontInfo, QImage, QKeyEvent, QPainter
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QWidget

import utils.motion as app_motion
from utils.widget_text import tooltip_words
from utils import toonkit as tk
from utils.asset_paths import asset_path
from utils.toonkit import tokens as T

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_HANDOFF = os.path.join("docs", "design", "design_handoff_toon_redesign", "tokens.css")
# docs/ is not tracked: in a worktree the handoff sits in the main checkout.
DESIGN = next((p for p in (os.path.join(ROOT, _HANDOFF),
                           os.path.join(ROOT.split(os.sep + ".worktrees" + os.sep)[0], _HANDOFF))
               if os.path.exists(p)), os.path.join(ROOT, _HANDOFF))


@pytest.fixture(autouse=True)
def _kit(qapp, monkeypatch):
    """Animations land at once unless a test asks otherwise; nothing reads
    the developer's desktop for reduced motion."""
    monkeypatch.setattr(app_motion, "_TEST_DURATION_SCALE", 0.0)
    monkeypatch.setattr(app_motion, "is_reduced", lambda: False)
    tk.FocusRing.pointer_used()
    yield


@pytest.fixture(params=[False, True], ids=["light", "dark"])
def dark(request):
    return request.param


def _key(widget, key, text=""):
    for kind in (QEvent.KeyPress, QEvent.KeyRelease):
        QTest.qWait(0)
        widget.event(QKeyEvent(kind, key, Qt.NoModifier, text))


def _press(widget, key):
    """A key press alone, for a key that closes the widget it is sent to."""
    widget.event(QKeyEvent(QEvent.KeyPress, key, Qt.NoModifier))


def _host(qapp, width=600, height=400):
    w = QWidget()
    w.resize(width, height)
    w.show()
    qapp.processEvents()
    return w


def _render(widget) -> QImage:
    return widget.grab().toImage()


def _lay(qapp, widget, width, height=None):
    """Show `widget` at a size inside a host, so its layout has run."""
    host = _host(qapp, width + 40, 900)
    widget.setParent(host)
    if height is None:
        height = tk.row.height_for(widget, width)
    widget.setGeometry(0, 0, width, height)
    widget.show()
    qapp.processEvents()
    widget._test_host = host
    return widget


# ── tokens ──────────────────────────────────────────────────────────────
def test_tokens_are_the_handoff_values():
    light, darkt = tk.tokens(False), tk.tokens(True)
    assert light.sheet.name() == "#0077ff" and darkt.sheet.name() == "#0068e6"
    assert light.lip.name() == "#0054b8" and darkt.lip.name() == "#003f94"
    assert light.paper.name() == "#ffffff" and darkt.paper.name() == "#0f1d36"
    assert (light.kbg.name(), light.kbd.name(), light.ktx.name()) == (
        "#edf5ff", "#b5d2f5", "#0b3d7a")
    assert (darkt.kbg.name(), darkt.kbd.name(), darkt.ktx.name()) == (
        "#1b3360", "#071226", "#d6e6ff")
    assert light.key_hover.name() == "#ffffff" and darkt.key_hover.name() == "#24406f"
    assert light.focus.name() == "#ffcc33"
    assert round(light.scrim.alphaF(), 2) == 0.62 and round(darkt.scrim.alphaF(), 2) == 0.66
    assert T.CATEGORY["features"] == "#ff9500" and T.FEATURE["instant_action"] == "#2ec4c6"
    assert len(T.KEYSET) == 8 and T.keyset(9).name() == QColor(T.KEYSET[0]).name()


@pytest.mark.skipif(not os.path.exists(DESIGN), reason="design handoff not on this checkout")
def test_every_light_colour_of_tokens_css_is_in_the_kit():
    """Each plain hex colour of the handoff's light block exists somewhere in
    the kit's values."""
    css = open(DESIGN, encoding="utf-8").read().split(".dark{")[0]
    wanted = {m.lower() for m in re.findall(r"#[0-9a-fA-F]{6}\b", css)}
    have = {getattr(tk.tokens(False), f).name() for f in tk.Tokens.__dataclass_fields__
            if f != "is_dark"}
    have |= {c.lower() for c in list(T.CATEGORY.values()) + list(T.FEATURE.values())
             + list(T.NAV.values()) + list(T.KEYSET)}
    assert not (wanted - have), sorted(wanted - have)


def test_tokens_module_is_callable_and_cached():
    from utils.toonkit import tokens
    assert tokens(True) is tokens.tokens(True) is tk.tokens(True)
    assert tokens(False).is_dark is False


def test_easings_are_the_exact_beziers():
    assert T.ease_pop().valueForProgress(0.5) > 1.05          # it overshoots
    assert 0.9 < T.ease_out().valueForProgress(0.5) < 1.0     # it does not
    assert T.ease_plate().valueForProgress(0.5) < T.ease_pop().valueForProgress(0.5)
    assert T.ease_slide().valueForProgress(0.5) == pytest.approx(0.78, abs=0.02)
    assert max(T.ease_slide().valueForProgress(i / 20) for i in range(21)) <= 1.0
    for curve in (T.ease_out(), T.ease_pop(), T.ease_plate(), T.ease_css(), T.ease_slide()):
        assert curve.valueForProgress(0.0) == pytest.approx(0.0, abs=1e-6)
        assert curve.valueForProgress(1.0) == pytest.approx(1.0, abs=1e-6)


def test_mixes_match_css_color_mix():
    assert T.switch_edge("#ff9500").name() == "#c77400"      # 78 % accent, 22 % black
    assert T.plate_lip("#0077ff").name() == "#0056b8"        # 72 % plate, 28 % black
    assert T.ink_on("#0077ff").name() == "#ffffff" and T.ink_on("#ffcc33").name() == "#111111"


# ── fonts ───────────────────────────────────────────────────────────────
def test_fonts_are_bundled_and_load(qapp):
    folder = asset_path(tk.fonts.FONT_DIR)
    for name in tk.fonts.files():
        assert os.path.exists(os.path.join(folder, name)), name
    assert os.path.exists(os.path.join(folder, "LICENSE.OFL.txt"))
    assert tk.fonts.missing() == []
    assert QFontInfo(tk.fonts.display(26, 700)).family() == "Toon Fredoka Bold"
    assert QFontInfo(tk.fonts.display(24, 600)).family() == "Toon Fredoka SemiBold"
    assert QFontInfo(tk.fonts.ui(14, 700)).family() == "Toon Inter Bold"
    assert QFontInfo(tk.fonts.ui(12)).family() == "Toon Inter Regular"
    assert QFontInfo(tk.fonts.mono(11)).family() == "Toon Mono Regular"
    assert QFontInfo(tk.fonts.mono(11, 600)).family() in ("Toon Mono Medium", "Toon Mono Bold")


def test_font_sizes_round_half_up():
    assert tk.fonts.px(12.5) == 13 and tk.fonts.px(13.5) == 14 and tk.fonts.px(10.5) == 11
    assert tk.fonts.ui(12.5, 700).pixelSize() == 13


def test_fonts_cover_names_players_type(qapp):
    from PySide6.QtGui import QFontMetrics, QRawFont
    inter = QRawFont(os.path.join(asset_path(tk.fonts.FONT_DIR), "ToonInter-Regular.ttf"), 14)
    mono = QRawFont(os.path.join(asset_path(tk.fonts.FONT_DIR), "ToonMono-Regular.ttf"), 14)
    for ch in "éñüßøŁőžŞ…’–·←↑→↓":
        assert inter.supportsCharacter(ord(ch)), ch
    for ch in "←↑→↓éŁ":
        assert mono.supportsCharacter(ord(ch)), ch
    assert QFontMetrics(tk.fonts.display(15)).horizontalAdvance("Żółć") > 0


def test_every_package_takes_the_assets_folder_whole():
    """The fonts ship because each package copies assets/ as a whole: the
    PyInstaller spec (Windows, macOS, AppImage, deb) and the Flatpak."""
    spec = open(os.path.join(ROOT, "ToonTownMultiTool.spec"), encoding="utf-8").read()
    assert "('assets', 'assets')" in spec
    flatpak = open(os.path.join(ROOT, "flatpak", "io.github.flossbud.ToonTownMultiTool.yml"),
                   encoding="utf-8").read()
    assert re.search(r"cp -r [^\n]*\bassets\b", flatpak)


# ── paint ───────────────────────────────────────────────────────────────
def _canvas(w=120, h=80, dpr=1.0):
    img = QImage(round(w * dpr), round(h * dpr), QImage.Format_ARGB32_Premultiplied)
    img.setDevicePixelRatio(dpr)
    img.fill(QColor("#ffffff"))
    return img


@pytest.mark.parametrize("dpr", [0.8, 1.0, 1.25, 1.5])
def test_a_lip_is_whole_device_pixels_at_every_scale(qapp, dpr):
    """Down the middle of a key: edge, face, edge + lip, each in its exact
    colour with no blended pixel between them."""
    img = _canvas(dpr=dpr)
    t = tk.tokens(False)
    p = QPainter(img)
    tk.paint.slab(p, QRectF(13, 11, 80, 34), 12, t.kbg, edge=t.kbd, border=2, lip=3)
    p.end()
    x = round(53 * dpr)
    column = [img.pixelColor(x, y).name() for y in range(img.height())]
    runs = []
    for name in column:
        if runs and runs[-1][0] == name:
            runs[-1][1] += 1
        else:
            runs.append([name, 1])
    assert [n for n, _k in runs] == ["#ffffff", t.kbd.name(), t.kbg.name(), t.kbd.name(),
                                     "#ffffff"]
    edge_top, lip_and_edge = runs[1][1], runs[3][1]
    assert edge_top == max(1, round(2 * dpr))
    assert lip_and_edge == max(1, round(2 * dpr)) + max(1, round(3 * dpr))


@pytest.mark.parametrize("dpr", [0.8, 1.0, 1.25, 1.5])
def test_a_dashed_rule_is_even_and_unblurred(qapp, dpr):
    img = _canvas(300, 20, dpr)
    t = tk.tokens(False)
    p = QPainter(img)
    tk.paint.dashed_rule(p, 7, 293, 9, t.ln)
    p.end()
    y = round(9 * dpr)
    names = [img.pixelColor(x, y).name() for x in range(img.width())]
    assert set(names) == {"#ffffff", t.ln.name()}
    dashes, run = [], 0
    for name in names + ["#ffffff"]:
        if name == t.ln.name():
            run += 1
        elif run:
            dashes.append(run)
            run = 0
    assert len(set(dashes)) == 1 and dashes[0] == round(6 * dpr)
    assert names[round(7 * dpr)] == t.ln.name() and names[round(293 * dpr) - 1] == t.ln.name()
    rows = [img.pixelColor(round(8 * dpr), yy).name() for yy in range(img.height())]
    assert rows.count(t.ln.name()) == max(1, round(2 * dpr))


@pytest.mark.parametrize("dpr", [0.8, 1.0, 1.25, 1.5, 1.1])
def test_dot_grid_puts_a_dot_in_every_cell(qapp, dpr):
    img = _canvas(100, 60, dpr)
    img.fill(QColor("#0077ff"))
    p = QPainter(img)
    tk.paint.dot_grid(p, QRectF(0, 0, 100, 60), tk.tokens(False).dot)
    p.end()
    plain = QColor("#0077ff").name()
    for cx, cy in ((10, 10), (30, 10), (50, 30), (90, 50)):
        assert img.pixelColor(round(cx * dpr), round(cy * dpr)).name() != plain
    for cx, cy in ((20, 20), (0, 0), (40, 20)):
        assert img.pixelColor(round(cx * dpr), round(cy * dpr)).name() == plain


def test_sticker_has_an_edge_all_round_and_a_drop(qapp):
    head = QImage(60, 60, QImage.Format_ARGB32_Premultiplied)
    head.fill(Qt.transparent)
    p = QPainter(head)
    p.setBrush(QColor("#aa3300"))
    p.setPen(Qt.NoPen)
    p.drawEllipse(10, 10, 40, 40)
    p.end()
    pm, size = tk.paint.sticker_pixmap(head, "#ffffff", QColor(0, 0, 0, 64), 1.0,
                                       crop=(10, 10, 40, 40))
    img = pm.toImage()
    assert size.width() == pytest.approx(100) and size.height() == pytest.approx(100)
    pad = tk.paint.STICKER_PAD
    centre = img.pixelColor(pad + 50, pad + 50)
    assert centre.name() == "#aa3300"
    left_edge = img.pixelColor(pad - 2, pad + 50)
    assert left_edge.name() == "#ffffff" and left_edge.alpha() > 200
    below = img.pixelColor(pad + 50, pad + 100 + 4)
    assert below.alpha() > 0 and below.name() != "#ffffff"


def test_wrapped_text_breaks_and_reports_height(qapp):
    text = tk.paint.Wrapped("Mirrors your clicks to your other toons. " * 3, tk.fonts.ui(12), 1.4)
    one = text.layout(2000)
    narrow = text.layout(180)
    assert one == 17 and narrow > one and narrow % 17 == 0


# ── motion ──────────────────────────────────────────────────────────────
def test_motion_is_instant_when_reduced(qapp, monkeypatch):
    monkeypatch.setattr(app_motion, "_TEST_DURATION_SCALE", 1.0)
    monkeypatch.setattr(app_motion, "is_reduced", lambda: True)
    owner = QWidget()
    seen, done = [], []
    assert tk.motion.pop(owner, "k", 340, seen.append, on_done=lambda: done.append(1)) is None
    assert seen == [1.0] and done == [1]
    frames = tk.motion.Keyframes([(0, dict(x=0.0)), (1, dict(x=22.0))])
    got = []
    assert tk.motion.track(owner, "t", 340, frames, None, got.append) is None
    assert got == [{"x": 22.0}]
    assert not tk.motion.running(owner, "k")


def test_motion_runs_and_replaces_a_run_in_flight(qapp, monkeypatch):
    monkeypatch.setattr(app_motion, "_TEST_DURATION_SCALE", 1.0)
    owner = QWidget()
    first, second = [], []
    a = tk.motion.out(owner, "k", 2000, first.append)
    assert a is not None and first == [0.0] and tk.motion.running(owner, "k")
    b = tk.motion.out(owner, "k", 40, second.append, start=5.0, end=6.0)
    assert b is not a and second[0] == 5.0
    for _ in range(100):                        # 40 ms, with room for a busy machine
        if not tk.motion.running(owner, "k"):
            break
        QTest.qWait(20)
    assert second[-1] == pytest.approx(6.0) and not tk.motion.running(owner, "k")
    assert first == [0.0]                       # the replaced run never moved again


def test_keyframes_interpolate_between_stops():
    f = tk.motion.Keyframes([(0, dict(x=0.0, s=1.0)), (0.45, dict(x=13.0, s=1.28)),
                             (1, dict(x=22.0, s=1.0))])
    assert f.at(0) == {"x": 0.0, "s": 1.0}
    assert f.at(0.45)["x"] == pytest.approx(13.0) and f.at(0.45)["s"] == pytest.approx(1.28)
    assert f.at(1)["x"] == 22.0
    assert 0 < f.at(0.2)["x"] < 13
    late = tk.motion.Keyframes([(0, dict(a=1.0)), (0.5, dict(b=4.0)), (1, dict(a=3.0))])
    assert late.at(0)["b"] == 4.0 and late.at(0.5)["a"] == pytest.approx(2.0)


# ── soft keys ───────────────────────────────────────────────────────────
def test_soft_key_sizes(qapp, dark):
    assert tk.SoftKey("Jump", is_dark=dark).sizeHint().height() == 34 + 3
    assert tk.SoftKey("Jump", size="launcher", is_dark=dark).sizeHint().height() == 30 + 3
    assert tk.SoftKey("Jump", size="popup", is_dark=dark).sizeHint().height() == 40 + 3
    assert tk.SoftKey("Play", "play", "play", is_dark=dark).sizeHint().height() == 50 + 4
    icon = tk.IconKey("pencil", is_dark=dark)
    assert (icon.sizeHint().width(), icon.sizeHint().height()) == (34, 37)
    close = tk.IconKey("x", "paper", width=32, height=30, is_dark=dark)
    assert (close.sizeHint().width(), close.sizeHint().height()) == (32, 33)
    key = tk.SoftKey("Jump", is_dark=dark)
    assert key.lip == 3 and key.face_rect().height() == key.box().height() - 3


def test_soft_key_click_by_mouse_and_keyboard(qapp):
    host = _host(qapp)
    key = tk.SoftKey("Browse", parent=host)
    key.move(20, 20)
    key.resize(key.sizeHint())
    key.show()
    clicks = []
    key.clicked.connect(lambda: clicks.append(1))
    QTest.mouseClick(key, Qt.LeftButton)
    assert clicks == [1]
    QTest.mousePress(key, Qt.LeftButton)
    assert key._pressed
    QTest.mouseRelease(key, Qt.LeftButton, pos=QPoint(500, 300))    # released outside
    assert clicks == [1] and not key._pressed
    _key(key, Qt.Key_Return)
    _key(key, Qt.Key_Space)
    assert clicks == [1, 1, 1]
    key.setEnabled(False)
    QTest.mouseClick(key, Qt.LeftButton)
    assert clicks == [1, 1, 1]
    host.close()


def test_soft_key_escape_is_left_for_the_sheet(qapp):
    key = tk.SoftKey("Browse")
    e = QKeyEvent(QEvent.KeyPress, Qt.Key_Escape, Qt.NoModifier)
    key.keyPressEvent(e)
    assert not e.isAccepted()


def test_soft_key_on_and_pressed_travel(qapp, dark):
    t = tk.tokens(dark)
    key = tk.SoftKey("30 sec", is_dark=dark)
    key.resize(key.sizeHint())
    rest = _render(key)
    assert rest.pixelColor(key.width() // 2, 0).name() == t.kbd.name()       # the edge
    assert rest.pixelColor(4, key.height() // 2).name() == t.kbg.name()
    assert rest.pixelColor(key.width() // 2, key.height() - 1).name() == t.kbd.name()   # lip
    key.set_on(True)
    on = _render(key)
    assert key.is_on() and key.isChecked()
    assert on.pixelColor(key.width() // 2, 0).name() not in (
        t.seld.name(), t.kbd.name())                                         # travelled 2 px
    assert on.pixelColor(key.width() // 2, 2).name() == t.seld.name()
    assert on.pixelColor(4, key.height() // 2).name() == t.sel.name()
    assert on.pixelColor(key.width() // 2, key.height() - 1).name() == t.seld.name()


@pytest.mark.parametrize("tone,face", [("primary", "sel"), ("warn", "warn"),
                                       ("danger", "danger"), ("play", "play")])
def test_soft_key_tones(qapp, tone, face):
    t = tk.tokens(False)
    key = tk.SoftKey("Go", tone, is_dark=False)
    key.resize(key.sizeHint())
    assert _render(key).pixelColor(4, key.height() // 2).name() == getattr(t, face).name()
    with pytest.raises(ValueError):
        tk.SoftKey("Go", "nope")


def test_disabled_play_key_takes_the_off_colours(qapp):
    t = tk.tokens(False)
    key = tk.SoftKey("Select a Toon", "play", "play", is_dark=False)
    key.setEnabled(False)
    key.resize(key.sizeHint())
    assert _render(key).pixelColor(6, key.height() // 2).name() == t.off.name()


def test_checkable_key_toggles(qapp):
    key = tk.SoftKey("Follow")
    key.setCheckable(True)
    seen = []
    key.toggled.connect(seen.append)
    key.click()
    key.click()
    assert seen == [True, False]


def test_bleed_gives_room_and_gives_it_back(qapp):
    host = _host(qapp)
    key = tk.SoftKey("Browse", parent=host)
    key.setGeometry(40, 40, 90, 37)
    key.show()
    before = key.geometry()
    key.bleed(4)
    assert key.geometry() == before.adjusted(-4, -4, 4, 4)
    assert key.box() == QRectF(4, 4, 90, 37)
    key.end_bleed()
    assert key.geometry() == before and key.box() == QRectF(0, 0, 90, 37)
    key.bleed(4)
    key.setGeometry(10, 10, 90, 37)             # a layout placed it meanwhile
    assert key.box() == QRectF(0, 0, 90, 37)
    key.end_bleed()
    assert key.geometry().topLeft() == QPoint(10, 10)
    host.close()


def test_add_key_clicks(qapp):
    key = tk.AddKey("New keyset")
    key.resize(300, 44)
    clicks = []
    key.clicked.connect(lambda: clicks.append(1))
    QTest.mouseClick(key, Qt.LeftButton)
    _key(key, Qt.Key_Return)
    assert clicks == [1, 1] and key.sizeHint().height() == 44


# ── switch and slider ───────────────────────────────────────────────────
def test_switch_size_toggle_and_keyboard(qapp, dark):
    sw = tk.Switch(False, T.CATEGORY["features"], is_dark=dark)
    assert (sw.sizeHint().width(), sw.sizeHint().height()) == (52, 32)
    sw.resize(sw.sizeHint())
    seen = []
    sw.toggled.connect(seen.append)
    QTest.mouseClick(sw, Qt.LeftButton)
    assert sw.isChecked() and seen == [True]
    _key(sw, Qt.Key_Space)
    assert not sw.isChecked() and seen == [True, False]
    sw.setChecked(True)
    assert seen == [True, False, True]
    sw.blockSignals(True)
    sw.setChecked(False)                         # the silent revert the consent uses
    sw.blockSignals(False)
    assert not sw.isChecked() and seen == [True, False, True]


def test_switch_paints_off_and_accent(qapp, dark):
    t = tk.tokens(dark)
    sw = tk.Switch(False, "#b03064", is_dark=dark)
    sw.resize(sw.sizeHint())
    off = _render(sw)
    assert off.pixelColor(40, 15).name() == t.off.name()
    assert off.pixelColor(26, 0).name() == t.offd.name()
    assert off.pixelColor(15, 13).name() == t.knob.name()
    sw.setChecked(True)
    on = _render(sw)
    assert on.pixelColor(12, 15).name() == "#b03064"
    assert on.pixelColor(26, 0).name() == T.switch_edge("#b03064").name()
    assert on.pixelColor(37, 13).name() == t.knob.name()
    assert on.pixelColor(26, 31).name() == T.switch_edge("#b03064").name()   # the 2 px lip


def test_slider_drag_keys_and_signals(qapp):
    s = tk.Slider(50, 20, 100, step=5)
    s.resize(s.sizeHint())
    changed, committed = [], []
    s.value_changed.connect(changed.append)
    s.value_committed.connect(committed.append)
    _key(s, Qt.Key_Right)
    assert s.value() == 55 and changed == [55] and committed == [55]
    _key(s, Qt.Key_Home)
    _key(s, Qt.Key_End)
    assert s.value() == 100 and committed[-2:] == [20, 100]
    _key(s, Qt.Key_Right)                        # already at the end: nothing fires
    assert committed[-1] == 100 and len(committed) == 3
    QTest.mousePress(s, Qt.LeftButton, pos=QPoint(0, 15))
    assert s.value() == 20
    QTest.mouseRelease(s, Qt.LeftButton, pos=QPoint(0, 15))
    assert committed[-1] == 20
    s.setValue(70)                               # silent
    assert s.value() == 70 and changed[-1] == 20


# ── segmented and option picker ─────────────────────────────────────────
def test_segmented_picks_and_sets_silently(qapp, dark):
    host = _host(qapp)
    seg = tk.Segmented(["System", "Light", "Dark"], 0, parent=host, is_dark=dark)
    seg.setGeometry(10, 10, seg.sizeHint().width(), seg.sizeHint().height())
    seg.show()
    seen = []
    seg.index_changed.connect(seen.append)
    seg.setCurrentIndex(2)
    assert seg.currentIndex() == 2 and seen == []
    assert [k.is_on() for k in seg.keys()] == [False, False, True]
    QTest.mouseClick(seg.keys()[1], Qt.LeftButton)
    assert seg.currentIndex() == 1 and seen == [1]
    QTest.mouseClick(seg.keys()[1], Qt.LeftButton)          # already picked
    assert seen == [1]
    assert seg.options() == ["System", "Light", "Dark"]
    host.close()


def test_segmented_wraps_and_knows_when_it_wants_a_line(qapp):
    labels = ["Rapid Fire", "1 sec", "5 sec", "10 sec", "30 sec", "1 min", "3 min", "5 min"]
    seg = tk.Segmented(labels, 4)
    assert seg.prefers_full_row()
    assert not tk.Segmented(["Jump", "Open / Close Book", "Move Forward"]).prefers_full_row()
    one = seg.heightForWidth(2000)
    two = seg.heightForWidth(440)
    assert one == 37 and two == 37 + 34 + 6      # second line: 6 px below the first face
    _lay(qapp, seg, 440, two)
    ys = sorted({k.y() for k in seg.keys()})
    assert ys == [0, 40]
    row = [k for k in seg.keys() if k.y() == 0]
    assert row[1].x() - (row[0].x() + row[0].width()) == 6


def test_option_picker(qapp, dark):
    items = [("focused", "Focused toon only", "Chat affects only the toon you are playing"),
             ("all", "All toons", "Mirror chat to every active toon"),
             ("keyset", "Keyset dynamic", "Mirror to toons on the default keyset"),
             ("per_toon", "Per-toon", "Pick the toons one by one")]
    host = _host(qapp)
    pick = tk.OptionPicker(items, "all", parent=host, is_dark=dark)
    pick.setGeometry(0, 0, 460, pick.heightForWidth(460))
    pick.show()
    seen = []
    pick.value_changed.connect(seen.append)
    assert pick.value() == "all"
    pick.set_value("keyset")
    assert pick.value() == "keyset" and seen == []
    pick.set_value("nonsense")
    assert pick.value() == "keyset"
    QTest.mouseClick(pick.keys()[3], Qt.LeftButton)
    assert pick.value() == "per_toon" and seen == ["per_toon"]
    a, b, c, d = pick.keys()
    assert a.y() == b.y() and a.height() == b.height() and c.y() > a.y()
    assert b.x() - (a.x() + a.width()) == 8
    host.close()


# ── plate and sticker ───────────────────────────────────────────────────
def test_plate_box_and_tones(qapp, dark):
    plate = tk.Plate("Features", is_dark=dark)
    box = plate.box_size()
    assert box.height() == 30 + 3 + 5            # 26 px at line-height 1.15, padding 3 / 5
    assert plate.sizeHint().width() > box.width() and plate.sizeHint().height() > box.height()
    plate.resize(plate.sizeHint())
    o = plate.box_origin()
    img = _render(plate)
    mid = img.pixelColor(o.x() + 4, o.y() + round(box.height() / 2))
    assert mid.name() == tk.tokens(dark).plate.name()
    hero = tk.Plate("Flossbud", 28, tone="hero", is_dark=dark)
    hero.resize(hero.sizeHint())
    ho = hero.box_origin()
    assert _render(hero).pixelColor(ho.x() + 4, ho.y() + 18).name() == \
        tk.tokens(dark).plate_hero.name()
    plate.set_max_width(60)
    assert plate.box_size().width() == 60


def test_sticker_states(qapp, dark):
    st = tk.Sticker(is_dark=dark)
    assert st.is_empty()
    st.set_head(asset_path("toons/t1-head.png"), (138, 0, 235, 341))
    assert not st.is_empty()
    st.resize(st.sizeHint())
    img = _render(st)
    o = st.box_origin()
    assert img.pixelColor(o.x() + 50, o.y() + 60).alpha() == 255
    st.pop_in()
    st.bop()
    from utils.toonkit.plate import HEAD_POP
    assert st._state == pytest.approx(HEAD_POP.end())
    st.set_warning()
    assert not st.is_empty()
    warn = _render(st)
    assert warn.pixelColor(o.x() + 50, o.y() + 70).alpha() == 255


# ── rows ────────────────────────────────────────────────────────────────
def test_row_layout_control_on_the_right(qapp, dark):
    row = tk.Row("Click Sync", "Mirrors your clicks to your other toons. Works when the "
                 "windows have matching proportions.", is_dark=dark)
    sw = tk.Switch(True, is_dark=dark)
    row.set_control(sw)
    _lay(qapp, row, 460)
    assert sw.geometry().right() == 459
    assert row.control_widget is sw
    assert row.height_for(460) < row.height_for(260)         # the text wraps more when narrow
    assert row.label_widget.text() == "Click Sync"
    row.helper_widget.setText("Short.")
    assert row.description() == "Short."
    row.label_widget.setText("Verbose logging")
    assert row.title() == "Verbose logging"


def test_row_gives_long_segments_their_own_line(qapp):
    labels = ["Rapid Fire", "1 sec", "5 sec", "10 sec", "30 sec", "1 min", "3 min", "5 min"]
    wide = tk.Row("Interval", sub=True)
    seg = tk.Segmented(labels, 4)
    wide.set_control(seg)
    _lay(qapp, wide, 440)
    assert seg.x() == 0 and seg.width() == 440 and seg.y() > 17
    short = tk.Row("Action", sub=True)
    seg2 = tk.Segmented(["Jump", "Open / Close Book", "Move Forward"])
    short.set_control(seg2)
    _lay(qapp, short, 460)
    assert seg2.geometry().right() == 459 and seg2.y() < 17


def test_row_disabled_dims_to_42_percent_and_stops_input(qapp):
    row = tk.Row("Action", sub=True)
    seg = tk.Segmented(["Jump", "Book"])
    row.set_control(seg)
    row.set_row_disabled(True)
    assert row.is_row_disabled() and not seg.isEnabled()
    assert row.fade() == pytest.approx(T.DIM) and seg.keys()[0].fade() == pytest.approx(T.DIM)
    row.set_row_disabled(False)
    assert seg.isEnabled() and seg.keys()[0].fade() == 1.0


def test_dim_and_fade_multiply(qapp):
    row = tk.Row("Action")
    row.set_dim(0.42)
    row.set_fade(0.5)
    assert row.fade() == pytest.approx(0.21)
    row.set_fade(1.0)
    assert row.fade() == pytest.approx(0.42)


def test_row_stack_stacks_and_follows_visibility(qapp):
    host = _host(qapp)
    stack = tk.RowStack(parent=host)
    a, b = tk.Row("One", "First."), tk.Row("Two", "Second.")
    stack.add(a)
    stack.add(b)
    stack.setGeometry(0, 0, 400, 300)
    stack.show()
    qapp.processEvents()
    assert a.y() == 0 and b.y() == a.height() and a.width() == 400
    full = stack.height_for(400)
    b.hide()
    qapp.processEvents()
    assert stack.height_for(400) == full - b.height_for(400)
    assert stack.minimumHeight() == stack.height_for(400)
    host.close()


def test_sub_rows_indent(qapp):
    sub = tk.SubRows()
    r = tk.Row("Action", sub=True)
    sub.add(r)
    _lay(qapp, sub, 400)
    assert r.x() == 8 + 3 + 14 and r.width() == 400 - 25
    sub.set_off(True, animate=False)
    assert r.is_row_disabled()


# ── page, tabs, sheet ───────────────────────────────────────────────────
def _settings_frame(dark):
    frame = tk.SheetFrame("Settings", is_dark=dark)
    keys = [("features", "Features"), ("strips", "Float strips"), ("logs", "Logs")]
    frame.set_tabs([tk.Tab(k, label, T.CATEGORY[k], small=k == "logs", gap_before=k == "logs")
                    for k, label in keys])
    for k, label in keys:
        page = tk.Page(label, "About " + label, is_dark=dark)
        row = tk.Row("A row", "With a switch.", is_dark=dark)
        row.set_control(tk.Switch(False, is_dark=dark))
        page.add(row)
        frame.add_page(k, page)
    return frame


def test_page_paper_and_lip(qapp, dark):
    t = tk.tokens(dark)
    page = tk.Page("Features", "Extras that run while you play.", is_dark=dark)
    page.resize(504, 400)
    img = _render(page)
    assert img.pixelColor(250, 200).name() == t.paper.name()
    assert img.pixelColor(250, 399).name() == t.lip.name()          # the 6 px lip
    assert img.pixelColor(250, 393).name() == t.paper.name()
    assert img.pixelColor(1, 1).name() != t.paper.name()            # rounded corner
    assert page.radius() == (8, 24, 24, 24)
    assert tk.Page("x", tabbed=False).radius() == 24


def test_tab_column_sizes_and_selection(qapp):
    tabs = tk.TabColumn([tk.Tab("a", "Features", "#ff9500"), tk.Tab("b", "Sites", "#b03064"),
                         tk.Tab("c", "Logs", "#8749E0", small=True, gap_before=True)])
    tabs.resize(128, 300)
    a, b, c = (tabs.key_widget(k) for k in "abc")
    assert tabs.current() == "a" and a.is_on() and not b.is_on()
    assert a.shape_rect().width() == 128 and b.shape_rect().width() == 114
    assert (a.height(), c.height()) == (42, 36)
    assert a.y() == 20 and b.y() == 20 + 42 + 6 and c.y() == b.y() + 42 + 6 + 14
    seen = []
    tabs.changed.connect(seen.append)
    tabs.set_current("b")
    assert seen == [] and tabs.current() == "b"
    QTest.mouseClick(c, Qt.LeftButton)
    assert seen == ["c"] and c.is_on() and not b.is_on()
    _key(a, Qt.Key_Return)
    assert seen == ["c", "a"]


def test_sheet_frame_switches_pages_and_joins_the_tab(qapp, dark):
    frame = _settings_frame(dark)
    frame.resize(664, 748 + 8)
    seen = []
    frame.page_changed.connect(seen.append)
    assert frame.current() == "features" and frame.page().isVisibleTo(frame)
    QTest.mouseClick(frame.tabs.key_widget("strips"), Qt.LeftButton)
    assert frame.current() == "strips" and seen == ["strips"]
    assert frame.page("features").isHidden() and not frame.page("strips").isHidden()
    frame.show_page("logs")
    assert frame.tabs.current() == "logs" and seen == ["strips"]    # silent
    page = frame.page_rect()
    assert page.x() == 16 + 128 and page.y() == 54
    assert frame.tabs.geometry().right() + 1 == page.x()            # the tab meets the page
    assert page.right() + 1 == 664 - 16


def test_sheet_host_geometry_open_close_and_escape(qapp, dark):
    win = _host(qapp, 852, 830)
    opener = tk.SoftKey("Settings", "paper", "nav", parent=win)
    opener.move(16, 62)
    opener.show()
    win.activateWindow()
    opener.setFocus()
    host = tk.SheetHost(win, is_dark=dark)
    frame = _settings_frame(dark)
    opened, closed, finished = [], [], []
    host.opened.connect(opened.append)
    host.closed.connect(closed.append)
    host.finished.connect(lambda: finished.append(1))
    host.open(frame, opener=opener)
    qapp.processEvents()
    assert host.is_open() and host.current() is frame and opened == [frame]
    assert host.geometry() == win.rect()
    r = frame.geometry()
    assert (r.width(), r.height()) == (664, 830 - 82 + 8)
    assert r.x() == (852 - 664) // 2 and r.y() == 41
    img = _render(win)
    scrimmed = img.pixelColor(20, 400)
    assert scrimmed.name() != "#000000" and scrimmed.blue() > scrimmed.red()
    _key(host, Qt.Key_Escape)
    assert not host.is_open() and closed == [frame] and finished == [1]
    assert host.isHidden()
    assert host.close() is False
    win.close()


def test_sheet_host_returns_focus_and_keeps_tab_inside(qapp):
    win = _host(qapp, 852, 830)
    opener = tk.SoftKey("Settings", "paper", "nav", parent=win)
    other = tk.SoftKey("Accounts", "paper", "nav", parent=win)
    opener.move(16, 62)
    other.move(140, 62)
    opener.show()
    other.show()
    win.activateWindow()
    qapp.processEvents()
    opener.setFocus()
    if qapp.focusWidget() is not opener:
        pytest.skip("this platform gives no keyboard focus to a test window")
    host = tk.SheetHost(win)
    frame = _settings_frame(False)
    host.open(frame)
    assert qapp.focusWidget() is frame.close_key
    seen = set()
    for _ in range(12):
        host.focusNextPrevChild(True)
        w = qapp.focusWidget()
        assert frame.isAncestorOf(w), w
        seen.add(w)
    assert len(seen) >= 4 and other not in seen
    host.close()
    assert qapp.focusWidget() is opener
    win.close()


# A popup card is above every sheet: the app can open a sheet by itself
# (What's new, an update, a sign-in's account) while a question is up.

def _question_and_sheets(qapp, popups_first):
    win = _host(qapp, 852, 830)
    # First in the focus chain: where Qt itself puts a focus whose widget
    # went, so no test passes on that fallback landing on the opener.
    other = tk.SoftKey("Keysets", "paper", "nav", parent=win)
    other.move(140, 62)
    other.show()
    opener = tk.SoftKey("Settings", "paper", "nav", parent=win)
    opener.move(16, 62)
    opener.show()
    win.activateWindow()
    qapp.processEvents()
    opener.setFocus()
    if qapp.focusWidget() is not opener:
        pytest.skip("this platform gives no keyboard focus to a test window")
    if popups_first:                 # built first: below the sheet host until a sheet opens
        popups = tk.PopupHost(win, is_dark=False)
        sheets = tk.SheetHost(win)
    else:
        sheets = tk.SheetHost(win)
        popups = tk.PopupHost(win, is_dark=False)
    card = tk.PopupCard("Question", "Words", [tk.PopupKey("Cancel", ""),
                                               tk.PopupKey("OK", "ok", "primary", default=True)])
    return win, opener, sheets, popups, card


def _on_top(win, widget):
    hit = win.childAt(widget.mapTo(win, widget.rect().center()))
    return hit is widget or widget.isAncestorOf(hit)


def _escape_to_focus(qapp):
    """Esc to the focused widget as the keyboard sends it: through the
    application, so a key that ignores it passes it to its parents."""
    for kind in (QEvent.KeyPress, QEvent.KeyRelease):
        qapp.sendEvent(qapp.focusWidget(), QKeyEvent(kind, Qt.Key_Escape, Qt.NoModifier))
    qapp.processEvents()


@pytest.mark.parametrize("popups_first", [False, True])
def test_a_sheet_opened_under_an_open_card_stays_under_it(qapp, popups_first):
    win, opener, sheets, popups, card = _question_and_sheets(qapp, popups_first)
    answers = []
    assert popups.open(card, answers.append)
    qapp.processEvents()
    ok = card.key("ok")
    assert qapp.focusWidget() is ok
    frame = _settings_frame(False)
    sheets.open(frame)                                   # the app, by itself
    qapp.processEvents()
    assert sheets.is_open() and popups.is_open()
    assert _on_top(win, ok) and not _on_top(win, frame.close_key)
    assert qapp.focusWidget() is ok                      # the keyboard stays with the card
    _escape_to_focus(qapp)
    assert answers == [""] and sheets.is_open()          # Esc answered the card, not the sheet
    assert qapp.focusWidget() is frame.close_key         # then the sheet has the keyboard
    _escape_to_focus(qapp)
    assert not sheets.is_open() and qapp.focusWidget() is opener
    win.close()


@pytest.mark.parametrize("popups_first", [False, True])
def test_a_card_opened_over_a_sheet_is_on_top(qapp, popups_first):
    win, opener, sheets, popups, card = _question_and_sheets(qapp, popups_first)
    frame = _settings_frame(False)
    sheets.open(frame, opener=opener)
    qapp.processEvents()
    assert qapp.focusWidget() is frame.close_key
    answers = []
    assert popups.open(card, answers.append)
    qapp.processEvents()
    assert _on_top(win, card.key("ok")) and qapp.focusWidget() is card.key("ok")
    card.key("ok").click()
    assert answers == ["ok"] and qapp.focusWidget() is frame.close_key
    win.close()


def test_a_sheet_closing_under_an_open_card_does_not_answer_it(qapp):
    win, opener, sheets, popups, card = _question_and_sheets(qapp, False)
    frame = _settings_frame(False)
    sheets.open(frame, opener=opener)
    answers = []
    assert popups.open(card, answers.append)
    qapp.processEvents()
    ok = card.key("ok")
    assert popups.focus_after() is frame.close_key
    sheets.close()                                       # the app closes it under the card
    qapp.processEvents()
    assert not sheets.is_open()
    assert answers == [] and popups.is_open()            # nothing answered the card
    assert qapp.focusWidget() is ok and _on_top(win, ok)
    assert popups.focus_after() is opener                # not a key of the gone sheet
    ok.click()
    assert answers == ["ok"] and qapp.focusWidget() is opener
    win.close()


def test_scrim_click_closes(qapp):
    win = _host(qapp, 852, 830)
    host = tk.SheetHost(win)
    host.open(_settings_frame(False))
    QTest.mouseClick(host.scrim, Qt.LeftButton, pos=QPoint(10, 10))
    assert not host.is_open()
    win.close()


def test_theme_reaches_everything_in_a_frame(qapp):
    frame = _settings_frame(False)
    frame.apply_theme(True)
    kids = frame.findChildren(tk.ToonWidget)
    assert kids and all(k.is_dark for k in kids)
    assert frame.t is tk.tokens(True)


def test_children_inherit_the_theme_of_their_parent(qapp):
    page = tk.Page("x", is_dark=True)
    assert tk.SoftKey("k", parent=page).is_dark is True
    assert tk.Row("r", parent=tk.Page("y", is_dark=False)).is_dark is False


# ── focus ring ──────────────────────────────────────────────────────────
def test_focus_ring_for_keyboard_focus_only(qapp):
    win = _host(qapp)
    a = tk.SoftKey("One", parent=win)
    b = tk.SoftKey("Two", parent=win)
    a.setGeometry(20, 20, 80, 37)
    b.setGeometry(120, 20, 80, 37)
    a.show()
    b.show()
    win.activateWindow()
    qapp.processEvents()
    a.setFocus(Qt.MouseFocusReason)
    if qapp.focusWidget() is not a:
        pytest.skip("this platform gives no keyboard focus to a test window")
    assert not tk.FocusRing.showing_for(a)
    b.setFocus(Qt.TabFocusReason)
    assert tk.FocusRing.showing_for(b)
    ring = next(r for r in tk.FocusRing._rings.values() if r._target is b)
    assert ring.geometry().contains(b.geometry().adjusted(0, 0, 0, -3))
    assert ring.geometry().left() == 120 - 5
    QTest.mousePress(b, Qt.LeftButton)
    assert not tk.FocusRing.showing_for(b)
    win.close()


# ── toast and stamp ─────────────────────────────────────────────────────
def test_toast_sits_at_the_bottom_centre(qapp, dark):
    win = _host(qapp, 852, 830)
    toast = tk.Toast.show_in(win, "Hover hints are off.", is_dark=dark)
    assert toast.isVisible() and toast.text() == "Hover hints are off."
    assert tk.Toast.show_in(win, "Again.") is toast
    pill = toast._pill().translated(QPointF(toast.pos()))
    assert abs(pill.center().x() - 426) <= 1
    assert round(830 - pill.bottom()) == 26
    toast.dismiss()
    assert toast.isHidden()
    win.close()


def test_a_cleared_toast_is_gone_at_once_with_motion_on(qapp, monkeypatch):
    monkeypatch.setattr(app_motion, "_TEST_DURATION_SCALE", 1.0)
    monkeypatch.setattr(app_motion, "is_reduced", lambda: False)
    win = _host(qapp, 852, 830)
    toast = tk.Toast.show_in(win, "An account without a username was not added.")
    assert toast.isVisible()
    toast.clear()
    assert toast.isHidden() and not tk.motion.running(toast, "fade")
    QTest.qWait(tk.T.MS_TOAST + 50)
    assert toast.isHidden()                         # nothing brings it back
    win.close()


def test_look_stamp(qapp, monkeypatch):
    monkeypatch.setattr(tk.look, "_surfaces", [])
    assert tk.look.stamp(False) == "[Look] toon fonts=ok theme=light motion=on surfaces=none"
    tk.look.register("settings")
    tk.look.register("settings")
    tk.look.register("keysets")
    monkeypatch.setattr(app_motion, "is_reduced", lambda: True)
    assert tk.look.stamp(True) == (
        "[Look] toon fonts=ok theme=dark motion=reduced surfaces=settings,keysets")
    monkeypatch.setattr(tk.fonts, "_missing", ["ToonInter-Bold.ttf"])
    assert "fonts=missing:ToonInter-Bold.ttf" in tk.look.stamp(True)


def test_icons_all_draw(qapp):
    img = QImage(24, 24, QImage.Format_ARGB32_Premultiplied)
    for name in tk.icons.names():
        img.fill(Qt.transparent)
        p = QPainter(img)
        tk.icons.paint(p, name, QRectF(0, 0, 24, 24), "#0b3d7a")
        p.end()
        assert any(img.pixelColor(x, y).alpha() for x in range(24) for y in range(24)), name


def test_a_real_start_prints_the_look_line_once(tmp_path):
    """The running-code proof a live check begins with: `main.py --self-check`
    in a fresh interpreter prints one [Look] line, with the fonts loaded."""
    import subprocess
    import sys
    (tmp_path / "home").mkdir()
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", TTMT_NO_VENV_REEXEC="1",
               TTMT_CONFIG_DIR=str(tmp_path / "config"), HOME=str(tmp_path / "home"))
    env.pop("TTMT_GRANDSTAND", None)
    env.pop("TTMT_NEXT_UI", None)
    proc = subprocess.run([sys.executable, "main.py", "--self-check"], cwd=ROOT, env=env,
                          capture_output=True, text=True, timeout=120)
    out = proc.stdout + proc.stderr
    assert proc.returncode == 0, out[-2000:]
    lines = [line for line in out.splitlines() if line.startswith("[Look] ")]
    assert len(lines) == 1, out[-2000:]
    assert re.fullmatch(r"\[Look\] toon fonts=ok theme=(light|dark) motion=(on|reduced) "
                        r"surfaces=[a-z_,]+", lines[0]), lines[0]


# ── added with the Settings sheet ───────────────────────────────────────
def test_a_faded_key_is_dimmed_as_one_piece(qapp):
    """42 % of a key means 42 % of the finished key, as CSS opacity does:
    the face must not show its own lip through."""
    t = tk.tokens(False)
    host = _host(qapp, 200, 100)
    host.setStyleSheet("background: #ffffff;")
    key = tk.SoftKey("Jump", parent=host, is_dark=False)
    key.set_on(True)
    key.setGeometry(20, 20, 140, 37)
    key.show()
    key.set_dim(T.DIM)
    qapp.processEvents()
    got = host.grab().toImage().pixelColor(40, 38)       # the face, left of the word
    want = T.mix("#ffffff", t.sel, T.DIM)
    assert abs(got.red() - want.red()) <= 2 and abs(got.green() - want.green()) <= 2
    assert abs(got.blue() - want.blue()) <= 2
    host.close()


@pytest.mark.parametrize("dpr", [1.0, 1.25, 1.5])
def test_a_faded_piece_keeps_its_device_pixels(qapp, dpr):
    """The layer a faded widget paints into sits on the device grid: its
    edges are the same whole pixels as the unfaded widget's."""
    t = tk.tokens(False)

    def column(fade):
        img = _canvas(200, 60, dpr)
        key = tk.SoftKey("Rapid Fire", is_dark=False)
        key.resize(160, 37)
        key.set_fade(fade)
        p = QPainter(img)
        key.render(p, QPoint(13, 11))
        p.end()
        x = round((13 + 20) * dpr)                  # past the corner, left of the word
        return [img.pixelColor(x, y).name() for y in range(img.height())]

    solid, faded = column(1.0), column(0.5)
    edge = t.kbd.name()
    assert [i for i, c in enumerate(solid) if c != "#ffffff"] == \
        [i for i, c in enumerate(faded) if c != "#ffffff"]
    assert solid.count(edge) > 0
    assert len(set(faded)) == len(set(solid))       # each colour dimmed once: no blends


def test_a_busy_play_key_keeps_its_face_when_disabled(qapp):
    t = tk.tokens(False)
    key = tk.SoftKey("Launching", "play", "play", is_dark=False)   # not the app's palette
    key.setEnabled(False)
    assert key._palette() == dict(face=t.off, edge=t.offd, ink=t.tx2, lip=t.offd, hover=t.off)
    key.set_busy(True)
    assert key._palette() == dict(face=t.play_busy, edge=t.offd, ink=t.tx2, lip=t.offd,
                                  hover=t.play_busy)
    key.setEnabled(True)
    assert key._palette()["face"] == t.play_busy and key._palette()["edge"] == t.play_edge


def test_drop_key_answers_like_a_combo_box(qapp):
    key = tk.DropKey(180)
    assert (key.sizeHint().width(), key.sizeHint().height()) == (180, 37)
    seen = []
    key.currentIndexChanged.connect(seen.append)
    key.blockSignals(True)
    key.addItem("(none)", None)
    key.addItem("Flossbud (TTR)", "a")
    key.addItem("Second (CC)", "b")
    key.setCurrentIndex(key.findData("b"))
    key.blockSignals(False)
    assert seen == [] and key.count() == 3
    assert key.currentData() == "b" and key.currentText() == "Second (CC)" == key.text()
    assert key.findData("zzz") == -1 and key.findData(None) == 0
    key.setCurrentIndex(1)
    key.setCurrentIndex(1)
    key.setCurrentIndex(9)
    assert seen == [1] and key.currentData() == "a"
    menu = key.menu()
    assert isinstance(menu, tk.KeyMenu)
    assert menu.items() == ["(none)", "Flossbud (TTR)", "Second (CC)"]
    assert menu.current() == 1 == menu.highlighted()
    assert menu.width() >= key.width()
    menu.pick(2)
    assert seen == [1, 2] and key.text() == "Second (CC)"
    _key(key, Qt.Key_Up)
    assert key.currentIndex() == 1
    key.clear()
    assert key.count() == 0 and key.currentIndex() == -1 and key.text() == ""
    key.setFixedWidth(120)
    assert key.sizeHint().width() == 120


def test_page_body_fills_the_page_under_the_header(qapp):
    host = _host(qapp, 560, 700)
    page = tk.Page("Logs", "What the app has been doing.", parent=host, is_dark=False)
    page.setGeometry(0, 0, 504, 600)
    page.show()
    body = QWidget()
    page.set_body(body)
    qapp.processEvents()
    assert page.body() is body and body.parent() is page
    assert not page.scroll_area().isVisible()
    assert body.x() == 22 and body.width() == 504 - 44
    assert body.y() >= 96 and body.geometry().bottom() <= 600 - 6 - 16
    page.set_body(None)
    assert page.scroll_area().isVisible()
    host.close()


def test_sheet_host_close_can_leave_the_focus_where_it_is(qapp):
    win = _host(qapp, 852, 830)
    opener = tk.SoftKey("Settings", "paper", "nav", parent=win)
    other = tk.SoftKey("Keysets", "paper", "nav", parent=win)
    opener.move(16, 62)
    other.move(140, 62)
    opener.show()
    other.show()
    win.activateWindow()
    qapp.processEvents()
    opener.setFocus()
    if qapp.focusWidget() is not opener:
        pytest.skip("this platform gives no keyboard focus to a test window")
    host = tk.SheetHost(win)
    host.open(_settings_frame(False))
    host.close(restore_focus=False)
    other.setFocus()
    assert not host.is_open() and qapp.focusWidget() is other
    win.close()


def test_art_trims_to_the_drawing_and_serves_stock(qapp):
    img = QImage(64, 64, QImage.Format_ARGB32_Premultiplied)
    img.fill(Qt.transparent)
    p = QPainter(img)
    p.fillRect(10, 20, 30, 25, QColor("#aa3300"))
    p.end()
    assert tk.art.trim(img) == (10, 20, 30, 25)
    empty = QImage(8, 8, QImage.Format_ARGB32_Premultiplied)
    empty.fill(Qt.transparent)
    assert tk.art.trim(empty) is None
    for i in range(4):
        image, crop = tk.art.stock_head(i)
        assert not image.isNull() and image.width() == 512
        x, y, w, h = crop
        assert x + w <= 512 and y + h <= 512
    assert tk.art.stock_head(5)[1] == tk.art.stock_head(1)[1]


def test_sub_rows_tuck_two_pixels_under_their_parent(qapp):
    stack = tk.RowStack(is_dark=False)
    top = tk.Row("Keep-Alive", "Presses a key.", is_dark=False)
    sub = tk.SubRows(is_dark=False)
    sub.add(tk.Row("Action", sub=True, is_dark=False))
    stack.add(top)
    stack.add(sub)
    host = _lay(qapp, stack, 460)
    assert sub.y() == top.geometry().bottom() + 1 - 2
    assert stack.height_for(460) == top.height() + sub.height() - 2
    lone = tk.RowStack(is_dark=False)
    lone.add(tk.SubRows(is_dark=False))
    assert lone.items()[0].y() == 0                  # nothing above: nothing to tuck under
    host.close()


@pytest.mark.parametrize("vertical", [True, False])
def test_add_key_with_no_label_centres_its_plus(qapp, vertical):
    """The launcher's add tile is a dashed key with only a plus: the plus is
    in the middle, with no room kept for a label."""
    key = tk.AddKey("", radius=20, vertical=vertical, is_dark=False)
    key.setFixedSize(60, 150) if vertical else key.setFixedSize(200, 44)
    img = key.grab().toImage()
    ink = tk.tokens(False).ktx
    w, h = img.width(), img.height()
    xs, ys = [], []
    for y in range(8, h - 8):                      # inside the dashed outline
        for x in range(8, w - 8):
            c = img.pixelColor(x, y)
            if abs(c.red() - ink.red()) + abs(c.green() - ink.green()) \
                    + abs(c.blue() - ink.blue()) < 60:
                xs.append(x)
                ys.append(y)
    assert xs, "no plus painted"
    assert abs((min(xs) + max(xs)) / 2.0 - (w - 1) / 2.0) <= 1.0
    assert abs((min(ys) + max(ys)) / 2.0 - (h - 1) / 2.0) <= 1.0
    assert max(xs) - min(xs) <= 20 and max(ys) - min(ys) <= 20
    if not vertical:
        assert tk.AddKey("").sizeHint().width() == 43


# ── A2: field, tag key, emblem, key menu, rows with paths and many keys ──
def test_field_is_a_34_px_line_edit_in_the_theme(qapp, dark):
    t = tk.tokens(dark)
    field = tk.Field("Filter…", mono=True, is_dark=dark)
    assert field.height() == 34 and field.placeholderText() == "Filter…"
    assert field.accessibleName() == "Filter"
    assert T.css(t.field) in field.styleSheet() and T.css(t.field_focus) in field.styleSheet()
    assert field.font().family() == tk.fonts.mono(12, 400).family()
    field.apply_theme(not dark)
    assert field.is_dark is (not dark)
    assert T.css(tk.tokens(not dark).field) in field.styleSheet()
    seen = []
    field.textChanged.connect(seen.append)
    QTest.keyClicks(field, "api")
    assert seen[-1] == "api"


def test_tag_key_toggles_and_paints_its_dot(qapp):
    host = _host(qapp)
    key = tk.TagKey("[Input]", "#6ba8f0", label="Input", parent=host)
    key.move(10, 10)
    key.resize(key.sizeHint())
    key.show()
    assert key.text() == "[Input]" and key.label() == "Input"
    assert key.sizeHint().height() == 24 + 2 and key.lip == 2
    seen = []
    key.toggled.connect(seen.append)
    QTest.mouseClick(key, Qt.LeftButton)
    assert seen == [True] and key.isChecked()
    _key(key, Qt.Key_Space)
    assert seen == [True, False] and not key.isChecked()
    img = _render(key)
    dots = [img.pixelColor(x, 12).name() for x in range(6, 16)]
    assert "#6ba8f0" in dots
    host.close()


def test_emblem_is_a_ringed_circle_that_can_go_grey(qapp):
    src = QImage(64, 64, QImage.Format_ARGB32_Premultiplied)
    src.fill(QColor("#ff0000"))
    emblem = tk.Emblem(src, is_dark=False)
    assert (emblem.sizeHint().width(), emblem.sizeHint().height()) == (42, 42)
    emblem.resize(emblem.sizeHint())
    img = _render(emblem)
    assert img.pixelColor(21, 21).name() == "#ff0000"
    assert img.pixelColor(21, 1).name() == tk.tokens(False).kbd.name()      # the 2 px ring
    assert img.pixelColor(0, 0).name() not in ("#ff0000", tk.tokens(False).kbd.name())
    emblem.set_grey(True)
    c = _render(emblem).pixelColor(21, 21)
    assert emblem.is_grey() and c.red() == c.green() == c.blue() and c.red() < 255
    grey = tk.emblem.greyed(src)
    assert grey.pixelColor(5, 5).alpha() == 255


def test_key_menu_picks_by_mouse_and_keyboard(qapp):
    menu = tk.KeyMenu(["(none)", "Flossbud (TTR)", "Second (CC)"], current=1, min_width=180)
    assert menu.width() >= 180 and menu.highlighted() == 1
    assert menu.windowFlags() & Qt.Popup
    picked, closed = [], []
    menu.picked.connect(picked.append)
    menu.closed.connect(lambda: closed.append(1))
    menu.show()
    _key(menu, Qt.Key_Down)
    assert menu.highlighted() == 2
    _key(menu, Qt.Key_Down)
    assert menu.highlighted() == 2                            # stops at the end
    _key(menu, Qt.Key_Home)
    _press(menu, Qt.Key_Return)                               # it closes, and is gone
    assert picked == [0] and closed == [1]

    menu = tk.KeyMenu(["a", "b", "c"], current=0)
    menu.picked.connect(picked.append)
    menu.show()
    QTest.mouseMove(menu, menu.item_rect(2).center().toPoint())
    QTest.mouseClick(menu, Qt.LeftButton, pos=menu.item_rect(2).center().toPoint())
    assert picked == [0, 2]
    menu = tk.KeyMenu(["a", "b"], current=1)
    menu.picked.connect(picked.append)
    menu.show()
    _press(menu, Qt.Key_Escape)
    assert picked == [0, 2]                                   # Esc picks nothing


def test_key_menu_scrolls_a_long_list_to_the_picked_item(qapp):
    items = [f"Toon {i}" for i in range(25)]
    menu = tk.KeyMenu(items, current=20)
    shown = tk.KeyMenu.MAX_ITEMS
    assert menu.height() == shown * tk.KeyMenu.ITEM_H + 2 * (tk.KeyMenu.PAD + 2) + tk.KeyMenu.LIP
    assert 0 <= menu.item_rect(20).y() < menu.height() - tk.KeyMenu.ITEM_H
    menu.show()
    _key(menu, Qt.Key_Home)
    assert menu.highlighted() == 0 and menu.item_rect(0).y() == tk.KeyMenu.PAD + 2
    _key(menu, Qt.Key_End)
    assert menu.highlighted() == 24 and menu.item_rect(24).bottom() <= menu.height()
    menu.close()


def test_drop_key_opens_the_kit_menu_under_itself(qapp):
    host = _host(qapp)
    key = tk.DropKey(180, parent=host)
    key.move(20, 20)
    key.resize(key.sizeHint())
    key.show()
    assert key.open_menu() is None                            # nothing to pick
    key.addItem("(none)", None)
    key.addItem("Flossbud (TTR)", "a")
    seen = []
    key.currentIndexChanged.connect(seen.append)
    QTest.mouseClick(key, Qt.LeftButton)
    menu = next(w for w in qapp.topLevelWidgets() if isinstance(w, tk.KeyMenu) and w.isVisible())
    assert menu.items() == ["(none)", "Flossbud (TTR)"] and menu.is_dark is key.is_dark
    assert menu.y() >= key.mapToGlobal(QPoint(0, key.height())).y()
    menu.pick(1)
    assert seen == [1] and key.currentData() == "a" and not menu.isVisible()
    host.close()


def test_row_boxed_description_breaks_a_path_anywhere(qapp):
    row = tk.Row("Install folder")
    path = "~/.var/app/com.toontownrewritten.Launcher/data/ToontownRewritten"
    row.set_description(path, "path_ink", mono=True, boxed=True)
    plain = tk.Row("Install folder", path)
    _lay(qapp, row, 220)
    _lay(qapp, plain, 220)
    assert row.height() > plain.height() - 20
    assert row.height_for(220) > row.height_for(460)          # it wraps, though one word
    img = _render(row)
    t = tk.tokens(row.is_dark)
    assert img.pixelColor(3, row.height() - 16).name() == t.kbg.name()      # the soft box
    row.helper_widget.setText("/opt/ttr")                     # the builders push a new path
    assert row.description() == "/opt/ttr" and row._desc_boxed and row._desc_tone == "path_ink"


def test_row_helper_filter_restyles_what_the_builders_push(qapp):
    row = tk.Row("Version")
    row.set_helper_filter(lambda text: (text.upper(), "ok_text", True))
    row.helper_widget.setText("v1")
    assert row.description() == "V1" and row._desc_tone == "ok_text"
    plain = tk.Row("Compatibility runtime", None)
    plain.helper_widget.setText(" ")
    assert plain.description() == ""


def test_row_keys_go_under_a_title_they_would_cut(qapp):
    row = tk.Row("External CC log directory (advanced)", "Leave blank for auto-detection.")
    keys = [tk.SoftKey(text, display=True) for text in ("Browse", "Clear", "Detect")]
    for key in keys:
        row.add_control(key)
    assert row.controls() == keys
    _lay(qapp, row, 460)
    assert keys[0].x() == 0 and len({k.y() for k in keys}) == 1 and keys[0].y() > 40
    assert keys[1].x() == keys[0].geometry().right() + 1 + 8
    assert row.height() == row.height_for(460) >= keys[0].geometry().bottom() + 1
    wide = tk.Row("Install folder")
    two = [tk.SoftKey("Browse", display=True), tk.SoftKey("Auto-detect", display=True)]
    for key in two:
        wide.add_control(key)
    _lay(qapp, wide, 460)
    assert two[1].geometry().right() == 459 and two[0].y() == two[1].y() < 20    # beside it


def test_row_gives_a_hidden_keys_room_back(qapp):
    row = tk.Row("Compatibility runtime", "Proton 9 · default")
    change = tk.SoftKey("Change...", display=True)
    row.set_control(change)
    _lay(qapp, row, 460)
    with_key = row._text_width(460)
    change.hide()
    qapp.processEvents()
    assert row._text_width(460) > with_key
    change.show()
    qapp.processEvents()
    assert row._text_width(460) == with_key and change.geometry().right() == 459


def test_wrapped_centres_its_lines(qapp):
    text = tk.paint.Wrapped("A multitoon controller for Toontown Rewritten", tk.fonts.ui(13, 400),
                            1.5, center=True)
    assert text.layout(400) == 20 and text.layout(150) > 20
    img = _canvas(420, 60)
    p = QPainter(img)
    text.layout(400)
    text.draw(p, 10, 10, "#000000")
    p.end()
    dark_px = [x for x in range(420) if img.pixelColor(x, 20).lightness() < 128]
    assert abs((dark_px[0] - 10) - (410 - dark_px[-1])) <= 6  # equal margins either side


def test_the_jump_key_floats_in_blue_with_its_own_edge(qapp, dark):
    t = tk.tokens(dark)
    key = tk.SoftKey("3 new lines", "jump", "jump", icon="arrow_down", is_dark=dark)
    assert key.sizeHint().height() == 28 + 3
    c = key._palette()
    assert (c["face"], c["edge"], c["lip"]) == (t.sel, t.jump_edge, t.jump_lip)
    assert t.jump_edge.name() == ("#4468a8" if dark else "#ffffff")


def test_a_closing_sheet_fades_as_one_picture(qapp, monkeypatch):
    monkeypatch.setattr(app_motion, "_TEST_DURATION_SCALE", 1.0)
    win = _host(qapp, 852, 830)
    host = tk.SheetHost(win)
    frame = _settings_frame(False)
    host.open(frame)
    for _ in range(40):                                       # let it rise
        QTest.qWait(20)
        if not tk.motion.running(host, "sheet"):
            break
    assert frame.isVisible() and host.ghost.isHidden()
    host.close()
    assert host.ghost.isVisible() and not frame.isVisible()   # the picture stands in
    assert host.ghost.geometry() == host.sheet_rect()
    QTest.qWait(60)
    assert 0.0 < host.ghost.opacity() < 1.0 and host.ghost.y() > host.sheet_rect().y()
    host.open(frame)                                          # opened again while closing
    assert host.ghost.isHidden() and frame.isVisible() and host.is_open()
    host.close()
    for _ in range(40):
        QTest.qWait(20)
        if host.isHidden():
            break
    assert host.isHidden() and host.ghost.isHidden() and frame.fade() == 1.0
    win.close()


def test_a_sheet_closes_at_once_under_reduced_motion(qapp, monkeypatch):
    monkeypatch.setattr(app_motion, "is_reduced", lambda: True)
    win = _host(qapp, 852, 830)
    host = tk.SheetHost(win)
    host.open(_settings_frame(False))
    host.close()
    assert host.isHidden() and host.ghost.isHidden()
    win.close()


def test_a_page_sized_while_hidden_comes_up_with_the_right_scroll_range(qapp):
    """A hidden page gets its size when its sheet is pictured (the closing
    sheet is one grab): its rows then shrink with nobody listening."""
    host = _host(qapp, 600, 700)
    page = tk.Page("Games", "Where each game lives.", parent=host)
    for i in range(4):
        page.add(tk.Row(f"Row {i}", "A long description that wraps onto many lines when the "
                                    "page is as narrow as an unplaced widget is."))
    page.hide()
    page.setGeometry(0, 0, 100, 400)                          # built before it has a place
    host.grab()
    tall = page.rows.height()
    page.setGeometry(20, 20, 504, 640)                        # placed, still hidden
    host.grab()
    page.show()
    for _ in range(3):
        qapp.processEvents()
    bar = page.scroll_area().verticalScrollBar()
    assert tall > page.scroll_area().viewport().height()      # it did overflow when narrow
    assert page.rows.width() == 504
    assert page.rows.height() == page.scroll_area().viewport().height()
    assert bar.maximum() == 0 and not page._thumb.isVisible()
    host.close()


# ── The number badge, the edit panel, the editor's fields ───────────────
def test_num_key_is_a_34_px_badge_in_its_accent(qapp, dark):
    key = tk.NumKey(3, "#0070f0", is_dark=dark)
    assert (key.sizeHint().width(), key.sizeHint().height()) == (34, 37)
    assert key.number() == "3" and key.focusPolicy() == Qt.NoFocus
    c = key.colors()
    assert c["face"].name() == "#0070f0" and c["ink"].name() == "#ffffff"
    assert c["edge"].name() == T.mix("#0070f0", "#000000", 0.24).name()
    key.resize(key.sizeHint())
    img = _render(key)
    assert img.pixelColor(5, 17).name() == "#0070f0"
    assert img.pixelColor(17, 35).name() == c["edge"].name()                # the lip
    key.set_hidden(True)
    faint = key.colors()
    paper = tk.tokens(dark).paper
    assert faint["face"].name() == (T.mix("#0070f0", paper, 0.78).name() if dark
                                    else T.mix("#0070f0", "#ffffff", 0.84).name())
    assert faint["ink"].name() != "#ffffff" and key.is_hidden_look()
    key.set_number(12)
    key.set_accent("#2a9d5c")
    assert key.number() == "12" and key.accent().name() == "#2a9d5c"


def test_num_key_pops_and_comes_back_to_its_place(qapp, monkeypatch):
    monkeypatch.setattr(app_motion, "_TEST_DURATION_SCALE", 1.0)
    host = _host(qapp)
    key = tk.NumKey(1, parent=host)
    key.setGeometry(40, 40, 34, 37)
    key.show()
    key.pop()
    assert tk.motion.running(key, "pop") and key.width() > 34                # it bleeds
    assert key._state["scale"] == T.NUM_POP_SCALE and key._state["tilt"] == T.NUM_POP_TILT
    for _ in range(60):
        QTest.qWait(15)
        if not tk.motion.running(key, "pop"):
            break
    assert key.geometry().getRect() == (40, 40, 34, 37)
    assert key._state == dict(scale=1.0, tilt=0.0)
    monkeypatch.setattr(app_motion, "is_reduced", lambda: True)
    key.pop()
    assert not tk.motion.running(key, "pop") and key.width() == 34
    host.close()


def test_field_editor_size_bad_edge_and_icon_key(qapp, dark):
    t = tk.tokens(dark)
    field = tk.Field("Password", size="editor", is_dark=dark)
    assert field.height() == 38 and "border-radius: 11px" in field.styleSheet()
    assert field.font().family() == tk.fonts.ui(13, 600).family()
    assert T.css(t.field_bad) not in field.styleSheet() and not field.is_bad()
    field.set_bad(True)
    assert field.styleSheet().count(T.css(t.field_bad)) == 2                 # at rest and focused
    assert "QLineEdit:focus { border-color: " + T.css(t.field_bad) in field.styleSheet()
    field.set_bad(False)
    assert "QLineEdit:focus { border-color: " + T.css(t.field_focus) in field.styleSheet()
    assert T.css(t.field_bad) not in field.styleSheet()
    assert t.field_bad.name() == ("#ff7575" if dark else "#d13c3c")
    with pytest.raises(ValueError):
        tk.Field("x", size="huge")

    assert field.trailing() is None
    field.resize(220, 38)
    eye = field.set_trailing("eye", "Show password")
    assert eye is field.trailing() and tooltip_words(eye) == "Show password"
    assert eye.geometry().getRect() == (220 - 5 - 28, 5, 28, 28)
    assert "padding: 0 38px 0 8px" in field.styleSheet()                     # the text keeps clear
    clicks = []
    eye.clicked.connect(lambda: clicks.append(1))
    field.show()
    QTest.mouseClick(eye, Qt.LeftButton)
    _key(eye, Qt.Key_Space)
    assert clicks == [1, 1]
    assert field.set_trailing("eye_off", "Hide password") is eye and eye.icon() == "eye_off"
    field.apply_theme(not dark)
    assert eye.is_dark is (not dark)
    field.resize(300, 38)
    assert eye.x() == 300 - 33
    field.set_trailing(None)
    assert field.trailing() is None and "padding: 0 8px 0 8px" in field.styleSheet()
    field.close()


def _panel(qapp, host, dark=False):
    panel = tk.EditPanel("#0070f0", parent=host, is_dark=dark)
    form = QWidget()
    form.setFixedHeight(88)
    first = tk.Field("Username", size="editor", parent=form)
    first.setGeometry(0, 0, 200, 38)
    panel.set_body(form)
    panel.set_foot_text("Passwords are kept in your system keyring.")
    cancel = panel.add_foot_widget(tk.SoftKey("Cancel", display=True))
    done = panel.add_foot_widget(tk.SoftKey("Done", "primary", display=True))
    panel.setGeometry(20, 20, 476, panel.height_for(476))
    panel.show()
    return panel, form, first, cancel, done


def test_edit_panel_lays_out_body_rule_and_foot(qapp, dark):
    host = _host(qapp)
    panel, form, first, cancel, done = _panel(qapp, host, dark)
    host.show()
    qapp.processEvents()
    # pointer 10 + edge 2 + pad 12 | body 88 | 12 | rule 2 + 10 | foot | pad 12 + edge 2 + lip 3
    foot_h = done.sizeHint().height()
    assert panel.height_for(476) == 10 + 2 + 12 + 88 + 12 + 2 + 10 + foot_h + 12 + 2 + 3
    assert form.geometry().getRect() == (16, 24, 476 - 32, 88)
    assert done.geometry().right() == 476 - 16 - 1
    assert cancel.geometry().right() + 1 + 8 == done.x() and cancel.y() == done.y()
    assert panel.foot_widgets() == [cancel, done] and panel.foot_text().startswith("Passwords")
    assert panel._foot_rect.width() == 476 - 32 - cancel.width() - done.width() - 8 - 12
    c = panel.colors()
    paper = tk.tokens(dark).paper
    assert c["face"].name() == (T.mix("#0070f0", paper, 0.86) if dark
                                else T.mix("#0070f0", "#ffffff", 0.90)).name()
    assert c["edge"].name() == (T.mix("#0070f0", paper, 0.45) if dark
                                else T.mix("#0070f0", "#ffffff", 0.58)).name()
    img = _render(panel)
    assert img.pixelColor(100, 10).name() == c["edge"].name()                # the top edge
    assert img.pixelColor(T.EDIT_POINTER_X, 5).name() == c["face"].name()    # inside the pointer
    assert img.pixelColor(T.EDIT_POINTER_X, 11).name() == c["face"].name()   # it opens the edge
    assert img.pixelColor(100, 5).name() not in (c["face"].name(), c["edge"].name())   # beside it
    assert img.pixelColor(238, panel.height() - 2).name() == c["edge"].name()    # the lip
    wide = panel.height_for(476)
    panel.set_foot_text("")
    for w in (cancel, done):
        w.hide()
    panel._foot_widgets.clear()
    assert panel.height_for(476) == wide - 12 - 2 - 10 - foot_h              # no foot, no rule
    host.close()


def test_a_row_lays_out_a_control_that_grew_while_it_was_hidden(qapp):
    """Qt's updateGeometry() tells only a visible parent; a row shown later
    must still make room for a control that appeared in the meantime."""
    host = QWidget()
    host.resize(500, 200)
    row = tk.Row("Accent", parent=host)
    row.setGeometry(0, 0, 500, 60)
    box = QWidget()
    first, second = QWidget(box), QWidget(box)
    first.setFixedSize(60, 30)
    second.setFixedSize(44, 30)
    second.hide()
    box.sizeHint = lambda: QSize(60 + (50 if not second.isHidden() else 0), 30)
    row.add_control(box)
    host.show()
    qapp.processEvents()
    assert box.width() == 60
    host.hide()
    second.show()
    box.updateGeometry()                       # the parent is hidden: nothing is posted
    host.show()
    qapp.processEvents()
    assert box.width() == 110
    host.deleteLater()


def test_an_edit_panels_squeezed_foot_text_takes_its_own_line(qapp):
    """Widgets that leave the text less than FOOT_TEXT_MIN beside them put
    it on a full-width line of its own, the widgets under it on the right."""
    from utils.toonkit import edit_panel as ep
    host = _host(qapp)
    panel, form, first, cancel, done = _panel(qapp, host, False)
    host.show()
    qapp.processEvents()
    assert not panel.foot_stacked()
    wide = [tk.SoftKey(f"A rather wide key {i}", size="sheet") for i in range(2)]
    for key in wide:
        panel.add_foot_widget(key)
    panel.resize(476, panel.height_for(476))
    qapp.processEvents()
    assert panel.foot_stacked()
    inner = 476 - 32
    text = panel._foot_rect
    assert (text.x(), text.width()) == (16, inner)
    keys = [cancel, done, *wide]
    assert all(k.y() >= text.bottom() + 1 + ep.FOOT_STACK_GAP for k in keys)
    assert keys[-1].geometry().right() == 476 - 16 - 1
    text_h = panel._foot_text.layout(inner)
    foot_h = text_h + ep.FOOT_STACK_GAP + max(k.sizeHint().height() for k in keys)
    assert panel.height_for(476) == 10 + 2 + 12 + 88 + 12 + 2 + 10 + foot_h + 12 + 2 + 3


def test_edit_panel_pops_in_then_focuses_and_shrinks_away(qapp, monkeypatch):
    monkeypatch.setattr(app_motion, "_TEST_DURATION_SCALE", 1.0)
    host = _host(qapp)
    panel, form, first, cancel, done = _panel(qapp, host)
    host.show()
    host.activateWindow()
    seen = []
    panel.opened.connect(lambda: seen.append("opened"))
    panel.closed.connect(lambda: seen.append("closed"))
    panel.open(focus=first)
    assert panel._phase == "wait" and not form.isVisible()                   # nothing flashes
    qapp.processEvents()
    assert panel._phase == "fly" and not form.isVisible() and panel._pm is not None
    for _ in range(80):
        QTest.qWait(15)
        if panel._phase == "":
            break
    assert seen == ["opened"] and form.isVisible() and qapp.focusWidget() is first
    gone = []
    assert panel.close(on_done=lambda: gone.append(1))
    assert panel._phase == "fly" and not form.isVisible() and gone == []
    for _ in range(60):
        QTest.qWait(15)
        if gone:
            break
    assert gone == [1] and seen == ["opened", "closed"] and not panel.is_open()
    assert panel.close() is False
    host.close()


def test_edit_panel_is_instant_under_reduced_motion(qapp, monkeypatch):
    monkeypatch.setattr(app_motion, "is_reduced", lambda: True)
    host = _host(qapp)
    panel, form, first, cancel, done = _panel(qapp, host)
    host.show()
    panel.open()
    qapp.processEvents()
    assert panel._phase == "" and form.isVisible()
    gone = []
    panel.close(on_done=lambda: gone.append(1))
    assert gone == [1] and not panel.is_open()
    host.close()


# ── The popup card ──────────────────────────────────────────────────────
P = tk.popup
CLEAR_KEYS = [tk.PopupKey("Cancel", "", default=True),
              tk.PopupKey("Clear credentials", "ok", "danger")]
CLEAR_BODY = ["This deletes every saved password. It can’t be undone.",
              P.risk("You will need to enter each password again."),
              P.message("keyring: SecretService"), P.fine("Your accounts stay in the list.")]


def _popup_window(qapp, dark=False):
    win = _host(qapp, 852, 830)
    host = tk.PopupHost(win, is_dark=dark)
    win.toon_popup_host = host
    return win, host


def test_popup_card_lays_out_plate_blocks_rule_and_keys(qapp, dark):
    card = tk.PopupCard("Clear stored credentials?", CLEAR_BODY, CLEAR_KEYS, is_dark=dark)
    assert card.sizeHint().width() == 460
    card.resize(card.sizeHint())
    _lay(qapp, card, 460)
    assert card.title() == card.plate.text() == "Clear stored credentials?"
    assert [k for k, _ in card.blocks()] == ["text", "risk", "message", "fine"]
    assert "It can’t be undone." in card.accessibleDescription()
    origin = card.plate.box_origin()
    assert (card.plate.x() + origin.x(), card.plate.y() + origin.y()) == (24, 34)
    cancel, clear = card.keys()
    assert clear.tone() == "danger" and cancel.tone() == "plain"
    assert clear.height() == 40 + 3 and clear.geometry().right() == 460 - 24 - 1
    assert clear.x() - (cancel.geometry().right() + 1) == 8
    assert card.height() - 8 - (clear.geometry().bottom() + 1) == 22 - 3     # pad under the lip
    assert card.default_key() is cancel and card.first_focus() is cancel
    assert card.key("ok") is clear and card.key("nope") is None
    t = tk.tokens(dark)
    img = _render(card)
    risk = card._items[1].rect
    assert img.pixelColor(risk.x() + 3, risk.center().y()).name(QColor.HexArgb) in (
        t.warn_tint.name(QColor.HexArgb), _over(t.warn_tint, t.paper))
    msg = card._items[2].rect
    assert img.pixelColor(msg.right() - 3, msg.center().y()).name() == t.kbg.name()
    assert img.pixelColor(230, card.height() - 3).alpha() == 255              # the 8 px lip
    assert card._items[0].words.line_px == 20 and card._items[3].words.line_px == 18


def _over(top, under) -> str:
    """`top` (with alpha) painted over `under`, as a HexArgb name."""
    img = _canvas(4, 4)
    p = QPainter(img)
    p.fillRect(0, 0, 4, 4, under)
    p.fillRect(0, 0, 4, 4, top)
    p.end()
    return img.pixelColor(1, 1).name(QColor.HexArgb)


def test_popup_body_takes_a_string_and_widgets(qapp):
    card = tk.PopupCard("Enter your ToonGuard code", "One line.",
                        [tk.PopupKey("OK", "ok", "primary", default=True)])
    plain = card.height_for(460)
    field = tk.Field("Code")
    card = tk.PopupCard("Enter your ToonGuard code", ["One line.", field],
                        [tk.PopupKey("Cancel"), tk.PopupKey("OK", "ok", "primary", default=True)])
    card.set_first_focus(field)
    assert card.height_for(460) == plain + 10 + 34 and card.first_focus() is field
    _lay(qapp, card, 460)
    assert field.parent() is card and field.width() == 460 - 48


def test_popup_host_opens_over_the_window_and_answers(qapp):
    win, host = _popup_window(qapp)
    opener = tk.SoftKey("Clear", "danger", parent=win)
    opener.setGeometry(10, 10, 80, 37)
    opener.show()
    win.activateWindow()
    opener.setFocus()
    answers = []
    card = tk.PopupCard("Clear stored credentials?", CLEAR_BODY, CLEAR_KEYS)
    assert host.open(card, answers.append, art_index=5)
    assert host.is_open() and host.current() is card and host.isVisible()
    assert host.geometry() == win.rect() and host.scrim.opacity() == 1.0
    r = host.card_rect()
    assert r.width() == 460 and r.center().x() in (425, 426)
    assert card.geometry() == r and card.isVisible()
    assert (r.y() + (r.height() - 8) / 2.0) - 415 == pytest.approx(18, abs=1)  # 18 px low
    box = host.sticker.geometry().topLeft() + host.sticker.box_origin()
    assert (r.right() + 1 - (box.x() + 100), box.y() - r.y()) == (30, -72)
    assert host.sticker.isVisible() and not host.sticker.is_empty()
    assert qapp.focusWidget() is card.default_key()
    refused = []
    assert host.open(tk.PopupCard("Second", "No.", CLEAR_KEYS), refused.append) is False
    assert refused == [""] and host.current() is card                        # one at a time
    QTest.mouseClick(host.scrim, Qt.LeftButton, pos=QPoint(20, 400))
    assert host.is_open()                                                    # the scrim is no answer
    QTest.mouseClick(card.key("ok"), Qt.LeftButton)
    assert answers == ["ok"] and not host.is_open() and host.isHidden()
    assert qapp.focusWidget() is opener                                      # focus goes back
    win.close()


def test_popup_keyboard_escape_cancels_and_tab_stays_inside(qapp):
    win, host = _popup_window(qapp)
    win.activateWindow()
    answers = []
    card = tk.PopupCard("Switch to xdotool?", "Xlib is strongly recommended here.",
                        [tk.PopupKey("Keep Xlib", "", default=True),
                         tk.PopupKey("Switch anyway", "ok", "warn")])
    host.open(card, answers.append)
    keep, switch = card.keys()
    assert qapp.focusWidget() is keep
    for expected in (switch, keep, switch):
        host.focusNextPrevChild(True)
        assert qapp.focusWidget() is expected
    host.focusNextPrevChild(False)
    assert qapp.focusWidget() is keep
    _press(keep, Qt.Key_Escape)                      # a key leaves Esc to the popup
    QTest.keyClick(qapp.focusWidget(), Qt.Key_Escape)
    assert answers == [""] and not host.is_open()
    card = tk.PopupCard("Switch to xdotool?", "Again.", [tk.PopupKey("Keep Xlib", default=True),
                                                         tk.PopupKey("Switch anyway", "ok", "warn")])
    host.open(card, answers.append)
    QTest.keyClick(card.key("ok"), Qt.Key_Return)
    assert answers == ["", "ok"]
    win.close()


def test_popup_stickers_warning_own_head_and_none(qapp):
    win, host = _popup_window(qapp)
    host.open(tk.PopupCard("Enable Keep-Alive?", "Risky.", CLEAR_KEYS, tone="danger"), None, "warn")
    r = host.card_rect()
    box = host.sticker.geometry().topLeft() + host.sticker.box_origin()
    assert host.sticker._warning and (r.right() + 1 - (box.x() + 100), box.y() - r.y()) == (34, -62)
    assert host.current().plate._tone == "danger"
    host.answer("")
    own = QImage(60, 60, QImage.Format_ARGB32_Premultiplied)
    own.fill(QColor("#22aa55"))
    host.set_heads(lambda: [(own, (0, 0, 60, 60))])
    host.open(tk.PopupCard("Login failed", "No.", CLEAR_KEYS))
    assert host.sticker._head is own
    host.answer("")
    host.set_heads(lambda: 1 / 0)                    # art must never stop a question
    assert host.open(tk.PopupCard("Login failed", "No.", CLEAR_KEYS))
    assert not host.sticker.is_empty()
    host.answer("")
    host.open(tk.PopupCard("Plain", "No.", CLEAR_KEYS), None, None)
    assert host.sticker.is_empty() and not host.sticker.isVisible()
    host.abort()
    assert not host.is_open() and host.isHidden()
    win.close()


def test_popup_flies_in_as_one_picture_then_lands(qapp, monkeypatch):
    monkeypatch.setattr(app_motion, "_TEST_DURATION_SCALE", 1.0)
    win, host = _popup_window(qapp)
    win.activateWindow()
    answers = []
    card = tk.PopupCard("Clear stored credentials?", CLEAR_BODY, CLEAR_KEYS)
    host.open(card, answers.append)
    assert host.picture.isVisible() and not card.isVisible()
    s = host.picture.state()
    assert (s["scale"], s["tilt"], s["dy"], s["opacity"]) == (
        T.POPUP_SCALE, T.POPUP_TILT, T.POPUP_RISE, 0.0)
    QTest.keyClick(qapp.focusWidget(), Qt.Key_Escape)           # Esc answers mid-flight
    assert answers == [""] and not host.is_open()
    card = tk.PopupCard("Clear stored credentials?", CLEAR_BODY, CLEAR_KEYS)
    host.open(card, answers.append)
    for _ in range(80):
        QTest.qWait(15)
        if card.isVisible():
            break
    assert card.isVisible() and host.picture.isHidden() and qapp.focusWidget() is card.default_key()
    QTest.mouseClick(card.key("ok"), Qt.LeftButton)
    assert answers == [""] and host.picture.isVisible() and not card.isVisible()   # shrinking away
    for _ in range(60):
        QTest.qWait(15)
        if host.isHidden():
            break
    assert answers == ["", "ok"] and host.isHidden()
    win.close()


def test_ask_waits_like_a_dialog_and_confirm_is_a_bool(qapp):
    from PySide6.QtCore import QTimer
    win, host = _popup_window(qapp)
    inner = QWidget(win)                             # any widget of the window will do
    assert tk.popup.host_for(inner) is host and tk.popup.host_for(QWidget()) is None
    assert tk.popup.host_for(None) is None
    QTimer.singleShot(0, lambda: host.answer("ok"))
    assert tk.ask(inner, "Clear stored credentials?", CLEAR_BODY, CLEAR_KEYS) == "ok"
    QTimer.singleShot(0, lambda: QTest.keyClick(qapp.focusWidget() or host, Qt.Key_Escape))
    assert tk.confirm(inner, "Remove this account?", "It leaves the list.", "Remove") is False
    QTimer.singleShot(0, lambda: QTest.mouseClick(host.current().key("ok"), Qt.LeftButton))
    assert tk.confirm(inner, "Remove this account?", "It leaves the list.", "Remove") is True
    with pytest.raises(RuntimeError):
        tk.ask(QWidget(), "No host", "x", CLEAR_KEYS)
    win.close()


def test_popup_recolours_with_the_theme(qapp):
    win, host = _popup_window(qapp)
    card = tk.PopupCard("Clear stored credentials?", CLEAR_BODY, CLEAR_KEYS)
    host.open(card, None)
    host.apply_theme(True)
    assert card.is_dark and card.keys()[0].is_dark and host.sticker.is_dark
    assert host.scrim._color == tk.tokens(True).scrim
    host.abort()
    win.close()


def test_a_field_keeps_its_own_face_under_the_app_stylesheet(qapp):
    """The window's stylesheet names a font for every QWidget; a field has a
    stylesheet of its own, so its face has to be said there."""
    before = qapp.styleSheet()
    qapp.setStyleSheet("QWidget { font-family: DejaVu Sans; font-size: 12pt; }")
    try:
        host = _host(qapp)
        for size, px, weight in (("sheet", 12.5, 500), ("editor", 13, 600)):
            field = tk.Field("Username", size=size, parent=host)
            field.show()
            field.set_bad(True)                     # restyled: still its own face
            qapp.processEvents()
            want = tk.fonts.ui(px, weight)
            assert field.font().family() == want.family()
            assert field.font().pixelSize() == want.pixelSize()
        mono = tk.Field("Path", mono=True, parent=host)
        mono.show()
        qapp.processEvents()
        assert mono.font().family() == tk.fonts.mono(12, 400).family()
        host.close()
    finally:
        qapp.setStyleSheet(before)


def test_a_guarded_switch_asks_before_it_moves(qapp):
    host = _host(qapp)
    sw = tk.Switch(False, parent=host)
    sw.show()
    seen, moved, allow = [], [], [False]

    def guard(on):
        seen.append((on, sw.isChecked()))           # still where it was while asked
        return allow[0]
    sw.set_guard(guard)
    sw.toggled.connect(moved.append)
    sw.toggle()
    assert seen == [(True, False)] and moved == [] and not sw.isChecked()
    allow[0] = True
    QTest.mouseClick(sw, Qt.LeftButton)
    assert moved == [True] and sw.isChecked()
    sw.setChecked(False)                            # set from code: not asked
    assert len(seen) == 2 and moved == [True, False]
    host.close()


def test_a_guarded_segment_asks_before_it_moves(qapp):
    host = _host(qapp)
    seg = tk.Segmented(["Xlib", "xdotool"], 0, parent=host)
    seg.show()
    seen, picked, allow = [], [], [False]

    def guard(index):
        seen.append((index, seg.currentIndex()))
        return allow[0]
    seg.set_guard(guard)
    seg.index_changed.connect(picked.append)
    seg.keys()[1].click()
    assert seen == [(1, 0)] and picked == [] and seg.currentIndex() == 0
    assert seg.keys()[0].is_on() and not seg.keys()[1].is_on()
    allow[0] = True
    seg.keys()[1].click()
    assert picked == [1] and seg.currentIndex() == 1
    seg.setCurrentIndex(0)                          # set from code: not asked
    assert len(seen) == 2
    host.close()


def test_the_scroll_thumb_outlives_a_row_deleted_after_a_focus_walk(qapp):
    """A sheet's focus trap walks nextInFocusChain(), and PySide then ties
    each widget's Python handle to the one before it in the walk. When a
    widget in that chain is deleted, every handle after it that Qt made (the
    page's scroll bar) goes stale though the bar lives. The thumb must not
    depend on a handle it took earlier."""
    win = QWidget()
    win.resize(700, 300)
    host = tk.SheetHost(win, is_dark=False)
    frame = tk.SheetFrame("Sheet", is_dark=False)
    page = tk.Page("Page", "Words", is_dark=False)
    keys = [tk.SoftKey(f"Key {i}", is_dark=False) for i in range(12)]
    for key in keys:
        page.add(key)
    frame.set_tabs([tk.Tab("one", "One", accent="#0070f0")], current="one")
    frame.add_page("one", page)
    win.show()
    host.open(frame)
    qapp.processEvents()
    assert page._thumb.isVisible()                      # the rows overflow
    kept_bar = page.scroll_area().verticalScrollBar()   # as careless code would keep it
    kept_view = page.scroll_area().viewport()
    keys[2].setFocus(Qt.TabFocusReason)
    for _ in range(40):                                 # round the whole chain
        host.focusNextPrevChild(True)
    victim = keys[1]
    page.rows.remove(victim)
    victim.deleteLater()
    del victim, keys[1]
    qapp.sendPostedEvents(None, QEvent.DeferredDelete)
    qapp.processEvents()
    assert page._thumb._overflows()                     # asks the bar: no stale handle
    # ... and the walk itself left no false ties: handles kept from before
    # are still good, and the window is still Python's.
    assert shiboken6.isValid(kept_bar) and shiboken6.isValid(kept_view)
    assert shiboken6.ownedByPython(win)
    page._thumb.grab()
    page._thumb._bar.setValue(page._thumb._bar.maximum())
    assert page.scroll_area().verticalScrollBar().value() > 0
    win.close()


def test_no_kit_code_walks_the_focus_chain_by_hand():
    """nextInFocusChain() ties Python handles together (see
    base.focus_chain_step, the one place allowed to call it)."""
    import pathlib
    root = pathlib.Path(tk.__file__).parent
    offenders = []
    for path in sorted(root.glob("*.py")) + sorted(
            (root.parent / "widgets" / "launchpad").glob("*.py")):
        text = path.read_text()
        for word in ("nextInFocusChain(", "previousInFocusChain("):
            n = text.count("." + word)
            allowed = 1 if path.name == "base.py" and path.parent == root else 0
            if n > allowed:
                offenders.append(f"{path.name}: {word}")
    assert not offenders, offenders


# ── key caps, bind keys, the grip; rows that slide ─────────────────────────
def test_key_cap_size_and_tones(qapp, dark):
    t = tk.tokens(dark)
    cap = tk.KeyCap("W", "Forward", is_dark=dark)
    assert cap.sizeHint().height() == T.H_CAP + cap.lip
    assert cap.sizeHint().width() == T.CAP_MIN_W and tooltip_words(cap) == "Forward"
    wide = tk.KeyCap("R Shift", is_dark=dark)
    assert wide.sizeHint().width() > T.CAP_MIN_W
    cap.set_text("Space")
    assert cap.text() == "Space" and cap.sizeHint().width() > T.CAP_MIN_W
    assert cap.tone() == "plain" and cap.colors()["edge"] == t.kbd and cap.colors()["ink"] == t.ktx
    cap.set_tone("conflict")
    assert cap.colors()["edge"] == t.field_bad and cap.colors()["ink"] == t.danger_text
    cap.set_tone("warn")
    assert cap.colors()["edge"] not in (t.kbd, t.field_bad) and cap.colors()["ink"] == t.ktx
    with pytest.raises(ValueError):
        cap.set_tone("loud")
    assert cap.focusPolicy() == Qt.NoFocus
    _render(cap)


def test_bind_key_is_a_tall_cap_with_its_label_under_it(qapp, dark):
    t = tk.tokens(dark)
    key = tk.BindKey("Forward", "W", is_dark=dark)
    assert key.sizeHint().width() == T.BIND_W
    assert key.sizeHint().height() == T.H_BIND + T.BIND_LABEL_GAP + T.BIND_LABEL_H == 58
    key.resize(key.sizeHint())
    assert key.cap_rect().height() == T.H_BIND and key.focus_shape()[1] == T.R_BIND
    assert (key.label(), key.text(), key.shown_text(), key.shown_label()) == (
        "Forward", "W", "W", "Forward")
    assert key.accessibleName() == "Forward: W. Click to rebind"
    assert key.colors()["face"] == t.field and key.colors()["label"] == t.tx2
    key.set_tone("conflict")
    assert key.colors()["edge"] == t.field_bad and key.colors()["ink"] == t.danger_text
    key.set_text("↑")
    assert key.text() == "↑"
    _render(key)


def test_bind_key_listens_for_one_key(qapp):
    host = _host(qapp)
    read = []

    def reader(e):
        read.append(e.key())
        return None if e.key() == Qt.Key_Shift else f"<{e.text() or e.key()}>"

    key = tk.BindKey("Jump", "Space", reader=reader, parent=host, is_dark=False)
    key.setGeometry(20, 20, 60, 58)
    key.show()
    clicks, got, cancels = [], [], []
    key.clicked.connect(lambda: clicks.append(1))
    key.captured.connect(got.append)
    key.cancelled.connect(lambda: cancels.append(1))
    QTest.mouseClick(key, Qt.LeftButton)
    key.click()
    _key(key, Qt.Key_Return)
    _key(key, Qt.Key_Space, " ")
    assert len(clicks) == 4 and not key.is_listening()      # a click only asks
    _key(key, Qt.Key_Q, "q")                                # not listening: nothing
    assert got == [] and read == []

    key.set_listening(True)
    t = tk.tokens(False)
    assert key.is_listening() and (key.shown_text(), key.shown_label()) == ("…", "Press a key")
    assert key.colors()["face"] == t.sel and key.accessibleName() == "Jump: press a key"
    held = QKeyEvent(QEvent.KeyPress, Qt.Key_Q, Qt.NoModifier, "q", True)   # auto-repeat
    key.event(held)
    assert held.isAccepted() and got == [] and key.is_listening()
    _key(key, Qt.Key_Shift)                                 # the reader refuses: still waiting
    assert got == [] and key.is_listening()
    _key(key, Qt.Key_Q, "q")
    assert got == ["<q>"] and not key.is_listening() and key.shown_text() == "Space"

    key.set_listening(True)
    esc = QKeyEvent(QEvent.KeyPress, Qt.Key_Escape, Qt.NoModifier)
    key.event(esc)
    assert esc.isAccepted() and cancels == [1] and not key.is_listening()   # Esc stays here
    esc = QKeyEvent(QEvent.KeyPress, Qt.Key_Escape, Qt.NoModifier)
    key.event(esc)
    assert not esc.isAccepted()                             # idle: Esc goes on to the sheet

    key.set_listening(True)
    key.focusOutEvent(QFocusEvent(QEvent.FocusOut, Qt.MouseFocusReason))
    assert cancels == [1, 1] and not key.is_listening()     # looking away cancels
    host.close()


def test_a_locked_bind_key_does_nothing(qapp):
    key = tk.BindKey("Forward", "W", is_dark=False)
    key.resize(key.sizeHint())
    clicks = []
    key.clicked.connect(lambda: clicks.append(1))
    key.set_listening(True)
    key.set_locked(True, "Locked by the game")
    assert key.is_locked() and not key.is_listening()       # locking ends a wait
    assert tooltip_words(key) == "Locked by the game" and key.focusPolicy() == Qt.NoFocus
    assert key.accessibleName() == "Forward: W"
    QTest.mouseClick(key, Qt.LeftButton)
    key.click()
    _key(key, Qt.Key_Return)
    key.set_listening(True)
    assert clicks == [] and not key.is_listening()
    key.set_locked(False)
    assert key.focusPolicy() == Qt.StrongFocus
    key.click()
    assert clicks == [1]


def test_bind_key_motions_end_at_rest_and_reduced_motion_has_none(qapp, monkeypatch):
    monkeypatch.setattr(app_motion, "_TEST_DURATION_SCALE", 1.0)
    host = _host(qapp)
    key = tk.BindKey("Jump", "Space", parent=host, is_dark=False)
    key.setGeometry(40, 40, 54, 58)
    key.show()
    key.play_in(2)
    assert tk.motion.running(key, "in") and key._fade == 0.0
    assert key._state == dict(scale=T.BIND_IN_SCALE, dy=T.BIND_IN_RISE)
    key.pop()
    assert tk.motion.running(key, "pop") and key.width() > 54           # it bleeds
    key.set_listening(True)
    assert tk.motion.running(key, "listen")
    for _ in range(80):
        QTest.qWait(15)
        if not (tk.motion.running(key, "pop") or tk.motion.running(key, "in")):
            break
    assert key._state == dict(scale=1.0, dy=0.0) and key._fade == 1.0
    assert key.geometry().getRect() == (40, 40, 54, 58)
    assert tk.motion.running(key, "listen")                             # it beats until told
    key.set_listening(False)
    assert not tk.motion.running(key, "listen") and key._pulse == 0.0
    monkeypatch.setattr(app_motion, "is_reduced", lambda: True)
    key.pop()
    key.play_in()
    key.set_listening(True)
    assert not any(tk.motion.running(key, k) for k in ("pop", "in", "listen"))
    assert key._fade == 1.0 and key.is_listening()
    host.close()


def test_grip_reports_a_drag_and_an_idle_one_is_an_empty_slot(qapp):
    host = _host(qapp)
    grip = tk.Grip(True, "Drag to renumber", parent=host, is_dark=False)
    grip.setGeometry(10, 10, T.GRIP, T.H_KEY)
    grip.show()
    assert grip.sizeHint().width() == T.GRIP and grip.is_active()
    assert tooltip_words(grip) == "Drag to renumber" and grip.focusPolicy() == Qt.NoFocus
    seen = []
    grip.pressed.connect(lambda p: seen.append(("press", p)))
    grip.moved.connect(lambda p: seen.append(("move", p)))
    grip.released.connect(lambda p: seen.append(("release", p)))
    QTest.mouseMove(grip, QPoint(3, 3))                     # not held: nothing
    assert seen == []
    QTest.mousePress(grip, Qt.LeftButton, pos=QPoint(4, 5))
    QTest.mouseMove(grip, QPoint(4, 60))
    QTest.mouseRelease(grip, Qt.LeftButton, pos=QPoint(4, 60))
    assert [s[0] for s in seen] == ["press", "move", "release"]
    assert seen[0][1] == grip.mapToGlobal(QPoint(4, 5))
    assert seen[2][1] == grip.mapToGlobal(QPoint(4, 60))
    drawn = _render(grip)
    assert len({drawn.pixel(x, y) for x in range(drawn.width())
                for y in range(drawn.height())}) > 1         # its six dots

    idle = tk.Grip(False, parent=host, is_dark=False)
    idle.setGeometry(40, 10, T.GRIP, T.H_KEY)
    idle.show()
    idle.pressed.connect(lambda p: seen.append(("idle", p)))
    QTest.mousePress(idle, Qt.LeftButton, pos=QPoint(4, 5))
    QTest.mouseRelease(idle, Qt.LeftButton, pos=QPoint(4, 5))
    assert len(seen) == 3 and not idle.is_active()
    assert idle.sizeHint() == grip.sizeHint()               # the same slot, so rows line up
    img = _render(idle)
    assert len({img.pixel(x, y) for x in range(img.width())
                for y in range(img.height())}) == 1          # nothing drawn
    host.close()


def _stack_of(qapp, n=4):
    host = _host(qapp, 300, 400)
    stack = tk.RowStack(parent=host, is_dark=False)
    items = [tk.SoftKey(f"Key {i}", is_dark=False) for i in range(n)]
    for item in items:
        stack.add(item)
    stack.setGeometry(0, 0, 300, 400)
    stack.show()
    qapp.processEvents()
    return host, stack, items


def test_row_stack_slides_rows_from_where_they_were(qapp, monkeypatch):
    host, stack, items = _stack_of(qapp)
    before = stack.tops()
    assert [before[i] for i in items] == [i.y() for i in items]
    monkeypatch.setattr(app_motion, "_TEST_DURATION_SCALE", 1.0)
    gone = items.pop(1)
    stack.remove(gone)
    gone.hide()
    after = [i.y() for i in items]
    moved = stack.slide_from(before)
    assert moved == items[1:]                               # the rows under the gap
    assert [i.y() for i in items] == [before[i] for i in items]     # they start where they were
    assert stack.tops() == {i: y for i, y in zip(items, after)}     # ... but belong higher
    for _ in range(80):
        QTest.qWait(15)
        if not stack._lifts:
            break
    assert [i.y() for i in items] == after and not stack._lifts
    assert stack.slide_from(stack.tops()) == []             # nothing moved: nothing slides
    host.close()


def test_row_stack_drops_a_row_in_and_sends_one_out(qapp, monkeypatch):
    """rowNew and rowOut: the row moves as one picture on the kit's layer,
    12 px up / 24 px right at 96 %, as the reference has it."""
    host, stack, items = _stack_of(qapp)
    monkeypatch.setattr(app_motion, "_TEST_DURATION_SCALE", 1.0)
    monkeypatch.setattr(app_motion, "is_reduced", lambda: False)
    rest = items[3].y()
    assert stack.drop_in(items[3]) is True
    layer = tk.fx.layer_of(items[3])
    assert layer is not None and layer.dy == T.ROW_NEW[0] and layer.sx == T.ROW_NEW[1]
    assert layer.alpha == 0.0 and items[3].y() == rest       # the row keeps its place
    done = []
    stack.send_out(items[0], lambda: done.append("out"))
    assert done == [] and tk.fx.moving(items[0]) and not items[0].isEnabled()
    for _ in range(80):
        QTest.qWait(15)
        if done and not tk.fx.moving(items[3]):
            break
    assert done == ["out"] and items[0] in stack.items()     # the owner takes it out
    assert not tk.fx.moving(items[0]) and not tk.fx.moving(items[3])
    assert items[3].y() == rest

    stack.send_out(items[1], lambda: done.append("late"))
    stack.remove(items[1])                                  # taken out mid-slide: it stops
    assert not tk.fx.moving(items[1])
    QTest.qWait(260)
    assert done == ["out"]
    stranger = tk.SoftKey("Not in it", is_dark=False)
    stack.send_out(stranger, lambda: done.append("stranger"))       # still answers
    assert stack.drop_in(stranger) is False
    assert done == ["out", "stranger"]

    monkeypatch.setattr(app_motion, "is_reduced", lambda: True)
    assert stack.drop_in(items[2]) is False and not tk.fx.moving(items[2])
    stack.send_out(items[2], lambda: done.append("now"))
    assert done[-1] == "now" and not tk.fx.moving(items[2])
    host.close()


# ── drag to reorder ─────────────────────────────────────────────────────
class _DragRow(tk.ToonWidget):
    """A 50 px row with a key on it (a press on the key is the key's) and,
    if asked, a grip."""

    def __init__(self, name, grip=False, can_drag=True):
        super().__init__(is_dark=False)
        self.name = name
        self.key = tk.IconKey("trash", parent=self)
        self.key.setGeometry(240, 8, 34, 34)
        self.grip = tk.Grip(can_drag, parent=self) if grip else None
        if self.grip is not None:
            self.grip.setGeometry(0, 8, T.GRIP, 34)

    def sizeHint(self):
        return QSize(300, 50)


def _mouse(widget, kind, glob, buttons=Qt.LeftButton, button=Qt.LeftButton):
    from PySide6.QtCore import QPointF
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtWidgets import QApplication
    glob = QPointF(glob)
    local = QPointF(widget.mapFromGlobal(glob.toPoint()))
    ev = QMouseEvent(kind, local, glob,
                     Qt.NoButton if kind == QEvent.MouseMove else button,
                     buttons, Qt.NoModifier)
    QApplication.sendEvent(widget, ev)


def _drag_rows(qapp, names="abcd", pinned="", grips=False, spacing=6):
    host = _host(qapp, 320, 400)
    stack = tk.RowStack(spacing, parent=host, is_dark=False)
    rows = [_DragRow(n, grips, n not in pinned) for n in names]
    for row in rows:
        stack.add(row)
    stack.setGeometry(0, 0, 320, 400)
    stack.show()
    qapp.processEvents()
    drops, asked = [], []

    def on_drop(row, index):
        drops.append((row.name, index))
        order = [r for r in rows if r is not row]
        order.insert(index, row)
        rows[:] = order
        stack.set_items(list(rows))

    stack.set_draggable(lambda: list(rows), lambda r: r.name not in pinned, on_drop,
                        lambda: asked.append(1) or True)
    return host, stack, rows, drops, asked


def _drag(widget, dy, steps=6, release=True, at=None):
    start = widget.mapToGlobal(at or QPoint(120, widget.height() // 2))
    _mouse(widget, QEvent.MouseButtonPress, start)
    for i in range(1, steps + 1):
        _mouse(widget, QEvent.MouseMove, start + QPoint(0, round(dy * i / steps)),
               button=Qt.NoButton)
    if release:
        _mouse(widget, QEvent.MouseButtonRelease, start + QPoint(0, dy),
               buttons=Qt.NoButton)


def test_a_dragged_row_follows_the_pointer_and_the_others_make_room(qapp, monkeypatch):
    monkeypatch.setattr(app_motion, "is_reduced", lambda: True)       # neighbours jump
    host, stack, rows, drops, asked = _drag_rows(qapp)
    a, b, c, d = rows
    slots = [r.y() for r in rows]
    _drag(a, 60, release=False)                             # past b's middle
    assert stack.is_dragging() and stack.dragged() is a and asked == [1]
    assert a.y() == slots[0] + 60                          # under the pointer
    assert b.y() == slots[0] and c.y() == slots[2]        # b moved up into the gap
    _mouse(a, QEvent.MouseMove, a.mapToGlobal(QPoint(120, 25)) + QPoint(0, 400),
           button=Qt.NoButton)
    assert a.y() == slots[3]                               # kept within the list
    _mouse(a, QEvent.MouseButtonRelease, a.mapToGlobal(QPoint(120, 25)),
           buttons=Qt.NoButton)
    assert drops == [("a", 3)] and not stack.is_dragging()
    assert [r.name for r in rows] == list("bcda")
    assert [r.y() for r in rows] == slots                  # settled, in the new order
    host.close()


def test_a_small_wobble_is_a_click_and_a_key_keeps_its_press(qapp, monkeypatch):
    monkeypatch.setattr(app_motion, "is_reduced", lambda: True)
    host, stack, rows, drops, asked = _drag_rows(qapp)
    _drag(rows[0], T.DRAG_THRESHOLD - 1)
    assert drops == [] and asked == [] and not stack.is_dragging()
    clicks = []
    rows[1].key.clicked.connect(lambda: clicks.append(1))
    _drag(rows[1].key, 80, at=QPoint(17, 17))               # a press on a key is the key's
    assert drops == [] and not stack.is_dragging()
    host.close()


def test_a_grip_lifts_at_once_and_a_pinned_row_stays_first(qapp, monkeypatch):
    monkeypatch.setattr(app_motion, "is_reduced", lambda: True)
    host, stack, rows, drops, asked = _drag_rows(qapp, pinned="a", grips=True)
    a, b, c, d = rows
    slots = [r.y() for r in rows]
    _mouse(c.grip, QEvent.MouseButtonPress, c.grip.mapToGlobal(QPoint(8, 17)))
    assert stack.is_dragging() and stack.dragged() is c     # no threshold on the grip
    _mouse(c.grip, QEvent.MouseMove, c.grip.mapToGlobal(QPoint(8, 17)) - QPoint(0, 300),
           button=Qt.NoButton)
    assert c.y() == slots[1] and a.y() == slots[0]          # never above the pinned row
    _mouse(c.grip, QEvent.MouseButtonRelease, c.grip.mapToGlobal(QPoint(8, 17)),
           buttons=Qt.NoButton)
    assert drops == [("c", 1)] and [r.name for r in rows] == list("acbd")
    _drag(rows[0], 120)                                     # the pinned row does not move
    _mouse(rows[0].grip, QEvent.MouseButtonPress, rows[0].grip.mapToGlobal(QPoint(8, 17)))
    assert not stack.is_dragging() and drops == [("c", 1)]
    _mouse(rows[0].grip, QEvent.MouseButtonRelease, rows[0].grip.mapToGlobal(QPoint(8, 17)),
           buttons=Qt.NoButton)
    host.close()


def test_a_drag_the_owner_refuses_or_that_lands_home_changes_nothing(qapp, monkeypatch):
    monkeypatch.setattr(app_motion, "is_reduced", lambda: True)
    host, stack, rows, drops, asked = _drag_rows(qapp)
    slots = [r.y() for r in rows]
    stack._drag_owner["before_drag"] = lambda: False      # an editor that cannot close
    _drag(rows[1], 80)
    assert drops == [] and [r.y() for r in rows] == slots
    stack._drag_owner["before_drag"] = None
    _drag(rows[1], 10)                                     # lifted, put back where it was
    assert drops == [] and [r.y() for r in rows] == slots
    host.close()


def test_a_drag_stops_cleanly_when_its_row_goes_or_the_stack_hides(qapp, monkeypatch):
    monkeypatch.setattr(app_motion, "is_reduced", lambda: True)
    host, stack, rows, drops, asked = _drag_rows(qapp)
    slots = [r.y() for r in rows]
    _drag(rows[0], 60, release=False)
    stack.hide()
    assert not stack.is_dragging()
    stack.show()
    qapp.processEvents()
    assert [r.y() for r in rows] == slots and drops == []
    _drag(rows[0], 60, release=False)
    gone = rows.pop(0)
    stack.remove(gone)
    assert not stack.is_dragging() and drops == []
    host.close()


def test_neighbours_slide_into_the_gap_with_motion_on(qapp, monkeypatch):
    monkeypatch.setattr(app_motion, "_TEST_DURATION_SCALE", 1.0)
    monkeypatch.setattr(app_motion, "is_reduced", lambda: False)
    host, stack, rows, drops, asked = _drag_rows(qapp)
    a, b = rows[0], rows[1]
    slots = [r.y() for r in rows]
    _drag(a, 60, release=False)
    assert tk.motion.running(stack, f"gap{id(b)}")          # sliding, not jumping
    for _ in range(60):
        QTest.qWait(15)
        if not tk.motion.running(stack, f"gap{id(b)}"):
            break
    assert b.y() == slots[0]
    _mouse(a, QEvent.MouseButtonRelease, a.mapToGlobal(QPoint(120, 25)),
           buttons=Qt.NoButton)
    assert drops == [("a", 1)]
    for _ in range(60):
        QTest.qWait(15)
        if not stack._lifts:
            break
    assert [r.y() for r in rows] == slots and not stack._lifts
    host.close()


def test_rows_and_the_shelf_drag_by_the_same_numbers():
    """One drag feel: the launcher's shelf (sideways) and the kit's rows
    (up and down) lift, slide and scroll by the same numbers."""
    from utils.widgets.grandstand import card_shelf
    assert card_shelf.DRAG_THRESHOLD == T.DRAG_THRESHOLD
    assert card_shelf.SLIDE_MS == T.MS_DRAG_SLIDE
    assert (card_shelf.EDGE_ZONE, card_shelf.EDGE_STEP, card_shelf.EDGE_MIN_STEP,
            card_shelf.EDGE_TICK_MS) == (T.EDGE_ZONE, T.EDGE_STEP, T.EDGE_MIN_STEP,
                                         T.EDGE_TICK_MS)


def test_a_drag_near_the_page_edge_scrolls_it(qapp, monkeypatch):
    monkeypatch.setattr(app_motion, "is_reduced", lambda: True)
    assert tk.RowStack.edge_speed(0, 300) == -T.EDGE_STEP
    assert tk.RowStack.edge_speed(300, 300) == T.EDGE_STEP
    assert tk.RowStack.edge_speed(150, 300) == 0.0
    assert 0 < tk.RowStack.edge_speed(300 - T.EDGE_ZONE + 1, 300) <= T.EDGE_MIN_STEP + 1
    page = tk.Page("Rows", "", tabbed=False, is_dark=False)
    page.resize(340, 260)
    rows = [_DragRow(str(i)) for i in range(12)]
    for row in rows:
        page.add(row)
    page.show()
    qapp.processEvents()
    stack = page.rows
    stack.set_draggable(lambda: list(rows), lambda r: True, lambda r, i: None)
    area = stack._scroll_area()
    assert area is not None and area.verticalScrollBar().maximum() > 0
    bar = area.verticalScrollBar()
    first = rows[0]
    viewport_bottom = area.viewport().mapToGlobal(QPoint(0, area.viewport().height() - 4))
    start = first.mapToGlobal(QPoint(120, 25))
    _mouse(first, QEvent.MouseButtonPress, start)
    _mouse(first, QEvent.MouseMove, QPoint(start.x(), viewport_bottom.y()), button=Qt.NoButton)
    assert stack.is_dragging() and stack._edge_timer.isActive()
    QTest.qWait(200)
    assert bar.value() > 0                                 # it scrolled down
    _mouse(first, QEvent.MouseButtonRelease, QPoint(start.x(), viewport_bottom.y()),
           buttons=Qt.NoButton)
    assert not stack._edge_timer.isActive()
    page.close()


def test_add_key_clicks_from_code(qapp):
    key = tk.AddKey("New keyset", is_dark=False)
    seen = []
    key.clicked.connect(lambda: seen.append(1))
    key.click()
    key.setEnabled(False)
    key.click()
    assert seen == [1]


def test_option_picker_as_a_one_column_list(qapp):
    host = _host(qapp, 460, 500)
    items = [("a", "First", "The first choice"), ("b", "Second", "Not to be had"),
             ("c", "Third", "The third choice")]
    pick = tk.OptionPicker(items, "", columns=1, parent=host, is_dark=False)
    pick.setGeometry(0, 0, 400, pick.heightForWidth(400))
    pick.show()
    assert pick.value() == ""                               # nothing picked to start with
    keys = pick.keys()
    assert [k.width() for k in keys] == [400, 400, 400]
    assert keys[0].y() < keys[1].y() < keys[2].y() and keys[0].x() == keys[1].x() == 0
    changed, taken = [], []
    pick.value_changed.connect(changed.append)
    pick.activated.connect(taken.append)
    pick.set_option_enabled("b", False)
    assert not keys[1].isEnabled()
    QTest.mouseClick(keys[1], Qt.LeftButton)
    keys[1].double_clicked.emit()
    assert changed == [] and taken == [] and pick.value() == ""
    QTest.mouseClick(keys[2], Qt.LeftButton)
    assert changed == ["c"] and pick.value() == "c" and keys[2].is_on()
    QTest.mouseDClick(keys[0], Qt.LeftButton)
    assert pick.value() == "a" and taken == ["a"] and changed[-1] == "a"
    two = tk.OptionPicker(items, "a", parent=host, is_dark=False)   # a settings row's two columns
    two.setGeometry(0, 250, 400, two.heightForWidth(400))
    two.show()
    qapp.processEvents()
    assert two.keys()[0].y() == two.keys()[1].y() and two.keys()[1].x() > 0
    host.close()


def test_scroll_box_grows_to_its_limit_then_scrolls(qapp):
    host = _host(qapp, 460, 600)
    items = [(str(i), f"Choice {i}", "A line about it") for i in range(3)]
    small = tk.OptionPicker(items, "0", columns=1, is_dark=False)
    box = tk.ScrollBox(small, 400, parent=host, is_dark=False)
    box.setGeometry(0, 0, 400, box.heightForWidth(400))
    box.show()
    qapp.processEvents()
    assert box.height() == small.heightForWidth(400) < 400
    assert not box.overflows() and not box._thumb.isVisible()
    assert small.width() == 400                             # no room kept for a thumb
    assert box.scroll_area().verticalScrollBar().maximum() == 0

    many = tk.OptionPicker([(str(i), f"Choice {i}", "A line about it") for i in range(12)],
                           "11", columns=1, is_dark=False)
    tall = tk.ScrollBox(many, 240, parent=host, is_dark=False)
    tall.setGeometry(0, 0, 400, tall.heightForWidth(400))
    tall.show()
    qapp.processEvents()
    assert tall.height() == 240 and tall.overflows() and tall._thumb.isVisible()
    assert many.width() == 400 - 8 - tall.GAP
    bar = tall.scroll_area().verticalScrollBar()
    assert bar.maximum() == many.height() - 240 > 0 and bar.value() == 0
    tall.ensure_visible(many.keys()[11])
    assert bar.value() == bar.maximum()
    tall.set_max_height(200)
    assert tall.heightForWidth(400) == 200
    host.close()


def test_meter_shows_how_far_and_goes_red(qapp):
    host = _host(qapp, 400, 120)
    meter = tk.Meter("Downloading", "20%", 0.2, parent=host, is_dark=False)
    meter.setGeometry(10, 10, 300, meter.sizeHint().height())
    meter.show()
    assert meter.focusPolicy() == Qt.NoFocus and not hasattr(meter, "clicked")
    assert meter.accessibleName() == "Downloading: 20 %"
    t = tk.tokens(False)

    def filled(image, color) -> int:
        y = meter.LABEL_H + meter.GAP + meter.TRACK_H // 2
        return sum(1 for x in range(image.width()) if image.pixelColor(x, y) == color)

    a = filled(meter.grab().toImage(), t.sel)
    meter.set_fraction(0.8, animate=False)
    b = filled(meter.grab().toImage(), t.sel)
    assert 0 < a < b and abs(b / a - 4.0) < 0.5 and meter.fraction() == 0.8
    meter.set_fraction(7)                                   # kept within 0..1
    assert meter.fraction() == 1.0
    meter.set_fraction(0.5, animate=False)
    meter.set_bad(True)
    image = meter.grab().toImage()
    assert filled(image, t.danger) > 0 and filled(image, t.sel) == 0 and meter.is_bad()
    meter.set_text("Paused", "")
    assert (meter.label(), meter.tail()) == ("Paused", "")
    host.close()


def test_meter_fill_is_instant_under_reduced_motion(qapp, monkeypatch):
    host = _host(qapp, 400, 120)
    meter = tk.Meter("Downloading", "", 0.0, parent=host, is_dark=False)
    meter.setGeometry(10, 10, 300, meter.sizeHint().height())
    meter.show()
    monkeypatch.setattr(app_motion, "is_reduced", lambda: True)
    meter.set_fraction(0.6)
    assert meter._shown == 0.6 and not tk.motion.running(meter, "fill")
    host.close()


def test_a_sheet_that_fits_is_as_tall_as_its_page_and_no_taller_than_the_window(qapp):
    win = _host(qapp, 852, 830)
    host = tk.SheetHost(win, is_dark=False)
    frame = tk.SheetFrame("Short", None, False)
    page = tk.Page("A plate", "One line.", tabbed=False, is_dark=False)
    frame.set_page(page)
    page.add(tk.Note("A note.", is_dark=False))
    full = host.sheet_rect().height()
    frame.set_fit(True)
    host.open(frame)
    qapp.processEvents()
    short = host.sheet_rect()
    assert frame.geometry() == short and short.height() < full
    card_mid = short.y() + (short.height() - T.LIP_SHEET) / 2             # its lip hangs below
    assert card_mid == pytest.approx(host.height() / 2, abs=1)            # still centred
    assert page.rows.height() <= page._scroll.viewport().height()         # nothing scrolls
    for i in range(40):
        page.add(tk.Note(f"Line {i}", is_dark=False))
    host.refit()
    assert frame.geometry().height() == full                # past the window: it scrolls
    frame.set_fit(False)
    host.refit()
    assert frame.geometry().height() == full
    host.close()
    win.close()


def test_kit_pieces_keep_their_own_paint_under_the_apps_stylesheet(qapp):
    """The real window sets 'QWidget { background-color: ... }' on the app.
    No kit piece may show that colour through one of its plain inner widgets."""
    loud = QColor("#ff00ff")
    before = qapp.styleSheet()
    qapp.setStyleSheet("QWidget { background-color: #ff00ff; }")
    try:
        host = _host(qapp, 600, 900)
        panel = tk.EditPanel("#0070f0", parent=host, is_dark=False)
        panel.set_body(QWidget())
        panel.set_foot_text("A foot.")
        panel.add_foot_widget(tk.SoftKey("Done", is_dark=False))
        panel.setGeometry(0, 0, 400, panel.height_for(400))
        panel.show()
        panel.open()
        many = tk.OptionPicker([(str(i), f"Choice {i}", "A line") for i in range(8)], "1",
                               columns=1, is_dark=False)
        box = tk.ScrollBox(many, 200, parent=host, is_dark=False)
        box.setGeometry(0, 300, 400, 200)
        box.show()
        page = tk.Page("Plate", "A line.", tabbed=False, parent=host, is_dark=False)
        page.add(tk.Note("A note.", is_dark=False))
        page.setGeometry(0, 520, 400, 300)
        page.show()
        qapp.processEvents()
        for piece in (panel, box, page):
            img = _render(piece)
            hits = sum(1 for y in range(0, img.height(), 3) for x in range(0, img.width(), 3)
                       if img.pixelColor(x, y) == loud)
            # A grab fills what the piece leaves unpainted (round corners, its
            # lip's margin) with the parent's colour; a covered piece is all of it.
            assert hits < (img.width() // 3) * (img.height() // 3) * 0.25, type(piece).__name__
        c = panel.colors()
        assert _render(panel).pixelColor(100, 10).name() == c["edge"].name()
        assert _render(panel).pixelColor(100, 30).name() == c["face"].name()
        host.close()
    finally:
        qapp.setStyleSheet(before)


# ── cross-fade (the window changing theme) ───────────────────────────────
def _coloured(qapp, colour):
    w = _host(qapp, 300, 200)
    w.setStyleSheet(f"background: {colour};")
    w.setAutoFillBackground(True)
    qapp.processEvents()
    return w


def test_a_cross_fade_lays_the_old_picture_over_the_change_and_fades_it(qapp, monkeypatch):
    monkeypatch.setattr(app_motion, "_TEST_DURATION_SCALE", 1.0)
    w = _coloured(qapp, "#ff0000")
    changed = []
    assert tk.fx.cross_fade(w, T.MS_THEME, lambda: (changed.append(1),
                                                    w.setStyleSheet("background: #0000ff;")))
    assert changed == [1]
    layer = tk.fx.fade_layer(w)
    assert layer is not None and layer.geometry() == w.rect()
    pm = layer.picture()
    assert pm.devicePixelRatio() == w.devicePixelRatioF()       # sharp at any scale
    assert QColor(pm.toImage().pixel(10, 10)) == QColor("#ff0000")   # from before the change
    assert layer.testAttribute(Qt.WA_TransparentForMouseEvents)
    assert layer.focusPolicy() == Qt.NoFocus
    assert layer.opacity() == 1.0
    QTest.qWait(T.MS_THEME // 2)
    assert 0.0 < layer.opacity() < 1.0
    QTest.qWait(T.MS_THEME)
    assert tk.fx.fade_layer(w) is None
    w.close()


def test_a_second_cross_fade_goes_on_from_what_is_on_screen(qapp, monkeypatch):
    monkeypatch.setattr(app_motion, "_TEST_DURATION_SCALE", 1.0)
    w = _coloured(qapp, "#ff0000")
    tk.fx.cross_fade(w, T.MS_THEME, lambda: w.setStyleSheet("background: #0000ff;"))
    first = tk.fx.fade_layer(w)
    QTest.qWait(T.MS_THEME // 2)
    tk.fx.cross_fade(w, T.MS_THEME, lambda: w.setStyleSheet("background: #00ff00;"))
    second = tk.fx.fade_layer(w)
    assert second is not None and second is not first
    blend = QColor(second.picture().toImage().pixel(10, 10))
    assert blend.red() > 0 and blend.blue() > 0                 # the half-done fade, as seen
    QTest.qWait(T.MS_THEME + 80)
    assert tk.fx.fade_layer(w) is None
    assert sum(1 for c in w.children() if type(c).__name__ == "_FadeLayer"
               and shiboken6.isValid(c) and c.isVisible()) == 0
    w.close()


def test_no_cross_fade_under_reduced_motion_or_off_screen(qapp, monkeypatch):
    monkeypatch.setattr(app_motion, "_TEST_DURATION_SCALE", 1.0)
    monkeypatch.setattr(app_motion, "is_reduced", lambda: True)
    w = _coloured(qapp, "#ff0000")
    changed = []
    assert not tk.fx.cross_fade(w, T.MS_THEME, lambda: changed.append(1))
    assert changed == [1] and tk.fx.fade_layer(w) is None
    monkeypatch.setattr(app_motion, "is_reduced", lambda: False)
    w.hide()
    assert not tk.fx.cross_fade(w, T.MS_THEME, lambda: changed.append(2))
    assert changed == [1, 2] and tk.fx.fade_layer(w) is None
    w.close()
