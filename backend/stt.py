import asyncio
import threading
from typing import TYPE_CHECKING

import numpy as np
from fastapi import APIRouter

from backend import mic

if TYPE_CHECKING:
    from faster_whisper import WhisperModel

router = APIRouter()

SAMPLE_RATE = mic.SAMPLE_RATE

# Loaded on first transcription, not at import. Constructing this eagerly cost
# several seconds of startup for every user - including those who never touch
# voice input - and on a fresh machine it silently downloads ~500MB, which reads
# as a hang. CPU/int8 by policy: the GPU belongs to Ollama (see ADR-0004).
#
# The `faster_whisper` import is deferred for the same reason one step earlier:
# it drags ctranslate2 and onnxruntime in behind it, and `server.py` imports this
# module, so an eager import put ~100MB of inference stack in the import graph of
# anything that touches the app - including the test suite, which needs neither.
_model: "WhisperModel | None" = None
_model_lock = threading.Lock()


def _get_model() -> "WhisperModel":
    from faster_whisper import WhisperModel

    global _model
    with _model_lock:
        if _model is None:
            _model = WhisperModel("small.en", device="cpu", compute_type="int8", cpu_threads=4)
        return _model


_lock = threading.Lock()
_token: int | None = None
_frames: list = []


def _callback(chunk: np.ndarray) -> None:
    _frames.append(chunk)


@router.post("/api/stt/start")
def start_recording():
    global _token, _frames
    with _lock:
        if _token is not None:
            return {"ok": False, "error": "already recording"}
        _frames = []
        # Subscribing rather than opening a stream: the wake word listener may
        # already hold the device, and an input device is exclusive.
        _token = mic.subscribe(_callback)
    return {"ok": True}


def transcribe(audio: np.ndarray) -> str:
    """Blocking transcription. Callers on the event loop must use an executor."""
    segments, _ = _get_model().transcribe(audio, language="en")
    return "".join(seg.text for seg in segments).strip()


@router.post("/api/stt/stop")
async def stop_recording():
    global _token, _frames
    with _lock:
        if _token is None:
            return {"ok": False, "error": "not recording"}
        mic.unsubscribe(_token)
        _token = None
        frames = _frames
        _frames = []

    if not frames:
        return {"ok": True, "text": ""}

    audio = np.concatenate(frames).flatten()
    loop = asyncio.get_event_loop()
    text = await loop.run_in_executor(None, transcribe, audio)
    return {"ok": True, "text": text}
