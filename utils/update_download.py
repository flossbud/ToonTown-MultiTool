"""Download a release asset in the background, with progress and resume.

The file is written to ``<name>.part`` beside its final path and renamed only
once it is complete and checked, so a path without ``.part`` is always a
whole, verified file. A dropped connection keeps the partial file; the next
``start`` asks the server for the rest with an HTTP Range request and picks
up at the byte it stopped at.

Checks, in order: the byte count against the release asset's ``size``, then
the SHA-256 the release feed gives as the asset's ``digest``. A file with no
such digest is not offered (release_assets) and not downloaded (fetch).
"""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import stat
import sys
import tempfile
import time
from typing import Optional

from PySide6.QtCore import QObject, Signal

from utils import update_level, worker_output
from utils.gui_job import GuiJob

CHUNK = 64 * 1024
PROGRESS_INTERVAL_S = 0.1
CONNECT_TIMEOUT_S = 15
READ_TIMEOUT_S = 60

# Every release file is downloaded from here, over https, and nowhere else:
# an address the release feed gives for any other host is refused.
RELEASE_DOWNLOAD_PREFIX = "https://github.com/flossbud/ToonTown-MultiTool/releases/download/"


def is_release_asset_url(url) -> bool:
    """True for a release file of this project on GitHub. No "%": an
    encoded "..", "/" or "\\" would pass the plain checks and reach the
    server decoded."""
    return (isinstance(url, str) and url.startswith(RELEASE_DOWNLOAD_PREFIX)
            and ".." not in url and "\\" not in url and "%" not in url
            and not any(c.isspace() or ord(c) < 0x20 for c in url))


def release_assets(release: dict) -> list:
    """The release's files that may be downloaded: this project's release
    address (is_release_asset_url) and a SHA-256 to check them against
    (expected_sha256). Every release has carried one on every file since
    at least v0.7.0-alpha.4; a file without one is not offered."""
    return [a for a in (release.get("assets") or [])
            if isinstance(a, dict) and is_release_asset_url(a.get("browser_download_url"))
            and expected_sha256(a)]


# Why a download stopped.
REASON_NETWORK = "network"        # worth resuming
REASON_VERIFY = "verify"          # the bytes were wrong; the partial file is gone
REASON_DISK = "disk"              # could not write
REASON_CANCELLED = "cancelled"
REASON_ELEVATED = "elevated"      # this copy runs as administrator (update_level)
REASON_FOLDER = "folder"          # the download folder is a link or another user's


class FolderUnusable(OSError):
    """The download folder is not a plain folder of this user: nothing is
    listed, written or deleted there."""


FOLDER_LINE = ("[update] the download folder {path} is not used ({why}): nothing is "
               "listed, written or deleted there")
_FILE_ATTRIBUTE_REPARSE_POINT = 0x400
_FILE_ATTRIBUTE_DIRECTORY = 0x10
_ADMINISTRATORS = "S-1-5-32-544"
_SYSTEM = "S-1-5-18"
ADMIN_OWNED = "the Administrators group owns it"
OPEN_TO_OTHERS = "others could write in it"
SET_ASIDE_LINE = ("[update] the download folder {path} was made by a copy running as "
                  "administrator: set aside as {aside}, nothing in it used; a new one is made")
SET_ASIDE_OPEN_LINE = ("[update] the download folder {path} was open to other users: "
                       "set aside as {aside}, nothing in it used; a new one is made")
REMOVED_ASIDE_LINE = "[update] removed {n} download folder(s) set aside by {versions}"
NOT_REMOVED_ASIDE_LINE = "[update] a download folder set aside earlier could not be removed: {path}"
_ASIDE_RE = re.compile(r"^ttmt-update\.old-(?:(v[^/\\]+)-)?(\d+)$")
_said_unusable = False


def folder_problem(path: str) -> str:
    """Why ``path`` may not hold downloads, or "" when it is a plain folder
    (not a link or junction) that this user owns."""
    try:
        st = os.lstat(path)
    except OSError as e:
        return f"it cannot be read: {e.strerror}"
    if stat.S_ISLNK(st.st_mode) or (getattr(st, "st_file_attributes", 0)
                                    & _FILE_ATTRIBUTE_REPARSE_POINT):
        return "it is a link or a junction"
    if not stat.S_ISDIR(st.st_mode):
        return "it is not a folder"
    if sys.platform == "win32":
        # This user only. A folder owned by the Administrators group was
        # made by an elevated copy (dev elevated at every start for a
        # while), but its owner says who made it, not who can write in it:
        # download_dir sets it aside.
        owner, me = _owner_sid(path), _own_sid()
        if owner is None or me is None:
            return "its owner cannot be read"
        if owner == _ADMINISTRATORS:
            return ADMIN_OWNED
        if owner != me:
            return "another user owns it"
    elif st.st_uid != os.getuid():
        return "another user owns it"
    return ""


def _set_aside(path: str) -> str:
    """Rename ``path`` to the first free ``<path>.old-<version>-<n>``;
    nothing in it is read, listed or deleted. The version is this one's:
    once another version runs (an update installed), remove_set_aside takes
    it away. "" when it cannot be renamed, and never from a copy running as
    administrator."""
    if update_level.refused("setting the download folder aside"):
        return ""
    from utils.version import APP_VERSION
    for n in range(1, 100):
        aside = f"{path}.old-v{APP_VERSION}-{n}"
        if os.path.lexists(aside):
            continue
        try:
            os.rename(path, aside)
        except OSError:
            return ""
        return aside
    return ""


def _open_to_others(path: str) -> bool:
    """POSIX: the folder's mode has any bit beyond 0700 (others could write
    in it, or list it, while it was so): what is in it is not ours alone."""
    try:
        return bool(stat.S_IMODE(os.lstat(path).st_mode) & ~0o700)
    except OSError:
        return False


def _make_private(path: str) -> str:
    """POSIX: mode 0700 on the very folder just checked (opened without
    following a link, owner read again on the open handle). Why not, or ""."""
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags)
    except OSError as e:
        return f"it cannot be opened: {e.strerror}"
    try:
        st = os.fstat(fd)
        if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid():
            return "another user owns it"
        if stat.S_IMODE(st.st_mode) != 0o700:
            os.fchmod(fd, 0o700)
    except OSError as e:
        return f"it cannot be made private: {e.strerror}"
    finally:
        os.close(fd)
    return ""


class _WinFolder:
    """The Windows calls _make_private_win makes, on one open handle (tests
    put a fake in their place)."""

    def open(self, path: str):
        import win32file
        # READ_CONTROL | WRITE_DAC | FILE_READ_ATTRIBUTES; every sharing;
        # BACKUP_SEMANTICS (a folder) | OPEN_REPARSE_POINT (a link put there
        # is opened as itself, not followed).
        return win32file.CreateFile(path, 0x00020000 | 0x00040000 | 0x80, 0x7, None, 3,
                                    0x02000000 | 0x00200000, None)

    def attributes(self, handle) -> int:
        import win32file
        # The native call constructs timestamps. Make its C import visible to PyInstaller.
        import win32timezone  # noqa: F401
        return int(win32file.GetFileInformationByHandle(handle)[0])

    def owner(self, handle) -> str:
        import win32security
        sd = win32security.GetSecurityInfo(handle, win32security.SE_FILE_OBJECT,
                                           win32security.OWNER_SECURITY_INFORMATION)
        return win32security.ConvertSidToStringSid(sd.GetSecurityDescriptorOwner())

    def set_private(self, handle, sids) -> None:
        """A protected access list: full control for each of ``sids``, given
        on to what is made inside, nothing inherited from the parent."""
        import ntsecuritycon as con
        import win32security
        acl = win32security.ACL()
        for text in sids:
            acl.AddAccessAllowedAceEx(win32security.ACL_REVISION,
                                      con.OBJECT_INHERIT_ACE | con.CONTAINER_INHERIT_ACE,
                                      con.FILE_ALL_ACCESS,
                                      win32security.ConvertStringSidToSid(text))
        win32security.SetSecurityInfo(
            handle, win32security.SE_FILE_OBJECT,
            win32security.DACL_SECURITY_INFORMATION
            | win32security.PROTECTED_DACL_SECURITY_INFORMATION,
            None, None, acl, None)

    def close(self, handle) -> None:
        handle.Close()


def _make_private_win(path: str, api=None) -> str:
    """Windows: the access list of the very folder just checked (opened
    without following a link, owner read again on the handle) set at each
    use to this user, SYSTEM and Administrators, nothing inherited. That is
    POSIX's 0700, where root can always reach a folder too; Administrators
    stay so that an all-users Setup run with another account's consent can
    still read the installer. Why not, or ""."""
    api = api or _WinFolder()
    me = _own_sid()
    if me is None:
        return "its owner cannot be read"
    try:
        handle = api.open(path)
    except Exception as e:  # noqa: BLE001
        return f"it cannot be opened: {e}"
    try:
        attributes = api.attributes(handle)
        if attributes & _FILE_ATTRIBUTE_REPARSE_POINT:
            return "it is a link or a junction"
        if not attributes & _FILE_ATTRIBUTE_DIRECTORY:
            return "it is not a folder"
        if api.owner(handle) != me:
            return "another user owns it"
        api.set_private(handle, (me, _SYSTEM, _ADMINISTRATORS))
    except Exception as e:  # noqa: BLE001
        return f"it cannot be made private: {e}"
    finally:
        try:
            api.close(handle)
        except Exception:  # noqa: BLE001
            pass
    return ""


def _owner_sid(path: str):
    try:
        import win32security
        sd = win32security.GetFileSecurity(path, win32security.OWNER_SECURITY_INFORMATION)
        return win32security.ConvertSidToStringSid(sd.GetSecurityDescriptorOwner())
    except Exception:  # noqa: BLE001
        return None


def _own_sid():
    try:
        import win32api
        import win32con
        import win32security
        token = win32security.OpenProcessToken(win32api.GetCurrentProcess(),
                                               win32con.TOKEN_QUERY)
        sid = win32security.GetTokenInformation(token, win32security.TokenUser)[0]
        return win32security.ConvertSidToStringSid(sid)
    except Exception:  # noqa: BLE001
        return None


def download_dir() -> str:
    """Where update downloads live: one folder under the temp directory, so a
    partial file survives a restart of the app. Made private to this user
    at each use (Linux and macOS: mode 0700; Windows: an access list of
    this user, SYSTEM and Administrators, nothing inherited); used only
    while it is a plain folder this user owns (folder_problem): a link or
    junction put there would send every write and every delete of an
    update somewhere else. A folder whose files may not be ours alone is
    set aside once and a new one made: on Windows one the Administrators
    group owns (made by an elevated copy), on Linux and macOS one open to
    other users (made under umask 0 by an older version). Raises
    FolderUnusable, after one log line, when it may not be used."""
    global _said_unusable
    path = os.path.join(tempfile.gettempdir(), "ttmt-update")
    try:
        os.mkdir(path, 0o700)
    except FileExistsError:
        pass
    except OSError as e:
        raise FolderUnusable(f"{path}: {e.strerror}") from e
    why = folder_problem(path)
    if not why and sys.platform != "win32" and _open_to_others(path):
        why = OPEN_TO_OTHERS
    if why in (ADMIN_OWNED, OPEN_TO_OTHERS):
        aside = _set_aside(path)
        if aside:
            line = SET_ASIDE_LINE if why == ADMIN_OWNED else SET_ASIDE_OPEN_LINE
            worker_output.write(line.format(path=path, aside=aside))
            try:
                os.mkdir(path, 0o700)
            except OSError as e:
                raise FolderUnusable(f"{path}: {e.strerror}") from e
            why = folder_problem(path)
    if not why:
        why = _make_private_win(path) if sys.platform == "win32" else _make_private(path)
    if why:
        if not _said_unusable:
            _said_unusable = True
            worker_output.write(FOLDER_LINE.format(path=path, why=why))
        raise FolderUnusable(f"{path}: {why}")
    return path


def remove_set_aside(local_tag: str) -> int:
    """Remove the download folders that another version set aside
    (``ttmt-update.old-<version>-<n>``, and the older ``.old-<n>``): an
    update has installed since, and nothing will ever use them. Called at
    start. A link there is removed as a link; nothing is followed (rmtree
    does not go into a link or junction inside). Linux and macOS: only a
    folder this user owns. Returns how many went."""
    if update_level.refused("removing old download folders"):
        return 0
    temp = tempfile.gettempdir()
    try:
        names = os.listdir(temp)
    except OSError:
        return 0
    removed, versions = 0, set()
    for name in sorted(names):
        match = _ASIDE_RE.match(name)
        if match is None or match.group(1) == local_tag:
            continue
        path = os.path.join(temp, name)
        try:
            st = os.lstat(path)
            if sys.platform != "win32" and st.st_uid != os.getuid():
                continue
            if stat.S_ISLNK(st.st_mode) or (getattr(st, "st_file_attributes", 0)
                                            & _FILE_ATTRIBUTE_REPARSE_POINT):
                try:
                    os.unlink(path)
                except OSError:
                    os.rmdir(path)          # a junction or a link to a folder (Windows)
            elif stat.S_ISDIR(st.st_mode):
                shutil.rmtree(path)
            else:
                os.unlink(path)
        except OSError:
            print(NOT_REMOVED_ASIDE_LINE.format(path=path))
            continue
        removed += 1
        versions.add(match.group(1) or "an older version")
    if removed:
        print(REMOVED_ASIDE_LINE.format(n=removed, versions=", ".join(sorted(versions))))
    return removed


def asset_paths(asset: dict, out_dir: Optional[str] = None) -> tuple[str, str]:
    """(final path, partial path) for a release asset."""
    name = os.path.basename(asset.get("name") or "") or "download"
    final = os.path.join(out_dir or download_dir(), name)
    return final, final + ".part"


_DIGEST_RE = re.compile(r"sha256:([0-9a-fA-F]{64})")


def expected_sha256(asset: dict) -> str:
    """The SHA-256 the release gives for the file (lower-case hex), or ""
    when it gives none or not a whole one."""
    match = _DIGEST_RE.fullmatch(str(asset.get("digest") or ""))
    return match.group(1).lower() if match else ""


def partial_size(asset: dict, out_dir: Optional[str] = None) -> int:
    """Bytes already on disk for this asset (0 if none)."""
    try:
        final, partial = asset_paths(asset, out_dir)
    except FolderUnusable:
        return 0
    for path in (final, partial):
        try:
            return os.path.getsize(path)
        except OSError:
            continue
    return 0


def file_matches(path: str, asset: dict, *, cancelled=lambda: False) -> bool:
    """True if ``path`` is the whole asset: the right size and the SHA-256
    the release gives. Never without that SHA-256."""
    want = expected_sha256(asset)
    if not want:
        return False
    try:
        size = os.path.getsize(path)
    except OSError:
        return False
    expected = int(asset.get("size") or 0)
    if expected > 0 and size != expected:
        return False
    if cancelled():
        return False
    sha = hashlib.sha256()
    try:
        with open(path, "rb") as fh:
            while not cancelled():
                block = fh.read(1024 * 1024)
                if not block:
                    break
                if cancelled():
                    return False
                sha.update(block)
    except OSError:
        return False
    return not cancelled() and sha.hexdigest() == want


def _total_from_content_range(value: str) -> int:
    # "bytes 100-999/1000"
    try:
        return int(value.rsplit("/", 1)[1])
    except (IndexError, ValueError):
        return 0


def fetch(asset: dict, *, out_dir: Optional[str] = None, on_progress=None,
          cancelled=lambda: False, session=None) -> tuple[Optional[str], str]:
    """Download ``asset`` to its final path, resuming a partial file.

    Returns (path, "") on success or (None, reason). Blocking: run it on a
    worker thread. ``on_progress(received, total)`` is called at most about
    ten times a second; ``cancelled()`` is polled between chunks.
    """
    if update_level.refused("the download", log=worker_output.write):
        return None, REASON_ELEVATED
    import requests

    url = asset.get("browser_download_url")
    if not url:
        return None, REASON_NETWORK
    if not is_release_asset_url(url):
        worker_output.write("[update] not downloaded: not a release file of this project")
        return None, REASON_VERIFY
    if not expected_sha256(asset):
        worker_output.write(f"[update] not downloaded: the release gives no checksum for "
                            f"{os.path.basename(str(asset.get('name') or '')) or url}")
        return None, REASON_VERIFY
    try:
        final, partial = asset_paths(asset, out_dir)
    except FolderUnusable:
        return None, REASON_FOLDER
    expected = int(asset.get("size") or 0)
    if file_matches(final, asset, cancelled=cancelled):
        if on_progress:
            size = os.path.getsize(final)
            on_progress(size, size)
        return final, ""

    if cancelled():
        return None, REASON_CANCELLED
    try:
        have = os.path.getsize(partial)
    except OSError:
        have = 0
    if expected > 0 and have > expected:
        have = 0                          # not this asset's partial file
    http = session or requests
    headers = {"Range": f"bytes={have}-"} if have > 0 else {}
    try:
        with http.get(url, stream=True, headers=headers,
                      timeout=(CONNECT_TIMEOUT_S, READ_TIMEOUT_S)) as response:
            if cancelled():
                return None, REASON_CANCELLED
            if response.status_code == 416 and have > 0:
                # Nothing left to send: the partial file is already whole.
                return _finish(final, partial, asset, cancelled)
            response.raise_for_status()
            if response.status_code == 206:
                total = _total_from_content_range(
                    response.headers.get("Content-Range", "")) or expected
                mode = "ab"
            else:
                # The server ignored the range: start again from the top.
                total = int(response.headers.get("Content-Length") or 0) or expected
                have = 0
                mode = "wb"
            received = have
            last = 0.0
            # requests' own errors are OSErrors too: only opening and writing
            # the file count as a disk failure, the stream is caught below.
            if cancelled():
                return None, REASON_CANCELLED
            try:
                # Quit never joins the daemon. Keep every received byte on
                # disk even when a short last chunk precedes a blocked read.
                fh = open(partial, mode, buffering=0)
            except OSError:
                return None, REASON_DISK
            with fh:
                for chunk in response.iter_content(chunk_size=CHUNK):
                    if cancelled():
                        return None, REASON_CANCELLED
                    if not chunk:
                        continue
                    try:
                        # Never append another chunk after a short write.
                        if fh.write(chunk) != len(chunk):
                            return None, REASON_DISK
                    except OSError:
                        return None, REASON_DISK
                    received += len(chunk)
                    now = time.monotonic()
                    if on_progress and now - last >= PROGRESS_INTERVAL_S:
                        last = now
                        on_progress(received, total)
    except requests.RequestException:
        return None, REASON_NETWORK
    if cancelled():
        return None, REASON_CANCELLED
    if on_progress:
        on_progress(received, total or received)
    if expected > 0 and received < expected:
        return None, REASON_NETWORK       # the stream ended early: resumable
    return _finish(final, partial, asset, cancelled)


def _finish(final: str, partial: str, asset: dict, cancelled) -> tuple[Optional[str], str]:
    if cancelled():
        return None, REASON_CANCELLED
    verified = file_matches(partial, asset, cancelled=cancelled)
    if cancelled():
        return None, REASON_CANCELLED
    if not verified:
        try:
            os.unlink(partial)
        except OSError:
            pass
        return None, REASON_VERIFY
    try:
        os.replace(partial, final)
    except OSError:
        return None, REASON_DISK
    return final, ""


def discard(asset: dict, out_dir: Optional[str] = None) -> None:
    """Remove this asset's downloaded and partial files."""
    if update_level.refused("removing the download"):
        return
    try:
        paths = asset_paths(asset, out_dir)
    except FolderUnusable:
        return
    for path in paths:
        try:
            os.unlink(path)
        except OSError:
            pass


def _download(stop, asset, out_dir):
    try:
        return fetch(asset, out_dir=out_dir, cancelled=stop.is_set,
                     on_progress=lambda n, total: worker_output.report((n, total)))
    except Exception as error:
        return None, f"{REASON_NETWORK}: {error}"


class UpdateDownloader(QObject):
    """One download at a time, on its own thread.

    progress(received, total), finished(path), failed(reason). ``reason`` is
    one of the REASON_ constants (network failures may carry detail after a
    colon). After ``failed`` with a network reason, ``start`` again resumes.
    """

    progress = Signal(int, int)
    finished = Signal(str)
    failed = Signal(str)

    def __init__(self, parent=None, out_dir: Optional[str] = None):
        super().__init__(parent)
        self._out_dir = out_dir
        self._job = GuiJob(self, "update-download")
        self._job.message.connect(self._on_progress)
        self._job.finished.connect(self._on_done)

    def is_running(self) -> bool:
        return self._job.busy

    def start(self, asset: dict) -> bool:
        """Begin, or resume, downloading one release file."""
        return self._job.start(_download, dict(asset), self._out_dir)

    def _on_progress(self, data) -> None:
        self.progress.emit(*data)

    def _on_done(self, result) -> None:
        path, reason = result or (None, REASON_NETWORK)
        if path:
            self.finished.emit(path)
        elif not reason.startswith(REASON_CANCELLED):
            self.failed.emit(reason)

    def shutdown(self) -> None:
        """Detach immediately. The partial file stays for the next run."""
        self._job.shutdown()
