from __future__ import annotations

from importlib import import_module


__all__ = [
    "GroundedResearch",
    "GroundedSource",
    "ResearchBundle",
    "ResearchManager",
    "ResearchMode",
    "SearchResult",
    "HybridResearchPipeline",
    "HybridResearchResult",
    "RetrievedClaimCheck",
    "RetrievedEvidenceVerifier",
    "RetrievedVerificationReport",
    "ResearchAnswer",
    "ResearchSynthesizer",
    "DeepResearchResult",
    "DeepResearchManager",
]


_LAZY_IMPORTS = {
    "GroundedResearch": (".grounding", "GroundedResearch"),
    "GroundedSource": (".grounding", "GroundedSource"),
    "ResearchBundle": (".types", "ResearchBundle"),
    "SearchResult": (".types", "SearchResult"),
    "ResearchMode": (".policy", "ResearchMode"),
    "ResearchManager": (".manager", "ResearchManager"),

    # Current hybrid research API.
    "HybridResearchPipeline": (
        ".hybrid_pipeline",
        "HybridResearchPipeline",
    ),
    "HybridResearchResult": (
        ".hybrid_pipeline",
        "HybridResearchResult",
    ),

    # Current verification API.
    "RetrievedClaimCheck": (
        ".retrieved_verifier",
        "RetrievedClaimCheck",
    ),
    "RetrievedEvidenceVerifier": (
        ".retrieved_verifier",
        "RetrievedEvidenceVerifier",
    ),
    "RetrievedVerificationReport": (
        ".retrieved_verifier",
        "RetrievedVerificationReport",
    ),

    # Current synthesis API.
    "ResearchAnswer": (
        ".synthesizer",
        "ResearchAnswer",
    ),
    "ResearchSynthesizer": (
        ".synthesizer",
        "ResearchSynthesizer",
    ),
    "DeepResearchResult": (
        ".deep_research",
        "DeepResearchResult",
    ),
    "DeepResearchManager": (
        ".deep_research",
        "DeepResearchManager",
    ),
}


def __getattr__(name: str):
    try:
        module_name, attribute_name = _LAZY_IMPORTS[name]
    except KeyError as exc:
        raise AttributeError(
            f"module {__name__!r} has no attribute {name!r}"
        ) from exc

    module = import_module(
        module_name,
        __name__,
    )

    value = getattr(
        module,
        attribute_name,
    )

    globals()[name] = value

    return value
