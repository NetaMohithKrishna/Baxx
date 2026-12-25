#!/usr/bin/env python3
"""Single-command <2s health check for Baxx local runtime."""

from __future__ import annotations

import json
import socket
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _check_port(host: str, port: int, timeout: float = 0.3) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _git_head() -> str:
    try:
        p = subprocess.run(
            ["git", "-C", str(ROOT), "log", "-1", "--format=%h (%ad) %s", "--date=short"],
            capture_output=True,
            text=True,
            timeout=2.0,
            check=False,
        )
        return p.stdout.strip() if p.returncode == 0 else "unknown"
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def _check_hf_minilm_cache() -> bool:
    hub = Path.home() / ".cache" / "huggingface" / "hub"
    return any(hub.glob("models--sentence-transformers--all-MiniLM-L6-v2*")) if hub.is_dir() else False


def main() -> int:
    print("=== BAXX DOCTOR ===")
    print(f"Python       : {sys.version.split()[0]}")
    print(f"Git HEAD     : {_git_head()}")

    try:
        from core.setup_wizard import cloud_fallback_status
        st = cloud_fallback_status()
        print(f"Privacy      : {st.get('privacy_level')} (cloud_fallback={'allowed' if st.get('allowed') else 'blocked'})")
    except (ImportError, OSError, ValueError, RuntimeError) as exc:
        print(f"Privacy      : ERROR ({exc})")

    hf_ok = _check_hf_minilm_cache()
    print(f"MiniLM cache : {'OK' if hf_ok else 'MISSING (run SentenceTransformer download once)'}")

    port_up = _check_port("127.0.0.1", 8080)
    print(f"Port 8080    : {'LISTENING (llama-server up)' if port_up else 'FREE (stopped)'}")

    reports_file = ROOT / "data" / "reports.jsonl"
    open_reports = 0
    if reports_file.is_file():
        for line in reports_file.read_text(encoding="utf-8", errors="replace").splitlines():
            s = line.strip()
            if not s:
                continue
            try:
                rec = json.loads(s)
                if str(rec.get("status") or "open").lower() in ("open", "new", "pending"):
                    open_reports += 1
            except json.JSONDecodeError:
                continue
    print(f"Open reports : {open_reports}")

    mcp_file = ROOT / "data" / "mcp" / "servers.json"
    mcp_cnt = 0
    if mcp_file.is_file():
        try:
            data = json.loads(mcp_file.read_text(encoding="utf-8"))
            mcp_cnt = len(data if isinstance(data, list) else (data.get("servers") or {}))
        except (OSError, json.JSONDecodeError):
            mcp_cnt = 0
    print(f"MCP configs  : {mcp_cnt}")

    trace_idx = ROOT / "data" / "traces" / "trace_index.jsonl"
    anomalies = 0
    if trace_idx.is_file():
        clean_traces = "--clean-traces" in sys.argv[1:]
        kept_lines: list[str] = []
        removed = 0
        for line in trace_idx.read_text(encoding="utf-8", errors="replace").splitlines():
            s = line.strip()
            if not s:
                continue
            try:
                rec = json.loads(s)
                if float(rec.get("duration_ms") or 0.0) > 3_600_000.0:
                    anomalies += 1
                    if clean_traces:
                        removed += 1
                        continue
            except (json.JSONDecodeError, ValueError, TypeError):
                pass
            kept_lines.append(line)
        if clean_traces and removed:
            tmp = trace_idx.with_suffix(".jsonl.tmp")
            tmp.write_text("\n".join(kept_lines) + ("\n" if kept_lines else ""), encoding="utf-8")
            tmp.replace(trace_idx)
            print(f"Trace >1h    : cleaned {removed} stale entr{'y' if removed == 1 else 'ies'} (now 0)")
        else:
            print(f"Trace >1h    : {anomalies}")
    else:
        print("Trace >1h    : 0")

    try:
        from core.handler_registry import get_registry

        reg = get_registry()
        specs = reg.all_specs()
        collisions = reg.find_collisions()
        print(f"Handlers     : {len(specs)} enabled (collisions={len(collisions)})")
        for col in collisions[:5]:
            print(f"  [COLLISION] {col.kind}: {col.detail}")
    except (ImportError, ValueError, TypeError, RuntimeError) as exc:
        print(f"Handlers     : ERROR ({exc})")

    try:
        from core.plugins import inspect_plugins, plugins_enabled

        en = plugins_enabled()
        pstats = inspect_plugins()
        bad = [s for s in pstats if s.status != "verified"]
        print(
            f"Plugins      : {'enabled' if en else 'disabled'} "
            f"(found={len(pstats)}, unverified={len(bad)})"
        )
        for st in bad[:5]:
            print(f"  [PLUGIN:{st.status}] {st.filename}: {st.detail}")
    except (ImportError, OSError, ValueError, RuntimeError) as exc:
        print(f"Plugins      : ERROR ({exc})")
    print("===================")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
