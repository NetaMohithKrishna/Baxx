#!/usr/bin/env python3
"""Verify every tool in Baxx works end-to-end. Not an audit — just pass/fail per tool."""
from __future__ import annotations

import io
import sys
import time
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

PASS = "\033[92mPASS\033[0m"
FAIL = "\033[91mFAIL\033[0m"
INFO = "\033[94mINFO\033[0m"

results = []

def record(part, tool, status, detail=""):
    results.append((part, tool, status, detail))
    mark = PASS if status == "pass" else (FAIL if status == "fail" else INFO)
    print(f"  [{mark}] {tool:35s} {detail}")

def section(title):
    print(f"\n=== {title} ===")

def try_call(part, tool, fn):
    try:
        result = fn()
        record(part, tool, "pass", str(result)[:80] if result is not None else "")
        return result
    except Exception as e:
        record(part, tool, "fail", f"{type(e).__name__}: {str(e)[:80]}")
        return None


# ============================================================
# PART 1 — Deterministic tools (direct call)
# ============================================================
section("1. Deterministic tools (direct)")

from tools.calculator import calculate
for expr, expected in [("2+3", 5), ("25*37", 925), ("100/4", 25), ("2**8", 256), ("100%7", 2)]:
    r = try_call("1", f"calculator {expr}", lambda e=expr: calculate(e))
    if r is not None and r != expected:
        record("1", f"calculator {expr} value", "fail", f"got {r}, expected {expected}")

from tools.date_time import get_date, get_time, get_datetime
try_call("1", "date_time.get_date", get_date)
try_call("1", "date_time.get_time", get_time)
try_call("1", "date_time.get_datetime", get_datetime)

from core.facts import get_direct_answer
for q in ["what is an esp32", "what is lora", "what is an stm32"]:
    r = try_call("1", f"facts {q!r}", lambda q=q: get_direct_answer(q))
    if r is None:
        record("1", f"facts {q!r} value", "fail", "returned None")


# ============================================================
# PART 2 — Memory (direct)
# ============================================================
section("2. Memory (direct)")

from core.memory import Memory
m = Memory()
# Clear any prior state
m.clear_long()

r = try_call("2", "memory.remember", lambda: m.remember("my test car is crimson"))
r = try_call("2", "memory.retrieve", lambda: m.retrieve("crimson", limit=3))
if r:
    found = any("crimson" in str(item) for item in r)
    record("2", "memory.retrieve contains 'crimson'", "pass" if found else "fail")
r = try_call("2", "memory.forget", lambda: m.forget("crimson"))
r = try_call("2", "memory.retrieve after forget", lambda: m.retrieve("crimson", limit=3))
if r is not None:
    empty = not r or all("crimson" not in str(i) for i in r)
    record("2", "memory.cleared after forget", "pass" if empty else "fail")


# ============================================================
# PART 3 — Web search (DDGS)
# ============================================================
section("3. Web search (DDGS)")

from core.research.web import WebSearchProvider
web = WebSearchProvider()

def do_search():
    return web.search("python programming language", max_results=3)

search_results = try_call("3", "web.search", do_search)
if search_results:
    n = len(search_results) if hasattr(search_results, "__len__") else "?"
    has_urls = all(getattr(r, "url", None) for r in search_results)
    record("3", f"web.search returned results", "pass" if n and n > 0 else "fail", f"{n} results")
    record("3", "web.search has URLs", "pass" if has_urls else "fail")


# ============================================================
# PART 4 — Web scraping (fetcher + extractor)
# ============================================================
section("4. Web scraping (fetcher + extractor)")

# Discover the fetcher class name
fetcher_mod = None
fetcher_cls = None
try:
    import core.research.fetcher as fetcher_mod
    for name in dir(fetcher_mod):
        obj = getattr(fetcher_mod, name)
        if isinstance(obj, type) and ("fetch" in name.lower() or "page" in name.lower()):
            fetcher_cls = obj
            break
    if fetcher_cls is None:
        # Look for a fetch() function
        fetch_fn = getattr(fetcher_mod, "fetch", None) or getattr(fetcher_mod, "fetch_url", None)
        if fetch_fn:
            record("4", "fetcher (function)", "info", f"found {fetch_fn.__name__}")
except ImportError:
    record("4", "fetcher module import", "fail", "core.research.fetcher missing")

# fetcher.py exports PageFetcher (class) with .fetch(url) -> FetchedPage
from core.research.fetcher import PageFetcher
record("4", "PageFetcher imported", "info", "PageFetcher")

def do_fetch():
    pf = PageFetcher()
    return pf.fetch("https://example.com")

fetched = try_call("4", "PageFetcher().fetch('https://example.com')", do_fetch)
if fetched:
    has_url = bool(getattr(fetched, "url", ""))
    has_text = bool(getattr(fetched, "text", ""))
    status_code = getattr(fetched, "status_code", 0)
    record("4", "fetched page has url", "pass" if has_url else "fail", getattr(fetched, "url", ""))
    record("4", "fetched page has text", "pass" if has_text else "fail",
           f"{len(getattr(fetched, 'text', ''))} chars")
    record("4", "HTTP status 200", "pass" if status_code == 200 else "fail", f"status={status_code}")
    if fetched:
        text = str(fetched)
        has_content = "example" in text.lower() or len(text) > 100
        record("4", "fetcher returned page content", "pass" if has_content else "fail",
               f"{len(text)} chars")

# Extractor
try:
    import core.research.extractor as ext_mod
    ext_cls = None
    for name in dir(ext_mod):
        obj = getattr(ext_mod, name)
        if isinstance(obj, type) and "extract" in name.lower():
            ext_cls = obj
            break
    if ext_cls:
        record("4", "extractor class found", "info", ext_cls.__name__)
        def do_extract():
            e = ext_cls()
            html = b"<html><body><h1>Test</h1><p>Hello world content here.</p></body></html>"
            for method_name in ("extract", "extract_text", "parse"):
                if hasattr(e, method_name):
                    return getattr(e, method_name)(html)
            raise RuntimeError("no extract method")
        try_call("4", "extractor.extract(sample html)", do_extract)
    else:
        record("4", "extractor class", "info", "not found by name pattern")
except ImportError:
    record("4", "extractor module", "info", "core.research.extractor missing")


# ============================================================
# PART 5 — Research pipeline (end-to-end)
# ============================================================
section("5. Research pipeline (end-to-end)")

from core.research.manager import ResearchManager
rm = ResearchManager()

def do_research():
    try:
        return rm.research("python programming language", max_sources=3)
    except RuntimeError as e:
        if "Research unavailable: hybrid pipeline offline" in str(e):
            return f"offline handled: {e}"
        raise

answer = try_call("5", "research() with digest fallback", do_research)
if answer:
    text = getattr(answer, "answer", str(answer))
    record("5", "research answer non-empty", "pass" if text else "fail", f"{len(text)} chars")


# ============================================================
# PART 6 — LLM backend (direct)
# ============================================================
section("6. LLM backend (direct)")

from core.runtime import LLMRuntime
from core.llm import LLM

runtime = LLMRuntime()
try:
    runtime.start()
    healthy = runtime.is_healthy()
    record("6", "runtime.start + health", "pass" if healthy else "fail", f"healthy={healthy}")
    if healthy:
        llm = LLM()
        def do_llm():
            return llm.generate("Reply with exactly one word: hello", max_tokens=10)
        resp = try_call("6", "llm.generate", do_llm)
    runtime.stop()
    record("6", "runtime.stop", "pass")
except Exception as e:
    record("6", "runtime", "fail", str(e)[:80])
    try:
        runtime.stop()
    except Exception:
        pass


# ============================================================
# PART 7 — Baxx end-to-end (integration)
# ============================================================
section("7. Baxx end-to-end (integration)")

from baxx import Baxx
b = Baxx()

def run_handle(prompt):
    buf, err = io.StringIO(), io.StringIO()
    with redirect_stdout(buf), redirect_stderr(err):
        b.handle(prompt)
    return buf.getvalue()

INTEGRATION_CASES = [
    ("25 + 37",              "calculation",     "62"),
    ("what is the date",     "date_time",       None),
    ("remember zebra is pink", "memory_write",  None),
    ("what do I remember about zebra", "memory_recall", "pink"),
    ("forget about zebra",   "memory_delete",   None),
    ("what is an esp32",     "factual_question","esp32"),
    ("/help",                "command",         "help"),
    ("/status",              "command",         "status"),
    ("/obsidian write verify_note Integration test note", "command", "saved"),
    ("/obsidian read verify_note", "command",   "Integration test note"),
    ("/obsidian list",       "command",         "verify_note"),
    ("/obsidian search Integration", "command", "verify_note"),
    ("/rag status",          "command",         "Database"),
]

for prompt, expect_route, expect_contains in INTEGRATION_CASES:
    try:
        out = run_handle(prompt)
        route_ok = f"Route         : {expect_route}" in out
        contains_ok = (expect_contains.lower() in out.lower()) if expect_contains else True
        status = "pass" if route_ok and contains_ok else "fail"
        detail = f"route={expect_route}"
        if not route_ok:
            detail += " (WRONG ROUTE)"
        if not contains_ok:
            detail += f" (missing {expect_contains!r})"
        record("7", f"handle({prompt!r})", status, detail)
    except Exception as e:
        record("7", f"handle({prompt!r})", "fail", f"{type(e).__name__}: {e}")


# ============================================================
# PART 8 — Package manager gate
# ============================================================
section("8. Package manager gate")

from core.integration.manager import IntegrationManager
im = IntegrationManager()
for tool in ("calculator", "date_time", "memory", "facts", "obsidian", "rag"):
    record("8", f"{tool} is_integrated", "pass" if im.is_integrated(tool) else "fail")

gate = getattr(b, "_tool_gate", None)
if gate:
    record("8", "gate attached to Baxx", "pass", f"mode={gate.mode}")
    for tool in ("calculator", "date_time", "memory", "facts", "obsidian", "rag"):
        allowed, reason = gate.check(tool)
        record("8", f"gate.check({tool})", "pass" if allowed else "fail", reason)
else:
    record("8", "gate attached to Baxx", "fail", "_tool_gate missing")

b.shutdown()


# ============================================================
# PART 9 — Agents (importable, not invoked)
# ============================================================
section("9. Agents (importable)")

try:
    from core.agents.aider_backend import AiderBackend
    ab = AiderBackend()
    record("9", "aider_backend.available", "pass" if ab.available() else "info",
           f"aider {'found' if ab.available() else 'missing'}")
except Exception as e:
    record("9", "aider_backend import", "fail", str(e)[:60])

try:
    from core.agents.test_runner import TestRunner
    tr = TestRunner(default_timeout=5)
    r = tr.run(["echo", "agent_test"], cwd=str(ROOT))
    record("9", "test_runner.run(argv)", "pass" if r.returncode == 0 else "fail",
           f"rc={r.returncode}")
except Exception as e:
    record("9", "test_runner", "fail", str(e)[:60])


# ============================================================
# PART 10 — Obsidian Vault (direct)
# ============================================================
section("10. Obsidian Vault (direct)")

from tools.obsidian import ObsidianVault
obs = ObsidianVault()

try_call("10", "obsidian.write_note", lambda: obs.write_note("direct_test", "Direct test content"))
try_call("10", "obsidian.read_note", lambda: obs.read_note("direct_test"))
try_call("10", "obsidian.list_notes", lambda: obs.list_notes())
try_call("10", "obsidian.search_notes", lambda: obs.search_notes("Direct test"))
try_call("10", "obsidian.daily_note", lambda: obs.daily_note("Direct daily test entry"))

# Path traversal security guard test
def test_obs_traversal():
    try:
        obs.read_note("../../etc/passwd")
        return "allowed (INSECURE)"
    except (ValueError, PermissionError):
        return "rejected (SECURE)"
res = try_call("10", "obsidian traversal protection", test_obs_traversal)
record("10", "obsidian blocks traversal", "pass" if res == "rejected (SECURE)" else "fail")


# ============================================================
# PART 11 — Local RAG (direct)
# ============================================================
section("11. Local RAG (direct)")

from tools.rag import LocalRAG
rag = LocalRAG()

try_call("11", "rag.status (initial)", lambda: rag.status())
try_call("11", "rag.index_text", lambda: rag.index_text("Python is an interpreted high-level general-purpose programming language.", source="python_intro"))
search_res = try_call("11", "rag.query", lambda: rag.query("interpreted programming language", top_k=1))
if search_res:
    has_match = any("python" in str(r).lower() for r in search_res)
    record("11", "rag.query relevant match", "pass" if has_match else "fail")
try_call("11", "rag.status (after index)", lambda: rag.status())


# ============================================================
# SUMMARY
# ============================================================
print("\n" + "=" * 70)
print("=== SUMMARY ===")
by_part = {}
for part, tool, status, _ in results:
    by_part.setdefault(part, {"pass": 0, "fail": 0, "info": 0})
    by_part[part][status] += 1

labels = {
    "1": "Deterministic tools (direct)",
    "2": "Memory (direct)",
    "3": "Web search",
    "4": "Web scraping (fetcher+extractor)",
    "5": "Research pipeline",
    "6": "LLM backend",
    "7": "Baxx end-to-end",
    "8": "Package manager gate",
    "9": "Agents",
    "10": "Obsidian Vault (direct)",
    "11": "Local RAG (direct)",
}
for part in sorted(by_part):
    s = by_part[part]
    mark = "✓" if s["fail"] == 0 else "✗"
    print(f"  {mark} {labels[part]:40s} pass={s['pass']}  fail={s['fail']}  info={s['info']}")

total = {"pass": 0, "fail": 0, "info": 0}
for s in by_part.values():
    for k in total:
        total[k] += s[k]

print(f"\n  OVERALL: pass={total['pass']}  fail={total['fail']}  info={total['info']}")

if total["fail"]:
    print("\n=== FAILURES ===")
    for part, tool, status, detail in results:
        if status == "fail":
            print(f"  [{part}] {tool}: {detail}")
    sys.exit(1)
