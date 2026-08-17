"""The voice output path: piper's argv, and the limiter that sets the level.

The bug these pin down was inaudible to every other kind of test. `synthesize` asked
piper for a WAV on stdout (`--output_file -`), and on Windows piper writes that
through a text-mode handle: the CRT inserts 0x0D ahead of every 0x0A byte in the PCM
and shifts every sample after it. Nothing raised, the WAV still parsed, the buffer
still drained, the endpoint still returned 200 -- it just played hiss instead of
speech. So the argv is asserted directly, since that flag is the whole fix.

No audio device and no piper binary needed: `subprocess.run` is stubbed for the argv
tests, and the one test that wants real speech skips when the model is not installed
(`data/` is gitignored, so CI never has it).
"""

import subprocess
import wave

import numpy as np
import pytest

from backend import tts


class _FakePiper:
    """Records the argv it was called with and returns one second of silence."""

    def __init__(self, rate: int = 22050, samples: int = 22050):
        self.argv: list[str] | None = None
        self._pcm = np.zeros(samples, dtype="<i2").tobytes()
        self.rate = rate

    def __call__(self, argv, **kwargs):
        self.argv = argv
        return subprocess.CompletedProcess(argv, 0, stdout=self._pcm, stderr=b"")


@pytest.fixture
def fake_piper(monkeypatch):
    fake = _FakePiper()
    monkeypatch.setattr(subprocess, "run", fake)
    monkeypatch.setattr(tts, "_model_rate_cache", 22050)
    return fake


def test_synthesize_never_asks_piper_for_a_wav_on_stdout(fake_piper):
    """The regression guard. `--output_file -` is the corrupting form."""
    tts.synthesize("hello")
    argv = fake_piper.argv
    assert "--output_raw" in argv
    assert "--output_file" not in argv
    assert "-" not in argv


def test_synthesize_returns_the_models_own_rate(fake_piper):
    samples, rate = tts.synthesize("hello")
    assert rate == 22050
    assert samples.dtype == np.dtype("<i2")
    assert len(samples) == 22050


def test_synthesize_survives_an_odd_byte_count(monkeypatch):
    """Raw PCM should be sample-aligned, but a torn stream must not raise."""
    odd = np.zeros(101, dtype="uint8").tobytes()
    monkeypatch.setattr(tts, "_model_rate_cache", 22050)
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda argv, **kw: subprocess.CompletedProcess(argv, 0, stdout=odd, stderr=b""),
    )
    samples, _ = tts.synthesize("hello")
    assert len(samples) == 50


def test_model_rate_comes_from_the_sidecar_json(tmp_path, monkeypatch):
    model = tmp_path / "voice.onnx"
    (tmp_path / "voice.onnx.json").write_text('{"audio": {"sample_rate": 16000}}', encoding="utf-8")
    monkeypatch.setattr(tts, "VOICE_MODEL", model)
    monkeypatch.setattr(tts, "_model_rate_cache", None)
    assert tts._model_rate() == 16000


# --- the limiter ------------------------------------------------------------------


def test_gain_of_one_is_a_passthrough():
    s = np.array([-32768, -100, 0, 100, 32767], dtype="int16")
    assert np.array_equal(tts._apply_gain(s, 1.0), s)


def test_gain_handles_an_empty_buffer():
    assert len(tts._apply_gain(np.zeros(0, dtype="int16"), 1.6)) == 0


@pytest.mark.parametrize("gain", [1.2, 1.6, 2.0, 4.0, 20.0])
def test_gain_never_leaves_int16_range(gain):
    """tanh asymptotes to 1.0, so no gain -- however absurd -- can overshoot."""
    rng = np.random.default_rng(0)
    s = (rng.uniform(-1, 1, 20000) * 32767).astype("int16")
    out = tts._apply_gain(s, gain)
    assert out.dtype == np.dtype("int16")
    assert out.min() >= -32768
    assert out.max() <= 32767


def _rms(x: np.ndarray) -> float:
    return float(np.sqrt(np.mean(x.astype(np.float64) ** 2)))


def test_gain_raises_a_dense_signal_without_hard_clipping():
    """A near-full-scale sine is the limiter's worst case: a ~3 dB crest factor means
    almost every sample sits above the knee, so most of the gain gets compressed away.
    It still has to come out louder, and still must not hit the rail."""
    t = np.arange(22050) / 22050.0
    s = (np.sin(2 * np.pi * 200 * t) * 32767 * 0.9).astype("int16")
    out = tts._apply_gain(s, 1.6)
    assert _rms(out) > _rms(s) * 1.2
    # Naive `s * 1.6` would pin thousands of samples to the rail; the knee must not.
    assert int(np.sum(np.abs(out) >= 32767)) < len(s) * 0.001


def test_peaky_audio_keeps_more_of_the_requested_gain_than_dense_audio():
    """The property that makes this usable on speech rather than just safe.

    Both signals peak at full scale, so neither has room for plain multiplication.
    The limiter only compresses what pokes above the knee, so the peaky signal --
    which is what speech looks like, a ~16.7 dB crest factor -- keeps most of the
    1.6x, while a dense sine loses most of it. Measured on real piper output, speech
    gains +3.84 dB of the +4.08 dB asked for.
    """
    t = np.arange(22050) / 22050.0
    carrier = np.sin(2 * np.pi * 200 * t)
    dense = (carrier * 32767).astype("int16")
    # Bursts over ~8% of the time: full scale at the peaks, near silence between.
    peaky = (carrier * (np.abs(np.sin(2 * np.pi * 3 * t)) ** 16) * 32767).astype("int16")

    dense_boost = _rms(tts._apply_gain(dense, 1.6)) / _rms(dense)
    peaky_boost = _rms(tts._apply_gain(peaky, 1.6)) / _rms(peaky)
    assert peaky_boost > dense_boost
    assert peaky_boost > 1.3
    assert int(np.sum(np.abs(tts._apply_gain(peaky, 1.6)) >= 32767)) < len(peaky) * 0.001


def test_gain_preserves_sign():
    s = np.array([-30000, -1000, 1000, 30000], dtype="int16")
    out = tts._apply_gain(s, 1.6)
    assert np.array_equal(np.sign(out), np.sign(s))


# --- the real thing, when the voice is installed -----------------------------------

pytestmark_reason = "piper binary or voice model not installed (data/ is gitignored)"


@pytest.mark.skipif(not (tts.PIPER_BIN.exists() and tts.VOICE_MODEL.exists()), reason=pytestmark_reason)
def test_real_piper_output_is_speech_shaped():
    """The assertion that would have caught the CRLF mangling.

    Speech keeps most of its energy low; the corrupted stream had 64% above 3 kHz.
    """
    samples, rate = tts.synthesize("The quick brown fox jumps over the lazy dog.")
    f = samples.astype(np.float64)
    spec = np.abs(np.fft.rfft(f * np.hanning(len(f)))) ** 2
    freqs = np.fft.rfftfreq(len(f), 1 / rate)
    total = spec.sum()
    assert spec[freqs < 1000].sum() / total > 0.6
    assert spec[freqs >= 3000].sum() / total < 0.15


@pytest.mark.skipif(not (tts.PIPER_BIN.exists() and tts.VOICE_MODEL.exists()), reason=pytestmark_reason)
def test_default_gain_lifts_real_speech_without_clipping():
    """On actual speech the limiter delivers nearly all of the requested boost, which
    is the whole reason the default is 1.6 and not 1.0."""
    samples, _ = tts.synthesize("The quick brown fox jumps over the lazy dog.")
    out = tts._apply_gain(samples, 1.6)
    assert _rms(out) / _rms(samples) > 1.45
    assert int(np.sum(np.abs(out) >= 32767)) < len(out) * 0.001


@pytest.mark.skipif(not (tts.PIPER_BIN.exists() and tts.VOICE_MODEL.exists()), reason=pytestmark_reason)
def test_stdout_wav_form_is_the_broken_one(tmp_path):
    """Documents *why* the flag matters, so nobody switches it back as a tidy-up.

    Piper's WAV-on-stdout is compared against the same audio written to a real file:
    every 0x0A in the stdout stream carries an inserted 0x0D, which a file never has.
    """
    text = "The quick brown fox jumps over the lazy dog."
    argv = [str(tts.PIPER_BIN), "--model", str(tts.VOICE_MODEL), "--output_file"]
    piped = subprocess.run(
        [*argv, "-"], input=text.encode(), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL
    ).stdout
    out = tmp_path / "ref.wav"
    subprocess.run(
        [*argv, str(out)],
        input=text.encode(),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    with wave.open(str(out), "rb") as w:
        clean = w.readframes(w.getnframes())

    lf = piped.count(b"\x0a")
    assert lf > 0
    # Every single newline byte preceded by a carriage return is text-mode translation,
    # not coincidence: binary data manages that about 1 time in 256.
    assert piped.count(b"\x0d\x0a") == lf
    assert clean.count(b"\x0d\x0a") < clean.count(b"\x0a") * 0.05
