"""Case U, chat against three stand-ins: the parts, shared by
scripts/standin_win32_check.py (scripts/standin_win32_chat.py) and
scripts/standin_x11_check.py (scripts/standin_x11_chat.py).

A line is typed in the focused stand-in with real keys (Shift pressed
around the characters that need it, as a keyboard does) and judged
character for character: what each window's chat line SENT against what
was typed. Beside it, for each window, what its engine typed and its key
downs, its own (native) and the app's, and what the app's chat gate
believed (its state and transitions, on the stand-ins' clock).

Parts (--chat-parts takes the letters):
  a  the four modes, with stand-in 3 on WASD for keyset_dynamic and on
     passthru once in each mode: who gets the text, who does not, and
     nobody walks or jumps from it
  b  what is typed: lower case, capitals with Shift, Caps Lock, digits,
     punctuation, the numpad, BackSpace corrections, a long line, fast
     typing with key rollover, BackSpace held, a letter held until it
     repeats
  c  bound keys as letters: a toon on WASD (w a s d, space its jump), the
     arrows, Home, End and Delete inside an open line, the Default set's
     bound letters (t: tasks, g: gags) with chat on the focused toon only
  d  every way a line opens and closes, then the app's state against every
     window's and whether the next walk key walks every toon
  e  walking and chat together, Keep-Alive, Instant action, Click Sync and
     global hotkeys: Shift+K typed in a line (a letter there) and with the
     app's own window focused (a hotkey), Ctrl+K from a line (a hotkey that
     types nothing)
  f  the focus moving mid-line, a background line left open, the chat
     gate's wrong-capture healers (a bound hold, two bound holds, the TTL)
  g  the same line at 15 and 60 frames a second, and a key held there
  h  global hotkeys whose modifier the focused toon's keyset binds, with no
     line open
  i  Instant action outside a line, the focused toon included: Perform
     Action on Delete (the stock key) and on BackSpace (a player's own
     binding), held 1 s with the keyboard's repeats, Instant action on and
     off; then BackSpace held in an open line with it on
A failing check is a finding: the case does not fix it. Each platform's
module names the parts with no finding open there (its SETTLED), which the
check's default list runs; --chat-parts abcdefghi runs every part.

The platform side (plat) gives: kb (key, tap, text, hold_keys, hold_char:
the keyboard), inp (click, hold, key, os_down), focus_title(wid),
plain(x, y, w, h) with plain_wid and plain_typed, screen_point(sd, x, y)
for a point of a stand-in's client area, typed(sd, recs) and
keydowns(sd, t0, t1) for the evidence, post_escape(sd), title_point(wid),
has_focus(wid), focus_name(), first_keydown(sd, t0, t1, keys) and
focused_downs(sd, t0, t1, key), num_lock(on).
"""
from __future__ import annotations

import json
import re
import time

from standin_common import jumped, now, walked

TOKEN = re.compile(r"<(\w+)>")
WALK_HOLD = 0.5          # s: the walk key after a line
WALK_MIN = 4.0           # a toon walks 8 in 0.5 s; less than this is "did not walk"
CLOSED = "<opened and closed unsent>"   # judge(): the line opens, then closes unsent


def chat_of(recs) -> list:
    return [(r["state"], r.get("how"), r["text"]) if r["state"] == "open" else
            (r["state"], r["text"]) for r in recs if r["k"] == "chat"]


def sent_of(recs) -> list:
    return [r["text"] for r in recs if r["k"] == "chat" and r["state"] == "sent"]


def turned(sd, t0, t1) -> float:
    hs = [r["h"] for r in sd.records(t0, t1) if r["k"] == "pose"]
    return round(abs(hs[-1] - hs[0]), 2) if len(hs) > 1 else 0.0


def open_now(sd) -> bool:
    state = None
    for r in sd.records():
        if r["k"] == "chat":
            state = r["state"]
    return state == "open"


class ChatCases:
    """The parts. plat is the platform's side (scripts/standin_win32_chat.py,
    scripts/standin_x11_chat.py): its keyboard (kb) and input (inp), and
    what can only be read or done the platform's way (see ChatPlatform)."""

    def __init__(self, run, sds, plat):
        self.run, self.c, self.app = run, run.c, run.app
        self.plat, self.kb, self.inp = plat, plat.kb, plat.inp
        self.a, self.b, self.cc = sds
        self.sds = list(sds)
        self.focus_title = plat.focus_title
        self.names = {self.a.hwnd: "1", self.b.hwnd: "2", self.cc.hwnd: "3"}

    # ── the app ──────────────────────────────────────────────────────────
    def ask(self, cmd, answer):
        return self.app.ask(cmd, answer)

    def mode(self, m):
        self.ask(f"SETTING chat_handling_mode {json.dumps(m)}", "DONE SETTING")

    def keyset(self, sd, name):
        self.ask(f"KEYSET {sd.hwnd} {name}", "DONE KEYSET")

    def passthru(self, sd, on):
        self.ask(f"PASSTHRU {sd.hwnd} {1 if on else 0}", "DONE PASSTHRU")

    def chat_switch(self, sd, on):
        """The toon's per-toon chat switch (its strip's chat block)."""
        self.ask(f"CHAT {sd.hwnd} {1 if on else 0}", "DONE CHAT")

    def by_typing(self, on):
        self.ask(f"CHATBYTYPING {1 if on else 0}", "DONE CHATBYTYPING")
        for sd in self.sds:
            sd.send(f"CHATBYTYPING {1 if on else 0}")
        time.sleep(0.2)

    def gate(self, t0, t1) -> str:
        """The chat gate's transitions between t0 and t1, ms after t0."""
        out = []
        for line in list(self.app.all):
            if line.startswith("FSM "):
                _, t, change, cause = line.split(" ", 3)
                if t0 <= float(t) <= t1:
                    out.append(f"{change}({cause})@{round(float(t) - t0)}")
        return " ".join(out) or "no change"

    def verdicts(self, t0, t1) -> str:
        out = []
        for line in list(self.app.all):
            if line.startswith("FSMKEY "):
                _, t, key, kind, state = line.split(" ", 4)
                if t0 <= float(t) <= t1:
                    out.append(f"{key}:{kind}/{state}")
        return " ".join(out[:40])

    def state(self) -> dict:
        st = self.app.status()
        return {"fsm": st["fsm"], "chat": st["chat_active"], "soft": st["soft"],
                "lines": {self.names.get(int(w), w): how for w, how in st["lines"].items()},
                "chat_enabled": st["chat_enabled"], "mode_b": st["mode_b"],
                "strict": st["strict"]}

    # ── a line ───────────────────────────────────────────────────────────
    def line(self, seq, opener="enter", closer="enter", **typing) -> tuple:
        t0 = now()
        if opener == "enter":
            self.kb.tap("Return")
            time.sleep(0.25)
        elif opener == "button":
            self.click_chat_button(self.a)
            time.sleep(0.3)
        self.kb.text(seq, **typing)
        time.sleep(0.2)
        if closer == "enter":
            self.kb.tap("Return")
        elif closer == "escape":
            self.kb.tap("Escape")
        time.sleep(0.8)
        return t0, now()

    def click_chat_button(self, sd):
        r = sd.first("ready")
        return self.inp.click(*self.plat.screen_point(sd, r["cx"], r["cy"]))

    def click_scene(self, sd):
        r = sd.first("ready")
        return self.inp.click(*self.plat.screen_point(sd, r["w"] // 2, r["h"] // 2 + 60))

    def evidence(self, sd, t0, t1) -> str:
        recs = sd.records(t0 - 1, t1)
        return (f"chat {chat_of(recs)}; {self.plat.typed(sd, recs)}; key-downs "
                f"[{self.plat.keydowns(sd, t0 - 1, t1)}]; walked {walked(sd, t0, t1)} "
                f"turned {turned(sd, t0, t1)} jumped {jumped(recs)}")

    def judge(self, tag, label, sd, t0, t1, want, still=True) -> bool:
        """want: the text the window's line must send (one line), None for
        a line left untouched, or a list of the sent texts."""
        recs = sd.records(t0 - 1, t1)
        chat = chat_of(recs)
        sent = sent_of(recs)
        if want is None:
            ok_text = chat == []
            what = "its line untouched"
        elif want is CLOSED:
            ok_text = sent == [] and [r[0] for r in chat] == ["open", "closed"]
            what = "opens its line and closes it unsent"
        elif isinstance(want, list):
            ok_text = sent == want
            what = f"sends {want}"
        else:
            ok_text = sent == [want]
            what = f"sends {want!r}"
        moved = walked(sd, t0, t1) >= 0.5 or turned(sd, t0, t1) >= 1.0 or jumped(recs) > 0
        cond = ok_text and (not still or not moved) and not open_now(sd)
        return self.c.ok(f"[U{tag}] {label}: stand-in {sd.n} {what}"
                         + (", does not move" if still else "") + ", line closed at the end",
                         cond, self.evidence(sd, t0, t1)
                         + ("" if not open_now(sd) else "; ITS LINE IS STILL OPEN"))

    def judge_all(self, tag, label, t0, t1, wants: dict, still=True):
        for sd in self.sds:
            self.judge(tag, label, sd, t0, t1, wants.get(sd.n), still)
        self.c.info(f"[U{tag}] {label}: the chat gate",
                    f"{self.gate(t0, t1)}; verdicts {self.verdicts(t0, t1)}; now {self.state()}")

    def settled(self, tag, label) -> bool:
        """After a line: the app's chat state against every window's, then
        the next walk key (Up, 0.5 s) walks every toon on a keyset. When the
        app is wrong, how long it stays wrong."""
        st = self.state()
        windows = {sd.n: open_now(sd) for sd in self.sds}
        app_closed = not st["chat"] and not st["soft"] and not st["lines"]
        agree = app_closed and not any(windows.values())
        self.c.ok(f"[U{tag}] {label}: afterwards the app believes every line closed, and "
                  f"every line is", agree, f"app {st}; windows open {windows}")
        time.sleep(0.3)
        t0, t1 = self.inp.hold("Up", WALK_HOLD * 1000, repeat=False)
        time.sleep(0.7)
        dist = {sd.n: walked(sd, t0, t1 + 400) for sd in self.sds}
        ok = all(d >= WALK_MIN for d in dist.values())
        self.c.ok(f"[U{tag}] {label}: then Up held 0.5 s walks every toon", ok,
                  f"walked {dist}; chat gate {self.gate(t0 - 1, t1 + 400)}")
        if not agree or not ok:
            self.recover(tag, label)
        return agree and ok

    def stays_open(self, tag, label, sd, wait=10.0):
        """A window whose line the app does not know is open: does anything
        close it with nothing pressed, and does an Escape in the focused
        toon (the key a player would try) close it?"""
        t0 = now()
        end = time.monotonic() + wait
        while time.monotonic() < end and open_now(sd):
            time.sleep(0.5)
        still = open_now(sd)
        self.c.info(f"[U{tag}] {label}: stand-in {sd.n}'s line with nothing pressed",
                    f"{'still open' if still else 'closed'} after "
                    f"{round((now() - t0) / 1000, 1)} s; app {self.state()}")
        if not still:
            return
        t0 = now()
        self.kb.tap("Escape")
        time.sleep(0.6)
        self.c.info(f"[U{tag}] {label}: then Escape in the focused toon",
                    f"stand-in {sd.n}'s line {'still open' if open_now(sd) else 'closed'}; "
                    f"its key-downs [{self.plat.keydowns(sd, t0 - 1, now())}]; chat gate "
                    f"{self.gate(t0, now())}")

    def recover(self, tag, label):
        """How long the app's wrong state lasts with nothing pressed, then
        every line closed and the app back to ROUTE for the next case."""
        t0 = time.monotonic()
        st = self.state()
        while time.monotonic() - t0 < 17 and (st["chat"] or st["soft"]):
            time.sleep(0.5)
            st = self.state()
        self.c.info(f"[U{tag}] {label}: the app's chat state with nothing pressed",
                    f"{st} after {round(time.monotonic() - t0, 1)} s")
        self.reset_lines()

    def reset_lines(self):
        """Close any line still open (the check posts Escape to that window
        itself, so the focus does not move), and come back to stand-in 1
        with the app routing."""
        for sd in self.sds:
            if open_now(sd):
                self.plat.post_escape(sd)
                time.sleep(0.3)
        if self.state()["lines"]:
            gone = self.ask("FORGETLINES", "DONE FORGETLINES")
            self.c.info("the check cleared the app's open lines (it closed the windows' "
                        "lines itself)", gone[len("DONE FORGETLINES "):])
        self.run.focus(self.a)
        time.sleep(0.3)

    def walk_ok(self) -> bool:
        return self.run.focus(self.a)

    # ── a: the modes ─────────────────────────────────────────────────────
    def part_a(self):
        c = self.c
        api = json.loads(self.ask("API", "API ")[len("API "):])
        c.ok("[Ua] per_toon: the toon session offers a per-toon chat switch (the Settings "
             "choice reads \"Pick the toons one by one\")",
             "set_chat" in api,
             f"its chat names: {api}; the per_toon flag of each toon is its own switch "
             f"and not on passthru (ToonSession._rebuild_slot_views)")
        modes = (("focused_only", {1}), ("all_toons", {1, 2, 3}),
                 ("keyset_dynamic", {1, 2}), ("per_toon", {1, 2, 3}))
        for m, gets in modes:
            self.mode(m)
            if m == "keyset_dynamic":
                self.keyset(self.cc, "WASD")
            time.sleep(0.4)
            word = f"hello from {m.split('_')[0]}"
            t0, t1 = self.line(word)
            self.judge_all("a", f"{m}{' (stand-in 3 on WASD)' if m == 'keyset_dynamic' else ''}",
                           t0, t1, {n: (word if n in gets else None) for n in (1, 2, 3)})
            self.passthru(self.cc, True)
            time.sleep(0.4)
            word = "on passthru"
            t0, t1 = self.line(word)
            self.judge_all("a", f"{m}, stand-in 3 on passthru", t0, t1,
                           {n: (word if n in gets else None) for n in (1, 2)})
            self.passthru(self.cc, False)
            if m == "keyset_dynamic":
                self.keyset(self.cc, "Default")
            time.sleep(0.4)
            if m == "per_toon":
                # The switch itself: stand-in 3's chat off, then on again.
                self.chat_switch(self.cc, False)
                time.sleep(0.4)
                word = "three keeps out"
                t0, t1 = self.line(word)
                self.judge_all("a", "per_toon, stand-in 3's chat switched off", t0, t1,
                               {1: word, 2: word, 3: None})
                self.chat_switch(self.cc, True)
                time.sleep(0.4)
                word = "three is back"
                t0, t1 = self.line(word)
                self.judge_all("a", "per_toon, stand-in 3's chat switched on again", t0, t1,
                               {1: word, 2: word, 3: word})
        self.mode("all_toons")

    # ── b: what is typed ─────────────────────────────────────────────────
    def part_b(self):
        self.mode("all_toons")
        time.sleep(0.3)
        lines = (
            ("lower case and a space", "hello there", "hello there", {}),
            ("capitals with Shift", "Hello World", "Hello World", {}),
            ("digits", "12345 67890", "12345 67890", {}),
            ("punctuation with and without Shift", "hi! ok? it's a,b.c: x-y",
             "hi! ok? it's a,b.c: x-y", {}),
            ("the numpad", "n<KP_1><KP_2><KP_3>", "n123", {}),
            ("BackSpace corrections", "helo<BackSpace>lo wrld<BackSpace><BackSpace><BackSpace>orld",
             "hello world", {}),
            ("a long line (64 characters)",
             "the quick brown fox jumps over the lazy dog again and again 0123",
             "the quick brown fox jumps over the lazy dog again and again 0123", {}),
            ("fast typing with key rollover", "rollover typing", "rollover typing",
             {"rollover": True, "gap": 0.035}),
        )
        for label, seq, want, typing in lines:
            numpad = "<KP_" in seq
            if numpad:
                self.plat.num_lock(True)        # numpad digits, as a player types them
            t0, t1 = self.line(seq, **typing)
            if numpad:
                self.plat.num_lock(False)
            self.judge_all("b", label, t0, t1, {1: want, 2: want, 3: want})
        # Caps Lock on, typed, off again (an even number of presses: the
        # machine's Caps Lock ends as it was)
        t0 = now()
        self.kb.tap("Return")
        time.sleep(0.25)
        self.kb.tap("Caps_Lock")
        try:
            time.sleep(0.1)
            self.kb.text("abc Def")
        finally:
            self.kb.tap("Caps_Lock")
        time.sleep(0.2)
        self.kb.tap("Return")
        time.sleep(0.8)
        self.judge_all("b", "Caps Lock on: abc Def", t0, now(),
                       {1: "ABC dEF", 2: "ABC dEF", 3: "ABC dEF"})
        self.held_lines("b")

    def held_lines(self, tag, at=""):
        """BackSpace held to clear a word, then a letter held until it
        repeats. The app posts each key-down of the held key once to every
        background line, so those lines take all n the keyboard sent. The
        focused window takes them as Windows queues them: a key-down that
        comes while the last one is still unread is merged into it (its
        repeat count grows), and a Panda window types one character per
        message whatever the count. So below the repeat rate the focused
        line keeps fewer, as the game would; it is judged by the messages
        it took, and the merge is reported. A keyboard whose repeats the
        check cannot count (X11: the server makes them) gives None for n:
        the focused window took each one (X11 does not merge), so n is
        what it took."""
        word = "keep this words"
        t0 = now()
        self.kb.tap("Return")
        time.sleep(0.25)
        self.kb.text(word)
        n = self.kb.hold_char("<BackSpace>", 800)
        time.sleep(0.2)
        self.kb.text("x")
        self.kb.tap("Return")
        time.sleep(0.8)
        t1 = now()
        took, counts = self.plat.focused_downs(self.a, t0, t1, "BackSpace")
        n = took if n is None else n
        self.c.info(f"[U{tag}] BackSpace held 0.8 s{at}: key-downs sent, and the messages "
                    "stand-in 1 took for them (their repeat counts, where the platform "
                    "has them)",
                    f"{n} key-downs; {took} messages {counts}")
        self.judge_all(tag, f"BackSpace held 0.8 s{at}: each background line deletes all {n}, "
                       "the focused one one per message", t0, t1,
                       {1: word[:len(word) - took] + "x", 2: word[:len(word) - n] + "x",
                        3: word[:len(word) - n] + "x"})
        t0 = now()
        self.kb.tap("Return")
        time.sleep(0.25)
        self.kb.text("ok ")
        n = self.kb.hold_char("x", 1000)
        time.sleep(0.2)
        self.kb.tap("Return")
        time.sleep(0.8)
        t1 = now()
        took, counts = self.plat.focused_downs(self.a, t0, t1, "x")
        n = took if n is None else n
        self.c.info(f"[U{tag}] x held 1 s{at}: key-downs sent, and the messages stand-in 1 "
                    "took for them (their repeat counts, where the platform has them)",
                    f"{n} key-downs; {took} messages "
                    f"{counts}")
        self.judge_all(tag, f"x held 1 s{at}: each background line types all {n}, the focused "
                       "one one per message", t0, t1,
                       {1: "ok " + "x" * took, 2: "ok " + "x" * n, 3: "ok " + "x" * n})

    # ── c: bound keys as letters ─────────────────────────────────────────
    def part_c(self):
        self.mode("all_toons")
        for who in (self.b, self.a):
            self.keyset(who, "WASD")
            time.sleep(0.5)
            if who is self.a:
                self.run.focus(self.a)
            t0, t1 = self.line("was it sad, said a dad")
            self.judge_all("c", f"stand-in {who.n} on WASD (w a s d typed, space its jump)",
                           t0, t1, {n: "was it sad, said a dad" for n in (1, 2, 3)})
            self.keyset(who, "Default")
            time.sleep(0.5)
        self.run.focus(self.a)
        # the caret keys inside an open line
        t0, t1 = self.line("abcdef<Left><Left><Home><Delete><End>!<Up><Down>")
        for sd in self.sds:
            self.judge("c", "inside an open line: abcdef, Left, Left, Home, Delete, End, !, "
                       "Up, Down", sd, t0, t1, "bcdef!", still=sd is not self.a)
        self.c.info("[Uc] the focused window's own walking with the line open (its engine "
                    "reads the arrows natively; the game's choice is not known)",
                    f"walked {walked(self.a, t0, t1)} turned {turned(self.a, t0, t1)}")
        # the Default set's bound letters, chat on the focused toon only
        self.mode("focused_only")
        time.sleep(0.3)
        t0, t1 = self.line("get the gift")
        self.judge_all("c", "focused_only, a line with the bound t (tasks) and g (gags)",
                       t0, t1, {1: "get the gift"})
        for sd in (self.b, self.cc):
            got = self.plat.keydowns(sd, t0 - 1, t1)
            self.c.ok(f"[Uc] focused_only: stand-in {sd.n} gets no key of that line at all",
                      got == "", f"key-downs [{got}]")
        self.mode("all_toons")

    # ── d: opening and closing ───────────────────────────────────────────
    def part_d(self):
        self.mode("all_toons")
        time.sleep(0.3)
        t0, t1 = self.line("hi")
        self.judge_all("d", "Enter, hi, Enter", t0, t1, {n: "hi" for n in (1, 2, 3)})
        self.settled("d", "Enter, hi, Enter")
        t0, t1 = self.line("hi", closer="escape")
        self.judge_all("d", "Enter, hi, Escape", t0, t1, {n: CLOSED for n in (1, 2, 3)})
        self.settled("d", "Enter, hi, Escape")
        t0, t1 = self.line("")
        self.judge_all("d", "Enter, Enter on an empty line", t0, t1, {n: "" for n in (1, 2, 3)})
        self.settled("d", "Enter, Enter on an empty line")
        # chat by typing: a letter opens the line
        self.by_typing(True)
        t0, t1 = self.line("hey there", opener=None)
        self.judge_all("d", "chat by typing: hey there, Enter", t0, t1,
                       {n: "hey there" for n in (1, 2, 3)})
        self.by_typing(False)
        self.settled("d", "chat by typing")
        # the mouse on the chat button: the app sees no open
        for label, seq, want in (("hi there", "hi there", "hi there"),
                                 ("one letter (k)", "k", "k"),
                                 ("hi, BackSpace, o", "hi<BackSpace>o", "ho"),
                                 ("a word starting with a bound letter (test)", "test", "test")):
            t0, t1 = self.line(seq, opener="button")
            self.judge_all("d", f"the chat button, then {label}, Enter", t0, t1,
                           {1: want, 2: None, 3: None})
            self.settled("d", f"the chat button, then {label}")
        # a click away mid-line
        t0 = now()
        self.kb.tap("Return")
        time.sleep(0.25)
        self.kb.text("hel")
        self.click_scene(self.a)
        time.sleep(0.3)
        self.kb.text("lo")
        time.sleep(0.2)
        self.kb.tap("Return")
        time.sleep(0.8)
        t1 = now()
        self.judge_all("d", "Enter, hel, a click in the window's scene, lo, Enter", t0, t1,
                       {n: "hello" for n in (1, 2, 3)})
        self.c.info("[Ud] the click away: stand-in 1's line focus",
                    [(r["on"], round(r["t"] - t0)) for r in self.a.records(t0, t1)
                     if r["k"] == "chat-focus"])
        self.settled("d", "a click away mid-line")
        # a reply: the next Enter right after a send
        t0 = now()
        self.kb.tap("Return")
        time.sleep(0.25)
        self.kb.text("hi")
        self.kb.tap("Return")
        time.sleep(0.15)
        self.kb.tap("Return")
        time.sleep(0.25)
        self.kb.text("yo")
        self.kb.tap("Return")
        time.sleep(0.8)
        t1 = now()
        self.judge_all("d", "a reply: Enter hi Enter, 150 ms, Enter yo Enter", t0, t1,
                       {n: ["hi", "yo"] for n in (1, 2, 3)})
        self.settled("d", "a reply")

    # ── e: walking and chat together ─────────────────────────────────────
    def part_e(self):
        c = self.c
        self.mode("all_toons")
        time.sleep(0.3)
        # Up held across a whole line (it repeats until Enter goes down, and
        # not again: a keyboard repeats the last key pressed)
        t0 = self.kb.hold_keys(["Up"], 900, release=False)
        t_open = self.kb.tap("Return")
        time.sleep(0.25)
        self.kb.text("go")
        t_send = self.kb.tap("Return")
        time.sleep(0.8)
        t1 = self.inp.key("Up", True)
        time.sleep(0.8)
        for sd in self.sds:
            c.info(f"[Ue] Up held, Enter go Enter, Up still held: stand-in {sd.n}",
                   f"walked {walked(sd, t0, t_open)} before the open, "
                   f"{walked(sd, t_open, t_send)} with the line open, "
                   f"{walked(sd, t_send, t1)} after the send; "
                   f"{self.evidence(sd, t0, t1 + 700)}")
            self.c.ok(f"[Ue] Up held across a line: stand-in {sd.n} sends 'go' and ends "
                      f"stopped with nothing held",
                      sent_of(sd.records(t0, t1 + 700)) == ["go"]
                      and walked(sd, t1 + 200, t1 + 700) < 0.3,
                      self.evidence(sd, t0, t1 + 700))
        c.info("[Ue] Up held across a line: the chat gate", self.gate(t0, t1 + 700))
        self.settled("e", "Up held across a line")
        # a walk key right after a send (the grace after a close)
        t0, _ = self.line("ok", closer=None)
        t_send = self.kb.tap("Return")
        time.sleep(0.1)
        u0, u1 = self.inp.hold("Up", 600, repeat=False)
        time.sleep(0.6)
        dist = {sd.n: walked(sd, u0, u1 + 400) for sd in self.sds}
        c.ok("[Ue] Up 100 ms after a send, held 0.6 s: every toon walks",
             all(d >= 6.0 for d in dist.values()),
             f"walked {dist}; chat gate {self.gate(t_send - 1, u1 + 400)}")
        self.reset_lines()
        # Keep-Alive while a line is open
        for m, open_in in (("all_toons", {1, 2, 3}), ("focused_only", {1})):
            self.mode(m)
            time.sleep(0.3)
            t0 = now()
            self.kb.tap("Return")
            time.sleep(0.25)
            self.kb.text("abc")
            fired = []
            for action in ("up", "jump"):
                line = self.ask(f"KEEPALIVE {action}", "KEEPALIVE ")
                fired.append((action, dict(x.split("=", 1) for x in line.split()[1:])["fired"]))
                time.sleep(0.5)
            self.kb.text("def")
            self.kb.tap("Return")
            time.sleep(0.8)
            t1 = now()
            for sd in self.sds:
                recs = sd.records(t0 - 1, t1)
                if sd.n in open_in:
                    self.judge("e", f"{m}: Keep-Alive (up, then jump) fires while the line is "
                               f"open", sd, t0, t1, "abcdef")
                else:
                    c.ok(f"[Ue] {m}: Keep-Alive while stand-in 1's line is open: stand-in "
                         f"{sd.n} (no line open) takes it and jumps",
                         jumped(recs) >= 1 and chat_of(recs) == [], self.evidence(sd, t0, t1))
            c.info(f"[Ue] {m}: Keep-Alive fired", fired)
        self.mode("all_toons")
        self.settled("e", "Keep-Alive while a line is open")
        # Instant action while a line is open
        self.ask("SETTING instant_action_enabled true", "DONE SETTING")
        for sd in self.sds:
            self.ask(f"INSTANT {sd.hwnd} 1", "DONE INSTANT")
        time.sleep(0.4)
        t0, t1 = self.line("abcd<Home><Delete>")
        self.judge_all("e", "Instant action on: abcd, Home, Delete (its Perform Action key)",
                       t0, t1, {n: "bcd" for n in (1, 2, 3)})
        for sd in self.sds:
            self.ask(f"INSTANT {sd.hwnd} 0", "DONE INSTANT")
        self.settled("e", "Instant action while a line is open")
        # Click Sync while a line is open
        for sd in self.sds:
            self.ask(f"CLICKSYNC {sd.hwnd} 1", "DONE CLICKSYNC")
        time.sleep(0.8)
        t0 = now()
        self.kb.tap("Return")
        time.sleep(0.25)
        self.kb.text("ab")
        r = self.a.first("ready")
        self.inp.click(*self.plat.screen_point(self.a, r["gx"], r["gy"]))
        time.sleep(0.4)
        self.kb.text("cd")
        self.kb.tap("Return")
        time.sleep(0.8)
        t1 = now()
        self.judge_all("e", "Click Sync on: Enter, ab, a click on the GUI button, cd, Enter",
                       t0, t1, {n: "abcd" for n in (1, 2, 3)})
        c.info("[Ue] Click Sync: the GUI button's clicks",
               {sd.n: len([x for x in sd.records(t0, t1) if x["k"] == "gui"]) for sd in self.sds})
        for sd in self.sds:
            self.ask(f"CLICKSYNC {sd.hwnd} 0", "DONE CLICKSYNC")
        self.settled("e", "Click Sync while a line is open")
        # a hotkey on a typeable chord (Shift+K): a letter inside a line
        self.ask('SETTING hotkey_bindings {"keepalive.toggle_all": "shift+k"}', "DONE SETTING")
        time.sleep(0.8)
        mark = len(self.app.all)
        # A limit of posting keys, not a finding: a background game (Panda3D,
        # and the stand-in) takes a letter's case from the live Shift state
        # when it reads the posted key, so a key the app posts after the
        # player let go of Shift comes out lower case. Seen once on Windows
        # (a VM slowed after an update restart): the typist held K 170 ms
        # (33 ms as a rule) and the app posted the second K to the background
        # windows 220 ms after its press, after Shift was up, and both
        # background lines sent 'OK kid'. Part e alone passed twice right
        # after. It shows only when the app is that late.
        t0, t1 = self.line("OK Kid")
        fired = [x for x in self.app.all[mark:] if x.startswith("HOTKEY ")]
        self.judge_all("e", "a hotkey bound to Shift+K, OK Kid typed", t0, t1,
                       {n: "OK Kid" for n in (1, 2, 3)})
        c.ok("[Ue] the Shift+K hotkey does not fire from a chat line", not fired, fired)
        # ... and a hotkey with no line open, fired by the router. With a game
        # focused the Default set's Shift (map) is withheld before the hotkey
        # matcher sees it (part h), so the app's own window has the focus.
        self.hotkey_from_own_window("e", "Shift_L", "keepalive.toggle_all")
        self.settled("e", "back from the app's own window")
        # a chord with Ctrl fires from a line as before, and types nothing.
        # Ctrl is the stand-ins' jump key, and they jump with a line open
        # (whether the game's chat box lets a toon jump is not known here):
        # the lines are judged, not the jumps.
        self.ask('SETTING hotkey_bindings {"app.refresh": "ctrl+k"}', "DONE SETTING")
        time.sleep(0.8)
        mark = len(self.app.all)
        t0 = now()
        self.kb.tap("Return")
        time.sleep(0.25)
        self.kb.text("ab")
        self.kb.key("Control_L", False)
        time.sleep(0.03)
        self.kb.tap("k")
        time.sleep(0.03)
        self.kb.key("Control_L", True)
        time.sleep(0.1)
        self.kb.text("c")
        time.sleep(0.2)
        self.kb.tap("Return")
        time.sleep(0.8)
        t1 = now()
        fired = [x.split()[-1] for x in self.app.all[mark:] if x.startswith("HOTKEY ")]
        c.ok("[Ue] a Ctrl+K hotkey fires once from a chat line", fired == ["app.refresh"], fired)
        self.judge_all("e", "a hotkey bound to Ctrl+K, pressed between ab and c", t0, t1,
                       {n: "abc" for n in (1, 2, 3)}, still=False)
        c.info("[Ue] Ctrl+K in a line: jumps (Ctrl is the stand-ins' jump key)",
               {sd.n: jumped(sd.records(t0, t1)) for sd in self.sds})
        self.ask('SETTING hotkey_bindings {}', "DONE SETTING")
        self.settled("e", "a hotkey while typing")

    def hotkey_from_own_window(self, tag, mod, action):
        c = self.c
        wid = int(self.ask("SELFWIN show", "DONE SELFWIN").split()[-1])
        try:
            time.sleep(0.4)
            self.inp.click(*self.plat.title_point(wid))           # its title bar
            end = time.monotonic() + 5
            while time.monotonic() < end and not self.app.status()["self"]:
                time.sleep(0.2)
            st = self.app.status()
            if not c.ok(f"[U{tag}] the app's own window has the focus, and the app knows",
                        self.plat.has_focus(wid) and st["self"],
                        f"focus {self.plat.focus_name()}, the window {wid}, "
                        f"the app in front {st['self']}"):
                return
            mark = len(self.app.all)
            self.kb.key(mod, False)
            time.sleep(0.03)
            self.kb.tap("k")
            time.sleep(0.03)
            self.kb.key(mod, True)
            time.sleep(0.6)
            fired = [x.split()[-1] for x in self.app.all[mark:] if x.startswith("HOTKEY ")]
            c.ok(f"[U{tag}] the app's own window focused, no line: {mod.split('_')[0]}+K fires "
                 "its hotkey once", fired == [action], fired)
        finally:
            self.ask("SELFWIN hide", "DONE SELFWIN")
            self.run.focus(self.a)

    # ── h: hotkeys on a modifier the keyset binds ────────────────────────
    def part_h(self):
        """With no line open the focused toon's keyset is routed, and the
        Default set binds Shift (map), Ctrl (jump) and Alt (book)."""
        c = self.c
        self.ask('SETTING hotkey_bindings {"keepalive.toggle_all": "shift+k", '
                 '"app.refresh": "ctrl+k"}', "DONE SETTING")
        time.sleep(0.8)
        for mod, action in (("Shift_L", "keepalive.toggle_all"), ("Control_L", "app.refresh")):
            mark = len(self.app.all)
            self.kb.key(mod, False)
            time.sleep(0.03)
            self.kb.tap("k")
            time.sleep(0.03)
            self.kb.key(mod, True)
            time.sleep(0.6)
            fired = [x.split()[-1] for x in self.app.all[mark:] if x.startswith("HOTKEY ")]
            c.ok(f"[Uh] with no line open, {mod.split('_')[0]}+K (a modifier the keyset "
                 f"binds) fires its hotkey once", fired == [action], fired)
        self.ask('SETTING hotkey_bindings {}', "DONE SETTING")
        self.settled("h", "hotkeys on a bound modifier")

    # ── i: Instant action on the focused toon ────────────────────────────
    def part_i(self):
        """Every toon on the Default set, chat on the focused toon only (a
        player's usual setup). Perform Action's key held 1 s, the keyboard
        repeating it: with Instant action on, each toon gets one tap at the
        press (one key-down and one key-up, the app's) and nothing more;
        with it off, each gets the key down at the press and up at the
        release, once each, from one path (the app's, or for the focused
        toon its own keyboard: never both). Then BackSpace bound so and
        held in an open line still deletes with its repeats."""
        c = self.c
        self.mode("focused_only")
        self.ask("SETTING instant_action_enabled true", "DONE SETTING")

        def instant(on):
            for sd in self.sds:
                self.ask(f"INSTANT {sd.hwnd} {1 if on else 0}", "DONE INSTANT")
            time.sleep(0.4)

        def held(key, label, want_tap):
            self.run.focus(self.a)
            time.sleep(0.3)
            t0 = now()
            n = self.kb.hold_char(f"<{key}>", 1000)
            time.sleep(0.6)
            t1 = now()
            for sd in self.sds:
                ev = self.plat.key_events(sd, t0, t1, key)
                app = [e for e in ev if e.endswith("*")]
                own = [e for e in ev if not e.endswith("*")]
                if want_tap:
                    ok = app == ["down*", "up*"] and own == []
                    what = "one tap from the app, nothing else"
                else:
                    ok = (app == ["down*", "up*"] and own == []) or (
                        sd is self.a and app == [] and own[:1] == ["down"]
                        and own[-1:] == ["up"] and own.count("up") == 1)
                    what = "the key down at the press and up at the release, from one path"
                c.ok(f"[Ui] {label}: stand-in {sd.n}{' (focused)' if sd is self.a else ''} "
                     f"gets {what}", ok, f"{ev} (the keyboard sent {n} key-downs); "
                     f"chat gate {self.gate(t0, t1)}; verdicts {self.verdicts(t0, t1)}")

        try:
            for key in ("Delete", "BackSpace"):
                self.ask(f"BINDKEY Default action {key}", "DONE BINDKEY")
                instant(True)
                held(key, f"Perform Action on {key}, Instant action on, held 1 s", True)
                instant(False)
                held(key, f"Perform Action on {key}, Instant action off, held 1 s", False)
            # BackSpace bound to Perform Action, in a line: it edits the line.
            instant(True)
            self.run.focus(self.a)
            t0 = now()
            self.kb.tap("Return")
            time.sleep(0.25)
            self.kb.text("abcd")
            n = self.kb.hold_char("<BackSpace>", 900)
            time.sleep(0.1)
            self.kb.text("xy")
            self.kb.tap("Return")
            time.sleep(0.8)
            t1 = now()
            c.info("[Ui] BackSpace held in the line: the keyboard sent", f"{n} key-downs")
            self.judge("i", "Perform Action on BackSpace, Instant action on: Enter, abcd, "
                       "BackSpace held 0.9 s (its repeats delete them all), xy, Enter",
                       self.a, t0, t1, "xy")
            for sd in (self.b, self.cc):
                self.judge("i", "the same line, Focused-only chat", sd, t0, t1, None)
        finally:
            instant(False)
            self.ask("BINDKEY Default action Delete", "DONE BINDKEY")
        self.settled("i", "Instant action on the focused toon")

    # ── f: focus ─────────────────────────────────────────────────────────
    def part_f(self):
        c = self.c
        self.mode("all_toons")
        time.sleep(0.3)
        # to the other game mid-line: the line stays open, with its text, in
        # the window the focus left and in the windows it was mirrored to
        # (the chat ledger); the other game's own line takes the typing
        t0 = now()
        self.kb.tap("Return")
        time.sleep(0.25)
        self.kb.text("hel")
        t_move = now()
        moved = self.focus_title(self.b.hwnd)
        time.sleep(0.4)
        self.kb.text("lo")
        self.kb.tap("Return")
        time.sleep(0.8)
        t1 = now()
        c.info("[Uf] Enter, hel in stand-in 1, the focus to stand-in 2, lo, Enter",
               f"moved {moved} at {round(t_move - t0)} ms; chat gate {self.gate(t0, t1)}")
        for sd in self.sds:
            c.info(f"[Uf] (to the other game) stand-in {sd.n}", self.evidence(sd, t0, t1))
        self.judge("f", "to the other game mid-line", self.b, t0, t1, "hello")
        for sd in (self.a, self.cc):
            recs = sd.records(t0 - 1, t1)
            c.ok(f"[Uf] to the other game mid-line: stand-in {sd.n}'s line stays open, "
                 "nothing sent, nothing closed", sent_of(recs) == [] and open_now(sd)
                 and not any(r[0] == "closed" for r in chat_of(recs)),
                 self.evidence(sd, t0, t1))
        st = self.state()
        windows = {sd.n: open_now(sd) for sd in self.sds}
        c.ok("[Uf] to the other game mid-line: afterwards the app's open lines are the "
             "windows' open lines", set(st["lines"]) == {str(n) for n, o in windows.items() if o}
             and not st["chat"], f"app {st}; windows open {windows}")
        # the toons whose line is open stand; the focused one walks
        time.sleep(0.3)
        h0, h1 = self.inp.hold("Up", WALK_HOLD * 1000, repeat=False)
        time.sleep(0.7)
        dist = {sd.n: walked(sd, h0, h1 + 400) for sd in self.sds}
        c.ok("[Uf] to the other game mid-line: then Up held 0.5 s in stand-in 2 walks it "
             "alone (the toons whose line is open stand)",
             dist[2] >= WALK_MIN and dist[1] < 0.5 and dist[3] < 0.5,
             f"walked {dist}; chat gate {self.gate(h0 - 1, h1 + 400)}")
        for sd in (self.a, self.cc):
            c.ok(f"[Uf] to the other game mid-line: stand-in {sd.n}'s line still open after "
                 "the walk, nothing typed into it", open_now(sd)
                 and self.plat.keydowns(sd, h0, h1 + 400) == "",
                 f"its key-downs [{self.plat.keydowns(sd, h0, h1 + 400)}]")
        # back to stand-in 1: the gate is in its line again; Escape closes it
        # and the line mirrored from it, unsent
        t0 = now()
        self.run.focus(self.a)
        time.sleep(0.4)
        st = self.state()
        c.ok("[Uf] to the other game mid-line: the focus back in stand-in 1 puts the gate "
             "back in its line", st["chat"] or st["soft"], f"app {st}; chat gate "
             f"{self.gate(t0, now())}")
        self.kb.tap("Escape")
        time.sleep(0.8)
        t1 = now()
        for sd in (self.a, self.cc):
            recs = sd.records(t0 - 1, t1)
            c.ok(f"[Uf] to the other game mid-line: then Escape closes stand-in {sd.n}'s line "
                 "with its 'hel', unsent", ("closed", "hel") in chat_of(recs)
                 and sent_of(recs) == [] and not open_now(sd), self.evidence(sd, t0, t1))
        self.settled("f", "to the other game mid-line, back, Escape")
        # to a plain window and back mid-line
        plain = self.plat.plain(975, 560, 290, 150)
        try:
            t0 = now()
            self.kb.tap("Return")
            time.sleep(0.25)
            self.kb.text("hel")
            self.focus_title(self.plat.plain_wid(plain))
            time.sleep(0.3)
            self.kb.text("xy")
            back = self.focus_title(self.a.hwnd)
            time.sleep(0.5)
            self.kb.text("lo")
            self.kb.tap("Return")
            time.sleep(0.8)
            t1 = now()
            got = self.plat.plain_typed(plain, t0)
            c.info("[Uf] Enter, hel, the focus to a plain window, xy, back, lo, Enter",
                   f"back {back}; the plain window's characters {got!r}; chat gate "
                   f"{self.gate(t0, t1)}")
            self.judge_all("f", "to a plain window and back mid-line", t0, t1,
                           {n: "hello" for n in (1, 2, 3)})
        finally:
            plain.close()
        self.reset_lines()
        # a background line left open: opened in stand-in 2 by its chat
        # button (the app sees nothing), then the focus back to stand-in 1
        self.focus_title(self.b.hwnd)
        time.sleep(0.4)
        self.click_chat_button(self.b)
        time.sleep(0.4)
        self.run.focus(self.a)
        time.sleep(0.4)
        left_open = open_now(self.b)
        t0, t1 = self.line("hi")
        c.info("[Uf] stand-in 2's line left open (its chat button), then Enter hi Enter in "
               "stand-in 1", f"stand-in 2 open before {left_open}; {self.evidence(self.b, t0, t1)}")
        self.judge("f", "a background line left open, then a mirrored line", self.b, t0, t1,
                   "hi")
        t0, t1 = self.line("yo")
        self.judge("f", "a background line left open, then a second mirrored line", self.b,
                   t0, t1, "yo")
        self.stays_open("f", "a background line left open", self.b)
        self.settled("f", "a background line left open")
        # the wrong-capture healers: two unbound letters with no line open
        # make the gate believe a mouse-opened line (CAPTURE_SOFT)
        for label, keys, keyset in (
                ("Up held past 0.75 s (an arrow is also a chat-edit key)", ("Up",), None),
                ("w held past 0.75 s, every toon on WASD", ("w",), "WASD"),
                ("two bound keys (Up, Left) held together", ("Up", "Left"), None)):
            if keyset:
                for sd in self.sds:
                    self.keyset(sd, keyset)
                self.run.focus(self.a)
            t0 = now()
            self.kb.text("zq")
            time.sleep(0.15)
            st = self.state()
            h0 = now()
            keys = tuple(keys)
            self.kb.hold_keys(list(keys), 1600)
            time.sleep(0.8)
            t1 = now()
            starts, reach, downs = {}, {}, {}
            for sd in self.sds:
                recs = sd.records(h0, t1)
                on = [r["t"] for r in recs if r["k"] == "input" and r["on"]]
                kd = self.plat.first_keydown(sd, h0, t1, keys)
                starts[sd.n] = round(on[0] - h0) if on else None
                reach[sd.n] = round(kd - h0) if kd is not None else None
                downs[sd.n] = self.plat.keydowns(sd, h0, t1)[:120]
            c.info(f"[Uf] the gate after zq with no line open, then {label}",
                   f"before the hold {st}; chat gate {self.gate(t0, t1)}; each toon's first "
                   f"walk input, ms after the press: {starts}; first key-down of a held key: "
                   f"{reach}; key-downs {downs}")
            # on WASD the app sends each toon the game's own key for w (Up),
            # the focused one included once the capture ends: every toon walks
            c.ok(f"[Uf] healer: {label} ends the wrong capture and every toon walks "
                 "within 1 s of the press",
                 all(s is not None and s < 1000 for s in starts.values())
                 and self.state()["fsm"] in ("ROUTE", "GRACE"),
                 f"walk starts {starts}; key reaches {reach}; now {self.state()}")
            if keyset:
                for sd in self.sds:
                    self.keyset(sd, "Default")
            self.recover("f", label)
        t0 = now()
        self.kb.text("zq")
        time.sleep(0.2)
        st = self.state()
        end = time.monotonic() + 18
        while time.monotonic() < end and self.state()["fsm"] not in ("ROUTE", "GRACE"):
            time.sleep(0.5)
        t1 = now()
        c.ok("[Uf] healer: the capture's TTL ends a wrong capture with nothing pressed "
             "(about 15 s)", self.state()["fsm"] in ("ROUTE", "GRACE"),
             f"before {st}; chat gate {self.gate(t0, t1)}; {round((t1 - t0) / 1000, 1)} s")
        self.reset_lines()

    # ── g: speed ─────────────────────────────────────────────────────────
    def part_g(self):
        self.mode("all_toons")
        line = "the quick brown fox 123"
        for fps_ in (15, 60):
            for sd in self.sds:
                sd.send(f"FPS {fps_}")
            time.sleep(0.8)
            t0, t1 = self.line(line, gap=0.04, hold=0.03)
            self.judge_all("g", f"{fps_} frames a second, typed fast (70 ms a key)", t0, t1,
                           {n: line for n in (1, 2, 3)})
            self.held_lines("g", f" at {fps_} frames a second")

    def run_parts(self, parts: str):
        self.mode("all_toons")
        self.by_typing(False)
        for p in "abcdefghi":
            if p not in parts:
                continue
            self.c.log(f"-- U{p}")
            try:
                getattr(self, f"part_{p}")()
            except Exception as e:  # noqa: BLE001
                self.c.ok(f"[U{p}] the part ran to its end", False, f"{type(e).__name__}: {e}")
            finally:
                for k in ("Up", "Left", "Shift_L", "Control_L", "w"):
                    if self.inp.os_down(k):
                        self.kb.key(k, True)
                if p == "d":
                    self.by_typing(False)
                if p == "g":
                    for sd in self.sds:
                        sd.send(f"FPS {self.run.args.fps}")
                self.reset_lines()
        self.mode("focused_only")


# ── the app role's side of case U (both checks) ──────────────────────────────

def print_hotkey(action) -> None:
    """HotkeyWiring's on_action in the app role: each hotkey that fires."""
    print(f"HOTKEY {now():.3f} {action}", flush=True)


def role_chat(svc, wm, session, settings, keymaps, ids: dict, stock: dict):
    """What case U needs of the app role, on either platform. Instruments
    the chat gate (each transition and verdict printed on the stand-ins'
    clock, every call passed on unchanged), gives the app a game-style
    settings.json for chat (chat by typing, the chat chords) read by its
    own parser on every key as the shipped window wires it, and returns
    (status, handle): status() the chat fields for STATUS, handle(cmd,
    rest) True when it answered cmd. ids: the keyset ids by name ("WASD",
    "Default"). CLIENTKEYS wasd|stock gives the game other keys of its own
    (the stand-ins take CONTROLS alongside): set 0 takes them as the app
    imports a game's settings.json, and the second set, "WASD" with the
    stock keys, becomes the arrows (KEYSET name "Arrows") with WASD's."""
    import os
    import sys

    from services.keep_alive import dispatch_keep_alive_cycle
    from utils.settings_keys import CHAT_HANDLING_MODE
    from utils.ttr_settings import parse_ttr_settings, resolve_chat_block_list

    real_apply = svc._fsm_apply_transitions

    def timed_apply(transitions, *a, **kw):
        for tr in transitions:
            print(f"FSM {now():.3f} {tr.old.name}->{tr.new.name} {tr.cause}", flush=True)
        return real_apply(transitions, *a, **kw)

    svc._fsm_apply_transitions = timed_apply
    fsm = svc._chat_fsm
    if fsm is not None:
        real_down = fsm.on_keydown

        def timed_down(key, t, ctx):
            dec = real_down(key, t, ctx)
            print(f"FSMKEY {now():.3f} {key} {dec.kind.name} {fsm.state.name}", flush=True)
            return dec

        fsm.on_keydown = timed_down
        real_up = fsm.on_keyup
        last_ctx: dict = {}

        def timed_up(key, t, ctx):
            print(f"FSMIN {now():.3f} up {key} {t:.4f}", flush=True)
            return real_up(key, t, ctx)

        def ctx_note(ctx):
            # The context the gate classified with, when it changes: case W
            # replays the key stream through the gate offline.
            k = (tuple(sorted(ctx.bound_keys)), bool(ctx.mode_b))
            if last_ctx.get("k") != k:
                last_ctx["k"] = k
                print(f"FSMCTX {now():.3f} {int(k[1])} {' '.join(k[0])}", flush=True)

        def timed_down_ctx(key, t, ctx):
            ctx_note(ctx)
            print(f"FSMIN {now():.3f} down {key} {t:.4f}", flush=True)
            return timed_down(key, t, ctx)

        fsm.on_keydown = timed_down_ctx
        fsm.on_keyup = timed_up
        real_click = fsm.on_click

        def timed_click(t):
            # A click the app handed the gate (TTMT_CHAT_CLICK): case W's
            # replay takes these times when the log has them.
            print(f"FSMIN {now():.3f} click - {t:.4f}", flush=True)
            trs = real_click(t)
            print(f"FSMCLICK {now():.3f} {fsm.state.name}", flush=True)
            return trs

        fsm.on_click = timed_click

    ttr_json = os.path.join(os.environ.get("TTMT_CONFIG_DIR", "."), "ttr-settings.json")

    game = {"controls": dict(stock), "by_typing": False}

    def write_ttr_settings(by_typing: bool):
        game["by_typing"] = by_typing
        with open(ttr_json, "w", encoding="utf-8") as f:
            json.dump({"controls": {**game["controls"], "chat": "enter", "groupChat": "alt-enter",
                                    "automatic-chat-input": by_typing}}, f)

    write_ttr_settings(False)
    ids = dict(ids, Arrows=ids.get("WASD"))
    svc.get_chat_block_list = lambda: resolve_chat_block_list(parse_ttr_settings(ttr_json))
    svc.get_chat_open_chords = lambda: parse_ttr_settings(ttr_json).chat_open_chords
    selfwin: dict = {}

    def status() -> dict:
        return {
            "self": bool(wm.is_multitool_active()),
            "toons": [{"wid": t.window_id, "slot": t.slot, "keyset": t.keyset_id,
                       "click_sync": t.click_sync, "keep_alive": t.keep_alive,
                       "name": t.name, "species": t.species, "dna": t.dna,
                       "laff": t.laff, "max_laff": t.max_laff, "beans": t.beans}
                      for t in session.toons()],
            "chat_mode": settings.get(CHAT_HANDLING_MODE, None),
            "fsm": svc._chat_fsm.state.name if svc._chat_fsm is not None else None,
            "chat_active": bool(svc.global_chat_active),
            "soft": bool(svc._phantom_active),
            # The lines the app believes open, per window (the chat ledger;
            # a tree before it had the mirrored ones only).
            "lines": ({w: how for w, (how, _src) in svc._ledger.snapshot().items()}
                      if getattr(svc, "_ledger", None) is not None else
                      {w: "mirror" for w in getattr(svc, "_bg_chat_open", ())}),
            "chat_enabled": list(svc.get_chat_enabled()[:len(wm.get_window_ids())])
            if svc.get_chat_enabled else None,
            "mode_b": "a" in svc.get_chat_block_list(),
        }

    def handle(cmd, rest) -> bool:
        if cmd == "KEYSET":
            wid, name = rest.split()
            sid = ids.get(name) or next((e["id"] for e in keymaps.get_sets("ttr")
                                         if e["name"] == name), None)
            session.set_keyset(wid, sid)
            print("DONE KEYSET", flush=True)
        elif cmd == "PASSTHRU":
            wid, on = rest.split()
            session.set_passthru(wid, on == "1")
            print("DONE PASSTHRU", flush=True)
        elif cmd == "CHAT":
            wid, on = rest.split()
            session.set_chat(wid, on == "1")
            print("DONE CHAT", flush=True)
        elif cmd == "CLICKSYNC":
            wid, on = rest.split()
            session.set_click_sync(wid, on == "1")
            print("DONE CLICKSYNC", flush=True)
        elif cmd == "INSTANT":
            wid, on = rest.split()
            session.set_instant_action(wid, on == "1")
            print("DONE INSTANT", flush=True)
        elif cmd == "BINDKEY":
            # One key of a keyset, as the keyset editor sets it.
            name, action, key = rest.split()
            sid = ids.get(name) or next((e["id"] for e in keymaps.get_sets("ttr")
                                         if e["name"] == name), None)
            keymaps.update_set_key_by_id("ttr", sid, action, key)
            print("DONE BINDKEY", flush=True)
        elif cmd == "CHATBYTYPING":
            write_ttr_settings(rest.strip() == "1")
            print(f"DONE CHATBYTYPING {'a' in svc.get_chat_block_list()}", flush=True)
        elif cmd == "CLIENTKEYS":
            from standin_common import WASD
            from utils.ttr_settings import apply_ttr_controls_to_set
            own = rest.strip() == "wasd"
            game["controls"] = dict(WASD if own else stock)
            apply_ttr_controls_to_set(keymaps, 0, game["controls"])
            second = ({"forward": "Up", "reverse": "Down", "left": "Left", "right": "Right",
                       "jump": "Control_L"} if own else
                      {"forward": "w", "reverse": "s", "left": "a", "right": "d", "jump": "space"})
            for action, key in second.items():
                keymaps.update_set_key_by_id("ttr", ids["WASD"], action, key)
            write_ttr_settings(game["by_typing"])
            print(f"DONE CLIENTKEYS {json.dumps(keymaps.get_sets('ttr'))}", flush=True)
        elif cmd == "FORGETLINES":
            # The check closed lines itself (reset_lines): the app's record
            # of them is cleared, as a player's Escape there would have.
            led = getattr(svc, "_ledger", None)
            gone = sorted(led.snapshot()) if led is not None else []
            if led is not None:
                led.clear()
                svc._gate_window = None
                if svc._chat_fsm is not None:
                    svc._chat_fsm.force_route(time.monotonic())
            print(f"DONE FORGETLINES {json.dumps(gone)}", flush=True)
        elif cmd == "API":
            # Which per-toon chat controls the session offers.
            print("API " + json.dumps(sorted(n for n in dir(session)
                                             if "chat" in n.lower())), flush=True)
        elif cmd == "SETTING":
            key, value = rest.split(" ", 1)
            settings.set(key, json.loads(value))
            print("DONE SETTING", flush=True)
        elif cmd == "KEEPALIVE":
            n = len(wm.get_window_ids())
            t0 = now()
            fired = dispatch_keep_alive_cycle(rest, list(range(n)), wm, keymaps, svc)
            print(f"KEEPALIVE fired={fired} t={t0}", flush=True)
        elif cmd == "SELFWIN":
            # A window of this process: focused, the app counts itself in
            # front (hotkeys are captured, no game is routed). X11 knows the
            # app's window by the id the main window records at its start.
            w = selfwin.get("w")
            if w is None:
                from PySide6.QtWidgets import QWidget
                w = selfwin["w"] = QWidget()
                w.setWindowTitle("stand-in check: the app's own window")
                w.setGeometry(960, 600, 300, 120)
            if rest == "show":
                w.show()
                w.raise_()
                if sys.platform.startswith("linux"):
                    wid = str(int(w.winId()))
                    settings.set("multitool_window_id", wid)
                    wm.multitool_id = wid
            else:
                w.hide()
            print(f"DONE SELFWIN {int(w.winId())}", flush=True)
        else:
            return False
        return True

    return status, handle
