"""The extras chooser in the launchpad window: whether it shows on this
launch, its start-up stamp, and what Continue does (README sections 1, 5, 8).

Continue -> save the choices -> [Keep-alive's consent, if switched on here]
-> [a setup step per site switched on and not signed in] -> the launcher.
Nothing is written before Continue; closing the window leaves the settings
as they were, and the screen shows again on the next launch.

TTMT_EXTRAS_CHOOSER: 1 shows it on every launch (Continue writes), dry shows
it and Continue writes nothing, 0 never shows it.
"""
from __future__ import annotations

import os

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QGuiApplication

from utils import settings_keys as sk
from utils.extras import bindings
from utils.extras import catalogue as C
from utils.extras import plan as P

ENV = "TTMT_EXTRAS_CHOOSER"


def headless() -> bool:
    """Qt's offscreen or minimal platform: nobody can press Continue."""
    app = QGuiApplication.instance()
    name = app.platformName() if app is not None else ""
    return name in ("offscreen", "minimal")


def make_plan(settings, web_panels=None, arranger=None, environ=None) -> P.Plan:
    from utils.update_flow import is_first_run
    environ = os.environ if environ is None else environ
    offered = bindings.offered(web_panels, arranger)
    return P.make_plan(
        offered,
        current=bindings.current(settings, web_panels),
        stored=bindings.stored(settings),
        presented_raw=settings.get(sk.EXTRAS_PRESENTED, None),
        first_run=is_first_run(settings),
        force=environ.get(ENV, ""),
        headless=headless(),
        self_check=bool(environ.get("TTMT_SELF_CHECK")),
        keep_alive_consented=bool(settings.get(sk.KEEP_ALIVE_CONSENT_ACKNOWLEDGED, False)),
        connected=[sid for sid in C.SITES
                   if bindings.connected(settings, web_panels, sid)],
    )


def stamp(plan: P.Plan, previews: str) -> str:
    """'[Extras] chooser=<why> presented=[...] previews=<webp|none>', with
    writes=yes|no when forced and the tiles it would show."""
    before = plan.presented_before
    presented = "absent" if before is None else "[" + ",".join(before) + "]"
    parts = [f"[Extras] chooser={plan.reason}"]
    if plan.reason == P.FORCED:
        parts.append(f"writes={'yes' if plan.writes else 'no'}")
    parts.append(f"presented={presented}")
    parts.append("offered=[" + ",".join(
        t.key + ("*" if t.new else "") for t in plan.tiles) + "]")
    parts.append(f"previews={previews}")
    return " ".join(parts)


def _on_off(value: bool) -> str:
    return "on" if value else "off"


class ExtrasFlow(QObject):
    """Owns the chooser for one launch. The window shows `widget` in place of
    the launcher while `active()`, and puts the launcher back on finished."""

    finished = Signal()
    step_changed = Signal()

    def __init__(self, settings, web_panels=None, arranger=None, *, is_dark: bool = True,
                 environ=None, parent: QObject | None = None):
        super().__init__(parent)
        self._settings = settings
        self._web_panels = web_panels
        self._arranger = arranger
        self._dark = bool(is_dark)
        self.plan = make_plan(settings, web_panels, arranger, environ)
        from utils.widgets.extras.pictures import previews_format
        self.previews = previews_format()
        self.widget = None
        self._active = False
        self.result: P.Result | None = None
        # Tests and harnesses answer the consent question without a dialog.
        self.ask_consent = self._ask_consent_dialog
        print(stamp(self.plan, self.previews), flush=True)

    # -- showing ---------------------------------------------------------------

    def active(self) -> bool:
        return self._active

    def start(self, parent_widget=None):
        """Build the chooser when the plan shows it. Returns the widget to
        show in place of the launcher, or None."""
        if not self.plan.show:
            return None
        from utils.widgets.extras.chooser import ExtrasChooser
        self.widget = ExtrasChooser(self.plan, is_dark=self._dark, parent=parent_widget)
        self.widget.continued.connect(self._on_continue)
        self._active = True
        self._load_host_toon()
        return self.widget

    def set_dark(self, is_dark: bool) -> None:
        self._dark = bool(is_dark)
        if self.widget is not None:
            self.widget.set_dark(is_dark)

    # -- the host toon (question 7) ---------------------------------------

    def _load_host_toon(self) -> None:
        """An updating player's host is the toon they last played, waving;
        a new player (or one whose render is not cached yet) gets the
        default toon until the render lands."""
        record = last_played_toon(self._settings)
        if record is None:
            return
        try:
            from utils.toon_renders import ToonRenders
            renders = ToonRenders.instance()
        except Exception:  # noqa: BLE001
            return
        game, name = record.game, record.toon_name

        def apply(*_args) -> None:
            if self.widget is None:
                return
            hit = renders.pixmap_for(game, name, "waving")
            if hit is not None:
                self.widget.set_toon(hit[0].toImage())

        def landed(g, n, pose) -> None:
            if (g, n, pose) == (game, name, "waving"):
                apply()

        renders.render_landed.connect(landed)
        apply()

    # -- Continue ----------------------------------------------------------

    def _on_continue(self, values: dict) -> None:
        if not self._active:
            return
        now = bindings.current(self._settings, self._web_panels)
        result = P.result(self.plan, values, now)
        self.result = result
        writes = self.plan.writes
        written = []
        for key, on in result.changes.items():
            if key == C.KEEP_ALIVE and on and result.consent_needed:
                continue                     # after its consent, below
            if writes:
                bindings.write(self._settings, self._web_panels, key, on)
            written.append(f"{bindings.setting_name(key)}={_on_off(on)}")
        if writes:
            self._settings.set(sk.EXTRAS_PRESENTED, list(result.presented))
        lead = "[Extras] continue:" if writes else "[Extras] continue (dry, nothing written):"
        verb = "wrote" if writes else "would write"
        print(f"{lead} {verb} " + (", ".join(written) if written else "no changes")
              + f"; presented=[{','.join(result.presented)}]"
              + (f"; setup={','.join(result.sites)}" if result.sites else ""), flush=True)

        if result.consent_needed:
            accepted = bool(self.ask_consent())
            if accepted and writes:
                self._settings.set(sk.KEEP_ALIVE_CONSENT_ACKNOWLEDGED, True)
                self._settings.set(sk.KEEP_ALIVE_ENABLED, True)
            print(f"[Extras] keep-alive consent: {'accepted' if accepted else 'declined'}"
                  + ("" if writes else " (dry, nothing written)")
                  + ("" if accepted else "; keep-alive stays off"), flush=True)
        self._finish()

    def _ask_consent_dialog(self) -> bool:
        from utils.widgets.keep_alive_consent import ask_keep_alive_consent
        return ask_keep_alive_consent(self.widget.window() if self.widget else None)

    def _finish(self) -> None:
        self._active = False
        widget, self.widget = self.widget, None
        if widget is not None:
            widget.hide()
            widget.deleteLater()
        print("[Extras] chooser done: launcher", flush=True)
        self.finished.emit()


def last_played_toon(settings):
    """The toon with the newest played_at across every account, or None."""
    try:
        from utils.recent_toons import RecentToonsStore
        records = RecentToonsStore(settings).all_records()
    except Exception:  # noqa: BLE001
        return None
    best = None
    for _aid, rec in records:
        if rec.played_at is None:
            continue
        if best is None or rec.played_at > best.played_at:
            best = rec
    return best
