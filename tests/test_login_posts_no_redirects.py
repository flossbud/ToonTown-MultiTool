"""Requests carrying credentials or a queue token never follow a redirect.

requests follows redirects by default, and a 307 or 308 sends the body (the
password) on to the new address. With allow_redirects=False a 3xx is just a
failed sign-in: the card fails with "Invalid response from login server.
(HTTP 307)" and the account is not marked as refused.
"""
from __future__ import annotations

import time
from unittest.mock import MagicMock

import pytest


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


def _redirect(calls):
    def post(url, **kw):
        calls.append(kw)
        resp = MagicMock()
        resp.status_code = 307
        resp.is_redirect = True
        resp.headers = {"Location": "https://elsewhere.example/"}
        resp.text = '{"success": "true", "gameserver": "x", "cookie": "y"}'
        resp.json.return_value = {"success": "true", "gameserver": "x", "cookie": "y"}
        return resp
    return post


def test_the_ttr_password_post_does_not_follow_a_redirect(service_job, qapp, monkeypatch):
    from services.ttr_login_service import TTRLoginWorker
    calls, failed, ok = [], [], []
    monkeypatch.setattr("requests.post", _redirect(calls))
    worker = service_job(TTRLoginWorker)
    worker.login_failed.connect(failed.append)
    worker.login_success.connect(lambda *a: ok.append(a))
    worker.login("someone", "SENTINEL-password")
    assert _wait(lambda: failed or ok)
    assert calls and calls[0].get("allow_redirects") is False
    assert ok == [] and failed == ["Invalid response from login server. (HTTP 307)"]
    assert worker.credentials_rejected is False


def test_the_ttr_two_factor_post_does_not_follow_a_redirect(service_job, qapp, monkeypatch):
    from services.ttr_login_service import TTRLoginWorker
    calls, failed = [], []
    monkeypatch.setattr("requests.post", _redirect(calls))
    worker = service_job(TTRLoginWorker)
    worker._response_token = "pending"
    worker.login_failed.connect(failed.append)
    worker.submit_2fa("123456")
    assert _wait(lambda: failed)
    assert calls[0].get("allow_redirects") is False
    assert failed == ["Invalid response from login server. (HTTP 307)"]


def test_the_clash_register_post_does_not_follow_a_redirect(service_job, qapp, monkeypatch):
    from services.cc_login_service import CCLoginWorker
    calls, failed, tokens = [], [], []
    monkeypatch.setattr("requests.post", _redirect(calls))
    worker = service_job(CCLoginWorker)
    worker.login_failed.connect(failed.append)
    worker.launcher_token_obtained.connect(tokens.append)
    worker.register_and_login("someone@example.com", "SENTINEL-password")
    assert _wait(lambda: failed)
    assert calls[0].get("allow_redirects") is False
    assert tokens == [] and failed == ["Invalid response from registration server. (HTTP 307)"]
    assert worker.credentials_rejected is False


def test_a_launcher_token_is_not_in_an_account_s_repr():
    from utils.models import AccountCredential
    acct = AccountCredential(id="a", username="u", password="SENTINEL-pw",
                             game="cc", launcher_token="SENTINEL-token")
    assert "SENTINEL" not in repr(acct)


@pytest.mark.parametrize("status", [307, 308])
def test_queue_token_does_not_follow_redirects(service_job, qapp, monkeypatch, status):
    from services import ttr_login_service as login
    calls, failed, ok = [], [], []

    def post(url, **kwargs):
        resp = _redirect(calls)(url, **kwargs)
        resp.status_code = status
        return resp

    worker = service_job(login.TTRLoginWorker)
    worker._state = login.LoginState.QUEUED
    worker._queue_token = "queue-marker"
    worker.login_failed.connect(failed.append)
    worker.login_success.connect(lambda *args: ok.append(args))
    monkeypatch.setattr(login, "time", MagicMock())
    monkeypatch.setattr(login.requests, "post", post)
    worker._start_queue_polling()
    assert _wait(lambda: failed or ok)
    assert len(calls) == 1 and calls[0]["data"] == {"queueToken": "queue-marker"}
    assert calls[0].get("allow_redirects") is False
    assert failed == [f"Invalid response while polling queue. (HTTP {status})"]
    assert not ok and not worker.credentials_rejected
