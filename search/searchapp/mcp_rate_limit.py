"""Per-client request limits for the MCP endpoint.

Limits are in-memory and rolling, which is enough for the demo stand: a process
restart clears the counters, and the values are configurable through env vars.
"""
from __future__ import annotations

import os
import time
from collections import defaultdict, deque

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse


class MCPRateLimiter:
    def __init__(self, daily: int = 1000, per_minute: int = 60):
        self.daily = max(1, daily)
        self.per_minute = max(1, per_minute)
        self._minute: dict[str, deque[float]] = defaultdict(deque)
        self._day: dict[str, deque[float]] = defaultdict(deque)

    @classmethod
    def from_env(cls) -> "MCPRateLimiter":
        return cls(
            daily=int(os.getenv("SOFTLINE_MCP_DAILY_LIMIT", "1000")),
            per_minute=int(os.getenv("SOFTLINE_MCP_MINUTE_LIMIT", "60")),
        )

    @staticmethod
    def client_key(request: Request) -> str:
        # nginx sets X-Forwarded-For with $proxy_add_x_forwarded_for. The last
        # value is the peer nginx actually accepted, so a client cannot pass a
        # fake quota bucket by prepending its own header.
        forwarded = request.headers.get("x-forwarded-for")
        if forwarded:
            values = [item.strip() for item in forwarded.split(",") if item.strip()]
            if values:
                return values[-1]
        return request.client.host if request.client else "unknown"

    def check(self, key: str) -> tuple[bool, int, int]:
        now = time.monotonic()
        minute = self._minute[key]
        day = self._day[key]
        while minute and now - minute[0] >= 60:
            minute.popleft()
        while day and now - day[0] >= 86400:
            day.popleft()
        if len(minute) >= self.per_minute:
            retry = max(1, int(60 - (now - minute[0])) + 1)
            return False, retry, 0
        if len(day) >= self.daily:
            retry = max(1, int(86400 - (now - day[0])) + 1)
            return False, retry, 0
        minute.append(now)
        day.append(now)
        return True, 0, self.daily - len(day)


class MCPRateLimitMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, limiter: MCPRateLimiter):
        super().__init__(app)
        self.limiter = limiter

    async def dispatch(self, request: Request, call_next):
        if request.url.path.rstrip("/") != "/mcp":
            return await call_next(request)
        allowed, retry, remaining = self.limiter.check(self.limiter.client_key(request))
        if not allowed:
            return JSONResponse(
                {"error": "rate_limited", "retry_after_seconds": retry,
                 "daily_limit": self.limiter.daily, "minute_limit": self.limiter.per_minute},
                status_code=429,
                headers={"Retry-After": str(retry), "X-RateLimit-Remaining": "0"},
            )
        response = await call_next(request)
        response.headers["X-RateLimit-Limit"] = str(self.limiter.daily)
        response.headers["X-RateLimit-Remaining"] = str(remaining)
        return response
