"""Inspect the finished Linux one-file program, before either wrapper ships."""

import argparse
import os
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

LIMITS = {"GLIBC": (2, 34), "GLIBCXX": (3, 4, 29), "CXXABI": (1, 3, 13)}
REQUIRED = {"bootloader", "libpython3.12.so.1.0", "libQt6Core.so.6",
            "libQt6WebEngineCore.so.6", "QtWebEngineProcess", "libqxcb.so",
            "libxcb-cursor.so.0"}  # not on a stock Ubuntu desktop


def readelf(path):
    return subprocess.check_output(["readelf", "-W", "-h", "-n", "-V", "-d", "-S", path],
                                   env=dict(os.environ, LC_ALL="C"), text=True, errors="replace")


def reports(binary, archive):
    yield "bootloader", readelf(binary)
    # Inspect by file magic, including data files. No archive entry ever
    # supplies a filesystem path and no inspected program needs to run.
    with TemporaryDirectory() as folder:
        image = Path(folder) / "image"
        for entry in archive.toc:
            data = archive.extract(entry)
            if data.startswith(b"\x7fELF"):
                image.write_bytes(data)
                yield entry, readelf(image)


def inspect_elf(name, text):
    if not (re.search(r"Class:\s+ELF64\b", text) and re.search(r"Machine:.*X86-64\b", text)):
        raise ValueError(f"{name} is not an x86-64 ELF")
    if (Path(name).name == "libpython3.12.so.1.0"
            and re.search(r"\]\s+\.(?:rela?\.)?z?debug_", text)):
        raise ValueError(f"{name} still contains debug sections")
    versions = {}
    imports = text.partition("Version needs section")[2]
    for abi, number in re.findall(r"Name: (GLIBCXX|GLIBC|CXXABI)_([^\s]+)", imports):
        if not re.fullmatch(r"\d+(?:\.\d+)*", number):
            raise ValueError(f"{name} requires unrecognised {abi}_{number}")
        value = tuple(map(int, number.split(".")))
        if value > LIMITS[abi]:
            raise ValueError(f"{name} requires {abi}_{number}")
        versions[abi] = max(versions.get(abi, ()), value)

    # "ISA used" can include runtime-dispatched code. Only "needed" is
    # mandatory. Qt plugins carry a second architecture field in their note.
    levels = set()
    for needed in re.findall(r"x86 ISA needed: (.*)", text):
        levels.update(re.findall(r"x86-64-[\w-]+", needed))
    for level in re.findall(r"qt-project!.*description data: 01 06 .. (..)", text):
        tier = int(level, 16) & 0x7f
        if tier > 2:
            raise ValueError(f"{name} needs Qt CPU level {level}")
        levels.add("x86-64-v2" if tier == 2 else "x86-64-baseline")
    if levels - {"x86-64-baseline", "x86-64-v2"}:
        raise ValueError(f"{name} requires {sorted(levels)}")
    print(name, *(k + "_" + ".".join(map(str, v)) for k, v in sorted(versions.items())),
          ",".join(sorted(levels)) or "no ISA note")
    return versions, set(re.findall(r"\(NEEDED\).*?\[(.*?)\]", text))


def host_packages(needed, files):
    providers = {}
    path = Path(__file__).resolve().parents[1] / "packaging/linux-sonames.txt"
    for line in path.read_text().splitlines():
        if line and not line.startswith("#"):
            package, *libraries = line.split()
            for library in libraries:
                providers[library] = package
    if files & providers.keys():
        raise ValueError(f"Bundled host libraries {sorted(files & providers.keys())}")
    unknown = needed - providers.keys()
    if unknown:
        raise ValueError(f"Missing bundled library or unknown host dependency {sorted(unknown)}")
    for library in sorted(needed):
        print(library, "->", providers[library])
    # build-deb.sh supplies the versioned libc6 requirement itself.
    return {providers[name] for name in needed} - {"libc6"}


def audit(entries):
    files, needed, highest = set(), set(), {}
    for name, text in entries:
        versions, imports = inspect_elf(name, text)
        files.add(Path(name).name)
        needed.update(imports)
        for abi, value in versions.items():
            highest[abi] = max(highest.get(abi, ()), value)
    if REQUIRED - files:
        raise ValueError(f"Missing required files {sorted(REQUIRED - files)}")
    if highest.get("GLIBC") != LIMITS["GLIBC"]:
        raise ValueError(f"Expected GLIBC_2.34 in the finished binary, found {highest}")
    print("Highest required versions", highest)
    # QtNetwork dlopens OpenSSL 3 on Linux. The plugin has no DT_NEEDED
    # entry for it. See PyInstaller's _collect_qtnetwork_openssl_linux.
    if "libqopensslbackend.so" in files:
        needed.update({"libcrypto.so.3", "libssl.so.3"})
    return host_packages(needed - files, files)


if __name__ == "__main__":
    from PyInstaller.archive.readers import CArchiveReader

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("program", type=Path)
    parser.add_argument("--runtime", action="store_true", help="check the AppImage runtime itself")
    args = parser.parse_args()
    program = args.program
    if args.runtime:
        inspect_elf("AppImage", readelf(program))
        raise SystemExit(0)

    packages = sorted(audit(reports(program, CArchiveReader(str(program)))))
    print("Debian runtime packages", *packages)
    program.with_name("linux-libraries.txt").write_text(" ".join(packages) + "\n")
