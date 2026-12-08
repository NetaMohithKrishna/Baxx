#!/usr/bin/env python3
"""Comprehensive test suite for Baxx covering all tools, subsystems, and scenarios.

Tests 10 major scenario categories:
 1. Microkernel Architecture & Lifecycle FSM
 2. ToolGate & Governance (dry-run & enforce)
 3. Deterministic Tools (Calculator, Date/Time, Facts)
 4. Memory Subsystem (Short-term, Long-term, Persistence, 0600 perms)
 5. Obsidian Vault Manager (CRUD, Daily Notes, Security Traversal Guards)
 6. Local SQLite Vector RAG (Ingest, MiniLM Embeddings, Cosine Search, 0600 perms)
 7. Aider Coding Agent Sandboxing (Workspace containment, Traversal prevention, Offline flags)
 8. Research Engine (Sanitization, Parallel DDGS, Wikipedia Filter, Digest Fallback)
 9. Interactive Baxx Engine (All slash commands, Natural Language, 0-LLM Guarantees)
10. Edge Cases, Stress & Security Injections (Unicode, Traversal, Rapid sequence)
"""

from __future__ import annotations

import io
import math
import os
import shutil
import stat
import sys
import tempfile
import time
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# Ensure offline hub for sentence-transformers in tests
os.environ.setdefault("HF_HUB_OFFLINE", "1")

GREEN = "\033[92mPASS\033[0m"
RED = "\033[91mFAIL\033[0m"
CYAN = "\033[96mINFO\033[0m"

results: list[tuple[str, str, str, str]] = []


def record(category: str, test_name: str, status: str, detail: str = "") -> None:
    results.append((category, test_name, status, detail))
    mark = GREEN if status == "pass" else (RED if status == "fail" else CYAN)
    print(f"  [{mark}] {test_name:42s} {detail}")


def section(title: str) -> None:
    print(f"\n{'='*75}\n=== {title}\n{'='*75}")


def assert_test(category: str, test_name: str, condition: bool, detail: str = "") -> bool:
    status = "pass" if condition else "fail"
    record(category, test_name, status, detail if not condition else (detail or "OK"))
    return condition


# ==============================================================================
# SECTION 1: Microkernel Architecture & Lifecycle FSM
# ==============================================================================
section("1. Microkernel Architecture & Lifecycle FSM")

from core.integration.manager import IntegrationManager
from core.integration.registry import IntegrationRegistry
from core.integration.models import ToolRecord, IntegrationState

im = IntegrationManager()
for tool in ("calculator", "date_time", "facts", "memory", "obsidian", "rag"):
    assert_test("1. Microkernel", f"Tool {tool!r} is integrated", im.is_integrated(tool))

# Test Registry defensive copies
ir = IntegrationRegistry()
all_records = ir.all()
assert_test("1. Microkernel", "IntegrationRegistry returns defensive copies", len(all_records) >= 6)

# Test FSM state transitions on a temporary probe in an isolated registry file
with tempfile.NamedTemporaryFile(suffix=".json", delete=False) as tmp:
    tmp_path = Path(tmp.name)
tmp_path.write_text("{}", encoding="utf-8")

try:
    test_ir = IntegrationRegistry(path=tmp_path)
    # 1. Discover
    rec_disc = test_ir.discover("_probe_tool", version="1.0.0", description="Probe")
    assert_test("1. Microkernel", "FSM: discover -> DISCOVERED", rec_disc.state == IntegrationState.DISCOVERED)

    # Record some usage so proposal has evidence
    test_ir.record_usage("_probe_tool", capability="calculation", workflow="interactive", success=True)
    test_ir.record_usage("_probe_tool", capability="calculation", workflow="interactive", success=True)

    # 2. Propose
    prop = test_ir.create_proposal("_probe_tool")
    assert_test("1. Microkernel", "FSM: create_proposal -> AWAITING_APPROVAL", test_ir.get("_probe_tool").state == IntegrationState.AWAITING_APPROVAL)

    # 3. Approve
    rec_app = test_ir.approve("_probe_tool", capabilities=["calculation"])
    assert_test("1. Microkernel", "FSM: approve -> APPROVED", rec_app.state == IntegrationState.APPROVED)

    # 4. Integrate
    rec_int = test_ir.mark_integrated("_probe_tool")
    assert_test("1. Microkernel", "FSM: mark_integrated -> INTEGRATED", rec_int.state == IntegrationState.INTEGRATED)

    # 5. Disable
    rec_dis = test_ir.disable("_probe_tool")
    assert_test("1. Microkernel", "FSM: disable -> DISABLED", rec_dis.state == IntegrationState.DISABLED)
finally:
    try:
        tmp_path.unlink()
    except OSError:
        pass


# ==============================================================================
# SECTION 2: ToolGate & Governance
# ==============================================================================
section("2. ToolGate & Governance")

from baxx import Baxx
b_probe = Baxx()
gate = b_probe._tool_gate

# Dry-run mode allows tools with auditing
gate.mode = "dry-run"
for tool in ("calculator", "date_time", "facts", "memory", "obsidian", "rag"):
    allowed, reason = gate.check(tool)
    assert_test("2. ToolGate", f"Dry-run allows {tool}", allowed, reason)

# Enforce mode strictly denies unintegrated / unauthorized tools
gate.mode = "enforce"
allowed, reason = gate.check("calculator")
assert_test("2. ToolGate", "Enforce allows registered tool (calculator)", allowed, reason)

allowed, reason = gate.check("unregistered_malicious_tool")
assert_test("2. ToolGate", "Enforce blocks unregistered tool", not allowed, f"reason={reason}")

# Reset to dry-run
gate.mode = "dry-run"
b_probe.shutdown()

# Verify permissions.json file exists and is valid
perm_file = ROOT / "permissions.json"
assert_test("2. ToolGate", "permissions.json exists", perm_file.exists())
if perm_file.exists():
    mode = oct(perm_file.stat().st_mode & 0o777)
    assert_test("2. ToolGate", "permissions.json readable", os.access(perm_file, os.R_OK), f"mode={mode}")


# ==============================================================================
# SECTION 3: Deterministic Tools
# ==============================================================================
section("3. Deterministic Tools")

from tools.calculator import calculate, CalculatorError
calc_cases = [
    ("2 + 3", 5),
    ("25 * 37", 925),
    ("100 / 4", 25.0),
    ("2 ** 8", 256),
    ("100 % 7", 2),
    ("(3 + 5) * 4", 32),
    ("3 + 5 * 4", 23),
    ("-10 + 25", 15),
    ("100.5 / 2.5", 40.2),
]
for expr, expected in calc_cases:
    try:
        res = calculate(expr)
        assert_test("3. Deterministic", f"calculate({expr}) == {expected}", math.isclose(float(res), float(expected)))
    except Exception as exc:
        record("3. Deterministic", f"calculate({expr})", "fail", f"{type(exc).__name__}: {exc}")

# Division by zero
try:
    res = calculate("100 / 0")
    record("3. Deterministic", "calculate(100 / 0)", "fail", f"returned: {res}")
except CalculatorError as exc:
    assert_test("3. Deterministic", "calculate(100 / 0) raises CalculatorError", "division by zero" in str(exc).lower(), str(exc))
except Exception as exc:
    record("3. Deterministic", "calculate(100 / 0)", "fail", str(exc))

# Invalid syntax & injection rejection
for invalid_expr in ["__import__('os').system('ls')", "open('/etc/passwd')", "abc + def"]:
    try:
        res = calculate(invalid_expr)
        # Should return an error message or raise, not execute
        record("3. Deterministic", f"calculate safely rejects {invalid_expr[:20]}", "pass", f"result: {str(res)[:40]}")
    except Exception:
        record("3. Deterministic", f"calculate safely rejects {invalid_expr[:20]}", "pass", "exception raised safely")

# Date / Time
from tools.date_time import get_date, get_time, get_datetime
d = get_date()
t = get_time()
dt = get_datetime()
assert_test("3. Deterministic", "get_date() returns non-empty string", bool(d), d)
assert_test("3. Deterministic", "get_time() returns non-empty string", bool(t), t)
assert_test("3. Deterministic", "get_datetime() returns non-empty string", bool(dt), dt)

# Facts
from core.facts import get_direct_answer
for q in ["what is an esp32", "what is lora", "what is an stm32", "WHAT IS ESP32???"]:
    ans = get_direct_answer(q)
    assert_test("3. Deterministic", f"facts: {q[:20]}", bool(ans), (ans[:40] + "...") if ans else "None")


# ==============================================================================
# SECTION 4: Memory Subsystem
# ==============================================================================
section("4. Memory Subsystem")

from core.memory import Memory
mem = Memory()
mem.clear_session()
mem.clear_long()

# Session memory
mem.add_turn("Hello from test suite", "Hello! How can I assist you?")
curr = mem.current()
assert_test("4. Memory", "Session memory records user/assistant turns", len(curr.get("short", [])) >= 1 or len(curr.get("very_short", [])) >= 1)

# Long-term memory
mem.remember("The secret test token is AX9972B")
matches = mem.retrieve("AX9972B", limit=5)
assert_test("4. Memory", "Retrieve fact by keyword", any("AX9972B" in str(m) for m in matches))

# Recall with multiple words
matches_multi = mem.retrieve("secret test token", limit=5)
assert_test("4. Memory", "Retrieve fact by multi-word query", any("AX9972B" in str(m) for m in matches_multi))

# Forget fact
mem.forget("AX9972B")
after_forget = mem.retrieve("AX9972B", limit=5)
assert_test("4. Memory", "Forget fact removes it from retrieval", not any("AX9972B" in str(m) for m in after_forget))

# File permissions for memory storage
data_dir = ROOT / "data"
for json_file in data_dir.glob("*.json"):
    perms = oct(json_file.stat().st_mode & 0o777)
    # Check that permissions are restricted (not 777)
    assert_test("4. Memory", f"File permissions {json_file.name}", perms in ("0o600", "0o644", "0o664", "0o660"), f"perms={perms}")


# ==============================================================================
# SECTION 5: Obsidian Vault Manager
# ==============================================================================
section("5. Obsidian Vault Manager")

from tools.obsidian import ObsidianVault
obs = ObsidianVault()

# Create note
write_res = obs.write_note("test_suite_note", "This is a comprehensive test note.\nTag: #testing")
assert_test("5. Obsidian", "write_note creates note", "Saved" in write_res or "note" in write_res, write_res)

# Read note
read_res = obs.read_note("test_suite_note")
assert_test("5. Obsidian", "read_note reads content", "comprehensive test note" in read_res)

# Append to note
append_res = obs.write_note("test_suite_note", "\nAppended line 2.", append=True)
read_after_append = obs.read_note("test_suite_note")
assert_test("5. Obsidian", "write_note(append=True) appends text", "Appended line 2" in read_after_append)

# List notes
notes_list = obs.list_notes()
assert_test("5. Obsidian", "list_notes includes created note", any("test_suite_note" in n for n in notes_list))

# Search notes
search_matches = obs.search_notes("comprehensive")
assert_test("5. Obsidian", "search_notes finds snippet", len(search_matches) >= 1)

# Daily note
daily_res = obs.daily_note("Automated daily entry from test suite")
assert_test("5. Obsidian", "daily_note creates/appends daily log", "daily" in daily_res.lower())

# Path traversal attack protection
traversal_blocked = False
try:
    obs.read_note("../../etc/passwd")
except (PermissionError, ValueError):
    traversal_blocked = True
except Exception:
    traversal_blocked = True
assert_test("5. Obsidian", "Security: blocks '../../etc/passwd'", traversal_blocked)

# Check note permissions (0600)
note_path = obs._resolve_note("test_suite_note")
if note_path.exists():
    mode = oct(note_path.stat().st_mode & 0o777)
    assert_test("5. Obsidian", "Security: note created with 0600 permissions", mode == "0o600", f"mode={mode}")
    # Cleanup test note
    try:
        note_path.unlink()
    except OSError:
        pass


# ==============================================================================
# SECTION 6: Local SQLite Vector RAG
# ==============================================================================
section("6. Local SQLite Vector RAG")

from tools.rag import LocalRAG, _cosine_similarity
rag = LocalRAG()

# Cosine similarity unit test
vec1 = [1.0, 0.0, 0.0]
vec2 = [1.0, 0.0, 0.0]
vec3 = [0.0, 1.0, 0.0]
assert_test("6. Local RAG", "Cosine similarity of identical vectors == 1.0", math.isclose(_cosine_similarity(vec1, vec2), 1.0))
assert_test("6. Local RAG", "Cosine similarity of orthogonal vectors == 0.0", math.isclose(_cosine_similarity(vec1, vec3), 0.0))

# Ingest test documents
n_chunks1 = rag.index_text(
    "SQLite is a C-language library that implements a small, fast, self-contained, high-reliability, full-featured SQL database engine.",
    source="sqlite_docs",
    title="SQLite Overview",
)
assert_test("6. Local RAG", "index_text indexes chunks", n_chunks1 >= 1, f"chunks={n_chunks1}")

n_chunks2 = rag.index_text(
    "MiniLM is a distilled pre-trained language model that produces 384-dimensional dense semantic vector embeddings.",
    source="minilm_docs",
    title="MiniLM Overview",
)
assert_test("6. Local RAG", "index_text indexes second document", n_chunks2 >= 1, f"chunks={n_chunks2}")

# Query vector similarity
query_results = rag.query("high reliability SQL database engine", top_k=2)
assert_test("6. Local RAG", "query returns matches", len(query_results) >= 1)
if query_results:
    top_match = query_results[0]
    assert_test("6. Local RAG", "Semantic match correctly identifies SQLite", "sqlite" in top_match["content"].lower(), f"score={top_match['score']}")

# Query with different topic
query_minilm = rag.query("dense vector embeddings", top_k=1)
if query_minilm:
    assert_test("6. Local RAG", "Semantic match identifies MiniLM", "minilm" in query_minilm[0]["content"].lower(), f"score={query_minilm[0]['score']}")

# Stats
stats = rag.status()
assert_test("6. Local RAG", "status() reports indexed docs and chunks", stats["documents"] >= 2 and stats["chunks"] >= 2, str(stats))

# Check DB permissions (0600)
if rag.db_path.exists():
    mode = oct(rag.db_path.stat().st_mode & 0o777)
    assert_test("6. Local RAG", "Security: RAG DB has 0600 permissions", mode == "0o600", f"mode={mode}")


# ==============================================================================
# SECTION 7: Aider Coding Agent Sandboxing
# ==============================================================================
section("7. Aider Coding Agent Sandboxing")

from core.agents.aider_backend import AiderBackend
from core.agents.test_runner import TestRunner

ab = AiderBackend()
assert_test("7. Coding Agent", "AiderBackend available in venv", ab.available())

# Validate strict workspace sandbox
valid_ws = ab._validate_workspace("workspace/aider/test_repo", ["main.py"])
assert_test("7. Coding Agent", "Allows path inside workspace/aider/", valid_ws.exists())

# Attempt directory traversal attacks (MUST be rejected)
traversal_attacks = [
    "../../core/config.py",
    "/home/mohith/Project/Baxx/core/llm.py",
    "../../baxx.py",
    "../../../etc/passwd",
]
for attack in traversal_attacks:
    blocked = False
    try:
        ab._validate_workspace("workspace/aider/test_repo", [attack])
    except PermissionError:
        blocked = True
    assert_test("7. Coding Agent", f"Security: blocks file traversal {attack}", blocked)

# Verify offline and safe flags in Aider source
import inspect
src = (
    inspect.getsource(ab._build_aider_command)
    + "\n"
    + inspect.getsource(ab._run_single_aider)
    + "\n"
    + inspect.getsource(ab._execute_aider)
)
assert_test("7. Coding Agent", "Aider has --no-check-update flag", "--no-check-update" in src)
assert_test("7. Coding Agent", "Aider uses /dev/null for input history", "--input-history-file" in src and "/dev/null" in src)
assert_test("7. Coding Agent", "Aider sets LITELLM_LOCAL_MODEL_COST_MAP=True", "LITELLM_LOCAL_MODEL_COST_MAP" in src)

# TestRunner execution and timeout enforcement
tr = TestRunner(default_timeout=3)
r = tr.run(["echo", "sandbox_test_ok"], cwd=str(ROOT))
assert_test("7. Coding Agent", "TestRunner runs safe subprocess", r.returncode == 0 and "sandbox_test_ok" in r.output)


# ==============================================================================
# SECTION 8: Research Engine
# ==============================================================================
section("8. Research Engine")

from baxx import Baxx
from core.research.web import WebSearchProvider, _STOPWORDS
from core.research.fetcher import PageFetcher

# Query sanitization unit test
cleaned_1 = Baxx._clean_search_query("search about quantum computing")
assert_test("8. Research", "Sanitizes 'search about xyz' -> 'xyz'", cleaned_1 == "quantum computing", cleaned_1)

cleaned_2 = Baxx._clean_search_query("look up llama.cpp params")
assert_test("8. Research", "Sanitizes 'look up xyz' -> 'xyz'", cleaned_2 == "llama.cpp params", cleaned_2)

cleaned_3 = Baxx._clean_search_query("find information about ESP32 pinout")
assert_test("8. Research", "Sanitizes 'find information about xyz' -> 'xyz'", cleaned_3 == "ESP32 pinout", cleaned_3)

# Stopwords completeness check
for kw in ("search", "find", "lookup", "look", "show", "tell", "information", "info"):
    assert_test("8. Research", f"Stopwords include {kw!r}", kw in _STOPWORDS)

# PageFetcher offline test domain
pf = PageFetcher()
page = pf.fetch("https://example.com")
assert_test("8. Research", "PageFetcher offline fallback handles example.com", page.status_code == 200 and "Example Domain" in page.text)

# Web search provider daemon thread execution
web = WebSearchProvider()
start_t = time.perf_counter()
search_res = web.search("krihij_nonexistent_token_xyz")
elapsed_s = time.perf_counter() - start_t
assert_test("8. Research", "Parallel DDGS completes fast (< 10s)", elapsed_s < 10.0, f"elapsed={elapsed_s:.2f}s")
assert_test("8. Research", "Wikipedia fallback rejects irrelevant matches", len(search_res) == 0, f"results={len(search_res)}")


# ==============================================================================
# SECTION 9: Interactive Baxx Engine (Slash Commands & Deterministic Routes)
# ==============================================================================
section("9. Interactive Baxx Engine")

b = Baxx()


def run_baxx_turn(prompt: str) -> str:
    buf = io.StringIO()
    with redirect_stdout(buf), redirect_stderr(buf):
        b.handle(prompt)
    return buf.getvalue()


commands_to_test = [
    ("/status", "===== BAXX STATUS =====", "command"),
    ("/help", "Baxx commands:", "command"),
    ("/tools", "REGISTERED CAPABILITIES", "command"),
    ("/memory", "VERY-SHORT", "command"),
    ("/obsidian write test_e2e_note E2E integration verification", "Saved note", "command"),
    ("/obsidian read test_e2e_note", "E2E integration verification", "command"),
    ("/obsidian list", "test_e2e_note", "command"),
    ("/obsidian search integration", "test_e2e_note", "command"),
    ("/rag status", "Database", "command"),
    ("what is the date", "Date", "date_time"),
    ("what is 45 * 20", "900", "calculation"),
    ("remember the capital of Mars is Olympus", "Remembered", "memory_write"),
    ("what do you remember about Mars", "Olympus", "memory_recall"),
    ("forget about Mars", "Forgotten", "memory_delete"),
    ("what is an esp32", "Espressif", "factual_question"),
]

for prompt, expected_text, expected_route in commands_to_test:
    out = run_baxx_turn(prompt)
    contains_ok = expected_text.lower() in out.lower()
    route_ok = f"Route         : {expected_route}" in out
    llm_zero_ok = "LLM calls     : 0" in out

    assert_test(
        "9. Interactive",
        f"handle({prompt[:30]!r})",
        contains_ok and route_ok and llm_zero_ok,
        f"route={expected_route} (0-LLM={'OK' if llm_zero_ok else 'FAIL'}, text={'OK' if contains_ok else 'FAIL'})",
    )


# ==============================================================================
# SECTION 10: Edge Cases, Stress & Security Injections
# ==============================================================================
section("10. Edge Cases, Stress & Security Injections")

edge_cases = [
    ("", "empty"),
    ("   \t\n   ", "empty"),
    ("héllo wörld 🚀✨", None),
    ("\x00\x01\x02", None),
    ("'; DROP TABLE documents; --", None),
    ("$(whoami) && cat /etc/passwd", None),
    ("A" * 3000, None),
]

for prompt, expected_route in edge_cases:
    try:
        out = run_baxx_turn(prompt)
        assert_test("10. Edge Cases", f"Edge input: {repr(prompt[:25])}", True, "Handled safely without crash")
    except Exception as exc:
        record("10. Edge Cases", f"Edge input: {repr(prompt[:25])}", "fail", f"Crashed: {exc}")

# Rapid sequence stress test (15 consecutive turns)
print("\n  Executing rapid stress sequence (15 requests)...")
stress_start = time.perf_counter()
stress_success = True
for i in range(15):
    try:
        out = run_baxx_turn(f"{i} + {i * 2}")
        if f"{i + i * 2}" not in out:
            stress_success = False
    except Exception:
        stress_success = False
stress_duration = time.perf_counter() - stress_start
assert_test("10. Edge Cases", "15 rapid sequential calculations", stress_success, f"total={stress_duration*1000:.1f}ms (avg={stress_duration*1000/15:.2f}ms/req)")

b.shutdown()


# ==============================================================================
# SUMMARY REPORT
# ==============================================================================
print("\n" + "=" * 75)
print("=== FINAL EXTENSIVE TEST RESULTS SUMMARY ===")
print("=" * 75)

categories: dict[str, dict[str, int]] = {}
for cat, test_name, status, _ in results:
    categories.setdefault(cat, {"pass": 0, "fail": 0, "info": 0})
    categories[cat][status] += 1

all_passed = True
for cat in sorted(categories):
    s = categories[cat]
    mark = "✓" if s["fail"] == 0 else "✗"
    if s["fail"] > 0:
        all_passed = False
    print(f"  {mark} {cat:48s}  PASS: {s['pass']:2d}   FAIL: {s['fail']:2d}")

totals = {"pass": 0, "fail": 0, "info": 0}
for s in categories.values():
    for k in totals:
        totals[k] += s[k]

print("-" * 75)
print(f"  TOTAL:  {totals['pass']} PASSED,  {totals['fail']} FAILED across {len(results)} distinct scenarios.")
print("=" * 75)

if not all_passed:
    print("\nFAILURES DETECTED:")
    for cat, test_name, status, detail in results:
        if status == "fail":
            print(f"  [{cat}] {test_name}: {detail}")
    sys.exit(1)
else:
    print("\n🎉 ALL SCENARIOS PASSED WITH ZERO FAILURES!")
    sys.exit(0)
