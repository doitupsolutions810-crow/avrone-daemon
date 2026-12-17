"""User-defined agent profiles and durable conversation threads.

Profiles tune a worker's role and instructions; they never grant capabilities.
Each profile id is also its stable agent/memory namespace in Trinity.
"""
from __future__ import annotations

import fcntl
import os
import sqlite3
import stat
import threading
from contextlib import contextmanager
import time
import uuid
from pathlib import Path
from typing import Any

MAX_ACTIVE_PROFILES = 100
MAX_NAME_CHARS = 64
MAX_INSTRUCTION_CHARS = 8000
MAX_THREAD_TITLE_CHARS = 120
MAX_MESSAGE_CHARS = 200_000

BASE_SETS: dict[str, dict[str, str]] = {
    "researcher": {
        "label": "Researcher",
        "description": "Find evidence, compare sources, identify uncertainty and open questions.",
        "prompt": "Prioritize primary sources, date claims, distinguish observation from inference, and expose uncertainty.",
    },
    "analyst": {
        "label": "Analyst",
        "description": "Decompose complex questions, assess evidence and derive clear conclusions.",
        "prompt": "Use explicit assumptions, structured reasoning, quantitative checks where useful, and calibrated conclusions.",
    },
    "builder": {
        "label": "Builder",
        "description": "Design and implement software within the capabilities already granted by the runtime.",
        "prompt": "Prefer small testable changes, inspect existing architecture first, and never claim a change was made unless it was.",
    },
    "reviewer": {
        "label": "Reviewer",
        "description": "Challenge claims, inspect edge cases and identify risks.",
        "prompt": "Look for counterexamples, security boundaries, failure modes and unsupported claims; explain severity and reproduction conditions.",
    },
    "tutor": {
        "label": "Tutor",
        "description": "Teach concepts clearly and adapt explanations to the user's question.",
        "prompt": "Teach step by step, define technical terms, use examples, and check for misconceptions without being condescending.",
    },
    "synthesizer": {
        "label": "Synthesizer",
        "description": "Combine findings from multiple agents into a coherent, attributed synthesis.",
        "prompt": "Separate agreement from disagreement, preserve source provenance, deduplicate ideas, and identify what would resolve remaining uncertainty.",
    },
}


class ProfileError(ValueError):
    """A profile or thread request violates a store invariant."""


def _clean_text(value: Any, field: str, limit: int, *, allow_empty: bool = False) -> str:
    if not isinstance(value, str):
        raise ProfileError(f"{field} must be text")
    if "\x00" in value:
        raise ProfileError(f"{field} contains a NUL character")
    value = value.strip()
    if not allow_empty and not value:
        raise ProfileError(f"{field} is required")
    if len(value) > limit:
        raise ProfileError(f"{field} is longer than {limit} characters")
    return value


class AgentProfileStore:
    """Small SQLite store; writes use IMMEDIATE transactions and foreign keys."""

    def __init__(self, data_dir: Path | str):
        root = Path(data_dir)
        try:
            root.mkdir(mode=0o700, parents=True, exist_ok=True)
            info = root.lstat()
            if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid():
                raise ProfileError("agent profile data directory must be an owned, real directory")
            # Profile instructions and transcripts are private installation data.
            os.chmod(root, 0o700)
        except OSError as exc:
            raise ProfileError("agent profile data directory is unavailable or unsafe") from exc
        self.path = root / "agent_profiles.sqlite3"
        self._init_lock_path = root / ".agent_profiles.init.lock"
        self._init_guard = threading.Lock()
        self._initialized = False
        self._ensure_schema()

    @staticmethod
    def _open_private_regular(path: Path, label: str, *, create: bool) -> int | None:
        """Open without following symlinks and pin a private, single-link regular file."""
        flags = (
            os.O_RDWR
            | getattr(os, "O_CLOEXEC", 0)
            | getattr(os, "O_NOFOLLOW", 0)
            | getattr(os, "O_NONBLOCK", 0)
        )
        if create:
            flags |= os.O_CREAT
        expected_uid = os.geteuid()
        for _attempt in range(16):
            try:
                before = path.lstat()
            except FileNotFoundError:
                before = None
            except OSError as exc:
                raise ProfileError(f"{label} cannot be inspected") from exc

            if before is not None and (
                not stat.S_ISREG(before.st_mode) or before.st_nlink != 1
            ):
                try:
                    current = path.lstat()
                except FileNotFoundError:
                    continue
                except OSError as exc:
                    raise ProfileError(f"{label} cannot be revalidated") from exc
                snapshot = (before.st_dev, before.st_ino, before.st_mode, before.st_nlink)
                latest = (current.st_dev, current.st_ino, current.st_mode, current.st_nlink)
                if latest != snapshot:
                    continue
                raise ProfileError(f"{label} must be a regular single-link file")

            try:
                fd = os.open(path, flags, 0o600)
            except FileNotFoundError:
                if create:
                    continue
                return None
            except OSError as exc:
                raise ProfileError(f"{label} cannot be opened safely") from exc

            keep_fd = False
            try:
                opened = os.fstat(fd)
                if (
                    not stat.S_ISREG(opened.st_mode)
                    or opened.st_nlink != 1
                    or opened.st_uid != expected_uid
                ):
                    raise ProfileError(f"{label} must be owned by this user and have one regular-file link")
                if before is not None and (opened.st_dev, opened.st_ino) != (
                    before.st_dev, before.st_ino
                ):
                    continue
                os.fchmod(fd, 0o600)
                try:
                    current = path.lstat()
                except FileNotFoundError:
                    continue
                if (
                    stat.S_ISREG(current.st_mode)
                    and current.st_nlink == 1
                    and current.st_uid == expected_uid
                    and (current.st_dev, current.st_ino) == (opened.st_dev, opened.st_ino)
                ):
                    keep_fd = True
                    return fd
            except OSError as exc:
                raise ProfileError(f"{label} permissions cannot be secured") from exc
            finally:
                if not keep_fd:
                    os.close(fd)
        raise ProfileError(f"{label} changed repeatedly during secure initialization")

    def _secure_sidecars(self) -> None:
        for suffix in ("-wal", "-shm", "-journal"):
            fd = self._open_private_regular(
                Path(str(self.path) + suffix), "agent profile SQLite sidecar", create=False
            )
            if fd is not None:
                os.close(fd)

    def _connect(self) -> sqlite3.Connection:
        fd = self._open_private_regular(self.path, "agent profile database", create=True)
        assert fd is not None
        try:
            conn = sqlite3.connect(self.path, timeout=10.0, isolation_level=None)
        finally:
            os.close(fd)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=10000")
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    @contextmanager
    def _db(self):
        conn = self._connect()
        try:
            yield conn
        finally:
            try:
                self._secure_sidecars()
            finally:
                conn.close()

    def _ensure_schema(self) -> None:
        if self._initialized:
            return
        with self._init_guard:
            if self._initialized:
                return
            lock_fd = self._open_private_regular(
                self._init_lock_path, "agent profile initialization lock", create=True
            )
            assert lock_fd is not None
            try:
                fcntl.flock(lock_fd, fcntl.LOCK_EX)
                with self._db() as conn:
                    conn.execute("PRAGMA journal_mode=WAL")
                    conn.executescript("""
                    CREATE TABLE IF NOT EXISTS agent_profiles (
                        id TEXT PRIMARY KEY,
                        name TEXT NOT NULL,
                        name_key TEXT NOT NULL,
                        base_set TEXT NOT NULL,
                        instructions TEXT NOT NULL DEFAULT '',
                        created_at REAL NOT NULL,
                        updated_at REAL NOT NULL,
                        archived_at REAL
                    );
                    CREATE UNIQUE INDEX IF NOT EXISTS agent_profiles_active_name
                        ON agent_profiles(name_key) WHERE archived_at IS NULL;
                    CREATE INDEX IF NOT EXISTS agent_profiles_updated
                        ON agent_profiles(updated_at DESC);
                    CREATE TABLE IF NOT EXISTS agent_threads (
                        id TEXT PRIMARY KEY,
                        profile_id TEXT NOT NULL REFERENCES agent_profiles(id),
                        title TEXT NOT NULL,
                        created_at REAL NOT NULL,
                        updated_at REAL NOT NULL,
                        archived_at REAL
                    );
                    CREATE INDEX IF NOT EXISTS agent_threads_profile_updated
                        ON agent_threads(profile_id, updated_at DESC);
                    CREATE TABLE IF NOT EXISTS agent_messages (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        thread_id TEXT NOT NULL REFERENCES agent_threads(id),
                        role TEXT NOT NULL CHECK(role IN ('user','assistant','system')),
                        content TEXT NOT NULL,
                        run_id TEXT NOT NULL DEFAULT '',
                        created_at REAL NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS agent_messages_thread_id
                        ON agent_messages(thread_id, id);
                """)
                conn.commit()
                self._secure_sidecars()
                self._initialized = True
            finally:
                try:
                    fcntl.flock(lock_fd, fcntl.LOCK_UN)
                finally:
                    os.close(lock_fd)

    @staticmethod
    def _profile(row: sqlite3.Row | None) -> dict[str, Any] | None:
        if row is None:
            return None
        return {
            "id": row["id"], "name": row["name"], "base_set": row["base_set"],
            "instructions": row["instructions"], "created_at": row["created_at"],
            "updated_at": row["updated_at"], "archived": row["archived_at"] is not None,
        }

    def list_profiles(self, include_archived: bool = False) -> list[dict[str, Any]]:
        with self._db() as conn:
            if include_archived:
                rows = conn.execute(
                    "SELECT * FROM agent_profiles ORDER BY archived_at IS NOT NULL, updated_at DESC"
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM agent_profiles WHERE archived_at IS NULL ORDER BY updated_at DESC"
                ).fetchall()
        return [self._profile(row) for row in rows if row is not None]

    def get_profile(self, profile_id: str, include_archived: bool = False) -> dict[str, Any] | None:
        if not isinstance(profile_id, str) or not profile_id.isascii() or len(profile_id) > 80:
            return None
        with self._db() as conn:
            row = conn.execute(
                "SELECT * FROM agent_profiles WHERE id=?" + ("" if include_archived else " AND archived_at IS NULL"),
                (profile_id,),
            ).fetchone()
        return self._profile(row)

    def create_profile(self, name: Any, base_set: Any = "researcher",
                       instructions: Any = "") -> dict[str, Any]:
        name = _clean_text(name, "name", MAX_NAME_CHARS)
        if any(ord(ch) < 32 or ord(ch) == 127 for ch in name):
            raise ProfileError("name contains control characters")
        if not isinstance(base_set, str) or base_set not in BASE_SETS:
            raise ProfileError("base_set must be one of " + ", ".join(BASE_SETS))
        instructions = _clean_text(instructions, "instructions", MAX_INSTRUCTION_CHARS, allow_empty=True)
        now = time.time()
        profile_id = "agent-" + uuid.uuid4().hex[:24]
        try:
            with self._db() as conn:
                conn.execute("BEGIN IMMEDIATE")
                count = conn.execute(
                    "SELECT COUNT(*) FROM agent_profiles WHERE archived_at IS NULL"
                ).fetchone()[0]
                if count >= MAX_ACTIVE_PROFILES:
                    raise ProfileError(f"active profile limit reached ({MAX_ACTIVE_PROFILES})")
                conn.execute(
                    "INSERT INTO agent_profiles(id,name,name_key,base_set,instructions,created_at,updated_at) "
                    "VALUES(?,?,?,?,?,?,?)",
                    (profile_id, name, name.casefold(), base_set, instructions, now, now),
                )
                row = conn.execute("SELECT * FROM agent_profiles WHERE id=?", (profile_id,)).fetchone()
                conn.commit()
        except sqlite3.IntegrityError:
            raise ProfileError("an active agent already uses that name") from None
        return self._profile(row) or {}

    def update_profile(self, profile_id: str, changes: dict[str, Any]) -> dict[str, Any] | None:
        if not isinstance(changes, dict):
            raise ProfileError("profile changes must be an object")
        allowed = {"name", "base_set", "instructions"}
        if set(changes) - allowed:
            raise ProfileError("only name, base_set and instructions may be changed")
        current = self.get_profile(profile_id)
        if current is None:
            return None
        updates: dict[str, Any] = {}
        if "name" in changes:
            name = _clean_text(changes["name"], "name", MAX_NAME_CHARS)
            if any(ord(ch) < 32 or ord(ch) == 127 for ch in name):
                raise ProfileError("name contains control characters")
            updates["name"], updates["name_key"] = name, name.casefold()
        if "base_set" in changes:
            base_set = changes["base_set"]
            if not isinstance(base_set, str) or base_set not in BASE_SETS:
                raise ProfileError("base_set must be one of " + ", ".join(BASE_SETS))
            updates["base_set"] = base_set
        if "instructions" in changes:
            updates["instructions"] = _clean_text(
                changes["instructions"], "instructions", MAX_INSTRUCTION_CHARS, allow_empty=True
            )
        if not updates:
            return current
        updates["updated_at"] = time.time()
        assignments = ",".join(f"{key}=?" for key in updates)
        values = list(updates.values()) + [profile_id]
        try:
            with self._db() as conn:
                conn.execute("BEGIN IMMEDIATE")
                conn.execute(
                    f"UPDATE agent_profiles SET {assignments} WHERE id=? AND archived_at IS NULL", values
                )
                row = conn.execute("SELECT * FROM agent_profiles WHERE id=?", (profile_id,)).fetchone()
                conn.commit()
        except sqlite3.IntegrityError:
            raise ProfileError("an active agent already uses that name") from None
        return self._profile(row)

    def archive_profile(self, profile_id: str) -> bool:
        now = time.time()
        with self._db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            cur = conn.execute(
                "UPDATE agent_profiles SET archived_at=?,updated_at=? "
                "WHERE id=? AND archived_at IS NULL",
                (now, now, profile_id),
            )
            conn.commit()
        return cur.rowcount == 1

    def create_thread(self, profile_id: str, title: Any = "New conversation") -> dict[str, Any]:
        if self.get_profile(profile_id) is None:
            raise ProfileError("active agent profile not found")
        title = _clean_text(title or "New conversation", "title", MAX_THREAD_TITLE_CHARS)
        now, thread_id = time.time(), uuid.uuid4().hex
        with self._db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            cur = conn.execute(
                "INSERT INTO agent_threads(id,profile_id,title,created_at,updated_at) "
                "SELECT ?,?,?,?,? WHERE EXISTS "
                "(SELECT 1 FROM agent_profiles WHERE id=? AND archived_at IS NULL)",
                (thread_id, profile_id, title, now, now, profile_id),
            )
            if cur.rowcount != 1:
                conn.rollback()
                raise ProfileError("active agent profile not found")
            conn.commit()
        return {"id": thread_id, "profile_id": profile_id, "title": title,
                "created_at": now, "updated_at": now, "archived": False}

    def list_threads(self, profile_id: str, limit: int = 50) -> list[dict[str, Any]]:
        limit = max(1, min(100, int(limit)))
        with self._db() as conn:
            rows = conn.execute(
                "SELECT * FROM agent_threads WHERE profile_id=? AND archived_at IS NULL "
                "ORDER BY updated_at DESC LIMIT ?", (profile_id, limit)
            ).fetchall()
        return [{"id": r["id"], "profile_id": r["profile_id"], "title": r["title"],
                 "created_at": r["created_at"], "updated_at": r["updated_at"], "archived": False}
                for r in rows]

    def get_thread(self, thread_id: str, include_archived: bool = False) -> dict[str, Any] | None:
        if not isinstance(thread_id, str) or not thread_id.isascii() or len(thread_id) > 80:
            return None
        with self._db() as conn:
            row = conn.execute(
                "SELECT * FROM agent_threads WHERE id=?" + ("" if include_archived else " AND archived_at IS NULL"),
                (thread_id,),
            ).fetchone()
        if row is None:
            return None
        return {"id": row["id"], "profile_id": row["profile_id"], "title": row["title"],
                "created_at": row["created_at"], "updated_at": row["updated_at"],
                "archived": row["archived_at"] is not None}

    def thread_messages(self, thread_id: str, limit: int = 200) -> list[dict[str, Any]]:
        limit = max(1, min(500, int(limit)))
        with self._db() as conn:
            rows = conn.execute(
                "SELECT id,role,content,run_id,created_at FROM agent_messages "
                "WHERE thread_id=? ORDER BY id DESC LIMIT ?", (thread_id, limit)
            ).fetchall()
        return [{"id": r["id"], "role": r["role"], "content": r["content"],
                 "run_id": r["run_id"], "created_at": r["created_at"]}
                for r in reversed(rows)]

    def add_message(self, thread_id: str, role: str, content: Any, run_id: str = "") -> dict[str, Any]:
        if role not in {"user", "assistant", "system"}:
            raise ProfileError("message role is invalid")
        content = _clean_text(content, "message", MAX_MESSAGE_CHARS, allow_empty=True)
        now = time.time()
        with self._db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            cur = conn.execute(
                "INSERT INTO agent_messages(thread_id,role,content,run_id,created_at) "
                "SELECT ?,?,?,?,? WHERE EXISTS (SELECT 1 FROM agent_threads WHERE id=? AND archived_at IS NULL)",
                (thread_id, role, content, str(run_id or "")[:128], now, thread_id),
            )
            if cur.rowcount != 1:
                conn.rollback()
                raise ProfileError("active conversation thread not found")
            if role == "user":
                row = conn.execute("SELECT title FROM agent_threads WHERE id=?", (thread_id,)).fetchone()
                if row and row["title"] == "New conversation":
                    title = content.splitlines()[0][:MAX_THREAD_TITLE_CHARS] or "New conversation"
                    conn.execute("UPDATE agent_threads SET title=?,updated_at=? WHERE id=?",
                                 (title, now, thread_id))
                else:
                    conn.execute("UPDATE agent_threads SET updated_at=? WHERE id=?", (now, thread_id))
            else:
                conn.execute("UPDATE agent_threads SET updated_at=? WHERE id=?", (now, thread_id))
            message_id = cur.lastrowid
            conn.commit()
        return {"id": message_id, "thread_id": thread_id, "role": role,
                "content": content, "run_id": str(run_id or "")[:128], "created_at": now}

    def archive_thread(self, thread_id: str) -> bool:
        with self._db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            cur = conn.execute(
                "UPDATE agent_threads SET archived_at=?,updated_at=? "
                "WHERE id=? AND archived_at IS NULL", (time.time(), time.time(), thread_id)
            )
            conn.commit()
        return cur.rowcount == 1
