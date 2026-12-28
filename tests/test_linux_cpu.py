"""The packaged Linux builds must stop before loading Qt on older processors."""

from pathlib import Path
import runpy
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
V2 = "cx16 lahf_lm popcnt pni ssse3 sse4_1 sse4_2".split()


@pytest.mark.parametrize("missing", V2)
def test_one_incomplete_cpu_fails_even_if_the_other_supports_v2(missing):
    from utils.linux_cpu import supports_v2

    flags = [flag for flag in V2 if flag != missing]
    assert not supports_v2("flags : " + " ".join(V2) + "\nflags\t: " + " ".join(flags))


@pytest.mark.parametrize("sse3", ["pni", "sse3"])
def test_accept_linux_names_for_sse3(sse3):
    from utils.linux_cpu import supports_v2

    assert supports_v2("flags : " + " ".join(V2).replace("pni", sse3))
    assert not supports_v2("model name : New processor\n")


def test_frozen_stop_shows_and_prints_the_same_message_before_qt(monkeypatch, capsys):
    from utils import linux_cpu

    notices = []
    monkeypatch.setattr(linux_cpu, "_cpuinfo", lambda: "flags : sse2")
    monkeypatch.setattr(linux_cpu, "_notice", notices.append)
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "argv", ["ToonTownMultiTool"])
    with pytest.raises(SystemExit) as stop:
        runpy.run_path(str(ROOT / "packaging/rthook_startup_environment.py"))
    assert stop.value.code != 0
    expected = ("MultiTool can't start on this computer. Its processor lacks features "
                "this version needs (x86-64-v2, such as SSE4.2 and POPCNT).")
    assert notices == [expected]
    assert expected in capsys.readouterr().err


@pytest.mark.parametrize("value", ["", "model name : Unknown", "flags : ", None])
def test_unknown_cpu_logs_once_and_continues_without_a_dialog(monkeypatch, capsys, value):
    from utils import linux_cpu

    def cpuinfo():
        if value is None:
            raise PermissionError
        return value

    notices = []
    monkeypatch.setattr(linux_cpu, "_cpuinfo", cpuinfo)
    monkeypatch.setattr(linux_cpu, "_notice", notices.append)
    linux_cpu.require_v2()
    assert not notices
    lines = capsys.readouterr().err.splitlines()
    assert len(lines) == 1 and "/proc/cpuinfo" in lines[0]


@pytest.mark.parametrize("text, stops", [("glibc 2.33", True), ("glibc 2.4", True), ("glibc 2.34", False),
                                         ("glibc 3.0", False), ("", False), ("musl", False), (None, False)])
def test_an_old_glibc_stops_with_a_message_before_qt(monkeypatch, capsys, text, stops):
    from utils import linux_cpu

    notices = []
    monkeypatch.setattr(linux_cpu, "_cpuinfo", lambda: "flags : " + " ".join(V2))
    monkeypatch.setattr(linux_cpu, "_notice", notices.append)
    monkeypatch.setattr(linux_cpu.os, "confstr", lambda _name: text, raising=False)
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "argv", ["ToonTownMultiTool"])
    hook = str(ROOT / "packaging/rthook_startup_environment.py")
    if not stops:
        runpy.run_path(hook)
        assert not notices
        return
    with pytest.raises(SystemExit) as stop:
        runpy.run_path(hook)
    assert stop.value.code == 1 and len(notices) == 1 and "glibc 2.34" in notices[0]
    assert notices[0] in capsys.readouterr().err
    sys.argv.append("--self-check")  # no window in a check
    with pytest.raises(SystemExit):
        runpy.run_path(hook)
    assert len(notices) == 1


def test_linux_download_requirements():
    expected = ("The AppImage, .deb and Flatpak need a processor with x86-64-v2 support "
                "(first available with Intel Nehalem in 2008 and AMD Bulldozer in 2011). "
                "The AppImage and .deb also need glibc 2.34 or later "
                "(Ubuntu 22.04, Debian 12, Mint 21 or newer).")
    assert expected in (ROOT / "README.md").read_text(encoding="utf-8")


def test_only_frozen_linux_and_the_flatpak_launcher_check_the_cpu(monkeypatch):
    from utils import linux_cpu

    calls = []
    monkeypatch.setattr(linux_cpu, "require_v2", lambda: calls.append(True))
    monkeypatch.setattr(linux_cpu, "require_libc", lambda: None)
    monkeypatch.setattr(sys, "platform", "linux")
    for frozen in (False, True):
        monkeypatch.setattr(sys, "frozen", frozen, raising=False)
        runpy.run_path(str(ROOT / "packaging/rthook_startup_environment.py"))
        assert len(calls) == int(frozen)
    launcher = (ROOT / "flatpak/launcher.sh").read_text()
    assert launcher.index("utils/linux_cpu.py") < launcher.index("main.py")
    assert "|| exit" in launcher
    assert "linux_cpu" not in (ROOT / "main.py").read_text()


def test_glibc_notice_uses_approved_wording(monkeypatch, capsys):
    from utils import linux_cpu

    notices = []
    monkeypatch.setattr(linux_cpu, "_notice", notices.append)
    monkeypatch.setattr(linux_cpu.os, "confstr", lambda _: "glibc 2.31", raising=False)
    monkeypatch.setattr(sys, "argv", ["ToonTownMultiTool"])
    with pytest.raises(SystemExit):
        linux_cpu.require_libc()
    expected = ("MultiTool can't start on this computer. This version needs glibc 2.34 "
                "or later (Ubuntu 22.04, Debian 12, Mint 21 or newer).")
    assert notices == [expected]
    assert capsys.readouterr().err == expected + "\n"
