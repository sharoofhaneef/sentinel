# ADR-0008: Always-on wake word, off by default, transcribing nothing until it fires

**Status:** Accepted · **Date:** 2026-08-11

## Context

The last deferral from pillar 3. A proactive agent that has to be clicked to be
spoken to is only half awake, and with the tray keeping Sentinel alive behind a
closed window, voice is the natural way back in.

Every option here holds a microphone open indefinitely. That is a meaningfully
different thing to ship than a push-to-talk button, and the design has to answer
for it rather than treat it as an implementation detail.

Three approaches were considered:

1. **Transcribe continuously and match a phrase.** Whisper on every utterance in
   the room. Flexible — any wake phrase, including "Hey Sentinel" — but it means
   a running transcript of every conversation near the machine. Local, but a bad
   thing to build.
2. **Silero VAD to gate, then Whisper on each speech segment.** Cheaper, and
   still gives an arbitrary phrase. But it still transcribes everything anyone
   says nearby; the VAD only decides *when*, not *whether*.
3. **A purpose-built wake word detector.** Fixed phrase, but nothing is ever
   transcribed until the phrase is heard.

## Decision

**openWakeWord's ONNX models, run directly.** The chain is
`audio → melspectrogram → speech embedding → per-phrase classifier`.

Not a new dependency: `onnxruntime` is already installed for faster-whisper's
VAD, so the cost is three model files (~3.7 MB) fetched and SHA-pinned by
`scripts/fetch_assets.py`, alongside the Piper voice. The `openwakeword` package
itself is not installed — it would pull scipy for what is ~90 lines of buffering
around three `InferenceSession.run` calls.

Only the last stage knows the phrase. The mel and embedding stages are shared by
every wake word, which is why `wake_word.model` is a config key: changing the
phrase later is a different ~1 MB file at identical runtime cost. The
classifier's input tensor name differs between models (`x.1` in hey_jarvis,
`onnx::Flatten_0` in alexa), so it is read from the session rather than assumed.

**Nothing is transcribed until the phrase fires.** This is the property the
whole design is arranged around, and it is what rules out options 1 and 2. Audio
flows through a detector that emits a single number and keeps a two-second
rolling buffer; Whisper is not loaded until the first wake.

**Off by default** (`wake_word.enabled`). Consistent with `routing.enabled`, but
for a stronger reason: opening the microphone should be a decision the user
made, not a default they inherited.

Two numbers here are measured rather than chosen:

- **`threshold` is 0.8, not 0.5.** Across four spoken phrasings the true phrase
  scored 0.987–0.999, while the deliberate near-homophone "Hey Travis" scored
  0.604. The obvious 0.5 would have let that through. Test audio was synthesized
  with the project's own Piper, so the measurement needs no recording and can be
  repeated.
- **Cost is ~1.3 ms per 80 ms chunk, about 1.6% of one core**, with onnxruntime
  pinned to a single thread so a background listener cannot contend with
  generation.

**One owner for the microphone** (`backend/mic.py`). An input device is
exclusive, and push-to-talk and the wake listener both want it. The stream is
opened once and frames are fanned out; it closes when the last subscriber
leaves, so the app never holds the mic with no feature using it.

**Endpointing is RMS over consumed audio, not a fourth model and not wall-clock
time.** The threshold only has to separate speech from room tone. Counting audio
rather than wall time is what the durations actually mean, and it is the only
version that survives `time.monotonic()`'s ~15.6 ms resolution on Windows — a
unit test caught exactly that.

## Consequences

**Good.** Sentinel can be addressed from across the room with the window shut.
Idle cost is a rounding error, the GPU is untouched, and the privacy story is
defensible in one sentence: it listens for one sound and understands nothing
else. Swapping the phrase is a config edit.

**Bad.** The phrase is limited to the pretrained set unless someone trains a
classifier, so the agent whose name is a config placeholder answers to "Hey
Jarvis" out of the box — an odd seam in a project about a personal identity. A
near-homophone at 0.60 shows the margin is real but not infinite. The
microphone being open is a real cost to some users regardless of what is done
with the audio, which is why it is opt-in and says so in the README.

## Reversal condition

If a custom "Hey Sentinel" classifier gets trained, nothing here changes but the
config default — that is the design working, not a revision to it. If the fixed
phrase proves unacceptable before then, option 2 (VAD-gated transcription) is
the fallback, and it should be adopted only with the continuous-transcription
tradeoff stated plainly in the README rather than buried here.
