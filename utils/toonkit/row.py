"""Rows: what a paper page is made of.

RowStack   a vertical stack that asks each item its height for the width
           (rows wrap their text), and can slide and fade items in.
Row        a title, a description and a control on the right, under a 2 px
           dashed rule. A control too wide to share the line (Segmented's
           rule, or set_full_width_control) goes on a line of its own.
SubRows    sub-options: indented 8 px behind a 3 px dotted rule, dimmed to
           42 % while their parent is off.
SectionHead  a Fredoka 18 heading with an optional logo (the Games page).
Note       a 12 px footnote under a dashed rule.

Row keeps the method names of the rows it replaces on the Settings pages
(set_control, add_control, set_full_width_control, set_row_disabled,
label_widget, helper_widget, control_widget), so the shared Settings builders
can fill either.
"""
from __future__ import annotations

from PySide6.QtCore import QEvent, QPoint, QRect, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QAbstractScrollArea, QSizePolicy, QWidget

from utils.toonkit import a11y, fonts, fx, motion, paint
from utils.toonkit import tokens as T
from utils.toonkit.base import ToonWidget

ROW_PAD = 12                         # above and below a row's content
SUB_ROW_PAD = 7
ROW_GAP_X = 14                       # text to control
ROW_GAP_Y = 8                        # text to a full-width control
CONTROL_GAP = 8                      # between two controls of one row
TITLE_H = 17                         # Inter 14 / 700 on its line
BOX_PAD = (8, 5)                     # round a boxed description (an install path)
BOX_GAP = 5                          # title to the box


def height_for(widget: QWidget, width: int) -> int:
    """A widget's height at `width`: its own height_for, Qt's
    heightForWidth, or its size hint."""
    own = getattr(widget, "height_for", None)
    if own is not None:
        return int(own(width))
    if widget.hasHeightForWidth():
        h = widget.heightForWidth(width)
        if h >= 0:
            return h
    return max(widget.sizeHint().height(), widget.minimumSizeHint().height())


class _DragBacking(ToonWidget):
    """The page's paper under a dragged row: rows paint no fill of their
    own, so without it the row's text would run over the neighbour it is
    passing (the shelf's cards are opaque by themselves)."""

    def __init__(self, parent=None, is_dark: bool | None = None):
        super().__init__(parent, is_dark)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setFocusPolicy(Qt.NoFocus)
        self.hide()

    def paintEvent(self, _e) -> None:
        p = self.painter()
        paint.fill(p, self.box(), T.R_KEY, self.t.paper)
        p.end()


class RowStack(ToonWidget):
    """Stacks widgets top to bottom at its full width. Items are any
    QWidget; `spacing` separates them. It lays out by hand so an item can be
    drawn offset and faded while it slides in (play_in), and rows can be
    dragged to reorder (set_draggable).

    An item may say how it sits against its neighbours: PULL_UP tucks it up
    under the item above (an edit panel's pointer in the row's padding),
    and GAP_BELOW leaves room under it."""

    def __init__(self, spacing: int = 0, parent=None, is_dark: bool | None = None):
        super().__init__(parent, is_dark)
        self._items: list[QWidget] = []
        self._spacing = spacing
        self._insets = (0, 0, 0, 0)          # left, top, right, bottom
        self._offsets: dict = {}             # item -> x offset while sliding in
        self._lifts: dict = {}               # item -> y offset while sliding to its place
        self._placing = False
        self._drag_owner: dict | None = None # set_draggable's callbacks
        self._press: dict | None = None      # a press on a draggable row
        self._drag: dict | None = None       # the drag under way
        self._edge_timer = QTimer(self)
        self._edge_timer.setInterval(T.EDGE_TICK_MS)
        self._edge_timer.timeout.connect(self._edge_tick)
        self._edge_speed = 0.0
        self._backing: _DragBacking | None = None
        policy = QSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)

    # ── items ───────────────────────────────────────────────────────────
    def items(self) -> list[QWidget]:
        return list(self._items)

    def add(self, widget: QWidget) -> QWidget:
        return self.insert(len(self._items), widget)

    def insert(self, index: int, widget: QWidget) -> QWidget:
        if widget.parentWidget() is not self:
            widget.setParent(self)
        widget.installEventFilter(self)
        self._watch_grip(widget)
        self._items.insert(index, widget)
        widget.show()
        self.relayout()
        return widget

    def remove(self, widget: QWidget) -> None:
        if widget in self._items:
            if self._drag is not None and self._drag["row"] is widget:
                self.cancel_drag()
            if self._press is not None and self._press["row"] is widget:
                self._press = None
            self._items.remove(widget)
            widget.removeEventFilter(self)
            for move in ("in", "flip", "gap"):              # nothing moves a row that left
                motion.stop(self, f"{move}{id(widget)}")
            fx.end(widget)
            self._offsets.pop(widget, None)
            self._lifts.pop(widget, None)
            self.relayout()

    def set_items(self, widgets: list[QWidget]) -> None:
        """Make the items `widgets`, in that order: those that stay keep
        their place on screen until relayout moves them (no hide, no new
        parent), those that go are taken out (not hidden or deleted: that
        is the owner's), the new ones are added."""
        keep = set(widgets)
        for widget in [w for w in self._items if w not in keep]:
            self.remove(widget)
        old = set(self._items)
        for widget in widgets:
            if widget not in old:
                if widget.parentWidget() is not self:
                    widget.setParent(self)
                widget.installEventFilter(self)
                self._watch_grip(widget)
                if widget.isHidden():
                    widget.show()
        self._items = list(widgets)
        self.relayout()

    def set_insets(self, left: int, top: int, right: int, bottom: int) -> None:
        self._insets = (left, top, right, bottom)
        self.relayout()

    # ── layout ──────────────────────────────────────────────────────────
    def _shown(self) -> list[QWidget]:
        return [w for w in self._items if not w.isHidden()]

    def height_for(self, width: int) -> int:
        left, top, right, bottom = self._insets
        inner = max(1, width - left - right)
        shown = self._shown()
        total = sum(height_for(w, inner) for w in shown)
        total -= sum(self._pull(w, i) for i, w in enumerate(shown))
        total += sum(self._gap_below(w, i, len(shown)) for i, w in enumerate(shown))
        return top + total + self._spacing * max(0, len(shown) - 1) + bottom

    @staticmethod
    def _pull(widget: QWidget, index: int) -> int:
        """How far an item tucks up under the one above it (its PULL_UP)."""
        return getattr(widget, "PULL_UP", 0) if index else 0

    @staticmethod
    def _gap_below(widget: QWidget, index: int, count: int) -> int:
        """Room an item leaves under itself (its GAP_BELOW), but the last."""
        return getattr(widget, "GAP_BELOW", 0) if index < count - 1 else 0

    def hasHeightForWidth(self) -> bool:               # noqa: N802
        return True

    def heightForWidth(self, width: int) -> int:       # noqa: N802
        return self.height_for(width)

    def sizeHint(self) -> QSize:                       # noqa: N802
        w = self.width() if self.width() > 0 else 400
        return QSize(w, self.height_for(w))

    def minimumSizeHint(self) -> QSize:                # noqa: N802
        return QSize(120, self.height_for(max(120, self.width())))

    def relayout(self) -> None:
        """Place every item for the current width, and tell whoever holds
        this stack when its height changes."""
        if self._placing:
            return
        self._placing = True
        try:
            left, top, right, _bottom = self._insets
            inner = max(1, self.width() - left - right)
            y = top
            shown = self._shown()
            for i, w in enumerate(shown):
                h = height_for(w, inner)
                y -= self._pull(w, i)
                w.setGeometry(QRect(left + round(self._offsets.get(w, 0)),
                                    y + round(self._lifts.get(w, 0)), inner, h))
                y += h + self._spacing + self._gap_below(w, i, len(shown))
            if self._drag is not None and self._backing is not None:
                self._backing.setGeometry(self._drag["row"].geometry())
        finally:
            self._placing = False
        want = self.height_for(self.width())
        if want != self.minimumHeight():
            self.setMinimumHeight(want)
            self.updateGeometry()

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        self.relayout()

    def event(self, e) -> bool:
        if e.type() == QEvent.LayoutRequest:
            self.relayout()
        return super().event(e)

    def eventFilter(self, obj, e) -> bool:
        kind = e.type()
        if kind in (QEvent.ShowToParent, QEvent.HideToParent) and obj in self._items:
            self.relayout()
            return False
        if self._drag_owner is not None and kind in (
                QEvent.MouseButtonPress, QEvent.MouseMove, QEvent.MouseButtonRelease):
            return self._drag_event(obj, e)
        return False

    def hideEvent(self, e) -> None:
        self.cancel_drag()
        super().hideEvent(e)

    # ── drag to reorder ─────────────────────────────────────────────────
    def set_draggable(self, rows, can_drag, on_drop, before_drag=None) -> None:
        """Let rows be dragged up and down to reorder, as the launcher's
        cards are dragged sideways: a press anywhere on a row but its keys
        that moves T.DRAG_THRESHOLD px, or any press on its tk.Grip, lifts
        it. It follows the pointer (up and down only, kept within the
        list), the others slide into its gap (T.MS_DRAG_SLIDE on
        ease_slide), a drag near the edge of the scrolling page scrolls it,
        and on release the owner reorders and every row settles from where
        it is drawn. Reduced motion: the row still follows the pointer, the
        others jump.

        rows()          the rows, top to bottom (a callable: the owner may
                        rebuild them). They stand one after another, of
                        one height, while a drag runs.
        can_drag(row)   False pins a row: it does not move, and no row
                        lands above a pinned first row or below a pinned
                        last one.
        on_drop(row, index)   called when the row lands at another index
                        of rows(); the owner reorders.
        before_drag()   called as a drag starts (close an open editor at
                        once); False refuses the drag.
        Pass rows=None to stop."""
        if rows is None:
            self.cancel_drag()
            self._drag_owner = None
            return
        self._drag_owner = dict(rows=rows, can_drag=can_drag, on_drop=on_drop,
                                before_drag=before_drag)
        for widget in self._items:
            self._watch_grip(widget)

    def is_dragging(self) -> bool:
        return self._drag is not None

    def dragged(self) -> QWidget | None:
        return self._drag["row"] if self._drag is not None else None

    def cancel_drag(self) -> None:
        """Forget a drag under way: nothing is reordered, every row slides
        back to its place."""
        self._press = None
        self._stop_edge_scroll()
        drag, self._drag = self._drag, None
        if drag is None:
            return
        drag["row"].unsetCursor()
        self._hide_backing()
        tops = {w: w.y() for w in drag["rows"] if w in self._items}
        for w in drag["rows"]:
            motion.stop(self, f"gap{id(w)}")
            self._lifts.pop(w, None)
        self.slide_from(tops, T.MS_DRAG_SLIDE)

    def _watch_grip(self, widget: QWidget) -> None:
        """A row's tk.Grip starts the drag at once: the stack hears its
        presses as the row's."""
        if self._drag_owner is None:
            return
        from utils.toonkit.key_cap import Grip
        for grip in widget.findChildren(Grip):
            if not grip.property("_stack_grip"):
                grip.setProperty("_stack_grip", True)
                grip.installEventFilter(self)

    def _row_of(self, obj) -> QWidget | None:
        """The draggable row `obj` is, or the row whose grip it is."""
        rows = self._drag_owner["rows"]() if self._drag_owner else []
        widget = obj
        while widget is not None and widget is not self:
            if widget in rows:
                return widget
            widget = widget.parentWidget()
        return None

    def _drag_event(self, obj, e) -> bool:
        from utils.toonkit.key_cap import Grip
        kind = e.type()
        on_grip = isinstance(obj, Grip)
        if kind == QEvent.MouseButtonPress:
            if e.button() != Qt.LeftButton or self._drag is not None:
                return False
            row = self._row_of(obj)
            if row is None or (on_grip and not obj.is_active()):
                return False
            gy = e.globalPosition().y()
            self._press = dict(row=row, gy=gy, top=row.y(), scroll=self._scroll_value(),
                               now=gy)
            if on_grip:
                self._start_drag()
            return False                      # the row and the grip still see their press
        if self._press is None:
            return False
        if kind == QEvent.MouseMove and e.buttons() & Qt.LeftButton:
            self._press["now"] = e.globalPosition().y()
            if self._drag is None:
                if abs(self._press["now"] - self._press["gy"]) < T.DRAG_THRESHOLD:
                    return False
                if not self._start_drag():
                    self._press = None
                    return False
            self._follow_pointer()
            self._edge_check()
            return True
        if kind == QEvent.MouseButtonRelease and e.button() == Qt.LeftButton:
            self._press["now"] = e.globalPosition().y()
            if self._drag is not None:
                self._follow_pointer()
                self._drop()
                self._press = None
                return not on_grip            # a drag is not a click (the grip resets itself)
            self._press = None
        return False

    def _start_drag(self) -> bool:
        owner, press = self._drag_owner, self._press
        row = press["row"]
        rows = list(owner["rows"]())
        if row not in rows or len(rows) < 2 or not owner["can_drag"](row):
            return False
        before = owner.get("before_drag")
        if before is not None and before() is False:
            return False
        rows = list(owner["rows"]())          # closing an editor may rebuild
        if row not in rows or self._drag_owner is None:
            return False
        for w in rows:                         # start from settled places
            motion.stop(self, f"flip{id(w)}")
            motion.stop(self, f"gap{id(w)}")
            self._lifts.pop(w, None)
        self.relayout()
        pinned = [not owner["can_drag"](w) for w in rows]
        lo = 0
        while lo < len(rows) - 1 and pinned[lo]:
            lo += 1
        hi = len(rows) - 1
        while hi > lo and pinned[hi]:
            hi -= 1
        index = rows.index(row)
        # From the row's settled place now: an editor closed above it moved
        # it, and the press must not count that as the player's move.
        press["top"] = row.y()
        press["scroll"] = self._scroll_value()
        self._drag = dict(row=row, rows=rows, slots=[w.y() for w in rows], start=index,
                          index=index, lo=lo, hi=hi)
        if self._backing is None:
            self._backing = _DragBacking(self, is_dark=self._dark)
        self._backing.apply_theme(self._dark)
        self._backing.setGeometry(row.geometry())
        self._backing.show()
        self._backing.raise_()
        row.raise_()
        row.setCursor(Qt.ClosedHandCursor)
        return True

    def _follow_pointer(self) -> None:
        """The dragged row under the pointer: where it was pressed, moved by
        the pointer and by any scrolling since, kept within the list."""
        d, press = self._drag, self._press
        if d is None or press is None:
            return
        slots = d["slots"]
        y = press["top"] + (press["now"] - press["gy"]) + \
            (self._scroll_value() - press["scroll"])
        y = max(slots[d["lo"]], min(slots[d["hi"]], y))
        row = d["row"]
        self._lifts[row] = y - slots[d["start"]]
        index = min(range(d["lo"], d["hi"] + 1), key=lambda i: abs(slots[i] - y))
        if index != d["index"]:
            d["index"] = index
            order = [w for w in d["rows"] if w is not row]
            order.insert(index, row)
            for place, w in enumerate(order):
                if w is not row:
                    self._slide_gap(w, slots[place] - slots[d["rows"].index(w)])
        self.relayout()

    def _slide_gap(self, widget: QWidget, lift: float) -> None:
        def frame(v: float, w=widget) -> None:
            if v:
                self._lifts[w] = v
            else:
                self._lifts.pop(w, None)
            self.relayout()

        motion.run(self, f"gap{id(widget)}", T.MS_DRAG_SLIDE, T.ease_slide(), frame,
                   start=self._lifts.get(widget, 0.0), end=float(lift))

    def _drop(self) -> None:
        drag, self._drag = self._drag, None
        self._stop_edge_scroll()
        row = drag["row"]
        row.unsetCursor()
        self._hide_backing()
        drawn = {w: w.y() for w in drag["rows"] if w in self._items}
        for w in drag["rows"]:
            motion.stop(self, f"gap{id(w)}")
            self._lifts.pop(w, None)          # (no relayout: the rows stay drawn)
        if drag["index"] != drag["start"]:
            self._drag_owner["on_drop"](row, drag["index"])
        self.slide_from({w: y for w, y in drawn.items() if w in self._items},
                        T.MS_DRAG_SLIDE)

    # Edge auto-scroll: the page holding the stack scrolls while a row is
    # dragged near its top or bottom edge (the launcher's shelf does the
    # same sideways), so a row can reach a place that is off screen.
    def _scroll_area(self) -> QAbstractScrollArea | None:
        widget = self.parentWidget()
        while widget is not None and not isinstance(widget, QAbstractScrollArea):
            widget = widget.parentWidget()
        return widget

    def _scroll_value(self) -> int:
        area = self._scroll_area()
        return area.verticalScrollBar().value() if area is not None else 0

    @staticmethod
    def edge_speed(y: float, height: int) -> float:
        """Scroll px per tick for a pointer at viewport y (negative: up)."""
        if y < T.EDGE_ZONE:
            depth = (T.EDGE_ZONE - max(0.0, y)) / T.EDGE_ZONE
            return -max(T.EDGE_MIN_STEP, T.EDGE_STEP * depth)
        if y > height - T.EDGE_ZONE:
            depth = (min(float(height), y) - (height - T.EDGE_ZONE)) / T.EDGE_ZONE
            return max(T.EDGE_MIN_STEP, T.EDGE_STEP * depth)
        return 0.0

    def _edge_check(self) -> None:
        area = self._scroll_area()
        if self._drag is None or self._press is None or area is None:
            self._stop_edge_scroll()
            return
        viewport = area.viewport()
        y = viewport.mapFromGlobal(QPoint(0, round(self._press["now"]))).y()
        self._edge_speed = self.edge_speed(y, viewport.height())
        if self._edge_speed and not self._edge_timer.isActive():
            self._edge_timer.start()
        elif not self._edge_speed:
            self._edge_timer.stop()

    def _edge_tick(self) -> None:
        area = self._scroll_area()
        if self._drag is None or self._press is None or area is None or not self._edge_speed:
            self._stop_edge_scroll()
            return
        bar = area.verticalScrollBar()
        before = bar.value()
        bar.setValue(before + round(self._edge_speed))
        if bar.value() != before:
            self._follow_pointer()

    def _hide_backing(self) -> None:
        if self._backing is not None:
            self._backing.hide()

    def _stop_edge_scroll(self) -> None:
        self._edge_timer.stop()
        self._edge_speed = 0.0

    # ── motion ──────────────────────────────────────────────────────────
    def tops(self) -> dict:
        """Where each shown item's top is now (before any slide), by item:
        take it, change the list, then slide_from() it."""
        return {w: w.y() - round(self._lifts.get(w, 0)) for w in self._shown()}

    def slide_from(self, tops: dict, ms: int = T.MS_FLIP) -> list[QWidget]:
        """Items that moved since `tops` was taken slide from where they
        were to where they are now (first, last, invert, play). `tops` maps
        an item to its old top; an item it does not name stays put. Returns
        the items that moved."""
        self.relayout()
        moved = []
        for w in self._shown():
            old = tops.get(w)
            if old is None:
                continue
            delta = old - (w.y() - round(self._lifts.get(w, 0)))
            if not delta:
                continue
            moved.append(w)

            def frame(t: float, w=w, delta=delta) -> None:
                self._lifts[w] = delta * (1.0 - t)
                self.relayout()

            def done(w=w) -> None:
                self._lifts.pop(w, None)
                self.relayout()

            motion.out(self, f"flip{id(w)}", ms, frame, on_done=done)
        return moved

    def drop_in(self, widget: QWidget, ms: int = T.MS_ROW_NEW) -> bool:
        """rowNew: a new item drops in from 12 px up at 96 %, fading in, on
        the plate's spring, as one picture. Returns whether it moved (not
        under reduced motion, nor for an item not shown)."""
        if widget not in self._items:
            return False
        dy, scale = T.ROW_NEW
        curve = T.ease_plate()

        def frame(layer, _values, t: float) -> None:
            eased = curve.valueForProgress(t)
            layer.alpha = min(1.0, max(0.0, t * 1.6))
            layer.dy = dy * (1.0 - eased)
            layer.sx = layer.sy = scale + (1.0 - scale) * eased

        return fx.play(widget, "row", ms, None, None, frame)

    def send_out(self, widget: QWidget, on_done=None, ms: int = T.MS_ROW_OUT) -> None:
        """rowOut: an item leaves 24 px to the right at 96 %, fading out, as
        one picture; then on_done() (at once under reduced motion). It takes
        no input on the way. Taken out of the stack meanwhile, it stops and
        on_done is not called."""
        if widget not in self._items:
            if on_done is not None:
                on_done()
            return
        dx, scale = T.ROW_OUT
        curve = T.ease_css_in()
        widget.setEnabled(False)

        def frame(layer, _values, t: float) -> None:
            eased = curve.valueForProgress(t)
            layer.alpha = 1.0 - eased
            layer.dx = dx * eased
            layer.sx = layer.sy = 1.0 - (1.0 - scale) * eased

        if not fx.play(widget, "row", ms, None, None, frame, on_done=on_done):
            if on_done is not None:
                on_done()

    def play_in(self, first_delay: int = T.MS_ROW_DELAY) -> None:
        """Rows slide in from 18 px to the right and fade in, 32 ms apart."""
        for i, w in enumerate(self._shown()):
            delay = first_delay + min(i, 12) * T.MS_ROW_STAGGER

            def frame(t: float, w=w) -> None:
                self._offsets[w] = 18.0 * (1.0 - t)
                if isinstance(w, ToonWidget):
                    w.set_fade(min(1.0, max(0.0, t)))
                self.relayout()

            def done(w=w) -> None:
                self._offsets.pop(w, None)
                if isinstance(w, ToonWidget):
                    w.set_fade(1.0)
                self.relayout()

            motion.out(self, f"in{id(w)}", T.MS_ROW_IN, frame, delay=delay, on_done=done)


class _TextProxy:
    """Stands in for the QLabel the shared Settings builders expect a row's
    title and helper to be."""

    def __init__(self, get, set_):
        self._get, self._set = get, set_

    def text(self) -> str:
        return self._get()

    def setText(self, text: str) -> None:              # noqa: N802
        self._set(text)

    def setVisible(self, _visible: bool) -> None:      # noqa: N802
        pass

    def setToolTip(self, _text: str) -> None:          # noqa: N802
        pass


class Row(ToonWidget):
    def __init__(self, title: str, description: str | None = None, sub: bool = False,
                 rule: bool | None = None, parent=None, is_dark: bool | None = None):
        super().__init__(parent, is_dark)
        self._title = title
        self._sub = sub
        self._rule = (not sub) if rule is None else bool(rule)
        self._pad = SUB_ROW_PAD if sub else ROW_PAD
        self._title_font = fonts.ui(14, 700)
        self._desc = paint.Wrapped(description or "", fonts.ui(12, 400), 1.4)
        self._desc_tone = "tx2"
        self._desc_boxed = False
        self._leading: QWidget | None = None
        self._controls: list[QWidget] = []
        self._full: QWidget | None = None
        self._disabled = False
        self.label_widget = _TextProxy(lambda: self._title, self.set_title)
        self._helper_filter = None
        self.helper_widget = _TextProxy(lambda: self._desc.text, self._set_helper)
        policy = QSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)
        self.setAccessibleName(title)

    # ── content ─────────────────────────────────────────────────────────
    def title(self) -> str:
        return self._title

    def set_title(self, text: str) -> None:
        self._title = text
        self.setAccessibleName(text)
        self._name_controls()
        self._changed()

    def description(self) -> str:
        return self._desc.text

    def set_description(self, text: str | None, tone: str = "tx2", mono: bool = False,
                        boxed: bool = False) -> None:
        """`tone` is a token name (tx2, danger_text, ok_text, path_ink);
        `mono` sets it in the mono face (a version, a path); `boxed` puts it
        in a soft box that breaks anywhere (an install path)."""
        font = fonts.mono(11 if boxed else 11.5, 400) if mono else fonts.ui(12, 400)
        self._desc = paint.Wrapped(text or "", font, 1.4, anywhere=boxed)
        self._desc_tone = tone
        self._desc_boxed = bool(boxed)
        self._name_controls()
        self._changed()

    def set_helper_filter(self, fn) -> None:
        """What helper_widget.setText shows: fn(text) gives (text, tone,
        mono) for each text the shared builders push (the version line)."""
        self._helper_filter = fn

    def _set_helper(self, text: str) -> None:
        """helper_widget.setText: new words in the look the row has."""
        if self._helper_filter is not None:
            text, tone, mono = self._helper_filter(text)
            self.set_description(text, tone, mono)
            return
        self._desc.set_text((text or "").strip())
        self._name_controls()
        self._changed()

    def set_leading(self, widget: QWidget | None) -> None:
        """A widget before the text (a site's emblem)."""
        self._leading = widget
        if widget is not None:
            widget.setParent(self)
            widget.show()
        self._changed()

    @property
    def control_widget(self) -> QWidget | None:
        return self._controls[0] if self._controls else self._full

    def set_control(self, widget: QWidget) -> None:
        """The row's control, on the right. A control that says it prefers a
        line of its own (Segmented with long labels) gets one."""
        prefers = getattr(widget, "prefers_full_row", None)
        if prefers is not None and prefers():
            self.set_full_width_control(widget)
            return
        self._drop_controls()
        self.add_control(widget)

    def add_control(self, widget: QWidget) -> None:
        widget.setParent(self)
        widget.show()
        widget.installEventFilter(self)       # a control hidden later gives its room back
        self._controls.append(widget)
        self._name_control(widget)
        self._changed()

    # A control with no name of its own is named by its row, as a label names
    # its field, and described by the row's words: a screen reader on the
    # switch hears "Keep-Alive", then "Off. Presses a key on idle toons."
    # A name the kit worked out itself (a tooltip) does not count as its own.
    def _name_control(self, widget: QWidget) -> None:
        if not a11y.own_name(widget) or getattr(widget, "_a11y_by_row", False):
            widget._a11y_by_row = True
            widget.setAccessibleName(self._title)
        if not a11y.own_description(widget) or getattr(widget, "_a11y_desc_by_row", False):
            widget._a11y_desc_by_row = True
            widget.setAccessibleDescription(self._desc.text)
        a11y.refresh(widget)

    def _name_controls(self) -> None:
        for widget in self._controls + ([self._full] if self._full is not None else []):
            self._name_control(widget)

    def controls(self) -> list[QWidget]:
        return list(self._controls)

    def eventFilter(self, obj, e) -> bool:             # noqa: N802
        if e.type() in (QEvent.ShowToParent, QEvent.HideToParent) and obj in self._controls:
            self._changed()
        return False

    def set_full_width_control(self, widget: QWidget) -> None:
        self._drop_controls()
        widget.setParent(self)
        widget.show()
        self._full = widget
        self._name_control(widget)
        self._changed()

    def _drop_controls(self) -> None:
        for w in self._controls + ([self._full] if self._full is not None else []):
            w.removeEventFilter(self)
            w.hide()
            w.setParent(None)
        self._controls, self._full = [], None

    def is_row_disabled(self) -> bool:
        return self._disabled

    def set_row_disabled(self, disabled: bool, animate: bool | None = None) -> None:
        """Dim to 42 % and stop taking input (a sub-option whose parent is
        off). Coming back on, the row slides in 6 px from the left."""
        disabled = bool(disabled)
        if disabled == self._disabled:
            return
        self._disabled = disabled
        for w in self._controls + ([self._full] if self._full is not None else []):
            w.setEnabled(not disabled)
        if animate is None:
            animate = self.isVisible()
        start = self._dim
        end = T.DIM if disabled else 1.0
        if not animate:
            motion.stop(self, "dim")
            self.set_dim(end)
        else:
            motion.out(self, "dim", T.MS_SUB_OFF if disabled else T.MS_SUB_ON,
                       lambda t: self.set_dim(start + (end - start) * t))
        parent = self.parentWidget()
        if parent is not None:
            parent.update()

    def _changed(self) -> None:
        self._place()
        self.updateGeometry()
        self.update()

    # ── layout ──────────────────────────────────────────────────────────
    def _shown_controls(self) -> list[QWidget]:
        return [w for w in self._controls if not w.isHidden()]

    def _controls_size(self) -> tuple[int, int]:
        """Width, and height without the lips, of the controls side by side."""
        shown = self._shown_controls()
        if not shown:
            return 0, 0
        hints = [w.sizeHint() for w in shown]
        return (sum(h.width() for h in hints) + CONTROL_GAP * (len(hints) - 1),
                max(h.height() - getattr(w, "lip", 0) for h, w in zip(hints, shown)))

    def _controls_lip(self) -> int:
        return max((getattr(w, "lip", 0) for w in self._shown_controls()), default=0)

    def _leading_width(self) -> int:
        return (self._leading.sizeHint().width() + ROW_GAP_X) if self._leading else 0

    def _below(self, width: int) -> bool:
        """The controls go on a line under the text when beside it they
        would cut the title short (three keys on one row)."""
        cw, _ch = self._controls_size()
        if not cw or not self._title:
            return False
        room = width - self._leading_width() - cw - ROW_GAP_X
        return room < paint.text_width(self._title, self._title_font)

    def _text_width(self, width: int) -> int:
        cw, _ch = self._controls_size()
        beside = cw + ROW_GAP_X if cw and not self._below(width) else 0
        return max(60, width - self._leading_width() - beside)

    def _desc_height(self, width: int) -> int:
        """The description's height, its box included."""
        if not self._desc.text:
            return 0
        inner = self._text_width(width) - (2 * BOX_PAD[0] if self._desc_boxed else 0)
        d = self._desc.layout(inner)
        return d + (2 * BOX_PAD[1] if self._desc_boxed else 0)

    def _desc_gap(self) -> int:
        return BOX_GAP if self._desc_boxed else 2

    def _text_height(self, width: int) -> int:
        h = TITLE_H if self._title else 0
        d = self._desc_height(width)
        if d:
            h += (self._desc_gap() if h else 0) + d
        return h

    def _first_line_height(self, width: int) -> int:
        _cw, ch = self._controls_size()
        lead = self._leading.sizeHint().height() if self._leading else 0
        return max(self._text_height(width), 0 if self._below(width) else ch, lead)

    def height_for(self, width: int) -> int:
        top = (T.BORDER if self._rule else 0) + self._pad
        h = top + self._first_line_height(width)
        if self._below(width):
            h += ROW_GAP_Y + self._controls_size()[1] + self._controls_lip()
        h += self._pad
        if self._full is not None:
            h += ROW_GAP_Y + height_for(self._full, width)
        return h

    def hasHeightForWidth(self) -> bool:               # noqa: N802
        return True

    def heightForWidth(self, width: int) -> int:       # noqa: N802
        return self.height_for(width)

    def sizeHint(self) -> QSize:                       # noqa: N802
        w = self.width() if self.width() > 0 else 400
        return QSize(w, self.height_for(w))

    def minimumSizeHint(self) -> QSize:                # noqa: N802
        return QSize(160, ROW_PAD * 2 + TITLE_H)

    def _place(self) -> None:
        width = self.width()
        if width <= 0:
            return
        top = (T.BORDER if self._rule else 0) + self._pad
        line = self._first_line_height(width)
        if self._leading is not None:
            hint = self._leading.sizeHint()
            self._leading.setGeometry(QRect(0, top + (line - hint.height()) // 2,
                                            hint.width(), hint.height()))
        shown = self._shown_controls()
        below = self._below(width)
        y_full = top + line + ROW_GAP_Y
        if below:
            x = self._leading_width()
            for w in shown:
                hint = w.sizeHint()
                w.setGeometry(QRect(x, y_full, hint.width(), hint.height()))
                x += hint.width() + CONTROL_GAP
            y_full += self._controls_size()[1] + self._controls_lip() + ROW_GAP_Y
        else:
            x = width
            for w in reversed(shown):
                hint = w.sizeHint()
                face = hint.height() - getattr(w, "lip", 0)
                x -= hint.width()
                w.setGeometry(QRect(x, top + (line - face) // 2, hint.width(), hint.height()))
                x -= CONTROL_GAP
        if self._full is not None:
            self._full.setGeometry(QRect(0, y_full, width, height_for(self._full, width)))

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        self._place()

    def showEvent(self, e) -> None:
        # A control whose size changed while the row was hidden could not
        # say so (Qt's updateGeometry only tells a visible parent): lay out
        # again on the way in.
        super().showEvent(e)
        self._place()
        self.updateGeometry()

    def event(self, e) -> bool:
        if e.type() == QEvent.LayoutRequest:
            self._place()
            self.updateGeometry()
        return super().event(e)

    # ── paint ───────────────────────────────────────────────────────────
    def paintEvent(self, _e) -> None:
        t = self.t
        p = self.painter()
        width = self.width()
        if self._rule:
            paint.dashed_rule(p, 0, width, 0, t.ln)
        top = (T.BORDER if self._rule else 0) + self._pad
        line = self._first_line_height(width)
        text_h = self._text_height(width)
        x = self._leading_width()
        y = top + (line - text_h) / 2.0
        if self._title:
            paint.text_line(p, QRectF(x, y, self._text_width(width), TITLE_H), self._title,
                            self._title_font, t.tx)
            y += TITLE_H + self._desc_gap()
        if self._desc.text:
            tw = self._text_width(width)
            ink = getattr(t, self._desc_tone, t.tx2)
            if self._desc_boxed:
                px, py = BOX_PAD
                h = self._desc.layout(tw - 2 * px)
                paint.fill(p, QRectF(x, y, tw, h + 2 * py), T.R_PATH, t.kbg)
                self._desc.draw(p, x + px, y + py, ink)
            else:
                self._desc.layout(tw)
                self._desc.draw(p, x, y, ink)
        p.end()


class SubRows(RowStack):
    """Sub-options under a row: indented, behind a dotted rule. Add Row(...,
    sub=True) items. The rule dims with its rows."""

    INDENT = 8
    RULE = 3
    PAD_LEFT = 14
    PULL_UP = 2                      # the mock tucks the block under its parent

    def __init__(self, parent=None, is_dark: bool | None = None):
        super().__init__(0, parent, is_dark)
        # 10 px below the block, as the mock leaves.
        self.set_insets(self.INDENT + self.RULE + self.PAD_LEFT, 0, 0, 10)

    def set_off(self, off: bool, animate: bool | None = None) -> None:
        """Dim every row (the parent option is off)."""
        for w in self.items():
            if isinstance(w, Row):
                w.set_row_disabled(off, animate)

    def paintEvent(self, _e) -> None:
        rows = [w for w in self._shown() if isinstance(w, Row)]
        if not rows:
            return
        p = self.painter()
        dims = [w.fade() for w in rows]
        p.setOpacity(max(dims))
        t = self.t
        paint.dotted_rule_v(p, self.INDENT, 0, self.height() - self._insets[3],
                            t.edge if t.is_dark else t.kbd, self.RULE)
        p.end()


class SectionHead(ToonWidget):
    """A heading inside a page: Fredoka 18 / 600, an optional 24 px logo."""

    a11y_role = a11y.Role.Heading

    def __init__(self, title: str, logo: QPixmap | None = None, first: bool = False,
                 parent=None, is_dark: bool | None = None):
        super().__init__(parent, is_dark)
        self._title = title
        self._logo = logo if logo is not None and not logo.isNull() else None
        self._first = first
        self._font = fonts.display(18, 600)
        self.setAccessibleName(title)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def title(self) -> str:
        return self._title

    def height_for(self, _width: int) -> int:
        return (0 if self._first else 14) + 24 + 8

    def sizeHint(self) -> QSize:                       # noqa: N802
        return QSize(200, self.height_for(200))

    def paintEvent(self, _e) -> None:
        p = self.painter()
        y = 0 if self._first else 14
        x = 0.0
        if self._logo is not None:
            p.setRenderHint(p.RenderHint.SmoothPixmapTransform, True)
            src = self._logo
            scale = min(24 / max(1, src.width()), 24 / max(1, src.height()))
            w, h = src.width() * scale, src.height() * scale
            p.drawPixmap(QRectF((24 - w) / 2.0, y + (24 - h) / 2.0, w, h), src,
                         QRectF(src.rect()))
            x = 24 + 8
        paint.text_line(p, QRectF(x, y, self.width() - x, 24), self._title, self._font,
                        self.t.tx)
        p.end()


class Note(ToonWidget):
    """A footnote: 12 px, secondary ink, under a dashed rule."""

    a11y_role = a11y.Role.StaticText

    def a11y_name(self) -> str:
        return self._text.text

    def __init__(self, text: str, rule: bool = True, parent=None,
                 is_dark: bool | None = None):
        super().__init__(parent, is_dark)
        self._text = paint.Wrapped(text, fonts.ui(12, 400), 1.4)
        self._rule = rule
        policy = QSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)

    def text(self) -> str:
        return self._text.text

    def set_text(self, text: str) -> None:
        self._text.set_text(text)
        self.updateGeometry()
        self.update()

    def height_for(self, width: int) -> int:
        return (T.BORDER if self._rule else 0) + ROW_PAD + self._text.layout(width)

    def hasHeightForWidth(self) -> bool:               # noqa: N802
        return True

    def heightForWidth(self, width: int) -> int:       # noqa: N802
        return self.height_for(width)

    def sizeHint(self) -> QSize:                       # noqa: N802
        w = self.width() if self.width() > 0 else 400
        return QSize(w, self.height_for(w))

    def paintEvent(self, _e) -> None:
        p = self.painter()
        if self._rule:
            paint.dashed_rule(p, 0, self.width(), 0, self.t.ln)
        self._text.layout(self.width())
        self._text.draw(p, 0, (T.BORDER if self._rule else 0) + ROW_PAD, self.t.tx2)
        p.end()
