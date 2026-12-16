"""FastAPI application factory.

Owner: Reach.
"""

from __future__ import annotations

import html
from pathlib import Path

import httpx
from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles

from ..config import Config
from ..contracts import SCHEMA_VERSION, IndexArtifact, LoadedIndex
from ..indexing import load_index
from ..io import chunk_from_dict, read_jsonl
from ..ranking import build_ranker
from . import routes_chat, routes_docs, routes_health
from .routes_docs import load_documents

__all__ = ["create_app"]

WEB_DIR = Path("web")


def _load_index_or_fallback(config: Config) -> LoadedIndex:
    """Load the built index; if it is missing or unreadable, use the chunks alone.

    ``docs/architecture.md``: a missing/unreadable index falls back to keyword
    retrieval over ``chunks.jsonl``. The fallback index has no postings, so
    ``retrieve`` ranks with the keyword ranker and sets ``used_fallback``.
    """

    try:
        return load_index(Path(config.index_dir))
    except (OSError, ValueError, KeyError, TypeError):
        pass
    chunks_path = Path(config.corpus_dir) / "chunks.jsonl"
    if not chunks_path.exists():
        raise RuntimeError(
            f"No index at {config.index_dir} and no {chunks_path}; run "
            "`python -m rayu_rag prepare` and `python -m rayu_rag build-index` first."
        )
    chunks = tuple(chunk_from_dict(row) for row in read_jsonl(chunks_path))
    artifact = IndexArtifact(
        schema_version=SCHEMA_VERSION,
        corpus_version="unindexed",
        tokenizer_version="",
        chunk_count=len(chunks),
        avgdl=0.0,
        chunk_ids=tuple(c.chunk_id for c in chunks),
        postings={},
        doc_lengths={},
    )
    return LoadedIndex(artifact=artifact, chunks=chunks, by_id={c.chunk_id: c for c in chunks})


def create_app(
    config: Config | None = None,
    *,
    index: LoadedIndex | None = None,
    web_dir: Path | None = None,
    http_client: httpx.AsyncClient | None = None,
) -> FastAPI:
    """Build the FastAPI app (routes, static frontend, loaded index).

    * ``config`` defaults to :meth:`rayu_rag.config.Config.from_env`;
    * register the chat, health, docs and (debug-gated) retrieve routers;
    * serve ``web/`` at ``/`` and ``/static/*``;
    * load the index when the app is built and expose health metadata.

    The keyword-only arguments exist for tests: *index* skips loading
    ``config.index_dir``, *web_dir* overrides ``web/`` and *http_client* is
    handed to the gateway LLM client. Without an index the app falls back to
    the corpus chunks; with neither it fails at startup with a hint.
    """

    config = config or Config.from_env()
    if index is None:
        index = _load_index_or_fallback(config)

    app = FastAPI(title="RayuCode RAG support assistant", docs_url=None, redoc_url=None)
    app.state.config = config
    app.state.index = index
    app.state.ranker = build_ranker(config.ranker)
    app.state.documents = load_documents(Path(config.corpus_dir), index)
    app.state.http_client = http_client

    routes_health.register(app)
    routes_chat.register(app)
    routes_docs.register(app)

    web = Path(web_dir) if web_dir is not None else WEB_DIR
    if web.is_dir():
        app.mount("/static", StaticFiles(directory=web), name="static")

    @app.get("/", include_in_schema=False)
    async def home():
        page = web / "index.html"
        if page.is_file():
            # The page reads the docs link base from a meta tag filled in here.
            text = page.read_text(encoding="utf-8").replace(
                "__DOCS_SITE_BASE__", html.escape(config.docs_site_base, quote=True)
            )
            return HTMLResponse(text)
        raise HTTPException(status_code=404)

    return app
