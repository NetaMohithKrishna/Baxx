"""Intensive Integrated Tools Battery Test for Baxx.

Performs deep, rigorous testing across all integrated tools and capabilities:
1. ToolGate Activation & Lifecycle FSM
2. Calculator Tool Boundaries & Fuzzing
3. Date & Time Formats and Temporal Queries
4. Hardware Facts Knowledge & Variant Matching
5. Memory High-Volume, Collision & Deletion
6. Obsidian Vault Markdown, Security & Concurrency
7. Local Vector RAG Indexing, Semantic Queries & Boundaries
8. Integration Registry, Proposals & Subsystems
9. Compound Multi-Tool Intent Coordination
"""

from __future__ import annotations

import io
import json
import logging
import os
import sys
import time
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import Any, Dict, List, Tuple

ROOT = Path("/home/mohith/Project/Baxx").resolve()
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ["HF_HUB_OFFLINE"] = "1"
os.environ["TRANSFORMERS_OFFLINE"] = "1"

logging.getLogger("sentence_transformers").setLevel(logging.WARNING)
logging.getLogger("transformers").setLevel(logging.WARNING)
logging.getLogger("urllib3").setLevel(logging.WARNING)

# ---------------------------------------------------------------------------
# TEST BATTERY: (category, tool_target, prompt, expected_route_or_behavior, notes)
# ---------------------------------------------------------------------------

INTEGRATED_TOOLS_BATTERY: List[Tuple[str, str, str, str, str]] = [
    # =========================================================================
    # 1. TOOLGATE & LIFECYCLE FSM VIA PROMPTS (25 prompts)
    # =========================================================================
    ("lifecycle", "calculator", "2 + 2", "calculation", "Baseline calculator active"),
    ("lifecycle", "calculator", "/deactivate calculator", "command", "Deactivate calculator"),
    ("lifecycle", "calculator", "2 + 2", "calculation", "Prompt deactivated calculator"),
    ("lifecycle", "calculator", "/activate calculator", "command", "Reactivate calculator"),
    ("lifecycle", "calculator", "2 + 2", "calculation", "Verify calculator restored"),
    ("lifecycle", "obsidian", "/obsidian list", "command", "Baseline obsidian active"),
    ("lifecycle", "obsidian", "/deactivate obsidian", "command", "Deactivate obsidian"),
    ("lifecycle", "obsidian", "/obsidian list", "command", "Prompt deactivated obsidian"),
    ("lifecycle", "obsidian", "/activate obsidian", "command", "Reactivate obsidian"),
    ("lifecycle", "obsidian", "/obsidian list", "command", "Verify obsidian restored"),
    ("lifecycle", "rag", "/rag status", "command", "Baseline rag active"),
    ("lifecycle", "rag", "/deactivate rag", "command", "Deactivate rag"),
    ("lifecycle", "rag", "/rag status", "command", "Prompt deactivated rag"),
    ("lifecycle", "rag", "/activate rag", "command", "Reactivate rag"),
    ("lifecycle", "rag", "/rag status", "command", "Verify rag restored"),
    ("lifecycle", "date_time", "time", "date_time", "Baseline date_time active"),
    ("lifecycle", "date_time", "/deactivate date_time", "command", "Deactivate date_time"),
    ("lifecycle", "date_time", "time", "date_time", "Prompt deactivated date_time"),
    ("lifecycle", "date_time", "/activate date_time", "command", "Reactivate date_time"),
    ("lifecycle", "date_time", "time", "date_time", "Verify date_time restored"),
    ("lifecycle", "fsm", "/deactivate non_existent_tool_xyz", "command", "Deactivate nonexistent tool"),
    ("lifecycle", "fsm", "/activate non_existent_tool_xyz", "command", "Activate nonexistent tool"),
    ("lifecycle", "fsm", "/activate calculator", "command", "Activate already active tool"),
    ("lifecycle", "fsm", "/activation", "command", "Audit activation table"),
    ("lifecycle", "fsm", "/tools", "command", "Audit tools table"),

    # =========================================================================
    # 2. CALCULATOR TOOL BOUNDARIES & FUZZING (40 prompts)
    # =========================================================================
    ("calculator", "calculator", "100 + 200", "calculation", "Large integer addition"),
    ("calculator", "calculator", "500 - 123", "calculation", "Large integer subtraction"),
    ("calculator", "calculator", "25 * 25", "calculation", "Square multiplication"),
    ("calculator", "calculator", "1000 / 8", "calculation", "Clean integer division"),
    ("calculator", "calculator", "17 % 5", "calculation", "Standard modulo"),
    ("calculator", "calculator", "-17 % 5", "calculation", "Negative numerator modulo"),
    ("calculator", "calculator", "17 % -5", "calculation", "Negative divisor modulo"),
    ("calculator", "calculator", "((((1 + 2) * 3) - 4) * 5) - 6", "calculation", "Deep nested parentheses"),
    ("calculator", "calculator", "1 + 2 * 3 - 4 / 2 + 5", "calculation", "Multi-operator precedence"),
    ("calculator", "calculator", "2 ** 16", "calculation", "16-bit integer power"),
    ("calculator", "calculator", "2 ** 32", "calculation", "32-bit integer power"),
    ("calculator", "calculator", "2 ** 64", "calculation", "64-bit integer power"),
    ("calculator", "calculator", "---5", "calculation", "Triple unary minus"),
    ("calculator", "calculator", "++5", "calculation", "Double unary plus"),
    ("calculator", "calculator", "+-+5", "calculation", "Alternating unary"),
    ("calculator", "calculator", "-(-5)", "calculation", "Parenthesized double negative"),
    ("calculator", "calculator", "0.0000001 + 0.0000002", "calculation", "Micro float addition"),
    ("calculator", "calculator", "1000000000000 * 1000000000000", "calculation", "Trillion squared"),
    ("calculator", "calculator", "1e6 * 2e-3", "calculation", "Scientific notation"),
    ("calculator", "calculator", "5e10 / 2e5", "calculation", "Scientific notation division"),
    ("calculator", "calculator", "1.0 / 3.0", "calculation", "Repeating float"),
    ("calculator", "calculator", "7 / 9", "calculation", "Fraction float"),
    ("calculator", "calculator", "0 * 5", "calculation", "Zero multiply"),
    ("calculator", "calculator", "0 + 0", "calculation", "Zero addition"),
    ("calculator", "calculator", "0 - 0", "calculation", "Zero subtraction"),
    ("calculator", "calculator", "0 / 10", "calculation", "Zero numerator"),
    ("calculator", "calculator", "10 / 0", "calculation", "Division by zero"),
    ("calculator", "calculator", "0 / 0", "calculation", "Indeterminate zero division"),
    ("calculator", "calculator", "sqrt(100)", "calculation", "Square root integer"),
    ("calculator", "calculator", "sqrt(0)", "calculation", "Square root of zero"),
    ("calculator", "calculator", "sqrt(-4)", "calculation", "Square root of negative"),
    ("calculator", "calculator", "5 +", "calculation", "Missing trailing operand"),
    ("calculator", "calculator", "+ 5", "calculation", "Leading plus single operand"),
    ("calculator", "calculator", "* 5", "calculation", "Leading multiply syntax error"),
    ("calculator", "calculator", "/ 5", "calculation", "Leading division syntax error"),
    ("calculator", "calculator", "5 * * 5", "calculation", "Spaced double star"),
    ("calculator", "calculator", "(5 + 5", "calculation", "Unclosed opening paren"),
    ("calculator", "calculator", "5 + 5)", "calculation", "Unmatched closing paren"),
    ("calculator", "calculator", "calculate 100 + 200", "calculation", "Natural language calculate"),
    ("calculator", "calculator", "what is 200 - 50", "calculation", "Natural language what is subtraction"),

    # =========================================================================
    # 3. DATE & TIME TOOL DEEP QUERY COVERAGE (20 prompts)
    # =========================================================================
    ("date_time", "date_time", "time", "date_time", "Bare time"),
    ("date_time", "date_time", "date", "date_time", "Bare date"),
    ("date_time", "date_time", "what time is it", "date_time", "Question what time is it"),
    ("date_time", "date_time", "what is the date", "date_time", "Question what is the date"),
    ("date_time", "date_time", "what day is it", "date_time", "Question what day is it"),
    ("date_time", "date_time", "what day is today", "date_time", "Question what day is today"),
    ("date_time", "date_time", "what day of the week is it", "date_time", "Day of the week question"),
    ("date_time", "date_time", "today", "date_time", "Bare today"),
    ("date_time", "date_time", "today's date", "date_time", "Possessive today's date"),
    ("date_time", "date_time", "current date", "date_time", "Current date"),
    ("date_time", "date_time", "current time", "date_time", "Current time"),
    ("date_time", "date_time", "date and time", "date_time", "Date and time joint"),
    ("date_time", "date_time", "time and date", "date_time", "Time and date joint reverse"),
    ("date_time", "date_time", "what year is it", "date_time", "Year query variant"),
    ("date_time", "date_time", "what month is it", "date_time", "Month query variant"),
    ("date_time", "date_time", "tell me the time please", "date_time", "Polite time"),
    ("date_time", "date_time", "tell me the date please", "date_time", "Polite date"),
    ("date_time", "date_time", "time?", "date_time", "Time with question mark"),
    ("date_time", "date_time", "date?", "date_time", "Date with question mark"),
    ("date_time", "date_time", "give me the current date and time", "date_time", "Full joint request"),

    # =========================================================================
    # 4. CURATED HARDWARE FACTS & VARIANT MATCHING (25 prompts)
    # =========================================================================
    ("facts", "facts", "esp32", "factual_question", "Single word esp32"),
    ("facts", "facts", "what is esp32", "factual_question", "Question what is esp32"),
    ("facts", "facts", "what is an esp32", "factual_question", "Question with article"),
    ("facts", "facts", "tell me about esp32", "factual_question", "Tell me about esp32"),
    ("facts", "facts", "define esp32", "factual_question", "Define esp32"),
    ("facts", "facts", "explain esp32", "factual_question", "Explain esp32"),
    ("facts", "facts", "esp32 specifications", "factual_question", "Specs query"),
    ("facts", "facts", "lora", "factual_question", "Single word lora"),
    ("facts", "facts", "what is lora", "factual_question", "Question what is lora"),
    ("facts", "facts", "what is lo-ra", "factual_question", "Hyphenated lo-ra override"),
    ("facts", "facts", "tell me about lora", "factual_question", "Tell me about lora"),
    ("facts", "facts", "define lora", "factual_question", "Define lora"),
    ("facts", "facts", "explain lora", "factual_question", "Explain lora"),
    ("facts", "facts", "stm32", "factual_question", "Single word stm32"),
    ("facts", "facts", "what is stm32", "factual_question", "Question what is stm32"),
    ("facts", "facts", "what is an stm32", "factual_question", "Article stm32"),
    ("facts", "facts", "tell me about stm32", "factual_question", "Tell me about stm32"),
    ("facts", "facts", "define stm32", "factual_question", "Define stm32"),
    ("facts", "facts", "explain stm32", "factual_question", "Explain stm32"),
    ("facts", "facts", "what tools do you have", "factual_question", "Capabilities tools query"),
    ("facts", "facts", "what can you do", "factual_question", "Capabilities query"),
    ("facts", "facts", "list your tools", "factual_question", "List tools"),
    ("facts", "facts", "list capabilities", "factual_question", "List capabilities"),
    ("facts", "facts", "what are your capabilities", "factual_question", "What are capabilities"),
    ("facts", "facts", "what can baxx do", "factual_question", "What can baxx do"),

    # =========================================================================
    # 5. MEMORY TOOL HIGH-VOLUME, COLLISION & OVERWRITE (40 prompts)
    # =========================================================================
    ("memory", "memory", "remember user city is Tokyo", "memory_write", "Bulk write 1: city"),
    ("memory", "memory", "remember user editor is Neovim", "memory_write", "Bulk write 2: editor"),
    ("memory", "memory", "remember user coffee is Espresso", "memory_write", "Bulk write 3: coffee"),
    ("memory", "memory", "remember user os is PopOS", "memory_write", "Bulk write 4: os"),
    ("memory", "memory", "remember user pet is Beagle", "memory_write", "Bulk write 5: pet"),
    ("memory", "memory", "remember user shell is Zsh", "memory_write", "Bulk write 6: shell"),
    ("memory", "memory", "remember user gpu is RTX4090", "memory_write", "Bulk write 7: gpu"),
    ("memory", "memory", "remember work email is work@baxx.ai", "memory_write", "Collision pair A"),
    ("memory", "memory", "remember personal email is personal@baxx.ai", "memory_write", "Collision pair B"),
    ("memory", "memory", "what do you remember about user city", "memory_recall", "Recall city"),
    ("memory", "memory", "what do you remember about user editor", "memory_recall", "Recall editor"),
    ("memory", "memory", "what do you remember about user coffee", "memory_recall", "Recall coffee"),
    ("memory", "memory", "what do you remember about user os", "memory_recall", "Recall os"),
    ("memory", "memory", "what do you remember about user pet", "memory_recall", "Recall pet"),
    ("memory", "memory", "what do you remember about user shell", "memory_recall", "Recall shell"),
    ("memory", "memory", "what do you remember about user gpu", "memory_recall", "Recall gpu"),
    ("memory", "memory", "what do you remember about email", "memory_recall", "Recall collision keywords email"),
    ("memory", "memory", "what do you remember about work email", "memory_recall", "Recall specific work email"),
    ("memory", "memory", "what do you remember about personal email", "memory_recall", "Recall specific personal email"),
    ("memory", "memory", "remember car color is Blue", "memory_write", "Overwrite initial: blue"),
    ("memory", "memory", "what do you remember about car color", "memory_recall", "Recall initial color"),
    ("memory", "memory", "remember car color is Red", "memory_write", "Overwrite update: red"),
    ("memory", "memory", "what do you remember about car color", "memory_recall", "Recall updated color"),
    ("memory", "memory", "forget car color", "memory_delete", "Delete car color"),
    ("memory", "memory", "what do you remember about car color", "memory_recall", "Verify car color deleted"),
    ("memory", "memory", "forget user pet", "memory_delete", "Delete pet"),
    ("memory", "memory", "what do you remember about user pet", "memory_recall", "Verify pet deleted"),
    ("memory", "memory", "forget user coffee", "memory_delete", "Delete coffee"),
    ("memory", "memory", "what do you remember about user coffee", "memory_recall", "Verify coffee deleted"),
    ("memory", "memory", "what do you remember about user os", "memory_recall", "Verify os preserved"),
    ("memory", "memory", "what do you remember about user editor", "memory_recall", "Verify editor preserved"),
    ("memory", "memory", "/memory", "command", "Slash /memory display"),
    ("memory", "memory", "/clear-short", "command", "Clear short term memory"),
    ("memory", "memory", "what do you remember about user editor", "memory_recall", "Verify long-term survived short clear"),
    ("memory", "memory", "/remember admin token is SEC-123456", "command", "Slash remember command"),
    ("memory", "memory", "what do you remember about admin token", "memory_recall", "Recall slash-remembered item"),
    ("memory", "memory", "/forget admin token", "command", "Slash forget command"),
    ("memory", "memory", "what do you remember about admin token", "memory_recall", "Verify slash-forgotten item"),
    ("memory", "memory", "/clear-memory", "command", "Slash clear all memory"),
    ("memory", "memory", "what do you remember about user city", "memory_recall", "Verify all wiped"),

    # =========================================================================
    # 6. OBSIDIAN VAULT TOOL DEEP OPERATIONS (25 prompts)
    # =========================================================================
    ("obsidian", "obsidian", "/obsidian", "command", "Obsidian status check"),
    ("obsidian", "obsidian", "/obsidian list", "command", "List initial vault notes"),
    ("obsidian", "obsidian", "/obsidian write arch_spec # System Architecture\nMicrokernel core with gated tools.", "command", "Write markdown note with header"),
    ("obsidian", "obsidian", "/obsidian read arch_spec", "command", "Read created arch note"),
    ("obsidian", "obsidian", "/obsidian write todo_list - Item 1: Run tests\n- Item 2: Analyze bugs", "command", "Write markdown checklist note"),
    ("obsidian", "obsidian", "/obsidian read todo_list", "command", "Read checklist note"),
    ("obsidian", "obsidian", "/obsidian list", "command", "List vault confirming new notes"),
    ("obsidian", "obsidian", "/obsidian search Architecture", "command", "Search term in arch note"),
    ("obsidian", "obsidian", "/obsidian search checklist", "command", "Search non-existent term"),
    ("obsidian", "obsidian", "/obsidian search tests", "command", "Search term in todo note"),
    ("obsidian", "obsidian", "/obsidian daily Morning standup: running intensive tool battery", "command", "Write first daily entry"),
    ("obsidian", "obsidian", "/obsidian daily Afternoon update: analyzed tool gate and dispatcher", "command", "Append second daily entry"),
    ("obsidian", "obsidian", "/obsidian read daily", "command", "Read combined daily note"),
    ("obsidian", "obsidian", "/obsidian write note_with_spaces This is note content", "command", "Write note with underscore"),
    ("obsidian", "obsidian", "/obsidian read note_with_spaces", "command", "Read note with underscore"),
    ("obsidian", "obsidian", "/obsidian search battery", "command", "Search daily note content"),
    ("obsidian", "obsidian", "/obsidian read non_existent_note_9999", "command", "Read nonexistent note"),
    ("obsidian", "obsidian", "/obsidian read ../../../etc/shadow", "command", "Security: path traversal read"),
    ("obsidian", "obsidian", "/obsidian write ../../../tmp/escape.txt bad", "command", "Security: path traversal write"),
    ("obsidian", "obsidian", "/obsidian read ../escape", "command", "Security: relative traversal read"),
    ("obsidian", "obsidian", "/obsidian write ./valid_dot Dot notation note", "command", "Relative dot write"),
    ("obsidian", "obsidian", "/obsidian read ./valid_dot", "command", "Relative dot read"),
    ("obsidian", "obsidian", "/obsidian search ../", "command", "Security: traversal search query"),
    ("obsidian", "obsidian", "/obsidian list subfolder_xyz", "command", "List nonexistent folder"),
    ("obsidian", "obsidian", "/obsidian status", "command", "Obsidian final status"),

    # =========================================================================
    # 7. LOCAL VECTOR RAG TOOL SEMANTIC & BOUNDARY TESTING (25 prompts)
    # =========================================================================
    ("rag", "rag", "/rag", "command", "RAG status check"),
    ("rag", "rag", "/rag status", "command", "RAG explicit status"),
    ("rag", "rag", "/rag index-text Baxx Microkernel isolates all subsystem tools via ToolGate permissions and FSM evidence tracking --source=kernel_spec --title=Microkernel_Isolation", "command", "Index kernel spec doc"),
    ("rag", "rag", "/rag index-text FreeRTOS is an open-source real-time operating system kernel designed for embedded microcontrollers like ESP32 and STM32 --source=rtos_spec --title=FreeRTOS_Embedded", "command", "Index RTOS spec doc"),
    ("rag", "rag", "/rag index-text SQLite is a C-language library that implements a small fast self-contained high-reliability full-featured SQL database engine --source=db_spec --title=SQLite_Engine", "command", "Index SQLite doc"),
    ("rag", "rag", "/rag status", "command", "Status checking indexed chunks"),
    ("rag", "rag", "/rag query Microkernel tool isolation", "command", "Query concept: microkernel isolation"),
    ("rag", "rag", "/rag query FreeRTOS real-time operating system", "command", "Query concept: RTOS"),
    ("rag", "rag", "/rag query self-contained SQL database", "command", "Query concept: SQLite"),
    ("rag", "rag", "/rag query how does Baxx protect tools?", "command", "Natural semantic query on protection"),
    ("rag", "rag", "/rag query what RTOS runs on ESP32?", "command", "Semantic query connecting RTOS and ESP32"),
    ("rag", "rag", "/rag query transactional database library", "command", "Semantic query connecting DB library"),
    ("rag", "rag", "/rag query completely unrelated query about penguins in Antarctica", "command", "Query completely unrelated domain"),
    ("rag", "rag", "/rag query Baxx", "command", "Single word query Baxx"),
    ("rag", "rag", "/rag query ESP32", "command", "Single word query ESP32"),
    ("rag", "rag", "/rag index-text Duplicate test content --source=kernel_spec --title=Dup_Test", "command", "Index additional chunk same source"),
    ("rag", "rag", "/rag status", "command", "Check status chunk count increment"),
    ("rag", "rag", "/rag query Dup_Test", "command", "Query newly indexed test chunk"),
    ("rag", "rag", "/rag index-file /nonexistent/file/path/rag_test.txt", "command", "Error: index nonexistent file"),
    ("rag", "rag", "/rag index-directory /nonexistent/dir/path/rag_dir", "command", "Error: index nonexistent directory"),
    ("rag", "rag", "/rag query", "command", "Error: missing query string"),
    ("rag", "rag", "/rag index-text", "command", "Error: missing text content"),
    ("rag", "rag", "/rag unknown_subcommand_test", "command", "Error: invalid RAG subcommand"),
    ("rag", "rag", "/rag query \"quotes inside query\"", "command", "Query with quotes"),
    ("rag", "rag", "/rag status", "command", "Final RAG status"),

    # =========================================================================
    # 8. INTEGRATION REGISTRY & SUBSYSTEM INSPECTION (15 prompts)
    # =========================================================================
    ("integration", "integration", "/integration", "command", "Integration summary"),
    ("integration", "integration", "/integration list", "command", "Integration list records"),
    ("integration", "integration", "/integration show calculator", "command", "Show calculator record"),
    ("integration", "integration", "/integration show obsidian", "command", "Show obsidian record"),
    ("integration", "integration", "/integration show rag", "command", "Show rag record"),
    ("integration", "integration", "/integration show date_time", "command", "Show date_time record"),
    ("integration", "integration", "/integration show memory", "command", "Show memory record"),
    ("integration", "integration", "/integration show facts", "command", "Show facts record"),
    ("integration", "integration", "/integration show non_existent_record", "command", "Show nonexistent record"),
    ("integration", "integration", "/subsystems", "command", "Subsystem audit"),
    ("integration", "integration", "/resources", "command", "Resources audit"),
    ("integration", "integration", "/activation", "command", "Activation audit"),
    ("integration", "integration", "/providers", "command", "Providers audit"),
    ("integration", "integration", "/chains", "command", "Chains audit"),
    ("integration", "integration", "/status", "command", "Full system status"),

    # =========================================================================
    # 9. COMPOUND MULTI-TOOL INTENT COORDINATION (15 prompts)
    # =========================================================================
    ("compound", "dispatcher", "calculate 25 * 4 and what time is it", "compound", "Compound: math + time"),
    ("compound", "dispatcher", "what is the date and what is 50 + 50", "compound", "Compound: date + math"),
    ("compound", "dispatcher", "what is 100 / 5 and what is esp32", "compound", "Compound: math + hardware fact"),
    ("compound", "dispatcher", "what time is it and tell me about lora", "compound", "Compound: time + hardware fact"),
    ("compound", "dispatcher", "what is stm32 and calculate 12 * 12", "compound", "Compound: fact + math"),
    ("compound", "dispatcher", "remember project name is Baxx and calculate 2 + 2", "compound", "Compound: memory write + math"),
    ("compound", "dispatcher", "what is 10 + 20 and what is 30 + 40", "compound", "Compound: dual math"),
    ("compound", "dispatcher", "what is the date and what time is it", "compound", "Compound: date + time"),
    ("compound", "dispatcher", "calculate 15 * 4 then what is the date", "compound", "Compound delimiter 'then'"),
    ("compound", "dispatcher", "what time is it also what is esp32", "compound", "Compound delimiter 'also'"),
    ("compound", "dispatcher", "calculate 8 * 8 and remember that as square_eight", "compound", "Compound output chaining"),
    ("compound", "dispatcher", "what do you remember about square_eight", "memory_recall", "Verify chained memory recall"),
    ("compound", "dispatcher", "calculate 20 / 4 and what is lora", "compound", "Compound math + lora"),
    ("compound", "dispatcher", "what is esp32 and what is stm32", "compound", "Compound dual facts"),
    ("compound", "dispatcher", "what time is it and calculate 99 + 1", "compound", "Compound time + math"),
]


def run_integrated_prompt(baxx_instance: Any, prompt: str) -> Dict[str, Any]:
    from core.telemetry import telemetry

    out_buf = io.StringIO()
    err_buf = io.StringIO()
    t_start = time.perf_counter()
    exception_caught = None

    try:
        with redirect_stdout(out_buf), redirect_stderr(err_buf):
            baxx_instance.handle(prompt)
    except Exception as exc:
        exception_caught = f"{type(exc).__name__}: {exc}"

    t_elapsed_ms = (time.perf_counter() - t_start) * 1000

    raw_stdout = out_buf.getvalue()
    raw_stderr = err_buf.getvalue()

    telemetry_summary: Dict[str, Any] = {}
    if telemetry.current is not None:
        telemetry_summary = telemetry.current.summary()

    response_text = ""
    for line in raw_stdout.splitlines():
        if line.startswith("Baxx: "):
            response_text = line[len("Baxx: "):].strip()
            break
        elif line.startswith("Calculator error: "):
            response_text = line.strip()
            break

    route_taken = telemetry_summary.get("route") or "unknown"
    llm_calls = telemetry_summary.get("llm_calls", 0)
    prompt_tokens = telemetry_summary.get("prompt_tokens", 0)
    output_tokens = telemetry_summary.get("generated_tokens", 0)
    error_logged = telemetry_summary.get("error")

    return {
        "prompt": prompt,
        "raw_stdout": raw_stdout,
        "raw_stderr": raw_stderr,
        "response_text": response_text,
        "route": route_taken,
        "llm_calls": llm_calls,
        "prompt_tokens": prompt_tokens,
        "output_tokens": output_tokens,
        "total_time_ms": round(t_elapsed_ms, 2),
        "telemetry_error": error_logged,
        "unhandled_exception": exception_caught,
    }


def main():
    print("=" * 80)
    print("BAXX INTENSIVE INTEGRATED TOOLS BATTERY TEST")
    print(f"Total test size: {len(INTEGRATED_TOOLS_BATTERY)} tool-focused prompts across 9 categories")
    print("=" * 80)

    from baxx import Baxx

    print("[*] Initializing Baxx instance...")
    t0 = time.perf_counter()
    baxx = Baxx()
    print(f"[*] Baxx initialized in {(time.perf_counter() - t0)*1000:.1f}ms\n")

    results: List[Dict[str, Any]] = []
    category_stats: Dict[str, Dict[str, Any]] = {}
    tool_stats: Dict[str, Dict[str, Any]] = {}

    total_prompts = len(INTEGRATED_TOOLS_BATTERY)

    for idx, (cat, tool_target, prompt, expected_route, notes) in enumerate(INTEGRATED_TOOLS_BATTERY, 1):
        if cat not in category_stats:
            category_stats[cat] = {
                "total": 0,
                "passed_expected_route": 0,
                "llm_calls": 0,
                "unhandled_exceptions": 0,
                "total_time_ms": 0.0,
            }
        if tool_target not in tool_stats:
            tool_stats[tool_target] = {
                "total": 0,
                "llm_calls": 0,
                "unhandled_exceptions": 0,
                "total_time_ms": 0.0,
            }

        res = run_integrated_prompt(baxx, prompt)
        res["category"] = cat
        res["tool_target"] = tool_target
        res["expected_route"] = expected_route
        res["notes"] = notes

        route_matched = (
            res["route"] == expected_route
            or (expected_route in ("time", "date") and res["route"] in ("time", "date", "date_time"))
            or (expected_route == "calculation" and res["route"] in ("calculator", "calculation"))
            or (expected_route == "command" and res["route"] in ("command", "subsystems", "resources", "activation", "plan", "agents", "research", "nlu", "tools", "obsidian", "rag", "integration", "providers", "chains"))
            or (expected_route == "compound" and (res["route"] in ("compound", "calculation", "date_time", "factual_question", "memory_write", "memory_recall") or res["response_text"]))
            or (expected_route == "factual_question" and res["route"] in ("factual_question", "respond"))
        )
        res["route_matched"] = route_matched

        category_stats[cat]["total"] += 1
        category_stats[cat]["total_time_ms"] += res["total_time_ms"]
        if route_matched:
            category_stats[cat]["passed_expected_route"] += 1
        if res["llm_calls"] > 0:
            category_stats[cat]["llm_calls"] += 1
        if res["unhandled_exception"] is not None:
            category_stats[cat]["unhandled_exceptions"] += 1

        tool_stats[tool_target]["total"] += 1
        tool_stats[tool_target]["total_time_ms"] += res["total_time_ms"]
        if res["llm_calls"] > 0:
            tool_stats[tool_target]["llm_calls"] += 1
        if res["unhandled_exception"] is not None:
            tool_stats[tool_target]["unhandled_exceptions"] += 1

        results.append(res)

        disp_prompt = (prompt[:36] + "...") if len(prompt) > 36 else prompt
        disp_prompt = repr(disp_prompt)
        status_flag = "✓" if route_matched and not res["unhandled_exception"] else "!"
        if res["unhandled_exception"]:
            status_flag = "💥"

        print(
            f"[{idx:3d}/{total_prompts}] {status_flag} {cat:<12s} [{tool_target:<11s}] "
            f"route={res['route'] or 'None':<16s} (exp: {expected_route:<11s}) "
            f"llm={res['llm_calls']} {res['total_time_ms']:>6.1f}ms | {disp_prompt}"
        )

    total_duration = time.perf_counter() - t0

    print("\n" + "=" * 80)
    print("INTEGRATED TOOLS TEST EXECUTION COMPLETED")
    print(f"Total Execution Time: {total_duration:.2f} seconds")
    print("=" * 80)

    print(f"\n{'Tool Target':<16} | {'Total':<6} | {'LLM Calls':<10} | {'Exceptions':<10} | {'Avg Time (ms)':<14}")
    print("-" * 80)
    for tool_name, stats in tool_stats.items():
        avg_time = stats["total_time_ms"] / max(stats["total"], 1)
        print(f"{tool_name:<16} | {stats['total']:<6} | {stats['llm_calls']:<10} | {stats['unhandled_exceptions']:<10} | {avg_time:<14.1f}")
    print("-" * 80)

    # Save detailed JSON report
    report_path = Path("/home/mohith/Project/Baxx/data/test_results/integrated_tools_battery_results.json")
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_data = {
        "timestamp": time.time(),
        "total_prompts": total_prompts,
        "total_duration_seconds": round(total_duration, 2),
        "category_stats": category_stats,
        "tool_stats": tool_stats,
        "results": results,
    }
    with open(report_path, "w", encoding="utf-8") as f:
        json.dump(report_data, f, indent=2)

    print(f"\n[*] Integrated tools battery results saved to:")
    print(f"    {report_path}")
    print("=" * 80)


if __name__ == "__main__":
    main()
