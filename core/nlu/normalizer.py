import re
import unicodedata


_CONTRACTIONS = {
    "what's": "what is",
    "whats": "what is",
    "what're": "what are",
    "whatre": "what are",
    "who's": "who is",
    "whos": "who is",
    "where's": "where is",
    "wheres": "where is",
    "when's": "when is",
    "whens": "when is",
    "how's": "how is",
    "hows": "how is",
    "that's": "that is",
    "thats": "that is",
    "there's": "there is",
    "theres": "there is",
    "it's": "it is",
    "its": "it is",
    "i'm": "i am",
    "im": "i am",
    "you're": "you are",
    "youre": "you are",
    "they're": "they are",
    "theyre": "they are",
    "can't": "cannot",
    "cant": "cannot",
    "don't": "do not",
    "dont": "do not",
    "didn't": "did not",
    "didnt": "did not",
    "doesn't": "does not",
    "doesnt": "does not",
    "isn't": "is not",
    "isnt": "is not",
    "aren't": "are not",
    "arent": "are not",
    "wasn't": "was not",
    "wasnt": "was not",
    "weren't": "were not",
    "werent": "were not",
    "couldn't": "could not",
    "couldnt": "could not",
    "wouldn't": "would not",
    "wouldnt": "would not",
    "shouldn't": "should not",
    "shouldnt": "should not",
}


_SYMBOLS = str.maketrans(
    {
        "×": "*",
        "✕": "*",
        "✖": "*",
        "÷": "/",
        "−": "-",
        "–": "-",
        "—": "-",
        "“": '"',
        "”": '"',
        "‘": "'",
        "’": "'",
    }
)


def normalize(text: str) -> str:
    text = unicodedata.normalize(
        "NFKC",
        str(text),
    )

    text = text.translate(_SYMBOLS)

    text = text.strip().casefold()

    for source, target in _CONTRACTIONS.items():
        text = re.sub(
            rf"\b{re.escape(source)}\b",
            target,
            text,
        )

    text = re.sub(
        r"\s+",
        " ",
        text,
    ).strip()

    return text


def normalize_math(text: str) -> str:
    """Normalize unicode operators and math phrasing using word boundaries."""
    value = normalize(text)

    # Multi-argument phrasing before inline operator words
    phrasing_rules = (
        (r"\b(?:please\s+)?multiply\s+(-?\d+(?:\.\d+)?)\s+(?:by|times)\s+(-?\d+(?:\.\d+)?)\b", r"\1 * \2"),
        (r"\b(?:please\s+)?divide\s+(-?\d+(?:\.\d+)?)\s+by\s+(-?\d+(?:\.\d+)?)\b", r"\1 / \2"),
        (r"\b(?:please\s+)?add\s+(-?\d+(?:\.\d+)?)\s+(?:and|to)\s+(-?\d+(?:\.\d+)?)\b", r"\1 + \2"),
        (r"\b(?:please\s+)?subtract\s+(-?\d+(?:\.\d+)?)\s+from\s+(-?\d+(?:\.\d+)?)\b", r"\2 - \1"),
    )
    for pat, repl in phrasing_rules:
        value = re.sub(pat, repl, value, flags=re.IGNORECASE)

    inline_rules = (
        (r"\bmultiplied\s+by\b", "*"),
        (r"\bmultiply\s+by\b", "*"),
        (r"\bdivided\s+by\b", "/"),
        (r"\bdivide\s+by\b", "/"),
        (r"\btimes\b", "*"),
        (r"\bplus\b", "+"),
        (r"\bminus\b", "-"),
        (r"\bmodulo\b", "%"),
        (r"\^", "**"),
    )
    for pat, repl in inline_rules:
        value = re.sub(pat, repl, value, flags=re.IGNORECASE)

    value = re.sub(
        r"(\d+(?:\.\d+)?)\s*(?:%|percent)\s+(?:tip\s+on|tax\s+on|discount\s+on|of|on)\s+(\d+(?:\.\d+)?)",
        r"((\1 / 100) * \2)",
        value,
        flags=re.IGNORECASE,
    )
    value = re.sub(
        r"\b(?:the\s+)?square\s+root\s+of\s+(-?\d+(?:\.\d+)?)\b",
        r"((\1)**0.5)",
        value,
        flags=re.IGNORECASE,
    )
    value = re.sub(
        r"\bsqrt\s*\(\s*([^()]+)\s*\)",
        r"((\1)**0.5)",
        value,
        flags=re.IGNORECASE,
    )
    value = re.sub(r"\s+", " ", value)
    return value.strip()
