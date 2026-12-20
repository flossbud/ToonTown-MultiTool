"""Only hex outfit IDs may participate in portrait requests and file names."""
import json
from pathlib import Path
from unittest.mock import Mock

import pytest

from utils import rendition_poses
from utils.render_prefetcher import RenderPrefetcher
from utils.rollcall import glowup_toon
from utils.toon_render_store import ToonRenderStore


@pytest.mark.parametrize("dna", ["abc", "74001234\n", "f" * 257, "ab/bcdef", "7400?abc", None, 12345678])
def test_invalid_dna_never_requests_a_render_or_builds_a_path(tmp_path, dna):
    opener = Mock()
    with pytest.raises(rendition_poses.DownloadError, match="client"):
        rendition_poses.download_pose(dna, "portrait", opener=opener)
    assert glowup_toon.fetch_render(dna, opener=opener) == (b"", glowup_toon.NO_DNA)
    opener.assert_not_called()
    store = ToonRenderStore(str(tmp_path / "cache"), poses=("portrait",))
    with pytest.raises(ValueError):
        store.path_for("ttr", "Flippy", dna, "portrait")
    assert not store.mark_landed("ttr", "Flippy", dna, "portrait")
    assert not store.missing_poses("ttr", "Flippy", dna)
    assert not (tmp_path / "cache").exists()


def test_discovery_and_remembered_outfits_skip_invalid_dna(qapp, tmp_path):
    store = ToonRenderStore(str(tmp_path / "cache"), poses=("portrait",))
    pool = Mock()
    pf = RenderPrefetcher(store, executor=pool)
    outfit = ("ttr", "Flippy", "74001234/sub")
    pf.discovered(*outfit)
    pf.sweep([outfit])
    assert not store.import_flat_cache(str(tmp_path), [outfit])
    pool.submit.assert_not_called()
    assert store.lookup("ttr", "Flippy", "portrait") is None
    assert not (tmp_path / "cache").exists()


def test_old_cache_returns_the_placeholder_without_a_request(qapp, tmp_path, monkeypatch):
    monkeypatch.setenv("TTMT_CONFIG_DIR", str(tmp_path))
    fetcher = rendition_poses.RenditionPoseFetcher()
    executor = Mock()
    monkeypatch.setattr(fetcher, "_executor", executor)
    results = []
    fetcher.pose_ready.connect(lambda *result: results.append(result))
    dna = "bad/entry"
    fetcher.request(dna, "portrait")
    qapp.processEvents()
    assert results == [(dna, "portrait", None)]
    executor.submit.assert_not_called()
    assert fetcher.cached_pixmap(dna, "portrait") is None
    with pytest.raises(ValueError):
        fetcher._path_for(dna, "portrait")


def test_stored_dna_is_checked_before_read_or_invalidation(tmp_path):
    store = ToonRenderStore(str(tmp_path / "cache"), poses=("portrait",))
    manifest = Path(store.toon_dir("ttr", "Flippy")) / "manifest.json"
    folder = tmp_path / "other"
    folder.mkdir()
    picture = folder / "portrait.png"
    picture.write_bytes(b"\x89PNG\r\n\x1a\n" + bytes(64))
    data = json.loads(manifest.read_text())
    data["current"] = str(folder)
    manifest.write_text(json.dumps(data))
    assert store.lookup("ttr", "Flippy", "portrait") is None
    assert store.invalidate("ttr", "Flippy") is None
    assert picture.exists()


def test_unusable_directory_name_does_not_abort_import_or_delivery(qapp, tmp_path, monkeypatch):
    store = ToonRenderStore(str(tmp_path / "cache"), poses=("portrait",))
    pool = Mock()
    pf = RenderPrefetcher(store, executor=pool)
    outfit = ("ttr", "Flippy", "7" * 256)  # valid hex, longer than some filesystems permit
    monkeypatch.setattr(store, "path_for", Mock(side_effect=OSError("name too long")))
    assert not store.import_flat_cache(str(tmp_path), [outfit])
    pf.discovered(*outfit)
    pf._on_result(*outfit, "portrait", b"data", None)
    assert store.lookup("ttr", "Flippy", "portrait") is None
