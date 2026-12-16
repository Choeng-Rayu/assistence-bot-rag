"""FastAPI application factory.

Owner: Reach.
"""

from __future__ import annotations

from pathlib import Path

import httpx
from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from ..config import Config
from ..contracts import LoadedIndex
from ..indexing import load_index
from ..ranking import build_ranker
from . import routes_chat, routes_docs, routes_health
from .routes_docs import load_documents

__all__ = ["create_app"]

WEB_DIR = Path("web")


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
    handed to the gateway LLM client. A missing index fails at startup with a
    hint to run ``prepare`` and ``build-index``.
    """

    config = config or Config.from_env()
    if index is None:
        if not (Path(config.index_dir) / "index.json").exists():
            raise RuntimeError(
                f"No index at {config.index_dir}/index.json; run "
                "`python -m rayu_rag prepare` and `python -m rayu_rag build-index` first."
            )
        index = load_index(Path(config.index_dir))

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
            return FileResponse(page)
        return JSONResponse(
            {"error": "not_found", "message": "The web frontend is not built yet; see /api/health."},
            status_code=404,
        )

    return app
