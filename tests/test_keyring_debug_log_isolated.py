"""Test runs never write to the real keyring-debug.log.

utils/credentials_manager.py fixes the log's path when it is imported, before
any test has pointed HOME or TTMT_CONFIG_DIR elsewhere; tests/conftest.py
moves it into the session's temporary folder.
"""
from __future__ import annotations

import os

import pytest

# Imported here, at collection, as most credentials test files do: before
# conftest has pointed HOME at the test's folder.
import utils.credentials_manager as cm

pwd = pytest.importorskip("pwd")


def test_the_keyring_log_is_not_the_real_one():
    real_home = os.path.realpath(pwd.getpwuid(os.getuid()).pw_dir)
    path = os.path.realpath(cm._DEBUG_LOG_PATH)
    assert not path.startswith(real_home + os.sep), path


def test_a_log_line_lands_in_the_test_folder(tmp_path):
    assert os.path.dirname(cm._DEBUG_LOG_PATH) == str(tmp_path)
    cm._dbg("[Test] keyring log isolation")
    with open(cm._DEBUG_LOG_PATH, encoding="utf-8") as fh:
        assert "[Test] keyring log isolation" in fh.read()
