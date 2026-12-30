from __future__ import annotations

import re


class SpacyLayer:
    """
    Compatibility entity layer for Baxx.

    The class name/API are intentionally kept as SpacyLayer so the rest
    of the NLU pipeline does not need to change.

    spaCy/EntityRuler was previously used here, but its first extraction
    incurred ~1.9 s of cold-start latency. Baxx currently needs only a
    small fixed set of hardware/protocol/platform/device entities, so
    deterministic precompiled regex matching is sufficient.
    """

    PATTERNS = (
        # MCU
        ("MCU", "Raspberry Pi Pico"),
        ("MCU", "Pico 2W"),
        ("MCU", "ESP8266"),
        ("MCU", "ESP32"),
        ("MCU", "STM32"),
        ("MCU", "Arduino"),

        # Protocol
        ("PROTOCOL", "RS485"),
        ("PROTOCOL", "Bluetooth"),
        ("PROTOCOL", "Wi-Fi"),
        ("PROTOCOL", "WiFi"),
        ("PROTOCOL", "I2C"),
        ("PROTOCOL", "UART"),
        ("PROTOCOL", "SPI"),
        ("PROTOCOL", "LoRa"),
        ("PROTOCOL", "BLE"),
        ("PROTOCOL", "CAN"),
        ("PROTOCOL", "MQTT"),

        # Language
        ("LANGUAGE", "C++"),
        ("LANGUAGE", "Verilog"),
        ("LANGUAGE", "Python"),
        ("LANGUAGE", "VHDL"),
        ("LANGUAGE", "C"),

        # Platform
        ("PLATFORM", "Raspberry Pi"),
        ("PLATFORM", "Buildroot"),
        ("PLATFORM", "Linux"),
        ("PLATFORM", "WSL"),
        ("PLATFORM", "Termux"),

        # Device
        ("DEVICE", "swarm robot"),
        ("DEVICE", "music player"),
        ("DEVICE", "robot"),
        ("DEVICE", "phone"),
    )

    def __init__(self) -> None:
        # Compile once when the module/class is instantiated.
        # Custom boundaries work for terms such as C++.
        self._patterns = tuple(
            (
                label,
                term,
                re.compile(
                    rf"(?<![A-Za-z0-9_]){re.escape(term)}(?![A-Za-z0-9_])",
                    re.IGNORECASE,
                ),
            )
            for label, term in self.PATTERNS
        )

    def extract(self, text: str) -> list[dict]:
        if not text:
            return []

        matches: list[tuple[int, int, str, str]] = []

        for label, _term, pattern in self._patterns:
            for match in pattern.finditer(text):
                matches.append(
                    (
                        match.start(),
                        match.end(),
                        label,
                        match.group(0),
                    )
                )

        # Prefer:
        # 1. earliest position
        # 2. longer entity when two entities begin at the same position
        matches.sort(
            key=lambda item: (
                item[0],
                -(item[1] - item[0]),
            )
        )

        selected: list[tuple[int, int, str, str]] = []

        for candidate in matches:
            start, end, label, value = candidate

            # Prevent overlapping entities.
            overlap = False
            for old_start, old_end, _, _ in selected:
                if start < old_end and end > old_start:
                    overlap = True
                    break

            if not overlap:
                selected.append(candidate)

        selected.sort(key=lambda item: item[0])

        return [
            {
                "text": value,
                "label": label,
                "start": start,
                "end": end,
            }
            for start, end, label, value in selected
        ]


# Singleton entity layer.
# Keeps the same API expected by canonicalizer.py while avoiding
# repeated regex compilation.
_LAYER = None


def get_spacy_layer() -> SpacyLayer:
    global _LAYER

    if _LAYER is None:
        _LAYER = SpacyLayer()

    return _LAYER
