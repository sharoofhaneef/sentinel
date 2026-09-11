"""`/api/chat`'s wiring: what gets routed, what gets told, what gets retried.

`test_routing.py` covers `routing.resolve` and the agent loop's tools flag in
isolation. This file covers the seam between them -- the ~40 lines of `server.py`
that decide whether to route at all, announce the decision to the frontend, and
fail up when the small tier dies mid-answer. Every one of those had been verified
by hand against a live demo server and by nothing else, because `server.py` used
to create its tables at import: reaching the module from a test meant writing to
the user's real `sentinel.db`. The schema now goes up in the lifespan, so the app
can be imported and driven against a `tmp_path` instead.

No Ollama here. `agent_loop.run` and `routing.resolve` are both stubbed; what is
under test is which of them gets called, with what, and in what order.
"""

import json
import sqlite3

import pytest
from fastapi.testclient import TestClient

from backend import config, routing, server

BIG = config.DEFAULTS["models"]["chat_default"]
SMALL = config.DEFAULTS["models"]["router"]


class _StubLoop:
    """Stands in for `agent_loop.run`, one scripted behaviour per call.

    A behaviour is a list of events to yield; an `Exception` in the list is
    raised at that point instead, which is how "streamed some text and then
    died" is expressed -- the distinction the fail-up branch turns on.
    """

    def __init__(self, *behaviours: list):
        self._behaviours = list(behaviours)
        self.calls: list[tuple[str, bool]] = []

    def __call__(self, model, messages, options=None, with_tools=True, session_id=None):
        self.calls.append((model, with_tools))
        # Last behaviour repeats, so the common "every call succeeds" case needs
        # only one entry regardless of how many calls the test provokes.
        behaviour = self._behaviours[min(len(self.calls) - 1, len(self._behaviours) - 1)]

        async def events():
            for item in behaviour:
                if isinstance(item, Exception):
                    raise item
                yield item

        return events()


def _text(chunk: str) -> dict:
    return {"t": "text", "d": chunk}


@pytest.fixture
def client(conf, tmp_path, monkeypatch):
    """The real app over a throwaway database, with the background workers off.

    The lifespan's three `init_db()` calls are deliberately left running -- that
    they land in `tmp_path` rather than `data/sentinel.db` is half of what this
    file exists to prove. Everything else the lifespan starts is stubbed: each
    opens a loop or a device that outlives the test, and the suite's promise is
    that it needs no GPU, no network, and no audio hardware.
    """
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "sentinel.db")
    monkeypatch.setattr(server.memory_worker, "start", lambda: None)
    monkeypatch.setattr(server.heartbeat, "start", lambda: None)
    monkeypatch.setattr(server.wake_word, "start", lambda: False)
    monkeypatch.setattr(server.tts, "warm_up", lambda: None)

    async def assemble(session_id, client_messages):
        # context.assemble is exercised in test_context.py; here it would only
        # drag the embedding provider into a test about routing.
        return list(client_messages), 0

    monkeypatch.setattr(server.context, "assemble", assemble)

    with TestClient(server.app) as test_client:
        yield test_client


def post(client, model: str, text: str = "hi") -> list[dict]:
    """POST a turn and parse the NDJSON stream into a list of events."""
    resp = client.post("/api/chat", json={"model": model, "messages": [{"role": "user", "content": text}]})
    resp.raise_for_status()
    return [json.loads(line) for line in resp.text.splitlines() if line]


def stub_resolve(monkeypatch, model: str, tier: str):
    async def resolve(user_text):
        return model, tier

    monkeypatch.setattr(server.routing, "resolve", resolve)


def test_the_lifespan_creates_the_schema_where_config_points(client, tmp_path):
    # The bug this file was written after: importing server.py was enough to
    # create tables, so the path could never be redirected in time.
    conn = sqlite3.connect(tmp_path / "sentinel.db")
    tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    conn.close()

    assert {"sessions", "memories", "memory_state", "reminders", "app_state"} <= tables


def test_auto_announces_the_route_and_disarms_tools_on_the_small_tier(client, monkeypatch):
    stub_resolve(monkeypatch, SMALL, "small")
    loop = _StubLoop([_text("hello")])
    monkeypatch.setattr(server.agent_loop, "run", loop)

    events = post(client, routing.AUTO)

    # The route event comes first: the badge above the reply must be able to say
    # which brain answered before any of the answer arrives.
    assert events[0] == {"t": "route", "model": SMALL, "tier": "small"}
    assert loop.calls == [(SMALL, False)]


def test_auto_resolving_to_big_keeps_the_tools(client, monkeypatch):
    stub_resolve(monkeypatch, BIG, "big")
    loop = _StubLoop([_text("hello")])
    monkeypatch.setattr(server.agent_loop, "run", loop)

    events = post(client, routing.AUTO)

    assert events[0] == {"t": "route", "model": BIG, "tier": "big"}
    assert loop.calls == [(BIG, True)]


def test_an_explicitly_picked_model_is_never_routed(client, monkeypatch):
    async def never(user_text):
        raise AssertionError("resolve() was called for an explicit model pick")

    monkeypatch.setattr(server.routing, "resolve", never)
    loop = _StubLoop([_text("hello")])
    monkeypatch.setattr(server.agent_loop, "run", loop)

    events = post(client, "some-model-the-user-chose")

    # No route event at all: there is nothing to announce when the user chose.
    assert [e["t"] for e in events] == ["text"]
    assert loop.calls == [("some-model-the-user-chose", True)]


def test_a_small_tier_failure_before_any_text_falls_up_inside_the_same_response(client, monkeypatch):
    # The live-test bug: heuristics route "hi" to the small tier without ever
    # calling the router model, so a model nobody pulled surfaces here -- as a
    # dead stream -- rather than at routing time.
    stub_resolve(monkeypatch, SMALL, "small")
    loop = _StubLoop(
        [RuntimeError("model 'qwen2.5:1.5b-instruct' not found")],
        [_text("hello")],
    )
    monkeypatch.setattr(server.agent_loop, "run", loop)

    events = post(client, routing.AUTO)

    assert events == [
        {"t": "route", "model": SMALL, "tier": "small"},
        {"t": "route", "model": BIG, "tier": "big"},
        _text("hello"),
    ]
    # And the retry gets its tools back -- it is a full big-tier turn.
    assert loop.calls == [(SMALL, False), (BIG, True)]


def test_a_small_tier_failure_after_text_is_not_retried(client, monkeypatch):
    # Retrying here would splice two half-answers into one bubble, which reads
    # as the model contradicting itself rather than as the error it is.
    stub_resolve(monkeypatch, SMALL, "small")
    loop = _StubLoop([_text("half an ans"), RuntimeError("connection reset")])
    monkeypatch.setattr(server.agent_loop, "run", loop)

    with pytest.raises(RuntimeError):
        post(client, routing.AUTO)

    assert loop.calls == [(SMALL, False)]


def test_a_big_tier_failure_is_not_retried(client, monkeypatch):
    # Nothing to fail up to. A retry would just double the wait before the error.
    stub_resolve(monkeypatch, BIG, "big")
    loop = _StubLoop([RuntimeError("ollama is not running")])
    monkeypatch.setattr(server.agent_loop, "run", loop)

    with pytest.raises(RuntimeError):
        post(client, routing.AUTO)

    assert loop.calls == [(BIG, True)]


def test_the_recall_count_is_reported_in_a_header(client, monkeypatch):
    async def assemble(session_id, client_messages):
        return list(client_messages), 3

    monkeypatch.setattr(server.context, "assemble", assemble)
    monkeypatch.setattr(server.agent_loop, "run", _StubLoop([_text("hello")]))

    resp = client.post("/api/chat", json={"model": BIG, "messages": [{"role": "user", "content": "hi"}]})

    # The frontend reads this to show "recalled 3 memories" under the reply.
    assert resp.headers["X-Recalled"] == "3"


def test_the_routed_model_is_what_the_agent_loop_is_told_to_run(client, monkeypatch):
    # Guards the one substitution that would be invisible in the UI: announcing
    # the small tier in the route event while actually running the 7B.
    stub_resolve(monkeypatch, SMALL, "small")
    loop = _StubLoop([_text("hello")])
    monkeypatch.setattr(server.agent_loop, "run", loop)

    events = post(client, routing.AUTO)

    assert events[0]["model"] == loop.calls[0][0]
