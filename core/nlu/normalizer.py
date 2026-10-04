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
    value = normalize(text)

    value = value.replace("plus", "+")
    value = value.replace("minus", "-")
    value = value.replace("times", "*")
    value = value.replace("multiplied by", "*")
    value = value.replace("divided by", "/")

    value = re.sub(
        r"\s+",
        " ",
        value,
    )

    return value.strip()
