# ADR-0006: The routing model lives on the CPU, and routing fails upward

**Status:** Accepted · **Date:** 2026-08-11

## Context

Pillar 4 is a tiered brain: cheap turns should not cost a 7B generation. The
obvious shape — a small model that decides, and a big model that thinks — runs
straight into the constraint that shapes this whole project.

On 4 GB of VRAM, `qwen2.5-coder:7b` at Q4 already spills roughly 60/40 to the
CPU. There is no headroom for a second model on the GPU. Loading one would make
Ollama evict the 7B and reload it on the next turn: several seconds of thrash,
charged to whichever message happens to come next. A router that saves ten
seconds on trivial turns and costs five on every other one is not a win.

The second problem is trust. A router is a classifier standing between the user
and the model they expect, and its mistakes are invisible — a turn wrongly sent
to a 1.5B does not fail, it just answers worse.

## Decision

**The router runs on the CPU**, via `options: {"num_gpu": 0}` on the completion
call (`backend/routing.py`). This is the identical mechanism ADR-0004 already
uses for embeddings, so it is precedent rather than a new idea. Cost is ~1 GB of
system RAM while resident and zero VRAM. The GPU stays exclusively the 7B's.

Three rules bound the blast radius:

- **Fail up, never down.** Any router timeout, HTTP error, missing model, or
  unparseable answer routes the turn to `models.chat_default`. There is no
  failure mode that ends on the small model. Routing is allowed to cost
  latency; it is never allowed to cost quality.
- **Heuristics before the model.** Code fences, links, path shapes, long
  messages, and any tool-intent word skip the router call and go big directly.
  Only the ambiguous middle pays for a classification.
- **Opt-in.** `routing.enabled` defaults to `false`, and "Auto" then resolves to
  `chat_default`, so a user who has not pulled the router model never pays for a
  failing call.

The small tier answers with **tools disabled**: 1.5B tool-calling is unreliable,
and the heuristics already send anything tool-shaped to the 7B before the router
sees it.

**Cloud escalation stays unplugged.** ADR-0003's provider seam is still the only
cloud story, and the router's enum is deliberately `["small", "big"]` with no
third label. Adding one would put a "should this leave the machine" decision in
the hands of a 1.5B classifier, which is not a decision to automate in v1.

## Consequences

**Good.** Trivial turns answer in well under a second on CPU without touching
the GPU. The 7B is never evicted. `models.utility` can now be pointed at the
same resident router model, which takes memory extraction off the GPU entirely.
The `route` NDJSON event means the UI can say which brain answered, so the
tiering is visible rather than a silent downgrade.

**Bad.** The ambiguous middle pays a CPU classification (a few hundred
milliseconds to ~2 s) *before* generation starts, and that latency is pure
overhead when the answer was going to be `big` anyway. Keeping a second model
resident costs RAM, so `keep_alive` must never be `-1`. Heuristic word lists are
a maintenance surface that will drift as the tool set grows.

## Reversal condition

On a card with 12 GB or more, drop `num_gpu: 0` and let the router share the
GPU — the eviction problem is what puts it on the CPU, not any preference for
CPU inference. If the small tier's answers draw complaints, set
`routing.enabled` to `false`: the whole feature is behind that flag, and the
router model remains useful as `models.utility`.
