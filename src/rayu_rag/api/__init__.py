"""HTTP API for the RayuCode RAG assistant.

Owner: Reach. Routes: chat (NDJSON stream), health, docs, and the
debug-only retrieve endpoint; see ``docs/api.md``.
"""

from __future__ import annotations

from .app import create_app

__all__ = ["create_app"]
