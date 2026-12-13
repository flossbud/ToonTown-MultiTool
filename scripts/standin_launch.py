"""Case L: a stand-in launched through the app's own launcher, with nothing
leaving the machine. Shared by the stand-in checks (X11 first; see
scripts/standin_x11_check.py).

Nothing in the app's code changes and no setting, variable or flag of the
app reads a login address. The check builds the launcher's objects in the
app role, its own process, and there:
  - a tripwire is installed before any app object: a connect, a send or a
    name lookup for an address that is not loopback is refused and recorded,
    and the check FAILs naming the host. At install it checks that it is in
    place and refuses a lookup of a documentation address (192.0.2.1),
    which never reaches the network either way;
  - the login worker's address is rebound to a stub login server on
    127.0.0.1 that the check runs (LoginStub), the patcher's manifest to an
    empty one and its mirror lookup to one that refuses, so no file is ever
    fetched. Before the first worker starts, the address the worker will
    read (its function's globals) must be loopback and the manifest the
    patcher will call must be the stub, or nothing launches. The role
    prints both as its stamp ("LAUNCH SEAM ...");
  - passwords live in an in-memory keyring with the check's fresh config
    folder, and the account is added through the app's own credentials
    store;
  - the engine is a folder the check makes and approves as a custom
    install. Its TTREngine is a script that execs the stand-in game in the
    copy of Python named TTREngine: one process, the one the launcher
    starts and registers, owning the window. It contacts nothing.

The stub knows only the made-up accounts the check gives it and answers
in the shape the app's login parser reads: success "true" with gameserver
and cookie, "false" with a banner, "delayed" with a queueToken, place and
wait. No branding. The tab sits in a window that owns the toon look's
popup host, as the Launchpad hosts it, so a failure or a question is the
product's popup card.

The parts, one account each:
  signs in   the card goes logging in, launching, loading, running (by its
             window, not the timeout); the stand-in got the cookie and game
             server the stub issued; the launched process is the window's;
             the card shows the toon that game serves (the stand-in's local
             API, --api-from: each launch serves its account's toon), and
             still does once the game is closed
  wrong password  the stub refuses it: the card fails with the server's
             words, the account is kept as a refused sign-in ("Fix login"),
             the login-failed popup card is up and its key answers it, and
             no engine starts
  queued     the stub queues the login once: the card shows the place and
             the wait, the worker asks again with its queueToken about 10 s
             later and is let in, and the game runs as above
  two-factor the stub asks for a code: the ToonGuard card asks the player;
             cancelled there, the card is idle and nothing is sent; then
             the code, typed with real keys the moment the card is seen
             (while it flies in, as a tool that types it would), goes out
             with the stub's token and the game runs
  party      four accounts: the cards dragged into a new order, picked in
             another, Play. They sign in in card order 650 ms apart, each
             game runs with its own cookie, the windows join the app's list
             in card order, Arrange (started as the Launchpad starts it)
             tiles them in that order, and each card whose game is among
             the session's four toons (MAX_TOONS) shows its own toon
and through all of it the tripwire never fires.
"""
from __future__ import annotations

import ipaddress
import json
import os
import secrets
import shlex
import socket
import sys
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from standin_common import now

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOGIN_URL_ENV = "TTMT_STANDIN_LOGIN_URL"
GAMESERVER = "127.0.0.1:9"           # handed to the engine; nothing connects to it
DOC_ADDRESS = "192.0.2.1"            # RFC 5737, for the tripwire's own test
LOOPBACK_NAMES = {"localhost", "localhost.localdomain", "ip6-localhost", "ip6-loopback"}
ENGINE_APPROVAL_KEY = "ttr_engine_dir_approved_custom_dir"   # services.ttr_launcher's
ENGINE_DIR_KEY = "ttr_engine_dir"
ENGINE = "TTREngine64.exe" if sys.platform == "win32" else "TTREngine"   # the launcher's


def is_loopback(host) -> bool:
    if host is None:
        return True                      # getaddrinfo(None, ...): this host
    if isinstance(host, bytes):
        host = host.decode("ascii", "replace")
    h = str(host).strip().strip("[]").lower()
    if h in LOOPBACK_NAMES:
        return True
    try:
        return ipaddress.ip_address(h.split("%", 1)[0]).is_loopback
    except ValueError:
        return False


# ── the tripwire (the app role, before any app object) ────────────────────

class Tripwire:
    def __init__(self) -> None:
        self.fired: list = []
        self.tested: list = []
        self.armed = False
        self.selftest = False
        self._testing = False
        self._lock = threading.Lock()
        self._wrappers: dict = {}

    @staticmethod
    def _where() -> str:
        """The innermost frame of the app's own code (the repository), else
        the innermost one outside this module and socket.py."""
        frames = [fr for fr in reversed(traceback.extract_stack()[:-3])
                  if os.path.basename(fr.filename) not in ("standin_launch.py", "socket.py")]
        mine = [fr for fr in frames if os.path.abspath(fr.filename).startswith(ROOT + os.sep)
                and "site-packages" not in fr.filename]
        fr = (mine or frames or [None])[0]
        if fr is None:
            return "?"
        return f"{os.path.relpath(fr.filename, ROOT) if mine else os.path.basename(fr.filename)}" \
               f":{fr.lineno}"

    def refuse(self, op, host, port, error=ConnectionRefusedError):
        rec = {"t": round(now(), 3), "op": op, "host": str(host), "port": port,
               "where": self._where()}
        with self._lock:
            (self.tested if self._testing else self.fired).append(rec)
        if not self._testing:
            say(f"TRIPWIRE {op} {host}:{port} from {rec['where']}")
        raise error(f"stand-in check tripwire: {op} {host}:{port} refused")

    def install(self) -> None:
        if self.armed:
            return
        wire = self
        real = {"connect": socket.socket.connect, "connect_ex": socket.socket.connect_ex,
                "sendto": socket.socket.sendto, "getaddrinfo": socket.getaddrinfo}

        def inet(sock, address) -> bool:
            return (sock.family in (socket.AF_INET, socket.AF_INET6)
                    and isinstance(address, tuple) and len(address) >= 2)

        def connect(sock, address):
            if inet(sock, address) and not is_loopback(address[0]):
                wire.refuse("connect", address[0], address[1])
            return real["connect"](sock, address)

        def connect_ex(sock, address):
            if inet(sock, address) and not is_loopback(address[0]):
                wire.refuse("connect", address[0], address[1])
            return real["connect_ex"](sock, address)

        def sendto(sock, data, *rest):
            address = rest[-1] if rest else None
            if inet(sock, address) and not is_loopback(address[0]):
                wire.refuse("sendto", address[0], address[1])
            return real["sendto"](sock, data, *rest)

        def getaddrinfo(host, port, *a, **k):
            if not is_loopback(host):
                wire.refuse("lookup", host, port, socket.gaierror)
            return real["getaddrinfo"](host, port, *a, **k)

        socket.socket.connect = connect
        socket.socket.connect_ex = connect_ex
        socket.socket.sendto = sendto
        socket.getaddrinfo = getaddrinfo     # socket.create_connection looks it up per call
        self._wrappers = {"connect": connect, "connect_ex": connect_ex, "sendto": sendto,
                          "getaddrinfo": getaddrinfo}
        self.armed = True
        self.selftest = self._self_test()

    def in_place(self) -> bool:
        return (self.armed and socket.socket.connect is self._wrappers["connect"]
                and socket.socket.connect_ex is self._wrappers["connect_ex"]
                and socket.socket.sendto is self._wrappers["sendto"]
                and socket.getaddrinfo is self._wrappers["getaddrinfo"])

    def _self_test(self) -> bool:
        """In place, and a lookup of a documentation address is refused (a
        numeric address: no name server is asked whatever happens). The
        connect is tried only once the wrappers are known to be in place, so
        it is refused before the real connect is reached."""
        if not self.in_place():
            return False
        self._testing = True
        refused = 0
        try:
            try:
                socket.getaddrinfo(DOC_ADDRESS, 9)
            except socket.gaierror as e:
                refused += "tripwire" in str(e)
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            try:
                s.connect((DOC_ADDRESS, 9))
            except ConnectionRefusedError as e:
                refused += "tripwire" in str(e)
            finally:
                s.close()
        finally:
            self._testing = False
        return refused == 2 and len(self.tested) == 2

    def status(self) -> dict:
        return {"armed": self.armed, "in_place": self.in_place(), "selftest": self.selftest,
                "fired": list(self.fired)}


TRIPWIRE = Tripwire()


# ── the login stub (the check's process) ───────────────────────────────────

BANNER_WRONG = "That username or password is wrong."
BANNER_2FA = "Enter the code your authenticator shows."
BANNER_BAD_CODE = "That code is wrong."
QUEUE_POSITION, QUEUE_ETA = 3, 20


class LoginStub:
    """The login API's stand-in on 127.0.0.1, for made-up accounts only.
    `accounts`: username -> password. `toons`: username -> the toon its game
    serves; each cookie issued is written to `toon_file` with that name (the
    stand-in's --api-from). `queued`: username -> how many answers
    a login of it waits in the queue ("delayed", with a queueToken) before
    it is let in; the worker polls with that token. `codes`: username -> the
    two-factor code it needs ("partial", with a responseToken; the worker
    answers with appToken and authToken)."""

    def __init__(self, accounts: dict, queued: dict | None = None,
                 codes: dict | None = None, toons: dict | None = None,
                 toon_file: str | None = None) -> None:
        self.accounts = dict(accounts)
        self.queued = dict(queued or {})
        self.codes = dict(codes or {})
        self.toons = dict(toons or {})            # username -> the toon its game shows
        self.toon_file = toon_file                # cookie -> toon name, for --api-from
        self.cookie_toons: dict = {}
        self.tokens: dict = {}                # queueToken -> [username, answers left]
        self.auth: dict = {}                  # responseToken -> username
        self.requests: list = []
        self.issued: list = []
        self._lock = threading.Lock()
        stub = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(n).decode("utf-8", "replace")
                form = {k: v[0] for k, v in parse_qs(body, keep_blank_values=True).items()}
                data = json.dumps(stub.answer(urlparse(self.path), form)).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                stub.requests.append({"t": round(now(), 3), "path": self.path, "method": "GET"})
                self.send_error(404)

            def log_message(self, *_a):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    @property
    def url(self) -> str:
        host, port = self.server.server_address[:2]
        return f"http://{host}:{port}/api/login?format=json"

    def _let_in(self, user: str) -> dict:
        cookie = secrets.token_hex(16)
        self.issued.append({"username": user, "gameserver": GAMESERVER, "cookie": cookie})
        if self.toon_file and user in self.toons:
            self.cookie_toons[cookie] = self.toons[user]
            tmp = self.toon_file + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.cookie_toons, f)
            os.replace(tmp, self.toon_file)       # before the answer: the game reads it at start
        return {"success": "true", "gameserver": GAMESERVER, "cookie": cookie}

    def answer(self, path, form: dict) -> dict:
        with self._lock:
            user = form.get("username")
            rec = {"t": round(now(), 3), "path": path.path, "query": path.query,
                   "fields": sorted(form), "username": user}
            if path.path != "/api/login":
                ans = {"success": "false", "banner": "Not found."}
            elif "appToken" in form or "authToken" in form:
                who = self.auth.pop(form.get("authToken", ""), None)
                rec["username"] = who
                rec["code_matched"] = bool(who) and form.get("appToken") == self.codes.get(who)
                rec["code"] = [form.get("appToken"), self.codes.get(who)]   # made up: shown
                ans = self._let_in(who) if rec["code_matched"] else {
                    "success": "false", "banner": BANNER_BAD_CODE}
            elif "queueToken" in form:
                entry = self.tokens.get(form["queueToken"])
                rec["username"] = entry[0] if entry else None
                if entry is None:
                    ans = {"success": "false", "banner": "Unknown place in the queue."}
                else:
                    entry[1] -= 1
                    ans = self._let_in(entry[0]) if entry[1] <= 0 else {
                        "success": "delayed", "queueToken": form["queueToken"],
                        "position": max(1, QUEUE_POSITION - 1), "eta": QUEUE_ETA // 2}
            elif user is not None:
                rec["password_matched"] = self.accounts.get(user) == form.get("password")
                if not rec["password_matched"]:
                    ans = {"success": "false", "banner": BANNER_WRONG}
                elif user in self.codes:
                    token = secrets.token_hex(12)
                    self.auth[token] = user
                    ans = {"success": "partial", "banner": BANNER_2FA, "responseToken": token}
                elif self.queued.get(user):
                    token = secrets.token_hex(12)
                    self.tokens[token] = [user, self.queued[user]]
                    ans = {"success": "delayed", "queueToken": token,
                           "position": QUEUE_POSITION, "eta": QUEUE_ETA}
                else:
                    ans = self._let_in(user)
            else:
                ans = {"success": "false", "banner": "Unknown request."}
            rec["answer"] = ans["success"]
            self.requests.append(rec)
            return ans

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()


def launch_fixture(toon_file: str | None = None) -> tuple:
    """The stub and the accounts the app stores, by role: "ok" signs in,
    "wrong" is stored with a password the stub does not know, "queued"
    waits in the queue once, "twofa" needs a code (the stub's codes[user]),
    "p1".."p4" are a party that signs in at once. Each account's game
    serves a toon of its own (written to `toon_file`, see LoginStub).
    Made-up names, random passwords and code."""
    party = [f"standin-p{i}" for i in range(1, 5)]
    known = {name: secrets.token_hex(8)
             for name in ["standin-one", "standin-two", "standin-three", "standin-four", *party]}
    code = "".join(str(secrets.randbelow(10)) for _ in range(6))
    toons = {"standin-one": "Stand-in One", "standin-three": "Stand-in Three",
             "standin-four": "Stand-in Four",
             **{name: f"Stand-in P{i}" for i, name in enumerate(party, start=1)}}
    stub = LoginStub(known, queued={"standin-three": 1}, codes={"standin-four": code},
                     toons=toons, toon_file=toon_file)
    accounts = {"ok": ("standin-one", known["standin-one"]),
                "wrong": ("standin-two", secrets.token_hex(8)),
                "queued": ("standin-three", known["standin-three"]),
                "twofa": ("standin-four", known["standin-four"])}
    accounts.update({f"p{i}": (name, known[name]) for i, name in enumerate(party, start=1)})
    return stub, accounts


# ── the engine stub (the check's process) ──────────────────────────────────

def write_engine(folder: str, engine_copy: str, game_py: str, env: dict, args: list) -> str:
    """The engine folder the launcher starts: TTREngine, a script that execs
    the stand-in game in the copy of Python named TTREngine, so the process
    the launcher starts and registers is the stand-in's. Each launch logs as
    stand-in "L<pid>" (standin-L<pid>.jsonl). Returns its path. On Windows
    see write_engine_win (engine_copy and env are not used there)."""
    if sys.platform == "win32":
        return write_engine_win(folder, game_py, args)
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, "TTREngine")
    q = shlex.quote
    lines = ["#!/bin/sh",
             "# The stand-in check's engine: the stand-in game, started as the launcher",
             "# starts the game. It contacts nothing."]
    lines += [f"export {k}={q(v)}" for k, v in env.items()]
    lines.append("exec " + " ".join(q(a) for a in [engine_copy, game_py, *args])
                 + ' --id "L$$" </dev/null')
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    os.chmod(path, 0o755)
    return path


ENGINE_STARTER = '''"""The stand-in check's engine: TTREngine64._pth beside this Python copy
names this folder and ends in "import site", which imports this file. In
the copy (and only there) it sets the render variables standin-engine.json
carries (the launcher hands the game a reduced environment), adds the site
folders it lists (a ._pth copy gets only the folders listed, none of the
install's site folders), runs the stand-in game it names, then ends the
process: the game is never handed the interactive prompt. It contacts
nothing."""
import os
import sys


def _standin():
    import importlib.util
    import json
    import site
    here = os.path.dirname(os.path.abspath(sys.executable))
    with open(os.path.join(here, "standin-engine.json"), encoding="utf-8") as f:
        cfg = json.load(f)
    os.environ.update(cfg["env"])
    for folder in cfg["sites"]:
        site.addsitedir(folder)
    sys.argv = [cfg["game"]]
    spec = importlib.util.spec_from_file_location("standin_game_engine", cfg["game"])
    game = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(game)
    return game.main(cfg["args"] + ["--id", "L%d" % os.getpid()])


if os.path.basename(sys.executable).lower() == "ttrengine64.exe":
    try:
        _code = _standin()
    except BaseException:
        import traceback
        traceback.print_exc()
        _code = 3
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(int(_code or 0))
'''


def write_engine_win(folder: str, game_py: str, args: list) -> str:
    """Windows: the launcher starts TTREngine64.exe in the engine folder with
    no arguments and a reduced environment (no PYTHONHOME, no PYTHONPATH).
    So the folder holds a copy of the base Python named TTREngine64.exe with
    the DLLs it loads, a TTREngine64._pth (the copy's whole import path:
    this folder first, then the standard library, then "import site"),
    sitecustomize.py (ENGINE_STARTER, which "import site" runs) and
    standin-engine.json (the game, its arguments, the site folders the
    stand-in's own --as-engine copy sees: the base interpreter's, the
    user's own among them, and this interpreter's; and this machine's
    software-renderer settings, GALLIUM_ and the like, which the
    launcher's reduced environment drops). The process the
    launcher starts and registers is then the stand-in's. Each launch logs
    as stand-in "L<pid>". Returns the path of TTREngine64.exe."""
    import glob
    import shutil
    import subprocess
    os.makedirs(folder, exist_ok=True)
    base_exe = getattr(sys, "_base_executable", None) or sys.executable
    src = os.path.dirname(os.path.abspath(base_exe))
    exe = os.path.join(folder, ENGINE)
    shutil.copy2(base_exe, exe)
    for f in os.listdir(src):
        low = f.lower()
        if low.endswith(".dll") and (low.startswith("python") or low.startswith("vcruntime")):
            shutil.copy2(os.path.join(src, f), os.path.join(folder, f))
    env = dict(os.environ, PYTHONHOME=sys.base_prefix)
    env.pop("PYTHONPATH", None)
    out = subprocess.run([base_exe, "-c", "import json, sys; print(json.dumps(sys.path))"],
                         env=env, capture_output=True, text=True, timeout=60,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
    base_path = json.loads(out.strip().splitlines()[-1]) if out.strip() else []
    sites = [p for p in [*sys.path, *base_path]
             if p and os.path.basename(p).lower() == "site-packages" and os.path.isdir(p)]
    lines = [folder, *glob.glob(os.path.join(sys.base_prefix, "python3*.zip")),
             os.path.join(sys.base_prefix, "DLLs"), os.path.join(sys.base_prefix, "Lib"),
             "import site"]
    with open(os.path.join(folder, "TTREngine64._pth"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    with open(os.path.join(folder, "sitecustomize.py"), "w", encoding="utf-8") as f:
        f.write(ENGINE_STARTER)
    with open(os.path.join(folder, "standin-engine.json"), "w", encoding="utf-8") as f:
        render = {k: v for k, v in os.environ.items()
                  if k.upper().startswith(("GALLIUM_", "MESA_", "LIBGL_", "LP_"))}
        json.dump({"game": os.path.abspath(game_py), "args": list(args),
                   "sites": list(dict.fromkeys(sites)), "env": render}, f)
    return exe


# ── the app role's side ────────────────────────────────────────────────────

HOST_AT, HOST_SIZE = (760, 330), (600, 400)


def say(text: str) -> None:
    """One line of the role's answer in one write, on a line of its own:
    the app's threads print too, and print() writes its text and its newline
    apart."""
    sys.stdout.write("\n" + text + "\n")
    sys.stdout.flush()


def _empty_manifest() -> dict:
    return {}


def _no_mirror() -> str:
    raise RuntimeError("stand-in check: no patch mirror")


def rebind_login(url: str) -> None:
    import services.ttr_login_service as login
    import services.ttr_patcher as patcher
    login.API_URL = url
    patcher.fetch_manifest = _empty_manifest
    patcher.resolve_mirror = _no_mirror


def seam_state() -> dict:
    """What the launch tab's own worker and patcher will read."""
    from tabs.launch_tab import TTRLoginWorker, TTRPatcher
    url = TTRLoginWorker.login.__globals__.get("API_URL", "")
    p = urlparse(url)
    g = TTRPatcher.verify_and_patch.__globals__
    return {"url": url,
            "loopback": p.scheme == "http" and p.hostname is not None and is_loopback(p.hostname),
            "manifest_stub": g.get("fetch_manifest") is _empty_manifest,
            "mirror_stub": g.get("resolve_mirror") is _no_mirror}


def seam_ok(seam: dict) -> bool:
    return bool(seam["loopback"] and seam["manifest_stub"] and seam["mirror_stub"]
                and TRIPWIRE.in_place())


def install_memory_keyring():
    import keyring
    from keyring.backend import KeyringBackend

    class _Memory(KeyringBackend):
        priority = 999

        def __init__(self):
            self.store = {}

        def get_password(self, service, username):
            return self.store.get((service, username))

        def set_password(self, service, username, password):
            self.store[(service, username)] = password

        def delete_password(self, service, username):
            self.store.pop((service, username), None)

    backend = _Memory()
    keyring.set_keyring(backend)
    return backend


def role_launcher(wm, settings, session=None):
    """The launcher in the app role, when the check passes a stub's address.
    Returns (status, command): status() is merged into STATUS, command(cmd,
    rest) handles ACCOUNT, ENGINE, TAB, LAUNCH, QUITGAME, ANSWER, ORDER, PICK,
    ARRANGE and PLAY, and returns whether it did. With `session`, the tab
    gets the toons the session reads from the games (its capture sink), as
    the Launchpad wires it."""
    url = os.environ.get(LOGIN_URL_ENV, "")
    if not url:
        return (lambda: {"tripwire": TRIPWIRE.status()}), (lambda _c, _r: False)
    rebind_login(url)
    seam = seam_state()
    say(f"LAUNCH SEAM url={seam['url']} loopback={seam['loopback']} "
        f"manifest_stub={seam['manifest_stub']} mirror_stub={seam['mirror_stub']} "
        f"tripwire={TRIPWIRE.status()['in_place']} selftest={TRIPWIRE.selftest}")
    install_memory_keyring()
    st = {"tab": None, "win": None, "events": [], "refused": None, "arranger": None}

    def event(kind, **kw):
        st["events"].append({"t": round(now(), 3), "k": kind, **kw})

    def guard(what) -> bool:
        s = seam_state()
        if seam_ok(s):
            return True
        st["refused"] = f"{what}: {s}"
        say(f"LAUNCH REFUSED {what}: {json.dumps(s)}")
        return False

    def build_tab():
        """The launch tab in a window that owns the toon look's popup host,
        as the Launchpad hosts it: failures and questions are its cards."""
        from PySide6.QtWidgets import QVBoxLayout, QWidget
        from tabs.launch_tab import LaunchTab
        from utils.toonkit import PopupHost
        from utils.widgets.launchpad import popups  # noqa: F401  (registers the popups)
        win = QWidget()
        win.setWindowTitle("Stand-in check: the launch tab")
        tab = LaunchTab(settings_manager=settings, window_manager=wm, toon_look=True)
        QVBoxLayout(win).addWidget(tab)
        win.toon_popup_host = PopupHost(win)
        win.resize(*HOST_SIZE)
        win.move(*HOST_AT)
        win.show()
        real_update, real_log = tab._update_status, tab.log

        def update(game, account_id, state, message, raw=None):
            event("card", account=account_id, state=str(state), message=message or "")
            say(f"CARD {now():.3f} {account_id} {state} {message!r}")
            return real_update(game, account_id, state, message, raw)

        def log(msg, level=None):
            event("log", text=str(msg))
            return real_log(msg, level)

        tab._update_status, tab.log = update, log

        def surface(_game, _account_id):
            win.show()                  # as the Launchpad's show_for brings its window up
            win.raise_()
            win.activateWindow()

        tab.set_dialog_surface_provider(surface)
        if session is not None:
            session.set_toon_capture_sink(tab.capture_toon)   # as the Launchpad wires it
        st["win"] = win
        return tab

    def popup_state():
        from PySide6.QtWidgets import QApplication
        host = getattr(st["win"], "toon_popup_host", None)
        card = host.current() if host is not None else None
        if card is None:
            return None
        focus = QApplication.focusWidget()
        return {"title": card.title(), "body": card.body_text(),
                "keys": [[k.text, k.value] for k in card._specs],
                "focus": (focus.accessibleName() or type(focus).__name__) if focus else None,
                "flying": bool(host.picture.isVisible())}     # its picture: not landed

    def arrange_state():
        a = st["arranger"]
        if a is None:
            return None
        core = a.core()
        wins = {}
        try:
            items = list(core.wins.items()) if core is not None else []
        except RuntimeError:                 # the arranger's thread changed it meanwhile
            items = []
        for wid, info in items:
            wins[str(wid)] = {"expected": list(info.expected) if info.expected else None,
                              "refused": info.refused, "pending": info.pending is not None,
                              "floating": info.floating}
        return {"available": a.available(), "enabled": a.enabled(),
                "launch_order": wm.launch_order(),
                "screens": [[sc.id, list(sc.area)] for sc in a.screens()], "wins": wins}

    def status() -> dict:
        tab = st["tab"]
        cards = {}
        if tab is not None:
            creds = tab.cred_manager
            for aid, slot in tab._slots.get("ttr", {}).items():
                proc = getattr(slot.launcher, "_game_process", None) if slot.launcher else None
                entry = tab.grandstand.entry_for("ttr", aid)
                cards[aid] = {"state": str(slot.state), "message": slot.message,
                              "running": bool(slot.launcher and slot.launcher.is_running()),
                              "pid": getattr(proc, "pid", None),
                              "toon": getattr(entry, "toon_name", None),
                              "species": getattr(entry, "species", None),
                              "login_failed": bool(creds.is_login_failed(aid)),
                              "login_failed_reason": creds.login_failed_reason(aid)}
        return {"tripwire": TRIPWIRE.status(),
                "launch": {"seam": seam_state(), "refused": st["refused"],
                           "tab": tab is not None,
                           "host_wid": int(st["win"].winId()) if st["win"] is not None else None,
                           "probe_pending": bool(tab and tab.cred_manager.keyring_probe_pending),
                           "cards": cards, "popup": popup_state(), "events": st["events"],
                           "card_order": tab.grandstand.card_order("ttr") if tab else [],
                           "arrange": arrange_state()}}

    def command(cmd, rest) -> bool:
        if cmd == "ACCOUNT":
            from utils.credentials_manager import CredentialsManager
            user, password = rest.split(" ", 1)
            creds = CredentialsManager()
            probed = creds.run_probe(timeout=5.0)
            added = creds.add_account(username=user, password=password, game="ttr")
            aid = next((a.id for a in creds.get_accounts_metadata("ttr") if a.username == user), "")
            say(f"DONE ACCOUNT {aid} probed={probed} added={added}")
        elif cmd == "ENGINE":
            settings.set(ENGINE_DIR_KEY, rest)
            settings.set(ENGINE_APPROVAL_KEY, os.path.realpath(rest))
            say("DONE ENGINE")
        elif cmd == "TAB":
            if guard("tab"):
                st["tab"] = build_tab()
            say(f"DONE TAB {st['tab'] is not None}")
        elif cmd == "LAUNCH":
            ok = st["tab"] is not None and guard("launch")
            if ok:
                event("launch", account=rest)
                st["tab"].launch_account("ttr", rest)
            say(f"DONE LAUNCH {ok}")
        elif cmd == "QUITGAME":
            slot = st["tab"]._slots["ttr"].get(rest) if st["tab"] is not None else None
            killed = bool(slot and slot.launcher and slot.launcher.is_running())
            if killed:
                slot.launcher.kill()
            say(f"DONE QUITGAME {killed}")
        elif cmd == "ORDER":
            # As a drag on the shelf ends: the owner stores the new card order.
            tab = st["tab"]
            ok = bool(tab is not None and tab.reorder_accounts("ttr", rest.split()))
            say(f"DONE ORDER {ok} {' '.join(tab.grandstand.card_order('ttr') if tab else [])}")
        elif cmd == "PICK":
            view = st["tab"].grandstand if st["tab"] is not None else None
            if view is not None:
                view.shelf.card_clicked.emit(rest)          # what a click on the card sends
            say(f"DONE PICK {' '.join(view._party.selected('ttr') if view else [])}")
        elif cmd == "ARRANGE":
            # As the Launchpad starts it: on by default, the X11 backend.
            from utils.arrange.controller import create_arranger
            if st["arranger"] is None:
                st["arranger"] = create_arranger(settings, wm, parent=st["win"])
                st["arranger"].start()
            a = st["arranger"]
            say(f"DONE ARRANGE available={a.available()} enabled={a.enabled()} "
                f"launch_order={wm.launch_order()}")
        elif cmd == "PLAY":
            ok = st["tab"] is not None and guard("play")
            view = st["tab"].grandstand if ok else None
            enabled = bool(view is not None and view.hero.play_enabled())
            order = view._party.launch_order("ttr", view.card_order("ttr")) if view else []
            if enabled:
                event("play", order=order)
                view.hero.play_button.click()
            say(f"DONE PLAY {enabled} {' '.join(order)}")
        elif cmd == "ANSWER":
            host = getattr(st["win"], "toon_popup_host", None)
            card = host.current() if host is not None else None
            key = card.key(rest) if card is not None else None
            if key is not None:
                key.click()                 # the card's own key, as a click presses it
            say(f"DONE ANSWER {key is not None}")
        else:
            return False
        return True

    return status, command


# ── the case (the check's process) ─────────────────────────────────────────

def engine_vars() -> dict:
    """The engine copy's environment, as the stand-in's own --as-engine sets
    it (scripts/standin_game/game.py), baked into the engine script: the
    launcher hands the engine a reduced environment."""
    import importlib.util
    here = os.path.dirname(os.path.abspath(__file__))
    spec = importlib.util.spec_from_file_location(
        "standin_game_engine", os.path.join(here, "standin_game", "game.py"))
    game = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(game)
    env = game.engine_env()
    out = {k: env[k] for k in ("PYTHONHOME", "PYTHONPATH") if env.get(k)}
    if os.environ.get("LD_LIBRARY_PATH"):
        out["LD_LIBRARY_PATH"] = os.environ["LD_LIBRARY_PATH"]
    return out


def _alive(pid: int) -> bool:
    if sys.platform == "win32":
        # os.kill(pid, 0) is CTRL_C_EVENT there, not a question.
        import psutil
        try:
            return psutil.Process(pid).status() != psutil.STATUS_ZOMBIE
        except psutil.Error:
            return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _steps(states: list) -> list:
    return [s for i, s in enumerate(states) if i == 0 or states[i - 1] != s]


class LaunchCases:
    """Case L. `stub` is the LoginStub whose address the app role got,
    `engine` the engine folder (write_engine), `accounts` the stored
    (user, password) by role (launch_fixture)."""

    def __init__(self, c, app, stub, engine: str, accounts: dict, log_dir: str,
                 kb=None, has_focus=None, geometry=None, activate=None) -> None:
        self.c, self.app, self.stub, self.engine = c, app, stub, engine
        self.accounts, self.logs = accounts, log_dir
        self.kb, self.has_focus = kb, has_focus        # real keys, for the code
        # wid -> bool: the player's click on the app's window before Play,
        # where the app cannot take the foreground by itself (Windows).
        self.activate = activate
        self.geometry = geometry                       # wid -> client (x, y, w, h)
        self.base: list = []                           # the windows before case L
        self.aids: dict = {}
        self.pids: list = []

    # ── what the stand-ins and the role show ─────────────────────────────
    def records(self, pid) -> list:
        path = os.path.join(self.logs, f"standin-L{pid}.jsonl")
        out = []
        if pid and os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                for line in f:
                    try:
                        out.append(json.loads(line))
                    except ValueError:
                        pass
        return out

    def first(self, pid, kind):
        return next((r for r in self.records(pid) if r["k"] == kind), None)

    def since(self, t0, aid) -> tuple:
        """The card's states (in a row, once), the tab's log lines and the
        stub's requests since t0."""
        events = [e for e in self.app.status()["launch"]["events"] if e["t"] >= t0 - 1]
        states = _steps([e["state"] for e in events if e["k"] == "card" and e["account"] == aid])
        logs = [e["text"] for e in events if e["k"] == "log"]
        return states, logs, [r for r in self.stub.requests if r["t"] >= t0 - 1]

    def card(self, aid) -> dict:
        return self.app.status()["launch"]["cards"].get(aid, {})

    def toon_of(self, role) -> str | None:
        return self.stub.toons.get(self.accounts[role][0])

    def wait_card_toons(self, want: dict, limit=20.0) -> dict:
        """Wait until each card (aid -> toon name) shows its toon; returns
        the cards as last read."""
        end = time.monotonic() + limit
        cards = {}
        while time.monotonic() < end:
            cards = self.app.status()["launch"]["cards"]
            if all(cards.get(a, {}).get("toon") == n for a, n in want.items()):
                break
            time.sleep(0.25)
        return cards

    def window_toon(self, hwnd) -> dict:
        return next((t for t in self.app.status().get("toons", [])
                     if str(t["wid"]) == str(hwnd)), {})

    def stop_standins(self) -> None:
        """The launched stand-ins, by pid, if each is still the stand-in."""
        for pid in self.pids:
            if not pid or not _alive(pid):
                continue
            if sys.platform == "win32":
                import psutil
                mine = os.path.normcase(os.path.realpath(os.path.join(self.engine, ENGINE)))
                try:
                    p = psutil.Process(pid)
                    if os.path.normcase(os.path.realpath(p.exe())) == mine:
                        p.kill()
                except psutil.Error:
                    pass
                continue
            try:
                exe = os.readlink(f"/proc/{pid}/exe")
                with open(f"/proc/{pid}/cmdline", "rb") as f:
                    cmd = f.read().decode("utf-8", "replace")
            except OSError:
                continue
            if os.path.basename(exe) == "TTREngine" and "standin_game" in cmd:
                os.kill(pid, 9)

    def launch(self, aid) -> tuple:
        t0 = now()
        ok = self.app.ask(f"LAUNCH {aid}", "DONE LAUNCH").startswith("DONE LAUNCH True")
        return t0, ok

    def until_running(self, aid, t0, limit=45.0) -> tuple:
        """Wait for the card to run with its stand-in's window in the app's
        list (or fail), from the launch at t0. Returns (card, ready record,
        pid, queue messages seen)."""
        ready = pid = None
        seen = []
        end = time.monotonic() + limit
        while time.monotonic() < end:
            st = self.app.status()
            card = st["launch"]["cards"].get(aid, {})
            if card.get("state") == "queued" and card.get("message") not in seen:
                seen.append(card.get("message"))
            if pid is None:
                # The process the account's own launcher started.
                pid = card.get("pid") or None
                if pid:
                    self.pids.append(pid)
            ready = ready or (self.first(pid, "ready") if pid else None)
            if ready and card.get("state") == "running" \
                    and str(ready["hwnd"]) in map(str, st["windows"]):
                return card, ready, pid, seen
            if card.get("state") == "failed":
                return card, ready, pid, seen
            time.sleep(0.3)
        return self.card(aid), ready, pid, seen

    def quit_game(self, label, aid, pid, ready) -> None:
        t0 = now()
        line = self.app.ask(f"QUITGAME {aid}", "DONE QUITGAME")
        end = time.monotonic() + 10
        while time.monotonic() < end and pid and _alive(pid):
            time.sleep(0.1)
        gone = round(now() - t0)
        hwnd = str(ready["hwnd"]) if ready else None
        dropped = None
        end = time.monotonic() + 15
        while time.monotonic() < end and hwnd:
            st = self.app.status()
            if hwnd not in map(str, st["windows"]):
                dropped = round(now() - t0)
                break
            time.sleep(0.1)
        st = self.app.status()
        self.c.info(f"[L] {label}: after the launcher's kill",
                    f"{line}; the process gone at {gone} ms; its window left the app's list "
                    f"{f'at {dropped} ms' if dropped is not None else 'not within 15 s'}; card "
                    f"{st['launch']['cards'].get(aid, {}).get('state')}")

    # ── the parts ────────────────────────────────────────────────────────
    def preflight(self) -> bool:
        c, app = self.c, self.app
        st = app.status()
        seam = st.get("launch", {}).get("seam", {})
        wire = st.get("tripwire", {})
        stamp = next((ln for ln in app.all if ln.startswith("LAUNCH SEAM")), "")
        self.base = [str(w) for w in st["windows"]]
        c.info("[L] the app role's stamp", stamp or "(none)")
        if not c.ok("[L] the app role's tripwire is in place and refused its own test "
                    f"({DOC_ADDRESS}) before any packet",
                    bool(wire.get("in_place") and wire.get("selftest")), json.dumps(wire)[:300]):
            return False
        if not c.ok("[L] the login seam took: the worker reads a loopback address (the "
                    "stub's), the patcher an empty manifest and no mirror",
                    bool(seam.get("loopback") and seam.get("manifest_stub")
                         and seam.get("mirror_stub")) and seam.get("url") == self.stub.url,
                    f"{seam}; stub {self.stub.url}"):
            return False
        for role, (user, password) in self.accounts.items():
            line = app.ask(f"ACCOUNT {user} {password}", "DONE ACCOUNT")
            parts = line.split()
            self.aids[role] = parts[2] if len(parts) > 2 else ""
        c.info("[L] the accounts, added through the app's credentials store",
               json.dumps({r: (self.accounts[r][0], a) for r, a in self.aids.items()}))
        app.ask(f"ENGINE {self.engine}", "DONE ENGINE")
        if not c.ok("[L] the launch tab is built in a window with the toon look's popups "
                    "(the seam asserted again first)",
                    app.ask("TAB", "DONE TAB", limit=60).startswith("DONE TAB True"),
                    json.dumps(app.status().get("launch", {}).get("refused"))):
            return False
        end = time.monotonic() + 20
        while time.monotonic() < end and app.status()["launch"]["probe_pending"]:
            time.sleep(0.2)
        return all(self.aids.values())

    def signs_in(self) -> None:
        c, aid, user = self.c, self.aids["ok"], self.accounts["ok"][0]
        t0, launched = self.launch(aid)
        c.ok("[L] signs in: the launch starts (the seam asserted before the worker)", launched)
        card, ready, pid, _seen = self.until_running(aid, t0)
        t1 = now()
        st = self.app.status()
        states, logs, logins = self.since(t0, aid)
        c.info("[L] signs in: the card's states", f"{states}; log {logs}")
        c.ok("[L] signs in: the stub got one login, for the account, with its password, and "
             "issued one cookie",
             len(logins) == 1 and logins[0]["username"] == user
             and logins[0].get("password_matched") is True
             and sum(1 for i in self.stub.issued if i["username"] == user) == 1,
             f"requests {logins}")
        c.ok("[L] signs in: the card goes logging in, launching, loading, running",
             states == ["logging_in", "launching", "loading", "running"], f"{states}")
        c.ok("[L] signs in: running because its window came (not the 30 s timeout)",
             any("window detected" in t for t in logs) and not any("timed out" in t for t in logs),
             "; ".join(t for t in logs if "marking running" in t) or "no promotion line")
        self.judge_engine("signs in", user, ready, pid)
        c.ok("[L] signs in: the app takes the launched window for the game",
             bool(ready) and str(ready["hwnd"]) in map(str, st["windows"]),
             f"windows {st['windows']}; stand-in {ready and ready['hwnd']}; "
             f"{round(t1 - t0)} ms from the launch")
        toon = self.toon_of("ok")
        cards = self.wait_card_toons({aid: toon})
        card = cards.get(aid, {})
        wt = self.window_toon(ready["hwnd"]) if ready else {}
        c.ok("[L] signs in: the account's card shows the toon its game serves (the game's API "
             "on the window, the window's process to the account)",
             card.get("toon") == toon and str(card.get("species")).lower() == "dog"
             and wt.get("name") == toon,
             f"card toon {card.get('toon')!r} species {card.get('species')!r}; the window's "
             f"toon {wt.get('name')!r}; wanted {toon!r}; {round(now() - t0)} ms from the launch")
        self.quit_game("signs in", aid, pid, ready)
        card = self.card(aid)
        c.ok("[L] signs in: once the game is closed the card still shows that toon",
             card.get("state") == "idle" and card.get("toon") == toon,
             f"card {card.get('state')} toon {card.get('toon')!r}")

    def judge_engine(self, label, user, ready, pid) -> None:
        c = self.c
        env = self.first(pid, "launch-env") if pid else None
        exe = ready and os.path.basename(ready.get("exe", ""))
        c.ok(f"[L] {label}: the launcher started the engine stub as the game: the process it "
             f"registered is the stand-in's, named {ENGINE}, in the engine folder",
             bool(ready) and pid == ready["pid"] and exe == ENGINE and bool(env)
             and os.path.normcase(os.path.realpath(env.get("cwd", "")))
             == os.path.normcase(os.path.realpath(self.engine)),
             f"launcher pid {pid}; stand-in {ready and ready['pid']} exe {exe}; "
             f"cwd {env and env.get('cwd')}")
        issued = next((i for i in reversed(self.stub.issued) if i["username"] == user), {})
        c.ok(f"[L] {label}: the stand-in got the stub's cookie and game server "
             "(TTR_PLAYCOOKIE, TTR_GAMESERVER)",
             bool(env) and bool(issued) and env.get("TTR_PLAYCOOKIE") == issued.get("cookie")
             and env.get("TTR_GAMESERVER") == issued.get("gameserver"),
             f"stand-in {env and {k: env.get(k) for k in ('TTR_GAMESERVER', 'TTR_PLAYCOOKIE')}}; "
             f"stub {issued}")
        if sys.platform == "win32" and pid:
            # utils/game_start.py: an app that is not elevated starts the
            # game with its own token, at its own level, and says so.
            stamp = next((ln for ln in self.app.all
                          if ln.startswith("[Launch] game start=") and f"pid={pid}" in ln), "")
            c.ok(f"[L] {label}: the game started with the app's own token, at the app's level "
                 "([Launch] game start=own; the stand-in reads the same level from its own token)",
                 "start=own" in stamp and bool(env)
                 and f"integrity={env.get('integrity')}" in stamp,
                 f"stamp {stamp or '(none)'}; the stand-in's own token {env and env.get('integrity')}")

    def wrong_password(self) -> None:
        c, aid, user = self.c, self.aids["wrong"], self.accounts["wrong"][0]
        before = set(os.listdir(self.logs))
        t0, launched = self.launch(aid)
        end = time.monotonic() + 15
        card = {}
        while time.monotonic() < end:
            card = self.card(aid)
            if card.get("state") == "failed":
                break
            time.sleep(0.3)
        time.sleep(0.8)
        st = self.app.status()
        card = st["launch"]["cards"].get(aid, {})
        popup = st["launch"]["popup"]
        states, logs, logins = self.since(t0, aid)
        c.info("[L] wrong password: the card's states", f"{states}; log {logs}; popup {popup}")
        c.ok("[L] wrong password: the stub refused one login for the account (the password "
             "did not match) and issued nothing",
             launched and len(logins) == 1 and logins[0]["username"] == user
             and logins[0].get("password_matched") is False and logins[0]["answer"] == "false"
             and not any(i["username"] == user for i in self.stub.issued),
             f"requests {logins}")
        c.ok("[L] wrong password: the card goes logging in, failed, with the server's words",
             states == ["logging_in", "failed"] and card.get("message") == BANNER_WRONG,
             f"{states}; message {card.get('message')!r}")
        c.ok("[L] wrong password: the account is kept as a refused sign-in, with the server's "
             "words (the card's \"Fix login\")",
             card.get("login_failed") is True and card.get("login_failed_reason") == BANNER_WRONG,
             f"login_failed {card.get('login_failed')} reason {card.get('login_failed_reason')!r}")
        c.ok("[L] wrong password: the toon look's login-failed card is up, with the server's "
             "words",
             bool(popup) and BANNER_WRONG in (popup["title"] + "\n" + popup["body"]),
             json.dumps(popup))
        new = sorted(f for f in set(os.listdir(self.logs)) - before if f.startswith("standin-L"))
        c.ok("[L] wrong password: no engine is started",
             not any("process started" in t for t in logs) and not new,
             f"new stand-in logs {new}")
        if popup and popup["keys"]:
            value = next((v for _t, v in popup["keys"] if v), popup["keys"][0][1])
            line = self.app.ask(f"ANSWER {value}", "DONE ANSWER")
            time.sleep(0.5)
            c.ok("[L] wrong password: the card's key answers it and it goes",
                 line.startswith("DONE ANSWER True") and self.app.status()["launch"]["popup"] is None,
                 f"{line}; pressed {value!r}")

    def queued(self) -> None:
        c, aid, user = self.c, self.aids["queued"], self.accounts["queued"][0]
        t0, launched = self.launch(aid)
        card, ready, pid, seen = self.until_running(aid, t0, limit=60)
        states, logs, logins = self.since(t0, aid)
        c.info("[L] queued: the card's states", f"{states}; queue messages {seen}; log {logs}")
        polls = [r for r in logins if r["fields"] == ["queueToken"]]
        gap = round(polls[0]["t"] - logins[0]["t"]) if polls and logins else None
        c.ok("[L] queued: the stub put the login in the queue, the worker asked again with "
             "its queueToken about 10 s later, and was let in",
             launched and len(logins) == 2 and logins[0]["username"] == user
             and logins[0]["answer"] == "delayed" and len(polls) == 1
             and polls[0]["username"] == user and polls[0]["answer"] == "true"
             and gap is not None and 9000 <= gap <= 13000,
             f"requests {logins}; the poll {gap} ms after the login")
        c.ok("[L] queued: the card goes logging in, queued (with the place and the wait), "
             "launching, loading, running",
             states == ["logging_in", "queued", "launching", "loading", "running"]
             and any(f"#{QUEUE_POSITION}" in (m or "") and f"{QUEUE_ETA}s" in (m or "")
                     for m in seen),
             f"{states}; queue messages {seen}")
        self.judge_engine("queued", user, ready, pid)
        self.quit_game("queued", aid, pid, ready)

    def wait_popup(self, title, limit=15.0):
        end = time.monotonic() + limit
        while time.monotonic() < end:
            popup = self.app.status()["launch"]["popup"]
            if popup and popup["title"] == title:
                return popup
            time.sleep(0.2)
        return self.app.status()["launch"]["popup"]

    def twofa(self) -> None:
        c, aid, user = self.c, self.aids["twofa"], self.accounts["twofa"][0]
        title = "Enter your ToonGuard code"
        # Cancelled at the card: no code goes out, the card is idle again.
        t0, launched = self.launch(aid)
        popup = self.wait_popup(title)
        c.info("[L] two-factor: the question", json.dumps(popup))
        c.ok("[L] two-factor: the stub asks for a code and the toon look's ToonGuard card asks "
             "the player, naming the account, with the server's words",
             launched and bool(popup) and popup["title"] == title and user in popup["body"]
             and BANNER_2FA in popup["body"], json.dumps(popup))
        line = self.app.ask("ANSWER ", "DONE ANSWER")          # Cancel's value is ""
        time.sleep(1.0)
        states, logs, logins = self.since(t0, aid)
        card = self.card(aid)
        c.ok("[L] two-factor, cancelled at the card: the card is idle again (\"2FA "
             "cancelled\"), no code went to the stub and nothing launched",
             line.startswith("DONE ANSWER True") and card.get("state") == "idle"
             and card.get("message") == "2FA cancelled" and len(logins) == 1
             and logins[0]["answer"] == "partial"
             and not any("process started" in t for t in logs),
             f"{states}; card {card}; requests {logins}")
        if self.kb is None or self.has_focus is None:
            c.info("[L] two-factor with a code", "skipped: no keyboard on this platform yet")
            return
        # The code typed with real keys the moment the card is seen and the
        # window has the keyboard, as a tool that types it would, then
        # Return: the card's field has the keys while the card flies in.
        if self.activate is not None:
            host = self.app.status()["launch"]["host_wid"]
            c.info("[L] two-factor with a code: the player clicks the app's window first, as "
                   "Play is clicked there (Windows gives the foreground only to a click)",
                   f"window {host} has the foreground: {self.activate(host)}")
        t0, launched = self.launch(aid)
        popup, wid, x_focus, t_seen = None, None, False, None
        end = time.monotonic() + 15
        while time.monotonic() < end:
            launch = self.app.status()["launch"]
            popup = launch["popup"]
            if popup and popup["title"] == title:
                t_seen = t_seen or now()
                wid = launch["host_wid"]
                x_focus = self.has_focus(wid)
                if x_focus:
                    break
            time.sleep(0.03)
        focused = x_focus and bool(popup) and popup.get("focus") == "ToonGuard code"
        flying = bool(popup) and popup.get("flying") is True
        code = self.stub.codes[user]
        t_type = now()
        if x_focus:
            self.kb.text(code)
            self.kb.tap("Return")
        c.info("[L] two-factor with a code: typing began as the card was seen",
               f"{round(t_type - t_seen) if t_seen else None} ms after it was first seen (polled "
               f"every 30 ms); the card still flying in: {flying}; the code and Return typed in "
               f"{round(now() - t_type)} ms")
        card, ready, pid, _seen = self.until_running(aid, t0)
        states, logs, logins = self.since(t0, aid)
        c.info("[L] two-factor with a code: the card's states", f"{states}; log {logs}")
        c.ok("[L] two-factor with a code: the launch tab's window came up for the question and "
             "has the keyboard, in the card's code field (the code is typed with real keys)",
             bool(popup) and popup["title"] == title and focused,
             f"popup {popup and popup['title']}; window {wid} has the X focus {x_focus}; "
             f"focus in the window {popup and popup.get('focus')!r} (when typing began)")
        sent = [r for r in logins if "appToken" in r["fields"]]
        c.ok("[L] two-factor with a code: the worker sent the typed code with the stub's "
             "responseToken and was let in",
             len(logins) == 2 and logins[0]["answer"] == "partial" and len(sent) == 1
             and sent[0]["username"] == user and sent[0].get("code_matched") is True
             and sent[0]["answer"] == "true", f"requests {logins}")
        c.ok("[L] two-factor with a code: the card goes logging in, needs the code, logging "
             "in, launching, loading, running",
             states == ["logging_in", "need_2fa", "logging_in", "launching", "loading",
                        "running"], f"{states}")
        if not (ready and pid):
            return
        self.judge_engine("two-factor", user, ready, pid)
        self.quit_game("two-factor", aid, pid, ready)

    def party(self) -> None:
        c, app = self.c, self.app
        if self.geometry is None:
            c.info("[L] party", "skipped: no window geometry on this platform yet")
            return
        roles = ("p1", "p2", "p3", "p4")
        p1, p2, p3, p4 = (self.aids[r] for r in roles)
        names = {self.aids[r]: self.accounts[r][0] for r in roles}
        # The windows the games before left go first (about 2 s after a kill).
        end = time.monotonic() + 15
        while time.monotonic() < end and \
                set(map(str, app.status()["windows"])) != set(self.base):
            time.sleep(0.2)
        st = app.status()
        want = [p3, p1, p4, p2]                                 # the new card order
        line = app.ask("ORDER " + " ".join(
            want + [a for a in st["launch"]["card_order"] if a not in want]), "DONE ORDER")
        c.ok("[L] party: the cards are dragged into a new order (the order Play reads)",
             line.startswith("DONE ORDER True") and line.split()[3:7] == want,
             f"{line}; wanted {want} first")
        for aid in (p2, p4, p1, p3):                            # picked in another order
            line = app.ask(f"PICK {aid}", "DONE PICK")
        c.ok("[L] party: the four cards are picked, in neither the stored nor the card order",
             line.split()[2:] == [p2, p4, p1, p3], line)
        line = app.ask("ARRANGE", "DONE ARRANGE")
        c.ok("[L] party: Arrange runs as the Launchpad starts it (on by default) and the app's "
             "window list keeps launch order",
             "available=True enabled=True launch_order=True" in line, line)
        t0 = now()
        line = app.ask("PLAY", "DONE PLAY")
        c.ok("[L] party: Play starts the party in card order, not pick order",
             line.startswith("DONE PLAY True") and line.split()[3:] == want, line)
        got = {aid: self.until_running(aid, t0, limit=90) for aid in want}
        st = app.status()
        events = [e for e in st["launch"]["events"] if e["t"] >= t0 - 1]
        starts: dict = {}
        for e in events:
            if e["k"] == "card" and e["state"] == "logging_in" and e["account"] in want:
                starts.setdefault(e["account"], e["t"])
        offs = [round(starts[a] - starts[want[0]]) if a in starts and want[0] in starts
                else None for a in want]
        c.ok("[L] party: the four sign in one at a time in card order, 650 ms apart "
             "(PARTY_STAGGER_MS; never early, at most 500 ms late)",
             None not in offs and all(650 * k - 15 <= o <= 650 * k + 500
                                      for k, o in enumerate(offs)),
             f"from the first card's sign-in: {offs} ms; the first {starts.get(want[0], t0) - t0:.0f} "
             "ms after Play")
        logins = [r for r in self.stub.requests
                  if r["t"] >= t0 - 1 and r["fields"] == ["password", "username"]]
        c.ok("[L] party: the stub got the four logins in card order, each with its password",
             [r["username"] for r in logins] == [names[a] for a in want]
             and all(r.get("password_matched") for r in logins),
             f"{[(r['username'], r.get('password_matched')) for r in logins]}")
        own = []
        for aid in want:
            card, ready, pid, _seen = got[aid]
            env = self.first(pid, "launch-env") if pid else None
            issued = next((i for i in reversed(self.stub.issued)
                           if i["username"] == names[aid]), {})
            own.append(card.get("state") == "running" and bool(ready) and pid == ready["pid"]
                       and os.path.basename(ready.get("exe", "")) == ENGINE
                       and bool(env) and env.get("TTR_PLAYCOOKIE") == issued.get("cookie"))
        c.ok("[L] party: every card runs by its own window: each launcher's process is the "
             "stand-in that owns it, and got its own account's cookie",
             all(own), f"per card {own}; cards "
             f"{[(names[a], got[a][0].get('state'), got[a][2]) for a in want]}")
        wins = [str(got[a][1]["hwnd"]) if got[a][1] else None for a in want]
        shown = [round(got[a][1]["t"] - t0) if got[a][1] else None for a in want]
        lst = [str(w) for w in st["windows"]]
        pos = [lst.index(w) if w in lst else None for w in wins]
        c.ok("[L] party: the four windows join the app's list after the ones there before, in "
             "card order (launch order: first seen goes first; each stand-in showed its window "
             "before the next card's did)",
             None not in pos and pos == sorted(pos) and min(pos) >= len(self.base)
             and lst[:len(self.base)] == self.base,
             f"list {lst}; the party's windows {wins} at {pos}; shown {shown} ms after Play")
        self.arranged(lst, wins)
        # The session reads the toons of the first four game windows
        # (MAX_TOONS): the party's games among them show theirs on the cards.
        seated = [str(t["wid"]) for t in app.status().get("toons", [])]
        inside = [a for a, w in zip(want, wins) if w in seated]
        toons = {aid: self.stub.toons[names[aid]] for aid in inside}
        cards = self.wait_card_toons(toons)
        c.ok("[L] party: each card whose game is among the session's four toons shows its own "
             "account's toon (several games at once, each window's process to its account)",
             bool(inside) and all(cards.get(a, {}).get("toon") == n for a, n in toons.items()),
             f"{[(names[a], cards.get(a, {}).get('toon')) for a in inside]}; the session's "
             f"toons {seated}")
        c.info("[L] party: the games past the session's four (no toon read for them while "
               "four windows come first)",
               f"{[(names[a], w, cards.get(a, {}).get('toon')) for a, w in zip(want, wins) if a not in inside]}")
        for k, aid in enumerate(want):
            self.quit_game(f"party {k + 1}", aid, got[aid][2], got[aid][1])

    def arranged(self, lst, party_wins) -> None:
        """Every window of the app's list sits in its tile: the k-th window
        in launch order in the k-th tile of the layout for that many windows
        (utils/arrange/layout.py), read from the screen."""
        c, app = self.c, self.app
        if ROOT not in sys.path:
            sys.path.insert(0, ROOT)
        from utils.arrange import layout
        end = time.monotonic() + 15
        ar = {}
        while time.monotonic() < end:
            ar = app.status()["launch"]["arrange"] or {}
            w = ar.get("wins", {})
            if all(x in w and w[x]["expected"] and not w[x]["pending"] for x in lst):
                break
            time.sleep(0.3)
        time.sleep(0.6)
        st = app.status()
        ar = st["launch"]["arrange"] or {}
        lst = [str(w) for w in st["windows"]]
        screens = ar.get("screens", [])
        area = tuple(screens[0][1]) if len(screens) == 1 else None
        tiles = layout.tiles(area, min(len(lst), layout.MAX_WINDOWS)) if area else []
        where, inside = [], []
        for k, w in enumerate(lst[:len(tiles)]):
            x0, y0, ww, hh = self.geometry(int(w))
            cx, cy = x0 + ww / 2, y0 + hh / 2
            tx, ty, tw, th = tiles[k]
            where.append((w, (x0, y0, ww, hh)))
            inside.append(tx <= cx < tx + tw and ty <= cy < ty + th)
        refused = [w for w in lst if ar.get("wins", {}).get(w, {}).get("refused")]
        c.ok("[L] party: Arrange tiles every game window in launch order: the k-th window of "
             "the list sits in the k-th tile, so the party's four follow card order",
             bool(tiles) and len(inside) == len(lst) and all(inside) and not refused
             and all(w in lst for w in party_wins),
             f"screen {area}; tiles {tiles}; windows {where}; in their tile {inside}; "
             f"refused {refused}")
        lines = [ln for ln in app.all if "[Arrange]" in ln]
        c.info("[L] party: the arranger's last lines", " | ".join(lines[-4:]))

    def run(self) -> None:
        if not self.preflight():
            return
        self.signs_in()
        self.wrong_password()
        self.queued()
        self.twofa()
        self.party()
        st = self.app.status()
        self.c.ok("[L] nothing left the machine: the tripwire never fired",
                  not st["tripwire"]["fired"], json.dumps(st["tripwire"]["fired"])[:400])
