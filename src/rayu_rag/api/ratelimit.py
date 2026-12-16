"""In-memory rate limiting, mirrored from ``lib/supportBot/rateLimit.ts``.

Owner: Reach.

State is per process. Limits are read from the environment on every call
(``Config.from_env`` does not carry them), falling back to the documented
defaults.
"""

from __future__ import annotations

import math
import os
import threading
import time
from collections import deque
from dataclasses import dataclass

__all__ = ["LimitResult", "consume_global", "consume_ip", "reset"]

_DAY_MS = 86_400_000

_lock = threading.Lock()
_ip_windows: dict[str, deque[int]] = {}
_ip_daily: dict[str, int] = {}
_ip_day: int | None = None
_global_count = 0
_global_day: int | None = None


@dataclass(frozen=True, slots=True)
class LimitResult:
    """Result of consuming one request against a limiter."""

    ok: bool
    remaining: int
    reset_at: int
    retry_after_sec: int


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        return default
    return value if value > 0 else default


def _now_ms(now: int | None) -> int:
    return int(time.time() * 1000) if now is None else int(now)


def _retry_after(reset_at: int, now: int) -> int:
    return max(1, math.ceil((reset_at - now) / 1000))


def reset() -> None:
    """Clear every counter (tests and process restarts)."""

    global _ip_day, _global_count, _global_day
    with _lock:
        _ip_windows.clear()
        _ip_daily.clear()
        _ip_day = None
        _global_count = 0
        _global_day = None


def consume_ip(ip: str, now: int | None = None) -> LimitResult:
    """Consume one request for *ip* against the sliding window and daily cap.

    ``RAYU_BOT_IP_WINDOW_LIMIT`` (6) requests per
    ``RAYU_BOT_IP_WINDOW_MINUTES`` (10) minutes plus
    ``RAYU_BOT_IP_DAILY_LIMIT`` (50) per UTC day. Nothing is counted unless both
    budgets allow the request. *now* is injectable milliseconds for tests.
    ``reset_at`` is in epoch milliseconds.
    """

    global _ip_day
    window_limit = _env_int("RAYU_BOT_IP_WINDOW_LIMIT", 6)
    window_ms = _env_int("RAYU_BOT_IP_WINDOW_MINUTES", 10) * 60_000
    daily_limit = _env_int("RAYU_BOT_IP_DAILY_LIMIT", 50)
    t = _now_ms(now)
    day = t // _DAY_MS
    day_end = (day + 1) * _DAY_MS

    with _lock:
        if _ip_day != day:
            _ip_daily.clear()
            _ip_day = day
            # Drop idle IPs once a day so the map cannot grow without bound.
            for key in [k for k, w in _ip_windows.items() if not w or w[-1] <= t - window_ms]:
                del _ip_windows[key]
        window = _ip_windows.setdefault(ip, deque())
        while window and window[0] <= t - window_ms:
            window.popleft()
        daily = _ip_daily.get(ip, 0)

        if len(window) >= window_limit:
            reset_at = window[0] + window_ms
            return LimitResult(False, 0, reset_at, _retry_after(reset_at, t))
        if daily >= daily_limit:
            return LimitResult(False, 0, day_end, _retry_after(day_end, t))

        window.append(t)
        _ip_daily[ip] = daily + 1
        remaining = min(window_limit - len(window), daily_limit - daily - 1)
        return LimitResult(True, remaining, window[0] + window_ms, 0)


def consume_global(now: int | None = None) -> LimitResult:
    """Consume one request against the process-wide UTC-day cap.

    Cap is ``RAYU_BOT_GLOBAL_DAILY_LIMIT`` (500).
    """

    global _global_count, _global_day
    limit = _env_int("RAYU_BOT_GLOBAL_DAILY_LIMIT", 500)
    t = _now_ms(now)
    day = t // _DAY_MS
    day_end = (day + 1) * _DAY_MS

    with _lock:
        if _global_day != day:
            _global_count = 0
            _global_day = day
        if _global_count >= limit:
            return LimitResult(False, 0, day_end, _retry_after(day_end, t))
        _global_count += 1
        return LimitResult(True, limit - _global_count, day_end, 0)
