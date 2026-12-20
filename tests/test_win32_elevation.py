from utils.win32_elevation import build_relaunch_params, ELEVATION_RESTART_FLAG


def test_filters_one_shot_modes_and_adds_flag():
    argv = ["--self-check", "--apply-installer-config", "C:/x.json", "--debug"]
    params = build_relaunch_params(argv)
    assert "--self-check" not in params
    assert "--apply-installer-config" not in params
    assert "C:/x.json" not in params
    assert "--debug" in params
    assert ELEVATION_RESTART_FLAG in params


def test_idempotent_does_not_double_add_flag():
    params = build_relaunch_params([ELEVATION_RESTART_FLAG])
    assert params.count(ELEVATION_RESTART_FLAG) == 1


def test_filters_self_check_keyring():
    params = build_relaunch_params(["--self-check-keyring", "--debug"])
    assert "--self-check-keyring" not in params
    assert "--debug" in params


def test_filters_equals_form_of_apply_installer_config():
    params = build_relaunch_params(["--apply-installer-config=C:/x.json", "--debug"])
    assert not any(p.startswith("--apply-installer-config") for p in params)
    assert "--debug" in params


def test_value_flag_followed_by_another_flag_keeps_the_flag():
    # --apply-installer-config with NO value, immediately followed by another
    # flag, must drop only the one-shot flag and keep the unrelated flag.
    params = build_relaunch_params(["--apply-installer-config", "--debug"])
    assert not any(p.startswith("--apply-installer-config") for p in params)
    assert "--debug" in params


def test_value_flag_drops_space_separated_path_value():
    params = build_relaunch_params(["--apply-installer-config", "C:/x.json", "--debug"])
    assert "C:/x.json" not in params
    assert "--debug" in params


from tests.test_protected_restart import machine  # noqa: F401
from utils import win32_elevation


def test_relaunch_success_quits_only_after_spawn(machine, monkeypatch):
    monkeypatch.setattr(win32_elevation.sys, "platform", "win32")
    order = []
    monkeypatch.setattr(win32_elevation, "_shell_execute_runas",
                        lambda file, params, cwd: order.append("spawn") or True)
    ok = win32_elevation.relaunch_elevated(
        argv=["--debug"], on_success_shutdown=lambda: order.append("shutdown"))
    assert ok is True
    assert order == ["spawn", "shutdown"]   # quit only AFTER successful spawn


def test_relaunch_cancel_leaves_app_running(machine, monkeypatch):
    monkeypatch.setattr(win32_elevation.sys, "platform", "win32")
    called = []
    monkeypatch.setattr(win32_elevation, "_shell_execute_runas",
                        lambda file, params, cwd: False)   # UAC canceled
    ok = win32_elevation.relaunch_elevated(
        argv=["--debug"], on_success_shutdown=lambda: called.append("shutdown"))
    assert ok is False
    assert called == []                     # nothing torn down on cancel


def test_relaunch_passes_filtered_params_with_flag(machine, monkeypatch):
    monkeypatch.setattr(win32_elevation.sys, "platform", "win32")
    captured = {}
    def fake(file, params, cwd):
        captured["params"] = params
        return True
    monkeypatch.setattr(win32_elevation, "_shell_execute_runas", fake)
    win32_elevation.relaunch_elevated(argv=["--self-check", "--debug"],
                                      on_success_shutdown=lambda: None)
    assert "--self-check" not in captured["params"]
    assert "--debug" in captured["params"]
    assert win32_elevation.ELEVATION_RESTART_FLAG in captured["params"]


def test_relaunch_noop_off_windows(monkeypatch):
    monkeypatch.setattr(win32_elevation.sys, "platform", "linux")
    assert win32_elevation.relaunch_elevated(argv=["--debug"]) is False


def test_flush_settings_called_before_spawn(machine, monkeypatch):
    monkeypatch.setattr(win32_elevation.sys, "platform", "win32")
    order = []
    monkeypatch.setattr(win32_elevation, "_shell_execute_runas",
                        lambda file, params, cwd: order.append("spawn") or True)
    win32_elevation.relaunch_elevated(
        argv=["--debug"], flush_settings=lambda: order.append("flush"),
        on_success_shutdown=lambda: order.append("shutdown"))
    assert order == ["flush", "spawn", "shutdown"]


# ── The level at startup: read, never asked for ─────────────────────────────

import pytest

MEDIUM, HIGH, LOW = 0x2000, 0x3000, 0x1000
LIMITED, FULL, DEFAULT = 3, 2, 1


def _decide(argv=(), platform="win32", integrity=MEDIUM, etype=LIMITED, restart_ok=False):
    return win32_elevation.decide_startup_elevation(
        platform, list(argv), lambda: integrity, lambda: etype, restart_ok=restart_ok)


def test_nothing_at_start_asks_for_administrator():
    """a9db9bf's start prompt is gone: no ShellExecute(runas) is reachable
    from the start, and no state says one happened."""
    for name in ("elevate_at_startup", "startup_prompt_declined", "PROMPT", "DECLINED",
                 "RELAUNCHED", "NO_ELEVATE_ENV"):
        assert not hasattr(win32_elevation, name), name


def test_an_unelevated_administrator_starts_as_it_is_and_is_asked_only_for_a_game():
    d = _decide()
    assert d.state == win32_elevation.NOT_ELEVATED
    assert d.stamp() == "[Elevation] not elevated (administrator with a limited token)"


def test_started_as_administrator():
    # Covers UAC switched off too: an administrator is then high integrity.
    for etype in (FULL, DEFAULT):
        d = _decide(integrity=HIGH, etype=etype)
        assert d.stamp() == "[Elevation] elevated (started as administrator)"


def test_restarted_as_administrator_for_a_game():
    d = _decide(argv=[ELEVATION_RESTART_FLAG], integrity=HIGH, etype=FULL, restart_ok=True)
    assert d.stamp() == "[Elevation] elevated (restarted as administrator for a game)"


def test_the_restart_flag_alone_does_not_make_the_stamp_say_restarted():
    """The stamp says "restarted ... for a game" only after the restart
    check (security audit, E3 check, 5): the flag on its own is a line any
    shortcut can carry."""
    d = _decide(argv=[ELEVATION_RESTART_FLAG], integrity=HIGH, etype=FULL)
    assert d.stamp() == "[Elevation] elevated (started as administrator)"


def test_the_start_reads_the_restart_check(monkeypatch):
    from utils import win32_integrity
    monkeypatch.setattr(win32_integrity, "own_integrity_level", lambda: HIGH)
    monkeypatch.setattr(win32_integrity, "own_elevation_type", lambda: FULL)
    for ok, why in ((True, "restarted as administrator for a game"),
                    (False, "started as administrator")):
        monkeypatch.setattr(win32_elevation, "restart_checked", lambda argv=None, ok=ok: (ok, "x"))
        r = win32_elevation.startup_elevation(argv=[ELEVATION_RESTART_FLAG], platform="win32")
        assert r.reason == why


def test_a_standard_account_is_never_offered_the_restart():
    # Elevating would mean another user's password and another user's profile.
    for etype in (DEFAULT, None):
        d = _decide(etype=etype)
        assert d.stamp() == "[Elevation] not elevated (this Windows account is not an administrator)"


def test_other_platforms_read_nothing():
    def boom():
        raise AssertionError("read off Windows")
    for plat in ("linux", "darwin"):
        d = win32_elevation.decide_startup_elevation(plat, [], boom, boom)
        assert d.stamp() == "[Elevation] skipped (not Windows)"


@pytest.mark.parametrize("argv", [
    ["--ghost-renderer"], ["--self-check"], ["--self-check-keyring"],
    ["--apply-installer-config", "--check-updates=1"],
    ["--apply-installer-config=C:/x.json"],
])
def test_helper_and_one_shot_modes_read_nothing(argv):
    def boom():
        raise AssertionError("helper modes must not even read the token")
    d = win32_elevation.decide_startup_elevation("win32", argv, boom, boom)
    assert d.state == win32_elevation.SKIPPED
    assert d.reason.endswith(" mode")


def test_unreadable_or_sandboxed():
    assert _decide(integrity=None).stamp() == (
        "[Elevation] unknown (could not read this process's integrity level)")
    assert _decide(integrity=LOW).stamp() == "[Elevation] not elevated (sandboxed process)"


def test_a_failing_read_never_stops_the_launch(monkeypatch):
    from utils import win32_integrity
    monkeypatch.setattr(win32_integrity, "own_integrity_level",
                        lambda: (_ for _ in ()).throw(RuntimeError("boom")))
    monkeypatch.setattr(win32_elevation, "_shell_execute_runas",
                        lambda *a: (_ for _ in ()).throw(AssertionError("asked")))
    r = win32_elevation.startup_elevation(argv=[], platform="win32")
    assert r.state == win32_elevation.UNKNOWN


def test_the_start_never_asks(monkeypatch):
    from utils import win32_integrity
    monkeypatch.setattr(win32_integrity, "own_integrity_level", lambda: MEDIUM)
    monkeypatch.setattr(win32_integrity, "own_elevation_type", lambda: LIMITED)
    monkeypatch.setattr(win32_elevation, "_shell_execute_runas",
                        lambda *a: (_ for _ in ()).throw(AssertionError("asked")))
    r = win32_elevation.startup_elevation(argv=["--debug"], platform="win32")
    assert r.state == win32_elevation.NOT_ELEVATED


@pytest.mark.parametrize("integrity, etype, can", [
    (MEDIUM, LIMITED, True),     # an administrator, not elevated: the consent prompt
    (MEDIUM, DEFAULT, False),    # a standard account: another user's password
    (HIGH, FULL, False),         # already elevated
    (LOW, LIMITED, False),       # sandboxed
    (None, LIMITED, False),      # unreadable
])
def test_who_can_restart_as_administrator(machine, monkeypatch, integrity, etype, can):
    import sys
    from utils import win32_integrity
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(win32_integrity, "own_integrity_level", lambda: integrity)
    monkeypatch.setattr(win32_integrity, "own_elevation_type", lambda: etype)
    assert win32_elevation.can_restart_elevated() is can


# ── Environment forwarded to the elevated copy ─────────────────────────────

def test_ttmt_variables_survive_the_relaunch():
    parent = {"TTMT_CONFIG_DIR": r"C:\cfg dir", "TTMT_UI_SCALE": "off", "PATH": "x"}
    param = win32_elevation.env_forward_param(parent)
    argv = ["main.py", "--debug", param, ELEVATION_RESTART_FLAG]
    child = {}
    assert win32_elevation.restore_forwarded_env(argv, child, checked=True) == 1
    assert child == {"TTMT_UI_SCALE": "off"}
    assert argv == ["main.py", "--debug", ELEVATION_RESTART_FLAG]   # flag consumed


def test_nothing_to_forward_adds_no_parameter():
    assert win32_elevation.env_forward_param({"PATH": "x", "HOME": "y"}) is None


def test_the_list_of_what_is_carried():
    """What a player's own start may set (security audit, E3 check, 1)."""
    assert win32_elevation.ENV_FORWARDED == (
        "TTMT_UI_SCALE", "TTMT_NEXT_UI", "TTMT_GRANDSTAND")


NEVER_CARRIED = ["TTMT_CONFIG_DIR", "TTMT_INPUT_TRACE", "TTMT_INPUT_TRACE_FILE", "TTMT_CC_DEBUG",
                 "TTMT_CLICK_DIAG", "TTMT_PERF_TRACE", "TTMT_OVERLAY_TRACE",
                 "TTMT_KA_TRACE", "TTMT_UI_SCALE_ACTIVE", "TTMT_WEB_PANELS_FAKE"]


@pytest.mark.parametrize("name", NEVER_CARRIED)
def test_a_trace_file_or_debug_switch_is_not_carried(name):
    """The elevated copy's key hook sees keys a normal program cannot; a
    trace switch from the unelevated starter must not reach it."""
    assert win32_elevation.env_forward_param({name: "1"}) is None
    param = win32_elevation.env_forward_param({name: "1", "TTMT_UI_SCALE": "off"})
    child = {}
    win32_elevation.restore_forwarded_env(["main.py", param], child, checked=True)
    assert child == {"TTMT_UI_SCALE": "off"}


def test_only_listed_names_can_be_restored():
    import base64, json
    evil = base64.urlsafe_b64encode(json.dumps(
        {"PATH": "C:/evil", "PYTHONPATH": "C:/evil", "TTMT_OK": "1", "TTMT_N": 5,
         "TTMT_INPUT_TRACE": "1", "TTMT_INPUT_TRACE_FILE": "C:/Users/Public/k.log",
         "ttmt_next_ui": "0", "TTMT_CONFIG_DIR": "C:/cfg"}
    ).encode()).decode()
    child = {}
    win32_elevation.restore_forwarded_env(["main.py", f"--elevation-env={evil}"], child, checked=True)
    assert child == {"TTMT_NEXT_UI": "0"}


@pytest.mark.parametrize("junk", ["--elevation-env=", "--elevation-env=!!!", "--elevation-env=bm90IGpzb24="])
def test_garbage_is_ignored_and_removed(junk):
    argv, child = ["main.py", junk, "--debug"], {}
    assert win32_elevation.restore_forwarded_env(argv, child, checked=True) == 0
    assert argv == ["main.py", "--debug"] and child == {}


def test_oversized_environment_is_not_forwarded():
    assert win32_elevation.env_forward_param({"TTMT_UI_SCALE": "x" * 20000}) is None


def test_stale_forwarded_env_is_not_passed_on_twice():
    params = build_relaunch_params(["--elevation-env=abc", "--debug"])
    assert params == ["--debug", ELEVATION_RESTART_FLAG]


def test_the_restart_carries_the_environment(machine, monkeypatch):
    captured = {}
    monkeypatch.setattr(win32_elevation.sys, "platform", "win32")
    monkeypatch.setattr(win32_elevation, "_shell_execute_runas",
                        lambda file, params, cwd: captured.update(params=params) or True)
    monkeypatch.setenv("TTMT_CONFIG_DIR", "C:/c")
    monkeypatch.setenv("TTMT_NEXT_UI", "0")
    win32_elevation.relaunch_elevated(argv=[], on_success_shutdown=lambda: None)
    child = {}
    win32_elevation.restore_forwarded_env(["main.py"] + captured["params"], child, checked=True)
    assert "TTMT_CONFIG_DIR" not in child
    assert child["TTMT_NEXT_UI"] == "0"
