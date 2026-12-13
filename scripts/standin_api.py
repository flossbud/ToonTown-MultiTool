"""Case A: stand-ins that serve the game's local API, and what the app makes
of it, with nothing leaving the machine. Shared by the stand-in checks:
--only A on X11 (scripts/standin_x11_check.py), --only P on Windows
(scripts/standin_win32_check.py, where A is the keep-alive case).

The stand-in game serves the API itself (scripts/standin_game/game.py,
--api NAME): GET /all.json on the first free port of 1547-1552, on
127.0.0.1, inside the stand-in's own process, so the app's port-to-window
join (utils/ttr_api.py: the process listening on the port, named
TTREngine, then that process's window) runs unchanged. It answers any
token at once and serves made-up names, one made-up DNA string, laff and
beans.

A toon with a name and a DNA goes to the render cache, which downloads its
pictures from the game's rendition server. In the app role the cache is
the check's own (ToonRenders.install_for_tests, its store in the fresh
config folder) and its downloader is RenderStub: it records what was asked
for and answers with a plain grey square, so no picture of the game is
fetched or drawn. The role installs it after the tripwire and before any
app object, whatever the cases, and the case begins by asserting both.

The parts:
  names       two stand-ins named A and B: each window gets its own toon's
              name, laff, beans and species (from the DNA) through the PID
              join, the stand-ins without the API get none, and each port's
              listener is the window's process, as ss shows it
  requests    each stand-in was asked for /all.json with one token (one
              app run) and the app's User-Agent; the render cache asked the
              stub for the DNA, and nothing else left
  reopen      WASD picked on A's window; A closed and opened again (a new
              process; X may give its window the old id): first seen as a
              new toon on Default, once named back on WASD, and B never
              left Default
  rename      a different toon in the same window (NAME on the stand-in's
              stdin) puts that window back on the first keyset; the name
              dropping out (no toon) changes nothing; A's name back brings
              its WASD back
  fifth       a fifth game window that serves the API, beside two game
              windows whose API does not answer: the session reads four
              toons (MAX_TOONS), and every name it shows must be the
              window's own game's. FAILs today: whichever game is past the
              four lends its toon to a window whose API does not answer.
              utils/ttr_api.get_toon_names_by_slot's partial fallback pairs
              the ports the PID join could not place with the windows it
              could not place, in list order, even when both processes are
              known and differ
  approval    (back to four game windows) a game whose API holds each
              request until the player approves (--api-mode approve):
              unnamed and lending nothing while it waits, the app's other
              toons stay shown and the app answers at once; approved while
              a request is held, the name arrives with that answer
  jam         an approved, named toon whose port stops answering (JAM, as
              the game's port locks): its name drops out without changing
              its keyset, nothing is lent, the app answers at once; once
              the port answers again (UNJAM) the name comes back
"""
from __future__ import annotations

import json
import re
import struct
import subprocess
import sys
import threading
import time
import zlib

from standin_common import now

NAME_A, NAME_B, NAME_C, NAME_E = "Stand-in A", "Stand-in B", "Stand-in C", "Stand-in E"
NAME_D = "Stand-in D"
LAFF_A, LAFF_B = (37, 42), (15, 20)
BEANS_A, BEANS_B = 120, 7
API_DNA = "74" + "00" * 32              # as scripts/standin_game/game.py serves it
API_PORTS = range(1547, 1553)


# ── the render seam (the app role) ─────────────────────────────────────────

def _png(size: int = 16, grey: int = 200) -> bytes:
    """A plain grey square, as PNG bytes."""
    def chunk(kind: bytes, data: bytes) -> bytes:
        return (struct.pack(">I", len(data)) + kind + data
                + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF))
    raw = b"".join(b"\x00" + bytes([grey, grey, grey]) * size for _ in range(size))
    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


class RenderStub:
    """The render cache's downloader in the app role: what was asked for, a
    plain square for each."""

    def __init__(self) -> None:
        self.asked: list = []
        self.lock = threading.Lock()
        self.picture = _png()

    def __call__(self, dna: str, pose: str, timeout: float = 10.0, opener=None) -> bytes:
        with self.lock:
            self.asked.append([round(now(), 3), dna, pose])
        return self.picture


RENDERS = RenderStub()


def install_render_stub() -> None:
    """The app's render cache, downloading through RENDERS, in the fresh
    config folder. Before any app object asks for it."""
    import os

    from utils.build_flavor import config_dir
    from utils.render_prefetcher import RenderPrefetcher
    from utils.toon_render_store import ToonRenderStore
    from utils.toon_renders import ToonRenders
    store = ToonRenderStore(os.path.join(config_dir(), "rendition_cache"))
    ToonRenders.install_for_tests(ToonRenders(store, RenderPrefetcher(store, downloader=RENDERS)))


def render_seam_ok() -> bool:
    from utils.toon_renders import ToonRenders
    inst = ToonRenders._instance
    return inst is not None and getattr(inst.prefetcher, "_download", None) is RENDERS


def role_api():
    """status() for the app role's STATUS: the render seam and what the
    cache asked for. The app's own API join lines (ports, windows, the
    processes of each, the in-order guess) go to the role's output as
    "API <t> <line>", each when it changes, as its debug tab shows them."""
    from utils import ttr_api

    def api_line(msg) -> None:
        sys.stdout.write(f"\nAPI {round(now())} {msg}\n")
        sys.stdout.flush()

    ttr_api.set_log_callback(api_line)
    ttr_api.set_debug(True)

    def status() -> dict:
        with RENDERS.lock:
            asked = list(RENDERS.asked)
        return {"renders": {"seam": render_seam_ok(), "asked": asked}}
    return status


# ── the case (the check's process) ─────────────────────────────────────────

def listeners() -> dict:
    """port -> [process name, pid] for the API's ports: what the app's join
    reads, ss -tlnp on Linux, psutil's listening sockets on Windows."""
    if sys.platform == "win32":
        import psutil
        found = {}
        for conn in psutil.net_connections(kind="inet"):
            if conn.status != psutil.CONN_LISTEN or not conn.laddr or conn.pid is None:
                continue
            if conn.laddr.port in API_PORTS:
                try:
                    name = psutil.Process(conn.pid).name()
                except psutil.Error:
                    name = None
                found[conn.laddr.port] = [name, conn.pid]
        return found
    out = subprocess.run(["ss", "-tlnp"], capture_output=True, text=True, timeout=10).stdout
    found = {}
    for line in out.splitlines():
        m = re.search(r":(\d+)\s+\S+\s+users:\(\(\"([^\"]+)\",pid=(\d+)", line)
        if m and int(m.group(1)) in API_PORTS:
            found[int(m.group(1))] = [m.group(2), int(m.group(3))]
    return found


class ApiCases:
    """Case A. `start(n, args, origin)` starts stand-in n with those extra
    arguments and returns it (standin_common.Standin); `keysets` the role's
    keyset ids by name ("Default", "WASD"); `engine` the process name the
    stand-ins run under (TTREngine64.exe on Windows)."""

    ORIGIN_A, ORIGIN_B = (10, 318), (650, 318)

    def __init__(self, c, app, start, keysets: dict, engine: str = "TTREngine") -> None:
        self.c, self.app, self.start, self.keysets = c, app, start, keysets
        self.engine = engine
        self.sds: list = []

    def toon(self, wid, st=None) -> dict:
        st = st or self.app.status()
        return next((t for t in st.get("toons", []) if str(t["wid"]) == str(wid)), {})

    def wait_toon(self, wid, test, limit=25.0) -> dict:
        end = time.monotonic() + limit
        t = {}
        while time.monotonic() < end:
            t = self.toon(wid)
            if t and test(t):
                return t
            time.sleep(0.25)
        return t

    def wait_gone(self, wid, limit=15.0) -> bool:
        end = time.monotonic() + limit
        while time.monotonic() < end:
            if str(wid) not in map(str, self.app.status()["windows"]):
                return True
            time.sleep(0.2)
        return False

    def started(self, n, name, laff, beans, origin, mode="ok"):
        sd = self.start(n, ["--api", name, "--laff", f"{laff[0]}/{laff[1]}",
                            "--beans", str(beans), "--api-mode", mode], origin)
        self.sds.append(sd)
        return sd

    def stop_all(self) -> None:
        for sd in self.sds:
            if sd.p.poll() is None:
                sd.stop()

    @staticmethod
    def shows(t: dict, name, laff, beans) -> bool:
        return (t.get("name") == name and t.get("laff") == laff[0]
                and t.get("max_laff") == laff[1] and t.get("beans") == beans
                and t.get("species") == "dog" and t.get("dna") == API_DNA)

    @staticmethod
    def brief(t: dict) -> dict:
        return {k: t.get(k) for k in ("name", "laff", "max_laff", "beans", "species", "keyset")}

    # ── the parts ────────────────────────────────────────────────────────
    def run(self) -> None:
        c, app = self.c, self.app
        st = app.status()
        base = [str(w) for w in st["windows"]]
        self.base = base
        wire, renders = st.get("tripwire", {}), st.get("renders", {})
        if not c.ok("[A] nothing can leave the machine: the app role's tripwire is in place and "
                    "its render cache downloads through the check's stub",
                    bool(wire.get("in_place") and wire.get("selftest") and renders.get("seam")),
                    f"tripwire {json.dumps(wire)[:200]}; render seam {renders.get('seam')}"):
            return
        t0 = now()
        a = self.started(4, NAME_A, LAFF_A, BEANS_A, self.ORIGIN_A)
        b = self.started(5, NAME_B, LAFF_B, BEANS_B, self.ORIGIN_B)
        ports = [a.api_port, b.api_port]
        held = listeners()
        c.ok(f"[A] each stand-in serves the API on its own port of the game's range, and the "
             f"process listening there is the stand-in that owns the window, named "
             f"{self.engine} (what the app's join reads)",
             None not in ports and ports[0] != ports[1]
             and held.get(a.api_port) == [self.engine, a.pid]
             and held.get(b.api_port) == [self.engine, b.pid],
             f"A port {a.api_port} pid {a.pid}, B port {b.api_port} pid {b.pid}; "
             f"listening {held}")
        ta = self.wait_toon(a.hwnd, lambda t: t.get("name") == NAME_A)
        tb = self.wait_toon(b.hwnd, lambda t: t.get("name") == NAME_B)
        named = round(now() - t0)
        st = app.status()
        ta, tb = self.toon(a.hwnd, st), self.toon(b.hwnd, st)
        c.ok("[A] names: each window shows its own toon: name, laff, beans and species (from "
             "the DNA) through the PID join",
             self.shows(ta, NAME_A, LAFF_A, BEANS_A) and self.shows(tb, NAME_B, LAFF_B, BEANS_B),
             f"A {self.brief(ta)}; B {self.brief(tb)}; both named {named} ms after the starts")
        others = [self.toon(w, st) for w in base]
        c.ok("[A] names: the windows without the API show no name",
             all(t.get("name") is None for t in others),
             f"{[(w, t.get('name')) for w, t in zip(base, others)]}")
        each = [[r for r in sd.records() if r["k"] == "api-get"] for sd in (a, b)]
        gets = each[0] + each[1]
        c.ok("[A] requests: each stand-in was asked for /all.json, with one token for both (one "
             "app run) and the app's User-Agent, and answered",
             all(each) and {r["path"] for r in gets} == {"/all.json"}
             and {r["code"] for r in gets} == {200} and len({r["auth"] for r in gets}) == 1
             and None not in {r["auth"] for r in gets}
             and {r["ua"] for r in gets} == {"ToonTown MultiTool"},
             f"A {len(each[0])}, B {len(each[1])} requests; paths {sorted({r['path'] for r in gets})}; codes "
             f"{sorted({r['code'] for r in gets})}; tokens {sorted({str(r['auth']) for r in gets})}; "
             f"agents {sorted({str(r['ua']) for r in gets})}")
        end = time.monotonic() + 10
        while time.monotonic() < end and not app.status()["renders"]["asked"]:
            time.sleep(0.25)
        st = app.status()
        asked = st["renders"]["asked"]
        c.ok("[A] requests: the render cache asked the check's stub for the toons' DNA (no "
             "picture of the game is fetched)",
             bool(asked) and {x[1] for x in asked} == {API_DNA},
             f"{len(asked)} asked: {sorted({x[2] for x in asked})[:6]} for "
             f"{sorted({x[1][:8] + '…' for x in asked})}")
        self.reopen(a, b)

    def reopen(self, a, b) -> None:
        c, app = self.c, self.app
        wasd, default = self.keysets["WASD"], self.keysets["Default"]
        app.ask(f"KEYSET {a.hwnd} WASD", "DONE KEYSET")
        t = self.wait_toon(a.hwnd, lambda t: t.get("keyset") == wasd, limit=5)
        c.ok("[A] reopen: WASD is picked on A's window", t.get("keyset") == wasd,
             f"A {self.brief(t)}")
        a.stop()
        gone = self.wait_gone(a.hwnd)
        t0 = now()
        a2 = self.started(6, NAME_A, LAFF_A, BEANS_A, self.ORIGIN_A)
        first = self.wait_toon(a2.hwnd, lambda t: True, limit=10)
        t = self.wait_toon(a2.hwnd, lambda t: t.get("name") == NAME_A)
        named = round(now() - t0)
        t = self.wait_toon(a2.hwnd, lambda t: t.get("keyset") == wasd, limit=3)
        tb = self.toon(b.hwnd)
        # The X server may give the new window the closed one's id: the app
        # must not carry anything over by id. Unnamed, it is a new toon.
        fresh = first.get("keyset") == default if first.get("name") is None else True
        c.ok("[A] reopen: A closed (its window left the app's list) and opened again in a new "
             "process: first seen as a new toon on Default, once named it is back on WASD, and "
             "B never left Default",
             gone and a2.pid != a.pid and fresh and t.get("name") == NAME_A
             and t.get("keyset") == wasd and tb.get("keyset") == default,
             f"old window {a.hwnd} (pid {a.pid}) gone {gone}; new {a2.hwnd} (pid {a2.pid}) first "
             f"seen {self.brief(first)}, named after {named} ms: {self.brief(t)}; "
             f"B {self.brief(tb)}")
        self.rename(a2, wasd, default)
        e = self.fifth({**{w: None for w in self.base}, str(a2.hwnd): NAME_A,
                        str(b.hwnd): NAME_B})
        # Back to four game windows: the two without the API, B, and one more.
        for sd in (a2, e):
            sd.stop()
            self.wait_gone(sd.hwnd)
        d = self.approval(b)
        if d is not None:
            self.jam(b, d)

    def watch(self, seconds: float, own: dict, every: float = 0.25) -> dict:
        """STATUS for `seconds`: the slowest answer (ms), each window's names
        as seen in order, and every name shown on a window that is not its
        game's (`own`: window -> its game's toon, None for none)."""
        slowest, names, wrong = 0.0, {}, {}
        t0 = now()
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            a = now()
            st = self.app.status()
            slowest = max(slowest, now() - a)
            for t in st.get("toons", []):
                w, name = str(t["wid"]), t.get("name")
                seq = names.setdefault(w, [])
                if not seq or seq[-1][0] != name:
                    seq.append((name, round(now() - t0)))
                if name is not None and w in own and name != own[w]:
                    wrong.setdefault((w, name), round(now() - t0))
            time.sleep(every)
        return {"slowest": round(slowest), "names": names, "wrong": wrong}

    def first_ask(self, sd, since, limit=20.0):
        end = time.monotonic() + limit
        while time.monotonic() < end:
            r = next((r for r in sd.records(since) if r["k"] == "api-ask"), None)
            if r is not None:
                return r
            time.sleep(0.1)
        return None

    def approval(self, b):
        c = self.c
        own = {**{w: None for w in self.base}, str(b.hwnd): NAME_B}
        t0 = now()
        d = self.started(8, NAME_D, (25, 30), 9, (330, 180), mode="approve")
        own[str(d.hwnd)] = NAME_D
        w = self.watch(12.0, own)
        dn = w["names"].get(str(d.hwnd), [])
        bn = w["names"].get(str(b.hwnd), [])
        asks = [r for r in d.records(t0) if r["k"] == "api-ask"]
        c.ok("[A] approval: while the game waits for the player's approval it shows no name and "
             "lends nothing, B stays shown, and the app answers at once",
             bool(asks) and all(n is None for n, _ in dn) and not w["wrong"]
             and [n for n, _ in bn] == [NAME_B] and w["slowest"] < 1000,
             f"D asked {len(asks)} times in 12 s; D's names {dn}; B's {bn}; wrong {w['wrong']}; "
             f"slowest STATUS {w['slowest']} ms")
        # Approved while a request is held, as a player clicks the prompt. An
        # unapproved port is asked again on the next full scan only (the
        # windows change, or 30 s after the last).
        tw = now()
        ask = self.first_ask(d, tw, limit=45.0)
        if ask is None:
            c.ok("[A] approval: a request arrives to approve", False, "none in 45 s")
            return d
        c.info("[A] approval: the app asked the waiting game again",
               f"{round(ask['t'] - tw)} ms after the watch; {len(asks)} asks in its first 12 s")
        time.sleep(1.5)
        ta = now()
        d.send("APPROVE")
        t = self.wait_toon(d.hwnd, lambda t: t.get("name") == NAME_D, limit=10)
        named = round(now() - ta)
        time.sleep(0.5)
        # Each request is logged once it ends; the one that arrived at the ask
        # began `held` ms before its record (the earlier ones were let go at
        # APPROVE too, to clients long gone).
        first = next((r for r in d.records(ask["t"] - 1) if r["k"] == "api-get"
                      and abs(r["t"] - r["held"] - ask["t"]) < 100), {})
        c.ok("[A] approval: approved while a request is held, that request is answered and the "
             "name arrives with it",
             t.get("name") == NAME_D and first.get("answered") is True and named < 3000,
             f"named {named} ms after APPROVE; the held request: held {first.get('held')} ms, "
             f"answered {first.get('answered')}; D {self.brief(t)}")
        return d

    def jam(self, b, d):
        c = self.c
        own = {**{w: None for w in self.base}, str(b.hwnd): NAME_B, str(d.hwnd): NAME_D}
        before = self.toon(b.hwnd)
        t0 = now()
        b.send("JAM")
        w = self.watch(15.0, own)
        bn = w["names"].get(str(b.hwnd), [])
        dn = w["names"].get(str(d.hwnd), [])
        after = self.toon(b.hwnd)
        asks = [r for r in b.records(t0) if r["k"] == "api-ask"]
        c.ok("[A] jam: B's port stops answering: its name drops out, its keyset stays, nothing "
             "is lent, D stays shown, and the app answers at once",
             bn and bn[-1][0] is None and after.get("keyset") == before.get("keyset")
             and not w["wrong"] and [n for n, _ in dn] == [NAME_D] and w["slowest"] < 1000,
             f"B asked {len(asks)} times, none answered; B's names {bn}; keyset "
             f"{before.get('keyset')} -> {after.get('keyset')}; D's {dn}; wrong {w['wrong']}; "
             f"slowest STATUS {w['slowest']} ms")
        tu = now()
        b.send("UNJAM")
        t = self.wait_toon(b.hwnd, lambda t: t.get("name") == NAME_B, limit=45)
        back = round(now() - tu)
        c.ok("[A] jam: once the port answers again the name comes back, on the same keyset",
             t.get("name") == NAME_B and t.get("keyset") == before.get("keyset"),
             f"back {back} ms after UNJAM: {self.brief(t)}")

    def rename(self, sd, wasd, default) -> None:
        c = self.c
        sd.send(f"NAME {NAME_C}")
        t = self.wait_toon(sd.hwnd, lambda t: t.get("name") == NAME_C)
        t = self.wait_toon(sd.hwnd, lambda t: t.get("keyset") == default, limit=3)
        c.ok("[A] rename: a different toon in the same window puts it back on the first keyset",
             t.get("name") == NAME_C and t.get("keyset") == default, f"{self.brief(t)}")
        sd.send("NAME")
        t = self.wait_toon(sd.hwnd, lambda t: t.get("name") is None)
        out = self.brief(t)
        time.sleep(1.0)
        t = self.toon(sd.hwnd)
        c.ok("[A] rename: the name dropping out (no toon in) shows no name and changes no choice",
             out.get("name") is None and t.get("name") is None and t.get("keyset") == default,
             f"{out}; a second later {self.brief(t)}")
        sd.send(f"NAME {NAME_A}")
        t = self.wait_toon(sd.hwnd, lambda t: t.get("name") == NAME_A)
        t = self.wait_toon(sd.hwnd, lambda t: t.get("keyset") == wasd, limit=3)
        c.ok("[A] rename: A's name back in that window brings its WASD back",
             t.get("name") == NAME_A and t.get("keyset") == wasd, f"{self.brief(t)}")

    def fifth(self, own: dict, watch: float = 40.0) -> None:
        """A fifth game window serving the API: the session reads the toons
        of four (MAX_TOONS; which four follows the window list, here by
        screen cell or launch order). Watched over full scans (every port is
        rescanned when the session's windows change, else at most every
        30 s), every name shown must be the window's own game's. `own`:
        window -> the toon its game serves (None: it serves none)."""
        c, app = self.c, self.app
        t0 = now()
        e = self.started(7, NAME_E, (11, 11), 3, (330, 180))
        own = {**own, str(e.hwnd): NAME_E}
        wrong: dict = {}
        end = time.monotonic() + watch
        while time.monotonic() < end:
            for t in app.status().get("toons", []):
                w, name = str(t["wid"]), t.get("name")
                if name is not None and name != own.get(w):
                    wrong.setdefault((w, name), round(now() - t0))
            time.sleep(0.25)
        st = app.status()
        seated = [str(t["wid"]) for t in st.get("toons", [])]
        out = [w for w in own if w in map(str, st["windows"]) and w not in seated]
        c.info("[A] fifth: the five game windows and the session's four",
               f"windows {st['windows']}; the session's toons "
               f"{[(str(t['wid']), t.get('name')) for t in st.get('toons', [])]}; past the "
               f"four: {[(w, own.get(w)) for w in out]}; E {e.hwnd} (port {e.api_port}) "
               f"asked {len([r for r in e.records() if r['k'] == 'api-get'])} times")
        c.ok("[A] fifth: with five game windows, every name the session shows is the window's "
             "own game's (a game past the four does not lend its toon to a window whose API "
             "does not answer)",
             not wrong, f"watched {watch:.0f} s from E's start; wrong: "
             f"{[f'{w} showed {n!r} from {ms} ms' for (w, n), ms in sorted(wrong.items())]}; "
             f"each window's own: {own}")
        return e
