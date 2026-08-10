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

One real leak: `agent_loop.py` calls `stream_chat_raw`, which is on
`OllamaProvider` but **not** on the `LLMProvider` protocol, because it exposes
Ollama's chunk shape. A second provider will have to either implement that
method or force the tool loop to be rewritten against a normalized chunk type.
That is the actual cost of this decision, and it is worth naming honestly.

## Reversal condition

None — the next provider makes this decision pay off rather than reversing it.
The `stream_chat_raw` leak should be closed at that point by promoting a
normalized chunk type into the protocol.
