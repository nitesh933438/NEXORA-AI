"""Centralized SQLite database connection and lifecycle management for NEXORA AI.

Implements P0-3 reliability requirements:
- PRAGMA journal_mode = WAL
- PRAGMA foreign_keys = ON on every connection
- Configurable busy timeout (default 15000 ms)
- Parameterized queries and safe transaction rollback
- Preserves existing database files and schemas
"""

import logging
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path

logger = logging.getLogger("nexora.db")

BASE_DIR = Path(__file__).resolve().parents[1]


def resolve_db_path() -> Path:
    """Resolve SQLite database path from NEXORA_DB_PATH, NEXORA_DATA_DIR, or default backend dir."""
    explicit = (os.getenv("NEXORA_DB_PATH") or "").strip()
    if explicit:
        path = Path(explicit).expanduser()
        path.parent.mkdir(parents=True, exist_ok=True)
        return path
    data_dir = (os.getenv("NEXORA_DATA_DIR") or "").strip()
    if data_dir:
        path = Path(data_dir).expanduser() / "database" / "nexora.db"
        path.parent.mkdir(parents=True, exist_ok=True)
        return path
    return BASE_DIR / "nexora.db"


DB_PATH = resolve_db_path()


def _resolve_busy_timeout_ms(raw_value: str | None = None) -> int:
    """Parse and validate SQLite's lock-wait timeout (1 ms to 5 minutes)."""
    value = os.getenv("SQLITE_BUSY_TIMEOUT_MS", "15000") if raw_value is None else raw_value
    try:
        timeout_ms = int(value)
    except (TypeError, ValueError) as exc:
        raise RuntimeError("SQLITE_BUSY_TIMEOUT_MS must be an integer between 1 and 300000.") from exc
    if not 1 <= timeout_ms <= 300000:
        raise RuntimeError("SQLITE_BUSY_TIMEOUT_MS must be between 1 and 300000 milliseconds.")
    return timeout_ms


BUSY_TIMEOUT_MS = _resolve_busy_timeout_ms()


class _ClosingSQLiteConnection(sqlite3.Connection):
    """Close scoped SQLite connections after their transaction context exits."""

    def __exit__(self, exc_type, exc_value, traceback):
        try:
            return super().__exit__(exc_type, exc_value, traceback)
        finally:
            self.close()


def get_db_connection(custom_path: Path | None = None) -> sqlite3.Connection:
    """Create a configured SQLite connection with WAL mode, busy timeout, and foreign keys."""
    target_path = custom_path or DB_PATH
    target_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(
        str(target_path),
        timeout=BUSY_TIMEOUT_MS / 1000.0,
        check_same_thread=False,
        factory=_ClosingSQLiteConnection,
    )
    conn.row_factory = sqlite3.Row
    conn.execute(f"PRAGMA busy_timeout = {BUSY_TIMEOUT_MS};")
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA journal_mode = WAL;")
    return conn

@contextmanager
def db(custom_path: Path | None = None):
    """Context manager for SQLite transactions with automatic commit and rollback."""
    conn = get_db_connection(custom_path)
    try:
        yield conn
        conn.commit()
    except sqlite3.OperationalError as e:
        logger.error("SQLite OperationalError: %s", e)
        conn.rollback()
        raise
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

def init_db(custom_path: Path | None = None):
    """Initialize database tables with WAL mode, foreign keys, and indexes."""
    target_path = custom_path or DB_PATH
    target_path.parent.mkdir(parents=True, exist_ok=True)
    with get_db_connection(target_path) as conn:
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute("""CREATE TABLE IF NOT EXISTS conversations (
            id TEXT PRIMARY KEY, title TEXT NOT NULL, created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL)""")
        conn.execute("""CREATE TABLE IF NOT EXISTS messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT, conversation_id TEXT NOT NULL,
            role TEXT NOT NULL CHECK(role IN ('user','assistant')),
            content TEXT NOT NULL, created_at TEXT NOT NULL,
            FOREIGN KEY(conversation_id) REFERENCES conversations(id) ON DELETE CASCADE)""")
        conn.execute("""CREATE TABLE IF NOT EXISTS memories (
            id INTEGER PRIMARY KEY AUTOINCREMENT, content TEXT NOT NULL,
            created_at TEXT NOT NULL)""")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_messages_conversation ON messages(conversation_id);")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_messages_created ON messages(created_at);")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_memories_created ON memories(created_at);")
        conn.commit()
