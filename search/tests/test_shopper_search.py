from searchapp.api import SearchFilters, normalized_filters, variant_scope
from searchapp.normalize import interpret
from searchapp.search import effective_filters, guidance_for


def test_host_filters_keep_multiple_choices_and_catalog_ids():
    body = SearchFilters(vendor=["  Группа АСТРА ", "Группа Астра"], category_id=["001", "002"], available=False)
    assert normalized_filters(body) == {"vendor": ["группа астра"], "category_id": ["001", "002"], "available": False}


def test_query_condition_intersects_host_filter_without_widening_it():
    intent = interpret("Астра Линукс на 24 месяца")
    assert effective_filters(intent, {"duration": ["12 мес.", "24 мес."]}) == {"duration": "24 мес."}
    assert effective_filters(intent, {"duration": ["12 мес."]}) is None
    assert effective_filters(intent, {}, {"duration": "12 мес."}) is None
    assert effective_filters(intent, {"duration": ["12 мес.", "24 мес."]}, {"duration": "24 мес."}) == {"duration": "24 мес."}


def test_receipt_scope_depending_on_search_and_filter_values():
    signature = variant_scope(b"key", "Astra Linux", {"duration": ["12 мес.", "24 мес."]})
    assert signature == variant_scope(b"key", "astra linux", {"duration": ["24 мес.", "12 мес."]})
    assert signature != variant_scope(b"key", "astra linux", {})
    assert signature != variant_scope(b"key", "asta linux", {"duration": ["12 мес.", "24 мес."]})


def test_unknown_sku_gets_a_question_without_unrelated_products():
    intent = interpret("ZQX-94317-VX-77")
    result = {"status": "no_match", "route": "exact", "suggestions": [], "reason": "no_candidates", "primary": []}
    guidance = guidance_for(intent, {}, result)
    assert "артикул" in guidance["question"].casefold()
    assert guidance["options"][0]["action"] == "edit"


def test_evidence_based_guidance_preserves_filters():
    intent = interpret("защита сети")
    result = {"status": "clarify", "route": "clarify", "reason": "low_confidence", "suggestions": ["Межсетевой экран"], "primary": []}
    guidance = guidance_for(intent, {"kind": "software"}, result)
    assert guidance["options"][0] == {"label": "Межсетевой экран", "query": "Межсетевой экран"}
