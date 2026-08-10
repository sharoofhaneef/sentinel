const avatarFace = document.querySelector("#avatar .avatar-face");
const avatarMouth = document.querySelector("#avatar .mouth");

// Audio is played server-side (Python/PortAudio) to avoid the browser audio
// pipeline entirely, so there's no real waveform here to tap. The mouth is
// animated with a lightweight synthetic pattern for the duration of playback.
let mouthTimer = null;

function startTalking() {
  avatarFace.classList.add("talking");
  if (mouthTimer) return;
  mouthTimer = setInterval(() => {
    const openness = 0.2 + Math.random() * 0.8;
    avatarMouth.style.transform = `translateX(-50%) scaleY(${0.3 + openness * 1.7})`;
  }, 90);
}

function stopTalking() {
  if (mouthTimer) {
    clearInterval(mouthTimer);
    mouthTimer = null;
  }
  avatarFace.classList.remove("talking");
  avatarMouth.style.transform = "";
}

let ttsQueue = Promise.resolve();

function speakSentence(text) {
  const trimmed = text.trim();
  if (!trimmed) return;
  ttsQueue = ttsQueue.then(async () => {
    startTalking();
    try {
      // Resolves only after the server has finished playing this sentence,
      // which keeps the avatar "talking" for exactly the playback window.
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
