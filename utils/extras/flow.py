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

from PySide6.QtCore import QObject, Qt, Signal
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
        self.widget = None              # the chooser, until Continue
        self.screen = None              # what the window shows: chooser, then steps
        self.step = None                # the setup step showing, if any
        self.presenter = None           # the web windows' presenter (parks pages)
        self._active = False
        self._sites: list[str] = []
        self._step_key: str | None = None
        self._step_index: int | None = None
        self._step_page = None
        self._listening = False
        self.result: P.Result | None = None
        # Tests and harnesses answer the consent question without a dialog.
        self.ask_consent = self._ask_consent_dialog
        print(stamp(self.plan, self.previews), flush=True)

    # -- showing ---------------------------------------------------------------

    def active(self) -> bool:
        return self._active

    def start(self, parent_widget=None):
        """Build the screen when the plan shows it. Returns the widget to
        show in place of the launcher (the chooser, then each setup step in
        the same place), or None."""
        if not self.plan.show:
            return None
        from PySide6.QtWidgets import QStackedWidget
        from utils.widgets.extras.chooser import ExtrasChooser
        self.screen = QStackedWidget(parent_widget)
        self.screen.setObjectName("extras_screen")
        self.widget = ExtrasChooser(self.plan, is_dark=self._dark, parent=self.screen)
        self.widget.continued.connect(self._on_continue)
        self.screen.addWidget(self.widget)
        self._active = True
        self._load_host_toon()
        return self.screen

    def set_dark(self, is_dark: bool) -> None:
        self._dark = bool(is_dark)
        if self.widget is not None:
            self.widget.set_dark(is_dark)
        if self.step is not None:
            self.step.set_dark(is_dark)

    # -- the host toon (question 7) ---------------------------------------

    def _load_host_toon(self) -> None:
        """An updating player's host is the toon they last played, waving;
        a new player (or one whose render is not cached yet) gets the
        default toon until the render lands."""
        found = host_toon(self._settings)
        if found is None:
            print("[Extras] host toon: default (no toon recorded)", flush=True)
            return
        record, rule = found
        print(f"[Extras] host toon: {record.game} pick={rule}", flush=True)
        try:
            from utils.toon_renders import ToonRenders
            renders = ToonRenders.instance()
        except Exception:  # noqa: BLE001
            return
        self._host = record.game, record.toon_name
        self._renders = renders
        renders.render_landed.connect(self._refresh_host)
        renders.set_promoted.connect(self._refresh_host)
        self._refresh_host(*self._host)

    def _refresh_host(self, game: str, name: str, pose: str = "waving") -> None:
        # A promotion or refusal can change what stands in for waving
        # without a waving file ever arriving.
        if pose != "waving" or (game, name) != self._host or not _alive(self.widget):
            return
        hit = self._renders.portrait_for(game, name, pose)
        if hit is not None:
            self.widget.set_toon(hit.pixmap.toImage() if hit.pixmap else None)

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
        self._sites = list(result.sites)
        if self._sites and self._web_panels is not None:
            self._show_step(0)
        else:
            self._finish()

    def _ask_consent_dialog(self) -> bool:
        from utils.widgets.keep_alive_consent import ask_keep_alive_consent
        return ask_keep_alive_consent(self.widget.window() if self.widget else None)

    # -- the setup steps (README section 8) ----------------------------------

    def _show_step(self, index: int) -> None:
        """Site `index`'s step in place of the chooser or the step before.
        Its site is connected (switching it on at Continue was the opt-in)
        and Toon 1's instance loads; its page is lent to the step."""
        from utils.widgets.extras.setup_step import SetupStep
        sid = self._sites[index]
        nxt = self._sites[index + 1] if index + 1 < len(self._sites) else None
        step = SetupStep(sid, index, len(self._sites), C.SITE_NAMES[nxt] if nxt else None,
                         self._dark, neon=self._neon(), parent=self.screen)
        step.skipped.connect(lambda _sid, i=index: self._leave_step(i, connect=False))
        step.done.connect(lambda _sid, i=index: self._leave_step(i, connect=True))
        step.browser_clicked.connect(self._open_in_browser)
        step.retry_requested.connect(self._retry)
        step.back_requested.connect(self._go_back)
        if self.presenter is not None:
            self.presenter.watch_first_page(step.host)
        before = self.screen.currentWidget()
        self.screen.addWidget(step)
        self.screen.setCurrentWidget(step)
        if before is not None:
            self.screen.removeWidget(before)
            before.hide()
            before.deleteLater()
        if before is self.widget:
            self.widget = None
        self.step = step
        panels = self._web_panels
        from utils.webpanels.panels import setup_key
        key = setup_key(sid)                # bound to no game, freed after
        self._step_key, self._step_index = key, index
        writes = self.plan.writes
        if writes:
            panels.connect_site(sid)
            panels.load(key)
        if not self._listening:
            panels.changed.connect(self._step_changed)
            panels.nav_changed.connect(self._step_moved)
            self._listening = True
        self._refresh_step()
        step.next_button.setFocus()
        print(f"[Extras] setup {sid}: shown ({index + 1} of {len(self._sites)}), page of {key}"
              + ("" if writes else " (dry: not connected, no page)"), flush=True)
        self.step_changed.emit()

    def _step_changed(self, key: str) -> None:
        if key == self._step_key:
            self._refresh_step()

    def _step_moved(self, key: str) -> None:
        if key == self._step_key:
            self._page_url_changed()

    def _go_back(self, _sid: str = "") -> None:
        if self._step_key is not None and self._web_panels is not None:
            self._web_panels.go_back(self._step_key)

    def _refresh_step(self) -> None:
        """The step shows what its instance is doing: Loading, the page, or
        Can't load. Waiting for the game's permission is not this step's
        business (its page reaches no game), so the page shows then too.

        The page takes the keyboard only from a click in it: whatever had
        the keyboard keeps it as the page arrives (as the docked windows'
        background loads do). Qt's stack would otherwise hand the focus of a
        card it hides to the page it shows."""
        step, key = self.step, self._step_key
        if step is None or key is None:
            return
        from PySide6.QtWidgets import QApplication
        from utils.webpanels import state as S
        panels = self._web_panels
        st = panels.state(key)
        page = None
        if self.plan.writes and st.connected and st.load != S.UNLOADED:
            page = panels.page_widget(key)
        view = panels.page_view(key)
        if view in (S.V_ALLOW, S.V_CONNECT):
            view = S.V_LIVE if page is not None else S.V_LOADING
        before = QApplication.focusWidget()
        had_page = before is not None and page is not None and (
            before is page or page.isAncestorOf(before))
        step.host.set_view(view)
        self._park(step.host.set_page(page))
        after = QApplication.focusWidget()
        if (page is not None and not had_page and after is not None
                and (after is page or page.isAncestorOf(after))):
            keep = before if before is not None and _alive(before) and before.isVisible() \
                else step.next_button
            keep.setFocus(Qt.OtherFocusReason)
        self._hook_page(page)
        step.set_address(self._step_address())
        step.set_back(panels.can_go_back(key))

    def _hook_page(self, page) -> None:
        """Follow the page's address while the step shows it."""
        if page is self._step_page:
            return
        self._unhook_page()
        signal = getattr(page, "urlChanged", None) if page is not None else None
        if signal is not None:
            try:
                signal.connect(self._page_url_changed)
                self._step_page = page
            except Exception:  # noqa: BLE001
                self._step_page = None

    def _unhook_page(self) -> None:
        page, self._step_page = self._step_page, None
        if page is not None and _alive(page):
            try:
                page.urlChanged.disconnect(self._page_url_changed)
            except Exception:  # noqa: BLE001
                pass

    def _step_address(self) -> str:
        """What the address row says: why a link did not open here, else the
        page's address without its query (a sign-in can put a code there)."""
        panels, key = self._web_panels, self._step_key
        return panels.page_notice(key) or panels.page_url(key).split("?", 1)[0].split("#", 1)[0]

    def _page_url_changed(self, *_args) -> None:
        """The page moved: its address, and where Back would take it."""
        if self.step is not None and self._step_key is not None:
            self.step.set_address(self._step_address())
            self.step.set_back(self._web_panels.can_go_back(self._step_key))

    def _release_step_page(self) -> None:
        """Take the page out of the step and hand it back (the presenter's
        holder): the engine owns it and may show it in a strip window."""
        self._unhook_page()
        if self.step is not None:
            self._park(self.step.host.release_page())

    def _park(self, page) -> None:
        if page is None or not _alive(page):
            return
        page.hide()
        holder = None
        if self.presenter is not None:
            try:
                holder = self.presenter.park()
            except Exception:  # noqa: BLE001
                holder = None
        page.setParent(holder)

    def _leave_step(self, index: int, *, connect: bool) -> None:
        """Next (connect) or Skip for now. Next keeps the site connected and
        frees Toon 1's page unless that toon's game is open; Skip leaves the
        site switched on but not connected, and deletes the session the step
        started."""
        if self.step is None or index >= len(self._sites):
            return
        sid, key = self._sites[index], self._step_key
        panels = self._web_panels
        self._stop_listening()
        self._release_step_page()
        if self.plan.writes:
            if connect:
                panels.close_window(key)
            else:
                panels.disconnect_site(sid)
        what = "next; connected" if connect else "skipped; switched on, not connected"
        print(f"[Extras] setup {sid}: {what}" + ("" if self.plan.writes else " (dry)"),
              flush=True)
        self._step_key = self._step_index = None
        if index + 1 < len(self._sites):
            self._show_step(index + 1)
        else:
            self._finish()

    def _open_in_browser(self, sid: str) -> None:
        from utils.webpanels.panels import setup_key
        key = self._step_key or setup_key(sid)
        self._web_panels.open_in_browser(key)
        print(f"[Extras] setup {sid}: opened in the browser", flush=True)

    def _retry(self, _sid: str) -> None:
        if self._step_key is not None and self.plan.writes:
            self._web_panels.retry(self._step_key)

    def _neon(self) -> bool:
        """The page area's cards (Loading, Can't load) in the strips' look."""
        raw = self._settings.get(sk.FLOAT_STRIP_STYLE, None)
        return sk.normalize_float_strip_style(raw) != sk.FLOAT_STRIP_STYLE_FLAT

    # -- the end -----------------------------------------------------------

    def window_closed(self) -> None:
        """The window closed during a setup step and the app keeps running
        behind the strips: this step and the ones after it count as Skip
        (the Continue choices stay written), and the launcher is what the
        window shows when it comes back. Before Continue nothing happens:
        nothing is written, and the chooser is still there."""
        self._abandon_steps("window closed", announce=True)

    def shutdown(self) -> None:
        """The app is quitting: during a setup step, as window_closed(), and
        before the engine shuts down (the page goes back first)."""
        self._abandon_steps("app quitting", announce=False)

    def _abandon_steps(self, why: str, *, announce: bool) -> None:
        index = self._step_index
        if self.step is None or index is None:
            return
        sid = self._sites[index]
        self._stop_listening()
        self._release_step_page()
        if self.plan.writes:
            self._web_panels.disconnect_site(sid)   # the session the step began
        print(f"[Extras] setup: {why}; counted as Skip for {','.join(self._sites[index:])}"
              " (switched on, not connected)" + ("" if self.plan.writes else " (dry)"),
              flush=True)
        self._step_key = self._step_index = None
        if announce:
            self._finish()
        else:
            self._active = False
            self.step = None

    def _stop_listening(self) -> None:
        if self._listening:
            self._listening = False
            for signal, slot in ((self._web_panels.changed, self._step_changed),
                                 (self._web_panels.nav_changed, self._step_moved)):
                try:
                    signal.disconnect(slot)
                except Exception:  # noqa: BLE001
                    pass

    def _finish(self) -> None:
        self._active = False
        screen, self.screen = self.screen, None
        self.widget = self.step = None
        if screen is not None:
            screen.hide()
            screen.deleteLater()
        print("[Extras] chooser done: launcher", flush=True)
        self.finished.emit()


def _alive(obj) -> bool:
    try:
        import shiboken6
        return obj is not None and shiboken6.isValid(obj)
    except Exception:  # noqa: BLE001
        return obj is not None


def host_toon(settings):
    """(the toon the player last played, the rule that chose it), or None.

    The rule is utils/last_toon.py's, the one the updater window uses: it
    gets the same two raw settings values here, so the chooser and the
    updater never show different toons. The record comes back as the
    app's own RecentToonsStore record."""
    try:
        from utils import last_toon
        from utils.recent_toons import RecentToonsStore
        found = last_toon.pick(settings.get("recent_toons"), settings.get("recent_launches"))
        if found is None:
            return None
        account_id, rec, rule = found
        record = next((r for r in RecentToonsStore(settings).list(account_id)
                       if r.toon_name == rec["toon_name"] and r.game == rec["game"]), None)
    except Exception:  # noqa: BLE001
        return None
    return (record, rule) if record is not None else None


def last_played_toon(settings):
    """The toon the player last played (host_toon without the rule), or None."""
    found = host_toon(settings)
    return found[0] if found else None
