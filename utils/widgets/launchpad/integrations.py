"""Settings › Integrations: the web panel sites (web panels handoff, section 6).

A group card in the pink pair, after Float strips: one row per site (emblem,
name, who it is connected as, Connect / Disconnect, the "show on strips"
switch), the two app-wide switches and a footer note. Every control calls
the web panels controller (utils/webpanels/panels.py); the card only shows
its state. With no engine (available() False) the card is hidden.

Built from the sheet's own material (GroupCard, SheetRow, SheetToggle), so
it reads like the cards around it; the handoff's mock used an older card
recipe for sizes (46 px header disc, 40 x 22 switch, 13 px rows).
"""
from __future__ import annotations

import html

from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import QHBoxLayout, QSizePolicy, QToolButton, QWidget

from utils.asset_paths import asset_path
from utils.widgets.launchpad.material import (
    GroupCard, SheetRow, SheetToggle, note_label, sheet_palette,
)
from utils.webpanels.sites import SITES, TTRTRACKER

COLOR = "#b03064"          # the pink pair: fill / on
BORDER = "#d4548a"         #                border
TITLE = "Integrations"
SUB = "Sites that open from the strip"
PRELOAD_TITLE = "Load when a game starts"
PRELOAD_HELP = ("Sites load in the background, so sign-in and in-game prompts "
                "happen once, up front, and the window opens instantly.")
CLICK_AWAY_TITLE = "Close when I click away"
CLICK_AWAY_HELP = "Off keeps the window open until you press Esc or its close button."
FOOTER = "The switch on each row shows or hides that button on every strip."
EMBLEM = 34

# The link glyph (two chain links), stroke 2.3 in a 24 box.
_LINK = ('<path d="M10 13a5 5 0 0 0 7 0l3-3a5 5 0 0 0-7-7l-1 1"/>'
         '<path d="M14 11a5 5 0 0 0-7 0l-3 3a5 5 0 0 0 7 7l1-1"/>')


def link_icon(size: int = 15, color: str = "#ffffff") -> QIcon:
    from PySide6.QtSvg import QSvgRenderer
    svg = QByteArray((
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none"'
        f' stroke="{color}" stroke-width="2.3" stroke-linecap="round"'
        f' stroke-linejoin="round">{_LINK}</svg>').encode())
    pm = QPixmap(size * 2, size * 2)
    pm.setDevicePixelRatio(2.0)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, True)
    QSvgRenderer(svg).render(p, QRectF(0, 0, size, size))
    p.end()
    return QIcon(pm)


def subtitle_html(site, state, is_dark: bool = True) -> str:
    """'Connected as <b>name</b> · host', 'Connected · host' when the name
    could not be read, or 'Not connected · host' (TTR Tracker adds that it
    is for Toontown Rewritten only)."""
    host = html.escape(site.host)
    if state.connected:
        if state.account:
            strong = "#ffffff" if is_dark else sheet_palette(False)["row_title"]
            name = html.escape(state.account)
            return (f'Connected as <b style="color: {strong};">{name}</b>'
                    f" · {host}")
        return f"Connected · {host}"
    text = f"Not connected · {host}"
    if site.id == TTRTRACKER:
        text += " · Toontown Rewritten only"
    return text


def status_text(site, state) -> str:
    """subtitle_html in plain words, for a surface that paints its own text."""
    if state.connected:
        if state.account:
            return f"Connected as {state.account} · {site.host}"
        return f"Connected · {site.host}"
    text = f"Not connected · {site.host}"
    if site.id == TTRTRACKER:
        text += " · Toontown Rewritten only"
    return text


def toggle_connection(panels, site_id: str) -> None:
    """The Connect / Disconnect key. Connect is the player's opt-in: the
    site is switched on and opens in its own window (there may be no strip
    to dock under), Loading, then the page. Disconnect: back to Not
    connected."""
    if panels.site_state(site_id).connected:
        panels.disconnect_site(site_id)
    else:
        panels.connect_site(site_id)
        # On for every toon; Toon 1's opens (slot 0 with no game open).
        panels.pop_out(panels.lead_instance(site_id))


class _Emblem(QWidget):
    """The site's emblem, 34 px, clipped to a circle; greyed
    (grayscale(1) brightness(.7)) while not connected."""

    def __init__(self, emblem_file: str, parent=None) -> None:
        super().__init__(parent)
        self.setFixedSize(EMBLEM, EMBLEM)
        self._source = QPixmap(asset_path(emblem_file))
        self._grey = False
        self._cache: dict[tuple, QPixmap] = {}

    def set_grey(self, grey: bool) -> None:
        if bool(grey) != self._grey:
            self._grey = bool(grey)
            self.update()

    def is_grey(self) -> bool:
        return self._grey

    def _pixmap(self, device_px: int) -> QPixmap | None:
        if self._source.isNull():
            return None
        key = (device_px, self._grey)
        hit = self._cache.get(key)
        if hit is None:
            hit = self._source.scaled(device_px, device_px, Qt.KeepAspectRatioByExpanding,
                                      Qt.SmoothTransformation)
            if self._grey:
                from utils.strips.paint import dimmed_pixmap
                hit = dimmed_pixmap(hit, 0.0, 0.7)
            self._cache[key] = hit
        return hit

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        rect = QRectF(0, 0, EMBLEM, EMBLEM)
        clip = QPainterPath()
        clip.addEllipse(rect)
        p.setClipPath(clip)
        pm = self._pixmap(int(round(EMBLEM * (self.devicePixelRatioF() or 1.0))))
        if pm is not None:
            p.drawPixmap(rect, pm, QRectF(pm.rect()))
        else:
            p.fillPath(clip, QColor("#2e2e2e"))
        p.end()


class _Pill(QToolButton):
    """Connect (pink) or Disconnect (quiet): h 28, padding 0 13, radius 999,
    12/700."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setFixedHeight(28)
        self.setCursor(Qt.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self._primary = True
        self._is_dark = True

    def set_primary(self, primary: bool, text: str) -> None:
        self._primary = bool(primary)
        self.setText(text)
        self._restyle()

    def is_primary(self) -> bool:
        return self._primary

    def apply_theme(self, is_dark: bool) -> None:
        self._is_dark = bool(is_dark)
        self._restyle()

    def _restyle(self) -> None:
        if self._primary:
            fill, border, ink, hover = COLOR, BORDER, "#ffffff", BORDER
        elif self._is_dark:
            fill, border, ink = "rgba(255, 255, 255, 0.10)", "rgba(255, 255, 255, 0.20)", "#ffffff"
            hover = "rgba(255, 255, 255, 0.16)"
        else:
            pal = sheet_palette(False)
            fill, border, ink = "rgba(15, 23, 42, 0.06)", "rgba(15, 23, 42, 0.18)", pal["text"]
            hover = "rgba(15, 23, 42, 0.10)"
        self.setStyleSheet(
            "QToolButton {"
            f" background: {fill}; border: 1px solid {border}; border-radius: 14px;"
            f" color: {ink}; font-size: 12px; font-weight: 700; padding: 0 13px; }}"
            f"QToolButton:hover {{ background: {hover}; }}")


def _toggle(checked: bool, is_dark: bool) -> SheetToggle:
    toggle = SheetToggle(checked, COLOR, is_dark=is_dark)
    toggle.set_accent(COLOR, BORDER)
    return toggle


class _SiteRow(SheetRow):
    def __init__(self, site, panels, is_dark: bool, parent=None) -> None:
        super().__init__(site.name, " ", is_dark=is_dark, parent=parent)
        self.site = site
        self._panels = panels
        self.helper_widget.setTextFormat(Qt.RichText)
        self.emblem = _Emblem(site.emblem, self)
        top = self.layout().itemAt(0).layout()
        top.insertWidget(0, self.emblem, 0, Qt.AlignVCenter)
        controls = QWidget(self)
        controls.setStyleSheet("background: transparent;")
        cl = QHBoxLayout(controls)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(10)
        self.pill = _Pill(controls)
        self.pill.apply_theme(is_dark)
        self.pill.clicked.connect(self._on_pill)
        self.switch = _toggle(panels.site_state(site.id).show_on_strips, is_dark)
        self.switch.setParent(controls)
        self.switch.setToolTip(f"Show {site.name} on strips")
        self.switch.setAccessibleName(f"Show {site.name} on strips")
        self.switch.toggled.connect(
            lambda on, sid=site.id: self._panels.set_show_on_strips(sid, bool(on)))
        cl.addWidget(self.pill, 0, Qt.AlignVCenter)
        cl.addWidget(self.switch, 0, Qt.AlignVCenter)
        self.set_control(controls)
        self.refresh()

    def _on_pill(self) -> None:
        toggle_connection(self._panels, self.site.id)

    def refresh(self) -> None:
        st = self._panels.site_state(self.site.id)
        self.emblem.set_grey(not st.connected)
        self.helper_widget.setText(subtitle_html(self.site, st, self._is_dark))
        self.pill.set_primary(not st.connected, "Disconnect" if st.connected else "Connect")
        if self.switch.isChecked() != st.show_on_strips:
            self.switch.blockSignals(True)
            self.switch.setChecked(st.show_on_strips)
            self.switch.blockSignals(False)

    def apply_theme(self, is_dark: bool) -> None:
        super().apply_theme(is_dark)
        if hasattr(self, "pill"):
            self.pill.apply_theme(is_dark)
            self.switch.apply_theme(is_dark)
            self.refresh()


class IntegrationsCard(GroupCard):
    def __init__(self, panels, is_dark: bool = True, parent=None) -> None:
        super().__init__(COLOR, TITLE, link_icon(15), meta=SUB, is_dark=is_dark,
                         parent=parent)
        self.setObjectName("integrations_card")
        self._panels = panels
        self.site_rows: dict[str, _SiteRow] = {}
        for site in SITES:
            row = _SiteRow(site, panels, is_dark)
            self.site_rows[site.id] = row
            self.add_row(row)
        self.preload_row = SheetRow(PRELOAD_TITLE, PRELOAD_HELP, is_dark=is_dark)
        self.preload_toggle = _toggle(panels.preload(), is_dark)
        self.preload_toggle.setAccessibleName(PRELOAD_TITLE)
        self.preload_toggle.toggled.connect(lambda on: self._panels.set_preload(bool(on)))
        self.preload_row.set_control(self.preload_toggle)
        self.add_row(self.preload_row)
        self.click_away_row = SheetRow(CLICK_AWAY_TITLE, CLICK_AWAY_HELP, is_dark=is_dark)
        self.click_away_toggle = _toggle(panels.close_on_click_away(), is_dark)
        self.click_away_toggle.setAccessibleName(CLICK_AWAY_TITLE)
        self.click_away_toggle.toggled.connect(
            lambda on: self._panels.set_close_on_click_away(bool(on)))
        self.click_away_row.set_control(self.click_away_toggle)
        self.add_row(self.click_away_row)
        self.footer = note_label(FOOTER, is_dark)
        self.add_row(self.footer)
        panels.site_changed.connect(self._site_changed)
        panels.options_changed.connect(self._options_changed)
        self.setVisible(panels.available())

    def _site_changed(self, site_id: str) -> None:
        row = self.site_rows.get(site_id)
        if row is not None:
            row.refresh()
        self.setVisible(self._panels.available())

    def _options_changed(self) -> None:
        for toggle, value in ((self.preload_toggle, self._panels.preload()),
                              (self.click_away_toggle, self._panels.close_on_click_away())):
            if toggle.isChecked() != value:
                toggle.blockSignals(True)
                toggle.setChecked(value)
                toggle.blockSignals(False)

    def apply_theme(self, is_dark: bool) -> None:
        super().apply_theme(is_dark)
        for row in (*self.site_rows.values(), self.preload_row, self.click_away_row):
            row.apply_theme(is_dark)
        for toggle in (self.preload_toggle, self.click_away_toggle):
            toggle.apply_theme(is_dark)
        self.footer.setStyleSheet(
            f"QLabel {{ font-size: 11px; font-weight: 400;"
            f" color: {sheet_palette(is_dark)['meta']};"
            " background: transparent; border: none; }")
