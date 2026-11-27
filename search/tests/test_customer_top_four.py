from contextlib import nullcontext

from searchapp import search as engine
from searchapp.api import variant_scope
from searchapp.normalize import interpret
from searchapp.offer_retrieval import OfferDemand, OfferRecord, OfferTaskIndex
from searchapp.structured_facets import Condition


def card(offer, document, **details):
    return {"offer_id": offer, "doc_key": document, **details}


def test_top_four_uses_distinct_families_and_verified_additions_only():
    result = {
        "primary": [card("1", "family:a"), card("2", "family:b")],
        "alternatives": [card("3", "family:a", relation="same_family"),
                         card("4", "family:d", relation="functional_analog")],
        "complements": [card("5", "family:c", programmatically_verified=True),
                        card("6", "family:x", relation="topical"),
                        card("7", "family:d", programmatically_verified=True)],
        "bought_together": [card("8", "family:y")],
    }
    assert [(slot["result_group"], slot["position"], slot["offer_id"]) for slot in engine.top_four(result)] == [
        ("primary", 1, "1"), ("primary", 2, "2"), ("complements", 1, "5"), ("complements", 3, "7"),
    ]


def test_verified_analog_can_be_prominent_when_exact_product_is_missing():
    result = {"primary": [], "alternatives": [card("4", "family:d", relation="functional_analog")]}
    assert engine.top_four(result)[0]["result_group"] == "alternatives"


def test_quote_retry_runs_only_after_an_eligible_miss_and_preserves_explicit_filters(monkeypatch):
    calls = []

    def one_pass(conn, query, filters, limit, mode, semantic, settings, *, inventory, **kwargs):
        calls.append((query, filters.copy(), inventory))
        if inventory == "quote":
            return {"primary": [card("2", "family:b")], "timings_ms": {}, "status": "ok", "inventory": inventory}
        return {"primary": [], "reason": "no_eligible_offers", "route": "clarify", "status": "clarify", "timings_ms": {}}

    class Connection:
        transaction = staticmethod(nullcontext)

    monkeypatch.setattr(engine, "_search_pass", one_pass)
    assert engine.search(Connection(), "product", {"vendor": "vendor"}, 4, "adaptive", None, None)["inventory"] == "quote"
    assert calls == [("product", {"vendor": "vendor"}, "priced"), ("product", {"vendor": "vendor"}, "quote")]
    calls.clear()
    engine.search(Connection(), "product", {"max_price": 100}, 4, "adaptive", None, None)
    assert len(calls) == 1


def test_quote_offers_do_not_widen_explicit_stock_condition_or_receipt():
    available = engine.search_parameters(None, interpret("product"), {"available": True}, inventory="quote")
    assert available["available"] is True
    assert engine.search_parameters(None, interpret("product"), {}, inventory="quote")["available"] is None
    assert variant_scope(b"key", "product", {}) != variant_scope(b"key", "product", {}, inventory="quote")


def test_quote_candidate_categories_count_the_matching_inventory_only():
    from decimal import Decimal

    def record(offer, category, available, priced):
        return OfferRecord(offer, category, "", (), frozenset(), frozenset(), (),
                           values={"bright": (Decimal("400"),)}, available=available, priced=priced)

    index = OfferTaskIndex([record("1", "paid", True, True), record("2", "quote", False, False)],
                           categories={"paid": "Платный", "quote": "По запросу"})
    demand = OfferDemand(values=(Condition("bright", "ge", Decimal("400")),))
    assert [item.category_id for item in index.structured_topics(demand, None, None, "quote")] == ["quote"]
    assert [item.category_id for item in index.structured_topics(demand, None, True, "priced")] == ["paid"]


def test_short_catalog_titles_do_not_hide_distinct_hardware_models():
    from searchapp.search import _cards
    from searchapp.suggestions import diverse_browse_rows

    rows = [
        {"kind": "hardware", "doc_key": "offer:" + code, "model_identity": code,
         "offer_id": str(index), "title": "Регистратор Example Ab-NVR", "title_norm": "регистратор example ab-nvr",
         "vendor": "Example", "category_id": "recorder", "url": f"https://example.com/product/{index}"}
        for index, code in enumerate(("ab-nvr4216", "ab-nvr4108", "ab-nvr2104", "ab-nvr2108", "ab-nvr2108"))
    ]
    cards = _cards(diverse_browse_rows(rows, distinct=True), 4, "")
    assert [item["offer_id"] for item in cards] == ["0", "1", "2", "3"]
    assert "AB-NVR4216" in cards[0]["title"]


def test_same_model_with_different_code_separators_occupies_one_card():
    rows = [
        {"kind": "hardware", "doc_key": "offer:" + str(index), "model_identity": code,
         "offer_id": str(index), "title": "ИБП Nord " + code, "title_norm": "ибп nord " + code,
         "vendor": "Nord", "category_id": "ups", "url": f"https://example.com/product/{index}"}
        for index, code in enumerate(("rpt-1000a-euro", "rpt-1000a euro", "rpt-900a-uk", "rpt-1250a", "rpt-1600a"))
    ]
    assert [item["offer_id"] for item in engine._cards(rows, 4, "")] == ["0", "2", "3", "4"]
