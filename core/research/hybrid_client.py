from __future__ import annotations

import json
from dataclasses import dataclass
from urllib.request import Request, urlopen


DEFAULT_ENDPOINT = (
    "http://127.0.0.1:8091/retrieve"
)


@dataclass(frozen=True)
class RetrievedEvidence:

    rank: int
    score: float | None
    final_score: float | None
    retrieval_score: float | None
    authority_score: float | None

    source_index: int | None
    source_rank: int | None

    title: str
    url: str
    domain: str

    evidence_level: str

    header: str | None
    parent_headers: list[str]

    content: str


class HybridResearchClient:

    def __init__(
        self,
        endpoint: str = DEFAULT_ENDPOINT,
        timeout: float = 90.0,
    ):
        self.endpoint = endpoint
        self.timeout = timeout

    def health(self):

        health_url = self.endpoint.replace(
            "/retrieve",
            "/health",
        )

        request = Request(
            health_url,
            method="GET",
        )

        with urlopen(
            request,
            timeout=self.timeout,
        ) as response:

            return json.loads(
                response.read().decode(
                    "utf-8"
                )
            )

    def retrieve(
        self,
        query: str,
        sources: list[dict],
        top_k: int = 5,
    ):

        payload = {
            "query": query,
            "sources": sources,
            "top_k": top_k,
        }

        body = json.dumps(
            payload,
            ensure_ascii=False,
        ).encode("utf-8")

        request = Request(
            self.endpoint,
            data=body,
            headers={
                "Content-Type":
                    "application/json",
            },
            method="POST",
        )

        with urlopen(
            request,
            timeout=self.timeout,
        ) as response:

            return json.loads(
                response.read().decode(
                    "utf-8"
                )
            )

    def retrieve_evidence(
        self,
        query: str,
        sources: list[dict],
        top_k: int = 5,
    ):

        result = self.retrieve(
            query,
            sources,
            top_k,
        )

        return [
            RetrievedEvidence(
                rank=item["rank"],
                score=item.get("score"),
                final_score=item.get(
                    "final_score"
                ),
                retrieval_score=item.get(
                    "retrieval_score"
                ),
                authority_score=item.get(
                    "authority_score"
                ),
                source_index=item.get(
                    "source_index"
                ),
                source_rank=item.get(
                    "source_rank"
                ),
                title=item.get(
                    "title",
                    "",
                ),
                url=item.get(
                    "url",
                    "",
                ),
                domain=item.get(
                    "domain",
                    "",
                ),
                evidence_level=item.get(
                    "evidence_level",
                    "secondary",
                ),
                header=item.get(
                    "header"
                ),
                parent_headers=item.get(
                    "parent_headers",
                    [],
                ),
                content=item.get(
                    "content",
                    "",
                ),
            )
            for item in result.get(
                "documents",
                [],
            )
        ]
