"""The Keysets sheet in the toon look, for the centred SheetHost.

A game tab each for Toontown Rewritten and Corporate Clash. A page per game:
the game's name on the plate, the count line, one row per keyset (grip,
number in the set's colour, the five movement caps, pencil / eye / trash),
the dashed "New keyset" key and a note.

The pencil opens the editor under its row: the Movement cross and the grid
of the game's other actions, as tall caps. Click one (or press Enter on it)
and press the key it should become; Esc cancels. One editor is open at a
time. A row is dragged to renumber (the kit's RowStack drag, as Accounts:
anywhere but its keys, or at once by its grip; it follows the pointer and
the others make room), or moved with Alt + Up / Down; whatever changes the
list (a drag, a new set, a delete, an editor opening) slides the rows that
stay from where they were to where they are.

The rules (keyset 1 stays first and cannot be deleted, one set stays on the
strips, conflicts, the lock while the game's own file drives keyset 1) are
keysets_model's, shared with the sheet this replaces.
"""
from __future__ import annotations

import weakref
from typing import Callable

from PySide6.QtCore import QPoint, QRect, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QApplication, QSizePolicy, QWidget

from utils.widget_text import qt_text
from utils import logical_actions
from utils import toonkit as tk
from utils.asset_paths import asset_path
from utils.toonkit import fonts, look, paint
from utils.toonkit import tokens as T
from utils.widgets.keysets.game_meta import GAME_META
from utils.widgets.keysets.movement_key_field import MovementKeyField
from utils.widgets.keysets.rules import CONFLICT_TEXT
from utils.widgets.launchpad import keysets_model as model
from utils.widgets.launchpad.keysets_model import FOOTER, GAMES, ROW_CAPS, SUB, TITLE

look.register("keysets")

LOGO = {"ttr": "ttr.png", "cc": "cc.png"}
KEYSET_1_FIXED = "Keyset 1 cannot be modified or deleted"
ROW_PAD = 10                        # above and below a row's keys
ROW_GAP = 10                        # between the pieces of a row
CAP_GAP = 4
PANEL_MARGIN = (2, 14)              # an open editor: above, below
GROUP_GAP = 24                      # between the cross and the grid
HEAD_GAP = 7                        # under a group's heading
HEAD_H = 14
KEY_ROW_GAP = 6
KEY_COL_GAP = 8
MOVE_GAP = 6
NOTE_GAP = 10
ADD_MARGIN = (4, 14)                # the "New keyset" key: above, below
EDIT_HINT = "Click a key, then press the new one. Esc cancels."
MOVE_HEAD = "Move"
ACTIONS_HEAD = "Jump and shortcuts"
SHORT_LABEL = {"action": "Action"}  # under a cap; the full name is its tooltip


def _short_label(action: str) -> str:
    return SHORT_LABEL.get(action, model.action_label(action))


class _CountLine(tk.ToonWidget):
    """The page header's second line: how many sets, shown and hidden."""

    def __init__(self, parent=None, is_dark: bool | None = None):
        super().__init__(parent, is_dark)
        self._text = ""
        self._font = fonts.ui(12, 600)

    def text(self) -> str:
        return self._text

    def set_text(self, text: str) -> None:
        self._text = text
        self.setAccessibleName(text)
        self.update()

    def sizeHint(self) -> QSize:                       # noqa: N802
        return QSize(200, 17)

    def paintEvent(self, _e) -> None:
        p = self.painter()
        paint.text_line(p, self.box(), self._text, self._font, self.t.tx)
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


class KeysetRow(tk.ToonWidget):
    """One keyset on the page."""

    edit_clicked = Signal(str)
    hide_clicked = Signal(str)
    delete_clicked = Signal(str)
    move_requested = Signal(str, int)            # Alt + Up / Down
    # A list item ("Keyset 2"); the keys that move it, from any key in the
    # row, are its description (the grip is for the pointer).
    a11y_role = tk.a11y.Role.ListItem

    def __init__(self, view: model.SetView, is_open: bool = False, parent=None,
                 is_dark: bool | None = None):
        super().__init__(parent, is_dark)
        self.view = view
        self.set_id = view.id
        self.number = view.number
        self.hidden = view.hidden
        n = view.number
        self.grip = tk.Grip(view.can_drag,
                            "Drag to renumber" if view.can_drag
                            else KEYSET_1_FIXED,
                            parent=self, is_dark=self._dark)
        self.num = tk.NumKey(n, T.keyset(n), parent=self, is_dark=self._dark)
        self.num.set_hidden(view.hidden)
        self.caps: list[tk.KeyCap] = []
        for action in ROW_CAPS:
            cap = tk.KeyCap(model.cap_text(view.keys.get(action)), model.action_label(action),
                            parent=self, is_dark=self._dark)
            cap.set_tone(model.tone_of(view, action))
            if view.hidden:
                cap.setToolTip(qt_text(f"{model.action_label(action)} · Hidden from strips"))
                cap.set_dim(T.CAPS_HIDDEN)
            self.caps.append(cap)
        self.edit_key = tk.IconKey("pencil", icon_px=15, tooltip="Edit bindings",
                                   parent=self, is_dark=self._dark)
        self.edit_key.setAccessibleName(f"Edit bindings for keyset {n}")
        self.edit_key.set_on(is_open)
        self.hide_key = tk.IconKey(
            "eye_off" if view.hidden else "eye", icon_px=15,
            tooltip="Show on strips" if view.hidden else "Hide from strips",
            parent=self, is_dark=self._dark)
        self.hide_key.setAccessibleName(
            f"{'Show' if view.hidden else 'Hide'} keyset {n} on strips")
        self.hide_key.setEnabled(view.can_hide)
        self.delete_key = tk.IconKey("trash", icon_px=15, danger_hover=True,
                                     tooltip="Delete keyset", parent=self, is_dark=self._dark)
        self.delete_key.setAccessibleName(f"Delete keyset {n}")
        self.delete_key.setEnabled(view.can_delete)
        if not view.can_delete:
            self.delete_key.setToolTip(qt_text(KEYSET_1_FIXED))
        self.edit_key.clicked.connect(lambda: self.edit_clicked.emit(self.set_id))
        self.hide_key.clicked.connect(lambda: self.hide_clicked.emit(self.set_id))
        self.delete_key.clicked.connect(lambda: self.delete_clicked.emit(self.set_id))
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setAccessibleName(f"Keyset {n}" + (", hidden from strips" if view.hidden else ""))
        if view.can_drag:
            self.setAccessibleDescription("Alt + Up or Alt + Down changes its number.")
        self._place()

    def is_open(self) -> bool:
        return self.edit_key.is_on()

    def keyPressEvent(self, e) -> None:
        if e.modifiers() & Qt.AltModifier and e.key() in (Qt.Key_Up, Qt.Key_Down):
            self.move_requested.emit(self.set_id, -1 if e.key() == Qt.Key_Up else 1)
            e.accept()
            return
        super().keyPressEvent(e)

    def height_for(self, _width: int) -> int:
        return T.BORDER + ROW_PAD + T.H_KEY + ROW_PAD

    def sizeHint(self) -> QSize:                       # noqa: N802
        return QSize(max(300, self.width()), self.height_for(0))

    minimumSizeHint = sizeHint                         # noqa: N815

    def _place(self) -> None:
        top = T.BORDER + ROW_PAD
        x = 0
        for piece in (self.grip, self.num):
            hint = piece.sizeHint()
            piece.setGeometry(QRect(x, top, hint.width(), hint.height()))
            x += hint.width() + ROW_GAP
        for cap in self.caps:
            hint = cap.sizeHint()
            cap.setGeometry(QRect(x, top + (T.H_KEY - T.H_CAP) // 2, hint.width(), hint.height()))
            x += hint.width() + CAP_GAP
        right = self.width()
        for key in (self.delete_key, self.hide_key, self.edit_key):
            hint = key.sizeHint()
            right -= hint.width()
            key.setGeometry(QRect(right, top, hint.width(), hint.height()))
            right -= ROW_GAP

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        self._place()

    def paintEvent(self, _e) -> None:
        p = self.painter()
        box = self.box()
        paint.dashed_rule(p, box.left(), box.right(), box.top(), self.t.ln)
        p.end()


class BindBoard(tk.ToonWidget):
    """The inside of a keyset's editor: the Movement cross, the grid of the
    game's other actions, and what is wrong with the set, if anything."""

    key_clicked = Signal(str)                   # action
    key_captured = Signal(str, str)             # action, key name
    listening_ended = Signal()
    # A key pressed while one of its caps has the focus is ours (a key to
    # bind), never a toon's: the key router's text focus gate reads this
    # (utils/text_focus.takes_text).
    takes_keys = True

    def __init__(self, view: model.SetView, game: str, parent=None,
                 is_dark: bool | None = None):
        super().__init__(parent, is_dark)
        self.view = view
        self._head_font = fonts.ui(10.5, 700, 0.08 * 10.5)
        actions = logical_actions.actions_for(game)
        self.move_actions = [a for a in model.MOVE_ACTIONS if a in actions]
        self.other_actions = [a for a in actions if a not in self.move_actions]
        self.keys: dict[str, tk.BindKey] = {}
        for action in self.move_actions + self.other_actions:
            key = tk.BindKey(_short_label(action), model.cap_text(view.keys.get(action)),
                             reader=MovementKeyField.key_of, parent=self, is_dark=self._dark)
            key.set_tone(model.tone_of(view, action))
            if view.locked:
                key.set_locked(True, model.LOCK_TIP)
            else:
                key.setToolTip(qt_text(f"{model.action_label(action)}: click, then press a key"))
            key.clicked.connect(lambda a=action: self.key_clicked.emit(a))
            key.captured.connect(lambda name, a=action: self.key_captured.emit(a, name))
            key.cancelled.connect(self.listening_ended)
            self.keys[action] = key
        self._lines: list[tuple[str, paint.Wrapped]] = []
        note_font = fonts.ui(11.5, 600)
        if view.conflicts:
            self._lines.append(("conflict", paint.Wrapped(CONFLICT_TEXT, note_font, 1.4)))
        for note in view.notes:
            self._lines.append(("warn", paint.Wrapped(note, note_font, 1.4)))
        policy = QSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)

    # ── what it says ────────────────────────────────────────────────────
    def notes(self) -> list[tuple[str, str]]:
        return [(tone, w.text) for tone, w in self._lines]

    def listening(self) -> str | None:
        return next((a for a, k in self.keys.items() if k.is_listening()), None)

    def listen(self, action: str | None) -> None:
        """Make `action`'s key the one that waits for a key press; None
        stops whichever does."""
        for a, key in self.keys.items():
            key.set_listening(a == action)

    def play_in(self) -> None:
        for i, key in enumerate(self.keys.values()):
            key.play_in(i)

    # ── geometry ────────────────────────────────────────────────────────
    def _key_h(self) -> int:
        return next(iter(self.keys.values())).sizeHint().height() if self.keys else 0

    def _move_w(self) -> int:
        return 3 * T.BIND_W + 2 * MOVE_GAP

    def _grid_rows(self) -> int:
        return (len(self.other_actions) + 2) // 3

    def _keys_height(self) -> int:
        kh = self._key_h()
        rows = max(2, self._grid_rows())
        return HEAD_H + HEAD_GAP + rows * kh + (rows - 1) * KEY_ROW_GAP

    def height_for(self, width: int) -> int:
        h = self._keys_height()
        for _tone, text in self._lines:
            h += NOTE_GAP + text.layout(max(1, width))
        return h

    def hasHeightForWidth(self) -> bool:               # noqa: N802
        return True

    def heightForWidth(self, width: int) -> int:       # noqa: N802
        return self.height_for(width)

    def sizeHint(self) -> QSize:                       # noqa: N802
        w = self.width() if self.width() > 0 else 440
        return QSize(w, self.height_for(w))

    def _place(self) -> None:
        kh = self._key_h()
        top = HEAD_H + HEAD_GAP
        step = kh + KEY_ROW_GAP
        cross = {"forward": (1, 0), "left": (0, 1), "reverse": (1, 1), "right": (2, 1)}
        for action in self.move_actions:
            col, row = cross[action]
            self.keys[action].setGeometry(QRect(col * (T.BIND_W + MOVE_GAP), top + row * step,
                                                T.BIND_W, kh))
        left = self._move_w() + GROUP_GAP
        room = max(3 * 40, self.width() - left)
        col_w = (room - 2 * KEY_COL_GAP) // 3
        for i, action in enumerate(self.other_actions):
            col, row = i % 3, i // 3
            self.keys[action].setGeometry(QRect(left + col * (col_w + KEY_COL_GAP),
                                                top + row * step, col_w, kh))

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        self._place()

    def paintEvent(self, _e) -> None:
        t = self.t
        p = self.painter()
        box = self.box()
        p.setFont(self._head_font)
        p.setPen(t.tx2)
        p.drawText(QRect(0, 0, self._move_w(), HEAD_H), Qt.AlignLeft | Qt.AlignVCenter,
                   MOVE_HEAD.upper())
        left = self._move_w() + GROUP_GAP
        p.drawText(QRect(left, 0, max(1, int(box.width()) - left), HEAD_H),
                   Qt.AlignLeft | Qt.AlignVCenter, ACTIONS_HEAD.upper())
        p.setPen(Qt.NoPen)
        y = self._keys_height()
        for tone, text in self._lines:
            y += NOTE_GAP
            h = text.layout(max(1, int(box.width())))
            text.draw(p, 0, y, t.danger_text if tone == "conflict"
                      else (t.warn if self._dark else t.warn_edge))
            y += h
        p.end()


class GamePage(tk.Page):
    """One game's keysets."""

    def __init__(self, game: str, parent=None, is_dark: bool | None = None):
        super().__init__(GAME_META[game].title, SUB, parent=parent, is_dark=is_dark)
        self.game = game
        self.count = _CountLine(is_dark=self._dark)
        self.set_header_widget(self.count)
        self.keyset_rows: list[KeysetRow] = []
        self.panel: tk.EditPanel | None = None
        self.board: BindBoard | None = None
        self.done_key: tk.SoftKey | None = None
        self.detect_key: tk.SoftKey | None = None
        self.add_key = tk.AddKey("New keyset", is_dark=self._dark)
        self.note = tk.Note(FOOTER, is_dark=self._dark)
        self._above_add = _Spacer(ADD_MARGIN[0])
        self._below_add = _Spacer(ADD_MARGIN[1])

    def row(self, set_id: str) -> KeysetRow | None:
        return next((r for r in self.keyset_rows if r.set_id == set_id), None)


class ToonKeysetsSheet(tk.SheetFrame):
    """Keysets, for the toon SheetHost: host.open(sheet)."""

    TITLE = TITLE
    game_changed = Signal(str)
    _km_changed = Signal()

    def __init__(self, keymap_manager, settings_manager=None, game: str = "ttr",
                 is_dark: bool | None = None,
                 default_locked: Callable[[str], bool] | None = None, parent=None):
        super().__init__(TITLE, parent, is_dark)
        self._km = keymap_manager
        self._sm = settings_manager
        self._game = game if game in GAMES else "ttr"
        if default_locked is None:
            from utils.widgets.keysets.rules import default_set_locked
            default_locked = lambda g, sm=settings_manager: default_set_locked(g, sm)  # noqa: E731
        self._default_locked = default_locked
        self._open: dict[str, str | None] = {g: None for g in GAMES}    # game -> set id
        self._leaving: dict[str, Callable[[], None]] = {}   # set id -> finish its delete
        self._pop_after: str | None = None      # a set whose number pops in the next rebuild
        self._own_heads: list = []
        self._built = {g: False for g in GAMES}

        self.set_tabs([tk.Tab(g, GAME_META[g].short, logo=QPixmap(asset_path(LOGO[g])),
                              accessible=f"{GAME_META[g].title} keysets") for g in GAMES],
                      current=self._game)
        self._pages_by_game: dict[str, GamePage] = {}
        for g in GAMES:
            page = GamePage(g, is_dark=self._dark)
            page.add_key.clicked.connect(self._on_add)
            page.rows.set_draggable(
                lambda page=page: list(page.keyset_rows),
                lambda row: row.view.can_drag,
                lambda row, index, g=g: self._on_drop(g, row, index),
                lambda g=g: self._before_drag(g))
            self._pages_by_game[g] = page
            self.add_page(g, page)
        self.show_page(self._game, animate=False)
        self.page_changed.connect(self._on_page_changed)
        self._set_art()

        self._km_changed.connect(self.refresh)
        ref = weakref.ref(self)

        def _on_km_change():
            me = ref()
            if me is None:
                return
            try:
                me._km_changed.emit()           # queued when off the GUI thread
            except RuntimeError:
                pass                            # widget already deleted
        self._km.on_change(_on_km_change)
        for g in GAMES:
            self._rebuild(g, animate=False)

    # ── public API (as the sheet it replaces) ───────────────────────────
    def game(self) -> str:
        return self._game

    def set_game(self, game: str) -> None:
        if game not in GAMES or game == self._game:
            return
        self._game = game
        self.show_page(game, animate=self.isVisible())
        self._set_art()
        self.game_changed.emit(game)

    def game_page(self, game: str | None = None) -> GamePage:
        return self._pages_by_game[game or self._game]

    def rows(self) -> list[KeysetRow]:
        return list(self.game_page().keyset_rows)

    def expand_index(self, index: int) -> None:
        sid = self._km.id_at(self._game, index)
        if sid is not None and self._open[self._game] != sid:
            self._open[self._game] = sid
            self._rebuild(self._game, animate=self.isVisible(), opened=sid)

    def is_expanded(self, set_id: str) -> bool:
        return self._open[self._game] == set_id

    def open_set(self) -> str | None:
        """The id of the set whose editor is open on the showing game."""
        return self._open[self._game]

    def editor(self) -> tk.EditPanel | None:
        return self.game_page().panel

    def board(self) -> BindBoard | None:
        return self.game_page().board

    def refresh(self) -> None:
        for g in GAMES:
            self._rebuild(g, animate=g == self._game and self.isVisible())

    def refresh_art(self) -> None:
        """Look again for the player's own toons (called on every open)."""
        self._own_heads = tk.art.own_heads(self._sm) if self._sm is not None else []
        self._set_art()

    def _set_art(self) -> None:
        image, crop = tk.art.head_for(GAMES.index(self._game), self._own_heads)
        self.sticker.set_head(image, crop)

    def _on_page_changed(self, game: str) -> None:
        if game in GAMES and game != self._game:
            self._stop_listening()
            self._game = game
            self._set_art()
            self.game_changed.emit(game)

    # ── building a page ─────────────────────────────────────────────────
    def _index(self, set_id: str) -> int:
        return self._km.index_of(self._game, set_id)

    def _rebuild(self, game: str, animate: bool = True, opened: str | None = None,
                 popped: str | None = None) -> None:
        """Lay `game`'s page out from the keymap. Rows that were there slide
        to their new places and a row whose number changed pops it; a new
        row drops in. `opened` is the set whose editor has just been opened
        (it flies in, its keys after it); `popped` an action whose key was
        just bound."""
        for finish in list(self._leaving.values()):
            finish()                            # a row still sliding out: delete it now
        page = self._pages_by_game[game]
        km = self._km
        sets = km.get_sets(game)
        views = model.views(km, game, self._default_locked)
        ids = [v.id for v in views]
        if self._open[game] not in ids:
            self._open[game] = None
        open_id = self._open[game]

        stack = page.rows
        old_tops = stack.tops() if self._built[game] else {}
        before = {r.set_id: (old_tops.get(r), r.number) for r in page.keyset_rows}
        fixed_tops = {w: old_tops.get(w) for w in (page.add_key, page.note)}
        had_panel = page.panel is not None and page.panel.is_open()
        was_open = page.keyset_rows and next(
            (r.set_id for r in page.keyset_rows if r.is_open()), None)

        for widget in stack.items():
            stack.remove(widget)
            if widget not in (page.add_key, page.note, page._above_add, page._below_add):
                widget.hide()
                widget.deleteLater()
        page.keyset_rows, page.panel, page.board = [], None, None
        page.done_key = page.detect_key = None

        page.count.set_text(model.count_line(sets, km.MAX_SETS_PER_GAME))
        page.add_key.setEnabled(len(sets) < km.MAX_SETS_PER_GAME)
        for view in views:
            row = KeysetRow(view, is_open=view.id == open_id, is_dark=self._dark)
            row.edit_clicked.connect(self._on_edit)
            row.hide_clicked.connect(self._on_hide)
            row.delete_clicked.connect(self._on_delete)
            row.move_requested.connect(self._on_move_key)
            stack.add(row)
            page.keyset_rows.append(row)
            if view.id == open_id:
                stack.add(_Spacer(PANEL_MARGIN[0]))
                stack.add(self._build_panel(page, view, game))
                stack.add(_Spacer(PANEL_MARGIN[1]))
        for widget in (page._above_add, page.add_key, page._below_add, page.note):
            stack.add(widget)
        first = not self._built[game]
        self._built[game] = True
        page._fit_rows()

        if not animate or first:
            return
        tops = dict(fixed_tops)
        for row in page.keyset_rows:
            old = before.get(row.set_id)
            if old is None:
                stack.drop_in(row)
                continue
            tops[row] = old[0]
            if old[1] != row.number or row.set_id == self._pop_after:
                row.num.pop()
        stack.slide_from({w: y for w, y in tops.items() if y is not None})
        if page.panel is not None:
            if opened == open_id or not had_panel or was_open != open_id:
                page.panel.open()
                page.board.play_in()
                page.ensure_visible(page.panel)
            elif popped in page.board.keys:
                page.board.keys[popped].pop()

    def _build_panel(self, page: GamePage, view: model.SetView, game: str) -> tk.EditPanel:
        panel = tk.EditPanel(T.keyset(view.number), is_dark=self._dark)
        board = BindBoard(view, game, is_dark=self._dark)
        board.key_clicked.connect(self._on_key_clicked)
        board.key_captured.connect(self._on_key_captured)
        panel.set_body(board)
        panel.set_foot_text(model.LOCK_TEXT if view.locked else EDIT_HINT)
        if view.can_detect:
            page.detect_key = tk.SoftKey("Detect from game", is_dark=self._dark)
            page.detect_key.setToolTip("Read your key bindings from the game's own settings file")
            page.detect_key.clicked.connect(self._on_detect)
            panel.add_foot_widget(page.detect_key)
        page.done_key = tk.SoftKey("Done", is_dark=self._dark)
        page.done_key.clicked.connect(lambda sid=view.id: self._on_edit(sid))
        panel.add_foot_widget(page.done_key)
        page.panel, page.board = panel, board
        return panel

    # ── handlers ────────────────────────────────────────────────────────
    def _stop_listening(self) -> None:
        for page in self._pages_by_game.values():
            if page.board is not None:
                page.board.listen(None)

    def _on_edit(self, set_id: str) -> None:
        game = self._game
        page = self.game_page()
        self._stop_listening()
        if self._open[game] == set_id:
            def closed() -> None:
                if self._open[game] == set_id:
                    self._open[game] = None
                    self._rebuild(game)
            if page.panel is not None:
                page.panel.close(closed)
            else:
                closed()
            return
        self._open[game] = set_id
        self._rebuild(game, opened=set_id)

    def _on_hide(self, set_id: str) -> None:
        """Hide or show a set on the strips: its row dims or wakes, its
        number pops and the sticker bops, as any change here does. The
        keymap rebuilds the rows before set_hidden returns (a click is on
        the GUI thread), so the number popped is the new row's."""
        hidden = not self._km.is_hidden(self._game, set_id)
        self._pop_after = set_id
        try:
            changed = self._km.set_hidden(self._game, set_id, hidden) \
                and self._km.is_hidden(self._game, set_id) == hidden
        finally:
            self._pop_after = None
        if changed:
            self.bop()

    def _on_delete(self, set_id: str) -> None:
        game = self._game
        if self._index(set_id) <= 0 or set_id in self._leaving:
            return
        page = self.game_page()
        row = page.row(set_id)
        self._stop_listening()

        def gone() -> None:
            if self._leaving.pop(set_id, None) is None:
                return                          # already done
            i = self._km.index_of(game, set_id)
            if i > 0:
                if self._open[game] == set_id:
                    self._open[game] = None
                self._km.delete_set(game, i)
            self.bop()

        self._leaving[set_id] = gone
        if row is None or not self.isVisible():
            gone()
            return
        if page.panel is not None and self._open[game] == set_id:
            page.panel.close()
        page.rows.send_out(row, gone)

    def _on_add(self) -> None:
        game = self._game
        new_id = self._km.add_set(game)
        if not new_id:
            return
        self._open[game] = new_id               # a new set opens for its keys
        self._rebuild(game, opened=new_id)
        self.bop()
        page = self.game_page()
        QTimer.singleShot(0, page, lambda: page.ensure_visible(page.note))

    def _on_detect(self) -> None:
        """Same call as the Settings Keysets page; the rebuild that follows
        re-reads the lock rule, so a newly found settings file locks keyset 1."""
        game = self._game
        text = model.detect(self._km, self._sm, game, GAME_META[game].short)
        self._rebuild(game, animate=False)
        tk.Toast.show_in(self.window(), text, is_dark=self._dark)

    def _on_key_clicked(self, action: str) -> None:
        board = self.board()
        if board is not None:
            board.listen(None if board.listening() == action else action)

    def _on_key_captured(self, action: str, key: str) -> None:
        game = self._game
        set_id = self._open[game]
        i = self._index(set_id) if set_id else -1
        if i < 0:
            return
        before = self.game_page().board
        self._km.update_set_key(game, i, action, key)
        board = self.game_page().board
        if board is before and board is not None:   # nothing changed: same key again
            board.keys[action].pop()
        elif board is not None and action in board.keys:
            board.keys[action].pop()
            board.keys[action].setFocus(Qt.OtherFocusReason)
        self.bop()

    # ── renumber (sets 2-8) ─────────────────────────────────────────────
    def _before_drag(self, game: str) -> bool:
        """A drag starts from closed rows: an open editor goes at once,
        without building the rows again, so the row pressed is the row
        dragged."""
        self._stop_listening()
        page = self._pages_by_game[game]
        self._open[game] = None
        panel = page.panel
        if panel is None:
            return True
        stack = page.rows
        items = stack.items()
        i = items.index(panel) if panel in items else -1
        going = [w for w in items[max(0, i - 1):i + 2] if w is panel or isinstance(w, _Spacer)] \
            if i >= 0 else [panel]
        opened = next((r for r in page.keyset_rows if r.is_open()), None)
        focus = QApplication.focusWidget()
        if focus is not None and panel.isAncestorOf(focus) and opened is not None:
            opened.edit_key.setFocus(Qt.OtherFocusReason)      # never delete the focus
        for row in page.keyset_rows:
            row.edit_key.set_on(False)
        for widget in going:
            stack.remove(widget)
            widget.hide()
            widget.deleteLater()
        page.panel, page.board = None, None
        page.done_key = page.detect_key = None
        return True

    def _on_drop(self, game: str, row: KeysetRow, index: int) -> None:
        self._km.move_set(game, row.set_id, index)            # the rows follow through refresh

    def _on_move_key(self, set_id: str, step: int) -> None:
        """Alt + Up / Down on a row: one place, never above keyset 1."""
        game = self._game
        i = self._index(set_id)
        target = i + step
        if i <= 0 or not 1 <= target < len(self._km.get_sets(game)):
            return
        row = self.game_page().row(set_id)
        focus = QApplication.focusWidget()
        which = next((name for name in ("edit_key", "hide_key", "delete_key")
                      if row is not None and getattr(row, name) is focus), "edit_key")
        self._km.move_set(game, set_id, target)
        moved = self.game_page().row(set_id)
        if moved is not None:
            getattr(moved, which).setFocus(Qt.OtherFocusReason)
