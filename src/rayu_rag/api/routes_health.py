"""GET /api/health — service and index status.

Owner: Reach.
"""

from __future__ import annotations

from fastapi import FastAPI, Request

__all__ = ["register"]


def register(app: FastAPI) -> None:
    """Attach the health route to *app*.

    Returns ``status``, ``index_version`` (the index ``corpus_version``),
    ``chunk_count``, ``ranker`` and ``llm_mode``.
    """

    @app.get("/api/health")
    async def health(request: Request) -> dict:
        state = request.app.state
        artifact = state.index.artifact
        return {
            "status": "ok",
            "index_version": artifact.corpus_version,
            "chunk_count": artifact.chunk_count,
            "ranker": state.config.ranker,
            "llm_mode": state.config.llm_mode,
        }
