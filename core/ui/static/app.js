const CSRF = (document.querySelector('meta[name="baxx-csrf"]') || {}).content || "";
const CHAT_STORAGE_KEY = "baxx_chat_history_v1";
let currentProposal = null;
let lastPromptMessage = "";
let activeChatAbort = null;
const INITIAL_CHAT_MSG_LIMIT = 80;
let lastEventSeq = -1;
let lastReportsCount = -1;
let _lastLiveSigs = { notes: null, rag: null, vault: null, apis: null, browser: null };
let lastToolsFilter = "";
let cachedTools = [];
let cachedCatalogData = null;
let chatHistory = [];
let activeChatId = "";
let cachedChatsView = null;
let isRemoteClient = false;

function toast(msg, kind = "ok", ttlMs = 5500) {
  const stack = document.getElementById("toast-stack");
  if (!stack) return;
  const el = document.createElement("div");
  el.className = "toast " + (kind === "err" ? "err" : "ok");
  const txt = document.createElement("span");
  txt.textContent = msg;
  const x = document.createElement("button");
  x.type = "button";
  x.textContent = "×";
  x.onclick = () => el.remove();
  el.appendChild(txt);
  el.appendChild(x);
  stack.appendChild(el);
  if (ttlMs > 0) setTimeout(() => { if (el.parentNode) el.remove(); }, ttlMs);
}
function banner(msg, kind = "ok") { toast(msg, kind); }

async function apiGet(url, timeoutMs = 10000) {
  let res;
  const ctrl = (typeof AbortController !== "undefined" && timeoutMs > 0) ? new AbortController() : null;
  const timer = ctrl ? setTimeout(() => ctrl.abort(), timeoutMs) : null;
  try {
    res = await fetch(url, {
      credentials: "same-origin",
      cache: "no-store",
      signal: ctrl ? ctrl.signal : undefined,
    });
  } catch (e) {
    if (e && e.name === "AbortError") throw new Error("Timed out fetching " + url + ".");
    throw new Error("Cannot reach Baxx UI server (it may have closed or restarted — run /ui or /ui keep).");
  } finally {
    if (timer) clearTimeout(timer);
  }
  const text = await res.text();
  let data = {};
  try { data = text ? JSON.parse(text) : {}; } catch (e) {}
  if (!res.ok) throw new Error(data.error || ("HTTP " + res.status));
  return data;
}

async function apiPost(url, payload) {
  let res;
  try {
    res = await fetch(url, {
      method: "POST",
      credentials: "same-origin",
      cache: "no-store",
      headers: { "Content-Type": "application/json", "X-Baxx-CSRF": CSRF },
      body: JSON.stringify(payload || {})
    });
  } catch (e) {
    throw new Error("Cannot reach Baxx UI server (it may have closed or restarted — run /ui or /ui keep).");
  }
  const text = await res.text();
  let data = {};
  try { data = text ? JSON.parse(text) : {}; } catch (e) {}
  if (!res.ok) throw new Error(data.error || ("HTTP " + res.status));
  return data;
}

function tierBadgeClass(tier) {
  if (tier === "offline_ro") return "pill ok";
  if (tier === "network") return "pill net";
  return "pill warn";
}

function closeDrawer() {
  document.getElementById("sidebar").classList.remove("open");
  document.getElementById("sidebar-backdrop").classList.remove("open");
}

function activateTab(tabName) {
  document.querySelectorAll("#tab-bar button").forEach(b => {
    b.classList.toggle("active", b.dataset.tab === tabName);
  });
  document.querySelectorAll("main > section.view").forEach(v => {
    v.classList.toggle("active", v.id === "tab-" + tabName);
  });
  if (tabName === "chat") {
    const log = document.getElementById("chat-log");
    if (log) requestAnimationFrame(() => { log.scrollTop = log.scrollHeight; });
  } else if (tabName === "knowledge") {
    refreshRagDocs().catch(() => {});
    refreshNotes().catch(() => {});
  } else if (tabName === "tools") {
    refreshTools().catch(() => {});
    refreshCatalog().catch(() => {});
  } else if (tabName === "setup") {
    refreshHealthAndSetup().catch(() => {});
    refreshVaultAndApis().catch(() => {});
    refreshReports().catch(() => {});
  } else if (tabName === "accounts") {
    refreshAccounts().catch(() => {});
  }
  closeDrawer();
}

function activateSubtab(group, subtab) {
  const bar = document.querySelector(`.subtabs[data-subtabs="${group}"]`);
  if (bar) {
    bar.querySelectorAll(".subtab-btn").forEach(b => b.classList.toggle("active", b.dataset.subtab === subtab));
  }
  document.querySelectorAll(`[id^="sub-${group}-"]`).forEach(el => {
    el.classList.toggle("active", el.id === `sub-${group}-${subtab}`);
  });
  if (group === "knowledge" && subtab === "notes") refreshNotes().catch(() => {});
  if (group === "knowledge" && subtab === "rag") refreshRagDocs().catch(() => {});
  if (group === "tools" && subtab === "installed") refreshTools().catch(() => {});
  if (group === "tools" && subtab === "store") refreshCatalog().catch(() => {});
  if (group === "setup" && subtab === "vault") refreshVaultAndApis().catch(() => {});
  if (group === "setup" && subtab === "reports") refreshReports().catch(() => {});
}

document.querySelectorAll(".subtabs").forEach(bar => {
  bar.addEventListener("click", (e) => {
    const btn = e.target.closest("button[data-subtab]");
    if (btn) activateSubtab(bar.dataset.subtabs, btn.dataset.subtab);
  });
});

document.getElementById("tab-bar").addEventListener("click", (e) => {
  const btn = e.target.closest("button[data-tab]");
  if (btn) activateTab(btn.dataset.tab);
});
function toggleSidebar() {
  if (window.innerWidth <= 900) {
    document.getElementById("sidebar").classList.toggle("open");
    document.getElementById("sidebar-backdrop").classList.toggle("open");
  } else {
    const collapsed = document.body.classList.toggle("sidebar-collapsed");
    try { localStorage.setItem("baxx_sidebar_collapsed", collapsed ? "1" : "0"); } catch (e) {}
  }
}

document.getElementById("btn-drawer").addEventListener("click", toggleSidebar);
document.getElementById("btn-sidebar-min").addEventListener("click", toggleSidebar);
document.getElementById("sidebar-backdrop").addEventListener("click", closeDrawer);

try {
  if (window.innerWidth > 900 && localStorage.getItem("baxx_sidebar_collapsed") === "1") {
    document.body.classList.add("sidebar-collapsed");
  }
} catch (e) {}

document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "visible") {
    const log = document.getElementById("chat-log");
    if (log) log.scrollTop = log.scrollHeight;
  }
});

function formatAccountDesc(acct, persona) {
  if (!acct) return "";
  const scope = acct.general_only ? "General tools only (isolated)" : "All existing tools enabled";
  const moodTxt = (persona && persona.mood) ? (" • Mood: " + persona.mood) : "";
  return (acct.description ? (acct.description + " • ") : "") + scope + moodTxt;
}

function applyLiveSnapshot(snap) {
  if (!snap || typeof snap !== "object") return;
  const sb = document.getElementById("hdr-sandbox");
  const sbSide = document.getElementById("sb-sandbox");
  const sbLabel = snap.bwrap_active ? "OS Isolated (bwrap)" : (snap.sandbox_mode || "auto");
  if (sb) {
    sb.textContent = "Sandbox: " + sbLabel;
    sb.className = snap.bwrap_active ? "pill ok" : "pill warn";
  }
  if (sbSide) sbSide.textContent = snap.bwrap_active ? "bwrap Active" : sbLabel;

  const rtEl = document.getElementById("sb-runtime");
  if (rtEl) {
    rtEl.textContent = snap.runtime_running ? "Running (warm)" : "Standby (lazy)";
    rtEl.style.color = snap.runtime_running ? "var(--green)" : "var(--muted)";
  }

  const mcpList = snap.mcp_servers || [];
  const cntEl = document.getElementById("sb-mcp-count");
  if (cntEl) cntEl.textContent = String(mcpList.filter(m => m.enabled).length) + " / " + String(mcpList.length);
  const chipBox = document.getElementById("sb-mcp-list");
  if (chipBox) {
    chipBox.innerHTML = "";
    mcpList.forEach(m => {
      const sp = document.createElement("span");
      sp.className = "mcp-chip" + (m.connected ? " live" : (m.enabled ? " on" : ""));
      sp.title = (m.connected ? "Connected" : (m.enabled ? "Enabled" : "Locked")) + " • " + m.tools + " tools";
      sp.textContent = m.name + (m.connected ? " ●" : "");
      chipBox.appendChild(sp);
    });
  }

  if (snap.active_account) {
    document.getElementById("hdr-account").textContent = "Account: " + snap.active_account.name;
    document.getElementById("chat-account-name").textContent = snap.active_account.name;
    document.getElementById("chat-account-desc").textContent = formatAccountDesc(snap.active_account, snap.persona);
  }

  if (Array.isArray(snap.audit_tail)) {
    renderAuditTail(snap.audit_tail);
  }

  const nextReportsCount = typeof snap.reports_count === "number" ? snap.reports_count : lastReportsCount;
  if (typeof snap.seq === "number" && snap.seq !== lastEventSeq) {
    const hadPrev = lastEventSeq !== -1;
    lastEventSeq = snap.seq;
    if (hadPrev) {
      refreshTools().catch(() => {});
      refreshAccounts().catch(() => {});
      if (nextReportsCount !== lastReportsCount) {
        refreshReports().catch(() => {});
      }
      refreshChats({ loadMessages: false }).catch(() => {});
      refreshAdaptive().catch(() => {});
      refreshTraining().catch(() => {});
      refreshPersona().catch(() => {});
    }
  }
  if (typeof snap.reports_count === "number") {
    lastReportsCount = snap.reports_count;
  }

  if (snap.notes_sig !== undefined) {
    if (_lastLiveSigs.notes !== null && snap.notes_sig !== _lastLiveSigs.notes) {
      refreshNotes().catch(() => {});
    }
    _lastLiveSigs.notes = snap.notes_sig;
  }
  if (snap.rag_sig !== undefined) {
    if (_lastLiveSigs.rag !== null && snap.rag_sig !== _lastLiveSigs.rag) {
      refreshRagDocs().catch(() => {});
    }
    _lastLiveSigs.rag = snap.rag_sig;
  }
  if (snap.vault_sig !== undefined || snap.apis_sig !== undefined || snap.browser_sig !== undefined) {
    const vChanged = snap.vault_sig !== undefined && _lastLiveSigs.vault !== null && snap.vault_sig !== _lastLiveSigs.vault;
    const aChanged = snap.apis_sig !== undefined && _lastLiveSigs.apis !== null && snap.apis_sig !== _lastLiveSigs.apis;
    const bChanged = snap.browser_sig !== undefined && _lastLiveSigs.browser !== null && snap.browser_sig !== _lastLiveSigs.browser;
    if (vChanged || aChanged || bChanged) {
      refreshVaultAndApis().catch(() => {});
    }
    if (snap.vault_sig !== undefined) _lastLiveSigs.vault = snap.vault_sig;
    if (snap.apis_sig !== undefined) _lastLiveSigs.apis = snap.apis_sig;
    if (snap.browser_sig !== undefined) _lastLiveSigs.browser = snap.browser_sig;
  }
}

function renderAuditTail(events) {
  const abox = document.getElementById("audit-list");
  if (!abox) return;
  abox.innerHTML = "";
  const list = (events || []).slice(0, 14);
  if (!list.length) {
    const empty = document.createElement("div");
    empty.className = "muted";
    empty.textContent = "No security events logged yet.";
    abox.appendChild(empty);
    return;
  }
  list.forEach(ev => {
    const row = document.createElement("div");
    row.className = "cap-item";
    row.style.padding = "6px 9px";
    row.style.fontSize = "0.81rem";
    const outcome = String(ev.outcome || "");
    row.style.borderLeft = "3px solid " + (outcome === "deny" || outcome === "fail" ? "var(--red)" : (outcome === "allow" || outcome === "ok" ? "var(--green)" : "var(--accent)"));
    row.textContent = (ev.event || "") + " • " + (ev.tool || "") + " • " + outcome + (ev.reason ? (" (" + ev.reason + ")") : "");
    abox.appendChild(row);
  });
}

let eventSource = null;
function closeEventStream() {
  if (eventSource) {
    try { eventSource.close(); } catch (e) {}
    eventSource = null;
  }
}
window.addEventListener("pagehide", closeEventStream);
window.addEventListener("beforeunload", closeEventStream);
function connectEventStream() {
  if (typeof EventSource === "undefined") return;
  closeEventStream();
  const badge = document.getElementById("live-badge");
  const txt = document.getElementById("live-text");
  eventSource = new EventSource("/api/events");
  eventSource.addEventListener("snapshot", (ev) => {
    if (badge) badge.className = "live-badge";
    if (txt) txt.textContent = "Live";
    try { applyLiveSnapshot(JSON.parse(ev.data)); } catch (e) {}
  });
  eventSource.onerror = () => {
    if (badge) badge.className = "live-badge warn";
    if (txt) txt.textContent = "Reconnecting";
  };
}

async function refreshHealthAndSetup() {
  try {
    try {
      const h = await apiGet("/api/health");
      isRemoteClient = Boolean(h && h.is_remote_client);
      const sdBtn = document.getElementById("btn-shutdown");
      if (sdBtn) {
        sdBtn.textContent = isRemoteClient ? "Disconnect (Standby)" : "Close & Lock UI";
      }
    } catch (e) {}
    const s = await apiGet("/api/setup/status");
    const hdr = document.getElementById("hdr-setup");
    hdr.textContent = s.ready ? "AI Engine: Ready" : "AI Engine: Setup Needed";
    hdr.className = s.ready ? "pill ok" : "pill warn";

    const box = document.getElementById("setup-summary");
    box.innerHTML = "";
    const p1 = document.createElement("p");
    p1.textContent = s.summary;
    const hw = s.hardware || {};
    const p2 = document.createElement("p");
    p2.className = "muted";
    p2.textContent = "Detected hardware: " + (hw.ram_gb || "?") + " GB RAM"
      + (hw.gpu_name ? (" • GPU: " + hw.gpu_name + " (" + hw.vram_gb + " GB VRAM)") : " • CPU mode")
      + " • Recommended: " + ((s.recommended_model || {}).name || "");
    box.appendChild(p1);
    box.appendChild(p2);

    const sel = document.getElementById("model-select");
    sel.innerHTML = "";
    const recId = (s.recommended_model || {}).id;
    (s.available_models || []).forEach(m => {
      const opt = document.createElement("option");
      opt.value = m.id;
      opt.textContent = m.name + (m.id === recId ? " (Recommended)" : "");
      if (m.id === recId) opt.selected = true;
      sel.appendChild(opt);
    });

    const ml = document.getElementById("setup-models-list");
    ml.innerHTML = "";
    const installed = s.models_installed || [];
    const info = document.createElement("p");
    info.className = "muted";
    info.textContent = installed.length
      ? ("Local models ready: " + installed.map(x => x.name + " (" + x.size_mb + " MB)").join(", "))
      : "No local .gguf model files downloaded yet.";
    ml.appendChild(info);

    const privSel = document.getElementById("privacy-level-select");
    const privBadge = document.getElementById("cloud-fallback-badge");
    if (privSel && s.privacy_level) {
      privSel.value = s.privacy_level;
    }
    if (privBadge) {
      const provs = (s.cloud_providers_configured || []).join(", ");
      if (s.cloud_fallback_enabled) {
        privBadge.textContent = "Cloud Fallback Active (" + (provs || "configured") + ")";
        privBadge.className = "pill ok";
      } else if (s.privacy_level === "local_only") {
        privBadge.textContent = "Blocked (privacy: local_only)";
        privBadge.className = "pill warn";
      } else {
        privBadge.textContent = "No Cloud Keys Set (" + (s.privacy_level || "local_only") + ")";
        privBadge.className = "pill warn";
      }
    }
  } catch (e) {}
}

async function onAccountSwitched() {
  chatHistory = [];
  activeChatId = "";
  saveChatSession();
  document.getElementById("chat-approval").style.display = "none";
  const sp = document.getElementById("chat-summary-prompt");
  if (sp) { sp.style.display = "none"; sp.innerHTML = ""; }
  const csi = document.getElementById("chat-search-input");
  const csr = document.getElementById("chat-search-results");
  if (csi) csi.value = "";
  if (csr) { csr.style.display = "none"; csr.innerHTML = ""; }
  await Promise.all([
    refreshAccounts(),
    refreshTools(),
    refreshNotes(),
    refreshRagDocs(),
    refreshReports(),
    refreshVaultAndApis(),
    refreshAdaptive(),
    refreshTraining(),
    refreshPersona(),
    refreshChats({ loadMessages: true, askSessionChoice: true }),
  ]);
}

async function refreshAccounts() {
  const data = await apiGet("/api/accounts");
  const active = data.active || { id: data.active_id, name: data.active_id, description: "" };
  document.getElementById("hdr-account").textContent = "Account: " + active.name;
  document.getElementById("chat-account-name").textContent = active.name;
  document.getElementById("chat-account-desc").textContent = formatAccountDesc(active);
  document.getElementById("rag-ns-label").textContent = active.id;
  const badgeA = document.getElementById("badge-accounts");
  if (badgeA) badgeA.textContent = String((data.accounts || []).length);

  const sel = document.getElementById("chat-account-select");
  sel.innerHTML = "";
  const grid = document.getElementById("accounts-grid");
  grid.innerHTML = "";

  (data.accounts || []).forEach(a => {
    const opt = document.createElement("option");
    opt.value = a.id;
    opt.textContent = a.name + (a.general_only ? " (General Tools)" : " (All Tools)");
    if (a.id === data.active_id) opt.selected = true;
    sel.appendChild(opt);

    const card = document.createElement("div");
    card.className = "cap-item";
    const h = document.createElement("strong");
    h.textContent = a.name + (a.id === data.active_id ? " (Active)" : "");
    const desc = document.createElement("p");
    desc.className = "muted";
    desc.textContent = a.description || "";
    const meta = document.createElement("p");
    meta.className = "muted";
    meta.textContent = "Tools: " + (a.general_only ? "General tools only" : "All workspace tools")
      + " • Data: " + (a.data_dir || a.id);
    const actions = document.createElement("div");
    actions.className = "row";

    const useBtn = document.createElement("button");
    useBtn.type = "button";
    useBtn.className = a.id === data.active_id ? "btn good" : "btn primary";
    useBtn.textContent = a.id === data.active_id ? "Active" : "Switch Account";
    useBtn.disabled = a.id === data.active_id;
    useBtn.onclick = async () => {
      useBtn.disabled = true;
      try {
        await apiPost("/api/accounts/activate", { id: a.id });
        toast("Switched active account to " + a.name);
        await onAccountSwitched();
      } catch (err) { toast(err.message, "err"); useBtn.disabled = false; }
    };
    actions.appendChild(useBtn);

    const renBtn = document.createElement("button");
    renBtn.type = "button";
    renBtn.className = "btn";
    renBtn.textContent = "Rename";
    renBtn.onclick = async () => {
      const nv = window.prompt("New account name:", a.name || "");
      if (!nv || !nv.trim()) return;
      renBtn.disabled = true;
      try {
        await apiPost("/api/accounts/rename", { id: a.id, name: nv.trim() });
        toast("Renamed account to " + nv.trim());
        await refreshAccounts();
      } catch (err) { toast(err.message, "err"); }
      finally { renBtn.disabled = false; }
    };
    actions.appendChild(renBtn);

    if (!a.is_initial) {
      const delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "btn danger";
      delBtn.textContent = "Delete";
      delBtn.onclick = async () => {
        delBtn.disabled = true;
        try {
          await apiPost("/api/accounts/delete", { id: a.id });
          toast("Deleted account " + a.name);
          await onAccountSwitched();
        } catch (err) { toast(err.message, "err"); delBtn.disabled = false; }
      };
      actions.appendChild(delBtn);
    }

    card.appendChild(h);
    card.appendChild(desc);
    card.appendChild(meta);
    card.appendChild(actions);
    grid.appendChild(card);
  });
}

document.getElementById("chat-account-select").addEventListener("change", async (e) => {
  closeDrawer();
  try {
    const res = await apiPost("/api/accounts/activate", { id: e.target.value });
    toast("Switched account to " + res.account.name);
    await onAccountSwitched();
  } catch (err) { toast(err.message, "err"); }
});

function makeCopyButton(getText, label = "Copy") {
  const b = document.createElement("button");
  b.type = "button";
  b.className = "copy-btn";
  b.textContent = label;
  b.onclick = async () => {
    try {
      await navigator.clipboard.writeText(getText());
      b.textContent = "Copied!";
      setTimeout(() => { b.textContent = label; }, 1400);
    } catch (e) {}
  };
  return b;
}

function formatReadableMath(tex) {
  return String(tex || "")
    .replace(/\\geq\b/g, "≥").replace(/\\leq\b/g, "≤").replace(/\\neq\b/g, "≠")
    .replace(/\\approx\b/g, "≈").replace(/\\times\b/g, "×").replace(/\\cdot\b/g, "·")
    .replace(/\\infty\b/g, "∞").replace(/\\pi\b/g, "π").replace(/\\sqrt\b/g, "√")
    .replace(/\\sum\b/g, "∑").replace(/\\prod\b/g, "∏").replace(/\\in\b/g, "∈")
    .replace(/\s+/g, " ").trim();
}

function appendInlineMarkdown(parent, text) {
  const tokenRe = /(\*\*[^*]+\*\*|\*[^*\n]+\*|`[^`\n]+`|\\\([^)\n]+\\\)|\[[^\]]+\]\(https?:\/\/[^)\s]+\)|\[S\d+\])/g;
  let last = 0;
  let m;
  while ((m = tokenRe.exec(text)) !== null) {
    if (m.index > last) parent.appendChild(document.createTextNode(text.slice(last, m.index)));
    const tok = m[0];
    if (tok.startsWith("**") && tok.endsWith("**")) {
      const st = document.createElement("strong");
      st.textContent = tok.slice(2, -2);
      parent.appendChild(st);
    } else if (tok.startsWith("*") && tok.endsWith("*")) {
      const em = document.createElement("em");
      em.textContent = tok.slice(1, -1);
      parent.appendChild(em);
    } else if (tok.startsWith("`") && tok.endsWith("`")) {
      const cd = document.createElement("code");
      cd.className = "inline-code";
      cd.textContent = tok.slice(1, -1);
      parent.appendChild(cd);
    } else if (tok.startsWith("\\(") && tok.endsWith("\\)")) {
      const cd = document.createElement("code");
      cd.className = "inline-code";
      cd.textContent = formatReadableMath(tok.slice(2, -2));
      parent.appendChild(cd);
    } else if (tok.startsWith("[S") && tok.endsWith("]")) {
      const sp = document.createElement("span");
      sp.className = "cite-badge";
      sp.textContent = tok;
      parent.appendChild(sp);
    } else {
      const lm = tok.match(/^\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)$/);
      if (lm) {
        const a = document.createElement("a");
        a.href = lm[2]; a.target = "_blank"; a.rel = "noopener noreferrer";
        a.style.color = "var(--accent)"; a.textContent = lm[1];
        parent.appendChild(a);
      } else {
        parent.appendChild(document.createTextNode(tok));
      }
    }
    last = m.index + tok.length;
  }
  if (last < text.length) parent.appendChild(document.createTextNode(text.slice(last)));
}

const MAX_INLINE_TABLE_ROWS = 20;

function buildHtmlTable(headers, rows, opts = {}) {
  const wrap = document.createElement("div");
  wrap.className = "table-wrap";
  const allRows = Array.isArray(rows) ? rows : [];
  const truncated = allRows.length > MAX_INLINE_TABLE_ROWS;
  const shownRows = truncated ? allRows.slice(0, MAX_INLINE_TABLE_ROWS) : allRows;

  if (truncated) {
    const note = document.createElement("div");
    note.className = "table-cap-note";
    const msg = document.createElement("span");
    msg.textContent = "Showing first " + MAX_INLINE_TABLE_ROWS + " of " + allRows.length + " rows in chat (full dataset available via attachment).";
    note.appendChild(msg);
    const btns = document.createElement("div");
    btns.className = "row"; btns.style.gap = "6px";
    [["xlsx", "Excel (.xlsx)"], ["docx", "Doc (.docx)"]].forEach(([fmt, lbl]) => {
      const b = document.createElement("button");
      b.type = "button"; b.className = "copy-btn"; b.textContent = lbl;
      b.onclick = async () => {
        b.disabled = true;
        try {
          const normRows = allRows.map(r => Array.isArray(r) ? r : headers.map(h => r[h]));
          const res = await apiPost("/api/attachments/export", {
            title: opts.title || "table_export",
            headers,
            rows: normRows,
            format: fmt,
          });
          if (res.attachment && res.attachment.url) {
            const a = document.createElement("a");
            a.href = res.attachment.url;
            a.download = res.attachment.filename;
            document.body.appendChild(a);
            a.click();
            a.remove();
            toast("Exported " + res.attachment.filename);
          }
        } catch (err) { toast(err.message, "err"); }
        finally { b.disabled = false; }
      };
      btns.appendChild(b);
    });
    note.appendChild(btns);
    wrap.appendChild(note);
  }

  const tbl = document.createElement("table");
  tbl.className = "data-table";
  const thead = document.createElement("thead");
  const trH = document.createElement("tr");
  headers.forEach(h => {
    const th = document.createElement("th");
    th.textContent = String(h);
    trH.appendChild(th);
  });
  thead.appendChild(trH);
  tbl.appendChild(thead);

  const tbody = document.createElement("tbody");
  shownRows.forEach(r => {
    const tr = document.createElement("tr");
    headers.forEach((h, idx) => {
      const td = document.createElement("td");
      const val = Array.isArray(r) ? r[idx] : r[h];
      td.textContent = val === undefined || val === null ? "" : String(val);
      tr.appendChild(td);
    });
    tbody.appendChild(tr);
  });
  tbl.appendChild(tbody);
  wrap.appendChild(tbl);
  return wrap;
}

function formatBytes(n) {
  const num = Number(n);
  if (!Number.isFinite(num) || num < 0) return String(n || "");
  if (num < 1024) return num + " B";
  if (num < 1024 * 1024) return (num / 1024).toFixed(1) + " KB";
  return (num / (1024 * 1024)).toFixed(2) + " MB";
}

function formatHumanValue(val) {
  if (val === null || val === undefined) return "None";
  if (typeof val === "object") {
    if (val.text !== undefined) return String(val.text);
    if (Array.isArray(val)) {
      if (!val.length) return "None";
      return val.map(x => formatHumanValue(x)).join(", ");
    }
    return Object.entries(val).map(([k, v]) => k + ": " + formatHumanValue(v)).join(" | ");
  }
  return String(val);
}

function tryRenderStructuredMcp(rawText) {
  const s = String(rawText || "").trim();
  if (!s.startsWith("{") && !s.startsWith("[")) return null;
  let obj;
  try { obj = JSON.parse(s); } catch (e) { return null; }
  if (!obj || typeof obj !== "object") return null;

  const box = document.createElement("div");
  box.className = "md-body";
  let handled = false;

  if (Array.isArray(obj.columns) && Array.isArray(obj.rows)) {
    const info = document.createElement("p");
    info.className = "muted";
    info.textContent = (obj.db_name ? (obj.db_name + " • ") : "") + obj.rows.length + " row(s)" + (obj.truncated ? " (truncated)" : "");
    box.appendChild(info);
    box.appendChild(buildHtmlTable(obj.columns, obj.rows));
    handled = true;
  }

  if (Array.isArray(obj.solutions)) {
    const grid = document.createElement("div");
    grid.className = "mcp-kv-grid";
    obj.solutions.forEach((sol, idx) => {
      const item = document.createElement("div");
      item.className = "mcp-kv";
      const k = document.createElement("div");
      k.className = "mcp-kv-k";
      k.textContent = "Solution " + (idx + 1);
      const v = document.createElement("div");
      v.className = "mcp-kv-v";
      v.textContent = Object.entries(sol).map(([vr, dt]) => vr + " = " + formatHumanValue(dt)).join(", ");
      item.appendChild(k); item.appendChild(v);
      grid.appendChild(item);
    });
    box.appendChild(grid);
    handled = true;
  }

  if (obj.derivative || obj.result || obj.matrix) {
    const grid = document.createElement("div");
    grid.className = "mcp-kv-grid";
    Object.entries(obj).forEach(([kName, val]) => {
      const item = document.createElement("div");
      item.className = "mcp-kv";
      const k = document.createElement("div");
      k.className = "mcp-kv-k"; k.textContent = kName;
      const v = document.createElement("div");
      v.className = "mcp-kv-v";
      v.textContent = formatHumanValue(val);
      item.appendChild(k); item.appendChild(v);
      grid.appendChild(item);
    });
    box.appendChild(grid);
    handled = true;
  }

  if (Array.isArray(obj.databases) || Array.isArray(obj.tables)) {
    if (Array.isArray(obj.databases)) {
      const h = document.createElement("h4");
      h.textContent = "Available SQLite Databases (" + obj.databases.length + ")";
      box.appendChild(h);
      if (obj.database_dir) {
        const sub = document.createElement("p");
        sub.className = "muted";
        sub.textContent = "Folder: " + obj.database_dir;
        box.appendChild(sub);
      }
      if (obj.databases.length) {
        const rows = obj.databases.map(db => [
          db.name || "",
          formatBytes(db.size_bytes),
          String(db.tables !== undefined ? db.tables : 0),
        ]);
        box.appendChild(buildHtmlTable(["Database", "Size", "Tables"], rows));
      } else {
        const empty = document.createElement("p");
        empty.className = "muted";
        empty.textContent = "No SQLite databases found yet.";
        box.appendChild(empty);
      }
    }
    if (Array.isArray(obj.tables)) {
      const targetDb = obj.db_name || "database";
      const h2 = document.createElement("h4");
      h2.textContent = "Tables in " + targetDb;
      box.appendChild(h2);
      if (!obj.tables.length) {
        const p = document.createElement("p");
        p.className = "muted";
        p.textContent = "No tables found in " + targetDb + " (empty database).";
        box.appendChild(p);
      } else if (typeof obj.tables[0] === "string") {
        const ul = document.createElement("ul");
        obj.tables.forEach(tName => {
          const li = document.createElement("li"); li.textContent = tName; ul.appendChild(li);
        });
        box.appendChild(ul);
      } else {
        const cols = Object.keys(obj.tables[0]);
        box.appendChild(buildHtmlTable(cols, obj.tables.map(r => cols.map(c => formatHumanValue(r[c])))));
      }
    }
    handled = true;
  }

  if (obj.is_git_repo !== undefined || Array.isArray(obj.recent_commits)) {
    const gh = document.createElement("h4");
    gh.textContent = "Git Summary" + (obj.branch ? (" • Branch: " + obj.branch) : "");
    box.appendChild(gh);
    const statusLines = Array.isArray(obj.status_lines) ? obj.status_lines : [];
    const stP = document.createElement("p");
    stP.textContent = statusLines.length
      ? ("Modified / untracked files (" + statusLines.length + "): " + statusLines.join(", "))
      : "Working tree status: clean (no modified files).";
    box.appendChild(stP);
    if (Array.isArray(obj.recent_commits) && obj.recent_commits.length) {
      const ch = document.createElement("h4");
      ch.textContent = "Recent Commits (" + obj.recent_commits.length + ")";
      box.appendChild(ch);
      const ul = document.createElement("ul");
      obj.recent_commits.slice(0, 8).forEach(cmt => {
        const li = document.createElement("li");
        li.textContent = String(cmt);
        ul.appendChild(li);
      });
      box.appendChild(ul);
    }
    handled = true;
  }

  if (Array.isArray(obj.symbols)) {
    const sh = document.createElement("h4");
    sh.textContent = (obj.path || "File") + " (" + obj.total_lines + " lines) — " + obj.symbols.length + " top-level symbols";
    box.appendChild(sh);
    const rows = [];
    obj.symbols.forEach(sym => {
      const lineSpan = sym.end_line ? ("L" + sym.line + "–L" + sym.end_line) : ("L" + sym.line);
      rows.push([sym.kind, sym.name + "(" + (sym.args || []).join(", ") + ")", lineSpan, sym.doc || ""]);
      if (Array.isArray(sym.methods)) {
        sym.methods.forEach(m => {
          const mLine = m.end_line ? ("L" + m.line + "–L" + m.end_line) : ("L" + m.line);
          rows.push(["method", "↳ " + sym.name + "." + m.name + "(" + (m.args || []).join(", ") + ")", mLine, m.doc || ""]);
        });
      }
    });
    box.appendChild(buildHtmlTable(["Kind", "Symbol", "Line", "Doc"], rows));
    handled = true;
  }

  if (!handled) {
    const grid = document.createElement("div");
    grid.className = "mcp-kv-grid";
    Object.entries(obj).slice(0, 14).forEach(([kName, val]) => {
      if (Array.isArray(val) && val.length && typeof val[0] === "object" && val[0] !== null) {
        const hh = document.createElement("h4");
        hh.textContent = kName;
        box.appendChild(hh);
        const cols = Object.keys(val[0]);
        box.appendChild(buildHtmlTable(cols, val.map(r => cols.map(c => formatHumanValue(r[c])))));
        return;
      }
      const item = document.createElement("div");
      item.className = "mcp-kv";
      const k = document.createElement("div");
      k.className = "mcp-kv-k"; k.textContent = kName;
      const v = document.createElement("div");
      v.className = "mcp-kv-v";
      v.textContent = formatHumanValue(val);
      item.appendChild(k); item.appendChild(v);
      grid.appendChild(item);
    });
    if (grid.children.length) box.appendChild(grid);
  }

  const det = document.createElement("details");
  det.style.marginTop = "6px";
  const sum = document.createElement("summary");
  sum.className = "muted"; sum.style.cursor = "pointer"; sum.textContent = "View Raw JSON";
  const pre = document.createElement("pre");
  pre.className = "out"; pre.textContent = JSON.stringify(obj, null, 2);
  det.appendChild(sum); det.appendChild(pre);
  box.appendChild(det);
  return box;
}

function looksLikeAsciiArt(text) {
  const lines = String(text || "").split("\n");
  if (lines.length < 3 || text.includes("```")) return false;
  const indentedOrSymbol = lines.filter(l => (/^\s{2,}\S/.test(l) || /[|_\/\\]{3,}/.test(l))).length;
  return indentedOrSymbol >= 2 && !lines.some(l => /^#{1,4}\s/.test(l));
}

function humanizeMathSegment(s) {
  let out = String(s || "");
  out = out.replace(/\\\[|\\\]|\\\(|\\\)|\$\$/g, " ");
  out = out.replace(/\\(?:text|mathrm|mathbf|textbf)\{([^{}]*)\}/g, "$1");
  out = out.replace(/\\(?:qquad|quad)/g, "  ").replace(/\\[,;:!]/g, " ");
  out = out.replace(/\\(?:left|right)([()\[\]|.]?)/g, "$1");
  const symMap = {
    pm: "±", mp: "∓", times: "×", cdot: "·", div: "÷",
    approx: "≈", neq: "≠", ne: "≠", leq: "≤", le: "≤", geq: "≥", ge: "≥",
    infty: "∞", pi: "π", theta: "θ", alpha: "α", beta: "β", gamma: "γ", Delta: "Δ",
  };
  out = out.replace(/\\(pm|mp|times|cdot|div|approx|neq|ne|leq|le|geq|ge|infty|pi|theta|alpha|beta|gamma|Delta)\b/g, (_, k) => symMap[k] || k);

  function extractBraced(str, startIdx) {
    if (str[startIdx] !== "{") return null;
    let depth = 0;
    for (let i = startIdx; i < str.length; i++) {
      if (str[i] === "{") depth++;
      else if (str[i] === "}") {
        depth--;
        if (depth === 0) return [str.slice(startIdx + 1, i), i + 1];
      }
    }
    return null;
  }

  for (let pass = 0; pass < 6; pass++) {
    let changed = false;
    const sqrtIdx = out.indexOf("\\sqrt{");
    if (sqrtIdx !== -1) {
      const grp = extractBraced(out, sqrtIdx + 5);
      if (grp) {
        out = out.slice(0, sqrtIdx) + "√(" + grp[0].trim() + ")" + out.slice(grp[1]);
        changed = true;
      }
    }
    const fracIdx = out.indexOf("\\frac{");
    if (fracIdx !== -1) {
      const numGrp = extractBraced(out, fracIdx + 5);
      if (numGrp) {
        let nextPos = numGrp[1];
        while (nextPos < out.length && out[nextPos] === " ") nextPos++;
        const denGrp = extractBraced(out, nextPos);
        if (denGrp) {
          const n = numGrp[0].trim();
          const d = denGrp[0].trim();
          const nWrap = /[+\-±\s]/.test(n) && !(n.startsWith("(") && n.endsWith(")")) ? `(${n})` : n;
          const dWrap = (/^[0-9]+[A-Za-z]|[+\-±*/×÷\s]/.test(d)) && !(d.startsWith("(") && d.endsWith(")")) ? `(${d})` : d;
          out = out.slice(0, fracIdx) + `${nWrap} / ${dWrap}` + out.slice(denGrp[1]);
          changed = true;
        }
      }
    }
    if (!changed) break;
  }

  const supDigits = { "0": "⁰", "1": "¹", "2": "²", "3": "³", "4": "⁴", "5": "⁵", "6": "⁶", "7": "⁷", "8": "⁸", "9": "⁹" };
  const subDigits = { "0": "₀", "1": "₁", "2": "₂", "3": "₃", "4": "₄", "5": "₅", "6": "₆", "7": "₇", "8": "₈", "9": "₉" };
  out = out.replace(/\^\{([0-9]+)\}|\^([0-9])\b/g, (_, g1, g2) => (g1 || g2).split("").map(c => supDigits[c] || c).join(""));
  out = out.replace(/([A-Za-z])_\{([0-9]+)\}|([A-Za-z])_([0-9])\b/g, (_, a1, d1, a2, d2) => (a1 || a2) + (d1 || d2).split("").map(c => subDigits[c] || c).join(""));
  return out.replace(/[ \t]{2,}/g, " ").replace(/^[ \t]+|[ \t]+$/gm, m => m.length <= 2 ? m : " ");
}

function humanizeMathMarkdown(rawText) {
  const codeLangs = new Set(["python", "py", "javascript", "js", "typescript", "ts", "bash", "sh", "shell", "json", "sql", "c", "cpp", "java", "go", "rust", "html", "css", "yaml", "toml", "xml"]);
  const protectedBlocks = [];
  let text = String(rawText || "");
  text = text.replace(/```([A-Za-z0-9_+-]*)\n([\s\S]*?)```/g, (full, lang, body) => {
    const l = (lang || "").toLowerCase();
    const looksLikeMathBlock =
      (l === "markdown" || l === "md" || l === "latex" || l === "tex" || l === "math" || l === "")
      && /(\\frac|\\sqrt|\\pm|\\left|\\right|=)/.test(body)
      && !/\b(def |class |import |from |function |const |let |var |SELECT |CREATE )\b/.test(body);
    if (looksLikeMathBlock) {
      return "\n" + humanizeMathSegment(body.trim()) + "\n";
    }
    const keepCode = codeLangs.has(l) || !looksLikeMathBlock;
    if (keepCode) {
      const tok = "\uE000CODE" + protectedBlocks.length + "\uE000";
      protectedBlocks.push(full);
      return tok;
    }
    return full;
  });

  if (/\\(?:frac|sqrt|pm|times|div|approx|leq|geq|neq|text|quad|\[|\]|\(|\))/.test(text) || /\$\$|\^[0-9]|[A-Za-z]_[0-9]/.test(text)) {
    text = text.split("\n").map(line => {
      if (line.includes("\uE000CODE")) return line;
      if (/\\(?:frac|sqrt|pm|times|div|approx|leq|geq|neq|text|quad|\[|\]|\(|\))/.test(line) || /\$\$|\^[0-9]|[A-Za-z]_[0-9]/.test(line)) {
        return humanizeMathSegment(line);
      }
      return line;
    }).join("\n").replace(/\n{3,}/g, "\n\n");
  }

  protectedBlocks.forEach((blk, idx) => {
    text = text.replace("\uE000CODE" + idx + "\uE000", blk);
  });
  return text;
}

function renderMarkdownSafe(text) {
  const structured = tryRenderStructuredMcp(text);
  if (structured) return structured;

  const wrap = document.createElement("div");
  wrap.className = "md-body";
  let raw = humanizeMathMarkdown(
    String(text || "").replace(/\r\n/g, "\n")
      .replace(/([^\n])```/g, "$1\n```")
      .replace(/```([A-Za-z0-9_+-]+)[ \t]+(?=[^\n])/g, "```$1\n")
      .replace(/(^|\n)```\s+([^\n]+)/g, "$1```\n$2")
  );

  if (looksLikeAsciiArt(raw)) {
    const pre = document.createElement("pre");
    pre.className = "ascii-art";
    pre.textContent = raw;
    wrap.appendChild(pre);
    return wrap;
  }

  const lines = raw.split("\n");
  let i = 0, listEl = null, listTag = "", paraLines = [];

  function flushPara() {
    if (!paraLines.length) return;
    const p = document.createElement("p");
    paraLines.forEach((ln, idx) => {
      if (idx > 0) p.appendChild(document.createElement("br"));
      appendInlineMarkdown(p, ln);
    });
    wrap.appendChild(p);
    paraLines = [];
  }
  function flushList() { if (listEl) { wrap.appendChild(listEl); listEl = null; listTag = ""; } }

  while (i < lines.length) {
    const line = lines[i];
    const fence = line.match(/^```([A-Za-z0-9_+-]*)\s*$/);
    if (fence) {
      flushPara(); flushList();
      const lang = fence[1] || "code";
      const codeLines = [];
      i++;
      while (i < lines.length && !/^```\s*$/.test(lines[i])) { codeLines.push(lines[i]); i++; }
      const codeText = codeLines.join("\n");
      const box = document.createElement("div"); box.className = "code-wrap";
      const bar = document.createElement("div"); bar.className = "code-bar";
      const lspan = document.createElement("span"); lspan.textContent = lang;
      bar.appendChild(lspan); bar.appendChild(makeCopyButton(() => codeText, "Copy code"));
      const pre = document.createElement("pre");
      const codeEl = document.createElement("code"); codeEl.textContent = codeText;
      pre.appendChild(codeEl); box.appendChild(bar); box.appendChild(pre);
      wrap.appendChild(box);
      i++; continue;
    }

    const trim = line.trim();
    if (!trim) { flushPara(); flushList(); i++; continue; }

    if (trim.startsWith("|") && i + 1 < lines.length && /^\|[\s:|-]+\|?$/.test(lines[i + 1].trim())) {
      flushPara(); flushList();
      const parseRow = r => r.replace(/^\||\|$/g, "").split("|").map(c => c.trim());
      const headers = parseRow(trim);
      i += 2;
      const tRows = [];
      while (i < lines.length && lines[i].trim().startsWith("|")) {
        tRows.push(parseRow(lines[i].trim()));
        i++;
      }
      wrap.appendChild(buildHtmlTable(headers, tRows));
      continue;
    }

    const hm = trim.match(/^(#{1,4})\s+(.+)$/);
    if (hm) {
      flushPara(); flushList();
      const h = document.createElement(hm[1].length <= 2 ? "h3" : "h4");
      appendInlineMarkdown(h, hm[2]);
      wrap.appendChild(h); i++; continue;
    }

    const ulm = trim.match(/^(?:[-*•])\s+(.+)$/);
    if (ulm) {
      flushPara();
      if (listTag !== "ul") { flushList(); listTag = "ul"; listEl = document.createElement("ul"); }
      const li = document.createElement("li");
      appendInlineMarkdown(li, ulm[1]); listEl.appendChild(li); i++; continue;
    }

    const olm = trim.match(/^\d+(?:\.|(?:\s*[-—]))\s+(.+)$/);
    if (olm) {
      flushPara();
      if (listTag !== "ol") { flushList(); listTag = "ol"; listEl = document.createElement("ol"); }
      const li = document.createElement("li");
      appendInlineMarkdown(li, olm[1]); listEl.appendChild(li); i++; continue;
    }

    flushList();
    paraLines.push(line);
    i++;
  }
  flushPara(); flushList();
  return wrap;
}

function saveChatSession() {
  try { sessionStorage.setItem(CHAT_STORAGE_KEY, JSON.stringify(chatHistory.slice(-40))); } catch (e) {}
}

function renderAttachmentsBlock(attachments) {
  if (!Array.isArray(attachments) || !attachments.length) return null;
  const bar = document.createElement("div");
  bar.className = "attachments-bar";
  attachments.forEach(att => {
    if (!att || !att.url) return;
    const card = document.createElement("div");
    card.className = "attachment-card";
    const info = document.createElement("div");
    info.className = "attachment-meta";
    const fmtLabel = String(att.format || "xlsx").toUpperCase();
    info.textContent = "📎 " + (att.filename || "attachment")
      + " (" + fmtLabel + " • " + (att.row_count || 0) + " rows • " + formatBytes(att.size_bytes || 0) + ")";
    const dl = document.createElement("a");
    dl.className = "btn primary";
    dl.style.textDecoration = "none";
    dl.style.padding = "5px 11px";
    dl.style.fontSize = "0.78rem";
    dl.href = att.url;
    dl.download = att.filename || "";
    dl.textContent = "Download " + fmtLabel;
    card.appendChild(info);
    card.appendChild(dl);
    bar.appendChild(card);
  });
  return bar.children.length ? bar : null;
}

function createBubbleElement(who, text, metaText = "", userPrompt = "", attachments = [], opts = {}) {
  const log = document.getElementById("chat-log");
  const targetParent = opts.parent || log;
  const div = document.createElement("div");
  div.className = "msg " + (who === "user" ? "user" : "baxx");
  if (who === "user") {
    const userDocs = Array.isArray(opts.attachedDocs) ? opts.attachedDocs.filter(Boolean) : [];
    if (userDocs.length) {
      const docsBar = document.createElement("div");
      docsBar.className = "msg-user-docs";
      userDocs.forEach(dname => {
        const chip = document.createElement("span");
        chip.className = "msg-user-doc-chip";
        const isImg = /\.(png|jpe?g|webp|bmp|tiff?|gif)$/i.test(String(dname || ""));
        chip.textContent = (isImg ? "🖼 " : "📄 ") + dname;
        docsBar.appendChild(chip);
      });
      div.appendChild(docsBar);
      const txtEl = document.createElement("div");
      txtEl.textContent = text;
      div.appendChild(txtEl);
    } else {
      div.textContent = text;
    }
  } else {
    const head = document.createElement("div");
    head.className = "msg-head";
    const role = document.createElement("span");
    role.className = "msg-role";
    const pname = (document.getElementById("chat-account-name") || {}).textContent || "Baxx";
    let cleanMeta = String(metaText || "").trim();
    const dupPrefix = "Baxx • " + pname + " • ";
    if (cleanMeta.startsWith(dupPrefix)) cleanMeta = cleanMeta.slice(dupPrefix.length).trim();
    role.textContent = "Baxx • " + pname + (cleanMeta ? (" • " + cleanMeta) : "");
    head.appendChild(role);

    const actions = document.createElement("div");
    actions.className = "row";
    actions.style.gap = "6px";
    actions.appendChild(makeCopyButton(() => div.dataset.rawText || text, "Copy"));

    const upBtn = document.createElement("button");
    upBtn.type = "button";
    upBtn.className = "copy-btn";
    upBtn.textContent = "👍";
    upBtn.title = "Good answer (adapt & save for training)";
    actions.appendChild(upBtn);

    const dnBtn = document.createElement("button");
    dnBtn.type = "button";
    dnBtn.className = "copy-btn";
    dnBtn.textContent = "👎";
    dnBtn.title = "Needs improvement";
    actions.appendChild(dnBtn);

    const teachBtn = document.createElement("button");
    teachBtn.type = "button";
    teachBtn.className = "copy-btn";
    teachBtn.textContent = "Teach";
    teachBtn.title = "Provide preferred answer to adapt Baxx";
    actions.appendChild(teachBtn);

    const repBtn = document.createElement("button");
    repBtn.type = "button";
    repBtn.className = "copy-btn";
    repBtn.textContent = "Report";
    actions.appendChild(repBtn);
    head.appendChild(actions);

    let teachBox = null;
    upBtn.onclick = async () => {
      upBtn.disabled = true;
      try {
        await apiPost("/api/chat/feedback", {
          rating: "up",
          prompt: div.dataset.userPrompt || userPrompt || lastPromptMessage || "",
          output: div.dataset.rawText || text,
          chat_id: activeChatId || "",
        });
        upBtn.textContent = "👍 ✓";
        toast("Saved positive feedback for adaptation & LoRA curation.");
        refreshAdaptive().catch(() => {});
      } catch (err) { upBtn.disabled = false; toast(err.message, "err"); }
    };
    dnBtn.onclick = async () => {
      dnBtn.disabled = true;
      try {
        await apiPost("/api/chat/feedback", {
          rating: "down",
          prompt: div.dataset.userPrompt || userPrompt || lastPromptMessage || "",
          output: div.dataset.rawText || text,
          chat_id: activeChatId || "",
        });
        dnBtn.textContent = "👎 ✓";
        toast("Recorded negative feedback.");
        refreshAdaptive().catch(() => {});
      } catch (err) { dnBtn.disabled = false; toast(err.message, "err"); }
    };
    teachBtn.onclick = () => {
      if (!teachBox) {
        teachBox = document.createElement("div");
        teachBox.style.cssText = "display:none; margin-top:8px; padding:8px; border:1px solid var(--border); border-radius:8px; background:var(--panel-2, rgba(0,0,0,0.2));";
        const ta = document.createElement("textarea");
        ta.placeholder = "Write the ideal response Baxx should have given…";
        ta.style.minHeight = "64px";
        const row = document.createElement("div");
        row.className = "row"; row.style.marginTop = "6px"; row.style.gap = "6px";
        const sv = document.createElement("button");
        sv.type = "button"; sv.className = "btn good"; sv.textContent = "Save Correction";
        const cn = document.createElement("button");
        cn.type = "button"; cn.className = "btn"; cn.textContent = "Cancel";
        row.appendChild(sv); row.appendChild(cn);
        teachBox.appendChild(ta); teachBox.appendChild(row);
        cn.onclick = () => { teachBox.style.display = "none"; };
        sv.onclick = async () => {
          if (!ta.value.trim()) return;
          sv.disabled = true;
          try {
            await apiPost("/api/chat/feedback", {
              rating: "correct",
              prompt: div.dataset.userPrompt || userPrompt || lastPromptMessage || "",
              output: div.dataset.rawText || text,
              corrected_output: ta.value.trim(),
              chat_id: activeChatId || "",
            });
            teachBox.style.display = "none";
            teachBtn.textContent = "Taught ✓";
            teachBtn.disabled = true;
            toast("Saved corrected response for training.");
            refreshAdaptive().catch(() => {});
          } catch (err) { sv.disabled = false; toast(err.message, "err"); }
        };
        div.appendChild(teachBox);
      }
      teachBox.style.display = teachBox.style.display === "none" ? "block" : "none";
    };

    const bodyWrap = document.createElement("div");
    bodyWrap.className = "bubble-body";
    bodyWrap.appendChild(renderMarkdownSafe(text));
    const attBlock = renderAttachmentsBlock(attachments);
    if (attBlock) bodyWrap.appendChild(attBlock);

    let repForm = null;
    repBtn.onclick = () => {
      if (!repForm) {
        repForm = document.createElement("div");
        repForm.style.display = "none";
        repForm.style.marginTop = "8px";
        repForm.style.padding = "8px";
        repForm.style.border = "1px solid var(--border)";
        repForm.style.borderRadius = "8px";
        repForm.style.background = "var(--panel-2, rgba(0,0,0,0.2))";
        const repRow = document.createElement("div");
        repRow.className = "row";
        repRow.style.gap = "6px";
        const sel = document.createElement("select");
        sel.style.width = "auto";
        [
          ["incorrect_output", "Incorrect Output"],
          ["error", "Error"],
          ["unwanted_behavior", "Unwanted Manner"],
          ["formatting", "Hard to Read"],
          ["other", "Other"],
        ].forEach(([val, lbl]) => {
          const o = document.createElement("option");
          o.value = val; o.textContent = lbl;
          sel.appendChild(o);
        });
        const noteIn = document.createElement("input");
        noteIn.type = "text";
        noteIn.placeholder = "What went wrong? (optional)";
        noteIn.style.flex = "1";
        noteIn.style.minWidth = "140px";
        const saveRep = document.createElement("button");
        saveRep.type = "button"; saveRep.className = "btn danger"; saveRep.textContent = "Save Report";
        const cancelRep = document.createElement("button");
        cancelRep.type = "button"; cancelRep.className = "btn"; cancelRep.textContent = "Cancel";
        repRow.appendChild(sel); repRow.appendChild(noteIn); repRow.appendChild(saveRep); repRow.appendChild(cancelRep);
        repForm.appendChild(repRow);
        cancelRep.onclick = () => { repForm.style.display = "none"; };
        saveRep.onclick = async () => {
          saveRep.disabled = true;
          try {
            const res = await apiPost("/api/reports", {
              reason: sel.value,
              note: noteIn.value.trim(),
              prompt: div.dataset.userPrompt || userPrompt || lastPromptMessage || "",
              output: div.dataset.rawText || text,
            });
            repForm.style.display = "none";
            repBtn.textContent = "Reported ✓";
            repBtn.disabled = true;
            toast("Saved debug report " + (res.report && res.report.report_id ? res.report.report_id : "") + " (with telemetry & system state)");
            await refreshReports();
          } catch (err) {
            toast(err.message, "err");
            saveRep.disabled = false;
          }
        };
        div.appendChild(repForm);
      }
      repForm.style.display = repForm.style.display === "none" ? "block" : "none";
    };

    div.dataset.rawText = text;
    div.dataset.userPrompt = userPrompt || lastPromptMessage || "";
    div.appendChild(head);
    div.appendChild(bodyWrap);
  }
  targetParent.appendChild(div);
  if (!opts.skipScroll && !opts.parent) {
    log.scrollTop = log.scrollHeight;
  }
  return div;
}

function appendChatBubble(text, who, record = true, metaText = "", userPrompt = "", attachments = [], opts = {}) {
  const attachedDocs = Array.isArray(opts.attachedDocs) ? opts.attachedDocs.filter(Boolean) : [];
  if (record) {
    const rec = { who, text, metaText, userPrompt, attachments };
    if (attachedDocs.length) rec.attached_docs = attachedDocs;
    chatHistory.push(rec);
    saveChatSession();
  }
  return createBubbleElement(who, text, metaText, userPrompt, attachments, { attachedDocs });
}

function renderChatWelcome() {
  const log = document.getElementById("chat-log");
  log.innerHTML = "";
  const div = document.createElement("div");
  div.className = "welcome-hero";
  const h = document.createElement("h2");
  h.textContent = "What can I help you with today?";
  const sub = document.createElement("div");
  sub.className = "muted";
  sub.textContent = "Private local AI with account isolation, symbolic math, SQLite tools, and memory.";
  div.appendChild(h);
  div.appendChild(sub);
  const chips = document.createElement("div");
  chips.className = "starter-chips";
  [
    "Solve x^2 - 5*x + 6 = 0",
    "Integrate x^2 from 0 to 3",
    "Show git summary and symbols in core/accounts.py",
    "List databases and tables in workspace.db",
  ].forEach(prompt => {
    const cb = document.createElement("button");
    cb.type = "button"; cb.className = "chip-btn"; cb.textContent = prompt;
    cb.onclick = () => {
      document.getElementById("chat-input").value = prompt;
      document.getElementById("chat-form").requestSubmit();
    };
    chips.appendChild(cb);
  });
  div.appendChild(chips);
  log.appendChild(div);
}

function renderContinuationActions(pending) {
  document.querySelectorAll(".baxx-continuation-bar").forEach(el => el.remove());
  if (!pending) return;
  const log = document.getElementById("chat-log");
  if (!log) return;
  const bar = document.createElement("div");
  bar.className = "baxx-continuation-bar row";
  bar.style.cssText = "gap:8px;margin:4px 0 12px 0;align-items:center;";
  const note = document.createElement("span");
  note.textContent = "Paused — resume this response?";
  note.style.cssText = "font-size:12px;opacity:0.8;";
  const contBtn = document.createElement("button");
  contBtn.type = "button"; contBtn.className = "btn primary"; contBtn.textContent = "Continue";
  const skipBtn = document.createElement("button");
  skipBtn.type = "button"; skipBtn.className = "btn"; skipBtn.textContent = "Skip";
  contBtn.onclick = async () => {
    contBtn.disabled = true; skipBtn.disabled = true; contBtn.textContent = "Continuing…";
    try {
      const res = await apiPost("/api/chat/continue", {});
      if (res && res.handled) {
        const bubbles = log.querySelectorAll(".bubble.baxx");
        const last = bubbles[bubbles.length - 1];
        const nextText = res.reply || "";
        if (last && nextText) {
          last.dataset.rawText = nextText;
          const body = last.querySelector(".bubble-body");
          if (body) { body.innerHTML = ""; body.appendChild(renderMarkdownSafe(nextText)); }
        }
        if (chatHistory.length && chatHistory[chatHistory.length - 1].who === "baxx" && nextText) {
          chatHistory[chatHistory.length - 1].text = nextText;
          saveChatSession();
        }
      }
      renderContinuationActions(Boolean(res && res.continuation_pending));
    } catch (err) {
      toast((err && err.message) || "Could not continue response.", "err");
      contBtn.disabled = false; skipBtn.disabled = false; contBtn.textContent = "Continue";
    }
  };
  skipBtn.onclick = async () => {
    contBtn.disabled = true; skipBtn.disabled = true;
    try { await apiPost("/api/chat/skip", {}); } catch (e) {}
    bar.remove();
  };
  bar.appendChild(note); bar.appendChild(contBtn); bar.appendChild(skipBtn);
  log.appendChild(bar);
  log.scrollTop = log.scrollHeight;
}

function showCaptchaBanner(cap) {
  const box = document.getElementById("chat-captcha-banner");
  if (!box || !cap || !cap.url) return;
  box.innerHTML = "";
  const txt = document.createElement("div");
  const eng = cap.engine ? (" (" + cap.engine + " profile)") : "";
  txt.textContent = "Human verification required at " + cap.url + eng + (cap.title ? (" — " + cap.title) : "") + ".";
  const row = document.createElement("div");
  row.className = "row"; row.style.marginTop = "8px";
  const openBtn = document.createElement("button");
  openBtn.type = "button"; openBtn.className = "btn primary"; openBtn.textContent = "Open in Baxx Browser";
  openBtn.onclick = async () => {
    try {
      openBtn.disabled = true;
      const res = await apiPost("/api/browser/captcha-open", { url: cap.url });
      if (res.ok) toast(res.note || "Opened page in Baxx browser. Solve the check, then click Continue / Retry.");
      else toast(res.reason || res.error || "Could not open browser window.", "err");
    } catch (err) {
      toast(err.message, "err");
    } finally {
      openBtn.disabled = false;
    }
  };
  const retryBtn = document.createElement("button");
  retryBtn.type = "button"; retryBtn.className = "btn good"; retryBtn.textContent = "Continue / Retry";
  retryBtn.onclick = async () => {
    try {
      retryBtn.disabled = true;
      await apiPost("/api/browser/captcha-complete", {});
      box.style.display = "none";
      if (lastPromptMessage) await sendChat(lastPromptMessage, [], lastPromptAttachedDocs);
    } catch (err) {
      toast(err.message, "err");
      retryBtn.disabled = false;
    }
  };
  const dismissBtn = document.createElement("button");
  dismissBtn.type = "button"; dismissBtn.className = "btn"; dismissBtn.textContent = "Dismiss";
  dismissBtn.onclick = async () => {
    box.style.display = "none";
    try { await apiPost("/api/browser/captcha-complete", {}); } catch (e) {}
  };
  row.appendChild(openBtn); row.appendChild(retryBtn); row.appendChild(dismissBtn);
  box.appendChild(txt); box.appendChild(row);
  box.style.display = "block";
}

function showApprovalPrompt(ap) {
  const approvalBox = document.getElementById("chat-approval");
  approvalBox.innerHTML = "";
  const txt = document.createElement("div");
  txt.textContent = 'Permission requested: Baxx wants to run "' + ap.tool + '"' + (ap.detail ? (" (" + ap.detail + ")") : "") + ".";
  const row = document.createElement("div");
  row.className = "row"; row.style.marginTop = "8px";
  const onceBtn = document.createElement("button");
  onceBtn.type = "button"; onceBtn.className = "btn primary"; onceBtn.textContent = "Allow Once";
  onceBtn.onclick = async () => { await sendChat(lastPromptMessage, [ap.tool, ap.capability].filter(Boolean), lastPromptAttachedDocs); };
  const alwaysBtn = document.createElement("button");
  alwaysBtn.type = "button"; alwaysBtn.className = "btn good"; alwaysBtn.textContent = "Always Allow";
  alwaysBtn.onclick = async () => {
    try {
      await apiPost("/api/tools/approve", { tool: ap.tool, policy: "allow" });
      await refreshTools();
      await sendChat(lastPromptMessage, [ap.tool], lastPromptAttachedDocs);
    } catch (err) { toast(err.message, "err"); }
  };
  const cancelBtn = document.createElement("button");
  cancelBtn.type = "button"; cancelBtn.className = "btn"; cancelBtn.textContent = "Keep Blocked";
  cancelBtn.onclick = () => { approvalBox.style.display = "none"; };
  row.appendChild(onceBtn); row.appendChild(alwaysBtn); row.appendChild(cancelBtn);
  approvalBox.appendChild(txt); approvalBox.appendChild(row);
  approvalBox.style.display = "block";
}

let lastPromptAttachedDocs = [];

async function sendChat(msg, approvedTools = [], attachedDocs = []) {
  const approvalBox = document.getElementById("chat-approval");
  approvalBox.style.display = "none";
  const captchaBox = document.getElementById("chat-captcha-banner");
  if (captchaBox) captchaBox.style.display = "none";
  lastPromptMessage = msg;
  const cleanAttachedDocs = Array.isArray(attachedDocs) ? attachedDocs.filter(Boolean) : [];
  lastPromptAttachedDocs = cleanAttachedDocs;

  const statusBar = document.getElementById("chat-live-status");
  const phaseText = document.getElementById("chat-phase-text");
  const elapsedEl = document.getElementById("chat-elapsed");
  const sendBtn = document.getElementById("chat-send");
  if (activeChatAbort) activeChatAbort.abort();
  activeChatAbort = new AbortController();

  statusBar.classList.add("show");
  phaseText.textContent = "Connecting…";
  sendBtn.disabled = true;
  const startedAt = performance.now();
  const timerId = setInterval(() => {
    elapsedEl.textContent = ((performance.now() - startedAt) / 1000).toFixed(1) + "s";
  }, 100);

  let streamBubble = null;
  let streamedRaw = "";

  try {
    const res = await fetch("/api/chat/stream", {
      method: "POST",
      credentials: "same-origin",
      signal: activeChatAbort.signal,
      headers: { "Content-Type": "application/json", "X-Baxx-CSRF": CSRF },
      body: JSON.stringify({ message: msg, approved_tools: approvedTools, attached_docs: cleanAttachedDocs }),
    });
    if (!res.ok || !res.body) {
      const errData = await res.json().catch(() => ({}));
      throw new Error(errData.error || ("HTTP " + res.status));
    }

    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    let finalDone = null;
    let approvalEvt = null;
    const toolEvents = [];

    while (true) {
      const { value, done } = await reader.read();
      if (value) buffer += decoder.decode(value, { stream: !done });
      else if (done) buffer += decoder.decode();
      buffer = buffer.replace(/\r\n/g, "\n");
      const blocks = buffer.split("\n\n");
      buffer = done ? "" : (blocks.pop() || "");
      if (done && !buffer && blocks.length && !blocks[blocks.length - 1].trim()) blocks.pop();

      for (const blk of blocks) {
        if (!blk || !blk.trim()) continue;
        let evName = "message";
        const dataLines = [];
        blk.split("\n").forEach(ln => {
          if (ln.startsWith("event:")) evName = ln.slice(6).trim();
          else if (ln.startsWith("data:")) dataLines.push(ln.slice(5).trim());
        });
        if (!dataLines.length) continue;
        let obj;
        try { obj = JSON.parse(dataLines.join("\n")); } catch (e) { continue; }

        if (evName === "status" && obj.message) {
          phaseText.textContent = obj.message;
        } else if (evName === "tool" && obj.message) {
          phaseText.textContent = obj.message;
          toolEvents.push({ name: obj.tool || obj.stage || "tool", ok: obj.ok !== false, duration_ms: obj.duration_ms, args: obj.args || {}, result: obj.message });
        } else if (evName === "delta" && obj.text) {
          streamedRaw += obj.text;
          if (!streamBubble) streamBubble = createBubbleElement("baxx", streamedRaw, "", msg);
          else {
            streamBubble.dataset.rawText = streamedRaw;
            const body = streamBubble.querySelector(".bubble-body");
            if (body) { body.textContent = streamedRaw; }
            const log = document.getElementById("chat-log");
            log.scrollTop = log.scrollHeight;
          }
        } else if (evName === "approval") {
          approvalEvt = obj;
        } else if (evName === "done") {
          finalDone = obj;
        } else if (evName === "error") {
          throw new Error(obj.error || "Stream failed");
        }
      }
      if (done) break;
    }

    const finalText = (finalDone && finalDone.reply) ? finalDone.reply : (streamedRaw || "(done)");
    const finalAtts = (finalDone && Array.isArray(finalDone.attachments)) ? finalDone.attachments : [];
    const dur = (finalDone && finalDone.duration_ms) ? (Math.round(finalDone.duration_ms) + " ms") : "";
    if (streamBubble) {
      streamBubble.dataset.rawText = finalText;
      streamBubble.dataset.userPrompt = msg;
      const body = streamBubble.querySelector(".bubble-body");
      if (body) {
        body.innerHTML = "";
        body.appendChild(renderMarkdownSafe(finalText));
        const attBlock = renderAttachmentsBlock(finalAtts);
        if (attBlock) body.appendChild(attBlock);
        if (toolEvents.length && window.BaxxUI && window.BaxxUI.renderToolCallCard) {
          toolEvents.forEach((te) => body.appendChild(window.BaxxUI.renderToolCallCard(te.name, te)));
        }
      }
      chatHistory.push({ who: "baxx", text: finalText, metaText: dur, userPrompt: msg, attachments: finalAtts });
      saveChatSession();
    } else if (finalText) {
      appendChatBubble(finalText, "baxx", true, dur, msg, finalAtts);
    }

    const ap = (finalDone && finalDone.approval_needed) || approvalEvt;
    if (ap) showApprovalPrompt(ap);
    if (finalDone && finalDone.captcha_challenge && finalDone.captcha_challenge.url) {
      showCaptchaBanner(finalDone.captcha_challenge);
    }
    if (finalDone && finalDone.curiosity_prompt && finalDone.curiosity_prompt.question) {
      showCuriosityDialog(finalDone.curiosity_prompt);
    }
    if (finalDone && finalDone.api_recovery_prompt && finalDone.api_recovery_prompt.original_prompt) {
      showApiRecoveryDialog(finalDone.api_recovery_prompt);
    }
    renderContinuationActions(Boolean(finalDone && finalDone.continuation_pending));
    if (finalDone && finalDone.chats_view) {
      renderChatsView(finalDone.chats_view, { loadMessages: false });
    } else {
      refreshChats({ loadMessages: false }).catch(() => {});
      refreshAdaptive().catch(() => {});
      refreshTraining().catch(() => {});
      refreshPersona().catch(() => {});
    }
  } catch (err) {
    if (err.name === "AbortError") toast("Request cancelled.", "err");
    else if (err && err.message === "Failed to fetch") {
      throw new Error("Failed to fetch (Baxx Web UI server stopped or unreachable).");
    } else throw err;
  } finally {
    clearInterval(timerId);
    statusBar.classList.remove("show");
    sendBtn.disabled = false;
    activeChatAbort = null;
  }
}

document.getElementById("chat-stop").addEventListener("click", () => {
  if (activeChatAbort) activeChatAbort.abort();
});

const chatInput = document.getElementById("chat-input");
chatInput.addEventListener("input", () => {
  chatInput.style.height = "auto";
  chatInput.style.height = Math.min(chatInput.scrollHeight, 150) + "px";
});
chatInput.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey) {
    e.preventDefault();
    document.getElementById("chat-form").requestSubmit();
  }
});

document.getElementById("chat-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const msg = chatInput.value.trim();
  if (!msg) return;
  const log = document.getElementById("chat-log");
  if (!chatHistory.length && log.querySelector(".starter-chips")) log.innerHTML = "";
  const turnDocs = pendingChatDocs.map(d => d.title).filter(Boolean);
  if (pendingChatDocs.length) {
    pendingChatDocs = [];
    renderPendingChatDocs();
  }
  appendChatBubble(msg, "user", true, "", "", [], { attachedDocs: turnDocs });
  chatInput.value = "";
  chatInput.style.height = "auto";
  try { await sendChat(msg, [], turnDocs); }
  catch (err) {
    if (err.name !== "AbortError") {
      appendChatBubble("**Error:** " + (err.message || "Chat request failed."), "baxx");
      toast(err.message || "Chat request failed.", "err");
    }
  }
});

function renderChatMessages(msgs, opts = {}) {
  chatHistory = [];
  const log = document.getElementById("chat-log");
  log.innerHTML = "";
  const list = Array.isArray(msgs) ? msgs : [];
  if (!list.length) {
    renderChatWelcome();
  } else {
    const showAll = Boolean(opts.showAll);
    const serverTrunc = Number(opts.truncatedCount || 0);
    const sliceStart = (!showAll && list.length > INITIAL_CHAT_MSG_LIMIT) ? (list.length - INITIAL_CHAT_MSG_LIMIT) : 0;
    const shown = sliceStart > 0 ? list.slice(sliceStart) : list;
    const hiddenTotal = serverTrunc + sliceStart;
    const frag = document.createDocumentFragment();
    if (hiddenTotal > 0 && activeChatId) {
      const olderBar = document.createElement("div");
      olderBar.className = "row";
      olderBar.style.justifyContent = "center";
      olderBar.style.marginBottom = "6px";
      const loadBtn = document.createElement("button");
      loadBtn.type = "button";
      loadBtn.className = "btn";
      const stepNext = shown.length + 120;
      loadBtn.textContent = "Showing latest " + shown.length + " messages (" + hiddenTotal + " earlier) — Load more";
      loadBtn.onclick = async () => {
        loadBtn.disabled = true;
        loadBtn.textContent = "Loading earlier messages…";
        try {
          const res = await apiGet("/api/chats?id=" + encodeURIComponent(activeChatId) + "&msg_limit=" + stepNext);
          const ch = res.chat || {};
          renderChatMessages(ch.messages || [], {
            showAll: true,
            truncatedCount: ch.truncated_messages || 0,
          });
          log.scrollTop = 0;
        } catch (err) {
          toast(err.message || "Failed to load earlier messages", "err");
          loadBtn.disabled = false;
        }
      };
      olderBar.appendChild(loadBtn);
      frag.appendChild(olderBar);
    }
    shown.forEach(item => {
      const itemDocs = Array.isArray(item.attached_docs) ? item.attached_docs.filter(Boolean) : [];
      chatHistory.push({
        who: item.who || "user",
        text: item.text || "",
        metaText: item.metaText || "",
        userPrompt: item.userPrompt || "",
        attachments: item.attachments || [],
        attached_docs: itemDocs,
      });
      createBubbleElement(
        item.who || "user",
        item.text || "",
        item.metaText || "",
        item.userPrompt || "",
        item.attachments || [],
        { parent: frag, skipScroll: true, attachedDocs: itemDocs }
      );
    });
    log.appendChild(frag);
    log.scrollTop = log.scrollHeight;
  }
  saveChatSession();
}

function hideChatSummaryPrompt() {
  const box = document.getElementById("chat-summary-prompt");
  if (!box) return;
  box.style.display = "none";
  box.innerHTML = "";
}

function showSessionNextPrompt(view, headingText) {
  const box = document.getElementById("chat-summary-prompt");
  if (!box || !view) return;
  const nonEmpty = (view.recent || []).filter(c => (c.message_count || 0) > 0);
  if (!nonEmpty.length && !(view.archived || []).length) {
    hideChatSummaryPrompt();
    return;
  }
  box.innerHTML = "";
  const top = document.createElement("div");
  top.style.display = "flex"; top.style.justifyContent = "space-between"; top.style.alignItems = "center"; top.style.gap = "8px";
  const title = document.createElement("strong");
  title.textContent = headingText || "Continue a previous chat or start a New Chat?";
  const dismissBtn = document.createElement("button");
  dismissBtn.type = "button"; dismissBtn.className = "btn"; dismissBtn.style.padding = "2px 8px"; dismissBtn.textContent = "×";
  dismissBtn.onclick = hideChatSummaryPrompt;
  top.appendChild(title); top.appendChild(dismissBtn);

  const row = document.createElement("div");
  row.className = "row";
  row.style.flexWrap = "wrap";
  const newBtn = document.createElement("button");
  newBtn.type = "button"; newBtn.className = "btn primary"; newBtn.textContent = "+ Start New Chat";
  newBtn.onclick = () => startNewChatSession();
  row.appendChild(newBtn);

  nonEmpty.slice(0, 3).forEach(c => {
    const cb = document.createElement("button");
    cb.type = "button"; cb.className = "btn";
    cb.textContent = 'Continue "' + (c.title || c.id) + '" (' + (c.message_count || 0) + " msgs)";
    cb.onclick = () => switchToChat(c.id);
    row.appendChild(cb);
  });

  box.appendChild(top);
  box.appendChild(row);
  box.style.display = "flex";
}

function showChatSummaryPrompt(summaryObj, headingText, opts = {}) {
  const box = document.getElementById("chat-summary-prompt");
  if (!box || !summaryObj) return;
  box.innerHTML = "";
  const top = document.createElement("div");
  top.style.display = "flex"; top.style.justifyContent = "space-between"; top.style.alignItems = "center"; top.style.gap = "8px";
  const title = document.createElement("strong");
  title.textContent = (headingText || "Chat Summary") + ": " + (summaryObj.title || summaryObj.id);
  const dismissBtn = document.createElement("button");
  dismissBtn.type = "button"; dismissBtn.className = "btn"; dismissBtn.style.padding = "2px 8px"; dismissBtn.textContent = "×";
  dismissBtn.onclick = hideChatSummaryPrompt;
  top.appendChild(title); top.appendChild(dismissBtn);

  const body = document.createElement("div");
  body.className = "muted"; body.style.fontSize = "0.84rem";
  body.textContent = summaryObj.summary || "No summary generated.";

  const ask = document.createElement("div");
  ask.style.fontSize = "0.83rem";
  ask.textContent = opts.required
    ? "This chat is not closed yet. Please give closing feedback (Save or Delete) before starting a New Chat:"
    : "Do you want to save this chat or delete it?";

  const fbInput = document.createElement("input");
  fbInput.type = "text";
  fbInput.placeholder = "Optional closing feedback (e.g. helpful, issue note)…";
  fbInput.style.width = "100%";
  fbInput.style.fontSize = "0.82rem";

  const row = document.createElement("div");
  row.className = "row";
  const saveBtn = document.createElement("button");
  saveBtn.type = "button"; saveBtn.className = "btn good"; saveBtn.textContent = "Save Chat";
  saveBtn.onclick = async () => {
    saveBtn.disabled = true;
    try {
      const res = await apiPost("/api/chats/save", { id: summaryObj.id, feedback: fbInput.value.trim() });
      if (res.view) renderChatsView(res.view, { loadMessages: false });
      toast("Chat saved & closed: " + (summaryObj.title || summaryObj.id));
      showSessionNextPrompt(res.view || cachedChatsView, "Feedback recorded & chat closed — Continue a previous chat or start a New Chat?");
    } catch (err) { toast(err.message, "err"); saveBtn.disabled = false; }
  };
  const memBtn = document.createElement("button");
  memBtn.type = "button"; memBtn.className = "btn primary"; memBtn.textContent = "Save Takeaway to Memory";
  memBtn.onclick = async () => {
    memBtn.disabled = true;
    try {
      const res = await apiPost("/api/chats/remember", { id: summaryObj.id, feedback: fbInput.value.trim() });
      if (res.view) renderChatsView(res.view, { loadMessages: false });
      toast((res.stored ? "Saved chat & remembered takeaway: " : "Chat saved (already in memory): ") + (res.takeaway || ""));
      showSessionNextPrompt(res.view || cachedChatsView, "Feedback recorded & chat closed — Continue a previous chat or start a New Chat?");
    } catch (err) { toast(err.message, "err"); memBtn.disabled = false; }
  };
  const delBtn = document.createElement("button");
  delBtn.type = "button"; delBtn.className = "btn danger"; delBtn.textContent = "Delete Chat";
  delBtn.onclick = async () => {
    delBtn.disabled = true;
    try {
      const wasActive = summaryObj.id === activeChatId;
      const res = await apiPost("/api/chats/delete", { id: summaryObj.id });
      if (res.view) renderChatsView(res.view, { loadMessages: wasActive });
      toast("Deleted chat " + (summaryObj.title || summaryObj.id));
      showSessionNextPrompt(res.view || cachedChatsView, "Chat deleted — Continue a previous chat or start a New Chat?");
    } catch (err) { toast(err.message, "err"); delBtn.disabled = false; }
  };
  row.appendChild(saveBtn); row.appendChild(memBtn); row.appendChild(delBtn);
  box.appendChild(top); box.appendChild(body); box.appendChild(ask); box.appendChild(fbInput); box.appendChild(row);
  box.style.display = "flex";
}

function renderChatsView(view, opts = {}) {
  if (!view) return;
  cachedChatsView = view;
  const recent = Array.isArray(view.recent) ? view.recent : [];
  const archived = Array.isArray(view.archived) ? view.archived : [];
  const active = view.active_chat || null;
  const prevChatId = activeChatId;
  if (active && active.id) activeChatId = active.id;
  if (activeChatId !== prevChatId) {
    pendingChatDocs = [];
    renderPendingChatDocs();
    refreshRagDocs().catch(() => {});
  }

  const badgeC = document.getElementById("badge-chats");
  if (badgeC) badgeC.textContent = String(view.total_count || recent.length);

  const listEl = document.getElementById("chat-recent-list");
  if (listEl) {
    listEl.innerHTML = "";
    recent.slice(0, 5).forEach(c => {
      const wrap = document.createElement("div");
      wrap.className = "chat-item-row";

      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "chat-item-btn" + (c.id === activeChatId ? " active" : "");
      btn.title = (c.title || "New Chat") + " (" + (c.message_count || 0) + " msgs)";
      const sp = document.createElement("span");
      sp.className = "chat-item-title";
      sp.textContent = c.title || "New Chat";
      btn.appendChild(sp);
      if (c.saved) {
        const tag = document.createElement("span");
        tag.className = "chat-item-tag";
        tag.textContent = "Saved";
        btn.appendChild(tag);
      }
      btn.onclick = () => switchToChat(c.id);

      const ren = document.createElement("button");
      ren.type = "button";
      ren.className = "chat-rename-btn";
      ren.title = "Rename chat";
      ren.textContent = "✎";
      ren.onclick = (ev) => {
        ev.stopPropagation();
        wrap.innerHTML = "";
        const inp = document.createElement("input");
        inp.type = "text"; inp.value = c.title || ""; inp.className = "chat-search-input";
        inp.style.marginBottom = "0"; inp.style.flex = "1";
        const okBtn = document.createElement("button");
        okBtn.type = "button"; okBtn.className = "chat-rename-btn"; okBtn.textContent = "✓";
        const commitRename = async () => {
          const nv = inp.value.trim();
          if (!nv) { renderChatsView(cachedChatsView, { loadMessages: false }); return; }
          try {
            const res = await apiPost("/api/chats/rename", { id: c.id, title: nv });
            if (res.view) renderChatsView(res.view, { loadMessages: false });
          } catch (err) {
            toast(err.message, "err");
            renderChatsView(cachedChatsView, { loadMessages: false });
          }
        };
        okBtn.onclick = commitRename;
        inp.addEventListener("keydown", (ke) => {
          if (ke.key === "Enter") { ke.preventDefault(); commitRename(); }
          else if (ke.key === "Escape") renderChatsView(cachedChatsView, { loadMessages: false });
        });
        wrap.appendChild(inp); wrap.appendChild(okBtn);
        inp.focus(); inp.select();
      };

      wrap.appendChild(btn); wrap.appendChild(ren);
      listEl.appendChild(wrap);
    });
  }

  const archEl = document.getElementById("chat-archived-row");
  if (archEl) {
    archEl.innerHTML = "";
    if (archived.length > 0) {
      const det = document.createElement("details");
      const sum = document.createElement("summary");
      sum.textContent = archived.length + " compressed older chat(s) (.gz) — click to uncompress & open";
      det.appendChild(sum);
      archived.forEach(c => {
        const ab = document.createElement("button");
        ab.type = "button"; ab.className = "chat-item-btn";
        ab.title = "Uncompress & open: " + (c.title || "Chat") + " (" + (c.message_count || 0) + " msgs)";
        const sp = document.createElement("span");
        sp.className = "chat-item-title";
        sp.textContent = (c.title || "Chat") + (c.saved ? " ★" : "");
        const tag = document.createElement("span");
        tag.className = "chat-item-tag";
        tag.textContent = "Uncompress";
        ab.appendChild(sp);
        ab.appendChild(tag);
        ab.onclick = () => switchToChat(c.id);
        det.appendChild(ab);
      });
      archEl.appendChild(det);
    }
  }

  if (opts.loadMessages && active) {
    renderChatMessages(active.messages || [], {
      truncatedCount: active.truncated_messages || 0,
    });
  }
}

async function refreshChats(opts = {}) {
  try {
    const limitParam = opts.loadMessages ? INITIAL_CHAT_MSG_LIMIT : 1;
    const view = await apiGet("/api/chats?msg_limit=" + limitParam);
    renderChatsView(view, opts);
    if (opts.askSessionChoice && view && view.non_empty_count > 0) {
      if (view.pending_feedback_chat) {
        showChatSummaryPrompt(view.pending_feedback_chat, "Open Chat (Feedback Needed to Close)", { required: false });
      } else {
        showSessionNextPrompt(view, "Session opened — Continue a previous chat or start a New Chat?");
      }
    }
  } catch (e) {}
}

async function switchToChat(chatId) {
  try {
    const res = await apiPost("/api/chats/switch", { id: chatId });
    document.getElementById("chat-approval").style.display = "none";
    hideChatSummaryPrompt();
    if (res.view) renderChatsView(res.view, { loadMessages: true });
    if (res.was_compressed && res.chat) {
      toast("Uncompressed & opened chat: " + (res.chat.title || res.chat.id));
    }
    activateTab("chat");
  } catch (err) { toast(err.message, "err"); }
}

async function startNewChatSession() {
  try {
    const resp = await fetch("/api/chats/new", {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json", "X-Baxx-CSRF": CSRF },
      body: "{}",
    });
    const res = await resp.json();
    if (resp.status === 409 && res.needs_feedback && res.summary) {
      if (res.view) renderChatsView(res.view, { loadMessages: false });
      showChatSummaryPrompt(res.summary, "Close Chat & Submit Feedback First", { required: true });
      activateTab("chat");
      toast("Cannot jump to New Chat until closing feedback (Save or Delete) is submitted.", "err");
      return;
    }
    if (!resp.ok) throw new Error(res.error || ("HTTP " + resp.status));

    document.getElementById("chat-approval").style.display = "none";
    if (res.view) renderChatsView(res.view, { loadMessages: true });
    else renderChatMessages([]);
    if (res.previous_summary) {
      showChatSummaryPrompt(res.previous_summary, "Previous Chat Summary");
    } else {
      hideChatSummaryPrompt();
    }
    activateTab("chat");
  } catch (err) { toast(err.message, "err"); }
}

async function finishCurrentChat() {
  try {
    const res = await apiPost("/api/chats/finish", { id: activeChatId });
    if (res.view) renderChatsView(res.view, { loadMessages: false });
    if (res.summary) showChatSummaryPrompt(res.summary, "Finished Chat Summary");
  } catch (err) { toast(err.message, "err"); }
}

document.getElementById("btn-new-chat").addEventListener("click", startNewChatSession);
document.getElementById("btn-side-new-chat").addEventListener("click", startNewChatSession);
document.getElementById("btn-end-chat").addEventListener("click", finishCurrentChat);

let chatSearchTimer = null;
const chatSearchInput = document.getElementById("chat-search-input");
const chatSearchResults = document.getElementById("chat-search-results");
if (chatSearchInput && chatSearchResults) {
  chatSearchInput.addEventListener("input", () => {
    const q = chatSearchInput.value.trim();
    clearTimeout(chatSearchTimer);
    if (!q) {
      chatSearchResults.style.display = "none";
      chatSearchResults.innerHTML = "";
      return;
    }
    chatSearchTimer = setTimeout(async () => {
      try {
        const data = await apiGet("/api/chats/search?q=" + encodeURIComponent(q));
        const hits = Array.isArray(data.results) ? data.results : [];
        chatSearchResults.innerHTML = "";
        if (!hits.length) {
          const empty = document.createElement("div");
          empty.className = "muted"; empty.style.fontSize = "0.75rem"; empty.style.padding = "2px 4px";
          empty.textContent = "No matching chats.";
          chatSearchResults.appendChild(empty);
        } else {
          hits.forEach(c => {
            const btn = document.createElement("button");
            btn.type = "button"; btn.className = "chat-item-btn";
            btn.style.flexDirection = "column"; btn.style.alignItems = "stretch"; btn.style.gap = "2px";
            btn.title = c.snippet || c.title || "";
            const topRow = document.createElement("div");
            topRow.style.display = "flex"; topRow.style.alignItems = "center"; topRow.style.justifyContent = "space-between"; topRow.style.gap = "6px";
            const sp = document.createElement("span");
            sp.className = "chat-item-title";
            sp.textContent = c.title || "Chat";
            topRow.appendChild(sp);
            if (c.compressed) {
              const badge = document.createElement("span");
              badge.className = "chat-item-tag";
              badge.textContent = "Uncompress";
              topRow.appendChild(badge);
            }
            btn.appendChild(topRow);
            if (c.snippet) {
              const sn = document.createElement("span");
              sn.className = "muted"; sn.style.fontSize = "0.71rem";
              sn.style.overflow = "hidden"; sn.style.textOverflow = "ellipsis"; sn.style.whiteSpace = "nowrap";
              sn.textContent = c.snippet;
              btn.appendChild(sn);
            }
            btn.onclick = async () => {
              chatSearchInput.value = "";
              chatSearchResults.style.display = "none";
              await switchToChat(c.id);
            };
            chatSearchResults.appendChild(btn);
          });
        }
        chatSearchResults.style.display = "flex";
      } catch (e) {}
    }, 150);
  });
}

document.getElementById("account-create-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    const res = await apiPost("/api/accounts", {
      name: document.getElementById("account-name").value.trim(),
      description: document.getElementById("account-desc").value.trim(),
      activate: true,
    });
    toast("Created & switched to account: " + res.account.name);
    document.getElementById("account-name").value = "";
    document.getElementById("account-desc").value = "";
    await onAccountSwitched();
  } catch (err) { toast(err.message, "err"); }
});

function _ragScope() {
  const cb = document.getElementById("rag-scope-all");
  return (cb && cb.checked) ? "all" : "chat";
}

let pendingChatDocs = [];

function renderPendingChatDocs() {
  const bar = document.getElementById("chat-rag-chips");
  if (!bar) return;
  bar.innerHTML = "";
  if (!pendingChatDocs.length) {
    bar.classList.remove("show");
    return;
  }
  bar.classList.add("show");
  pendingChatDocs.forEach((d, idx) => {
    const chip = document.createElement("span");
    chip.className = "chat-rag-chip";
    chip.title = "Staged for your next prompt only (" + (d.chunks || 0) + " chunks)";
    const lbl = document.createElement("span");
    const isImg = /\.(png|jpe?g|webp|bmp|tiff?|gif)$/i.test(String(d.title || ""));
    lbl.textContent = (isImg ? "🖼 " : "📄 ") + d.title + " · " + (d.chunks || 0) + "c";
    const del = document.createElement("button");
    del.type = "button";
    del.title = "Remove from this prompt";
    del.textContent = "×";
    del.onclick = () => {
      pendingChatDocs.splice(idx, 1);
      renderPendingChatDocs();
    };
    chip.appendChild(lbl);
    chip.appendChild(del);
    bar.appendChild(chip);
  });
}

function _chatTitleForId(cid) {
  const clean = String(cid || "").trim();
  if (!clean) return "Legacy / Unscoped";
  if (cachedChatsView) {
    if (cachedChatsView.active_chat && cachedChatsView.active_chat.id === clean) {
      return cachedChatsView.active_chat.title || clean;
    }
    const lists = [cachedChatsView.recent || [], cachedChatsView.archived || []];
    for (const lst of lists) {
      const hit = lst.find(c => c && c.id === clean);
      if (hit) return hit.title || clean;
    }
  }
  return clean;
}

function _selectedRagChatId() {
  const sel = document.getElementById("rag-chat-filter");
  if (!sel || !sel.value || sel.value === "__active__") return activeChatId || "";
  if (sel.value === "__legacy__") return "";
  return sel.value;
}

function _syncRagChatFilterOptions() {
  const sel = document.getElementById("rag-chat-filter");
  if (!sel) return;
  const prev = sel.value || "__active__";
  sel.innerHTML = "";
  const optActive = document.createElement("option");
  optActive.value = "__active__";
  optActive.textContent = "Current chat: " + _chatTitleForId(activeChatId);
  sel.appendChild(optActive);

  const seen = new Set(activeChatId ? [activeChatId] : []);
  const allChats = []
    .concat((cachedChatsView && cachedChatsView.recent) || [])
    .concat((cachedChatsView && cachedChatsView.archived) || []);
  allChats.forEach(c => {
    if (!c || !c.id || seen.has(c.id)) return;
    seen.add(c.id);
    const o = document.createElement("option");
    o.value = c.id;
    o.textContent = (c.title || c.id) + " (" + (c.message_count || 0) + " msgs)";
    sel.appendChild(o);
  });

  const optLeg = document.createElement("option");
  optLeg.value = "__legacy__";
  optLeg.textContent = "Legacy / Unscoped docs";
  sel.appendChild(optLeg);

  if (Array.from(sel.options).some(o => o.value === prev)) sel.value = prev;
  else sel.value = "__active__";
}

function _makeRagDocChip(d, scopeMode, targetChatId) {
  const chip = document.createElement("span");
  chip.className = "pill";
  chip.style.gap = "6px";
  const lbl = document.createElement("span");
  const isImg = /\.(png|jpe?g|webp|bmp|tiff?|gif)$/i.test(String(d.title || ""));
  lbl.textContent = (isImg ? "🖼 " : "📄 ") + d.title + " (" + d.chunks + " chunks)";
  const del = document.createElement("button");
  del.type = "button";
  del.title = "Delete indexed document";
  del.textContent = "×";
  del.style.cssText = "background:transparent; border:0; color:var(--muted); cursor:pointer; font-weight:700; padding:0 2px; line-height:1;";
  del.onclick = async () => {
    del.disabled = true;
    try {
      await apiPost("/api/rag/delete", { source: d.source, chat_id: d.chat_id || targetChatId || "", scope: scopeMode });
      await refreshRagDocs();
      toast("Deleted indexed document: " + d.title);
    } catch (err) { del.disabled = false; toast(err.message, "err"); }
  };
  chip.appendChild(lbl);
  chip.appendChild(del);
  return chip;
}

function renderRagDocsList(docs, enabled = true, reason = "") {
  const box = document.getElementById("rag-docs-list");
  if (!box) return;
  box.innerHTML = "";
  if (enabled === false) {
    const m = document.createElement("span");
    m.className = "muted";
    m.textContent = "RAG tool is disabled in this account (" + (reason || "general tools only") + "). Enable it in Tools & Store for this account.";
    box.appendChild(m);
    return;
  }
  const scope = _ragScope();
  const selChat = _selectedRagChatId();
  if (!docs || !docs.length) {
    const m = document.createElement("span");
    m.className = "muted";
    m.textContent = scope === "all"
      ? "No documents indexed in this account yet."
      : ("No documents attached to '" + _chatTitleForId(selChat) + "' yet. Attach a file from Chat or upload below.");
    box.appendChild(m);
    return;
  }
  if (scope === "all") {
    const groups = new Map();
    docs.forEach(d => {
      const key = String(d.chat_id || "");
      if (!groups.has(key)) groups.set(key, []);
      groups.get(key).push(d);
    });
    const orderedKeys = Array.from(groups.keys()).sort((a, b) => {
      if (a === activeChatId) return -1;
      if (b === activeChatId) return 1;
      if (!a) return 1;
      if (!b) return -1;
      return _chatTitleForId(a).localeCompare(_chatTitleForId(b));
    });
    orderedKeys.forEach(cidKey => {
      const items = groups.get(cidKey) || [];
      const card = document.createElement("div");
      card.className = "rag-chat-group";
      const head = document.createElement("div");
      head.className = "rag-chat-group-head";
      const titleEl = document.createElement("span");
      const badgeTxt = cidKey === activeChatId ? " (active)" : "";
      titleEl.textContent = "💬 " + _chatTitleForId(cidKey) + badgeTxt;
      const cntEl = document.createElement("span");
      cntEl.className = "pill";
      cntEl.style.fontSize = "0.72rem";
      cntEl.textContent = items.length + " doc(s)";
      head.appendChild(titleEl);
      head.appendChild(cntEl);
      const chipsWrap = document.createElement("div");
      chipsWrap.className = "rag-chat-group-chips";
      items.forEach(d => chipsWrap.appendChild(_makeRagDocChip(d, "all", cidKey)));
      card.appendChild(head);
      card.appendChild(chipsWrap);
      box.appendChild(card);
    });
    return;
  }
  docs.forEach(d => box.appendChild(_makeRagDocChip(d, "chat", selChat)));
}

function refreshChatRagChips() {
  renderPendingChatDocs();
}

async function refreshRagDocs() {
  try {
    _syncRagChatFilterOptions();
    const scope = _ragScope();
    const sel = document.getElementById("rag-chat-filter");
    const filterVal = sel ? sel.value : "__active__";
    const cid = (filterVal === "__legacy__") ? "" : _selectedRagChatId();
    const qs = scope === "all"
      ? "scope=all"
      : ("scope=chat&chat_id=" + encodeURIComponent(cid));
    const data = await apiGet("/api/rag?" + qs);
    const nsEl = document.getElementById("rag-ns-label");
    if (nsEl) nsEl.textContent = data.active_account_id || "account_1";
    const clEl = document.getElementById("rag-chat-label");
    if (clEl) {
      clEl.textContent = scope === "all"
        ? "all chats (grouped)"
        : _chatTitleForId(filterVal === "__legacy__" ? "" : (cid || data.active_chat_id || ""));
    }
    renderRagDocsList(data.documents || [], data.enabled !== false, data.reason || "");
    renderPendingChatDocs();
  } catch (e) {}
}

async function uploadRagFile(file, opts = {}) {
  if (!file) return;
  if (file.size > 10 * 1024 * 1024) {
    toast("File exceeds 10 MB limit.", "err");
    return;
  }
  try {
    const buf = await file.arrayBuffer();
    const bytes = new Uint8Array(buf);
    let bin = "";
    const step = 8192;
    for (let i = 0; i < bytes.length; i += step) {
      bin += String.fromCharCode(...bytes.subarray(i, i + step));
    }
    const content_b64 = btoa(bin);
    const res = await apiPost("/api/rag/upload", {
      filename: file.name,
      content_b64,
      chat_id: activeChatId || "",
      scope: _ragScope(),
    });
    const docTitle = res.display_source || res.source || file.name;
    if (opts.stageForPrompt) {
      const existingIdx = pendingChatDocs.findIndex(d => d.title === docTitle);
      const entry = { title: docTitle, source: res.source || docTitle, chunks: res.chunks || 0 };
      if (existingIdx >= 0) pendingChatDocs[existingIdx] = entry;
      else pendingChatDocs.push(entry);
      renderPendingChatDocs();
      toast("Attached " + docTitle + " (" + (res.chunks || 0) + " chunks) for your next prompt");
    } else {
      toast("Indexed " + docTitle + " (" + (res.chunks || 0) + " chunks)");
    }
    await refreshRagDocs();
  } catch (err) {
    toast(err.message, "err");
  }
}

const ragScopeAllCb = document.getElementById("rag-scope-all");
if (ragScopeAllCb) {
  ragScopeAllCb.addEventListener("change", () => {
    const sel = document.getElementById("rag-chat-filter");
    if (sel) sel.disabled = ragScopeAllCb.checked;
    refreshRagDocs();
  });
}
const ragChatFilterSel = document.getElementById("rag-chat-filter");
if (ragChatFilterSel) {
  ragChatFilterSel.addEventListener("change", () => refreshRagDocs());
}

const chatAttachBtn = document.getElementById("chat-attach-btn");
const chatFileInput = document.getElementById("chat-file-input");
if (chatAttachBtn && chatFileInput) {
  chatAttachBtn.addEventListener("click", () => chatFileInput.click());
  chatFileInput.addEventListener("change", async () => {
    const files = Array.from(chatFileInput.files || []);
    for (const f of files) {
      await uploadRagFile(f, { stageForPrompt: true });
    }
    chatFileInput.value = "";
  });
}
const tabChatSection = document.getElementById("tab-chat");
if (tabChatSection) {
  tabChatSection.addEventListener("dragover", (e) => {
    if (e.dataTransfer && Array.from(e.dataTransfer.types || []).includes("Files")) {
      e.preventDefault();
      tabChatSection.classList.add("rag-drag-over");
    }
  });
  tabChatSection.addEventListener("dragleave", (e) => {
    if (e.target === tabChatSection) tabChatSection.classList.remove("rag-drag-over");
  });
  tabChatSection.addEventListener("drop", async (e) => {
    tabChatSection.classList.remove("rag-drag-over");
    const files = Array.from((e.dataTransfer && e.dataTransfer.files) || []);
    if (!files.length) return;
    e.preventDefault();
    for (const f of files) {
      await uploadRagFile(f, { stageForPrompt: true });
    }
  });
}

const ragFileInput = document.getElementById("rag-file-input");
if (ragFileInput) {
  ragFileInput.addEventListener("change", () => {
    if (ragFileInput.files && ragFileInput.files[0]) {
      uploadRagFile(ragFileInput.files[0]).finally(() => { ragFileInput.value = ""; });
    }
  });
}
const ragDropzone = document.getElementById("rag-dropzone");
if (ragDropzone) {
  ragDropzone.addEventListener("dragover", (e) => { e.preventDefault(); ragDropzone.style.borderColor = "var(--accent)"; });
  ragDropzone.addEventListener("dragleave", () => { ragDropzone.style.borderColor = ""; });
  ragDropzone.addEventListener("drop", (e) => {
    e.preventDefault();
    ragDropzone.style.borderColor = "";
    const f = e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0];
    if (f) uploadRagFile(f);
  });
}

document.getElementById("rag-index-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    const res = await apiPost("/api/rag/index", {
      title: document.getElementById("rag-title").value.trim(),
      text: document.getElementById("rag-text").value,
      chat_id: activeChatId || "",
      scope: _ragScope(),
    });
    toast("Indexed " + res.chunks + " chunk(s) into active chat RAG");
    document.getElementById("rag-text").value = "";
    await refreshRagDocs();
  } catch (err) { toast(err.message, "err"); }
});

document.getElementById("rag-query-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    const q = document.getElementById("rag-q").value.trim();
    const res = await apiPost("/api/rag/query", { query: q, chat_id: activeChatId || "", scope: _ragScope() });
    const box = document.getElementById("rag-results");
    box.innerHTML = "";
    if (!(res.results || []).length) {
      box.textContent = "No matching passages found in active account documents.";
      return;
    }
    res.results.forEach(r => {
      const d = document.createElement("div"); d.className = "cap-item";
      const h = document.createElement("strong"); h.textContent = r.title + " (score " + r.score + ")";
      const p = document.createElement("p"); p.className = "muted"; p.textContent = r.content;
      d.appendChild(h); d.appendChild(p); box.appendChild(d);
    });
  } catch (err) { toast(err.message, "err"); }
});

let _activeNoteName = "";
let _activeNoteContent = "";

function _setActiveNoteViewer(name, content) {
  _activeNoteName = name || "";
  _activeNoteContent = content || "";
  const bar = document.getElementById("note-viewer-bar");
  const titleEl = document.getElementById("note-viewer-title");
  const v = document.getElementById("note-viewer");
  if (bar) bar.style.display = name ? "flex" : "none";
  if (titleEl) titleEl.textContent = name || "";
  if (v) {
    v.style.display = name ? "block" : "none";
    v.textContent = content || "";
  }
}

function renderNotesList(notes, enabled = true, reason = "") {
  const box = document.getElementById("notes-list");
  if (!box) return;
  box.innerHTML = "";
  if (enabled === false) {
    const msg = document.createElement("div");
    msg.className = "muted";
    msg.textContent = "Notes tool is disabled in this account (" + (reason || "general tools only") + "). Enable it under Tools & Store.";
    box.appendChild(msg);
    return;
  }
  if (!notes || !notes.length) {
    const em = document.createElement("div");
    em.className = "muted";
    em.textContent = "No notes saved in this account yet.";
    box.appendChild(em);
    if (_activeNoteName) _setActiveNoteViewer("", "");
    return;
  }
  if (_activeNoteName && !notes.includes(_activeNoteName)) {
    _setActiveNoteViewer("", "");
  }
  notes.forEach(n => {
    const wrap = document.createElement("div");
    wrap.className = "row";
    wrap.style.gap = "4px";
    wrap.style.margin = "0 6px 6px 0";

    const b = document.createElement("button");
    b.type = "button"; b.className = "btn"; b.textContent = n;
    b.onclick = async () => {
      try {
        const nd = await apiGet("/api/notes?name=" + encodeURIComponent(n));
        _setActiveNoteViewer(n, nd.content || "");
      } catch (err) { toast(err.message, "err"); }
    };

    const del = document.createElement("button");
    del.type = "button"; del.className = "btn danger";
    del.title = "Delete " + n;
    del.textContent = "×";
    del.style.padding = "6px 9px";
    del.onclick = () => _deleteNoteByName(n, wrap);

    wrap.appendChild(b);
    wrap.appendChild(del);
    box.appendChild(wrap);
  });
}

async function _deleteNoteByName(name, rowEl = null) {
  if (!name) return;
  try {
    const res = await apiPost("/api/notes/delete", { name });
    if (_activeNoteName === name) _setActiveNoteViewer("", "");
    if (Array.isArray(res.notes)) renderNotesList(res.notes, true, "");
    else if (rowEl && rowEl.parentNode) rowEl.remove();
    toast("Deleted note: " + (res.note || name));
  } catch (err) { toast(err.message, "err"); }
}

async function refreshNotes() {
  try {
    const data = await apiGet("/api/notes");
    renderNotesList(data.notes || [], data.enabled !== false, data.reason || "");
    if (notesFloatWin && notesFloatWin.classList.contains("show")) {
      refreshFloatNotes().catch(() => {});
    }
  } catch (e) {}
}

document.getElementById("btn-note-load-editor").addEventListener("click", () => {
  if (!_activeNoteName) return;
  document.getElementById("note-name").value = _activeNoteName;
  document.getElementById("note-content").value = _activeNoteContent;
  document.getElementById("note-append").checked = false;
  toast("Loaded " + _activeNoteName + " into editor.");
});
document.getElementById("btn-note-delete-active").addEventListener("click", () => {
  if (_activeNoteName) _deleteNoteByName(_activeNoteName);
});

document.getElementById("note-save-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    const nm = document.getElementById("note-name").value.trim();
    const res = await apiPost("/api/notes", {
      name: nm,
      content: document.getElementById("note-content").value,
      append: document.getElementById("note-append").checked,
    });
    toast(res.message || "Note saved.");
    if (Array.isArray(res.notes)) renderNotesList(res.notes, true, "");
    if (nm) {
      const nd = await apiGet("/api/notes?name=" + encodeURIComponent(nm));
      _setActiveNoteViewer(nm, nd.content || "");
    }
    if (!Array.isArray(res.notes)) await refreshNotes();
    if (typeof refreshFloatNotes === "function") refreshFloatNotes().catch(() => {});
  } catch (err) { toast(err.message, "err"); }
});

/* Floating Notes window wiring */
async function refreshFloatNotes() {
  const listEl = document.getElementById("notes-float-list");
  if (!listEl) return;
  try {
    const data = await apiGet("/api/notes");
    listEl.innerHTML = "";
    const notes = data.notes || [];
    if (!notes.length) {
      const empty = document.createElement("span");
      empty.className = "muted";
      empty.style.fontSize = "0.78rem";
      empty.textContent = data.enabled === false ? "Notes disabled for this account." : "No notes yet.";
      listEl.appendChild(empty);
      return;
    }
    notes.forEach(n => {
      const b = document.createElement("button");
      b.type = "button";
      b.className = "btn";
      b.style.cssText = "padding:4px 8px; font-size:0.76rem; text-align:left;";
      b.textContent = n;
      b.onclick = async () => {
        try {
          const nd = await apiGet("/api/notes?name=" + encodeURIComponent(n));
          document.getElementById("notes-float-name").value = n;
          document.getElementById("notes-float-content").value = nd.content || "";
          document.getElementById("notes-float-append").checked = false;
        } catch (err) { toast(err.message, "err"); }
      };
      listEl.appendChild(b);
    });
  } catch (e) {}
}
/* Floating draggable ("throwable") Notes FAB & window wiring */
let _floatNotesMax = false;
let _floatWinCustomPos = false;

function _clampFixedEl(el, left, top) {
  const pad = 8;
  const w = el.offsetWidth || 48;
  const h = el.offsetHeight || 48;
  const maxL = Math.max(pad, window.innerWidth - w - pad);
  const maxT = Math.max(pad, window.innerHeight - h - pad);
  return {
    left: Math.min(Math.max(pad, left), maxL),
    top: Math.min(Math.max(pad, top), maxT),
  };
}

function _applyFixedPos(el, left, top) {
  const pos = _clampFixedEl(el, left, top);
  el.style.left = pos.left + "px";
  el.style.top = pos.top + "px";
  el.style.right = "auto";
  el.style.bottom = "auto";
  return pos;
}

function _makeDraggable(el, handle, storageKey, onClickCallback) {
  if (!el || !handle) return;
  let dragging = false;
  let moved = false;
  let startX = 0, startY = 0, origL = 0, origT = 0;

  try {
    const saved = JSON.parse(localStorage.getItem(storageKey) || "null");
    if (saved && typeof saved.left === "number" && typeof saved.top === "number") {
      if (storageKey === "baxx_notes_win_pos") _floatWinCustomPos = true;
      _applyFixedPos(el, saved.left, saved.top);
    }
  } catch (e) {}

  handle.addEventListener("pointerdown", (e) => {
    if (e.button !== 0 && e.pointerType === "mouse") return;
    if (e.target.closest("button, input, textarea, select, label") && handle !== el) return;
    if (el.classList.contains("maximized")) return;
    const rect = el.getBoundingClientRect();
    dragging = true;
    moved = false;
    startX = e.clientX;
    startY = e.clientY;
    origL = rect.left;
    origT = rect.top;
    handle.classList.add("dragging");
    try { handle.setPointerCapture(e.pointerId); } catch (err) {}
  });

  handle.addEventListener("pointermove", (e) => {
    if (!dragging) return;
    const dx = e.clientX - startX;
    const dy = e.clientY - startY;
    if (!moved && Math.hypot(dx, dy) < 5) return;
    moved = true;
    if (storageKey === "baxx_notes_win_pos") _floatWinCustomPos = true;
    _applyFixedPos(el, origL + dx, origT + dy);
  });

  const endDrag = (e) => {
    if (!dragging) return;
    dragging = false;
    handle.classList.remove("dragging");
    try { handle.releasePointerCapture(e.pointerId); } catch (err) {}
    if (moved) {
      const rect = el.getBoundingClientRect();
      try { localStorage.setItem(storageKey, JSON.stringify({ left: rect.left, top: rect.top })); } catch (err) {}
    } else if (typeof onClickCallback === "function") {
      onClickCallback();
    }
  };
  handle.addEventListener("pointerup", endDrag);
  handle.addEventListener("pointercancel", endDrag);
}

const notesFabBtn = document.getElementById("notes-fab");
const notesFloatWin = document.getElementById("notes-float-win");
const notesFloatHead = document.getElementById("notes-float-head");

function _positionFloatWinNearFab() {
  if (!notesFabBtn || !notesFloatWin || notesFloatWin.classList.contains("maximized") || _floatWinCustomPos) return;
  const fRect = notesFabBtn.getBoundingClientRect();
  const wW = Math.min(390, window.innerWidth - 28);
  const wH = Math.min(440, window.innerHeight - 110);
  const prefLeft = (fRect.left + wW > window.innerWidth - 12) ? (fRect.right - wW) : fRect.left;
  const prefTop = (fRect.top - wH - 10 >= 8) ? (fRect.top - wH - 10) : (fRect.bottom + 10);
  _applyFixedPos(notesFloatWin, prefLeft, prefTop);
}

if (notesFabBtn && notesFloatWin) {
  _makeDraggable(notesFabBtn, notesFabBtn, "baxx_notes_fab_pos", () => {
    const willOpen = !notesFloatWin.classList.contains("show");
    notesFloatWin.classList.toggle("show", willOpen);
    if (willOpen) {
      _positionFloatWinNearFab();
      refreshFloatNotes().catch(() => {});
    }
  });
  _makeDraggable(notesFloatWin, notesFloatHead, "baxx_notes_win_pos", null);
  window.addEventListener("resize", () => {
    if (notesFabBtn.style.left) {
      _applyFixedPos(notesFabBtn, parseFloat(notesFabBtn.style.left) || 0, parseFloat(notesFabBtn.style.top) || 0);
    }
    if (notesFloatWin.classList.contains("show") && !notesFloatWin.classList.contains("maximized") && notesFloatWin.style.left) {
      _applyFixedPos(notesFloatWin, parseFloat(notesFloatWin.style.left) || 0, parseFloat(notesFloatWin.style.top) || 0);
    }
  });
}
const nfMaxBtn = document.getElementById("notes-float-max");
if (nfMaxBtn && notesFloatWin) {
  nfMaxBtn.addEventListener("click", () => {
    _floatNotesMax = !_floatNotesMax;
    notesFloatWin.classList.toggle("maximized", _floatNotesMax);
    nfMaxBtn.textContent = _floatNotesMax ? "⤡" : "⤢";
    nfMaxBtn.title = _floatNotesMax ? "Restore compact window" : "Maximize window";
  });
}
const nfMinBtn = document.getElementById("notes-float-min");
if (nfMinBtn && notesFloatWin) {
  nfMinBtn.addEventListener("click", () => {
    notesFloatWin.classList.remove("show");
  });
}
const nfNewBtn = document.getElementById("notes-float-new");
if (nfNewBtn) {
  nfNewBtn.addEventListener("click", () => {
    document.getElementById("notes-float-name").value = "";
    document.getElementById("notes-float-content").value = "";
    document.getElementById("notes-float-append").checked = false;
    document.getElementById("notes-float-name").focus();
  });
}
const nfDelBtn = document.getElementById("notes-float-del");
if (nfDelBtn) {
  nfDelBtn.addEventListener("click", async () => {
    const nm = document.getElementById("notes-float-name").value.trim();
    if (!nm) return;
    await _deleteNoteByName(nm);
    document.getElementById("notes-float-name").value = "";
    document.getElementById("notes-float-content").value = "";
    refreshFloatNotes().catch(() => {});
  });
}
const nfForm = document.getElementById("notes-float-form");
if (nfForm) {
  nfForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      const nm = document.getElementById("notes-float-name").value.trim() || "quick_note.md";
      const res = await apiPost("/api/notes", {
        name: nm,
        content: document.getElementById("notes-float-content").value,
        append: document.getElementById("notes-float-append").checked,
      });
      toast(res.message || "Note saved.");
      refreshFloatNotes().catch(() => {});
      refreshNotes().catch(() => {});
    } catch (err) { toast(err.message, "err"); }
  });
}

document.getElementById("btn-note-search").addEventListener("click", async () => {
  try {
    const q = document.getElementById("note-search-q").value.trim();
    const res = await apiGet("/api/notes?q=" + encodeURIComponent(q));
    _activeNoteName = "";
    _activeNoteContent = "";
    const bar = document.getElementById("note-viewer-bar");
    if (bar) bar.style.display = "none";
    const v = document.getElementById("note-viewer");
    v.style.display = "block";
    v.textContent = (res.matches || []).length
      ? res.matches.map(m => m.note + ": " + m.snippet).join("\n")
      : "No matching notes found.";
  } catch (err) { toast(err.message, "err"); }
});

function renderProposal(prop) {
  currentProposal = prop;
  const card = document.getElementById("proposal-card");
  card.innerHTML = ""; card.style.display = "block";
  const h = document.createElement("h2"); h.textContent = "Review Before Installing: " + (prop.tool_name || prop.baxx_tool || "tool");
  const badge = document.createElement("span"); badge.className = tierBadgeClass(prop.trust_tier);
  badge.textContent = (prop.trust_label || "Offline & Read-Only") + " — " + (prop.trust_summary || "");
  const pDesc = document.createElement("p"); pDesc.className = "muted";
  pDesc.textContent = "Type: " + (prop.detected_kind || "python") + " • " + (prop.description || "");
  const nameRow = document.createElement("div"); nameRow.style.margin = "10px 0";
  const nameInp = document.createElement("input"); nameInp.id = "prop-name"; nameInp.type = "text"; nameInp.value = prop.tool_name || "";
  nameRow.appendChild(nameInp);
  card.appendChild(h); card.appendChild(badge); card.appendChild(pDesc);

  const warns = (prop.plain_warnings && prop.plain_warnings.length) ? prop.plain_warnings : (prop.security_warnings || []);
  if (warns.length) {
    const wBox = document.createElement("div"); wBox.className = "cap-item"; wBox.style.borderColor = "var(--amber)";
    wBox.textContent = "Safety summary: " + warns.join(" • "); card.appendChild(wBox);
  }
  const caps = document.createElement("div"); caps.className = "cap-list";
  const funcs = prop.exported_functions && prop.exported_functions.length ? prop.exported_functions : (prop.proposed_capabilities || []).map(n => ({ name: n, args: [], doc: "" }));
  funcs.forEach(c => {
    const item = document.createElement("div"); item.className = "cap-item";
    item.textContent = c.name + " (" + (c.args || []).join(", ") + ")" + (c.doc ? (" — " + c.doc) : "");
    caps.appendChild(item);
  });
  card.appendChild(caps); card.appendChild(nameRow);

  const opts = document.createElement("div"); opts.className = "row"; opts.style.marginBottom = "10px";
  opts.innerHTML = '<label class="muted"><input id="prop-deps" type="checkbox" checked> Install dependencies in private .venv</label>'
    + '<label class="muted"><input id="prop-smoke" type="checkbox" checked> Run automatic sandboxed startup check</label>';
  card.appendChild(opts);

  const btns = document.createElement("div"); btns.className = "row";
  const installBtn = document.createElement("button"); installBtn.type = "button"; installBtn.className = "btn good";
  installBtn.textContent = "Install Safely (Blocked Until Approved)";
  installBtn.onclick = async () => {
    installBtn.disabled = true;
    try {
      const res = await apiPost("/api/repo/verify-install", {
        staging_id: prop.staging_id,
        tool_name: document.getElementById("prop-name").value.trim() || prop.tool_name,
        description: prop.description,
        install_deps: document.getElementById("prop-deps").checked,
        run_smoke_test: document.getElementById("prop-smoke").checked,
      });
      card.style.display = "none"; currentProposal = null;
      toast("Installed " + res.tool + " (" + (res.smoke_test && res.smoke_test.ok ? "smoke test passed" : "ready for permission") + ").");
      await refreshTools();
      activateSubtab("tools", "installed");
    } catch (err) { toast(err.message, "err"); }
    finally { installBtn.disabled = false; }
  };
  const cancelBtn = document.createElement("button"); cancelBtn.type = "button"; cancelBtn.className = "btn"; cancelBtn.textContent = "Cancel";
  cancelBtn.onclick = async () => {
    try { await apiPost("/api/repo/cancel", { staging_id: prop.staging_id }); } catch (e) {}
    card.style.display = "none"; currentProposal = null;
  };
  btns.appendChild(installBtn); btns.appendChild(cancelBtn); card.appendChild(btns);
}

function renderCatalogData(data) {
  if (!data) return;
  const installedSet = new Set((cachedTools || []).map(t => String(t.name || "").toLowerCase()));

  const packGrid = document.getElementById("mcp-pack-grid");
  if (packGrid) {
    packGrid.innerHTML = "";
    (data.packs || []).forEach(pack => {
      const mcpKey = ("mcp:" + (pack.name || "")).toLowerCase();
      const isInstalled = installedSet.has(mcpKey) || installedSet.has(String(pack.id || "").toLowerCase());
      const card = document.createElement("div"); card.className = "cap-item";
      const h = document.createElement("strong"); h.textContent = (pack.title || pack.name) + " [mcp:" + pack.name + "]";
      const b = document.createElement("span"); b.className = tierBadgeClass(pack.trust_tier); b.style.marginLeft = "8px";
      b.textContent = pack.trust_label || "Offline & Read-Only";
      const d = document.createElement("p"); d.className = "muted"; d.textContent = pack.description;
      const toolsLine = document.createElement("p"); toolsLine.className = "muted"; toolsLine.style.fontSize = "0.78rem";
      toolsLine.textContent = "Tools: " + ((pack.tools_preview || []).join(", ") || "discovered on connect");

      card.appendChild(h); card.appendChild(b);
      if (isInstalled) {
        const inst = document.createElement("span"); inst.className = "pill ok"; inst.style.marginLeft = "6px"; inst.textContent = "Installed";
        card.appendChild(inst);
      }
      card.appendChild(d); card.appendChild(toolsLine);

      const btn = document.createElement("button"); btn.type = "button";
      if (isInstalled) {
        btn.className = "btn";
        btn.textContent = "Manage in Installed";
        btn.onclick = () => activateSubtab("tools", "installed");
      } else {
        btn.className = "btn primary";
        btn.textContent = "Add MCP";
        btn.onclick = async () => {
          btn.disabled = true; btn.textContent = "Adding…";
          try {
            const res = await apiPost("/api/catalog/install-mcp", { pack_id: pack.id });
            toast("Added " + res.tool + ". Set permissions under Installed & Permissions.");
            await refreshTools();
            activateSubtab("tools", "installed");
          } catch (err) { toast(err.message, "err"); }
          finally { btn.disabled = false; btn.textContent = "Add MCP"; }
        };
      }
      card.appendChild(btn);
      packGrid.appendChild(card);
    });
  }

  const grid = document.getElementById("catalog-grid");
  if (!grid) return;
  grid.innerHTML = "";
  (data.entries || []).forEach(item => {
    const idLow = String(item.id || "").toLowerCase();
    const nmLow = String(item.name || "").toLowerCase();
    const isInstalled = installedSet.has(idLow) || installedSet.has("mcp:" + idLow) || installedSet.has(nmLow) || (nmLow === "art" && installedSet.has("mcp:ascii_art"));
    const card = document.createElement("div"); card.className = "cap-item";
    const h = document.createElement("strong"); h.textContent = item.name + " [" + item.category + "]";
    const b = document.createElement("span"); b.className = tierBadgeClass(item.trust_tier); b.style.marginLeft = "8px";
    b.textContent = item.trust_label || (item.trust_tier === "network" ? "Needs Internet Access" : "Offline & Read-Only");
    const d = document.createElement("p"); d.className = "muted"; d.textContent = item.description;
    const btn = document.createElement("button"); btn.type = "button"; btn.className = isInstalled ? "btn" : "btn primary";
    btn.textContent = isInstalled ? "Installed • Inspect" : "Fetch & Review";
    btn.onclick = async () => {
      btn.disabled = true; btn.textContent = "Fetching…";
      try {
        const res = await apiPost("/api/repo/fetch-url", { catalog_id: item.id });
        renderProposal(res.proposal);
        document.getElementById("proposal-card").scrollIntoView({ behavior: "smooth" });
      } catch (err) { toast(err.message, "err"); }
      finally { btn.disabled = false; btn.textContent = isInstalled ? "Installed • Inspect" : "Fetch & Review"; }
    };
    card.appendChild(h); card.appendChild(b);
    if (isInstalled) {
      const inst = document.createElement("span"); inst.className = "pill ok"; inst.style.marginLeft = "6px"; inst.textContent = "Installed";
      card.appendChild(inst);
    }
    card.appendChild(d); card.appendChild(btn);
    grid.appendChild(card);
  });
}

async function refreshCatalog() {
  const q = document.getElementById("catalog-search").value.trim();
  const cat = document.getElementById("catalog-cat").value;
  cachedCatalogData = await apiGet("/api/catalog?q=" + encodeURIComponent(q) + "&category=" + encodeURIComponent(cat));
  renderCatalogData(cachedCatalogData);
}

document.getElementById("catalog-search").addEventListener("input", () => { refreshCatalog(); });
document.getElementById("catalog-cat").addEventListener("change", () => { refreshCatalog(); });
document.getElementById("tools-filter").addEventListener("input", (e) => {
  lastToolsFilter = e.target.value.trim().toLowerCase();
  renderInstalledTools(cachedTools);
});

document.getElementById("github-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const url = document.getElementById("github-url").value.trim();
  if (!url) return;
  try {
    toast("Fetching repository archive cleanly…");
    const res = await apiPost("/api/repo/fetch-url", { url });
    renderProposal(res.proposal);
  } catch (err) { toast(err.message, "err"); }
});

document.getElementById("upload-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const f = document.getElementById("upload-file").files[0];
  if (!f) { toast("Please choose a .zip or .tar.gz file first.", "err"); return; }
  const fd = new FormData(); fd.append("archive", f);
  try {
    const res = await fetch("/api/repo/inspect", {
      method: "POST", credentials: "same-origin",
      headers: { "X-Baxx-CSRF": CSRF }, body: fd,
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || "Upload failed");
    renderProposal(data.proposal);
  } catch (err) { toast(err.message, "err"); }
});

function renderInstalledTools(tools) {
  const list = document.getElementById("installed-tools");
  list.innerHTML = "";
  const badgeT = document.getElementById("badge-tools");
  if (badgeT) badgeT.textContent = String((tools || []).length);

  const visible = (tools || []).filter(t => !lastToolsFilter || String(t.name || "").toLowerCase().includes(lastToolsFilter) || String(t.description || "").toLowerCase().includes(lastToolsFilter));
  if (!visible.length) {
    list.innerHTML = '<p class="muted">No matching tools found.</p>';
    return;
  }

  visible.forEach(t => {
    const box = document.createElement("div"); box.className = "cap-item"; box.style.marginBottom = "8px";
    const top = document.createElement("div"); top.className = "row"; top.style.justifyContent = "space-between";
    const left = document.createElement("div");
    const title = document.createElement("strong"); title.textContent = t.name;
    const badge = document.createElement("span"); badge.className = tierBadgeClass(t.trust_tier);
    badge.style.marginLeft = "8px"; badge.textContent = t.trust_label || "Offline & Read-Only";
    const perm = document.createElement("span"); perm.className = "pill"; perm.style.marginLeft = "6px";
    perm.textContent = t.permission_label || t.permission || "deny";
    left.appendChild(title); left.appendChild(badge); left.appendChild(perm);

    const actions = document.createElement("div"); actions.className = "row";
    const prevPerm = t.permission || "deny";
    const sel = document.createElement("select"); sel.style.width = "auto";
    [["deny", "Blocked (off)"], ["ask", "Ask before running"], ["allow", "Always allowed"]].forEach(([val, lbl]) => {
      const o = document.createElement("option"); o.value = val; o.textContent = lbl;
      if (prevPerm === val) o.selected = true;
      sel.appendChild(o);
    });
    sel.onchange = async () => {
      const nextVal = sel.value;
      sel.disabled = true;
      try {
        if (nextVal === "deny") await apiPost("/api/tools/deny", { tool: t.name });
        else await apiPost("/api/tools/approve", { tool: t.name, policy: nextVal });
        toast("Updated permission for " + t.name + " → " + nextVal);
        await refreshTools();
      } catch (err) {
        sel.value = prevPerm;
        toast(t.name + ": " + err.message, "err", 9000);
      } finally { sel.disabled = false; }
    };
    actions.appendChild(sel);

    if (t.installed_from_repo || String(t.name || "").startsWith("mcp:")) {
      const smokeBtn = document.createElement("button");
      smokeBtn.type = "button"; smokeBtn.className = "btn"; smokeBtn.textContent = "Test Tool";
      smokeBtn.onclick = async () => {
        smokeBtn.disabled = true; smokeBtn.textContent = "Testing…";
        try {
          const res = await apiPost("/api/tools/smoke-test", { tool: t.name });
          const count = (res.discovered_tools || []).length;
          toast(res.ok ? (t.name + " passed: " + count + " tool(s) ready") : (res.error || "Test failed"), res.ok ? "ok" : "err");
        } catch (err) { toast(err.message, "err"); }
        finally { smokeBtn.disabled = false; smokeBtn.textContent = "Test Tool"; }
      };
      actions.appendChild(smokeBtn);

      if (t.installed_from_repo && !t.isolated_venv) {
        const envBtn = document.createElement("button");
        envBtn.type = "button"; envBtn.className = "btn primary"; envBtn.textContent = "Install Deps (.venv)";
        envBtn.onclick = async () => {
          envBtn.disabled = true;
          try {
            const res = await apiPost("/api/tools/provision-env", { tool: t.name });
            toast("Private .venv ready for " + t.name + " (" + (res.installed_packages || []).length + " packages)");
            await refreshTools();
          } catch (err) { toast(err.message, "err"); }
          finally { envBtn.disabled = false; }
        };
        actions.appendChild(envBtn);
      }

      const delBtn = document.createElement("button");
      delBtn.type = "button"; delBtn.className = "btn danger"; delBtn.textContent = "Uninstall";
      delBtn.onclick = async () => {
        delBtn.disabled = true;
        try {
          await apiPost("/api/tools/uninstall", { tool: t.name });
          toast("Uninstalled " + t.name);
          await refreshTools();
        } catch (err) { toast(err.message, "err"); delBtn.disabled = false; }
      };
      actions.appendChild(delBtn);
    } else {
      const bi = document.createElement("span"); bi.className = "pill"; bi.textContent = "Built-in";
      actions.appendChild(bi);
    }

    top.appendChild(left); top.appendChild(actions); box.appendChild(top);
    if (Array.isArray(t.capabilities) && t.capabilities.length) {
      const capsRow = document.createElement("div");
      capsRow.className = "muted";
      capsRow.style.fontSize = "0.78rem";
      capsRow.style.marginTop = "6px";
      capsRow.textContent = "Capabilities: " + t.capabilities.map(c => c.split(":").pop()).join(", ");
      box.appendChild(capsRow);
    }
    list.appendChild(box);
  });
}

async function refreshTools() {
  const data = await apiGet("/api/tools");
  cachedTools = data.tools || [];
  renderInstalledTools(cachedTools);
  if (cachedCatalogData) renderCatalogData(cachedCatalogData);
  try {
    const aud = await apiGet("/api/audit");
    renderAuditTail(aud.events || []);
  } catch (e) {}
}

document.getElementById("btn-install-engine").addEventListener("click", async () => {
  const b = document.getElementById("btn-install-engine");
  b.disabled = true; b.textContent = "Installing Engine…";
  try {
    const res = await apiPost("/api/setup/install-engine", {});
    toast("Engine ready (" + (res.path || "installed") + ")");
    await refreshHealthAndSetup();
  } catch (err) { toast(err.message, "err"); }
  finally { b.disabled = false; b.textContent = "Install Local Engine (llama-server)"; }
});

document.getElementById("btn-download-model").addEventListener("click", async () => {
  const b = document.getElementById("btn-download-model");
  b.disabled = true; b.textContent = "Downloading Model…";
  try {
    const mid = document.getElementById("model-select").value;
    toast("Downloading local model " + mid + "…");
    const res = await apiPost("/api/setup/download-model", { model_id: mid });
    toast("Downloaded model cleanly (" + Math.round((res.bytes || 0) / 1048576) + " MB)");
    await refreshHealthAndSetup();
  } catch (err) { toast(err.message, "err"); }
  finally { b.disabled = false; b.textContent = "Download Selected Model"; }
});

async function refreshResourceMode() {
  try {
    const res = await apiGet("/api/resource-mode");
    const sel = document.getElementById("resource-mode-select");
    const badge = document.getElementById("resource-mode-badge");
    if (sel && res.mode) sel.value = res.mode;
    if (badge && res.profile) {
      const p = res.profile;
      badge.textContent = p.mode.toUpperCase() + " · " + p.threads + "t · " + p.context_size + " ctx · nice=" + p.nice_level;
      badge.className = "pill " + (p.mode === "low" ? "warn" : (p.mode === "high" ? "ok" : "net"));
    }
  } catch (e) {}
}
const saveResModeBtn = document.getElementById("btn-save-resource-mode");
if (saveResModeBtn) {
  saveResModeBtn.addEventListener("click", async () => {
    const sel = document.getElementById("resource-mode-select");
    const mode = sel ? sel.value : "mid";
    try {
      const res = await apiPost("/api/resource-mode", { mode, restart: true });
      toast("Resource priority set to " + (res.profile ? res.profile.label : mode) + (res.restarted ? " (restarted LLM)" : ""));
      await refreshResourceMode();
    } catch (err) { toast(err.message, "err"); }
  });
}

document.getElementById("btn-save-privacy").addEventListener("click", async () => {
  const sel = document.getElementById("privacy-level-select");
  const level = sel ? sel.value : "local_only";
  try {
    const res = await apiPost("/api/setup/privacy", { privacy_level: level });
    toast("Privacy level set to " + (res.privacy_level || level) + (res.cloud_fallback_enabled ? " (cloud fallback active)" : ""));
    await refreshHealthAndSetup();
  } catch (err) { toast(err.message, "err"); }
});

document.getElementById("btn-shutdown").addEventListener("click", async () => {
  try {
    if (isRemoteClient) {
      await apiPost("/api/remote/disconnect", {});
      if (eventSource) eventSource.close();
      toast("Disconnected. Laptop tunnel stays on standby — reopen your link anytime.");
      window.location.replace("/");
      return;
    }
    const res = await apiPost("/api/ui/shutdown", {});
    if (eventSource) eventSource.close();
    if (res && res.standby) {
      toast("Disconnected. Laptop tunnel stays on standby.");
      window.location.replace("/");
      return;
    }
    toast("Baxx Workbench closed & locked cleanly. You may close this browser tab.");
  } catch (err) { toast(err.message, "err"); }
});

async function refreshReports() {
  try {
    const data = await apiGet("/api/reports?summary=1");
    const items = data.reports || [];
    const cntEl = document.getElementById("reports-count");
    if (cntEl) cntEl.textContent = String(items.length);
    const pathEl = document.getElementById("reports-path-label");
    if (pathEl && data.path) pathEl.textContent = data.path;
    const box = document.getElementById("reports-list");
    if (!box) return;
    box.innerHTML = "";
    if (!items.length) {
      const em = document.createElement("div");
      em.className = "muted";
      em.textContent = "No debug reports stored for this account yet.";
      box.appendChild(em);
      return;
    }
    const frag = document.createDocumentFragment();
    items.forEach(item => {
      const card = document.createElement("div");
      card.className = "cap-item";
      const h = document.createElement("strong");
      h.textContent = (item.report_id || "report") + " • [" + (item.reason || "issue") + "]";
      const meta = document.createElement("p");
      meta.className = "muted";
      const tel = item.telemetry || {};
      const activeCnt = typeof item.active_tools_count === "number"
        ? item.active_tools_count
        : (item.tools || []).filter(t => t.active).length;
      meta.textContent = "Route: " + (item.route || "unknown")
        + " • Tokens: " + (tel.total_tokens || 0)
        + " • Time: " + (tel.total_time_ms || 0) + " ms"
        + " • Tools: " + activeCnt + " active";
      const pr = document.createElement("p");
      pr.textContent = "Prompt: " + String(item.prompt || "").slice(0, 140) + (item.note ? (" | Note: " + item.note) : "");
      card.appendChild(h); card.appendChild(meta); card.appendChild(pr);

      const ce = item.coding_execution;
      if (ce && Array.isArray(ce.failed_items) && ce.failed_items.length) {
        const failBox = document.createElement("div");
        failBox.style.margin = "6px 0 8px 0";
        failBox.style.padding = "8px 10px";
        failBox.style.borderRadius = "6px";
        failBox.style.border = "1px solid var(--border, #3a2b2b)";
        const fh = document.createElement("strong");
        fh.style.fontSize = "0.84rem";
        fh.textContent = "Coding Execution Failures (" + ce.failed_items.length + ")" + (ce.summary ? (": " + ce.summary) : "");
        failBox.appendChild(fh);
        ce.failed_items.forEach(fi => {
          const line = document.createElement("div");
          line.className = "muted";
          line.style.fontSize = "0.8rem";
          line.style.marginTop = "4px";
          const stages = Array.isArray(fi.attempts) ? fi.attempts.map(a => a.stage).filter(Boolean).join(" → ") : "";
          const filesTxt = (Array.isArray(fi.files) && fi.files.length) ? (" [" + fi.files.join(", ") + "]") : "";
          const errSnip = fi.error ? (" — " + String(fi.error).replace(/\s+/g, " ").slice(0, 160)) : "";
          line.textContent = "• #" + fi.id + " (" + fi.kind + "/" + fi.status + ")" + filesTxt + " " + String(fi.description || "").slice(0, 100)
            + (stages ? (" | Stages: " + stages) : "") + errSnip;
          failBox.appendChild(line);
        });
        card.appendChild(failBox);
      }

      const det = document.createElement("details");
      const sum = document.createElement("summary");
      sum.className = "muted"; sum.style.cursor = "pointer"; sum.textContent = "Inspect Full Debug JSON";
      const pre = document.createElement("pre");
      pre.className = "out";
      let jsonLoaded = false;
      det.addEventListener("toggle", async () => {
        if (!det.open || jsonLoaded) return;
        jsonLoaded = true;
        if (!item.summary_only) {
          pre.textContent = JSON.stringify(item, null, 2);
          return;
        }
        pre.textContent = "Loading full report…";
        try {
          const full = await apiGet("/api/reports?id=" + encodeURIComponent(item.report_id || ""));
          pre.textContent = JSON.stringify(full.report || item, null, 2);
        } catch (err) {
          jsonLoaded = false;
          pre.textContent = "Error loading report: " + (err.message || err);
        }
      });
      det.appendChild(sum); det.appendChild(pre);
      card.appendChild(det);
      frag.appendChild(card);
    });
    box.appendChild(frag);
  } catch (e) {}
}

document.getElementById("btn-refresh-reports").addEventListener("click", () => {
  refreshReports().catch(() => {});
});
document.getElementById("btn-clear-reports").addEventListener("click", async () => {
  try {
    await apiPost("/api/reports/clear", {});
    toast("Cleared debug reports for active account.");
    await refreshReports();
  } catch (err) { toast(err.message, "err"); }
});

let _vaultState = {
  vaultStatus: { initialized: false, unlocked: false, entries_count: 0 },
  entries: [],
  apis: [],
  browserStatus: {},
  category: "all",
  query: "",
  revealed: {},
  loadError: "",
  apisError: "",
  browserError: "",
};

function _copyTextSafe(text, label) {
  if (navigator.clipboard && navigator.clipboard.writeText) {
    navigator.clipboard.writeText(text).then(
      () => toast((label || "Copied") + " to clipboard."),
      () => toast("Clipboard copy blocked by browser.", "err")
    );
    return;
  }
  const ta = document.createElement("textarea");
  ta.value = text;
  document.body.appendChild(ta);
  ta.select();
  try { document.execCommand("copy"); toast((label || "Copied") + " to clipboard."); }
  catch (e) { toast("Copy failed.", "err"); }
  finally { ta.remove(); }
}

function _updateAddFormFields() {
  const kindEl = document.getElementById("ve-kind");
  const userEl = document.getElementById("ve-user");
  const urlEl = document.getElementById("ve-url");
  const secEl = document.getElementById("ve-secret");
  if (!kindEl) return;
  const k = kindEl.value;
  if (userEl) userEl.style.display = (k === "login") ? "" : "none";
  if (urlEl) urlEl.placeholder = (k === "api_key") ? "API Base URL (e.g. https://api.example.com)" : "Website URL (e.g. https://github.com)";
  if (secEl) secEl.placeholder = (k === "login") ? "Password" : ((k === "api_key") ? "API Key / Token" : "Secret value");
}

function renderVaultWorkspace() {
  const st = _vaultState.vaultStatus || {};
  const entries = _vaultState.entries || [];
  const apis = _vaultState.apis || [];
  const bSt = _vaultState.browserStatus || {};
  const cat = _vaultState.category || "all";
  const q = (_vaultState.query || "").trim().toLowerCase();
  const unlocked = Boolean(st.unlocked);

  const badge = document.getElementById("vault-state-badge");
  if (badge) {
    if (_vaultState.loadError) {
      badge.textContent = "Disconnected";
      badge.className = "pill bad";
    } else {
      badge.textContent = !st.initialized
        ? "Not Initialized"
        : (unlocked ? ("Unlocked (" + entries.length + ")") : ("Locked (" + (st.entries_count || 0) + ")"));
      badge.className = unlocked ? "pill ok" : "pill warn";
    }
  }

  const lockedBox = document.getElementById("vault-locked-box");
  const unlockedBar = document.getElementById("vault-unlocked-bar");
  const lockTitle = document.getElementById("vault-lock-title");
  const lockHint = document.getElementById("vault-lock-hint");
  const authBtn = document.getElementById("btn-vault-auth");
  if (lockedBox) lockedBox.style.display = unlocked ? "none" : "flex";
  if (unlockedBar) unlockedBar.style.display = unlocked ? "flex" : "none";
  if (!unlocked) {
    const formEl = document.getElementById("vault-entry-form");
    if (formEl) formEl.style.display = "none";
  }
  if (lockTitle) {
    lockTitle.textContent = _vaultState.loadError
      ? "UI Server Disconnected / Session Expired"
      : (st.initialized ? "Vault is Locked" : "Create Your Encrypted Vault");
  }
  if (lockHint) {
    lockHint.textContent = st.initialized
      ? "Enter your master passphrase to unlock saved passwords, API keys, and cookies. Public Web APIs stay active below."
      : "Choose a master passphrase (>=6 chars) to encrypt passwords, API keys, and browser cookies.";
  }
  if (authBtn) authBtn.textContent = st.initialized ? "Unlock" : "Create Vault";
  const resetBtn = document.getElementById("btn-vault-reset");
  if (resetBtn) resetBtn.style.display = (st.initialized && !unlocked) ? "" : "none";
  const errEl = document.getElementById("vault-auth-error");
  if (errEl) {
    if (_vaultState.loadError) {
      errEl.textContent = _vaultState.loadError;
      errEl.style.display = "block";
    } else if (unlocked) {
      errEl.style.display = "none";
      errEl.textContent = "";
    }
  }

  const bBadge = document.getElementById("browser-profile-badge");
  if (bBadge) {
    if (_vaultState.browserError) {
      bBadge.textContent = "AI Profile: Offline";
      bBadge.title = _vaultState.browserError;
      bBadge.className = "pill bad";
    } else {
      const autoEng = bSt.preferred_engine === "firefox" ? "Firefox" : "Chromium";
      const engineLabel = bSt.ready
        ? (autoEng + (bSt.ui_engine === "firefox" && autoEng !== "Firefox" ? " + Firefox" : "") + " Ready")
        : (bSt.ui_ready ? ((bSt.ui_engine === "firefox" ? "Firefox" : "Browser") + " Profile Ready") : "Unavailable");
      const vCookies = bSt.cookie_count || 0;
      const fCookies = bSt.firefox_cookie_count || 0;
      const cookiePart = (vCookies || fCookies) ? (" • " + (vCookies || fCookies) + " cookies") : "";
      const visMode = bSt.watch_mode || "auto";
      const effLabel = bSt.effective_headless ? "Headless" : "Visible";
      bBadge.textContent = "AI Profile: " + engineLabel + " (" + effLabel + ")" + cookiePart;
      bBadge.title = bSt.visibility_reason ? ("Mode: " + visMode + " (" + bSt.visibility_reason + ")") : "";
      bBadge.className = (bSt.ready || bSt.ui_ready) ? "pill ok" : "pill warn";
      const wSel = document.getElementById("browser-watch-select");
      if (wSel) wSel.value = visMode;
      const wBtn = document.getElementById("btn-watch-toggle");
      if (wBtn) {
        wBtn.textContent = "Browser: " + (visMode === "auto" ? ("Auto/" + effLabel) : effLabel);
        wBtn.dataset.mode = visMode;
      }
    }
  }

  const loginItems = entries.filter(e => e.kind === "login");
  const apiKeyItems = entries.filter(e => e.kind === "api_key");
  const cookieItems = entries.filter(e => e.kind === "browser_state");
  const secretItems = entries.filter(e => e.kind === "secret");
  const counts = {
    all: entries.length + apis.length,
    login: loginItems.length,
    apis: apiKeyItems.length + apis.length,
    cookies: cookieItems.length || ((bSt.cookie_count || bSt.firefox_cookie_count) ? 1 : 0),
    secret: secretItems.length,
  };
  Object.keys(counts).forEach(k => {
    const el = document.getElementById("vcat-count-" + k);
    if (el) el.textContent = String(counts[k]);
  });

  const cookiesBar = document.getElementById("vault-cookies-bar");
  if (cookiesBar) cookiesBar.style.display = (cat === "cookies" || (unlocked && cat === "all" && cookieItems.length > 0)) ? "flex" : "none";

  const matchesQuery = (parts) => !q || parts.some(p => String(p || "").toLowerCase().includes(q));

  const vBox = document.getElementById("vault-entries-list");
  if (vBox) {
    vBox.innerHTML = "";
    const shownEntries = entries.filter(item => {
      if (cat === "login" && item.kind !== "login") return false;
      if (cat === "apis" && item.kind !== "api_key") return false;
      if (cat === "cookies" && item.kind !== "browser_state") return false;
      if (cat === "secret" && item.kind !== "secret") return false;
      return matchesQuery([item.name, item.kind, item.username, item.url, (item.pinned_hosts || []).join(" "), item.notes]);
    });

    if (!unlocked && st.initialized && (st.entries_count || 0) > 0 && cat !== "apis") {
      const lockedHint = document.createElement("div");
      lockedHint.className = "muted";
      lockedHint.style.fontSize = "0.84rem";
      lockedHint.textContent = "Vault is locked (" + st.entries_count + " encrypted item(s) hidden). Enter your master passphrase above to view saved passwords, keys, or browser cookies.";
      vBox.appendChild(lockedHint);
    }

    if (unlocked && shownEntries.length === 0 && (cat === "login" || cat === "secret" || (cat === "cookies" && cookieItems.length === 0))) {
      const empty = document.createElement("div");
      empty.className = "muted";
      empty.style.fontSize = "0.84rem";
      empty.textContent = q
        ? "No saved items match your search."
        : (cat === "cookies"
          ? "No external site cookies synced yet. Open a site in your BAXX AI PROFILE window and sign in to sync cookies automatically."
          : "No saved items in this category yet. Click '+ Add Password / API Key' above to save one.");
      vBox.appendChild(empty);
    }

    const kindMeta = {
      login: { label: "Password", cls: "pill ok" },
      api_key: { label: "API Key", cls: "pill" },
      browser_state: { label: "Browser Cookies", cls: "pill ok" },
      secret: { label: "Secret", cls: "pill warn" },
    };

    shownEntries.forEach(item => {
      const row = document.createElement("div");
      row.className = "cap-item";
      row.style.display = "grid";
      row.style.gap = "6px";

      const top = document.createElement("div");
      top.style.display = "flex";
      top.style.justifyContent = "space-between";
      top.style.alignItems = "center";
      top.style.gap = "8px";
      top.style.flexWrap = "wrap";

      const left = document.createElement("div");
      left.style.display = "flex";
      left.style.alignItems = "center";
      left.style.gap = "8px";
      left.style.flexWrap = "wrap";

      const km = kindMeta[item.kind] || { label: item.kind, cls: "pill" };
      const kPill = document.createElement("span");
      kPill.className = km.cls;
      kPill.textContent = km.label;
      left.appendChild(kPill);

      const title = document.createElement("strong");
      title.textContent = item.name;
      left.appendChild(title);

      if (item.username) {
        const uSpan = document.createElement("span");
        uSpan.className = "muted";
        uSpan.textContent = "• " + item.username;
        left.appendChild(uSpan);
      }
      if (item.url || (item.pinned_hosts && item.pinned_hosts.length)) {
        const hSpan = document.createElement("span");
        hSpan.className = "muted";
        hSpan.style.fontSize = "0.82rem";
        hSpan.textContent = "• " + (item.url || item.pinned_hosts.join(", "));
        left.appendChild(hSpan);
      }
      if (item.notes && item.kind === "browser_state") {
        const nSpan = document.createElement("span");
        nSpan.className = "muted";
        nSpan.style.fontSize = "0.82rem";
        nSpan.textContent = "• " + item.notes;
        left.appendChild(nSpan);
      }

      const actions = document.createElement("div");
      actions.className = "row";
      actions.style.gap = "6px";
      actions.style.flexWrap = "wrap";

      const revData = _vaultState.revealed[item.name];
      const showBtn = document.createElement("button");
      showBtn.type = "button";
      showBtn.className = "btn";
      showBtn.textContent = revData ? "Hide" : (item.kind === "browser_state" ? "Domains" : "Show");
      showBtn.onclick = async () => {
        if (_vaultState.revealed[item.name]) {
          delete _vaultState.revealed[item.name];
          renderVaultWorkspace();
          return;
        }
        try {
          const r = await apiPost("/api/vault/reveal", { name: item.name });
          _vaultState.revealed[item.name] = r;
          renderVaultWorkspace();
        } catch (err) { toast(err.message, "err"); }
      };
      actions.appendChild(showBtn);

      if (item.kind !== "browser_state") {
        const copyBtn = document.createElement("button");
        copyBtn.type = "button";
        copyBtn.className = "btn";
        copyBtn.textContent = "Copy";
        copyBtn.onclick = async () => {
          try {
            const r = _vaultState.revealed[item.name] || await apiPost("/api/vault/reveal", { name: item.name });
            _copyTextSafe(r.secret || "", item.kind === "login" ? "Password" : "Secret");
          } catch (err) { toast(err.message, "err"); }
        };
        actions.appendChild(copyBtn);
      }

      if (item.username) {
        const copyUserBtn = document.createElement("button");
        copyUserBtn.type = "button";
        copyUserBtn.className = "btn";
        copyUserBtn.textContent = "Copy User";
        copyUserBtn.onclick = () => _copyTextSafe(item.username, "Username");
        actions.appendChild(copyUserBtn);
      }

      const del = document.createElement("button");
      del.type = "button";
      del.className = "btn danger";
      del.textContent = "Delete";
      del.onclick = async () => {
        try {
          delete _vaultState.revealed[item.name];
          await apiPost("/api/vault/delete", { name: item.name });
          toast("Deleted '" + item.name + "' from Vault.");
          await refreshVaultAndApis();
        } catch (err) { toast(err.message, "err"); }
      };
      actions.appendChild(del);

      top.appendChild(left);
      top.appendChild(actions);
      row.appendChild(top);

      if (revData) {
        const revBox = document.createElement("div");
        revBox.style.padding = "6px 10px";
        revBox.style.borderRadius = "8px";
        revBox.style.background = "var(--panel)";
        revBox.style.border = "1px solid var(--border)";
        revBox.style.fontFamily = "ui-monospace, monospace";
        revBox.style.fontSize = "0.84rem";
        revBox.style.wordBreak = "break-all";
        if (item.kind === "browser_state") {
          const domEntries = Object.entries(revData.domains || {});
          revBox.textContent = domEntries.length
            ? domEntries.map(([d, cnt]) => d + " (" + cnt + ")").join("  |  ")
            : "No external site cookies stored.";
        } else {
          revBox.textContent = revData.secret || "(empty)";
        }
        row.appendChild(revBox);
      }

      vBox.appendChild(row);
    });
  }

  const aBox = document.getElementById("web-apis-list");
  if (aBox) {
    aBox.innerHTML = "";
    const showApis = (cat === "all" || cat === "apis");
    if (showApis) {
      if (_vaultState.apisError && apis.length === 0) {
        const errDiv = document.createElement("div");
        errDiv.className = "muted";
        errDiv.style.color = "var(--red)";
        errDiv.style.fontSize = "0.84rem";
        errDiv.textContent = "Web APIs unavailable: " + _vaultState.apisError;
        aBox.appendChild(errDiv);
      }
      const filteredApis = apis.filter(api =>
        matchesQuery([api.name, api.display_name, api.kind, api.description, api.base_url, api.credential_source])
      );
      if (filteredApis.length > 0) {
        const hdr = document.createElement("div");
        hdr.className = "muted";
        hdr.style.fontSize = "0.8rem";
        hdr.style.fontWeight = "600";
        hdr.style.marginTop = "4px";
        hdr.textContent = "MANAGED WEB APIs (" + filteredApis.length + ")";
        aBox.appendChild(hdr);
      } else if (q && cat === "apis") {
        const empty = document.createElement("div");
        empty.className = "muted";
        empty.style.fontSize = "0.84rem";
        empty.textContent = "No APIs match your search.";
        aBox.appendChild(empty);
      }

      filteredApis.forEach(api => {
        const card = document.createElement("div");
        card.className = "cap-item";
        card.style.display = "flex";
        card.style.justifyContent = "space-between";
        card.style.alignItems = "center";
        card.style.gap = "8px";
        card.style.flexWrap = "wrap";

        const left = document.createElement("div");
        left.style.display = "flex";
        left.style.flexDirection = "column";
        left.style.gap = "2px";

        const topLine = document.createElement("div");
        topLine.style.display = "flex";
        topLine.style.alignItems = "center";
        topLine.style.gap = "8px";
        topLine.style.flexWrap = "wrap";

        const nm = document.createElement("strong");
        nm.textContent = api.display_name || api.name;
        topLine.appendChild(nm);

        const stPill = document.createElement("span");
        if (api.credential_ready && api.enabled) {
          stPill.className = "pill ok";
          stPill.textContent = api.free_builtin ? "Free • Ready" : "Unlocked • Ready";
        } else if (!api.credential_ready) {
          stPill.className = "pill warn";
          stPill.textContent = "Locked • Needs Key";
        } else {
          stPill.className = "pill";
          stPill.textContent = "Disabled";
        }
        topLine.appendChild(stPill);

        const meta = document.createElement("span");
        meta.className = "muted";
        meta.style.fontSize = "0.8rem";
        meta.textContent = api.name + " • " + api.credential_source + " • " + api.rpd_used + "/" + api.rpd_limit + " rpd";
        left.appendChild(topLine);
        left.appendChild(meta);

        const btns = document.createElement("div");
        btns.className = "row";
        const tog = document.createElement("button");
        tog.type = "button";
        tog.className = api.enabled ? "btn good" : "btn";
        tog.textContent = api.enabled ? "Enabled" : "Disabled";
        tog.onclick = async () => {
          try { await apiPost("/api/web-apis/toggle", { name: api.name, enabled: !api.enabled }); await refreshVaultAndApis(); }
          catch (err) { toast(err.message, "err"); }
        };
        const tst = document.createElement("button");
        tst.type = "button";
        tst.className = "btn";
        tst.textContent = "Test";
        tst.onclick = async () => {
          tst.disabled = true;
          try {
            const tr = await apiPost("/api/web-apis/test", { name: api.name });
            toast(tr.ok ? (api.name + " reachable (HTTP " + tr.status + ")") : (api.name + ": " + (tr.error || "failed")), tr.ok ? "ok" : "err");
          } catch (err) { toast(err.message, "err"); }
          finally { tst.disabled = false; }
        };
        btns.appendChild(tog);
        btns.appendChild(tst);
        card.appendChild(left);
        card.appendChild(btns);
        aBox.appendChild(card);
      });
    }
  }
}

async function refreshVaultAndApis() {
  const pVault = apiGet("/api/vault").then(val => {
    _vaultState.loadError = "";
    _vaultState.vaultStatus = val.status || {};
    _vaultState.entries = val.entries || [];
    if (!_vaultState.vaultStatus.unlocked) _vaultState.revealed = {};
    renderVaultWorkspace();
  }).catch(err => {
    _vaultState.loadError = (err && err.message) || "Failed to load /api/vault";
    renderVaultWorkspace();
  });

  const pApis = apiGet("/api/web-apis").then(val => {
    _vaultState.apisError = "";
    _vaultState.apis = val.apis || [];
    renderVaultWorkspace();
  }).catch(err => {
    _vaultState.apisError = (err && err.message) || "Failed to load /api/web-apis";
    renderVaultWorkspace();
  });

  const pBrowser = apiGet("/api/browser/status").then(val => {
    _vaultState.browserError = "";
    _vaultState.browserStatus = val.status || {};
    renderVaultWorkspace();
  }).catch(err => {
    _vaultState.browserError = (err && err.message) || "Failed to load /api/browser/status";
    _vaultState.browserStatus = { ui_ready: false, ready: false };
    renderVaultWorkspace();
  });

  await Promise.allSettled([pVault, pApis, pBrowser]);
}

document.getElementById("vault-cat-tabs").addEventListener("click", (e) => {
  const btn = e.target.closest("[data-vcat]");
  if (!btn) return;
  _vaultState.category = btn.dataset.vcat || "all";
  document.querySelectorAll("#vault-cat-tabs [data-vcat]").forEach(b => b.classList.toggle("active", b === btn));
  renderVaultWorkspace();
});
document.getElementById("vault-search-input").addEventListener("input", (e) => {
  _vaultState.query = e.target.value || "";
  renderVaultWorkspace();
});
document.getElementById("ve-kind").addEventListener("change", _updateAddFormFields);
document.getElementById("btn-vault-toggle-add").addEventListener("click", () => {
  const formEl = document.getElementById("vault-entry-form");
  if (!formEl) return;
  const open = formEl.style.display === "none" || !formEl.style.display;
  formEl.style.display = open ? "flex" : "none";
  if (open) _updateAddFormFields();
});
document.getElementById("btn-vault-cancel-add").addEventListener("click", () => {
  const formEl = document.getElementById("vault-entry-form");
  if (formEl) formEl.style.display = "none";
});

async function _submitVaultUnlock() {
  const pwEl = document.getElementById("vault-pass-input");
  const errEl = document.getElementById("vault-auth-error");
  const pw = pwEl ? pwEl.value : "";
  if (errEl) { errEl.style.display = "none"; errEl.textContent = ""; }
  if (!pw || pw.length < 6) {
    const msg = "Enter your master passphrase (at least 6 characters).";
    if (errEl) { errEl.textContent = msg; errEl.style.display = "block"; }
    toast(msg, "err");
    return;
  }
  try {
    const cur = await apiGet("/api/vault");
    const ep = (cur.status && cur.status.initialized) ? "/api/vault/unlock" : "/api/vault/init";
    await apiPost(ep, { passphrase: pw });
    if (pwEl) pwEl.value = "";
    toast("Vault unlocked.");
    await refreshVaultAndApis();
  } catch (err) {
    const msg = err.message || "Unlock failed.";
    if (errEl) {
      errEl.textContent = msg + " (Passphrases are never stored — if forgotten, click Reset Vault to create a new one.)";
      errEl.style.display = "block";
    }
    toast(msg, "err");
  }
}
document.getElementById("btn-vault-auth").addEventListener("click", _submitVaultUnlock);
document.getElementById("btn-vault-reset").addEventListener("click", async () => {
  if (!window.confirm("Reset Vault permanently deletes secrets.vault.enc and clears saved vault entries so you can set a new master passphrase. Continue?")) {
    return;
  }
  try {
    await apiPost("/api/vault/reset", { confirm: "RESET_VAULT" });
    const errEl = document.getElementById("vault-auth-error");
    if (errEl) { errEl.style.display = "none"; errEl.textContent = ""; }
    toast("Vault reset. Enter a new master passphrase (>=6 chars) and click Create Vault.");
    await refreshVaultAndApis();
  } catch (err) { toast(err.message, "err"); }
});
document.getElementById("vault-pass-input").addEventListener("keydown", (e) => {
  if (e.key === "Enter") { e.preventDefault(); _submitVaultUnlock(); }
});
document.getElementById("btn-vault-lock").addEventListener("click", async () => {
  try {
    _vaultState.revealed = {};
    await apiPost("/api/vault/lock", {});
    toast("Vault locked.");
    await refreshVaultAndApis();
  } catch (err) { toast(err.message, "err"); }
});
document.getElementById("btn-vault-sync-obs").addEventListener("click", async () => {
  try { const res = await apiPost("/api/vault/sync-obsidian", {}); toast(res.message || "Synced Obsidian index."); refreshNotes().catch(() => {}); }
  catch (err) { toast(err.message, "err"); }
});
document.getElementById("vault-entry-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    const res = await apiPost("/api/vault/entry", {
      name: document.getElementById("ve-name").value.trim(),
      kind: document.getElementById("ve-kind").value,
      url: document.getElementById("ve-url").value.trim(),
      username: document.getElementById("ve-user").value.trim(),
      value: document.getElementById("ve-secret").value,
    });
    document.getElementById("ve-name").value = "";
    document.getElementById("ve-url").value = "";
    document.getElementById("ve-user").value = "";
    document.getElementById("ve-secret").value = "";
    document.getElementById("vault-entry-form").style.display = "none";
    const extra = res.linked_api ? (" Auto-enabled Web API `" + res.linked_api.name + "`.") : "";
    toast("Saved to encrypted Vault." + extra);
    await refreshVaultAndApis();
  } catch (err) { toast(err.message, "err"); }
});
document.getElementById("btn-browser-sync").addEventListener("click", async () => {
  try {
    const res = await apiPost("/api/browser/sync", {});
    const synced = (res.sync && res.sync.total_vault_cookies) || 0;
    toast("Synced AI browser cookies with SecretVault (" + synced + " vault cookies).");
    await refreshVaultAndApis();
  } catch (err) { toast(err.message, "err"); }
});
document.getElementById("btn-browser-clear").addEventListener("click", async () => {
  try {
    await apiPost("/api/browser/clear", {});
    toast("Cleared external cookies from SecretVault & AI browser profile.");
    await refreshVaultAndApis();
  } catch (err) { toast(err.message, "err"); }
});
document.getElementById("btn-browser-open").addEventListener("click", async () => {
  const url = (document.getElementById("browser-open-url").value || "").trim() || "https://github.com";
  try {
    const res = await apiPost("/api/browser/open", { url });
    if (res.already_open) {
      window.open(res.url || url, "_blank", "noopener");
      toast("Opened in a new tab of your BAXX AI PROFILE window. Cookies auto-sync to SecretVault.");
    } else if (res.ok) {
      toast("Opened in isolated Baxx AI Browser Profile.");
    } else {
      toast(res.error || "Could not launch isolated browser.", "err");
    }
    await refreshVaultAndApis();
  } catch (err) { toast(err.message, "err"); }
});

async function updateBrowserWatchMode(mode) {
  try {
    const res = await apiPost("/api/browser/watch-mode", { mode });
    if (res.status) {
      _vaultState.browserStatus = res.status;
      renderVaultWorkspace();
    }
    const eff = res.effective_headless ? "Headless" : "Visible";
    toast("Browser mode: " + res.watch_mode + " (" + eff + ")");
  } catch (err) { toast(err.message, "err"); }
}
document.getElementById("browser-watch-select").addEventListener("change", (e) => {
  updateBrowserWatchMode(e.target.value || "auto");
});
document.getElementById("btn-watch-toggle").addEventListener("click", () => {
  const cur = (document.getElementById("btn-watch-toggle").dataset.mode || "auto");
  const next = cur === "auto" ? "headless" : (cur === "headless" ? "visible" : "auto");
  updateBrowserWatchMode(next);
});

let _curiosityEnabled = true;
async function refreshPersona() {
  try {
    const res = await apiGet("/api/persona");
    const p = (res && res.persona) || {};
    const nm = document.getElementById("ps-name");
    const loc = document.getElementById("ps-location");
    const tn = document.getElementById("ps-tone");
    const ex = document.getElementById("ps-expr");
    const em = document.getElementById("ps-emojis");
    if (nm) nm.value = p.user_name || "";
    if (loc) loc.value = p.location || "";
    if (tn && p.tone) tn.value = p.tone;
    if (ex && p.expressiveness) ex.value = p.expressiveness;
    if (em) em.checked = p.use_emojis === true;
  } catch (e) {}
}

const personaForm = document.getElementById("persona-form");
if (personaForm) {
  personaForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await apiPost("/api/persona", {
        user_name: document.getElementById("ps-name").value.trim(),
        location: document.getElementById("ps-location").value.trim(),
        tone: document.getElementById("ps-tone").value,
        expressiveness: document.getElementById("ps-expr").value,
        use_emojis: Boolean(document.getElementById("ps-emojis") && document.getElementById("ps-emojis").checked),
      });
      toast("Saved Persona & Style preferences.");
      await Promise.allSettled([refreshPersona(), refreshAccounts()]);
    } catch (err) { toast(err.message, "err"); }
  });
}

const btnApiToggleAdd = document.getElementById("btn-api-toggle-add");
const apiRegForm = document.getElementById("api-register-form");
if (btnApiToggleAdd && apiRegForm) {
  btnApiToggleAdd.addEventListener("click", () => {
    apiRegForm.style.display = apiRegForm.style.display === "none" ? "flex" : "none";
  });
  apiRegForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      const res = await apiPost("/api/web-apis/register", {
        name: document.getElementById("ar-name").value.trim(),
        base_url: document.getElementById("ar-url").value.trim(),
        auth_type: document.getElementById("ar-auth-type").value,
        auth_param: document.getElementById("ar-auth-param").value.trim(),
        vault_entry: document.getElementById("ar-vault-entry").value.trim(),
      });
      document.getElementById("ar-name").value = "";
      document.getElementById("ar-url").value = "";
      document.getElementById("ar-auth-param").value = "";
      document.getElementById("ar-vault-entry").value = "";
      apiRegForm.style.display = "none";
      toast("Registered custom Web API: " + ((res.api && res.api.name) || "ok"));
      await refreshVaultAndApis();
    } catch (err) { toast(err.message, "err"); }
  });
}

async function refreshApiDirectory() {
  const listEl = document.getElementById("api-dir-list");
  const catEl = document.getElementById("api-dir-cat");
  const qEl = document.getElementById("api-dir-search");
  if (!listEl) return;
  try {
    const q = qEl ? qEl.value.trim() : "";
    const cat = catEl ? catEl.value : "";
    const res = await apiGet("/api/web-apis/directory?q=" + encodeURIComponent(q) + "&category=" + encodeURIComponent(cat));
    if (catEl && catEl.options.length <= 1 && Array.isArray(res.categories)) {
      res.categories.forEach(c => {
        const opt = document.createElement("option");
        opt.value = c;
        opt.textContent = c.charAt(0).toUpperCase() + c.slice(1);
        catEl.appendChild(opt);
      });
    }
    const items = res.items || [];
    listEl.innerHTML = "";
    if (!items.length) {
      const empty = document.createElement("div");
      empty.className = "muted";
      empty.textContent = "No directory APIs matched.";
      listEl.appendChild(empty);
      return;
    }
    items.forEach(item => {
      const row = document.createElement("div");
      row.className = "cap-item";
      row.style.cssText = "display:flex; justify-content:space-between; align-items:center; gap:8px; flex-wrap:wrap; padding:8px 10px;";
      const info = document.createElement("div");
      info.style.flex = "1";
      const title = document.createElement("strong");
      title.textContent = item.display_name + " [" + item.category + "]";
      const desc = document.createElement("div");
      desc.className = "muted";
      desc.style.fontSize = "0.78rem";
      desc.textContent = item.description + " · " + item.base_url;
      info.appendChild(title);
      info.appendChild(desc);
      const act = document.createElement("button");
      act.type = "button";
      act.className = item.installed ? "btn" : "btn good";
      act.disabled = Boolean(item.installed);
      act.textContent = item.installed ? (item.enabled ? "Enabled" : "Installed") : "Enable";
      act.onclick = async () => {
        try {
          act.disabled = true;
          await apiPost("/api/web-apis/directory/install", { name: item.name });
          toast("Enabled free API: " + item.name);
          await Promise.allSettled([refreshVaultAndApis(), refreshApiDirectory()]);
        } catch (err) {
          toast(err.message, "err");
          act.disabled = false;
        }
      };
      row.appendChild(info);
      row.appendChild(act);
      listEl.appendChild(row);
    });
  } catch (err) { toast(err.message, "err"); }
}

const btnApiToggleDir = document.getElementById("btn-api-toggle-dir");
const apiDirPanel = document.getElementById("api-directory-panel");
if (btnApiToggleDir && apiDirPanel) {
  btnApiToggleDir.addEventListener("click", () => {
    const open = apiDirPanel.style.display === "none";
    apiDirPanel.style.display = open ? "flex" : "none";
    if (open) refreshApiDirectory();
  });
  const dirSearch = document.getElementById("api-dir-search");
  const dirCat = document.getElementById("api-dir-cat");
  const dirSyncBtn = document.getElementById("btn-api-sync-public");
  if (dirSearch) dirSearch.addEventListener("input", refreshApiDirectory);
  if (dirCat) dirCat.addEventListener("change", refreshApiDirectory);
  if (dirSyncBtn) {
    dirSyncBtn.addEventListener("click", async () => {
      try {
        dirSyncBtn.disabled = true;
        dirSyncBtn.textContent = "Syncing…";
        const res = await apiPost("/api/web-apis/directory/sync", {});
        toast("Indexed " + (res.synced_count || 0) + " public-apis entries locally.");
        if (dirCat) {
          while (dirCat.options.length > 1) dirCat.remove(1);
        }
        await refreshApiDirectory();
      } catch (err) {
        toast(err.message, "err");
      } finally {
        dirSyncBtn.disabled = false;
        dirSyncBtn.textContent = "Sync public-apis";
      }
    });
  }
}
async function refreshTraining() {
  try {
    const res = await apiGet("/api/training");
    if (!res.ok) return;
    const rd = res.readiness || {};
    const man = res.manifest || {};
    const ev = res.latest_eval;
    const box = document.getElementById("training-status-box");
    if (!box) return;
    const parts = [];
    parts.push("1.5B Local QLoRA: " + (rd.local_1_5b_qlora_ready ? "Ready" : ("Missing [" + (rd.missing_for_local_qlora || []).join(", ") + "]")) + " (VRAM: " + (rd.vram_gb || 0) + " GB)");
    parts.push("Curated Dataset: " + (man.total_examples || 0) + " examples (train=" + (man.train_count || 0) + ", val=" + (man.val_count || 0) + ")");
    if (ev) {
      parts.push("Last Eval Gate (" + (ev.candidate || "-") + "): " + (ev.passed ? "PASSED" : "FAILED") + " " + ev.passed_count + "/" + ev.total_count);
    }
    parts.push("Active GGUF LoRA: " + (res.active_adapter || "none") + " · Adapters on disk: " + ((res.adapters || []).length));
    box.textContent = parts.join(" · ");
    const adBox = document.getElementById("training-adapters-list");
    if (adBox) {
      adBox.innerHTML = "";
      (res.adapters || []).forEach(ad => {
        const row = document.createElement("div");
        row.className = "cap-item";
        row.style.cssText = "display:flex; justify-content:space-between; align-items:center; gap:8px; flex-wrap:wrap;";
        const lbl = document.createElement("span");
        lbl.textContent = ad.name + " (" + ad.size_mb + " MB)" + (ad.active ? " [ACTIVE]" : "");
        row.appendChild(lbl);
        if (!ad.active) {
          const ab = document.createElement("button");
          ab.type = "button";
          ab.className = "btn good";
          ab.style.padding = "4px 10px";
          ab.textContent = "Activate";
          ab.onclick = async () => {
            ab.disabled = true;
            try {
              const ar = await apiPost("/api/training/adapter", { action: "activate", adapter: ad.name });
              toast(ar.activated ? ("Activated " + ad.name) : (ar.error || "Eval blocked activation"), ar.activated ? "ok" : "err");
              await refreshTraining();
            } catch (err) { toast(err.message, "err"); ab.disabled = false; }
          };
          row.appendChild(ab);
        }
        adBox.appendChild(row);
      });
    }
  } catch (e) {}
}

const btnRunEval = document.getElementById("btn-run-eval");
if (btnRunEval) {
  btnRunEval.addEventListener("click", async () => {
    btnRunEval.disabled = true;
    try {
      const res = await apiPost("/api/training/eval", { candidate: "ui" });
      const ev = res.eval || {};
      toast("Eval Gate " + (ev.passed ? "PASSED" : "FAILED") + " (" + ev.passed_count + "/" + ev.total_count + ")", ev.passed ? "ok" : "err");
      await refreshTraining();
    } catch (err) { toast(err.message, "err"); }
    finally { btnRunEval.disabled = false; }
  });
}
const btnCurateDs = document.getElementById("btn-curate-ds");
if (btnCurateDs) {
  btnCurateDs.addEventListener("click", async () => {
    btnCurateDs.disabled = true;
    try {
      const res = await apiPost("/api/training/collect", {});
      const m = res.manifest || {};
      toast("Curated " + (m.total_examples || 0) + " examples (train=" + (m.train_count || 0) + ", val=" + (m.val_count || 0) + ")");
      await refreshTraining();
    } catch (err) { toast(err.message, "err"); }
    finally { btnCurateDs.disabled = false; }
  });
}
const btnTrainLora = document.getElementById("btn-train-lora");
if (btnTrainLora) {
  btnTrainLora.addEventListener("click", async () => {
    btnTrainLora.disabled = true;
    try {
      const res = await apiPost("/api/training/run", {});
      if (res.ok) {
        toast("Trained & activated GGUF LoRA adapter!");
      } else {
        toast(res.error || "Training skipped / failed", "err");
      }
      await refreshTraining();
    } catch (err) { toast(err.message, "err"); }
    finally { btnTrainLora.disabled = false; }
  });
}
const btnRollback = document.getElementById("btn-lora-rollback");
if (btnRollback) {
  btnRollback.addEventListener("click", async () => {
    try {
      await apiPost("/api/training/adapter", { action: "rollback" });
      toast("Cleared / rolled back active GGUF LoRA adapter.");
      await refreshTraining();
    } catch (err) { toast(err.message, "err"); }
  });
}
async function refreshAdaptive() {
  try {
    const res = await apiGet("/api/adaptive");
    if (!res.ok) return;
    const ds = res.dataset || {};
    const cur = res.curiosity || {};
    const cont = res.continuity || {};
    _curiosityEnabled = cur.enabled !== false;
    const cBtn = document.getElementById("btn-curiosity-toggle");
    if (cBtn) cBtn.textContent = _curiosityEnabled ? "Curiosity: On" : "Curiosity: Off";
    const pPill = document.getElementById("adaptive-pairs-pill");
    if (pPill) pPill.textContent = (ds.training_pairs || 0) + " training pairs";
    const briefEl = document.getElementById("adaptive-continuity-brief");
    if (briefEl) briefEl.textContent = cont.brief || "No episodic session continuity distilled yet (saved/ended chats build this automatically).";

    const skBox = document.getElementById("adaptive-skills-list");
    if (skBox) {
      skBox.innerHTML = "";
      (res.skills || []).forEach(sk => {
        const row = document.createElement("div");
        row.className = "cap-item row";
        row.style.justifyContent = "space-between";
        row.style.padding = "7px 10px";
        const left = document.createElement("div");
        const titleEl = document.createElement("strong");
        titleEl.textContent = sk.name || "";
        const trigEl = document.createElement("span");
        trigEl.className = "muted";
        trigEl.textContent = " [" + (sk.triggers || []).join(", ") + "]";
        const instrEl = document.createElement("div");
        instrEl.className = "muted";
        instrEl.style.fontSize = "0.8rem";
        instrEl.textContent = sk.instructions || "";
        left.appendChild(titleEl); left.appendChild(trigEl); left.appendChild(instrEl);
        const del = document.createElement("button");
        del.type = "button"; del.className = "btn danger"; del.textContent = "Delete";
        del.onclick = async () => {
          await apiPost("/api/adaptive/skills", { action: "delete", slug: sk.slug });
          toast("Deleted skill " + sk.name);
          refreshAdaptive().catch(() => {});
        };
        row.appendChild(left); row.appendChild(del);
        skBox.appendChild(row);
      });
    }
    const qBox = document.getElementById("adaptive-curiosity-list");
    if (qBox) {
      const qn = (cur.queued || []).length;
      const an = cur.answered_count || 0;
      qBox.textContent = "Curiosity queue: " + qn + " pending · " + an + " answered (cooldown " + (cur.turns_since_last || 0) + "/" + (cur.cooldown_turns || 5) + " turns).";
    }
  } catch (e) {}
}

const cToggleBtn = document.getElementById("btn-curiosity-toggle");
if (cToggleBtn) {
  cToggleBtn.addEventListener("click", async () => {
    try {
      await apiPost("/api/adaptive/curiosity", { action: "toggle", enabled: !_curiosityEnabled });
      await refreshAdaptive();
    } catch (err) { toast(err.message, "err"); }
  });
}

let _activeCuriosityTopic = "";
function showCuriosityDialog(item) {
  const dlg = document.getElementById("curiosity-popup-modal");
  const qEl = document.getElementById("curiosity-popup-question");
  const rEl = document.getElementById("curiosity-popup-reason");
  const tEl = document.getElementById("curiosity-popup-topic");
  const inp = document.getElementById("curiosity-popup-input");
  if (!dlg || !qEl || !inp || !item || !item.question) return;
  _activeCuriosityTopic = String(item.topic || "curiosity");
  if (tEl) tEl.textContent = _activeCuriosityTopic.replace(/_/g, " ");
  qEl.textContent = item.question;
  if (rEl) {
    const why = String(item.reason || "").trim();
    rEl.textContent = why ? "Why: " + why : "";
    rEl.style.display = why ? "block" : "none";
  }
  inp.value = "";
  dlg.classList.add("show");
  setTimeout(() => inp.focus(), 40);
}
function hideCuriosityDialog() {
  const dlg = document.getElementById("curiosity-popup-modal");
  if (dlg) dlg.classList.remove("show");
  _activeCuriosityTopic = "";
}
const cForm = document.getElementById("curiosity-popup-form");
if (cForm) {
  cForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const inp = document.getElementById("curiosity-popup-input");
    const ans = (inp ? inp.value : "").trim();
    if (!ans) return;
    try {
      await apiPost("/api/adaptive/curiosity", { action: "answer", topic: _activeCuriosityTopic, answer: ans });
      hideCuriosityDialog();
      toast("Saved your preference for Baxx.");
      refreshAdaptive().catch(() => {});
      refreshPersona().catch(() => {});
    } catch (err) { toast(err.message, "err"); }
  });
}
const cDismiss = document.getElementById("curiosity-popup-skip");
if (cDismiss) {
  cDismiss.addEventListener("click", async () => {
    const topic = _activeCuriosityTopic;
    hideCuriosityDialog();
    try { await apiPost("/api/adaptive/curiosity", { action: "dismiss", topic }); } catch (e) {}
    refreshAdaptive().catch(() => {});
  });
}
const cMute = document.getElementById("curiosity-popup-mute");
if (cMute) {
  cMute.addEventListener("click", async () => {
    const topic = _activeCuriosityTopic;
    hideCuriosityDialog();
    try {
      await apiPost("/api/adaptive/curiosity", { action: "dismiss", topic, mute: true });
      toast("Muted topic '" + topic + "'.");
    } catch (e) {}
    refreshAdaptive().catch(() => {});
  });
}

let _activeApiRecovery = null;
function showApiRecoveryDialog(item) {
  const dlg = document.getElementById("api-recovery-modal");
  const routeEl = document.getElementById("api-recovery-route");
  const reasonEl = document.getElementById("api-recovery-reason");
  const neededEl = document.getElementById("api-recovery-needed");
  const inp = document.getElementById("api-recovery-input");
  if (!dlg || !reasonEl || !neededEl || !inp || !item) return;
  _activeApiRecovery = item;
  if (routeEl) routeEl.textContent = String(item.route || "api").toUpperCase();
  reasonEl.textContent = "Issue: " + String(item.reason || "API or search backend could not complete this task.");
  neededEl.textContent = "Option: Provide " + String(item.needed || "a direct URL, API key in Vault, or narrower keywords") + ", Retry, or Drop this task.";
  inp.value = "";
  dlg.classList.add("show");
  setTimeout(() => inp.focus(), 40);
}
function hideApiRecoveryDialog() {
  const dlg = document.getElementById("api-recovery-modal");
  if (dlg) dlg.classList.remove("show");
  _activeApiRecovery = null;
}
const arForm = document.getElementById("api-recovery-form");
if (arForm) {
  arForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const val = (document.getElementById("api-recovery-input")?.value || "").trim();
    if (!val) {
      toast("Enter a URL, clearer keywords, or click Retry / Drop Task.", "err");
      return;
    }
    hideApiRecoveryDialog();
    await sendChat(val);
  });
}
const arRetry = document.getElementById("api-recovery-retry");
if (arRetry) {
  arRetry.addEventListener("click", async () => {
    hideApiRecoveryDialog();
    await sendChat("retry");
  });
}
const arSetup = document.getElementById("api-recovery-setup");
if (arSetup) {
  arSetup.addEventListener("click", () => {
    const setupNav = document.querySelector('.nav-btn[data-tab="setup"]');
    if (setupNav) setupNav.click();
    toast("Configure APIs or Vault keys in Setup, then return and click Retry.");
  });
}
const arDrop = document.getElementById("api-recovery-drop");
if (arDrop) {
  arDrop.addEventListener("click", async () => {
    try {
      arDrop.disabled = true;
      const res = await apiPost("/api/search/recovery", { action: "drop" });
      hideApiRecoveryDialog();
      if (res && res.reply) {
        appendChatBubble(res.reply, "baxx", false, "Task dropped");
        chatHistory.push({ who: "baxx", text: res.reply, metaText: "Task dropped" });
        saveChatSession();
      }
      if (res && res.chats_view) renderChatsView(res.chats_view, { loadMessages: false });
      toast("Task dropped and feedback recorded.");
    } catch (err) {
      toast(err.message, "err");
    } finally {
      arDrop.disabled = false;
    }
  });
}
const skAddForm = document.getElementById("skill-add-form");
if (skAddForm) {
  skAddForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await apiPost("/api/adaptive/skills", {
        action: "save",
        name: document.getElementById("sk-name").value.trim(),
        triggers: document.getElementById("sk-triggers").value.trim(),
        instructions: document.getElementById("sk-instr").value.trim(),
      });
      document.getElementById("sk-name").value = "";
      document.getElementById("sk-triggers").value = "";
      document.getElementById("sk-instr").value = "";
      toast("Saved learned SKILL.md recipe.");
      await refreshAdaptive();
    } catch (err) { toast(err.message, "err"); }
  });
}

(async () => {
  connectEventStream();
  refreshVaultAndApis().catch(() => {});
  refreshNotes().catch(() => {});
  refreshReports().catch(() => {});
  refreshResourceMode().catch(() => {});
  refreshAdaptive().catch(() => {});
  refreshTraining().catch(() => {});
  refreshPersona().catch(() => {});
  await Promise.allSettled([
    refreshHealthAndSetup(),
    refreshAccounts(),
    refreshChats({ loadMessages: true, askSessionChoice: true }),
    refreshCatalog(),
    refreshTools(),
  ]);
  await refreshRagDocs().catch(() => {});
})();
