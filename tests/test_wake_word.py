"""Wake word: startup guards, endpointing, and event routing.

The detector's accuracy is not asserted here. It is three ONNX models whose
weights live in `data/` (gitignored), so a test that scored real audio would
need a ~4 MB download and would be testing openWakeWord's training rather than
this repo's code. That verification was done by measurement instead, and the
numbers it produced are in ADR-0008 and CONFIGURATION.md -- notably the 0.8
threshold, which exists because "Hey Travis" scores 0.60 against a "hey jarvis"
model and the obvious 0.5 would have let it through.

What is asserted here is everything around the models: that the listener
refuses to start rather than half-start, that recording stops when the speaker
does, and that a wake event never turns into a desktop notification.
"""

import queue

import numpy as np
import pytest

from backend import heartbeat, presence, wake_word


@pytest.fixture(autouse=True)
def clean_queue():
    while True:
        try:
            wake_word._frames.get_nowait()
        except queue.Empty:
            break
    yield


class TestStartupGuards:
    """`start()` returns whether it came up, and must never lie about it."""

    def test_disabled_by_default(self, conf):
        """Always-on audio is opt-in. The default config must not open the mic."""
        assert conf["wake_word"]["enabled"] is False

    def test_start_is_a_no_op_when_disabled(self, conf, monkeypatch):
        opened = []
        monkeypatch.setattr(wake_word.mic, "subscribe", lambda fn: opened.append(fn))
        assert wake_word.start() is False
        assert opened == [], "subscribed to the microphone while disabled"

    def test_start_refuses_when_the_models_are_missing(self, conf, monkeypatch, tmp_path):
        """A missing download must degrade, not crash the server on startup."""
        conf["wake_word"]["enabled"] = True
        monkeypatch.setattr(wake_word, "MODEL_DIR", tmp_path)
        monkeypatch.setattr(wake_word, "MEL_MODEL", tmp_path / "melspectrogram.onnx")
        opened = []
        monkeypatch.setattr(wake_word.mic, "subscribe", lambda fn: opened.append(fn))
        assert wake_word.models_present() is False
        assert wake_word.start() is False
        assert opened == []

    def test_model_path_follows_config(self, conf, monkeypatch, tmp_path):
        """Swapping the wake word is a config edit, not a code change."""
        monkeypatch.setattr(wake_word, "MODEL_DIR", tmp_path)
        conf["wake_word"]["model"] = "alexa_v0.1.onnx"
        assert wake_word.model_path() == tmp_path / "alexa_v0.1.onnx"


class TestEnqueue:
    def test_a_full_queue_drops_audio_instead_of_blocking(self, conf, monkeypatch):
        """The mic callback must never stall PortAudio waiting for the worker."""
        monkeypatch.setattr(wake_word, "_frames", queue.Queue(maxsize=2))
        for _ in range(10):
            wake_word._enqueue(np.zeros(wake_word.CHUNK, dtype=np.float32))
        assert wake_word._frames.qsize() == 2


class TestEndpointing:
    """Recording ends when the speaker stops, not when a fixed timer expires."""

    @staticmethod
    def _conf(**overrides):
        base = {
            "silence_sec": 0.16,  # two chunks
            "silence_rms": 0.01,
            "min_utterance_sec": 0.0,
            "max_utterance_sec": 5.0,
        }
        return {**base, **overrides}

    @staticmethod
    def _push(loud: int, quiet: int):
        for _ in range(loud):
            wake_word._frames.put(np.full(wake_word.CHUNK, 0.5, dtype=np.float32))
        for _ in range(quiet):
            wake_word._frames.put(np.zeros(wake_word.CHUNK, dtype=np.float32))

    def test_stops_after_a_run_of_silence(self):
        self._push(loud=5, quiet=10)
        audio = wake_word._capture_utterance(self._conf())
        assert audio is not None
        # 5 loud + the 2 quiet chunks that proved the speaker had stopped.
        assert len(audio) == 7 * wake_word.CHUNK
        assert wake_word._frames.qsize() == 8, "kept consuming after the utterance"

    def test_a_pause_mid_sentence_does_not_end_it(self):
        self._push(loud=3, quiet=1)
        self._push(loud=3, quiet=10)
        audio = wake_word._capture_utterance(self._conf())
        assert len(audio) == 9 * wake_word.CHUNK

    def test_min_utterance_holds_through_the_gap_after_the_wake_word(self):
        """Silence right after the phrase is the user drawing breath, not the end."""
        self._push(loud=0, quiet=4)
        self._push(loud=3, quiet=10)
        audio = wake_word._capture_utterance(self._conf(min_utterance_sec=0.5))
        assert len(audio) >= 7 * wake_word.CHUNK

    def test_max_utterance_caps_an_open_microphone(self):
        self._push(loud=200, quiet=0)
        audio = wake_word._capture_utterance(self._conf(max_utterance_sec=0.25))
        assert audio is not None
        assert len(audio) < 200 * wake_word.CHUNK

    def test_no_audio_returns_none(self):
        assert wake_word._capture_utterance(self._conf(max_utterance_sec=0.05)) is None


class TestWakeEventsAreNotNotifications:
    """The agent socket carries UI events as well as proactive messages.

    Only the messages are worth a desktop toast; a "listening" state arriving as
    a Windows notification would be absurd, and the wake word raises the window
    anyway.
    """

    @pytest.fixture(autouse=True)
    def clean(self):
        heartbeat._clients.clear()
        heartbeat._outbox.clear()
        presence.set_window_away(True)
        yield
        heartbeat._clients.clear()
        heartbeat._outbox.clear()
        presence.set_window_away(False)
        presence.register_notifier(None)

    @pytest.mark.asyncio
    async def test_wake_events_never_notify(self, conf):
        calls = []
        presence.register_notifier(lambda title, text: calls.append(text))
        await heartbeat.broadcast({"type": "wake", "phase": "listening"})
        await heartbeat.broadcast({"type": "wake", "phase": "transcript", "text": "hello"})
        assert calls == []

    @pytest.mark.asyncio
    async def test_messages_still_notify(self, conf):
        calls = []
        presence.register_notifier(lambda title, text: calls.append(text))
        await heartbeat.broadcast({"type": "message", "kind": "reminder", "text": "stand up"})
        assert calls == ["stand up"]


class TestActivator:
    """The wake word raises the window through presence, never through the tray."""

    def test_activate_is_inert_without_a_tray(self):
        presence.register_activator(None)
        assert presence.activate() is False

    def test_activate_calls_the_registered_activator(self):
        calls = []
        presence.register_activator(lambda: calls.append(1))
        assert presence.activate() is True
        assert calls == [1]
        presence.register_activator(None)

    def test_a_failing_activator_never_escapes(self):
        def broken():
            raise RuntimeError("no window")

        presence.register_activator(broken)
        assert presence.activate() is False
        presence.register_activator(None)
