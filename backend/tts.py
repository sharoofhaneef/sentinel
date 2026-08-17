import asyncio
import io
import subprocess
import threading
import time
import wave
from pathlib import Path

import numpy as np
import sounddevice as sd
from fastapi import APIRouter
from pydantic import BaseModel

BASE_DIR = Path(__file__).resolve().parent.parent
PIPER_BIN = BASE_DIR / "backend" / "bin" / "piper" / "piper.exe"
VOICE_MODEL = BASE_DIR / "data" / "models" / "piper" / "en_US-lessac-medium.onnx"

router = APIRouter()

# A single output stream is kept open for the whole app session, opened at the
# device's OWN native sample rate. Piper synthesizes at 22050 Hz; we resample to the
# device rate in Python (below) rather than trusting the audio backend to do it -
# on this machine's MME backend that resampling was not happening, so 22050 samples
# were pushed through a 44100 device ~2x too fast, producing a fast/screechy sound
# on every output device. Idle frames get an inaudible noise floor so Bluetooth
# outputs don't drop the codec to standby between sentences.
_lock = threading.Lock()
_buffer = np.zeros(0, dtype="int16")
_stream = None
_device_rate = 0
KEEPALIVE_AMP = 16


def _callback(outdata, frames, time_info, status):
    global _buffer
    with _lock:
        n = min(frames, len(_buffer))
        if n > 0:
            outdata[:n, 0] = _buffer[:n]
            _buffer = _buffer[n:]
        if n < frames:
            outdata[n:, 0] = np.random.randint(
                -KEEPALIVE_AMP, KEEPALIVE_AMP + 1, size=frames - n, dtype="int16"
            )


def _query_device_rate() -> int:
    try:
        return int(round(sd.query_devices(kind="output")["default_samplerate"]))
    except Exception:
        return 48000


def _ensure_stream() -> int:
    global _stream, _device_rate
    if _stream is not None:
        return _device_rate
    rate = _query_device_rate()
    _stream = sd.OutputStream(samplerate=rate, channels=1, dtype="int16", callback=_callback)
    _stream.start()
    _device_rate = rate
    return rate


def _resample(samples: np.ndarray, src_rate: int, dst_rate: int) -> np.ndarray:
    if src_rate == dst_rate or len(samples) == 0:
        return samples.astype("int16")
    n_dst = int(round(len(samples) * dst_rate / src_rate))
    src_positions = np.arange(n_dst) * (src_rate / dst_rate)
    resampled = np.interp(src_positions, np.arange(len(samples)), samples.astype(np.float64))
    return np.clip(np.round(resampled), -32768, 32767).astype("int16")


def synthesize(text: str) -> tuple[np.ndarray, int]:
    result = subprocess.run(
        [str(PIPER_BIN), "--model", str(VOICE_MODEL), "--output_file", "-"],
        input=text.encode("utf-8"),
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        check=True,
    )
    with wave.open(io.BytesIO(result.stdout), "rb") as wav:
        rate = wav.getframerate()
        pcm = wav.readframes(wav.getnframes())
    return np.frombuffer(pcm, dtype="<i2"), rate


def synthesize_and_play(text: str) -> None:
    samples, src_rate = synthesize(text)
    global _buffer
    try:
        device_rate = _ensure_stream()
    except Exception as err:
        print(f"[tts] could not open output stream: {err}")
        return
    playable = _resample(samples, src_rate, device_rate)
    with _lock:
        _buffer = np.concatenate([_buffer, playable])
        backlog = len(_buffer)
    # Block until this utterance has drained, so the response (and the avatar's
    # "talking" window on the client) lasts exactly the playback time.
    time.sleep(backlog / device_rate + 0.15)


def warm_up() -> None:
    """Open the output stream at startup, so the device connects/warms while the
    user is still typing their first message.

    Called from the server lifespan rather than run at import. At module scope it
    meant that importing this module - or anything that reaches it, which now
    includes `server.py` and therefore the test suite - opened the speakers and
    started a PortAudio callback thread. Failure is still only logged: no output
    device is a reason to lose the voice, not a reason to lose the app.
    """
    try:
        _ensure_stream()
    except Exception as err:
        print(f"[tts] deferred stream init: {err}")


class SynthesizeRequest(BaseModel):
    text: str


@router.post("/api/tts")
async def tts(req: SynthesizeRequest):
    loop = asyncio.get_event_loop()
    await loop.run_in_executor(None, synthesize_and_play, req.text)
    return {"ok": True}


@router.get("/api/tts/device")
def tts_device():
    return {"device_rate": _device_rate, "stream_open": _stream is not None}
