"""Citation extraction and source pills.

Owner: Reach.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from ..contracts import Chunk, Citation, SourceRef

__all__ = ["extract_citations", "source_pills"]

#: ``[1]`` or a grouped marker such as ``[1, 3]``.
_MARKER_GROUP_RE = re.compile(r"\[(\d+(?:\s*,\s*\d+)*)\]")


def extract_citations(answer: str, sources: Sequence[SourceRef]) -> list[Citation]:
    """Map numeric citation markers in *answer* back to retrieved sources.

    Markers are 1-based and correspond to the order of *sources*; unknown
    markers are ignored. Returns citations in marker order, de-duplicated.
    """

    seen: set[int] = set()
    citations: list[Citation] = []
    for group in _MARKER_GROUP_RE.finditer(answer):
        for raw in group.group(1).split(","):
            marker = int(raw)
            if marker in seen or not 1 <= marker <= len(sources):
                continue
            seen.add(marker)
            src = sources[marker - 1]
            citations.append(
                Citation(marker=marker, chunk_id=src.chunk_id, url=src.url, title=src.title)
            )
    return citations


def source_pills(chunks: Sequence[Chunk], limit: int = 4) -> list[SourceRef]:
    """Return at most *limit* unique source references, in retrieval order.

    Uniqueness is by URL (not chunk id), so overflow parts of the same section
    collapse to a single pill.
    """

    pills: list[SourceRef] = []
    seen: set[str] = set()
    for chunk in chunks:
        if len(pills) >= limit:
            break
        if chunk.url in seen:
            continue
        seen.add(chunk.url)
        pills.append(SourceRef(title=chunk.title, url=chunk.url, chunk_id=chunk.chunk_id))
    return pills
