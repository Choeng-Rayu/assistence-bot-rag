"""Parse OpenAI-style SSE into chat events.

Owner: Reach.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator

from ..contracts import ChatEvent

__all__ = ["parse_openai_sse"]

_DONE = object()


def _parse_line(line: str) -> str | object | None:
    """Return delta text, ``_DONE``, or ``None`` for a line to skip."""

    line = line.rstrip("\r")
    if not line.startswith("data:"):
        # Blank separators, ``:`` comments and event:/id:/retry: fields.
        return None
    data = line[5:].strip()
    if data == "[DONE]":
        return _DONE
    try:
        payload = json.loads(data)
        choice = payload["choices"][0]
    except (ValueError, KeyError, IndexError, TypeError):
        return None
    if not isinstance(choice, dict):
        return None
    for key in ("delta", "message"):
        part = choice.get(key)
        if isinstance(part, dict):
            content = part.get("content")
            if isinstance(content, str) and content:
                return content
    return None


async def parse_openai_sse(chunks: AsyncIterator[bytes]) -> AsyncIterator[ChatEvent]:
    """Parse an OpenAI-compatible SSE byte stream into :data:`ChatEvent`s.

    Port of ``lib/supportBot/stream.ts``:

    * buffer across arbitrary network chunk splits, splitting on newlines;
    * ignore SSE comments and ``event:`` / ``id:`` / ``retry:`` fields;
    * ignore malformed JSON lines instead of aborting the stream;
    * stop at ``data: [DONE]``;
    * yield ``{"type": "delta", "text": ...}`` from ``choices[0].delta.content``,
      and accept a non-streaming ``choices[0].message.content`` fallback;
    * flush a final line that does not end with a newline.

    The route appends the surrounding ``sources``/``done``/``error`` events.
    """

    buffer = b""
    async for chunk in chunks:
        buffer += chunk
        *lines, buffer = buffer.split(b"\n")
        for raw in lines:
            parsed = _parse_line(raw.decode("utf-8", errors="replace"))
            if parsed is _DONE:
                return
            if isinstance(parsed, str):
                yield {"type": "delta", "text": parsed}
    if buffer:
        parsed = _parse_line(buffer.decode("utf-8", errors="replace"))
        if isinstance(parsed, str):
            yield {"type": "delta", "text": parsed}
