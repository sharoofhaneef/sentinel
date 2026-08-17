// The memory drawer: what the agent knows about you, and what it is waiting to
// tell you. Opening and closing is drawers.js's job; this file only fills it.

const memoryListEl = document.getElementById("memory-list");
const memoryWarningEl = document.getElementById("memory-warning");
const memoryAddRow = document.getElementById("memory-add");
const memoryAddInput = document.getElementById("memory-add-input");
const memoryAddBtn = document.getElementById("memory-add-btn");
const memoryToastEl = document.getElementById("memory-toast");

let memoryKind = "profile";
let toastTimer = null;

const EMPTY_TEXT = {
  profile: "Nothing about you yet. It fills in as you talk.",
  fact: "No facts learned yet.",
  episode: "No past conversations summarized yet.",
  reminders: "No reminders pending.",
};

function iconButton(symbol, title, className) {
  const btn = document.createElement("button");
  btn.title = title;
  if (className) btn.className = className;
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("class", "icon");
  const use = document.createElementNS("http://www.w3.org/2000/svg", "use");
  use.setAttribute("href", `#${symbol}`);
  svg.appendChild(use);
  btn.appendChild(svg);
  return btn;
}

function renderEmpty() {
  const empty = document.createElement("div");
  empty.className = "memory-empty";
  empty.textContent = EMPTY_TEXT[memoryKind] || "Nothing here yet.";
  memoryListEl.appendChild(empty);
}

// "Today 17:30" reads faster than a raw ISO timestamp, which is what a reminder
// row is actually asking: is this soon?
function formatDue(iso) {
  const due = new Date(iso);
  if (Number.isNaN(due.getTime())) return iso;
  const time = due.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  const today = new Date();
  const sameDay = due.toDateString() === today.toDateString();
  if (sameDay) return `Today ${time}`;
  return `${due.toLocaleDateString([], { weekday: "short", day: "numeric", month: "short" })} ${time}`;
}

async function refreshMemories() {
  if (!isDrawerOpen("memory-drawer")) return;
  memoryListEl.innerHTML = "";

  if (memoryKind === "reminders") {
    memoryWarningEl.hidden = true;
    memoryAddRow.hidden = true;
    const items = await (await fetch("/api/reminders")).json();
    if (items.length === 0) return renderEmpty();
    for (const r of items) memoryListEl.appendChild(renderReminderItem(r));
    return;
  }

  const data = await (await fetch(`/api/memories?kind=${memoryKind}`)).json();
  memoryWarningEl.hidden = data.embedding_ready;
  // Episodes are written by the extraction worker, so there is nothing sensible
  // for a person to type into this box while that tab is showing.
  memoryAddRow.hidden = memoryKind === "episode";
  if (data.memories.length === 0) return renderEmpty();
  for (const m of data.memories) memoryListEl.appendChild(renderMemoryItem(m));
}

function renderReminderItem(r) {
  const item = document.createElement("div");
  item.className = "memory-item";

  const content = document.createElement("div");
  content.className = "memory-content";
  const due = document.createElement("span");
  due.className = "memory-due";
  due.textContent = formatDue(r.due_at);
  content.appendChild(due);
  content.appendChild(document.createTextNode(r.text));
  item.appendChild(content);

  const actions = document.createElement("div");
  actions.className = "memory-actions";
  const cancel = iconButton("i-trash", "Cancel reminder", "forget");
  cancel.addEventListener("click", async () => {
    await fetch(`/api/reminders/${r.id}`, { method: "DELETE" });
    refreshMemories();
  });
  actions.appendChild(cancel);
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

  const edit = iconButton("i-edit", "Edit");
  edit.addEventListener("click", () => {
    const textarea = document.createElement("textarea");
    textarea.value = m.content;
    textarea.rows = 3;
    item.replaceChild(textarea, content);
    edit.replaceChildren(...iconButton("i-check", "Save").childNodes);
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

  const forget = iconButton("i-trash", "Forget this", "forget");
  forget.addEventListener("click", async () => {
    await fetch(`/api/memories/${m.id}`, { method: "DELETE" });
    refreshMemories();
  });
  actions.appendChild(forget);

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

document.addEventListener("drawer:open", (e) => {
  if (e.detail === "memory-drawer") refreshMemories();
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

// Called by hardware.js when the extraction worker's saved count goes up.
window.notifyMemorySaved = () => {
  memoryToastEl.textContent = "Memory saved";
  memoryToastEl.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => {
    memoryToastEl.hidden = true;
  }, 3000);
  refreshMemories();
};
