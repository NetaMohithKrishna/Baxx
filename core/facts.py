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
    "• Agents: autonomous coding feedback loop (/agents)\n"
    "• Research: iterative local deep research (/research)\n"
    "• Obsidian: personal markdown notes & daily journal (/obsidian)\n"
    "• Local RAG: local SQLite vector database & document search (/rag)\n"
    "Use /tools to view registered capabilities and /status for system state."
)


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

    # Explicit overrides for misspellings / idiosyncratic phrasings / self-awareness
    explicit = {
        "what is lo-ra":
            "LoRa is a long-range, low-power wireless communication technology. "
            "LoRa radios are used for long-distance data communication.",
        "what tools do you have": BAXX_CAPABILITIES_INFO,
        "what tools do you have?": BAXX_CAPABILITIES_INFO,
        "what are your tools": BAXX_CAPABILITIES_INFO,
        "what are your tools?": BAXX_CAPABILITIES_INFO,
        "list your tools": BAXX_CAPABILITIES_INFO,
        "list tools": BAXX_CAPABILITIES_INFO,
        "what can you do": BAXX_CAPABILITIES_INFO,
        "what can you do?": BAXX_CAPABILITIES_INFO,
        "what can baxx do": BAXX_CAPABILITIES_INFO,
        "what can baxx do?": BAXX_CAPABILITIES_INFO,
        "what capabilities do you have": BAXX_CAPABILITIES_INFO,
        "what capabilities do you have?": BAXX_CAPABILITIES_INFO,
        "what are your capabilities": BAXX_CAPABILITIES_INFO,
        "what are your capabilities?": BAXX_CAPABILITIES_INFO,
        "list your capabilities": BAXX_CAPABILITIES_INFO,
        "list capabilities": BAXX_CAPABILITIES_INFO,
    }
    if normalized in explicit:
        return explicit[normalized]

    # Strip conversational prefixes
    stripped = normalized
    for prefix in (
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
