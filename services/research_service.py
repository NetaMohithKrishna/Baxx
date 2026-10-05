from __future__ import annotations

import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

import torch

from crawl4ai import AsyncWebCrawler, CrawlerRunConfig
from crawl4ai.markdown_generation_strategy import DefaultMarkdownGenerator

from haystack import Document, Pipeline
from haystack.components.joiners import DocumentJoiner
from haystack.components.preprocessors import MarkdownHeaderSplitter
from haystack.components.retrievers.in_memory import (
    InMemoryBM25Retriever,
    InMemoryEmbeddingRetriever,
)
from haystack.document_stores.in_memory import InMemoryDocumentStore
from haystack.utils import ComponentDevice

from haystack_integrations.components.embedders.sentence_transformers import (
    SentenceTransformersDocumentEmbedder,
    SentenceTransformersTextEmbedder,
)
from haystack_integrations.components.rankers.sentence_transformers import (
    SentenceTransformersDiversityRanker,
)


HOST = "127.0.0.1"
PORT = 8091

MODEL = "sentence-transformers/all-MiniLM-L6-v2"

MAX_SOURCES = 5
RETRIEVAL_TOP_K = 8
FINAL_TOP_K = 5


class ResearchEngine:

    def __init__(self):
        self.lock = threading.Lock()

        self.device = ComponentDevice.from_str(
            "cuda:0" if torch.cuda.is_available() else "cpu"
        )

        self.document_embedder = None
        self.text_embedder = None
        self.diversity_ranker = None

    def warm_up(self):
        if self.document_embedder is not None:
            return

        print("Loading research models...")
        print("Device:", self.device)

        self.document_embedder = (
            SentenceTransformersDocumentEmbedder(
                model=MODEL,
                device=self.device,
            )
        )
        self.document_embedder.warm_up()

        self.text_embedder = (
            SentenceTransformersTextEmbedder(
                model=MODEL,
                device=self.device,
            )
        )
        self.text_embedder.warm_up()

        self.diversity_ranker = (
            SentenceTransformersDiversityRanker(
                model=MODEL,
                device=self.device,
                strategy="maximum_margin_relevance",
                lambda_threshold=0.65,
                top_k=RETRIEVAL_TOP_K,
            )
        )

        print("Research models ready.")

    async def crawl(self, url: str) -> str:

        parsed = urlparse(url)

        config_args = {
            "word_count_threshold": 10,
            "excluded_tags": [
                "nav",
                "header",
                "footer",
                "aside",
                "form",
            ],
            "exclude_external_links": True,
            "markdown_generator": DefaultMarkdownGenerator(
                options={
                    "ignore_links": True,
                }
            ),
        }

        # GitHub needs an explicit content selector.
        if parsed.netloc.lower().endswith("github.com"):
            config_args["css_selector"] = ".markdown-body"

        config = CrawlerRunConfig(
            **config_args
        )

        async with AsyncWebCrawler() as crawler:
            result = await crawler.arun(
                url,
                config=config,
            )

        if not result.success:
            raise RuntimeError(
                result.error_message or "Crawl4AI failed"
            )

        markdown = result.markdown.raw_markdown.strip()

        if not markdown:
            raise RuntimeError(
                "Crawl4AI returned empty Markdown"
            )

        return markdown

    async def crawl_sources(self, sources):
        documents = []

        for source_index, source in enumerate(
            sources,
            start=1,
        ):
            url = str(
                source.get("url", "")
            ).strip()

            if not url:
                continue

            try:
                markdown = await self.crawl(url)

                documents.append(
                    Document(
                        content=markdown,
                        meta={
                            "url": url,
                            "title": source.get(
                                "title",
                                "",
                            ),
                            "domain": source.get(
                                "domain",
                                "",
                            ),
                            "source_index": source_index,
                            "relevance_score": source.get(
                                "relevance_score"
                            ),
                            "evidence_level": source.get(
                                "evidence_level",
                                "secondary",
                            ),
                            "source_rank": source.get(
                                "source_rank",
                                source_index,
                            ),
                            "source": "crawl4ai",
                        },
                    )
                )

                print(
                    f"[crawl] S{source_index}: "
                    f"{url}"
                )

            except Exception as exc:
                print(
                    f"[crawl] FAILED: "
                    f"{url}: {exc}"
                )

        return documents

    def split_documents(self, documents):

        splitter = MarkdownHeaderSplitter(
            keep_headers=True,
            header_split_levels=[1, 2, 3],
            secondary_split=None,
        )

        result = []

        for document in documents:
            split = splitter.run(
                documents=[document]
            )
            result.extend(
                split["documents"]
            )

        return result

    def _authority_rerank(
        self,
        documents,
        top_k: int,
    ):
        """
        Authority-first evidence selection.

        SourceRanker has already decided which sources
        are authoritative and relevant. Do not let a
        downstream semantic score erase that decision.

        Selection policy:
        1. source_rank ascending
        2. retrieval relevance descending within source
        3. one result per source first
        4. second result per source only if slots remain
        5. weak candidates are excluded
        """

        MIN_RETRIEVAL_SCORE = 0.40
        MAX_PER_SOURCE = 2

        grouped = {}

        for document in documents:

            retrieval_score = float(
                document.score or 0.0
            )

            if retrieval_score < MIN_RETRIEVAL_SCORE:
                continue

            source_rank = int(
                document.meta.get(
                    "source_rank",
                    document.meta.get(
                        "source_index",
                        999,
                    ),
                )
            )

            grouped.setdefault(
                source_rank,
                [],
            ).append(
                (
                    retrieval_score,
                    document,
                )
            )

        if not grouped:
            return []

        # Best passages inside each source first.
        for source_rank in grouped:
            grouped[source_rank].sort(
                key=lambda item: item[0],
                reverse=True,
            )

        selected = []

        # Round 1:
        # one strong passage from every authoritative
        # source, in SourceRanker order.
        for source_rank in sorted(grouped):

            candidates = grouped[
                source_rank
            ]

            if not candidates:
                continue

            retrieval_score, document = (
                candidates[0]
            )

            selected.append(
                (
                    retrieval_score,
                    source_rank,
                    document,
                )
            )

            if len(selected) >= top_k:
                break

        # Round 2:
        # use a second passage from each source only
        # after every source has received a chance.
        if len(selected) < top_k:

            for source_rank in sorted(grouped):

                candidates = grouped[
                    source_rank
                ]

                if len(candidates) < 2:
                    continue

                retrieval_score, document = (
                    candidates[1]
                )

                selected.append(
                    (
                        retrieval_score,
                        source_rank,
                        document,
                    )
                )

                if len(selected) >= top_k:
                    break

        # Final representation.
        return [
            (
                retrieval_score,
                source_rank,
                document,
            )
            for (
                retrieval_score,
                source_rank,
                document,
            ) in selected
        ]

    def retrieve(
        self,
        query: str,
        sources: list[dict],
        top_k: int = FINAL_TOP_K,
    ):

        if not query.strip():
            raise ValueError(
                "query must not be empty"
            )

        sources = sources[:MAX_SOURCES]
        top_k = max(
            1,
            min(top_k, FINAL_TOP_K),
        )

        with self.lock:

            self.warm_up()

            root_documents = asyncio.run(
                self.crawl_sources(
                    sources
                )
            )

            if not root_documents:
                return {
                    "query": query,
                    "device": str(
                        self.device
                    ),
                    "sections": 0,
                    "documents": [],
                }

            sections = self.split_documents(
                root_documents
            )

            print(
                f"[research] "
                f"{len(root_documents)} sources → "
                f"{len(sections)} sections"
            )

            embedded_documents = (
                self.document_embedder.run(
                    documents=sections
                )["documents"]
            )

            store = InMemoryDocumentStore(
                embedding_similarity_function="cosine"
            )

            store.write_documents(
                embedded_documents
            )

            bm25 = InMemoryBM25Retriever(
                document_store=store,
                top_k=RETRIEVAL_TOP_K,
            )

            semantic = (
                InMemoryEmbeddingRetriever(
                    document_store=store,
                    top_k=RETRIEVAL_TOP_K,
                )
            )

            query_embedding = (
                self.text_embedder.run(
                    text=query
                )["embedding"]
            )

            joiner = DocumentJoiner(
                join_mode="reciprocal_rank_fusion"
            )

            pipeline = Pipeline()

            pipeline.add_component(
                "bm25",
                bm25,
            )

            pipeline.add_component(
                "semantic",
                semantic,
            )

            pipeline.add_component(
                "joiner",
                joiner,
            )

            pipeline.connect(
                "bm25.documents",
                "joiner.documents",
            )

            pipeline.connect(
                "semantic.documents",
                "joiner.documents",
            )

            retrieved = pipeline.run(
                {
                    "bm25": {
                        "query": query,
                    },
                    "semantic": {
                        "query_embedding":
                            query_embedding,
                    },
                }
            )

            candidates = retrieved[
                "joiner"
            ]["documents"]

            ranked = (
                self.diversity_ranker.run(
                    documents=candidates,
                    query=query,
                )["documents"]
            )

            final_ranked = self._authority_rerank(
                ranked,
                top_k,
            )

            results = []

            for rank, (
                retrieval_score,
                source_rank,
                document,
            ) in enumerate(
                final_ranked,
                start=1,
            ):

                results.append(
                    {
                        "rank": rank,
                        "score": retrieval_score,
                        "final_score": retrieval_score,
                        "retrieval_score": retrieval_score,
                        "authority_score": (
                            1.0 /
                            max(source_rank, 1)
                        ),
                        "source_index":
                            document.meta.get(
                                "source_index"
                            ),
                        "source_rank":
                            source_rank,
                        "title":
                            document.meta.get(
                                "title",
                                "",
                            ),
                        "url":
                            document.meta.get(
                                "url",
                                "",
                            ),
                        "domain":
                            document.meta.get(
                                "domain",
                                "",
                            ),
                        "evidence_level":
                            document.meta.get(
                                "evidence_level",
                                "secondary",
                            ),
                        "header":
                            document.meta.get(
                                "header"
                            ),
                        "parent_headers":
                            document.meta.get(
                                "parent_headers",
                                [],
                            ),
                        "content":
                            document.content,
                    }
                )

            return {
                "query": query,
                "device": str(
                    self.device
                ),
                "cuda": torch.cuda.is_available(),
                "sources_fetched":
                    len(root_documents),
                "sections":
                    len(sections),
                "documents":
                    results,
            }


ENGINE = ResearchEngine()


class Handler(BaseHTTPRequestHandler):

    def send_json(
        self,
        payload,
        status=200,
    ):

        body = json.dumps(
            payload,
            ensure_ascii=False,
        ).encode("utf-8")

        self.send_response(status)

        self.send_header(
            "Content-Type",
            "application/json",
        )

        self.send_header(
            "Content-Length",
            str(len(body)),
        )

        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):

        if self.path == "/health":

            self.send_json(
                {
                    "status": "ok",
                    "service":
                        "baxx-research",
                    "device":
                        str(ENGINE.device),
                    "cuda":
                        torch.cuda.is_available(),
                }
            )

            return

        self.send_json(
            {"error": "not found"},
            404,
        )

    def do_POST(self):

        if self.path != "/retrieve":
            self.send_json(
                {"error": "not found"},
                404,
            )
            return

        try:

            length = int(
                self.headers.get(
                    "Content-Length",
                    "0",
                )
            )

            body = self.rfile.read(
                length
            )

            payload = json.loads(
                body.decode("utf-8")
            )

            result = ENGINE.retrieve(
                query=str(
                    payload["query"]
                ),
                sources=payload.get(
                    "sources",
                    [],
                ),
                top_k=int(
                    payload.get(
                        "top_k",
                        FINAL_TOP_K,
                    )
                ),
            )

            self.send_json(result)

        except Exception as exc:

            self.send_json(
                {
                    "error":
                        type(exc).__name__,
                    "message":
                        str(exc),
                },
                400,
            )

    def log_message(
        self,
        format,
        *args,
    ):
        print(
            "[research]",
            format % args,
        )


def main():

    print(
        f"Baxx Research Service"
        f" → http://{HOST}:{PORT}"
    )

    print(
        "Device:",
        ENGINE.device,
    )

    print(
        "CUDA:",
        torch.cuda.is_available(),
    )

    server = ThreadingHTTPServer(
        (HOST, PORT),
        Handler,
    )

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print(
            "\nStopping research service..."
        )
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
