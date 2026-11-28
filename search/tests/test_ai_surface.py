from types import SimpleNamespace

from starlette.testclient import TestClient

from searchapp.api import create_app
from searchapp.config import Settings

ROW = {
    "offer_id": "100705",
    "title": "Cactus ABS d1.75mm 0.75kg",
    "vendor": "Cactus",
    "price": 1059,
    "currency": "RUB",
    "available": True,
    "license_type": None,
    "duration": None,
    "platform": None,
    "url": "https://store.softline.ru/cactus/cs-3d-abs-750-orange-100705/",
    "description": "ABS-пластик для 3D принтера.",
    "category": "Материалы",
    "root_name": "Комплектующие",
    "category_path": "Оборудование / 3D / Материалы",
}


class FakeConn:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=None):
        return self

    def transaction(self):
        return self

    def fetchall(self):
        return [ROW]


class FakePool:
    def connection(self):
        return FakeConn()


def test_ai_page_and_live_llms_full(monkeypatch):
    monkeypatch.setenv("SOFTLINE_DSN", "postgresql://demo:demo@127.0.0.1:1/demo")
    app = create_app(Settings.from_env())
    app.state.pool = FakePool()
    client = TestClient(app)

    page = client.get("/ai")
    assert page.status_code == 200
    assert "https://forge.sabini.ch/mcp" in page.text
    assert "ask-keychik" in page.text

    script = client.get("/static/ai.js")
    assert script.status_code == 200
    assert "pixel-assistant" in script.text

    digest = client.get("/llms-full.txt")
    assert digest.status_code == 200
    assert "100705" in digest.text
    assert digest.headers["cache-control"] == "public, max-age=3600"


def test_rate_limit_headers_are_registered(monkeypatch):
    monkeypatch.setenv("SOFTLINE_DSN", "postgresql://demo:demo@127.0.0.1:1/demo")
    app = create_app(Settings.from_env())
    assert any(getattr(middleware, "cls", None).__name__ == "MCPRateLimitMiddleware"
               and "limiter" in getattr(middleware, "kwargs", {}) for middleware in app.user_middleware)
    assert any(getattr(getattr(route, "endpoint", None), "__name__", "") == "ai_page" for route in app.routes)
