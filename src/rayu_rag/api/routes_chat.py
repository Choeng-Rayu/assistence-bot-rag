"""POST /api/support-chat — streaming chat, mirrored from ``route.ts``.

Owner: Reach.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator

from fastapi import FastAPI, Request
from fastapi.responses import StreamingResponse

from ..contracts import ChatEvent, ChatMessage
from ..rag import LLMError, build_messages, build_retrieval_query, should_refuse, source_pills, stream_chat
from ..ranking import retrieve
from .errors import error_response
from .origin import is_allowed_origin
from .ratelimit import consume_global, consume_ip
from .validation import ValidationError, validate_messages

__all__ = ["client_ip", "register"]

_NDJSON = "application/x-ndjson"


def _line(event: ChatEvent) -> bytes:
    return (json.dumps(event, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")


def client_ip(request: Request) -> str:
    """First ``X-Forwarded-For`` hop, else ``X-Real-IP``, else the socket peer."""

    forwarded = request.headers.get("x-forwarded-for", "").split(",", 1)[0].strip()
    if forwarded:
        return forwarded
    real = request.headers.get("x-real-ip", "").strip()
    if real:
        return real
    return request.client.host if request.client else "unknown"


def register(app: FastAPI) -> None:
    """Attach the support-chat route to *app*.

    Contract to mirror from ``app/api/support-chat/route.ts``:

    * request JSON ``{"messages": [{"role", "content"}]}``; 1–12 turns, each
      ≤2,000 chars, ≤8,000 chars total, last turn must be ``user``;
    * response ``application/x-ndjson`` with events in order
      ``sources`` -> ``delta`` (many) -> ``done``;
    * pre-stream errors use ``{"error": code, "message": ...}`` with codes
      ``invalid_request``, ``forbidden_origin``, ``rate_limited``,
      ``not_configured``, ``upstream_auth``, ``capacity``, ``busy``,
      ``upstream``.

    Order: validate -> origin -> rate limit (per IP, then global) -> retrieve
    -> refusal check -> prompt -> stream. The first model delta is awaited
    before the response starts, so gateway failures that happen up front
    (auth, capacity, busy) are still returned as an HTTP error envelope with no
    partial answer. Failures after that are a final ``error`` event.
    """

    @app.post("/api/support-chat")
    async def support_chat(request: Request):
        state = request.app.state
        config = state.config

        # 1. Validate.
        try:
            body = await request.json()
        except (ValueError, UnicodeDecodeError):
            return error_response("invalid_request", "The request body must be JSON.")
        if not isinstance(body, dict) or "messages" not in body:
            return error_response("invalid_request", "The body must be {\"messages\": [...]}.")
        try:
            messages = validate_messages(body["messages"])
        except ValidationError as exc:
            return error_response(exc.code, exc.message)

        # 2. Origin.
        if not is_allowed_origin(
            request.headers.get("origin"),
            request.headers.get("host"),
            request.headers.get("x-forwarded-host"),
        ):
            return error_response("forbidden_origin", "This origin is not allowed.")

        # 3. Rate limit: per IP first, then the process-wide cap.
        limit = consume_ip(client_ip(request))
        if limit.ok:
            limit = consume_global()
        if not limit.ok:
            return error_response(
                "rate_limited",
                "Too many requests; try again shortly.",
                headers={"Retry-After": str(limit.retry_after_sec)},
            )

        # 4. Retrieve, 5. refuse, 6. prompt.
        turns = [ChatMessage(m["role"], m["content"]) for m in messages]
        query = build_retrieval_query(
            turns,
            max_user_turns=config.retrieval_user_turns,
            max_chars=config.retrieval_max_chars,
        )
        result = retrieve(
            query,
            state.index,
            state.ranker,
            k=config.top_k,
            budget_chars=config.budget_chars,
            threshold=config.refusal_threshold,
        )
        chunks = [] if should_refuse(result, config.refusal_threshold) else [h.chunk for h in result.hits]
        sources = [
            {"title": s.title, "url": s.url}
            for s in source_pills(chunks, limit=config.max_sources)
        ]
        prompt = build_messages(turns, chunks)

        # 7. Stream: pull the first delta before committing to a 200.
        llm = stream_chat(prompt, config, client=getattr(state, "http_client", None))
        try:
            first = await anext(llm, None)
        except LLMError as exc:
            return error_response(exc.code, exc.message)

        async def body_stream() -> AsyncIterator[bytes]:
            yield _line({"type": "sources", "sources": sources})
            try:
                if first is not None:
                    yield _line({"type": "delta", "text": first})
                async for text in llm:
                    yield _line({"type": "delta", "text": text})
            except LLMError as exc:
                yield _line({"type": "error", "code": exc.code, "message": exc.message})
                return
            finally:
                await llm.aclose()
            yield _line({"type": "done"})

        return StreamingResponse(
            body_stream(),
            media_type=_NDJSON,
            headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
        )
