const wakeIndicator = document.getElementById("wake-indicator");

function connectAgentSocket() {
  const proto = location.protocol === "https:" ? "wss:" : "ws:";
  const ws = new WebSocket(`${proto}//${location.host}/ws/agent`);

  ws.onmessage = async (event) => {
    const msg = JSON.parse(event.data);
    if (msg.type === "message") await showProactive(msg);
    else if (msg.type === "wake") handleWake(msg);
  };

  ws.onclose = () => {
    setTimeout(connectAgentSocket, 3000);
  };
}

async function showProactive(msg) {
  await ensureSession();
  const el = addBubble("assistant", "");
  el.classList.add("proactive");
  renderRichMessage(el, msg.text);
  // A proactive message arrives unprompted, so it forces the scroll rather than
  // respecting where the reader was - it is the reason to look at the window.
  scrollToBottom(true);
  history.push({ role: "assistant", content: msg.text });
  persistSession();
  if (isVoiceEnabled()) speakSentence(msg.text);
}

// The wake word runs entirely in the backend; the UI only reflects its states.
// "listening" shows the indicator, "transcript" drops the text in the composer
// and sends it as an ordinary turn -- so history, sessions, tools and the voice
// reply all work exactly as they do when the text was typed.
function handleWake(msg) {
  if (msg.phase === "listening") {
    wakeIndicator.classList.add("visible");
    setListening(true);
    return;
  }
  wakeIndicator.classList.remove("visible");
  setListening(false);
  if (msg.phase === "transcript" && msg.text) {
    inputEl.value = msg.text;
    send();
  }
}

connectAgentSocket();
