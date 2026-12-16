"""GET /api/docs and the debug-only GET /api/retrieve.

Owner: Reach.
"""

from __future__ import annotations

from fastapi import FastAPI, Query, Request

from ..contracts import LoadedIndex
from ..io import document_from_dict, read_jsonl
from ..ranking import build_ranker, retrieve
from .errors import error_response

__all__ = ["load_documents", "register"]


def load_documents(corpus_dir, index: LoadedIndex) -> list[dict]:
    """Document metadata from ``documents.jsonl``, else derived from the chunks."""

    path = corpus_dir / "documents.jsonl"
    if path.exists():
        return [
            {
                "slug": doc.slug,
                "title": doc.title,
                "source_url": doc.source_url,
                "chunk_count": doc.chunk_count,
            }
            for doc in (document_from_dict(row) for row in read_jsonl(path))
        ]

    docs: dict[str, dict] = {}
    for chunk in index.chunks:
        entry = docs.setdefault(
            chunk.slug,
            {
                "slug": chunk.slug,
                "title": chunk.title,
                "source_url": chunk.url.split("#", 1)[0],
                "chunk_count": 0,
            },
        )
        entry["chunk_count"] += 1
    return list(docs.values())


def register(app: FastAPI) -> None:
    """Attach the docs and debug-retrieval routes to *app*.

    ``GET /api/docs`` lists document metadata (slug, title, source URL, chunk
    count). ``GET /api/retrieve?q=&k=&ranker=`` runs retrieval for debugging and
    is only mounted when ``RAYU_RAG_DEBUG=1``.
    """

    @app.get("/api/docs")
    async def list_docs(request: Request) -> dict:
        return {"documents": request.app.state.documents}

    if not app.state.config.debug:
        return

    @app.get("/api/retrieve")
    async def debug_retrieve(
        request: Request,
        q: str = Query(""),
        k: int | None = Query(None),
        ranker: str | None = Query(None),
    ):
        config = request.app.state.config
        if not q.strip():
            return error_response("invalid_request", "Query parameter `q` is required.")
        k = config.top_k if k is None else k
        if not 1 <= k <= 50:
            return error_response("invalid_request", "`k` must be between 1 and 50.")
        try:
            chosen = build_ranker(ranker) if ranker else request.app.state.ranker
        except ValueError as exc:
            return error_response("invalid_request", str(exc))

        result = retrieve(
            q,
            request.app.state.index,
            chosen,
            k=k,
            budget_chars=config.budget_chars,
            threshold=config.refusal_threshold,
        )
        return {
            "query": result.query,
            "normalized_terms": list(result.normalized_terms),
            "refused": result.refused,
            "used_fallback": result.used_fallback,
            "diagnostics": dict(result.diagnostics),
            "hits": [
                {
                    "rank": hit.rank,
                    "score": hit.score,
                    "chunk_id": hit.chunk.chunk_id,
                    "title": hit.chunk.title,
                    "heading": hit.chunk.heading,
                    "url": hit.chunk.url,
                    "components": dict(hit.components),
                }
                for hit in result.hits
            ],
        }
