"""Single owner of the microphone.

An input device is exclusive, and two things now want it: push-to-talk capture
in `stt.py` and the always-on wake word listener. Before this module they would
each have opened their own `sd.InputStream`, and whichever asked second would
fail or silently get nothing.

So the stream is opened once here and frames are fanned out to subscribers. It
stays closed while nobody is listening, which matters: an open input stream is
a recording light on some machines, and the app should not hold the mic when no
feature is using it.

Frames arrive on PortAudio's callback thread. Subscribers must return fast and
must not raise - anything slow (ONNX inference, transcription) belongs on a
worker thread fed by a queue, not in the callback.
"""

import itertools
import threading
from collections.abc import Callable

import numpy as np
import sounddevice as sd

SAMPLE_RATE = 16000
# 80 ms. Chosen because it is exactly the wake word detector's step size, so it
# gets whole chunks with no re-buffering; STT does not care about block size.
BLOCK_SIZE = 1280

_lock = threading.Lock()
_stream: sd.InputStream | None = None
_subscribers: dict[int, Callable[[np.ndarray], None]] = {}
_tokens = itertools.count(1)


def _callback(indata, frames, time_info, status) -> None:
    # Copy once here rather than per subscriber: indata is reused by PortAudio
    # after this returns, so handing it out directly would alias.
    chunk = indata[:, 0].copy()
    for token, fn in list(_subscribers.items()):
        try:
            fn(chunk)
        except Exception as exc:
            # A raising subscriber must not take the stream down with it, and it
            # must not keep raising 12 times a second either.
            print(f"[mic] subscriber {token} failed, dropping it: {exc}")
            _subscribers.pop(token, None)


def subscribe(fn: Callable[[np.ndarray], None]) -> int:
    """Start receiving mono float32 frames at 16 kHz. Returns an unsubscribe token."""
    global _stream
    with _lock:
        token = next(_tokens)
        _subscribers[token] = fn
        if _stream is None:
            _stream = sd.InputStream(
                samplerate=SAMPLE_RATE,
                channels=1,
                dtype="float32",
                blocksize=BLOCK_SIZE,
                callback=_callback,
            )
            _stream.start()
        return token


def unsubscribe(token: int) -> None:
    """Stop receiving frames. Closes the device once the last subscriber leaves."""
    global _stream
    with _lock:
        _subscribers.pop(token, None)
        if not _subscribers and _stream is not None:
            _stream.stop()
            _stream.close()
            _stream = None


def is_open() -> bool:
    return _stream is not None


def subscriber_count() -> int:
    return len(_subscribers)
