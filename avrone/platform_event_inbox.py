"""Durable replay-safe inbox for authenticated AVRONE platform events.

Admission only: signature verification and an atomic inbox write never execute
an action, create a worker job, or grant a capability.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import secrets
import sqlite3
import stat
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from .platform_event_v1 import (
    PlatformEventError,
    canonical_event_bytes,
    verify_avrone_i2_event,
)


class InboxError(RuntimeError):
    """The platform event cannot be admitted safely."""


class InboxConflict(InboxError):
    """An issuer reused an idempotency key for a different logical event."""


class InboxLeaseLost(InboxError):
    """A worker attempted to settle a lease that expired or was superseded."""


class PlatformEventInbox:
    """Private SQLite inbox with atomic issuer-scoped replay protection.

    The containing directory must be private (0700); the database is created
    exclusively as 0600. Each delivery is verified before opening a write
    transaction. BEGIN IMMEDIATE serializes competing deliveries, and the
    UNIQUE(issuer, idempotency_key) constraint is the final replay authority.
    No method in this class dispatches events.
    """

    SCHEMA_VERSION = 2

    def __init__(self, path: str | os.PathLike[str]):
        self.path = Path(os.path.abspath(os.fspath(path)))
        self._assert_no_symlink_components(self.path.parent)
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        self._parent_identity = self._assert_private_parent()
        self._database_identity = self._create_or_validate_database()
        self._initialize()

    @staticmethod
    def _assert_no_symlink_components(path: Path) -> None:
        absolute = Path(os.path.abspath(os.fspath(path)))
        for component in (absolute, *absolute.parents):
            try:
                linked = component.is_symlink()
            except OSError as exc:
                raise InboxError("inbox path cannot be inspected") from exc
            if linked:
                raise InboxError("inbox path must not contain symlink components")

    @staticmethod
    def _assert_owner(info: os.stat_result, label: str) -> None:
        get_euid = getattr(os, "geteuid", None)
        if callable(get_euid) and info.st_uid != get_euid():
            raise InboxError(label + " must be owned by the receiver process")

    def _assert_private_parent(self) -> tuple[int, int]:
        try:
            info = self.path.parent.lstat()
        except OSError as exc:
            raise InboxError("inbox directory cannot be inspected") from exc
        if not stat.S_ISDIR(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o700:
            raise InboxError("inbox directory must be a private 0700 directory")
        self._assert_owner(info, "inbox directory")
        return info.st_dev, info.st_ino

    def _database_info(self) -> tuple[int, int] | None:
        try:
            info = self.path.lstat()
        except FileNotFoundError:
            return None
        except OSError as exc:
            raise InboxError("inbox database cannot be inspected") from exc
        if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
            raise InboxError("inbox database must be a regular non-symlink file")
        if info.st_nlink != 1:
            raise InboxError("inbox database must not be hard-linked")
        self._assert_owner(info, "inbox database")
        if stat.S_IMODE(info.st_mode) != 0o600:
            raise InboxError("inbox database must have mode 0600")
        return info.st_dev, info.st_ino

    def _create_or_validate_database(self) -> tuple[int, int]:
        current = self._database_info()
        if current is not None:
            return current
        nofollow = getattr(os, "O_NOFOLLOW", None)
        if nofollow is None:
            raise InboxError("secure inbox database creation is unavailable")
        flags = (
            os.O_RDWR | os.O_CREAT | os.O_EXCL | nofollow
            | getattr(os, "O_CLOEXEC", 0)
        )
        fd = None
        try:
            fd = os.open(self.path, flags, 0o600)
        except FileExistsError:
            raced = self._database_info()
            if raced is None:
                raise InboxError("inbox database disappeared during creation")
            return raced
        except OSError as exc:
            raise InboxError("inbox database cannot be created securely") from exc
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise InboxError("new inbox database must be a regular single-link file")
            self._assert_owner(info, "inbox database")
            os.fchmod(fd, 0o600)
            secured = os.fstat(fd)
            identity = (secured.st_dev, secured.st_ino)
            if (
                not stat.S_ISREG(secured.st_mode)
                or secured.st_nlink != 1
                or stat.S_IMODE(secured.st_mode) != 0o600
            ):
                raise InboxError("new inbox database could not be secured as 0600")
            if self._database_info() != identity:
                raise InboxError("inbox database identity changed during creation")
            return identity
        except OSError as exc:
            raise InboxError("inbox database cannot be secured") from exc
        finally:
            if fd is not None:
                os.close(fd)

    def _connect(self) -> sqlite3.Connection:
        self._assert_no_symlink_components(self.path.parent)
        parent = self._assert_private_parent()
        if parent != self._parent_identity:
            raise InboxError("inbox directory identity changed")
        before = self._database_info()
        if before is None or before != self._database_identity:
            raise InboxError("inbox database identity changed")
        db: sqlite3.Connection | None = None
        try:
            db = sqlite3.connect(str(self.path), timeout=10.0, isolation_level=None)
            self._assert_no_symlink_components(self.path.parent)
            if self._assert_private_parent() != self._parent_identity:
                raise InboxError("inbox directory identity changed during connection")
            after = self._database_info()
            if after is None or after != before or after != self._database_identity:
                raise InboxError("inbox database identity changed during connection")
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA busy_timeout=10000")
            db.execute("PRAGMA synchronous=FULL")
            db.execute("PRAGMA foreign_keys=ON")
            return db
        except (sqlite3.Error, OSError, InboxError) as exc:
            if db is not None:
                try:
                    db.close()
                except sqlite3.Error:
                    pass
            if isinstance(exc, InboxError):
                raise
            raise InboxError("inbox database is unavailable") from exc

    @staticmethod
    def _schema_v1_sql() -> str:
        return """
            CREATE TABLE platform_event_inbox (
                inbox_id INTEGER PRIMARY KEY AUTOINCREMENT,
                issuer TEXT NOT NULL,
                idempotency_key TEXT NOT NULL,
                event_id TEXT NOT NULL,
                action TEXT NOT NULL,
                resource TEXT NOT NULL,
                decision TEXT NOT NULL CHECK (decision IN ('ALLOW','DENY','HOLD')),
                identity_sha256 TEXT NOT NULL,
                envelope_sha256 TEXT NOT NULL,
                envelope_json TEXT NOT NULL,
                first_received_at REAL NOT NULL,
                last_received_at REAL NOT NULL,
                deliveries INTEGER NOT NULL DEFAULT 1 CHECK (deliveries >= 1),
                UNIQUE (issuer, idempotency_key)
            )
        """

    @staticmethod
    def _schema_sql() -> str:
        return """
            CREATE TABLE IF NOT EXISTS platform_event_inbox (
                inbox_id INTEGER PRIMARY KEY AUTOINCREMENT,
                issuer TEXT NOT NULL,
                idempotency_key TEXT NOT NULL,
                event_id TEXT NOT NULL,
                action TEXT NOT NULL,
                resource TEXT NOT NULL,
                decision TEXT NOT NULL CHECK (decision IN ('ALLOW','DENY','HOLD')),
                identity_sha256 TEXT NOT NULL,
                envelope_sha256 TEXT NOT NULL,
                envelope_json TEXT NOT NULL,
                first_received_at REAL NOT NULL,
                last_received_at REAL NOT NULL,
                deliveries INTEGER NOT NULL DEFAULT 1 CHECK (deliveries >= 1),
                state TEXT NOT NULL DEFAULT 'pending'
                    CHECK (state IN ('pending','leased','completed','denied','held','failed')),
                lease_owner TEXT,
                lease_token TEXT,
                lease_until REAL,
                attempts INTEGER NOT NULL DEFAULT 0 CHECK (attempts >= 0),
                next_attempt_at REAL,
                last_error TEXT,
                receipt_json TEXT,
                completed_at REAL,
                UNIQUE (issuer, idempotency_key)
            )
        """

    @staticmethod
    def _table_columns(db: sqlite3.Connection) -> list[str]:
        return [row["name"] for row in db.execute("PRAGMA table_info(platform_event_inbox)")]

    @staticmethod
    def _assert_v1_schema(db: sqlite3.Connection) -> None:
        expected = [
            "inbox_id", "issuer", "idempotency_key", "event_id", "action",
            "resource", "decision", "identity_sha256", "envelope_sha256",
            "envelope_json", "first_received_at", "last_received_at", "deliveries",
        ]
        if PlatformEventInbox._table_columns(db) != expected:
            raise InboxError("legacy inbox schema does not match version 1")
        row = db.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='platform_event_inbox'"
        ).fetchone()
        expected_ddl = PlatformEventInbox._schema_v1_sql()
        if row is None or " ".join(row["sql"].split()) != " ".join(expected_ddl.split()):
            raise InboxError("legacy inbox constraints do not match version 1")

    def _migrate_v1_to_v2(self, db: sqlite3.Connection) -> None:
        self._assert_v1_schema(db)
        db.execute("ALTER TABLE platform_event_inbox RENAME TO platform_event_inbox_v1")
        db.execute(self._schema_sql())
        db.execute("""
            INSERT INTO platform_event_inbox (
                inbox_id,issuer,idempotency_key,event_id,action,resource,decision,
                identity_sha256,envelope_sha256,envelope_json,first_received_at,
                last_received_at,deliveries,state
            )
            SELECT inbox_id,issuer,idempotency_key,event_id,action,resource,decision,
                   identity_sha256,envelope_sha256,envelope_json,first_received_at,
                   last_received_at,deliveries,
                   CASE decision WHEN 'DENY' THEN 'denied'
                                 WHEN 'HOLD' THEN 'held' ELSE 'pending' END
            FROM platform_event_inbox_v1
        """)
        db.execute("DROP TABLE platform_event_inbox_v1")

    def _initialize(self) -> None:
        db = self._connect()
        try:
            db.execute("BEGIN IMMEDIATE")
            version = int(db.execute("PRAGMA user_version").fetchone()[0])
            table_exists = db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='platform_event_inbox'"
            ).fetchone() is not None

            if version not in (0, 1, self.SCHEMA_VERSION):
                raise InboxError("unsupported inbox database schema version")

            if not table_exists:
                if version != 0:
                    raise InboxError("inbox database is missing its versioned table")
                db.execute(self._schema_sql())
            elif self._table_columns(db) == [
                "inbox_id", "issuer", "idempotency_key", "event_id", "action",
                "resource", "decision", "identity_sha256", "envelope_sha256",
                "envelope_json", "first_received_at", "last_received_at", "deliveries",
            ]:
                if version not in (0, 1):
                    raise InboxError("inbox table is older than its schema version")
                self._migrate_v1_to_v2(db)
            elif self._table_columns(db) != [
                "inbox_id", "issuer", "idempotency_key", "event_id", "action",
                "resource", "decision", "identity_sha256", "envelope_sha256",
                "envelope_json", "first_received_at", "last_received_at", "deliveries",
                "state", "lease_owner", "lease_token", "lease_until", "attempts",
                "next_attempt_at", "last_error", "receipt_json", "completed_at",
            ]:
                raise InboxError("inbox table has an unknown schema")

            db.execute("""
                CREATE TABLE IF NOT EXISTS platform_event_conflicts (
                    conflict_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    issuer TEXT NOT NULL,
                    idempotency_key TEXT NOT NULL,
                    stored_identity_sha256 TEXT NOT NULL,
                    incoming_identity_sha256 TEXT NOT NULL,
                    incoming_envelope_sha256 TEXT NOT NULL,
                    received_at REAL NOT NULL
                )
            """)
            db.execute("""
                CREATE INDEX IF NOT EXISTS platform_event_inbox_claim_idx
                ON platform_event_inbox (decision,state,next_attempt_at,lease_until,inbox_id)
            """)
            db.execute("PRAGMA user_version=2")
            self._assert_schema(db)
            db.commit()
        except (sqlite3.Error, InboxError) as exc:
            if db.in_transaction:
                db.rollback()
            if isinstance(exc, InboxError):
                raise
            raise InboxError("inbox schema cannot be initialized") from exc
        finally:
            db.close()

    @staticmethod
    def _assert_schema(db: sqlite3.Connection) -> None:
        expected = [
            "inbox_id", "issuer", "idempotency_key", "event_id", "action",
            "resource", "decision", "identity_sha256", "envelope_sha256",
            "envelope_json", "first_received_at", "last_received_at", "deliveries",
            "state", "lease_owner", "lease_token", "lease_until", "attempts",
            "next_attempt_at", "last_error", "receipt_json", "completed_at",
        ]
        if PlatformEventInbox._table_columns(db) != expected:
            raise InboxError("inbox table schema does not match version 2")
        actual_ddl = db.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='platform_event_inbox'"
        ).fetchone()
        expected_ddl = PlatformEventInbox._schema_sql().replace(
            "CREATE TABLE IF NOT EXISTS", "CREATE TABLE", 1
        )
        if actual_ddl is None or " ".join(actual_ddl["sql"].split()) != " ".join(expected_ddl.split()):
            raise InboxError("inbox table constraints do not match version 2")
        conflict_columns = [
            row["name"] for row in db.execute("PRAGMA table_info(platform_event_conflicts)")
        ]
        if conflict_columns != [
            "conflict_id", "issuer", "idempotency_key", "stored_identity_sha256",
            "incoming_identity_sha256", "incoming_envelope_sha256", "received_at",
        ]:
            raise InboxError("inbox conflict table schema does not match version 1")
        primary = [
            row for row in db.execute("PRAGMA table_info(platform_event_inbox)")
            if row["pk"]
        ]
        if len(primary) != 1 or primary[0]["name"] != "inbox_id" or primary[0]["type"].upper() != "INTEGER":
            raise InboxError("inbox primary key integrity check failed")
        unique = False
        for index in db.execute("PRAGMA index_list(platform_event_inbox)"):
            if index["unique"]:
                names = [
                    row["name"] for row in db.execute(
                        "PRAGMA index_info(" + json.dumps(index["name"]) + ")"
                    )
                ]
                if names == ["issuer", "idempotency_key"]:
                    unique = True
                    break
        if not unique:
            raise InboxError("inbox issuer/idempotency unique constraint is missing")
        named_indexes = {
            row["name"] for row in db.execute("PRAGMA index_list(platform_event_inbox)")
        }
        if "platform_event_inbox_claim_idx" not in named_indexes:
            raise InboxError("inbox lease claim index is missing")
        if int(db.execute("PRAGMA user_version").fetchone()[0]) != PlatformEventInbox.SCHEMA_VERSION:
            raise InboxError("inbox schema version does not match implementation")

    @staticmethod
    def _identity_material(event: Mapping[str, Any]) -> dict[str, Any]:
        # Issuance/expiry/signature bytes may change when a sender retries the
        # same logical message. Identity is bound to domain and authorization
        # content, not to a particular transport timestamp or key rotation.
        fields = (
            "event_id", "trace_id", "parent_event_id", "idempotency_key",
            "issuer", "actor", "audience", "action", "resource",
            "capabilities", "decision", "payload_sha256", "source_commits",
            "evidence", "payload",
        )
        return {field: event[field] for field in fields}

    def receive(
        self,
        envelope: Mapping[str, Any],
        *,
        trusted_keys: Mapping[str, Mapping[str, str]],
        expected_audience: str,
        now: int | None = None,
        received_at: float | None = None,
    ) -> dict[str, Any]:
        """Verify and durably admit one event; never dispatch it.

        Same issuer/key + same logical event returns duplicate. Reusing that
        issuer-scoped idempotency key for different logical content is
        recorded in the conflict table and rejected without replacing the
        first-seen inbox row.
        """
        try:
            verified = verify_avrone_i2_event(
                envelope,
                trusted_keys=trusted_keys,
                expected_audience=expected_audience,
                now=now,
            )
        except PlatformEventError:
            raise
        except (TypeError, ValueError) as exc:
            raise PlatformEventError("invalid platform event") from exc

        stamp = time.time() if received_at is None else received_at
        if isinstance(stamp, bool) or not isinstance(stamp, (int, float)) or not (0 <= stamp < float("inf")):
            raise InboxError("received_at must be a finite nonnegative timestamp")

        issuer = verified["issuer"]
        key = verified["idempotency_key"]
        identity_sha = hashlib.sha256(
            canonical_event_bytes(self._identity_material(verified))
        ).hexdigest()
        envelope_bytes = canonical_event_bytes(verified)
        envelope_sha = hashlib.sha256(envelope_bytes).hexdigest()
        envelope_json = envelope_bytes.decode("ascii")
        db = self._connect()
        try:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT inbox_id,event_id,identity_sha256,deliveries "
                "FROM platform_event_inbox WHERE issuer=? AND idempotency_key=?",
                (issuer, key),
            ).fetchone()
            if row is None:
                cursor = db.execute(
                    """
                    INSERT INTO platform_event_inbox (
                        issuer,idempotency_key,event_id,action,resource,decision,
                        identity_sha256,envelope_sha256,envelope_json,
                        first_received_at,last_received_at,deliveries,state
                    ) VALUES (?,?,?,?,?,?,?,?,?,?,?,1,?)
                    """,
                    (
                        issuer, key, verified["event_id"], verified["action"],
                        verified["resource"], verified["decision"], identity_sha,
                        envelope_sha, envelope_json, float(stamp), float(stamp),
                        {"ALLOW": "pending", "DENY": "denied", "HOLD": "held"}[verified["decision"]],
                    ),
                )
                inbox_id = cursor.lastrowid
                db.commit()
                return {
                    "status": "accepted",
                    "inbox_id": inbox_id,
                    "issuer": issuer,
                    "idempotency_key": key,
                    "event_id": verified["event_id"],
                    "decision": verified["decision"],
                    "deliveries": 1,
                }

            if row["identity_sha256"] != identity_sha:
                db.execute(
                    """
                    INSERT INTO platform_event_conflicts (
                        issuer,idempotency_key,stored_identity_sha256,
                        incoming_identity_sha256,incoming_envelope_sha256,received_at
                    ) VALUES (?,?,?,?,?,?)
                    """,
                    (
                        issuer, key, row["identity_sha256"], identity_sha,
                        envelope_sha, float(stamp),
                    ),
                )
                db.commit()
                raise InboxConflict(
                    "issuer reused an idempotency key for different event content"
                )

            deliveries = row["deliveries"] + 1
            db.execute(
                """
                UPDATE platform_event_inbox
                SET deliveries=?, last_received_at=MAX(last_received_at,?)
                WHERE inbox_id=?
                """,
                (deliveries, float(stamp), row["inbox_id"]),
            )
            db.commit()
            return {
                "status": "duplicate",
                "inbox_id": row["inbox_id"],
                "issuer": issuer,
                "idempotency_key": key,
                "event_id": row["event_id"],
                "deliveries": deliveries,
            }
        except Exception:
            if db.in_transaction:
                db.rollback()
            raise
        finally:
            db.close()

    @staticmethod
    def _valid_timestamp(value: Any, field: str) -> float:
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
            raise InboxError(field + " must be a finite nonnegative timestamp")
        return float(value)

    @staticmethod
    def _valid_worker_id(worker_id: Any) -> str:
        if (not isinstance(worker_id, str) or not 1 <= len(worker_id) <= 128
                or any(not (ch.isalnum() or ch in "._:-") for ch in worker_id)):
            raise InboxError("worker_id must be a 1-128 character identifier")
        return worker_id

    def claim_next(
        self,
        worker_id: str,
        *,
        lease_seconds: float = 30.0,
        now: float | None = None,
    ) -> dict[str, Any] | None:
        """Atomically lease the oldest due ALLOW event to one worker.

        Expired leases are recoverable. A fresh random lease token fences off
        stale workers after reclamation; only the current token can settle work.
        DENY and HOLD events are never returned by this method.
        """
        worker = self._valid_worker_id(worker_id)
        duration = self._valid_timestamp(lease_seconds, "lease_seconds")
        if not 1.0 <= duration <= 3600.0:
            raise InboxError("lease_seconds must be between 1 and 3600")
        stamp = time.time() if now is None else self._valid_timestamp(now, "now")
        token = secrets.token_urlsafe(32)
        db = self._connect()
        try:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                """
                SELECT inbox_id,issuer,idempotency_key,event_id,decision,
                       envelope_json,attempts
                FROM platform_event_inbox
                WHERE decision='ALLOW'
                  AND (
                    (state='pending' AND (next_attempt_at IS NULL OR next_attempt_at<=?))
                    OR (state='leased' AND lease_until<=?)
                  )
                ORDER BY inbox_id
                LIMIT 1
                """,
                (stamp, stamp),
            ).fetchone()
            if row is None:
                db.commit()
                return None
            lease_until = stamp + duration
            updated = db.execute(
                """
                UPDATE platform_event_inbox
                SET state='leased',lease_owner=?,lease_token=?,lease_until=?,
                    attempts=attempts+1,next_attempt_at=NULL,last_error=NULL
                WHERE inbox_id=? AND (
                    state='pending' OR (state='leased' AND lease_until<=?)
                )
                """,
                (worker, token, lease_until, row["inbox_id"], stamp),
            ).rowcount
            if updated != 1:
                db.rollback()
                return None
            db.commit()
            try:
                envelope = json.loads(row["envelope_json"])
            except (TypeError, ValueError) as exc:
                # A malformed database record must not be executed. Release the
                # claimed row as terminal failure after the claim commits.
                self.fail(row["inbox_id"], token, "stored event JSON is invalid", retryable=False, now=stamp)
                raise InboxError("stored event JSON is invalid") from exc
            if not isinstance(envelope, dict):
                self.fail(row["inbox_id"], token, "stored event is not an object", retryable=False, now=stamp)
                raise InboxError("stored event is not an object")
            return {
                "status": "claimed",
                "inbox_id": row["inbox_id"],
                "issuer": row["issuer"],
                "idempotency_key": row["idempotency_key"],
                "event_id": row["event_id"],
                "decision": row["decision"],
                "worker_id": worker,
                "lease_token": token,
                "lease_until": lease_until,
                "attempt": row["attempts"] + 1,
                "envelope": envelope,
            }
        except Exception:
            if db.in_transaction:
                db.rollback()
            raise
        finally:
            db.close()

    def renew_lease(
        self,
        inbox_id: int,
        lease_token: str,
        *,
        lease_seconds: float = 30.0,
        now: float | None = None,
    ) -> dict[str, Any]:
        """Extend a live lease; an expired or superseded token cannot revive it."""
        if isinstance(inbox_id, bool) or not isinstance(inbox_id, int) or inbox_id <= 0:
            raise InboxError("inbox_id must be a positive integer")
        if not isinstance(lease_token, str) or not lease_token or len(lease_token) > 256:
            raise InboxError("lease token is invalid")
        duration = self._valid_timestamp(lease_seconds, "lease_seconds")
        if not 1.0 <= duration <= 3600.0:
            raise InboxError("lease_seconds must be between 1 and 3600")
        stamp = time.time() if now is None else self._valid_timestamp(now, "now")
        lease_until = stamp + duration
        db = self._connect()
        try:
            db.execute("BEGIN IMMEDIATE")
            updated = db.execute(
                """
                UPDATE platform_event_inbox
                SET lease_until=?
                WHERE inbox_id=? AND state='leased'
                  AND lease_token=? AND lease_until>?
                """,
                (lease_until, inbox_id, lease_token, stamp),
            ).rowcount
            if updated != 1:
                db.rollback()
                raise InboxLeaseLost("worker lease is missing, expired, or superseded")
            db.commit()
            return {"status": "leased", "inbox_id": inbox_id, "lease_until": lease_until}
        except Exception:
            if db.in_transaction:
                db.rollback()
            raise
        finally:
            db.close()

    def _settle_lease(
        self,
        inbox_id: int,
        lease_token: str,
        *,
        state: str,
        receipt: Mapping[str, Any] | None,
        error: str | None,
        retry_after: float = 0.0,
        now: float | None = None,
    ) -> dict[str, Any]:
        if isinstance(inbox_id, bool) or not isinstance(inbox_id, int) or inbox_id <= 0:
            raise InboxError("inbox_id must be a positive integer")
        if not isinstance(lease_token, str) or not lease_token or len(lease_token) > 256:
            raise InboxError("lease token is invalid")
        stamp = time.time() if now is None else self._valid_timestamp(now, "now")
        delay = self._valid_timestamp(retry_after, "retry_after")
        if delay > 86400:
            raise InboxError("retry_after must not exceed 86400 seconds")
        receipt_json = None
        completed_at = None
        if receipt is not None:
            if not isinstance(receipt, Mapping):
                raise InboxError("receipt must be an object")
            encoded = canonical_event_bytes(dict(receipt))
            if len(encoded) > 64 * 1024:
                raise InboxError("execution receipt exceeds 64 KiB")
            receipt_json = encoded.decode("ascii")
        if error is not None:
            if not isinstance(error, str):
                raise InboxError("error must be text")
            error = "".join(ch for ch in error if ord(ch) >= 0x20 or ch in "\t\n")[:1000]
        if state == "completed":
            completed_at = stamp
        db = self._connect()
        try:
            db.execute("BEGIN IMMEDIATE")
            cursor = db.execute(
                """
                UPDATE platform_event_inbox
                SET state=?,lease_owner=NULL,lease_token=NULL,lease_until=NULL,
                    next_attempt_at=?,last_error=?,receipt_json=?,completed_at=?
                WHERE inbox_id=? AND state='leased' AND lease_token=? AND lease_until>?
                """,
                (
                    state,
                    stamp + delay if state == "pending" else None,
                    error,
                    receipt_json,
                    completed_at,
                    inbox_id,
                    lease_token,
                    stamp,
                ),
            )
            if cursor.rowcount != 1:
                db.rollback()
                raise InboxLeaseLost("worker lease is missing, expired, or superseded")
            db.commit()
            return {"status": state, "inbox_id": inbox_id, "completed_at": completed_at}
        except Exception:
            if db.in_transaction:
                db.rollback()
            raise
        finally:
            db.close()

    def complete(
        self,
        inbox_id: int,
        lease_token: str,
        receipt: Mapping[str, Any],
        *,
        now: float | None = None,
    ) -> dict[str, Any]:
        """Persist the executor receipt and mark the currently leased event complete."""
        return self._settle_lease(
            inbox_id, lease_token, state="completed",
            receipt=receipt, error=None, now=now,
        )

    def reject(
        self,
        inbox_id: int,
        lease_token: str,
        reason: str,
        *,
        now: float | None = None,
    ) -> dict[str, Any]:
        """Persist a terminal local-policy rejection for a claimed event."""
        if not isinstance(reason, str) or not reason.strip():
            raise InboxError("rejection reason is required")
        receipt = {"status": "denied", "reason": reason[:1000]}
        return self._settle_lease(
            inbox_id, lease_token, state="denied",
            receipt=receipt, error=reason, now=now,
        )

    def fail(
        self,
        inbox_id: int,
        lease_token: str,
        error: str,
        *,
        retryable: bool = True,
        retry_after: float = 5.0,
        now: float | None = None,
    ) -> dict[str, Any]:
        """Release a failed lease to pending with delay or mark it terminally failed."""
        if not isinstance(retryable, bool):
            raise InboxError("retryable must be boolean")
        return self._settle_lease(
            inbox_id, lease_token,
            state="pending" if retryable else "failed",
            receipt=None, error=error,
            retry_after=retry_after if retryable else 0.0,
            now=now,
        )

    def get(self, issuer: str, idempotency_key: str) -> dict[str, Any] | None:
        db = self._connect()
        try:
            row = db.execute(
                """
                SELECT inbox_id,issuer,idempotency_key,event_id,action,resource,
                       decision,envelope_sha256,first_received_at,last_received_at,
                       deliveries,state,lease_owner,lease_until,attempts,next_attempt_at,
                       last_error,receipt_json,completed_at
                FROM platform_event_inbox
                WHERE issuer=? AND idempotency_key=?
                """,
                (issuer, idempotency_key),
            ).fetchone()
            return dict(row) if row is not None else None
        finally:
            db.close()

    def count(self) -> int:
        db = self._connect()
        try:
            return int(db.execute("SELECT COUNT(*) FROM platform_event_inbox").fetchone()[0])
        finally:
            db.close()

    def conflict_count(self) -> int:
        db = self._connect()
        try:
            return int(db.execute("SELECT COUNT(*) FROM platform_event_conflicts").fetchone()[0])
        finally:
            db.close()
