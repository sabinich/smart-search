from searchapp.catalog_quality import MANUAL
from searchapp.description_text import split_description
from searchapp.fact_provenance import offer_claims


def test_facts_keep_raw_unit_and_position_and_never_publish_a_blocked_value():
    raw = {"Память": ["32", "32"], "ОС": ["Linux"], "Прочее": ["н/д"]}
    row = {"offer_id": "1", "attributes": {"Память": ["32"], "ОС": ["Linux"]},
           "source": {"raw_attributes": raw, "attribute_units": {"Память": [None, "GB"]}}}
    facts = offer_claims(row, {"blocked_fields": ["ОС"]})
    assert len(facts) == 1
    assert facts[0]["scope"] == "sku" and facts[0]["offer_id"] == "1"
    assert facts[0]["retrieval_policy"] == "qualified_answer"
    assert [e.get("unit") for e in facts[0]["evidence"]] == [None, "GB"]
    assert [e["position"] for e in facts[0]["evidence"]] == [1, 2]


def test_official_evidence_is_specific_to_one_claim():
    row = {"offer_id": "2", "attributes": {}, "source": {"raw_attributes": {}, "attribute_units": {}}}
    claims = [{"field": "Мощность", "status": "verified", "evidence": [{"source": MANUAL}]},
              {"field": "Срок", "status": "declared", "evidence": [{"source": "title"}]},
              {"field": "Цена", "status": "unverified", "evidence": []}]
    assert [c["retrieval_policy"] for c in offer_claims(row, {"claims": claims})] == [
        "verified_answer", "qualified_answer", "reference_only"]


def test_review_text_cannot_supply_compatibility_or_purchase_restrictions():
    raw = '<h2>Отзывы покупателей</h2><p>Работает на Linux!</p><h2>Лицензирование</h2><p>Только для Windows.</p>'
    body, terms = split_description(raw)
    assert body == "Только для Windows."
    assert terms["excluded_sections"] == ["отзывы покупателей"]
    assert split_description('<p>Система для сбора отзывов покупателей</p>')[0] == "Система для сбора отзывов покупателей"
