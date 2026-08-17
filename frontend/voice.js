const micBtn = document.getElementById("mic-btn");
const voiceToggle = document.getElementById("voice-toggle");

let recording = false;

function setIcon(btn, symbol) {
  btn.querySelector("use").setAttribute("href", `#${symbol}`);
}

function applyVoiceState(enabled) {
  voiceToggle.classList.toggle("active", enabled);
  setIcon(voiceToggle, enabled ? "i-sound-on" : "i-sound-off");
  voiceToggle.title = enabled ? "Replies are spoken aloud" : "Speak replies aloud";
}

applyVoiceState(localStorage.getItem("voiceEnabled") === "true");

voiceToggle.addEventListener("click", () => {
  const enabled = !voiceToggle.classList.contains("active");
  applyVoiceState(enabled);
  localStorage.setItem("voiceEnabled", enabled);
});

function isVoiceEnabled() {
  return voiceToggle.classList.contains("active");
}

micBtn.addEventListener("click", async () => {
  if (!recording) {
    await fetch("/api/stt/start", { method: "POST" });
    recording = true;
    micBtn.classList.add("recording");
    micBtn.title = "Stop dictating";
    setIcon(micBtn, "i-stop");
  } else {
    micBtn.disabled = true;
    const data = await (await fetch("/api/stt/stop", { method: "POST" })).json();
    recording = false;
    micBtn.classList.remove("recording");
    micBtn.title = "Dictate";
    setIcon(micBtn, "i-mic");
    micBtn.disabled = false;
    if (data.text) {
      inputEl.value = (inputEl.value ? inputEl.value + " " : "") + data.text;
      autosize();
      inputEl.focus();
    }
  }
});

function stripCodeFences(text) {
  return text.replace(/```[\s\S]*?```/g, " ");
}

// While a fence is still open (odd ``` count), the region after its start is still
// changing shape mid-stream (raw code today, collapsed to one space once it closes).
// Truncate there so `spoken` never advances into text whose length isn't stable yet.
function safeStreamingPrefix(rawText) {
  const fenceCount = (rawText.match(/```/g) || []).length;
  const safeRaw = fenceCount % 2 === 1 ? rawText.slice(0, rawText.lastIndexOf("```")) : rawText;
  return stripCodeFences(safeRaw);
}

function createSentenceSplitter() {
  let spoken = "";

  function feed(rawText) {
    if (!isVoiceEnabled()) return;
    const fullText = safeStreamingPrefix(rawText);
    const unspoken = fullText.slice(spoken.length);
    const sentencePattern = /[^.!?]*[.!?]+/g;
    let match;
    let consumed = 0;
    while ((match = sentencePattern.exec(unspoken)) !== null) {
      speakSentence(match[0]);
      consumed = match.index + match[0].length;
    }
    if (consumed > 0) spoken += unspoken.slice(0, consumed);
  }

  function flushRemainder(rawText) {
    if (!isVoiceEnabled()) return;
    const fullText = stripCodeFences(rawText);
    const remainder = fullText.slice(spoken.length);
    if (remainder.trim()) speakSentence(remainder);
    spoken = fullText;
  }

  return { feed, flushRemainder };
}
