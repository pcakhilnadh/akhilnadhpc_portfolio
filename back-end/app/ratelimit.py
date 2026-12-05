"""A small in-memory rate limiter for /api/v1/chat.

It counts per server instance, so on Vercel (many short-lived instances) it is a speed
bump, not a guarantee. The real cost guard is the spending limit set at the LLM provider.
Swap in a shared store (e.g. Upstash Redis) here if abuse ever becomes a problem.
"""

import time
from collections import defaultdict, deque


class RateLimiter:
    def __init__(self, per_minute: int, per_day: int):
        self.limits = ((60.0, per_minute), (86_400.0, per_day))
        self.hits: dict[str, deque[float]] = defaultdict(deque)

    def allow(self, key: str, now: float | None = None) -> bool:
        now = time.time() if now is None else now
        hits = self.hits[key]
        while hits and now - hits[0] > 86_400:
            hits.popleft()
        for window, limit in self.limits:
            if sum(1 for t in hits if now - t <= window) >= limit:
                return False
        hits.append(now)
        return True
