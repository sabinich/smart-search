import pytest

from searchapp.guidance import dead_end_guidance, is_repeated_input, is_unspecified_product_request
from searchapp.normalize import interpret
from searchapp.search import search


@pytest.mark.parametrize("status", ["ok", "navigation", "clarify"])
def test_existing_success_navigation_and_ambiguity_keep_their_guidance(status):
    assert dead_end_guidance(interpret("офис"), {}, {"status": status, "reason": "ambiguous_query"}) is None


@pytest.mark.parametrize("query, filters, reason, route, concept, actions", [
    ("ZQX-94317-VX-77", {}, "no_candidates", "exact", "артикул", ["edit"]),
    ("артикул ZQX-94317-VX-77", {"available": False}, "no_eligible_offers", "exact", "артикул", ["edit", "filters"]),
    ("антивирус для Linux", {"platform": "windows"}, "conflicting_constraints", "lexical", "услови", ["edit", "filters"]),
    ("антивирус", {"category_id": "missing"}, "filters_excluded_all", "lexical", "раздел", ["edit", "filters"]),
    ("неизвестная модель", {"kind": "hardware"}, "no_named_offer", "clarify", "модел", ["edit", "filters"]),
    ("антивирус для Linux", {}, "no_eligible_offers", "clarify", "услови", ["edit"]),
    ("qzxvjk qvvvwx", {}, "no_candidates", "lexical", "не нашли", ["edit"]),
])
def test_true_no_match_guidance_only_proposes_safe_actions(query, filters, reason, route, concept, actions):
    result = {"status": "no_match", "reason": reason, "route": route,
              "directions": [{"label": "Unrelated fixture", "query": "Unrelated fixture"}],
              "suggestions": ["Unrelated fixture"]}
    guidance = dead_end_guidance(interpret(query), filters, result)
    assert concept in guidance["question"].casefold()
    assert [option["action"] for option in guidance["options"]] == actions
    assert all("query" not in option and option["label"] for option in guidance["options"])
    assert "Unrelated fixture" not in guidance["question"]


@pytest.mark.parametrize("value, expected", [
    ("аааааа", True), ("aaaaa", True), ("AAA", False), ("111111", False), ("ABABAB", False),
    ("a-b111", False), ("AA AAA", False), ("Антивирус", False),
])
def test_repeated_letter_noise_leaves_short_abbreviations_and_codes_to_search(value, expected):
    assert is_repeated_input(interpret(value).literal) is expected


def test_search_skips_retrieval_for_repeated_letters_and_returns_guidance():
    result = search(None, "аааааа", {}, 4, "lexical", None, None)
    assert result["status"] == "no_match"
    assert result["primary"] == []
    assert [option["action"] for option in result["guidance"]["options"]] == ["edit"]


@pytest.mark.parametrize("query, expected", [
    ("Нужен товар", True), ("Товар до 15 000 рублей", True), ("Подберите что-нибудь", True),
    ("Покажите оборудование", True), ("Ноутбук", False), ("Товар для записи звука", False),
    ("Артикул QZX-8047", False), ("Нужны мониторы", False),
])
def test_unspecified_product_detection_requires_a_generic_request(query, expected):
    assert is_unspecified_product_request(interpret(query)) is expected


def test_confirmed_directions_send_an_answer_that_keeps_the_original_request():
    result = {"status": "clarify", "route": "clarify", "reason": "ambiguous_query", "directions": [
        {"label": "Вебкамеры", "query": "веб-камера для созвонов"},
        {"label": "Мониторы", "query": "монитор для офиса"},
    ]}
    guidance = dead_end_guidance(interpret("Веб-камера для созвонов или монитор для офиса"), {}, result)
    assert guidance["options"] == [
        {"label": "Вебкамеры", "query": "веб-камера для созвонов", "action": "answer"},
        {"label": "Мониторы", "query": "монитор для офиса", "action": "answer"},
        {"label": "Уточнить задачу", "action": "edit"},
    ]
    assert not guidance.get("browse_catalog")


def test_budgeted_hardware_choices_search_the_chosen_branch_with_the_original_budget():
    intent = interpret("Нужна веб-камера для созвонов или монитор для офиса до 15000 рублей")
    result = {"status": "clarify", "route": "clarify", "reason": "ambiguous_query", "directions": [
        {"label": "Вебкамеры", "query": "нужна веб-камера для созвонов"},
        {"label": "Мониторы", "query": "монитор для офиса до 15000 рублей"},
    ]}
    first, second, _ = dead_end_guidance(intent, {}, result)["options"]
    assert first == {"label": "Вебкамеры", "query": "нужна веб-камера для созвонов, до 15000 рублей", "action": "select"}
    assert second == {"label": "Мониторы", "query": "монитор для офиса до 15000 рублей", "action": "select"}
    with_exclusion = interpret("Нужна веб-камера для созвонов или монитор без колонок до 15000 рублей")
    assert all(option["action"] == "answer" for option in dead_end_guidance(with_exclusion, {}, result)["options"][:2])


@pytest.mark.parametrize("query, reason, route, browse", [
    ("аааааа", "no_candidates", "lexical", True),
    ("qzxvjk qvvvwx", "no_candidates", "lexical", True),
    ("нужен товар", "unspecified_product", "clarify", True),
    ("товар до 15000 рублей", "unspecified_product", "clarify", False),
    ("ZQX-8047", "no_candidates", "exact", False),
    ("монитор без HDMI", "no_candidates", "lexical", False),
])
def test_only_unconstrained_vagueness_or_noise_offers_neutral_browsing(query, reason, route, browse):
    result = {"status": "clarify" if reason == "unspecified_product" else "no_match", "reason": reason, "route": route}
    guidance = dead_end_guidance(interpret(query), {"max_price": 20000}, result)
    assert bool(guidance.get("browse_catalog")) is browse
