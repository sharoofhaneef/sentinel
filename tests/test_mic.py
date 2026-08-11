"""The shared microphone.

An input device is exclusive and two features now want it, so the rules that
matter are ownership rules: exactly one stream however many subscribers there
are, the device released the moment the last one leaves, and one broken
subscriber never taking the stream down with it.

`sd.InputStream` is replaced with a fake -- these tests need no microphone, in
keeping with the rest of the suite.
"""

import numpy as np
import pytest

from backend import mic


class _FakeStream:
    """Records its lifecycle so the tests can assert on open/close."""

    instances: list["_FakeStream"] = []

    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.started = False
        self.closed = False
        _FakeStream.instances.append(self)

    def start(self):
        self.started = True

    def stop(self):
        self.started = False

    def close(self):
        self.closed = True


@pytest.fixture(autouse=True)
def fake_device(monkeypatch):
    _FakeStream.instances = []
    monkeypatch.setattr(mic.sd, "InputStream", _FakeStream)
    # The module globals outlive a test; reset them so ordering cannot matter.
    monkeypatch.setattr(mic, "_stream", None)
    monkeypatch.setattr(mic, "_subscribers", {})
    yield


def _frame(value: float = 0.5) -> np.ndarray:
    return np.full((mic.BLOCK_SIZE, 1), value, dtype=np.float32)


class TestOwnership:
    def test_first_subscriber_opens_the_device(self):
        mic.subscribe(lambda chunk: None)
        assert len(_FakeStream.instances) == 1
        assert _FakeStream.instances[0].started
        assert mic.is_open()

    def test_second_subscriber_reuses_the_same_stream(self):
        mic.subscribe(lambda chunk: None)
        mic.subscribe(lambda chunk: None)
        assert len(_FakeStream.instances) == 1, "opened the device twice"
        assert mic.subscriber_count() == 2

    def test_device_stays_open_while_anyone_is_listening(self):
        first = mic.subscribe(lambda chunk: None)
        mic.subscribe(lambda chunk: None)
        mic.unsubscribe(first)
        assert mic.is_open()
        assert not _FakeStream.instances[0].closed

    def test_last_subscriber_out_closes_the_device(self):
        """The app must not hold the microphone when no feature is using it."""
        first = mic.subscribe(lambda chunk: None)
        second = mic.subscribe(lambda chunk: None)
        mic.unsubscribe(first)
        mic.unsubscribe(second)
        assert not mic.is_open()
        assert _FakeStream.instances[0].closed

    def test_unsubscribing_twice_is_harmless(self):
        token = mic.subscribe(lambda chunk: None)
        mic.unsubscribe(token)
        mic.unsubscribe(token)
        assert not mic.is_open()

    def test_capture_is_16k_mono_in_detector_sized_blocks(self):
        mic.subscribe(lambda chunk: None)
        kwargs = _FakeStream.instances[0].kwargs
        assert kwargs["samplerate"] == 16000
        assert kwargs["channels"] == 1
        assert kwargs["blocksize"] == mic.BLOCK_SIZE


class TestFanOut:
    def test_every_subscriber_receives_the_frame(self):
        seen_a, seen_b = [], []
        mic.subscribe(seen_a.append)
        mic.subscribe(seen_b.append)
        mic._callback(_frame(), mic.BLOCK_SIZE, None, None)
        assert len(seen_a) == 1 and len(seen_b) == 1
        assert seen_a[0].shape == (mic.BLOCK_SIZE,)

    def test_subscribers_get_a_copy_not_a_view(self):
        """PortAudio reuses its buffer, so handing out the raw array aliases it."""
        seen = []
        mic.subscribe(seen.append)
        buffer = _frame(0.5)
        mic._callback(buffer, mic.BLOCK_SIZE, None, None)
        buffer[:] = 0.0  # PortAudio overwriting its buffer for the next block
        assert seen[0][0] == pytest.approx(0.5), "subscriber saw the buffer mutate"

    def test_a_failing_subscriber_is_dropped_not_propagated(self):
        """A raising subscriber must not kill the stream for everyone else."""
        survivor = []

        def broken(chunk):
            raise RuntimeError("boom")

        mic.subscribe(broken)
        mic.subscribe(survivor.append)
        mic._callback(_frame(), mic.BLOCK_SIZE, None, None)
        mic._callback(_frame(), mic.BLOCK_SIZE, None, None)
        assert len(survivor) == 2
        assert mic.subscriber_count() == 1, "the broken subscriber was not dropped"
