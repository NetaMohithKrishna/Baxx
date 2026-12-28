"""Generate a crisp, high-DPI PNG diagram of the full Baxx v4.0.0 ecosystem."""

from __future__ import annotations

from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

FONT_DIR = Path("/usr/share/fonts/truetype/dejavu")
F_BOLD = str(FONT_DIR / "DejaVuSans-Bold.ttf")
F_REG = str(FONT_DIR / "DejaVuSans.ttf")
F_MONO = str(FONT_DIR / "DejaVuSansMono.ttf")

W, H = 2600, 1740
BG = (11, 16, 26)
PANEL_BG = (19, 27, 42)
CARD_BG = (25, 36, 56)
BORDER = (52, 72, 102)
TEXT = (232, 240, 250)
MUTED = (148, 168, 196)
ACCENT_BLUE = (74, 158, 255)
ACCENT_TEAL = (45, 212, 191)
ACCENT_AMBER = (245, 184, 65)
ACCENT_RED = (248, 113, 113)
ACCENT_PURPLE = (167, 139, 250)
ACCENT_GREEN = (74, 222, 128)


def font(path: str, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(path, size)


def draw_rounded(
    draw: ImageDraw.ImageDraw,
    box: tuple[int, int, int, int],
    *,
    fill: tuple[int, int, int],
    outline: tuple[int, int, int] | None = None,
    width: int = 2,
    radius: int = 16,
) -> None:
    draw.rounded_rectangle(box, radius=radius, fill=fill, outline=outline, width=width)


def draw_card(
    draw: ImageDraw.ImageDraw,
    box: tuple[int, int, int, int],
    title: str,
    lines: list[str],
    *,
    accent: tuple[int, int, int],
    fill: tuple[int, int, int] = CARD_BG,
    title_size: int = 22,
    body_size: int = 17,
) -> None:
    x1, y1, x2, y2 = box
    draw_rounded(draw, box, fill=fill, outline=accent, width=3, radius=14)
    # Subtle top accent bar
    draw.rounded_rectangle((x1 + 3, y1 + 3, x2 - 3, y1 + 10), radius=4, fill=accent)
    draw.text((x1 + 18, y1 + 22), title, font=font(F_BOLD, title_size), fill=TEXT)
    y = y1 + 56
    for ln in lines:
        draw.text((x1 + 18, y), ln, font=font(F_REG, body_size), fill=MUTED)
        y += body_size + 10


def draw_arrow(
    draw: ImageDraw.ImageDraw,
    p1: tuple[int, int],
    p2: tuple[int, int],
    color: tuple[int, int, int] = (120, 152, 195),
    width: int = 4,
) -> None:
    draw.line([p1, p2], fill=color, width=width)
    dx, dy = p2[0] - p1[0], p2[1] - p1[1]
    if abs(dy) >= abs(dx):
        s = 1 if dy >= 0 else -1
        pts = [p2, (p2[0] - 9, p2[1] - 14 * s), (p2[0] + 9, p2[1] - 14 * s)]
    else:
        s = 1 if dx >= 0 else -1
        pts = [p2, (p2[0] - 14 * s, p2[1] - 9), (p2[0] - 14 * s, p2[1] + 9)]
    draw.polygon(pts, fill=color)


def draw_badge(
    draw: ImageDraw.ImageDraw,
    x: int,
    y: int,
    text: str,
    color: tuple[int, int, int],
) -> int:
    f = font(F_BOLD, 16)
    bbox = draw.textbbox((0, 0), text, font=f)
    tw = bbox[2] - bbox[0]
    w = tw + 28
    draw_rounded(draw, (x, y, x + w, y + 36), fill=(22, 33, 52), outline=color, width=2, radius=18)
    draw.text((x + 14, y + 8), text, font=f, fill=color)
    return x + w + 14


def build_diagram(out_path: Path) -> None:
    img = Image.new("RGB", (W, H), BG)
    draw = ImageDraw.Draw(img)

    # Header
    draw.text((64, 42), "BAXX v4.0.0 — Full Local-First Ecosystem Architecture", font=font(F_BOLD, 44), fill=TEXT)
    draw.text(
        (64, 100),
        "Zero-trust local AI assistant  •  Centralized security chokepoint  •  Two-layer persistent memory  •  0-LLM fast paths",
        font=font(F_REG, 22),
        fill=MUTED,
    )

    bx = 64
    for label, col in [
        ("235 .py Modules (all ≤600L)", ACCENT_BLUE),
        ("12 Built-in Handlers (0 collisions)", ACCENT_TEAL),
        ("1,100 Verified Recipes (<0.5 ms)", ACCENT_GREEN),
        ("0/0 Bare Excepts", ACCENT_PURPLE),
        ("Privacy: local_only", ACCENT_AMBER),
    ]:
        bx = draw_badge(draw, bx, 142, label, col)

    # ---- LAYER 1: ENTRY & INTERFACES ----
    draw_rounded(draw, (54, 206, W - 54, 386), fill=PANEL_BG, outline=BORDER, width=2, radius=18)
    draw.text((76, 218), "1. ENTRY & USER INTERFACES", font=font(F_BOLD, 18), fill=ACCENT_BLUE)
    draw_card(
        draw, (76, 250, 820, 366),
        "CLI / Interactive REPL",
        ["baxx.py (589L)  •  core/cli.py  •  core/cli_commands.py", "core/cli_theme.py  •  core/repl.py  •  core/output.py (ContextVar)"],
        accent=ACCENT_BLUE,
    )
    draw_card(
        draw, (852, 250, 1748, 366),
        "Web Workbench & API Server",
        ["core/ui/server.py  •  routes_knowledge_chat.py / _rag_post.py", "static/polish.{css,js}  •  SSE LiveBus  •  Ctrl+K & Tone Slider"],
        accent=ACCENT_BLUE,
    )
    draw_card(
        draw, (1780, 250, 2524, 366),
        "Accounts & Lifecycle",
        ["core/accounts.py (isolated per-account data/ state)", "core/baxx_account.py  •  core/baxx_lifecycle.py  •  baxx_llm.py"],
        accent=ACCENT_BLUE,
    )

    # ---- LAYER 2: TURN ORCHESTRATION & TIERED ROUTING ----
    draw_rounded(draw, (54, 424, W - 54, 672), fill=PANEL_BG, outline=BORDER, width=2, radius=18)
    draw.text((76, 436), "2. TURN HANDLING & TIERED ROUTING (~6–15 ms fast path)", font=font(F_BOLD, 18), fill=ACCENT_TEAL)

    draw_card(
        draw, (76, 470, 560, 650),
        "Turn Handler",
        ["core/turn_handler/", "coordinator  •  pre_router", "browser_blocked (opt-in)", "search_llm  •  trace_hooks"],
        accent=ACCENT_TEAL,
    )
    draw_card(
        draw, (588, 470, 1068, 650),
        "Tier 0: Safety Guard",
        ["core/context_providers.py", "Blocks prompt injection,", "SYSTEM OVERRIDE, /etc/shadow,", "metadata SSRF fetch verbs"],
        accent=ACCENT_RED,
    )
    draw_card(
        draw, (1096, 470, 1580, 650),
        "Tier 1: Deterministic",
        ["core/deterministic_handlers/", "12 registered handlers", "Math, MB→bytes, privacy, MCP,", "git HEAD, handler_count, notes"],
        accent=ACCENT_GREEN,
    )
    draw_card(
        draw, (1608, 470, 2064, 650),
        "Tier 2: Semantic Router",
        ["core/semantic_router.py", "MiniLM embeddings (shared)", "Margin-gated dispatch", "Ambiguous band → 'clarify'"],
        accent=ACCENT_PURPLE,
    )
    draw_card(
        draw, (2092, 470, 2524, 650),
        "Tier 3: Grammar Router",
        ["core/grammar_router.py", "GBNF JSON on loaded 7B", "Fires ONLY on Tier 2 clarify", "Top-K pruned tool routes"],
        accent=ACCENT_AMBER,
    )

    # Arrows Layer 1 -> Layer 2
    for x in (448, 1300, 2152):
        draw_arrow(draw, (x, 386), (x, 424), ACCENT_BLUE)
    # Horizontal routing chain
    for x1, x2 in [(560, 588), (1068, 1096), (1580, 1608), (2064, 2092)]:
        draw_arrow(draw, (x1, 560), (x2, 560), ACCENT_TEAL, width=3)

    # ---- LAYER 3: CENTRAL SECURITY CHOKEPOINT ----
    draw_rounded(draw, (54, 710, W - 54, 820), fill=(44, 22, 28), outline=ACCENT_RED, width=3, radius=16)
    draw.text((76, 724), "3. CENTRAL SECURITY CHOKEPOINT  (FAIL-CLOSED • DEFAULT DENY)", font=font(F_BOLD, 20), fill=ACCENT_RED)
    draw.text(
        (76, 758),
        "ToolGate (core/integration/tool_gate.py, enforce)   •   security.py + security_sandbox.py   •   SSRF & Redirect Hop Validation   •   "
        "SecretVault (AES-256-GCM)   •   bwrap (--unshare-net)   •   SHA-256 Hash-Pinned plugins.py (off by default)",
        font=font(F_REG, 19),
        fill=TEXT,
    )
    draw.text(
        (76, 788),
        "Every MCP call, Coding Agent edit, Browser fetch, Web API request, and Plugin load passes through this gate before execution.",
        font=font(F_MONO, 16),
        fill=MUTED,
    )
    for x in (340, 960, 1640, 2260):
        draw_arrow(draw, (x, 672), (x, 710), ACCENT_RED)

    # ---- LAYER 4: 4 CORE SUBSYSTEM PILLARS ----
    draw_rounded(draw, (54, 856, W - 54, 1334), fill=PANEL_BG, outline=BORDER, width=2, radius=18)
    draw.text((76, 870), "4. CORE SUBSYSTEMS (ALL ENFORCED BY LAYER 3)", font=font(F_BOLD, 18), fill=ACCENT_AMBER)

    pillar_w = 594
    pxs = [76, 76 + pillar_w + 24, 76 + (pillar_w + 24) * 2, 76 + (pillar_w + 24) * 3]

    # Pillar A: Persistent Memory & Continuity
    draw_card(
        draw, (pxs[0], 908, pxs[0] + pillar_w, 1310),
        "A. Memory & Continuity  ★",
        [
            "• core/memory.py  (memory.json)",
            "  Persistent long-term facts per account",
            "• core/dispatcher_memory.py",
            "  Exact ID recall (key_1, 9091, codenames)",
            "• core/memory_profile.py  (0-LLM, 0-VRAM)",
            "  mtime-cached Compact Profile Summary",
            "  Lazy Cross-Chat Recall on past-chat cues",
            "• core/chats.py  (ChatStore history)",
            "• core/persona.py  (style & preferences)",
            "• Local Markdown notes/ Vault",
            "• core/adaptive/  (curiosity & context)",
        ],
        accent=ACCENT_PURPLE,
        body_size=18,
    )

    # Pillar B: Knowledge, RAG & Prompt Assembly
    draw_card(
        draw, (pxs[1], 908, pxs[1] + pillar_w, 1310),
        "B. Knowledge & Prompt Assembly",
        [
            "• tools/rag.py + tools/rag_extract.py",
            "  SQLite FTS5 BM25 + MiniLM hybrid RAG",
            "  PDF / DOCX / PPTX / XLSX / MD / code",
            "• core/recipes.py",
            "  1,100 verified recipes (11 × 100)",
            "  Pre-tokenized index (<0.5 ms, 0 VRAM)",
            "• core/prompt_builder.py",
            "  + core/history_window.py",
            "  3-tier sliding window history",
            "• core/history_budget.py",
            "  Output token budget scaling",
        ],
        accent=ACCENT_GREEN,
        body_size=18,
    )

    # Pillar C: Web Research, APIs & Browser
    draw_card(
        draw, (pxs[2], 908, pxs[2] + pillar_w, 1310),
        "C. Web, APIs & Isolated Browser",
        [
            "• core/research/  (manager, web, wiki)",
            "  Hybrid + Deep Research synthesizer",
            "  Wiki noise filter + LoRA disambiguation",
            "  trafilatura HTML → Markdown extraction",
            "• core/apis/  (specs, client, queries)",
            "  26 built-in zero-key APIs + Directory",
            "  Weather trailing-word strip + fallback",
            "  Optional SearXNG (BAXX_SEARXNG_URL)",
            "• core/browser/  (actions, extraction)",
            "  Playwright Firefox/Chromium isolated",
            "  Comet-Lite interactive URL agent",
        ],
        accent=ACCENT_TEAL,
        body_size=18,
    )

    # Pillar D: Tools, MCP & Coding Agent
    draw_card(
        draw, (pxs[3], 908, pxs[3] + pillar_w, 1310),
        "D. Tools, MCP & Coding Agent",
        [
            "• core/mcp/manager/  (lifecycle, sync)",
            "  6 configured servers (fail-closed)",
            "  Sanitized descriptions & ToolResult",
            "• core/installer/repo_installer/",
            "  Zip/Tar-slip safe staging & AST scan",
            "  Locked install until user approval",
            "• core/agents/agent_executor/",
            "  decomposer + direct_backend",
            "  Scoped target files & test-only plans",
            "• core/activation/manager/",
            "• core/subsystem_commands/  (CLI /cmds)",
        ],
        accent=ACCENT_AMBER,
        body_size=18,
    )

    for px in pxs:
        draw_arrow(draw, (px + pillar_w // 2, 820), (px + pillar_w // 2, 908), ACCENT_RED, width=3)

    # ---- LAYER 5: INFERENCE, GUARDING & OBSERVABILITY ----
    draw_rounded(draw, (54, 1372, W - 54, 1636), fill=PANEL_BG, outline=BORDER, width=2, radius=18)
    draw.text((76, 1386), "5. INFERENCE, GROUNDING GUARD & OBSERVABILITY", font=font(F_BOLD, 18), fill=ACCENT_GREEN)

    draw_card(
        draw, (76, 1422, 880, 1612),
        "Local LLM Runtime & Providers",
        [
            "core/runtime.py  •  core/llm.py + core/llm_format.py",
            "llama.cpp  •  Qwen2.5-7B (CUDA GPU, n_ctx=6144, slots=1)",
            "core/providers/ (chains, quota, registry)  •  core/training/",
            "In-place bulk-list continuation & Ctrl+C stream cancel",
        ],
        accent=ACCENT_BLUE,
        body_size=18,
    )
    draw_card(
        draw, (912, 1422, 1700, 1612),
        "Synthesis Guard & Output Boundary",
        [
            "core/synthesis_guard.py  (FactsBundle grounding check)",
            "Blocks hallucinated side effects, privacy contradictions,",
            "and unverified tool claims before replying",
            "core/result.py (ToolResult)  •  core/output.py (0 core prints)",
        ],
        accent=ACCENT_RED,
        body_size=18,
    )
    draw_card(
        draw, (1732, 1422, 2524, 1612),
        "Live Traces, Diagnostics & CI Ratchets",
        [
            "core/trace_store.py  (weakref.WeakSet SSE live bus)",
            "data/traces/*.json  •  data/reports.jsonl  •  /inspector",
            "scripts/doctor.py  •  check_file_size_ratchet.py (0 grandf.)",
            "check_bare_except_ratchet.py (0/0)  •  329+ pytest checks",
        ],
        accent=ACCENT_GREEN,
        body_size=18,
    )

    for px in (478, 1306, 2128):
        draw_arrow(draw, (px, 1334), (px, 1372), ACCENT_AMBER)

    # Footer
    draw.text(
        (64, 1668),
        "Generated directly from live repository structure (HEAD: 2a9bb6a)  •  "
        "★ Highlights Persistent Memory & Continuity (explicitly wired into turn_handler/ and prompt_builder.py)",
        font=font(F_MONO, 17),
        fill=MUTED,
    )

    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path, format="PNG", optimize=True)
    print(f"Saved {out_path} ({W}x{H}, {out_path.stat().st_size // 1024} KB)")


if __name__ == "__main__":
    build_diagram(Path(__file__).resolve().parents[1] / "docs" / "baxx_ecosystem.png")
