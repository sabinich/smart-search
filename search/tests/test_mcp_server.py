import asyncio
import json
import re
from contextlib import asynccontextmanager
from types import SimpleNamespace

from starlette.applications import Starlette
from starlette.routing import Mount
from starlette.testclient import TestClient

from searchapp import agent_analytics, mcp_server


class FakeConn:
    def __init__(self, row=None):
        self.row = row
        self.statements = []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=None):
        self.statements.append((sql, params))
        return self

    def fetchone(self):
        return self.row


class FakePool:
    def __init__(self, row=None):
        self.conn = FakeConn(row)

    def connection(self):
        return self.conn


def state(row=None):
    return SimpleNamespace(pool=FakePool(row), semantic=None, settings=SimpleNamespace(),
                           offer_index=None)


def test_search_catalog_maps_ranked_cards():
    captured = {}

    def fake_search(query, filters, limit, answer):
        captured.update(query=query, filters=filters, limit=limit, answer=answer)
        return {
            "query": query, "status": "ok", "reason": "catalog_match", "route": "lexical",
            "primary": [{"offer_id": "demo-1", "title": "Клавиатура Пример К45", "vendor": "Пример",
                         "category": "Клавиатуры", "price": 2400, "currency": "RUB",
                         "availability": True, "license_type": None, "url": "https://store.softline.ru/",
                         "score": 12.5}],
            "alternatives": [],
            "complements": [{"source_offer_id": "demo-1", "offer_id": "demo-2", "title": "Кабель",
                             "programmatically_verified": True, "relation": "compatible_with"}],
            "guidance": {"question": "Уточните модель?", "options": [{"label": "К45"}]},
            "search_id": "abc",
        }

    runtime = state()
    runtime.search_for_agent = fake_search
    answer = asyncio.run(mcp_server.search_catalog_impl(
        runtime, "клавиатура", limit=8, vendor="Пример", kind="hardware", available=True))

    assert captured["filters"] == {"vendor": "пример", "kind": "hardware", "available": True}
    assert captured["limit"] == 8
    assert answer.status == "ok"
    assert answer.cards[0].offer_id == "demo-1"
    assert answer.cards[0].available is True
    assert answer.cards[0].price == "2400"
    assert answer.guidance.options == ["К45"]
    assert [(item.offer_id, item.source_offer_id, item.programmatically_verified) for item in answer.complements] == [
        ("demo-2", "demo-1", True)
    ]
    assert answer.bought_together == []


def test_get_offer_missing_and_found():
    missing = asyncio.run(mcp_server.get_offer_impl(state(), "nope"))
    assert missing.found is False

    row = {"offer_id": "demo-1", "title": "Пример", "vendor": "Пример", "vendor_code": "K45",
           "kind": "hardware", "price": 2400, "currency": "RUB", "available": True,
           "license_type": None, "duration": None, "platform": None,
           "url": "https://store.softline.ru/", "attributes": {"Бренд": ["Пример"]},
           "category": "Клавиатуры"}
    found = asyncio.run(mcp_server.get_offer_impl(state(row), "demo-1"))
    assert found.found is True
    assert found.attributes == {"Бренд": ["Пример"]}
    assert found.price == "2400"


def test_suggest_catalog(monkeypatch):
    monkeypatch.setattr(mcp_server, "interpret", lambda value: SimpleNamespace(alternate=None, literal="астр"))
    monkeypatch.setattr(mcp_server, "effective_filters", lambda intent, filters: {"kind": None})
    monkeypatch.setattr(mcp_server, "search_parameters", lambda conn, intent, resolved: {})
    monkeypatch.setattr(mcp_server, "complete", lambda conn, query, intent, params: [
        {"title": "Astra Linux", "query": "Astra Linux", "kind": "software"}])

    rows = asyncio.run(mcp_server.suggest_catalog_impl(state(), "астр"))
    assert rows[0].query == "Astra Linux"


def test_offer_resource_impl():
    row = {"offer_id": "demo-1", "title": "Пример", "vendor": "Пример", "vendor_code": "K45",
           "kind": "hardware", "price": 2400, "currency": "RUB", "available": True,
           "license_type": None, "duration": None, "platform": None,
           "url": "https://store.softline.ru/", "attributes": {}, "category": "Клавиатуры"}
    result = asyncio.run(mcp_server.offer_resource_impl(state(row), "demo-1"))
    assert result["offer_id"] == "demo-1"
    assert result["title"] == "Пример"


def test_server_mount_contract():
    server = mcp_server.create_mcp_server(lambda: None)
    asgi = mcp_server.streamable_asgi(server, host="testserver")
    assert asgi is not None
    assert server.session_manager is not None


def test_streamable_http_exposes_tools():
    server = mcp_server.create_mcp_server(lambda: None)
    asgi = mcp_server.streamable_asgi(server, host="testserver")

    @asynccontextmanager
    async def lifespan(app):
        async with server.session_manager.run():
            yield

    app = Starlette(routes=[Mount("/", app=asgi)], lifespan=lifespan)
    headers = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
    with TestClient(app) as client:
        init = client.post("/mcp", headers=headers, json={
            "jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                       "clientInfo": {"name": "pytest", "version": "1"}},
        })
        assert init.status_code == 200
        listing = client.post("/mcp", headers=headers, json={
            "jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {},
        })
        assert listing.status_code == 200
        payload = json.loads(re.search(r"data: (\{.*\})", listing.text).group(1))
        names = {tool["name"] for tool in payload["result"]["tools"]}
        assert {"search_catalog", "get_offer", "suggest_catalog",
                "zero_result_queries", "query_analytics"} <= names

        resources = client.post("/mcp", headers=headers, json={
            "jsonrpc": "2.0", "id": 3, "method": "resources/list", "params": {},
        })
        resource_payload = json.loads(re.search(r"data: (\{.*\})", resources.text).group(1))
        assert any(item["uri"] == "catalog://llms-full"
                   for item in resource_payload["result"]["resources"])

        templates = client.post("/mcp", headers=headers, json={
            "jsonrpc": "2.0", "id": 5, "method": "resources/templates/list", "params": {},
        })
        template_payload = json.loads(re.search(r"data: (\{.*\})", templates.text).group(1))
        assert any(item.get("uriTemplate") == "catalog://offer/{offer_id}"
                   for item in template_payload["result"]["resourceTemplates"])

        reading = client.post("/mcp", headers=headers, json={
            "jsonrpc": "2.0", "id": 4, "method": "resources/read",
            "params": {"uri": "catalog://llms-full"},
        })
        read_payload = json.loads(re.search(r"data: (\{.*\})", reading.text).group(1))
        assert "DEMO" in read_payload["result"]["contents"][0]["text"]


def test_mcp_only_owns_its_public_endpoint(monkeypatch):
    from starlette.routing import Mount

    from searchapp.api import create_app
    from searchapp.config import Settings

    monkeypatch.setenv("SOFTLINE_DSN", "postgresql://demo:demo@127.0.0.1:1/demo")
    app = create_app(Settings.from_env())
    assert any(getattr(route, "name", None) == "mcp" and route.path == "/mcp" for route in app.routes)
    assert not any(isinstance(route, Mount) and route.path in ("", "/") for route in app.routes)


def test_llms_full_has_fifty_cards():
    text = mcp_server.LLMS_FULL.read_text(encoding="utf-8")
    assert len(re.findall(r"(?m)^## \d+\. ", text)) == 50


class AnalyticsCursor:
    def __init__(self, script):
        self.script = list(script)
        self.rows = []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=None):
        self.rows = self.script.pop(0)

    def fetchall(self):
        return self.rows

    def fetchone(self):
        return self.rows[0] if self.rows else None


class AnalyticsConn:
    def __init__(self, script):
        self.script = script

    def cursor(self):
        return AnalyticsCursor(self.script)


def test_zero_result_queries_implementation():
    from datetime import datetime, timezone

    conn = AnalyticsConn([[{"query_text": "антивирус", "n": 7,
                            "last_seen": datetime(2026, 11, 27, tzinfo=timezone.utc)}]])
    rows = agent_analytics.zero_result_queries_impl(conn, days=30, limit=50)
    assert rows[0].query == "антивирус"
    assert rows[0].count == 7
    assert rows[0].last_seen.startswith("2026-11-27")


def test_query_analytics_implementation():
    totals = [{"total_searches": 12, "zero_match": 3, "clarify": 2,
               "avg_elapsed_ms": 145.5, "sessions": 9}]
    offers = [{"offer_id": "111"}, {"offer_id": "222"}]
    result = agent_analytics.query_analytics_impl(AnalyticsConn([totals, offers]), "антивирус", 30)
    assert result.total_searches == 12
    assert result.zero_match == 3
    assert result.top_offers == ["111", "222"]
