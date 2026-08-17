// A small Markdown subset, enough for what a chat model actually emits:
// fenced code, headings, lists, blockquotes, rules, and inline emphasis.
//
// Not a spec-compliant parser and not trying to be - the whole point of doing
// this by hand is to avoid vendoring a 40 KB library for the ten constructs
// that show up in practice. Anything unrecognized falls through as plain text,
// which is the correct failure mode: a stray character beats a broken render.
//
// Safety: the source is HTML-escaped *before* any pattern runs, so the only
// tags in the output are the ones this file writes. Link hrefs are the one
// place model-controlled text reaches an attribute, so they are scheme-checked.

// Private-use code points. They cannot occur in escaped HTML and escapeHtml
// passes them through untouched, so a placeholder can never collide with real
// text the way a printable marker would.
const HOLD_A = "";
const HOLD_B = "";
const HOLD_RE = new RegExp(HOLD_A + "(\\d+)" + HOLD_B, "g");
const FENCE_RE = new RegExp("^" + HOLD_A + "F(\\d+)" + HOLD_B + "$");

function escapeHtml(text) {
  const div = document.createElement("div");
  div.textContent = text;
  return div.innerHTML;
}

// Only schemes that cannot execute. A model that emits `javascript:` - whether
// echoing a page it fetched or being steered - must not get a working link.
function safeHref(url) {
  const trimmed = url.trim();
  return /^(https?:|mailto:)/i.test(trimmed) ? trimmed : "#";
}

function renderInline(text) {
  // Code spans and links are parked behind placeholders before the emphasis
  // rules run: a backticked `**` must stay literal, and a URL full of
  // underscores must not come out italicized.
  const held = [];
  const hold = (html) => {
    held.push(html);
    return HOLD_A + (held.length - 1) + HOLD_B;
  };

  const out = text
    .replace(/`([^`\n]+)`/g, (_, code) => hold("<code>" + code + "</code>"))
    .replace(/\[([^\]]+)\]\(([^)\s]+)\)/g, (_, label, url) =>
      hold(`<a href="${safeHref(url)}" target="_blank" rel="noopener noreferrer">${label}</a>`)
    )
    .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
    .replace(/__([^_]+)__/g, "<strong>$1</strong>")
    .replace(/~~([^~]+)~~/g, "<del>$1</del>")
    // Bold has already consumed its markers, so a surviving single * is emphasis.
    .replace(/\*([^*\n]+)\*/g, "<em>$1</em>")
    // Underscores only at word boundaries, or snake_case identifiers get mangled.
    .replace(/(^|[\s(])_([^_\n]+)_(?=[\s).,!?:;]|$)/g, "$1<em>$2</em>");

  return out.replace(HOLD_RE, (_, i) => held[i]);
}

function renderMarkdownLite(text) {
  // Fences come out whole before anything else touches the string: their
  // contents are code, not markup, and must survive every rule below.
  const fences = [];
  const withoutFences = text.replace(/```(\w*)\n?([\s\S]*?)```/g, (_, lang, code) => {
    fences.push({ lang, code });
    return "\n" + HOLD_A + "F" + (fences.length - 1) + HOLD_B + "\n";
  });

  const lines = escapeHtml(withoutFences).split("\n");
  const html = [];
  let listTag = null; // "ul" or "ol" while a list is open
  let paragraph = [];

  const closeParagraph = () => {
    if (paragraph.length) {
      html.push("<p>" + paragraph.join("<br>") + "</p>");
      paragraph = [];
    }
  };
  const closeList = () => {
    if (listTag) {
      html.push("</" + listTag + ">");
      listTag = null;
    }
  };
  const closeAll = () => {
    closeParagraph();
    closeList();
  };

  for (const line of lines) {
    const fence = line.match(FENCE_RE);
    if (fence) {
      closeAll();
      const { lang, code } = fences[fence[1]];
      const cls = lang ? ` class="language-${lang}"` : "";
      html.push(`<pre><code${cls}>${escapeHtml(code)}</code></pre>`);
      continue;
    }

    if (!line.trim()) {
      closeAll();
      continue;
    }

    const heading = line.match(/^(#{1,4})\s+(.*)$/);
    if (heading) {
      closeAll();
      // The app owns h1, so a model's "#" starts at h2 and never outranks it.
      const level = heading[1].length + 1;
      html.push(`<h${level}>${renderInline(heading[2])}</h${level}>`);
      continue;
    }

    if (/^\s*(-{3,}|\*{3,}|_{3,})\s*$/.test(line)) {
      closeAll();
      html.push("<hr>");
      continue;
    }

    // "&gt;" because the line is already escaped by this point.
    const quote = line.match(/^\s*&gt;\s?(.*)$/);
    if (quote) {
      closeAll();
      html.push(`<blockquote>${renderInline(quote[1])}</blockquote>`);
      continue;
    }

    const bullet = line.match(/^\s*[-*+]\s+(.*)$/);
    const numbered = line.match(/^\s*\d+[.)]\s+(.*)$/);
    if (bullet || numbered) {
      const wanted = bullet ? "ul" : "ol";
      closeParagraph();
      if (listTag !== wanted) {
        closeList();
        html.push("<" + wanted + ">");
        listTag = wanted;
      }
      html.push(`<li>${renderInline((bullet || numbered)[1])}</li>`);
      continue;
    }

    closeList();
    paragraph.push(renderInline(line));
  }

  closeAll();
  return html.join("");
}

function addCopyButtons(container) {
  container.querySelectorAll("pre").forEach((pre) => {
    if (pre.querySelector(".copy-btn")) return;
    const btn = document.createElement("button");
    btn.className = "copy-btn";
    btn.textContent = "Copy";
    btn.addEventListener("click", () => {
      navigator.clipboard.writeText(pre.querySelector("code").textContent);
      btn.textContent = "Copied";
      setTimeout(() => (btn.textContent = "Copy"), 1500);
    });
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
