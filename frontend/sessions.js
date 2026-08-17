const sessionListEl = document.getElementById("session-list");
const newChatBtn = document.getElementById("new-chat-btn");

let currentSessionId = null;

async function renderSessionList() {
  const sessions = await (await fetch("/api/sessions")).json();
  sessionListEl.innerHTML = "";

  if (sessions.length === 0) {
    const empty = document.createElement("div");
    empty.className = "memory-empty";
    empty.textContent = "No conversations yet.";
    sessionListEl.appendChild(empty);
    return;
  }

  for (const s of sessions) {
    const item = document.createElement("div");
    item.className = "session-item" + (s.id === currentSessionId ? " active" : "");
    item.dataset.id = s.id;

    const title = document.createElement("span");
    title.className = "session-title";
    title.textContent = s.title || "New chat";
    item.appendChild(title);

    const del = document.createElement("button");
    del.className = "session-delete";
    del.title = "Delete conversation";
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("class", "icon");
    const use = document.createElementNS("http://www.w3.org/2000/svg", "use");
    use.setAttribute("href", "#i-trash");
    svg.appendChild(use);
    del.appendChild(svg);
    del.addEventListener("click", async (e) => {
      e.stopPropagation();
      await fetch(`/api/sessions/${s.id}`, { method: "DELETE" });
      if (currentSessionId === s.id) {
        currentSessionId = null;
        clearChatUI();
      }
      renderSessionList();
    });
    item.appendChild(del);

    item.addEventListener("click", () => {
      loadSession(s.id);
      closeDrawers();
    });
    sessionListEl.appendChild(item);
  }
}

async function loadSession(id) {
  const res = await fetch(`/api/sessions/${id}`);
  if (!res.ok) return;
  const session = await res.json();
  currentSessionId = session.id;
  history = session.messages;
  if (session.model) modelSelect.value = session.model;
  renderHistory(history);
  renderSessionList();
}

async function ensureSession() {
  if (currentSessionId) return currentSessionId;
  const res = await fetch("/api/sessions", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ model: modelSelect.value }),
  });
  const session = await res.json();
  currentSessionId = session.id;
  renderSessionList();
  return currentSessionId;
}

// The first user message is the best title, but it is not always there: a daily
// greeting arrives before anyone has typed anything, and titling that session
// "New chat" is how the sidebar filled up with rows that all looked identical.
function deriveTitle() {
  const first = history.find((m) => m.role === "user") || history[0];
  if (!first) return "New chat";
  const line = first.content.trim().split("\n")[0];
  return line.length > 44 ? line.slice(0, 44) + "…" : line || "New chat";
}

async function persistSession() {
  if (!currentSessionId) return;
  await fetch(`/api/sessions/${currentSessionId}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ title: deriveTitle(), model: modelSelect.value, messages: history }),
  });
  renderSessionList();
}

newChatBtn.addEventListener("click", () => {
  currentSessionId = null;
  clearChatUI();
  renderSessionList();
  closeDrawers();
  inputEl.focus();
});

renderSessionList();
