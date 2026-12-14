"""Keeps the game windows arranged: one fills the main screen, two share
it, and so on (utils/arrange/layout.py says where; a backend moves them).

Two parts:

- ArrangeCore holds every rule and calls the backend directly. It has no
  thread and no Qt: the clock and the sleep are injected, so a test drives
  it with a fake backend and a fake clock.
- WindowArranger is the Qt side the launchpad starts. It runs the core on
  its own worker thread (an X round trip can stall under Wayland, so never
  on the GUI thread) and feeds it the window list, the two settings and
  "Arrange now".

Windows are kept in LAUNCH ORDER: the order the window manager reports them
in (services/window_manager.py keeps first-seen order while arranging is on,
so the list does not follow the windows around as they move).

A pass = arrange() over the windows that take part, then a move for every
window that is not already where it goes. Passes run on: a window appearing
or going, the screens changing, the switch turned on, the main screen
changing, Arrange now. They wait DEBOUNCE_S after the last such event and
while a pointer button is down (at most POINTER_WAIT_S).

After a move the window is read until two reads SETTLE_STEP_S apart agree
(at most SETTLE_MAX_S) and THAT is where it is expected to stay: a window
manager may clamp a size. A window that is not where it was asked for is
asked once more (frame extents can arrive late); if it still has not moved
at all, it is left alone until the next pass. A window manager that refuses
is not fought.

A backend whose move is done by the window's own thread (Windows: the
game's thread handles SetWindowPos) may say the call has not returned yet
(``placed(wid)`` is None). The pass waits for it at most SETTLE_MAX_S; the
window is then PENDING: no verdict, not placed again, not move-checked,
logged once ("pending: the game is not answering yet"). A pass meanwhile
only records where the window is now wanted. When the call returns (step()
looks every PENDING_POLL_S), the window is read and judged as usual, or,
if a pass wanted another rectangle meanwhile, placed there: the newest
wins. A call that failed refuses at once, with the backend's reason. A
window that closes, or an arranger that stops, takes its pending state
with it: the answer is only ever read by step(), on the arranger's thread.

Fullscreen windows are never touched. A window that is maximized when a
pass first takes it in is unmaximized and placed. A minimized one is placed
unchecked (on X11 at once; the Windows backend leaves it alone and it is
placed once it is back).

A window that goes fullscreen or is maximized after it was placed, or that a
pass finds fullscreen, is out of the layout while it is so (out_for) and
comes back by itself when it leaves that state: one rule for all three. It
is left alone meanwhile (a pass does not unmaximize it); a screen it went to
that way is its home when it comes back.

A window the player moves (TICK_S checks; see _check_moved) leaves the
layout: dropped on another screen it makes that screen its home and joins
that screen's layout; anywhere else it floats and is never moved again until
Arrange now, which brings every floating window back on the screen it is on
(and every window out for its state, as it is).

A floating window stays floating across a restart (utils/arrange/
hand_record.py): the set is written when it changes and at quit, as window
id + owning process, and a start that lists the same window of the same
process keeps it out of the layout from the first pass. A window's home
screen is kept the same way (the screen's id beside the window): a start
puts it in that screen's layout, or in the main screen's when that screen
is gone (said in one line).
"""
from __future__ import annotations

import queue
import sys
import threading
import time
from dataclasses import dataclass
from typing import Callable, Optional

from PySide6.QtCore import QObject, Signal

from utils import settings_keys as sk
from utils.arrange import hand_record, layout
from utils.arrange.layout import Rect, Screen

DEBOUNCE_S = 0.3
POINTER_POLL_S = 0.1
POINTER_WAIT_S = 10.0
SETTLE_STEP_S = 0.1
SETTLE_MAX_S = 1.5
SCREENS_EVERY_S = 2.0
TICK_S = 0.5
GRACE_S = 1.5
ANSWER_POLL_S = 0.01
PENDING_POLL_S = 0.1
# How long after the start a window of the last run's hand-moved record may
# still appear in the window list (the games are open already at a restart;
# their windows come with the first scans).
RECORD_MATCH_S = 10.0


@dataclass
class _Win:
    home: Optional[str] = None       # a screen the player dragged it to
    floating: bool = False           # out of the layout until Arrange now
    screen: Optional[str] = None     # where the last pass put it
    target: Optional[Rect] = None    # where the last pass asked for it
    expected: Optional[Rect] = None  # where it settled; None = not checked
    refused: bool = False            # the window manager did not move it
    candidate: Optional[Rect] = None  # moved on the last tick, to here
    fullscreen_skipped: bool = False
    # "fullscreen" / "maximized": out of the layout while it is in that state
    # (fullscreen when a pass found it, or either one after it was placed);
    # back by itself when it leaves it.
    out_for: Optional[str] = None
    hidden: bool = False
    # A move whose call has not returned: (asked for, where it was, since).
    pending: Optional[tuple] = None


ADMINISTRATOR = "administrator"      # out_for: its game runs above us (Windows)


def _still_out(out_for, st) -> bool:
    """A window out for its state stays out while it is fullscreen or
    maximized, and while it is minimized: Windows does not say a minimized
    window is maximized (IsZoomed), and it comes back maximized. One whose
    game runs above us (Windows refuses every move) stays out while it
    does."""
    if out_for == ADMINISTRATOR:
        return bool(getattr(st, "blocked", False))
    return bool(st.fullscreen or st.maximized or st.hidden)


def describe_plan(plan: dict, screens) -> str:
    """'DP-4 2+1, DP-5 2' for a pass's stamp line."""
    counts: dict[str, int] = {}
    for placement in plan.values():
        counts[placement.screen] = counts.get(placement.screen, 0) + 1
    by_id = {s.id: s for s in screens}
    parts = []
    for s in layout.screen_order(screens):
        n = counts.get(s.id, 0)
        if n:
            rows = layout.rows_for(n, by_id[s.id].area[2], by_id[s.id].area[3])
            parts.append(f"{s.id} {'+'.join(str(r) for r in rows)}")
    return ", ".join(parts)


class ArrangeCore:
    """Every rule, single-threaded. Call the event methods and step() from
    the one thread that owns the backend; wake_in() says when step() wants
    to run next (None: only when an event comes)."""

    def __init__(self, backend, *, clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep,
                 log: Callable[[str], None] = print,
                 on_screens: Callable[[list], None] | None = None,
                 on_floating: Callable[[list], None] | None = None,
                 on_homes: Callable[[dict], None] | None = None) -> None:
        self.backend = backend
        self._clock = clock
        self._sleep = sleep
        self._log = log
        self._on_screens = on_screens
        self._on_floating = on_floating
        self._on_homes = on_homes
        self._floating_told: tuple = ()
        self._homes_told: tuple = ()
        self.enabled = False
        self.main = ""
        self.order: list[str] = []
        self.wins: dict[str, _Win] = {}
        self._told_administrator: set = set()   # windows said to run above us
        self.screens: list[Screen] = []
        self.passes = 0
        self._due: Optional[float] = None
        self._due_first: Optional[float] = None
        self._reasons: list[str] = []
        self._skip_moved_check = False
        self._next_screens = 0.0
        self._next_tick = 0.0
        self._last_place = float("-inf")
        self._switch_known = False

    # ── events ─────────────────────────────────────────────────────────

    def set_enabled(self, on: bool) -> None:
        on = bool(on)
        if self._switch_known and on == self.enabled:
            return
        self._switch_known = True
        self.enabled = on
        if not on:
            for info in self.wins.values():
                info.home, info.floating, info.out_for = None, False, None
                info.expected = info.target = info.candidate = None
                info.refused = False
            self._due = self._due_first = None
            self._reasons = []
            self._log("[Arrange] off (switch)")
            self._tell_floating()
            return
        self.screens = []                # read afresh, with the stamp
        self._refresh_screens(stamp=True)
        self._next_screens = self._clock() + SCREENS_EVERY_S
        self._schedule("switch on")

    def set_main(self, name: str) -> None:
        name = name or ""
        if name == self.main:
            return
        self.main = name
        if self.enabled:
            self._stamp()
            self._schedule("main screen")

    def set_windows(self, wids, keep_floating=(), keep_homes=None) -> None:
        """The window list, in launch order. ``keep_floating``: new windows
        the player had moved out of the layout before a restart (the same
        window of the same process): they come in floating. ``keep_homes``:
        new windows the player had dragged to another screen before it
        ({window: screen id}): they join that screen's layout, or the main
        screen's when that screen is gone."""
        keep = {str(w) for w in keep_floating or ()}
        homes = {str(w): str(sc) for w, sc in (keep_homes or {}).items() if sc}
        wids = [str(w) for w in wids]
        seen = set()
        wids = [w for w in wids if not (w in seen or seen.add(w))]
        added = [w for w in wids if w not in self.wins]
        gone = [w for w in self.wins if w not in wids]
        forget = getattr(self.backend, "forget", None)
        for w in gone:
            del self.wins[w]             # a pending move goes with it
            self._told_administrator.discard(w)
            if forget is not None:
                try:
                    forget(w)
                except Exception:
                    pass
        known = {sc.id for sc in self.screens}
        gone_homes = {}
        for w in added:
            home = homes.get(w) if w not in keep else None
            if home is not None and known and home not in known:
                gone_homes[w], home = home, None
            self.wins[w] = _Win(floating=w in keep, home=home)
        changed = wids != self.order
        self.order = wids
        for w in added:
            if w in keep:
                self._log(f"[Arrange] {self.name(w)} was moved by hand before the restart:"
                          " left where it is until Arrange now")
            elif self.wins[w].home is not None:
                self._log(f"[Arrange] {self.name(w)} was moved by hand to {self.wins[w].home}"
                          " before the restart: it joins that screen's layout")
            elif w in gone_homes:
                self._log(f"[Arrange] {self.name(w)} was moved by hand to {gone_homes[w]}"
                          " before the restart, and that screen is gone: it joins the main"
                          " screen's layout")
        if changed and self.enabled:
            self._schedule("windows" if not (added or gone)
                           else ("window appeared" if added else "window gone"))
        self._tell_floating()

    def arrange_now(self) -> None:
        """Every floating window comes back, on the screen it is on now."""
        if not self.enabled:
            return
        if not self.screens:
            self._refresh_screens()
        screens = self.screens
        for wid, info in self.wins.items():
            if info.floating or info.out_for:
                rect = self.backend.outer_rect(wid)
                info.floating, info.out_for = False, None
                info.home = layout.screen_of(rect, screens) if rect else None
                info.expected = info.candidate = None
        self._schedule("arrange now")
        self._tell_floating()

    def screens_maybe_changed(self) -> None:
        self._next_screens = 0.0

    def floating(self) -> list[str]:
        """The floating windows, in launch order."""
        return [w for w in self.order if w in self.wins and self.wins[w].floating]

    def homes(self) -> dict:
        """{window: its home screen's id}, for the windows that have one and
        are in the layout (a floating window has none)."""
        return {w: self.wins[w].home for w in self.order
                if w in self.wins and self.wins[w].home is not None
                and not self.wins[w].floating}

    def _tell_floating(self) -> None:
        """on_floating(the floating windows) when that set changed, and
        on_homes(the homes) when those changed."""
        now = tuple(self.floating())
        if now != self._floating_told:
            self._floating_told = now
            if self._on_floating is not None:
                try:
                    self._on_floating(list(now))
                except Exception as e:  # noqa: BLE001
                    self._log(f"[Arrange] the hand-moved record was not updated: {e!r}")
        homes = tuple(self.homes().items())
        if homes != self._homes_told:
            self._homes_told = homes
            if self._on_homes is not None:
                try:
                    self._on_homes(dict(homes))
                except Exception as e:  # noqa: BLE001
                    self._log(f"[Arrange] the hand-moved record was not updated: {e!r}")

    # ── time ───────────────────────────────────────────────────────────

    def wake_in(self) -> Optional[float]:
        if not self.enabled:
            return None
        now = self._clock()
        times = [self._next_screens]
        if self._due is not None:
            times.append(self._due)
        if self._watched():
            times.append(self._next_tick)
        if self._pending():
            times.append(now + PENDING_POLL_S)
        return max(0.0, min(times) - now)

    def step(self) -> None:
        if not self.enabled:
            return
        now = self._clock()
        if now >= self._next_screens:
            self._next_screens = now + SCREENS_EVERY_S
            if self._refresh_screens(stamp=True):
                self._skip_moved_check = True
                self._schedule("screens changed")
        self._collect_answers()
        if self._due is not None and now >= self._due:
            if (self.backend.pointer_down()
                    and now - (self._due_first or now) < POINTER_WAIT_S):
                self._due = now + POINTER_POLL_S
            else:
                self._run_pass()
        now = self._clock()
        if self._watched() and now >= self._next_tick:
            self._next_tick = now + TICK_S
            self._check_moved(now)

    # ── screens ────────────────────────────────────────────────────────

    def _refresh_screens(self, stamp: bool = False) -> bool:
        """Read the screens; True when they changed."""
        try:
            screens = list(self.backend.screens())
        except Exception as e:  # noqa: BLE001
            self._log(f"[Arrange] screens unreadable: {e!r}")
            return False
        if screens == self.screens:
            return False
        self.screens = screens
        ids = {s.id for s in screens}
        lost = False
        for wid, info in self.wins.items():
            if info.home is not None and info.home not in ids:
                # Its screen went away: the main screen's layout again.
                self._log(f"[Arrange] {self.name(wid)}'s screen {info.home} is gone: it joins"
                          " the main screen's layout")
                info.home = None
                lost = True
        if lost:
            self._tell_floating()
        if stamp:
            self._stamp()
        if self._on_screens is not None:
            try:
                self._on_screens(list(screens))
            except Exception:
                pass
        return True

    def _stamp(self) -> None:
        from utils.arrange.x11 import describe_screens
        main = layout.main_screen(self.screens, self.main or None)
        wm = getattr(self.backend, "wm_name", lambda: "")()
        self._log(f"[Arrange] on backend={getattr(self.backend, 'name', '?')} wm={wm or '?'}"
                  f" main={main.id if main else '-'} screens={describe_screens(self.screens)}")

    def name(self, wid: str) -> str:
        """'toon 2 (0x1400007)': the window's place in launch order (its
        strip's toon number for the first four) and its X id, so a log can
        be read against what the player did."""
        try:
            n = self.order.index(wid) + 1
        except ValueError:
            n = 0
        try:
            hexid = hex(int(wid))
        except (TypeError, ValueError):
            hexid = str(wid)
        return f"toon {n} ({hexid})" if n else f"window {hexid}"

    def _short(self, wid: str) -> str:
        """'2:0x1400007' for a pass line."""
        name = self.name(wid)
        if name.startswith("toon "):
            n, _, rest = name[5:].partition(" ")
            return f"{n}:{rest.strip('()')}"
        return name

    # ── passes ─────────────────────────────────────────────────────────

    def _schedule(self, reason: str) -> None:
        now = self._clock()
        if self._due_first is None:
            self._due_first = now
        self._due = now + DEBOUNCE_S
        self._reasons.append(reason)

    def _managed(self) -> list[str]:
        return [w for w in self.order if w in self.wins
                and self.wins[w].expected is not None and not self.wins[w].floating]

    def _run_pass(self) -> None:
        reasons = self._reasons
        self._due = self._due_first = None
        self._reasons = []
        self._refresh_screens(stamp=True)
        screens = self.screens
        if not self._skip_moved_check:
            # A window the player moved since the last tick is theirs before
            # this pass can put it back.
            self._check_moved(self._clock(), immediate=True)
        self._skip_moved_check = False
        self.passes += 1
        states = {}
        windows = []
        for wid in self.order:
            info = self.wins.get(wid)
            if info is None or info.floating:
                continue
            st = self.backend.state(wid)
            states[wid] = st
            info.fullscreen_skipped = bool(st.fullscreen)
            if info.out_for:
                if _still_out(info.out_for, st):
                    continue             # the player's state: out until it leaves it
                info.out_for = None
            if getattr(st, "blocked", False):
                # Windows refuses every move of a game that runs above us:
                # out of the layout while it does, said once, never a
                # "refused" line per pass.
                info.out_for = ADMINISTRATOR
                if wid not in self._told_administrator:
                    self._told_administrator.add(wid)
                    self._log(f"[Arrange] {self.name(wid)} runs as administrator and"
                              " MultiTool does not: out of the layout while it does")
                continue
            if st.fullscreen:
                # Never touched; out by the same rule as one made fullscreen
                # after it was placed: back by itself when it leaves it.
                info.out_for = "fullscreen"
                continue
            windows.append(layout.Window(wid, info.home))
        plan = layout.arrange(windows, screens, main=self.main or None)
        to_place: dict[str, tuple[Rect, Optional[Rect], bool]] = {}
        for wid, info in self.wins.items():
            placement = plan.get(wid)
            if placement is None:
                info.screen = info.target = info.expected = info.candidate = None
                continue
            st = states[wid]
            info.screen = placement.screen
            info.hidden = bool(st.hidden)
            if info.pending is not None:
                # Its move has not returned: not placed again. Where it is
                # wanted now is placed once it does (the newest wins).
                info.target = placement.rect
                continue
            cur = self.backend.outer_rect(wid)
            if cur is None:
                continue
            info.candidate = None
            if not st.maximized and cur == placement.rect:
                info.target, info.expected, info.refused = placement.rect, cur, False
                continue
            if (not st.maximized and info.target == placement.rect
                    and info.expected == cur):
                continue                 # placed before, settled elsewhere
            to_place[wid] = (placement.rect, cur, bool(st.hidden))
        floating = sum(1 for i in self.wins.values() if i.floating)
        skipped = sum(1 for i in self.wins.values() if i.fullscreen_skipped and not i.floating)
        maxed = sum(1 for i in self.wins.values()
                    if i.out_for and i.out_for != ADMINISTRATOR
                    and not i.fullscreen_skipped and not i.floating)
        above = sum(1 for i in self.wins.values()
                    if i.out_for == ADMINISTRATOR and not i.floating)
        extra = []
        if floating:
            extra.append(f"{floating} floating")
        if maxed:
            extra.append(f"{maxed} maximized")
        if above:
            extra.append(f"{above} administrator")
        pending = len(self._pending())
        if pending:
            extra.append(f"{pending} pending")
        if skipped:
            extra.append(f"{skipped} fullscreen")
        past = len(windows) - len(plan)
        if past > 0:
            extra.append(f"{past} past the cap")
        moving = ", ".join(self._short(w) for w in self.order if w in to_place)
        self._log(f"[Arrange] {len(plan)} window{'s' if len(plan) != 1 else ''}"
                  f"{': ' + describe_plan(plan, screens) if plan else ''}"
                  f"{' (' + ', '.join(extra) + ')' if extra else ''}"
                  f" moved={len(to_place)}{' [' + moving + ']' if moving else ''}"
                  f" on {', '.join(dict.fromkeys(reasons)) or 'request'}")
        if to_place:
            self._place_all(to_place)

    def _place_all(self, to_place: dict) -> None:
        for wid, (rect, _before, _hidden) in to_place.items():
            self.backend.place(wid, rect)
        self._last_place = self._clock()
        self._judge(to_place, self._await_answers(list(to_place)))

    def _judge(self, to_place: dict, answers: dict) -> None:
        """The verdict on each move, read only once its call has returned
        (answers: wid -> True returned, False failed, None not yet)."""
        checked = [w for w, (_r, _b, hidden) in to_place.items()
                   if not hidden and answers.get(w) is True]
        settled = self._settle(checked)
        # Not where it was asked for: once more (frame extents can arrive
        # late, or change as a window leaves its maximized state). A window
        # manager that clamps the size answers the same the second time.
        retry = [w for w in checked
                 if settled.get(w) is not None and settled[w] != to_place[w][0]]
        if retry:
            for wid in retry:
                self.backend.place(wid, to_place[wid][0])
            self._last_place = self._clock()
            again = self._await_answers(retry)
            answers.update(again)
            settled.update(self._settle([w for w in retry if again[w] is True]))
        for wid, (rect, before, hidden) in to_place.items():
            info = self.wins.get(wid)
            if info is None:
                continue
            info.target = rect
            info.candidate = None
            answer = answers.get(wid, True)
            if answer is None:
                info.pending = (rect, before, self._clock())
                info.expected, info.refused = None, False
                self._log(f"[Arrange] {self.name(wid)} pending: the game is not answering"
                          f" yet (asked for {rect})")
                continue
            if hidden:
                info.expected, info.refused = None, False
                continue
            now = settled.get(wid)
            if answer is False:
                info.expected, info.refused = None, True
                why = self._refusal(wid)
                self._log(f"[Arrange] {self.name(wid)} refused: asked for {rect},"
                          f" stays at {before}; left alone until the next pass"
                          f"{' (' + why + ')' if why else ''}")
            elif now is None:
                info.expected = None
            elif now == before and before != rect:
                info.expected, info.refused = None, True
                why = self._refusal(wid)
                self._log(f"[Arrange] {self.name(wid)} refused: asked for {rect},"
                          f" stays at {before}; left alone until the next pass"
                          f"{' (' + why + ')' if why else ''}")
            else:
                info.expected, info.refused = now, False
                if now != rect:
                    self._log(f"[Arrange] {self.name(wid)} settled at {now}"
                              f" (asked for {rect})")

    # ── moves whose call has not returned ──────────────────────────────

    def _answer(self, wid: str) -> Optional[bool]:
        """Whether the backend's call for this window's last move returned:
        True (returned), False (failed), None (not yet). A backend that
        moves at once has no such call: True."""
        placed = getattr(self.backend, "placed", None)
        if placed is None:
            return True
        try:
            return placed(wid)
        except Exception:  # noqa: BLE001
            return True

    def _await_answers(self, wids) -> dict:
        """Wait at most SETTLE_MAX_S for the calls to return."""
        answers = {w: self._answer(w) for w in wids}
        start = self._clock()
        while (any(a is None for a in answers.values())
               and self._clock() - start < SETTLE_MAX_S):
            self._sleep(ANSWER_POLL_S)
            for w in wids:
                if answers[w] is None:
                    answers[w] = self._answer(w)
        return answers

    def _pending(self) -> list[str]:
        return [w for w in self.order if w in self.wins and self.wins[w].pending is not None]

    def _collect_answers(self) -> None:
        """A pending move whose call returned: judged now, or, when a pass
        wanted the window elsewhere meanwhile, placed there."""
        for wid in self._pending():
            info = self.wins[wid]
            answer = self._answer(wid)
            if answer is None:
                continue
            rect, before, since = info.pending
            info.pending = None
            self._log(f"[Arrange] {self.name(wid)} answered after"
                      f" {self._clock() - since:.1f} s")
            want = info.target
            if want is None:
                continue                 # no longer in the layout
            if want != rect and answer is True:
                cur = self.backend.outer_rect(wid)
                if cur is not None:
                    self._place_all({wid: (want, cur, info.hidden)})
                continue
            info.target = rect
            self._judge({wid: (rect, before, info.hidden)}, {wid: answer})

    def _refusal(self, wid: str) -> Optional[str]:
        """The backend's reason a window stayed put, when it has one (on
        Windows: a game running as administrator)."""
        why = getattr(self.backend, "refusal", None)
        if why is None:
            return None
        try:
            return why(wid)
        except Exception:
            return None

    def _settle(self, wids) -> dict[str, Optional[Rect]]:
        """Each window's rectangle once two reads SETTLE_STEP_S apart agree
        (at most SETTLE_MAX_S)."""
        last: dict[str, Optional[Rect]] = {w: None for w in wids}
        pending = set(wids)
        first = True
        start = self._clock()
        while pending and (first or self._clock() - start < SETTLE_MAX_S):
            self._sleep(SETTLE_STEP_S)
            for wid in list(pending):
                now = self.backend.outer_rect(wid)
                if now is None:
                    last[wid] = None
                    pending.discard(wid)
                elif not first and now == last[wid]:
                    pending.discard(wid)
                last[wid] = now
            first = False
        return last

    # ── hands ──────────────────────────────────────────────────────────

    def _watched(self) -> bool:
        """Anything for the tick to look at: a placed window, one out for
        its state (fullscreen, maximized) waiting to leave it, a minimized
        one placed unchecked."""
        for info in self.wins.values():
            if info.floating:
                continue
            if (info.expected is not None or info.out_for
                    or (info.hidden and info.target is not None)):
                return True
        return False

    def _check_moved(self, now: float, immediate: bool = False) -> None:
        """Did the player move or resize a window? It counts when it is not
        where it settled on two ticks in a row, at the same rectangle, with
        no pointer button down, more than GRACE_S after our own last move;
        or when it became maximized or fullscreen. ``immediate`` (at the
        start of a pass): one look is enough, so the pass does not put a
        window back that the player just dropped somewhere."""
        if now - self._last_place <= GRACE_S:
            return
        if not immediate and self.backend.pointer_down():
            for wid in self._managed():       # still at it: look again later
                info = self.wins[wid]
                rect = self.backend.outer_rect(wid)
                if rect is not None and info.expected is not None \
                        and layout.moved(info.expected, rect):
                    info.candidate = rect
            return
        rehome = False
        returning = False
        for wid in list(self.order):
            info = self.wins.get(wid)
            if info is None or info.floating:
                continue
            if info.expected is None:
                if info.out_for:
                    st = self.backend.state(wid)
                    if not _still_out(info.out_for, st):
                        what = ("no longer runs as administrator"
                                if info.out_for == ADMINISTRATOR
                                else f"is no longer {info.out_for}")
                        self._log(f"[Arrange] {self.name(wid)} {what}: back in the layout")
                        info.out_for = None
                        info.fullscreen_skipped = False
                        returning = True
                elif info.hidden and info.target is not None:
                    st = self.backend.state(wid)
                    if not st.hidden:
                        info.hidden = False
                        returning = True
                continue
            st = self.backend.state(wid)
            if st.hidden:
                info.candidate = None
                continue
            rect = self.backend.outer_rect(wid)
            if rect is None:
                continue
            how = None
            if st.fullscreen or st.maximized:
                # The player's state, not their hand: out until it leaves it.
                state = "fullscreen" if st.fullscreen else "maximized"
                info.candidate = info.expected = None
                info.out_for = state
                info.fullscreen_skipped = bool(st.fullscreen)
                on = layout.screen_of(rect, self.screens)
                moved_to = ""
                if on is not None and info.screen is not None and on != info.screen:
                    info.home = on
                    moved_to = f" on {on} (it lives there now)"
                self._log(f"[Arrange] {self.name(wid)} "
                          f"{'went fullscreen' if st.fullscreen else 'was maximized'}{moved_to}: "
                          f"out of the layout until it is no longer {state}")
                continue
            if layout.moved(info.expected, rect):
                if immediate or info.candidate == rect:
                    how = "was moved"
                else:
                    info.candidate = rect
                    continue
            else:
                info.candidate = None
                continue
            info.candidate = None
            info.expected = None
            on = layout.screen_of(rect, self.screens)
            if on is not None and info.screen is not None and on != info.screen:
                info.home = on
                rehome = True
                self._log(f"[Arrange] {self.name(wid)} {how} onto {on}: it lives there now")
            else:
                info.floating = True
                info.home = None
                self._log(f"[Arrange] {self.name(wid)} {how}: left where it is"
                          " until Arrange now")
        self._tell_floating()
        if not immediate:
            if rehome:
                self._schedule("re-home")
            elif returning:
                self._schedule("window back")


# ── the Qt side ────────────────────────────────────────────────────────────

_STOP = object()


class WindowArranger(QObject):
    """Runs an ArrangeCore on its own thread for the launchpad.

    available() is False where there is no backend (Windows and macOS for
    now): then nothing runs and Settings hides its card."""

    screens_changed = Signal(list)       # [Screen], from the worker thread

    def __init__(self, backend, settings_manager, window_manager=None,
                 parent: QObject | None = None, platform: str | None = None,
                 log: Callable[[str], None] | None = None,
                 record_path: str | None = None) -> None:
        super().__init__(parent)
        self._backend = backend
        self._settings = settings_manager
        self._wm = window_manager
        self._platform = sys.platform if platform is None else platform
        self._log = log or (lambda text: print(text, flush=True))
        self._queue: queue.Queue = queue.Queue()
        self._thread: threading.Thread | None = None
        self._screens_lock = threading.Lock()
        self._screens: list[Screen] = []
        self._started = False
        self._core = None
        # The last run's hand-moved windows not yet seen in the list, and
        # until when they may still come (monotonic).
        self._record_path = record_path
        self._record_lock = threading.Lock()
        self._record: list[tuple[str, int]] = []
        self._record_homes: list[tuple[str, int, str]] = []
        self._record_until = 0.0
        # What the core last told (its worker thread; at quit, the core read
        # after the worker stopped): the record is both.
        self._told_floating: list = []
        self._told_homes: dict = {}
        if backend is not None:
            self._core = ArrangeCore(backend, log=self._log, on_screens=self._screens_seen,
                                     on_floating=self._floating_now,
                                     on_homes=self._homes_now)

    # -- public ------------------------------------------------------------

    def available(self) -> bool:
        return self._backend is not None

    def enabled(self) -> bool:
        return bool(self._settings.get(sk.ARRANGE_WINDOWS, sk.ARRANGE_WINDOWS_DEFAULT))

    def screens(self) -> list[Screen]:
        """The screens as last read (empty until the worker has read them)."""
        with self._screens_lock:
            return list(self._screens)

    def screen_label(self, screen_id: str) -> str:
        """A screen's name for people (Windows: the monitor's own name, as
        the backend read it with the screens); its id elsewhere."""
        label = getattr(self._backend, "screen_label", None)
        if label is None:
            return screen_id
        try:
            return label(screen_id) or screen_id
        except Exception:
            return screen_id

    def arrange_now(self) -> None:
        self._post(("now",))

    def core(self):
        return self._core

    def start(self) -> None:
        if self._started:
            return
        self._started = True
        if self._backend is None:
            self._log(f"[Arrange] off (no backend on {self._platform})")
            return
        on = self.enabled()
        self._load_record()
        self._settings.on_change(self._on_setting)
        if self._wm is not None:
            self._set_launch_order(on)
            self._wm.window_ids_updated.connect(self._on_windows)
            try:
                self._post(self._windows_event(list(self._wm.get_window_ids())))
            except Exception:
                pass
        self._post(("main", str(self._settings.get(sk.ARRANGE_MAIN_SCREEN,
                                                    sk.ARRANGE_MAIN_SCREEN_DEFAULT) or "")))
        self._post(("enabled", on))
        try:
            from PySide6.QtGui import QGuiApplication
            app = QGuiApplication.instance()
            if app is not None:
                for sig in (app.screenAdded, app.screenRemoved, app.primaryScreenChanged):
                    sig.connect(self._on_qt_screens)
        except Exception:
            pass
        self._thread = threading.Thread(target=self._run, name="ttmt-arrange", daemon=True)
        self._thread.start()

    def shutdown(self) -> None:
        stopped = True
        if self._thread is not None:
            self._queue.put(_STOP)
            self._thread.join(timeout=3.0)
            stopped = not self._thread.is_alive()
            self._thread = None
        if self._started and self._core is not None and stopped:
            # At quit: the windows the player moved by hand stay theirs at the
            # next start. Read only once the worker has stopped (it owns the
            # core); every change was written as it happened anyway.
            self._told_homes = self._core.homes()
            self._floating_now(self._core.floating())
        if self._wm is not None and self._started and self._backend is not None:
            try:
                self._wm.window_ids_updated.disconnect(self._on_windows)
            except Exception:
                pass

    # -- GUI thread -> worker ------------------------------------------------

    def _post(self, event) -> None:
        if self._core is not None:
            self._queue.put(event)

    def _on_windows(self, wids) -> None:
        self._post(self._windows_event(list(wids)))

    # -- the hand-moved record ----------------------------------------------

    def _path(self) -> str:
        if self._record_path is None:
            self._record_path = hand_record.default_path()
        return self._record_path

    def _load_record(self) -> None:
        if self._backend is None:
            return
        try:
            entries, homes = hand_record.load_all(self._path())
        except Exception as e:  # noqa: BLE001
            self._log(f"[Arrange] the hand-moved record could not be read: {e!r}")
            entries, homes = [], []
        with self._record_lock:
            self._record = list(entries)
            self._record_homes = list(homes)
            self._record_until = time.monotonic() + RECORD_MATCH_S
        self._log(f"[Arrange] hand-moved record: {len(entries)} window(s) from the last run"
                  + (f", {len(homes)} on a screen of their own" if homes else ""))

    def _owner(self, wid: str):
        owner_of = getattr(self._wm, "owner_of", None)
        if owner_of is None:
            return None
        try:
            return owner_of(wid)
        except Exception:
            return None

    def _windows_event(self, wids: list) -> tuple:
        """("windows", wids, the new ones to keep floating, the new ones'
        homes). A record entry is used up when its window is listed: kept
        when the same process owns it, dropped otherwise; one never listed
        within RECORD_MATCH_S is dropped."""
        keep, homes, said = [], {}, []
        with self._record_lock:
            pending = len(self._record) + len(self._record_homes)
            if pending and not self.enabled():
                said.append(f"[Arrange] off: the {pending} hand-moved window(s) of"
                            " the last run are forgotten")
                self._record, self._record_homes = [], []
            elif pending and time.monotonic() > self._record_until:
                said.append(f"[Arrange] {pending} hand-moved window(s) of the last run"
                            " never came back: forgotten")
                self._record, self._record_homes = [], []
            for entry in list(self._record) + list(self._record_homes):
                wid, pid = entry[0], entry[1]
                if wid not in wids:
                    continue
                if len(entry) == 2:
                    self._record.remove(entry)
                else:
                    self._record_homes.remove(entry)
                owner = self._owner(wid)
                if owner == pid:
                    if len(entry) == 2:
                        keep.append(wid)
                    else:
                        homes[wid] = entry[2]
                else:
                    said.append(f"[Arrange] window {wid} was moved by hand in the last run, but"
                                f" {'its process cannot be read' if owner is None else 'another process has it now'}:"
                                " forgotten")
        for line in said:
            self._log(line)
        return ("windows", wids, keep, homes)

    def _floating_now(self, wids) -> None:
        self._told_floating = list(wids)
        self._write_record()

    def _homes_now(self, homes) -> None:
        self._told_homes = dict(homes)
        self._write_record()

    def _write_record(self) -> None:
        """Write the record: the floating windows and the homes with their
        processes, and the last run's entries that may still come."""
        entries, homes = [], []
        for wid in self._told_floating:
            owner = self._owner(wid)
            if owner:
                entries.append((str(wid), int(owner)))
        for wid, screen in self._told_homes.items():
            owner = self._owner(wid)
            if owner:
                homes.append((str(wid), int(owner), str(screen)))
        with self._record_lock:
            if time.monotonic() <= self._record_until:
                listed = {e[0] for e in entries} | {h[0] for h in homes}
                entries += [e for e in self._record if e[0] not in listed]
                homes += [h for h in self._record_homes if h[0] not in listed]
        hand_record.save(self._path(), entries, homes)

    def _on_qt_screens(self, *_args) -> None:
        self._post(("screens",))

    def _on_setting(self, key, value) -> None:
        if key == sk.ARRANGE_WINDOWS:
            self._set_launch_order(bool(value))
            self._post(("enabled", bool(value)))
        elif key == sk.ARRANGE_MAIN_SCREEN:
            self._post(("main", str(value or "")))

    def _set_launch_order(self, on: bool) -> None:
        set_order = getattr(self._wm, "set_launch_order", None)
        if set_order is not None:
            set_order(bool(on))

    def _screens_seen(self, screens) -> None:
        with self._screens_lock:
            self._screens = list(screens)
        self.screens_changed.emit(list(screens))

    # -- worker thread -------------------------------------------------------

    def _handle(self, event) -> None:
        kind = event[0]
        core = self._core
        if kind == "windows":
            core.set_windows(event[1], event[2] if len(event) > 2 else (),
                             event[3] if len(event) > 3 else None)
        elif kind == "enabled":
            core.set_enabled(event[1])
        elif kind == "main":
            core.set_main(event[1])
        elif kind == "now":
            core.arrange_now()
        elif kind == "screens":
            core.screens_maybe_changed()

    def _run(self) -> None:
        core = self._core
        try:
            while True:
                wait = core.wake_in()
                try:
                    event = self._queue.get(timeout=wait) if wait is not None else self._queue.get()
                except queue.Empty:
                    event = None
                while event is not None:
                    if event is _STOP:
                        return
                    try:
                        self._handle(event)
                    except Exception as e:  # noqa: BLE001
                        self._log(f"[Arrange] {event[0]} failed: {e!r}")
                    try:
                        event = self._queue.get_nowait()
                    except queue.Empty:
                        event = None
                try:
                    core.step()
                except Exception as e:  # noqa: BLE001
                    self._log(f"[Arrange] step failed: {e!r}")
                    time.sleep(0.5)
        finally:
            close = getattr(self._backend, "close", None)
            if close is not None:
                try:
                    close()
                except Exception:
                    pass


def create_arranger(settings_manager, window_manager=None, parent=None,
                    platform: str | None = None, environ=None,
                    qt_platform: str | None = None) -> WindowArranger:
    """The launchpad's arranger: an X11 backend on Linux while Qt itself is
    on X (xcb), the Win32 backend on Windows while Qt draws on the desktop
    ("windows"), the macOS backend while Qt draws through Cocoa, none
    elsewhere (offscreen, as in the tests and --self-check, never moves a
    window on any display)."""
    platform = sys.platform if platform is None else platform
    if qt_platform is None:
        from PySide6.QtGui import QGuiApplication
        qt_platform = QGuiApplication.platformName() if QGuiApplication.instance() else ""
    backend = None
    label = platform
    native = {"win32": "windows", "darwin": "cocoa"}.get(
        platform, "xcb" if platform.startswith("linux") else None)
    if native is not None and qt_platform != native:
        label = f"{platform} (Qt {qt_platform or 'none'})"
    elif platform == "win32":
        from utils.arrange.win32 import create_backend as create_win32
        backend = create_win32(platform, environ)
    elif platform == "darwin":
        from utils.arrange.macos import create_backend as create_macos
        backend = create_macos(platform, environ)
    else:
        from utils.arrange.x11 import create_backend
        backend = create_backend(platform, environ)
    return WindowArranger(backend, settings_manager, window_manager,
                          parent=parent, platform=label)
