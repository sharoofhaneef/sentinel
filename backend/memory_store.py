import json
import sqlite3
import uuid
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from backend import providers
from backend.providers import get_provider

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
DB_PATH = DATA_DIR / "sentinel.db"

KINDS = ("profile", "fact", "episode")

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
        CREATE TABLE IF NOT EXISTS memories (
            id TEXT PRIMARY KEY,
            kind TEXT NOT NULL,
            content TEXT NOT NULL,
            source_session_id TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            last_recalled_at TEXT,
            recall_count INTEGER DEFAULT 0,
            active INTEGER DEFAULT 1,
            embedding BLOB
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_memories_kind ON memories(kind, active)")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS memory_state (
            session_id TEXT PRIMARY KEY,
            extracted_upto INTEGER DEFAULT 0,
            summarized_upto INTEGER DEFAULT 0,
            episode_memory_id TEXT
        )
        """
    )
    conn.commit()
    conn.close()


def _now() -> str:
    return datetime.now(UTC).isoformat()


def pack(vec) -> bytes:
    arr = np.asarray(vec, dtype=np.float32)
    norm = np.linalg.norm(arr)
    if norm > 0:
        arr = arr / norm
    return arr.tobytes()


def unpack(blob: bytes) -> np.ndarray:
    return np.frombuffer(blob, dtype=np.float32)


def _row_to_dict(row) -> dict:
    # noqa SIM118: `row` is a sqlite3.Row, not a dict. Iterating it directly
    # yields column *values*, not keys, so `for k in row` would silently build
    # garbage. .keys() is required here.
    d = {k: row[k] for k in row.keys() if k != "embedding"}  # noqa: SIM118
    d["has_embedding"] = row["embedding"] is not None
    return d


def insert_memory(kind: str, content: str, embedding=None, source_session_id: str | None = None) -> str:
    memory_id = str(uuid.uuid4())
    now = _now()
    conn = _connect()
    conn.execute(
        "INSERT INTO memories (id, kind, content, source_session_id, created_at, updated_at, embedding)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            memory_id,
            kind,
            content,
            source_session_id,
            now,
            now,
            pack(embedding) if embedding is not None else None,
        ),
    )
    conn.commit()
    conn.close()
    return memory_id


def update_memory(memory_id: str, content: str, embedding=None):
    conn = _connect()
    conn.execute(
        "UPDATE memories SET content = ?, embedding = ?, updated_at = ? WHERE id = ?",
        (content, pack(embedding) if embedding is not None else None, _now(), memory_id),
    )
    conn.commit()
    conn.close()


def list_memories(kind: str | None = None) -> list[dict]:
    conn = _connect()
    if kind:
        rows = conn.execute(
            "SELECT * FROM memories WHERE active = 1 AND kind = ? ORDER BY updated_at DESC", (kind,)
        ).fetchall()
    else:
        rows = conn.execute("SELECT * FROM memories WHERE active = 1 ORDER BY updated_at DESC").fetchall()
    conn.close()
    return [_row_to_dict(r) for r in rows]


def profile_contents() -> list[str]:
    conn = _connect()
    rows = conn.execute(
        "SELECT content FROM memories WHERE active = 1 AND kind = 'profile' ORDER BY created_at"
    ).fetchall()
    conn.close()
    return [r["content"] for r in rows]


def search(query_vec, kinds: tuple, top_k: int, min_sim: float, exclude_ids: tuple = ()) -> list[dict]:
    placeholders = ",".join("?" * len(kinds))
    conn = _connect()
    rows = conn.execute(
        f"SELECT * FROM memories WHERE active = 1 AND embedding IS NOT NULL AND kind IN ({placeholders})",
        kinds,
    ).fetchall()
    conn.close()
    rows = [r for r in rows if r["id"] not in exclude_ids]
    if not rows:
        return []
    query = np.asarray(query_vec, dtype=np.float32)
    norm = np.linalg.norm(query)
    if norm > 0:
        query = query / norm
    matrix = np.stack([unpack(r["embedding"]) for r in rows])
    sims = matrix @ query
    order = np.argsort(sims)[::-1][:top_k]
    results = []
    for i in order:
        if sims[i] < min_sim:
            break
        d = _row_to_dict(rows[i])
        d["similarity"] = float(sims[i])
        results.append(d)
    return results


def most_similar(kind: str, vec) -> dict | None:
    results = search(vec, (kind,), top_k=1, min_sim=-1.0)
    return results[0] if results else None


def mark_recalled(ids: list[str]):
    if not ids:
        return
    conn = _connect()
    conn.executemany(
        "UPDATE memories SET recall_count = recall_count + 1, last_recalled_at = ? WHERE id = ?",
        [(_now(), i) for i in ids],
    )
    conn.commit()
    conn.close()


def get_state(session_id: str) -> dict:
    conn = _connect()
    row = conn.execute("SELECT * FROM memory_state WHERE session_id = ?", (session_id,)).fetchone()
    conn.close()
    if row is None:
        return {
            "session_id": session_id,
            "extracted_upto": 0,
            "summarized_upto": 0,
            "episode_memory_id": None,
        }
    return dict(row)


def set_state(session_id: str, **fields):
    state = get_state(session_id)
    state.update(fields)
    conn = _connect()
    conn.execute(
        "INSERT INTO memory_state (session_id, extracted_upto, summarized_upto, episode_memory_id)"
        " VALUES (?, ?, ?, ?)"
        " ON CONFLICT(session_id) DO UPDATE SET extracted_upto = ?, summarized_upto = ?, episode_memory_id = ?",
        (
            session_id,
            state["extracted_upto"],
            state["summarized_upto"],
            state["episode_memory_id"],
            state["extracted_upto"],
            state["summarized_upto"],
            state["episode_memory_id"],
        ),
    )
    conn.commit()
    conn.close()


def episode_for_session(session_id: str) -> dict | None:
    state = get_state(session_id)
    if not state["episode_memory_id"]:
        return None
    conn = _connect()
    row = conn.execute(
        "SELECT * FROM memories WHERE id = ? AND active = 1", (state["episode_memory_id"],)
    ).fetchone()
    conn.close()
    return _row_to_dict(row) if row else None


def session_messages(session_id: str) -> list[dict] | None:
    conn = _connect()
    row = conn.execute("SELECT messages FROM sessions WHERE id = ?", (session_id,)).fetchone()
    conn.close()
    if row is None:
        return None
    return json.loads(row["messages"])


def sessions_needing_backfill() -> list[str]:
    conn = _connect()
    rows = conn.execute(
        "SELECT s.id FROM sessions s LEFT JOIN memory_state m ON m.session_id = s.id"
        " WHERE m.session_id IS NULL AND s.messages != '[]'"
    ).fetchall()
    conn.close()
    return [r["id"] for r in rows]


class MemoryCreate(BaseModel):
    kind: str = "profile"
    content: str


class MemoryUpdate(BaseModel):
    content: str


async def _try_embed(text: str):
    try:
        return (await get_provider().embed([text]))[0]
    except Exception:
        return None


@router.get("/api/memories")
def list_memories_endpoint(kind: str | None = None):
    return {"memories": list_memories(kind), "embedding_ready": providers.embed_ok is not False}


@router.post("/api/memories")
async def create_memory(req: MemoryCreate):
    if req.kind not in KINDS:
        raise HTTPException(status_code=400, detail=f"kind must be one of {KINDS}")
    content = req.content.strip()
    if not content:
        raise HTTPException(status_code=400, detail="content is empty")
    embedding = await _try_embed(content)
    memory_id = insert_memory(req.kind, content, embedding=embedding)
    return {"id": memory_id, "embedding_ready": embedding is not None}


@router.put("/api/memories/{memory_id}")
async def edit_memory(memory_id: str, req: MemoryUpdate):
    content = req.content.strip()
    if not content:
        raise HTTPException(status_code=400, detail="content is empty")
    embedding = await _try_embed(content)
    update_memory(memory_id, content, embedding=embedding)
    return {"ok": True}


@router.delete("/api/memories/{memory_id}")
def delete_memory(memory_id: str):
    conn = _connect()
    conn.execute("UPDATE memories SET active = 0, updated_at = ? WHERE id = ?", (_now(), memory_id))
    conn.commit()
    conn.close()
    return {"ok": True}
