"""Cloudflare Quick Tunnel launcher helpers for remote Baxx UI access."""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import threading
import time
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

logger = logging.getLogger(__name__)

_TRYCLOUDFLARE_RE = re.compile(r"https://(?!api\.|www\.|update\.)[A-Za-z0-9]+(?:-[A-Za-z0-9]+)+\.trycloudflare\.com\b")


def find_cloudflared_binary() -> str | None:
    """Locate `cloudflared` in PATH or project `models/bin` for outbound HTTPS tunnels."""
    found = shutil.which("cloudflared")
    if found:
        return found
    base_dir = Path(__file__).resolve().parent.parent.parent
    exe = "cloudflared.exe" if os.name == "nt" else "cloudflared"
    for cand in (
        base_dir / "models" / "bin" / exe,
        Path.home() / ".local" / "bin" / exe,
    ):
        try:
            if cand.is_file() and os.access(cand, os.X_OK):
                return str(cand)
        except OSError:
            continue
    return None


def _wait_tunnel_dns_ready(tunnel_url: str, *, timeout: float = 12.0) -> bool:
    """Poll Cloudflare/Google DoH without touching the OS resolver cache until tunnel DNS resolves."""
    host = urlparse(tunnel_url).hostname or ""
    if not host:
        return False
    deadline = time.monotonic() + max(1.0, float(timeout))
    urls = (
        f"https://cloudflare-dns.com/dns-query?name={host}&type=A",
        f"https://dns.google/resolve?name={host}&type=A",
    )
    while time.monotonic() < deadline:
        for doh_url in urls:
            try:
                req = urllib.request.Request(doh_url, headers={"Accept": "application/dns-json"})
                with urllib.request.urlopen(req, timeout=3.0) as resp:
                    data = json.loads(resp.read().decode("utf-8", errors="replace"))
                if int(data.get("Status", -1)) == 0 and data.get("Answer"):
                    return True
            except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError):
                continue
        time.sleep(1.5)
    return False


def _launch_cloudflared_once(
    bin_path: str,
    port: int,
    *,
    protocol: str | None = None,
    wait_seconds: float = 12.0,
) -> tuple[subprocess.Popen | None, str | None, bool, str | None]:
    cmd = [bin_path, "tunnel", "--url", f"http://127.0.0.1:{int(port)}", "--no-autoupdate"]
    if protocol:
        cmd.extend(["--protocol", protocol])

    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
    )
    found_url: list[str] = []
    registered = [False]
    tail_lines: list[str] = []
    done_ev = threading.Event()

    def _reader() -> None:
        if proc.stdout is None:
            return
        try:
            for line in proc.stdout:
                s = line.strip()
                if s:
                    tail_lines.append(s)
                    if len(tail_lines) > 10:
                        del tail_lines[0]
                m = _TRYCLOUDFLARE_RE.search(line)
                if m and not found_url:
                    found_url.append(m.group(0))
                if "Registered tunnel connection" in line:
                    registered[0] = True
                    if found_url:
                        done_ev.set()
        except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError) as exc:
            logger.debug("Fallback skipped in core/ui/server.py: %s", exc)
        finally:
            if proc.poll() is not None:
                done_ev.set()

    threading.Thread(target=_reader, daemon=True).start()
    done_ev.wait(timeout=max(1.0, float(wait_seconds)))
    if proc.poll() is not None and (not found_url or not registered[0]):
        detail = tail_lines[-1] if tail_lines else f"rc={proc.returncode}"
        return None, None, False, f"cloudflared exited early ({detail})"
    if not found_url:
        try:
            proc.terminate()
        except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError) as exc:
            logger.debug("Fallback skipped in core/ui/server.py: %s", exc)
        return None, None, False, "tunnel URL not emitted within wait window"
    if not registered[0]:
        return proc, found_url[0], False, "edge connection still registering"
    return proc, found_url[0], True, None


def start_quick_tunnel(
    port: int,
    wait_seconds: float = 15.0,
) -> tuple[subprocess.Popen | None, str | None, str | None]:
    """Start an outbound-only Cloudflare Quick Tunnel with HTTP/2 fallback and DoH DNS wait."""
    import sys as _sys

    _srv = _sys.modules.get("core.ui.server")
    _find_cf = getattr(_srv, "find_cloudflared_binary", find_cloudflared_binary)
    _launch_cf = getattr(_srv, "_launch_cloudflared_once", _launch_cloudflared_once)
    _wait_dns = getattr(_srv, "_wait_tunnel_dns_ready", _wait_tunnel_dns_ready)

    bin_path = _find_cf()
    if not bin_path:
        return None, None, "cloudflared binary not found"

    per_try_wait = max(8.0, min(float(wait_seconds), 16.0))
    proc, url, registered, err = _launch_cf(
        bin_path, port, protocol=None, wait_seconds=per_try_wait,
    )
    if not url or not registered:
        # Retry with TCP/443 HTTP/2 when campus/mobile NAT blocks UDP QUIC (port 7844)
        if proc is not None:
            try:
                proc.terminate()
                proc.wait(timeout=2)
            except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError) as exc:
                logger.debug("Fallback skipped in core/ui/server.py: %s", exc)
        proc2, url2, reg2, err2 = _launch_cf(
            bin_path, port, protocol="http2", wait_seconds=per_try_wait,
        )
        if url2 and (reg2 or not url):
            proc, url, registered, err = proc2, url2, reg2, err2
        elif proc2 is not None and not url:
            try:
                proc2.terminate()
            except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError) as exc:
                logger.debug("Fallback skipped in core/ui/server.py: %s", exc)

    if not url:
        return None, None, err or "tunnel startup failed"

    dns_ready = _wait_dns(url, timeout=12.0) if registered else False
    if not registered:
        return proc, url, err or "tunnel edge registration still pending"
    if not dns_ready:
        return proc, url, "trycloudflare.com DNS still propagating (wait ~15-30s before opening on phone)"
    return proc, url, None
