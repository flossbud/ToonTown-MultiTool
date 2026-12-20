"""In-app overlay that replaces the floating ToonCustomizationDialog.

Owns:
  - _Panel:        the editor card, a two-pane shell: header (top) /
                   body [ left rail (preview + vertical section nav) |
                   section stack ] / footer (bottom)
  - ToonCustomizationOverlay: the host widget. Public API:
                              open_for, request_close,
                              close_and_discard, close_and_save.

The blurred backdrop is the shared `BackdropBlur` (imported below and aliased as
`_BackdropBlur`); see `utils/widgets/backdrop_blur.py`.

See docs/superpowers/specs/2026-05-26-customization-inline-panel-design.md
for the design contract.
"""

from __future__ import annotations

from copy import deepcopy
from typing import Optional

from PySide6.QtCore import (
    QEasingCurve,
    QParallelAnimationGroup,
    QPoint,
    QPropertyAnimation,
    QSize,
    Qt,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import QColor, QPixmap
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from utils.widget_text import plain_label
from utils.icon_factory import make_x_icon
from utils.motion import reduced_motion_enabled

from utils.widgets.backdrop_blur import BackdropBlur as _BackdropBlur
from utils.widgets.card_preview_widget import CardPreviewWidget
from utils.widgets.race_icon_grid import RaceIconGridWidget
from utils.saved_colors import SavedColorsStore
from utils.widgets.toon_customization_sections import (
    _CardSection,
    _PortraitSection,
    _PoseSection,
)


class _Panel(QFrame):
    """The editor card. Header / [rail: preview + nav | section stack] /
    footer. Emits high-level intent signals that the overlay routes."""

    # Default (fallback) size. The overlay calls fit_to() to size the panel
    # responsively to the window; PANEL_W/PANEL_H then become instance
    # attributes that the geometry + entry-animation code read back.
    PANEL_W = 760
    PANEL_H = 620
    # Responsive bounds. The panel is the primary editing surface, so it grows
    # to use the (now larger) pinwheel window instead of staying a tiny fixed
    # modal, clamped so it is never narrower than its own content (the Toon
    # section's pose row) nor wider than a comfortable editor card.
    MIN_W = 720
    MAX_W = 820
    MIN_H = 480
    MAX_H = 760
    MARGIN = 64  # breathing room reserved between the panel and the window edge
    HEADER_H = 44
    FOOTER_H = 52
    PREVIEW_H = 180
    RAIL_W = 200

    close_requested = Signal()
    cancel_requested = Signal()
    save_requested = Signal()
    reset_requested = Signal()
    section_changed = Signal(str)  # active pill name

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setObjectName("CustomizationPanel")
        # WA_StyledBackground + WA_TranslucentBackground let the QSS
        # rgba alpha composite against the parent's painted pixels
        # (the blurred backdrop) rather than against an opaque widget
        # surface. Without WA_TranslucentBackground the panel renders
        # as a solid #1f2230 even with alpha < 255 in the QSS.
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setStyleSheet(
            "QFrame#CustomizationPanel {"
            "  background: rgba(31, 34, 48, 240);"  # ~94 % alpha of #1f2230
            "  border: 1px solid #3a3f55;"
            "  border-radius: 12px;"
            "}"
        )
        self.setFixedSize(self.PANEL_W, self.PANEL_H)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        outer.addWidget(self._build_header())
        outer.addWidget(self._build_body(), 1)
        outer.addWidget(self._build_footer())

    def fit_to(self, available_w: int, available_h: int) -> None:
        """Size the panel responsively to the available overlay area.

        The old fixed 620x470 modal was far smaller than the enlarged
        pinwheel window AND smaller than its own content (the Toon section
        alone wants ~832x698), so content was clipped behind horizontal and
        vertical scrollbars. Here the panel grows to use the window, clamped
        to [MIN_W, MAX_W] x [MIN_H, MAX_H], and shrinks to fit rather than
        clip on an unusually small overlay. PANEL_W/PANEL_H become instance
        attributes the geometry + entry-animation code read back."""
        w = max(self.MIN_W, min(self.MAX_W, available_w - self.MARGIN))
        h = max(self.MIN_H, min(self.MAX_H, available_h - self.MARGIN))
        # On an unusually small overlay, shrink to fit rather than clip.
        w = min(w, max(360, available_w - 16))
        h = min(h, max(320, available_h - 16))
        self.PANEL_W = w
        self.PANEL_H = h
        self.setFixedSize(w, h)

    # -- subwidgets ------------------------------------------------------

    def _build_header(self) -> QWidget:
        bar = QWidget()
        bar.setFixedHeight(self.HEADER_H)
        row = QHBoxLayout(bar)
        row.setContentsMargins(16, 0, 8, 0)
        row.setSpacing(8)

        self.title_label = plain_label("Customize")
        self.title_label.setStyleSheet(
            "color: #e8e8f0; font-size: 15px; font-weight: 600;"
        )
        row.addWidget(self.title_label, 1)

        # Paint the X as a QIcon (not text). KDE Breeze elides
        # QPushButton text when it doesn't fit the button's content
        # rect, which makes a small text-glyph close button render as
        # an empty square. Icons are never elided.
        self.close_btn = QPushButton()
        self.close_btn.setIcon(make_x_icon(14, QColor("#e8e8f0")))
        self.close_btn.setIconSize(QSize(14, 14))
        self.close_btn.setFixedSize(28, 28)
        self.close_btn.setToolTip("Close (Esc)")
        self.close_btn.setStyleSheet(
            "QPushButton {"
            "  background: #353a52;"
            "  border: none; border-radius: 6px;"
            "}"
            "QPushButton:hover { background: #4a5070; }"
        )
        self.close_btn.clicked.connect(self.close_requested)
        row.addWidget(self.close_btn)
        return bar

    def _build_body(self) -> QWidget:
        """Horizontal split: left rail (preview + nav) | right section_stack."""
        body = QWidget()
        body.setStyleSheet("background: transparent;")
        row = QHBoxLayout(body)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        row.addWidget(self._build_rail())
        row.addWidget(self._build_section_stack(), 1)
        return body

    def _build_rail(self) -> QWidget:
        """Left rail: preview host on top, vertical nav list below."""
        rail = QFrame()
        rail.setObjectName("panelRail")
        rail.setFixedWidth(self.RAIL_W)
        rail.setStyleSheet(
            "QFrame#panelRail {"
            "  background: rgba(20, 23, 36, 210);"
            "  border-right: 1px solid #2a2f45;"
            "}"
        )
        self._rail = rail

        vbox = QVBoxLayout(rail)
        vbox.setContentsMargins(0, 0, 0, 0)
        vbox.setSpacing(0)

        # Preview host: CardPreviewWidget is installed by populate().
        self.preview_host = QWidget()
        self.preview_host.setFixedHeight(self.PREVIEW_H)
        vbox.addWidget(self.preview_host)

        # Vertical nav list.
        nav_widget = QWidget()
        nav_widget.setStyleSheet("background: transparent;")
        self.pill_row = QVBoxLayout(nav_widget)
        self.pill_row.setContentsMargins(8, 8, 8, 8)
        self.pill_row.setSpacing(4)
        self.pill_row.setAlignment(Qt.AlignTop)
        self._pill_group = QButtonGroup(nav_widget)
        self._pill_group.setExclusive(True)
        self._pill_group.idClicked.connect(self._on_nav_clicked)
        vbox.addWidget(nav_widget, 1)

        return rail

    def _build_section_stack(self) -> QWidget:
        self.section_stack = QStackedWidget()
        self.section_stack.setStyleSheet(
            "QStackedWidget { background: transparent; }"
        )
        return self.section_stack

    def _build_footer(self) -> QWidget:
        bar = QWidget()
        bar.setFixedHeight(self.FOOTER_H)
        row = QHBoxLayout(bar)
        row.setContentsMargins(16, 10, 16, 10)
        row.setSpacing(8)

        self.reset_btn = QPushButton("Reset all")
        self.reset_btn.setFixedHeight(32)
        self.reset_btn.setStyleSheet(self._secondary_btn_css())
        self.reset_btn.clicked.connect(self.reset_requested)
        row.addWidget(self.reset_btn)

        row.addStretch(1)

        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.setFixedHeight(32)
        self.cancel_btn.setStyleSheet(self._secondary_btn_css())
        self.cancel_btn.clicked.connect(self.cancel_requested)
        row.addWidget(self.cancel_btn)

        self.save_btn = QPushButton("Save")
        self.save_btn.setFixedHeight(32)
        self.save_btn.setDefault(True)
        self.save_btn.setStyleSheet(self._primary_btn_css())
        self.save_btn.clicked.connect(self.save_requested)
        row.addWidget(self.save_btn)
        return bar

    @staticmethod
    def _secondary_btn_css() -> str:
        return (
            "QPushButton {"
            "  background: #353a52; color: #c8c8d0;"
            "  border: none; border-radius: 6px;"
            "  padding: 0 14px; font-size: 13px;"
            "}"
            "QPushButton:hover { background: #4a5070; }"
        )

    @staticmethod
    def _primary_btn_css() -> str:
        return (
            "QPushButton {"
            "  background: #4a7cff; color: #ffffff;"
            "  border: none; border-radius: 6px;"
            "  padding: 0 14px; font-size: 13px; font-weight: 600;"
            "}"
            "QPushButton:hover { background: #5d8cff; }"
        )

    def _on_nav_clicked(self, index: int) -> None:
        self.section_stack.setCurrentIndex(index)
        btn = self._pill_group.button(index)
        if btn is not None:
            self.section_changed.emit(btn.text())

    # -- populate / public API ------------------------------------------

    def populate(
        self,
        *,
        game: str,
        toon_name: str,
        manager,
        dna: Optional[str] = None,
        skin_color: Optional[QColor] = None,
        auto_stem: Optional[str] = None,
        saved_store=None,
    ) -> None:
        self._game = game
        self._toon_name = toon_name
        self._manager = manager
        self._dna = dna
        self._skin = skin_color
        self._auto_stem = auto_stem
        # deepcopy, not dict(): the draft holds nested dicts (portrait
        # color/pattern, portrait.transform, silhouette) that the live-preview
        # handlers mutate in place. A shallow copy would alias the manager's
        # in-memory entry, so edits would leak into the store even on Discard
        # (the manager already returns a deep copy; this is defense-in-depth
        # and mirrors the deepcopy used for self._original).
        self._draft: dict = deepcopy(manager.get(game, toon_name))
        self._sections: dict[str, QWidget] = {}

        self.title_label.setText(f"Customize {toon_name}")

        # Tear down any previous content.
        while self.pill_row.count():
            item = self.pill_row.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()
        for btn in self._pill_group.buttons():
            self._pill_group.removeButton(btn)
        while self.section_stack.count():
            w = self.section_stack.widget(0)
            self.section_stack.removeWidget(w)
            w.deleteLater()

        # Preview widget lives in preview_host.
        prev_layout = self.preview_host.layout()
        if prev_layout is not None:
            while prev_layout.count():
                item = prev_layout.takeAt(0)
                w = item.widget()
                if w is not None:
                    w.deleteLater()
        else:
            prev_layout = QVBoxLayout(self.preview_host)
            prev_layout.setContentsMargins(0, 0, 0, 0)
        self._preview = CardPreviewWidget(
            self._game, self._toon_name, self._draft, dna=self._dna,
            skin_color=self._skin, auto_stem=self._auto_stem,
        )
        prev_layout.addWidget(self._preview, alignment=Qt.AlignHCenter)

        # Build layout per game.
        if self._game == "cc":
            self._build_cc_layout(saved_store=saved_store)
        else:
            self._build_ttr_layout(saved_store=saved_store)

    def _build_cc_layout(self, *, saved_store=None) -> None:
        """CC: purpose-built panel with no nav.

        Left rail  - live preview (already installed) + Disc controls
                     (_PortraitSection) + Card controls (_CardSection),
                     wrapped in a scroll area so they fit.
        Right pane - RaceIconGridWidget (gallery with pinned Auto row).
        """
        # Clear AlignTop so the scroll area can fill the rail below the preview.
        self.pill_row.setAlignment(Qt.Alignment(0))

        skin = self._skin or QColor("#d9a04e")

        portrait_section = self._make_portrait_section(saved_store)
        card_section = self._make_card_section(saved_store)

        # Pack both control groups into a scrollable rail widget.
        rail_controls = QWidget()
        rail_controls.setStyleSheet("background: transparent;")
        ctrl_vbox = QVBoxLayout(rail_controls)
        ctrl_vbox.setContentsMargins(8, 8, 8, 8)
        ctrl_vbox.setSpacing(6)

        disc_lbl = plain_label("Disc")
        disc_lbl.setStyleSheet(
            "color: #aab; font-size: 11px; font-weight: 600;"
        )
        ctrl_vbox.addWidget(disc_lbl)
        ctrl_vbox.addWidget(portrait_section)

        card_lbl = plain_label("Card")
        card_lbl.setStyleSheet(
            "color: #aab; font-size: 11px; font-weight: 600;"
        )
        ctrl_vbox.addWidget(card_lbl)
        ctrl_vbox.addWidget(card_section)
        ctrl_vbox.addStretch(1)

        rail_scroll = QScrollArea()
        rail_scroll.setWidget(rail_controls)
        rail_scroll.setWidgetResizable(True)
        rail_scroll.setFrameShape(QScrollArea.NoFrame)
        rail_scroll.setStyleSheet("QScrollArea { background: transparent; }")
        self.pill_row.addWidget(rail_scroll)

        # Right pane: race icon gallery with pinned Auto row.
        grid = RaceIconGridWidget(
            skin_color=skin,
            selected_stem=self._draft.get("icon_stem"),
            auto_stem=self._auto_stem,
        )
        grid.selection_changed.connect(self._on_icon_stem)
        self.section_stack.addWidget(grid)

        # Register for the public setter API (no nav entries for CC).
        self._sections["Icon"] = grid
        self._sections["Card"] = card_section
        self._sections["Portrait"] = portrait_section

    def _build_ttr_layout(self, *, saved_store=None) -> None:
        """TTR: preview + nav pills in the rail; section_stack on the right."""
        # Restore AlignTop so nav pills pack at the top.
        self.pill_row.setAlignment(Qt.AlignTop)

        from utils.toon_customization_resolve import (
            resolve_pose, resolve_portrait_transform,
        )
        current_pose = resolve_pose(self._draft, "portrait")
        pose_section = _PoseSection(
            self._game, self._toon_name, self._dna, current_pose, saved_store=saved_store,
        )
        pose_section.pose_changed.connect(self._on_pose_changed)
        pose_section.transform_changed.connect(self._on_transform_changed)
        pose_section.silhouette_outline_changed.connect(self._on_silhouette_outline)
        pose_section.silhouette_shadow_changed.connect(self._on_silhouette_shadow)
        pose_section.set_transform_from_draft(resolve_portrait_transform(self._draft))
        sil = (self._draft.get("portrait") or {}).get("silhouette") or {}
        outline = sil.get("outline") or {}
        pose_section.set_silhouette_outline(
            outline.get("color"), outline.get("width"),
        )
        shadow = sil.get("shadow") or {}
        pose_section.set_silhouette_shadow(
            shadow.get("color"), shadow.get("softness"),
        )
        self._add_section("Toon", pose_section)

        card_section = self._make_card_section(saved_store)
        self._add_section("Card", card_section)

        portrait_section = self._make_portrait_section(saved_store)
        self._add_section("Portrait", portrait_section)

        if self._pill_group.buttons():
            self._pill_group.button(0).setChecked(True)
            self.section_stack.setCurrentIndex(0)

    def _make_card_section(self, saved_store) -> "_CardSection":
        """Build and signal-wire a _CardSection from the current draft."""
        sec = _CardSection(
            self._draft.get("accent"),
            self._draft.get("body"),
            saved_store=saved_store,
        )
        sec.accent_changed.connect(self._on_accent_changed)
        sec.body_changed.connect(self._on_body_changed)
        return sec

    def _make_portrait_section(self, saved_store) -> "_PortraitSection":
        """Build and signal-wire a _PortraitSection from the current draft."""
        sec = _PortraitSection(
            self._draft.get("portrait") or {}, saved_store=saved_store
        )
        sec.color_changed.connect(self._on_portrait_color)
        sec.gradient_changed.connect(self._on_portrait_gradient)
        sec.pattern_changed.connect(self._on_portrait_pattern)
        return sec

    def _add_section(self, name: str, widget: QWidget) -> None:
        self._sections[name] = widget
        btn = QPushButton(name)
        btn.setCheckable(True)
        btn.setFixedHeight(32)
        btn.setStyleSheet(
            "QPushButton {"
            "  background: transparent; color: #aab;"
            "  border: none; border-radius: 6px; padding: 0 12px;"
            "  font-size: 12px; text-align: left;"
            "}"
            "QPushButton:checked {"
            "  background: #2a3553; color: #ffffff;"
            "}"
            "QPushButton:hover:!checked {"
            "  background: rgba(255, 255, 255, 18);"
            "}"
        )
        idx = self.section_stack.count()
        self._pill_group.addButton(btn, idx)
        self.pill_row.addWidget(btn)

        # Wrap each section in a scroll area so long content doesn't clip.
        scroll = QScrollArea()
        scroll.setWidget(widget)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        scroll.setStyleSheet("QScrollArea { background: transparent; }")
        self.section_stack.addWidget(scroll)

    def section_names(self) -> list[str]:
        # CC uses a purpose-built layout with no nav; sections are held only
        # for the public setter API and are not navigable.
        if getattr(self, "_game", None) == "cc":
            return []
        return list(self._sections.keys())

    def section(self, name: str) -> QWidget:
        return self._sections[name]

    def draft(self) -> dict:
        return dict(self._draft)

    # -- Public setters used by tests + outside callers -----------------

    def set_body(self, hex_: Optional[str]) -> None:
        card_section: _CardSection = self._sections["Card"]
        card_section.set_body(hex_)
        self._on_body_changed(hex_)

    def set_accent(self, hex_: Optional[str]) -> None:
        card_section: _CardSection = self._sections["Card"]
        card_section.set_accent(hex_)
        self._on_accent_changed(hex_)

    def reset_all(self) -> None:
        self._draft = {}
        for name, w in self._sections.items():
            if isinstance(w, _CardSection):
                w.set_accent(None)
                w.set_body(None)
            elif isinstance(w, _PortraitSection):
                w.set_color(None)
                w.set_gradient(None)
                w.set_pattern(None, None)
            elif isinstance(w, _PoseSection):
                for t in w.tiles():
                    t.set_selected(t.pose == "portrait")
                w._current_pose = "portrait"
                if w._adjust_view is not None:
                    w._adjust_view.set_silhouette_outline_from_draft(None, None)
                    w._adjust_view.set_silhouette_shadow_from_draft(None, None)
                # Reset framing sliders to neutral so the zoom/rotate controls
                # reflect the cleared draft. Without this the sliders keep the
                # previous values and the next nudge re-applies a stale zoom.
                w.set_transform_from_draft((1.0, 0.0, 0.0, 0.0))
            elif isinstance(w, RaceIconGridWidget):
                w.select_auto()
        self._preview.set_draft(self._draft)

    def set_pose(self, pose: str) -> None:
        from utils.rendition_poses import POSE_NAMES
        if pose not in POSE_NAMES:
            return
        if "Toon" in self._sections:
            sec = self._sections["Toon"]
            if pose == sec._current_pose:
                self._on_pose_changed(pose)
                return
            sec._on_tile_clicked(pose)
        else:
            self._on_pose_changed(pose)

    def set_icon_stem(self, stem: Optional[str]) -> None:
        if self._game != "cc" or "Icon" not in self._sections:
            return
        grid = self._sections["Icon"]
        if stem is None:
            self._draft.pop("icon_stem", None)
            self._preview.set_draft(self._draft)
            return
        grid.select_stem(stem)
        self._on_icon_stem(stem)

    def set_portrait_color(self, hex_: Optional[str]) -> None:
        sec = self._sections["Portrait"]
        sec.set_color(hex_)
        self._on_portrait_color(hex_)

    def set_portrait_gradient(self, grad: Optional[dict]) -> None:
        sec = self._sections["Portrait"]
        sec.set_gradient(grad)
        self._on_portrait_gradient(grad)

    def set_portrait_pattern(self, name, color) -> None:
        sec = self._sections["Portrait"]
        sec.set_pattern(name, color)
        self._on_portrait_pattern(name, color)

    def set_silhouette_outline(self, hex_, width_key) -> None:
        if "Toon" in self._sections:
            sec = self._sections["Toon"]
            sec.set_silhouette_outline(hex_, width_key)
        else:
            self._on_silhouette_outline(hex_, width_key or "medium")

    def set_silhouette_shadow(self, hex_, softness_key) -> None:
        if "Toon" in self._sections:
            sec = self._sections["Toon"]
            sec.set_silhouette_shadow(hex_, softness_key)
        else:
            self._on_silhouette_shadow(hex_, softness_key or "medium")

    # -- Draft mutation handlers (mirror old dialog) --------------------

    def _on_icon_stem(self, stem: str) -> None:
        if stem:
            self._draft["icon_stem"] = stem
        else:
            self._draft.pop("icon_stem", None)
        self._preview.set_draft(self._draft)

    def _on_accent_changed(self, hex_: Optional[str]) -> None:
        if hex_ is None:
            self._draft.pop("accent", None)
        else:
            self._draft["accent"] = hex_
        self._preview.set_draft(self._draft)

    def _on_body_changed(self, hex_: Optional[str]) -> None:
        if hex_ is None:
            self._draft.pop("body", None)
        else:
            self._draft["body"] = hex_
        self._preview.set_draft(self._draft)

    def _on_pose_changed(self, pose: str) -> None:
        if pose == "portrait":
            self._draft.pop("pose", None)
        else:
            self._draft["pose"] = pose
        self._preview.set_draft(self._draft)

    def _on_transform_changed(self) -> None:
        sec = self._sections["Toon"]
        zoom, off_x, off_y, rot = sec.transform()
        portrait = self._draft.setdefault("portrait", {})
        if (
            abs(zoom - 1.0) < 1e-6
            and abs(off_x) < 1e-6
            and abs(off_y) < 1e-6
            and abs(rot) < 1e-6
        ):
            portrait.pop("transform", None)
        else:
            portrait["transform"] = {
                "zoom": zoom, "offset_x": off_x,
                "offset_y": off_y, "rotate": rot,
            }
        if not self._draft.get("portrait"):
            self._draft.pop("portrait", None)
        self._preview.set_draft(self._draft)

    def _on_silhouette_outline(self, hex_: Optional[str], width_key: Optional[str]) -> None:
        portrait = self._draft.setdefault("portrait", {})
        sil = portrait.setdefault("silhouette", {})
        if hex_ is None:
            sil.pop("outline", None)
        else:
            sil["outline"] = {"color": hex_, "width": width_key}
        if not sil:
            portrait.pop("silhouette", None)
        if not portrait:
            self._draft.pop("portrait", None)
        self._preview.set_draft(self._draft)

    def _on_silhouette_shadow(self, hex_, softness_key) -> None:
        portrait = self._draft.setdefault("portrait", {})
        sil = portrait.setdefault("silhouette", {})
        if hex_ is None:
            sil.pop("shadow", None)
        else:
            sil["shadow"] = {"color": hex_, "softness": softness_key}
        if not sil:
            portrait.pop("silhouette", None)
        if not portrait:
            self._draft.pop("portrait", None)
        self._preview.set_draft(self._draft)

    def _portrait_subdict(self) -> dict:
        return self._draft.setdefault("portrait", {})

    def _prune_portrait(self) -> None:
        if not self._draft.get("portrait"):
            self._draft.pop("portrait", None)

    def _on_portrait_color(self, hex_: Optional[str]) -> None:
        sub = self._portrait_subdict()
        if hex_ is None:
            sub.pop("color", None)
        else:
            sub["color"] = hex_
        self._prune_portrait()
        self._preview.set_draft(self._draft)

    def _on_portrait_gradient(self, grad: Optional[dict]) -> None:
        sub = self._portrait_subdict()
        if grad is None:
            sub.pop("gradient", None)
        else:
            sub["gradient"] = dict(grad)
        self._prune_portrait()
        self._preview.set_draft(self._draft)

    def _on_portrait_pattern(self, name: Optional[str], color: Optional[str]) -> None:
        sub = self._portrait_subdict()
        if name is None:
            sub.pop("pattern", None)
        else:
            sub["pattern"] = {"name": name, "color": color or "#ffffff"}
        self._prune_portrait()
        self._preview.set_draft(self._draft)

class _ConfirmPrompt(QWidget):
    """Inline confirm prompt shown over the panel when the user
    requests close with unsaved changes. Slides over the preview
    area; styling intentionally matches the panel chrome."""

    save_clicked = Signal()
    keep_clicked = Signal()
    discard_clicked = Signal()

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setObjectName("ConfirmPrompt")
        self.setStyleSheet(
            "QWidget#ConfirmPrompt {"
            "  background: rgba(31, 34, 48, 245);"
            "  border: 1px solid #4a5070;"
            "  border-radius: 10px;"
            "}"
        )
        outer = QVBoxLayout(self)
        outer.setContentsMargins(20, 16, 20, 16)
        outer.setSpacing(12)

        title = plain_label("Unsaved changes")
        title.setStyleSheet(
            "color: #e8e8f0; font-size: 15px; font-weight: 600;"
        )
        outer.addWidget(title)

        body = plain_label(
            "Save your edits, keep editing, or discard and close."
        )
        body.setWordWrap(True)
        body.setStyleSheet("color: #c8c8d0; font-size: 12px;")
        outer.addWidget(body)

        row = QHBoxLayout()
        row.setSpacing(8)
        row.addStretch(1)

        self.save_btn = QPushButton("Save")
        self.save_btn.setFixedHeight(30)
        self.save_btn.setStyleSheet(
            "QPushButton {"
            "  background: #4a7cff; color: #ffffff;"
            "  border: none; border-radius: 6px;"
            "  padding: 0 14px; font-size: 12px; font-weight: 600;"
            "}"
            "QPushButton:hover { background: #5d8cff; }"
        )
        self.save_btn.setDefault(True)
        self.save_btn.clicked.connect(self.save_clicked)

        self.keep_btn = QPushButton("Keep editing")
        self.keep_btn.setFixedHeight(30)
        self.keep_btn.setStyleSheet(
            "QPushButton {"
            "  background: transparent; color: #a0a8c0;"
            "  border: 1px solid #4a5070; border-radius: 6px;"
            "  padding: 0 14px; font-size: 12px;"
            "}"
            "QPushButton:hover { background: rgba(74, 80, 112, 60); }"
        )
        self.keep_btn.clicked.connect(self.keep_clicked)

        self.discard_btn = QPushButton("Discard")
        self.discard_btn.setFixedHeight(30)
        self.discard_btn.setStyleSheet(
            "QPushButton {"
            "  background: transparent; color: #e74a4a;"
            "  border: 1px solid #e74a4a; border-radius: 6px;"
            "  padding: 0 14px; font-size: 12px;"
            "}"
            "QPushButton:hover { background: rgba(231, 74, 74, 30); }"
        )
        self.discard_btn.clicked.connect(self.discard_clicked)

        row.addWidget(self.save_btn)
        row.addWidget(self.keep_btn)
        row.addWidget(self.discard_btn)
        outer.addLayout(row)


class _ResetConfirm(QWidget):
    """Inline confirm prompt shown over the panel when the user clicks
    'Reset all'. Slides over the preview area; styling matches the panel
    chrome. Only on Reset does the caller clear the draft."""

    reset_clicked = Signal()
    cancel_clicked = Signal()

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setObjectName("ResetConfirmPrompt")
        self.setStyleSheet(
            "QWidget#ResetConfirmPrompt {"
            "  background: rgba(31, 34, 48, 245);"
            "  border: 1px solid #4a5070;"
            "  border-radius: 10px;"
            "}"
        )
        outer = QVBoxLayout(self)
        outer.setContentsMargins(20, 16, 20, 16)
        outer.setSpacing(12)

        title = plain_label("Reset all customizations?")
        title.setStyleSheet(
            "color: #e8e8f0; font-size: 15px; font-weight: 600;"
        )
        outer.addWidget(title)

        body = plain_label("This will clear all your edits for this toon.")
        body.setWordWrap(True)
        body.setStyleSheet("color: #c8c8d0; font-size: 12px;")
        outer.addWidget(body)

        row = QHBoxLayout()
        row.setSpacing(8)
        row.addStretch(1)

        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.setFixedHeight(30)
        self.cancel_btn.setStyleSheet(
            "QPushButton {"
            "  background: transparent; color: #a0a8c0;"
            "  border: 1px solid #4a5070; border-radius: 6px;"
            "  padding: 0 14px; font-size: 12px;"
            "}"
            "QPushButton:hover { background: rgba(74, 80, 112, 60); }"
        )
        self.cancel_btn.clicked.connect(self.cancel_clicked)

        self.reset_btn = QPushButton("Reset")
        self.reset_btn.setFixedHeight(30)
        self.reset_btn.setStyleSheet(
            "QPushButton {"
            "  background: transparent; color: #e74a4a;"
            "  border: 1px solid #e74a4a; border-radius: 6px;"
            "  padding: 0 14px; font-size: 12px;"
            "}"
            "QPushButton:hover { background: rgba(231, 74, 74, 30); }"
        )
        self.reset_btn.clicked.connect(self.reset_clicked)

        row.addWidget(self.cancel_btn)
        row.addWidget(self.reset_btn)
        outer.addLayout(row)


class ToonCustomizationOverlay(QWidget):
    """Whole-window overlay that hosts the customization editor."""

    customization_changed = Signal(int, str)

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self._skip_animations_for_test = False
        self._slot: Optional[int] = None
        self._game: Optional[str] = None
        self._original: dict = {}
        self._active_anim_group = None

        self.setAttribute(Qt.WA_StyledBackground, True)
        # The overlay itself is invisible chrome; visuals come from
        # _BackdropBlur and _Panel.
        self.setStyleSheet("background: transparent;")

        self._backdrop = _BackdropBlur(self)
        # Panel is a CHILD of the backdrop (not the overlay) so the
        # panel's translucent fill composites against the backdrop's
        # blurred pixels. Sibling widgets in Qt don't alpha-blend with
        # each other; nesting forces correct compositing.
        self._panel = _Panel(self._backdrop)
        self._panel.close_requested.connect(self.request_close)
        self._panel.cancel_requested.connect(self.request_close)
        self._panel.save_requested.connect(self.close_and_save)
        self._panel.reset_requested.connect(self._on_reset_requested)

        self._confirm_prompt = _ConfirmPrompt(self)
        self._confirm_prompt.hide()
        self._confirm_prompt.save_clicked.connect(self.close_and_save)
        self._confirm_prompt.keep_clicked.connect(self._on_confirm_keep)
        self._confirm_prompt.discard_clicked.connect(self._on_confirm_discard)

        self._reset_confirm = _ResetConfirm(self)
        self._reset_confirm.hide()
        self._reset_confirm.reset_clicked.connect(self._on_reset_confirm_reset)
        self._reset_confirm.cancel_clicked.connect(self._on_reset_confirm_cancel)

        self.hide()

    # -- Public API -----------------------------------------------------

    def open_for(
        self,
        slot: int,
        game: str,
        toon_name: str,
        manager,
        dna: Optional[str] = None,
        skin_color: Optional[QColor] = None,
        auto_stem: Optional[str] = None,
        *,
        settings=None,
    ) -> None:
        self._slot = slot
        self._game = game
        self._manager = manager
        self._saved_store = SavedColorsStore(settings)

        self._panel.populate(
            game=game, toon_name=toon_name, manager=manager,
            dna=dna, skin_color=skin_color, auto_stem=auto_stem,
            saved_store=self._saved_store,
        )
        self._original = deepcopy(self._panel.draft())

        self._refresh_geometry()
        self._refresh_backdrop_pixmap()
        self._confirm_prompt.hide()
        self._reset_confirm.hide()
        self.show()
        self.raise_()
        self._panel.save_btn.setFocus()
        self._play_entry_animation()

    def request_close(self) -> None:
        if self._is_dirty():
            self._show_confirm_prompt()
        else:
            self.close_and_discard()

    def close_and_discard(self) -> None:
        self._confirm_prompt.hide()
        self._play_exit_animation(self.hide)

    def close_and_save(self) -> None:
        if self._slot is None or self._game is None:
            return
        toon_name = self._panel._toon_name
        self._manager.set(self._game, toon_name, self._panel.draft())
        self.customization_changed.emit(self._slot, self._game)
        self.close_and_discard()

    # -- Internals ------------------------------------------------------

    def _is_dirty(self) -> bool:
        return self._panel.draft() != self._original

    def _show_confirm_prompt(self) -> None:
        # Center the prompt horizontally over the panel; place it just
        # below the panel header so it covers the preview area.
        panel_geom = self._panel.geometry()
        prompt_w = 380
        prompt_h = 140
        x = panel_geom.x() + (panel_geom.width() - prompt_w) // 2
        y = panel_geom.y() + self._panel.HEADER_H + 30
        self._confirm_prompt.setGeometry(x, y, prompt_w, prompt_h)
        self._confirm_prompt.show()
        self._confirm_prompt.raise_()
        self._confirm_prompt.keep_btn.setFocus()

    def _on_confirm_keep(self) -> None:
        self._confirm_prompt.hide()
        self._panel.setFocus()

    def _on_confirm_discard(self) -> None:
        self._confirm_prompt.hide()
        self.close_and_discard()

    def _on_reset_requested(self) -> None:
        self._show_reset_confirm()

    def _show_reset_confirm(self) -> None:
        panel_geom = self._panel.geometry()
        prompt_w = 380
        prompt_h = 130
        x = panel_geom.x() + (panel_geom.width() - prompt_w) // 2
        y = panel_geom.y() + self._panel.HEADER_H + 30
        self._reset_confirm.setGeometry(x, y, prompt_w, prompt_h)
        self._reset_confirm.show()
        self._reset_confirm.raise_()
        self._reset_confirm.cancel_btn.setFocus()

    def _on_reset_confirm_reset(self) -> None:
        self._reset_confirm.hide()
        self._panel.reset_all()

    def _on_reset_confirm_cancel(self) -> None:
        self._reset_confirm.hide()
        self._panel.setFocus()

    def _refresh_geometry(self) -> None:
        parent = self.parentWidget()
        if parent is None:
            return
        self.setGeometry(parent.rect())
        self._backdrop.setGeometry(self.rect())
        # Size the panel to the (possibly enlarged) window. Skipped while an
        # entry/exit scale animation is running so we don't fight its
        # interpolated setFixedSize.
        if self._active_anim_group is None:
            self._panel.fit_to(self.width(), self.height())
        px = (self.width() - self._panel.PANEL_W) // 2
        py = (self.height() - self._panel.PANEL_H) // 2
        self._panel.move(max(0, px), max(0, py))

    def _refresh_backdrop_pixmap(self) -> None:
        parent = self.parentWidget()
        if parent is None:
            self._backdrop.set_source_pixmap(QPixmap())
            return
        # Grab the parent's current rendering. The overlay is hidden
        # at this point (we call show() AFTER this), so the grab is
        # of the underlying tab without the overlay on top.
        pix = parent.grab()
        self._backdrop.set_source_pixmap(pix)

    # -- Events ---------------------------------------------------------

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.request_close()
            event.accept()
            return
        super().keyPressEvent(event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._refresh_geometry()
        # On resize while open, re-grab the backdrop too.
        if self.isVisible():
            self._refresh_backdrop_pixmap()

    # -- Animation helpers -----------------------------------------------

    ENTRY_DURATION_MS = 220
    EXIT_DURATION_MS = 150
    BACKDROP_ENTRY_MS = 180
    BACKDROP_EXIT_MS = 130
    PANEL_SCALE_START = 0.85
    PANEL_SCALE_END = 1.00

    def _ensure_opacity_effects(self) -> None:
        # Backdrop has its own `opacity` Qt property (animated directly).
        # Only the panel needs a QGraphicsOpacityEffect: QFrame's default
        # QSS-driven paint plays nice with the effect, but a widget with
        # a custom QPainter(self) paintEvent (like _BackdropBlur) fights
        # the effect's source-pixmap renderer.
        if not hasattr(self, "_panel_opacity"):
            self._panel_opacity = QGraphicsOpacityEffect(self._panel)
            self._panel.setGraphicsEffect(self._panel_opacity)

    def _set_panel_scale(self, scale: float, origin: Optional[QPoint] = None) -> None:
        """Apply a CSS transform-like scale by resizing the panel
        proportionally and recentering. We avoid QGraphicsView /
        QGraphicsProxyWidget here because PySide6 6.11 has known bugs
        with opacity / blur effects inside proxies; instead we use
        simple geometry + an opacity effect.

        origin is unused for now; the spec calls for transform-origin
        at the pencil position but a centered scale reads almost
        identically at PANEL_W x PANEL_H scale 0.85 -> 1.0."""
        panel_w_scaled = int(self._panel.PANEL_W * scale)
        panel_h_scaled = int(self._panel.PANEL_H * scale)
        px = (self.width() - panel_w_scaled) // 2
        py = (self.height() - panel_h_scaled) // 2
        self._panel.setFixedSize(panel_w_scaled, panel_h_scaled)
        self._panel.move(max(0, px), max(0, py))

    def _restore_panel_scale(self) -> None:
        self._panel.setFixedSize(self._panel.PANEL_W, self._panel.PANEL_H)
        self._refresh_geometry()

    def _stop_active_animation(self) -> None:
        from PySide6.QtCore import QAbstractAnimation
        g = self._active_anim_group
        if g is not None and g.state() == QAbstractAnimation.Running:
            g.stop()
        self._active_anim_group = None

    def _play_entry_animation(self) -> None:
        if self._skip_animations_for_test or reduced_motion_enabled():
            self._ensure_opacity_effects()
            self._backdrop.opacity = 1.0
            self._panel_opacity.setOpacity(1.0)
            self._restore_panel_scale()
            return
        self._stop_active_animation()
        self._ensure_opacity_effects()
        self._backdrop.opacity = 0.0
        self._panel_opacity.setOpacity(0.0)
        self._set_panel_scale(self.PANEL_SCALE_START)

        group = QParallelAnimationGroup(self)

        a_back = QPropertyAnimation(self._backdrop, b"opacity", self)
        a_back.setStartValue(0.0)
        a_back.setEndValue(1.0)
        a_back.setDuration(self.BACKDROP_ENTRY_MS)
        a_back.setEasingCurve(QEasingCurve.OutCubic)
        group.addAnimation(a_back)

        a_panel = QPropertyAnimation(self._panel_opacity, b"opacity", self)
        a_panel.setStartValue(0.0)
        a_panel.setEndValue(1.0)
        a_panel.setDuration(self.ENTRY_DURATION_MS)
        a_panel.setEasingCurve(QEasingCurve.OutCubic)
        group.addAnimation(a_panel)

        # Scale: animate fixedSize from 85 % to 100 %. We use a
        # QVariantAnimation on a scalar and call _set_panel_scale
        # on each tick.
        a_scale = QVariantAnimation(self)
        a_scale.setStartValue(float(self.PANEL_SCALE_START))
        a_scale.setEndValue(float(self.PANEL_SCALE_END))
        a_scale.setDuration(self.ENTRY_DURATION_MS)
        curve = QEasingCurve(QEasingCurve.OutBack)
        curve.setOvershoot(1.3)
        a_scale.setEasingCurve(curve)
        a_scale.valueChanged.connect(
            lambda v: self._set_panel_scale(float(v))
        )
        group.addAnimation(a_scale)

        self._active_anim_group = group
        group.finished.connect(lambda: setattr(self, "_active_anim_group", None))
        group.finished.connect(self._restore_panel_scale)
        group.start(QParallelAnimationGroup.DeleteWhenStopped)

    def _play_exit_animation(self, on_finish) -> None:
        if self._skip_animations_for_test or reduced_motion_enabled():
            on_finish()
            return
        self._stop_active_animation()
        self._ensure_opacity_effects()
        group = QParallelAnimationGroup(self)

        a_back = QPropertyAnimation(self._backdrop, b"opacity", self)
        a_back.setStartValue(1.0)
        a_back.setEndValue(0.0)
        a_back.setDuration(self.BACKDROP_EXIT_MS)
        a_back.setEasingCurve(QEasingCurve.InCubic)
        group.addAnimation(a_back)

        a_panel = QPropertyAnimation(self._panel_opacity, b"opacity", self)
        a_panel.setStartValue(1.0)
        a_panel.setEndValue(0.0)
        a_panel.setDuration(self.EXIT_DURATION_MS)
        a_panel.setEasingCurve(QEasingCurve.InCubic)
        group.addAnimation(a_panel)

        a_scale = QVariantAnimation(self)
        a_scale.setStartValue(float(self.PANEL_SCALE_END))
        a_scale.setEndValue(float(self.PANEL_SCALE_START))
        a_scale.setDuration(self.EXIT_DURATION_MS)
        a_scale.setEasingCurve(QEasingCurve.InCubic)
        a_scale.valueChanged.connect(
            lambda v: self._set_panel_scale(float(v))
        )
        group.addAnimation(a_scale)

        def _done():
            self._restore_panel_scale()
            on_finish()
        self._active_anim_group = group
        group.finished.connect(lambda: setattr(self, "_active_anim_group", None))
        group.finished.connect(_done)
        group.start(QParallelAnimationGroup.DeleteWhenStopped)
