# ADR-0003: Ollama-only, behind a provider protocol that raises

**Status:** Accepted · **Date:** 2026-08-10

## Context

Sentinel is local-first, and that is the point of the project. But some tasks
genuinely exceed what a 7B model on 4 GB of VRAM can do, and the roadmap's
fourth pillar is a tiered brain that can escalate to a larger model — possibly a
cloud one.

The two obvious approaches are both wrong here. Building full multi-provider
support now means writing and maintaining code for a path nobody exercises.
Hard-coding Ollama calls throughout the codebase means that when escalation
arrives, it touches every module that talks to a model.

## Decision

Define an `LLMProvider` `Protocol` in `backend/providers.py` with the three
operations the app actually needs — `stream_chat`, `complete`, `embed` — and
implement exactly one provider. `get_provider()` dispatches on `config.provider`
and raises for anything else:

```python
raise NotImplementedError(f"Provider '{name}' is not configured yet - only 'ollama' is wired up")
```

Every caller goes through `get_provider()`. No module imports `OllamaProvider`
directly.

## Consequences

**Good.** The seam exists and is enforced by usage, so adding a provider is one
new class rather than a refactor. The `Protocol` documents the exact surface a
provider must satisfy. The error message is explicit that this is a
not-yet-configured path, not a bug.

**Bad.** A one-implementation abstraction is speculative generality until the
second implementation lands, and a reader can reasonably mistake it for
unfinished work. This ADR exists partly to answer that question.

## The leak, and how far it is closed

`agent_loop.py` needs more than streamed text — it needs `message.tool_calls`,
which means it calls `stream_chat_raw`. That method originally existed only on
`OllamaProvider`, not on the protocol, so the abstraction quietly did not cover
its most important consumer. Mypy flagged it, which is how it was caught.

`stream_chat_raw` is now **part of the protocol**, with its chunk contract
written down: `{"message": {"content": str, "tool_calls": [...]}, "done": bool}`.

That is honest but not free. The contract is still *Ollama's wire shape wearing a
protocol's clothes* — a second provider must translate its own stream into that
structure rather than into something neutral. The type checker is satisfied and
the requirement is now documented instead of implicit, but the coupling is real.

## Reversal condition

None — the next provider makes this decision pay off rather than reversing it.
When it arrives, replace the raw dict in `stream_chat_raw` with a typed chunk
class owned by this module, so providers translate into *our* shape rather than
Ollama's. Doing that speculatively now would be guessing at a second provider's
needs before one exists.
