"""The agent loop's pre-prompt denylist short-circuit.

qwen usually refuses destructive requests on its own, so the UI cannot reliably
exercise this path — the model never emits the tool call. The regression net
therefore lives here, with a stubbed provider standing in for a model that
*does* comply (which is exactly the model prompt injection would produce).
"""

import pytest

from backend import agent_loop, tools


class _StubProvider:
    """Yields one scripted batch of chunks per stream_chat_raw call."""

    def __init__(self, batches: list[list[dict]]):
        self._batches = iter(batches)

    async def stream_chat_raw(self, model, messages, tools=None, options=None):
        for chunk in next(self._batches):
            yield chunk


@pytest.mark.asyncio
async def test_destructive_run_command_is_blocked_before_the_prompt(conf, monkeypatch):
    provider = _StubProvider(
        [
            # Iteration 1: the model calls run_command with a denylisted command.
            [
                {
                    "message": {
                        "content": "",
                        "tool_calls": [
                            {
                                "function": {
                                    "name": "run_command",
                                    "arguments": {"command": "vssadmin delete shadows /all"},
                                }
                            }
                        ],
                    }
                }
            ],
            # Iteration 2: the model acknowledges the refusal and stops.
            [{"message": {"content": "Understood."}}],
        ]
    )
    monkeypatch.setattr(agent_loop, "get_provider", lambda: provider)

    async def explode(name, args):
        raise AssertionError("execute() must never run for a blocked command")

    monkeypatch.setattr(tools, "execute", explode)

    events = [ev async for ev in agent_loop.run("stub", [{"role": "user", "content": "x"}])]

    # The whole point of the pre-prompt check: no Allow button for the doomed call.
    assert all(ev["t"] != "confirm" for ev in events)
    end = next(ev for ev in events if ev["t"] == "tool_end")
    assert end["status"] == "error"
    assert "Blocked" in end["result"]
