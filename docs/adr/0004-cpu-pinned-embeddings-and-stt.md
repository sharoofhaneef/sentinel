# ADR-0004: Embeddings, STT, and TTS are pinned to the CPU

**Status:** Accepted · **Date:** 2026-07-13

## Context

The target machine is an RTX 3050 Laptop with **4 GB of VRAM**. `qwen2.5-coder:7b`
at Q4 does not fit; Ollama already splits it roughly 60/40 between CPU and GPU.
Every megabyte of VRAM claimed by something else pushes more transformer layers
onto the CPU and slows generation for the whole session.

Four workloads compete for that 4 GB: the chat model, `nomic-embed-text` (~274 MB),
faster-whisper `small.en` (~500 MB), and Piper.

The failure mode is not out-of-memory — it is worse. Ollama evicts and reloads
models to satisfy demand, so an embedding call between two chat turns can force
a multi-second reload of a 4.7 GB model. The cost lands on the user's *next*
message, far from the cause.

## Decision

The dedicated GPU is reserved exclusively for LLM inference. Everything else
runs on the CPU:

- Embeddings request `"options": {"num_gpu": 0}` on every `/api/embed` call
  (`providers.py:94-97`), forcing Ollama to keep the model in system RAM.
- faster-whisper loads with `device="cpu"`, `compute_type="int8"`, `cpu_threads=4`.
- Piper is a CPU subprocess.
- The utility model for extraction and summarization is set to **the same model
  as chat**, so those passes reuse resident weights instead of swapping.
- The background memory worker waits on `generation_state.busy` and only runs
  when the GPU is idle.

## Consequences

**Good.** The chat model stays resident for the whole session. Embedding costs
~200 ms on CPU, which is invisible inside a request that is already waiting on
token generation. Extraction never competes with a reply the user is reading.

**Bad.** Whisper transcription is noticeably slower than it would be on GPU
(seconds, not milliseconds, for a long utterance). Backfilling memory across
many existing sessions is slow because every embed is a CPU call. The
`num_gpu: 0` option is Ollama-specific and would not transfer to another
provider without translation.

## Reversal condition

On a card with 12 GB or more, drop `num_gpu: 0`, move Whisper to
`device="cuda"`, and split `models.utility` off to a dedicated small model.
These are all config-level changes except the Whisper device, which is one line
in `backend/stt.py`.
