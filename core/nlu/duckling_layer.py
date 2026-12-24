import json
import os
import urllib.parse
import urllib.request


class DucklingLayer:

    def __init__(
        self,
        url: str | None = None,
        timeout: float = 0.15,
    ):
        self.url = (
            url
            or os.getenv(
                "BAXX_DUCKLING_URL",
                "http://127.0.0.1:8000/parse",
            )
        )

        self.timeout = timeout

        self.enabled = (
            os.getenv(
                "BAXX_DUCKLING_ENABLED",
                "0",
            ).lower()
            in {"1", "true", "yes"}
        )

    def parse(
        self,
        text: str,
        locale: str = "en_US",
    ) -> list[dict]:

        if not self.enabled:
            return []

        payload = urllib.parse.urlencode(
            {
                "locale": locale,
                "text": text,
            }
        ).encode()

        request = urllib.request.Request(
            self.url,
            data=payload,
            method="POST",
        )

        try:

            with urllib.request.urlopen(
                request,
                timeout=self.timeout,
            ) as response:

                raw = response.read().decode(
                    "utf-8"
                )

            data = json.loads(raw)

            if isinstance(data, list):
                return data

            return []

        except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError, LookupError, ArithmeticError, UnicodeError, SyntaxError):
            # Duckling is an optional accelerator.
            # Never break Baxx if it is unavailable.
            return []
