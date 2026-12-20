"""
Machine-bound encrypted credential storage (v2).

Credentials are now stored in the OS-native credential store (e.g. Secret Service
on Linux, Keychain on macOS, Credential Locker on Windows) via the `keyring` library.

The metadata (order, labels, usernames) is kept in a plain JSON config,
while the sensitive part (passwords) is stored in the keyring keyed by a UUID.
"""

from __future__ import annotations

import os
import json
import stat
import time
import uuid
import threading
from collections.abc import Callable
from datetime import datetime
import sys
from utils.account_recovery import CopyCleanup, atomic_account_file, write_accounts
from utils.native_keyring import NATIVE_STORE, keyring
from utils import worker_output

if sys.platform == "linux":
    try:
        from utils import kwallet_jeepney as _kwallet_jeepney  # noqa: F401  (registers subclass)
    except Exception:
        _kwallet_jeepney = None
else:
    _kwallet_jeepney = None

from utils.models import AccountCredential
from utils.settings_recovery import SettingsRecovery

# Total storage cap across BOTH games. The launch tab enforces a per-game
# ceiling of 16 (MAX_PER_GAME); with two games that is up to 32 accounts total.
MAX_ACCOUNTS = 32

# An account's login, as the launcher shows it. "failed" is persisted in
# accounts.json (key LOGIN_FAILED_KEY, present only while true, with the
# server's own words under LOGIN_FAILED_REASON_KEY when it gave any); "saved"
# and "none" are read from the keyring.
LOGIN_SAVED = "saved"
LOGIN_FAILED = "failed"
LOGIN_NONE = "none"
LOGIN_FAILED_KEY = "login_failed"
# Present (true) while the account deliberately has no saved password: added
# without one, or its password cleared ("keep in keyring" off, Forget login,
# a Corporate Clash account that signs in by token). A read then skips the
# walk through every other keyring backend, which only exists to recover a
# password some other backend saved. Removed when a password is saved.
NO_SAVED_PASSWORD_KEY = "no_saved_password"
# Passwordless Clash accounts can still have a launcher token. Older rows
# lack this marker, so the keyring must confirm their token removal.
NO_SAVED_TOKEN_KEY = "no_saved_token"
LOGIN_FAILED_REASON_KEY = "login_failed_reason"
_LOGIN_FAILED_REASON_MAX = 300

# Per-item timeout for the one-time darwin legacy->vault migration reads/deletes.
# Generous because each un-migrated item may show a one-time macOS Keychain ACL
# prompt at this calm post-gate moment (decoupled from any game login).
_MACOS_MIGRATION_TIMEOUT = 30.0

# How long one keyring call of "Clear stored credentials" or "Delete account"
# may take. A wallet that locked itself again since the start shows its unlock
# prompt on the first of them, and the player needs time to answer it: this is
# the time the start-up probe gives that same prompt (run_probe's default).
# The first call that runs past it ends the keyring work of that clear or
# delete (the rest is reported as not removed), so one clear waits for it once,
# not once per account. It never switches the keyring off for the session: a
# wallet showing its prompt is slow, not broken.
REMOVAL_TIMEOUT_S = 45.0

# Why a login could not be removed, as the window says it ("<name>: <why>.").
NOT_REMOVED_NO_SERVICE = "no keyring service is available"
NOT_REMOVED_NO_ANSWER = "the keyring did not answer"
NOT_REMOVED_UNREACHABLE = "the keyring could not be reached"
NOT_REMOVED_UNCONFIRMED = "the keyring could not read back the login"
NOT_REMOVED_STILL_THERE = "it was still there after deleting"
NOT_REMOVED_VAULT = "the vault is locked or damaged"
NOT_REMOVED_COPIES = "a copy of the account list could not be cleaned up"
NOT_CHECKED_COPIES = "copies of the account list could not be checked"
LINKED_V1 = "another copy of the old password file exists"
NOT_REMOVED_V1 = "the old credentials.enc file could not be updated"
NOT_REMOVED_FILE = "the account list could not be saved"
ACCOUNT_FILE_ERRORS = (NOT_CHECKED_COPIES, NOT_REMOVED_COPIES, NOT_REMOVED_FILE)


class RemovalReport:
    """What a clear or a delete removed, and what it could not.

    tokens       account id -> the Corporate Clash launcher token that was
                 stored for it and is now removed, for /revoke_self.
    not_removed  account id -> why removal failed or could not be confirmed.
                 An empty id denotes the legacy file as a whole on Clear.
    copies       recovery copies updated, deleted and failures (delete only).
    unread       ids whose launcher token could not be read before it was
                 removed: it is gone from this computer but cannot be revoked.
    no_keyring   no keyring service answered during removal. An earlier
                 session may still have stored a login.
    needs_confirmation  Delete or Forget stopped before changing anything.
                 Only a missing keyring can be accepted by the player.
    account_id   the affected account id for Delete or Forget.
    """

    def __init__(self):
        self.account_id = ""
        self.needs_confirmation = False
        self.unreadable_v1 = False
        self.no_keyring = False
        self.copies = CopyCleanup()
        self.tokens: dict[str, str] = {}
        self.not_removed: dict[str, str] = {}
        self.unread: list[str] = []

    @property
    def complete(self) -> bool:
        return not self.not_removed

    @property
    def account_only_remains(self) -> bool:
        """Deletion removed the login but could not remove the list entry."""
        return self.not_removed.get(self.account_id) in ACCOUNT_FILE_ERRORS

    def note(self, account_id: str, reason: str | None) -> None:
        if reason and account_id not in self.not_removed:
            self.not_removed[account_id] = reason

    def failure_log(self) -> str:
        """Only a positive read-back establishes that a login is still saved."""
        groups = {}
        for account_id, why in self.not_removed.items():
            if why in ACCOUNT_FILE_ERRORS:
                state = "{} still listed"
            elif why == NOT_REMOVED_STILL_THERE:
                state = "{} still stored"
            else:
                state = "removal could not be confirmed for {}"
            groups.setdefault(state, []).append(f"{account_id[:8]}: {why}" if account_id else why)
        return "; ".join(f"{state.format(len(entries))} ({'; '.join(entries)})"
                         for state, entries in groups.items())


class _RemovalCalls:
    """The keyring calls of one clear or delete, each on its own thread with
    REMOVAL_TIMEOUT_S. Unlike _try_keyring_call it is not stopped by an
    earlier failed probe (the wallet may answer now) and never marks the
    keyring unusable. After one call runs out of time, the later ones are not
    made ("skipped")."""

    def __init__(self, timeout: float):
        self.timeout = timeout
        self.stalled = False
        self.no_keyring = False

    def __call__(self, func, *args):
        """("ok", value), ("missing", None) for an entry that is not there,
        ("nokeyring", None), ("error", exc), ("timeout", None) or
        ("skipped", None)."""
        if self.stalled:
            return "skipped", None
        result: dict = {}
        done = threading.Event()

        def _run():
            try:
                result["value"] = func(*args)
            except Exception as e:  # noqa: BLE001
                result["error"] = e
            finally:
                done.set()

        threading.Thread(target=_run, daemon=True, name="ttmt-keyring-remove").start()
        if not done.wait(self.timeout):
            self.stalled = True
            _dbg(f"[Credentials] removal: keyring {getattr(func, '__name__', 'call')} "
                 f"did not answer in {self.timeout:g} s; the rest of this removal is not tried")
            return "timeout", None
        error = result.get("error")
        if error is None:
            return "ok", result.get("value")
        from keyring.errors import NoKeyringError, PasswordDeleteError
        if isinstance(error, NoKeyringError):
            self.no_keyring = True
            return "nokeyring", None
        if func is keyring.delete_password and isinstance(error, PasswordDeleteError):
            return "missing", None
        if func is keyring.get_password and any(
                p in str(error).lower() for p in ("not found", "no item", "does not exist", "no such")):
            return "missing", None
        _dbg(f"[Credentials] removal: keyring {getattr(func, '__name__', 'call')} raised "
             f"{type(error).__name__}")
        return "error", error


def _remove_keyring_entry(calls: _RemovalCalls, service: str, account_id: str) -> str | None:
    """Delete one keyring entry and read it back. None when it is gone (or
    no service is available this session, recorded on calls), else why not."""
    deleted, _ = calls(keyring.delete_password, service, account_id)
    if deleted == "nokeyring":
        return None
    if deleted in ("timeout", "skipped"):
        return NOT_REMOVED_NO_ANSWER
    read, value = calls(keyring.get_password, service, account_id)
    if read == "nokeyring":
        # The delete reached a backend. An absent read-back service cannot
        # turn its refusal into permission to abandon this entry.
        return NOT_REMOVED_UNREACHABLE if deleted == "error" else NOT_REMOVED_UNCONFIRMED
    if read == "missing":
        return None
    if read in ("timeout", "skipped"):
        return NOT_REMOVED_NO_ANSWER
    if read == "error":
        return NOT_REMOVED_UNREACHABLE if deleted == "error" else NOT_REMOVED_UNCONFIRMED
    return NOT_REMOVED_STILL_THERE if value else None


def _macos_keep_legacy() -> bool:
    """When ``TTMT_VAULT_KEEP_LEGACY=1``, migration copies secrets into the vault
    but leaves the legacy macOS Keychain items in place as a recovery fallback
    (they are never read once the vault has the secret, so they cause no prompts).
    Off by default: migration moves (copy-then-delete). Intended for the first
    live validation, so real passwords stay recoverable until the vault is
    trusted."""
    return os.environ.get("TTMT_VAULT_KEEP_LEGACY") == "1"

# Always-on diagnostic log. Writes to a file independent of stdout/console
# state, so issues inside PyInstaller --noconsole builds (e.g. AppImage) can
# still be diagnosed after-the-fact.
from utils.build_flavor import config_dir as _config_dir, keyring_service, cc_token_service
_DEBUG_LOG_PATH = os.path.join(_config_dir(), "keyring-debug.log")
_DEBUG_LOG_LOCK = threading.Lock()
_DEBUG_LOG_MAX_BYTES = 256 * 1024  # rotate past 256 KiB
_DEBUG_LOG_CALLBACK = None


def set_debug_log_callback(cb):
    """Register an optional tee for credential diagnostics (e.g. in-app logger)."""
    global _DEBUG_LOG_CALLBACK
    _DEBUG_LOG_CALLBACK = cb


def _dbg(msg: str):
    """Write a diagnostic message to stdout (if available), the debug file,
    and any registered tee callback. Never raises."""
    # In a startup probe the GUI owns stdout, the file and the Qt callback.
    if worker_output.report(msg):
        return
    try:
        print(msg)
    except Exception:
        pass
    append_probe_log(msg)
    cb = _DEBUG_LOG_CALLBACK
    if cb is not None:
        try:
            cb(msg)
        except Exception:
            pass


def append_probe_log(msg: str):
    """File only. Shutdown can save pending lines without calling UI code."""
    try:
        with _DEBUG_LOG_LOCK:
            os.makedirs(os.path.dirname(_DEBUG_LOG_PATH), exist_ok=True)
            if os.path.exists(_DEBUG_LOG_PATH):
                try:
                    if os.path.getsize(_DEBUG_LOG_PATH) > _DEBUG_LOG_MAX_BYTES:
                        os.replace(_DEBUG_LOG_PATH, _DEBUG_LOG_PATH + ".1")
                except OSError:
                    pass
            with open(_DEBUG_LOG_PATH, "a", encoding="utf-8") as f:
                f.write(f"[{datetime.now():%Y-%m-%d %H:%M:%S.%f}] {msg}\n")
    except Exception:
        pass


class CredentialsManager:
    """Manages TTR and Corporate Clash account credentials (up to 16 per game)
    using the system keyring."""

    def __init__(self):
        import sys
        _dbg(f"[CredentialsManager] Init. frozen={getattr(sys, 'frozen', False)} "
             f"meipass={getattr(sys, '_MEIPASS', None)} python={sys.version.split()[0]} "
             f"platform={sys.platform} session={os.getenv('XDG_SESSION_TYPE', '')} "
             f"desktop={os.getenv('XDG_CURRENT_DESKTOP', '')} "
             f"dbus={'set' if os.getenv('DBUS_SESSION_BUS_ADDRESS') else 'unset'}")
        config_dir = _config_dir()
        os.makedirs(config_dir, exist_ok=True)
        os.chmod(config_dir, 0o700)
        self._path = os.path.join(config_dir, "accounts.json")
        self.recovery = SettingsRecovery(self._path)
        self._fallback_path = os.path.join(config_dir, "passwords_fallback.json")
        self._accounts: list[dict] = []
        self._fallback_passwords: dict[str, tuple[str, float]] = {}  # id -> (password, timestamp)
        self._fallback_max_age = 3600  # 1 hour max in-memory retention
        self._fallback_lock = threading.Lock()
        # Accounts whose in-memory password was put there on purpose, to be
        # used and never written to the keyring (hold_password_for_session).
        self._session_only: set[str] = set()
        self._use_keyring = True
        self._keyring_missing = False
        self._probe_complete = False
        self._legacy_fallback_deleted = False
        self._deferred_v1_migration = False
        self._primary_backend_name = None
        self._move_lock = threading.Lock()
        # A delete, Forget or Clear must never race a migration using an
        # earlier snapshot of credentials.enc. Never wait on the GUI thread.
        self._v1_lock = threading.Lock()
        self._closing = threading.Event()
        self._change_callbacks: list[Callable[[], None]] = []  # subscribers fired on add/delete/clear_passwords

        # macOS credential vault (darwin only). On Linux/Windows both handles
        # stay None and the vault module is never imported, so every accessor
        # below falls straight through to the existing keyring path unchanged.
        self._macos_vault = None
        self._macos_vault_fallback = None
        self._VaultState = None
        self._VaultError = None
        # Darwin launch-unlock outcome for the UI (inert on Linux/Windows).
        # "pending" until the biometric gate resolves on the probe worker
        # thread; then one of "unlocked" | "denied" | "none" | "corrupt".
        # Guarded by a small lock because it is set off the worker thread and
        # read from the UI thread.
        self._macos_unlock_state = "pending"
        self._macos_unlock_lock = threading.Lock()
        if sys.platform == "darwin":
            self._init_macos_vault()

        self._cleanup_legacy_fallback_file()
        self._remove_v1_temp(config_dir)
        self._remove_v1_leftover(config_dir)

        self._migrate_from_v1(config_dir)
        self._load()
        _dbg(f"[CredentialsManager] Loaded {len(self._accounts)} accounts from {self._path}")

    # ── Change notifications ───────────────────────────────────────────────

    def on_change(self, callback: Callable[[], None]) -> None:
        """Register a callback fired after add_account / delete_account /
        reorder_game / clear_passwords (every saved login went). Callbacks
        take no arguments. Exceptions inside callbacks
        are caught and logged, never propagated.

        Mirrors SettingsManager.on_change so KeymapTab and other consumers
        can subscribe to account-roster changes without a Qt signal.
        """
        self._change_callbacks.append(callback)

    def _emit_change(self) -> None:
        for cb in self._change_callbacks:
            try:
                cb()
            except Exception as e:
                _dbg(f"[CredentialsManager] on_change callback raised: {e}")

    # ── Persistence ────────────────────────────────────────────────────────

    @staticmethod
    def _read_v1(path):
        import base64
        from cryptography.fernet import Fernet
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

        # Recreate get_machine_key logic inline for migration
        machine_id = ""
        for candidate in ("/etc/machine-id", "/var/lib/dbus/machine-id"):
            try:
                with open(candidate, "r") as f:
                    machine_id = f.read().strip()
                    break
            except FileNotFoundError:
                continue
        if not machine_id:
            machine_id = os.uname().nodename
            try:
                with open("/proc/sys/kernel/random/boot_id", "r") as f:
                    machine_id += f.read().strip()
            except FileNotFoundError:
                pass

        uid = str(os.getuid())
        material = f"{machine_id}:{uid}".encode()

        # NOTE: The v1 key comes from /etc/machine-id (readable by every
        # user) and the uid, with a static salt: anyone who can read the
        # file can open it. So the file must not outlive the migration:
        # once every password reads back from the keyring and
        # accounts.json holds the accounts, it is overwritten and removed
        # (a credentials.enc.migrated an older version left is removed at
        # start, and by Clear). v2 stores passwords in the OS keyring with
        # no file-based encryption at all.
        kdf = PBKDF2HMAC(
            algorithm=hashes.SHA256(),
            length=32,
            salt=b"toontown-multitool-v1-cred-salt",
            iterations=480_000,
        )
        key = base64.urlsafe_b64encode(kdf.derive(material))
        cipher = Fernet(key)
        if not stat.S_ISREG(os.stat(path).st_mode):
            raise OSError("Legacy file must resolve to a regular file")
        with open(path, "rb") as f:
            encrypted = f.read()
        data = json.loads(cipher.decrypt(encrypted))
        # The original ciphertext's namespace and row number determine the
        # wallet slot, even for duplicates or a write interrupted before save.
        if isinstance(data, list):
            source = uuid.uuid5(uuid.NAMESPACE_OID, encrypted.decode("ascii"))
            rows = data
        else:
            source, rows = uuid.UUID(data["source"]), data["rows"]
        if not isinstance(rows, list) or not all(row is None or isinstance(row, dict) for row in rows):
            raise ValueError("Invalid v1 account list")
        return cipher, source, rows

    @staticmethod
    def _v1_present(path: str, *, remove_empty=True) -> bool:
        """Remove only an empty file or a completed zero overwrite left by
        an interrupted migration. Check the entire file before unlinking."""
        try:
            info = os.lstat(path)
        except FileNotFoundError:
            return False
        if stat.S_ISLNK(info.st_mode):
            try:
                os.stat(path)
            except FileNotFoundError:
                return False
            return True
        if not stat.S_ISREG(info.st_mode):
            raise OSError("Unsafe legacy file")
        if info.st_nlink != 1:
            # Like a symlink, allow migration but never unlink as empty.
            return True
        with open(path, "rb") as source:
            while chunk := source.read(65536):
                if any(chunk):
                    return True
        if not remove_empty:
            return False
        if not os.path.samestat(info, os.lstat(path)):
            raise OSError("Legacy file changed")
        os.unlink(path)
        return False

    def _remove_v1_login(self, account_id: str, *, check_only=False) -> bool | None:
        """Retire a published row before deleting its account or forgetting it.
        None means preserve an unreadable original and warn. False means a
        readable copy could still restore this login, so the operation stops.
        Keep the original namespace and an empty slot for stable row ids."""
        if sys.platform != "linux":
            return True
        # Only v1 moves use UUIDv5. Other rows never need the file or lock.
        try:
            if uuid.UUID(account_id).version != 5:
                return True
        except (ValueError, AttributeError, TypeError):
            return True
        path = os.path.join(os.path.dirname(self._path), "credentials.enc")
        if not self._v1_lock.acquire(blocking=False):
            return False
        try:
            if not self._v1_present(path, remove_empty=not check_only):
                return True
            from cryptography.fernet import InvalidToken
            try:
                cipher, source, rows = self._read_v1(path)
            except (InvalidToken, ValueError, TypeError, AttributeError, KeyError, RecursionError) as exc:
                # Only an undecodable file can be left for manual removal.
                # An I/O failure could let this login migrate again later.
                _dbg(f"[Credentials] v1 read failed: {type(exc).__name__}")
                return None
            if check_only:
                return True
            for index, row in enumerate(rows):
                if row is not None and str(uuid.uuid5(source, str(index))) == account_id:
                    rows[index] = None
                    data = json.dumps({"source": str(source), "rows": rows}).encode()
                    with atomic_account_file(path, fixed_temp=True) as out:
                        out.write(cipher.encrypt(data))
                    break
            return True
        except Exception as exc:  # read or rewrite failed
            _dbg(f"[Credentials] v1 removal failed: {type(exc).__name__}")
            return False
        finally:
            self._v1_lock.release()

    def _migrate_from_v1(self, config_dir):
        old_path = os.path.join(config_dir, "credentials.enc")
        try:
            if not self._v1_present(old_path) or sys.platform == "win32":
                return
        except OSError as exc:
            _dbg(f"[Credentials] v1 file unavailable: {type(exc).__name__}")
            return

        if not self.keyring_available:
            self._deferred_v1_migration = True
            _dbg("[CredentialsManager] Keyring unavailable or probe pending; deferring v1 credential migration.")
            return

        _dbg("[CredentialsManager] Migrating credentials from v1 to keyring...")

        try:
            _, source, old_accounts = self._read_v1(old_path)
            ids = []
            saved = {a.get("id") for a in self._accounts}
            for index, acc in enumerate(old_accounts):
                if acc is None:  # a login removed before migration finished
                    continue
                account_id = str(uuid.uuid5(source, str(index)))
                ids.append(account_id)
                if account_id in saved:
                    continue
                with self._move_lock:
                    if self._closing.is_set():
                        return
                    if not self._move_v1_login(account_id, acc):
                        _dbg("[CredentialsManager] v1 login not confirmed; retrying next start.")
                        return

            if ids and not self._saved_ids_include(ids):
                return
            if self._shred(old_path):
                _dbg("[CredentialsManager] Migration successful. The v1 file is overwritten and removed.")
            else:
                _dbg("[CredentialsManager] Migration successful, but the v1 file could not be removed.")

            self._deferred_v1_migration = False

        except Exception as e:
            _dbg(f"[CredentialsManager] Failed to migrate v1 credentials: {type(e).__name__}")

    def _move_v1_login(self, account_id, acc):
        """Publish one login atomically before starting the next one."""
        row = {"id": account_id, "label": acc.get("label", ""),
               "username": acc.get("username", "")}
        self.recovery.before_save()
        password = acc.get("password", "")
        if password:
            self._set_password(account_id, password)
            if not self._password_is_stored(account_id, password):
                self._delete_password(account_id)
                return False
        try:
            write_accounts(self._path, [*self._accounts, row])
        except Exception:
            if password:
                self._delete_password(account_id)
            raise
        self._accounts.append(row)
        return True

    def _load(self):
        accounts = self.recovery.load(list)
        self._accounts = [a for a in accounts
                          if isinstance(a, dict) and isinstance(a.get("id", ""), str)]
        self.recovery.skipped_entries(len(accounts) - len(self._accounts))

    def _save(self):
        try:
            self.recovery.before_save()
            with open(self._path, "w") as f:
                json.dump(self._accounts, f, indent=4)
            # Restrict file permissions
            os.chmod(self._path, 0o600)
        except Exception as e:
            _dbg(f"[CredentialsManager] Failed to save accounts: {e}")

    def _cleanup_legacy_fallback_file(self):
        if os.path.exists(self._fallback_path):
            self._legacy_fallback_deleted = self._shred(self._fallback_path)
            if not self._legacy_fallback_deleted:
                _dbg("[CredentialsManager] Failed to delete legacy fallback password store")
        else:
            self._legacy_fallback_deleted = False

    @staticmethod
    def _shred(path: str, *, report=None) -> bool:
        """Overwrite a regular file with zeros, then remove it. True when it
        is gone. (On a copy-on-write file system such as btrfs the zeros go
        to new blocks; the removal is what counts.)"""
        try:
            info = os.lstat(path)
            if report is not None and (stat.S_ISLNK(info.st_mode) or
                                       (stat.S_ISREG(info.st_mode) and info.st_nlink > 1)):
                # Clear removes this name, leaving the player's backup alone.
                report.note("v1-link", LINKED_V1)
            if stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
                with open(path, "r+b") as f:
                    f.write(b"\x00" * info.st_size)
                    f.flush()
                    os.fsync(f.fileno())
        except OSError:
            # Directory permissions may allow deletion even when opening
            # or overwriting the file is forbidden.
            pass
        try:
            os.remove(path)
            return True
        except FileNotFoundError:
            return True
        except Exception as e:  # noqa: BLE001
            _dbg(f"[CredentialsManager] could not remove {os.path.basename(path)}: {type(e).__name__}")
            return False

    @staticmethod
    def _remove_v1_temp(config_dir: str) -> bool:
        """An interrupted rewrite always leaves the original intact. Unlink
        the temporary name without opening or overwriting a link target."""
        try:
            os.unlink(os.path.join(config_dir, "credentials.enc.tmp"))
        except FileNotFoundError:
            pass
        except OSError as exc:
            _dbg(f"[Credentials] cannot remove credentials.enc.tmp: {type(exc).__name__}")
            return False
        return True

    def _remove_v1_leftover(self, config_dir: str) -> None:
        """credentials.enc.migrated: what older versions left after the v1
        migration (renamed, not removed). Its accounts are in the keyring
        since then, and it opens with what anyone can read on this machine."""
        path = os.path.join(config_dir, "credentials.enc.migrated")
        if os.path.lexists(path) and self._shred(path):
            _dbg("[CredentialsManager] Removed credentials.enc.migrated (left by an older version).")

    def _remove_v1_files(self, report: RemovalReport) -> bool:
        """Clear covers every legacy password, even if the file cannot be
        decrypted. Only single-account removal needs to read the other rows."""
        config_dir = os.path.dirname(self._path)
        self._deferred_v1_migration = False
        removed = self._remove_v1_temp(config_dir)
        for name in ("credentials.enc.migrated", "credentials.enc"):
            if not self._shred(os.path.join(config_dir, name), report=report):
                removed = False
        return removed

    def _password_is_stored(self, account_id: str, password: str) -> bool:
        """The password reads back from where it is kept between sessions
        (the keyring, or the vault on macOS), not only from this session's
        memory."""
        if self._macos_vault is not None:
            try:
                return self._macos_vault.get_password(account_id) == password
            except Exception:  # noqa: BLE001
                return False
        if not self._use_keyring:
            return False
        ok, value = self._try_keyring_call(keyring.get_password, keyring_service(), account_id, timeout=1.5)
        return bool(ok) and value == password

    def _saved_ids_include(self, ids) -> bool:
        try:
            with open(self._path, "r") as f:
                saved = {a.get("id") for a in json.load(f)}
        except (OSError, ValueError, AttributeError):
            return False
        return set(ids) <= saved

    def _init_macos_vault(self) -> None:
        """Wire up the macOS credential vault (darwin only).

        Normal darwin: the vault is the primary secret store. Kill switch
        (``TTMT_MACOS_VAULT=0``): no primary vault, but a read-only fallback so
        secrets that already moved into the vault are still reachable via the
        legacy path. Any import/construction failure degrades to the legacy
        keyring path rather than breaking construction.
        """
        try:
            from utils.macos_credential_vault import MacOSCredentialVault, VaultState, VaultError
        except Exception as e:
            _dbg(f"[CredentialsManager] macOS vault unavailable ({type(e).__name__}); using legacy keyring path.")
            return
        self._VaultState = VaultState
        self._VaultError = VaultError
        try:
            if os.environ.get("TTMT_MACOS_VAULT") == "0":
                self._macos_vault = None
                self._macos_vault_fallback = MacOSCredentialVault()
                _dbg("[CredentialsManager] macOS vault kill switch (TTMT_MACOS_VAULT=0): legacy writes, vault read-fallback.")
            else:
                self._macos_vault = MacOSCredentialVault()
                self._macos_vault_fallback = None
                _dbg("[CredentialsManager] macOS credential vault active (primary store).")
        except Exception as e:
            self._macos_vault = None
            self._macos_vault_fallback = None
            _dbg(f"[CredentialsManager] macOS vault construction failed ({type(e).__name__}); using legacy keyring path.")

    def run_probe(self, timeout: float = 45.0) -> bool:
        """
        Probe the keyring from a background thread.

        Two-step: read the probe key, then write it if it doesn't exist yet.
        Either step forces the wallet unlock dialog (if the wallet is locked),
        giving the user up to `timeout` seconds to respond. Once the wallet is
        open it stays open for the session, so subsequent _get_password calls
        (which use a short 1.5s timeout) succeed without re-prompting.
        """
        if self._closing.is_set():
            return False
        if self._macos_vault is not None:
            # Darwin: the launch-time "probe" is the single biometric gate plus a
            # vault load and the one-time legacy migration. No keyring probe. The
            # UI re-triggers a gate simply by re-running this on the worker.
            return self._macos_unlock()
        _dbg(f"[Credentials] Probe start: selected={type(keyring.get_keyring()).__module__}."
             f"{type(keyring.get_keyring()).__name__} timeout={timeout}")
        # Step 1: read the probe key. Forces wallet unlock if key exists.
        ok, value = self._try_keyring_call(
            keyring.get_password, keyring_service(), "__ttmt_probe__", timeout=timeout
        )
        if self._closing.is_set():
            return False
        _dbg(f"[Credentials] Probe step1 (get): ok={ok} value={'present' if value else 'none/empty'}")
        if not ok:
            self._use_keyring = False
            self._probe_complete = True
            _dbg("[CredentialsManager] Keyring unavailable/unresponsive; passwords will not be saved between sessions.")
            return False

        if value is None:
            # Probe key doesn't exist yet — write it. Writing to a locked wallet
            # forces the unlock dialog, so this serves the same purpose as a read
            # on an existing key. After this, the wallet is open for the session.
            ok, _ = self._try_keyring_call(
                keyring.set_password, keyring_service(), "__ttmt_probe__", "1", timeout=timeout
            )
            _dbg(f"[Credentials] Probe step2 (set): ok={ok}")
            if not ok:
                # Write failed — user likely dismissed the unlock dialog.
                self._use_keyring = False
                self._probe_complete = True
                _dbg("[CredentialsManager] Keyring write failed (wallet dismissed?); passwords will not be saved between sessions.")
                return False

        if self._closing.is_set():
            return False
        self._wake_kwallet_if_relevant(timeout)
        self._use_keyring = True
        self._keyring_missing = False
        self._probe_complete = True
        self._primary_backend_name = self._detect_primary_backend_name()
        _dbg(f"[Credentials] Probe complete: primary_backend={self._primary_backend_name}")
        if self._deferred_v1_migration:
            self.run_deferred_v1_migration()
        return True

    def run_deferred_v1_migration(self):
        if not self._deferred_v1_migration or not self._v1_lock.acquire(blocking=False):
            return
        try:
            if self._deferred_v1_migration and self.keyring_available and not self._closing.is_set():
                self._migrate_from_v1(os.path.dirname(self._path))
        finally:
            self._v1_lock.release()

    def finish_moves(self):
        """Stop between logins. Only an active move gets up to two seconds.

        The wallet and biometric prompts are outside the lock. Neither move
        calls the UI or waits for log delivery. Probe diagnostics go to an
        unbounded queue that the GUI can drain after this returns.
        """
        if self._closing.is_set():
            return
        self._closing.set()
        if self._move_lock.acquire(timeout=2.0):
            self._move_lock.release()

    # ── macOS launch-unlock (darwin only) ───────────────────────────────────

    def _set_macos_unlock_state(self, state: str) -> None:
        with self._macos_unlock_lock:
            self._macos_unlock_state = state

    @property
    def macos_unlock_state(self) -> str:
        """Read-only view of the darwin launch-unlock outcome for the UI:
        "pending" | "unlocked" | "denied" | "none" | "corrupt". Always
        "pending" (and unused) on Linux/Windows."""
        with self._macos_unlock_lock:
            return self._macos_unlock_state

    def _emit_vault_stamp(self, unlock: str, migrated: int) -> None:
        """Startup stamp (running-code proof). Emitted via ``_dbg`` (which always
        prints), so live-validation can grep it. The format is stable - do not
        reflow: ``[Vault] mode=<...> accounts=<N> unlock=<...> migrated=<M>``."""
        _dbg(f"[Vault] mode=adhoc-keyfile accounts={len(self._accounts)} "
             f"unlock={unlock} migrated={migrated}")

    def _macos_unlock(self) -> bool:
        """Darwin launch-unlock orchestrator (runs on the keyring probe
        BACKGROUND thread, so a blocking system auth dialog is fine here).

        Runs the SINGLE biometric gate (Touch ID / Apple Watch / Mac password),
        loads the vault on success, runs the one-time legacy->vault migration,
        emits the startup stamp, and records the outcome in
        ``self._macos_unlock_state``. Never prompts when nothing is saved and
        never raises out of the probe worker.
        """
        migrated = 0

        # Hard requirement: never gate when nothing may be saved.
        if not self.macos_secret_may_exist():
            self._macos_vault.load()
            self._set_macos_unlock_state("none")
            self._emit_vault_stamp("none", migrated)
            return True

        # A secret may exist -> exactly one auth prompt.
        try:
            from services import macos_biometric_gate as gate
            result = gate.authenticate("Unlock your ToonTown MultiTool accounts")
        except Exception as e:
            # Import/call failure is treated like a failed gate: never crash the
            # probe worker, leave the vault NOT_LOADED, show the locked UI.
            _dbg(f"[Vault] biometric gate raised ({type(e).__name__}: {e}); treating as denied.")
            self._set_macos_unlock_state("denied")
            self._emit_vault_stamp("denied", migrated)
            return False

        if self._closing.is_set():
            return False
        BR = gate.BiometricResult
        if result == BR.SUCCESS:
            state = self._macos_vault.load()
            if state == self._VaultState.LOADED:
                migrated = self._macos_migrate_legacy_to_vault()
                # A failed write-verify during migration can drive the vault
                # CORRUPT; reflect that rather than reporting a false unlock.
                if self._macos_vault.state == self._VaultState.LOADED:
                    self._set_macos_unlock_state("unlocked")
                    self._emit_vault_stamp("gate", migrated)
                    return True
                self._set_macos_unlock_state("corrupt")
                self._emit_vault_stamp("corrupt", migrated)
                return False
            # Gate passed but the vault is CORRUPT / KEY_MISSING (no data loss:
            # the raw file is preserved). Surface the recovery state.
            self._set_macos_unlock_state("corrupt")
            self._emit_vault_stamp("corrupt", migrated)
            return False

        if result == BR.UNAVAILABLE:
            # Deliberate fail-open: no auth method configured at all, so there is
            # no local security boundary to honor. Load without a gate + migrate.
            self._macos_vault.load()
            if self._macos_vault.state == self._VaultState.LOADED:
                migrated = self._macos_migrate_legacy_to_vault()
            self._set_macos_unlock_state("none")
            self._emit_vault_stamp("none", migrated)
            return True

        # CANCELLED or FAILED: do NOT load; leave the vault NOT_LOADED so the UI
        # shows the "Unlock accounts" affordance and re-running re-gates.
        self._set_macos_unlock_state("denied")
        self._emit_vault_stamp("denied", migrated)
        return False

    def _macos_migrate_legacy_to_vault(self) -> int:
        """One-time controlled migration of legacy per-account Keychain items
        into the vault. Called ONLY from :meth:`_macos_unlock` AFTER a successful
        vault load - never inline on a toon launch. Returns the number of
        accounts migrated (touched) this run for the startup stamp.

        Write-verify-THEN-delete: the vault persists + reads back internally, and
        the legacy item is deleted only after the vault write did not raise. A
        :class:`VaultError` (CORRUPT / KEY_MISSING) stops the whole migration
        without deleting anything; one bad account never aborts the rest.
        """
        # The gate has passed; allow the timeout-guarded keyring wrapper to make
        # the migration reads/deletes (its probe guard otherwise blocks deletes).
        self._probe_complete = True
        migrated = 0
        for a in list(self._accounts):
            account_id = a.get("id")
            if not account_id:
                continue
            game = a.get("game", "ttr")
            try:
                with self._move_lock:
                    if self._closing.is_set():
                        break
                    if self._macos_migrate_one_account(account_id, game):
                        migrated += 1
            except Exception as e:
                # A VaultError (CORRUPT / KEY_MISSING) means a write refused, so
                # nothing was deleted for this account - STOP the whole migration
                # rather than risk deleting a legacy item the vault cannot store.
                if self._VaultError is not None and isinstance(e, self._VaultError):
                    _dbg(f"[Vault] migration halted at {account_id[:8]} "
                         f"({type(e).__name__}: {e}); nothing deleted.")
                    break
                # Any other per-account failure is logged and skipped so one bad
                # account never aborts the rest.
                _dbg(f"[Vault] migration skipped {account_id[:8]} "
                     f"({type(e).__name__}: {e}).")
                continue
        return migrated

    def _macos_migrate_one_account(self, account_id: str, game: str) -> bool:
        """Migrate one account's legacy secrets into the vault. Returns True if
        any namespace was touched this run (so it is counted once even when both
        a password and a CC token migrate). Raises the vault's ``VaultError`` if a
        vault write refuses (CORRUPT / KEY_MISSING) - the caller stops migration.
        """
        did_work = False

        # A cleared login can still have an old Keychain copy. Never
        # import that password again. A Clash token is independent.
        if not self._known_no_password(account_id) and not self._macos_vault.has_password(account_id):
            ok, value = self._try_keyring_call(
                keyring.get_password, keyring_service(), account_id,
                timeout=_MACOS_MIGRATION_TIMEOUT,
            )
            if not ok:
                # Keyring read failed (timeout / backend error): leave the item
                # un-migrated so a later run retries. Never mark it absent (that
                # would strand a real legacy secret).
                _dbg(f"[Vault] migration: legacy password read failed for "
                     f"{account_id[:8]}; leaving un-migrated.")
            else:
                if value is not None:
                    # Write-verify FIRST (raises on a bad verify), then delete.
                    self._macos_vault.set_password(account_id, value)
                    if _macos_keep_legacy():
                        _dbg(f"[Vault] migrated password for {account_id[:8]} "
                             "(legacy Keychain item KEPT as fallback: "
                             "TTMT_VAULT_KEEP_LEGACY=1).")
                    else:
                        self._try_keyring_call(
                            keyring.delete_password, keyring_service(), account_id,
                            timeout=_MACOS_MIGRATION_TIMEOUT,
                        )
                        _dbg(f"[Vault] migrated password for {account_id[:8]} "
                             "(legacy item removed).")
                else:
                    # No legacy secret: record a known-absent marker so the
                    # legacy item is never probed again.
                    self._macos_vault.set_password(account_id, None)
                did_work = True

        # CC launcher-token namespace (CC accounts only).
        if game == "cc" and not self._macos_vault.has_token(account_id):
            ok, value = self._try_keyring_call(
                keyring.get_password, cc_token_service(), account_id,
                timeout=_MACOS_MIGRATION_TIMEOUT,
            )
            if not ok:
                _dbg(f"[Vault] migration: legacy CC token read failed for "
                     f"{account_id[:8]}; leaving un-migrated.")
            else:
                if value is not None:
                    self._macos_vault.set_token(account_id, value)
                    if _macos_keep_legacy():
                        _dbg(f"[Vault] migrated CC token for {account_id[:8]} "
                             "(legacy Keychain item KEPT as fallback: "
                             "TTMT_VAULT_KEEP_LEGACY=1).")
                    else:
                        self._try_keyring_call(
                            keyring.delete_password, cc_token_service(), account_id,
                            timeout=_MACOS_MIGRATION_TIMEOUT,
                        )
                        _dbg(f"[Vault] migrated CC token for {account_id[:8]} "
                             "(legacy item removed).")
                else:
                    self._macos_vault.set_token(account_id, None)
                did_work = True

        return did_work

    def _try_keyring_call(self, func, *args, timeout=1.5):
        if not self._use_keyring:
            return False, None
        # During the probe window, only get_password and set_password are allowed
        # through. get_password is used in probe step 1; set_password is used in
        # probe step 2 (writing the probe key to force wallet unlock when the key
        # doesn't exist yet). All other calls (delete_password etc.) are blocked
        # until the probe completes.
        #
        # NOTE: non-probe get_password calls are also allowed through here, but
        # with only a 1.5s timeout. This is safe because the UI disables launch
        # buttons while keyring_probe_pending is True, so no _get_password calls
        # can arrive during the probe window. If that UI contract ever changes,
        # tighten this guard to distinguish probe calls from non-probe calls.
        if not self._probe_complete and func not in (keyring.get_password, keyring.set_password):
            return False, None
        result = {"value": None, "error": None}
        done = threading.Event()

        def _runner():
            try:
                result["value"] = func(*args)
            except Exception as e:
                result["error"] = e
            finally:
                done.set()

        t = threading.Thread(target=_runner, daemon=True)
        t.start()
        try:
            if not done.wait(timeout):
                if func is keyring.delete_password:
                    # A delete that is slow (a locked wallet showing its
                    # prompt) or fails says nothing about the next read or
                    # write: the keyring stays in use for the session.
                    _dbg(f"[CredentialsManager] Keyring delete timed out (timeout={timeout}s); "
                         "the keyring stays in use.")
                    return False, None
                self._use_keyring = False
                self._probe_complete = True
                _dbg(f"[CredentialsManager] Keyring call timed out ({getattr(func, '__name__', 'func')}, timeout={timeout}s); "
                     "passwords will not be saved between sessions.")
                return False, None
            if result["error"] is not None:
                # Some backends (notably kwallet.DBusKeyring) raise an exception
                # when get_password is called for a non-existent key, instead of
                # returning None. This is a backend quirk, not a keyring failure.
                # Treat it as a successful call returning None so the probe and
                # normal reads don't incorrectly mark the keyring as unavailable.
                if func is keyring.get_password:
                    err_msg = str(result["error"]).lower()
                    if any(p in err_msg for p in ("not found", "no item", "does not exist", "no such")):
                        return True, None
                # WinVaultKeyring (and most other backends) raise
                # PasswordDeleteError when delete_password is called for a
                # non-existent key. That's the no-op case, not a backend
                # failure: don't tear down the keyring for the rest of the
                # session. The CC-token clear path hits this on every account
                # that never had a launcher token saved, which is what
                # surfaced "Credential Storage Unavailable" on Windows.
                if func is keyring.delete_password:
                    from keyring.errors import PasswordDeleteError
                    if isinstance(result["error"], PasswordDeleteError):
                        return True, None
                if func is keyring.set_password:
                    from keyring.errors import PasswordSetError
                    if isinstance(result["error"], PasswordSetError):
                        # Transient KWallet/Secret Service write failure — log and report
                        # failure, but keep the keyring backend usable for retry.
                        _dbg(f"keyring write failed (transient): {result['error']!r}")
                        return (False, None)
                raise result["error"]
            return True, result["value"]
        except Exception as e:
            _dbg(f"[CredentialsManager] Keyring {getattr(func, '__name__', 'func')} raised "
                 f"{type(e).__name__}: {e}")
            if func is keyring.delete_password:
                return False, None
            from keyring.errors import NoKeyringError
            self._keyring_missing = isinstance(e, NoKeyringError)
            self._use_keyring = False
            self._probe_complete = True
            _dbg(
                "[CredentialsManager] Keyring call failed "
                f"({type(e).__name__}); passwords will not be saved between sessions."
            )
            return False, None

    def _available_explicit_backends(self) -> list:
        if NATIVE_STORE:
            # Recovery also stays on the selected system store.
            return [keyring.get_keyring()]
        seen = set()
        result = []
        manual_candidates = []
        def _priority(backend):
            try:
                return getattr(backend, "priority")
            except Exception:
                return -1
        try:
            backends = list(keyring.backend.get_all_keyring())
        except Exception:
            backends = []
        try:
            from keyring.backends import SecretService
            manual_candidates.append(SecretService.Keyring())
        except Exception:
            pass
        try:
            from keyring.backends import libsecret
            manual_candidates.append(libsecret.Keyring())
        except Exception:
            pass
        try:
            from keyring.backends import kwallet
            manual_candidates.append(kwallet.DBusKeyring())
        except Exception:
            pass
        try:
            if _kwallet_jeepney is not None:
                manual_candidates.append(_kwallet_jeepney.JeepneyKWalletBackend())
        except Exception:
            pass
        backends.extend(manual_candidates)
        backends.sort(key=_priority, reverse=True)
        for backend in backends:
            backend_type = type(backend)
            name = f"{backend_type.__module__}.{backend_type.__name__}"
            mod = backend_type.__module__.lower()
            if "chainer" in mod or "fail" in mod:
                continue
            if name in seen:
                continue
            seen.add(name)
            result.append(backend)
        return result

    def _call_backend_method(self, backend, method_name: str, *args, timeout=1.5):
        result = {"value": None, "error": None}
        done = threading.Event()

        def _runner():
            try:
                result["value"] = getattr(backend, method_name)(*args)
            except Exception as e:
                result["error"] = e
            finally:
                done.set()

        t = threading.Thread(target=_runner, daemon=True)
        t.start()
        if not done.wait(timeout):
            return False, None
        if result["error"] is not None:
            if method_name == "get_password":
                err_msg = str(result["error"]).lower()
                if any(p in err_msg for p in ("not found", "no item", "does not exist", "no such")):
                    return True, None
            return False, result["error"]
        return True, result["value"]

    def _backend_name(self, backend) -> str:
        backend_type = type(backend)
        return f"{backend_type.__module__}.{backend_type.__name__}"

    def _detect_primary_backend_name(self) -> str | None:
        for backend in self._available_explicit_backends():
            ok, value = self._call_backend_method(
                backend, "get_password", keyring_service(), "__ttmt_probe__", timeout=1.5
            )
            if ok and value:
                return self._backend_name(backend)
        return None

    def _wake_kwallet_if_relevant(self, timeout: float):
        if os.getenv("XDG_SESSION_TYPE", "").lower() != "wayland":
            return
        if "KDE" not in os.getenv("XDG_CURRENT_DESKTOP", "").split(":"):
            return
        for backend in self._available_explicit_backends():
            backend_name = self._backend_name(backend)
            if backend_name not in (
                "keyring.backends.kwallet.DBusKeyring",
                "utils.kwallet_jeepney.JeepneyKWalletBackend",
            ):
                continue
            ok, value = self._call_backend_method(
                backend, "get_password", keyring_service(), "__ttmt_probe__", timeout=timeout
            )
            if ok:
                state = "value-present" if value else "value-empty-or-none"
                _dbg(f"[Credentials] Direct KWallet probe succeeded [{state}].")
            else:
                _dbg("[Credentials] Direct KWallet probe failed or timed out.")
            return

    def _migrate_password_to_primary_backend(self, account_id: str, password: str, source_backend_name: str):
        if not password:
            return
        target_name = self._primary_backend_name
        if not target_name or target_name == source_backend_name:
            return
        for backend in self._available_explicit_backends():
            backend_name = self._backend_name(backend)
            if backend_name != target_name:
                continue
            ok, _ = self._call_backend_method(
                backend, "set_password", keyring_service(), account_id, password, timeout=2.0
            )
            if ok:
                _dbg(
                    f"[Credentials] Recovered password from {source_backend_name} "
                    f"and migrated it to {target_name}."
                )
            return

    def _recover_password_from_compatible_backends(self, account_id: str) -> str:
        cumulative_timeout = 5.0
        start = time.monotonic()
        for backend in self._available_explicit_backends():
            if time.monotonic() - start > cumulative_timeout:
                _dbg(f"[Credentials] Backend recovery timed out after {cumulative_timeout}s.")
                break
            backend_name = self._backend_name(backend)
            remaining = max(0.5, cumulative_timeout - (time.monotonic() - start))
            ok, value = self._call_backend_method(
                backend, "get_password", keyring_service(), account_id, timeout=min(1.5, remaining)
            )
            if ok and value:
                self._migrate_password_to_primary_backend(account_id, value, backend_name)
                _dbg(f"[Credentials] Recovered password via {backend_name}.")
                return value
        return ""

    def get_launcher_token(self, account_id: str) -> str:
        """Return CC launcher token for an account, or '' if none stored.

        Best-effort: keyring failures (timeout, missing backend, etc.)
        degrade to ''. Never raises. Matches the threading and
        timeout discipline of ``_get_password``.
        """
        if not account_id:
            return ""
        if self._macos_vault is not None:
            try:
                return self._macos_vault.get_token(account_id)
            except Exception as e:
                _dbg(f"[CredentialsManager] get_launcher_token({account_id[:8]}) vault read failed: {type(e).__name__}")
                return ""
        value = self._get_launcher_token_legacy(account_id)
        if not value and self._macos_vault_fallback is not None:
            try:
                recovered = self._macos_vault_fallback.get_token(account_id)
                if recovered:
                    return recovered
            except Exception as e:
                _dbg(f"[CredentialsManager] get_launcher_token({account_id[:8]}) vault fallback read failed: {type(e).__name__}")
        return value

    def _get_launcher_token_legacy(self, account_id: str) -> str:
        if not account_id:
            return ""
        try:
            ok, value = self._try_keyring_call(
                keyring.get_password, cc_token_service(), account_id, timeout=1.5
            )
            if ok and value:
                return value
            return ""
        except Exception as e:
            _dbg(f"[CredentialsManager] get_launcher_token({account_id[:8]}) failed: {type(e).__name__}: {e}")
            return ""

    def set_launcher_token(self, account_id: str, token: str) -> None:
        """Persist a CC launcher token. Overwrites any existing entry.

        Best-effort: keyring failures are logged via ``_dbg`` but don't
        raise. Empty ``token`` is treated as a clear request. Uses the
        channel-aware ``cc_token_service()`` and routes the keyring call
        through ``_try_keyring_call`` for timeout safety.
        """
        if not account_id:
            return
        if not token:
            self.clear_launcher_token(account_id)
            return
        # A failed or timed-out write may still reach the wallet. Retire
        # the known-empty marker before attempting it.
        entry = self._entry(account_id)
        known_empty = entry and self._use_keyring and entry.pop(NO_SAVED_TOKEN_KEY, None)
        if known_empty:
            self._save()
        # A fresh token means CC just accepted this account's credentials.
        self.set_login_failed(account_id, False)
        if self._macos_vault is not None:
            try:
                self._macos_vault.set_token(account_id, token)
            except Exception as e:
                _dbg(f"[CredentialsManager] set_launcher_token({account_id[:8]}) vault write failed: {type(e).__name__}")
            return
        try:
            ok, _ = self._try_keyring_call(
                keyring.set_password, cc_token_service(), account_id, token, timeout=1.5
            )
            if not ok:
                if known_empty and self._keyring_missing:
                    entry[NO_SAVED_TOKEN_KEY] = True
                    self._save()
                _dbg(f"[CredentialsManager] set_launcher_token({account_id[:8]}) failed: keyring call did not complete")
        except Exception as e:
            _dbg(f"[CredentialsManager] set_launcher_token({account_id[:8]}) failed: {type(e).__name__}: {e}")

    def clear_launcher_token(self, account_id: str) -> None:
        """Remove the launcher-token entry for an account. No-op if absent.

        Called when the token has been revoked server-side, or when the
        user updates a CC account's username/password (which invalidates
        any prior registration). Uses the channel-aware
        ``cc_token_service()`` and routes the keyring call through
        ``_try_keyring_call`` for timeout safety.
        """
        if not account_id:
            return
        if self._macos_vault is not None:
            try:
                self._macos_vault.clear_token(account_id)
            except Exception as e:
                _dbg(f"[CredentialsManager] clear_launcher_token({account_id[:8]}) vault clear failed: {type(e).__name__}")
            return
        try:
            self._try_keyring_call(
                keyring.delete_password, cc_token_service(), account_id, timeout=1.5
            )
        except Exception:
            # Most keyring backends raise PasswordDeleteError when the
            # entry doesn't exist. That's the no-op case; ignore.
            # ``_try_keyring_call`` already swallows backend errors into
            # ``ok=False``; this except handles any escape from the wrapper.
            pass

    def _get_password(self, account_id: str) -> str:
        # macOS routes reads to the credential vault. On Linux/Windows both vault
        # handles are None, so this dispatches straight to the legacy body below
        # and the result is byte-identical to before.
        if not account_id:
            _dbg("[Credentials] _get_password called with empty account_id")
            return ""
        held = self._session_password(account_id)
        if held:
            return held
        if self._macos_vault is not None:
            try:
                return self._macos_vault.get_password(account_id)
            except Exception as e:
                _dbg(f"[Credentials] _get_password vault read failed: {type(e).__name__}")
                return ""
        value = self._get_password_legacy(account_id)
        if not value and self._macos_vault_fallback is not None:
            # Kill switch: legacy read was empty; recover an already-migrated
            # secret from the vault so users are not stranded.
            try:
                recovered = self._macos_vault_fallback.get_password(account_id)
                if recovered:
                    _dbg("[Credentials] _get_password: recovered from vault fallback (kill switch)")
                    return recovered
            except Exception as e:
                _dbg(f"[Credentials] _get_password vault fallback read failed: {type(e).__name__}")
        return value

    def _get_password_legacy(self, account_id: str) -> str:
        if not account_id:
            _dbg("[Credentials] _get_password called with empty account_id")
            return ""
        short_id = account_id[:8]
        ok, value = self._try_keyring_call(keyring.get_password, keyring_service(), account_id, timeout=1.5)
        _dbg(f"[Credentials] _get_password({short_id}): ok={ok} value={'present' if value else 'empty'}")
        # Known to have no saved password: there is nothing for the backend
        # walk (up to 5 s) to recover. (A password held for this session only
        # was already returned by _get_password.)
        walk = self._probe_complete and not self._known_no_password(account_id)
        if ok:
            if value:
                return value
            if walk:
                recovered = self._recover_password_from_compatible_backends(account_id)
                _dbg(f"[Credentials] _get_password({short_id}): recovered={'present' if recovered else 'empty'}")
                if recovered:
                    return recovered
            return ""
        if walk:
            recovered = self._recover_password_from_compatible_backends(account_id)
            _dbg(f"[Credentials] _get_password({short_id}) fallback-path: recovered={'present' if recovered else 'empty'}")
            if recovered:
                return recovered
        with self._fallback_lock:
            entry = self._fallback_passwords.get(account_id)
            if entry:
                password, timestamp = entry
                if time.monotonic() - timestamp > self._fallback_max_age:
                    del self._fallback_passwords[account_id]
                    _dbg(f"[Credentials] In-memory password expired.")
                    return ""
                _dbg(f"[Credentials] _get_password({short_id}): using in-memory fallback")
                return password
        _dbg(f"[Credentials] _get_password({short_id}): returning empty")
        return ""

    def _known_no_password(self, account_id: str) -> bool:
        a = self._entry(account_id)
        return bool(a is not None and a.get(NO_SAVED_PASSWORD_KEY) is True)

    # ── A password for this session only ───────────────────────────────────

    def hold_password_for_session(self, account_id: str, password: str) -> bool:
        """Keep ``password`` for this account in memory only: the store used
        when no keyring is available, with the same one-hour limit. Nothing
        is written to the keyring or to disk, and login_status() does not
        count it as a saved login. False for an unknown id or no password."""
        if not password or self._entry(account_id) is None:
            return False
        with self._fallback_lock:
            self._fallback_passwords[account_id] = (password, time.monotonic())
            self._session_only.add(account_id)
        return True

    def drop_session_password(self, account_id: str) -> None:
        """Forget a password held by hold_password_for_session."""
        with self._fallback_lock:
            if account_id in self._session_only:
                self._session_only.discard(account_id)
                self._fallback_passwords.pop(account_id, None)

    def has_session_password(self, account_id: str) -> bool:
        return bool(self._session_password(account_id))

    def _session_password(self, account_id: str) -> str:
        with self._fallback_lock:
            if account_id not in self._session_only:
                return ""
            entry = self._fallback_passwords.get(account_id)
            if entry is None or time.monotonic() - entry[1] > self._fallback_max_age:
                self._session_only.discard(account_id)
                self._fallback_passwords.pop(account_id, None)
                return ""
            return entry[0]

    def _set_password(self, account_id: str, password: str) -> bool:
        if not account_id:
            return False
        # A real save replaces a password that was only being held.
        with self._fallback_lock:
            if account_id in self._session_only:
                self._session_only.discard(account_id)
                self._fallback_passwords.pop(account_id, None)
        if self._macos_vault is not None:
            try:
                self._macos_vault.set_password(account_id, password)
                return True
            except Exception as e:
                _dbg(f"[Credentials] _set_password vault write failed: {type(e).__name__}")
                return False
        if not self._use_keyring:
            with self._fallback_lock:
                self._fallback_passwords[account_id] = (password or "", time.monotonic())
            return True
        ok, _ = self._try_keyring_call(keyring.set_password, keyring_service(), account_id, password, timeout=1.5)
        if ok:
            with self._fallback_lock:
                self._fallback_passwords.pop(account_id, None)
            return True
        with self._fallback_lock:
            self._fallback_passwords[account_id] = (password or "", time.monotonic())
        _dbg(f"[Credentials] WARNING: Password stored in volatile memory (keyring unavailable). "
              f"It will be cleared after {self._fallback_max_age // 60} minutes or on restart.")
        return True

    def _delete_password(self, account_id: str):
        if not account_id:
            return
        with self._fallback_lock:
            self._session_only.discard(account_id)
        if self._macos_vault is not None:
            try:
                self._macos_vault.delete_password(account_id)
            except Exception as e:
                _dbg(f"[Credentials] _delete_password vault delete failed: {type(e).__name__}")
            return
        self._try_keyring_call(keyring.delete_password, keyring_service(), account_id, timeout=1.5)
        with self._fallback_lock:
            self._fallback_passwords.pop(account_id, None)

    @property
    def keyring_available(self) -> bool:
        if self._macos_vault is not None:
            return self._macos_vault.state == self._VaultState.LOADED
        return self._probe_complete and self._use_keyring

    @property
    def keyring_probe_pending(self) -> bool:
        if self._macos_vault is not None:
            return self._macos_vault.state == self._VaultState.NOT_LOADED
        return not self._probe_complete

    def macos_secret_may_exist(self) -> bool:
        """True if a credential MIGHT be stored: any account exists, or (on
        darwin) a ``vault.enc`` / ``vault.key`` file is present in
        ``config_dir()``. Pure and read-only - used by the darwin unlock-gate
        decision so the biometric gate never fires when nothing is saved."""
        if self._accounts:
            return True
        if sys.platform == "darwin":
            cfg = _config_dir()
            for name in ("vault.enc", "vault.key"):
                if os.path.exists(os.path.join(cfg, name)):
                    return True
        return False

    def get_backend_diagnostics(self) -> dict:
        backend = keyring.get_keyring()
        backend_type = type(backend)
        info = {
            "selected_backend": f"{backend_type.__module__}.{backend_type.__name__}",
            "selected_priority": getattr(backend, "priority", "unknown"),
            "primary_backend": self._primary_backend_name or "unknown",
            "probe_complete": self._probe_complete,
            "keyring_available": self.keyring_available,
            "session_type": os.getenv("XDG_SESSION_TYPE", ""),
            "current_desktop": os.getenv("XDG_CURRENT_DESKTOP", ""),
        }

        available = []
        try:
            candidates = [backend] if NATIVE_STORE else keyring.backend.get_all_keyring()
            for candidate in candidates:
                candidate_type = type(candidate)
                try:
                    priority = getattr(candidate, "priority")
                except Exception as e:
                    priority = f"error:{e}"
                available.append({
                    "backend": f"{candidate_type.__module__}.{candidate_type.__name__}",
                    "priority": priority,
                })
        except Exception as e:
            available.append({"backend": "error", "priority": str(e)})
        info["available_backends"] = available

        child_backends = []
        if hasattr(backend, "backends"):
            try:
                for child in backend.backends:
                    child_type = type(child)
                    try:
                        priority = getattr(child, "priority")
                    except Exception as e:
                        priority = f"error:{e}"
                    # Use the timed wrapper so a hung child backend (e.g. a
                    # locked-but-no-prompt SecretService collection on a fresh
                    # GNOME session) cannot block the caller. Without this the
                    # diagnostic dump can hang the main thread before app.exec().
                    ok, value_or_err = self._call_backend_method(
                        child, "get_password", keyring_service(), "__ttmt_probe__", timeout=1.5
                    )
                    if ok:
                        probe_status = "ok"
                        probe_detail = "value-present" if value_or_err else "value-empty-or-none"
                    elif value_or_err is None:
                        probe_status = "timeout"
                        probe_detail = "no response within 1.5s"
                    else:
                        probe_status = "error"
                        probe_detail = f"{type(value_or_err).__name__}: {value_or_err}"
                    child_backends.append({
                        "backend": f"{child_type.__module__}.{child_type.__name__}",
                        "priority": priority,
                        "probe_status": probe_status,
                        "probe_detail": probe_detail,
                    })
            except Exception as e:
                child_backends.append({
                    "backend": "error",
                    "priority": "unknown",
                    "probe_status": "error",
                    "probe_detail": str(e),
                })
        info["child_backends"] = child_backends
        return info

    def format_backend_diagnostics(self) -> list[str]:
        info = self.get_backend_diagnostics()
        lines = [
            f"[Credentials] Selected keyring backend: {info['selected_backend']} (priority={info['selected_priority']})",
            f"[Credentials] Primary storage backend: {info['primary_backend']}",
            f"[Credentials] Session: desktop={info['current_desktop'] or 'unknown'}, session={info['session_type'] or 'unknown'}",
            f"[Credentials] Probe state: complete={info['probe_complete']}, available={info['keyring_available']}",
        ]
        available_parts = [
            f"{item['backend']} ({item['priority']})"
            for item in info["available_backends"]
        ]
        lines.append(f"[Credentials] Available backends: {', '.join(available_parts)}")
        if info["child_backends"]:
            for item in info["child_backends"]:
                lines.append(
                    "[Credentials] Chainer child: "
                    f"{item['backend']} (priority={item['priority']}), "
                    f"probe={item['probe_status']} [{item['probe_detail']}]"
                )
        return lines

    # ── Read API ───────────────────────────────────────────────────────────

    def get_accounts(self, game: str | None = None) -> list[AccountCredential]:
        """Return list of accounts as AccountCredential objects.

        If ``game`` is provided (e.g. "ttr" or "cc"), only accounts tagged
        with that game are returned.  Pass ``None`` to get all accounts.
        """
        result = []
        for a in self._accounts:
            if game is not None and a.get("game", "ttr") != game:
                continue
            account_id = a.get("id")
            if not account_id:
                _dbg(f"[CredentialsManager] Warning: skipping account with missing ID: {a.get('label', '?')}")
                continue
            password = self._get_password(account_id)

            acct = AccountCredential.from_dict(a, password)
            if acct.game == "cc":
                acct.launcher_token = self.get_launcher_token(acct.id)
            result.append(acct)
        return result

    def get_accounts_metadata(self, game: str | None = None) -> list[AccountCredential]:
        """Return account metadata without fetching passwords."""
        result = []
        for a in self._accounts:
            if game is not None and a.get("game", "ttr") != game:
                continue
            acct = AccountCredential.from_dict(a, password="")
            if acct.game == "cc":
                acct.launcher_token = self.get_launcher_token(acct.id)
            result.append(acct)
        return result

    def get_accounts_basic(self, game: str | None = None) -> list[tuple[str, str, str]]:
        """Return ``[(id, game, label)]`` for all accounts (optionally filtered by
        ``game``), sourced purely from in-memory account metadata. Performs NO
        keyring access - safe on hot GUI paths (emblem wheel open) and when the
        keyring is locked. ``label`` falls back to ``username`` then ``""``."""
        out: list[tuple[str, str, str]] = []
        for a in self._accounts:
            g = a.get("game", "ttr")
            if game is not None and g != game:
                continue
            aid = a.get("id")
            if not aid:
                continue
            out.append((aid, g, a.get("label") or a.get("username") or ""))
        return out

    def get_account(self, index: int) -> AccountCredential | None:
        if 0 <= index < len(self._accounts):
            a = self._accounts[index]
            account_id = a.get("id")
            password = self._get_password(account_id) if account_id else ""
            acct = AccountCredential.from_dict(a, password)
            if acct is not None and acct.game == "cc":
                acct.launcher_token = self.get_launcher_token(acct.id)
            return acct
        return None

    def get_account_metadata(self, index: int) -> AccountCredential | None:
        """Return account metadata without fetching the password."""
        if 0 <= index < len(self._accounts):
            acct = AccountCredential.from_dict(self._accounts[index], password="")
            if acct is not None and acct.game == "cc":
                acct.launcher_token = self.get_launcher_token(acct.id)
            return acct
        return None

    def count(self) -> int:
        return len(self._accounts)

    # ── Write API ──────────────────────────────────────────────────────────

    def add_account(self, label: str = "", username: str = "", password: str = "", game: str = "ttr") -> bool:
        """Add a new account. Returns False if at capacity."""
        if len(self._accounts) >= MAX_ACCOUNTS:
            return False

        account_id = str(uuid.uuid4())

        memory_only = not self._use_keyring and self._macos_vault is None
        if not self._set_password(account_id, password):
            return False

        if not self._use_keyring:
            _dbg(f"WARNING: account {account_id[:8]} added but password held in-memory only (keyring unavailable)")

        entry = {
            "id": account_id,
            "label": label,
            "username": username,
            "game": game,
        }
        if not password or memory_only or self._keyring_missing:
            entry[NO_SAVED_PASSWORD_KEY] = True
        if game == "cc":
            entry[NO_SAVED_TOKEN_KEY] = True
        self._accounts.append(entry)
        self._save()
        self._emit_change()
        return True

    def update_account(self, index: int, label: str = None, username: str = None,
                       password: str = None, *, on_v1_unreadable=None) -> bool:
        """Update specific fields of an account.

        password=None: do not touch the stored password.
        password="": clear the stored password (destructive).
                     Used by _persist_launcher_token in launch_tab.py to
                     discard the one-time registration password after the
                     launcher token has been obtained.
        password=<str>: overwrite the stored password with the given value.

        Return False if the row is missing or a v1 copy blocks Forget.
        """
        if 0 <= index < len(self._accounts):
            a = self._accounts[index]
            game = a.get("game", "ttr")

            if password == "":
                retired = self._remove_v1_login(a.get("id"))
                if retired is False:
                    return False
                if retired is None and on_v1_unreadable is not None:
                    on_v1_unreadable()

            # Detect CC-credential mutations that invalidate any stored token.
            # An empty password ("") is treated as "no change for token
            # purposes" — the Task 11 _persist_launcher_token flow uses
            # update_account(idx, password="") to discard a one-time password
            # without touching the newly-stored launcher token.
            cc_creds_changed = (
                game == "cc"
                and ((username is not None and username != a.get("username"))
                     or (password is not None and password != ""))
            )

            # Saving a new login (a password, including clearing it, or a
            # different username) supersedes a rejected sign-in.
            if password is not None or (
                    username is not None and username != a.get("username")):
                a.pop(LOGIN_FAILED_KEY, None)
                a.pop(LOGIN_FAILED_REASON_KEY, None)

            if label is not None:
                a["label"] = label
            if username is not None:
                a["username"] = username
            if password is not None:
                account_id = a.get("id")
                can_save = self._use_keyring or self._macos_vault is not None
                written = account_id and self._set_password(account_id, password)
                if password and can_save and not self._keyring_missing:
                    a.pop(NO_SAVED_PASSWORD_KEY, None)
                if not password and written:
                    # A volatile fallback leaves the old store untouched.
                    with self._fallback_lock:
                        if account_id not in self._fallback_passwords:
                            a[NO_SAVED_PASSWORD_KEY] = True

            self._save()

            if cc_creds_changed:
                account_id = a.get("id")
                if account_id:
                    self.clear_launcher_token(account_id)
            return True
        return False

    def delete_account(self, index: int, *, allow_missing_keyring=False) -> RemovalReport | None:
        """Retire any v1 copy, remove and check the password and launcher
        token, then delete the account at ``index``.

        Only an explicit second confirmation can leave a login behind in
        an absent keyring. The list and recovery copies must still be cleaned.
        Otherwise it stays (so the player can delete it again once the
        keyring answers) and the report says why. ``report.account_id`` is
        the account's id; ``report.tokens`` holds the launcher token that was
        stored for it, for the caller's best-effort ``/revoke_self``.

        Returns ``None`` only when ``index`` is out of range.
        """
        if not (0 <= index < len(self._accounts)):
            return None
        a = self._accounts[index]
        report = self._retire_login(a, allow_missing_keyring)
        if not report.complete:
            _dbg(f"[Credentials] delete: {report.failure_log()}")
            return report
        report.copies.remove(self.recovery, report.account_id)
        try:
            if report.copies.failed:
                # Keep the row for retry, including its no-password marker.
                # An unchecked directory can also mean the initial backup
                # failed. Never replace a damaged original without that backup.
                if report.copies.unchecked:
                    self.recovery.before_save()
                write_accounts(self._path, self._accounts)
                report.note(report.account_id, NOT_CHECKED_COPIES if report.copies.unchecked
                            else NOT_REMOVED_COPIES)
            else:
                remaining = self._accounts[:index] + self._accounts[index + 1:]
                write_accounts(self._path, remaining)
                self._accounts.pop(index)
        except (OSError, ValueError, RecursionError):
            report.note(report.account_id, NOT_REMOVED_FILE)
        # Even if the entry stays for a retry, its login has gone.
        self._emit_change()
        return report

    # ── Removing a login (clear and delete) ────────────────────────────────

    def forget_login(self, index: int, *, allow_missing_keyring=False) -> RemovalReport:
        """Check both stores, including a Clash token, and keep the row."""
        report = self._retire_login(self._accounts[index], allow_missing_keyring)
        if report.complete:
            self._save()
        return report

    def _retire_login(self, a: dict, allow_missing_keyring: bool) -> RemovalReport:
        report = RemovalReport()
        report.account_id = a.get("id") or ""
        calls = _RemovalCalls(REMOVAL_TIMEOUT_S)
        # Decide before changing the v1 file, vault, session or a Clash token.
        # A failed startup probe alone says nothing about today's availability.
        clash = a.get("game") == "cc"
        possible = (a.get(NO_SAVED_PASSWORD_KEY) is not True
                    or (clash and a.get(NO_SAVED_TOKEN_KEY) is not True))
        if possible and self._macos_vault is None:
            services = [keyring_service()]
            if clash:
                services.append(cc_token_service())
            reads = {calls(keyring.get_password, service, report.account_id)[0]
                     for service in services}
            if calls.stalled:
                report.note(report.account_id, NOT_REMOVED_NO_ANSWER)
                return report
            if "nokeyring" in reads:
                report.no_keyring = True
                if len(reads) != 1:
                    # A partial answer is not an absent service.
                    report.note(report.account_id, NOT_REMOVED_UNCONFIRMED)
                    return report
                if not allow_missing_keyring:
                    if self._remove_v1_login(report.account_id, check_only=True) is False:
                        report.note(report.account_id, NOT_REMOVED_V1)
                    else:
                        report.note(report.account_id, NOT_REMOVED_NO_SERVICE)
                        report.needs_confirmation = True
                    return report
        retired = self._remove_v1_login(report.account_id)
        report.unreadable_v1 = retired is None
        if retired is False:
            report.note(report.account_id, NOT_REMOVED_V1)
            return report
        accepted = allow_missing_keyring and report.no_keyring
        self._remove_login(calls, a, report, allow_missing_keyring=accepted)
        return report

    def _remove_login(self, calls: _RemovalCalls, a: dict, report: RemovalReport,
                      *, allow_missing_keyring=False) -> None:
        """Remove one account's password (and launcher token), from memory,
        the keyring or vault, and the macOS kill switch's vault copy. Each
        stored entry is deleted and read back; what is left goes in the
        report."""
        account_id = a.get("id")
        if not account_id:
            return
        with self._fallback_lock:
            self._session_only.discard(account_id)
            self._fallback_passwords.pop(account_id, None)
        # Clear shares the timeout budget across the list. A missing
        # service, however, is significant only for the entry just tried.
        clash = a.get("game", "ttr") == "cc"
        unchecked = False
        if clash:
            calls.no_keyring = False
            self._remove_token(calls, account_id, report)
            report.no_keyring |= calls.no_keyring
            unchecked = calls.no_keyring and a.get(NO_SAVED_TOKEN_KEY) is not True
        calls.no_keyring = False
        report.note(account_id, self._remove_password(calls, account_id))
        report.no_keyring |= calls.no_keyring
        unchecked |= calls.no_keyring and a.get(NO_SAVED_PASSWORD_KEY) is not True
        # Never hide a refusal behind a missing service, or mark an
        # unverified store empty when the player chose to proceed.
        if unchecked and not allow_missing_keyring:
            report.note(account_id, NOT_REMOVED_NO_SERVICE)
        if account_id not in report.not_removed:
            if not unchecked:
                if clash:
                    a[NO_SAVED_TOKEN_KEY] = True
                a[NO_SAVED_PASSWORD_KEY] = True
            a.pop(LOGIN_FAILED_KEY, None)
            a.pop(LOGIN_FAILED_REASON_KEY, None)

    def _remove_password(self, calls: _RemovalCalls, account_id: str) -> str | None:
        if self._macos_vault is not None:
            return self._remove_from_vault(self._macos_vault, "password", account_id)
        reason = _remove_keyring_entry(calls, keyring_service(), account_id)
        return reason or self._remove_from_fallback_vault("password", account_id)

    def _remove_token(self, calls: _RemovalCalls, account_id: str, report: RemovalReport) -> None:
        if self._macos_vault is not None:
            try:
                token, readable = self._macos_vault.get_token(account_id), True
            except Exception:  # noqa: BLE001
                token, readable = "", False
            reason = self._remove_from_vault(self._macos_vault, "token", account_id)
        else:
            read, value = calls(keyring.get_password, cc_token_service(), account_id)
            readable = read in ("ok", "missing", "nokeyring")
            token = value if read == "ok" and value else ""
            reason = _remove_keyring_entry(calls, cc_token_service(), account_id)
            if not token and self._macos_vault_fallback is not None:
                try:
                    token = self._macos_vault_fallback.get_token(account_id) or ""
                except Exception:  # noqa: BLE001
                    pass
            reason = reason or self._remove_from_fallback_vault("token", account_id)
        if token:
            # Revoked even when the local copy could not be removed: the
            # login then ends at the server all the same.
            report.tokens[account_id] = token
        elif not readable and reason is None:
            report.unread.append(account_id)
        report.note(account_id, reason)

    @staticmethod
    def _remove_from_vault(vault, kind: str, account_id: str) -> str | None:
        try:
            if kind == "password":
                vault.delete_password(account_id)
                left = vault.has_password(account_id)
            else:
                vault.clear_token(account_id)
                left = bool(vault.get_token(account_id))
        except Exception as e:  # noqa: BLE001  (VaultError: locked, damaged, key missing)
            _dbg(f"[Credentials] removal: vault {kind} delete failed: {type(e).__name__}")
            return NOT_REMOVED_VAULT
        return NOT_REMOVED_STILL_THERE if left else None

    def _remove_from_fallback_vault(self, kind: str, account_id: str) -> str | None:
        """The macOS kill switch's vault, which reads recover from: remove
        the entry there too when it holds one. A vault that cannot be read
        holds nothing a read could recover either."""
        vault = self._macos_vault_fallback
        if vault is None:
            return None
        try:
            held = (vault.has_password(account_id) if kind == "password"
                    else bool(vault.get_token(account_id)))
        except Exception:  # noqa: BLE001
            return None
        return self._remove_from_vault(vault, kind, account_id) if held else None

    # ── Login state ────────────────────────────────────────────────────────

    def _entry(self, account_id: str) -> dict | None:
        if not account_id:
            return None
        for a in self._accounts:
            if a.get("id") == account_id:
                return a
        return None

    def is_login_failed(self, account_id: str) -> bool:
        """True while the last sign-in for this account was rejected.
        In-memory read; no keyring access."""
        a = self._entry(account_id)
        return bool(a is not None and a.get(LOGIN_FAILED_KEY) is True)

    def set_login_failed(self, account_id: str, failed: bool,
                         reason: str | None = None) -> bool:
        """Record (True) or clear (False) a rejected sign-in. Persisted in
        accounts.json; the keys are removed rather than stored as false, so
        files without failures look exactly as before.

        `reason` is the server's own message (TTR's banner, CC's message),
        kept with the flag and cleared with it. Blank or non-text reasons
        are not stored; long ones are cut to a few hundred characters.

        Returns True if anything stored changed, False if it was already so
        or the id is unknown. Does not fire on_change (the roster did not
        change)."""
        a = self._entry(account_id)
        if a is None:
            return False
        if failed:
            text = reason.strip() if isinstance(reason, str) else ""
            text = text[:_LOGIN_FAILED_REASON_MAX]
            if (a.get(LOGIN_FAILED_KEY) is True
                    and a.get(LOGIN_FAILED_REASON_KEY, "") == text):
                return False
            a[LOGIN_FAILED_KEY] = True
            if text:
                a[LOGIN_FAILED_REASON_KEY] = text
            else:
                a.pop(LOGIN_FAILED_REASON_KEY, None)
        else:
            if (LOGIN_FAILED_KEY not in a
                    and LOGIN_FAILED_REASON_KEY not in a):
                return False
            a.pop(LOGIN_FAILED_KEY, None)
            a.pop(LOGIN_FAILED_REASON_KEY, None)
        self._save()
        return True

    def login_failed_reason(self, account_id: str) -> str | None:
        """The server's words for the current rejected sign-in, or None
        (not failed, or failed without a message). No keyring access."""
        a = self._entry(account_id)
        if a is None or a.get(LOGIN_FAILED_KEY) is not True:
            return None
        text = a.get(LOGIN_FAILED_REASON_KEY)
        return text if isinstance(text, str) and text else None

    def login_status(self, account_id: str) -> str:
        """LOGIN_FAILED, LOGIN_SAVED or LOGIN_NONE for this account.

        "failed" comes from the persisted flag and needs no keyring. Telling
        "saved" from "none" reads the keyring (a CC launcher token or a
        password), so this can block for the keyring's timeout: keep it off
        per-frame paths. While the keyring probe is pending a saved login
        can read as "none". Unknown ids are "none".
        """
        a = self._entry(account_id)
        if a is None:
            return LOGIN_NONE
        if a.get(LOGIN_FAILED_KEY) is True:
            return LOGIN_FAILED
        if a.get("game", "ttr") == "cc" and self.get_launcher_token(account_id):
            return LOGIN_SAVED
        with self._fallback_lock:
            held = account_id in self._session_only
        if held:
            # Held for one launch, on purpose not saved: read what is stored.
            if self._macos_vault is not None:
                try:
                    stored = self._macos_vault.get_password(account_id)
                except Exception:
                    stored = ""
            else:
                ok, stored = self._try_keyring_call(
                    keyring.get_password, keyring_service(), account_id, timeout=1.5)
                stored = stored if ok else ""
            return LOGIN_SAVED if stored else LOGIN_NONE
        return LOGIN_SAVED if self._get_password(account_id) else LOGIN_NONE

    def reorder_game(self, game: str, ordered_ids: list[str]) -> bool:
        """Reorder one game's accounts to match `ordered_ids`.

        `ordered_ids` must be exactly the set of account ids currently stored
        for `game` (same membership, no extras/missing/duplicates), in the
        desired new order. The other game's entries keep their positions. Pure
        list reordering - no keyring/password/token access. Returns False (no
        change) on any id-set mismatch.
        """
        game_ids = [a["id"] for a in self._accounts
                    if a.get("game", "ttr") == game and a.get("id")]
        if len(ordered_ids) != len(set(ordered_ids)):
            return False  # duplicate id
        if set(ordered_ids) != set(game_ids):
            return False  # missing / extra / foreign id
        by_id = {a["id"]: a for a in self._accounts if a.get("id")}
        new_game_entries = iter(by_id[i] for i in ordered_ids)
        rebuilt = []
        for a in self._accounts:
            # Only real, id-bearing entries of this game are reorderable; an
            # id-less legacy entry stays put (treated like an other-game entry).
            if a.get("game", "ttr") == game and a.get("id"):
                rebuilt.append(next(new_game_entries))
            else:
                rebuilt.append(a)
        self._accounts = rebuilt
        self._save()
        self._emit_change()
        return True

    def reorder(self, old_index: int, new_index: int):
        if 0 <= old_index < len(self._accounts) and 0 <= new_index < len(self._accounts):
            item = self._accounts.pop(old_index)
            self._accounts.insert(new_index, item)
            self._save()

    def clear_passwords(self) -> RemovalReport:
        """Delete every saved login and keep the accounts.

        Each account's password goes from the keyring (the vault on macOS),
        with any password held for this session, and each Corporate Clash
        launcher token goes too; each delete is read back. The accounts stay
        as they are: order, labels, usernames and games. An account whose
        login is gone reads as having no password (login_status() is
        LOGIN_NONE) and is asked for one at its next launch; a rejected
        sign-in's mark goes with the login it was about. An account whose
        login could not be removed keeps reading as it is, and the report
        says why.

        The report's ``tokens`` are the launcher tokens that were stored, so
        the caller can fire a best-effort ``/revoke_self`` for each.
        """
        report = RemovalReport()
        if not self._v1_lock.acquire(blocking=False):
            report.note("", NOT_REMOVED_V1)
            return report
        try:
            if not self._remove_v1_files(report):
                report.note("", NOT_REMOVED_V1)
        finally:
            self._v1_lock.release()
        calls = _RemovalCalls(REMOVAL_TIMEOUT_S)
        for a in self._accounts:
            account_id = a.get("id")
            if not account_id:
                continue
            self._remove_login(calls, a, report)
        self._save()
        self._emit_change()
        _dbg(f"[Credentials] clear: {len(self._accounts)} accounts, "
             f"{report.failure_log() or 'all logins cleared'}, {len(report.tokens)} launcher tokens to revoke, "
             f"{len(report.unread)} unreadable")
        return report
