// RayuCode support chat: vanilla JS, no build step.
// Talks to POST /api/support-chat (NDJSON: sources -> delta... -> done | error).
"use strict";

(() => {
  const MAX_TURNS = 12;
  const MAX_TURN_CHARS = 2000;
  const MAX_TOTAL_CHARS = 8000;

  const meta = document.querySelector('meta[name="docs-site-base"]');
  const rawBase = meta ? meta.content.trim() : "";
  const DOCS_BASE = rawBase && !rawBase.startsWith("__") ? rawBase.replace(/\/+$/, "") : "https://rayucode.com";

  const $ = (id) => document.getElementById(id);
  const log = $("log");
  const empty = $("empty");
  const form = $("composer");
  const input = $("input");
  const send = $("send");
  const hint = $("hint");
  const shelf = $("shelf");

  const ERRORS = {
    invalid_request: "That message could not be sent. Keep each message under 2,000 characters.",
    forbidden_origin: "This page is not allowed to use the assistant. Open it from the RayuCode site.",
    rate_limited: "You have sent a lot of questions. Wait a moment and ask again.",
    not_configured: "The assistant is not set up on this server yet.",
    upstream_auth: "The assistant cannot reach its model right now. Try again later.",
    capacity: "The assistant is out of capacity right now. Try again later.",
    busy: "The assistant is busy. Ask again in a few seconds.",
    upstream: "The answer stopped before it finished. Ask again.",
    network: "Could not reach the server. Check your connection and ask again.",
  };

  /** Conversation sent to the API: [{role, content}]. */
  const history = [];
  let controller = null;

  // --- links -----------------------------------------------------------------

  function docHref(url) {
    if (/^https?:\/\//i.test(url)) return url;
    if (url.startsWith("/")) return DOCS_BASE + url;
    return null;
  }

  // --- the shelf -------------------------------------------------------------

  async function loadShelf() {
    try {
      const res = await fetch("/api/docs");
      if (!res.ok) return;
      const { documents } = await res.json();
      for (const doc of documents) {
        const li = document.createElement("li");
        const a = document.createElement("a");
        a.href = docHref(doc.source_url) || "#";
        a.target = "_blank";
        a.rel = "noopener";
        a.dataset.path = doc.source_url;
        const num = document.createElement("span");
        num.className = "num";
        num.textContent = (doc.slug.match(/^\d+/) || [""])[0];
        const title = document.createElement("span");
        title.textContent = doc.title;
        a.append(num, title);
        li.append(a);
        shelf.append(li);
      }
    } catch (_) {
      /* The shelf is a guide only; chat still works without it. */
    }
  }

  function markShelf(sources) {
    const cited = new Set(sources.map((s) => s.url.split("#")[0]));
    for (const a of shelf.querySelectorAll("a")) {
      a.classList.toggle("cited", cited.has(a.dataset.path));
    }
  }

  async function loadMode() {
    try {
      const res = await fetch("/api/health");
      if (!res.ok) return;
      const health = await res.json();
      if (health.llm_mode === "mock") {
        hint.textContent =
          "Demo mode: replies list the matching doc sections instead of a written answer. Enter to send.";
      }
    } catch (_) { /* keep the default hint */ }
  }

  // --- a small, safe Markdown renderer ---------------------------------------
  // Everything is escaped first; only the constructs below become markup.

  function esc(s) {
    return s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
  }

  function inline(text) {
    const codes = [];
    let s = text.replace(/`([^`\n]+)`/g, (_, c) => {
      codes.push(c);
      return `\u0000${codes.length - 1}\u0000`;
    });
    s = esc(s);
    s = s.replace(/\[([^\]\n]+)\]\(([^)\s]+)\)/g, (m, label, url) => {
      const href = docHref(url.replace(/&amp;/g, "&"));
      if (!href) return label;
      return `<a href="${esc(href)}" target="_blank" rel="noopener">${label}</a>`;
    });
    s = s.replace(/\*\*([^*\n]+)\*\*/g, "<strong>$1</strong>");
    s = s.replace(/(^|[^*\w])\*([^*\s][^*\n]*?)\*(?!\w)/g, "$1<em>$2</em>");
    s = s.replace(/\[(\d+(?:\s*,\s*\d+)*)\]/g, "<sup>[$1]</sup>");
    return s.replace(/\u0000(\d+)\u0000/g, (_, i) => `<code>${esc(codes[Number(i)])}</code>`);
  }

  function renderMarkdown(md) {
    const out = [];
    const lines = md.replace(/\r\n?/g, "\n").split("\n");
    let para = [];
    let list = null; // {tag, items}

    const flushPara = () => {
      if (para.length) out.push(`<p>${inline(para.join(" "))}</p>`);
      para = [];
    };
    const flushList = () => {
      if (list) out.push(`<${list.tag}>${list.items.map((i) => `<li>${inline(i)}</li>`).join("")}</${list.tag}>`);
      list = null;
    };

    for (let i = 0; i < lines.length; i++) {
      const line = lines[i];
      const fence = line.match(/^\s*```\s*([\w+-]*)\s*$/);
      if (fence) {
        flushPara(); flushList();
        const code = [];
        i++;
        while (i < lines.length && !/^\s*```\s*$/.test(lines[i])) code.push(lines[i++]);
        const lang = fence[1] ? ` data-lang="${esc(fence[1])}"` : "";
        out.push(`<pre><code${lang}>${esc(code.join("\n"))}</code></pre>`);
        continue;
      }
      const heading = line.match(/^#{1,6}\s+(.*)$/);
      if (heading) {
        flushPara(); flushList();
        out.push(`<h3>${inline(heading[1])}</h3>`);
        continue;
      }
      const bullet = line.match(/^\s*[-*+]\s+(.*)$/);
      const numbered = line.match(/^\s*\d+[.)]\s+(.*)$/);
      if (bullet || numbered) {
        flushPara();
        const tag = bullet ? "ul" : "ol";
        if (!list || list.tag !== tag) { flushList(); list = { tag, items: [] }; }
        list.items.push((bullet || numbered)[1]);
        continue;
      }
      if (!line.trim()) { flushPara(); flushList(); continue; }
      if (list && /^\s{2,}\S/.test(line)) {
        list.items[list.items.length - 1] += " " + line.trim();
        continue;
      }
      flushList();
      para.push(line.trim());
    }
    flushPara(); flushList();
    return out.join("");
  }

  // --- conversation ----------------------------------------------------------

  /** The history the API will accept: ≤12 turns, ≤2,000 chars each, ≤8,000 total. */
  function requestMessages() {
    let msgs = history.map((m) => ({ role: m.role, content: m.content.slice(0, MAX_TURN_CHARS).trim() }))
      .filter((m) => m.content);
    const total = () => msgs.reduce((n, m) => n + m.content.length, 0);
    while (msgs.length > MAX_TURNS || (msgs.length > 1 && total() > MAX_TOTAL_CHARS)) msgs.shift();
    return msgs;
  }

  function addTurn(question) {
    if (empty) empty.remove();
    const turn = document.createElement("article");
    turn.className = "turn";
    const q = document.createElement("p");
    q.className = "question";
    q.textContent = question;
    const answer = document.createElement("div");
    answer.className = "answer pending";
    turn.append(q, answer);
    log.append(turn);
    turn.scrollIntoView({ block: "start", behavior: "smooth" });
    return { turn, answer };
  }

  function showSources(turn, sources) {
    if (!sources.length) return;
    const ul = document.createElement("ul");
    ul.className = "sources";
    ul.setAttribute("aria-label", "Sources");
    for (const s of sources) {
      const li = document.createElement("li");
      const a = document.createElement("a");
      a.href = docHref(s.url) || "#";
      a.target = "_blank";
      a.rel = "noopener";
      a.textContent = s.title;
      li.append(a);
      ul.append(li);
    }
    turn.append(ul);
  }

  function showError(answer, code, retryAfter) {
    let text = ERRORS[code] || ERRORS.upstream;
    if (code === "rate_limited" && retryAfter) {
      const secs = Number(retryAfter);
      if (secs > 0) text = `You have sent a lot of questions. Ask again in ${secs < 90 ? `${secs} seconds` : `${Math.ceil(secs / 60)} minutes`}.`;
    }
    const p = document.createElement("p");
    p.className = "notice";
    p.innerHTML = `<strong>Not answered.</strong> ${esc(text)}`;
    answer.append(p);
  }

  function setBusy(busy) {
    log.setAttribute("aria-busy", String(busy));
    send.dataset.mode = busy ? "stop" : "send";
    send.textContent = busy ? "Stop" : "Ask";
    send.type = busy ? "button" : "submit";
  }

  async function ask(question) {
    history.push({ role: "user", content: question });
    const { turn, answer } = addTurn(question);
    controller = new AbortController();
    setBusy(true);

    let text = "";
    let failed = false;
    let frame = 0;
    const paint = () => { frame = 0; answer.innerHTML = renderMarkdown(text); };

    try {
      const res = await fetch("/api/support-chat", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ messages: requestMessages() }),
        signal: controller.signal,
      });
      if (!res.ok || !res.body) {
        let code = "upstream";
        try { code = (await res.json()).error || code; } catch (_) { /* not JSON */ }
        failed = true;
        showError(answer, code, res.headers.get("retry-after"));
        return;
      }

      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      const handle = (line) => {
        if (!line.trim()) return;
        let event;
        try { event = JSON.parse(line); } catch (_) { return; }
        if (event.type === "sources") {
          showSources(turn, event.sources || []);
          markShelf(event.sources || []);
        } else if (event.type === "delta") {
          text += event.text;
          if (!frame) frame = requestAnimationFrame(paint);
        } else if (event.type === "error") {
          failed = true;
          if (frame) { cancelAnimationFrame(frame); paint(); }
          showError(answer, event.code);
        }
      };
      for (;;) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const lines = buffer.split("\n");
        buffer = lines.pop();
        lines.forEach(handle);
      }
      handle(buffer + decoder.decode());
    } catch (err) {
      if (err.name !== "AbortError") {
        failed = true;
        showError(answer, "network");
      }
    } finally {
      if (frame) cancelAnimationFrame(frame);
      if (text) answer.innerHTML = renderMarkdown(text);
      answer.classList.remove("pending");
      // Keep the answer in the history only if it completed cleanly.
      if (text && !failed) history.push({ role: "assistant", content: text });
      else history.pop();
      controller = null;
      setBusy(false);
      input.focus();
    }
  }

  // --- wiring ----------------------------------------------------------------

  function submit() {
    const question = input.value.trim();
    if (!question || controller) return;
    input.value = "";
    autosize();
    ask(question);
  }

  function autosize() {
    input.style.height = "auto";
    input.style.height = `${Math.min(input.scrollHeight, 192)}px`;
  }

  form.addEventListener("submit", (e) => { e.preventDefault(); submit(); });
  send.addEventListener("click", (e) => {
    if (controller) { e.preventDefault(); controller.abort(); }
  });
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); submit(); }
  });
  input.addEventListener("input", autosize);
  document.getElementById("starters").addEventListener("click", (e) => {
    const button = e.target.closest("button");
    if (!button) return;
    input.value = button.textContent;
    submit();
  });

  loadShelf();
  loadMode();
  input.focus();
})();
