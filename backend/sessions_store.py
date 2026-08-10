import json
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
DB_PATH = DATA_DIR / "sentinel.db"

router = APIRouter()


def _connect():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = _connect()
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS sessions (
            id TEXT PRIMARY KEY,
            title TEXT,
            model TEXT,
            created_at TEXT,
            updated_at TEXT,
            messages TEXT
        )
        """
    )
    conn.commit()
    conn.close()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class CreateSessionRequest(BaseModel):
    model: str


class UpdateSessionRequest(BaseModel):
    title: str | None = None
    model: str | None = None
    messages: list[dict] | None = None


@router.get("/api/sessions")
def list_sessions():
    conn = _connect()
    rows = conn.execute(
        "SELECT id, title, model, created_at, updated_at FROM sessions ORDER BY updated_at DESC"
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


@router.post("/api/sessions")
def create_session(req: CreateSessionRequest):
    session_id = str(uuid.uuid4())
    now = _now()
    conn = _connect()
    conn.execute(
        "INSERT INTO sessions (id, title, model, created_at, updated_at, messages) VALUES (?, ?, ?, ?, ?, ?)",
        (session_id, "New chat", req.model, now, now, json.dumps([])),
    )
    conn.commit()
    conn.close()
    return {
        "id": session_id,
        "title": "New chat",
        "model": req.model,
        "created_at": now,
        "updated_at": now,
        "messages": [],
    }


@router.get("/api/sessions/{session_id}")
def get_session(session_id: str):
    conn = _connect()
    row = conn.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
    conn.close()
    if row is None:
        raise HTTPException(status_code=404, detail="Session not found")
    result = dict(row)
    result["messages"] = json.loads(result["messages"])
    return result


@router.put("/api/sessions/{session_id}")
def update_session(session_id: str, req: UpdateSessionRequest):
    conn = _connect()
    row = conn.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
    if row is None:
        conn.close()
        raise HTTPException(status_code=404, detail="Session not found")

    title = req.title if req.title is not None else row["title"]
    model = req.model if req.model is not None else row["model"]
    messages = json.dumps(req.messages) if req.messages is not None else row["messages"]

    conn.execute(
        "UPDATE sessions SET title = ?, model = ?, messages = ?, updated_at = ? WHERE id = ?",
        (title, model, messages, _now(), session_id),
    )
    conn.commit()
    conn.close()
    if req.messages is not None:
        # Imported lazily: memory_worker depends on memory_store, which reads this db.
        from backend import memory_worker

        memory_worker.enqueue(session_id)
    return {"ok": True}


@router.delete("/api/sessions/{session_id}")
def delete_session(session_id: str):
    conn = _connect()
    conn.execute("DELETE FROM sessions WHERE id = ?", (session_id,))
    conn.commit()
    conn.close()
    return {"ok": True}
