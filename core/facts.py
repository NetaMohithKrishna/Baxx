"""Small trusted factual references for common hardware."""


FACTS = {
    "esp32": (
        "ESP32 is a family of microcontrollers from Espressif Systems. "
        "Many ESP32 variants provide Wi-Fi and Bluetooth connectivity. "
        "CPU architecture and exact peripherals depend on the specific ESP32 variant."
    ),

    "lora": (
        "LoRa is a long-range, low-power wireless communication technology. "
        "LoRa modules use LoRa radios for communication; LoRa itself is not a microcontroller."
    ),

    "stm32": (
        "STM32 is a family of 32-bit microcontrollers from STMicroelectronics. "
        "Many STM32 variants provide ARM Cortex-M cores with various peripherals. "
        "CPU architecture and exact peripherals depend on the specific STM32 variant."
    ),
}


BAXX_CAPABILITIES_INFO = (
    "I have the following built-in capabilities and tools:\n"
    "• Calculator: math calculations and expressions\n"
    "• Date & Time: current time and calendar date\n"
    "• Memory: remember, recall, and forget information\n"
    "• Hardware Facts: knowledge on ESP32, LoRa, STM32\n"
    "• Planner: multi-step compound intent planning (/plan)\n"
    "• Agents: autonomous coding & file-editing agent (automatic on coding tasks, or /agents)\n"
    "• Research: iterative local web & deep research (/research)\n"
    "• Obsidian: personal markdown notes & daily journal (/obsidian)\n"
    "• Local RAG: local SQLite vector database & document search (/rag)\n"
    "• MCP: external Model Context Protocol servers & tools (/mcp)\n"
    "• Web UI Installer: inspect .zip/.tar.gz Git repos & grant permissions (/ui)\n"
    "Use /tools to view registered capabilities, /help for commands, and /status for system state."
)


def is_capabilities_query(text: str) -> bool:
    """Return True when the user is asking about Baxx's tools, commands, or capabilities."""
    import re as _re

    lower = " ".join((text or "").lower().strip().split())
    if not lower:
        return False
    lower = _re.sub(r"\bu\b", "you", lower)
    lower = _re.sub(r"\bur\b", "your", lower)
    lower = _re.sub(r"\burself\b", "yourself", lower)

    direct_patterns = (
        r"^(?:what|which) tools (?:do you have|have you(?: got)?|do you|can i|can you use|can you|are associated with you|are integrated(?: right now)?|are active|are installed|do you support)\??$",
        r"^what (?:are )?tools (?:are )?(?:associated with|available to) you\??$",
        r"^what are your (?:tools|capabilities|plugins|integrations)\??$",
        r"^(?:list|show me|tell me) (?:your )?(?:tools|capabilities|plugins|integrations)\??$",
        r"^what (?:capabilities|plugins|integrations|commands) do you (?:have|support)\??$",
        r"^what (?:integrations|commands) do you support\??$",
        r"^what can (?:you|baxx) do\??$",
        r"^what are you (?:good at|capable of|best at|most confident in|designed for)\??$",
        r"^what can i ask you to build\??$",
        r"^how do i use your coding agent\??$",
        r"^what hardware do you know about\??$",
        r"^do you (?:have|use) (?:any )?(?:built-in tools|internet access|web search|(?:a )?(?:web )?browser|rag|an autonomous coding agent)\??$",
        r"^do you support multi-step tasks\??$",
        r"^(?:can you|are you able to|could you|would you be able to) (?:"
        r"create games|create a game|write code(?: for me)?|build apps|"
        r"make a desktop app|edit files(?: on my computer)?|run terminal commands|"
        r"browse(?: the web)?|search the (?:internet|web)|use (?:a |the )?browser(?: (?:for|to) (?:web )?search)?|"
        r"access (?:the )?(?:internet|web)|do math|calculate things|"
        r"remember things(?: for me)?|read my obsidian notes|search my documents|"
        r"use aider|run pytest|fix bugs(?: in my code)?|write python scripts|"
        r"generate html pages|help me with coding projects|do deep research|"
        r"access git|clone a repo|run python|tell the time|look up hardware facts|"
        r"help me debug c code|build a tool for me|write a script"
        r")\??$",
    )
    return any(_re.search(pat, lower) for pat in direct_patterns)


def get_reference(text: str) -> str:
    lowered = text.lower()
    matches = []

    for keyword, fact in FACTS.items():
        if keyword in lowered:
            matches.append(fact)

    return "\n".join(matches)


def get_direct_answer(text: str):
    """Return a deterministic answer for curated hardware facts.

    Strips common query phrasings (what is / tell me about / define / explain)
    and articles (a / an) before looking up in FACTS. Falls back to explicit
    overrides for misspelled entries.
    """

    normalized = " ".join(
        text.lower().strip().rstrip("?!.").split()
    )

    if is_capabilities_query(text):
        return BAXX_CAPABILITIES_INFO

    # Explicit overrides for misspellings / idiosyncratic phrasings
    explicit = {
        "what is lo-ra":
            "LoRa is a long-range, low-power wireless communication technology. "
            "LoRa radios are used for long-distance data communication.",
    }
    if normalized in explicit:
        return explicit[normalized]

    # Strip conversational prefixes
    stripped = normalized
    for prefix in (
        "tell me what is ", "do you know about ",
        "what is ", "what's ", "whats ",
        "tell me about ", "define ", "explain ",
        "specifications of ", "specifications for ",
        "specs of ", "specs for ", "info about ", "info on ",
    ):
        if stripped.startswith(prefix):
            stripped = stripped[len(prefix):].strip()
            break

    # Strip leading article
    if stripped.startswith("an "):
        stripped = stripped[3:]
    elif stripped.startswith("a "):
        stripped = stripped[2:]

    stripped = stripped.strip()

    # Strip suffix keywords
    for suffix in (
        " specifications", " specs", " specification",
        " features", " info", " information", " overview", " details",
    ):
        if stripped.endswith(suffix):
            stripped = stripped[:-len(suffix)].strip()
            break

    return FACTS.get(stripped)
