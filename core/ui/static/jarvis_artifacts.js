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

  // ---------------- Jarvis Hands-Free Voice Mode (Inline in Chat Tab) ----------------
  let jarvisOn = false;
  let recognition = null;
  let lastSpokenHash = "";
  let activeAudio = null;
  let voiceSelect = null;
  let voiceStatusEl = null;
  let voicePanel = null;
  let contCheckbox = null;
  let browserVoices = [];

  const PREFERRED_BROWSER_RE = /(natural|neural|google uk english male|google us english|samantha|daniel|serena|oliver|ava|zoe|aria|jenny|ryan|libby|sonia)/i;

  function loadInlineVoices() {
    if (!voiceSelect) return;
    const saved = localStorage.getItem("baxx_voice_id") || "";
    browserVoices = ((window.speechSynthesis && window.speechSynthesis.getVoices()) || [])
      .filter((v) => /^en/i.test(v.lang))
      .sort((a, b) => Number(PREFERRED_BROWSER_RE.test(b.name)) - Number(PREFERRED_BROWSER_RE.test(a.name)));

    fetch("/api/voice/voices").then((r) => r.json()).then((d) => {
      const piper = (d && d.voices) || [];
      voiceSelect.innerHTML = "";
      piper.forEach((v) => {
        const opt = document.createElement("option");
        opt.value = "piper:" + v.id;
        opt.textContent = (v.installed ? "★ " : "") + v.label + (v.installed ? " (local)" : "");
        voiceSelect.appendChild(opt);
      });
      browserVoices.slice(0, 10).forEach((v) => {
        const opt = document.createElement("option");
        opt.value = "browser:" + v.name;
        opt.textContent = v.name + " (" + v.lang + ")";
        voiceSelect.appendChild(opt);
      });
      if (saved && Array.from(voiceSelect.options).some((o) => o.value === saved)) {
        voiceSelect.value = saved;
      } else {
        const firstLocal = piper.find((v) => v.installed);
        if (firstLocal) voiceSelect.value = "piper:" + firstLocal.id;
        else if (browserVoices.length) voiceSelect.value = "browser:" + browserVoices[0].name;
      }
    }).catch(() => {});
  }

  function pickJarvisVoice() {
    const val = (voiceSelect && voiceSelect.value) || "";
    const wantedName = val.startsWith("browser:") ? val.slice(8) : "";
    return browserVoices.find((v) => v.name === wantedName) || browserVoices[0] || null;
  }

  function pauseRecForSpeech() {
    if (recognition && jarvisOn) {
      try { recognition.onend = null; recognition.stop(); } catch (_e) {}
    }
  }

  function resumeRecAfterSpeech() {
    if (!jarvisOn || !recognition || (contCheckbox && !contCheckbox.checked)) return;
    setTimeout(() => {
      if (!jarvisOn || !recognition) return;
      recognition.onend = window._baxxRecOnEnd || null;
      try { recognition.start(); setJarvisVisual("listening"); } catch (_e) {}
    }, 350);
  }

  function speakBrowserFallback(text) {
    if (!window.speechSynthesis || !text) return;
    try {
      window.speechSynthesis.cancel();
      pauseRecForSpeech();
      const u = new SpeechSynthesisUtterance(text);
      const v = pickJarvisVoice();
      if (v) u.voice = v;
      u.rate = 1.03;
      u.pitch = 0.96;
      setJarvisVisual("speaking");
      u.onend = () => { setJarvisVisual(jarvisOn ? "listening" : "idle"); resumeRecAfterSpeech(); };
      u.onerror = () => { setJarvisVisual(jarvisOn ? "listening" : "idle"); resumeRecAfterSpeech(); };
      window.speechSynthesis.speak(u);
    } catch (_err) {
      setJarvisVisual(jarvisOn ? "listening" : "idle");
      resumeRecAfterSpeech();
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
    const val = (voiceSelect && voiceSelect.value) || "";
    if (val.startsWith("browser:")) {
      speakBrowserFallback(text);
      return;
    }
    const voiceId = val.startsWith("piper:") ? val.slice(6) : "";
    try {
      const resp = await fetch("/api/voice/speak", {
        method: "POST",
        headers: headersJson(),
        body: JSON.stringify({ text, voice_id: voiceId }),
      });
      const data = await resp.json();
      if (data && data.ok && data.wav_b64) {
        pauseRecForSpeech();
        const audio = new Audio("data:audio/wav;base64," + data.wav_b64);
        activeAudio = audio;
        setJarvisVisual("speaking");
        audio.onended = () => { setJarvisVisual(jarvisOn ? "listening" : "idle"); resumeRecAfterSpeech(); };
        await audio.play();
        return;
      }
      speakBrowserFallback((data && data.speech_text) || text);
    } catch (_err) {
      speakBrowserFallback(text);
    }
  }

  let jarvisBtn = null;
  let mediaRecorder = null;
  let recordedChunks = [];

  function setJarvisVisual(state) {
    if (jarvisBtn) {
      jarvisBtn.classList.remove("active", "listening", "speaking");
      if (state === "listening") {
        jarvisBtn.classList.add("active", "listening");
        jarvisBtn.title = "Listening… click again to stop";
      } else if (state === "speaking") {
        jarvisBtn.classList.add("active", "speaking");
        jarvisBtn.title = "Speaking reply…";
      } else {
        jarvisBtn.title = "Click to talk (uses local faster-whisper + Piper voice)";
      }
    }
    if (voiceStatusEl) {
      voiceStatusEl.textContent =
        state === "listening" ? "Listening — click mic to send…" :
        state === "speaking" ? "Speaking reply…" :
        state === "transcribing" ? "Transcribing locally…" :
        "Mic ready — click mic beside paperclip";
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

  async function toggleMediaRecorder() {
    if (mediaRecorder && mediaRecorder.state === "recording") {
      mediaRecorder.stop();
      jarvisOn = false;
      setJarvisVisual("transcribing");
      return;
    }
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      if (voiceStatusEl) voiceStatusEl.textContent = "Microphone API unavailable (check browser mic permission / HTTPS).";
      return;
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      recordedChunks = [];
      mediaRecorder = new MediaRecorder(stream);
      mediaRecorder.ondataavailable = (ev) => {
        if (ev.data && ev.data.size > 0) recordedChunks.push(ev.data);
      };
      mediaRecorder.onstop = async () => {
        stream.getTracks().forEach((t) => t.stop());
        const blob = new Blob(recordedChunks, { type: "audio/webm" });
        const reader = new FileReader();
        reader.onloadend = async () => {
          try {
            const resp = await fetch("/api/voice/transcribe", {
              method: "POST",
              headers: headersJson(),
              body: JSON.stringify({ audio_b64: String(reader.result || ""), ext: ".webm" }),
            });
            const data = await resp.json();
            if (data && data.ok && data.text) {
              setJarvisVisual("idle");
              submitVoiceCommand(data.command_text || data.text);
            } else {
              setJarvisVisual("idle");
              if (voiceStatusEl) voiceStatusEl.textContent = (data && data.error) || "Didn't catch that — try again.";
            }
          } catch (_err) {
            setJarvisVisual("idle");
            if (voiceStatusEl) voiceStatusEl.textContent = "Transcription error.";
          }
        };
        reader.readAsDataURL(blob);
      };
      mediaRecorder.start();
      jarvisOn = true;
      setJarvisVisual("listening");
    } catch (_err) {
      jarvisOn = false;
      setJarvisVisual("idle");
      if (voiceStatusEl) voiceStatusEl.textContent = "Microphone permission denied.";
    }
  }

  function toggleJarvis() {
    if (voicePanel) voicePanel.classList.add("open");
    if (activeAudio) { try { activeAudio.pause(); } catch (_e) {} activeAudio = null; }
    if (window.speechSynthesis) { try { window.speechSynthesis.cancel(); } catch (_e) {} }

    const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!SR) {
      // Firefox & non-SpeechRecognition browsers: record via MediaRecorder -> local faster-whisper
      toggleMediaRecorder();
      return;
    }
    jarvisOn = !jarvisOn;
    if (!jarvisOn) {
      if (recognition) { try { recognition.stop(); } catch (_e) {} }
      setJarvisVisual("idle");
      return;
    }
    recognition = new SR();
    recognition.continuous = !(contCheckbox && !contCheckbox.checked);
    recognition.interimResults = false;
    recognition.lang = "en-US";
    recognition.onresult = (ev) => {
      const res = ev.results[ev.results.length - 1];
      if (!res || !res.isFinal) return;
      const said = (res[0] && res[0].transcript) || "";
      if (said.trim()) submitVoiceCommand(said.trim());
    };
    recognition.onerror = () => {
      jarvisOn = false;
      setJarvisVisual("idle");
    };
    window._baxxRecOnEnd = () => {
      if (jarvisOn && (!contCheckbox || contCheckbox.checked)) {
        try { recognition.start(); } catch (_e) {}
      } else if (jarvisOn) {
        jarvisOn = false;
        setJarvisVisual("idle");
      }
    };
    recognition.onend = window._baxxRecOnEnd;
    try {
      recognition.start();
      setJarvisVisual("listening");
    } catch (_e) {
      jarvisOn = false;
      setJarvisVisual("idle");
    }
  }

  function mountJarvisButton() {
    jarvisBtn = document.getElementById("chat-voice-btn");
    if (jarvisBtn && !jarvisBtn.dataset.wired) {
      jarvisBtn.dataset.wired = "1";
      jarvisBtn.onclick = toggleJarvis;
    }
    const chatForm = document.getElementById("chat-form");
    if (chatForm && chatForm.parentElement && !document.getElementById("jarvis-inline-panel")) {
      voicePanel = document.createElement("div");
      voicePanel.id = "jarvis-inline-panel";
      voicePanel.className = "jarvis-inline-panel";
      voicePanel.innerHTML = `
        <div class="row" style="gap:8px; align-items:center; flex-wrap:wrap;">
          <strong style="color:#7dd3fc; font-size:0.82rem;">Voice</strong>
          <select id="jarvis-inline-select" class="jarvis-inline-select" aria-label="Talkback voice"></select>
          <label class="muted" style="font-size:0.76rem;"><input type="checkbox" id="jarvis-inline-cont" checked> Continuous</label>
          <span id="jarvis-inline-status" class="jarvis-inline-status">Mic ready — click mic beside paperclip</span>
        </div>
        <div class="row" style="gap:6px;">
          <button type="button" class="copy-btn" id="jarvis-inline-test">Test Voice</button>
          <button type="button" class="copy-btn" id="jarvis-inline-close">&#10005;</button>
        </div>
      `;
      chatForm.parentElement.insertBefore(voicePanel, chatForm);
      voiceSelect = document.getElementById("jarvis-inline-select");
      voiceStatusEl = document.getElementById("jarvis-inline-status");
      contCheckbox = document.getElementById("jarvis-inline-cont");
      voiceSelect.onchange = () => localStorage.setItem("baxx_voice_id", voiceSelect.value);
      document.getElementById("jarvis-inline-test").onclick = () => {
        lastSpokenHash = "";
        speakReply("Good evening. Baxx voice is online and ready.");
      };
      document.getElementById("jarvis-inline-close").onclick = () => voicePanel.classList.remove("open");
      if (window.speechSynthesis) window.speechSynthesis.onvoiceschanged = loadInlineVoices;
      loadInlineVoices();
    }
  }

  let speakTimer = null;
  let lastBubbleCount = 0;

  function initObservers() {
    mountJarvisButton();
    attachArtifactButtons();
    const log = document.getElementById("chat-log");
    if (!log) return;
    lastBubbleCount = log.querySelectorAll(".msg.baxx").length;
    const obs = new MutationObserver(() => {
      attachArtifactButtons();
      const bubbles = log.querySelectorAll(".msg.baxx");
      if (!bubbles.length) return;
      const panelOpen = voicePanel && voicePanel.classList.contains("open");
      if (!jarvisOn && !panelOpen) {
        lastBubbleCount = bubbles.length;
        return;
      }
      if (bubbles.length < lastBubbleCount) {
        lastBubbleCount = bubbles.length;
        return;
      }
      const last = bubbles[bubbles.length - 1];
      const bodyEl = last.querySelector(".md-body") || last;
      const txt = (bodyEl.textContent || "").trim();
      if (!txt || txt.length < 2) return;
      if (speakTimer) clearTimeout(speakTimer);
      // Wait for streaming reply to settle so Baxx speaks the complete sentence smoothly once.
      speakTimer = setTimeout(() => {
        const curBubbles = log.querySelectorAll(".msg.baxx");
        lastBubbleCount = curBubbles.length;
        const curLast = curBubbles[curBubbles.length - 1];
        if (!curLast) return;
        const curBody = curLast.querySelector(".md-body") || curLast;
        const finalTxt = (curBody.textContent || "").trim();
        if (finalTxt && finalTxt.length >= 2) speakReply(finalTxt);
      }, 650);
    });
    obs.observe(log, { childList: true, subtree: true, characterData: true });
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", initObservers);
  } else {
    initObservers();
  }
})();
