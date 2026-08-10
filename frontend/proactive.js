function connectAgentSocket() {
  const proto = location.protocol === "https:" ? "wss:" : "ws:";
  const ws = new WebSocket(`${proto}//${location.host}/ws/agent`);

  ws.onmessage = async (event) => {
    const msg = JSON.parse(event.data);
    if (msg.type === "message") await showProactive(msg);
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
  messagesEl.scrollTop = messagesEl.scrollHeight;
  history.push({ role: "assistant", content: msg.text });
  persistSession();
  if (isVoiceEnabled()) speakSentence(msg.text);
}

connectAgentSocket();
