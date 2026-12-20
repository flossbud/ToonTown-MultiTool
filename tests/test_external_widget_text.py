"""A name, page path or error message must never load a picture through Qt."""
import ast
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QImage, QTextDocument
from PySide6.QtWidgets import QLabel, QMessageBox, QWidget


@pytest.fixture
def marker(tmp_path):
    image = QImage(40, 300, QImage.Format.Format_RGB32)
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


def _one_line(label, expected):
    assert label.text() == expected
    assert QLabel.sizeHint(label).height() < 80
    assert label.textFormat() == Qt.TextFormat.PlainText


def test_encoded_address_and_popped_title(qapp, marker):
    from utils.webpanels.sites import site
    from utils.webpanels.window import PoppedWindow, address_line
    url = QUrl("https://site.example/" + bytes(QUrl.toPercentEncoding(marker, b"/")).decode())
    text = address_line(url)
    assert text == "site.example/" + marker
    window = PoppedWindow(site("toonhq"))
    window.set_toon(marker)
    _one_line(window.title.name, window.toon_title())
    label = window.title.address
    label.resize(4000, 20)
    window.set_address(text)
    _one_line(label, text)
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
    label.resize(4000, 20)
    write(marker)
    if kind != "path":  # picker path is drawn with QPainter
        _one_line(label, marker)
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
        label.resize(4000, 30)
    card._set_identity_labels()
    _one_line(card.name, marker)
    _one_line(card.user, marker)
    card._set_footer_text(marker, marker + "\n" + marker, width=4000)
    _one_line(card.footer, marker)
    _literal(card.footer.toolTip(), marker + "\n" + marker)
    if layout == "toon":
        _literal(card.toolTip(), card._portrait_tooltip())


def test_sheet_and_account(qapp, marker):
    from utils.widgets.account_tile import AccountTile
    from utils.widgets.grandstand.sheet import SheetHeader
    sheet = SheetHeader()
    sheet.set_copy(marker, marker)
    _one_line(sheet.title, marker.upper())
    _one_line(sheet.subtitle, marker)
    tile = AccountTile("ttr", 0)
    tile._identity = dict(name="Test", is_set=True, username=marker)
    tile._render_identity()
    _literal(tile.sub_label.text(), marker)


def test_compat_picker_subtitle_and_badge(qapp, marker):
    from utils.widgets.picker_card import PickerCard
    card = PickerCard(chip_slug="proton", name=marker, sub=marker)
    _one_line(card._name_label, marker)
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
    _one_line(info, marker)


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
    from utils.widget_text import qt_text
    widget = QWidget()
    words = marker + "\nTom & Jerry"
    widget.setToolTip(qt_text(words))
    assert a11y.name_of(widget) == words


def test_update_heading(qapp, marker):
    from utils.widgets.update_dialog import UpdateDialog
    dialog = UpdateDialog({"tag_name": marker}, local_version_string=marker)
    header, version = dialog.findChildren(QLabel)[:2]
    _one_line(header, f"ToonTown MultiTool {marker} is available")
    _one_line(version, f"You're on v{marker}")


def _fixed(expr):
    if isinstance(expr, ast.Constant):
        return True
    if isinstance(expr, ast.IfExp):
        return _fixed(expr.body) and _fixed(expr.orelse)
    return False


# The only labels constructed with a constant and then given dynamic
# markup. A fixed project link and two escaped subtitles tested above.
_MARKUP = {
    ("tabs/launch_tab.py", "self.link_label"),
    ("utils/widgets/account_tile.py", "self.sub_label"),
    ("utils/widgets/picker_card.py", "self._sub_label"),
}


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
        if not any(term in source for term in ("QLabel", "ToolTip", "showText", "QMessageBox",
                                               "QInputDialog", "setStatusTip", "setWhatsThis",
                                               "setInformativeText")):
            continue
        tree = ast.parse(source)
        written = {ast.unparse(n.func.value) for n in ast.walk(tree)
                   if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                   and n.func.attr == "setText" and n.args and not _fixed(n.args[0])}
        for n in ast.walk(tree):
            # Include labels created empty and populated later.
            if (isinstance(n, (ast.Assign, ast.AnnAssign)) and isinstance(n.value, ast.Call)
                    and ast.unparse(n.value.func).split(".")[-1] == "QLabel"):
                for target in n.targets if isinstance(n, ast.Assign) else [n.target]:
                    name = ast.unparse(target)
                    if name in written and (rel, name) not in _MARKUP:
                        issues.append((rel, n.lineno, name))
            if isinstance(n, ast.ClassDef) and any(ast.unparse(b) == "QLabel" for b in n.bases):
                if "setTextFormat(Qt.PlainText)" not in ast.unparse(n):
                    issues.append((rel, n.lineno, n.name))
            if isinstance(n, ast.FunctionDef):
                # An informative label follows its message box's text format.
                body = ast.unparse(n)
                if ".setInformativeText(" in body and ".setTextFormat(Qt.PlainText)" not in body:
                    issues.append((rel, n.lineno, n.name))
            if not isinstance(n, ast.Call) or not n.args:
                continue
            call = ast.unparse(n.func)
            if call in {"QMessageBox.warning", "QMessageBox.information", "QMessageBox.question",
                        "QInputDialog.getText"}:
                if not _fixed(n.args[2]) and not ast.unparse(n.args[2]).startswith("qt_text("):
                    issues.append((rel, n.lineno, call))
            method = call.split(".")[-1]
            if method not in {"setToolTip", "showText", "QLabel", "setStatusTip", "setWhatsThis"}:
                continue
            if rel == "utils/widgets/launchpad/tray.py" and method == "setToolTip":
                continue  # QSystemTrayIcon uses the native plain-text API.
            arg = n.args[1 if method == "showText" else 0]
            if _fixed(arg):
                continue
            if method != "QLabel" and isinstance(arg, ast.Call) and ast.unparse(arg.func) == "qt_text":
                continue
            issues.append((rel, n.lineno, ast.unparse(n.func)))
    assert not issues, issues


def test_toon_hero_greeting_is_plain_before_the_first_update(qapp, marker):
    from utils.widgets.grandstand.toon.hero import ToonHeroStage
    hero = ToonHeroStage()
    hero.greeting.setText(marker)
    _one_line(hero.greeting, marker)
