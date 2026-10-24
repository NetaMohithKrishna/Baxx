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
        "what is ", "what's ", "whats ",
        "tell me about ", "define ", "explain ",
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

    return FACTS.get(stripped)
