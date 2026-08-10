import sqlite3
import uuid
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
DB_PATH = DATA_DIR / "sentinel.db"

# Local naive timestamps, minute precision, sortable as strings.
TIME_FMT = "%Y-%m-%d %H:%M"

router = APIRouter()


def _connect():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = _connect()
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS reminders (
            id TEXT PRIMARY KEY,
            text TEXT NOT NULL,
            due_at TEXT NOT NULL,
            created_at TEXT NOT NULL,
            status TEXT DEFAULT 'pending'
        )
        """
    )
    conn.execute("CREATE TABLE IF NOT EXISTS app_state (key TEXT PRIMARY KEY, value TEXT)")
    conn.commit()
    conn.close()


def add(text: str, due: datetime) -> dict:
    reminder = {
        "id": str(uuid.uuid4()),
        "text": text,
        "due_at": due.strftime(TIME_FMT),
        "created_at": datetime.now().strftime(TIME_FMT),
        "status": "pending",
    }
    conn = _connect()
    conn.execute(
        "INSERT INTO reminders (id, text, due_at, created_at, status) VALUES (?, ?, ?, ?, ?)",
        (reminder["id"], reminder["text"], reminder["due_at"], reminder["created_at"], reminder["status"]),
    )
    conn.commit()
    conn.close()
    return reminder


def list_pending() -> list[dict]:
    conn = _connect()
    rows = conn.execute(
        "SELECT * FROM reminders WHERE status = 'pending' ORDER BY due_at"
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def cancel(id_prefix: str) -> bool:
    conn = _connect()
    row = conn.execute(
        "SELECT id FROM reminders WHERE status = 'pending' AND id LIKE ?", (f"{id_prefix}%",)
    ).fetchone()
    if row is None:
        conn.close()
        return False
    conn.execute("UPDATE reminders SET status = 'cancelled' WHERE id = ?", (row["id"],))
    conn.commit()
    conn.close()
    return True


def take_due() -> list[dict]:
    now = datetime.now().strftime(TIME_FMT)
    conn = _connect()
    rows = conn.execute(
        "SELECT * FROM reminders WHERE status = 'pending' AND due_at <= ?", (now,)
    ).fetchall()
    due = [dict(r) for r in rows]
    if due:
        conn.executemany("UPDATE reminders SET status = 'fired' WHERE id = ?", [(r["id"],) for r in due])
        conn.commit()
    conn.close()
    return due


def get_app_state(key: str) -> str | None:
    conn = _connect()
    row = conn.execute("SELECT value FROM app_state WHERE key = ?", (key,)).fetchone()
    conn.close()
    return row["value"] if row else None


def set_app_state(key: str, value: str):
    conn = _connect()
    conn.execute(
        "INSERT INTO app_state (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = ?",
        (key, value, value),
    )
    conn.commit()
    conn.close()


@router.get("/api/reminders")
def list_reminders_endpoint():
    return list_pending()


@router.delete("/api/reminders/{reminder_id}")
def cancel_reminder_endpoint(reminder_id: str):
    return {"ok": cancel(reminder_id)}
