"""The popup card: the app's questions and failures, asked inside the window.

A paper card, 460 wide, on a scrim over the whole window: a tilted title
plate, a sticker over its top-right edge, body blocks (text, an orange risk
box, a fixed-width message box, fine print, or any widget), and the keys
right-aligned behind a dashed rule. The default key has the focus, Esc
cancels, Tab stays inside.

    answer = tk.ask(widget, "Clear stored credentials?",
                    ["This deletes every saved password.", tk.popup.fine("...")],
                    [tk.PopupKey("Cancel", default=True),
                     tk.PopupKey("Clear credentials", "ok", "danger")])

ask() waits for the answer the way a dialog's exec() does and returns the
pressed key's value ("" for Esc). The card belongs to the window, never to
a sheet: a window that can show popups owns one PopupHost (host_for finds
it), and a caller with no such window keeps its old dialog.
"""
from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QEvent, QEventLoop, QPointF, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QPainter, QPixmap, QRegion
from PySide6.QtWidgets import QApplication, QWidget

from utils.toonkit import a11y, art, fonts, motion, paint
from utils.toonkit import tokens as T
from utils.toonkit.base import FocusRing, ToonWidget, focus_chain_step
from utils.toonkit.plate import Plate, Sticker
from utils.toonkit.sheet import _Scrim
from utils.toonkit.soft_key import SoftKey

HOST_ATTR = "toon_popup_host"       # the window attribute host_for() reads
BLOCK_GAP = 10
BODY_TOP = 16
RULE_TOP = 16                       # body to the dashed rule
RULE_BOTTOM = 14                    # the rule to the keys
KEY_GAP = 8
RISK_PAD = (12, 10)
MSG_PAD = (10, 7)
STICKER_AT = (30, -72)              # the toon's box: right inset, top (above the card)
WARNING_AT = (34, -62)              # the same box holding the warning triangle


@dataclass(frozen=True)
class PopupKey:
    """One key of a popup. `value` is what ask() returns when it is pressed;
    `tone` is a SoftKey tone (plain, primary, warn, danger); the `default`
    key has the focus when the popup opens. A key with an `action` does not
    answer: pressing it calls action(key) and the popup stays (Copy)."""
    text: str
    value: str = ""
    tone: str = "plain"
    default: bool = False
    action: object = None


@dataclass(frozen=True)
class Block:
    kind: str                       # text | risk | message | fine
    text: str


def text(s: str) -> Block:
    """A paragraph."""
    return Block("text", s)


def risk(s: str) -> Block:
    """The orange box: what can go wrong."""
    return Block("risk", s)


def message(s: str) -> Block:
    """A fixed-width box: what the app or a server said, word for word."""
    return Block("message", s)


def fine(s: str) -> Block:
    """Fine print."""
    return Block("fine", s)


class _Para:
    """One body block, laid out and painted by the card."""

    def __init__(self, block: Block):
        self.kind = block.kind
        if block.kind == "risk":
            px, font, anywhere = 13.5, fonts.ui(13.5, 600), False
        elif block.kind == "fine":
            px, font, anywhere = 12, fonts.ui(12, 400), False
        elif block.kind == "message":
            px, font, anywhere = 11.5, fonts.mono(11.5, 400), True
        else:
            px, font, anywhere = 13.5, fonts.ui(13.5, 400), False
        self.words = paint.Wrapped(block.text, font, 1.5, anywhere=anywhere)
        self.words.line_px = round(px * 1.5)        # 20.25 px lines are 20, not 21
        self.rect = QRect()

    def pad(self) -> tuple[int, int]:
        return {"risk": RISK_PAD, "message": MSG_PAD}.get(self.kind, (0, 0))

    def height_for(self, width: int) -> int:
        px, py = self.pad()
        return self.words.layout(max(1, width - 2 * px)) + 2 * py

    def draw(self, p: QPainter, t: T.Tokens) -> None:
        px, py = self.pad()
        r = QRectF(self.rect)
        if self.kind == "risk":
            paint.fill(p, r, T.R_OPT, t.warn_tint)
            ink = t.warn_tint_ink
        elif self.kind == "message":
            paint.fill(p, r, T.R_MSG, t.kbg)
            ink = t.tx
        else:
            ink = t.tx2 if self.kind == "fine" else t.tx
        self.words.layout(max(1, r.width() - 2 * px))
        self.words.draw(p, r.x() + px, r.y() + py, ink)


class PopupCard(ToonWidget):
    """The card. `body` is a string, or a list of strings, blocks (text,
    risk, message, fine) and widgets, top to bottom. `tone` is the plate's:
    "page" (blue) or "danger" (red, the Keep-Alive warning)."""

    answered = Signal(str)
    body_changed = Signal()          # set_body: the card's height may have changed
    lip = T.LIP_SHEET
    # A dialog (an alert in the danger tone), named by its title, the body
    # its description.
    a11y_role = a11y.Role.Dialog

    def a11y_state(self, state) -> None:
        state.modal = True

    def __init__(self, title: str, body, keys: list[PopupKey], tone: str = "page",
                 parent=None, is_dark: bool | None = None):
        super().__init__(parent, is_dark)
        self._title = title
        self.plate = Plate(title, T.POPUP_PLATE_PX, tone, parent=self, is_dark=self._dark)
        if tone == "danger":
            self.a11y_role = a11y.Role.AlertMessage
        self._items: list = self._make_items(body)
        self._specs = list(keys)
        self._keys: list[SoftKey] = []
        for spec in self._specs:
            key = SoftKey(spec.text, spec.tone, "popup", parent=self, is_dark=self._dark)
            if spec.action is not None:
                key.clicked.connect(lambda act=spec.action, k=key: act(k))
            else:
                key.clicked.connect(lambda v=spec.value: self.answer(v))
            self._keys.append(key)
        self._focus_first: QWidget | None = None
        self._rule_y = 0
        self.setFocusPolicy(Qt.NoFocus)
        self.setAccessibleName(title)
        self.setAccessibleDescription(self.body_text())

    def _make_items(self, body) -> list:
        items: list = []
        for item in ([body] if isinstance(body, (str, Block)) else list(body or [])):
            if isinstance(item, str):
                item = text(item)
            if isinstance(item, Block):
                items.append(_Para(item))
            else:
                item.setParent(self)
                if hasattr(item, "apply_theme"):
                    item.apply_theme(self._dark)
                items.append(item)
        return items

    def set_body(self, body) -> None:
        """Put `body` in place of the card's body while it is up (a count
        that grows as more of something lands). The widgets of the old body
        go; the host re-places the card at its new height."""
        old, self._items = self._items, self._make_items(body)
        for item in old:
            if not isinstance(item, _Para) and item not in self._items:
                item.hide()
                item.setParent(None)
                item.deleteLater()
        for item in self._items:
            if not isinstance(item, _Para):
                item.show()
        self.setAccessibleDescription(self.body_text())
        self._place()
        self.update()
        self.body_changed.emit()

    # ── what it holds ───────────────────────────────────────────────────
    def title(self) -> str:
        return self._title

    def body_text(self) -> str:
        """Every paragraph, for a screen reader and for tests."""
        return "\n".join(i.words.text for i in self._items if isinstance(i, _Para))

    def blocks(self) -> list[tuple[str, str]]:
        return [(i.kind, i.words.text) for i in self._items if isinstance(i, _Para)]

    def keys(self) -> list[SoftKey]:
        return list(self._keys)

    def key(self, value: str) -> SoftKey | None:
        """The key that answers `value`."""
        for spec, key in zip(self._specs, self._keys):
            if spec.value == value:
                return key
        return None

    def default_key(self) -> SoftKey | None:
        for spec, key in zip(self._specs, self._keys):
            if spec.default:
                return key
        return self._keys[0] if self._keys else None

    def set_first_focus(self, widget: QWidget | None) -> None:
        """Focus `widget` (a field in the body) when the popup opens, in
        place of the default key."""
        self._focus_first = widget

    def first_focus(self) -> QWidget | None:
        return self._focus_first or self.default_key()

    def typing_field(self) -> QWidget | None:
        """The first focus when it is a field that takes typed text (the
        ToonGuard code, a password): None for a key or a list of choices."""
        w = self._focus_first
        if w is not None and w.testAttribute(Qt.WA_InputMethodEnabled):
            return w
        return None

    def answer(self, value: str) -> None:
        self.answered.emit(value)

    # ── geometry ────────────────────────────────────────────────────────
    def _inner(self, width: int) -> int:
        return max(1, width - T.POPUP_PAD[0] - T.POPUP_PAD[2])

    def _item_height(self, item, inner: int) -> int:
        if isinstance(item, _Para):
            return item.height_for(inner)
        if item.hasHeightForWidth():
            return item.heightForWidth(inner)
        return max(item.sizeHint().height(), item.minimumHeight())

    def _keys_height(self) -> int:
        return max((k.sizeHint().height() for k in self._keys), default=0)

    def height_for(self, width: int) -> int:
        """The card with its lip, at `width`."""
        inner = self._inner(width)
        h = T.POPUP_PAD[1] + round(self.plate.box_size().height())
        shown = [i for i in self._items if isinstance(i, _Para) or not i.isHidden()]
        if shown:
            h += BODY_TOP + sum(self._item_height(i, inner) for i in shown)
            h += BLOCK_GAP * (len(shown) - 1)
        if self._keys:                       # a key's lip hangs into the bottom padding
            h += RULE_TOP + T.BORDER + RULE_BOTTOM + self._keys_height() - T.LIP_KEY
        return h + T.POPUP_PAD[3] + self.lip

    def sizeHint(self) -> QSize:                       # noqa: N802
        return QSize(T.POPUP_W, self.height_for(T.POPUP_W))

    def _place(self) -> None:
        w = self.width()
        left, top = T.POPUP_PAD[0], T.POPUP_PAD[1]
        inner = self._inner(w)
        self.plate.set_max_width(inner)
        origin = self.plate.box_origin()
        hint = self.plate.sizeHint()
        self.plate.setGeometry(QRect(left - origin.x(), top - origin.y(),
                                     hint.width(), hint.height()))
        y = top + round(self.plate.box_size().height())
        shown = [i for i in self._items if isinstance(i, _Para) or not i.isHidden()]
        if shown:
            y += BODY_TOP
            for item in shown:
                h = self._item_height(item, inner)
                rect = QRect(left, y, inner, h)
                if isinstance(item, _Para):
                    item.rect = rect
                else:
                    item.setGeometry(rect)
                y += h + BLOCK_GAP
            y -= BLOCK_GAP
        if self._keys:
            y += RULE_TOP
            self._rule_y = y
            y += T.BORDER + RULE_BOTTOM
            x = w - T.POPUP_PAD[2]
            for key in reversed(self._keys):
                hint = key.sizeHint()
                x -= hint.width()
                key.setGeometry(QRect(x, y, hint.width(), hint.height()))
                x -= KEY_GAP
        self.plate.raise_()

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        self._place()

    def event(self, e) -> bool:
        if e.type() == QEvent.LayoutRequest:
            self._place()
            self.update()
        return super().event(e)

    def radius(self):
        return T.R_SHEET

    # ── paint ───────────────────────────────────────────────────────────
    def paintEvent(self, _e) -> None:
        t = self.t
        p = self.painter()
        face = QRectF(0, 0, self.width(), self.height() - self.lip)
        paint.slab(p, face, self.radius(), t.paper, lip=self.lip, lip_color=t.sheet_shadow)
        for item in self._items:
            if isinstance(item, _Para):
                item.draw(p, t)
        if self._keys:
            paint.dashed_rule(p, T.POPUP_PAD[0], self.width() - T.POPUP_PAD[2],
                              self._rule_y, t.ln)
        p.end()

    def keyPressEvent(self, e) -> None:
        FocusRing.keyboard_used()
        e.ignore()


class _Picture(QWidget):
    """One picture of the card, flying in or shrinking away in its place:
    the card's own widgets cannot be turned or scaled, a picture can."""

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self._pm: QPixmap | None = None
        self._rest = QRectF()
        self._state = dict(opacity=1.0, dy=0.0, scale=1.0, tilt=0.0)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.hide()

    def set_picture(self, picture: QPixmap | None, rest: QRect | None = None) -> None:
        self._pm = picture
        if rest is not None:
            self._rest = QRectF(rest)
        self.update()

    def set_state(self, **state) -> None:
        self._state.update(state)
        self.update()

    def state(self) -> dict:
        return dict(self._state)

    def paintEvent(self, _e) -> None:
        if self._pm is None or self._pm.isNull():
            return
        s = self._state
        p = QPainter(self)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        p.setOpacity(min(1.0, max(0.0, s["opacity"])))
        c = self._rest.center()
        p.translate(c.x(), c.y() + s["dy"])
        p.rotate(s["tilt"])
        p.scale(s["scale"], s["scale"])
        p.drawPixmap(QPointF(-self._rest.width() / 2.0, -self._rest.height() / 2.0), self._pm)
        p.end()


class PopupHost(QWidget):
    """Shows one PopupCard at a time over its parent (the window's content).

    exec(card) waits for the answer; open(card, on_answer) does not. While a
    popup is open another one is refused (its answer is "")."""

    opened = Signal(object)          # the card
    finished = Signal(str)           # the answer, when the popup is gone
    # It holds the focus while a card lands: a screen reader hears the
    # card's title.
    a11y_role = a11y.Role.Pane

    def a11y_name(self) -> str:
        card = self.current()
        return card.title() if card is not None else ""

    def event(self, e) -> bool:
        a11y.on_event(self, e)      # not a ToonWidget: the same refresh, by hand
        return super().event(e)

    def __init__(self, parent: QWidget, is_dark: bool | None = None, inset: int = 0,
                 radius: int = 0):
        super().__init__(parent)
        from utils.theme_manager import is_dark_palette
        self._dark = is_dark_palette() if is_dark is None else bool(is_dark)
        self._inset = max(0, int(inset))
        self._radius = max(0, int(radius))
        self._card: PopupCard | None = None
        self._open = False
        # The card is shown outside the host's area while its picture flies
        # in (a card that asks for text: see _animate_in).
        self._parked = False
        self._answer = ""
        self._on_answer = None
        self._back: QWidget | None = None
        self._loop: QEventLoop | None = None
        self._heads = None           # () -> [(image, crop)], the player's own toons
        self._sticker_at = STICKER_AT
        self.scrim = _Scrim(self)    # a click on it does nothing: a popup wants an answer
        self.scrim.setAccessibleName("The window behind the question")
        self.scrim.set_color(T.tokens(self._dark).scrim)
        self.picture = _Picture(self)
        self.sticker = Sticker(self, is_dark=self._dark)
        self.sticker.hide()
        self.setFocusPolicy(Qt.StrongFocus)
        self.hide()
        parent.installEventFilter(self)
        app = QApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self.abort)
        self._sync_geometry()

    # ── public API ──────────────────────────────────────────────────────
    def is_open(self) -> bool:
        return self._open

    def current(self) -> PopupCard | None:
        return self._card if self._open else None

    def focus_after(self) -> QWidget | None:
        """What gets the focus back when the open card goes."""
        return self._back if self._open else None

    def set_focus_after(self, widget: QWidget | None) -> None:
        """Give the focus to `widget` when the open card goes instead (a
        sheet that opened or closed under the card)."""
        if self._open:
            self._back = widget

    def set_heads(self, provider) -> None:
        """`provider()` gives the player's own toon heads, [(image, crop)];
        stock heads are used when it gives none."""
        self._heads = provider

    def set_frame(self, inset: int, radius: int) -> None:
        """Keep inside the window card's outline, as SheetHost.set_frame."""
        self._inset, self._radius = max(0, int(inset)), max(0, int(radius))
        self._sync_geometry()

    def apply_theme(self, is_dark: bool) -> None:
        self._dark = bool(is_dark)
        self.scrim.set_color(T.tokens(self._dark).scrim)
        self.sticker.apply_theme(self._dark)
        if self._card is not None:
            self._card.apply_theme(self._dark)

    def open(self, card: PopupCard, on_answer=None, sticker="toon", art_index: int = 1) -> bool:
        """Show `card`. `sticker`: "toon" (the `art_index`-th head), "warn"
        (the warning triangle), an (image, crop) pair, or None. Returns
        False, having called on_answer(""), when a popup is already open."""
        if self._open:
            if on_answer is not None:
                on_answer("")
            return False
        self._drop_card()
        self._card, self._on_answer, self._answer = card, on_answer, ""
        self._back = QApplication.focusWidget()
        self._open = True
        card.setParent(self)
        card.apply_theme(self._dark)
        card.answered.connect(self._answered)
        card.body_changed.connect(self._body_changed)
        self._set_sticker(sticker, art_index)
        self._sync_geometry()
        self.show()
        self.raise_()
        self.setFocus(Qt.OtherFocusReason)
        self._animate_in()
        self.opened.emit(card)
        return True

    def exec(self, card: PopupCard, sticker="toon", art_index: int = 1) -> str:  # noqa: A003
        """Show `card` and wait, as a dialog's exec() does. Returns the
        pressed key's value: "" for Esc, a refused popup, or the app quitting."""
        if not self.open(card, None, sticker, art_index):
            return ""
        loop = self._loop = QEventLoop()
        try:
            if self._card is card:           # not answered inside open()
                loop.exec()
        finally:
            self._loop = None
        return self._answer

    def answer(self, value: str) -> None:
        """Answer the open popup, as its key would."""
        if self._open:
            self._answered(value)

    def abort(self) -> None:
        """Close at once with no answer (the window or the app is going)."""
        if self._card is None:
            return
        self._open = False
        motion.stop(self)
        self._finish()

    def card_rect(self, card: PopupCard | None = None) -> QRect:
        """Where the card rests: centred, 460 wide, 18 px below the middle."""
        card = card or self._card
        w = min(T.POPUP_W, max(0, self.width() - 2 * T.SHEET_PAD))
        h = card.height_for(w) if card is not None else 0
        y = (self.height() - (h - T.LIP_SHEET)) // 2 + T.POPUP_DROP // 2
        return QRect((self.width() - w) // 2, max(T.SHEET_PAD, y), w, h)

    # ── internals ───────────────────────────────────────────────────────
    def _set_sticker(self, sticker, art_index: int) -> None:
        self._sticker_at = STICKER_AT
        if sticker is None:
            self.sticker.set_head(None)
        elif sticker == "warn":
            self.sticker.set_warning()
            self._sticker_at = WARNING_AT
        elif sticker == "toon":
            own = []
            if self._heads is not None:
                try:
                    own = list(self._heads() or [])
                except Exception as e:  # noqa: BLE001 (art must never stop a question)
                    print(f"[Look] popup heads unavailable: {e!r}")
            image, crop = art.head_for(art_index, own)
            self.sticker.set_head(image, crop)
        else:
            image, crop = sticker
            self.sticker.set_head(image, crop)

    def _sync_geometry(self) -> None:
        parent = self.parentWidget()
        i = self._inset
        self.setGeometry(QRect(i, i, max(0, parent.width() - 2 * i),
                               max(0, parent.height() - 2 * i)))
        if self._radius > 0 and self.width() > 0 and self.height() > 0:
            path = paint.shape(QRectF(0, 0, self.width(), self.height()), self._radius)
            self.setMask(QRegion(path.toFillPolygon().toPolygon()))
        else:
            self.clearMask()
        self.scrim.setGeometry(0, 0, self.width(), self.height())
        self.picture.setGeometry(0, 0, self.width(), self.height())
        self._place_card()

    def _place_card(self) -> None:
        card = self._card
        if card is None:
            return
        r = self.card_rect()
        card.setGeometry(self._parked_rect(r) if self._parked else r)
        self.picture.set_picture(self.picture._pm, r)
        origin = self.sticker.box_origin()
        hint = self.sticker.sizeHint()
        right, top = self._sticker_at
        bw = paint.STICKER_BOX[0]
        self.sticker.setGeometry(QRect(r.right() + 1 - right - bw - origin.x(),
                                       r.y() + top - origin.y(), hint.width(), hint.height()))

    def _land(self) -> None:
        """The card itself takes the picture's place."""
        card = self._card
        if card is None or not self._open:
            return
        self.picture.hide()
        self.picture.set_picture(None)
        if self._parked:
            self._parked = False
            card.setGeometry(self.card_rect())
        card.show()
        card.raise_()
        self.sticker.raise_()
        focus = QApplication.focusWidget()
        if focus is not None and card.isAncestorOf(focus):
            return                  # the field has had the keys from the start
        first = card.first_focus()
        if first is not None:
            first.setFocus(Qt.OtherFocusReason)

    def _parked_rect(self, rest: QRect) -> QRect:
        """Where a card waits while its picture flies in: left of the host,
        all of it outside, so it is clipped away (shown, so its field can
        hold the focus)."""
        return QRect(-rest.width() - 64, rest.y(), rest.width(), rest.height())

    def _animate_in(self) -> None:
        card = self._card
        self.sticker.setVisible(not self.sticker.is_empty())
        self.sticker.set_fade(1.0)
        if motion.reduced():
            self.scrim.set_opacity(1.0)
            self._land()
            return
        field = card.typing_field()
        if field is not None:
            # A card that asks for text takes the keys from its first moment:
            # its field has the focus while the picture flies in, so a code
            # typed (or pasted by a tool) as the card shows is not lost.
            self._parked = True
            card.setGeometry(self._parked_rect(self.card_rect()))
            card.show()
            field.setFocus(Qt.OtherFocusReason)
        else:
            # A card that asks for a choice takes them when it lands: a key
            # typed before is not an answer to a question not yet seen.
            card.hide()
        self.picture.set_picture(card.grab(), self.card_rect())
        self.picture.show()
        self.picture.raise_()
        self.sticker.raise_()

        def fly(v: float) -> None:
            self.picture.set_state(opacity=v, dy=T.POPUP_RISE * (1.0 - v),
                                   scale=T.POPUP_SCALE + (1.0 - T.POPUP_SCALE) * v,
                                   tilt=T.POPUP_TILT * (1.0 - v))

        motion.pop(self, "card", T.MS_POPUP_IN, fly, on_done=self._land)
        motion.ease(self, "scrim", T.MS_POPUP_SCRIM, self.scrim.set_opacity,
                    start=self.scrim.opacity(), end=1.0)
        self.sticker.pop_in(T.MS_POPUP_STICKER_DELAY)

    def _answered(self, value: str) -> None:
        if not self._open:
            return
        self._open = False
        self._answer = value or ""
        card = self._card
        motion.stop(self, "card")
        if motion.reduced() or card is None or not card.isVisible() or self._parked:
            self._finish()
            return
        self.picture.set_picture(card.grab(), card.geometry())
        self.picture.set_state(opacity=1.0, dy=0.0, scale=1.0, tilt=0.0)
        self.picture.show()
        self.picture.raise_()
        self.sticker.raise_()
        card.hide()
        self.setFocus(Qt.OtherFocusReason)

        def shrink(v: float) -> None:
            self.picture.set_state(opacity=1.0 - v,
                                   scale=1.0 - (1.0 - T.POPUP_OUT_SCALE) * v)
            self.sticker.set_fade(1.0 - v)

        motion.run(self, "card", T.MS_POPUP_OUT, T.ease_css_in(), shrink, on_done=self._finish)
        motion.ease(self, "scrim", T.MS_POPUP_OUT, self.scrim.set_opacity,
                    start=self.scrim.opacity(), end=0.0)

    def _body_changed(self) -> None:
        """The open card's body changed: place it at its new height, and
        while it is still flying in, fly the new picture of it."""
        card = self._card
        if card is None or not self._open:
            return
        self._place_card()
        if self.picture.isVisible() and (card.isHidden() or self._parked):
            self.picture.set_picture(card.grab(), self.card_rect())

    def _drop_card(self) -> None:
        self._parked = False
        card, self._card = self._card, None
        if card is not None:
            for signal, slot in ((card.answered, self._answered),
                                 (card.body_changed, self._body_changed)):
                try:
                    signal.disconnect(slot)
                except (RuntimeError, TypeError):
                    pass
            try:
                card.hide()
                card.setParent(None)
                card.deleteLater()
            except RuntimeError:
                pass

    def _finish(self) -> None:
        if self._open:
            return
        self.picture.hide()
        self.picture.set_picture(None)
        self.sticker.hide()
        self.scrim.set_opacity(0.0)
        self.hide()
        self._drop_card()
        back, self._back = self._back, None
        if back is not None:
            try:
                if back.isVisible():
                    back.setFocus(Qt.OtherFocusReason)
            except RuntimeError:
                pass
        on_answer, self._on_answer = self._on_answer, None
        answer = self._answer
        if self._loop is not None:
            self._loop.quit()
        if on_answer is not None:
            on_answer(answer)
        self.finished.emit(answer)

    # ── events ──────────────────────────────────────────────────────────
    def eventFilter(self, obj, event) -> bool:
        if obj is self.parentWidget() and event.type() == QEvent.Resize:
            self._sync_geometry()
        return super().eventFilter(obj, event)

    def keyPressEvent(self, e) -> None:
        FocusRing.keyboard_used()
        if e.key() == Qt.Key_Escape:
            if self._open:
                self._answered("")
            e.accept()
            return
        super().keyPressEvent(e)

    def focusNextPrevChild(self, forward: bool) -> bool:   # noqa: N802
        """Tab and Shift+Tab stay inside the popup."""
        card = self._card
        if card is None or not self._open or not card.isVisible():
            return True
        start = QApplication.focusWidget()
        if start is None or not card.isAncestorOf(start):
            start = card.first_focus()
            if start is None:
                return True
        w = start
        for _ in range(2000):
            w = focus_chain_step(w, forward)
            if w is start:
                break
            if (card.isAncestorOf(w) and w.isVisibleTo(card) and w.isEnabled()
                    and w.focusPolicy() & Qt.TabFocus):
                w.setFocus(Qt.TabFocusReason if forward else Qt.BacktabFocusReason)
                return True
        return True


def host_for(widget: QWidget | None) -> PopupHost | None:
    """The popup host of `widget`'s window, or None when that window has
    none (the classic window: its callers keep their own dialogs)."""
    if widget is None:
        return None
    try:
        host = getattr(widget.window(), HOST_ATTR, None)
    except RuntimeError:
        return None
    return host if isinstance(host, PopupHost) else None


def ask(parent: QWidget | None, title: str, body, keys: list[PopupKey], *, tone: str = "page",
        sticker="toon", art_index: int = 1, first_focus: QWidget | None = None) -> str:
    """Ask in `parent`'s window and wait. Returns the pressed key's value,
    "" for Esc. The window must own a PopupHost (see host_for)."""
    host = host_for(parent)
    if host is None:
        raise RuntimeError("this window shows no toon popups: check tk.popup.host_for() first")
    card = PopupCard(title, body, keys, tone)
    if first_focus is not None:
        card.set_first_focus(first_focus)
    return host.exec(card, sticker, art_index)


def confirm(parent: QWidget | None, title: str, body, confirm_text: str, *,
            confirm_tone: str = "danger", cancel_text: str = "Cancel", tone: str = "page",
            sticker="toon", art_index: int = 1) -> bool:
    """A two-key question with Cancel as the default. True when confirmed."""
    return ask(parent, title, body,
               [PopupKey(cancel_text, "", default=True),
                PopupKey(confirm_text, "ok", confirm_tone)],
               tone=tone, sticker=sticker, art_index=art_index) == "ok"
