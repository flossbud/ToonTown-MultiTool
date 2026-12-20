"""Remove an account by its stable id from all damaged account lists."""

from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
import json
import os
import stat
import tempfile


class _OpenTempName:
    """Check ownership when replace or cleanup resolves the shared name."""

    def __init__(self, file):
        self.file = file

    def __fspath__(self):
        if not os.path.samestat(os.fstat(self.file.fileno()), os.lstat(self.file.name)):
            raise FileNotFoundError("Another writer replaced the temporary file")
        return self.file.name


@contextmanager
def atomic_account_file(path, *, fixed_temp=False):
    """Never expose a partial account file or rewrite through an existing link."""
    if fixed_temp:
        # A legacy password file needs a known name for crash recovery.
        # Exclusive creation refuses an existing file, including a symlink.
        temp = open(os.fspath(path) + ".tmp", "xb", opener=lambda p, flags: os.open(p, flags, 0o600))
    else:
        temp = tempfile.NamedTemporaryFile(mode="wb", delete=False,
                                          dir=os.path.dirname(path), suffix=".tmp")
    with temp as out:
        source = _OpenTempName(out) if fixed_temp else temp.name
        try:
            yield out
            out.flush()
            os.fsync(out.fileno())
            if not fixed_temp:  # Windows needs the ordinary list file closed.
                out.close()
            os.replace(source, path)
        except BaseException:
            # Windows cannot unlink an open list file. The fixed Linux
            # name still needs its descriptor to check for another writer.
            if not fixed_temp:
                with suppress(OSError):
                    out.close()
            with suppress(OSError):
                os.unlink(source)
            raise


def write_accounts(path, accounts):
    with atomic_account_file(path) as out:
        out.write(json.dumps(accounts, indent=4).encode("utf-8"))


def _clean_copy(path, account_id):
    info = os.lstat(path)
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
            or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise OSError("Unsafe recovery file")
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
                 | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0))
    with os.fdopen(fd, "rb") as source:
        if not os.path.samestat(info, os.fstat(fd)):
            raise OSError("Recovery file changed")
        try:
            records = json.load(source)
        except (ValueError, RecursionError):
            records = None

    # A cut-off file may still contain the username. With no usable id
    # there is no way to tell which account an entry belongs to.
    keep = []
    if isinstance(records, list):
        keep = [row for row in records if isinstance(row, dict)
                and isinstance(row.get("id"), str) and row["id"].strip()
                and row["id"] != account_id]
    if not keep:
        os.unlink(path)
        return "deleted"
    if len(records) != len(keep):
        write_accounts(path, keep)
        return "updated"
    return "unchanged"


@dataclass
class CopyCleanup:
    updated: int = 0
    deleted: int = 0
    unchecked: bool = False
    blocked_files: list[str] = field(default_factory=list, repr=False)

    @property
    def failed(self) -> int:
        return len(self.blocked_files) + int(self.unchecked)

    def remove(self, recovery, account_id):
        try:
            # The first save may itself make a copy containing this id.
            recovery.before_save()
            folder, name = os.path.split(recovery.path)
            names = os.listdir(folder)
        except OSError:
            self.unchecked = True
            return
        for filename in names:
            if not os.path.normcase(filename).startswith(name + ".damaged"):
                continue
            try:
                result = _clean_copy(os.path.join(folder, filename), account_id)
            except (OSError, ValueError, RecursionError):
                self.blocked_files.append(filename)
                continue
            if result == "deleted":
                self.deleted += 1
            elif result == "updated":
                self.updated += 1
