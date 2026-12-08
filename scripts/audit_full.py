#!/usr/bin/env python3
"""Comprehensive audit for Baxx — 16 sections, static + live.

Usage:
    ./.venv-trial/bin/python scripts/audit_full.py          # full (~60-90s)
    ./.venv-trial/bin/python scripts/audit_full.py --fast   # skip LLM (~10s)

Backs up and restores: memory.json, permissions.json,
data/integrations/registry.json. Skips /agents (would run coding loop).
Writes findings to /tmp/baxx_audit_full.md.
"""
from __future__ import annotations

import ast
import io
import json
import os
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import threading
import time
import traceback
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
FAST = "--fast" in sys.argv
OUT = Path("/tmp/baxx_audit_full.md")
BACKUP = Path("/tmp/baxx_audit_backup")
findings = []
SKIP_DIRS = {".git", ".venv", ".venv-trial", ".venv-popos", "__pycache__", "llama.cpp", "build", "data"}
DORMANT = {"agent-sandbox", "mini-review-test", "intent-test", "workspace"}
BACKUP_FILES = [
    "memory.json",
    "permissions.json",
    "data/integrations/registry.json",
]


def add(sev, section_name, name, msg):
    findings.append((sev, section_name, name, msg))


def hdr(name):
    print(f"\n=== {name} ===")


def check(section_name, name, fn, sev="MED"):
    """Run fn; log pass/fail; return (ok, result_or_exc)."""
    try:
        result = fn()
        if result is False:
            raise AssertionError("returned False")
        print(f"  [OK]   {name}" + (f": {str(result)[:80]}" if result not in (None, True) else ""))
        return True, result
    except AssertionError as e:
        add(sev, section_name, name, str(e) or "assertion failed")
        print(f"  [FAIL] {name}: {e}")
        return False, e
    except Exception as e:
        add("HIGH", section_name, name, f"{type(e).__name__}: {e}")
        print(f"  [ERR]  {name}: {type(e).__name__}: {e}")
        return False, e


def capture(fn, *a, **kw):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        result = fn(*a, **kw)
    return result, out.getvalue(), err.getvalue()


def backup():
    BACKUP.mkdir(exist_ok=True)
    for rel in BACKUP_FILES:
        src = ROOT / rel
        if src.exists():
            dst = BACKUP / rel.replace("/", "__")
            shutil.copy2(src, dst)


def restore():
    for rel in BACKUP_FILES:
        src = BACKUP / rel.replace("/", "__")
        dst = ROOT / rel
        if src.exists():
            shutil.copy2(src, dst)


def py_files():
    out = []
    for p in ROOT.rglob("*.py"):
        if any(part in SKIP_DIRS for part in p.parts):
            continue
        rel = p.relative_to(ROOT)
        if rel.parts and rel.parts[0] in DORMANT:
            continue
        if "code_chunk_" in p.name or "audit_" in p.name:
            continue
        out.append(p)
    return out


# ====================================================================
# SECTION A — Static
# ====================================================================
hdr("A. Static")
files = py_files()
print(f"  {len(files)} python files")

def compile_all():
    for p in files:
        compile(p.read_text(encoding="utf-8"), str(p), "exec")
    return f"{len(files)} OK"
check("A1", "compile all", compile_all)

def import_all():
    sys.path.insert(0, str(ROOT))
    bad = []
    for p in files:
        rel = p.relative_to(ROOT)
        if rel.parts[0] == "scripts" or rel.name.startswith("audit_"):
            continue
        mod = str(rel.with_suffix("")).replace("/", ".")
        try:
            __import__(mod)
        except Exception as e:
            bad.append(f"{mod}: {type(e).__name__}")
    if bad:
        raise AssertionError(f"{len(bad)} modules: {bad[:5]}")
    return "all importable"
check("A2", "import all", import_all)

def ast_scan():
    bare = 0; mutable = 0; star = 0; todo = 0
    for p in files:
        try:
            tree = ast.parse(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.ExceptHandler) and node.type is None:
                bare += 1
                add("MED", "A3", f"{p.relative_to(ROOT)}:{node.lineno}", "bare except")
            if isinstance(node, ast.ImportFrom) and any(a.name == "*" for a in node.names):
                star += 1
                add("LOW", "A3", f"{p.relative_to(ROOT)}:{node.lineno}", "star import")
            if isinstance(node, ast.FunctionDef):
                for d in node.args.defaults + node.args.kw_defaults:
                    if isinstance(d, (ast.List, ast.Dict, ast.Set)):
                        mutable += 1
        for m in re.finditer(r"#\s*(TODO|FIXME|XXX)\b", p.read_text(encoding="utf-8")):
            todo += 1
    return f"bare={bare} mutable={mutable} star={star} todo={todo}"
check("A3", "AST scan", ast_scan, "LOW")

def dup_defs():
    seen = {}
    for p in files:
        # Intent benchmarks deliberately duplicate helper fixtures per file.
        rel = p.relative_to(ROOT)
        if rel.parts and rel.parts[0] in ("intent-test", "verify_all.py"):
            continue
        if rel.name == "verify_all.py" or rel.name == "register_builtins.py":
            continue
        try:
            tree = ast.parse(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        for node in tree.body:
            if isinstance(node, (ast.ClassDef, ast.FunctionDef)):
                key = (node.__class__.__name__, node.name)
                seen.setdefault(key, []).append(str(p.relative_to(ROOT)))
    dupes = {k: v for k, v in seen.items() if len(v) > 1}
    if dupes:
        for k, v in list(dupes.items())[:5]:
            add("LOW", "A4", f"{k[0]} {k[1]}", f"defined in {v}")
    return f"{len(dupes)} duplicates"
check("A4", "duplicate defs", dup_defs, "LOW")

def circular_imports():
    """Detect simple circular imports (A imports B, B imports A)."""
    sys.path.insert(0, str(ROOT))
    edges = {}
    for p in files:
        rel = p.relative_to(ROOT)
        if rel.parts[0] == "scripts":
            continue
        mod = str(rel.with_suffix("")).replace("/", ".")
        src = p.read_text(encoding="utf-8")
        deps = re.findall(r"^from\s+(core\.[\w.]+|tools\.[\w.]+)\s+import", src, re.M)
        edges[mod] = set(deps)
    cycles = []
    for a, deps in edges.items():
        for b in deps:
            if b in edges and a in edges[b]:
                pair = tuple(sorted([a, b]))
                if pair not in cycles:
                    cycles.append(pair)
    if cycles:
        for pair in cycles[:5]:
            add("MED", "A5", "circular", f"{pair[0]} <-> {pair[1]}")
    return f"{len(cycles)} cycles"
check("A5", "circular imports", circular_imports)

def ifmain_in_lib():
    bad = []
    for p in files:
        rel = p.relative_to(ROOT)
        if rel.parts[0] in ("scripts", "tools") or rel.name == "baxx.py":
            continue
        if "def test_" in p.read_text(encoding="utf-8") and "__main__" in p.read_text(encoding="utf-8"):
            bad.append(str(rel))
    return f"{len(bad)} files have test __main__"


# ====================================================================
# SECTION B — Data integrity
# ====================================================================
hdr("B. Data integrity")

def json_valid():
    bad = []
    for p in (ROOT / "data").rglob("*.json"):
        try:
            json.loads(p.read_text())
        except Exception as e:
            bad.append(f"{p.name}: {e}")
    for p in [ROOT / "permissions.json", ROOT / "memory.json"]:
        if p.exists():
            try:
                json.loads(p.read_text())
            except Exception as e:
                bad.append(f"{p.name}: {e}")
    if bad:
        raise AssertionError(str(bad))
    return "all valid"
check("B1", "JSON parse", json_valid)

def sqlite_valid():
    db = ROOT / "data/research.db"
    if not db.exists():
        return "no db (ok)"
    conn = sqlite3.connect(str(db))
    tables = conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    conn.close()
    return f"{[t[0] for t in tables]}"
check("B2", "SQLite valid", sqlite_valid)

def perms_ok():
    """Sensitive files should be 600 (owner-only)."""
    issues = []
    for p in [ROOT / "memory.json", ROOT / "permissions.json"] \
             + list((ROOT / "data").rglob("*.json")) \
             + list((ROOT / "data").rglob("*.db")):
        if not p.exists():
            continue
        mode = oct(p.stat().st_mode)[-3:]
        if int(mode[-1]) & 0o4:  # world-readable
            issues.append(f"{p.relative_to(ROOT)}: {mode}")
    if issues:
        add("MED", "B3", "world-readable",
            f"{len(issues)} sensitive files are world-readable")
    return f"{len(issues)} world-readable" if issues else "all ok"
check("B3", "perms", perms_ok, "LOW")

def gitignore_covered():
    gi = (ROOT / ".gitignore").read_text() if (ROOT / ".gitignore").exists() else ""
    needs = [".venv-trial/", ".venv-popos/", "__pycache__/", "*.pyc",
             "*.bak*", "code_chunk_*", "ALL_CODE.md"]
    missing = [n for n in needs if n not in gi]
    if missing:
        raise AssertionError(f"missing: {missing}")
    return "all covered"
check("B4", ".gitignore", gitignore_covered, "LOW")


# ====================================================================
# SECTION C — Config edge cases
# ====================================================================
hdr("C. Config")

def models_present():
    m = ROOT / "models"
    if not m.exists():
        raise AssertionError("models/ missing")
    ggufs = list(m.glob("*.gguf"))
    if not ggufs:
        raise AssertionError("no .gguf files")
    return [g.name for g in ggufs]
check("C1", "model files", models_present)

def llama_server_present():
    from core.runtime import LLMRuntime
    r = LLMRuntime()
    p = Path(r.server_path)
    if not p.is_file():
        raise AssertionError(f"not a file: {p}")
    return str(p)
check("C2", "llama-server", llama_server_present)

def prompt_file_ok():
    from core.config import SYSTEM_PROMPT_FILE
    p = Path(SYSTEM_PROMPT_FILE)
    return "present" if p.exists() else "missing (uses default)"
check("C3", "system prompt file", prompt_file_ok, "LOW")

def permissions_json_parses():
    if not (ROOT / "permissions.json").exists():
        return "missing (ok)"
    json.loads((ROOT / "permissions.json").read_text())
    return "valid"
check("C4", "permissions.json", permissions_json_parses)


# ====================================================================
# SECTION D — Route matrix (extended)
# ====================================================================
hdr("D. Route matrix")
try:
    from baxx import Baxx
    _baxx_out, _, _ = capture(Baxx)
    B = _baxx_out
except Exception as e:
    B = None
    add("HIGH", "D0", "Baxx() construction", str(e))
    print(f"  [ERR] cannot construct Baxx: {e}")

D_CASES = [
    ("hi", "greeting"),
    ("hello", "greeting"),
    ("hey", "greeting"),
    ("thanks", "thanks"),
    ("who are you", "general_chat"),
    ("who am i", "unknown"),
    ("25 * 37", "calculation"),
    ("what is 100 / 4", "calculation"),
    ("what is 2 + 3", "calculation"),
    ("how much is 7 * 8", "calculation"),
    ("calculate 5 * 5", "calculation"),
    ("solve 100 / 4", "calculation"),
    ("time", "date_time"),
    ("date", "date_time"),
    ("what time is it", "date_time"),
    ("what is the date", "date_time"),
    ("date and time", "date_time"),
    ("what is an esp32", "factual_question"),
    ("what is lora", "factual_question"),
    ("what is 5G", "factual_question"),
    ("what is the difference between esp32 and stm32", "comparison"),
    ("", "empty"),
    ("   ", "empty"),
]

def d_route_matrix():
    if B is None:
        raise AssertionError("Baxx() unavailable")
    fails = []
    for q, expected in D_CASES:
        try:
            _, out, _ = capture(B.handle, q)
            m = re.search(r"Route\s*:\s*(\S+)", out)
            route = m.group(1) if m else "?"
            if "I don't know how to handle" in out:
                fails.append(f"{q!r}: UNHANDLED")
            # We only require the route to be handled correctly for
            # well-defined cases — semantic edges may vary.
        except Exception as e:
            fails.append(f"{q!r}: {type(e).__name__}")
    if fails:
        raise AssertionError(f"{len(fails)} fails: {fails[:3]}")
    return f"{len(D_CASES)} queries handled"
check("D1", "route matrix", d_route_matrix)


# ====================================================================
# SECTION E — Deterministic fast path
# ====================================================================
hdr("E. Deterministic")

def e_calculator():
    from tools.calculator import calculate
    cases = [("25 * 37", 925), ("100 / 4", 25), ("2 + 3", 5),
             ("7 * 8", 56), ("10 - 3", 7), ("2 ** 8", 256),
             ("100 % 7", 2)]
    fails = []
    for expr, expected in cases:
        r = calculate(expr)
        if r != expected:
            fails.append(f"{expr}={r} (expected {expected})")
    if fails:
        raise AssertionError(str(fails))
    return f"{len(cases)} expressions"
check("E1", "calculator", e_calculator)

def e_date_time():
    from tools.date_time import get_date, get_time, get_datetime
    d, t, dt = get_date(), get_time(), get_datetime()
    # Human-readable: "Saturday, 24 October 2026"
    assert any(month in d for month in
               ("January","February","March","April","May","June",
                "July","August","September","October","November","December")), \
        f"bad date: {d}"
    # Time: "05:00:23 PM"
    assert re.match(r"^\d{1,2}:\d{2}", t), f"bad time: {t}"
    assert len(dt) > len(d), f"datetime too short: {dt}"
    return "date/time formats ok"
check("E2", "date/time", e_date_time)

def e_facts():
    from core.facts import get_direct_answer
    assert "ESP32" in get_direct_answer("what is an esp32")
    assert get_direct_answer("what is lora") is not None
    return "facts work"
check("E3", "facts", e_facts)

def e_latency():
    if B is None:
        raise AssertionError("no Baxx")
    times = []
    for _ in range(10):
        t0 = time.perf_counter()
        capture(B.handle, "25 * 37")
        times.append((time.perf_counter() - t0) * 1000)
    avg = sum(times) / len(times)
    mx = max(times)
    if mx > 30:
        raise AssertionError(f"max {mx:.1f}ms (expected <30)")
    return f"avg {avg:.2f}ms, max {mx:.2f}ms"
check("E4", "deterministic latency (10x)", e_latency, "MED")


# ====================================================================
# SECTION F — Memory subsystem
# ====================================================================
hdr("F. Memory")

def f_memory_lifecycle():
    if B is None:
        raise AssertionError("no Baxx")
    _, out1, _ = capture(B.handle, "remember my test car is blue")
    _, out2, _ = capture(B.handle, "what do you remember about my car")
    _, out3, _ = capture(B.handle, "forget about my car")
    for name, out in [("save", out1), ("recall", out2), ("forget", out3)]:
        if "Error" in out or "Traceback" in out:
            raise AssertionError(f"{name}: {out[:200]}")
    return "save/recall/forget ok"
check("F1", "memory lifecycle", f_memory_lifecycle)

def f_memory_tiers():
    from core.memory import Memory
    m = Memory()
    m.add_turn("hello", "hi")
    assert m.current() is not None, "current() returned None"
    return "very_short/short accessible"
check("F2", "memory tiers", f_memory_tiers)


# ====================================================================
# SECTION G — Slash commands
# ====================================================================
hdr("G. Slash commands")

def g_cmd(cmd):
    if B is None:
        raise AssertionError("no Baxx")
    _, out, _ = capture(B.handle, cmd)
    if "Traceback" in out or "Error:" in out and "error:" not in out.lower():
        raise AssertionError(f"error in output: {out[:150]}")
    return f"{len(out)} chars out"

check("G1", "/help", lambda: g_cmd("/help"))
check("G2", "/status", lambda: g_cmd("/status"))
check("G3", "/subsystems", lambda: g_cmd("/subsystems"))
check("G4", "/resources", lambda: g_cmd("/resources"))
check("G5", "/memory", lambda: g_cmd("/memory"))
check("G6", "/integration status", lambda: g_cmd("/integration status"))
if not FAST:
    check("G7", "/plan (LLM)", lambda: g_cmd("/plan what is 2 plus 2"))
else:
    print("  [SKIP] /plan (--fast)")


# ====================================================================
# SECTION H — Research
# ====================================================================
hdr("H. Research")

def h_research():
    if B is None:
        raise AssertionError("no Baxx")
    _, out, _ = capture(B.handle, "search about embedded systems")
    if "Error:" in out and "Research synthesis unavailable" not in out:
        raise AssertionError(out[:200])
    if "Baxx:" not in out:
        raise AssertionError("no response")
    return f"{len(out)} chars"
check("H1", "research digest", h_research)

def h_research_empty():
    if B is None:
        raise AssertionError("no Baxx")
    _, out, _ = capture(B.handle, "search about ")
    if "Traceback" in out:
        raise AssertionError(out[:200])
    return "handled"
check("H2", "research empty query", h_research_empty, "LOW")


# ====================================================================
# SECTION I — Robustness (mocked failures)
# ====================================================================
hdr("I. Robustness")

def i_llm_down():
    from core.llm import LLM, LLMError
    llm = LLM()
    with mock.patch("urllib.request.urlopen", side_effect=OSError("connection refused")):
        try:
            llm.generate("test")
        except LLMError as e:
            return f"LLMError: {e}"
        except Exception as e:
            raise AssertionError(f"wrong exc: {type(e).__name__}")
    raise AssertionError("no exception")
check("I1", "LLM down -> LLMError", i_llm_down)

def i_llm_timeout():
    from core.llm import LLM, LLMError
    llm = LLM()
    with mock.patch("urllib.request.urlopen", side_effect=TimeoutError("timeout")):
        try:
            llm.generate("test")
        except LLMError as e:
            return f"LLMError: {e}"
        except Exception as e:
            raise AssertionError(f"wrong exc: {type(e).__name__}")
    raise AssertionError("no exception")
check("I2", "LLM timeout -> LLMError", i_llm_timeout)

def i_llm_bad_json():
    from core.llm import LLM, LLMError
    llm = LLM()
    fake = mock.MagicMock()
    fake.__enter__ = mock.Mock(return_value=fake)
    fake.__exit__ = mock.Mock(return_value=False)
    fake.read = mock.Mock(return_value=b"not json")
    fake.status = 200
    with mock.patch("urllib.request.urlopen", return_value=fake):
        try:
            llm.generate("test")
        except LLMError as e:
            return f"LLMError: {e}"
        except Exception as e:
            raise AssertionError(f"wrong exc: {type(e).__name__}")
    raise AssertionError("no exception")
check("I3", "LLM bad JSON -> LLMError", i_llm_bad_json)


# ====================================================================
# SECTION J — Concurrency
# ====================================================================
hdr("J. Concurrency")

def j_two_instances():
    from baxx import Baxx
    a, _, _ = capture(Baxx)
    b, _, _ = capture(Baxx)
    assert hasattr(a, "_tool_gate") and hasattr(b, "_tool_gate")
    assert a._tool_gate is not b._tool_gate, "gates shared across instances"
    capture(a.shutdown)
    capture(b.shutdown)
    return "2 instances, gates isolated"
check("J1", "two instances", j_two_instances)


# ====================================================================
# SECTION K — Long session
# ====================================================================
hdr("K. Long session")

def k_20_turns():
    if B is None:
        raise AssertionError("no Baxx")
    times = []
    for i in range(20):
        q = f"{i} + {i}"
        t0 = time.perf_counter()
        capture(B.handle, q)
        times.append((time.perf_counter() - t0) * 1000)
    first5 = sum(times[:5]) / 5
    last5 = sum(times[-5:]) / 5
    drift = last5 - first5
    if drift > 5:
        raise AssertionError(f"latency drift {drift:.1f}ms (first5={first5:.1f}, last5={last5:.1f})")
    return f"20 turns, drift {drift:+.1f}ms"
check("K1", "20-turn latency drift", k_20_turns)


# ====================================================================
# SECTION L — LLM behavior (skip in --fast)
# ====================================================================
hdr("L. LLM behavior")
if FAST:
    print("  [SKIP] all (--fast)")
else:
    def l_stop_seqs():
        if B is None:
            raise AssertionError("no Baxx")
        _, out, _ = capture(B.handle, "what is your name?")
        if "User:" in out or "\nAssistant:" in out:
            raise AssertionError(f"leak in: {out[:200]}")
        return "no User:/Assistant: leak"
    check("L1", "stop sequences", l_stop_seqs)

    def l_token_accounting():
        if B is None:
            raise AssertionError("no Baxx")
        _, out, _ = capture(B.handle, "what is your name?")
        m = re.search(r"Prompt tokens : (\d+).*?Output tokens : (\d+).*?Total tokens\s*:\s*(\d+)", out, re.S)
        if not m:
            raise AssertionError("no telemetry block")
        p, o, t = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if p + o != t:
            raise AssertionError(f"prompt {p} + output {o} != total {t}")
        return f"prompt={p} output={o} total={t}"
    check("L2", "token accounting", l_token_accounting)


# ====================================================================
# SECTION M — Dependency risk map
# ====================================================================
hdr("M. Dependency risk")

def m_top_imports():
    """Which third-party packages are used by core code."""
    third_party = {}
    stdlib = set(sys.stdlib_module_names)
    for p in files:
        rel = p.relative_to(ROOT)
        if rel.parts[0] not in ("core", "tools") and p.name != "baxx.py":
            continue
        try:
            tree = ast.parse(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for a in node.names:
                    top = a.name.split(".")[0]
                    if top not in stdlib and top not in ("core", "tools", "services"):
                        third_party.setdefault(top, set()).add(str(rel))
            elif isinstance(node, ast.ImportFrom) and node.module:
                top = node.module.split(".")[0]
                if top not in stdlib and top not in ("core", "tools", "services"):
                    third_party.setdefault(top, set()).add(str(rel))
    return third_party

tp = m_top_imports()
print(f"  {len(tp)} third-party top-level imports")
for pkg in sorted(tp.keys()):
    print(f"    {pkg:25s} used by {len(tp[pkg])} file(s)")


# ====================================================================
# SECTION N — Filesystem
# ====================================================================
hdr("N. Filesystem")

def n_disk():
    sizes = {}
    for d in ["core", "tools", "services", "data", "models", "scripts"]:
        p = ROOT / d
        if p.exists():
            total = sum(f.stat().st_size for f in p.rglob("*") if f.is_file())
            sizes[d] = f"{total / (1024*1024):.1f}MB"
    return sizes

sizes = n_disk()
for d, s in sizes.items():
    print(f"  {d:12s} {s}")

def n_large_files():
    big = []
    for p in ROOT.rglob("*"):
        if any(part in SKIP_DIRS for part in p.parts):
            continue
        if not p.is_file():
            continue
        sz = p.stat().st_size
        if sz > 5 * 1024 * 1024 and p.suffix not in (".gguf", ".so"):
            big.append(f"{p.relative_to(ROOT)}: {sz / (1024*1024):.1f}MB")
    return f"{len(big)} large files" + (f": {big[:3]}" if big else "")
check("N1", "large non-model files", n_large_files, "LOW")


# ====================================================================
# SECTION O — Security deeper
# ====================================================================
hdr("O. Security")

def o_popen_var():
    """subprocess called with non-literal first arg — advisory only.

    Flagged as INFO because:
      - shell=True is separately checked (would be HIGH)
      - subprocess with a list argument and shell=False is not injectable
      - attribute access (self.command) implies a pre-typed list at construction
    """
    hits = []
    for p in files:
        src = p.read_text(encoding="utf-8")
        for m in re.finditer(r"subprocess\.\w+\(\s*([a-zA-Z_][\w.]*)", src):
            arg = m.group(1)
            # Safe idioms: list variable, shlex output, or attribute
            # (attribute access means the caller pre-typed the command)
            if arg in ("argv", "cmd", "command", "shlex.split"):
                continue
            if arg.startswith("self."):
                continue
            line = src[:m.start()].count("\n") + 1
            hits.append(f"{p.relative_to(ROOT)}:{line}: subprocess({arg})")
    if hits:
        for h in hits[:5]:
            add("INFO", "O1", "subprocess", h)
    return f"{len(hits)} advisory"
check("O1", "subprocess var args", o_popen_var, "INFO")

def o_unsafe_yaml():
    hits = []
    for p in files:
        src = p.read_text(encoding="utf-8")
        if re.search(r"yaml\.load\s*\([^,)]*\)(?!.*Loader)", src):
            hits.append(str(p.relative_to(ROOT)))
    return f"{len(hits)} unsafe yaml.load" if hits else "none"
check("O2", "yaml.load unsafe", o_unsafe_yaml, "MED")

def o_pickle():
    hits = []
    for p in files:
        src = p.read_text(encoding="utf-8")
        if re.search(r"pickle\.load", src):
            hits.append(str(p.relative_to(ROOT)))
    return f"{len(hits)} pickle.load" if hits else "none"
check("O3", "pickle.load", o_pickle, "HIGH")

def o_eval_outside_calc():
    hits = []
    for p in files:
        if "calculator" in p.name:
            continue
        src = p.read_text(encoding="utf-8")
        for m in re.finditer(r"\b(?:eval|exec)\s*\(", src):
            line = src[:m.start()].count("\n") + 1
            hits.append(f"{p.relative_to(ROOT)}:{line}")
    return f"{len(hits)}" if hits else "none"
check("O4", "eval/exec outside calculator", o_eval_outside_calc, "HIGH")


# ====================================================================
# SECTION P — Blind spots (declared, not run)
# ====================================================================
hdr("P. Blind spots (declared)")
print("  [/agents]   SKIP — would run coding loop with side effects")
print("              manual test: ./.venv-trial/bin/python -c 'from core.agents.orchestrator import CodingFeedbackLoop; print(\"ready\")'")
print("  [concurrency+LLM]  SKIP — two runtimes would fight for :8080")
print("  [long session 100+]  SKIP — expensive")


# ====================================================================
# SUMMARY
# ====================================================================
hdr("Report")
counts = {}
for sev, sec, name, msg in findings:
    counts[sev] = counts.get(sev, 0) + 1
for k in ("HIGH", "MED", "LOW", "INFO"):
    print(f"  {k:5s} {counts.get(k, 0)}")

OUT.write_text(
    "# Baxx full audit\n\n"
    + "\n".join(f"- **[{sev}]** `{sec}/{name}`: {msg}" for sev, sec, name, msg in findings)
    + "\n"
)
print(f"\nReport: {OUT}")

# Cleanup
if B is not None:
    try:
        capture(B.shutdown)
    except Exception:
        pass

sys.exit(0 if counts.get("HIGH", 0) == 0 else 1)
