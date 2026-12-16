"""The JSON error envelope shared by every route (see ``docs/api.md``).

Owner: Reach.
"""

from __future__ import annotations

from fastapi.responses import JSONResponse

__all__ = ["STATUS_FOR_CODE", "error_response"]

#: HTTP status for each pre-stream error code.
STATUS_FOR_CODE = {
    "invalid_request": 400,
    "forbidden_origin": 403,
    "not_found": 404,
    "rate_limited": 429,
    "not_configured": 503,
    "upstream_auth": 502,
    "capacity": 503,
    "busy": 503,
    "upstream": 502,
}


def error_response(code: str, message: str, headers: dict[str, str] | None = None) -> JSONResponse:
    """Return ``{"error": code, "message": message}`` with the code's status."""

    return JSONResponse(
        {"error": code, "message": message},
        status_code=STATUS_FOR_CODE.get(code, 500),
        headers=headers,
    )
