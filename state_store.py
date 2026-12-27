"""Persistence for seen / pushed / claimed ID state (strict at-most-once).

State files live in the per-install data directory:

  seen_ids_{tg_id}_{user}.json        — downloaded progress per subscriber/creator
  pushed_ids_{tg_id}_{user}.json      — per (subscriber, creator) pushed ledger
                                        (kept for hole-window progress and the
                                        weekly report; maintained in sync with
                                        the global chat ledger below)
  pushed_chat_{safe_chat_id}.json     — GLOBAL dedup ledger keyed by the target
                                        chat: an ID in here must NEVER be sent
                                        to that chat again, regardless of which
                                        (tg_id, username) pair is processing it.
  pushed_hashes_{safe_chat_id}.json   — GLOBAL content-hash (SHA-256) dedup
                                        ledger keyed by target chat: prevents
                                        duplicate pushes when a creator deletes
                                        and re-uploads identical raw bytes under
                                        a brand-new Civitai image ID.
  .pushed.lock                        — shared FileLock for every pushed-ledger
                                        atomic primitive.

Fail-closed read contract: if a ledger file exists but cannot be read or
parsed (OSError, JSONDecodeError, non-integer payload), a StateReadError is
raised. NEVER fall back to an empty set — treating a corrupted ledger as
empty is exactly how duplicate pushes happen.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from filelock import FileLock, Timeout

log = logging.getLogger("civitai-monitor")

# Kept for backward compatibility with monitor.py / existing imports. The
# pending auto-resend machinery was removed by the strict at-most-once
# rework: PENDING_MAX_RETRIES=0 means "a pending record is terminal".
PENDING_CONFIRM_SECONDS = 30 * 60  # 30 minutes
PENDING_MAX_RETRIES = 0

# Pending records: id → (ts, retries, media_failed). ``media_failed`` is 1
# when the media is KNOWN not to have reached Telegram (upload failed after
# the text fallback, or a transient download failure) and 0 when delivery is
# merely uncertain (timeout, crash mid-send). Legacy on-disk values (bare
# float, or {"ts", "retries"} without "media_failed") load with mf=0.
PendingMap = dict[int, tuple[float, int, int]]


class StateWriteError(Exception):
    """Raised when a state file cannot be persisted to disk.

    FileLock timeout after 3 attempts means the caller MUST NOT treat the
    item as saved — otherwise the in-memory state diverges from disk and a
    crash causes a duplicate push.
    """


class StateReadError(StateWriteError):
    """Raised when an EXISTING state file cannot be read or parsed.

    Fail-closed: a corrupted or unreadable pushed ledger must abort the send
    path (0 POSTs) rather than silently assume "not pushed" — the latter is
    exactly how duplicate pushes happen. Missing files are fine (empty set);
    only a present-but-broken file triggers this. Subclasses StateWriteError
    so existing ``except StateWriteError`` handlers treat it as a fatal
    state error too.
    """


def _atomic_write(path: Path, text: str) -> None:
    """Write ``text`` to ``path`` atomically: tmp → flush+fsync → rename.

    The fsync before rename lowers the window where a system-level crash
    loses the last write (rename is atomic on the same filesystem, but
    the tmp file's data may still be in the page cache). After the replace
    the PARENT DIRECTORY is fsynced so the rename itself is durable; on
    filesystems that do not support directory fsync the EINVAL/EBADF is
    ignored (the file-level fsync + atomic rename still apply).

    OSError (disk full / ENOSPC, permission denied, ...) is wrapped into
    ``StateWriteError`` so every write entry point surfaces a single error
    type to callers — but ONLY for failures before the rename commits. A
    half-written tmp file is removed on failure; the target file itself is
    never unlinked.

    ``chmod(0o600)`` happens on the tmp file BEFORE the irreversible
    rename — chmod-after-rename would briefly expose the new ledger with
    umask permissions AND could turn an already-successful write into a
    fake ``StateWriteError``. For the same reason a parent-directory fsync
    failure AFTER the rename only logs a warning (the data is already
    committed; failing now would falsely report a write error).
    """
    tmp = path.with_suffix(path.suffix + ".tmp")
    try:
        with open(tmp, "w") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o600)
        tmp.replace(path)
    except OSError as e:
        # Best-effort cleanup; never mask the original write error.
        try:
            tmp.unlink(missing_ok=True)
        except OSError as cleanup_err:
            log.warning("Could not remove tmp state file %s: %s", tmp, cleanup_err)
        raise StateWriteError(
            f"OSError writing state file {path}: {e} (errno: {e.errno})"
        ) from e
    # The rename committed — the write has succeeded. Best-effort parent-dir
    # fsync so the rename itself is durable; any failure here (including
    # filesystems without dir-fsync support) is a warning, never a fake
    # StateWriteError for data already on disk.
    try:
        dir_fd = os.open(path.parent, os.O_RDONLY)
    except OSError:
        dir_fd = None
    if dir_fd is not None:
        try:
            os.fsync(dir_fd)
        except OSError as e:
            if e.errno not in (22, 9):  # EINVAL / EBADF
                log.warning("Parent dir fsync failed for %s: %s", path, e)
        finally:
            os.close(dir_fd)


def _safe_user_token(username: str) -> str:
    return re.sub(r"[^a-zA-Z0-9]", "_", username)


def _safe_chat_token(chat_id: str) -> str:
    """Filesystem-safe token for a chat id (``-100123`` → ``_100123``)."""
    return re.sub(r"[^a-zA-Z0-9]", "_", str(chat_id))


def _read_int_set_strict(path: Path) -> set[int]:
    """Read a JSON int-array ledger FAIL-CLOSED.

    Missing file → empty set. An existing file that cannot be read
    (OSError), parsed (JSONDecodeError) or coerced to ``set[int]``
    (non-array top level, non-integer members) raises ``StateReadError``;
    the corrupted original is left untouched on disk.
    """
    if not path.exists():
        return set()
    try:
        raw = json.loads(path.read_text())
        if not isinstance(raw, list):
            raise TypeError(f"ledger top level is {type(raw).__name__}, not a list")
        return {int(v) for v in raw}
    except (OSError, json.JSONDecodeError, TypeError, ValueError) as e:
        raise StateReadError(
            f"Unreadable state ledger {path}: {type(e).__name__}: {e} "
            "(fail-closed: NOT falling back to an empty set)"
        ) from e


_SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}$")
_HASH_CHUNK_BYTES = 1024 * 1024
# Pending (in-flight) content-hash claims block duplicate sends immediately
# without prematurely retiring competing item_ids while the owner upload could
# still DEFINITELY_NOT_SENT roll back. Worst-case single send duration is
# 3x pre-flight 429 waits (3 * 61s = 183s) + video connect/read (10 + 600s)
# = ~793s < 900s. After this grace window, an uncommitted pending entry
# (e.g. SIGKILL mid-send) is treated as terminal so competing IDs retire
# instead of looping forever.
_HASH_PENDING_GRACE_SECONDS = 900.0
_BACKFILL_IMAGE_EXTS = frozenset({".jpeg", ".jpg", ".png", ".webp", ".gif"})
_BACKFILL_VIDEO_EXTS = frozenset({".mp4", ".webm", ".mov"})

# On-disk hash ledger value: committed int item_id, or active in-flight dict
# {"id": int, "pending": True, "ts": float}.
HashEntry = int | dict[str, Any]


def compute_file_sha256(path: Path) -> str:
    """Stream-hash ``path`` with SHA-256 and return lowercase 64-char hex.

    Reads in 1 MiB chunks so large videos stay O(1) in memory. Propagates
    ``OSError`` so callers treat unreadable/missing files fail-closed.
    """
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(_HASH_CHUNK_BYTES):
            h.update(chunk)
    return h.hexdigest()


def _normalize_content_hash(content_hash: str) -> str:
    """Validate and normalize a SHA-256 hex digest."""
    if not isinstance(content_hash, str):
        raise TypeError(f"Invalid SHA-256 digest type: {type(content_hash).__name__}")
    norm = content_hash.lower()
    if not _SHA256_HEX_RE.match(norm):
        raise ValueError(f"Invalid SHA-256 hex digest: {content_hash!r}")
    return norm


def _parse_hash_entry(entry: HashEntry) -> tuple[int, bool, float]:
    """Return ``(owner_id, is_pending, pending_ts)`` for a validated entry."""
    if isinstance(entry, int):
        return entry, False, 0.0
    return int(entry["id"]), bool(entry.get("pending", False)), float(entry.get("ts", 0.0))


def _is_active_pending_hash(entry: HashEntry, now: float | None = None) -> bool:
    """True when ``entry`` is an in-flight claim still within the grace window."""
    _owner_id, is_pending, ts = _parse_hash_entry(entry)
    if not is_pending:
        return False
    cur = time.time() if now is None else now
    return (cur - ts) < _HASH_PENDING_GRACE_SECONDS


def _read_hash_map_strict(path: Path) -> dict[str, HashEntry]:
    """Read a JSON object mapping sha256_hex -> committed id or pending entry — FAIL-CLOSED.

    Missing file → empty dict. Corrupt / unreadable / malformed file raises
    ``StateReadError`` immediately (never silently falls back to empty).
    """
    if not path.exists():
        return {}
    try:
        raw = json.loads(path.read_text())
        if not isinstance(raw, dict):
            raise TypeError(
                f"expected JSON object, got {type(raw).__name__}"
            )
        out: dict[str, HashEntry] = {}
        for k, v in raw.items():
            if not isinstance(k, str) or not _SHA256_HEX_RE.match(k):
                raise ValueError(f"invalid SHA-256 key {k!r}")
            if not isinstance(v, bool) and isinstance(v, int):
                out[k] = v
            elif isinstance(v, dict):
                vid = v.get("id")
                vpending = v.get("pending")
                if "ts" not in v:
                    raise ValueError(f"missing pending ts for hash {k[:16]}")
                vts = v["ts"]
                if isinstance(vid, bool) or not isinstance(vid, int):
                    raise TypeError(f"invalid pending id {vid!r} for hash {k[:16]}")
                if not isinstance(vpending, bool):
                    raise TypeError(f"invalid pending flag {vpending!r} for hash {k[:16]}")
                if isinstance(vts, bool) or not isinstance(vts, (int, float)):
                    raise TypeError(f"invalid pending ts {vts!r} for hash {k[:16]}")
                out[k] = {"id": vid, "pending": vpending, "ts": float(vts)} if vpending else vid
            else:
                raise TypeError(
                    f"invalid entry {v!r} for hash {k[:16]}"
                )
        return out
    except (OSError, json.JSONDecodeError, TypeError, ValueError) as e:
        raise StateReadError(
            f"Unreadable content-hash ledger {path}: {type(e).__name__}: {e} "
            "(fail-closed: NOT falling back to an empty map)"
        ) from e


def _revert_file_state(
    path: Path,
    existed: bool,
    prev_text: str | None,
    *,
    label: str,
) -> None:
    """Best-effort restore of a ledger file after a sibling write failure."""
    if not existed:
        try:
            path.unlink(missing_ok=True)
        except OSError as revert_err:
            log.error(
                "Could not remove newly created %s (%s): %s",
                label, path.name, revert_err,
            )
        return
    if prev_text is None:
        return
    try:
        _atomic_write(path, prev_text)
    except StateWriteError as revert_err:
        log.error(
            "Could not revert %s (%s): %s",
            label, path.name, revert_err,
        )


def seen_file_for_user(seen_dir: Path, tg_id: str, username: str) -> Path:
    """Get the per-user seen IDs file path.

    Each (Telegram user, Civitai user) pair has its own independent file
    so that different Telegram accounts have separate download progress.
    """
    safe_username = re.sub(r"[^a-zA-Z0-9]", "_", username)
    seen_dir.mkdir(parents=True, exist_ok=True)
    return seen_dir / f"seen_ids_{tg_id}_{safe_username}.json"


def load_seen_ids(seen_dir: Path, tg_id: str, username: str) -> set[int]:
    """Load seen IDs for a specific (Telegram user, Civitai user) pair.

    Corrupt / unreadable files → empty set + warning (the seen ledger only
    tracks download progress — a lost entry costs a re-download, never a
    duplicate push, so the fail-open policy stays for seen only).
    """
    path = seen_file_for_user(seen_dir, tg_id, username)
    if not path.exists():
        return set()
    try:
        return set(json.loads(path.read_text()))
    except (json.JSONDecodeError, OSError, TypeError, ValueError):
        log.warning("Corrupt seen IDs file for @%s, starting empty", username)
        return set()


def _save_lock_path(seen_dir: Path, name: str = "save") -> Path:
    """Per-seen_dir lock file. Keeping the lock inside the data directory
    means the global bot lock doesn't serialize unrelated writes; only
    writers targeting the same seen_dir (which is the only case that can
    actually race) contend."""
    seen_dir.mkdir(parents=True, exist_ok=True)
    return seen_dir / f".{name}.lock"


def save_seen_ids(seen_dir: Path, tg_id: str, username: str, ids: set[int]) -> None:
    """Save seen IDs for a specific (Telegram user, Civitai user) pair.

    Raises ``StateWriteError`` if the file lock cannot be acquired after 3
    attempts — callers must treat the save as failed (the in-memory set
    was not persisted).
    """
    path = seen_file_for_user(seen_dir, tg_id, username)
    lock_path = _save_lock_path(seen_dir, name="seen")
    for attempt in range(3):
        try:
            with FileLock(str(lock_path), timeout=10):
                # Atomic write: temp file + fsync + rename to prevent corruption on crash
                _atomic_write(path, json.dumps(sorted(ids), indent=2))
            log.info("Saved %d seen IDs for @%s", len(ids), username)
            return
        except Timeout:
            if attempt < 2:
                time.sleep(2)
            else:
                raise StateWriteError(
                    f"Timeout saving {len(ids)} seen IDs for @{username} "
                    f"after 3 attempts (lock: {lock_path})"
                )


def pushed_file_for_user(pushed_dir: Path, tg_id: str, username: str) -> Path:
    """Per (tg_id, creator) pushed-ledger path.

    Kept alongside the global chat ledger: it feeds hole-window progress
    (run_incremental's safe_lower_bound) and the weekly report. Every write
    through the claim/rollback primitives keeps the two ledgers in sync.
    """
    safe_username = re.sub(r"[^a-zA-Z0-9]", "_", username)
    pushed_dir.mkdir(parents=True, exist_ok=True)
    return pushed_dir / f"pushed_ids_{tg_id}_{safe_username}.json"


def pushed_chat_file(pushed_dir: Path, chat_id: str) -> Path:
    """Global per-target-chat dedup ledger path.

    Keyed by the chat the media is pushed to — the channel that would
    receive a duplicate — not by which subscriber's scan happened to send it.
    """
    pushed_dir.mkdir(parents=True, exist_ok=True)
    return pushed_dir / f"pushed_chat_{_safe_chat_token(chat_id)}.json"


def pushed_hashes_file(pushed_dir: Path, chat_id: str) -> Path:
    """Global per-target-chat content-hash (SHA-256) dedup ledger path."""
    pushed_dir.mkdir(parents=True, exist_ok=True)
    return pushed_dir / f"pushed_hashes_{_safe_chat_token(chat_id)}.json"


def load_pushed_ids(pushed_dir: Path, tg_id: str, username: str) -> set[int]:
    """Load the per-(tg_id, creator) pushed ledger — FAIL-CLOSED.

    Missing file → empty set. An existing but unreadable/corrupt file raises
    ``StateReadError``: assuming empty would let the next scan re-push every
    historical ID.
    """
    return _read_int_set_strict(pushed_file_for_user(pushed_dir, tg_id, username))


def _read_legacy_push_state_ids_strict(path: Path) -> set[int]:
    """Read one legacy ``inflight_push_*`` / ``pending_push_*`` file — STRICT.

    Same fail-closed contract as ``absorb_legacy_push_states``: the top
    level must be a JSON dict and every key must coerce to ``int`` — any
    unreadable / non-JSON / non-dict / non-int-key file raises
    ``StateReadError`` immediately and the original is NEVER unlinked.
    """
    try:
        raw = json.loads(path.read_text())
        if not isinstance(raw, dict):
            raise TypeError(
                f"legacy push state top level is "
                f"{type(raw).__name__}, not a dict"
            )
        return {int(k) for k in raw}
    except (OSError, json.JSONDecodeError, TypeError, ValueError) as e:
        raise StateReadError(
            f"Unreadable legacy push state {path}: "
            f"{type(e).__name__}: {e} (fail-closed: file "
            f"kept, aborting scan — NOT resending)"
        ) from e


def _ensure_chat_ledger_locked(pushed_dir: Path, chat_id: str) -> set[int]:
    """Load/init the global per-chat pushed ledger — caller holds .pushed.lock.

    Single first-touch entry point shared by every pushed-ledger primitive
    (``load_chat_pushed_ids``, ``claim_push_slot``, ``rollback_push_slot``,
    ``absorb_legacy_push_states``) so the upgrade migration is identical no
    matter which production caller runs first — whichever entry runs first
    merges ALL historical IDs before the chat ledger exists, so no caller
    can seal an empty ledger before the merge.

    If ``pushed_chat_{chat_id}.json`` exists it is read strictly
    (``StateReadError`` on corruption). If it does not exist yet — the
    pre-upgrade layout — the IDs of EVERY ``pushed_ids_*.json`` AND every
    legacy ``inflight_push_*.json`` / ``pending_push_*.json`` under
    ``pushed_dir`` are unioned into it and atomically persisted under the
    lock, so an upgraded install never re-pushes its history (nor an
    uncertain inflight/pending item) regardless of which (tg_id, username)
    scan runs first — including a cross-subscriber ``claim_push_slot`` that
    runs before any ``absorb_legacy_push_states``. ANY corrupt historical
    file raises ``StateReadError`` (fail-closed): a partial migration
    would permanently lose unknown pushed IDs and re-push history.

    The fully-parsed legacy inflight/pending files are left on disk for
    ``absorb_legacy_push_states`` to delete once it has also folded their
    IDs into the per-(tg_id, username) ledger — keeping this migration
    side-effect-free for the user ledger while making ``absorb`` still
    authoritative for legacy-file cleanup (and still idempotent).
    """
    path = pushed_chat_file(pushed_dir, chat_id)
    if path.exists():
        return _read_int_set_strict(path)
    merged: set[int] = set()
    for legacy in sorted(pushed_dir.glob("pushed_ids_*.json")):
        merged.update(_read_int_set_strict(legacy))
    for legacy in sorted(pushed_dir.glob("inflight_push_*.json")):
        merged.update(_read_legacy_push_state_ids_strict(legacy))
    for legacy in sorted(pushed_dir.glob("pending_push_*.json")):
        merged.update(_read_legacy_push_state_ids_strict(legacy))
    _atomic_write(path, json.dumps(sorted(merged), indent=2))
    if merged:
        log.info(
            "Migrated %d historical pushed IDs into the global chat ledger %s",
            len(merged), path.name,
        )
    return merged


def load_chat_pushed_ids(pushed_dir: Path, chat_id: str) -> set[int]:
    """Load the global per-chat pushed ledger — FAIL-CLOSED.

    Thin locked wrapper around ``_ensure_chat_ledger_locked``: the first-use
    historical ``pushed_ids_*.json`` union now happens INSIDE .pushed.lock
    so a concurrent claim can never be clobbered by a stale merge, and no
    other entry point can race the ledger into existence without history.
    """
    lock_path = _save_lock_path(pushed_dir, name="pushed")
    for attempt in range(3):
        try:
            with FileLock(str(lock_path), timeout=10):
                return _ensure_chat_ledger_locked(pushed_dir, chat_id)
        except Timeout:
            if attempt < 2:
                time.sleep(2)
            else:
                raise StateWriteError(
                    f"Timeout loading chat pushed ledger for chat {chat_id} "
                    f"after 3 attempts (lock: {lock_path})"
                )


def load_chat_pushed_hashes(pushed_dir: Path, chat_id: str) -> dict[str, int]:
    """Load the global per-chat SHA-256 content-hash ledger — FAIL-CLOSED.

    Returns ``{sha256_hex: owner_item_id}`` (covering both committed and
    in-flight pending entries).
    """
    hash_path = pushed_hashes_file(pushed_dir, chat_id)
    lock_path = _save_lock_path(pushed_dir, name="pushed")
    for attempt in range(3):
        try:
            with FileLock(str(lock_path), timeout=10):
                raw = _read_hash_map_strict(hash_path)
                return {k: _parse_hash_entry(v)[0] for k, v in raw.items()}
        except Timeout:
            if attempt < 2:
                time.sleep(2)
            else:
                raise StateWriteError(
                    f"Timeout loading content-hash ledger for chat {chat_id} "
                    f"after 3 attempts (lock: {lock_path})"
                )


def save_pushed_ids(pushed_dir: Path, tg_id: str, username: str, ids: set[int]) -> None:
    """Persist pushed IDs, merging with any on-disk set under the lock.

    Merge-on-write avoids clobbering IDs saved by a concurrent writer. The
    caller's ``ids`` set is updated in place to the merged result.

    Raises ``StateReadError`` when the existing file is corrupt (fail-closed:
    never rewrite a ledger from partial in-memory state) and
    ``StateWriteError`` on lock timeout — callers must NOT treat the item
    as pushed in either case.
    """
    path = pushed_file_for_user(pushed_dir, tg_id, username)
    lock_path = _save_lock_path(pushed_dir, name="pushed")
    for attempt in range(3):
        try:
            with FileLock(str(lock_path), timeout=10):
                on_disk = _read_int_set_strict(path)
                merged = on_disk | set(ids)
                _atomic_write(path, json.dumps(sorted(merged), indent=2))
                # Keep caller set in sync with the merged disk view.
                ids.clear()
                ids.update(merged)
            log.info("Saved %d pushed IDs for @%s", len(merged), username)
            return
        except Timeout:
            if attempt < 2:
                time.sleep(2)
            else:
                raise StateWriteError(
                    f"Timeout saving {len(ids)} pushed IDs for @{username} "
                    f"after 3 attempts (lock: {lock_path})"
                )


# ---------------------------------------------------------------------------
# Strict at-most-once claim primitives (single shared .pushed.lock)
# ---------------------------------------------------------------------------


def _record_id_pair_locked(
    chat_path: Path,
    user_path: Path,
    *,
    chat_path_existed: bool,
    chat_ids: set[int],
    user_ids: set[int],
    item_id: int,
) -> tuple[str, str]:
    """Write ``item_id`` to both chat and user ledgers (caller holds .pushed.lock).

    Returns ``(prev_chat_text, prev_user_text)`` for downstream rollback if a
    sibling write fails. Reverts ``chat_path`` if ``user_path`` fails.
    """
    prev_chat_text = json.dumps(sorted(chat_ids), indent=2)
    prev_user_text = json.dumps(sorted(user_ids), indent=2)
    _atomic_write(chat_path, json.dumps(sorted(chat_ids | {item_id}), indent=2))
    try:
        _atomic_write(
            user_path, json.dumps(sorted(user_ids | {item_id}), indent=2)
        )
    except StateWriteError:
        _revert_file_state(
            chat_path, chat_path_existed, prev_chat_text,
            label=f"chat-ledger claim for id={item_id}",
        )
        raise
    return prev_chat_text, prev_user_text


def retire_duplicate_content_if_seen(
    pushed_dir: Path,
    chat_id: str,
    tg_id: str,
    username: str,
    item_id: int,
    content_hash: str,
) -> tuple[bool, bool]:
    """Atomically check/retire ``item_id`` BEFORE compression if already seen/duplicate.

    Returns ``(should_skip, retired_in_id_ledgers)`` under ``.pushed.lock``:
    - ``(True, True)``: ``item_id`` is already in an ID ledger, OR
      ``content_hash`` belongs to a committed/stale owner still present in
      ``pushed_chat`` — ``item_id`` is written into both ID ledgers so future
      scans skip it without re-downloading.
    - ``(True, False)``: ``content_hash`` belongs to an active in-flight
      ``pending`` owner (still within ``_HASH_PENDING_GRACE_SECONDS`` and
      present in ``pushed_chat``) — skip sending now (0 POSTs) WITHOUT
      retiring ``item_id``, so if the owner rolls back on
      ``DEFINITELY_NOT_SENT``, ``item_id`` remains eligible on the next scan.
    - ``(False, False)``: ``content_hash`` is unseen, OR is an orphaned/dangling
      hash whose owner is absent from ``pushed_chat`` — touch nothing on disk
      so the caller compresses outside the lock and heals/claims in
      ``claim_push_slot``.

    Fail-closed: raises ``StateReadError`` on any corrupt ledger and
    ``StateWriteError`` on lock timeout or disk error.
    """
    norm_hash = _normalize_content_hash(content_hash)
    chat_path = pushed_chat_file(pushed_dir, chat_id)
    user_path = pushed_file_for_user(pushed_dir, tg_id, username)
    hash_path = pushed_hashes_file(pushed_dir, chat_id)
    lock_path = _save_lock_path(pushed_dir, name="pushed")
    for attempt in range(3):
        try:
            with FileLock(str(lock_path), timeout=10):
                chat_path_existed = chat_path.exists()
                chat_ids = _ensure_chat_ledger_locked(pushed_dir, chat_id)
                user_ids = _read_int_set_strict(user_path)
                hash_map = _read_hash_map_strict(hash_path)
                if item_id in chat_ids or item_id in user_ids:
                    return True, True
                entry = hash_map.get(norm_hash)
                if entry is None:
                    return False, False
                orig_id, _is_pending, _ts = _parse_hash_entry(entry)
                # Dangling hash whose owner is no longer in chat_ids (e.g.
                # interrupted rollback): never treat as delivered; let
                # claim_push_slot heal and claim cleanly.
                if orig_id not in chat_ids:
                    return False, False
                if _is_active_pending_hash(entry):
                    log.info(
                        "Content hash %s is currently in-flight for id=%d; "
                        "deferring id=%d for @%s to next scan (chat=%s)",
                        norm_hash[:16], orig_id, item_id, username, chat_id,
                    )
                    return True, False
                _record_id_pair_locked(
                    chat_path,
                    user_path,
                    chat_path_existed=chat_path_existed,
                    chat_ids=chat_ids,
                    user_ids=user_ids,
                    item_id=item_id,
                )
                log.info(
                    "Duplicate content skipped for @%s: id=%d matches "
                    "already-pushed id=%d (sha256=%s, chat=%s)",
                    username, item_id, orig_id, norm_hash[:16], chat_id,
                )
                return True, True
        except Timeout:
            if attempt < 2:
                time.sleep(2)
            else:
                raise StateWriteError(
                    f"Timeout checking duplicate content for id={item_id} "
                    f"@{username} after 3 attempts (lock: {lock_path})"
                )


def claim_push_slot(
    pushed_dir: Path,
    chat_id: str,
    tg_id: str,
    username: str,
    item_id: int,
    *,
    content_hash: str | None = None,
) -> bool:
    """Atomically claim ``item_id`` (and optional ``content_hash``) under .pushed.lock.

    Crash-safe write order: ``pushed_hashes`` (pending) → ``pushed_chat`` →
    ``pushed_ids``. If the process hard-crashes after writing ``pushed_hashes``
    but before ``pushed_chat``, the hash entry's owner is absent from
    ``pushed_chat`` and is self-healed as dangling on the next attempt; if it
    crashes after ``pushed_chat``, both the ID and its content hash are already
    recorded so neither ID nor re-uploaded bytes can duplicate.

    When ``content_hash`` matches an existing entry whose owner is in
    ``pushed_chat``:
    - If the owner's hash entry is committed (or stale pending), ``item_id`` is
      retired into both ID ledgers and ``False`` is returned (0 POSTs).
    - If the owner's hash entry is actively ``pending`` (in-flight upload),
      ``False`` is returned WITHOUT retiring ``item_id`` so an owner rollback
      leaves ``item_id`` free to deliver on the next scan.
    - If the hash entry's owner is absent from ``pushed_chat`` (dangling
      rollback residue), the stale hash is healed and claimed for ``item_id``.

    Fail-closed: ``StateReadError`` when any existing ledger is corrupt;
    ``StateWriteError`` on lock timeout or disk failure. Never swallows.
    """
    norm_hash = (
        _normalize_content_hash(content_hash)
        if content_hash is not None
        else None
    )
    chat_path = pushed_chat_file(pushed_dir, chat_id)
    user_path = pushed_file_for_user(pushed_dir, tg_id, username)
    hash_path = pushed_hashes_file(pushed_dir, chat_id)
    lock_path = _save_lock_path(pushed_dir, name="pushed")
    for attempt in range(3):
        try:
            with FileLock(str(lock_path), timeout=10):
                chat_path_existed = chat_path.exists()
                hash_path_existed = hash_path.exists()
                chat_ids = _ensure_chat_ledger_locked(pushed_dir, chat_id)
                user_ids = _read_int_set_strict(user_path)
                hash_map = (
                    _read_hash_map_strict(hash_path)
                    if norm_hash is not None
                    else None
                )
                if item_id in chat_ids or item_id in user_ids:
                    return False
                if norm_hash is not None and hash_map is not None and norm_hash in hash_map:
                    entry = hash_map[norm_hash]
                    orig_id, _is_pending, _ts = _parse_hash_entry(entry)
                    if orig_id in chat_ids:
                        if _is_active_pending_hash(entry):
                            log.info(
                                "Content hash %s is currently in-flight for id=%d; "
                                "deferring id=%d for @%s to next scan (chat=%s)",
                                norm_hash[:16], orig_id, item_id, username, chat_id,
                            )
                            return False
                        _record_id_pair_locked(
                            chat_path,
                            user_path,
                            chat_path_existed=chat_path_existed,
                            chat_ids=chat_ids,
                            user_ids=user_ids,
                            item_id=item_id,
                        )
                        log.info(
                            "Duplicate content skipped for @%s: id=%d matches "
                            "already-pushed id=%d (sha256=%s, chat=%s)",
                            username, item_id, orig_id, norm_hash[:16], chat_id,
                        )
                        return False
                    # Owner absent from chat_ids: dangling rollback residue —
                    # self-heal by overwriting with this new claim below.
                    log.warning(
                        "Healing dangling content hash %s (former owner id=%d "
                        "not in chat ledger) for id=%d @%s",
                        norm_hash[:16], orig_id, item_id, username,
                    )

                prev_hash_text: str | None = None
                wrote_hash = False
                if norm_hash is not None and hash_map is not None:
                    prev_hash_text = (
                        json.dumps(hash_map, indent=2, sort_keys=True)
                        if hash_path_existed
                        else None
                    )
                    new_hashes = dict(hash_map)
                    new_hashes[norm_hash] = {
                        "id": item_id,
                        "pending": True,
                        "ts": time.time(),
                    }
                    _atomic_write(
                        hash_path,
                        json.dumps(new_hashes, indent=2, sort_keys=True),
                    )
                    wrote_hash = True
                try:
                    _record_id_pair_locked(
                        chat_path,
                        user_path,
                        chat_path_existed=chat_path_existed,
                        chat_ids=chat_ids,
                        user_ids=user_ids,
                        item_id=item_id,
                    )
                except StateWriteError:
                    if wrote_hash:
                        _revert_file_state(
                            hash_path, hash_path_existed, prev_hash_text,
                            label=f"content-hash claim for id={item_id}",
                        )
                    raise
                return True
        except Timeout:
            if attempt < 2:
                time.sleep(2)
            else:
                raise StateWriteError(
                    f"Timeout claiming push slot id={item_id} for @{username} "
                    f"after 3 attempts (lock: {lock_path})"
                )


def commit_push_slot_hash(
    pushed_dir: Path,
    chat_id: str,
    item_id: int,
    content_hash: str,
) -> None:
    """Promote an in-flight pending content hash owned by ``item_id`` to committed.

    Called after a terminal non-rollback outcome (``DELIVERED_OK``,
    ``REJECTED_PERMANENT``, or ``UNCERTAIN_NO_ROLLBACK``) so future duplicates
    retire immediately instead of waiting for the pending grace window.
    No-op if already committed or owned by another ID.
    """
    norm_hash = _normalize_content_hash(content_hash)
    hash_path = pushed_hashes_file(pushed_dir, chat_id)
    lock_path = _save_lock_path(pushed_dir, name="pushed")
    for attempt in range(3):
        try:
            with FileLock(str(lock_path), timeout=10):
                hash_map = _read_hash_map_strict(hash_path)
                entry = hash_map.get(norm_hash)
                if entry is None:
                    return
                owner_id, is_pending, _ts = _parse_hash_entry(entry)
                if owner_id != item_id or not is_pending:
                    return
                new_hashes = dict(hash_map)
                new_hashes[norm_hash] = item_id
                _atomic_write(
                    hash_path,
                    json.dumps(new_hashes, indent=2, sort_keys=True),
                )
                return
        except Timeout:
            if attempt < 2:
                time.sleep(2)
            else:
                raise StateWriteError(
                    f"Timeout committing content hash for id={item_id} "
                    f"chat={chat_id} after 3 attempts (lock: {lock_path})"
                )


def rollback_push_slot(
    pushed_dir: Path,
    chat_id: str,
    tg_id: str,
    username: str,
    item_id: int,
    *,
    content_hash: str | None = None,
) -> None:
    """Remove owned ``content_hash`` and ``item_id`` from ledgers under .pushed.lock.

    Crash-safe delete order: ``pushed_hashes`` FIRST → ``pushed_ids`` →
    ``pushed_chat``. Deleting the hash first guarantees a hard crash mid-
    rollback can NEVER leave a dangling hash whose owner was already erased
    from the ID ledgers. Delta-write only: ALL required ledgers are read first
    (fail-closed), a ``content_hash`` entry is removed ONLY if owned by
    ``item_id``, and sibling write failures restore earlier writes symmetrically.
    """
    norm_hash = (
        _normalize_content_hash(content_hash)
        if content_hash is not None
        else None
    )
    chat_path = pushed_chat_file(pushed_dir, chat_id)
    user_path = pushed_file_for_user(pushed_dir, tg_id, username)
    hash_path = pushed_hashes_file(pushed_dir, chat_id)
    lock_path = _save_lock_path(pushed_dir, name="pushed")
    for attempt in range(3):
        try:
            with FileLock(str(lock_path), timeout=10):
                chat_ids = _ensure_chat_ledger_locked(pushed_dir, chat_id)
                user_ids = _read_int_set_strict(user_path)
                hash_map = (
                    _read_hash_map_strict(hash_path)
                    if norm_hash is not None
                    else None
                )
                drop_chat = item_id in chat_ids
                drop_user = item_id in user_ids
                drop_hash = (
                    norm_hash is not None
                    and hash_map is not None
                    and norm_hash in hash_map
                    and _parse_hash_entry(hash_map[norm_hash])[0] == item_id
                )
                prev_hash_text = (
                    json.dumps(hash_map, indent=2, sort_keys=True)
                    if drop_hash and hash_map is not None
                    else None
                )
                prev_user_text = (
                    json.dumps(sorted(user_ids), indent=2) if drop_user else None
                )
                if drop_hash and hash_map is not None and norm_hash is not None:
                    new_hashes = dict(hash_map)
                    new_hashes.pop(norm_hash, None)
                    _atomic_write(
                        hash_path,
                        json.dumps(new_hashes, indent=2, sort_keys=True),
                    )
                try:
                    if drop_user:
                        user_ids.discard(item_id)
                        _atomic_write(
                            user_path, json.dumps(sorted(user_ids), indent=2)
                        )
                except StateWriteError:
                    if drop_hash:
                        _revert_file_state(
                            hash_path, True, prev_hash_text,
                            label=f"content-hash rollback for id={item_id}",
                        )
                    raise
                try:
                    if drop_chat:
                        chat_ids.discard(item_id)
                        _atomic_write(
                            chat_path, json.dumps(sorted(chat_ids), indent=2)
                        )
                except StateWriteError:
                    if drop_user:
                        _revert_file_state(
                            user_path, True, prev_user_text,
                            label=f"user-ledger rollback for id={item_id}",
                        )
                    if drop_hash:
                        _revert_file_state(
                            hash_path, True, prev_hash_text,
                            label=f"content-hash rollback for id={item_id}",
                        )
                    raise
                return
        except Timeout:
            if attempt < 2:
                time.sleep(2)
            else:
                raise StateWriteError(
                    f"Timeout rolling back push slot id={item_id} for @{username} "
                    f"after 3 attempts (lock: {lock_path})"
                )


def backfill_pushed_hashes_from_downloads(
    pushed_dir: Path,
    chat_id: str,
    output_dir: Path,
) -> tuple[int, int]:
    """Seed ``pushed_hashes_{chat_id}.json`` from already-pushed cached media.

    Only non-empty regular image files directly in ``output_dir`` and video
    files directly in ``output_dir/videos/`` whose ASCII integer stem is in
    ``pushed_chat_{chat_id}.json`` are hashed (at most one file per ``item_id``).
    Hashing runs OUTSIDE ``.pushed.lock``; before writing under ``.pushed.lock``,
    ``pushed_chat`` is re-read so any ID rolled back during hashing is skipped.
    Existing hash mappings are never overwritten, and on duplicate cached files
    the earliest ``item_id`` wins. Returns ``(scanned_count, added_count)``.
    """
    chat_ids = load_chat_pushed_ids(pushed_dir, chat_id)
    if not output_dir.exists() or not chat_ids:
        return 0, 0

    resolved_root = output_dir.resolve()
    by_item_id: dict[int, Path] = {}
    scan_specs: list[tuple[Path, frozenset[str]]] = [
        (output_dir, _BACKFILL_IMAGE_EXTS),
    ]
    videos_dir = output_dir / "videos"
    if videos_dir.is_dir() and not videos_dir.is_symlink():
        scan_specs.append((videos_dir, _BACKFILL_VIDEO_EXTS))

    for directory, allowed_exts in scan_specs:
        try:
            entries = sorted(directory.iterdir(), key=lambda p: p.name)
        except OSError as e:
            raise StateWriteError(
                f"Cannot list cache directory {directory} for hash backfill: {e}"
            ) from e
        for fpath in entries:
            if fpath.is_symlink() or not fpath.is_file():
                continue
            if fpath.suffix.lower() not in allowed_exts:
                continue
            if not (fpath.stem.isascii() and fpath.stem.isdigit()):
                continue
            item_id = int(fpath.stem)
            if item_id not in chat_ids or item_id in by_item_id:
                continue
            try:
                if not fpath.resolve().is_relative_to(resolved_root):
                    continue
                if fpath.stat().st_size <= 0:
                    continue
            except OSError:
                continue
            by_item_id[item_id] = fpath

    computed: dict[str, list[int]] = {}
    scanned = 0
    for item_id in sorted(by_item_id):
        fpath = by_item_id[item_id]
        try:
            digest = compute_file_sha256(fpath)
        except OSError as e:
            log.warning("Could not hash %s during backfill: %s", fpath.name, e)
            continue
        scanned += 1
        computed.setdefault(digest, []).append(item_id)

    if not computed:
        return scanned, 0

    hash_path = pushed_hashes_file(pushed_dir, chat_id)
    lock_path = _save_lock_path(pushed_dir, name="pushed")
    for attempt in range(3):
        try:
            with FileLock(str(lock_path), timeout=10):
                # Re-read authoritative chat ledger under the lock so:
                # 1) an ID rolled back while hashing is skipped (falling back
                #    to the next live ID sharing the same digest, if any);
                # 2) a dangling entry whose recorded owner is absent from
                #    live_chat_ids (e.g. crash between hash & chat rename in
                #    claim_push_slot) is healed with the live pushed owner.
                live_chat_ids = _ensure_chat_ledger_locked(pushed_dir, chat_id)
                existing = _read_hash_map_strict(hash_path)
                merged = dict(existing)
                added = 0
                for digest, item_ids in computed.items():
                    live_owner = next(
                        (iid for iid in item_ids if iid in live_chat_ids),
                        None,
                    )
                    if live_owner is None:
                        continue
                    cur_entry = merged.get(digest)
                    if cur_entry is not None:
                        cur_owner = _parse_hash_entry(cur_entry)[0]
                        if cur_owner in live_chat_ids:
                            continue
                    merged[digest] = live_owner
                    added += 1
                if added > 0:
                    _atomic_write(
                        hash_path,
                        json.dumps(merged, indent=2, sort_keys=True),
                    )
                return scanned, added
        except Timeout:
            if attempt < 2:
                time.sleep(2)
            else:
                raise StateWriteError(
                    f"Timeout backfilling content hashes for chat {chat_id} "
                    f"after 3 attempts (lock: {lock_path})"
                )


def absorb_legacy_push_states(
    pushed_dir: Path,
    chat_id: str,
    tg_id: str,
    username: str,
) -> None:
    """Zero-resend absorption of legacy inflight/pending state files.

    Upgrades from the pre-strict-at-most-once design leave
    ``inflight_push_{tg_id}_{user}.json`` / ``pending_push_{tg_id}_{user}.json``
    files behind. Every ID they contain is uncertain-or-worse; re-sending
    would duplicate pushes for items that were in fact delivered. Under the
    shared lock all IDs are merged into BOTH pushed ledgers and the legacy
    files are deleted, so the old state costs zero re-sends. (The chat-ledger
    half of this merge may already have happened inside
    ``_ensure_chat_ledger_locked`` — absorb is idempotent either way.)

    FAIL-CLOSED: any legacy file that cannot be read, is not valid JSON, is
    not a dict at the top level, or contains a non-integer key raises
    ``StateReadError`` IMMEDIATELY — the corrupt original is NEVER
    ``unlink()``ed, so the only proof an item may already have been pushed
    is never destroyed. Returns the absorbed ID set so callers can sync
    their in-memory pushed set.
    """
    chat_path = pushed_chat_file(pushed_dir, chat_id)
    user_path = pushed_file_for_user(pushed_dir, tg_id, username)
    lock_path = _save_lock_path(pushed_dir, name="pushed")
    for attempt in range(3):
        try:
            with FileLock(str(lock_path), timeout=10):
                # First-use history migration MUST happen before anything
                # else touches the chat ledger — and before a first-ever
                # absorb could seal a history-less ledger on disk.
                chat_ids = _ensure_chat_ledger_locked(pushed_dir, chat_id)
                absorbed: set[int] = set()
                parsed_ok: list[Path] = []
                legacy_files = [
                    _push_state_file(pushed_dir, "inflight", tg_id, username),
                    _push_state_file(pushed_dir, "pending", tg_id, username),
                ]
                for lf in legacy_files:
                    if not lf.exists():
                        continue
                    # Fail closed: NEVER unlink a file we could not
                    # fully parse — it is the only record that its IDs
                    # may already be delivered. Abort the whole absorb
                    # (and therefore the whole page scan) instead.
                    absorbed.update(_read_legacy_push_state_ids_strict(lf))
                    parsed_ok.append(lf)
                if absorbed:
                    user_ids = _read_int_set_strict(user_path)
                    _atomic_write(
                        chat_path,
                        json.dumps(sorted(chat_ids | absorbed), indent=2),
                    )
                    _atomic_write(
                        user_path,
                        json.dumps(sorted(user_ids | absorbed), indent=2),
                    )
                    log.warning(
                        "Absorbed %d legacy inflight/pending ID(s) into the "
                        "pushed ledgers for @%s (zero-resend upgrade)",
                        len(absorbed), username,
                    )
                # Only fully-parsed files are removed — every ID they held
                # is now durably in both ledgers (an empty dict means there
                # was nothing to absorb, so deleting it is also safe).
                for lf in parsed_ok:
                    try:
                        lf.unlink()
                    except OSError as e:
                        log.warning(
                            "Could not remove absorbed legacy state "
                            "file %s: %s", lf.name, e,
                        )
                return absorbed
        except Timeout:
            if attempt < 2:
                time.sleep(2)
            else:
                raise StateWriteError(
                    f"Timeout absorbing legacy push state for @{username} "
                    f"after 3 attempts (lock: {lock_path})"
                )


# ---------------------------------------------------------------------------
# Push history: durable id -> unix-ts log of successful pushes.
#
# This is the data source for the bot's weekly activity report (per-
# subscription push count over the last 7 days + last push date). Entries
# are recorded ONLY for DELIVERED_OK sends — the report counts real
# deliveries, never claims.
# ---------------------------------------------------------------------------

# Keep ~5 weeks of history: the weekly report window is 7 days and the
# "stale subscription" threshold is 14 days; 35 days bounds file growth
# while leaving ample margin for bot downtime around report time.
PUSH_HISTORY_RETENTION_DAYS = 35


def push_history_file_for_user(pushed_dir: Path, tg_id: str, username: str) -> Path:
    pushed_dir.mkdir(parents=True, exist_ok=True)
    return pushed_dir / f"push_history_{tg_id}_{_safe_user_token(username)}.json"


def load_push_history(pushed_dir: Path, tg_id: str, username: str) -> dict[int, float]:
    """Read-only load of the durable id -> unix-ts push history for one user.

    Corrupt / unreadable / missing file -> empty dict; the weekly report
    treats empty as "no push on record".
    """
    path = push_history_file_for_user(pushed_dir, tg_id, username)
    if not path.exists():
        return {}
    try:
        raw = json.loads(path.read_text())
        if not isinstance(raw, dict):
            return {}
        out: dict[int, float] = {}
        for k, v in raw.items():
            try:
                if isinstance(v, dict):
                    out[int(k)] = float(v.get("ts", 0))
                else:
                    out[int(k)] = float(v)
            except (TypeError, ValueError):
                continue
        return out
    except (json.JSONDecodeError, OSError, TypeError, ValueError):
        log.warning("Corrupt push history for @%s, starting empty", username)
        return {}


def record_push_history(
    pushed_dir: Path,
    tg_id: str,
    username: str,
    item_id: int,
    *,
    ts: float | None = None,
) -> None:
    """Append one successful push to the durable history (prunes by age).

    Raises ``StateWriteError`` if the lock cannot be acquired after 3
    attempts. Callers that treat history as best-effort (monitor.py's
    push-success path) wrap this in try/except and never fail a confirmed
    push because of it.
    """
    path = push_history_file_for_user(pushed_dir, tg_id, username)
    lock_path = _save_lock_path(pushed_dir, name="push_history")
    cutoff = time.time() - PUSH_HISTORY_RETENTION_DAYS * 86400
    for attempt in range(3):
        try:
            with FileLock(str(lock_path), timeout=10):
                data = load_push_history(pushed_dir, tg_id, username)
                data[item_id] = ts if ts is not None else time.time()
                data = {k: v for k, v in data.items() if v >= cutoff}
                _write_push_timestamps(path, data)
            return
        except Timeout:
            if attempt < 2:
                time.sleep(2)
            else:
                raise StateWriteError(
                    f"Timeout recording push history for @{username} "
                    f"after 3 attempts (lock: {lock_path})"
                )


# ---------------------------------------------------------------------------
# Legacy lifecycle helpers retained as thin no-ops / read-only shims so that
# pre-strict-at-most-once callers keep importing. All writes funnel into the
# update_push_timestamps / update_pending_map merge primitives.
# ---------------------------------------------------------------------------


def _push_state_file(state_dir: Path, kind: str, tg_id: str, username: str) -> Path:
    """kind is 'pending' or 'inflight'."""
    state_dir.mkdir(parents=True, exist_ok=True)
    return state_dir / f"{kind}_push_{tg_id}_{_safe_user_token(username)}.json"


def load_push_timestamps(state_dir: Path, kind: str, tg_id: str, username: str) -> dict[int, float]:
    """Load id → unix-ts map for inflight (simple floats). Corrupt/missing → empty."""
    path = _push_state_file(state_dir, kind, tg_id, username)
    if not path.exists():
        return {}
    try:
        raw = json.loads(path.read_text())
        if not isinstance(raw, dict):
            return {}
        out: dict[int, float] = {}
        for k, v in raw.items():
            try:
                # Allow legacy pending-style dicts if misread as inflight.
                if isinstance(v, dict):
                    out[int(k)] = float(v.get("ts", 0))
                else:
                    out[int(k)] = float(v)
            except (TypeError, ValueError):
                continue
        return out
    except (json.JSONDecodeError, OSError, TypeError, ValueError):
        log.warning("Corrupt %s push state for @%s, starting empty", kind, username)
        return {}


def _write_push_timestamps(path: Path, data: dict[int, float]) -> None:
    """Atomic rewrite of an id→ts map (caller must hold the lock)."""
    serializable = {str(k): v for k, v in sorted(data.items())}
    _atomic_write(path, json.dumps(serializable, indent=2))


def update_push_timestamps(
    state_dir: Path,
    kind: str,
    tg_id: str,
    username: str,
    *,
    add: dict[int, float] | None = None,
    remove: set[int] | None = None,
) -> dict[int, float]:
    """Merge add / remove into an inflight-style float map under a file lock.

    Raises ``StateWriteError`` if the lock cannot be acquired after 3 attempts.
    """
    path = _push_state_file(state_dir, kind, tg_id, username)
    lock_path = _save_lock_path(state_dir, name=f"{kind}_push")
    for attempt in range(3):
        try:
            with FileLock(str(lock_path), timeout=10):
                data = load_push_timestamps(state_dir, kind, tg_id, username)
                if add:
                    data.update(add)
                if remove:
                    for iid in remove:
                        data.pop(iid, None)
                if data:
                    _write_push_timestamps(path, data)
                elif path.exists():
                    try:
                        path.unlink()
                    except OSError:
                        _write_push_timestamps(path, {})
                return data
        except Timeout:
            if attempt < 2:
                time.sleep(2)
            else:
                raise StateWriteError(
                    f"Timeout updating {kind} push state for @{username} "
                    f"after 3 attempts (lock: {lock_path})"
                )
    return load_push_timestamps(state_dir, kind, tg_id, username)


def mark_inflight(state_dir: Path, tg_id: str, username: str, item_id: int) -> None:
    """Pre-claim an item ID before the Telegram request leaves the process."""
    update_push_timestamps(
        state_dir, "inflight", tg_id, username,
        add={item_id: time.time()},
    )


def clear_inflight(state_dir: Path, tg_id: str, username: str, item_id: int) -> None:
    update_push_timestamps(
        state_dir, "inflight", tg_id, username,
        remove={item_id},
    )


def _parse_pending_value(v: Any) -> tuple[float, int, int] | None:
    """Parse an on-disk pending value into (ts, retries, media_failed).

    Backward compatible with every historical shape: the current
    {"ts", "retries", "media_failed"} dict, the v1.3.0 {"ts", "retries"} dict
    (media_failed defaults to 0) and the ancient bare-float form.
    """
    try:
        if isinstance(v, dict):
            return (
                float(v.get("ts", 0)),
                int(v.get("retries", 0)),
                1 if v.get("media_failed", 0) else 0,
            )
        return float(v), 0, 0
    except (TypeError, ValueError):
        return None


def _normalize_pending_entry(entry: Any) -> tuple[float, int, int]:
    """Coerce an in-memory pending entry to (ts, retries, media_failed).

    Accepts the extended 3-tuple and the legacy (ts, retries) 2-tuple
    (media_failed defaults to 0) so callers written against the old
    PendingMap shape keep working.
    """
    try:
        ts = float(entry[0])
        retries = int(entry[1])
        mf = entry[2] if len(entry) > 2 else 0
    except (TypeError, ValueError, IndexError) as e:
        raise ValueError(f"malformed pending entry: {entry!r}") from e
    return ts, retries, 1 if mf else 0


def load_pending_map(state_dir: Path, tg_id: str, username: str) -> PendingMap:
    """Load pending id → (ts, retries, media_failed).

    Supports legacy float-only and (ts, retries) values (media_failed 0).
    """
    path = _push_state_file(state_dir, "pending", tg_id, username)
    if not path.exists():
        return {}
    try:
        raw = json.loads(path.read_text())
        if not isinstance(raw, dict):
            return {}
        out: PendingMap = {}
        for k, v in raw.items():
            parsed = _parse_pending_value(v)
            if parsed is None:
                continue
            try:
                out[int(k)] = parsed
            except (TypeError, ValueError):
                continue
        return out
    except (json.JSONDecodeError, OSError, TypeError, ValueError):
        log.warning("Corrupt pending push state for @%s, starting empty", username)
        return {}


def _write_pending_map(path: Path, data: PendingMap) -> None:
    serializable = {
        str(k): {"ts": ts, "retries": retries, "media_failed": mf}
        for k, (ts, retries, mf) in sorted(data.items())
    }
    _atomic_write(path, json.dumps(serializable, indent=2))


def update_pending_map(
    state_dir: Path,
    tg_id: str,
    username: str,
    *,
    add: PendingMap | None = None,
    remove: set[int] | None = None,
) -> PendingMap:
    """Merge add/remove into the pending map under lock; atomic rewrite.

    Raises ``StateWriteError`` if the lock cannot be acquired after 3 attempts.
    """
    path = _push_state_file(state_dir, "pending", tg_id, username)
    lock_path = _save_lock_path(state_dir, name="pending_push")
    for attempt in range(3):
        try:
            with FileLock(str(lock_path), timeout=10):
                data = load_pending_map(state_dir, tg_id, username)
                if add:
                    data.update(
                        {iid: _normalize_pending_entry(v) for iid, v in add.items()}
                    )
                if remove:
                    for iid in remove:
                        data.pop(iid, None)
                if data:
                    _write_pending_map(path, data)
                elif path.exists():
                    try:
                        path.unlink()
                    except OSError:
                        _write_pending_map(path, {})
                return data
        except Timeout:
            if attempt < 2:
                time.sleep(2)
            else:
                raise StateWriteError(
                    f"Timeout updating pending push state for @{username} "
                    f"after 3 attempts (lock: {lock_path})"
                )
    return load_pending_map(state_dir, tg_id, username)


def mark_pending(
    state_dir: Path,
    tg_id: str,
    username: str,
    item_id: int,
    *,
    ts: float | None = None,
    retries: int = 0,
    media_failed: bool = False,
) -> None:
    """Record uncertain delivery (legacy API; absorbed into pushed on upgrade)."""
    update_pending_map(
        state_dir, tg_id, username,
        add={
            item_id: (
                ts if ts is not None else time.time(),
                int(retries),
                1 if media_failed else 0,
            )
        },
    )


def clear_pending(state_dir: Path, tg_id: str, username: str, item_id: int) -> None:
    update_pending_map(state_dir, tg_id, username, remove={item_id})


def adopt_stale_inflight(state_dir: Path, tg_id: str, username: str) -> PendingMap:
    """Move any leftover inflight IDs into pending (crash mid-send recovery).

    Retained for legacy compatibility; strict at-most-once callers use
    ``absorb_legacy_push_states`` instead, which folds these IDs directly
    into the pushed ledgers (zero-resend).
    """
    inflight = load_push_timestamps(state_dir, "inflight", tg_id, username)
    if not inflight:
        return load_pending_map(state_dir, tg_id, username)
    log.warning(
        "Adopting %d leftover inflight ID(s) as pending for @%s (crash recovery)",
        len(inflight), username,
    )
    existing = load_pending_map(state_dir, tg_id, username)
    add: PendingMap = {}
    for iid, ts in inflight.items():
        if iid in existing:
            prev_ts, retries, mf = existing[iid]
            add[iid] = (min(float(ts), prev_ts), retries, mf)
        else:
            add[iid] = (float(ts), 0, 0)
    update_pending_map(
        state_dir, tg_id, username,
        add=add,
    )
    update_push_timestamps(state_dir, "inflight", tg_id, username, remove=set(inflight.keys()))
    return load_pending_map(state_dir, tg_id, username)


def backlog_alert_file(seen_dir: Path) -> Path:
    """JSON file recording last backlog-truncation Telegram alert per (user, track)."""
    seen_dir.mkdir(parents=True, exist_ok=True)
    return seen_dir / "backlog_truncation_alerts.json"


def claim_backlog_truncation_alert(
    seen_dir: Path,
    username: str,
    track: str,
    today: str | None = None,
) -> bool:
    """Atomically claim today's Telegram slot for ``(username, track)``.

    Returns True if this caller should send the alert (and records *today*
    on disk). Returns False if that pair was already alerted on *today*.
    ``today`` is an ISO date (YYYY-MM-DD); defaults to the local date.

    Cross-process safe via FileLock + ``_atomic_write``. On-disk shape::

        {username: {track: "YYYY-MM-DD"}}
    """
    if not today:
        today = datetime.now(timezone.utc).date().isoformat()
    path = backlog_alert_file(seen_dir)
    lock_path = _save_lock_path(seen_dir, name="backlog_alert")
    for attempt in range(3):
        try:
            with FileLock(str(lock_path), timeout=10):
                state: dict[str, Any] = {}
                if path.exists():
                    try:
                        raw = json.loads(path.read_text())
                        if isinstance(raw, dict):
                            state = raw
                    except (json.JSONDecodeError, OSError, TypeError, ValueError):
                        log.warning(
                            "Corrupt backlog truncation alert file, starting empty"
                        )
                        state = {}
                user_state = state.get(username)
                if not isinstance(user_state, dict):
                    user_state = {}
                if user_state.get(track) == today:
                    return False
                user_state[track] = today
                state[username] = user_state
                _atomic_write(path, json.dumps(state, indent=2))
                return True
        except Timeout:
            if attempt < 2:
                time.sleep(2)
            else:
                raise StateWriteError(
                    f"Timeout claiming backlog truncation alert for @{username} "
                    f"track {track} after 3 attempts (lock: {lock_path})"
                )


def rollback_backlog_truncation_alert(
    seen_dir: Path,
    username: str,
    track: str,
    today: str | None = None,
) -> bool:
    """Undo today's claim for ``(username, track)`` so a later scan can retry.

    Returns True if the on-disk slot was cleared. Returns False if there
    was nothing to undo (missing file, missing key, or stored date is not
    *today* — never clobber a different day's record). ``today`` is an ISO
    date (YYYY-MM-DD); defaults to the local date.

    Cross-process safe via FileLock + ``_atomic_write``.
    """
    if not today:
        today = datetime.now(timezone.utc).date().isoformat()
    path = backlog_alert_file(seen_dir)
    lock_path = _save_lock_path(seen_dir, name="backlog_alert")
    for attempt in range(3):
        try:
            with FileLock(str(lock_path), timeout=10):
                if not path.exists():
                    return False
                try:
                    raw = json.loads(path.read_text())
                    if not isinstance(raw, dict):
                        return False
                    state = raw
                except (json.JSONDecodeError, OSError, TypeError, ValueError):
                    log.warning(
                        "Corrupt backlog truncation alert file, skip rollback"
                    )
                    return False
                user_state = state.get(username)
                if not isinstance(user_state, dict):
                    return False
                if user_state.get(track) != today:
                    return False
                del user_state[track]
                if user_state:
                    state[username] = user_state
                else:
                    state.pop(username, None)
                _atomic_write(path, json.dumps(state, indent=2))
                return True
        except Timeout:
            if attempt < 2:
                time.sleep(2)
            else:
                raise StateWriteError(
                    f"Timeout rolling back backlog truncation alert for @{username} "
                    f"track {track} after 3 attempts (lock: {lock_path})"
                )
