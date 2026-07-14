import re


def detect_intent(text):
    text = text.lower().strip()

    if any(word in text for word in ["date", "today"]):
        return "date"

    if "time" in text:
        return "time"

    if re.fullmatch(r"[0-9\.\+\-\*/\(\) ]+", text):
        return "calculator"

    if any(word in text for word in ["search", "google", "internet", "web"]):
        return "internet"

    if any(word in text for word in ["read file", "open file"]):
        return "files"

    return "llm"
