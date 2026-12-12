"""Only TTMT can give the Wine key helper an order, and only TTMT's helper
receives its keys (security audit area 3, finding 1).

The helper listened on a port worked out from the prefix path and took any
line from anyone: another user of the machine, or a program that listened
there first and was taken for the helper (the auditor's proof 4). Now each
start of the helper gets a random token in its environment (not on its
command line, which every user can read) that every line must begin with,
and a port the system picks, which the helper prints and TTMT reads from
its output.

The program below stands in for wine + the helper with the helper's rules.
The helper itself (C#) is compiled and run on Windows for the report.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import socket
import stat
import sys
import threading
import time

import pytest

from utils import wine_input_bridge as wib

FAKE = r'''
import json, os, socket, sys
log = os.environ["FAKE_LOG"]
token = os.environ.get("TTMT_BRIDGE_TOKEN", "")
with open(log, "a") as fh:
    fh.write(json.dumps({"argv": sys.argv[1:], "token": token}) + "\n")
srv = socket.socket()
srv.bind(("127.0.0.1", 0))
srv.listen(8)
print("TTMTWineInputBridge listening on 127.0.0.1:%d" % srv.getsockname()[1], flush=True)
while True:
    conn, _ = srv.accept()
    with conn:
        line = conn.makefile("r").readline().strip()
        with open(log, "a") as fh:
            fh.write(json.dumps({"line": line}) + "\n")
        first, _, rest = line.partition(" ")
        if len(token) < 32 or first != token:
            conn.sendall(b"ERR token\n")
            continue
        if rest == "quit":
            conn.sendall(b"OK quit\n")
            break
        conn.sendall(b"OK " + (b"1A2B:0:0" if rest == "list" else rest.split()[0].encode()) + b"\n")
'''


@pytest.fixture
def helper(tmp_path, monkeypatch):
    wine = tmp_path / "fakewine"
    wine.write_text(f"#!{sys.executable}\n" + FAKE)
    wine.chmod(0o755)
    log = tmp_path / "helper.log"
    monkeypatch.setattr(wib.WineInputBridge, "_ensure_compiled", lambda self: True)
    records = tmp_path / "records"
    monkeypatch.setattr(wib, "_record_path", lambda prefix: records / (
        hashlib.sha1(prefix.encode()).hexdigest()[:12] + ".json"))
    bridges = []

    def make(prefix="/home/player/.wine-cc"):
        bridge = wib.WineInputBridge(prefix, str(wine), {"FAKE_LOG": str(log)})
        bridges.append(bridge)
        return bridge

    make.log = log
    make.records = records
    yield make
    for bridge in bridges:
        bridge.shutdown()


def _entries(log):
    return [json.loads(line) for line in open(log)] if os.path.exists(log) else []


def _old_port(prefix):
    return 37377 + (int(hashlib.sha1(prefix.encode("utf-8")).hexdigest()[:6], 16) % 1000)


class Impostor:
    """Listens on a port first and answers like the helper did."""

    def __init__(self, port):
        self.got = []
        self.srv = socket.socket()
        self.srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.srv.bind(("127.0.0.1", port))
        self.srv.listen(8)
        self.srv.settimeout(0.1)
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self.serve, daemon=True)
        self.thread.start()

    def serve(self):
        while not self.stop.is_set():
            try:
                conn, _ = self.srv.accept()
            except OSError:
                continue
            with conn:
                self.got.append(conn.makefile("r").readline().strip())
                conn.sendall(b"OK 1A2B:0:0\n")

    def close(self):
        self.stop.set()
        self.thread.join(1)
        self.srv.close()


def test_an_impostor_on_the_old_port_is_not_taken_for_the_helper(monkeypatch, tmp_path):
    # The auditor's proof 4: before, ensure_running was True with no helper
    # started, and the impostor received "down 0 w -1".
    monkeypatch.setattr(wib.WineInputBridge, "_ensure_compiled", lambda self: True)
    monkeypatch.setattr(wib, "_record_path", lambda prefix: tmp_path / "r.json")
    prefix = "/home/player/.wine-cc"
    impostor = Impostor(_old_port(prefix))
    try:
        bridge = wib.WineInputBridge(prefix, "/bin/true", {})   # a "helper" that says no port
        assert bridge.ensure_running() is False
        assert bridge.send("down", 0, "w", -1) is False
    finally:
        impostor.close()
    assert impostor.got == []


def test_the_token_is_in_the_helper_s_environment_and_not_on_its_command_line(helper):
    bridge = helper()
    assert bridge.ensure_running()
    started, = [e for e in _entries(helper.log) if "argv" in e]
    assert re.fullmatch(r"[0-9a-f]{32}", started["token"])
    assert started["argv"][-2:] == ["--port", "0"]
    assert started["token"] not in " ".join(started["argv"])


def test_keys_go_to_the_port_the_helper_printed_after_its_token(helper):
    bridge = helper()
    assert bridge.send("down", 0, "w", -1)
    token = [e for e in _entries(helper.log) if "argv" in e][0]["token"]
    lines = [e["line"] for e in _entries(helper.log) if "line" in e]
    assert f"{token} down 0 w -1" in lines
    assert all(line.split(" ", 1)[0] == token for line in lines)


def test_each_start_gets_a_new_token_and_port(helper):
    first = helper("/pfx/a")
    second = helper("/pfx/b")
    assert first.ensure_running() and second.ensure_running()
    tokens = [e["token"] for e in _entries(helper.log) if "argv" in e]
    assert len(set(tokens)) == 2 and first.port != second.port


def test_a_helper_that_died_is_replaced_and_its_port_never_used_again(helper, monkeypatch):
    bridge = helper()
    assert bridge.ensure_running()
    old_port = bridge.port
    bridge._process.kill()
    bridge._process.wait()
    ports = []
    real = socket.create_connection

    def connect(address, *args, **kwargs):
        ports.append(address[1])
        return real(address, *args, **kwargs)

    monkeypatch.setattr(wib.socket, "create_connection", connect)
    assert bridge.send("down", 0, "w", -1)        # a new helper, a new port
    assert old_port not in ports                  # someone else may have it now
    assert bridge.port != old_port and set(ports) == {bridge.port}
    assert len([e for e in _entries(helper.log) if "argv" in e]) == 2


def test_a_helper_left_by_an_earlier_run_is_stopped_with_its_own_token(helper):
    earlier = helper("/pfx/orphan")
    assert earlier.ensure_running()
    proc, token = earlier._process, earlier._token
    earlier._process = None                       # that run is gone; its helper is not
    wib._BRIDGES.pop(os.path.realpath("/pfx/orphan"), None)
    wib.shutdown_for_prefix("/pfx/orphan")
    assert proc.wait(timeout=3) == 0
    assert f"{token} quit" in [e["line"] for e in _entries(helper.log) if "line" in e]
    assert not list(helper.records.glob("*.json"))


def test_the_record_is_the_user_s_alone(helper):
    bridge = helper()
    assert bridge.ensure_running()
    record, = list(helper.records.glob("*.json"))
    assert stat.S_IMODE(record.stat().st_mode) == 0o600
    assert json.loads(record.read_text()) == {"port": bridge.port, "token": bridge._token}


def test_the_helper_runs_every_line_through_the_token_check():
    src = open(os.path.join(os.path.dirname(__file__), "..", "tools", "wine_input_bridge",
                            "TTMTWineInputBridge.cs"), encoding="utf-8").read()
    main = src[src.index("public static int Main"):src.index("private static string HandleLine")]
    assert "HandleLine(line.Trim(), token)" in main and "HandleCommand(" not in main
    assert 'Environment.GetEnvironmentVariable(TokenVariable)' in main
    assert "int port = 0;" in main and "LocalEndpoint).Port" in main
    assert "ReceiveTimeout" in main
    handle = src[src.index("private static string HandleLine"):src.index("private static bool SameText")]
    assert 'return "ERR token";' in handle


def test_a_live_helper_that_answers_late_once_is_kept(helper, monkeypatch):
    bridge = helper()
    assert bridge.ensure_running()
    proc = bridge._process
    real = wib.WineInputBridge._ping
    calls = []

    def ping(self, timeout=0.15):
        calls.append(timeout)
        return False if len(calls) == 1 else real(self, timeout)

    monkeypatch.setattr(wib.WineInputBridge, "_ping", ping)
    assert bridge.ensure_running()
    assert bridge._process is proc and calls == [0.15, 1.0]


def test_a_helper_that_sees_no_game_window_still_counts_as_running(helper, monkeypatch):
    bridge = helper()
    assert bridge.ensure_running()
    monkeypatch.setattr(wib.WineInputBridge, "_request", lambda self, line, timeout=0.5: "OK")
    assert bridge._ping()


def test_a_helper_built_from_other_source_is_never_run(tmp_path, monkeypatch):
    # The compiled helper was reused while it was newer than the source: an
    # update could keep running one built from older source, which takes no
    # token. Now its name carries the source's hash.
    monkeypatch.setenv("TTMT_CONFIG_DIR", str(tmp_path / "cfg"))
    source = tmp_path / "TTMTWineInputBridge.cs"
    source.write_text("// version 2")
    monkeypatch.setattr(wib, "_source_path", lambda: source)
    out = tmp_path / "cfg" / "wine-input-bridge"
    out.mkdir(parents=True)
    stale = out / "TTMTWineInputBridge.exe"            # the old fixed name, built later
    stale.write_text("old helper")
    other = out / "TTMTWineInputBridge-0123456789ab.exe"
    other.write_text("another version")
    calls = []

    def compile_(cmd, **kwargs):
        calls.append(cmd)
        open(cmd[-2][len("/out:Z:"):].replace("\\", "/"), "w").write("new helper")
        return type("R", (), {"returncode": 0})()

    monkeypatch.setattr(wib.subprocess, "run", compile_)
    bridge = wib.WineInputBridge("/pfx/a", "/bin/true", {})
    exe = bridge.exe_path
    assert exe.name == "TTMTWineInputBridge-%s.exe" % hashlib.sha256(b"// version 2").hexdigest()[:12]
    assert bridge._ensure_compiled() and len(calls) == 1
    assert exe.read_text() == "new helper"
    assert not stale.exists() and not other.exists()
    assert bridge._ensure_compiled() and len(calls) == 1     # built once per version
