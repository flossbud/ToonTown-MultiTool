"""Case U of scripts/standin_x11_check.py, the X11 side: keys through XTEST on
the check's own display (the server repeats a held key itself, as for a
real keyboard), and what the stand-ins and the app show of them: the
characters each stand-in's engine typed (its keystroke events), the key
presses the server delivered to its window (its own X connection sees
those; the app's XSendEvent goes to the window's creator only, so it does
not) and the app's sends to it, timed in the app role. The parts are
scripts/standin_chat.py's.
"""
from __future__ import annotations

import time

from standin_chat import TOKEN, ChatCases
from standin_common import now

# The parts with no finding open on X11: --chat-parts' default. Out: a and
# d (findings open on both platforms), e (the Shift+K hotkey's grab takes K
# from a line), f (findings open on both platforms, and the grab's FocusOut
# drops a key sent to the focused toon before it).
SETTLED = "bcghi"


class XTypist:
    """Keys as a keyboard sends them, through XTEST (XInput's connection)."""

    def __init__(self, x):
        self.x = x

    def _raw(self, kc: int, up: bool) -> float:
        x = self.x
        with x.lock:
            t = now()
            x.xtest.fake_input(x.d, x.X.KeyRelease if up else x.X.KeyPress, kc)
            x.d.sync()
        return t

    def key(self, name: str, up: bool) -> float:
        if len(name) == 1 and not name.isalnum():
            kc, _shift = self.keys_for(name)
            return self._raw(kc, up)
        return self.x.key(name, up)

    def tap(self, name: str, hold: float = 0.045) -> float:
        t = self.key(name, False)
        time.sleep(hold)
        self.key(name, True)
        return t

    def keys_for(self, ch: str) -> tuple:
        """(keycode, Shift needed) for a printable character."""
        ks = ord(ch)                     # Latin-1 keysyms are the code points
        kc = self.x.d.keysym_to_keycode(ks)
        if not kc:
            raise ValueError(f"no key types {ch!r}")
        return kc, self.x.d.keycode_to_keysym(kc, 0) != ks

    def text(self, seq: str, hold=0.045, gap=0.07, rollover=False) -> None:
        """Type seq; <Name> taps that key. rollover: each key goes down
        before the last one comes up (lower case only)."""
        parts = TOKEN.split(seq)
        for i, part in enumerate(parts):
            if i % 2:
                self.tap(part, hold)
                time.sleep(gap)
                continue
            if rollover:
                prev = None
                for ch in part:
                    kc, _ = self.keys_for(ch)
                    if kc == prev:
                        self._raw(prev, True)
                        time.sleep(0.02)
                        prev = None
                    self._raw(kc, False)
                    if prev is not None:
                        time.sleep(0.02)
                        self._raw(prev, True)
                    prev = kc
                    time.sleep(gap)
                if prev is not None:
                    self._raw(prev, True)
                continue
            for ch in part:
                kc, shift = self.keys_for(ch)
                if shift:
                    self.key("Shift_L", False)
                    time.sleep(0.02)
                self._raw(kc, False)
                time.sleep(hold)
                self._raw(kc, True)
                if shift:
                    time.sleep(0.02)
                    self.key("Shift_L", True)
                time.sleep(gap)

    def hold_keys(self, names, ms: float, release=True) -> float:
        """Keys pressed in order and held (the server repeats the last one);
        with release, let go in reverse order after ms. Returns the first
        key-down's time."""
        t0 = None
        for name in names:
            t = self.key(name, False)
            t0 = t if t0 is None else t0
        while now() < t0 + ms:
            time.sleep(0.005)
        if release:
            for name in reversed(names):
                self.key(name, True)
        return t0

    def hold_char(self, ch: str, ms: float):
        """Held for ms; the server repeats it. Its repeats are not counted
        here (None): the focused window takes each one, so held_lines counts
        them there."""
        name = ch[1:-1] if TOKEN.fullmatch(ch) else ch
        t0 = self.key(name, False)
        while now() < t0 + ms:
            time.sleep(0.005)
        self.key(name, True)
        return None


class XInp:
    """The input calls ChatCases makes, on XInput."""

    def __init__(self, x):
        self.x = x

    def click(self, px, py) -> float:
        return self.x.click(int(px), int(py))

    def hold(self, name, ms, repeat=False) -> tuple:
        return self.x.tap(name, ms)

    def key(self, name, up) -> float:
        return self.x.key(name, up)

    def os_down(self, name) -> bool:
        return self.x.os_down(name)

    def foreground(self) -> int:
        return self.x.focus_window()


class XChat:
    """The X11 side of ChatCases (see scripts/standin_chat.py)."""

    def __init__(self, run, plain_cls):
        self.run, self.x = run, run.x
        self.kb = XTypist(run.x)
        self.inp = XInp(run.x)
        self.plain_cls = plain_cls
        self.focus_title = run._focus_title

    def plain(self, px, py, w, h):
        """The check's plain window. Openbox gives a window the focus when it
        maps; once the app has seen that (strict routing off), the focus goes
        back to stand-in 1, where the parts start, and settles: a key typed
        while the app is still taking its grab back can be lost (case G)."""
        p = self.plain_cls(self.run.display, px, py, w, h)
        end = time.monotonic() + 3
        while time.monotonic() < end:
            if self.x.has_focus(p.wid) and not self.run.app.status()["strict"]:
                break
            time.sleep(0.1)
        self.run.focus(self.run.sds[0])
        time.sleep(0.4)
        return p

    @staticmethod
    def plain_wid(plain) -> int:
        return plain.wid

    @staticmethod
    def plain_typed(plain, t0) -> str:
        """The key presses the plain window got (it has no text of its own)."""
        return "".join(e["ks"] if e["ks"] and len(e["ks"]) == 1 else f"<{e['ks']}>"
                       for e in plain.since(t0) if e["e"] == "KeyPress")

    def screen_point(self, sd, cx, cy) -> tuple:
        left, top, _w, _h = self.x.origin(sd.hwnd)
        return left + cx, top + cy

    def title_point(self, wid) -> tuple:
        return self.x.title_point(wid)

    def has_focus(self, wid) -> bool:
        return self.x.has_focus(wid)

    def focus_name(self) -> str:
        return hex(self.x.focus_window())

    @staticmethod
    def typed(sd, recs) -> str:
        return "typed " + repr("".join(r["c"] for r in recs if r["k"] == "char"))

    def _sends(self, sd, t0, t1) -> list:
        return [s for s in self.run.app.sends_since(t0)
                if s[1] == sd.hwnd and s[0] <= t1]

    def keydowns(self, sd, t0, t1) -> str:
        """The window's key presses: the server's (native) bare, the app's
        sends marked with *."""
        rows = [(r["t"], str(r["ks"])) for r in sd.records(t0, t1)
                if r["k"] == "xev" and r.get("e") == "KeyPress"]
        rows += [(s[0], f"{s[3]}*") for s in self._sends(sd, t0, t1) if s[2] == "down"]
        return " ".join(k for _t, k in sorted(rows))

    def num_lock(self, on) -> None:
        """Num Lock to on (a tap of the key when it is not so): without it
        the numpad keys are KP_End, KP_Down and so on, not digits."""
        x = self.x
        with x.lock:
            mask = x.root.query_pointer().mask
        if bool(mask & x.X.Mod2Mask) != bool(on):
            self.kb.tap("Num_Lock")
            time.sleep(0.3)

    def post_escape(self, sd) -> None:
        """Escape sent to sd's window as the app sends a key (XSendEvent)."""
        from Xlib import X
        from Xlib.protocol import event
        x = self.x
        with x.lock:
            kc = x.d.keysym_to_keycode(x.XK.string_to_keysym("Escape"))
            win = x.d.create_resource_object("window", sd.hwnd)
            for cls in (event.KeyPress, event.KeyRelease):
                ev = cls(time=X.CurrentTime, root=x.root, window=win, same_screen=1,
                         child=X.NONE, root_x=0, root_y=0, event_x=0, event_y=0,
                         state=0, detail=kc)
                win.send_event(ev, propagate=True)
            x.d.sync()

    def first_keydown(self, sd, t0, t1, keys):
        """When the first press of one of keys reached sd's window, natively
        or sent by the app."""
        keys = set(keys)
        ts = [r["t"] for r in sd.records(t0, t1)
              if r["k"] == "xev" and r.get("e") == "KeyPress" and r.get("ks") in keys]
        ts += [s[0] for s in self._sends(sd, t0, t1) if s[2] == "down" and s[3] in keys]
        return min(ts) if ts else None

    def key_events(self, sd, t0, t1, key) -> list:
        """sd's presses and releases of key in order, "down"/"up": the
        server's (native) bare, the app's sends marked with *."""
        rows = [(r["t"], "down" if r["e"] == "KeyPress" else "up")
                for r in sd.records(t0, t1) if r["k"] == "xev"
                and r.get("e") in ("KeyPress", "KeyRelease") and r.get("ks") == key]
        rows += [(s[0], f"{s[2]}*") for s in self._sends(sd, t0, t1)
                 if s[3] == key and s[2] in ("down", "up")]
        return [e for _t, e in sorted(rows)]

    @staticmethod
    def focused_downs(sd, t0, t1, key) -> tuple:
        """sd's native presses of key. X11 has no repeat count: the server
        queues each repeat as its own release and press."""
        n = len([r for r in sd.records(t0, t1)
                 if r["k"] == "xev" and r.get("e") == "KeyPress" and r.get("ks") == key])
        return n, "none on X11"


def chat_cases(run, sds, plain_cls) -> ChatCases:
    return ChatCases(run, sds, XChat(run, plain_cls))
