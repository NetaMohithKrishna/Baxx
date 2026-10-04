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
}


def get_reference(text: str) -> str:
    lowered = text.lower()
    matches = []

    for keyword, fact in FACTS.items():
        if keyword in lowered:
            matches.append(fact)

    return "\n".join(matches)


def get_direct_answer(text: str):
    """Return a deterministic answer for a small set of exact facts."""

    normalized = " ".join(
        text.lower().strip().rstrip("?!.").split()
    )

    answers = {
        "what is an esp32":
            "ESP32 is a family of microcontrollers from Espressif Systems. "
            "Many variants provide Wi-Fi and Bluetooth, while CPU architecture "
            "and peripherals depend on the specific variant.",

        "what is esp32":
            "ESP32 is a family of microcontrollers from Espressif Systems. "
            "Many variants provide Wi-Fi and Bluetooth, while CPU architecture "
            "and peripherals depend on the specific variant.",

        "what is lora":
            "LoRa is a long-range, low-power wireless communication technology. "
            "LoRa radios are used for long-distance data communication.",

        "what is lo-ra":
            "LoRa is a long-range, low-power wireless communication technology. "
            "LoRa radios are used for long-distance data communication.",
    }

    return answers.get(normalized)
