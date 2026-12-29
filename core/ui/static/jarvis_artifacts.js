/* Jarvis Hands-Free Voice Mode + Sandboxed Artifacts Preview Pane */
(function () {
  "use strict";

  const csrfMeta = document.querySelector('meta[name="baxx-csrf"]');
  const csrfToken = csrfMeta ? csrfMeta.content : "";

  function headersJson() {
    const h = { "Content-Type": "application/json" };
    if (csrfToken) h["X-Baxx-CSRF"] = csrfToken;
    return h;
  }

  function escapeHtml(s) {
    return String(s || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function miniMarkdown(src) {
    const esc = escapeHtml(src);
    return esc
      .replace(/```([\s\S]*?)```/g, (_, c) => `<pre><code>${c.trim()}</code></pre>`)
      .replace(/^### (.*)$/gm, "<h3>$1</h3>")
      .replace(/^## (.*)$/gm, "<h2>$1</h2>")
      .replace(/^# (.*)$/gm, "<h1>$1</h1>")
      .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
      .replace(/`([^`]+)`/g, "<code>$1</code>")
      .replace(/\n/g, "<br>");
  }

  // ---------------- Artifacts Preview Drawer ----------------
  const drawer = document.createElement("aside");
  drawer.className = "artifact-drawer";
  drawer.setAttribute("aria-label", "Artifact Preview");
  drawer.innerHTML = `
    <div class="artifact-drawer-head">
      <strong id="art-title" style="color:#7dd3fc; font-size:0.88rem;">Artifact Preview</strong>
      <div class="row" style="gap:6px;">
        <button type="button" class="copy-btn" id="art-toggle">Raw</button>
        <button type="button" class="copy-btn" id="art-copy">Copy</button>
        <button type="button" class="copy-btn" id="art-dl">Download</button>
        <button type="button" class="copy-btn" id="art-close">&#10005;</button>
      </div>
    </div>
    <div class="artifact-drawer-body" id="art-body"></div>
  `;
  document.body.appendChild(drawer);

  let artState = { code: "", lang: "txt", raw: false };

  function renderArtifact() {
    const body = document.getElementById("art-body");
    const toggle = document.getElementById("art-toggle");
    toggle.textContent = artState.raw ? "Rendered" : "Raw";
    const lang = (artState.lang || "").toLowerCase();
    if (artState.raw || !["html", "htm", "svg", "xml", "md", "markdown"].includes(lang)) {
      body.innerHTML = `<pre class="artifact-raw">${escapeHtml(artState.code)}</pre>`;
      return;
    }
    if (lang === "md" || lang === "markdown") {
      body.innerHTML = `<div class="artifact-md">${miniMarkdown(artState.code)}</div>`;
      return;
    }
    // Strictly sandboxed iframe (NO allow-same-origin) so artifacts cannot access Baxx CSRF/session.
    const iframe = document.createElement("iframe");
    iframe.className = "artifact-frame";
    iframe.setAttribute("sandbox", "allow-scripts");
    iframe.srcdoc = lang === "svg"
      ? `<!doctype html><html><body style="margin:0;display:flex;align-items:center;justify-content:center;min-height:100vh;">${artState.code}</body></html>`
      : artState.code;
    body.innerHTML = "";
    body.appendChild(iframe);
  }

  function openArtifact(code, lang) {
    artState = { code: code || "", lang: (lang || "txt").toLowerCase(), raw: false };
    document.getElementById("art-title").textContent = `Artifact (${artState.lang || "code"})`;
    renderArtifact();
    drawer.classList.add("open");
  }

  document.getElementById("art-close").onclick = () => drawer.classList.remove("open");
  document.getElementById("art-toggle").onclick = () => { artState.raw = !artState.raw; renderArtifact(); };
  document.getElementById("art-copy").onclick = () => navigator.clipboard && navigator.clipboard.writeText(artState.code);
  document.getElementById("art-dl").onclick = () => {
    const ext = (artState.lang || "txt").replace(/[^a-z0-9]/g, "") || "txt";
    const blob = new Blob([artState.code], { type: "text/plain;charset=utf-8" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = `baxx-artifact.${ext}`;
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  };

  function detectLang(codeEl) {
    const cls = codeEl.className || "";
    const m = cls.match(/language-([a-z0-9_+-]+)/i);
    if (m) return m[1].toLowerCase();
    const t = (codeEl.textContent || "").trim();
    if (/^<!doctype\s+html|^<html\b/i.test(t)) return "html";
    if (/^<svg\b/i.test(t)) return "svg";
    if (/^#{1,3}\s+/m.test(t) && t.split("\n").length >= 3) return "md";
    return "txt";
  }

  function attachArtifactButtons() {
    const log = document.getElementById("chat-log");
    if (!log) return;
    log.querySelectorAll("pre > code").forEach((codeEl) => {
      const pre = codeEl.parentElement;
      if (!pre || pre.dataset.artWired) return;
      const text = codeEl.textContent || "";
      const lang = detectLang(codeEl);
      if (text.split("\n").length < 4 && !["html", "svg", "md", "markdown"].includes(lang)) return;
      pre.dataset.artWired = "1";
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "artifact-preview-btn";
      btn.textContent = "Preview";
      btn.onclick = () => openArtifact(text, lang);
      pre.appendChild(btn);
    });
  }

  // ---------------- Jarvis Hands-Free Voice Mode ----------------
  let jarvisOn = false;
  let recognition = null;
  let lastSpokenHash = "";
  let activeAudio = null;

  function pickJarvisVoice() {
    const voices = (window.speechSynthesis && window.speechSynthesis.getVoices()) || [];
    return (
      voices.find((v) => /en-gb/i.test(v.lang) && /male|daniel|george|ryan/i.test(v.name)) ||
      voices.find((v) => /en-(gb|us)/i.test(v.lang)) ||
      voices[0] ||
      null
    );
  }

  function speakBrowserFallback(text) {
    if (!window.speechSynthesis || !text) return;
    try {
      window.speechSynthesis.cancel();
      const u = new SpeechSynthesisUtterance(text);
      const v = pickJarvisVoice();
      if (v) u.voice = v;
      u.rate = 1.04;
      u.pitch = 0.96;
      setJarvisVisual("speaking");
      u.onend = () => setJarvisVisual(jarvisOn ? "listening" : "idle");
      u.onerror = () => setJarvisVisual(jarvisOn ? "listening" : "idle");
      window.speechSynthesis.speak(u);
    } catch (_err) {
      setJarvisVisual(jarvisOn ? "listening" : "idle");
    }
  }

  async function speakReply(rawText) {
    const text = String(rawText || "").trim();
    if (!text) return;
    const h = text.slice(0, 120) + ":" + text.length;
    if (h === lastSpokenHash) return;
    lastSpokenHash = h;
    if (activeAudio) {
      try { activeAudio.pause(); } catch (_e) {}
      activeAudio = null;
    }
    try {
      const resp = await fetch("/api/voice/speak", {
        method: "POST",
        headers: headersJson(),
        body: JSON.stringify({ text }),
      });
      const data = await resp.json();
      if (data && data.ok && data.wav_b64) {
        const audio = new Audio("data:audio/wav;base64," + data.wav_b64);
        activeAudio = audio;
        setJarvisVisual("speaking");
        audio.onended = () => setJarvisVisual(jarvisOn ? "listening" : "idle");
        await audio.play();
        return;
      }
      speakBrowserFallback((data && data.speech_text) || text);
    } catch (_err) {
      speakBrowserFallback(text);
    }
  }

  let jarvisBtn = null;
  function setJarvisVisual(state) {
    if (!jarvisBtn) return;
    jarvisBtn.classList.remove("active", "listening", "speaking");
    const label = jarvisBtn.querySelector(".jarvis-label");
    if (state === "listening") {
      jarvisBtn.classList.add("active", "listening");
      if (label) label.textContent = "Jarvis: Listening";
    } else if (state === "speaking") {
      jarvisBtn.classList.add("active", "speaking");
      if (label) label.textContent = "Jarvis: Speaking";
    } else {
      if (label) label.textContent = "Jarvis Voice";
    }
  }

  function submitVoiceCommand(transcript) {
    const clean = String(transcript || "").trim();
    if (!clean) return;
    const input = document.getElementById("chat-input");
    const form = document.getElementById("chat-form");
    if (!input) return;
    input.value = clean;
    input.dispatchEvent(new Event("input", { bubbles: true }));
    if (form && typeof form.requestSubmit === "function") {
      form.requestSubmit();
    } else if (form) {
      form.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
    }
  }

  function toggleJarvis() {
    jarvisOn = !jarvisOn;
    if (!jarvisOn) {
      if (recognition) { try { recognition.stop(); } catch (_e) {} }
      if (window.speechSynthesis) { try { window.speechSynthesis.cancel(); } catch (_e) {} }
      if (activeAudio) { try { activeAudio.pause(); } catch (_e) {} }
      setJarvisVisual("idle");
      return;
    }
    const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!SR) {
      alert("Hands-free speech recognition is unavailable in this browser. Try Chrome/Edge or use /api/voice/transcribe.");
      jarvisOn = false;
      setJarvisVisual("idle");
      return;
    }
    recognition = new SR();
    recognition.continuous = true;
    recognition.interimResults = false;
    recognition.lang = "en-US";
    recognition.onresult = (ev) => {
      const res = ev.results[ev.results.length - 1];
      if (!res || !res.isFinal) return;
      const said = (res[0] && res[0].transcript) || "";
      if (said.trim()) submitVoiceCommand(said.trim());
    };
    recognition.onend = () => {
      if (jarvisOn) { try { recognition.start(); } catch (_e) {} }
    };
    try {
      recognition.start();
      setJarvisVisual("listening");
    } catch (_e) {
      jarvisOn = false;
      setJarvisVisual("idle");
    }
  }

  function mountJarvisButton() {
    const headRow = document.querySelector(".chat-head .row");
    if (!headRow || document.getElementById("btn-jarvis-voice")) return;
    jarvisBtn = document.createElement("button");
    jarvisBtn.type = "button";
    jarvisBtn.id = "btn-jarvis-voice";
    jarvisBtn.className = "jarvis-btn";
    jarvisBtn.title = "Toggle hands-free Jarvis voice mode (listen + speak back)";
    jarvisBtn.innerHTML = `<span class="jarvis-orb"></span><span class="jarvis-label">Jarvis Voice</span>`;
    jarvisBtn.onclick = toggleJarvis;
    headRow.insertBefore(jarvisBtn, headRow.firstChild);
  }

  function initObservers() {
    mountJarvisButton();
    attachArtifactButtons();
    const log = document.getElementById("chat-log");
    if (!log) return;
    const obs = new MutationObserver(() => {
      attachArtifactButtons();
      if (!jarvisOn) return;
      const msgs = log.querySelectorAll(".msg.assistant, .chat-msg.assistant, [data-role='assistant']");
      if (msgs.length) {
        const last = msgs[msgs.length - 1];
        const txt = (last.textContent || "").trim();
        if (txt && txt.length >= 2) speakReply(txt);
      }
    });
    obs.observe(log, { childList: true, subtree: true });
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", initObservers);
  } else {
    initObservers();
  }
})();
