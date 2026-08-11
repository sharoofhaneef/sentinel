const messagesEl = document.getElementById("messages");
const inputEl = document.getElementById("input");
const sendBtn = document.getElementById("send-btn");
const clearBtn = document.getElementById("clear-btn");
const modelSelect = document.getElementById("model-select");

let history = [];

async function loadModels() {
  const res = await fetch("/api/models");
  const data = await res.json();
  const models = data.models || [];
  modelSelect.innerHTML = "";
  // "auto" is not an Ollama model - the backend resolves it per turn.
  const auto = document.createElement("option");
  auto.value = "auto";
  auto.textContent = "Auto (routed)";
  modelSelect.appendChild(auto);
  for (const m of models) {
    const opt = document.createElement("option");
    opt.value = m.name;
    const size = (m.size / 1e9).toFixed(1);
    const quant = m.details?.quantization_level || "";
    opt.textContent = `${m.name} (${size}GB${quant ? ", " + quant : ""})`;
    modelSelect.appendChild(opt);
  }
  const names = ["auto", ...models.map((m) => m.name)];
  const remembered = localStorage.getItem("selectedModel");
  const preferred = names.find((n) => n === remembered) || names.find((n) => n.startsWith("qwen2.5-coder"));
  if (preferred) modelSelect.value = preferred;
}

modelSelect.addEventListener("change", () => {
  localStorage.setItem("selectedModel", modelSelect.value);
});

function addBubble(role, text) {
  const div = document.createElement("div");
  div.className = `msg ${role}`;
  div.textContent = text;
  messagesEl.appendChild(div);
  messagesEl.scrollTop = messagesEl.scrollHeight;
  return div;
}

function addRouteBadge(tier, model, before) {
  const badge = document.createElement("div");
  badge.className = "route-badge";
  badge.textContent = `${tier === "small" ? "→ quick reply" : "→ full model"} · ${model}`;
  // insertBefore(node, null) appends, which is the right fallback if the
  // pending bubble is already gone.
  messagesEl.insertBefore(badge, before);
  return badge;
}

function clearChatUI() {
  history = [];
  messagesEl.innerHTML = "";
}

function renderHistory(messages) {
  messagesEl.innerHTML = "";
  for (const m of messages) {
    const el = addBubble(m.role, m.role === "assistant" ? "" : m.content);
    if (m.role === "assistant") renderRichMessage(el, m.content);
  }
}

function summarizeArgs(args) {
  const s = Object.values(args || {}).map(String).join(", ");
  return s.length > 80 ? s.slice(0, 80) + "…" : s;
}

function addToolCard(name, args) {
  const card = document.createElement("div");
  card.className = "tool-card";

  const head = document.createElement("div");
  head.className = "tool-head";
  const label = document.createElement("span");
  label.className = "tool-name";
  const argsText = summarizeArgs(args);
  label.textContent = `🔧 ${name}${argsText ? " · " + argsText : ""}`;
  head.appendChild(label);
  const status = document.createElement("span");
  status.className = "tool-status";
  status.textContent = "…";
  head.appendChild(status);
  card.appendChild(head);

  messagesEl.appendChild(card);
  messagesEl.scrollTop = messagesEl.scrollHeight;
  return card;
}

function showConfirmButtons(card, confirmId, args) {
  // The card label truncates args at 80 chars, which is exactly how a long or
  // obfuscated command gets approved unread - so the confirmation shows the
  // full arguments in a scrollable monospace block. textContent keeps it inert.
  const keys = Object.keys(args || {});
  if (keys.length) {
    const block = document.createElement("pre");
    block.className = "tool-args";
    block.textContent =
      keys.length === 1
        ? String(args[keys[0]])
        : keys.map((k) => `${k}: ${args[k]}`).join("\n");
    card.appendChild(block);
  }

  const row = document.createElement("div");
  row.className = "tool-confirm";
  const note = document.createElement("span");
  note.textContent = "Allow this action?";
  row.appendChild(note);
  for (const [label, approved] of [["Allow", true], ["Deny", false]]) {
    const btn = document.createElement("button");
    btn.textContent = label;
    btn.className = approved ? "confirm-allow" : "confirm-deny";
    btn.addEventListener("click", async () => {
      row.querySelectorAll("button").forEach((b) => (b.disabled = true));
      await fetch("/api/tools/confirm", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ confirm_id: confirmId, approved }),
      });
    });
    row.appendChild(btn);
  }
  card.appendChild(row);
  messagesEl.scrollTop = messagesEl.scrollHeight;
}

function setToolStatus(card, status, result) {
  const statusEl = card.querySelector(".tool-status");
  statusEl.textContent = status === "ok" ? "✓" : status === "denied" ? "✗ denied" : "⚠ error";
  statusEl.className = `tool-status ${status}`;
  card.querySelector(".tool-confirm")?.remove();
  card.querySelector(".tool-args")?.remove();
  if (result) {
    const box = document.createElement("div");
    box.className = "tool-result";
    box.textContent = result;
    card.appendChild(box);
  }
}

async function send() {
  if (sendBtn.disabled) return;
  const text = inputEl.value.trim();
  if (!text) return;

  sendBtn.disabled = true;
  await ensureSession();

  inputEl.value = "";

  history.push({ role: "user", content: text });
  addBubble("user", text);

  let assistantEl = addBubble("assistant", "");
  assistantEl.classList.add("pending");

  const toolCards = {};
  let full = "";     // all visible text, cumulative - this is what the voice splitter eats
  let segText = "";  // text in the current bubble (a tool card ends a bubble)

  const finalizeBubble = () => {
    if (!assistantEl) return;
    assistantEl.classList.remove("pending");
    if (segText) {
      renderRichMessage(assistantEl, segText);
    } else {
      assistantEl.remove();
    }
    assistantEl = null;
  };

  const handleEvent = (ev) => {
    if (ev.t === "route") {
      addRouteBadge(ev.tier, ev.model, assistantEl);
    } else if (ev.t === "text") {
      if (!assistantEl) {
        assistantEl = addBubble("assistant", "");
        assistantEl.classList.add("pending");
        segText = "";
      }
      segText += ev.d;
      full += ev.d;
      assistantEl.textContent = segText;
    } else if (ev.t === "tool_start") {
      finalizeBubble();
      toolCards[ev.id] = addToolCard(ev.name, ev.args);
    } else if (ev.t === "confirm") {
      const card = toolCards[ev.id];
      if (card) showConfirmButtons(card, ev.confirm_id, ev.args);
    } else if (ev.t === "tool_end") {
      const card = toolCards[ev.id];
      if (card) setToolStatus(card, ev.status, ev.result);
    }
  };

  try {
    const res = await fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ model: modelSelect.value, messages: history, session_id: currentSessionId }),
    });

    const recalled = parseInt(res.headers.get("X-Recalled") || "0", 10);
    if (recalled > 0) {
      const chip = document.createElement("div");
      chip.className = "recall-chip";
      chip.textContent = `🧠 ${recalled} ${recalled === 1 ? "memory" : "memories"} recalled`;
      messagesEl.insertBefore(chip, assistantEl);
    }

    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    const splitter = createSentenceSplitter();
    let buf = "";

    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      buf += decoder.decode(value, { stream: true });
      const lines = buf.split("\n");
      buf = lines.pop();
      for (const line of lines) {
        if (line.trim()) handleEvent(JSON.parse(line));
      }
      messagesEl.scrollTop = messagesEl.scrollHeight;
      splitter.feed(full);
    }
    if (buf.trim()) handleEvent(JSON.parse(buf));

    splitter.flushRemainder(full);
    finalizeBubble();
    history.push({ role: "assistant", content: full });
    await persistSession();
  } catch (err) {
    if (!assistantEl) assistantEl = addBubble("assistant", "");
    assistantEl.classList.remove("pending");
    assistantEl.textContent = `Error: ${err.message}`;
  } finally {
    sendBtn.disabled = false;
    inputEl.focus();
  }
}

sendBtn.addEventListener("click", send);
inputEl.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey) {
    e.preventDefault();
    send();
  }
});
clearBtn.addEventListener("click", () => {
  clearChatUI();
  persistSession();
});

loadModels();
