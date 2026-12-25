import math
import os
import threading
import time
from collections import deque

from fastapi import HTTPException


RATE_LIMIT_RULES: dict[str, tuple[int, int]] = {
    "upload": (20, 60),
    "build": (15, 60),
    "deploy": (15, 60),
    "ai": (12, 60),
    "webhook": (30, 60),
}


class SlidingWindowRateLimiter:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._buckets: dict[tuple[str, str], deque[float]] = {}

    def reset(self) -> None:
        with self._lock:
            self._buckets.clear()

    def check(self, scope: str, actor_id: str, limit: int, window_seconds: int) -> tuple[bool, int]:
        now = time.monotonic()
        cutoff = now - window_seconds
        key = (scope, actor_id)
        with self._lock:
            bucket = self._buckets.setdefault(key, deque())
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= limit:
                retry_after = max(1, math.ceil(window_seconds - (now - bucket[0])))
                return False, retry_after
            bucket.append(now)
            return True, 0


limiter = SlidingWindowRateLimiter()


def enforce_rate_limit(scope: str, actor_id: str) -> None:
    enabled = os.environ.get("DEPLOYAI_RATE_LIMIT_ENABLED", "true").strip().lower()
    if enabled in {"0", "false", "no", "off"}:
        return
    limit, window_seconds = RATE_LIMIT_RULES.get(scope, (60, 60))
    allowed, retry_after = limiter.check(scope, actor_id, limit, window_seconds)
    if not allowed:
        raise HTTPException(
            status_code=429,
            detail={
                "error_code": "RATE_LIMIT_EXCEEDED",
                "message": (
                    f"Too many {scope} requests. Wait {retry_after}s before retrying."
                ),
            },
            headers={"Retry-After": str(retry_after)},
        )
