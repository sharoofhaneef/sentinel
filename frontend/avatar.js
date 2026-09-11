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

// Thinking is a third state, and a distinct one: the agent is working but has
// nothing to say yet. chat.js drives it from the tool events.
function setWorking(on) {
  orbEl.classList.toggle("working", on);
}

// The reactor is built in three places - the wordmark, the empty state, and one
// per activity line in the transcript - so the markup lives here instead of
// being repeated in index.html and chat.js. Static markup, no interpolation.
function createReactor(size) {
  const el = document.createElement("span");
  el.className = "reactor";
  if (size) el.style.setProperty("--reactor-size", size + "px");
  el.innerHTML =
    '<span class="reactor-ring reactor-outer"></span>' +
    '<span class="reactor-ring reactor-inner"></span>' +
    '<span class="reactor-core"></span>';
  return el;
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
