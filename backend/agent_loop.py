import json
import re
import uuid

from backend import config, tools
from backend.providers import generation_state, get_provider

# Small qwen models sometimes emit the tool-call JSON as plain text, without the
# template's <tool_call> tags, so Ollama can't parse it into message.tool_calls.
# We hold the first chars of a reply back; if it looks like bare tool JSON we
# buffer the whole reply and convert it ourselves, otherwise we stream normally.
HOLD_LIMIT = 40


def _tool_probe(probe: str) -> bool:
    if probe.startswith("<tool_call"):
        return True
    if probe.startswith("```"):
        probe = probe.split("\n", 1)[1].lstrip() if "\n" in probe else ""
    return probe.startswith("{") and '"name"' in probe


def _parse_text_tool_call(text: str) -> dict | None:
    s = text.strip()
    s = re.sub(r"^<tool_call>\s*|\s*</tool_call>$", "", s)
    if s.startswith("```"):
        s = re.sub(r"^```[a-zA-Z]*\s*|\s*```$", "", s)
    try:
        obj = json.loads(s)
    except json.JSONDecodeError:
        return None
    if not isinstance(obj, dict):
        return None
    name = obj.get("name")
    if name not in tools.REGISTRY:
        return None
    args = obj.get("arguments") or obj.get("parameters") or {}
    if not isinstance(args, dict):
        return None
    return {"function": {"name": name, "arguments": args}}


async def run(
    model: str,
    messages: list[dict],
    options: dict | None = None,
    with_tools: bool = True,
    session_id: str | None = None,
):
    """Drive the model with tools, yielding NDJSON-able events:
    {"t":"text","d":...} {"t":"tool_start",...} {"t":"confirm",...} {"t":"tool_end",...}

    `with_tools=False` is the small routing tier: a 1.5B is not reliable at tool
    calling, and anything tool-shaped is routed to the 7B before it gets here.
    """
    conf = config.cfg()
    tconf = conf["tools"]
    provider = get_provider()

    if not (tconf["enabled"] and with_tools):
        async for text in provider.stream_chat(model, messages, options):
            yield {"t": "text", "d": text}
        return

    msgs = list(messages)
    generation_state.busy = True
    generation_state.last_model = model
    try:
        for iteration in range(tconf["max_iterations"]):
            emitted: list[str] = []
            tool_calls: list[dict] = []
            held = ""
            mode = "undecided"  # -> "stream" (pass through) or "buffer" (likely bare tool JSON)
            try:
                async for chunk in provider.stream_chat_raw(
                    model, msgs, tools=tools.DEFINITIONS, options=options
                ):
                    message = chunk.get("message", {})
                    content = message.get("content", "")
                    if content:
                        if mode == "stream":
                            emitted.append(content)
                            yield {"t": "text", "d": content}
                        else:
                            held += content
                            if mode == "undecided":
                                probe = held.lstrip()
                                if probe and probe[0] not in "{<`":
                                    mode = "stream"
                                elif len(held) >= HOLD_LIMIT:
                                    mode = "buffer" if _tool_probe(probe) else "stream"
                                if mode == "stream" and held:
                                    emitted.append(held)
                                    yield {"t": "text", "d": held}
                                    held = ""
                    for tc in message.get("tool_calls") or []:
                        tool_calls.append(tc)
            except RuntimeError as exc:
                # Some local models (e.g. deepseek-coder-v2) have no tool template.
                if iteration == 0 and not emitted and not held and "tool" in str(exc).lower():
                    async for text in provider.stream_chat(model, msgs, options):
                        yield {"t": "text", "d": text}
                    return
                raise

            if held:
                converted = _parse_text_tool_call(held)
                if converted is not None:
                    tool_calls.append(converted)
                else:
                    emitted.append(held)
                    yield {"t": "text", "d": held}

            text_parts = emitted
            if not tool_calls:
                return

            msgs.append({"role": "assistant", "content": "".join(text_parts), "tool_calls": tool_calls})
            for tc in tool_calls:
                fn = tc.get("function", {})
                name = fn.get("name", "")
                args = fn.get("arguments") or {}
                if isinstance(args, str):
                    try:
                        args = json.loads(args)
                    except json.JSONDecodeError:
                        args = {}
                call_id = uuid.uuid4().hex[:8]
                yield {"t": "tool_start", "id": call_id, "name": name, "args": args}

                # Refused commands never reach the confirmation prompt - otherwise
                # the user would see an Allow button for something that can never
                # run (execute() only fires after approval). The decision is kept
                # so the card can show what the command actually resolved to.
                policy = None
                if name == "run_command":
                    decision = tools.evaluate_command(str(args.get("command", "")))
                    if not decision.allowed:
                        reason = decision.reason or "Blocked."
                        yield {"t": "tool_end", "id": call_id, "status": "error", "result": reason}
                        msgs.append({"role": "tool", "tool_name": name, "content": reason})
                        continue
                    policy = decision.to_event()

                # A standing grant for this conversation skips the prompt. Only the
                # read-only web tools can hold one - see tools.session_approvable.
                if name in tconf["confirm_required"] and not tools.is_granted(session_id, name):
                    confirm_id = tools.create_confirmation(name, session_id)
                    yield {
                        "t": "confirm",
                        "id": call_id,
                        "confirm_id": confirm_id,
                        "name": name,
                        "args": args,
                        "policy": policy,
                        "scopeable": tools.session_approvable(name),
                    }
                    approved = await tools.wait_confirmation(confirm_id)
                    if not approved:
                        yield {"t": "tool_end", "id": call_id, "status": "denied", "result": ""}
                        msgs.append(
                            {
                                "role": "tool",
                                "tool_name": name,
                                "content": "The user DENIED this action. Do not retry it; acknowledge and move on.",
                            }
                        )
                        continue

                result = await tools.execute(name, args)
                status = "error" if result.startswith("Error:") else "ok"
                yield {"t": "tool_end", "id": call_id, "status": status, "result": result[:400]}
                msgs.append({"role": "tool", "tool_name": name, "content": result})

        yield {"t": "text", "d": "\n\n(Stopped: hit the tool-call limit for a single reply.)"}
    finally:
        generation_state.busy = False
