"""SQLite persistence for sessions, messages, runs, and progress events."""

from __future__ import annotations

import sqlite3
import threading
from typing import Any, Optional

_lock = threading.Lock()
_conn: Optional[sqlite3.Connection] = None


def init(path) -> None:
    global _conn
    path.parent.mkdir(parents=True, exist_ok=True)
    with _lock:
        if _conn is not None:
            _conn.close()
        conn = sqlite3.connect(str(path), check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                id TEXT PRIMARY KEY,
                username TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS login_tokens (
                token TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS sessions (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                status TEXT NOT NULL,
                agent_session_id TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                user_id TEXT
            );
            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id TEXT NOT NULL,
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id TEXT NOT NULL,
                status TEXT NOT NULL,
                started_at TEXT NOT NULL,
                ended_at TEXT,
                exit_code INTEGER,
                error TEXT
            );
            CREATE TABLE IF NOT EXISTS events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id INTEGER NOT NULL,
                session_id TEXT NOT NULL,
                kind TEXT NOT NULL,
                payload TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS uploads (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id TEXT NOT NULL,
                path TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_messages_session ON messages(session_id, id);
            CREATE INDEX IF NOT EXISTS idx_events_session ON events(session_id, id);
            CREATE INDEX IF NOT EXISTS idx_uploads_session ON uploads(session_id, id);
            CREATE INDEX IF NOT EXISTS idx_tokens_user ON login_tokens(user_id);
            """
        )
        columns = {row[1] for row in conn.execute("PRAGMA table_info(sessions)")}
        if "user_id" not in columns:
            conn.execute("ALTER TABLE sessions ADD COLUMN user_id TEXT")
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id, updated_at)"
        )
        conn.commit()
        _conn = conn


def _require() -> sqlite3.Connection:
    if _conn is None:
        raise RuntimeError("数据库尚未初始化")
    return _conn


def fail_orphans(now: str) -> None:
    with _lock:
        conn = _require()
        conn.execute(
            """
            UPDATE runs
               SET status='failed', ended_at=?, error='服务重启，运行已中断'
             WHERE status='running'
            """,
            (now,),
        )
        conn.execute(
            """
            UPDATE sessions
               SET status='failed', updated_at=?
             WHERE status='running'
            """,
            (now,),
        )
        conn.commit()


def create_user(user_id: str, username: str, password_hash: str, now: str) -> None:
    with _lock:
        conn = _require()
        conn.execute(
            "INSERT INTO users (id, username, password_hash, created_at) VALUES (?, ?, ?, ?)",
            (user_id, username, password_hash, now),
        )
        conn.commit()


def user_by_username(username: str) -> Optional[dict[str, Any]]:
    with _lock:
        row = _require().execute(
            "SELECT id, username, password_hash, created_at FROM users WHERE username=? COLLATE NOCASE",
            (username,),
        ).fetchone()
    return dict(row) if row else None


def user_by_token(token: str) -> Optional[dict[str, Any]]:
    with _lock:
        row = _require().execute(
            """
            SELECT users.id, users.username
              FROM login_tokens
              JOIN users ON users.id = login_tokens.user_id
             WHERE login_tokens.token=?
            """,
            (token,),
        ).fetchone()
    return dict(row) if row else None


def create_login_token(user_id: str, token: str, now: str) -> None:
    with _lock:
        conn = _require()
        conn.execute(
            "INSERT INTO login_tokens (token, user_id, created_at) VALUES (?, ?, ?)",
            (token, user_id, now),
        )
        conn.commit()


def delete_login_token(token: str) -> None:
    with _lock:
        conn = _require()
        conn.execute("DELETE FROM login_tokens WHERE token=?", (token,))
        conn.commit()


def claim_unowned(user_id: str) -> None:
    with _lock:
        conn = _require()
        conn.execute(
            "UPDATE sessions SET user_id=? WHERE user_id IS NULL OR user_id=''",
            (user_id,),
        )
        conn.commit()


def create_session(session_id: str, title: str, now: str, user_id: str) -> None:
    with _lock:
        conn = _require()
        conn.execute(
            "INSERT INTO sessions (id, title, status, agent_session_id, created_at, updated_at, user_id) VALUES (?, ?, 'idle', NULL, ?, ?, ?)",
            (session_id, title, now, now, user_id),
        )
        conn.commit()


def list_sessions(user_id: str) -> list[dict[str, Any]]:
    with _lock:
        rows = _require().execute(
            "SELECT * FROM sessions WHERE user_id=? ORDER BY updated_at DESC",
            (user_id,),
        ).fetchall()
    return [dict(row) for row in rows]


def get_session(session_id: str) -> Optional[dict[str, Any]]:
    with _lock:
        row = _require().execute(
            "SELECT * FROM sessions WHERE id=?", (session_id,)
        ).fetchone()
    return dict(row) if row else None


def touch(session_id: str, now: str, status: Optional[str] = None, title: Optional[str] = None) -> None:
    with _lock:
        conn = _require()
        if status is not None and title is not None:
            conn.execute(
                "UPDATE sessions SET status=?, title=?, updated_at=? WHERE id=?",
                (status, title, now, session_id),
            )
        elif status is not None:
            conn.execute(
                "UPDATE sessions SET status=?, updated_at=? WHERE id=?",
                (status, now, session_id),
            )
        elif title is not None:
            conn.execute(
                "UPDATE sessions SET title=?, updated_at=? WHERE id=?",
                (title, now, session_id),
            )
        else:
            conn.execute(
                "UPDATE sessions SET updated_at=? WHERE id=?", (now, session_id)
            )
        conn.commit()


def set_agent_session(session_id: str, agent_session_id: Optional[str]) -> None:
    with _lock:
        conn = _require()
        conn.execute(
            "UPDATE sessions SET agent_session_id=? WHERE id=?",
            (agent_session_id, session_id),
        )
        conn.commit()


def add_message(session_id: str, role: str, content: str, now: str) -> int:
    with _lock:
        conn = _require()
        cur = conn.execute(
            "INSERT INTO messages (session_id, role, content, created_at) VALUES (?, ?, ?, ?)",
            (session_id, role, content, now),
        )
        conn.commit()
        return int(cur.lastrowid)


def list_messages(session_id: str) -> list[dict[str, Any]]:
    with _lock:
        rows = _require().execute(
            "SELECT id, session_id, role, content, created_at FROM messages WHERE session_id=? ORDER BY id",
            (session_id,),
        ).fetchall()
    return [dict(row) for row in rows]


def create_run(session_id: str, now: str) -> int:
    with _lock:
        conn = _require()
        cur = conn.execute(
            "INSERT INTO runs (session_id, status, started_at) VALUES (?, 'running', ?)",
            (session_id, now),
        )
        conn.commit()
        return int(cur.lastrowid)


def finish_run(run_id: int, status: str, now: str, exit_code: Optional[int], error: Optional[str]) -> None:
    with _lock:
        conn = _require()
        conn.execute(
            "UPDATE runs SET status=?, ended_at=?, exit_code=?, error=? WHERE id=?",
            (status, now, exit_code, error, run_id),
        )
        conn.commit()


def add_event(run_id: int, session_id: str, kind: str, payload: str, now: str) -> int:
    with _lock:
        conn = _require()
        cur = conn.execute(
            "INSERT INTO events (run_id, session_id, kind, payload, created_at) VALUES (?, ?, ?, ?, ?)",
            (run_id, session_id, kind, payload, now),
        )
        conn.commit()
        return int(cur.lastrowid)


def list_events(session_id: str, after: int = 0, limit: int = 300) -> list[dict[str, Any]]:
    with _lock:
        rows = _require().execute(
            """
            SELECT id, run_id, session_id, kind, payload, created_at
              FROM events
             WHERE session_id=? AND id>?
             ORDER BY id
             LIMIT ?
            """,
            (session_id, after, limit),
        ).fetchall()
    return [dict(row) for row in rows]


def delete_session(session_id: str) -> None:
    with _lock:
        conn = _require()
        conn.execute("DELETE FROM events WHERE session_id=?", (session_id,))
        conn.execute("DELETE FROM messages WHERE session_id=?", (session_id,))
        conn.execute("DELETE FROM runs WHERE session_id=?", (session_id,))
        conn.execute("DELETE FROM uploads WHERE session_id=?", (session_id,))
        conn.execute("DELETE FROM sessions WHERE id=?", (session_id,))
        conn.commit()


def add_upload(session_id: str, path: str, now: str) -> None:
    with _lock:
        conn = _require()
        conn.execute("DELETE FROM uploads WHERE session_id=? AND path=?", (session_id, path))
        conn.execute(
            "INSERT INTO uploads (session_id, path, created_at) VALUES (?, ?, ?)",
            (session_id, path, now),
        )
        conn.commit()


def list_uploads(session_id: str) -> list[dict[str, Any]]:
    with _lock:
        rows = _require().execute(
            "SELECT path, created_at FROM uploads WHERE session_id=? ORDER BY id",
            (session_id,),
        ).fetchall()
    return [dict(row) for row in rows]
