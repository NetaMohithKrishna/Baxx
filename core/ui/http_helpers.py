"""Shared HTTP helpers, constants, and remote unlock page for Baxx UI."""

from __future__ import annotations

from email.parser import BytesParser
from email.policy import default as email_policy
from pathlib import Path
import re
from typing import Any

MAX_UPLOAD_BYTES = 50 * 1024 * 1024  # 50 MB upload cap
_REMOTE_COOKIE_NAME = "baxx_remote_session"
_AI_PROFILE_COOKIE_NAME = "baxx_ai_profile_session"

_REMOTE_LOGIN_HTML = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Baxx Remote Unlock</title>
<style>
  body { margin:0; font-family:Inter,system-ui,-apple-system,sans-serif; background:#131316; color:#ececf1; min-height:100dvh; display:grid; place-items:center; padding:16px; }
  .card { width:100%; max-width:390px; background:#1e1e24; border:1px solid rgba(255,255,255,0.12); border-radius:14px; padding:22px; box-shadow:0 12px 36px rgba(0,0,0,0.45); }
  h1 { margin:0 0 8px 0; font-size:1.25rem; }
  p { margin:0 0 16px 0; color:#9a9aa6; font-size:0.9rem; line-height:1.45; }
  input { width:100%; box-sizing:border-box; padding:12px 14px; border-radius:10px; border:1px solid rgba(255,255,255,0.16); background:#131316; color:#ececf1; font-size:1rem; margin-bottom:12px; }
  button { width:100%; padding:12px 16px; border-radius:10px; border:0; background:#8ab4f8; color:#111; font-weight:600; font-size:0.98rem; cursor:pointer; }
  button:disabled { opacity:0.65; cursor:wait; }
  .err { color:#f87171; font-size:0.86rem; min-height:1.2em; margin-top:10px; }
</style>
</head>
<body>
  <div class="card">
    <h1>Baxx Remote Access</h1>
    <p>Enter the session passcode printed in your Baxx terminal to unlock your workbench on this device.</p>
    <form id="login-form">
      <input id="tok" type="password" autocomplete="current-password" placeholder="Session passcode" required autofocus>
      <button id="btn" type="submit">Unlock Baxx UI</button>
      <div id="err" class="err"></div>
    </form>
  </div>
<script>
document.getElementById("login-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const btn = document.getElementById("btn");
  const err = document.getElementById("err");
  const tok = document.getElementById("tok").value.trim();
  err.textContent = "";
  btn.disabled = true;
  try {
    const r = await fetch("/api/remote/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ token: tok })
    });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(d.error || "Invalid passcode");
    window.location.replace("/");
  } catch (ex) {
    err.textContent = ex.message || "Unlock failed";
    btn.disabled = false;
  }
});
</script>
</body>
</html>
"""



def _extract_baxx_reply(raw_stdout: str) -> str:
    """Extract clean assistant output from captured handle() stdout, stripping runtime noise."""
    raw = (raw_stdout or "").strip()
    if not raw:
        return ""
    for marker in ("\nBaxx:\n", "\nBaxx: "):
        idx = raw.rfind(marker)
        if idx != -1:
            return raw[idx + len(marker) :].strip()
    if raw.startswith("Baxx:\n"):
        return raw[6:].rstrip()
    if raw.startswith("Baxx: "):
        return raw[6:].strip()
    noise_prefixes = (
        "Thinking...",
        "Compute plan:",
        "Starting local LLM runtime...",
        "Local LLM ready in ",
    )
    kept = [
        ln for ln in raw.splitlines()
        if not any(ln.lstrip().startswith(p) for p in noise_prefixes)
    ]
    return "\n".join(kept).strip()


def _parse_multipart(content_type: str, body: bytes) -> tuple[dict[str, str], tuple[str, bytes] | None]:
    """Parse multipart/form-data without deprecated cgi module."""
    raw_msg = (
        f"Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n".encode("utf-8")
        + body
    )
    msg = BytesParser(policy=email_policy).parsebytes(raw_msg)
    if not msg.is_multipart():
        raise ValueError("Expected multipart/form-data payload.")

    fields: dict[str, str] = {}
    file_part: tuple[str, bytes] | None = None

    for part in msg.iter_parts():
        disp = part.get("Content-Disposition", "")
        if "form-data" not in disp:
            continue
        name = part.get_param("name", header="Content-Disposition")
        filename = part.get_filename()
        payload = part.get_payload(decode=True) or b""
        if filename:
            clean_name = Path(str(filename).replace("\\", "/")).name
            file_part = (clean_name, payload)
        elif name:
            fields[str(name)] = payload.decode("utf-8", errors="replace").strip()

    return fields, file_part
