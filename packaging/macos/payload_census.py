"""Audit stock wheels and the relocated universal app against the floor SDKs."""
from __future__ import annotations

import csv
from functools import lru_cache
from pathlib import Path
import sys

from payload_macho import CPUS, read

HERE = Path(__file__).parent
FLOORS = {"legacy": "12.1", "current": "14.4"}
VERSIONS = {"legacy": "6.9.3", "current": "6.12.1"}
SYSTEM = ("/System/Library/", "/usr/lib/")


def rows(filename):
    with (HERE / filename).open(encoding="utf-8") as stream:
        yield from csv.DictReader(stream, delimiter="\t")


EXCEPTIONS = {row["wheel_path"]: row for row in rows("current-exceptions.tsv")}
WEAK = {(r["pyside"], r["wheel_path"], arch, r["provider"], r["weak_symbol"])
        for r in rows("unresolved-weak.tsv") for arch in r["architectures"].split(",")}


class SDK:
    """Read Apple's text stubs, including umbrella reexports and ObjC names."""
    def __init__(self, root):
        self.root = root
        self.symbols = {}
        self.reexports = {}

    def load(self, name):
        import yaml
        stub = self.root / (name.lstrip("/").removesuffix(".dylib") + ".tbd")
        if not stub.is_file():
            return
        text = stub.read_text().replace("--- !tapi-tbd", "---")
        for doc in yaml.load_all(text, Loader=yaml.CSafeLoader):
            for cpu in CPUS.values():
                target = cpu + "-macos"
                if target not in doc["targets"]:
                    continue
                key = cpu, doc["install-name"]
                exported = self.symbols.setdefault(key, set())
                for block in doc.get("exports", []) + doc.get("reexports", []):
                    if target not in block["targets"]:
                        continue
                    for group in ("symbols", "weak-symbols", "thread-local-symbols"):
                        exported.update(block.get(group, []))
                    for label, group in (("CLASS", "classes"), ("METACLASS", "classes"),
                                         ("IVAR", "ivars"), ("EHTYPE", "eh-types")):
                        exported.update("_OBJC_" + label + "_$_" + symbol
                                        for symbol in block.get("objc-" + group, []))
                for group in doc.get("reexported-libraries", []):
                    if target in group["targets"]:
                        self.reexports.setdefault(key, set()).update(group["libraries"])

    @lru_cache(None)
    def exports(self, cpu, name):
        todo, seen, result = [name], set(), set()
        while todo:
            library = todo.pop()
            if library in seen:
                continue
            seen.add(library)
            key = cpu, library
            if key not in self.symbols:
                self.load(library)
            result.update(self.symbols.get(key, ()))
            todo.extend(self.reexports.get(key, ()))
        return result


def check_minimum(name, cpu, floor, minimum, objc):
    if minimum <= tuple(map(int, floor.split("."))) + (0,):
        return False
    row = EXCEPTIONS.get(name)
    version = ".".join(map(str, minimum))
    if not row or row["SDK"] != floor or row["min_" + cpu] != version:
        raise ValueError(f"{cpu} unexpected stamp {version} on {name} for {floor}")
    if objc and row["objc_reason"] in ("", "-"):
        raise ValueError(f"missing Objective-C review for {name}")
    return True


def check_imports(required, available, name):
    missing = required - available
    if missing:
        raise ValueError(f"missing symbols on {name}: {sorted(missing)[:6]}")


def images(root):
    result = {}
    for path in sorted(root.rglob("*")):
        if path.is_symlink() or not path.is_file() or path.suffix == ".a":
            continue
        obj = read(path)
        if obj:
            if set(obj) != set(CPUS.values()):
                raise ValueError(f"missing architecture in {path}")
            result[path.relative_to(root).as_posix()] = obj
    if not result:
        raise ValueError(f"no binaries found in {root}")
    return result


def system_check(files, name, sdks, *, stock=False):
    # Run once on the entire stock wheel and again for every shipped file.
    # Require exact equality for both exception inventories per architecture.
    high, missing = set(), set()
    version = VERSIONS.get(name, "shared")
    base = FLOORS.get(name, "12.1")
    sdk = sdks[base]
    for path, both in files.items():
        floor = "12.0" if path == "MacOS/ToonTownMultiTool" else base
        for cpu, obj in both.items():
            required = set()
            for lib in obj.libraries:
                if lib.startswith(SYSTEM) and lib not in obj.weak and not sdk.exports(cpu, lib):
                    raise ValueError(f"{path} needs unavailable {lib} on {floor}")
            for lib, symbol, weak in obj.imports:
                if not lib.startswith(SYSTEM):
                    continue
                if not weak:
                    required.add((lib, symbol))
                if symbol not in sdk.exports(cpu, lib):
                    if weak:
                        missing.add((version, path, cpu, lib, symbol))
                    else:
                        raise ValueError(f"{path} needs {symbol} in {lib} on {cpu} {floor}")
            if check_minimum(path, cpu, floor, obj.minimum, obj.objc):
                high.add((path, cpu))
                row = EXCEPTIONS[path]
                if row["result"] != "PASS" or int(row["required_" + cpu]) != len(required):
                    raise ValueError(f"{path} changed Apple imports for {cpu}")
    expected_high = {(p, cpu) for p in EXCEPTIONS if stock or p in files
                     for cpu in CPUS.values()} if name == "current" else set()
    expected_weak = {key for key in WEAK if key[0] == version and (stock or key[1] in files)}
    if high != expected_high or missing != expected_weak:
        raise ValueError(f"{name} changed high stamps {sorted(high ^ expected_high)[:4]} "
                         f"or unresolved weak symbols {sorted(missing ^ expected_weak)[:5]}")
    print(f"{name} {base}: {len(files)} images x 2, {len(high)} reviewed high slices, "
          f"{len(missing)} reviewed weak uses", flush=True)


def _provider(path, lib, obj, files):
    """Resolve wheel-relative load commands inside this payload only."""
    from posixpath import dirname, normpath

    def local(value):
        return normpath(value.replace("@loader_path", dirname(path)))

    if lib.startswith("@rpath/"):
        for prefix in obj.rpaths:
            candidate = local(prefix + "/" + lib[len("@rpath/"):])
            if candidate in files:
                return candidate
    elif lib.startswith("@loader_path/") and local(lib) in files:
        return local(lib)
    raise ValueError(f"{path} cannot resolve {lib} within this payload ({obj.rpaths})")


def check_links(files, shared, sdks, name):
    """Check the actual provider, not a union of both Qt distributions."""
    sdk = sdks[FLOORS.get(name, "12.1")]
    for cpu in CPUS.values():
        python = shared["Frameworks/libpython3.12.dylib"][cpu].exports
        # PyObjC extensions also use dynamic_lookup for Cocoa APIs.
        dynamic = set(python)
        for key in ("AppKit", "CoreServices", "CoreFoundation", "CoreGraphics",
                    "Foundation", "CoreText"):
            base = "A" if key != "AppKit" else "C"
            dynamic.update(sdk.exports(cpu, f"/System/Library/Frameworks/{key}.framework/Versions/{base}/{key}"))
        for path, both in files.items():
            obj = both[cpu]
            for lib in set(obj.libraries) | {""}:
                if lib.startswith(SYSTEM):
                    continue
                if lib:
                    provider = _provider(path, lib, obj, files)
                    available = files[provider][cpu].exports
                else:
                    available = dynamic
                required = {sym for source, sym, weak in obj.imports if source == lib and not weak}
                check_imports(required, available, f"{cpu} {path} -> {lib or 'dynamic lookup'}")
