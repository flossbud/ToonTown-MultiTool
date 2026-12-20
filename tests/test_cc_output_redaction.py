"""What the Corporate Clash sign-in and launch print to standard output.

Standard output of a Linux desktop start is the user's journal. Nothing of a
token or a password goes there: no prefix, no length. The computer's host
name, the /metadata reply, a reply that is not JSON and the game's own output
are printed only with TTMT_CC_DEBUG=1, which says so once when it is first
used.
"""
from __future__ import annotations

import json
import re
import socket
import time
from unittest.mock import MagicMock

import pytest

LAUNCHER_TOKEN = "SENTINELlaunchertok"
GAME_TOKEN = "SENTINELgametok"
PASSWORD = "SENTINEL-password"


class _Resp(MagicMock):
    @property
    def text(self):
        return json.dumps(self.json.return_value)


@pytest.fixture(scope="module")
def qapp():
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QCoreApplication
    return QCoreApplication.instance() or QCoreApplication([])


def _wait(predicate, timeout=3.0):
    from PySide6.QtCore import QCoreApplication
    deadline = time.time() + timeout
    while time.time() < deadline:
        QCoreApplication.processEvents()
        if predicate():
            return True
        time.sleep(0.02)
    return False


def _sign_in(service_job, monkeypatch, debug: bool):
    import services.cc_login_service as svc
    if debug:
        monkeypatch.setenv("TTMT_CC_DEBUG", "1")
    else:
        monkeypatch.delenv("TTMT_CC_DEBUG", raising=False)
    monkeypatch.setattr(svc, "_debug_said", False, raising=False)

    def fake_post(url, **kw):
        resp = _Resp()
        resp.status_code = 200
        if "register" in url:
            resp.json.return_value = {"status": True, "token": LAUNCHER_TOKEN, "message": "ok"}
        else:
            resp.json.return_value = {"status": True, "token": GAME_TOKEN}
        return resp

    def fake_get(url, **kw):
        resp = _Resp()
        resp.status_code = 200
        resp.json.return_value = {"realms": [{"hostname": "gs.example:7198"}],
                                  "bad_token": False}
        return resp

    monkeypatch.setattr("requests.post", fake_post)
    monkeypatch.setattr("requests.get", fake_get)
    worker = service_job(svc.CCLoginWorker)
    done = []
    worker.login_success.connect(lambda gs, gt: done.append(gs))
    worker.register_and_login("someone@example.com", PASSWORD, label="Main")
    assert _wait(lambda: done), "the sign-in did not finish"
    return done


def test_no_token_or_password_detail_reaches_the_output(service_job, qapp, monkeypatch, capsys):
    _sign_in(service_job, monkeypatch, debug=False)
    out = capsys.readouterr().out
    # The old mask printed a token's first four characters ("SENT" here).
    assert "SENT" not in out, out
    assert not re.search(r"len=\d", out), out
    assert "pwd_len" not in out and "token_len" not in out


def test_host_name_and_server_replies_only_with_the_switch(service_job, qapp, monkeypatch, capsys):
    host = socket.gethostname()
    _sign_in(service_job, monkeypatch, debug=False)
    quiet = capsys.readouterr().out
    assert host not in quiet
    assert '"realms"' not in quiet                                 # the /metadata body
    assert "TTMT_CC_DEBUG" not in quiet

    _sign_in(service_job, monkeypatch, debug=True)
    loud = capsys.readouterr().out
    assert "[CC] TTMT_CC_DEBUG=1" in loud                          # the stamp
    assert host in loud
    assert '"realms"' in loud
    assert "SENTINEL" not in loud                                  # still no secret


def test_a_reply_that_is_not_json_is_not_printed_without_the_switch(qapp, monkeypatch, capsys):
    import services.cc_login_service as svc
    monkeypatch.delenv("TTMT_CC_DEBUG", raising=False)
    worker = svc.CCLoginWorker()
    resp = MagicMock()
    resp.status_code = 502
    resp.text = "<html>SENTINEL-body</html>"
    resp.json.side_effect = ValueError("no json")
    assert worker._decode_json_response(resp, "Invalid response.") is None
    out = capsys.readouterr().out
    assert "SENTINEL-body" not in out and "HTTP 502" in out


def test_the_game_output_is_printed_only_with_the_switch(monkeypatch, capsys):
    import services.cc_launcher as launcher
    monkeypatch.delenv("TTMT_CC_DEBUG", raising=False)
    launcher._print_child_output("stdout", "SENTINEL game line", "/tmp/x.log", 1)
    quiet = capsys.readouterr().out
    assert "SENTINEL" not in quiet and "stdout" in quiet

    monkeypatch.setenv("TTMT_CC_DEBUG", "1")
    launcher._print_child_output("stdout", "SENTINEL game line", "/tmp/x.log", 1)
    assert "SENTINEL game line" in capsys.readouterr().out


@pytest.mark.parametrize("module", ["tabs.launch_tab", "utils.credentials_manager",
                                    "utils.strips.controller"])
def test_log_lines_name_accounts_by_the_short_id(module):
    """The keyring log's 8-character id, never a whole account id."""
    import importlib
    import inspect
    source = inspect.getsource(importlib.import_module(module))
    whole = re.findall(r"(?:print|log|_dbg)\(f[^\n]*\{account_id\}", source)
    assert whole == [], whole
