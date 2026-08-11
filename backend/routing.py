"""Auto model routing: pick the brain for a turn before the agent loop runs.

The router is a ~1.5B model pinned to the CPU with `num_gpu: 0`, the same
mechanism embeddings use. A second model on the GPU would evict the 7B and cost
seconds of reload on the user's next message - see ADR-0006 and ADR-0004.

No APIRouter here; this is pure logic that `server.py` calls.
"""

import asyncio
import json
import re

from backend import config
from backend.providers import get_provider

# The sentinel model name the frontend sends for the "Auto (routed)" option.
AUTO = "auto"

ROUTER_SCHEMA = {
    "type": "object",
    "properties": {"route": {"type": "string", "enum": ["small", "big"]}},
    "required": ["route"],
}

ROUTER_PROMPT = (
    'Classify the user\'s message: answer "big" if it needs careful reasoning, code, or any '
    'action on the user\'s machine or the web, and "small" if it is simple conversation such '
    "as a greeting, an acknowledgement, or small talk. "
    'Reply with JSON only, in the form {"route": "small"} or {"route": "big"}.'
)

# Shapes that always mean the 7B. Matching one skips the router call entirely.
BIG_SHAPES = re.compile(
    r"```"  # a code fence
    r"|https?://|www\."  # a link
    r"|[A-Za-z]:[\\/]"  # C:\Users - a Windows path
    r"|(?:^|\s)[~/][\w.\-]*/",  # ~/notes/ or /etc/ - a Unix path
)

# Tool intent. The small tier answers with tools disabled, so any hint of an
# action goes big: a false "big" costs a few seconds, a false "small" costs the
# action entirely. That asymmetry is why this list is generous and the small
# list below is not. Grouped by hand - the formatter would give one word a line.
TOOL_WORDS = frozenset(
    [
        # filesystem
        "file", "files", "folder", "directory", "path", "disk", "drive", "read", "write",
        "save", "create", "delete", "remove", "download", "screenshot",
        # web
        "search", "find", "google", "web", "website", "url",
        # actions on the machine
        "open", "launch", "start", "run", "execute", "command", "powershell", "script",
        # reminders
        "remind", "reminder", "schedule",
    ]
)  # fmt: skip

BIG_MAX_CHARS = 200

# Bare social turns, and only those. Anything not obviously trivial stays
# ambiguous and pays for a router call rather than risking a thin answer.
SMALL_PATTERNS = re.compile(
    r"^(hi|hello|hey|yo|thanks|thank you|ty|ok|okay|k|cool|nice|great|got it|sure|"
    r"bye|goodbye|see you|good (morning|afternoon|evening|night)|"
    r"how are you|what's up|sup|lol|haha|yes|yeah|yep|no|nope)\b",
    re.IGNORECASE,
)

SMALL_MAX_CHARS = 40


def decide_by_heuristics(text: str) -> str | None:
    """Classify without a model call. "big", "small", or None when it is ambiguous."""
    stripped = text.strip()
    if len(stripped) > BIG_MAX_CHARS or BIG_SHAPES.search(stripped):
        return "big"
    # Whole words only, so "looks" does not trip the "look" entry.
    if set(re.findall(r"[a-z]+", stripped.lower())) & TOOL_WORDS:
        return "big"
    if len(stripped) <= SMALL_MAX_CHARS and SMALL_PATTERNS.match(stripped):
        return "small"
    return None


async def _ask_router(user_text: str, conf: dict) -> str:
    """Ask the CPU-resident router, failing up to "big" on anything unexpected.

    Every failure mode - the model not being pulled, a slow CPU, malformed JSON -
    lands on the 7B. Routing is allowed to cost latency; it is never allowed to
    cost answer quality.

    `provider.complete` does not touch `generation_state.busy`, and it must stay
    that way: this call runs on the CPU, so gating the memory worker's
    wait-for-idle-GPU on it would stall extraction for no reason.
    """
    try:
        raw = await asyncio.wait_for(
            get_provider().complete(
                conf["models"]["router"],
                [
                    {"role": "system", "content": ROUTER_PROMPT},
                    {"role": "user", "content": user_text},
                ],
                json_schema=ROUTER_SCHEMA,
                # num_gpu 0 keeps the router in system RAM so it can never evict
                # the chat model from 4 GB of VRAM. num_predict 8 is plenty for
                # the one-key JSON object the schema constrains it to.
                options={"num_gpu": 0, "num_predict": 8},
            ),
            timeout=conf["routing"]["router_timeout_sec"],
        )
        route = json.loads(raw)["route"]
    except Exception:
        return "big"
    return "small" if route == "small" else "big"


async def resolve(user_text: str) -> tuple[str, str]:
    """Resolve "Auto" to a concrete (model, tier) for this turn."""
    conf = config.cfg()
    if not conf["routing"]["enabled"]:
        return conf["models"]["chat_default"], "big"

    tier = decide_by_heuristics(user_text)
    if tier is None:
        tier = await _ask_router(user_text, conf)
    if tier == "small":
        return conf["models"]["router"], "small"
    return conf["models"]["chat_default"], "big"
