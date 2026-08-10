# ADR-0005: Microphone captured in Python, not the browser

**Status:** Accepted · **Date:** 2026-07-13

## Context

Voice input needs audio from the microphone. The obvious path in a web UI is
`navigator.mediaDevices.getUserMedia()` plus `MediaRecorder`, POSTing the blob
to the backend for transcription. That was the original plan.

**The spike failed.** Calling `getUserMedia` inside the pywebview/WebView2 host
does not prompt, does not reject, and does not return — it **hangs the window**.
WebView2 embedded via pywebview has no permission-prompt UI wired up, so the
request blocks forever with no way for the user to grant it.

This is the kind of thing that is only discoverable by trying it, and it
invalidated the design rather than complicating it.

## Decision

Capture audio in the Python process using `sounddevice` (PortAudio). The
frontend never touches the microphone; it only calls control endpoints:

```
POST /api/stt/start   → begin recording into a buffer
POST /api/stt/stop    → stop, transcribe with faster-whisper, return text
```

The browser layer requests no media permissions at all.

## Consequences

**Good.** It works, which the alternative did not. No permission prompt exists
to fail. Raw PCM goes straight to faster-whisper with no WebM/Opus decode step,
and recording keeps working even if the webview is doing something else.

**Bad.** Recording state is server-side and global, so it is inherently
single-client — fine for a desktop app, wrong for anything shared. Device
selection is PortAudio's default rather than the browser's device picker, and
the user has no in-app way to choose an input device. Audio capture is now a
native dependency, which weakens portability.

TTS output followed the same path for symmetry, and hit an unrelated problem
worth recording: the Windows MME backend did **not** resample, so Piper's
22050 Hz output pushed through a 44100 Hz device played at ~2× speed. Playback
now opens the stream at the device's native rate and resamples in NumPy
(`backend/tts.py:65-71`).

## Reversal condition

If the app ever moves to a real browser (Tauri, Electron, or a hosted mode),
revisit `getUserMedia` — the constraint is specific to pywebview's WebView2
embedding, not to web audio.
