"""Custom window chrome for the frameless main window: resize-edge math,
control-button glyphs, the traffic-light control buttons, and the
WindowChromeController that wires drag / resize / window-state behavior.

Move and resize delegate to the compositor via QWindow.startSystemMove() /
startSystemResize(), which is the only reliable cross-platform path
(X11, Wayland, Windows) and preserves native snap/tiling. We never hand-roll
move()/resize() — that breaks on Wayland."""

from __future__ import annotations

from PySide6.QtCore import (
    Qt, QObject, QEvent, QPointF, QRectF, Property, QPropertyAnimation, QEasingCurve,
    SignalInstance,
)
from PySide6.QtGui import QColor, QIcon, QPainter, QPen
from PySide6.QtWidgets import QAbstractButton, QWidget, QHBoxLayout
from utils.widget_text import qt_text
from utils.widgets.window_chrome_style import (
    DOT_DIAMETER, TRAFFIC, glyph_pixel_size,
    hover_targets, brighten, inactive_grey,
)
import utils.motion as motion


# The toon look's window lights (toon redesign handoff, .lights): 15 px dots
# 8 apart with a hard 2 px lip, the dots at right 14 / top 16 of the band.
# Odd hit boxes keep each dot centred on whole pixels.
TOON_LIGHTS = {
    "colors": {
        "min": ("#ffbd2e", "#7a4e00"),
        "max": ("#28c840", "#0c5a1e"),
        "close": ("#ff5f57", "#7a1410"),
    },
    "diameter": 15,
    "hit": 21,
    "gap": 8,
    "lip": 2,
    "lip_alpha": 0.22,
    "right": 14,
    "top": 16,
}


def resize_edge_for_pos(x: int, y: int, w: int, h: int, margin: int = 6):
    """Return the Qt.Edge (or OR'd corner edges) for a point near the window
    frame, or None if the point is in the interior. Pure function for testing."""
    left = x <= margin
    right = x >= w - margin
    top = y <= margin
    bottom = y >= h - margin
    edges = Qt.Edge(0)
    if left:
        edges |= Qt.Edge.LeftEdge
    if right:
        edges |= Qt.Edge.RightEdge
    if top:
        edges |= Qt.Edge.TopEdge
    if bottom:
        edges |= Qt.Edge.BottomEdge
    # PySide6 6.10: Qt.Edge is a flag type; int() fails — use .value instead
    return edges if edges.value else None


def maximize_glyph(is_maximized: bool) -> str:
    """Glyph for the maximize/restore control."""
    return "❐" if is_maximized else "□"  # restore / maximize


class _TrafficDot(QAbstractButton):
    """A 22x22 button (comfortable hit area) that paints a centered 16px
    colored circle with a subtle tinted glyph. No QGraphicsEffect (avoids the
    paint-device conflict that effects cause with custom paintEvent)."""

    _VISUAL_DIAMETER = DOT_DIAMETER
    _HIT = 22

    def __init__(self, dot_color: str, glyph: str, glyph_color: str,
                 accessible_name: str, parent=None, *, diameter: int | None = None,
                 hit: int | None = None, lip: int = 0):
        super().__init__(parent)
        # The toon look's lights (TOON_LIGHTS): 15 px dots with a hard lip.
        if diameter is not None:
            self._VISUAL_DIAMETER = diameter
        if hit is not None:
            self._HIT = hit
        self._lip = lip
        self._dot_color = QColor(dot_color)
        self._glyph = glyph
        self._glyph_color = QColor(glyph_color)
        # interaction state
        self._dot_hovered = False
        self._pressed = False
        self._cluster_hovered = False   # driven by WindowChromeController.set_cluster_hovered
        self._window_focused = True     # driven by WindowChromeController.set_window_focused
        self._inactive_dot = QColor("#5a5d63")
        self._inactive_glyph = QColor("#33353a")
        # animated paint values
        self._glyph_opacity = 0.0       # hidden at rest; revealed on cluster hover
        self._dot_scale = 1.0
        self._brightness = 1.0
        self._glyph_anim = QPropertyAnimation(self, b"glyph_opacity", self)
        self._glyph_anim.setDuration(150); self._glyph_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._scale_anim = QPropertyAnimation(self, b"dot_scale", self)
        self._scale_anim.setDuration(130); self._scale_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._bright_anim = QPropertyAnimation(self, b"brightness", self)
        self._bright_anim.setDuration(130); self._bright_anim.setEasingCurve(QEasingCurve.OutCubic)
        self.setFixedSize(self._HIT, self._HIT)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)
        self.setAccessibleName(accessible_name)
        self.setToolTip(qt_text(accessible_name))

    def set_glyph(self, glyph: str):
        self._glyph = glyph
        self.update()

    def _glyph_pixel_size(self) -> int:
        """Glyph size derived from this dot's diameter (testable seam so the
        scaling can't silently regress to a hardcoded value)."""
        return glyph_pixel_size(self._VISUAL_DIAMETER)

    # --- animated paint properties (read by paintEvent) ---
    def _get_glyph_opacity(self): return self._glyph_opacity
    def _set_glyph_opacity(self, v): self._glyph_opacity = v; self.update()
    glyph_opacity = Property(float, _get_glyph_opacity, _set_glyph_opacity)

    def _get_dot_scale(self): return self._dot_scale
    def _set_dot_scale(self, v): self._dot_scale = v; self.update()
    dot_scale = Property(float, _get_dot_scale, _set_dot_scale)

    def _get_brightness(self): return self._brightness
    def _set_brightness(self, v): self._brightness = v; self.update()
    brightness = Property(float, _get_brightness, _set_brightness)

    def _set_target(self, anim, prop: bytes, value: float):
        """Animate `prop` to `value`, or jump instantly under reduced motion.
        Always stops any running animation first; no-op if already targeting."""
        name = bytes(prop).decode()
        if abs(getattr(self, name) - value) < 1e-6 and anim.state() != anim.State.Running:
            return
        anim.stop()
        if motion.is_reduced():
            setattr(self, name, value)
            self.update()
            return
        anim.setStartValue(getattr(self, name))
        anim.setEndValue(value)
        anim.start()

    def _glyph_opacity_rest(self) -> float:
        return 0.0  # glyphs hidden at rest; revealed on cluster hover

    def set_window_focused(self, v: bool):
        if self._window_focused == bool(v):
            return
        self._window_focused = bool(v)
        self.update()

    def set_inactive_colors(self, dot_hex: str, glyph_hex: str):
        self._inactive_dot = QColor(dot_hex)
        self._inactive_glyph = QColor(glyph_hex)
        if not self._window_focused:
            self.update()

    def set_cluster_hovered(self, v: bool):
        self._cluster_hovered = bool(v)
        self._recompute_targets()

    def _recompute_targets(self):
        scale, bright = hover_targets(self._pressed, self._dot_hovered)
        self._set_target(self._scale_anim, b"dot_scale", scale)
        self._set_target(self._bright_anim, b"brightness", bright)
        self._set_target(self._glyph_anim, b"glyph_opacity",
                         1.0 if self._cluster_hovered else self._glyph_opacity_rest())

    def _set_dot_hovered(self, v: bool):
        self._dot_hovered = bool(v)
        self._recompute_targets()

    def _set_pressed(self, v: bool):
        self._pressed = bool(v)
        self._recompute_targets()

    def enterEvent(self, event):
        self._set_dot_hovered(True)
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._set_dot_hovered(False)
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        super().mousePressEvent(event)
        if event.button() == Qt.LeftButton:
            self._set_pressed(True)

    def mouseReleaseEvent(self, event):
        # Clear pressed state BEFORE super(): super() emits `clicked`, whose slot
        # (e.g. close) can synchronously delete this widget — touching self after
        # that would hit a dead Qt wrapper. Qt's internal pressed state is
        # separate, so `clicked` still fires.
        self._set_pressed(False)
        super().mouseReleaseEvent(event)

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        dot = self._dot_color if self._window_focused else self._inactive_dot
        fill = QColor(brighten(dot.name(), self._brightness))
        cx = self.width() / 2.0
        cy = self.height() / 2.0
        p.save()
        p.translate(cx, cy); p.scale(self._dot_scale, self._dot_scale); p.translate(-cx, -cy)
        d = self._VISUAL_DIAMETER
        off = (self._HIT - d) / 2.0
        p.setPen(Qt.NoPen)
        if self._lip:
            p.setBrush(QColor(0, 0, 0, round(255 * TOON_LIGHTS["lip_alpha"])))
            p.drawEllipse(QRectF(off, off + self._lip, d, d))
        p.setBrush(fill)
        p.drawEllipse(QRectF(off, off, d, d))
        if self._glyph and self._glyph_opacity > 0.001:
            p.setOpacity(self._glyph_opacity)
            gcol = self._glyph_color if self._window_focused else self._inactive_glyph
            # The maximize/restore box glyphs (□/❐) are VECTOR-drawn, not font
            # glyphs: the font glyph's metrics don't match its rasterized ink, so
            # tightBoundingRect/AlignCenter both left it off-center (vertically,
            # then horizontally). A QPainter rect centered on (cx,cy) is
            # pixel-symmetric and deterministic. The minus (−) and close (×) center
            # correctly via AlignCenter, so they stay font glyphs.
            if self._glyph in (maximize_glyph(False), maximize_glyph(True)):
                self._paint_box_glyph(p, gcol, restore=(self._glyph == maximize_glyph(True)))
            else:
                p.setPen(gcol)
                f = p.font()
                f.setPixelSize(self._glyph_pixel_size())
                f.setBold(True)
                p.setFont(f)
                p.drawText(self.rect(), Qt.AlignCenter, self._glyph)
        p.restore()
        p.end()

    def _paint_box_glyph(self, p, color, restore: bool):
        """Vector maximize (□) / restore (❐) glyph centered on the dot center.
        Deterministic (font metrics for these glyphs didn't match their ink) and
        STROKE-ONLY — no occlusion fill — so it composites correctly at any
        glyph_opacity. Drawn inside paintEvent's scale transform, so it scales
        with the dot."""
        pen = QPen(color, 1.4)
        pen.setJoinStyle(Qt.MiterJoin)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        cx = self.width() / 2.0
        cy = self.height() / 2.0
        if not restore:
            side = 8.0
            p.drawRect(QRectF(cx - side / 2.0, cy - side / 2.0, side, side))
            return
        # Restore: a full front square + the back square's two protruding edges
        # (top + right). Union of the two centered on (cx, cy). Stroke-only.
        side = 7.0
        off = 2.5
        fx = cx - (side + off) / 2.0
        fy = cy - (side - off) / 2.0
        p.drawRect(QRectF(fx, fy, side, side))           # front square
        bx, by = fx + off, fy - off                       # back square (up-right)
        p.drawLine(QPointF(bx, by), QPointF(bx + side, by))               # back top edge
        p.drawLine(QPointF(bx + side, by), QPointF(bx + side, by + side))  # back right edge


class _TrafficCluster(QWidget):
    """Transparent fixed-size holder for the three control dots. Owns hover so
    moving the cursor between dots never flickers the cluster-hover state."""

    _GAP = 8

    def __init__(self, controller, parent=None, *, hit: int | None = None,
                 gap: int | None = None):
        super().__init__(parent)
        self._controller = controller
        self.hit = hit if hit is not None else _TrafficDot._HIT
        self.gap = gap if gap is not None else self._GAP
        self.setFixedSize(3 * self.hit + 2 * self.gap, self.hit)

    def enterEvent(self, event):
        self._controller.set_cluster_hovered(True)
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._controller.set_cluster_hovered(False)
        super().leaveEvent(event)


class _HeaderAppIcon(QAbstractButton):
    """Header brand icon pinned at the top-left corner, mirroring the
    traffic-light controls at top-right. A subdued brand mark at rest
    (opacity 0.75) that brightens to full on hover, and is held lit while its
    destination (the Credits page) is the active view. Opacity is animated via
    a Qt float Property read by paintEvent — NOT a QGraphicsEffect, which
    triggers the documented Py3.14/PySide6 paint-time GC SEGV (the dots paint
    opacity the same way for the same reason)."""

    _SIZE = 36
    _REST = 0.75
    _LIT = 1.0

    def __init__(self, icon: QIcon, parent=None):
        super().__init__(parent)
        self._icon = icon
        self._hovered = False
        self._active = False
        self._icon_opacity = self._REST
        self._op_anim = QPropertyAnimation(self, b"icon_opacity", self)
        self._op_anim.setDuration(150)
        self._op_anim.setEasingCurve(QEasingCurve.OutCubic)
        self.setFixedSize(self._SIZE, self._SIZE)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)
        self.setToolTip("About / Credits")
        self.setAccessibleName("About / Credits")

    # --- animated paint property (read by paintEvent) ---
    def _get_icon_opacity(self): return self._icon_opacity
    def _set_icon_opacity(self, v): self._icon_opacity = v; self.update()
    icon_opacity = Property(float, _get_icon_opacity, _set_icon_opacity)

    def _target_opacity(self) -> float:
        return self._LIT if (self._active or self._hovered) else self._REST

    def _apply_target(self):
        """Animate opacity toward the current target, or jump instantly under
        reduced motion. Stops any running animation first; no-op if already
        settled on the target."""
        value = self._target_opacity()
        if (abs(self._icon_opacity - value) < 1e-6
                and self._op_anim.state() != self._op_anim.State.Running):
            return
        self._op_anim.stop()
        if motion.is_reduced():
            self._set_icon_opacity(value)
            return
        self._op_anim.setStartValue(self._icon_opacity)
        self._op_anim.setEndValue(value)
        self._op_anim.start()

    def set_active(self, v: bool):
        """Hold the icon lit while True (Credits is the active page)."""
        v = bool(v)
        if self._active == v:
            return
        self._active = v
        self._apply_target()

    def _set_hovered(self, v: bool):
        self._hovered = bool(v)
        self._apply_target()

    def enterEvent(self, event):
        self._set_hovered(True)
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._set_hovered(False)
        super().leaveEvent(event)

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        p.setOpacity(self._icon_opacity)
        # QIcon.paint is DPR-aware (crisp on HiDPI); do NOT cache a fixed pixmap.
        self._icon.paint(p, self.rect(), Qt.AlignCenter)
        p.end()   # release the paint device explicitly (matches _TrafficDot)


class WindowChromeController(QObject):
    """Owns the custom window controls + drag/resize/state for a frameless
    main window. Construct only when custom chrome is active (the
    use_system_title_bar setting is off)."""

    _RESIZE_MARGIN = 6

    def __init__(self, window, header, parent=None, *, toon: bool = False):
        super().__init__(parent or window)
        self._win = window
        self._header = header
        self._toon = bool(toon)
        self._is_maximized = bool(window.isMaximized())
        self._logged_move_fail = False
        self._logged_resize_fail = False

        if self._toon:
            look = TOON_LIGHTS
            colors = look["colors"]
            hit = look["hit"]
            gap = look["gap"] - (hit - look["diameter"])
            dot = dict(diameter=look["diameter"], hit=hit, lip=look["lip"])
        else:
            colors, hit, gap, dot = TRAFFIC, None, None, {}
        self._cluster = _TrafficCluster(self, header, hit=hit, gap=gap)
        self.btn_min = _TrafficDot(colors["min"][0], "−", colors["min"][1], "Minimize", self._cluster, **dot)
        self.btn_max = _TrafficDot(colors["max"][0], maximize_glyph(self._is_maximized), colors["max"][1], "Maximize", self._cluster, **dot)
        self.btn_close = _TrafficDot(colors["close"][0], "×", colors["close"][1], "Close", self._cluster, **dot)
        self.btn_min.setObjectName("win_ctl_min")
        self.btn_max.setObjectName("win_ctl_max")
        self.btn_close.setObjectName("win_ctl_close")
        _lay = QHBoxLayout(self._cluster)
        _lay.setContentsMargins(0, 0, 0, 0); _lay.setSpacing(self._cluster.gap)
        _lay.addWidget(self.btn_min); _lay.addWidget(self.btn_max); _lay.addWidget(self.btn_close)

        self._window_focused = bool(window.isActiveWindow())
        for _b in (self.btn_min, self.btn_max, self.btn_close):
            _b.set_window_focused(self._window_focused)

        self.btn_min.clicked.connect(self._win.showMinimized)
        self.btn_max.clicked.connect(self._toggle_max_restore)
        self.btn_close.clicked.connect(self._win.close)

        # Watched on this window only: the widget (state, activation), its
        # header (resize), and its native window (QWidgetWindow), which gets
        # every press before Qt hands it to the child under the pointer, so
        # edge presses are seen even where the central widget covers the
        # window. Never an event filter on the application: with one, the
        # pointer events QtWebEngine forwards to its internal window crash
        # the process (PySide6 6.8 to 6.12).
        from utils.widgets.native_window_filter import filter_native_window
        window.installEventFilter(self)
        header.installEventFilter(self)
        filter_native_window(window, self)

    def _toggle_max_restore(self):
        if self._is_maximized:
            self._win.showNormal()
        else:
            self._win.showMaximized()

    def set_cluster_hovered(self, v: bool):
        for b in (self.btn_min, self.btn_max, self.btn_close):
            b.set_cluster_hovered(v)

    def set_window_focused(self, v: bool):
        self._window_focused = bool(v)
        for b in (self.btn_min, self.btn_max, self.btn_close):
            b.set_window_focused(v)

    def set_theme(self, is_dark: bool):
        dot_hex, glyph_hex = inactive_grey(bool(is_dark))
        for b in (self.btn_min, self.btn_max, self.btn_close):
            b.set_inactive_colors(dot_hex, glyph_hex)

    def _sync_window_state(self, is_maximized: bool):
        self._is_maximized = is_maximized
        self.btn_max.set_glyph(maximize_glyph(is_maximized))

    def reposition(self):
        """Pin the control cluster to the header's top-right corner. The toon
        look puts the dots themselves at right 14 / top 16."""
        if self._toon:
            look = TOON_LIGHTS
            inset = (look["hit"] - look["diameter"]) // 2
            x = self._header.width() - look["right"] - self._cluster.width() + inset
            self._cluster.move(x, look["top"] - inset)
            return
        x = self._header.width() - 12 - self._cluster.width()
        self._cluster.move(x, 12)

    def _press_action(self, obj, win_pos):
        """Decide what a left press maps to: ('resize', edge), ('move', None),
        or None. Pure given obj + a window-local QPoint. Control buttons are
        never hijacked (they handle their own clicks)."""
        # A control button handles its own click — never hijack a button press
        # into a window move OR an edge-resize (this check runs first by
        # design). In practice no header button sits within the resize margin,
        # so existing widgets are unaffected; this makes the header app icon's
        # clicks robust.
        if isinstance(obj, QAbstractButton):
            return None
        if not self._is_maximized:
            edge = resize_edge_for_pos(
                win_pos.x(), win_pos.y(),
                self._win.width(), self._win.height(), self._RESIZE_MARGIN,
            )
            if edge is not None:
                return ("resize", edge)
        if self._handles_its_own_press(obj):
            return None
        if obj is self._header or self._header.isAncestorOf(obj):
            return ("move", None)
        return None

    def _handles_its_own_press(self, obj) -> bool:
        """A button, or a painted control (the toon kit's keys are plain
        QWidgets with a clicked signal), or anything inside one, up to the
        header: never a window move or a maximize toggle."""
        while obj is not None and obj is not self._header and obj is not self._win:
            if isinstance(obj, QAbstractButton) or isinstance(
                    getattr(obj, "clicked", None), SignalInstance):
                return True
            obj = obj.parentWidget()
        return False

    def eventFilter(self, obj, event):
        # Guard against Shiboken teardown ordering: Qt may fire eventFilter
        # after Python has partially cleared this object's attributes. Read
        # both attrs via getattr so a partially-torn-down object can't raise.
        header = getattr(self, "_header", None)
        win = getattr(self, "_win", None)
        if header is None or win is None:
            return False
        et = event.type()
        if et == QEvent.Resize and obj is header:
            self.reposition()
            return False
        if et == QEvent.WindowStateChange and obj is win:
            self._sync_window_state(bool(win.isMaximized()))
            return False
        if et in (QEvent.WindowActivate, QEvent.WindowDeactivate, QEvent.ActivationChange) and obj is win:
            self.set_window_focused(bool(win.isActiveWindow()))
            return False
        if et in (QEvent.MouseButtonPress, QEvent.MouseButtonDblClick):
            # The press as the native window got it, aimed at the widget
            # under the pointer (the one Qt will hand it to).
            if event.button() != Qt.LeftButton or obj is not win.windowHandle():
                return False
            win_pos = event.position().toPoint()
            obj = win.childAt(win_pos) or win
            if et == QEvent.MouseButtonDblClick:
                if not self._handles_its_own_press(obj) and (
                    obj is header or header.isAncestorOf(obj)
                ):
                    self._toggle_max_restore()
                    return True
                return False
            action = self._press_action(obj, win_pos)
            if action is None:
                return False
            kind, edge = action
            wh = win.windowHandle()
            if kind == "resize":
                if wh is not None and not wh.startSystemResize(edge):
                    if not self._logged_resize_fail:
                        print("[chrome] startSystemResize unsupported on this platform")
                        self._logged_resize_fail = True
                return True
            # kind == "move"
            if wh is not None and not wh.startSystemMove():
                if not self._logged_move_fail:
                    print("[chrome] startSystemMove unsupported on this platform")
                    self._logged_move_fail = True
            return True
        return False
