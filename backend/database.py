"""SQLite persistence layer for PhotonX.

A single shared connection guarded by a re-entrant lock keeps the code simple
and is more than fast enough for this multi-user but low-QPS tool.
"""
from __future__ import annotations

import json
import re
import sqlite3
import threading
from typing import Any, Iterable, Optional

from . import config

_lock = threading.RLock()
_conn = sqlite3.connect(str(config.DB_PATH), check_same_thread=False)
_conn.row_factory = sqlite3.Row


SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    username      TEXT UNIQUE NOT NULL,
    password_hash TEXT NOT NULL,
    role          TEXT NOT NULL DEFAULT 'user',
    permissions   TEXT NOT NULL DEFAULT '{"update_rag": false, "add_rag": false, "remove_rag": false}',
    created_at    REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS taxonomy (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    type       TEXT NOT NULL,            -- country | category | subcategory | test
    name       TEXT NOT NULL,
    created_at REAL NOT NULL,
    UNIQUE(type, name)
);

CREATE TABLE IF NOT EXISTS files (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    filename    TEXT NOT NULL,
    stored_path TEXT NOT NULL,
    size        INTEGER NOT NULL,
    country     TEXT,
    category    TEXT,
    subcategory TEXT,
    test        TEXT,
    uploaded_by INTEGER,
    clauses     INTEGER DEFAULT 0,
    ingested    INTEGER DEFAULT 0,
    created_at  REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS chats (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     INTEGER NOT NULL,
    country     TEXT,
    category    TEXT,
    subcategory TEXT,
    test        TEXT,
    title       TEXT,
    created_at  REAL NOT NULL,
    updated_at  REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS messages (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id    INTEGER NOT NULL,
    role       TEXT NOT NULL,            -- user | assistant
    content    TEXT NOT NULL,
    sources    TEXT,                     -- JSON array of source dicts
    qa         TEXT,                     -- JSON QA-gate verdict for assistant msgs
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS answer_jobs (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id    INTEGER NOT NULL,
    user_id    INTEGER NOT NULL,
    question   TEXT NOT NULL,
    metadata   TEXT,                     -- JSON scope (country, category, ..., doc_ids)
    status     TEXT NOT NULL,            -- running | waiting | done | error | dismissed
    steps      TEXT,                     -- JSON [{name, started, seconds}]
    error      TEXT,
    message_id INTEGER,
    started    REAL NOT NULL,
    finished   REAL,
    updated_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS corrections (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    text       TEXT NOT NULL,            -- the learned rule / correction
    scope      TEXT,                     -- JSON {country,category,subcategory,test} or NULL = global
    source     TEXT,                     -- optional: what triggered it
    active     INTEGER DEFAULT 1,
    created_by INTEGER,
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS commands (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    title      TEXT NOT NULL,
    prompt     TEXT NOT NULL,
    created_by INTEGER,
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS feedback (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     INTEGER NOT NULL,
    username    TEXT NOT NULL,
    type        TEXT NOT NULL DEFAULT 'suggestion',
    title       TEXT,
    message     TEXT NOT NULL,
    admin_reply TEXT,
    read_at     REAL,
    replied_at  REAL,
    deleted_at  REAL,
    created_at  REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_chats_user   ON chats(user_id);
CREATE INDEX IF NOT EXISTS idx_msg_chat     ON messages(chat_id);
CREATE INDEX IF NOT EXISTS idx_tax_type     ON taxonomy(type);
"""


def init() -> None:
    """Create tables and seed defaults on first run."""
    import time

    from . import auth

    with _lock:
        _conn.executescript(SCHEMA)
        _conn.commit()

        # Lightweight migration: add columns introduced after the first release
        # without wiping existing databases.
        msg_cols = {r["name"] for r in _conn.execute("PRAGMA table_info(messages)").fetchall()}
        if "qa" not in msg_cols:
            _conn.execute("ALTER TABLE messages ADD COLUMN qa TEXT")
            _conn.commit()
        if "steps" not in msg_cols:  # the steps an answer went through, shown under it
            _conn.execute("ALTER TABLE messages ADD COLUMN steps TEXT")
            _conn.commit()

        feedback_cols = {r["name"] for r in _conn.execute("PRAGMA table_info(feedback)").fetchall()}
        for col_name, col_type in {
            "admin_reply": "TEXT",
            "replied_at": "REAL",
            "deleted_at": "REAL",
        }.items():
            if col_name not in feedback_cols:
                _conn.execute(f"ALTER TABLE feedback ADD COLUMN {col_name} {col_type}")
        _conn.commit()

        file_cols = {r["name"] for r in _conn.execute("PRAGMA table_info(files)").fetchall()}
        if "sha256" not in file_cols:  # same PDF uploaded twice is detected by content, not name
            _conn.execute("ALTER TABLE files ADD COLUMN sha256 TEXT")
            _conn.commit()
        for _col, _typ in (("pages_total", "INTEGER"), ("pages_empty", "TEXT")):
            if _col not in file_cols:  # pages that gave no readable text at indexing time
                _conn.execute(f"ALTER TABLE files ADD COLUMN {_col} {_typ}")
                _conn.commit()

        if "begun" not in {r["name"] for r in _conn.execute("PRAGMA table_info(answer_jobs)").fetchall()}:
            _conn.execute("ALTER TABLE answer_jobs ADD COLUMN begun INTEGER NOT NULL DEFAULT 0")  # see jobs.resume_all
            _conn.commit()

        # Every PDF is kept with its full path. After the project was moved or copied to another folder or
        # computer, the files are found again in the uploads folder beside it.
        for r in _conn.execute("SELECT id, stored_path FROM files").fetchall():
            here = config.UPLOAD_DIR / re.split(r"[\\/]", r["stored_path"])[-1]
            if str(here) != r["stored_path"] and here.is_file():
                _conn.execute("UPDATE files SET stored_path = ? WHERE id = ?", (str(here), r["id"]))
        _conn.commit()

        user_cols = {r["name"] for r in _conn.execute("PRAGMA table_info(users)").fetchall()}
        if "permissions" not in user_cols:
            _conn.execute(
                "ALTER TABLE users ADD COLUMN permissions TEXT NOT NULL DEFAULT '{\"update_rag\": false, \"add_rag\": false, \"remove_rag\": false}'"
            )
            _conn.commit()

        # The first super admin, made only while there is none. It can get another name later: the old one must not come back
        # beside it at the next start, and an ordinary account called "admin" must not be lifted.
        if _conn.execute("SELECT 1 FROM users WHERE role = 'super_admin'").fetchone() is None:
            name, rights = config.DEFAULT_ADMIN_USERNAME, json.dumps({"update_rag": True, "add_rag": True, "remove_rag": True})
            if _conn.execute("SELECT 1 FROM users WHERE username = ?", (name,)).fetchone():
                _conn.execute("UPDATE users SET role = 'super_admin', permissions = ? WHERE username = ?", (rights, name))
            else:
                _conn.execute(
                    "INSERT INTO users (username, password_hash, role, permissions, created_at) VALUES (?,?,'super_admin',?,?)",
                    (name, auth.hash_password(config.new_first_password()), rights, time.time()),
                )

        # Seed taxonomy, on the first run only: an item the admin removed must not come back at every start.
        first_run = _conn.execute("SELECT COUNT(*) AS c FROM taxonomy").fetchone()["c"] == 0
        for _type, names in config.SEED_TAXONOMY.items() if first_run else ():
            for _name in names:
                _conn.execute(
                    "INSERT OR IGNORE INTO taxonomy (type, name, created_at) VALUES (?,?,?)",
                    (_type, _name, time.time()),
                )
        _conn.commit()


# ---------------------------------------------------------------------------
# Low level helpers
# ---------------------------------------------------------------------------
def q(sql: str, *params: Any) -> list[dict]:
    with _lock:
        rows = _conn.execute(sql, params).fetchall()
    return [dict(r) for r in rows]


def q1(sql: str, *params: Any) -> Optional[dict]:
    rows = q(sql, *params)
    return rows[0] if rows else None


def ex(sql: str, *params: Any) -> int:
    """Execute a write statement, return lastrowid."""
    with _lock:
        cur = _conn.execute(sql, params)
        _conn.commit()
        return cur.lastrowid or 0


def now() -> float:
    import time

    return time.time()


def loads(value: Optional[str]) -> Any:
    if not value:
        return None
    try:
        return json.loads(value)
    except (ValueError, TypeError):
        return None


def dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


__all__ = ["init", "q", "q1", "ex", "now", "loads", "dumps"]
