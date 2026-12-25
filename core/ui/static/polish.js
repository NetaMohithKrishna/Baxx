/* Baxx Phase 2 UI Polish (vanilla JS, zero build step, zero extra SSE sockets). */
(function () {
  "use strict";

  const THEME_KEY = "baxx_ui_theme";

  function applyTheme(theme) {
    const t = theme === "light" ? "light" : "dark";
    document.documentElement.setAttribute("data-theme", t);
    try { localStorage.setItem(THEME_KEY, t); } catch (e) {}
    const btn = document.getElementById("btn-theme-toggle");
    if (btn) btn.textContent = t === "light" ? "Theme: Light" : "Theme: Dark";
  }

  function initTheme() {
    let saved = "";
    try { saved = localStorage.getItem(THEME_KEY) || ""; } catch (e) {}
    if (!saved && window.matchMedia && window.matchMedia("(prefers-color-scheme: light)").matches) {
      saved = "light";
    }
    applyTheme(saved || "dark");

    const right = document.querySelector(".topbar-right");
    if (right && !document.getElementById("btn-theme-toggle")) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.id = "btn-theme-toggle";
      btn.className = "btn";
      btn.style.cssText = "padding:4px 10px;font-size:0.78rem;";
      btn.title = "Toggle Light / Dark theme";
      btn.onclick = () => {
        const cur = document.documentElement.getAttribute("data-theme");
        applyTheme(cur === "light" ? "dark" : "light");
      };
      right.prepend(btn);
      applyTheme(document.documentElement.getAttribute("data-theme") || "dark");
    }
  }

  function attachCodeCopyButtons(root) {
    if (!root || !root.querySelectorAll) return;
    root.querySelectorAll("pre").forEach((pre) => {
      if (pre.parentElement && pre.parentElement.classList.contains("baxx-code-wrap")) return;
      const code = pre.querySelector("code");
      if (!code) return;
      const wrap = document.createElement("div");
      wrap.className = "baxx-code-wrap";
      pre.parentNode.insertBefore(wrap, pre);
      wrap.appendChild(pre);
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "baxx-copy-code";
      btn.textContent = "Copy";
      btn.onclick = async () => {
        try {
          await navigator.clipboard.writeText(code.textContent || "");
          btn.textContent = "Copied";
          setTimeout(() => { btn.textContent = "Copy"; }, 1200);
        } catch (e) {
          btn.textContent = "Failed";
          setTimeout(() => { btn.textContent = "Copy"; }, 1200);
        }
      };
      wrap.appendChild(btn);
    });
  }

  function renderToolCallCard(name, opts) {
    const info = opts || {};
    const details = document.createElement("details");
    details.className = "baxx-tool-card";
    const summary = document.createElement("summary");
    const status = info.ok === false ? "[error]" : "[ok]";
    const ms = typeof info.duration_ms === "number" ? ` · ${Math.round(info.duration_ms)} ms` : "";
    summary.innerHTML = "";
    const left = document.createElement("span");
    left.textContent = `[tool] ${name || "tool"}${ms}`;
    const right = document.createElement("span");
    right.textContent = status;
    right.style.opacity = "0.8";
    summary.appendChild(left);
    summary.appendChild(right);
    details.appendChild(summary);
    const body = document.createElement("pre");
    body.textContent = JSON.stringify({ args: info.args || {}, result: info.result || null }, null, 2);
    details.appendChild(body);
    return details;
  }

  function initStagePill() {
    const bar = document.getElementById("chat-live-status");
    const phase = document.getElementById("chat-phase-text");
    if (!bar || !phase || document.getElementById("baxx-stage-pill")) return;
    const pill = document.createElement("span");
    pill.id = "baxx-stage-pill";
    pill.className = "baxx-stage-pill";
    pill.textContent = "idle";
    bar.prepend(pill);

    const syncStage = () => {
      const txt = (phase.textContent || "").toLowerCase();
      if (/tool|mcp|search|browser|rag|fetch/.test(txt)) pill.textContent = "tool";
      else if (/route|intent|think|plan/.test(txt)) pill.textContent = "routing";
      else if (/generat|stream|continu|writ/.test(txt)) pill.textContent = "generating";
      else pill.textContent = bar.classList.contains("show") ? "routing" : "idle";
      pill.classList.toggle("active", bar.classList.contains("show"));
    };
    const obs = new MutationObserver(syncStage);
    obs.observe(phase, { childList: true, characterData: true, subtree: true });
    obs.observe(bar, { attributes: true, attributeFilter: ["class"] });
    syncStage();
  }

  function initPaletteAndShortcuts() {
    const backdrop = document.createElement("div");
    backdrop.id = "baxx-palette-backdrop";
    backdrop.className = "baxx-palette-backdrop";
    backdrop.innerHTML =
      '<div class="baxx-palette" role="dialog" aria-label="Command palette">' +
      '<input id="baxx-palette-input" type="text" placeholder="Jump to command or tab… (Esc to close)">' +
      '<div id="baxx-palette-list" class="baxx-palette-list"></div></div>';
    document.body.appendChild(backdrop);

    const input = document.getElementById("baxx-palette-input");
    const list = document.getElementById("baxx-palette-list");
    const actions = [
      { label: "New Chat", run: () => document.getElementById("btn-side-new-chat")?.click() },
      { label: "Go to: Chat", run: () => document.querySelector('#tab-bar button[data-tab="chat"]')?.click() },
      { label: "Go to: Accounts", run: () => document.querySelector('#tab-bar button[data-tab="accounts"]')?.click() },
      { label: "Go to: Documents & Notes", run: () => document.querySelector('#tab-bar button[data-tab="knowledge"]')?.click() },
      { label: "Go to: Tools & Store", run: () => document.querySelector('#tab-bar button[data-tab="tools"]')?.click() },
      { label: "Go to: Engine & Setup", run: () => document.querySelector('#tab-bar button[data-tab="setup"]')?.click() },
      { label: "Toggle Light / Dark Theme", run: () => document.getElementById("btn-theme-toggle")?.click() },
      { label: "Toggle Sidebar", run: () => document.getElementById("btn-sidebar-min")?.click() },
      { label: "Open Live Trace Inspector", run: () => window.open("/inspector", "_blank", "noopener") },
    ];

    function render(filter) {
      const q = (filter || "").trim().toLowerCase();
      list.innerHTML = "";
      actions
        .filter((a) => !q || a.label.toLowerCase().includes(q))
        .forEach((a) => {
          const btn = document.createElement("button");
          btn.type = "button";
          btn.className = "baxx-palette-item";
          btn.textContent = a.label;
          btn.onclick = () => { close(); a.run(); };
          list.appendChild(btn);
        });
    }

    function open() {
      backdrop.classList.add("open");
      input.value = "";
      render("");
      input.focus();
    }
    function close() { backdrop.classList.remove("open"); }

    backdrop.addEventListener("click", (e) => { if (e.target === backdrop) close(); });
    input.addEventListener("input", () => render(input.value));

    document.addEventListener("keydown", (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        if (backdrop.classList.contains("open")) close(); else open();
        return;
      }
      if (e.key === "Escape") {
        if (backdrop.classList.contains("open")) { close(); return; }
        const bar = document.getElementById("chat-live-status");
        const stopBtn = document.getElementById("chat-stop");
        if (bar && bar.classList.contains("show") && stopBtn) stopBtn.click();
      }
    });
  }

  function boot() {
    initTheme();
    initStagePill();
    initPaletteAndShortcuts();
    const log = document.getElementById("chat-log");
    if (log) {
      attachCodeCopyButtons(log);
      new MutationObserver(() => attachCodeCopyButtons(log)).observe(log, { childList: true, subtree: true });
    }
    window.BaxxUI = { applyTheme, attachCodeCopyButtons, renderToolCallCard };
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", boot);
  else boot();
})();
