"""Always-on wake word: say the phrase and Sentinel starts listening.

Three ONNX models in series, the openWakeWord architecture:

    audio -> melspectrogram -> speech embedding -> per-phrase classifier

Only the last stage knows the phrase. The first two are shared by every wake
word and are the expensive part, which is why changing the phrase is a config
edit pointing at a different ~1 MB classifier and costs nothing at runtime. The
classifier's input tensor name differs between models ('x.1' in hey_jarvis,
'onnx::Flatten_0' in alexa), so it is read from the session rather than assumed.

No new dependency: onnxruntime is already installed for faster-whisper's VAD.
Measured cost of the whole chain is ~2.2 ms per 80 ms of audio, about 2.7% of
one core, which is what makes leaving it on all day defensible on this hardware.

Nothing is transcribed until the phrase fires. That is the privacy property
worth protecting - see ADR-0008.
"""

import asyncio
import queue
import threading
import time
from pathlib import Path

import numpy as np

from backend import config, mic, presence

MODEL_DIR = Path(__file__).resolve().parent.parent / "data" / "models" / "wakeword"
MEL_MODEL = MODEL_DIR / "melspectrogram.onnx"
EMBEDDING_MODEL = MODEL_DIR / "embedding_model.onnx"

CHUNK = mic.BLOCK_SIZE  # 1280 samples = 80 ms, one detector step
MEL_CONTEXT = CHUNK * 4  # raw samples the mel model sees each step
MEL_FRAMES_PER_CHUNK = 8  # 1280 samples / 160-sample hop
EMBEDDING_WINDOW = 76  # mel frames per embedding
EMBEDDING_COUNT = 16  # embeddings the classifier expects

_thread: threading.Thread | None = None
_frames: queue.Queue = queue.Queue(maxsize=200)
_loop: asyncio.AbstractEventLoop | None = None
_token: int | None = None
_running = False


class Detector:
    """The streaming inference chain. One instance, fed 80 ms at a time.

    Mel features are computed over a short rolling window rather than the whole
    utterance, and only the newest frames are kept. That is not an optimization
    - it is what the embedding model was trained against, and computing mel over
    a long buffer instead produces features it scores at zero.
    """

    def __init__(self, model_path: Path):
        import onnxruntime as ort

        opts = ort.SessionOptions()
        # One thread each. This runs forever in the background; it must not grab
        # every core and contend with generation or the embedding worker.
        opts.inter_op_num_threads = 1
        opts.intra_op_num_threads = 1
        providers = ["CPUExecutionProvider"]

        self._mel = ort.InferenceSession(str(MEL_MODEL), opts, providers=providers)
        self._emb = ort.InferenceSession(str(EMBEDDING_MODEL), opts, providers=providers)
        self._ww = ort.InferenceSession(str(model_path), opts, providers=providers)
        self._ww_input = self._ww.get_inputs()[0].name

        self._raw = np.zeros(0, dtype=np.float32)
        self._mels = np.zeros((0, 32), dtype=np.float32)
        self._embs = np.zeros((0, 96), dtype=np.float32)

    def reset(self) -> None:
        """Forget the buffered audio, so a fired phrase cannot fire twice."""
        self._raw = np.zeros(0, dtype=np.float32)
        self._mels = np.zeros((0, 32), dtype=np.float32)
        self._embs = np.zeros((0, 96), dtype=np.float32)

    def push(self, chunk: np.ndarray) -> float | None:
        """Feed one 80 ms chunk. Returns the score, or None while warming up."""
        # openWakeWord's models expect int16-valued samples as float32, not the
        # -1..1 range sounddevice hands us.
        self._raw = np.concatenate([self._raw, chunk * 32768.0])[-MEL_CONTEXT:]
        if len(self._raw) < MEL_CONTEXT:
            return None

        mel = self._mel.run(None, {"input": self._raw[None, :].astype(np.float32)})[0]
        # /10 + 2 is openWakeWord's feature scaling, not an arbitrary constant.
        scaled = (mel.squeeze() / 10.0 + 2.0)[-MEL_FRAMES_PER_CHUNK:]
        self._mels = np.concatenate([self._mels, scaled])[-EMBEDDING_WINDOW * 2 :]
        if len(self._mels) < EMBEDDING_WINDOW:
            return None

        window = self._mels[None, -EMBEDDING_WINDOW:, :, None].astype(np.float32)
        embedding = self._emb.run(None, {"input_1": window})[0].reshape(1, 96)
        self._embs = np.concatenate([self._embs, embedding])[-EMBEDDING_COUNT:]
        if len(self._embs) < EMBEDDING_COUNT:
            return None

        score = self._ww.run(None, {self._ww_input: self._embs[None].astype(np.float32)})[0]
        return float(np.squeeze(score))


def model_path() -> Path:
    return MODEL_DIR / config.cfg()["wake_word"]["model"]


def models_present() -> bool:
    return MEL_MODEL.exists() and EMBEDDING_MODEL.exists() and model_path().exists()


def start() -> bool:
    """Begin listening. Returns whether the listener actually came up.

    Called from the server lifespan, so the running loop captured here is the
    one the detection thread hands its results back to.
    """
    global _thread, _loop, _token, _running
    conf = config.cfg()["wake_word"]
    if not conf["enabled"]:
        return False
    if not models_present():
        print(
            f"[wake] models missing from {MODEL_DIR}; "
            "run `python scripts/fetch_assets.py` to install them. Wake word disabled."
        )
        return False

    try:
        detector = Detector(model_path())
    except Exception as exc:
        print(f"[wake] could not load the models, wake word disabled: {exc}")
        return False

    _loop = asyncio.get_running_loop()
    _running = True
    _thread = threading.Thread(target=_listen, args=(detector,), daemon=True, name="wake-word")
    _thread.start()
    _token = mic.subscribe(_enqueue)
    print(f"[wake] listening for {conf['model']} (threshold {conf['threshold']})")
    return True


def stop() -> None:
    global _token, _running
    _running = False
    if _token is not None:
        mic.unsubscribe(_token)
        _token = None


def _enqueue(chunk: np.ndarray) -> None:
    """Mic callback. Must be trivial - inference happens on the worker thread."""
    try:
        _frames.put_nowait(chunk)
    except queue.Full:
        pass  # the worker is behind; dropping old audio beats stalling PortAudio


def _listen(detector: Detector) -> None:
    """Score every chunk, and run the capture flow when the phrase fires."""
    conf = config.cfg()["wake_word"]
    last_fired = 0.0
    while _running:
        try:
            chunk = _frames.get(timeout=0.5)
        except queue.Empty:
            continue
        try:
            score = detector.push(chunk)
        except Exception as exc:
            print(f"[wake] inference failed, stopping the listener: {exc}")
            return
        if score is None or score < conf["threshold"]:
            continue
        if time.monotonic() - last_fired < conf["refractory_sec"]:
            continue
        last_fired = time.monotonic()
        # Clear the buffers or the same utterance keeps scoring above threshold
        # for the next second and a half as it slides through the window.
        detector.reset()
        try:
            _on_wake(detector)
        except Exception as exc:
            print(f"[wake] capture failed: {exc}")


def _on_wake(detector: Detector) -> None:
    """Phrase heard: raise the window, capture an utterance, hand it to the UI."""
    conf = config.cfg()["wake_word"]
    presence.activate()
    _publish({"type": "wake", "phase": "listening"})

    audio = _capture_utterance(conf)
    detector.reset()  # drop whatever the user just said; it is not a wake word

    if audio is None or len(audio) < mic.SAMPLE_RATE * 0.3:
        _publish({"type": "wake", "phase": "cancelled"})
        return

    # Imported here, not at module scope: `stt` pulls in faster_whisper and
    # ctranslate2, and importing the detector should not drag a 500 MB speech
    # model's machinery in with it.
    #
    # First wake of the session pays for loading Whisper (a few seconds); every
    # one after that is warm. Pre-loading it at startup would charge that cost
    # to users who never say the word.
    from backend import stt

    text = stt.transcribe(audio)
    _drain()  # audio queued during transcription is stale; scoring it wastes work
    if not text:
        _publish({"type": "wake", "phase": "cancelled"})
        return
    _publish({"type": "wake", "phase": "transcript", "text": text})


def _drain() -> None:
    while True:
        try:
            _frames.get_nowait()
        except queue.Empty:
            return


def _capture_utterance(conf: dict) -> np.ndarray | None:
    """Record until the speaker stops, using the frames already flowing to us.

    Endpointing is plain RMS rather than a VAD model: the mic is already open,
    the threshold only has to separate speech from room tone, and adding a
    fourth model to the always-on path is not worth it.

    Durations count audio consumed, not wall-clock time. Those are the same
    thing when frames arrive live, and the audio measure is the one that is
    actually meant - "15 seconds of speech", not "15 seconds during which the
    worker may have been descheduled". It is also the only one that survives
    `time.monotonic()`, whose resolution on Windows is ~15.6 ms.
    """
    collected: list[np.ndarray] = []
    quiet_for = 0.0
    elapsed = 0.0
    chunk_sec = CHUNK / mic.SAMPLE_RATE

    while elapsed < conf["max_utterance_sec"]:
        try:
            chunk = _frames.get(timeout=1.0)
        except queue.Empty:
            break  # the mic stopped delivering; take what we have
        collected.append(chunk)
        elapsed += chunk_sec
        if float(np.sqrt(np.mean(chunk**2))) < conf["silence_rms"]:
            quiet_for += chunk_sec
        else:
            quiet_for = 0.0
        # Don't end on the pause between the wake word and the request itself.
        if quiet_for >= conf["silence_sec"] and elapsed >= conf["min_utterance_sec"]:
            break

    return np.concatenate(collected) if collected else None


def _publish(payload: dict) -> None:
    """Hand an event to the frontend from this worker thread."""
    # Imported here rather than at module scope: heartbeat owns the socket, and
    # importing it at the top would make the dependency look like the reverse of
    # what it is.
    from backend import heartbeat

    if _loop is None:
        return
    asyncio.run_coroutine_threadsafe(heartbeat.broadcast(payload), _loop)
