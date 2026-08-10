function escapeHtml(text) {
  const div = document.createElement("div");
  div.textContent = text;
  return div.innerHTML;
}

function renderMarkdownLite(text) {
  const fencePattern = /```(\w*)\n?([\s\S]*?)```/g;
  let html = "";
  let lastIndex = 0;
  let match;

  while ((match = fencePattern.exec(text)) !== null) {
    const [full, lang, code] = match;
    html += escapeHtml(text.slice(lastIndex, match.index)).replace(/\n/g, "<br>");
    const langClass = lang ? ` class="language-${lang}"` : "";
    html += `<pre><code${langClass}>${escapeHtml(code)}</code></pre>`;
    lastIndex = match.index + full.length;
  }
  html += escapeHtml(text.slice(lastIndex)).replace(/\n/g, "<br>");

  return html;
}

function addCopyButtons(container) {
  container.querySelectorAll("pre").forEach((pre) => {
    if (pre.querySelector(".copy-btn")) return;
    const btn = document.createElement("button");
    btn.className = "copy-btn";
    btn.textContent = "Copy";
    btn.addEventListener("click", () => {
      const code = pre.querySelector("code");
      navigator.clipboard.writeText(code.textContent);
      btn.textContent = "Copied!";
      setTimeout(() => (btn.textContent = "Copy"), 1500);
    });
    pre.style.position = "relative";
    pre.appendChild(btn);
  });
}

function renderRichMessage(container, text) {
  container.innerHTML = renderMarkdownLite(text);
  container.querySelectorAll("pre code").forEach((block) => {
    hljs.highlightElement(block);
  });
  addCopyButtons(container);
}
