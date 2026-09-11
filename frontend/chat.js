const messagesEl = document.getElementById("messages");
const inputEl = document.getElementById("input");
const sendBtn = document.getElementById("send-btn");
const clearBtn = document.getElementById("clear-btn");
const modelSelect = document.getElementById("model-select");
const emptyStateEl = document.getElementById("empty-state");

let history = [];

// ------------------------------------------------------------------ chrome --

// The agent's name is a config key, so the window title and the wordmark follow
// it rather than hard-coding "Sentinel" in two more places.
async function applyIdentity() {
  try {
    const conf = await (await fetch("/api/config")).json();
    const name = conf.agent_name || "Sentinel";
    document.title = name;
    document.getElementById("brand-name").textContent = name;
    document.querySelector("#empty-state h1").textContent = name;
  } catch {
    /* the name is cosmetic; a failed config read must not stop the app */
  }
}

async function loadModels() {
  const data = await (await fetch("/api/models")).json();
  const models = data.models || [];
  modelSelect.innerHTML = "";
  // "auto" is not an Ollama model - the backend resolves it per turn.
  const auto = document.createElement("option");
  auto.value = "auto";
  auto.textContent = "Auto";
  modelSelect.appendChild(auto);
  for (const m of models) {
    const opt = document.createElement("option");
    opt.value = m.name;
    opt.textContent = `${m.name} · ${(m.size / 1e9).toFixed(1)}GB`;
    modelSelect.appendChild(opt);
  }
  const names = ["auto", ...models.map((m) => m.name)];
  const remembered = localStorage.getItem("selectedModel");
  const preferred =
    names.find((n) => n === remembered) || names.find((n) => n.startsWith("qwen2.5-coder"));
  if (preferred) modelSelect.value = preferred;
}

modelSelect.addEventListener("change", () => {
  localStorage.setItem("selectedModel", modelSelect.value);
});

// ---------------------------------------------------------------- messages --

// Only follow the stream when the reader is already at the bottom. Yanking the
// viewport back down while someone is scrolled up reading is the single most
// irritating thing a streaming chat UI can do.
function atBottom() {
  return messagesEl.scrollHeight - messagesEl.scrollTop - messagesEl.clientHeight < 120;
}

function scrollToBottom(force = false) {
  if (force || atBottom()) messagesEl.scrollTop = messagesEl.scrollHeight;
}

function showEmptyState(show) {
  if (show && !emptyStateEl.isConnected) messagesEl.appendChild(emptyStateEl);
  else if (!show && emptyStateEl.isConnected) emptyStateEl.remove();
}

function addBubble(role, text) {
  showEmptyState(false);
  const div = document.createElement("div");
  div.className = `msg ${role}`;
  div.textContent = text;
  messagesEl.appendChild(div);
  scrollToBottom();
  return div;
}

function addRouteBadge(tier, model, before) {
  const badge = document.createElement("div");
  badge.className = "route-badge";
  const how = tier === "small" ? "Answered by the small model" : "Answered by the full model";
  badge.textContent = `${how} · ${model}`;
  // insertBefore(node, null) appends, which is the right fallback when the
  // pending bubble is already gone.
  messagesEl.insertBefore(badge, before);
  return badge;
}

function clearChatUI() {
  history = [];
  messagesEl.innerHTML = "";
  showEmptyState(true);
}

function renderHistory(messages) {
  messagesEl.innerHTML = "";
  if (messages.length === 0) {
    showEmptyState(true);
    return;
  }
  for (const m of messages) {
    const el = addBubble(m.role, m.role === "assistant" ? "" : m.content);
    if (m.role === "assistant") renderRichMessage(el, m.content);
  }
  scrollToBottom(true);
}

// ------------------------------------------------------------- tool cards ---

function summarizeArgs(args) {
  const s = Object.values(args || {}).map(String).join(", ");
  return s.length > 80 ? s.slice(0, 80) + "…" : s;
}

function addToolCard(name, args, parent) {
  showEmptyState(false);
  const card = document.createElement("div");
  card.className = "tool-card";

  const head = document.createElement("div");
  head.className = "tool-head";
  const label = document.createElement("span");
  label.className = "tool-name";
  const argsText = summarizeArgs(args);
  label.textContent = name + (argsText ? "(" + argsText + ")" : "()");
  head.appendChild(label);
  const status = document.createElement("span");
  status.className = "tool-status";
  status.textContent = "running";
  head.appendChild(status);
  card.appendChild(head);

  (parent || messagesEl).appendChild(card);
  scrollToBottom();
  return card;
}

// --------------------------------------------------------------- activity ---

// A personal assistant showing `web_search(current weather)` and twenty lines of
// scraped links is showing its homework, not answering. The tool cards still
// exist - they are the audit trail, and the confirmation gate is rendered on one
// of them - but during a turn they collapse to a single animated line, and
// afterwards to one muted summary the user can open when something looks wrong.

const PHASES = {
  web_search: "Searching the web",
  read_file: "Reading a file",
  list_dir: "Looking through your files",
  search_files: "Searching your files",
  run_command: "Running a command",
  write_file: "Writing a file",
  open_path: "Opening it",
  remember: "Saving that to memory",
  set_reminder: "Setting a reminder",
  list_reminders: "Checking your reminders",
  cancel_reminder: "Cancelling that reminder",
};

function phaseFor(name, args) {
  // The host is the informative half of a fetch - "Reading bbc.co.uk" tells you
  // where the answer is about to come from, which a bare verb does not.
  if (name === "fetch_url") {
    try {
      return "Reading " + new URL(args.url).hostname.replace(/^www\./, "");
    } catch {
      return "Reading the page";
    }
  }
  return PHASES[name] || "Working";
}

function createAgentRun() {
  showEmptyState(false);
  const el = document.createElement("div");
  el.className = "agent-run";

  const activity = document.createElement("div");
  activity.className = "agent-activity";
  const reactor = createReactor(16);
  reactor.classList.add("working");
  const phaseEl = document.createElement("span");
  phaseEl.className = "activity-phase";
  activity.append(reactor, phaseEl);

  const toggle = document.createElement("button");
  toggle.className = "trace-toggle";
  toggle.hidden = true;
  toggle.addEventListener("click", () => el.classList.toggle("open"));

  const trace = document.createElement("div");
  trace.className = "tool-trace";

  el.append(activity, toggle, trace);
  messagesEl.appendChild(el);

  return {
    el,
    trace,
    steps: [],
    setPhase(text) {
      phaseEl.textContent = text + "…";
    },
    // The gate is the one moment the trace must be visible: the user is being
    // asked to approve something, and approving what you cannot see is the
    // failure the confirmation card exists to prevent.
    open() {
      el.classList.add("open");
    },
    close() {
      el.classList.remove("open");
    },
    finish() {
      activity.remove();
      if (!this.steps.length) {
        el.remove();
        return;
      }
      const n = this.steps.length;
      toggle.hidden = false;
      toggle.textContent = `${n} step${n === 1 ? "" : "s"} · ${[...new Set(this.steps)].join(", ")}`;
    },
  };
}

function showPolicy(card, policy) {
  // What the policy resolved the command string to, read straight off the
  // decision that allowed it. Reading a shell string is how obfuscation wins;
  // reading "this starts git.exe, from this path" is a much smaller judgement,
  // and it is the one the user is actually being asked to make.
  const lines = (policy.commands || []).map((c) =>
    c.kind === "cmdlet" ? `${c.name} (PowerShell cmdlet)` : `${c.name} -> ${c.path}`
  );
  if (policy.cwd) lines.push(`working directory: ${policy.cwd}`);
  for (const note of policy.notes || []) lines.push(`! ${note}`);
  if (!lines.length) return;

  const block = document.createElement("div");
  block.className = "tool-policy";
  block.textContent = `Starts:\n${lines.join("\n")}`;
  card.appendChild(block);
}

function showConfirmButtons(card, confirmId, args, policy, scopeable, onDecided) {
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
  if (policy) showPolicy(card, policy);

  const row = document.createElement("div");
  row.className = "tool-confirm";
  const note = document.createElement("span");
  note.textContent = "Allow this?";
  row.appendChild(note);

  // "For this chat" is only offered where the server will honour it - the
  // read-only web tools. Anything that acts on the machine stays per-call,
  // because a standing grant there approves a command nobody has seen yet.
  const choices = scopeable
    ? [["Deny", false, "once"], ["Allow once", true, "once"], ["Allow for this chat", true, "session"]]
    : [["Deny", false, "once"], ["Allow", true, "once"]];

  for (const [label, approved, scope] of choices) {
    const btn = document.createElement("button");
    btn.textContent = label;
    btn.className = approved ? "confirm-allow" : "confirm-deny";
    if (scope === "session") btn.classList.add("confirm-session");
    btn.addEventListener("click", async () => {
      row.querySelectorAll("button").forEach((b) => (b.disabled = true));
      await fetch("/api/tools/confirm", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ confirm_id: confirmId, approved, scope }),
      });
      if (onDecided) onDecided();
    });
    row.appendChild(btn);
  }
  card.appendChild(row);
  scrollToBottom();
}

function setToolStatus(card, status, result) {
  const statusEl = card.querySelector(".tool-status");
  statusEl.textContent = status === "ok" ? "done" : status === "denied" ? "denied" : "failed";
  statusEl.className = `tool-status ${status}`;
  card.querySelector(".tool-confirm")?.remove();
  card.querySelector(".tool-args")?.remove();
  card.querySelector(".tool-policy")?.remove();
  if (result) {
    const box = document.createElement("div");
    box.className = "tool-result";
    box.textContent = result;
    card.appendChild(box);
  }
}

// ----------------------------------------------------------------- sending --

// `scrollbar-gutter: stable both-edges` reserves real layout width in WebView2,
// so the message column is narrower than its container by exactly that much.
// The composer has no scrollbar and would otherwise sit wider than the text
// above it; publishing the measured width lets the CSS match the two.
function syncScrollbarWidth() {
  const reserved = messagesEl.offsetWidth - messagesEl.clientWidth;
  document.documentElement.style.setProperty("--sbw", reserved + "px");
}

function autosize() {
  inputEl.style.height = "auto";
  inputEl.style.height = Math.min(inputEl.scrollHeight, 200) + "px";
  sendBtn.disabled = !inputEl.value.trim();
}

async function send() {
  const text = inputEl.value.trim();
  if (!text || sendBtn.dataset.busy === "1") return;

  sendBtn.dataset.busy = "1";
  sendBtn.disabled = true;
  await ensureSession();

  inputEl.value = "";
  autosize();

  history.push({ role: "user", content: text });
  addBubble("user", text);

  let assistantEl = addBubble("assistant", "");
  assistantEl.classList.add("pending");

  const toolCards = {};
  let run = null;    // the activity block for this turn, created on first tool use
  let full = "";     // all visible text, cumulative - what the voice splitter eats
  let segText = "";  // text in the current bubble (a tool card ends a bubble)

  const ensureRun = () => {
    if (!run) {
      finalizeBubble();
      run = createAgentRun();
    }
    return run;
  };

  const endRun = () => {
    setWorking(false);
    if (run) run.finish();
    run = null;
  };

  const finalizeBubble = () => {
    if (!assistantEl) return;
    assistantEl.classList.remove("pending");
    if (segText) renderRichMessage(assistantEl, segText);
    else assistantEl.remove();
    assistantEl = null;
  };

  const handleEvent = (ev) => {
    if (ev.t === "route") {
      addRouteBadge(ev.tier, ev.model, assistantEl);
    } else if (ev.t === "text") {
      if (!assistantEl) {
        if (run) run.setPhase("Composing the answer");
        assistantEl = addBubble("assistant", "");
        assistantEl.classList.add("pending");
        segText = "";
      }
      segText += ev.d;
      full += ev.d;
      assistantEl.textContent = segText;
    } else if (ev.t === "tool_start") {
      const r = ensureRun();
      setWorking(true);
      r.steps.push(ev.name);
      r.setPhase(phaseFor(ev.name, ev.args));
      toolCards[ev.id] = addToolCard(ev.name, ev.args, r.trace);
    } else if (ev.t === "confirm") {
      const card = toolCards[ev.id];
      if (card) {
        // Waiting on a person is not the agent working, and the trace has to be
        // open or the user would be approving something they cannot see.
        if (run) {
          run.setPhase("Waiting for you");
          run.open();
        }
        showConfirmButtons(card, ev.confirm_id, ev.args, ev.policy, ev.scopeable, () => {
          if (run) {
            run.close();
            run.setPhase("Working");
          }
        });
      }
    } else if (ev.t === "tool_end") {
      const card = toolCards[ev.id];
      if (card) setToolStatus(card, ev.status, ev.result);
    }
  };

  try {
    const res = await fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        model: modelSelect.value,
        messages: history,
        session_id: currentSessionId,
      }),
    });

    const recalled = parseInt(res.headers.get("X-Recalled") || "0", 10);
    if (recalled > 0) {
      const chip = document.createElement("div");
      chip.className = "recall-chip";
      chip.textContent = `Recalled ${recalled} ${recalled === 1 ? "memory" : "memories"}`;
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
      scrollToBottom();
      splitter.feed(full);
    }
    if (buf.trim()) handleEvent(JSON.parse(buf));

    splitter.flushRemainder(full);
    endRun();
    finalizeBubble();
    history.push({ role: "assistant", content: full });
    await persistSession();
  } catch (err) {
    endRun();
    if (!assistantEl) assistantEl = addBubble("assistant", "");
    assistantEl.classList.remove("pending");
    assistantEl.textContent = `Something went wrong: ${err.message}`;
  } finally {
    sendBtn.dataset.busy = "0";
    autosize();
    inputEl.focus();
  }
}

sendBtn.addEventListener("click", send);
inputEl.addEventListener("input", autosize);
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

for (const card of document.querySelectorAll(".empty-card")) {
  card.addEventListener("click", () => {
    inputEl.value = card.dataset.prompt;
    autosize();
    send();
  });
}

window.addEventListener("resize", syncScrollbarWidth);

applyIdentity();
loadModels();
autosize();
syncScrollbarWidth();
