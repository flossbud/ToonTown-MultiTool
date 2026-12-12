"""Nothing is downloaded or run without the SHA-256 the release gives.

Before, a release file with no digest was checked by its size alone, on
every path (area 2 finding 4; S11.4). Every release since at least
v0.7.0-alpha.4 has a sha256 digest on every file, so a file without one
is not offered: the update sheet then opens the release page, as it does
for a release with no installer. fetch and file_matches refuse one too,
for any caller that does not come through the offer.
"""
from __future__ import annotations

import hashlib

import pytest

from utils import update_checker, update_download as dl

PREFIX = "https://github.com/flossbud/ToonTown-MultiTool/releases/download/"
DATA = b"setup bytes " * 32
GOOD = "sha256:" + hashlib.sha256(DATA).hexdigest()


def _asset(digest=GOOD, name="ToonTownMultiTool-Setup-v2.4.0.exe"):
    a = {"name": name, "browser_download_url": PREFIX + "v2.4.0/" + name, "size": len(DATA)}
    if digest is not None:
        a["digest"] = digest
    return a


BAD_DIGESTS = [None, "", "sha256:", "sha256:abc", "sha256:" + "g" * 64,
               "md5:" + "a" * 32, "sha1:" + "a" * 40, GOOD + "00", " " + GOOD]


@pytest.mark.parametrize("digest", BAD_DIGESTS)
def test_a_file_without_a_real_sha256_is_not_offered(digest):
    release = {"assets": [_asset(digest), _asset(GOOD, "other.deb")]}
    assert [a["name"] for a in dl.release_assets(release)] == ["other.deb"]


def test_a_file_with_one_is_offered():
    assert dl.release_assets({"assets": [_asset()]}) == [_asset()]
    assert dl.expected_sha256(_asset("sha256:" + "AB" * 32)) == "ab" * 32


@pytest.mark.parametrize("digest", BAD_DIGESTS)
def test_fetch_refuses_it_before_the_network(monkeypatch, tmp_path, capsys, digest):
    monkeypatch.setattr("utils.update_level.elevated", lambda: False)
    monkeypatch.setattr("requests.get", lambda *a, **k: pytest.fail("asked"))
    assert dl.fetch(_asset(digest), out_dir=str(tmp_path)) == (None, dl.REASON_VERIFY)
    assert ("[update] not downloaded: the release gives no checksum for "
            "ToonTownMultiTool-Setup-v2.4.0.exe") in capsys.readouterr().out


@pytest.mark.parametrize("digest", BAD_DIGESTS)
def test_a_file_of_the_right_size_does_not_match_without_one(tmp_path, digest):
    path = tmp_path / "s.exe"
    path.write_bytes(DATA)
    assert dl.file_matches(str(path), _asset(digest)) is False
    assert dl.file_matches(str(path), _asset()) is True


def test_the_check_offers_no_installer_without_one(monkeypatch):
    monkeypatch.setattr("utils.version.APP_VERSION", "2.3.0")
    monkeypatch.setattr("utils.build_info.build_number", lambda: 400)
    monkeypatch.setattr("utils.build_info.is_source_run", lambda: False)

    class Store(dict):
        def set(self, k, v):
            self[k] = v

    class Resp:
        status_code = 200

        def raise_for_status(self):
            pass

        def json(self):
            return [{"tag_name": "v2.4.0", "draft": False, "body": "", "html_url": "",
                     "assets": [_asset(None)]}]

    monkeypatch.setattr("requests.get", lambda *a, **k: Resp())
    result = update_checker._perform_check(Store(), manual=True)
    assert result["kind"] == "update" and result["info"]["assets"] == []
