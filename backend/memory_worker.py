import asyncio
import json

from backend import config, memory_store
from backend.providers import generation_state, get_provider

_loop: asyncio.AbstractEventLoop | None = None
_queue: asyncio.Queue | None = None

# Read by hardware_monitor and pushed over the stats WebSocket so the UI can toast.
saved_total = 0

EXTRACT_SCHEMA = {
    "type": "object",
    "properties": {
        "memories": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "kind": {"type": "string", "enum": ["profile", "fact", "none"]},
                    "content": {"type": "string"},
                },
                "required": ["kind", "content"],
            },
        }
    },
    "required": ["memories"],
}

EXTRACT_PROMPT = """You maintain long-term memory for a personal AI assistant. Read the conversation excerpt and extract only DURABLE facts worth remembering in future conversations: the user's identity, preferences, projects, decisions, and relationships.

Rules:
- Each memory is one short third-person sentence about the user, e.g. "The user prefers tabs over spaces."
- kind "profile" = core identity or lasting preference; kind "fact" = other durable information.
- Do NOT extract chit-chat, one-off questions, code contents, or anything already in the known facts below.
- If nothing is worth remembering, return {"memories": []}.

Example: for "hey, how are you? / I'm doing well..." return {"memories": []}.
Example: for "I'm Maya, I teach physics / Nice to meet you..." return {"memories": [{"kind": "profile", "content": "The user's name is Maya and they teach physics."}]}.

Already known about the user:
{known}"""

SUMMARY_PROMPT = (
    "Summarize this conversation in 3-5 plain sentences: what the user wanted, what was discussed, "
    "and any outcome. Write it as a memory the assistant can use later. No preamble, no markdown."
)


def enqueue(session_id: str):
    # Called from sync request handlers running in FastAPI's threadpool,
    # so hop onto the event loop thread-safely.
    if _loop is None or _queue is None:
        return
    _loop.call_soon_threadsafe(_queue.put_nowait, session_id)


def start():
    global _loop, _queue
    _loop = asyncio.get_running_loop()
    _queue = asyncio.Queue()
    _loop.create_task(_run(_queue))
    if config.cfg()["memory"]["backfill_existing_sessions"]:
        for sid in memory_store.sessions_needing_backfill():
            _queue.put_nowait(sid)


async def _run(queue: asyncio.Queue):
    # The queue is passed in rather than read from the module global, so it is
    # non-optional here - _run only ever exists after start() created it.
    while True:
        session_id = await queue.get()
        await asyncio.sleep(3)  # debounce: let rapid follow-up writes land first
        batch = {session_id}
        while not queue.empty():
            batch.add(queue.get_nowait())
        for sid in batch:
            try:
                await _process(sid)
            except Exception as exc:
                print(f"[memory] processing failed for session {sid}: {exc}")


async def _wait_idle():
    while generation_state.busy:
        await asyncio.sleep(1.0)


def _format_transcript(messages: list[dict]) -> str:
    lines = [f"{m.get('role', '?')}: {m.get('content', '')}" for m in messages]
    return "\n".join(lines)[:6000]


async def _try_embed(text: str):
    try:
        return (await get_provider().embed([text]))[0]
    except Exception:
        return None


async def _extract(session_id: str, new_messages: list[dict], conf: dict):
    global saved_total
    provider = get_provider()
    known = memory_store.profile_contents()
    known_block = "\n".join(f"- {k}" for k in known) if known else "- (nothing yet)"
    system = EXTRACT_PROMPT.replace("{known}", known_block)
    raw = await provider.complete(
        conf["models"]["utility"],
        [
            {"role": "system", "content": system},
            {"role": "user", "content": _format_transcript(new_messages)},
        ],
        json_schema=EXTRACT_SCHEMA,
        options={"num_ctx": conf["context"]["num_ctx"]},
    )
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return
    for item in data.get("memories", []):
        kind = item.get("kind")
        content = (item.get("content") or "").strip()
        if kind not in ("profile", "fact") or not content:
            continue
        embedding = await _try_embed(content)
        if embedding is not None:
            match = memory_store.most_similar(kind, embedding)
            if match and match["similarity"] >= conf["memory"]["dedupe_similarity"]:
                if match["content"].strip().lower() == content.lower():
                    continue
                memory_store.update_memory(match["id"], content, embedding=embedding)
                saved_total += 1
                continue
        memory_store.insert_memory(kind, content, embedding=embedding, source_session_id=session_id)
        saved_total += 1


async def _summarize(session_id: str, messages: list[dict], conf: dict):
    global saved_total
    provider = get_provider()
    summary = (
        await provider.complete(
            conf["models"]["utility"],
            [
                {"role": "system", "content": SUMMARY_PROMPT},
                {"role": "user", "content": _format_transcript(messages)},
            ],
            options={"num_ctx": conf["context"]["num_ctx"]},
        )
    ).strip()
    if not summary:
        return
    embedding = await _try_embed(summary)
    state = memory_store.get_state(session_id)
    episode_id = state["episode_memory_id"]
    if episode_id:
        memory_store.update_memory(episode_id, summary, embedding=embedding)
    else:
        episode_id = memory_store.insert_memory(
            "episode", summary, embedding=embedding, source_session_id=session_id
        )
    memory_store.set_state(session_id, summarized_upto=len(messages), episode_memory_id=episode_id)
    saved_total += 1


async def _process(session_id: str):
    conf = config.cfg()
    if not conf["memory"]["enabled"]:
        return
    messages = memory_store.session_messages(session_id)
    if messages is None:
        return
    state = memory_store.get_state(session_id)
    count = len(messages)
    if count < state["extracted_upto"]:
        # Session was cleared - start its counters over.
        memory_store.set_state(session_id, extracted_upto=0, summarized_upto=0)
        return

    new_messages = messages[state["extracted_upto"] :]
    roles = {m.get("role") for m in new_messages}
    if {"user", "assistant"} <= roles:
        await _wait_idle()
        await _extract(session_id, new_messages, conf)
        memory_store.set_state(session_id, extracted_upto=count)

    state = memory_store.get_state(session_id)
    if count - state["summarized_upto"] >= conf["memory"]["summary_min_new_messages"]:
        await _wait_idle()
        await _summarize(session_id, messages, conf)
