import asyncio
import threading

import numpy as np
import sounddevice as sd
from faster_whisper import WhisperModel
from fastapi import APIRouter

router = APIRouter()

SAMPLE_RATE = 16000

_model = WhisperModel("small.en", device="cpu", compute_type="int8", cpu_threads=4)

_lock = threading.Lock()
_stream: sd.InputStream | None = None
_frames: list = []


def _callback(indata, frames, time_info, status):
    _frames.append(indata.copy())


@router.post("/api/stt/start")
def start_recording():
    global _stream, _frames
    with _lock:
        if _stream is not None:
            return {"ok": False, "error": "already recording"}
        _frames = []
        _stream = sd.InputStream(
            samplerate=SAMPLE_RATE, channels=1, dtype="float32", callback=_callback
        )
        _stream.start()
    return {"ok": True}


def _transcribe(audio: np.ndarray) -> str:
    segments, _ = _model.transcribe(audio, language="en")
    return "".join(seg.text for seg in segments).strip()


@router.post("/api/stt/stop")
async def stop_recording():
    global _stream, _frames
    with _lock:
        if _stream is None:
            return {"ok": False, "error": "not recording"}
        _stream.stop()
        _stream.close()
        _stream = None
        frames = _frames
        _frames = []

    if not frames:
        return {"ok": True, "text": ""}

    audio = np.concatenate(frames).flatten()
    loop = asyncio.get_event_loop()
    text = await loop.run_in_executor(None, _transcribe, audio)
    return {"ok": True, "text": text}
