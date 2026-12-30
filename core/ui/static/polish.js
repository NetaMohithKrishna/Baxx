/* Baxx Phase 2 UI Polish (vanilla JS, zero build step, zero extra SSE sockets). */
(function () {
  "use strict";

  const THEME_KEY = "baxx_ui_theme";
  const TONE_KEY_PREFIX = "baxx_ui_tone_";
  const DEFAULT_TONE = 35;

  const TONE_RAMPS = {
    light: {
      "--bg":          [[200, 209, 220], [248, 250, 252]],
      "--bg-elev":     [[212, 220, 230], [255, 255, 255]],
      "--panel":       [[218, 225, 234], [255, 255, 255]],
      "--panel-2":     [[194, 204, 217], [233, 237, 243]],
      "--user-bubble": [[186, 204, 232], [227, 236, 252]],
      "--composer-bg": [[216, 223, 233], [255, 255, 255]],
    },
    dark: {
      "--bg":          [[8, 8, 10],      [38, 41, 51]],
      "--bg-elev":     [[13, 14, 18],    [45, 49, 61]],
      "--panel":       [[17, 18, 23],    [52, 56, 70]],
      "--panel-2":     [[24, 26, 33],    [64, 69, 86]],
      "--user-bubble": [[22, 25, 34],    [68, 74, 92]],
      "--composer-bg": [[15, 16, 21],    [48, 52, 65]],
    },
  };

  function mixHex(a, b, t) {
    const ch = (i) => Math.round(a[i] + (b[i] - a[i]) * t);
    return "#" + [0, 1, 2].map((i) => ch(i).toString(16).padStart(2, "0")).join("");
  }

  function loadTone(theme) {
    try {
      const raw = localStorage.getItem(TONE_KEY_PREFIX + theme);
      if (raw !== null && raw !== "") {
        const n = Number(raw);
        if (!Number.isNaN(n)) return Math.max(0, Math.min(100, Math.round(n)));
      }
    } catch (e) {}
    return DEFAULT_TONE;
  }

  function applyTone(theme, tone) {
    const val = Math.max(0, Math.min(100, Math.round(Number(tone))));
    const t = val / 100;
    const ramp = TONE_RAMPS[theme === "light" ? "light" : "dark"];
    const root = document.documentElement;
    Object.keys(ramp).forEach((cssVar) => {
      root.style.setProperty(cssVar, mixHex(ramp[cssVar][0], ramp[cssVar][1], t));
    });
    try { localStorage.setItem(TONE_KEY_PREFIX + theme, String(val)); } catch (e) {}
    const slider = document.getElementById("baxx-tone-slider");
    const readout = document.getElementById("baxx-tone-value");
    if (slider) slider.value = String(val);
    if (readout) readout.textContent = val + "%";
  }

  function applyTheme(theme) {
    const t = theme === "light" ? "light" : "dark";
    document.documentElement.setAttribute("data-theme", t);
    try { localStorage.setItem(THEME_KEY, t); } catch (e) {}
    const btn = document.getElementById("btn-theme-toggle");
    if (btn) btn.textContent = t === "light" ? "Theme: Light" : "Theme: Dark";
    const lbl = document.getElementById("baxx-tone-label");
    if (lbl) lbl.textContent = t === "light" ? "White" : "Dark";
    applyTone(t, loadTone(t));
  }

  function initTheme() {
    let saved = "";
    try { saved = localStorage.getItem(THEME_KEY) || ""; } catch (e) {}
    if (!saved && window.matchMedia && window.matchMedia("(prefers-color-scheme: light)").matches) {
      saved = "light";
    }
    const right = document.querySelector(".topbar-right");
    if (right && !document.getElementById("btn-theme-toggle")) {
      const wrap = document.createElement("div");
      wrap.className = "baxx-tone-control";
      wrap.title = "Adjust surface brightness for the current theme (double-click slider to reset)";

      const lbl = document.createElement("span");
      lbl.id = "baxx-tone-label";
      lbl.textContent = "White";

      const slider = document.createElement("input");
      slider.type = "range";
      slider.id = "baxx-tone-slider";
      slider.min = "0";
      slider.max = "100";
      slider.step = "1";
      slider.setAttribute("aria-label", "Adjust theme brightness");
      slider.oninput = () => {
        const cur = document.documentElement.getAttribute("data-theme") || "dark";
        applyTone(cur, slider.value);
      };
      slider.ondblclick = () => {
        const cur = document.documentElement.getAttribute("data-theme") || "dark";
        applyTone(cur, DEFAULT_TONE);
      };

      const readout = document.createElement("span");
      readout.id = "baxx-tone-value";
      readout.className = "baxx-tone-value";

      wrap.appendChild(lbl);
      wrap.appendChild(slider);
      wrap.appendChild(readout);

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
      right.prepend(wrap);
      right.prepend(btn);
    }
    applyTheme(saved || "dark");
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

  const COSMIC_ACCENTS = [
    { name: "COSMIC Teal", color: "#48b9c7" },
    { name: "Pop Amber", color: "#f09a3e" },
    { name: "Frost Sage", color: "#6fc276" },
    { name: "Soft Slate", color: "#8a94a6" },
  ];

  function applyCosmicAccent(color) {
    const val = String(color || "#48b9c7");
    document.documentElement.style.setProperty("--accent", val);
    try { localStorage.setItem("baxx-cosmic-accent", val); } catch (_) { /* ignore storage errors */ }
    document.querySelectorAll(".baxx-swatch").forEach((el) => {
      el.classList.toggle("active", el.dataset.color === val);
    });
  }

  function initCosmicSwatches() {
    if (document.querySelector(".baxx-accent-swatches")) return;
    const host = document.querySelector(".top-right") || document.getElementById("tab-bar");
    if (!host) return;
    const saved = (() => {
      try { return localStorage.getItem("baxx-cosmic-accent") || "#48b9c7"; } catch (_) { return "#48b9c7"; }
    })();
    const wrap = document.createElement("div");
    wrap.className = "baxx-accent-swatches";
    wrap.title = "COSMIC accent color";
    COSMIC_ACCENTS.forEach((a) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "baxx-swatch";
      btn.dataset.color = a.color;
      btn.title = a.name;
      btn.setAttribute("aria-label", a.name);
      btn.style.background = a.color;
      btn.addEventListener("click", () => applyCosmicAccent(a.color));
      wrap.appendChild(btn);
    });
    host.insertBefore(wrap, host.firstChild);
    applyCosmicAccent(saved);
  }

  function boot() {
    initTheme();
    initCosmicSwatches();
    initStagePill();
    initPaletteAndShortcuts();
    const log = document.getElementById("chat-log");
    if (log) {
      attachCodeCopyButtons(log);
      new MutationObserver(() => attachCodeCopyButtons(log)).observe(log, { childList: true, subtree: true });
    }
    window.BaxxUI = { applyTheme, applyTone, applyCosmicAccent, attachCodeCopyButtons, renderToolCallCard };
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", boot);
  else boot();
})();
