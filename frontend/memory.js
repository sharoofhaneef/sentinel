const memoryBtn = document.getElementById("memory-btn");
const memoryPanel = document.getElementById("memory-panel");
const memoryCloseBtn = document.getElementById("memory-close");
const memoryListEl = document.getElementById("memory-list");
const memoryWarningEl = document.getElementById("memory-warning");
const memoryAddRow = document.getElementById("memory-add");
const memoryAddInput = document.getElementById("memory-add-input");
const memoryAddBtn = document.getElementById("memory-add-btn");
const memoryToastEl = document.getElementById("memory-toast");

let memoryKind = "profile";
let toastTimer = null;

function renderEmpty() {
  const empty = document.createElement("div");
  empty.className = "memory-empty";
  empty.textContent = "Nothing here yet.";
  memoryListEl.appendChild(empty);
}

async function refreshMemories() {
  if (memoryPanel.hidden) return;
  memoryListEl.innerHTML = "";
  if (memoryKind === "reminders") {
    memoryWarningEl.hidden = true;
    memoryAddRow.hidden = true;
    const res = await fetch("/api/reminders");
    const items = await res.json();
    if (items.length === 0) return renderEmpty();
    for (const r of items) memoryListEl.appendChild(renderReminderItem(r));
    return;
  }
  const res = await fetch(`/api/memories?kind=${memoryKind}`);
  const data = await res.json();
  memoryWarningEl.hidden = data.embedding_ready;
  memoryAddRow.hidden = memoryKind === "episode";
  if (data.memories.length === 0) return renderEmpty();
  for (const m of data.memories) memoryListEl.appendChild(renderMemoryItem(m));
}

function renderReminderItem(r) {
  const item = document.createElement("div");
  item.className = "memory-item";

  const content = document.createElement("div");
  content.className = "memory-content";
  content.textContent = `${r.due_at} — ${r.text}`;
  item.appendChild(content);

  const actions = document.createElement("div");
  actions.className = "memory-actions";
  const del = document.createElement("button");
  del.textContent = "×";
  del.title = "Cancel reminder";
  del.addEventListener("click", async () => {
    await fetch(`/api/reminders/${r.id}`, { method: "DELETE" });
    refreshMemories();
  });
  actions.appendChild(del);
  item.appendChild(actions);
  return item;
}

function renderMemoryItem(m) {
  const item = document.createElement("div");
  item.className = "memory-item";

  const content = document.createElement("div");
  content.className = "memory-content";
  content.textContent = m.content;
  item.appendChild(content);

  const actions = document.createElement("div");
  actions.className = "memory-actions";

  const edit = document.createElement("button");
  edit.textContent = "✎";
  edit.title = "Edit";
  edit.addEventListener("click", () => {
    const textarea = document.createElement("textarea");
    textarea.value = m.content;
    textarea.rows = 3;
    item.replaceChild(textarea, content);
    edit.textContent = "✓";
    edit.title = "Save";
    edit.onclick = async () => {
      await fetch(`/api/memories/${m.id}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ content: textarea.value }),
      });
      refreshMemories();
    };
    textarea.focus();
  });
  actions.appendChild(edit);

  const del = document.createElement("button");
  del.textContent = "×";
  del.title = "Forget";
  del.addEventListener("click", async () => {
    await fetch(`/api/memories/${m.id}`, { method: "DELETE" });
    refreshMemories();
  });
  actions.appendChild(del);

  item.appendChild(actions);
  return item;
}

async function addMemory() {
  const content = memoryAddInput.value.trim();
  if (!content) return;
  memoryAddInput.value = "";
  await fetch("/api/memories", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ kind: memoryKind, content }),
  });
  refreshMemories();
}

memoryBtn.addEventListener("click", () => {
  memoryPanel.hidden = !memoryPanel.hidden;
  refreshMemories();
});
memoryCloseBtn.addEventListener("click", () => {
  memoryPanel.hidden = true;
});

for (const tab of document.querySelectorAll(".memory-tab")) {
  tab.addEventListener("click", () => {
    document.querySelector(".memory-tab.active")?.classList.remove("active");
    tab.classList.add("active");
    memoryKind = tab.dataset.kind;
    refreshMemories();
  });
}

memoryAddBtn.addEventListener("click", addMemory);
memoryAddInput.addEventListener("keydown", (e) => {
  if (e.key === "Enter") addMemory();
});

window.notifyMemorySaved = () => {
  memoryToastEl.textContent = "✦ memory saved";
  memoryToastEl.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => {
    memoryToastEl.hidden = true;
  }, 3000);
  refreshMemories();
};
