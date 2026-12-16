"""Request validation, mirrored from ``lib/supportBot/validate.ts``.

Owner: Reach.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

__all__ = [
    "MAX_MESSAGE_CHARS",
    "MAX_MESSAGES",
    "MAX_TOTAL_CHARS",
    "ChatRequest",
    "ValidationError",
    "validate_messages",
]

MAX_MESSAGES = 12
MAX_MESSAGE_CHARS = 2000
MAX_TOTAL_CHARS = 8000

_ROLES = ("user", "assistant")


@dataclass(frozen=True, slots=True)
class ChatRequest:
    """The support-chat request body: ``{"messages": [...]}``."""

    messages: Sequence[dict[str, str]]


class ValidationError(ValueError):
    """A rejected request; ``code`` is always ``invalid_request``."""

    code = "invalid_request"

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


def validate_messages(messages: Sequence[dict[str, str]]) -> list[dict[str, str]]:
    """Validate and normalize a conversation.

    Rules (from ``validate.ts``): 1–12 turns; each ``role`` is ``user`` or
    ``assistant``; each ``content`` is 1–2,000 chars; the total is ≤8,000 chars;
    the last turn must be from the ``user``. Returns the cleaned message list or
    raises a validation error carrying code ``invalid_request``.

    Cleaning trims surrounding whitespace from each ``content`` and drops any
    keys other than ``role`` and ``content``; the length limits apply to the
    trimmed text.
    """

    if not isinstance(messages, list):
        raise ValidationError("`messages` must be a list.")
    if not 1 <= len(messages) <= MAX_MESSAGES:
        raise ValidationError(f"`messages` must contain 1 to {MAX_MESSAGES} turns.")

    cleaned: list[dict[str, str]] = []
    total = 0
    for i, turn in enumerate(messages):
        if not isinstance(turn, dict):
            raise ValidationError(f"Turn {i} must be an object.")
        role = turn.get("role")
        content = turn.get("content")
        if role not in _ROLES:
            raise ValidationError(f"Turn {i} has an invalid role; use 'user' or 'assistant'.")
        if not isinstance(content, str):
            raise ValidationError(f"Turn {i} content must be a string.")
        content = content.strip()
        if not 1 <= len(content) <= MAX_MESSAGE_CHARS:
            raise ValidationError(f"Turn {i} content must be 1 to {MAX_MESSAGE_CHARS} characters.")
        total += len(content)
        cleaned.append({"role": role, "content": content})

    if total > MAX_TOTAL_CHARS:
        raise ValidationError(f"The conversation must be at most {MAX_TOTAL_CHARS} characters.")
    if cleaned[-1]["role"] != "user":
        raise ValidationError("The last turn must be from the user.")
    return cleaned
