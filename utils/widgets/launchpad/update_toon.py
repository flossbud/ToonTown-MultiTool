"""The update sheet and the What's new sheet in the toon look.

Both are single-page sheets in the window's centred SheetHost, so one sheet
is up at a time and Esc, the close key and the scrim close them as they do
Settings. `ToonUpdateSheets` is what the window talks to; it has the calls
and signals of the Roll Call UpdateSheetHost it replaces.

* The update sheet draws an UpdateFlow's current view(): the headline on
  the plate, the status line, the release's highlights, a meter for the
  download, and the view's actions as keys. The flow decides everything;
  a key only calls the flow method the view names.
* What's new lists a release's highlights on one page, numbered, with the
  count of bug fixes, "Release notes" and "Got it".
"""
from __future__ import annotations

from PySide6.QtCore import QObject, QRect, QSize, Qt, Signal
from PySide6.QtWidgets import QSizePolicy, QWidget

from utils import toonkit as tk
from utils.toonkit import fonts, look, paint
from utils.toonkit import tokens as T

look.register("update")

UPDATE, WHATS_NEW = "update", "whats_new"
UPDATE_TITLE = "Update"
WHATS_NEW_TITLE = "What’s new"
ART_UPDATE, ART_WHATS_NEW = 2, 4
HIGHLIGHTS_HEAD = "In this version"
KEY_GAP = 8
FOOT_PAD = (12, 4)                  # above the keys (under the rule), below them
ITEM_PAD = 10
ITEM_GAP = 12                       # between the number and the words
METER_PAD = 12                      # above and below the download meter
NOTE_PAD = 10                       # under a note, before the keys' rule


class StatusLine(tk.ToonWidget):
    """The page header's second line; red when something went wrong."""

    def __init__(self, parent=None, is_dark: bool | None = None):
        super().__init__(parent, is_dark)
        self._text, self._bad = "", False
        self._font = fonts.ui(12, 600)

    def text(self) -> str:
        return self._text

    def is_bad(self) -> bool:
        return self._bad

    def set_text(self, text: str, bad: bool = False) -> None:
        self._text, self._bad = text, bool(bad)
        self.setAccessibleName(text)
        self.update()

    def sizeHint(self) -> QSize:                       # noqa: N802
        return QSize(200, 17)

    def paintEvent(self, _e) -> None:
        p = self.painter()
        paint.text_line(p, self.box(), self._text, self._font,
                        self.t.danger_text if self._bad else self.t.tx)
        p.end()


class Highlight(tk.ToonWidget):
    """One thing a release brings: its number, its title, a line about it."""

    def __init__(self, number: int, title: str, text: str = "", parent=None,
                 is_dark: bool | None = None):
        super().__init__(parent, is_dark)
        self.num = tk.NumKey(number, T.keyset(number), parent=self, is_dark=self._dark)
        self._title = paint.Wrapped(title, fonts.ui(13.5, 700), 1.3)
        self._text = paint.Wrapped(text, fonts.ui(12.5, 400), 1.4) if text else None
        policy = QSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)
        self.setAccessibleName(title + (". " + text if text else ""))

    def title(self) -> str:
        return self._title.text

    def text(self) -> str:
        return self._text.text if self._text is not None else ""

    def _words_left(self) -> int:
        return self.num.sizeHint().width() + ITEM_GAP

    def _words_height(self, width: int) -> int:
        room = max(1, width - self._words_left())
        h = self._title.layout(room)
        if self._text is not None:
            h += 2 + self._text.layout(room)
        return h

    def height_for(self, width: int) -> int:
        return T.BORDER + 2 * ITEM_PAD + max(self.num.sizeHint().height(),
                                             self._words_height(width))

    def hasHeightForWidth(self) -> bool:               # noqa: N802
        return True

    def heightForWidth(self, width: int) -> int:       # noqa: N802
        return self.height_for(width)

    def sizeHint(self) -> QSize:                       # noqa: N802
        w = self.width() if self.width() > 0 else 400
        return QSize(w, self.height_for(w))

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        hint = self.num.sizeHint()
        self.num.setGeometry(QRect(0, T.BORDER + ITEM_PAD, hint.width(), hint.height()))

    def paintEvent(self, _e) -> None:
        t = self.t
        p = self.painter()
        box = self.box()
        paint.dashed_rule(p, box.left(), box.right(), box.top(), t.ln)
        room = max(1, int(box.width()) - self._words_left())
        words = self._words_height(self.width())
        inner = self.height() - T.BORDER - 2 * ITEM_PAD
        y = T.BORDER + ITEM_PAD + max(0, (inner - words) // 2)
        h = self._title.layout(room)
        self._title.draw(p, self._words_left(), y, t.tx)
        if self._text is not None:
            self._text.layout(room)
            self._text.draw(p, self._words_left(), y + h + 2, t.tx2)
        p.end()


class Actions(tk.ToonWidget):
    """A page's keys behind a dashed rule: the quiet one on the left, the
    others on the right with the main key last."""

    def __init__(self, parent=None, is_dark: bool | None = None):
        super().__init__(parent, is_dark)
        self._left: list[tk.SoftKey] = []
        self._right: list[tk.SoftKey] = []
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def add(self, text: str, tone: str = "plain", left: bool = False,
            icon: str | None = None) -> tk.SoftKey:
        key = tk.SoftKey(text, tone, icon=icon, parent=self, is_dark=self._dark)
        (self._left if left else self._right).append(key)
        key.show()
        self._place()
        return key

    def keys(self) -> list[tk.SoftKey]:
        return self._left + self._right

    def sizeHint(self) -> QSize:                       # noqa: N802
        return QSize(300, T.BORDER + FOOT_PAD[0] + T.H_KEY + T.LIP_KEY + FOOT_PAD[1])

    minimumSizeHint = sizeHint                         # noqa: N815

    def _place(self) -> None:
        y = T.BORDER + FOOT_PAD[0]
        x = 0
        for key in self._left:
            hint = key.sizeHint()
            key.setGeometry(QRect(x, y, hint.width(), hint.height()))
            x += hint.width() + KEY_GAP
        x = self.width()
        for key in reversed(self._right):
            hint = key.sizeHint()
            x -= hint.width()
            key.setGeometry(QRect(x, y, hint.width(), hint.height()))
            x -= KEY_GAP

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        self._place()

    def paintEvent(self, _e) -> None:
        p = self.painter()
        box = self.box()
        paint.dashed_rule(p, box.left(), box.right(), box.top(), self.t.ln)
        p.end()


class _Spacer(QWidget):
    """Fixed room between two items of the page."""

    def __init__(self, height: int):
        super().__init__()
        self._h = int(height)
        self.setFixedHeight(self._h)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)

    def sizeHint(self) -> QSize:                       # noqa: N802
        return QSize(0, self._h)


class _OnePage(tk.SheetFrame):
    """A sheet with one page whose rows are rebuilt for what it shows."""

    def __init__(self, title: str, is_dark: bool | None = None):
        super().__init__(title, None, is_dark)
        self.body = tk.Page("", "", tabbed=False, is_dark=self._dark)
        self.status = StatusLine(is_dark=self._dark)
        self.body.set_header_widget(self.status)
        self.set_page(self.body)
        self.set_fit(True)
        self.actions: Actions | None = None
        self.primary: tk.SoftKey | None = None

    def _clear(self) -> None:
        stack = self.body.rows
        for widget in stack.items():
            stack.remove(widget)
            widget.hide()
            widget.deleteLater()
        self.actions = self.primary = None

    def texts(self) -> list[str]:
        """Everything the sheet says, top to bottom (tests, accessibility)."""
        out = [self.status.text(), self.body.title(), self.body.description()]
        for widget in self.body.rows.items():
            if isinstance(widget, Highlight):
                out += [widget.title(), widget.text()]
            elif isinstance(widget, tk.Meter):
                out += [widget.label(), widget.tail()]
            elif isinstance(widget, Actions):
                out += [k.text() for k in widget.keys()]
            elif isinstance(widget, tk.SectionHead):
                out.append(widget.title())
            elif isinstance(widget, tk.Note):
                out.append(widget.text())
        return [s for s in out if s]


class ToonUpdateSheet(_OnePage):
    """One state of an update: offer, downloading, paused, ready, in game."""

    def __init__(self, is_dark: bool | None = None):
        super().__init__(UPDATE_TITLE, is_dark)
        self._flow = None
        self._key = ""
        self.meter: tk.Meter | None = None      # None while only an offer is shown

    def set_flow(self, flow) -> None:
        self._flow = flow

    def view_key(self) -> str:
        return self._key

    def render(self, view, animate: bool = True) -> bool:
        """Draw `view`. Returns True when it is another state than before
        (the rows were rebuilt), False when only its numbers moved."""
        fresh = view.key != self._key
        self.status.set_text(view.micro, view.micro_bad)
        if fresh:
            self._key = view.key
            self.body.set_header(view.headline, view.body)
            self._clear()
            if view.highlights:
                self.body.add(tk.SectionHead(HIGHLIGHTS_HEAD, first=True, is_dark=self._dark))
                for i, title in enumerate(view.highlights, start=1):
                    self.body.add(Highlight(i, title, is_dark=self._dark))
            if view.key == "offer":             # nothing is under way yet: words only
                self.meter = None
                if view.floor_label:
                    self.body.add(tk.Note(view.floor_label, is_dark=self._dark))
                    self.body.add(_Spacer(NOTE_PAD))
            else:
                self.body.add(_Spacer(METER_PAD))
                self.meter = tk.Meter(view.floor_label, view.floor_tail, view.fraction,
                                      is_dark=self._dark)
                self.meter.set_bad(view.floor_bad)
                self.body.add(self.meter)
                self.body.add(_Spacer(METER_PAD))
            self.actions = Actions(is_dark=self._dark)
            if view.link is not None:
                self.actions.add(view.link[0], left=True).clicked.connect(
                    self._action(view.link[1]))
            if view.secondary is not None:
                self.actions.add(view.secondary[0]).clicked.connect(
                    self._action(view.secondary[1]))
            if view.primary is not None:
                self.primary = self.actions.add(view.primary[0], "primary")
                self.primary.clicked.connect(self._action(view.primary[1]))
            self.body.add(self.actions)
            if animate and self.isVisible():
                self.body.rows.play_in()
                if view.hop:
                    self.bop()
        elif isinstance(self.meter, tk.Meter):
            self.meter.set_text(view.floor_label, view.floor_tail)
            self.meter.set_bad(view.floor_bad)
            self.meter.set_fraction(view.fraction, animate=animate)
        return fresh

    def _action(self, name: str):
        def run() -> None:
            method = getattr(self._flow, name, None)
            if method is not None:
                method()
        return run


class ToonWhatsNewSheet(_OnePage):
    """What a release brought, on one page."""

    open_url = Signal(str)
    done = Signal()

    def __init__(self, is_dark: bool | None = None):
        super().__init__(WHATS_NEW_TITLE, is_dark)
        self._url = ""

    def render(self, notes, release_url: str = "") -> None:
        self._url = release_url
        count = len(notes.highlights)
        self.status.set_text(f"{count} new thing" + ("" if count == 1 else "s"))
        self.body.set_header(f"New in {notes.version}", "")
        self._clear()
        for i, highlight in enumerate(notes.highlights, start=1):
            self.body.add(Highlight(i, highlight.title, highlight.text, is_dark=self._dark))
        more = notes.more_text()
        if more:
            self.body.add(tk.Note(more, is_dark=self._dark))
            self.body.add(_Spacer(NOTE_PAD))
        self.actions = Actions(is_dark=self._dark)
        if release_url:
            self.actions.add("Release notes", icon="external").clicked.connect(
                lambda: self.open_url.emit(self._url))
        self.primary = self.actions.add("Got it", "primary")
        self.primary.clicked.connect(self.done)
        self.body.add(self.actions)


class ToonUpdateSheets(QObject):
    """The update sheet and What's new, for a window with a toon SheetHost.
    Same calls and signals as the UpdateSheetHost it stands in for."""

    opened = Signal(str)          # UPDATE | WHATS_NEW
    closed = Signal(str)
    open_url = Signal(str)

    def __init__(self, host: tk.SheetHost, heads=None, parent: QObject | None = None):
        super().__init__(parent if parent is not None else host)
        self._host = host
        self._heads = heads                     # () -> the player's own toon heads
        self._flow = None
        self._shown = ""                        # the mode that is up, or ""
        self.update_frame = ToonUpdateSheet(is_dark=host._dark)
        self.whats_new_frame = ToonWhatsNewSheet(is_dark=host._dark)
        self.whats_new_frame.open_url.connect(self.open_url)
        self.whats_new_frame.done.connect(self.hide_sheet)
        for frame in (self.update_frame, self.whats_new_frame):
            frame.hide()
        host.opened.connect(self._on_host_opened)
        host.closed.connect(self._on_host_closed)

    # ── as UpdateSheetHost ──────────────────────────────────────────────
    def set_flow(self, flow) -> None:
        self._flow = flow
        self.update_frame.set_flow(flow)
        flow.changed.connect(self._on_flow_changed)

    def is_open(self) -> bool:
        return bool(self.mode())

    def mode(self) -> str:
        current = self._host.current()
        if current is self.update_frame:
            return UPDATE
        if current is self.whats_new_frame:
            return WHATS_NEW
        return ""

    def frames(self) -> tuple:
        return (self.update_frame, self.whats_new_frame)

    def apply_theme(self, is_dark: bool) -> None:
        for frame in self.frames():
            frame.apply_theme(is_dark)

    def show_update(self) -> None:
        """Open on the flow's current state (or switch to it)."""
        view = self._flow.view() if self._flow is not None else None
        if view is None:
            return
        was_open = self.mode() == UPDATE
        self.update_frame.render(view, animate=was_open)
        if not was_open:
            self._open(self.update_frame, ART_UPDATE)
        else:
            self._host.refit()

    def show_whats_new(self, notes, release_url: str = "") -> None:
        if notes is None or not notes:
            return
        self.whats_new_frame.render(notes, release_url)
        if self.mode() != WHATS_NEW:
            self._open(self.whats_new_frame, ART_WHATS_NEW)
        else:
            self._host.refit()

    def hide_sheet(self) -> None:
        if self.is_open():
            self._host.close()

    def toggle_update(self) -> None:
        if self.mode() == UPDATE:
            self.hide_sheet()
        else:
            self.show_update()

    def texts(self) -> list[str]:
        mode = self.mode()
        frame = self.whats_new_frame if mode == WHATS_NEW else self.update_frame
        return frame.texts()

    def page(self) -> int:
        return 0                                # What's new is one page here

    # ── internals ───────────────────────────────────────────────────────
    def _open(self, frame: _OnePage, art_index: int) -> None:
        own = self._heads() if self._heads is not None else []
        image, crop = tk.art.head_for(art_index, own)
        frame.sticker.set_head(image, crop)
        self._host.open(frame)
        if frame.primary is not None:           # Enter takes the main key
            frame.primary.setFocus(Qt.OtherFocusReason)

    def _on_flow_changed(self) -> None:
        if self.mode() != UPDATE:
            return
        view = self._flow.view()
        if view is None:
            self.hide_sheet()
            return
        if self.update_frame.render(view, animate=True):
            self._host.refit()
            if self.update_frame.primary is not None:
                self.update_frame.primary.setFocus(Qt.OtherFocusReason)

    def _on_host_opened(self, frame: QWidget) -> None:
        was, now = self._shown, self.mode()
        self._shown = now
        if was and was != now:                  # another sheet took its place
            self.closed.emit(was)
        if now and now != was:
            self.opened.emit(now)

    def _on_host_closed(self, frame: QWidget) -> None:
        was, self._shown = self._shown, ""
        if was:
            self.closed.emit(was)
