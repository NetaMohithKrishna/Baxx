from __future__ import annotations

from dataclasses import replace
from urllib.parse import urlparse

from .types import SearchResult


# Highest-trust domains for technical/current information.
TIER_1 = {
    "gov",
    "edu",
    "ietf.org",
    "rfc-editor.org",
    "w3.org",
    "nist.gov",
    "nasa.gov",
    "who.int",
    "docs.python.org",
    "developer.mozilla.org",
    "docs.github.com",
    "github.com",
    "wikipedia.org",
    "en.wikipedia.org",
}

# Academic/research & package-registry sources.
TIER_2 = {
    "ieee.org",
    "acm.org",
    "arxiv.org",
    "doi.org",
    "nature.com",
    "science.org",
    "sciencedirect.com",
    "springer.com",
    "researchgate.net",
    "pypi.org",
    "readthedocs.io",
    "docs.rs",
    "pkg.go.dev",
}

# Official vendor/manufacturer sources.
TIER_3 = {
    "nvidia.com",
    "amd.com",
    "intel.com",
    "qualcomm.com",
    "st.com",
    "ti.com",
    "nxp.com",
    "microchip.com",
    "silabs.com",
    "espressif.com",
    "raspberrypi.com",
    "arduino.cc",
    "arm.com",
    "python.org",
    "rust-lang.org",
    "nodejs.org",
    "huggingface.co",
    "pytorch.org",
    "kubernetes.io",
    "git-scm.com",
    "cmake.org",
}

# Useful community/secondary sources.
TIER_4 = {
    "stackoverflow.com",
    "superuser.com",
    "serverfault.com",
    "reddit.com",
    "dev.to",
    "medium.com",
}

LOW_TRUST = {
    "pinterest.com",
    "facebook.com",
    "instagram.com",
    "tiktok.com",
    "grokipedia.com",
}


# GitHub repositories that are explicitly recognized as the
# upstream/official repository for the corresponding project.
#
# Do not treat github.com itself as an official source: forks,
# mirrors, personal repositories and unrelated projects also live there.
GITHUB_OFFICIAL_REPOS = {
    "ggml-org/llama.cpp",
    "netamohithkrishna/baxx",
}


class SourceRanker:
    """
    Rank search results by authority, relevance and source type.

    This is a ranking signal, not a truth detector.
    Actual evidence verification will come later.
    """

    def rank(
        self,
        query: str,
        results: list[SearchResult],
    ) -> list[SearchResult]:

        query_terms = self._terms(query)

        candidates = []

        for result in results:
            url = result.url.strip()

            if not url:
                continue

            score = self._score(
                query_terms,
                result,
            )

            candidates.append(
                replace(
                    result,
                    relevance_score=round(score, 4),
                    evidence_level=self._evidence_level(
                        self._domain(result.url),
                        result.url,
                    ),
                )
            )

        candidates.sort(
            key=lambda item: item.relevance_score,
            reverse=True,
        )

        return self._deduplicate(candidates)


    def _evidence_level(
        self,
        domain: str,
        url: str = "",
    ) -> str:

        if domain == "github.com":
            if self._is_official_github_repo(url):
                return "primary_or_official"

            return "secondary"

        if domain in TIER_1:
            return "primary_or_official"

        if domain in TIER_2:
            return "research"

        if domain in TIER_3:
            return "vendor_or_primary"

        if domain in TIER_4:
            return "community"

        if domain in LOW_TRUST:
            return "low"

        return "secondary"

    def _score(
        self,
        query_terms: set[str],
        result: SearchResult,
    ) -> float:

        domain = self._domain(result.url)

        score = self._authority_score(
            domain,
            result.url,
        )

        text = (
            f"{result.title} "
            f"{result.snippet}"
        ).lower()

        matching_terms = sum(
            1
            for term in query_terms
            if term in text
        )

        if query_terms:
            relevance = (
                matching_terms
                / len(query_terms)
            )
        else:
            relevance = 0.0

        score += relevance * 3.0

        query_lower = " ".join(query_terms)

        # Research intent.
        if any(
            word in query_lower
            for word in (
                "paper",
                "papers",
                "research",
                "study",
                "journal",
                "algorithm",
            )
        ):
            if domain in TIER_2:
                score += 3.0

        # Official/current/software intent.
        if any(
            word in query_lower
            for word in (
                "official",
                "documentation",
                "docs",
                "api",
                "release",
                "version",
                "github",
            )
        ):
            if (
                domain in TIER_1
                or (
                    domain == "github.com"
                    and self._is_official_github_repo(
                        result.url
                    )
                )
            ):
                score += 3.0

        # Manufacturer / hardware intent.
        if any(
            word in query_lower
            for word in (
                "stm32",
                "esp32",
                "nvidia",
                "amd",
                "intel",
                "microcontroller",
                "datasheet",
                "gpu",
            )
        ):
            if domain in TIER_3:
                score += 3.0

        return score

    @staticmethod
    def _terms(query: str) -> set[str]:
        return {
            word.strip(".,:;!?()[]{}\"'")
            for word in query.lower().split()
            if len(word.strip()) >= 3
        }

    @staticmethod
    def _domain(url: str) -> str:
        try:
            host = urlparse(url).netloc.lower()
        except (ValueError, TypeError, AttributeError):
            return ""

        if host.startswith("www."):
            host = host[4:]

        # Reduce subdomains to their registrable-looking suffix
        # for our simple source policy.
        parts = host.split(".")

        if len(parts) >= 2:
            return ".".join(parts[-2:])

        return host

    def _authority_score(
        self,
        domain: str,
        url: str = "",
    ) -> float:

        if domain == "github.com":
            if self._is_official_github_repo(url):
                return 10.0

            return 3.0

        if domain in TIER_1:
            return 10.0

        if domain in TIER_2:
            return 8.5

        if domain in TIER_3:
            return 8.0

        if domain in TIER_4:
            return 4.0

        if domain in LOW_TRUST:
            return 1.0

        # Unknown sources remain usable, but start below
        # recognized authoritative sources.
        return 3.0

    @staticmethod
    def _is_official_github_repo(
        url: str,
    ) -> bool:

        try:
            parsed = urlparse(url)

            if parsed.netloc.lower() not in {
                "github.com",
                "www.github.com",
            }:
                return False

            parts = [
                part
                for part in parsed.path.strip("/").split("/")
                if part
            ]

            if len(parts) < 2:
                return False

            repo = (
                f"{parts[0]}/{parts[1]}"
            ).lower()

            return repo in {
                item.lower()
                for item in GITHUB_OFFICIAL_REPOS
            }

        except (ValueError, TypeError, AttributeError):
            return False

    @staticmethod
    def _deduplicate(
        results: list[SearchResult],
    ) -> list[SearchResult]:

        seen = set()
        unique = []

        for result in results:
            try:
                parsed = urlparse(result.url)

                canonical = (
                    f"{parsed.scheme.lower()}://"
                    f"{parsed.netloc.lower()}"
                    f"{parsed.path.rstrip('/')}"
                )
            except (ValueError, TypeError, AttributeError):
                canonical = result.url.strip().lower()

            if canonical in seen:
                continue

            seen.add(canonical)
            unique.append(result)

        return unique
