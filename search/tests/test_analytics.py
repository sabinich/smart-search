import os
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlencode
from uuid import uuid4

import psycopg
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from psycopg import sql
from psycopg.rows import dict_row

from searchapp import analytics
from searchapp.discovery import discover
from searchapp.search import search


AUTH = {"Authorization": "Bearer local-test-token"}
ORDERS_AUTH = {"Authorization": "Bearer local-orders-token"}


def client(pool=None, token="local-test-token"):
    app = FastAPI()
    app.state.settings = SimpleNamespace(analytics_token=token, orders_token="local-orders-token")
    app.state.pool = pool
    app.include_router(analytics.router)
    return TestClient(app)


def record(connection, *, route="adaptive", status="ok", reason=None, elapsed=12.34567):
    search_id = uuid4()
    analytics.record_search(
        connection,
        search_id,
        {"query": "Office alice@example.com 89123456789", "filters": {"note": "Alice"}},
        {
            "search_id": str(search_id),
            "route": route,
            "status": status,
            "reason": reason if reason is not None else ("no_eligible_offers" if status == "no_match" else "for Alice"),
            "timings_ms": {"lexical": 0.1234567, "Alice": 0.42},
            "primary": [{"offer_id": 12, "title": "Office", "url": "https://example.test/private"}]
            if status == "ok" else [],
            "alternatives": [{"offer_id": 12, "title": "Office"}] if status == "ok" else [],
            "complements": [],
        },
        elapsed,
    )
    return search_id


def selection(search_id, *, group="primary", position=1, offer_id="12"):
    return {
        "search_id": str(search_id), "result_group": group,
        "position": position, "offer_id": offer_id,
    }


def event(selected, event_type="impression"):
    return {"event_id": str(uuid4()), "event_type": event_type, **selected}


@pytest.mark.parametrize("path", ["/analytics/dashboard", "/analytics/chart", "/analytics/journeys", "/analytics/products"])
def test_analytics_requires_a_configured_matching_bearer(path):
    denied = client().get(f"/api/v1{path}")
    assert denied.status_code == 401 and denied.headers["cache-control"] == "no-store"
    assert client().get(f"/api/v1{path}", headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert client(token=None).get(f"/api/v1{path}", headers=AUTH).status_code == 401


def test_product_rankings_require_read_token_and_allowlisted_sort():
    path = "/api/v1/analytics/products"
    assert client().get(path, headers=ORDERS_AUTH).status_code == 401
    assert client().get(path + "?sort=sum(price)", headers=AUTH).status_code == 422


def test_commerce_report_rejects_anonymous_and_integration_credentials():
    path = "/api/v1/analytics/commerce"
    assert client().get(path).status_code == 401
    assert client().get(path, headers=ORDERS_AUTH).status_code == 401
    assert client().get(path + "?sort=unknown", headers=AUTH).status_code == 422


def test_journeys_rejects_orders_token_and_invalid_pagination():
    path = "/api/v1/analytics/journeys"
    assert client().get(path, headers=ORDERS_AUTH).status_code == 401
    assert client().get(path + "?limit=101", headers=AUTH).status_code == 422
    assert client().get(path + "?stage=unknown", headers=AUTH).status_code == 422
    assert client().get(path + "?offer_id=%00", headers=AUTH).status_code == 422
    assert client().get(path + "?as_of=0001-01-01T00:00:00Z", headers=AUTH).status_code == 422


@pytest.mark.parametrize("query", ["days=0", "days=91", "route=unknown-route", "filter_use=unsupported"])
def test_dashboard_rejects_unsupported_filters_before_reading_database(query):
    assert client().get(f"/api/v1/analytics/dashboard?{query}", headers=AUTH).status_code == 422


@pytest.mark.parametrize("query", ["metric=SUM(secret)", "group_by=offer_id"])
def test_chart_rejects_unsupported_metric_or_grouping(query):
    assert client().get(f"/api/v1/analytics/chart?{query}", headers=AUTH).status_code == 422


def test_browser_events_cannot_report_sales_or_submit_extra_fields():
    data = event(selection(uuid4()), "purchase")
    assert client().post("/api/v1/events", json=data).status_code == 422
    data.update(event_type="click", email="alice@example.com")
    assert client().post("/api/v1/events", json=data).status_code == 422


def test_order_endpoint_requires_admin_token():
    data = {
        "event_id": str(uuid4()), "order_id": str(uuid4()), "source": "order",
        "status": "paid", "occurred_at": datetime.now(timezone.utc).isoformat(),
        **selection(uuid4()),
    }
    assert client().post("/api/v1/analytics/orders", json=data).status_code == 401
    assert client(token="").post("/api/v1/analytics/orders", json=data, headers=AUTH).status_code == 401


@pytest.mark.parametrize(
    ("route", "status", "reason", "expected_reason"),
    [
        ("adaptive", "ok", "for Alice", "other"),
        ("navigation", "navigation", "catalog_navigation", "catalog_navigation"),
        ("catalog_title", "ok", "catalog_match", "catalog_match"),
        ("catalog_glossary", "ok", "catalog_match", "catalog_match"),
        ("catalog_capability", "ok", "catalog_match", "catalog_match"),
        ("clarify", "clarify", "no_named_offer", "no_named_offer"),
        ("clarify", "clarify", "ambiguous_recovery", "ambiguous_recovery"),
    ],
)
def test_search_record_minimizes_text_and_preserves_allowlisted_labels_and_timings(route, status, reason, expected_reason):
    class CaptureConnection:
        def __init__(self):
            self.writes = []

        @contextmanager
        def transaction(self):
            yield

        def execute(self, query, params):
            self.writes.append(params)
            return SimpleNamespace(fetchone=lambda: {"inserted": True})

        @contextmanager
        def cursor(self):
            yield SimpleNamespace(executemany=lambda query, rows: self.writes.extend(rows))

    connection = CaptureConnection()
    record(connection, route=route, status=status, reason=reason)
    assert connection.writes[0][1:4] == (route, status, expected_reason)
    saved = repr(connection.writes)
    assert "0.1234567" in saved and "12.34567" in saved
    assert "office" in saved
    assert "alice" not in saved.casefold()
    assert "89123456789" not in saved and "example.test" not in saved


def test_search_record_stores_only_allowlisted_terms_and_session_id():
    class CaptureConnection:
        def __init__(self):
            self.writes = []

        @contextmanager
        def transaction(self):
            yield

        def execute(self, query, params):
            self.writes.append(params)
            return SimpleNamespace(fetchone=lambda: {"inserted": True})

        @contextmanager
        def cursor(self):
            yield SimpleNamespace(executemany=lambda query, rows: self.writes.extend(rows))

    session = uuid4()
    connection = CaptureConnection()
    analytics.record_search(
        connection, uuid4(),
        {"query": "Office 2021 Pro Alice Brown alice@example.com 89123456789", "filters": {}, "session_id": session},
        {"route": "adaptive", "status": "ok", "reason": "catalog_match", "primary": []}, 1.0,
    )
    params = connection.writes[0]
    assert params[10] is session
    assert params[4] == ["office"]
    assert "alice" not in repr(params).casefold() and "89123456789" not in repr(params)

    connection = CaptureConnection()
    analytics.record_search(
        connection, uuid4(), {"query": "   ", "filters": {}},
        {"route": "adaptive", "status": "no_match", "reason": "no_candidates", "primary": []}, 1.0,
    )
    assert connection.writes[0][4] == [] and connection.writes[0][10] is None

    long_query = "a" * 300
    connection = CaptureConnection()
    analytics.record_search(
        connection, uuid4(), {"query": long_query, "filters": {}},
        {"route": "adaptive", "status": "no_match", "reason": "no_candidates", "primary": []}, 1.0,
    )
    assert connection.writes[0][4] == [] and long_query not in repr(connection.writes[0])


@pytest.fixture
def postgres_pool():
    dsn = os.getenv("ANALYTICS_TEST_DSN")
    if not dsn:
        pytest.skip("ANALYTICS_TEST_DSN is required for PostgreSQL integration tests")
    schema = sql.Identifier(f"analytics_test_{uuid4().hex}")
    migrations = Path(__file__).resolve().parents[1] / "migrations"

    class Pool:
        @contextmanager
        def connection(self):
            with psycopg.connect(dsn, row_factory=dict_row) as connection:
                connection.execute(sql.SQL("SET search_path TO {}").format(schema))
                # Preserve the session setting and yield an idle connection like the app pool.
                connection.commit()
                yield connection

    with psycopg.connect(dsn, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE SCHEMA {}").format(schema))
        try:
            pool = Pool()
            with pool.connection() as connection:
                connection.execute("CREATE TABLE catalog_categories (category_id text PRIMARY KEY, parent_id text)")
                for name in ("002_analytics.sql", "004_analytics_navigation.sql", "005_search_journey.sql",
                             "009_family_offers.sql", "010_variant_scope.sql", "011_analytics_journeys.sql",
                             "015_analytics_bought_together.sql", "016_analytics_commerce.sql",
                             "018_discovery_clicks.sql", "021_search_quality.sql"):
                    connection.execute((migrations / name).read_text(encoding="utf-8"))
                connection.execute("CREATE TABLE catalog_offers (offer_id text PRIMARY KEY, vendor_code text, title text)")
                connection.execute("INSERT INTO catalog_offers VALUES ('12', 'TEST-SKU-12', 'Office'), ('13', 'TEST-SKU-13', 'Mouse')")
            yield pool
        finally:
            admin.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(schema))


def test_event_receipts_match_the_served_slot_and_uuid_retries(postgres_pool):
    http = client(postgres_pool)
    with postgres_pool.connection() as connection:
        search_id = record(connection)
    valid = event(selection(search_id))
    assert http.post("/api/v1/events", json={**valid, "position": 2}).status_code == 404
    assert http.post("/api/v1/events", json={**valid, "offer_id": "13"}).status_code == 404
    assert http.post("/api/v1/events", json={**valid, "search_id": str(uuid4())}).status_code == 404
    assert http.post("/api/v1/events", json=valid).json() == {"accepted": True, "duplicate": False}
    assert http.post("/api/v1/events", json={**valid, "offer_id": 12}).json() == {
        "accepted": True, "duplicate": True,
    }
    assert http.post("/api/v1/events", json={**valid, "result_group": "alternatives"}).status_code == 409
    assert http.post("/api/v1/events", json={**valid, "event_type": "click"}).status_code == 409


def test_discovery_uses_distinct_recent_search_clicks_and_cannot_credit_the_empty_search(postgres_pool):
    http = client(postgres_pool)
    with postgres_pool.connection() as connection:
        connection.execute("ALTER TABLE catalog_categories ADD name text, ADD root_id text")
        connection.execute("INSERT INTO catalog_categories VALUES ('monitors',NULL,'Мониторы','monitors')")
        connection.execute("""
            ALTER TABLE catalog_offers ADD doc_key text, ADD family_id text, ADD title_norm text,
              ADD vendor text, ADD category_id text, ADD kind text, ADD vendor_code_norm text,
              ADD available boolean, ADD price numeric, ADD currency text, ADD url text, ADD image_url text,
              ADD license_type text, ADD platform text, ADD duration text, ADD attributes jsonb
        """)
        connection.execute("""
            UPDATE catalog_offers SET doc_key='d-'||offer_id,title_norm=lower(title),category_id='monitors',
              kind='hardware',available=(offer_id='12'),price=100,currency='RUB',attributes='{}'::jsonb
        """)
        receipts = [record(connection) for _ in range(3)]
        empty = uuid4()
        analytics.record_search(connection, empty, {"query": "no match"}, {
            "route": "lexical", "status": "no_match", "reason": "no_candidates", "primary": [],
            "discovery": {"kind": "catalog", "items": [{"offer_id": "12", "title": "Office"}]},
        }, 1.0)

    for search_id in receipts[:2]:
        assert http.post("/api/v1/events", json=event(selection(search_id), "click")).is_success
    assert http.post("/api/v1/events", json=event(selection(receipts[0]), "click")).is_success
    with postgres_pool.connection() as connection:
        assert discover(connection, {}, None)["kind"] == "catalog"

    assert http.post("/api/v1/events", json=event(selection(receipts[2]), "click")).is_success
    assert http.post("/api/v1/events", json=event(selection(empty), "click")).status_code == 404
    with postgres_pool.connection() as connection:
        popular = discover(connection, {}, None)
        assert popular["kind"] == "popular"
        assert [item["offer_id"] for item in popular["items"]] == ["12"]
        assert discover(connection, {}, None, ["monitors"])["kind"] == "personalized"
        assert discover(connection, {"kind": "software"}, "hardware", ["monitors"]) is None
        connection.execute("UPDATE catalog_offers SET available=false WHERE offer_id='12'")
        assert discover(connection, {}, None) is None


def test_bought_together_receipts_and_orders_preserve_exact_group_attribution(postgres_pool):
    http = client(postgres_pool)
    search_id = uuid4()
    with postgres_pool.connection() as connection:
        analytics.record_search(connection, search_id, {"query": "Office"}, {
            "route": "lexical", "status": "ok", "reason": "catalog_match",
            "primary": [{"offer_id": "12", "title": "Office"}],
            "bought_together": [{"offer_id": "13", "title": "Mouse"}, {"offer_id": "12", "title": "Office"}],
        }, 1.0)

    selected = selection(search_id, group="bought_together", position=2)
    impression = event(selected)
    assert http.post("/api/v1/events", json={**impression, "position": 1}).status_code == 404
    assert http.post("/api/v1/events", json=impression).json() == {"accepted": True, "duplicate": False}
    assert http.post("/api/v1/events", json=impression).json() == {"accepted": True, "duplicate": True}
    assert http.post("/api/v1/events", json={**impression, **selection(search_id)}).status_code == 409
    assert http.post("/api/v1/events", json=event(selected)).is_success

    dashboard = "/api/v1/analytics/dashboard"
    assert http.get(dashboard, headers=AUTH).json()["overview"]["linked_purchases"] is None
    paid = {**selected, "event_id": str(uuid4()), "order_id": str(uuid4()), "source": "order",
            "status": "paid", "occurred_at": datetime.now(timezone.utc).isoformat()}
    orders = "/api/v1/analytics/orders"
    assert http.post(orders, json={**paid, "position": 1}, headers=ORDERS_AUTH).status_code == 404
    assert http.post(orders, json=paid, headers=ORDERS_AUTH).json() == {"accepted": True, "duplicate": False}
    assert http.post(orders, json=paid, headers=ORDERS_AUTH).json() == {"accepted": True, "duplicate": True}
    relinked = {**paid, **selection(search_id), "event_id": str(uuid4())}
    assert http.post(orders, json=relinked, headers=ORDERS_AUTH).status_code == 409

    report = http.get(dashboard, headers=AUTH).json()
    assert report["overview"]["impressions"] == 1 and report["overview"]["linked_purchases"] == 1
    positions = {(row["result_group"], row["position"]): row for row in report["product_positions"]}
    assert positions[("bought_together", 2)]["linked_purchases"] == 1
    assert positions[("primary", 1)]["linked_purchases"] is None
    groups = {row["result_group"]: row for row in report["placement_groups"]}
    upsell = groups["bought_together"]
    assert (upsell["searches"], upsell["served_results"], upsell["impressions"], upsell["linked_purchases"]) == (1, 2, 1, 1)
    assert groups["primary"]["linked_purchases"] is None
    journeys = http.get("/api/v1/analytics/journeys", headers=AUTH,
                        params={"stage": "paid", "result_group": "bought_together"})
    assert journeys.status_code == 200
    row, = journeys.json()["items"]
    assert (row["offer_id"], row["position"], row["order"]["order_id"]) == ("12", 2, paid["order_id"])


def test_catalog_routes_filter_dashboard_chart_and_journeys(postgres_pool):
    http = client(postgres_pool)
    routes = ("catalog_title", "catalog_glossary", "catalog_capability")
    with postgres_pool.connection() as connection:
        receipts = {route: record(connection, route=route, reason="catalog_match") for route in routes}
        for reason in ("no_named_offer", "ambiguous_recovery"):
            record(connection, route="clarify", status="clarify", reason=reason)

    for route, search_id in receipts.items():
        dashboard = http.get(f"/api/v1/analytics/dashboard?route={route}", headers=AUTH)
        assert dashboard.status_code == 200 and dashboard.json()["overview"]["searches"] == 1
        assert set(routes) <= set(dashboard.json()["chart_options"]["routes"])
        chart = http.get(f"/api/v1/analytics/chart?route={route}&group_by=route", headers=AUTH)
        assert chart.status_code == 200 and chart.json()["points"] == [{"key": route, "value": 1}]
        journeys = http.get(f"/api/v1/analytics/journeys?route={route}", headers=AUTH)
        assert journeys.status_code == 200 and {row["search_id"] for row in journeys.json()["items"]} == {str(search_id)}

    clarify = http.get("/api/v1/analytics/dashboard?route=clarify", headers=AUTH)
    assert clarify.status_code == 200
    assert {row["reason"]: row["searches"] for row in clarify.json()["reasons"]} == {
        "no_named_offer": 1, "ambiguous_recovery": 1,
    }


def test_search_filter_and_snapshot_flow_through_placement_reports(postgres_pool):
    http = client(postgres_pool)
    with postgres_pool.connection() as connection:
        filtered = record(connection)
        unfiltered = record(connection)
        connection.execute("UPDATE analytics_searches SET has_filters = false WHERE search_id = %s", (unfiltered,))
    for search_id in (filtered, unfiltered):
        assert http.post("/api/v1/events", json=event(selection(search_id, group="alternatives"))).is_success
    assert http.post("/api/v1/events", json=event(selection(unfiltered, group="alternatives"), "click")).is_success

    scope = {"route": "adaptive", "filter_use": "with_filters"}
    overview = http.get("/api/v1/analytics/dashboard", headers=AUTH, params={**scope, "compare": "previous"}).json()
    assert overview["period"]["filter_use"] == overview["comparison"]["period"]["filter_use"] == "with_filters"
    assert overview["overview"]["searches"] == 1
    assert datetime.fromisoformat(overview["overview"]["latest_search_at"]) < datetime.fromisoformat(overview["period"]["to"])
    assert overview["overview"]["searches_with_rendered_clicks"] == 0
    assert len(overview["product_positions"]) == len(overview["placement_groups"]) == 2
    drill_scope = {**scope, "as_of": overview["period"]["to"], "result_group": "alternatives"}
    products = http.get("/api/v1/analytics/products", headers=AUTH, params=drill_scope).json()
    assert products["period"] == overview["period"]
    offer, = products["items"]
    assert (offer["offer_id"], offer["served_results"], offer["impressions"], offer["ctr"]) == ("12", 1, 1, 0)
    journeys = http.get("/api/v1/analytics/journeys", headers=AUTH, params={**drill_scope, "stage": "impression"}).json()
    placement, = journeys["items"]
    assert (placement["search_id"], placement["result_group"]) == (str(filtered), "alternatives")
    chart = http.get("/api/v1/analytics/chart", headers=AUTH, params={**scope, "group_by": "route"}).json()
    assert chart["points"] == [{"key": "adaptive", "value": 1}]


def test_dashboard_counts_rendered_placements_and_scopes_utc_days(postgres_pool):
    http = client(postgres_pool)
    with postgres_pool.connection() as connection:
        search_id = record(connection)
        record(connection, route="lexical", status="no_match", elapsed=1.2)
        navigation = search(None, "МТС", {}, 4, "adaptive", None, None)
        navigation_id = uuid4()
        analytics.record_search(connection, navigation_id, {"query": "МТС"}, navigation, 2.3)
        receipt = connection.execute(
            "SELECT route, status, reason FROM analytics_searches WHERE search_id = %s", (navigation_id,),
        ).fetchone()
        old = record(connection, route="adaptive", elapsed=90)
        connection.execute(
            "UPDATE analytics_searches SET submitted_at = now() - interval '4 days' WHERE search_id = %s",
            (old,),
        )
    assert receipt == {"route": "navigation", "status": "navigation", "reason": "catalog_navigation"}
    selected = selection(search_id)
    for data in (
        event(selected), event(selected), event(selected, "click"), event(selected, "quote"),
        event(selection(search_id, group="alternatives"), "click"),
    ):
        assert http.post("/api/v1/events", json=data).status_code == 200

    response = http.get("/api/v1/analytics/dashboard?days=2", headers=AUTH)
    assert response.status_code == 200
    dashboard = response.json()
    overview = dashboard["overview"]
    assert overview["searches"] == 3 and overview["no_match_rate"] == 0.5
    assert overview["navigation"] == 1 and overview["errors"] == 0
    assert overview["p95_ms"] == pytest.approx(11.341103)
    assert overview["served_results"] == 2 and overview["impressions"] == 1
    assert overview["clicks"] == 2 and overview["ctr"] == 1
    assert overview["quote_requests"] == 1 and overview["linked_purchases"] is None
    assert [row["searches"] for row in dashboard["series"]] == [0, 3]
    assert dashboard["reasons"] == [
        {"status": "no_match", "route": "lexical", "reason": "no_eligible_offers", "searches": 1},
    ]
    assert dashboard["terms"] == [{"term": "office", "searches": 1, "no_match": 1, "clarify": 0}]
    assert dashboard["products"][0]["offer_id"] == "12"
    assert dashboard["products"][0]["impressions"] == 1
    assert dashboard["funnel"][-1] == {"stage": "linked_purchase", "searches": None}
    assert {warning["code"] for warning in dashboard["warnings"]} >= {
        "no_baseline", "no_customer_counts", "no_purchase_data",
    }

    routed = http.get("/api/v1/analytics/dashboard?days=2&route=lexical", headers=AUTH).json()
    assert routed["overview"]["searches"] == 1
    assert routed["overview"]["ctr"] is None and routed["products"] == []
    navigation = http.get("/api/v1/analytics/dashboard?days=2&route=navigation", headers=AUTH).json()
    assert navigation["overview"]["navigation"] == 1
    assert navigation["overview"]["no_match_rate"] is None and navigation["products"] == []
    chart = http.get("/api/v1/analytics/chart?days=2&metric=clicks&group_by=route", headers=AUTH)
    assert chart.json()["points"] == [
        {"key": "adaptive", "value": 2}, {"key": "lexical", "value": 0}, {"key": "navigation", "value": 0},
    ]
    coverage = http.get("/api/v1/analytics/chart?days=2&metric=impression_coverage&group_by=status", headers=AUTH)
    assert coverage.json()["points"] == [
        {"key": "navigation", "value": None}, {"key": "no_match", "value": None}, {"key": "ok", "value": 1},
    ]


def test_order_status_is_idempotent_and_only_trusted_paid_orders_count(postgres_pool):
    http = client(postgres_pool)
    with postgres_pool.connection() as connection:
        search_id = record(connection)
    order_id = str(uuid4())
    now = datetime.now(timezone.utc)
    paid = {
        "event_id": str(uuid4()), "order_id": order_id, "source": "order", "status": "paid",
        "occurred_at": now.isoformat(), **selection(search_id),
    }
    path = "/api/v1/analytics/orders"
    assert http.post(path, json=paid, headers=AUTH).status_code == 401
    assert http.get("/api/v1/analytics/dashboard", headers=ORDERS_AUTH).status_code == 401
    assert http.post(path, json=paid, headers=ORDERS_AUTH).json() == {"accepted": True, "duplicate": False}
    assert http.post(path, json=paid, headers=ORDERS_AUTH).json() == {"accepted": True, "duplicate": True}
    assert http.post(path, json={**paid, "status": "cancelled"}, headers=ORDERS_AUTH).status_code == 409
    crm = {**paid, "event_id": str(uuid4()), "source": "crm"}
    assert http.post(path, json=crm, headers=ORDERS_AUTH).status_code == 200
    different_slot = {**paid, "event_id": str(uuid4()), "result_group": "alternatives"}
    assert http.post(path, json=different_slot, headers=ORDERS_AUTH).status_code == 409

    def overview():
        response = http.get("/api/v1/analytics/dashboard", headers=AUTH)
        assert response.status_code == 200
        return response.json()["overview"]

    assert overview()["linked_purchases"] == 1
    older = {**paid, "event_id": str(uuid4()), "status": "pending", "occurred_at": (
        now - timedelta(microseconds=1)
    ).isoformat()}
    assert http.post(path, json=older, headers=ORDERS_AUTH).status_code == 200
    assert overview()["linked_purchases"] == 1
    cancelled = {**paid, "event_id": str(uuid4()), "status": "cancelled", "occurred_at": datetime.now(timezone.utc).isoformat()}
    assert http.post(path, json=cancelled, headers=ORDERS_AUTH).status_code == 200
    assert overview()["linked_purchases"] == 0


def test_conversion_and_drilldown_attribute_each_placement_and_distinct_search(postgres_pool):
    http = client(postgres_pool)
    with postgres_pool.connection() as connection:
        search_id = record(connection)
        other = record(connection)
    primary = selection(search_id)
    alternate = selection(search_id, group="alternatives")
    for selected, kind in ((primary, "impression"), (primary, "click"), (primary, "quote"),
                           (primary, "quote"), (alternate, "quote"), (selection(other), "click")):
        assert http.post("/api/v1/events", json=event(selected, kind)).is_success

    paid = {**primary, "event_id": str(uuid4()), "order_id": str(uuid4()), "source": "order",
            "status": "paid", "occurred_at": datetime.now(timezone.utc).isoformat()}
    second_order = {**paid, "event_id": str(uuid4()), "order_id": str(uuid4())}
    crm = {**paid, **alternate, "event_id": str(uuid4()), "source": "crm", "status": "qualified"}
    primary_crm = {**crm, **primary, "event_id": str(uuid4()), "order_id": str(uuid4())}
    for data in (paid, second_order, crm, primary_crm):
        assert http.post("/api/v1/analytics/orders", json=data, headers=ORDERS_AUTH).is_success
    completed = {**paid, "event_id": str(uuid4()), "status": "completed",
                 "occurred_at": datetime.now(timezone.utc).isoformat()}
    assert http.post("/api/v1/analytics/orders", json=completed, headers=ORDERS_AUTH).is_success

    journey = "/api/v1/analytics/journeys"
    placement = {"search_id": str(search_id), "result_group": "primary", "position": 1}
    for stage in ("served_result", "impression", "click", "quote"):
        response = http.get(journey, headers=AUTH, params={**placement, "stage": stage, "limit": 2})
        assert response.status_code == 200
        data = response.json()
        assert len(data["items"]) == 1, stage
        assert data["next_offset"] is None
        assert data["items"][0]["order"] is None

    response = http.get(journey, headers=AUTH, params={**placement, "stage": "order"})
    assert response.status_code == 200
    assert {(row["order"]["source"], row["order"]["order_id"], row["order"]["paid"])
            for row in response.json()["items"]} == {
        ("order", paid["order_id"], True), ("order", second_order["order_id"], True),
        ("crm", primary_crm["order_id"], False),
    }

    report = http.get("/api/v1/analytics/dashboard", headers=AUTH).json()
    assert {row["stage"]: row["searches"] for row in report["conversion"]["stages"]} == {
        "search": 2, "served_result": 2, "impression": 1, "click": 2, "quote": 1, "linked_purchase": 1,
    }
    assert report["conversion"]["search_ctr"] == 1
    assert report["conversion"]["paid_search_rate"] == 0.5
    assert report["overview"]["linked_purchases"] == 2
    assert report["crm_coverage"] == {"status": "observed", "linked_crm_records": 2}
    assert report["products"][0]["quote_requests"] == 2
    positions = {row["result_group"]: row for row in report["product_positions"]}
    assert positions["primary"]["linked_purchases"] == 2
    assert positions["alternatives"]["linked_crm_records"] == 1
    assert positions["alternatives"]["linked_purchases"] is None

    path = f"/api/v1/analytics/journeys?stage=paid&offer_id=12&search_id={search_id}&limit=1"
    page1 = http.get(path, headers=AUTH).json()
    assert page1["next_offset"] == 1
    next_page = urlencode({"offset": 1, "as_of": page1["period"]["to"]})
    page2 = http.get(path + "&" + next_page, headers=AUTH).json()
    assert page2["next_offset"] is None
    rows = page1["items"] + page2["items"]
    assert {row["order"]["order_id"] for row in rows} == {paid["order_id"], second_order["order_id"]}
    assert all(row["search_id"] == str(search_id) and row["result_group"] == "primary" and
               row["position"] == 1 and row["sku"] == "TEST-SKU-12" and row["title"] == "Office" and
               row["quoted_at"] for row in rows)
    assert all("query" not in row and "terms" not in row for row in rows)
    trace = next(row["order"] for row in rows if row["order"]["order_id"] == paid["order_id"])
    assert trace["status"] == "completed"
    assert datetime.fromisoformat(trace["paid_at"]) == datetime.fromisoformat(paid["occurred_at"])
    assert datetime.fromisoformat(trace["occurred_at"]) > datetime.fromisoformat(trace["paid_at"])


def test_payment_coverage_requires_order_evidence_and_completion_does_not_imply_payment(postgres_pool):
    http = client(postgres_pool)
    with postgres_pool.connection() as connection:
        search_id = record(connection)

    def report():
        return http.get("/api/v1/analytics/dashboard", headers=AUTH).json()

    def status(value, *, source="order", occurred_at=None):
        data = {**selection(search_id), "event_id": str(uuid4()), "order_id": order_id, "source": source,
                "status": value, "occurred_at": (occurred_at or datetime.now(timezone.utc)).isoformat()}
        assert http.post("/api/v1/analytics/orders", json=data, headers=ORDERS_AUTH).is_success

    order_id = str(uuid4())
    assert report()["payment_coverage"]["status"] == "unavailable"
    assert report()["crm_coverage"] == {"status": "unavailable", "linked_crm_records": 0}
    status("paid", source="crm")
    status("paid", occurred_at=datetime.now(timezone.utc) - timedelta(days=1))
    assert report()["overview"]["linked_purchases"] is None
    status("completed")
    assert report()["payment_coverage"]["status"] == "observed"
    assert report()["overview"]["linked_purchases"] == 0
    status("paid")
    status("completed")
    assert report()["overview"]["linked_purchases"] == 1
    status("cancelled")
    status("completed")
    assert report()["overview"]["linked_purchases"] == 0


def test_product_rankings_sort_the_cohort_and_report_distinct_payment_samples(postgres_pool):
    http = client(postgres_pool)
    groups = {"visible": 2, "clicked": 3, "paid": 3, "conversion": 1}
    receipts = {}
    with postgres_pool.connection() as connection:
        for offer_id, count in {**groups, **{f"quote-{n}": 1 for n in range(31)}}.items():
            receipts[offer_id] = []
            for _ in range(count):
                search_id = uuid4()
                analytics.record_search(connection, search_id, {"query": "Office"}, {
                    "route": "adaptive", "status": "ok", "reason": "catalog_match",
                    "primary": [{"offer_id": offer_id, "title": offer_id}],
                }, 1.0)
                receipts[offer_id].append(selection(search_id, offer_id=offer_id))

    for offer_id, selected in receipts.items():
        if offer_id.startswith("quote-"):
            assert http.post("/api/v1/events", json=event(selected[0], "quote")).is_success
    for selected in receipts["visible"]:
        for _ in range(2):
            assert http.post("/api/v1/events", json=event(selected)).is_success
    for selected in [receipts["visible"][0], *receipts["clicked"]]:
        assert http.post("/api/v1/events", json=event(selected, "click")).is_success

    for offer_id, index, state in (("paid", 0, "paid"), ("paid", 0, "paid"), ("paid", 1, "cancelled"),
                                   ("conversion", 0, "paid"), ("visible", 0, "crm")):
        outcome = {**receipts[offer_id][index], "event_id": str(uuid4()), "order_id": str(uuid4()),
                   "source": "crm" if state == "crm" else "order", "status": "paid" if state == "crm" else state,
                   "occurred_at": datetime.now(timezone.utc).isoformat()}
        assert http.post("/api/v1/analytics/orders", json=outcome, headers=ORDERS_AUTH).is_success

    dashboard = http.get("/api/v1/analytics/dashboard", headers=AUTH).json()
    assert all(row["offer_id"].startswith("quote-") for row in dashboard["products"])

    def ranked(sort, **params):
        response = http.get("/api/v1/analytics/products", headers=AUTH, params={"sort": sort, **params})
        assert response.status_code == 200
        return response.json()

    visible = ranked("impressions", limit=1, as_of=dashboard["period"]["to"])
    assert visible["has_more"] is True and visible["satisfaction"] == {"status": "unavailable"}
    assert visible["low_sample_threshold"] == 10
    row, = visible["items"]
    assert (row["offer_id"], row["impressions"], row["rendered_clicks"], row["ctr"]) == ("visible", 2, 1, 0.5)
    assert row["linked_purchases"] is None and row["paid_conversion"] is None
    assert ranked("clicks", limit=1)["items"][0]["offer_id"] == "clicked"

    paid, conversion = ranked("linked_purchases", limit=2, view="position")["items"]
    assert (paid["offer_id"], paid["result_group"], paid["position"]) == ("paid", "primary", 1)
    assert (paid["linked_purchases"], paid["searches_with_linked_purchase"], paid["searches_with_order_status"]) == (2, 1, 2)
    assert paid["paid_conversion"] == 0.5 and paid["payment_search_coverage"] == pytest.approx(2 / 3)
    assert conversion["paid_conversion"] == 1
    assert ranked("paid_conversion", limit=1)["items"][0]["offer_id"] == "conversion"


def test_previous_period_excludes_placements_registered_after_its_cutoff(postgres_pool):
    http = client(postgres_pool)
    with postgres_pool.connection() as connection:
        previous, current = record(connection), record(connection)
        connection.execute("UPDATE analytics_searches SET submitted_at = submitted_at - interval '2 days' WHERE search_id = %s", (previous,))
        connection.execute("UPDATE analytics_served_results SET registered_at = registered_at - interval '2 days' WHERE search_id = %s AND result_group = 'primary'", (previous,))
    report = http.get("/api/v1/analytics/dashboard?days=2&compare=previous&route=adaptive", headers=AUTH).json()
    assert report["overview"]["searches"] == 1 and report["overview"]["served_results"] == 2
    assert report["comparison"]["overview"]["searches"] == 1
    assert report["comparison"]["overview"]["served_results"] == 1
    assert report["comparison"]["period"]["route"] == "adaptive"
    assert current != previous


def test_verified_product_ratings_are_scoped_and_repeatable(postgres_pool):
    http = client(postgres_pool)
    reviews = "/api/v1/analytics/reviews"
    report = "/api/v1/analytics/commerce"
    before = datetime.now(timezone.utc) - timedelta(minutes=2)
    base = {"event_id": str(uuid4()), "review_id": str(uuid4()), "source": "verified-reviews",
            "offer_id": "13", "reviewed_at": before.isoformat(),
            "occurred_at": (before + timedelta(seconds=1)).isoformat(),
            "published": True, "verified_purchase": True, "rating": 5}
    assert http.get(report, headers=AUTH).json()["coverage"] == {"sales": "unavailable", "reviews": "unavailable"}
    assert http.post(reviews, headers=AUTH, json=base).status_code == 401
    assert http.post(reviews, headers=ORDERS_AUTH, json={**base, "buyer_email": "buyer@example.test"}).status_code == 422
    assert http.post(reviews, headers=ORDERS_AUTH, json={**base, "rating": 6}).status_code == 422
    assert http.post(reviews, headers=ORDERS_AUTH, json={**base, "offer_id": "missing"}).status_code == 404

    def submit(event):
        return http.post(reviews, headers=ORDERS_AUTH, json=event)

    assert submit(base).json() == {"accepted": True, "duplicate": False}
    assert submit(base).json() == {"accepted": True, "duplicate": True}
    assert submit({**base, "rating": 1}).status_code == 409
    assert submit({**base, "event_id": str(uuid4()), "offer_id": "12"}).status_code == 409
    other = {**base, "event_id": str(uuid4()), "review_id": str(uuid4()), "rating": 3}
    assert submit(other).is_success
    unverified = {**base, "event_id": str(uuid4()), "review_id": str(uuid4()), "verified_purchase": False}
    assert submit(unverified).is_success

    data = http.get(report + "?sort=reviews", headers=AUTH).json()
    assert data["coverage"] == {"sales": "unavailable", "reviews": "observed"}
    row, = data["items"]
    assert row == {"offer_id": "13", "title": "Mouse", "sku": "TEST-SKU-13", "sales": None,
                   "feedback": {"rating_count": 2, "average_rating": 4, "rating_counts": [0, 0, 1, 0, 1]}}

    withdraw = {**base, "event_id": str(uuid4()), "published": False, "rating": None,
                "occurred_at": (before + timedelta(seconds=3)).isoformat()}
    assert submit(withdraw).is_success
    earlier = {**base, "event_id": str(uuid4()), "rating": 4, "occurred_at": (before + timedelta(seconds=2)).isoformat()}
    assert submit(earlier).is_success
    assert http.get(report + "?offer_id=13", headers=AUTH).json()["items"][0]["feedback"]["rating_count"] == 1
    historical = http.get(report, headers=AUTH, params={"as_of": data["period"]["to"]}).json()
    assert historical["items"][0]["feedback"]["rating_count"] == 2


def test_commerce_uses_net_line_facts_keeps_currencies_separate_and_never_imputes(postgres_pool):
    http = client(postgres_pool)
    path = "/api/v1/analytics/order-lines"
    report = "/api/v1/analytics/commerce"
    before = datetime.now(timezone.utc) - timedelta(minutes=2)
    base = {"source": "shop", "event_id": str(uuid4()), "order_id": str(uuid4()), "line_id": str(uuid4()),
            "offer_id": "12", "paid_at": before.isoformat(), "occurred_at": before.isoformat(), "currency": "RUB",
            "status": "paid", "net_units": 2, "net_revenue": "18.25"}
    # A linked order has no trustworthy line quantity or price.
    with postgres_pool.connection() as connection:
        search_id = record(connection)
    linked = {**selection(search_id), "event_id": str(uuid4()), "order_id": base["order_id"], "source": "order",
              "status": "paid", "occurred_at": datetime.now(timezone.utc).isoformat()}
    assert http.post("/api/v1/analytics/orders", headers=ORDERS_AUTH, json=linked).is_success
    assert http.get(report, headers=AUTH).json()["items"] == []
    assert http.post(path, headers=AUTH, json=base).status_code == 401

    def line(event):
        return http.post(path, headers=ORDERS_AUTH, json=event)

    assert line({**base, "net_revenue": 18.25}).status_code == 422
    assert line({**base, "status": "cancelled"}).status_code == 422
    assert line(base).json() == {"accepted": True, "duplicate": False}
    assert line(base).json() == {"accepted": True, "duplicate": True}
    assert line({**base, "net_revenue": "8.25"}).status_code == 409
    unknown = {**base, "line_id": str(uuid4()), "event_id": str(uuid4()), "net_units": None, "net_revenue": None}
    eur = {**base, "line_id": str(uuid4()), "order_id": str(uuid4()), "event_id": str(uuid4()),
           "currency": "EUR", "net_units": 1, "net_revenue": "3.000001"}
    other_offer = {**base, "line_id": str(uuid4()), "event_id": str(uuid4()), "offer_id": "13", "net_revenue": "27"}
    for event in (unknown, eur, other_offer):
        assert line(event).is_success
    known_paid = http.get(report + "?offer_id=12", headers=AUTH).json()
    sale = known_paid["items"][0]["sales"]
    assert (sale["paid_orders"], sale["observed_lines"], sale["net_units"], sale["quantity_lines"]) == (2, 3, 3, 2)
    assert sale["revenue"] == [
        {"currency": "EUR", "net_revenue": "3.000001", "observed_lines": 1, "known_lines": 1},
        {"currency": "RUB", "net_revenue": "18.25", "observed_lines": 2, "known_lines": 1},
    ]
    assert known_paid["items"][0]["feedback"] is None
    top_sales = http.get(report + "?sort=sales&limit=1", headers=AUTH).json()
    assert top_sales["has_more"] is True
    assert [item["offer_id"] for item in top_sales["items"]] == ["12"]

    partial = {**other_offer, "event_id": str(uuid4()), "status": "partially_refunded", "net_units": 1,
               "net_revenue": "13.50", "occurred_at": (before + timedelta(seconds=1)).isoformat()}
    assert line(partial).is_success
    remaining = http.get(report + "?offer_id=13", headers=AUTH).json()["items"][0]["sales"]
    assert (remaining["paid_orders"], remaining["net_units"], remaining["revenue"][0]["net_revenue"]) == (1, 1, "13.5")
    refunded = {**other_offer, "event_id": str(uuid4()), "status": "refunded", "net_units": None, "net_revenue": None,
                "occurred_at": (before + timedelta(seconds=3)).isoformat()}
    assert line(refunded).is_success
    assert line(other_offer).json()["duplicate"] is True
    earlier = {**other_offer, "event_id": str(uuid4()), "occurred_at": (before + timedelta(seconds=2)).isoformat()}
    assert line(earlier).is_success
    after = http.get(report + "?offer_id=13", headers=AUTH).json()["items"][0]["sales"]
    assert (after["paid_orders"], after["net_units"], after["revenue"][0]["net_revenue"]) == (0, 0, "0")


def analytics_app(monkeypatch, value, pool=None):
    from searchapp.api import create_app
    from searchapp.config import Settings

    monkeypatch.setenv("SOFTLINE_DSN", "dbname=unused")
    if value is None:
        monkeypatch.delenv("SOFTLINE_PUBLIC_ANALYTICS", raising=False)
    else:
        monkeypatch.setenv("SOFTLINE_PUBLIC_ANALYTICS", value)
    settings = Settings.from_env()
    app = create_app(settings)
    app.state.settings = SimpleNamespace(analytics_token="local-test-token", orders_token="local-orders-token")
    app.state.pool = pool
    return TestClient(app)


@pytest.mark.parametrize("value", [None, "0", "true", "1"])
def test_analytics_public_opt_in_and_private_surface(monkeypatch, value):
    http = analytics_app(monkeypatch, value)
    enabled = value == "1"
    page = http.get("/analytics")
    assert page.status_code == 200 and page.headers["cache-control"] == "no-store"
    assert ('type="password"' not in page.text) == enabled
    assert ('src="static/public-analytics.js"' in page.text) == enabled
    assert 'type="password"' in http.get("/analytics/private").text
    for name in ("dashboard", "products", "commerce"):
        # Invalid days exercises validation without opening a DB connection.
        assert http.get(f"/api/v1/analytics/public/{name}?days=0").status_code == (422 if enabled else 404)
    for name in ("terms", "journeys", "orders", "order-lines", "reviews"):
        assert http.get(f"/api/v1/analytics/public/{name}").status_code == 404
    for name in ("dashboard", "chart", "products", "commerce", "journeys"):
        for headers in ({}, ORDERS_AUTH):
            assert http.get(f"/api/v1/analytics/{name}", headers=headers).status_code == 401
    for name in ("orders", "order-lines", "reviews"):
        for headers in ({}, AUTH):
            assert http.post(f"/api/v1/analytics/{name}", headers=headers, json={}).status_code == 401


def test_public_reports_use_catalog_metadata_and_aggregate_facts(monkeypatch, postgres_pool):
    http = analytics_app(monkeypatch, "1", postgres_pool)
    search_id, order_id, line_id, review_id = map(str, (uuid4(), uuid4(), uuid4(), uuid4()))
    instant = datetime.now(timezone.utc).isoformat()
    with postgres_pool.connection() as connection:
        analytics.record_search(connection, search_id, {"query": "private-search-marker office"}, {
            "route": "adaptive", "status": "ok", "reason": "catalog_match",
            "primary": [{"offer_id": "12", "title": "private-receipt-marker"}],
        }, 1)
    chosen = selection(search_id)
    def send(name, data):
        assert http.post("/api/v1/analytics/" + name, json=data, headers=ORDERS_AUTH).status_code == 200

    assert http.post("/api/v1/events", json=event(chosen)).status_code == 200
    send("orders", {**chosen, "event_id": str(uuid4()), "order_id": order_id,
                    "source": "order", "status": "paid", "occurred_at": datetime.now(timezone.utc).isoformat()})
    send("order-lines", {"event_id": str(uuid4()), "source": "test-store", "order_id": order_id,
                         "line_id": line_id, "offer_id": "12", "paid_at": instant, "occurred_at": instant,
                         "status": "paid", "currency": "RUB", "net_units": 2, "net_revenue": "19.25"})
    send("reviews", {"event_id": str(uuid4()), "source": "fixture", "offer_id": "12", "review_id": review_id,
                     "reviewed_at": instant, "occurred_at": instant, "published": True, "verified_purchase": True, "rating": 4})

    def get(name, **params):
        r = http.get("/api/v1/analytics/public/" + name, params={"days": 7, **params})
        assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
        for private in (search_id, order_id, line_id, review_id, "private-search-marker", "private-receipt-marker",
                        '"terms"', '"query"', '"search_id"', '"order_id"', '"event_id"', '"review_id"', '"source"'):
            assert private not in r.text
        return r.json()

    dashboard = get("dashboard")
    cutoff = dashboard["period"]["to"]
    assert set(dashboard) == {"overview", "series", "period"}
    assert dashboard["overview"] == dict(searches=1, ok=1, no_match=0, no_match_rate=0, clarify=0,
        served_results=1, impressions=1, clicks=0, rendered_clicks=0, ctr=0, quote_requests=0,
        linked_orders=1, linked_purchases=1, p50_ms=1, p95_ms=1,
        bounces=0, bounce_rate=None, searches_with_exit=0, exits=0)
    assert len(dashboard["series"]) == 7 and sum(row["searches"] for row in dashboard["series"]) == 1
    assert get("products", as_of=cutoff)["items"] == [dict(offer_id="12", title="Office", sku="TEST-SKU-12",
            served_results=1, impressions=1, clicks=0, quote_requests=0, linked_purchases=1)]
    item, = get("commerce", as_of=cutoff, sort="reviews")["items"]
    assert set(item) == {"offer_id", "title", "sku", "sales", "feedback"}
    assert item["feedback"] == {"average_rating": 4, "rating_count": 1}
    assert item["sales"] == {"paid_orders": 1, "net_units": 2, "quantity_lines": 1, "observed_lines": 1,
                             "revenue": [{"currency": "RUB", "net_revenue": "19.25", "known_lines": 1, "observed_lines": 1}]}
    assert http.get("/api/v1/analytics/journeys?stage=paid", headers=AUTH).json()["items"][0]["order"]["order_id"] == order_id


def test_public_day_is_rolling_and_unknown_ratios_are_null(monkeypatch, postgres_pool):
    http = analytics_app(monkeypatch, "1", postgres_pool)
    url = "/api/v1/analytics/public/dashboard?days=1"
    empty = http.get(url).json()["overview"]
    for key in ("no_match_rate", "ctr", "p50_ms", "p95_ms", "linked_purchases"):
        assert empty[key] is None
    with postgres_pool.connection() as connection:
        for hours, status, elapsed in [(25, "ok", 99), (23, "no_match", 10), (2, "ok", 30), (1, "clarify", 50)]:
            search_id = record(connection, status=status, elapsed=elapsed)
            connection.execute("UPDATE analytics_searches SET submitted_at=now() - %s WHERE search_id=%s",
                               (timedelta(hours=hours), search_id))
    data = http.get(url).json()
    period = data["period"]
    assert datetime.fromisoformat(period["to"]) - datetime.fromisoformat(period["from"]) == timedelta(hours=24)
    m = data["overview"]
    assert (m["searches"], m["no_match_rate"], m["clarify"], m["p50_ms"], m["p95_ms"]) == (3, 0.5, 1, 30, 48)
    assert sum(day["searches"] for day in data["series"]) == 3
    for resource in ("products", "commerce"):
        r = http.get(f"/api/v1/analytics/public/{resource}", params={"days": 1, "as_of": period["to"]})
        assert r.json()["period"] == period


def exit_payload(search_id, session_id, *, dwell_ms=4000, engaged=False, exit_id=None):
    return {
        "exit_id": str(exit_id or uuid4()), "session_id": str(session_id), "search_id": str(search_id),
        "dwell_ms": dwell_ms, "engaged": engaged,
    }


def test_search_exit_ingest_validates_session_and_is_idempotent(postgres_pool):
    http = client(postgres_pool)
    session = uuid4()
    with postgres_pool.connection() as connection:
        search_id = uuid4()
        analytics.record_search(connection, search_id, {"query": "office", "filters": {}, "session_id": session}, {
            "route": "adaptive", "status": "ok", "reason": "catalog_match",
            "primary": [{"offer_id": "12", "title": "Office"}],
        }, 1.0)
        legacy = record(connection)

    path = "/api/v1/analytics/exits"
    assert http.post(path, json=exit_payload(uuid4(), session)).status_code == 404
    assert http.post(path, json=exit_payload(search_id, uuid4())).status_code == 409
    assert http.post(path, json=exit_payload(search_id, session, dwell_ms=3_600_001)).status_code == 422
    assert http.post(path, json=exit_payload(search_id, session, dwell_ms=-1)).status_code == 422
    assert http.post(path, json={**exit_payload(search_id, session), "note": "x"}).status_code == 422

    payload = exit_payload(search_id, session)
    assert http.post(path, json=payload).json() == {"accepted": True, "duplicate": False}
    assert http.post(path, json=payload).json() == {"accepted": True, "duplicate": True}
    assert http.post(path, json={**payload, "dwell_ms": 9000}).status_code == 409

    # A receipt without a recorded session accepts any session (contract: 409 only on mismatch).
    legacy_exit = exit_payload(legacy, session)
    assert http.post(path, json=legacy_exit).status_code == 200
    assert http.post(path, json=legacy_exit).json() == {"accepted": True, "duplicate": True}


def test_dashboard_and_public_reports_include_exit_bounce_metrics(monkeypatch, postgres_pool):
    http = analytics_app(monkeypatch, "1", postgres_pool)
    session = uuid4()
    with postgres_pool.connection() as connection:
        bounced = uuid4()
        engaged = uuid4()
        for search_id in (bounced, engaged):
            analytics.record_search(connection, search_id, {"query": "office", "filters": {}, "session_id": session}, {
                "route": "adaptive", "status": "ok", "reason": "catalog_match",
                "primary": [{"offer_id": "12", "title": "Office"}],
            }, 1.0)
        assert http.post("/api/v1/analytics/exits", json=exit_payload(bounced, session, dwell_ms=5000, engaged=True)).is_success
        assert http.post("/api/v1/analytics/exits", json=exit_payload(bounced, session, dwell_ms=6000)).is_success
        assert http.post("/api/v1/analytics/exits", json=exit_payload(bounced, session, dwell_ms=7000)).is_success
        assert http.post("/api/v1/analytics/exits", json=exit_payload(engaged, session, dwell_ms=5000)).is_success
        assert http.post("/api/v1/analytics/exits", json=exit_payload(engaged, session, dwell_ms=20000, engaged=True)).is_success
        assert http.post("/api/v1/events", json=event(selection(engaged), "click")).is_success

    dashboard = http.get("/api/v1/analytics/dashboard", headers=AUTH).json()
    overview = dashboard["overview"]
    assert (overview["exits"], overview["bounces"], overview["searches_with_exit"]) == (5, 1, 2)
    assert overview["bounce_rate"] == 0.5
    for series in (dashboard["series"], dashboard["routes"], dashboard["statuses"]):
        for row in series:
            assert "exits" in row and "bounces" in row and "searches_with_exit" in row and "bounce_rate" in row

    public = http.get("/api/v1/analytics/public/dashboard").json()
    assert (public["overview"]["exits"], public["overview"]["bounces"], public["overview"]["bounce_rate"]) == (5, 1, 0.5)
    assert all(name in public["overview"] for name in ("bounces", "bounce_rate", "exits"))
    assert all(name in day for day in public["series"] for name in ("bounces", "bounce_rate", "exits"))


def test_public_search_queries_only_publish_catalog_terms_above_threshold(monkeypatch, postgres_pool):
    http = analytics_app(monkeypatch, "1", postgres_pool)
    session = uuid4()
    path = "/api/v1/analytics/public/search-queries"
    for query in ("days=0", "days=91", "limit=101"):
        assert http.get(f"{path}?{query}").status_code == 422

    exited_searches = [uuid4() for _ in range(5)]
    with postgres_pool.connection() as connection:
        for exited in exited_searches:
            missed = uuid4()
            for search_id, query, status in (
                (missed, "office Alice Brown 89123456789", "no_match"),
                (exited, "office alice@example.com", "ok"),
            ):
                analytics.record_search(connection, search_id, {"query": query, "session_id": session}, {
                    "route": "adaptive", "status": status, "reason": "no_candidates",
                    "primary": [{"offer_id": "12", "title": "Office"}] if status == "ok" else [],
                }, 1.0)
            connection.execute(
                "UPDATE analytics_searches SET query_text = 'Alice Brown', "
                "terms = ARRAY['office', 'office', 'personal-secret'] WHERE search_id = %s", (missed,),
            )
        analytics.record_search(connection, uuid4(), {"query": "vmware"}, {
            "route": "adaptive", "status": "no_match", "reason": "no_candidates",
        }, 1.0)

    for index, exited in enumerate(exited_searches):
        assert http.post("/api/v1/analytics/exits",
                         json=exit_payload(exited, session, engaged=index != 0)).is_success
        if index:
            assert http.post("/api/v1/events", json=event(selection(exited), "quote")).is_success
    assert http.post("/api/v1/analytics/exits", json=exit_payload(exited_searches[0], session)).is_success

    response = http.get(path)
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    data = response.json()
    assert set(data) == {"period", "overview", "no_match_queries", "exit_queries", "coverage"}
    assert data["overview"] == {"no_match": 6, "bounces": 1, "bounce_rate": 0.2, "exit_coverage": 5 / 11}
    missed, = data["no_match_queries"]
    assert missed == {"query": "office", "searches": 5, "last_at": missed["last_at"]}
    assert missed["last_at"].endswith("T00:00:00Z")
    exited, = data["exit_queries"]
    assert exited == {"query": "office", "searches": 5, "exits": 6, "bounces": 1,
                      "avg_dwell_ms": 4000, "last_at": exited["last_at"]}
    assert data["coverage"] == {"exits_observed": 6, "searches": 11, "status": "observed"}
    for private in ("alice", "89123456789", "personal-secret", "vmware", str(session)):
        assert private not in response.text.casefold()

    empty = http.get(path, params={"days": 1, "as_of": data["period"]["from"]}).json()
    assert empty["overview"] == {"no_match": 0, "bounces": 0, "bounce_rate": None, "exit_coverage": None}
    assert empty["coverage"] == {"exits_observed": 0, "searches": 0, "status": "unavailable"}
