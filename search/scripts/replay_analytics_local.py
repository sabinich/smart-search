"""Replay one attributed search against the disposable example app on port 8162."""

import json
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

import httpx

from searchapp.config import secret


PUBLIC = "/api/v1/analytics/public/"
OFFER_ID = "demo-key"
SKU = "DEMO-K45"


def replay(client, read_token, orders_token):
    def send(method, path, **kwargs):
        return client.request(method, path, **kwargs).raise_for_status().json()

    fixture = Path(__file__).resolve().parents[1] / "examples" / "catalog.xml"
    facts = send("GET", f"/api/v1/offers/{OFFER_ID}/facts")
    if facts["vendor_code"] != SKU or facts["source"]["snapshot_sha256"] != sha256(fixture.read_bytes()).hexdigest():
        raise SystemExit("Import examples/catalog.xml into the disposable database before replaying.")

    initial = send("GET", PUBLIC + "dashboard")
    session_id = str(uuid4())
    search = send("POST", "/api/v1/search", json={"query": SKU, "session_id": session_id, "limit": 4})
    assert search["status"] == "ok" and search["event_tracking"] and search["primary"][0]["offer_id"] == OFFER_ID
    selection = {"search_id": search["search_id"], "result_group": "primary", "position": 1, "offer_id": OFFER_ID}
    for kind in ("impression", "click", "quote"):
        event = {**selection, "event_id": str(uuid4()), "event_type": kind}
        assert send("POST", "/api/v1/events", json=event) == {"accepted": True, "duplicate": False}
        if kind == "click":
            assert send("POST", "/api/v1/events", json=event) == {"accepted": True, "duplicate": True}
    assert send("POST", "/api/v1/analytics/exits", json={
        "exit_id": str(uuid4()), "search_id": search["search_id"], "session_id": session_id,
        "dwell_ms": 4500, "engaged": True,
    })["accepted"]

    paid_at = datetime.now(timezone.utc).isoformat()
    order_id = str(uuid4())
    orders_auth = {"Authorization": "Bearer " + orders_token}
    assert send("POST", "/api/v1/analytics/orders", headers=orders_auth, json={
        **selection, "event_id": str(uuid4()), "order_id": order_id,
        "source": "order", "status": "paid", "occurred_at": paid_at,
    })["accepted"]
    assert send("POST", "/api/v1/analytics/order-lines", headers=orders_auth, json={
        "source": "analytics-smoke", "order_id": order_id, "line_id": str(uuid4()), "event_id": str(uuid4()),
        "offer_id": OFFER_ID, "paid_at": paid_at, "occurred_at": paid_at, "status": "paid",
        "currency": "RUB", "net_units": 1, "net_revenue": "2400.00",
    })["accepted"]

    summary = send("GET", PUBLIC + "dashboard")
    assert initial["period"]["from"] == summary["period"]["from"], "The report window rolled over during the replay"
    expected = dict(searches=1, impressions=1, clicks=1, rendered_clicks=1, quote_requests=1,
                    searches_with_quote_requests=1, searches_with_exit=1, bounces=0, linked_purchases=1)
    totals = {name: (summary["overview"][name] or 0) - (initial["overview"][name] or 0) for name in expected}
    assert totals == expected, totals

    params = {"days": 7, "as_of": summary["period"]["to"]}
    journey = send("GET", "/api/v1/analytics/journeys", headers={"Authorization": "Bearer " + read_token},
                   params={**params, "search_id": search["search_id"], "stage": "paid"})
    trace, = journey["items"]
    assert trace["offer_id"] == OFFER_ID and trace["position"] == 1 and trace["order"]["order_id"] == order_id
    assert all(trace[name + "_at"] for name in ("impressed", "clicked", "quoted"))

    def snapshot():
        reports = {name: send("GET", PUBLIC + name, params=params) for name in ("products", "commerce", "search-queries")}
        reports["hourly"] = send("GET", PUBLIC + "hourly", params={**params, "timezone": "Asia/Irkutsk"})
        return reports

    live = snapshot()
    storefront_item = next(item for item in live["commerce"]["items"] if item["offer_id"] == OFFER_ID)
    assert storefront_item["sales"]["paid_orders"] >= 1
    demo = send("GET", PUBLIC + "demo", params={"days": 30, "timezone": "Asia/Irkutsk"})
    assert demo["source"] == "demo" and demo["overview"]["searches"] > 1000
    sample = demo["overview"]
    assert sample["linked_purchases"] > 0
    assert 0 < sample["paid_search_rate"] == sample["searches_with_linked_purchase"] / sample["searches"]
    assert live == snapshot()
    assert summary["overview"] == send("GET", PUBLIC + "dashboard")["overview"]
    return {
        **totals, "placement_ctr": totals["rendered_clicks"] / totals["impressions"],
        "quote_search_rate": totals["searches_with_quote_requests"] / totals["searches"],
        "duplicate_click_ignored": True, "paid_position_verified": True,
        "demo_searches": sample["searches"], "demo_paid_searches": sample["searches_with_linked_purchase"],
        "demo_paid_orders": sample["linked_purchases"], "demo_paid_search_rate": sample["paid_search_rate"],
        "live_reports_equal_before_and_after_demo": True,
    }


def main():
    read_token = secret("SOFTLINE_ANALYTICS_TOKEN")
    orders_token = secret("SOFTLINE_ORDERS_TOKEN")
    if not read_token or not orders_token:
        raise SystemExit("Set the read and orders tokens for the disposable app.")
    with httpx.Client(base_url="http://127.0.0.1:8162", timeout=15, trust_env=False) as client:
        print(json.dumps(replay(client, read_token, orders_token), indent=2))


if __name__ == "__main__":
    main()
