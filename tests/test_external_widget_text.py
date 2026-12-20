"""A name, page path or error message must never load a picture through Qt."""
import ast
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QImage, QTextDocument
from PySide6.QtWidgets import QLabel, QMessageBox, QWidget


MARKER_HEIGHT = 300


@pytest.fixture
def marker(tmp_path):
    image = QImage(40, MARKER_HEIGHT, QImage.Format.Format_RGB32)
    image.fill(0xFF00FF)
    path = tmp_path / "marker.png"
    assert image.save(str(path))
    return f'x<img src="{path}">'


def _literal(document_text, expected):
    doc = QTextDocument()
    doc.setHtml(document_text)
    assert doc.toPlainText() == expected
    block = doc.begin()
    while block.isValid():
        it = block.begin()
        while not it.atEnd():
            assert not it.fragment().charFormat().isImageFormat()
            it += 1
        block = block.next()


def _wide_enough(label, text):
    # Cards can use a different font when computing elision.
    return max(4000, 2 * label.fontMetrics().horizontalAdvance(text) + 100)


def _literal_label(label, expected):
    assert label.text() == expected
    # The literal path may wrap. An embedded marker takes its full height.
    assert QLabel.sizeHint(label).height() < MARKER_HEIGHT
    assert label.textFormat() == Qt.TextFormat.PlainText


def test_encoded_address_and_popped_title(qapp, marker):
    from utils.webpanels.sites import site
    from utils.webpanels.window import PoppedWindow, address_line
    url = QUrl("https://site.example/" + bytes(QUrl.toPercentEncoding(marker, b"/")).decode())
    text = address_line(url)
    assert text == "site.example/" + marker
    window = PoppedWindow(site("toonhq"))
    window.set_toon(marker)
    _literal_label(window.title.name, window.toon_title())
    label = window.title.address
    label.resize(_wide_enough(label, text), 20)
    window.set_address(text)
    _literal_label(label, text)
    _literal(label.toolTip(), text)
    label.resize(40, 20)
    window.set_address(text)
    assert label.text() != text
    _literal(label.toolTip(), text)
    window.close()


@pytest.mark.parametrize("kind", ["toon", "page", "look", "path"])
def test_elision_preserves_the_literal_tooltip(qapp, marker, kind):
    from utils.shared_widgets import ElidingLabel
    from utils.webpanels.window import ElidedLabel as Page
    from utils.widgets.grandstand.appearance_controls import ElidedLabel as Look
    from utils.widgets.picker_card import ElidedLabel as Picker
    label = {"toon": ElidingLabel, "page": lambda: Page(11, "#fff"),
             "look": Look, "path": Picker}[kind]()
    write = label.setText if kind == "toon" else label.set_full_text
    label.resize(_wide_enough(label, marker), 20)
    write(marker)
    if kind != "path":  # picker path is drawn with QPainter
        _literal_label(label, marker)
    label.resize(50, 20)
    write(marker)
    _literal(label.toolTip(), marker)


def test_wrapped_tooltips_keep_text_and_line_breaks(qapp, marker):
    from utils.widget_text import qt_text
    assert qt_text("") == ""
    for text in ("Tom & Jerry", marker, marker + "\n\n'quotes' & <b>text</b>", "&lt;img&gt;"):
        assert qt_text(text).startswith("<qt>")
        _literal(qt_text(text), text)


@pytest.mark.parametrize("layout", ["classic", "toon"])
def test_roster_name_username_footer_and_error_hint(qapp, marker, layout):
    from utils.widgets.grandstand.roster_card import RosterCard
    from utils.widgets.grandstand.toon.card import ToonRosterCard
    card = (RosterCard if layout == "classic" else ToonRosterCard)()
    from tests.test_grandstand_card_states import _entry
    card._entry = replace(_entry(), toon_name=marker, username=marker)
    for label in (card.name, card.user):
        label.resize(_wide_enough(label, marker), 30)
    card._set_identity_labels()
    _literal_label(card.name, marker)
    _literal_label(card.user, marker)
    card._set_footer_text(marker, marker + "\n" + marker, width=_wide_enough(card.footer, marker))
    _literal_label(card.footer, marker)
    _literal(card.footer.toolTip(), marker + "\n" + marker)
    if layout == "toon":
        _literal(card.toolTip(), card._portrait_tooltip())


def test_sheet_and_account(qapp, marker):
    from utils.widgets.account_tile import AccountTile
    from utils.widgets.grandstand.sheet import SheetHeader
    sheet = SheetHeader()
    sheet.set_copy(marker, marker)
    _literal_label(sheet.title, marker.upper())
    _literal_label(sheet.subtitle, marker)
    tile = AccountTile("ttr", 0)
    tile._identity = dict(name="Test", is_set=True, username=marker)
    tile._render_identity()
    _literal(tile.sub_label.text(), marker)


def test_compat_picker_subtitle_and_badge(qapp, marker):
    from utils.widgets.picker_card import PickerCard
    card = PickerCard(chip_slug="proton", name=marker, sub=marker)
    _literal_label(card._name_label, marker)
    _literal(card._sub_label.text(), marker)
    badge = PickerCard(chip_slug="proton", name="Proton", sub=marker, sub_color="#888888")
    _literal(badge._sub_label.text(), marker)


def test_install_path_and_display_name_in_chip_row(qapp, monkeypatch, marker):
    from services import wine_runtimes
    from utils.widgets import settings_rows
    monkeypatch.setattr(wine_runtimes, "install_signature", lambda _: "match")
    monkeypatch.setattr(settings_rows, "resolve_theme", lambda *_: "dark")
    result = []
    panel = SimpleNamespace(set_sub=lambda text, **kw: result.append((text, kw)))
    fake = SimpleNamespace(_panel_for=lambda _: panel, settings_manager=SimpleNamespace(get=lambda *_: "match"),
                           _cc_installs=[SimpleNamespace(launcher="steam", display_name=marker)])
    settings_rows.SettingsRowsMixin._refresh_game_path_display(fake, "cc", marker)
    assert result[0][1]["rich_text"]
    doc = QTextDocument()
    doc.setHtml(result[0][0])
    assert doc.toPlainText().count(marker) == 2


def test_server_failure_dialog(qapp, monkeypatch, marker):
    from tabs.launch_tab import LaunchTab
    from utils.widgets.launchpad import popups
    monkeypatch.setattr(popups, "can_ask", lambda *_: False)
    parent = QWidget()
    tab = SimpleNamespace(window=lambda: parent, _prepare_launch_dialog=lambda *_: None,
                          _position_of=lambda *_: 1, _overlay_active=lambda: False)
    seen = []
    monkeypatch.setattr(QMessageBox, "exec", lambda box: seen.append(box))
    LaunchTab._show_failure_dialog(tab, "ttr", "id", marker)
    info, = [child for child in seen[0].findChildren(QLabel) if child.text() == marker]
    # The dialog wraps a long path. Only its literal content matters.
    assert info.textFormat() == Qt.TextFormat.PlainText
    assert info.text() == marker
    assert info.pixmap().isNull()


def test_two_factor_prompt_preserves_the_banner(qapp, marker, monkeypatch):
    from tabs.launch_tab import LaunchTab, QInputDialog
    from utils.widgets.launchpad import popups
    monkeypatch.setattr(popups, "can_ask", lambda *_: False)
    seen = []
    tab = SimpleNamespace(window=lambda: None, _prepare_launch_dialog=lambda *_: None,
                          _position_of=lambda *_: 1, log=lambda *_: None,
                          _pending_2fa=set(), _slots={"ttr": {}}, _finish_2fa=lambda *_: None)
    monkeypatch.setattr(QInputDialog, "getText", staticmethod(
        lambda _p, _title, label, _mode: (seen.append(label), False)))
    LaunchTab._prompt_2fa(tab, "ttr", "id", marker)
    _literal(seen[0], marker + "\n\nEnter your authenticator code:")


def test_screen_reader_gets_the_literal_words(qapp, marker):
    from utils.toonkit import a11y
    from utils.widget_text import set_tooltip
    widget = QWidget()
    words = marker + "\nTom & Jerry"
    set_tooltip(widget, words)
    assert a11y.name_of(widget) == words


def test_update_heading(qapp, marker):
    from utils.widgets.update_dialog import UpdateDialog
    dialog = UpdateDialog({"tag_name": marker}, local_version_string=marker)
    header, version = dialog.findChildren(QLabel)[:2]
    _literal_label(header, f"ToonTown MultiTool {marker} is available")
    _literal_label(version, f"You're on v{marker}")


def _fixed(expr):
    if isinstance(expr, ast.Constant):
        return True
    if isinstance(expr, ast.IfExp):
        return _fixed(expr.body) and _fixed(expr.orelse)
    return False


# Every switch to rich text and both callers of CardSurface's rich subtitle.
# Links and the warning are fixed copy. Other insertions are escaped or
# internal counts and palette colors. Exercise the escaped cases above.
_PLAIN_FORMATS = {"Qt.PlainText", "Qt.TextFormat.PlainText"}
_MARKUP = {
    ("tabs/credits_tab.py", "self.footer_links"),
    ("tabs/launch_tab.py", "self.link_label"),
    ("tabs/multitoon/_feature_popover.py", "self._tos_label"),
    ("utils/webpanels/window.py", "label"),
    ("utils/widgets/account_tile.py", "self.sub_label"),
    ("utils/widgets/picker_card.py", "self._sub_label"),
    ("utils/widgets/card_surface.py", "lbl"),
    ("utils/widgets/launch_section.py", "self.card.set_sub"),
    ("utils/widgets/settings_rows.py", "panel.set_sub"),
}


def _checked(expr):
    return _fixed(expr) or (isinstance(expr, ast.Call) and ast.unparse(expr.func) == "qt_text")


def _unsafe_sites(source, rel):
    tree = ast.parse(source)
    aliases = {a.asname: a.name for a in ast.walk(tree) if isinstance(a, ast.alias) and a.asname}

    def name(expr):
        last = ast.unparse(expr).split(".")[-1]
        return aliases.get(last, last)

    # A hand-built box must select PlainText before receiving any copy.
    plain_boxes = set()
    blocks = (body for node in ast.walk(tree) for _, body in ast.iter_fields(node)
              if isinstance(body, list) and body and isinstance(body[0], ast.stmt))
    for body in blocks:
        for i, first in enumerate(body):
            if not (isinstance(first, ast.Assign) and isinstance(first.value, ast.Call)
                    and name(first.value.func) == "QMessageBox" and len(first.targets) == 1
                    and len(first.value.args) <= 1 and not first.value.keywords):
                continue
            receiver = ast.unparse(first.targets[0])
            # A native window title does no rich-text layout.
            for statement in body[i + 1:]:
                line = ast.unparse(statement)
                if line.startswith(receiver + ".setWindowTitle("):
                    continue
                if any(line == f"{receiver}.setTextFormat({fmt})" for fmt in _PLAIN_FORMATS):
                    plain_boxes.add(first.value)
                break

    for n in ast.walk(tree):
        if isinstance(n, ast.ClassDef) and any(name(b) == "QLabel" for b in n.bases):
            init = next((m for m in n.body if isinstance(m, ast.FunctionDef) and m.name == "__init__"), None)
            if not init or not any(f"self.setTextFormat({fmt})" in ast.unparse(init)
                                   for fmt in _PLAIN_FORMATS):
                yield n.lineno, n.name
        if not isinstance(n, ast.Call):
            continue
        method = name(n.func)
        call = ast.unparse(n.func)
        if method == "QLabel" or (method == "QMessageBox" and n not in plain_boxes):
            yield n.lineno, call
        if not isinstance(n.func, ast.Attribute):
            continue
        owner = n.func.value
        if method == "setTextFormat" and (not n.args or ast.unparse(n.args[0]) not in _PLAIN_FORMATS):
            if (rel, ast.unparse(owner)) not in _MARKUP:
                yield n.lineno, call
        if method == "set_sub" and any(k.arg == "rich_text" for k in n.keywords):
            if (rel, call) not in _MARKUP:
                yield n.lineno, call
        if method == "setProperty" and n.args and isinstance(n.args[0], ast.Constant):
            if n.args[0].value in ("text", "toolTip"):
                yield n.lineno, call
        if ((name(owner) == "QMessageBox" and method in
             {"about", "critical", "information", "question", "warning"})
                or (name(owner) == "QInputDialog" and method.startswith("get"))):
            msg = n.args[2] if len(n.args) > 2 else next(
                (k.value for k in n.keywords if k.arg in ("text", "label")), None)
            if not _checked(msg):
                yield n.lineno, call
        if method in {"setToolTip", "showText", "setStatusTip", "setWhatsThis"}:
            if rel == "utils/widgets/launchpad/tray.py" and method == "setToolTip":
                continue  # Native QSystemTrayIcon always uses plain text.
            index = 1 if method == "showText" else -1
            text = n.args[index] if n.args and len(n.args) > index else None
            allowed = _fixed(text) if method == "setToolTip" else _checked(text)
            if not allowed:
                yield n.lineno, call


def test_external_text_uses_checked_widget_paths():
    root = Path(__file__).resolve().parents[1]
    paths = [root / "main.py"] + [p for d in ("services", "utils", "tabs")
                                  for p in (root / d).rglob("*.py")]
    issues = []
    for path in paths:
        rel = path.relative_to(root).as_posix()
        if rel == "utils/widget_text.py":
            continue
        source = path.read_text(encoding="utf-8")
        if any(term in source for term in ("QLabel", "ToolTip", "showText", "QMessageBox",
                                           "QInputDialog", "setStatusTip", "setWhatsThis",
                                           "setTextFormat", "setProperty", "rich_text")):
            issues.extend((rel, *issue) for issue in _unsafe_sites(source, rel))
    assert not issues, issues


@pytest.mark.parametrize("source", [
    "def make(): return QLabel('')",
    "labels = [QLabel()]",
    "return QtWidgets.QLabel()",
    "label = plain_label(); label.setTextFormat(Qt.RichText)",
    "box = QMessageBox(parent); box.setText(name)",
    "box = QMessageBox(); box.setText(name); box.setTextFormat(Qt.PlainText)",
    "QMessageBox.critical(parent, 'Error', msg)",
    "class Label(QtWidgets.QLabel): pass",
    "item.setToolTip(0, name)",
    "w.setToolTip(qt_text(name))",
    "w.setProperty('toolTip', name)",
    "w.setProperty('text', name)",
])
def test_guard_refuses_implicit_or_unreviewed_markup(source):
    assert list(_unsafe_sites(source, "utils/example.py"))


@pytest.mark.parametrize("fmt", ["Qt.PlainText", "Qt.TextFormat.PlainText"])
@pytest.mark.parametrize("title", ["", "box.setWindowTitle('Key trace')\n"])
def test_message_box_needs_a_plain_format_before_its_body(fmt, title):
    start = "box = QMessageBox()\n" + title
    plain = f"box.setTextFormat({fmt})\n"
    body = "box.setText(words)\n"
    assert not list(_unsafe_sites(start + plain + body, "utils/example.py"))
    assert list(_unsafe_sites(start + body + plain, "utils/example.py"))
    assert list(_unsafe_sites(start + plain.replace("PlainText", "AutoText") + body, "utils/example.py"))


def test_toon_hero_greeting_is_plain_before_the_first_update(qapp, marker):
    from utils.widgets.grandstand.toon.hero import ToonHeroStage
    hero = ToonHeroStage()
    hero.greeting.setText(marker)
    _literal_label(hero.greeting, marker)


def test_tooltip_description_tracks_updates_and_respects_explicit_copy(qapp, marker):
    from PySide6.QtGui import QAccessible
    from utils.webpanels.window import ElidedLabel
    label = ElidedLabel(11, "#fff")
    iface = QAccessible.queryAccessibleInterface(label)
    for text in ("Tom & Jerry", marker, ""):
        label.set_full_text(text)
        assert iface.text(QAccessible.Text.Description) == text
        assert label.accessibleDescription() == text
    label.setAccessibleDescription("Read the address")
    label.set_full_text(marker)
    assert iface.text(QAccessible.Text.Description) == "Read the address"
    _literal(label.toolTip(), marker)


@pytest.mark.parametrize("words", ["/home/me/My  Folder/x", "  indented", "a\tb", "  line\n    & <b>  "])
def test_tooltip_keeps_whitespace_in_both_rendering_and_readback(qapp, words):
    from utils.widget_text import set_tooltip, tooltip_words
    widget = QWidget()
    set_tooltip(widget, words)
    _literal(widget.toolTip(), words)
    assert tooltip_words(widget) == words == widget.accessibleDescription()
