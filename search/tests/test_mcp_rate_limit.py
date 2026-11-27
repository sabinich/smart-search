from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.routing import Route
from starlette.testclient import TestClient

from searchapp.mcp_rate_limit import MCPRateLimitMiddleware, MCPRateLimiter


def app_with(limiter):
    async def endpoint(request):
        return JSONResponse({"ok": True})

    app = Starlette(routes=[Route("/mcp", endpoint, methods=["POST"])])
    app.add_middleware(MCPRateLimitMiddleware, limiter=limiter)
    return app


def test_minute_quota_and_forwarded_client():
    limiter = MCPRateLimiter(daily=10, per_minute=2)
    client = TestClient(app_with(limiter))
    headers = {"X-Forwarded-For": "spoofed-client, 198.51.100.7"}

    first = client.post("/mcp", headers=headers)
    second = client.post("/mcp", headers=headers)
    third = client.post("/mcp", headers=headers)

    assert first.status_code == second.status_code == 200
    assert first.headers["X-RateLimit-Remaining"] == "9"
    assert third.status_code == 429
    assert third.headers["Retry-After"]
    assert "198.51.100.7" in limiter._minute
    assert "spoofed-client" not in limiter._minute


def test_other_paths_are_not_limited():
    limiter = MCPRateLimiter(daily=10, per_minute=1)
    app = Starlette(routes=[Route("/health", lambda request: JSONResponse({"ok": True}))])
    app.add_middleware(MCPRateLimitMiddleware, limiter=limiter)
    client = TestClient(app)
    assert client.get("/health").status_code == 200
    assert client.get("/health").status_code == 200


def test_env_defaults(monkeypatch):
    monkeypatch.delenv("SOFTLINE_MCP_DAILY_LIMIT", raising=False)
    monkeypatch.delenv("SOFTLINE_MCP_MINUTE_LIMIT", raising=False)
    limiter = MCPRateLimiter.from_env()
    assert limiter.daily == 1000
    assert limiter.per_minute == 60
