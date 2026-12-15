"""LLM client: mock mode and the OpenAI-compatible gateway.

Owner: Reach.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator, Sequence

import httpx

from ..config import Config
from .stream import parse_openai_sse

__all__ = ["LLMError", "stream_chat"]

_DOCS_HEADER_RE = re.compile(r'<docs id="[^"]*" source="([^"]*)">\n\[([^\]\n]*)\]')


class LLMError(Exception):
    """An LLM failure carrying an API error code (see ``docs/api.md``).

    ``code`` is one of ``not_configured``, ``upstream_auth``, ``capacity``,
    ``busy`` or ``upstream``.
    """

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _mock_answer(messages: Sequence[dict[str, str]]) -> str:
    system = next((m["content"] for m in messages if m.get("role") == "system"), "")
    sections = _DOCS_HEADER_RE.findall(system)
    if not sections:
        return (
            "I could not find that in the Rayu docs. "
            "Please check the [documentation](/docs)."
        )
    lines = ["Here is what the Rayu docs say about this (mock answer):", ""]
    for marker, (url, label) in enumerate(sections, start=1):
        lines.append(f"- [{label}]({url}) [{marker}]")
    return "\n".join(lines)


def _error_for_status(status: int, body: str) -> LLMError:
    if status in (401, 403):
        return LLMError("upstream_auth", "The assistant is misconfigured; please try later.")
    lowered = body.lower()
    if status == 402 or (status == 429 and ("credit" in lowered or "capacity" in lowered)):
        return LLMError("capacity", "The assistant is out of capacity right now.")
    if status in (429, 503):
        return LLMError("busy", "The assistant is busy; try again shortly.")
    return LLMError("upstream", f"The model gateway failed (HTTP {status}).")


async def stream_chat(
    messages: Sequence[dict[str, str]],
    config: Config,
    *,
    client: httpx.AsyncClient | None = None,
) -> AsyncIterator[str]:
    """Stream answer text for *messages*.

    Modes (from ``config.llm_mode``):

    * ``mock`` — yield a deterministic canned answer built from the retrieved
      context, so tests, dev, and the demo never touch the network.
    * ``gateway`` — ``POST {gateway_url}/v1/chat/completions`` with
      ``Authorization: Bearer $RAYU_BOT_API_KEY``, ``model``, ``temperature``
      0.2, ``max_tokens`` 900 and ``stream: true``; yield text deltas parsed
      from the SSE response.

    *client* lets tests inject an ``httpx.AsyncClient`` with a mock transport.
    Failures raise :class:`LLMError`.
    """

    if config.llm_mode == "mock":
        # Word-sized pieces so the consumer sees a real stream.
        for piece in re.findall(r"\S+\s*|\s+", _mock_answer(messages)):
            yield piece
        return

    if config.llm_mode != "gateway":
        raise LLMError("not_configured", f"Unknown LLM mode {config.llm_mode!r}.")
    if not config.bot_api_key:
        raise LLMError("not_configured", "RAYU_BOT_API_KEY is not set.")

    url = config.gateway_url.rstrip("/") + "/v1/chat/completions"
    payload = {
        "model": config.model,
        "messages": list(messages),
        "temperature": 0.2,
        "max_tokens": 900,
        "stream": True,
    }
    headers = {
        "Authorization": f"Bearer {config.bot_api_key}",
        "Accept": "text/event-stream",
    }
    owns_client = client is None
    http = client or httpx.AsyncClient(timeout=httpx.Timeout(60.0, connect=10.0))
    try:
        async with http.stream("POST", url, json=payload, headers=headers) as response:
            if response.status_code >= 400:
                body = (await response.aread()).decode("utf-8", errors="replace")
                raise _error_for_status(response.status_code, body)
            async for event in parse_openai_sse(response.aiter_bytes()):
                if event["type"] == "delta":
                    yield event["text"]
    except httpx.HTTPError as exc:
        raise LLMError("upstream", f"Could not reach the model gateway: {type(exc).__name__}.") from exc
    finally:
        if owns_client:
            await http.aclose()
