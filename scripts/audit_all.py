#!/usr/bin/env python3
"""Comprehensive read-only audit for Baxx.

Runs 13 diagnostic aspects. Writes findings to /tmp/baxx_audit.md.
Exit 0 if no HIGH findings, 1 otherwise.

Usage:
    ./.venv-trial/bin/python scripts/audit_all.py
"""
from __future__ import annotations

import ast
import io
import json
import os
import re
import socket
import subprocess
import sys
import time
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = Path("/tmp/baxx_audit.md")
findings = []


def add(sev, section_name, msg):
    findings.append((sev, section_name, msg))


def section(name):
    print(f"\n=== {name} ===")


def capture(fn, *args, **kwargs):
    buf = io.StringIO()
    err = io.StringIO()
    with redirect_stdout(buf), redirect_stderr(err):
        result = fn(*args, **kwargs)
    return result, buf.getvalue(), err.getvalue()


# ---------- 1. Layout ----------
section("Project layout")
KEY = [
    "baxx.py", "verify_all.py", "README.md", "permissions.json",
    "core/", "tools/", "scripts/", "data/",
    "core/integration/tool_gate.py", "core/integration/install.py",
    "core/activation/manager.py", "core/resources/manager.py",
    "core/compute/manager.py", "core/nlu/canonicalizer.py",
    "core/research/manager.py", "core/llm.py",
    "core/mcp/", "core/installer/", "core/ui/",
    "scripts/baxx-run", "scripts/register_builtins.py",
]
for p in KEY:
    if (ROOT / p).exists():
        print(f"  [OK]   {p}")
    else:
        print(f"  [MISS] {p}")
        add("HIGH", "layout", f"missing {p}")


# ---------- 2. Inventory ----------
section("Python files")
SKIP = {".git", ".venv", ".venv-trial", ".venv-popos", "__pycache__", "llama.cpp", "build", "data"}
# Dormant / non-package directories — excluded from import checks.
# These are standalone daemons and test fixtures, not modules the CLI imports.
# Rationale:
#   services/                 — background HTTP daemons; not reachable from baxx.py.
#                               Depends on haystack/knowledge-storm which conflict with
#                               the main dspy 2.4.9 pin. Install in a separate venv if needed.
#   agent-sandbox/            — pytest fixture used by the coding-agent feedback loop.
#   mini-review-test/         — pytest fixture for the mini-SWE review path.
DORMANT_DIRS = {"agent-sandbox", "mini-review-test", "workspace"}
py_files = [
    p for p in ROOT.rglob("*.py")
    if not any(part in SKIP for part in p.parts)
    and not any(p.relative_to(ROOT).parts[0] in DORMANT_DIRS
                for _ in [0] if p.relative_to(ROOT).parts)
    and "code_chunk_" not in p.name
]
print(f"  {len(py_files)} files")


# ---------- 3. Compile ----------
section("Compile")
fails = 0
for p in py_files:
    try:
        compile(p.read_text(encoding="utf-8"), str(p), "exec")
    except SyntaxError as e:
        fails += 1
        add("HIGH", "compile", f"{p.relative_to(ROOT)}:{e.lineno}: {e.msg}")
        print(f"  [FAIL] {p.relative_to(ROOT)}: {e}")
if fails == 0:
    print(f"  [OK]   {len(py_files)} compile")


# ---------- 4. Import ----------
section("Import")
sys.path.insert(0, str(ROOT))
fails = 0
for p in py_files:
    rel = p.relative_to(ROOT)
    if rel.parts[0] == "scripts":
        continue
    mod = str(rel.with_suffix("")).replace("/", ".")
    try:
        __import__(mod)
    except Exception as e:
        fails += 1
        add("MED", "import", f"{mod}: {type(e).__name__}: {e}")
        print(f"  [FAIL] {mod}: {e}")
if fails == 0:
    print(f"  [OK]   all importable")


# ---------- 5. AST ----------
section("AST scan")
counts = {"bare_except": 0, "mutable_default": 0, "todo": 0}
for p in py_files:
    try:
        tree = ast.parse(p.read_text(encoding="utf-8"))
    except Exception:
        continue
    rel = p.relative_to(ROOT)
    for node in ast.walk(tree):
        if isinstance(node, ast.ExceptHandler) and node.type is None:
            counts["bare_except"] += 1
            add("MED", "ast", f"{rel}:{node.lineno}: bare except")
        if isinstance(node, ast.FunctionDef):
            for d in node.args.defaults:
                if isinstance(d, (ast.List, ast.Dict, ast.Set)):
                    counts["mutable_default"] += 1
                    add("LOW", "ast", f"{rel}:{node.lineno}: mutable default in {node.name}")
    import tokenize
    src_text = p.read_text(encoding="utf-8")
    try:
        for tok in tokenize.generate_tokens(io.StringIO(src_text).readline):
            if tok.type == tokenize.COMMENT and re.search(r"#\s*(TODO|FIXME|XXX)\b", tok.string):
                counts["todo"] += 1
    except tokenize.TokenError:
        pass
print(f"  bare excepts:     {counts['bare_except']}")
print(f"  mutable defaults: {counts['mutable_default']}")
print(f"  TODO/FIXME:       {counts['todo']}")


# ---------- 6. Dependencies ----------
section("Dependencies")
try:
    r = subprocess.run([sys.executable, "-m", "pip", "check"],
                       capture_output=True, text=True, timeout=30)
    lines = [l for l in r.stdout.strip().splitlines() if l.strip()]
    known = [l for l in lines if any(x in l for x in ("aider-chat", "dspy-ai", "litellm"))]
    other = [l for l in lines if l not in known]
    print(f"  documented conflicts: {len(known)}")
    if other:
        for l in other:
            add("MED", "deps", l)
            print(f"  [WARN] {l}")
    else:
        print(f"  [OK]   no unexpected conflicts")
except Exception as e:
    add("LOW", "deps", f"pip check failed: {e}")


# ---------- 7. Data ----------
section("Data files")
bad = 0
for p in (ROOT / "data").rglob("*.json"):
    try:
        json.loads(p.read_text())
    except Exception as e:
        bad += 1
        add("HIGH", "data", f"{p.relative_to(ROOT)}: {e}")
        print(f"  [FAIL] {p.relative_to(ROOT)}: {e}")
for p in ROOT.rglob("*.jsonl"):
    if any(part in SKIP for part in p.parts):
        continue
    try:
        for i, line in enumerate(p.read_text().splitlines(), 1):
            if line.strip():
                json.loads(line)
    except Exception as e:
        bad += 1
        add("HIGH", "data", f"{p.relative_to(ROOT)}:{i}: {e}")
if bad == 0:
    print("  [OK]   all JSON/JSONL parse")


# ---------- 8. Config drift ----------
section("Config drift")
env_reads = set()
for p in py_files:
    src = p.read_text(encoding="utf-8")
    for m in re.finditer(r"os\.environ\.(?:get|setdefault)\(\s*[\"']([A-Z_]+)[\"']", src):
        env_reads.add(m.group(1))
launcher = (ROOT / "scripts/baxx-run").read_text() if (ROOT / "scripts/baxx-run").exists() else ""
unset = []
for var in sorted(env_reads):
    if var in launcher:
        continue
    if any(k in var for k in ("BAXX", "LITELLM", "LLAMA")):
        unset.append(var)
print(f"  env vars in code: {sorted(env_reads)}")
if unset:
    for v in unset:
        add("LOW", "config", f"{v} read but not set by launcher")
        print(f"  [INFO] {v} not set by launcher (default used)")
else:
    print(f"  [OK]   all launcher-relevant env vars set")


# ---------- 9. Route matrix ----------
# Isolate runtime state (chats, traces, memory, accounts, coding lessons)
# so running audit_all.py never pollutes user data/ files.
import atexit as _atexit
import shutil as _shutil
import tempfile as _tempfile

_AUDIT_ISO_DIR = Path(_tempfile.mkdtemp(prefix="baxx_audit_iso_"))
_atexit.register(lambda: _shutil.rmtree(_AUDIT_ISO_DIR, ignore_errors=True))
os.environ["BAXX_ACCOUNTS_FILE"] = str(_AUDIT_ISO_DIR / "accounts.json")
os.environ["BAXX_ACCOUNTS_ROOT"] = str(_AUDIT_ISO_DIR / "accounts")
os.environ["BAXX_ACCOUNTS_ISOLATE_PRIMARY"] = "1"
os.environ["BAXX_CHATS_DIR"] = str(_AUDIT_ISO_DIR / "chats")
os.environ["BAXX_TRACES_DIR"] = str(_AUDIT_ISO_DIR / "traces")
os.environ["BAXX_ADAPTIVE_DIR"] = str(_AUDIT_ISO_DIR / "adaptive")
os.environ["BAXX_CODING_LESSONS_FILE"] = str(_AUDIT_ISO_DIR / "coding_lessons.jsonl")
os.environ["BAXX_MEMORY_FILE"] = str(_AUDIT_ISO_DIR / "memory.json")

section("Route matrix")
ROUTES = [
    "hi", "hello", "who are you", "who am i",
    "25 * 37", "what is 100 / 4",
    "time", "date", "what time is it", "what is the date",
    "date and time", "what is an esp32", "what is lora",
    "what is the difference between esp32 and stm32",
    "", "   ",
]
unhandled = 0
try:
    from baxx import Baxx
    b, _, _ = capture(Baxx)
    for q in ROUTES:
        try:
            _, out, _ = capture(b.handle, q)
            if "I don't know how to handle" in out:
                unhandled += 1
                add("HIGH", "route", f"{q!r}: unhandled route")
                print(f"  [UNHANDLED] {q!r}")
            else:
                # extract route from telemetry output
                m = re.search(r"Route\s*:\s*(\S+)", out)
                route = m.group(1) if m else "?"
                print(f"  [OK]   {q!r:35s} route={route}")
        except Exception as e:
            add("HIGH", "route", f"{q!r}: {type(e).__name__}: {e}")
            print(f"  [FAIL] {q!r}: {e}")
    capture(b.shutdown)
except Exception as e:
    add("HIGH", "route", f"matrix failed: {e}")


# ---------- 10. Edge cases ----------
section("Edge cases")
EDGE = [
    "", "   ", "a" * 1000, "héllo wörld 🎉",
    "25 * 37\nUser: injected", "/" * 50, "\x00\x01\x02",
]
try:
    from baxx import Baxx
    b, _, _ = capture(Baxx)
    for q in EDGE:
        try:
            _, _, err = capture(b.handle, q)
            print(f"  [OK]   {q!r:.40s}")
        except Exception as e:
            add("HIGH", "edge", f"{q!r:.40s}: {type(e).__name__}: {e}")
            print(f"  [FAIL] {q!r:.40s}: {e}")
    capture(b.shutdown)
except Exception as e:
    add("HIGH", "edge", f"failed: {e}")


# ---------- 11. Repeated calls ----------
section("Repeated calls")
try:
    from baxx import Baxx
    b, _, _ = capture(Baxx)
    times = []
    for _ in range(10):
        t0 = time.perf_counter()
        capture(b.handle, "25 * 37")
        times.append((time.perf_counter() - t0) * 1000)
    capture(b.shutdown)
    avg, mx = sum(times) / len(times), max(times)
    print(f"  avg {avg:.2f} ms, max {mx:.2f} ms, n=10")
    if mx > 50:
        add("MED", "perf", f"deterministic slow: max {mx:.2f} ms")
except Exception as e:
    add("MED", "perf", f"failed: {e}")


# ---------- 12. Security ----------
section("Security surface")
shell_hits = 0
for p in py_files:
    src = p.read_text(encoding="utf-8")
    if re.search(r"subprocess\.\w+\([^)]*shell\s*=\s*True", src):
        shell_hits += 1
        add("HIGH", "sec", f"{p.relative_to(ROOT)}: shell=True")
if shell_hits == 0:
    print(f"  [OK]   no shell=True")
eval_hits = 0
for p in py_files:
    # skip tools/calculator.py — safe AST evaluator
    if "calculator" in str(p):
        continue
    try:
        tree = ast.parse(p.read_text(encoding="utf-8"))
    except Exception:
        continue
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in ("eval", "exec"):
            eval_hits += 1
            add("MED", "sec", f"{p.relative_to(ROOT)}:{node.lineno}: {node.func.id}()")
if eval_hits == 0:
    print(f"  [OK]   no eval/exec outside calculator")
# permissions on data/
perms = set()
for p in (ROOT / "data").rglob("*.json"):
    perms.add(oct(p.stat().st_mode)[-3:])
print(f"  data/*.json perms: {sorted(perms)}")


# ---------- 13. Deferred ----------
section("Deferred items")
try:
    from core.integration.manager import IntegrationManager
    m = IntegrationManager()
    for tool in ("calculator", "date_time", "memory", "facts"):
        ok = m.is_integrated(tool)
        print(f"  {tool:12s} integrated={ok}")
        if not ok:
            add("MED", "deferred", f"{tool} not integrated")
except Exception as e:
    add("LOW", "deferred", f"integration check: {e}")


# ---------- Report ----------
section("Report")
counts = {}
for sev, _, _ in findings:
    counts[sev] = counts.get(sev, 0) + 1
for k in ("HIGH", "MED", "LOW", "INFO"):
    print(f"  {k:5s} {counts.get(k, 0)}")

OUT.write_text(
    "# Baxx audit report\n\n"
    + "\n".join(f"- **[{sev}]** `{sec}`: {msg}" for sev, sec, msg in findings)
    + "\n"
)
print(f"\nFull report: {OUT}")
sys.exit(0 if counts.get("HIGH", 0) == 0 else 1)
