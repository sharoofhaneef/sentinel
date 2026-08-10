# ADR-0001: SQLite + NumPy instead of a vector database

**Status:** Accepted · **Date:** 2026-08-10

## Context

The memory system needs semantic retrieval over stored memories. The reflexive
answer is a vector database — Chroma, Qdrant, LanceDB, or `sqlite-vec`.

But the realistic scale of a *personal* agent's memory is small. After heavy
daily use for a year, a few thousand memories is a generous estimate. At 768
dimensions and float32, 10,000 memories is 30 MB — it fits in L3-adjacent
territory, let alone RAM.

The competing force is the deployment target: a single-user desktop app that
must start fast on a laptop, with a hard rule of no extra services and a strong
preference for no new dependencies.

## Decision

Store embeddings as L2-normalized float32 BLOBs in the existing SQLite
`memories` table. Search by loading the candidate rows and doing one NumPy
matrix multiply:

```python
sims = matrix @ query          # cosine, because both sides are pre-normalized
order = np.argsort(sims)[::-1][:top_k]
```

Normalizing at write time in `pack()` means cosine similarity degenerates to a
dot product, so there is no per-query normalization of the corpus at all.

## Consequences

**Good.** Zero new dependencies (NumPy was already required for audio). Zero new
processes. Memories are readable with any SQLite browser, which makes the whole
system debuggable by hand. Exact search, no approximate-index recall cliff. The
full-scan cost at realistic scale is well under a millisecond — the ~200 ms
embedding call dominates the query by two orders of magnitude.

**Bad.** It is O(n) per query and loads every candidate row's BLOB each time.
There is no index, so this does not scale to a shared or multi-user deployment.

## Reversal condition

If memory count exceeds ~50,000, or if the app ever becomes multi-tenant, move
to `sqlite-vec` — it keeps the single-file property while adding a real index.
The `search()` signature in `memory_store.py` is the only seam that would change.
