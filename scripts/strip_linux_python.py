"""Remove standalone CPython's debug sections before PyInstaller collects it."""

import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory


def _metadata(path):
    # Compare the complete dynamic symbol and tag tables (including SONAME
    # and ordered NEEDED entries) and every note. The pinned build has no
    # GNU build ID. Adding one is as much a change as losing one.
    report = subprocess.check_output(
        ["readelf", "--wide", "--dyn-syms", "--dynamic", "--notes", path],
        env=dict(os.environ, LC_ALL="C"))
    if not all(field in report for field in (b"'.dynsym'", b"(SONAME)", b"(NEEDED)")):
        raise ValueError("Incomplete libpython metadata")
    return report


def strip_debug(library):
    before = _metadata(library)
    with TemporaryDirectory(dir=library.parent) as tmp:
        candidate = Path(tmp) / library.name
        subprocess.run(["objcopy", "--strip-debug", library, candidate], check=True)
        if _metadata(candidate) != before:
            raise ValueError("Stripping libpython changed its dynamic symbols, tags or notes")
        print(f"{library.name} debug strip: {library.stat().st_size} -> "
              f"{candidate.stat().st_size} bytes, dynamic symbols, tags and notes unchanged")
        candidate.replace(library)


if __name__ == "__main__":
    strip_debug(Path(sys.argv[1]))
