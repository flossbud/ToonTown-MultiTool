import importlib
import os
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("TTMT_NO_VENV_REEXEC", "1")
os.environ.setdefault("PYTHON_KEYRING_BACKEND", "keyring.backends.null.Keyring")


def test_card_dim_overlay_module_gone():
    with pytest.raises(ModuleNotFoundError):
        importlib.import_module("tabs.multitoon._card_dim_overlay")


def _source_files(root):
    """The repo's tracked files: git ls-files in a checkout; in a copy made by
    git archive (no .git, which is how the suite runs from a clean copy)
    every file there is a tracked one, so walk it."""
    import subprocess
    probe = subprocess.run(["git", "-C", root, "ls-files", "-z"],
                           capture_output=True, text=True)
    if probe.returncode == 0:
        return [os.path.join(root, f) for f in probe.stdout.split("\0") if f]
    files = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames
                       if d not in (".git", "__pycache__", ".pytest_cache")]
        files.extend(os.path.join(dirpath, f) for f in filenames)
    return files


def test_no_references_remain():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    this = os.path.abspath(__file__)
    files = _source_files(root)
    assert any(f.endswith(os.path.join("tabs", "multitoon", "_tab.py")) for f in files), \
        "the search must see the source tree"
    hits = []
    for path in files:
        if os.path.abspath(path) == this or not os.path.isfile(path):
            continue
        try:
            with open(path, "rb") as f:
                data = f.read()
        except OSError:
            continue
        if b"\0" in data[:4096]:
            continue    # binary, as git grep -I skips it
        if b"CardDimOverlay" in data:
            hits.append(os.path.relpath(path, root))
    assert hits == [], f"stray overlay refs: {hits}"
