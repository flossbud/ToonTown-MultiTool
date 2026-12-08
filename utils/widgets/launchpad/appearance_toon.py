"""The Appearance sheet in the toon look (handoff 08 / 26; reference
demo-ui.js RP): one toon's look, edited where the window's other sheets open.

Left, the account's card as the launcher shows it, live. Right, one page:
Looks, Backdrop (Auto / Solid / Gradient and its wells), Pattern, Accent,
Pose, Framing, then Surprise me, Undo changes and Reset.

Changes apply as they are made: each one is written 300 ms after the last
(through the launcher's one save path, so the cards, the stage and the float
strips follow), and closing the sheet writes what is still waiting. Undo
changes puts back the whole stored entry the sheet opened with; it is the
visit's undo, since Surprise me can replace a saved look in one click.
Choosing another of the account's toons starts a new visit for that toon.

Behaviour that is not the sheet's own (building the draft from the stores,
writing it) stays with the launcher: the sheet talks to an AppearanceBackend.
"""
from __future__ import annotations

import copy
import dataclasses
import random
from typing import Optional

from PySide6.QtCore import QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFontMetrics
from PySide6.QtWidgets import QWidget

from utils import toonkit as tk
from utils.rendition_poses import POSE_NAMES
from utils.toonkit import look
from utils.toonkit import tokens as T
from utils.widgets.grandstand import palette as gp
from utils.widgets.grandstand.appearance_draft import (
    FILL_GRADIENT, FILL_SOLID, PATTERN_CHOICES, POSE_LABELS, AppearanceDraft,
    look_entry,
)
from utils.widgets.grandstand.model import PORTRAIT_RENDER, PORTRAIT_SPECIES
from utils.widgets.grandstand.toon import look_pieces as lp

look.register("appearance")

TITLE = "Appearance"
PAGE_COPY = ("Backdrop and pose follow this toon everywhere the launcher shows "
             "it. Changes apply as you make them.")
CAPTION = "On the launcher"
LOOKS_HELP = "A whole backdrop in one tap."
POSE_HELP = "Shown on the card and on the stage."
ACCENT_HELP = "The colour of this toon's name and portrait on the float strips."
FRAMING_HELP = "How the toon sits in its round portrait on the float strips."
DRAG_HINT = "Drag to move"
OTHER_TOONS = "Edit another toon's look"
SURPRISE = "Surprise me"
UNDO = "Undo changes"
RESET = "Reset"
CENTRE = "Centre"
FILLS = ("Auto", "Solid", "Gradient")
ACCENTS = ("Game", "Custom")
PATTERN_NONE = "None"
WAITING_TITLE = "No toon yet"
WAITING_BODY = ("A look belongs to a toon. Launch this account once so the "
                "launcher can discover its toon; its look can be chosen here "
                "after that.")
SPECIES_BODY = ("Corporate Clash publishes no render service, so {toon} is shown "
                "with the {species} race icon the launcher ships with. Backdrop, "
                "pattern and accent all still apply.")
NO_DNA_BODY = ("Poses need a toon render, and the launcher has not read {toon}'s "
               "look from the game yet. Play this toon once more and every pose "
               "becomes selectable here.")
NOTE_SAVES = "Saves to toon_customizations.json · {key}"

WRITE_DELAY_MS = 300
SIDE_W = 190                    # .p-side flex 0 0 190px
SIDE_PAD_TOP, SIDE_PAD_RIGHT = 26, 16
SIDE_GAP = 12
CARD_SIZE = QSize(174, 300)     # .p-card .cd
CAP_PT = 11
ZOOM_RANGE = (50, 300)          # percent
TURN_RANGE = (-180, 180)        # degrees
FRAME_GAP = 20


class AppearanceBackend:
    """What the sheet needs from the app. The launcher's is LaunchTabLooks."""

    def write(self, draft: AppearanceDraft) -> Optional[dict]:
        """Write the draft's changed groups onto the stored entry; return the
        entry now stored (None when there is nothing to store to)."""
        raise NotImplementedError

    def restore(self, game: str, toon_name: str, entry: dict) -> None:
        """Store `entry` whole for the toon (Undo changes)."""
        raise NotImplementedError

    def card_entry(self, game: str, account_id: str):
        """The account's RosterEntry as the launcher shows it, or None."""
        return None

    def toons(self, game: str, account_id: str) -> list[str]:
        """The account's toons by name, newest first."""
        return []

    def is_starred(self, game: str, account_id: str) -> bool:
        """The account whose toon the launcher greets (the card's star)."""
        return False

    def retarget(self, game: str, account_id: str, toon_name: str) -> None:
        """Open the sheet on another of the account's toons."""

    def strip_style(self) -> Optional[str]:
        return None

    def pixmap(self, game: str, toon_name: str, pose: str):
        """A render of the toon in `pose`, or None."""
        from utils.toon_renders import ToonRenders
        hit = ToonRenders.instance().pixmap_for(game, toon_name, pose)
        return hit[0] if hit is not None else None


class LaunchTabLooks(AppearanceBackend):
    """The launcher's stores, through the LaunchTab that owns them."""

    def __init__(self, launch_tab, settings_manager=None):
        self._tab = launch_tab
        self._settings = settings_manager

    def write(self, draft):
        return self._tab.write_look(draft.game, draft)

    def restore(self, game, toon_name, entry):
        self._tab.restore_look(game, toon_name, entry)

    def card_entry(self, game, account_id):
        view = getattr(self._tab, "grandstand", None)
        try:
            return view.entry_for(game, account_id) if view is not None else None
        except Exception:  # noqa: BLE001
            return None

    def toons(self, game, account_id):
        from utils.widgets.grandstand.draft import unique_toons
        try:
            records = unique_toons(self._tab._recent_toons.list(account_id))
        except Exception:  # noqa: BLE001
            return []
        return [r.toon_name for r in records if getattr(r, "toon_name", None)]

    def retarget(self, game, account_id, toon_name):
        self._tab.open_appearance_for_toon(game, toon_name, account_id)

    def is_starred(self, game, account_id):
        party = getattr(self._tab, "_party", None)
        try:
            return party is not None and party.star(game) == account_id
        except Exception:  # noqa: BLE001
            return False

    def strip_style(self):
        if self._settings is None:
            return None
        from utils.settings_keys import FLOAT_STRIP_STYLE
        try:
            return self._settings.get(FLOAT_STRIP_STYLE, None)
        except Exception:  # noqa: BLE001
            return None


# ── the side column ─────────────────────────────────────────────────────
class _Caption(tk.ToonWidget):
    """.p-cap: ON THE LAUNCHER, white on the sheet's blue."""

    def __init__(self, text: str, parent=None, is_dark=None):
        super().__init__(parent, is_dark)
        self._text = text.upper()
        self._font = tk.fonts.ui(CAP_PT, 700, spacing=0.08 * CAP_PT)
        self.setFixedHeight(QFontMetrics(self._font).height())
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)

    def text(self) -> str:
        return self._text

    def paintEvent(self, _e) -> None:
        p = self.painter()
        p.setFont(self._font)
        p.setPen(QColor("#ffffff"))                    # .p-cap: #fff on the sheet's blue
        p.drawText(QRectF(self.rect()), Qt.AlignHCenter | Qt.AlignVCenter, self._text)
        p.end()


class _Side(tk.ToonWidget):
    """.p-side: the live card, its caption, and the account's other toons."""

    def __init__(self, parent=None, is_dark=None):
        super().__init__(parent, is_dark)
        from utils.widgets.grandstand.toon.card import ToonRosterCard
        self.card = ToonRosterCard(self)
        self.card.set_card_size(CARD_SIZE)
        self.card.apply_theme(self._dark)      # not a ToonWidget: themed by hand
        self.card.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.card.setFocusPolicy(Qt.NoFocus)
        for child in self.card.findChildren(QWidget):
            child.setFocusPolicy(Qt.NoFocus)
        self.caption = _Caption(CAPTION, parent=self, is_dark=self._dark)
        self.toons = tk.DropKey(width=CARD_SIZE.width(), parent=self, is_dark=self._dark)
        self.toons.setAccessibleName(OTHER_TOONS)
        self.toons.setToolTip(OTHER_TOONS)
        self.toons.hide()

    def _place(self) -> None:
        w = self.width() - SIDE_PAD_RIGHT
        x = max(0, (w - CARD_SIZE.width()) // 2)
        y = SIDE_PAD_TOP
        self.card.move(x, y)
        y += CARD_SIZE.height() + SIDE_GAP
        self.caption.setGeometry(0, y, w, self.caption.height())
        y += self.caption.height() + SIDE_GAP
        hint = self.toons.sizeHint()
        self.toons.setGeometry(x, y, CARD_SIZE.width(), hint.height())

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        self._place()


class _PaletteSlot(tk.ToonWidget):
    """The palette under a row, as the reference wraps it inside the row:
    8 px under the row's line, the row's 12 px under it. It tucks up into
    the row's bottom pad (PULL_UP) and is hidden while no well is open."""

    PULL_UP = 4                 # the row's 12 px pad less the 8 px line gap
    BOTTOM = 12

    def __init__(self, parent=None, is_dark=None):
        super().__init__(parent, is_dark)
        self.palette_card = lp.SwatchPalette(parent=self, is_dark=self._dark)
        self.hide()

    def height_for(self, width: int) -> int:
        return self.palette_card.height_for(width) + self.BOTTOM

    def hasHeightForWidth(self) -> bool:               # noqa: N802
        return True

    def heightForWidth(self, width: int) -> int:       # noqa: N802
        return self.height_for(width)

    def sizeHint(self) -> QSize:                       # noqa: N802
        return QSize(400, self.height_for(400))

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        self.palette_card.setGeometry(0, 0, self.width(),
                                      self.palette_card.height_for(self.width()))


class _Wells(tk.ToonWidget):
    """.p-wells: one or two wells (and the gradient's swap key), 6 px apart."""

    lip = lp.TILE_LIP

    def __init__(self, parent=None, is_dark=None):
        super().__init__(parent, is_dark)
        self.items: list[QWidget] = []

    def add(self, widget: QWidget) -> QWidget:
        widget.setParent(self)
        self.items.append(widget)
        return widget

    def _shown(self) -> list[QWidget]:
        return [w for w in self.items if not w.isHidden()]

    def sizeHint(self) -> QSize:                       # noqa: N802
        shown = self._shown()
        if not shown:
            return QSize(0, lp.WELL_H + lp.TILE_LIP)
        width = sum(w.sizeHint().width() for w in shown) + lp.WELL_GAP * (len(shown) - 1)
        return QSize(width, lp.WELL_H + lp.TILE_LIP)

    def relayout(self) -> None:
        x = 0
        for w in self._shown():
            hint = w.sizeHint()
            y = 0 if hint.height() >= lp.WELL_H else (lp.WELL_H - hint.height()) // 2
            w.setGeometry(x, y, hint.width(), hint.height())
            x += hint.width() + lp.WELL_GAP
        self.updateGeometry()

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        self.relayout()


class _FramingPanel(tk.ToonWidget):
    """The framing preview with its hint on the left; Zoom, Turn and Centre
    beside it."""

    def __init__(self, parent=None, is_dark=None):
        super().__init__(parent, is_dark)
        self.disc = lp.FramingDisc(parent=self, is_dark=self._dark)
        self.hint = _Hint(DRAG_HINT, parent=self, is_dark=self._dark)
        self.zoom_label = _Hint("Zoom", left=True, parent=self, is_dark=self._dark)
        self.zoom = tk.Slider(100, *ZOOM_RANGE, step=5, suffix=" %", parent=self,
                              is_dark=self._dark)
        self.zoom.setAccessibleName("Zoom")
        self.turn_label = _Hint("Turn", left=True, parent=self, is_dark=self._dark)
        self.turn = tk.Slider(0, *TURN_RANGE, step=5, suffix="°", parent=self,
                              is_dark=self._dark)
        self.turn.setAccessibleName("Turn")
        self.centre = tk.SoftKey(CENTRE, size="sheet", parent=self, is_dark=self._dark)

    def height_for(self, _width: int) -> int:
        left = self.disc.height() + 6 + self.hint.height()
        right = (self.zoom.sizeHint().height() * 2 + 10 + 10
                 + self.centre.sizeHint().height())
        return max(left, right)

    def hasHeightForWidth(self) -> bool:               # noqa: N802
        return True

    def heightForWidth(self, width: int) -> int:       # noqa: N802
        return self.height_for(width)

    def sizeHint(self) -> QSize:                       # noqa: N802
        return QSize(400, self.height_for(400))

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        d = self.disc.width()
        self.disc.move(0, 0)
        self.hint.setGeometry(0, d + 6, d, self.hint.height())
        x = d + FRAME_GAP
        label_w = 44
        y = 0
        for label, slider in ((self.zoom_label, self.zoom), (self.turn_label, self.turn)):
            hint = slider.sizeHint()
            # The name sits on the track's middle line (the track is
            # centred in the slider's SWITCH_H; its lip hangs below).
            label.setGeometry(x, y + (T.SWITCH_H - label.height()) // 2, label_w, label.height())
            slider.setGeometry(x + label_w, y, hint.width(), hint.height())
            y += hint.height() + 10
        hint = self.centre.sizeHint()
        self.centre.setGeometry(x + label_w, y, hint.width(), hint.height())


class _Hint(tk.ToonWidget):
    """A small line of the secondary ink (the disc's 'Drag to move', the
    sliders' names)."""

    def __init__(self, text: str, left: bool = False, parent=None, is_dark=None):
        super().__init__(parent, is_dark)
        self._text = text
        self._left = left
        self._font = tk.fonts.ui(12, 600)
        self.setFixedHeight(QFontMetrics(self._font).height() + 2)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)

    def text(self) -> str:
        return self._text

    def paintEvent(self, _e) -> None:
        p = self.painter()
        p.setFont(self._font)
        p.setPen(self.t.tx2)
        align = (Qt.AlignLeft if self._left else Qt.AlignHCenter) | Qt.AlignVCenter
        p.drawText(QRectF(self.rect()), align, self._text)
        p.end()


class _Acts(tk.ToonWidget):
    """.s .acts: the sheet's keys in a row over a dashed rule."""

    PAD_TOP, PAD_BOTTOM, GAP = 12, 4, 8

    def __init__(self, keys: list[QWidget], parent=None, is_dark=None):
        super().__init__(parent, is_dark)
        self.keys = keys
        for key in keys:
            key.setParent(self)

    def height_for(self, _width: int) -> int:
        h = max(k.sizeHint().height() for k in self.keys)
        return T.BORDER + self.PAD_TOP + h + self.PAD_BOTTOM

    def hasHeightForWidth(self) -> bool:               # noqa: N802
        return True

    def heightForWidth(self, width: int) -> int:       # noqa: N802
        return self.height_for(width)

    def sizeHint(self) -> QSize:                       # noqa: N802
        return QSize(400, self.height_for(400))

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        x = 0
        for key in self.keys:
            hint = key.sizeHint()
            key.setGeometry(x, T.BORDER + self.PAD_TOP, hint.width(), hint.height())
            x += hint.width() + self.GAP

    def paintEvent(self, _e) -> None:
        p = self.painter()
        tk.paint.dashed_rule(p, 0, self.width(), 0, self.t.ln)
        p.end()


# ── the sheet ───────────────────────────────────────────────────────────
class ToonAppearanceSheet(tk.SheetFrame):
    """One toon's look. load() starts a visit; every change is written a
    moment later; undo_changes() puts back what the visit started from."""

    look_written = Signal(str, str)      # game, toon name

    def __init__(self, backend: AppearanceBackend, parent=None, is_dark=None):
        super().__init__(TITLE, parent, is_dark)
        self._backend = backend
        self._draft: Optional[AppearanceDraft] = None
        self._opened_entry: dict = {}
        self._changed_in_visit = False
        self._filling = False
        self._open_well: Optional[str] = None
        self._rng = random.Random()
        self._write_timer = QTimer(self)
        self._write_timer.setSingleShot(True)
        self._write_timer.setInterval(WRITE_DELAY_MS)
        self._write_timer.timeout.connect(self.write_now)

        self.side = _Side(is_dark=self._dark)
        self.set_side(self.side, SIDE_W)
        self.side.toons.currentIndexChanged.connect(self._on_toon_picked)

        # No sticker over this page (the reference has none): the copy runs
        # the page's width.
        self.page_ = tk.Page("", PAGE_COPY, tabbed=False, sticker_room=False,
                             is_dark=self._dark)
        self.page_.rows.setProperty(lp.HALO_HOST, True)   # selection outlines live here
        self.set_page(self.page_)
        self._build_rows()
        self._renders_hooked = False
        self._hook_renders()

    # ── building ────────────────────────────────────────────────────────
    def _build_rows(self) -> None:
        d = self._dark
        page = self.page_
        self.waiting_row = tk.Row(WAITING_TITLE, WAITING_BODY, is_dark=d)
        page.add(self.waiting_row)

        self.looks_row = tk.Row("Looks", LOOKS_HELP, is_dark=d)
        self.looks = lp.LooksGrid([(row[0], look_entry(i)) for i, row in enumerate(gp.LOOKS)],
                                  is_dark=d)
        self.looks.picked.connect(self._on_look)
        self.looks_row.set_full_width_control(self.looks)
        page.add(self.looks_row)

        self.backdrop_row = tk.Row("Backdrop", is_dark=d)
        self.fill_seg = tk.Segmented(list(FILLS), 0, is_dark=d)
        self.fill_seg.setAccessibleName("Backdrop fill")
        self.fill_seg.index_changed.connect(self._on_fill)
        self.backdrop_wells = _Wells(is_dark=d)
        self.well_color = self.backdrop_wells.add(lp.ColorWell("Backdrop colour", is_dark=d))
        self.well_g0 = self.backdrop_wells.add(lp.ColorWell("Gradient start", is_dark=d))
        icon = "swap" if "swap" in tk.icons.names() else "chevron_down"
        self.swap_key = self.backdrop_wells.add(tk.IconKey(
            icon, width=28, height=28, icon_px=14, tooltip="Swap the gradient's ends",
            is_dark=d))
        self.well_g1 = self.backdrop_wells.add(lp.ColorWell("Gradient end", is_dark=d))
        self.backdrop_row.add_control(self.fill_seg)
        self.backdrop_row.add_control(self.backdrop_wells)
        page.add(self.backdrop_row)
        self.backdrop_pal = _PaletteSlot(is_dark=d)
        page.add(self.backdrop_pal)

        self.pattern_row = tk.Row("Pattern", is_dark=d)
        self.pattern_seg = tk.Segmented([PATTERN_NONE] + [t for _k, t in PATTERN_CHOICES],
                                        0, is_dark=d)
        self.pattern_seg.setAccessibleName("Pattern")
        self.pattern_seg.index_changed.connect(self._on_pattern)
        self.pattern_wells = _Wells(is_dark=d)
        self.well_pc = self.pattern_wells.add(lp.ColorWell("Pattern colour", is_dark=d))
        self.pattern_row.add_control(self.pattern_seg)
        self.pattern_row.add_control(self.pattern_wells)
        page.add(self.pattern_row)
        self.pattern_pal = _PaletteSlot(is_dark=d)
        page.add(self.pattern_pal)

        self.accent_row = tk.Row("Accent", ACCENT_HELP, is_dark=d)
        self.accent_seg = tk.Segmented(list(ACCENTS), 0, is_dark=d)
        self.accent_seg.setAccessibleName("Accent")
        self.accent_seg.index_changed.connect(self._on_accent_mode)
        self.accent_wells = _Wells(is_dark=d)
        self.well_accent = self.accent_wells.add(lp.ColorWell("Accent colour", is_dark=d))
        self.accent_row.add_control(self.accent_seg)
        self.accent_row.add_control(self.accent_wells)
        page.add(self.accent_row)
        self.accent_pal = _PaletteSlot(is_dark=d)
        page.add(self.accent_pal)

        self.pose_row = tk.Row("Pose", POSE_HELP, is_dark=d)
        self.poses = lp.PoseGrid([(p, POSE_LABELS.get(p, p)) for p in POSE_NAMES], is_dark=d)
        self.poses.picked.connect(self._on_pose)
        self.pose_row.set_full_width_control(self.poses)
        page.add(self.pose_row)
        self.pose_note_row = tk.Row("Pose", "", is_dark=d)     # no render to pose
        page.add(self.pose_note_row)

        self.framing_row = tk.Row("Framing", FRAMING_HELP, is_dark=d)
        self.framing = _FramingPanel(is_dark=d)
        self.framing.disc.framing_dragged.connect(self._on_drag)
        self.framing.disc.drag_finished.connect(self._schedule_write)
        self.framing.zoom.value_changed.connect(self._on_zoom)
        self.framing.turn.value_changed.connect(self._on_turn)
        self.framing.centre.clicked.connect(self._on_centre)
        self.framing_row.set_full_width_control(self.framing)
        page.add(self.framing_row)

        self.surprise_key = tk.SoftKey(SURPRISE, size="sheet", is_dark=d)
        self.undo_key = tk.SoftKey(UNDO, size="sheet", is_dark=d)
        self.reset_key = tk.SoftKey(RESET, size="sheet", is_dark=d)
        self.surprise_key.clicked.connect(self._on_surprise)
        self.undo_key.clicked.connect(self.undo_changes)
        self.reset_key.clicked.connect(self._on_reset)
        self.acts = _Acts([self.surprise_key, self.undo_key, self.reset_key], is_dark=d)
        page.add(self.acts)
        self.note = tk.Note("", rule=False, is_dark=d)
        page.add(self.note)

        self._wells = {
            "color": (self.well_color, self.backdrop_pal),
            "g0": (self.well_g0, self.backdrop_pal),
            "g1": (self.well_g1, self.backdrop_pal),
            "pc": (self.well_pc, self.pattern_pal),
            "accent": (self.well_accent, self.accent_pal),
        }
        # Each well's outline, kept here: it lives in the rows (HALO_HOST)
        # while it shows, not beside its well.
        self._halos: dict[str, lp.Halo] = {}
        for key, (well, slot) in self._wells.items():
            well.clicked.connect(lambda k=key: self._toggle_well(k))
            self._halos[key] = lp.Halo(well)
        for slot in (self.backdrop_pal, self.pattern_pal, self.accent_pal):
            slot.palette_card.picked.connect(self._on_swatch)
        self.swap_key.clicked.connect(self._on_swap)

    def _hook_renders(self) -> None:
        try:
            from utils.toon_renders import ToonRenders
            ToonRenders.instance().render_landed.connect(self._on_render_landed)
            self._renders_hooked = True
        except Exception:  # noqa: BLE001
            self._renders_hooked = False

    # ── a visit ─────────────────────────────────────────────────────────
    def draft(self) -> Optional[AppearanceDraft]:
        return self._draft

    def account_id(self) -> Optional[str]:
        return self._draft.account_id if self._draft is not None else None

    def toon_name(self) -> Optional[str]:
        return self._draft.toon_name if self._draft is not None else None

    def load(self, draft: AppearanceDraft) -> None:
        """Start a visit on `draft`'s toon: what is stored now is what Undo
        changes goes back to."""
        if self._draft is not None and self._write_timer.isActive():
            self.write_now()
        self._draft = draft.copy()
        self._opened_entry = copy.deepcopy(draft.base)
        self._changed_in_visit = False
        self._open_well = None
        self.page_.scroll_to_top()
        self._fill()

    def can_undo(self) -> bool:
        return self._changed_in_visit

    def _fill(self) -> None:
        d = self._draft
        if d is None:
            return
        self._filling = True
        try:
            self.page_.set_header(d.toon_name or d.account_name or TITLE,
                                  PAGE_COPY if d.has_toon else "")
            has = d.has_toon
            self.waiting_row.setVisible(not has)
            for row in (self.looks_row, self.backdrop_row, self.pattern_row,
                        self.accent_row, self.acts):
                row.setVisible(has)
            self.framing_row.setVisible(has and d.can_frame)
            self._fill_pose_row()
            self._fill_controls()
            self._fill_toons()
            self.note.set_text(NOTE_SAVES.format(key=d.store_key) if has else "")
            self.note.setVisible(has)
            self.undo_key.setEnabled(self._changed_in_visit)
            self._refresh_art()
            self._refresh_card()
        finally:
            self._filling = False
        self.page_.rows.relayout()

    def _fill_pose_row(self) -> None:
        """The pose grid for a rendered toon; for one that cannot be drawn
        (Corporate Clash, or no look read yet) a row saying why."""
        d = self._draft
        posable = d.has_toon and d.mode == PORTRAIT_RENDER
        self.pose_row.setVisible(posable)
        self.pose_note_row.setVisible(d.has_toon and not posable)
        if d.mode == PORTRAIT_SPECIES:
            self.pose_note_row.set_description(SPECIES_BODY.format(
                toon=d.toon_name or "this toon",
                species=(d.species or "toon").replace("_", " ")))
        elif not posable:
            self.pose_note_row.set_description(
                NO_DNA_BODY.format(toon=d.toon_name or "this toon"))

    def _fill_controls(self) -> None:
        d = self._draft
        self.looks.set_current(self._matching_look())
        if d.fill == FILL_GRADIENT:
            fill = 2
        elif d.color:
            fill = 1
        else:
            fill = 0
        self.fill_seg.setCurrentIndex(fill)
        self.well_color.set_color(d.color or gp.DEFAULT_GRADIENT[0])
        self.well_g0.set_color(d.g_start)
        self.well_g1.set_color(d.g_end)
        self.well_color.setVisible(fill == 1)
        for w in (self.well_g0, self.swap_key, self.well_g1):
            w.setVisible(fill == 2)
        self.backdrop_wells.relayout()

        choices = d.pattern_choices()
        options = [PATTERN_NONE] + [label for _k, label in choices]
        if self.pattern_seg.options() != options:
            self.pattern_seg.set_options(options)
        self._pattern_keys = [None] + [key for key, _l in choices]
        index = self._pattern_keys.index(d.pat_name) if d.pat_name in self._pattern_keys else 0
        self.pattern_seg.setCurrentIndex(index)
        self.well_pc.set_color(d.pat_color)
        self.well_pc.setVisible(bool(d.pat_name))
        self.pattern_wells.relayout()

        custom = bool(d.accent)
        self.accent_seg.setCurrentIndex(1 if custom else 0)
        self.well_accent.set_color(d.resolved_accent())
        self.well_accent.setVisible(custom)
        self.accent_wells.relayout()

        self.poses.set_current(d.pose if d.can_pose else None)
        if d.can_frame:
            self.framing.zoom.setValue(round(d.zoom * 100))
            self.framing.turn.setValue(round(d.rotate))
        self.framing.disc.set_draggable(d.can_frame)
        self.framing.disc.set_style_name(self._backend.strip_style())
        self._show_well(self._open_well)
        for row in (self.backdrop_row, self.pattern_row, self.accent_row):
            row.updateGeometry()

    def _fill_toons(self) -> None:
        d = self._draft
        names = self._backend.toons(d.game, d.account_id) if d.has_toon else []
        if d.toon_name and d.toon_name not in names:
            names = [d.toon_name] + names
        box = self.side.toons
        box.blockSignals(True)
        try:
            box.clear()
            for name in names:
                box.addItem(name, name)
            if d.toon_name in names:
                box.setCurrentIndex(names.index(d.toon_name))
        finally:
            box.blockSignals(False)
        box.setVisible(len(names) > 1)

    # ── what the controls show of the draft ─────────────────────────────
    def _refresh_card(self) -> None:
        d = self._draft
        entry = self._backend.card_entry(d.game, d.account_id)
        if entry is None:
            from utils.widgets.grandstand.model import RosterEntry
            entry = RosterEntry(account_id=d.account_id, game=d.game, label=d.account_name,
                                username="", toon_name=d.toon_name, species=d.species,
                                dna=d.dna, accent=d.resolved_accent(), footer="",
                                portrait_mode=d.mode, state="idle", message="", raw_error="")
        entry = dataclasses.replace(
            entry, toon_name=d.toon_name, species=d.species, dna=d.dna,
            accent=d.resolved_accent(), pose=d.pose, look=d.preview_entry())
        self.side.card.set_entry(entry)
        self.side.card.set_starred(self._backend.is_starred(d.game, d.account_id))

    def _refresh_art(self) -> None:
        d = self._draft
        if d.mode == PORTRAIT_RENDER:
            for tile in self.poses.tiles():
                tile.set_art(self._backend.pixmap(d.game, d.toon_name, tile.pose))
            art = self._backend.pixmap(d.game, d.toon_name, d.pose)
        elif d.mode == PORTRAIT_SPECIES:
            art = None
        else:
            art = None
        self.framing.disc.set_portrait(d.resolved_accent(), d.species, art,
                                       (d.zoom, d.off_x, d.off_y, d.rotate))

    def _on_render_landed(self, game: str, name: str, pose: str) -> None:
        d = self._draft
        if d is None or game != d.game or name != d.toon_name or d.mode != PORTRAIT_RENDER:
            return
        pm = self._backend.pixmap(game, name, pose)
        if pm is None:
            return                      # a landing never clears
        tile = self.poses.tile(pose)
        if tile is not None:
            tile.set_art(pm)
        if pose == d.pose:
            self._refresh_art()
            self._refresh_card()

    # ── changes ─────────────────────────────────────────────────────────
    def _changed(self, bop: bool = True, hit: Optional[QWidget] = None) -> None:
        """The draft moved: show it, write it soon, and bop the card's head."""
        if self._filling:
            return
        self._changed_in_visit = True
        self._fill_after_change()
        self._schedule_write()
        if bop:
            self.side.card.head_bop()

    def _fill_after_change(self) -> None:
        self._filling = True
        try:
            self._fill_controls()
            self.undo_key.setEnabled(True)
            self._refresh_art()
            self._refresh_card()
        finally:
            self._filling = False

    def _schedule_write(self) -> None:
        self._write_timer.start()

    def write_now(self) -> None:
        """Write what is waiting, then measure the next change from what was
        written (a group changed and changed back must be written back)."""
        self._write_timer.stop()
        d = self._draft
        if d is None or not d.has_toon or not d.is_dirty():
            return
        stored = self._backend.write(d.copy())
        if stored is None:
            return
        d.base = copy.deepcopy(stored)
        d.opened = d._group_values()                 # noqa: SLF001 (the draft's own baseline)
        self.look_written.emit(d.game, d.toon_name)

    def undo_changes(self) -> None:
        """Put back the stored entry this visit started from, whole."""
        d = self._draft
        if d is None or not self._changed_in_visit:
            return
        self._write_timer.stop()
        self._backend.restore(d.game, d.toon_name, copy.deepcopy(self._opened_entry))
        fresh = AppearanceDraft.from_entry(
            account_id=d.account_id, account_name=d.account_name, game=d.game,
            toon_name=d.toon_name, species=d.species, dna=d.dna,
            accent_fallback=d.accent_fallback, entry=self._opened_entry)
        self._draft = fresh
        self._changed_in_visit = False
        self._open_well = None
        self._fill()
        self.side.card.head_bop()
        self.look_written.emit(d.game, d.toon_name)

    def _on_look(self, index: int) -> None:
        self._apply_look(index)
        self._open_well = None
        self._changed()

    def _apply_look(self, index: int) -> None:
        """A Look is a backdrop and its pattern (the reference's applyLook);
        the accent has its own row and stays as it is."""
        d = self._draft
        accent = d.accent
        d.apply_look(index)
        d.accent = accent

    def _matching_look(self) -> Optional[int]:
        """The Look the backdrop amounts to (the reference's isLook: fill,
        colours, pattern and, with a pattern, its colour; not the accent)."""
        d = self._draft
        for index, (_n, fill, start, end, pattern, pattern_color, _a) in enumerate(gp.LOOKS):
            if fill != d.fill or pattern != d.pat_name:
                continue
            if pattern and (d.pat_color or "").lower() != pattern_color.lower():
                continue
            if fill == FILL_GRADIENT:
                if ((d.g_start or "").lower(), (d.g_end or "").lower()) == (start, end):
                    return index
            elif (d.color or "").lower() == start:
                return index
        return None

    def _on_fill(self, index: int) -> None:
        if self._filling:
            return
        d = self._draft
        if index == 0:
            d.fill, d.color = FILL_SOLID, None
        elif index == 1:
            d.fill = FILL_SOLID
            d.color = d.color or d.g_start
        else:
            d.fill = FILL_GRADIENT
        self._open_well = None
        self._changed()

    def _on_pattern(self, index: int) -> None:
        if self._filling:
            return
        keys = getattr(self, "_pattern_keys", [None])
        self._draft.pat_name = keys[index] if 0 <= index < len(keys) else None
        self._open_well = None
        self._changed()

    def _on_accent_mode(self, index: int) -> None:
        if self._filling:
            return
        d = self._draft
        if index == 0:
            d.accent = None
            self._open_well = None
        else:
            d.accent = d.resolved_accent()
            self._open_well = "accent"
        self._changed()

    def _on_pose(self, pose: str) -> None:
        d = self._draft
        if d.pose == pose or not d.can_pose:
            return
        d.pose = pose
        tile = self.poses.tile(pose)
        self._changed()
        if tile is not None:
            tile.key_in()

    def _on_zoom(self, value: int) -> None:
        if self._filling:
            return
        self._draft.set_framing(zoom=value / 100.0)
        self._changed(bop=False)

    def _on_turn(self, value: int) -> None:
        if self._filling:
            return
        self._draft.set_framing(rotate=float(value))
        self._changed(bop=False)

    def _on_drag(self, off_x: float, off_y: float) -> None:
        self._draft.set_framing(off_x=off_x, off_y=off_y)
        self._changed_in_visit = True
        self._filling = True
        try:
            self.undo_key.setEnabled(True)
            self._refresh_art()
        finally:
            self._filling = False

    def _on_centre(self) -> None:
        self._draft.set_framing(zoom=1.0, off_x=0.0, off_y=0.0, rotate=0.0)
        self._changed(bop=False)

    def _on_swap(self) -> None:
        self._draft.swap_gradient()
        self._changed()

    def _on_surprise(self) -> None:
        """A random Look, pose and framing (today's Surprise me); the
        accent stays, as a Look leaves it."""
        d = self._draft
        accent = d.accent
        d.surprise(self._rng)
        d.accent = accent
        self._open_well = None
        self._changed()

    def _on_reset(self) -> None:
        self._draft.reset()
        self._open_well = None
        self._changed()

    # ── wells and their palette ─────────────────────────────────────────
    def _toggle_well(self, key: str) -> None:
        self._open_well = None if self._open_well == key else key
        self._show_well(self._open_well, animate=True)

    def open_well(self) -> Optional[str]:
        return self._open_well

    def _well_value(self, key: str) -> str:
        d = self._draft
        return {"color": d.color or d.g_start, "g0": d.g_start, "g1": d.g_end,
                "pc": d.pat_color, "accent": d.resolved_accent()}[key]

    def _show_well(self, key: Optional[str], animate: bool = False) -> None:
        for name, (well, slot) in self._wells.items():
            on = name == key and not well.isHidden()
            well.set_open(on)
            halo = self._halos[name]
            halo.set_color(self.t.sel)
            halo.set_on(on)
        for slot in (self.backdrop_pal, self.pattern_pal, self.accent_pal):
            wanted = key is not None and self._wells[key][1] is slot \
                and not self._wells[key][0].isHidden()
            if wanted:
                slot.palette_card.set_current(self._well_value(key))
            if wanted == slot.isHidden():
                slot.setVisible(wanted)
                if wanted and animate:
                    slot.palette_card.drop_in()
        self.page_.rows.relayout()

    def halo(self, key: str) -> lp.Halo:
        return self._halos[key]

    def _on_swatch(self, color: str) -> None:
        d = self._draft
        key = self._open_well
        if key is None:
            return
        if key == "g0":
            d.g_start, d.fill = color, FILL_GRADIENT
        elif key == "g1":
            d.g_end, d.fill = color, FILL_GRADIENT
        elif key == "color":
            d.color, d.fill = color, FILL_SOLID
        elif key == "pc":
            d.pat_color = color
        elif key == "accent":
            d.accent = color
        self._open_well = None
        self._changed()

    # ── the account's other toons ───────────────────────────────────────
    def _on_toon_picked(self, index: int) -> None:
        d = self._draft
        name = self.side.toons.itemData(index)
        if d is None or not name or name == d.toon_name:
            return
        self.write_now()
        self._backend.retarget(d.game, d.account_id, name)

    # ── leaving ─────────────────────────────────────────────────────────
    def hideEvent(self, e) -> None:
        # Closed, or another sheet took its place: what is waiting is
        # written now, and an open palette is put away.
        self.write_now()
        if self._open_well is not None:
            self._open_well = None
            self._show_well(None)
        super().hideEvent(e)

    def _theme_changed(self) -> None:
        super()._theme_changed()
        side = getattr(self, "side", None)
        if side is not None:
            side.card.apply_theme(self._dark)
        if getattr(self, "_wells", None):
            self._show_well(self._open_well)
