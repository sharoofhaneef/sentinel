const orbEl = document.getElementById("orb");

// Audio is played server-side (Python/PortAudio) to avoid the browser audio
// pipeline entirely, so there is no real waveform here to tap. The orb's
// "talking" state is timed to the request instead: it starts when playback is
// asked for and ends when the server says the utterance has drained.

function startTalking() {
  orbEl.classList.add("talking");
}

function stopTalking() {
  orbEl.classList.remove("talking");
}

// The wake word listener owns a different state - microphone open, waiting on
// you - which must not look like the agent talking. proactive.js drives it.
function setListening(on) {
  orbEl.classList.toggle("listening", on);
}

let ttsQueue = Promise.resolve();

function speakSentence(text) {
  const trimmed = text.trim();
  if (!trimmed) return;
  ttsQueue = ttsQueue.then(async () => {
    startTalking();
    try {
      // Resolves only after the server has finished playing this sentence,
      // which keeps the orb "talking" for exactly the playback window.
      await fetch("/api/tts", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text: trimmed }),
      });
    } catch (err) {
      console.error("TTS playback failed:", err);
    } finally {
      stopTalking();
    }
  });
}
