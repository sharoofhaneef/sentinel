# Architecture Decision Records

Short records of decisions that shaped Sentinel, kept so the reasoning survives
the moment it was obvious.

Each record states the decision, the forces behind it, and — where it matters —
what would make us reverse it. A decision without a reversal condition is
usually a preference in disguise.

| # | Decision | Status |
|---|---|---|
| [0001](0001-sqlite-numpy-over-vector-db.md) | SQLite + NumPy instead of a vector database | Accepted |
| [0002](0002-no-build-step-vanilla-js.md) | Vanilla JS with no build step | Accepted |
| [0003](0003-ollama-only-behind-a-provider-protocol.md) | Ollama-only behind an unused provider protocol | Accepted |
| [0004](0004-cpu-pinned-embeddings-and-stt.md) | Embeddings, STT, and TTS pinned to CPU | Accepted |
| [0005](0005-backend-side-microphone-capture.md) | Microphone captured in Python, not the browser | Accepted |
| [0006](0006-cpu-resident-router.md) | The routing model lives on the CPU, and routing fails upward | Accepted |
| [0007](0007-tray-on-its-own-message-pump.md) | The tray runs on its own WinForms message pump | Accepted |
| [0008](0008-always-on-wake-word.md) | Always-on wake word, off by default, transcribing nothing until it fires | Accepted |
| [0009](0009-allowlist-over-denylist-for-the-shell.md) | An allowlist guards the shell, and the policy does not parse PowerShell | Accepted |
