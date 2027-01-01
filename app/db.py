import hashlib
import secrets
import sqlite3
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app import config

DB_PATH = Path(__file__).resolve().parent.parent / "darwaza.db"
_pool = None


class Postgres:
    """SQLite jaisa istemal: `?` wali queries dono jagah chalti hain."""

    def __init__(self, conn):
        self.conn = conn

    def execute(self, sql, params=()):
        return self.conn.execute(sql.replace("?", "%s"), params)


def _get_pool():
    global _pool
    if _pool is None:
        from psycopg.rows import dict_row
        from psycopg_pool import ConnectionPool

        _pool = ConnectionPool(
            config.DATABASE_URL,
            min_size=0,  # khaali samay mein database so sake
            max_size=5,
            max_idle=60,
            check=ConnectionPool.check_connection,
            kwargs={"row_factory": dict_row},
            open=True,
        )
    return _pool


def close():
    global _pool
    if _pool:
        _pool.close()
        _pool = None


@contextmanager
def get_db():
    if config.DATABASE_URL:
        with _get_pool().connection() as conn:  # commit ya rollback khud hota hai
            yield Postgres(conn)
        return
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


TABLES = (
    """CREATE TABLE IF NOT EXISTS api_keys (
        id TEXT PRIMARY KEY,
        key_hash TEXT NOT NULL UNIQUE,
        expires_at BIGINT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS counts (
        day TEXT NOT NULL,
        name TEXT NOT NULL,
        total INTEGER NOT NULL,
        PRIMARY KEY (day, name)
    )""",
    # Sirf hisaab: sawaal aur jawab kabhi save nahi hote
    """CREATE TABLE IF NOT EXISTS requests (
        key_id TEXT NOT NULL,
        at BIGINT NOT NULL,
        model TEXT NOT NULL,
        status INTEGER NOT NULL,
        prompt_tokens INTEGER NOT NULL,
        completion_tokens INTEGER NOT NULL,
        ms INTEGER NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS requests_by_key ON requests (key_id, at)",
    """CREATE TABLE IF NOT EXISTS wrong_keys (
        visitor TEXT PRIMARY KEY,
        fails INTEGER NOT NULL,
        last_at BIGINT NOT NULL
    )""",
)


def init_db():
    with get_db() as db:
        for sql in TABLES:
            db.execute(sql)


def now() -> int:
    return int(time.time())


def day(days_ago: int = 0) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=days_ago)).strftime("%Y-%m-%d")


# ---------- ginti ----------
def count_up(name: str, by: int = 1) -> int:
    """Aaj ki ginti badhata hai aur nayi ginti lautata hai. Ek hi query hai, isliye
    do request ek saath aayein to bhi koi ginti chhootti nahi."""
    with get_db() as db:
        row = db.execute(
            """INSERT INTO counts (day, name, total) VALUES (?, ?, ?)
            ON CONFLICT (day, name) DO UPDATE SET total = counts.total + excluded.total
            RETURNING total""",
            (day(), name, by),
        ).fetchone()
    return row["total"]


def count_today(name: str) -> int:
    with get_db() as db:
        row = db.execute("SELECT total FROM counts WHERE day = ? AND name = ?", (day(), name)).fetchone()
    return row["total"] if row else 0


# ---------- keys ----------
def _hash(key: str) -> str:
    # Key khud 192-bit random hai, isliye yahan dheema password hash zaroori nahi
    return hashlib.sha256(key.encode()).hexdigest()


def create_key() -> tuple[str, int]:
    """Nayi key. Asli key sirf ek baar dikhti hai, database mein uska hash rehta hai."""
    key = "dz_" + secrets.token_urlsafe(24)
    expires_at = now() + config.KEY_DAYS * 86400
    with get_db() as db:
        old = now() - config.KEEP_DAYS * 86400
        db.execute("DELETE FROM api_keys WHERE expires_at < ?", (old,))
        db.execute("DELETE FROM requests WHERE at < ?", (old,))
        db.execute("DELETE FROM counts WHERE day < ?", (day(2),))
        db.execute("DELETE FROM wrong_keys WHERE last_at < ?", (now() - 86400,))
        db.execute(
            "INSERT INTO api_keys (id, key_hash, expires_at) VALUES (?, ?, ?)",
            (secrets.token_hex(8), _hash(key), expires_at),
        )
    return key, expires_at


def find_key(key: str) -> dict | None:
    with get_db() as db:
        row = db.execute("SELECT id, expires_at FROM api_keys WHERE key_hash = ?", (_hash(key),)).fetchone()
    return dict(row) if row else None


def delete_key(key_id: str):
    with get_db() as db:
        db.execute("DELETE FROM api_keys WHERE id = ?", (key_id,))
        db.execute("DELETE FROM requests WHERE key_id = ?", (key_id,))


# ---------- galat keys ----------
def locked_for(visitor: str) -> int:
    """Kitne second tak band hai. 0 matlab khula hai."""
    with get_db() as db:
        row = db.execute("SELECT fails, last_at FROM wrong_keys WHERE visitor = ?", (visitor,)).fetchone()
    if not row or row["fails"] < config.WRONG_KEYS:
        return 0
    return max(0, row["last_at"] + config.LOCK_HOURS * 3600 - now())


def wrong_key(visitor: str):
    with get_db() as db:
        db.execute(
            """INSERT INTO wrong_keys (visitor, fails, last_at) VALUES (?, 1, ?)
            ON CONFLICT (visitor) DO UPDATE SET
                fails = CASE WHEN wrong_keys.last_at < ? THEN 1 ELSE wrong_keys.fails + 1 END,
                last_at = excluded.last_at""",
            (visitor, now(), now() - config.LOCK_HOURS * 3600),
        )


# ---------- hisaab ----------
def log_request(key_id: str, model: str, status: int, prompt_tokens: int, completion_tokens: int, ms: int):
    with get_db() as db:
        db.execute(
            """INSERT INTO requests (key_id, at, model, status, prompt_tokens, completion_tokens, ms)
            VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (key_id, now(), model, status, prompt_tokens, completion_tokens, ms),
        )


def recent_requests(key_id: str, limit: int = 20) -> list[dict]:
    with get_db() as db:
        rows = db.execute(
            """SELECT at, model, status, prompt_tokens, completion_tokens, ms
            FROM requests WHERE key_id = ? ORDER BY at DESC LIMIT ?""",
            (key_id, limit),
        ).fetchall()
    return [dict(r) for r in rows]
