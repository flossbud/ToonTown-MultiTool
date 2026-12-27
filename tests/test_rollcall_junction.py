"""Check the machine-wide sweep fixture, including two false positives."""

import os
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]


def test_the_elevated_sweep_ages_the_link_and_checks_both_times():
    script = (ROOT / 'scripts/rollcall_windows_check.ps1').read_text(encoding='utf-8')
    check = script.split('function Test-OldFolders', 1)[1].split('function Test-AllUsers', 1)[0]
    assert 'os.utime' not in check
    assert r'scripts\age_rollcall_junction.py' in check
    assert '-I -B $ageJunction $link $target' in check
    assert check.index('$ageJunction $link') < check.index('Run-Setup')


@pytest.mark.parametrize('changed', ['link', 'target', 'neither', 'both'])
def test_age_checks_the_junction_itself_and_the_untouched_target(monkeypatch, changed):
    from scripts import age_rollcall_junction as age

    times = {'link': 1700000000000000000, 'target': 1700000000000000100}
    writes = []
    stamp = 133000000000000000  # FILETIME, ticks since 1601
    expected_ns = (stamp - 116444736000000000) * 100

    def open_handle(path, access, sharing, security, mode, flags, template):
        assert (path, access, mode, flags) == ('link', 0x100, 3, 0x02200000)
        return 17

    def write(handle, created, accessed, modified):
        assert (handle, created, accessed) == (17, None, None)
        value = modified._obj
        assert (value.dwHighDateTime << 32) + value.dwLowDateTime == stamp
        for name in times:
            if changed in (name, 'both'):
                times[name] = expected_ns
        writes.append('write')
        return 1

    def close(handle):
        assert handle == 17
        writes.append('close')
        return 1

    def read(path):
        if writes:
            assert writes == ['write', 'close']
        return SimpleNamespace(st_mtime_ns=times[path], st_reparse_tag=0xA0000003 if path == 'link' else 0)

    api = SimpleNamespace(CreateFileW=open_handle, SetFileTime=write, CloseHandle=close)
    monkeypatch.setattr(age, 'lstat', read)
    if changed == 'link':
        age.age_junction(api, 'link', 'target', stamp)
    else:
        with pytest.raises(RuntimeError, match='target' if changed in ('target', 'both') else 'junction'):
            age.age_junction(api, 'link', 'target', stamp)
    assert writes == ['write', 'close']


@pytest.mark.skipif(os.name != 'nt', reason='Needs real NTFS junctions')
def test_aging_a_real_junction(tmp_path):
    import subprocess
    import sys
    import time
    from _winapi import CreateJunction

    target = tmp_path / 'target'
    target.mkdir()
    link = tmp_path / 'junction'
    CreateJunction(str(target), str(link))
    before = target.stat().st_mtime_ns
    aged = (time.time_ns() // 100 - 3 * 86400 * 10**7) + 116444736000000000
    subprocess.run([sys.executable, '-I', '-B', str(ROOT / 'scripts/age_rollcall_junction.py'),
                    str(link), str(target), str(aged)], check=True)
    assert target.stat().st_mtime_ns == before
    assert link.lstat().st_mtime_ns == (aged - 116444736000000000) * 100
