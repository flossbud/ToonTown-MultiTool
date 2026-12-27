"""Read the two desktop slices without loading code or relying on the host OS.

The command and chained pointer formats here occur in the stock wheels
with deployment targets at or below the floors. Reject a new format until
it can be reviewed against both versions of dyld.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from struct import iter_unpack, unpack, unpack_from
import sys

CPUS = {0x1000007: "x86_64", 0x100000C: "arm64"}
LOAD = 12
WEAK = 0x80000018
RPATH = 0x8000001C
CHAINED = 0x80000034
# SEGMENT_64, DYSYMTAB, ID_DYLIB, LOAD_DYLINKER, UUID, CODE_SIGNATURE,
# DYLD_INFO_ONLY, FUNCTION_STARTS, MAIN, DATA_IN_CODE, SOURCE_VERSION, EXPORTS_TRIE
KNOWN = {0x19, 0xB, 0xD, 0xE, 0x1B, 0x1D, 0x80000022, 0x26, 0x80000028,
         0x29, 0x2A, 0x80000033}


@dataclass
class Slice:
    minimum: tuple = ()
    libraries: list = field(default_factory=list)
    weak: set = field(default_factory=set)
    rpaths: list = field(default_factory=list)
    symbols: tuple = ()
    fixups: tuple = ()
    exports: set = field(default_factory=set)
    imports: set = field(default_factory=set)
    objc: bool = False


def headers(data, count):
    result = Slice(objc=b"__objc_" in data)
    pos = 0
    for _ in range(count):
        cmd, size = unpack_from("<II", data, pos)
        if size < 8 or pos + size > len(data):
            raise ValueError("invalid command size")
        if cmd in (LOAD, WEAK, RPATH):
            start = pos + unpack_from("<I", data, pos + 8)[0]
            name = data[start:data.index(b"\0", start, pos + size)].decode()
            if cmd == RPATH:
                result.rpaths.append(name)
            else:
                result.libraries.append(name)
                if cmd == WEAK:
                    result.weak.add(name)
        elif cmd in (0x24, 0x32):  # VERSION_MIN_MACOSX, BUILD_VERSION
            if cmd == 0x32 and unpack_from("<I", data, pos + 8)[0] != 1:
                raise ValueError("wrong platform")
            value = unpack_from("<I", data, pos + (12 if cmd == 0x32 else 8))[0]
            if result.minimum or not value:
                raise ValueError("ambiguous deployment stamp")
            result.minimum = (value >> 16, value >> 8 & 255, value & 255)
        elif cmd == 2:
            result.symbols = unpack_from("<4I", data, pos + 8)
        elif cmd == CHAINED:
            result.fixups = unpack_from("<II", data, pos + 8)
        elif cmd not in KNOWN:
            raise ValueError(f"unreviewed load command {cmd:#x}")
        pos += size
    if not result.minimum:
        raise ValueError("missing deployment stamp")
    if not result.symbols:
        raise ValueError("missing symbol table")
    return result


def chained(data):
    version, starts, imports, names, count, fmt, encoding = unpack_from("<7I", data)
    if version or encoding or fmt not in (1, 3):
        raise ValueError("new chained fixup format")
    nseg = unpack_from("<I", data, starts)[0]
    for i in range(nseg):
        segment = unpack_from("<I", data, starts + 4 * (i + 1))[0]
        if segment and unpack_from("<H", data, starts + segment + 6)[0] != 6:
            raise ValueError("new chained fixup pointer type")
    for i in range(count):
        if fmt == 1:
            value = unpack_from("<I", data, imports + i * 4)[0]
            ordinal, weak, offset = value & 255, value & 256, value >> 9
        else:
            value = unpack_from("<Q", data, imports + i * 16)[0]
            ordinal, weak, offset = value & 65535, value & 65536, value >> 32
            if ordinal >= 65533:
                ordinal -= 65280
        yield ordinal, data[names + offset:data.index(b"\0", names + offset)].decode(), bool(weak)


def _read_slice(handle, start):
    handle.seek(start)
    magic, cpu, _, _, count, size, _, _ = unpack("<8I", handle.read(32))
    if magic != 0xFEEDFACF or cpu not in CPUS:
        raise ValueError("unexpected Mach-O architecture")
    image = headers(handle.read(size), count)
    table, n, strings, length = image.symbols
    handle.seek(start + strings)
    pool = handle.read(length)
    handle.seek(start + table)

    def record(ordinal, name, weak):
        if 0 < ordinal <= len(image.libraries):
            library = image.libraries[ordinal - 1]
        elif ordinal == 254:  # dynamic_lookup in Python extension modules
            library = ""
        else:
            raise ValueError(f"unrecognised provider {ordinal} for {name}")
        image.imports.add((library, name, weak or library in image.weak))

    for index, typ, _, desc, _ in iter_unpack("<IBBHQ", handle.read(n * 16)):
        if typ & 0xE0 or not typ & 1:  # debug or local symbol
            continue
        name = pool[index:pool.index(0, index)].decode()
        if typ & 0x0E:
            image.exports.add(name)
        else:
            record(desc >> 8, name, bool(desc & 0x40))
    if image.fixups:
        offset, size = image.fixups
        handle.seek(start + offset)
        for item in chained(handle.read(size)):
            if item[0] == 253:  # BIND_SPECIAL_DYLIB_WEAK_LOOKUP (weak coalescing)
                continue
            record(*item)
    return CPUS[cpu], image


def read(path):
    with path.open("rb") as stream:
        magic = stream.read(4)
        if magic == b"\xca\xfe\xba\xbe":
            count = unpack(">I", stream.read(4))[0]
            if count != 2:
                raise ValueError(f"expected two slices in {path}")
            offsets = [unpack(">5I", stream.read(20))[2] for _ in range(2)]
        elif magic == b"\xcf\xfa\xed\xfe":
            offsets = [0]
        elif magic in (b"\xca\xfe\xba\xbf", b"\xce\xfa\xed\xfe"):
            raise ValueError(f"unreviewed Mach-O format in {path}")
        else:
            return {}
        try:
            images = dict(_read_slice(stream, offset) for offset in offsets)
        except ValueError as exc:
            raise ValueError(f"{path}: {exc}") from exc
        if len(images) != len(offsets):
            raise ValueError(f"duplicate slice in {path}")
        return images


def compare(left, right):
    def inventory(root):
        return {(p.relative_to(root), p.readlink() if p.is_symlink() else None)
                for p in root.rglob("*") if p.is_symlink() or p.is_file()}

    diff = inventory(left) ^ inventory(right)
    if diff:
        raise ValueError(f"Different Intel and arm64 inventories: {sorted(str(p) for p, _ in diff)[:12]}")


if __name__ == "__main__":
    compare(Path(sys.argv[1]), Path(sys.argv[2]))
