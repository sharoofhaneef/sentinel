from datetime import datetime

from backend import config, memory_store
from backend.providers import get_provider


def _est_tokens(text: str) -> int:
    return len(text) // 4


def _build_query(history: list[dict]) -> str:
    # Last user message plus the one before it, so recall keys off recent intent.
    user_msgs = [m["content"] for m in history if m.get("role") == "user"]
    return "\n".join(user_msgs[-2:])[:1000]


async def _recall(session_id: str | None, history: list[dict], conf: dict) -> list[dict]:
    query = _build_query(history)
    if not query:
        return []
    vec = (await get_provider().embed([query]))[0]
    exclude: tuple[str, ...] = ()
    if session_id:
        state = memory_store.get_state(session_id)
        if state["episode_memory_id"]:
            exclude = (state["episode_memory_id"],)
    results = memory_store.search(
        vec,
        kinds=("fact", "episode"),
        top_k=conf["memory"]["recall_top_k"],
        min_sim=conf["memory"]["recall_min_similarity"],
        exclude_ids=exclude,
    )
    memory_store.mark_recalled([r["id"] for r in results])
    return results


async def assemble(session_id: str | None, client_messages: list[dict]) -> tuple[list[dict], int]:
    conf = config.cfg()
    # The server owns the system prompt - drop anything the client sent.
    history = [m for m in client_messages if m.get("role") != "system"]

    recalled: list[dict] = []
    if conf["memory"]["enabled"]:
        try:
            recalled = await _recall(session_id, history, conf)
        except Exception:
            recalled = []

    parts = [
        conf["persona"].replace("{agent_name}", conf["agent_name"])
        + f" Right now it is {datetime.now().strftime('%A, %Y-%m-%d %H:%M')} (local time)."
    ]
    if conf["tools"]["enabled"]:
        parts.append(
            "You have tools to read files, search the user's computer, search the web, save memories, "
            "write files, open things, and run commands on their Windows machine. Use them whenever they "
            "help instead of guessing; actions that change anything will ask the user to confirm first."
        )
    profile = memory_store.profile_contents()
    if profile:
        parts.append("## What you know about the user\n" + "\n".join(f"- {p}" for p in profile))
    if recalled:
        parts.append(
            "## Relevant memories from past conversations\n"
            + "\n".join(f"- [{r['kind']}, {r['created_at'][:10]}] {r['content']}" for r in recalled)
        )
    system = "\n\n".join(parts)

    budget = conf["context"]["input_budget_tokens"] - _est_tokens(system)
    keep_min = conf["context"]["min_recent_messages"]
    kept: list[dict] = []
    used = 0
    for m in reversed(history):
        tokens = _est_tokens(m.get("content", ""))
        if len(kept) >= keep_min and used + tokens > budget:
            break
        kept.append(m)
        used += tokens
    kept.reverse()

    if len(kept) < len(history) and session_id:
        episode = memory_store.episode_for_session(session_id)
        if episode:
            system += "\n\n## Earlier in this conversation (summarized)\n" + episode["content"]

    return [{"role": "system", "content": system}] + kept, len(recalled)
