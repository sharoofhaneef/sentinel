"""Auto routing: heuristics, fail-up, and the CPU pin.

Routing is the one place in the app where a wrong decision is invisible -- a turn
answered by the 1.5B reads like a worse 7B, not like a bug. So the rules that
must never regress are asserted directly: ambiguity goes to the router, anything
the router cannot answer cleanly goes to the 7B, and the router call itself never
touches the GPU.

No Ollama here; the provider is a stub in every test.
"""

import asyncio

import pytest

from backend import agent_loop, routing


class _StubRouter:
    """Stands in for the router model. Records every call it receives."""

    def __init__(self, reply: str = '{"route": "big"}', *, error=None, delay: float = 0.0):
        self._reply = reply
        self._error = error
        self._delay = delay
        self.calls: list[dict] = []

    async def complete(self, model, messages, json_schema=None, options=None):
        self.calls.append({"model": model, "messages": messages, "options": options})
        if self._delay:
            await asyncio.sleep(self._delay)
        if self._error is not None:
            raise self._error
        return self._reply


class _StubChat:
    """Records the tool definitions the agent loop passes down, if any."""

    def __init__(self):
        self.tools_seen: list[list[dict] | None] = []

    async def stream_chat(self, model, messages, options=None):
        # The tools-disabled branch: stream_chat takes no tools argument at all.
        self.tools_seen.append(None)
        yield "hello"

    async def stream_chat_raw(self, model, messages, tools=None, options=None):
        self.tools_seen.append(tools)
        yield {"message": {"content": "hello"}}


def enable_routing(conf: dict, timeout: float = 4) -> dict:
    conf["routing"]["enabled"] = True
    conf["routing"]["router_timeout_sec"] = timeout
    return conf


@pytest.mark.parametrize(
    "text,expected",
    [
        ("```python\nprint(1)\n```", "big"),
        ("see https://example.com/page", "big"),
        ("what does C:\\Users\\me\\notes.txt say", "big"),
        ("check ~/projects/ for me", "big"),
        ("run a command to list the processes", "big"),
        ("x" * 250, "big"),
        ("hi", "small"),
        ("thanks!", "small"),
        ("good morning", "small"),
        ("Do you think a smaller model would sound noticeably different?", None),
    ],
)
def test_heuristics_classify_the_obvious_and_admit_the_rest(text, expected):
    assert routing.decide_by_heuristics(text) == expected


@pytest.mark.asyncio
async def test_routing_disabled_resolves_to_the_chat_model_without_calling_anything(conf, monkeypatch):
    stub = _StubRouter()
    monkeypatch.setattr(routing, "get_provider", lambda: stub)

    model, tier = await routing.resolve("Do you think this is ambiguous enough?")

    assert (model, tier) == (conf["models"]["chat_default"], "big")
    # Opt-in means opt-in: a user who never pulled the router model pays nothing.
    assert stub.calls == []


@pytest.mark.asyncio
async def test_router_answer_of_small_selects_the_router_model(conf, monkeypatch):
    enable_routing(conf)
    stub = _StubRouter('{"route": "small"}')
    monkeypatch.setattr(routing, "get_provider", lambda: stub)

    model, tier = await routing.resolve("Do you think this is ambiguous enough?")

    assert (model, tier) == (conf["models"]["router"], "small")


@pytest.mark.asyncio
async def test_the_router_call_never_touches_the_gpu(conf, monkeypatch):
    # The 4 GB constraint, made testable: a router loaded onto the GPU would
    # evict the 7B and cost seconds of reload on the next message.
    enable_routing(conf)
    stub = _StubRouter('{"route": "small"}')
    monkeypatch.setattr(routing, "get_provider", lambda: stub)

    await routing.resolve("Do you think this is ambiguous enough?")

    assert stub.calls[0]["options"]["num_gpu"] == 0
    assert stub.calls[0]["model"] == conf["models"]["router"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "stub",
    [
        _StubRouter(error=RuntimeError("model 'qwen2.5:1.5b-instruct' not found")),
        _StubRouter("I think this one is pretty simple!"),
        _StubRouter('{"verdict": "small"}'),
        _StubRouter('{"route": "small"}', delay=0.5),
    ],
    ids=["provider raises", "not JSON", "wrong key", "slower than the timeout"],
)
async def test_every_router_failure_falls_up_to_the_big_model(conf, monkeypatch, stub):
    # Routing may cost latency. It may never cost answer quality, so there is no
    # failure mode that ends on the 1.5B.
    enable_routing(conf, timeout=0.05)
    monkeypatch.setattr(routing, "get_provider", lambda: stub)

    model, tier = await routing.resolve("Do you think this is ambiguous enough?")

    assert (model, tier) == (conf["models"]["chat_default"], "big")


@pytest.mark.asyncio
async def test_small_tier_runs_without_tool_definitions(conf, monkeypatch):
    stub = _StubChat()
    monkeypatch.setattr(agent_loop, "get_provider", lambda: stub)

    events = [
        ev async for ev in agent_loop.run("stub", [{"role": "user", "content": "hi"}], with_tools=False)
    ]

    assert events == [{"t": "text", "d": "hello"}]
    assert stub.tools_seen == [None]


@pytest.mark.asyncio
async def test_big_tier_still_gets_the_tool_definitions(conf, monkeypatch):
    # The contrast that proves the flag is what disarmed the loop above.
    stub = _StubChat()
    monkeypatch.setattr(agent_loop, "get_provider", lambda: stub)

    [ev async for ev in agent_loop.run("stub", [{"role": "user", "content": "hi"}])]

    assert stub.tools_seen[0]
