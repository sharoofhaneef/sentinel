const sessionListEl = document.getElementById("session-list");
const newChatBtn = document.getElementById("new-chat-btn");

let currentSessionId = null;

async function fetchSessions() {
  const res = await fetch("/api/sessions");
  return res.json();
}

async function renderSessionList() {
  const sessions = await fetchSessions();
  sessionListEl.innerHTML = "";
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
    del.textContent = "×";
    del.title = "Delete session";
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

    item.addEventListener("click", () => loadSession(s.id));
    sessionListEl.appendChild(item);
  }
}

async function loadSession(id) {
  const res = await fetch(`/api/sessions/${id}`);
  if (!res.ok) return;
  const session = await res.json();
  currentSessionId = session.id;
  history = session.messages;
  if (session.model) {
    modelSelect.value = session.model;
  }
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

async function persistSession() {
  if (!currentSessionId) return;
  const title = history.find((m) => m.role === "user")?.content.slice(0, 40) || "New chat";
  await fetch(`/api/sessions/${currentSessionId}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ title, model: modelSelect.value, messages: history }),
  });
  renderSessionList();
}

newChatBtn.addEventListener("click", () => {
  currentSessionId = null;
  clearChatUI();
  renderSessionList();
});

renderSessionList();
